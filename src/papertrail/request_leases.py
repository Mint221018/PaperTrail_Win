"""进程内请求活跃登记；SQLite仍负责跨进程互斥，不因任务暂停清理真实请求。"""

import os
import threading
from pathlib import Path

_lock = threading.Lock()
_active = set()


def _key(database, token):
    return (os.getpid(), str(Path(database).resolve()), token)


def add(database, token):
    with _lock:
        _active.add(_key(database, token))


def remove(database, token):
    with _lock:
        _active.discard(_key(database, token))


def contains(database, token):
    with _lock:
        return _key(database, token) in _active
