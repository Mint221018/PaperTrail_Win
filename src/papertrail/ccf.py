"""CCF场所映射：只做规范化全名匹配，不用相似名称或缩写替代场所确认。"""
import json
import re
from collections import defaultdict
from pathlib import Path

from .io import spark_path, write_json


def venue_key(name):
    """返回保守的英文全名键；只统一大小写、连接符和标点，空名返回空字符串。"""
    return re.sub(r"[^a-z0-9]", "", (name or "").lower().replace("&", "and"))


def catalog_rows(catalog):
    """构建场所索引；同键出现不同等级或类型时标为歧义，不能任取一项。"""
    if catalog["entries_count"] != len(catalog["entries"]):
        raise ValueError("目录条目计数不一致")
    grouped = defaultdict(list)
    for entry in catalog["entries"]:
        if entry["rank"] not in ("A", "B", "C") or entry["kind"] not in ("journal", "conference"):
            raise ValueError("目录等级或场所类型无效")
        key = venue_key(entry["name"])
        if not key:
            raise ValueError("目录场所全名不能为空")
        grouped[key].append(entry)
    rows = []
    for key, entries in grouped.items():
        ambiguous = len({(entry["rank"], entry["kind"]) for entry in entries}) != 1
        rows.append((key, [entry["entry_id"] for entry in entries],
                     entries[0]["name"], None if ambiguous else entries[0]["rank"],
                     None if ambiguous else entries[0]["kind"], ambiguous,
                     sorted({entry["source_page"] for entry in entries})))
    return rows


def enrich(input_path, catalog_path, output_path, report_path):
    """把目录索引广播关联到论文Parquet，输出新结果与本地报告，已有结果不可覆盖。

    匹配结果只标注场所推荐级别；单篇论文的正式长文、Workshop等资格需另行核查。
    未匹配记录不被归为D类，也不据此断言一定未收录。
    """
    from pyspark.sql import SparkSession, functions as F, types as T

    catalog = json.loads(Path(catalog_path).read_text())
    rows = catalog_rows(catalog)
    spark = (SparkSession.builder.appName("PaperTrail-CCF")
             .config("spark.sql.shuffle.partitions", "8").getOrCreate())
    spark.sparkContext.setLogLevel("WARN")
    try:
        schema = T.StructType([
            T.StructField("venue_key", T.StringType()),
            T.StructField("ccf_entry_ids", T.ArrayType(T.StringType())),
            T.StructField("ccf_venue_name", T.StringType()),
            T.StructField("ccf_venue_rank", T.StringType()),
            T.StructField("ccf_venue_kind", T.StringType()),
            T.StructField("_ambiguous", T.BooleanType()),
            T.StructField("ccf_source_pages", T.ArrayType(T.LongType())),
        ])
        reference = spark.createDataFrame(rows, schema)
        papers = spark.read.parquet(spark_path(input_path))
        key = F.regexp_replace(F.regexp_replace(F.lower(F.coalesce(F.col("venue"), F.lit(""))),
                                              "&", "and"), "[^a-z0-9]", "")
        joined = papers.withColumn("venue_key", key).join(F.broadcast(reference), "venue_key", "left")
        matched = (joined.withColumn("ccf_match_status",
            F.when(F.col("venue").isNull() | (F.length(F.trim("venue")) == 0), "missing_venue")
             .when(F.col("venue_key") == "", "unsupported_name")
             .when(F.col("_ambiguous") == True, "ambiguous")
             .when(F.col("ccf_entry_ids").isNotNull(), "matched_full_name")
             .otherwise("not_matched"))
            .withColumn("ccf_edition", F.lit(catalog["edition"]))
            .withColumn("ccf_paper_eligibility", F.lit("not_checked"))
            .drop("_ambiguous").cache())
        matched.write.mode("errorifexists").parquet(spark_path(output_path))
        statuses = {row["ccf_match_status"]: row["count"] for row in matched.groupBy("ccf_match_status").count().collect()}
        ranks = {row["ccf_venue_rank"]: row["count"] for row in matched
                 .filter(F.col("ccf_venue_rank").isNotNull()).groupBy("ccf_venue_rank").count().collect()}
        report = {"edition": catalog["edition"], "official_page": catalog["official_page"],
                  "official_pdf": catalog["official_pdf"], "pdf_sha256": catalog["pdf_sha256"],
                  "catalog_entries": catalog["entries_count"], "input": spark_path(input_path),
                  "output": spark_path(output_path), "papers": sum(statuses.values()),
                  "statuses": statuses, "venue_ranks": ranks,
                  "paper_eligibility": "not_checked",
                  "notice": "按2026版目录回溯标注场所，单篇论文收录资格与质量未核定"}
        write_json(Path(report_path), report)
        return report
    finally:
        spark.stop()
