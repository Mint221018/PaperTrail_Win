"""账户Key的加密隔离、来源预算隔离、权限边界和真实任务选用规则。"""

import io
import json
import os
import stat
import time
from email.message import Message
from unittest.mock import patch
from urllib.error import URLError

from test_admin import Fixture, page, work
import test_admin
from http.server import ThreadingHTTPServer
from http.cookiejar import CookieJar
from urllib.request import build_opener, HTTPCookieProcessor
import threading
from papertrail.server import make_handler
from papertrail import credentials, key_service
from papertrail.source_budget import (
    OpenAlexClient,
    DeferredRequest,
    budget_row,
    quota_view,
)
from papertrail.admin_tasks import UpdateWorker
from papertrail.store import connect

KEY_A = "test-key-owner-alpha-007"
KEY_B = "test-key-reader-beta-007"


class CredentialTests(Fixture):
    def test_encrypted_storage_restart_isolation_and_no_secret_in_public_metadata(self):
        credentials.save(self.path, self.admin["id"], KEY_A)
        self.assertEqual(credentials.resolve(self.path, self.admin["id"]).key, KEY_A)
        self.assertFalse(credentials.metadata(self.path, self.user["id"])["configured"])
        view = key_service.settings(self.path, self.admin)
        self.assertTrue(view["configured"])
        self.assertNotIn(KEY_A, json.dumps(view))
        self.assertNotIn(KEY_A, repr(credentials.resolve(self.path, self.admin["id"])))
        with connect(self.path) as db:
            dump = "\n".join(db.iterdump())
            self.assertNotIn(KEY_A, dump)
        master = self.path.with_name(self.path.stem + "-secrets.key")
        self.assertEqual(stat.S_IMODE(master.stat().st_mode), 0o600)
        self.assertNotIn(KEY_A.encode(), master.read_bytes())
        # 损坏或丢失主密钥不能静默改用匿名请求，更不能伪装成Key仍然有效。
        master.unlink()
        broken = key_service.settings(self.path, self.admin)
        self.assertIn("storage_error", broken)
        with self.assertRaises(ValueError):
            credentials.resolve(self.path, self.admin["id"])

    def test_default_access_and_service_credential_are_explicit_and_user_does_not_inherit(
        self,
    ):
        with patch.dict(os.environ, {"OPENALEX_API_KEY": ""}):
            self.assertFalse(
                key_service.settings(self.path, self.user)["budget"]["authenticated"]
            )
        with patch.dict(os.environ, {"OPENALEX_API_KEY": KEY_A}):
            self.assertFalse(
                key_service.settings(self.path, self.user)["budget"]["authenticated"]
            )
            self.assertTrue(
                key_service.settings(self.path, self.admin)["budget"]["authenticated"]
            )
            credentials.save(self.path, self.admin["id"], KEY_B)
            self.assertEqual(
                credentials.resolve(self.path, self.admin["id"]).key, KEY_B
            )
            credentials.remove(self.path, self.admin["id"])
            self.assertEqual(
                credentials.resolve(self.path, self.admin["id"]).key, KEY_A
            )

    def test_budgets_separate_anonymous_and_different_keys_and_preserve_same_key_limit(
        self,
    ):
        now = time.time()
        anonymous = credentials.credential_for_key(None, "无Key访问")
        headers = Message()
        headers["X-RateLimit-Remaining"] = "0"
        headers["X-RateLimit-Reset"] = "3600"
        OpenAlexClient(self.path, clock=lambda: now, credential=anonymous).observe(
            headers, now
        )
        credentials.save(self.path, self.admin["id"], KEY_A)
        own = credentials.resolve(self.path, self.admin["id"])
        seen = []

        def opener(req, timeout):
            seen.append(req.get_header("Authorization"))
            response = io.BytesIO(json.dumps(page([])).encode())
            response.headers = Message()
            response.headers["X-RateLimit-Remaining"] = "900"
            return response

        OpenAlexClient(self.path, opener, lambda: now, own).get(
            "https://api.openalex.org/works"
        )
        self.assertEqual(seen, ["Bearer " + KEY_A])
        with connect(self.path) as db:
            self.assertEqual(budget_row(db, anonymous)["remaining"], 0)
        # 同一个Key被重复保存、甚至被另一个用户保存，不能得到一份虚假的新预算。
        OpenAlexClient(self.path, credential=own).observe(headers, now)
        credentials.save(self.path, self.user["id"], KEY_A)
        same = credentials.resolve(self.path, self.user["id"])
        self.assertEqual(own.scope, same.scope)
        with self.assertRaises(DeferredRequest):
            OpenAlexClient(
                self.path,
                lambda *a, **kw: self.fail("限额内不应调用"),
                lambda: now + 1,
                same,
            ).get("https://api.openalex.org/works")
        credentials.save(self.path, self.user["id"], KEY_B)
        with connect(self.path) as db:
            self.assertIsNone(
                budget_row(db, credentials.resolve(self.path, self.user["id"]))[
                    "remaining"
                ]
            )
        credentials.remove(self.path, self.admin["id"])
        with patch.dict(os.environ, {"OPENALEX_API_KEY": ""}):
            with self.assertRaises(DeferredRequest):
                OpenAlexClient(
                    self.path,
                    clock=lambda: now + 2,
                    credential=credentials.resolve(self.path, self.admin["id"]),
                ).get("https://api.openalex.org/works")

    def test_validation_checks_saved_revision_and_keeps_setting_on_network_failure(
        self,
    ):
        calls = []

        class Client:
            def __init__(inner, database, credential):
                calls.append(credential.key)

            def get(inner, url, require_list=True):
                self.assertEqual(url, "https://api.openalex.org/rate-limit")
                self.assertFalse(require_list)
                return {}

        result = key_service.change(
            self.path, self.admin, {"action": "save", "key": KEY_A}, Client
        )
        self.assertEqual(result["verification"], "valid")
        self.assertEqual(calls, [KEY_A])
        old = credentials.resolve(self.path, self.admin["id"])
        credentials.save(self.path, self.admin["id"], KEY_B)
        self.assertFalse(
            credentials.record_verification(
                self.path, self.admin["id"], old.revision, "valid"
            )
        )
        self.assertEqual(
            credentials.metadata(self.path, self.admin["id"])["verification"],
            "not_verified",
        )

        class Offline(Client):
            def get(inner, *args, **kw):
                raise URLError("isolated test network unavailable")

        result = key_service.change(
            self.path, self.admin, {"action": "verify"}, Offline
        )
        self.assertEqual(result["verification"], "unavailable")
        self.assertEqual(credentials.resolve(self.path, self.admin["id"]).key, KEY_B)

        class Denied(Client):
            def get(inner, *args, **kw):
                raise DeferredRequest("认证错误", 0, "needs_auth")

        result = key_service.change(self.path, self.admin, {"action": "verify"}, Denied)
        self.assertEqual(result["verification"], "needs_auth")
        self.assertIsNone(result["verified_at"])
        with self.assertRaises(ValueError):
            credentials.save(self.path, self.admin["id"], "bad\nkey")
        self.assertEqual(credentials.resolve(self.path, self.admin["id"]).key, KEY_B)

    def test_worker_uses_task_owner_and_save_does_not_resume_paused_job(self):
        job = self.job()
        with connect(self.path) as db:
            db.execute("UPDATE sync_jobs SET state='paused'")
        credentials.save(self.path, self.admin["id"], KEY_A)
        credentials.save(self.path, self.user["id"], KEY_B)
        self.assertEqual(self.row("sync_jobs")["state"], "paused")
        chosen = []

        def factory(database, credential):
            chosen.append(credential.key)

            class Client:
                def get(inner, url):
                    self.assertIn("cursor=", url)
                    return page([work(1, job["day"])])

            return Client()

        runner = UpdateWorker(
            self.path, publisher=lambda *args: self.fail("此用例只读取一页，不应发布")
        )
        with patch("papertrail.admin_tasks.OpenAlexClient", factory):
            runner.tick()
            self.assertEqual(chosen, [])
            with connect(self.path) as db:
                db.execute("UPDATE sync_jobs SET state='fetching',next_run=0")
            runner.tick()
        self.assertEqual(chosen, [KEY_A])
        self.assertEqual(self.row("sync_jobs")["state"], "processing")

    def test_rate_limit_body_without_headers_updates_budget_and_discards_echoed_key(
        self,
    ):
        now = time.time()
        credential = credentials.credential_for_key(KEY_A, "我的OpenAlexKey")

        def opener(req, timeout):
            response = io.BytesIO(
                json.dumps(
                    {
                        "api_key": KEY_A,
                        "rate_limit": {
                            "credits_remaining": 10000,
                            "resets_in_seconds": 3600,
                            "credit_costs": {"list": 1},
                        },
                    }
                ).encode()
            )
            response.headers = Message()
            return response

        client = OpenAlexClient(self.path, opener, lambda: now, credential)
        result = client.get("https://api.openalex.org/rate-limit", require_list=False)
        self.assertNotIn(KEY_A, json.dumps(result))
        self.assertEqual(
            result,
            {"rate_limit": {"credits_remaining": 10000, "resets_in_seconds": 3600}},
        )
        with connect(self.path) as db:
            row = budget_row(db, credential)
            self.assertEqual(row["remaining"], 10000)
            self.assertEqual(row["reset_at"], now + 3600)
            self.assertEqual(row["requests"], 1)

    def test_credential_client_rejects_non_official_target_before_sending_key(self):
        from papertrail.source_budget import NoCredentialRedirect
        from urllib.request import Request

        client = OpenAlexClient(
            self.path, opener=lambda *a, **kw: self.fail("不得发送Key到其他来源")
        )
        for url in ("http://api.openalex.org/works", "https://other.example/works"):
            with self.assertRaises(ValueError):
                client.get(url)
        request = Request(
            "https://api.openalex.org/works",
            headers={"Authorization": "Bearer " + KEY_A},
        )
        self.assertIsNone(
            NoCredentialRedirect().redirect_request(
                request, None, 302, "Found", Message(), "https://other.example/"
            )
        )

    def test_scheduled_job_keeps_the_admin_who_enabled_the_plan(self):
        from papertrail import admin_store, admin_service

        day = admin_store.yesterday()
        with connect(self.path) as db:
            plan = admin_store.create_plan(db, 1702, day)
            admin_service.post(
                db,
                self.admin,
                "/api/admin/schedule",
                {"plan_id": plan["id"], "enabled": True},
            )
        UpdateWorker(self.path, client=object(), publisher=lambda *a: None).schedule()
        self.assertEqual(self.row("sync_jobs")["actor"], self.admin["id"])


