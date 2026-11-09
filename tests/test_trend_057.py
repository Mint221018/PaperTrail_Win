"""参考趋势：同一模型的有缺口比较与描述性变化，不以质量提醒隐藏数值。"""

import unittest
from datetime import date
from papertrail.trend_comparison import baseline, changes
from papertrail.monthly_hotspots import summarize
from papertrail.hotspot_statistics import summarize as yearly
import test_monthly_051 as m
import test_hotspots_040 as y


class TrendTests(unittest.TestCase):
    def test_quality_warns_without_hiding_change(self):
        r = m.RuleTests.fixture(self)
        r["topic_quality_warning"] = True
        r["date_coverage"] = 0.3
        r["groups"][2]["count"] = 60
        r["groups"][3]["count"] = 20
        s = summarize(r, "2025-07", 1, today=date(2026, 1, 1))
        self.assertTrue(s["comparison_allowed"])
        self.assertTrue(s["comparison_limited"])
        self.assertEqual(s["items"][0]["delta_pp"], 25)

    def test_year_gap_2023_2026(self):
        r, manifest, params = y.fixture()
        for row in r["annual"]["years"]:
            row["year"] = {2024: 2023, 2025: 2026}[row["year"]]
        for row in r["annual"]["groups"]:
            row["year"] = {2024: 2023, 2025: 2026}[row["year"]]
        manifest["year_counts"] = {"2023": 20, "2026": 40}
        params.update(year_from=2023, year_to=2026)
        s = yearly(
            r,
            manifest,
            params,
            2026,
            2026,
            current_year=2026,
            quality={"requires_review": True},
        )
        self.assertEqual(s["previous_from"], 2023)
        self.assertEqual(s["comparison_gap_years"], 2)
        self.assertTrue(s["comparison_allowed"])
        self.assertAlmostEqual(s["items"][0]["delta_pp"], -10)

    def test_month_gap_and_manual_selection(self):
        r = m.RuleTests.fixture(self)
        r["months"][1]["month"] = "2025-10"
        for row in r["groups"]:
            if row["month"] == "2025-07":
                row["month"] = "2025-10"
        s = summarize(r, "2025-10", 1)
        self.assertEqual(s["previous_to"], "2025-06")
        self.assertEqual(s["comparison_gap_months"], 3)
        self.assertEqual(s["comparison_mode"], "historical")
        self.assertEqual(
            summarize(r, "2025-10", 1, compare_to="2025-06")["comparison_mode"],
            "selected",
        )
        with self.assertRaises(ValueError):
            summarize(r, "2025-10", 1, compare_to="2025-10")

    def test_no_history_unknown_not_zero_and_new_zero_baseline(self):
        s = summarize(m.RuleTests.fixture(self), "2025-06", 1)
        self.assertFalse(s["comparison_allowed"])
        self.assertIsNone(s["items"][0]["previous_count"])
        self.assertIsNone(s["items"][0]["delta_pp"])
        c = changes(0, 10, 50, 100, 10)
        self.assertEqual(c["delta_pp"], 10)
        self.assertEqual(c["growth_status"], "newly_observed")
        self.assertEqual(changes(10, 0, 50, 100, 10)["delta_pp"], -20)

    def test_window_baseline_does_not_overlap(self):
        a, b, mode, missing = baseline([2023, 2026], 2026, 1)
        self.assertEqual((a, b), (2023, 2023))
        self.assertEqual(mode, "historical")
        self.assertEqual(missing, [])
        with self.assertRaises(ValueError):
            baseline([2023, 2026], 2026, 1, 2026)
