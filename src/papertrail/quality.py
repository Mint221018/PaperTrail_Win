"""用Spark执行收录校验与质量统计；机器检查不等于人工相关性评审。"""
import csv
from datetime import date
from pathlib import Path

from .io import spark_path, write_json
from .schemas import source_schema
from .scope import SamplingPlan
from .text import usable_abstract


def audit(input_path, config_path, output_path, report_path):
    """校验来源记录，输出HDFS接收/隔离数据、JSON报告和待人工抽查CSV。

    input/output支持HDFS与本地路径；report为本地JSON路径。
    输出目录已存在时抛出Spark错误，防止覆盖历史质量结论。
    """
    from pyspark.sql import SparkSession, Window, functions as F

    plan = SamplingPlan.load(config_path)
    end = date.fromisoformat(plan.cutoff)
    spark = (SparkSession.builder.appName("PaperTrail-Quality")
             .config("spark.sql.shuffle.partitions", "8")
             .config("spark.sql.session.timeZone", "UTC").getOrCreate())
    spark.sparkContext.setLogLevel("WARN")
    try:
        raw = (spark.read.schema(source_schema()).json(spark_path(input_path))
               .withColumn("abstract", usable_abstract(F.col("abstract"))).cache())
        total = raw.count()
        published = F.to_date("publication_date")
        # 每个拒收原因均独立记录，一条坏记录可能触发多项，不能将原因次数当作坏记录数。
        checks = {
            "malformed_json": F.col("_corrupt_record").isNotNull(),
            "missing_identity": F.col("source_record_id").isNull() | (F.length(F.trim("source_record_id")) == 0),
            "missing_title": F.col("title").isNull() | (F.length(F.trim("title")) == 0),
            "invalid_date": published.isNull(),
            "outside_date_range": (published < F.lit(date(plan.start_year, 1, 1))) | (published > F.lit(end)),
            "year_date_mismatch": F.col("year").isNull() | (F.col("year") != F.year(published)),
            "sample_year_mismatch": F.col("sample_year").isNull() | (F.col("sample_year") != F.year(published)),
            "unsupported_type": ~F.col("document_type").isin("article", "preprint"),
            "wrong_source": F.col("source") != "openalex",
            "wrong_field": F.col("primary_field_id") != f"https://openalex.org/fields/{plan.field_id}",
            "wrong_subfield": F.col("primary_subfield_id") != f"https://openalex.org/subfields/{plan.subfield_id}",
            "retracted_or_unknown": F.col("is_retracted").isNull() | F.col("is_retracted"),
            "wrong_scope_version": F.col("scope_version") != plan.version,
            "wrong_query": ~F.col("sample_query").isin(*plan.queries),
        }
        checked = raw
        for reason, condition in checks.items():
            # 缺失范围信息采用保守策略隔离，不能因为SQL的null逻辑而被放行。
            checked = checked.withColumn("_check_" + reason, F.coalesce(condition, F.lit(True)))
        reasons = F.array(*[F.when(F.col("_check_" + reason), F.lit(reason)) for reason in checks])
        checked = checked.withColumn("rejection_reasons", F.filter(reasons, lambda item: item.isNotNull()))
        public_columns = [name for name in raw.columns if name != "_corrupt_record"]
        accepted = checked.filter(F.size("rejection_reasons") == 0).select(*public_columns).cache()
        rejected = checked.filter(F.size("rejection_reasons") > 0).select(*raw.columns, "rejection_reasons")
        valid = accepted.count()
        metrics = checked.agg(*[
            F.sum(F.col("_check_" + reason).cast("long")).alias(reason) for reason in checks]).first().asDict()
        # 缺失率的分母是通过收录规则的来源记录数，并非去重论文数。
        summary = accepted.agg(
            F.countDistinct("source_record_id").alias("unique_source_records"),
            F.sum(F.when(F.col("abstract").isNull() | (F.length(F.trim("abstract")) == 0), 1).otherwise(0)).alias("missing_abstract"),
            F.sum(F.when(F.col("doi").isNull() | ~F.col("doi").rlike(r"(?i)^(https?://(dx\.)?doi\.org/)?10\.\d{4,9}/\S+$"), 1).otherwise(0)).alias("missing_or_invalid_doi"),
            F.sum(F.when(F.col("authors").isNull() | (F.size("authors") == 0), 1).otherwise(0)).alias("missing_authors"),
            F.sum(F.when(F.col("venue").isNull() | (F.length(F.trim("venue")) == 0), 1).otherwise(0)).alias("missing_venue"),
        ).first().asDict()
        accepted.write.mode("errorifexists").json(spark_path(output_path) + "/accepted")
        rejected.write.mode("errorifexists").json(spark_path(output_path) + "/rejected")
        cells = [row.asDict() for row in accepted.groupBy("sample_year", "sample_query")
                 .agg(F.count("*").alias("records"), F.countDistinct("source_record_id").alias("unique_sources"))
                 .orderBy("sample_year", "sample_query").collect()]
        by_year = {row["sample_year"]: row["count"] for row in
                   accepted.groupBy("sample_year").count().collect()}
        strata = [{"year": year, "query": query,
                   "records": next((cell["records"] for cell in cells if cell["sample_year"] == year and cell["sample_query"] == query), 0)}
                  for year, query, _ in plan.strata()]
        report = {
            "scope_version": plan.version, "cutoff": plan.cutoff, "input_records": total,
            "accepted_records": valid, "rejected_records": total - valid,
            "rejection_reason_counts": {key: int(value or 0) for key, value in metrics.items()},
            "quality": {key: int(value or 0) for key, value in summary.items()},
            "missing_rates": {key: round((value or 0) / valid, 4) if valid else None
                              for key, value in summary.items() if key.startswith("missing")},
            "year_coverage": [{"year": year, "records": by_year.get(year, 0), "partial_year": year == end.year}
                              for year in range(plan.start_year, end.year + 1)],
            "strata": strata, "empty_strata": [cell for cell in strata if cell["records"] == 0],
            "manual_review": "pending", "sampling": "逐年逐词近期截取；不用于年度热度比较",
            "output": spark_path(output_path),
        }
        review_order = Window.partitionBy("year").orderBy("source_record_id")
        # 每年选3条来源记录供人工检查，先去掉两组检索词交叠造成的同一来源重复。
        review = (accepted.dropDuplicates(["source_record_id"])
                  .withColumn("_rank", F.row_number().over(review_order)).filter("_rank <= 3")
                  .select("source_record_id", "year", "title", "abstract", "venue", "topic")
                  .orderBy("year", "source_record_id").collect())
        review_path = Path(report_path).with_name(Path(report_path).stem + "-review.csv")
        review_path.parent.mkdir(parents=True, exist_ok=True)
        with review_path.open("w", encoding="utf-8-sig", newline="") as handle:
            fields = ["source_record_id", "year", "title", "abstract", "venue", "topic",
                      "review_status", "relevance", "reason"]
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            for row in review:
                record = row.asDict()
                # 导出表格时中和公式前缀，原始来源文本仍完整保存在HDFS。
                record = {key: ("'" + value if isinstance(value, str) and value.startswith(("=", "+", "-", "@")) else value)
                          for key, value in record.items()}
                record.update(review_status="pending", relevance="", reason="")
                writer.writerow(record)
        report["manual_review_rows"] = len(review)
        write_json(Path(report_path), report)
        return report
    finally:
        spark.stop()
