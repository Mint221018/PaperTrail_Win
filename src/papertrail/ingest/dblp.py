"""有界内存扫描完整DBLP快照，按CCF人工智能场所键和年份输出独立候选批次。"""
import gzip
import hashlib
import json
import re
import resource
import sys
import time
from collections import Counter
from datetime import datetime,timezone
from pathlib import Path
from lxml import etree
from ..adapters.dblp import normalize
from ..io import write_json


class LocalDtd(etree.Resolver):
    """只允许显式下载的DBLP DTD；拒绝XML请求任意本地文件或外部网络。"""
    def __init__(self,path): self.path=Path(path).resolve()
    def resolve(self,url,public_id,context):
        if url == "dblp.dtd" or ("://" not in url and Path(url).resolve() == self.path):
            return self.resolve_filename(str(self.path),context)
        raise ValueError("XML引用了非预期外部资源")


def venue_index(catalog):
    """从官方条目的DBLP链接建立精确目录键；歧义键不自动分配等级。"""
    grouped={}
    for entry in catalog["entries"]:
        if entry["field"] != "人工智能": continue
        keys=re.findall(r"/db/((?:conf|journals)/[^/]+)/",entry.get("venue_url",""))
        for key in keys: grouped.setdefault(key,[]).append(entry)
    return {key:items[0] for key,items in grouped.items() if len({(e["rank"],e["name"]) for e in items})==1}


def iter_records(xml_path,dtd_path):
    """遍历完整压缩流并释放处理过的兄弟节点；损坏GZip/XML会抛错而不是截断成功。"""
    with gzip.open(xml_path,"rb") as stream:
        context=etree.iterparse(stream,events=("end",),load_dtd=True,resolve_entities=True,no_network=True)
        context.resolvers.add(LocalDtd(dtd_path))
        for _,element in context:
            parent=element.getparent()
            if parent is not None and parent.tag == "dblp":
                yield element
                element.clear()
                while element.getprevious() is not None: del parent[0]


def extract(snapshot,output,catalog_path,start_year=2020,end_year=2026):
    """完整扫描已校验文件并返回候选批次路径；发布前只写临时文件，失败可重建。"""
    snapshot,output=Path(snapshot),Path(output)
    source=json.loads((snapshot/"manifest.json").read_text())
    if source["status"] != "complete": raise ValueError("下载尚未完整校验")
    catalog=json.loads(Path(catalog_path).read_text()); index=venue_index(catalog)
    config={"snapshot_sha256":source["sha256"],"edition":catalog["edition"],"start":start_year,"end":end_year,"rule":"ai-venue-key-v1"}
    batch=hashlib.sha256(json.dumps(config,sort_keys=True).encode()).hexdigest()[:16]
    directory=output/batch; directory.mkdir(parents=True,exist_ok=True)
    if (directory/"manifest.json").exists():
        old=json.loads((directory/"manifest.json").read_text())
        if old.get("status")=="complete": return directory
    observed=datetime.now(timezone.utc).isoformat(); count=0; years=Counter(); venues=Counter(); total=0; started=time.monotonic()
    temporary=directory/"records.jsonl.partial"
    try:
        with temporary.open("w") as target:
            for element in iter_records(snapshot/"dblp.xml.gz",snapshot/"dblp.dtd"):
                total+=1
                key=element.get("key",""); venue="/".join(key.split("/")[:2]); year=element.findtext("year","")
                if element.tag in ("article","inproceedings") and year.isdigit() and start_year<=int(year)<=end_year and venue in index:
                    row=normalize(element,batch,observed,index[venue],catalog["edition"])
                    target.write(json.dumps(row,ensure_ascii=False)+"\n"); count+=1; years[row["year"]]+=1; venues[venue]+=1
                if total%500000==0: print(f"scanned {total}, selected {count}",flush=True)
        temporary.replace(directory/"records.jsonl")
        peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1024**2 if sys.platform=="darwin" else 1024)
        report={"batch_id":batch,"status":"complete","configuration":config,"snapshot":str(snapshot),"records":count,"scanned_records":total,
            "year_counts":dict(sorted(years.items())),"venue_counts":dict(sorted(venues.items())),"elapsed_seconds":round(time.monotonic()-started,3),"peak_rss_mib":round(peak,1),
            "xml_validation":"well_formed_with_official_dtd_entities_and_gzip_crc","formal_paper_eligibility":"not_checked","current_year_date":"year_only_pending"}
        write_json(directory/"manifest.json",report)
        return directory
    except Exception as error:
        write_json(directory/"manifest.json",{"batch_id":batch,"status":"failed","error":type(error).__name__,"scanned_records":total})
        raise
