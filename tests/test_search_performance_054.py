"""分页优化保留审核语义与排序，窄索引阶段不读取未返回论文的摘要。"""

import json
import unittest
from papertrail.store import connect
from papertrail.admin_store import effective_view
from papertrail.search import PaperSearchService
from papertrail.search_repository import PaperSearchRepository
from papertrail.search_query import SearchQuery
from papertrail.search_index import initialize
import test_topics_039 as base


class SearchPerformanceTests(unittest.TestCase):
    setUp = base.TopicTests.setUp
    tearDown = base.TopicTests.tearDown

    def test_view_tracks_added_removed_fields_and_null_on_same_connection(self):
        with connect(self.path) as db:
            self.assertEqual(effective_view(db), "papers")
            repo = PaperSearchRepository(db)
            db.execute(
                "INSERT INTO corrections VALUES('p000','title',?,1)",
                (json.dumps("Reviewed title"),),
            )
            table = effective_view(db)
            self.assertEqual(
                db.execute(
                    "SELECT title FROM " + table + " WHERE paper_id='p000'"
                ).fetchone()[0],
                "Reviewed title",
            )
            db.execute("INSERT INTO corrections VALUES('p000','year','2026',1)")
            total, rows = repo.page(SearchQuery.parse(dict(limit=1)), ["1=1"], [])
            self.assertEqual(total, 30)
            self.assertEqual(rows[0]["paper_id"], "p000")
            self.assertEqual(rows[0]["year"], 2026)
            db.execute(
                "UPDATE corrections SET value='null' WHERE paper_id='p000' AND field='title'"
            )
            self.assertEqual(
                db.execute(
                    "SELECT title FROM " + effective_view(db) + " WHERE paper_id='p000'"
                ).fetchone()[0],
                "Graph neural retrieval systems 0",
            )
            db.execute("DELETE FROM corrections WHERE field='year'")
            self.assertEqual(
                db.execute(
                    "SELECT year FROM " + effective_view(db) + " WHERE paper_id='p000'"
                ).fetchone()[0],
                2025,
            )
            db.execute("DELETE FROM corrections")
            self.assertEqual(effective_view(db), "papers")

    def test_stable_deep_page_and_index_plan(self):
        with connect(self.path) as db:
            initialize(db)
            repo = PaperSearchRepository(db)
            total, rows = repo.page(
                SearchQuery.parse(dict(limit=7, offset=21)), ["1=1"], []
            )
            self.assertEqual(total, 30)
            self.assertEqual(
                [r["paper_id"] for r in rows], [f"p{i:03}" for i in range(21, 28)]
            )
            plan = " ".join(
                str(tuple(r))
                for r in db.execute(
                    "EXPLAIN QUERY PLAN SELECT paper_id FROM papers ORDER BY year DESC,paper_id LIMIT 7 OFFSET 21"
                )
            )
            self.assertIn("COVERING INDEX search_browse_order", plan)
            self.assertNotIn("TEMP B-TREE", plan)

    def test_filter_and_literal_rank_respect_corrected_fields(self):
        with connect(self.path) as db:
            db.execute("INSERT INTO corrections VALUES('p025','year','2026',1)")
            db.execute(
                "INSERT INTO corrections VALUES('p025','authors',?,1)",
                (json.dumps('["Revised Person"]'),),
            )
            result = PaperSearchService().search(
                db, dict(q="Revised", field="author", year_from=2026, limit=10)
            )
            self.assertEqual(result["total"], 1)
            self.assertEqual(result["items"][0]["paper_id"], "p025")

    def test_indexed_rank_keeps_reviewed_title_and_year(self):
        from papertrail.search_index import advance

        with connect(self.path) as db:
            db.execute("INSERT INTO corrections VALUES('p025','year','2026',1)")
            db.execute(
                "INSERT INTO corrections VALUES('p025','title',?,1)",
                (json.dumps("Reviewed Graph Retrieval"),),
            )
            advance(db, 100)
            result = PaperSearchService().search(
                db, dict(q="Reviewed", year_from=2026, limit=10)
            )
            self.assertEqual(result["engine"], "fts5_bm25")
            self.assertEqual(result["total"], 1)
            self.assertEqual(result["items"][0]["paper_id"], "p025")
            self.assertEqual(result["items"][0]["year"], 2026)
            self.assertTrue(result["items"][0]["search_match"]["title"])
