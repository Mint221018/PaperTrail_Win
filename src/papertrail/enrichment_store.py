"""补全队列仓储：冻结本轮论文与来源，逐项记录检查点，不混淆元数据日期进度。"""

import hashlib
import json
import re
import time

STAGES = ("arxiv", "references", "published")
AVAILABLE_STAGES = ("crossref", *STAGES)
TERMINAL = ("complete", "completed_with_gaps", "cancelled")
ITEM_STATES = ("complete", "missing", "unavailable", "needs_review", "failed")


def initialize(db):
    """初始化补全任务、不可变输入快照和事件表；不得在HTTP写事务中调用。"""
    db.executescript("""
        CREATE TABLE IF NOT EXISTS enrichment_jobs(
          id INTEGER PRIMARY KEY,actor INTEGER REFERENCES accounts(id),scope_hash TEXT NOT NULL,
          sources_json TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'queued',stage TEXT NOT NULL DEFAULT 'arxiv',
          next_run REAL NOT NULL DEFAULT 0,message TEXT NOT NULL DEFAULT '',created REAL NOT NULL,updated REAL NOT NULL,
          parent_sync_job INTEGER REFERENCES sync_jobs(id),archive_path TEXT,archive_state TEXT NOT NULL DEFAULT 'pending');
        CREATE INDEX IF NOT EXISTS enrichment_runnable ON enrichment_jobs(state,next_run);
        CREATE UNIQUE INDEX IF NOT EXISTS enrichment_active_scope ON enrichment_jobs(scope_hash)
          WHERE state NOT IN ('complete','completed_with_gaps','cancelled');
        CREATE TABLE IF NOT EXISTS enrichment_papers(
          job_id INTEGER NOT NULL REFERENCES enrichment_jobs(id),paper_id TEXT NOT NULL REFERENCES papers(paper_id),
          work_json TEXT,PRIMARY KEY(job_id,paper_id));
        CREATE TABLE IF NOT EXISTS enrichment_items(
          job_id INTEGER NOT NULL REFERENCES enrichment_jobs(id),paper_id TEXT NOT NULL REFERENCES papers(paper_id),
          stage TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'pending',reason TEXT NOT NULL DEFAULT '',
          attempts INTEGER NOT NULL DEFAULT 0,updated REAL NOT NULL,details TEXT NOT NULL DEFAULT '{}',retry INTEGER NOT NULL DEFAULT 0,
          PRIMARY KEY(job_id,paper_id,stage));
        CREATE TABLE IF NOT EXISTS enrichment_events(
          id INTEGER PRIMARY KEY,job_id INTEGER NOT NULL REFERENCES enrichment_jobs(id),event TEXT NOT NULL,created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS enrichment_inputs(
          paper_id TEXT PRIMARY KEY REFERENCES papers(paper_id),source_id TEXT NOT NULL,observed REAL NOT NULL,work_json TEXT NOT NULL);
    """)
    # 以论文为入口查询其阶段状态，不能只依赖job_id开头的任务主键。
    db.execute("CREATE INDEX IF NOT EXISTS enrichment_paper_stage ON enrichment_items(paper_id,stage,state)")
    columns = {r[1] for r in db.execute("PRAGMA table_info(enrichment_items)")}
    for name, definition in {
        "next_run": "REAL NOT NULL DEFAULT 0",
        "wait_state": "TEXT NOT NULL DEFAULT ''",
        "network_errors": "INTEGER NOT NULL DEFAULT 0",
    }.items():
        if name not in columns:
            db.execute(f"ALTER TABLE enrichment_items ADD COLUMN {name} {definition}")

    # 只新增内部书目阶段，保留管理员原先选择的来源和已完成任务历史。
    from .enrichment_ops import initialize as initialize_assets

    initialize_assets(db)
    from .ingest.bibliography import ensure_catalog
    from . import reference_queue, enrichment_metrics

    ensure_catalog(db)
    reference_queue.initialize(db)
    enrichment_metrics.initialize(db)
    from .managed_sources import initialize as initialize_sources

    initialize_sources(db)
    for name, definition in {
        "lease": "TEXT NOT NULL DEFAULT ''",
        "lease_pid": "INTEGER NOT NULL DEFAULT 0",
        "lease_until": "REAL NOT NULL DEFAULT 0",
    }.items():
        if name not in {
            r[1] for r in db.execute("PRAGMA table_info(enrichment_items)")
        }:
            db.execute(
                "ALTER TABLE enrichment_items ADD COLUMN " + name + " " + definition
            )
    for name, definition in {
        "archive_lease": "TEXT NOT NULL DEFAULT ''",
        "archive_pid": "INTEGER NOT NULL DEFAULT 0",
        "archive_until": "REAL NOT NULL DEFAULT 0",
    }.items():
        if name not in {r[1] for r in db.execute("PRAGMA table_info(enrichment_jobs)")}:
            db.execute(
                "ALTER TABLE enrichment_jobs ADD COLUMN " + name + " " + definition
            )
    db.execute(
        "CREATE TABLE IF NOT EXISTS reference_preparations(job_id INTEGER NOT NULL REFERENCES enrichment_jobs(id),paper_id TEXT NOT NULL REFERENCES papers(paper_id),PRIMARY KEY(job_id,paper_id))"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS enrichment_active_leases ON enrichment_items(lease_until) WHERE lease!=''"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS enrichment_frontier ON enrichment_items(job_id,state,stage,next_run)"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS paper_reference_source ON paper_references(source_paper_id)"
    )
    db.execute(
        """INSERT OR IGNORE INTO enrichment_items(job_id,paper_id,stage,updated)
        SELECT p.job_id,p.paper_id,'titles',? FROM enrichment_papers p JOIN enrichment_jobs j ON j.id=p.job_id
        WHERE j.state NOT IN ('complete','completed_with_gaps','cancelled')
        AND (EXISTS(SELECT 1 FROM enrichment_items i WHERE i.job_id=p.job_id AND i.stage IN ('references','crossref')))""",
        (time.time(),),
    )


