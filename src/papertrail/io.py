"""原子写入用于避免采集中断留下半个JSON文件。"""

import json
import tempfile
from pathlib import Path


def write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    # 两个下载槽可能同时保存共享报告；每次独立临时文件，不能竞争同一个.tmp。
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix="." + path.name + ".",
            suffix=".tmp",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(json.dumps(value, ensure_ascii=False, indent=2))
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def spark_path(value):
    """显式区分本地文件与HDFS，避免Hadoop默认文件系统将本地路径解释成HDFS路径。"""
    return (
        value
        if "://" in value or value.startswith("file:")
        else Path(value).resolve().as_uri()
    )
