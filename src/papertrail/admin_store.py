"""管理领域仓储：同步计划、检查点、任务、额度观测和审核修订分别持久化。"""

import json
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .auth import AccessError

# 按官方fields/17列出全部11个子领域；范围入口不等于全库覆盖承诺。
GROUPS = {
    0: "全部计算机（主要分类）",
    -1: "计算机相关（含次要主题）",
    1702: "人工智能",
    1703: "计算理论与数学",
    1704: "计算机图形学与计算机辅助设计",
    1705: "计算机网络与通信",
    1706: "计算机科学应用",
    1707: "计算机视觉与模式识别",
    1708: "硬件与体系结构",
    1709: "人机交互",
    1710: "信息系统",
    1711: "信号处理",
    1712: "软件",
}
ACTIVE = (
    "queued",
    "fetching",
    "processing",
    "waiting_quota",
    "waiting_source",
    "paused",
    "needs_auth",
    "failed",
)
REVIEW_FIELDS = {"title", "authors", "year", "venue", "abstract"}


def yesterday(now=None):
    """管理默认上界采用北京时间昨天；来源publication_date为日精度，不虚构时分秒。"""
    return (
        (now or datetime.now(ZoneInfo("Asia/Shanghai"))).date() - timedelta(days=1)
    ).isoformat()


