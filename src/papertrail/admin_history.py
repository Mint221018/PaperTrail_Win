"""统一执行记录：旧队列原位映射，父操作包含子步骤，分页不丢历史。"""

import json
from datetime import date, datetime, timedelta, timezone
from . import admin_runs as runs, enrichment_store as enrich

PREFIXES = {"run", "sync", "enrichment", "discovery"}
LABELS = {
    "update": "更新最新论文",
    "enrich": "补齐缺失资料",
    "sync": "论文元数据更新",
    "enrichment": "资料补全",
    "discovery": "DBLP专题收录",
}


def parse_key(value):
    try:
        kind, identity = value.split(":")
        identity = int(identity)
        if kind not in PREFIXES or identity < 1:
            raise ValueError()
        return kind, identity
    except (ValueError, AttributeError):
        raise ValueError("任务标识无效")


def roots(db):
    """排除已归属父操作的步骤，旧来源任务和历史自动补全保持可达。"""
    attached = set()
    # 新建子步骤折叠进父操作；复用更早的独立任务不能抹掉其原始执行历史。
    for relation in db.execute(
        "SELECT t.kind,t.task_id,r.created FROM admin_run_tasks t JOIN admin_runs r ON r.id=t.run_id"
    ):
        child = runs.task(db, relation[0], relation[1])
        if child["created"] >= relation[2]:
            attached.add((relation[0], relation[1]))
    for relation in db.execute("SELECT * FROM admin_task_children"):
        parent = runs.task(db, relation["parent_kind"], relation["parent_id"])
        child = runs.task(db, relation["child_kind"], relation["child_id"])
        if child["created"] >= parent["created"]:
            attached.add((relation["child_kind"], relation["child_id"]))
    attached.update(
        ("enrichment", r[0])
        for r in db.execute(
            "SELECT id FROM enrichment_jobs WHERE parent_sync_job IS NOT NULL"
        )
    )
    values = [("run", dict(r)) for r in db.execute("SELECT * FROM admin_runs")]
    for kind, table in (
        ("sync", "sync_jobs"),
        ("enrichment", "enrichment_jobs"),
        ("discovery", "discovery_jobs"),
    ):
        values.extend(
            (kind, dict(r))
            for r in db.execute("SELECT * FROM " + table)
            if (kind, r["id"]) not in attached
        )
    deleted = {
        (r[0], r[1]) for r in db.execute("SELECT kind,task_id FROM deleted_tasks")
    }
    return [(kind, row) for kind, row in values if (kind, row["id"]) not in deleted]