def stages(values):
    """严格验证来源选择，返回固定流水线顺序；空数组表示只更新元数据。"""
    if not isinstance(values, list) or any(v not in AVAILABLE_STAGES for v in values):
        raise ValueError("请选择有效的补全来源")
    return [s for s in AVAILABLE_STAGES if s in values]


def remember(db, works):
    """按当前论文身份保存原始来源记录；不是论文内容版本，也不替换已创建任务的输入。"""
    for work in works:
        if not isinstance(work, dict) or not isinstance(work.get("id"), str):
            continue
        from .paper_repository import identity_for_source

        source_id = work.get("_openalex_record_id") or work["id"]
        pid = identity_for_source(db, source_id)
        if pid:
            db.execute(
                "INSERT OR REPLACE INTO enrichment_inputs VALUES(?,?,?,?)",
                (pid, source_id, time.time(), json.dumps({**work, "id": source_id})),
            )


def seed_inputs(db, paper_ids):
    """优先复用已持久化按日页面，不发请求；旧试点缓存由显式导入辅助函数加载。"""
    missing = {
        p
        for p in paper_ids
        if not db.execute(
            "SELECT 1 FROM enrichment_inputs WHERE paper_id=?", (p,)
        ).fetchone()
    }
    if not missing:
        return
    wanted = {
        r["source_record_id"]
        for r in db.execute("SELECT paper_id,source_record_id FROM papers")
        if r["paper_id"] in missing
    }
    # 只读取报告明确关联的旧试点目录，不递归扫描用户文件或发300次重复元数据请求。
    report = db.execute("SELECT value FROM metadata WHERE key='report'").fetchone()
    batch = json.loads(report[0]).get("batch_id") if report else None
    if (
        wanted
        and isinstance(batch, str)
        and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", batch)
    ):
        from .runtime import project_root

        for path in (project_root() / "data/pilot" / batch / "metadata").glob("*.json"):
            saved = json.loads(path.read_text())
            if isinstance(saved, dict) and isinstance(saved.get("response"), dict):
                works = [
                    w
                    for w in saved["response"].get("results", [])
                    if w.get("id") in wanted
                ]
                remember(db, works)
                wanted.difference_update(w["id"] for w in works)
    # 新页面优先。遇到全部命中即停，避免每次任务反复扫描历史来源页。
    for row in db.execute("SELECT response FROM sync_pages ORDER BY rowid DESC"):
        response = json.loads(row[0])
        works = [w for w in response.get("results", []) if w.get("id") in wanted]
        remember(db, works)
        wanted.difference_update(w["id"] for w in works)
        if not wanted:
            break


