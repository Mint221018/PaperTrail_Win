"""按DOI取得OpenAlex补充信息；独立缓存成功与失败，保留来源，不覆盖DBLP原值。"""
import hashlib
import json
import os
import time
from datetime import datetime,timezone
from pathlib import Path
from urllib.error import HTTPError,URLError
from urllib.parse import quote
from urllib.request import Request,urlopen
from ..adapters.openalex import normalize
from ..io import write_json


def enrich_dois(batch,output,per_year=10):
    """按每年规范化DOI字典序选择独立验证样本；非总体随机样本，不计算全领域覆盖率。"""
    batch,output=Path(batch),Path(output); output.mkdir(parents=True,exist_ok=True)
    candidates={year:{} for year in range(2020,2027)}
    with (batch/"records.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            row=json.loads(line); doi=row.get("doi"); year=row["year"]
            if doi and year in candidates:
                values=candidates[year]
                if doi not in values and (len(values)<per_year or doi<max(values)):
                    values[doi]=row["source_record_id"]
                    if len(values)>per_year: del values[max(values)]
    summary={"status":"running","sample_rule":"每年DOI字典序前N，链路验证用途","per_year":per_year,"attempted":0,"matched":0,"not_found":0,"failed":0,"cache_hits":0}
    # DOI补全只访问OpenAlex；摘要异常不再触发ACL二次请求。
    rows=[]; cache=output/"responses"; cache.mkdir(exist_ok=True)
    key=os.environ.get("OPENALEX_API_KEY","")
    for year,values in candidates.items():
        for doi in sorted(values):
            path=cache/(hashlib.sha256(doi.encode()).hexdigest()+".json")
            cached=json.loads(path.read_text()) if path.exists() else None
            if cached and cached.get("status") in ("matched","not_found"):
                result=cached; summary["cache_hits"]+=1
            else:
                result={"doi":doi,"sample_year":year,"collected_at":datetime.now(timezone.utc).isoformat()}
                headers={"User-Agent":"PaperTrail/0.2 academic-metadata-pipeline","Accept":"application/json"}
                if key: headers["Authorization"]="Bearer "+key
                for attempt in range(3):
                    try:
                        with urlopen(Request("https://api.openalex.org/works/https://doi.org/"+quote(doi,safe="/"),headers=headers),timeout=30) as response:
                            value=json.load(response)
                        if str(value.get("doi","")).lower().removeprefix("https://doi.org/") != doi: raise ValueError("DOI返回身份不符")
                        result.update(status="matched",work=value); break
                    except HTTPError as error:
                        result.update(status="not_found" if error.code==404 else "failed",http_status=error.code)
                        if error.code not in (429,500,502,503,504) or attempt==2: break
                        delay=error.headers.get("Retry-After",""); time.sleep(min(60,float(delay)) if delay.isdigit() else 2**(attempt+1))
                    except (URLError,TimeoutError,ValueError) as error:
                        result.update(status="failed",error=type(error).__name__)
                        if attempt<2: time.sleep(2**(attempt+1))
                write_json(path,result); time.sleep(0.35)
            summary["attempted"]+=1; summary[result["status"]]+=1
            if result["status"]=="matched":
                row=normalize(result["work"],batch.name,result["collected_at"])
                rows.append(row)
            print(f"enrich {summary['attempted']}: {result['status']}",flush=True)
    temporary=output/"records.jsonl.partial"
    with temporary.open("w") as stream:
        for row in rows: stream.write(json.dumps(row,ensure_ascii=False)+"\n")
    temporary.replace(output/"records.jsonl")
    summary["status"]="complete" if summary["failed"]==0 else "partial"; write_json(output/"manifest.json",summary)
    return summary