def initialize(db):
    """建立本轮管理表；由服务初始化调用，不在业务事务中迁移。"""
    db.executescript("""
        CREATE TABLE IF NOT EXISTS sync_plans(id INTEGER PRIMARY KEY,source TEXT NOT NULL DEFAULT 'openalex',
          group_id INTEGER NOT NULL UNIQUE,start_day TEXT NOT NULL,completed_day TEXT,schedule_enabled INTEGER NOT NULL DEFAULT 0,
          lookback INTEGER NOT NULL DEFAULT 7,last_scheduled TEXT);
        CREATE TABLE IF NOT EXISTS sync_jobs(id INTEGER PRIMARY KEY,plan_id INTEGER NOT NULL REFERENCES sync_plans(id),
          start_day TEXT NOT NULL,end_day TEXT NOT NULL,day TEXT NOT NULL,cursor TEXT NOT NULL DEFAULT '*',
          state TEXT NOT NULL DEFAULT 'queued',resume_state TEXT NOT NULL DEFAULT 'fetching',next_run REAL NOT NULL DEFAULT 0,
          pages INTEGER NOT NULL DEFAULT 0,fetched INTEGER NOT NULL DEFAULT 0,published INTEGER NOT NULL DEFAULT 0,
          message TEXT NOT NULL DEFAULT '',created REAL NOT NULL,updated REAL NOT NULL,actor INTEGER REFERENCES accounts(id));
        CREATE UNIQUE INDEX IF NOT EXISTS one_active_plan_job ON sync_jobs(plan_id) WHERE state NOT IN ('complete','cancelled');
        CREATE TABLE IF NOT EXISTS sync_pages(job_id INTEGER NOT NULL REFERENCES sync_jobs(id),day TEXT NOT NULL,
          cursor TEXT NOT NULL,response TEXT NOT NULL,PRIMARY KEY(job_id,day,cursor));
        CREATE TABLE IF NOT EXISTS sync_days(plan_id INTEGER NOT NULL REFERENCES sync_plans(id),day TEXT NOT NULL,
          job_id INTEGER NOT NULL,state TEXT NOT NULL,batch TEXT,report TEXT NOT NULL,PRIMARY KEY(plan_id,day));
        CREATE TABLE IF NOT EXISTS sync_seen(job_id INTEGER NOT NULL,day TEXT NOT NULL,source_id TEXT NOT NULL,
          PRIMARY KEY(job_id,day,source_id));
        CREATE TABLE IF NOT EXISTS sync_events(id INTEGER PRIMARY KEY,job_id INTEGER NOT NULL,event TEXT NOT NULL,created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS source_budgets(source TEXT PRIMARY KEY,remaining REAL,reset_at REAL,blocked_until REAL NOT NULL DEFAULT 0,
          requests INTEGER NOT NULL DEFAULT 0,observed REAL,message TEXT NOT NULL DEFAULT '',next_request REAL NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS data_feedback(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES accounts(id),
          paper_id TEXT NOT NULL REFERENCES papers(paper_id),kind TEXT NOT NULL,field TEXT,note TEXT NOT NULL,evidence TEXT NOT NULL,
          state TEXT NOT NULL DEFAULT 'pending',decision TEXT,reviewer INTEGER REFERENCES accounts(id),created REAL NOT NULL,reviewed REAL);
        CREATE TABLE IF NOT EXISTS feedback_reviews(id INTEGER PRIMARY KEY,feedback_id INTEGER NOT NULL,
          previous_state TEXT NOT NULL,action TEXT NOT NULL,reason TEXT NOT NULL,reviewer INTEGER NOT NULL,created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS corrections(paper_id TEXT NOT NULL REFERENCES papers(paper_id),field TEXT NOT NULL,
          value TEXT NOT NULL,feedback_id INTEGER NOT NULL,PRIMARY KEY(paper_id,field));
        CREATE TABLE IF NOT EXISTS correction_history(id INTEGER PRIMARY KEY,feedback_id INTEGER NOT NULL,
          paper_id TEXT NOT NULL,field TEXT NOT NULL,before_value TEXT,after_value TEXT,reason TEXT NOT NULL,reviewer INTEGER NOT NULL,created REAL NOT NULL);
        INSERT OR IGNORE INTO source_budgets(source) VALUES('openalex');
    """)
    if "credential_owner" not in {
        r[1] for r in db.execute("PRAGMA table_info(sync_plans)")
    }:
        db.execute(
            "ALTER TABLE sync_plans ADD COLUMN credential_owner INTEGER REFERENCES accounts(id)"
        )
        # 旧计划仅迁入已知的最近发起人；没有记录时保留服务默认，不随意借用某个账户。
        db.execute(
            """UPDATE sync_plans SET credential_owner=(SELECT actor FROM sync_jobs
            WHERE plan_id=sync_plans.id AND actor IS NOT NULL ORDER BY id DESC LIMIT 1)"""
        )
    if "sources_json" not in {
        r[1] for r in db.execute("PRAGMA table_info(sync_plans)")
    }:
        # 旧计划保持仅元数据，迁移时不擅自启动历史论文下载。
        db.execute(
            "ALTER TABLE sync_plans ADD COLUMN sources_json TEXT NOT NULL DEFAULT '[]'"
        )
    if "sources_json" not in {r[1] for r in db.execute("PRAGMA table_info(sync_jobs)")}:
        db.execute(
            "ALTER TABLE sync_jobs ADD COLUMN sources_json TEXT NOT NULL DEFAULT '[]'"
        )
    from . import library_setup, paper_repository

    paper_repository.initialize(db)
    library_setup.initialize(db)
    from . import sync_batches

    sync_batches.initialize(db)
    from . import enrichment_store

    enrichment_store.initialize(db)
    from . import discovery

    discovery.initialize(db)
    from . import admin_runs

    admin_runs.initialize(db)
    from . import data_lifecycle

    data_lifecycle.initialize(db)
    from .topic_repository import initialize as initialize_topics

    initialize_topics(db)
    from .search_index import initialize as initialize_search

    initialize_search(db)
    from .citation_repository import initialize as initialize_citations

    initialize_citations(db)
    from .citation_tasks_store import initialize as initialize_citation_tasks

    initialize_citation_tasks(db)
    from .admission_store import initialize as initialize_admissions

    initialize_admissions(db)
    if "purpose" not in {r[1] for r in db.execute("PRAGMA table_info(sync_jobs)")}:
        db.execute(
            "ALTER TABLE sync_jobs ADD COLUMN purpose TEXT NOT NULL DEFAULT 'update'"
        )
    columns = {r[1] for r in db.execute("PRAGMA table_info(source_budgets)")}
    for name, definition in {
        "http_status": "INTEGER",
        "wait_state": "TEXT NOT NULL DEFAULT 'waiting_quota'",
    }.items():
        if name not in columns:
            db.execute(f"ALTER TABLE source_budgets ADD COLUMN {name} {definition}")
    # 迁入本轮早期已保存的审核决定；只迁已知最终字段，不编造此前处理过程。
    db.execute(
        """INSERT INTO feedback_reviews(feedback_id,previous_state,action,reason,reviewer,created)
        SELECT f.id,'unknown',f.state,f.decision,f.reviewer,f.reviewed FROM data_feedback f
        WHERE f.state!='pending' AND f.decision IS NOT NULL AND f.reviewer IS NOT NULL
        AND NOT EXISTS(SELECT 1 FROM feedback_reviews r WHERE r.feedback_id=f.id)"""
    )


