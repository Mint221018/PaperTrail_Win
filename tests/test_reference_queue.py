"""共享书目与独立调度行为验证；临时SQLite、可控来源，无外部请求。"""

import io, json, os, tempfile, threading, time, unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from email.message import Message
from papertrail import (
    auth,
    admin_store,
    enrichment_store as repo,
    reference_queue as refs,
)
from papertrail.store import connect
from papertrail.enrichment_worker import EnrichmentWorker
from papertrail.managed_sources import ManagedSources
from papertrail.source_budget import DeferredRequest
from papertrail.work_control import WorkPaused


class Response(io.BytesIO):
    def __init__(self, body, url, headers=None):
        super().__init__(body)
        self.url = url
        self.status = 200
        self.headers = headers or Message()


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pt018-test-")
        self.root = Path(self.temp.name)
        self.database = self.root / "data/app/library.db"
        self.env = patch.dict(os.environ, {"PAPERTRAIL_PROJECT_ROOT": str(self.root)})
        self.env.start()
        with connect(self.database) as db:
            auth.initialize(db)
            admin_store.initialize(db)
            self.actor = auth.create_account(
                db, "test-admin", "isolated-password-only", "admin"
            )["id"]
            for n in (1, 2):
                db.execute(
                    "INSERT INTO papers(paper_id,title,year,authors,source_record_id) VALUES(?,?,?,?,?)",
                    (
                        str(n) * 64,
                        "Paper " + str(n),
                        2023,
                        "[]",
                        "https://openalex.org/W" + str(n),
                    ),
                )
            self.jobid = repo.enqueue(
                db,
                self.actor,
                ["crossref", "references"],
                paper_ids=["1" * 64, "2" * 64],
            )["id"]
        self.client_calls = []

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def attach(self, sid, doi=None, both=True):
        with connect(self.database) as db:
            if doi:
                db.execute(
                    "INSERT OR IGNORE INTO bibliographic_records(source_id,doi,resolution_status,observed_at) VALUES(?,?,?,?)",
                    (sid, doi, "pending", "2026-10-24T00:00:00+00:00"),
                )
            for p in ["1" * 64, "2" * 64] if both else ["1" * 64]:
                db.execute(
                    "INSERT OR IGNORE INTO paper_references VALUES(?,?,NULL,?)",
                    (p, sid, "now"),
                )
                refs.attach(db, self.jobid, p)

    def job(self):
        with connect(self.database) as db:
            return dict(
                db.execute(
                    "SELECT * FROM enrichment_jobs WHERE id=?", (self.jobid,)
                ).fetchone()
            )

    def status(self):
        with connect(self.database) as db:
            return refs.progress(db, self.jobid)

    def test_same_reference_across_papers_is_requested_once_and_aliases_merge(self):
        self.attach("https://openalex.org/W9")
        self.attach("https://doi.org/10.1000/nine")
        calls = []

        class Client:
            def get(c, url):
                calls.append(url)
                return {
                    "results": [
                        {
                            "id": "https://openalex.org/W9",
                            "title": "Shared reference",
                            "doi": "https://doi.org/10.1000/nine",
                        }
                    ]
                }

        refs.run_batch(self.database, self.job(), Client())
        refs.run_batch(self.database, self.job(), Client())
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.status()["unique_targets"], 1)
        self.assertEqual(self.status()["resolved"], 1)
        with connect(self.database) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM reference_tasks").fetchone()[0], 2
            )
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM bibliographic_records WHERE title='Shared reference'"
                ).fetchone()[0],
                2,
            )
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_local_paper_title_requires_no_network(self):
        with connect(self.database) as db:
            db.execute(
                "INSERT INTO papers(paper_id,title,authors,source_record_id,doi) VALUES(?,?,?,?,?)",
                (
                    "9" * 64,
                    "Already in library",
                    "[]",
                    "https://openalex.org/W9",
                    "10.1000/nine",
                ),
            )
        self.attach("https://openalex.org/W9", both=False)
        self.attach("https://doi.org/10.1000/nine", both=False)

        class NoNetwork:
            def get(c, *a):
                raise AssertionError("本地已有题名不得请求来源")

        refs.run_batch(self.database, self.job(), NoNetwork())
        self.assertEqual(self.status()["resolved"], 1)
        self.assertEqual(self.status()["methods"].get("local"), 1)

    def test_openalex_batch_precedes_crossref_fallback(self):
        self.attach("https://doi.org/10.1000/a")
        self.attach("https://doi.org/10.1000/b")
        calls = []

        class Client:
            def get(c, url):
                calls.append("openalex")
                return {
                    "results": [
                        {
                            "id": "https://openalex.org/W9",
                            "doi": "https://doi.org/10.1000/a",
                            "title": "Batch result",
                        }
                    ]
                }

            def open(c, url):
                calls.append("crossref")
                return Response(
                    json.dumps(
                        {
                            "status": "ok",
                            "message": {
                                "DOI": "10.1000/b",
                                "title": ["Fallback result"],
                            },
                        }
                    ).encode(),
                    url,
                )

        for _ in range(3):
            refs.run_batch(self.database, self.job(), Client())
        self.assertEqual(calls, ["openalex", "crossref"])
        self.assertEqual(self.status()["resolved"], 2)

    def test_reference_only_does_not_use_unselected_crossref_and_negative_is_cached(
        self,
    ):
        with connect(self.database) as db:
            db.execute("UPDATE enrichment_jobs SET sources_json='[\"references\"]'")
        self.attach("https://doi.org/10.1000/unreturned")
        calls = []

        class Client:
            def get(c, url):
                calls.append(url)
                return {"results": []}

            def open(c, url):
                raise AssertionError("不可扩展管理员选择的来源")

        refs.run_batch(self.database, self.job(), Client())
        self.attach("https://doi.org/10.1000/unreturned")
        refs.run_batch(self.database, self.job(), Client())
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.status()["not_returned"], 1)

    def test_network_failure_remains_retryable_then_failed_not_missing(self):
        self.attach("https://openalex.org/W9")

        class Broken:
            def get(c, url):
                raise URLError("offline fixture")

        for _ in range(3):
            refs.run_batch(self.database, self.job(), Broken())
            with connect(self.database) as db:
                db.execute("UPDATE reference_targets SET next_run=0")
        self.assertEqual(self.status()["failed"], 1)
        self.assertEqual(self.status()["not_found"], 0)
        with connect(self.database) as db:
            db.execute(
                "UPDATE enrichment_items SET state='failed' WHERE stage='titles'"
            )
            repo.control(db, self.jobid, "retry_failed")
            self.assertEqual(
                db.execute("SELECT errors,state FROM reference_targets").fetchone()[:],
                (0, "pending"),
            )

    def test_429_keeps_targets_pending_without_consuming_error_budget(self):
        self.attach("https://openalex.org/W9")

        class Limited:
            def get(c, url):
                raise DeferredRequest(
                    "真实来源限流", time.time() + 60, "waiting_source"
                )

        with self.assertRaises(DeferredRequest):
            refs.run_batch(self.database, self.job(), Limited())
        with connect(self.database) as db:
            row = db.execute(
                "SELECT state,errors,lease,next_run FROM reference_targets"
            ).fetchone()
            self.assertEqual(row[:3], ("pending", 0, ""))
            self.assertGreater(row[3], time.time())

    def test_crossref_404_is_distinct_from_batch_unreturned(self):
        self.attach("https://doi.org/10.1000/notfound")
        with connect(self.database) as db:
            db.execute("UPDATE enrichment_jobs SET sources_json='[\"crossref\"]'")

        class Missing:
            def open(c, url):
                raise HTTPError(url, 404, "fixture", Message(), None)

        refs.run_batch(self.database, self.job(), Missing())
        self.assertEqual(self.status()["not_found"], 1)

    def test_ambiguous_doi_response_does_not_guess_a_title(self):
        self.attach("https://doi.org/10.1000/ambiguous")

        class Client:
            def get(c, url):
                return {
                    "results": [
                        {
                            "id": "https://openalex.org/W" + str(n),
                            "doi": "https://doi.org/10.1000/ambiguous",
                            "title": "Candidate " + str(n),
                        }
                        for n in [9, 10]
                    ]
                }

        refs.run_batch(self.database, self.job(), Client())
        self.assertEqual(self.status()["needs_review"], 1)
        self.assertEqual(self.status()["resolved"], 0)

    def test_pause_stops_before_request_and_releases_target_lease(self):
        self.attach("https://openalex.org/W9")

        def paused():
            raise WorkPaused()

        with self.assertRaises(WorkPaused):
            refs.run_batch(self.database, self.job(), object(), paused)
        with connect(self.database) as db:
            self.assertEqual(
                db.execute("SELECT lease,errors FROM reference_targets").fetchone()[:],
                ("", 0),
            )

    def test_server_declared_rate_and_one_inflight_response(self):
        now = [100.0]
        calls = []

        class Opener:
            def open(c, request, **kwargs):
                calls.append(request.full_url)
                h = Message()
                h["x-rate-limit-limit"] = "5"
                h["x-rate-limit-interval"] = "1s"
                h["x-concurrency-limit"] = "1"
                return Response(b"{}", request.full_url, h)

        with patch("papertrail.managed_sources.validate_public_url"):
            client = ManagedSources(
                self.database,
                self.actor,
                Opener(),
                lambda: now[0],
                lambda delay: now.__setitem__(0, now[0] + delay),
                job_id=self.jobid,
            )
            response = client.open("https://api.crossref.org/works/10.1000/x")
            with self.assertRaises(DeferredRequest):
                client.open("https://api.crossref.org/works/10.1000/y")
            response.close()
            client.open("https://api.crossref.org/works/10.1000/y").close()
            client.open("https://api.crossref.org/works/10.1000/z").close()
        self.assertEqual(len(calls), 3)
        self.assertLess(now[0], 102)
        with connect(self.database) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM source_leases").fetchone()[0], 0
            )
            m = db.execute(
                "SELECT sum(requests),sum(successes) FROM enrichment_metrics WHERE source='crossref'"
            ).fetchone()
            self.assertEqual(m[:], (3, 3))

    def test_paused_migration_preserves_old_stages_and_adds_internal_title_steps(self):
        with connect(self.database) as db:
            db.execute("UPDATE enrichment_jobs SET state='paused'")
            db.execute("DELETE FROM enrichment_items WHERE stage='titles'")
            before = [
                tuple(x)
                for x in db.execute(
                    "SELECT paper_id,stage,state,updated FROM enrichment_items ORDER BY paper_id,stage"
                )
            ]
            repo.initialize(db)
            self.assertEqual(
                before,
                [
                    tuple(x)
                    for x in db.execute(
                        "SELECT paper_id,stage,state,updated FROM enrichment_items WHERE stage!='titles' ORDER BY paper_id,stage"
                    )
                ],
            )
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM enrichment_items WHERE stage='titles'"
                ).fetchone()[0],
                2,
            )
            self.assertEqual(
                db.execute("SELECT state FROM enrichment_jobs").fetchone()[0], "paused"
            )

    def test_blocked_download_does_not_stop_metadata_lane(self):
        entered = threading.Event()
        release = threading.Event()
        with connect(self.database) as db:
            db.execute("UPDATE enrichment_jobs SET state='paused'")
            job = repo.enqueue(
                db,
                self.actor,
                ["arxiv", "references"],
                paper_ids=["1" * 64],
                only_missing=False,
            )

        class Operations:
            def run(c, stage, pid, work, retry=False):
                if stage == "arxiv":
                    entered.set()
                    release.wait(5)
                return {"state": "complete", "reason": "isolated result"}

        worker = EnrichmentWorker(
            self.database, Operations(), lambda *a: {"path": "fixture"}
        )
        try:
            worker.dispatch()
            self.assertTrue(entered.wait(2))
            deadline = time.time() + 3
            while time.time() < deadline:
                worker.dispatch()
                with connect(self.database) as db:
                    status = db.execute(
                        "SELECT state FROM enrichment_items WHERE job_id=? AND stage='references'",
                        (job["id"],),
                    ).fetchone()[0]
                if status == "complete":
                    break
                time.sleep(0.02)
            self.assertEqual(status, "complete")
            self.assertFalse(release.is_set())
            with connect(self.database) as db:
                repo.control(db, job["id"], "pause")
        finally:
            release.set()
            worker.executor.shutdown(wait=True)
        with connect(self.database) as db:
            self.assertEqual(
                db.execute(
                    "SELECT state FROM enrichment_jobs WHERE id=?", (job["id"],)
                ).fetchone()[0],
                "paused",
            )

    def test_shared_205_targets_are_bounded_batches_and_restart_reuses_first_batch(
        self,
    ):
        with connect(self.database) as db:
            for n in range(1000, 1205):
                for p in ["1" * 64, "2" * 64]:
                    db.execute(
                        "INSERT INTO paper_references VALUES(?,?,NULL,?)",
                        (p, "https://openalex.org/W" + str(n), "now"),
                    )
            for p in ["1" * 64, "2" * 64]:
                refs.attach(db, self.jobid, p)
        from urllib.parse import parse_qs, urlsplit

        calls = []

        class Client:
            def get(c, url):
                ids = (
                    parse_qs(urlsplit(url).query)["filter"][0]
                    .split(":", 1)[1]
                    .split("|")
                )
                calls.append(ids)
                return {
                    "results": [
                        {"id": "https://openalex.org/" + i, "title": "Reference " + i}
                        for i in ids
                    ]
                }

        refs.run_batch(self.database, self.job(), Client())
        # 无内存游标依赖；后两次调用只查仍pending的独立目标。
        refs.run_batch(self.database, self.job(), Client())
        refs.run_batch(self.database, self.job(), Client())
        self.assertEqual([len(x) for x in calls], [100, 100, 5])
        self.assertEqual(self.status()["resolved"], 205)
        self.assertEqual(len(set(i for group in calls for i in group)), 205)

    def test_pending_maintenance_waits_for_running_item_lease(self):
        from papertrail import data_lifecycle as lifecycle

        with connect(self.database) as db:
            db.execute(
                "UPDATE enrichment_items SET lease='inflight',lease_pid=?,lease_until=? WHERE job_id=?",
                (os.getpid(), time.time() + 60, self.jobid),
            )
            operation = lifecycle.create_preview(
                db, self.actor, {"scope": "papers", "paper_ids": ["1" * 64]}
            )["id"]
        self.assertTrue(lifecycle.step(self.database))
        with connect(self.database) as db:
            self.assertEqual(
                db.execute(
                    "SELECT state FROM lifecycle_jobs WHERE id=?", (operation,)
                ).fetchone()[0],
                "scanning",
            )
