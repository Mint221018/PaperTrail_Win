"""可重建的持久检索投影：事务内登记变更，后台小批同步，不在GET中写库。"""

import json
import re
import time
from .admin_store import effective_view
from .text import clean_abstract

SCHEMA = "fts-v1"


def initialize(db):
    """建立索引及事务触发器；旧数据延迟游标扫描，不在服务启动时扫描全库。"""
    for sql in (
        """CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(title,authors,abstract,tokenize="unicode61 tokenchars '+#'")""",
        "CREATE TABLE IF NOT EXISTS search_documents(doc_id INTEGER PRIMARY KEY,paper_key TEXT NOT NULL UNIQUE)",
        "CREATE TABLE IF NOT EXISTS search_dirty(paper_key TEXT PRIMARY KEY)",
        "CREATE TABLE IF NOT EXISTS search_state(id INTEGER PRIMARY KEY CHECK(id=1),cursor TEXT NOT NULL DEFAULT '',seeded INTEGER NOT NULL DEFAULT 0,processed INTEGER NOT NULL DEFAULT 0,updated REAL)",
        "INSERT OR IGNORE INTO search_state(id) VALUES(1)",
    ):
        db.execute(sql)
    # 与默认排序的方向完全一致，深页跳转也只遍历窄索引，不读取被跳过的正文。
    db.execute("CREATE INDEX IF NOT EXISTS search_browse_order ON papers(year DESC,paper_id ASC)")
    db.execute("CREATE INDEX IF NOT EXISTS search_venue_dimension ON papers(venue)")
    # 常见词可命中十万条；排序时用题名/年份覆盖索引，避免逐条随机读取宽记录。
    db.execute(
        "CREATE INDEX IF NOT EXISTS search_rank_columns ON papers(paper_id,year,title)"
    )
    columns = {r[1] for r in db.execute("PRAGMA table_info(papers)")}
    if {"cited_by_count", "citation_observed_at"} <= columns:
        db.execute(
            "CREATE INDEX IF NOT EXISTS search_citation_order ON papers("
            "CASE WHEN typeof(cited_by_count)='integer' AND cited_by_count>=0 AND COALESCE(citation_observed_at,'')<>'' THEN cited_by_count END DESC,year DESC,paper_id)"
        )
    # SQL触发器覆盖采集、补全、回收/恢复和直接修订；回滚也会回滚待办。
    for table, key, operations in (
        (
            "papers",
            "paper_id",
            ("INSERT", "UPDATE OF title,authors,abstract", "DELETE"),
        ),
        ("corrections", "paper_id", ("INSERT", "UPDATE", "DELETE")),
    ):
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone():
            continue
        for operation in operations:
            event = operation.split()[0]
            ref = "OLD" if event == "DELETE" else "NEW"
            cleanup = (
                "DELETE FROM search_fts WHERE rowid=(SELECT doc_id FROM search_documents WHERE paper_key=OLD.paper_id); DELETE FROM search_documents WHERE paper_key=OLD.paper_id; "
                if table == "papers" and event == "DELETE"
                else ""
            )
            name = f"search_{table}_{event.lower()}"
            previous = db.execute(
                "SELECT sql FROM sqlite_master WHERE type='trigger' AND name=?", (name,)
            ).fetchone()
            if previous and "WHERE NOT EXISTS" not in previous[0]:
                db.execute("DROP TRIGGER " + name)
            # 外层UPSERT的冲突策略可能覆盖触发器中的OR IGNORE。用不存在条件避免
            # 真的触发唯一键冲突，重复发布和人工修订都不会被待办表打断。
            db.execute(
                f"""CREATE TRIGGER IF NOT EXISTS {name}
                AFTER {operation} ON {table} BEGIN {cleanup}
                INSERT INTO search_dirty(paper_key) SELECT {ref}.{key}
                WHERE NOT EXISTS(SELECT 1 FROM search_dirty WHERE paper_key={ref}.{key}); END"""
            )


def status(db):
    """状态仅用主键/EXISTS，不为每次检索count整个待办队列。"""
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='search_state'"
    ).fetchone():
        return dict(ready=False, state="not_initialized", processed=0)
    row = db.execute("SELECT * FROM search_state WHERE id=1").fetchone()
    pending = bool(db.execute("SELECT 1 FROM search_dirty LIMIT 1").fetchone())
    ready = bool(row and row["seeded"] and not pending)
    return dict(
        ready=ready,
        state=(
            "ready" if ready else "building" if row and not row["seeded"] else "syncing"
        ),
        processed=row["processed"] if row else 0,
        updated=row["updated"] if row else None,
    )


def _text(value):
    return str(value or "").replace("\x01", " ").replace("\x02", " ")


