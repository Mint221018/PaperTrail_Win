"""多源批量处理与独立发布：原始来源、统一论文及查询投影分别保存。"""

import json
import time
from pathlib import Path
from ..io import spark_path, write_json
from ..schemas import source_schema
from ..store import connect


def process(
    inputs,
    output,
    report_path,
    catalog_path,
    cutoff="2026-10-22",
    scope="人工智能场所目录候选；补全为分年有限样本，不代表全量主题或热度分析",
):
    """用Spark处理HDFS来源，保留年份精度、缺失字段与来源映射；不覆盖历史目录。"""
    from pyspark.sql import SparkSession, Window, functions as F

    catalog = json.loads(Path(catalog_path).read_text())
    started = time.monotonic()
    spark = (
        SparkSession.builder.appName("PaperTrail-Multisource-002")
        .config("spark.sql.shuffle.partitions", "8")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("WARN")
    try:
        raw = (
            spark.read.schema(source_schema())
            .json([spark_path(p) for p in inputs])
            .cache()
        )
        bad = (
            F.col("_corrupt_record").isNotNull()
            | F.col("source_record_id").isNull()
            | F.col("title").isNull()
            | (F.length(F.trim("title")) == 0)
            | F.col("year").isNull()
            | (F.col("year") < 2020)
            | (F.col("year") > int(cutoff[:4]))
        )
        # DBLP只给年份时不虚构月日；来源提供日精度时才检查截止日期。
        date = F.to_date("publication_date")
        bad = F.coalesce(bad, F.lit(True)) | (
            F.col("publication_date").isNotNull()
            & (date.isNull() | (date > F.lit(cutoff)) | (F.year(date) != F.col("year")))
        )
        valid = raw.filter(~bad).drop("_corrupt_record")
        from ..text import usable_abstract
        valid = valid.withColumn("abstract", usable_abstract(F.col("abstract"), F.col("title")))
        clean = valid.withColumn(
            "doi",
            F.lower(
                F.regexp_replace(
                    F.trim("doi"), r"(?i)^https?://(dx\.)?doi\.org/|^doi:\s*", ""
                )
            ),
        )
        clean = clean.withColumn(
            "doi", F.when(F.col("doi").rlike(r"^10\.\d{4,9}/\S+$"), F.col("doi"))
        )
        identity = F.when(
            F.col("doi").isNotNull(), F.concat(F.lit("doi:"), F.col("doi"))
        ).otherwise(F.concat_ws(":", "source", "source_record_id"))
        clean = clean.withColumn("paper_id", F.sha2(identity, 256)).cache()
        # 同一身份选最完整的来源用于展示，所有原始来源仍单独保存。
        order = Window.partitionBy("paper_id").orderBy(
            F.col("abstract").isNotNull().desc(),
            F.col("publication_date").isNotNull().desc(),
            F.col("collected_at").desc_nulls_last(),
            F.col("source_record_id"),
        )
        selected = (
            clean.withColumn("_row", F.row_number().over(order))
            .filter("_row=1")
            .drop("_row", "catalog_entry_id", "ccf_rank", "ccf_edition")
        )
        mapping = clean.groupBy("paper_id").agg(
            F.collect_set("catalog_entry_id").alias("catalog_ids"),
            F.countDistinct("source").alias("source_count"),
        )
        mapping = mapping.withColumn(
            "catalog_entry_id",
            F.when(F.size("catalog_ids") == 1, F.element_at("catalog_ids", 1)),
        )
        entries = [(e["entry_id"], e["name"], e["rank"]) for e in catalog["entries"]]
        reference = spark.createDataFrame(
            entries, "catalog_entry_id string, catalog_venue string, ccf_rank string"
        )
        papers = (
            selected.join(mapping, "paper_id")
            .join(F.broadcast(reference), "catalog_entry_id", "left")
            .withColumn("venue", F.coalesce("catalog_venue", "venue"))
            .withColumn("topic", F.coalesce("topic", F.lit("未分类")))
            .withColumn("ccf_edition", F.lit(catalog["edition"]))
            .withColumn(
                "citation_observed_at",
                F.when(F.col("cited_by_count").isNotNull(), F.col("collected_at")),
            )
            .withColumn(
                "date_precision",
                F.when(F.col("date_precision") == "unverified", F.lit("unverified"))
                .when(F.col("publication_date").isNotNull(), F.lit("day"))
                .otherwise(F.lit("year")),
            )
            .withColumn(
                "date_pending",
                (F.col("year") == int(cutoff[:4])) & F.col("publication_date").isNull(),
            )
            .cache()
        )
        output = spark_path(output)
        papers.write.mode("errorifexists").partitionBy("year").parquet(
            output + "/papers"
        )
        clean.write.mode("errorifexists").parquet(output + "/source_records")
        raw.filter(bad).write.mode("errorifexists").json(output + "/rejected")
        counts = (
            papers.agg(
                F.count("*").alias("papers"),
                F.sum((F.col("source_count") > 1).cast("long")).alias("linked"),
                F.sum(F.col("abstract").isNotNull().cast("long")).alias(
                    "with_abstract"
                ),
                F.sum(F.col("cited_by_count").isNotNull().cast("long")).alias(
                    "with_citations"
                ),
                F.sum(F.col("date_pending").cast("long")).alias(
                    "current_year_date_pending"
                ),
            )
            .first()
            .asDict()
        )
        report = {
            "input_records": raw.count(),
            "accepted_records": clean.count(),
            "rejected_records": raw.filter(bad).count(),
            **counts,
            "year_counts": [
                r.asDict()
                for r in papers.groupBy("year").count().orderBy("year").collect()
            ],
            "rank_counts": [
                r.asDict() for r in papers.groupBy("ccf_rank").count().collect()
            ],
            "cutoff": cutoff,
            "elapsed_seconds": round(time.monotonic() - started, 3),
            "spark_version": spark.version,
            "master": spark.sparkContext.master,
            "output": output,
            "scope": scope,
        }
        write_json(Path(report_path), report)
        return report
    finally:
        spark.stop()


def publish(parquet, database_path, report_path):
    """只创建新的查询数据库；流式发布，失败删除本次未完成文件，已有数据库绝不覆盖。"""
    from pyspark.sql import SparkSession

    path = Path(database_path)
    if path.exists():
        raise FileExistsError("独立投影已存在，拒绝覆盖")
    spark = SparkSession.builder.appName("PaperTrail-Publish-002").getOrCreate()
    spark.sparkContext.setLogLevel("WARN")
    try:
        with connect(path) as database:
            database.execute("ALTER TABLE papers ADD COLUMN cited_by_count INTEGER")
            database.execute("ALTER TABLE papers ADD COLUMN citation_observed_at TEXT")
            count = 0
            for item in spark.read.parquet(spark_path(parquet)).toLocalIterator():
                row = item.asDict()
                from ..paper_repository import merge_source
                from datetime import datetime, timezone

                merge_source(
                    database,
                    {
                        **row,
                        "source": row.get("source") or "projection",
                        "batch_id": row.get("batch_id") or "legacy-projection",
                        "collected_at": row.get("collected_at")
                        or datetime.now(timezone.utc).isoformat(),
                    },
                )
                count += 1
            database.execute("CREATE INDEX idx_papers_topic ON papers(topic)")
            database.execute(
                "INSERT INTO metadata VALUES('report',?)",
                (Path(report_path).read_text(),),
            )
        return count
    except Exception:
        if path.exists():
            path.unlink()
        raise
    finally:
        spark.stop()
