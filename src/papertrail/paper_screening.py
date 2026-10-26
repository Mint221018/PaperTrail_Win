"""可解释的论文收录规则；判定是元数据门槛，不宣称论文内容质量或全网真实性。"""

import re
from datetime import date
from .paper_model import doi_key
from .scope_rules import work_matches_group

POLICY = "papers-v1"
# 章节可能是会议论文，保留为候选再核实，不能在请求层全部丢弃。
DISCOVERY_TYPES = ("article", "conference-paper", "review", "preprint", "book-chapter")
NON_PAPER = {
    "book",
    "dataset",
    "editorial",
    "erratum",
    "retraction",
    "paratext",
    "grant",
    "standard",
    "peer-review",
    "reference-entry",
    "supplementary-materials",
}
GENERIC_TITLES = {
    "preface",
    "foreword",
    "front matter",
    "back matter",
    "table of contents",
    "contents",
    "editorial",
    "index",
    "前言",
    "目录",
    "序言",
}


def assess(work, group_id, registry=None):
    """返回accept/exclude/review、原因与日期状态；registry只接受已精确核对身份的登记。

    只看可复查证据：书章需会议来源或同DOI/同题名的proceedings-article登记。
    不根据医学等关键词排除交叉研究，也不把缺摘要/DOI/CCF视为错误。
    """
    title = work.get("title")
    kind = work.get("type")
    day = work.get("publication_date")
    result = {
        "policy": POLICY,
        "source_id": work.get("id"),
        "document_type": kind,
        "decision": "accept",
        "reasons": [],
        "source_publication_date": day,
        "date_precision": "unverified",
        "date_status": "unverified",
    }

    def finish(decision, reason):
        labels = {
            "outside_selected_scope": "不属于所选计算机范围",
            "source_marked_retracted": "来源标记已撤稿",
            "non_paper_type": "不属于目标论文类型",
            "missing_title": "缺少题名",
            "non_research_front_matter": "目录、前言等非研究正文",
            "invalid_source_identity": "来源标识无效",
            "invalid_date_or_year": "年份或日期不一致",
            "missing_authors": "缺少作者",
            "invalid_doi": "DOI格式无效",
            "registry_identity_conflict": "登记身份或题名不一致",
            "chapter_needs_conference_evidence": "章节缺少明确会议论文证据",
            "unknown_document_type": "文献类型尚未确认",
            "invalid_structure": "来源字段结构不符合约定",
        }
        result.update(decision=decision, reasons=[reason], reason_text=labels[reason])
        return result

    if not work_matches_group(work, group_id):
        return finish("exclude", "outside_selected_scope")
    if work.get("is_retracted") is True:
        return finish("exclude", "source_marked_retracted")
    if kind is not None and not isinstance(kind, str):
        return finish("review", "invalid_structure")
    authors = work.get("authorships") or []
    location = work.get("primary_location") or {}
    if (
        not isinstance(authors, list)
        or any(
            not isinstance(a, dict)
            or (a.get("author") is not None and not isinstance(a["author"], dict))
            for a in authors
        )
        or not isinstance(location, dict)
        or (
            location.get("source") is not None
            and not isinstance(location["source"], dict)
        )
    ):
        return finish("review", "invalid_structure")
    if kind in NON_PAPER:
        return finish("exclude", "non_paper_type")
    if not isinstance(title, str) or not title.strip():
        return finish("review", "missing_title")
    if title.strip().casefold().strip(" .:") in GENERIC_TITLES:
        return finish("exclude", "non_research_front_matter")
    if not re.fullmatch(r"https://openalex\.org/W[0-9]+", str(work.get("id", ""))):
        return finish("review", "invalid_source_identity")
    year = work.get("publication_year")
    try:
        parsed = date.fromisoformat(day)
        if type(year) is not int or parsed.year != year:
            raise ValueError("年份不一致")
    except (ValueError, TypeError):
        return finish("review", "invalid_date_or_year")
    from .publication_dates import describe

    # ISO检索日期不代表月日真实可知；元旦没有显式精度时只采用年份。
    date_info = describe(year, day)
    result.update(
        date_precision=date_info["date_precision"],
        date_status=date_info["date_status"],
        date_projection=date_info,
    )
    if not any(
        isinstance(a, dict)
        and isinstance(a.get("author"), dict)
        and isinstance(a["author"].get("display_name"), str)
        and a["author"]["display_name"].strip()
        for a in (work.get("authorships") or [])
    ):
        return finish("review", "missing_authors")
    if work.get("doi") and not doi_key(work["doi"]):
        return finish("review", "invalid_doi")
    if registry:
        from .ingest.publication import title_matches

        titles = registry.get("title") or []
        if (
            doi_key(registry.get("DOI")) != doi_key(work.get("doi"))
            or not titles
            or not title_matches(title, titles[0])
        ):
            return finish("review", "registry_identity_conflict")
    source = (work.get("primary_location") or {}).get("source") or {}
    if kind == "book-chapter":
        if source.get("type") != "conference" and not (
            registry and registry.get("type") == "proceedings-article"
        ):
            return finish("review", "chapter_needs_conference_evidence")
    elif kind not in DISCOVERY_TYPES:
        return finish("review", "unknown_document_type")
    return result


def initialize(db):
    """独立质量依据，不把来源日期与已验证发表日期混为一个字段。"""
    db.execute(
        """CREATE TABLE IF NOT EXISTS paper_screening(paper_id TEXT PRIMARY KEY REFERENCES papers(paper_id),
        policy TEXT NOT NULL, document_type TEXT, source_date TEXT, date_precision TEXT NOT NULL,
        date_status TEXT NOT NULL, evidence_json TEXT NOT NULL)"""
    )


def remember(db, paper_id, assessment):
    """质量结果只登记被接纳的论文，过滤/待核实的原始数据留在批次清单。"""
    import json

    initialize(db)
    db.execute(
        "INSERT OR REPLACE INTO paper_screening VALUES(?,?,?,?,?,?,?)",
        (
            paper_id,
            assessment["policy"],
            assessment["document_type"],
            assessment["source_publication_date"],
            assessment["date_precision"],
            assessment["date_status"],
            json.dumps(assessment, ensure_ascii=False),
        ),
    )


def cached_registry(work):
    """只复用七天内已核对DOI的Crossref缓存；筛选阶段不额外逐篇发网络请求。"""
    import hashlib
    import json
    import time
    from .runtime import project_root

    doi = doi_key(work.get("doi"))
    if not doi:
        return None
    path = (
        project_root()
        / "data/enrichment/cache/crossref"
        / (hashlib.sha256(doi.encode()).hexdigest() + ".json")
    )
    if not path.is_file() or time.time() - path.stat().st_mtime > 7 * 86400:
        return None
    try:
        body = json.loads(path.read_text())
        record = body.get("message")
        return (
            record
            if body.get("status") == "ok"
            and isinstance(record, dict)
            and doi_key(record.get("DOI")) == doi
            else None
        )
    except (OSError, ValueError):
        return None
