"""检验CCF归一化歧义与Spark关联边界，禁止将场所等级当作单篇资格。"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from papertrail.ccf import catalog_rows, enrich, venue_key


def catalog_fixture():
    return {"edition": "test", "official_page": "https://www.ccf.org.cn/",
            "official_pdf": "test-fixture", "pdf_sha256": "0" * 64, "entries_count": 1,
            "entries": [{"entry_id": "test:1", "name": "Example Journal", "rank": "A",
                         "kind": "journal", "source_page": 2}]}


class CatalogTests(unittest.TestCase):
    def test_same_name_conflict_does_not_pick_a_rank(self):
        catalog = catalog_fixture()
        catalog["entries"].append(dict(catalog["entries"][0], entry_id="test:2", rank="B"))
        catalog["entries_count"] = 2
        row = catalog_rows(catalog)[0]
        self.assertIsNone(row[3])
        self.assertTrue(row[5])
        self.assertEqual(venue_key("Data & Knowledge"), venue_key("Data and Knowledge"))
        catalog["entries"][0]["rank"] = "D"
        with self.assertRaises(ValueError):
            catalog_rows(catalog)


@unittest.skipUnless(os.environ.get("RUN_SPARK_TESTS") == "1", "需启用Spark集成测试")
class CcfIntegrationTests(unittest.TestCase):
    def test_full_name_only_and_non_latin_name_is_not_missing(self):
        from pyspark.sql import SparkSession
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "catalog.json"
            path.write_text(json.dumps(catalog_fixture()))
            spark = SparkSession.builder.appName("CCF-fixture").getOrCreate()
            try:
                spark.createDataFrame([
                    ("p1", "Example Journal"), ("p2", "Example Journal Workshop"),
                    ("p3", "韩文刊名"), ("p4", None)],
                    ["paper_id", "venue"]).write.parquet((root / "papers").as_uri())
            finally:
                spark.stop()
            report = enrich(str(root / "papers"), str(path), str(root / "output"), str(root / "report.json"))
        self.assertEqual(report["statuses"], {
            "matched_full_name": 1, "not_matched": 1, "missing_venue": 1, "unsupported_name": 1})
        self.assertEqual(report["venue_ranks"], {"A": 1})
        self.assertEqual(report["paper_eligibility"], "not_checked")
