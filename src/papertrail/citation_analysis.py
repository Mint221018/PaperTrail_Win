"""PySpark引用边聚合：输入已冻结的可靠身份，不在此按题名重新猜测论文。"""


def aggregate(edges):
    """返回规范去重边与批次节点度数；聚合留在Spark，不collect全部边到驱动。"""
    from pyspark.sql import functions as F

    valid = edges.filter(
        F.col("graph_target_key").isNotNull()
        & (F.col("source_paper_id") != F.col("graph_target_key"))
    )
    unique = (
        valid.groupBy("source_paper_id", "graph_target_key")
        .agg(
            F.min("resolved_paper_id").alias("target_paper_id"),
            F.min("graph_target_kind").alias("target_kind"),
            F.count("*").alias("source_evidence_count"),
        )
        .withColumnRenamed("graph_target_key", "canonical_target")
    )
    outgoing = (
        unique.groupBy("source_paper_id")
        .count()
        .select(
            F.col("source_paper_id").alias("node_id"),
            F.col("count").alias("out_degree"),
        )
    )
    incoming = (
        unique.groupBy("canonical_target")
        .count()
        .select(
            F.col("canonical_target").alias("node_id"),
            F.col("count").alias("in_degree"),
        )
    )
    degrees = outgoing.join(incoming, "node_id", "full").fillna(
        0, ["out_degree", "in_degree"]
    )
    return unique, degrees
