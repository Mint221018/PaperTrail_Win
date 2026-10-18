"""验证年度边界、计划校验和失败后不发布完整输入。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from papertrail.sampling import collect_yearly
from papertrail.scope import SamplingPlan


CONFIG = {"version": "test-v1", "start_year": 2025, "cutoff": "2026-10-18",
          "queries": ["machine learning"], "per_query_per_year": 2,
          "field_id": 17, "subfield_id": 1702, "sort": "publication_date:desc,display_name:asc"}


class SamplingTests(unittest.TestCase):
    def test_strata_truncate_current_year_and_reject_duplicate_queries(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scope.json"
            path.write_text(json.dumps(CONFIG))
            self.assertEqual(list(SamplingPlan.load(path).strata()), [
                (2025, "machine learning", "2025-12-31"), (2026, "machine learning", "2026-10-18")])
            path.write_text(json.dumps(dict(CONFIG, queries=["x", "x"])))
            with self.assertRaisesRegex(ValueError, "重复"):
                SamplingPlan.load(path)
            path.write_text(json.dumps(dict(CONFIG, per_query_per_year=True)))
            with self.assertRaisesRegex(ValueError, "整数"):
                SamplingPlan.load(path)

    def test_failed_stratum_keeps_progress_without_complete_records(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "scope.json"
            path.write_text(json.dumps(CONFIG))
            calls = 0

            def fetch(output, query, limit, cutoff, **kwargs):
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise RuntimeError("network unavailable")
                batch = Path(output) / "success"
                batch.mkdir(parents=True)
                (batch / "manifest.json").write_text(json.dumps({"records": 1, "total_matches": 1}))
                (batch / "records.jsonl").write_text('{"source_record_id":"W1"}\n')
                return batch

            with patch("papertrail.sampling.collect", side_effect=fetch):
                with self.assertRaises(RuntimeError):
                    collect_yearly(path, root / "output")
            run = next((root / "output").iterdir())
            manifest = json.loads((run / "manifest.json").read_text())
            self.assertEqual(manifest["status"], "failed")
            self.assertEqual(len(manifest["strata"]), 1)
            self.assertFalse((run / "records.jsonl").exists())
