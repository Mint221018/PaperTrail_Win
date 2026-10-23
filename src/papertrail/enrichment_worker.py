"""补全工作器：每次推进一篇的一个阶段，等待与失败均保存到数据库。"""

import json
import time
from urllib.error import URLError

from . import enrichment_store as repository
from .store import connect
from .source_budget import DeferredRequest


class EnrichmentWorker:
    """由唯一管理后台线程调用；测试可注入操作与归档器，生产使用真实来源和HDFS/Spark。

    HTTP请求不持有数据库写事务。每项完成即提交；重启时只选pending，下载器再次校验已有文件。
    """

    def __init__(self, database, operations=None, archiver=None):
        self.database = str(database)
        self.operations = operations
        if archiver is None:
            from .enrichment_archive import archive_job

            archiver = archive_job
        self.archiver = archiver

    def step(self, job_id=None):
        """处理一个到期任务；无可运行任务返回False，处理过返回True。"""
        with connect(self.database) as db:
            row = db.execute(
                """SELECT * FROM enrichment_jobs WHERE state IN
              ('queued','working','processing','waiting_quota','waiting_source') AND next_run<=?
              """
                + (" AND id=?" if job_id is not None else "")
                + " ORDER BY updated,id LIMIT 1",
                (time.time(), int(job_id)) if job_id is not None else (time.time(),),
            ).fetchone()
            if not row:
                return False
            job = dict(row)
            item = next_item(db, job["id"])
            if (
                item is None
                and db.execute(
                    "SELECT 1 FROM enrichment_items WHERE job_id=? AND state='pending' LIMIT 1",
                    (job["id"],),
                ).fetchone()
            ):
                update_waiting(db, job["id"])
                return True
            stage = item["stage"] if item else "archive"
            db.execute(
                "UPDATE enrichment_jobs SET state=?,stage=?,message='',next_run=0,updated=? WHERE id=?",
                ("working" if item else "processing", stage, time.time(), job["id"]),
            )
        try:
            if item:
                self.process(job, item)
            else:
                self.archive(job)
        except DeferredRequest as error:
            self.wait(
                job,
                error.state,
                str(error),
                error.until,
                item,
                getattr(error, "transient_failure", False),
            )
        except (URLError, TimeoutError, ConnectionError):
            self.wait(
                job,
                "waiting_source",
                "网络暂不可用，一分钟后自动继续",
                time.time() + 60,
                item,
                True,
            )
        except Exception as error:
            # 错误只保存类型，避免异常URL包含Key；单篇错误不阻塞其他论文。
            message = "处理失败（" + type(error).__name__ + "），可重试失败项"
            with connect(self.database) as db:
                if item:
                    db.execute(
                        "UPDATE enrichment_items SET state='failed',reason=?,attempts=attempts+1,updated=? WHERE job_id=? AND paper_id=? AND stage=?",
                        (
                            message,
                            time.time(),
                            job["id"],
                            item["paper_id"],
                            item["stage"],
                        ),
                    )
                    db.execute(
                        "UPDATE enrichment_jobs SET message=?,updated=? WHERE id=?",
                        (message, time.time(), job["id"]),
                    )
                else:
                    db.execute(
                        "UPDATE enrichment_jobs SET state=CASE WHEN state='paused' THEN state ELSE 'failed' END,archive_state='failed',message=?,updated=? WHERE id=?",
                        (
                            "HDFS/Spark归档失败（"
                            + type(error).__name__
                            + "），补全结果已保留，可继续归档",
                            time.time(),
                            job["id"],
                        ),
                    )
                repository.event(
                    db,
                    job["id"],
                    message if item else "归档失败；论文结果和检查点已保留",
                )
        return True

    def process(self, job, item):
        """解析同一输入快照后运行一个来源；网络限流直交外层，不标记为缺失。"""
        # 两个不同范围任务可能交叠；前一个刚完成的步骤也应直接复用，不能再次请求来源。
        if not item["retry"]:
            with connect(self.database) as db:
                reused = repository.reusable_result(
                    db, item["paper_id"], item["stage"], job["id"]
                )
                if reused:
                    db.execute(
                        "UPDATE enrichment_items SET state=?,reason=?,details=?,updated=? WHERE job_id=? AND paper_id=? AND stage=?",
                        (
                            reused["state"],
                            "复用其他任务结果：" + reused["reason"],
                            reused["details"],
                            reused["updated"],
                            job["id"],
                            item["paper_id"],
                            item["stage"],
                        ),
                    )
                    return
        if self.operations is None:
            from .enrichment_ops import EnrichmentOperations

            operations = EnrichmentOperations(self.database, job["actor"])
        else:
            operations = self.operations
        work = json.loads(item["work_json"]) if item["work_json"] else None
        if item["stage"] != "crossref" and hasattr(operations, "resolve_work"):
            work = operations.resolve_work(item["paper_id"], work)
            if item["work_json"] is None:
                with connect(self.database) as db:
                    db.execute(
                        "UPDATE enrichment_papers SET work_json=? WHERE job_id=? AND paper_id=?",
                        (
                            json.dumps(work, ensure_ascii=False),
                            job["id"],
                            item["paper_id"],
                        ),
                    )
                    repository.remember(db, [work])
        result = operations.run(
            item["stage"], item["paper_id"], work, retry=bool(item["retry"])
        )
        if result.get("state") not in repository.ITEM_STATES or not isinstance(
            result.get("reason"), str
        ):
            raise ValueError("来源结果协议无效")
        details = dict(result.get("details", {}))
        with connect(self.database) as db:
            if result["state"] == "complete" and item["stage"] in (
                "arxiv",
                "published",
            ):
                from .paper_repository import remember_version

                if item["stage"] == "arxiv":
                    asset = (
                        db.execute(
                            "SELECT * FROM paper_assets WHERE paper_id=?",
                            (item["paper_id"],),
                        ).fetchone()
                        if db.execute(
                            "SELECT 1 FROM sqlite_master WHERE name='paper_assets'"
                        ).fetchone()
                        else None
                    )
                    record = dict(asset) if asset else {}
                else:
                    asset = (
                        db.execute(
                            "SELECT record_json FROM paper_publications WHERE paper_id=?",
                            (item["paper_id"],),
                        ).fetchone()
                        if db.execute(
                            "SELECT 1 FROM sqlite_master WHERE name='paper_publications'"
                        ).fetchone()
                        else None
                    )
                    record = json.loads(asset[0]) if asset else {}
                remember_version(db, item["paper_id"], item["stage"], record)
            # 固定本项实际取得的文件记录；其他任务以后更新版本不能改写本任务的归档指向。
            if result["state"] == "complete" and item["stage"] == "arxiv":
                saved = (
                    db.execute(
                        "SELECT * FROM paper_assets WHERE paper_id=?",
                        (item["paper_id"],),
                    ).fetchone()
                    if "paper_assets"
                    in {
                        r[0]
                        for r in db.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        )
                    }
                    else None
                )
                if saved:
                    details["artifact"] = dict(saved)
            elif result["state"] == "complete" and item["stage"] == "published":
                saved = (
                    db.execute(
                        "SELECT record_json FROM paper_publications WHERE paper_id=?",
                        (item["paper_id"],),
                    ).fetchone()
                    if "paper_publications"
                    in {
                        r[0]
                        for r in db.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        )
                    }
                    else None
                )
                if saved:
                    details["artifact"] = json.loads(saved[0])
            details = json.dumps(details, ensure_ascii=False)
            db.execute(
                "UPDATE enrichment_items SET state=?,reason=?,attempts=attempts+1,updated=?,details=? WHERE job_id=? AND paper_id=? AND stage=?",
                (
                    result["state"],
                    result["reason"],
                    time.time(),
                    details,
                    job["id"],
                    item["paper_id"],
                    item["stage"],
                ),
            )
            # 管理员在HTTP请求期间点暂停，提交结果后保留暂停状态。
            db.execute(
                "UPDATE enrichment_jobs SET updated=?,message=? WHERE id=?",
                (time.time(), result["reason"], job["id"]),
            )
            if result["state"] == "failed":
                repository.event(db, job["id"], item["stage"] + "：" + result["reason"])

    def wait(self, job, state, message, until, item=None, transient_failure=False):
        """等待固定到单篇阶段；可继续其他论文，429/额度等待不会消耗故障重试次数。"""
        with connect(self.database) as db:
            if item:
                db.execute(
                    "UPDATE enrichment_items SET next_run=?,wait_state=?,reason=?,network_errors=network_errors+?,attempts=attempts+?,updated=? WHERE job_id=? AND paper_id=? AND stage=?",
                    (
                        until,
                        state,
                        message,
                        int(transient_failure),
                        int(transient_failure),
                        time.time(),
                        job["id"],
                        item["paper_id"],
                        item["stage"],
                    ),
                )
                count = db.execute(
                    "SELECT network_errors FROM enrichment_items WHERE job_id=? AND paper_id=? AND stage=?",
                    (job["id"], item["paper_id"], item["stage"]),
                ).fetchone()[0]
                if transient_failure and count >= 3:
                    message = "来源连续3次不可用；已继续其他论文，可单独重试此失败项"
                    db.execute(
                        "UPDATE enrichment_items SET state='failed',reason=?,next_run=0 WHERE job_id=? AND paper_id=? AND stage=?",
                        (message, job["id"], item["paper_id"], item["stage"]),
                    )
                if state == "needs_auth":
                    db.execute(
                        "UPDATE enrichment_jobs SET state=CASE WHEN state='paused' THEN state ELSE 'needs_auth' END,next_run=0,message=?,updated=? WHERE id=?",
                        (message, time.time(), job["id"]),
                    )
                elif (
                    next_item(db, job["id"]) is not None
                    or not db.execute(
                        "SELECT 1 FROM enrichment_items WHERE job_id=? AND state='pending' LIMIT 1",
                        (job["id"],),
                    ).fetchone()
                ):
                    db.execute(
                        "UPDATE enrichment_jobs SET state=CASE WHEN state='paused' THEN state ELSE 'working' END,next_run=0,message=?,updated=? WHERE id=?",
                        (message + "；其余可运行论文继续处理", time.time(), job["id"]),
                    )
                else:
                    update_waiting(db, job["id"])
            else:
                db.execute(
                    "UPDATE enrichment_jobs SET state=CASE WHEN state='paused' THEN state ELSE ? END,next_run=?,message=?,updated=? WHERE id=?",
                    (state, until, message, time.time(), job["id"]),
                )
            repository.event(db, job["id"], message)

    def archive(self, job):
        """全部选定项有结果后做真实HDFS归档与Spark核验，成功才关闭任务。"""
        result = self.archiver(self.database, job["id"])
        with connect(self.database) as db:
            view = repository.job_view(db, job["id"])
            state = (
                "completed_with_gaps"
                if view["failed"] or view["missing"]
                else "complete"
            )
            message = "已归档并核验；" + (
                "部分信息来源未提供、不可访问或需核对，详见逐项结果"
                if state == "completed_with_gaps"
                else "所选步骤全部完成"
            )
            db.execute(
                "UPDATE enrichment_jobs SET state=?,stage='archive',archive_state='complete',archive_path=?,message=?,next_run=0,updated=? WHERE id=?",
                (state, result["path"], message, time.time(), job["id"]),
            )
            repository.event(db, job["id"], message)


