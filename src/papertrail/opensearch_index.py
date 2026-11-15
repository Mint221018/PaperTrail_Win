"""Build and maintain a disposable index of public, effective paper metadata."""

import json
import os
import re
import sqlite3
import string
import uuid
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .admin_store import effective_view
from .data_lifecycle import blocked, require_idle
from .store import connect, write_retry
from .text import clean_abstract

DEFAULT_URL = "http://127.0.0.1:19200"
# The indexed CCF field now includes paper-level DOI evidence. Reject old labels
# until the background worker has verified a replacement index.
SCHEMA = 2
BATCH = 1500
_ASCII_CASE = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)


def venue_key(value):
    """Match SQLite LIKE case behavior for venue filters."""
    return value.translate(_ASCII_CASE)


class OpenSearchError(RuntimeError):
    """The optional backend cannot supply a complete result."""


class NoRedirect(HTTPRedirectHandler):
    """Keep all requests on the configured loopback address."""

    def redirect_request(self, *args, **kwargs):
        return None


class OpenSearch:
    """Local transport. Paper metadata and search text stay on the machine."""

    def __init__(self, url):
        address = urlsplit(url)
        if (address.scheme != "http" or not address.port
                or address.netloc != f"127.0.0.1:{address.port}"
                or address.path not in ("", "/") or address.query or address.fragment):
            raise ValueError("OpenSearch地址须为http://127.0.0.1:端口")
        self.url = url.rstrip("/")
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(self, path, body=None, *, method=None, timeout=60):
        data = body if isinstance(body, bytes) else (
            json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        )
        request = Request(self.url + path, data, method=method, headers={
            "Content-Type": "application/x-ndjson" if isinstance(body, bytes) else "application/json",
        })
        try:
            with self.opener.open(request, timeout=timeout) as response:
                result = json.load(response)
        except (OSError, ValueError) as error:
            raise OpenSearchError("OpenSearch请求失败") from error
        if not isinstance(result, dict):
            raise OpenSearchError("OpenSearch返回格式无效")
        return result


    def exists(self, path):
        """Treat an explicit 404 as absence. Network and authorization errors are retryable."""
        try:
            with self.opener.open(Request(self.url + path, method="HEAD"), timeout=2):
                return True
        except HTTPError as error:
            if error.code == 404:
                return False
            raise OpenSearchError("无法核对OpenSearch索引") from error
        except OSError as error:
            raise OpenSearchError("无法核对OpenSearch索引") from error


def configured():
    """Use the managed local address unless the installation elects SQLite only."""
    if os.environ.get("PAPERTRAIL_OPENSEARCH_ENABLED", "1") == "0":
        return None
    return OpenSearch(os.environ.get("PAPERTRAIL_OPENSEARCH_URL") or DEFAULT_URL)


def initialize(db):
    """Record future changes in the same transaction as the authoritative metadata."""
    db.execute("CREATE TABLE IF NOT EXISTS os_index_state("
               "id INTEGER PRIMARY KEY CHECK(id=1), namespace TEXT NOT NULL,"
               "active TEXT, schema_version INTEGER, epoch INTEGER NOT NULL DEFAULT 0)")
    db.execute("INSERT OR IGNORE INTO os_index_state(id,namespace) VALUES(1,?)", (uuid.uuid4().hex[:16],))
    db.execute("CREATE TABLE IF NOT EXISTS os_index_dirty(paper_id TEXT PRIMARY KEY, revision TEXT NOT NULL)")
    for table in ("papers", "corrections"):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            continue
        for event, ref in (("INSERT", "NEW"), ("UPDATE", "NEW"), ("DELETE", "OLD")):
            columns = (" OF title,authors,abstract,venue,year,topic,cited_by_count,citation_observed_at"
                       if table == "papers" and event == "UPDATE" else "")
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS os_dirty_{table}_{event.lower()}
                AFTER {event}{columns} ON {table} BEGIN
                INSERT INTO os_index_dirty VALUES({ref}.paper_id,hex(randomblob(16)))
                ON CONFLICT(paper_id) DO UPDATE SET revision=excluded.revision;
                END""")
    # A separate trigger also upgrades installations that have the original
    # papers update trigger. DOI-only changes must invalidate the CCF index.
    db.execute("""CREATE TRIGGER IF NOT EXISTS os_dirty_papers_ccf_doi_update
        AFTER UPDATE OF doi ON papers WHEN OLD.doi IS NOT NEW.doi BEGIN
        INSERT INTO os_index_dirty VALUES(NEW.paper_id,hex(randomblob(16)))
        ON CONFLICT(paper_id) DO UPDATE SET revision=excluded.revision;
        END""")


def index_state(db):
    """Return an exact, ready generation only while all pending writes are acknowledged."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='os_index_state'").fetchone():
        return None
    row = db.execute(
        "SELECT active,epoch FROM os_index_state WHERE id=1 AND schema_version=? "
        "AND active IS NOT NULL AND NOT EXISTS(SELECT 1 FROM os_index_dirty)", (SCHEMA,),
    ).fetchone()
    return tuple(row) if row else None


