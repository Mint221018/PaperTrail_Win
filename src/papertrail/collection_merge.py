"""论文集三方合并的纯规则：稳定论文身份、逐字段合并、显式冲突和可复核共同起点。"""

from copy import deepcopy
from .collection_history_service import fingerprint
from .collection_service import DESCRIPTION_LIMIT, text

PROFILE_FIELDS = {
    "question": ("研究问题", 4000), "scope": ("范围条件", 2000),
    "origin": ("来源说明", 1000), "description": ("论文集简介", DESCRIPTION_LIMIT),
}


def ancestors(graph, start):
    """沿两个父边遍历且防循环；包含起点，重复合并据此识别已合入。"""
    seen = set()
    todo = [start] if start else []
    while todo:
        node = todo.pop()
        if node not in seen:
            seen.add(node)
            todo.extend(graph.get(node, ()))
    return seen


def common_base(graph, ours, theirs):
    """返回唯一最近共同祖先；交叉合并出现多个基底时明确拒绝，不任意选一个丢数据。"""
    common = ancestors(graph, ours) & ancestors(graph, theirs)
    best = common - {parent for child in common for parent in graph.get(child, ())}
    if not best:
        raise ValueError("这两个分支没有共同的保存阶段，不能自动合并")
    if len(best) != 1:
        raise ValueError("存在多个共同起点（交叉合并），本版暂不支持自动合并；请先核对分支历史")
    return next(iter(best))


def entry_value(item):
    """仅私人整理参与冲突；公共书目修正和加入时间不作为用户编辑冲突。"""
    return (
        None
        if item is None
        else dict(note=item["note"], version=(item["selected_version"], item["version"]))
    )


def three_way(
    base_profile,
    base_items,
    ours_profile,
    ours_items,
    theirs_profile,
    theirs_items,
    resolutions=None,
):
    """合并成员、备注、版本及研究说明，返回候选状态/全部冲突；函数不写入任何存储。

    备注与版本独立合并；版本标识及依据作为原子值，不拼接出不存在的文件版本。
    删除与另一侧编辑冲突时整条选择，避免自动丢弃笔记；自定义只允许文本字段。
    """
    resolutions = {} if resolutions is None else resolutions
    if not isinstance(resolutions, dict):
        raise ValueError("冲突选择格式无效")
    conflicts = []
    known = set()
    used = set()

    def scalar(key, field, b, o, t, title, limit=None):
        if o == t:
            return deepcopy(o)
        if o == b:
            return deepcopy(t)
        if t == b:
            return deepcopy(o)
        identity = fingerprint(dict(key=key, field=field, base=b, ours=o, theirs=t))
        known.add(identity)
        conflict = dict(
            id=identity,
            key=key,
            field=field,
            title=title,
            base=b,
            ours=o,
            theirs=t,
            custom_allowed=limit is not None,
        )
        choice = resolutions.get(identity)
        if choice is None:
            conflict["resolved"] = False
            conflicts.append(conflict)
            return deepcopy(o)
        if not isinstance(choice, dict) or set(choice) - {"choice", "value"}:
            raise ValueError("冲突选择格式无效")
        mode = choice.get("choice")
        used.add(identity)
        if mode in ("ours", "theirs", "base"):
            result = {"ours": o, "theirs": t, "base": b}[mode]
        elif mode == "custom" and limit is not None:
            result = text(choice.get("value"), "自定义内容", limit)
        else:
            raise ValueError("请选择当前分支、合入分支、共同起点，或允许的自定义文本")
        conflict["resolved"] = True
        conflicts.append(conflict)
        return deepcopy(result)

    profile = deepcopy(ours_profile)
    for field, (label, limit) in PROFILE_FIELDS.items():
        profile[field] = scalar(
            "profile",
            field,
            base_profile.get(field, ""),
            ours_profile.get(field, ""),
            theirs_profile.get(field, ""),
            label,
            limit,
        )
    bmap = {p["paper_id"]: p for p in base_items}
    omap = {p["paper_id"]: p for p in ours_items}
    tmap = {p["paper_id"]: p for p in theirs_items}
    items = []
    for key in sorted(bmap.keys() | omap.keys() | tmap.keys()):
        b, o, t = bmap.get(key), omap.get(key), tmap.get(key)
        title = (o or t or b)["metadata"].get("title") or key
        if o is None and t is None:
            continue
        if b is None and (o is None or t is None):
            items.append(deepcopy(o or t))
            continue
        if o is None or t is None:
            result = scalar(
                key, "membership", entry_value(b), entry_value(o), entry_value(t), title
            )
            if result is not None:
                kept = deepcopy(o or t)
                kept["note"] = result["note"]
                kept["selected_version"], kept["version"] = result["version"]
                items.append(kept)
            continue
        merged = deepcopy(o)
        merged["note"] = scalar(
            key, "note", b["note"] if b else "", o["note"], t["note"], title, 2000
        )
        pair = scalar(
            key,
            "version",
            (b["selected_version"], b["version"]) if b else (None, None),
            (o["selected_version"], o["version"]),
            (t["selected_version"], t["version"]),
            title,
        )
        merged["selected_version"], merged["version"] = pair
        items.append(merged)
    if set(resolutions) - known:
        raise ValueError("冲突选择与当前预览不一致，请重新预览")
    return dict(
        profile=profile,
        items=items,
        conflicts=conflicts,
        unresolved=sum(not c["resolved"] for c in conflicts),
    )
