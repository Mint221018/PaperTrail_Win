"""通过目录全名或已核验的场所别名与 DOI 联合证据确认 CCF 场所。"""
import json
import re
from collections import defaultdict
from pathlib import Path

from .io import spark_path, write_json
from .paper_model import doi_key


# 别名须同时符合已核对的论文集或期刊 DOI。短文、Findings、Workshop、
# 同名期刊等不因场所名称相近而继承别名的等级。
DOI_RULES = (
    ("Annual Meeting of the Association for Computational Linguistics", "conference", (
        "Annual Meeting of the Association for Computational Linguistics (ACL)",
        "Proceedings of the conference - Association for Computational Linguistics. Meeting",
    ), r"10\.18653/(?:v1/)?20[0-9]{2}\.acl-long\.[0-9]+"),
    ("Conference on Neural Information Processing Systems", "conference", (
        "neural information processing systems",
    ), r"10\.52202/075280-[0-9]+"),
    ("Conference on Empirical Methods in Natural Language Processing", "conference", (
        "Conference on Empirical Methods in Natural Language Processing (EMNLP)",
    ), r"10\.18653/(?:v1/)?20[0-9]{2}\.emnlp-main\.[0-9]+"),
    ("Integration, the VLSI Journal", "journal", (
        "Integration",
    ), r"10\.1016/j\.vlsi(?:\.[a-z0-9]+)+"),
)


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


class CcfMatcher:
    """解析目录与核验规则，供在线查询、搜索索引和批处理复用。"""

    def __init__(self, catalog):
        self.index = {row[0]: row for row in catalog_rows(catalog)}
        self.doi_rules = {}
        self.edition = catalog["edition"]
        for name, kind, aliases, pattern in DOI_RULES:
            row = self.index.get(venue_key(name))
            if row is None or row[5] or row[4] != kind:
                continue
            for alias in aliases:
                key = venue_key(alias)
                if key not in self.index:
                    self.doi_rules[key] = (row, re.compile(pattern))

    def match_doi(self, key, doi):
        """仅在当前场所别名和完整 DOI 一致时返回目录条目。"""
        rule = self.doi_rules.get(key)
        if rule and rule[1].fullmatch(doi_key(doi) or ""):
            return rule[0]
        return None


def enrich(input_path, catalog_path, output_path, report_path):
    """把目录索引广播关联到论文Parquet，输出新结果与本地报告，已有结果不可覆盖。

    匹配结果只标注场所推荐级别；单篇论文的正式长文、Workshop等资格需另行核查。
    未匹配记录不被归为D类，也不据此断言一定未收录。
    """
    from pyspark.sql import SparkSession, functions as F, types as T

    catalog = json.loads(Path(catalog_path).read_text())
    matcher = CcfMatcher(catalog)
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
        reference = spark.createDataFrame(list(matcher.index.values()), schema)
        papers = spark.read.parquet(spark_path(input_path))
        key = F.regexp_replace(F.regexp_replace(F.lower(F.coalesce(F.col("venue"), F.lit(""))),
                                              "&", "and"), "[^a-z0-9]", "")
        doi_catalog_key = F.lit(None).cast("string")
        if matcher.doi_rules and "doi" in papers.columns:
            def match_doi_key(venue, doi):
                match = matcher.match_doi(venue, doi)
                return match[0] if match else None

            doi_catalog_key = F.udf(match_doi_key, "string")(key, F.col("doi"))
        candidates = papers.withColumn("_ccf_doi_key", doi_catalog_key)
        joined = candidates.withColumn("venue_key", F.coalesce(F.col("_ccf_doi_key"), key)).join(
            F.broadcast(reference), "venue_key", "left"
        )
        matched = (joined.withColumn("ccf_match_status",
            F.when(F.col("venue").isNull() | (F.length(F.trim("venue")) == 0), "missing_venue")
             .when(F.col("venue_key") == "", "unsupported_name")
             .when(F.col("_ambiguous") == True, "ambiguous")
             .when(F.col("_ccf_doi_key").isNotNull(), "matched_venue_doi")
             .when(F.col("ccf_entry_ids").isNotNull(), "matched_full_name")
             .otherwise("not_matched"))
            .withColumn("ccf_edition", F.lit(catalog["edition"]))
            .withColumn("ccf_paper_eligibility", F.lit("not_checked"))
            .withColumn("venue_key", key)
            .drop("_ambiguous", "_ccf_doi_key").cache())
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
