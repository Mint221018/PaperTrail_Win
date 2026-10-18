"""小型对抗样本核对去重和隔离规则；显式启用真实Spark运行。"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from papertrail.pipeline import run_pipeline


@unittest.skipUnless(os.environ.get("RUN_SPARK_TESTS") == "1", "设置RUN_SPARK_TESTS=1运行Spark集成测试")
class PipelineTests(unittest.TestCase):
    def test_doi_dedup_keeps_title_collisions_and_rejects_bad_dates(self):
        base = {"source": "openalex", "title": "Same title", "year": 2024,
                "publication_date": "2024-01-01", "collected_at": "2026-10-18", "authors": []}
        rows = [
            dict(base, source_record_id="W1", doi="https://doi.org/10.1234/ABC"),
            dict(base, source_record_id="W2", doi="10.1234/abc"),
            dict(base, source_record_id="W3"),
            dict(base, source_record_id="W4"),
            dict(base, source_record_id="W5", publication_date="2027-01-01", year=2027),
            dict(base, source_record_id="W6", title=" "),
            dict(base, source_record_id="W7", publication_date="invalid"),
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.jsonl"
            source.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
            report = run_pipeline(str(source), str(root / "processed"), str(root / "report.json"), "2026-10-18")
        self.assertEqual(report["raw_records"], 7)
        self.assertEqual(report["rejected_records"], 3)
        self.assertEqual(report["unique_papers"], 3)
        self.assertEqual(report["duplicate_records"], 1)
        self.assertEqual(report["trends"], [{"year": 2024, "count": 3, "partial_year": False}])
