"""管理员批准的按篇收录工作器：挂入既有后台通道，不由网页线程访问来源。"""

import json
import time
import logging
from urllib.parse import urlencode
from urllib.error import HTTPError, URLError
from .store import connect, write_retry
from .citation_repository import CitationRepository
from .citation_identity import source_key
from .paper_model import doi_key, SourceRecord
from .source_budget import DeferredRequest
from .work_control import WorkPaused
from .adapters.openalex import normalize
from .ingest.publication import title_matches


class AdmissionWorker:
    """由UpdateWorker在同库worker锁下串行推进；测试可注入来源和发布器。"""

    def __init__(self, database, stop_event=None, client_factory=None, publisher=None):
        self.database = str(database)
        self.stop_event = stop_event
        self.client_factory = client_factory
        self.publisher = publisher

    def check(self, identity):
        """检查任务、停机和回收状态；中断抛WorkPaused，不将主动暂停记作失败。"""
        from .data_lifecycle import blocked

        if self.stop_event and self.stop_event.is_set():
            raise WorkPaused()
        with connect(self.database) as db:
            row = db.execute(
                "SELECT state FROM admission_requests WHERE id=?", (identity,)
            ).fetchone()
            if not row or row[0] in ("paused", "cancelled", "rejected") or blocked(db):
                raise WorkPaused()

    def change(self, identity, state, message, next_run=0):
        """短事务记录安全提示与下次执行时间，不覆盖并发暂停或停止状态。"""

        def operation(db):
            db.execute(
                "UPDATE admission_requests SET state=?,message=?,next_run=?,updated=? WHERE id=? AND state NOT IN ('paused','cancelled','rejected')",
                (state, message, next_run, time.time(), identity),
            )

        write_retry(self.database, operation)

    def step(self):
        """推进一个已批准到期申请；无可运行项返回False，不处理待审申请。"""
        from .data_lifecycle import blocked

        with connect(self.database) as db:
            if blocked(db):
                return False
            row = db.execute(
                "SELECT * FROM admission_requests WHERE state IN ('queued','fetching','processing','waiting_source','waiting_quota') AND reviewer IS NOT NULL AND next_run<=? ORDER BY updated,id LIMIT 1",
                (time.time(),),
            ).fetchone()
            if not row:
                return False
            job = dict(row)
        try:
            self.check(job["id"])
            with connect(self.database) as db:
                node = CitationRepository(db).resolve(job["source_id"])
            if node["identity_status"] == "needs_review":
                self.change(job["id"], "needs_review", "可靠身份存在冲突，请核对后重试")
                return True
            if node["paper_id"]:
                if job["title"] != "题名待补全" and not title_matches(
                    job["title"], node["title"]
                ):
                    self.change(
                        job["id"], "needs_review", "主库同标识的题名与申请冲突，需核对"
                    )
                    return True
                self.finish(job, node["paper_id"], "主库已存在此论文，复用可靠身份")
                return True
            if not job["work_json"]:
                self.change(job["id"], "fetching", "正在按可靠标识获取完整元数据")
                if self.client_factory:
                    client = self.client_factory(job["reviewer"])
                else:
                    from .managed_sources import ManagedSources

                    client = ManagedSources(
                        self.database,
                        job["reviewer"],
                        cancel_check=lambda: self.check(job["id"]),
                        stage="admission",
                    )
                key = job["source_id"]
                filter_value = (
                    "doi:" + doi_key(key)
                    if doi_key(key)
                    else "openalex:" + key.rsplit("/", 1)[1]
                )
                page = client.get(
                    "https://api.openalex.org/works?"
                    + urlencode({"filter": filter_value, "per_page": 100})
                )
                rows = page.get("results")
                if (
                    not isinstance(rows, list)
                    or len(rows) != 1
                    or (page.get("meta") or {}).get("count", len(rows)) != 1
                ):
                    self.change(
                        job["id"],
                        "missing" if rows == [] else "needs_review",
                        "没有取得唯一、可核对的来源记录",
                    )
                    return True
                work = rows[0]
                valid = source_key(work.get("id"))
                if (
                    not valid
                    or not valid.startswith("https://openalex.org/W")
                    or (doi_key(key) and doi_key(work.get("doi")) != doi_key(key))
                    or (not doi_key(key) and work["id"] != key)
                ):
                    self.change(
                        job["id"], "needs_review", "来源返回身份与申请不一致，未入库"
                    )
                    return True
                if node["title"] != "题名待补全" and not title_matches(
                    node["title"], work.get("title") or ""
                ):
                    self.change(
                        job["id"], "needs_review", "引用目录与来源题名冲突，未入库"
                    )
                    return True
                observed = time.time()
                frozen = {"results": [work], "_papertrail_observed_at": observed}
                from datetime import datetime, timezone

                SourceRecord.from_mapping(
                    normalize(
                        work,
                        "admission-check",
                        datetime.fromtimestamp(observed, timezone.utc).isoformat(),
                    )
                )
                self.check(job["id"])

                def freeze(db):
                    if blocked(db):
                        raise WorkPaused()
                    db.execute(
                        "UPDATE admission_requests SET work_json=?,observed=?,title=?,state=CASE WHEN state='paused' THEN state ELSE 'processing' END,updated=? WHERE id=? AND state NOT IN ('cancelled','rejected')",
                        (
                            json.dumps(frozen, ensure_ascii=False),
                            observed,
                            work["title"],
                            time.time(),
                            job["id"],
                        ),
                    )

                write_retry(self.database, freeze)
                return True
            self.change(job["id"], "processing", "规范化、HDFS归档与Spark检查后发布")
            self.check(job["id"])
            if self.publisher:
                report = self.publisher(
                    self.database, job, lambda: self.check(job["id"])
                )
            else:
                from .admission_publish import run

                report = run(self.database, job, lambda: self.check(job["id"]))
            self.check(job["id"])
            with connect(self.database) as db:
                node = CitationRepository(db).resolve(job["source_id"])
            if not node.get("paper_id") or report.get("identity_conflicts"):
                self.change(
                    job["id"], "needs_review", "标准入库未能通过身份核验；原始资料保留"
                )
                return True
            self.finish(
                job,
                node["paper_id"],
                "收录完成，可从引用图查看详情并加入论文集",
                report,
            )
        except WorkPaused:
            pass
        except DeferredRequest as error:
            self.change(job["id"], error.state, str(error), error.until)
        except HTTPError as error:
            self.change(
                job["id"],
                "failed" if error.code in (400, 404) else "waiting_source",
                "来源请求未完成；可检查Key或稍后重试",
                time.time() + 60,
            )
        except (URLError, TimeoutError, ConnectionError):
            self.change(
                job["id"],
                "waiting_source",
                "来源网络暂不可用，一分钟后重试",
                time.time() + 60,
            )
        except RuntimeError as error:
            self.change(
                job["id"],
                "queued" if "已有数据任务" in str(error) else "failed",
                (
                    "等待本地发布槽"
                    if "已有数据任务" in str(error)
                    else "按篇发布失败，冻结来源已保留，可重试"
                ),
                time.time() + 2,
            )
        except Exception as error:
            logging.error(
                "论文收录申请%s处理未完成（%s）", job["id"], type(error).__name__
            )
            self.change(
                job["id"],
                "failed",
                "处理未完成（" + type(error).__name__ + "），已有来源保留，可重试",
            )
        return True

    def finish(self, job, paper_id, message, report=None):
        """身份链接和申请完成同一短事务；不自动加入私人集合，不推进领域日期覆盖。"""

        def operation(db):
            from .data_lifecycle import require_idle

            require_idle(db)
            if not db.execute(
                "SELECT 1 FROM papers WHERE paper_id=?", (paper_id,)
            ).fetchone():
                raise WorkPaused()
            db.execute(
                "UPDATE admission_requests SET paper_id=?,state='complete',message=?,report_json=COALESCE(?,report_json),updated=? WHERE id=? AND state NOT IN ('paused','cancelled','rejected')",
                (
                    paper_id,
                    message,
                    json.dumps(report, ensure_ascii=False) if report else None,
                    time.time(),
                    job["id"],
                ),
            )
            # 缓存的目标链接仅用于加速；图仍按可靠来源解析，旧端点不会成为另一篇论文。
            keys = [job["source_id"]]
            frozen = json.loads(job["work_json"]) if job["work_json"] else None
            if frozen:
                work = frozen["results"][0]
                keys.append(work["id"])
                if doi_key(work.get("doi")):
                    keys.append("https://doi.org/" + doi_key(work["doi"]))
            for key in keys:
                db.execute(
                    "UPDATE citation_edges SET source_paper_id=? WHERE source_id=? AND source_paper_id IS NULL",
                    (paper_id, key),
                )
                db.execute(
                    "UPDATE citation_edges SET target_paper_id=? WHERE target_source_id=? AND target_paper_id IS NULL",
                    (paper_id, key),
                )

        write_retry(self.database, operation)
