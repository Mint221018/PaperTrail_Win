"""现有库的可重复质量审计与安全基线登记：不下载、不改paper_id、不删除任何论文。"""

import json
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from .store import connect
from .paper_model import SourceRecord, Paper, doi_key
from .paper_repository import merge_source, initialize, remember_version
from .local_documents import registered_pdf


def audit(database, record=False):
    """返回主体字段、DOI重复、文件有效性与来源登记结果；record仅增添审计/映射，不修正书目。

    legacy记录时间是本机基线登记时间，不冒充原始抓取时间。重复身份或坏数据留报告待核实。
    """
    result = {
        "schema_version": 1,
        "papers": 0,
        "missing_fields": Counter(),
        "invalid_core": [],
        "warnings": [],
        "duplicate_dois": [],
        "files": Counter(),
        "baseline_recorded": 0,
        "identity_conflicts": [],
        "changes_to_bibliography": 0,
    }
    dois = {}
    observed = datetime.now(timezone.utc).isoformat()
    with connect(database) as db:
        if record:
            initialize(db)
        tables = {
            r[0]
            for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        rows = db.execute("SELECT * FROM papers ORDER BY paper_id").fetchall()
        for row in rows:
            paper = dict(row)
            pid = paper["paper_id"]
            result["papers"] += 1
            raw = {
                **paper,
                "source": "legacy",
                "source_record_id": paper["source_record_id"],
                "batch_id": "baseline-v1",
                "collected_at": observed,
                "baseline_note": "来源为旧查询库快照，登记时间不等于上游抓取时间",
            }
            try:
                model = Paper.from_row(paper)
                normalized = SourceRecord.from_mapping(raw)
                result["missing_fields"].update(model.missing)
                if normalized.issues:
                    result["warnings"].append(
                        {"paper_id": pid, "issues": list(normalized.issues)}
                    )
            except (ValueError, TypeError) as error:
                result["invalid_core"].append(
                    {"paper_id": pid, "issues": ["core_validation_failed"]}
                )
                continue
            doi = doi_key(paper.get("doi"))
            if doi:
                dois.setdefault(doi, []).append(pid)
            if record:
                # 即使字段可规范化，也不在基线登记时静默改旧值。仅写观测和来源别名。
                try:
                    db.execute("SAVEPOINT baseline_one")
                    merged = merge_source(db, raw, preferred_id=pid)
                    result["changes_to_bibliography"] += merged["changed_fields"]
                    result["baseline_recorded"] += 1
                    db.execute("RELEASE baseline_one")
                except ValueError:
                    db.execute("ROLLBACK TO baseline_one")
                    db.execute("RELEASE baseline_one")
                    result["identity_conflicts"].append(pid)
            for kind, table in (
                ("arxiv", "paper_assets"),
                ("published", "paper_publications"),
            ):
                if table not in tables:
                    continue
                asset = db.execute(
                    "SELECT * FROM " + table + " WHERE paper_id=?", (pid,)
                ).fetchone()
                data = (
                    json.loads(asset["record_json"])
                    if asset and kind == "published"
                    else dict(asset) if asset else {}
                )
                status = (
                    data.get("download_status")
                    if kind == "published"
                    else data.get("status")
                )
                if status == "complete":
                    valid = registered_pdf(db, pid, kind)
                    result["files"][
                        kind + "_valid" if valid else kind + "_invalid"
                    ] += 1
                    if record and valid:
                        remember_version(db, pid, kind, data)
        result["duplicate_dois"] = [
            {"doi": doi, "paper_ids": ids}
            for doi, ids in sorted(dois.items())
            if len(ids) > 1
        ]
    result["missing_fields"] = dict(result["missing_fields"])
    result["files"] = dict(result["files"])
    return result
