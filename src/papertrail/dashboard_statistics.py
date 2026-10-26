"""控制台公共统计的只读后台缓存；账号、Key、额度和任务控制状态不进入缓存。"""

import copy
import sqlite3
import threading
import time
from collections import OrderedDict
from pathlib import Path


def collect_statistics(db):
    """只读取同一快照，统计完整数量；不访问来源网络、不初始化或写业务表。"""
    from .enrichment_store import coverage_metrics
    from .enrichment_metrics import summary

    publications = {
        row[0]: row[1] for row in db.execute(
            "SELECT COALESCE(json_extract(record_json,'$.download_status'),'not_checked'),count(*) "
            "FROM paper_publications GROUP BY 1"
        )
    }
    assets = {row[0]: row[1] for row in db.execute(
        "SELECT status,count(*) FROM paper_assets GROUP BY status"
    )}
    return {"coverage": coverage_metrics(db, publications), "publications": publications,
            "assets": assets, "metrics": summary(db)}


class StatisticsCache:
    """单后台统计通道，首次立即返回未知；过期值继续显示并标注时间，不阻塞HTTP。

    每个数据库按路径和文件身份隔离，最多保留8项；失败有退避，多个请求共享一次重算。
    缓存只存可重建的公共计数，不是任务事实或控制授权依据。
    """

    def __init__(self, loader=collect_statistics, ttl=30, clock=time.time):
        self.loader, self.ttl, self.clock = loader, ttl, clock
        self.lock = threading.Lock()
        self.entries = OrderedDict()
        self.busy = False

    def snapshot(self, database):
        path = Path(database).resolve()
        stat = path.stat()
        key = (str(path), stat.st_dev, stat.st_ino)
        now = self.clock()
        with self.lock:
            entry = self.entries.setdefault(key, {
                "value": None, "observed_at": None, "expires": 0,
                "refreshing": False, "error": None,
            })
            self.entries.move_to_end(key)
            if now >= entry["expires"] and not self.busy:
                self.busy = entry["refreshing"] = True
                threading.Thread(target=self._refresh, args=(key, path, entry),
                                 name="papertrail-statistics", daemon=True).start()
            while len(self.entries) > 8:
                oldest = next(k for k, v in self.entries.items()
                              if k != key and not v["refreshing"])
                self.entries.pop(oldest)
            return {**copy.deepcopy(entry), "stale": now >= entry["expires"],
                    "refreshing": entry["refreshing"] or entry["value"] is None,
                    "retry_after": 2 if entry["value"] is None else 30}

    def _refresh(self, key, path, entry):
        try:
            deadline = time.monotonic() + 20
            with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2) as db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA query_only=ON")
                db.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
                db.execute("BEGIN")
                observed = self.clock()
                value = self.loader(db)
                db.rollback()
            # close不能只依赖with Connection：它负责事务，不负责关闭连接。
            db.close()
            with self.lock:
                entry.update(value=value, observed_at=observed,
                             expires=self.clock() + self.ttl, error=None)
        except Exception:
            with self.lock:
                entry.update(expires=self.clock() + 5, error="统计暂未更新，稍后重试")
        finally:
            # 异常路径也必须关闭只读连接，避免长时间保留WAL读快照。
            if "db" in locals():
                db.close()
            with self.lock:
                entry["refreshing"] = False
                self.busy = False


statistics_cache = StatisticsCache()


def statistics(db):
    """返回当前数据库统计缓存快照，不等待后台计算。"""
    filename = db.execute("PRAGMA database_list").fetchone()[2]
    return statistics_cache.snapshot(filename)
