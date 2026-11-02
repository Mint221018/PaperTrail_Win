"""批次图聚合的真实Spark小样本回归；不访问业务数据库或外部来源。"""

import os
import unittest
from papertrail.citation_analysis import aggregate


@unittest.skipUnless(os.environ.get("RUN_SPARK_TESTS") == "1", "需启用Spark小样本验证")
class CitationAnalysisTests(unittest.TestCase):
    def test_duplicate_evidence_self_loop_and_empty_batch(self):
        from pyspark.sql import SparkSession

        spark = SparkSession.builder.appName(
            "PaperTrail-Citation-042-Fixture"
        ).getOrCreate()
        spark.sparkContext.setLogLevel("WARN")
        try:
            schema = "source_paper_id string,graph_target_key string,graph_target_kind string,resolved_paper_id string"
            frame = spark.createDataFrame(
                [
                    ("a", "b", "paper", "b"),
                    ("a", "b", "paper", "b"),
                    ("a", "external:1", "external", None),
                    ("c", "a", "paper", "a"),
                    ("a", "a", "paper", "a"),
                    ("c", None, None, None),
                ],
                schema,
            )
            edges, degrees = aggregate(frame)
            self.assertEqual(edges.count(), 3)
            self.assertEqual(
                edges.filter("canonical_target='b'").first()["source_evidence_count"], 2
            )
            self.assertEqual(
                {
                    r["node_id"]: (r["out_degree"], r["in_degree"])
                    for r in degrees.collect()
                },
                {"a": (2, 1), "b": (0, 1), "c": (1, 0), "external:1": (0, 1)},
            )
            empty_edges, empty_degrees = aggregate(spark.createDataFrame([], schema))
            self.assertEqual(empty_edges.count(), 0)
            self.assertEqual(empty_degrees.count(), 0)
        finally:
            spark.stop()
