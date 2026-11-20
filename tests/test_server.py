"""通过真实HTTP请求核对论文集外键、检索参数和持久化行为。"""
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from papertrail.server import make_handler
from papertrail.store import connect


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.path = str(Path(self.temporary.name) / "test.db")
        with connect(self.path) as database:
            database.execute("INSERT INTO papers VALUES(?,?,?,?,?,?,?,?,?,?)",
                ("p1", "100% Learning", 2024, "2024-01-01", None, '["Author"]',
                 "Test venue", "Example abstract", "AI", "https://openalex.org/W1"))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.path,enforce_auth=False))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = "http://127.0.0.1:" + str(self.server.server_port)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temporary.cleanup()

    def request(self, route, data=None, origin=None):
        headers = {"Content-Type": "application/json"}
        if origin: headers["Origin"] = origin
        request = Request(self.url + route, data=json.dumps(data).encode() if data is not None else None, headers=headers)
        with urlopen(request) as response:
            return json.load(response)

    def test_prototype_assets_use_correct_mime_and_no_directory_access(self):
        with urlopen(self.url + "/") as response:
            self.assertIn(b'/static/app.js', response.read())
        with urlopen(self.url + "/static/prototype-model.js") as response:
            self.assertIn("javascript", response.headers["Content-Type"])
        with urlopen(self.url + "/static/bibliography-export.js") as response:
            self.assertIn("javascript", response.headers["Content-Type"])
            self.assertIn(b'buildBibliography', response.read())
        with urlopen(self.url + "/static/search-presentation.js") as response:
            self.assertIn("javascript", response.headers["Content-Type"])
        with urlopen(self.url + "/legacy") as response:
            self.assertIn("text/html", response.headers["Content-Type"])
        with self.assertRaises(HTTPError) as error:
            urlopen(self.url + "/static/../store.py")
        self.assertEqual(error.exception.code, 404)

    def test_paper_classification_uses_stored_text_and_handles_missing_inputs(self):
        from unittest.mock import patch

        from papertrail.paper_classifier import ClassifierUnavailable, PaperClassifier

        result = {"code": "01", "label": "通用机器学习", "model_version": "scibert-096"}
        with patch.object(PaperClassifier, "predict", return_value=result) as predict:
            self.assertEqual(self.request("/api/paper-classification?id=p1"), result)
            predict.assert_called_once_with("100% Learning", "Example abstract")
            with self.assertRaises(HTTPError) as error:
                self.request("/api/paper-classification?id=missing")
            self.assertEqual(error.exception.code, 404)
            self.assertEqual(predict.call_count, 1)
        with patch.object(PaperClassifier, "predict", side_effect=ClassifierUnavailable("模型尚未配置")):
            with self.assertRaises(HTTPError) as error:
                self.request("/api/paper-classification?id=p1")
            self.assertEqual(error.exception.code, 503)
        with connect(self.path) as database:
            database.execute("UPDATE papers SET abstract='' WHERE paper_id=?", ("p1",))
        with self.assertRaises(HTTPError) as error:
            self.request("/api/paper-classification?id=p1")
        self.assertEqual(error.exception.code, 422)

    def test_search_is_parameterized_and_percent_is_literal(self):
        self.assertEqual(self.request("/api/papers?q=%25")["total"], 1)
        self.assertEqual(self.request("/api/papers?q=%27%20OR%201%3D1--")["total"], 0)
        with self.assertRaises(HTTPError) as error:
            self.request("/api/papers?year=wrong")
        self.assertEqual(error.exception.code, 400)

    def test_category_filters_pagination_and_unknown_labels(self):
        result = self.request("/api/papers?topic=AI&limit=10&offset=0")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["facets"][0]["label"], "AI")
        self.assertIsNone(result["items"][0]["signals"]["citation"]["count"])
        self.assertEqual(self.request("/api/papers?topic=missing")["total"], 0)
        for route in ("/api/papers?ccf=D", "/api/papers?offset=-1"):
            with self.assertRaises(HTTPError) as error:
                self.request(route)
            self.assertEqual(error.exception.code, 400)

    def test_collection_membership_is_idempotent_and_persists(self):
        collection = self.request("/api/collections", {"name": "机器学习"})
        data = {"collection_id": collection["id"], "paper_id": "p1"}
        self.request("/api/collection-items", data)
        self.request("/api/collection-items", data)
        result = self.request("/api/collection-items?id=" + str(collection["id"]))
        self.assertEqual([paper["paper_id"] for paper in result["items"]], ["p1"])
        with connect(self.path) as database:
            self.assertEqual(database.execute("SELECT count(*) FROM collection_items").fetchone()[0], 1)

    def test_unknown_paper_and_cross_origin_are_rejected(self):
        collection = self.request("/api/collections", {"name": "研究"})
        with self.assertRaises(HTTPError) as error:
            self.request("/api/collection-items", {"collection_id": collection["id"], "paper_id": "missing"})
        self.assertEqual(error.exception.code, 400)
        with self.assertRaises(HTTPError) as error:
            self.request("/api/collections", {"name": "bad"}, origin="https://example.org")
        self.assertEqual(error.exception.code, 403)
