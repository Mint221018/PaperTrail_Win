"""后台逐篇数据补全；来源适配与持久任务解耦，既有有效文件和书目可复用。"""

import hashlib
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit

from .ingest.bibliography import ensure_catalog, save_record
from .ingest.fulltext import acquire, fingerprint, inspect_pdf_versions
from .ingest.publication import enrich_publications, title_matches
from .io import write_json
from .managed_sources import ManagedSources
from .runtime import project_root
from .source_budget import DeferredRequest
from .store import connect
from .work_control import WorkPaused
import sqlite3

OPENALEX_ID = re.compile(r"https://openalex\.org/W\d+")
ARXIV_PATH = re.compile(r"/(?:abs|pdf)/(\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?/?$")


def initialize(db):
    """只创建补全依赖的投影表，不改动旧CLI依赖的列顺序。"""
    ensure_catalog(db)
    db.execute("""CREATE TABLE IF NOT EXISTS paper_assets(
        paper_id TEXT PRIMARY KEY REFERENCES papers(paper_id),status TEXT NOT NULL,
        pdf_url TEXT,version TEXT,sha256 TEXT,pdf_path TEXT,text_path TEXT,pages INTEGER,
        text_characters INTEGER,reason TEXT,observed_at TEXT)""")
    db.execute(
        """CREATE TABLE IF NOT EXISTS paper_references(
        source_paper_id TEXT NOT NULL REFERENCES papers(paper_id),target_source_id TEXT NOT NULL,
        target_paper_id TEXT,observed_at TEXT,PRIMARY KEY(source_paper_id,target_source_id))"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS paper_publications(
        paper_id TEXT PRIMARY KEY REFERENCES papers(paper_id),record_json TEXT NOT NULL)"""
    )


def arxiv_link(work):
    """只采用明确arXiv地址或来源声明的DBLP arXiv锚点，不用相似题名猜ID。"""
    locations = [work.get("primary_location") or {}] + (work.get("locations") or [])
    for location in locations:
        for field in ("pdf_url", "landing_page_url"):
            url = location.get(field) or ""
            target = urlsplit(url)
            match = ARXIV_PATH.fullmatch(target.path)
            if (
                target.scheme == "https"
                and target.hostname in ("arxiv.org", "export.arxiv.org")
                and match
            ):
                return {
                    "arxiv_id": match[1],
                    "landing_url": "https://arxiv.org/abs/" + match[1],
                    "location_version": location.get("version"),
                    "license": location.get("license"),
                    "identity_source": "OpenAlex明确arXiv来源地址",
                }
            anchor = re.fullmatch(r"abs-(\d{4})-(\d{4,5})", target.fragment)
            if (
                target.hostname in ("dblp.org", "dblp.uni-trier.de")
                and anchor
                and (location.get("source") or {}).get("id")
                == "https://openalex.org/S4306400194"
            ):
                identity = anchor[1] + "." + anchor[2]
                return {
                    "arxiv_id": identity,
                    "landing_url": "https://arxiv.org/abs/" + identity,
                    "identity_source": "dblp_arxiv_anchor",
                    "location_version": location.get("version"),
                    "license": location.get("license"),
                }
    doi = work.get("doi") or ""
    match = re.fullmatch(
        r"https://doi\.org/10\.48550/arxiv\.(\d{4}\.\d{4,5})(?:v\d+)?", doi, re.I
    )
    if match:
        return {
            "arxiv_id": match[1],
            "landing_url": "https://arxiv.org/abs/" + match[1],
            "identity_source": "arXiv DOI明确标识",
        }
    return None


