"""验证本地PDF访问边界、浏览器范围请求，以及超出首屏的完整书目读取。"""
import hashlib
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from papertrail.server import make_handler
from papertrail.store import connect
from papertrail.ingest.bibliography import ensure_catalog, save_record
from papertrail.ingest.publication import publication_record, fetch_public_pdf, validate_public_url


class ReadingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        self.cache = root / "cache"
        self.cache.mkdir()
        self.database = root / "test.db"
        self.identity = "a" * 64
        self.body = b"%PDF-1.7\n" + b"registered paper content\n" * 10
        self.pdf = self.cache / "paper.pdf"
        self.pdf.write_bytes(self.body)
        with connect(self.database) as db:
            db.execute("INSERT INTO papers VALUES(?,?,?,?,?,?,?,?,?,?)", (self.identity, "Test title", 2024, None, None, '[]', None, "Abstract", "CS", "https://openalex.org/W1"))
            db.execute("CREATE TABLE paper_assets(paper_id TEXT PRIMARY KEY,status TEXT,pdf_path TEXT,sha256 TEXT,pdf_url TEXT,version TEXT,pages INTEGER,text_characters INTEGER,reason TEXT,observed_at TEXT)")
            db.execute("INSERT INTO paper_assets VALUES(?,?,?,?,?,?,?,?,?,?)", (self.identity,"complete",str(self.pdf),hashlib.sha256(self.body).hexdigest(),"https://arxiv.org/pdf/2401.12345","v1",1,100,None,"now"))
            db.execute("CREATE TABLE paper_references(source_paper_id TEXT,target_source_id TEXT,target_paper_id TEXT,observed_at TEXT)")
            ensure_catalog(db)
            for number in range(53):
                source = "https://openalex.org/W" + str(1000 + number)
                db.execute("INSERT INTO paper_references VALUES(?,?,NULL,'now')", (self.identity, source))
                if number < 52:
                    save_record(db, source, {"id":source,"title":"Readable title " + str(number),"publication_year":2023,
                        "authorships":[{"author":{"display_name":"Researcher"}}]}, "now")
        self.server = ThreadingHTTPServer(("127.0.0.1",0), make_handler(self.database, document_root=self.cache))
        self.worker = threading.Thread(target=self.server.serve_forever,daemon=True)
        self.worker.start()
        self.base = "http://127.0.0.1:" + str(self.server.server_port)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join()
        self.temporary.cleanup()

    def get(self, route):
        with urlopen(self.base + route) as response:
            return json.load(response)

    def test_pdf_opens_inline_and_browser_range_is_correct(self):
        route = self.base + "/api/paper-file?id=" + self.identity
        with urlopen(route) as response:
            self.assertEqual(response.headers["Content-Type"], "application/pdf")
            self.assertIn("inline",response.headers["Content-Disposition"])
            self.assertEqual(response.read(),self.body)
        with urlopen(Request(route,headers={"Range":"bytes=0-4"})) as response:
            self.assertEqual(response.status,206)
            self.assertEqual(response.read(),b"%PDF-")
            self.assertEqual(response.headers["Content-Range"],f"bytes 0-4/{len(self.body)}")
        with self.assertRaises(HTTPError) as error:
            urlopen(Request(route,headers={"Range":"bytes=99999-"}))
        self.assertEqual(error.exception.code,416)

    def test_unregistered_outside_and_modified_files_are_not_served(self):
        route = self.base + "/api/paper-file?id=" + self.identity
        self.pdf.write_bytes(self.body + b"changed")
        with self.assertRaises(HTTPError) as error:
            urlopen(route)
        self.assertEqual(error.exception.code,404)
        outside = Path(self.temporary.name)/"outside.pdf"
        outside.write_bytes(self.body)
        with connect(self.database) as db:
            db.execute("UPDATE paper_assets SET pdf_path=?",(str(outside),))
        with self.assertRaises(HTTPError) as error:
            urlopen(route)
        self.assertEqual(error.exception.code,404)
        with self.assertRaises(HTTPError) as error:
            urlopen(self.base + "/api/paper-file?id=../../outside.pdf")
        self.assertEqual(error.exception.code,400)

    def test_all_53_references_are_reachable_with_titles_and_missing_items_retained(self):
        details = self.get("/api/paper-details?id="+self.identity)
        self.assertEqual(details["reference_count"],53)
        self.assertEqual(len(details["references"]),20)
        self.assertEqual(details["references_resolved"],52)
        self.assertTrue(details["fulltext"]["local_url"])
        rest = self.get("/api/paper-references?id="+self.identity+"&offset=20&limit=100")
        self.assertEqual(len(rest["items"]),33)
        combined = details["references"]+rest["items"]
        self.assertEqual(len({r["target_source_id"] for r in combined}),53)
        self.assertEqual(combined[0]["authors"],["Researcher"])
        self.assertTrue(combined[0]["title"].startswith("Readable title"))
        self.assertIsNone(combined[-1]["title"])


