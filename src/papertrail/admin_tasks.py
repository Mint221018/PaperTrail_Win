"""可恢复按日更新工作器：单页落盘、完整区间发布、连续进度及周期回查。"""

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


def page_url(group, day, cursor, authenticated=None):
    """来源publication_date是日精度；相邻日过滤不交叠，明确保留来源日期语义。"""
    params = {
        "filter": f"{group_filter(group)},from_publication_date:{day},to_publication_date:{day}",
        "per_page": 100,
        "sort": "publication_date:asc",
    }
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

    def start(self):
        """启动后台执行线程，任务记录仍保存在数据库中。"""
        self.thread = threading.Thread(
            target=self.loop, name="papertrail-update", daemon=True
        )
        self.thread.start()

    def loop(self):
        """定期推进任务；任务故障已落盘，不阻塞工作器处理其他计划。"""
        while not self.stop_event.is_set():
            try:
                self.tick()
            except Exception:
                # 错误已逐任务持久化；工作器继续服务其他计划，不输出可能带URL凭据的异常。
                pass
            self.stop_event.wait(2)

    def schedule(self):
        """只为管理员明确启用的计划按日排队；启动网页服务本身不自动开采。"""
        target = repository.yesterday()
        with connect(self.database) as db:
            for plan in db.execute(
                "SELECT * FROM sync_plans WHERE schedule_enabled=1"
            ).fetchall():
                if plan["last_scheduled"] == target:
                    continue
                if db.execute(
                    "SELECT 1 FROM sync_jobs WHERE plan_id=? AND state!='complete'",
                    (plan["id"],),
                ).fetchone():
                    continue
                repository.enqueue(
                    db, plan["id"], plan["credential_owner"], target=target
                )
                db.execute(
                    "UPDATE sync_plans SET last_scheduled=? WHERE id=?",
                    (target, plan["id"]),
                )

    def tick(self):
        """每步最多取一页或发布一天；持久化状态就是恢复依据。"""
        from .ingest.pilot import exclusive_run

        lock = Path(self.database).with_suffix(".worker.lock")
        try:
            with exclusive_run(lock):
                self.schedule()
                self.step()
                self.enrichment.step()
                from .discovery import DiscoveryWorker
                DiscoveryWorker(self.database).step()
        except RuntimeError as error:
            if "已有数据任务" not in str(error):
                raise

    def step(self):
        """从可运行任务中选一项，最多处理一页或发布一天。"""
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
                if job["state"] in ("waiting_quota", "waiting_source")
                else job["state"]
            )
            phase = "fetching" if phase == "queued" else phase
            db.execute(
                "UPDATE sync_jobs SET state=?,resume_state=?,message='',updated=? WHERE id=?",
                (phase, phase, now, job["id"]),
            )
        try:
            if phase == "processing":
                self.publish(job)
            else:
                self.fetch(job)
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
            db.execute(
                "UPDATE sync_jobs SET state=CASE WHEN state='paused' THEN state ELSE ? END,resume_state=?,message=?,next_run=?,updated=? WHERE id=?",
                (state, phase, message, until, time.time(), job["id"]),
            )
            repository.event(db, job["id"], message)

    def fetch(self, job):
        """读取并核对一页，响应与下一位置一同持久化。"""
        # 本页固定凭据，用户在另一页面换Key时，响应仍写回本页实际使用的预算。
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
            page_url(job["group_id"], job["day"], job["cursor"], authenticated)
        )
        response["_papertrail_observed_at"] = time.time()
        works = response["results"]
        meta = response["meta"]
        next_cursor = meta.get("next_cursor")
        if not isinstance(meta.get("count"), int) or meta["count"] < 0:
            raise ValueError("来源缺少总数")
        if not basic and next_cursor == job["cursor"]:
            raise ValueError("游标未前进")
        for work in works:
            if (
                not isinstance(work.get("id"), str)
                or work.get("publication_date") != job["day"]
            ):
                raise ValueError("来源返回身份或日期不符")
            if not work_matches_group(work, job["group_id"]):
                raise ValueError("来源返回范围不符")
        with connect(self.database) as db:
            inserted = db.execute(
                "INSERT OR IGNORE INTO sync_pages VALUES(?,?,?,?)",
                (
                    job["id"],
                    job["day"],
                    job["cursor"],
                    json.dumps(response, ensure_ascii=False),
                ),
            ).rowcount
            # 对源站分页不稳定做保守计数核对；不一致时保留区间待检查，不伪装完整。
            all_pages = [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT response FROM sync_pages WHERE job_id=? AND day=?",
                    (job["id"], job["day"]),
                )
            ]
            ids = {w["id"] for p in all_pages for w in p["results"]}
            if basic:
                number = (
                    int(job["cursor"].split(":")[1])
                    if job["cursor"].startswith("page:")
                    else 1
                )
                next_cursor = (
                    "page:" + str(number + 1) if len(ids) < meta["count"] else None
                )
            done = not next_cursor or len(ids) == meta["count"]
            previous_ids = {w["id"] for p in all_pages[:-1] for w in p["results"]}
            if inserted and len(all_pages) > 1 and works and ids == previous_ids:
                raise ValueError("新页没有新增来源身份，分页不稳定，需重读当日")
            if done and len(ids) != meta["count"]:
                raise ValueError("分页总数不一致，区间尚未完整")
            if not works and not done:
                raise ValueError("空页仍返回后续游标")
            phase = "processing" if done else "fetching"
            db.execute(
                "UPDATE sync_jobs SET cursor=?,state=CASE WHEN state='paused' THEN state ELSE ? END,resume_state=?,pages=pages+?,fetched=fetched+?,updated=? WHERE id=?",
                (
                    next_cursor or job["cursor"],
                    phase,
                    phase,
                    inserted,
                    len(works) * inserted,
                    time.time(),
                    job["id"],
                ),
            )
            repository.event(
                db, job["id"], job["day"] + "：已读取一页，累计" + str(len(ids)) + "条"
            )
            if not done and basic and (meta["count"] > 10000 or number >= 100):
                db.execute(
                    "UPDATE sync_jobs SET state=CASE WHEN state='paused' THEN state ELSE 'needs_auth' END,message='普通分页已达10000条上限；配置Key后重新读取当日以使用游标' WHERE id=?",
                    (job["id"],),
                )

    def publish(self, job):
        """发布完整一天，再登记成功区间并推进连续完成日期。"""
        with connect(self.database) as db:
            pages = [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT response FROM sync_pages WHERE job_id=? AND day=? ORDER BY rowid",
                    (job["id"], job["day"]),
                )
            ]
        if not pages:
            raise ValueError("缺少完整采集页")
        # 独立处理后一次事务发布；审核层与用户集合不随来源重新采集而覆盖。
        result = self.publisher(self.database, job, pages)
        with connect(self.database) as db:
            db.execute(
                "INSERT OR REPLACE INTO sync_days VALUES(?,?,?,'published',?,?)",
                (
                    job["plan_id"],
                    job["day"],
                    job["id"],
                    result["batch"],
                    json.dumps(result, ensure_ascii=False),
                ),
            )
            # 来源页保存一次，后续三个阶段复用同一输入。日期发布与全文完成分开计量。
            from . import enrichment_store

            works = [w for page in pages for w in page["results"]]
            enrichment_store.remember(db, works)
            selected = json.loads(job["sources_json"])
            ids = [
                r[0]
                for work in works
                for r in db.execute(
                    "SELECT paper_id FROM papers WHERE source_record_id=?",
                    (work["id"],),
                )
            ]
            if selected and ids:
                supplement = enrichment_store.enqueue(
                    db,
                    job["actor"],
                    selected,
                    paper_ids=ids,
                    only_missing=False,
                    parent_sync_job=job["id"],
                )
                repository.event(
                    db, job["id"], "已排队后续补全任务#" + str(supplement["id"])
                )
            repository.advance(db, job["plan_id"])
            next_day = (date.fromisoformat(job["day"]) + timedelta(days=1)).isoformat()
            phase = "complete" if next_day > job["end_day"] else "fetching"
            db.execute(
                "UPDATE sync_jobs SET day=?,cursor='*',resume_state='fetching',state=CASE WHEN state='paused' AND ?!='complete' THEN state ELSE ? END,published=published+?,message=?,updated=? WHERE id=?",
                (
                    next_day if phase != "complete" else job["day"],
                    phase,
                    phase,
                    result["papers"],
                    "本次范围已处理并发布；不代表上游绝无迟到或缺失",
                    time.time(),
                    job["id"],
                ),
            )
            repository.event(
                db, job["id"], job["day"] + "已发布：" + str(result["papers"]) + "篇"
            )
