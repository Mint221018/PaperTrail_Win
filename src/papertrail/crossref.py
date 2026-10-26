"""按精确DOI补充出版登记与引文；不按相似题名猜测DOI，不覆盖原始来源或人工修订。"""

import hashlib
import json
import re
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import quote
from .runtime import project_root
from .store import connect
from .io import write_json


from .paper_model import doi_key


class PlainText(HTMLParser):
    """Crossref摘要可含JATS标签，展示时只保留文字。"""

    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def fetch_record(doi, client, retry=False):
    """七天缓存单篇公开记录，HTTP429和故障等待由ManagedSources上抛。"""
    doi = doi_key(doi)
    if not doi:
        raise ValueError("无效DOI")
    path = (
        project_root()
        / "data/enrichment/cache/crossref"
        / (hashlib.sha256(doi.encode()).hexdigest() + ".json")
    )
    if path.exists() and not retry and time.time() - path.stat().st_mtime < 7 * 86400:
        try:
            body = json.loads(path.read_text())
            if (
                not (body.get("message", {}).get("title"))
                and time.time() - path.stat().st_mtime >= 86400
            ):
                body = None
            elif hasattr(client, "metric"):
                client.metric("crossref", cache_hits=1)
        except ValueError:
            body = None
    else:
        body = None
    if body is None:
        with client.open(
            "https://api.crossref.org/works/" + quote(doi, safe="")
        ) as response:
            body = json.load(response)
        if body.get("status") != "ok" or not isinstance(body.get("message"), dict):
            raise ValueError("Crossref返回结构不符")
        if doi_key(body["message"].get("DOI")) != doi:
            raise ValueError("Crossref返回DOI不符")
        write_json(path, body)
    record = body.get("message", {})
    if doi_key(record.get("DOI")) != doi:
        raise ValueError("Crossref缓存DOI不符")
    return record


