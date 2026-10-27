"""删除分支的权限、数据边界、并发和幂等性；只用临时库。"""

import json
import sqlite3
import unittest
from unittest.mock import patch
import test_collection_branches_037 as fixture
from papertrail import auth, collection_repository, data_retention
from papertrail.store import connect
from papertrail.collection_service import CollectionConflict


class BranchDeletionTests(unittest.TestCase):
    # 复用已验收的夹具和用例辅助方法，不重复继承上一轮测试。
    setUp = fixture.BranchTests.setUp
    tearDown = fixture.BranchTests.tearDown
    run_service = fixture.BranchTests.run_service
    setup_collection = fixture.BranchTests.setup_collection
    current = fixture.BranchTests.current
    token = fixture.BranchTests.token
    payload = fixture.BranchTests.payload
    add = fixture.BranchTests.add
    note = fixture.BranchTests.note
    save = fixture.BranchTests.save
    create_branch = fixture.BranchTests.create_branch
    switch = fixture.BranchTests.switch
    preview = fixture.BranchTests.preview
    merge_payload = fixture.BranchTests.merge_payload
    papers = fixture.BranchTests.papers
    get_note = fixture.BranchTests.get_note

    def deletion(self, branch):
        p = self.run_service("b", "delete_preview", self.cid, branch)
        return self.payload(
            branch_id=branch,
            preview_token=p["preview_token"],
            confirmation_name=p["branch"]["name"],
        )

    def test_main_and_active_protected_in_service_and_database(self):
        self.setup_collection()
        with self.assertRaisesRegex(ValueError, "主分支"):
            self.run_service("b", "delete_preview", self.cid, self.main)
        a = self.create_branch()
        with self.assertRaisesRegex(ValueError, "当前分支"):
            self.run_service("b", "delete_preview", self.cid, a)
        for identity in (self.main, a):
            with self.assertRaises(sqlite3.IntegrityError), connect(self.path) as db:
                db.execute(
                    "INSERT INTO collection_branch_deletions VALUES(?,?)",
                    (identity, "now"),
                )
        items = self.run_service("b", "list", self.cid)["items"]
        self.assertTrue(next(b for b in items if b["id"] == self.main)["is_main"])
        self.assertFalse(next(b for b in items if b["id"] == a)["is_main"])

    def test_delete_draft_only_retains_public_data_and_saved_history(self):
        self.setup_collection()
        a = self.create_branch()
        self.note("p0", "保存在历史中的笔记")
        saved = self.save()
        self.note("p0", "尚未保存的笔记")
        self.switch(self.main)
        preview = self.run_service("b", "delete_preview", self.cid, a)
        self.assertTrue(preview["has_unsaved_changes"])
        self.assertEqual(preview["exclusive_stages"], 1)
        self.assertEqual(preview["paper_count"], 2)
        payload = self.deletion(a)
        result = self.run_service("b", "delete", payload)
        self.assertTrue(result["deleted"])
        self.assertEqual(self.run_service("b", "delete", payload), result)
        self.assertEqual(len(self.run_service("b", "list", self.cid)["items"]), 1)
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM papers").fetchone()[0], 120
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM paper_version_files").fetchone()[0], 2
            )
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM collection_branch_items WHERE branch_id=?",
                    (a,),
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                db.execute(
                    "SELECT note FROM collection_snapshot_items WHERE commit_id=? AND paper_id='p0'",
                    (saved["id"],),
                ).fetchone()[0],
                "保存在历史中的笔记",
            )
            self.assertIn("collection_branch_deletions", data_retention.SYSTEM_TABLES)
        # 删除后名称可重用，但旧ID永不复活。
        fresh = self.create_branch(checkout=False)
        self.assertNotEqual(fresh, a)
        with self.assertRaisesRegex(auth.AccessError, "不存在"):
            self.switch(a)

    def test_merged_history_survives_source_deletion(self):
        self.setup_collection()
        a = self.create_branch()
        self.note("p0", "分支成果")
        source = self.save()
        self.switch(self.main)
        self.note("p1", "主线成果")
        self.save()
        merge = self.run_service("b", "merge", self.merge_payload(self.preview(a)))
        self.run_service("b", "delete", self.deletion(a))
        history = self.run_service("h", "list", self.cid)
        self.assertIn(source["id"], {c["id"] for c in history["items"]})
        self.assertEqual(history["head"]["merge_parent_id"], source["id"])
        self.assertEqual(history["head"]["id"], merge["commit"]["id"])
        self.assertEqual(self.get_note("p0"), "分支成果")

    def test_stale_preview_name_and_owner_checks(self):
        self.setup_collection()
        a = self.create_branch(checkout=False)
        payload = self.deletion(a)
        with self.assertRaisesRegex(ValueError, "完整分支名称"):
            self.run_service("b", "delete", {**payload, "confirmation_name": "错误"})
        with self.assertRaises(auth.AccessError):
            self.run_service("b", "delete", payload, user=self.b)
        self.switch(a)
        self.note("p0", "后来的改动")
        self.switch(self.main)
        payload["expected_revision"] = self.current()["revision"]
        with self.assertRaisesRegex(CollectionConflict, "状态已变化"):
            self.run_service("b", "delete", payload)
        self.assertEqual(len(self.run_service("b", "list", self.cid)["items"]), 2)

    def test_failed_delete_rolls_back_and_retry_is_safe(self):
        self.setup_collection()
        a = self.create_branch(checkout=False)
        payload = self.deletion(a)
        with patch(
            "papertrail.collection_branch_service.CollectionBranchService.remember",
            side_effect=RuntimeError("rollback"),
        ):
            with self.assertRaises(RuntimeError):
                self.run_service("b", "delete", payload)
        self.assertEqual(len(self.run_service("b", "list", self.cid)["items"]), 2)
        self.assertTrue(self.run_service("b", "delete", payload)["deleted"])

    def test_old_schema_upgrade_backs_up_once(self):
        self.setup_collection()
        with connect(self.path) as db:
            db.execute("DROP TRIGGER protect_collection_main")
            db.execute("DROP TRIGGER protect_collection_active")
            db.execute("DROP TABLE collection_branch_deletions")
        backup = collection_repository.migrate(self.path)
        self.assertIsNotNone(backup)
        self.assertIsNone(collection_repository.migrate(self.path))
        self.assertEqual(len(self.run_service("b", "list", self.cid)["items"]), 1)

    def test_deleted_branch_not_mergeable_and_single_branch_legacy_add_works(self):
        self.setup_collection()
        a = self.create_branch(checkout=False)
        self.run_service("b", "delete", self.deletion(a))
        with self.assertRaises(auth.AccessError):
            self.preview(a)
        self.run_service("c", "add", dict(collection_id=self.cid, paper_id="p2"))
        self.assertEqual(len(self.papers()), 3)
        with self.assertRaisesRegex(ValueError, "控制字符"):
            self.create_branch(name="bad\nname")

    def test_http_delete_routes_auth_and_replay(self):
        from http.server import ThreadingHTTPServer
        from urllib.request import Request, urlopen
        from urllib.error import HTTPError
        import threading
        from papertrail.server import make_handler

        self.setup_collection()
        a = self.create_branch(checkout=False)
        _, token = auth.login(self.path, "alice", "sample-password-034")
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.path))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def request(path, data=None, logged=True):
            with urlopen(
                Request(
                    "http://127.0.0.1:" + str(server.server_port) + path,
                    data=None if data is None else json.dumps(data).encode(),
                    headers={
                        "Content-Type": "application/json",
                        **({"Cookie": "papertrail_session=" + token} if logged else {}),
                    },
                )
            ) as res:
                return json.load(res)

        try:
            path = (
                "/api/collection-branches/delete-preview?id="
                + str(self.cid)
                + "&branch="
                + a
            )
            with self.assertRaises(HTTPError) as e:
                request(path, logged=False)
            self.assertEqual(e.exception.code, 401)
            e.exception.close()
            p = request(path)
            data = self.payload(
                branch_id=a,
                preview_token=p["preview_token"],
                confirmation_name=p["branch"]["name"],
            )
            result = request("/api/collection-branches/delete", data)
            self.assertEqual(request("/api/collection-branches/delete", data), result)
            with self.assertRaises(HTTPError) as e:
                request(path)
            self.assertEqual(e.exception.code, 404)
            e.exception.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
