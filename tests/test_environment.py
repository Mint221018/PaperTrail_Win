"""当前Mac上的路径迁移与启动契约，不模拟或声称验证WSL。"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class EnvironmentTests(unittest.TestCase):
    def test_launcher_uses_own_directory_and_keeps_explicit_configuration(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "新目录 带空格"
            (root / "scripts").mkdir(parents=True)
            shutil.copyfile(ROOT / "scripts/env.sh", root / "scripts/env.sh")
            jdk = root / "测试 JDK"
            (jdk / "bin").mkdir(parents=True)
            java = jdk / "bin/java"
            java.write_text("#!/bin/sh\necho 'openjdk version \"11.0.0\"' >&2\n")
            java.chmod(0o755)
            (root / ".env").write_text(
                'PYSPARK_SUBMIT_ARGS="--master local[1] --driver-memory 1g pyspark-shell"\n'
            )
            env = {
                **os.environ,
                "PAPERTRAIL_PYTHON": sys.executable,
                "PAPERTRAIL_JAVA_HOME": str(jdk),
                "HADOOP_CONF_DIR": "/custom 配置",
                "HADOOP_HOME": "/custom Hadoop",
            }
            command = [
                "bash",
                "-c",
                'source "$1/scripts/env.sh"; "$PYSPARK_PYTHON" -c \'import os,json;print(json.dumps({k:os.environ.get(k) for k in ("PAPERTRAIL_PROJECT_ROOT","JAVA_HOME","HADOOP_CONF_DIR","PYSPARK_SUBMIT_ARGS")}))\'',
                "test",
                str(root),
            ]
            done = subprocess.run(
                command,
                cwd=temporary,
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            result = json.loads(done.stdout)
            self.assertEqual(result["PAPERTRAIL_PROJECT_ROOT"], str(root.resolve()))
            self.assertEqual(result["JAVA_HOME"], str(jdk))
            self.assertEqual(result["HADOOP_CONF_DIR"], "/custom 配置")
            self.assertIn("local[1]", result["PYSPARK_SUBMIT_ARGS"])

    def test_bootstrap_rebuilds_empty_environment_without_copying_old_venv(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "初始化 样本"
            (root / "scripts").mkdir(parents=True)
            shutil.copyfile(
                ROOT / "scripts/bootstrap.sh", root / "scripts/bootstrap.sh"
            )
            done = subprocess.run(
                [
                    "bash",
                    str(root / "scripts/bootstrap.sh"),
                    "--python",
                    sys.executable,
                    "--skip-install",
                ],
                cwd=temporary,
                capture_output=True,
                text=True,
                timeout=45,
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertTrue((root / ".venv/pyvenv.cfg").is_file())
            prefix = subprocess.check_output(
                [str(root / ".venv/bin/python"), "-c", "import sys; print(sys.prefix)"],
                text=True,
            ).strip()
            self.assertEqual(Path(prefix).resolve(), (root / ".venv").resolve())

    @unittest.skipIf(
        sys.version_info < (3, 11),
        "TOML一致性检查使用Python3.11+标准库；运行基线为3.12",
    )
    def test_direct_dependency_declarations_match_installation_snapshot(self):
        import tomllib

        project = tomllib.loads((ROOT / "pyproject.toml").read_text())
        installed = {
            line.strip()
            for line in (ROOT / "requirements.txt").read_text().splitlines()
            if line.strip() and not line.startswith("#")
        }
        direct = set(project["project"]["dependencies"])
        self.assertTrue(direct.issubset(installed))
        self.assertEqual(installed - direct, {"py4j==0.10.9.9"})

    def test_relocated_source_serves_relative_registered_pdf_and_search(self):
        # 使用当前已安装依赖验证“源码和数据换目录”，并非新Mac安装验收。
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "论文工具 迁移样本"
            root.mkdir()
            shutil.copytree(
                ROOT / "src",
                root / "src",
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            shutil.copytree(ROOT / "config", root / "config")
            program = r"""
import hashlib,json,threading
from pathlib import Path
from http.server import ThreadingHTTPServer
from urllib.request import urlopen
from papertrail.store import connect
from papertrail.server import make_handler
from papertrail.runtime import project_root
root=project_root()
assert root == Path.cwd()
body=b'%PDF-1.7\nregistered migration sample\n'
pdf=root/'data/fulltext/arxiv/sample.pdf';pdf.parent.mkdir(parents=True);pdf.write_bytes(body)
database=root/'data/app/test.db';identity='a'*64
with connect(database) as db:
 db.execute('INSERT INTO papers VALUES(?,?,?,?,?,?,?,?,?,?)',(identity,'Migration sample',2026,None,None,'[]',None,'Abstract','CS','https://openalex.org/W1'))
 db.execute('CREATE TABLE paper_assets(paper_id TEXT PRIMARY KEY,status TEXT,pdf_path TEXT,sha256 TEXT)')
 db.execute('INSERT INTO paper_assets VALUES(?,?,?,?)',(identity,'complete','data/fulltext/arxiv/sample.pdf',hashlib.sha256(body).hexdigest()))
server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(database))
thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
try:
 base='http://127.0.0.1:'+str(server.server_port)
 with urlopen(base+'/api/papers?limit=10') as r:assert json.load(r)['total']==1
 with urlopen(base+'/api/paper-file?id='+identity) as r:assert r.read()==body
 print(json.dumps({'source_relocated':True,'relative_pdf_readable':True,'search_total':1}))
finally:
 server.shutdown();server.server_close();thread.join()
"""
            env = {
                **os.environ,
                "PYTHONPATH": str(root / "src"),
                "PAPERTRAIL_PROJECT_ROOT": str(root),
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            reply = subprocess.run(
                [sys.executable, "-c", program],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(reply.returncode, 0, reply.stderr)
            self.assertTrue(json.loads(reply.stdout)["relative_pdf_readable"])

    def test_missing_hdfs_is_a_diagnostic_error_instead_of_unhandled_exception(self):
        from papertrail import diagnostics

        with patch(
            "papertrail.diagnostics.hdfs_executable",
            side_effect=RuntimeError("未找到命令"),
        ):
            report = diagnostics.check(full=True)
        self.assertFalse(report["ok"])
        self.assertEqual(
            next(r for r in report["checks"] if r["name"] == "HDFS")["status"], "error"
        )