_STAGE_ORDER = "CASE {alias}.stage WHEN 'crossref' THEN -1 WHEN 'arxiv' THEN 0 WHEN 'references' THEN 1 ELSE 2 END"


def frontier_sql():
    """一个论文只有最前面的pending阶段可运行，避免跳过其自身检查点。"""
    return (
        " NOT EXISTS (SELECT 1 FROM enrichment_items earlier WHERE earlier.job_id=i.job_id "
        "AND earlier.paper_id=i.paper_id AND earlier.state='pending' AND "
        + _STAGE_ORDER.format(alias="earlier")
        + "<"
        + _STAGE_ORDER.format(alias="i")
        + ")"
    )


def next_item(db, identity):
    """按阶段优先选择到期项；一个来源在等待不阻止其他论文命中缓存或其他来源。"""
    row = db.execute(
        "SELECT i.*,p.work_json FROM enrichment_items i JOIN enrichment_papers p "
        "ON p.job_id=i.job_id AND p.paper_id=i.paper_id WHERE i.job_id=? AND i.state='pending' AND i.next_run<=? AND "
        + frontier_sql()
        + " ORDER BY "
        + _STAGE_ORDER.format(alias="i")
        + ",i.paper_id LIMIT 1",
        (identity, time.time()),
    ).fetchone()
    return dict(row) if row else None


def update_waiting(db, identity):
    """所有可前进项均在等待时，页面显示最早恢复时刻及对应原因。"""
    row = db.execute(
        "SELECT i.next_run,i.wait_state,i.reason FROM enrichment_items i WHERE i.job_id=? AND i.state='pending' AND "
        + frontier_sql()
        + " ORDER BY i.next_run LIMIT 1",
        (identity,),
    ).fetchone()
    if row:
        db.execute(
            "UPDATE enrichment_jobs SET state=CASE WHEN state='paused' THEN state ELSE ? END,next_run=?,message=?,updated=? WHERE id=?",
            (
                row["wait_state"] or "waiting_source",
                row["next_run"],
                row["reason"],
                time.time(),
                identity,
            ),
        )
