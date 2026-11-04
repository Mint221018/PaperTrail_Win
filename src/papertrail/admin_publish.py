"""有界批次原始响应进入HDFS和Spark，随后事务发布查询投影；日期覆盖由队列单独确认。"""

import hashlib
import json
import subprocess
from pathlib import Path

from .adapters.openalex import normalize
from .io import write_json
from .store import connect
from .runtime import (
    hdfs_executable,
    hdfs_path,
    project_root as publication_project_root,
)


def publish_day(database, job, pages):
    """重复执行相同检查点复用内容批次；未完整处理时不推进管理端完成日期。"""
    from .ingest.batch import process, publish
    from .ingest.workflow import upload
    from .ingest.pilot import ensure_hdfs, annotate_catalog
    from .ingest.publication import publication_record
    from .admin_store import event
    from .ingest.pilot import exclusive_run

    # 与已有命令行流程共用采集锁，避免同时启动两套Spark或覆盖同一查询库。
    with exclusive_run(publication_project_root() / "data/pilot/.run.lock"):
        strict = job.get("screening_policy") == "papers-v1"
        context = (
            [
                "bounded-v1",
                job["id"],
                job.get("window_attempt", 0),
                job["group_id"],
                job.get("window_end") or job["day"],
                job.get("screening_policy"),
                pages,
            ]
            if "publish_rowid" in job
            else (["papers-v1", pages] if strict else pages)
        )
        if job.get("admission"):
            from .admission_publish import context as admission_context

            context = admission_context(job["id"], pages)
        body = json.dumps(
            context,
            sort_keys=True,
            ensure_ascii=False,
        )
        batch = ("admission-" if job.get("admission") else "admin-") + hashlib.sha256(
            body.encode()
        ).hexdigest()[:20]
        from .data_contract import batch_root, write_batch
        from .runtime import project_root

        # 先复用已提交回执，不能因缓存过期重新判定或改写已归档原始批次。
        with connect(database) as db:
            from .paper_repository import initialize

            initialize(db)
            if db.execute(
                "SELECT 1 FROM retired_ingest_batches WHERE batch=?", (batch,)
            ).fetchone():
                raise ValueError(
                    "此原始批次的论文已删除，请新建收录任务，不能重放旧回执"
                )
            receipt = db.execute(
                "SELECT report FROM ingest_publications WHERE batch=?", (batch,)
            ).fetchone()
            if receipt:
                return json.loads(receipt[0])
        root = batch_root(project_root(), "openalex", batch, "admin")
        raw = root / "raw"
        raw.mkdir(parents=True, exist_ok=True)
        works = {w["id"]: w for p in pages for w in p["results"]}
        observed = max(p.get("_papertrail_observed_at", job["created"]) for p in pages)
        from datetime import datetime, timezone

        observed = datetime.fromtimestamp(observed, timezone.utc).isoformat()
        from .paper_model import SourceRecord

        records, quarantined, assessments = [], [], {}
        screened = {"accept": 0, "exclude": 0, "review": 0, "date_unverified": 0}
        if (raw / "manifest.json").exists():
            records = [
                json.loads(line)
                for line in (raw / "records.jsonl").read_text().splitlines()
            ]
            quarantined = json.loads((raw / "quarantine.json").read_text())
            quality_path = raw / "quality.json"
            if strict and not quality_path.is_file():
                raise ValueError("批次缺少冻结的质量依据，不能重新猜测")
            assessments = json.loads(quality_path.read_text()) if strict else {}
            write_batch(
                raw, records, pages, quarantined, assessments if strict else None
            )
            for check in assessments.values():
                screened[check["decision"]] += 1
                screened["date_unverified"] += int(check["decision"] == "accept")
        else:
            # 缺失/异常摘要保留原因，不联机访问ACL，以免拖住整批元数据发布。
            for work in works.values():
                try:
                    if strict:
                        from .paper_screening import assess, cached_registry

                        check = assess(work, job["group_id"], cached_registry(work))
                        assessments[work["id"]] = check
                        screened[check["decision"]] += 1
                        if check["decision"] != "accept":
                            quarantined.append(
                                {
                                    **check,
                                    "reason": check["reasons"][0],
                                    "error_type": "screening",
                                }
                            )
                            continue
                        screened["date_unverified"] += 1
                    record = normalize(work, batch, observed)
                    valid = SourceRecord.from_mapping(record)
                    if "invalid_publication_date" in valid.issues:
                        raise ValueError("来源年份与日期不一致")
                    if strict:
                        record["date_precision"] = "unverified"
                        record["date_status"] = assessments[work["id"]]["date_status"]
                    records.append(record)
                except (ValueError, TypeError, KeyError, AttributeError) as error:
                    if (
                        strict
                        and assessments.get(work["id"], {}).get("decision") == "accept"
                    ):
                        check = assessments[work["id"]]
                        check.update(
                            decision="review",
                            reasons=["normalization_failed"],
                            reason_text="基础字段无法规范化，需核实来源数据",
                        )
                        screened["accept"] -= 1
                        screened["date_unverified"] -= 1
                        screened["review"] += 1
                    # 缺少核心信息的记录留在原始响应及隔离清单，不能冒充可检索论文。
                    # 其余有效论文继续处理；管理员在任务结果看到隔离数和批次位置。
                    quarantined.append(
                        {
                            "source_id": work.get("id"),
                            "reason": str(error),
                            "error_type": type(error).__name__,
                        }
                    )
            annotate_catalog(records, "config/reference/ccf2026.json")
            write_batch(
                raw, records, pages, quarantined, assessments if strict else None
            )
        ensure_hdfs()
        destination = (
            hdfs_path("admin", batch)
            if root.parent.name == "admin"
            else hdfs_path("ingest", "openalex", batch)
        )
        if job.get("admission"):
            # 按篇收录兼容中文/空格项目路径；内容指纹覆盖原始批次全部已登记文件。
            manifest = json.loads((raw / "manifest.json").read_text())
            manifest["sha256"] = hashlib.sha256(
                json.dumps(manifest["files"], sort_keys=True).encode()
            ).hexdigest()
            write_json(raw / "manifest.json", manifest)
            from .hdfs_transfer import upload_archive

            upload_archive(raw, destination + "/raw")
        else:
            upload(raw, destination + "/raw")
        if not records:
            result = {
                "batch": destination,
                "papers": 0,
                "added": 0,
                "updated": 0,
                "note": "全部来源页已归档；有效记录为空",
                "quarantined": len(quarantined),
                "screening": screened if strict else None,
                "screening_policy": "papers-v1" if strict else "legacy",
                "excluded_source_ids": [item["source_id"] for item in quarantined],
                "local_raw": str(raw.relative_to(project_root())),
            }
            with connect(database) as db:
                db.execute(
                    "INSERT INTO ingest_publications VALUES(?,?)",
                    (batch, json.dumps(result, ensure_ascii=False)),
                )
            return result
        report_path = root / "processing.json"
        processed = destination + "/processed"
        hdfs = hdfs_executable()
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
                job.get("window_end") or job["day"],
                "论文库统一采集：来源分类" + str(job["group_id"]),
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
        projected = {r["source_record_id"]: r for r in papers}
        with connect(database) as db:
            # 每条保存点必须嵌套在同一批事务，不能因RELEASE提前提交，破坏重试原子性。
            db.execute("BEGIN IMMEDIATE")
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
            added_ids, observed_ids = set(), set()
            identity_reviews = []
            # Spark可将两个来源ID归为一篇论文，但每个来源的观测和别名都必须入账。
            # 不能只遍历去重后的展示行，否则第二个ID的引用将无法定位。
            for normalized in records:
                from .publication_reviews import merge_publication_record

                source_id = normalized["source_record_id"]
                paper = projected.get(source_id, normalized)
                merged, review = merge_publication_record(
                    db,
                    {
                        **paper,
                        **normalized,
                        "venue": paper.get("venue") or normalized.get("venue"),
                    },
                )
                if review:
                    identity_reviews.append(review)
                    if strict:
                        screened["accept"] -= 1
                        screened["date_unverified"] -= 1
                        screened["review"] += 1
                    continue
                identity = merged["paper_id"]
                if strict:
                    from .paper_screening import remember

                    remember(db, identity, assessments[source_id])
                observed_ids.add(identity)
                if merged["added"]:
                    added_ids.add(identity)
                work = works[source_id]
                # 来源缺失和重新观测不能清除Crossref等其他来源已取得的引用。
                for target in set(work.get("referenced_works") or []):
                    from .paper_repository import identity_for_source

                    found = identity_for_source(db, target)
                    db.execute(
                        "INSERT OR IGNORE INTO paper_references VALUES(?,?,?,?)",
                        (identity, target, found, observed),
                    )
                # 新增论文有正式发表链接，已有文件资产继续保留，下载另行补全。
                db.execute(
                    "INSERT OR IGNORE INTO paper_publications VALUES(?,?)",
                    (
                        identity,
                        json.dumps(publication_record(work), ensure_ascii=False),
                    ),
                )
            added, updated = len(added_ids), len(observed_ids - added_ids)
            result = {
                "batch": destination,
                "papers": len(observed_ids),
                "source_records": len(records),
                "added": added,
                "updated": updated,
                "report": report,
                "quarantined": len(quarantined) + len(identity_reviews),
                "identity_conflicts": len(identity_reviews),
                "identity_reviews": identity_reviews,
                "screening": screened if strict else None,
                "screening_policy": "papers-v1" if strict else "legacy",
                # 冲突条目不得因命中旧DOI被排入引用/全文补全或用户论文集合。
                "excluded_source_ids": [item["source_id"] for item in quarantined]
                + [item["source_id"] for item in identity_reviews],
                "local_raw": str(raw.relative_to(project_root())),
            }
            # 发布回执与论文同一事务提交。进程恰好在提交后、更新队列前退出时，重启复用回执，
            # 既不重复合入，也不把首次新增错误统计成零；队列随后仍可登记同一覆盖区间。
            db.execute(
                "INSERT INTO ingest_publications VALUES(?,?)",
                (batch, json.dumps(result, ensure_ascii=False)),
            )
            if not job.get("admission"):
                event(
                    db,
                    job["id"],
                    f"Spark结果入库：新增{added}篇，重新观测{updated}篇；全文和引文书目另行补全",
                )
        return result
