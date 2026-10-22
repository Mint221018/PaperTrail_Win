"""对arXiv书目自动使用DOI登记信息交叉核对；修正与原始字段同时留存。"""
import hashlib
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from ..io import write_json
from ..store import connect


def arxiv_doi(record):
    """从明确arXiv页面识别登记DOI候选；只有登记服务实际返回才采用，不按题名猜测。"""
    url = record.get("publication_url") or ""
    parsed = urlsplit(url)
    if parsed.hostname in ("arxiv.org", "www.arxiv.org"):
        match = re.fullmatch(r"/abs/(\d{4}\.\d{4,5}|[a-zA-Z.-]+/\d{7})(?:v\d+)?", parsed.path)
        if match:
            return "10.48550/arxiv." + match[1].lower()
    doi = (record.get("doi") or "").lower().removeprefix("https://doi.org/")
    return doi if doi.startswith("10.48550/arxiv.") else None


def reconcile_arxiv(database_path, client, cache="data/enrichment/datacite"):
    """批量核对arXiv书目的标题/作者/年份/DOI，保存来源差异；缺失登记不伪造修正。"""
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    with connect(database_path) as db:
        rows = [dict(row) for row in db.execute("SELECT * FROM bibliographic_records")]
        db.execute("""CREATE TABLE IF NOT EXISTS bibliographic_verifications(
            source_id TEXT PRIMARY KEY,original_json TEXT NOT NULL,registry_json TEXT NOT NULL,
            evidence_url TEXT NOT NULL,checked_at TEXT NOT NULL)""")
    mapping = {}
    for row in rows:
        doi = arxiv_doi(row)
        if doi:
            mapping.setdefault(doi, []).append(row)
    ids, checked, differences, failures = sorted(mapping), 0, 0, 0
    for start in range(0, len(ids), 50):
        group = ids[start:start + 50]
        key = hashlib.sha256("\n".join(group).encode()).hexdigest()
        path = cache / (key + ".json")
        try:
            if path.exists() and time.time() - path.stat().st_mtime < 7 * 86400:
                snapshot = json.loads(path.read_text())
            else:
                params = {"query": "doi:(" + " OR ".join('"' + value + '"' for value in group) + ")",
                          "page[size]": 100, "fields[dois]": "doi,titles,creators,publicationYear,url"}
                snapshot = {"observed_at": datetime.now(timezone.utc).isoformat(),
                            "response": client.json("https://api.datacite.org/dois?" + urlencode(params))}
                write_json(path, snapshot)
            with connect(database_path) as db:
                for item in snapshot["response"]["data"]:
                    attributes = item["attributes"]
                    doi = attributes["doi"].lower()
                    if doi not in group or not attributes.get("titles"):
                        continue
                    title = attributes["titles"][0]["title"]
                    authors = [value.get("name") or " ".join(filter(None, (value.get("givenName"), value.get("familyName")))) for value in attributes.get("creators", [])]
                    for original in mapping[doi]:
                        evidence_url = "https://api.datacite.org/dois/" + doi
                        # 保留第一次发现的原始字段，重复运行不会用修正后的值覆盖审查证据。
                        db.execute("INSERT OR IGNORE INTO bibliographic_verifications VALUES(?,?,?,?,?)", (original["source_id"], json.dumps(original, ensure_ascii=False),
                                   json.dumps(attributes, ensure_ascii=False), evidence_url, snapshot["observed_at"]))
                        db.execute("""UPDATE bibliographic_records SET title=?,authors=?,year=?,doi=?,
                            metadata_source='datacite_arxiv',resolution_status='resolved' WHERE source_id=?""",
                            (title, json.dumps(authors, ensure_ascii=False), attributes.get("publicationYear"), "https://doi.org/" + doi, original["source_id"]))
                        checked += 1
                        differences += re.sub(r"\W", "", title.lower()) != re.sub(r"\W", "", (original.get("title") or "").lower())
        except Exception as error:
            failures += 1
            write_json(cache / (key + "-error.json"), {"error": type(error).__name__, "detail": str(error)[:160]})
        print("registry:", min(start + 50, len(ids)), "/", len(ids), flush=True)
    with connect(database_path) as db:
        audits = db.execute("SELECT original_json,registry_json FROM bibliographic_verifications").fetchall()
    recorded = sum(re.sub(r"\W", "", (json.loads(row[0]).get("title") or "").lower()) !=
                   re.sub(r"\W", "", json.loads(row[1])["titles"][0]["title"].lower()) for row in audits)
    report = {"requested_dois": len(ids), "checked_records": checked, "title_differences_this_run": differences,
              "recorded_title_differences": recorded, "failed_batches": failures}
    write_json(cache / "report.json", report)
    return report
