"""集合基础：隔离数据库、真实HTTP和迁移回滚；不访问正式库或外部来源。"""

import json
import sqlite3
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from papertrail import auth, admin_store, collection_repository, data_retention
from papertrail.store import connect
from papertrail.collection_service import CollectionService, CollectionConflict
from papertrail.server import make_handler


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pt034-")
        self.path = Path(self.temp.name) / "test.db"
        with connect(self.path) as db:
            auth.initialize(db)
            admin_store.initialize(db)
            collection_repository.initialize(db)
            self.a = auth.create_account(db, "alice", "sample-password-034")
            self.b = auth.create_account(db, "bob", "sample-password-034")
            db.executemany(
                "INSERT INTO papers(paper_id,title,year,authors,source_record_id) VALUES(?,?,?,?,?)",
                [
                    (f"p{i}", f"Paper {i}", 2023, "[]", f"https://openalex.org/W{i+1}")
                    for i in range(120)
                ],
            )
            db.execute(
                "INSERT INTO paper_version_files VALUES('p0','arxiv',?,'v2','data/fulltext/a.pdf',NULL,'now')",
                ("a" * 64,),
            )
            db.execute(
                "INSERT INTO paper_version_files VALUES('p1','published',?,NULL,'data/fulltext/b.pdf',NULL,'now')",
                ("b" * 64,),
            )

    def tearDown(self):
        self.temp.cleanup()

    def call(self, method, data=None, user=None):
        with connect(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            s = CollectionService(db, user or self.a)
            return getattr(s, method)(data) if data is not None else getattr(s, method)()

    def create(self, **extra):
        return self.call(
            "create",
            dict(name="研究集", question="如何验证？", scope="计算机，2025年至今", **extra),
        )["collection"]

    def add(self, c, p="p0"):
        return self.call("add", {"collection_id": c["id"], "paper_id": p})["collection"]

    def edit_entry(self, c, **extra):
        return self.call(
            "change_entry",
            dict(
                collection_id=c["id"],
                paper_id="p0",
                expected_revision=c["revision"],
                reason="用于对照",
                **extra,
            ),
        )["collection"]

    def test_metadata_persists_without_browser_and_owner_cannot_be_assigned(self):
        c = self.create(owner_id=self.b["id"])
        with connect(self.path) as db:
            s = CollectionService(db, self.a)
            r = s.workspace(c["id"])
            self.assertEqual(r["collection"]["question"], "如何验证？")
            self.assertEqual(r["collection"]["scope"], "计算机，2025年至今")
            self.assertEqual(r["collection"]["owner_id"], self.a["id"])
            self.assertEqual(CollectionService(db, self.b).list()["items"], [])
            with self.assertRaises(auth.AccessError):
                CollectionService(db, self.b).workspace(c["id"])

    def test_revision_detects_edit_conflict_and_unchanged_edit_is_noop(self):
        c = self.create()
        data = dict(
            collection_id=c["id"],
            expected_revision=0,
            name="研究集",
            question="如何验证？",
            scope=c["scope"],
        )
        self.assertFalse(self.call("edit", data)["changed"])
        newer = self.call("edit", {**data, "question": "新问题"})["collection"]
        self.assertEqual(newer["revision"], 1)
        with self.assertRaises(CollectionConflict):
            self.call("edit", {**data, "name": "旧页面覆盖"})
        self.assertEqual(self.call("list")["items"][0]["name"], "研究集")

    def test_duplicate_add_preserves_version_note_and_revision(self):
        c = self.add(self.create())
        with connect(self.path) as db:
            version = CollectionService(db, self.a).versions("p0")[0]
        c = self.edit_entry(c, selected_version=version["id"])
        result = self.call("add", {"collection_id": c["id"], "paper_id": "p0"})
        self.assertFalse(result["changed"])
        self.assertEqual(result["collection"]["revision"], c["revision"])
        with connect(self.path) as db:
            paper = CollectionService(db, self.a).workspace(c["id"])["items"][0]
            self.assertEqual(paper["entry_status"], "included")
            self.assertEqual(paper["entry_reason"], "用于对照")
            self.assertEqual(paper["selected_version_info"]["version"], "v2")
            self.assertTrue(paper["selected_version_registered"])
            self.assertTrue(
                CollectionService(db, self.a).all_items(c["id"])["items"][0][
                    "selected_version_registered"
                ]
            )

    def test_wrong_paper_version_and_missing_paper_rejected_atomically(self):
        c = self.add(self.create())
        with connect(self.path) as db:
            key = CollectionService(db, self.a).versions("p1")[0]["id"]
        with self.assertRaises(ValueError):
            self.edit_entry(c, selected_version=key)
        with self.assertRaises(ValueError):
            self.call("add", {"collection_id": c["id"], "paper_id": "absent"})
        self.assertEqual(self.call("list")["items"][0]["revision"], 1)

    def test_unknown_version_is_null_and_old_selection_not_silently_replaced(self):
        c = self.add(self.create())
        with connect(self.path) as db:
            s = CollectionService(db, self.a)
            paper = s.workspace(c["id"])["items"][0]
            self.assertIsNone(paper["selected_version_info"])
            key = s.versions("p0")[0]["id"]
        c = self.edit_entry(c, selected_version=key)
        with connect(self.path) as db:
            db.execute("DELETE FROM paper_version_files WHERE paper_id='p0'")
        with connect(self.path) as db:
            p = CollectionService(db, self.a).workspace(c["id"])["items"][0]
            self.assertFalse(p["selected_version_registered"])
            self.assertEqual(p["selected_version_info"]["version"], "v2")
        self.edit_entry(c, selected_version=key)

    def test_remove_only_own_membership_and_settings(self):
        c = self.edit_entry(self.add(self.create()))
        other = self.call("create", {"name": "Other"}, self.b)["collection"]
        self.call("add", {"collection_id": other["id"], "paper_id": "p0"}, self.b)
        payload = dict(
            collection_id=c["id"], paper_id="p0", action="remove", expected_revision=c["revision"]
        )
        with self.assertRaises(auth.AccessError):
            self.call("change_entry", payload, self.b)
        self.assertTrue(self.call("change_entry", payload)["changed"])
        self.assertFalse(self.call("change_entry", payload)["changed"])
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM papers WHERE paper_id='p0'").fetchone()[0], 1
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM collection_entry_settings").fetchone()[0], 0
            )
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM collection_items WHERE collection_id=?", (other["id"],)
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM paper_version_files").fetchone()[0], 2
            )

    def test_page_order_and_expected_revision(self):
        c = self.create()
        with connect(self.path) as db:
            s = CollectionService(db, self.a)
            for n in range(120):
                s.add(dict(collection_id=c["id"], paper_id=f"p{n}"))
            a = s.workspace(c["id"], 0, 100)
            b = s.workspace(c["id"], 100, 100)
            self.assertEqual(a["total"], 120)
            self.assertEqual(len(b["items"]), 20)
            self.assertEqual(len({p["paper_id"] for p in a["items"] + b["items"]}), 120)
            with self.assertRaises(CollectionConflict):
                s.workspace(c["id"], expected=0)
            with self.assertRaises(ValueError):
                s.workspace(c["id"], limit=101)

    def test_invalid_values_and_obsolete_screening_status(self):
        with self.assertRaises(ValueError):
            self.call("create", dict(name="   "))
        with self.assertRaises(ValueError):
            self.call("create", dict(name="ok", question="x" * 4001))
        with self.assertRaises(ValueError):
            self.call("add", dict(collection_id=True, paper_id="p0"))
        c = self.add(self.create())
        with self.assertRaises(ValueError):
            self.call(
                "change_entry",
                dict(
                    collection_id=c["id"],
                    paper_id="p0",
                    expected_revision=c["revision"],
                    status="excluded",
                    reason="",
                ),
            )

    def test_membership_means_included_and_note_is_optional(self):
        c = self.add(self.create(), "p2")
        with connect(self.path) as db:
            paper = CollectionService(db, self.a).workspace(c["id"])["items"][0]
            self.assertEqual(paper["entry_status"], "included")
            self.assertEqual(paper["entry_reason"], "")
            self.assertEqual(paper["version_options"], [])
        data = dict(
            collection_id=c["id"], paper_id="p2", expected_revision=c["revision"], reason=""
        )
        self.assertFalse(self.call("change_entry", data)["changed"])
        saved = self.call("change_entry", {**data, "reason": "相关方法"})
        self.assertTrue(saved["changed"])
        self.assertTrue(
            self.call(
                "change_entry", {**data, "expected_revision": saved["collection"]["revision"]}
            )["changed"]
        )

    def test_legacy_status_does_not_exclude_members_and_original_evidence_is_preserved(self):
        c = self.add(self.create())
        with connect(self.path) as db:
            db.execute(
                "INSERT INTO collection_entry_settings(collection_id,paper_id,status,reason) VALUES(?,'p0','excluded','旧理由')",
                (c["id"],),
            )
            paper = CollectionService(db, self.a).workspace(c["id"])["items"][0]
            self.assertEqual(paper["entry_status"], "included")
            self.assertEqual(paper["entry_reason"], "旧理由")
        self.call(
            "change_entry",
            dict(
                collection_id=c["id"],
                paper_id="p0",
                expected_revision=c["revision"],
                reason="新备注",
            ),
        )
        with connect(self.path) as db:
            row = db.execute(
                "SELECT status,reason FROM collection_entry_settings WHERE collection_id=?",
                (c["id"],),
            ).fetchone()
            self.assertEqual(tuple(row), ("excluded", "新备注"))
            self.assertEqual(CollectionService(db, self.a).workspace(c["id"])["total"], 1)

    def test_entry_edit_invalidates_data_management_preview(self):
        c = self.add(self.create())
        with connect(self.path) as db:
            before = data_retention.marker(db)
        self.edit_entry(c)
        with connect(self.path) as db:
            self.assertNotEqual(before, data_retention.marker(db))


