"""HDFS→SparkSQL清洗→Parquet与趋势结果；不把全部论文collect回驱动端。"""
import json
import time
from datetime import date
from pathlib import Path

from .io import write_json, spark_path


def run_pipeline(input_path, output_path, report_path, cutoff):
    from pyspark.sql import SparkSession, Window, functions as F, types as T

    end = date.fromisoformat(cutoff)
    if end > date.today():
        raise ValueError("截止日期不能晚于今天")
    input_path, output_path = spark_path(input_path), spark_path(output_path)
    started = time.monotonic()
    spark = (SparkSession.builder.appName("PaperTrail-Iteration001")
             .config("spark.sql.shuffle.partitions", "8")
             .config("spark.sql.session.timeZone", "UTC").getOrCreate())
    spark.sparkContext.setLogLevel("WARN")
    # 固定schema防止小样本中全空字段被推断成错误类型。
    schema = T.StructType([
        T.StructField(name, kind, True) for name, kind in [
            ("source", T.StringType()), ("source_record_id", T.StringType()),
            ("batch_id", T.StringType()), ("collected_at", T.StringType()),
            ("title", T.StringType()), ("year", T.LongType()),
            ("publication_date", T.StringType()), ("document_type", T.StringType()),
            ("doi", T.StringType()), ("authors", T.ArrayType(T.StringType())),
            ("venue", T.StringType()), ("abstract", T.StringType()),
            ("references", T.ArrayType(T.StringType())), ("cited_by_count", T.LongType()),
            ("topic", T.StringType()), ("source_updated_at", T.StringType()),
            ("_corrupt_record", T.StringType()),
        ]
    ])
    try:
        raw = spark.read.schema(schema).json(input_path).cache()
        count = raw.count()
        invalid_condition = (F.col("_corrupt_record").isNotNull()
            | F.col("source").isNull() | (F.length(F.trim("source")) == 0)
            | F.col("source_record_id").isNull() | (F.length(F.trim("source_record_id")) == 0)
            | F.col("title").isNull() | (F.length(F.trim("title")) == 0)
            | F.col("year").isNull() | (F.col("year") < 2020) | (F.col("year") > end.year)
            | F.to_date("publication_date").isNull()
            | (F.to_date("publication_date") > F.lit(end))
            | (F.to_date("publication_date") < F.lit(date(2020, 1, 1))))
        # 三值逻辑中null不等于False；未知的有效性判定也必须进入隔离区。
        invalid_condition = F.coalesce(invalid_condition, F.lit(True))
        rejected = raw.filter(invalid_condition)
        valid = raw.filter(~invalid_condition).drop("_corrupt_record")
        valid_count = valid.count()
        cleaned = (valid.withColumn("title", F.trim(F.regexp_replace("title", r"\s+", " ")))
            .withColumn("doi", F.lower(F.regexp_replace(F.trim("doi"), r"(?i)^https?://(dx\.)?doi\.org/|^doi:\s*", ""))))
        cleaned = cleaned.withColumn("doi", F.when(F.col("doi").rlike(r"^10\.\d{4,9}/\S+$"), F.col("doi")))
        # 无可靠共享标识时不按相似标题强行合并，避免将不同工作或版本误判为重复。
        identity = F.when(F.col("doi").isNotNull(), F.concat(F.lit("doi:"), F.col("doi"))).otherwise(
            F.concat(F.col("source"), F.lit(":"), F.col("source_record_id")))
        cleaned = cleaned.withColumn("paper_id", F.sha2(identity, 256))
        provenance = cleaned.select("paper_id", "source", "source_record_id", "batch_id", "collected_at").distinct()
        ordering = Window.partitionBy("paper_id").orderBy(
            F.col("collected_at").desc_nulls_last(), F.col("source_record_id").asc(),
            F.to_json(F.struct(*sorted(cleaned.columns))).asc())
        papers = (cleaned.withColumn("_rank", F.row_number().over(ordering))
                  .filter(F.col("_rank") == 1).drop("_rank").cache())
        unique_count = papers.count()
        trends = papers.groupBy("year").count().withColumn("partial_year", F.col("year") == end.year)
        # errorifexists防止覆盖历史结果；重复运行请指定新的输出目录。
        papers.write.mode("errorifexists").partitionBy("year").parquet(output_path + "/papers")
        provenance.write.mode("errorifexists").parquet(output_path + "/source_records")
        rejected.write.mode("errorifexists").json(output_path + "/rejected")
        trends.orderBy("year").write.mode("errorifexists").json(output_path + "/trends")
        missing = papers.agg(F.sum(F.when(F.col("abstract").isNull(), 1).otherwise(0)).alias("abstract"),
                             F.sum(F.when(F.col("doi").isNull(), 1).otherwise(0)).alias("doi")).first()
        # 只有按年聚合的小结果返回Python；论文全集留在HDFS的Parquet中。
        report = {"raw_records": count, "valid_records": valid_count, "rejected_records": count - valid_count,
                  "unique_papers": unique_count, "duplicate_records": valid_count - unique_count,
                  "missing_abstract": int(missing.abstract or 0), "missing_doi": int(missing.doi or 0),
                  "trends": [row.asDict() for row in trends.orderBy("year").collect()],
                  "cutoff": cutoff, "elapsed_seconds": round(time.monotonic() - started, 3),
                  "spark_version": spark.version, "master": spark.sparkContext.master,
                  "input": input_path, "output": output_path,
                  "scope": "采集样本年度分布，不代表人工智能领域总量"}
        write_json(Path(report_path), report)
        return report
    finally:
        spark.stop()
