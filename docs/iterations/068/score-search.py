"""Score reviewed top-five pools, retaining only aggregate and query-level metrics."""

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import median


def percentile95(values):
    return sorted(values)[math.ceil(.95 * len(values)) - 1]


def score(folder, judgments, digests):
    ranking = json.loads((folder / "rankings.json").read_text())
    pools = json.loads((folder / "review-pool.json").read_text())
    graded = {}
    for query in pools:
        key = str(query["number"])
        ids = [paper["paper_id"] for paper in query["papers"]]
        if sha256("\n".join(ids).encode()).hexdigest() != digests[key]:
            raise ValueError(f"查询{key}的评阅池已变化，需重新评分")
        grades = judgments[key]
        graded[query["number"]] = {
            paper["paper_id"]: grade
            for paper, grade in zip(query["papers"], grades, strict=True)
        }
    methods = list(ranking["queries"][0]["results"])
    measures = []
    for row in ranking["queries"]:
        scores = graded.get(row["number"])
        result = {}
        for method, values in row["results"].items():
            result[method] = {k: values[k] for k in ("total", "median_ms")}
            if scores is not None:
                relevant = [scores[identity] == 2 for identity in values["top"][:5]]
                result[method]["direct_at_5"] = sum(relevant)
                result[method]["first_direct"] = next(
                    (i for i, item in enumerate(relevant, 1) if item), 0
                )
        measures.append({
            **{k: row[k] for k in ("number", "kind", "query", "field")},
            "control_top10_equal": (
                len({tuple(v["top"]) for v in row["results"].values()}) == 1
                if scores is None else None
            ),
            "results": result,
        })
    summary = {}
    for method in methods:
        samples = [
            t for q in ranking["queries"] for t in q["results"][method]["samples_ms"]
        ]
        summary[method] = dict(
            median_ms=round(median(samples), 3), p95_ms=percentile95(samples),
            cohorts={},
        )
        for cohort in ("zh", "abbr"):
            rows = [row["results"][method] for row in measures if row["kind"] == cohort]
            if rows:
                direct = sum(row["direct_at_5"] for row in rows)
                summary[method]["cohorts"][cohort] = dict(
                    queries=len(rows), direct_at_5=direct, slots=5 * len(rows),
                    mrr_at_5=round(sum(1 / r["first_direct"] for r in rows if r["first_direct"]) / len(rows), 3),
                    nonempty=sum(row["total"] > 0 for row in rows),
                )
    return dict(
        papers=ranking["papers"], repetitions=ranking["repetitions"],
        judgments=sum(map(len, graded.values())), methods=summary, queries=measures,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first_pool", type=Path)
    parser.add_argument("second_pool", type=Path)
    parser.add_argument("judgments", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    judgments = json.loads(args.judgments.read_text())
    report = {
        "development": score(
            args.first_pool, judgments["development"], judgments["ordered_pool_sha256"]["development"],
        ),
        "followup": score(
            args.second_pool, judgments["followup"], judgments["ordered_pool_sha256"]["followup"],
        ),
        "review": "model-assisted; method-hidden pool; 0 unrelated, 1 adjacent, 2 directly relevant",
    }
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n")
