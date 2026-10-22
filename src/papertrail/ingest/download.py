"""DBLP官方快照下载：固定远端身份、断点续传、长度及MD5/SHA-256校验。"""
import hashlib
import json
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ..io import write_json

BASE = "https://dblp.org/xml/"
AGENT = {"User-Agent": "PaperTrail/0.2 academic-metadata-pipeline"}


def small_file(name):
    """读取官方小型校验/说明文件，限制体积；HTML验证页和非预期校验值由调用者拒绝。"""
    with urlopen(Request(BASE + name, headers=AGENT), timeout=45) as response:
        body = response.read(1024 * 1024 + 1)
        if len(body) > 1024 * 1024 or "html" in response.headers.get("Content-Type", "").lower():
            raise ValueError("官方辅助文件返回非预期内容：" + name)
        return body


def head_identity():
    """返回当前压缩文件的固定标识；缺少长度或ETag时拒绝不受控续传。"""
    with urlopen(Request(BASE + "dblp.xml.gz", headers=AGENT, method="HEAD"), timeout=45) as response:
        size, etag = int(response.headers["Content-Length"]), response.headers.get("ETag")
        if size <= 0 or not etag or "gzip" not in response.headers.get("Content-Type", ""):
            raise ValueError("远端快照头缺少可验证的身份")
        return {"url": BASE + "dblp.xml.gz", "bytes": size, "etag": etag,
                "last_modified": response.headers.get("Last-Modified")}


def file_hashes(path):
    """分块计算压缩文件MD5和SHA-256，不将全量数据读入内存。"""
    md5, sha = hashlib.md5(), hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            md5.update(block); sha.update(block)
    return md5.hexdigest(), sha.hexdigest()


def download_snapshot(output):
    """获取当前官方快照并返回批次目录；复用同一远端身份的缓存，失败保留partial以便续传。

    只有长度、官方MD5及前后远端身份均一致才标为complete。该阶段不声称XML已完整解析。
    """
    identity = head_identity()
    checksum = small_file("dblp.xml.gz.md5")
    match = re.match(rb"^([a-fA-F0-9]{32})(?:\s|$)", checksum.strip())
    if not match:
        raise ValueError("官方MD5文件格式错误")
    expected = match[1].decode().lower()
    batch_id = hashlib.sha256(json.dumps({**identity, "md5": expected}, sort_keys=True).encode()).hexdigest()[:16]
    directory = Path(output) / batch_id
    directory.mkdir(parents=True, exist_ok=True)
    manifest_path = directory / "manifest.json"
    manifest = {"batch_id": batch_id, "source": "dblp", "identity": identity, "expected_md5": expected,
                "started_at": datetime.now(timezone.utc).isoformat(), "status": "downloading"}
    if manifest_path.exists():
        previous = json.loads(manifest_path.read_text())
        if previous.get("identity") != identity or previous.get("expected_md5") != expected:
            raise ValueError("缓存与远端身份不符")
        manifest = {**previous, "status": "downloading"}
    final, partial = directory / "dblp.xml.gz", directory / "dblp.xml.gz.partial"
    try:
        # DTD只从显式官方路径获取；解析阶段不再通过XML声明访问外部网络。
        for name in ("dblp.dtd", "README.txt"):
            if not (directory / name).exists():
                (directory / name).write_bytes(small_file(name))
        (directory / "dblp.xml.gz.md5").write_bytes(checksum)
        write_json(manifest_path, manifest)
        if not final.exists():
            offset = partial.stat().st_size if partial.exists() else 0
            if offset > identity["bytes"]:
                raise ValueError("缓存长度超过快照大小")
            if shutil.disk_usage(directory).free < identity["bytes"] - offset + 2 * 1024 ** 3:
                raise OSError("磁盘剩余空间不足以下载并处理快照")
            started = time.monotonic()
            for attempt in range(4):
                offset = partial.stat().st_size if partial.exists() else 0
                if offset == identity["bytes"]:
                    break
                headers = {**AGENT, "If-Match": identity["etag"]}
                if offset:
                    headers["Range"] = f"bytes={offset}-"
                try:
                    with urlopen(Request(identity["url"], headers=headers), timeout=60) as response:
                        if response.headers.get("ETag") != identity["etag"]:
                            raise ValueError("下载期间远端快照变化，拒绝拼接")
                        if response.status == 206 and not response.headers.get("Content-Range", "").startswith(f"bytes {offset}-"):
                            raise ValueError("续传起点不一致")
                        if response.status not in (200, 206):
                            raise ValueError("快照响应状态非预期")
                        mode = "ab" if offset and response.status == 206 else "wb"
                        if mode == "wb":
                            offset = 0
                        reported = offset
                        with partial.open(mode) as stream:
                            while block := response.read(1024 * 1024):
                                stream.write(block); offset += len(block)
                                if offset > identity["bytes"]:
                                    raise ValueError("实际响应超过已固定的大小")
                                if offset - reported >= 32 * 1024 * 1024:
                                    print(f"download {offset}/{identity['bytes']} ({offset / identity['bytes']:.1%})", flush=True)
                                    reported = offset
                    if offset != identity["bytes"]:
                        raise IOError("快照下载提前结束，可重跑续传")
                    break
                except HTTPError as error:
                    if error.code not in (429, 500, 502, 503, 504) or attempt == 3:
                        raise
                    delay = error.headers.get("Retry-After", "")
                    time.sleep(min(60, float(delay)) if delay.isdigit() else 2 ** (attempt + 1))
                except (URLError, TimeoutError, IOError):
                    if attempt == 3:
                        raise
                    time.sleep(2 ** (attempt + 1))
            manifest["download_seconds"] = round(time.monotonic() - started, 3)
        checked_file = final if final.exists() else partial
        md5, sha256 = file_hashes(checked_file)
        if checked_file.stat().st_size != identity["bytes"] or md5 != expected:
            raise ValueError("快照长度或官方MD5不符，文件保留供诊断但不发布")
        if head_identity() != identity or small_file("dblp.xml.gz.md5") != checksum:
            raise ValueError("下载期间官方快照发生变化，不能确认同一版本")
        if not final.exists():
            partial.replace(final)
        manifest.update(status="complete", md5=md5, sha256=sha256,
                        dtd_sha256=hashlib.sha256((directory / "dblp.dtd").read_bytes()).hexdigest(),
                        finished_at=datetime.now(timezone.utc).isoformat(), xml_validation="pending")
        manifest.pop("error", None)
        write_json(manifest_path, manifest)
        return directory
    except Exception as error:
        manifest.update(status="failed", error=type(error).__name__)
        write_json(manifest_path, manifest)
        raise
