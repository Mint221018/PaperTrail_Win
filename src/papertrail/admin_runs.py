"""一键操作的持久编排：复用原采集队列，每次只安排一个补全批次，不执行网络。"""

import json
import time
from datetime import datetime, timezone, timedelta
from . import admin_store, enrichment_store as enrich
from .store import connect

TERMINAL = ("complete", "completed_with_gaps", "cancelled")
DEFAULT_SOURCES = ["crossref", "arxiv", "references", "published"]


def initialize(db):
    """增量表不修改旧任务号；所有执行沿用原有来源限流与工作锁。"""
    for sql in (
        """CREATE TABLE IF NOT EXISTS admin_runs(id INTEGER PRIMARY KEY,actor INTEGER NOT NULL,kind TEXT NOT NULL,
          state TEXT NOT NULL DEFAULT 'queued',sources TEXT NOT NULL,target TEXT,total INTEGER NOT NULL DEFAULT 0,
          cursor TEXT NOT NULL DEFAULT '',processed INTEGER NOT NULL DEFAULT 0,message TEXT NOT NULL DEFAULT '',
          created REAL NOT NULL,updated REAL NOT NULL,next_run REAL NOT NULL DEFAULT 0)""",
        """CREATE UNIQUE INDEX IF NOT EXISTS admin_run_active ON admin_runs(actor,kind)
          WHERE state NOT IN ('complete','completed_with_gaps','cancelled')""",
        """CREATE TABLE IF NOT EXISTS admin_run_tasks(run_id INTEGER NOT NULL REFERENCES admin_runs(id),kind TEXT NOT NULL,
          task_id INTEGER NOT NULL,PRIMARY KEY(run_id,kind,task_id))""",
        """CREATE TABLE IF NOT EXISTS admin_run_papers(run_id INTEGER NOT NULL REFERENCES admin_runs(id),paper_id TEXT NOT NULL REFERENCES papers(paper_id),
          PRIMARY KEY(run_id,paper_id))""",
        """CREATE TABLE IF NOT EXISTS admin_preferences(actor INTEGER PRIMARY KEY,sources TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS admin_sync_results(job_id INTEGER NOT NULL,day TEXT NOT NULL,report TEXT NOT NULL,PRIMARY KEY(job_id,day))""",
        """CREATE TABLE IF NOT EXISTS admin_task_children(parent_kind TEXT NOT NULL,parent_id INTEGER NOT NULL,
          child_kind TEXT NOT NULL,child_id INTEGER NOT NULL,PRIMARY KEY(parent_kind,parent_id,child_kind,child_id))""",
    ):
        db.execute(sql)


def preferences(db, actor):
    """默认补全配置按管理员保存，已创建任务的来源不随设置变化。"""
    row = db.execute(
        "SELECT sources FROM admin_preferences WHERE actor=?", (actor,)
    ).fetchone()
    return json.loads(row[0]) if row else DEFAULT_SOURCES


def save_preferences(db, actor, values):
    selected = enrich.stages(values)
    if not selected:
        raise ValueError("至少保留一个补全来源")
    db.execute(
        "INSERT OR REPLACE INTO admin_preferences VALUES(?,?)",
        (actor, json.dumps(selected)),
    )
    return {"sources": selected}


def link_child(db, kind, identity, child_kind, child_id):
    """复用的子任务可以属于多个操作；关联不会改发起人、检查点或凭据。"""
    db.execute(
        "INSERT OR IGNORE INTO admin_task_children VALUES(?,?,?,?)",
        (kind, identity, child_kind, child_id),
    )


def children(db, kind, identity):
    """历史自动补全和新显式关联合并，稳定去重。"""
    pairs = {
        (r[0], r[1])
        for r in db.execute(
            "SELECT child_kind,child_id FROM admin_task_children WHERE parent_kind=? AND parent_id=?",
            (kind, identity),
        )
    }
    if kind == "sync":
        pairs.update(
            ("enrichment", r[0])
            for r in db.execute(
                "SELECT id FROM enrichment_jobs WHERE parent_sync_job=?", (identity,)
            )
        )
    return sorted(pairs)


def task(db, kind, identity):
    """统一步骤读取；ID必须与种类配对，避免旧队列编号互相冲突。"""
    table = {
        "sync": "sync_jobs",
        "enrichment": "enrichment_jobs",
        "discovery": "discovery_jobs",
    }[kind]
    row = db.execute("SELECT * FROM " + table + " WHERE id=?", (identity,)).fetchone()
    if not row:
        raise ValueError("任务不存在")
    return dict(row)


