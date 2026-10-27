"""真实检索验收：多词/字段、精确DOI、排序、年份范围和审核值；隔离小样本。"""

import json
import tempfile
import unittest
from pathlib import Path
from papertrail.store import connect
from papertrail.search import PaperSearchService
from papertrail import admin_store, auth


class SearchIncrementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pt038-search-")
        self.path = Path(self.temp.name) / "search.db"
        self.service = PaperSearchService()
        with connect(self.path) as db:
            db.execute("ALTER TABLE papers ADD COLUMN cited_by_count INTEGER")
            db.execute("ALTER TABLE papers ADD COLUMN citation_observed_at TEXT")
            rows = [
                (
                    "a",
                    "Graph Neural Networks",
                    2024,
                    "10.1234/graph",
                    "Alice Example",
                    "Study on molecular data.",
                    0,
                    "2026-10-01",
                ),
                (
                    "b",
                    "Advanced Graph Processing",
                    2026,
                    None,
                    "Bob Example",
                    "Uses neural networks for data.",
                    200,
                    "2026-10-01",
                ),
                (
                    "c",
                    "Neural Efficient Graph Networks",
                    2025,
                    None,
                    "Carol Example",
                    None,
                    None,
                    None,
                ),
                (
                    "d",
                    "A different question",
                    2025,
                    "https://doi.org/10.1234/version",
                    "Graph Neural",
                    "The graph route uses neural features",
                    500,
                    None,
                ),
                (
                    "e",
                    "100% reliable_! graphs",
                    2023,
                    None,
                    "Alice Example",
                    None,
                    1,
                    "2026-10-01",
                ),
                (
                    "f",
                    "Graph Neural Networks",
                    2022,
                    None,
                    "Other Example",
                    None,
                    10,
                    "2026-10-01",
                ),
                (
                    "g",
                    "Undated Graph",
                    None,
                    None,
                    "Other Example",
                    None,
                    0,
                    "2026-10-01",
                ),
            ]
            for pid, title, year, doi, author, abstract, count, observed in rows:
                db.execute(
                    "INSERT INTO papers(paper_id,title,year,doi,authors,abstract,source_record_id,cited_by_count,citation_observed_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        pid,
                        title,
                        year,
                        doi,
                        json.dumps([author]),
                        abstract,
                        "https://example.org/" + pid,
                        count,
                        observed,
                    ),
                )

    def tearDown(self):
        self.temp.cleanup()

    def search(self, **query):
        with connect(self.path) as db:
            return self.service.search(db, query)

    def ids(self, **query):
        return [p["paper_id"] for p in self.search(**query)["items"]]

    def test_keywords_must_all_match_and_title_relevance_beats_recency(self):
        result = self.search(q="graph neural")
        self.assertEqual(result["items"][0]["paper_id"], "a")
        self.assertEqual(
            {p["paper_id"] for p in result["items"]}, {"a", "b", "c", "d", "f"}
        )
        self.assertIn("题名", result["items"][0]["search_match"]["fields"])
        self.assertEqual(self.ids(q="graph neural", sort="newest")[0], "b")
        self.assertEqual(self.search(q="graph nonexistent")["total"], 0)

    def test_phrase_order_literal_wildcards_and_explicit_fields(self):
        self.assertEqual(set(self.ids(q='"graph neural"', field="title")), {"a", "f"})
        self.assertEqual(self.ids(q="100% reliable_!"), ["e"])
        self.assertEqual(self.ids(q="Alice Example", field="author"), ["a", "e"])
        self.assertEqual(self.ids(q="molecular", field="abstract"), ["a"])
        self.assertEqual(self.ids(q="molecular", field="title"), [])
        self.assertEqual(self.ids(q='"Graph Neural Networks"')[0], "a")

    def test_doi_variants_are_exact_not_title_guesses(self):
        self.assertEqual(self.ids(q="https://doi.org/10.1234/GRAPH"), ["a"])
        self.assertEqual(self.ids(q="doi: 10.1234/version", field="doi"), ["d"])
        self.assertEqual(self.ids(q="10.1234/graph-other"), [])
        self.assertEqual(self.search(q="10.1234/graph")["query_mode"], "doi")

    def test_citations_unknown_is_after_measured_zero_and_legacy_schema_works(self):
        ids = self.ids(sort="cited")
        self.assertEqual(ids[:3], ["b", "f", "e"])
        self.assertLess(ids.index("a"), ids.index("c"))
        self.assertLess(ids.index("g"), ids.index("d"))
        with connect(self.path.with_name("legacy.db")) as db:
            self.assertEqual(self.service.search(db, {"sort": "cited"})["total"], 0)

    def test_year_range_includes_both_ends_and_options_come_from_database(self):
        self.assertEqual(
            set(self.ids(year_from="2024", year_to="2025")), {"a", "c", "d"}
        )
        self.assertEqual(set(self.ids(year="2025")), {"c", "d"})
        self.assertEqual(
            [y["year"] for y in self.search()["available_years"]],
            [2026, 2025, 2024, 2023, 2022],
        )
        self.assertEqual(self.ids(year_from="2026"), ["b"])
        self.assertEqual(self.search()["sort"], "newest")

    def test_reviewed_values_affect_search_and_ranking(self):
        with connect(self.path) as db:
            auth.initialize(db)
            admin_store.initialize(db)
            db.execute(
                "INSERT INTO corrections(paper_id,field,value,feedback_id) VALUES(?,?,?,?)",
                ("a", "title", json.dumps("Corrected Metadata"), 1),
            )
            result = self.service.search(db, {"q": "Corrected Metadata"})
            self.assertEqual(result["total"], 1)
            self.assertEqual(result["items"][0]["paper_id"], "a")
            self.assertEqual(
                self.service.search(db, {"q": "graph", "field": "title"})["total"], 5
            )

    def test_untrusted_conditions_rejected_or_literal(self):
        for query in (
            {"year_from": "2026", "year_to": "2025"},
            {"year": "2025", "year_from": "2024"},
            {"year": 0},
            {"year_to": True},
            {"field": "title; DROP TABLE papers"},
            {"sort": "random()"},
            {"q": "x" * 201},
            {"q": " ".join(str(i) for i in range(13))},
            {"q": '"unclosed'},
            {"q": '""'},
            {"q": "partial", "field": "doi"},
            {"offset": "-1"},
        ):
            with self.subTest(query=query), self.assertRaises(ValueError):
                self.search(**query)
        self.assertEqual(self.search(q="' OR 1=1 --")["total"], 0)

    def test_ranked_pagination_filters_before_limiting(self):
        first = self.search(q="graph neural", limit="2")
        second = self.search(q="graph neural", limit="2", offset="2")
        self.assertEqual(first["total"], 5)
        self.assertEqual(second["total"], 5)
        self.assertFalse(
            {p["paper_id"] for p in first["items"]}
            & {p["paper_id"] for p in second["items"]}
        )
        self.assertEqual(
            first["items"], self.search(q="graph neural", limit="2")["items"]
        )