def current_state(database):
    """Use a fresh SQLite read to reject a response spanning an index refresh."""
    path = Path(database).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(path, uri=True, timeout=0.25)) as db:
        return index_state(db)


def mapping():
    keywords = ("paper_id", "title_exact", "topic", "ccf", "venue", "venue_key")
    return {
        "settings": {
            "number_of_shards": 1, "number_of_replicas": 0, "refresh_interval": "-1",
            "analysis": {
                "tokenizer": {"paper_terms": {"type": "pattern", "pattern": r"[^\p{L}\p{N}+#]+"}},
                "analyzer": {"paper_text": {"tokenizer": "paper_terms", "filter": ["lowercase", "asciifolding"]}},
            },
        },
        "mappings": {"dynamic": "strict", "properties": {
            **{name: {"type": "keyword", "ignore_above": 8191} for name in keywords},
            **{name: {"type": "text", "analyzer": "paper_text"} for name in ("title", "authors", "abstract", "venue_text")},
            "title_suggest": {"type": "search_as_you_type", "analyzer": "paper_text"},
            "venue_suggest": {"type": "search_as_you_type", "analyzer": "paper_text"},
            "year": {"type": "integer"}, "cited": {"type": "long"},
        }},
    }


def books(db, ids):
    return {row["paper_id"]: dict(row) for row in db.execute(
        "SELECT * FROM " + effective_view(db) + " WHERE paper_id IN (SELECT value FROM json_each(?))",
        (json.dumps(ids),),
    )}


def document(row, service):
    """Project effective values with the same abstract cleaning and CCF rules as SQLite."""
    from .search_index import _text

    try:
        authors = json.loads(row["authors"] or "[]")
        authors = " ".join(authors) if isinstance(authors, list) else str(authors)
    except (TypeError, ValueError):
        authors = row["authors"]
    title = _text(row["title"])
    venue = _text(row["venue"])
    cited = row.get("cited_by_count")
    return dict(
        paper_id=row["paper_id"], title=title, title_exact=title.lower(), title_suggest=title,
        abstract=_text(clean_abstract(row["abstract"], row["title"])), authors=_text(authors),
        venue=venue, venue_key=venue_key(venue), venue_text=venue, venue_suggest=venue,
        year=row["year"] if type(row["year"]) is int else None,
        topic=row["topic"] or "__missing__",
        ccf=service.ccf(row["venue"], row.get("doi"))["rank"] or "unconfirmed",
        cited=cited if type(cited) is int and cited >= 0 and row.get("citation_observed_at") else None,
    )


def bulk(node, target, pairs, service, *, via_alias=False):
    """A retry replaces the same ID. A missing delete is already satisfied."""
    lines = []
    for identity, row in pairs:
        action = "index" if row else "delete"
        lines.append(json.dumps({action: {"_id": identity}}))
        if row:
            lines.append(json.dumps(document(row, service), ensure_ascii=False))
    path = f"/{target}/_bulk" + ("?require_alias=true" if via_alias else "")
    response = node.request(path, ("\n".join(lines) + "\n").encode())
    items = response.get("items", [])
    if len(items) != len(pairs) or any(
        not (value["status"] in (200, 201)
             or kind == "delete" and value["status"] == 404 and value.get("result") == "not_found")
        for entry in items for kind, value in entry.items()
    ):
        raise OpenSearchError("OpenSearch批量写入有失败项，待办保留")


def refresh(node, target):
    result = node.request(f"/{target}/_refresh", {}, method="POST")
    if result.get("_shards", {}).get("failed", 1):
        raise OpenSearchError("OpenSearch刷新不完整，待办保留")


def _ack(db, target, pending):
    require_idle(db)
    if db.execute("SELECT active FROM os_index_state WHERE id=1").fetchone()[0] != target:
        return
    db.executemany("DELETE FROM os_index_dirty WHERE paper_id=? AND revision=?", pending)
    db.execute("UPDATE os_index_state SET epoch=epoch+1 WHERE id=1")


