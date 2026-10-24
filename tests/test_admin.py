"""管理增量的行为验收：真实权限、断点恢复、额度等待、迟到补漏及人工纠错。"""

import hashlib
import io
import json
import os
import tempfile
import threading
import time
import unittest
from datetime import date, timedelta
from email.message import Message
from email.utils import formatdate
from http.cookiejar import CookieJar
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen, build_opener, HTTPCookieProcessor

from papertrail import auth, admin_store as repo
from papertrail.admin_tasks import UpdateWorker
from papertrail.source_budget import (
    OpenAlexClient,
    DeferredRequest,
    retry_at,
    quota_view,
)
from papertrail.store import connect
from papertrail.server import make_handler


def work(identity, day):
    return {
        "id": "https://openalex.org/W" + str(identity),
        "title": "Example " + str(identity),
        "publication_date": day,
        "publication_year": int(day[:4]),
        "primary_topic": {"subfield": {"id": "https://openalex.org/subfields/1702"}},
    }


def page(items, count=None, next_cursor=None):
    return {
        "results": items,
        "meta": {
            "count": len(items) if count is None else count,
            "next_cursor": next_cursor,
        },
    }


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "app.db"
        with connect(self.path) as db:
            auth.initialize(db)
            repo.initialize(db)
            self.admin = auth.create_account(
                db, "admin", "test-password-admin", "admin"
            )
            self.user = auth.create_account(db, "reader", "test-password-reader")

    def tearDown(self):
        self.tmp.cleanup()

    def job(self, start=None):
        day = start or repo.yesterday()
        with connect(self.path) as db:
            plan = repo.create_plan(db, 1702, day)
            return repo.enqueue(db, plan["id"], self.admin["id"])

    def row(self, table, identity=1):
        with connect(self.path) as db:
            return dict(
                db.execute(
                    "SELECT * FROM " + table + " WHERE id=?", (identity,)
                ).fetchone()
            )


