"""按篇审核收录复用标准发布链路；独立进程允许暂停/退出时终止本任务Spark。"""

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from .store import connect, write_retry
from .runtime import project_root, hdfs_path
from .data_contract import batch_root
from .work_control import WorkPaused


def context(identity, pages):
    """冻结输入指纹的共享结构；父子进程与标准发布器必须使用相同口径。"""
    return ["admission-v1", identity, pages]


def prepare(identity, pages):
    """内容寻址与标准发布使用同一口径，注册路径先于文件生成。"""
    batch = (
        "admission-"
        + hashlib.sha256(
            json.dumps(
                context(identity, pages), sort_keys=True, ensure_ascii=False
            ).encode()
        ).hexdigest()[:20]
    )
    root = batch_root(project_root(), "openalex", batch, "admin")
    return root, hdfs_path("ingest", "openalex", batch)


def run(database, job, check):
    """队列已保存完整响应；子进程只执行规范化/HDFS/Spark/事务融合，不再抓取。"""
    pages = [json.loads(job["work_json"])]
    root, remote = prepare(job["id"], pages)

    def register(db):
        check()
        db.execute(
            "UPDATE admission_requests SET local_root=?,hdfs_root=? WHERE id=?",
            (str(root.relative_to(project_root())), remote, job["id"]),
        )

    write_retry(database, register)
    root.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable,
        "-m",
        "papertrail.admission_publish",
        "--database",
        str(Path(database).resolve()),
        "--request",
        job["id"],
    ]
    with (root / "admission.log").open("w") as log:
        process = subprocess.Popen(
            command,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=os.name == "posix",
        )
        try:
            while process.poll() is None:
                check()
                time.sleep(0.25)
            if process.returncode:
                raise RuntimeError("按篇发布进程未完成，原始资料保留可重试")
        finally:
            if process.poll() is None:
                if os.name == "posix":
                    os.killpg(process.pid, signal.SIGTERM)
                else:
                    process.terminate()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    if os.name == "posix":
                        os.killpg(process.pid, signal.SIGKILL)
                    else:
                        process.kill()
                    process.wait()
    with connect(database) as db:
        row = db.execute(
            "SELECT report_json FROM admission_requests WHERE id=?", (job["id"],)
        ).fetchone()
    if not row or not row[0]:
        raise ValueError("收录进程没有保存发布回执")
    return json.loads(row[0])


def publish(database, identity):
    """调用与全量入库相同的标准处理器，但不登记领域日期水位或全量覆盖。"""
    from .admin_publish import publish_day
    from .admin_store import yesterday

    with connect(database) as db:
        job = dict(
            db.execute(
                "SELECT * FROM admission_requests WHERE id=?", (identity,)
            ).fetchone()
        )
    report = publish_day(
        database,
        dict(
            id=identity,
            admission=True,
            day=yesterday(),
            created=job["created"],
            group_id="管理员审核按篇收录",
        ),
        [json.loads(job["work_json"])],
    )
    write_retry(
        database,
        lambda db: db.execute(
            "UPDATE admission_requests SET report_json=? WHERE id=?",
            (json.dumps(report, ensure_ascii=False), identity),
        ),
    )
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--request", required=True)
    args = parser.parse_args()
    publish(args.database, args.request)
