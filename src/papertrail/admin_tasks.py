"""可恢复更新工作器：分页落盘、有界批次发布、完整日期水位及周期回查。"""

import json
import logging
import os
import threading
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlencode
from urllib.error import URLError

from . import admin_store as repository, credentials
from .store import connect
from .source_budget import OpenAlexClient, DeferredRequest
from .scope_rules import group_filter, work_matches_group
from .paper_model import PaperIdentityConflict


class SourceIntegrityError(ValueError):
    """可直接展示的来源完整性问题；消息由程序生成，不含URL或凭据。"""


def page_url(group, day, cursor, authenticated=None, end=None, type_filter=False):
    """按来源日期字符串分页；相邻区间不交叠，不据此断言真实发表日已核实。"""
    params = {
        "filter": f"{group_filter(group)},from_publication_date:{day},to_publication_date:{end or day}",
        "per_page": 100,
        "sort": "publication_date:asc",
    }
    if type_filter:
        from .paper_screening import DISCOVERY_TYPES

        params["filter"] += ",type:" + "|".join(DISCOVERY_TYPES)
    if authenticated is None:
        authenticated = bool(os.environ.get("OPENALEX_API_KEY"))
    if cursor.startswith("page:") or (cursor == "*" and not authenticated):
        params["page"] = int(cursor.split(":")[1]) if cursor.startswith("page:") else 1
    else:
        params["cursor"] = cursor
    return "https://api.openalex.org/works?" + urlencode(params)