def summary(db, kind, row):
    identity = row["id"]
    key = kind + ":" + str(identity)
    roots_ = (
        [
            (r[0], r[1])
            for r in db.execute(
                "SELECT kind,task_id FROM admin_run_tasks WHERE run_id=?", (identity,)
            )
        ]
        if kind == "run"
        else [(kind, identity)]
    )
    tasks = runs.descendants(db, roots_)
    counts = {
        "added": 0,
        "observed": 0,
        "failed": 0,
        "missing": 0,
        "reused": 0,
        "arxiv_files": 0,
        "published_files": 0,
        "processed": 0,
        "reused_tasks": 0,
        "quarantined": 0,
        "published_batches": 0,
        "filtered": 0,
        "needs_verification": 0,
        "identity_conflicts": 0,
    }
    sources = set(json.loads(row["sources"])) if kind == "run" else set()
    failed = False
    for (child_kind, child_id), task in tasks.items():
        if (
            kind == "run"
            and task["created"] < row["created"]
            and task["state"] in runs.TERMINAL
        ):
            counts["reused_tasks"] += 1
            continue  # 旧执行的新增/文件数不能记成本次重新取得。
        if kind == "run" and task["created"] < row["created"] and child_kind == "sync":
            counts["added"] = None
        if child_kind == "sync":
            sources.add("OpenAlex")
            reports = list(
                db.execute(
                    "SELECT report FROM admin_sync_results WHERE job_id=?", (child_id,)
                )
            )
            if not reports:
                reports = list(
                    db.execute(
                        "SELECT report FROM sync_days WHERE job_id=?", (child_id,)
                    )
                )
            if not reports and task["published"]:
                counts["added"] = None  # 旧任务被回查覆盖的明细不能反推新增数量。
                counts["observed"] += task["published"]
            for report in reports:
                data = json.loads(report[0])
                counts["published_batches"] += data.get("batch_count", 1)
                if counts["added"] is not None:
                    counts["added"] += data.get("added", 0)
                counts["observed"] += data.get("updated", 0)
                quality = data.get("screening") or {}
                counts["filtered"] += quality.get("exclude", 0)
                conflicts = data.get("identity_conflicts", 0)
                counts["identity_conflicts"] += conflicts
                counts["needs_verification"] += max(0, quality.get("review", 0) - conflicts)
                counts["quarantined"] += max(
                    0, data.get("quarantined", 0)
                    - quality.get("exclude", 0)
                    - max(quality.get("review", 0), conflicts)
                )
            sources.update(json.loads(task["sources_json"]))
            failed |= task["state"] == "failed"
        elif child_kind == "discovery":
            sources.add("DBLP")
            sources.update(json.loads(task["sources"]))
            if task["state"] == "complete":
                data = json.loads(task["message"])
                if counts["added"] is not None:
                    counts["added"] += data.get("added", 0)
                counts["observed"] += data.get("existing", 0)
            failed |= task["state"] == "failed"
        else:
            sources.update(json.loads(task["sources_json"]))
            for item in db.execute(
                "SELECT stage,state,reason,details FROM enrichment_items WHERE job_id=?",
                (child_id,),
            ):
                counts["processed"] += item["state"] != "pending"
                counts["failed"] += item["state"] == "failed"
                counts["missing"] += item["state"] in (
                    "missing",
                    "unavailable",
                    "needs_review",
                )
                reused = "复用" in item["reason"] or bool(
                    json.loads(item["details"]).get("reused")
                )
                counts["reused"] += reused
                if (
                    item["state"] == "complete"
                    and not reused
                    and item["stage"] in ("arxiv", "published")
                ):
                    counts[item["stage"] + "_files"] += 1
            failed |= task["state"] == "failed"
    if failed:
        counts["failed"] += 1
    if kind == "run":
        state = row["state"]
        name = LABELS[row["kind"]]
        scope = (
            (str(row["total"]) + "篇；已安排" + str(row["processed"]) + "篇")
            if row["kind"] == "enrich"
            else str(row["total"]) + "个范围，截至" + str(row["target"])
        )
    elif kind == "sync":
        state = runs.overall([r["state"] for r in tasks.values()])
        name = {
            "bootstrap": "建立论文库",
            "history": "补录历史论文",
            "recheck": "历史资料轮查",
        }.get(row.get("purpose"), LABELS[kind])
        plan = db.execute(
            "SELECT group_id FROM sync_plans WHERE id=?", (row["plan_id"],)
        ).fetchone()
        from .admin_store import GROUPS

        scope = (
            (GROUPS.get(plan[0], "既有范围") + " · " if plan else "")
            + row["start_day"]
            + "至"
            + row["end_day"]
        )
    elif kind == "discovery":
        state = runs.overall([r["state"] for r in tasks.values()])
        name = LABELS[kind]
        scope = row["query"] + " · 最多" + str(row["limit_count"]) + "条候选"
    else:
        state = row["state"]
        name = LABELS[kind]
        scope = (
            str(
                db.execute(
                    "SELECT count(*) FROM enrichment_papers WHERE job_id=?", (identity,)
                ).fetchone()[0]
            )
            + "篇"
        )
    result = {
        "key": key,
        "name": name,
        "kind": history_type(kind, row),
        "state": state,
        "scope": scope,
        "created": row["created"],
        "updated": row["updated"],
        "next_run": min(
            (r.get("next_run", 0) for r in tasks.values() if r.get("next_run")),
            default=0,
        ),
        "message": row.get("message", ""),
        "counts": counts,
        "sources": sorted(sources),
        "has_failed": bool(counts["failed"]),
        "progress": (
            (
                "当前区间："
                + row["day"]
                + "至"
                + (row.get("window_end") or row["day"])
                + "；累计读取（含重读）"
                + str(row["fetched"])
                + "条，入库处理"
                + str(row["published"])
                + "条；当前窗口已核对"
                + str(
                    db.execute(
                        "SELECT count(*) FROM sync_seen WHERE job_id=? AND day=?",
                        (row["id"], row["day"]),
                    ).fetchone()[0]
                )
                + "条；已发布"
                + str(counts["published_batches"])
                + "批"
            )
            if kind == "sync"
            else ""
        ),
    }
    result["controls"] = (
        []
        if state == "cancelled"
        else (
            (["retry_failed"] if result["has_failed"] else [])
            if state in runs.TERMINAL
            else (
                ["resume"]
                if state in ("paused", "needs_auth")
                else ["retry_failed"] if state == "failed" else ["pause"]
            )
        )
    )
    return result


def history_type(kind, row):
    """执行种类与底层队列种类分开，建库/补录/轮查可直接筛选。"""
    if kind == "run":
        return row["kind"]
    if kind == "sync" and row.get("purpose") in ("bootstrap", "history", "recheck"):
        return row["purpose"]
    return kind


