"""补全运行指标：只保存计数与耗时，不存URL、响应正文、凭据或个人信息。"""

import time

from .store import connect, write_retry


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS enrichment_metrics(
        job_id INTEGER NOT NULL,stage TEXT NOT NULL,source TEXT NOT NULL,
        requests INTEGER NOT NULL DEFAULT 0,successes INTEGER NOT NULL DEFAULT 0,
        errors INTEGER NOT NULL DEFAULT 0,limited INTEGER NOT NULL DEFAULT 0,
        elapsed REAL NOT NULL DEFAULT 0,max_elapsed REAL NOT NULL DEFAULT 0,
        cache_hits INTEGER NOT NULL DEFAULT 0,local_hits INTEGER NOT NULL DEFAULT 0,
        received INTEGER NOT NULL DEFAULT 0,resolved INTEGER NOT NULL DEFAULT 0,
        updated REAL NOT NULL,PRIMARY KEY(job_id,stage,source))""")

    for name, definition in {
        "steps": "INTEGER NOT NULL DEFAULT 0",
        "step_seconds": "REAL NOT NULL DEFAULT 0",
    }.items():
        if name not in {
            r[1] for r in db.execute("PRAGMA table_info(enrichment_metrics)")
        }:
            db.execute(
                "ALTER TABLE enrichment_metrics ADD COLUMN " + name + " " + definition
            )


def note(database, job_id=0, stage="", source="", **values):
    """原子累加白名单指标；平均耗时分母是实际请求数，缓存不伪装成在线请求。"""
    allowed = {
        "requests",
        "successes",
        "errors",
        "limited",
        "elapsed",
        "cache_hits",
        "local_hits",
        "received",
        "resolved",
        "steps",
        "step_seconds",
    }
    values = {k: max(0, float(v)) for k, v in values.items() if k in allowed}
    if not values:
        return

    def save(db):
        db.execute(
            "INSERT OR IGNORE INTO enrichment_metrics(job_id,stage,source,updated) VALUES(?,?,?,?)",
            (job_id or 0, stage or "", source, time.time()),
        )
        fields = ",".join(k + "=" + k + "+?" for k in values)
        db.execute(
            "UPDATE enrichment_metrics SET "
            + fields
            + ",max_elapsed=max(max_elapsed,?),updated=? WHERE job_id=? AND stage=? AND source=?",
            (
                *values.values(),
                values.get("elapsed", 0),
                time.time(),
                job_id or 0,
                stage or "",
                source,
            ),
        )

    write_retry(database, save)


def summary(db, job_id=None):
    """按来源汇总本轮真实请求、缓存及补回数量；从未观测不制造速度估计。"""
    rows = db.execute(
        """SELECT source,sum(requests) requests,sum(successes) successes,
        sum(errors) errors,sum(limited) limited,sum(elapsed) elapsed,max(max_elapsed) max_elapsed,
        sum(cache_hits) cache_hits,sum(local_hits) local_hits,sum(received) received,sum(resolved) resolved
        FROM enrichment_metrics"""
        + (
            ' WHERE job_id=? AND source!="pipeline"'
            if job_id is not None
            else ' WHERE source!="pipeline"'
        )
        + " GROUP BY source",
        (job_id,) if job_id is not None else (),
    ).fetchall()
    return [
        {
            **dict(r),
            "average_seconds": (
                round(r["elapsed"] / r["requests"], 3) if r["requests"] else None
            ),
            "success_rate": (
                round(r["successes"] / r["requests"], 3) if r["requests"] else None
            ),
        }
        for r in rows
    ]


def timings(db, job_id):
    return [
        dict(r)
        for r in db.execute(
            "SELECT stage,sum(steps) steps,sum(step_seconds) seconds FROM enrichment_metrics WHERE job_id=? AND source='pipeline' GROUP BY stage",
            (job_id,),
        )
    ]
