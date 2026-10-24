"""任务记录回收：停止关联执行、保留论文和文件；恢复时不会自动恢复采集。"""

import hashlib
import json, time, uuid
from .admin_history import parse_key
from . import admin_runs

TABLES = {
    "run": "admin_runs",
    "sync": "sync_jobs",
    "enrichment": "enrichment_jobs",
    "discovery": "discovery_jobs",
}


def related(db, key):
    """共享子任务的父操作也纳入预览，不能留下仍会控制已删除步骤的父操作。"""
    start = parse_key(key)
    edges = []
    for row in db.execute("SELECT run_id,kind,task_id FROM admin_run_tasks"):
        edges.append((("run", row[0]), (row[1], row[2])))
    for row in db.execute("SELECT * FROM admin_task_children"):
        edges.append(
            (
                (row["parent_kind"], row["parent_id"]),
                (row["child_kind"], row["child_id"]),
            )
        )
    for row in db.execute(
        "SELECT parent_sync_job,id FROM enrichment_jobs WHERE parent_sync_job IS NOT NULL"
    ):
        edges.append((("sync", row[0]), ("enrichment", row[1])))
    found = {start}
    pending = [start]
    while pending:
        node = pending.pop()
        for left, right in edges:
            candidate = right if left == node else left if right == node else None
            if candidate and candidate not in found:
                found.add(candidate)
                pending.append(candidate)
    rows = []
    for kind, identity in sorted(found):
        row = db.execute(
            "SELECT id,state FROM " + TABLES[kind] + " WHERE id=?", (identity,)
        ).fetchone()
        if not row:
            if (kind, identity) == start:
                raise ValueError("任务不存在")
            continue
        rows.append({"kind": kind, "id": identity, "state": row["state"]})
    return rows


def preview(db, key):
    nodes = related(db, key)
    return {
        "key": key,
        "preview_hash": hashlib.sha256(
            json.dumps([(n["kind"], n["id"]) for n in nodes]).encode()
        ).hexdigest(),
        "tasks": nodes,
        "count": len(nodes),
        "note": "停止并回收这些任务记录；保留论文、原始数据、PDF和已发布结果。关联自动更新关闭。",
    }


def request_delete(db, actor, key, confirmation, preview_hash=None):
    from .data_lifecycle import require_idle, log

    require_idle(db)
    if confirmation != "删除任务":
        raise ValueError("请确认“删除任务”；论文数据不会一并删除")
    nodes = related(db, key)
    if preview_hash is not None and preview_hash != preview(db, key)["preview_hash"]:
        raise ValueError("关联任务已变化，请重新查看删除预览")
    identity = uuid.uuid4().hex
    now = time.time()
    db.execute(
        "INSERT INTO lifecycle_jobs(id,actor,kind,state,action,params,summary,created,updated) VALUES(?,?,'task','queued','delete',?,?,?,?)",
        (
            identity,
            actor,
            json.dumps({"tasks": nodes}),
            json.dumps({"tasks": len(nodes), "note": "仅删除任务记录，论文和文件保留"}),
            now,
            now,
        ),
    )
    log(db, identity, "任务删除已排队，后台取得工作锁后执行")
    return {"id": identity, "state": "queued"}


def apply(db, job):
    from .data_lifecycle import log

    params = json.loads(job["params"])
    if job["action"] == "restore":
        rows = list(
            db.execute("SELECT * FROM deleted_tasks WHERE operation_id=?", (job["id"],))
        )
        if not rows:
            raise ValueError("任务已随论文库清理，请从相应数据回收记录恢复")
        # 新任务占用原范围时只允许保留回收记录，不能违反唯一活动任务约束。
        for row in rows:
            if row["kind"] == "sync":
                original = db.execute(
                    "SELECT plan_id FROM sync_jobs WHERE id=?", (row["task_id"],)
                ).fetchone()
                if not original:
                    raise ValueError("任务已随论文库清理，请从相应数据回收记录恢复")
                if db.execute(
                    "SELECT 1 FROM sync_jobs WHERE plan_id=? AND id!=? AND state NOT IN ('complete','cancelled')",
                    (original[0], row["task_id"]),
                ).fetchone():
                    raise ValueError("此范围已有新任务，请先停止新任务再恢复旧检查点")
        for row in rows:
            state = (
                row["old_state"]
                if row["old_state"] in admin_runs.TERMINAL
                else "paused"
            )
            db.execute(
                "UPDATE " + TABLES[row["kind"]] + " SET state=?,updated=? WHERE id=?",
                (state, time.time(), row["task_id"]),
            )
        db.execute("DELETE FROM deleted_tasks WHERE operation_id=?", (job["id"],))
        state = "restored"
        message = "任务记录已恢复；未完成任务仍暂停"
    else:
        for node in params["tasks"]:
            kind, identity = node["kind"], node["id"]
            current = db.execute(
                "SELECT state FROM " + TABLES[kind] + " WHERE id=?", (identity,)
            ).fetchone()
            if not current:
                continue
            db.execute(
                "INSERT OR IGNORE INTO deleted_tasks VALUES(?,?,?,?,?)",
                (kind, identity, job["id"], current["state"], time.time()),
            )
            db.execute(
                "UPDATE "
                + TABLES[kind]
                + " SET state='cancelled',message='管理员已删除任务；论文数据保留',updated=? WHERE id=?",
                (time.time(), identity),
            )
            if kind == "sync":
                db.execute(
                    "UPDATE sync_plans SET schedule_enabled=0 WHERE id=(SELECT plan_id FROM sync_jobs WHERE id=?)",
                    (identity,),
                )
        state = "trashed"
        message = "任务已停止并移入回收站，未删除论文或文件"
    db.execute(
        "UPDATE lifecycle_jobs SET state=?,updated=? WHERE id=?",
        (state, time.time(), job["id"]),
    )
    log(db, job["id"], message)
