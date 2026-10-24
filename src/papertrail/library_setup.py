"""论文库建立与日期分区规则；首次建库不依赖已有论文、试验计划或目录快照。"""

import calendar
import json
import time
from datetime import date, timedelta

from . import admin_store as repo, enrichment_store


def initialize(db):
    """旧任务保留日分区；新建库使用月分区，检查点随任务持久化。"""
    additions = {
        "sync_plans": {
            "partition_mode": "TEXT NOT NULL DEFAULT 'day'",
            "screening_policy": "TEXT NOT NULL DEFAULT 'legacy'",
            "source_type_filter": "INTEGER NOT NULL DEFAULT 0",
            "baseline_end": "TEXT",
            "history_day": "TEXT",
            "history_checked_at": "REAL",
            "next_history_at": "REAL NOT NULL DEFAULT 0",
        },
        "sync_jobs": {
            "partition_mode": "TEXT NOT NULL DEFAULT 'day'",
            "screening_policy": "TEXT NOT NULL DEFAULT 'legacy'",
            "source_type_filter": "INTEGER NOT NULL DEFAULT 0",
            "window_end": "TEXT",
        },
    }
    for table, fields in additions.items():
        columns = {r[1] for r in db.execute("PRAGMA table_info(" + table + ")")}
        for name, definition in fields.items():
            if name not in columns:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")


def window_end(start, end, mode):
    """包含首尾日期；月末分区不跨月，下一分区从已提交末日的次日开始。"""
    if mode == "day":
        return start
    day = date.fromisoformat(start)
    month_end = day.replace(day=calendar.monthrange(day.year, day.month)[1])
    return min(month_end.isoformat(), end)


def establish(db, actor, data):
    """保存从零建库的范围与年份并排队；重复提交复用计划，不重置完成进度。

    不在请求内采集。来源范围是OpenAlex分类，补全选择不改变元数据覆盖口径。
    """
    group = data.get("group_id", -1)
    year = data.get("start_year")
    automatic = data.get("automatic", True)
    if type(group) is not int or group not in repo.GROUPS:
        raise ValueError("请选择计算机论文范围")
    if type(year) is not int or not 2020 <= year <= int(repo.yesterday()[:4]):
        raise ValueError("起始年份应在2020年至当前年份之间")
    if type(automatic) is not bool:
        raise ValueError("每日更新开关无效")
    selected = enrichment_store.stages(data.get("sources", []))
    start = f"{year}-01-01"
    old = db.execute("SELECT * FROM sync_plans WHERE group_id=?", (group,)).fetchone()
    if old:
        different = (
            old["start_day"] != start or json.loads(old["sources_json"]) != selected
        )
        active = db.execute(
            "SELECT 1 FROM sync_jobs WHERE plan_id=? AND state NOT IN ('complete','cancelled')",
            (old["id"],),
        ).fetchone()
        members = db.execute(
            "SELECT 1 FROM paper_memberships WHERE plan_id=? LIMIT 1", (old["id"],)
        ).fetchone()
        if different:
            if active or members or old["completed_day"]:
                raise ValueError(
                    "该范围仍有任务或数据；请先在数据管理中处理，再修改首次配置"
                )
            db.execute(
                "UPDATE sync_plans SET start_day=?,sources_json=?,baseline_end=?,history_day=?,partition_mode='month',screening_policy='papers-v1',source_type_filter=1,schedule_enabled=?,credential_owner=? WHERE id=?",
                (
                    start,
                    json.dumps(selected),
                    repo.yesterday(),
                    start,
                    int(automatic),
                    actor,
                    old["id"],
                ),
            )
        job = db.execute(
            "SELECT id,state FROM sync_jobs WHERE plan_id=? ORDER BY id DESC LIMIT 1",
            (old["id"],),
        ).fetchone()
        removed = db.execute(
            "SELECT 1 FROM sync_days WHERE plan_id=? AND state='removed' LIMIT 1",
            (old["id"],),
        ).fetchone()
        if (
            different
            or not job
            or job["state"] == "cancelled"
            or (job["state"] == "complete" and removed)
        ):
            renewed = repo.enqueue(db, old["id"], actor)
            db.execute(
                "UPDATE sync_jobs SET purpose='bootstrap' WHERE id=?", (renewed["id"],)
            )
            return {
                "key": "sync:" + str(renewed["id"]),
                "reused": False,
                "plan_id": old["id"],
            }
        return {"key": "sync:" + str(job["id"]), "reused": True, "plan_id": old["id"]}
    plan = repo.create_plan(db, group, start, selected)
    db.execute(
        """UPDATE sync_plans SET partition_mode='month',baseline_end=?,
        schedule_enabled=?,credential_owner=?,history_day=?,screening_policy='papers-v1',source_type_filter=1 WHERE id=?""",
        (repo.yesterday(), int(automatic), actor, start, plan["id"]),
    )
    job = repo.enqueue(db, plan["id"], actor)
    db.execute("UPDATE sync_jobs SET purpose='bootstrap' WHERE id=?", (job["id"],))
    repo.event(
        db,
        job["id"],
        "建立论文库：按月分区读取全部分页，历史完成后接每日更新；全文缺失不阻塞元数据入库",
    )
    return {"key": "sync:" + str(job["id"]), "reused": False, "plan_id": plan["id"]}