def descendants(db, roots):
    found = {}
    stack = list(roots)
    while stack:
        kind, identity = stack.pop()
        if (kind, identity) in found:
            continue
        found[kind, identity] = task(db, kind, identity)
        stack.extend(children(db, kind, identity))
    return found


def start(db, actor, kind):
    """重复点击只返回既有未结束操作；人工暂停不会被一次新点击悄悄恢复。"""
    if kind not in ("update", "enrich"):
        raise ValueError("请选择更新或补齐资料")
    existing = db.execute(
        "SELECT * FROM admin_runs WHERE actor=? AND kind=? AND state NOT IN ('complete','completed_with_gaps','cancelled')",
        (actor, kind),
    ).fetchone()
    if existing:
        return {"key": "run:" + str(existing["id"]), "reused": True}
    plans = (
        db.execute("SELECT * FROM sync_plans ORDER BY id").fetchall()
        if kind == "update"
        else []
    )
    if kind == "update" and not plans:
        raise ValueError("请先在数据源设置中保存研究范围")
    now = time.time()
    selected = (
        preferences(db, actor)
        if kind == "enrich"
        else enrich.stages(
            list(
                {
                    source
                    for plan in plans
                    for source in json.loads(plan["sources_json"])
                }
            )
        )
    )
    identity = db.execute(
        "INSERT INTO admin_runs(actor,kind,sources,target,created,updated) VALUES(?,?,?,?,?,?)",
        (
            actor,
            kind,
            json.dumps(selected),
            admin_store.yesterday() if kind == "update" else None,
            now,
            now,
        ),
    ).lastrowid
    if kind == "enrich":
        db.execute(
            "INSERT INTO admin_run_papers SELECT ?,paper_id FROM papers", (identity,)
        )
        count = db.execute(
            "SELECT count(*) FROM admin_run_papers WHERE run_id=?", (identity,)
        ).fetchone()[0]
        db.execute(
            "UPDATE admin_runs SET total=?,message=? WHERE id=?",
            (count, "已冻结现有论文范围，自动分批补齐", identity),
        )
    else:
        today = (
            datetime.now(timezone(timedelta(hours=8)))
            .replace(hour=0, minute=0, second=0, microsecond=0)
            .timestamp()
        )
        for plan in plans:
            # 同一天已完整回查的范围直接复用；没有回查的范围仍按原窗口补迟到数据。
            previous = db.execute(
                "SELECT id FROM sync_jobs WHERE plan_id=? AND state='complete' AND end_day>=? AND created>=? ORDER BY id DESC LIMIT 1",
                (plan["id"], admin_store.yesterday(), today),
            ).fetchone()
            if (
                previous
                and db.execute(
                    "SELECT 1 FROM sync_days WHERE plan_id=? AND state='removed' LIMIT 1",
                    (plan["id"],),
                ).fetchone()
            ):
                previous = None  # 删除后的缺口必须重新采集，不能复用旧完成任务。
            job = (
                {"id": previous[0]}
                if previous
                else admin_store.enqueue(db, plan["id"], actor)
            )
            db.execute(
                "INSERT OR IGNORE INTO admin_run_tasks VALUES(?,?,?)",
                (identity, "sync", job["id"]),
            )
        db.execute(
            "UPDATE admin_runs SET total=?,message=? WHERE id=?",
            (len(plans), "按已保存范围更新至昨日；已有任务与结果复用", identity),
        )
    return {"key": "run:" + str(identity), "reused": False}


def overall(states):
    """步骤完成、有缺项、暂停和来源等待分别表达，不能把缺项伪装失败。"""
    if not states:
        return "complete"
    for state in ("failed", "needs_auth", "paused"):
        if state in states:
            return state
    active = [s for s in states if s not in TERMINAL]
    if active:
        return (
            "working"
            if any(s not in ("waiting_source", "waiting_quota") for s in active)
            else ("waiting_quota" if "waiting_quota" in active else "waiting_source")
        )
    if "cancelled" in states:
        return "cancelled"
    return "completed_with_gaps" if "completed_with_gaps" in states else "complete"