def reusable_result(db, paper_id, stage, exclude_job=None):
    """元数据成功七天、来源缺失一天复用；文件须仍存在且指纹正确，失败不缓存为缺失。"""
    row = db.execute(
        "SELECT * FROM enrichment_items WHERE paper_id=? AND stage=?"
        + (" AND job_id!=?" if exclude_job else "")
        + " ORDER BY updated DESC,job_id DESC LIMIT 1",
        (paper_id, stage, exclude_job) if exclude_job else (paper_id, stage),
    ).fetchone()
    if not row or row["state"] not in ("complete", "missing", "unavailable"):
        return None
    if row["state"] == "complete" and stage in ("arxiv", "published"):
        table = "paper_assets" if stage == "arxiv" else "paper_publications"
        if db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
            from .local_documents import registered_pdf

            verified = registered_pdf(db, paper_id, stage)
            if not verified:
                return None
            artifact = json.loads(row["details"]).get("artifact")
            if artifact and artifact.get("sha256") != verified[1]:
                return None
    elif time.time() - row["updated"] >= (
        7 * 86400 if row["state"] == "complete" else 86400
    ):
        return None
    if stage == "references":
        latest = db.execute(
            (
                "SELECT work_json FROM enrichment_papers WHERE job_id=? AND paper_id=?"
                if exclude_job
                else "SELECT work_json FROM enrichment_inputs WHERE paper_id=?"
            ),
            (exclude_job, paper_id) if exclude_job else (paper_id,),
        ).fetchone()
        previous = db.execute(
            "SELECT work_json FROM enrichment_papers WHERE job_id=? AND paper_id=?",
            (row["job_id"], paper_id),
        ).fetchone()
        if (
            latest
            and previous
            and latest[0]
            and previous[0]
            and json.loads(latest[0]).get("referenced_works")
            != json.loads(previous[0]).get("referenced_works")
        ):
            return None
    return dict(row)


def last_complete(db, paper_id, stage):
    """保留旧调用名；仅成功可视为完成，缺失的短期复用另行判断。"""
    result = reusable_result(db, paper_id, stage)
    return bool(result and result["state"] == "complete")


