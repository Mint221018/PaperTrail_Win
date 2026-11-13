"""命名存储与小样本选择：模型产物、人工发布、密钥配置分别保存。"""

import json
import random
from .admin_store import effective_view
from .text import clean_abstract
from .naming_prompts import fit_material


def initialize(db):
    """增量建附属表，不改写论文和Spark原始产物。"""
    for sql in (
        """CREATE TABLE IF NOT EXISTS naming_settings(id INTEGER PRIMARY KEY CHECK(id=1),
        encrypted_key BLOB,hint TEXT,model TEXT NOT NULL,revision INTEGER NOT NULL DEFAULT 0,updated REAL NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS naming_tasks(id TEXT PRIMARY KEY,job_id TEXT NOT NULL,
        topic_no INTEGER NOT NULL,actor INTEGER NOT NULL REFERENCES accounts(id),request_token TEXT NOT NULL,
        fingerprint TEXT NOT NULL,model TEXT NOT NULL,prompt_version TEXT NOT NULL,input TEXT NOT NULL,
        state TEXT NOT NULL,attempt INTEGER NOT NULL DEFAULT 0,next_run REAL NOT NULL DEFAULT 0,
        lease_until REAL NOT NULL DEFAULT 0,result TEXT,raw_output TEXT,usage TEXT NOT NULL DEFAULT '{}',
        error TEXT NOT NULL DEFAULT '',created REAL NOT NULL,updated REAL NOT NULL,
        UNIQUE(actor,request_token),FOREIGN KEY(job_id,topic_no) REFERENCES analysis_topics(job_id,topic_no) ON DELETE CASCADE)""",
        "CREATE INDEX IF NOT EXISTS naming_queue ON naming_tasks(state,next_run,created)",
        "CREATE INDEX IF NOT EXISTS naming_cache ON naming_tasks(fingerprint,state,created)",
        "CREATE INDEX IF NOT EXISTS naming_topic ON naming_tasks(job_id,topic_no,created DESC)",
        "CREATE UNIQUE INDEX IF NOT EXISTS naming_one_processing ON naming_tasks(state) WHERE state='processing'",
        """CREATE TABLE IF NOT EXISTS naming_revisions(id INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id TEXT NOT NULL,topic_no INTEGER NOT NULL,revision INTEGER NOT NULL,task_id TEXT NOT NULL REFERENCES naming_tasks(id) ON DELETE CASCADE,
        label TEXT NOT NULL,summary TEXT NOT NULL,actor INTEGER NOT NULL REFERENCES accounts(id),created REAL NOT NULL,
        UNIQUE(job_id,topic_no,revision),FOREIGN KEY(job_id,topic_no) REFERENCES analysis_topics(job_id,topic_no) ON DELETE CASCADE)""",
        """CREATE TABLE IF NOT EXISTS naming_publications(job_id TEXT NOT NULL,topic_no INTEGER NOT NULL,
        revision INTEGER NOT NULL,label TEXT NOT NULL,summary TEXT NOT NULL,
        PRIMARY KEY(job_id,topic_no),FOREIGN KEY(job_id,topic_no) REFERENCES analysis_topics(job_id,topic_no) ON DELETE CASCADE)""",
    ):
        db.execute(sql)


SAMPLE_MINIMUM = 36
SAMPLE_MAXIMUM = 96
SAMPLE_RATE_PERCENT = 2
ABSTRACT_MAXIMUM = 12
ABSTRACT_RATE_PERCENT = 25


def sampling_policy():
    """Return the current evidence budget for the naming settings and dialog."""
    return dict(
        minimum=SAMPLE_MINIMUM, maximum=SAMPLE_MAXIMUM, rate_percent=SAMPLE_RATE_PERCENT,
        abstract_maximum=ABSTRACT_MAXIMUM, abstract_rate_percent=ABSTRACT_RATE_PERCENT,
    )


