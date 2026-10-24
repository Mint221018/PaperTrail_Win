"""离线检查已缓存采集页，限量分层取样，不发外网请求、不修改生产数据。"""

import hashlib
import json
import sqlite3
from collections import Counter
from pathlib import Path
from .paper_screening import assess, cached_registry


def audit_cached(database, job_id, limit=80):
    """返回质量摘要与最多limit条证据。按类型分层，不据此推断总体准确率。"""
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("样本数量应为1—200")
    path = Path(database).resolve()
    if not path.is_file():
        raise ValueError("数据库不存在")
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
        job = db.execute(
            "SELECT p.group_id FROM sync_jobs j JOIN sync_plans p ON p.id=j.plan_id WHERE j.id=?",
            (int(job_id),),
        ).fetchone()
        if not job:
            raise ValueError("任务不存在")
        buckets = {}
        scanned = 0
        for row in db.execute(
            "SELECT response FROM sync_pages WHERE job_id=?", (int(job_id),)
        ):
            for work in json.loads(row[0])["results"]:
                scanned += 1
                bucket = buckets.setdefault(work.get("type") or "unknown", {})
                key = hashlib.sha256(work["id"].encode()).hexdigest()
                bucket[key] = work
                # 每个类别最多保留limit条，扫描已有页时不把整个缓存加载到内存。
                if len(bucket) > limit:
                    bucket.pop(max(bucket))
        weights = {
            "article": 30,
            "conference-paper": 30,
            "book-chapter": 10,
            "book": 5,
            "review": 5,
        }
        total = sum(weights.get(k, 5) for k in buckets)
        allocations = (
            {k: int(limit * weights.get(k, 5) / total) for k in buckets}
            if total
            else {}
        )
        remaining = limit - sum(allocations.values())
        order = (
            sorted(
                buckets,
                key=lambda k: (
                    -(limit * weights.get(k, 5) / total - allocations[k]),
                    k,
                ),
            )
            if total
            else []
        )
        for key in order[:remaining]:
            allocations[key] += 1
        sample = []
        extra = []
        for key, bucket in buckets.items():
            works = [w for _, w in sorted(bucket.items())]
            sample += works[: allocations[key]]
            extra += works[allocations[key] :]
        sample += sorted(
            extra, key=lambda w: hashlib.sha256(w["id"].encode()).hexdigest()
        )[: max(0, limit - len(sample))]
        results = [
            {**assess(w, job[0], cached_registry(w)), "title": w.get("title")}
            for w in sample
        ]
    return {
        "sample_size": len(results),
        "cached_rows_scanned": scanned,
        "external_requests": 0,
        "sampling": "确定性文献类型分层，不代表全库准确率",
        "decisions": dict(Counter(r["decision"] for r in results)),
        "reasons": dict(Counter(reason for r in results for reason in r["reasons"])),
        "by_type": dict(Counter(r["document_type"] for r in results)),
        "items": results,
    }