def enqueue(
    db,
    actor,
    sources,
    limit=300,
    paper_ids=None,
    only_missing=True,
    parent_sync_job=None,
):
    """冻结选定论文/来源并排队；相同未完成范围只返回原任务，完成项不因重启重复执行。

    手动最多1000篇；自动按日任务可接收已发布的完整当天身份列表。only_missing过滤所有所选阶段均有有效结果的论文，并逐阶段复用；
    未尝试、缺失或失败均保留可解释检查。下载器仍会校验并复用真实缓存。
    """
    from .data_lifecycle import require_idle

    require_idle(db)
    selected = stages(sources)
    if not selected:
        raise ValueError("至少选择一个补全步骤")
    if (
        type(only_missing) is not bool
        or type(limit) is not int
        or not 1 <= limit <= 1000
    ):
        raise ValueError("每批数量应为1—1000，且仅补缺失开关必须有效")
    if paper_ids is None:
        # 重复点击默认批量启动时复用既有手动任务，不能因优先级变化悄悄创建另一批。
        for active in db.execute(
            "SELECT id FROM enrichment_jobs WHERE actor IS ? AND sources_json=? AND parent_sync_job IS NULL AND state NOT IN ('complete','completed_with_gaps','cancelled') ORDER BY id",
            (actor, json.dumps(selected)),
        ):
            previous = job_view(db, active[0])
            if previous["paper_count"] == limit:
                return previous
        # 优先从未进入补全队列的记录；稳定排序，下一批自然覆盖尚未处理的论文。
        rows = db.execute(
            """SELECT p.paper_id FROM papers p LEFT JOIN enrichment_items i ON i.paper_id=p.paper_id
          GROUP BY p.paper_id ORDER BY max(i.updated) IS NOT NULL,max(i.updated),p.publication_date DESC,p.paper_id"""
        ).fetchall()
        candidates = [r[0] for r in rows]
    else:
        if (
            not isinstance(paper_ids, list)
            or not paper_ids
            or len(paper_ids) > (100000 if parent_sync_job else 1000)
        ):
            raise ValueError("请选择1—1000篇论文")
        if any(not isinstance(p, str) for p in paper_ids):
            raise ValueError("论文身份无效")
        candidates = sorted(set(paper_ids))
        for pid in candidates:
            if not db.execute(
                "SELECT 1 FROM papers WHERE paper_id=?", (pid,)
            ).fetchone():
                raise ValueError("选择的论文不存在")
    papers = []
    for pid in candidates:
        if only_missing and all(
            reusable_result(db, pid, s)
            for s in selected
            + (
                ["titles"]
                if any(s in selected for s in ("crossref", "references"))
                else []
            )
        ):
            continue
        papers.append(pid)
        if not parent_sync_job and len(papers) >= limit:
            break
    if not papers:
        raise ValueError("当前范围没有需要补全的论文")
    signature = hashlib.sha256(
        json.dumps([actor, selected, sorted(papers)], separators=(",", ":")).encode()
    ).hexdigest()
    existing = db.execute(
        "SELECT id FROM enrichment_jobs WHERE scope_hash=? AND state NOT IN ('complete','completed_with_gaps','cancelled')",
        (signature,),
    ).fetchone()
    if existing:
        return job_view(db, existing[0])
    seed_inputs(db, papers)
    now = time.time()
    identity = db.execute(
        "INSERT INTO enrichment_jobs(actor,scope_hash,sources_json,stage,created,updated,parent_sync_job) VALUES(?,?,?,?,?,?,?)",
        (
            actor,
            signature,
            json.dumps(selected),
            selected[0],
            now,
            now,
            parent_sync_job,
        ),
    ).lastrowid
    for pid in papers:
        source = db.execute(
            "SELECT work_json FROM enrichment_inputs WHERE paper_id=?", (pid,)
        ).fetchone()
        db.execute(
            "INSERT INTO enrichment_papers VALUES(?,?,?)",
            (identity, pid, source[0] if source else None),
        )
        for stage in selected + (
            ["titles"] if any(s in selected for s in ("crossref", "references")) else []
        ):
            reused = reusable_result(db, pid, stage) if only_missing else None
            db.execute(
                "INSERT INTO enrichment_items(job_id,paper_id,stage,updated,state,reason,details,retry) VALUES(?,?,?,?,?,?,?,?)",
                (
                    identity,
                    pid,
                    stage,
                    reused["updated"] if reused else now,
                    reused["state"] if reused else "pending",
                    "复用已有结果：" + reused["reason"] if reused else "",
                    reused["details"] if reused else "{}",
                    int(not only_missing),
                ),
            )
    event(
        db,
        identity,
        f"已冻结{len(papers)}篇论文；依次补全所选来源，未公开的原文会记录原因",
    )
    return job_view(db, identity)


def event(db, job_id, message):
    """存储不含密钥、响应正文或URL参数的可读事件。"""
    db.execute(
        "INSERT INTO enrichment_events(job_id,event,created) VALUES(?,?,?)",
        (job_id, message, time.time()),
    )


