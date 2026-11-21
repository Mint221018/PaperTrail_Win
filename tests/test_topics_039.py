"""主题工作台的事务、权限、固定输入、公开发布、选取及回收；不使用正式库或外网。"""

import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from papertrail import auth, admin_store, collection_repository, data_retention
from papertrail.store import connect
from papertrail.topic_service import TopicService, ALGORITHM
from papertrail.topic_classification import CLASSIFICATION_ALGORITHM
from papertrail.topic_worker import TopicWorker
from papertrail.collection_service import CollectionConflict, CollectionService


class TopicTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pt039-中文 空格-")
        self.root = Path(self.temp.name)
        self.path = self.root / "data/app/library.db"
        self.env = patch.dict(os.environ, {"PAPERTRAIL_PROJECT_ROOT": str(self.root)})
        self.env.start()
        self.serial = 0
        with connect(self.path) as db:
            auth.initialize(db)
            admin_store.initialize(db)
            collection_repository.initialize(db)
            self.admin = auth.create_account(
                db, "admin039", "sample-password-039", role="admin"
            )
            self.user = auth.create_account(db, "user039", "sample-password-039")
            self.other = auth.create_account(db, "other039", "sample-password-039")
            for i in range(30):
                db.execute(
                    "INSERT INTO papers(paper_id,title,year,authors,abstract,topic,source_record_id) VALUES(?,?,?,?,?,?,?)",
                    (
                        f"p{i:03}",
                        f"Graph neural retrieval systems {i}",
                        2025,
                        '["Synthetic author"]',
                        (
                            None
                            if i % 3 == 0
                            else "Graph neural algorithms improve retrieval performance across structured document networks."
                        ),
                        "Synthetic topic",
                        "https://example.org/" + str(i),
                    ),
                )

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_frozen_window_drives_browse_and_adoption_after_year_correction(self):
        with connect(self.path) as db:
            db.execute("UPDATE papers SET year=2024 WHERE paper_id IN ('p000','p001')")
        job = self.ready(year_from=2024, year_to=2025)
        self.publish(job)
        with connect(self.path) as db:
            db.execute("UPDATE papers SET year=2025 WHERE paper_id='p000'")
        filters = dict(year_from=2024, year_to=2024)
        page = self.service("members", job["series_id"], job["id"], 0)
        self.assertEqual(page["total"], 15)
        with connect(self.path) as db:
            service = TopicService(db, self.user)
            page = service.members(
                job["series_id"], job["id"], 0, filters={**filters, "q": "systems 0"}
            )
            self.assertEqual(
                [(r["paper_id"], r["year"], r["analysis_year"]) for r in page["items"]],
                [("p000", 2025, 2024)],
            )
        payload = dict(
            series_id=job["series_id"],
            release=job["id"],
            topic_no=0,
            new_collection={"name": "窗口验收"},
            **filters,
        )
        with self.assertRaisesRegex(ValueError, "时间范围"):
            self.service(
                "adopt",
                {**payload, "paper_ids": ["p002"], "request_token": self.token()},
                user=self.user,
            )
        result = self.service(
            "adopt", {**payload, "request_token": self.token()}, user=self.user
        )
        self.assertEqual(result["added"], 2)
        with connect(self.path) as db:
            self.assertEqual(
                [
                    r[0]
                    for r in db.execute(
                        "SELECT paper_id FROM collection_items WHERE collection_id=? ORDER BY paper_id",
                        (result["collection"]["id"],),
                    )
                ],
                ["p000", "p001"],
            )

    def token(self):
        self.serial += 1
        return "topic-request-" + str(self.serial)

    def service(self, method, *args, user=None):
        with connect(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            return getattr(TopicService(db, user or self.admin), method)(*args)

    def generate(self, **extra):
        params = dict(
            name="合成主题验收",
            k=2,
            year_from=2025,
            year_to=2025,
            request_token=self.token(),
        )
        params.update(extra)
        return self.service("create", params)

    def detail(self, j):
        return self.service("detail", j)

    def test_fixed_classification_uses_taxonomy_count(self):
        with patch("papertrail.topic_service.classifier_runtime") as ready:
            created = self.generate(algorithm=CLASSIFICATION_ALGORITHM, k="auto")
        ready.assert_called_once()
        params = self.detail(created["id"])["job"]["params"]
        self.assertEqual(params["k"], 11)
        self.assertEqual(params["algorithm"], CLASSIFICATION_ALGORITHM)
        self.assertNotIn("k_selection_method", params)

    def fake_runner(self, job):
        result = self.root / "fake-results" / job["id"] / str(job["attempt"])
        result.mkdir(parents=True, exist_ok=True)
        with connect(self.path) as db:
            ids = [
                r[0]
                for r in db.execute(
                    "SELECT paper_id FROM analysis_inputs WHERE job_id=? ORDER BY paper_id",
                    (job["id"],),
                )
            ]
        mid = len(ids) // 2
        parts = [ids[:mid], ids[mid:]]
        report = dict(
            algorithm=ALGORITHM,
            input_sha=job["input_sha"],
            input_count=len(ids),
            usable_count=len(ids),
            skipped_count=0,
            silhouette=0.6,
            topics=[
                dict(
                    topic_no=n,
                    label="synthetic " + str(n),
                    keywords=["graph", "retrieval"],
                    member_count=len(members),
                    representatives=members[:5],
                )
                for n, members in enumerate(parts)
            ],
        )
        (result / "result.json").write_text(json.dumps(report))
        with (result / "members.jsonl").open("w") as f:
            for n, members in enumerate(parts):
                for pos, pid in enumerate(members):
                    f.write(
                        json.dumps(
                            dict(
                                paper_id=pid, topic_no=n, distance=0.1, position=pos + 1
                            )
                        )
                        + "\n"
                    )
        return result

    def ready(self, **extra):
        created = self.generate(**extra)
        worker = TopicWorker(self.path, runner=self.fake_runner)
        self.assertTrue(worker.step())
        self.assertTrue(worker.step())
        self.assertEqual(self.detail(created["id"])["job"]["state"], "ready")
        return created

    def publish(self, job, **extra):
        d = self.detail(job["id"])
        return self.service(
            "publish",
            dict(
                id=job["id"],
                expected_revision=d["series"]["revision"],
                request_token=self.token(),
                **extra,
            ),
        )

    def test_admin_only_and_creation_replay_bounds(self):
        data = dict(name="test", k=2, request_token=self.token())
        first = self.service("create", data)
        self.assertEqual(self.service("create", data), first)
        with self.assertRaises(auth.AccessError):
            self.service("settings", user=self.user)
        with self.assertRaises(auth.AccessError):
            self.service("create", data, user=self.user)
        with self.assertRaisesRegex(ValueError, "已有分析任务"):
            self.generate(series_id=first["series_id"])
        for change in (
            {"year_from": 2026, "year_to": 2025},
            {"sample_size": 500},
            {"k": 31},
        ):
            with self.assertRaises(ValueError):
                self.generate(**change)
        self.assertEqual(self.service("settings")["default_year"], 2025)

    def test_automatic_group_count_and_legacy_defaults(self):
        implicit = self.service("parameters", {})
        automatic = self.service("parameters", {"k": "auto"})
        manual = self.service("parameters", {"k": 12})
        self.assertEqual((implicit["k"], automatic["k"], manual["k"]), (6, "auto", 12))
        job = self.generate(k="auto")
        params = self.detail(job["id"])["job"]["params"]
        self.assertEqual(params["k"], "auto")
        self.assertEqual(params["k_selection_method"], "sample-cosine-silhouette-v2")

    def test_automatic_selection_report_must_match_the_sample_scores(self):
        from papertrail.topic_quality import validate_selection
        from papertrail.topic_selection import (
            SELECTION_METHOD, LEGACY_SELECTION_METHOD, selection_sample_size,
        )

        for count, expected in ((300, 300), (15000, 1200), (604046, 6041), (900000, 8000)):
            self.assertEqual(selection_sample_size(count, SELECTION_METHOD), expected)
        self.assertEqual(selection_sample_size(604046, LEGACY_SELECTION_METHOD), 1200)

        selection = dict(
            method=SELECTION_METHOD,
            sample_size=30,
            candidates=[
                dict(k=2, silhouette=0.2),
                dict(k=3, silhouette=0.405),
                dict(k=4, silhouette=0.41),
            ],
            selected_k=3,
        )
        report = dict(usable_count=30, k_requested=3, k_selection=selection)
        self.assertEqual(validate_selection(report, "auto", SELECTION_METHOD), 3)
        with self.assertRaisesRegex(ValueError, "候选得分不符"):
            validate_selection({**report, "k_requested": 4}, "auto", SELECTION_METHOD)
        with self.assertRaisesRegex(ValueError, "样本或候选得分无效"):
            validate_selection({**report, "usable_count": 40}, "auto", SELECTION_METHOD)
        with self.assertRaisesRegex(ValueError, "依据缺失"):
            validate_selection({}, "auto")

    def test_freeze_uses_effective_text_and_does_not_rewrite_source(self):
        with connect(self.path) as db:
            db.execute(
                "UPDATE papers SET abstract=? WHERE paper_id='p001'",
                ("Authors. Proceedings of Example Conference. 2025.",),
            )
        job = self.generate()
        worker = TopicWorker(self.path, runner=self.fake_runner)
        worker.step()
        d = self.detail(job["id"])
        self.assertEqual(d["job"]["manifest"]["selected_count"], 30)
        self.assertEqual(d["job"]["manifest"]["usable_abstracts"], 19)
        with connect(self.path) as db:
            self.assertIn(
                "Proceedings",
                db.execute(
                    "SELECT abstract FROM papers WHERE paper_id='p001'"
                ).fetchone()[0],
            )
            db.execute(
                "UPDATE papers SET title='Later corrected title' WHERE paper_id='p001'"
            )
        worker.step()
        self.assertEqual(
            self.detail(job["id"])["job"]["input_sha"], d["job"]["input_sha"]
        )
        self.assertEqual(self.detail(job["id"])["job"]["attempt"], 1)

    def test_unpublished_hidden_publish_names_replay_and_withdraw(self):
        job = self.ready()
        self.assertEqual(self.service("catalog", user=self.user)["items"], [])
        with self.assertRaises(auth.AccessError):
            self.service("members", job["series_id"], job["id"], 0, user=self.user)
        data = dict(
            id=job["id"],
            expected_revision=0,
            request_token=self.token(),
            labels={"0": "图检索", "1": "网络表示"},
        )
        result = self.service("publish", data)
        self.assertEqual(self.service("publish", data), result)
        catalog = self.service("catalog", user=self.user)
        self.assertEqual(len(catalog["items"]), 1)
        self.assertEqual(catalog["items"][0]["topics"][0]["label"], "图检索")
        self.assertTrue(catalog["items"][0]["topics"][0]["representative_papers"])
        with self.assertRaises(CollectionConflict):
            self.service("publish", {**data, "request_token": self.token()})
        self.publish(job, action="withdraw")
        with self.assertRaises(auth.AccessError):
            self.service("members", job["series_id"], job["id"], 0, user=self.user)

    def test_legacy_outside_scope_label_has_current_public_name(self):
        from papertrail.topic_classification import CLASS_LABELS

        self.assertEqual(CLASS_LABELS[-1], "99 其他学科")
        job = self.ready()
        legacy = "99 超出本轮范围"
        with connect(self.path) as db:
            db.execute(
                "UPDATE analysis_topics SET label=? WHERE job_id=? AND topic_no=0",
                (legacy, job["id"]),
            )
        self.assertEqual(self.detail(job["id"])["topics"][0]["label"], CLASS_LABELS[-1])
        self.publish(job)
        released = self.service("catalog", user=self.user)["items"][0]
        self.assertEqual(released["topics"][0]["label"], CLASS_LABELS[-1])
        page = self.service("members", job["series_id"], job["id"], 0, user=self.user)
        self.assertEqual(page["topic"]["label"], CLASS_LABELS[-1])
        with connect(self.path) as db:
            archived = db.execute(
                "SELECT label FROM analysis_topics WHERE job_id=? AND topic_no=0",
                (job["id"],),
            ).fetchone()
        self.assertEqual(archived["label"], legacy)

    def test_update_keeps_old_release_and_personal_members(self):
        first = self.ready()
        self.publish(first)
        adopted = self.service(
            "adopt",
            dict(
                series_id=first["series_id"],
                release=first["id"],
                topic_no=0,
                new_collection={"name": "我的课题"},
                request_token=self.token(),
            ),
            user=self.user,
        )
        second = self.ready(series_id=first["series_id"])
        self.assertEqual(self.service("catalog")["items"][0]["job"]["id"], first["id"])
        self.publish(second)
        self.assertEqual(self.service("catalog")["items"][0]["job"]["id"], second["id"])
        old = self.service(
            "members", first["series_id"], first["id"], 0, user=self.user
        )
        self.assertEqual(old["total"], 15)
        with connect(self.path) as db:
            self.assertEqual(
                CollectionService(db, self.user).owned(adopted["collection"]["id"])[
                    "paper_count"
                ],
                15,
            )

    def test_adopt_atomic_dedup_owner_and_branch_context(self):
        job = self.ready()
        self.publish(job)
        data = dict(
            series_id=job["series_id"],
            release=job["id"],
            topic_no=0,
            new_collection={"name": "新集合"},
            request_token=self.token(),
        )
        result = self.service("adopt", data, user=self.user)
        self.assertEqual(self.service("adopt", data, user=self.user), result)
        c = result["collection"]
        self.assertEqual(c["paper_count"], 15)
        with connect(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            c = CollectionService(db, self.user).change_entry(
                dict(
                    collection_id=c["id"],
                    paper_id="p000",
                    reason="不可覆盖",
                    expected_revision=c["revision"],
                )
            )["collection"]
        again = dict(
            series_id=job["series_id"],
            release=job["id"],
            topic_no=0,
            collection_id=c["id"],
            expected_revision=c["revision"],
            expected_branch_id=c["active_branch_id"],
            expected_branch_generation=c["branch_generation"],
            request_token=self.token(),
        )
        self.assertEqual(self.service("adopt", again, user=self.user)["added"], 0)
        with self.assertRaises(auth.AccessError):
            self.service("adopt", again, user=self.other)
        with self.assertRaises(CollectionConflict):
            self.service(
                "adopt",
                {
                    **again,
                    "expected_branch_generation": 999,
                    "request_token": self.token(),
                },
                user=self.user,
            )
        with connect(self.path) as db:
            self.assertEqual(
                db.execute(
                    "SELECT reason FROM collection_entry_settings WHERE collection_id=? AND paper_id='p000'",
                    (c["id"],),
                ).fetchone()[0],
                "不可覆盖",
            )
        with self.assertRaises(ValueError):
            self.service(
                "adopt",
                {**data, "paper_ids": ["not-member"], "request_token": self.token()},
                user=self.user,
            )
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM collections").fetchone()[0], 1
            )

    def test_cancel_retry_and_failed_partial_result_not_visible(self):
        job = self.generate()
        self.service(
            "control", dict(id=job["id"], action="cancel", request_token=self.token())
        )
        self.assertFalse(TopicWorker(self.path).step())
        self.service(
            "control", dict(id=job["id"], action="retry", request_token=self.token())
        )

        def bad(row):
            result = self.fake_runner(row)
            (result / "members.jsonl").write_text(
                (result / "members.jsonl").read_text().splitlines()[0] + "\n"
            )
            return result

        worker = TopicWorker(self.path, runner=bad)
        worker.step()
        worker.step()
        self.assertEqual(self.detail(job["id"])["job"]["state"], "failed")
        with connect(self.path) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM analysis_topics").fetchone()[0], 0
            )
        self.assertEqual(self.service("catalog")["items"], [])
        self.service(
            "control", dict(id=job["id"], action="retry", request_token=self.token())
        )
        TopicWorker(self.path, runner=self.fake_runner).step()
        self.assertEqual(self.detail(job["id"])["job"]["state"], "ready")

    def test_public_recycle_invalidates_release_and_recovery_does_not_republish(self):
        job = self.ready()
        self.publish(job)
        with connect(self.path) as db:
            db.execute("INSERT INTO lifecycle_targets VALUES('delete-test','p000')")
            data_retention.delete_metadata(db, "delete-test", dict(scope="papers"))
            self.assertEqual(
                db.execute("SELECT state FROM analysis_jobs").fetchone()[0],
                "invalidated",
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM analysis_publications").fetchone()[0],
                0,
            )
            self.assertEqual(TopicService(db, self.user).catalog()["items"], [])

    def test_metadata_delete_all_has_no_fk_cycle_and_retains_accounts(self):
        job = self.ready()
        self.publish(job)
        with connect(self.path) as db:
            data_retention.delete_metadata(db, "all-test", dict(scope="all"))
            self.assertEqual(
                db.execute("SELECT count(*) FROM analysis_jobs").fetchone()[0], 0
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM analysis_inputs").fetchone()[0], 0
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM accounts").fetchone()[0], 3
            )

    def test_http_admin_public_and_adopt_permissions(self):
        from http.server import ThreadingHTTPServer
        from urllib.request import Request, urlopen
        from urllib.error import HTTPError
        from papertrail.server import make_handler

        job = self.ready()
        self.publish(job)
        _, admin_token = auth.login(self.path, "admin039", "sample-password-039")
        _, user_token = auth.login(self.path, "user039", "sample-password-039")
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.path))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def get(path, token=None, data=None):
            with urlopen(
                Request(
                    "http://127.0.0.1:" + str(server.server_port) + path,
                    data=None if data is None else json.dumps(data).encode(),
                    headers={
                        "Content-Type": "application/json",
                        **({"Cookie": "papertrail_session=" + token} if token else {}),
                    },
                )
            ) as response:
                return json.load(response)

        try:
            self.assertEqual(len(get("/api/system-collections")["items"]), 1)
            with self.assertRaises(HTTPError) as e:
                get("/api/admin/topics/history", user_token)
            self.assertEqual(e.exception.code, 403)
            e.exception.close()
            self.assertEqual(get("/api/admin/topics/history", admin_token)["total"], 1)
            payload = dict(
                series_id=job["series_id"],
                release=job["id"],
                topic_no=0,
                new_collection={"name": "HTTP集合"},
                request_token=self.token(),
            )
            self.assertEqual(
                get("/api/system-collections/adopt", user_token, payload)["added"], 15
            )
            with self.assertRaises(HTTPError) as e:
                get("/api/system-collections/adopt", data=payload)
            self.assertEqual(e.exception.code, 401)
            e.exception.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_low_separation_requires_explanation_and_names_remain_atomic(self):
        job = self.ready()
        with connect(self.path) as db:
            report = json.loads(
                db.execute(
                    "SELECT report FROM analysis_jobs WHERE id=?", (job["id"],)
                ).fetchone()[0]
            )
            report["silhouette"] = 0.006
            db.execute(
                "UPDATE analysis_jobs SET report=? WHERE id=?",
                (json.dumps(report), job["id"]),
            )
        data = dict(
            id=job["id"],
            expected_revision=0,
            labels={"0": "已核对图研究", "1": "已核对网络研究"},
            request_token=self.token(),
        )
        with self.assertRaisesRegex(ValueError, "人工核对说明"):
            self.service("publish", data)
        self.assertEqual(self.detail(job["id"])["topics"][0]["label"], "synthetic 0")
        data["review_note"] = (
            "已抽查每组代表论文，只作为候选方向展示，不代表真实热点排名。"
        )
        data["request_token"] = self.token()
        self.service("publish", data)
        published = self.service("catalog")["items"][0]["job"]
        self.assertTrue(published["quality"]["requires_review"])
        self.assertEqual(published["report"]["review_note"], data["review_note"])

    def test_restore_partial_data_does_not_republish_invalidated_analysis(self):
        import sqlite3

        job = self.ready()
        self.publish(job)
        backup = self.root / "backup.db"
        with sqlite3.connect(self.path) as source, sqlite3.connect(backup) as target:
            source.backup(target)
        with connect(self.path) as db:
            db.execute("INSERT INTO lifecycle_targets VALUES('restore-test','p000')")
            selected = data_retention.delete_metadata(
                db, "restore-test", dict(scope="papers")
            )
        with connect(self.path) as db:
            data_retention.restore_metadata(
                db,
                "restore-test",
                dict(scope="papers", cleared_tables=selected),
                backup,
            )
            self.assertIsNotNone(
                db.execute("SELECT 1 FROM papers WHERE paper_id='p000'").fetchone()
            )
            self.assertEqual(
                db.execute("SELECT state FROM analysis_jobs").fetchone()[0],
                "invalidated",
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM analysis_publications").fetchone()[0],
                0,
            )
            self.assertEqual(TopicService(db, self.user).catalog()["items"], [])

    def test_corrupt_input_and_result_identity_are_rejected(self):
        from papertrail.topic_repository import TopicRepository
        from papertrail.topic_quality import validate_report

        job = self.generate()
        worker = TopicWorker(self.path, runner=self.fake_runner)
        worker.step()
        with connect(self.path) as db:
            row = TopicRepository(db).job(job["id"])
        folder = worker.ensure_input(row)
        file = folder / "input/records.jsonl"
        file.write_text(file.read_text() + "\n")
        with self.assertRaisesRegex(ValueError, "校验失败"):
            worker.ensure_input(row)
        manifest = json.loads(row["manifest"])
        params = json.loads(row["params"])
        with self.assertRaisesRegex(ValueError, "不一致"):
            validate_report(
                {"algorithm": ALGORITHM, "input_sha": "other"},
                manifest,
                params,
                row["input_sha"],
            )

    def test_model_child_cancellation_reaps_process_group(self):
        import subprocess, sys
        from papertrail.topic_worker import TopicInterrupted
        from papertrail.topic_repository import TopicRepository

        job = self.generate()
        worker = TopicWorker(self.path)
        worker.step()
        with connect(self.path) as db:
            db.execute(
                "UPDATE analysis_jobs SET state='processing',attempt=1 WHERE id=?",
                (job["id"],),
            )
            row = TopicRepository(db).job(job["id"])
        original = subprocess.Popen
        children = []

        def start(_command, **options):
            child = original(
                [sys.executable, "-c", "import time; time.sleep(30)"], **options
            )
            children.append(child)
            return child

        try:
            with (
                patch("papertrail.ingest.pilot.ensure_hdfs"),
                patch("papertrail.topic_worker.storage.run_hdfs"),
                patch.object(worker, "upload_input"),
                patch.object(worker, "available", side_effect=[True, False]),
                patch("papertrail.topic_worker.subprocess.Popen", side_effect=start),
            ):
                with self.assertRaises(TopicInterrupted):
                    worker.run_process(row)
            self.assertTrue(children)
            self.assertIsNotNone(children[0].poll())
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                    child.wait()

    def test_normal_background_dispatch_reaches_ready_and_overview_counts_it(self):
        """常规服务调度器接通分析，概览分开统计数据更新与待发布分析。"""
        from papertrail.admin_tasks import UpdateWorker
        from papertrail.admin_service import configuration

        created = self.generate()
        worker = UpdateWorker(self.path)
        worker.topics.runner = self.fake_runner
        try:
            worker.tick()
            worker.tick()
            self.assertEqual(self.detail(created["id"])["job"]["state"], "ready")
            with connect(self.path) as db:
                summary = configuration(db, self.admin, expanded=False)
                self.assertEqual(summary["topic_tasks"]["ready"], 1)
                self.assertEqual(summary["active_tasks"]["total"], 0)
            self.publish(created)
            self.assertTrue(self.detail(created["id"])["job"]["current_publication"])
            self.publish(created, action="withdraw")
            self.assertFalse(self.detail(created["id"])["job"]["current_publication"])
        finally:
            worker.stop_event.set()
            worker.enrichment.executor.shutdown(wait=True, cancel_futures=True)
