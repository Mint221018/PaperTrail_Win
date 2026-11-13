"""可恢复数据管理作业：预览、跨存储回收、数据库提交、恢复和永久清理。"""

import json
import os
import sqlite3
import time
import uuid
from pathlib import Path

from .store import connect
from .runtime import project_root
from . import managed_storage as storage, data_retention as retention

FINAL = {"preview", "trashed", "restored", "purged"}
ACTIVE = {
    "scanning",
    "queued",
    "moving",
    "metadata",
    "compacting",
    "restore_queue",
    "restoring",
    "restore_cleaning",
    "purge_queue",
    "purging",
}


def initialize(db):
    for sql in (
        """CREATE TABLE IF NOT EXISTS lifecycle_jobs(id TEXT PRIMARY KEY,actor INTEGER NOT NULL,kind TEXT NOT NULL,
        state TEXT NOT NULL,action TEXT NOT NULL DEFAULT 'delete',params TEXT NOT NULL,summary TEXT NOT NULL DEFAULT '{}',
        backup_path TEXT,db_done INTEGER NOT NULL DEFAULT 0,error TEXT NOT NULL DEFAULT '',resume_state TEXT NOT NULL DEFAULT '',created REAL NOT NULL,updated REAL NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS lifecycle_files(id INTEGER PRIMARY KEY AUTOINCREMENT,operation_id TEXT NOT NULL,
        backend TEXT NOT NULL,path TEXT NOT NULL,trash TEXT NOT NULL,kind TEXT NOT NULL,bytes INTEGER NOT NULL,
        state TEXT NOT NULL DEFAULT 'pending',UNIQUE(operation_id,backend,path))""",
        "CREATE TABLE IF NOT EXISTS lifecycle_retained(operation_id TEXT NOT NULL,position INTEGER NOT NULL,path TEXT NOT NULL,reason TEXT NOT NULL,PRIMARY KEY(operation_id,position))",
        "CREATE TABLE IF NOT EXISTS lifecycle_targets(operation_id TEXT NOT NULL,paper_id TEXT NOT NULL,PRIMARY KEY(operation_id,paper_id))",
        "CREATE TABLE IF NOT EXISTS lifecycle_events(id INTEGER PRIMARY KEY,operation_id TEXT NOT NULL,message TEXT NOT NULL,created REAL NOT NULL)",
        "CREATE TABLE IF NOT EXISTS deleted_tasks(kind TEXT NOT NULL,task_id INTEGER NOT NULL,operation_id TEXT NOT NULL,old_state TEXT NOT NULL,created REAL NOT NULL,PRIMARY KEY(kind,task_id))",
        "CREATE TABLE IF NOT EXISTS retired_ingest_batches(batch TEXT PRIMARY KEY,operation_id TEXT NOT NULL)",
        """CREATE TABLE IF NOT EXISTS paper_memberships(plan_id INTEGER NOT NULL REFERENCES sync_plans(id),
        paper_id TEXT NOT NULL REFERENCES papers(paper_id),job_id INTEGER NOT NULL,PRIMARY KEY(plan_id,paper_id))""",
    ):
        db.execute(sql)
    # 新的cancelled是终止状态；只在旧索引未认识它时迁移，避免每次启动重建索引。
    for name, table, fields, condition in (
        (
            "one_active_plan_job",
            "sync_jobs",
            "plan_id",
            "state NOT IN ('complete','cancelled')",
        ),
        (
            "admin_run_active",
            "admin_runs",
            "actor,kind",
            "state NOT IN ('complete','completed_with_gaps','cancelled')",
        ),
        (
            "enrichment_active_scope",
            "enrichment_jobs",
            "scope_hash",
            "state NOT IN ('complete','completed_with_gaps','cancelled')",
        ),
    ):
        row = db.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (name,)
        ).fetchone()
        if row and "cancelled" not in row[0]:
            db.execute('DROP INDEX "' + name + '"')
            row = None
        if not row:
            db.execute(
                'CREATE UNIQUE INDEX "'
                + name
                + '" ON '
                + table
                + "("
                + fields
                + ") WHERE "
                + condition
            )


