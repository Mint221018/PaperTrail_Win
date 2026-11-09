"""同一模型内选择历史窗口：缺测留空，质量提醒不阻断描述性变化。"""


def baseline(available, first, width, explicit=None):
    """优先相邻完整窗口，否则最近可用完整窗口，最后允许标明缺口的历史窗口。"""
    known = set(available)
    expected = first - 1
    if explicit is not None:
        if explicit >= first or explicit not in known:
            raise ValueError("比较期必须是当前区间之前、有数据的历史时期")
        end = explicit
        mode = "selected"
    else:
        candidates = sorted((x for x in known if x < first), reverse=True)
        full = [
            end
            for end in candidates
            if all(x in known for x in range(end - width + 1, end + 1))
        ]
        end = full[0] if full else (candidates[0] if candidates else expected)
        mode = "previous" if end == expected else "historical"
    start = end - width + 1
    missing = [x for x in range(start, end + 1) if x not in known]
    return start, end, mode, missing


def changes(before, now, old_total, new_total, minimum):
    """占比差是描述性量；小样本/前期为零也可算百分点，但不制造无限增长率。"""
    a = before / old_total if old_total else None
    b = now / new_total if new_total else None
    state = (
        "no_baseline"
        if a is None or b is None
        else (
            "newly_observed"
            if before == 0
            else "small_sample" if min(before, now) < minimum else "comparable"
        )
    )
    return dict(
        previous_share=a,
        share=b,
        delta_pp=(b - a) * 100 if a is not None and b is not None else None,
        count_delta=now - before if old_total and new_total else None,
        growth_status=state,
    )
