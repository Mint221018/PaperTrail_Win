"""年度热点规则：只比较同一冻结模型内的整年窗口，未知覆盖不伪装为增长。"""

from collections import Counter

from .hotspot_policy import RISING_MIN_COUNT, rank_directions

SCHEMA = "topic-annual-v1"
MIN_TOPIC_COUNT = RISING_MIN_COUNT


def coverage_review(value):
    """校验管理员首次发布的覆盖声明；声明是人工依据，并非自动采集证明。"""
    if value is None:
        return dict(confirmed=False, note="")
    if not isinstance(value, dict) or type(value.get("confirmed")) is not bool:
        raise ValueError("年度覆盖核对格式无效")
    note = value.get("note", "")
    if not isinstance(note, str) or len(note) > 1000:
        raise ValueError("覆盖核对说明最多1000字")
    note = note.strip()
    if value["confirmed"] and len(note) < 10:
        raise ValueError("请填写至少10字的年度收录范围与可比性核对依据")
    return dict(confirmed=value["confirmed"], note=note)


def validate_annual(report, manifest, params):
    """导入前核对年度、分组和总数；旧分析缺此产物时保留可读，但不产生热点。"""
    annual = report.get("annual")
    if annual is None:
        return
    if not isinstance(annual, dict) or annual.get("schema") != SCHEMA:
        raise ValueError("年度统计格式无效")
    years, groups = annual.get("years"), annual.get("groups")
    width = params["year_to"] - params["year_from"] + 1
    if not isinstance(years, list) or not 1 <= len(years) <= width:
        raise ValueError("年度统计缺失或超出范围")
    if not isinstance(groups, list) or len(groups) > width * len(report["topics"]):
        raise ValueError("年度主题统计超出范围")
    lookup = {}
    for row in years:
        y = row.get("year")
        if (
            type(y) is not int
            or not params["year_from"] <= y <= params["year_to"]
            or y in lookup
        ):
            raise ValueError("年度统计年份冲突")
        for key in ("input_count", "usable_count", "abstract_count"):
            if type(row.get(key)) is not int or row[key] < 0:
                raise ValueError("年度计数无效")
        if max(row["usable_count"], row["abstract_count"]) > row["input_count"]:
            raise ValueError("年度计数超过输入")
        lookup[y] = row
    topics = {t["topic_no"]: t["member_count"] for t in report["topics"]}
    per_year, per_topic, seen = Counter(), Counter(), set()
    for row in groups:
        y, t, n = row.get("year"), row.get("topic_no"), row.get("count")
        if (
            type(y) is not int
            or type(t) is not int
            or y not in lookup
            or t not in topics
            or (y, t) in seen
        ):
            raise ValueError("年度主题身份冲突")
        if type(n) is not int or n < 1:
            raise ValueError("年度主题计数无效")
        seen.add((y, t))
        per_year[y] += n
        per_topic[t] += n
    if (
        any(per_year[y] != r["usable_count"] for y, r in lookup.items())
        or dict(per_topic) != topics
    ):
        raise ValueError("年度主题与成员总数不一致")
    if sum(r["input_count"] for r in years) != report["input_count"]:
        raise ValueError("年度输入总数不一致")
    scope = manifest.get("year_counts")
    if scope is not None and (
        sum(scope.values()) != manifest["scope_total"]
        or any(r["input_count"] > scope.get(str(y), 0) for y, r in lookup.items())
    ):
        raise ValueError("年度输入与冻结范围不一致")


