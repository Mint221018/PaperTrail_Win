"""反向引用隔离验收：游标、方向、年份、循环、限额续跑和证据核验。"""

import json, unittest, os
from urllib.parse import urlsplit, parse_qs
from unittest.mock import patch
import test_citation_tasks_043 as fixture
from papertrail.store import connect
from papertrail.citation_tasks import CitationTaskService
from papertrail.citation_archive import freeze
from papertrail.source_budget import DeferredRequest

OA = fixture.OA


class IncomingClient(fixture.Client):
    def __init__(self):
        super().__init__()
        self.works[2] = fixture.work(2, "Later Graph Models", 2025, [1])
        self.works[3] = fixture.work(3, "Followup Models", 2026, [1])
        self.works[4] = fixture.work(4, "Later Followup", 2026, [2])
        self.reverse = []
        self.bad = False
        self.defer = False

    def get(self, url):
        query = parse_qs(urlsplit(url).query)
        filters = query["filter"][0]
        if not filters.startswith("cites:"):
            return super().get(url)
        self.reverse.append(url)
        if self.defer:
            self.defer = False
            raise DeferredRequest("引用者来源额度等待", 9999999999, "waiting_quota")
        target = int(filters.split(",", 1)[0].split(":W")[1])
        cursor = query["cursor"][0]
        values, next_cursor = (
            ([2], "page2")
            if (target, cursor) == (1, "*")
            else (
                ([3], None)
                if target == 1
                else ([4], None) if target == 2 else ([], None)
            )
        )
        records = [dict(self.works[n]) for n in values]
        if self.bad and target == 1 and cursor == "*":
            records[0]["referenced_works"] = []
        return {
            "results": records,
            "meta": {"next_cursor": next_cursor, "count": len(records)},
        }


class IncomingTests(unittest.TestCase):
    def setUp(self):
        self.case = fixture.CitationTaskTests()
        self.case.setUp()
        self.client = IncomingClient()
        self.case.client = self.client

    def tearDown(self):
        self.case.tearDown()

    def create(self, **values):
        return self.case.create(
            paper_id="a", direction="incoming", year_from=2024, year_to=2026, **values
        )

    def test_one_layer_pages_and_real_edge_direction(self):
        done = self.case.run_job(self.create())
        self.assertEqual(done["state"], "complete")
        self.assertEqual(done["new_edges"], 2)
        self.assertEqual(len(self.client.reverse), 2)
        graph = self.case.graph(paper_id="a", direction="incoming")
        self.assertEqual(len(graph["edges"]), 2)
        self.assertTrue(all(e["target"] == "a" for e in graph["edges"]))
        with connect(self.case.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM papers").fetchone()[0], 2)

    def test_multi_layer_and_archive_contains_reverse_edges(self):
        job = self.case.run_job(self.create(depth=2))
        self.assertEqual(job["new_edges"], 3)
        self.assertEqual(job["visited"], 4)
        with patch.dict(os.environ, {"PAPERTRAIL_PROJECT_ROOT": self.case.temp.name}):
            _, _, manifest = freeze(self.case.path, job["id"], lambda: None)
            self.assertEqual(manifest["counts"]["edges.jsonl"], 3)

    def test_limits_resume_cursor_and_no_duplicate_publish(self):
        job = self.create(max_edges=1)
        limited = self.case.run_job(job)
        self.assertEqual(limited["state"], "limited")
        with connect(self.case.path) as db:
            CitationTaskService(db, self.case.user).control(
                {"id": job["id"], "action": "resume", "max_edges": 10}
            )
        done = self.case.run_job(job)
        self.assertEqual(done["new_edges"], 2)
        self.assertEqual(len(self.client.reverse), 2)

    def test_page_cache_reused_and_direction_not_shared_with_outgoing(self):
        self.case.run_job(self.create())
        count = len(self.client.reverse)
        self.case.run_job(self.create())
        self.assertEqual(len(self.client.reverse), count)
        outgoing = self.case.create(paper_id="a")
        self.assertEqual(outgoing["params"]["direction"], "outgoing")

    def test_quota_wait_preserves_cursor(self):
        self.client.defer = True
        job = self.create()
        self.case.worker.step()
        self.assertEqual(self.case.job(job["id"])["state"], "waiting_quota")
        with connect(self.case.path) as db:
            CitationTaskService(db, self.case.user).control(
                {"id": job["id"], "action": "resume"}
            )
        self.assertEqual(self.case.run_job(job)["new_edges"], 2)

    def test_unproven_reverse_claim_not_published(self):
        self.client.bad = True
        done = self.case.run_job(self.create())
        self.assertEqual(done["state"], "completed_with_gaps")
        self.assertEqual(done["new_edges"], 1)

    def test_bad_year_range_rejected_and_depth_bounded(self):
        with self.assertRaises(ValueError):
            self.case.create(
                paper_id="a", direction="incoming", year_from=2026, year_to=2020
            )
        with self.assertRaises(ValueError):
            self.create(depth=6)

    def test_retry_rechecks_rejected_pages(self):
        self.client.bad = True
        job = self.case.run_job(self.create())
        self.client.bad = False
        with connect(self.case.path) as db:
            CitationTaskService(db, self.case.user).control(
                {"id": job["id"], "action": "retry"}
            )
        done = self.case.run_job(job)
        self.assertEqual(done["state"], "complete")
        self.assertEqual(done["new_edges"], 2)

    def test_out_of_range_citer_not_published(self):
        self.client.works[2]["publication_year"] = 2020
        done = self.case.run_job(self.create())
        self.assertEqual(done["state"], "completed_with_gaps")
        self.assertEqual(done["new_edges"], 1)

    def test_new_source_same_doi_title_conflict_is_not_linked(self):
        self.client.works[2]["doi"] = self.client.works[6]["doi"]
        done = self.case.run_job(self.create())
        self.assertEqual(done["state"], "completed_with_gaps")
        self.assertEqual(done["new_edges"], 1)

    def test_node_limit_resumes_within_cached_page(self):
        original = self.client.get

        def get(url):
            q = parse_qs(urlsplit(url).query)
            if q["filter"][0].startswith("cites:W1,"):
                self.client.reverse.append(url)
                return {
                    "results": [self.client.works[2], self.client.works[3]],
                    "meta": {"count": 2, "next_cursor": None},
                }
            return original(url)

        self.client.get = get
        job = self.create(max_nodes=2)
        self.assertEqual(self.case.run_job(job)["state"], "limited")
        with connect(self.case.path) as db:
            CitationTaskService(db, self.case.user).control(
                {"id": job["id"], "action": "resume", "max_nodes": 4}
            )
        done = self.case.run_job(job)
        self.assertEqual(done["new_edges"], 2)
        self.assertEqual(len(self.client.reverse), 1)

    def test_expired_cursor_can_explicitly_restart(self):
        from urllib.error import HTTPError

        original = self.client.get
        failed = [False]

        def get(url):
            if "cites" in parse_qs(urlsplit(url).query)["filter"][0] and not failed[0]:
                failed[0] = True
                raise HTTPError(
                    "https://api.openalex.org/works", 400, "invalid cursor", {}, None
                )
            return original(url)

        self.client.get = get
        job = self.case.run_job(self.create())
        self.assertEqual(job["state"], "failed")
        with connect(self.case.path) as db:
            CitationTaskService(db, self.case.user).control(
                {"id": job["id"], "action": "retry"}
            )
        self.assertEqual(self.case.run_job(job)["new_edges"], 2)
