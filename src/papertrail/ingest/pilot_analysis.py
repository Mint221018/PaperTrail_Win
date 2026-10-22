"""Spark验证参考文献关系；将全文清单、引用边和论文身份关联到查询库。"""
import json
from pathlib import Path

from ..io import spark_path
from ..store import connect


def relations(processed, destination, documents_path=None, fulltexts_path=None):
    """生成有方向的参考文献边；目标未在300篇样本内时保留外部来源ID，不编造论文。"""
    from pyspark.sql import SparkSession, functions as F
    spark = SparkSession.builder.appName("PaperTrail-Pilot-References").getOrCreate()
    spark.sparkContext.setLogLevel("WARN")
    try:
        records = spark.read.parquet(processed + "/source_records")
        identities = records.select("source_record_id", "paper_id").distinct()
        targets = identities.select(F.col("source_record_id").alias("target_source_id"), F.col("paper_id").alias("target_paper_id"))
        edges = (records.select(F.col("paper_id").alias("source_paper_id"),
                    F.explode("references").alias("target_source_id"), F.col("collected_at").alias("observed_at"))
                 .dropDuplicates(["source_paper_id", "target_source_id"])
                 .join(targets, "target_source_id", "left").cache())
        edges.write.mode("errorifexists").parquet(spark_path(destination))
        result = {"reference_edges": edges.count(), "internal_edges": edges.filter("target_paper_id IS NOT NULL").count(),
                  "meaning": "source引用target；外部目标仅保留OpenAlex标识；被引次数不是反向引用者清单"}
        if documents_path:
            # 将真实提取文本读入Spark形成后续检索/主题算法可使用的Parquet，不只保存下载链接。
            texts = (spark.read.text(documents_path + "/*.txt", wholetext=True)
                     .withColumn("file_name", F.regexp_extract(F.input_file_name(), r"([^/]+)\.txt$", 1))
                     .withColumnRenamed("value", "text").withColumn("characters", F.length("text")).cache())
            texts.write.mode("errorifexists").parquet(fulltexts_path or processed + "/fulltexts")
            result["fulltext_documents"] = texts.count()
            result["fulltext_characters"] = texts.agg(F.sum("characters")).first()[0]
        return result
    finally:
        spark.stop()


def publish(processed, edges_path, assets, database_path, report, batch_id):
    """事务更新专用试点查询库，保留用户集合和历史论文；整批失败回滚。

    原型原有数据库不参与更新；缺少全文和版本使用明确状态，绝不将空文件作为成功。
    """
    from pyspark.sql import SparkSession
    spark = SparkSession.builder.appName("PaperTrail-Pilot-Publish").getOrCreate()
    spark.sparkContext.setLogLevel("WARN")
    try:
        papers = spark.read.parquet(processed + "/papers")
        identities = {row["source_record_id"]: row["paper_id"] for row in spark.read.parquet(processed + "/source_records").select("source_record_id", "paper_id").toLocalIterator()}
        with connect(database_path) as db:
            existing = {row[1] for row in db.execute("PRAGMA table_info(papers)")}
            for column, kind in (("cited_by_count", "INTEGER"), ("citation_observed_at", "TEXT")):
                if column not in existing:
                    db.execute("ALTER TABLE papers ADD COLUMN " + column + " " + kind)
            # DDL单条执行，避免executescript隐式提交打断下面的整批业务事务。
            for statement in (
                "CREATE TABLE IF NOT EXISTS paper_assets(paper_id TEXT PRIMARY KEY REFERENCES papers(paper_id), status TEXT NOT NULL, pdf_url TEXT, version TEXT, sha256 TEXT, pdf_path TEXT, text_path TEXT, pages INTEGER, text_characters INTEGER, reason TEXT, observed_at TEXT)",
                "CREATE TABLE IF NOT EXISTS paper_references(source_paper_id TEXT NOT NULL REFERENCES papers(paper_id), target_source_id TEXT NOT NULL, target_paper_id TEXT, observed_at TEXT, PRIMARY KEY(source_paper_id,target_source_id))",
                "CREATE TABLE IF NOT EXISTS batch_papers(batch_id TEXT NOT NULL, paper_id TEXT NOT NULL REFERENCES papers(paper_id), PRIMARY KEY(batch_id,paper_id))",
                "CREATE INDEX IF NOT EXISTS idx_papers_topic ON papers(topic)",
            ):
                db.execute(statement)
            columns = ["paper_id", "title", "year", "publication_date", "doi", "authors", "venue", "abstract", "topic", "source_record_id", "cited_by_count", "citation_observed_at"]
            updates = ",".join(name + "=excluded." + name for name in columns[1:])
            for item in papers.toLocalIterator():
                row = item.asDict()
                values = [row.get(name) for name in columns]
                values[5] = json.dumps(values[5] or [], ensure_ascii=False)
                db.execute("INSERT INTO papers(" + ",".join(columns) + ") VALUES(" + ",".join("?" for _ in columns) + ") ON CONFLICT(paper_id) DO UPDATE SET " + updates, values)
                db.execute("INSERT OR IGNORE INTO batch_papers VALUES(?,?)", (batch_id, row["paper_id"]))
                db.execute("DELETE FROM paper_references WHERE source_paper_id=?", (row["paper_id"],))
            for item in spark.read.parquet(edges_path).toLocalIterator():
                row = item.asDict()
                db.execute("INSERT INTO paper_references VALUES(?,?,?,?)", [row.get(name) for name in ("source_paper_id", "target_source_id", "target_paper_id", "observed_at")])
            for asset in assets:
                identity = identities.get(asset["source_record_id"])
                if identity:
                    values = [identity] + [asset.get(name) for name in ("status", "pdf_url", "version", "sha256", "pdf_path", "text_path", "pages", "text_characters", "reason", "observed_at")]
                    db.execute("INSERT OR REPLACE INTO paper_assets VALUES(?,?,?,?,?,?,?,?,?,?,?)", values)
            db.execute("INSERT OR REPLACE INTO metadata VALUES('report',?)", (json.dumps(report, ensure_ascii=False),))
            db.execute("INSERT OR REPLACE INTO metadata VALUES(?,?)", ("batch:" + batch_id, json.dumps(report, ensure_ascii=False)))
        return len(set(identities.values()))
    finally:
        spark.stop()
