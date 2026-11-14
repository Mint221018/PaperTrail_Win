"""Curated computing terms for retrieval across Chinese and English metadata."""

import re

# Keep this vocabulary limited to common equivalents with a specific meaning in computing.
_CONCEPTS = (
    ("检索增强生成", "retrieval augmented generation", ("rag",)),
    ("大语言模型", "large language model", ("large language models", "llm", "llms")),
    ("联邦学习", "federated learning", ()),
    ("差分隐私", "differential privacy", ()),
    ("图神经网络", "graph neural network", ("graph neural networks", "gnn", "gnns")),
    ("表示学习", "representation learning", ()),
    ("物联网", "internet of things", ("iot",)),
    ("入侵检测", "intrusion detection", ()),
    ("推荐系统", "recommender system", ("recommender systems", "recommendation systems")),
    ("量子纠错", "quantum error correction", ()),
    ("资源调度", "resource scheduling", ()),
    ("云计算", "cloud computing", ()),
    ("实体对齐", "entity alignment", ()),
    ("知识图谱", "knowledge graph", ("knowledge graphs",)),
    ("概念漂移", "concept drift", ()),
    ("数据流", "data stream", ("data streams",)),
    ("代码生成", "code generation", ()),
    ("时间序列预测", "time series forecasting", ()),
    ("自然语言处理", "natural language processing", ("nlp",)),
    ("光学字符识别", "optical character recognition", ("ocr",)),
    ("文档检索", "document retrieval", ()),
)
_CHINESE = {name: (english, *aliases) for name, english, aliases in _CONCEPTS}
# Each explicit alias retains the original spelling and expands only within
# the same concept. Avoid broadening an English acronym submitted on its own.
_CHINESE_ALIASES = {
    "大型语言模型": "大语言模型",
    "大型語言模型": "大语言模型",
    "大語言模型": "大语言模型",
    "检索增强式生成": "检索增强生成",
    "檢索增強生成": "检索增强生成",
    "聯邦學習": "联邦学习",
    "差分隱私": "差分隐私",
    "圖神經網路": "图神经网络",
    "圖神經網絡": "图神经网络",
    "物聯網": "物联网",
    "入侵偵測": "入侵检测",
    "推薦系統": "推荐系统",
    "量子錯誤校正": "量子纠错",
    "量子纠错编码": "量子纠错",
    "知識圖譜": "知识图谱",
    "自然語言處理": "自然语言处理",
    "光學字元辨識": "光学字符识别",
}
for alias, concept in _CHINESE_ALIASES.items():
    _CHINESE[concept] += (alias,)
for alias, concept in _CHINESE_ALIASES.items():
    _CHINESE[alias] = (concept, *[term for term in _CHINESE[concept] if term != alias])
_CHINESE_TERM = re.compile("|".join(sorted(_CHINESE, key=len, reverse=True)))
_ACRONYMS = {
    alias: (english,)
    for _, english, aliases in _CONCEPTS
    for alias in aliases
    if alias.isascii() and alias.isalpha()
}


def equivalents(token, *, include_acronyms=False):
    """Return complete term groups, or none when a query token is unknown.

    Adjacent Chinese concepts within a single token are all required. Incomplete
    segmentation preserves the user's literal token instead of dropping a constraint.
    """
    if include_acronyms and token in _ACRONYMS:
        return (_ACRONYMS[token],)
    parts = _CHINESE_TERM.findall(token)
    if parts and "".join(parts) == token:
        if len(parts) == 1:
            return (_CHINESE[parts[0]],)
        # Adjacent concepts may appear separated in a title or abstract. Keep
        # each original spelling among its own alternatives in this case.
        return tuple((part, *_CHINESE[part]) for part in parts)
    return ()