def log(db, identity, message):
    db.execute(
        "INSERT INTO lifecycle_events(operation_id,message,created) VALUES(?,?,?)",
        (identity, message, time.time()),
    )


def blocked(db):
    names = retention.tables(db)
    if "lifecycle_jobs" not in names:
        return False
    return bool(
        db.execute(
            "SELECT 1 FROM lifecycle_jobs WHERE (state IN ('queued','moving','metadata','compacting','restore_queue','restoring','restore_cleaning') OR (state='failed' AND action!='scan' AND (backup_path IS NOT NULL OR db_done=1 OR EXISTS(SELECT 1 FROM lifecycle_files f WHERE f.operation_id=lifecycle_jobs.id AND f.state='moved')))) LIMIT 1"
        ).fetchone()
    )


def blocked_check(database):
    with connect(database) as db:
        return blocked(db)


def require_idle(db):
    if blocked(db):
        raise ValueError("数据管理正在处理，请先完成或恢复该操作，再收录新数据")


def create_preview(db, actor, data):
    """请求仅排队；盘点在后台工作锁下执行，不在网页线程递归扫描大目录。"""
    require_idle(db)
    database = Path(db.execute("PRAGMA database_list").fetchone()[2]).resolve()
    if not database.is_relative_to(project_root().resolve()):
        raise ValueError("数据库不在当前项目中，请为隔离库设置独立项目目录")
    scope = data.get("scope", "all")
    if scope not in ("all", "plan", "papers"):
        raise ValueError("数据范围无效")
    params = {
        "scope": scope,
        "include_history": data.get("include_history", True),
        "include_reference": data.get("include_reference", False),
        "allow_collections": data.get("allow_collections", False),
    }
    if any(
        type(params[k]) is not bool
        for k in ("include_history", "include_reference", "allow_collections")
    ):
        raise ValueError("清理选项无效")
    if scope == "plan":
        params["plan_id"] = int(data.get("plan_id", 0))
    if scope == "papers":
        params["paper_ids"] = data.get("paper_ids")
    identity = uuid.uuid4().hex
    now = time.time()
    db.execute(
        "INSERT INTO lifecycle_jobs(id,actor,kind,state,action,params,created,updated) VALUES(?,?,'data','scanning','scan',?,?,?)",
        (identity, actor, json.dumps(params), now, now),
    )
    if scope == "all":
        db.execute(
            "INSERT INTO lifecycle_targets SELECT ?,paper_id FROM papers", (identity,)
        )
    else:
        db.executemany(
            "INSERT INTO lifecycle_targets VALUES(?,?)",
            [(identity, pid) for pid in retention.target_ids(db, params)],
        )
    log(db, identity, "已请求盘点；尚未删除文件或论文")
    return {"id": identity, "state": "scanning"}


def cancel_all(db):
    """不冒充成功：取消旧任务并关自动计划，不用complete掩盖未完成的日期。"""
    for table in ("sync_jobs", "enrichment_jobs", "discovery_jobs", "admin_runs"):
        db.execute(
            "UPDATE "
            + table
            + " SET state='cancelled',message='数据管理操作已停止本任务',updated=? WHERE state NOT IN ('complete','completed_with_gaps','cancelled')",
            (time.time(),),
        )
    if "admission_requests" in retention.tables(db):
        db.execute(
            "UPDATE admission_requests SET state='cancelled',message='数据管理已停止收录任务',updated=? WHERE state NOT IN ('pending','complete','rejected','cancelled')",
            (time.time(),),
        )
    if "citation_jobs" in retention.tables(db):
        db.execute(
            "UPDATE citation_jobs SET state='cancelled',message='数据管理已停止引用补全',updated=? WHERE state NOT IN ('complete','completed_with_gaps','cancelled')",
            (time.time(),),
        )
    if "naming_tasks" in retention.tables(db):
        db.execute("UPDATE naming_tasks SET state='cancelled',error='数据管理已停止命名任务',updated=? WHERE state IN ('queued','processing','waiting')", (time.time(),))
    db.execute("UPDATE sync_plans SET schedule_enabled=0")
    if "analysis_jobs" in retention.tables(db):
        db.execute(
            "UPDATE analysis_jobs SET state='cancelled',message='数据管理已停止分析',updated=? WHERE state IN ('queued','preparing','processing')",
            (time.time(),),
        )