def advance(db, size=100):
    """调用方持有短写事务；每次最多读取和更新size条，可中断且不丢变更。"""
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='search_state'"
    ).fetchone():
        return 0
    state = db.execute("SELECT * FROM search_state WHERE id=1").fetchone()
    if not state["seeded"]:
        ids = db.execute(
            "SELECT paper_id FROM papers WHERE paper_id>? ORDER BY paper_id LIMIT ?",
            (state["cursor"], size),
        ).fetchall()
        db.executemany(
            "INSERT OR IGNORE INTO search_dirty VALUES(?)", [(r[0],) for r in ids]
        )
        db.execute(
            "UPDATE search_state SET cursor=?,seeded=? WHERE id=1",
            (ids[-1][0] if ids else state["cursor"], int(len(ids) < size)),
        )
    ids = [
        r[0]
        for r in db.execute(
            "SELECT paper_key FROM search_dirty ORDER BY paper_key LIMIT ?", (size,)
        )
    ]
    if not ids and state["seeded"]:
        return 0
    table = effective_view(db)
    for key in ids:
        document = db.execute(
            "SELECT doc_id FROM search_documents WHERE paper_key=?", (key,)
        ).fetchone()
        row = db.execute(
            "SELECT title,authors,abstract FROM " + table + " WHERE paper_id=?", (key,)
        ).fetchone()
        if document:
            db.execute("DELETE FROM search_fts WHERE rowid=?", (document[0],))
        if row:
            if not document:
                doc_id = db.execute(
                    "INSERT INTO search_documents(paper_key) VALUES(?)", (key,)
                ).lastrowid
            else:
                doc_id = document[0]
            try:
                authors = json.loads(row["authors"] or "[]")
                authors = (
                    " ".join(authors) if isinstance(authors, list) else str(authors)
                )
            except (TypeError, ValueError):
                authors = row["authors"]
            abstract = clean_abstract(row["abstract"], row["title"]) or ""
            db.execute(
                "INSERT INTO search_fts(rowid,title,authors,abstract) VALUES(?,?,?,?)",
                (doc_id, _text(row["title"]), _text(authors), _text(abstract)),
            )
        elif document:
            db.execute("DELETE FROM search_documents WHERE doc_id=?", (document[0],))
        db.execute("DELETE FROM search_dirty WHERE paper_key=?", (key,))
    db.execute(
        "UPDATE search_state SET processed=processed+?,updated=? WHERE id=1",
        (len(ids), time.time()),
    )
    return len(ids)


def query_expression(query, *, expand=True, include_acronyms=False):
    """Return the bound FTS expression and the controlled terms actually expanded."""
    if not query.tokens or query.doi:
        return None, ()
    if any(not re.search(r"[^\W_]", token, re.UNICODE) for token in query.tokens):
        return None, ()  # 纯标点保留字面检索。
    from .search_terms import equivalents

    def phrase(token):
        return '"' + token.replace('"', '""') + '"'

    parts, expansions = [], []
    allow_expansion = expand and query.field != "author" and '"' not in query.term
    for token in query.tokens:
        literal = phrase(token)
        groups = equivalents(token, include_acronyms=include_acronyms) if allow_expansion else ()
        if groups:
            alternatives = ["(" + " OR ".join(map(phrase, group)) + ")" for group in groups]
            literal = "(" + literal + " OR (" + " AND ".join(alternatives) + "))"
            expansions.append(dict(term=token, alternatives=[list(group) for group in groups]))
        parts.append(literal)
    value = (" OR " if query.match == "any" else " AND ").join(parts)
    field = {"title": "title", "abstract": "abstract", "author": "authors"}.get(query.field)
    return (field + ": (" + value + ")" if field else value), tuple(expansions)


def expression(query):
    """Return only the FTS expression for callers without explanation metadata."""
    return query_expression(query)[0]


def fragments(value):
    """将FTS命中标记转换为文本及范围；前端按文本节点绘制，绝不接受HTML。"""
    text, ranges, start = "", [], None
    for part in re.split(r"([\x01\x02])", value or ""):
        if part == "\x01":
            start = len(text)
        elif part == "\x02":
            if start is not None:
                ranges.append([start, len(text)])
            start = None
        else:
            text += part
    # JSON/JS的下标按UTF-16；返回片段数组，避免非BMP文字的下标差异。
    chunks, cursor = [], 0
    for first, last in ranges:
        if first > cursor:
            chunks.append(dict(text=text[cursor:first], match=False))
        chunks.append(dict(text=text[first:last], match=True))
        cursor = last
    if cursor < len(text):
        chunks.append(dict(text=text[cursor:], match=False))
    return chunks or [dict(text=text, match=False)]


def schedule_rebuild(db):
    """重新排队分批构建，保留旧投影和原始数据；完成前查询明确回退。"""
    initialize(db)
    db.execute("UPDATE search_state SET cursor='',seeded=0,processed=0 WHERE id=1")
    return status(db)


class SearchIndexWorker:
    """独立小批线程，不被采集网络或Spark阻塞；进度和待办均可从SQLite恢复。"""

    def __init__(self, database, stop_event):
        self.database, self.stop_event = database, stop_event
        self.thread = None

    def step(self):
        """只在有待办时申请短写槽；数据回收期间等待，不干扰回收状态。"""
        from .store import connect, write_retry
        from .data_lifecycle import blocked

        with connect(self.database) as db:
            if blocked(db) or status(db)["ready"]:
                return 0
        return write_retry(self.database, advance)

    def start(self):
        """启动一个守护线程；调用方在服务退出时设置共享停止信号并join。"""
        import threading

        self.thread = threading.Thread(
            target=self.loop, name="papertrail-search-index", daemon=True
        )
        self.thread.start()

    def loop(self):
        """小批推进持久待办；空闲或故障时有界等待，错误限制日志频率。"""
        import logging

        last_error = 0
        while not self.stop_event.is_set():
            try:
                worked = self.step()
            except Exception:
                # 请求仍可回退；限制日志频率，不因一次锁竞争使工作器永远退出。
                if time.monotonic() - last_error >= 30:
                    logging.exception("检索索引本批同步未完成，将重试")
                    last_error = time.monotonic()
                worked = 0
            self.stop_event.wait(0.2 if worked else 1)
