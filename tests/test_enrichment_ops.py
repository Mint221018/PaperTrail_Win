"""离线验证真实补全适配规则、共享来源限速与公开正式页解析；文件均在临时目录。"""

import io
import json
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import patch, Mock
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from papertrail import auth, admin_store
from papertrail.store import connect
from papertrail.source_budget import DeferredRequest
from papertrail.enrichment_ops import EnrichmentOperations, arxiv_link
from papertrail.managed_sources import ManagedSources
from papertrail.ingest.publication import discover_public_candidates


class Response(io.BytesIO):
    def __init__(self, body, url):
        super().__init__(body)
        self.url, self.headers, self.status = url, Message(), 200


class OperationsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="papertrail-ops-test-")
        self.root = Path(self.tmp.name)
        self.path = self.root / "test.db"
        self.pid = "a" * 64
        self.work = {
            "id": "https://openalex.org/W1",
            "title": "Example Machine Learning",
            "referenced_works": [],
        }
        with connect(self.path) as db:
            auth.initialize(db)
            admin_store.initialize(db)
            db.execute(
                "INSERT INTO papers VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    self.pid,
                    self.work["title"],
                    2026,
                    "2026-10-22",
                    None,
                    "[]",
                    None,
                    None,
                    None,
                    self.work["id"],
                ),
            )
        self.root_patch = patch(
            "papertrail.enrichment_ops.project_root", return_value=self.root
        )
        self.root_patch.start()

    def tearDown(self):
        self.root_patch.stop()
        self.tmp.cleanup()

    def test_missing_is_explicit_and_cannot_query_other_identity(self):
        client = Mock()
        ops = EnrichmentOperations(self.path, None, client)
        result = ops.run("references", self.pid, self.work)
        self.assertEqual(result["state"], "missing")
        self.assertIn("不能推断", result["reason"])
        result = ops.run("arxiv", self.pid, self.work)
        self.assertEqual(result["state"], "missing")
        client.get.assert_not_called()
        client.open.assert_not_called()
        with self.assertRaises(ValueError):
            ops.resolve_work(self.pid, {"id": "https://openalex.org/W2"})

    def test_batched_references_scope_and_cache_preserve_unresolved(self):
        calls = []

        class Client:
            def get(client, url):
                query = parse_qs(urlsplit(url).query)
                ids = query["filter"][0].split(":", 1)[1].split("|")
                calls.append(ids)
                return {
                    "results": [
                        {
                            "id": "https://openalex.org/" + identity,
                            "title": "Reference " + identity,
                            "publication_year": 2025,
                        }
                        for identity in ids
                        if identity != "W299"
                    ]
                }

        work = {
            **self.work,
            "referenced_works": [
                "https://openalex.org/W" + str(i) for i in range(100, 300)
            ],
        }
        ops = EnrichmentOperations(self.path, None, Client())
        first = ops.run("references", self.pid, work)
        self.assertEqual(first["state"], "missing")
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(len(c) <= 100 for c in calls))
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM paper_references").fetchone()[0], 200
            )
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM bibliographic_records WHERE title IS NOT NULL"
                ).fetchone()[0],
                199,
            )
        # 已保存的199条不再请求；未返回项保留在列表与下一次查询范围。
        second = ops.run("references", self.pid, work)
        self.assertEqual(second["details"]["resolved_titles"], 199)
        self.assertEqual(calls[-1], ["W299"])
        self.assertEqual(
            arxiv_link(
                {
                    "locations": [
                        {"landing_page_url": "https://arxiv.org/abs/2604.20026v1"}
                    ]
                }
            )["arxiv_id"],
            "2604.20026",
        )

    def test_quota_propagates_and_partial_references_survive(self):
        class Limited:
            def get(client, url):
                raise DeferredRequest("额度等待", 123456, "waiting_quota")

        work = {**self.work, "referenced_works": ["https://openalex.org/W77"]}
        ops = EnrichmentOperations(self.path, None, Limited())
        with self.assertRaises(DeferredRequest):
            ops.run("references", self.pid, work)
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM paper_references").fetchone()[0], 1
            )

    def test_landing_uses_declared_pdf_and_rejects_conflicting_doi(self):
        work = {"doi": "https://doi.org/10.1000/example"}
        record = {
            "pdf_candidates": [],
            "landing_candidates": [
                {
                    "url": "https://publisher.example/article",
                    "version": "publishedVersion",
                    "license": "cc-by",
                }
            ],
        }

        class Client:
            def open(client, url, **kwargs):
                return Response(
                    b'<meta name="citation_doi" content="10.1000/example"><meta name="citation_pdf_url" content="/article.pdf">',
                    url,
                )

        found, attempts = discover_public_candidates(record, work, Client())
        self.assertEqual(found[0]["url"], "https://publisher.example/article.pdf")
        self.assertEqual(found[0]["discovery_evidence"], "OA正式页面公开学术元数据")
        self.assertEqual(attempts, [])
        found, attempts = discover_public_candidates(
            record, {"doi": "https://doi.org/10.1000/other"}, Client()
        )
        self.assertEqual(found, [])
        self.assertEqual(attempts[0]["reason"], "ValueError")

        class Limited:
            def open(client, url, **kwargs):
                raise DeferredRequest("来源等待", 123456, "waiting_source")

        with self.assertRaises(DeferredRequest):
            discover_public_candidates(record, work, Limited())

    def test_managed_source_shared_arxiv_interval_and_durable_429(self):
        now = [100.0]
        calls = []

        class Opener:
            def open(client, request, **kwargs):
                calls.append(request.full_url)
                if "limited" in request.full_url:
                    headers = Message()
                    headers["Retry-After"] = "120"
                    raise HTTPError(request.full_url, 429, "limited", headers, None)
                return Response(b"content", request.full_url)

        def sleep(delay):
            now[0] += delay

        with patch("papertrail.managed_sources.validate_public_url"):
            client = ManagedSources(self.path, None, Opener(), lambda: now[0], sleep)
            client.open("https://arxiv.org/abs/2604.20026").close()
            client.open("https://export.arxiv.org/api/query?id_list=2604.20026").close()
            self.assertAlmostEqual(now[0], 103.1)
            with self.assertRaises(DeferredRequest) as caught:
                client.open("https://arxiv.org/limited")
            self.assertAlmostEqual(caught.exception.until, 226.2)
            new = ManagedSources(self.path, None, Opener(), lambda: now[0], sleep)
            with self.assertRaises(DeferredRequest):
                new.open("https://export.arxiv.org/api/query")
            self.assertEqual(len(calls), 3)

    def test_completed_item_freezes_its_pdf_instead_of_following_later_version(self):
        import hashlib
        from papertrail import enrichment_store as repository
        from papertrail.enrichment_worker import EnrichmentWorker
        from papertrail.enrichment_archive import frozen_document

        EnrichmentOperations(self.path, None, Mock())
        directory = self.root / "data/fulltext/enrichment/arxiv"
        directory.mkdir(parents=True)
        first = directory / "first.pdf"
        first.write_bytes(b"%PDF-1.4 original version")
        digest = hashlib.sha256(first.read_bytes()).hexdigest()
        with connect(self.path) as db:
            db.execute(
                "INSERT INTO paper_assets(paper_id,status,pdf_path,sha256,version) VALUES(?,?,?,?,?)",
                (self.pid, "complete", str(first.relative_to(self.root)), digest, "v1"),
            )
            repository.enqueue(db, None, ["arxiv"], paper_ids=[self.pid])

        class Operations:
            def run(ops, *args, **kwargs):
                return {"state": "complete", "reason": "已核对文件"}

        EnrichmentWorker(
            self.path, Operations(), lambda *args: {"path": "fixture"}
        ).step()
        with connect(self.path) as db:
            frozen = json.loads(
                db.execute("SELECT details FROM enrichment_items").fetchone()[0]
            )["artifact"]
            db.execute(
                "UPDATE paper_assets SET version='v2',pdf_path='data/fulltext/later.pdf'"
            )
        self.assertEqual(frozen["version"], "v1")
        with patch(
            "papertrail.enrichment_archive.project_root", return_value=self.root
        ):
            self.assertEqual(frozen_document(frozen)[0], first.resolve())
            first.write_bytes(b"%PDF-corrupted replacement")
            with self.assertRaises(ValueError):
                frozen_document(frozen)

    def test_corrupt_cache_refreshes_and_duplicate_references_are_not_missing(self):
        calls = []

        class Client:
            def get(client, url):
                calls.append(url)
                return {
                    "results": [
                        {"id": "https://openalex.org/W77", "title": "Reference title"}
                    ]
                }

        ops = EnrichmentOperations(self.path, None, Client())
        url = "https://api.openalex.org/works?filter=openalex:W77"
        import hashlib

        cache = (
            ops.cache
            / "openalex"
            / (hashlib.sha256(url.encode()).hexdigest() + ".json")
        )
        cache.parent.mkdir(parents=True)
        cache.write_text("broken cache")
        self.assertEqual(ops._json(url)["results"][0]["title"], "Reference title")
        ops._json(url)
        self.assertEqual(len(calls), 1)
        result = ops.run(
            "references",
            self.pid,
            {**self.work, "referenced_works": ["https://openalex.org/W77"] * 2},
        )
        self.assertEqual(result["state"], "complete")
        self.assertEqual(result["details"]["reference_count"], 1)
