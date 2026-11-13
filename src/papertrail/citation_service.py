"""真实引用图应用服务：论文/本人集合、有界邻接、年份过滤及可追踪边。"""

import json
from datetime import date
from .auth import AccessError
from .collection_service import CollectionService, integer
from .citation_repository import CitationRepository


class CitationGraphService:
    """不调用外部来源，不把来源总被引次数当成本库反向邻居数量。"""

    def __init__(self, db, user=None, enforce_auth=True):
        self.db, self.user, self.enforce_auth = db, user, enforce_auth
        self.repository = CitationRepository(db)

    def graph(self, filters):
        """单篇每次最多100节点/300原始边；集合先全集匹配再限制显示；标明分页、年份隐藏及身份冲突情况。"""
        direction = filters.get("direction", "both") or "both"
        if direction not in ("both", "incoming", "outgoing"):
            raise ValueError("引用方向无效")
        limit = integer(filters.get("limit", 50), "节点上限")
        offset = integer(filters.get("offset", 0), "起始位置", 0)
        if not 2 <= limit <= 100:
            raise ValueError("节点上限须为2至100")
        first = (
            integer(filters["year_from"], "开始年份")
            if filters.get("year_from")
            else None
        )
        last = (
            integer(filters["year_to"], "结束年份") if filters.get("year_to") else None
        )
        if (
            any(v and not 1900 <= v <= date.today().year + 1 for v in (first, last))
            or first
            and last
            and first > last
        ):
            raise ValueError("年份范围无效")

        def in_year(node):
            return (
                not (first or last)
                or type(node.get("year")) is int
                and (not first or node["year"] >= first)
                and (not last or node["year"] <= last)
            )

        collection = None
        if filters.get("collection_id"):
            collection = CollectionService(self.db, self.user, self.enforce_auth).owned(
                filters["collection_id"]
            )
            return self.collection_graph(
                collection, limit, offset, in_year, first, last, filters
            )
        key = filters.get("paper_id")
        if filters.get("source_id"):
            from .citation_identity import source_key

            source = source_key(filters["source_id"])
            if not source:
                raise ValueError("引用来源标识无效")
            paper = self.repository.resolve(source)
        else:
            if not isinstance(key, str) or len(key) > 128:
                raise ValueError("请选择论文")
            paper = self.repository.paper(key)
        if not paper:
            raise AccessError("论文不存在", 404)
        seeds = [paper]
        more_seeds = False
        nodes = {n["id"]: n for n in seeds if n and in_year(n)}
        root_ids = set(nodes)
        edges = {}
        hidden = 0
        conflicts = 0
        truncated = more_seeds
        pages = {}
        alias_limited = False
        raw_budget = 300
        # 集合只显示当前种子节点之间的边；展开动作由用户明确切换到单篇邻居视图。
        for seed in seeds:
            if not seed or seed["id"] not in nodes:
                continue
            directions = (
                ("outgoing",)
                if collection
                else (("outgoing", "incoming") if direction == "both" else (direction,))
            )
            batches = {
                way: self.repository.edges(seed, way, offset, 100) for way in directions
            }
            for current in directions:
                if raw_budget <= 0:
                    truncated = True
                    break
                rows, total, limited = batches[current]
                # 双向初始视图为引用者预留节点，避免参考文献先耗尽总额度。
                node_limit = (
                    (limit + 1) // 2
                    if current == "outgoing"
                    and direction == "both"
                    and batches.get("incoming", ([],))[0]
                    else limit
                )
                raw_budget -= len(rows)
                alias_limited |= limited
                if not collection:
                    pages[current] = dict(
                        raw_total=total,
                        offset=offset,
                        scanned=len(rows),
                        next_offset=(
                            offset + len(rows) if offset + len(rows) < total else None
                        ),
                    )
                truncated |= (
                    len(rows) < total if collection else offset + len(rows) < total
                )
                for raw_index, raw in enumerate(rows):
                    source = self.repository.resolve(
                        raw["source_key"], raw["source_paper_id"]
                    )
                    target = self.repository.resolve(
                        raw["target_source_id"], raw["target_paper_id"]
                    )
                    if not source:
                        continue
                    if current == "incoming" and target["id"] != seed["id"]:
                        conflicts += 1
                        continue
                    if collection and (
                        source["id"] not in root_ids or target["id"] not in root_ids
                    ):
                        continue
                    if not in_year(source) or not in_year(target):
                        hidden += 1
                        continue
                    new = {n["id"] for n in (source, target) if n["id"] not in nodes}
                    if len(nodes) + len(new) > node_limit:
                        truncated = True
                        if not collection:
                            pages[current].update(
                                scanned=raw_index, next_offset=offset + raw_index
                            )
                        break
                    if source["id"] == target["id"]:
                        continue
                    nodes.update({source["id"]: source, target["id"]: target})
                    key = (source["id"], target["id"])
                    if key not in edges:
                        edges[key] = dict(
                            id=source["id"] + ">" + target["id"],
                            source=source["id"],
                            target=target["id"],
                            kind="cites",
                            evidence=[],
                        )
                    edges[key]["evidence"].append(
                        dict(
                            target_source_id=raw["target_source_id"],
                            observed_at=raw["observed_at"],
                            provider=raw["provider"],
                        )
                    )
        for node in nodes.values():
            try:
                node["authors"] = (
                    node["authors"]
                    if isinstance(node["authors"], list)
                    else json.loads(node["authors"] or "[]")
                )
            except (ValueError, TypeError):
                node["authors"] = []
            node["seed"] = node["id"] in root_ids
        return dict(
            nodes=list(nodes.values()),
            edges=list(edges.values()),
            collection=collection,
            scope="collection_visible_members" if collection else "paper_neighborhood",
            direction=direction,
            year_from=first,
            year_to=last,
            limit=limit,
            offset=offset,
            truncated=truncated,
            has_next_members=more_seeds,
            pages=pages,
            hidden_by_year=hidden,
            identity_conflicts=conflicts,
            alias_lookup_limited=alias_limited,
            meaning="箭头从引用论文指向被引用论文。本库引用者仅反映已采集关系，与来源被引次数口径不同。",
            coverage=(
                "集合视图只展示本页成员间的关系；可翻页或选择一篇论文展开。"
                if collection
                else "当前本库已采集的局部引用关系；缺失关系不表示不存在引用。"
            ),
        )

    def collection_graph(
        self, collection, limit, offset, in_year, first, last, filters
    ):
        """全集合关系选择后才限制图规模；孤立成员另列，避免挤成无意义的一行。"""
        rows = self.db.execute(
            "SELECT paper_id FROM collection_items WHERE collection_id=? ORDER BY paper_id",
            (collection["id"],),
        ).fetchall()
        if len(rows) > 50000:
            raise ValueError("集合过大，请先建立范围明确的研究分支")
        members = {r[0]: self.repository.paper(r[0]) for r in rows}
        members = {key: node for key, node in members.items() if node and in_year(node)}
        raw, total_candidates = self.repository.collection_candidates(
            collection["id"], list(members)
        )
        all_edges = {}
        conflicts = 0
        for row in raw:
            source = self.repository.resolve(row["source_key"], row["source_paper_id"])
            target = self.repository.resolve(
                row["target_source_id"], row["target_paper_id"]
            )
            if source["id"] == target["id"]:
                continue
            if source["id"] not in members or target["id"] not in members:
                conflicts += 1
                continue
            pair = (source["id"], target["id"])
            edge = all_edges.setdefault(
                pair,
                dict(
                    id=pair[0] + ">" + pair[1],
                    source=pair[0],
                    target=pair[1],
                    kind="cites",
                    evidence=[],
                ),
            )
            edge["evidence"].append(
                dict(
                    target_source_id=row["target_source_id"],
                    observed_at=row["observed_at"],
                    provider=row["provider"],
                )
            )
        ordered = sorted(all_edges.values(), key=lambda e: (e["source"], e["target"]))
        connected = {
            key for edge in ordered for key in (edge["source"], edge["target"])
        }
        nodes = {}
        display = []
        consumed = 0
        for edge in ordered[offset:]:
            keys = {edge["source"], edge["target"]}
            if len(set(nodes) | keys) > limit:
                break
            for key in keys:
                nodes[key] = dict(members[key], seed=True)
            display.append(edge)
            consumed += 1
        isolated = [
            dict(n, seed=True) for key, n in members.items() if key not in connected
        ]
        for node in [*nodes.values(), *isolated]:
            try:
                node["authors"] = (
                    json.loads(node["authors"])
                    if isinstance(node["authors"], str)
                    else node["authors"]
                )
            except (TypeError, ValueError):
                node["authors"] = []
        isolate_offset = integer(filters.get("isolated_offset", 0), "列表起始位置", 0)
        complete = len(raw) == total_candidates
        more = offset + consumed < len(ordered)
        return dict(
            nodes=list(nodes.values()),
            edges=display,
            collection=collection,
            scope="collection_relations",
            direction="both",
            year_from=first,
            year_to=last,
            limit=limit,
            offset=offset,
            truncated=more or not complete,
            has_next_members=False,
            member_total=len(members),
            coverage_summary=self.repository.collection_coverage(collection["id"]),
            confirmed_internal_edges=len(ordered),
            analysis_complete=complete,
            candidate_relations=total_candidates,
            isolated_count=len(isolated) if complete else None,
            isolated_items=isolated[isolate_offset : isolate_offset + 100],
            isolated_offset=isolate_offset,
            next_isolated_offset=(
                isolate_offset + 100 if isolate_offset + 100 < len(isolated) else None
            ),
            pages={"relations": dict(next_offset=offset + consumed if more else None)},
            hidden_by_year=0,
            identity_conflicts=conflicts,
            alias_lookup_limited=False,
            meaning="箭头从引用论文指向被引用论文；本库引用者不等于来源总被引次数。",
            coverage="先匹配整个集合的内部引用，再选择关系展示；孤立成员单独列出。"
            + ("当前候选较多，关系核对尚未覆盖全部。" if not complete else ""),
        )
