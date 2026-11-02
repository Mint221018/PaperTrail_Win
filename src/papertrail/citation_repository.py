"""真实引用查询仓储：有界取边、可靠标识解析；不按题名相似合并论文。"""

import hashlib
import json
from .paper_model import doi_key
from .admin_store import effective_view


def initialize(db):
    """前后向邻接与书目身份查询使用索引，不在网页请求中扫描全部引用边。"""
    db.execute(
        "CREATE INDEX IF NOT EXISTS citation_map_paper ON source_paper_map(paper_id,source_id)"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS citation_incoming ON paper_references(target_paper_id,source_paper_id)"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS citation_outgoing ON paper_references(source_paper_id,target_source_id)"
    )
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='bibliographic_records'"
    ).fetchone():
        db.execute(
            "CREATE INDEX IF NOT EXISTS citation_bibliography_canonical ON bibliographic_records(canonical_id)"
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS citation_bibliography_doi ON bibliographic_records(lower(trim(doi)))"
        )


def doi_variants(doi):
    """兼容历史库的DOI URL存法，不重写采集依据。"""
    key = doi_key(doi)
    return (
        [
            key,
            *[
                prefix + key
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
        if key
        else []
    )


class CitationRepository:
    """每个请求维护解析缓存；身份冲突保留为库外待核对节点。"""

    def __init__(self, db):
        self.db = db
        self.table = effective_view(db)
        self.tables = {
            r[0]
            for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        self.cache = {}
        self.papers = {}

    def paper(self, key):
        """返回有效书目的轻量节点副本；缓存只在本次请求或冻结快照内使用。"""
        if key in self.papers:
            return dict(self.papers[key]) if self.papers[key] else None
        row = self.db.execute(
            "SELECT paper_id,title,year,authors,venue,doi,source_record_id FROM "
            + self.table
            + " WHERE paper_id=?",
            (key,),
        ).fetchone()
        if not row:
            self.papers[key] = None
            return None
        value = dict(row)
        value.update(id=key, kind="paper", identity_status="linked")
        self.papers[key] = dict(value)
        return value

    def resolve(self, source_id, known=None):
        """来源映射、已登记关联、书目canonical与精确DOI必须指向同一身份。"""
        cache_key = (source_id, known)
        if cache_key in self.cache:
            return self.cache[cache_key]
        ids = {known} if known and self.paper(known) else set()
        mapping = self.db.execute(
            "SELECT paper_id FROM papers WHERE source_record_id=?", (source_id,)
        ).fetchall()
        ids.update(r[0] for r in mapping)
        if "source_paper_map" in self.tables:
            ids.update(
                r[0]
                for r in self.db.execute(
                    "SELECT paper_id FROM source_paper_map WHERE source_id=?",
                    (source_id,),
                )
            )
        book = None
        if "bibliographic_records" in self.tables:
            row = self.db.execute(
                "SELECT * FROM bibliographic_records WHERE source_id=?", (source_id,)
            ).fetchone()
            book = dict(row) if row else None
        if book and book.get("canonical_id") and "source_paper_map" in self.tables:
            ids.update(
                r[0]
                for r in self.db.execute(
                    "SELECT paper_id FROM source_paper_map WHERE source_id=?",
                    (book["canonical_id"],),
                )
            )
            ids.update(
                r[0]
                for r in self.db.execute(
                    "SELECT paper_id FROM papers WHERE source_record_id=?",
                    (book["canonical_id"],),
                )
            )
        dois = {
            doi_key(value)
            for value in (source_id, (book or {}).get("doi"))
            if doi_key(value)
        }
        for doi in dois:
            ids.update(
                r[0]
                for r in self.db.execute(
                    "SELECT paper_id FROM papers WHERE lower(trim(doi)) IN (SELECT value FROM json_each(?))",
                    (json.dumps(doi_variants(doi)),),
                )
            )
        conflict = len(ids) > 1 or len(dois) > 1
        # 已有别名冲突队列优先于任何自动关联，保留原始标识便于人工核对。
        target = None
        if "reference_aliases" in self.tables:
            row = self.db.execute(
                "SELECT t.* FROM reference_aliases a JOIN reference_targets t ON t.target_key=a.target_key WHERE a.alias=?",
                (source_id,),
            ).fetchone()
            target = dict(row) if row else None
            conflict = conflict or bool(target and target["state"] == "needs_review")
        paper = self.paper(next(iter(ids))) if len(ids) == 1 and not conflict else None
        if paper:
            result = paper
        else:
            identity = (
                source_id
                if conflict
                else (
                    "doi:" + next(iter(dois))
                    if dois
                    else (target or {}).get("target_key")
                    or (book or {}).get("canonical_id")
                    or source_id
                )
            )
            result = dict(
                id="external:" + hashlib.sha256(identity.encode()).hexdigest(),
                paper_id=None,
                kind="external",
                identity_status="needs_review" if conflict else "not_in_library",
                title=(book or {}).get("title") or "题名待补全",
                year=(book or {}).get("year"),
                authors=(book or {}).get("authors") or "[]",
                venue=(book or {}).get("venue"),
                doi=(book or {}).get("doi")
                or (next(iter(dois)) if len(dois) == 1 else None),
                source_record_id=(book or {}).get("publication_url") or source_id,
            )
        result = {**result, "reference_source_id": source_id}
        self.cache[cache_key] = result
        return result

    def incoming_keys(self, paper):
        """用有索引的身份反查候选别名；超出边界会显式提示，不宣称全覆盖。"""
        keys = {
            paper["source_record_id"],
            paper.get("reference_source_id"),
            *doi_variants(paper.get("doi")),
        }
        if "source_paper_map" in self.tables:
            keys.update(
                r[0]
                for r in self.db.execute(
                    "SELECT source_id FROM source_paper_map WHERE paper_id=? LIMIT 2001",
                    (paper["paper_id"],),
                )
            )
        if "bibliographic_records" in self.tables:
            keys.update(
                r[0]
                for r in self.db.execute(
                    "SELECT source_id FROM bibliographic_records WHERE canonical_id IN (SELECT value FROM json_each(?)) OR lower(trim(doi)) IN (SELECT value FROM json_each(?)) LIMIT 2001",
                    (
                        json.dumps(list(keys)),
                        json.dumps(doi_variants(paper.get("doi"))),
                    ),
                )
            )
        if "reference_aliases" in self.tables:
            target_keys = [
                r[0]
                for r in self.db.execute(
                    "SELECT DISTINCT target_key FROM reference_aliases WHERE alias IN (SELECT value FROM json_each(?)) LIMIT 2001",
                    (json.dumps(list(keys)),),
                )
            ]
            keys.update(
                r[0]
                for r in self.db.execute(
                    "SELECT alias FROM reference_aliases WHERE target_key IN (SELECT value FROM json_each(?)) LIMIT 2001",
                    (json.dumps(target_keys),),
                )
            )
        values = sorted(k for k in keys if k)
        return values[:2000], len(values) > 2000

    def edges(self, paper, direction, offset, limit):
        """统一读取主库及引用目录的原始边；来源事实去重留到规范端点层。"""
        keys, limited = self.incoming_keys(paper)
        if paper.get("reference_source_id"):
            keys = list(set([*keys, paper["reference_source_id"]]))
        args = []
        parts = []
        if "paper_references" in self.tables:
            if direction == "outgoing":
                where = "r.source_paper_id=?"
                values = [paper.get("paper_id")]
            else:
                where = "(r.target_paper_id=? OR r.target_source_id IN (SELECT value FROM json_each(?)))"
                values = [paper.get("paper_id"), json.dumps(keys)]
            if "citation_edges" in self.tables:
                where += " AND NOT EXISTS (SELECT 1 FROM citation_edges ce WHERE ce.source_paper_id=r.source_paper_id AND ce.target_source_id=r.target_source_id)"
            parts.append(
                "SELECT r.source_paper_id,p.source_record_id AS source_key,r.target_source_id,r.target_paper_id,r.observed_at,'registered' AS provider FROM paper_references r JOIN papers p ON p.paper_id=r.source_paper_id WHERE "
                + where
            )
            args.extend(values)
        if "citation_edges" in self.tables:
            if direction == "outgoing":
                where = "(source_paper_id=? OR source_id IN (SELECT value FROM json_each(?)))"
            else:
                where = "(target_paper_id=? OR target_source_id IN (SELECT value FROM json_each(?)))"
            parts.append(
                "SELECT source_paper_id,source_id AS source_key,target_source_id,target_paper_id,observed_at,provider FROM citation_edges WHERE "
                + where
            )
            args.extend([paper.get("paper_id"), json.dumps(keys)])
        if not parts:
            return [], 0, limited
        source = "(" + " UNION ALL ".join(parts) + ")"
        total = self.db.execute("SELECT count(*) FROM " + source, args).fetchone()[0]
        rows = self.db.execute(
            "SELECT * FROM "
            + source
            + " ORDER BY source_key,target_source_id,provider LIMIT ? OFFSET ?",
            [*args, limit, offset],
        ).fetchall()
        return rows, total, limited

    def collection_candidates(self, identity, member_ids, cap=20000):
        """先匹配整个集合端点，再限制候选；50篇显示分页不会切断跨页引用。

        只在已匹配候选上执行可靠身份复核。极密集合超过候选核对预算时明确标记
        不完整，不能把未核对部分宣称为没有关系。
        """
        from .paper_model import doi_key

        ids = json.dumps(member_ids)
        aliases = set()
        dois = set()
        for row in self.db.execute(
            "SELECT source_record_id,doi FROM papers WHERE paper_id IN (SELECT value FROM json_each(?))",
            (ids,),
        ):
            aliases.add(row[0])
            dois.update(doi_variants(row[1]))
        if "source_paper_map" in self.tables:
            aliases.update(
                r[0]
                for r in self.db.execute(
                    "SELECT source_id FROM source_paper_map WHERE paper_id IN (SELECT value FROM json_each(?))",
                    (ids,),
                )
            )
        if "bibliographic_records" in self.tables:
            aliases.update(
                r[0]
                for r in self.db.execute(
                    "SELECT source_id FROM bibliographic_records WHERE canonical_id IN (SELECT value FROM json_each(?)) OR lower(trim(doi)) IN (SELECT value FROM json_each(?))",
                    (json.dumps(list(aliases)), json.dumps(list(dois))),
                )
            )
        aliases.update(dois)
        if "reference_aliases" in self.tables:
            keys = [
                r[0]
                for r in self.db.execute(
                    "SELECT DISTINCT target_key FROM reference_aliases WHERE alias IN (SELECT value FROM json_each(?))",
                    (json.dumps(list(aliases)),),
                )
            ]
            aliases.update(
                r[0]
                for r in self.db.execute(
                    "SELECT alias FROM reference_aliases WHERE target_key IN (SELECT value FROM json_each(?))",
                    (json.dumps(keys),),
                )
            )
        encoded = json.dumps(sorted(v for v in aliases if v))
        parts = []
        args = []
        if "paper_references" in self.tables:
            parts.append(
                "SELECT r.source_paper_id,p.source_record_id AS source_key,r.target_source_id,r.target_paper_id,r.observed_at,'registered' AS provider FROM collection_items i JOIN paper_references r ON r.source_paper_id=i.paper_id JOIN papers p ON p.paper_id=r.source_paper_id WHERE i.collection_id=? AND (r.target_paper_id IN (SELECT value FROM json_each(?)) OR r.target_source_id IN (SELECT value FROM json_each(?)))"
            )
            if "citation_edges" in self.tables:
                parts[
                    -1
                ] += " AND NOT EXISTS (SELECT 1 FROM citation_edges ce WHERE ce.source_paper_id=r.source_paper_id AND ce.target_source_id=r.target_source_id)"
            args.extend([identity, ids, encoded])
        if "citation_edges" in self.tables:
            parts.append(
                "SELECT source_paper_id,source_id AS source_key,target_source_id,target_paper_id,observed_at,provider FROM citation_edges WHERE (source_paper_id IN (SELECT value FROM json_each(?)) OR source_id IN (SELECT value FROM json_each(?))) AND (target_paper_id IN (SELECT value FROM json_each(?)) OR target_source_id IN (SELECT value FROM json_each(?)))"
            )
            args.extend([ids, encoded, ids, encoded])
        if not parts:
            return [], 0
        source = "(" + " UNION ALL ".join(parts) + ")"
        count = self.db.execute("SELECT count(*) FROM " + source, args).fetchone()[0]
        rows = self.db.execute(
            "SELECT * FROM "
            + source
            + " ORDER BY source_key,target_source_id,provider LIMIT ?",
            [*args, cap],
        ).fetchall()
        return rows, count

    def collection_coverage(self, identity):
        """关系覆盖按论文数统计；0条登记不解释为原论文没有参考文献。"""
        row = self.db.execute(
            "SELECT count(*) total,sum(EXISTS(SELECT 1 FROM paper_references r WHERE r.source_paper_id=i.paper_id)) with_references FROM collection_items i WHERE collection_id=?",
            (identity,),
        ).fetchone()
        return dict(total=row["total"], with_references=row["with_references"] or 0)
