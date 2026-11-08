"""小规模真实元数据HDFS/Spark交叉验证，不修改生产库或触发全量采集。"""

import argparse, hashlib, json, os, random, subprocess, sys, tempfile, time, uuid
from pathlib import Path
from papertrail.analysis_materials import marks
from papertrail.runtime import hdfs_path
from papertrail.topic_worker import TopicWorker
from papertrail import managed_storage as storage
from papertrail.io import write_json
import numpy as np


def run(corpus, assignments, evidence):
    from papertrail.ingest.pilot import ensure_hdfs

    ensure_hdfs()
    started = time.perf_counter()
    identity = "monthly051-" + uuid.uuid4().hex
    remote = hdfs_path("diagnostics", identity)
    report = dict(
        experiment=identity,
        mode="301records:300realmetadata plus1declared duplicate fixture; no ingestion",
    )
    parent = json.loads((corpus.parent / "manifest.json").read_text())
    digest = hashlib.sha256()
    with corpus.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    assert digest.hexdigest() == parent["input_sha"]
    encoded = np.load(assignments)
    mapping = {
        str(p): (int(t), float(d))
        for p, t, d in zip(encoded["paper_ids"], encoded["topic"], encoded["distance"])
    }
    with corpus.open() as stream:
        all_rows = [json.loads(l) for l in stream]
    chosen = random.Random(51).sample(all_rows, 300)
    data = []
    for i, r in enumerate(chosen):
        norm = "".join(c.casefold() for c in r["title"] if c.isalnum())
        family = (
            hashlib.sha256((str(r["year"]) + ":" + norm).encode()).hexdigest()
            if len(norm) >= 32
            else r["paper_id"]
        )
        data.append(
            dict(
                paper_id=r["paper_id"],
                month=r["month"],
                topic_no=mapping[r["paper_id"]][0],
                position=i + 1,
                excluded=any(f.startswith("explicit_") for f in marks(r)),
                has_abstract=r["abstract_usable"],
                family=family,
            )
        )
    duplicate = dict(
        data[0], paper_id="fixture-duplicate-" + data[0]["paper_id"], position=1001
    )
    data.append(duplicate)
    try:
        with tempfile.TemporaryDirectory(prefix="pt051-中文 空格-") as scratch:
            root = Path(scratch)
            raw = root / "input"
            raw.mkdir()
            payload = "".join(
                json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in data
            ).encode()
            (raw / "records.jsonl").write_bytes(payload)
            write_json(
                raw / "manifest.json", dict(sha256=hashlib.sha256(payload).hexdigest())
            )
            storage.run_hdfs("-mkdir", "-p", remote)
            TopicWorker("unused").upload_input(raw, remote + "/input")
            out = root / "spark"
            out.mkdir()
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "papertrail.monthly_model",
                    "--input",
                    remote + "/input/records.jsonl",
                    "--output",
                    remote + "/output",
                    "--local",
                    str(out),
                ],
                check=True,
                env={
                    **os.environ,
                    "PYSPARK_SUBMIT_ARGS": "--master local[1] --driver-memory 2g --conf spark.sql.shuffle.partitions=4 pyspark-shell",
                },
            )
            # 独立Python参考与真实Spark聚合比较，包含家族去重和代表论文顺序。
            from test_monthly_051 import reference

            expected = json.loads(
                (reference(None, None, root, {}) / "report.json").read_text()
            )
            actual = json.loads((out / "report.json").read_text())
            for key, value in expected.items():
                assert actual[key] == value, (key, actual[key], value)
            assert storage.exists(
                "hdfs", remote + "/output/members"
            ) and storage.exists("hdfs", remote + "/output/months")
            report.update(
                status="passed",
                real_records=300,
                synthetic_duplicate_fixtures=1,
                source_sha=parent["input_sha"],
                input_count=actual["input_count"],
                excluded_count=actual["excluded_count"],
                unknown_month_count=actual["unknown_month_count"],
                months=len(actual["months"]),
                month_topics=len(actual["groups"]),
                spark_version=actual["spark_version"],
                seconds=time.perf_counter() - started,
            )
    finally:
        # 仅删除本轮随机命名的诊断目录，不删除analysis或其他运行数据。
        if storage.exists("hdfs", remote):
            storage.run_hdfs("-rm", "-r", remote)
        report["temporary_hdfs_removed"] = not storage.exists("hdfs", remote)
        write_json(evidence, report)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--corpus", type=Path, required=True)
    p.add_argument("--assignments", type=Path, required=True)
    p.add_argument("--evidence", type=Path, required=True)
    a = p.parse_args()
    run(a.corpus, a.assignments, a.evidence)
