"""Coverage for default-window boundaries and shared ranking thresholds."""

import unittest
from datetime import date

from papertrail.hotspot_policy import default_month_window, rank_directions


class HotspotPolicyTests(unittest.TestCase):
    def test_window_uses_recent_consecutive_observed_closed_months(self):
        months = [dict(month=month, eligible=eligible) for month, eligible in [
            ("2026-06", 20), ("2026-07", 10), ("2026-08", 20), ("2026-09", 0),
            ("2026-10", 25), ("2026-11", 30),
        ]]
        self.assertEqual(default_month_window(months, today=date(2026, 11, 14)),
                         dict(month_to="2026-10", months=1))
        self.assertIsNone(default_month_window(months[-1:], today=date(2026, 11, 14)))

    def test_activity_and_growth_are_independent_and_weak_changes_stay_visible(self):
        report = dict(comparison_allowed=True, items=[
            dict(topic_no=i, count=n, previous_count=before, delta_pp=delta)
            for i, n, before, delta in [(0, 100, 90, 0.01), (1, 70, 50, 0.5),
                                         (2, 20, 0, 2), (3, 11, 10, 1),
                                         (4, 0, 10, -1)]
        ])
        items = rank_directions(report)["items"]
        self.assertEqual([item["activity_rank"] for item in items], [1, 2, 3, 4, None])
        self.assertEqual([item["is_active"] for item in items], [True, True, True, False, False])
        self.assertEqual([item["is_rising"] for item in items], [False, True, False, True, False])
        self.assertEqual(items[2]["delta_pp"], 2)
        self.assertFalse(any(item["is_rising"] for item in rank_directions(report, complete_windows=False)["items"]))
