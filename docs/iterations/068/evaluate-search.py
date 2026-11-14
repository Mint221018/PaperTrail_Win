"""Compare query expressions against a quiet, read-only copy of the live FTS projection."""

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import sqlite3
from statistics import median
from time import perf_counter

from papertrail.search_index import query_expression, status
from papertrail.search_query import SearchQuery
from papertrail.search_repository import PaperSearchRepository

QUERIES = (
    ("zh", "检索增强生成", "all"),
    ("zh", "物联网入侵检测", "all"),
    ("zh", "联邦学习 差分隐私", "all"),
    ("zh", "量子纠错", "all"),
    ("zh", "实体对齐 知识图谱", "all"),
    ("zh", "数据流 概念漂移", "all"),
    ("abbr", "GNN molecular", "all"),
    ("abbr", "OCR handwritten", "all"),
    ("abbr", "RAG hallucination", "all"),
    ("abbr", "IoT intrusion detection", "all"),
    ("control", "graph neural network retrieval", "all"),
    ("control", "distributed systems", "all"),
    ("control", '"knowledge graph" retrieval', "all"),
    ("control", '"图神经网络"', "title"),
    ("control", "C++", "title"),
    ("control", "graph OR nonexistent", "all"),
    ("control", "聯合資料語料", "all"),
    ("control", "llm", "author"),
)
HOLDOUT = (
    ("zh", "时间序列预测", "all"),
    ("zh", "云计算资源调度", "all"),
    ("zh", "文档检索", "all"),
    ("zh", "自然语言处理", "title"),
    ("zh", "图神经网络 molecular", "all"),
    ("control", "graph retrieval", "abstract"),
    ("control", "图神经网络 未收录词元", "all"),
)
METHODS = {"baseline": (False, False), "chinese": (True, False), "bilingual": (True, True)}


def run(database, directory, repetitions, queries=QUERIES):
    """Save raw ranks separately from a method-blind top-five candidate pool."""
    wal = database.with_name(database.name + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise ValueError("需要无待合并WAL的静止数据库或副本")
    rows, pools = [], []
    with sqlite3.connect(database.as_uri() + "?mode=ro&immutable=1", uri=True) as db:
        db.row_factory = sqlite3.Row
        assert status(db)["ready"], "检索索引尚未同步"
        count = db.execute("SELECT count(*) FROM search_documents").fetchone()[0]
        repository = PaperSearchRepository(db)
        for number, (kind, text, field) in enumerate(queries, 1):
            query = SearchQuery.parse(dict(q=text, field=field, limit=10))
            where, args = query.conditions(include_text=False)
            results, candidates = {}, {}
            # Run each expression once before measurement. The warm benchmark
            # reflects serving behavior and alternates which method runs first.
            for method, (expand, acronyms) in METHODS.items():
                expression, _ = query_expression(query, expand=expand, include_acronyms=acronyms)
                results[method] = dict(expression=expression, samples_ms=[])
                repository.indexed_page(query, where, args, expression)
            for repeat in range(repetitions):
                order = list(METHODS)
                for method in order[repeat % len(order):] + order[:repeat % len(order)]:
                    record = results[method]
                    start = perf_counter()
                    total, page = repository.indexed_page(query, where, args, record["expression"])
                    record["samples_ms"].append(round(1000 * (perf_counter() - start), 3))
                    record.update(total=total, top=[p["paper_id"] for p in page])
                    for paper in page[:5]:
                        candidates[paper["paper_id"]] = {
                            "paper_id": paper["paper_id"], "title": paper["title"],
                            "abstract": (paper["abstract"] or "")[:500],
                        }
            for result in results.values():
                result["median_ms"] = round(median(result["samples_ms"]), 3)
            rows.append(dict(number=number, kind=kind, query=text, field=field, results=results))
            if kind != "control":
                pool = sorted(candidates.values(), key=lambda p: sha256(
                    f'{number}:{p["paper_id"]}'.encode()
                ).digest())
                pools.append(dict(number=number, query=text, papers=[
                    dict(blind_id=index, **paper) for index, paper in enumerate(pool, 1)
                ]))
    def dump(name, value):
        (directory / name).write_text(json.dumps(value, ensure_ascii=False, indent=2)+"\n")
    dump("rankings.json", dict(papers=count, repetitions=repetitions, queries=rows))
    dump("review-pool.json", pools)
    for method in METHODS:
        times = sorted(t for row in rows for t in row["results"][method]["samples_ms"])
        print(method, count, "median_ms", round(median(times), 2),
              "p95_ms", times[math.ceil(.95*len(times))-1], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--holdout", action="store_true")
    args = parser.parse_args()
    if args.repetitions < 1:
        parser.error("--repetitions must be positive")
    args.output.mkdir(parents=True, exist_ok=True)
    run(args.database.resolve(), args.output, args.repetitions, HOLDOUT if args.holdout else QUERIES)
