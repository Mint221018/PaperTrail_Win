"""通过真实Spark验证收录规则，区分来源记录数、去重数和人工评审。"""
import csv
import json
import os
import tempfile
import unittest
from pathlib import Path

from papertrail.quality import audit
from test_sampling import CONFIG


@unittest.skipUnless(os.environ.get("RUN_SPARK_TESTS") == "1", "需显式启用Spark集成测试")
class QualityTests(unittest.TestCase):
    def test_scope_rejection_counts_and_pending_review(self):
        base = {"source": "openalex", "source_record_id": "https://openalex.org/W1",
                "title": "=1+1", "year": 2025, "publication_date": "2025-12-01",
                "sample_year": 2025, "sample_query": "machine learning", "scope_version": "test-v1",
                "primary_field_id": "https://openalex.org/fields/17",
                "primary_subfield_id": "https://openalex.org/subfields/1702",
                "is_retracted": False, "document_type": "article", "authors": []}
        rows = [base, dict(base), dict(base, source_record_id="W2", is_retracted=True),
                dict(base, source_record_id="W3", primary_subfield_id=None),
                dict(base, source_record_id="W4", year=2024),
                dict(base, source_record_id="W5", publication_date="2026-12-01", year=2026, sample_year=2026)]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "scope.json"
            config.write_text(json.dumps(CONFIG))
            source = root / "input.jsonl"
            source.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
            report = audit(str(source), str(config), str(root / "quality"), str(root / "report.json"))
            with (root / "report-review.csv").open(encoding="utf-8-sig", newline="") as handle:
                review = list(csv.DictReader(handle))
        self.assertEqual(report["accepted_records"], 2)
        self.assertEqual(report["quality"]["unique_source_records"], 1)
        self.assertEqual(report["rejected_records"], 4)
        self.assertEqual(report["manual_review"], "pending")
        self.assertEqual(report["manual_review_rows"], 1)
        self.assertEqual(report["missing_rates"]["missing_abstract"], 1.0)
        self.assertEqual(report["rejection_reason_counts"]["wrong_subfield"], 1)
        self.assertTrue(any(cell["year"] == 2026 for cell in report["empty_strata"]))
        self.assertEqual(review[0]["title"], "'=1+1")
        self.assertEqual(review[0]["review_status"], "pending")