class CredentialHttpTests(Fixture):
    """复用本机HTTP夹具，真实会话验证设置接口无法操作别人的Key。"""

    def setUp(self):
        super().setUp()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.path))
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

    request = test_admin.PermissionTests.request

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        super().tearDown()

    def test_key_settings_are_session_scoped_and_never_return_complete_key(self):
        from urllib.request import build_opener
        from urllib.error import HTTPError

        for data in (None, {"action": "remove"}):
            with self.assertRaises(HTTPError) as caught:
                self.request(build_opener(), "/api/settings/openalex", data)
            self.assertEqual(caught.exception.code, 401)

        class Client:
            def __init__(inner, *a, **kw):
                pass

            def get(inner, *a, **kw):
                return {}

        with patch("papertrail.key_service.OpenAlexClient", Client):
            result = self.request(
                self.user_browser,
                "/api/settings/openalex",
                {"action": "save", "key": KEY_B, "user_id": self.admin["id"]},
            )
        self.assertTrue(result["configured"])
        self.assertNotIn(KEY_B, json.dumps(result))
        self.assertFalse(
            self.request(self.admin_browser, "/api/settings/openalex")["configured"]
        )
        self.assertEqual(credentials.resolve(self.path, self.user["id"]).key, KEY_B)
        self.request(self.user_browser, "/api/settings/openalex", {"action": "remove"})
        self.assertFalse(
            self.request(self.user_browser, "/api/settings/openalex")["configured"]
        )
