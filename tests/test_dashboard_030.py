"""控制台优化：只读缓存、无全表相关扫描、SQL分页和权限边界的隔离验证。"""

import os
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from papertrail import auth, admin_store, admin_runs, admin_history, admin_service, enrichment_store
from papertrail.auth import AccessError
from papertrail.dashboard_statistics import StatisticsCache
from papertrail.enrichment_store import coverage_metrics
from papertrail.paper_repository import merge_source
from papertrail.store import connect


def settled(cache, path, timeout=3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with cache.lock:
            busy = cache.busy
        if not busy:
            return cache.snapshot(path)
        time.sleep(.005)
    raise AssertionError("background statistics did not finish")


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pt030-cache-")
        self.path = Path(self.temp.name) / "one.db"
        with sqlite3.connect(self.path) as db:
            db.execute("create table counts(n integer)")
            db.execute("insert into counts values(2)")
        self.now = [100.]

    def tearDown(self):
        self.temp.cleanup()

    def test_cold_requests_do_not_wait_and_share_one_loader(self):
        entered, release = threading.Event(), threading.Event()
        calls = []
        def loader(db):
            calls.append(1); entered.set(); release.wait(2)
            return {"papers": db.execute("select n from counts").fetchone()[0]}
        cache = StatisticsCache(loader, clock=lambda: self.now[0])
        start = time.monotonic()
        first = cache.snapshot(self.path)
        self.assertLess(time.monotonic()-start, .5)
        self.assertIsNone(first["value"])
        self.assertTrue(entered.wait(1))
        try:
            for _ in range(20):
                self.assertIsNone(cache.snapshot(self.path)["value"])
            self.assertEqual(len(calls), 1)
        finally:
            release.set()
        self.assertEqual(settled(cache, self.path)["value"], {"papers": 2})

    def test_expired_statistics_keep_previous_value_while_refreshing(self):
        calls = []
        def loader(db):
            calls.append(1)
            return {"papers": len(calls)}
        cache = StatisticsCache(loader, clock=lambda: self.now[0])
        cache.snapshot(self.path); settled(cache, self.path)
        self.now[0] += 31
        second = cache.snapshot(self.path)
        self.assertEqual(second["value"], {"papers": 1})
        self.assertTrue(second["refreshing"])
        self.assertEqual(settled(cache, self.path)["value"], {"papers": 2})

    def test_failure_retains_old_result_and_scrubs_exception(self):
        def loader(db):
            if self.now[0] > 100:
                raise RuntimeError("untrusted-secret-like-fixture")
            return {"papers": 2}
        cache = StatisticsCache(loader, clock=lambda: self.now[0])
        cache.snapshot(self.path); settled(cache, self.path)
        self.now[0] += 31
        cache.snapshot(self.path)
        state = settled(cache, self.path)
        self.assertEqual(state["value"], {"papers": 2})
        self.assertEqual(state["observed_at"], 100)
        self.assertNotIn("untrusted", str(state))
        self.assertIsNotNone(state["error"])

    def test_loader_cannot_write_and_failure_has_retry_backoff(self):
        calls = []
        def loader(db):
            calls.append(1)
            db.execute("insert into counts values(99)")
        cache = StatisticsCache(loader, clock=lambda: self.now[0])
        cache.snapshot(self.path)
        state = settled(cache, self.path)
        self.assertIsNone(state["value"])
        for _ in range(5):
            cache.snapshot(self.path)
        self.assertEqual(len(calls), 1)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("select count(*) from counts").fetchone()[0], 1)

    def test_databases_do_not_share_statistics(self):
        other = Path(self.temp.name) / "two.db"
        with sqlite3.connect(other) as db:
            db.execute("create table counts(n integer)")
            db.execute("insert into counts values(7)")
        cache = StatisticsCache(lambda db: db.execute("select n from counts").fetchone()[0])
        cache.snapshot(self.path); self.assertEqual(settled(cache, self.path)["value"], 2)
        cache.snapshot(other); self.assertEqual(settled(cache, other)["value"], 7)


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pt030-dashboard-")
        self.path = Path(self.temp.name) / "isolated.db"
        self.env = patch.dict(os.environ, {"PAPERTRAIL_PROJECT_ROOT": self.temp.name, "OPENALEX_API_KEY": ""})
        self.env.start()
        with connect(self.path) as db:
            auth.initialize(db); admin_store.initialize(db)
            self.admin = auth.create_account(db, "fixture", "test-password-only", "admin")
            self.ids = []
            for i in range(5):
                row = merge_source(db, {"source": "openalex", "source_record_id": f"https://openalex.org/W{i}",
                    "batch_id": "test", "collected_at": "2026-10-26T00:00:00Z",
                    "title": f"Test graph learning {i}", "year": 2023})
                self.ids.append(row["paper_id"])

    def tearDown(self):
        self.env.stop(); self.temp.cleanup()

    def test_coverage_set_matches_reference_and_deduplicates_attempts(self):
        with connect(self.path) as db:
            job = enrichment_store.enqueue(db, self.admin["id"], ["arxiv"], paper_ids=self.ids[:3])
            db.execute("update enrichment_items set state='failed' where paper_id in (?,?)", (self.ids[0], self.ids[2]))
            db.execute("insert into paper_assets(paper_id,status) values(?,'complete')", (self.ids[0],))
            db.execute("insert into paper_assets(paper_id,status) values(?,'unavailable')", (self.ids[1],))
            reference = db.execute("""select count(*) from papers p where not exists
                (select 1 from enrichment_items i where i.paper_id=p.paper_id and i.stage='arxiv' and i.state!='pending')
                and not exists(select 1 from paper_assets a where a.paper_id=p.paper_id)""").fetchone()[0]
            self.assertEqual(coverage_metrics(db)["unattempted_arxiv"], reference)
            self.assertEqual(reference, 2)
            plan = " ".join(row[3] for row in db.execute("explain query plan select * from enrichment_items where paper_id=? and stage='arxiv'", (self.ids[0],)))
            self.assertIn("enrichment_paper_stage", plan)

    def test_summary_does_not_run_heavy_statistics_or_parse_source_pages(self):
        with connect(self.path) as db:
            with patch("papertrail.dashboard_statistics.collect_statistics", side_effect=AssertionError("heavy")), patch("papertrail.enrichment_store.overview", side_effect=AssertionError("heavy")):
                data = admin_service.get(db, self.admin, "/api/admin/summary", {})
            self.assertEqual(data["paper_count"], 5)
            self.assertNotIn("enrichment", data)

    def test_new_read_endpoints_still_require_admin(self):
        with connect(self.path) as db:
            for route in ["summary", "configuration", "sources", "statistics"]:
                with self.assertRaises(AccessError):
                    admin_service.get(db, {"id": 2, "role": "user"}, "/api/admin/"+route, {})

    def test_history_summarizes_only_requested_page(self):
        with connect(self.path) as db:
            for i in range(80):
                db.execute("insert into admin_runs(actor,kind,state,sources,created,updated) values(?,'enrich','complete','[]',?,?)", (self.admin["id"], i+1, i+1))
            with patch("papertrail.admin_history.summary", wraps=admin_history.summary) as summarized:
                result = admin_history.page(db, {"offset": ["20"], "limit": ["3"]})
            self.assertEqual(result["total"], 80)
            self.assertEqual(summarized.call_count, 3)

    def test_sql_filtering_matches_existing_parent_and_source_semantics(self):
        with connect(self.path) as db:
            for i, state in enumerate(["complete", "paused", "failed", "queued", "waiting_quota"]):
                actor = auth.create_account(db, "state"+str(i), "test-password-only", "admin")["id"]
                db.execute("insert into admin_runs(actor,kind,state,sources,created,updated) values(?,'enrich',?,'[\"references\"]',?,?)", (actor, state, 100+i, 100+i))
            plan = admin_store.create_plan(db, 1702, "2023-01-01", ["arxiv"])
            job = admin_store.enqueue(db, plan["id"], self.admin["id"], start="2023-01-01", end="2023-01-01")
            enrichment_store.enqueue(db, self.admin["id"], ["arxiv"], paper_ids=self.ids[:1], parent_sync_job=job["id"])
            baseline = [admin_history.summary(db, k, row) for k, row in admin_history.roots(db)]
            for source in ["", "OpenAlex", "references", "arxiv", "DBLP"]:
                for state in ["", "active", "complete", "paused", "failed", "waiting_quota"]:
                    expected = [item for item in baseline if (not source or source in item["sources"]) and
                        (not state or (item["state"] not in admin_runs.TERMINAL if state=="active" else item["state"]==state))]
                    expected.sort(key=lambda item:(item["created"],item["key"]),reverse=True)
                    actual = admin_history.page(db, {"source":[source],"state":[state],"limit":["100"]})
                    self.assertEqual([r["key"] for r in actual["items"]], [r["key"] for r in expected], (source,state))


    def test_data_management_does_not_calculate_unused_topic_facets(self):
        with connect(self.path) as db:
            with patch("papertrail.search.PaperSearchService.facets", side_effect=AssertionError("unused full facets")):
                data = admin_service.get(db, self.admin, "/api/admin/data-papers", {"limit": ["2"]})
            self.assertEqual(data["total"], 5)
            self.assertEqual(len(data["items"]), 2)
            self.assertEqual(data["facets"], [])
