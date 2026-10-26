"""摘要质量的纯文本边界：排除明确占位语和书目模板，不凭模糊词汇删研究摘要。"""

import re

ABSTRACT_RULE_VERSION = "abstract-v2"
ABSTRACT_PLACEHOLDERS = (
    "no description provided",
    "no abstract available",
    "abstract unavailable",
)
BIBLIOGRAPHY_PATTERN = r"(?is)^.+?\.\s+(?:Proceedings of|Findings of|Transactions of|In Proceedings of)\b.+\.\s+(?:19|20)[0-9]{2}\.?\s*$"
CITATION_PATTERN = r"(?is)^.+?\.\s+In:\s+.+?\b(?:eds?\.|editors)\s+.*?\b(?:Proceedings|Conference)\b.+?(?:19|20)[0-9]{2}[^a-z]*$"


def abstract_issue(value, title=None):
    """返回明确缺失/异常原因，None仅表示未命中规则，不声称语义已经人工核验。"""
    if not isinstance(value, str) or not value.strip():
        return "missing"
    text = value.strip()
    if text.rstrip(".").lower() in ABSTRACT_PLACEHOLDERS:
        return "placeholder"
    if re.fullmatch(BIBLIOGRAPHY_PATTERN, text):
        return "bibliographic_text"
    if title and re.fullmatch(CITATION_PATTERN, text):
        normalize = lambda v: re.sub(r"[^\w]", "", v).casefold()
        if len(normalize(title)) >= 12 and normalize(title) in normalize(text):
            return "bibliographic_citation"
    return None


def clean_abstract(value, title=None):
    """仅将明确异常转为空；原始值由采集响应/来源观测保存，不自动修改已有论文。"""
    return None if abstract_issue(value, title) else value.strip()


def restore_abstract(index):
    """从OpenAlex倒排索引恢复全文；位置冲突/缺口/错误类型不能默默拼成伪摘要。"""
    if not index:
        return None, "missing"
    if not isinstance(index, dict):
        return None, "malformed_index"
    words = {}
    for word, positions in index.items():
        if not isinstance(word, str) or not isinstance(positions, list):
            return None, "malformed_index"
        for position in positions:
            if type(position) is not int or not 0 <= position < 1000000:
                return None, "malformed_index"
            if position in words and words[position] != word:
                return None, "malformed_index"
            words[position] = word
    if not words or set(words) != set(range(len(words))):
        return None, "malformed_index"
    return " ".join(words[i] for i in range(len(words))), None


def usable_abstract(column, title=None):
    """Spark等价表达式，不启动Python UDF；旧来源文件重读时也经过同一边界。"""
    from pyspark.sql import functions as F

    stripped = F.trim(column)
    placeholder = F.lower(F.regexp_replace(stripped, r"\.+$", "")).isin(
        *ABSTRACT_PLACEHOLDERS
    )
    invalid = stripped.rlike(BIBLIOGRAPHY_PATTERN)
    if title is not None:
        normalize = lambda c: F.regexp_replace(F.lower(c), r"[^\p{L}\p{N}_]", "")
        name = normalize(title)
        invalid = invalid | (
            stripped.rlike(CITATION_PATTERN)
            & (F.length(name) >= 12)
            & normalize(stripped).contains(name)
        )
    return F.when(
        (F.length(stripped) > 0) & ~placeholder & ~F.coalesce(invalid, F.lit(False)),
        stripped,
    )
