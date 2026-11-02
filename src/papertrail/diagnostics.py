"""可迁移环境诊断：默认检查环境与临时可写性，不修改业务数据；显式--spark执行一个小型Spark/HDFS往返。"""

import argparse
import importlib
import importlib.metadata
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from .runtime import project_root, hdfs_root, hdfs_executable, hdfs_path


def check(full=False, spark=False):
    """返回白名单诊断项，不打印API Key、账户密码或整个环境变量。"""
    results = []

    def add(name, status, message):
        results.append({"name": name, "status": status, "message": message})

    # 验证Python实际链接的SQLite能力，不能只检查系统sqlite3命令版本。
    import sqlite3
    from contextlib import closing

    try:
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE VIRTUAL TABLE probe USING fts5(text)")
        add("SQLite FTS5", "ok", sqlite3.sqlite_version + "；持久检索索引可用")
    except sqlite3.OperationalError:
        add("SQLite FTS5", "error", "当前Python未提供FTS5，请安装支持FTS5的Python并重建项目虚拟环境")
    root = project_root()
    add(
        "Python",
        "ok" if (3, 10) <= sys.version_info[:2] < (3, 13) else "error",
        platform.python_version(),
    )
    add("项目目录", "ok" if (root / "config").is_dir() else "error", str(root))
    requirements = root / "requirements.txt"
    if requirements.is_file():
        for line in requirements.read_text().splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            name, expected = line.split("==", 1)
            try:
                actual = importlib.metadata.version(name)
                module = {
                    "lxml": "lxml.etree",
                    "cryptography": "cryptography.fernet",
                }.get(name, name)
                importlib.import_module(module)
                add(
                    name,
                    "ok" if actual == expected else "error",
                    actual + "；要求" + expected,
                )
            except (importlib.metadata.PackageNotFoundError, ImportError, OSError):
                add(name, "error", "尚未安装；运行bash scripts/bootstrap.sh")
    else:
        add("依赖清单", "error", "项目根目录缺少requirements.txt")
    try:
        with tempfile.TemporaryDirectory(
            prefix="papertrail-check-", dir=root
        ) as temporary:
            (Path(temporary) / "写入检查.txt").write_text("ok")
        add("目录可写", "ok", "可创建临时文件，检查后已清理")
    except OSError:
        add("目录可写", "error", "项目目录不可写，请将项目放入当前用户有权限的目录")
    java = (
        str(Path(os.environ["JAVA_HOME"]) / "bin/java")
        if os.environ.get("JAVA_HOME")
        else shutil.which("java")
    )
    try:
        reply = (
            subprocess.run(
                [java, "-version"], capture_output=True, text=True, timeout=15
            )
            if java
            else None
        )
        version = (reply.stderr or reply.stdout) if reply else ""
        match = re.search(r'version "(\d+)', version)
        supported = bool(
            reply and reply.returncode == 0 and match and int(match[1]) in (11, 17)
        )
        add(
            "Java",
            "ok" if supported else ("error" if full or spark else "warning"),
            (
                version.splitlines()[0]
                if supported
                else "数据链路需要JDK11或17；可配置PAPERTRAIL_JAVA_HOME"
            ),
        )
    except (OSError, subprocess.TimeoutExpired):
        add("Java", "error" if full or spark else "warning", "Java不可执行或检查超时")
    hdfs = None
    if full or spark:
        try:
            hdfs = hdfs_executable()
            uri = hdfs_root()
            from urllib.parse import urlsplit

            cluster = urlsplit(uri)
            reply = subprocess.run(
                [
                    str(hdfs),
                    "dfs",
                    "-test",
                    "-d",
                    cluster.scheme + "://" + cluster.netloc + "/",
                ],
                capture_output=True,
                timeout=20,
            )
            add(
                "HDFS",
                "ok" if reply.returncode == 0 else "error",
                (
                    uri
                    if reply.returncode == 0
                    else "HDFS不可访问；检查集群、HADOOP_CONF_DIR和PAPERTRAIL_HDFS_ROOT"
                ),
            )
        except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired):
            add("HDFS", "error", "未找到可用HDFS配置或命令；请配置HADOOP_HOME或PATH")
    else:
        add("HDFS", "info", "未做连接检查；数据链路运行前执行--full")
    node = os.environ.get("PAPERTRAIL_NODE") or shutil.which("node")
    add(
        "前端测试Node",
        "ok" if node and Path(node).is_file() else "info",
        (
            "已找到"
            if node and Path(node).is_file()
            else "可选；仅前端测试需要，通过PATH或PAPERTRAIL_NODE指定"
        ),
    )
    if spark:
        if any(item["status"] == "error" for item in results):
            add("Spark/HDFS往返", "error", "先修复上面的环境错误，本次未启动Spark")
        else:
            # 只清理本次随机目录；不触碰论文、旧批次或NameNode元数据。
            destination = hdfs_path("diagnostics", uuid.uuid4().hex)
            session = None
            try:
                from pyspark.sql import SparkSession

                session = SparkSession.builder.appName(
                    "PaperTrail-Portability"
                ).getOrCreate()
                session.sparkContext.setLogLevel("WARN")
                session.range(3).write.mode("errorifexists").parquet(destination)
                total = session.read.parquet(destination).groupBy().sum("id").first()[0]
                if total != 3:
                    raise ValueError("数据往返校验不一致")
                add("Spark/HDFS往返", "ok", "真实写入并读取3条测试记录，求和为3")
            except Exception as error:
                add(
                    "Spark/HDFS往返",
                    "error",
                    "检查未通过（"
                    + type(error).__name__
                    + "），请检查Java和Hadoop配置",
                )
            finally:
                if session:
                    try:
                        session.stop()
                    except Exception:
                        add(
                            "Spark关闭",
                            "warning",
                            "Spark关闭异常，仍继续清理本次诊断目录",
                        )
                try:
                    reply = subprocess.run(
                        [str(hdfs), "dfs", "-rm", "-r", "-f", destination],
                        capture_output=True,
                        timeout=30,
                    )
                    if reply.returncode:
                        add(
                            "诊断临时数据",
                            "warning",
                            "本轮临时目录清理失败，请检查HDFS：" + destination,
                        )
                except (OSError, subprocess.TimeoutExpired):
                    add(
                        "诊断临时数据",
                        "warning",
                        "本轮临时目录清理失败：" + destination,
                    )
    return {
        "platform": platform.system() + "/" + platform.machine(),
        "checks": results,
        "ok": not any(item["status"] == "error" for item in results),
    }


def main():
    parser = argparse.ArgumentParser(
        description="PaperTrail环境检查，不会格式化或自动启动Hadoop"
    )
    parser.add_argument("--full", action="store_true", help="检查数据链路的Java和HDFS")
    parser.add_argument(
        "--spark",
        action="store_true",
        help="真实Spark/HDFS小样本往返，随后清理临时目录",
    )
    parser.add_argument("--json", action="store_true", help="输出不含凭据的结构化结果")
    args = parser.parse_args()
    report = check(args.full, args.spark)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("PaperTrail环境检查：" + report["platform"])
        for item in report["checks"]:
            print("[" + item["status"] + "] " + item["name"] + "：" + item["message"])
    raise SystemExit(0 if report["ok"] else 1)


if __name__ == "__main__":
    main()
