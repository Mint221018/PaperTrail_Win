"""OpenAlex元数据映射；字段缺失保持为空，内容版本不从元数据更新时间推断。"""

from ..text import (
    ABSTRACT_RULE_VERSION,
    abstract_issue,
    clean_abstract,
    restore_abstract,
)


def normalize(work, batch_id, collected_at, abstract_resolver=None):
    """将一条work转换为来源记录，保留范围校验与追踪所需字段。

    参数为原始work、批次标识和UTC采集时间；返回JSON可序列化字典。
    缺少来源id时抛出KeyError，防止静默丢失来源身份。
    """
    topic = work.get("primary_topic") or {}
    location = work.get("primary_location") or {}
    source = location.get("source") or {}
    original, index_issue = restore_abstract(work.get("abstract_inverted_index"))
    issue = index_issue or abstract_issue(original, work.get("title"))
    record = {
        "source": "openalex",
        "source_record_id": work["id"],
        "batch_id": batch_id,
        "collected_at": collected_at,
        "title": work.get("title"),
        "year": work.get("publication_year"),
        "publication_date": work.get("publication_date"),
        "document_type": work.get("type"),
        "doi": work.get("doi"),
        "authors": [
            (a.get("author") or {}).get("display_name", "")
            for a in work.get("authorships", [])
        ],
        "venue": source.get("display_name"),
        "venue_source_id": source.get("id"),
        "abstract": (
            clean_abstract(original, work.get("title")) if not index_issue else None
        ),
        "abstract_original": original if issue not in (None, "missing") else None,
        "abstract_status": (
            "provided"
            if issue is None
            else "missing" if issue in ("missing", "placeholder") else "rejected"
        ),
        "abstract_reason": issue,
        "abstract_rule_version": ABSTRACT_RULE_VERSION,
        "abstract_source": "openalex" if issue is None else None,
        "abstract_source_id": work["id"] if issue is None else None,
        "abstract_observed_at": collected_at if issue is None else None,
        "references": work.get("referenced_works"),
        "cited_by_count": (
            work.get("cited_by_count")
            if type(work.get("cited_by_count")) is int and work["cited_by_count"] >= 0
            else None
        ),
        "topic": topic.get("display_name"),
        "topic_id": topic.get("id"),
        "primary_field_id": (topic.get("field") or {}).get("id"),
        "primary_subfield_id": (topic.get("subfield") or {}).get("id"),
        "is_retracted": work.get("is_retracted"),
        "source_updated_at": work.get("updated_date"),
    }

    # 正式采集不注入恢复器，始终离线核验；显式注入仅保留给独立实验/隔离验证。
    return abstract_resolver.enrich(record) if abstract_resolver is not None else record
