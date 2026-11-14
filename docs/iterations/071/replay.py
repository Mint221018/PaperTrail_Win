"""Replay archived and current PaperTrail algorithms on one read-only database."""
import argparse
from datetime import date
from hashlib import sha256
from importlib import import_module
import json
from math import ceil
from pathlib import Path
import sqlite3
from statistics import median
from subprocess import check_output
from time import perf_counter
from types import ModuleType
from unittest.mock import patch

from papertrail import hotspot_labels
from papertrail.monthly_hotspots import summarize
from papertrail.search import PaperSearchService

SEARCH_BASE = "f2cddd9"
MONTH_BASE = "8669162"
AS_OF = date(2026, 11, 13)
QUERIES = {
    "home": dict(q="model", ccf="B", limit=10),
    "page100": dict(q="model", ccf="B", limit=10, offset=990),
    "year2026": dict(q="model", ccf="B", limit=10, year=2026),
}


def archived(root, revision, name):
    """Use historical code while sharing its unchanged project dependencies."""
    path = f"src/papertrail/{name}.py"
    code = check_output(["git", "-C", str(root), "show", f"{revision}:{path}"])
    module = ModuleType(f"papertrail._archive_{name}")
    module.__package__ = "papertrail"
    exec(compile(code, f"{revision}:{path}", "exec"), module.__dict__)
    return module


def signature(result):
    """Only hash result content relevant to compatibility; retain no identities."""
    value = {
        key: result[key]
        for key in ("total", "items", "offset", "limit", "facets", "available_years")
    }
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def search_replay(db, root, repeats):
    old_repository = archived(root, SEARCH_BASE, "search_repository")
    old_search = archived(root, SEARCH_BASE, "search").PaperSearchService(
        root / "config/reference/ccf2026.json"
    )
    old_labels = archived(root, SEARCH_BASE, "hotspot_labels")
    current_search = PaperSearchService(root / "config/reference/ccf2026.json")
    repo_module = import_module("papertrail.search_repository")
    original_labels = hotspot_labels.labels
    original_repo = repo_module.PaperSearchRepository

    def invoke(stage, filters):
        implementation = old_search if stage == "baseline" else current_search
        repository = old_repository.PaperSearchRepository if stage == "baseline" else original_repo
        label_lookup = original_labels if stage == "final" else old_labels.labels
        with patch.object(repo_module, "PaperSearchRepository", repository):
            with patch.object(hotspot_labels, "labels", lambda conn, ids: label_lookup(conn, ids, today=AS_OF)):
                return implementation.search(db, filters)

    stages = ("baseline", "ccf_only", "final")
    result = {}
    for name, filters in QUERIES.items():
        # A warm-up per configuration, then rotate the order by repetition.
        initial = {stage: invoke(stage, filters) for stage in stages}
        expected = signature(initial["baseline"])
        assert all(signature(value) == expected for value in initial.values())
        samples = {stage: [] for stage in stages}
        for run in range(repeats):
            for stage in stages[run % len(stages):] + stages[:run % len(stages)]:
                started = perf_counter()
                page = invoke(stage, filters)
                samples[stage].append(round((perf_counter() - started) * 1000, 2))
                assert signature(page) == expected
        result[name] = dict(
            filters=filters,
            total=initial["baseline"]["total"],
            page_length=len(initial["baseline"]["items"]),
            equivalent=True,
            measurements={
                stage: dict(samples_ms=times, median_ms=median(times), p95_ms=sorted(times)[ceil(.95*repeats)-1])
                for stage, times in samples.items()
            },
        )
        print(name, {stage: median(times) for stage, times in samples.items()}, flush=True)
    return result


def month_replay(db, root):
    old = archived(root, MONTH_BASE, "monthly_hotspots").summarize
    rows = db.execute(
        "SELECT r.report FROM monthly_publications p JOIN monthly_runs r ON r.id=p.run_id "
        "JOIN analysis_jobs j ON j.id=p.job_id WHERE r.state='ready' AND j.state='published'"
    )
    runs = []
    for row in rows:
        report = json.loads(row["report"])
        eligible = {r["month"] for r in report["months"] if r["eligible"]}
        windows = []
        for end in sorted(m for m in eligible if m < AS_OF.strftime("%Y-%m")):
            for width in (1, 2, 3):
                before = old(report, end, width, today=AS_OF)
                after = summarize(report, end, width, today=AS_OF)
                # Require all current months, so the metric concerns usable current windows.
                from papertrail.monthly_hotspots import shift
                if not all(shift(end, -n) in eligible for n in range(width)):
                    continue
                assert before["eligible_count"] == after["eligible_count"]
                assert after["comparison_allowed"] or all(
                    item["delta_pp"] is None for item in after["items"]
                )
                for item in after["items"]:
                    if item["delta_pp"] is not None:
                        expected = (item["count"]/after["eligible_count"] -
                                    item["previous_count"]/after["previous_eligible_count"]) * 100
                        assert abs(expected - item["delta_pp"]) < 1e-9
                windows.append(dict(
                    end=end, width=width,
                    old_comparable=before["comparison_allowed"],
                    new_comparable=after["comparison_allowed"],
                    new_limited=after["comparison_limited"],
                    new_mode=after["comparison_mode"],
                    new_history_end=after["previous_to"],
                    positive=sum((item["delta_pp"] or 0) > 0 for item in after["items"]),
                ))
        runs.append(dict(
            months=len(eligible), date_coverage=report["date_coverage"],
            windows=windows, old_comparable=sum(r["old_comparable"] for r in windows),
            new_comparable=sum(r["new_comparable"] for r in windows),
            new_comparable_with_warning=sum(r["new_limited"] and r["new_comparable"] for r in windows),
        ))
    print("monthly", [(len(r["windows"]), r["old_comparable"], r["new_comparable"]) for r in runs], flush=True)
    return runs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("database", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    path = args.database.resolve()
    if args.repeats < 1 or not path.is_file():
        parser.error("需要有效静止数据库与正整数复跑次数")
    wal = path.with_name(path.name + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise SystemExit("数据库存在未合并WAL，请使用静止副本")
    with sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        result = dict(
            sqlite=sqlite3.sqlite_version, indexed=db.execute("SELECT count(*) FROM search_documents").fetchone()[0],
            as_of=AS_OF.isoformat(), search_baseline=SEARCH_BASE, monthly_baseline=MONTH_BASE,
            repeats=args.repeats, monthly=month_replay(db, args.project),
            search=search_replay(db, args.project, args.repeats),
        )
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
