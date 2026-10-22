"""参考文献书目信息补全：批量来源查询与独立目录，不将外部引文混入300篇样本。"""
import json
import re
import time
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.error import HTTPError

from ..io import write_json
from ..store import connect


def ensure_catalog(db):
    """创建来源书目缓存；source_id保留原引用标识，canonical_id记录来源合并后的标识。"""
    db.execute("""CREATE TABLE IF NOT EXISTS bibliographic_records(
        source_id TEXT PRIMARY KEY, canonical_id TEXT, title TEXT, year INTEGER,
        authors TEXT, doi TEXT, venue TEXT, publication_url TEXT,
        resolution_status TEXT NOT NULL, observed_at TEXT NOT NULL)""")

    columns = {row[1] for row in db.execute("PRAGMA table_info(bibliographic_records)")}
    if "metadata_source" not in columns:
        db.execute("ALTER TABLE bibliographic_records ADD COLUMN metadata_source TEXT NOT NULL DEFAULT 'openalex'")


def save_record(db, requested_id, work, observed_at):
    """按请求身份保存书目，允许上游合并ID；没有标题的记录不伪装成完整信息。"""
    location = work.get("primary_location") or {}
    authors = [(a.get("author") or {}).get("display_name", "") for a in work.get("authorships", [])]
    db.execute("""INSERT INTO bibliographic_records(source_id,canonical_id,title,year,authors,doi,venue,publication_url,resolution_status,observed_at) VALUES(?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(source_id) DO UPDATE SET canonical_id=excluded.canonical_id,title=excluded.title,
        year=excluded.year,authors=excluded.authors,doi=excluded.doi,venue=excluded.venue,
        publication_url=excluded.publication_url,resolution_status=excluded.resolution_status,
        observed_at=excluded.observed_at WHERE bibliographic_records.metadata_source!='datacite_arxiv'""", (requested_id, work.get("id"), work.get("title"),
        work.get("publication_year"), json.dumps(authors, ensure_ascii=False), work.get("doi"),
        (location.get("source") or {}).get("display_name"), location.get("landing_page_url"),
        "resolved" if work.get("title") else "missing_title", observed_at))


def enrich_references(database_path, client, cache="data/enrichment/references", alias_limit=1000):
    """补齐全部引用目标的标题/作者/年份；每批最多100个ID，缓存七天，缺失不删除引用。

    大量旧ID合并时仅有限度地单条回查，避免不受控请求；未返回项明确保留待补全状态。
    """
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    with connect(database_path) as db:
        ensure_catalog(db)
        ids = [r[0] for r in db.execute("SELECT DISTINCT target_source_id FROM paper_references ORDER BY target_source_id")]
    requested = [value for value in ids if re.fullmatch(r"https://openalex.org/W\d+", value)]
    failed_batches = 0
    for start in range(0, len(requested), 100):
        group = requested[start:start + 100]
        key = hashlib.sha256("\n".join(group).encode()).hexdigest()
        path = cache / (key + ".json")
        try:
            if path.exists() and time.time() - path.stat().st_mtime < 7 * 86400:
                snapshot = json.loads(path.read_text())
            else:
                query = {"filter": "openalex:" + "|".join(v.rsplit("/", 1)[1] for v in group), "per_page": 100,
                         "select": "id,title,publication_year,authorships,doi,primary_location"}
                snapshot = {"observed_at": datetime.now(timezone.utc).isoformat(),
                            "response": client.json("https://api.openalex.org/works?" + urlencode(query))}
                if "results" not in snapshot["response"]:
                    raise ValueError("来源未返回书目列表")
                write_json(path, snapshot)
            found = {work["id"]: work for work in snapshot["response"]["results"]}
            with connect(database_path) as db:
                for source_id in group:
                    if source_id in found:
                        save_record(db, source_id, found[source_id], snapshot["observed_at"])
                    else:
                        # 不把批量未返回当成404；可能是ID合并或上游暂缺，保留后续回查入口。
                        db.execute("INSERT OR IGNORE INTO bibliographic_records(source_id,resolution_status,observed_at) VALUES(?,?,?)",
                                   (source_id, "not_returned", snapshot["observed_at"]))
        except Exception as error:
            failed_batches += 1
            write_json(cache / (key + "-error.json"), {"status": "failed", "error": type(error).__name__})
        print(f"bibliography {min(start + 100, len(requested))}/{len(requested)}", flush=True)
    with connect(database_path) as db:
        missing = [r[0] for r in db.execute("SELECT source_id FROM bibliographic_records WHERE resolution_status!='resolved' ORDER BY source_id LIMIT ?", (alias_limit,))]
    for source_id in missing:
        path = cache / (source_id.rsplit("/", 1)[1] + ".json")
        try:
            negative = cache / (source_id.rsplit("/", 1)[1] + "-error.json")
            if negative.exists() and time.time() - negative.stat().st_mtime < 86400 and json.loads(negative.read_text()).get("http_status") == 404:
                continue
            if path.exists() and time.time() - path.stat().st_mtime < 7 * 86400:
                snapshot = json.loads(path.read_text())
            else:
                snapshot = {"observed_at": datetime.now(timezone.utc).isoformat(), "work": client.json("https://api.openalex.org/works/" + source_id.rsplit("/", 1)[1])}
                write_json(path, snapshot)
            with connect(database_path) as db:
                save_record(db, source_id, snapshot["work"], snapshot["observed_at"])
        except HTTPError as error:
            write_json(cache / (source_id.rsplit("/", 1)[1] + "-error.json"), {"http_status": error.code})
            with connect(database_path) as db:
                db.execute("UPDATE bibliographic_records SET resolution_status=? WHERE source_id=?", ("not_found" if error.code == 404 else "lookup_failed", source_id))
        except Exception as error:
            write_json(cache / (source_id.rsplit("/", 1)[1] + "-error.json"), {"error": type(error).__name__})
    with connect(database_path) as db:
        resolved = db.execute("""SELECT count(DISTINCT r.target_source_id) FROM paper_references r
            JOIN bibliographic_records b ON b.source_id=r.target_source_id WHERE b.title IS NOT NULL""").fetchone()[0]
    report = {"reference_targets": len(ids), "resolved_titles": resolved, "pending": len(ids) - resolved, "failed_batches": failed_batches}
    write_json(cache / "report.json", report)
    return report
