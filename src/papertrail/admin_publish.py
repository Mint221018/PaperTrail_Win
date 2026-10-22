"""按日原始响应进入HDFS和Spark，随后事务发布查询投影；不在HTTP请求线程计算。"""

import hashlib
import json
import os
import subprocess
from pathlib import Path

from .adapters.openalex import normalize
from .io import write_json
from .store import connect


def publish_day(database, job, pages):
    """重复执行相同检查点复用内容批次；未完整处理时不推进管理端完成日期。"""
    from .ingest.batch import process, publish
    from .ingest.workflow import upload
    from .ingest.pilot import ensure_hdfs, annotate_catalog
    from .ingest.publication import publication_record
    from .admin_store import event
    from .ingest.pilot import exclusive_run

    # 与已有命令行流程共用采集锁，避免同时启动两套Spark或覆盖同一查询库。
    with exclusive_run("data/pilot/.run.lock"):
        body = json.dumps(pages, sort_keys=True, ensure_ascii=False)
        batch = "admin-" + hashlib.sha256(body.encode()).hexdigest()[:20]
        root = Path("data/admin") / batch
        raw = root / "raw"
        raw.mkdir(parents=True, exist_ok=True)
        works = {w["id"]: w for p in pages for w in p["results"]}
        observed = max(p.get("_papertrail_observed_at", job["created"]) for p in pages)
        from datetime import datetime, timezone

        observed = datetime.fromtimestamp(observed, timezone.utc).isoformat()
        records = [normalize(w, batch, observed) for w in works.values()]
        annotate_catalog(records, "config/reference/ccf2026.json")
        (raw / "responses.json").write_text(body)
        (raw / "records.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records)
        )
        write_json(
            raw / "manifest.json",
            {
                "status": "complete",
                "batch_id": batch,
                "records": len(records),
                "sha256": hashlib.sha256(body.encode()).hexdigest(),
            },
        )
        ensure_hdfs()
        destination = (
            "hdfs://localhost:9000/user/"
            + os.environ.get("USER", "tonylizt")
            + "/papertrail/admin/"
            + batch
        )
        upload(raw, destination + "/raw")
        if not records:
            return {
                "batch": destination,
                "papers": 0,
                "added": 0,
                "updated": 0,
                "note": "完整分页的空日期已归档",
            }
        report_path = root / "processing.json"
        processed = destination + "/processed"
        hdfs = str(Path(os.environ["HADOOP_HOME"]) / "bin/hdfs")
        if not report_path.exists():
            if (
                subprocess.run(
                    [hdfs, "dfs", "-test", "-e", processed], capture_output=True
                ).returncode
                == 0
            ):
                # 只移除本批没有完成报告的计算输出；原始响应与已发布批次不删除。
                subprocess.run(
                    [hdfs, "dfs", "-rm", "-r", processed],
                    check=True,
                    capture_output=True,
                )
            report = process(
                [destination + "/raw/records.jsonl"],
                processed,
                report_path,
                "config/reference/ccf2026.json",
                job["day"],
                "管理员按日更新：来源主分类" + str(job["group_id"]),
            )
        else:
            report = json.loads(report_path.read_text())
        if report["rejected_records"]:
            raise ValueError("当日存在隔离记录，不能标为完整发布")
        projection = root / "projection.db"
        if not projection.exists():
            publish(processed + "/papers", projection, report_path)
        with connect(projection) as source:
            papers = [dict(r) for r in source.execute("SELECT * FROM papers")]
        with connect(database) as db:
            # 发布和引文关联均按来源ID定位；避免目录扩大后每条关系扫描整张论文表。
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_papers_source_record ON papers(source_record_id)"
            )
            for col, kind in (
                ("cited_by_count", "INTEGER"),
                ("citation_observed_at", "TEXT"),
            ):
                if col not in {r[1] for r in db.execute("PRAGMA table_info(papers)")}:
                    db.execute("ALTER TABLE papers ADD COLUMN " + col + " " + kind)
            db.execute(
                "CREATE TABLE IF NOT EXISTS paper_references(source_paper_id TEXT NOT NULL REFERENCES papers(paper_id),target_source_id TEXT NOT NULL,target_paper_id TEXT,observed_at TEXT,PRIMARY KEY(source_paper_id,target_source_id))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS source_paper_map(source_id TEXT PRIMARY KEY,paper_id TEXT NOT NULL REFERENCES papers(paper_id))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS paper_publications(paper_id TEXT PRIMARY KEY REFERENCES papers(paper_id),record_json TEXT NOT NULL)"
            )
            added, updated = 0, 0
            for paper in papers:
                # 来源ID优先复用已有稳定身份。DOI被上游修正时不让用户收藏断开或复制新论文。
                existing = db.execute(
                    "SELECT paper_id FROM papers WHERE source_record_id=?",
                    (paper["source_record_id"],),
                ).fetchone()
                if not existing:
                    existing = db.execute(
                        "SELECT paper_id FROM source_paper_map WHERE source_id=?",
                        (paper["source_record_id"],),
                    ).fetchone()
                identity = existing[0] if existing else paper["paper_id"]
                exists = db.execute(
                    "SELECT 1 FROM papers WHERE paper_id=?", (identity,)
                ).fetchone()
                added += not bool(exists)
                updated += bool(exists)
                paper["paper_id"] = identity
                columns = list(paper)
                db.execute(
                    "INSERT INTO papers("
                    + ",".join(columns)
                    + ") VALUES("
                    + ",".join("?" for _ in columns)
                    + ") ON CONFLICT(paper_id) DO UPDATE SET "
                    + ",".join(
                        c + "=excluded." + c for c in columns if c != "paper_id"
                    ),
                    list(paper.values()),
                )
                db.execute(
                    "INSERT OR REPLACE INTO source_paper_map VALUES(?,?)",
                    (paper["source_record_id"], identity),
                )
                work = works[paper["source_record_id"]]
                db.execute(
                    "DELETE FROM paper_references WHERE source_paper_id=?", (identity,)
                )
                for target in set(work.get("referenced_works") or []):
                    found = db.execute(
                        "SELECT paper_id FROM papers WHERE source_record_id=?",
                        (target,),
                    ).fetchone()
                    db.execute(
                        "INSERT OR IGNORE INTO paper_references VALUES(?,?,?,?)",
                        (identity, target, found[0] if found else None, observed),
                    )
                # 新增论文有正式发表链接，已有文件资产继续保留，下载另行补全。
                db.execute(
                    "INSERT OR IGNORE INTO paper_publications VALUES(?,?)",
                    (
                        identity,
                        json.dumps(publication_record(work), ensure_ascii=False),
                    ),
                )
            result = {
                "batch": destination,
                "papers": len(papers),
                "added": added,
                "updated": updated,
                "report": report,
            }
            event(
                db,
                job["id"],
                f"Spark结果入库：新增{added}篇，重新观测{updated}篇；全文和引文书目另行补全",
            )
        return result
