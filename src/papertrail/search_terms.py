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
        return tuple(_CHINESE[part] for part in parts)
    return ()
