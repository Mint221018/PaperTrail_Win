"""DBLP独立关键词发现：冻结检索参数，逐页保存，Spark发布后按DOI与来源身份去重。"""

import hashlib
import json
import time
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urlencode
from .store import connect
from .runtime import project_root, hdfs_path, hdfs_executable
from .source_budget import DeferredRequest
from .crossref import doi_key


def initialize(db):
    """检索批次独立于日精度计划；不能将分页批次称为某天以前已收齐。"""
    db.executescript(
        """CREATE TABLE IF NOT EXISTS discovery_jobs(id INTEGER PRIMARY KEY,actor INTEGER,query TEXT NOT NULL,limit_count INTEGER NOT NULL,
      sources TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'queued',offset INTEGER NOT NULL DEFAULT 0,total INTEGER,next_run REAL NOT NULL DEFAULT 0,
      message TEXT NOT NULL DEFAULT '',batch TEXT,created REAL NOT NULL,updated REAL NOT NULL);
      CREATE TABLE IF NOT EXISTS discovery_pages(job_id INTEGER NOT NULL REFERENCES discovery_jobs(id),offset INTEGER NOT NULL,response TEXT NOT NULL,PRIMARY KEY(job_id,offset));
      CREATE TABLE IF NOT EXISTS source_observations(source_id TEXT NOT NULL,paper_id TEXT NOT NULL REFERENCES papers(paper_id),batch TEXT NOT NULL,record_json TEXT NOT NULL,PRIMARY KEY(source_id,batch));"""
    )

    cols = {r[1] for r in db.execute("PRAGMA table_info(discovery_jobs)")}
    for name, definition in {
        "mode": "TEXT NOT NULL DEFAULT 'snapshot'",
        "snapshot": "TEXT NOT NULL DEFAULT ''",
        "resume_state": "TEXT NOT NULL DEFAULT 'fetching'",
    }.items():
        if name not in cols:
            db.execute(f"ALTER TABLE discovery_jobs ADD COLUMN {name} {definition}")


def enqueue(db, actor, data):
    """上限表示获取的检索候选数，不是全领域采全承诺；年份在适配时另行核对。"""
    value = data.get("query", "")
    if not isinstance(value, str):
        raise ValueError("关键词必须是文本")
    query = value.strip()
    limit = data.get("limit", 100)
    from .enrichment_store import stages

    selected = stages(data.get("sources", ["crossref"]))
    if not 2 <= len(query) <= 200 or type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("请填写2—200字关键词及1—1000条上限")
    mode = data.get("mode", "snapshot")
    available = {s["id"] for s in snapshots()}
    snapshot = data.get("snapshot", "")
    if mode not in ("snapshot", "api") or (
        mode == "snapshot" and snapshot not in available
    ):
        raise ValueError("请选择可用DBLP快照，或明确选择在线检索")
    existing = db.execute(
        "SELECT * FROM discovery_jobs WHERE actor IS ? AND query=? AND limit_count=? AND sources=? AND mode=? AND snapshot=? AND state!='complete'",
        (actor, query, limit, json.dumps(selected), mode, snapshot),
    ).fetchone()
    if existing:
        return dict(existing)
    now = time.time()
    identity = db.execute(
        "INSERT INTO discovery_jobs(actor,query,limit_count,sources,created,updated,mode,snapshot) VALUES(?,?,?,?,?,?,?,?)",
        (actor, query, limit, json.dumps(selected), now, now, mode, snapshot),
    ).lastrowid
    return dict(
        db.execute("SELECT * FROM discovery_jobs WHERE id=?", (identity,)).fetchone()
    )


def control(db, identity, action):
    """恢复仍保留来源封锁；重启不会丢已保存分页。"""
    if action not in ("pause", "resume"):
        raise ValueError("未知操作")
    changed = db.execute(
        "UPDATE discovery_jobs SET state=CASE WHEN ?='paused' THEN 'paused' ELSE resume_state END,next_run=0,updated=? WHERE id=? AND state!='complete'",
        ("paused" if action == "pause" else "queued", time.time(), int(identity)),
    ).rowcount
    if not changed:
        raise ValueError("没有可操作任务")
    return {"saved": True}


def page_hits(page):
    """DBLP单条结果可能是对象、多条是数组；读取检查点时统一为列表。"""
    values = page["result"]["hits"].get("hit", [])
    return [values] if isinstance(values, dict) else values


