"""正式发表记录与公开终稿下载；来源版本标注、内容核对及失败状态分别保存。"""
import hashlib
import ipaddress
import json
import re
import socket
import subprocess
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.parse import urlsplit, urljoin
from urllib.request import HTTPRedirectHandler, build_opener

from ..io import write_json
from .artifact_lock import artifact_lock
from ..store import connect
from ..source_budget import DeferredRequest
from ..work_control import WorkPaused
import sqlite3
from .fulltext import fingerprint
from .http import SourceClient


def web_url(value):
    """仅接受外部HTTP(S)链接，不将文件路径或脚本当作发表入口。"""
    if not value:
        return None
    parsed = urlsplit(value)
    return value if parsed.scheme in ("https", "http") and parsed.hostname and not parsed.username else None


def preprint_url(value):
    """arXiv及其DOI不作为正式发表版；下载位置与论文正式身份分开。"""
    return "arxiv.org" in (value or "").lower() or "10.48550/arxiv" in (value or "").lower()


def publication_record(work):
    """根据明确publishedVersion标注选择正式页面和公开PDF，不靠年份或DOI猜测终稿。"""
    locations = work.get("locations") or []
    primary = work.get("primary_location") or {}
    locations = [primary] + [item for item in locations if item != primary]
    published = [location for location in locations if location.get("version") == "publishedVersion"
                 and web_url(location.get("landing_page_url") or location.get("doi"))
                 and not preprint_url(location.get("landing_page_url") or location.get("doi"))]
    official = next((location for location in published if (location.get("source") or {}).get("type") != "repository"), None)
    result = {"source_record_id": work["id"], "title": work.get("title"), "publication_url": None,
              "publication_state": "not_found", "download_status": "no_open_pdf", "pdf_candidates": [], "landing_candidates": [],
              "version_evidence": "OpenAlex locations.version，保留来源标注；不保证来源始终正确"}
    if official:
        result.update(publication_url=official.get("landing_page_url") or official.get("doi"),
                      publication_state="published", doi=official.get("doi") or work.get("doi"))
    elif web_url(work.get("doi")) and not preprint_url(work["doi"]):
        result.update(publication_url=work["doi"], publication_state="record_only", doi=work["doi"])
    for location in published:
        # 只有来源明确标为OA的正式版本才继续解析落地页；不由有DOI推断可下载。
        landing = web_url(location.get("landing_page_url") or location.get("doi"))
        if location.get("is_oa") is True and landing:
            result["landing_candidates"].append({"url": landing, "license": location.get("license"),
                "source": (location.get("source") or {}).get("display_name"), "version": "publishedVersion"})
        url = web_url(location.get("pdf_url"))
        if location.get("is_oa") is True and url and not preprint_url(url):
            result["pdf_candidates"].append({"url": url, "license": location.get("license"),
                "source": (location.get("source") or {}).get("display_name"), "version": "publishedVersion"})
    return result


def validate_public_url(url):
    """限制下载到公网站点，并在重定向前检查；来源元数据不能请求本机或内网文件。"""
    if not web_url(url):
        raise ValueError("非预期下载地址")
    parsed = urlsplit(url)
    if parsed.port not in (None, 80, 443):
        raise ValueError("非标准网页端口")
    addresses = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
        raise ValueError("拒绝下载本机或内网地址")


class PublicRedirect(HTTPRedirectHandler):
    """每次跳转先核对公网地址，再由调用方领取目标来源的限速与并发槽。"""

    def __init__(self, on_redirect=None):
        self.on_redirect = on_redirect

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            validate_public_url(newurl)
            if self.on_redirect is not None:
                self.on_redirect(newurl)
        except Exception:
            # urllib尚未关闭上一跳；拒绝跳转/排队/暂停也必须释放该响应连接。
            fp.close()
            raise
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class PublisherClient(SourceClient):
    """公开出版社下载客户端；重定向仍受地址检查，继承限速和有限重试。"""
    def __init__(self):
        super().__init__(opener=build_opener(PublicRedirect()))

    def open(self, url, attempts=2, timeout=20):
        validate_public_url(url)
        return super().open(url, attempts, timeout)


def fetch_public_pdf(url, destination, client, max_bytes=100 * 1024 * 1024):
    """自动下载公开PDF；HTML登录页、验证码及过大文件不能成为成功原文。"""
    destination = Path(destination)
    temporary = destination.with_suffix(".pdf.partial")
    try:
        with client.open(url) as response, temporary.open("wb") as target:
            size = 0
            while block := response.read(1024 * 1024):
                if size == 0 and not block.startswith(b"%PDF-"):
                    raise ValueError("返回HTML或非PDF，不能作为终稿")
                size += len(block)
                if size > max_bytes:
                    raise ValueError("公开PDF超过体积限制")
                target.write(block)
            expected = response.headers.get("Content-Length") if hasattr(response, "headers") else None
            if size < 100 or (expected and size != int(expected)):
                raise ValueError("PDF下载不完整")
        temporary.replace(destination)
        return size
    finally:
        temporary.unlink(missing_ok=True)


