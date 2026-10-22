"""迁移基线：配置优先级、不同集群地址和清理范围均在临时环境验证。"""

import os
import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from papertrail.runtime import (
    hdfs_executable,
    hdfs_path,
    hdfs_relative_parts,
    hdfs_root,
    project_root,
)


class RuntimeTests(unittest.TestCase):
    def test_project_location_is_independent_of_current_directory_and_can_be_overridden(
        self,
    ):
        with tempfile.TemporaryDirectory(
            prefix="papertrail other location "
        ) as temporary:
            with patch.dict(os.environ, {}, clear=True):
                with patch("papertrail.runtime.Path.cwd", return_value=Path(temporary)):
                    self.assertEqual(
                        project_root(), Path(__file__).resolve().parents[1]
                    )
            with patch.dict(
                os.environ, {"PAPERTRAIL_PROJECT_ROOT": temporary}, clear=True
            ):
                self.assertEqual(project_root(), Path(temporary).resolve())
            with patch.dict(
                os.environ,
                {"PAPERTRAIL_PROJECT_ROOT": temporary + "/missing"},
                clear=True,
            ):
                with self.assertRaisesRegex(ValueError, "项目目录不存在"):
                    project_root()

    def test_hdfs_command_uses_explicit_installation_then_path(self):
        with patch.dict(os.environ, {"HADOOP_HOME": "/tools/hadoop"}, clear=True):
            with patch("papertrail.runtime.shutil.which") as which:
                self.assertEqual(hdfs_executable(), "/tools/hadoop/bin/hdfs")
                which.assert_not_called()
        with patch.dict(os.environ, {}, clear=True):
            with patch(
                "papertrail.runtime.shutil.which", return_value="/usr/local/bin/hdfs"
            ):
                self.assertEqual(hdfs_executable(), "/usr/local/bin/hdfs")
            with patch("papertrail.runtime.shutil.which", return_value=None):
                with self.assertRaisesRegex(RuntimeError, "未找到HDFS"):
                    hdfs_executable()

    def test_default_hdfs_user_is_detected_and_home_config_is_read(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            config = home / "etc/hadoop"
            config.mkdir(parents=True)
            (config / "core-site.xml").write_text(
                "<configuration><property><name>fs.defaultFS</name><value>hdfs://analysis-host:8020</value></property></configuration>"
            )
            with patch.dict(os.environ, {"HADOOP_HOME": str(home)}, clear=True):
                with patch(
                    "papertrail.runtime.getpass.getuser", return_value="new-mac-user"
                ):
                    self.assertEqual(
                        hdfs_path("pilot", "batch"),
                        "hdfs://analysis-host:8020/user/new-mac-user/papertrail/pilot/batch",
                    )
        with patch.dict(os.environ, {}, clear=True):
            with patch(
                "papertrail.runtime.getpass.getuser", return_value="another-user"
            ):
                self.assertEqual(
                    hdfs_root(), "hdfs://localhost:9000/user/another-user/papertrail"
                )

    def test_configuration_priorities_and_nameservice_are_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "core-site.xml").write_text(
                "<configuration><property><name>fs.defaultFS</name><value>hdfs://research-cluster</value></property></configuration>"
            )
            with patch.dict(
                os.environ,
                {"HADOOP_CONF_DIR": temporary, "HADOOP_HOME": "/ignored"},
                clear=True,
            ):
                with patch(
                    "papertrail.runtime.getpass.getuser", return_value="researcher"
                ):
                    self.assertEqual(
                        hdfs_root(),
                        "hdfs://research-cluster/user/researcher/papertrail",
                    )
            with patch.dict(
                os.environ,
                {
                    "PAPERTRAIL_HDFS_ROOT": "hdfs://external:9001/projects/team/",
                    "HADOOP_CONF_DIR": "/missing",
                },
                clear=True,
            ):
                self.assertEqual(hdfs_root(), "hdfs://external:9001/projects/team")

    def test_bad_or_non_hdfs_configuration_does_not_silently_use_local_cluster(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            with patch.dict(os.environ, {"HADOOP_CONF_DIR": temporary}, clear=True):
                with self.assertRaisesRegex(ValueError, "core-site.xml"):
                    hdfs_root()
                for xml in (
                    "not XML",
                    "<configuration><property><name>fs.defaultFS</name><value>file:///</value></property></configuration>",
                ):
                    (directory / "core-site.xml").write_text(xml)
                    with self.assertRaises(ValueError):
                        hdfs_root()

    def test_hdfs_root_and_suffix_reject_ambiguous_or_escaping_paths(self):
        for root in (
            "file:///tmp/data",
            "hdfs://host/",
            "hdfs://host/path/../other",
            "hdfs://host/path?x=1",
            "hdfs://user@host/path",
            "hdfs://host:bad/path",
            "hdfs://host/path%2Fescape",
            "hdfs://host/path\\escape",
            "hdfs://host/path\n",
        ):
            with (
                self.subTest(root=root),
                patch.dict(os.environ, {"PAPERTRAIL_HDFS_ROOT": root}, clear=True),
            ):
                with self.assertRaises(ValueError):
                    hdfs_root()
        with patch.dict(
            os.environ, {"PAPERTRAIL_HDFS_ROOT": "hdfs://host/project"}, clear=True
        ):
            for suffix in (
                "../other",
                "/absolute",
                "",
                "pilot//batch",
                "pilot/./batch",
                "pilot/%2e%2e",
                "pilot?name=bad",
                "pilot#bad",
                "pilot\\batch",
            ):
                with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                    hdfs_path(suffix)
            self.assertEqual(
                hdfs_path("pilot", "batch/processed"),
                "hdfs://host/project/pilot/batch/processed",
            )

    def test_project_boundary_is_not_a_string_prefix(self):
        with patch.dict(
            os.environ, {"PAPERTRAIL_HDFS_ROOT": "hdfs://host/project"}, clear=True
        ):
            self.assertEqual(
                hdfs_relative_parts("hdfs://host/project/pilot/batch"),
                ("pilot", "batch"),
            )
            for target in (
                "hdfs://host/project",
                "hdfs://host/project-other/pilot/batch",
                "hdfs://other/project/pilot/batch",
                "hdfs://host/project/pilot/../raw",
            ):
                with self.subTest(target=target), self.assertRaises(ValueError):
                    hdfs_relative_parts(target)

    def test_discard_allows_only_current_pilot_batch_calculation_outputs(self):
        from papertrail.ingest.pilot import discard_uncommitted

        with patch.dict(
            os.environ,
            {
                "PAPERTRAIL_HDFS_ROOT": "hdfs://other:8020/team/project",
                "HADOOP_HOME": "/tools/hadoop",
            },
            clear=True,
        ):
            with patch(
                "papertrail.ingest.pilot.subprocess.run",
                return_value=CompletedProcess([], 1),
            ) as runner:
                discard_uncommitted(
                    hdfs_path("pilot", "current", "processed"), "current"
                )
                runner.assert_called_once()
                self.assertIn("-test", runner.call_args.args[0])
            with patch("papertrail.ingest.pilot.subprocess.run") as runner:
                for target in (
                    hdfs_path("pilot", "old", "processed"),
                    hdfs_path("pilot", "current", "raw"),
                    hdfs_path("admin", "current", "processed"),
                    hdfs_path("pilot", "current"),
                    hdfs_path("pilot", "current", "processed") + "/",
                    "hdfs://other:8020/team/project-spoof/pilot/current/processed",
                ):
                    with self.subTest(target=target), self.assertRaises(ValueError):
                        discard_uncommitted(target, "current")
                runner.assert_not_called()

    def test_upload_rejects_outside_project_before_any_hdfs_operation(self):
        from papertrail.ingest.workflow import upload

        with patch.dict(
            os.environ, {"PAPERTRAIL_HDFS_ROOT": "hdfs://host/project"}, clear=True
        ):
            with patch("papertrail.ingest.workflow.subprocess.run") as runner:
                with self.assertRaises(ValueError):
                    upload("unused-directory", "hdfs://host/other/batch")
                runner.assert_not_called()

    def test_remote_cluster_probe_does_not_start_local_services(self):
        from papertrail.ingest.pilot import ensure_hdfs

        with patch.dict(
            os.environ,
            {
                "PAPERTRAIL_HDFS_ROOT": "hdfs://remote:8020/project",
                "HADOOP_HOME": "/tools/hadoop",
            },
            clear=True,
        ):
            with patch(
                "papertrail.ingest.pilot.subprocess.run",
                return_value=CompletedProcess([], 1),
            ) as runner:
                with self.assertRaisesRegex(RuntimeError, "不启动远程集群"):
                    ensure_hdfs()
                self.assertEqual(runner.call_count, 1)
                self.assertEqual(runner.call_args.args[0][-1], "hdfs://remote:8020/")


if __name__ == "__main__":
    unittest.main()
