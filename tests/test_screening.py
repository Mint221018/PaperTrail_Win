"""精准度规则验证：避免把缺字段等同于低质量、把年份占位日当准确发表日。"""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from papertrail.paper_screening import assess, cached_registry
from papertrail.admin_tasks import page_url


def work():
    return {
        "id": "https://openalex.org/W123",
        "title": "A Method for Efficient Graph Learning",
        "type": "conference-paper",
        "publication_year": 2020,
        "publication_date": "2020-01-01",
        "doi": "https://doi.org/10.1234/paper",
        "is_retracted": False,
        "authorships": [{"author": {"display_name": "A. Author"}}],
        "primary_topic": {"field": {"id": "https://openalex.org/fields/17"}},
    }


class ScreeningTests(unittest.TestCase):
    def test_missing_abstract_ccf_and_doi_does_not_drop_valid_paper(self):
        w = work()
        w.pop("doi")
        self.assertEqual(assess(w, 0)["decision"], "accept")

    def test_front_matter_books_retractions_and_wrong_scope_are_not_research(self):
        for changes in [
            {"type": "book"},
            {"type": "dataset"},
            {"title": "Preface"},
            {"is_retracted": True},
            {"primary_topic": {"field": {"id": "https://openalex.org/fields/27"}}},
        ]:
            with self.subTest(changes=changes):
                self.assertEqual(
                    assess({**work(), **changes}, 0)["decision"], "exclude"
                )

    def test_chapter_requires_evidence_but_conference_chapters_can_be_accepted(self):
        w = {**work(), "type": "book-chapter"}
        self.assertEqual(assess(w, 0)["decision"], "review")
        registry = {
            "DOI": "10.1234/paper",
            "type": "proceedings-article",
            "title": [w["title"]],
        }
        self.assertEqual(assess(w, 0, registry)["decision"], "accept")
        registry["DOI"] = "10.1234/unrelated"
        self.assertEqual(assess(w, 0, registry)["decision"], "review")

    def test_core_identity_missing_authors_or_inconsistent_year_needs_review(self):
        for changes in [
            {"id": "not-a-work"},
            {"authorships": []},
            {"doi": "bad"},
            {"publication_year": 2021},
        ]:
            self.assertEqual(assess({**work(), **changes}, 0)["decision"], "review")

    def test_january_first_is_flagged_not_automatically_claimed_wrong(self):
        w = work()
        before = copy.deepcopy(w)
        result = assess(w, 0)
        self.assertEqual(result["decision"], "accept")
        self.assertEqual(result["date_precision"], "unverified")
        self.assertEqual(result["date_status"], "possible_year_placeholder")
        self.assertEqual(w, before)

    def test_query_type_filter_is_opt_in_to_keep_existing_cursor_compatible(self):
        old = parse_qs(urlsplit(page_url(0, "2020-01-01", "cursor", True)).query)[
            "filter"
        ][0]
        new = parse_qs(
            urlsplit(page_url(0, "2020-01-01", "*", True, type_filter=True)).query
        )["filter"][0]
        self.assertNotIn("type:", old)
        self.assertIn("type:article|conference-paper|review|preprint|book-chapter", new)

    def test_corrupt_or_foreign_registry_cache_is_not_evidence(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("papertrail.runtime.project_root", return_value=Path(tmp)),
        ):
            import hashlib

            p = (
                Path(tmp)
                / "data/enrichment/cache/crossref"
                / (hashlib.sha256(b"10.1234/paper").hexdigest() + ".json")
            )
            p.parent.mkdir(parents=True)
            p.write_text("{bad")
            self.assertIsNone(cached_registry(work()))
            p.write_text(
                json.dumps({"status": "ok", "message": {"DOI": "10.1234/other"}})
            )
            self.assertIsNone(cached_registry(work()))

    def test_offline_sampler_is_bounded_and_preserves_source_database(self):
        import sqlite3
        from papertrail.screening_audit import audit_cached

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cache.db"
            with sqlite3.connect(path) as db:
                db.executescript(
                    "CREATE TABLE sync_plans(id INTEGER,group_id INTEGER); CREATE TABLE sync_jobs(id INTEGER,plan_id INTEGER);CREATE TABLE sync_pages(job_id INTEGER,response TEXT);"
                )
                db.execute("INSERT INTO sync_plans VALUES(1,0)")
                db.execute("INSERT INTO sync_jobs VALUES(1,1)")
                db.execute(
                    "INSERT INTO sync_pages VALUES(1,?)",
                    (
                        json.dumps(
                            {
                                "results": [
                                    {
                                        **work(),
                                        "id": "https://openalex.org/W" + str(n),
                                        "type": "book" if n % 3 == 0 else "article",
                                    }
                                    for n in range(12)
                                ]
                            }
                        ),
                    ),
                )
            before = path.read_bytes()
            with patch("papertrail.screening_audit.cached_registry", return_value=None):
                result = audit_cached(path, 1, 3)
            self.assertEqual(result["sample_size"], 3)
            self.assertEqual(result["external_requests"], 0)
            self.assertEqual(before, path.read_bytes())
