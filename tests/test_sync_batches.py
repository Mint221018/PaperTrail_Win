"""分批行为验收：只用临时库和小型分页夹具；生产游标、网络和HDFS不被触及。"""

import hashlib
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from papertrail import auth, admin_store as repo, sync_batches
from papertrail.admin_tasks import UpdateWorker
from papertrail.adapters.openalex import normalize
from papertrail.paper_repository import merge_source
from papertrail.store import connect
from test_library_setup import work


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "library.db"
        self.day = "2020-01-01"
        self.calls = []
        self.env = patch.dict(os.environ, {"OPENALEX_API_KEY": "test-only"})
        self.env.start()
        with connect(self.path) as db:
            auth.initialize(db)
            repo.initialize(db)
            actor = auth.create_account(db, "admin", "test-only-password", "admin")[
                "id"
            ]
            plan = repo.create_plan(db, 0, self.day)
            repo.enqueue(db, plan["id"], actor, start=self.day, end=self.day)
            db.execute("UPDATE sync_jobs SET batch_pages=2")

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def row(self):
        with connect(self.path) as db:
            return dict(db.execute("SELECT * FROM sync_jobs WHERE id=1").fetchone())

    def scalar(self, sql):
        with connect(self.path) as db:
            return db.execute(sql).fetchone()[0]

    def publisher(self, database, job, pages):
        digest = hashlib.sha256(json.dumps(pages, sort_keys=True).encode()).hexdigest()
        self.calls.append(sum(len(p["results"]) for p in pages))
        with connect(database) as db:
            saved = db.execute(
                "SELECT report FROM ingest_publications WHERE batch=?", (digest,)
            ).fetchone()
            if saved:
                return json.loads(saved[0])
            items = {w["id"]: w for p in pages for w in p["results"]}
            added = sum(
                merge_source(db, normalize(w, digest, "2026-10-24T00:00:00Z"))["added"]
                for w in items.values()
            )
            result = {
                "batch": digest,
                "papers": len(items),
                "added": added,
                "updated": len(items) - added,
                "local_raw": "test-only",
            }
            db.execute(
                "INSERT INTO ingest_publications VALUES(?,?)",
                (digest, json.dumps(result)),
            )
            return result

    def client(self, items, size=2):
        class Client:
            calls = 0

            def get(client, url):
                client.calls += 1
                cursor = parse_qs(urlsplit(url).query)["cursor"][0]
                offset = 0 if cursor == "*" else int(cursor)
                return {
                    "results": items[offset : offset + size],
                    "meta": {
                        "count": len(items),
                        "next_cursor": (
                            str(offset + size) if offset + size < len(items) else None
                        ),
                    },
                }

        return Client()

    def items(self, n=5):
        return [
            {**work(i, self.day), "type": "conference-paper"} for i in range(1, n + 1)
        ]

    def test_partial_batch_searchable_before_complete_and_tail_advances_date(self):
        runner = UpdateWorker(self.path, self.client(self.items()), self.publisher)
        runner.step()
        runner.step()
        runner.step()
        self.assertEqual(self.scalar("SELECT count(*) FROM papers"), 4)
        self.assertEqual(self.scalar("SELECT count(*) FROM sync_days"), 0)
        self.assertIsNone(self.scalar("SELECT completed_day FROM sync_plans"))
        self.assertEqual(self.row()["state"], "fetching")
        runner = UpdateWorker(self.path, runner.client, self.publisher)
        runner.step()
        runner.step()
        self.assertEqual(self.row()["state"], "complete")
        self.assertEqual(self.scalar("SELECT count(*) FROM papers"), 5)
        self.assertEqual(self.scalar("SELECT completed_day FROM sync_plans"), self.day)
        self.assertEqual(self.calls, [4, 1])
        result = json.loads(self.scalar("SELECT report FROM admin_sync_results"))
        self.assertEqual((result["batch_count"], result["added"]), (2, 5))

    def test_crash_after_paper_commit_reuses_receipt_and_confirms_once(self):
        runner = UpdateWorker(self.path, self.client(self.items()), self.publisher)
        runner.step()
        runner.step()
        with patch(
            "papertrail.sync_batches.commit",
            side_effect=RuntimeError("模拟提交回执后退出"),
        ):
            runner.step()
        self.assertEqual(self.row()["state"], "failed")
        self.assertEqual(self.scalar("SELECT count(*) FROM papers"), 4)
        self.assertEqual(
            self.scalar(
                "SELECT count(*) FROM sync_publish_batches WHERE state='prepared'"
            ),
            1,
        )
        with connect(self.path) as db:
            with self.assertRaisesRegex(ValueError, "批次尚未确认"):
                repo.control(db, 1, "restart_day")
            repo.control(db, 1, "resume")
        UpdateWorker(self.path, runner.client, self.publisher).step()
        self.assertEqual(self.row()["published"], 4)
        self.assertEqual(
            self.scalar(
                "SELECT count(*) FROM sync_publish_batches WHERE state='published'"
            ),
            1,
        )
        result = json.loads(self.scalar("SELECT report FROM admin_sync_results"))
        self.assertEqual((result["added"], result["batch_count"]), (4, 1))
        self.assertIsNone(self.scalar("SELECT completed_day FROM sync_plans"))

    def test_pause_during_publish_keeps_confirmed_batch_and_does_not_fetch(self):
        def paused_publisher(database, job, pages):
            with connect(database) as db:
                repo.control(db, 1, "pause")
            return self.publisher(database, job, pages)

        client = self.client(self.items())
        runner = UpdateWorker(self.path, client, paused_publisher)
        runner.step()
        runner.step()
        runner.step()
        runner.step()
        self.assertEqual((self.row()["state"], self.row()["published"]), ("paused", 4))
        self.assertEqual(client.calls, 2)
        self.assertEqual(self.scalar("SELECT count(*) FROM sync_days"), 0)

    def test_same_doi_across_batches_only_adds_once(self):
        items = self.items()
        items[0]["doi"] = "https://doi.org/10.1234/shared"
        items[4]["doi"] = "https://doi.org/10.1234/shared"
        runner = UpdateWorker(self.path, self.client(items), self.publisher)
        for _ in range(5):
            runner.step()
        self.assertEqual(self.scalar("SELECT count(*) FROM papers"), 4)
        result = json.loads(self.scalar("SELECT report FROM admin_sync_results"))
        self.assertEqual((result["added"], result["updated"]), (4, 1))

    def test_restart_after_partial_publish_keeps_data_and_audit(self):
        client = self.client(self.items())
        runner = UpdateWorker(self.path, client, self.publisher)
        for _ in range(3):
            runner.step()
        with connect(self.path) as db:
            repo.control(db, 1, "pause")
            repo.control(db, 1, "restart_day")
        self.assertEqual(self.row()["window_attempt"], 1)
        self.assertEqual(self.scalar("SELECT count(*) FROM papers"), 4)
        for _ in range(5):
            runner.step()
        self.assertEqual(self.scalar("SELECT count(*) FROM papers"), 5)
        result = json.loads(self.scalar("SELECT report FROM admin_sync_results"))
        self.assertEqual((result["added"], result["batch_count"]), (5, 3))

    def test_old_backlog_publishes_at_most_ten_pages_without_fetching(self):
        with connect(self.path) as db:
            db.execute(
                "UPDATE sync_jobs SET batch_pages=10,cursor='old-next',pages=47,fetched=94"
            )
            for index in range(47):
                response = {
                    "results": self.items(2),
                    "meta": {"count": 100, "next_cursor": str(index + 1)},
                }
                db.execute(
                    "INSERT INTO sync_pages VALUES(?,?,?,?)",
                    (1, self.day, str(index), json.dumps(response)),
                )
        client = self.client([])
        runner = UpdateWorker(self.path, client, self.publisher)
        runner.step()
        self.assertEqual(self.calls, [20])
        self.assertEqual(client.calls, 0)
        self.assertEqual(self.row()["cursor"], "old-next")
        self.assertEqual(self.scalar("SELECT count(*) FROM sync_pages"), 47)
        self.assertIsNone(self.scalar("SELECT completed_day FROM sync_plans"))

    def test_source_count_change_stops_without_skipping_page_or_coverage(self):
        client = self.client(self.items())
        runner = UpdateWorker(self.path, client, self.publisher)
        runner.step()

        class Changed:
            def get(_self, url):
                return {
                    "results": self.items()[2:4],
                    "meta": {"count": 6, "next_cursor": "4"},
                }

        UpdateWorker(self.path, Changed(), self.publisher).step()
        self.assertEqual(self.row()["state"], "failed")
        self.assertEqual(self.row()["cursor"], "2")
        self.assertEqual(self.scalar("SELECT count(*) FROM sync_pages"), 1)
        self.assertIsNone(self.scalar("SELECT completed_day FROM sync_plans"))

    def test_oversize_page_is_not_cached_or_published(self):
        runner = UpdateWorker(
            self.path, self.client(self.items(101), 101), self.publisher
        )
        runner.step()
        self.assertEqual(self.row()["state"], "failed")
        self.assertEqual(self.row()["fetched"], 0)
        self.assertEqual(self.calls, [])

    def test_legacy_processing_migration_marks_window_fully_fetched(self):
        with sqlite3.connect(":memory:") as db:
            db.execute(
                "CREATE TABLE sync_jobs(id INTEGER PRIMARY KEY,state TEXT,resume_state TEXT)"
            )
            db.execute(
                "CREATE TABLE sync_pages(job_id INTEGER,day TEXT,cursor TEXT,response TEXT)"
            )
            db.execute("INSERT INTO sync_jobs VALUES(1,'paused','processing')")
            sync_batches.initialize(db)
            self.assertEqual(
                db.execute("SELECT fetch_complete FROM sync_jobs").fetchone()[0], 1
            )
            db.execute("UPDATE sync_jobs SET fetch_complete=0")
            sync_batches.initialize(db)
            self.assertEqual(
                db.execute("SELECT fetch_complete FROM sync_jobs").fetchone()[0], 0
            )

    def test_batch_history_pagination_and_invalid_offset(self):
        runner = UpdateWorker(self.path, self.client(self.items()), self.publisher)
        for _ in range(5):
            runner.step()
        with connect(self.path) as db:
            first = sync_batches.history(db, 1, 0, 1)
            second = sync_batches.history(db, 1, 1, 1)
            self.assertEqual(first["total"], 2)
            self.assertNotEqual(first["items"][0]["id"], second["items"][0]["id"])
            self.assertEqual(first["items"][0]["result"]["added"], 1)
            with self.assertRaises(ValueError):
                sync_batches.history(db, 1, -1)

    def test_empty_window_still_archives_one_batch_and_advances(self):
        runner = UpdateWorker(self.path, self.client([]), self.publisher)
        runner.step()
        runner.step()
        self.assertEqual(self.row()["state"], "complete")
        self.assertEqual(self.scalar("SELECT completed_day FROM sync_plans"), self.day)
        self.assertEqual(
            self.scalar("SELECT record_count FROM sync_publish_batches"), 0
        )

    def test_quota_after_confirmed_batch_preserves_progress_and_can_resume(self):
        from papertrail.source_budget import DeferredRequest

        client = self.client(self.items())
        runner = UpdateWorker(self.path, client, self.publisher)
        for _ in range(3):
            runner.step()

        class Limited:
            def get(_self, url):
                raise DeferredRequest("测试限流", 9999999999)

        UpdateWorker(self.path, Limited(), self.publisher).step()
        self.assertEqual(self.row()["state"], "waiting_quota")
        self.assertEqual(self.row()["published"], 4)
        with connect(self.path) as db:
            db.execute("UPDATE sync_jobs SET next_run=0")
        runner.step()
        runner.step()
        self.assertEqual(self.row()["state"], "complete")
        self.assertEqual(self.scalar("SELECT count(*) FROM papers"), 5)

    def test_frozen_quality_replay_after_upload_failure_does_not_reassess(self):
        from papertrail.admin_publish import publish_day

        body = {"results": [{**self.items(1)[0], "type": "book"}], "meta": {"count": 1}}
        job = {**self.row(), "group_id": 0, "screening_policy": "papers-v1"}
        with (
            patch("papertrail.runtime.project_root", return_value=Path(self.temp.name)),
            patch(
                "papertrail.admin_publish.hdfs_path",
                return_value="hdfs://validation/small/batch",
            ),
            patch("papertrail.ingest.workflow.upload"),
        ):
            with patch(
                "papertrail.ingest.pilot.ensure_hdfs",
                side_effect=RuntimeError("测试上传中断"),
            ):
                with self.assertRaises(RuntimeError):
                    publish_day(self.path, job, [body])
            with (
                patch("papertrail.ingest.pilot.ensure_hdfs"),
                patch(
                    "papertrail.paper_screening.assess",
                    side_effect=AssertionError("不应重新判定"),
                ),
            ):
                result = publish_day(self.path, job, [body])
                self.assertEqual(result["screening"]["exclude"], 1)
            with patch(
                "papertrail.paper_screening.assess",
                side_effect=AssertionError("已提交回执优先"),
            ):
                self.assertEqual(publish_day(self.path, job, [body]), result)

    def test_quality_manifest_detects_tampering(self):
        from papertrail.data_contract import write_batch

        raw = Path(self.temp.name) / "raw"
        write_batch(raw, [], [], [], {"W1": {"decision": "exclude"}})
        (raw / "quality.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "校验失败"):
            write_batch(raw, [], [], [], {})

    def test_restart_during_network_request_discards_old_response(self):
        owner = self

        class RestartingClient:
            def get(_client, url):
                with connect(owner.path) as db:
                    repo.control(db, 1, "pause")
                    repo.control(db, 1, "restart_day")
                return {
                    "results": owner.items(1),
                    "meta": {"count": 1, "next_cursor": None},
                }

        UpdateWorker(self.path, RestartingClient(), self.publisher).step()
        self.assertEqual(self.row()["state"], "fetching")
        self.assertEqual(self.row()["window_attempt"], 1)
        self.assertEqual(self.row()["cursor"], "*")
        self.assertEqual(self.scalar("SELECT count(*) FROM sync_pages"), 0)
        self.assertEqual(self.row()["fetched"], 0)

    def test_restart_during_failed_request_keeps_new_attempt_runnable(self):
        from papertrail.source_budget import DeferredRequest

        owner = self

        class RestartingClient:
            def get(_client, url):
                with connect(owner.path) as db:
                    repo.control(db, 1, "pause")
                    repo.control(db, 1, "restart_day")
                raise DeferredRequest("旧请求限流", 9999999999)

        UpdateWorker(self.path, RestartingClient(), self.publisher).step()
        self.assertEqual(self.row()["state"], "fetching")
        self.assertEqual(self.row()["window_attempt"], 1)
        self.assertEqual(self.row()["next_run"], 0)
