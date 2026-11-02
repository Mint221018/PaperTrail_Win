"""引用任务归档：冻结最小节点/来源边，HDFS持久化，独立Spark进程验证去重与度数。"""

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from .store import connect, write_retry
from .runtime import project_root, hdfs_path
from .io import write_json
from . import managed_storage as storage
from .hdfs_transfer import upload_archive
from .citation_repository import CitationRepository
from .work_control import WorkPaused


def freeze(database, identity, check):
    """注册受控路径后再写文件；已有完整冻结输入重用，避免重试悄悄改变统计口径。"""
    relative = "data/analysis/citations/" + identity
    remote = hdfs_path("analysis", "citations", identity)

    def register(db):
        from .data_lifecycle import blocked

        row = db.execute(
            "SELECT state,archive_revision FROM citation_jobs WHERE id=?", (identity,)
        ).fetchone()
        if not row or row[0] in ("paused", "cancelled") or blocked(db):
            raise WorkPaused()
        db.execute(
            "UPDATE citation_jobs SET local_root=?,hdfs_root=?,updated=? WHERE id=?",
            (relative, remote, time.time(), identity),
        )

    write_retry(database, register)
    root = storage.local_path(relative)
    with connect(database) as db:
        revision = db.execute(
            "SELECT archive_revision FROM citation_jobs WHERE id=?", (identity,)
        ).fetchone()[0]
    folder = root / ("input-" + str(revision))
    manifest = folder / "manifest.json"
    if manifest.exists():
        value = json.loads(manifest.read_text())
        digest = hashlib.sha256()
        for name in ("nodes.jsonl", "edges.jsonl"):
            with (folder / name).open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
        if digest.hexdigest() != value["sha256"]:
            raise ValueError("引用归档输入指纹不符，原始输入保留待核对")
        return root, remote, value
    folder.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    counts = {}
    try:
        with connect(database) as db:
            db.execute("BEGIN")
            repo = CitationRepository(db)

            def nodes():
                for row in db.execute(
                    "SELECT source_id,depth,phase,state FROM citation_items WHERE job_id=? ORDER BY source_id",
                    (identity,),
                ):
                    yield dict(row)

            def edges():
                keys = [
                    r[0]
                    for r in db.execute(
                        "SELECT DISTINCT COALESCE(b.canonical_id,i.source_id) FROM citation_items i LEFT JOIN bibliographic_records b ON b.source_id=i.source_id WHERE i.job_id=? AND i.phase='relations'",
                        (identity,),
                    )
                ]
                for row in db.execute(
                    "SELECT e.* FROM citation_edges e WHERE source_id IN (SELECT value FROM json_each(?)) OR EXISTS(SELECT 1 FROM citation_job_edges j WHERE j.job_id=? AND j.source_id=e.source_id AND j.target_source_id=e.target_source_id AND j.provider=e.provider) ORDER BY source_id,target_source_id,provider",
                    (json.dumps(keys), identity),
                ):
                    source = repo.resolve(row["source_id"], row["source_paper_id"])
                    target = repo.resolve(
                        row["target_source_id"], row["target_paper_id"]
                    )
                    yield dict(
                        source_paper_id=source["id"],
                        graph_target_key=target["id"],
                        resolved_paper_id=target.get("paper_id"),
                        graph_target_kind=target["kind"],
                        provider=row["provider"],
                        target_source_id=row["target_source_id"],
                        observed_at=row["observed_at"],
                    )

            for name, rows in [("nodes.jsonl", nodes()), ("edges.jsonl", edges())]:
                count = 0
                with (folder / (name + ".tmp")).open("wb") as stream:
                    for row in rows:
                        if count % 100 == 0:
                            check()
                        body = (
                            json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n"
                        ).encode()
                        stream.write(body)
                        digest.update(body)
                        count += 1
                (folder / (name + ".tmp")).replace(folder / name)
                counts[name] = count
        value = dict(
            schema="citation-archive-v1",
            revision=revision,
            sha256=digest.hexdigest(),
            counts=counts,
            scope="本次冻结起点与已处理引用；不是全库被引统计",
        )
        check()
        write_json(manifest, value)
        return root, remote, value
    finally:
        for file in folder.glob("*.tmp"):
            file.unlink(missing_ok=True)


