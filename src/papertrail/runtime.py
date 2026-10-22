"""统一项目与HDFS路径；本机用户名、源码位置和集群地址不写进业务模块。"""

import getpass
import os
import shutil
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit, urlunsplit
from xml.etree import ElementTree


def project_root():
    """返回项目根目录；可由PAPERTRAIL_PROJECT_ROOT显式指定，目录必须存在。

    默认按源码/可编辑安装位置定位，不依赖启动命令所在目录。普通wheel安装应
    显式配置项目工作目录，因为运行数据和项目config不属于Python包资源。
    """
    configured = os.environ.get("PAPERTRAIL_PROJECT_ROOT")
    root = (
        Path(configured).expanduser()
        if configured
        else Path(__file__).resolve().parents[2]
    )
    root = root.resolve()
    if not root.is_dir():
        raise ValueError("PaperTrail项目目录不存在，请检查PAPERTRAIL_PROJECT_ROOT")
    return root


def hdfs_executable():
    """优先使用HADOOP_HOME的hdfs，否则从PATH查找；不依赖Homebrew或用户目录。

    显式配置优先于PATH，避免意外混用两套Hadoop。安装完整性由启动环境检查，
    此处只解析命令位置，不启动服务或改变集群配置。
    """
    home = os.environ.get("HADOOP_HOME")
    if home:
        return str(Path(home).expanduser() / "bin/hdfs")
    executable = shutil.which("hdfs")
    if not executable:
        raise RuntimeError("未找到HDFS命令，请配置HADOOP_HOME或将hdfs加入PATH")
    return executable


def _parse_hdfs_uri(value, allow_filesystem_root=False):
    """拒绝歧义地址和目录穿越；返回规范化的hdfs地址，供拼接与清理边界共用。"""
    if not isinstance(value, str) or any(c.isspace() or ord(c) < 32 for c in value):
        raise ValueError("HDFS地址不能包含空白或控制字符")
    if "\\" in value or "%" in value:
        raise ValueError("HDFS地址不能包含反斜杠或编码路径")
    try:
        parsed = urlsplit(value)
        port = parsed.port
        host = parsed.hostname
    except ValueError as error:
        raise ValueError("HDFS地址格式无效") from error
    if (
        parsed.scheme != "hdfs"
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or (port is not None and not 1 <= port <= 65535)
        or parsed.netloc.endswith(":")
    ):
        raise ValueError(
            "请使用完整的hdfs://主机[:端口]/项目目录，不得含凭据、查询或片段"
        )
    path = parsed.path.rstrip("/")
    components = path.split("/")[1:] if path.startswith("/") else []
    if any(p in ("", ".", "..") for p in components):
        raise ValueError("HDFS路径不能包含空目录、.或..")
    if path and not path.startswith("/"):
        raise ValueError("HDFS路径必须为绝对目录")
    if not path and not allow_filesystem_root:
        raise ValueError("HDFS项目目录不能是文件系统根目录")
    return urlunsplit(("hdfs", parsed.netloc, path, "", ""))


def _configured_filesystem():
    """读取Hadoop的fs.defaultFS；配置错误明确报错，不静默换到另一集群。"""
    conf = os.environ.get("HADOOP_CONF_DIR")
    home = os.environ.get("HADOOP_HOME")
    if conf:
        path = Path(conf).expanduser() / "core-site.xml"
        if not path.is_file():
            raise ValueError(
                "HADOOP_CONF_DIR中未找到core-site.xml，请检查Hadoop配置目录"
            )
    elif home:
        path = Path(home).expanduser() / "etc/hadoop/core-site.xml"
    else:
        return None
    if not path.is_file():
        return None
    try:
        tree = ElementTree.parse(path)
    except (OSError, ElementTree.ParseError) as error:
        raise ValueError("无法读取Hadoop的core-site.xml，请检查配置文件") from error
    for item in tree.getroot().findall("property"):
        if (item.findtext("name") or "").strip() == "fs.defaultFS":
            value = (item.findtext("value") or "").strip()
            filesystem = _parse_hdfs_uri(value, allow_filesystem_root=True)
            if urlsplit(filesystem).path:
                raise ValueError(
                    "fs.defaultFS应指定HDFS集群；项目目录请使用PAPERTRAIL_HDFS_ROOT"
                )
            return filesystem
    return None


def hdfs_root():
    """返回配置的HDFS项目根目录；缺省使用Hadoop集群与当前系统用户。

    PAPERTRAIL_HDFS_ROOT是完整URI。未指定时，优先读取core-site.xml的
    fs.defaultFS；没有配置才兼容早期本机localhost:9000集群。
    """
    configured = os.environ.get("PAPERTRAIL_HDFS_ROOT")
    if configured:
        return _parse_hdfs_uri(configured)
    filesystem = _configured_filesystem() or "hdfs://localhost:9000"
    username = getpass.getuser()
    if not username or any(c in username for c in "/\\%") or username in (".", ".."):
        raise ValueError(
            "当前系统用户名不能安全用于HDFS路径，请配置PAPERTRAIL_HDFS_ROOT"
        )
    return _parse_hdfs_uri(filesystem + "/user/" + username + "/papertrail")


def hdfs_path(*parts):
    """在当前HDFS项目目录下安全拼接相对路径；拒绝绝对路径与目录穿越。"""
    suffix = []
    for part in parts:
        value = str(part)
        if (
            not value
            or value.startswith("/")
            or "\\" in value
            or "%" in value
            or ":" in value
            or "?" in value
            or "#" in value
            or any(c.isspace() or ord(c) < 32 for c in value)
        ):
            raise ValueError("HDFS子路径必须为无编码、无查询的相对目录")
        components = value.split("/")
        if any(p in ("", ".", "..") for p in components):
            raise ValueError("HDFS子路径不能包含空目录、.或..")
        suffix.extend(components)
    return hdfs_root() + ("/" + "/".join(suffix) if suffix else "")


def hdfs_relative_parts(value):
    """确认目标是当前项目根目录的严格子路径；上传临时目录清理必须先通过此边界。"""
    normalized = _parse_hdfs_uri(value)
    target, root = urlsplit(normalized), urlsplit(hdfs_root())
    if target.netloc != root.netloc:
        raise ValueError("拒绝访问当前HDFS项目目录以外的集群")
    try:
        parts = PurePosixPath(target.path).relative_to(root.path).parts
    except ValueError as error:
        raise ValueError("拒绝访问当前HDFS项目目录以外的路径") from error
    if not parts:
        raise ValueError("操作目标必须是HDFS项目目录的子路径")
    return parts
