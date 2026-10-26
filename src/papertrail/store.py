"""将Spark处理结果作为查询投影；原始数据与分析主产物仍保存在HDFS。"""

import json
from contextlib import contextmanager
import sqlite3
from pathlib import Path
import threading
import time

# 只保护短暂的首次建表；运行中的网络、PDF处理不持有此锁。
_setup_lock = threading.RLock()
_initialized = set()

from .io import spark_path


@contextmanager
def connect(path):
    """本机SQLite连接：WAL允许读取和提交并行，短写入最多等10秒。

    不重放包含文件/网络副作用的整个业务过程。核心表仅在首次打开该文件时建立；
    各模块仍负责自己的迁移。WAL数据库须用SQLite backup API备份，不能运行中只复制db。
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=10000")
        stat = path.stat()
        identity = (str(path.resolve()), stat.st_dev, stat.st_ino)
        with _setup_lock:
            if identity not in _initialized:
                # 在任何业务事务之前设置；稳定连接不反复申请journal模式切换。
                if connection.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
                    connection.execute("PRAGMA journal_mode=WAL")
                connection.executescript("""
                    CREATE TABLE IF NOT EXISTS papers(
                        paper_id TEXT PRIMARY KEY, title TEXT NOT NULL, year INTEGER,
                        publication_date TEXT, doi TEXT, authors TEXT NOT NULL, venue TEXT,
                        abstract TEXT, topic TEXT, source_record_id TEXT NOT NULL);
                    CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                    CREATE TABLE IF NOT EXISTS collections(
                        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, created_at TEXT NOT NULL);
                    CREATE TABLE IF NOT EXISTS collection_items(
                        collection_id INTEGER NOT NULL REFERENCES collections(id),
                        paper_id TEXT NOT NULL REFERENCES papers(paper_id), added_at TEXT NOT NULL,
                        PRIMARY KEY(collection_id,paper_id));
                """)
                _initialized.add(identity)
        with connection:
            yield connection
    finally:
        connection.close()


def locked(error):
    """只识别可恢复的SQLite竞争，不把磁盘/SQL错误当作临时忙。"""
    code = getattr(error, "sqlite_errorcode", 0) & 255
    return code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or str(error) in (
        "database is locked",
        "database table is locked",
    )


def write_retry(path, operation, attempts=3):
    """重试短数据库事务；operation只做SQL，不得请求网络或改动文件。

    BEGIN IMMEDIATE在读取前取得写槽，避免读快照升级成写事务时立即失败。
    每次异常先回滚并关闭连接，只对明确的锁竞争做有限重试。
    """
    for attempt in range(attempts):
        try:
            with connect(path) as db:
                db.execute("BEGIN IMMEDIATE")
                return operation(db)
        except sqlite3.OperationalError as error:
            if not locked(error) or attempt == attempts - 1:
                raise
            time.sleep(0.05 * (2**attempt))


def load_projection(parquet_path, database_path, report_path):
    from pyspark.sql import SparkSession

    spark = SparkSession.builder.appName("PaperTrail-QueryProjection").getOrCreate()
    spark.sparkContext.setLogLevel("WARN")
    count = 0
    try:
        with connect(database_path) as database:
            # 逐行流式写入，避免toPandas/collect将整个论文集放入驱动内存。
            # 只更新已有论文元数据，不替换整张表，以保留论文集外键与用户选择。
            for row in spark.read.parquet(spark_path(parquet_path)).toLocalIterator():
                paper = row.asDict()
                from .paper_repository import merge_source
                from datetime import datetime, timezone

                merge_source(
                    database,
                    {
                        **paper,
                        "source": paper.get("source") or "projection",
                        "collected_at": paper.get("collected_at")
                        or datetime.now(timezone.utc).isoformat(),
                        "batch_id": paper.get("batch_id") or "legacy-projection",
                    },
                )
                count += 1
            report = json.loads(Path(report_path).read_text())
            database.execute(
                "INSERT OR REPLACE INTO metadata VALUES(?,?)",
                ("report", json.dumps(report)),
            )
        return count
    finally:
        spark.stop()
