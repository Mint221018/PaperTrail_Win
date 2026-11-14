"""Shared hotspot ranking, default-window selection and publication policy."""

import json
from datetime import date

from .auth import require_admin

ACTIVE_LIMIT = 3
ACTIVE_MIN_COUNT = 5
RISING_MIN_COUNT = 10
RISING_MIN_DELTA_PP = 0.5
DEFAULT_KEY = "default_hotspot_publication"


def rank_directions(result, *, complete_windows=True):
    """Keep all measured changes, while distinguishing the stricter public badges."""
    ranked = sorted(
        (item for item in result["items"] if item["count"] > 0),
        key=lambda item: (-item["count"], item["topic_no"]),
    )
    for item in result["items"]:
        item.update(activity_rank=None, is_active=False, is_rising=False)
    for rank, item in enumerate(ranked, 1):
        item["activity_rank"] = rank
        item["is_active"] = rank <= ACTIVE_LIMIT and item["count"] >= ACTIVE_MIN_COUNT
        item["is_rising"] = bool(
            complete_windows
            and result["comparison_allowed"]
            and item["previous_count"] is not None
            and min(item["previous_count"], item["count"]) >= RISING_MIN_COUNT
            and item["delta_pp"] is not None
            and round(item["delta_pp"], 10) >= RISING_MIN_DELTA_PP
        )
    result["ranking_rules"] = dict(
        active_limit=ACTIVE_LIMIT, active_min_count=ACTIVE_MIN_COUNT,
        rising_min_count=RISING_MIN_COUNT, rising_min_delta_pp=RISING_MIN_DELTA_PP,
    )
    return result


def default_month_window(months, *, today=None):
    """Use up to three consecutive observed months ending in a closed calendar month."""
    from .monthly_hotspots import shift

    cutoff = (today or date.today()).strftime("%Y-%m")
    observed = {row["month"] for row in months if row["eligible"] and row["month"] < cutoff}
    if not observed:
        return None
    end = max(observed)
    width = 1
    while width < 3 and shift(end, -width) in observed:
        width += 1
    return dict(month_to=end, months=width)


def _publications(db, *, release=None):
    """Read only published reports. Historical releases require an active public series."""
    sql = """SELECT s.id AS series, s.name, j.id AS release, j.params, j.report,
                    r.id AS stats_run, r.report AS monthly_report
             FROM analysis_publications p
             JOIN analysis_series s ON s.id=p.series_id
             JOIN analysis_jobs j ON j.series_id=s.id AND j.state='published'
             LEFT JOIN monthly_publications m ON m.job_id=j.id
             LEFT JOIN monthly_runs r ON r.id=m.run_id AND r.state='ready'
             WHERE """
    return db.execute(
        sql + ("j.id=?" if release else "j.id=p.job_id") + " ORDER BY p.published DESC,s.id",
        (release,) if release else (),
    )


def _source(db, row, *, stats_run=None, annual_only=False, today=None):
    report = json.loads(row["report"] or "{}")
    annual = (report.get("annual") or {}).get("years", [])
    monthly = None
    if not annual_only:
        monthly_id = row["stats_run"]
        monthly_report = row["monthly_report"]
        if stats_run and not monthly_id:
            return None
        if stats_run and stats_run != monthly_id:
            previous = db.execute(
                "SELECT report FROM monthly_runs WHERE id=? AND job_id=? AND state='ready'",
                (stats_run, row["release"]),
            ).fetchone()
            monthly_id = stats_run
            monthly_report = previous[0] if previous else None
        monthly = json.loads(monthly_report or "{}")
        if monthly.get("published_once"):
            window = default_month_window(monthly.get("months", []), today=today)
            if window:
                return dict(series=row["series"], name=row["name"], release=row["release"],
                            period="month", stats_run=monthly_id, **window)
        if stats_run:
            return None
    if annual:
        year = max(item["year"] for item in annual)
        return dict(series=row["series"], name=row["name"], release=row["release"],
                    period="year", year_from=year, year_to=year)
    return None


def _configured(db):
    row = db.execute("SELECT value FROM metadata WHERE key=?", (DEFAULT_KEY,)).fetchone()
    return json.loads(row[0]) if row else None


def _resolve(db, config, today=None):
    row = next(iter(_publications(db, release=config["release"])), None)
    if row is None or row["series"] != config["series"]:
        return None
    return _source(db, row, stats_run=config.get("stats_run"),
                   annual_only=config["period"] == "year", today=today)


def default_publication(db, *, today=None):
    """An explicit pin survives updates; withdrawn or invalidated releases fall back safely."""
    configured = _configured(db)
    if configured:
        pinned = _resolve(db, configured, today)
        if pinned:
            return {**pinned, "mode": "pinned"}
    candidates = []
    for row in _publications(db):
        source = _source(db, row, today=today)
        if source:
            params = json.loads(row["params"])
            # Prefer fresher data to publication time; a small preview cannot
            # displace a full series covering the same month or year.
            candidates.append((
                source["period"] == "month",
                source.get("month_to") or str(source["year_to"]),
                not bool(params.get("sample_size")),
                source.get("months", 0),
                source,
            ))
    if not candidates:
        return None
    source = max(candidates, key=lambda candidate: candidate[:-1])[-1]
    return {**source, "mode": "fallback" if configured else "automatic"}


def settings(db, user):
    """List current analysis/statistics pairs without reading or changing paper membership."""
    require_admin(user)
    options = []
    for row in _publications(db):
        source = _source(db, row)
        if source:
            options.append(source)
            if source["period"] == "month":
                annual = _source(db, row, annual_only=True)
                if annual:
                    options.append(annual)
    configured = _configured(db)
    if configured:
        pinned = _resolve(db, configured)
        if pinned and pinned not in options:
            options.insert(0, pinned)
    return dict(current=default_publication(db), configured=configured, options=options)


def set_default(db, user, data):
    """Atomically pin a published snapshot with an optimistic check against stale settings."""
    from .data_lifecycle import require_idle

    require_admin(user)
    require_idle(db)
    old = _configured(db)
    if "expected" not in data or data["expected"] != old:
        raise ValueError("默认热点已变化，请刷新后重试")
    target = data.get("selection")
    if target is None:
        db.execute("DELETE FROM metadata WHERE key=?", (DEFAULT_KEY,))
    else:
        if (not isinstance(target, dict) or target.get("period") not in ("year", "month")
            or not all(isinstance(target.get(k), str) and target[k] for k in ("series", "release"))
            or (target["period"] == "month"
                and not (isinstance(target.get("stats_run"), str) and target["stats_run"]))):
            raise ValueError("请选择一份已发布的热点统计")
        saved = {key: target[key] for key in ("series", "release", "period")}
        if target["period"] == "month":
            saved["stats_run"] = target["stats_run"]
        if _resolve(db, saved) is None:
            raise ValueError("所选统计未公开或没有可用窗口，请刷新后重试")
        db.execute(
            "INSERT INTO metadata(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (DEFAULT_KEY, json.dumps(saved)),
        )
    return settings(db, user)