class PublisherTests(unittest.TestCase):
    def test_preprint_and_accepted_manuscript_are_not_labeled_published(self):
        work={"id":"work:1","doi":"https://doi.org/10.48550/arxiv.2401.12345","locations":[
            {"version":"publishedVersion","is_oa":True,"landing_page_url":"https://arxiv.org/abs/2401.12345","pdf_url":"https://arxiv.org/pdf/2401.12345"}]}
        self.assertEqual(publication_record(work)["publication_state"],"not_found")
        self.assertEqual(publication_record(work)["pdf_candidates"],[])
        work["doi"]="https://doi.org/10.1234/real"
        work["locations"]=[{"version":"acceptedVersion","is_oa":True,"landing_page_url":"https://example.org/paper","pdf_url":"https://example.org/paper.pdf"}]
        self.assertEqual(publication_record(work)["pdf_candidates"],[])
        work["locations"][0]["version"]="publishedVersion"
        self.assertEqual(len(publication_record(work)["pdf_candidates"]),1)

    def test_internal_address_and_html_login_page_cannot_become_papers(self):
        with patch("socket.getaddrinfo",return_value=[(None,None,None,None,("127.0.0.1",443))]):
            with self.assertRaises(ValueError):validate_public_url("https://publisher.example/paper.pdf")
        class Client:
            def open(self,url):return io.BytesIO(b"<html>please log in</html>")
        with tempfile.TemporaryDirectory() as temporary:
            target=Path(temporary)/"paper.pdf"
            with self.assertRaises(ValueError):fetch_public_pdf("https://publisher.example/paper.pdf",target,Client())
            self.assertFalse(list(Path(temporary).iterdir()))


class RegistryTests(unittest.TestCase):
    def test_registry_identity_corrects_conflicting_title_and_retains_audit(self):
        from papertrail.ingest.registry import reconcile_arxiv
        class Client:
            def json(self,url):
                assert "2401.12345" in url
                return {"data":[{"attributes":{"doi":"10.48550/arxiv.2401.12345", "titles":[{"title":"Registered title"}],
                    "creators":[{"name":"Real author"}],"publicationYear":2024}}]}
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); path=root/"test.db"
            original={"id":"https://openalex.org/W1","title":"Wrong title","doi":"https://doi.org/10.1234/wrong",
                      "primary_location":{"landing_page_url":"https://arxiv.org/abs/2401.12345"}}
            with connect(path) as db:
                ensure_catalog(db);save_record(db,original["id"],original,"now")
            report=reconcile_arxiv(path,Client(),root/"cache")
            self.assertEqual(report["recorded_title_differences"],1)
            with connect(path) as db:
                save_record(db,original["id"],original,"later")
                row=db.execute("SELECT title,doi,metadata_source FROM bibliographic_records").fetchone()
                self.assertEqual(tuple(row),("Registered title","https://doi.org/10.48550/arxiv.2401.12345","datacite_arxiv"))
                audit=json.loads(db.execute("SELECT original_json FROM bibliographic_verifications").fetchone()[0])
                self.assertEqual(audit["title"],"Wrong title")
