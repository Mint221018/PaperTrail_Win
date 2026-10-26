"""有界发布检查点：来源分页、不可变批次回执与完整日期覆盖分别持久化。"""

import json
import time

PAGE_SIZE = 100
BATCH_PAGES = 10


def initialize(db):
    """只添加恢复字段；旧processing任务已抓完整窗口，迁移时保留该事实。"""
    fields = {
        "publish_rowid": "INTEGER NOT NULL DEFAULT 0",
        "fetch_complete": "INTEGER NOT NULL DEFAULT 0",
        "window_attempt": "INTEGER NOT NULL DEFAULT 0",
        "window_expected": "INTEGER",
        "batch_pages": "INTEGER NOT NULL DEFAULT 10",
    }
    columns = {r[1] for r in db.execute("PRAGMA table_info(sync_jobs)")}
    for name, definition in fields.items():
        if name not in columns:
            db.execute(f"ALTER TABLE sync_jobs ADD COLUMN {name} {definition}")
            if name == "fetch_complete":
                db.execute(
                    "UPDATE sync_jobs SET fetch_complete=1 WHERE state='processing' OR resume_state='processing'"
                )
    db.execute(
        """CREATE TABLE IF NOT EXISTS sync_publish_batches(
        id INTEGER PRIMARY KEY AUTOINCREMENT,job_id INTEGER NOT NULL REFERENCES sync_jobs(id),
        day TEXT NOT NULL,attempt INTEGER NOT NULL,first_page INTEGER NOT NULL,last_page INTEGER NOT NULL,
        page_count INTEGER NOT NULL,record_count INTEGER NOT NULL,state TEXT NOT NULL DEFAULT 'prepared',
        report TEXT,created REAL NOT NULL,completed REAL,UNIQUE(job_id,day,attempt,last_page))"""
    )
    # SQLite非唯一索引末尾隐含rowid，可按窗口和页位置直接定位，避免每批扫描/排序整窗响应。
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_sync_pages_window ON sync_pages(job_id,day)"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_sync_batch_job ON sync_publish_batches(job_id,day,state)"
    )


def pending_count(db, job):
    """计数只查SQLite索引，不反序列化整天响应。"""
    return db.execute(
        "SELECT count(*) FROM sync_pages WHERE job_id=? AND day=? AND rowid>?",
        (job["id"], job["day"], job["publish_rowid"]),
    ).fetchone()[0]


def ready(db, job):
    """已满批或抓取结束后的尾批可发布，旧缓存优先消化再请求下一页。"""
    return bool(job["fetch_complete"] or pending_count(db, job) >= job["batch_pages"])


def prepare(db, job):
    """先固定最多10页的范围，再离开事务运行Spark；重启始终使用原批次。"""
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    current = db.execute(
        "SELECT day,window_attempt FROM sync_jobs WHERE id=?", (job["id"],)
    ).fetchone()
    if (
        current["day"] != job["day"]
        or current["window_attempt"] != job["window_attempt"]
    ):
        raise ValueError("窗口已重读，旧批次不再准备")
    batch = db.execute(
        "SELECT * FROM sync_publish_batches WHERE job_id=? AND day=? AND attempt=? AND state='prepared' ORDER BY id LIMIT 1",
        (job["id"], job["day"], job["window_attempt"]),
    ).fetchone()
    if batch:
        rows = list(
            db.execute(
                "SELECT rowid,response FROM sync_pages WHERE job_id=? AND day=? AND rowid BETWEEN ? AND ? ORDER BY rowid",
                (job["id"], job["day"], batch["first_page"], batch["last_page"]),
            )
        )
        if len(rows) != batch["page_count"]:
            raise ValueError("待发布批次的来源页丢失，拒绝跳过")
    else:
        rows = list(
            db.execute(
                "SELECT rowid,response FROM sync_pages WHERE job_id=? AND day=? AND rowid>? ORDER BY rowid LIMIT ?",
                (
                    job["id"],
                    job["day"],
                    job["publish_rowid"],
                    min(BATCH_PAGES, job["batch_pages"]),
                ),
            )
        )
        if not rows:
            raise ValueError("缺少待发布来源页")
    pages = [json.loads(row[1]) for row in rows]
    lengths = [len(page["results"]) for page in pages]
    if any(n > PAGE_SIZE for n in lengths) or len(rows) > BATCH_PAGES:
        raise ValueError("来源页超过约定大小，拒绝无界处理")
    if not batch:
        identity = db.execute(
            "INSERT INTO sync_publish_batches(job_id,day,attempt,first_page,last_page,page_count,record_count,created) VALUES(?,?,?,?,?,?,?,?)",
            (
                job["id"],
                job["day"],
                job["window_attempt"],
                rows[0][0],
                rows[-1][0],
                len(rows),
                sum(lengths),
                time.time(),
            ),
        ).lastrowid
        batch = db.execute(
            "SELECT * FROM sync_publish_batches WHERE id=?", (identity,)
        ).fetchone()
    return dict(batch), pages