class MigrationTests(unittest.TestCase):
    def old(self, path):
        with connect(path) as db:
            auth.initialize(db)
            db.execute("INSERT INTO collections(name,created_at) VALUES('旧集合','now')")
            db.execute(
                "INSERT INTO papers VALUES('p','旧论文',2023,NULL,NULL,'[]',NULL,NULL,NULL,'source')"
            )
            db.execute("INSERT INTO collection_items VALUES(1,'p','now')")

    def test_backup_old_members_kept_and_repeat_does_not_backup_again(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "old.db"
            self.old(path)
            backup = Path(collection_repository.migrate(path))
            self.assertTrue(backup.exists())
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
            with sqlite3.connect(backup) as db:
                self.assertEqual(
                    db.execute("SELECT count(*) FROM collection_items").fetchone()[0], 1
                )
                self.assertFalse(
                    db.execute(
                        "SELECT 1 FROM sqlite_master WHERE name='collection_workspaces'"
                    ).fetchone()
                )
            with connect(path) as db:
                self.assertEqual(
                    db.execute("SELECT count(*) FROM collection_items").fetchone()[0], 1
                )
                self.assertEqual(
                    db.execute("SELECT question FROM collection_workspaces").fetchone()[0], ""
                )
            self.assertIsNone(collection_repository.migrate(path))

    def test_no_space_aborts_before_migration_and_leaves_no_partial_backup(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "old.db"
            self.old(path)
            from types import SimpleNamespace

            with patch(
                "papertrail.collection_repository.shutil.disk_usage",
                return_value=SimpleNamespace(free=0),
            ):
                with self.assertRaisesRegex(ValueError, "释放空间"):
                    collection_repository.migrate(path)
            self.assertEqual(list((path.parent / "old-backups").glob("*.db")), [])
            with connect(path) as db:
                self.assertFalse(
                    db.execute(
                        "SELECT 1 FROM sqlite_master WHERE name='collection_workspaces'"
                    ).fetchone()
                )
                self.assertEqual(
                    db.execute("SELECT count(*) FROM collection_items").fetchone()[0], 1
                )

    def test_migration_failure_rolls_back_schema(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "old.db"
            self.old(path)

            def fail(db):
                db.execute("CREATE TABLE collection_workspaces(collection_id INTEGER)")
                raise RuntimeError("simulated migration interruption")

            with patch("papertrail.collection_repository.initialize", side_effect=fail):
                with self.assertRaises(RuntimeError):
                    collection_repository.migrate(path)
            with connect(path) as db:
                self.assertFalse(
                    db.execute(
                        "SELECT 1 FROM sqlite_master WHERE name='collection_workspaces'"
                    ).fetchone()
                )
                self.assertEqual(
                    db.execute("SELECT count(*) FROM collection_items").fetchone()[0], 1
                )


class HttpCollectionTests(unittest.TestCase):
    setUp = CollectionTests.setUp
    tearDown = CollectionTests.tearDown

    """额外验证路由状态码与Cookie会话；只运行本类自己的HTTP用例。"""

    def test_http_restart_conflict_and_unauthorized_version_edits(self):
        def request(base, route, data=None, cookie=None):
            headers = {"Content-Type": "application/json"}
            if cookie:
                headers["Cookie"] = cookie
            req = Request(
                base + route,
                data=None if data is None else json.dumps(data).encode(),
                headers=headers,
            )
            with urlopen(req) as res:
                return json.load(res), res.headers.get("Set-Cookie")

        _, token = auth.login(self.path, "alice", "sample-password-034")
        cookie = "papertrail_session=" + token
        for turn in range(2):
            server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.path))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = "http://127.0.0.1:" + str(server.server_port)
            try:
                if turn == 0:
                    c = request(
                        base,
                        "/api/collections",
                        dict(name="HTTP研究集", question="重启可用？", scope="2025"),
                        cookie,
                    )[0]["collection"]
                    request(
                        base,
                        "/api/collection-items",
                        dict(collection_id=c["id"], paper_id="p0"),
                        cookie,
                    )
                result = request(
                    base, "/api/collection-workspace?id=" + str(c["id"]), cookie=cookie
                )[0]
                self.assertEqual(result["collection"]["question"], "重启可用？")
                self.assertEqual(len(result["items"]), 1)
                with self.assertRaises(HTTPError) as e:
                    request(base, "/api/collection-workspace?id=" + str(c["id"]))
                self.assertEqual(e.exception.code, 401)
                with self.assertRaises(HTTPError) as e:
                    request(
                        base,
                        "/api/collection-workspace",
                        dict(collection_id=c["id"], expected_revision=0, name="旧修改"),
                        cookie,
                    )
                self.assertEqual(e.exception.code, 409)
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
