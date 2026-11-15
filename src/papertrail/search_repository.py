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

    def venue_dois(self, venues):
        """仅读取待复核场所的 DOI 和论文标识，沿用人工审核后的有效值。"""
        if not venues:
            return ()
        return self.db.execute(
            "SELECT paper_id,venue,doi FROM " + self.table
            + " WHERE venue IN (SELECT value FROM json_each(?))",
            (json.dumps(venues, ensure_ascii=False),),
        )

    def add_ccf_filter(self, where, args, selection, *, exclude):
        """在普通浏览中包含或排除已确认的场所和 DOI 例外记录。"""
        venues, papers = selection["venues"], selection["papers"]
        if exclude or not papers:
            where.append(
                "COALESCE(venue,'') NOT IN (SELECT value FROM json_each(?))"
                if exclude else "venue IN (SELECT value FROM json_each(?))"
            )
            args.append(json.dumps(venues, ensure_ascii=False))
            if exclude and papers:
                where.append("paper_id NOT IN (SELECT value FROM json_each(?))")
                args.append(json.dumps(papers))
            return
        where.append(
            "paper_id IN (SELECT paper_id FROM " + self.table
            + " WHERE venue IN (SELECT value FROM json_each(?))"
            " UNION ALL SELECT value FROM json_each(?))"
        )
        args.extend((json.dumps(venues, ensure_ascii=False), json.dumps(papers)))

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

    def indexed_page(
        self, query, where, args, expression, *, grade_selection=None, exclude_confirmed=False
    ):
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
        condition = " AND ".join(where)
        if query.sort == "relevance":
            # 完整题名精确命中单独提升，BM25负责其余候选排序；同分保持稳定。
            ordering = (
                "CASE WHEN lower(title)=? THEN 0 ELSE 1 END,_bm25,year DESC,paper_id"
            )
            sort_args = [" ".join(query.tokens)]
        else:
            columns = {r[1] for r in self.db.execute("PRAGMA table_info(papers)")}
            ordering, sort_args = query.ranking(columns)
        if grade_selection is not None and not exclude_confirmed:
            total, selected = self._indexed_ccf_page(
                query, condition, args, expression, grade_selection, table, hint,
                ordering, sort_args,
            )
        else:
            # 未匹配通常覆盖大部分库，沿用流式候选。排除已确认场所的文档ID，
            # 仍避免针对每条全文命中回宽表读取venue。
            index_condition = "search_fts MATCH ?"
            index_args = [expression]
            if exclude_confirmed and grade_selection and any(grade_selection.values()):
                index_condition += " AND +search_fts.rowid NOT IN (" + self._ccf_doc_ids() + ")"
                index_args.append(json.dumps(grade_selection, ensure_ascii=False))
            source = (
                table + " p" + hint
                + " JOIN search_documents sd ON sd.paper_key=p.paper_id JOIN "
                "(SELECT rowid AS _doc_id,bm25(search_fts,8.0,3.0,1.0) AS _bm25 "
                "FROM search_fts WHERE " + index_condition + ") m ON m._doc_id=sd.doc_id"
            )
            bindings = [*index_args, *args]
            total = self.db.execute(
                "SELECT count(*) FROM " + source + " WHERE " + condition, bindings,
            ).fetchone()[0]
            selected = self.db.execute(
                "SELECT p.paper_id,sd.doc_id FROM " + source + " WHERE " + condition
                + " ORDER BY " + ordering + " LIMIT ? OFFSET ?",
                [*bindings, *sort_args, query.limit, query.offset],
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


    def _ccf_doc_ids(self):
        # Raw venues can use the existing index. Apply reviewed values separately
        # so a single correction cannot turn every venue lookup into a full scan.
        source = (
            "SELECT sd.doc_id FROM venues v CROSS JOIN papers p ON p.venue=v.value "
            "JOIN search_documents sd ON sd.paper_key=p.paper_id"
        )
        cte = (
            "WITH selection(value) AS (VALUES (?)), "
            "venues AS MATERIALIZED (SELECT v.value FROM selection s, json_each(s.value,'$.venues') v)"
        )
        doi_ids = (
            " UNION ALL SELECT sd.doc_id FROM selection s, json_each(s.value,'$.papers') d"
            " JOIN search_documents sd ON sd.paper_key=d.value"
        )
        if not self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='corrections'"
        ).fetchone() or not self.db.execute(
            "SELECT 1 FROM corrections WHERE field='venue' LIMIT 1"
        ).fetchone():
            return cte + " " + source + doi_ids
        return (
            cte + ", reviewed AS MATERIALIZED ("
            "SELECT paper_id,json_extract(value,'$') AS venue FROM corrections "
            "WHERE field='venue' AND json_extract(value,'$') IS NOT NULL"
            ") " + source + " "
            "WHERE p.paper_id NOT IN (SELECT paper_id FROM reviewed) "
            "UNION ALL SELECT sd.doc_id FROM reviewed r "
            "JOIN search_documents sd ON sd.paper_key=r.paper_id "
            "WHERE r.venue IN (SELECT value FROM venues)" + doi_ids
        )

    def _indexed_ccf_page(
        self, query, condition, args, expression, selection, table, hint, ordering, sort_args
    ):
        """Reuse filtered identities for exact count and ranking, including empty pages."""
        if not any(selection.values()):
            return 0, []
        score = "bm25(search_fts,8.0,3.0,1.0)" if query.sort == "relevance" else "NULL"
        # Unary plus keeps SQLite on the FTS posting-list scan while the IN set
        # filters document IDs. Passing row IDs into FTS can cause repeated seeks.
        result = self.db.execute(
            "WITH matched AS MATERIALIZED ("
            "SELECT rowid AS doc_id," + score + " AS _bm25 FROM search_fts "
            "WHERE search_fts MATCH ? AND +search_fts.rowid IN (" + self._ccf_doc_ids() + ")"
            "), filtered AS MATERIALIZED ("
            "SELECT p.paper_id,m.doc_id,m._bm25,p.year,"
            + ("p.title" if query.sort == "relevance" else "NULL AS title")
            + (",p.cited_by_count,p.citation_observed_at" if "cited_by_count" in ordering else "")
            + " FROM matched m JOIN search_documents sd ON sd.doc_id=m.doc_id "
            "JOIN " + table + " p" + hint + " ON p.paper_id=sd.paper_key WHERE " + condition
            + ") SELECT (SELECT count(*) FROM filtered),"
            "(SELECT json_group_array(json_object('paper_id',paper_id,'doc_id',doc_id)) FROM ("
            "SELECT paper_id,doc_id FROM filtered ORDER BY " + ordering + " LIMIT ? OFFSET ?))",
            [expression, json.dumps(selection, ensure_ascii=False), *args,
             *sort_args, query.limit, query.offset],
        ).fetchone()
        return result[0], json.loads(result[1])