def _other_operation_busy(db, identity):
    return db.execute(
        "SELECT 1 FROM lifecycle_jobs WHERE id!=? AND action!='scan' AND (state IN ('queued','moving','metadata','compacting','restore_queue','restoring','restore_cleaning') OR (state='failed' AND (backup_path IS NOT NULL OR db_done=1))) LIMIT 1",
        (identity,),
    ).fetchone()


def request_action(db, actor, identity, action, confirmation=""):
    job = db.execute("SELECT * FROM lifecycle_jobs WHERE id=?", (identity,)).fetchone()
    if not job:
        raise ValueError("数据管理记录不存在")
    if action in ("confirm", "restore", "retry") and _other_operation_busy(
        db, identity
    ):
        raise ValueError("另一个数据操作尚未完成，请先处理该操作")
    if action == "discard":
        if job["state"] != "preview":
            raise ValueError("只有未执行的预览可以放弃")
        db.execute("DELETE FROM lifecycle_targets WHERE operation_id=?", (identity,))
        db.execute(
            "UPDATE lifecycle_jobs SET state='restored',action='scan',updated=? WHERE id=?",
            (time.time(), identity),
        )
        log(db, identity, "已放弃预览，未删除任何数据")
        return {"id": identity, "state": "restored"}
    if action == "confirm":
        if job["state"] != "preview" or confirmation != "删除数据":
            raise ValueError("请查看完整预览并输入“删除数据”")
        summary = json.loads(job["summary"])
        params = json.loads(job["params"])
        if summary.get("protected_collections") and not params["allow_collections"]:
            raise ValueError(
                "有论文被个人集合使用，请明确选择是否一并移除集合条目，再重新预览"
            )
        if json.loads(job["params"]).get("marker") != retention.marker(db):
            raise ValueError("盘点后数据已变化，请重新盘点")
        require_idle(db)
        state, phase = "queued", "delete"
    elif action == "restore":
        if job["state"] not in ("trashed", "failed"):
            raise ValueError("仅可恢复已回收或中断的数据")
        if job["db_done"] == 2:
            raise ValueError("数据已恢复，快照清理尚未结束，请重试该步骤")
        if job["action"] == "purge":
            raise ValueError("永久清理已开始，不再允许恢复")
        require_idle(db) if job["state"] == "trashed" else None
        params = json.loads(job["params"])
        if job["db_done"] and params.get("scope") == "all":
            for table in params["cleared_tables"]:
                if db.execute('SELECT 1 FROM "' + table + '" LIMIT 1').fetchone():
                    raise ValueError("已有新数据，不能覆盖恢复；请先处理新数据")
        state, phase = "restore_queue", "restore"
    elif action == "purge":
        if job["kind"] == "task":
            raise ValueError("任务记录可恢复；本入口仅永久清理数据文件")
        if job["state"] != "trashed" or confirmation != "永久清理":
            raise ValueError("请确认回收内容并输入“永久清理”；该操作不可恢复")
        state, phase = "purge_queue", "purge"
    elif action == "retry":
        if job["state"] != "failed":
            raise ValueError("只有失败作业可以重试")
        state = job["resume_state"]
        phase = job["action"]
        if state not in ACTIVE:
            raise ValueError("缺少可恢复阶段，请重新盘点")
    else:
        raise ValueError("未知数据管理操作")
    db.execute(
        "UPDATE lifecycle_jobs SET state=?,action=?,error='',updated=? WHERE id=?",
        (state, phase, time.time(), identity),
    )
    log(
        db,
        identity,
        "管理员请求"
        + {"confirm": "删除", "restore": "恢复", "purge": "永久清理", "retry": "重试"}[
            action
        ],
    )
    return {"id": identity, "state": state}