class TaskTests(Fixture):
    def publisher(self, database, job, pages):
        items = {w["id"]: w for p in pages for w in p["results"]}
        with connect(database) as db:
            for w in items.values():
                identity = hashlib.sha256(w["id"].encode()).hexdigest()
                db.execute(
                    "INSERT INTO papers VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(paper_id) DO UPDATE SET title=excluded.title",
                    (
                        identity,
                        w["title"],
                        w["publication_year"],
                        w["publication_date"],
                        None,
                        "[]",
                        None,
                        None,
                        None,
                        w["id"],
                    ),
                )
        return {"papers": len(items), "batch": "test-only"}

    def test_repeated_start_pause_restart_and_late_record_recheck(self):
        job = self.job()
        day = job["day"]
        with connect(self.path) as db:
            self.assertEqual(repo.enqueue(db, 1, self.admin["id"])["id"], job["id"])

        class Client:
            def get(client, url):
                return page([work(1, day)])

        runner = UpdateWorker(self.path, Client(), self.publisher)
        runner.tick()
        self.assertEqual(self.row("sync_jobs")["state"], "processing")
        with connect(self.path) as db:
            repo.control(db, 1, "pause")
        runner.tick()
        self.assertEqual(self.row("sync_jobs")["state"], "paused")
        with connect(self.path) as db:
            repo.control(db, 1, "resume")
        UpdateWorker(self.path, Client(), self.publisher).tick()
        self.assertEqual(self.row("sync_jobs")["state"], "complete")
        self.assertEqual(self.row("sync_plans")["completed_day"], day)
        with connect(self.path) as db:
            repo.enqueue(db, 1, self.admin["id"])

        class LateClient:
            def get(client, url):
                return page([work(1, day), work(2, day)])

        runner = UpdateWorker(self.path, LateClient(), self.publisher)
        runner.tick()
        runner.tick()
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM papers").fetchone()[0], 2)

    def test_page_checkpoint_and_quota_restore_do_not_advance_early(self):
        job = self.job()
        day = job["day"]

        class Client:
            calls = 0

            def get(client, url):
                client.calls += 1
                if client.calls == 1:
                    return page([work(1, day)], 2, "next")
                if client.calls == 2:
                    raise DeferredRequest("额度用尽，稍后自动继续", time.time() + 3600)
                return page([work(2, day)], 2)

        client = Client()
        worker = UpdateWorker(self.path, client, self.publisher)
        with patch.dict(os.environ, {"OPENALEX_API_KEY": "test-only"}):
            worker.tick()
        self.assertEqual(self.row("sync_jobs")["cursor"], "next")
        with patch.dict(os.environ, {"OPENALEX_API_KEY": "test-only"}):
            worker.tick()
        self.assertEqual(self.row("sync_jobs")["state"], "waiting_quota")
        self.assertIsNone(self.row("sync_plans")["completed_day"])
        worker.tick()
        self.assertEqual(client.calls, 2)
        with connect(self.path) as db:
            db.execute("UPDATE sync_jobs SET next_run=0")
        with patch.dict(os.environ, {"OPENALEX_API_KEY": "test-only"}):
            UpdateWorker(self.path, client, self.publisher).tick()
        worker.tick()
        self.assertEqual(self.row("sync_jobs")["pages"], 2)
        self.assertEqual(self.row("sync_jobs")["state"], "complete")

    def test_inconsistent_pagination_is_failure_and_gap_is_not_skipped(self):
        job = self.job()
        day = job["day"]

        class BadClient:
            def get(client, url):
                return page([work(1, day)], 2)

        broken = UpdateWorker(self.path, BadClient(), self.publisher)
        broken.tick()
        broken.tick()
        self.assertEqual(self.row("sync_jobs")["state"], "failed")
        with connect(self.path) as db:
            tomorrow = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
            db.execute(
                "INSERT INTO sync_days VALUES(?,?,1,'published','test','{}')",
                (1, tomorrow),
            )
            repo.advance(db, 1)
            self.assertIsNone(
                db.execute("SELECT completed_day FROM sync_plans").fetchone()[0]
            )

    def test_scope_date_boundary_and_schedule_opt_in(self):
        job = self.job()
        with connect(self.path) as db:
            with self.assertRaises(ValueError):
                repo.enqueue(db, 999, self.admin["id"])
            db.execute("UPDATE sync_jobs SET state='complete'")
            with self.assertRaises(ValueError):
                repo.enqueue(db, 1, self.admin["id"], end=date.today().isoformat())
        worker = UpdateWorker(self.path, None, self.publisher)
        worker.schedule()
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM sync_jobs").fetchone()[0], 1
            )
            db.execute("UPDATE sync_plans SET schedule_enabled=1")
        worker.schedule()
        worker.schedule()
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM sync_jobs").fetchone()[0], 2
            )

    def test_basic_paging_above_limit_waits_for_key_without_advancing(self):
        job = self.job()

        class Client:
            def get(client, url):
                return page([work(1, job["day"])], 10001)

        with patch.dict(os.environ, {"OPENALEX_API_KEY": ""}):
            UpdateWorker(self.path, Client(), self.publisher).tick()
        self.assertEqual(self.row("sync_jobs")["state"], "needs_auth")
        self.assertIsNone(self.row("sync_plans")["completed_day"])

    def test_restart_day_resets_partial_cursor_without_deleting_library(self):
        job = self.job()

        class Client:
            def get(client, url):
                return page([work(1, job["day"])], 2)

        runner = UpdateWorker(self.path, Client(), self.publisher)
        runner.tick()
        runner.tick()
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM sync_pages").fetchone()[0], 1
            )
            repo.control(db, job["id"], "restart_day")
            self.assertEqual(
                db.execute("SELECT count(*) FROM sync_pages").fetchone()[0], 0
            )
        self.assertEqual(self.row("sync_jobs")["cursor"], "*")


