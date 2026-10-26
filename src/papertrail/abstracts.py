"""定向获取ACL真实摘要：官方XML、可靠身份、批量缓存，不操作业务数据库。"""

import hashlib
import json
import re
import tempfile
import time
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError

from lxml import etree

from .io import write_json
from .paper_model import doi_key
from .source_budget import DeferredRequest, retry_at
from .text import ABSTRACT_RULE_VERSION, abstract_issue
from .work_control import WorkPaused

BASE = "https://raw.githubusercontent.com/acl-org/acl-anthology/master/data/xml/"
MAX_XML_BYTES = 16 * 1024 * 1024


def acl_identity(doi):
    """仅接受ACL新式DOI；文件名只由白名单标识构造，不接受任意URL。"""
    value = doi_key(doi)
    match = re.fullmatch(
        r"10\.18653/v1/(20[0-9]{2})\.([a-z0-9]+(?:-[a-z0-9]+)+)\.([0-9]+)", value or ""
    )
    if not match:
        return None
    venue, volume = match[2].rsplit("-", 1)
    anthology_id = value.split("/", 2)[-1]
    return {
        "doi": value,
        "collection": match[1] + "." + venue,
        "volume": volume,
        "paper": match[3],
        "anthology_id": anthology_id,
    }


def parse_collection(body, collection):
    """读取官方paper/abstract节点，保留行内标记文字；禁用DTD、外部实体和网络访问。"""
    if len(body) > MAX_XML_BYTES or b"<!DOCTYPE" in body.upper():
        raise ValueError("ACL XML大小或DTD不符合读取边界")
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    tree = etree.fromstring(body, parser)
    if tree.tag != "collection" or tree.get("id") != collection:
        raise ValueError("ACL XML合集标识不匹配")

    def text(node):
        return " ".join("".join(node.itertext()).split()) if node is not None else None

    records = {}
    for volume in tree.findall("volume"):
        for paper in volume.findall("paper"):
            identity = (
                collection + "-" + str(volume.get("id")) + "." + str(paper.get("id"))
            )
            if identity in records:
                raise ValueError("ACL XML存在重复论文标识")
            records[identity] = {
                "title": text(paper.find("title")),
                "doi": doi_key(text(paper.find("doi"))),
                "abstract": text(paper.find("abstract")),
                "paper_xml": etree.tostring(paper, encoding="unicode", with_tail=False),
            }
    return records