def overview(db, query=None):
    query = query or {}
    offset = int(query.get("offset", ["0"])[0])
    limit = int(query.get("limit", ["20"])[0])
    if offset < 0 or not 1 <= limit <= 100:
        raise ValueError("分页无效")
    jobs = []
    for row in db.execute(
        "SELECT * FROM lifecycle_jobs ORDER BY created DESC LIMIT ? OFFSET ?",
        (limit, offset),
    ):
        item = {
            k: row[k]
            for k in (
                "id",
                "kind",
                "state",
                "action",
                "error",
                "created",
                "updated",
                "db_done",
            )
        }
        item["summary"] = json.loads(row["summary"])
        jobs.append(item)
    return {
        "items": jobs,
        "total": db.execute("SELECT count(*) FROM lifecycle_jobs").fetchone()[0],
        "offset": offset,
        "limit": limit,
        "blocked": blocked(db),
        "paper_count": db.execute("SELECT count(*) FROM papers").fetchone()[0],
        "plans": [
            dict(r)
            for r in db.execute(
                "SELECT p.id,p.group_id,p.start_day,count(m.paper_id) AS papers FROM sync_plans p LEFT JOIN paper_memberships m ON m.plan_id=p.id GROUP BY p.id"
            )
        ],
        "deleted_tasks": [
            dict(r)
            for r in db.execute(
                "SELECT kind,task_id,created FROM deleted_tasks ORDER BY created DESC LIMIT 100"
            )
        ],
    }


def detail(db, identity, offset=0, limit=50, retained_offset=0):
    offset, limit, retained_offset = int(offset), int(limit), int(retained_offset)
    if retained_offset < 0 or offset < 0 or not 1 <= limit <= 100:
        raise ValueError("文件分页无效")
    row = db.execute("SELECT * FROM lifecycle_jobs WHERE id=?", (identity,)).fetchone()
    if not row:
        raise ValueError("数据管理记录不存在")
    return {
        "id": identity,
        "kind": row["kind"],
        "state": row["state"],
        "action": row["action"],
        "error": row["error"],
        "summary": json.loads(row["summary"]),
        "files": [
            dict(r)
            for r in db.execute(
                "SELECT backend,path,kind,bytes,state FROM lifecycle_files WHERE operation_id=? ORDER BY id LIMIT ? OFFSET ?",
                (identity, limit, offset),
            )
        ],
        "retained": [
            dict(r)
            for r in db.execute(
                "SELECT path,reason FROM lifecycle_retained WHERE operation_id=? ORDER BY position LIMIT 50 OFFSET ?",
                (identity, retained_offset),
            )
        ],
        "retained_offset": retained_offset,
        "retained_total": db.execute(
            "SELECT count(*) FROM lifecycle_retained WHERE operation_id=?", (identity,)
        ).fetchone()[0],
        "file_total": db.execute(
            "SELECT count(*) FROM lifecycle_files WHERE operation_id=?", (identity,)
        ).fetchone()[0],
        "offset": offset,
        "limit": limit,
        "events": [
            dict(r)
            for r in db.execute(
                "SELECT message,created FROM lifecycle_events WHERE operation_id=? ORDER BY id DESC LIMIT 30",
                (identity,),
            )
        ],
    }


def _state(db, identity, value, params=None):
    db.execute(
        "UPDATE lifecycle_jobs SET state=?,updated=?"
        + (",params=?" if params is not None else "")
        + " WHERE id=?",
        (
            value,
            time.time(),
            *([json.dumps(params)] if params is not None else []),
            identity,
        ),
    )