def sync_batch(database, node, *, batch_size=BATCH):
    """Send one frozen batch. Clear only revisions acknowledged after refresh."""
    from .search import PaperSearchService

    with connect(database) as db:
        db.execute("BEGIN")
        if blocked(db) or not db.execute("SELECT 1 FROM sqlite_master WHERE name='os_index_state'").fetchone():
            return 0
        state = db.execute("SELECT active,schema_version FROM os_index_state WHERE id=1").fetchone()
        if not state or not state["active"] or state["schema_version"] != SCHEMA:
            return 0
        target = state["active"]
        pending = [tuple(row) for row in db.execute(
            "SELECT paper_id,revision FROM os_index_dirty ORDER BY paper_id LIMIT ?", (batch_size,)
        )]
        if not pending:
            return 0
        rows = books(db, [key for key, _ in pending])
    # Old generations may predate the write alias. Add it to the existing
    # concrete index before sending the batch. require_alias prevents OpenSearch
    # from silently creating a partial index after the index or volume is lost.
    alias = target + "-write"
    if not node.exists(f"/{target}/_alias/{alias}"):
        node.request(f"/{target}/_alias/{alias}", {}, method="PUT", timeout=5)
    bulk(node, alias, [(key, rows.get(key)) for key, _ in pending], PaperSearchService(), via_alias=True)
    refresh(node, target)
    write_retry(database, lambda db: _ack(db, target, pending))
    return len(pending)


def lock_path(database):
    return Path(database).resolve().with_suffix(".opensearch.lock")


def rebuild(database, node, *, progress=None, only_if_missing=False, stop_event=None):
    """Build and activate a snapshot, or reuse the current generation if requested."""
    def check_running():
        if stop_event is not None and stop_event.is_set():
            raise InterruptedError("OpenSearch索引构建已停止")

    from .ingest.pilot import exclusive_run
    from .search import PaperSearchService

    service = PaperSearchService()

    def prepare(db):
        require_idle(db)
        initialize(db)
        row = db.execute("SELECT namespace,active FROM os_index_state WHERE id=1").fetchone()
        return tuple(row)

    with exclusive_run(lock_path(database)):
        check_running()
        if only_if_missing:
            # Do not take a SQLite write slot just to verify a reusable index.
            with connect(database) as db:
                require_idle(db)
                active = db.execute(
                    "SELECT active FROM os_index_state WHERE id=1 AND schema_version=?", (SCHEMA,),
                ).fetchone()
            if active and active[0] and node.exists(f"/{active[0]}"):
                return None
        namespace, old = write_retry(database, prepare)
        name = f"papertrail-{namespace}-{uuid.uuid4().hex[:12]}"
        alias = f"papertrail-{namespace}-read"
        specification = mapping()
        specification["aliases"] = {name + "-write": {}}
        count, after = 0, ""
        try:
            node.request(f"/{name}", specification, method="PUT")
            with connect(database) as db:
                db.execute("BEGIN")
                require_idle(db)
                view = effective_view(db)
                # The snapshot stays fixed throughout indexing. All pending
                # identities are replayed after activation to catch later writes.
                while True:
                    check_running()
                    rows = db.execute(
                        f"SELECT * FROM {view} WHERE paper_id>? ORDER BY paper_id LIMIT ?",
                        (after, BATCH),
                    ).fetchall()
                    if not rows:
                        break
                    bulk(node, name, [(row["paper_id"], dict(row)) for row in rows], service)
                    after = rows[-1]["paper_id"]
                    count += len(rows)
                    if progress and count % 75000 == 0:
                        progress(count)
            check_running()
            refresh(node, name)
            if node.request(f"/{name}/_count")["count"] != count:
                raise OpenSearchError("新索引书目数量与冻结输入不同")
            # An alias is convenient for inspection. Readers also pin the
            # concrete generation stored in SQLite, so alias swaps cannot mix results.
            node.request("/_aliases", {"actions": [
                {"remove": {"index": f"papertrail-{namespace}-*", "alias": alias, "must_exist": False}},
                {"add": {"index": name, "alias": alias}},
            ]})

            def activate(db):
                require_idle(db)
                db.execute("UPDATE os_index_state SET active=?,schema_version=?,epoch=epoch+1 WHERE id=1",
                           (name, SCHEMA))
            check_running()
            write_retry(database, activate)
        except BaseException:
            try:
                node.request(f"/{name}", method="DELETE", timeout=3)
            except OpenSearchError:
                pass
            raise
        # The background worker drains pending revisions in its normal
        # batches so shutdown can stop between operations.
        if stop_event is None:
            while sync_batch(database, node):
                pass
        if old and old != name and re.fullmatch(f"papertrail-{namespace}-[a-f0-9]{{12}}", old):
            try:
                node.request(f"/{old}", method="DELETE")
            except OpenSearchError:
                pass  # The active index was verified; an obsolete generation is harmless.
        return dict(index=name, alias=alias, papers=count)
