"""Select a practical topic count on a bounded sample of prepared Spark vectors."""

AUTO_K = "auto"
MIN_K = 2
MAX_K = 30
MIN_PAPERS = 12
SAMPLE_MINIMUM = 1200
SAMPLE_MAXIMUM = 8000
SAMPLE_RATE_PERCENT = 1
LEGACY_SELECTION_METHOD = "sample-cosine-silhouette-v1"
SELECTION_METHOD = "sample-cosine-silhouette-v2"
SELECTION_METHODS = (LEGACY_SELECTION_METHOD, SELECTION_METHOD)
SCORE_TOLERANCE = 0.01
MIN_SAMPLE_GROUP = 3
_CANDIDATES = (2, 3, 4, 6, 8, 12, 16, 24, 30)


def selection_sample_size(usable_count, method):
    """Calculate the exact number of usable vectors to sample for this policy."""
    if method == LEGACY_SELECTION_METHOD:
        return min(usable_count, SAMPLE_MINIMUM)
    if method != SELECTION_METHOD:
        raise ValueError("未知自动分组抽样规则")
    proportional = (usable_count * SAMPLE_RATE_PERCENT + 99) // 100
    return min(usable_count, SAMPLE_MAXIMUM, max(SAMPLE_MINIMUM, proportional))


def candidate_counts(sample_size):
    """Limit candidate counts so each group has at least six papers on average."""
    return [k for k in _CANDIDATES if 2 * MIN_SAMPLE_GROUP * k <= sample_size]


def best_candidate(candidates):
    """Prefer the smallest viable count within 0.01 of the best sample score."""
    eligible = [row for row in candidates if row["silhouette"] is not None]
    if not eligible:
        raise ValueError("自动分组未找到稳定的组数，请扩大分析范围或改用手动指定")
    best = max(row["silhouette"] for row in eligible)
    return min(row["k"] for row in eligible if row["silhouette"] >= best - SCORE_TOLERANCE)


def select_k(features, estimator, seed, usable_count, method):
    """Compare candidate models on the same sample. Full training happens afterwards."""
    from pyspark import StorageLevel
    from pyspark.ml.evaluation import ClusteringEvaluator
    from pyspark.sql import functions as F

    sample_size = selection_sample_size(usable_count, method)
    # A fixed hash and tie breaker make sample membership independent of Spark partitions.
    sample = (
        features.orderBy(F.xxhash64("paper_id", F.lit(seed)), "paper_id")
        .limit(sample_size)
        .persist(StorageLevel.DISK_ONLY)
    )
    evaluator = ClusteringEvaluator(
        featuresCol="features", predictionCol="topic_no", distanceMeasure="cosine",
    )
    candidates = []
    try:
        for count in candidate_counts(sample_size):
            model = estimator.copy({estimator.k: count, estimator.maxIter: 15}).fit(sample)
            # Reject candidates with an empty or tiny group before interpreting their score.
            sizes = model.summary.clusterSizes
            score = None
            if len(sizes) == count and min(sizes) >= MIN_SAMPLE_GROUP:
                score = evaluator.evaluate(model.transform(sample))
            candidates.append(dict(k=count, silhouette=score))
    finally:
        sample.unpersist()

    return dict(
        method=method,
        sample_size=sample_size,
        candidates=candidates,
        selected_k=best_candidate(candidates),
    )
