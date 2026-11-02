"""检索投影一致性、全文匹配、安全标记及后台恢复的小规模验收。"""

import json
import tempfile
import unittest
from pathlib import Path
from papertrail.store import connect
from papertrail import admin_store, search_index, auth
from papertrail.search import PaperSearchService


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pt041-")
        self.path = Path(self.temp.name) / "检索 测试.db"
        self.service = PaperSearchService()
        with connect(self.path) as db:
            auth.initialize(db)
            admin_store.initialize(db)
            for key, title, abstract in [
                (
                    "a",
                    "Graph Neural Networks",
                    "Graph neural models explain molecular structures.",
                ),
                (
                    "b",
                    "C++ and C# systems",
                    "Efficient graph traversal in C++ for developers.",
                ),
                (
                    "c",
                    "Other network research",
                    "Graph models in neural systems for retrieval.",
                ),
                ("d", "RAG: retrieval augmented generation", None),
                (
                    "e",
                    "Missing abstract paper",
                    "Alice Example. Proceedings of ACL. 2023.",
                ),
                (
                    "f",
                    "<script>alert(1)</script> Graph",
                    "A safe graph example for structured systems.",
                ),
            ]:
                db.execute(
                    "INSERT INTO papers(paper_id,title,year,abstract,authors,source_record_id) VALUES(?,?,2025,?,?,?)",
                    (
                        key,
                        title,
                        abstract,
                        json.dumps(["Alice Example"]),
                        "https://example.org/" + key,
                    ),
                )

    def tearDown(self):
        self.temp.cleanup()

    def drain(self):
        for _ in range(20):
            with connect(self.path) as db:
                db.execute("BEGIN IMMEDIATE")
                search_index.advance(db, 2)
                if search_index.status(db)["ready"]:
                    return
        self.fail("索引未收敛")

    def search(self, **q):
        with connect(self.path) as db:
            return self.service.search(db, q)

    def ids(self, **q):
        return [p["paper_id"] for p in self.search(**q)["items"]]

    def test_partial_index_falls_back_then_persistent_bm25_and_fields(self):
        self.assertEqual(self.search(q="graph")["engine"], "literal_fallback")
        self.drain()
        self.assertEqual(self.search(q="graph")["engine"], "fts5_bm25")
        self.assertEqual(self.ids(q='"graph neural networks"')[0], "a")
        self.assertEqual(self.ids(q="graph neural", field="title"), ["a"])
        self.assertEqual(set(self.ids(q="graph neural")), {"a", "c"})
        self.assertEqual(len(self.ids(q="Alice", field="author")), 6)
        self.assertEqual(self.ids(q="retrieval", field="abstract"), ["c"])
        self.assertNotIn("e", self.ids(q="Proceedings", field="abstract"))

    def test_any_phrase_special_tokens_and_quoted_operators(self):
        self.drain()
        self.assertEqual(self.ids(q="C++"), ["b"])
        self.assertEqual(self.ids(q="C#"), ["b"])
        self.assertEqual(self.ids(q="RAG"), ["d"])
        self.assertEqual(set(self.ids(q="RAG neural", match="any")), {"a", "c", "d"})
        self.assertEqual(self.ids(q='"neural graph"'), [])
        self.assertEqual(self.ids(q="graph OR nonexistent"), [])
        self.assertEqual(self.ids(q="+++"), [])
        with self.assertRaises(ValueError):
            self.search(q="graph", match="anything")
        with self.assertRaises(ValueError):
            self.search(q="graph\x00")

    def test_correction_delete_restore_and_transaction_rollback(self):
        self.drain()
        with connect(self.path) as db:
            db.execute(
                "INSERT INTO corrections VALUES('a','title',?,'1')",
                (json.dumps("Corrected graph explanation"),),
            )
        self.assertFalse(self.search(q="graph")["index_status"]["ready"])
        self.assertIn("a", self.ids(q="corrected"))
        self.drain()
        self.assertIn("a", self.ids(q="corrected"))
        with connect(self.path) as db:
            db.execute("DELETE FROM corrections WHERE paper_id='a'")
        self.drain()
        self.assertNotIn("a", self.ids(q="corrected"))
        with connect(self.path) as db:
            db.execute("DELETE FROM papers WHERE paper_id='d'")
        self.assertEqual(self.ids(q="RAG"), [])
        self.drain()
        self.assertEqual(self.ids(q="RAG"), [])
        with connect(self.path) as db:
            db.execute(
                "INSERT INTO papers(paper_id,title,authors,source_record_id) VALUES('d','RAG restored','[]','https://example.org/d')"
            )
        self.drain()
        self.assertEqual(self.ids(q="RAG"), ["d"])
        try:
            with connect(self.path) as db:
                db.execute("UPDATE papers SET title='Rollback' WHERE paper_id='a'")
                raise RuntimeError()
        except RuntimeError:
            pass
        self.assertTrue(self.search(q="graph")["index_status"]["ready"])
        self.assertEqual(self.ids(q="Rollback"), [])

    def test_filters_pagination_and_safe_fragments(self):
        self.drain()
        result = self.search(q="graph", limit=2, offset=1)
        self.assertEqual(result["total"], 4)
        self.assertEqual(len(result["items"]), 2)
        self.assertEqual(self.search(q="graph", year_from="2026")["total"], 0)
        paper = self.search(q="script")["items"][0]
        self.assertEqual(
            "".join(x["text"] for x in paper["search_match"]["title"]),
            "<script>alert(1)</script> Graph",
        )
        self.assertTrue(any(x["match"] for x in paper["search_match"]["title"]))
        chunks = search_index.fragments("😀 " + chr(1) + "图" + chr(2))
        self.assertEqual(
            chunks, [{"text": "😀 ", "match": False}, {"text": "图", "match": True}]
        )

    def test_seed_recovery_and_changes_behind_cursor(self):
        with connect(self.path) as db:
            search_index.advance(db, 2)
        with connect(self.path) as db:
            db.execute(
                "INSERT INTO papers(paper_id,title,authors,source_record_id) VALUES('0','Earlier cursor paper','[]','https://example.org/zero')"
            )
        self.drain()
        self.assertEqual(self.ids(q="Earlier"), ["0"])

    def test_full_metadata_recycle_does_not_delete_fts_shadow_tables(self):
        from papertrail.data_retention import delete_metadata

        self.drain()
        with connect(self.path) as db:
            delete_metadata(db, 1, {"scope": "all"})
            self.assertEqual(
                db.execute("SELECT count(*) FROM search_fts").fetchone()[0], 0
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM search_documents").fetchone()[0], 0
            )
            db.execute("INSERT INTO search_fts(search_fts) VALUES('integrity-check')")
        self.drain()
        self.assertEqual(self.search(q="graph")["total"], 0)

    def test_separate_worker_and_rebuild_resume_without_ingest(self):
        import threading
        from papertrail.search_index import SearchIndexWorker, schedule_rebuild

        worker = SearchIndexWorker(self.path, threading.Event())
        self.assertGreater(worker.step(), 0)
        self.assertTrue(self.search(q="graph")["index_status"]["ready"])
        with connect(self.path) as db:
            schedule_rebuild(db)
        self.assertEqual(self.search(q="graph")["engine"], "literal_fallback")
        worker.step()
        self.assertEqual(self.search(q="graph")["engine"], "fts5_bm25")
        self.assertEqual(worker.step(), 0)

    def test_repeat_upsert_does_not_inherit_outer_conflict_policy(self):
        # 同一论文的待办尚未消费时，重复来源发布不能因队列唯一键而失败。
        with connect(self.path) as db:
            for number in range(3):
                db.execute(
                    "INSERT INTO papers(paper_id,title,authors,source_record_id) VALUES('a',?,'[]','https://example.org/a') ON CONFLICT(paper_id) DO UPDATE SET title=excluded.title",
                    ("Updated graph " + str(number),),
                )
            for title in ("Reviewed once", "Reviewed twice"):
                db.execute(
                    "INSERT INTO corrections(paper_id,field,value,feedback_id) VALUES('a','title',?,'1') ON CONFLICT(paper_id,field) DO UPDATE SET value=excluded.value",
                    (json.dumps(title),),
                )
        self.drain()
        self.assertEqual(self.ids(q='"Reviewed twice"'), ["a"])
