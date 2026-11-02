"""引用专用后台工作器：分层有界、共享缓存、账户限速、短事务和可恢复游标。"""

import json
import logging
import time
import threading
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from .store import connect, write_retry, locked
from .source_budget import DeferredRequest
from .work_control import WorkPaused
from .citation_identity import source_key, canonical_key
from .citation_repository import CitationRepository
from .citation_provider import fetch_openalex, fetch_crossref
from .paper_model import doi_key

TTL = 7 * 86400


def aliases(record, requested):
    """只登记本次精确响应证明的标识，绝不按相似题名建立别名。"""
    return sorted(
        {
            v
            for v in (
                source_key(requested),
                source_key(record.get("id")),
                source_key(record.get("doi")),
            )
            if v
        }
    )


def save_book(db, key, record, provider):
    """目录是引用节点的最小书目信息；不创建主库Paper，不触发全文或摘要下载。"""
    old = db.execute(
        "SELECT canonical_id FROM bibliographic_records WHERE source_id=?", (key,)
    ).fetchone()
    canonical = record.get("id")
    if old and (old[0] or "").startswith("https://openalex.org/"):
        canonical = old[0]
    year = record.get("year")
    if isinstance(year, str) and year.isdigit():
        year = int(year)
    if type(year) is not int or not 0 < year <= datetime.now().year + 1:
        year = None
    db.execute(
        """INSERT INTO bibliographic_records(source_id,canonical_id,title,year,authors,doi,venue,resolution_status,observed_at,metadata_source)
      VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(source_id) DO UPDATE SET canonical_id=COALESCE(excluded.canonical_id,bibliographic_records.canonical_id),
      title=COALESCE(NULLIF(excluded.title,''),bibliographic_records.title),year=COALESCE(excluded.year,bibliographic_records.year),
      authors=CASE WHEN excluded.authors='[]' THEN bibliographic_records.authors ELSE excluded.authors END,
      doi=COALESCE(excluded.doi,bibliographic_records.doi),venue=COALESCE(excluded.venue,bibliographic_records.venue),
      resolution_status=CASE WHEN COALESCE(excluded.title,bibliographic_records.title) IS NOT NULL THEN 'resolved' ELSE 'missing_title' END,
      observed_at=excluded.observed_at,metadata_source=excluded.metadata_source""",
        (
            key,
            canonical,
            record.get("title"),
            year,
            json.dumps(record.get("authors") or [], ensure_ascii=False),
            source_key(record.get("doi")),
            record.get("venue"),
            "resolved" if record.get("title") else "missing_title",
            datetime.now(timezone.utc).isoformat(),
            provider,
        ),
    )


