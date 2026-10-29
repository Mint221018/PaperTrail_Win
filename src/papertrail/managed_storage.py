"""项目数据路径和文件移动：只操作白名单数据区，不接受任意文件系统地址。"""

import os
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from .runtime import (
    project_root,
    hdfs_root,
    hdfs_path,
    hdfs_executable,
    hdfs_relative_parts,
)

LOCAL_AREAS = {
    "analysis",
    "ingest",
    "admin",
    "pilot",
    "fulltext",
    "enrichment",
    "discovery",
    "derived",
    "raw",
    "quality",
    "reports",
    "retired",
    "backups",
}
HDFS_AREAS = {
    "analysis",
    "ingest",
    "admin",
    "pilot",
    "fulltext",
    "enrichment",
    "enriched",
    "discovery",
    "derived",
    "raw",
    "quality",
    "processed",
    "library",
    "iteration002",
    "diagnostics",
}


def local_path(value, trash=False):
    """只解析项目相对数据路径；逐段拒绝符号链接，不跟随链接删除外部文件。"""
    path = Path(value)
    if path.is_absolute():
        try:
            path = path.relative_to(project_root())
        except ValueError:
            raise ValueError("数据路径不属于当前项目") from None
    if (
        len(path.parts) < 2
        or path.parts[0] != "data"
        or any(p in ("..", ".") for p in path.parts)
    ):
        raise ValueError("数据路径越界")
    allowed = LOCAL_AREAS | ({"recycle"} if trash else set())
    if path.parts[1] not in allowed:
        raise ValueError("账号、密钥、配置等系统目录不能作为论文文件清理")
    result = project_root()
    for part in path.parts:
        result = result / part
        if result.is_symlink():
            raise ValueError("不允许通过符号链接操作数据")
    return result


def relative_local(value):
    return str(local_path(value).relative_to(project_root()))


def validate_remote(value, trash=False):
    parts = hdfs_relative_parts(value)
    allowed = HDFS_AREAS | ({"_recycle"} if trash else set())
    if not parts or parts[0] not in allowed:
        raise ValueError("HDFS目录不属于已知论文数据区")
    return value


def run_hdfs(*args):
    """调用固定参数数组，正常TLS/集群配置沿用现有运行时，故障明确抛出以重试。"""
    result = subprocess.run(
        [hdfs_executable(), "dfs", *args], capture_output=True, text=True, timeout=60
    )
    if result.returncode:
        raise RuntimeError("HDFS操作失败，请检查服务状态后重试")
    return result.stdout


def exists(backend, value):
    if backend == "local":
        return local_path(value, trash=True).exists()
    validate_remote(value, trash=True)
    result = subprocess.run(
        [hdfs_executable(), "dfs", "-test", "-e", value],
        capture_output=True,
        timeout=20,
    )
    if result.returncode == 0:
        return True
    # -test的1既可能是不存在，也可能集群故障；项目根目录须能访问才能认定不存在。
    run_hdfs("-ls", hdfs_root())
    return False


def measure(backend, value):
    """返回逻辑字节数；不能把逻辑大小当作含副本或硬链接的实际释放空间。"""
    if backend == "hdfs":
        validate_remote(value)
        line = run_hdfs("-du", "-s", value).strip().split()
        return int(line[0]) if line else 0
    root = local_path(value)
    if not root.exists():
        return 0
    if root.is_file():
        return root.stat().st_size
    total = 0
    for directory, folders, files in os.walk(root, followlinks=False):
        for name in [*folders, *files]:
            item = Path(directory) / name
            if item.is_symlink():
                raise ValueError("目录包含符号链接，需人工核实")
        total += sum((Path(directory) / name).stat().st_size for name in files)
    return total


def destination(backend, operation, position, value):
    if not re.fullmatch(r"[a-f0-9]{32}", operation):
        raise ValueError("回收操作标识无效")
    if backend == "local":
        local_path(value)
        return f"data/recycle/{operation}/files/{position}"
    validate_remote(value)
    return hdfs_path("_recycle", operation, "files", str(position))


