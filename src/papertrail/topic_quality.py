"""主题结果的结构校验与发布核对线；工程保护规则不冒充学术质量评价。"""

import math

from .topic_selection import (
    AUTO_K, LEGACY_SELECTION_METHOD, best_candidate, candidate_counts,
    selection_sample_size,
)
from .topic_classification import CLASSIFICATION_ALGORITHM

REVIEW_POLICY = "topic-review-v1"


def review_flags(report):
    """返回需额外人工说明的原因；0.05是首版工程提醒线，非通用学术阈值。"""
    if not report:
        return dict(policy=REVIEW_POLICY, requires_review=False, reasons=[])
    reasons = []
    score = report.get("silhouette")
    if report.get("algorithm") == CLASSIFICATION_ALGORITHM:
        reasons.append("请抽查各主类的代表论文并记录核对依据")
    elif score is None:
        reasons.append("分组区分度尚无有效指标")
    elif score < 0.05:
        reasons.append("当前分组区分度偏低，建议缩小来源主题范围或调整样本后重试")
    if report.get("small_groups", 0):
        reasons.append("存在少于3篇的分组，需核对是否只是孤立论文")
    if (
        report.get("input_count", 0)
        and report.get("skipped_count", 0) / report["input_count"] > 0.2
    ):
        reasons.append("超过20%输入未参与归组，需核对文本覆盖")
    return dict(policy=REVIEW_POLICY, requires_review=bool(reasons), reasons=reasons)


def valid_silhouette(score):
    return (
        type(score) in (int, float)
        and math.isfinite(score)
        and -1.000001 <= score <= 1.000001
    )


def validate_selection(report, requested, method=LEGACY_SELECTION_METHOD):
    """Check that automatic reports explain and reproduce their recorded choice."""
    if requested != AUTO_K:
        return requested

    selection = report.get("k_selection")
    if not isinstance(selection, dict) or selection.get("method") != method:
        raise ValueError("自动分组依据缺失")
    expected_size = selection_sample_size(report["usable_count"], method)
    candidates = selection.get("candidates")
    if (
        selection.get("sample_size") != expected_size
        or not isinstance(candidates, list)
        or any(
            not isinstance(row, dict)
            or type(row.get("k")) is not int
            or "silhouette" not in row
            or (row["silhouette"] is not None and not valid_silhouette(row["silhouette"]))
            for row in candidates
        )
        or [row["k"] for row in candidates] != candidate_counts(expected_size)
    ):
        raise ValueError("自动分组样本或候选得分无效")
    chosen = best_candidate(candidates)
    if selection.get("selected_k") != chosen or report.get("k_requested") != chosen:
        raise ValueError("自动分组数量与候选得分不符")
    return chosen


def validate_report(report, manifest, params, input_sha):
    """拒绝缺项、虚构计数和损坏主题结构，事务导入前不读取大规模成员到内存。"""
    if (
        report.get("input_sha") != input_sha
        or report.get("algorithm") != params["algorithm"]
    ):
        raise ValueError("分析产物与冻结输入不一致")
    for key in ("input_count", "usable_count", "skipped_count"):
        if type(report.get(key)) is not int or report[key] < 0:
            raise ValueError("分析计数无效")
    if (
        report["input_count"] != manifest["selected_count"]
        or report["usable_count"] + report["skipped_count"] != report["input_count"]
    ):
        raise ValueError("分析计数不完整，拒绝发布部分产物")
    k = validate_selection(
        report, params["k"], params.get("k_selection_method", LEGACY_SELECTION_METHOD)
    )
    topics = report.get("topics")
    seen = set()
    if not isinstance(topics, list) or not 2 <= len(topics) <= k:
        raise ValueError("主题数量不符")
    for topic in topics:
        n = topic.get("topic_no")
        if type(n) is not int or not 0 <= n < k or n in seen:
            raise ValueError("主题编号不符")
        seen.add(n)
        if (
            not isinstance(topic.get("label"), str)
            or not topic["label"].strip()
            or len(topic["label"]) > 300
        ):
            raise ValueError("主题缺少可核对名称")
        keywords = topic.get("keywords")
        representatives = topic.get("representatives")
        if (
            not isinstance(keywords, list)
            or not 1 <= len(keywords) <= 8
            or any(not isinstance(w, str) or not w.strip() for w in keywords)
        ):
            raise ValueError("主题缺少可核对关键词")
        if type(topic.get("member_count")) is not int or topic["member_count"] < 1:
            raise ValueError("主题成员数量无效")
        if (
            not isinstance(representatives, list)
            or not 1 <= len(representatives) <= min(5, topic["member_count"])
            or any(not isinstance(p, str) or not p for p in representatives)
            or len(set(representatives)) != len(representatives)
        ):
            raise ValueError("代表论文清单不符")
    if sum(t["member_count"] for t in topics) != report["usable_count"]:
        raise ValueError("主题合计与成员数不符")
    score = report.get("silhouette")
    if score is not None and not valid_silhouette(score):
        raise ValueError("分组区分度指标无效")
