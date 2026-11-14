"""Translate the existing PaperTrail query and hydrate hits from SQLite."""

from html import unescape
import sqlite3

from .opensearch_index import OpenSearchError, books, current_state, index_state, venue_key

RESULT_WINDOW = 10000
HIGHLIGHT_START, HIGHLIGHT_END = "<mark>", "</mark>"
FIELDS = {"all": ["title^8", "authors^3", "abstract"], "title": ["title^8"],
          "abstract": ["abstract"], "author": ["authors^3"]}


def query_body(query, filters, expansions, include_facets):
    """Share parsed phrases, field restrictions and Chinese concept groups with FTS."""
    fields = FIELDS[query.field]

    def phrase(text):
        return {"multi_match": {"query": text, "type": "phrase", "fields": fields}}

    expansions_by_term = {item["term"]: item["alternatives"] for item in expansions}
    clauses = []
    for token in query.tokens:
        original = phrase(token)
        groups = expansions_by_term.get(token)
        if groups:
            aliases = [{"bool": {"should": [phrase(word) for word in group], "minimum_should_match": 1}}
                       for group in groups]
            original = {"bool": {"should": [original, {"bool": {"must": aliases}}],
                                 "minimum_should_match": 1}}
        clauses.append(original)
    exact = [{"term": {key: filters[key]}} for key in ("ccf", "topic") if filters.get(key)]
    years = {key: value for key, value in (("gte", query.year_from), ("lte", query.year_to))
             if value is not None}
    if years:
        exact.append({"range": {"year": years}})
    if filters.get("venue"):
        venue = str(filters["venue"]).strip()[:200]
        escaped = venue_key(venue).replace("\\", "\\\\").replace("*", "\\*").replace("?", "\\?")
        exact.append({"wildcard": {"venue_key": {"value": "*" + escaped + "*"}}})
    condition = {"filter": exact}
    if query.match == "any" and clauses:
        condition.update(should=clauses, minimum_should_match=1)
    else:
        condition["must"] = clauses
    search = {"bool": condition}
    sort = []
    if query.sort == "relevance" and query.tokens:
        search = {"function_score": {"query": search, "functions": [{
            "filter": {"term": {"title_exact": " ".join(query.tokens)}}, "weight": 1000,
        }], "boost_mode": "sum"}}
        sort.append({"_score": "desc"})
    elif query.sort == "cited":
        sort.append({"cited": {"order": "desc", "missing": "_last"}})
    body = {
        "query": search, "sort": [*sort, {"year": {"order": "desc", "missing": "_last"}}, {"paper_id": "asc"}],
        "from": query.offset, "size": query.limit, "track_total_hits": True, "_source": False,
        "timeout": "1600ms",
    }
    if query.tokens:
        body["highlight"] = {
            # The unified highlighter can trim a leading control-character
            # marker. Escape document text so visible tags are unambiguous.
            "encoder": "html", "pre_tags": [HIGHLIGHT_START], "post_tags": [HIGHLIGHT_END],
            "fields": {"title": {"number_of_fragments": 0}, "authors": {"number_of_fragments": 0},
                       "abstract": {"fragment_size": 160, "number_of_fragments": 1}},
        }
    if include_facets:
        body["aggs"] = {
            key: {"terms": {"field": key, "size": limit}}
            for key, limit in (("year", 128), ("topic", 12), ("ccf", 4))
        }
    return body


def hits(response):
    """Never treat partial counts or shards as an authoritative empty result."""
    if response.get("timed_out") or response["_shards"]["failed"]:
        raise OpenSearchError("OpenSearch返回不完整")
    data = response["hits"]
    if data["total"]["relation"] != "eq":
        raise OpenSearchError("OpenSearch总数不精确")
    return data


def page(db, node, database, query, filters, expansions, include_facets, *, text_indexable):
    """Return a complete page or the reason for executing it entirely in SQLite."""
    if query.doi or query.field == "doi":
        return None, "doi"
    if query.offset + query.limit > RESULT_WINDOW:
        return None, "deep_page"
    # Keep the same ranking after a fallback within a pagination sequence.
    if filters.get("page_backend") == "sqlite":
        return None, "continue_sqlite"
    if ((query.term and not text_indexable)
            or any(ord(char) < 32 for char in str(filters.get("venue", "")))):
        return None, "literal"
    state = index_state(db)
    if not state:
        return None, "index_pending"
    try:
        raw = node.request(f"/{state[0]}/_search", query_body(query, filters, expansions, include_facets),
                           timeout=2)
        found = hits(raw)
        ids = [item["_id"] for item in found["hits"]]
        rows = books(db, ids)
        if len(rows) != len(ids) or current_state(database) != state:
            return None, "index_pending"
        for item in found["hits"]:
            row = rows[item["_id"]]
            for dest, field in (("_title", "title"), ("_authors", "authors"), ("_excerpt", "abstract")):
                fragments = item.get("highlight", {}).get(field, [])
                # Convert only synthetic tags before decoding escaped field
                # text. The shared parser and UI continue to render text nodes.
                row[dest] = (
                    unescape(fragments[0].replace(HIGHLIGHT_START, "\x01").replace(HIGHLIGHT_END, "\x02"))
                    if fragments else None
                )
        facets = {
            key: [{"value": bucket["key"], "count": bucket["doc_count"]} for bucket in data["buckets"]]
            for key, data in raw.get("aggregations", {}).items()
            if key in ("year", "topic", "ccf") and data.get("doc_count_error_upper_bound") == 0
        }
        return (found["total"]["value"], [rows[key] for key in ids], facets), None
    except (OpenSearchError, sqlite3.Error, KeyError, TypeError, ValueError):
        return None, "unavailable"
