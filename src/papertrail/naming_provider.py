"""DeepSeek边界：固定HTTPS地址、短请求、无密钥日志，输出须再做领域校验。"""

import json
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ENDPOINT = "https://api.deepseek.com/chat/completions"


class ProviderFailure(Exception):
    """安全的用户消息；不传播可能包含凭据的HTTP响应正文。"""

    def __init__(self, message, retryable=False, retry_after=0):
        super().__init__(message)
        self.retryable = retryable
        self.retry_after = retry_after


def retry_delay(value):
    """兼容来源的秒数及HTTP日期；最多等待一天，避免提前绕过限流。"""
    import time

    try:
        delay = float(value)
    except (TypeError, ValueError):
        try:
            delay = parsedate_to_datetime(value).timestamp() - time.time()
        except (TypeError, ValueError, OverflowError):
            delay = 30
    return min(86400, max(10, delay))


class DeepSeekClient:
    """使用标准库，无新SDK依赖；一次调用最多40秒，不在数据库事务内执行。"""

    def complete(self, key, model, messages, max_tokens=1200):
        request = Request(
            ENDPOINT,
            data=json.dumps(
                dict(
                    model=model,
                    messages=messages,
                    temperature=0.2,
                    max_tokens=max_tokens,
                    response_format={"type": "json_object"},
                    thinking={"type": "disabled"},
                ),
                ensure_ascii=False,
            ).encode(),
            headers={
                "Authorization": "Bearer " + key,
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(request, timeout=40) as response:
                body = response.read(262145)
                if len(body) > 262144:
                    raise ProviderFailure("来源返回内容过大，已停止处理")
                value = json.loads(body)
        except HTTPError as error:
            status = error.code
            delay = retry_delay(error.headers.get("Retry-After"))
            error.close()
            if status == 429:
                raise ProviderFailure(
                    "DeepSeek请求受限，将按等待时间重试", True, delay
                ) from None
            if status in (500, 502, 503, 504):
                raise ProviderFailure(
                    "DeepSeek暂不可用，将稍后重试", True, delay
                ) from None
            message = {
                401: "DeepSeekKey无效，请重新配置",
                402: "DeepSeek余额不足，请检查账户",
                403: "DeepSeek拒绝访问，请检查账户权限",
                400: "DeepSeek未接受模型或请求配置，请检查模型名称",
            }.get(status, "DeepSeek请求未成功，请检查配置")
            raise ProviderFailure(message) from None
        except (URLError, TimeoutError, OSError):
            raise ProviderFailure(
                "暂时无法连接DeepSeek，将稍后重试", True, 15
            ) from None
        except (ValueError, UnicodeError):
            raise ProviderFailure("DeepSeek返回格式异常，请重新生成") from None
        try:
            choice = value["choices"][0]
            usage = value.get("usage", {})
            used = {
                k: max(0, int(usage.get(k, 0)))
                for k in ("prompt_tokens", "completion_tokens", "total_tokens")
            }
            content = choice["message"]["content"]
            if not isinstance(content, str):
                raise ValueError()
            return dict(
                content=content, usage=used, finish_reason=choice.get("finish_reason")
            )
        except (KeyError, IndexError, TypeError, ValueError):
            raise ProviderFailure("DeepSeek返回结构不完整，请重新生成") from None