def title_matches(title, text):
    """核对元数据题名或PDF首页，支持Unicode；相似度不是独立论文身份依据。

    标识/DOI仍由调用方核对。统一全半角和大小写，容许排版空白/换行；
    不转写语言、不以题名相似自动合并不同来源身份。
    """
    if not isinstance(title, str) or not isinstance(text, str):
        return False
    name = unicodedata.normalize("NFKC", title).casefold()
    first_page = unicodedata.normalize("NFKC", text.split("\f", 1)[0]).casefold()
    compact = lambda value: "".join(character for character in value if character.isalnum())
    name_key, page_key = compact(name), compact(first_page)
    if not name_key:
        return False
    # 完全一致的非拉丁题名必须通过；较长题名可跨PDF换行，短词不能任意命中正文。
    if name_key == page_key or (len(name_key) >= 10 and name_key in page_key):
        return True
    # 保留原有英文词覆盖规则，并让阿拉伯文/西里尔文等Unicode单词参与核对。
    tokens = {word for word in re.findall(r"[^\W_]+", name) if len(word) > 2}
    return bool(tokens) and sum(token in first_page for token in tokens) / len(tokens) >= 0.6



class _PublicationMetadata(HTMLParser):
    """只读取公开页面声明的学术元数据，不执行脚本或猜测下载端点。"""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.pdfs, self.dois = [], []

    def handle_starttag(self, tag, attrs):
        data = {key.lower(): value for key, value in attrs}
        if tag.lower() != "meta":
            return
        name = (data.get("name") or data.get("property") or "").lower()
        value = data.get("content") or ""
        if name in ("citation_pdf_url", "eprints.document_url"):
            self.pdfs.append(value)
        elif name in ("citation_doi", "dc.identifier", "dc.identifier.doi"):
            if re.search(r"10\.\d{4,9}/", value, re.I):
                self.dois.append(value)
            elif value.lower().split("?", 1)[0].endswith(".pdf"):
                self.pdfs.append(value)


def _doi_key(value):
    match = re.search(r"10\.\d{4,9}/[^\s<>\"]+", value or "", re.I)
    return match[0].rstrip(".,;").lower() if match else None


def discover_public_candidates(record, work, client):
    """从标为OA的正式页面提取citation_pdf_url/DC元数据，保留来源依据。

    下载前仍经过公开地址检查，PDF下载后还要核对首页题名。页面DOI冲突时拒绝
    该页候选；不能把arXiv文件、任意页面链接或登录响应标为正式终稿。
    """
    found, attempts = list(record["pdf_candidates"]), []
    seen = {candidate["url"] for candidate in found}
    for landing in record.get("landing_candidates", []):
        try:
            with client.open(landing["url"], timeout=25) as response:
                body = response.read(2 * 1024 * 1024 + 1)
                base = response.url
            if len(body) > 2 * 1024 * 1024:
                raise ValueError("正式页面超过元数据解析大小限制")
            parser = _PublicationMetadata()
            if body.startswith(b"%PDF-"):
                candidates = [base]
            else:
                parser.feed(body.decode("utf-8", "replace"))
                expected = _doi_key(work.get("doi"))
                if expected and parser.dois and all(_doi_key(value) != expected for value in parser.dois):
                    raise ValueError("正式页面声明的DOI与论文不符")
                candidates = [urljoin(base, value) for value in parser.pdfs]
            for url in candidates:
                if web_url(url) and not preprint_url(url) and url not in seen:
                    found.append({**landing, "url": url, "discovered_from": landing["url"],
                                  "discovery_evidence": "OA正式页面公开学术元数据"})
                    seen.add(url)
        except (DeferredRequest, WorkPaused, sqlite3.OperationalError):
            raise
        except HTTPError as error:
            attempts.append({"url": landing["url"], "reason": "http_" + str(error.code)})
            error.close()
        except Exception as error:
            attempts.append({"url": landing["url"], "reason": type(error).__name__})
    return found, attempts

