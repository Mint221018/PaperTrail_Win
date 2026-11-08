"""排队恢复与维度统计性能修复的回归：错误轮询不能终止调度循环。"""

import json, sqlite3, unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from papertrail.admin_tasks import UpdateWorker
from papertrail.enrichment_worker import active_leases
from papertrail.store import connect
from papertrail.topic_repository import TopicRepository
import test_topics_039 as base


class SchedulerTests(unittest.TestCase):
    def test_poll_failure_does_not_kill_loop(self):
        event = SimpleNamespace(
            is_set=Mock(side_effect=[False, False, True]), wait=Mock()
        )
        worker = SimpleNamespace(
            stop_event=event,
            tick=Mock(),
            enrichment=SimpleNamespace(
                busy=Mock(
                    side_effect=[sqlite3.OperationalError("database is locked"), False]
                )
            ),
        )
        with self.assertLogs(level="WARNING"):
            UpdateWorker.loop(worker)
        self.assertEqual(worker.tick.call_count, 2)
        self.assertEqual(event.wait.call_args_list[0].args, (1.0,))


class QueryTests(unittest.TestCase):
    setUp = base.TopicTests.setUp
    tearDown = base.TopicTests.tearDown

    def test_dimensions_preserve_corrections_without_whole_row_scan(self):
        with connect(self.path) as db:
            db.execute(
                "INSERT INTO corrections VALUES(?,?,?,?)", ("p000", "year", "2024", 1)
            )
            db.execute(
                "INSERT INTO corrections VALUES(?,?,?,?)",
                ("p000", "topic", json.dumps("Reviewed topic"), 1),
            )
            db.execute(
                "INSERT INTO corrections VALUES(?,?,?,?)", ("p001", "topic", "null", 1)
            )
            db.execute(
                "INSERT INTO corrections VALUES(?,?,?,?)", ("p002", "topic", '""', 1)
            )
            repo = TopicRepository(db)
            data = repo.settings()
            self.assertEqual(
                {r["year"]: r["count"] for r in data["years"]}, {2025: 29, 2024: 1}
            )
            self.assertEqual(
                {r["value"]: r["count"] for r in data["topics"]},
                {"Synthetic topic": 28, "Reviewed topic": 1, "__missing__": 1},
            )
            plan = " ".join(
                str(tuple(r))
                for r in db.execute(
                    "EXPLAIN QUERY PLAN " + repo.dimension_source("year")
                )
            )
            self.assertIn("COVERING INDEX", plan)

    def test_busy_probe_never_writes_or_reclaims_leases(self):
        from contextlib import contextmanager

        statements = []

        @contextmanager
        def monitored(_):
            with connect(self.path) as db:
                db.set_trace_callback(statements.append)
                yield db

        with patch("papertrail.enrichment_worker.connect", monitored):
            self.assertFalse(active_leases(self.path))
        self.assertFalse(
            any(
                q.lstrip().upper().startswith(("UPDATE", "DELETE", "INSERT"))
                for q in statements
            )
        )

    def test_dead_and_expired_leases_do_not_block_recycling(self):
        import time
        from papertrail.enrichment_store import enqueue

        with connect(self.path) as db:
            job = enqueue(db, self.admin["id"], ["arxiv"], paper_ids=["p000"])
            db.execute(
                "UPDATE enrichment_items SET lease='test',lease_pid=123,lease_until=? WHERE job_id=?",
                (time.time() + 1000, job["id"]),
            )
        with patch(
            "papertrail.enrichment_worker.os.kill", side_effect=ProcessLookupError
        ):
            self.assertFalse(active_leases(self.path))
        with patch("papertrail.enrichment_worker.os.kill"):
            self.assertTrue(active_leases(self.path))
        with connect(self.path) as db:
            db.execute(
                "UPDATE enrichment_items SET lease_until=0 WHERE job_id=?", (job["id"],)
            )
        with patch("papertrail.enrichment_worker.os.kill") as probe:
            self.assertFalse(active_leases(self.path))
            probe.assert_not_called()