class AbstractResolver:
    """同一合集24小时复用；client负责来源限速，等待/暂停沿用持久队列控制信号。

    cache是可迁移本地目录，网络和时钟可注入。失败说明只存类型/状态，不记录凭据。
    只补缺失/已拒绝的摘要；不猜测论文身份，也不声称正常文本已逐篇人工核验。
    """

    def __init__(self, client, cache=None, clock=time.time):
        if cache is None:
            from .runtime import project_root

            cache = project_root() / "data/enrichment/cache/acl-abstracts"
        self.client, self.cache, self.clock = client, Path(cache), clock
        self.memory = OrderedDict()

    def _cached(self, collection):
        meta = self.cache / (collection + ".json")
        xml = self.cache / (collection + ".xml")
        try:
            info = json.loads(meta.read_text())
            if info["expires"] <= self.clock():
                return None
            if info["status"] == "waiting":
                raise DeferredRequest(
                    "ACL摘要来源等待恢复", info["expires"], "waiting_source"
                )
            if info["status"] != "complete":
                return {}, info
            body = xml.read_bytes()
            if hashlib.sha256(body).hexdigest() != info["sha256"]:
                return None
            return parse_collection(body, collection), info
        except (OSError, ValueError, KeyError, TypeError, etree.XMLSyntaxError):
            return None

    def _failed(self, collection, state, reason, delay, status=None):
        info = {
            "status": state,
            "reason": reason,
            "expires": self.clock() + delay,
            "observed_at": datetime.fromtimestamp(
                self.clock(), timezone.utc
            ).isoformat(),
            "http_status": status,
        }
        write_json(self.cache / (collection + ".json"), info)
        if state == "waiting":
            raise DeferredRequest(
                "ACL摘要来源暂不可用，稍后继续", info["expires"], "waiting_source"
            )
        return {}, info

    def _load(self, collection):
        from .ingest.artifact_lock import artifact_lock

        check = getattr(self.client, "cancel_check", lambda: None)
        check()
        memory = self.memory.get(collection)
        if memory and memory[1]["expires"] > self.clock():
            self.memory.move_to_end(collection)
            return memory
        result = self._cached(collection)
        if result is None:
            with artifact_lock(self.cache, "acl-abstract:" + collection):
                # 另一下载槽可能已经写好缓存；拿到文件锁后再检查，避免重复请求。
                result = self._cached(collection)
                if result is None:
                    check()
                    try:
                        url = BASE + collection + ".xml"
                        with self.client.open(url, attempts=1, timeout=45) as response:
                            final_url = getattr(response, "url", url)
                            if final_url != url:
                                raise ValueError("ACL元数据跳转到非预期地址")
                            body = response.read(MAX_XML_BYTES + 1)
                            expected = response.headers.get("Content-Length")
                            if expected and len(body) != int(expected):
                                raise ValueError("ACL XML响应长度不完整")
                        check()
                        records = parse_collection(body, collection)
                        observed = datetime.fromtimestamp(
                            self.clock(), timezone.utc
                        ).isoformat()
                        info = {
                            "status": "complete",
                            "url": url,
                            "sha256": hashlib.sha256(body).hexdigest(),
                            "observed_at": observed,
                            "expires": self.clock() + 86400,
                        }
                        self.cache.mkdir(parents=True, exist_ok=True)
                        with tempfile.NamedTemporaryFile(
                            dir=self.cache, suffix=".partial", delete=False
                        ) as stream:
                            temporary = Path(stream.name)
                            try:
                                stream.write(body)
                                stream.flush()
                                temporary.replace(self.cache / (collection + ".xml"))
                            finally:
                                temporary.unlink(missing_ok=True)
                        write_json(self.cache / (collection + ".json"), info)
                        result = records, info
                    except WorkPaused:
                        raise
                    except DeferredRequest as error:
                        if error.state == "queued":
                            raise
                        result = self._failed(
                            collection,
                            "waiting",
                            "source_wait",
                            max(0, error.until - self.clock()),
                        )
                    except HTTPError as error:
                        code, headers = error.code, error.headers
                        error.close()
                        if code in (429, 500, 502, 503, 504):
                            result = self._failed(
                                collection,
                                "waiting",
                                "http_" + str(code),
                                max(
                                    1,
                                    retry_at(headers.get("Retry-After"), self.clock())
                                    - self.clock(),
                                ),
                                code,
                            )
                        else:
                            result = self._failed(
                                collection,
                                "unavailable",
                                "http_" + str(code),
                                21600,
                                code,
                            )
                    except (URLError, TimeoutError, ConnectionError):
                        result = self._failed(
                            collection, "waiting", "network_failure", 60
                        )
                    except (ValueError, etree.XMLSyntaxError):
                        result = self._failed(
                            collection, "unavailable", "invalid_xml_response", 3600
                        )
        self.memory[collection] = result
        self.memory.move_to_end(collection)
        while len(self.memory) > 8:
            self.memory.popitem(last=False)
        return result

    def enrich(self, record):
        """返回新的来源记录；成功含摘要来源/证据，失败保留空摘要与明确原因。"""
        if record.get("abstract") is not None:
            return record
        identity = acl_identity(record.get("doi"))
        if identity is None:
            return record
        records, info = self._load(identity["collection"])
        candidate = records.get(identity["anthology_id"])
        reason = info.get("reason") or "official_record_missing"
        if candidate is not None:
            from .ingest.publication import title_matches

            if candidate["doi"] and candidate["doi"] != identity["doi"]:
                reason = "official_doi_mismatch"
            elif not candidate["title"] or not title_matches(
                record["title"], candidate["title"]
            ):
                reason = "official_title_mismatch"
            elif not abstract_issue(candidate["abstract"], candidate["title"]):
                evidence = {
                    "source": "acl_anthology",
                    "source_id": "https://aclanthology.org/"
                    + identity["anthology_id"]
                    + "/",
                    "metadata_url": info["url"],
                    # 保存命中的原始paper节点；合集缓存刷新后仍能核对当时抽取的依据。
                    "collection": identity["collection"],
                    "volume": identity["volume"],
                    "paper_xml": candidate["paper_xml"],
                    "sha256": info["sha256"],
                    "observed_at": info["observed_at"],
                    "identity_check": (
                        "anthology_id_title_and_doi"
                        if candidate["doi"]
                        else "anthology_id_and_title"
                    ),
                }
                return {
                    **record,
                    "abstract": candidate["abstract"],
                    "abstract_status": "recovered",
                    "abstract_source": evidence["source"],
                    "abstract_source_id": evidence["source_id"],
                    "abstract_observed_at": evidence["observed_at"],
                    "abstract_rule_version": ABSTRACT_RULE_VERSION,
                    "abstract_evidence": json.dumps(evidence, ensure_ascii=False),
                }
            else:
                reason = "official_abstract_" + str(
                    abstract_issue(candidate["abstract"], candidate["title"])
                )
        return {**record, "abstract_recovery_reason": reason}
