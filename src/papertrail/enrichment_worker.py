"""补全工作器：每次推进一篇的一个阶段，等待与失败均保存到数据库。"""

import json
import time
import os
import threading
import logging
import uuid
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from urllib.error import URLError

from . import enrichment_store as repository
from .store import connect
from .source_budget import DeferredRequest
from .work_control import WorkPaused


class EnrichmentWorker:
    """由唯一管理后台线程调用；测试可注入操作与归档器，生产使用真实来源和HDFS/Spark。

    HTTP请求不持有数据库写事务。每项完成即提交；重启时只选pending，下载器再次校验已有文件。
    """

    def __init__(self, database, operations=None, archiver=None, download_slots=2):
        if download_slots not in (1, 2):
            raise ValueError("下载槽数只能为1或2")
        self.download_slots = download_slots
        self.database = str(database)
        self.operations = operations
        if archiver is None:
            from .enrichment_archive import archive_job

            archiver = archive_job
        self.archiver = archiver
        self.executor = ThreadPoolExecutor(
            max_workers=2 + download_slots, thread_name_prefix="papertrail-enrich"
        )
        self.stop_event = threading.Event()
        self.futures = {}
        self.next_lane = {}

    def dispatch(self):
        """四个执行槽：书目1、下载2、归档1；来源客户端仍限制同站点访问。"""
        if self.stop_event.is_set():
            return
        for lane, future in list(self.futures.items()):
            if future.done():
                try:
                    worked = future.result()
                    self.next_lane[lane] = time.time() + (0 if worked else 0.5)
                except Exception as error:
                    logging.warning(
                        "补全%s通道未执行（%s）", lane, type(error).__name__
                    )
                    self.next_lane[lane] = time.time() + 0.5
                del self.futures[lane]
        with connect(self.database) as db:
            from .data_lifecycle import blocked

            if blocked(db):
                return
            runnable = db.execute(
                "SELECT 1 FROM enrichment_jobs WHERE state IN ('queued','working','processing','waiting_quota','waiting_source') AND next_run<=? LIMIT 1",
                (time.time(),),
            ).fetchone()
        if not runnable:
            return
        slots = [("metadata", "metadata"), ("documents", "documents")]
        if self.download_slots == 2:
            slots.append(("documents-2", "documents"))
        slots.append(("archive", "archive"))
        for slot, lane in slots:
            if slot not in self.futures and self.next_lane.get(slot, 0) <= time.time():
                self.futures[slot] = self.executor.submit(self.step, None, lane)

    def busy(self):
        return any(not f.done() for f in self.futures.values()) or active_leases(
            self.database
        )

    def check(self, identity):
        """只在请求边界检查，暂停不当成失败，也不强行中止正在写入的响应。"""
        from .data_lifecycle import blocked

        if self.stop_event.is_set():
            raise WorkPaused()
        with connect(self.database) as db:
            row = db.execute(
                "SELECT state FROM enrichment_jobs WHERE id=?", (identity,)
            ).fetchone()
            if not row or row[0] in ("paused", "cancelled") or blocked(db):
                raise WorkPaused()

    def step(self, job_id=None, lane=None):
        """处理一个到期任务；无可运行任务返回False，处理过返回True。"""
        with connect(self.database) as db:
            db.execute("BEGIN IMMEDIATE")
            recover_leases(db)
            from .data_lifecycle import blocked

            if blocked(db):
                return False
            clause = ""
            if lane == "metadata":
                clause = " AND EXISTS(SELECT 1 FROM enrichment_items z WHERE z.job_id=enrichment_jobs.id AND z.state='pending' AND z.stage IN ('crossref','references','titles') AND z.lease='')"
            elif lane == "documents":
                clause = " AND EXISTS(SELECT 1 FROM enrichment_items z WHERE z.job_id=enrichment_jobs.id AND z.state='pending' AND z.stage IN ('arxiv','published') AND z.lease='')"
            elif lane == "archive":
                clause = " AND NOT EXISTS(SELECT 1 FROM enrichment_items z WHERE z.job_id=enrichment_jobs.id AND z.state='pending') AND archive_lease=''"
            row = db.execute(
                """SELECT * FROM enrichment_jobs WHERE state IN
              ('queued','working','processing','waiting_quota','waiting_source') AND next_run<=?
              """
                + (" AND id=?" if job_id is not None else "")
                + clause
                + " ORDER BY updated,id LIMIT 1",
                (time.time(), int(job_id)) if job_id is not None else (time.time(),),
            ).fetchone()
            if not row:
                return False
            job = dict(row)
            item = next_item(db, job["id"], lane)
            if (
                item is None
                and db.execute(
                    "SELECT 1 FROM enrichment_items WHERE job_id=? AND state='pending' LIMIT 1",
                    (job["id"],),
                ).fetchone()
            ):
                if lane is None:
                    update_waiting(db, job["id"])
                return False
            stage = item["stage"] if item else "archive"
            if not item and lane not in (None, "archive"):
                return False
            token = uuid.uuid4().hex
            if item:
                db.execute(
                    "UPDATE enrichment_items SET lease=?,lease_pid=?,lease_until=? WHERE job_id=? AND paper_id=? AND stage=?",
                    (
                        token,
                        os.getpid(),
                        time.time() + 3600,
                        job["id"],
                        item["paper_id"],
                        stage,
                    ),
                )
            else:
                if job["archive_lease"]:
                    return False
                db.execute(
                    "UPDATE enrichment_jobs SET archive_lease=?,archive_pid=?,archive_until=? WHERE id=?",
                    (token, os.getpid(), time.time() + 3600, job["id"]),
                )
            db.execute(
                "UPDATE enrichment_jobs SET state=?,stage=?,message='',next_run=0,updated=? WHERE id=?",
                ("working" if item else "processing", stage, time.time(), job["id"]),
            )
        started = time.perf_counter()
        try:
            if item:
                self.process(job, item)
            else:
                self.archive(job)
        except WorkPaused:
            pass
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
        except sqlite3.OperationalError as error:
            from .store import locked

            if locked(error):
                self.wait(
                    job,
                    "queued",
                    "本地数据库写入排队，进度保留后继续",
                    time.time() + 1,
                    item,
                    False,
                )
            else:
                with connect(self.database) as db:
                    if item:
                        db.execute(
                            "UPDATE enrichment_items SET state='failed',reason='本地数据库处理失败，需检查后重试' WHERE job_id=? AND paper_id=? AND stage=?",
                            (job["id"], item["paper_id"], stage),
                        )
                    else:
                        db.execute(
                            "UPDATE enrichment_jobs SET state=CASE WHEN state='paused' THEN state ELSE 'failed' END,archive_state='failed',message='本地数据库归档失败，需检查后重试' WHERE id=?",
                            (job["id"],),
                        )
        except RuntimeError as error:
            if not item and "已有数据任务" in str(error):
                self.wait(
                    job, "queued", "等待本地HDFS/Spark归档队列", time.time() + 0.5
                )
            else:
                with connect(self.database) as db:
                    if item:
                        db.execute(
                            "UPDATE enrichment_items SET state='failed',reason='本地处理失败，可重试' WHERE job_id=? AND paper_id=? AND stage=?",
                            (job["id"], item["paper_id"], item["stage"]),
                        )
                    else:
                        db.execute(
                            "UPDATE enrichment_jobs SET state=CASE WHEN state='paused' THEN state ELSE 'failed' END,archive_state='failed',message='本地归档失败，可重试' WHERE id=?",
                            (job["id"],),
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
        finally:
            from .enrichment_metrics import note

            with connect(self.database) as db:
                if item:
                    db.execute(
                        "UPDATE enrichment_items SET lease='',lease_until=0 WHERE lease=?",
                        (token,),
                    )
                else:
                    db.execute(
                        "UPDATE enrichment_jobs SET archive_lease='',archive_until=0 WHERE archive_lease=?",
                        (token,),
                    )
                current = db.execute(
                    "SELECT state FROM enrichment_jobs WHERE id=?", (job["id"],)
                ).fetchone()
                if current and current[0] not in (
                    *repository.TERMINAL,
                    "paused",
                    "needs_auth",
                    "failed",
                ):
                    leased = db.execute(
                        "SELECT 1 FROM enrichment_items WHERE job_id=? AND lease!='' LIMIT 1",
                        (job["id"],),
                    ).fetchone()
                    if next_item(db, job["id"]) is not None or leased:
                        db.execute(
                            "UPDATE enrichment_jobs SET state='working',next_run=0 WHERE id=?",
                            (job["id"],),
                        )
                    elif db.execute(
                        "SELECT 1 FROM enrichment_items WHERE job_id=? AND state='pending' LIMIT 1",
                        (job["id"],),
                    ).fetchone():
                        update_waiting(db, job["id"])
            note(
                self.database,
                job["id"],
                stage,
                "pipeline",
                steps=1,
                step_seconds=time.perf_counter() - started,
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
        self.check(job["id"])
        if item["stage"] == "titles":
            result = self.titles(job, item)
            operations = None
        elif self.operations is None:
            from .enrichment_ops import EnrichmentOperations

            operations = EnrichmentOperations(
                self.database,
                job["actor"],
                job_id=job["id"],
                cancel_check=lambda: self.check(job["id"]),
            )
        else:
            operations = self.operations
        work = json.loads(item["work_json"]) if item["work_json"] else None
        if item["stage"] not in ("crossref", "titles") and hasattr(
            operations, "resolve_work"
        ):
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
        if item["stage"] != "titles":
            result = operations.run(
                item["stage"], item["paper_id"], work, retry=bool(item["retry"])
            )
        if result.get("state") not in repository.ITEM_STATES or not isinstance(
            result.get("reason"), str
        ):
            raise ValueError("来源结果协议无效")
        details = dict(result.get("details", {}))
        with connect(self.database) as db:
            if item["stage"] in ("crossref", "references"):
                from . import reference_queue

                reference_queue.attach(db, job["id"], item["paper_id"])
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

    def titles(self, job, item):
        """先完整登记本批共享目标，再一次一请求补漏；局部分批显示排队而非来源限流。"""
        from . import reference_queue
        from .managed_sources import ManagedSources

        with connect(self.database) as db:
            pending = db.execute(
                """SELECT e.paper_id FROM enrichment_papers e WHERE e.job_id=? AND NOT EXISTS
                (SELECT 1 FROM reference_preparations p WHERE p.job_id=e.job_id AND p.paper_id=e.paper_id) LIMIT 50""",
                (job["id"],),
            ).fetchall()
            for p in pending:
                reference_queue.attach(db, job["id"], p[0])
                db.execute(
                    "INSERT OR IGNORE INTO reference_preparations VALUES(?,?)",
                    (job["id"], p[0]),
                )
            more = (
                db.execute(
                    "SELECT count(*) FROM enrichment_papers WHERE job_id=?",
                    (job["id"],),
                ).fetchone()[0]
                > db.execute(
                    "SELECT count(*) FROM reference_preparations WHERE job_id=?",
                    (job["id"],),
                ).fetchone()[0]
            )
        if more:
            raise DeferredRequest(
                "正在汇总共享书目，排队继续", time.time() + 0.05, "queued"
            )
        client = ManagedSources(
            self.database,
            job["actor"],
            job_id=job["id"],
            stage="titles",
            cancel_check=lambda: self.check(job["id"]),
        )
        reference_queue.run_batch(
            self.database, job, client, lambda: self.check(job["id"])
        )
        with connect(self.database) as db:
            status = reference_queue.progress(db, job["id"], item["paper_id"])
        if status["pending"]:
            raise DeferredRequest(
                (
                    "来源暂不可用，按检查点等待重试"
                    if status["retrying"] == status["pending"]
                    else "共享书目分批处理，排队继续"
                ),
                max(time.time() + 0.05, status["next_run"]),
                (
                    "waiting_source"
                    if status["retrying"] == status["pending"]
                    else "queued"
                ),
            )
        gaps = status["not_returned"] + status["not_found"] + status["missing_title"]
        return {
            "state": (
                "failed"
                if status["failed"]
                else (
                    "needs_review"
                    if status["needs_review"]
                    else "missing" if gaps else "complete"
                )
            ),
            "reason": (
                "书目查询失败，可单独重试"
                if status["failed"]
                else (
                    "来源题名仍有缺项，已保存原因与复查时间"
                    if gaps
                    else "共享书目已补齐或本篇没有可查询的书目标识"
                )
            ),
            "details": status,
        }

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
        self.check(job["id"])
        if job["archive_state"] == "complete" and job["archive_path"]:
            result = {"path": job["archive_path"]}
        elif self.operations is None:
            from .ingest.pilot import exclusive_run
            from .runtime import project_root

            with exclusive_run(project_root() / "data/pilot/.run.lock"):
                result = self.archiver(self.database, job["id"])
        else:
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
                "UPDATE enrichment_jobs SET state=CASE WHEN state='paused' THEN state ELSE ? END,stage='archive',archive_state='complete',archive_path=?,message=?,next_run=0,updated=? WHERE id=?",
                (state, result["path"], message, time.time(), job["id"]),
            )
            repository.event(db, job["id"], message)


_STAGE_ORDER = "CASE {alias}.stage WHEN 'crossref' THEN 0 WHEN 'references' THEN 1 WHEN 'titles' THEN 2 WHEN 'arxiv' THEN 3 ELSE 4 END"


def frontier_sql():
    """书目集中查询须等待本任务原始引文登记完；下载独立，不依赖书目网络结果。"""
    return "(i.stage!='titles' OR NOT EXISTS(SELECT 1 FROM enrichment_items earlier WHERE earlier.job_id=i.job_id AND earlier.stage IN ('crossref','references') AND earlier.state='pending'))"


def next_item(db, identity, lane=None):
    clause = (
        " AND i.stage IN ('crossref','references','titles')"
        if lane == "metadata"
        else (
            " AND i.stage IN ('arxiv','published')"
            if lane == "documents"
            else " AND 0" if lane == "archive" else ""
        )
    )
    # 只互斥同篇的下载阶段，保护文件目录；书目/摘要元数据必须能独立推进。
    # 部分索引只扫描少量下载租约，不让慢PDF挡住同篇的元数据补全。
    clause += " AND (i.stage NOT IN ('arxiv','published') OR i.paper_id NOT IN (SELECT paper_id FROM enrichment_items WHERE lease!='' AND stage IN ('arxiv','published')))"
    row = db.execute(
        "SELECT i.*,p.work_json FROM enrichment_items i JOIN enrichment_papers p ON p.job_id=i.job_id AND p.paper_id=i.paper_id WHERE i.job_id=? AND i.state='pending' AND i.lease='' AND i.next_run<=? AND "
        + frontier_sql()
        + clause
        + " ORDER BY "
        + _STAGE_ORDER.format(alias="i")
        + ",i.updated,i.paper_id LIMIT 1",
        (identity, time.time()),
    ).fetchone()
    return dict(row) if row else None


def update_waiting(db, identity):
    row = db.execute(
        "SELECT i.next_run,i.wait_state,i.reason FROM enrichment_items i WHERE i.job_id=? AND i.state='pending' AND i.lease='' AND "
        + frontier_sql()
        + " ORDER BY i.next_run LIMIT 1",
        (identity,),
    ).fetchone()
    if row:
        db.execute(
            "UPDATE enrichment_jobs SET state=CASE WHEN state='paused' THEN state ELSE ? END,next_run=?,message=?,updated=? WHERE id=?",
            (
                row["wait_state"] or "queued",
                row["next_run"],
                row["reason"],
                time.time(),
                identity,
            ),
        )


def recover_leases(db):
    """只释放已退出进程或超时的执行租约；重复服务不能同时处理同一项。"""
    pids = {
        r[0]
        for r in db.execute(
            "SELECT DISTINCT lease_pid FROM enrichment_items WHERE lease!=''"
        )
    }
    pids.update(
        r[0]
        for r in db.execute(
            "SELECT DISTINCT archive_pid FROM enrichment_jobs WHERE archive_lease!=''"
        )
    )
    for pid in pids:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            db.execute("UPDATE enrichment_items SET lease='' WHERE lease_pid=?", (pid,))
            db.execute(
                "UPDATE enrichment_jobs SET archive_lease='' WHERE archive_pid=?",
                (pid,),
            )
        except PermissionError:
            pass
    db.execute(
        "UPDATE enrichment_items SET lease='' WHERE lease_until<?", (time.time(),)
    )
    db.execute(
        "UPDATE enrichment_jobs SET archive_lease='' WHERE archive_lease!='' AND archive_until<?",
        (time.time(),),
    )


def active_leases(database):
    """只读检查未过期且持有进程仍存活的租约；回收写入由执行步骤负责。"""
    now = time.time()
    with connect(database) as db:
        pids = [r[0] for r in db.execute(
            "SELECT lease_pid FROM enrichment_items WHERE lease!='' AND lease_until>=? "
            "UNION SELECT archive_pid FROM enrichment_jobs WHERE archive_lease!='' AND archive_until>=?",
            (now, now),
        )]
    # 回收任务等待真实执行者退出；旧进程留下的标记不应阻塞回收，也不在轮询中争写锁。
    for pid in pids:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            continue
        except PermissionError:
            return True
        return True
    return False
