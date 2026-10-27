"""检索只读仓储：集中访问有效书目，不创建持久索引或修改采集数据。"""

from datetime import date
from .admin_store import effective_view


class PaperSearchRepository:
    """在调用方读取事务中执行统计、排序和分页；条件来自受控SearchQuery。"""

    def __init__(self, database):
        self.db = database
        self.table = effective_view(database)

    def topic_counts(self):
        """全库来源分类计数，不冒充当前筛选结果或算法发现主题。"""
        return self.db.execute(
            "SELECT topic,count(*) AS n FROM "
            + self.table
            + " GROUP BY topic ORDER BY n DESC,topic"
        ).fetchall()

    def venues(self):
        """返回现有不同场所供CCF规则匹配，避免逐论文重复关联。"""
        return [
            r[0]
            for r in self.db.execute(
                "SELECT DISTINCT COALESCE(venue,'') FROM " + self.table
            )
        ]

    def years(self):
        """仅有效整年参与导航，未标年份的论文仍可在不限年份时检索。"""
        return [
            dict(year=r[0], count=r[1])
            for r in self.db.execute(
                "SELECT year,count(*) FROM "
                + self.table
                + " WHERE typeof(year)='integer' AND year BETWEEN 1900 AND ? GROUP BY year ORDER BY year DESC",
                (date.today().year + 1,),
            )
        ]

    def page(self, query, where, args):
        """筛选完整候选再分页，未知引用按领域规则排末；不把全库载入Python。"""
        columns = {r[1] for r in self.db.execute("PRAGMA table_info(papers)")}
        ordering, sort_args = query.ranking(columns)
        condition = " AND ".join(where)
        total = self.db.execute(
            "SELECT count(*) FROM " + self.table + " WHERE " + condition, args
        ).fetchone()[0]
        rows = self.db.execute(
            "SELECT * FROM "
            + self.table
            + " WHERE "
            + condition
            + " ORDER BY "
            + ordering
            + " LIMIT ? OFFSET ?",
            [*args, *sort_args, query.limit, query.offset],
        ).fetchall()
        return total, rows