def step(database):
    """每步最多移动一个文件单元；主工作锁由调用方持有，失败可续做或回滚文件。"""
    with connect(database) as db:
        row = db.execute(
            "SELECT * FROM lifecycle_jobs WHERE state IN ("
            + ",".join("?" for _ in ACTIVE)
            + ") ORDER BY created LIMIT 1",
            tuple(ACTIVE),
        ).fetchone()
        if not row:
            return blocked(db)
        job = dict(row)
    from .enrichment_worker import active_leases

    if active_leases(database):
        return True
    try:
        from .ingest.pilot import exclusive_run

        # 引用队列有独立网络通道；先取得同库引用锁，防止扫描/回收与冻结归档交叉。
        # 两把锁均非阻塞且与引用工作器顺序一致，繁忙时让出本步，不能持写事务等网络。
        with (
            exclusive_run(Path(database).with_suffix(".citations.lock")),
            exclusive_run(project_root() / "data/pilot/.run.lock"),
        ):
            _advance(database, job)
    except RuntimeError as error:
        if "已有数据任务" in str(error):
            return True
        _fail(database, job, error)
    except Exception as error:
        _fail(database, job, error)
    return True


def _fail(database, job, error):
    with connect(database) as db:
        message = (
            str(error)
            if isinstance(error, (ValueError, RuntimeError))
            else "操作失败（" + type(error).__name__ + "），可重试或恢复"
        )
        db.execute(
            "UPDATE lifecycle_jobs SET state='failed',resume_state=?,error=?,updated=? WHERE id=?",
            (job["state"], message[:500], time.time(), job["id"]),
        )
        log(db, job["id"], message[:500])