def page(db, query):
    """按北京时间日历筛选。过滤发生在分页前，不用最近N条伪装完整历史。"""
    offset = int(query.get("offset", ["0"])[0])
    limit = int(query.get("limit", ["20"])[0])
    if offset < 0 or not 1 <= limit <= 100:
        raise ValueError("分页参数无效")
    kind = query.get("kind", [""])[0]
    state = query.get("state", [""])[0]
    source = query.get("source", [""])[0]
    if source not in (
        "",
        "OpenAlex",
        "DBLP",
        "crossref",
        "arxiv",
        "references",
        "published",
    ):
        raise ValueError("来源筛选无效")
    if kind not in (
        "",
        "update",
        "enrich",
        "sync",
        "bootstrap",
        "history",
        "recheck",
        "enrichment",
        "discovery",
    ) or state not in (
        "",
        "active",
        "complete",
        "completed_with_gaps",
        "cancelled",
        "failed",
        "paused",
        "waiting_quota",
        "waiting_source",
        "needs_auth",
    ):
        raise ValueError("筛选条件无效")
    zone = timezone(timedelta(hours=8))
    dates = {}
    for key in ("start", "end"):
        value = query.get(key, [""])[0]
        if value:
            day = date.fromisoformat(value)
            dates[key] = datetime.combine(day, datetime.min.time(), zone).timestamp()
    if len(dates) == 2 and dates["start"] > dates["end"]:
        raise ValueError("开始日期不能晚于结束日期")
    values = []
    for category, row in roots(db):
        if dates.get("start", 0) > row["created"] or (
            "end" in dates and row["created"] >= dates["end"] + 86400
        ):
            continue
        actual = history_type(category, row)
        if kind and actual != kind:
            continue
        item = summary(db, category, row)
        if source and source not in item["sources"]:
            continue
        if state and (
            item["state"] in runs.TERMINAL
            if state == "active"
            else item["state"] != state
        ):
            continue
        values.append(item)
    values.sort(key=lambda item: (item["created"], item["key"]), reverse=True)
    return {
        "items": values[offset : offset + limit],
        "total": len(values),
        "offset": offset,
        "limit": limit,
    }


def detail(db, key):
    kind, identity = parse_key(key)
    row = (
        dict(
            db.execute("SELECT * FROM admin_runs WHERE id=?", (identity,)).fetchone()
            or {}
        )
        if kind == "run"
        else runs.task(db, kind, identity)
    )
    if not row:
        raise ValueError("任务不存在")
    info = summary(db, kind, row)
    roots_ = (
        [
            (r[0], r[1])
            for r in db.execute(
                "SELECT kind,task_id FROM admin_run_tasks WHERE run_id=?", (identity,)
            )
        ]
        if kind == "run"
        else [(kind, identity)]
    )
    steps = []
    for (category, child_id), task in runs.descendants(db, roots_).items():
        child = summary(db, category, task)
        if category == "sync":
            child["batches"] = [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT report FROM admin_sync_results WHERE job_id=? ORDER BY day DESC LIMIT 100",
                    (child_id,),
                )
            ]
            recent = list(
                db.execute(
                    "SELECT id,day,state,page_count,record_count,report,created,completed FROM sync_publish_batches WHERE job_id=? ORDER BY id DESC LIMIT 100",
                    (child_id,),
                )
            )
            if recent:
                child["batches"] = [
                    {
                        **dict(row),
                        "result": json.loads(row["report"]) if row["report"] else None,
                    }
                    for row in recent
                ]
            child["batch_total"] = db.execute(
                "SELECT count(*) FROM sync_publish_batches WHERE job_id=?", (child_id,)
            ).fetchone()[0]
            child["events"] = [
                dict(r)
                for r in db.execute(
                    "SELECT event,created FROM sync_events WHERE job_id=? ORDER BY id DESC LIMIT 100",
                    (child_id,),
                )
            ]
        elif category == "enrichment":
            child["events"] = [
                dict(r)
                for r in db.execute(
                    "SELECT event,created FROM enrichment_events WHERE job_id=? ORDER BY id DESC LIMIT 100",
                    (child_id,),
                )
            ]
            child["archive_state"] = task["archive_state"]
            child["archive_path"] = task["archive_path"]
        else:
            child["events"] = []
            child["mode"] = task["mode"]
            child["snapshot"] = task["snapshot"]
            child["offset"] = task["offset"]
        steps.append(child)
    return {
        "task": info,
        "steps": steps,
        "parameters": {
            "sources": json.loads(
                row.get("sources") or row.get("sources_json") or "[]"
            ),
            "target": row.get("target"),
            "start": row.get("start_day"),
            "end": row.get("end_day"),
        },
    }
