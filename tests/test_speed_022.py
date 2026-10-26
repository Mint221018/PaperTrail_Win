"""有界并行的行为测试：真实临时SQLite/文件锁、可控HTTP夹具，不消耗来源额度。"""

import io
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from urllib.error import URLError, HTTPError
from email.message import Message

from papertrail import (
    auth,
    admin_store,
    credentials,
    enrichment_store as repo,
    reference_queue as refs,
)
from papertrail.store import connect
from papertrail.source_budget import OpenAlexClient, DeferredRequest, request_interval
from papertrail.work_control import WorkPaused
from papertrail.managed_sources import ManagedSources
from papertrail.enrichment_worker import EnrichmentWorker
from papertrail.ingest.artifact_lock import artifact_lock


def identities(url):
    value = parse_qs(urlsplit(url).query)["filter"][0]
    return value.split(":", 1)[1].split("|")


def response_for(url, missing=()):
    return {
        "meta": {},
        "results": [
            {
                "id": "https://openalex.org/" + sid,
                "title": "Reference " + sid,
                "doi": "https://doi.org/10.1000/" + sid.lower(),
                "publication_year": 2023,
            }
            for sid in identities(url)
            if sid not in missing
        ],
    }


class Response(io.BytesIO):
    def __init__(self, body, url="https://api.crossref.org/works/example"):
        super().__init__(json.dumps(body).encode())
        self.url, self.status, self.headers = url, 200, Message()


class SpeedTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pt022-speed-")
        self.root = Path(self.temp.name)
        self.path = self.root / "data/app/library.db"
        self.env = patch.dict(
            os.environ,
            {"PAPERTRAIL_PROJECT_ROOT": str(self.root), "OPENALEX_API_KEY": ""},
        )
        self.env.start()
        with connect(self.path) as db:
            auth.initialize(db)
            admin_store.initialize(db)
            self.actor = auth.create_account(
                db, "test-admin", "isolated-speed-password", "admin"
            )["id"]
            for n in range(1, 5):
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
            self.jid = repo.enqueue(
                db,
                self.actor,
                ["crossref", "references"],
                paper_ids=["1" * 64, "2" * 64],
            )["id"]

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def job(self):
        with connect(self.path) as db:
            return dict(
                db.execute(
                    "select * from enrichment_jobs where id=?", (self.jid,)
                ).fetchone()
            )

    def seed(self, n, with_doi=False):
        with connect(self.path) as db:
            for i in range(1, n + 1):
                sid = "https://openalex.org/W" + str(i + 1000)
                if with_doi:
                    db.execute(
                        "insert or ignore into bibliographic_records(source_id,doi,resolution_status,observed_at) values(?,?,'pending','fixture')",
                        (sid, "https://doi.org/10.1000/w" + str(i + 1000)),
                    )
                for pid in ["1" * 64, "2" * 64]:
                    db.execute(
                        "insert or ignore into paper_references values(?,?,NULL,'fixture')",
                        (pid, sid),
                    )
            for pid in ["1" * 64, "2" * 64]:
                refs.attach(db, self.jid, pid)

    def progress(self):
        with connect(self.path) as db:
            return refs.progress(db, self.jid)

    def assert_unleased(self):
        with connect(self.path) as db:
            self.assertEqual(
                db.execute(
                    "select count(*) from reference_targets where lease!=''"
                ).fetchone()[0],
                0,
            )

    def test_two_batches_overlap_with_disjoint_targets_and_exact_two_cap(self):
        self.seed(200)
        barrier = threading.Barrier(2)
        lock = threading.Lock()
        calls = []
        active = 0
        peak = 0

        class Client:
            def get(c, url):
                nonlocal active, peak
                with lock:
                    active += 1
                    peak = max(peak, active)
                    calls.append(identities(url))
                try:
                    barrier.wait(timeout=3)
                    return response_for(url)
                finally:
                    with lock:
                        active -= 1

        refs.run_batch(self.path, self.job(), Client())
        self.assertEqual(peak, 2)
        self.assertEqual(sorted(map(len, calls)), [100, 100])
        self.assertEqual(len(set(calls[0]) & set(calls[1])), 0)
        self.assertEqual(self.progress()["resolved"], 200)
        self.assert_unleased()

    def test_serial_control_keeps_one_batch_per_step_and_reuses_success(self):
        self.seed(200)
        calls = []

        class Client:
            def get(c, url):
                calls.append(url)
                return response_for(url)

        client = Client()
        refs.run_batch(self.path, self.job(), client, parallelism=1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.progress()["resolved"], 100)
        refs.run_batch(self.path, self.job(), client, parallelism=1)
        refs.run_batch(self.path, self.job(), client, parallelism=1)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.progress()["resolved"], 200)

    def test_crossref_follows_all_openalex_batches_and_only_one_missing_doi(self):
        self.seed(201, with_doi=True)
        events = []

        class Client:
            def get(c, url):
                events.append("openalex")
                return response_for(url, missing={"W1201"})

            def open(c, url):
                events.append("crossref")
                return Response(
                    {
                        "status": "ok",
                        "message": {
                            "DOI": "10.1000/w1201",
                            "title": ["Missing reference filled"],
                        },
                    }
                )

        client = Client()
        refs.run_batch(self.path, self.job(), client)
        self.assertEqual(events.count("openalex"), 2)
        self.assertNotIn("crossref", events)
        refs.run_batch(self.path, self.job(), client)
        self.assertEqual(events, ["openalex"] * 3)
        refs.run_batch(self.path, self.job(), client)
        self.assertEqual(events, ["openalex"] * 3 + ["crossref"])
        self.assertEqual(self.progress()["resolved"], 201)

    def test_crossref_does_not_jump_a_pending_openalex_backoff(self):
        self.seed(101, with_doi=True)
        with connect(self.path) as db:
            keys = [
                r[0]
                for r in db.execute(
                    "select target_key from reference_targets order by target_key"
                )
            ]
            db.execute("update reference_targets set oa_checked=1")
            db.execute(
                "update reference_targets set oa_checked=0,next_run=? where target_key=?",
                (time.time() + 60, keys[0]),
            )

        class Client:
            def open(c, *a):
                raise AssertionError("OpenAlex优先目标尚未完成，不应调用Crossref")

        refs.run_batch(self.path, self.job(), Client())
        self.assert_unleased()

    def test_one_batch_failure_keeps_the_other_success_and_releases_both(self):
        self.seed(200)
        number = 0
        lock = threading.Lock()

        class Client:
            def get(c, url):
                nonlocal number
                with lock:
                    number += 1
                    n = number
                if n == 1:
                    raise URLError("fixture network error")
                return response_for(url)

        refs.run_batch(self.path, self.job(), Client())
        self.assertEqual(self.progress()["resolved"], 100)
        self.assertEqual(self.progress()["pending"], 100)
        self.assert_unleased()

    def test_429_wait_is_preserved_without_discarding_other_batch(self):
        self.seed(200)
        number = 0
        lock = threading.Lock()
        until = time.time() + 120

        class Client:
            def get(c, url):
                nonlocal number
                with lock:
                    number += 1
                    n = number
                if n == 1:
                    raise DeferredRequest("fixture quota wait", until, "waiting_quota")
                return response_for(url)

        with self.assertRaises(DeferredRequest) as cm:
            refs.run_batch(self.path, self.job(), Client())
        self.assertEqual(cm.exception.until, until)
        self.assertEqual(self.progress()["resolved"], 100)
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("select sum(errors) from reference_targets").fetchone()[0], 0
            )
        self.assert_unleased()

    def test_pause_releases_both_batches_and_restart_replays_cached_responses(self):
        self.seed(200)
        barrier = threading.Barrier(2)
        paused = threading.Event()
        calls = []
        path = self.path

        class Client:
            database = str(path)

            def get(c, url):
                calls.append(url)
                barrier.wait(timeout=3)
                paused.set()
                return response_for(url)

        def check():
            if paused.is_set():
                raise WorkPaused()

        client = Client()
        with self.assertRaises(WorkPaused):
            refs.run_batch(self.path, self.job(), client, check)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.progress()["resolved"], 0)
        self.assert_unleased()
        client.get = lambda *a: (_ for _ in ()).throw(
            AssertionError("应复用刚保存的批次响应")
        )
        refs.run_batch(self.path, self.job(), client)
        self.assertEqual(self.progress()["resolved"], 200)
        self.assert_unleased()

    def test_lookup_rate_changes_only_authenticated_identity_batches(self):
        url = "https://api.openalex.org/works?filter=openalex:W1%7CW2"
        self.assertEqual(request_interval(url, True), 0.2)
        self.assertEqual(request_interval(url, False), 1)
        self.assertEqual(request_interval(url + "&search=anything", True), 1)
        self.assertEqual(
            request_interval("https://api.openalex.org/works?cursor=*", True), 1
        )
        self.assertEqual(
            request_interval(
                "https://api.openalex.org/works?filter=doi:https://doi.org/10.1000/a",
                True,
            ),
            1,
        )
        self.assertEqual(
            request_interval(
                "https://api.openalex.org/works?filter=openalex:W1%7CW2,type:article",
                True,
            ),
            1,
        )

    def test_shared_credential_rate_gate_is_atomic_and_still_honors_429(self):
        now = [100.0]
        calls = []
        key = credentials.credential_for_key("fixture-speed-key-only", "test key")
        url = "https://api.openalex.org/works?filter=openalex:W1%7CW2"

        def opener(req, timeout):
            calls.append(req.full_url)
            return Response({"meta": {}, "results": []})

        client = OpenAlexClient(self.path, opener, lambda: now[0], key)
        client.get(url)
        now[0] = 100.1
        with self.assertRaises(DeferredRequest) as cm:
            client.get(url)
        self.assertAlmostEqual(cm.exception.until, 100.2)
        self.assertEqual(len(calls), 1)
        now[0] = 100.2
        client.get(url)
        self.assertEqual(len(calls), 2)
        with connect(self.path) as db:
            db.execute(
                "update source_budgets set blocked_until=200,wait_state='waiting_source'"
            )
        with self.assertRaises(DeferredRequest) as cm:
            client.get(url)
        self.assertEqual(cm.exception.until, 200)
        self.assertEqual(len(calls), 2)

    def test_short_local_wait_checks_pause_before_sending_next_request(self):
        now = [100.0]
        calls = []
        paused = threading.Event()
        key = credentials.credential_for_key("fixture-speed-key-only", "test key")

        def opener(req, timeout):
            calls.append(req.full_url)
            return Response({"meta": {}, "results": []})

        def factory(*args, **kwargs):
            return OpenAlexClient(*args, opener=opener, **kwargs)

        def check():
            if paused.is_set():
                raise WorkPaused()

        def sleep(delay):
            now[0] += delay
            paused.set()

        client = ManagedSources(
            self.path,
            self.actor,
            clock=lambda: now[0],
            sleeper=sleep,
            cancel_check=check,
        )
        url = "https://api.openalex.org/works?filter=openalex:W1%7CW2"
        with (
            patch("papertrail.managed_sources.credentials.resolve", return_value=key),
            patch("papertrail.managed_sources.OpenAlexClient", side_effect=factory),
        ):
            client.get(url)
            with self.assertRaises(WorkPaused):
                client.get(url)
        self.assertEqual(len(calls), 1)

    def test_two_download_slots_overlap_but_never_start_a_third(self):
        with connect(self.path) as db:
            # 本测试只计下载槽；暂停setUp的书目任务，避免将独立元数据调用算成第三次下载。
            repo.control(db, self.jid, "pause")
            jid = repo.enqueue(
                db,
                self.actor,
                ["published"],
                paper_ids=[str(n) * 64 for n in range(1, 5)],
            )["id"]
        entered = threading.Event()
        release = threading.Event()
        lock = threading.Lock()
        active = 0
        peak = 0
        calls = []

        class Operations:
            def run(c, stage, pid, work, retry=False):
                nonlocal active, peak
                with lock:
                    active += 1
                    peak = max(peak, active)
                    calls.append(pid)
                    if active == 2:
                        entered.set()
                release.wait(3)
                with lock:
                    active -= 1
                return {"state": "complete", "reason": "fixture complete"}

        worker = EnrichmentWorker(
            self.path, Operations(), lambda *a: {"path": "fixture://archive"}
        )
        try:
            worker.dispatch()
            self.assertTrue(entered.wait(2))
            self.assertEqual(peak, 2)
            with connect(self.path) as db:
                repo.control(db, jid, "pause")
            release.set()
            deadline = time.monotonic() + 3
            while (
                any(not f.done() for f in worker.futures.values())
                and time.monotonic() < deadline
            ):
                time.sleep(0.01)
            worker.dispatch()
            self.assertEqual(len(calls), 2)
            with connect(self.path) as db:
                self.assertEqual(
                    db.execute(
                        "select state from enrichment_jobs where id=?", (jid,)
                    ).fetchone()[0],
                    "paused",
                )
        finally:
            release.set()
            worker.executor.shutdown()

    def test_same_cache_file_is_guarded_while_different_files_are_independent(self):
        cache = self.root / "cache"
        with artifact_lock(cache, "same-pdf"):
            with self.assertRaises(DeferredRequest) as cm:
                with artifact_lock(cache, "same-pdf"):
                    pass
            self.assertEqual(cm.exception.state, "queued")
            with artifact_lock(cache, "another-pdf"):
                pass
        with artifact_lock(cache, "same-pdf"):
            pass

    def test_two_download_clients_keep_same_source_single_connection(self):
        calls = []

        class Opener:
            def open(c, request, **kwargs):
                calls.append(request.full_url)
                return Response({}, request.full_url)

        now = [100.0]
        client = ManagedSources(
            self.path,
            self.actor,
            opener=Opener(),
            clock=lambda: now[0],
            sleeper=lambda d: now.__setitem__(0, now[0] + d),
        )
        with patch("papertrail.managed_sources.validate_public_url"):
            first = client.open("https://first.example.test/a.pdf")
            try:
                with self.assertRaises(DeferredRequest):
                    client.open("https://first.example.test/b.pdf")
                second = client.open("https://second.example.test/a.pdf")
                second.close()
                self.assertEqual(len(calls), 2)
            finally:
                first.close()

    def redirect_client(self, destination, fail=False):
        """模拟urllib真实调用跳转钩子；不用联网，不消耗来源额度。"""
        now = [100.0]
        responses = []

        def factory(handler):
            class Opener:
                def open(c, request, **kwargs):
                    if request.full_url.startswith("https://doi.org/"):
                        previous = io.BytesIO(b"redirect response")
                        responses.append(previous)
                        handler.redirect_request(
                            request, previous, 302, "Found", Message(), destination
                        )
                        previous.close()
                        if fail:
                            headers = Message()
                            headers["Retry-After"] = "120"
                            raise HTTPError(destination, 429, "limited", headers, None)
                        return Response({}, destination)
                    return Response({}, request.full_url)

            return Opener()

        client = ManagedSources(
            self.path,
            self.actor,
            clock=lambda: now[0],
            sleeper=lambda d: now.__setitem__(0, now[0] + d),
        )
        return client, factory, responses

    def test_redirect_holds_destination_limit_until_body_closes(self):
        destination = "https://publisher.example.test/article.pdf"
        client, factory, previous = self.redirect_client(destination)
        with (
            patch("papertrail.managed_sources.validate_public_url"),
            patch("papertrail.ingest.publication.validate_public_url"),
            patch("papertrail.managed_sources.build_opener", side_effect=factory),
        ):
            response = client.open("https://doi.org/10.1000/example")
            try:
                with connect(self.path) as db:
                    self.assertEqual(
                        db.execute("select count(*) from source_leases").fetchone()[0],
                        2,
                    )
                with self.assertRaises(DeferredRequest):
                    client.open(destination)
            finally:
                response.close()
        self.assertTrue(previous[0].closed)
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("select count(*) from source_leases").fetchone()[0], 0
            )

    def test_rejected_redirect_releases_origin_only_and_closes_previous_response(self):
        destination = "https://publisher.example.test/article.pdf"
        client, factory, previous = self.redirect_client(destination)
        with (
            patch("papertrail.managed_sources.validate_public_url"),
            patch("papertrail.ingest.publication.validate_public_url"),
            patch("papertrail.managed_sources.build_opener", side_effect=factory),
        ):
            active = client.open(destination)
            try:
                with self.assertRaises(DeferredRequest):
                    client.open("https://doi.org/10.1000/example")
                self.assertTrue(previous[0].closed)
                with connect(self.path) as db:
                    self.assertEqual(
                        [r[0] for r in db.execute("select source from source_leases")],
                        ["publisher:publisher.example.test"],
                    )
            finally:
                active.close()
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("select count(*) from source_leases").fetchone()[0], 0
            )

    def test_redirect_429_is_saved_for_destination_and_releases_all_leases(self):
        destination = "https://publisher.example.test/article.pdf"
        client, factory, _ = self.redirect_client(destination, fail=True)
        with (
            patch("papertrail.managed_sources.validate_public_url"),
            patch("papertrail.ingest.publication.validate_public_url"),
            patch("papertrail.managed_sources.build_opener", side_effect=factory),
        ):
            with self.assertRaises(DeferredRequest) as caught:
                client.open("https://doi.org/10.1000/example")
            self.assertEqual(caught.exception.until, 220)
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("select count(*) from source_leases").fetchone()[0], 0
            )
            self.assertEqual(
                db.execute(
                    "select http_status from source_access where source='publisher:publisher.example.test'"
                ).fetchone()[0],
                429,
            )
            self.assertIsNone(
                db.execute(
                    "select http_status from source_access where source='publisher:doi.org'"
                ).fetchone()[0]
            )

    def test_second_claim_failure_releases_first_before_any_network_request(self):
        self.seed(200)
        claim = refs._claim_batch
        calls = []

        def fail_second(*args, **kwargs):
            if calls:
                raise RuntimeError("isolated claim failure")
            calls.append(True)
            return claim(*args, **kwargs)

        class Client:
            def get(c, url):
                raise AssertionError("must not send before both claims succeed")

        with patch("papertrail.reference_queue._claim_batch", side_effect=fail_second):
            with self.assertRaisesRegex(RuntimeError, "isolated claim failure"):
                refs.run_batch(self.path, self.job(), Client())
        self.assert_unleased()
        self.assertEqual(self.progress()["pending"], 200)

    def test_concurrent_json_writers_use_distinct_temporaries_and_leave_valid_report(
        self,
    ):
        from concurrent.futures import ThreadPoolExecutor
        from papertrail.io import write_json

        path = self.root / "shared-report.json"
        barrier = threading.Barrier(2)
        replace = Path.replace

        def overlap(source, destination):
            if destination == path:
                barrier.wait(timeout=3)
            return replace(source, destination)

        with (
            patch.object(Path, "replace", overlap),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            futures = [pool.submit(write_json, path, {"result": n}) for n in (1, 2)]
            for future in futures:
                future.result()
        self.assertIn(json.loads(path.read_text())["result"], (1, 2))
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_same_paper_cannot_be_claimed_by_different_download_stages_or_jobs(self):
        from papertrail.enrichment_worker import next_item

        with connect(self.path) as db:
            first = repo.enqueue(
                db, self.actor, ["arxiv", "published"], paper_ids=["3" * 64, "4" * 64]
            )["id"]
            other = repo.enqueue(db, self.actor, ["published"], paper_ids=["3" * 64])[
                "id"
            ]
            item = next_item(db, first, "documents")
            self.assertEqual(item["paper_id"], "3" * 64)
            db.execute(
                "update enrichment_items set lease='fixture-active' where job_id=? and paper_id=? and stage=?",
                (first, item["paper_id"], item["stage"]),
            )
            self.assertEqual(next_item(db, first, "documents")["paper_id"], "4" * 64)
            self.assertIsNone(next_item(db, other, "documents"))
