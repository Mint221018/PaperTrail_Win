"""发表时间精度：查询时解释已知年/月/日，保留原始来源值；本模块不修改数据库。"""

import json
import re
from datetime import date


def describe(year, raw=None, *, parts=None, source="source_record"):
    """返回部分ISO日期、中文显示及依据；显式date-parts能区分真实元旦与年份精度。

    未声明精度的01-01仅采用已知年份，不判定来源错误。无效日期不补造月日。
    """
    valid_year = type(year) is int and 1000 <= year <= 9999
    values = None
    if (
        isinstance(parts, list)
        and 1 <= len(parts) <= 3
        and all(type(v) is int for v in parts)
    ):
        try:
            date(
                parts[0],
                parts[1] if len(parts) > 1 else 1,
                parts[2] if len(parts) > 2 else 1,
            )
            if valid_year and parts[0] == year:
                values = parts
        except ValueError:
            pass
    if values is None and valid_year and isinstance(raw, str):
        if re.fullmatch(r"[0-9]{4}(-[0-9]{2}){0,2}", raw):
            candidate = [int(v) for v in raw.split("-")]
            try:
                date(
                    candidate[0],
                    candidate[1] if len(candidate) > 1 else 1,
                    candidate[2] if len(candidate) > 2 else 1,
                )
                if candidate[0] == year:
                    values = candidate
                    if len(values) == 3 and values[2] == 1:
                        values = values[:1] if values[1] == 1 else values[:2]
            except ValueError:
                pass
    values = values or ([year] if valid_year else [])
    precision = {0: "unknown", 1: "year", 2: "month", 3: "day"}[len(values)]
    value = (
        "-".join(str(v) if i == 0 else f"{v:02d}" for i, v in enumerate(values)) or None
    )
    label = (
        "".join(str(v) + unit for v, unit in zip(values, ("年", "月", "日")))
        or "发表时间未知"
    )
    reason = {
        "year": "当前仅采用年份精度，具体月日未提供或尚未取得可靠依据。",
        "month": "来源提供到月份，具体日期未提供。",
        "day": "来源明确提供年月日；保留来源依据，不代表独立核实过全文。",
        "unknown": "尚无有效发表年份或日期。",
    }[precision]
    return {
        "publication_date": value,
        "display_date": label,
        "date_precision": precision,
        "date_status": {
            "year": "year_only",
            "month": "month_only",
            "day": "source_reported",
            "unknown": "unknown",
        }[precision],
        "date_source": source,
        "source_date": raw,
        "reason": reason,
    }


def quality(db, paper):
    """读取精确DOI关联的出版日期证据；不把抓取、索引、创建或修订日当发表日。"""
    from .paper_model import doi_key

    year, raw = paper.get("year"), paper.get("publication_date")
    result = describe(year, raw)
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='crossref_records'"
    ).fetchone():
        return result
    row = db.execute(
        "SELECT doi,record_json FROM crossref_records WHERE paper_id=?",
        (paper["paper_id"],),
    ).fetchone()
    if not row:
        return result
    try:
        record = json.loads(row["record_json"])
        identity = doi_key(paper.get("doi"))
        if (
            not identity
            or doi_key(record.get("DOI")) != identity
            or doi_key(row["doi"]) != identity
        ):
            return result
        # 通用发表日优先，缺少时使用明确online/print；不拼接不同事件的月日。
        for field in ("published", "published-online", "published-print"):
            values = (record.get(field) or {}).get("date-parts")
            parts = values[0] if isinstance(values, list) and values else None
            candidate = describe(year, parts=parts, source="crossref." + field)
            if (
                isinstance(parts, list)
                and parts
                and parts[0] == year
                and len(parts)
                == {"year": 1, "month": 2, "day": 3}.get(candidate["date_precision"])
            ):
                return {
                    **candidate,
                    "source_date": raw,
                    "date_parts": parts,
                    "evidence_url": "https://api.crossref.org/works/" + identity,
                }
    except (TypeError, ValueError, AttributeError):
        pass
    return result


def annotate(db, paper):
    """公共API统一返回精度值；原始检索日期另列字段，不将01-01作为已知发表月日。"""
    info = quality(db, paper)
    return {
        **paper,
        "source_publication_date": paper.get("publication_date"),
        "publication_date": info["publication_date"],
        "publication_date_precision": info["date_precision"],
        "publication_date_label": info["display_date"],
        "date_quality": info,
    }