class UpdateWorker:
    """一个后台线程处理持久化任务；浏览器关闭不取消，进程重启从检查点继续。

    client和publisher可注入，测试用可控故障验证恢复；正常运行只用真实接口与Spark/HDFS发布。
    """

    def __init__(self, database, client=None, publisher=None):
        self.database = str(database)
        self.client = client  # 测试可注入；生产按每个任务所属账户解析凭据。
        if publisher is None:
            from .admin_publish import publish_day

            publisher = publish_day
        self.publisher = publisher
        self.stop_event = threading.Event()
        self.thread = None
        from .enrichment_worker import EnrichmentWorker

        self.enrichment = EnrichmentWorker(self.database)
        self.enrichment.stop_event = self.stop_event
        from .topic_worker import TopicWorker

        self.topics = TopicWorker(self.database, self.stop_event)
        from .monthly_worker import MonthlyWorker
        self.monthly = MonthlyWorker(self.database,self.stop_event)

    def start(self):
        """启动后台执行线程，任务记录仍保存在数据库中。"""
        self.thread = threading.Thread(
            target=self.loop, name="papertrail-update", daemon=True
        )
        self.thread.start()

    def loop(self):
        """定期推进任务；任务故障已落盘，不阻塞工作器处理其他计划。"""
        while not self.stop_event.is_set():
            delay = 0.5
            try:
                self.tick()
                # 忙闲检查也可能遇到瞬时数据库错误，必须与任务步骤一起保护。
                delay = 0.1 if self.enrichment.busy() else 0.5
            except Exception as error:
                # 不能让一次调度/轮询故障杀死线程，导致所有新任务永久排队。
                logging.warning(
                    "后台调度暂未完成（%s），稍后自动重试", type(error).__name__
                )
                delay = 1.0
            self.stop_event.wait(delay)

    def schedule(self):
        """只为管理员明确启用的计划按日排队；启动网页服务本身不自动开采。"""
        target = repository.yesterday()
        with connect(self.database) as db:
            for plan in db.execute(
                "SELECT * FROM sync_plans WHERE schedule_enabled=1"
            ).fetchall():
                if db.execute(
                    "SELECT 1 FROM sync_jobs WHERE plan_id=? AND state NOT IN ('complete','cancelled')",
                    (plan["id"],),
                ).fetchone():
                    continue
                if plan["last_scheduled"] == target:
                    from .library_setup import schedule_history

                    schedule_history(db, plan, plan["credential_owner"])
                    continue
                repository.enqueue(
                    db, plan["id"], plan["credential_owner"], target=target
                )
                db.execute(
                    "UPDATE sync_plans SET last_scheduled=? WHERE id=?",
                    (target, plan["id"]),
                )

    def tick(self):
        """每步最多取一页或发布一个有界批次；持久化状态就是恢复依据。"""
        from .ingest.pilot import exclusive_run

        lock = Path(self.database).with_suffix(".worker.lock")
        try:
            with exclusive_run(lock):
                from . import data_lifecycle

                if (
                    data_lifecycle.blocked_check(self.database)
                    and self.enrichment.busy()
                ):
                    return
                if data_lifecycle.step(self.database):
                    return
                self.schedule()
                self.step()
                if self.enrichment.operations is not None:
                    self.enrichment.step()
                else:
                    self.enrichment.dispatch()
                from .discovery import DiscoveryWorker

                DiscoveryWorker(self.database).step()
                from .admin_runs import step

                step(self.database)
                if not self.monthly.step():
                    self.topics.step()
                from .admission_worker import AdmissionWorker

                AdmissionWorker(self.database, self.stop_event).step()
        except RuntimeError as error:
            if "已有数据任务" not in str(error):
                raise

    def step(self):
        """从可运行任务中选一项，旧缓存满批时先发布，再取新页。"""
        now = time.time()
        with connect(self.database) as db:
            row = db.execute(
                """SELECT j.*,p.group_id FROM sync_jobs j JOIN sync_plans p ON p.id=j.plan_id
              WHERE j.state IN ('queued','fetching','processing','waiting_quota','waiting_source') AND j.next_run<=?
              ORDER BY j.updated,j.id LIMIT 1""",
                (now,),
            ).fetchone()
            if not row:
                return
            job = dict(row)
            phase = (
                job["resume_state"]
                if job["state"] in ("queued", "waiting_quota", "waiting_source")
                else job["state"]
            )
            phase = "fetching" if phase == "queued" else phase
            from . import sync_batches

            if phase == "fetching" and sync_batches.ready(db, job):
                phase = "processing"
            db.execute(
                "UPDATE sync_jobs SET state=?,resume_state=?,message='',updated=? WHERE id=?",
                (phase, phase, now, job["id"]),
            )
        try:
            if phase == "processing":
                self.publish(job)
            else:
                self.fetch(job)
        except SourceIntegrityError as error:
            self.wait(job, "failed", str(error), 0, phase)
        except PaperIdentityConflict as error:
            # 仅展示受控领域异常；普通ValueError仍不能原样回显，避免泄露来源请求信息。
            logging.exception("管理员更新任务%s论文身份核对失败", job["id"])
            self.wait(job, "failed", "论文身份核对未通过：" + str(error), 0, phase)
        except DeferredRequest as error:
            self.wait(job, error.state, str(error), error.until, phase)
        except (URLError, TimeoutError):
            self.wait(
                job,
                "waiting_source",
                "网络暂不可用，一分钟后自动重试",
                time.time() + 60,
                phase,
            )
        except RuntimeError as error:
            if "已有数据任务" in str(error):
                self.wait(
                    job,
                    "queued",
                    "等待本地HDFS/Spark批处理队列",
                    time.time() + 0.5,
                    phase,
                )
            else:
                self.wait(
                    job,
                    "failed",
                    "本地处理失败（RuntimeError），检查日志后可继续",
                    0,
                    phase,
                )
        except Exception as error:
            logging.exception("管理员更新任务%s在%s阶段失败", job["id"], phase)
            # 不推进日期；解析结构不符、发布失败等需要检查后手动继续。
            self.wait(
                job,
                "failed",
                "处理失败（" + type(error).__name__ + "），检查本地日志后可继续",
                0,
                phase,
            )

    def wait(self, job, state, message, until, phase):
        """保存等待原因和恢复时刻，不覆盖管理员已设置的暂停。"""
        with connect(self.database) as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT day,window_attempt FROM sync_jobs WHERE id=?", (job["id"],)
            ).fetchone()
            if (
                not current
                or current["day"] != job["day"]
                or current["window_attempt"] != job["window_attempt"]
            ):
                return  # 管理员已重读；旧请求的失败/等待不能覆盖新尝试。
            db.execute(
                "UPDATE sync_jobs SET state=CASE WHEN state='paused' THEN state ELSE ? END,resume_state=?,message=?,next_run=?,updated=? WHERE id=?",
                (state, phase, message, until, time.time(), job["id"]),
            )
            repository.event(db, job["id"], message)

    def fetch(self, job):
        """读取并核对一页，响应与下一位置一同持久化。"""
        # 本页固定凭据，用户在另一页面换Key时，响应仍写回本页实际使用的预算。
        # 旧窗口继续沿用既有游标条件；只有全新窗口才能启用来源类型过滤。
        if (
            job.get("screening_policy") == "papers-v1"
            and not job.get("source_type_filter")
            and job["cursor"] == "*"
        ):
            with connect(self.database) as db:
                cached = db.execute(
                    "SELECT 1 FROM sync_pages WHERE job_id=? AND day=? LIMIT 1",
                    (job["id"], job["day"]),
                ).fetchone()
                if not cached:
                    db.execute(
                        "UPDATE sync_jobs SET source_type_filter=1 WHERE id=?",
                        (job["id"],),
                    )
                    job["source_type_filter"] = 1
        credential = credentials.resolve(self.database, job["actor"])
        authenticated = bool(credential.key)
        client = self.client or OpenAlexClient(self.database, credential=credential)
        if (
            job["cursor"] != "*"
            and not job["cursor"].startswith("page:")
            and not authenticated
        ):
            raise DeferredRequest(
                "此检查点使用游标；请配置Key或重新读取当前日期改用普通分页",
                0,
                "needs_auth",
            )
        basic = job["cursor"].startswith("page:") or (
            job["cursor"] == "*" and not authenticated
        )
        response = client.get(
            page_url(
                job["group_id"],
                job["day"],
                job["cursor"],
                authenticated,
                job.get("window_end"),
                bool(job.get("source_type_filter")),
            )
        )
        response["_papertrail_observed_at"] = time.time()
        works = response["results"]
        meta = response["meta"]
        if (
            not isinstance(works, list)
            or len(works) > 100
            or any(not isinstance(w, dict) for w in works)
            or not isinstance(meta, dict)
        ):
            raise SourceIntegrityError("来源页结构或大小不符合约定")
        next_cursor = meta.get("next_cursor")
        if next_cursor is not None and (
            not isinstance(next_cursor, str) or not next_cursor
        ):
            raise SourceIntegrityError("来源后续游标无效")
        if type(meta.get("count")) is not int or meta["count"] < 0:
            raise SourceIntegrityError("来源缺少总数")
        if not basic and next_cursor == job["cursor"]:
            raise SourceIntegrityError("游标未前进")
        # 大月份先缩小日期区间，避免整月数据无限堆进内存。第一响应未写检查点前可安全重分区。
        # 单日不能继续按日期切分；保持游标完整读取，匿名超上限则明确要求Key。
        end = job.get("window_end") or job["day"]
        if (
            job["cursor"] == "*"
            and job["partition_mode"] == "month"
            and meta["count"] > 5000
            and end > job["day"]
        ):
            first, last = date.fromisoformat(job["day"]), date.fromisoformat(end)
            end = (first + (last - first) // 2).isoformat()
            with connect(self.database) as db:
                db.execute(
                    "UPDATE sync_jobs SET window_end=?,updated=? WHERE id=?",
                    (end, time.time(), job["id"]),
                )
                repository.event(
                    db,
                    job["id"],
                    "当前区间超过5000条，自动缩小至" + job["day"] + "至" + end,
                )
            return
        with connect(self.database) as db:
            current = db.execute(
                "SELECT day,window_attempt FROM sync_jobs WHERE id=?", (job["id"],)
            ).fetchone()
            if (
                current["day"] != job["day"]
                or current["window_attempt"] != job["window_attempt"]
            ):
                return  # 已在网络请求期间重读，丢弃旧响应，不改新的游标。
            expected = job.get("window_expected")
            if expected is None:
                first = db.execute(
                    "SELECT response FROM sync_pages WHERE job_id=? AND day=? ORDER BY rowid LIMIT 1",
                    (job["id"], job["day"]),
                ).fetchone()
                expected = (
                    json.loads(first[0])["meta"]["count"] if first else meta["count"]
                )
        if meta["count"] != expected:
            raise SourceIntegrityError(
                "来源总数在分页期间变化，请重读当前区间以核对完整性"
            )
        for work in works:
            if (
                not isinstance(work.get("id"), str)
                or not isinstance(work.get("publication_date"), str)
                or not job["day"] <= work["publication_date"] <= end
            ):
                raise SourceIntegrityError("来源返回身份或日期不符")
            if not work_matches_group(work, job["group_id"]):
                raise SourceIntegrityError("来源返回范围不符")
        if len({w["id"] for w in works}) != len(works):
            raise SourceIntegrityError("同页重复来源身份，不能据此推进分页")
        with connect(self.database) as db:
            # 把尝试编号核对与缓存/游标写入放进同一写事务，阻止重读在两者之间穿插。
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT day,window_attempt FROM sync_jobs WHERE id=?", (job["id"],)
            ).fetchone()
            if (
                current["day"] != job["day"]
                or current["window_attempt"] != job["window_attempt"]
            ):
                return
            inserted = db.execute(
                "INSERT OR IGNORE INTO sync_pages VALUES(?,?,?,?)",
                (
                    job["id"],
                    job["day"],
                    job["cursor"],
                    json.dumps(response, ensure_ascii=False),
                ),
            ).rowcount
            if not inserted:
                raise SourceIntegrityError("来源游标回到了已有页，拒绝重复抓取")
            # 每条来源ID建唯一索引；避免第N页反复反序列化前N页造成平方级开销。
            # 旧版断点只在第一次恢复时补索引。
            previous_count = db.execute(
                "SELECT count(*) FROM sync_seen WHERE job_id=? AND day=?",
                (job["id"], job["day"]),
            ).fetchone()[0]
            if not previous_count:
                for cached in db.execute(
                    "SELECT response FROM sync_pages WHERE job_id=? AND day=? AND cursor!=?",
                    (job["id"], job["day"], job["cursor"]),
                ):
                    db.executemany(
                        "INSERT OR IGNORE INTO sync_seen VALUES(?,?,?)",
                        [
                            (job["id"], job["day"], w["id"])
                            for w in json.loads(cached[0])["results"]
                        ],
                    )
                previous_count = db.execute(
                    "SELECT count(*) FROM sync_seen WHERE job_id=? AND day=?",
                    (job["id"], job["day"]),
                ).fetchone()[0]
            db.executemany(
                "INSERT OR IGNORE INTO sync_seen VALUES(?,?,?)",
                [(job["id"], job["day"], w["id"]) for w in works],
            )
            count = db.execute(
                "SELECT count(*) FROM sync_seen WHERE job_id=? AND day=?",
                (job["id"], job["day"]),
            ).fetchone()[0]
            if basic:
                number = (
                    int(job["cursor"].split(":")[1])
                    if job["cursor"].startswith("page:")
                    else 1
                )
                next_cursor = (
                    "page:" + str(number + 1) if count < meta["count"] else None
                )
            if count > meta["count"]:
                raise SourceIntegrityError("已读取唯一记录超过来源总数")
            done = not next_cursor or count == meta["count"]
            if inserted and previous_count and works and count == previous_count:
                raise SourceIntegrityError(
                    "新页没有新增来源身份，分页不稳定，需重读当日"
                )
            if done and count != meta["count"]:
                raise SourceIntegrityError("分页总数不一致，区间尚未完整")
            if not works and not done:
                raise SourceIntegrityError("空页仍返回后续游标")
            from . import sync_batches

            phase = (
                "processing"
                if done or sync_batches.pending_count(db, job) >= job["batch_pages"]
                else "fetching"
            )
            db.execute(
                "UPDATE sync_jobs SET cursor=?,state=CASE WHEN state='paused' THEN state ELSE ? END,resume_state=?,fetch_complete=?,window_expected=?,pages=pages+?,fetched=fetched+?,updated=? WHERE id=?",
                (
                    next_cursor or job["cursor"],
                    phase,
                    phase,
                    int(done),
                    expected,
                    inserted,
                    len(works) * inserted,
                    time.time(),
                    job["id"],
                ),
            )
            repository.event(
                db, job["id"], job["day"] + "：已读取一页，累计" + str(count) + "条"
            )
            if not done and basic and (meta["count"] > 10000 or number >= 100):
                db.execute(
                    "UPDATE sync_jobs SET state=CASE WHEN state='paused' THEN state ELSE 'needs_auth' END,message='普通分页已达10000条上限；配置Key后点击重新读取当前区间，改用游标分页' WHERE id=?",
                    (job["id"],),
                )

    def publish(self, job):
        """固定批次先入库；全部页和批次都确认后才标记完整日期范围。"""
        from . import sync_batches

        with connect(self.database) as db:
            batch, pages = sync_batches.prepare(db, job)
        # 独立处理后一次事务发布；审核层与用户集合不随来源重新采集而覆盖。
        result = self.publisher(self.database, job, pages)
        with connect(self.database) as db:
            aggregate = sync_batches.commit(db, job, batch, result)
            end = job.get("window_end") or job["day"]
            # 来源页保存一次，后续三个阶段复用同一输入。日期发布与全文完成分开计量。
            from . import enrichment_store

            excluded = set(result.get("excluded_source_ids", []))
            # 隔离记录不能因命中旧身份而进入下载/书目补全，避免坏输入影响已有效的论文。
            works = [
                w for page in pages for w in page["results"] if w["id"] not in excluded
            ]
            enrichment_store.remember(db, works)
            selected = json.loads(job["sources_json"])
            from .paper_repository import identity_for_source

            ids = list(
                {pid for work in works if (pid := identity_for_source(db, work["id"]))}
            )
            db.executemany(
                "INSERT OR IGNORE INTO paper_memberships VALUES(?,?,?)",
                [(job["plan_id"], pid, job["id"]) for pid in ids],
            )
            if selected and ids:
                supplement = enrichment_store.enqueue_missing(
                    db, job["actor"], selected, ids, parent_sync_job=job["id"]
                )
                if supplement:
                    from .admin_runs import link_child

                    link_child(db, "sync", job["id"], "enrichment", supplement["id"])
                repository.event(
                    db,
                    job["id"],
                    (
                        "已排队后续补全任务#" + str(supplement["id"])
                        if supplement
                        else "所选补全已有有效结果，本次直接复用"
                    ),
                )
            current = dict(
                db.execute(
                    "SELECT * FROM sync_jobs WHERE id=?", (job["id"],)
                ).fetchone()
            )
            pending = sync_batches.pending_count(db, current)
            final = current["fetch_complete"] and not pending
            repository.event(
                db,
                job["id"],
                f"批次#{batch['id']}已发布：{batch['record_count']}条输入，新增{result.get('added',0)}篇；日期窗口{'已完整处理' if final else '尚未完成'}",
            )
            if not final:
                phase = "processing" if sync_batches.ready(db, current) else "fetching"
                db.execute(
                    "UPDATE sync_jobs SET state=CASE WHEN state='paused' THEN state ELSE ? END,resume_state=?,message='批次已入库；当前日期窗口尚未完整',updated=? WHERE id=?",
                    (phase, phase, time.time(), job["id"]),
                )
                return
            covered = date.fromisoformat(job["day"])
            while covered.isoformat() <= end:
                db.execute(
                    "INSERT OR REPLACE INTO sync_days VALUES(?,?,?,'published',?,?)",
                    (
                        job["plan_id"],
                        covered.isoformat(),
                        job["id"],
                        aggregate["batch"],
                        json.dumps(
                            {
                                "batch": aggregate["batch"],
                                "batch_count": aggregate["batch_count"],
                                "partition_start": job["day"],
                            }
                        ),
                    ),
                )
                covered += timedelta(days=1)
            repository.advance(db, job["plan_id"])
            next_day = (date.fromisoformat(end) + timedelta(days=1)).isoformat()
            phase = "complete" if next_day > job["end_day"] else "fetching"
            db.execute(
                "UPDATE sync_jobs SET day=?,cursor='*',publish_rowid=0,fetch_complete=0,window_expected=NULL,resume_state='fetching',state=CASE WHEN state='paused' AND ?!='complete' THEN state ELSE ? END,message=?,updated=? WHERE id=?",
                (
                    next_day if phase != "complete" else job["day"],
                    phase,
                    phase,
                    "本次范围已处理并发布；不代表上游绝无迟到或缺失",
                    time.time(),
                    job["id"],
                ),
            )
            from .library_setup import window_end, finish_history

            db.execute(
                "UPDATE sync_jobs SET window_end=? WHERE id=?",
                (
                    (
                        window_end(next_day, job["end_day"], job["partition_mode"])
                        if phase != "complete"
                        else end
                    ),
                    job["id"],
                ),
            )
            if phase == "complete":
                finish_history(db, job)
            # 当前窗口的页保留到全部批次确认，用于完整性核对和崩溃恢复；完成后移出查询库。
            if job["partition_mode"] == "month":
                db.execute(
                    "DELETE FROM sync_pages WHERE job_id=? AND day=?",
                    (job["id"], job["day"]),
                )
                db.execute(
                    "DELETE FROM sync_seen WHERE job_id=? AND day=?",
                    (job["id"], job["day"]),
                )
            repository.event(
                db,
                job["id"],
                job["day"]
                + "至"
                + end
                + "全部批次已确认，新增"
                + str(aggregate["added"])
                + "篇",
            )
