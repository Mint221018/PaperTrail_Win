"""分析资源策略可覆盖且不污染网页进程；故障文案不暴露原始日志。"""

import tempfile
import unittest
from pathlib import Path
from papertrail.topic_resources import process_environment, partitions, failure_reason


class ResourceTests(unittest.TestCase):
    def test_large_task_heap_and_existing_overrides(self):
        base = {
            "PYSPARK_SUBMIT_ARGS": "--master local[2] --driver-memory 2g pyspark-shell"
        }
        self.assertIn("4g", process_environment(478378, base)["PYSPARK_SUBMIT_ARGS"])
        self.assertIn("2g", process_environment(300, base)["PYSPARK_SUBMIT_ARGS"])
        self.assertIn("2g", base["PYSPARK_SUBMIT_ARGS"])
        self.assertIn(
            "8g",
            process_environment(
                900000, {"PYSPARK_SUBMIT_ARGS": "--driver-memory=8g pyspark-shell"}
            )["PYSPARK_SUBMIT_ARGS"],
        )
        self.assertIn(
            "6g",
            process_environment(
                900000, {**base, "PAPERTRAIL_ANALYSIS_DRIVER_MEMORY": "6g"}
            )["PYSPARK_SUBMIT_ARGS"],
        )
        with self.assertRaises(ValueError):
            process_environment(1, {"PAPERTRAIL_ANALYSIS_DRIVER_MEMORY": "invalid"})

    def test_partition_bounds(self):
        self.assertEqual(partitions(300), 4)
        self.assertEqual(partitions(478378), 96)
        self.assertEqual(partitions(10000000), 128)

    def test_known_error_is_safe(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "spark.log"
            p.write_text(
                "fake-private-token\njava.lang.OutOfMemoryError: Java heap space"
            )
            reason = failure_reason(p)
            self.assertIn("内存不足", reason)
            self.assertNotIn("fake-private-token", reason)
