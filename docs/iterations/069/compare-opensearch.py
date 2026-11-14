"""Compare the production SQLite search with a local OpenSearch keyword prototype."""

import argparse
from collections import Counter
from hashlib import sha256
from itertools import islice
import json
from math import ceil
from pathlib import Path
import sqlite3
from statistics import median
from time import perf_counter
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from papertrail.admin_store import effective_view
from papertrail.hotspot_labels import labels
from papertrail.publication_dates import annotate
from papertrail.search import PaperSearchService
from papertrail.search_index import query_expression, status
from papertrail.search_query import SearchQuery

INDEX = "papertrail-bench-069"
BATCH = 1500
QUERIES = (
    ("model", {"q": "model"}),
    ("model-ccf-b", {"q": "model", "ccf": "B"}),
    ("model-ccf-b-page-100", {"q": "model", "ccf": "B", "offset": 990}),
    ("model-ccf-b-empty-page", {"q": "model", "ccf": "B", "offset": 3570}),
    ("model-ccf-b-2026", {"q": "model", "ccf": "B", "year_from": 2026}),
    ("model-ccf-b-cited", {"q": "model", "ccf": "B", "sort": "cited"}),
    ("model-deep-page", {"q": "model", "offset": 12000}),
    ("topic-phrase", {"q": '"knowledge graph" retrieval'}),
    ("chinese", {"q": "物联网入侵检测"}),
    ("ccf-unconfirmed", {"q": "quantum error correction", "ccf": "unconfirmed"}),
    ("zero", {"q": "noresultpt069abcdefghijk"}),
)


class LocalSearch:
    def __init__(self, url):
        address = urlsplit(url)
        if address.scheme != "http" or address.hostname != "127.0.0.1" or address.path:
            raise ValueError("Use an isolated OpenSearch node at http://127.0.0.1:PORT")
        self.url = url
        self.opener = build_opener(ProxyHandler({}))

    def request(self, path, data=None, method=None):
        body = data if isinstance(data, bytes) else (
            json.dumps(data, ensure_ascii=False).encode() if data is not None else None
        )
        request = Request(self.url + path, body, method=method, headers={
            "Content-Type": "application/x-ndjson" if isinstance(data, bytes) else "application/json"
        })
        with self.opener.open(request, timeout=60) as response:
            return json.load(response)


def documents(db):
    """Use the exact cleaned text already served by SQLite and the same effective filters."""
    table = effective_view(db)
    return db.execute(
        "SELECT d.paper_key AS paper_id,f.title,f.authors,f.abstract,p.venue,p.year,"
        "p.topic,p.cited_by_count,p.citation_observed_at FROM search_fts f "
        "JOIN search_documents d ON d.doc_id=f.rowid "
        "JOIN " + table + " p ON p.paper_id=d.paper_key ORDER BY f.rowid"
    )


