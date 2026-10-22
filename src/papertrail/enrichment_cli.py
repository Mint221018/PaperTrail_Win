"""与网页共用的补全命令入口；已有任务可按编号继续，不另建一次性数据流程。"""

import json
import time
from pathlib import Path

from . import auth, admin_store, enrichment_store as repository
from .enrichment_worker import EnrichmentWorker
from .ingest.pilot import exclusive_run
from .store import connect


def run(
    database, account="admin", limit=300, sources=None, job_id=None, only_missing=True
):
    """本机管理员命令：创建或继续任务，短等待遵守来源间隔，长等待留给网页后台恢复。

    返回最终/等待状态。数据库、加密Key和文件继续使用同一套项目路径，不产生临时业务库。
    """
    with connect(database) as db:
        auth.initialize(db)
        admin_store.initialize(db)
        actor = db.execute(
            "SELECT id,role FROM accounts WHERE username=?", (account,)
        ).fetchone()
        if not actor or actor["role"] != "admin":
            raise ValueError(
                "请先启动网页服务建立管理员，或通过--account指定已有管理员名称"
            )
        if job_id is None:
            job_id = repository.enqueue(
                db,
                actor["id"],
                sources or list(repository.STAGES),
                limit=limit,
                only_missing=only_missing,
            )["id"]
        else:
            job = repository.job_view(db, job_id)
            if job["state"] in ("failed", "needs_auth"):
                raise ValueError(
                    "请先在网页检查原因并继续或重试，命令不会自动解除认证或失败状态"
                )
    worker = EnrichmentWorker(database)
    previous = None
    while True:
        try:
            with exclusive_run(Path(database).with_suffix(".worker.lock")):
                worked = worker.step(job_id)
        except RuntimeError as error:
            if "已有数据任务" not in str(error):
                raise
            with connect(database) as db:
                job = repository.job_view(db, job_id)
            print(
                "后台正在处理数据，当前任务和检查点已保留，可在管理工作台查看。",
                flush=True,
            )
            return job
        with connect(database) as db:
            job = repository.job_view(db, job_id)
        stamp = (job["state"], job["stage"], job["done"] // 25)
        if stamp != previous:
            print(
                json.dumps(
                    {
                        key: job[key]
                        for key in (
                            "id",
                            "state",
                            "stage",
                            "done",
                            "total",
                            "message",
                            "next_run",
                        )
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
            previous = stamp
        if job["state"] in (*repository.TERMINAL, "failed", "needs_auth", "paused"):
            return job
        if not worked:
            delay = job["next_run"] - time.time()
            if delay > 60:
                return job
            time.sleep(max(0.1, min(2, delay)))
