"""按需引用补全的持久边界；引用目录与主论文、个人集合成员分别保存。"""

import json
import time

ACTIVE = (
    "queued",
    "working",
    "waiting_quota",
    "waiting_source",
    "needs_auth",
    "paused",
    "failed",
    "limited",
    "archiving",
)


def initialize(db):
    """仅单条DDL，不隐式提交调用方事务，不扫描或迁移现有论文。"""
    for sql in (
        """CREATE TABLE IF NOT EXISTS citation_jobs(id TEXT PRIMARY KEY,actor INTEGER NOT NULL REFERENCES accounts(id),
        kind TEXT NOT NULL,label TEXT NOT NULL,collection_id INTEGER,branch_id TEXT,branch_generation INTEGER,
        params TEXT NOT NULL,signature TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'queued',next_run REAL NOT NULL DEFAULT 0,
        message TEXT NOT NULL DEFAULT '',seen_edges INTEGER NOT NULL DEFAULT 0,new_edges INTEGER NOT NULL DEFAULT 0,
        local_root TEXT,hdfs_root TEXT,archive_json TEXT,created REAL NOT NULL,updated REAL NOT NULL)""",
        "CREATE UNIQUE INDEX IF NOT EXISTS citation_active_signature ON citation_jobs(actor,signature) WHERE state NOT IN ('complete','completed_with_gaps','cancelled')",
        "CREATE INDEX IF NOT EXISTS citation_job_due ON citation_jobs(state,next_run,updated)",
        """CREATE TABLE IF NOT EXISTS citation_roots(job_id TEXT NOT NULL REFERENCES citation_jobs(id),
        source_id TEXT NOT NULL,paper_id TEXT,year INTEGER,PRIMARY KEY(job_id,source_id))""",
        "CREATE INDEX IF NOT EXISTS citation_root_paper ON citation_roots(paper_id,job_id)",
        """CREATE TABLE IF NOT EXISTS citation_items(job_id TEXT NOT NULL REFERENCES citation_jobs(id),source_id TEXT NOT NULL,
        paper_id TEXT,depth INTEGER NOT NULL,root_year INTEGER,phase TEXT NOT NULL DEFAULT 'metadata',
        provider TEXT NOT NULL DEFAULT 'openalex',state TEXT NOT NULL DEFAULT 'pending',started INTEGER NOT NULL DEFAULT 0,
        cursor INTEGER NOT NULL DEFAULT 0,refresh INTEGER NOT NULL DEFAULT 0,attempts INTEGER NOT NULL DEFAULT 0,reason TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(job_id,source_id))""",
        "CREATE INDEX IF NOT EXISTS citation_item_pending ON citation_items(job_id,state,depth,phase,source_id)",
        """CREATE TABLE IF NOT EXISTS citation_documents(source_id TEXT NOT NULL,provider TEXT NOT NULL,phase TEXT NOT NULL,
        paper_id TEXT,state TEXT NOT NULL,record_json TEXT NOT NULL,fetched_at REAL NOT NULL,
        PRIMARY KEY(source_id,provider,phase))""",
        """CREATE TABLE IF NOT EXISTS citation_edges(source_id TEXT NOT NULL,target_source_id TEXT NOT NULL,
        provider TEXT NOT NULL,source_paper_id TEXT,target_paper_id TEXT,observed_at TEXT NOT NULL,
        PRIMARY KEY(source_id,target_source_id,provider))""",
        "CREATE INDEX IF NOT EXISTS citation_edges_target ON citation_edges(target_source_id,source_id)",
        "CREATE INDEX IF NOT EXISTS citation_edges_source_paper ON citation_edges(source_paper_id,target_paper_id)",
        "CREATE INDEX IF NOT EXISTS citation_documents_paper ON citation_documents(paper_id)",
    ):
        db.execute(sql)

    if "refresh" not in {
        row[1] for row in db.execute("PRAGMA table_info(citation_items)")
    }:
        db.execute(
            "ALTER TABLE citation_items ADD COLUMN refresh INTEGER NOT NULL DEFAULT 0"
        )

    if "archive_revision" not in {
        row[1] for row in db.execute("PRAGMA table_info(citation_jobs)")
    }:
        db.execute(
            "ALTER TABLE citation_jobs ADD COLUMN archive_revision INTEGER NOT NULL DEFAULT 0"
        )

    for name, definition in (
        ("source_cursor", "TEXT NOT NULL DEFAULT '*'"),
        ("incoming_rejected", "INTEGER NOT NULL DEFAULT 0"),
    ):
        if name not in {r[1] for r in db.execute("PRAGMA table_info(citation_items)")}:
            db.execute(
                "ALTER TABLE citation_items ADD COLUMN " + name + " " + definition
            )
    db.execute(
        """CREATE TABLE IF NOT EXISTS citation_incoming_pages(source_id TEXT NOT NULL,year_from INTEGER NOT NULL,year_to INTEGER NOT NULL,cursor TEXT NOT NULL,record_json TEXT NOT NULL,fetched_at REAL NOT NULL,PRIMARY KEY(source_id,year_from,year_to,cursor))"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS citation_job_edges(job_id TEXT NOT NULL REFERENCES citation_jobs(id),source_id TEXT NOT NULL,target_source_id TEXT NOT NULL,provider TEXT NOT NULL,PRIMARY KEY(job_id,source_id,target_source_id,provider))"""
    )

    if "paper_id" not in {
        r[1] for r in db.execute("PRAGMA table_info(citation_incoming_pages)")
    }:
        db.execute("ALTER TABLE citation_incoming_pages ADD COLUMN paper_id TEXT")
    db.execute(
        "CREATE INDEX IF NOT EXISTS citation_incoming_page_paper ON citation_incoming_pages(paper_id)"
    )


def job_view(db, identity):
    """只返回任务参数和进度，不返回来源原始响应、路径或凭据。"""
    row = db.execute("SELECT * FROM citation_jobs WHERE id=?", (identity,)).fetchone()
    if not row:
        return None
    job = dict(row)
    job["params"] = json.loads(job["params"])
    result = json.loads(job["archive_json"]) if job.get("archive_json") else None
    job["result"] = (
        {
            key: result[key]
            for key in (
                "verified",
                "raw_edges",
                "canonical_edges",
                "degree_nodes",
                "scope",
            )
            if key in result
        }
        if result
        else None
    )
    for key in ("signature", "archive_json", "local_root", "hdfs_root"):
        job.pop(key, None)
    job["counts"] = {
        r[0]: r[1]
        for r in db.execute(
            "SELECT state,count(*) FROM citation_items WHERE job_id=? GROUP BY state",
            (identity,),
        )
    }
    owner = db.execute(
        "SELECT username FROM accounts WHERE id=?", (job["actor"],)
    ).fetchone()
    job["owner"] = owner[0] if owner else "账号已移除"
    job["total"] = sum(job["counts"].values())
    job["visited"] = db.execute(
        "SELECT count(*) FROM citation_items WHERE job_id=? AND started=1", (identity,)
    ).fetchone()[0]
    job["roots"] = db.execute(
        "SELECT count(*) FROM citation_roots WHERE job_id=?", (identity,)
    ).fetchone()[0]
    return job
