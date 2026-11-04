"""图中收录申请：公共目标、用户订阅、不可变审核历史与按篇发布检查点。"""

import json


def initialize(db):
    """仅单条DDL，不扫描论文，不在调用方事务外隐式提交。"""
    for sql in (
        """CREATE TABLE IF NOT EXISTS admission_requests(id TEXT PRIMARY KEY,target_key TEXT NOT NULL,source_id TEXT NOT NULL,title TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'pending',reviewer INTEGER REFERENCES accounts(id),decision TEXT NOT NULL DEFAULT '',
        paper_id TEXT,next_run REAL NOT NULL DEFAULT 0,message TEXT NOT NULL DEFAULT '',work_json TEXT,observed REAL,
        local_root TEXT,hdfs_root TEXT,report_json TEXT,created REAL NOT NULL,updated REAL NOT NULL)""",
        "CREATE UNIQUE INDEX IF NOT EXISTS admission_active_target ON admission_requests(target_key) WHERE state NOT IN ('complete','rejected','cancelled')",
        "CREATE INDEX IF NOT EXISTS admission_due ON admission_requests(state,next_run,updated)",
        """CREATE TABLE IF NOT EXISTS admission_subscribers(request_id TEXT NOT NULL REFERENCES admission_requests(id),user_id INTEGER NOT NULL REFERENCES accounts(id),
        note TEXT NOT NULL,created REAL NOT NULL,PRIMARY KEY(request_id,user_id))""",
        """CREATE TABLE IF NOT EXISTS admission_reviews(id INTEGER PRIMARY KEY,request_id TEXT NOT NULL REFERENCES admission_requests(id),reviewer INTEGER NOT NULL REFERENCES accounts(id),
        action TEXT NOT NULL,previous_state TEXT NOT NULL,reason TEXT NOT NULL,created REAL NOT NULL)""",
    ):
        db.execute(sql)


def view(db, identity, user):
    """私有说明仅供本人和管理员查看；不输出原始响应、凭据或文件系统路径。"""
    row = db.execute(
        "SELECT * FROM admission_requests WHERE id=?", (identity,)
    ).fetchone()
    if not row:
        return None
    value = {
        k: v
        for k, v in dict(row).items()
        if k
        not in ("work_json", "local_root", "hdfs_root", "report_json", "target_key")
    }
    report = json.loads(row["report_json"]) if row["report_json"] else {}
    value["result"] = {
        k: report[k]
        for k in ("added", "updated", "papers", "quarantined")
        if k in report
    }
    if user["role"] == "admin":
        value["applicants"] = [
            dict(r)
            for r in db.execute(
                "SELECT a.username,s.note,s.created FROM admission_subscribers s JOIN accounts a ON a.id=s.user_id WHERE request_id=? ORDER BY s.created",
                (identity,),
            )
        ]
    else:
        own = db.execute(
            "SELECT note,created FROM admission_subscribers WHERE request_id=? AND user_id=?",
            (identity, user["id"]),
        ).fetchone()
        value["note"] = own["note"] if own else ""
    value["history"] = [
        dict(r)
        for r in db.execute(
            "SELECT action,reason,created FROM admission_reviews WHERE request_id=? ORDER BY id",
            (identity,),
        )
    ]
    return value
