"""书目与正式版本的自动补全入口；用于独立修复已有库，也由一键采集流程调用。"""
import argparse
import hashlib
import json
import os
import shutil
from pathlib import Path

from ..io import write_json
from ..store import connect
from .bibliography import enrich_references
from .http import SourceClient
from .registry import reconcile_arxiv
from .publication import enrich_publications


def load_works(database_path, metadata_path=None):
    """从实际采集批次读取原始work，缺少批次时按库内来源ID自动查询，不依赖人工浏览。"""
    if metadata_path is None:
        with connect(database_path) as db:
            row = db.execute("SELECT value FROM metadata WHERE key='report'").fetchone()
        batch_id = json.loads(row[0]).get("batch_id") if row else None
        candidate = Path("data/pilot") / batch_id / "metadata" if batch_id else None
        if candidate and candidate.is_dir():
            metadata_path = candidate
    if metadata_path:
        works = {}
        for path in Path(metadata_path).glob("*.json"):
            snapshot = json.loads(path.read_text())
            if isinstance(snapshot, dict) and isinstance(snapshot.get("response"), dict):
                for work in snapshot["response"].get("results", []):
                    works[work["id"]] = work
        if works:
            return list(works.values())
    with connect(database_path) as db:
        ids = [row[0] for row in db.execute("SELECT DISTINCT source_record_id FROM papers") if row[0].startswith("https://openalex.org/W")]
    client = SourceClient()
    return [client.json("https://api.openalex.org/works/" + value.rsplit("/", 1)[1]) for value in ids]


def archive_library(database_path):
    """把书目、版本依据和已核验的公开终稿归档到HDFS；内容相同复用同一批次。

    PDF仍保留本地供阅读；数据库存路径及指纹。此阶段不改动历史原始批次。
    """
    from .pilot import ensure_hdfs
    from .workflow import upload
    from .fulltext import fingerprint
    with connect(database_path) as db:
        catalog = [dict(row) for row in db.execute("SELECT * FROM bibliographic_records ORDER BY source_id")]
        publications = [dict(row) for row in db.execute("SELECT * FROM paper_publications ORDER BY paper_id")]
        verifications = [dict(row) for row in db.execute("SELECT * FROM bibliographic_verifications ORDER BY source_id")]
    # 原始值和登记值随结果归档，后续修正仍能解释此次采用了哪份数据。
    records = [{"type": "bibliography", **row} for row in catalog] + [{"type": "publication", **row} for row in publications] + [{"type": "verification", **row} for row in verifications]
    body = "".join(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n" for row in records)
    batch_id = hashlib.sha256(body.encode()).hexdigest()[:20]
    directory = Path("data/enrichment/archives") / batch_id
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "records.jsonl").write_text(body)
    write_json(directory / "manifest.json", {"status": "complete", "records": len(records), "batch_id": batch_id})
    for row in publications:
        record = json.loads(row["record_json"])
        if record.get("download_status") != "complete":
            continue
        source = Path(record["pdf_path"])
        if fingerprint(source) != record["sha256"]:
            raise ValueError("正式版文件指纹变化，不能归档")
        for field in ("pdf_path", "text_path"):
            source = Path(record[field])
            target = directory / source.name
            if not target.exists():
                os.link(source, target)
    ensure_hdfs()
    destination = "hdfs://localhost:9000/user/" + os.environ.get("USER", "tonylizt") + "/papertrail/library/" + batch_id
    upload(directory, destination)
    shutil.rmtree(directory)
    return destination


def run(database_path="data/app/pilot.db", metadata_path=None, archive=True, retry_unavailable=False):
    """补全全部引文目标及库内论文正式版本，保存逐项状态；无人工指定论文或链接。"""
    works = load_works(database_path, metadata_path)
    publications = enrich_publications(database_path, works, retry_unavailable=retry_unavailable)
    references = enrich_references(database_path, SourceClient())
    registry = reconcile_arxiv(database_path, SourceClient())
    report = {"status": "complete" if references["failed_batches"] == 0 and registry["failed_batches"] == 0 else "partial",
              "publications": publications, "references": references, "registry": registry}
    if archive:
        report["hdfs_archive"] = archive_library(database_path)
    with connect(database_path) as db:
        db.execute("INSERT OR REPLACE INTO metadata VALUES('library_report',?)", (json.dumps(report, ensure_ascii=False),))
    write_json(Path("data/enrichment/library-report.json"), report)
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default="data/app/pilot.db")
    parser.add_argument("--metadata")
    parser.add_argument("--no-archive", action="store_true")
    parser.add_argument("--retry-unavailable", action="store_true", help="主动重试六小时内已失败的正式版链接")
    args = parser.parse_args()
    from .pilot import exclusive_run
    with exclusive_run("data/pilot/.run.lock"):
        result = run(args.database, args.metadata, not args.no_archive, args.retry_unavailable)
    raise SystemExit(0 if result["status"] == "complete" else 2)