def populate(node, db, service):
    start = perf_counter()
    node.request("/" + INDEX, {
        "settings": {"number_of_shards": 1, "number_of_replicas": 0, "refresh_interval": "-1",
                     "analysis": {"tokenizer": {"paper_terms": {
                         "type": "pattern", "pattern": "[^\\p{L}\\p{N}+#]+"
                     }}, "analyzer": {"paper_text": {
                         "tokenizer": "paper_terms", "filter": ["lowercase", "asciifolding"]
                     }}}},
        "mappings": {"dynamic": "strict", "properties": {
            **{name: {"type": "text", "analyzer": "paper_text"} for name in ("title", "authors", "abstract")},
            **{name: {"type": "keyword"} for name in ("paper_id", "title_exact", "ccf", "topic")},
            "year": {"type": "integer"}, "cited": {"type": "long"},
        }},
    }, method="PUT")
    grades, counts, digest = {}, Counter(), sha256()
    rows = documents(db)
    while batch := list(islice(rows, BATCH)):
        lines = []
        for row in batch:
            venue = row["venue"]
            if venue not in grades:
                grades[venue] = service.ccf(venue)["rank"] or "unconfirmed"
            cited = row["cited_by_count"]
            paper = dict(
                paper_id=row["paper_id"], title=row["title"], authors=row["authors"],
                abstract=row["abstract"], title_exact=row["title"].lower() if row["title"] else "",
                year=row["year"], topic=row["topic"], ccf=grades[venue],
                cited=cited if type(cited) is int and cited >= 0 and row["citation_observed_at"] else None,
            )
            counts[paper["ccf"]] += 1
            lines.extend((
                json.dumps({"index": {"_id": paper["paper_id"]}}),
                json.dumps(paper, ensure_ascii=False),
            ))
        payload = ("\n".join(lines) + "\n").encode()
        digest.update(payload)
        result = node.request("/" + INDEX + "/_bulk", payload)
        if result["errors"]:
            errors = Counter(x["index"]["status"] for x in result["items"] if "error" in x["index"])
            raise RuntimeError(f"Bulk indexing failed: {errors}")
        if counts.total() % 75000 == 0:
            print("indexed", counts.total(), flush=True)
    node.request("/" + INDEX + "/_refresh", {}, method="POST")
    actual = node.request("/" + INDEX + "/_count")["count"]
    assert actual == counts.total()
    return dict(count=actual, grades=counts, bulk_sha256=digest.hexdigest(), seconds=round(perf_counter()-start, 2))


def search_dsl(filters):
    query = SearchQuery.parse({"limit": 10, **filters})
    _, expanded = query_expression(query)
    equivalents = {row["term"]: row["alternatives"] for row in expanded}
    fields = {"all": ["title^8", "authors^3", "abstract"], "title": ["title^8"],
              "author": ["authors^3"], "abstract": ["abstract"]}[query.field]

    def phrase(text):
        return {"multi_match": {"query": text, "type": "phrase", "fields": fields}}

    clauses = []
    for token in query.tokens:
        clause = phrase(token)
        if token in equivalents:
            groups = [{"bool": {"should": [phrase(word) for word in group], "minimum_should_match": 1}}
                      for group in equivalents[token]]
            clause = {"bool": {"should": [clause, {"bool": {"must": groups}}], "minimum_should_match": 1}}
        clauses.append(clause)
    condition = {"must": clauses} if query.match == "all" else {"should": clauses, "minimum_should_match": 1}
    condition["filter"] = []
    for field in ("ccf", "topic"):
        if filters.get(field):
            condition["filter"].append({"term": {field: filters[field]}})
    years = {}
    for key, op in (("year_from", "gte"), ("year_to", "lte")):
        if filters.get(key):
            years[op] = int(filters[key])
    if years:
        condition["filter"].append({"range": {"year": years}})
    # Scriptless exact-title priority, followed by score, date and identity.
    ordering = {
        "cited": [{"cited": {"order": "desc", "missing": "_last"}}],
        "relevance": [{"_score": "desc"}],
        "newest": [],
    }[query.sort]
    order = [{"year": {"order": "desc", "missing": "_last"}}, {"paper_id": "asc"}]
    search = {"bool": condition}
    if query.sort == "relevance":
        search = {"function_score": {"query": search, "functions": [{
            "filter": {"term": {"title_exact": " ".join(query.tokens)}}, "weight": 1000
        }], "boost_mode": "sum"}}
    return {"query": search, "track_total_hits": True, "from": query.offset, "size": query.limit,
            "sort": [*ordering, *order], "_source": False,
            "highlight": {"fields": {"title": {}, "authors": {}, "abstract": {"fragment_size": 160}}}}