def job_view(db, identity):
    """将持久化记录转换为页面协议，进度区分成功、缺失与失败。"""
    row = db.execute(
        "SELECT * FROM enrichment_jobs WHERE id=?", (int(identity),)
    ).fetchone()
    if not row:
        raise ValueError("补全任务不存在")
    job = dict(row)
    job.pop("scope_hash", None)
    job["sources"] = json.loads(job.pop("sources_json"))
    job["paper_count"] = db.execute(
        "SELECT count(*) FROM enrichment_papers WHERE job_id=?", (identity,)
    ).fetchone()[0]
    counts = {s: {} for s in job["sources"]}
    for item in db.execute(
        "SELECT stage,state,count(*) AS n FROM enrichment_items WHERE job_id=? GROUP BY stage,state",
        (identity,),
    ):
        counts.setdefault(item["stage"], {})[item["state"]] = item["n"]
    job["counts"] = counts
    job["total"] = sum(sum(c.values()) for c in counts.values())
    job["done"] = sum(
        n for c in counts.values() for state, n in c.items() if state != "pending"
    )
    job["failed"] = sum(c.get("failed", 0) for c in counts.values())
    job["missing"] = sum(
        c.get("missing", 0) + c.get("unavailable", 0) + c.get("needs_review", 0)
        for c in counts.values()
    )
    from . import reference_queue, enrichment_metrics

    job["bibliography"] = reference_queue.progress(db, identity)
    job["metrics"] = enrichment_metrics.summary(db, identity)
    job["timings"] = enrichment_metrics.timings(db, identity)
    job["finished_papers"] = db.execute(
        """SELECT count(*) FROM enrichment_papers p WHERE p.job_id=? AND NOT EXISTS
        (SELECT 1 FROM enrichment_items i WHERE i.job_id=p.job_id AND i.paper_id=p.paper_id AND i.state='pending')""",
        (identity,),
    ).fetchone()[0]
    job["lanes"] = [
        dict(r)
        for r in db.execute(
            "SELECT stage,count(*) n FROM enrichment_items WHERE job_id=? AND lease!='' GROUP BY stage",
            (identity,),
        )
    ]
    return job


def control(db, identity, action):
    """暂停不丢检查点；继续不清来源封锁；失败重试仅重置失败项。"""
    job = job_view(db, identity)
    if job["state"] == "cancelled":
        raise ValueError("任务已取消，请新建任务或恢复原记录")
    if action == "pause" and job["state"] not in TERMINAL:
        state, message = "paused", "已暂停新步骤；正在进行的请求或本地处理收尾后停止"
    elif action == "resume" and job["state"] not in TERMINAL:
        state, message = "queued", "管理员请求继续，仍遵守来源限速与额度恢复时间"
    elif action == "retry_failed":
        active = db.execute(
            """SELECT other.id FROM enrichment_jobs current JOIN enrichment_jobs other
          ON other.scope_hash=current.scope_hash WHERE current.id=? AND other.id!=current.id
          AND other.state NOT IN ('complete','completed_with_gaps','cancelled') LIMIT 1""",
            (identity,),
        ).fetchone()
        if active:
            raise ValueError(
                "相同范围已有未完成任务#" + str(active[0]) + "，请继续该任务"
            )
        count = db.execute(
            "UPDATE enrichment_items SET state='pending',retry=1,next_run=0,network_errors=0,wait_state='' WHERE job_id=? AND state='failed'",
            (identity,),
        ).rowcount
        if not count and job["archive_state"] != "failed":
            raise ValueError("没有失败项需要重试；来源缺失不等于运行失败")
        db.execute(
            """UPDATE reference_targets SET state='pending',errors=0,next_run=0,oa_checked=0
            WHERE state='failed' AND target_key IN (SELECT target_key FROM reference_tasks WHERE job_id=?)""",
            (identity,),
        )
        state, message = "queued", f"已重新排队{count}个失败项；成功项保留"
        db.execute(
            "UPDATE enrichment_jobs SET archive_state='pending',archive_path=NULL WHERE id=?",
            (identity,),
        )
    else:
        raise ValueError("此任务当前不支持该操作")
    db.execute(
        "UPDATE enrichment_jobs SET state=?,message=?,next_run=0,updated=? WHERE id=?",
        (state, message, time.time(), identity),
    )
    event(db, identity, message)
    return job_view(db, identity)


def detail(db, identity, offset=0, limit=3000):
    """返回有限大小的逐篇阶段结果；全部清单在归档与数据库中保留。"""
    offset, limit = int(offset), int(limit)
    if offset < 0 or not 1 <= limit <= 3000:
        raise ValueError("分页参数无效")
    job = job_view(db, identity)
    return {
        "job": job,
        "offset": offset,
        "limit": limit,
        "total": job["total"],
        "items": [
            dict(r)
            for r in db.execute(
                """SELECT i.paper_id,p.title,i.stage,i.state,i.reason,i.attempts,i.updated,i.next_run,i.wait_state
      FROM enrichment_items i JOIN papers p ON p.paper_id=i.paper_id WHERE job_id=?
      ORDER BY CASE i.state WHEN 'failed' THEN 0 WHEN 'pending' THEN 1 ELSE 2 END,i.paper_id,
      CASE i.stage WHEN 'crossref' THEN -1 WHEN 'arxiv' THEN 0 WHEN 'references' THEN 1 ELSE 2 END LIMIT ? OFFSET ?""",
                (identity, limit, offset),
            )
        ],
        "events": [
            dict(r)
            for r in db.execute(
                "SELECT * FROM enrichment_events WHERE job_id=? ORDER BY id DESC LIMIT 100",
                (identity,),
            )
        ],
    }


