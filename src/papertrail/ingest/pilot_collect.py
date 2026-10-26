"""300篇多方向样本：保存原始响应及来源记录，支持同批次恢复。"""
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

from ..adapters.openalex import normalize
from ..io import write_json

ARXIV_ID = re.compile(r"arxiv\.org/(?:abs|pdf)/(\d{4}\.\d{4,5})(v\d+)?(?:\.pdf)?(?:[?#].*)?$")


def arxiv_identity(work):
    """仅从OpenAlex的arXiv来源位置取标识；不把任意外链当作可下载PDF。"""
    for location in work.get("locations", []):
        if (location.get("source") or {}).get("id") != "https://openalex.org/S4306400194":
            continue
        # 旧OpenAlex记录可能只保留DBLP的arXiv目录锚点，按明确标识格式恢复，不用标题猜测。
        anchor = re.search(r"dblp\.(?:org|uni-trier\.de)/.*#abs-(\d{4})-(\d{4,5})$", location.get("landing_page_url") or "")
        if anchor:
            return {"arxiv_id": anchor[1] + "." + anchor[2], "location_version": location.get("version"),
                    "license": location.get("license"), "identity_source": "dblp_arxiv_anchor",
                    "landing_url": "https://arxiv.org/abs/" + anchor[1] + "." + anchor[2]}
        for field in ("pdf_url", "landing_page_url"):
            match = ARXIV_ID.search(location.get(field) or "")
            if match:
                return {"arxiv_id": match[1], "location_version": location.get("version"),
                        "license": location.get("license"), "landing_url": "https://arxiv.org/abs/" + match[1]}
    return None


def collect(config, directory, cutoff, client):
    """按互斥的主分类取得六组样本；不足目标或范围不符时停止，不静默换题补数。

    每组固定随机种子；每日批次保留原响应，跨日期样本可能因来源数据更新而变化。
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    # 与正式收录一致：摘要本地核验，不额外请求ACL。
    rows, assets, seen = [], [], set()
    groups = []
    for group in config["groups"]:
        filters = ["primary_topic.subfield.id:" + str(group["id"]),
                   "from_publication_date:" + config["start_date"], "to_publication_date:" + cutoff,
                   "locations.source.id:S4306400194", "has_abstract:true", "has_references:true"]
        params = {"filter": ",".join(filters), "sample": config["per_group"],
                  "per_page": config["per_group"], "seed": config["seed"]}
        url = "https://api.openalex.org/works?" + urlencode(params)
        cache = directory / (str(group["id"]) + ".json")
        if cache.exists():
            response = json.loads(cache.read_text())
        else:
            response = {"query": url, "observed_at": datetime.now(timezone.utc).isoformat(),
                        "response": client.json(url)}
            write_json(cache, response)
        works = response["response"]["results"]
        if len(works) != config["per_group"]:
            raise ValueError(group["name"] + "来源样本不足，请检查API响应或调整配置")
        for work in works:
            if work["id"] in seen:
                raise ValueError("来源返回重复论文，拒绝重复计数")
            topic = work.get("primary_topic") or {}
            if (topic.get("subfield") or {}).get("id", "").split("/")[-1] != str(group["id"]):
                raise ValueError("论文主分类不符合采集条件")
            if not config["start_date"] <= work["publication_date"] <= cutoff:
                raise ValueError("论文日期超出范围")
            identity = arxiv_identity(work)
            if not identity:
                raise ValueError("arXiv标识缺失，不能验证全文")
            row = normalize(work, directory.parent.name, response["observed_at"])
            # 参考文献列表、被引次数和反向引用者清单分别保存，三者不是同一个概念。
            row["references_observed"] = "referenced_works" in work
            row["pilot_group"] = group["name"]
            rows.append(row)
            assets.append({"source_record_id": work["id"], "title": work["title"],
                           "group": group["name"], **identity})
            seen.add(work["id"])
        groups.append({"id": group["id"], "name": group["name"], "records": len(works)})
        print("metadata:", group["name"], len(works), flush=True)
    temporary = directory / "records.jsonl.partial"
    with temporary.open("w") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    temporary.replace(directory / "records.jsonl")
    write_json(directory / "assets.json", assets)
    write_json(directory / "manifest.json", {"status": "complete", "records": len(rows),
               "cutoff": cutoff, "groups": groups, "configuration": config,
               "scope": "有摘要、参考文献及arXiv版本的计算机六方向样本；非总体代表性样本"})
    return rows, assets
