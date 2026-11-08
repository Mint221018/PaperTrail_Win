"""可审查的实验质量标记；不据语言或摘要缺失删除论文。"""

import re
from collections import Counter


def script_band(text):
    """只判断文字系统，不把拉丁字母错误等同于英语。"""
    counts = Counter()
    for char in text:
        if "\u4e00" <= char <= "\u9fff":
            counts["cjk"] += 1
        elif "\u0400" <= char <= "\u052f":
            counts["cyrillic"] += 1
        elif char.isalpha():
            counts["latin_or_other"] += 1
    return counts.most_common(1)[0][0] if counts else "unknown"


def marks(row):
    """仅明确模板材料不参与质量视图拟合，其他可疑项仍保留作诊断。"""
    title = row["title"]
    abstract = row.get("abstract") or ""
    flags = []
    if "Reference Document" in title and (
        "NCRA" in title or "Multilingual reference document" in abstract
    ):
        flags.append("explicit_reference_template")
    if re.search(r"^Microsoft .+ PDF$", title, re.I):
        flags.append("explicit_exam_guide")
    if (
        re.search(r"\(archived \d{4}-", title)
        and "/blog/" in abstract
        and "live article" in abstract
    ):
        flags.append("explicit_archived_blog")
    if title.startswith("Presentations at ") or abstract.startswith(
        "Presentation given at "
    ):
        flags.append("explicit_presentation")
    if re.search(r"\bPDF$", title, re.I) and (
        re.search(r"^(?P<brand>[\w-]+)\s+(?P=brand)\b", title, re.I)
        or (
            re.search(r"Dell|Huawei|Cisco|CompTIA|Microsoft|iSQI", title, re.I)
            and re.search(
                r"certification|exam|technical guide|instructional resource",
                abstract,
                re.I,
            )
        )
    ):
        flags.append("explicit_vendor_guide")
    if (
        re.search(r"\d[\d ()-]{7,}\d", title)
        and "tech support" in abstract.casefold()
        and re.search(r"\bdial\b|\bcall\b", abstract, re.I)
    ):
        flags.append("explicit_support_ad")
    if not row.get("abstract_usable"):
        flags.append("missing_abstract")
    elif len(abstract) < 80:
        flags.append("short_abstract")
    if not row.get("month"):
        flags.append("unknown_month")
    return flags