def supplement(database, paper_id, client, retry=False, resolve_titles=True):
    """保存来源登记、摘要缺项及全部原始参考文献；仅有DOI的目标仍明确缺题名。"""
    from .ingest.bibliography import ensure_catalog

    with connect(database) as db:
        paper = dict(
            db.execute("SELECT * FROM papers WHERE paper_id=?", (paper_id,)).fetchone()
        )
    doi = doi_key(paper.get("doi"))
    if not doi:
        return {
            "state": "missing",
            "reason": "此论文没有可靠DOI，未猜测Crossref匹配",
            "details": {},
        }
    record = fetch_record(doi, client, retry)
    from .ingest.publication import title_matches

    titles = record.get("title") or []
    if titles and not title_matches(paper["title"], titles[0]):
        with connect(database) as db:
            initialize(db)
            db.execute(
                "INSERT OR REPLACE INTO crossref_records VALUES(?,?,?,?)",
                (
                    paper_id,
                    doi,
                    json.dumps(record, ensure_ascii=False),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
        return {
            "state": "needs_review",
            "reason": "DOI登记的题名与当前论文不符，已保存来源供核对，未自动关联引用",
            "details": {"doi": doi},
        }
    observed = datetime.now(timezone.utc).isoformat()
    references = record.get("reference")
    if references is not None and not isinstance(references, list):
        raise ValueError("Crossref引文格式不符")
    # JATS转文字与质量核验在写事务之外；缺失摘要不额外访问ACL。
    from .text import ABSTRACT_RULE_VERSION, abstract_issue, clean_abstract

    parser = PlainText()
    parser.feed(record.get("abstract") or "")
    original_abstract = " ".join(parser.parts).strip() or None
    abstract_title = titles[0] if titles else paper["title"]
    issue = abstract_issue(original_abstract, abstract_title)
    abstract_fields = {
        "title": abstract_title,
        "doi": doi,
        "abstract": clean_abstract(original_abstract, abstract_title),
        "abstract_original": (
            original_abstract if issue not in (None, "missing") else None
        ),
        "abstract_status": (
            "provided"
            if issue is None
            else "missing" if issue in ("missing", "placeholder") else "rejected"
        ),
        "abstract_reason": issue,
        "abstract_rule_version": ABSTRACT_RULE_VERSION,
        "abstract_source": "crossref" if issue is None else None,
        "abstract_source_id": "https://doi.org/" + doi if issue is None else None,
        "abstract_observed_at": observed if issue is None else None,
    }
    with connect(database) as db:
        initialize(db)
        ensure_catalog(db)
        db.execute(
            "INSERT OR REPLACE INTO crossref_records VALUES(?,?,?,?)",
            (paper_id, doi, json.dumps(record, ensure_ascii=False), observed),
        )
        from .paper_repository import merge_source

        merge_source(
            db,
            {
                "source": "crossref",
                "source_record_id": "https://doi.org/" + doi,
                "batch_id": "crossref-"
                + hashlib.sha256(
                    json.dumps(record, sort_keys=True).encode()
                ).hexdigest()[:20],
                "collected_at": observed,
                "title": titles[0] if titles else paper["title"],
                "year": (
                    (record.get("published") or {}).get("date-parts")
                    or [[paper["year"]]]
                )[0][0],
                "original_record": record,
                "inherited_fields": (
                    []
                    if (record.get("published") or {}).get("date-parts")
                    else ["year"]
                ),
                "doi": doi,
                "authors": [],
                **abstract_fields,
            },
            preferred_id=paper_id,
        )
        # 独立保存原始引文（含无DOI项），保留次序和unstructured，不能只保留可关联的那部分。
        db.execute("DELETE FROM crossref_references WHERE paper_id=?", (paper_id,))
        for index, reference in enumerate(references or []):
            if not isinstance(reference, dict):
                raise ValueError("Crossref引文条目不符")
            target = doi_key(reference.get("DOI"))
            title = reference.get("article-title")
            db.execute(
                "INSERT INTO crossref_references VALUES(?,?,?,?,?)",
                (
                    paper_id,
                    index,
                    target,
                    json.dumps(reference, ensure_ascii=False),
                    observed,
                ),
            )
            if target:
                sid = "https://doi.org/" + target
                found = db.execute(
                    "SELECT paper_id FROM papers WHERE lower(doi)=? ORDER BY paper_id LIMIT 1",
                    (target,),
                ).fetchone()
                db.execute(
                    "INSERT OR IGNORE INTO paper_references VALUES(?,?,?,?)",
                    (paper_id, sid, found[0] if found else None, observed),
                )
                db.execute(
                    """INSERT INTO bibliographic_records(source_id,title,year,authors,doi,resolution_status,observed_at,metadata_source)
                    VALUES(?,?,?,?,?,?,?,'crossref') ON CONFLICT(source_id) DO UPDATE SET
                    title=COALESCE(excluded.title,bibliographic_records.title),observed_at=CASE WHEN bibliographic_records.resolution_status IN ('not_found','missing_title') THEN bibliographic_records.observed_at ELSE excluded.observed_at END""",
                    (
                        sid,
                        title,
                        reference.get("year"),
                        "[]",
                        sid,
                        "resolved" if title else "pending",
                        observed,
                    ),
                )
    # 迁入早期仅保存原始引文的待补题名：没有实际DOI响应缓存时仍应执行查询。
    with connect(database) as db:
        for ref in references or []:
            target = doi_key(ref.get("DOI"))
            if (
                target
                and not (
                    project_root()
                    / "data/enrichment/cache/crossref"
                    / (hashlib.sha256(target.encode()).hexdigest() + ".json")
                ).exists()
            ):
                db.execute(
                    "UPDATE bibliographic_records SET resolution_status='pending' WHERE source_id=? AND title IS NULL AND resolution_status='missing_title'",
                    ("https://doi.org/" + target,),
                )
    if resolve_titles:
        resolve_targets(database, record, client, retry)
    return {
        "state": "complete" if references else "missing",
        "reason": (
            "Crossref出版登记及原始参考文献已保存"
            if references
            else "出版登记已取得；Crossref暂未提供参考文献"
        ),
        "details": {
            "doi": doi,
            "provided": bool(references),
            "references": len(references or []),
            "with_doi": sum(bool(doi_key(r.get("DOI"))) for r in references or []),
            "observed": observed,
        },
    }


def initialize(db):
    """保留补充来源而非改写OpenAlex原文，原始引文可供后续再次解析。"""
    db.executescript(
        """CREATE TABLE IF NOT EXISTS crossref_records(paper_id TEXT PRIMARY KEY REFERENCES papers(paper_id),doi TEXT NOT NULL,record_json TEXT NOT NULL,observed TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS crossref_references(paper_id TEXT NOT NULL REFERENCES papers(paper_id),ordinal INTEGER NOT NULL,doi TEXT,record_json TEXT NOT NULL,observed TEXT NOT NULL,PRIMARY KEY(paper_id,ordinal));"""
    )


def reference_page(db, paper_id, offset=0, limit=20):
    """Crossref完整原始引文单独分页，含无DOI项，不把它们悄悄丢弃。"""
    from .details import validate_id

    validate_id(paper_id)
    offset, limit = int(offset), int(limit)
    if offset < 0 or not 1 <= limit <= 100:
        raise ValueError("分页参数无效")
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='crossref_references'"
    ).fetchone():
        return {"items": [], "total": None}
    rows = db.execute(
        "SELECT ordinal,doi,record_json FROM crossref_references WHERE paper_id=? ORDER BY ordinal LIMIT ? OFFSET ?",
        (paper_id, limit, offset),
    ).fetchall()
    items = []
    for row in rows:
        raw = json.loads(row["record_json"])
        title = raw.get("article-title")
        book = (
            db.execute(
                "SELECT title,authors,year FROM bibliographic_records WHERE source_id=?",
                ("https://doi.org/" + row["doi"],),
            ).fetchone()
            if row["doi"]
            else None
        )
        if book and book["title"]:
            title = book["title"]
        items.append(
            {
                "ordinal": row["ordinal"],
                "title": title,
                "doi": "https://doi.org/" + row["doi"] if row["doi"] else None,
                "description": raw.get("unstructured")
                or " · ".join(
                    str(raw.get(k, ""))
                    for k in ("author", "year", "journal-title", "volume", "first-page")
                    if raw.get(k)
                )
                or "来源仅提供引文标记，书目信息待补全",
            }
        )
    return {
        "items": items,
        "total": db.execute(
            "SELECT count(*) FROM crossref_references WHERE paper_id=?", (paper_id,)
        ).fetchone()[0],
    }


def resolve_targets(database, record, client, retry=False):
    """每步最多5个缺题名DOI；完成即持久化，余项交回队列，避免长任务和重复请求。"""
    from urllib.error import HTTPError
    from .source_budget import DeferredRequest

    refs = record.get("reference") or []
    targets = {doi_key(r.get("DOI")) for r in refs if doi_key(r.get("DOI"))}
    pending = []
    with connect(database) as db:
        for target in sorted(targets):
            sid = "https://doi.org/" + target
            row = db.execute(
                "SELECT title,resolution_status,observed_at FROM bibliographic_records WHERE source_id=?",
                (sid,),
            ).fetchone()
            if row and row["title"]:
                continue
            if (
                row
                and row["resolution_status"] in ("not_found", "missing_title")
                and time.time() - datetime.fromisoformat(row["observed_at"]).timestamp()
                < 86400
            ):
                continue
            pending.append(target)
    for target in pending[:5]:
        try:
            work = fetch_record(target, client, retry)
            title = (work.get("title") or [None])[0]
            authors = [
                " ".join(filter(None, (a.get("given"), a.get("family"))))
                for a in work.get("author", [])
            ]
            parts = (work.get("published") or {}).get("date-parts") or [[None]]
            with connect(database) as db:
                db.execute(
                    """UPDATE bibliographic_records SET title=COALESCE(title,?),authors=?,year=?,resolution_status=?,observed_at=? WHERE source_id=?""",
                    (
                        title,
                        json.dumps(authors, ensure_ascii=False),
                        parts[0][0],
                        "resolved" if title else "missing_title",
                        datetime.now(timezone.utc).isoformat(),
                        "https://doi.org/" + target,
                    ),
                )
        except HTTPError as error:
            if error.code != 404:
                raise
            error.close()
            with connect(database) as db:
                db.execute(
                    "UPDATE bibliographic_records SET resolution_status='not_found',observed_at=? WHERE source_id=?",
                    (
                        datetime.now(timezone.utc).isoformat(),
                        "https://doi.org/" + target,
                    ),
                )
    if len(pending) > 5:
        raise DeferredRequest(
            "参考文献已保存，剩余DOI题名将在下一步继续补全",
            time.time() + 1,
            "waiting_source",
        )
