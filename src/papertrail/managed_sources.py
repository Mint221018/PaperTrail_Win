"""后台补全的来源访问边界：持久限速、按任务账户选Key、等待交回队列。"""

import json
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from . import credentials
from .ingest.publication import PublicRedirect, validate_public_url
from .source_budget import DeferredRequest, OpenAlexClient, retry_at
from .store import connect


def initialize(db):
    """保存跨任务、跨服务重启的来源访问节奏；不保存请求URL和任何凭据。"""
    db.execute("""CREATE TABLE IF NOT EXISTS source_access(
        source TEXT PRIMARY KEY, next_request REAL NOT NULL DEFAULT 0,
        blocked_until REAL NOT NULL DEFAULT 0, requests INTEGER NOT NULL DEFAULT 0,
        http_status INTEGER, message TEXT NOT NULL DEFAULT '', observed REAL)""")


class ManagedSources:
    """逐次请求客户端，长等待抛DeferredRequest，调用方必须让持久任务保存等待。

    get只接受OpenAlex官方列表接口并使用actor自己的凭据；open用于无凭据的
    arXiv与公开出版社内容。各arXiv主机共享3.1秒间隔，不多线程绕过来源限速。
    opener/clock/sleeper可注入，便于离线验收故障与恢复。
    """

    def __init__(
        self, database, actor, opener=None, clock=time.time, sleeper=time.sleep
    ):
        self.database, self.actor = database, actor
        self.opener = opener or build_opener(PublicRedirect())
        self.clock, self.sleeper = clock, sleeper
        with connect(database) as db:
            initialize(db)

    def get(self, url):
        """固定当前任务账户的Key快照，不读取其他用户的Key或复用匿名封锁。"""
        return OpenAlexClient(
            self.database,
            credential=credentials.resolve(self.database, self.actor),
            clock=self.clock,
        ).get(url)

    def json(self, url):
        """兼容旧书目适配器；新后台仍通过get走账户级额度管理。"""
        if urlsplit(url).hostname == "api.openalex.org":
            return self.get(url)
        with self.open(url) as response:
            return json.load(response)

    def _reserve(self, source, interval):
        # 不在数据库事务内睡眠，其他任务仍可保存自己的进度和管理员操作。
        for _ in range(3):
            now = self.clock()
            with connect(self.database) as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "INSERT OR IGNORE INTO source_access(source) VALUES(?)", (source,)
                )
                row = db.execute(
                    "SELECT * FROM source_access WHERE source=?", (source,)
                ).fetchone()
                if row["blocked_until"] > now:
                    raise DeferredRequest(
                        row["message"], row["blocked_until"], "waiting_source"
                    )
                until = row["next_request"]
                if until <= now:
                    db.execute(
                        "UPDATE source_access SET next_request=?,requests=requests+1 WHERE source=?",
                        (now + interval, source),
                    )
                    return
            delay = until - self.clock()
            if delay > interval + 0.01:
                raise DeferredRequest(
                    "按来源限速排队，稍后自动继续", until, "waiting_source"
                )
            self.sleeper(max(0, delay))
        raise DeferredRequest(
            "来源访问排队中，稍后自动继续", self.clock() + interval, "waiting_source"
        )

    def _defer(self, source, message, until, status=None):
        with connect(self.database) as db:
            db.execute(
                "UPDATE source_access SET blocked_until=?,message=?,http_status=?,observed=? WHERE source=?",
                (until, message, status, self.clock(), source),
            )
        error = DeferredRequest(message, until, "waiting_source")
        # 仅实际服务错误/网络失败计故障次数；预先检查等待和HTTP429不能被当成永久失败。
        error.transient_failure = status in (500, 502, 503, 504) or status is None
        raise error from None

    def open(self, url, attempts=1, timeout=45):
        """单次访问公网页面/PDF；不绕过403，429/服务故障交回队列而非阻塞线程。

        attempts保留旧下载器接口兼容性；此处不内部反复重试，来源恢复后由持久队列重试。
        """
        target = urlsplit(url)
        if target.hostname == "api.openalex.org":
            raise ValueError("OpenAlex请求必须使用账户额度客户端")
        validate_public_url(url)
        arxiv = target.hostname in ("arxiv.org", "export.arxiv.org")
        source = (
            "arxiv"
            if arxiv
            else (
                "dblp"
                if target.hostname in ("dblp.org", "dblp.uni-trier.de")
                else (
                    "crossref"
                    if target.hostname == "api.crossref.org"
                    else "publisher:" + target.hostname
                )
            )
        )
        self._reserve(source, 3.1 if arxiv else 2.0 if source == "dblp" else 1.0)
        try:
            response = self.opener.open(
                Request(
                    url, headers={"User-Agent": "PaperTrail/0.9 academic-research"}
                ),
                timeout=timeout,
            )
            try:
                # 默认opener在每次跳转前检查；终点再核对，避免替换opener时丢失边界。
                validate_public_url(response.url)
                if arxiv and urlsplit(response.url).hostname not in (
                    "arxiv.org",
                    "export.arxiv.org",
                ):
                    raise ValueError("arXiv跳转到非预期来源，拒绝关联")
            except Exception:
                response.close()
                raise
            with connect(self.database) as db:
                db.execute(
                    "UPDATE source_access SET blocked_until=0,message='',http_status=?,observed=? WHERE source=?",
                    (getattr(response, "status", 200), self.clock(), source),
                )
            return response
        except HTTPError as error:
            if error.code in (429, 500, 502, 503, 504):
                code, headers = error.code, error.headers
                error.close()
                self._defer(
                    source,
                    (
                        "来源请求受限，按服务报告的时间继续"
                        if code == 429
                        else "来源暂时不可用，稍后自动重试"
                    ),
                    retry_at(headers.get("Retry-After"), self.clock()),
                    code,
                )
            with connect(self.database) as db:
                db.execute(
                    "UPDATE source_access SET http_status=?,observed=?,message=? WHERE source=?",
                    (error.code, self.clock(), "来源拒绝访问或资源不可用", source),
                )
            # 404/410是单篇不可用；401/403不通过换代理或模拟登录绕过。
            raise
        except (URLError, TimeoutError, OSError):
            self._defer(source, "来源网络连接失败，一分钟后自动重试", self.clock() + 60)
