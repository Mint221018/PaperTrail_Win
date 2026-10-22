"""把获取、导入、补全、HDFS、Spark和查询验证连接起来；不修改已有业务库。"""
import argparse
import hashlib
import re
import json
import subprocess
import threading
from datetime import datetime,timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen
from urllib.parse import urlencode
from ..io import write_json
from ..runtime import hdfs_executable, hdfs_path, hdfs_relative_parts
from ..server import make_handler
from .download import download_snapshot
from .dblp import extract
from .enrichment import enrich_dois
from .batch import process,publish


def content_digest(stream, ignore_cache_hit=False):
    """流式校验批次数据；全文清单的缓存命中标记属于运行信息，不属于论文内容。"""
    digest = hashlib.sha256()
    if ignore_cache_hit:
        for line in stream:
            row = json.loads(line)
            row.pop("cache_hit", None)
            digest.update(json.dumps(row, sort_keys=True, ensure_ascii=False).encode())
            digest.update(b"\n")
    else:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.digest()


def upload(directory,destination):
    """上传目录到独立批次；先写临时目录后改名，失败不伪装为完整批次。"""
    # 上传含暂存目录删除，先限定到当前配置项目根目录，不能只做字符串前缀检查。
    hdfs_relative_parts(destination)
    hdfs=hdfs_executable()
    run=lambda *args,**kwargs: subprocess.run([hdfs,"dfs",*args],**kwargs)
    if run("-test","-e",destination).returncode==0:
        # 已发布路径只允许复用相同清单，不盲目信任同名目录。
        remote=run("-cat",destination+"/manifest.json",capture_output=True,text=True,check=True).stdout
        remote_manifest=json.loads(remote)
        local_manifest=json.loads((Path(directory)/"manifest.json").read_text())
        if "sha256" in local_manifest:
            same=remote_manifest.get("sha256")==local_manifest["sha256"] and remote_manifest.get("dtd_sha256")==local_manifest.get("dtd_sha256")
        else:
            # 重放的缓存命中数和运行时间可不同；按实际数据内容验证是否同一批次。
            ignore_cache_hit = "downloaded" in local_manifest
            with (Path(directory)/"records.jsonl").open("rb") as stream:
                local_hash = content_digest(stream, ignore_cache_hit)
            with subprocess.Popen([hdfs,"dfs","-cat",destination+"/records.jsonl"],stdout=subprocess.PIPE) as reader:
                remote_hash = content_digest(reader.stdout, ignore_cache_hit)
                if reader.wait()!=0: raise RuntimeError("读取HDFS缓存校验失败")
            same=local_hash==remote_hash
        if not same: raise ValueError("HDFS批次数据不同，拒绝覆盖")
        return
    parent=destination.rsplit("/",1)[0]; run("-mkdir","-p",parent,check=True)
    staging=destination+".uploading"
    if run("-test","-e",staging).returncode==0:
        # 只清理本工具的未发布上传目录，已经发布的数据不受影响。
        run("-rm","-r",staging,check=True)
    run("-put",str(directory),staging,check=True)
    run("-mv",staging,destination,check=True)


def verify_api(database):
    """用真实HTTP确认独立投影可分页检索，并按论文身份核对引用与CCF标签。"""
    server=ThreadingHTTPServer(("127.0.0.1",0),make_handler(database))
    worker=threading.Thread(target=server.serve_forever,daemon=True); worker.start()
    base="http://127.0.0.1:"+str(server.server_port)
    try:
        with urlopen(base+"/api/papers?limit=10") as response: result=json.load(response)
        assert result["total"]>0 and len(result["items"])>0
        from ..store import connect
        with connect(database) as connection:
            citation=connection.execute("SELECT paper_id,title,cited_by_count FROM papers WHERE cited_by_count IS NOT NULL LIMIT 1").fetchone()
        citation_verified=False
        if citation:
            with urlopen(base+"/api/papers?"+urlencode({"q":citation["title"],"limit":100})) as response: matches=json.load(response)
            found=next(p for p in matches["items"] if p["paper_id"]==citation["paper_id"])
            assert found["signals"]["citation"]["count"]==citation["cited_by_count"]
            citation_verified=True
        with urlopen(base+"/api/papers?ccf=A&limit=1") as response: grade=json.load(response)
        assert grade["items"][0]["signals"]["ccf"]["rank"]=="A"
        return {"citation_http_verified":citation_verified,"ccf_A_count":grade["total"],"status":"passed","total":result["total"],"page_size":len(result["items"]),"topic_categories":len(result["facets"]),
                "citation_record_available":citation is not None,"ccf_badge_available":any(p["signals"]["ccf"]["rank"] for p in result["items"])}
    finally: server.shutdown(); server.server_close(); worker.join()


def run(snapshot=None,per_year=5,run_name="run01"):
    """执行完整链路；每个阶段独立保留结果，已有处理输出拒绝覆盖，补全可重放缓存。"""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}",run_name): raise ValueError("运行名称格式错误")
    if not 1<=per_year<=100: raise ValueError("每年验证数量须为1至100")
    report_dir=Path("data/reports/iteration002"); report_dir.mkdir(parents=True,exist_ok=True)
    snapshot=Path(snapshot) if snapshot else download_snapshot("data/raw/dblp")
    batch=extract(snapshot,"data/derived/dblp","config/reference/ccf2026.json")
    extra=Path("data/raw/openalex-by-doi")/(batch.name+"-n"+str(per_year))
    enrichment=enrich_dois(batch,extra,per_year)
    if enrichment["failed"]: raise RuntimeError("补全存在网络失败，缓存保留，请先重试失败批次")
    base=hdfs_path("iteration002")+"/"
    upload(snapshot,base+"raw/dblp/"+snapshot.name)
    upload(batch,base+"derived/dblp/"+batch.name)
    upload(extra,base+"raw/openalex/"+extra.name)
    output=base+"processed/"+batch.name+"/"+run_name
    processing=report_dir/(run_name+"-processing.json")
    result=process([base+"derived/dblp/"+batch.name+"/records.jsonl",base+"raw/openalex/"+extra.name+"/records.jsonl"],output,processing,"config/reference/ccf2026.json")
    database=Path("data/app")/("iteration002-"+run_name+".db")
    published=publish(output+"/papers",database,processing)
    verification=verify_api(database)
    summary={"finished_at":datetime.now(timezone.utc).isoformat(),"snapshot":str(snapshot),"batch":str(batch),"enrichment":enrichment,
             "processing":result,"database":str(database),"published_records":published,"api":verification,"hdfs_root":base}
    write_json(report_dir/(run_name+"-summary.json"),summary)
    print(json.dumps(summary,ensure_ascii=False,indent=2),flush=True)
    return summary


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot"); parser.add_argument("--per-year",type=int,default=5); parser.add_argument("--run-name",default="run01")
    args=parser.parse_args(); run(args.snapshot,args.per_year,args.run_name)
