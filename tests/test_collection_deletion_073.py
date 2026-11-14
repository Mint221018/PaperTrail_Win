"""Verify deletion removes an entire private collection through the HTTP API."""
import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import test_collection_branches_037 as fixtures
from papertrail import auth
from papertrail.citation_tasks import CitationTaskService
from papertrail.server import make_handler
from papertrail.store import connect


class CollectionDeletionTests(unittest.TestCase):
    setUp = fixtures.BranchTests.setUp
    tearDown = fixtures.BranchTests.tearDown
    run_service = fixtures.BranchTests.run_service
    setup_collection = fixtures.BranchTests.setup_collection
    current = fixtures.BranchTests.current
    token = fixtures.BranchTests.token
    payload = fixtures.BranchTests.payload
    add = fixtures.BranchTests.add
    save = fixtures.BranchTests.save
    note = fixtures.BranchTests.note
    create_branch = fixtures.BranchTests.create_branch
    switch = fixtures.BranchTests.switch

    def test_delete_confirm_retry_and_shared_papers(self):
        self.setup_collection()
        self.create_branch()
        self.note("p0", "临时分支备注")
        self.save()
        self.switch(self.main)
        other = self.run_service("c", "create", dict(name="另一个论文集"), user=self.b)
        self.run_service("c", "add", dict(collection_id=other["id"], paper_id="p0"), user=self.b)
        _, owner = auth.login(self.path, "alice", "sample-password-034")
        _, stranger = auth.login(self.path, "bob", "sample-password-034")
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.path))
        with connect(self.path) as db:
            job = CitationTaskService(db, self.a).create({"collection_id": self.cid})["job"]["id"]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def request(path, token=owner, body=None):
            headers = {"Content-Type": "application/json"}
            if token:
                headers["Cookie"] = f"papertrail_session={token}"
            with urlopen(Request(f"http://127.0.0.1:{server.server_port}{path}",
                                 headers=headers, data=json.dumps(body).encode() if body is not None else None)) as response:
                return json.load(response)

        def rejects(status, path, token=owner, body=None):
            with self.assertRaises(HTTPError) as error:
                request(path, token, body)
            self.assertEqual(error.exception.code, status)
            error.exception.close()

        try:
            preview_path = f"/api/collections/delete-preview?id={self.cid}"
            delete_path = "/api/collections/delete"
            rejects(401, preview_path, None)
            rejects(404, preview_path, stranger)
            preview = request(preview_path)
            self.assertEqual((preview["paper_count"], preview["branch_count"], preview["history_count"]), (2, 2, 2))
            body = dict(collection_id=self.cid, preview_token=preview["preview_token"])
            rejects(404, delete_path, stranger, body)
            self.note("p0", "预览后修改")
            rejects(409, delete_path, owner, body)
            body["preview_token"] = request(preview_path)["preview_token"]
            self.assertEqual(request(delete_path, body=body), request(delete_path, body=body))
            rejects(404, preview_path)
            self.assertEqual(request("/api/collections")["items"], [])
            self.assertEqual(request("/api/collections", stranger)["items"][0]["paper_count"], 1)
            with connect(self.path) as db:
                for table in ("collection_commits", "collection_commit_links", "collection_branch_items",
                              "collection_snapshot_items", "collection_entry_settings"):
                    self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT count(*) FROM papers").fetchone()[0], 120)
                self.assertEqual(db.execute("SELECT count(*) FROM paper_version_files").fetchone()[0], 2)
                self.assertEqual(db.execute(
                    "SELECT collection_id,state FROM citation_jobs WHERE id=?", (job,)
                ).fetchone()[:], (None, "queued"))
                self.assertEqual(db.execute(
                    "SELECT count(*) FROM citation_roots WHERE job_id=?", (job,)
                ).fetchone()[0], 2)
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