def adapt(hit, batch, observed):
    """仅纳入2020年以来论文记录；DBLP年份不补造月日，DOI精确关联。"""
    if "_normalized" in hit:
        return {**hit["_normalized"], "batch_id": batch}
    info = hit.get("info", {})
    url = info.get("url", "")
    year = str(info.get("year", ""))
    if not url.startswith("https://dblp.org/rec/") or not year.isdigit():
        raise ValueError("DBLP缺少来源身份或年份")
    if not 2020 <= int(year) <= datetime.now(timezone.utc).year:
        return None
    if info.get("type") not in (
        "Journal Articles",
        "Conference and Workshop Papers",
        "Informal and Other Publications",
    ):
        return None
    authors = (info.get("authors") or {}).get("author", [])
    if not isinstance(authors, list):
        authors = [authors]
    return {
        "source": "dblp",
        "source_record_id": url,
        "batch_id": batch,
        "collected_at": observed,
        "title": info.get("title"),
        "year": int(year),
        "publication_date": None,
        "doi": doi_key(info.get("doi")),
        "authors": [
            a.get("text", "") if isinstance(a, dict) else str(a) for a in authors
        ],
        "venue": info.get("venue"),
        "abstract": None,
        "topic": "DBLP关键词：" + batch,
        "references": None,
        "cited_by_count": None,
    }


class DiscoveryWorker:
    """每次最多一页；长等待交回后台，下载与Spark处理不持有SQLite事务。"""

    def __init__(self, database, client=None, publisher=None):
        self.database = database
        self.client = client
        self.publisher = publisher or publish

    def step(self):
        with connect(self.database) as db:
            row = db.execute(
                "SELECT * FROM discovery_jobs WHERE state IN ('queued','fetching','processing','waiting_source') AND next_run<=? ORDER BY updated,id LIMIT 1",
                (time.time(),),
            ).fetchone()
            if not row:
                return
            job = dict(row)
            if job["state"] == "queued":
                db.execute(
                    "UPDATE discovery_jobs SET state='fetching' WHERE id=?",
                    (job["id"],),
                )
        try:
            if job["state"] == "processing" or job.get("resume_state") == "processing":
                self.finish(job)
            else:
                self.fetch(job)
        except json.JSONDecodeError:
            self.wait(
                job,
                "failed",
                "来源返回非JSON，可能是验证页；可选择本地快照，不绕过验证",
                0,
            )
        except DeferredRequest as e:
            self.wait(job, "waiting_source", str(e), e.until)
        except Exception as e:
            self.wait(
                job, "failed", "执行失败（" + type(e).__name__ + "），检查后可继续", 0
            )

    def wait(self, job, state, message, until):
        with connect(self.database) as db:
            db.execute(
                "UPDATE discovery_jobs SET state=CASE WHEN state='paused' THEN state ELSE ? END,message=?,next_run=?,updated=? WHERE id=?",
                (state, message, until, time.time(), job["id"]),
            )

    def fetch(self, job):
        if job.get("mode") == "snapshot":
            return fetch_snapshot(self, job)
        from .managed_sources import ManagedSources

        client = self.client or ManagedSources(self.database, job["actor"])
        count = min(100, job["limit_count"] - job["offset"])
        url = "https://dblp.org/search/publ/api?" + urlencode(
            {
                "q": job["query"],
                "format": "json",
                "h": count,
                "f": job["offset"],
                "c": 0,
            }
        )
        with client.open(url) as response:
            body = json.load(response)
        hits = body["result"]["hits"]
        total = int(hits["@total"])
        sent = int(hits["@sent"])
        first = int(hits["@first"])
        values = hits.get("hit", [])
        values = [values] if isinstance(values, dict) else values
        if (
            first != job["offset"]
            or sent != len(values)
            or sent > count
            or total < first + sent
        ):
            raise ValueError("DBLP分页结构或计数不一致")
        if not values and first < min(total, job["limit_count"]):
            raise ValueError("DBLP意外空页")
        if len({v["info"]["url"] for v in values}) != len(values):
            raise ValueError("DBLP页内重复")
        with connect(self.database) as db:
            previous = {
                h["info"]["url"]
                for r in db.execute(
                    "SELECT response FROM discovery_pages WHERE job_id=?", (job["id"],)
                )
                for h in page_hits(json.loads(r[0]))
            }
            if previous.intersection(v["info"]["url"] for v in values):
                raise ValueError("DBLP分页变化产生重复，请检查检索范围")
            db.execute(
                "INSERT INTO discovery_pages VALUES(?,?,?)",
                (job["id"], first, json.dumps(body, ensure_ascii=False)),
            )
            offset = first + sent
            db.execute(
                "UPDATE discovery_jobs SET resume_state=?,offset=?,total=?,state=CASE WHEN state='paused' THEN state ELSE ? END,next_run=0,message=?,updated=? WHERE id=?",
                (
                    (
                        "processing"
                        if offset >= min(total, job["limit_count"])
                        else "fetching"
                    ),
                    offset,
                    total,
                    (
                        "processing"
                        if offset >= min(total, job["limit_count"])
                        else "fetching"
                    ),
                    "已保存检索分页；不代表全量收齐",
                    time.time(),
                    job["id"],
                ),
            )

    def finish(self, job):
        result = self.publisher(self.database, job)
        with connect(self.database) as db:
            db.execute(
                "UPDATE discovery_jobs SET state='complete',batch=?,message=?,updated=? WHERE id=?",
                (
                    result["batch"],
                    json.dumps(result, ensure_ascii=False),
                    time.time(),
                    job["id"],
                ),
            )