def step(database):
    """每次只推进一个父操作；工作线程存续时继续，重启不丢冻结范围和批次位置。"""
    with connect(database) as db:
        row = db.execute(
            "SELECT * FROM admin_runs WHERE state NOT IN ('complete','completed_with_gaps','cancelled','paused','failed','needs_auth') ORDER BY updated,id LIMIT 1"
        ).fetchone()
        if not row:
            return False
        run = dict(row)
        roots = [
            (r[0], r[1])
            for r in db.execute(
                "SELECT kind,task_id FROM admin_run_tasks WHERE run_id=?", (run["id"],)
            )
        ]
        tasks = descendants(db, roots)
        state = overall([r["state"] for r in tasks.values()])
        if run["kind"] == "enrich" and all(
            r["state"] in TERMINAL for r in tasks.values()
        ):
            ids = [
                r[0]
                for r in db.execute(
                    "SELECT paper_id FROM admin_run_papers WHERE run_id=? AND paper_id>? ORDER BY paper_id LIMIT 300",
                    (run["id"], run["cursor"]),
                )
            ]
            if ids:
                job = enrich.enqueue_missing(
                    db, run["actor"], json.loads(run["sources"]), ids
                )
                if job:
                    db.execute(
                        "INSERT OR IGNORE INTO admin_run_tasks VALUES(?,?,?)",
                        (run["id"], "enrichment", job["id"]),
                    )
                db.execute(
                    "UPDATE admin_runs SET cursor=?,processed=processed+?,state='working',message=?,updated=? WHERE id=?",
                    (
                        ids[-1],
                        len(ids),
                        "已安排本批" + str(len(ids)) + "篇；有效步骤直接复用",
                        time.time(),
                        run["id"],
                    ),
                )
                return True
        until = min(
            (r["next_run"] for r in tasks.values() if r.get("next_run")), default=0
        )
        message = (
            "全部步骤已结束，仍有来源缺项"
            if state == "completed_with_gaps"
            else (
                "本次操作已完成；有效结果均已保存或复用"
                if state == "complete"
                else "步骤状态已保存，可在执行记录查看详情"
            )
        )
        db.execute(
            "UPDATE admin_runs SET state=?,message=?,next_run=?,updated=? WHERE id=?",
            (state, message, until, time.time(), run["id"]),
        )
    return True


def control_task(db, kind, identity, action):
    """复用原队列的控制规则，完成步骤不因父任务恢复而重新执行。"""
    row = task(db, kind, identity)
    if row["state"] == "cancelled":
        raise ValueError("任务已取消，请新建任务或从回收站恢复")
    if action == "pause" and row["state"] in (*TERMINAL, "paused"):
        return
    if action == "resume" and row["state"] not in ("paused", "needs_auth", "failed"):
        return
    if action == "retry_failed" and kind == "enrichment":
        if row["state"] == "failed" or enrich.job_view(db, identity)["failed"]:
            enrich.control(db, identity, "retry_failed")
        return
    if row["state"] in TERMINAL:
        return
    if kind == "sync":
        admin_store.control(
            db, identity, "resume" if action == "retry_failed" else action
        )
    elif kind == "enrichment":
        enrich.control(db, identity, action)
    else:
        from .discovery import control

        control(db, identity, "resume" if action == "retry_failed" else action)


def control(db, kind, identity, action):
    """控制一个操作及其关联步骤；不清除来源限流，也不重置已完成范围。"""
    if action not in ("pause", "resume", "retry_failed"):
        raise ValueError("不支持的任务操作")
    if kind == "run":
        run = db.execute("SELECT * FROM admin_runs WHERE id=?", (identity,)).fetchone()
        if not run:
            raise ValueError("任务不存在")
        if run["state"] == "cancelled":
            raise ValueError("任务已取消，不能直接重新执行")
        if run["state"] in TERMINAL and action != "retry_failed":
            raise ValueError("已结束任务不能暂停或继续")
        roots = [
            (r[0], r[1])
            for r in db.execute(
                "SELECT kind,task_id FROM admin_run_tasks WHERE run_id=?", (identity,)
            )
        ]
        linked = descendants(db, roots)
        if action == "retry_failed" and not any(
            row["state"] == "failed"
            or (kind_ == "enrichment" and enrich.job_view(db, id_)["failed"])
            for (kind_, id_), row in linked.items()
        ):
            raise ValueError("没有需要重试的失败项")
        for (child_kind, child_id), row in linked.items():
            control_task(db, child_kind, child_id, action)
        db.execute(
            "UPDATE admin_runs SET state=?,updated=? WHERE id=?",
            ("paused" if action == "pause" else "queued", time.time(), identity),
        )
    else:
        for (child_kind, child_id), row in descendants(db, [(kind, identity)]).items():
            control_task(db, child_kind, child_id, action)
    return {"saved": True}
