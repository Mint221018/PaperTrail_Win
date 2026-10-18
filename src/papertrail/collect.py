"""OpenAlex试点采集器；原始页面、批次信息和处理输入分开保留。"""
import hashlib
import json
import os
import time
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .io import write_json

ENDPOINT = "https://api.openalex.org/works"


def normalize(work, batch_id, collected_at):
    """只映射来源明确给出的字段，不将元数据更新时间当作论文内容版本。"""
    topic = work.get("primary_topic") or {}
    location = work.get("primary_location") or {}
    source = location.get("source") or {}
    inverted = work.get("abstract_inverted_index") or {}
    words = sorted((position, word) for word, positions in inverted.items() for position in positions)
    return {
        "source": "openalex",
        "source_record_id": work["id"],
        "batch_id": batch_id,
        "collected_at": collected_at,
        "title": work.get("title"),
        "year": work.get("publication_year"),
        "publication_date": work.get("publication_date"),
        "document_type": work.get("type"),
        "doi": work.get("doi"),
        "authors": [a["author"].get("display_name", "") for a in work.get("authorships", [])],
        "venue": source.get("display_name"),
        "abstract": " ".join(word for _, word in words) or None,
        "references": work.get("referenced_works") or [],
        "cited_by_count": work.get("cited_by_count") or 0,
        "topic": topic.get("display_name"),
        "source_updated_at": work.get("updated_date"),
    }


def request_page(parameters, api_key, attempts=4):
    headers = {"Accept": "application/json", "User-Agent": "PaperTrail/0.1 academic-prototype"}
    # 密钥放在请求头，不写进URL、原始页面元信息或错误日志。
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    for attempt in range(attempts):
        try:
            request = Request(ENDPOINT + "?" + urlencode(parameters), headers=headers)
            with urlopen(request, timeout=45) as response:
                if "json" not in response.headers.get("Content-Type", ""):
                    raise ValueError("数据源返回非JSON内容，停止采集，避免保存验证页")
                result = json.load(response)
                if not isinstance(result.get("results"), list):
                    raise ValueError("数据源缺少results数组")
                return result
        except HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == attempts - 1:
                raise RuntimeError("OpenAlex请求失败，HTTP状态：" + str(exc.code)) from None
            delay = exc.headers.get("Retry-After", "")
            time.sleep(min(60, float(delay)) if delay.isdigit() else 2 ** (attempt + 1))
        except (URLError, TimeoutError):
            if attempt == attempts - 1:
                raise RuntimeError("OpenAlex网络请求失败；已保留成功页面，可用相同命令续采") from None
            time.sleep(2 ** (attempt + 1))


def collect(output, query="machine learning", limit=100, cutoff=None, start_year=2020):
    cutoff = cutoff or date.today().isoformat()
    end = date.fromisoformat(cutoff)
    if not 2020 <= start_year <= end.year or end > date.today():
        raise ValueError("采集范围需从2020年或之后开始，截止日期不能晚于今天")
    key = os.environ.get("OPENALEX_API_KEY", "")
    if not 1 <= limit <= 10000:
        raise ValueError("本轮采集上限为1—10000条")
    if limit > 100 and not key:
        raise ValueError("超过100条需配置OPENALEX_API_KEY以使用游标分页")
    # 主主题属于计算机科学，且类型为article/preprint；这是试点规则，不声称全领域覆盖。
    filters = f"from_publication_date:{start_year}-01-01,to_publication_date:{cutoff},primary_topic.field.id:17,type:article|preprint"
    configuration = {"query": query, "filter": filters, "limit": limit, "page_size": min(limit, 100)}
    batch_id = hashlib.sha256(json.dumps(configuration, sort_keys=True).encode()).hexdigest()[:16]
    directory = Path(output) / batch_id
    directory.mkdir(parents=True, exist_ok=True)
    manifest_path = directory / "manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text())
        if manifest["configuration"] != configuration:
            raise ValueError("批次配置不一致，拒绝混入不同采集范围")
    else:
        manifest = {"batch_id": batch_id, "configuration": configuration,
                    "started_at": datetime.now(timezone.utc).isoformat(), "status": "collecting"}
        write_json(manifest_path, manifest)
    records, cursor, page, total = [], "*", 1, None
    try:
        while len(records) < limit:
            page_file = directory / f"page-{page:04d}.json"
            if page_file.exists():
                cached = json.loads(page_file.read_text())
                result, collected_at = cached["response"], cached["collected_at"]
            else:
                parameters = {"search": query, "filter": filters, "per_page": configuration["page_size"]}
                parameters.update({"cursor": cursor} if key else {"page": 1})
                result = request_page(parameters, key)
                collected_at = datetime.now(timezone.utc).isoformat()
                # 页面先落盘，再推进游标；进程中断后可以重放缓存，不追加重复数据。
                write_json(page_file, {"collected_at": collected_at, "response": result})
                time.sleep(1)
            total = result.get("meta", {}).get("count")
            records.extend(normalize(work, batch_id, collected_at) for work in result["results"])
            cursor = result.get("meta", {}).get("next_cursor")
            if not result["results"] or not cursor or not key:
                break
            page += 1
        # JSONL是Spark读取的来源记录，原始响应仍保留在page文件中。
        temporary = directory / "records.jsonl.tmp"
        with temporary.open("w", encoding="utf-8") as handle:
            for record in records[:limit]:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        temporary.replace(directory / "records.jsonl")
        manifest.update(status="complete", records=len(records[:limit]), total_matches=total,
                        finished_at=datetime.now(timezone.utc).isoformat(),
                        sampling="相关性排序截取样本，不代表全领域或各年度的完整分布")
        manifest.pop("error", None)
        write_json(manifest_path, manifest)
        return directory
    except Exception as exc:
        manifest.update(status="failed", error=type(exc).__name__)
        write_json(manifest_path, manifest)
        raise