def baseline_ready(plan):
    """只有连续已发布日期覆盖固定建库终点时，才允许显示历史完成。"""
    return bool(
        plan["baseline_end"]
        and plan["completed_day"]
        and plan["completed_day"] >= plan["baseline_end"]
    )


def schedule_history(db, plan, actor, now=None):
    """免费接口不能按变更时间同步：每周轮查一个历史月份，补迟到与旧记录修订。

    此回查与每日新增日期水位分别记录；一个月份成功不能冒充全历史已刷新。
    """
    now = time.time() if now is None else now
    if not baseline_ready(plan) or plan["next_history_at"] > now:
        return None
    start = plan["history_day"] or plan["start_day"]
    if start > plan["completed_day"]:
        start = plan["start_day"]
    end = window_end(start, plan["completed_day"], "month")
    job = repo.enqueue(db, plan["id"], actor, start=start, end=end)
    db.execute("UPDATE sync_jobs SET purpose='recheck' WHERE id=?", (job["id"],))
    repo.event(
        db,
        job["id"],
        "历史轮查：" + start + "至" + end + "；补充来源迟到收录及旧论文修订",
    )
    return job


def finish_history(db, job):
    """成功后才移动轮查位置；失败或暂停不跳过月份。"""
    if job.get("purpose") == "recheck":
        db.execute(
            """UPDATE sync_plans SET history_day=?,history_checked_at=?,next_history_at=? WHERE id=?""",
            (
                (date.fromisoformat(job["end_day"]) + timedelta(days=1)).isoformat(),
                time.time(),
                time.time() + 7 * 86400,
                job["plan_id"],
            ),
        )
    elif job.get("purpose") == "bootstrap":
        db.execute(
            "UPDATE sync_plans SET next_history_at=?,last_scheduled=? WHERE id=?",
            (time.time() + 7 * 86400, job["end_day"], job["plan_id"]),
        )


def new_database(target, account_source=None):
    """建立空论文库；可明确保留旧库账号/凭据/预算，绝不复制论文或运行任务。

    仅供本机CLI初始化，拒绝覆盖任一已有目标。主密钥与账号密文必须一起转移。
    """
    import os
    import sqlite3
    from pathlib import Path
    from . import auth
    from .store import connect

    target = Path(target).resolve()
    if target.exists():
        raise FileExistsError("目标数据库已存在，拒绝覆盖；请选择新路径")
    source = Path(account_source).resolve() if account_source else None
    if source and (not source.is_file() or source == target):
        raise ValueError("账号来源必须是另一个已有数据库")
    target.parent.mkdir(parents=True, exist_ok=True)
    sidecars = []
    # 排他创建，两个初始化进程不能在检查“文件不存在”后同时接管同一目标。
    target.open("xb").close()
    try:
        with connect(target) as db:
            auth.initialize(db)
            repo.initialize(db)
            from .managed_sources import initialize as initialize_access

            initialize_access(db)
            if source:
                # 只读取白名单表；不会因新库建立把旧任务或旧论文悄悄启动。
                old = sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)
                try:
                    for table in (
                        "accounts",
                        "sessions",
                        "login_throttles",
                        "provider_credentials",
                        "source_budgets",
                        "source_access",
                        "admin_preferences",
                    ):
                        if not old.execute(
                            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                            (table,),
                        ).fetchone():
                            continue
                        columns = [
                            r[1] for r in db.execute("PRAGMA table_info(" + table + ")")
                        ]
                        columns = [
                            c
                            for c in columns
                            if c
                            in {
                                r[1]
                                for r in old.execute("PRAGMA table_info(" + table + ")")
                            }
                        ]
                        names = ",".join(columns)
                        rows = old.execute("SELECT " + names + " FROM " + table)
                        db.executemany(
                            "INSERT OR REPLACE INTO "
                            + table
                            + "("
                            + names
                            + ") VALUES("
                            + ",".join("?" for _ in columns)
                            + ")",
                            rows,
                        )
                    if (
                        db.execute("SELECT 1 FROM provider_credentials").fetchone()
                        and not source.with_name(source.stem + "-secrets.key").is_file()
                    ):
                        raise ValueError("账号来源缺少凭据主密钥，不能迁移API Key")
                finally:
                    old.close()
                for suffix in ("-secrets.key", "-admin.txt"):
                    original = source.with_name(source.stem + suffix)
                    if original.is_file():
                        destination = target.with_name(target.stem + suffix)
                        if destination.exists():
                            raise FileExistsError("目标凭据文件已存在，拒绝覆盖")
                        with destination.open("xb") as stream:
                            os.chmod(destination, 0o600)
                            stream.write(original.read_bytes())
                        sidecars.append(destination)
            db.execute(
                "INSERT INTO metadata VALUES('library_protocol',?)",
                (
                    json.dumps(
                        {
                            "schema_version": 1,
                            "created": time.time(),
                            "initial_papers": 0,
                        }
                    ),
                ),
            )
        auth.bootstrap(target)
        return {
            "database": str(target),
            "papers": 0,
            "plans": 0,
            "account_settings_retained": bool(source),
        }
    except Exception:
        target.unlink(missing_ok=True)
        for path in sidecars:
            path.unlink(missing_ok=True)
        raise