def sample_positions(member_count, seed):
    """Choose separate position ranges using the existing distance ranking."""
    proportional = (member_count * SAMPLE_RATE_PERCENT + 99) // 100
    total = min(member_count, SAMPLE_MAXIMUM, max(SAMPLE_MINIMUM, proportional))
    center = max(1, total // 4) if total else 0
    boundary = min(center, total - center)
    middle = random.Random(seed).sample(
        range(center + 1, member_count - boundary + 1), total - center - boundary,
    )
    return {
        "center": list(range(1, center + 1)),
        "boundary": list(range(member_count, member_count - boundary, -1)),
        "random": middle,
    }


def material(db, job_id, topic_no):
    """Freeze a bounded, repeatable sample with summaries spread across distance bands."""
    from itertools import zip_longest

    topic = db.execute(
        "SELECT * FROM analysis_topics WHERE job_id=? AND topic_no=?",
        (job_id, topic_no),
    ).fetchone()
    member_count = topic["member_count"]
    seed = f"{job_id}:{topic_no}:naming-v2"
    positions = sample_positions(member_count, seed)
    # A bounded set of seeks on (job_id, topic_no, position), even for large topics.
    indexed = {
        r["position"]: r["paper_id"]
        for r in db.execute(
            """SELECT position,paper_id FROM analysis_members
            WHERE job_id=? AND topic_no=? AND position IN (SELECT value FROM json_each(?))""",
            (job_id, topic_no, json.dumps([p for band in positions.values() for p in band])),
        )
    }
    records = {
        r["paper_id"]: dict(r)
        for r in db.execute(
            "SELECT paper_id,title,abstract FROM "
            + effective_view(db)
            + " WHERE paper_id IN (SELECT value FROM json_each(?))",
            (json.dumps(list(indexed.values())),),
        )
    }
    by_band = {
        kind: [records[indexed[p]] for p in band if p in indexed and indexed[p] in records]
        for kind, band in positions.items()
    }
    papers = [
        dict(paper_id=row["paper_id"], title=row["title"], sample_type=kind)
        for kind, band in by_band.items()
        for row in band
    ]
    abstract_limit = min(
        ABSTRACT_MAXIMUM, (len(papers) * ABSTRACT_RATE_PERCENT + 99) // 100,
    )
    abstracts = {}
    # Cycle through the three bands; skip missing abstracts and try the next record.
    for group in zip_longest(*by_band.values()):
        if len(abstracts) >= abstract_limit:
            break
        for row in group:
            if row is None:
                continue
            abstract = clean_abstract(row["abstract"], row["title"])
            if abstract:
                abstracts[row["paper_id"]] = abstract
                if len(abstracts) >= abstract_limit:
                    break

    return fit_material(
        dict(
            current_name=topic["label"],
            member_count=member_count,
            sample_count=len(papers),
            abstract_count=len(abstracts),
            sampling_description="样本包括靠近分组中心的论文、边界论文及中间排名的固定随机样本。",
            keywords=json.loads(topic["keywords"]),
            papers=papers,
        ),
        abstracts,
    )


def task_view(row, full=False):
    """目录不读取输入和原始输出；详细页仅管理员可见且不包含任何Key。"""
    if row is None:
        return None
    value = {
        k: row[k]
        for k in (
            "id",
            "job_id",
            "topic_no",
            "model",
            "prompt_version",
            "state",
            "attempt",
            "next_run",
            "error",
            "created",
            "updated",
        )
    }
    value.update(
        result=json.loads(row["result"]) if row["result"] else None,
        usage=json.loads(row["usage"]),
    )
    if full:
        value.update(
            input=json.loads(row["input"]),
            raw_output=row["raw_output"],
            fingerprint=row["fingerprint"],
        )
    return value


class NamingRepository:
    """命名模块的SQL边界；调用方负责事务，不在此执行网络或模型调用。"""

    def __init__(self, db):
        self.db = db

    def settings(self):
        return self.db.execute("SELECT * FROM naming_settings WHERE id=1").fetchone()

    def save_settings(self, encrypted, hint, model, revision, now):
        self.db.execute(
            """INSERT INTO naming_settings VALUES(1,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET encrypted_key=excluded.encrypted_key,hint=excluded.hint,
            model=excluded.model,revision=excluded.revision,updated=excluded.updated""",
            (encrypted, hint, model, revision, now),
        )

    def topic(self, job_id, number):
        return self.db.execute(
            "SELECT * FROM analysis_topics WHERE job_id=? AND topic_no=?",
            (job_id, number),
        ).fetchone()

    def tasks(self, job_id, number):
        return self.db.execute(
            "SELECT * FROM naming_tasks WHERE job_id=? AND topic_no=? ORDER BY created DESC LIMIT 10",
            (job_id, number),
        ).fetchall()

    def publication(self, job_id, number):
        return self.db.execute(
            "SELECT * FROM naming_publications WHERE job_id=? AND topic_no=?",
            (job_id, number),
        ).fetchone()

    def revisions(self, job_id, number):
        return [
            dict(r)
            for r in self.db.execute(
                "SELECT revision,label,summary,task_id,actor,created FROM naming_revisions WHERE job_id=? AND topic_no=? ORDER BY revision DESC LIMIT 10",
                (job_id, number),
            )
        ]

    def task(self, identity):
        return self.db.execute(
            "SELECT * FROM naming_tasks WHERE id=?", (identity,)
        ).fetchone()

    def request_task(self, actor, token):
        return self.db.execute(
            "SELECT * FROM naming_tasks WHERE actor=? AND request_token=?",
            (actor, token),
        ).fetchone()

    def pending(self, job_id, number):
        return self.db.execute(
            "SELECT * FROM naming_tasks WHERE job_id=? AND topic_no=? AND state IN ('queued','processing','waiting') ORDER BY created DESC LIMIT 1",
            (job_id, number),
        ).fetchone()

    def cached(self, digest, job_id, number):
        # 限定本分析与主题：相同材料也不能把另一分析的任务身份拿来发布。
        return self.db.execute(
            "SELECT * FROM naming_tasks WHERE fingerprint=? AND job_id=? AND topic_no=? AND state='ready' ORDER BY created DESC LIMIT 1",
            (digest, job_id, number),
        ).fetchone()

    def queue_count(self):
        return self.db.execute(
            "SELECT count(*) FROM naming_tasks WHERE state IN ('queued','processing','waiting')"
        ).fetchone()[0]

    def insert_task(
        self, identity, topic, actor, token, digest, model, version, frozen, now
    ):
        self.db.execute(
            """INSERT INTO naming_tasks(id,job_id,topic_no,actor,request_token,fingerprint,model,prompt_version,input,state,created,updated)
            VALUES(?,?,?,?,?,?,?,?,?,'queued',?,?)""",
            (
                identity,
                topic["job_id"],
                topic["topic_no"],
                actor,
                token,
                digest,
                model,
                version,
                json.dumps(frozen, ensure_ascii=False),
                now,
                now,
            ),
        )

    def cancel(self, identity, now):
        self.db.execute(
            "UPDATE naming_tasks SET state='cancelled',error='已由管理员取消',updated=? WHERE id=? AND state IN ('queued','processing','waiting')",
            (now, identity),
        )

    def revision_task(self, job_id, number, revision):
        return self.db.execute(
            "SELECT task_id FROM naming_revisions WHERE job_id=? AND topic_no=? AND revision=?",
            (job_id, number, revision),
        ).fetchone()

    def publish(self, task, revision, label, summary, actor, now):
        """同一事务追加人工修订并替换展示指针，原分析产物不改。"""
        self.db.execute(
            "INSERT INTO naming_revisions(job_id,topic_no,revision,task_id,label,summary,actor,created) VALUES(?,?,?,?,?,?,?,?)",
            (
                task["job_id"],
                task["topic_no"],
                revision,
                task["id"],
                label,
                summary,
                actor,
                now,
            ),
        )
        self.db.execute(
            """INSERT INTO naming_publications VALUES(?,?,?,?,?) ON CONFLICT(job_id,topic_no)
            DO UPDATE SET revision=excluded.revision,label=excluded.label,summary=excluded.summary""",
            (task["job_id"], task["topic_no"], revision, label, summary),
        )

    def claim(self, now):
        """由BEGIN IMMEDIATE保护执行槽；过期请求不静默重发，避免重复计费。"""
        self.db.execute(
            "UPDATE naming_tasks SET state='failed',error='服务中断，无法确认来源是否已计费；请核对后重新生成',updated=? WHERE state='processing' AND lease_until<?",
            (now, now),
        )
        if self.db.execute(
            "SELECT 1 FROM naming_tasks WHERE state='processing'"
        ).fetchone():
            return None
        row = self.db.execute(
            "SELECT * FROM naming_tasks WHERE state IN ('queued','waiting') AND next_run<=? ORDER BY created LIMIT 1",
            (now,),
        ).fetchone()
        if not row:
            return None
        active = self.db.execute(
            "SELECT role FROM accounts WHERE id=?", (row["actor"],)
        ).fetchone()
        job = self.db.execute(
            "SELECT state FROM analysis_jobs WHERE id=?", (row["job_id"],)
        ).fetchone()
        if (
            not active
            or active[0] != "admin"
            or not job
            or job[0] not in ("ready", "published")
        ):
            self.db.execute(
                "UPDATE naming_tasks SET state='failed',error='账户权限或分析状态已变化，已停止调用',updated=? WHERE id=?",
                (now, row["id"]),
            )
            return None
        self.db.execute(
            "UPDATE naming_tasks SET state='processing',attempt=attempt+1,lease_until=?,error='',updated=? WHERE id=?",
            (now + 180, now, row["id"]),
        )
        return dict(self.task(row["id"]))

    def finish(self, task, state, result, raw, error, next_run, usage, now):
        """取消或回收后的迟到响应只记已知用量，不发布、不复活任务。"""
        old = self.task(task["id"])
        if not old:
            return
        total = json.loads(old["usage"])
        for key, number in usage.items():
            total[key] = total.get(key, 0) + number
        job = self.db.execute(
            "SELECT state FROM analysis_jobs WHERE id=?", (task["job_id"],)
        ).fetchone()
        if not job or job[0] not in ("ready", "published"):
            self.db.execute(
                "UPDATE naming_tasks SET state='cancelled',error='分析资料已失效，结果不再采用',updated=? WHERE id=? AND state='processing'",
                (now, task["id"]),
            )
        self.db.execute(
            "UPDATE naming_tasks SET usage=? WHERE id=?",
            (json.dumps(total), task["id"]),
        )
        self.db.execute(
            "UPDATE naming_tasks SET state=?,result=?,raw_output=?,error=?,next_run=?,updated=? WHERE id=? AND state='processing'",
            (
                state,
                json.dumps(result, ensure_ascii=False) if result else None,
                raw,
                error,
                next_run,
                now,
                task["id"],
            ),
        )
