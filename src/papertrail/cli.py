"""项目命令入口；采集、上传、计算、发布分步执行，便于重跑与追踪。"""

import argparse
import json
import subprocess
from datetime import date
from pathlib import Path

from .collect import collect
from .runtime import hdfs_executable, hdfs_relative_parts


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
    search = commands.add_parser("opensearch-rebuild", help="重建OpenSearch公共论文索引")
    search.add_argument("--database", default="data/app/papertrail.db")
    web = commands.add_parser("serve")
    web.add_argument("--database", default="data/app/papertrail.db")
    web.add_argument("--port", type=int, default=8765)
    supplement = commands.add_parser(
        "enrich", help="创建或继续网页同一套可恢复补全任务"
    )
    supplement.add_argument("--database", default="data/app/papertrail.db")
    supplement.add_argument("--account", default="admin")
    supplement.add_argument("--limit", type=int, default=300)
    supplement.add_argument("--sources", default="arxiv,references,published")
    supplement.add_argument("--job", type=int)
    supplement.add_argument(
        "--recheck", action="store_true", help="也核对已有成功项；有效文件仍复用"
    )
    inspect = commands.add_parser(
        "audit-data", help="审计论文身份、字段、文件；可安全登记旧库基线"
    )
    inspect.add_argument("--database", default="data/app/papertrail.db")
    inspect.add_argument(
        "--record",
        action="store_true",
        help="登记来源基线与已验证文件，不删除或合并论文",
    )
    inspect.add_argument("--report", required=True)
    fresh = commands.add_parser(
        "new-library", help="创建空论文库，可仅保留旧库账号与Key设置；不启动采集"
    )
    fresh.add_argument("--database", default="data/app/papertrail.db")
    fresh.add_argument("--retain-accounts-from")
    screen = commands.add_parser(
        "inspect-cache", help="限量检查缓存论文质量，不抓取外网或修改任务"
    )
    screen.add_argument("--database", default="data/app/papertrail.db")
    screen.add_argument("--job", type=int, required=True)
    screen.add_argument("--limit", type=int, default=80)
    screen.add_argument("--report", required=True)
    search_index = commands.add_parser("search-index",help="查看检索索引，或排队后台重建；不会立即执行全量构建")
    search_index.add_argument("--database",default="data/app/papertrail.db")
    search_index.add_argument("--rebuild",action="store_true",help="排队重建，下次运行网页服务时分批执行")
    args = parser.parse_args()
    if args.command == "search-index":
        from .store import connect,write_retry
        from .search_index import status,schedule_rebuild

        if not Path(args.database).is_file():
            parser.error("数据库不存在，请检查--database路径")
        if args.rebuild:
            print(json.dumps(write_retry(args.database,schedule_rebuild),ensure_ascii=False))
        else:
            with connect(args.database) as db:
                print(json.dumps(status(db),ensure_ascii=False))
    elif args.command == "inspect-cache":
        from .screening_audit import audit_cached
        from .io import write_json

        result = audit_cached(args.database, args.job, args.limit)
        write_json(Path(args.report), result)
        print(
            json.dumps(
                {k: v for k, v in result.items() if k != "items"}, ensure_ascii=False
            )
        )
    elif args.command == "new-library":
        from .library_setup import new_database

        print(
            json.dumps(
                new_database(args.database, args.retain_accounts_from),
                ensure_ascii=False,
                indent=2,
            )
        )
    elif args.command == "audit-data":
        from .paper_audit import audit
        from .io import write_json
        from .ingest.pilot import exclusive_run

        if not Path(args.database).is_file():
            raise ValueError("待审计数据库不存在")
        with exclusive_run(Path(args.database).with_suffix(".worker.lock")):
            result = audit(args.database, args.record)
        write_json(Path(args.report), result)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "enrich":
        from .enrichment_cli import run

        result = run(
            args.database,
            args.account,
            args.limit,
            args.sources.split(","),
            args.job,
            not args.recheck,
        )
        if result["state"] not in ("complete", "completed_with_gaps"):
            raise SystemExit(
                3
            )  # 等待、暂停或失败须由调用方按持久状态区分，不能误报完成。
    elif args.command == "collect":
        print(collect(args.output, args.query, args.limit, args.cutoff))
    elif args.command == "collect-yearly":
        from .sampling import collect_yearly

        print(collect_yearly(args.config, args.output))
    elif args.command == "quality":
        from .quality import audit

        print(
            json.dumps(
                audit(args.input, args.config, args.output, args.report),
                ensure_ascii=False,
                indent=2,
            )
        )
    elif args.command == "map-ccf":
        from .ccf import enrich

        print(
            json.dumps(
                enrich(args.input, args.catalog, args.output, args.report),
                ensure_ascii=False,
                indent=2,
            )
        )
    elif args.command == "upload":
        batch = Path(args.batch)
        manifest = json.loads((batch / "manifest.json").read_text())
        if manifest["status"] != "complete":
            raise ValueError("只上传完整采集批次")
        destination = args.destination.rstrip("/") + "/" + manifest["batch_id"]
        # subprocess参数列表避免路径或用户输入被Shell执行；已有目录不覆盖。
        hdfs_relative_parts(destination)
        hdfs = hdfs_executable()
        subprocess.run([hdfs, "dfs", "-mkdir", "-p", args.destination], check=True)
        if subprocess.run([hdfs, "dfs", "-test", "-e", destination]).returncode == 0:
            raise FileExistsError("目标批次已存在，拒绝重复上传：" + destination)
        subprocess.run([hdfs, "dfs", "-put", str(batch), destination], check=True)
        print(destination + "/records.jsonl")
    elif args.command == "process":
        from .pipeline import run_pipeline

        print(
            json.dumps(
                run_pipeline(args.input, args.output, args.report, args.cutoff),
                ensure_ascii=False,
                indent=2,
            )
        )
    elif args.command == "publish":
        from .store import load_projection

        print(
            "查询投影写入条数：",
            load_projection(args.input, args.database, args.report),
        )
    elif args.command == "opensearch-rebuild":
        from .opensearch_index import configured, rebuild

        try:
            node = configured()
        except ValueError as error:
            parser.error(str(error))
        if not node:
            parser.error("OpenSearch已禁用，请检查PAPERTRAIL_OPENSEARCH_ENABLED")
        if not Path(args.database).is_file():
            parser.error("请先初始化论文数据库")
        print(json.dumps(rebuild(args.database, node, progress=lambda count: print(count, flush=True))))
    else:
        from .server import serve

        serve(args.database, args.port)


if __name__ == "__main__":
    main()
