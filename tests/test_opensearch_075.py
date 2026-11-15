"""Isolated checks for query compatibility, durable sync and whole-page fallback."""

import json
from pathlib import Path
import tempfile
import unittest

from papertrail import admin_store, auth, search_index
from papertrail.opensearch_index import SCHEMA, OpenSearchError, index_state, initialize, sync_batch
from papertrail.opensearch_query import query_body
from papertrail.search import PaperSearchService
from papertrail.search_query import SearchQuery
from papertrail.search_suggestions import suggestions
from papertrail.store import connect


class Node:
    def __init__(self):
        self.calls = []
        self.response = {"_shards": {"failed": 0}, "hits": {"total": {"value": 1, "relation": "eq"},
                         "hits": [{"_id": "one", "highlight": {"title": ["<mark>Graph</mark> Neural Networks"]}}]}}
        self.fail = False
        self.on_bulk = None

    def exists(self, path):
        return True

    def request(self, path, body=None, **_):
        self.calls.append((path, body))
        if self.fail:
            raise OpenSearchError("fixture unavailable")
        if path.split("?", 1)[0].endswith("/_bulk"):
            if self.on_bulk:
                self.on_bulk()
            return {"items": [{"index": {"status": 200}}]}
        if path.endswith("/_refresh"):
            return {"_shards": {"failed": 0}}
        return self.response


class OpenSearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "test.db"
        self.node = Node()
        with connect(self.path) as db:
            auth.initialize(db)
            admin_store.initialize(db)
            db.execute("INSERT INTO papers(paper_id,title,authors,venue,source_record_id) VALUES(?,?,?,?,?)",
                       ("one","Graph Neural Networks","[]","Neural Computing", "https://example.org/one"))
            while not search_index.status(db)["ready"]:
                search_index.advance(db)
            initialize(db)
            db.execute("UPDATE os_index_state SET active='trial',schema_version=?", (SCHEMA,))

    def search(self, **params):
        with connect(self.path) as db:
            db.execute("BEGIN")
            return PaperSearchService(opensearch=self.node, database_path=self.path).search(db, params)

    def test_strict_chinese_aliases_and_validated_fields(self):
        query = SearchQuery.parse({"q":"物聯網入侵偵測", "field":"title", "year":2025})
        _, expansions = search_index.query_expression(query)
        self.assertEqual(len(expansions[0]["alternatives"]), 2)
        body = query_body(query, {"ccf":"B"}, expansions, True)
        self.assertIn({"range":{"year":{"gte":2025,"lte":2025}}}, body["query"]["function_score"]["query"]["bool"]["filter"])
        self.assertTrue(body["track_total_hits"])
        self.assertEqual(search_index.query_expression(SearchQuery.parse({"q":'"大型语言模型"'}))[1], ())
        self.assertEqual(self.search(q="圖神經網路", backend="sqlite")["total"], 1)

    def test_candidate_and_whole_result_fallback(self):
        first = self.search(q="graph")
        self.assertEqual(first["result_backend"], "opensearch")
        self.assertEqual(first["items"][0]["search_match"]["title"][0], {"text":"Graph", "match":True})
        self.assertEqual(self.search(q="graph",offset=12000)["result_backend"], "sqlite")
        self.node.response["_shards"]["failed"] = 1
        self.assertEqual(self.search(q="graph")["result_backend"], "sqlite")

    def test_author_match_at_start_and_escaped_literal_tags(self):
        hit = self.node.response["hits"]["hits"][0]
        hit["highlight"] = {"authors": ["<mark>Model</mark> &amp; &lt;mark&gt; Research"]}
        result = self.search(q="model", backend="opensearch")
        match = result["items"][0]["search_match"]
        self.assertEqual(match["fields"], ["作者"])
        self.assertEqual(match["authors"], [
            {"text": "Model", "match": True},
            {"text": " & <mark> Research", "match": False},
        ])
        self.assertEqual(match["title"], [{"text": "Graph Neural Networks", "match": False}])
        body = self.node.calls[-1][1]
        self.assertEqual(body["highlight"]["encoder"], "html")

    def test_unhighlighted_title_and_abstract_come_from_sqlite(self):
        with connect(self.path) as db:
            db.execute("UPDATE papers SET abstract='A study of network models' WHERE paper_id='one'")
            while not search_index.status(db)["ready"]:
                search_index.advance(db)
            db.execute("DELETE FROM os_index_dirty")
        hit = self.node.response["hits"]["hits"][0]
        for highlight in (None, {"abstract": ["Network <mark>models</mark>"]}):
            if highlight is None:
                hit.pop("highlight")
            else:
                hit["highlight"] = highlight
            result = self.search(q="models", backend="opensearch")
            match = result["items"][0]["search_match"]
            self.assertEqual(match["title"], [{"text": "Graph Neural Networks", "match": False}])
            self.assertEqual("".join(part["text"] for part in match["excerpt"]),
                             "A study of network models" if highlight is None else "Network models")

    def test_restart_relevance_sequence_on_engine_switch(self):
        self.node.fail = True
        for params in ({}, {"offset": 12000}):
            result = self.search(q="graph", offset=params.get("offset", 10),
                                 page_backend="opensearch", limit=10)
            self.assertEqual(result["offset"], 0)
            self.assertTrue(result["ranking_restarted"])
            self.assertEqual(result["items"][0]["paper_id"], "one")
        jump = self.search(q="graph", offset=12000, limit=10, page_backend="opensearch", page_jump="1")
        self.assertEqual(jump["offset"], 12000)
        self.assertEqual(jump["backend_fallback"], "deep_page")
        self.assertFalse(jump["ranking_restarted"])
        for params in ({"sort": "newest"}, {"sort": "cited"}, {"page_backend": "sqlite"}, {"page_backend": ""}):
            values = {"q": "graph", "offset": 10, "page_backend": "opensearch"} | params
            result = self.search(**values)
            self.assertEqual(result["offset"], 10)
            self.assertFalse(result["ranking_restarted"])

    def test_select_engine_and_explain_fallbacks(self):
        self.assertEqual(self.search()["result_backend"], "sqlite")
        sqlite = self.search(q="graph", backend="sqlite")
        self.assertEqual(sqlite["result_backend"], "sqlite")
        self.assertIsNone(sqlite["backend_fallback"])
        self.assertEqual(self.node.calls, [])

        trial = self.search(q="graph", backend="opensearch")
        self.assertEqual(trial["result_backend"], "opensearch")
        self.assertEqual(trial["requested_backend"], "opensearch")
        for params, reason in [
            ({"offset": 9991, "limit": 10}, "deep_page"),
            ({"page_backend": "sqlite"}, "continue_sqlite"),
            ({"q": "10.1000/xyz123"}, "doi"),
            ({"q": "%"}, "literal"),
        ]:
            result = self.search(**({"q": "graph", "backend": "opensearch"} | params))
            self.assertEqual(result["result_backend"], "sqlite")
            self.assertEqual(result["backend_fallback"], reason)
            self.assertEqual(result["requested_backend"], "opensearch")
        self.assertEqual(len(self.node.calls), 1)

        with connect(self.path) as db:
            db.execute("UPDATE search_state SET seeded=0")
            unconfigured = PaperSearchService().search(db, {"q": "graph", "backend": "opensearch"})
        self.assertEqual(unconfigured["backend_fallback"], "not_configured")
        self.assertFalse(unconfigured["search_backend_configured"])
        self.assertEqual(self.search(q="圖神經網路", backend="opensearch")["result_backend"], "opensearch")
        with self.assertRaisesRegex(ValueError, "搜索引擎选项无效"):
            self.search(backend="unknown")

    def test_revision_survives_write_during_bulk_and_timeout(self):
        def rename(text):
            with connect(self.path) as db:
                db.execute("UPDATE papers SET venue=? WHERE paper_id='one'", (text,))
        rename("First venue")
        self.assertEqual(self.search(q="graph")["result_backend"], "sqlite")
        self.node.on_bulk = lambda: rename("Second venue")
        self.assertEqual(sync_batch(self.path,self.node), 1)
        with connect(self.path) as db:
            self.assertIsNone(index_state(db))
        self.node.on_bulk = None
        self.node.fail = True
        with self.assertRaises(OpenSearchError):
            sync_batch(self.path,self.node)
        self.node.fail = False
        self.assertEqual(sync_batch(self.path,self.node), 1)
        with connect(self.path) as db:
            self.assertEqual(index_state(db), ("trial",2))

    def test_doi_only_update_reindexes_ccf(self):
        with connect(self.path) as db:
            db.execute("UPDATE papers SET venue='Integration' WHERE paper_id='one'")
        self.assertEqual(sync_batch(self.path, self.node), 1)
        with connect(self.path) as db:
            db.execute("UPDATE papers SET doi='10.1016/j.vlsi.2026.1' WHERE paper_id='one'")
            self.assertIsNone(index_state(db))
        self.assertEqual(sync_batch(self.path, self.node), 1)
        bulk = next(body for path, body in reversed(self.node.calls) if "/_bulk" in path)
        self.assertEqual(json.loads(bulk.splitlines()[1])["ccf"], "C")

    def test_suggestions_fallback_and_uses_public_fields(self):
        self.node.fail = True
        with connect(self.path) as db:
            self.assertEqual(suggestions(db,self.node,self.path,"graph neur","title")["items"],
                             ["Graph Neural Networks"])
            self.assertEqual(suggestions(db,None,self.path,"comput","venue")["items"],
                             ["Neural Computing"])
            self.assertEqual(suggestions(db,None,self.path,"10.1","title")["items"], [])
