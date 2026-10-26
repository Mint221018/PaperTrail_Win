"""分类检索应用服务：读取查询投影，附加可解释标签，不推测缺失指标。"""

import json
from pathlib import Path

from .ccf import catalog_rows, venue_key


class PaperSearchService:
    """提供主题筛选、CCF场所匹配及分页。

    catalog_path可替换参考目录；缺失或无效时保留“待匹配”状态，不阻断基础检索。
    在线匹配仅复用既有全名规则；正式大规模系统应发布Spark关联结果及标签索引。
    """

    def __init__(self, catalog_path=None):
        path = (
            Path(catalog_path)
            if catalog_path is not None
            else Path(__file__).resolve().parents[2] / "config/reference/ccf2026.json"
        )
        self.index, self.edition, self.source_url = {}, None, None
        try:
            catalog = json.loads(path.read_text())
            self.index = {row[0]: row for row in catalog_rows(catalog)}
            self.edition = catalog["edition"]
            self.source_url = catalog.get("official_page")
        except (OSError, ValueError, KeyError, TypeError):
            # 不因参考目录不可用而给所有论文填“未收录”或D类。
            self.index = {}

    def ccf(self, venue):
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
        if not self.index:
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
        row = self.index.get(key)
        if row is None:
            return {
                **value,
                "state": "not_matched",
                "reason": "场所全名未匹配到当前目录，不能据此断言未收录。",
            }
        if row[5]:
            return {
                **value,
                "state": "ambiguous",
                "reason": "同名目录条目存在歧义，暂不赋级。",
            }
        return {
            **value,
            "state": "matched_full_name",
            "rank": row[3],
            "name": row[2],
            "reason": "按所示目录版本规范化全名匹配；仅代表场所推荐级别，单篇资格未核验。",
        }

    def enrich_paper(self, paper, database=None):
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
        return {
            **paper,
            "signals": {
                "ccf": self.ccf(paper.get("venue")),
                "hot": {
                    "state": "not_evaluated",
                    "reason": "尚未发布按领域和时间窗口计算的论文热度结果。",
                },
                "citation": citation,
            },
        }

    def table(self, database):
        from .admin_store import effective_view

        return effective_view(database)

    def facets(self, database):
        """返回已发布全样本的来源主题及篇数；不称为全网或本次筛选后的分布。"""
        rows = database.execute(
            "SELECT topic,count(*) AS n FROM "
            + self.table(database)
            + " GROUP BY topic ORDER BY n DESC,topic"
        ).fetchall()
        return [
            {
                "value": row["topic"] or "__missing__",
                "label": row["topic"] or "来源未分类",
                "count": row["n"],
            }
            for row in rows
        ]

    def search(self, database, filters, *, include_facets=True):
        """筛选后再分页，返回准确总数、固定排序和全样本主题导航。

        filters含q、year、venue、topic、ccf、offset、limit；非法枚举或页码抛ValueError。
        SQL值均参数绑定，CCF条件由已知场所集合生成，不把浏览器参数拼为SQL。
        """

        def pattern(text):
            return (
                "%"
                + text.replace("!", "!!").replace("%", "!%").replace("_", "!_")
                + "%"
            )

        table = self.table(database)
        term = filters.get("q", "").strip()[:200]
        # 空关键词直接浏览，避免LIKE '%%'迫使每次计数读取题名/摘要大字段。
        where = ["(title LIKE ? ESCAPE '!' OR COALESCE(abstract,'') LIKE ? ESCAPE '!')"] if term else ["1=1"]
        args = [pattern(term), pattern(term)] if term else []
        if filters.get("year"):
            where.append("year=?")
            args.append(int(filters["year"]))
        if filters.get("venue"):
            where.append("COALESCE(venue,'') LIKE ? ESCAPE '!'")
            args.append(pattern(filters["venue"].strip()[:200]))
        if filters.get("topic"):
            if filters["topic"] == "__missing__":
                where.append("COALESCE(topic,'')=''")
            else:
                where.append("topic=?")
                args.append(filters["topic"])
        grade = filters.get("ccf", "")
        if grade not in ("", "A", "B", "C", "unconfirmed"):
            raise ValueError("CCF条件无效")
        if grade:
            venues = [
                row[0]
                for row in database.execute(
                    "SELECT DISTINCT COALESCE(venue,'') FROM " + table
                )
            ]
            selected = [
                venue
                for venue in venues
                if (
                    self.ccf(venue)["rank"] == grade
                    if grade != "unconfirmed"
                    else self.ccf(venue)["rank"] is None
                )
            ]
            where.append(
                "COALESCE(venue,'') IN (" + ",".join("?" for _ in selected) + ")"
                if selected
                else "0=1"
            )
            args.extend(selected)
        limit, offset = int(filters.get("limit", "100")), int(
            filters.get("offset", "0")
        )
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("分页参数无效")
        conditions = " AND ".join(where)
        total = database.execute(
            "SELECT count(*) FROM " + table + " WHERE " + conditions, args
        ).fetchone()[0]
        rows = database.execute(
            "SELECT * FROM "
            + table
            + " WHERE "
            + conditions
            + " ORDER BY year DESC,paper_id LIMIT ? OFFSET ?",
            [*args, limit, offset],
        ).fetchall()
        from .publication_dates import annotate

        return {
            "total": total,
            "items": [self.enrich_paper(annotate(database, dict(row))) for row in rows],
            "offset": offset,
            "limit": limit,
            "facets": self.facets(database) if include_facets else [],
            "facet_scope": "published_sample",
            "ccf_edition": self.edition,
        }
