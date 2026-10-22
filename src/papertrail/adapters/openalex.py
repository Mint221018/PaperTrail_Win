"""OpenAlex元数据映射；字段缺失保持为空，内容版本不从元数据更新时间推断。"""

from ..text import clean_abstract


def normalize(work, batch_id, collected_at):
    """将一条work转换为来源记录，保留范围校验与追踪所需字段。

    参数为原始work、批次标识和UTC采集时间；返回JSON可序列化字典。
    缺少来源id时抛出KeyError，防止静默丢失来源身份。
    """
    topic = work.get("primary_topic") or {}
    location = work.get("primary_location") or {}
    source = location.get("source") or {}
    inverted = work.get("abstract_inverted_index") or {}
    words = sorted((position, word) for word, positions in inverted.items() for position in positions)
    return {
        "source": "openalex", "source_record_id": work["id"],
        "batch_id": batch_id, "collected_at": collected_at,
        "title": work.get("title"), "year": work.get("publication_year"),
        "publication_date": work.get("publication_date"), "document_type": work.get("type"),
        "doi": work.get("doi"),
        "authors": [(a.get("author") or {}).get("display_name", "") for a in work.get("authorships", [])],
        "venue": source.get("display_name"), "venue_source_id": source.get("id"),
        "abstract": clean_abstract(" ".join(word for _, word in words)),
        "references": work.get("referenced_works") or [],
        "cited_by_count": work.get("cited_by_count") if type(work.get("cited_by_count")) is int and work["cited_by_count"] >= 0 else None,
        "topic": topic.get("display_name"), "topic_id": topic.get("id"),
        "primary_field_id": (topic.get("field") or {}).get("id"),
        "primary_subfield_id": (topic.get("subfield") or {}).get("id"),
        "is_retracted": work.get("is_retracted"),
        "source_updated_at": work.get("updated_date"),
    }
