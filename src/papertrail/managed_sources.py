"""后台补全的来源访问边界：持久限速、按任务账户选Key、等待交回队列。"""

import json
import time
import os
import re
import uuid
import math
import logging
import sqlite3

from . import request_leases
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from . import credentials
from .ingest.publication import PublicRedirect, validate_public_url
from .source_budget import DeferredRequest, OpenAlexClient, retry_at
from .store import connect
from . import enrichment_metrics
from .work_control import WorkPaused


def initialize(db):
    """保存跨任务、跨服务重启的来源访问节奏；不保存请求URL和任何凭据。"""
    db.execute("""CREATE TABLE IF NOT EXISTS source_access(
        source TEXT PRIMARY KEY, next_request REAL NOT NULL DEFAULT 0,
        blocked_until REAL NOT NULL DEFAULT 0, requests INTEGER NOT NULL DEFAULT 0,
        http_status INTEGER, message TEXT NOT NULL DEFAULT '', observed REAL)""")

    columns = {r[1] for r in db.execute("PRAGMA table_info(source_access)")}
    for name, definition in {
        "rate_limit": "REAL",
        "rate_interval": "REAL",
        "concurrency_limit": "INTEGER",
        "limits_observed": "REAL",
    }.items():
        if name not in columns:
            db.execute(
                "ALTER TABLE source_access ADD COLUMN " + name + " " + definition
            )
    db.execute("""CREATE TABLE IF NOT EXISTS source_leases(source TEXT PRIMARY KEY,
        token TEXT NOT NULL,pid INTEGER NOT NULL,expires REAL NOT NULL)""")
    enrichment_metrics.initialize(db)


class TrackedResponse:
    """读完或关闭后释放来源并发槽；计时包括传输正文，不只包含取得响应头。"""

    def __init__(self, response, done):
        self.response, self.done = response, done

    def __getattr__(self, name):
        return getattr(self.response, name)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        if self.done is not None:
            # 释放失败时保留回调供下一次close重试；成功后才消费，避免丢失占用回收。
            callback = self.done
            try:
                self.response.close()
            finally:
                callback()
                self.done = None


