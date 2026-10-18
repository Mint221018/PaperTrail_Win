"""项目命令入口；采集、上传、计算、发布分步执行，便于重跑与追踪。"""
import argparse
import json
import os
import subprocess
from datetime import date
from pathlib import Path

from .collect import collect


def main():
    parser = argparse.ArgumentParser(description="PaperTrail数据链路与本地工作台")
    commands = parser.add_subparsers(dest="command", required=True)
    fetch = commands.add_parser("collect")
    fetch.add_argument("--query", default="machine learning")
    fetch.add_argument("--limit", type=int, default=100)
    fetch.add_argument("--cutoff", default=date.today().isoformat())
    fetch.add_argument("--output", default="data/raw/openalex")
    yearly = commands.add_parser("collect-yearly")
    yearly.add_argument("--config", default="config/collection/ai_ml_pilot.json")
    yearly.add_argument("--output", default="data/raw/yearly")
    quality = commands.add_parser("quality")
    quality.add_argument("--input", required=True)
    quality.add_argument("--config", default="config/collection/ai_ml_pilot.json")
    quality.add_argument("--output", required=True)
    quality.add_argument("--report", required=True)
    ccf = commands.add_parser("map-ccf")
    ccf.add_argument("--input", required=True)
    ccf.add_argument("--catalog", default="config/reference/ccf2026.json")
    ccf.add_argument("--output", required=True)
    ccf.add_argument("--report", required=True)
    upload = commands.add_parser("upload")
    upload.add_argument("--batch", required=True)
    upload.add_argument("--destination", required=True)
    for name in ["process", "publish"]:
        command = commands.add_parser(name)
        command.add_argument("--input", required=True)
        command.add_argument("--report", required=True)
        if name == "process":
            command.add_argument("--output", required=True)
            command.add_argument("--cutoff", required=True)
        else:
            command.add_argument("--database", default="data/app/papertrail.db")
    web = commands.add_parser("serve")
    web.add_argument("--database", default="data/app/papertrail.db")
    web.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if args.command == "collect":
        print(collect(args.output, args.query, args.limit, args.cutoff))
    elif args.command == "collect-yearly":
        from .sampling import collect_yearly
        print(collect_yearly(args.config, args.output))
    elif args.command == "quality":
        from .quality import audit
        print(json.dumps(audit(args.input, args.config, args.output, args.report), ensure_ascii=False, indent=2))
    elif args.command == "map-ccf":
        from .ccf import enrich
        print(json.dumps(enrich(args.input, args.catalog, args.output, args.report), ensure_ascii=False, indent=2))
    elif args.command == "upload":
        batch = Path(args.batch)
        manifest = json.loads((batch / "manifest.json").read_text())
        if manifest["status"] != "complete":
            raise ValueError("只上传完整采集批次")
        destination = args.destination.rstrip("/") + "/" + manifest["batch_id"]
        # subprocess参数列表避免路径或用户输入被Shell执行；已有目录不覆盖。
        hdfs = str(Path(os.environ.get("HADOOP_HOME", Path.home() / "opt/hadoop")) / "bin/hdfs")
        subprocess.run([hdfs, "dfs", "-mkdir", "-p", args.destination], check=True)
        if subprocess.run([hdfs, "dfs", "-test", "-e", destination]).returncode == 0:
            raise FileExistsError("目标批次已存在，拒绝重复上传：" + destination)
        subprocess.run([hdfs, "dfs", "-put", str(batch), destination], check=True)
        print(destination + "/records.jsonl")
    elif args.command == "process":
        from .pipeline import run_pipeline
        print(json.dumps(run_pipeline(args.input, args.output, args.report, args.cutoff), ensure_ascii=False, indent=2))
    elif args.command == "publish":
        from .store import load_projection
        print("查询投影写入条数：", load_projection(args.input, args.database, args.report))
    else:
        from .server import serve
        serve(args.database, args.port)


if __name__ == "__main__":
    main()
