"""锁竞争、暂停边界、活跃占用及日期粒度的真实SQLite/离线来源测试。"""

import io
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from contextlib import contextmanager

from papertrail import (
    auth,
    admin_store,
    admin_service,
    enrichment_store,
    publication_dates,
)
from papertrail import request_leases
from papertrail.store import connect, write_retry
from papertrail.managed_sources import ManagedSources, TrackedResponse
from papertrail.ingest.fulltext import acquire
from papertrail.work_control import WorkPaused
from papertrail.source_budget import DeferredRequest
from papertrail.enrichment_worker import EnrichmentWorker
from papertrail.details import paper_details
from papertrail.search import PaperSearchService


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="pt020-reliability-")
        self.root = Path(self.tmp.name)
        self.path = self.root / "data/app/test.db"
        self.env = patch.dict(os.environ, {"PAPERTRAIL_PROJECT_ROOT": str(self.root)})
        self.env.start()
        self.pid = "1" * 64
        with connect(self.path) as db:
            auth.initialize(db)
            admin_store.initialize(db)
            self.actor = auth.create_account(
                db, "test-admin", "test-only-password", "admin"
            )
            db.execute(
                "INSERT INTO papers VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    self.pid,
                    "Test paper",
                    2023,
                    "2023-01-01",
                    "10.1000/test",
                    "[]",
                    None,
                    None,
                    "AI",
                    "https://openalex.org/W1",
                ),
            )
            db.execute("CREATE TABLE IF NOT EXISTS counter(value INTEGER)")
            db.execute("INSERT INTO counter VALUES(0)")

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def client(self):
        return ManagedSources(self.path, self.actor["id"])

    def test_reader_does_not_block_real_writer_commit(self):
        errors = []
        finished = threading.Event()
        with connect(self.path) as reader:
            self.assertEqual(reader.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            reader.execute("BEGIN")
            self.assertEqual(
                reader.execute("SELECT value FROM counter").fetchone()[0], 0
            )

            def write():
                try:
                    write_retry(
                        self.path,
                        lambda db: db.execute("UPDATE counter SET value=value+1"),
                    )
                except Exception as error:
                    errors.append(error)
                finally:
                    finished.set()

            t = threading.Thread(target=write)
            t.start()
            committed = finished.wait(2)
            # 读事务仍看到旧快照，写事务已独立提交，不靠脏读实现并发。
            self.assertEqual(
                reader.execute("SELECT value FROM counter").fetchone()[0], 0
            )
        t.join(3)
        self.assertTrue(committed)
        self.assertEqual(errors, [])
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT value FROM counter").fetchone()[0], 1)

    def test_overview_is_query_only_even_without_budget_observation(self):
        with connect(self.path) as db:
            db.execute("DELETE FROM source_budgets")
        with connect(self.path) as db:
            before = db.total_changes
            db.execute("PRAGMA query_only=ON")
            result = admin_service.overview(db, self.actor)
            self.assertIn("sources", result)
            self.assertEqual(db.total_changes, before)
            self.assertEqual(
                db.execute("SELECT count(*) FROM source_budgets").fetchone()[0], 0
            )

    def test_competing_writers_and_overview_preserve_all_updates(self):
        def writer():
            for _ in range(20):
                write_retry(
                    self.path, lambda db: db.execute("UPDATE counter SET value=value+1")
                )

        def reader():
            for _ in range(20):
                with connect(self.path) as db:
                    db.execute("PRAGMA query_only=ON")
                    admin_service.overview(db, self.actor)

        with ThreadPoolExecutor(max_workers=5) as pool:
            futures = [pool.submit(writer) for _ in range(3)] + [
                pool.submit(reader) for _ in range(2)
            ]
            for f in futures:
                f.result(timeout=12)
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT value FROM counter").fetchone()[0], 60)
            self.assertEqual(db.execute("pragma integrity_check").fetchone()[0], "ok")

    def test_write_retry_rolls_back_before_retrying(self):
        calls = []

        def write(db):
            db.execute("UPDATE counter SET value=value+1")
            calls.append(1)
            if len(calls) == 1:
                raise sqlite3.OperationalError("database is locked")

        write_retry(self.path, write)
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT value FROM counter").fetchone()[0], 1)
        self.assertEqual(len(calls), 2)

    def test_download_pause_at_version_query_does_not_create_failure_record(self):
        class Client:
            def open(self, *a, **kw):
                raise WorkPaused()

        dest = self.root / "job"
        with self.assertRaises(WorkPaused):
            acquire(
                [{"arxiv_id": "2301.00001", "source_record_id": "fixture"}],
                dest,
                self.root / "cache",
                Client(),
            )
        self.assertFalse((dest / "records.jsonl").exists())
        self.assertFalse(list(dest.glob("*-error.json")))

    def test_download_pause_at_body_read_cleans_partial_and_preserves_pending(self):
        class Response:
            url = "https://arxiv.org/pdf/2301.00001v1"
            headers = {}
            closed = False

            def __enter__(self):
                return self

            def __exit__(self, *a):
                self.closed = True

            def read(self, *a):
                raise WorkPaused()

        response = Response()

        class Client:
            def open(self, *a, **kw):
                return response

        with patch(
            "papertrail.ingest.fulltext.resolve_versions",
            return_value={"2301.00001": {"version": "v1"}},
        ):
            with self.assertRaises(WorkPaused):
                acquire(
                    [{"arxiv_id": "2301.00001", "source_record_id": "fixture"}],
                    self.root / "job",
                    self.root / "cache",
                    Client(),
                )
        self.assertTrue(response.closed)
        self.assertFalse(list(self.root.rglob("*.partial")))
        self.assertFalse((self.root / "job/records.jsonl").exists())

    def test_worker_db_competition_keeps_pending_and_not_network_failure(self):
        with connect(self.path) as db:
            jid = enrichment_store.enqueue(
                db, self.actor["id"], ["arxiv"], paper_ids=[self.pid]
            )["id"]

        class Operations:
            def run(self, *a, **kw):
                raise sqlite3.OperationalError("database is locked")

        worker = EnrichmentWorker(self.path, Operations(), lambda *a: {})
        try:
            self.assertTrue(worker.step(jid))
        finally:
            worker.executor.shutdown()
        with connect(self.path) as db:
            item = db.execute(
                "select * from enrichment_items where job_id=?", (jid,)
            ).fetchone()
            self.assertEqual(item["state"], "pending")
            self.assertEqual(item["network_errors"], 0)
            self.assertIn("本地数据库", item["reason"])
            self.assertEqual(item["lease"], "")

    def test_worker_pause_keeps_pending_and_releases_step(self):
        with connect(self.path) as db:
            jid = enrichment_store.enqueue(
                db, self.actor["id"], ["arxiv"], paper_ids=[self.pid]
            )["id"]
        path = self.path

        class Operations:
            def run(self, *a, **kw):
                with connect(path) as db:
                    enrichment_store.control(db, jid, "pause")
                raise WorkPaused()

        worker = EnrichmentWorker(self.path, Operations(), lambda *a: {})
        try:
            worker.step(jid)
        finally:
            worker.executor.shutdown()
        with connect(self.path) as db:
            self.assertEqual(
                db.execute(
                    "select state from enrichment_jobs where id=?", (jid,)
                ).fetchone()[0],
                "paused",
            )
            row = db.execute(
                "select state,lease,attempts from enrichment_items"
            ).fetchone()
            self.assertEqual(tuple(row), ("pending", "", 0))

    def test_close_callback_is_retryable_and_runs_once_after_success(self):
        calls = []

        def release():
            calls.append(1)
            if len(calls) == 1:
                raise sqlite3.OperationalError("database is locked")

        response = TrackedResponse(io.BytesIO(b"ok"), release)
        with self.assertRaises(sqlite3.OperationalError):
            response.close()
        response.close()
        response.close()
        self.assertEqual(len(calls), 2)

    def test_active_response_is_not_reclaimed_even_after_expiry(self):
        client = self.client()
        token = client._lease("arxiv")
        try:
            with connect(self.path) as db:
                db.execute("update source_leases set expires=0")
            with self.assertRaises(DeferredRequest):
                client._lease("arxiv")
        finally:
            client._release("arxiv", token)

    def test_orphan_in_current_process_is_reclaimed_without_releasing_new_owner(self):
        client = self.client()
        token = client._lease("arxiv")
        request_leases.remove(self.path, token)
        next_token = client._lease("arxiv")
        client._release("arxiv", token)
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("select token from source_leases").fetchone()[0], next_token
            )
        client._release("arxiv", next_token)

    def test_other_live_process_lease_is_not_reclaimed(self):
        with connect(self.path) as db:
            db.execute(
                "insert into source_leases values(?,?,?,?)",
                ("arxiv", "other-process", os.getppid(), time.time() + 3600),
            )
        with self.assertRaises(DeferredRequest):
            self.client()._lease("arxiv")

    def test_release_lock_does_not_turn_closed_pdf_into_failed_download(self):
        client = self.client()
        token = client._lease("arxiv")
        with patch(
            "papertrail.store.write_retry",
            side_effect=sqlite3.OperationalError("database is locked"),
        ):
            client._release("arxiv", token)
        self.assertFalse(request_leases.contains(self.path, token))
        next_token = client._lease("arxiv")
        client._release("arxiv", next_token)

    def test_headers_write_failure_closes_socket_and_releases_source(self):
        class Response(io.BytesIO):
            url = "https://api.crossref.org/works/10.1000/test"
            headers = {}
            status = 200

        response = Response(b"{}")

        class Opener:
            def open(self, *a, **kw):
                return response

        client = ManagedSources(self.path, self.actor["id"], opener=Opener())
        with (
            patch("papertrail.managed_sources.validate_public_url"),
            patch.object(
                client,
                "_headers",
                side_effect=sqlite3.OperationalError("database is locked"),
            ),
        ):
            with self.assertRaises(sqlite3.OperationalError):
                client.open(response.url)
        self.assertTrue(response.closed)
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("select count(*) from source_leases").fetchone()[0], 0
            )

    def crossref(self, parts, doi="10.1000/test"):
        with connect(self.path) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS crossref_records(paper_id TEXT PRIMARY KEY,doi TEXT,record_json TEXT,observed_at TEXT)"
            )
            db.execute(
                "insert or replace into crossref_records values(?,?,?,?)",
                (
                    self.pid,
                    doi,
                    json.dumps({"DOI": doi, "published": {"date-parts": [parts]}}),
                    "now",
                ),
            )

    def paper(self):
        with connect(self.path) as db:
            return dict(db.execute("select * from papers").fetchone())

    def quality(self):
        with connect(self.path) as db:
            return publication_dates.quality(db, self.paper())

    def test_source_year_placeholder_is_displayed_as_year_not_january_first(self):
        q = self.quality()
        self.assertEqual(
            (q["date_precision"], q["publication_date"], q["display_date"]),
            ("year", "2023", "2023年"),
        )
        self.assertEqual(q["source_date"], "2023-01-01")

    def test_explicit_crossref_january_first_is_a_valid_day(self):
        self.crossref([2023, 1, 1])
        q = self.quality()
        self.assertEqual(
            (q["date_precision"], q["publication_date"]), ("day", "2023-01-01")
        )
        self.assertEqual(q["date_parts"], [2023, 1, 1])

    def test_crossref_year_and_month_are_not_padded(self):
        for parts, expected in [
            ([2023], ("year", "2023")),
            ([2023, 6], ("month", "2023-06")),
        ]:
            self.crossref(parts)
            q = self.quality()
            self.assertEqual((q["date_precision"], q["publication_date"]), expected)

    def test_invalid_date_or_doi_conflict_does_not_invent_precision(self):
        for parts, doi in [
            ([2023, 2, 30], "10.1000/test"),
            ([2024, 1, 1], "10.1000/test"),
            ([2023, 7, 20], "10.1000/other"),
        ]:
            self.crossref(parts, doi)
            self.assertEqual(self.quality()["date_precision"], "year")

    def test_first_of_month_without_explicit_precision_is_month_only(self):
        q = publication_dates.describe(2023, "2023-05-01")
        self.assertEqual(
            (q["date_precision"], q["publication_date"]), ("month", "2023-05")
        )

    def test_unknown_year_stays_unknown(self):
        self.assertEqual(publication_dates.describe(None)["date_precision"], "unknown")

    def test_search_and_details_share_date_precision_without_database_changes(self):
        with connect(self.path) as db:
            before = db.total_changes
            result = PaperSearchService().search(db, {"limit": "10"})["items"][0]
            detail = paper_details(db, self.pid)
            self.assertEqual(result["publication_date"], "2023")
            self.assertEqual(detail["date_quality"]["date_precision"], "year")
            self.assertEqual(
                db.execute("select publication_date from papers").fetchone()[0],
                "2023-01-01",
            )
            self.assertEqual(db.total_changes, before)

    def test_real_write_lock_during_response_close_preserves_download_and_overview(
        self,
    ):
        class Response(io.BytesIO):
            url = "https://api.crossref.org/works/10.1000/test"
            status = 200
            headers = {}

        raw = Response(b"%PDF-fixture")

        class Opener:
            def open(self, *a, **kw):
                return raw

        client = ManagedSources(self.path, self.actor["id"], opener=Opener())
        with patch("papertrail.managed_sources.validate_public_url"):
            response = client.open(raw.url)
        self.assertTrue(response.read().startswith(b"%PDF-"))
        with ThreadPoolExecutor(max_workers=1) as pool:
            with connect(self.path) as writer:
                writer.execute("BEGIN IMMEDIATE")
                writer.execute("UPDATE counter SET value=value+1")
                finished = pool.submit(response.close)
                with connect(self.path) as reader:
                    reader.execute("PRAGMA query_only=ON")
                    admin_service.overview(reader, self.actor)
            finished.result(timeout=4)
        self.assertTrue(raw.closed)
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM source_leases").fetchone()[0], 0
            )
            self.assertEqual(
                db.execute(
                    "SELECT sum(successes) FROM enrichment_metrics WHERE source='crossref'"
                ).fetchone()[0],
                1,
            )

    def test_original_crossref_snapshot_is_not_changed_by_date_read(self):
        self.crossref([2023, 8])
        with connect(self.path) as db:
            before = db.execute("SELECT record_json FROM crossref_records").fetchone()[
                0
            ]
            db.execute("PRAGMA query_only=ON")
            self.assertEqual(
                publication_dates.quality(db, self.paper())["publication_date"],
                "2023-08",
            )
            self.assertEqual(
                db.execute("SELECT record_json FROM crossref_records").fetchone()[0],
                before,
            )
