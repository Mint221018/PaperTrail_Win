"""月度统计持久队列：重用已发布成员，后台冻结日期→HDFS/Spark→校验→等待发布。"""

import hashlib
import json
import logging
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from .store import connect
from .topic_repository import TopicRepository
from .topic_quality import review_flags
from .admin_store import effective_view
from .publication_dates import describe
from .analysis_materials import marks
from . import managed_storage as storage
from .runtime import hdfs_path, project_root
from .io import write_json


class MonthlyWorker:
    """由既有独占后台调度器调用，runner仅供隔离验收注入。"""

    def __init__(self, database, stop_event=None, runner=None):
        self.database = str(database)
        self.stop_event = stop_event
        self.runner = runner or self.compute

    def available(self, run):
        from .data_lifecycle import blocked

        if self.stop_event and self.stop_event.is_set():
            return False
        with connect(self.database) as db:
            job = TopicRepository(db).job(run["job_id"])
            state = db.execute(
                "SELECT state FROM monthly_runs WHERE id=?", (run["id"],)
            ).fetchone()
            return bool(
                job
                and job["state"] == "published"
                and state
                and state[0] in ("queued", "processing")
                and not blocked(db)
            )

    def freeze(self, run, job):
        """读取同一SQLite快照；元数据修正只影响新统计版，不改聚类结果或旧统计。"""
        root = storage.local_path(job["local_root"]) / "hotspots" / run["id"]
        root.mkdir(parents=True, exist_ok=True)
        raw = root / "input"
        raw.mkdir(exist_ok=True)
        file = raw / "records.jsonl"
        if (raw / "manifest.json").exists():
            manifest = json.loads((raw / "manifest.json").read_text())
            with file.open("rb") as stream:
                digest = hashlib.sha256()
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            if digest.hexdigest() != manifest["sha256"]:
                raise ValueError("月度冻结输入校验失败，请新建统计任务")
            return root, manifest
        count = 0
        sha = hashlib.sha256()
        part = file.with_suffix(".tmp")
        try:
            with connect(self.database) as db:
                db.execute("BEGIN")
                cursor = db.execute(
                    "SELECT i.paper_id,m.topic_no,m.position,p.title,p.year,p.publication_date,p.abstract FROM analysis_inputs i LEFT JOIN analysis_members m ON m.job_id=i.job_id AND m.paper_id=i.paper_id LEFT JOIN "
                    + effective_view(db)
                    + " p ON p.paper_id=i.paper_id WHERE i.job_id=? ORDER BY i.paper_id",
                    (job["id"],),
                )
                with part.open("wb") as f:
                    for row in cursor:
                        if count % 500 == 0 and not self.available(run):
                            raise RuntimeError(
                                "统计已中断，所属分析或数据库状态发生变化"
                            )
                        r = dict(row)
                        if r["title"] is None:
                            raise ValueError("部分输入论文已删除，请重新生成系统论文集")
                        info = describe(r["year"], r["publication_date"])
                        month = (
                            info["publication_date"][:7]
                            if info["date_precision"] in ("month", "day")
                            else None
                        )
                        normalized = "".join(
                            c.casefold() for c in r["title"] if c.isalnum()
                        )
                        family = (
                            hashlib.sha256(
                                (str(r["year"]) + ":" + normalized).encode()
                            ).hexdigest()
                            if len(normalized) >= 32
                            else r["paper_id"]
                        )
                        r["month"] = month
                        r["abstract_usable"] = bool(r["abstract"])
                        item = dict(
                            paper_id=r["paper_id"],
                            month=month,
                            topic_no=r["topic_no"],
                            position=r["position"],
                            family=family,
                            excluded=any(k.startswith("explicit_") for k in marks(r)),
                            has_abstract=bool(r["abstract"]),
                        )
                        payload = (
                            json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n"
                        ).encode()
                        f.write(payload)
                        sha.update(payload)
                        count += 1
            if count != json.loads(job["manifest"])["selected_count"]:
                raise ValueError("月度输入与系统分析成员数不一致")
            part.replace(file)
        finally:
            part.unlink(missing_ok=True)
        manifest = dict(
            sha256=sha.hexdigest(),
            count=count,
            frozen_at=time.time(),
            analysis_input_sha=job["input_sha"],
            material_rule="explicit-materials-v3",
            date_rule="publication-dates-describe-conservative",
        )
        write_json(raw / "manifest.json", manifest)
        return root, manifest

    def compute(self, run, job, root, manifest):
        """复用统一HDFS路径与进程组退出规则；不在HTTP线程启动Spark。"""
        from .topic_worker import TopicWorker
        from .ingest.pilot import ensure_hdfs, exclusive_run

        with exclusive_run(project_root() / "data/pilot/.run.lock"):
            ensure_hdfs()
            remote = hdfs_path(
                "analysis", job["library_key"], job["id"], "hotspots", run["id"]
            )
            storage.run_hdfs("-mkdir", "-p", remote)
            TopicWorker(self.database).upload_input(root / "input", remote + "/input")
            attempt = "attempt-" + uuid.uuid4().hex
            output = root / attempt
            output.mkdir()
            with (output / "spark.log").open("w") as log:
                process = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "papertrail.monthly_model",
                        "--input",
                        remote + "/input/records.jsonl",
                        "--output",
                        remote + "/" + attempt,
                        "--local",
                        str(output),
                    ],
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=os.name == "posix",
                )
                try:
                    while process.poll() is None:
                        if not self.available(run):
                            raise RuntimeError("统计已中断；可在恢复后新建任务")
                        time.sleep(0.3)
                    if process.returncode:
                        raise RuntimeError("Spark月度统计失败，请检查该任务spark.log")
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
            return output

    def import_result(self, run, job, root, manifest, output):
        """一次事务核对身份、月份、计数和代表论文后才标记就绪，半套产物不可发布。"""
        report = json.loads((output / "report.json").read_text())
        params = json.loads(job["params"])
        source_manifest = json.loads(job["manifest"])
        topics = {r["topic_no"] for r in json.loads(job["report"])["topics"]}
        if report.get("schema") != "monthly-hotspots-v1":
            raise ValueError("月度统计产物格式无效")
        with connect(self.database) as db:
            db.execute("BEGIN IMMEDIATE")
            current = TopicRepository(db).job(job["id"])
            state = db.execute(
                "SELECT state FROM monthly_runs WHERE id=?", (run["id"],)
            ).fetchone()
            if not state or state[0] != "processing":
                raise ValueError("统计已取消，结果不再导入")
            if not current or current["state"] != "published":
                raise ValueError("所属分析已失效，拒绝导入")
            db.execute("DELETE FROM monthly_inputs WHERE run_id=?", (run["id"],))
            n = 0
            with (output / "members.jsonl").open() as f:
                for line in f:
                    p = json.loads(line)
                    month = p["month"]
                    if month is not None:
                        from .monthly_hotspots import window

                        window(month, 1)
                        if (
                            not params["year_from"]
                            <= int(month[:4])
                            <= params["year_to"]
                        ):
                            raise ValueError("统计月份超出分析年份")
                    if p["topic_no"] is not None and p["topic_no"] not in topics:
                        raise ValueError("统计含未知主题")
                    db.execute(
                        "INSERT INTO monthly_inputs VALUES(?,?,?,?,?)",
                        (
                            run["id"],
                            p["paper_id"],
                            month,
                            p["topic_no"],
                            int(p["excluded"]),
                        ),
                    )
                    n += 1
            # 每个冻结输入恰好一条；不能用等量替换未知身份蒙混通过。
            if (
                n != manifest["count"]
                or db.execute(
                    "SELECT 1 FROM monthly_inputs m LEFT JOIN analysis_inputs i ON i.job_id=? AND i.paper_id=m.paper_id WHERE m.run_id=? AND i.paper_id IS NULL LIMIT 1",
                    (job["id"], run["id"]),
                ).fetchone()
            ):
                raise ValueError("统计成员身份与冻结输入不符")
            # 与原冻结文件逐字段对照，包括跨月家族去重，防止等量换成员/换主题通过计数核验。
            db.execute(
                "CREATE TEMP TABLE monthly_frozen(paper_id TEXT PRIMARY KEY,month TEXT,topic_no INTEGER,excluded INTEGER,family TEXT)"
            )
            with (root / "input/records.jsonl").open() as f:
                db.executemany(
                    "INSERT INTO monthly_frozen VALUES(?,?,?,?,?)",
                    (
                        (
                            p["paper_id"],
                            p["month"],
                            p["topic_no"],
                            int(p["excluded"]),
                            p["family"],
                        )
                        for p in map(json.loads, f)
                    ),
                )
            mismatch = db.execute(
                """WITH expected AS (
              SELECT *,excluded OR (row_number() OVER(PARTITION BY family ORDER BY month IS NULL,month,paper_id)>1) AS hidden
              FROM monthly_frozen)
              SELECT 1 FROM monthly_inputs m JOIN expected f USING(paper_id) WHERE m.run_id=? AND
              (m.month IS NOT f.month OR m.topic_no IS NOT f.topic_no OR m.excluded!=f.hidden) LIMIT 1""",
                (run["id"],),
            ).fetchone()
            if mismatch:
                raise ValueError("月度成员的月份、主题或资料类型规则与冻结输入不符")
            actual = [
                dict(month=r[0], eligible=r[1], grouped=r[2])
                for r in db.execute(
                    "SELECT month,count(*),sum(topic_no IS NOT NULL) FROM monthly_inputs WHERE run_id=? AND excluded=0 AND month IS NOT NULL GROUP BY month ORDER BY month",
                    (run["id"],),
                )
            ]
            expected = sorted(report["months"], key=lambda r: r["month"])
            if actual != expected:
                raise ValueError("月度总数与统计成员不符")
            groups = {
                (r[0], r[1]): r[2]
                for r in db.execute(
                    "SELECT month,topic_no,count(*) FROM monthly_inputs WHERE run_id=? AND excluded=0 AND month IS NOT NULL AND topic_no IS NOT NULL GROUP BY month,topic_no",
                    (run["id"],),
                )
            }
            if (
                len(report["groups"]) != len(groups)
                or {(r["month"], r["topic_no"]): r["count"] for r in report["groups"]}
                != groups
            ):
                raise ValueError("月度主题计数与成员不符")
            for g in report["groups"]:
                if len(g["representatives"]) > 3 or len(
                    set(g["representatives"])
                ) != len(g["representatives"]):
                    raise ValueError("代表论文重复或超限")
                for identity in g["representatives"]:
                    if not db.execute(
                        "SELECT 1 FROM monthly_inputs WHERE run_id=? AND paper_id=? AND month=? AND topic_no=? AND excluded=0",
                        (run["id"], identity, g["month"], g["topic_no"]),
                    ).fetchone():
                        raise ValueError("代表论文不属于对应月份和主题")
            total = db.execute(
                "SELECT count(*),sum(excluded),sum(excluded=0 AND month IS NULL) FROM monthly_inputs WHERE run_id=?",
                (run["id"],),
            ).fetchone()
            if tuple(total) != (
                report["input_count"],
                report["excluded_count"],
                report["unknown_month_count"],
            ):
                raise ValueError("质量覆盖汇总与成员不符")
            report.update(
                frozen_at=manifest["frozen_at"],
                input_sha=manifest["sha256"],
                source_analysis_sha=job["input_sha"],
                selection_complete=manifest["count"] == source_manifest["scope_total"],
                date_coverage=sum(r["eligible"] for r in actual)
                / max(1, n - report["excluded_count"]),
                topic_quality_warning=review_flags(json.loads(job["report"])).get(
                    "requires_review", False
                ),
            )
            db.execute(
                "UPDATE monthly_runs SET state='ready',report=?,updated=? WHERE id=?",
                (json.dumps(report, ensure_ascii=False), time.time(), run["id"]),
            )

    def step(self):
        """进程重启复用已经冻结的输入，失败保留日志与旧公开统计。"""
        from .data_lifecycle import blocked

        with connect(self.database) as db:
            if blocked(db):
                return False
            r = db.execute(
                "SELECT * FROM monthly_runs WHERE state IN ('queued','processing') ORDER BY created,id LIMIT 1"
            ).fetchone()
            if not r:
                return False
            run = dict(r)
            job = TopicRepository(db).job(run["job_id"])
            db.execute(
                "UPDATE monthly_runs SET state='processing',updated=? WHERE id=?",
                (time.time(), run["id"]),
            )
        try:
            if not self.available(run):
                raise ValueError("所属系统论文集未发布或已失效")
            root, manifest = self.freeze(run, job)
            output = self.runner(run, job, root, manifest)
            self.import_result(run, job, root, manifest, output)
        except Exception as error:
            # 用户取消不记失败；服务停止重新排队，恢复时复用已冻结输入。
            with connect(self.database) as db:
                current = db.execute(
                    "SELECT state FROM monthly_runs WHERE id=?", (run["id"],)
                ).fetchone()
                if current and current[0] == "cancelled":
                    return True
                if self.stop_event and self.stop_event.is_set():
                    db.execute(
                        "UPDATE monthly_runs SET state='queued',updated=? WHERE id=?",
                        (time.time(), run["id"]),
                    )
                    return True
            # 仅记录可解释错误，不把凭据、请求URL或异常完整repr回显网页。
            message = (
                str(error)
                if isinstance(error, (ValueError, RuntimeError))
                else f"月度统计失败（{type(error).__name__}），请查看本地日志"
            )
            logging.getLogger(__name__).exception(
                "Monthly statistics task failed: %s", run["id"]
            )
            with connect(self.database) as db:
                db.execute(
                    "UPDATE monthly_runs SET state='failed',error=?,updated=? WHERE id=? AND state!='cancelled'",
                    (message[:1000], time.time(), run["id"]),
                )
        return True
