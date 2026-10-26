"""身份冲突逐条隔离：不误合并、不吞系统错误，保存点不能提前提交整批。"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from papertrail.store import connect
from papertrail.paper_model import PaperIdentityConflict
from papertrail.paper_repository import merge_source
from papertrail.publication_reviews import merge_publication_record

OLD = "Partition Rank and Algebraic Circuit Lower Bounds"
NEW = "Towards Optimal Depth-Reductions for Algebraic Formulas"
DOI = "10.4230/lipics.ccc.2023.28"


class PublicationReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pt028-unit-")
        self.path = Path(self.temp.name) / "isolated.db"
        self.raw = {"source": "openalex", "source_record_id": "https://openalex.org/W3158515052",
                    "batch_id": "fixture", "collected_at": "2026-10-26T00:00:00Z",
                    "title": OLD, "year": 2023, "doi": DOI}
        with connect(self.path) as db:
            self.pid = merge_source(db, self.raw)["paper_id"]

    def tearDown(self):
        self.temp.cleanup()

    def incoming(self):
        return {**self.raw, "source_record_id": "https://openalex.org/W4401408291", "title": NEW}

    def test_same_doi_different_titles_isolated_without_alias_or_overwrite(self):
        with connect(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            result, review = merge_publication_record(db, self.incoming())
            self.assertIsNone(result)
            self.assertEqual(review["state"], "pending")
            self.assertEqual(review["incoming_title"], NEW)
            self.assertEqual(review["existing_papers"][0]["title"], OLD)
            self.assertEqual(db.execute("select title from papers").fetchone()[0], OLD)
            self.assertIsNone(db.execute("select paper_id from source_paper_map where source_id=?", (self.incoming()["source_record_id"],)).fetchone())
            self.assertEqual(db.execute("select count(*) from paper_observations").fetchone()[0], 1)
            self.assertTrue(db.in_transaction)

    def test_valid_records_continue_after_identity_conflict(self):
        good = {**self.raw, "source_record_id": "https://openalex.org/W2",
                "title": "Independent graph learning study", "doi": "10.1000/good"}
        with connect(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            _, review = merge_publication_record(db, self.incoming())
            result, other = merge_publication_record(db, good)
            self.assertIsNotNone(review)
            self.assertIsNone(other)
            self.assertTrue(result["added"])
        with connect(self.path) as db:
            self.assertEqual(db.execute("select count(*) from papers").fetchone()[0], 2)

    def test_savepoint_rolls_back_partial_row_side_effects(self):
        def partial(db, raw):
            db.execute("update papers set abstract='must rollback'")
            raise PaperIdentityConflict("受控测试冲突", paper_ids=[self.pid])
        with connect(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            with patch("papertrail.publication_reviews.merge_source", side_effect=partial):
                _, review = merge_publication_record(db, self.incoming())
            self.assertIsNotNone(review)
            self.assertIsNone(db.execute("select abstract from papers").fetchone()[0])

    def test_unknown_failure_aborts_batch_instead_of_becoming_a_review(self):
        good = {**self.raw, "source_record_id": "https://openalex.org/W2",
                "title": "Independent graph learning study", "doi": "10.1000/good"}
        with self.assertRaisesRegex(RuntimeError, "disk fixture"):
            with connect(self.path) as db:
                db.execute("BEGIN IMMEDIATE")
                merge_publication_record(db, good)
                with patch("papertrail.publication_reviews.merge_source", side_effect=RuntimeError("disk fixture")):
                    merge_publication_record(db, self.incoming())
        with connect(self.path) as db:
            self.assertEqual(db.execute("select count(*) from papers").fetchone()[0], 1)

    def test_outer_rollback_does_not_leave_accepted_rows_committed(self):
        good = {**self.raw, "source_record_id": "https://openalex.org/W2",
                "title": "Independent graph learning study", "doi": "10.1000/good"}
        with self.assertRaisesRegex(ValueError, "late failure"):
            with connect(self.path) as db:
                db.execute("BEGIN IMMEDIATE")
                merge_publication_record(db, good)
                raise ValueError("late failure")
        with connect(self.path) as db:
            self.assertEqual(db.execute("select count(*) from papers").fetchone()[0], 1)

    def test_savepoint_requires_explicit_outer_transaction(self):
        with connect(self.path) as db:
            self.assertFalse(db.in_transaction)
            with self.assertRaisesRegex(RuntimeError, "外层"):
                merge_publication_record(db, self.incoming())

    def test_two_identity_candidates_are_recorded_without_merging(self):
        with connect(self.path) as db:
            other = merge_source(db, {**self.raw, "source_record_id": "https://openalex.org/W2",
                                      "doi": "10.1000/second"})["paper_id"]
        with connect(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            _, review = merge_publication_record(db, {**self.raw, "doi": "10.1000/second"})
            self.assertEqual({p["paper_id"] for p in review["existing_papers"]}, {self.pid, other})
            self.assertEqual(db.execute("select count(*) from papers").fetchone()[0], 2)
