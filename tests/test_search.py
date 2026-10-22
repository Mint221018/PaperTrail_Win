"""分类检索的总数、分页与标签真实性；仅使用临时数据库和可控目录。"""
import json
import tempfile
import unittest
from pathlib import Path

from papertrail.search import PaperSearchService
from papertrail.store import connect


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.path = str(Path(self.temporary.name) / "search.db")
        self.catalog = Path(self.temporary.name) / "catalog.json"
        entries = [{"entry_id": "x1", "name": "Example Venue", "rank": "A", "kind": "journal", "source_page": 1},
                   {"entry_id": "x2", "name": "Conflict", "rank": "B", "kind": "journal", "source_page": 2},
                   {"entry_id": "x3", "name": "Conflict", "rank": "C", "kind": "journal", "source_page": 3}]
        self.catalog.write_text(json.dumps({"edition": "test-edition", "entries_count": 3, "entries": entries}))
        self.service = PaperSearchService(self.catalog)

    def tearDown(self):
        self.temporary.cleanup()

    def test_unknown_states_do_not_become_unlisted_or_zero_citations(self):
        self.assertEqual(self.service.ccf("Example Venue")["rank"], "A")
        self.assertEqual(self.service.ccf("Example Venue")["paper_eligibility"], "not_checked")
        self.assertEqual(self.service.ccf("No match")["state"], "not_matched")
        self.assertEqual(self.service.ccf(None)["state"], "missing_venue")
        self.assertEqual(self.service.ccf("中文场所")["state"], "unsupported_name")
        self.assertEqual(self.service.ccf("Conflict")["state"], "ambiguous")
        self.assertIsNone(self.service.ccf("Conflict")["rank"])
        missing = PaperSearchService(self.catalog.with_name("missing.json"))
        self.assertEqual(missing.ccf("Example Venue")["state"], "not_checked")
        signals = self.service.enrich_paper({"title": "Example", "venue": "Example Venue"})["signals"]
        self.assertIsNone(signals["citation"]["count"])
        self.assertEqual(signals["hot"]["state"], "not_evaluated")

    def test_filters_run_before_pagination_and_counts_cover_the_sample(self):
        with connect(self.path) as database:
            for index in range(115):
                database.execute("INSERT INTO papers VALUES(?,?,?,?,?,?,?,?,?,?)", (
                    f"p{index:03d}", "100% Learning", 2024, "2024-01-01", None, "[]",
                    "Example Venue" if index >= 100 else "No match", "Example", "XAI" if index >= 100 else "Other", "https://example.org"))
            result = self.service.search(database, {"topic": "XAI", "ccf": "A", "limit": "10"})
            self.assertEqual(result["total"], 15)
            self.assertEqual(len(result["items"]), 10)
            self.assertEqual(result["items"][0]["paper_id"], "p100")
            second = self.service.search(database, {"topic": "XAI", "ccf": "A", "limit": "10", "offset": "10"})
            self.assertEqual(len(second["items"]), 5)
            self.assertFalse({p["paper_id"] for p in result["items"]} & {p["paper_id"] for p in second["items"]})
            self.assertEqual(sum(f["count"] for f in result["facets"]), 115)
            self.assertEqual(self.service.search(database, {"q": "%"})["total"], 115)
            self.assertEqual(self.service.search(database, {"ccf": "unconfirmed"})["total"], 100)
            self.assertEqual(self.service.search(database, {"topic": "' OR 1=1 --"})["total"], 0)

    def test_invalid_filters_and_empty_results_are_explicit(self):
        with connect(self.path) as database:
            self.assertEqual(self.service.search(database, {})["total"], 0)
            for query in ({"ccf": "D"}, {"offset": "-1"}, {"offset": "1.5"}, {"limit": "0"}, {"limit": "101"}):
                with self.assertRaises(ValueError):
                    self.service.search(database, query)