class BudgetTests(Fixture):
    def test_quota_headers_persist_and_no_request_before_reset(self):
        now = time.time()
        headers = Message()
        headers["X-RateLimit-Remaining"] = "0"
        headers["X-RateLimit-Reset"] = "3600"

        class Response(io.BytesIO):
            pass

        def opener(req, timeout):
            response = Response(json.dumps(page([])).encode())
            response.headers = headers
            return response

        client = OpenAlexClient(self.path, opener, lambda: now)
        client.get("https://api.openalex.org/works")
        with self.assertRaises(DeferredRequest) as e:
            client.get("https://api.openalex.org/works")
        self.assertAlmostEqual(e.exception.until, now + 3600)
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT requests FROM source_budgets").fetchone()[0], 1
            )

    def test_429_without_zero_balance_is_not_claimed_as_daily_exhaustion(self):
        now = time.time()
        headers = Message()
        headers["Retry-After"] = "120"
        headers["X-RateLimit-Remaining"] = "826"
        headers["X-RateLimit-Reset"] = "3600"

        def limited(req, timeout):
            raise HTTPError(req.full_url, 429, "limited", headers, None)

        client = OpenAlexClient(self.path, limited, lambda: now)
        with self.assertRaises(DeferredRequest) as first:
            client.get("https://api.openalex.org/works")
        self.assertEqual(first.exception.state, "waiting_source")
        self.assertIn("未确认当日额度耗尽", str(first.exception))
        # 新客户端模拟进程重启；只读持久状态，不应再次发出HTTP请求。
        with self.assertRaises(DeferredRequest) as second:
            OpenAlexClient(
                self.path,
                lambda *a, **kw: self.fail("等待期不应请求来源"),
                lambda: now + 2,
            ).get("https://api.openalex.org/works")
        self.assertEqual(second.exception.state, "waiting_source")
        self.assertEqual(second.exception.until, now + 120)
        with connect(self.path) as db:
            row = db.execute("SELECT * FROM source_budgets").fetchone()
            self.assertEqual(row["http_status"], 429)
            self.assertEqual(row["requests"], 1)

    def test_429_zero_balance_waits_for_daily_reset_and_old_observation_expires(self):
        now = time.time()
        headers = Message()
        headers["Retry-After"] = "60"
        headers["X-RateLimit-Remaining"] = "0"
        headers["X-RateLimit-Reset"] = "3600"

        def exhausted(req, timeout):
            raise HTTPError(req.full_url, 429, "limited", headers, None)

        client = OpenAlexClient(self.path, exhausted, lambda: now)
        with self.assertRaises(DeferredRequest) as caught:
            client.get("https://api.openalex.org/works")
        self.assertEqual(caught.exception.state, "waiting_quota")
        self.assertEqual(caught.exception.until, now + 3600)
        with connect(self.path) as db:
            row = db.execute("SELECT * FROM source_budgets").fetchone()
            self.assertIn("已确认当日额度耗尽", quota_view(row, now)["status_note"])
            expired = quota_view(row, now + 3601)
            self.assertTrue(expired["observation_expired"])
            self.assertIn("待下次请求确认", expired["status_note"])
            self.assertEqual(expired["remaining"], 0)
            self.assertTrue(expired["reset_local"].endswith("+08:00"))
        # 来源恢复后的真实成功观测清除旧限制，而不是由时间到期伪造新余额。
        headers.replace_header("X-RateLimit-Remaining", "900")
        client.observe(headers, now + 3601)
        with connect(self.path) as db:
            row = db.execute("SELECT * FROM source_budgets").fetchone()
            self.assertEqual(row["message"], "")
            self.assertEqual(row["blocked_until"], 0)
            self.assertEqual(row["remaining"], 900)

    def test_429_missing_balance_does_not_reuse_old_daily_zero(self):
        now = time.time()
        with connect(self.path) as db:
            db.execute(
                "UPDATE source_budgets SET remaining=0,reset_at=?,blocked_until=0",
                (now - 1,),
            )

        def unknown(req, timeout):
            raise HTTPError(req.full_url, 429, "limited", Message(), None)

        with self.assertRaises(DeferredRequest) as caught:
            OpenAlexClient(self.path, unknown, lambda: now).get(
                "https://api.openalex.org/works"
            )
        self.assertEqual(caught.exception.state, "waiting_source")
        with connect(self.path) as db:
            self.assertIsNone(
                db.execute("SELECT remaining FROM source_budgets").fetchone()[0]
            )

    def test_long_retry_after_is_preserved_and_auth_failure_requires_action(self):
        now = time.time()
        headers = Message()
        headers["Retry-After"] = "7200"

        def limited(req, timeout):
            raise HTTPError(req.full_url, 429, "limited", headers, None)

        client = OpenAlexClient(self.path, limited, lambda: now)
        with self.assertRaises(DeferredRequest) as e:
            client.get("https://api.openalex.org/works")
        self.assertEqual(e.exception.until, now + 7200)
        self.assertAlmostEqual(
            retry_at(formatdate(now + 3600, usegmt=True), now), int(now + 3600), delta=1
        )
        with connect(self.path) as db:
            db.execute("UPDATE source_budgets SET blocked_until=0,next_request=0")

        def denied(req, timeout):
            raise HTTPError(req.full_url, 403, "denied", Message(), None)

        with self.assertRaises(DeferredRequest) as e:
            OpenAlexClient(self.path, denied, lambda: now).get(
                "https://api.openalex.org/works"
            )
        self.assertEqual(e.exception.state, "needs_auth")


