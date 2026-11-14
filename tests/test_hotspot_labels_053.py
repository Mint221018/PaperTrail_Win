"""热点标签必须来自公开成员、冻结窗口，撤下即失效；图表缺测不能变0。"""

import unittest
from datetime import date
from unittest.mock import patch
from urllib.parse import parse_qs
from papertrail.store import connect
from papertrail.search import PaperSearchService
from papertrail.hotspot_labels import labels
from papertrail.monthly_worker import MonthlyWorker
from papertrail.monthly_hotspots import summarize
from papertrail.hotspot_service import HotspotService
from papertrail.hotspot_policy import set_default, default_publication
import test_monthly_051 as monthly_base
import test_hotspots_040 as annual


class LabelTests(unittest.TestCase):
    setUp = monthly_base.WorkflowTests.setUp
    tearDown = monthly_base.WorkflowTests.tearDown
    token = monthly_base.WorkflowTests.token
    service = monthly_base.WorkflowTests.service
    generate = monthly_base.WorkflowTests.generate
    detail = monthly_base.WorkflowTests.detail
    ready = monthly_base.WorkflowTests.ready
    publish = monthly_base.WorkflowTests.publish
    fake_runner = monthly_base.WorkflowTests.fake_runner
    setup_job = monthly_base.WorkflowTests.setup_job
    monthly = monthly_base.WorkflowTests.monthly
    queued = monthly_base.WorkflowTests.queued

    def publish_monthly(self):
        job = self.setup_job()
        with connect(self.path) as db:
            db.execute("UPDATE papers SET publication_date=NULL WHERE paper_id='p029'")
        run = self.queued(job)
        MonthlyWorker(self.path, runner=monthly_base.reference).step()
        self.monthly(
            "control",
            dict(id=job["id"], action="publish", run_id=run, expected_run=None),
        )
        return job, run

    def test_no_publication_does_not_infer_hotness(self):
        with connect(self.path) as db:
            self.assertEqual(labels(db, ["p000"])["p000"]["state"], "not_covered")

    def test_exact_frozen_window_unknown_date_and_withdraw(self):
        job, run = self.publish_monthly()
        with connect(self.path) as db:
            values = labels(db, ["p020", "p010", "p029", "not-in-library"])
            self.assertEqual(values["p020"]["state"], "confirmed")
            self.assertEqual(values["p020"]["kind"], "active")
            self.assertEqual(values["p020"]["window"], "2025-06至2025-08")
            self.assertEqual(values["p020"]["batch_id"], run)
            query = parse_qs(values["p020"]["href"].split("?", 1)[1])
            self.assertEqual(query["stats_run"], [run])
            self.assertEqual(query["month_to"], ["2025-08"])
            self.assertEqual(query["months"], ["3"])
            self.assertEqual(values["p010"]["membership"], "included")
            self.assertEqual(values["p029"]["membership"], "date_unknown")
            self.assertEqual(values["not-in-library"]["state"], "not_covered")
            # 来源日期的后续修正不改变已公开快照的标签窗口。
            db.execute(
                "UPDATE papers SET publication_date='2026-01-15' WHERE paper_id='p020'"
            )
            self.assertEqual(labels(db, ["p020"])["p020"]["state"], "confirmed")
        self.publish(job, action="withdraw")
        with connect(self.path) as db:
            self.assertEqual(labels(db, ["p020"])["p020"]["state"], "not_covered")

    def test_search_batch_projection_and_unpublished_statistics_not_used(self):
        job = self.setup_job()
        run = self.queued(job)
        MonthlyWorker(self.path, runner=monthly_base.reference).step()
        with connect(self.path) as db:
            # 仅生成未发布，不得透出月度标签。
            self.assertNotEqual(labels(db, ["p020"])["p020"].get("batch_id"), run)
        self.monthly(
            "control",
            dict(id=job["id"], action="publish", run_id=run, expected_run=None),
        )
        from papertrail import hotspot_labels

        with (
            connect(self.path) as db,
            patch(
                "papertrail.hotspot_labels.labels", wraps=hotspot_labels.labels
            ) as lookup,
        ):
            result = PaperSearchService().search(db, dict(limit=30))
            # enrich_paper没有连接时不做单篇查询，整页只一次批量查询。
            self.assertEqual(lookup.call_count, 1)
            self.assertEqual(
                next(p for p in result["items"] if p["paper_id"] == "p020")["signals"][
                    "hot"
                ]["batch_id"],
                run,
            )

    def test_annual_fallback_uses_published_frozen_year(self):
        with patch.object(
            self, "fake_runner", annual.PublicationTests.fake_runner.__get__(self)
        ):
            job = self.ready()
        self.publish(job)
        with connect(self.path) as db:
            signal = labels(db, ["p000"])["p000"]
            self.assertEqual(signal["state"], "confirmed")
            self.assertEqual(signal["window"], "2025年")
            self.assertIn("year_from=2025", signal["href"])

    def test_rising_label_uses_same_rules_and_old_papers_keep_direction(self):
        job, run = self.publish_monthly()
        import json

        report = monthly_base.RuleTests.fixture(self)
        report["published_once"] = True
        report["months"][:0] = [dict(month=m, eligible=100, grouped=100)
                                for m in ("2025-02", "2025-03", "2025-04", "2025-05")]
        report["groups"].insert(0, dict(month="2025-04", topic_no=0, count=10, representatives=[]))
        report["groups"][-2]["count"] = 60
        with connect(self.path) as db:
            db.execute("UPDATE monthly_runs SET report=? WHERE id=?", (json.dumps(report), run))
            db.execute("UPDATE monthly_inputs SET month='2025-04' WHERE run_id=? AND paper_id='p020'", (run,))
            db.execute("UPDATE analysis_members SET topic_no=0,position=99 WHERE job_id=? AND paper_id='p020'", (job["id"],))
            signal = labels(db, ["p020"], today=date(2026, 1, 1))["p020"]
            result = HotspotService(db).statistics({})
            expected = next(item for item in result["items"] if item["topic_no"] == 0)
            self.assertEqual(signal["membership"], "outside_window")
            self.assertEqual(signal["kind"], "rising")
            self.assertEqual(signal["delta_pp"], expected["delta_pp"])
            self.assertEqual(signal["activity_rank"], expected["activity_rank"])

    def test_admin_pin_survives_republished_statistics_and_falls_back_on_withdrawal(self):
        from papertrail.auth import AccessError
        from papertrail.topic_service import TopicService

        job, run = self.publish_monthly()
        with connect(self.path) as db:
            source = default_publication(db)
            with self.assertRaises(AccessError):
                set_default(db, self.user, dict(selection=source, expected=None))
            set_default(db, self.admin, dict(selection=source, expected=None))
            with self.assertRaises(ValueError):
                set_default(db, self.admin, dict(selection=None, expected=None))
        second_run = self.queued(job)
        MonthlyWorker(self.path, runner=monthly_base.reference).step()
        with connect(self.path) as db:
            with self.assertRaises(ValueError):
                set_default(db, self.admin, dict(selection={**source, "stats_run": second_run},
                    expected={key: source[key] for key in ("series","release","period","stats_run")}))
        self.monthly("control", dict(id=job["id"], action="publish", run_id=second_run, expected_run=run))
        with connect(self.path) as db:
            self.assertEqual(labels(db, ["p020"])["p020"]["batch_id"], run)
            self.assertEqual(HotspotService(db).statistics({})["stats_run"], run)
            catalog = TopicService(db).catalog()
            self.assertEqual(catalog["items"][0]["job"]["monthly"]["run_id"], second_run)
            self.assertEqual(catalog["hotspot_context"]["job"]["monthly"]["run_id"], run)
        with patch.object(self, "fake_runner", annual.PublicationTests.fake_runner.__get__(self)):
            other = self.ready(name="另一公开分析")
        self.publish(other)
        with connect(self.path) as db:
            self.assertEqual(len(TopicService(db).catalog()["items"]), 2)
            self.assertEqual(labels(db, ["p020"])["p020"]["batch_id"], run)
        self.publish(job, action="withdraw")
        with connect(self.path) as db:
            fallback = default_publication(db)
            self.assertEqual(fallback["mode"], "fallback")
            self.assertEqual(fallback["release"], other["id"])
            self.assertIsNone(TopicService(db).catalog({"series": job["series_id"], "release": job["id"]})["hotspot_context"])

    def test_configured_annual_selection_and_reset(self):
        with patch.object(self, "fake_runner", annual.PublicationTests.fake_runner.__get__(self)):
            job = self.ready()
        self.publish(job)
        identity = dict(series=job["series_id"], release=job["id"], period="year")
        with connect(self.path) as db:
            configured = set_default(db, self.admin, dict(selection=identity, expected=None))
            self.assertEqual(configured["current"]["mode"], "pinned")
            self.assertEqual(HotspotService(db).statistics({})["release"], job["id"])
            from papertrail.topic_api import admin_get, admin_post
            endpoint = "/api/admin/topics/hotspot-default"
            self.assertEqual(admin_get(db, self.admin, endpoint, {})["configured"], identity)
            self.assertEqual(admin_post(db, self.admin, endpoint, {
                "selection": identity, "expected": identity,
            })["current"]["release"], job["id"])
            restored = set_default(db, self.admin, dict(selection=None, expected=identity))
            self.assertEqual(restored["current"]["mode"], "automatic")

    def test_timeline_preserves_missing_month(self):
        report = monthly_base.RuleTests.fixture(self)
        report["months"][1]["month"] = "2025-08"
        result = summarize(report, "2025-08", 1, today=date(2026, 1, 1))
        self.assertEqual(
            [r["label"] for r in result["timeline"]], ["2025-06", "2025-07", "2025-08"]
        )
        self.assertIsNone(result["timeline"][1]["count"])

    def test_personal_collection_projects_labels_once_per_page(self):
        self.publish_monthly()
        from papertrail import hotspot_labels

        with (
            connect(self.path) as db,
            patch(
                "papertrail.hotspot_labels.labels", wraps=hotspot_labels.labels
            ) as lookup,
        ):
            books = [
                dict(r) for r in db.execute("SELECT * FROM papers ORDER BY paper_id")
            ]
            output = PaperSearchService().enrich_papers(books, db)
            self.assertEqual(lookup.call_count, 1)
            self.assertEqual(
                next(p for p in output if p["paper_id"] == "p020")["signals"]["hot"][
                    "state"
                ],
                "confirmed",
            )