def create_plan(db, group_id, start_day, sources=None):
    """按方向建立固定起点计划，重复提交返回已有一致配置。"""
    from .enrichment_store import STAGES, stages

    selected = stages([] if sources is None else sources)
    group_id = int(group_id)
    if (
        group_id not in GROUPS
        or not "2020-01-01" <= start_day <= yesterday()
        or date.fromisoformat(start_day).isoformat() != start_day
    ):
        raise ValueError("请选择有效方向及2020年至昨天之间的起始日期")
    db.execute(
        "INSERT OR IGNORE INTO sync_plans(group_id,start_day,sources_json) VALUES(?,?,?)",
        (group_id, start_day, json.dumps(selected)),
    )
    plan = db.execute(
        "SELECT * FROM sync_plans WHERE group_id=?", (group_id,)
    ).fetchone()
    if plan["start_day"] != start_day:
        raise ValueError("此方向已有计划，请沿用既定起点；历史补抓使用补抓日期操作")
    result = dict(plan)
    result["sources"] = json.loads(result.pop("sources_json"))
    return result


def enqueue(db, plan_id, actor, start=None, end=None, target=None, historical=False):
    """同一计划只允许一个未完成任务；回查不重置连续完成起点。"""
    from .data_lifecycle import require_idle

    require_idle(db)
    plan = db.execute("SELECT * FROM sync_plans WHERE id=?", (int(plan_id),)).fetchone()
    if not plan:
        raise ValueError("更新计划不存在")
    existing = db.execute(
        "SELECT * FROM sync_jobs WHERE plan_id=? AND state NOT IN ('complete','cancelled')",
        (plan["id"],),
    ).fetchone()
    if existing:
        return dict(existing)
    target = target or yesterday()
    end = end or target
    frontier = (
        date.fromisoformat(plan["completed_day"]) + timedelta(days=1)
        if plan["completed_day"]
        else date.fromisoformat(plan["start_day"])
    )
    start = (
        start
        or max(
            date.fromisoformat(plan["start_day"]),
            frontier - timedelta(days=plan["lookback"]),
        ).isoformat()
    )
    if (
        not ("2020-01-01" if historical else plan["start_day"])
        <= start
        <= end
        <= target
    ):
        raise ValueError("日期必须从计划起点至昨天，且开始不晚于结束")
    date.fromisoformat(start)
    date.fromisoformat(end)
    now = time.time()
    result = db.execute(
        "INSERT INTO sync_jobs(plan_id,start_day,end_day,day,created,updated,actor,sources_json) VALUES(?,?,?,?,?,?,?,?)",
        (plan["id"], start, end, start, now, now, actor, plan["sources_json"]),
    )
    if historical:
        db.execute(
            "UPDATE sync_jobs SET purpose='history' WHERE id=?", (result.lastrowid,)
        )
    from .library_setup import window_end

    db.execute(
        "UPDATE sync_jobs SET partition_mode=?,window_end=? WHERE id=?",
        (
            plan["partition_mode"],
            window_end(start, end, plan["partition_mode"]),
            result.lastrowid,
        ),
    )
    db.execute(
        "UPDATE sync_jobs SET screening_policy=?,source_type_filter=? WHERE id=?",
        (plan["screening_policy"], plan["source_type_filter"], result.lastrowid),
    )
    event(db, result.lastrowid, "任务已创建；包括近期回查，不表示上游绝无遗漏")
    return dict(
        db.execute("SELECT * FROM sync_jobs WHERE id=?", (result.lastrowid,)).fetchone()
    )


def event(db, job_id, message):
    """保存任务可读事件，不写入凭据。"""
    db.execute(
        "INSERT INTO sync_events(job_id,event,created) VALUES(?,?,?)",
        (job_id, message, time.time()),
    )


