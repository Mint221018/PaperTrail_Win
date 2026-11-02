"""归档本次任务的输入、结果、引文及实际文件，用Spark生成可复核的批量结果。"""

import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

from . import enrichment_store as repository
from .local_documents import registered_pdf
from .runtime import project_root, hdfs_path
from .store import connect


def write_rows(path, rows):
    """稳定JSON行输出用于内容指纹和Spark读取，空文件也明确保留。"""
    with path.open("w") as stream:
        for row in rows:
            stream.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")


def archive_job(database, identity):
    """只归档本次选定论文；返回HDFS路径和Spark统计。失败保留业务结果以便重试。

    本地暂存目录自动清理；已登记的真实论文文件继续用于阅读，不属于临时测试数据。
    """
    from .hdfs_transfer import upload_archive
    from pyspark.sql import SparkSession
    from pyspark.sql.functions import input_file_name

    base = project_root() / "data/enrichment/staging"
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f"job-{identity}-", dir=base) as temporary:
        root = Path(temporary)
        with connect(database) as db:
            db.execute("BEGIN")
            job = repository.job_view(db, identity)
            if job["done"] != job["total"]:
                raise ValueError("仍有未完成项，不能归档")
            inputs = [
                dict(r)
                for r in db.execute(
                    "SELECT p.paper_id,p.title,e.work_json FROM enrichment_papers e JOIN papers p ON p.paper_id=e.paper_id WHERE e.job_id=? ORDER BY p.paper_id",
                    (identity,),
                )
            ]
            results = [
                dict(r)
                for r in db.execute(
                    "SELECT paper_id,stage,state,reason,details AS details_json FROM enrichment_items WHERE job_id=? ORDER BY paper_id,stage",
                    (identity,),
                )
            ]
            from .citation_repository import CitationRepository

            citation_repository = CitationRepository(db)
            references = []
            tables = {
                r[0]
                for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if (
                "references" in job["sources"] or "crossref" in job["sources"]
            ) and "paper_references" in tables:
                for row in db.execute(
                    """SELECT r.source_paper_id,r.target_source_id,r.target_paper_id FROM paper_references r
                  JOIN enrichment_papers e ON e.paper_id=r.source_paper_id WHERE e.job_id=? ORDER BY r.source_paper_id,r.target_source_id""",
                    (identity,),
                ):
                    ref = dict(row)
                    if "bibliographic_records" in tables:
                        book = db.execute(
                            "SELECT title,year,authors,doi FROM bibliographic_records WHERE source_id=?",
                            (ref["target_source_id"],),
                        ).fetchone()
                        if book:
                            ref.update(dict(book))
                    # 与网页图共用可靠身份规则；冲突作为独立待核对目标，不能被别名聚合吞掉。
                    target = citation_repository.resolve(ref["target_source_id"],ref["target_paper_id"])
                    ref.update(graph_target_key=target["id"],graph_target_kind=target["kind"],
                               resolved_paper_id=target["paper_id"],identity_status=target["identity_status"])
                    references.append(ref)
            aliases = [
                dict(a)
                for a in db.execute(
                    """SELECT DISTINCT a.alias,a.target_key FROM reference_aliases a JOIN paper_references r
                ON r.target_source_id=a.alias JOIN enrichment_papers e ON e.paper_id=r.source_paper_id WHERE e.job_id=?""",
                    (identity,),
                )
            ]
            write_rows(root / "reference-aliases.jsonl", aliases)
            targets = [
                dict(t)
                for t in db.execute(
                    """SELECT DISTINCT t.target_key,t.doi,t.openalex_id,t.state,t.method,t.reason,t.errors,t.next_run,t.updated
                FROM reference_targets t JOIN reference_tasks x ON x.target_key=t.target_key WHERE x.job_id=?""",
                    (identity,),
                )
            ]
            write_rows(root / "reference-targets.jsonl", targets)
            write_rows(root / "request-metrics.jsonl", job.get("metrics", []))

            for filename, table in (
                ("crossref.jsonl", "crossref_records"),
                ("crossref-references.jsonl", "crossref_references"),
            ):
                extra = (
                    [
                        dict(r)
                        for r in db.execute(
                            "SELECT c.* FROM "
                            + table
                            + " c JOIN enrichment_papers e ON e.paper_id=c.paper_id WHERE e.job_id=?",
                            (identity,),
                        )
                    ]
                    if table in tables and "crossref" in job["sources"]
                    else []
                )
                write_rows(root / filename, extra)
            artifacts = {
                (row["paper_id"], row["stage"]): json.loads(row["details_json"]).get(
                    "artifact"
                )
                for row in results
            }
            states = {(row["paper_id"], row["stage"]): row["state"] for row in results}
            documents = []
            for paper in inputs:
                for kind in ("arxiv", "published"):
                    # 只归档用户选择且实际成功的阶段，单做书目补全不顺带上传全套PDF。
                    if (
                        kind not in job["sources"]
                        or states.get((paper["paper_id"], kind)) != "complete"
                    ):
                        continue
                    artifact = artifacts.get(
                        (paper["paper_id"], "arxiv" if kind == "arxiv" else "published")
                    )
                    verified = (
                        frozen_document(artifact)
                        if artifact
                        else registered_pdf(db, paper["paper_id"], kind)
                    )
                    if not verified:
                        continue
                    path, digest = verified
                    relative = Path("documents") / kind / (paper["paper_id"] + ".pdf")
                    target = root / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        os.link(path, target)
                    except OSError:
                        shutil.copyfile(path, target)
                    documents.append(
                        {
                            "paper_id": paper["paper_id"],
                            "kind": kind,
                            "sha256": digest,
                            "file": str(relative),
                        }
                    )
                    if artifact:
                        textpath = artifact.get("text_path")
                    elif kind == "arxiv":
                        asset = db.execute(
                            "SELECT text_path FROM paper_assets WHERE paper_id=?",
                            (paper["paper_id"],),
                        ).fetchone()
                        textpath = asset[0] if asset else None
                    else:
                        saved = db.execute(
                            "SELECT record_json FROM paper_publications WHERE paper_id=?",
                            (paper["paper_id"],),
                        ).fetchone()
                        textpath = (
                            json.loads(saved[0]).get("text_path") if saved else None
                        )
                    if textpath:
                        path = Path(textpath)
                        path = (
                            (project_root() / path).resolve()
                            if not path.is_absolute()
                            else path.resolve()
                        )
                        if (
                            path.is_relative_to(
                                (project_root() / "data/fulltext").resolve()
                            )
                            and path.is_file()
                        ):
                            texttarget = (
                                root
                                / "texts"
                                / (paper["paper_id"] + "-" + kind + ".txt")
                            )
                            texttarget.parent.mkdir(exist_ok=True)
                            shutil.copyfile(path, texttarget)
        write_rows(root / "papers.jsonl", inputs)
        write_rows(root / "records.jsonl", results)
        write_rows(root / "references.jsonl", references)
        write_rows(root / "documents.jsonl", documents)
        digest = hashlib.sha256()
        for name in (
            "papers.jsonl",
            "records.jsonl",
            "references.jsonl",
            "documents.jsonl",
            "crossref.jsonl",
            "crossref-references.jsonl",
            "reference-aliases.jsonl",
            "reference-targets.jsonl",
            "request-metrics.jsonl",
        ):
            digest.update((root / name).read_bytes())
        content = digest.hexdigest()
        manifest = {
            "sha256": content,
            "papers": len(inputs),
            "items": len(results),
            "references": len(references),
            "documents": len(documents),
            "sources": job["sources"],
        }
        (root / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2)
        )
        destination = hdfs_path("enrichment", content[:20])
        upload_archive(root, destination)
        spark = SparkSession.builder.appName(
            "PaperTrail-EnrichmentArchive"
        ).getOrCreate()
        spark.sparkContext.setLogLevel("WARN")
        try:
            records = spark.read.schema(
                "paper_id string,stage string,state string,reason string,details_json string"
            ).json(destination + "/records.jsonl")
            if records.count() != job["total"]:
                raise ValueError("HDFS补全结果数量不符")
            papers = spark.read.schema(
                "paper_id string,title string,work_json string"
            ).json(destination + "/papers.jsonl")
            if papers.select("paper_id").distinct().count() != job["paper_count"]:
                raise ValueError("HDFS论文身份数量不符")
            records.write.mode("overwrite").parquet(destination + "/processed/items")
            papers.write.mode("overwrite").parquet(destination + "/processed/papers")
            counts = [
                r.asDict() for r in records.groupBy("stage", "state").count().collect()
            ]
            # 身份在输入快照中固定；Spark按同一身份去重、计算批次入度/出度。
            from .citation_analysis import aggregate
            from pyspark.sql import functions as F

            edges = spark.read.schema(
                "source_paper_id string,target_source_id string,target_paper_id string,title string,"
                "graph_target_key string,graph_target_kind string,resolved_paper_id string,identity_status string"
            ).json(destination + "/references.jsonl")
            unique,degrees = aggregate(edges)
            unique.write.mode("overwrite").parquet(destination + "/processed/references")
            degrees.write.mode("overwrite").parquet(destination + "/processed/citation-degrees")
            unique.groupBy("canonical_target").agg(
                F.countDistinct("source_paper_id").alias("citing_papers")
            ).write.mode("overwrite").parquet(destination + "/processed/reference-reuse")
            unique_edges = unique.count()
            degree_nodes = degrees.count()
            texts = 0
            if (root / "texts").exists():
                text = spark.read.text(
                    destination + "/texts/*.txt", wholetext=True
                ).withColumn("source_file", input_file_name())
                texts = text.count()
                text.write.mode("overwrite").parquet(destination + "/processed/texts")
            report = {
                "path": destination,
                **manifest,
                "counts": counts,
                "texts": texts,
                "canonical_reference_edges": unique_edges,
                "citation_degree_nodes": degree_nodes,
                "citation_identity_schema": "citation-node-v1",
                "citation_scope": "本次补全任务冻结来源论文的已采集关系；不是全库或全球被引次数",
                "verified": True,
            }
            output = project_root() / "data/enrichment/reports"
            output.mkdir(parents=True, exist_ok=True)
            (output / f"job-{identity}.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2)
            )
            return report
        finally:
            spark.stop()


def frozen_document(record):
    """验证任务完成时冻结的文件与指纹；损坏不能静默改用后来版本。"""
    from .local_documents import verified_content

    value, digest = record.get("pdf_path"), record.get("sha256")
    if not value or not digest:
        raise ValueError("冻结文件缺少路径或指纹")
    path = Path(value)
    path = (
        (project_root() / path).resolve() if not path.is_absolute() else path.resolve()
    )
    if (
        not path.is_relative_to((project_root() / "data/fulltext").resolve())
        or not path.is_file()
    ):
        raise ValueError("冻结文件缺失或越过原文目录")
    stat = path.stat()
    if not verified_content(str(path), stat.st_size, stat.st_mtime_ns, digest):
        raise ValueError("冻结文件指纹不符，不能归档成后来版本")
    return path, digest