def publish(database, job):
    """批次内容寻址，HDFS/Spark验证后事务入库；同DOI复用身份，薄书目不覆盖丰富字段。"""
    from .ingest.workflow import upload
    from .ingest.batch import process, publish as project
    from .ingest.pilot import ensure_hdfs
    from .ingest.pilot import annotate_catalog
    from .admin_store import yesterday
    from .enrichment_store import enqueue as supplement

    with connect(database) as db:
        pages = [
            json.loads(r[0])
            for r in db.execute(
                "SELECT response FROM discovery_pages WHERE job_id=? ORDER BY offset",
                (job["id"],),
            )
        ]
    body = json.dumps(pages, ensure_ascii=False, sort_keys=True)
    batch = "dblp-" + hashlib.sha256((body + job["query"]).encode()).hexdigest()[:20]
    root = project_root() / "data/discovery" / batch
    root.mkdir(parents=True, exist_ok=True)
    observed = datetime.now(timezone.utc).isoformat()
    rows = [
        r for page in pages for h in page_hits(page) if (r := adapt(h, batch, observed))
    ]
    for row in rows:
        row["topic"] = "DBLP检索：" + job["query"]
    annotate_catalog(rows, "config/reference/ccf2026.json")
    raw = root / "raw"
    raw.mkdir(exist_ok=True)
    # 重放复用相同原始记录（含原观测时间），避免同一批次出现不同内容。
    if not (raw / "manifest.json").exists():
        (raw / "responses.json").write_text(body)
        (raw / "records.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
        )
        (raw / "manifest.json").write_text(
            json.dumps(
                {
                    "sha256": hashlib.sha256(body.encode()).hexdigest(),
                    "records": len(rows),
                }
            )
        )
    ensure_hdfs()
    destination = hdfs_path("discovery", batch)
    upload(raw, destination + "/raw")
    if rows:
        report = root / "processing.json"
        projection = root / "projection.db"
        if not report.exists():
            import subprocess

            # 只清理本批未成功的派生产物，来源页和正式数据保留。
            executable = hdfs_executable()
            if (
                subprocess.run(
                    [executable, "dfs", "-test", "-e", destination + "/processed"],
                    capture_output=True,
                ).returncode
                == 0
            ):
                subprocess.run(
                    [executable, "dfs", "-rm", "-r", destination + "/processed"],
                    check=True,
                    capture_output=True,
                )
            process(
                [destination + "/raw/records.jsonl"],
                destination + "/processed",
                report,
                "config/reference/ccf2026.json",
                cutoff=yesterday(),
                scope="DBLP有界关键词检索：" + job["query"],
            )
        if json.loads(report.read_text())["rejected_records"]:
            raise ValueError("存在隔离记录，未发布")
        if not projection.exists():
            project(destination + "/processed/papers", projection, report)
    ids = []
    added = 0
    with connect(database) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS source_paper_map(source_id TEXT PRIMARY KEY,paper_id TEXT NOT NULL REFERENCES papers(paper_id))"
        )
        for row in rows:
            candidates = list(
                db.execute(
                    "SELECT paper_id FROM papers WHERE source_record_id=? OR (? IS NOT NULL AND lower(doi)=?)",
                    (row["source_record_id"], row["doi"], row["doi"]),
                )
            )
            aliases = db.execute(
                "SELECT paper_id FROM source_paper_map WHERE source_id=?",
                (row["source_record_id"],),
            ).fetchone()
            identities = {r[0] for r in candidates}
            if aliases:
                identities.add(aliases[0])
            if len(identities) > 1:
                raise ValueError("来源与DOI存在身份冲突，需核对后再发布")
            identity = (
                next(iter(identities))
                if identities
                else hashlib.sha256(
                    (
                        "doi:" + row["doi"]
                        if row["doi"]
                        else "source:" + row["source_record_id"]
                    ).encode()
                ).hexdigest()
            )
            if not identities:
                db.execute(
                    "INSERT INTO papers(paper_id,title,year,publication_date,doi,authors,venue,abstract,topic,source_record_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (
                        identity,
                        row["title"],
                        row["year"],
                        None,
                        row["doi"],
                        json.dumps(row["authors"], ensure_ascii=False),
                        row["venue"],
                        None,
                        row["topic"],
                        row["source_record_id"],
                    ),
                )
                added += 1
            db.execute(
                "INSERT OR REPLACE INTO source_paper_map VALUES(?,?)",
                (row["source_record_id"], identity),
            )
            db.execute(
                "INSERT OR IGNORE INTO source_observations VALUES(?,?,?,?)",
                (
                    row["source_record_id"],
                    identity,
                    batch,
                    json.dumps(row, ensure_ascii=False),
                ),
            )
            ids.append(identity)
        if ids and json.loads(job["sources"]):
            supplement(
                db,
                job["actor"],
                json.loads(job["sources"]),
                paper_ids=list(set(ids)),
                only_missing=False,
            )
    return {
        "batch": destination,
        "selected": len(rows),
        "added": added,
        "existing": len(rows) - added,
        "scope": "有界检索批次，年份2020起；不更新日精度完成日期",
    }


