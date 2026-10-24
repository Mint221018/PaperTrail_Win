"""来源批次格式v1：固定根目录、UTF-8来源记录和带文件校验值的完整清单。"""

import hashlib
import json
from pathlib import Path
from .paper_model import SourceRecord, SCHEMA_VERSION
from .io import write_json


def batch_root(project, source, batch, legacy_group):
    """旧批次原位读取，新批次统一到data/ingest/来源/批次，不破坏已归档内容。"""
    legacy = Path(project) / "data" / legacy_group / batch
    return legacy if legacy.exists() else Path(project) / "data/ingest" / source / batch


def write_batch(raw, records, responses, quarantined=None, quality=None):
    """完整校验后写来源批次；相同内容重放复用，损坏或同名不同内容拒绝继续。

    manifest最后原子写入，既有v0批次只核对不升级，避免改变历史HDFS指纹。
    """
    raw = Path(raw)
    validated = [SourceRecord.from_mapping(row) for row in records]
    if (raw / "manifest.json").exists():
        manifest = json.loads((raw / "manifest.json").read_text())
        stored = [
            SourceRecord.from_mapping(json.loads(line))
            for line in (raw / "records.jsonl").read_text().splitlines()
        ]
        if [r.content_hash for r in stored] != [r.content_hash for r in validated]:
            raise ValueError("同名批次来源内容不一致，拒绝覆盖")
        if json.loads((raw / "responses.json").read_text()) != responses:
            raise ValueError("同名批次原始响应不一致，拒绝覆盖")
        for name, digest in manifest.get("files", {}).items():
            if (
                name
                not in (
                    "records.jsonl",
                    "responses.json",
                    "quarantine.json",
                    "quality.json",
                )
                or hashlib.sha256((raw / name).read_bytes()).hexdigest() != digest
            ):
                raise ValueError("来源批次文件校验失败")
        if (
            quarantined is not None
            and json.loads((raw / "quarantine.json").read_text()) != quarantined
        ):
            raise ValueError("同名批次隔离记录不一致，拒绝覆盖")
        if (
            quality is not None
            and json.loads((raw / "quality.json").read_text()) != quality
        ):
            raise ValueError("同名批次质量判定不一致，拒绝覆盖")
        return manifest
    raw.mkdir(parents=True, exist_ok=True)
    (raw / "responses.json").write_text(
        json.dumps(responses, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )
    (raw / "records.jsonl").write_text(
        "".join(
            json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n"
            for row in records
        ),
        encoding="utf-8",
    )
    files = ["responses.json", "records.jsonl"]
    if quarantined is not None:
        write_json(raw / "quarantine.json", quarantined)
        files.append("quarantine.json")
    if quality is not None:
        write_json(raw / "quality.json", quality)
        files.append("quality.json")
    manifest = {
        "input_records": len(records) + len(quarantined or []),
        "quarantined": len(quarantined or []),
        "schema_version": SCHEMA_VERSION,
        "status": "complete",
        "records": len(records),
        "files": {
            name: hashlib.sha256((raw / name).read_bytes()).hexdigest()
            for name in files
        },
    }
    write_json(raw / "manifest.json", manifest)
    return manifest
