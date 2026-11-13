"""持久化主题任务工作器：冻结现有公开书目→HDFS→独立Spark→校验→待发布结果。"""

import hashlib
import json
import logging
import math
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from .store import connect
from .io import write_json
from .runtime import project_root, hdfs_path, hdfs_executable
from . import managed_storage as storage
from .topic_repository import TopicRepository
from .topic_service import digest
from .topic_quality import validate_report
from .topic_selection import AUTO_K, LEGACY_SELECTION_METHOD
from .text import clean_abstract, ABSTRACT_RULE_VERSION


class TopicExecutionError(RuntimeError):
    """可安全回显的已识别执行故障。"""


class TopicInterrupted(RuntimeError):
    pass


class TopicWorker:
    """由现有工作器在独占锁内调度；测试可注入runner，不改正式模型发布规则。"""

    def __init__(self, database, stop_event=None, runner=None):
        self.database = str(database)
        self.stop_event = stop_event
        self.runner = runner or self.run_process

    def available(self, identity):
        """取消、公共回收及服务停止都不能留下仍在运行的Spark子进程。"""
        if self.stop_event and self.stop_event.is_set():
            return False
        from .data_lifecycle import blocked

        with connect(self.database) as db:
            row = db.execute(
                "SELECT state FROM analysis_jobs WHERE id=?", (identity,)
            ).fetchone()
            return bool(
                row and row[0] in ("preparing", "processing") and not blocked(db)
            )

    def freeze(self, job):
        """流式固定单个数据库读取快照；摘要仅清洗到分析副本，不修改公共数据。"""
        params = json.loads(job["params"])
        relative = f"data/analysis/{job['library_key']}/{job['id']}"
        folder = storage.local_path(relative)
        raw = folder / "input"
        raw.mkdir(parents=True, exist_ok=True)
        part = raw / ("records." + uuid.uuid4().hex + ".tmp")
        total = 0
        selected = 0
        abstracts = 0
        content = hashlib.sha256()
        try:
            with connect(self.database) as db:
                db.execute("BEGIN")
                year_counts = TopicRepository(db).year_counts(params)
                total, rows = TopicRepository(db).input_rows(params)
                with part.open("wb") as stream:
                    for row in rows:
                        if selected % 200 == 0 and not self.available(job["id"]):
                            raise TopicInterrupted()
                        row = dict(row)
                        abstract = clean_abstract(row.get("abstract"), row.get("title"))
                        paper = dict(
                            paper_id=row["paper_id"],
                            title=(row["title"] or "")[:1000],
                            abstract=(abstract or "")[:20000],
                            year=row["year"],
                            source_topic=row["topic"],
                            metadata_hash=digest(row),
                            abstract_usable=bool(abstract),
                        )
                        line = (
                            json.dumps(paper, sort_keys=True, ensure_ascii=False) + "\n"
                        ).encode()
                        stream.write(line)
                        content.update(line)
                        selected += 1
                        abstracts += int(bool(abstract))
            if not selected:
                raise ValueError("所选年份和范围内没有论文，请调整条件")
            part.replace(raw / "records.jsonl")
        finally:
            part.unlink(missing_ok=True)
        manifest = dict(
            schema="topic-input-v1",
            sha256=content.hexdigest(),
            scope_total=total,
            year_counts=year_counts,
            selected_count=selected,
            frozen_member_years=True,
            usable_abstracts=abstracts,
            abstract_rule=ABSTRACT_RULE_VERSION,
            year_from=params["year_from"],
            year_to=params["year_to"],
            source_topic=params["source_topic"],
            sample_size=params["sample_size"],
            selection=(
                "stable_paper_id_limit" if params["sample_size"] else "all_in_scope"
            ),
            frozen_at=time.time(),
            text_limits=dict(title=1000, abstract=20000),
        )
        write_json(raw / "manifest.json", manifest)

        # 仅身份与指纹进入查询库，正文留在冻结文件；发布前不可见，失败可原子重做。
        def identities():
            with (raw / "records.jsonl").open(encoding="utf-8") as stream:
                for line in stream:
                    p = json.loads(line)
                    yield (
                        job["id"],
                        p["paper_id"],
                        p["metadata_hash"],
                        int(p["abstract_usable"]),
                        p["year"],
                    )

        with connect(self.database) as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT state FROM analysis_jobs WHERE id=?", (job["id"],)
            ).fetchone()
            if not current or current[0] != "preparing":
                raise TopicInterrupted()
            db.execute("DELETE FROM analysis_inputs WHERE job_id=?", (job["id"],))
            db.executemany(
                "INSERT INTO analysis_inputs(job_id,paper_id,metadata_hash,has_abstract,year) VALUES(?,?,?,?,?)",
                identities(),
            )
            db.execute(
                "UPDATE analysis_jobs SET input_sha=?,manifest=?,local_root=?,message='输入已冻结，等待HDFS/Spark',updated=? WHERE id=?",
                (
                    manifest["sha256"],
                    json.dumps(manifest, ensure_ascii=False),
                    relative,
                    time.time(),
                    job["id"],
                ),
            )
        return manifest

    def ensure_input(self, job):
        """已有冻结输入必须核对内容指纹，不因重试而悄悄纳入新论文。"""
        root = storage.local_path(job["local_root"])
        file = root / "input/records.jsonl"
        hasher = hashlib.sha256()
        with file.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                hasher.update(block)
        if hasher.hexdigest() != job["input_sha"]:
            raise ValueError("冻结输入校验失败，请新建分析任务，不覆盖原记录")
        return root

    def upload_input(self, raw, destination):
        """固定文件名通过stdin流式上传，避免Hadoop对本地中文/空格路径的解释差异。"""
        storage.validate_remote(destination)
        manifest = json.loads((raw / "manifest.json").read_text(encoding="utf-8"))
        if storage.exists("hdfs", destination):
            current = json.loads(
                storage.run_hdfs("-cat", destination + "/manifest.json")
            )
            if current.get("sha256") != manifest["sha256"]:
                raise ValueError("HDFS冻结输入与本地不同，拒绝覆盖")
            return
        stage = destination + ".uploading"
        if storage.exists("hdfs", stage):
            storage.run_hdfs("-rm", "-r", stage)
        storage.run_hdfs("-mkdir", "-p", stage)
        for name in ("records.jsonl", "manifest.json"):
            with (raw / name).open("rb") as source:
                result = subprocess.run(
                    [hdfs_executable(), "dfs", "-put", "-", stage + "/" + name],
                    stdin=source,
                    capture_output=True,
                    timeout=600,
                )
            if result.returncode:
                raise RuntimeError("HDFS输入上传失败，请检查服务状态后重试")
        storage.run_hdfs("-mv", stage, destination)

    def run_process(self, job):
        """Spark在独立进程运行，网页线程保持响应；取消时先正常退出，超时才清理本进程组。"""
        from .ingest.pilot import ensure_hdfs, exclusive_run

        root = self.ensure_input(job)
        params = json.loads(job["params"])
        from .topic_resources import process_environment

        with exclusive_run(project_root() / "data/pilot/.run.lock"):
            ensure_hdfs()
            remote = hdfs_path("analysis", job["library_key"], job["id"])
            # 新集群项目目录可能尚未存在，先创建本任务归档根，再核对输入缓存。
            storage.run_hdfs("-mkdir", "-p", remote)
            with connect(self.database) as db:
                db.execute(
                    "UPDATE analysis_jobs SET hdfs_root=? WHERE id=?",
                    (remote, job["id"]),
                )
            self.upload_input(root / "input", remote + "/input")
            result = root / ("attempt-" + str(job["attempt"]))
            result.mkdir(parents=True, exist_ok=True)
            command = [
                sys.executable,
                "-m",
                "papertrail.topic_model",
                "--input",
                remote + "/input/records.jsonl",
                "--output",
                remote + "/attempt-" + str(job["attempt"]),
                "--result",
                str(result),
                "--input-sha",
                job["input_sha"],
                "--k",
                str(params["k"]),
                "--seed",
                str(params["seed"]),
                "--algorithm",
                params["algorithm"],
            ]
            if params["k"] == AUTO_K:
                command.extend([
                    "--k-selection-method",
                    params.get("k_selection_method", LEGACY_SELECTION_METHOD),
                ])
            with (result / "spark.log").open("w") as log:
                process = subprocess.Popen(
                    command,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=os.name == "posix",
                    env=process_environment(
                        json.loads(job["manifest"])["selected_count"]
                    ),
                )
                try:
                    while process.poll() is None:
                        if not self.available(job["id"]):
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
                            raise TopicInterrupted()
                        time.sleep(0.3)
                    if process.returncode:
                        error = result / "error.json"
                        if error.exists():
                            raise ValueError(
                                json.loads(error.read_text(encoding="utf-8"))["message"]
                            )
                        from .topic_resources import failure_reason

                        raise TopicExecutionError(failure_reason(result / "spark.log"))
                finally:
                    if process.poll() is None:
                        process.terminate()
                        process.wait(timeout=15)
            return result

    def import_result(self, job, result):
        """核对完整身份集合、唯一分组和计数后才提交投影；失败无半套可发布结果。"""
        report = json.loads((result / "result.json").read_text(encoding="utf-8"))
        manifest = json.loads(job["manifest"])
        topics = report.get("topics", [])
        validate_report(report, manifest, json.loads(job["params"]), job["input_sha"])
        from .hotspot_statistics import validate_annual

        validate_annual(report, manifest, json.loads(job["params"]))
        with connect(self.database) as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT state FROM analysis_jobs WHERE id=?", (job["id"],)
            ).fetchone()
            if not current or current[0] != "processing":
                raise TopicInterrupted()
            db.execute("DELETE FROM analysis_members WHERE job_id=?", (job["id"],))
            db.execute("DELETE FROM analysis_topics WHERE job_id=?", (job["id"],))
            for topic in topics:
                if not topic.get("keywords") or not topic.get("label"):
                    raise ValueError("主题缺少可核对关键词")
                db.execute(
                    "INSERT INTO analysis_topics VALUES(?,?,?,?,?,?)",
                    (
                        job["id"],
                        topic["topic_no"],
                        topic["label"],
                        json.dumps(topic["keywords"], ensure_ascii=False),
                        topic["member_count"],
                        json.dumps(topic["representatives"]),
                    ),
                )
            count = 0
            with (result / "members.jsonl").open(encoding="utf-8") as stream:
                for line in stream:
                    p = json.loads(line)
                    if not db.execute(
                        "SELECT 1 FROM analysis_inputs WHERE job_id=? AND paper_id=?",
                        (job["id"], p["paper_id"]),
                    ).fetchone():
                        raise ValueError("分析成员不属于冻结输入")
                    if (
                        type(p["position"]) is not int
                        or p["position"] < 1
                        or type(p["distance"]) not in (int, float)
                        or not math.isfinite(p["distance"])
                        or not 0 <= p["distance"] <= 2
                    ):
                        raise ValueError("分析成员顺序或距离无效")
                    db.execute(
                        "INSERT INTO analysis_members VALUES(?,?,?,?,?)",
                        (
                            job["id"],
                            p["paper_id"],
                            p["topic_no"],
                            p["distance"],
                            p["position"],
                        ),
                    )
                    count += 1
            if count != report["usable_count"]:
                raise ValueError("分析成员数量不符")
            for topic in topics:
                n = db.execute(
                    "SELECT count(*) FROM analysis_members WHERE job_id=? AND topic_no=?",
                    (job["id"], topic["topic_no"]),
                ).fetchone()[0]
                positions = db.execute(
                    "SELECT min(position),max(position) FROM analysis_members WHERE job_id=? AND topic_no=?",
                    (job["id"], topic["topic_no"]),
                ).fetchone()
                if positions[0] != 1 or positions[1] != n:
                    raise ValueError("主题成员顺序不完整")
                if n != topic["member_count"]:
                    raise ValueError("主题成员数不符")
                if any(
                    not db.execute(
                        "SELECT 1 FROM analysis_members WHERE job_id=? AND topic_no=? AND paper_id=?",
                        (job["id"], topic["topic_no"], p),
                    ).fetchone()
                    for p in topic["representatives"]
                ):
                    raise ValueError("代表论文不属于其主题")
            if report.get("annual"):
                # 结构计数相符仍可能把年份分错；与冻结身份逐条核对，不查会变动的当前论文年。
                self.verify_annual_members(db, job, report["annual"])
            db.execute(
                "UPDATE analysis_jobs SET state='ready',report=?,message='分析完成，等待管理员预览和发布',error='',updated=? WHERE id=?",
                (json.dumps(report, ensure_ascii=False), time.time(), job["id"]),
            )

    def verify_annual_members(self, db, job, annual):
        """导入事务内核对年度聚合与实际成员；只读取受控冻结文件，内存不保存全部成员。"""
        root = self.ensure_input(job)
        db.execute(
            "CREATE TEMP TABLE frozen_analysis_year(paper_id TEXT PRIMARY KEY,year INTEGER,has_abstract INTEGER)"
        )

        def rows():
            with (root / "input/records.jsonl").open(encoding="utf-8") as stream:
                for line in stream:
                    item = json.loads(line)
                    yield item["paper_id"], item["year"], int(item["abstract_usable"])

        db.executemany("INSERT INTO frozen_analysis_year VALUES(?,?,?)", rows())
        actual = {
            (r[0], r[1]): r[2]
            for r in db.execute(
                "SELECT f.year,m.topic_no,count(*) FROM analysis_members m "
                "JOIN frozen_analysis_year f USING(paper_id) WHERE m.job_id=? GROUP BY f.year,m.topic_no",
                (job["id"],),
            )
        }
        expected = {(r["year"], r["topic_no"]): r["count"] for r in annual["groups"]}
        inputs = {
            r[0]: (r[1], r[2])
            for r in db.execute(
                "SELECT year,count(*),sum(has_abstract) FROM frozen_analysis_year GROUP BY year"
            )
        }
        if actual != expected or any(
            inputs.get(r["year"]) != (r["input_count"], r["abstract_count"])
            for r in annual["years"]
        ):
            raise ValueError("年度汇总与冻结论文成员不符，拒绝导入")
        for group in annual["groups"]:
            examples = group.get("representatives")
            if examples is None:
                continue  # Older aggregates remain readable.
            expected_examples = [
                r[0]
                for r in db.execute(
                    "SELECT m.paper_id FROM analysis_members m "
                    "JOIN frozen_analysis_year f USING(paper_id) "
                    "WHERE m.job_id=? AND m.topic_no=? AND f.year=? "
                    "ORDER BY m.position LIMIT 3",
                    (job["id"], group["topic_no"], group["year"]),
                )
            ]
            if examples != expected_examples:
                raise ValueError("年度代表论文与冻结主题成员不符")

    def step(self):
        """每次只处理一项；进程重启恢复冻结输入，失败等待管理员重试而不自动改参数。"""
        from .data_lifecycle import blocked

        if self.stop_event and self.stop_event.is_set():
            return False
        with connect(self.database) as db:
            if blocked(db):
                return False
            job = db.execute(
                "SELECT id FROM analysis_jobs WHERE state IN ('queued','preparing','processing') ORDER BY created,id LIMIT 1"
            ).fetchone()
            if not job:
                return False
            job = TopicRepository(db).job(job[0])
            state = "preparing" if not job["input_sha"] else "processing"
            db.execute(
                "UPDATE analysis_jobs SET state=?,attempt=attempt+?,message=?,error='',updated=? WHERE id=?",
                (
                    state,
                    int(state == "processing"),
                    (
                        "正在冻结输入"
                        if state == "preparing"
                        else "正在运行HDFS/Spark分析"
                    ),
                    time.time(),
                    job["id"],
                ),
            )
            job = TopicRepository(db).job(job["id"])
        try:
            if not job["input_sha"]:
                self.freeze(job)
            else:
                self.import_result(job, self.runner(job))
        except TopicInterrupted:
            with connect(self.database) as db:
                db.execute(
                    "UPDATE analysis_jobs SET state='queued',message='运行已安全停止，服务或数据管理恢复后继续固定输入',updated=? WHERE id=? AND state IN ('preparing','processing')",
                    (time.time(), job["id"]),
                )
        except Exception as error:
            logging.exception("主题分析%s失败", job["id"])
            message = (
                str(error)
                if isinstance(error, (ValueError, TopicExecutionError))
                else "本地分析失败（"
                + type(error).__name__
                + "），请检查HDFS、依赖与任务日志后重试"
            )
            with connect(self.database) as db:
                db.execute(
                    "UPDATE analysis_jobs SET state='failed',error=?,message='未发布结果，原公开版本保持不变',updated=? WHERE id=? AND state IN ('preparing','processing')",
                    (message[:500], time.time(), job["id"]),
                )
        return True