def control(db, job_id, action):
    """暂停、继续或重读当日，不绕过来源额度限制。"""
    # 操作前先取得写锁，使重读的检查、清理和尝试编号更新不可与批次准备穿插。
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    row = db.execute("SELECT * FROM sync_jobs WHERE id=?", (int(job_id),)).fetchone()
    if not row or row["state"] in ("complete", "cancelled"):
        raise ValueError("没有可操作的未完成任务")
    if action == "pause":
        db.execute(
            "UPDATE sync_jobs SET state='paused',updated=? WHERE id=?",
            (time.time(), row["id"]),
        )
    elif action == "restart_day":
        if row["state"] not in ("failed", "needs_auth", "paused"):
            raise ValueError("请先暂停任务，再重新读取当前日期")
        # 未确认批次可能已提交论文回执，须先继续完成确认，不能丢弃恢复依据。
        if db.execute(
            "SELECT 1 FROM sync_publish_batches WHERE job_id=? AND state='prepared'",
            (row["id"],),
        ).fetchone():
            raise ValueError(
                "当前批次尚未确认，请修复失败原因并继续完成该批次，再重读区间"
            )
        # 游标失效时从本日重取；既有论文、原始批次和逐批发布回执保留。
        db.execute(
            "DELETE FROM sync_pages WHERE job_id=? AND day=?", (row["id"], row["day"])
        )
        db.execute(
            "DELETE FROM sync_seen WHERE job_id=? AND day=?", (row["id"], row["day"])
        )
        db.execute(
            "UPDATE sync_jobs SET state='fetching',resume_state='fetching',cursor='*',publish_rowid=0,fetch_complete=0,window_expected=NULL,window_attempt=window_attempt+1,next_run=0,message='重新读取当前区间',updated=? WHERE id=?",
            (time.time(), row["id"]),
        )
    elif action == "resume":
        # 不清除数据源的额度封锁，管理员点继续也不能绕过来源限制。
        db.execute(
            "UPDATE sync_jobs SET state=resume_state,next_run=0,updated=? WHERE id=?",
            (time.time(), row["id"]),
        )
    else:
        raise ValueError("未知任务操作")
    event(
        db,
        row["id"],
        (
            "管理员暂停"
            if action == "pause"
            else (
                "重新读取当前日期的分页，既有发布保留"
                if action == "restart_day"
                else "管理员请求继续，仍遵守来源额度"
            )
        ),
    )


def advance(db, plan_id):
    """只沿连续、已发布的日期推进，不能用最大论文日期或后面成功的一天跳过缺口。"""
    plan = db.execute("SELECT * FROM sync_plans WHERE id=?", (plan_id,)).fetchone()
    day = (
        date.fromisoformat(plan["completed_day"]) + timedelta(days=1)
        if plan["completed_day"]
        else date.fromisoformat(plan["start_day"])
    )
    completed = plan["completed_day"]
    while db.execute(
        "SELECT 1 FROM sync_days WHERE plan_id=? AND day=? AND state='published'",
        (plan_id, day.isoformat()),
    ).fetchone():
        completed = day.isoformat()
        day += timedelta(days=1)
    db.execute("UPDATE sync_plans SET completed_day=? WHERE id=?", (completed, plan_id))


def effective_paper(db, paper):
    """叠加公共审核修订；原始采集值不覆盖，下一次来源更新不会吞掉人工决定。"""
    if "corrections" not in {
        r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }:
        return paper
    values = db.execute(
        "SELECT field,value FROM corrections WHERE paper_id=?", (paper["paper_id"],)
    ).fetchall()
    return {
        **paper,
        **{r["field"]: json.loads(r["value"]) for r in values},
        "has_correction": bool(values),
    }


def effective_view(db, *, index=None):
    """当前连接的临时只读视图，筛选和排序采用审核值，原始表继续保存来源值。"""
    if "corrections" not in {
        r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }:
        return "papers"
    columns = [r[1] for r in db.execute("PRAGMA table_info(papers)")]
    # 仅真正存在审核值的列需要覆盖。未修订的年份/场所应保留原列，
    # 让SQLite继续利用索引；每次检查当前事务，不缓存到进程导致修正失效。
    revised = {
        r[0] for r in db.execute("SELECT DISTINCT field FROM corrections")
    } & REVIEW_FIELDS
    if not revised:
        return "papers"
    expressions = [
        (
            (
                "COALESCE((SELECT json_extract(c.value,'$') FROM corrections c WHERE c.paper_id=p.paper_id AND c.field='"
                + c
                + "'),p."
                + c
                + ") AS "
                + c
            )
            if c in revised
            else "p." + c
        )
        for c in columns
    ]
    # 检索排序可选用受控的窄索引；其它用例仍由优化器选择，避免全局强制排序索引。
    if index is not None and index != "search_rank_columns":
        raise ValueError("不支持的书目索引")
    name = "effective_papers_ranked" if index else "effective_papers"
    definition = (
        "CREATE VIEW "
        + name
        + " AS SELECT "
        + ",".join(expressions)
        + " FROM papers p"
        + (" INDEXED BY " + index if index else "")
    )
    previous = db.execute(
        "SELECT sql FROM sqlite_temp_master WHERE type='view' AND name=?", (name,)
    ).fetchone()
    # 同一连接先读后审核时，新增/删除审核字段也必须立即反映，不能复用旧投影。
    if not previous or previous[0] != definition:
        db.execute("DROP VIEW IF EXISTS temp." + name)
        db.execute(definition.replace("CREATE VIEW", "CREATE TEMP VIEW", 1))
    return name


