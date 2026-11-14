"""Record the public /api/papers response baseline using an isolated database copy."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from http.server import ThreadingHTTPServer
import json
from math import ceil
from pathlib import Path
import random
import sqlite3
from statistics import median
from subprocess import check_output
from threading import Thread
from time import perf_counter
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import ProxyHandler, build_opener

QUERIES = {
    "browse": {},
    "model": {"q": "model"},
    "model-ccf-b": {"q": "model", "ccf": "B"},
    "model-ccf-b-page100": {"q": "model", "ccf": "B", "offset": 990},
    "model-deep-page": {"q": "model", "offset": 12000},
    "model-ccf-b-2026": {"q": "model", "ccf": "B", "year_from": 2026},
    "phrase": {"q": '"knowledge graph" retrieval'},
    "chinese": {"q": "物联网入侵检测"},
    "ccf-unconfirmed": {"q": "quantum error correction", "ccf": "unconfirmed"},
    "cited": {"q": "model", "ccf": "B", "sort": "cited"},
    "doi": {"q": "10.48550/arxiv.1706.03762"},
    "zero": {"q": "noresultpt074abcdefghijk"},
}
PROTOCOL_SEED = 74


def read_request(url, filters):
    """Time HTTP response and consumption; decode and hash outside the timer."""
    start = perf_counter()
    try:
        with build_opener(ProxyHandler({})).open(
            url + "/api/papers?" + urlencode({"limit": 10, **filters}), timeout=30
        ) as response:
            payload = response.read()
        elapsed = round((perf_counter() - start) * 1000, 2)
        data = json.loads(payload)
    except (HTTPError, URLError, TimeoutError) as error:
        return dict(ms=round((perf_counter() - start) * 1000, 2),
                    error=getattr(error, "code", type(error).__name__))
    ordered = [p["paper_id"] for p in data["items"]]
    return dict(
        ms=elapsed, bytes=len(payload), total=data["total"], items=len(ordered),
        order_digest=sha256(json.dumps(ordered).encode()).hexdigest(),
        engine=data.get("engine"),
    )


def block(url, repetitions, workers, expected):
    """Deterministically shuffle the mixed workload and cap simultaneous HTTP requests."""
    inputs = list(QUERIES) * repetitions
    random.Random(PROTOCOL_SEED).shuffle(inputs)
    values = {name: [] for name in QUERIES}
    start = perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for name, value in zip(inputs, pool.map(lambda name: read_request(url, QUERIES[name]), inputs)):
            values[name].append(value)
    seconds = perf_counter() - start
    batches = {}
    for name, samples in values.items():
        good = [x for x in samples if "error" not in x]
        times = sorted(x["ms"] for x in good)
        batches[name] = dict(
            median_ms=round(median(times), 2) if times else None,
            p95_ms=times[ceil(.95 * len(times)) - 1] if times else None,
            errors=len(samples) - len(good),
            total_matches_expected=all(x["total"] == expected[name]["total"] for x in good),
            ordering_matches_expected=all(x["order_digest"] == expected[name]["order_digest"] for x in good),
            samples=samples,
        )
    successes = sum(len(v) - batches[name]["errors"] for name, v in values.items())
    return dict(workers=workers, attempts=len(inputs), repetitions=repetitions,
                seconds=round(seconds, 2), successful_rps=round(successes / seconds, 2),
                queries=batches)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="isolated, consistent clone for embedded server")
    parser.add_argument("output", type=Path)
    parser.add_argument("--url", help="same public endpoint on local candidate, e.g. http://127.0.0.1:8780")
    parser.add_argument("--reference", type=Path, help="require the same frozen query suite and hit counts")
    parser.add_argument("--repetitions", type=int, default=20)
    parser.add_argument("--doi-smoke", action="store_true", help="run the known-hit DOI only")
    args = parser.parse_args()
    if args.doi_smoke:
        # Run separately so the original mixed workload remains reproducible.
        QUERIES.clear()
        QUERIES["doi-known-hit"] = {"q": "10.1145/3539783"}
    if args.repetitions < 1:
        parser.error("repetitions must be positive")
    if not args.database.is_file():
        parser.error("database copy is missing")
    current = args.database.resolve()
    # An embedded handler upgrades schema if needed, so it must never open the live library.
    if current.parent.name == "app" and current.name == "papertrail.db":
        parser.error("use an isolated database copy")
    if args.url:
        target = urlsplit(args.url)
        if (target.scheme != "http" or not target.port or target.netloc != f"127.0.0.1:{target.port}"
            or target.path not in ("", "/") or target.query or target.fragment):
            parser.error("comparison server must be local")

    from papertrail.search_index import status
    from papertrail.server import make_handler

    with sqlite3.connect(current.as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        index = status(db)
        assert index["ready"], "Search index must be caught up for a full-text baseline."
        papers = db.execute("SELECT count(*) FROM search_documents").fetchone()[0]
        years = [list(row) for row in db.execute("SELECT year,count(*) FROM papers GROUP BY year ORDER BY year")]
        # Stable page-order identity fingerprint. The working copy itself is the
        # comparison input, and no article contents or identifiers enter the evidence.
        digest = sha256()
        for row in db.execute("SELECT doc_id,paper_key FROM search_documents ORDER BY doc_id"):
            digest.update(f"{row[0]}:{row[1]}\n".encode())
    server = None
    thread = None
    if args.url:
        url = args.url.rstrip("/")
    else:
        class Handler(make_handler(current)):
            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = "http://127.0.0.1:" + str(server.server_port)
    try:
        warmup = {}
        for name, query in QUERIES.items():
            warmup[name] = read_request(url, query)
            print("first", name, warmup[name].get("total"), warmup[name]["ms"], flush=True)
        if any("error" in row for row in warmup.values()):
            raise RuntimeError("At least one initial request failed.")
        if args.doi_smoke and warmup["doi-known-hit"]["total"] != 1:
            raise RuntimeError("The known DOI did not return one result.")
        if args.reference:
            previous = json.loads(args.reference.read_text())
            if (previous["queries"] != QUERIES
                or previous["snapshot"]["doc_identity_sha256"] != digest.hexdigest()):
                raise ValueError("Reference query suite or document identities differ.")
            expected = previous["first_pass"]
        else:
            expected = warmup
        evidence = dict(
            commit=check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
            snapshot=dict(papers=papers, years=years, doc_identity_sha256=digest.hexdigest(), index=index),
            sqlite=sqlite3.sqlite_version, query_seed=PROTOCOL_SEED, queries=QUERIES,
            first_pass=warmup, runs=[],
        )
        for workers in (1, 5):
            result = block(url, args.repetitions, workers, expected)
            evidence["runs"].append(result)
            args.output.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n")
            print("workers", workers, "successful_rps", result["successful_rps"], flush=True)
            for name, row in result["queries"].items():
                print(name, row["median_ms"], row["p95_ms"], row["errors"], flush=True)
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    main()
