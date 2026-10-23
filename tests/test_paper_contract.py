"""统一协议、融合、源批次及步骤复用的隔离验证，无外部接口和真实库写入。"""

import json
import tempfile
import time
import unittest
from pathlib import Path
from papertrail.store import connect
from papertrail.paper_model import Paper, SourceRecord
from papertrail.paper_repository import merge_source, initialize
from papertrail.data_contract import write_batch
from papertrail.paper_audit import audit
from papertrail import auth, admin_store, enrichment_store as queue


class PaperRulesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "app.db"
        self.raw = {
            "source": "dblp",
            "source_record_id": "https://dblp.org/rec/test",
            "batch_id": "one",
            "collected_at": "2026-10-22T00:00:00+00:00",
            "title": "Machine learning methods",
            "year": 2025,
            "authors": ["Alice"],
            "doi": "https://doi.org/10.1000/TEST",
            "abstract": None,
            "cited_by_count": 0,
        }

    def tearDown(self):
        self.temp.cleanup()

    def merge(self, raw=None):
        with connect(self.db) as db:
            return merge_source(db, raw or self.raw)

    def test_core_required_optional_invalid_and_zero_are_separate(self):
        for field in ("title", "year", "source", "collected_at"):
            with self.assertRaises(ValueError):
                SourceRecord.from_mapping({**self.raw, field: None})
        record = SourceRecord.from_mapping(
            {**self.raw, "publication_date": "2024-01-01", "doi": "not-doi"}
        )
        self.assertIsNone(record.values["doi"])
        self.assertIsNone(record.values["publication_date"])
        self.assertEqual(record.values["cited_by_count"], 0)
        self.assertEqual(len(record.issues), 2)

    def test_cross_source_doi_reuses_identity_and_missing_never_overwrites(self):
        first = self.merge()
        second = self.merge(
            {
                **self.raw,
                "source": "openalex",
                "source_record_id": "https://openalex.org/W1",
                "abstract": "Useful abstract",
                "authors": [],
                "cited_by_count": None,
            }
        )
        self.assertEqual(first["paper_id"], second["paper_id"])
        with connect(self.db) as db:
            row = db.execute("SELECT * FROM papers").fetchone()
            self.assertEqual(json.loads(row["authors"]), ["Alice"])
            self.assertEqual(row["abstract"], "Useful abstract")
            self.assertEqual(
                db.execute("SELECT count(*) FROM paper_observations").fetchone()[0], 2
            )

    def test_same_source_new_value_has_revision_and_replay_has_no_duplicate_observation(
        self,
    ):
        pid = self.merge()["paper_id"]
        newer = {
            **self.raw,
            "collected_at": "2026-10-23T00:00:00+00:00",
            "authors": ["Alice", "Bob"],
        }
        self.merge(newer)
        self.merge({**newer, "batch_id": "another"})
        with connect(self.db) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM paper_observations").fetchone()[0], 2
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM paper_field_revisions").fetchone()[0],
                1,
            )

    def test_cross_source_conflict_does_not_replace_and_doi_identity_conflict_rolls_back(
        self,
    ):
        pid = self.merge()["paper_id"]
        self.merge(
            {
                **self.raw,
                "source": "openalex",
                "source_record_id": "https://openalex.org/W1",
                "authors": ["Other"],
            }
        )
        with connect(self.db) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM paper_field_conflicts").fetchone()[0],
                1,
            )
            self.assertEqual(
                json.loads(db.execute("SELECT authors FROM papers").fetchone()[0]),
                ["Alice"],
            )
        self.merge(
            {
                **self.raw,
                "source_record_id": "https://dblp.org/rec/second",
                "doi": "10.1000/second",
            }
        )
        with self.assertRaises(ValueError):
            self.merge({**self.raw, "doi": "10.1000/second"})

    def test_title_mismatch_cannot_poison_matching_doi(self):
        self.merge()
        with self.assertRaises(ValueError):
            self.merge(
                {
                    **self.raw,
                    "source_record_id": "https://openalex.org/W1",
                    "title": "Unrelated quantum gravity",
                }
            )

    def test_batch_integrity_detects_tampering_and_same_content_reuses_manifest(self):
        root = Path(self.temp.name) / "raw"
        first = write_batch(root, [self.raw], {"original": "data"})
        self.assertEqual(
            write_batch(root, [{**self.raw, "batch_id": "new"}], {"original": "data"}),
            first,
        )
        (root / "records.jsonl").write_text(
            json.dumps({**self.raw, "title": "Changed"}) + "\n"
        )
        with self.assertRaises(ValueError):
            write_batch(root, [self.raw], {})

    def test_legacy_audit_is_repeatable_and_does_not_change_bibliography(self):
        self.merge()
        first = audit(self.db, True)
        second = audit(self.db, True)
        self.assertEqual(first["papers"], 1)
        self.assertEqual(second["changes_to_bibliography"], 0)
        self.assertEqual(first["missing_fields"]["abstract"], 1)
        with connect(self.db) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM paper_observations").fetchone()[0], 2
            )
            self.assertIn(
                "abstract",
                Paper.from_row(db.execute("SELECT * FROM papers").fetchone()).missing,
            )

    def test_queue_reuses_each_successful_stage_and_negative_cache_expires(self):
        pid = self.merge()["paper_id"]
        with connect(self.db) as db:
            auth.initialize(db)
            admin_store.initialize(db)
            old = queue.enqueue(db, None, ["crossref", "references"], paper_ids=[pid])
            db.execute(
                "UPDATE enrichment_items SET state='complete' WHERE stage='crossref'"
            )
            db.execute(
                "UPDATE enrichment_items SET state='failed' WHERE stage='references'"
            )
            db.execute("UPDATE enrichment_jobs SET state='completed_with_gaps'")
            new = queue.enqueue(db, None, ["crossref", "references"], paper_ids=[pid])
            self.assertEqual(new["counts"]["crossref"], {"complete": 1})
            self.assertEqual(new["counts"]["references"], {"pending": 1})
            db.execute(
                "UPDATE enrichment_items SET state='missing',updated=? WHERE job_id=? AND stage='references'",
                (time.time(), new["id"]),
            )
            self.assertIsNotNone(queue.reusable_result(db, pid, "references"))
            db.execute(
                "UPDATE enrichment_items SET updated=? WHERE job_id=? AND stage='references'",
                (time.time() - 90000, new["id"]),
            )
            self.assertIsNone(queue.reusable_result(db, pid, "references"))

    def test_missing_and_empty_references_remain_distinct(self):
        from papertrail.adapters.openalex import normalize

        self.assertIsNone(normalize({"id": "W1"}, "batch", "time")["references"])
        self.assertEqual(
            normalize({"id": "W1", "referenced_works": []}, "batch", "time")[
                "references"
            ],
            [],
        )

    def test_confirmed_alias_feeds_enrichment_without_changing_paper_identity(self):
        from papertrail.enrichment_ops import EnrichmentOperations
        from unittest.mock import Mock

        pid = self.merge()["paper_id"]
        work = {
            "id": "https://openalex.org/W1",
            "title": self.raw["title"],
            "referenced_works": [],
        }
        self.merge({**self.raw, "source": "openalex", "source_record_id": work["id"]})
        with connect(self.db) as db:
            auth.initialize(db)
            admin_store.initialize(db)
            queue.remember(db, [work])
            self.assertEqual(
                db.execute("SELECT paper_id FROM enrichment_inputs").fetchone()[0], pid
            )
        context = EnrichmentOperations(self.db, None, Mock()).resolve_work(pid, work)
        self.assertEqual(context["id"], self.raw["source_record_id"])
        self.assertEqual(context["_openalex_record_id"], work["id"])

    def test_changed_reference_input_invalidates_success_reuse(self):
        pid = self.merge()["paper_id"]
        with connect(self.db) as db:
            auth.initialize(db)
            admin_store.initialize(db)
            queue.remember(
                db, [{"id": self.raw["source_record_id"], "referenced_works": ["W1"]}]
            )
            job = queue.enqueue(db, None, ["references"], paper_ids=[pid])
            db.execute("UPDATE enrichment_items SET state='complete'")
            queue.remember(
                db,
                [
                    {
                        "id": self.raw["source_record_id"],
                        "referenced_works": ["W1", "W2"],
                    }
                ],
            )
            self.assertIsNone(queue.reusable_result(db, pid, "references"))
