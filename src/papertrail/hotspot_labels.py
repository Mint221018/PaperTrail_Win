"""Project the default publication's direction ranking onto a page of papers."""

import json
from datetime import date
from urllib.parse import urlencode

from .hotspot_policy import default_publication
from .hotspot_statistics import summarize as annual_summary
from .monthly_hotspots import summarize as monthly_summary
from .topic_classification import classification_display_label
from .topic_quality import review_flags


def default_signal():
    return dict(state="not_covered", reason="这篇论文尚未归入默认热点分析版。")


def labels(db, paper_ids, *, today=None):
    """Read only the default version; membership in a time window is a separate fact."""
    today = today or date.today()
    identities = list(dict.fromkeys(paper_ids))
    result = {pid: default_signal() for pid in identities}
    if not identities or not db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='analysis_publications'"
    ).fetchone():
        return result
    source = default_publication(db, today=today)
    if not source:
        return result
    release = source["release"]
    run = source.get("stats_run")
    rows = db.execute(
        """SELECT m.paper_id,m.topic_no,t.label,i.year,w.month,w.excluded
           FROM json_each(?) ids
           CROSS JOIN analysis_members m ON m.job_id=? AND m.paper_id=ids.value
           JOIN analysis_topics t ON t.job_id=m.job_id AND t.topic_no=m.topic_no
           LEFT JOIN analysis_inputs i ON i.job_id=m.job_id AND i.paper_id=m.paper_id
           LEFT JOIN monthly_inputs w ON w.run_id=? AND w.paper_id=m.paper_id""",
        (json.dumps(identities), release, run),
    ).fetchall()
    if not rows:
        return result
    if run:
        history = json.loads(db.execute("SELECT report FROM monthly_runs WHERE id=?", (run,)).fetchone()[0])
        stats = monthly_summary(history, source["month_to"], source["months"], today=today)
        scope = {k: source[k] for k in ("stats_run", "month_to", "months")}
        span = stats["month_from"] + "至" + stats["month_to"] if source["months"] > 1 else source["month_to"]
        prior = stats["previous_from"] + "至" + stats["previous_to"] if source["months"] > 1 else stats["previous_to"]
        origin = {**scope, "period": "month", "release": release}
    else:
        job = db.execute("SELECT report,manifest,params FROM analysis_jobs WHERE id=?", (release,)).fetchone()
        report, manifest, params = (json.loads(x or "{}") for x in job)
        year = source["year_to"]
        stats = annual_summary(report, manifest, params, year, year,
                               current_year=today.year, quality=review_flags(report))
        scope = dict(year_from=year, year_to=year)
        sole_year = params['year_from'] == params['year_to']
        span = str(year) + "年"
        prior = str(stats["previous_to"]) + "年"
        origin = dict(period="year", release=release, **{"from": year, "to": year})
    items = {item["topic_no"]: item for item in stats["items"]}
    for row in rows:
        if run:
            if row["excluded"] == 1:
                membership = "excluded"
            elif row["excluded"] is None:
                membership = "not_in_snapshot"
            elif row["month"] is None:
                membership = "date_unknown"
            else:
                membership = ("included" if stats["month_from"] <= row["month"] <= stats["month_to"]
                              else "outside_window")
        else:
            member_year = row["year"] if row["year"] is not None else (year if sole_year else None)
            membership = ("date_unknown" if member_year is None else
                          "included" if member_year == year else "outside_window")
        item = items.get(row["topic_no"])
        if not item or item["share"] is None:
            result[row["paper_id"]] = dict(
                state="not_covered", membership=membership, window=span,
                reason=f"{source['name']} · {span}：该方向暂无可用统计。",
            )
            continue
        active, rising = item["is_active"], item["is_rising"]
        topic_label = classification_display_label(row["label"])
        reason = [f"{source['name']} · {span} · {topic_label}：{item['count']}篇，占比{item['share']:.2%}。"]
        if item["activity_rank"] is not None:
            reason.append(f"按篇数第{item['activity_rank']}。")
        if item["delta_pp"] is not None:
            reason.append(f"较{prior}变化{item['delta_pp']:+.2f}个百分点。")
        if item["growth_status"] == "newly_observed":
            reason.append("前期为零，本期为新观察。")
        elif item["growth_status"] == "small_sample":
            reason.append("样本较少，变化供参考。")
        if not stats["selection_complete"]:
            reason.append("当前为样本统计。")
        if stats["comparison_reasons"]:
            reason.append("统计限制：" + "；".join(stats["comparison_reasons"]) + "。")
        result[row["paper_id"]] = dict(
            state="confirmed" if active or rising else "analyzed",
            kind="rising" if rising else "active" if active else None,
            membership=membership, period=source["period"], batch_id=run or release,
            release=release, series=source["series"], topic_label=topic_label, window=span,
            count=item["count"], share=item["share"], delta_pp=item["delta_pp"],
            activity_rank=item["activity_rank"], is_active=active, is_rising=rising,
            comparison_limited=stats["comparison_limited"], reason="".join(reason),
            href="#system-collection?" + urlencode(dict(
                series=source["series"], release=release, topic=row["topic_no"], **scope,
                **{"hot_" + key: value for key, value in origin.items()},
            )),
        )
    return result