def enrich_publications(database_path, works, client=None, cache="data/fulltext/published", retry_unavailable=False, paper_id=None, discover_landing=False):
    """自动识别所有库内论文的正式入口，尝试全部公开终稿候选；成功文件指纹验证后复用。

    文件保存本地，数据库保存索引与依据。403/404、未提供PDF及待核对分别记录，不绕过访问限制。
    """
    client = client or PublisherClient()
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    with connect(database_path) as db:
        db.execute("CREATE TABLE IF NOT EXISTS paper_publications(paper_id TEXT PRIMARY KEY REFERENCES papers(paper_id),record_json TEXT NOT NULL)")
        query = "SELECT paper_id,source_record_id FROM papers" + (" WHERE paper_id=?" if paper_id else "")
        identities = {row["source_record_id"]: row["paper_id"] for row in db.execute(query, (paper_id,) if paper_id else ())}
        query = "SELECT record_json FROM paper_publications" + (" WHERE paper_id=?" if paper_id else "")
        previous = {json.loads(row[0])["source_record_id"]: json.loads(row[0]) for row in db.execute(query, (paper_id,) if paper_id else ())}
    results = []
    for work in works:
        if work["id"] not in identities:
            continue
        record = publication_record(work)
        old_record = previous.get(work["id"], {})
        same_source = old_record.get("publication_url") == record["publication_url"] and old_record.get("pdf_candidates") == record["pdf_candidates"] and old_record.get("title") == record["title"]
        previous_observed = old_record.get("observed_at")
        try:
            datetime.fromisoformat(previous_observed)
        except (TypeError, ValueError):
            previous_observed = None
        record["observed_at"] = previous_observed if same_source and previous_observed else datetime.now(timezone.utc).isoformat()
        if same_source and old_record.get("download_status") == "complete":
            old_pdf, old_text = Path(old_record["pdf_path"]), Path(old_record["text_path"])
            elapsed = time.time() - datetime.fromisoformat(record["observed_at"]).timestamp()
            if elapsed < 86400 and old_pdf.exists() and old_text.exists() and fingerprint(old_pdf) == old_record.get("sha256"):
                results.append(old_record)
                continue
        if not retry_unavailable and same_source and old_record.get("download_status") in ("unavailable", "needs_review"):
            elapsed = time.time() - datetime.fromisoformat(record["observed_at"]).timestamp()
            if elapsed < 6 * 3600:
                results.append(old_record)
                continue
        attempts = []
        if discover_landing and not record["pdf_candidates"]:
            record["pdf_candidates"], attempts = discover_public_candidates(record, work, client)
        for candidate in record["pdf_candidates"]:
            key = hashlib.sha256(candidate["url"].encode()).hexdigest()
            pdf, text, metadata = cache/(key+".pdf"), cache/(key+".txt"), cache/(key+".json")
            with artifact_lock(cache, key):
                try:
                    old = json.loads(metadata.read_text()) if metadata.exists() else {}
                    if old.get("download_status") == "complete" and pdf.exists() and text.exists() and fingerprint(pdf) == old.get("sha256"):
                        for field in ("download_status", "pdf_path", "text_path", "sha256", "bytes", "pages", "source_pdf_url", "license", "version", "identity_check"):
                            record[field] = old.get(field)
                    else:
                        size = fetch_public_pdf(candidate["url"], pdf, client)
                        task = subprocess.run([sys.executable, "-m", "papertrail.ingest.pdf_text", str(pdf), str(text)], capture_output=True, text=True, timeout=90)
                        if task.returncode:
                            raise ValueError("公开PDF解析失败")
                        parsed = json.loads(task.stdout)
                        with text.open() as stream:
                            matched = title_matches(work.get("title"), stream.read(150000))
                        record.update(download_status="complete" if matched else "needs_review", pdf_path=str(pdf), text_path=str(text),
                                      sha256=fingerprint(pdf), bytes=size, pages=parsed["pages"], source_pdf_url=candidate["url"],
                                      license=candidate["license"], version="publishedVersion", identity_check="title_matched" if matched else "title_mismatch")
                        write_json(metadata, record)
                    if record["download_status"] == "complete":
                        break
                except (DeferredRequest, WorkPaused, sqlite3.OperationalError):
                    raise
                except HTTPError as error:
                    attempts.append({"url": candidate["url"], "reason": "http_"+str(error.code)})
                    error.close()
                except Exception as error:
                    text.with_suffix(".txt.partial").unlink(missing_ok=True)
                    attempts.append({"url": candidate["url"], "reason": type(error).__name__, "detail": str(error)[:160]})
        if attempts and record["download_status"] not in ("complete", "needs_review"):
            record["download_status"] = "unavailable"
        record["attempts"] = attempts
        with connect(database_path) as db:
            db.execute("INSERT OR REPLACE INTO paper_publications VALUES(?,?)", (identities[work["id"]], json.dumps(record, ensure_ascii=False)))
        results.append(record)
        if record["pdf_candidates"]:
            print("published PDF:", len(results), record["download_status"], flush=True)
    report = {"papers": len(results), "published_pages": sum(r["publication_state"] == "published" for r in results),
              "other_doi_records": sum(r["publication_state"] == "record_only" for r in results),
              "open_pdf_candidates": sum(bool(r["pdf_candidates"]) for r in results),
              "downloaded_published": sum(r["download_status"] == "complete" for r in results),
              "needs_review": sum(r["download_status"] == "needs_review" for r in results),
              "unavailable": sum(r["download_status"] == "unavailable" for r in results)}
    write_json(cache / "report.json", report)
    return report
