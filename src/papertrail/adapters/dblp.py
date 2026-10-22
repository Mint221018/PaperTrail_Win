"""DBLP书目记录适配：保留年份精度及原始场所，不猜测具体发表日期。"""
import re


def normalize(element, batch_id, observed_at, entry, edition):
    """将已完整解析的一条article/inproceedings转换为来源记录；不核定长文资格。"""
    text = lambda name: "".join(element.find(name).itertext()).strip() if element.find(name) is not None else None
    urls = ["".join(node.itertext()).strip() for node in element.findall("ee")]
    dois = [re.sub(r"(?i)^https?://(?:dx\.)?doi\.org/", "", url).lower() for url in urls if re.match(r"https?://(?:dx\.)?doi\.org/10\.", url, re.I)]
    return {"source":"dblp", "source_record_id":"https://dblp.org/rec/"+element.get("key"),
        "batch_id":batch_id,"collected_at":observed_at,"title":text("title"),"year":int(text("year")),
        "publication_date":None,"date_precision":"year","doi":dois[0] if len(set(dois))==1 else None,
        "authors":["".join(node.itertext()).strip() for node in element.findall("author")],
        "venue":entry["name"],"original_venue":text("journal") or text("booktitle"),
        "document_type":element.tag,"abstract":None,"references":None,"cited_by_count":None,
        "source_updated_at":element.get("mdate"),"catalog_entry_id":entry["entry_id"],
        "ccf_rank":entry["rank"],"ccf_edition":edition,"paper_eligibility":"not_checked"}