def search(node, db, service, filters, *, hydrate=True):
    raw = node.request("/" + INDEX + "/_search", search_dsl(filters))
    if raw["timed_out"] or raw["_shards"]["failed"]:
        raise RuntimeError("Partial OpenSearch response")
    hits = raw["hits"]
    assert hits["total"]["relation"] == "eq"
    ids = [item["_id"] for item in hits["hits"]]
    if hydrate:
        books = db.execute(
            "SELECT * FROM " + effective_view(db) + " WHERE paper_id IN (SELECT value FROM json_each(?))",
            (json.dumps(ids),),
        ).fetchall()
        assert len(books) == len(ids)
        hot = labels(db, ids)
        for book in books:
            service.enrich_paper(annotate(db, dict(book)), hot=hot[book["paper_id"]])
        service.facets(db)
        from papertrail.search_repository import PaperSearchRepository
        PaperSearchRepository(db).years()
    return hits["total"]["value"], ids, raw["took"]


def compare(node, db, service, repeats):
    report = {}
    for name, filters in QUERIES:
        record = {}
        for backend in ("sqlite", "opensearch"):
            if backend == "opensearch" and filters.get("offset", 0) + 10 > 10000:
                record[backend] = {"supported": False, "reason": "default result window 10000"}
                continue
            record[backend] = {"supported": True, "times": [], "took": []}
        previous = {}
        for index in range(repeats + 1):
            for backend in (("sqlite", "opensearch") if index % 2 == 0 else ("opensearch", "sqlite")):
                entry = record[backend]
                if not entry["supported"]:
                    continue
                start = perf_counter()
                if backend == "sqlite":
                    page = service.search(db, {"limit": 10, **filters})
                    total, ids, took = page["total"], [p["paper_id"] for p in page["items"]], None
                else:
                    total, ids, took = search(node, db, service, filters)
                elapsed = round((perf_counter()-start)*1000, 2)
                if index == 0:
                    previous[backend] = ids
                    entry.update(first_ms=elapsed, total=total, count=len(ids))
                else:
                    entry["times"].append(elapsed)
                    if took is not None:
                        entry["took"].append(took)
                assert total == entry["total"] and ids == previous[backend]
        for entry in record.values():
            if entry["supported"]:
                entry.update(median_ms=median(entry["times"]),
                             p95_ms=sorted(entry["times"])[ceil(.95 * repeats)-1])
        if "opensearch" in previous:
            record["shared_results"] = len(set(previous["sqlite"]) & set(previous["opensearch"]))
        report[name] = record
        print(name, {name: row.get("median_ms") for name,row in record.items() if isinstance(row,dict)}, flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("url")
    parser.add_argument("output", type=Path)
    parser.add_argument("--repeats", type=int, default=12)
    parser.add_argument("--reuse-index", action="store_true")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    source = args.database.resolve()
    wal = source.with_name(source.name + "-wal")
    if wal.exists() and wal.stat().st_size:
        parser.error("Use a quiescent database with no pending WAL writes")
    node = LocalSearch(args.url)
    with sqlite3.connect(source.as_uri() + "?mode=ro&immutable=1", uri=True) as db:
        db.row_factory = sqlite3.Row
        assert status(db)["ready"]
        service = PaperSearchService()
        version = node.request("/")["version"]
        indexed = (
            json.loads(args.output.read_text())["indexed"]
            if args.reuse_index else populate(node, db, service)
        )
        assert indexed["count"] == node.request("/" + INDEX + "/_count")["count"]
        assert indexed["count"] == db.execute("SELECT count(*) FROM search_documents").fetchone()[0]
        args.output.write_text(json.dumps(dict(
            version=version["number"], sqlite_version=sqlite3.sqlite_version,
            indexed=indexed,
        ), ensure_ascii=False, indent=2)+"\n")
        report = compare(node, db, service, args.repeats)
        stats = node.request("/" + INDEX + "/_stats/store")
        output = dict(version=version["number"], sqlite_version=sqlite3.sqlite_version,
                      indexed=indexed, index_bytes=stats["_all"]["primaries"]["store"]["size_in_bytes"],
                      repeats=args.repeats, queries=report)
        args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2)+"\n")


if __name__ == "__main__":
    main()
