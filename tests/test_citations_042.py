"""真实引用图：方向、别名、缺项、冲突、分页、权限及HTTP边界。"""

import json
import tempfile
import threading
import unittest
from pathlib import Path
from http.server import ThreadingHTTPServer
from urllib.request import urlopen
from urllib.error import HTTPError
from papertrail.store import connect
from papertrail import auth, admin_store, collection_repository
from papertrail.collection_service import CollectionService
from papertrail.citation_service import CitationGraphService
from papertrail.citation_repository import CitationRepository
from papertrail.server import make_handler


class CitationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pt042-引用 测试-")
        self.path = Path(self.temp.name) / "library.db"
        with connect(self.path) as db:
            auth.initialize(db)
            admin_store.initialize(db)
            collection_repository.initialize(db)
            self.user = auth.create_account(db, "reader", "sample-password-042")
            self.other = auth.create_account(db, "other", "sample-password-042")
            for key, year, doi in [
                ("a", 2025, "10.1234/a"),
                ("b", 2024, "10.1234/b"),
                ("c", 2023, None),
                ("d", 2025, None),
            ]:
                db.execute(
                    "INSERT INTO papers(paper_id,title,year,doi,authors,source_record_id) VALUES(?,?,?,?,?,?)",
                    (
                        key,
                        "Paper " + key,
                        year,
                        doi,
                        '["Alice Example"]',
                        "https://openalex.org/W" + key,
                    ),
                )
                db.execute(
                    "INSERT INTO source_paper_map VALUES(?,?)",
                    ("https://openalex.org/W" + key, key),
                )
            for source, target, linked in [
                ("a", "https://openalex.org/Wb", "b"),
                ("a", "https://doi.org/10.1234/b", None),
                ("c", "https://openalex.org/Wa", "a"),
                ("a", "https://openalex.org/Wexternal", None),
            ]:
                db.execute(
                    "INSERT INTO paper_references VALUES(?,?,?,?)",
                    (source, target, linked, "2026-11-01"),
                )
            db.execute(
                "INSERT INTO bibliographic_records(source_id,title,year,authors,doi,resolution_status,observed_at) VALUES(?,?,?,?,?,?,?)",
                (
                    "https://openalex.org/Wexternal",
                    "External foundations",
                    2020,
                    "[]",
                    "10.1234/external",
                    "resolved",
                    "now",
                ),
            )
            s = CollectionService(db, self.user)
            self.collection = s.create({"name": "Citation study"})["collection"]
            s.add({"collection_id": self.collection["id"], "paper_id": "a"})
            s.add({"collection_id": self.collection["id"], "paper_id": "b"})

    def tearDown(self):
        self.temp.cleanup()

    def graph(self, user=None, **filters):
        with connect(self.path) as db:
            db.execute("BEGIN")
            return CitationGraphService(db, user or self.user).graph(filters)

    def test_dense_outgoing_does_not_starve_incoming_on_first_page(self):
        with connect(self.path) as db:
            for i in range(60):
                key = "out" + str(i)
                db.execute(
                    "INSERT INTO papers(paper_id,title,authors,source_record_id) VALUES(?,?,?,?)",
                    (key, "Outgoing " + str(i), "[]", "https://example.org/" + key),
                )
                db.execute(
                    "INSERT INTO paper_references VALUES(?,?,?,?)",
                    ("a", "https://example.org/" + key, key, "now"),
                )
        graph = self.graph(paper_id="a", limit=10)
        self.assertTrue(
            any(e["source"] == "c" and e["target"] == "a" for e in graph["edges"])
        )
        self.assertTrue(any(e["source"] == "a" for e in graph["edges"]))
        self.assertLessEqual(len(graph["nodes"]), 10)
        self.assertIsNotNone(graph["pages"]["outgoing"]["next_offset"])
        incoming = self.graph(paper_id="a", direction="incoming", limit=10)
        self.assertTrue(all(e["target"] == "a" for e in incoming["edges"]))

    def test_real_directions_dedup_and_external_books(self):
        value = self.graph(paper_id="a")
        self.assertEqual(
            {
                (e["source"], e["target"])
                for e in value["edges"]
                if not e["target"].startswith("external:")
            },
            {("a", "b"), ("c", "a")},
        )
        edge = next(e for e in value["edges"] if e["target"] == "b")
        self.assertEqual(len(edge["evidence"]), 2)
        external = next(n for n in value["nodes"] if n["kind"] == "external")
        self.assertEqual(external["title"], "External foundations")
        self.assertIsNone(external["paper_id"])
        self.assertEqual(
            {
                (e["source"], e["target"])
                for e in self.graph(paper_id="a", direction="incoming")["edges"]
            },
            {("c", "a")},
        )
        self.assertNotIn(
            "c",
            {n["id"] for n in self.graph(paper_id="a", direction="outgoing")["nodes"]},
        )

    def test_incoming_doi_and_canonical_metadata_alias(self):
        value = self.graph(paper_id="b", direction="incoming")
        self.assertEqual(len(value["edges"]), 1)
        self.assertEqual(len(value["edges"][0]["evidence"]), 2)
        with connect(self.path) as db:
            db.execute(
                "INSERT INTO bibliographic_records(source_id,canonical_id,title,resolution_status,observed_at) VALUES('https://openalex.org/Wold','https://openalex.org/Wb','Old name','resolved','now')"
            )
            db.execute(
                "INSERT INTO paper_references VALUES('d','https://openalex.org/Wold',NULL,'now')"
            )
        self.assertIn(
            ("d", "b"),
            {
                (e["source"], e["target"])
                for e in self.graph(paper_id="b", direction="incoming")["edges"]
            },
        )

    def test_title_similarity_does_not_merge_and_identity_conflict_is_retained(self):
        with connect(self.path) as db:
            db.execute(
                "UPDATE bibliographic_records SET title='Paper b' WHERE source_id='https://openalex.org/Wexternal'"
            )
            db.execute(
                "INSERT INTO bibliographic_records(source_id,title,doi,resolution_status,observed_at) VALUES('https://openalex.org/Wconflict','Paper b','10.1234/a','resolved','now')"
            )
            db.execute(
                "INSERT INTO paper_references VALUES('d','https://openalex.org/Wconflict','b','now')"
            )
        value = self.graph(paper_id="a", direction="outgoing")
        self.assertEqual(len([n for n in value["nodes"] if n["kind"] == "external"]), 1)
        value = self.graph(paper_id="d")
        self.assertEqual(
            next(n for n in value["nodes"] if n["kind"] == "external")[
                "identity_status"
            ],
            "needs_review",
        )
        value = self.graph(paper_id="b", direction="incoming")
        self.assertTrue(value["identity_conflicts"])
        self.assertNotIn("d", {n["id"] for n in value["nodes"]})

    def test_corrections_and_year_filter_apply_to_nodes(self):
        with connect(self.path) as db:
            db.execute(
                "INSERT INTO corrections VALUES('b','title',?,'1')",
                (json.dumps("Reviewed title"),),
            )
        value = self.graph(paper_id="a", year_from="2024", year_to="2025")
        self.assertEqual(
            next(n for n in value["nodes"] if n["id"] == "b")["title"], "Reviewed title"
        )
        self.assertEqual({n["id"] for n in value["nodes"]}, {"a", "b"})
        self.assertGreater(value["hidden_by_year"], 0)

    def test_node_limit_paging_does_not_skip_unshown_edges(self):
        value = self.graph(paper_id="a", direction="outgoing", limit=2)
        self.assertLessEqual(len(value["nodes"]), 2)
        self.assertTrue(value["truncated"])
        next_offset = value["pages"]["outgoing"]["next_offset"]
        self.assertIsNotNone(next_offset)
        second = self.graph(
            paper_id="a", direction="outgoing", limit=2, offset=next_offset
        )
        self.assertTrue(any(n["kind"] == "external" for n in second["nodes"]))

    def test_collection_current_members_owner_empty_and_no_fake_relations(self):
        value = self.graph(collection_id=self.collection["id"])
        self.assertEqual({n["id"] for n in value["nodes"]}, {"a", "b"})
        self.assertEqual(len(value["edges"]), 1)
        with self.assertRaises(Exception):
            self.graph(user=self.other, collection_id=self.collection["id"])
        with connect(self.path) as db:
            db.execute(
                "DELETE FROM collection_items WHERE collection_id=? AND paper_id='b'",
                (self.collection["id"],),
            )
        self.assertEqual(self.graph(collection_id=self.collection["id"])["edges"], [])
        with connect(self.path) as db:
            db.execute(
                "DELETE FROM collection_items WHERE collection_id=?",
                (self.collection["id"],),
            )
        self.assertEqual(self.graph(collection_id=self.collection["id"])["nodes"], [])

    def test_invalid_parameters_and_deleted_paper(self):
        for f in (
            {"limit": 101},
            {"limit": True},
            {"direction": "invalid"},
            {"year_from": "2025", "year_to": "2024"},
            {"offset": -1},
        ):
            with self.assertRaises(ValueError):
                self.graph(paper_id="a", **f)
        with self.assertRaises(Exception):
            self.graph(paper_id="missing")

    def test_http_real_graph_and_static_vendor(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.path))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = "http://127.0.0.1:" + str(server.server_port)
        try:
            with urlopen(base + "/api/citation-graph?paper_id=a") as response:
                value = json.load(response)
            self.assertEqual(len(value["edges"]), 3)
            with urlopen(base + "/static/vendor/cytoscape.esm.min.mjs") as response:
                self.assertGreater(len(response.read()), 100000)
            for endpoint in (
                "/api/citation-graph?paper_id=missing",
                "/api/citation-graph?collection_id=" + str(self.collection["id"]),
            ):
                with self.assertRaises(HTTPError):
                    urlopen(base + endpoint)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
