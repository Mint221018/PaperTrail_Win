"""历史闭环的隔离验收：事务、权限、固定书目、重试、恢复和真实HTTP。"""

import json
import sqlite3
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import test_collections_034 as fixtures
from papertrail import auth, collection_repository, data_retention
from papertrail.store import connect
from papertrail.collection_service import CollectionService, CollectionConflict
from papertrail.collection_history_service import CollectionHistoryService
from papertrail.server import make_handler


class HistoryTests(unittest.TestCase):
    setUp = fixtures.CollectionTests.setUp
    tearDown = fixtures.CollectionTests.tearDown
    call = fixtures.CollectionTests.call
    create = fixtures.CollectionTests.create
    add = fixtures.CollectionTests.add
    edit_entry = fixtures.CollectionTests.edit_entry

    def history(self, method, *args, user=None, **kwargs):
        with connect(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            return getattr(CollectionHistoryService(db, user or self.a), method)(*args, **kwargs)

    def save(self, c, token="save-token-0001", message="阶段成果"):
        return self.history(
            "save",
            dict(
                collection_id=c["id"],
                expected_revision=c["revision"],
                request_token=token,
                message=message,
            ),
        )

    def restore(self, c, target, token="restore-token-1"):
        return self.history(
            "restore",
            dict(
                collection_id=c["id"],
                expected_revision=c["revision"],
                request_token=token,
                message="恢复目标",
                commit_id=target["id"],
            ),
        )

    def test_save_snapshot_fixed_book_and_idempotent_noop(self):
        c = self.add(self.create())
        a = self.save(c)
        self.assertTrue(a["changed"])
        self.assertEqual(a["commit"]["number"], 1)
        self.assertEqual(self.save(c), a)
        b = self.save(c, "save-token-0002")
        self.assertFalse(b["changed"])
        self.assertEqual(self.history("list", c["id"])["total"], 1)
        with connect(self.path) as db:
            db.execute("UPDATE papers SET title='公共题名更正' WHERE paper_id='p0'")
        snap = self.history("snapshot", c["id"], a["commit"]["id"])
        self.assertEqual(snap["items"][0]["title"], "Paper 0")
        diff = self.history("compare", c["id"], a["commit"]["id"])
        self.assertEqual(diff["counts"], dict(added=0, removed=0, modified=1))
        self.assertEqual(diff["items"][0]["fields"], ["metadata"])
        self.assertEqual(diff["items"][0]["metadata_changes"][0]["field"], "title")
        b = self.save(c, "save-token-0003")
        self.assertTrue(b["changed"])
        self.assertEqual(b["commit"]["number"], 2)
        self.assertEqual(b["commit"]["parent_id"], a["commit"]["id"])

    def test_public_metadata_change_alone_does_not_pretend_to_restore(self):
        c = self.add(self.create())
        a = self.save(c)["commit"]
        with connect(self.path) as db:
            db.execute("UPDATE papers SET title='更正后的公共书目' WHERE paper_id='p0'")
        preview = self.history("restore_preview", c["id"], a["id"])
        self.assertTrue(preview["no_change"])
        self.assertEqual(preview["counts"]["modified"], 0)
        self.assertEqual(preview["metadata_differences"], 1)
        self.assertFalse(self.restore(c, a)["changed"])
        self.assertEqual(self.history("list", c["id"])["total"], 1)
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT title FROM papers WHERE paper_id='p0'").fetchone()[0],
                "更正后的公共书目",
            )

    def test_notes_versions_and_membership_diff(self):
        c = self.add(self.create())
        a = self.save(c)["commit"]
        with connect(self.path) as db:
            key = CollectionService(db, self.a).versions("p0")[0]["id"]
        c = self.edit_entry(c, selected_version=key)
        c = self.add(c, "p1")
        diff = self.history("compare", c["id"], a["id"])
        self.assertEqual(diff["counts"], dict(added=1, removed=0, modified=1))
        self.assertEqual(set(diff["items"][0]["fields"]), {"note", "version"})
        b = self.save(c, "save-token-0002")["commit"]
        self.assertEqual(self.history("compare", c["id"], b["id"], a["id"])["counts"]["removed"], 1)

    def test_restore_preserves_unsaved_state_and_replays_exact_result(self):
        c = self.add(self.create())
        a = self.save(c)["commit"]
        c = self.add(c, "p1")
        c = self.call(
            "edit",
            dict(
                collection_id=c["id"],
                expected_revision=c["revision"],
                name="临时研究集",
                question="新问题",
                scope="新范围",
            ),
        )["collection"]
        preview = self.history("restore_preview", c["id"], a["id"])
        self.assertTrue(preview["will_preserve_current"])
        before = self.history("list", c["id"])["total"]
        r = self.restore(c, a)
        self.assertEqual(self.history("list", c["id"])["total"], before + 2)
        self.assertEqual(r["preserved"]["number"], 2)
        self.assertEqual(r["commit"]["number"], 3)
        self.assertEqual(r["commit"]["parent_id"], r["preserved"]["id"])
        self.assertEqual(r["commit"]["restored_from"], a["id"])
        with connect(self.path) as db:
            w = CollectionService(db, self.a).workspace(c["id"])
            self.assertEqual(w["total"], 1)
            self.assertEqual(w["collection"]["name"], "研究集")
        # 原请求的revision已经过期；同token必须先返回已完成回执，不应再次恢复。
        self.assertEqual(self.restore(c, a), r)
        backup = self.history("snapshot", c["id"], r["preserved"]["id"])
        self.assertEqual(backup["total"], 2)
        self.assertEqual(backup["collection"]["question"], "新问题")

    def test_no_change_restore_and_empty_snapshot(self):
        c = self.create()
        a = self.save(c)["commit"]
        r = self.restore(c, a)
        self.assertFalse(r["changed"])
        self.assertEqual(self.history("list", c["id"])["total"], 1)
        self.assertEqual(self.history("snapshot", c["id"], a["id"])["items"], [])
        c = self.add(c)
        r = self.restore(c, a, "restore-empty-2")
        self.assertTrue(r["changed"])
        self.assertEqual(self.history("snapshot", c["id"], r["commit"]["id"])["total"], 0)

    def test_owner_cross_collection_and_unknown_ids(self):
        c = self.add(self.create())
        a = self.save(c)["commit"]
        other = self.create()
        for method, args in [
            ("list", (c["id"],)),
            ("snapshot", (c["id"], a["id"])),
            ("compare", (c["id"], a["id"])),
            ("restore_preview", (c["id"], a["id"])),
        ]:
            with self.assertRaises(auth.AccessError):
                self.history(method, *args, user=self.b)
        with self.assertRaises(auth.AccessError):
            self.history("snapshot", other["id"], a["id"])
        with self.assertRaises(auth.AccessError):
            self.restore(other, a)
        with self.assertRaises(auth.AccessError):
            self.history("compare", c["id"], a["id"], "f" * 32)

    def test_stale_revision_and_token_misuse(self):
        c = self.add(self.create())
        self.save(c)
        with self.assertRaises(CollectionConflict):
            self.save(c, message="不同意图")
        self.add(c, "p1")
        with self.assertRaises(CollectionConflict):
            self.save(c, "another-save-1")
        for token in ["", True, "含中文", "x" * 101]:
            with self.assertRaises(ValueError):
                self.save(c, token)

    def test_missing_public_member_does_not_destroy_history_or_partial_restore(self):
        c = self.add(self.create())
        a = self.save(c)["commit"]
        self.call(
            "change_entry",
            dict(
                collection_id=c["id"],
                paper_id="p0",
                expected_revision=c["revision"],
                action="remove",
            ),
        )
        with connect(self.path) as db:
            db.execute("DELETE FROM paper_version_files WHERE paper_id='p0'")
            db.execute("DELETE FROM papers WHERE paper_id='p0'")
            c = CollectionService(db, self.a).owned(c["id"])
        self.assertEqual(self.history("snapshot", c["id"], a["id"])["missing_count"], 1)
        self.assertEqual(self.history("restore_preview", c["id"], a["id"])["missing_count"], 1)
        with self.assertRaisesRegex(ValueError, "先在数据管理中恢复"):
            self.restore(c, a)
        self.assertEqual(self.history("list", c["id"])["total"], 1)
        self.assertEqual(self.history("snapshot", c["id"], a["id"])["items"][0]["title"], "Paper 0")

    def test_all_restore_writes_rollback_together(self):
        c = self.add(self.create())
        a = self.save(c)["commit"]
        c = self.add(c, "p1")
        with patch(
            "papertrail.collection_history_repository.CollectionHistoryRepository.restore_workspace",
            side_effect=RuntimeError("模拟中断"),
        ):
            with self.assertRaises(RuntimeError):
                self.restore(c, a)
        self.assertEqual(self.history("list", c["id"])["total"], 1)
        self.assertEqual(self.call("list")["items"][0]["paper_count"], 2)
        self.assertTrue(self.restore(c, a)["changed"])

    def test_two_concurrent_saves_share_one_content_commit(self):
        c = self.add(self.create())
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(lambda t: self.save(c, t), ["concurrent-save-a", "concurrent-save-b"])
            )
        self.assertEqual(sum(r["changed"] for r in results), 1)
        self.assertEqual(self.history("list", c["id"])["total"], 1)

    def test_snapshot_paging_export_and_immutable_rows(self):
        c = self.create()
        for n in range(25):
            c = self.add(c, "p" + str(n))
        a = self.save(c)["commit"]
        self.assertEqual(len(self.history("snapshot", c["id"], a["id"])["items"]), 20)
        self.assertEqual(len(self.history("snapshot", c["id"], a["id"], 20)["items"]), 5)
        self.assertEqual(
            len(self.history("snapshot", c["id"], a["id"], all_items=True)["items"]), 25
        )
        with self.assertRaises(ValueError):
            self.history("list", c["id"], limit=101)
        with connect(self.path) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE collection_commits SET message='篡改'")
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE collection_snapshot_items SET note='篡改'")

    def test_recovery_preview_marker_detects_save(self):
        c = self.add(self.create())
        with connect(self.path) as db:
            before = data_retention.marker(db)
        self.save(c)
        with connect(self.path) as db:
            self.assertNotEqual(before, data_retention.marker(db))

    def test_upgrade_existing_workspace_backs_up_and_preserves_members(self):
        c = self.add(self.create())
        with connect(self.path) as db:
            for name in [
                "collection_history_requests",
                "collection_history_heads",
                "collection_snapshot_items",
                "collection_commits",
            ]:
                db.execute("DROP TABLE " + name)
        backup = collection_repository.migrate(self.path)
        self.assertTrue(backup)
        self.assertEqual(self.call("list")["items"][0]["paper_count"], 1)
        self.assertEqual(self.history("list", c["id"])["total"], 0)
        self.assertIsNone(collection_repository.migrate(self.path))

    def test_http_auth_snapshot_and_restore(self):
        c = self.add(self.create())
        _, token = auth.login(self.path, "alice", "sample-password-034")
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.path))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def request(path, data=None, authenticated=True):
            headers = {"Content-Type": "application/json"}
            if authenticated:
                headers["Cookie"] = "papertrail_session=" + token
            with urlopen(
                Request(
                    "http://127.0.0.1:" + str(server.server_port) + path,
                    data=None if data is None else json.dumps(data).encode(),
                    headers=headers,
                )
            ) as response:
                return json.load(response)

        try:
            path = "/api/collection-history?id=" + str(c["id"])
            with self.assertRaises(HTTPError) as err:
                request(path, authenticated=False)
            self.assertEqual(err.exception.code, 401)
            a = request(
                "/api/collection-history/save",
                dict(
                    collection_id=c["id"],
                    expected_revision=c["revision"],
                    message="HTTP保存",
                    request_token="http-save-1",
                ),
            )["commit"]
            data = request(
                "/api/collection-history/snapshot?id="
                + str(c["id"])
                + "&commit="
                + a["id"]
                + "&all=1"
            )
            self.assertEqual(data["items"][0]["title"], "Paper 0")
            self.assertEqual(request(path)["total"], 1)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
