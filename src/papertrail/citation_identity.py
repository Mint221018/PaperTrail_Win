"""引用任务只接受可靠OpenAlex/DOI标识，不接受任意抓取URL或题名猜测。"""

import re
from .paper_model import doi_key


def source_key(value):
    """返回规范来源键；标识不可识别时返回None，不生成伪造论文身份。"""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if re.fullmatch(r"https://openalex\.org/W[0-9]+", value):
        return value
    doi = doi_key(value)
    return (
        "https://doi.org/" + doi
        if doi and len(doi) <= 500 and not any(ord(c) < 32 for c in doi)
        else None
    )


def canonical_key(db, value):
    """复用目录已核对的canonical标识；不跨needs_review队列强行合并。"""
    key = source_key(value)
    if not key:
        return None
    conflict = db.execute(
        "SELECT 1 FROM reference_aliases a JOIN reference_targets t ON t.target_key=a.target_key WHERE a.alias=? AND t.state='needs_review' LIMIT 1",
        (key,),
    ).fetchone()
    if conflict:
        return key
    row = db.execute(
        "SELECT canonical_id FROM bibliographic_records WHERE source_id=?", (key,)
    ).fetchone()
    return source_key(row[0]) if row and source_key(row[0]) else key
