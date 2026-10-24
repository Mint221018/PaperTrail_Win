"""共享书目队列：原始引用保留，DOI/OpenAlex别名合并，查询结果跨论文复用。"""

import json
import os
import time
import uuid
import hashlib
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.parse import urlencode

from .paper_model import doi_key
from .store import connect
from .runtime import project_root
from .io import write_json
from .source_budget import DeferredRequest
from .work_control import WorkPaused
from . import enrichment_metrics as metrics

NEGATIVE_TTL = 86400


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS reference_targets(
        target_key TEXT PRIMARY KEY,doi TEXT UNIQUE,openalex_id TEXT,
        state TEXT NOT NULL DEFAULT 'pending',method TEXT NOT NULL DEFAULT '',
        oa_checked INTEGER NOT NULL DEFAULT 0,next_run REAL NOT NULL DEFAULT 0,
        errors INTEGER NOT NULL DEFAULT 0,reason TEXT NOT NULL DEFAULT '',
        lease TEXT NOT NULL DEFAULT '',lease_pid INTEGER NOT NULL DEFAULT 0,
        lease_until REAL NOT NULL DEFAULT 0,updated REAL NOT NULL)""")
    db.execute(
        """CREATE TABLE IF NOT EXISTS reference_aliases(
        alias TEXT PRIMARY KEY,target_key TEXT NOT NULL REFERENCES reference_targets(target_key))"""
    )
    db.execute("""CREATE TABLE IF NOT EXISTS reference_tasks(
        job_id INTEGER NOT NULL REFERENCES enrichment_jobs(id),
        paper_id TEXT NOT NULL REFERENCES papers(paper_id),
        target_key TEXT NOT NULL REFERENCES reference_targets(target_key),
        origin TEXT NOT NULL DEFAULT '',PRIMARY KEY(job_id,paper_id,target_key))""")
    if "origin" not in {r[1] for r in db.execute("PRAGMA table_info(reference_tasks)")}:
        db.execute(
            "ALTER TABLE reference_tasks ADD COLUMN origin TEXT NOT NULL DEFAULT ''"
        )
    for sql in (
        "CREATE INDEX IF NOT EXISTS reference_alias_target ON reference_aliases(target_key)",
        "CREATE INDEX IF NOT EXISTS reference_task_target ON reference_tasks(target_key)",
        "CREATE INDEX IF NOT EXISTS reference_due ON reference_targets(state,next_run)",
        "CREATE INDEX IF NOT EXISTS bibliography_doi ON bibliographic_records(doi)",
        "CREATE INDEX IF NOT EXISTS paper_doi_lookup ON papers(doi)",
    ):
        db.execute(sql)


def _stamp():
    return datetime.now(timezone.utc).isoformat()


def _doi(value):
    try:
        return doi_key(value)
    except (TypeError, ValueError):
        return None


def _merge(db, old, new):
    """合并身份只移动别名和任务依赖，原始paper_references目标标识不改写。"""
    if old == new:
        return True
    a = db.execute(
        "SELECT doi FROM reference_targets WHERE target_key=?", (old,)
    ).fetchone()
    b = db.execute(
        "SELECT doi FROM reference_targets WHERE target_key=?", (new,)
    ).fetchone()
    if a and b and a[0] and b[0] and a[0] != b[0]:
        db.execute(
            "UPDATE reference_targets SET state='needs_review',reason='相同来源身份出现不同DOI，未自动合并' WHERE target_key IN (?,?)",
            (old, new),
        )
        return False
    db.execute(
        "INSERT OR IGNORE INTO reference_tasks(job_id,paper_id,target_key,origin) SELECT job_id,paper_id,?,origin FROM reference_tasks WHERE target_key=?",
        (new, old),
    )
    db.execute("DELETE FROM reference_tasks WHERE target_key=?", (old,))
    db.execute(
        "UPDATE reference_aliases SET target_key=? WHERE target_key=?", (new, old)
    )
    db.execute("DELETE FROM reference_targets WHERE target_key=?", (old,))
    return True


def _alias(db, alias, key):
    previous = db.execute(
        "SELECT target_key FROM reference_aliases WHERE alias=?", (alias,)
    ).fetchone()
    if previous and previous[0] != key:
        if not _merge(db, previous[0], key):
            return False
    db.execute("INSERT OR REPLACE INTO reference_aliases VALUES(?,?)", (alias, key))


def _write_title(db, key, record, method):
    """同一可靠身份写入所有已知别名；空响应绝不覆盖已取得的题名。"""
    status = db.execute(
        "SELECT state FROM reference_targets WHERE target_key=?", (key,)
    ).fetchone()
    if status and status[0] == "needs_review":
        return False
    title = record.get("title")
    if not isinstance(title, str) or not title.strip():
        return False
    for row in db.execute(
        "SELECT alias FROM reference_aliases WHERE target_key=?", (key,)
    ).fetchall():
        db.execute(
            """INSERT INTO bibliographic_records(source_id,canonical_id,title,year,authors,doi,venue,
            publication_url,resolution_status,observed_at,metadata_source) VALUES(?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(source_id) DO UPDATE SET title=COALESCE(NULLIF(trim(bibliographic_records.title),''),excluded.title),
            canonical_id=excluded.canonical_id,doi=COALESCE(bibliographic_records.doi,excluded.doi),
            authors=CASE WHEN bibliographic_records.authors IS NULL OR bibliographic_records.authors='[]' THEN excluded.authors ELSE bibliographic_records.authors END,
            year=COALESCE(bibliographic_records.year,excluded.year),resolution_status='resolved',observed_at=excluded.observed_at""",
            (
                row[0],
                record.get("id") or key,
                title,
                record.get("year"),
                record.get("authors") or "[]",
                "https://doi.org/" + record["doi"] if record.get("doi") else None,
                record.get("venue"),
                record.get("publication_url"),
                "resolved",
                _stamp(),
                method,
            ),
        )
    db.execute(
        "UPDATE reference_tasks SET origin=? WHERE target_key=? AND origin=''",
        (method, key),
    )
    db.execute(
        "UPDATE reference_targets SET state='resolved',method=?,errors=0,next_run=0,reason='',updated=? WHERE target_key=?",
        (method, time.time(), key),
    )
    return True


def attach(db, job_id, paper_id):
    """登记该篇已有引用并复用本库/书目缓存；不发网络请求，不限制引用总条数。"""
    for ref in db.execute(
        """SELECT r.target_source_id,b.title,b.doi,b.year,b.authors,b.canonical_id
        FROM paper_references r LEFT JOIN bibliographic_records b ON b.source_id=r.target_source_id
        WHERE r.source_paper_id=?""",
        (paper_id,),
    ).fetchall():
        sid = ref["target_source_id"]
        doi = _doi(ref["doi"]) or _doi(sid)
        oa = sid if sid.startswith("https://openalex.org/W") else None
        if not (doi or oa):
            continue
        key = "doi:" + doi if doi else "oa:" + oa.rsplit("/", 1)[1]
        db.execute(
            "INSERT OR IGNORE INTO reference_targets(target_key,doi,openalex_id,updated) VALUES(?,?,?,?)",
            (key, doi, oa, time.time()),
        )
        _alias(db, sid, key)
        db.execute(
            """INSERT OR IGNORE INTO bibliographic_records(source_id,doi,resolution_status,observed_at,metadata_source)
            VALUES(?,?,'pending',?,'pending')""",
            (sid, "https://doi.org/" + doi if doi else None, _stamp()),
        )
        if doi:
            _alias(db, "https://doi.org/" + doi, key)
        db.execute(
            "INSERT OR IGNORE INTO reference_tasks(job_id,paper_id,target_key) VALUES(?,?,?)",
            (job_id, paper_id, key),
        )
        row = dict(
            db.execute(
                "SELECT * FROM reference_targets WHERE target_key=?", (key,)
            ).fetchone()
        )
        if (
            row["state"] in ("not_returned", "not_found", "missing_title")
            and row["next_run"] <= time.time()
        ):
            db.execute(
                "UPDATE reference_targets SET state='pending',oa_checked=0,next_run=0 WHERE target_key=?",
                (key,),
            )
        book = dict(ref)
        if not book.get("title"):
            book = db.execute(
                """SELECT title,year,authors,doi,source_id id FROM bibliographic_records
                WHERE title IS NOT NULL AND trim(title)!='' AND (doi=? OR source_id=?) LIMIT 1""",
                ("https://doi.org/" + doi if doi else None, sid),
            ).fetchone()
            book = dict(book) if book else {}
        if not book.get("title"):
            paper = db.execute(
                """SELECT title,year,authors,doi,venue,source_record_id id FROM papers
                WHERE source_record_id=? OR doi IN (?,?) LIMIT 1""",
                (sid, doi, "https://doi.org/" + doi if doi else None),
            ).fetchone()
            book = dict(paper) if paper else {}
        if book.get("title"):
            local_doi = doi or _doi(book.get("doi"))
            if local_doi and key != "doi:" + local_doi:
                new = "doi:" + local_doi
                db.execute(
                    "INSERT OR IGNORE INTO reference_targets(target_key,doi,openalex_id,updated) VALUES(?,?,?,?)",
                    (new, local_doi, oa, time.time()),
                )
                if not _merge(db, key, new):
                    continue
                key = new
                _alias(db, "https://doi.org/" + local_doi, key)
            db.execute(
                "UPDATE reference_tasks SET origin='local' WHERE job_id=? AND paper_id=? AND target_key=? AND origin=''",
                (job_id, paper_id, key),
            )
            book["doi"] = doi or _doi(book.get("doi"))
            _write_title(db, key, book, row["method"] or "local")


def _reap(db):
    """重启后释放已退出进程的租约；活着的其他服务不抢占，超时租约可再次领取。"""
    for row in db.execute(
        "SELECT DISTINCT lease_pid FROM reference_targets WHERE lease!=''"
    ).fetchall():
        try:
            os.kill(row[0], 0)
        except ProcessLookupError:
            db.execute(
                "UPDATE reference_targets SET lease='',lease_until=0 WHERE lease_pid=?",
                (row[0],),
            )
        except PermissionError:
            pass


def _batch_response(client, url):
    """按请求内容保存无凭据原始响应；短期缓存覆盖请求成功但入库前中断的窗口。"""
    path = (
        project_root()
        / "data/enrichment/cache/reference-batches"
        / (hashlib.sha256(url.encode()).hexdigest() + ".json")
    )
    if path.exists() and time.time() - path.stat().st_mtime < 86400:
        try:
            body = json.loads(path.read_text())["response"]
            if isinstance(body, dict) and isinstance(body.get("results"), list):
                if hasattr(client, "metric"):
                    client.metric("openalex", cache_hits=1)
                return body
        except (ValueError, KeyError, TypeError):
            pass
    body = client.get(url)
    if not isinstance(body, dict) or not isinstance(body.get("results"), list):
        raise ValueError("来源书目响应结构无效")
    write_json(path, {"observed_at": _stamp(), "response": body})
    return body


def run_batch(database, job, client, check=lambda: None):
    """一次最多一个批量请求或一个Crossref补漏，返回后队列公平轮转并保存检查点。"""
    allow_oa = "references" in json.loads(job["sources_json"])
    allow_cr = "crossref" in json.loads(job["sources_json"])
    token = uuid.uuid4().hex
    with connect(database) as db:
        db.execute("BEGIN IMMEDIATE")
        _reap(db)
        rows = db.execute(
            """SELECT DISTINCT t.* FROM reference_targets t JOIN reference_tasks x ON x.target_key=t.target_key
            WHERE x.job_id=? AND t.state='pending' AND t.next_run<=? AND (t.lease='' OR t.lease_until<=?)
            ORDER BY t.oa_checked,t.updated,t.target_key LIMIT 100""",
            (job["id"], time.time(), time.time()),
        ).fetchall()
        rows = [dict(r) for r in rows]
        if not rows:
            return
        use_oa = allow_oa and any(not r["oa_checked"] for r in rows)
        if use_oa:
            first = next(r for r in rows if not r["oa_checked"])
            by_doi = not bool(first["openalex_id"])
            rows = [
                r
                for r in rows
                if not r["oa_checked"] and (not bool(r["openalex_id"])) == by_doi
            ][: 50 if by_doi else 100]
        else:
            rows = rows[:1]
        db.executemany(
            "UPDATE reference_targets SET lease=?,lease_pid=?,lease_until=? WHERE target_key=?",
            [(token, os.getpid(), time.time() + 600, r["target_key"]) for r in rows],
        )
    source = "openalex" if use_oa else "crossref"
    try:
        check()
        if use_oa:
            values = [
                (
                    "https://doi.org/" + r["doi"]
                    if by_doi
                    else r["openalex_id"].rsplit("/", 1)[1]
                )
                for r in rows
            ]
            body = _batch_response(
                client,
                "https://api.openalex.org/works?"
                + urlencode(
                    {
                        "filter": ("doi:" if by_doi else "openalex:")
                        + "|".join(values),
                        "per_page": 100,
                        "select": "id,title,publication_year,authorships,doi,primary_location",
                    }
                ),
            )
            found = {}
            for w in body["results"]:
                found.setdefault(w.get("id"), []).append(w)
                if _doi(w.get("doi")):
                    found.setdefault("https://doi.org/" + _doi(w["doi"]), []).append(w)
            resolved = 0
            with connect(database) as db:
                for row in rows:
                    candidates = found.get(
                        (
                            "https://doi.org/" + row["doi"]
                            if by_doi
                            else row["openalex_id"]
                        ),
                        [],
                    )
                    if len(candidates) > 1:
                        db.execute(
                            "UPDATE reference_targets SET state='needs_review',reason='同一身份返回多个候选，未猜测关联' WHERE target_key=?",
                            (row["target_key"],),
                        )
                        continue
                    work = candidates[0] if candidates else None
                    if work:
                        doi = _doi(work.get("doi"))
                        key = row["target_key"]
                        if doi:
                            new = "doi:" + doi
                            db.execute(
                                "INSERT OR IGNORE INTO reference_targets(target_key,doi,openalex_id,updated) VALUES(?,?,?,?)",
                                (new, doi, work.get("id"), time.time()),
                            )
                            if not _merge(db, key, new):
                                continue
                            key = new
                            _alias(db, "https://doi.org/" + doi, key)
                        _alias(db, work["id"], key)
                        db.execute(
                            "UPDATE reference_targets SET openalex_id=?,oa_checked=1 WHERE target_key=?",
                            (work["id"], key),
                        )
                        record = {
                            "id": work["id"],
                            "title": work.get("title"),
                            "year": work.get("publication_year"),
                            "doi": doi,
                            "authors": json.dumps(
                                [
                                    (a.get("author") or {}).get("display_name", "")
                                    for a in work.get("authorships", [])
                                ]
                            ),
                        }
                        resolved += int(_write_title(db, key, record, "openalex"))
                        if not work.get("title") and allow_cr and doi:
                            db.execute(
                                "UPDATE reference_targets SET oa_checked=1 WHERE target_key=?",
                                (key,),
                            )
                        elif not work.get("title"):
                            _negative(db, key, "missing_title", "来源记录未提供题名")
                    else:
                        if allow_cr and row["doi"]:
                            db.execute(
                                "UPDATE reference_targets SET oa_checked=1,updated=? WHERE target_key=?",
                                (time.time(), row["target_key"]),
                            )
                        else:
                            _negative(
                                db,
                                row["target_key"],
                                "not_returned",
                                "OpenAlex本次未返回此身份，不能断言文献不存在",
                            )
            metrics.note(
                database,
                job["id"],
                "titles",
                source,
                received=len(body["results"]),
                resolved=resolved,
            )
        elif allow_cr and rows[0]["doi"]:
            from .crossref import fetch_record

            row = rows[0]
            record = fetch_record(row["doi"], client)
            title = (record.get("title") or [None])[0]
            with connect(database) as db:
                if title:
                    _write_title(
                        db,
                        row["target_key"],
                        {
                            "title": title,
                            "doi": row["doi"],
                            "year": (
                                (record.get("published") or {}).get("date-parts")
                                or [[None]]
                            )[0][0],
                            "authors": json.dumps(
                                [
                                    " ".join(
                                        filter(None, (a.get("given"), a.get("family")))
                                    )
                                    for a in record.get("author", [])
                                ]
                            ),
                        },
                        "crossref",
                    )
                else:
                    _negative(
                        db, row["target_key"], "missing_title", "Crossref登记没有题名"
                    )
            metrics.note(
                database,
                job["id"],
                "titles",
                source,
                resolved=int(bool(title)),
                received=1,
            )
        else:
            with connect(database) as db:
                for row in rows:
                    _negative(
                        db,
                        row["target_key"],
                        "not_returned",
                        "所选来源未提供可补全题名；保留原始引用",
                    )
    except WorkPaused:
        raise
    except HTTPError as error:
        status = error.code
        error.close()
        if status == 404:
            with connect(database) as db:
                for row in rows:
                    _negative(db, row["target_key"], "not_found", "精确DOI接口返回404")
        else:
            _failure(database, rows, "来源请求失败（HTTP" + str(status) + "）")
    except DeferredRequest as error:
        with connect(database) as db:
            db.execute(
                "UPDATE reference_targets SET next_run=?,reason=? WHERE lease=?",
                (error.until, str(error), token),
            )
        raise
    except Exception:
        _failure(database, rows, "网络或响应暂时失败，未当成题名缺失")
    finally:
        with connect(database) as db:
            db.execute(
                "UPDATE reference_targets SET lease='',lease_until=0 WHERE lease=?",
                (token,),
            )


def _negative(db, key, state, reason):
    db.execute(
        """UPDATE bibliographic_records SET resolution_status=?,observed_at=? WHERE source_id IN
        (SELECT alias FROM reference_aliases WHERE target_key=?) AND (title IS NULL OR trim(title)='')""",
        (state, _stamp(), key),
    )
    db.execute(
        "UPDATE reference_targets SET state=?,oa_checked=1,next_run=?,reason=?,updated=? WHERE target_key=?",
        (state, time.time() + NEGATIVE_TTL, reason, time.time(), key),
    )


def _failure(database, rows, reason):
    with connect(database) as db:
        for row in rows:
            db.execute(
                "UPDATE reference_targets SET errors=errors+1,state=CASE WHEN errors>=2 THEN 'failed' ELSE 'pending' END,next_run=?,reason=?,updated=? WHERE target_key=?",
                (
                    time.time() + min(900, 30 * 2 ** row["errors"]),
                    reason,
                    time.time(),
                    row["target_key"],
                ),
            )


def progress(db, job_id, paper_id=None):
    rows = db.execute(
        """SELECT t.state,count(DISTINCT t.target_key) n FROM reference_targets t JOIN reference_tasks x ON x.target_key=t.target_key
        WHERE x.job_id=?"""
        + (" AND x.paper_id=?" if paper_id else "")
        + " GROUP BY t.state",
        (job_id, paper_id) if paper_id else (job_id,),
    ).fetchall()
    counts = {r["state"]: r["n"] for r in rows}
    methods = {
        r[0]: r[1]
        for r in db.execute(
            """SELECT x.origin,count(DISTINCT t.target_key) FROM reference_targets t JOIN reference_tasks x ON x.target_key=t.target_key
        WHERE x.job_id=? AND t.state='resolved' GROUP BY x.origin""",
            (job_id,),
        )
    }
    waiting = db.execute(
        """SELECT min(t.next_run) FROM reference_targets t JOIN reference_tasks x ON x.target_key=t.target_key
        WHERE x.job_id=? AND t.state='pending' """
        + (" AND x.paper_id=?" if paper_id else ""),
        (job_id, paper_id) if paper_id else (job_id,),
    ).fetchone()[0]
    retrying = db.execute(
        """SELECT count(DISTINCT t.target_key) FROM reference_targets t JOIN reference_tasks x ON x.target_key=t.target_key
        WHERE x.job_id=? AND t.state='pending' AND t.errors>0"""
        + (" AND x.paper_id=?" if paper_id else ""),
        (job_id, paper_id) if paper_id else (job_id,),
    ).fetchone()[0]
    return {
        "retrying": retrying,
        "unique_targets": sum(counts.values()),
        "resolved": counts.get("resolved", 0),
        "pending": counts.get("pending", 0),
        "not_returned": counts.get("not_returned", 0),
        "not_found": counts.get("not_found", 0),
        "missing_title": counts.get("missing_title", 0),
        "failed": counts.get("failed", 0),
        "needs_review": counts.get("needs_review", 0),
        "methods": methods,
        "next_run": waiting or 0,
    }
