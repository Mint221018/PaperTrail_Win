"""一键编排与历史分组的行为测试，全部使用隔离库和可控操作，不访问外部服务。"""

import json, tempfile, unittest, time
from pathlib import Path
from papertrail import (
    auth,
    admin_store,
    admin_runs as runs,
    admin_history as history,
    enrichment_store as enrich,
)
from papertrail.enrichment_worker import EnrichmentWorker
from papertrail.store import connect


class AdminRunsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "app.db"
        with connect(self.path) as db:
            auth.initialize(db)
            admin_store.initialize(db)
            self.admin = auth.create_account(
                db, "admin", "test-password-admin", "admin"
            )

    def tearDown(self):
        self.temp.cleanup()

    def papers(self, n):
        with connect(self.path) as db:
            for i in range(n):
                db.execute(
                    "INSERT INTO papers VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (
                        f"{i:064x}",
                        "Paper " + str(i),
                        2025,
                        None,
                        None,
                        "[]",
                        None,
                        None,
                        None,
                        "https://openalex.org/W" + str(i),
                    ),
                )

    def test_one_click_automatically_covers_more_than_one_batch_and_repeat_reuses_steps(
        self,
    ):
        self.papers(301)
        with connect(self.path) as db:
            runs.save_preferences(db, self.admin["id"], ["references"])
            first = runs.start(db, self.admin["id"], "enrich")
            self.assertEqual(
                runs.start(db, self.admin["id"], "enrich")["key"], first["key"]
            )
        calls = []

        class Operations:
            def run(self, stage, pid, work, retry=False):
                calls.append(pid)
                return {"state": "complete", "reason": "已有书目"}

        worker = EnrichmentWorker(
            self.path, Operations(), lambda db, j: {"path": "hdfs://fixture/" + str(j)}
        )
        for _ in range(350):
            runs.step(self.path)
            worker.step()
        self.assertEqual(len(calls), 301)
        with connect(self.path) as db:
            run = db.execute("SELECT * FROM admin_runs").fetchone()
            self.assertEqual(run["state"], "complete")
            self.assertEqual(run["processed"], 301)
            self.assertEqual(
                db.execute("SELECT count(*) FROM enrichment_jobs").fetchone()[0], 2
            )
            self.assertEqual(history.page(db, {})["total"], 1)
            self.assertEqual(len(history.detail(db, first["key"])["steps"]), 2)
            second = runs.start(db, self.admin["id"], "enrich")
        for _ in range(5):
            runs.step(self.path)
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM enrichment_jobs").fetchone()[0], 2
            )
            self.assertEqual(
                history.detail(db, second["key"])["task"]["state"], "complete"
            )

    def test_update_reuses_paused_task_without_resuming_and_controls_propagate(self):
        with connect(self.path) as db:
            plan = admin_store.create_plan(db, 1702, admin_store.yesterday())
            old = admin_store.enqueue(db, plan["id"], self.admin["id"])
            admin_store.control(db, old["id"], "pause")
            run = runs.start(db, self.admin["id"], "update")
            self.assertEqual(
                json.loads(db.execute("SELECT sources FROM admin_runs").fetchone()[0]),
                [],
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM sync_jobs").fetchone()[0], 1
            )
        runs.step(self.path)
        with connect(self.path) as db:
            self.assertEqual(history.detail(db, run["key"])["task"]["state"], "paused")
            runs.control(db, "run", 1, "resume")
            self.assertEqual(
                db.execute("SELECT state FROM sync_jobs").fetchone()[0], "fetching"
            )
            runs.control(db, "run", 1, "pause")
            self.assertEqual(
                db.execute("SELECT state FROM sync_jobs").fetchone()[0], "paused"
            )

    def test_history_has_no_50_job_truncation_and_rejects_bad_filters(self):
        with connect(self.path) as db:
            for i in range(61):
                db.execute(
                    "INSERT INTO admin_runs(actor,kind,state,sources,created,updated) VALUES(?,'enrich','complete','[]',?,?)",
                    (self.admin["id"], i + 1, i + 1),
                )
            page = history.page(db, {"offset": ["50"], "limit": ["10"]})
            self.assertEqual(page["total"], 61)
            self.assertEqual(len(page["items"]), 10)
            self.assertNotEqual(
                page["items"][0]["key"], history.page(db, {})["items"][0]["key"]
            )
            for query in (
                {"offset": ["-1"]},
                {"kind": ["bad"]},
                {"source": ["bad"]},
                {"start": ["2026-10-23"], "end": ["2026-10-22"]},
            ):
                with self.assertRaises(ValueError):
                    history.page(db, query)

    def test_history_groups_legacy_child_and_preserves_standalone_jobs(self):
        self.papers(1)
        with connect(self.path) as db:
            plan = admin_store.create_plan(db, 1702, admin_store.yesterday())
            parent = admin_store.enqueue(db, plan["id"], self.admin["id"])
            child = enrich.enqueue(
                db,
                self.admin["id"],
                ["references"],
                paper_ids=["0" * 64],
                parent_sync_job=parent["id"],
            )
            self.assertEqual(history.page(db, {})["total"], 1)
            self.assertEqual(
                len(history.detail(db, "sync:" + str(parent["id"]))["steps"]), 2
            )
            items = enrich.detail(db, child["id"], 0, 1)
            self.assertEqual(items["total"], 1)
            self.assertEqual(len(items["items"]), 1)

    def test_history_backfill_can_precede_plan_start_without_changing_start(self):
        with connect(self.path) as db:
            plan = admin_store.create_plan(db, 1702, admin_store.yesterday())
            job = admin_store.enqueue(
                db,
                plan["id"],
                self.admin["id"],
                "2020-01-01",
                "2020-01-02",
                historical=True,
            )
            self.assertEqual(job["purpose"], "history")
            self.assertEqual(
                db.execute("SELECT start_day FROM sync_plans").fetchone()[0],
                plan["start_day"],
            )

    def test_reusing_older_completed_job_keeps_its_history_and_does_not_claim_new_papers(
        self,
    ):
        with connect(self.path) as db:
            plan = admin_store.create_plan(db, 1702, admin_store.yesterday())
            old = admin_store.enqueue(db, plan["id"], self.admin["id"])
            db.execute(
                "UPDATE sync_jobs SET state='complete',published=42,created=?",
                (time.time() - 2,),
            )
            db.execute(
                "INSERT INTO sync_days VALUES(?,?,?,'published','fixture',?)",
                (
                    plan["id"],
                    admin_store.yesterday(),
                    old["id"],
                    json.dumps({"added": 42}),
                ),
            )
            operation = runs.start(db, self.admin["id"], "update")
            current = history.detail(db, operation["key"])["task"]
            self.assertEqual(current["counts"]["added"], 0)
            self.assertEqual(current["counts"]["reused_tasks"], 1)
            self.assertEqual(history.page(db, {})["total"], 2)
