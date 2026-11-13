"""管理员已审核的命名提示词及严格结果校验；输入快照可复现实验。"""

import hashlib
import json
from importlib.resources import files

VERSION = "collection-naming-v2"
SYSTEM_VERSION = "collection-naming-v1"
MAX_INPUT_CHARS = 28000
MAX_OUTPUT_TOKENS = 1200
MAX_ESTIMATED_TASK_TOKENS = 90000
MAX_ATTEMPTS = 3


def estimated_tokens(prompt, max_tokens=MAX_OUTPUT_TOKENS):
    """Conservative estimate shared by prompt sizing and the request budget."""
    return sum(len(m["content"].encode("utf-8")) + 64 for m in prompt) + max_tokens


def _fits(prompt):
    return (
        sum(len(m["content"]) for m in prompt) <= MAX_INPUT_CHARS
        and estimated_tokens(prompt) * MAX_ATTEMPTS <= MAX_ESTIMATED_TASK_TOKENS
    )


def _clip(text, max_bytes):
    """Limit UTF-8 without splitting a character."""
    normalized = " ".join(text.split())
    return normalized.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore")


def fit_material(material, abstracts):
    """Retain the two evidence tiers within the exact serialized prompt budget."""
    for title_bytes, abstract_bytes in ((960, 2000), (400, 1200), (220, 700),
                                         (120, 400), (64, 240), (32, 120)):
        papers = []
        for paper in material["papers"]:
            row = {**paper, "title": _clip(paper["title"], title_bytes)}
            abstract = abstracts.get(paper["paper_id"])
            if abstract:
                row["abstract"] = _clip(abstract, abstract_bytes)
                row["abstract_truncated"] = row["abstract"] != abstract
            papers.append(row)
        candidate = {**material, "papers": papers}
        if _fits(_render_messages(candidate)):
            return candidate
    raise ValueError("命名材料超过单次请求预算，请缩小论文集范围")


def _render_messages(material):
    """按单次替换构造模板，论文内的模板标记不会触发递归替换。"""
    import re

    folder = files("papertrail").joinpath("prompts")
    system = folder.joinpath(SYSTEM_VERSION + "-system.txt").read_text(encoding="utf-8")
    template = folder.joinpath(VERSION + "-user.txt").read_text(encoding="utf-8")
    fields = {
        **material,
        "keywords": json.dumps(material["keywords"], ensure_ascii=False),
        "papers_with_id_title_abstract_and_sample_type": json.dumps(
            material["papers"], ensure_ascii=False
        ),
    }
    user = re.sub(r"\{\{([a-z_]+)\}\}", lambda m: str(fields[m[1]]), template)
    return [dict(role="system", content=system), dict(role="user", content=user)]


def messages(material):
    """Return the checked prompt that will be stored and sent."""
    prompt = _render_messages(material)
    if not _fits(prompt):
        raise ValueError("命名输入超过单任务预算，请检查样本")
    return prompt


def fingerprint(material, model):
    """包含实际提示词而非只有版本号；修改提示词或模型后自动失效旧缓存。"""
    frozen = dict(
        messages=messages(material),
        model=model,
        version=VERSION,
        material=material,
        max_tokens=MAX_OUTPUT_TOKENS,
        temperature=0.2,
        thinking={"type": "disabled"},
    )
    payload = json.dumps(
        frozen, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode()).hexdigest(), frozen


def validate(content, papers):
    """JSON有效不等于语义有效；拒绝空响应、额外字段、虚构依据和不完整建议。"""
    try:
        value = json.loads(content)
    except (ValueError, TypeError):
        raise ValueError("模型未返回有效JSON，原名称不变；可重新生成") from None
    fields = {
        "status",
        "suggested_name",
        "suggested_summary",
        "evidence_paper_ids",
        "review_note",
    }
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError("模型返回字段不符合命名协议，原名称不变")
    if value["status"] not in ("ready", "needs_review", "insufficient_evidence"):
        raise ValueError("模型返回未知的审核状态")
    ids = value["evidence_paper_ids"]
    allowed = {p["paper_id"] for p in papers}
    if (
        not isinstance(ids, list)
        or len(ids) > 5
        or any(not isinstance(i, str) or i not in allowed for i in ids)
        or len(set(ids)) != len(ids)
    ):
        raise ValueError("命名依据包含样本外论文或重复标识，已拒绝采用")
    for field, limit in (("review_note", 1000),):
        if not isinstance(value[field], str) or len(value[field]) > limit:
            raise ValueError("模型核对说明格式不正确")
    if value["status"] == "insufficient_evidence":
        if (
            value["suggested_name"] is not None
            or value["suggested_summary"] is not None
        ):
            raise ValueError("证据不足时不得强行提供名称或简介")
    else:
        if len(ids) < min(3, len(allowed)):
            raise ValueError("模型未提供足够的命名依据")
        for field, limit in (("suggested_name", 100), ("suggested_summary", 1000)):
            if (
                not isinstance(value[field], str)
                or not value[field].strip()
                or len(value[field]) > limit
            ):
                raise ValueError("模型名称或简介为空或超过长度限制")
            value[field] = value[field].strip()
        if value["status"] == "needs_review" and not value["review_note"].strip():
            raise ValueError("存在分组问题时必须提供人工核对说明")
    return value
