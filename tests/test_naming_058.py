"""命名功能的隔离验收：不调用真实API、不读取正式论文库或真实Key。"""

import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from papertrail import auth, admin_store
from papertrail.store import connect, write_retry
from papertrail.auth import AccessError
from papertrail.collection_service import CollectionConflict
from papertrail.topic_service import TopicService
from papertrail.naming_service import NamingService, configuration
from papertrail.naming_worker import NamingWorker
from papertrail.naming_prompts import messages, validate, fingerprint
from papertrail.naming_repository import material
from papertrail.naming_provider import DeepSeekClient, ProviderFailure


class Client:
    def __init__(self, action=None):
        self.calls = []
        self.action = action

    def complete(self, key, model, prompt, max_tokens):
        self.calls.append((key, model, prompt, max_tokens))
        if self.action:
            return self.action()
        # 合成材料身份明确且与数据源无关，不携带真实论文内容。
        value = dict(
            status="ready",
            suggested_name="图结构上的文献检索方法",
            suggested_summary="这些样本主要讨论如何利用图结构组织文献并改善检索，涵盖图表示与检索排序方法。",
            evidence_paper_ids=["p0", "p1", "p2"],
            review_note="仅依据样本，需管理员核对。",
        )
        return dict(
            content=json.dumps(value),
            usage=dict(prompt_tokens=100, completion_tokens=50, total_tokens=150),
            finish_reason="stop",
        )


class NamingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pt058-中文 空格-")
        self.path = Path(self.temp.name) / "library.db"
        self.env = patch.dict(
            os.environ,
            {"DEEPSEEK_API_KEY": "", "PAPERTRAIL_DEEPSEEK_MODEL": "deepseek-flash"},
        )
        self.env.start()
        self.serial = 0
        self.job = "a" * 32
        self.series = "b" * 32
        with connect(self.path) as db:
            auth.initialize(db)
            admin_store.initialize(db)
            self.admin = auth.create_account(
                db, "admin058", "sample-password-058", role="admin"
            )
            self.user = auth.create_account(db, "reader058", "sample-password-058")
            db.execute(
                "INSERT INTO analysis_series VALUES(?,?,?,?)",
                (self.series, "Synthetic series", "test", 1),
            )
            db.execute(
                "INSERT INTO analysis_series_revision VALUES(?,0)", (self.series,)
            )
            report = dict(
                input_sha="test-sha", usable_count=100, skipped_count=0, silhouette=0.5
            )
            db.execute(
                "INSERT INTO analysis_jobs(id,series_id,actor,state,params,input_sha,manifest,report,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    self.job,
                    self.series,
                    self.admin["id"],
                    "ready",
                    json.dumps(
                        dict(year_from=2026, year_to=2026, k=2, seed=39, sample_size=0)
                    ),
                    "test-sha",
                    json.dumps(dict(selected_count=100)),
                    json.dumps(report),
                    1,
                    1,
                ),
            )
            db.execute(
                "INSERT INTO analysis_topics VALUES(?,?,?,?,?,?)",
                (
                    self.job,
                    0,
                    "graph / retrieval",
                    json.dumps(["graph", "retrieval"]),
                    100,
                    json.dumps(["p0", "p1", "p2"]),
                ),
            )
            for i in range(100):
                abstract = (
                    "No abstract available"
                    if i == 0
                    else "We study graph representations for document retrieval and evaluate ranking methods on document networks."
                )
                db.execute(
                    "INSERT INTO papers(paper_id,title,authors,source_record_id,abstract,year) VALUES(?,?,?,?,?,?)",
                    (
                        f"p{i}",
                        f"Synthetic graph retrieval paper {i}",
                        "[]",
                        "synthetic",
                        abstract,
                        2026,
                    ),
                )
                db.execute(
                    "INSERT INTO analysis_members VALUES(?,?,?,?,?)",
                    (self.job, f"p{i}", 0, i / 100, i + 1),
                )
                db.execute(
                    "INSERT INTO analysis_inputs(job_id,paper_id,metadata_hash,has_abstract) VALUES(?,?,?,?)",
                    (self.job, f"p{i}", "hash", 1),
                )

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def service(self, method, *args, user=None):
        return write_retry(
            self.path,
            lambda db: getattr(
                NamingService(db, self.path, user or self.admin), method
            )(*args),
        )

    def settings(self):
        return self.service("settings")

    def configure(self, **extra):
        return self.service(
            "configure",
            dict(
                action="save",
                key="sk-test-only-key-058",
                model="deepseek-flash",
                expected_revision=self.settings()["revision"],
                **extra,
            ),
        )

    def generate(self, **extra):
        self.serial += 1
        return self.service(
            "generate",
            dict(
                job_id=self.job,
                topic_no=0,
                request_token="naming-token-" + str(self.serial),
                **extra,
            ),
        )

    def complete(self):
        self.configure()
        task = self.generate()["task"]
        client = Client()
        self.assertTrue(NamingWorker(self.path, client=client).step())
        return task, client

    def test_permissions_and_unconfigured_fallback(self):
        with self.assertRaises(AccessError):
            self.service("settings", user=self.user)
        with self.assertRaisesRegex(ValueError, "配置DeepSeekKey"):
            self.generate()
        with connect(self.path) as db:
            self.assertEqual(TopicService(db).catalog()["items"], [])
        self.assertFalse(self.settings()["configured"])

    def test_encrypted_key_environment_precedence_remove_and_revision(self):
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-env-key-058"}):
            self.assertEqual(self.settings()["source"], "环境变量")
            self.configure()
            self.assertNotIn("sk-test-only-key-058", json.dumps(self.settings()))
            with connect(self.path) as db:
                row = db.execute("SELECT encrypted_key FROM naming_settings").fetchone()
                self.assertNotIn(b"sk-test-only-key-058", row[0])
                self.assertEqual(
                    configuration(db, self.path, True)["key"], "sk-test-only-key-058"
                )
            self.assertEqual(
                self.path.with_name("library-secrets.key").stat().st_mode & 0o777, 0o600
            )
            with self.assertRaises(CollectionConflict):
                self.service(
                    "configure", dict(action="save", model="x", expected_revision=0)
                )
            self.service(
                "configure",
                dict(action="remove", expected_revision=self.settings()["revision"]),
            )
            self.assertEqual(self.settings()["source"], "环境变量")

    def test_sample_balanced_deterministic_and_validated_abstract(self):
        with connect(self.path) as db:
            one = material(db, self.job, 0)
            two = material(db, self.job, 0)
        self.assertEqual(one, two)
        self.assertEqual(one["sample_count"], 36)
        self.assertEqual(one["abstract_count"], 9)
        self.assertEqual(
            {
                k: sum(p["sample_type"] == k for p in one["papers"])
                for k in ("center", "boundary", "random")
            },
            {"center": 9, "boundary": 9, "random": 18},
        )
        self.assertNotIn("abstract", next(p for p in one["papers"] if p["paper_id"] == "p0"))
        self.assertEqual(
            {p["sample_type"] for p in one["papers"] if "abstract" in p},
            {"center", "boundary", "random"},
        )
        self.assertEqual(sum("abstract" in p for p in one["papers"]), 9)

    def test_large_naming_sample_preserves_both_tiers_and_budget(self):
        from papertrail.naming_prompts import (
            fit_material, estimated_tokens, MAX_ATTEMPTS, MAX_ESTIMATED_TASK_TOKENS,
        )
        from papertrail.naming_repository import sample_positions

        for members, expected in ((1, 1), (25, 25), (100, 36), (2001, 41), (80000, 96)):
            positions = sample_positions(members, "seed")
            sampled = [position for band in positions.values() for position in band]
            self.assertEqual(len(sampled), expected)
            self.assertEqual(len(set(sampled)), expected)
            self.assertTrue(all(1 <= position <= members for position in sampled))

        papers = [
            dict(paper_id=f"{i:064x}", title='长题名"' * 500, sample_type="random")
            for i in range(96)
        ]
        raw = dict(
            current_name="高密度输入", member_count=80000, sample_count=96,
            abstract_count=12, sampling_description="测试比例与预算",
            keywords=["主题"], papers=papers,
        )
        abstracts = {paper["paper_id"]: '长摘要"' * 2000 for paper in papers[:12]}
        bounded = fit_material(raw, abstracts)
        self.assertEqual(len(bounded["papers"]), 96)
        self.assertEqual(sum("abstract" in p for p in bounded["papers"]), 12)
        self.assertTrue(all(p["title"] for p in bounded["papers"]))
        self.assertTrue(all(p["abstract_truncated"] for p in bounded["papers"][:12]))
        self.assertLessEqual(
            estimated_tokens(messages(bounded)) * MAX_ATTEMPTS, MAX_ESTIMATED_TASK_TOKENS,
        )

    def test_cache_explicit_regeneration_input_change_and_frozen_record(self):
        task, client = self.complete()
        again = self.generate()
        self.assertTrue(again["reused"])
        self.assertEqual(again["task"]["id"], task["id"])
        fresh = self.generate(force=True)
        self.assertNotEqual(fresh["task"]["id"], task["id"])
        self.service("cancel", dict(id=fresh["task"]["id"]))
        with connect(self.path) as db:
            db.execute(
                "UPDATE papers SET title='Updated synthetic title' WHERE paper_id='p0'"
            )
        changed = self.generate()
        self.assertFalse(changed["reused"])
        detail = self.service("detail", task["id"])
        self.assertEqual(
            detail["input"]["material"]["papers"][0]["title"],
            "Synthetic graph retrieval paper 0",
        )
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(detail["usage"]["total_tokens"], 150)
        self.assertNotIn("sk-test-only-key-058", json.dumps(detail))

    def test_same_request_replay_and_no_cross_job_cache(self):
        task, _ = self.complete()
        replay = self.service(
            "generate",
            dict(
                job_id=self.job, topic_no=0, request_token="naming-token-1", force=True
            ),
        )
        self.assertEqual(replay["task"]["id"], task["id"])
        with connect(self.path) as db:
            db.execute(
                "UPDATE naming_tasks SET job_id=? WHERE id=?", (self.job, task["id"])
            )
        self.assertEqual(self.generate()["task"]["id"], task["id"])

    def test_publish_edit_version_conflict_and_public_browse(self):
        task, _ = self.complete()
        data = dict(
            id=task["id"],
            label="人工核对后的图检索",
            summary="人工编辑后的研究范围说明。",
            expected_revision=0,
        )
        before = self.service("status", self.job, 0)
        self.assertIsNone(before["publication"])
        self.assertEqual(self.service("publish", data)["revision"], 1)
        self.assertEqual(self.service("publish", data)["revision"], 1)
        with self.assertRaises(CollectionConflict):
            self.service("publish", {**data, "label": "过期覆盖"})
        with connect(self.path) as db:
            service = TopicService(db, self.admin)
            service.publish(
                dict(
                    id=self.job,
                    request_token="publish-test-058",
                    expected_revision=0,
                    labels={"0": "首次发布的算法名称"},
                )
            )
        with connect(self.path) as db:
            cat = TopicService(db).catalog()["items"][0]
            self.assertEqual(cat["topics"][0]["label"], data["label"])
            self.assertEqual(cat["topics"][0]["summary"], data["summary"])
            self.assertEqual(
                db.execute("SELECT count(*) FROM analysis_members").fetchone()[0], 100
            )
            self.assertEqual(
                db.execute("SELECT label FROM analysis_topics").fetchone()[0],
                "首次发布的算法名称",
            )
        self.service(
            "publish", {**data, "label": "再次核对名称", "expected_revision": 1}
        )
        self.assertEqual(len(self.service("status", self.job, 0)["history"]), 2)

    def test_invalidated_input_cannot_generate_or_publish(self):
        task, _ = self.complete()
        with connect(self.path) as db:
            db.execute("DELETE FROM papers WHERE paper_id='p0'")
        with self.assertRaisesRegex(ValueError, "删除"):
            self.generate()
        with self.assertRaisesRegex(ValueError, "删除"):
            self.service(
                "publish",
                dict(id=task["id"], label="名称", summary="简介", expected_revision=0),
            )

    def test_retry_limits_and_quota_wait(self):
        self.configure()
        task = self.generate()["task"]

        def limited():
            raise ProviderFailure("来源限流", True, 60)

        worker = NamingWorker(self.path, client=Client(limited))
        for i in range(3):
            self.assertTrue(worker.step())
            state = self.service("detail", task["id"])
            self.assertEqual(state["attempt"], i + 1)
            self.assertEqual(state["state"], "waiting" if i < 2 else "failed")
            if i < 2:
                self.assertFalse(worker.step())
                with connect(self.path) as db:
                    db.execute("UPDATE naming_tasks SET next_run=0")

    def test_cancel_late_response_records_usage_but_never_applies_result(self):
        self.configure()
        task = self.generate()["task"]

        def cancel():
            self.service("cancel", dict(id=task["id"]))
            return Client().complete(None, None, None, None)

        NamingWorker(self.path, client=Client(cancel)).step()
        state = self.service("detail", task["id"])
        self.assertEqual(state["state"], "cancelled")
        self.assertIsNone(state["result"])
        self.assertEqual(state["usage"]["total_tokens"], 150)
        with self.assertRaises(ValueError):
            self.service(
                "publish",
                dict(id=task["id"], label="名称", summary="简介", expected_revision=0),
            )

    def test_single_slot_does_not_hold_database_during_network(self):
        self.configure()
        task = self.generate()["task"]
        reached = threading.Event()
        release = threading.Event()

        def slow():
            reached.set()
            release.wait(3)
            return Client().complete(None, None, None, None)

        first = NamingWorker(self.path, client=Client(slow))
        thread = threading.Thread(target=first.step)
        thread.start()
        try:
            self.assertTrue(reached.wait(2))
            self.assertFalse(NamingWorker(self.path, client=Client()).step())
            self.service("cancel", dict(id=task["id"]))
        finally:
            release.set()
            thread.join(3)
        self.assertFalse(thread.is_alive())

    def test_crash_recovery_requires_explicit_retry(self):
        self.configure()
        task = self.generate()["task"]
        with connect(self.path) as db:
            db.execute("UPDATE naming_tasks SET state='processing',lease_until=1")
        client = Client()
        self.assertFalse(NamingWorker(self.path, client=client).step())
        self.assertEqual(self.service("detail", task["id"])["state"], "failed")
        self.assertEqual(client.calls, [])

    def test_foreign_keys_allow_analysis_cleanup(self):
        task, _ = self.complete()
        self.service(
            "publish",
            dict(id=task["id"], label="名称", summary="简介", expected_revision=0),
        )
        with connect(self.path) as db:
            db.execute("DELETE FROM analysis_members WHERE job_id=?", (self.job,))
            db.execute("DELETE FROM analysis_topics WHERE job_id=?", (self.job,))
            self.assertEqual(
                db.execute("SELECT count(*) FROM naming_tasks").fetchone()[0], 0
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM naming_revisions").fetchone()[0], 0
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM naming_publications").fetchone()[0], 0
            )

    def test_partial_recycle_removes_frozen_naming_material_and_keeps_key(self):
        from papertrail.data_retention import delete_metadata

        task, _ = self.complete()
        self.service(
            "publish",
            dict(id=task["id"], label="名称", summary="简介", expected_revision=0),
        )
        with connect(self.path) as db:
            db.execute(
                "INSERT INTO lifecycle_targets VALUES(?,?)", ("cleanup058", "p0")
            )
            delete_metadata(db, "cleanup058", dict(scope="papers", paper_ids=["p0"]))
            self.assertEqual(
                db.execute("SELECT count(*) FROM naming_tasks").fetchone()[0], 0
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM naming_revisions").fetchone()[0], 0
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM naming_publications").fetchone()[0], 0
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM naming_settings").fetchone()[0], 1
            )

    def test_invalid_and_truncated_output_never_publishes(self):
        self.configure()
        task = self.generate()["task"]

        def bad():
            return dict(
                content="not json", usage={"total_tokens": 12}, finish_reason="stop"
            )

        NamingWorker(self.path, client=Client(bad)).step()
        detail = self.service("detail", task["id"])
        self.assertEqual(detail["state"], "failed")
        self.assertEqual(detail["usage"]["total_tokens"], 12)
        self.assertEqual(detail["raw_output"], "not json")
        self.assertIsNone(self.service("status", self.job, 0)["publication"])

    def test_validation_rejects_hallucinated_evidence_and_insufficient_names(self):
        content = json.loads(Client().complete(None, None, None, None)["content"])
        papers = [{"paper_id": "p0"}, {"paper_id": "p1"}, {"paper_id": "p2"}]
        self.assertEqual(validate(json.dumps(content), papers)["status"], "ready")
        content["evidence_paper_ids"] = ["fake"]
        with self.assertRaisesRegex(ValueError, "样本外"):
            validate(json.dumps(content), papers)
        content.update(
            status="insufficient_evidence",
            suggested_name=None,
            suggested_summary=None,
            evidence_paper_ids=[],
        )
        self.assertEqual(
            validate(json.dumps(content), papers)["status"], "insufficient_evidence"
        )
        content["suggested_name"] = "猜测的标题"
        with self.assertRaisesRegex(ValueError, "证据不足"):
            validate(json.dumps(content), papers)

    def test_http_routes_permissions_and_safe_settings(self):
        from http.server import ThreadingHTTPServer
        from urllib.request import Request, urlopen
        from urllib.error import HTTPError
        from papertrail.server import make_handler

        _, admin_token = auth.login(self.path, "admin058", "sample-password-058")
        _, reader_token = auth.login(self.path, "reader058", "sample-password-058")
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.path))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def req(path, token=None, payload=None):
            with urlopen(
                Request(
                    "http://127.0.0.1:" + str(server.server_port) + path,
                    data=json.dumps(payload).encode() if payload is not None else None,
                    headers={
                        "Content-Type": "application/json",
                        **({"Cookie": "papertrail_session=" + token} if token else {}),
                    },
                )
            ) as response:
                return json.load(response)

        try:
            for path, payload in (
                ("/api/admin/naming/settings", None),
                ("/api/admin/naming/generate", {}),
            ):
                for token, status in ((None, 401), (reader_token, 403)):
                    with self.assertRaises(HTTPError) as caught:
                        req(path, token, payload)
                    self.assertEqual(caught.exception.code, status)
                    caught.exception.close()
            settings = req("/api/admin/naming/settings", admin_token)
            self.assertFalse(settings["configured"])
            req(
                "/api/admin/naming/settings",
                admin_token,
                dict(
                    action="save",
                    expected_revision=0,
                    key="sk-http-only-test-key",
                    model="deepseek-flash",
                ),
            )
            self.assertNotIn(
                "sk-http-only-test-key",
                json.dumps(req("/api/admin/naming/settings", admin_token)),
            )
            task = req(
                "/api/admin/naming/generate",
                admin_token,
                dict(job_id=self.job, topic_no=0, request_token="http-naming-058"),
            )["task"]
            self.assertEqual(task["state"], "queued")
            req("/api/admin/naming/cancel", admin_token, dict(id=task["id"]))
            self.assertEqual(
                req("/api/admin/naming/detail?id=" + task["id"], admin_token)["state"],
                "cancelled",
            )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(2)

    def test_request_uses_fixed_endpoint_json_non_thinking_and_limits(self):
        from io import BytesIO

        response = BytesIO(
            json.dumps(
                dict(
                    choices=[dict(message={"content": "{}"}, finish_reason="stop")],
                    usage={"total_tokens": 4},
                )
            ).encode()
        )
        with patch(
            "papertrail.naming_provider.urlopen", return_value=response
        ) as open_request:
            result = DeepSeekClient().complete(
                "sk-synthetic-test",
                "deepseek-flash",
                [{"role": "user", "content": "json"}],
                32,
            )
        request = open_request.call_args.args[0]
        body = json.loads(request.data)
        self.assertEqual(request.full_url, "https://api.deepseek.com/chat/completions")
        self.assertEqual(body["thinking"], {"type": "disabled"})
        self.assertEqual(body["max_tokens"], 32)
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertEqual(open_request.call_args.kwargs["timeout"], 40)
        self.assertEqual(result["usage"]["total_tokens"], 4)

    def test_provider_auth_error_does_not_expose_response_body(self):
        from io import BytesIO
        from urllib.error import HTTPError

        failure = HTTPError(
            "https://api.deepseek.com",
            401,
            "Unauthorized",
            {},
            BytesIO(b"sk-private-must-not-escape"),
        )
        with patch("papertrail.naming_provider.urlopen", side_effect=failure):
            with self.assertRaises(ProviderFailure) as caught:
                DeepSeekClient().complete("sk-local-test", "model", [], 32)
        self.assertNotIn("sk-private", str(caught.exception))
        self.assertFalse(caught.exception.retryable)


if __name__ == "__main__":
    unittest.main()
