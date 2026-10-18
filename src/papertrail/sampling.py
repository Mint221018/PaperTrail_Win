"""按年编排采集，保留分组批次与失败信息，再生成统一来源输入。"""
import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from .collect import collect
from .io import write_json
from .scope import SamplingPlan


def collect_yearly(config_path, output):
    """按配置采集并返回运行目录；任一组失败时保留缓存，禁止发布为完整输入。"""
    plan = SamplingPlan.load(config_path)
    configuration = asdict(plan)
    run_id = hashlib.sha256(json.dumps(configuration, sort_keys=True).encode()).hexdigest()[:16]
    directory = Path(output) / run_id
    directory.mkdir(parents=True, exist_ok=True)
    manifest = {"batch_id": run_id, "configuration": configuration, "status": "collecting",
                "sampling": "逐年逐检索词的近期截取样本，非随机样本，不能比较年度领域热度", "strata": []}
    write_json(directory / "manifest.json", manifest)
    records = []
    try:
        for year, query, until in plan.strata():
            batch = collect(directory / "batches", query, plan.per_query_per_year, until,
                            start_year=year, subfield_id=plan.subfield_id,
                            sort=plan.sort, rule_version=plan.version)
            batch_manifest = json.loads((batch / "manifest.json").read_text())
            stratum = {"year": year, "query": query, "batch_id": batch.name,
                       "records": batch_manifest["records"], "total_matches": batch_manifest["total_matches"]}
            manifest["strata"].append(stratum)
            # 每完成一组就记录进度；失败后按相同配置重跑会重用已成功页面。
            write_json(directory / "manifest.json", manifest)
            for line in (batch / "records.jsonl").read_text().splitlines():
                record = json.loads(line)
                record.update(sample_year=year, sample_query=query, scope_version=plan.version)
                records.append(record)
        temporary = directory / "records.jsonl.tmp"
        with temporary.open("w", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        temporary.replace(directory / "records.jsonl")
        # 总输入保留分组重复记录，交给Spark按论文身份去重，不能先偷偷改掉统计分母。
        manifest.update(status="complete", records=len(records))
        write_json(directory / "manifest.json", manifest)
        return directory
    except Exception as error:
        manifest.update(status="failed", error=type(error).__name__)
        write_json(directory / "manifest.json", manifest)
        raise
