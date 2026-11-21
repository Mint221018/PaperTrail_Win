"""月度热点实验与集成验收：隔离数据库、独立参考计数、公开权限和冻结阅读范围。"""

import json
import unittest
from collections import defaultdict
from datetime import date
from pathlib import Path
from papertrail.store import connect
from papertrail.monthly_hotspots import MonthlyHotspots, summarize, window
from papertrail.monthly_worker import MonthlyWorker
from papertrail.topic_service import TopicService
from papertrail.auth import AccessError
import test_topics_039 as base


def reference(run, job, root, manifest):
    """Python参考实现供Spark交叉核对，保留每条身份；不是正式发布路径。"""
    with (root / "input/records.jsonl").open() as stream:
        rows = [json.loads(l) for l in stream]
    first = {}
    for r in rows:
        key = (r["month"] or "9999-99", r["paper_id"])
        if r["family"] not in first or key < first[r["family"]]:
            first[r["family"]] = key
    months = defaultdict(lambda: dict(eligible=0, grouped=0))
    groups = defaultdict(list)
    for r in rows:
        r["excluded"] = (
            r["excluded"]
            or (r["month"] or "9999-99", r["paper_id"]) != first[r["family"]]
        )
        if not r["excluded"] and r["month"]:
            months[r["month"]]["eligible"] += 1
            if r["topic_no"] is not None:
                months[r["month"]]["grouped"] += 1
                groups[(r["month"], r["topic_no"])].append(r)
    report = dict(
        schema="monthly-hotspots-v1",
        input_count=len(rows),
        excluded_count=sum(r["excluded"] for r in rows),
        unknown_month_count=sum(not r["excluded"] and not r["month"] for r in rows),
        months=[dict(month=m, **r) for m, r in sorted(months.items())],
        groups=[
            dict(
                month=m,
                topic_no=t,
                count=len(rs),
                representatives=[
                    r["paper_id"]
                    for r in sorted(rs, key=lambda r: (r["position"], r["paper_id"]))[
                        :3
                    ]
                ],
            )
            for (m, t), rs in sorted(groups.items())
        ],
    )
    out = root / "reference"
    out.mkdir()
    (out / "report.json").write_text(json.dumps(report))
    (out / "members.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return out


class RuleTests(unittest.TestCase):
    def fixture(self):
        return dict(
            selection_complete=True,
            date_coverage=0.9,
            topic_quality_warning=False,
            unknown_month_count=3,
            excluded_count=2,
            frozen_at=1,
            months=[
                dict(month=m, eligible=n, grouped=n)
                for m, n in [("2025-06", 40), ("2025-07", 80)]
            ],
            groups=[
                dict(month=m, topic_no=t, count=n, representatives=[])
                for m, t, n in [
                    ("2025-06", 0, 20),
                    ("2025-06", 1, 20),
                    ("2025-07", 0, 40),
                    ("2025-07", 1, 40),
                ]
            ],
        )

    def test_total_doubling_is_not_growth(self):
        r = summarize(self.fixture(), "2025-07", 1, today=date(2026, 1, 1))
        self.assertTrue(r["comparison_allowed"])
        self.assertEqual([i["delta_pp"] for i in r["items"]], [0, 0])
        self.assertEqual(r["eligible_count"], 80)

    def test_timeline_separates_observed_zero_from_missing_period(self):
        report = self.fixture()
        report["months"].append(dict(month="2025-09", eligible=12, grouped=0))
        timeline = summarize(report, "2025-09", 1, today=date(2025, 9, 24))["timeline"]
        self.assertEqual(timeline[1]["topic_counts"], {0: 40, 1: 40})
        self.assertEqual(timeline[1]["population"], 80)
        self.assertIsNone(timeline[2]["count"])
        self.assertIsNone(timeline[2]["topic_counts"])
        self.assertEqual(timeline[3]["count"], 0)
        self.assertEqual(timeline[3]["population"], 12)
        self.assertEqual(timeline[3]["topic_counts"], {})
        self.assertTrue(timeline[3]["partial"])

    def test_guards_and_no_infinite_growth(self):
        for key, value in [
            ("selection_complete", False),
            ("date_coverage", 0.59),
            ("topic_quality_warning", True),
        ]:
            r = self.fixture()
            r[key] = value
            out = summarize(r, "2025-07", 1, today=date(2026, 1, 1))
            self.assertTrue(out["comparison_allowed"])
            self.assertTrue(out["comparison_limited"])
            self.assertTrue(all(i["delta_pp"] is not None for i in out["items"]))
        r = self.fixture()
        r["months"][1]["grouped"] = 60
        r["groups"][2]["count"] = 30
        r["groups"][3]["count"] = 30
        out = summarize(r, "2025-07", 1, today=date(2026, 1, 1))
        self.assertTrue(out["comparison_allowed"])
        self.assertTrue(out["comparison_limited"])
        self.assertAlmostEqual(out["items"][0]["share"], 30 / 80)
        r = self.fixture()
        r["groups"] = r["groups"][1:]
        out = summarize(r, "2025-07", 1, today=date(2026, 1, 1))
        self.assertEqual(out["items"][1]["growth_status"], "newly_observed")
        self.assertTrue(
            summarize(self.fixture(), "2025-07", 1, today=date(2025, 7, 20))[
                "comparison_limited"
            ]
        )
        self.assertFalse(
            summarize(self.fixture(), "2025-07", 2, today=date(2026, 1, 1))[
                "comparison_allowed"
            ]
        )

    def test_invalid_month_and_width(self):
        for m, n in [("2025-13", 1), ("2025-1", 1), ("2025-07", 4)]:
            with self.assertRaises(ValueError):
                window(m, n)
        self.assertEqual(
            window("2026-01", 3), ("2025-11", "2026-01", "2025-08", "2025-10")
        )


class WorkflowTests(unittest.TestCase):
    setUp = base.TopicTests.setUp
    tearDown = base.TopicTests.tearDown
    token = base.TopicTests.token
    service = base.TopicTests.service
    generate = base.TopicTests.generate
    detail = base.TopicTests.detail
    ready = base.TopicTests.ready
    publish = base.TopicTests.publish
    fake_runner = base.TopicTests.fake_runner

    def setup_job(self):
        with connect(self.path) as db:
            db.execute(
                "UPDATE papers SET publication_date=CASE WHEN paper_id<'p010' THEN '2025-06-15' WHEN paper_id<'p020' THEN '2025-07-15' ELSE '2025-08-15' END"
            )
        job = self.ready(sample_size=0)
        self.publish(job)
        return job

    def monthly(self, method, *args, user=None):
        with connect(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            return getattr(MonthlyHotspots(db, user or self.admin), method)(*args)

    def queued(self, job):
        return self.monthly("control", dict(id=job["id"], request_token=self.token()))[
            "id"
        ]

    def test_permissions_snapshot_publication_and_exact_window(self):
        job = self.setup_job()
        with self.assertRaises(AccessError):
            self.monthly(
                "control",
                dict(id=job["id"], request_token=self.token()),
                user=self.user,
            )
        identity = self.queued(job)
        self.assertTrue(MonthlyWorker(self.path, runner=reference).step())
        status = self.monthly("status", job["id"])
        self.assertEqual(status["task"]["state"], "ready")
        query = dict(
            series=job["series_id"],
            release=job["id"],
            period="month",
            month_to="2025-07",
            months=1,
        )
        with self.assertRaises(AccessError):
            self.monthly("statistics", query, user=self.user)
        self.monthly(
            "control",
            dict(id=job["id"], action="publish", run_id=identity, expected_run=None),
        )
        with connect(self.path) as db:
            db.execute(
                "UPDATE papers SET publication_date='2025-01-01' WHERE paper_id='p010'"
            )
            rows = TopicService(db, self.user).members(
                job["series_id"],
                job["id"],
                0,
                filters=dict(stats_run=identity, month_to="2025-07", months=1),
            )
            self.assertEqual(rows["total"], 5)
            self.assertIn("p010", [p["paper_id"] for p in rows["items"]])
            self.assertEqual(rows["month_from"], "2025-07")
            self.assertEqual(
                TopicService(db).catalog()["items"][0]["job"]["monthly"]["run_id"],
                identity,
            )
        self.assertEqual(
            self.monthly("statistics", query, user=self.user)["usable_count"], 10
        )
        # 猜测尚未发布的统计ID不能越权；原公开快照继续可用。
        unpublished = self.queued(job)
        MonthlyWorker(self.path, runner=reference).step()
        with self.assertRaises(AccessError):
            self.monthly(
                "statistics", {**query, "stats_run": unpublished}, user=self.user
            )
        self.assertEqual(
            self.monthly("statistics", query, user=self.user)["stats_run"], identity
        )
        self.publish(job, action="withdraw")
        with self.assertRaises(AccessError):
            self.monthly("statistics", query, user=self.user)

    def test_paper_map_uses_published_frozen_window_and_bounded_samples(self):
        from papertrail.paper_landscape import paper_landscape

        job = self.setup_job()
        run = self.queued(job)
        self.assertTrue(MonthlyWorker(self.path, runner=reference).step())
        query = dict(
            series=job["series_id"], release=job["id"], stats_run=run,
            month_to="2025-07", months=1,
        )
        with connect(self.path) as db:
            with self.assertRaises(AccessError):
                paper_landscape(db, None, query)
        self.monthly("control", dict(id=job["id"], action="publish", run_id=run, expected_run=None))
        with connect(self.path) as db:
            snapshot = paper_landscape(db, None, query)
            self.assertEqual(snapshot["window"], ("2025-07", "2025-07"))
            self.assertEqual(len(snapshot["items"]), 10)
            self.assertTrue(all(10 <= int(row["paper_id"][1:]) < 20 for row in snapshot["items"]))
            self.assertEqual(snapshot, paper_landscape(db, None, query))
            annual = paper_landscape(db, None, dict(series=job["series_id"], release=job["id"]))
            self.assertEqual(annual["sample_size"], 30)
            self.assertEqual(annual["population_size"], 30)
            bounded = paper_landscape(db, None, {**query, "limit": 6})
            self.assertEqual(bounded["sample_size"], 6)
            self.assertEqual(bounded["population_size"], 10)
            self.assertEqual({row["topic_no"] for row in bounded["items"]}, {0, 1})
            with self.assertRaises(ValueError):
                paper_landscape(db, None, {**query, "limit": 5001})
        self.publish(job, action="withdraw")
        with connect(self.path) as db:
            with self.assertRaises(AccessError):
                paper_landscape(db, None, query)

    def test_request_replay_and_failed_import_preserves_publication(self):
        job = self.setup_job()
        data = dict(id=job["id"], request_token=self.token())
        self.assertEqual(self.monthly("control", data), self.monthly("control", data))

        def corrupt(run, job, root, manifest):
            out = reference(run, job, root, manifest)
            r = json.loads((out / "report.json").read_text())
            r["groups"][0]["representatives"] = ["p029"]
            (out / "report.json").write_text(json.dumps(r))
            return out

        MonthlyWorker(self.path, runner=corrupt).step()
        status = self.monthly("status", job["id"])
        self.assertEqual(status["task"]["state"], "failed")
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM monthly_inputs").fetchone()[0], 0
            )

    def test_service_stop_requeues_frozen_task(self):
        import threading

        job = self.setup_job()
        identity = self.queued(job)
        stop = threading.Event()
        stop.set()
        MonthlyWorker(self.path, stop_event=stop, runner=reference).step()
        self.assertEqual(self.monthly("status", job["id"])["task"]["state"], "queued")
        stop.clear()
        MonthlyWorker(self.path, stop_event=stop, runner=reference).step()
        self.assertEqual(self.monthly("status", job["id"])["task"]["state"], "ready")

    def test_cancelled_statistics_cannot_import(self):
        job = self.setup_job()
        identity = self.queued(job)
        self.monthly("control", dict(id=job["id"], action="cancel", run_id=identity))
        self.assertFalse(MonthlyWorker(self.path, runner=reference).step())
        self.assertEqual(
            self.monthly("status", job["id"])["task"]["state"], "cancelled"
        )

        def cancel_before_import(run, source, root, manifest):
            output = reference(run, source, root, manifest)
            self.monthly(
                "control", dict(id=job["id"], action="cancel", run_id=run["id"])
            )
            return output

        identity = self.queued(job)
        MonthlyWorker(self.path, runner=cancel_before_import).step()
        self.assertEqual(
            self.monthly("status", job["id"])["task"]["state"], "cancelled"
        )
        with connect(self.path) as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM monthly_inputs WHERE run_id=?", (identity,)
                ).fetchone()[0],
                0,
            )

    def test_adoption_uses_same_month_as_page(self):
        job = self.setup_job()
        identity = self.queued(job)
        MonthlyWorker(self.path, runner=reference).step()
        self.monthly(
            "control",
            dict(id=job["id"], action="publish", run_id=identity, expected_run=None),
        )
        payload = dict(
            series_id=job["series_id"],
            release=job["id"],
            topic_no=0,
            stats_run=identity,
            month_to="2025-07",
            months=1,
            new_collection={"name": "July only"},
            paper_ids=None,
            request_token=self.token(),
        )
        result = self.service("adopt", payload, user=self.user)
        self.assertEqual(result["added"], 5)
        with connect(self.path) as db:
            ids = [
                r[0]
                for r in db.execute(
                    "SELECT paper_id FROM collection_items WHERE collection_id=? ORDER BY paper_id",
                    (result["collection"]["id"],),
                )
            ]
        self.assertEqual(ids, ["p010", "p011", "p012", "p013", "p014"])
        with self.assertRaisesRegex(ValueError, "时间范围"):
            self.service(
                "adopt",
                {
                    **payload,
                    "new_collection": {"name": "not June"},
                    "paper_ids": ["p000"],
                    "request_token": self.token(),
                },
                user=self.user,
            )

    def test_full_http_and_statistics_members(self):
        from http.server import ThreadingHTTPServer
        from papertrail.server import make_handler
        from urllib.request import urlopen
        import threading

        job = self.setup_job()
        identity = self.queued(job)
        MonthlyWorker(self.path, runner=reference).step()
        self.monthly(
            "control",
            dict(id=job["id"], action="publish", run_id=identity, expected_run=None),
        )
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.path))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f'http://127.0.0.1:{server.server_port}/api/system-hotspots?period=month&series={job["series_id"]}&month_to=2025-07'
            with urlopen(url) as response:
                self.assertEqual(json.load(response)["usable_count"], 10)
            with urlopen(
                f'http://127.0.0.1:{server.server_port}/api/system-collection?series={job["series_id"]}&topic=0&stats_run={identity}&month_to=2025-07'
            ) as response:
                self.assertEqual(json.load(response)["total"], 5)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
