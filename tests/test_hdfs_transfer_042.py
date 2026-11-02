"""特殊路径使用流输入，失败不发布，普通目录不牺牲批量效率。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from papertrail.hdfs_transfer import upload_archive


class ArchiveTransferTests(unittest.TestCase):
    def test_unicode_space_uses_stdin_and_failure_does_not_publish(self):
        with tempfile.TemporaryDirectory(prefix="pt042-中文 归档-") as folder:
            root = Path(folder)
            (root / "manifest.json").write_text(json.dumps({"sha256": "a" * 64}))
            (root / "records.jsonl").write_text("sample")
            with (
                patch("papertrail.hdfs_transfer.validate_remote"),
                patch("papertrail.hdfs_transfer.exists", return_value=False),
                patch("papertrail.hdfs_transfer.run_hdfs") as remote,
                patch("papertrail.hdfs_transfer.hdfs_executable", return_value="hdfs"),
                patch(
                    "papertrail.hdfs_transfer.subprocess.run",
                    return_value=SimpleNamespace(returncode=0),
                ) as run,
            ):
                upload_archive(root, "hdfs://fixture/archive")
                self.assertEqual(run.call_count, 2)
                self.assertTrue(
                    all(call.args[0][3] == "-" for call in run.call_args_list)
                )
                remote.assert_any_call(
                    "-mv", "hdfs://fixture/archive.uploading", "hdfs://fixture/archive"
                )
                run.return_value = SimpleNamespace(returncode=1)
                remote.reset_mock()
                with self.assertRaises(RuntimeError):
                    upload_archive(root, "hdfs://fixture/archive")
                self.assertFalse(
                    any(call.args[0] == "-mv" for call in remote.call_args_list)
                )

    def test_ascii_uses_existing_bulk_upload(self):
        with (
            patch("papertrail.hdfs_transfer.validate_remote"),
            patch("papertrail.ingest.workflow.upload") as bulk,
        ):
            upload_archive("/tmp/ordinary-archive", "hdfs://fixture/archive")
            bulk.assert_called_once()
