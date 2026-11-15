"""检验CCF归一化歧义与Spark关联边界，禁止将场所等级当作单篇资格。"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from papertrail.ccf import catalog_rows, enrich, venue_key
from papertrail import admin_store, auth, search_index
from papertrail.opensearch_index import document
from papertrail.search import PaperSearchService
from papertrail.store import connect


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

    def test_existing_doi_confirms_specific_aliases_only(self):
        service = PaperSearchService()
        cases = (
            ("Annual Meeting of the Association for Computational Linguistics (ACL)",
             "https://doi.org/10.18653/V1/2023.ACL-LONG.1", "A"),
            ("Annual Meeting of the Association for Computational Linguistics (ACL)",
             "10.18653/v1/2023.acl-short.1", None),
            ("Annual Meeting of the Association for Computational Linguistics (ACL)", None, None),
            ("neural information processing systems", "10.52202/075280-1516", "A"),
            ("neural information processing systems", "10.52202/075280", None),
            ("Conference on Empirical Methods in Natural Language Processing (EMNLP)",
             "10.18653/2026.emnlp-main.929", "B"),
            ("Conference on Empirical Methods in Natural Language Processing (EMNLP)",
             "10.18653/2026.emnlp-industry.1", None),
            ("Findings of the Association for Computational Linguistics: EMNLP",
             "10.18653/2026.emnlp-main.929", None),
            ("Integration", "10.1016/j.vlsi.2026.100123", "C"),
            ("Integration", "10.1016/j.vlsiworkshop.2026.1", None),
            ("AI", "10.3390/ai6010001", None),
            ("arXiv", "10.18653/v1/2023.acl-long.1", None),
        )
        for venue, doi, rank in cases:
            with self.subTest(venue=venue, doi=doi):
                signal = service.ccf(venue, doi)
                self.assertEqual(signal["rank"], rank)
                self.assertEqual(signal["paper_eligibility"], "not_checked")
                if rank:
                    self.assertEqual(signal["state"], "matched_venue_doi")

    def test_sqlite_filter_and_opensearch_projection_agree_for_mixed_venue(self):
        service = PaperSearchService()
        alias = "Annual Meeting of the Association for Computational Linguistics (ACL)"
        with tempfile.TemporaryDirectory() as directory, connect(Path(directory) / "ccf.db") as db:
            auth.initialize(db)
            admin_store.initialize(db)
            db.executemany(
                "INSERT INTO papers(paper_id,title,authors,venue,doi,source_record_id) "
                "VALUES(?,'Graph networks','[]',?,?,'fixture')", (
                    ("a", alias, "10.18653/v1/2023.acl-long.1"),
                    ("b", alias, "10.18653/v1/2023.acl-short.1"),
                    ("c", "arXiv", "10.18653/v1/2023.acl-long.2"),
                    ("d", alias, "10.18653/v1/2023.acl-long.3"),
                    ("e", "Annual Meeting of the Association for Computational Linguistics", None),
                    ("f", None, None),
                )
            )
            db.execute("INSERT INTO corrections VALUES('c','venue',?,1)", (json.dumps(alias),))
            db.execute("INSERT INTO corrections VALUES('d','venue',?,1)", (json.dumps("arXiv"),))
            for ready in (False, True):
                if ready:
                    while not search_index.status(db)["ready"]:
                        search_index.advance(db)
                for term in ("", "graph"):
                    for grade, wanted in (("A", {"a", "c", "e"}), ("unconfirmed", {"b", "d", "f"})):
                        result = service.search(db, {"q": term, "ccf": grade, "backend": "sqlite"})
                        self.assertEqual(result["total"], len(wanted))
                        self.assertEqual({p["paper_id"] for p in result["items"]}, wanted)
                        for paper in result["items"]:
                            self.assertEqual(document(paper, service)["ccf"], grade)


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

    def test_doi_rules_are_shared_with_spark(self):
        from pyspark.sql import SparkSession
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            catalog = Path(__file__).resolve().parents[1] / "config/reference/ccf2026.json"
            spark = SparkSession.builder.appName("CCF-DOI-fixture").getOrCreate()
            try:
                spark.createDataFrame([
                    ("1", "Annual Meeting of the Association for Computational Linguistics (ACL)",
                     "10.18653/v1/2023.acl-long.1"),
                    ("2", "Annual Meeting of the Association for Computational Linguistics (ACL)",
                     "10.18653/v1/2023.acl-short.1"),
                ], ["paper_id", "venue", "doi"]).write.parquet((root / "papers").as_uri())
            finally:
                spark.stop()
            report = enrich(str(root / "papers"), catalog, str(root / "output"), root / "report.json")
        self.assertEqual(report["statuses"], {"matched_venue_doi": 1, "not_matched": 1})
        self.assertEqual(report["venue_ranks"], {"A": 1})
