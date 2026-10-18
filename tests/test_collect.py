"""覆盖采集重放、来源映射和凭据边界；不依赖外部接口。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from papertrail.collect import collect, normalize, request_page
from papertrail.text import clean_abstract


class CollectorTests(unittest.TestCase):
    def test_abstract_reconstruction_does_not_invent_versions(self):
        work = {"id": "https://openalex.org/W1", "title": "Example",
                "abstract_inverted_index": {"learning": [1], "Machine": [0, 2]}}
        result = normalize(work, "batch", "2026-10-18")
        self.assertEqual(result["abstract"], "Machine learning Machine")
        self.assertNotIn("paper_version_id", result)
        self.assertEqual(result["source_record_id"], work["id"])

    def test_placeholder_is_missing_but_real_sentence_is_preserved(self):
        self.assertIsNone(clean_abstract(" No description provided. "))
        self.assertEqual(clean_abstract("No abstract available for previous work; our study fills this gap."),
                         "No abstract available for previous work; our study fills this gap.")

    @patch.dict("os.environ", {}, clear=True)
    def test_resume_uses_cached_page_without_network_and_without_duplicates(self):
        response = {"meta": {"count": 2}, "results": [
            {"id": "https://openalex.org/W1", "title": "A"},
            {"id": "https://openalex.org/W2", "title": "B"}]}
        with tempfile.TemporaryDirectory() as directory:
            with patch("papertrail.collect.request_page", return_value=response) as network, patch("papertrail.collect.time.sleep"):
                batch = collect(directory, limit=2, cutoff="2026-10-18")
                collect(directory, limit=2, cutoff="2026-10-18")
                self.assertEqual(network.call_count, 1)
            self.assertEqual(len((batch / "records.jsonl").read_text().splitlines()), 2)
            self.assertEqual(json.loads((batch / "manifest.json").read_text())["status"], "complete")

    @patch.dict("os.environ", {}, clear=True)
    def test_anonymous_bulk_requires_key(self):
        with self.assertRaisesRegex(ValueError, "OPENALEX_API_KEY"):
            collect("unused", limit=101)

    def test_key_is_header_only(self):
        class Response:
            headers = {"Content-Type": "application/json"}
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self): return b'{"results": []}'
        with patch("papertrail.collect.urlopen", return_value=Response()) as network:
            request_page({"search": "learning"}, "secret-for-test")
        request = network.call_args.args[0]
        self.assertNotIn("secret-for-test", request.full_url)
        self.assertEqual(request.get_header("Authorization"), "Bearer secret-for-test")
