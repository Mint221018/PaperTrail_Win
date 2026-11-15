"""分类检索应用服务：读取查询投影，附加可解释标签，不推测缺失指标。"""

import json
from dataclasses import replace
from pathlib import Path

from .ccf import CcfMatcher, venue_key


class PaperSearchService:
    """提供主题筛选、CCF场所匹配及分页。

    catalog_path可替换参考目录；缺失或无效时保留“待匹配”状态，不阻断基础检索。
    展示、SQLite筛选与OpenSearch索引采用同一套场所核验规则。
    """

    def __init__(self, catalog_path=None, *, opensearch=None, database_path=None):
        self.opensearch, self.database_path = opensearch, database_path
        path = (
            Path(catalog_path)
            if catalog_path is not None
            else Path(__file__).resolve().parents[2] / "config/reference/ccf2026.json"
        )
        self.matcher, self.edition, self.source_url = None, None, None
        try:
            catalog = json.loads(path.read_text())
            self.matcher = CcfMatcher(catalog)
            self.edition = self.matcher.edition
            self.source_url = catalog.get("official_page")
        except (OSError, ValueError, KeyError, TypeError):
            # 不因参考目录不可用而给所有论文填“未收录”或D类。
            self.matcher = None

    def ccf(self, venue, doi=None):
        """返回场所级推荐状态与依据；单篇论文资格始终另行核验。"""
        value = {
            "rank": None,
            "edition": self.edition,
            "source_url": self.source_url,
            "paper_eligibility": "not_checked",
            "name": venue,
        }
        if not venue or not venue.strip():
            return {
                **value,
                "state": "missing_venue",
                "reason": "来源没有提供发表场所，尚不能匹配。",
            }
        if not self.matcher or not self.matcher.index:
            return {
                **value,
                "state": "not_checked",
                "reason": "推荐目录尚未加载，等级待匹配。",
            }
        key = venue_key(venue)
        if not key:
            return {
                **value,
                "state": "unsupported_name",
                "reason": "当前全名匹配规则不支持此场所名称，需进一步核对。",
            }
        row = self.matcher.index.get(key)
        state = "matched_full_name"
        reason = "按所示目录版本规范化全名匹配。"
        if row is None:
            row = self.matcher.match_doi(key, doi)
            state = "matched_venue_doi"
            reason = "场所别名与已有正式出版 DOI 一致。"
        if row is None:
            return {
                **value,
                "state": "not_matched",
                "reason": "现有场所名称与 DOI 未能确认目录条目。",
            }
        if row[5]:
            return {
                **value,
                "state": "ambiguous",
                "reason": "同名目录条目存在歧义，暂不赋级。",
            }
        return {
            **value,
            "state": state,
            "rank": row[3],
            "name": row[2],
            "reason": reason + "等级针对发表场所，单篇资格另行核验。",
        }

    def ccf_selection(self, repository, grade):
        """全名按场所筛选，需 DOI 的少数别名按论文筛选。"""
        if not self.matcher:
            return {"venues": [], "papers": []}
        ranks = ("A", "B", "C") if grade == "unconfirmed" else (grade,)
        venues, aliases = [], []
        for venue in repository.venues():
            key = venue_key(venue)
            row = self.matcher.index.get(key)
            rule = self.matcher.doi_rules.get(key)
            if row and row[3] in ranks:
                venues.append(venue)
            elif rule and rule[0][3] in ranks:
                aliases.append(venue)
        return {
            "venues": venues,
            "papers": [
                paper_id for paper_id, venue, doi in repository.venue_dois(aliases)
                if self.matcher.match_doi(venue_key(venue), doi)
            ],
        }

    def enrich_paper(self, paper, database=None, *, hot=None):
        """给记录附加展示信号；未知引用量保持null，未分析不等于不热门。"""
        if database is not None:
            from .publication_dates import annotate

            paper = annotate(database, paper)
        count = paper.get("cited_by_count")
        observed = paper.get("citation_observed_at")
        citation = {
            "state": "observed" if type(count) is int and observed else "not_available",
            "count": count if type(count) is int and observed else None,
            "observed_at": observed,
            "reason": (
                ("OpenAlex引用观测，时间：" + observed + "；尚未计算同领域高引用排名。")
                if type(count) is int and observed
                else "当前查询投影尚未发布引用统计；不是零引用，也不能判断是否高引用。"
            ),
        }
        from .hotspot_labels import labels, default_signal

        if hot is None:
            hot = (
                labels(database, [paper["paper_id"]])[paper["paper_id"]]
                if database is not None and paper.get("paper_id")
                else default_signal()
            )
        return {
            **paper,
            "signals": {
                "ccf": self.ccf(paper.get("venue"), paper.get("doi")),
                "hot": hot,
                "citation": citation,
            },
        }

    def enrich_papers(self, papers, database):
        """个人论文集同样按页批量取热点，避免逐条解析相同的发布报告。"""
        from .hotspot_labels import labels

        values = labels(database, [paper["paper_id"] for paper in papers])
        return [
            self.enrich_paper(paper, database, hot=values[paper["paper_id"]])
            for paper in papers
        ]

    def table(self, database):
        from .admin_store import effective_view

        return effective_view(database)

    def facets(self, database):
        """返回已发布全样本的来源主题及篇数；不称为全网或本次筛选后的分布。"""
        from .search_repository import PaperSearchRepository

        rows = PaperSearchRepository(database).topic_counts()
        return [
            {
                "value": row["topic"] or "__missing__",
                "label": row["topic"] or "来源未分类",
                "count": row["n"],
            }
            for row in rows
        ]

    def search(self, database, filters, *, include_facets=True):
        """真实检索：完整索引优先，否则显式字面回退；筛选后排序/分页。

        使用管理员审核后的有效书目。field选择题名/摘要/作者/DOI；sort可为
        relevance/newest/cited。年份范围含两端，仅按年份精度，不虚构月日。
        """
        from .search_query import SearchQuery, pattern
        from .text import clean_abstract
        from .publication_dates import annotate
        from .search_repository import PaperSearchRepository

        query = SearchQuery.parse(filters)
        requested_backend = filters.get("backend") or "auto"
        if requested_backend not in ("auto", "sqlite", "opensearch"):
            raise ValueError("搜索引擎选项无效")
        repository = PaperSearchRepository(database)
        from .search_index import status, query_expression, fragments

        index_status = status(database)
        text_expression, expansions = query_expression(query)
        fts_expression = text_expression if index_status["ready"] else None
        where, args = query.conditions(include_text=not bool(fts_expression))
        if filters.get("venue"):
            where.append("COALESCE(venue,'') LIKE ? ESCAPE '!'")
            args.append(pattern(str(filters["venue"]).strip()[:200]))
        if filters.get("topic"):
            if filters["topic"] == "__missing__":
                where.append("COALESCE(topic,'')=''")
            else:
                where.append("topic=?")
                args.append(filters["topic"])
        grade = filters.get("ccf", "")
        if grade not in ("", "A", "B", "C", "unconfirmed"):
            raise ValueError("CCF条件无效")
        candidate, backend_fallback = None, None
        # Structured browsing can use the authoritative SQLite indexes directly.
        auto_browse = requested_backend == "auto" and not (query.term or grade or filters.get("venue"))
        if requested_backend != "sqlite" and not auto_browse:
            if self.opensearch:
                from .opensearch_query import page

                candidate, backend_fallback = page(
                    database, self.opensearch, self.database_path, query, filters,
                    expansions, include_facets, text_indexable=bool(text_expression),
                )
            elif requested_backend == "opensearch":
                backend_fallback = "not_configured"
        using_opensearch = candidate is not None
        if not using_opensearch and not fts_expression:
            expansions = ()
        ranking_restarted = (
            not using_opensearch and filters.get("page_backend") == "opensearch"
            and query.offset > 0 and query.sort == "relevance" and text_expression is not None
            # A deliberate jump outside the OpenSearch window keeps the page
            # the user requested and reports that the ranking changed.
            and not (backend_fallback == "deep_page" and filters.get("page_jump") == "1")
        )
        if ranking_restarted:
            # BM25 scores are engine-specific. Resume at page one of the complete
            # SQLite ranking rather than skipping its first candidates.
            query = replace(query, offset=0)
        matched_facets = {}
        grade_selection = self.ccf_selection(repository, grade) if grade and not using_opensearch else None
        if using_opensearch:
            total, rows, matched_facets = candidate
        elif fts_expression:
            total, rows = repository.indexed_page(
                query, where, args, fts_expression, grade_selection=grade_selection,
                exclude_confirmed=grade == "unconfirmed",
            )
        else:
            if grade_selection is not None:
                repository.add_ccf_filter(where, args, grade_selection, exclude=grade == "unconfirmed")
            total, rows = repository.page(query, where, args)
        items = []
        for row in rows:
            data = dict(row)
            title_fragment = data.pop("_title", None)
            excerpt_fragment = data.pop("_excerpt", None)
            author_fragment = data.pop("_authors", None)
            paper = self.enrich_paper(annotate(database, data))
            paper["search_match"] = query.evidence(paper)
            if fts_expression or (using_opensearch and query.tokens):
                matched = [
                    name
                    for name, value in (
                        ("题名", title_fragment),
                        ("作者", author_fragment),
                        ("摘要", excerpt_fragment),
                    )
                    if "\x01" in (value or "")
                ]
                paper["search_match"].update(
                    method="opensearch_bm25" if using_opensearch else "fts5_bm25",
                    fields=matched,
                    reason="索引命中" + ("、".join(matched) if matched else "，暂无字段高亮"),
                    # OpenSearch may match the abstract or author without a title
                    # fragment. SQLite supplies the full display text in that case.
                    title=fragments(title_fragment or paper.get("title")),
                    authors=fragments(author_fragment) if "作者" in matched else [],
                    excerpt=fragments(
                        excerpt_fragment or clean_abstract(paper.get("abstract"), paper.get("title"))
                        or "摘要暂缺或未通过摘要核验，可查看来源信息。"
                    ),
                )
            items.append(paper)
        from .hotspot_labels import labels

        hot = labels(database, [p["paper_id"] for p in items])
        for paper in items:
            paper["signals"]["hot"] = hot[paper["paper_id"]]
        years = repository.years() if include_facets else []
        return dict(
            total=total,
            items=items,
            offset=query.offset,
            limit=query.limit,
            facets=self.facets(database) if include_facets else [],
            facet_scope="published_sample",
            matched_facets=matched_facets,
            result_backend="opensearch" if using_opensearch else "sqlite",
            requested_backend=requested_backend,
            backend_fallback=backend_fallback,
            ranking_restarted=ranking_restarted,
            search_backend_configured=bool(self.opensearch),
            ccf_edition=self.edition,
            available_years=years,
            sort=query.sort,
            query_mode="doi" if query.doi else "keywords" if query.term else "browse",
            index_status=index_status,
            engine=(
                "opensearch_bm25" if using_opensearch else "fts5_bm25"
                if fts_expression
                else (
                    "exact_doi"
                    if query.doi
                    else "browse" if not query.term else "literal_fallback"
                )
            ),
            match=query.match,
            query_expansion=list(expansions),
            search_method=(
                "OpenSearch全文索引与BM25排序，优先匹配题名与连续短语。"
                if using_opensearch else
                "FTS5全文索引与BM25排序，题名权重高于摘要；完整题名精确命中优先。"
                if fts_expression
                else (
                    "当前使用字面检索；索引建立或同步期间回退，避免遗漏尚未索引的论文。"
                    if not index_status["ready"] and query.term and not query.doi
                    else "按条件浏览或精确标识检索。"
                )
            )
            + (
                "多个关键词任一匹配。"
                if query.match == "any"
                else "多个关键词须全部匹配。"
            )
            + ("本次检索已扩展常见中文术语的同义写法与英文名称。" if expansions else "")
            + "双引号表示连续短语。",
        )