def summarize(
    report, manifest, params, first, last, *, current_year, quality, compare_to=None
):
    """返回年度分布及有依据的占比百分点变化；无前期、零前期和小样本分别表达。"""
    annual = report.get("annual")
    if annual is None:
        return dict(
            status="needs_regeneration",
            reason="此分析版尚无年度汇总，请管理员生成并发布新版",
            items=[],
        )
    validate_annual(report, manifest, params)
    if first > last or first < params["year_from"] or last > params["year_to"]:
        raise ValueError("请选择该分析版覆盖范围内的起止年份")
    years = {r["year"]: r for r in annual["years"]}
    counts = {(r["year"], r["topic_no"]): r["count"] for r in annual["groups"]}
    width = last - first + 1
    from .trend_comparison import baseline, changes

    if compare_to is not None:
        if type(compare_to) is not int:
            raise ValueError("请选择有效的比较年份")
    a, b, comparison_mode, missing = baseline(
        [y for y, r in years.items() if r["usable_count"] > 0], first, width, compare_to
    )
    previous = (a, b)
    current_range = range(first, last + 1)
    prior_range = range(previous[0], previous[1] + 1)

    def total(window, key):
        return sum(years.get(y, {}).get(key, 0) for y in window)

    current_total = total(current_range, "usable_count")
    prior_total = total(prior_range, "usable_count")
    reasons = []
    scope = manifest.get("year_counts")
    if previous[0] < params["year_from"]:
        reasons.append("同一模型未覆盖前一等长年份区间")
    complete = not missing and all(y in years and years[y]["usable_count"] for y in current_range)
    if not complete:
        reasons.append("前后窗口部分年份缺测；只汇总已观测记录，不把缺测当零")
    if last >= current_year:
        reasons.append("所选区间包含尚未结束的自然年")
    review = report.get("coverage_review", {})
    if not review.get("confirmed"):
        reasons.append("管理员尚未确认各年度收录范围可比")
    if scope is None:
        reasons.append("缺少冻结时的年度收录范围核对记录")
    elif any(
        years.get(y, {}).get("input_count", 0) != scope.get(str(y), 0)
        for y in [*current_range, *prior_range]
    ):
        reasons.append("存在只选取部分样本的年份")
    if not current_total or not prior_total:
        reasons.append("当前或前期窗口没有可归组论文")
    if quality.get("requires_review"):
        reasons.append("主题质量存在提醒，变化仅作库内描述")
    if any(
        total(w, "input_count")
        and total(w, "usable_count") / total(w, "input_count") < 0.8
        for w in (current_range, prior_range)
    ):
        reasons.append("窗口内超过20%输入未参与归组")
    items = []
    for topic in report["topics"]:
        n = topic["topic_no"]
        count = sum(counts.get((y, n), 0) for y in current_range)
        prior = sum(counts.get((y, n), 0) for y in prior_range)
        share = count / current_total if current_total else None
        before = prior / prior_total if prior_total else None
        change = changes(prior, count, prior_total, current_total, MIN_TOPIC_COUNT)
        items.append(
            dict(
                topic_no=n,
                count=count,
                previous_count=prior if prior_total else None,
                **change,
                annual=[
                    dict(year=y, count=counts.get((y, n), 0) if y in years else None) for y in current_range
                ],
            )
        )
    result = dict(
        status="ready",
        year_from=first,
        year_to=last,
        previous_from=previous[0],
        previous_to=previous[1],
        input_count=total(current_range, "input_count"),
        usable_count=current_total,
        scope_count=(
            sum(scope.get(str(y), 0) for y in current_range)
            if scope is not None
            else None
        ),
        selection_complete=scope is not None
        and all(
            years.get(y, {}).get("input_count", 0) == scope.get(str(y), 0)
            for y in current_range
        ),
        abstract_count=total(current_range, "abstract_count"),
        previous_usable_count=prior_total,
        current_observed=bool(current_total),
        comparison_allowed=bool(current_total and prior_total),
        comparison_reasons=reasons,
        comparison_mode=comparison_mode,
        comparison_gap_years=first - previous[1] - 1,
        comparison_missing_years=missing,
        compare_to=compare_to,
        comparison_limited=bool(reasons),
        coverage_review=review,
        min_topic_count=MIN_TOPIC_COUNT,
        items=items,
        denominator="占比的分母是所选年份内参与归组的论文；未参与数量单独列出",
    )

    return rank_directions(result, complete_windows=complete and last < current_year)
