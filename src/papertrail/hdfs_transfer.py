"""受控归档上传：普通路径沿用批量上传，特殊本地路径通过stdin规避Hadoop解释差异。"""

import json
import re
import subprocess
from pathlib import Path
from .runtime import hdfs_executable
from .managed_storage import run_hdfs, validate_remote, exists


def upload_archive(directory, destination):
    """原子上传归档；不把中文/空格本地路径传给Hadoop，不跟随符号链接。

    普通ASCII路径保留一次目录上传的效率；特殊路径逐文件流式传输，远端名称
    只接受程序生成的安全ASCII组件。只有全部成功才将暂存目录改名发布。
    """
    validate_remote(destination)
    directory = Path(directory).resolve()
    if all(re.fullmatch(r"[A-Za-z0-9_.-]+", part) for part in directory.parts[1:]):
        from .ingest.workflow import upload

        return upload(directory, destination)
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if not re.fullmatch(r"[0-9a-f]{64}", manifest.get("sha256", "")):
        raise ValueError("归档清单缺少内容指纹")
    # 新Mac的项目HDFS根目录可能尚未创建；先建立受控父目录，再探测目标。
    run_hdfs("-mkdir", "-p", destination.rsplit("/", 1)[0])
    if exists("hdfs", destination):
        saved = json.loads(run_hdfs("-cat", destination + "/manifest.json"))
        if saved.get("sha256") != manifest["sha256"]:
            raise ValueError("HDFS归档与本地内容不同，拒绝覆盖")
        return
    stage = destination + ".uploading"
    if exists("hdfs", stage):
        run_hdfs("-rm", "-r", stage)
    run_hdfs("-mkdir", "-p", stage)
    created = {stage}
    for file in sorted(directory.rglob("*")):
        if file.is_symlink():
            raise ValueError("归档暂存区不接受符号链接")
        relative = file.relative_to(directory)
        if any(not re.fullmatch(r"[A-Za-z0-9_.-]+", part) for part in relative.parts):
            raise ValueError("归档文件名不符合程序命名规范")
        if not file.is_file():
            continue
        parent = (
            stage + "/" + relative.parent.as_posix()
            if relative.parent != Path(".")
            else stage
        )
        if parent not in created:
            run_hdfs("-mkdir", "-p", parent)
            created.add(parent)
        with file.open("rb") as stream:
            result = subprocess.run(
                [
                    hdfs_executable(),
                    "dfs",
                    "-put",
                    "-",
                    stage + "/" + relative.as_posix(),
                ],
                stdin=stream,
                capture_output=True,
                timeout=600,
            )
        if result.returncode:
            raise RuntimeError("HDFS归档文件上传失败，可从现有任务重试")
    run_hdfs("-mv", stage, destination)