class ManagedSources:
    """逐次请求客户端，长等待抛DeferredRequest，调用方必须让持久任务保存等待。

    get只接受OpenAlex官方列表接口并使用actor自己的凭据；open用于无凭据的
    arXiv与公开出版社内容。各arXiv主机共享3.1秒间隔，不多线程绕过来源限速。
    opener/clock/sleeper可注入，便于离线验收故障与恢复。
    """

    def __init__(
        self,
        database,
        actor,
        opener=None,
        clock=time.time,
        sleeper=time.sleep,
        job_id=None,
        stage="",
        cancel_check=None,
    ):
        self.database, self.actor = database, actor
        self.job_id, self.stage = job_id, stage
        self.cancel_check = cancel_check or (lambda: None)
        self.opener = opener
        self.clock, self.sleeper = clock, sleeper
        with connect(database) as db:
            initialize(db)

    def get(self, url):
        """固定请求凭据，至多等待一次短本地间隔；来源故障/额度等待交还持久队列。"""
        self.cancel_check()
        client = OpenAlexClient(
            self.database,
            credential=credentials.resolve(self.database, self.actor),
            clock=self.clock,
            telemetry=lambda elapsed, status: self.metric(
                "openalex",
                requests=1,
                successes=int(status == 200),
                errors=int(status != 200),
                limited=int(status == 429),
                elapsed=elapsed,
            ),
        )
        for attempt in range(3):
            self.cancel_check()
            try:
                return client.get(url)
            except DeferredRequest as error:
                delay = error.until - self.clock()
                # 两批并发共用同一凭据起始间隔。只短等本地排队，不睡到额度恢复。
                if attempt == 2 or error.state != "queued" or not 0 < delay <= 1.05:
                    raise
                self.sleeper(delay)
        raise AssertionError("bounded OpenAlex attempts exhausted")

    def json(self, url):
        """兼容旧书目适配器；新后台仍通过get走账户级额度管理。"""
        if urlsplit(url).hostname == "api.openalex.org":
            return self.get(url)
        with self.open(url) as response:
            return json.load(response)

    def metric(self, source, **values):
        try:
            enrichment_metrics.note(
                self.database, self.job_id, self.stage, source, **values
            )
        except sqlite3.OperationalError as error:
            from .store import locked

            if not locked(error):
                raise
            logging.warning("补全运行指标暂未写入（本地竞争），业务结果仍保留")

    def _headers(self, source, headers):
        """读取实际响应声明；Crossref允许速率可变，缺头则沿用保守1秒默认。"""

        def value(name):
            return headers.get(name) or headers.get(name.title())

        try:
            limit = float(value("x-rate-limit-limit"))
            match = re.fullmatch(r"([0-9.]+)s?", str(value("x-rate-limit-interval")))
            interval = float(match[1]) if match else 0
            concurrency = int(value("x-concurrency-limit") or 1)
            if (
                not math.isfinite(limit)
                or not math.isfinite(interval)
                or limit <= 0
                or interval <= 0
                or concurrency < 1
            ):
                return
        except (TypeError, ValueError):
            return
        with connect(self.database) as db:
            db.execute(
                'UPDATE source_access SET rate_limit=?,rate_interval=?,concurrency_limit=?,limits_observed=?,next_request=CASE WHEN source="crossref" THEN min(next_request,?) ELSE next_request END WHERE source=?',
                (
                    limit,
                    interval,
                    concurrency,
                    self.clock(),
                    self.clock() + max(0.1, interval / limit),
                    source,
                ),
            )

    def _lease(self, source):
        # 当前每来源最多一个未关闭响应；不同来源可并行，始终不超过服务端并发限制。
        token = uuid.uuid4().hex
        with connect(self.database) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM source_leases WHERE source=?", (source,)
            ).fetchone()
            local_active = bool(
                row
                and row["pid"] == os.getpid()
                and request_leases.contains(self.database, row["token"])
            )
            alive = bool(row and (local_active or row["expires"] > self.clock()))
            # 当前进程活着但已不再持有响应，是释放写库失败留下的孤立占用。
            if row and row["pid"] == os.getpid() and not local_active:
                alive = False
            if alive:
                try:
                    os.kill(row["pid"], 0)
                except ProcessLookupError:
                    alive = False
                except PermissionError:
                    pass
            if alive:
                raise DeferredRequest(
                    "同一来源正在处理上一请求，排队继续", self.clock() + 0.25, "queued"
                )
            db.execute(
                "INSERT OR REPLACE INTO source_leases VALUES(?,?,?,?)",
                (source, token, os.getpid(), self.clock() + 3600),
            )
            # 登记放在提交前，同进程另一线程不能在提交后、登记前误回收。
            request_leases.add(self.database, token)
        return token

    def _release(self, source, token):
        from .store import write_retry, locked

        request_leases.remove(self.database, token)
        try:
            write_retry(
                self.database,
                lambda db: db.execute(
                    "DELETE FROM source_leases WHERE source=? AND token=?",
                    (source, token),
                ),
            )
        except sqlite3.OperationalError as error:
            if not locked(error):
                raise
            # 响应已关闭。持久回收暂忙不使下载失败；下一次领取会清除此孤立令牌。
            logging.warning("来源占用回收等待本地数据库；下一次领取自动核对")

    def _reserve(self, source, interval):
        # 不在数据库事务内睡眠，其他任务仍可保存自己的进度和管理员操作。
        for _ in range(3):
            self.cancel_check()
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
                if (
                    source == "crossref"
                    and row["rate_limit"]
                    and row["rate_interval"]
                    and row["limits_observed"]
                    and self.clock() - row["limits_observed"] < 86400
                ):
                    interval = max(0.1, row["rate_interval"] / row["rate_limit"])
                until = row["next_request"]
                if until <= now:
                    db.execute(
                        "UPDATE source_access SET next_request=? WHERE source=?",
                        (now + interval, source),
                    )
                    return
            delay = until - self.clock()
            if delay > interval + 0.01:
                raise DeferredRequest("按来源限速排队，稍后自动继续", until, "queued")
            self.sleeper(max(0, delay))
        raise DeferredRequest(
            "来源访问排队中，稍后自动继续", self.clock() + interval, "queued"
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
        self.cancel_check()
        validate_public_url(url)
        arxiv = urlsplit(url).hostname in ("arxiv.org", "export.arxiv.org")
        leases = {}
        source = None

        def acquire(target_url):
            nonlocal source
            target = urlsplit(target_url)
            if target.hostname == "api.openalex.org":
                raise ValueError("OpenAlex请求必须使用账户额度客户端")
            if arxiv and target.hostname not in ("arxiv.org", "export.arxiv.org"):
                raise ValueError("arXiv跳转到非预期来源，拒绝关联")
            source = (
                "arxiv"
                if target.hostname in ("arxiv.org", "export.arxiv.org")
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
            if source in leases:
                return
            self._reserve(
                source, 3.1 if source == "arxiv" else 2.0 if source == "dblp" else 1.0
            )
            self.cancel_check()
            leases[source] = self._lease(source)
            with connect(self.database) as db:
                db.execute(
                    "UPDATE source_access SET requests=requests+1 WHERE source=?",
                    (source,),
                )

        def release():
            # 保守持有整条跳转链，直至正文关闭；不同入口不能绕过终点的单来源限制。
            for held_source, token in list(leases.items()):
                self._release(held_source, token)
                del leases[held_source]

        started = time.perf_counter()
        response = None
        try:
            acquire(url)
            # 每次open创建跳转回调，避免两个下载线程共享可变的当前来源/令牌。
            opener = self.opener or build_opener(PublicRedirect(acquire))
            response = opener.open(
                Request(
                    url, headers={"User-Agent": "PaperTrail/0.9 academic-research"}
                ),
                timeout=timeout,
            )
            validate_public_url(response.url)
            acquire(response.url)
            with connect(self.database) as db:
                db.execute(
                    "UPDATE source_access SET blocked_until=0,message='',http_status=?,observed=? WHERE source=?",
                    (getattr(response, "status", 200), self.clock(), source),
                )
            self._headers(source, response.headers)

            def done():
                release()
                self.metric(
                    source,
                    requests=1,
                    successes=1,
                    elapsed=time.perf_counter() - started,
                )

            return TrackedResponse(response, done)
        except HTTPError as error:
            release()
            self._headers(source, error.headers)
            self.metric(
                source,
                requests=1,
                errors=1,
                limited=int(error.code == 429),
                elapsed=time.perf_counter() - started,
            )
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
            release()
            self.metric(
                source, requests=1, errors=1, elapsed=time.perf_counter() - started
            )
            self._defer(source, "来源网络连接失败，一分钟后自动重试", self.clock() + 60)

        except Exception:
            if response is not None:
                response.close()
            release()
            raise
