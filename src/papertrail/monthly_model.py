"""只汇总冻结成员的PySpark作业：输入HDFS，输出Parquet及有界月度报告。"""

import argparse
import json
from pathlib import Path
from .io import spark_path, write_json


def run(source, destination, local):
    """不训练聚类；跨记录题名家族仅保留最早有效月份身份，避免重复制造增长。"""
    from pyspark.sql import SparkSession, functions as F, Window

    spark = SparkSession.builder.appName("PaperTrail-MonthlyHotspots").getOrCreate()
    spark.sparkContext.setLogLevel("WARN")
    try:
        raw = spark.read.schema(
            "paper_id STRING,month STRING,topic_no INT,position INT,excluded BOOLEAN,has_abstract BOOLEAN,family STRING"
        ).json(spark_path(source))
        order = Window.partitionBy("family").orderBy(
            F.col("month").asc_nulls_last(), "paper_id"
        )
        members = (
            raw.withColumn("family_order", F.row_number().over(order))
            .withColumn("excluded", F.col("excluded") | (F.col("family_order") > 1))
            .drop("family_order")
            .cache()
        )
        members.write.mode("errorifexists").parquet(destination + "/members")
        known = members.where("NOT excluded AND month IS NOT NULL")
        grouped = known.where("topic_no IS NOT NULL")
        months = (
            known.groupBy("month")
            .agg(F.count("*").alias("eligible"))
            .join(
                grouped.groupBy("month").agg(F.count("*").alias("grouped")),
                "month",
                "left",
            )
            .fillna(0)
        )
        ranked = grouped.withColumn(
            "example_no",
            F.row_number().over(
                Window.partitionBy("month", "topic_no").orderBy("position", "paper_id")
            ),
        )
        groups = (
            ranked.groupBy("month", "topic_no")
            .agg(
                F.count("*").alias("count"),
                F.sort_array(
                    F.collect_list(
                        F.when(
                            F.col("example_no") <= 3, F.struct("position", "paper_id")
                        )
                    )
                ).alias("examples"),
            )
            .withColumn(
                "representatives", F.transform("examples", lambda p: p.paper_id)
            )
            .drop("examples")
        )
        months.write.mode("errorifexists").parquet(destination + "/months")
        groups.write.mode("errorifexists").parquet(destination + "/groups")
        totals = (
            members.agg(
                F.count("*").alias("input_count"),
                F.sum(F.col("excluded").cast("int")).alias("excluded_count"),
                F.sum((~F.col("excluded") & F.col("month").isNull()).cast("int")).alias(
                    "unknown_month_count"
                ),
            )
            .first()
            .asDict()
        )
        # 汇总的上限由分析年份范围×至多30主题约束；不把全部论文collect到驱动。
        report = dict(
            schema="monthly-hotspots-v1",
            spark_version=spark.version,
            **totals,
            months=[r.asDict() for r in months.orderBy("month").collect()],
            groups=[r.asDict() for r in groups.orderBy("month", "topic_no").collect()],
        )
        local = Path(local)
        local.mkdir(parents=True, exist_ok=True)
        with (local / "members.jsonl").open("w", encoding="utf-8") as f:
            for row in members.select(
                "paper_id", "month", "topic_no", "excluded"
            ).toLocalIterator():
                f.write(json.dumps(row.asDict(), ensure_ascii=False) + "\n")
        write_json(local / "report.json", report)
    finally:
        spark.stop()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--input", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--local", required=True)
    a = p.parse_args()
    run(a.input, a.output, a.local)
