"""隔离验证300篇补全、额度等待、重启、失败重试与管理员权限，不访问外部来源。"""

import hashlib
import tempfile
import time
import unittest
from pathlib import Path

from papertrail import auth, admin_store, admin_service, enrichment_store as repo
from papertrail.enrichment_worker import EnrichmentWorker
from papertrail.store import connect
from papertrail.source_budget import DeferredRequest


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="papertrail-queue-test-")
        self.path = Path(self.temp.name) / "test.db"
        with connect(self.path) as db:
            auth.initialize(db)
            admin_store.initialize(db)
            self.admin = auth.create_account(
                db, "admin", "test-password-admin", "admin"
            )
            self.reader = auth.create_account(db, "reader", "test-password-reader")
            self.ids = []
            for i in range(300):
                pid = hashlib.sha256(str(i).encode()).hexdigest()
                self.ids.append(pid)
                db.execute(
                    "INSERT INTO papers VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (
                        pid,
                        f"Paper {i}",
                        2026,
                        "2026-10-22",
                        None,
                        "[]",
                        None,
                        "Abstract",
                        "AI",
                        f"https://openalex.org/W{i}",
                    ),
                )

    def tearDown(self):
        self.temp.cleanup()

    def create(self, **kwargs):
        with connect(self.path) as db:
            return repo.enqueue(db, self.admin["id"], list(repo.STAGES), **kwargs)

    def job(self, identity=1):
        with connect(self.path) as db:
            return repo.job_view(db, identity)

    def test_300_scope_checkpoints_failure_retry_and_archive(self):
        job = self.create()
        self.assertEqual(job["paper_count"], 300)
        self.assertEqual(job["total"], 1200)
        self.assertEqual(self.create()["id"], job["id"])
        calls = []
        failed = self.ids[8]

        class Operations:
            def run(ops, stage, pid, work, retry=False):
                calls.append((pid, stage, retry))
                if pid == failed and stage == "references" and not retry:
                    raise ValueError("test-only failure")
                return {
                    "state": (
                        "missing" if pid == failed and stage == "arxiv" else "complete"
                    ),
                    "reason": (
                        "来源未提供" if pid == failed and stage == "arxiv" else "已完成"
                    ),
                }

        archives = []

        def archive(db, identity):
            archives.append(identity)
            return {"path": "hdfs://fixture/enrichment/test"}

        worker = EnrichmentWorker(self.path, Operations(), archive)
        for _ in range(250):
            self.assertTrue(worker.step())
        self.assertEqual(self.job()["done"], 250)
        # 新建工作器模拟进程重启，已完成项不能重跑。
        worker = EnrichmentWorker(self.path, Operations(), archive)
        while worker.step():
            pass
        self.assertEqual(len(calls), 900)
        self.assertEqual(len(set((p, s) for p, s, r in calls)), 900)
        self.assertEqual(self.job()["state"], "completed_with_gaps")
        self.assertEqual(self.job()["failed"], 1)
        with connect(self.path) as db:
            repo.control(db, 1, "retry_failed")
        while worker.step():
            pass
        self.assertEqual(len(calls), 901)
        self.assertEqual(calls[-1], (failed, "references", True))
        self.assertEqual(self.job()["failed"], 0)
        self.assertEqual(self.job()["missing"], 1)
        self.assertEqual(archives, [1, 1])

    def test_quota_wait_pause_during_request_and_resume(self):
        self.create(paper_ids=[self.ids[0]])
        calls = []
        path = self.path

        class Operations:
            def run(ops, stage, pid, work, retry=False):
                calls.append(stage)
                if len(calls) == 1:
                    raise DeferredRequest("额度恢复后自动继续", time.time() + 3600)
                if len(calls) == 2:
                    with connect(path) as db:
                        repo.control(db, 1, "pause")
                return {"state": "complete", "reason": "已完成"}

        ops = Operations()
        worker = EnrichmentWorker(self.path, ops, lambda *a: {"path": "fixture"})
        worker.step()
        self.assertEqual(self.job()["state"], "working")
        self.assertEqual(self.job()["done"], 0)
        # 书目来源等待不再阻塞独立的下载通道。
        with connect(self.path) as db:
            db.execute(
                "UPDATE enrichment_items SET next_run=? WHERE stage IN ('arxiv','published')",
                (time.time() + 3600,),
            )
        self.assertFalse(worker.step())
        self.assertEqual(calls, ["references"])
        with connect(self.path) as db:
            db.execute("UPDATE enrichment_jobs SET next_run=0")
            db.execute("UPDATE enrichment_items SET next_run=0")
        worker.step()
        self.assertEqual(self.job()["state"], "paused")
        self.assertEqual(self.job()["done"], 1)
        self.assertFalse(worker.step())
        with connect(self.path) as db:
            repo.control(db, 1, "resume")
        worker = EnrichmentWorker(self.path, ops, lambda *a: {"path": "fixture"})
        while worker.step():
            pass
        self.assertEqual(calls, ["references", "references", "arxiv", "published"])
        self.assertEqual(self.job()["state"], "complete")

    def test_archive_failure_can_retry_without_running_success_items(self):
        self.create(paper_ids=[self.ids[0]])
        calls = []

        class Operations:
            def run(ops, stage, pid, work, retry=False):
                calls.append(stage)
                return {"state": "complete", "reason": "已完成"}

        def broken(*args):
            raise OSError("test archive outage")

        worker = EnrichmentWorker(self.path, Operations(), broken)
        while worker.step():
            pass
        self.assertEqual(self.job()["state"], "failed")
        self.assertEqual(len(calls), 3)
        with connect(self.path) as db:
            repo.control(db, 1, "retry_failed")
        worker.archiver = lambda *args: {"path": "fixture"}
        worker.step()
        self.assertEqual(self.job()["state"], "complete")
        self.assertEqual(len(calls), 3)

    def test_selection_permissions_and_plan_changes(self):
        with connect(self.path) as db:
            with self.assertRaises(auth.AccessError):
                admin_service.post(
                    db, self.reader, "/api/admin/enrichment", {"sources": ["arxiv"]}
                )
            with self.assertRaises(ValueError):
                repo.enqueue(db, self.admin["id"], ["dblp"])
            with self.assertRaises(ValueError):
                repo.enqueue(db, self.admin["id"], ["arxiv"], paper_ids=["unknown"])
            plan = admin_service.post(
                db,
                self.admin,
                "/api/admin/plan",
                {
                    "group_id": 1702,
                    "start_day": admin_store.yesterday(),
                    "sources": ["arxiv"],
                },
            )
            self.assertEqual(plan["sources"], ["arxiv"])
            admin_service.post(
                db,
                self.admin,
                "/api/admin/plan-sources",
                {"plan_id": plan["id"], "sources": ["references", "published"]},
            )
            self.assertEqual(
                db.execute("SELECT sources_json FROM sync_plans").fetchone()[0],
                '["references", "published"]',
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM enrichment_jobs").fetchone()[0], 0
            )

    def test_same_input_snapshot_and_latest_public_status(self):
        from papertrail.details import paper_details

        with connect(self.path) as db:
            repo.remember(
                db, [{"id": "https://openalex.org/W0", "title": "Original snapshot"}]
            )
        self.create(paper_ids=[self.ids[0]])
        with connect(self.path) as db:
            repo.remember(
                db, [{"id": "https://openalex.org/W0", "title": "Later update"}]
            )
            self.assertIn(
                "Original snapshot",
                db.execute("SELECT work_json FROM enrichment_papers").fetchone()[0],
            )
            db.execute(
                "UPDATE enrichment_items SET state='missing',reason='来源未提供参考文献' WHERE stage='references'"
            )
            statuses = paper_details(db, self.ids[0])["enrichment_status"]
            self.assertEqual(
                next(x for x in statuses if x["stage"] == "references")["reason"],
                "来源未提供参考文献",
            )

    def test_metadata_publish_automatically_enqueues_frozen_selected_sources(self):
        from papertrail.admin_tasks import UpdateWorker

        day = admin_store.yesterday()
        with connect(self.path) as db:
            plan = admin_store.create_plan(db, 1702, day, ["references"])
            task = admin_store.enqueue(db, plan["id"], self.admin["id"])
            # 计划后续改为下载，不应偷偷扩大已创建任务的来源范围。
            db.execute("UPDATE sync_plans SET sources_json='[\"arxiv\"]'")

        class Client:
            def get(client, url):
                return {
                    "meta": {"count": 1},
                    "results": [
                        {
                            "id": "https://openalex.org/W0",
                            "publication_date": day,
                            "primary_topic": {"subfield": {"id": "1702"}},
                            "referenced_works": [],
                        }
                    ],
                }

        def publish(database, job, pages):
            return {"batch": "test-only", "papers": 1}

        class Operations:
            def run(ops, stage, pid, work, retry=False):
                self.assertEqual(stage, "references")
                self.assertEqual(work["id"], "https://openalex.org/W0")
                return {"state": "missing", "reason": "来源未提供"}

        worker = UpdateWorker(self.path, Client(), publish)
        worker.enrichment = EnrichmentWorker(
            self.path, Operations(), lambda *args: {"path": "fixture"}
        )
        worker.tick()
        worker.tick()
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT state FROM sync_jobs").fetchone()[0], "complete"
            )
            self.assertEqual(
                db.execute("SELECT completed_day FROM sync_plans").fetchone()[0], day
            )
            job = repo.job_view(db, 1)
            self.assertEqual(job["sources"], ["references"])
            self.assertEqual(job["parent_sync_job"], task["id"])
            self.assertEqual(job["paper_count"], 1)
            self.assertEqual(job["missing"], 1)

    def test_waiting_one_source_does_not_block_other_papers_and_errors_are_bounded(
        self,
    ):
        self.create(paper_ids=self.ids[:2])
        blocked = min(self.ids[:2])
        seen = []

        class Operations:
            def run(ops, stage, pid, work, retry=False):
                seen.append((pid, stage))
                if pid == blocked and stage == "arxiv":
                    error = DeferredRequest(
                        "来源503", time.time() + 60, "waiting_source"
                    )
                    error.transient_failure = True
                    raise error
                return {"state": "complete", "reason": "已完成"}

        worker = EnrichmentWorker(
            self.path, Operations(), lambda *args: {"path": "fixture"}
        )
        for _ in range(9):
            worker.step()
        self.assertIn((blocked, "references"), seen)
        self.assertTrue(all((pid, "references") in seen for pid in self.ids[:2]))
        self.assertEqual(self.job()["done"], 7)
        self.assertEqual(self.job()["state"], "waiting_source")
        for _ in range(2):
            with connect(self.path) as db:
                db.execute("UPDATE enrichment_jobs SET next_run=0")
                db.execute("UPDATE enrichment_items SET next_run=0")
            worker.step()
        while worker.step():
            pass
        self.assertEqual(self.job()["state"], "completed_with_gaps")
        self.assertEqual(self.job()["failed"], 1)
        self.assertEqual(seen.count((blocked, "arxiv")), 3)
