"""受控的来源访问：串行请求、间隔、有限重试，不记录API凭据。"""
import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


class SourceClient:
    """单进程来源客户端；arXiv相邻请求至少间隔3.1秒，DataCite至少1秒，其他来源至少0.5秒。"""

    def __init__(self, opener=None):
        self.last_request = {}
        self.opener = opener

    def open(self, url, attempts=3, timeout=45):
        """返回需调用方关闭的响应；短暂故障重试三次，认证/限流失败保留明确状态。"""
        host = urlsplit(url).hostname or ""
        family = "arxiv" if host.endswith("arxiv.org") else host
        interval = 3.1 if family == "arxiv" else (1.0 if host == "api.datacite.org" else 0.5)
        headers = {"User-Agent": "PaperTrail/0.3 academic-research-pilot"}
        key = os.environ.get("OPENALEX_API_KEY")
        if host == "api.openalex.org" and key:
            headers["Authorization"] = "Bearer " + key
        for attempt in range(attempts):
            remaining = interval - (time.monotonic() - self.last_request.get(family, 0))
            if remaining > 0:
                time.sleep(remaining)
            self.last_request[family] = time.monotonic()
            try:
                request = Request(url, headers=headers)
                return self.opener.open(request, timeout=timeout) if self.opener else urlopen(request, timeout=timeout)
            except HTTPError as error:
                if error.code not in (429, 500, 502, 503, 504) or attempt == attempts - 1:
                    raise
                retry = error.headers.get("Retry-After", "")
                time.sleep(min(60, int(retry)) if retry.isdigit() else 2 ** (attempt + 1))
            except (URLError, TimeoutError):
                if attempt == attempts - 1:
                    raise
                time.sleep(2 ** (attempt + 1))

    def json(self, url):
        """读取JSON并关闭连接；HTML验证页不会被当成成功数据。"""
        with self.open(url) as response:
            return json.load(response)