class CitationWorker:
    """独立线程处理一批精确身份；同库文件锁避免多进程重复抓同一引用目录。"""

    def __init__(self, database, stop_event=None, client_factory=None, archiver=None):
        self.database = str(database)
        self.stop_event = stop_event or threading.Event()
        self.thread = None
        self.client_factory = client_factory
        self.archiver = archiver

    def start(self):
        """启动守护线程；服务退出设置停止信号，网络边界尊重暂停和回收。"""
        self.thread = threading.Thread(
            target=self.loop, name="papertrail-citations", daemon=True
        )
        self.thread.start()

    def loop(self):
        """异常不静默吞掉；单任务已有状态，通道级错误限频后继续。"""
        while not self.stop_event.is_set():
            try:
                worked = self.step()
            except Exception:
                logging.exception("引用补全通道本步未完成")
                worked = False
            self.stop_event.wait(0.1 if worked else 1)

    def check(self, job_id):
        from .data_lifecycle import blocked

        if self.stop_event.is_set():
            raise WorkPaused()
        with connect(self.database) as db:
            row = db.execute(
                "SELECT state FROM citation_jobs WHERE id=?", (job_id,)
            ).fetchone()
            if not row or row[0] in ("paused", "cancelled") or blocked(db):
                raise WorkPaused()

    def client(self, job):
        """来源客户端只读取发起者的Key，管理员查看任务不改变凭据归属。"""
        if self.client_factory:
            return self.client_factory(job["actor"])
        from .managed_sources import ManagedSources

        return ManagedSources(
            self.database,
            job["actor"],
            stage="references",
            cancel_check=lambda: self.check(job["id"]),
        )

    def query_key(self, db, item):
        if item["provider"] == "openalex":
            return canonical_key(db, item["source_id"])
        row = db.execute(
            "SELECT doi FROM bibliographic_records WHERE source_id=?",
            (item["source_id"],),
        ).fetchone()
        doi = doi_key(item["source_id"]) or doi_key(row[0] if row else None)
        if not doi and item["paper_id"]:
            row = db.execute(
                "SELECT doi FROM papers WHERE paper_id=?", (item["paper_id"],)
            ).fetchone()
            doi = doi_key(row[0]) if row else None
        return source_key(doi)

    def cached(self, db, item):
        """完整关系缓存与仅书目缓存分开；空响应采用短负缓存，不能当作无引用事实。"""
        if item.get("refresh"):
            return False
        key = self.query_key(db, item)
        keys = {item["source_id"], key}
        row = db.execute(
            "SELECT record_json,state,fetched_at FROM citation_documents WHERE source_id IN (SELECT value FROM json_each(?)) AND provider=? AND (phase=? OR ?='metadata' AND phase='relations') ORDER BY (state='complete') DESC,fetched_at DESC LIMIT 1",
            (json.dumps(list(keys)), item["provider"], item["phase"], item["phase"]),
        ).fetchone()
        if row and time.time() - row["fetched_at"] < (
            TTL if row["state"] == "complete" else 86400
        ):
            return json.loads(row["record_json"])
        # 已有来源快照明确给出完整referenced_works时复用；不凭已有几条边推断已完整。
        if item["paper_id"] and item["provider"] == "openalex":
            source = db.execute(
                "SELECT work_json,observed FROM enrichment_inputs WHERE paper_id=?",
                (item["paper_id"],),
            ).fetchone()
            if source and time.time() - source["observed"] < TTL:
                work = json.loads(source["work_json"])
                if item["phase"] == "metadata" or isinstance(
                    work.get("referenced_works"), list
                ):

                    class Snapshot:
                        def get(self, _):
                            return {"results": [work]}

                    return fetch_openalex(Snapshot(), [key], item["phase"]).get(key)
        return False

    def step(self):
        """一次推进缓存/最多25个OpenAlex身份/一个Crossref请求/一个归档任务。"""
        from .ingest.pilot import exclusive_run

        try:
            with exclusive_run(Path(self.database).with_suffix(".citations.lock")):
                return self._step()
        except RuntimeError as error:
            if "已有数据任务" in str(error):
                return False
            raise

    def _step(self):
        from .data_lifecycle import blocked

        with connect(self.database) as db:
            db.execute("BEGIN IMMEDIATE")
            if blocked(db):
                return False
            row = db.execute(
                "SELECT * FROM citation_jobs WHERE state IN ('queued','working','waiting_quota','waiting_source','archiving') AND next_run<=? ORDER BY updated,id LIMIT 1",
                (time.time(),),
            ).fetchone()
            if not row:
                return False
            job = dict(row)
            params = json.loads(job["params"])
            # 独占锁证明此刻没有上一位执行者；崩溃遗留的working检查点可以安全重排。
            db.execute(
                "UPDATE citation_items SET state='pending' WHERE job_id=? AND state='working'",
                (job["id"],),
            )
            pending = db.execute(
                "SELECT * FROM citation_items WHERE job_id=? AND state='pending' ORDER BY depth,started DESC,phase,source_id LIMIT 1",
                (job["id"],),
            ).fetchone()
            if not pending:
                items = []
                db.execute(
                    "UPDATE citation_jobs SET state='archiving',updated=? WHERE id=?",
                    (time.time(), job["id"]),
                )
            else:
                first = dict(pending)
                visited = db.execute(
                    "SELECT count(*) FROM citation_items WHERE job_id=? AND started=1",
                    (job["id"],),
                ).fetchone()[0]
                if (
                    (not first["started"] and visited >= params["max_nodes"])
                    or first["phase"] in ("relations", "incoming")
                    and job["seen_edges"] >= params["max_edges"]
                ):
                    db.execute(
                        "UPDATE citation_jobs SET state='limited',message='已达到本次处理上限；可提高上限后继续，已发现关系保留',updated=? WHERE id=?",
                        (time.time(), job["id"]),
                    )
                    return True
                candidates = db.execute(
                    "SELECT * FROM citation_items WHERE job_id=? AND state='pending' AND phase=? AND provider=? AND depth=? ORDER BY started DESC,source_id LIMIT 25",
                    (job["id"], first["phase"], first["provider"], first["depth"]),
                ).fetchall()
                items = []
                mode = bool(doi_key(self.query_key(db, first)))
                if first["phase"] == "incoming":
                    candidates = candidates[:1]
                for row in candidates:
                    item = dict(row)
                    key = self.query_key(db, item)
                    if items and (
                        item["provider"] == "crossref" or bool(doi_key(key)) != mode
                    ):
                        break
                    if not item["started"]:
                        if visited >= params["max_nodes"]:
                            break
                        visited += 1
                    items.append(item)
                    db.execute(
                        "UPDATE citation_items SET state='working',started=1,attempts=attempts+1 WHERE job_id=? AND source_id=?",
                        (job["id"], item["source_id"]),
                    )
                db.execute(
                    "UPDATE citation_jobs SET state='working',message='',updated=? WHERE id=?",
                    (time.time(), job["id"]),
                )
        if not items:
            return self.archive(job)
        try:
            self.check(job["id"])
            if items[0]["phase"] == "incoming":
                from .citation_incoming import advance

                advance(self, job, items[0])
                return True
            todo = []
            for item in items:
                with connect(self.database) as db:
                    cached = self.cached(db, item)
                    key = self.query_key(db, item)
                if cached is not False:
                    self.apply(job, item, cached, True)
                elif key:
                    todo.append((item, key))
                else:
                    self.apply(job, item, None, False)
            if todo:
                self.check(job["id"])
                client = self.client(job)
                if todo[0][0]["provider"] == "crossref":
                    results = {todo[0][1]: fetch_crossref(client, todo[0][1])}
                else:
                    results = fetch_openalex(
                        client,
                        list(dict.fromkeys(key for _, key in todo)),
                        todo[0][0]["phase"],
                    )
                for item, key in todo:
                    self.apply(job, item, results.get(key), False)
        except WorkPaused:
            pass
        except DeferredRequest as error:
            self.wait(job, error.state, str(error), error.until)
        except HTTPError as error:
            if items[0]["phase"] == "incoming" and error.code in (400, 404, 410):
                # 失效游标不能无限等待重发；显式重试会重置游标并重新核对，已有边不回滚。
                def failed_page(db):
                    db.execute(
                        "UPDATE citation_items SET state='failed',reason='引用者身份或分页请求失效，重试将从该节点重新核对' WHERE job_id=? AND source_id=?",
                        (job["id"], items[0]["source_id"]),
                    )

                write_retry(self.database, failed_page)
                self.wait(
                    job,
                    "failed",
                    "引用者身份或分页请求失效；可重试，从该节点重新核对，已有关系保留",
                    0,
                )
            elif error.code == 404 and items[0]["phase"] != "incoming":
                for item in items:
                    self.apply(job, item, None, False)
            else:
                self.wait(
                    job, "waiting_source", "来源暂不可用，等待后继续", time.time() + 60
                )
        except (URLError, TimeoutError, ConnectionError):
            self.wait(
                job,
                "waiting_source",
                "来源网络暂不可用，一分钟后自动继续",
                time.time() + 60,
            )
        except sqlite3.OperationalError as error:
            self.wait(
                job,
                "queued" if locked(error) else "failed",
                (
                    "本地数据库写入排队，进度保留"
                    if locked(error)
                    else "本地数据库处理失败，请重试"
                ),
                time.time() + 1,
            )
        except Exception:
            logging.exception("引用任务%s本批未完成", job["id"])
            self.wait(
                job, "failed", "引用资料处理失败；已有结果保留，可重试未完成项", 0
            )
        finally:
            with connect(self.database) as db:
                db.execute(
                    "UPDATE citation_items SET state='pending' WHERE job_id=? AND state='working'",
                    (job["id"],),
                )
        return True

    def wait(self, job, state, message, until):
        def operation(db):
            db.execute(
                "UPDATE citation_jobs SET state=CASE WHEN state IN ('paused','cancelled') THEN state ELSE ? END,message=?,next_run=?,updated=? WHERE id=?",
                (state, message, until, time.time(), job["id"]),
            )

        write_retry(self.database, operation)

    def apply(self, job, item, record, from_cache):
        """网络之外短事务提交一个来源结果；保存完整响应，关系分批200条可续跑。"""

        def operation(db):
            from .data_lifecycle import blocked

            current = db.execute(
                "SELECT * FROM citation_jobs WHERE id=?", (job["id"],)
            ).fetchone()
            if not current or current["state"] == "cancelled" or blocked(db):
                return
            params = json.loads(current["params"])
            repo = CitationRepository(db)
            if record and record.get("error"):
                db.execute(
                    "UPDATE citation_items SET state='needs_review',reason='相同可靠标识对应多个记录，未自动合并' WHERE job_id=? AND source_id=?",
                    (job["id"], item["source_id"]),
                )
                return
            if record and item["paper_id"] and record.get("title"):
                from .ingest.publication import title_matches

                old = repo.paper(item["paper_id"])
                if old and not title_matches(old["title"], record["title"]):
                    db.execute(
                        "UPDATE citation_items SET state='needs_review',reason='来源题名与已知论文明显冲突，未写入引用' WHERE job_id=? AND source_id=?",
                        (job["id"], item["source_id"]),
                    )
                    return
            db.execute(
                "UPDATE citation_items SET refresh=0 WHERE job_id=? AND source_id=?",
                (job["id"], item["source_id"]),
            )
            original = repo.resolve(item["source_id"], item["paper_id"])
            if (
                original["identity_status"] == "needs_review"
                or record
                and doi_key(original.get("doi"))
                and doi_key(record.get("doi"))
                and doi_key(original["doi"]) != doi_key(record["doi"])
            ):
                db.execute(
                    "UPDATE citation_items SET state='needs_review',reason='可靠标识或DOI存在冲突，未自动补写引用' WHERE job_id=? AND source_id=?",
                    (job["id"], item["source_id"]),
                )
                return
            usable = bool(
                record
                and (
                    record.get("title")
                    if item["phase"] == "metadata"
                    else record.get("references")
                )
            )
            normalized = record or dict(id=item["source_id"], references=None)
            for key in aliases(normalized, item["source_id"]):
                db.execute(
                    """INSERT INTO citation_documents VALUES(?,?,?,?,?,?,?) ON CONFLICT(source_id,provider,phase) DO UPDATE SET
                  paper_id=COALESCE(excluded.paper_id,citation_documents.paper_id),state=excluded.state,record_json=excluded.record_json,fetched_at=CASE WHEN ? THEN citation_documents.fetched_at ELSE excluded.fetched_at END""",
                    (
                        key,
                        item["provider"],
                        item["phase"],
                        item["paper_id"],
                        "complete" if usable else "missing",
                        json.dumps(normalized, ensure_ascii=False),
                        time.time(),
                        from_cache,
                    ),
                )
                if record:
                    save_book(db, key, normalized, item["provider"])
            if not usable:
                fallback = self.query_key_for_fallback(db, item, normalized)
                if item["provider"] == "openalex" and params["crossref"] and fallback:
                    db.execute(
                        "UPDATE citation_items SET provider='crossref',state='pending',reason='OpenAlex缺项，按DOI补漏' WHERE job_id=? AND source_id=?",
                        (job["id"], item["source_id"]),
                    )
                else:
                    db.execute(
                        "UPDATE citation_items SET state='missing',reason='来源暂未提供所需资料，不能据此认定原文无引用' WHERE job_id=? AND source_id=?",
                        (job["id"], item["source_id"]),
                    )
                return
            year = normalized.get("year")
            year = int(year) if isinstance(year, str) and year.isdigit() else year
            root_year = (
                item["root_year"]
                if item["root_year"] is not None
                else year if item["depth"] == 0 else None
            )
            if item["phase"] == "metadata":
                within = (
                    not params["lookback"]
                    or type(root_year) is int
                    and type(year) is int
                    and year >= root_year - params["lookback"]
                )
                expand = item["depth"] < params["depth"] and within
                unknown_year = (
                    item["depth"] < params["depth"]
                    and params["lookback"]
                    and (type(root_year) is not int or type(year) is not int)
                )
                reason = (
                    "年份未知，已保留书目与发现关系；未继续越过年份边界"
                    if unknown_year
                    else (
                        "书目信息已补齐；继续下一层"
                        if expand
                        else "到达层数或年份边界，只保留书目与已发现引用"
                    )
                )
                db.execute(
                    "UPDATE citation_items SET phase=?,state=?,root_year=?,reason=? WHERE job_id=? AND source_id=?",
                    (
                        "relations" if expand else "metadata",
                        (
                            "pending"
                            if expand
                            else (
                                "missing_year"
                                if unknown_year
                                else "reused" if from_cache else "complete"
                            )
                        ),
                        root_year,
                        reason,
                        job["id"],
                        item["source_id"],
                    ),
                )
                return
            refs = normalized["references"]
            remaining = params["max_edges"] - current["seen_edges"]
            chunk = refs[item["cursor"] : item["cursor"] + min(200, max(0, remaining))]
            source = repo.resolve(item["source_id"], item["paper_id"])
            source_id = canonical_key(db, normalized["id"]) or item["source_id"]
            added = 0
            for target_id in chunk:
                target_id = source_key(target_id)
                if not target_id:
                    continue
                child = canonical_key(db, target_id) or target_id
                target_book = (normalized.get("target_books") or {}).get(target_id)
                if target_book:
                    save_book(
                        db, target_id, dict(target_book, id=target_id), item["provider"]
                    )
                target = repo.resolve(target_id)
                if source["id"] == target["id"]:
                    continue
                stamp = datetime.now(timezone.utc).isoformat()
                added += db.execute(
                    "INSERT OR IGNORE INTO citation_edges VALUES(?,?,?,?,?,?)",
                    (
                        source_id,
                        target_id,
                        item["provider"],
                        source.get("paper_id"),
                        target.get("paper_id"),
                        stamp,
                    ),
                ).rowcount
                if source.get("paper_id"):
                    db.execute(
                        """INSERT INTO paper_references VALUES(?,?,?,?) ON CONFLICT(source_paper_id,target_source_id)
                    DO UPDATE SET target_paper_id=COALESCE(excluded.target_paper_id,paper_references.target_paper_id),observed_at=excluded.observed_at""",
                        (source["paper_id"], target_id, target.get("paper_id"), stamp),
                    )
                # 已有引用目录节点即使在年份边界之外也保留；只限制继续请求它的引用。
                known = db.execute(
                    """SELECT 1 FROM citation_items i LEFT JOIN bibliographic_records b ON b.source_id=i.source_id
                 WHERE i.job_id=? AND (i.source_id=? OR b.canonical_id=?) LIMIT 1""",
                    (job["id"], child, child),
                ).fetchone()
                if not known:
                    db.execute(
                        "INSERT OR IGNORE INTO citation_items(job_id,source_id,paper_id,depth,root_year,phase) VALUES(?,?,?,?,?,'metadata')",
                        (
                            job["id"],
                            child,
                            target.get("paper_id"),
                            item["depth"] + 1,
                            root_year,
                        ),
                    )
            cursor = item["cursor"] + len(chunk)
            done = cursor >= len(refs)
            db.execute(
                "UPDATE citation_jobs SET seen_edges=seen_edges+?,new_edges=new_edges+?,updated=? WHERE id=?",
                (len(chunk), added, time.time(), job["id"]),
            )
            db.execute(
                "UPDATE citation_items SET cursor=?,state=?,root_year=?,reason=? WHERE job_id=? AND source_id=?",
                (
                    cursor,
                    (
                        "reused"
                        if done and from_cache and not added
                        else "complete" if done else "pending"
                    ),
                    root_year,
                    "复用已取得引用资料" if from_cache else "引用关系已保存",
                    job["id"],
                    item["source_id"],
                ),
            )
            if not done and remaining <= len(chunk):
                db.execute(
                    "UPDATE citation_jobs SET state=CASE WHEN state='paused' THEN state ELSE 'limited' END,message='达到关系处理上限，已保存检查点；提高上限后继续' WHERE id=?",
                    (job["id"],),
                )

        return write_retry(self.database, operation)

    def query_key_for_fallback(self, db, item, record):
        """仅可靠DOI可触发Crossref补漏；不把来源404转换为模糊题名搜索。"""
        if doi_key(record.get("doi")):
            return source_key(record["doi"])
        copy = {**item, "provider": "crossref"}
        return self.query_key(db, copy)

    def archive(self, job):
        """完成后归档本任务已处理关系；暂停/取消不被归档结果覆盖。"""
        try:
            self.check(job["id"])
            with connect(self.database) as db:
                current = dict(
                    db.execute(
                        "SELECT * FROM citation_jobs WHERE id=?", (job["id"],)
                    ).fetchone()
                )
            if current["archive_json"]:
                result = json.loads(current["archive_json"])
            else:
                if self.archiver:
                    result = self.archiver(self.database, job["id"])
                else:
                    from .citation_archive import archive_job

                    result = archive_job(
                        self.database, job["id"], lambda: self.check(job["id"])
                    )

            def finish(db):
                gaps = db.execute(
                    "SELECT 1 FROM citation_items WHERE job_id=? AND state IN ('failed','missing','needs_review','missing_year') LIMIT 1",
                    (job["id"],),
                ).fetchone()
                db.execute(
                    "UPDATE citation_jobs SET archive_json=?,state=CASE WHEN state IN ('paused','cancelled') THEN state ELSE ? END,message=?,updated=? WHERE id=?",
                    (
                        json.dumps(result),
                        "completed_with_gaps" if gaps else "complete",
                        (
                            "已保存共享引用资料；缺项原因可在逐项结果查看"
                            if gaps
                            else "引用补全完成，所有引用图可刷新查看"
                        ),
                        time.time(),
                        job["id"],
                    ),
                )

            write_retry(self.database, finish)
        except WorkPaused:
            return False
        except Exception:
            logging.exception("引用任务%s归档等待", job["id"])
            self.wait(
                job,
                "waiting_source",
                "关系已入库，HDFS/Spark归档尚未完成，一分钟后重试",
                time.time() + 60,
            )
        return True
