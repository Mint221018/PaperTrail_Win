"""可重复的一键链路：300篇采集、原文、HDFS、Spark、引用关系与事务发布。"""
import argparse
import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen

from ..ccf import CcfMatcher, venue_key
from ..io import write_json
from ..runtime import hdfs_executable, hdfs_path, hdfs_relative_parts, hdfs_root
from ..server import make_handler
from .batch import process
from .fulltext import acquire, inspect_pdf_versions
from .http import SourceClient
from .pilot_analysis import publish, relations
from .pilot_collect import collect
from .workflow import upload


@contextmanager
def exclusive_run(path):
    """系统文件锁防止定时任务重叠；进程退出自动释放，避免过期锁阻塞后续运行。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("已有数据任务运行，本次不重复启动") from error
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def ensure_hdfs():
    """检查HDFS并等待启动后的可写状态；不强制退出安全模式，不修改集群保护设置。"""
    hdfs = hdfs_executable()
    # 显式指定目标集群，不能用另一套默认配置的根目录探测代替真实目的地。
    from urllib.parse import urlsplit
    cluster = urlsplit(hdfs_root())
    filesystem = cluster.scheme + "://" + cluster.netloc
    command = [hdfs, "dfs", "-test", "-d", filesystem + "/"]
    if subprocess.run(command, capture_output=True, timeout=15).returncode:
        home = os.environ.get("HADOOP_HOME")
        if not home or cluster.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise RuntimeError("目标HDFS不可访问；请启动或检查已配置的集群，本程序不启动远程集群")
        subprocess.run([str(Path(home).expanduser() / "sbin/start-dfs.sh")], check=True, timeout=60)
    # 能读取根目录并不代表已可写：启动时NameNode还需要接收DataNode的块汇报。
    # 等待自然恢复；超时保留缓存并报错，让下一次运行继续，绝不强制解除保护。
    for attempt in range(20):
        state = subprocess.run([hdfs, "dfsadmin", "-fs", filesystem, "-safemode", "get"], capture_output=True, text=True, timeout=15)
        if state.returncode == 0 and "Safe mode is OFF" in state.stdout:
            subprocess.run(command, check=True, timeout=15)
            return
        if attempt < 19:
            time.sleep(2)
    raise RuntimeError("HDFS尚未进入可写状态，请检查DataNode与安全模式；本次数据缓存已保留")


def discard_uncommitted(path, batch_id):
    """只清理调用方当前批次的指定计算输出；不允许删除原始数据或其他批次。

    batch_id不能从待删除路径自行推断，否则旧批次或攻击性路径也可能绕过检查。
    完成报告是否存在仍由本轮调用方判断；这里始终限定目录与集群边界。
    """
    parts = hdfs_relative_parts(path)
    expected = {("pilot", batch_id, "processed"),
                ("pilot", batch_id, "processed", "reference_edges"),
                ("pilot", batch_id, "processed", "fulltexts")}
    if not batch_id or parts not in expected or path != hdfs_path(*parts):
        raise ValueError("拒绝清理当前试点批次指定处理目录以外的路径")
    hdfs = hdfs_executable()
    if subprocess.run([hdfs, "dfs", "-test", "-e", path], capture_output=True).returncode == 0:
        subprocess.run([hdfs, "dfs", "-rm", "-r", path], check=True)


def upload_fulltexts(assets, run, destination):
    """将本批成功原文与提取文本整理后整体上传；本地使用硬链接避免复制大文件。"""
    directory = Path(run) / "documents"
    # 上次失败可能留下旧硬链接；重新从有效缓存整理，避免把旧内容配上新指纹。
    if directory.exists():
        shutil.rmtree(directory)
    directory.mkdir()
    for asset in assets:
        if asset["status"] != "complete":
            continue
        for key in ("pdf_path", "text_path"):
            source = Path(asset[key])
            target = directory / source.name
            if not target.exists():
                os.link(source, target)
    # 上传复用校验需要确定性的记录清单；指纹包括PDF和提取文本，不只比对文件名。
    records = [{key: asset.get(key) for key in ("source_record_id", "status", "version", "sha256", "text_sha256")} for asset in assets]
    (directory / "records.jsonl").write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in records))
    write_json(directory / "manifest.json", {"status": "complete", "documents": sum(a["status"] == "complete" for a in assets)})
    upload(directory, destination)
    # HDFS发布后去掉本地硬链接，原始缓存继续保留，可供后续批次复用。
    shutil.rmtree(directory)


def annotate_catalog(rows, catalog_path):
    """复用目录全名与 DOI 联合证据；未匹配场所保留空等级。"""
    catalog = json.loads(Path(catalog_path).read_text())
    matcher = CcfMatcher(catalog)
    for row in rows:
        key = venue_key(row.get("venue"))
        match = matcher.index.get(key) or matcher.match_doi(key, row.get("doi"))
        if match and not match[5]:
            row.update(catalog_entry_id=match[1][0], ccf_rank=match[3], ccf_edition=catalog["edition"])


def verify(database, expected, sample_id):
    """通过真实HTTP检查论文数、摘要、引用统计、参考文献和原文状态。"""
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(database))
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    base = "http://127.0.0.1:" + str(server.server_port)
    try:
        with urlopen(base + "/api/papers?limit=10") as response:
            result = json.load(response)
        assert result["total"] >= expected
        with urlopen(base + "/api/paper-details?id=" + sample_id) as response:
            detail = json.load(response)
        assert detail["paper"]["abstract"]
        assert detail["paper"]["cited_by_count"] is not None
        assert len(detail["references"]) > 0
        assert detail["fulltext"]["status"] == "complete"
        return {"status": "passed", "total_database_papers": result["total"], "sample_reference_edges": len(detail["references"]),
                "abstract_verified": True, "citations_verified": True, "fulltext_status_verified": True}
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


def run(config_path="config/collection/cs_full_chain.json", cutoff=None, refresh=False):
    """默认每天一个批次；同日重跑恢复缓存，--refresh显式新建观测批次。

    所有阶段验证通过后才更新latest指针；已发布批次不覆盖，专用查询库保留集合与历史。
    """
    cutoff = cutoff or date.today().isoformat()
    date.fromisoformat(cutoff)
    config = json.loads(Path(config_path).read_text())
    if not 1 <= config["per_group"] <= 100:
        raise ValueError("每方向样本数须在1至100之间")
    config_hash = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:10]
    batch_id = cutoff.replace("-", "") + "-" + config_hash
    if refresh:
        batch_id += "-" + datetime.now(timezone.utc).strftime("%H%M%S%f")
    run_path = Path("data/pilot") / batch_id
    run_path.mkdir(parents=True, exist_ok=True)
    with exclusive_run("data/pilot/.run.lock"):
        summary_path = run_path / "summary.json"
        if summary_path.exists():
            old = json.loads(summary_path.read_text())
            if old["status"] == "complete":
                from .library import run as enrich_library
                library = enrich_library(old["database"], run_path / "metadata")
                if library["status"] != "complete":
                    return {**old, "status": "partial", "library": library}
                print(json.dumps({"status": "already_complete", "batch_id": batch_id, "database": old["database"]}, ensure_ascii=False))
                return old
        write_json(run_path / "state.json", {"status": "running", "batch_id": batch_id, "cutoff": cutoff})
        try:
            client = SourceClient()
            rows, assets = collect(config, run_path / "metadata", cutoff, client)
            documents = acquire(assets, run_path / "fulltext", "data/fulltext/arxiv", client)
            documents = inspect_pdf_versions(documents, run_path / "fulltext")
            failed = [record for record in documents if record["status"] == "failed"]
            if failed:
                # 未完整的本批先保留本地逐篇证据和缓存，不把半批原文固定到不可变的HDFS路径。
                summary = {"status": "partial", "batch_id": batch_id, "database": "data/app/pilot.db",
                           "stage": "fulltext", "fulltext_complete": sum(r["status"] == "complete" for r in documents),
                           "fulltext_unavailable": [r for r in documents if r["status"] == "unavailable"],
                           "fulltext_failed": failed, "next": "同一命令重跑，仅重试失败项"}
                write_json(summary_path, summary)
                write_json(run_path / "state.json", {"status": "partial", "stage": "fulltext", "batch_id": batch_id})
                print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
                return summary
            ensure_hdfs()
            base = hdfs_path("pilot", batch_id)
            catalog_path = "config/reference/ccf2026.json"
            annotate_catalog(rows, catalog_path)
            normalized = run_path / "normalized"
            normalized.mkdir(exist_ok=True)
            (normalized / "records.jsonl").write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
            write_json(normalized / "manifest.json", {"status": "complete", "records": len(rows), "batch_id": batch_id})
            upload(run_path / "metadata", base + "/raw/openalex")
            upload(run_path / "fulltext", base + "/raw/fulltext-status")
            upload_fulltexts(documents, run_path, base + "/raw/documents")
            upload(normalized, base + "/normalized")
            processed = base + "/processed"
            processing_path = run_path / "processing.json"
            if processing_path.exists():
                processing = json.loads(processing_path.read_text())
            else:
                discard_uncommitted(processed, batch_id)
                processing = process([base + "/normalized/records.jsonl"], processed, processing_path, catalog_path,
                                     cutoff=cutoff, scope="计算机六方向300篇完整链路验证样本")
            edges_path = processed + "/reference_edges"
            relation_report_path = run_path / "relations.json"
            if relation_report_path.exists():
                relation_report = json.loads(relation_report_path.read_text())
            else:
                discard_uncommitted(edges_path, batch_id)
                discard_uncommitted(processed + "/fulltexts", batch_id)
                relation_report = relations(processed, edges_path, base + "/raw/documents")
                write_json(relation_report_path, relation_report)
            report = {"batch_id": batch_id, "cutoff": cutoff, "configuration": config, "processing": processing,
                      "references": relation_report, "with_abstract": sum(bool(r.get("abstract")) for r in rows),
                      "with_citation_count": sum(r.get("cited_by_count") is not None for r in rows),
                      "with_references": sum(bool(r.get("references")) for r in rows),
                      "fulltext_complete": sum(r["status"] == "complete" for r in documents),
                      "fulltext_failed": [r for r in documents if r["status"] == "failed"],
                      "fulltext_unavailable": [r for r in documents if r["status"] == "unavailable"],
                      "version_resolved": sum(bool(r.get("version")) for r in documents)}
            database = "data/app/pilot.db"
            published = publish(processed, edges_path, documents, database, report, batch_id)
            # 即便有个别全文失败也保留逐篇结果，退出码为非零，定时任务可识别并重试。
            from ..store import connect
            with connect(database) as db:
                sample_id = db.execute("SELECT paper_id FROM paper_assets WHERE status='complete' LIMIT 1").fetchone()[0]
            from .library import run as enrich_library
            library = enrich_library(database, run_path / "metadata")
            api = verify(database, published, sample_id)
            status = "complete" if not report["fulltext_failed"] and processing["rejected_records"] == 0 and library["status"] == "complete" else "partial"
            summary = {"status": status, "batch_id": batch_id, "database": database, "hdfs_root": base,
                       "report": report, "api": api, "library": library, "finished_at": datetime.now(timezone.utc).isoformat()}
            write_json(summary_path, summary)
            write_json(run_path / "state.json", {"status": status, "batch_id": batch_id})
            if status == "complete":
                write_json(Path("data/pilot/latest.json"), {"batch_id": batch_id, "database": database, "summary": str(summary_path)})
            print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
            return summary
        except Exception as error:
            write_json(run_path / "state.json", {"status": "failed", "batch_id": batch_id, "error": type(error).__name__, "detail": str(error)[:300]})
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="config/collection/cs_full_chain.json")
    parser.add_argument("--cutoff", help="默认当天，格式YYYY-MM-DD")
    parser.add_argument("--refresh", action="store_true", help="同一天显式创建新观测批次")
    args = parser.parse_args()
    result = run(args.config, args.cutoff, args.refresh)
    raise SystemExit(0 if result["status"] == "complete" else 2)
