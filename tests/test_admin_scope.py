"""计算机收录范围过滤与返回校验保持一致，跨学科与未知分类不混淆。"""

import unittest
from urllib.parse import parse_qs, urlsplit
from papertrail.scope_rules import group_filter, work_matches_group
from papertrail.admin_tasks import page_url
from papertrail.admin_store import GROUPS


class ScopeTests(unittest.TestCase):
    def test_all_eleven_and_query_contract(self):
        self.assertEqual(set(GROUPS), {0, -1, *range(1702, 1713)})
        for group in GROUPS:
            query = parse_qs(urlsplit(page_url(group, "2026-10-22", "*", True)).query)
            self.assertTrue(query["filter"][0].startswith(group_filter(group) + ","))
        with self.assertRaises(ValueError):
            group_filter(999)

    def test_primary_any_and_unknown_classifications(self):
        cross = {
            "primary_topic": {"field": {"id": "https://openalex.org/fields/27"}},
            "topics": [{"field": {"id": "https://openalex.org/fields/17"}}],
        }
        self.assertFalse(work_matches_group(cross, 0))
        self.assertTrue(work_matches_group(cross, -1))
        self.assertFalse(work_matches_group({}, -1))
        self.assertTrue(
            work_matches_group(
                {
                    "primary_topic": {
                        "subfield": {"id": "https://openalex.org/subfields/1711"}
                    }
                },
                0,
            )
        )
        self.assertFalse(
            work_matches_group(
                {"primary_topic": {"field": {"id": "27"}, "subfield": {"id": "1702"}}},
                0,
            )
        )
        self.assertTrue(
            work_matches_group({"primary_topic": {"subfield": {"id": "1702"}}}, 1702)
        )
        self.assertFalse(work_matches_group(cross, 1702))
