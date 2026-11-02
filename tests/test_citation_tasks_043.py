"""引用补全闭环：隔离来源、真实持久队列、共享图和有界多层，不请求外网。"""

import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from papertrail import auth, admin_store, collection_repository
from papertrail.store import connect
from papertrail.citation_tasks import CitationTaskService
from papertrail.citation_tasks_store import job_view
from papertrail.citation_worker import CitationWorker
from papertrail.citation_service import CitationGraphService
from papertrail.collection_service import CollectionService
from papertrail.source_budget import DeferredRequest

OA = "https://openalex.org/W"


def work(i, title, year, refs):
    return dict(
        id=OA + str(i),
        title=title,
        publication_year=year,
        doi="https://doi.org/10.1234/" + str(i),
        authorships=[],
        primary_location={},
        referenced_works=[OA + str(v) for v in refs],
    )


class Client:
    def __init__(self):
        self.works = {
            1: work(1, "Graph Research", 2025, [2, 3]),
            2: work(2, "Earlier Graph Models", 2022, [1, 4]),
            3: work(3, "Older Foundations", 2010, [5]),
            4: work(4, "Shared Foundation", 2020, [5]),
            5: work(5, "Ancient Results", 2000, []),
            6: work(6, "Another Study", 2025, [2]),
        }
        self.calls = []
        self.error = None

    def get(self, url):
        self.calls.append(url)
        if self.error:
            error, self.error = self.error, None
            raise error
        query = parse_qs(urlsplit(url).query)
        value = query["filter"][0]
        kind, terms = value.split(":", 1)
        result = []
        for term in terms.split("|"):
            i = int(term[1:]) if kind == "openalex" else int(term.rsplit("/", 1)[1])
            if i in self.works:
                record = dict(self.works[i])
                if "referenced_works" not in query["select"][0]:
                    record.pop("referenced_works", None)
                result.append(record)
        return {"results": result, "meta": {"count": len(result)}}

    def open(self, url):
        doi = urlsplit(url).path.split("/works/", 1)[1]
        from urllib.parse import unquote

        doi = unquote(doi)
        return io.BytesIO(
            json.dumps(
                {
                    "status": "ok",
                    "message": {
                        "DOI": doi,
                        "title": ["Graph Research"],
                        "published": {"date-parts": [[2025]]},
                        "reference": [
                            {
                                "DOI": "10.1234/4",
                                "article-title": "Shared Foundation",
                                "year": "2020",
                            }
                        ],
                    },
                }
            ).encode()
        )


class CitationTaskTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pt043-引用 测试-")
        self.path = Path(self.temp.name) / "library.db"
        self.client = Client()
        with connect(self.path) as db:
            auth.initialize(db)
            admin_store.initialize(db)
            collection_repository.initialize(db)
            self.user = auth.create_account(db, "reader", "sample-password-043")
            self.other = auth.create_account(db, "other", "sample-password-043")
            for key, n in [("a", 1), ("f", 6)]:
                db.execute(
                    "INSERT INTO papers(paper_id,title,year,doi,authors,source_record_id) VALUES(?,?,?,?,?,?)",
                    (
                        key,
                        self.client.works[n]["title"],
                        2025,
                        "10.1234/" + str(n),
                        "[]",
                        OA + str(n),
                    ),
                )
            collection = CollectionService(db, self.user).create({"name": "Research"})[
                "collection"
            ]
            self.collection = collection
            for key in ("a", "f"):
                CollectionService(db, self.user).add(
                    {"collection_id": collection["id"], "paper_id": key}
                )
        self.worker = CitationWorker(
            self.path,
            client_factory=lambda actor: self.client,
            archiver=lambda *args: {"verified": True},
        )

    def tearDown(self):
        self.temp.cleanup()

    def create(self, **params):
        with connect(self.path) as db:
            return CitationTaskService(db, self.user).create(params)["job"]

    def job(self, identity):
        with connect(self.path) as db:
            return job_view(db, identity)

    def run_job(self, job):
        for _ in range(40):
            state = self.job(job["id"])["state"]
            if state in ("complete", "completed_with_gaps", "limited", "failed"):
                return self.job(job["id"])
            self.worker.step()
        self.fail("引用任务没有收敛：" + str(self.job(job["id"])))

    def graph(self, **filters):
        with connect(self.path) as db:
            return CitationGraphService(db, self.user).graph(filters)

    def test_unknown_year_stops_expansion_and_reports_gap(self):
        self.client.works[2]["publication_year"] = None
        done = self.run_job(self.create(paper_id="a", depth=2, lookback=5))
        self.assertEqual(done["state"], "completed_with_gaps")
        with connect(self.path) as db:
            self.assertEqual(
                db.execute(
                    "SELECT state FROM citation_items WHERE job_id=? AND source_id=?",
                    (done["id"], OA + "2"),
                ).fetchone()[0],
                "missing_year",
            )
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM citation_edges WHERE source_id=?", (OA + "2",)
                ).fetchone()[0],
                0,
            )

    def test_cached_reuse_does_not_extend_source_freshness(self):
        self.run_job(self.create(paper_id="a"))
        with connect(self.path) as db:
            db.execute("UPDATE citation_documents SET fetched_at=fetched_at-100")
            before = db.execute(
                "SELECT min(fetched_at) FROM citation_documents"
            ).fetchone()[0]
        self.run_job(self.create(paper_id="a"))
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT min(fetched_at) FROM citation_documents").fetchone()[
                    0
                ],
                before,
            )

    def test_identity_conflict_is_not_published(self):
        self.client.works[1]["doi"] = "https://doi.org/10.1234/wrong"
        done = self.run_job(self.create(paper_id="a"))
        self.assertEqual(done["counts"].get("needs_review"), 1)
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM citation_edges").fetchone()[0], 0
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM citation_documents").fetchone()[0], 0
            )

    def test_retry_missing_bypasses_negative_cache_and_rebuilds_archive(self):
        self.client.works.pop(2)
        job = self.run_job(self.create(paper_id="a"))
        self.assertEqual(job["state"], "completed_with_gaps")
        self.client.works[2] = work(2, "Restored paper", 2022, [4])
        with connect(self.path) as db:
            CitationTaskService(db, self.user).control(
                {"id": job["id"], "action": "retry"}
            )
            current = db.execute(
                "SELECT archive_json,archive_revision FROM citation_jobs WHERE id=?",
                (job["id"],),
            ).fetchone()
            self.assertIsNone(current[0])
            self.assertEqual(current[1], 1)
        done = self.run_job(job)
        self.assertEqual(done["state"], "complete")
        self.assertGreater(len(self.client.calls), 2)

    def test_mirrored_edge_counts_once_and_frozen_archive_includes_external_edges(self):
        import os
        from unittest.mock import patch
        from papertrail.citation_archive import freeze

        done = self.run_job(self.create(paper_id="a", depth=2, lookback=5))
        graph = self.graph(paper_id="a", direction="outgoing")
        self.assertEqual(graph["pages"]["outgoing"]["raw_total"], 2)
        with patch.dict(os.environ, {"PAPERTRAIL_PROJECT_ROOT": self.temp.name}):
            root, remote, manifest = freeze(self.path, done["id"], lambda: None)
            self.assertEqual(manifest["counts"]["edges.jsonl"], 4)
            self.assertEqual(manifest["counts"]["nodes.jsonl"], 4)
            self.assertEqual(
                freeze(self.path, done["id"], lambda: None)[2]["sha256"],
                manifest["sha256"],
            )

    def test_deleting_processed_source_cancels_job_and_unlinks_targets(self):
        from papertrail.data_retention import delete_metadata

        done = self.run_job(self.create(collection_id=self.collection["id"]))
        with connect(self.path) as db:
            db.execute(
                "INSERT INTO citation_edges VALUES(?,?,?,?,?,?)",
                (OA + "999", OA + "1", "openalex", None, "a", "now"),
            )
            db.execute(
                "INSERT INTO lifecycle_targets(operation_id,paper_id) VALUES('fixture','a')"
            )
            delete_metadata(db, "fixture", {"scope": "selected"})
            self.assertEqual(
                db.execute(
                    "SELECT state FROM citation_jobs WHERE id=?", (done["id"],)
                ).fetchone()[0],
                "cancelled",
            )
            self.assertIsNone(
                db.execute(
                    "SELECT target_paper_id FROM citation_edges WHERE source_id=?",
                    (OA + "999",),
                ).fetchone()[0]
            )
            self.assertEqual(db.execute("SELECT count(*) FROM papers").fetchone()[0], 1)

    def test_collection_edges_across_pages_and_after_many_external_refs(self):
        with connect(self.path) as db:
            for n in range(100, 161):
                key = "p" + str(n)
                db.execute(
                    "INSERT INTO papers(paper_id,title,year,authors,source_record_id) VALUES(?,?,2025,'[]',?)",
                    (key, "Research " + str(n), OA + str(n)),
                )
                CollectionService(db, self.user).add(
                    {"collection_id": self.collection["id"], "paper_id": key}
                )
            for n in range(500):
                db.execute(
                    "INSERT INTO paper_references VALUES(?,?,NULL,'now')",
                    ("a", OA + str(10000 + n)),
                )
            db.execute(
                "INSERT INTO paper_references VALUES(?,?,NULL,'now')", ("a", OA + "160")
            )
        graph = self.graph(collection_id=self.collection["id"])
        self.assertEqual(graph["confirmed_internal_edges"], 1)
        self.assertEqual(
            {(e["source"], e["target"]) for e in graph["edges"]}, {("a", "p160")}
        )
        self.assertEqual(graph["isolated_count"], 61)
        self.assertEqual(graph["member_total"], 63)

    def test_http_owns_task_and_never_exposes_raw_source_or_credentials(self):
        import threading
        from http.server import ThreadingHTTPServer
        from urllib.request import Request, urlopen
        from urllib.error import HTTPError
        from papertrail.server import make_handler

        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.path))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        root = "http://127.0.0.1:" + str(server.server_port)
        token = auth.login(self.path, "reader", "sample-password-043")[1]
        other = auth.login(self.path, "other", "sample-password-043")[1]

        def call(path, data=None, key=token):
            request = Request(
                root + path,
                data=json.dumps(data).encode() if data is not None else None,
                headers={
                    "Content-Type": "application/json",
                    **({"Cookie": "papertrail_session=" + key} if key else {}),
                },
            )
            with urlopen(request) as response:
                return json.load(response)

        try:
            with self.assertRaises(HTTPError) as error:
                call("/api/citation-jobs", {"paper_id": "a"}, None)
            self.assertEqual(error.exception.code, 401)
            result = call(
                "/api/citation-jobs", {"collection_id": self.collection["id"]}
            )
            identity = result["job"]["id"]
            with self.assertRaises(HTTPError) as error:
                call("/api/citation-job?id=" + identity, key=other)
            self.assertEqual(error.exception.code, 404)
            with self.assertRaises(HTTPError):
                call(
                    "/api/citation-jobs",
                    {"collection_id": self.collection["id"]},
                    other,
                )
            detail = call("/api/citation-job?id=" + identity)
            self.assertEqual(len(detail["items"]), 2)
            for field in ("archive_json", "signature", "record_json", "encrypted_key"):
                self.assertNotIn(field, json.dumps(detail))
            self.assertEqual(
                call("/api/citation-jobs/control", {"id": identity, "action": "pause"})[
                    "job"
                ]["state"],
                "paused",
            )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)

    def test_recycle_waits_for_citation_worker_lock(self):
        from unittest.mock import patch
        from papertrail.ingest.pilot import exclusive_run
        from papertrail import data_lifecycle

        with connect(self.path) as db:
            db.execute(
                "INSERT INTO lifecycle_jobs(id,actor,kind,state,params,created,updated) VALUES('preview',?,'data','scanning','{}',0,0)",
                (self.user["id"],),
            )
        with (
            exclusive_run(self.path.with_suffix(".citations.lock")),
            patch("papertrail.data_lifecycle._advance") as advance,
        ):
            self.assertTrue(data_lifecycle.step(self.path))
            advance.assert_not_called()

    def test_one_layer_only_and_shared_reference_catalog_not_main_papers(self):
        job = self.create(collection_id=self.collection["id"])
        done = self.run_job(job)
        self.assertEqual(done["state"], "complete")
        self.assertEqual(done["roots"], 2)
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM papers").fetchone()[0], 2)
            self.assertEqual(
                db.execute("SELECT count(*) FROM collection_items").fetchone()[0], 2
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM citation_edges").fetchone()[0], 3
            )
        graph = self.graph(paper_id="a")
        self.assertEqual(len(graph["edges"]), 2)
        targets = {n["title"] for n in graph["nodes"]}
        self.assertIn("Earlier Graph Models", targets)
        self.assertFalse(
            any(
                "referenced_works" in parse_qs(urlsplit(url).query)["select"][0]
                and "W2" in parse_qs(urlsplit(url).query)["filter"][0]
                for url in self.client.calls
            )
        )

    def test_two_layers_year_boundary_cycles_and_global_external_root(self):
        done = self.run_job(self.create(paper_id="a", depth=2, lookback=5))
        self.assertEqual(done["state"], "complete")
        graph = self.graph(source_id=OA + "2", direction="outgoing")
        self.assertEqual(len(graph["edges"]), 2)
        self.assertIn("Shared Foundation", {n["title"] for n in graph["nodes"]})
        self.assertFalse(
            any(
                "referenced_works" in parse_qs(urlsplit(url).query)["select"][0]
                and "W3" in parse_qs(urlsplit(url).query)["filter"][0]
                for url in self.client.calls
            )
        )
        with connect(self.path) as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM citation_items WHERE job_id=?", (done["id"],)
                ).fetchone()[0],
                4,
            )

    def test_repeated_task_scope_reuses_active_job_and_completed_cache(self):
        first = self.create(paper_id="a")
        second = self.create(paper_id="a")
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(self.run_job(first)["state"], "complete")
        calls = len(self.client.calls)
        self.assertEqual(self.run_job(self.create(paper_id="a"))["state"], "complete")
        self.assertEqual(len(self.client.calls), calls)

    def test_limits_resume_and_no_repeat_network_for_partial_relationships(self):
        job = self.create(paper_id="a", max_edges=1)
        self.assertEqual(self.run_job(job)["state"], "limited")
        calls = len(self.client.calls)
        with connect(self.path) as db:
            CitationTaskService(db, self.user).control(
                {"id": job["id"], "action": "resume", "max_edges": 10}
            )
        self.assertEqual(self.run_job(job)["state"], "complete")
        # 元数据目标仍可能需要一次批查；根论文的关系请求必须复用缓存。
        root_calls = [
            url
            for url in self.client.calls
            if parse_qs(urlsplit(url).query)["filter"][0] == "openalex:W1"
        ]
        self.assertEqual(len(root_calls), 1)

    def test_pause_cancel_permission_and_collection_branch_freeze(self):
        job = self.create(collection_id=self.collection["id"])
        with connect(self.path) as db:
            with self.assertRaises(Exception):
                CitationTaskService(db, self.other).detail(job["id"])
            CitationTaskService(db, self.user).control(
                {"id": job["id"], "action": "pause"}
            )
            db.execute(
                "DELETE FROM collection_items WHERE collection_id=?",
                (self.collection["id"],),
            )
        self.assertFalse(self.worker.step())
        self.assertEqual(len(self.client.calls), 0)
        with connect(self.path) as db:
            CitationTaskService(db, self.user).control(
                {"id": job["id"], "action": "resume"}
            )
        self.assertEqual(self.run_job(job)["roots"], 2)

    def test_quota_wait_restart_and_failure_preserve_progress(self):
        job = self.create(paper_id="a")
        self.client.error = DeferredRequest("测试额度恢复后继续", time.time() + 3600)
        self.worker.step()
        self.assertEqual(self.job(job["id"])["state"], "waiting_quota")
        self.assertFalse(self.worker.step())
        with connect(self.path) as db:
            CitationTaskService(db, self.user).control(
                {"id": job["id"], "action": "resume"}
            )
        self.assertEqual(self.run_job(job)["state"], "complete")

    def test_crossref_fallback_does_not_download_pdf(self):
        self.client.works[1]["referenced_works"] = []
        done = self.run_job(self.create(paper_id="a"))
        self.assertEqual(done["state"], "complete")
        with connect(self.path) as db:
            self.assertTrue(
                db.execute(
                    "SELECT 1 FROM citation_edges WHERE provider='crossref'"
                ).fetchone()
            )

    def test_existing_complete_source_snapshot_reused_and_invalid_args(self):
        with connect(self.path) as db:
            db.execute(
                "INSERT INTO enrichment_inputs VALUES(?,?,?,?)",
                ("a", OA + "1", time.time(), json.dumps(self.client.works[1])),
            )
        self.run_job(self.create(paper_id="a"))
        self.assertFalse(
            any(
                parse_qs(urlsplit(url).query)["filter"][0] == "openalex:W1"
                for url in self.client.calls
            )
        )
        for params in (
            {"paper_id": "a", "depth": 6},
            {"paper_id": "a", "lookback": -1},
            {"collection_id": self.collection["id"], "depth": 2},
        ):
            with self.assertRaises(ValueError):
                self.create(**params)
