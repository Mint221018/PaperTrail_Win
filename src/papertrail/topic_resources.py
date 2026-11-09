"""主题分析的有界资源策略与安全故障文案，不改变聚类输入或业务分组规则。"""

import math
import os
import re
import shlex


def process_environment(count, environ=None):
    """只调整分析子进程；大输入默认4GB，显式分析设置或已有更大堆优先。"""
    env = dict(os.environ if environ is None else environ)
    args = shlex.split(
        env.get("PYSPARK_SUBMIT_ARGS", "--master local[2] pyspark-shell")
    )
    configured = env.get("PAPERTRAIL_ANALYSIS_DRIVER_MEMORY")
    existing = next(
        (args[i + 1] for i, x in enumerate(args[:-1]) if x == "--driver-memory"),
        next(
            (a.split("=", 1)[1] for a in args if a.startswith("--driver-memory=")), None
        ),
    )
    if not configured:
        configured = existing or "2g"
        if count >= 50000 and configured.lower() in ("1g", "2g", "1024m", "2048m"):
            configured = "4g"
    if not re.fullmatch(r"[1-9]\d*[gGmM]", configured):
        raise ValueError("PAPERTRAIL_ANALYSIS_DRIVER_MEMORY需为例如4g或4096m")
    cleaned = []
    skip = False
    for arg in args:
        if skip:
            skip = False
            continue
        if arg.startswith("--driver-memory="):
            continue
        if arg == "--driver-memory":
            skip = True
            continue
        cleaned.append(arg)
    env["PYSPARK_SUBMIT_ARGS"] = shlex.join(["--driver-memory", configured, *cleaned])
    return env


def partitions(count):
    """按每约5000篇规划分区，最多128个；不是单分区行数硬上限。"""
    return max(4, min(128, math.ceil(count / 5000)))


def failure_reason(path):
    """只从尾部识别已知故障，网页文案不回显任意日志、URL或凭据。"""
    with path.open("rb") as stream:
        stream.seek(0, 2)
        size = stream.tell()
        stream.seek(max(0, size - 131072))
        tail = stream.read().decode(errors="replace")
    if "OutOfMemoryError" in tail or "Java heap space" in tail:
        return "Spark内存不足（Java堆溢出）。输入已保留；请加载资源修复后重试固定输入，可用PAPERTRAIL_ANALYSIS_DRIVER_MEMORY调整分析内存。"
    return "Spark作业失败，请检查本任务的spark.log后重试"