def coverage_metrics(db, publications=None):
    """只读覆盖统计，按当前论文去重；可复用已汇总的正式版状态。"""
    tables = {
        r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    coverage = {
        "papers": db.execute("SELECT count(*) FROM papers").fetchone()[0],
        "abstracts": db.execute(
            "SELECT count(*) FROM papers WHERE abstract IS NOT NULL AND trim(abstract)!=''"
        ).fetchone()[0],
        "reference_papers": 0,
        "reference_titles": 0,
        "arxiv_downloaded": 0,
        "published_downloaded": 0,
    }
    if "paper_references" in tables:
        coverage["reference_papers"] = db.execute(
            "SELECT count(DISTINCT source_paper_id) FROM paper_references"
        ).fetchone()[0]
        if "bibliographic_records" in tables:
            coverage["reference_titles"] = db.execute(
                "SELECT count(*) FROM paper_references r JOIN bibliographic_records b ON b.source_id=r.target_source_id WHERE b.title IS NOT NULL"
            ).fetchone()[0]
    if "paper_assets" in tables:
        coverage["arxiv_downloaded"] = db.execute(
            "SELECT count(*) FROM paper_assets WHERE status='complete'"
        ).fetchone()[0]
        coverage["unattempted_arxiv"] = (
            coverage["papers"]
            - db.execute("SELECT count(*) FROM paper_assets").fetchone()[0]
        )
    else:
        coverage["unattempted_arxiv"] = coverage["papers"]
    if publications is not None:
        coverage["published_downloaded"] = publications.get("complete", 0)
    elif "paper_publications" in tables:
        coverage["published_downloaded"] = db.execute(
            "SELECT count(*) FROM paper_publications WHERE json_extract(record_json,'$.download_status')='complete'"
        ).fetchone()[0]
    # 先构造已尝试集合，仅扫描一次步骤表；避免每篇论文相关子查询全表扫描。
    attempted = "SELECT paper_id FROM enrichment_items WHERE stage='arxiv' AND state!='pending'"
    if "paper_assets" in tables:
        attempted += " UNION SELECT paper_id FROM paper_assets"
    coverage["unattempted_arxiv"] = coverage["papers"] - db.execute(
        "SELECT count(*) FROM papers p JOIN (" + attempted + ") tried ON tried.paper_id=p.paper_id"
    ).fetchone()[0]
    return coverage


def overview(db):
    """兼容旧的完整补全接口；新控制台通过独立后台统计接口读取覆盖率。"""
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    coverage = coverage_metrics(db)
    status = (
        [dict(r) for r in db.execute("SELECT * FROM source_access ORDER BY source")]
        if "source_access" in tables
        else []
    )
    from . import enrichment_metrics

    return {
        "jobs": [
            job_view(db, r[0])
            for r in db.execute(
                "SELECT id FROM enrichment_jobs ORDER BY id DESC LIMIT 30"
            )
        ],
        "coverage": coverage,
        "source_status": status,
        "metrics": enrichment_metrics.summary(db),
    }


def enqueue_missing(db, actor, sources, paper_ids, parent_sync_job=None):
    """自动发现统一入口：全有有效结果时返回None，否则只安排尚需执行的步骤。"""
    selected = stages(sources)
    ids = sorted(set(paper_ids))
    if (
        not selected
        or not ids
        or all(reusable_result(db, pid, stage) for pid in ids for stage in selected)
    ):
        return None
    return enqueue(
        db,
        actor,
        selected,
        paper_ids=ids,
        only_missing=True,
        parent_sync_job=parent_sync_job,
    )
