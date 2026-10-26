"""原文获取与解析：逐篇状态、内容指纹、失败重试；不对外重新分发PDF。"""
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

from ..io import write_json
from .artifact_lock import artifact_lock
from ..source_budget import DeferredRequest
from ..work_control import WorkPaused
import sqlite3

ATOM = {"a": "http://www.w3.org/2005/Atom"}


def resolve_versions(assets, directory, client):
    """用arXiv批量接口固定vN版本；接口失败保留待解析状态，不猜测论文版本。"""
    directory = Path(directory)
    versions = {}
    ids = sorted({asset["arxiv_id"] for asset in assets})
    for start in range(0, len(ids), 50):
        group = ids[start:start + 50]
        path = directory / ("arxiv-" + str(start // 50) + ".xml")
        try:
            if not path.exists():
                with client.open("https://export.arxiv.org/api/query?id_list=" + ",".join(group) + "&max_results=50", attempts=1, timeout=20) as response:
                    body = response.read(8 * 1024 * 1024)
                ET.fromstring(body)
                path.write_bytes(body)
            feed = ET.fromstring(path.read_bytes())
            for entry in feed.findall("a:entry", ATOM):
                identity = entry.findtext("a:id", "", ATOM)
                match = re.search(r"/(\d{4}\.\d{4,5})(v\d+)$", identity)
                if match and match[1] in group:
                    versions[match[1]] = {"version": match[2], "version_date": entry.findtext("a:updated", None, ATOM),
                                           "version_source": "arxiv_atom"}
        except (DeferredRequest, WorkPaused, sqlite3.OperationalError):
            # 管理队列必须保存来源要求的等待，不能降级为unknown后继续请求PDF。
            raise
        except Exception as error:
            # 元数据链路不掩盖失败；全文阶段仍可观测未固定版本的内容，明确标为unknown。
            write_json(directory / ("arxiv-" + str(start // 50) + "-error.json"),
                       {"status": "failed", "error": type(error).__name__})
            # 来源整体不可用时不重复等待六轮；下次运行仍可重试，全文继续记录内容指纹。
            break
    return versions


def fingerprint(path):
    """分块计算PDF指纹，避免把整份原文载入下载器内存。"""
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def inspect_pdf_versions(records, directory):
    """从PDF首页的自身arXiv版本戳核对身份；不从引用他人的条目或文件时间推断版本。"""
    for record in records:
        if record["status"] != "complete" or record.get("version"):
            continue
        with Path(record["text_path"]).open() as stream:
            first_page = stream.read(150000).split("\f", 1)[0]
        match = re.search(r"\barXiv\s*:\s*" + re.escape(record["arxiv_id"]) + r"(v\d+)\s*\[[^\]]+\]", first_page)
        if match:
            record.update(version=match[1], version_source="arxiv_pdf_stamp", pdf_source_identity_verified=True,
                          pdf_url="https://arxiv.org/pdf/" + record["arxiv_id"] + match[1])
    directory = Path(directory)
    temporary = directory / "records.jsonl.partial"
    with temporary.open("w") as stream:
        for record in records:
            stable = {key: value for key, value in record.items() if key != "cache_hit"}
            stream.write(json.dumps(stable, ensure_ascii=False) + "\n")
    temporary.replace(directory / "records.jsonl")
    manifest = json.loads((directory / "manifest.json").read_text())
    manifest["version_resolved"] = sum(bool(r.get("version")) for r in records)
    write_json(directory / "manifest.json", manifest)
    return records


def download_pdf(url, destination, client, max_bytes=200 * 1024 * 1024):
    """只下载arXiv HTTPS原文，验证PDF签名和大小后原子发布；失败清理半文件。"""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != "arxiv.org" or not re.fullmatch(r"/pdf/\d{4}\.\d{4,5}(v\d+)?", parsed.path):
        raise ValueError("非预期论文原文地址")
    destination = Path(destination)
    temporary = destination.with_suffix(".pdf.partial")
    try:
        with client.open(url) as response, temporary.open("wb") as stream:
            redirected = urlsplit(response.url)
            if redirected.scheme != "https" or redirected.hostname not in ("arxiv.org", "export.arxiv.org"):
                raise ValueError("原文跳转到非预期来源")
            size = 0
            while block := response.read(1024 * 1024):
                if size == 0 and not block.startswith(b"%PDF-"):
                    raise ValueError("来源返回的不是PDF文件")
                size += len(block)
                if size > max_bytes:
                    raise ValueError("论文原文超过单文件体积限制")
                stream.write(block)
            if size < 100:
                raise ValueError("PDF内容不完整")
            expected = response.headers.get("Content-Length") if hasattr(response, "headers") else None
            if expected and size != int(expected):
                raise ValueError("PDF实际长度与响应声明不符")
        temporary.replace(destination)
        return size
    finally:
        temporary.unlink(missing_ok=True)


def acquire(assets, directory, cache, client):
    """串行下载并解析各论文，返回逐篇记录；成功缓存经指纹核对，失败下次重试。

    每个解析任务在独立子进程内执行，限定90秒，避免损坏PDF阻塞整个批次。
    """
    directory, cache = Path(directory), Path(cache)
    directory.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    records_path = directory / "records.jsonl"
    prior = {}
    if records_path.exists():
        prior = {row["source_record_id"]: row for row in (json.loads(line) for line in records_path.read_text().splitlines())}
        # 同一观测批次内可按内容指纹恢复；跨日未解析vN的地址仍须重新观测。
        def reusable_record(asset):
            record = prior.get(asset["source_record_id"], {})
            if record.get("status") == "unavailable":
                return True
            if record.get("status") != "complete":
                return False
            for path_key, hash_key in (("pdf_path", "sha256"), ("text_path", "text_sha256")):
                path = Path(record[path_key])
                if not path.exists() or fingerprint(path) != record[hash_key]:
                    return False
            return True
        if all(reusable_record(asset) for asset in assets):
            return [dict(prior[asset["source_record_id"]], cache_hit=True) for asset in assets]
    versions = resolve_versions(assets, directory, client)
    results = []
    for index, asset in enumerate(assets, 1):
        version = versions.get(asset["arxiv_id"], {})
        identity = asset["arxiv_id"] + (version.get("version") or "")
        pdf = cache / (identity + ".pdf")
        text = cache / (identity + ".txt")
        record_path = cache / (identity + ".json")
        result = {**asset, **version, "pdf_url": "https://arxiv.org/pdf/" + identity,
                  "version": version.get("version"), "observed_at": datetime.now(timezone.utc).isoformat(),
                  "batch_directory": str(directory.resolve())}
        with artifact_lock(cache, identity):
            try:
                previous = json.loads(record_path.read_text()) if record_path.exists() else {}
                if asset["source_record_id"] in prior:
                    previous = dict(prior[asset["source_record_id"]], batch_directory=str(directory.resolve()))
                # 未固定版本的URL可能更新，不能无限复用旧文件；固定vN才跨批次复用。
                reusable = ((version.get("version") or previous.get("batch_directory") == str(directory.resolve())) and previous.get("status") == "complete" and pdf.exists()
                            and text.exists() and fingerprint(pdf) == previous.get("sha256")
                            and fingerprint(text) == previous.get("text_sha256"))
                if reusable:
                    result.update({key: previous[key] for key in ("sha256", "text_sha256", "bytes", "pages", "text_characters", "observed_at")})
                    result.update(status="complete", cache_hit=True)
                else:
                    size = download_pdf(result["pdf_url"], pdf, client)
                    task = subprocess.run([sys.executable, "-m", "papertrail.ingest.pdf_text", str(pdf), str(text)],
                                          capture_output=True, text=True, timeout=90)
                    if task.returncode:
                        raise ValueError("PDF解析失败：" + task.stderr[-160:])
                    parsed = json.loads(task.stdout)
                    if parsed["text_characters"] < 100:
                        raise ValueError("PDF缺少可提取文本，待OCR处理")
                    result.update(status="complete", cache_hit=False, bytes=size, sha256=fingerprint(pdf),
                                  text_sha256=fingerprint(text), **parsed)
                result.update(pdf_path=str(pdf), text_path=str(text))
            except (DeferredRequest, WorkPaused, sqlite3.OperationalError):
                # 由持久任务恢复当前论文；不把限流写成单篇永久下载失败。
                raise
            except HTTPError as error:
                result.update(status="unavailable" if error.code in (404, 410) else "failed", reason="http_" + str(error.code))
            except Exception as error:
                text.with_suffix(".txt.partial").unlink(missing_ok=True)
                result.update(status="failed", reason=type(error).__name__, detail=str(error)[:240])
            write_json(record_path, result)
            results.append(result)
            # 逐篇落盘，中断后可查到进度；失败不会被空文件伪装为全文。
            write_json(directory / "progress.json", {"finished": index, "target": len(assets),
                       "complete": sum(row["status"] == "complete" for row in results), "last": result})
            print(f"fulltext {index}/{len(assets)}: {result['status']} {identity}", flush=True)
    temporary = directory / "records.jsonl.partial"
    with temporary.open("w") as stream:
        for row in results:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    temporary.replace(directory / "records.jsonl")
    write_json(directory / "manifest.json", {"status": "complete" if not any(r["status"] == "failed" for r in results) else "partial",
               "records": len(results), "downloaded": sum(r["status"] == "complete" for r in results),
               "unavailable": sum(r["status"] == "unavailable" for r in results),
               "version_resolved": sum(bool(r["version"]) for r in results)})
    return results
