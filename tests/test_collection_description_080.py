"""Personal collection descriptions use revision checks and reviewed AI drafts."""

import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import test_collections_034 as fixtures
from papertrail import auth, collection_repository
from papertrail.collection_history_service import CollectionHistoryService
from papertrail.collection_merge import three_way
from papertrail.collection_service import CollectionService
from papertrail.server import make_handler
from papertrail.store import connect


class DescriptionTests(unittest.TestCase):
    setUp = fixtures.CollectionTests.setUp
    tearDown = fixtures.CollectionTests.tearDown
    call = fixtures.CollectionTests.call
    create = fixtures.CollectionTests.create
    add = fixtures.CollectionTests.add

    def test_migration_history_and_restore(self):
        collection = self.create()
        with connect(self.path) as db:
            history = CollectionHistoryService(db, self.a)
            profile, items = history.capture(collection)
            del profile["description"]
            old = history.append(collection, profile, items, "旧历史")
            db.execute("ALTER TABLE collection_workspaces DROP COLUMN description")
        self.assertIsNone(collection_repository.migrate(self.path))
        with connect(self.path) as db:
            history = CollectionHistoryService(db, self.a)
            self.assertTrue(history.restore_preview(collection["id"], old["id"])["no_change"])
            current = CollectionService(db, self.a).edit(dict(
                collection_id=collection["id"], expected_revision=collection["revision"],
                name=collection["name"], question=collection["question"], scope=collection["scope"],
                description="手工简介",
            ))["collection"]
            changes = history.compare(collection["id"], old["id"])["profile_changes"]
            self.assertEqual(changes, [dict(field="description", label="论文集简介", before="", after="手工简介")])
            restored = history.restore(dict(
                collection_id=collection["id"], expected_revision=current["revision"],
                request_token="restore-080", message="恢复", commit_id=old["id"],
            ))
            self.assertEqual(restored["collection"]["description"], "")
            saved = history.snapshot(collection["id"], restored["preserved"]["id"])
            self.assertEqual(saved["collection"]["description"], "手工简介")

    def test_description_merges_against_legacy_snapshot(self):
        old = dict(name="旧名称", question="", scope="", origin="")
        current = dict(old, description="当前简介")
        source = dict(old, description="另一分支简介")
        merged = three_way(old, [], current, [], source, [])
        conflict = merged["conflicts"][0]
        self.assertEqual(conflict["field"], "description")
        result = three_way(old, [], current, [], source, [], {conflict["id"]: {"choice": "theirs"}})
        self.assertEqual(result["profile"]["description"], "另一分支简介")

    def test_http_ai_uses_only_public_fields_and_does_not_save(self):
        collection = self.create(description="已有本地简介")
        for i in range(18):
            collection = self.add(collection, f"p{i}")
        tokens = [auth.login(self.path, name, "sample-password-034")[1] for name in ("alice", "bob")]
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.path))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        payload = dict(collection_id=collection["id"], expected_revision=collection["revision"])

        def request(token, data=payload, route="/api/collection-description/generate"):
            headers = {"Content-Type": "application/json"}
            if token:
                headers["Cookie"] = "papertrail_session=" + token
            with urlopen(Request(base + route, json.dumps(data).encode(), headers), timeout=8) as response:
                return json.load(response)

        result = dict(finish_reason="stop", content=json.dumps({"description": "返回的草稿"}))
        try:
            with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "fixture-token-080"}), patch(
                "papertrail.collection_description.DeepSeekClient.complete", return_value=result
            ) as complete:
                for token, status in [(None, 401), (tokens[1], 404)]:
                    with self.assertRaises(HTTPError) as caught:
                        request(token)
                    self.assertEqual(caught.exception.code, status)
                complete.assert_not_called()
                generated = request(tokens[0])
                self.assertEqual(generated, dict(description="返回的草稿", sample_count=12, paper_count=18))
                material = json.loads(complete.call_args.args[2][1]["content"])
                self.assertEqual(set(material), {"paper_count", "papers"})
                self.assertTrue(all(set(paper) == {"title", "abstract"} for paper in material["papers"]))
                self.assertNotIn("已有本地简介", str(material))
                with connect(self.path) as db:
                    self.assertEqual(CollectionService(db, self.a).owned(collection["id"])["description"], "已有本地简介")
                saved = request(tokens[0], dict(payload, name=collection["name"], description="核对后保存"),
                                "/api/collection-workspace")
                self.assertEqual(saved["collection"]["description"], "核对后保存")
                with self.assertRaises(HTTPError) as caught:
                    request(tokens[0])
                self.assertEqual(caught.exception.code, 409)
                self.assertEqual(complete.call_count, 1)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