class PermissionTests(Fixture):
    def setUp(self):
        super().setUp()
        with connect(self.path) as db:
            db.execute(
                "INSERT INTO papers VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    "a" * 64,
                    "Original",
                    2024,
                    "2024-01-01",
                    None,
                    "[]",
                    "Venue",
                    "Abstract",
                    "AI",
                    "https://openalex.org/W1",
                ),
            )
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), make_handler(self.path, enforce_auth=True)
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:" + str(self.server.server_port)
        self.user_browser = build_opener(HTTPCookieProcessor(CookieJar()))
        self.admin_browser = build_opener(HTTPCookieProcessor(CookieJar()))
        self.request(
            self.user_browser,
            "/api/login",
            {"username": "reader", "password": "test-password-reader"},
        )
        self.request(
            self.admin_browser,
            "/api/login",
            {"username": "admin", "password": "test-password-admin"},
        )

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        super().tearDown()

    def request(self, browser, path, data=None):
        req = Request(
            self.base + path,
            data=json.dumps(data).encode() if data is not None else None,
            headers={"Content-Type": "application/json"},
        )
        try:
            with browser.open(req) as r:
                return json.load(r)
        except HTTPError as error:
            error.close()
            raise

    def test_admin_access_is_server_enforced_registration_cannot_assign_role_and_collections_are_private(
        self,
    ):
        with self.assertRaises(HTTPError) as e:
            self.request(self.user_browser, "/api/admin/overview")
        self.assertEqual(e.exception.code, 403)
        # 新来源入口也必须在服务端拒绝普通用户，不能仅靠隐藏菜单。
        for endpoint in ("/api/admin/discovery", "/api/admin/discovery-control", "/api/admin/actions", "/api/admin/preferences", "/api/admin/history-control", "/api/admin/backfill", "/api/admin/establish", "/api/admin/data-preview", "/api/admin/data-action", "/api/admin/task-delete"):
            with self.assertRaises(HTTPError) as forbidden:
                self.request(self.user_browser, endpoint, {})
            self.assertEqual(forbidden.exception.code, 403)
        for endpoint in ("/api/admin/history", "/api/admin/history-detail?key=sync:1", "/api/admin/screening-audit?job=1", "/api/admin/sync-batches?job=1", "/api/admin/data", "/api/admin/data-detail?id=x", "/api/admin/data-papers", "/api/admin/task-delete-preview?key=sync:1"):
            with self.assertRaises(HTTPError) as forbidden:
                self.request(self.user_browser, endpoint)
            self.assertEqual(forbidden.exception.code,403)
        created = self.request(
            self.user_browser,
            "/api/register",
            {"username": "new-user", "password": "test-password-new", "role": "admin"},
        )
        self.assertEqual(created["user"]["role"], "user")
        collection = self.request(
            self.user_browser, "/api/collections", {"name": "Private"}
        )
        self.assertEqual(
            self.request(self.admin_browser, "/api/collections")["items"], []
        )
        with self.assertRaises(HTTPError) as e:
            self.request(
                self.admin_browser, "/api/collection-items?id=" + str(collection["id"])
            )
        self.assertEqual(e.exception.code, 404)

    def test_admin_overview_and_data_management_reads_are_accessible(self):
        self.assertEqual(self.request(self.admin_browser,"/api/admin/overview")["paper_count"],1)
        self.assertEqual(self.request(self.admin_browser,"/api/admin/data")["paper_count"],1)
        self.assertEqual(self.request(self.admin_browser,"/api/admin/data-papers?limit=20")["total"],1)
        job=self.job()
        preview=self.request(self.admin_browser,"/api/admin/task-delete-preview?key=sync:"+str(job['id']))
        self.assertEqual(preview['count'],1)
        self.assertTrue(preview['preview_hash'])

    def test_cached_quality_endpoint_is_bounded_and_does_not_resume_job(self):
        job = self.job()
        with connect(self.path) as db:
            repo.control(db, job["id"], "pause")
            db.execute("INSERT INTO sync_pages VALUES(?,?,?,?)", (job["id"], job["day"], "*", json.dumps(page([work(n, job["day"]) for n in range(100)]))))
        result = self.request(self.admin_browser, "/api/admin/screening-audit?job=" + str(job["id"]) + "&limit=9999")
        self.assertEqual(result["sample_size"], 80)
        self.assertEqual(result["external_requests"], 0)
        self.assertEqual(result["decisions"], {"review": 80})
        self.assertEqual(self.row("sync_jobs")["state"], "paused")
        with self.assertRaises(HTTPError) as error:
            self.request(self.admin_browser, "/api/admin/screening-audit?job=" + str(job["id"]) + "&limit=0")
        self.assertEqual(error.exception.code, 400)

    def test_feedback_correction_is_searchable_survives_recrawl_and_keeps_history(self):
        feedback = self.request(
            self.user_browser,
            "/api/feedback",
            {
                "paper_id": "a" * 64,
                "kind": "metadata",
                "field": "title",
                "note": "这个标题应该更正",
                "evidence": "https://example.org/paper",
            },
        )
        with self.assertRaises(HTTPError):
            self.request(
                self.user_browser,
                "/api/admin/review",
                {
                    "id": feedback["id"],
                    "action": "correct",
                    "reason": "核对原文",
                    "value": "Corrected",
                },
            )
        self.request(
            self.admin_browser,
            "/api/admin/review",
            {"id": feedback["id"], "action": "verify", "reason": "先核对来源再处理"},
        )
        self.assertEqual(
            self.request(self.user_browser, "/api/feedback")["items"][0]["state"],
            "verify",
        )
        self.request(
            self.admin_browser,
            "/api/admin/review",
            {
                "id": feedback["id"],
                "action": "correct",
                "reason": "核对原文后修正",
                "value": "Corrected",
            },
        )
        with connect(self.path) as db:
            db.execute("UPDATE papers SET title='Upstream overwritten'")
        result = self.request(self.user_browser, "/api/papers?q=Corrected")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["title"], "Corrected")
        detail = self.request(self.user_browser, "/api/paper-details?id=" + "a" * 64)
        self.assertEqual(detail["paper"]["title"], "Corrected")
        self.assertEqual(
            self.request(self.user_browser, "/api/feedback")["items"][0]["state"],
            "correct",
        )
        with self.assertRaises(HTTPError):
            self.request(
                self.admin_browser,
                "/api/admin/review",
                {
                    "id": feedback["id"],
                    "action": "correct",
                    "reason": "重复提交不覆盖",
                    "value": "Again",
                },
            )
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM correction_history").fetchone()[0], 1
            )

    def test_anonymous_cannot_read_collections_or_write_jobs_and_cross_origin_is_rejected(
        self,
    ):
        anonymous = build_opener()
        for path in ("/api/collections", "/api/admin/overview"):
            with self.assertRaises(HTTPError) as e:
                self.request(anonymous, path)
            self.assertEqual(e.exception.code, 401)
        req = Request(
            self.base + "/api/admin/plan",
            data=b"{}",
            headers={
                "Content-Type": "application/json",
                "Origin": "https://example.org",
            },
        )
        with self.assertRaises(HTTPError) as e:
            self.admin_browser.open(req)
        self.assertEqual(e.exception.code, 403)