def archive_job(database, identity, check):
    """只处理显式创建的任务；取消时终止本任务进程组，既有共享关系不回滚。"""
    from .ingest.pilot import ensure_hdfs, exclusive_run

    root, remote, manifest = freeze(database, identity, check)
    suffix = str(manifest["revision"])
    report = root / ("result-" + suffix + ".json")
    input_folder = "input-" + suffix
    output_folder = "processed-" + suffix
    with exclusive_run(project_root() / "data/pilot/.run.lock"):
        check()
        ensure_hdfs()
        check()
        upload_archive(root / input_folder, remote + "/" + input_folder)
        check()
        if report.exists():
            saved = json.loads(report.read_text())
            if saved.get("input_sha") == manifest["sha256"] and storage.exists(
                "hdfs", remote + "/" + output_folder
            ):
                return saved
        command = [
            sys.executable,
            "-m",
            "papertrail.citation_archive",
            "--input",
            remote + "/" + input_folder,
            "--output",
            remote + "/" + output_folder,
            "--report",
            str(report),
            "--sha",
            manifest["sha256"],
        ]
        with (root / "spark.log").open("w") as log:
            process = subprocess.Popen(
                command,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=os.name == "posix",
            )
            try:
                while process.poll() is None:
                    check()
                    time.sleep(0.25)
                if process.returncode:
                    raise RuntimeError("引用统计进程未完成，可保留冻结输入后重试")
            finally:
                if process.poll() is None:
                    if os.name == "posix":
                        os.killpg(process.pid, signal.SIGTERM)
                    else:
                        process.terminate()
                    try:
                        process.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        if os.name == "posix":
                            os.killpg(process.pid, signal.SIGKILL)
                        else:
                            process.kill()
                        process.wait()
        value = json.loads(report.read_text())
        if value.get("input_sha") != manifest["sha256"]:
            raise ValueError("引用归档统计与冻结输入不符")
        return value


def analyze(input_root, output, report, sha):
    """真实Spark执行，关系和度数均写Parquet；只收取总数，不collect全部边。"""
    from pyspark.sql import SparkSession
    from .citation_analysis import aggregate

    spark = SparkSession.builder.appName("PaperTrail-OnDemand-Citations").getOrCreate()
    spark.sparkContext.setLogLevel("WARN")
    try:
        edges = spark.read.schema(
            "source_paper_id string,graph_target_key string,resolved_paper_id string,graph_target_kind string,provider string,target_source_id string,observed_at string"
        ).json(input_root + "/edges.jsonl")
        unique, degrees = aggregate(edges)
        unique.write.mode("overwrite").parquet(output + "/edges")
        degrees.write.mode("overwrite").parquet(output + "/degrees")
        # 真正读回归档产物核对，不以写入成功替代内容一致性检查。
        total = unique.count()
        nodes = degrees.count()
        if (
            spark.read.parquet(output + "/edges").count() != total
            or spark.read.parquet(output + "/degrees").count() != nodes
        ):
            raise ValueError("引用Parquet读回数量不符")
        value = dict(
            schema="citation-statistics-v1",
            input_sha=sha,
            raw_edges=edges.count(),
            canonical_edges=total,
            degree_nodes=nodes,
            verified=True,
            scope="本任务已处理的引用关系，不是全局被引次数",
        )
        write_json(Path(report), value)
        return value
    finally:
        spark.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("input", "output", "report", "sha"):
        parser.add_argument("--" + key, required=True)
    args = parser.parse_args()
    analyze(args.input, args.output, args.report, args.sha)