def commit(db, job, batch, result):
    """批次、聚合结果与队列检查点在同一事务提交；论文回执已由发布器原子保存。"""
    current = db.execute("SELECT * FROM sync_jobs WHERE id=?", (job["id"],)).fetchone()
    if (
        current["day"] != job["day"]
        or current["window_attempt"] != job["window_attempt"]
    ):
        raise ValueError("窗口已变化，不能确认旧批次")
    changed = db.execute(
        "UPDATE sync_publish_batches SET state='published',report=?,completed=? WHERE id=? AND state='prepared'",
        (json.dumps(result, ensure_ascii=False), time.time(), batch["id"]),
    ).rowcount
    if not changed:
        raise ValueError("批次已确认，拒绝重复累计")
    db.execute(
        "UPDATE sync_jobs SET publish_rowid=?,published=published+? WHERE id=?",
        (batch["last_page"], result["papers"], job["id"]),
    )
    # 摘要不携带每批上千个排除ID；那些明细保留在各批标准归档和逐批回执中。
    aggregate = {
        "batch": result["batch"],
        "batch_count": 0,
        "papers": 0,
        "added": 0,
        "updated": 0,
        "quarantined": 0,
        "identity_conflicts": 0,
        "screening": {"accept": 0, "exclude": 0, "review": 0, "date_unverified": 0},
    }
    previous = db.execute(
        "SELECT report FROM admin_sync_results WHERE job_id=? AND day=?",
        (job["id"], job["day"]),
    ).fetchone()
    # 确认批次与累计摘要同一事务，每批只做增量累加，不重复读取此前所有批次明细。
    if previous:
        saved = json.loads(previous[0])
        aggregate.update(
            {
                key: saved.get(key, 0)
                for key in ("batch_count", "papers", "added", "updated", "quarantined", "identity_conflicts")
            }
        )
        aggregate["screening"].update(saved.get("screening") or {})
    aggregate["batch_count"] += 1
    for key in ("papers", "added", "updated", "quarantined", "identity_conflicts"):
        aggregate[key] += result.get(key, 0)
    for key in aggregate["screening"]:
        aggregate["screening"][key] += (result.get("screening") or {}).get(key, 0)
    db.execute(
        "INSERT OR REPLACE INTO admin_sync_results VALUES(?,?,?)",
        (job["id"], job["day"], json.dumps(aggregate, ensure_ascii=False)),
    )
    return aggregate


def history(db, job_id, offset=0, limit=25):
    """管理员逐批分页查看结果；只返回摘要和规范存储位置，不加载来源全文。"""
    job_id, offset, limit = int(job_id), int(offset), int(limit)
    if offset < 0 or not 1 <= limit <= 100:
        raise ValueError("批次分页参数无效")
    if not db.execute("SELECT 1 FROM sync_jobs WHERE id=?", (job_id,)).fetchone():
        raise ValueError("任务不存在")
    rows = db.execute(
        "SELECT id,day,state,page_count,record_count,report,created,completed FROM sync_publish_batches WHERE job_id=? ORDER BY id DESC LIMIT ? OFFSET ?",
        (job_id, limit, offset),
    )
    return {
        "items": [
            {k: row[k] for k in row.keys() if k != "report"}
            | {"result": json.loads(row["report"]) if row["report"] else None}
            for row in rows
        ],
        "total": db.execute(
            "SELECT count(*) FROM sync_publish_batches WHERE job_id=?", (job_id,)
        ).fetchone()[0],
        "offset": offset,
        "limit": limit,
    }