def move(backend, source, target, restoring=False):
    """同存储内原子改名；重复执行可恢复，双方同时存在时拒绝覆盖新文件。"""
    if backend == "local":
        src = local_path(source, trash=restoring)
        dst = local_path(target, trash=not restoring)
        if restoring and src.relative_to(project_root()).parts[1] != "recycle":
            raise ValueError("恢复来源必须属于回收区")
        if not restoring and dst.relative_to(project_root()).parts[1] != "recycle":
            raise ValueError("删除只能先移入回收区")
        if dst.exists():
            if src.exists():
                raise ValueError("目标已存在，拒绝覆盖")
            return "moved"
        if not src.exists():
            return "missing"
        # 操作整棵目录前验证内部链接；数据不存在时不能声称释放过文件。
        if not restoring:
            measure("local", source)
        dst.parent.mkdir(parents=True, exist_ok=True)
        src.rename(dst)
        return "moved"
    validate_remote(source, trash=restoring)
    validate_remote(target, trash=not restoring)
    if restoring and hdfs_relative_parts(source)[0] != "_recycle":
        raise ValueError("HDFS恢复来源必须属于回收区")
    if not restoring and hdfs_relative_parts(target)[0] != "_recycle":
        raise ValueError("HDFS删除只能先移入回收区")
    if exists("hdfs", target):
        if exists("hdfs", source):
            raise ValueError("HDFS目标已存在，拒绝覆盖")
        return "moved"
    if not exists("hdfs", source):
        return "missing"
    run_hdfs("-mkdir", "-p", target.rsplit("/", 1)[0])
    run_hdfs("-mv", source, target)
    return "moved"


def purge(backend, value, operation):
    """永久清理仅接受指定操作自己的回收目录，不能把任意原目录传进来。"""
    if backend == "local":
        path = local_path(value, trash=True)
        base = local_path(f"data/recycle/{operation}", trash=True)
        if path == base or not path.is_relative_to(base):
            raise ValueError("不允许清理回收区之外的文件")
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()
    else:
        validate_remote(value, trash=True)
        if not value.startswith(hdfs_path("_recycle", operation) + "/"):
            raise ValueError("HDFS回收目录越界")
        run_hdfs("-rm", "-r", "-f", "-skipTrash", value)


def whole_library_resources(include_history=True, include_reference=False):
    """完整清理覆盖历史实际目录；基础DBLP快照可明确保留，未知HDFS目录不猜测删除。"""
    items, unknown = [], []
    data_root = project_root() / "data"
    if data_root.exists():
        for path in data_root.iterdir():
            if path.name not in LOCAL_AREAS | {"app", "recycle", "reference", "samples"} and not path.name.startswith("."):
                unknown.append({"path": str(path.relative_to(project_root())), "reason": "未登记本地数据位置，保留待核实"})
    for area in sorted(LOCAL_AREAS):
        path = project_root() / "data" / area
        if not path.exists():
            continue
        if not include_history and area in ("retired", "backups"):
            unknown.append({"path": str(path.relative_to(project_root())), "reason": "未选择清理历史试验与旧备份"})
            continue
        # 锁文件保持原inode，否则另一个CLI可绕过仍持有的锁。
        if area == "pilot":
            candidates = [p for p in path.iterdir() if not p.name.startswith(".")]
        elif not include_reference and area in ("raw", "derived"):
            candidates = []
            for child in path.iterdir():
                if child.name.startswith("dblp"):
                    unknown.append({"path": str(child.relative_to(project_root())), "reason": "未选择清理DBLP基础目录"})
                elif not child.name.startswith("."):
                    candidates.append(child)
        else:
            candidates = [path]
        for candidate in candidates:
            items.append(
                {
                    "backend": "local",
                    "path": str(candidate.relative_to(project_root())),
                    "kind": area,
                    "bytes": measure(
                        "local", str(candidate.relative_to(project_root()))
                    ),
                }
            )
    # 不可访问HDFS就阻止完整预览，不能把连接故障误当作没有HDFS数据。
    for line in run_hdfs("-ls", hdfs_root()).splitlines():
        columns = line.split()
        if len(columns) < 8:
            continue
        value = columns[-1]
        name = value.rsplit("/", 1)[-1]
        if name in ("_recycle", "_validation") or name.startswith("."):
            continue
        if name not in HDFS_AREAS:
            unknown.append({"path": value, "reason": "未登记HDFS目录，保留待核实"})
            continue
        if not include_reference and name in ("raw", "derived"):
            candidates = []
            for child in run_hdfs("-ls", value).splitlines():
                fields = child.split()
                if len(fields) >= 8:
                    if fields[-1].rsplit("/", 1)[-1].startswith("dblp"):
                        unknown.append({"path": fields[-1], "reason": "未选择清理DBLP基础目录"})
                    else:
                        candidates.append(fields[-1])
        else:
            candidates = [value]
        for candidate in candidates:
            items.append(
                {
                    "backend": "hdfs",
                    "path": candidate,
                    "kind": name,
                    "bytes": measure("hdfs", candidate),
                }
            )
    return items, unknown