def _advance(database, job):
    identity = job["id"]
    params = json.loads(job["params"])
    state = job["state"]
    if job["kind"] == "task":
        from .task_management import apply

        with connect(database) as db:
            apply(db, job)
        return
    folder = storage.local_path("data/recycle/" + identity, trash=True)
    if state == "scanning":
        with connect(database) as db:
            # 排队后可能又有合法数据写入，盘点时重新固定目标，避免清单少报实际删除范围。
            db.execute(
                "DELETE FROM lifecycle_targets WHERE operation_id=?", (identity,)
            )
            if params["scope"] == "all":
                db.execute(
                    "INSERT INTO lifecycle_targets SELECT ?,paper_id FROM papers",
                    (identity,),
                )
            else:
                db.executemany(
                    "INSERT INTO lifecycle_targets VALUES(?,?)",
                    [(identity, pid) for pid in retention.target_ids(db, params)],
                )
            if params["scope"] == "all":
                resources, unknown = storage.whole_library_resources(
                    params["include_history"], params["include_reference"]
                )
                retained = unknown
            else:
                resources, retained = retention.paper_files(db, identity)
            params["marker"] = retention.marker(db)
            protected = db.execute(
                "SELECT count(*) FROM collection_items WHERE paper_id IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?)",
                (identity,),
            ).fetchone()[0]
            summary = {
                "scope": params["scope"],
                "papers": db.execute(
                    "SELECT count(*) FROM lifecycle_targets WHERE operation_id=?",
                    (identity,),
                ).fetchone()[0],
                "history_entries": (
                    db.execute(
                        "SELECT count(*) FROM collection_snapshot_items WHERE paper_id IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?)",
                        (identity,),
                    ).fetchone()[0]
                    if "collection_snapshot_items" in retention.tables(db)
                    else 0
                ),
                "branch_draft_entries": (
                    db.execute(
                        "SELECT count(*) FROM collection_branch_items WHERE paper_id IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?)",
                        (identity,),
                    ).fetchone()[0]
                    if "collection_branch_items" in retention.tables(db)
                    else 0
                ),
                "protected_collections": protected,
                "allow_collections": params["allow_collections"],
                "files": len(resources),
                "local_bytes": sum(
                    r["bytes"] for r in resources if r["backend"] == "local"
                ),
                "hdfs_bytes": sum(
                    r["bytes"] for r in resources if r["backend"] == "hdfs"
                ),
                "retained": retained[:20],
                "retained_total": len(retained),
                "include_history": params["include_history"],
                "include_reference": params["include_reference"],
                "note": "先进入回收区；永久清理后才释放文件空间。大小为逻辑字节，不等于含副本/硬链接的真实占用。",
            }
            summary["pending_pages"] = (
                0
                if params["scope"] == "papers"
                else db.execute(
                    "SELECT count(*) FROM sync_pages"
                    + (
                        " WHERE job_id IN (SELECT id FROM sync_jobs WHERE plan_id=?)"
                        if params["scope"] == "plan"
                        else ""
                    ),
                    (params["plan_id"],) if params["scope"] == "plan" else (),
                ).fetchone()[0]
            )
            summary["database_bytes"] = Path(database).stat().st_size
            db.execute(
                "DELETE FROM lifecycle_retained WHERE operation_id=?", (identity,)
            )
            db.executemany(
                "INSERT INTO lifecycle_retained VALUES(?,?,?,?)",
                [
                    (identity, index, item["path"], item["reason"])
                    for index, item in enumerate(retained)
                ],
            )
            db.execute("DELETE FROM lifecycle_files WHERE operation_id=?", (identity,))
            for index, item in enumerate(resources):
                db.execute(
                    "INSERT INTO lifecycle_files(operation_id,backend,path,trash,kind,bytes) VALUES(?,?,?,?,?,?)",
                    (
                        identity,
                        item["backend"],
                        item["path"],
                        storage.destination(
                            item["backend"], identity, index, item["path"]
                        ),
                        item["kind"],
                        item["bytes"],
                    ),
                )
            db.execute(
                "UPDATE lifecycle_jobs SET summary=?,params=?,state='preview',updated=? WHERE id=?",
                (
                    json.dumps(summary, ensure_ascii=False),
                    json.dumps(params),
                    time.time(),
                    identity,
                ),
            )
            log(db, identity, "盘点完成，等待管理员确认；尚未删除")
        return
    if state == "queued":
        with connect(database) as db:
            if params["marker"] != retention.marker(db):
                raise ValueError("数据在确认后发生变化，请重新预览，尚未移动文件")
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o700)
        backup = folder / "metadata.db"
        if not backup.exists():
            temporary = folder / "metadata.partial.db"
            with (
                sqlite3.connect(database) as source,
                sqlite3.connect(temporary) as target,
            ):
                source.backup(target)
            temporary.chmod(0o600)
            temporary.replace(backup)
        with connect(database) as db:
            cancel_all(db)
            db.execute(
                "UPDATE lifecycle_jobs SET backup_path=? WHERE id=?",
                (str(backup.relative_to(project_root())), identity),
            )
            _state(db, identity, "moving")
            log(db, identity, "元数据快照已保存；已取消旧任务并关闭自动更新")
        return
    if state == "moving":
        with connect(database) as db:
            resource = db.execute(
                "SELECT * FROM lifecycle_files WHERE operation_id=? AND state IN ('pending','moving') ORDER BY id LIMIT 1",
                (identity,),
            ).fetchone()
        if resource:
            # 文件移动前先写日志状态；即使改名成功后进程退出，恢复也能辨认实际结果。
            with connect(database) as db:
                db.execute(
                    "UPDATE lifecycle_files SET state='moving' WHERE id=?",
                    (resource["id"],),
                )
            result = storage.move(
                resource["backend"], resource["path"], resource["trash"]
            )
            with connect(database) as db:
                db.execute(
                    "UPDATE lifecycle_files SET state=? WHERE id=?",
                    (result, resource["id"]),
                )
                log(
                    db,
                    identity,
                    resource["backend"]
                    + "："
                    + resource["path"]
                    + " → "
                    + ("已回收" if result == "moved" else "原位置已不存在，未计为释放"),
                )
        else:
            with connect(database) as db:
                _state(db, identity, "metadata")
        return
    if state == "metadata":
        with connect(database) as db:
            params["cleared_tables"] = retention.delete_metadata(db, identity, params)
            db.execute("UPDATE lifecycle_jobs SET db_done=1 WHERE id=?", (identity,))
            _state(db, identity, "compacting", params)
            log(db, identity, "文件回收完成，数据库关联已清理")
        return
    if state == "compacting":
        # DELETE后的空页不等于磁盘已释放；VACUUM整理当前投影，旧快照留回收区供恢复。
        with sqlite3.connect(database, timeout=15) as db:
            db.execute("VACUUM")
        with connect(database) as db:
            _state(db, identity, "trashed")
            log(db, identity, "删除完成，可恢复；永久清理单独确认")
        return
    if state == "restore_queue":
        # 先按持久化移动状态核对两侧位置，覆盖“改名成功、回执未写入”的崩溃窗口。
        with connect(database) as db:
            for resource in db.execute(
                "SELECT * FROM lifecycle_files WHERE operation_id=? AND state IN ('pending','moving','moved','restoring')",
                (identity,),
            ):
                original = storage.exists(resource["backend"], resource["path"])
                recycled = storage.exists(resource["backend"], resource["trash"])
                if original and recycled:
                    raise ValueError(
                        "原位置和回收区同时存在文件，拒绝覆盖：" + resource["path"]
                    )
                if resource["state"] == "moved" and original:
                    raise ValueError(
                        "原位置已有新文件，拒绝覆盖恢复：" + resource["path"]
                    )
                if recycled:
                    new_state = "moved"
                elif original:
                    new_state = (
                        "restored" if resource["state"] == "restoring" else "unchanged"
                    )
                elif resource["state"] in ("moved", "restoring"):
                    raise ValueError("回收文件缺失，无法完整恢复")
                else:
                    new_state = "missing"
                db.execute(
                    "UPDATE lifecycle_files SET state=? WHERE id=?",
                    (new_state, resource["id"]),
                )
            _state(db, identity, "restoring")
        return
    if state == "restoring":
        with connect(database) as db:
            resource = db.execute(
                "SELECT * FROM lifecycle_files WHERE operation_id=? AND state IN ('moved','restoring') ORDER BY id DESC LIMIT 1",
                (identity,),
            ).fetchone()
        if resource:
            # 先持久化恢复意图，防止改名成功、数据库回执未写入时被误判为新文件冲突。
            with connect(database) as db:
                db.execute(
                    "UPDATE lifecycle_files SET state='restoring' WHERE id=?",
                    (resource["id"],),
                )
            result = storage.move(
                resource["backend"], resource["trash"], resource["path"], restoring=True
            )
            if result != "moved":
                raise ValueError("回收文件缺失，不能声明完整恢复")
            with connect(database) as db:
                db.execute(
                    "UPDATE lifecycle_files SET state='restored' WHERE id=?",
                    (resource["id"],),
                )
        else:
            with connect(database) as db:
                if job["db_done"]:
                    retention.restore_metadata(
                        db,
                        identity,
                        params,
                        storage.local_path(job["backup_path"], trash=True),
                    )
                db.execute(
                    "UPDATE lifecycle_jobs SET db_done=2 WHERE id=?", (identity,)
                )
                _state(db, identity, "restore_cleaning")
                log(db, identity, "已恢复文件和相应数据；正在移除不再需要的恢复快照")
        return
    if state == "restore_cleaning":
        if job["backup_path"]:
            backup = storage.local_path(job["backup_path"], trash=True)
            if backup.exists():
                backup.unlink()
        with connect(database) as db:
            _state(db, identity, "restored")
            log(db, identity, "恢复完成，临时快照已清理；采集仍需人工启动")
        return
    if state in ("purge_queue", "purging"):
        with connect(database) as db:
            resource = db.execute(
                "SELECT * FROM lifecycle_files WHERE operation_id=? AND state='moved' ORDER BY id LIMIT 1",
                (identity,),
            ).fetchone()
        if resource:
            storage.purge(resource["backend"], resource["trash"], identity)
            with connect(database) as db:
                db.execute(
                    "UPDATE lifecycle_files SET state='purged' WHERE id=?",
                    (resource["id"],),
                )
                _state(db, identity, "purging")
        else:
            backup = (
                storage.local_path(job["backup_path"], trash=True)
                if job["backup_path"]
                else None
            )
            if backup and backup.exists():
                backup.unlink()
            with connect(database) as db:
                db.execute(
                    "DELETE FROM lifecycle_targets WHERE operation_id=?", (identity,)
                )
                _state(db, identity, "purged")
                log(db, identity, "回收文件与恢复快照已永久清理，不能恢复")
        return