class EnrichmentOperations:
    """单篇步骤执行器；run返回state/reason/details，DeferredRequest交回外层队列。

    不在这里建立整批任务或遍历全库。PDF和文本限定在项目data/fulltext/enrichment，
    元数据缓存放data/enrichment；数据库保存项目相对路径，搬迁项目后无需改用户名。
    client可注入具备get和open方法的离线来源，以验证限流及失败恢复。
    """

    def __init__(self, database, actor, client=None, job_id=None, cancel_check=None):
        self.database, self.actor = database, actor
        self.job_id = job_id
        self.cancel_check = cancel_check or (lambda: None)
        self.client = client or ManagedSources(
            database, actor, job_id=job_id, cancel_check=self.cancel_check
        )
        self.root = project_root()
        self.cache = self.root / "data/enrichment/cache"
        self.jobs = self.root / "data/enrichment/jobs"
        self.documents = self.root / "data/fulltext/enrichment"
        self._works = {}
        with connect(database) as db:
            initialize(db)

    def _paper(self, paper_id):
        with connect(self.database) as db:
            row = db.execute(
                "SELECT * FROM papers WHERE paper_id=?", (paper_id,)
            ).fetchone()
        if not row:
            raise ValueError("论文不存在，不能创建补全结果")
        return dict(row)

    def _stored(self, value):
        path = Path(value).resolve()
        return path.relative_to(self.root).as_posix()

    def _path(self, value):
        if not value:
            return None
        path = Path(value)
        return (path if path.is_absolute() else self.root / path).resolve()

    def _json(self, url, retry=False):
        """保存无凭据的原始来源响应；缓存可重放，重试只刷新缺失书目所需请求。"""
        key = hashlib.sha256(url.encode()).hexdigest()
        path = self.cache / "openalex" / (key + ".json")
        if (
            not retry
            and path.exists()
            and time.time() - path.stat().st_mtime < 7 * 86400
        ):
            try:
                cached = json.loads(path.read_text())["response"]
                if isinstance(cached, dict) and isinstance(cached.get("results"), list):
                    if hasattr(self.client, "metric"):
                        self.client.metric("openalex", cache_hits=1)
                    return cached
            except (ValueError, KeyError, TypeError):
                # 损坏的派生缓存可重新取得；不让“重试”永远读取同一份坏JSON。
                pass
        body = self.client.get(url)
        if not isinstance(body, dict) or not isinstance(body.get("results"), list):
            raise ValueError("OpenAlex未返回书目列表，不能当成空结果")
        write_json(
            path,
            {"observed_at": datetime.now(timezone.utc).isoformat(), "response": body},
        )
        return body

    def resolve_work(self, paper_id, work=None):
        """取得该论文原始OpenAlex记录；外层可持久化返回值，三阶段使用同一快照。"""
        paper = self._paper(paper_id)
        source_id = paper["source_record_id"]
        if work and work.get("id") != source_id:
            from .paper_repository import identity_for_source

            with connect(self.database) as db:
                confirmed = identity_for_source(db, work.get("id"))
            if confirmed != paper_id:
                raise ValueError("来源别名未确认属于此论文，拒绝关联")
            work = {**work, "id": source_id, "_openalex_record_id": work["id"]}
        if source_id.startswith("https://dblp.org/rec/") and work is None:
            from .crossref import doi_key

            doi = doi_key(paper.get("doi"))
            if doi:
                rows = self._json(
                    "https://api.openalex.org/works?"
                    + urlencode({"filter": "doi:https://doi.org/" + doi, "per_page": 2})
                )["results"]
                if len(rows) > 1:
                    raise ValueError("DOI返回多个候选，需人工核对")
                if rows:
                    if doi_key(rows[0].get("doi")) != doi:
                        raise ValueError("OpenAlex DOI不符")
                    # 任务上下文以本地已知来源定位；原始OpenAlex身份单独保留，不伪造W标识。
                    work = {
                        **rows[0],
                        "id": source_id,
                        "_openalex_record_id": rows[0]["id"],
                    }
            if work is None:
                work = {
                    "id": source_id,
                    "title": paper["title"],
                    "doi": "https://doi.org/" + doi if doi else None,
                }
        if work is None:
            work = self._works.get(paper_id)
        if work is None:
            if not OPENALEX_ID.fullmatch(source_id or ""):
                raise ValueError("此论文没有OpenAlex来源标识，不能自动补取记录")
            url = "https://api.openalex.org/works?" + urlencode(
                {"filter": "openalex:" + source_id.rsplit("/", 1)[1], "per_page": 1}
            )
            rows = self._json(url)["results"]
            if not rows:
                raise ValueError("来源暂未返回该论文记录，需重试或人工核对")
            work = rows[0]
        if work.get("id") != source_id:
            raise ValueError("来源记录身份与当前论文不符，拒绝关联")
        self._works[paper_id] = work
        return work

    def _valid_files(self, record, title):
        pdf, text = self._path(record.get("pdf_path")), self._path(
            record.get("text_path")
        )
        allowed = (self.root / "data/fulltext").resolve()
        if (
            not pdf
            or not text
            or not pdf.is_relative_to(allowed)
            or not text.is_relative_to(allowed)
        ):
            return False
        if not pdf.is_file() or not text.is_file() or not record.get("sha256"):
            return False
        if fingerprint(pdf) != record["sha256"]:
            return False
        with text.open() as stream:
            return title_matches(title, stream.read(150000))

    def run(self, stage, paper_id, work=None, retry=False):
        """执行arxiv/references/published中的一阶段，等待不被吞掉或变成永久失败。"""
        if stage not in ("crossref", "arxiv", "references", "published"):
            raise ValueError("不支持的论文补全步骤")
        try:
            self.cancel_check()
            self.client.stage = stage
            return getattr(self, "_" + stage)(paper_id, work, retry)
        except (DeferredRequest, WorkPaused, sqlite3.OperationalError):
            raise
        except HTTPError as error:
            code = error.code
            error.close()
            return {
                "state": "unavailable",
                "reason": "来源拒绝访问或资源不可用（HTTP" + str(code) + "）",
                "details": {"http_status": code},
            }
        except Exception as error:
            # 不直接返回外部异常文本：它可能包含请求头、Key或超长HTML响应。
            return {
                "state": "failed",
                "reason": "此步骤暂未完成，进度保留，可重试或人工核对",
                "details": {"error_type": type(error).__name__},
            }

    def _crossref(self, paper_id, work, retry):
        from .crossref import supplement

        return supplement(
            self.database,
            paper_id,
            self.client,
            retry,
            resolve_titles=self.job_id is None,
        )

    def _arxiv(self, paper_id, work, retry):
        paper = self._paper(paper_id)
        with connect(self.database) as db:
            row = db.execute(
                "SELECT * FROM paper_assets WHERE paper_id=?", (paper_id,)
            ).fetchone()
        if (
            row
            and row["status"] == "complete"
            and self._valid_files(dict(row), paper["title"])
        ):
            return {
                "state": "complete",
                "reason": "已复用本地指纹及题名核对通过的arXiv文件",
                "details": {
                    "reused": True,
                    "version": row["version"],
                    "pdf_path": row["pdf_path"],
                    "text_path": row["text_path"],
                },
            }
        work = self.resolve_work(paper_id, work)
        identity = arxiv_link(work)
        if not identity:
            return {
                "state": "missing",
                "reason": "当前来源未提供明确arXiv标识，未按相似题名猜测匹配",
                "details": {"arxiv_id": None},
            }
        asset = {**identity, "source_record_id": work["id"], "title": work.get("title")}
        # 按来源快照固定单篇工作目录。失败重试复用同目录，避免每次产生空的测试批次。
        key = hashlib.sha256(json.dumps(asset, sort_keys=True).encode()).hexdigest()[
            :24
        ]
        directory = self.jobs / key
        if retry and directory.exists():
            for filename in ("arxiv-0.xml", "arxiv-0-error.json", "records.jsonl"):
                (directory / filename).unlink(missing_ok=True)
        records = acquire([asset], directory, self.documents / "arxiv", self.client)
        record = inspect_pdf_versions(records, directory)[0]
        if record["status"] == "complete":
            with Path(record["text_path"]).open() as stream:
                first_page = stream.read(150000).split("\f", 1)[0]
            stamp = re.search(r"\barXiv\s*:\s*(\d{4}\.\d{4,5})(v\d+)?\s*\[", first_page)
            if not title_matches(work.get("title"), first_page) or (
                stamp and stamp[1] != identity["arxiv_id"]
            ):
                record.update(
                    status="needs_review",
                    reason="PDF首页题名或arXiv身份不符，需人工核对",
                )
            elif not record.get("version"):
                record.update(
                    status="needs_review",
                    reason="PDF已取得但版本未固定，待核对版本后提供阅读",
                )
        for field in ("pdf_path", "text_path", "batch_directory"):
            if record.get(field):
                record[field] = self._stored(record[field])
        write_json(directory / "result.json", record)
        with connect(self.database) as db:
            names = (
                "status",
                "pdf_url",
                "version",
                "sha256",
                "pdf_path",
                "text_path",
                "pages",
                "text_characters",
                "reason",
                "observed_at",
            )
            db.execute(
                "INSERT OR REPLACE INTO paper_assets(paper_id,"
                + ",".join(names)
                + ") VALUES("
                + ",".join("?" for _ in range(11))
                + ")",
                [paper_id] + [record.get(name) for name in names],
            )
        state = record["status"]
        reason = {
            "complete": "arXiv版本文件已下载、提取文本并核对题名",
            "unavailable": "arXiv来源暂不可取得该文件，保留具体访问结果",
            "failed": "arXiv原文下载或解析失败，可重试",
        }.get(state, record.get("reason") or "arXiv文件待核对")
        return {"state": state, "reason": reason, "details": record}

    def _references(self, paper_id, work, retry):
        work = self.resolve_work(paper_id, work)
        references = work.get("referenced_works")
        if not references:
            return {
                "state": "missing",
                "reason": "来源暂未提供参考文献，不能推断原文没有参考文献",
                "details": {
                    "provided": False,
                    "observed_targets": 0,
                    "reference_count": None,
                },
            }
        if not isinstance(references, list):
            raise ValueError("来源参考文献结构无效")
        ids = sorted(
            {
                value
                for value in references
                if isinstance(value, str) and OPENALEX_ID.fullmatch(value)
            }
        )
        observed = datetime.now(timezone.utc).isoformat()
        with connect(self.database) as db:
            # 来源缺失或旧ID未返回时不删除已有引文，不把缺失误作不存在。
            for source_id in ids:
                from .paper_repository import identity_for_source

                target_id = identity_for_source(db, source_id)
                db.execute(
                    "INSERT INTO paper_references(source_paper_id,target_source_id,target_paper_id,observed_at) VALUES(?,?,?,?) ON CONFLICT(source_paper_id,target_source_id) DO UPDATE SET observed_at=excluded.observed_at,target_paper_id=COALESCE(excluded.target_paper_id,paper_references.target_paper_id)",
                    (paper_id, source_id, target_id, observed),
                )
            pending = [
                value
                for value in ids
                if not db.execute(
                    "SELECT 1 FROM bibliographic_records WHERE source_id=? AND title IS NOT NULL AND title!=''",
                    (value,),
                ).fetchone()
            ]
        if self.job_id is not None:
            # 后台只登记关系；所有论文共享的题名阶段在元数据阶段结束后集中批量处理。
            return {
                "state": "complete",
                "reason": "引用关系已保存，题名交由共享书目队列补全",
                "details": {
                    "reference_count": len(ids),
                    "pending_titles": len(pending),
                },
            }
        for offset in range(0, len(pending), 100):
            group = pending[offset : offset + 100]
            query = {
                "filter": "openalex:"
                + "|".join(value.rsplit("/", 1)[1] for value in group),
                "per_page": 100,
                "select": "id,title,publication_year,authorships,doi,primary_location",
            }
            response = self._json(
                "https://api.openalex.org/works?" + urlencode(query), retry
            )
            found = {row.get("id"): row for row in response["results"]}
            with connect(self.database) as db:
                for source_id in group:
                    if source_id in found:
                        save_record(db, source_id, found[source_id], observed)
                    else:
                        db.execute(
                            "INSERT OR IGNORE INTO bibliographic_records(source_id,resolution_status,observed_at) VALUES(?,?,?)",
                            (source_id, "not_returned", observed),
                        )
        with connect(self.database) as db:
            total, resolved = db.execute(
                "SELECT count(*),count(b.title) FROM paper_references r LEFT JOIN bibliographic_records b ON b.source_id=r.target_source_id AND b.title!='' WHERE r.source_paper_id=?",
                (paper_id,),
            ).fetchone()
        missing = total - resolved
        invalid = sum(
            not isinstance(value, str) or not OPENALEX_ID.fullmatch(value)
            for value in references
        )
        return {
            "state": "missing" if missing or invalid else "complete",
            "reason": (
                "参考文献题名已补全"
                if not missing and not invalid
                else "已保留引用关系，部分旧标识或题名仍待来源补全"
            ),
            "details": {
                "provided": True,
                "reference_count": total,
                "resolved_titles": resolved,
                "pending_titles": missing,
                "unsupported_identifiers": invalid,
                "requested_targets": len(pending),
            },
        }

    def _published(self, paper_id, work, retry):
        paper = self._paper(paper_id)
        with connect(self.database) as db:
            row = db.execute(
                "SELECT record_json FROM paper_publications WHERE paper_id=?",
                (paper_id,),
            ).fetchone()
        previous = json.loads(row[0]) if row else {}
        if previous.get("download_status") == "complete" and self._valid_files(
            previous, paper["title"]
        ):
            return {
                "state": "complete",
                "reason": "已复用指纹及题名核对通过的本地正式版",
                "details": {"reused": True, **previous},
            }
        work = self.resolve_work(paper_id, work)
        enrich_publications(
            self.database,
            [work],
            self.client,
            self.documents / "published",
            retry_unavailable=retry,
            paper_id=paper_id,
            discover_landing=True,
        )
        with connect(self.database) as db:
            row = db.execute(
                "SELECT record_json FROM paper_publications WHERE paper_id=?",
                (paper_id,),
            ).fetchone()
            record = json.loads(row[0])
            for field in ("pdf_path", "text_path"):
                if record.get(field):
                    record[field] = self._stored(record[field])
            db.execute(
                "UPDATE paper_publications SET record_json=? WHERE paper_id=?",
                (json.dumps(record, ensure_ascii=False), paper_id),
            )
        status = record["download_status"]
        state = (
            status
            if status in ("complete", "needs_review", "unavailable", "failed")
            else "missing"
        )
        reason = {
            "complete": "公开正式版已取得，首页题名核对通过",
            "needs_review": "正式版PDF题名不符，待人工核对",
            "unavailable": "公开正式版来源拒绝访问或文件不可用，未绕过访问限制",
            "missing": "未发现可公开下载的正式版，保留正式发表入口",
        }.get(state, "正式版下载暂未完成，可重试")
        return {"state": state, "reason": reason, "details": record}
