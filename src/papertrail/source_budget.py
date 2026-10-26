"""持久化来源限速与额度等待；等待以next_run记录，不让线程睡到次日。"""

import json
import math
import os
import time
from datetime import datetime
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo
from urllib.error import HTTPError
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.parse import urlsplit, parse_qs

from .store import connect
from . import credentials


class NoCredentialRedirect(HTTPRedirectHandler):
    """来源返回重定向即停止，避免Authorization被客户端转发到其他网站。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def open_source(request, timeout):
    """使用正常TLS校验；凭据请求不跟随重定向。"""
    return build_opener(NoCredentialRedirect()).open(request, timeout=timeout)


class DeferredRequest(Exception):
    """可恢复等待；state区分额度、服务故障与需要人工修复认证。"""

    def __init__(self, message, until, state="waiting_quota"):
        super().__init__(message)
        self.until, self.state = until, state


def retry_at(value, now):
    """接受Retry-After秒数或HTTP日期，不截断服务器要求的长等待。"""
    try:
        return now + max(1, float(value))
    except (ValueError, TypeError):
        try:
            return max(now + 1, parsedate_to_datetime(value).timestamp())
        except (ValueError, TypeError, OverflowError):
            return now + 60


def budget_row(db, credential, create=True):
    """同一真实凭据共用预算；只有内部使用摘要，不向页面返回凭据标识。"""
    if create:
        db.execute(
            "INSERT OR IGNORE INTO source_budgets(source) VALUES(?)",
            (credential.scope,),
        )
    row = db.execute(
        "SELECT * FROM source_budgets WHERE source=?", (credential.scope,)
    ).fetchone()
    # 概览没有观测时返回未知值，不为每次GET创建预算行或争用写槽。
    return (
        row
        if row is not None
        else {
            "source": credential.scope,
            "remaining": None,
            "reset_at": None,
            "blocked_until": 0,
            "requests": 0,
            "observed": None,
            "message": "",
            "next_request": 0,
            "http_status": None,
            "wait_state": "waiting_quota",
        }
    )


def request_interval(url, authenticated):
    """带Key的精确身份批查上限5次/秒；其他操作仍按1秒，日预算不在此重置。

    只接受单个DOI/OpenAlex筛选条件，不能误将语义搜索或复杂查询按更快速率执行。
    """
    parsed = urlsplit(url)
    query = parse_qs(parsed.query)
    filters = query.get("filter", [])
    batch = (
        parsed.path.rstrip("/") == "/works"
        and len(filters) == 1
        and filters[0].startswith(("openalex:", "doi:"))
        and "|" in filters[0]
        and "," not in filters[0]
        and not any(
            k in query for k in ("search", "search.semantic", "semantic_search")
        )
    )
    return 0.2 if authenticated and batch else 1.0


class OpenAlexClient:
    """单次请求固定凭据快照；同凭据共享预算，Key不写入任务、URL或日志。"""

    def __init__(
        self,
        database,
        opener=open_source,
        clock=time.time,
        credential=None,
        telemetry=None,
    ):
        self.database, self.opener, self.clock = database, opener, clock
        self.credential = credential or credentials.resolve(database)
        self.telemetry = telemetry

    def get(self, url, require_list=True):
        """读取列表JSON；受限时抛DeferredRequest及恢复时刻，不返回伪造空列表。"""
        target = urlsplit(url)
        if target.scheme != "https" or target.netloc != "api.openalex.org":
            raise ValueError("凭据只能用于OpenAlex官方HTTPS接口")
        now = self.clock()
        with connect(self.database) as db:
            db.execute("BEGIN IMMEDIATE")
            state = budget_row(db, self.credential)
            if state["blocked_until"] > now:
                raise DeferredRequest(
                    state["message"] or "等待来源额度恢复",
                    state["blocked_until"],
                    state["wait_state"],
                )
            if state["next_request"] > now:
                raise DeferredRequest(
                    "按来源限速排队，即将自动继续",
                    state["next_request"],
                    "queued",
                )
            db.execute(
                "UPDATE source_budgets SET next_request=?,requests=requests+1 WHERE source=?",
                (
                    now + request_interval(url, bool(self.credential.key)),
                    self.credential.scope,
                ),
            )
        headers = {"User-Agent": "PaperTrail/0.5 academic-research"}
        key = self.credential.key
        if key:
            headers["Authorization"] = "Bearer " + key
        started, status = time.perf_counter(), 0
        try:
            with self.opener(Request(url, headers=headers), timeout=45) as response:
                status = getattr(response, "status", 200)
                self.observe(response.headers, self.clock())
                body = json.load(response)
                if not isinstance(body, dict):
                    raise ValueError("来源返回结构不符")
                if require_list and (
                    not isinstance(body.get("results"), list)
                    or not isinstance(body.get("meta"), dict)
                ):
                    raise ValueError("来源返回结构不符，不能据此完成日期区间")
                if not require_list:
                    return self.observe_rate_limit(body)
                return body
        except HTTPError as error:
            status = error.code
            try:
                now = self.clock()
                self.observe(error.headers, now, error.code)
                if error.code in (401, 403):
                    raise DeferredRequest(
                        "OpenAlex认证不可用，请配置有效Key后继续", now, "needs_auth"
                    ) from None
                if error.code == 429:
                    with connect(self.database) as db:
                        row = budget_row(db, self.credential)
                    until = max(
                        retry_at(error.headers.get("Retry-After"), now),
                        row["blocked_until"],
                    )
                    # 429也可能只是每秒限速；必须有本次响应的零余额才能断言额度耗尽。
                    exhausted = row["remaining"] is not None and row["remaining"] <= 0
                    wait_state = "waiting_quota" if exhausted else "waiting_source"
                    message = (
                        "OpenAlex已报告当日剩余额度为0；进度已保存，等待额度恢复后重试"
                        if exhausted
                        else "OpenAlex返回HTTP429（请求受限），未确认当日额度耗尽；遵守来源等待时间后重试"
                    )
                    with connect(self.database) as db:
                        db.execute(
                            "UPDATE source_budgets SET blocked_until=?,message=?,wait_state=? WHERE source=?",
                            (until, message, wait_state, self.credential.scope),
                        )
                    raise DeferredRequest(message, until, wait_state) from None
                if error.code in (500, 502, 503, 504):
                    raise DeferredRequest(
                        "来源暂时不可用，一分钟后重试", now + 60, "waiting_source"
                    ) from None
                raise
            finally:
                error.close()
        finally:
            if self.telemetry:
                self.telemetry(time.perf_counter() - started, status)

    def observe_rate_limit(self, body):
        """额度端点有时无额度响应头；只取白名单数值，丢弃正文回显的api_key。"""
        limits = body.get("rate_limit")
        if not isinstance(limits, dict):
            raise ValueError("OpenAlex额度接口未返回预算结构")
        fields = {
            "credits_remaining": "X-RateLimit-Remaining",
            "resets_in_seconds": "X-RateLimit-Reset",
        }
        headers, safe = {}, {}
        for key, header in fields.items():
            value = limits.get(key)
            if (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(value)
            ):
                headers[header], safe[key] = str(value), value
        self.observe(headers, self.clock())
        return {"rate_limit": safe}

    def observe(self, headers, now, http_status=200):
        """额度单位沿用来源响应；缺失时保持未知，不把请求数换算成伪造剩余额度。"""

        def number(key):
            try:
                return float(headers.get(key))
            except (TypeError, ValueError):
                return None

        remaining, reset = number("X-RateLimit-Remaining"), number("X-RateLimit-Reset")
        # OpenAlex文档定义Reset为距UTC午夜的秒数；若未来改为时间戳也明确兼容。
        reset_at = now + reset if reset is not None and reset < 1000000000 else reset
        with connect(self.database) as db:
            budget_row(db, self.credential)
            db.execute(
                "UPDATE source_budgets SET remaining=?,reset_at=?,observed=?,http_status=? WHERE source=?",
                (remaining, reset_at, now, http_status, self.credential.scope),
            )
            if remaining is not None and remaining <= 0 and reset_at and reset_at > now:
                db.execute(
                    "UPDATE source_budgets SET blocked_until=?,wait_state='waiting_quota',message='OpenAlex已报告当日剩余额度为0，等待来源报告的恢复时间' WHERE source=?",
                    (reset_at, self.credential.scope),
                )
            elif http_status == 200:
                db.execute(
                    "UPDATE source_budgets SET blocked_until=0,message='' WHERE source=?",
                    (self.credential.scope,),
                )


def quota_view(row, now=None, credential=None):
    """转换管理员提示，不包含账号凭据或Authorization。"""
    result = dict(row)
    now = time.time() if now is None else now
    # 到恢复时间也不能捏造新余额：下一次真实响应前，旧观测应标明已过期。
    expired = bool(row["reset_at"] and now >= row["reset_at"])
    if expired:
        status = "上次额度观测已过恢复时间，当前余额待下次请求确认"
    elif row["remaining"] is not None and row["remaining"] <= 0:
        status = "来源已确认当日额度耗尽（剩余0）"
    elif row["blocked_until"] > now:
        status = "请求受限，尚无证据确认当日额度耗尽"
    elif row["remaining"] is not None:
        status = "最近观测仍有可用额度；实际以新请求为准"
    else:
        status = "尚无额度观测"
    result["status_note"], result["observation_expired"] = status, expired
    result["authenticated"] = (
        bool(credential.key) if credential else bool(os.environ.get("OPENALEX_API_KEY"))
    )
    result["credential_label"] = (
        credential.label
        if credential
        else ("服务配置的Key" if result["authenticated"] else "无Key访问")
    )
    result["source"] = "openalex"  # 隐藏内部凭据摘要，不让其他账户拿到可关联标识。
    result["reset_local"] = (
        datetime.fromtimestamp(row["reset_at"], ZoneInfo("Asia/Shanghai")).isoformat()
        if row["reset_at"]
        else None
    )
    result["remaining_note"] = (
        "来源返回的额度单位"
        if row["remaining"] is not None
        else "来源尚未提供，剩余额度未知"
    )
    return result
