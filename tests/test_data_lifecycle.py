"""数据管理行为验收：真实临时SQLite和本地文件；HDFS另做独立小样本往返。"""

import json, sqlite3, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

from papertrail import (
    auth,
    admin_store as repo,
    data_lifecycle as life,
    data_retention as retention,
    managed_storage as storage,
    task_management,
)
from papertrail.paper_repository import merge_source
from papertrail.adapters.openalex import normalize
from papertrail.enrichment_ops import initialize as init_assets
from papertrail.store import connect
from papertrail.admin_tasks import UpdateWorker
from papertrail.admin_history import page as task_history
from test_library_setup import work


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.path = self.root / "data/app/main.db"
        self.patches = [
            patch("papertrail.runtime.project_root", return_value=self.root),
            patch("papertrail.managed_storage.project_root", return_value=self.root),
            patch("papertrail.data_lifecycle.project_root", return_value=self.root),
            patch("papertrail.data_retention.project_root", return_value=self.root),
        ]
        for p in self.patches:
            p.start()
        with connect(self.path) as db:
            auth.initialize(db)
            repo.initialize(db)
            init_assets(db)
            self.actor = auth.create_account(db, "admin", "test-only-password", "admin")["id"]
            plan = repo.create_plan(db, 0, "2020-01-01")
            self.job = repo.enqueue(
                db, plan["id"], self.actor, start="2020-01-01", end="2020-01-01"
            )
            self.ids = [
                merge_source(
                    db,
                    normalize(
                        {**work(n, "2020-01-01"), "type": "article"},
                        "sample",
                        "2026-10-24T00:00:00Z",
                    ),
                )["paper_id"]
                for n in (1, 2)
            ]
            db.executemany(
                "INSERT INTO paper_memberships VALUES(?,?,?)",
                [(plan["id"], pid, self.job["id"]) for pid in self.ids],
            )
            for n, pid in enumerate(self.ids):
                path = self.root / f"data/fulltext/p{n}.pdf"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"%PDF-test-content")
                text = path.with_suffix(".txt")
                text.write_text("small test text")
                db.execute(
                    "INSERT INTO paper_assets(paper_id,status,pdf_path,text_path) VALUES(?,?,?,?)",
                    (
                        pid,
                        "complete",
                        str(path.relative_to(self.root)),
                        str(text.relative_to(self.root)),
                    ),
                )
        self.inventory = patch(
            "papertrail.managed_storage.whole_library_resources",
            side_effect=self.local_inventory,
        )
        self.inventory.start()

    def tearDown(self):
        self.inventory.stop()
        for p in reversed(self.patches):
            p.stop()
        self.temp.cleanup()

    def local_inventory(self, *_args):
        return (
            [
                {
                    "backend": "local",
                    "path": "data/fulltext",
                    "kind": "fulltext",
                    "bytes": storage.measure("local", "data/fulltext"),
                }
            ],
            [],
        )

    def preview(self, **params):
        with connect(self.path) as db:
            identity = life.create_preview(db, self.actor, {"scope": "all", **params})["id"]
        self.advance(identity, "preview")
        return identity

    def row(self, identity):
        with connect(self.path) as db:
            return dict(
                db.execute("SELECT * FROM lifecycle_jobs WHERE id=?", (identity,)).fetchone()
            )

    def advance(self, identity, target):
        for _ in range(80):
            if self.row(identity)["state"] == target:
                return
            if self.row(identity)["state"] == "failed":
                self.fail(self.row(identity)["error"])
            life.step(self.path)
        self.fail("作业未在小样本步数内结束")

    def action(self, identity, action, confirmation=""):
        with connect(self.path) as db:
            return life.request_action(db, self.actor, identity, action, confirmation)

    def count(self, table):
        with connect(self.path) as db:
            return db.execute("SELECT count(*) FROM " + table).fetchone()[0]

    def test_preview_never_deletes_and_lists_logical_sizes(self):
        identity = self.preview()
        self.assertEqual(self.count("papers"), 2)
        self.assertTrue((self.root / "data/fulltext/p0.pdf").exists())
        with connect(self.path) as db:
            report = life.detail(db, identity)
            self.assertEqual((report["summary"]["papers"], report["file_total"]), (2, 1))
            self.assertGreater(report["summary"]["local_bytes"], 0)

    def test_preview_includes_papers_added_while_inventory_was_queued(self):
        with connect(self.path) as db:
            identity = life.create_preview(db, self.actor, {"scope": "all"})["id"]
            merge_source(db, normalize(work(3, "2020-01-01"), "later", "2026-10-24T00:00:00Z"))
        self.advance(identity, "preview")
        self.assertEqual(json.loads(self.row(identity)["summary"])["papers"], 3)

    def test_whole_delete_and_restore_preserves_accounts_and_stays_paused(self):
        identity = self.preview()
        self.action(identity, "confirm", "删除数据")
        self.advance(identity, "trashed")
        self.assertEqual(self.count("papers"), 0)
        self.assertEqual(self.count("sync_jobs"), 0)
        self.assertEqual(self.count("accounts"), 1)
        self.assertFalse((self.root / "data/fulltext").exists())
        self.assertTrue(storage.local_path(self.row(identity)["backup_path"], trash=True).exists())
        self.action(identity, "restore")
        self.advance(identity, "restored")
        self.assertEqual(self.count("papers"), 2)
        self.assertTrue((self.root / "data/fulltext/p0.pdf").exists())
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT state FROM sync_jobs").fetchone()[0], "paused")
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_permanent_cleanup_removes_files_and_snapshot_not_accounts(self):
        identity = self.preview()
        self.action(identity, "confirm", "删除数据")
        self.advance(identity, "trashed")
        with self.assertRaises(ValueError):
            self.action(identity, "purge", "yes")
        self.action(identity, "purge", "永久清理")
        self.advance(identity, "purged")
        self.assertFalse(storage.local_path(self.row(identity)["backup_path"], trash=True).exists())
        self.assertEqual(self.count("accounts"), 1)
        with self.assertRaises(ValueError):
            self.action(identity, "restore")

    def test_partial_delete_restores_only_selected_metadata_and_files(self):
        identity = self.preview(scope="papers", paper_ids=[self.ids[0]])
        self.action(identity, "confirm", "删除数据")
        self.advance(identity, "trashed")
        self.assertEqual(self.count("papers"), 1)
        self.assertFalse((self.root / "data/fulltext/p0.pdf").exists())
        self.assertTrue((self.root / "data/fulltext/p1.pdf").exists())
        self.action(identity, "restore")
        self.advance(identity, "restored")
        self.assertEqual(self.count("papers"), 2)
        with connect(self.path) as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_shared_pdf_is_preserved_and_explained(self):
        with connect(self.path) as db:
            db.execute(
                "UPDATE paper_assets SET pdf_path='data/fulltext/p0.pdf' WHERE paper_id=?",
                (self.ids[1],),
            )
        identity = self.preview(scope="papers", paper_ids=[self.ids[0]])
        self.assertTrue(
            any(
                "其他论文" in r["reason"]
                for r in json.loads(self.row(identity)["summary"])["retained"]
            )
        )
        self.action(identity, "confirm", "删除数据")
        self.advance(identity, "trashed")
        self.assertTrue((self.root / "data/fulltext/p0.pdf").exists())

    def test_collection_reference_requires_explicit_choice(self):
        with connect(self.path) as db:
            db.execute(
                "INSERT INTO collections(name,created_at,owner_id) VALUES('私有集合','now',?)",
                (self.actor,),
            )
            db.execute("INSERT INTO collection_items VALUES(1,?,'now')", (self.ids[0],))
        identity = self.preview()
        with self.assertRaisesRegex(ValueError, "个人集合"):
            self.action(identity, "confirm", "删除数据")
        identity = self.preview(allow_collections=True)
        self.action(identity, "confirm", "删除数据")
        self.advance(identity, "trashed")
        self.assertEqual(self.count("collections"), 1)
        self.assertEqual(self.count("collection_items"), 0)
        self.action(identity, "restore")
        self.advance(identity, "restored")
        self.assertEqual(self.count("collection_items"), 1)

    def test_failed_file_move_keeps_metadata_and_can_rollback(self):
        identity = self.preview()
        self.action(identity, "confirm", "删除数据")
        life.step(self.path)
        with patch("papertrail.managed_storage.move", side_effect=RuntimeError("可控文件故障")):
            life.step(self.path)
        self.assertEqual(self.row(identity)["state"], "failed")
        self.assertEqual(self.count("papers"), 2)
        self.action(identity, "restore")
        self.advance(identity, "restored")
        self.assertEqual(self.count("papers"), 2)

    def test_retry_reuses_backup_and_continues_failed_stage(self):
        identity = self.preview()
        self.action(identity, "confirm", "删除数据")
        life.step(self.path)
        backup = self.row(identity)["backup_path"]
        with patch("papertrail.managed_storage.move", side_effect=RuntimeError("可控文件故障")):
            life.step(self.path)
        self.action(identity, "retry")
        self.advance(identity, "trashed")
        self.assertEqual(self.row(identity)["backup_path"], backup)

    def test_new_data_blocks_whole_restore_without_overwrite(self):
        identity = self.preview()
        self.action(identity, "confirm", "删除数据")
        self.advance(identity, "trashed")
        with connect(self.path) as db:
            merge_source(db, normalize(work(3, "2020-01-01"), "new", "2026-10-24T00:00:00Z"))
        with self.assertRaisesRegex(ValueError, "新数据"):
            self.action(identity, "restore")
        self.assertEqual(self.count("papers"), 1)

    def test_preview_state_change_requires_new_preview(self):
        identity = self.preview()
        with connect(self.path) as db:
            db.execute("UPDATE sync_jobs SET updated=updated+1")
        with self.assertRaisesRegex(ValueError, "变化"):
            self.action(identity, "confirm", "删除数据")
        self.assertTrue((self.root / "data/fulltext/p0.pdf").exists())

    def test_new_ingest_is_blocked_while_deleting(self):
        identity = self.preview()
        self.action(identity, "confirm", "删除数据")
        with connect(self.path) as db:
            with self.assertRaisesRegex(ValueError, "数据管理"):
                repo.enqueue(db, 1, self.actor)
            with self.assertRaisesRegex(ValueError, "数据管理"):
                merge_source(db, normalize(work(3, "2020-01-01"), "new", "2026-10-24T00:00:00Z"))

    def test_task_delete_and_restore_preserves_data_and_frees_active_slot(self):
        with connect(self.path) as db:
            identity = task_management.request_delete(db, self.actor, "sync:1", "删除任务")["id"]
        self.advance(identity, "trashed")
        self.assertEqual(self.count("papers"), 2)
        self.assertTrue((self.root / "data/fulltext/p0.pdf").exists())
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT state FROM sync_jobs").fetchone()[0], "cancelled")
            self.assertEqual(task_history(db, {})["total"], 0)
        self.action(identity, "restore")
        self.advance(identity, "restored")
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT state FROM sync_jobs").fetchone()[0], "paused")

    def test_deleted_task_is_not_resumed_by_control(self):
        with connect(self.path) as db:
            identity = task_management.request_delete(db, self.actor, "sync:1", "删除任务")["id"]
        self.advance(identity, "trashed")
        with connect(self.path) as db:
            with self.assertRaises(ValueError):
                repo.control(db, 1, "resume")
            renewed = repo.enqueue(db, 1, self.actor, start="2020-01-01", end="2020-01-01")
            self.assertNotEqual(renewed["id"], 1)
        self.action(identity, "restore")
        life.step(self.path)
        self.assertEqual(self.row(identity)["state"], "failed")
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT state FROM sync_jobs WHERE id=?", (renewed["id"],)).fetchone()[
                    0
                ],
                "queued",
            )

    def test_path_escape_and_symlink_are_rejected(self):
        with self.assertRaises(ValueError):
            storage.local_path("data/../app")
        with self.assertRaises(ValueError):
            storage.local_path("data/app/main.db")
        outside = self.root / "outside"
        outside.mkdir()
        (self.root / "data/fulltext/link").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            storage.measure("local", "data/fulltext")
        with self.assertRaises(ValueError):
            storage.local_path("data/fulltext/link/file")
        with self.assertRaises(ValueError):
            storage.purge("local", "data/fulltext", "a" * 32)

    def test_moved_then_lost_ack_is_idempotent(self):
        source = "data/fulltext/p0.pdf"
        target = storage.destination("local", "a" * 32, 1, source)
        self.assertEqual(storage.move("local", source, target), "moved")
        self.assertEqual(storage.move("local", source, target), "moved")
        self.assertEqual(storage.move("local", target, source, restoring=True), "moved")

    def test_scope_delete_keeps_paper_still_owned_by_another_plan(self):
        with connect(self.path) as db:
            second = repo.create_plan(db, 1702, "2020-01-01")
            db.execute(
                "INSERT INTO paper_memberships VALUES(?,?,?)",
                (second["id"], self.ids[0], 1),
            )
        identity = self.preview(scope="plan", plan_id=1)
        self.assertEqual(json.loads(self.row(identity)["summary"])["papers"], 1)
        self.action(identity, "confirm", "删除数据")
        self.advance(identity, "trashed")
        self.assertEqual(self.count("papers"), 1)
        self.action(identity, "restore")
        self.advance(identity, "restored")
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM paper_memberships WHERE plan_id=1").fetchone()[0],
                2,
            )

    def test_move_succeeded_but_ack_lost_can_restore_original_file(self):
        identity = self.preview()
        self.action(identity, "confirm", "删除数据")
        life.step(self.path)
        original = storage.move

        def lose_ack(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError("已改名但尚未写回执")

        with patch("papertrail.managed_storage.move", side_effect=lose_ack):
            life.step(self.path)
        self.assertEqual(self.row(identity)["state"], "failed")
        self.assertFalse((self.root / "data/fulltext").exists())
        self.action(identity, "restore")
        self.advance(identity, "restored")
        self.assertTrue((self.root / "data/fulltext/p0.pdf").exists())
        self.assertEqual(self.count("papers"), 2)

    def test_restore_move_ack_lost_resumes_without_overwrite(self):
        identity = self.preview()
        self.action(identity, "confirm", "删除数据")
        self.advance(identity, "trashed")
        self.action(identity, "restore")
        life.step(self.path)
        original = storage.move

        def lose_ack(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError("已恢复文件但回执丢失")

        with patch("papertrail.managed_storage.move", side_effect=lose_ack):
            life.step(self.path)
        self.assertEqual(self.row(identity)["state"], "failed")
        # 回滚入口也必须识别已恢复但未确认的文件，不能只测重试路径。
        self.action(identity, "restore")
        self.advance(identity, "restored")
        self.assertEqual(self.count("papers"), 2)

    def test_plan_removal_includes_unpublished_sqlite_pages_and_can_restore(self):
        with connect(self.path) as db:
            db.execute(
                "INSERT INTO sync_pages VALUES(?,?,?,?)",
                (
                    1,
                    "2020-01-01",
                    "*",
                    json.dumps({"results": [work(3, "2020-01-01")], "meta": {"count": 1}}),
                ),
            )
        identity = self.preview(scope="plan", plan_id=1)
        self.action(identity, "confirm", "删除数据")
        self.advance(identity, "trashed")
        self.assertEqual(self.count("sync_pages"), 0)
        self.action(identity, "restore")
        self.advance(identity, "restored")
        self.assertEqual(self.count("sync_pages"), 1)


class CollectionWorkspaceLifecycleTests(unittest.TestCase):
    setUp = LifecycleTests.setUp
    tearDown = LifecycleTests.tearDown
    local_inventory = LifecycleTests.local_inventory
    preview = LifecycleTests.preview
    row = LifecycleTests.row
    advance = LifecycleTests.advance
    action = LifecycleTests.action
    count = LifecycleTests.count

    """新增工作区后复用既有文件回收与恢复场景，并核对整理属性。"""

    def test_workspace_settings_survive_public_data_recovery(self):
        from papertrail.collection_repository import initialize
        from papertrail.collection_service import CollectionService

        with connect(self.path) as db:
            initialize(db)
            service = CollectionService(db, {"id": self.actor})
            c = service.create({"name": "研究集", "question": "保留研究问题", "scope": "开发数据"})[
                "collection"
            ]
            c = service.add({"collection_id": c["id"], "paper_id": self.ids[0]})["collection"]
            c = service.change_entry(
                {
                    "collection_id": c["id"],
                    "paper_id": self.ids[0],
                    "expected_revision": c["revision"],
                    "status": "included",
                    "reason": "组会讨论",
                    "selected_version": None,
                }
            )["collection"]
            before = c["revision"]
        identity = self.preview(allow_collections=True)
        self.action(identity, "confirm", "删除数据")
        self.advance(identity, "trashed")
        self.assertEqual(self.count("collection_entry_settings"), 0)
        with connect(self.path) as db:
            row = db.execute("SELECT * FROM collection_workspaces").fetchone()
            self.assertEqual(row["question"], "保留研究问题")
        self.action(identity, "restore")
        self.advance(identity, "restored")
        with connect(self.path) as db:
            result = CollectionService(db, {"id": self.actor}).workspace(c["id"])
            self.assertEqual(result["items"][0]["entry_reason"], "组会讨论")
            self.assertEqual(result["items"][0]["entry_status"], "included")
            self.assertGreater(result["collection"]["revision"], before)

    def test_committed_history_survives_whole_library_delete_and_restore(self):
        from papertrail.collection_repository import initialize
        from papertrail.collection_service import CollectionService
        from papertrail.collection_history_service import CollectionHistoryService

        with connect(self.path) as db:
            initialize(db)
            service = CollectionService(db, {"id": self.actor})
            c = service.create({"name": "历史保留测试"})["collection"]
            c = service.add({"collection_id": c["id"], "paper_id": self.ids[0]})["collection"]
            saved = CollectionHistoryService(db, {"id": self.actor}).save(
                dict(
                    collection_id=c["id"],
                    expected_revision=c["revision"],
                    message="回收前固定",
                    request_token="retention-save-1",
                )
            )["commit"]
        identity = self.preview(allow_collections=True)
        self.assertEqual(json.loads(self.row(identity)["summary"])["history_entries"], 1)
        self.action(identity, "confirm", "删除数据")
        self.advance(identity, "trashed")
        self.assertEqual(self.count("papers"), 0)
        with connect(self.path) as db:
            history = CollectionHistoryService(db, {"id": self.actor})
            snapshot = history.snapshot(c["id"], saved["id"])
            self.assertEqual(snapshot["total"], 1)
            self.assertEqual(snapshot["missing_count"], 1)
            self.assertTrue(snapshot["items"][0]["title"])
        self.action(identity, "restore")
        self.advance(identity, "restored")
        with connect(self.path) as db:
            snapshot = CollectionHistoryService(db, {"id": self.actor}).snapshot(
                c["id"], saved["id"]
            )
            self.assertEqual(snapshot["missing_count"], 0)
            self.assertEqual(
                CollectionHistoryService(db, {"id": self.actor}).list(c["id"])["total"], 1
            )

    def test_inactive_branch_draft_survives_public_delete_and_recovery(self):
        from papertrail.collection_repository import initialize
        from papertrail.collection_service import CollectionService
        from papertrail.collection_history_service import CollectionHistoryService
        from papertrail.collection_branch_service import CollectionBranchService

        with connect(self.path) as db:
            initialize(db)
            cservice = CollectionService(db, {"id": self.actor})
            c = cservice.create(dict(name="分支数据回收测试"))["collection"]
            c = cservice.add(dict(collection_id=c["id"], paper_id=self.ids[0]))["collection"]
            saved = CollectionHistoryService(db, {"id": self.actor}).save(
                dict(
                    collection_id=c["id"],
                    expected_revision=c["revision"],
                    request_token="branch-retention-save",
                    message="共同起点",
                )
            )["commit"]
            bid = CollectionBranchService(db, {"id": self.actor}).create(
                dict(
                    collection_id=c["id"],
                    expected_revision=c["revision"],
                    request_token="branch-retention-create",
                    name="未活动方向",
                    commit_id=saved["id"],
                    checkout=False,
                )
            )["branch_id"]
        identity = self.preview(allow_collections=True)
        self.assertEqual(json.loads(self.row(identity)["summary"])["branch_draft_entries"], 1)
        self.action(identity, "confirm", "删除数据")
        self.advance(identity, "trashed")
        self.assertEqual(self.count("collection_branch_items"), 1)
        with connect(self.path) as db:
            service = CollectionBranchService(db, {"id": self.actor})
            branch = next(b for b in service.list(c["id"])["items"] if b["id"] == bid)
            self.assertEqual(branch["missing_count"], 1)
        self.action(identity, "restore")
        self.advance(identity, "restored")
        with connect(self.path) as db:
            service = CollectionBranchService(db, {"id": self.actor})
            current = CollectionService(db, {"id": self.actor}).owned(c["id"])
            service.switch(
                dict(
                    collection_id=c["id"],
                    expected_revision=current["revision"],
                    request_token="branch-retention-switch",
                    branch_id=bid,
                )
            )
            self.assertEqual(
                CollectionService(db, {"id": self.actor}).workspace(c["id"])["total"], 1
            )
