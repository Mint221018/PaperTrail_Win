"""检索条件与排序规则：所有用户值绑定参数，排序和字段只取固定白名单。

查询可由FTS5/BM25或字面回退执行；不是语义模型或全网搜索。
不在HTTP请求里启动Spark或重建全库索引。
"""

from dataclasses import dataclass
from datetime import date
import json
import re

from .paper_model import doi_key


def pattern(value):
    """转义LIKE通配符，百分号、下划线和感叹号只能按字面搜索。"""
    return "%" + value.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"


def integer(value, name, minimum, maximum):
    """拒绝小数/布尔值和越界参数，防止隐式截断改变查询范围。"""
    if isinstance(value, bool) or not re.fullmatch(r"[0-9]{1,10}", str(value)):
        raise ValueError(name + "必须为整数")
    result = int(value)
    if not minimum <= result <= maximum:
        raise ValueError(name + "超出允许范围")
    return result


@dataclass(frozen=True)
class SearchQuery:
    """规范条件；同一条件总数、排序和分页共同使用，避免先取前100条再筛选。"""

    match: str
    term: str
    tokens: tuple
    field: str
    sort: str
    year_from: int | None
    year_to: int | None
    doi: str | None
    limit: int
    offset: int

    @classmethod
    def parse(cls, filters):
        """从HTTP字符串条件构建查询；范围/字段/分页非法时抛ValueError而不截断。"""
        if not isinstance(filters.get("q", ""), str):
            raise ValueError("关键词必须为文本")
        term = filters.get("q", "").strip()
        if len(term) > 200:
            raise ValueError("关键词最多200个字符")
        match = filters.get("match", "all") or "all"
        if match not in ("all", "any"):
            raise ValueError("关键词匹配方式无效")
        if any(ord(c) < 32 for c in term):
            raise ValueError("关键词不能包含控制字符")
        field = filters.get("field", "all") or "all"
        order = filters.get("sort", "") or ("relevance" if term else "newest")
        if field not in ("all", "title", "abstract", "author", "doi"):
            raise ValueError("检索字段无效")
        if order not in ("relevance", "newest", "cited"):
            raise ValueError("排序条件无效")
        first, last = filters.get("year_from"), filters.get("year_to")
        if filters.get("year") not in (None, ""):
            if first not in (None, "") or last not in (None, ""):
                raise ValueError("不能同时指定单一年份和年份范围")
            first = last = filters["year"]
        first = (
            integer(first, "开始年份", 1900, date.today().year + 1)
            if first not in (None, "")
            else None
        )
        last = (
            integer(last, "结束年份", 1900, date.today().year + 1)
            if last not in (None, "")
            else None
        )
        if first and last and first > last:
            raise ValueError("开始年份不能晚于结束年份")
        doi = doi_key(term) if term and field in ("all", "doi") else None
        if field == "doi" and term and not doi:
            raise ValueError("DOI检索需要完整DOI或doi.org链接")
        # 仅双引号表示连续短语；不把AND/OR等文本偷偷当作查询语言。
        if term.count('"') % 2:
            raise ValueError('双引号需要成对，例如"graph neural network"')
        tokens = tuple(
            dict.fromkeys(
                (a or b).strip().casefold()
                for a, b in re.findall(r'"([^"]*)"|([^\s"]+)', term)
                if (a or b).strip()
            )
        )
        if term and not tokens:
            raise ValueError("请输入有效关键词，短语不能为空")
        if len(tokens) > 12:
            raise ValueError("最多12个关键词或短语，请缩小检索范围")
        return cls(
            match,
            term,
            tokens,
            field,
            order,
            first,
            last,
            doi,
            integer(filters.get("limit", 100), "每页篇数", 1, 100),
            integer(filters.get("offset", 0), "分页位置", 0, 1000000000),
        )

    def conditions(self, include_text=True):
        """返回受控SQL及绑定值；按all/any组合，索引调用时只生成结构化筛选。"""
        where, args = [], []
        if self.doi:
            variants = [
                self.doi,
                *[
                    prefix + self.doi
                    for prefix in (
                        "https://doi.org/",
                        "http://doi.org/",
                        "https://dx.doi.org/",
                        "http://dx.doi.org/",
                        "doi:",
                        "doi: ",
                    )
                ],
            ]
            where.append("lower(trim(doi)) IN (SELECT value FROM json_each(?))")
            args.append(json.dumps(variants))
        elif include_text:
            fields = {
                "all": ("title", "abstract", "authors"),
                "title": ("title",),
                "abstract": ("abstract",),
                "author": ("authors",),
                "doi": ("doi",),
            }[self.field]
            token_conditions = []
            for token in self.tokens:
                token_conditions.append(
                    "("
                    + " OR ".join(
                        "COALESCE(" + f + ",'') LIKE ? ESCAPE '!'" for f in fields
                    )
                    + ")"
                )
                args.extend([pattern(token)] * len(fields))
            if token_conditions:
                where.append(
                    "("
                    + (" OR " if self.match == "any" else " AND ").join(
                        token_conditions
                    )
                    + ")"
                )
        if self.year_from is not None:
            where.append("year>=?")
            args.append(self.year_from)
        if self.year_to is not None:
            where.append("year<=?")
            args.append(self.year_to)
        return where or ["1=1"], args

    def ranking(self, columns):
        """仅固定表达式进入ORDER BY；未知引用量排在实测零次之后，绝不伪装成0。"""
        if self.sort == "cited":
            if {"cited_by_count", "citation_observed_at"} <= columns:
                return (
                    "CASE WHEN typeof(cited_by_count)='integer' AND cited_by_count>=0 AND COALESCE(citation_observed_at,'')<>'' THEN cited_by_count END DESC,year DESC,paper_id",
                    [],
                )
            return "year DESC,paper_id", []
        if self.sort != "relevance" or not self.term or self.doi:
            return "year DESC,paper_id", []
        # 词面分仅用于排序：完整题名80、题名连续片段20、每词题名7/作者3/摘要2。
        # 不是语义相似度、论文质量或概率；同分使用年份和身份稳定排序。
        weighted = {"title": 7, "authors": 3, "abstract": 2}
        fields = {
            "all": tuple(weighted),
            "title": ("title",),
            "abstract": ("abstract",),
            "author": ("authors",),
        }[self.field]
        scores, args = [], []
        if "title" in fields:
            scores += [
                "CASE WHEN lower(title)=lower(?) THEN 80 ELSE 0 END",
                "CASE WHEN title LIKE ? ESCAPE '!' THEN 20 ELSE 0 END",
            ]
            args += [" ".join(self.tokens), pattern(" ".join(self.tokens))]
        for token in self.tokens:
            for name in fields:
                scores.append(
                    "CASE WHEN COALESCE("
                    + name
                    + ",'') LIKE ? ESCAPE '!' THEN "
                    + str(weighted[name])
                    + " ELSE 0 END"
                )
                args.append(pattern(token))
        return "(" + "+".join(scores or ["0"]) + ") DESC,year DESC,paper_id", args

    def evidence(self, paper):
        """只为当前页解释命中字段，不为每个候选构造整篇Python对象。"""
        if self.doi:
            return {"mode": "doi", "fields": ["DOI"], "reason": "完整DOI规范化精确匹配"}
        fields = {
            "all": ("title", "authors", "abstract"),
            "title": ("title",),
            "abstract": ("abstract",),
            "author": ("authors",),
            "doi": ("doi",),
        }[self.field]
        labels = {"title": "题名", "authors": "作者", "abstract": "摘要", "doi": "DOI"}
        matched = [
            labels[f]
            for f in fields
            if any(t in str(paper.get(f) or "").casefold() for t in self.tokens)
        ]
        return {
            "mode": "keywords" if self.term else "browse",
            "fields": matched,
            "reason": "命中" + "、".join(matched) if matched else "按筛选条件浏览",
        }
