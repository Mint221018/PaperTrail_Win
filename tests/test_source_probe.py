"""离线验证数据源探针不会将验证页、协议错误或缺失数据当成有效结果。"""
import gzip
import importlib.util
import json
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("source_probe", Path(__file__).resolve().parents[1] / "scripts/probe_data_sources.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class SourceProbeTests(unittest.TestCase):
    def test_html_is_not_json_data_even_with_misleading_content_type(self):
        value = module.inspect_payload("dblp", b"<!doctype html><html>verification</html>", "application/json")
        self.assertEqual(value["semantic_status"], "html_instead_of_data")

    def test_oai_protocol_error_is_not_a_successful_record(self):
        body = b'<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"><error code="badArgument">x</error></OAI-PMH>'
        value = module.inspect_payload("oai", body, "text/xml")
        self.assertEqual(value["semantic_status"], "protocol_error")

    def test_manifest_formats_are_explicit_and_unknown_schema_is_not_empty_success(self):
        new = module.inspect_payload("manifest", json.dumps({"files": [{"url": "https://example.org", "meta": {}}], "date": "2026-10-14"}).encode(), "binary/octet-stream")
        self.assertEqual(new["manifest_layout"], "files")
        self.assertEqual(new["files"], 1)
        old = module.inspect_payload("manifest", b'{"entries":[]}', "application/json")
        self.assertEqual(old["semantic_status"], "valid_manifest")
        unknown = module.inspect_payload("manifest", b'{"unexpected":[]}', "application/json")
        self.assertEqual(unknown["semantic_status"], "unconfirmed_manifest_schema")
        self.assertIsNone(unknown["files"])

    def test_citation_zero_is_observed_but_missing_negative_and_boolean_are_not(self):
        rows = [{"id": "a", "cited_by_count": 0}, {"id": "b"}, {"id": "c", "cited_by_count": False}, {"id": "d", "cited_by_count": -1}]
        value = module.inspect_payload("openalex_list", json.dumps({"results": rows}).encode(), "application/json")
        self.assertEqual(value["citation_count_present"], 1)

    def test_gzip_xml_prefix_is_bounded_and_not_full_archive_validation(self):
        body = gzip.compress(b'<?xml version="1.0"?><dblp>' + b'x' * 200000)
        value = module.inspect_payload("gzip_prefix", body, "application/x-gzip")
        self.assertEqual(value["semantic_status"], "gzip_xml_prefix")
        self.assertLessEqual(value["decompressed_prefix_bytes"], 65536)
