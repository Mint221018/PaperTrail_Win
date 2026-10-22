"""本机已登记PDF的受控读取；URL只接受论文ID，不接受文件系统路径。"""

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

from .runtime import project_root


@lru_cache(maxsize=64)
def verified_content(path, size, modified, expected):
    """按文件版本缓存指纹核验；文件被修改后重新核对，不把已替换文件当成下载原文。"""
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        if stream.read(5) != b"%PDF-":
            return False
        stream.seek(0)
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest() == expected


def registered_pdf(database, paper_id, kind="arxiv", root=None):
    """返回此论文已登记且指纹正确的PDF路径，缺失返回None，非法ID/类型抛ValueError。"""
    if not re.fullmatch(r"[a-f0-9]{64}", paper_id) or kind not in (
        "arxiv",
        "published",
    ):
        raise ValueError("论文文件参数无效")
    tables = {
        row[0]
        for row in database.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    if kind == "arxiv" and "paper_assets" in tables:
        row = database.execute(
            "SELECT status,pdf_path,sha256 FROM paper_assets WHERE paper_id=?",
            (paper_id,),
        ).fetchone()
        record = dict(row) if row else {}
        complete = record.get("status") == "complete"
    elif kind == "published" and "paper_publications" in tables:
        row = database.execute(
            "SELECT record_json FROM paper_publications WHERE paper_id=?", (paper_id,)
        ).fetchone()
        record = json.loads(row[0]) if row else {}
        complete = record.get("download_status") == "complete"
    else:
        return None
    if not complete or not record.get("pdf_path") or not record.get("sha256"):
        return None
    path = Path(record["pdf_path"])
    if not path.is_absolute():
        path = project_root() / path
    path = path.resolve()
    base = Path(root or project_root() / "data/fulltext").resolve()
    if (
        not path.is_relative_to(base)
        or not path.is_file()
        or path.suffix.lower() != ".pdf"
    ):
        return None
    stat = path.stat()
    if not verified_content(
        str(path), stat.st_size, stat.st_mtime_ns, record["sha256"]
    ):
        return None
    return path, record["sha256"]


def byte_range(header, size):
    """解析浏览器PDF阅读器的单段Range；返回闭区间，非法或越界抛ValueError。"""
    if not header:
        return 0, size - 1
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header)
    if not match or not any(match.groups()):
        raise ValueError("不支持的字节范围")
    left, right = match.groups()
    if not left:
        count = int(right)
        if count < 1:
            raise ValueError("空字节范围")
        return max(0, size - count), size - 1
    start, end = int(left), min(int(right), size - 1) if right else size - 1
    if start > end or start >= size:
        raise ValueError("字节范围越界")
    return start, end
