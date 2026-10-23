"""从空库建库的行为测试；全部来源为小型可控夹具，不请求外部服务。"""

import json
import os
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from papertrail import auth, admin_store as repo, library_setup as setup, credentials
from papertrail.admin_tasks import UpdateWorker
from papertrail.adapters.openalex import normalize
from papertrail.paper_repository import merge_source
from papertrail.source_budget import DeferredRequest
from papertrail.store import connect


def work(number, day):
    return {
        "id": f"https://openalex.org/W{number}",
        "title": f"Reliable test record {number}",
        "publication_year": int(day[:4]),
        "publication_date": day,
        "authorships": [{"author": {"display_name": "Test Author"}}],
        "primary_topic": {
            "field": {"id": "https://openalex.org/fields/17"},
            "subfield": {"id": "https://openalex.org/subfields/1702"},
        },
    }


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "library.db"
        with connect(self.path) as db:
            auth.initialize(db)
            repo.initialize(db)
            self.actor = auth.create_account(
                db, "admin", "test-only-password", "admin"
            )["id"]
        self.clock = patch(
            "papertrail.admin_store.yesterday", return_value="2020-02-02"
        )
        self.clock.start()

    def tearDown(self):
        self.clock.stop()
        self.temp.cleanup()

    def create(self, **changes):
        with connect(self.path) as db:
            return setup.establish(
                db,
                self.actor,
                {
                    "group_id": -1,
                    "start_year": 2020,
                    "sources": [],
                    "automatic": False,
                    **changes,
                },
            )

    def row(self, table="sync_jobs"):
        with connect(self.path) as db:
            return dict(
                db.execute(
                    "SELECT * FROM " + table + " ORDER BY id DESC LIMIT 1"
                ).fetchone()
            )

    def publish(self, database, job, pages):
        works = {w["id"]: w for page in pages for w in page["results"]}
        from datetime import datetime, timezone

        with connect(database) as db:
            added = sum(
                merge_source(
                    db,
                    normalize(
                        w, "test-partition", datetime.now(timezone.utc).isoformat()
                    ),
                )["added"]
                for w in works.values()
            )
        return {
            "batch": "test-partition",
            "papers": len(works),
            "added": added,
            "updated": len(works) - added,
        }

    def test_empty_library_year_scope_repeated_submit_and_no_implicit_update(self):
        first = self.create()
        second = self.create()
        self.assertEqual(first["key"], second["key"])
        self.assertTrue(second["reused"])
        job = self.row()
        self.assertEqual(
            (job["day"], job["window_end"], job["end_day"]),
            ("2020-01-01", "2020-01-31", "2020-02-02"),
        )
        self.assertEqual(job["purpose"], "bootstrap")
        self.assertFalse(setup.baseline_ready(self.row("sync_plans")))
        self.assertEqual(self.row("sync_plans")["schedule_enabled"], 0)
        with self.assertRaises(ValueError):
            self.create(start_year=2019)
        with self.assertRaises(ValueError):
            self.create(sources=["invalid"])
        self.assertEqual(
            setup.window_end("2020-02-01", "2020-03-01", "month"), "2020-02-29"
        )

    def test_two_partitions_quota_process_restart_and_daily_handoff(self):
        self.create()
        items = [work(1, "2020-01-01"), work(2, "2020-01-15"), work(3, "2020-02-02")]

        class Client:
            waited = False

            def get(client, url):
                params = parse_qs(urlsplit(url).query)
                filters = params["filter"][0]
                start = filters.split("from_publication_date:")[1][:10]
                end = filters.split("to_publication_date:")[1][:10]
                number = int(params.get("page", ["1"])[0])
                match = [w for w in items if start <= w["publication_date"] <= end]
                if number == 2 and not client.waited:
                    client.waited = True
                    raise DeferredRequest("测试额度等待", time.time() + 3600)
                result = match[number - 1 : number]
                return {
                    "results": result,
                    "meta": {"count": len(match), "next_cursor": None},
                }

        client = Client()
        runner = UpdateWorker(self.path, client, self.publish)
        runner.step()
        runner.step()
        self.assertEqual(self.row()["state"], "waiting_quota")
        self.assertIsNone(self.row("sync_plans")["completed_day"])
        with connect(self.path) as db:
            db.execute("UPDATE sync_jobs SET next_run=0")
        runner = UpdateWorker(self.path, client, self.publish)
        runner.step()
        self.assertEqual(self.row()["state"], "processing")
        runner.step()
        self.assertEqual(self.row("sync_plans")["completed_day"], "2020-01-31")
        self.assertEqual(self.row()["day"], "2020-02-01")
        runner.step()
        runner.step()
        self.assertEqual(self.row()["state"], "complete")
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM papers").fetchone()[0], 3)
            self.assertEqual(
                db.execute("SELECT count(*) FROM sync_pages").fetchone()[0], 0
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM sync_days").fetchone()[0], 33
            )
            self.assertTrue(
                setup.baseline_ready(
                    dict(db.execute("SELECT * FROM sync_plans").fetchone())
                )
            )
            db.execute("UPDATE sync_plans SET schedule_enabled=1")
        runner.schedule()  # same day doesn't immediately repeat the baseline
        self.assertEqual(self.row()["id"], 1)
        with patch("papertrail.admin_store.yesterday", return_value="2020-02-03"):
            runner.schedule()
        self.assertEqual(self.row()["end_day"], "2020-02-03")
        self.assertEqual(self.row()["id"], 2)

    def test_big_month_splits_before_checkpoint_not_before_missing_data(self):
        self.create()

        class Client:
            def get(self, url):
                return {"results": [], "meta": {"count": 6000, "next_cursor": "next"}}

        UpdateWorker(self.path, Client(), self.publish).step()
        self.assertEqual(self.row()["window_end"], "2020-01-16")
        self.assertEqual(self.row()["cursor"], "*")
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM sync_pages").fetchone()[0], 0
            )
        self.assertIsNone(self.row("sync_plans")["completed_day"])

    def test_publish_failure_pause_resume_keeps_raw_and_no_false_coverage(self):
        self.create()

        class Client:
            def get(self, url):
                return {
                    "results": [work(1, "2020-01-15")],
                    "meta": {"count": 1, "next_cursor": None},
                }

        def fail(*args):
            raise ValueError("测试处理失败")

        runner = UpdateWorker(self.path, Client(), fail)
        runner.step()
        runner.step()
        self.assertEqual(self.row()["state"], "failed")
        self.assertIsNone(self.row("sync_plans")["completed_day"])
        with connect(self.path) as db:
            repo.control(db, 1, "pause")
            self.assertEqual(
                db.execute("SELECT count(*) FROM sync_pages").fetchone()[0], 1
            )
        UpdateWorker(self.path, Client(), self.publish).step()
        self.assertEqual(self.row()["state"], "paused")
        with connect(self.path) as db:
            repo.control(db, 1, "resume")
        UpdateWorker(self.path, Client(), self.publish).step()
        self.assertEqual(self.row("sync_plans")["completed_day"], "2020-01-31")

    def test_history_rotation_only_moves_on_success(self):
        self.create()
        with connect(self.path) as db:
            db.execute("UPDATE sync_jobs SET state='complete'")
            db.execute("UPDATE sync_plans SET completed_day='2020-02-02'")
            plan = dict(db.execute("SELECT * FROM sync_plans").fetchone())
            job = setup.schedule_history(db, plan, self.actor)
            self.assertEqual(job["start_day"], "2020-01-01")
            self.assertEqual(job["end_day"], "2020-01-31")
            self.assertEqual(
                db.execute("SELECT history_day FROM sync_plans").fetchone()[0],
                "2020-01-01",
            )
            setup.finish_history(db, {**job, "purpose": "recheck"})
            self.assertEqual(
                db.execute("SELECT history_day FROM sync_plans").fetchone()[0],
                "2020-02-01",
            )

    def test_new_database_keeps_only_accounts_and_key_settings_not_papers_or_plans(
        self,
    ):
        self.create()
        credentials.save(self.path, self.actor, "test-only-secret-key")
        with connect(self.path) as db:
            merge_source(
                db, normalize(work(1, "2020-01-01"), "test", "2026-10-23T00:00:00Z")
            )
        fresh = Path(self.temp.name) / "中文 目录" / "fresh.db"
        result = setup.new_database(fresh, self.path)
        self.assertEqual(result["papers"], 0)
        self.assertEqual(
            credentials.resolve(fresh, self.actor).key, "test-only-secret-key"
        )
        with connect(fresh) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM accounts").fetchone()[0], 1
            )
            self.assertEqual(db.execute("SELECT count(*) FROM papers").fetchone()[0], 0)
            self.assertEqual(
                db.execute("SELECT count(*) FROM sync_jobs").fetchone()[0], 0
            )
        with self.assertRaises(FileExistsError):
            setup.new_database(fresh, self.path)

    def test_later_target_import_resolves_previous_reference_by_alias(self):
        with connect(self.path) as db:
            first = merge_source(
                db, normalize(work(1, "2020-01-01"), "test", "2026-10-23T00:00:00Z")
            )["paper_id"]
            db.execute(
                "INSERT INTO paper_references VALUES(?,?,NULL,NULL)",
                (first, "https://openalex.org/W2"),
            )
            second = merge_source(
                db, normalize(work(2, "2020-01-01"), "test", "2026-10-23T00:00:00Z")
            )["paper_id"]
            self.assertEqual(
                db.execute("SELECT target_paper_id FROM paper_references").fetchone()[
                    0
                ],
                second,
            )

    def test_quarantine_manifest_replays_without_hiding_bad_core_records(self):
        from papertrail.data_contract import write_batch

        raw = Path(self.temp.name) / "raw"
        record = normalize(work(1, "2020-01-01"), "test", "2026-10-23T00:00:00Z")
        rejected = [{"source_id": "W2", "reason": "缺少题名"}]
        manifest = write_batch(
            raw, [record], {"results": [work(1, "2020-01-01"), {"id": "W2"}]}, rejected
        )
        self.assertEqual(manifest["input_records"], 2)
        self.assertEqual(manifest["quarantined"], 1)
        (raw / "quarantine.json").write_text("[]")
        with self.assertRaises(ValueError):
            write_batch(
                raw,
                [record],
                {"results": [work(1, "2020-01-01"), {"id": "W2"}]},
                rejected,
            )

    def test_invalid_core_is_archived_but_never_enqueued_as_a_valid_paper(self):
        from papertrail.admin_publish import publish_day

        self.create()
        job = {**self.row(), "group_id": -1}
        body = {
            "results": [{**work(1, "2020-01-15"), "title": None}],
            "meta": {"count": 1},
            "_papertrail_observed_at": 1792700000,
        }
        with (
            patch("papertrail.runtime.project_root", return_value=Path(self.temp.name)),
            patch("papertrail.ingest.pilot.ensure_hdfs"),
            patch("papertrail.ingest.workflow.upload"),
            patch(
                "papertrail.admin_publish.hdfs_path",
                return_value="hdfs://validation/papertrail/batch",
            ),
        ):
            result = publish_day(self.path, job, [body])
            self.assertEqual(result["papers"], 0)
            self.assertEqual(result["quarantined"], 1)
            self.assertEqual(publish_day(self.path, job, [body]), result)
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM papers").fetchone()[0], 0)
