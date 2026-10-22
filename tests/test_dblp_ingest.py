"""导入使用的临时样本由测试自动清理；检验实体、日期、外部资源边界及来源字段。"""
import gzip
import tempfile
import unittest
from pathlib import Path
from papertrail.ingest.dblp import iter_records
from papertrail.adapters.dblp import normalize
from papertrail.adapters.openalex import normalize as normalize_openalex


class DblpIngestTests(unittest.TestCase):
    def test_stream_entities_nested_title_and_year_precision(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); (root/"dblp.dtd").write_text('<!ENTITY auml "ä">')
            body=b'<!DOCTYPE dblp SYSTEM "dblp.dtd"><dblp><article key="journals/test/a" mdate="2026-01-02"><title>A <i>model</i> &auml;</title><author>A</author><year>2024</year><journal>Original</journal><ee>https://doi.org/10.1234/ABC</ee></article></dblp>'
            path=root/"dblp.xml.gz"; path.write_bytes(gzip.compress(body))
            records=[]
            for element in iter_records(path,root/"dblp.dtd"):
                records.append(normalize(element,"batch","now",{"name":"Test","entry_id":"x","rank":"B"},"edition"))
            self.assertEqual(records[0]["title"],"A model ä")
            self.assertIsNone(records[0]["publication_date"])
            self.assertIsNone(records[0]["cited_by_count"])
            self.assertEqual(records[0]["doi"],"10.1234/abc")

    def test_external_resources_and_corrupt_archive_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); (root/"dblp.dtd").write_text("")
            path=root/"input.gz"; path.write_bytes(gzip.compress(b'<!DOCTYPE dblp SYSTEM "file:///etc/passwd"><dblp/>'))
            with self.assertRaises(ValueError): list(iter_records(path,root/"dblp.dtd"))
            path.write_bytes(b"not gzip")
            with self.assertRaises(OSError): list(iter_records(path,root/"dblp.dtd"))

    def test_missing_citation_is_not_zero_but_observed_zero_is_retained(self):
        self.assertIsNone(normalize_openalex({"id":"x"},"b","now")["cited_by_count"])
        self.assertEqual(normalize_openalex({"id":"x","cited_by_count":0},"b","now")["cited_by_count"],0)
