"""多源Spark集成验证：测试目录自动清理，不写真实数据批次。"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from papertrail.ingest.batch import process,publish
from papertrail.store import connect


@unittest.skipUnless(os.environ.get("RUN_SPARK_TESTS")=="1","需显式启用Spark集成测试")
class MultisourceTests(unittest.TestCase):
    def test_link_year_precision_zero_citations_and_isolated_publish(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            common={"title":"Test paper","authors":[],"collected_at":"2026-10-22T00:00:00+00:00","year":2020,"doi":"10.1234/test"}
            rows=[dict(common,source="dblp",source_record_id="dblp:1",catalog_entry_id="x"),
                  dict(common,source="openalex",source_record_id="openalex:1",publication_date="2020-02-01",cited_by_count=0,topic="Example"),
                  dict(common,source="dblp",source_record_id="dblp:2",year=2026,doi=None),
                  dict(common,source="openalex",source_record_id="openalex:bad",year=2027,publication_date="2027-01-01")]
            source=root/"input.jsonl"; source.write_text("\n".join(json.dumps(row) for row in rows))
            catalog=root/"catalog.json"; catalog.write_text(json.dumps({"edition":"test","entries":[{"entry_id":"x","name":"Example Venue","rank":"A"}]}))
            report=process([str(source)],str(root/"out"),str(root/"report.json"),str(catalog))
            self.assertEqual(report["papers"],2); self.assertEqual(report["linked"],1)
            self.assertEqual(report["rejected_records"],1); self.assertEqual(report["current_year_date_pending"],1)
            self.assertEqual(publish(str(root/"out/papers"),str(root/"query.db"),str(root/"report.json")),2)
            with connect(root/"query.db") as database:
                values=database.execute("SELECT cited_by_count FROM papers ORDER BY cited_by_count").fetchall()
                self.assertEqual([row[0] for row in values],[None,0])
            with self.assertRaises(FileExistsError): publish(str(root/"out/papers"),str(root/"query.db"),str(root/"report.json"))
