"""下载并行时保护同一PDF/文本缓存，其他文件可继续；不锁整个来源或批次。"""

from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
import time

from ..source_budget import DeferredRequest


@contextmanager
def artifact_lock(cache, identity):
    """非阻塞文件锁，进程退出自动释放；占用时交回队列而非重复下载或写坏partial。"""
    # pilot复用此下载器；运行时导入锁工具，避免模块导入形成循环。
    from .pilot import exclusive_run

    lock = Path(cache) / ".locks" / (sha256(identity.encode()).hexdigest() + ".lock")
    guard = exclusive_run(lock)
    try:
        guard.__enter__()
    except RuntimeError as error:
        if "已有数据任务" not in str(error):
            raise
        raise DeferredRequest(
            "同一论文文件正在下载或解析，稍后复用结果", time.time() + 0.5, "queued"
        ) from None
    try:
        yield
    finally:
        guard.__exit__(None, None, None)