def snapshots():
    """只枚举应用自己的完整候选快照，不接受浏览器提交任意磁盘路径。"""
    result = []
    for path in (project_root() / "data/derived/dblp").glob("*/manifest.json"):
        try:
            record = json.loads(path.read_text())
            if (
                record.get("status") == "complete"
                and (path.parent / "records.jsonl").is_file()
            ):
                result.append(
                    {
                        "id": path.parent.name,
                        "records": record["records"],
                        "scope": "人工智能CCF目录候选（既有快照）",
                    }
                )
        except (ValueError, KeyError):
            continue
    return sorted(result, key=lambda x: x["id"])


def fetch_snapshot(worker, job):
    """顺序扫描冻结的本地DBLP索引；扫描位置与已命中数分别保存，重启可继续。"""
    path = project_root() / "data/derived/dblp" / job["snapshot"] / "records.jsonl"
    if job["snapshot"] not in {s["id"] for s in snapshots()}:
        raise ValueError("已选择的快照不再完整可用")
    with connect(worker.database) as db:
        selected = sum(
            int(json.loads(r[0])["result"]["hits"]["@sent"])
            for r in db.execute(
                "SELECT response FROM discovery_pages WHERE job_id=?", (job["id"],)
            )
        )
    hits = []
    scanned = job["offset"]
    terms = job["query"].casefold().split()
    exhausted = True
    with path.open() as stream:
        for index, line in enumerate(stream):
            if index < job["offset"]:
                continue
            scanned = index + 1
            row = json.loads(line)
            text = (
                str(row.get("title", "")) + " " + str(row.get("venue", ""))
            ).casefold()
            if all(t in text for t in terms):
                hits.append({"_normalized": row})
            if (
                len(hits) >= min(100, job["limit_count"] - selected)
                or scanned - job["offset"] >= 50000
            ):
                exhausted = False
                break
    body = {
        "result": {
            "hits": {"@sent": len(hits), "@total": selected + len(hits), "hit": hits}
        }
    }
    with connect(worker.database) as db:
        db.execute(
            "INSERT INTO discovery_pages VALUES(?,?,?)",
            (job["id"], job["offset"], json.dumps(body, ensure_ascii=False)),
        )
        db.execute(
            "UPDATE discovery_jobs SET resume_state=?,offset=?,total=?,state=CASE WHEN state='paused' THEN state ELSE ? END,message=?,updated=? WHERE id=?",
            (
                (
                    "processing"
                    if exhausted or selected + len(hits) >= job["limit_count"]
                    else "fetching"
                ),
                scanned,
                selected + len(hits),
                (
                    "processing"
                    if exhausted or selected + len(hits) >= job["limit_count"]
                    else "fetching"
                ),
                "本地DBLP快照扫描；目录范围以快照说明为准",
                time.time(),
                job["id"],
            ),
        )
