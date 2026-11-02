"""引用专用来源适配：精确标识批查OpenAlex，缺项时按可靠DOI查询Crossref。"""

import json
from urllib.parse import urlencode, quote
from .paper_model import doi_key
from .citation_identity import source_key

FIELDS = "id,title,publication_year,doi,authorships,primary_location"


def fetch_openalex(client, keys, phase):
    """同种标识最多25个；返回映射，缺项为None，歧义身份拒绝自动关联。"""
    if not keys or len(keys) > 25:
        raise ValueError("OpenAlex引用批次大小无效")
    by_doi = bool(doi_key(keys[0]))
    kind = "doi:" if by_doi else "openalex:"
    values = [doi_key(key) if by_doi else key.rsplit("/", 1)[1] for key in keys]
    query = dict(
        filter=kind + "|".join(values),
        per_page=100,
        select=FIELDS + (",referenced_works" if phase == "relations" else ""),
    )
    body = client.get("https://api.openalex.org/works?" + urlencode(query))
    if not isinstance(body.get("results"), list) or len(body["results"]) > 100:
        raise ValueError("OpenAlex引用返回结构无效")
    if (body.get("meta") or {}).get("count", len(body["results"])) > len(
        body["results"]
    ):
        raise ValueError("OpenAlex精确身份返回超出单页，未将截断结果当作完整引用资料")
    found = {key: [] for key in keys}
    for work in body["results"]:
        if not isinstance(work, dict) or not source_key(work.get("id")):
            raise ValueError("OpenAlex论文身份无效")
        match = (
            "https://doi.org/" + doi_key(work.get("doi"))
            if by_doi and doi_key(work.get("doi"))
            else work["id"]
        )
        if match in found:
            found[match].append(work)
    result = {}
    for key, works in found.items():
        if len(works) > 1:
            result[key] = dict(error="相同标识返回多条论文，需核对身份")
        elif not works:
            result[key] = None
        else:
            work = works[0]
            refs = work.get("referenced_works")
            if refs is not None and (
                not isinstance(refs, list) or any(not source_key(v) for v in refs)
            ):
                raise ValueError("OpenAlex参考文献结构无效")
            result[key] = dict(
                id=work["id"],
                title=work.get("title"),
                year=work.get("publication_year"),
                doi=doi_key(work.get("doi")),
                authors=[
                    (a.get("author") or {}).get("display_name", "")
                    for a in work.get("authorships", [])
                ],
                venue=((work.get("primary_location") or {}).get("source") or {}).get(
                    "display_name"
                ),
                references=sorted(set(refs)) if isinstance(refs, list) else None,
                original=work,
            )
    return result


def fetch_crossref(client, key):
    """只补DOI可识别的引文；无DOI原始条目留在来源依据中，不猜测论文身份。"""
    doi = doi_key(key)
    if not doi:
        return None
    with client.open(
        "https://api.crossref.org/works/" + quote(doi, safe="")
    ) as response:
        body = json.load(response)
    record = body.get("message")
    if (
        body.get("status") != "ok"
        or not isinstance(record, dict)
        or doi_key(record.get("DOI")) != doi
    ):
        raise ValueError("Crossref引用身份核对未通过")
    refs = record.get("reference")
    if refs is not None and not isinstance(refs, list):
        raise ValueError("Crossref引文结构无效")
    targets = []
    books = {}
    for ref in refs or []:
        if not isinstance(ref, dict):
            raise ValueError("Crossref引文条目无效")
        target = source_key(ref.get("DOI"))
        if target:
            targets.append(target)
            books[target] = dict(
                title=ref.get("article-title"),
                year=ref.get("year"),
                doi=doi_key(target),
                authors=[],
            )
    dates = record.get("published", {}).get("date-parts") or [[]]
    return dict(
        id="https://doi.org/" + doi,
        title=(record.get("title") or [None])[0],
        year=dates[0][0] if dates[0] else None,
        doi=doi,
        authors=[
            " ".join(filter(None, [a.get("given"), a.get("family")]))
            for a in record.get("author", [])
        ],
        venue=(record.get("container-title") or [None])[0],
        references=sorted(set(targets)) if isinstance(refs, list) else None,
        target_books=books,
        unidentified_references=sum(not doi_key(v.get("DOI")) for v in refs or []),
        original=record,
    )


def fetch_incoming(client, key, first, last, cursor):
    """只接受固定OpenAlex身份和年份；反向页须自带引用证据，游标不作为任意URL使用。"""
    if not key.startswith("https://openalex.org/W"):
        raise ValueError("反向引用需先取得可靠OpenAlex身份")
    query = dict(
        filter=f'cites:{key.rsplit("/",1)[1]},publication_year:{first}-{last}',
        cursor=cursor,
        per_page=100,
        select=FIELDS + ",referenced_works",
        sort="publication_date:asc",
    )
    body = client.get("https://api.openalex.org/works?" + urlencode(query))
    rows = body.get("results")
    meta = body.get("meta") or {}
    next_cursor = meta.get("next_cursor")
    if (
        not isinstance(rows, list)
        or len(rows) > 100
        or next_cursor is not None
        and (
            not isinstance(next_cursor, str)
            or len(next_cursor) > 10000
            or next_cursor == cursor
        )
    ):
        raise ValueError("引用者分页结构无效或未前进")
    if "next_cursor" not in meta:
        raise ValueError("引用者页缺少继续游标，不能据此宣布完整")
    records = []

    class Snapshot:
        def get(self, _):
            return {"results": [self.work]}

    for work in rows:
        if not isinstance(work, dict) or not source_key(work.get("id")):
            raise ValueError("引用者身份无效")
        snapshot = Snapshot()
        snapshot.work = work
        record = fetch_openalex(snapshot, [work["id"]], "relations")[work["id"]]
        record["verified_cites"] = (
            key in (record.get("references") or [])
            and type(record.get("year")) is int
            and first <= record["year"] <= last
        )
        records.append(record)
    if not rows and next_cursor:
        raise ValueError("引用者空页仍声称存在下一页，未静默跳过")
    return dict(records=records, next_cursor=next_cursor)
