"""Identify explicit non-research work orders in topic-model metadata."""

import re

_ORDER_TITLE = re.compile(r"^BASE\s+(\d+)\s+ORDER\s*:", re.I)
_ORDER_ABSTRACT = re.compile(
    r"\border\s*\(base\s+(\d+)\s+console\)\s*:\s*\[self-build\s+from\s+enhancement\s+#\d+\]",
    re.I,
)


def is_project_work_order(title, abstract):
    """Require a matching console identifier and an explicit self-build instruction."""
    heading = _ORDER_TITLE.match((title or "").lstrip())
    if heading is None:
        return False
    detail = _ORDER_ABSTRACT.search((abstract or "")[:240])
    return detail is not None and detail[1] == heading[1]
