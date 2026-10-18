"""原子写入用于避免采集中断留下半个JSON文件。"""
import json
from pathlib import Path


def write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def spark_path(value):
    """显式区分本地文件与HDFS，避免Hadoop默认文件系统将本地路径解释成HDFS路径。"""
    return value if "://" in value or value.startswith("file:") else Path(value).resolve().as_uri()
