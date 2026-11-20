"""独立PySpark主题作业：读取冻结HDFS输入，发布模型、Parquet和有界驱动端报告。

不连接业务库或外网；不得将此模块的分组直接称为热点或自动选题结论。
"""

import argparse
import json
import math
import signal
from pathlib import Path
from .io import write_json, spark_path

ALGORITHM = "tfidf-kmeans-cosine-v1"
PHRASE_ALGORITHM = "tfidf-phrases-kmeans-cosine-v2"

from .topic_classification import CLASSIFICATION_ALGORITHM, CLASS_LABELS, classifier_features
from .topic_features import CUSTOM_STOPWORDS, add_phrases, lexical_words
from .topic_selection import (
    AUTO_K, MIN_K, MAX_K, MIN_PAPERS, SELECTION_METHOD, SELECTION_METHODS, select_k,
)
from .topic_semantic import (
    MODEL_ID, MODEL_REVISION, SEMANTIC_ALGORITHM, semantic_features,
    semantic_keywords, semantic_rows,
)

TOPIC_ALGORITHMS = (ALGORITHM, PHRASE_ALGORITHM, SEMANTIC_ALGORITHM, CLASSIFICATION_ALGORITHM)


def run(
    input_path,
    output_path,
    local_result,
    k=6,
    seed=39,
    input_sha="",
    algorithm=ALGORITHM,
    k_selection_method=SELECTION_METHOD,
):
    """训练固定输入；每次尝试使用新输出目录，失败不得覆盖已发布模型。

    聚类支持手动或抽样选组，分类按固定类别归入现有发布结构。
    """
    from pyspark.sql import SparkSession, functions as F, Window, types as T
    from pyspark.ml.feature import (
        CountVectorizer,
        IDF,
        Normalizer,
    )
    from pyspark.ml.clustering import KMeans
    from pyspark.ml.evaluation import ClusteringEvaluator
    from pyspark import StorageLevel

    fixed = algorithm == CLASSIFICATION_ALGORITHM
    if fixed:
        k = len(CLASS_LABELS)
    if k != AUTO_K and (type(k) is not int or not MIN_K <= k <= MAX_K):
        raise ValueError(f"手动分组数为{MIN_K}至{MAX_K}")
    minimum = MIN_PAPERS if fixed or k == AUTO_K else max(MIN_PAPERS, 2 * k)

    # 关闭AQE的小分区合并，防止写出大批稀疏向量时压到同一任务。
    spark = (
        SparkSession.builder.appName("PaperTrail-TopicAnalysis")
        .config("spark.sql.adaptive.coalescePartitions.enabled", "false")
        .config("spark.hadoop.parquet.block.size", 16 * 1024 * 1024)
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("WARN")
    features = None
    predicted = None

    def terminate(_signum, _frame):
        raise SystemExit("主题分析正在退出")

    old_handler = signal.signal(signal.SIGTERM, terminate)
    root = Path(local_result)
    root.mkdir(parents=True, exist_ok=True)
    try:
        schema = "paper_id STRING,title STRING,abstract STRING,year INT,source_topic STRING,metadata_hash STRING,abstract_usable BOOLEAN"
        raw = spark.read.schema(schema).json(spark_path(input_path))
        input_count = raw.count()
        from .topic_resources import partitions

        output_partitions = partitions(input_count)
        spark.conf.set("spark.sql.shuffle.partitions", output_partitions)
        cv = idf = None
        vocabulary = []
        excluded_orders = 0
        semantic = algorithm == SEMANTIC_ALGORITHM
        if semantic or fixed:
            usable, excluded_orders = semantic_rows(raw)
            token_count = usable.count()
            if token_count < minimum:
                raise ValueError("清洗后有效论文过少，请扩大分析范围")
            compute = classifier_features if fixed else semantic_features
            feature_rows = compute(
                spark, usable, output_path + "/encoded", output_partitions,
            )
        else:
            usable, stopwords = lexical_words(raw)
            token_count = usable.count()
            if token_count < minimum:
                raise ValueError(
                    "有效文本过少：至少需要max(12,2×分组数)篇，每篇至少3个不同有效词"
                )
            if algorithm == PHRASE_ALGORITHM:
                usable = add_phrases(usable, stopwords)
            cv = CountVectorizer(
                inputCol="words", outputCol="tf", minDF=2.0, vocabSize=20000
            ).fit(usable)
            # PySpark retrieves the entire JVM vocabulary on each property access.
            # Cache it once rather than transferring it for every candidate keyword.
            vocabulary = cv.vocabulary
            if len(vocabulary) < 5:
                raise ValueError(
                    "缺少足够共同词，无法稳定归纳主题；请扩大样本或缩小研究范围"
                )
            idf = IDF(inputCol="tf", outputCol="tfidf").fit(cv.transform(usable))
            transformed = idf.transform(cv.transform(usable))
            nonzero = F.udf(
                lambda v: bool(v is not None and v.numNonzeros() > 0), T.BooleanType()
            )
            feature_rows = (
                Normalizer(inputCol="tfidf", outputCol="features", p=2.0)
                .transform(transformed)
                .where(nonzero("tfidf"))
                .select("paper_id", "features")
            )
        features = feature_rows.persist(StorageLevel.DISK_ONLY)
        usable_count = features.count()
        if (semantic or fixed) and usable_count != token_count:
            raise ValueError("离线编码未覆盖完整输入")
        if usable_count < minimum:
            raise ValueError("可区分文本过少，部分论文向量为空；请调整范围或分组数")
        selection = cluster_model = None
        if fixed:
            assigned = features
        else:
            estimator = KMeans(
                seed=seed,
                maxIter=40,
                tol=0.0001,
                distanceMeasure="cosine",
                featuresCol="features",
                predictionCol="topic_no",
                # Short phrases widen the sparse vectors. The row solver avoids
                # the additional block cache for this candidate feature set.
                solver="row" if algorithm == PHRASE_ALGORITHM else "auto",
            )
            selection = (
                select_k(features, estimator, seed, usable_count, k_selection_method)
                if k == AUTO_K else None
            )
            if selection is not None:
                k = selection["selected_k"]
            cluster_model = estimator.setK(k).fit(features)
            centers = [c.tolist() for c in cluster_model.clusterCenters()]
            norms = [math.sqrt(sum(x * x for x in c)) for c in centers]
            shared = spark.sparkContext.broadcast((centers, norms))

            def distance(vector, topic):
                center, norm = shared.value[0][topic], shared.value[1][topic]
                if not norm:
                    return 1.0
                pairs = (
                    zip(vector.indices, vector.values)
                    if hasattr(vector, "indices")
                    else enumerate(vector)
                )
                dot = sum(float(value) * center[int(index)] for index, value in pairs)
                return max(0.0, min(2.0, 1.0 - dot / norm))

            measure = F.udf(distance, T.DoubleType())
            assigned = cluster_model.transform(features).withColumn(
                "distance", measure("features", "topic_no")
            )
        order = Window.partitionBy("topic_no").orderBy("distance", "paper_id")
        # 排名缓存只留身份与标量，不再复制全部特征向量；特征本身可落盘。
        predicted = (
            assigned.select("paper_id", "topic_no", "distance")
            .withColumn("position", F.row_number().over(order))
            .persist(StorageLevel.DISK_ONLY)
        )
        groups = (
            predicted.groupBy("topic_no").agg(F.count("*").alias("count")).collect()
        )
        if len(groups) < 2:
            raise ValueError("文本只形成一个有效分组，不能作为多个研究方向发布")
        representative = {int(g["topic_no"]): [] for g in groups}
        for row in (
            predicted.where("position<=5")
            .select("topic_no", "paper_id")
            .orderBy("topic_no", "position")
            .toLocalIterator()
        ):
            representative[int(row[0])].append(row[1])
        semantic_terms = semantic_keywords(raw, predicted, representative) if semantic or fixed else {}
        topics = []
        for group in sorted(groups, key=lambda x: x["topic_no"]):
            n = int(group["topic_no"])
            if semantic or fixed:
                keywords = semantic_terms[n]
            else:
                indices = sorted(
                    range(len(vocabulary)),
                    key=lambda i: (-centers[n][i], vocabulary[i]),
                )[:8]
                keywords = [vocabulary[i] for i in indices if centers[n][i] > 0]
            topics.append(
                dict(
                    topic_no=n,
                    label=CLASS_LABELS[n] if fixed else " / ".join(keywords[:3]),
                    keywords=keywords,
                    member_count=int(group["count"]),
                    representatives=representative[n],
                )
            )
        # 成员/特征/模型均保存到HDFS，网页侧车只有身份、分组、距离和顺序。
        predicted.select("paper_id", "topic_no", "distance", "position").write.mode(
            "errorifexists"
        ).parquet(output_path + "/members")
        features.select("paper_id", "features").repartition(output_partitions, "paper_id").write.option(
            "parquet.block.size", 16 * 1024 * 1024
        ).option("parquet.page.size", 1024 * 1024).mode("errorifexists").parquet(
            output_path + "/features"
        )
        if cv is not None:
            cv.write().save(output_path + "/count-vectorizer")
            idf.write().save(output_path + "/idf")
        if cluster_model is not None:
            cluster_model.write().save(output_path + "/kmeans")
        excluded = raw.select("paper_id").join(
            features.select("paper_id"), "paper_id", "left_anti"
        )
        excluded.write.mode("errorifexists").parquet(output_path + "/excluded")
        with (root / "members.jsonl").open("w", encoding="utf-8") as stream:
            for row in (
                predicted.select("paper_id", "topic_no", "distance", "position")
                .orderBy("topic_no", "position")
                .toLocalIterator()
            ):
                stream.write(json.dumps(row.asDict(), ensure_ascii=False) + "\n")
        skipped = [r[0] for r in excluded.orderBy("paper_id").limit(20).collect()]
        silhouette = None
        if not fixed and usable_count > len(groups):
            silhouette = ClusteringEvaluator(
                featuresCol="features",
                predictionCol="topic_no",
                distanceMeasure="cosine",
            ).evaluate(predicted.join(features, "paper_id"))
        # 年度计数与成员使用同一模型和同一冻结年份，不在网页按当前书目重新归类。
        annual_members = predicted.join(raw.select("paper_id", "year"), "paper_id")
        # A bounded per-year sample travels with the aggregate so cards never
        # need to scan a collection to find examples for the selected window.
        annual_rank = Window.partitionBy("year", "topic_no").orderBy("position")
        ranked = annual_members.withColumn(
            "annual_rank", F.row_number().over(annual_rank)
        )
        annual_groups = (
            ranked.groupBy("year", "topic_no")
            .agg(
                F.count("*").alias("count"),
                F.sort_array(
                    F.collect_list(
                        F.when(
                            F.col("annual_rank") <= 3, F.struct("position", "paper_id")
                        )
                    )
                ).alias("examples"),
            )
            .withColumn(
                "representatives",
                F.transform("examples", lambda example: example.paper_id),
            )
            .drop("examples")
        )
        annual_groups.write.mode("errorifexists").parquet(output_path + "/annual")
        annual_years = (
            raw.groupBy("year")
            .agg(
                F.count("*").alias("input_count"),
                F.sum(F.col("abstract_usable").cast("int")).alias("abstract_count"),
            )
            .join(
                annual_members.groupBy("year")
                .count()
                .withColumnRenamed("count", "usable_count"),
                "year",
                "left",
            )
            .fillna(0)
        )
        # 仅收集有界年度汇总：每年一条及每年每组一条，不收集全量论文。
        annual = dict(
            schema="topic-annual-v1",
            years=[r.asDict() for r in annual_years.orderBy("year").collect()],
            groups=[
                r.asDict() for r in annual_groups.orderBy("year", "topic_no").collect()
            ],
        )
        report = dict(
            annual=annual,
            algorithm=algorithm,
            input_sha=input_sha,
            spark_version=spark.version,
            k_requested=k,
            k_actual=len(groups),
            seed=seed,
            input_count=input_count,
            usable_count=usable_count,
            skipped_count=input_count - usable_count,
            insufficient_tokens=input_count - token_count - excluded_orders,
            zero_vectors=token_count - usable_count,
            title_only_count=raw.where(~F.col("abstract_usable")).count(),
            vocabulary_size=len(vocabulary),
            resources=dict(
                vector_storage="DISK_ONLY",
                output_partitions=output_partitions,
                parquet_row_group_bytes=16 * 1024 * 1024,
                driver_memory=spark.sparkContext.getConf().get(
                    "spark.driver.memory", "unknown"
                ),
            ),
            silhouette=silhouette,
            small_groups=sum(g["count"] < 3 for g in groups),
            excluded_examples=skipped,
            topics=topics,
        )
        if selection is not None:
            report["k_selection"] = selection
        if semantic or fixed:
            report["encoder"] = (
                dict(model="SciBERT + TF-IDF", revision="107", max_tokens=512)
                if fixed else dict(model=MODEL_ID, revision=MODEL_REVISION, max_tokens=512)
            )
            report["excluded_work_orders"] = excluded_orders
        write_json(root / "result.json", report)
        return report
    finally:
        for cached in (predicted, features):
            if cached is not None:
                try:
                    cached.unpersist()
                except Exception:
                    pass  # JVM已退出时仍需继续其余清理并保留原始异常。
        try:
            spark.stop()
        except Exception:
            pass
        signal.signal(signal.SIGTERM, old_handler)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--result", required=True)
    parser.add_argument("--input-sha", required=True)
    parser.add_argument(
        "--algorithm",
        choices=TOPIC_ALGORITHMS,
        default=ALGORITHM,
    )
    parser.add_argument("--k", type=lambda value: AUTO_K if value == AUTO_K else int(value), default=6)
    parser.add_argument("--seed", type=int, default=39)
    parser.add_argument(
        "--k-selection-method", choices=SELECTION_METHODS, default=SELECTION_METHOD,
    )
    args = parser.parse_args()
    try:
        run(
            args.input,
            args.output,
            args.result,
            args.k,
            args.seed,
            args.input_sha,
            args.algorithm,
            args.k_selection_method,
        )
    except ImportError as error:
        write_json(
            Path(args.result) / "error.json",
            dict(
                message="缺少主题分析运行依赖，请运行bash scripts/bootstrap.sh后重试；缺少模块："
                + str(getattr(error, "name", None) or "未知")
            ),
        )
        raise SystemExit(2)
    except ValueError as error:
        write_json(Path(args.result) / "error.json", dict(message=str(error)))
        raise SystemExit(2)