def feedback(db, user, data):
    """保存登录用户的问题、字段和核对依据，返回反馈ID。"""
    pid, note = data.get("paper_id"), data.get("note", "")
    if not db.execute("SELECT 1 FROM papers WHERE paper_id=?", (pid,)).fetchone():
        raise ValueError("论文不存在")
    if (
        not isinstance(note, str)
        or not 5 <= len(note.strip()) <= 1000
        or data.get("kind")
        not in ("metadata", "identity", "version", "reference", "link", "ccf")
    ):
        raise ValueError("请选择问题类型，并填写5—1000字说明")
    field = data.get("field") or None
    if field and field not in REVIEW_FIELDS:
        raise ValueError("不支持此字段")
    evidence = data.get("evidence", "")
    if not isinstance(evidence, str) or len(evidence) > 1000:
        raise ValueError("依据过长")
    row = db.execute(
        "INSERT INTO data_feedback(user_id,paper_id,kind,field,note,evidence,created) VALUES(?,?,?,?,?,?,?)",
        (user["id"], pid, data["kind"], field, note.strip(), evidence, time.time()),
    )
    return {"id": row.lastrowid}


def review(db, user, data):
    """人工审核采用一次性待办状态；并发重复处理不能覆盖之前决定。"""
    row = db.execute(
        "SELECT * FROM data_feedback WHERE id=?", (int(data["id"]),)
    ).fetchone()
    if not row or row["state"] not in ("pending", "verify"):
        raise ValueError("该反馈不存在或已处理")
    action, reason = data.get("action"), data.get("reason", "")
    if (
        action not in ("correct", "reject", "verify")
        or not isinstance(reason, str)
        or not 3 <= len(reason.strip()) <= 1000
    ):
        raise ValueError("请填写处理理由")
    db.execute(
        "UPDATE data_feedback SET state=?,decision=?,reviewer=?,reviewed=? WHERE id=? AND state IN ('pending','verify')",
        (action, reason, user["id"], time.time(), row["id"]),
    )
    db.execute(
        "INSERT INTO feedback_reviews(feedback_id,previous_state,action,reason,reviewer,created) VALUES(?,?,?,?,?,?)",
        (row["id"], row["state"], action, reason, user["id"], time.time()),
    )
    if action == "correct":
        field = row["field"]
        value = data.get("value")
        if field not in REVIEW_FIELDS:
            raise ValueError("此类问题须先核实身份或关系，本轮不支持直接自动合并")
        if field == "year":
            value = int(value)
            if not 1500 <= value <= date.today().year + 1:
                raise ValueError("年份无效")
        elif not isinstance(value, str) or not 1 <= len(value.strip()) <= (
            30000 if field == "abstract" else 2000
        ):
            raise ValueError("修正内容无效")
        if field == "authors":
            # papers.authors沿用序列化JSON字符串，不改变原有查询协议。
            value = json.dumps(
                [x.strip() for x in value.split("、") if x.strip()], ensure_ascii=False
            )
        paper = dict(
            db.execute(
                "SELECT * FROM papers WHERE paper_id=?", (row["paper_id"],)
            ).fetchone()
        )
        old = effective_paper(db, paper).get(field)
        db.execute(
            "INSERT OR REPLACE INTO corrections VALUES(?,?,?,?)",
            (row["paper_id"], field, json.dumps(value, ensure_ascii=False), row["id"]),
        )
        db.execute(
            "INSERT INTO correction_history(feedback_id,paper_id,field,before_value,after_value,reason,reviewer,created) VALUES(?,?,?,?,?,?,?,?)",
            (
                row["id"],
                row["paper_id"],
                field,
                json.dumps(old, ensure_ascii=False),
                json.dumps(value, ensure_ascii=False),
                reason,
                user["id"],
                time.time(),
            ),
        )
    return {"saved": True}
