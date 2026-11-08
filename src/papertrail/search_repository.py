"""检索只读仓储：集中访问有效书目，不创建持久索引或修改采集数据。"""

from datetime import date
import json
from .admin_store import effective_view


class PaperSearchRepository:
    """在调用方读取事务中执行统计、排序和分页；条件来自受控SearchQuery。"""

    def __init__(self, database):
        self.db = database

    @property
    def table(self):
        # 同一连接内新增审核字段后也必须读取新投影，不能缓存“无审核”的表名。
        return effective_view(self.db)

    def topic_counts(self):
        """全库来源分类计数，不冒充当前筛选结果或算法发现主题。"""
        return self.db.execute(
            "SELECT topic,count(*) AS n FROM "
            + self.table
            + " GROUP BY topic ORDER BY n DESC,topic"
        ).fetchall()

    def venues(self):
        """返回现有不同场所供CCF规则匹配，避免逐论文重复关联。"""
        return list(
            dict.fromkeys(
                r[0] or ""
                for r in self.db.execute("SELECT DISTINCT venue FROM " + self.table)
            )
        )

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
        # 排序与深分页只选身份，不能先物化所有候选的摘要/作者等宽字段。
        ids = [
            r[0]
            for r in self.db.execute(
                "SELECT paper_id FROM "
                + self.table
                + " WHERE "
                + condition
                + " ORDER BY "
                + ordering
                + " LIMIT ? OFFSET ?",
                [*args, *sort_args, query.limit, query.offset],
            )
        ]
        rows = (
            {
                r["paper_id"]: r
                for r in self.db.execute(
                    "SELECT * FROM "
                    + self.table
                    + " WHERE paper_id IN (SELECT value FROM json_each(?))",
                    (json.dumps(ids),),
                )
            }
            if ids
            else {}
        )
        return total, [rows[identity] for identity in ids]

    def indexed_page(self, query, where, args, expression):
        """先索引匹配，再在完整候选上筛选、计数和分页；不截断后再过滤。"""
        # SQLite可能低估宽表随机读取的代价。FTS相关性排序明确走已验证的
        # 题名/年份覆盖索引；审核字段在同一投影覆盖，不能为速度绕过审核值。
        use_rank_index = (
            query.sort == "relevance"
            and self.db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='index' AND name='search_rank_columns'"
            ).fetchone()
        )
        table = effective_view(
            self.db, index="search_rank_columns" if use_rank_index else None
        )
        hint = (
            " INDEXED BY search_rank_columns"
            if use_rank_index and table == "papers"
            else ""
        )
        source = (
            table
            + " p"
            + hint
            + " JOIN search_documents sd ON sd.paper_key=p.paper_id JOIN "
            "(SELECT rowid AS _doc_id,bm25(search_fts,8.0,3.0,1.0) AS _bm25 "
            "FROM search_fts WHERE search_fts MATCH ?) m ON m._doc_id=sd.doc_id"
        )
        condition = " AND ".join(where)
        total = self.db.execute(
            "SELECT count(*) FROM " + source + " WHERE " + condition,
            [expression, *args],
        ).fetchone()[0]
        if query.sort == "relevance":
            # 完整题名精确命中单独提升，BM25负责其余候选排序；同分保持稳定。
            ordering = (
                "CASE WHEN lower(title)=? THEN 0 ELSE 1 END,_bm25,year DESC,paper_id"
            )
            sort_args = [" ".join(query.tokens)]
        else:
            columns = {r[1] for r in self.db.execute("PRAGMA table_info(papers)")}
            ordering, sort_args = query.ranking(columns)
        selected = self.db.execute(
            "SELECT p.paper_id,sd.doc_id FROM "
            + source
            + " WHERE "
            + condition
            + " ORDER BY "
            + ordering
            + " LIMIT ? OFFSET ?",
            [expression, *args, *sort_args, query.limit, query.offset],
        ).fetchall()
        if not selected:
            return total, []
        books = {
            r["paper_id"]: dict(r)
            for r in self.db.execute(
                "SELECT * FROM "
                + self.table
                + " WHERE paper_id IN (SELECT value FROM json_each(?))",
                (json.dumps([r["paper_id"] for r in selected]),),
            )
        }
        # 高亮和摘要片段只计算本页，不能在海量匹配项上先生成文本再排序。
        snippets = {
            r["_doc_id"]: dict(r)
            for r in self.db.execute(
                "SELECT rowid AS _doc_id,highlight(search_fts,0,char(1),char(2)) AS _title,"
                "highlight(search_fts,1,char(1),char(2)) AS _authors,"
                "snippet(search_fts,2,char(1),char(2),'…',32) AS _excerpt FROM search_fts "
                "WHERE search_fts MATCH ? AND rowid IN (SELECT value FROM json_each(?))",
                (expression, json.dumps([r["doc_id"] for r in selected])),
            )
        }
        return total, [
            {
                **books[r["paper_id"]],
                **{k: v for k, v in snippets[r["doc_id"]].items() if k != "_doc_id"},
            }
            for r in selected
        ]
