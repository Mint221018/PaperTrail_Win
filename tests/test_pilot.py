"""完整小批次的关键边界：原文真假、同批恢复、引用方向和更新后用户集合保留。"""
import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from subprocess import CompletedProcess
from pathlib import Path

from papertrail.details import paper_details
from papertrail.ingest.fulltext import acquire, download_pdf, fingerprint, inspect_pdf_versions
from papertrail.ingest.pilot import exclusive_run
from papertrail.ingest.pilot_collect import arxiv_identity
from papertrail.store import connect


class FakeClient:
    def __init__(self, body):
        self.body = body

    def open(self, url):
        response = io.BytesIO(self.body)
        response.url = url
        return response


class PilotTests(unittest.TestCase):
    def test_hdfs_waits_for_normal_startup_without_forcing_safe_mode(self):
        from papertrail.ingest.pilot import ensure_hdfs
        results = [CompletedProcess([], 1), CompletedProcess([], 0),
                   CompletedProcess([], 0, "Safe mode is ON"),
                   CompletedProcess([], 0, "Safe mode is OFF"), CompletedProcess([], 0)]
        with patch.dict(os.environ, {"HADOOP_HOME": "/example/hadoop"}), \
             patch("papertrail.ingest.pilot.subprocess.run", side_effect=results) as runner, \
             patch("papertrail.ingest.pilot.time.sleep") as sleeper:
            ensure_hdfs()
            sleeper.assert_called_once_with(2)
            self.assertFalse(any("leave" in call.args[0] for call in runner.call_args_list))

    def test_hdfs_unavailable_times_out_and_preserves_cluster_protection(self):
        from papertrail.ingest.pilot import ensure_hdfs
        with patch.dict(os.environ, {"HADOOP_HOME": "/example/hadoop"}), \
             patch("papertrail.ingest.pilot.subprocess.run", return_value=CompletedProcess([], 0, "Safe mode is ON")), \
             patch("papertrail.ingest.pilot.time.sleep"):
            with self.assertRaisesRegex(RuntimeError, "尚未进入可写状态"):
                ensure_hdfs()

    def test_replay_hash_ignores_cache_statistics_but_preserves_paper_changes(self):
        from papertrail.ingest.workflow import content_digest
        original = b'{"status":"complete","sha256":"abc","cache_hit":false}\n'
        replay = b'{"sha256":"abc","cache_hit":true,"status":"complete"}\n'
        changed = b'{"status":"complete","sha256":"changed","cache_hit":true}\n'
        self.assertEqual(content_digest(io.BytesIO(original), True), content_digest(io.BytesIO(replay), True))
        self.assertNotEqual(content_digest(io.BytesIO(original), True), content_digest(io.BytesIO(changed), True))

    def test_pdf_surrogate_characters_do_not_abort_utf8_output(self):
        from papertrail.ingest.pdf_text import clean_pdf_text
        self.assertEqual(clean_pdf_text("math\ud835 text"), "math? text")

    def test_html_is_not_published_as_pdf_and_partial_is_cleaned(self):
        with tempfile.TemporaryDirectory() as temporary:
            pdf = Path(temporary) / "paper.pdf"
            with self.assertRaisesRegex(ValueError, "不是PDF"):
                download_pdf("https://arxiv.org/pdf/2401.12345", pdf, FakeClient(b"<html>rate limit</html>"))
            self.assertFalse(pdf.exists())
            self.assertFalse(list(Path(temporary).glob("*.partial")))
            with self.assertRaisesRegex(ValueError, "非预期"):
                download_pdf("https://example.com/paper.pdf", pdf, FakeClient(b""))

    def test_same_batch_reuses_verified_files_without_network_and_stamp_is_self_identity(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            pdf, text = root / "p.pdf", root / "p.txt"
            pdf.write_bytes(b"verified test bytes")
            text.write_text("arXiv:2401.12345v3 [cs.SE] 12 Jan 2024\n\f\nReferences arXiv:9999.99999v8")
            record = {"source_record_id": "work:1", "arxiv_id": "2401.12345", "status": "complete", "version": None,
                      "pdf_path": str(pdf), "text_path": str(text), "sha256": fingerprint(pdf), "text_sha256": fingerprint(text)}
            (root / "records.jsonl").write_text(json.dumps(record) + "\n")
            (root / "manifest.json").write_text('{"status":"complete"}')
            # None客户端在被调用时会失败；此处必须走经过指纹检查的同批缓存。
            results = acquire([{"source_record_id": "work:1"}], root, root / "cache", None)
            self.assertTrue(results[0]["cache_hit"])
            checked = inspect_pdf_versions(results, root)
            self.assertEqual(checked[0]["version"], "v3")
            self.assertEqual(checked[0]["version_source"], "arxiv_pdf_stamp")

    def test_source_identity_requires_arxiv_location_and_run_lock_prevents_overlap(self):
        self.assertIsNone(arxiv_identity({"locations": [{"pdf_url": "https://arxiv.org/pdf/2401.12345"}]}))
        location = {"source": {"id": "https://openalex.org/S4306400194"},
                    "landing_page_url": "http://dblp.uni-trier.de/db/journals/corr/corr2401.html#abs-2401-12345"}
        self.assertEqual(arxiv_identity({"locations": [location]})["arxiv_id"], "2401.12345")
        with tempfile.TemporaryDirectory() as temporary:
            lock = Path(temporary) / "run.lock"
            with exclusive_run(lock):
                with self.assertRaisesRegex(RuntimeError, "已有数据任务"):
                    with exclusive_run(lock):
                        pass
            with exclusive_run(lock):
                pass


@unittest.skipUnless(os.environ.get("RUN_SPARK_TESTS") == "1", "需显式启用Spark集成测试")
class PilotSparkTests(unittest.TestCase):
    def test_reference_direction_text_processing_and_transaction_update_keep_collections(self):
        from papertrail.ingest.batch import process
        from papertrail.ingest.pilot_analysis import publish, relations
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            common = {"source": "openalex", "year": 2024, "publication_date": "2024-01-01", "authors": [],
                      "collected_at": "2026-10-22", "cited_by_count": 0, "abstract": "An actual abstract"}
            rows = [dict(common, source_record_id="work:1", title="First", doi="10.1234/one", references=["work:2", "work:outside", "work:2"]),
                    dict(common, source_record_id="work:2", title="Second", doi="10.1234/two", references=[])]
            source = root / "source.jsonl"
            source.write_text("".join(json.dumps(r) + "\n" for r in rows))
            catalog = root / "catalog.json"
            catalog.write_text('{"edition":"test","entries":[{"entry_id":"x","name":"Test","rank":"A"}]}')
            output = (root / "out").as_uri()
            process([str(source)], output, root / "report.json", catalog, scope="test")
            documents = root / "docs"
            documents.mkdir()
            (documents / "2401.12345.txt").write_text("Research text\nfrom PDF")
            edges = output + "/edges"
            report = relations(output, edges, documents.as_uri())
            self.assertEqual(report["reference_edges"], 2)
            self.assertEqual(report["internal_edges"], 1)
            self.assertEqual(report["fulltext_documents"], 1)
            self.assertEqual(report["fulltext_characters"], 22)
            asset = {"source_record_id": "work:1", "status": "complete", "pdf_url": "https://arxiv.org/pdf/2401.12345v1", "version": "v1", "pages": 1}
            database = root / "query.db"
            self.assertEqual(publish(output, edges, [asset], database, report, "batch1"), 2)
            with connect(database) as db:
                identity = db.execute("SELECT paper_id FROM papers WHERE title='First'").fetchone()[0]
                db.execute("INSERT INTO collections VALUES(1,'Keep me','now')")
                db.execute("INSERT INTO collection_items VALUES(1,?,'now')", (identity,))
                details = paper_details(db, identity)
                self.assertEqual(details["reference_count"], 2)
                self.assertEqual(details["fulltext"]["version"], "v1")
                self.assertNotIn("pdf_path", details["fulltext"])
            # 同批再发布必须更新，不产生重复引用，也不能删除个人收藏。
            publish(output, edges, [asset], database, report, "batch1")
            with connect(database) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM collection_items").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT count(*) FROM paper_references").fetchone()[0], 2)
                self.assertEqual(db.execute("SELECT count(*) FROM batch_papers").fetchone()[0], 2)
