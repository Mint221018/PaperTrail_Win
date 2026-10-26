"""摘要质量与ACL采集的隔离验证；默认不联网、不读写正式库。"""

import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from email.message import Message

from papertrail.abstracts import AbstractResolver, acl_identity, parse_collection, BASE
from papertrail.adapters.openalex import normalize
from papertrail.text import abstract_issue, clean_abstract, restore_abstract
from papertrail.paper_model import SourceRecord
from papertrail.paper_repository import merge_source
from papertrail.store import connect
from papertrail.source_budget import DeferredRequest
from papertrail.work_control import WorkPaused

BOOK = "First Author, Second Author. Proceedings of the 61st Annual Meeting of the Association for Computational Linguistics. 2023."
TITLE = "A useful language model research study"
REAL = "We study language model adaptation and evaluate a reproducible method on several datasets."
DOI = "10.18653/v1/2023.acl-long.1"
SID = "https://openalex.org/W1"
STAMP = "2026-10-25T00:00:00+00:00"


def work(abstract=BOOK, doi=DOI, title=TITLE):
    inv = {}
    for i, word in enumerate(abstract.split()):
        inv.setdefault(word, []).append(i)
    return {
        "id": SID,
        "title": title,
        "publication_year": 2023,
        "publication_date": "2023-07-01",
        "doi": doi,
        "abstract_inverted_index": inv,
    }


def xml(abstract=REAL, doi=DOI, title=TITLE, collection="2023.acl", volume="long"):
    return (
        f'<collection id="{collection}"><volume id="{volume}"><paper id="1">'
        f"<title>{title}</title><doi>{doi}</doi><abstract>{abstract}</abstract>"
        "</paper></volume></collection>"
    ).encode()


class Response(io.BytesIO):
    def __init__(self, body, url):
        super().__init__(body)
        self.url = url
        self.headers = Message()
        self.headers["Content-Length"] = str(len(body))


class Client:
    def __init__(self, body=None, error=None):
        self.body = body if body is not None else xml()
        self.error, self.calls = error, []
        self.cancel_check = lambda: None

    def open(self, url, **kwargs):
        self.calls.append(url)
        if self.error:
            raise self.error
        return Response(self.body, url)


class AbstractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pt025-abstract-")
        self.root = Path(self.temp.name)
        self.env = patch.dict(
            os.environ,
            {"PAPERTRAIL_PROJECT_ROOT": str(self.root), "OPENALEX_API_KEY": ""},
        )
        self.env.start()
        self.now = [1000.0]

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def resolver(self, client):
        return AbstractResolver(client, self.root / "cache", clock=lambda: self.now[0])

    def test_full_bibliography_is_rejected_but_research_sentences_are_kept(self):
        self.assertEqual(abstract_issue(BOOK), "bibliographic_text")
        for value in [
            REAL,
            "Findings of this paper may stimulate future research.",
            "We investigate proceedings classification. Our method predicts venue categories.",
            "No abstract available for previous work; we fill this gap.",
        ]:
            self.assertEqual(clean_abstract(value), value)
        self.assertIsNone(clean_abstract(" No abstract available. "))
        citation = "Hinder F, Vaquet V. On the Hardness and Necessity of Supervised Concept Drift Detection. In: De Marsico M, Fred A, eds. Proceedings of ICPRAM. Vol. 1. 2023: 164-175."
        self.assertIsNone(
            clean_abstract(
                citation,
                "On the Hardness and Necessity of Supervised Concept Drift Detection",
            )
        )

    def test_normalizer_keeps_raw_rejected_text_without_implicit_network(self):
        row = normalize(work(), "batch", STAMP)
        self.assertIsNone(row["abstract"])
        self.assertEqual(row["abstract_original"], BOOK)
        self.assertEqual(row["abstract_status"], "rejected")
        self.assertEqual(row["abstract_reason"], "bibliographic_text")

    def test_malformed_inverted_index_does_not_quarantine_whole_paper(self):
        for index in [
            {"word": [-1]},
            {"word": [True]},
            {"a": [0], "b": [0]},
            {"a": [2]},
            {"a": "0"},
            ["unexpected"],
        ]:
            self.assertEqual(restore_abstract(index)[1], "malformed_index")
            row = normalize({**work(), "abstract_inverted_index": index}, "b", STAMP)
            self.assertEqual(row["title"], TITLE)
            self.assertIsNone(row["abstract"])
        self.assertEqual(restore_abstract({"a": [0, 2], "b": [1]})[0], "a b a")

    def test_acl_id_mapping_and_url_injection_boundary(self):
        self.assertEqual(acl_identity(DOI)["collection"], "2023.acl")
        self.assertEqual(
            acl_identity("https://doi.org/10.18653/v1/2023.findings-acl.2")[
                "collection"
            ],
            "2023.findings",
        )
        for value in [
            "10.1000/example",
            "10.18653/v1/../../private",
            "10.18653/v1/2023.acl-long.1?key=secret",
        ]:
            self.assertIsNone(acl_identity(value))

    def test_normal_abstract_and_unsupported_doi_never_send_extra_requests(self):
        client = Client()
        resolver = self.resolver(client)
        self.assertEqual(normalize(work(REAL), "b", STAMP, resolver)["abstract"], REAL)
        self.assertIsNone(
            normalize(work(doi="10.1000/example"), "b", STAMP, resolver)["abstract"]
        )
        self.assertEqual(client.calls, [])

    def test_success_is_cached_across_resolver_restart_and_has_correct_provenance(self):
        client = Client()
        row = normalize(work(), "b", STAMP, self.resolver(client))
        self.assertEqual(row["abstract"], REAL)
        self.assertEqual(row["abstract_source"], "acl_anthology")
        evidence = json.loads(row["abstract_evidence"])
        self.assertEqual(evidence["identity_check"], "anthology_id_title_and_doi")
        self.assertEqual(row["abstract_original"], BOOK)
        self.assertEqual(
            normalize(work(), "b", STAMP, self.resolver(client))["abstract"], REAL
        )
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(list((self.root / "cache").glob("*.partial")), [])

    def test_missing_abstract_can_recover_from_official_collection(self):
        row = normalize(work(""), "b", STAMP, self.resolver(Client()))
        self.assertEqual(row["abstract"], REAL)

    def test_official_title_or_doi_mismatch_does_not_return_wrong_abstract(self):
        for body, reason in [
            (xml(doi="10.18653/v1/2023.acl-long.9"), "official_doi_mismatch"),
            (
                xml(title="Completely unrelated biology measurements"),
                "official_title_mismatch",
            ),
        ]:
            with tempfile.TemporaryDirectory(dir=self.root) as cache:
                row = normalize(
                    work(), "b", STAMP, AbstractResolver(Client(body), cache)
                )
                self.assertIsNone(row["abstract"])
                self.assertEqual(row["abstract_recovery_reason"], reason)

    def test_xml_without_doi_uses_explicit_anthology_id_and_title(self):
        body = xml().replace(f"<doi>{DOI}</doi>".encode(), b"")
        row = normalize(work(), "b", STAMP, self.resolver(Client(body)))
        self.assertEqual(
            json.loads(row["abstract_evidence"])["identity_check"],
            "anthology_id_and_title",
        )

    def test_missing_official_record_or_abstract_and_bad_official_text_remain_missing(
        self,
    ):
        for body in [
            xml(abstract=""),
            xml(abstract=BOOK),
            xml().replace(b'paper id="1"', b'paper id="2"'),
        ]:
            with tempfile.TemporaryDirectory(dir=self.root) as cache:
                row = normalize(
                    work(), "b", STAMP, AbstractResolver(Client(body), cache)
                )
                self.assertIsNone(row["abstract"])
                self.assertIn("abstract_recovery_reason", row)

    def test_mixed_inline_xml_preserves_words_but_dtd_is_rejected(self):
        body = xml(
            abstract="We evaluate <fixed-case>ACL</fixed-case> and <i>models</i>."
        )
        self.assertEqual(
            parse_collection(body, "2023.acl")["2023.acl-long.1"]["abstract"],
            "We evaluate ACL and models.",
        )
        for body in [
            b'<!DOCTYPE collection [<!ENTITY x SYSTEM "file:///private/secret">]><collection id="2023.acl"/>',
            xml(collection="2024.acl"),
        ]:
            with self.assertRaises(ValueError):
                parse_collection(body, "2023.acl")

    def test_404_is_negative_cached_and_expires_without_quarantining_paper(self):
        error = HTTPError(BASE + "2023.acl.xml", 404, "not found", Message(), None)
        client = Client(error=error)
        resolver = self.resolver(client)
        row = normalize(work(), "b", STAMP, resolver)
        self.assertEqual(row["abstract_recovery_reason"], "http_404")
        normalize(work(), "b", STAMP, self.resolver(client))
        self.assertEqual(len(client.calls), 1)
        client.error = None
        self.now[0] += 21601
        self.assertEqual(
            normalize(work(), "b", STAMP, self.resolver(client))["abstract"], REAL
        )
        self.assertEqual(len(client.calls), 2)

    def test_429_and_network_failure_defer_and_do_not_spin_on_next_paper(self):
        headers = Message()
        headers["Retry-After"] = "120"
        for error in [
            HTTPError(BASE + "2023.acl.xml", 429, "limited", headers, None),
            URLError("fixture"),
        ]:
            with tempfile.TemporaryDirectory(dir=self.root) as cache:
                client = Client(error=error)
                for _ in range(2):
                    with self.assertRaises(DeferredRequest):
                        normalize(
                            work(),
                            "b",
                            STAMP,
                            AbstractResolver(client, cache, clock=lambda: self.now[0]),
                        )
                self.assertEqual(len(client.calls), 1)

    def test_pause_never_saves_failed_abstract_or_requests_network(self):
        client = Client()
        client.cancel_check = lambda: (_ for _ in ()).throw(WorkPaused())
        with self.assertRaises(WorkPaused):
            normalize(work(), "b", STAMP, self.resolver(client))
        self.assertEqual(client.calls, [])

    def test_broken_xml_and_corrupt_cache_do_not_become_success(self):
        client = Client(b"<html>login page</html>")
        row = normalize(work(), "b", STAMP, self.resolver(client))
        self.assertEqual(row["abstract_recovery_reason"], "invalid_xml_response")
        self.now[0] += 3601
        client.body = xml()
        self.assertEqual(
            normalize(work(), "b", STAMP, self.resolver(client))["abstract"], REAL
        )
        (self.root / "cache/2023.acl.xml").write_bytes(b"corrupt")
        self.assertEqual(
            normalize(work(), "b", STAMP, self.resolver(client))["abstract"], REAL
        )
        self.assertEqual(len(client.calls), 3)

    def test_recovered_abstract_has_independent_source_observation_in_isolated_db(self):
        row = normalize(work(), "b", STAMP, self.resolver(Client()))
        with connect(self.root / "library.db") as db:
            result = merge_source(db, row)
            pid = result["paper_id"]
            paper = db.execute(
                "select abstract,source_record_id from papers"
            ).fetchone()
            self.assertEqual(tuple(paper), (REAL, SID))
            origin = db.execute(
                "select source,source_id,content_hash from paper_field_origins where field='abstract'"
            ).fetchone()
            self.assertEqual(origin["source"], "acl_anthology")
            observation = db.execute(
                "select payload from paper_observations where source=? and source_id=? and content_hash=?",
                tuple(origin),
            ).fetchone()
            self.assertEqual(json.loads(observation[0])["abstract"], REAL)
            self.assertEqual(
                db.execute("select count(*) from paper_observations").fetchone()[0], 2
            )
            merge_source(db, row)
            self.assertEqual(db.execute("select count(*) from papers").fetchone()[0], 1)
            self.assertEqual(
                db.execute("select count(*) from paper_observations").fetchone()[0], 2
            )

    def test_source_contract_guard_rejects_bibliography_from_other_sources(self):
        raw = {
            "source": "crossref",
            "source_record_id": "https://doi.org/10.1000/test",
            "batch_id": "fixture",
            "collected_at": STAMP,
            "title": TITLE,
            "year": 2023,
            "abstract": BOOK,
            "authors": [],
        }
        record = SourceRecord.from_mapping(raw)
        self.assertIsNone(record.values["abstract"])
        self.assertIn("abstract_bibliographic_text", record.issues)
        self.assertEqual(record.raw["abstract"], BOOK)

    def test_findings_collection_reuses_correct_volume_instead_of_wrong_file(self):
        doi = "10.18653/v1/2023.findings-acl.1"
        client = Client(xml(doi=doi, collection="2023.findings", volume="acl"))
        row = normalize(work(doi=doi), "b", STAMP, self.resolver(client))
        self.assertEqual(row["abstract"], REAL)
        self.assertEqual(client.calls, [BASE + "2023.findings.xml"])
        self.assertIn("<abstract>", json.loads(row["abstract_evidence"])["paper_xml"])

    def test_crossref_supplement_rejects_bad_abstract_without_acl_request(self):
        from papertrail.crossref import supplement

        path = self.root / "crossref.db"
        with connect(path) as db:
            result = merge_source(db, normalize(work(""), "b", STAMP))
        record = {
            "DOI": DOI,
            "title": [TITLE],
            "abstract": BOOK,
            "published": {"date-parts": [[2023]]},
            "reference": [],
        }
        client = Client()
        with patch("papertrail.crossref.fetch_record", return_value=record):
            supplement(path, result["paper_id"], client)
        with connect(path) as db:
            self.assertIsNone(db.execute("select abstract from papers").fetchone()[0])
            self.assertIsNone(db.execute(
                "select source from paper_field_origins where field='abstract'"
            ).fetchone())
        self.assertEqual(client.calls, [])

    def test_observation_timestamp_does_not_create_new_content_revision(self):
        row = normalize(work(REAL), "b", STAMP)
        later = normalize(work(REAL), "later", "2026-10-26T00:00:00+00:00")
        self.assertEqual(
            SourceRecord.from_mapping(row).content_hash,
            SourceRecord.from_mapping(later).content_hash,
        )
        row = normalize(work(), "b", STAMP, self.resolver(Client()))
        evidence = json.loads(row["abstract_evidence"])
        evidence["observed_at"] = "2026-10-26T00:00:00+00:00"
        later = {
            **row,
            "abstract_observed_at": evidence["observed_at"],
            "collected_at": evidence["observed_at"],
            "abstract_evidence": json.dumps(evidence),
        }
        self.assertEqual(
            SourceRecord.from_mapping(row).content_hash,
            SourceRecord.from_mapping(later).content_hash,
        )
        changed = {**later, "abstract": REAL + " New results."}
        self.assertNotEqual(
            SourceRecord.from_mapping(row).content_hash,
            SourceRecord.from_mapping(changed).content_hash,
        )

    def test_download_exclusion_keeps_metadata_independent_for_same_paper(self):
        from papertrail import auth, admin_store, enrichment_store as jobs
        from papertrail.enrichment_worker import next_item

        with connect(self.root / "lanes.db") as db:
            auth.initialize(db)
            admin_store.initialize(db)
            actor = auth.create_account(db, "fixture", "temporary-password", "admin")[
                "id"
            ]
            paper = merge_source(db, normalize(work(REAL), "fixture", STAMP))[
                "paper_id"
            ]
            jid = jobs.enqueue(
                db,
                actor,
                ["arxiv", "published", "references"],
                paper_ids=[paper],
                only_missing=False,
            )["id"]
            item = next_item(db, jid, "documents")
            db.execute(
                "update enrichment_items set lease='download-active' where job_id=? and paper_id=? and stage=?",
                (jid, paper, item["stage"]),
            )
            self.assertIsNotNone(next_item(db, jid, "metadata"))
            self.assertIsNone(next_item(db, jid, "documents"))
