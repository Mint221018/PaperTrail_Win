"""论文详情和完整引文分页：标题、作者、年份与正式版信息均来自可追踪数据。"""

import json
import re


def validate_id(paper_id):
    if not re.fullmatch(r"[a-f0-9]{64}", paper_id):
        raise ValueError("论文标识格式错误")


def paper_references(database, paper_id, offset=0, limit=20):
    """在全部引文上计数后分页；不截断总结果，未补全项仍保留在原列表内。"""
    validate_id(paper_id)
    offset, limit = int(offset), int(limit)
    if offset < 0 or not 1 <= limit <= 100:
        raise ValueError("参考文献分页参数无效")
    tables = {
        r[0]
        for r in database.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    if "paper_references" not in tables:
        return {
            "items": [],
            "total": None,
            "offset": offset,
            "limit": limit,
            "resolved": None,
        }
    total = database.execute(
        "SELECT count(*) FROM paper_references WHERE source_paper_id=?", (paper_id,)
    ).fetchone()[0]
    if "bibliographic_records" in tables:
        query = """SELECT r.target_source_id,r.target_paper_id,r.observed_at,b.title,b.year,b.authors,
            b.doi,b.venue,b.publication_url,b.resolution_status FROM paper_references r
            LEFT JOIN bibliographic_records b ON b.source_id=r.target_source_id
            WHERE r.source_paper_id=? ORDER BY r.target_source_id LIMIT ? OFFSET ?"""
        rows = database.execute(query, (paper_id, limit, offset)).fetchall()
        resolved = database.execute(
            """SELECT count(*) FROM paper_references r JOIN bibliographic_records b
            ON b.source_id=r.target_source_id WHERE r.source_paper_id=? AND b.title IS NOT NULL""",
            (paper_id,),
        ).fetchone()[0]
    else:
        rows = database.execute(
            "SELECT target_source_id,target_paper_id,observed_at FROM paper_references WHERE source_paper_id=? ORDER BY target_source_id LIMIT ? OFFSET ?",
            (paper_id, limit, offset),
        ).fetchall()
        resolved = 0
    items = []
    for row in rows:
        item = dict(row)
        try:
            item["authors"] = json.loads(item.get("authors") or "[]")
        except (TypeError, ValueError):
            item["authors"] = []
        items.append(item)
    return {
        "items": items,
        "total": total,
        "offset": offset,
        "limit": limit,
        "resolved": resolved,
    }


def paper_details(database, paper_id, document_root=None):
    """返回论文、首批引文、本地阅读链接和正式发表记录；旧数据库缺字段时明确未知。"""
    validate_id(paper_id)
    row = database.execute(
        "SELECT * FROM papers WHERE paper_id=?", (paper_id,)
    ).fetchone()
    if row is None:
        return None
    tables = {
        r[0]
        for r in database.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    fulltext = {"status": "not_collected"}
    if "paper_assets" in tables:
        asset = database.execute(
            "SELECT status,pdf_url,version,sha256,pages,text_characters,reason,observed_at FROM paper_assets WHERE paper_id=?",
            (paper_id,),
        ).fetchone()
        if asset:
            fulltext = dict(asset)
            from .local_documents import registered_pdf

            fulltext["local_url"] = (
                "/api/paper-file?id=" + paper_id + "&kind=arxiv"
                if registered_pdf(database, paper_id, root=document_root)
                else None
            )
    publication = {"publication_state": "not_checked", "download_status": "not_checked"}
    if "paper_publications" in tables:
        saved = database.execute(
            "SELECT record_json FROM paper_publications WHERE paper_id=?", (paper_id,)
        ).fetchone()
        if saved:
            record = json.loads(saved[0])
            publication = {
                key: record.get(key)
                for key in (
                    "publication_url",
                    "publication_state",
                    "doi",
                    "download_status",
                    "version",
                    "license",
                    "version_evidence",
                    "pages",
                    "identity_check",
                )
            }
            from .local_documents import registered_pdf

            publication["local_url"] = (
                "/api/paper-file?id=" + paper_id + "&kind=published"
                if registered_pdf(database, paper_id, "published", root=document_root)
                else None
            )
    references = paper_references(database, paper_id)
    from .admin_store import effective_paper

    from .crossref import reference_page

    crossref = reference_page(database, paper_id)
    enrichment_status = []
    if "enrichment_items" in tables:
        for stage in ("crossref", "references", "titles", "arxiv", "published"):
            status = database.execute(
                "SELECT stage,state,reason FROM enrichment_items WHERE paper_id=? AND stage=? ORDER BY updated DESC,job_id DESC LIMIT 1",
                (paper_id, stage),
            ).fetchone()
            if status:
                enrichment_status.append(dict(status))
    from .paper_model import Paper

    screening = (
        database.execute(
            "SELECT * FROM paper_screening WHERE paper_id=?", (paper_id,)
        ).fetchone()
        if "paper_screening" in tables
        else None
    )
    return {
        "date_quality": (
            dict(screening)
            if screening
            else {"date_precision": "unverified", "date_status": "unverified"}
        ),
        "data_quality": Paper.load(database, paper_id).summary(),
        "enrichment_status": enrichment_status,
        "crossref": crossref,
        "paper": effective_paper(database, dict(row)),
        "fulltext": fulltext,
        "publication": publication,
        "references": references["items"],
        "reference_count": references["total"],
        "references_resolved": references["resolved"],
        "references_truncated": references["total"] is not None
        and references["total"] > len(references["items"]),
    }
