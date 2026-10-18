"""将Spark处理结果作为查询投影；原始数据与分析主产物仍保存在HDFS。"""
import json
from contextlib import contextmanager
import sqlite3
from pathlib import Path

from .io import spark_path


@contextmanager
def connect(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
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
    try:
        with connection:
            yield connection
    finally:
        connection.close()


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
                values = [paper.get(key) for key in [
                    "paper_id", "title", "year", "publication_date", "doi", "authors",
                    "venue", "abstract", "topic", "source_record_id"]]
                values[5] = json.dumps(values[5] or [], ensure_ascii=False)
                database.execute("""
                    INSERT INTO papers VALUES(?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(paper_id) DO UPDATE SET
                    title=excluded.title, year=excluded.year, publication_date=excluded.publication_date,
                    doi=excluded.doi, authors=excluded.authors, venue=excluded.venue,
                    abstract=excluded.abstract, topic=excluded.topic, source_record_id=excluded.source_record_id
                """, values)
                count += 1
            report = json.loads(Path(report_path).read_text())
            database.execute("INSERT OR REPLACE INTO metadata VALUES(?,?)", ("report", json.dumps(report)))
        return count
    finally:
        spark.stop()
