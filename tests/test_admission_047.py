"""图中申请收录闭环：权限、共享任务、冻结元数据、标准身份合入和回收边界。"""

import json, unittest, time
from urllib.parse import urlsplit, parse_qs
import test_citation_tasks_043 as fixture
from papertrail.store import connect
from papertrail import auth
from papertrail.admission_service import AdmissionService
from papertrail.admission_worker import AdmissionWorker
from papertrail.admission_store import view
from papertrail.source_budget import DeferredRequest

OA = fixture.OA


class FullClient:
    def __init__(self):
        self.work = fixture.work(2, "Earlier Graph Models", 2022, [1])
        self.calls = []
        self.error = None

    def get(self, url):
        self.calls.append(url)
        if self.error:
            error = self.error
            self.error = None
            raise error
        return {"results": [self.work], "meta": {"count": 1}}


def fixture_publish(database, job, check):
    """仅队列测试注入；生产没有这个快捷发布路径。"""
    from papertrail.adapters.openalex import normalize
    from papertrail.paper_repository import merge_source
    from datetime import datetime, timezone

    check()
    work = json.loads(job["work_json"])["results"][0]
    record = normalize(
        work, "fixture-admission-" + job["id"], datetime.now(timezone.utc).isoformat()
    )
    with connect(database) as db:
        db.execute("BEGIN IMMEDIATE")
        result = merge_source(db, record)
    return {
        "papers": 1,
        "added": int(result["added"]),
        "updated": int(not result["added"]),
    }


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.case = fixture.CitationTaskTests()
        self.case.setUp()
        self.path = self.case.path
        self.user = self.case.user
        self.client = FullClient()
        self.actors = []
        with connect(self.path) as db:
            self.admin = auth.create_account(
                db, "librarian", "fixture-admin-password", "admin"
            )
            db.execute(
                "INSERT INTO bibliographic_records(source_id,title,year,authors,doi,resolution_status,observed_at) VALUES(?,?,2022,'[]',?,'resolved','fixture')",
                (OA + "2", self.client.work["title"], "10.1234/2"),
            )
            db.execute(
                "INSERT INTO paper_references VALUES(?,?,NULL,'fixture')",
                ("a", OA + "2"),
            )

        def client(actor):
            self.actors.append(actor)
            return self.client

        self.worker = AdmissionWorker(
            self.path, client_factory=client, publisher=fixture_publish
        )

    def tearDown(self):
        self.case.tearDown()

    def create(self, user=None, key=OA + "2", note="希望收录作为相关文献"):
        with connect(self.path) as db:
            return AdmissionService(db, user or self.user).create(
                {"source_id": key, "note": note}
            )

    def control(self, id, action="approve", user=None, reason="已核对来源身份与题名"):
        with connect(self.path) as db:
            return AdmissionService(db, user or self.admin).control(
                {"id": id, "action": action, "reason": reason}
            )

    def detail(self, id, user=None):
        with connect(self.path) as db:
            return AdmissionService(db, user or self.user).detail(id)["request"]

    def finish(self, id):
        for _ in range(6):
            result = self.detail(id)
            if result["state"] in ("complete", "failed", "missing", "needs_review"):
                return result
            self.worker.step()
        self.fail("收录任务未收敛")

    def test_pending_does_not_fetch_user_cannot_approve(self):
        req = self.create()["request"]
        self.assertFalse(self.worker.step())
        self.assertEqual(len(self.client.calls), 0)
        with self.assertRaises(auth.AccessError):
            self.control(req["id"], user=self.user)
        with self.assertRaises(auth.AccessError):
            self.detail(req["id"], self.case.other)

    def test_shared_application_and_private_notes(self):
        first = self.create(note="只属于用户一的说明")
        other = self.create(user=self.case.other, note="用户二说明")
        self.assertEqual(first["request"]["id"], other["request"]["id"])
        self.assertTrue(other["reused"])
        self.assertNotIn(
            "只属于用户一", json.dumps(other["request"], ensure_ascii=False)
        )
        self.assertEqual(
            len(self.detail(first["request"]["id"], self.admin)["applicants"]), 2
        )

    def test_approve_ingest_graph_and_existing_identity(self):
        req = self.create()["request"]
        self.control(req["id"])
        self.control(req["id"])
        done = self.finish(req["id"])
        self.assertEqual(done["state"], "complete")
        self.assertEqual(self.actors, [self.admin["id"]])
        self.assertEqual(len(self.client.calls), 1)
        graph = self.case.graph(paper_id="a")
        self.assertTrue(any(n["paper_id"] == done["paper_id"] for n in graph["nodes"]))
        self.assertTrue(self.create()["existing"])
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM papers").fetchone()[0], 3)
            self.assertEqual(
                db.execute("SELECT count(*) FROM admission_reviews").fetchone()[0], 1
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM collection_items").fetchone()[0], 2
            )

    def test_reject_then_reapply_keeps_history(self):
        first = self.create()["request"]
        self.control(first["id"], "reject", reason="暂不属于当前选题范围")
        second = self.create()["request"]
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(self.detail(first["id"])["history"][0]["action"], "reject")

    def test_pause_processing_and_resume_reuses_frozen_work(self):
        req = self.create()["request"]
        self.control(req["id"])
        self.worker.step()
        self.control(req["id"], "pause")
        self.assertFalse(self.worker.step())
        self.control(req["id"], "retry")
        self.assertEqual(self.finish(req["id"])["state"], "complete")
        self.assertEqual(len(self.client.calls), 1)

    def test_quota_recovers_and_uses_approving_admin(self):
        req = self.create()["request"]
        self.control(req["id"])
        self.client.error = DeferredRequest(
            "额度等待", time.time() + 3600, "waiting_quota"
        )
        self.worker.step()
        self.assertEqual(self.detail(req["id"])["state"], "waiting_quota")
        self.control(req["id"], "retry")
        self.assertEqual(self.finish(req["id"])["state"], "complete")

    def test_source_identity_conflict_is_not_published(self):
        req = self.create()["request"]
        self.control(req["id"])
        self.client.work = {**self.client.work, "id": OA + "999"}
        self.assertEqual(self.finish(req["id"])["state"], "needs_review")
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM papers").fetchone()[0], 2)

    def test_invalid_input_and_reason(self):
        with self.assertRaises(ValueError):
            self.create(key="https://untrusted.example/paper")
        req = self.create()["request"]
        with self.assertRaises(ValueError):
            self.control(req["id"], reason="好")

    def test_partial_recycle_preserves_audit_without_broken_foreign_keys(self):
        from papertrail.data_retention import delete_metadata

        req = self.create()["request"]
        self.control(req["id"])
        done = self.finish(req["id"])
        with connect(self.path) as db:
            db.execute(
                "INSERT INTO lifecycle_targets VALUES('fixture-delete',?)",
                (done["paper_id"],),
            )
            delete_metadata(db, "fixture-delete", {"scope": "papers"})
        after = self.detail(req["id"])
        self.assertIsNone(after["paper_id"])
        self.assertEqual(after["state"], "cancelled")
        self.assertEqual(len(after["history"]), 1)

    def test_publish_failure_can_retry_without_refetch(self):
        req = self.create()["request"]
        self.control(req["id"])
        self.worker.step()
        real = self.worker.publisher
        self.worker.publisher = lambda *a: (_ for _ in ()).throw(
            RuntimeError("fixture")
        )
        self.worker.step()
        self.assertEqual(self.detail(req["id"])["state"], "failed")
        self.worker.publisher = real
        self.control(req["id"], "retry")
        self.assertEqual(self.finish(req["id"])["state"], "complete")
        self.assertEqual(len(self.client.calls), 1)

    def test_http_permissions_and_completed_graph_promotion(self):
        import threading
        from http.server import ThreadingHTTPServer
        from urllib.request import Request, urlopen
        from urllib.error import HTTPError
        from papertrail.server import make_handler

        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.path))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        root = "http://127.0.0.1:" + str(server.server_port)
        user = auth.login(self.path, "reader", "sample-password-043")[1]
        admin = auth.login(self.path, "librarian", "fixture-admin-password")[1]
        other = auth.login(self.path, "other", "sample-password-043")[1]

        def call(path, data=None, token=user):
            headers = {
                "Content-Type": "application/json",
                **({"Cookie": "papertrail_session=" + token} if token else {}),
            }
            with urlopen(
                Request(
                    root + path,
                    data=json.dumps(data).encode() if data is not None else None,
                    headers=headers,
                )
            ) as response:
                return json.load(response)

        try:
            with self.assertRaises(HTTPError) as failure:
                call("/api/admission-requests", {"source_id": OA + "2"}, None)
            self.assertEqual(failure.exception.code, 401)
            job = call(
                "/api/admission-requests", {"source_id": OA + "2", "note": "HTTP申请"}
            )["request"]
            with self.assertRaises(HTTPError) as failure:
                call(
                    "/api/admission-control",
                    {
                        "id": job["id"],
                        "action": "approve",
                        "reason": "伪造管理员",
                        "role": "admin",
                    },
                )
            self.assertEqual(failure.exception.code, 403)
            with self.assertRaises(HTTPError):
                call("/api/admission-request?id=" + job["id"], token=other)
            call(
                "/api/admission-control",
                {"id": job["id"], "action": "approve", "reason": "管理员核对通过"},
                admin,
            )
            done = self.finish(job["id"])
            self.assertEqual(done["state"], "complete")
            details = call("/api/admission-request?id=" + job["id"])
            self.assertEqual(details["request"]["paper_id"], done["paper_id"])
            self.assertNotIn("work_json", json.dumps(details))
            self.assertEqual(len(call("/api/admission-requests")["items"]), 1)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)

    def test_cancel_allows_new_request_and_keeps_audit(self):
        req = self.create()["request"]
        self.control(req["id"])
        self.control(req["id"], "cancel")
        self.assertEqual(self.detail(req["id"])["state"], "cancelled")
        self.assertNotEqual(self.create()["request"]["id"], req["id"])
