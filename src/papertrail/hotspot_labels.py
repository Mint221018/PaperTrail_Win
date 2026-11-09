"""从公开统计为一页论文投影方向标签，不启动分析，也不将方向热度当作论文质量。"""

import json
from datetime import date
from urllib.parse import urlencode
from .hotspot_statistics import summarize as annual_summary
from .monthly_hotspots import summarize as monthly_summary
from .topic_quality import review_flags

ACTIVE_TOP_N = 3
ACTIVE_MIN_COUNT = 5


def default_signal():
    """未覆盖是未知，不能写成非热点或仍在后台分析。"""
    return dict(
        state="not_covered",
        reason="这篇论文尚未纳入当前公开的热点统计；不代表其研究方向不热门。",
    )


def labels(db, paper_ids, *, today=None):
    """批量返回paper_id→标签。只关联页面身份与当前公开成员，结果不跨请求缓存。

    活跃标签取当前默认窗口论文量前三且至少5篇的方向；升温沿用统计的
    可比性与最小样本门槛。论文必须属于该窗口，历史论文不继承最新方向标签。
    """
    today = today or date.today()
    identities = list(dict.fromkeys(paper_ids))
    result = {pid: default_signal() for pid in identities}
    if (
        not identities
        or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='analysis_publications'"
        ).fetchone()
    ):
        return result
    rows = db.execute(
        "SELECT m.paper_id,m.topic_no,i.year,p.series_id,p.published,j.id AS job_id "
        "FROM analysis_publications p JOIN analysis_jobs j ON j.id=p.job_id AND j.state='published' "
        "JOIN analysis_members m ON m.job_id=j.id LEFT JOIN analysis_inputs i ON i.job_id=j.id AND i.paper_id=m.paper_id "
        "WHERE m.paper_id IN (SELECT value FROM json_each(?)) ORDER BY p.published DESC,j.id",
        (json.dumps(identities),),
    ).fetchall()
    snapshots = {}
    # 一个发布版的报告只解析一次，避免每篇重复解析统计JSON或执行全库聚合。
    for row in rows:
        identity = row["job_id"]
        if identity not in snapshots:
            job = dict(
                db.execute(
                    "SELECT * FROM analysis_jobs WHERE id=?", (identity,)
                ).fetchone()
            )
            report = json.loads(job["report"] or "{}")
            params = json.loads(job["params"])
            monthly = db.execute(
                "SELECT r.id,r.report FROM monthly_publications p JOIN monthly_runs r ON r.id=p.run_id "
                "WHERE p.job_id=? AND r.state='ready'",
                (identity,),
            ).fetchone()
            history = json.loads(monthly["report"]) if monthly else {}
            if history.get("months"):
                complete = [
                    m["month"]
                    for m in history["months"]
                    if m["month"] < today.strftime("%Y-%m") and m["eligible"]
                ]
                through = max(complete) if complete else history["months"][-1]["month"]
                stats = monthly_summary(history, through, 1, today=today)
                members = {
                    r["paper_id"]: dict(r)
                    for r in db.execute(
                        "SELECT paper_id,month,excluded FROM monthly_inputs WHERE run_id=? AND paper_id IN (SELECT value FROM json_each(?))",
                        (monthly["id"], json.dumps(identities)),
                    )
                }
                window = dict(stats_run=monthly["id"], month_to=through, months=1)
                span = through
            elif report.get("annual"):
                year = max(y["year"] for y in report["annual"]["years"])
                stats = annual_summary(
                    report,
                    json.loads(job["manifest"]),
                    params,
                    year,
                    year,
                    current_year=today.year,
                    quality=review_flags(report),
                )
                members = None
                window = dict(year_from=year, year_to=year)
                span = str(year) + "年"
            else:
                snapshots[identity] = None
                continue
            counts = sorted(
                (i for i in stats["items"] if i["count"] >= ACTIVE_MIN_COUNT),
                key=lambda i: (-i["count"], i["topic_no"]),
            )[:ACTIVE_TOP_N]
            names = {
                r["topic_no"]: r["label"]
                for r in db.execute(
                    "SELECT topic_no,label FROM analysis_topics WHERE job_id=?",
                    (identity,),
                )
            }
            snapshots[identity] = (
                stats,
                members,
                window,
                span,
                {i["topic_no"] for i in counts},
                names,
            )
        snapshot = snapshots[identity]
        if snapshot is None:
            continue
        stats, members, scope, span, active, names = snapshot
        signal = dict(
            state="outside_window",
            reason="已参与主题分析，但不在当前热点统计窗口" + span + "内。",
        )
        in_window = row["year"] == scope.get("year_from")
        if members is not None:
            member = members.get(row["paper_id"])
            in_window = bool(
                member
                and not member["excluded"]
                and member["month"] == scope["month_to"]
            )
            if member and not member["excluded"] and member["month"] is None:
                signal = dict(
                    state="date_unknown",
                    reason="已参与主题分析，但缺少可靠月份，未计入月度热点。",
                )
            elif member and member["excluded"]:
                signal = dict(
                    state="excluded",
                    reason="当前统计版按资料类型或重复规则排除了这条记录。",
                )
        item = next(
            (i for i in stats["items"] if i["topic_no"] == row["topic_no"]), None
        )
        if in_window and item:
            rising = item["delta_pp"] is not None and item["delta_pp"] > 0
            confirmed = rising or row["topic_no"] in active
            name = names[row["topic_no"]]
            signal = dict(
                state="confirmed" if confirmed else "analyzed",
                kind="rising" if rising else "active",
                batch_id=scope.get("stats_run", identity),
                release=identity,
                topic_label=name,
                window=span,
                count=item["count"],
                share=item["share"],
                delta_pp=item["delta_pp"],
                comparison_limited=stats.get("comparison_limited", False),
                href="#system-collection?"
                + urlencode(
                    dict(
                        series=row["series_id"],
                        release=identity,
                        topic=row["topic_no"],
                        **scope,
                    )
                ),
                reason=span
                + " · "
                + name
                + "："
                + str(item["count"])
                + "篇，占比"
                + format((item["share"] or 0) * 100, ".1f")
                + "%。"
                + (
                    "同一统计版内的占比上升；仍需结合主题与覆盖限制理解。"
                    if rising
                    else "活跃方向取本窗口论文量前三且至少5篇；这是方向标签，不是单篇质量评分。"
                )
                + (" 当前为样本分析。" if not stats["selection_complete"] else "")
                + (
                    " 统计限制：" + "；".join(stats.get("comparison_reasons", []))
                    if stats.get("comparison_reasons")
                    else ""
                ),
            )
        # 优先正向证据，其次已分析、缺月份及未覆盖；多系列取同级最新发布版。
        priority = {
            "confirmed": 5,
            "analyzed": 4,
            "date_unknown": 3,
            "excluded": 2,
            "outside_window": 1,
            "not_covered": 0,
        }
        existing = result[row["paper_id"]]
        if priority[signal["state"]] > priority[existing["state"]]:
            result[row["paper_id"]] = signal
    return result
