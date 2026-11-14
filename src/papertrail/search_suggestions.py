"""Bounded title and venue suggestions from public metadata."""

import re
import sqlite3

from .opensearch_index import OpenSearchError, books, current_state, index_state
from .search_index import status
from .search_query import pattern


def suggestions(db, node, database, value, kind):
    """Complete only public titles or venues. A suggestion never replaces a submitted query."""
    if kind not in ("title", "venue"):
        raise ValueError("联想仅支持论文题名和发表场所")
    value = value.strip()[:120]
    if len(value) < 2 or not re.search(r"[^\W_]", value) or value.lower().startswith(("10.", "http", "doi:")):
        return {"items": []}
    state = index_state(db) if node else None
    if state:
        try:
            field = kind + "_suggest"
            result = node.request(f"/{state[0]}/_search", {
                "query": {"multi_match": {"query": value, "type": "bool_prefix",
                            "fields": [field, field + "._2gram", field + "._3gram"],
                            "operator": "and"}},
                "_source": False, "size": 32, "track_total_hits": False, "timeout": "450ms",
            }, timeout=0.65)
            ids = [hit["_id"] for hit in result["hits"]["hits"]]
            rows = books(db, ids)
            if (not result.get("timed_out") and not result["_shards"]["failed"]
                and len(rows) == len(ids) and current_state(database) == state):
                return {"items": list(dict.fromkeys(rows[key][kind] for key in ids
                                                    if rows[key][kind]))[:6]}
        except (OpenSearchError, sqlite3.Error, KeyError, TypeError, ValueError):
            pass
    # SQLite title suggestions use its existing inverted index. Venue selection
    # uses the narrow venue dimension to avoid loading abstracts on every input.
    if kind == "venue":
        from .admin_store import effective_view

        rows = db.execute(
            "SELECT DISTINCT venue FROM " + effective_view(db)
            + " WHERE venue LIKE ? ESCAPE '!' ORDER BY venue LIMIT 6", (pattern(value),),
        )
    elif status(db)["ready"]:
        prefix = 'title : "' + value.replace('"', '""') + '"*'
        rows = db.execute(
            "SELECT DISTINCT title FROM (SELECT title FROM search_fts WHERE search_fts MATCH ? LIMIT 32) LIMIT 6",
            (prefix,),
        )
    else:
        return {"items": []}
    return {"items": [row[0] for row in rows if row[0]]}
