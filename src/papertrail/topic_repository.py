"""主题分析的持久化边界：任务、冻结输入身份、主题结果与公开版本指针分别保存。"""

import json
from datetime import date
from .admin_store import effective_view
from .topic_classification import classification_display_label


def initialize(db):
    """只增附属表，不修改来源数据或已有个人集合；服务启动时调用。"""
    for sql in (
        """CREATE TABLE IF NOT EXISTS analysis_series(id TEXT PRIMARY KEY,name TEXT NOT NULL,
        library_key TEXT NOT NULL,created REAL NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS analysis_jobs(id TEXT PRIMARY KEY,series_id TEXT NOT NULL REFERENCES analysis_series(id),
        actor INTEGER NOT NULL REFERENCES accounts(id),state TEXT NOT NULL,params TEXT NOT NULL,
        input_sha TEXT,manifest TEXT,local_root TEXT,hdfs_root TEXT,attempt INTEGER NOT NULL DEFAULT 0,
        report TEXT,error TEXT NOT NULL DEFAULT '',message TEXT NOT NULL DEFAULT '',created REAL NOT NULL,updated REAL NOT NULL)""",
        """CREATE UNIQUE INDEX IF NOT EXISTS one_analysis_per_series ON analysis_jobs(series_id)
        WHERE state IN ('queued','preparing','processing')""",
        # 输入身份只作逻辑引用，以便公共回收前定位受影响的整批结果和归档。
        """CREATE TABLE IF NOT EXISTS analysis_inputs(job_id TEXT NOT NULL REFERENCES analysis_jobs(id),
        paper_id TEXT NOT NULL,metadata_hash TEXT NOT NULL,has_abstract INTEGER NOT NULL,
        PRIMARY KEY(job_id,paper_id))""",
        "CREATE INDEX IF NOT EXISTS analysis_input_paper ON analysis_inputs(paper_id,job_id)",
        """CREATE TABLE IF NOT EXISTS analysis_topics(job_id TEXT NOT NULL REFERENCES analysis_jobs(id),
        topic_no INTEGER NOT NULL,label TEXT NOT NULL,keywords TEXT NOT NULL,member_count INTEGER NOT NULL,
        representatives TEXT NOT NULL,PRIMARY KEY(job_id,topic_no))""",
        """CREATE TABLE IF NOT EXISTS analysis_members(job_id TEXT NOT NULL,paper_id TEXT NOT NULL,topic_no INTEGER NOT NULL,
        distance REAL NOT NULL,position INTEGER NOT NULL,PRIMARY KEY(job_id,paper_id),
        FOREIGN KEY(job_id,topic_no) REFERENCES analysis_topics(job_id,topic_no))""",
        "CREATE UNIQUE INDEX IF NOT EXISTS analysis_member_position ON analysis_members(job_id,topic_no,position)",
        "CREATE INDEX IF NOT EXISTS analysis_member_page ON analysis_members(job_id,topic_no,position,paper_id)",
        """CREATE TABLE IF NOT EXISTS analysis_publications(series_id TEXT PRIMARY KEY REFERENCES analysis_series(id),
        job_id TEXT NOT NULL REFERENCES analysis_jobs(id),published REAL NOT NULL,actor INTEGER NOT NULL REFERENCES accounts(id))""",
        """CREATE TABLE IF NOT EXISTS analysis_series_revision(series_id TEXT PRIMARY KEY REFERENCES analysis_series(id),
        revision INTEGER NOT NULL DEFAULT 0)""",
        """CREATE TABLE IF NOT EXISTS analysis_requests(actor INTEGER NOT NULL REFERENCES accounts(id),token TEXT NOT NULL,
        intent_hash TEXT NOT NULL,result TEXT NOT NULL,PRIMARY KEY(actor,token))""",
    ):
        db.execute(sql)

    from .naming_repository import initialize as initialize_naming

    initialize_naming(db)

    from .monthly_hotspots import initialize as initialize_monthly

    initialize_monthly(db)

    # 覆盖年份/主题统计只需读取窄索引，不触碰每篇的宽元数据行。
    db.execute(
        "CREATE INDEX IF NOT EXISTS analysis_year_dimension ON papers(year,paper_id)"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS analysis_topic_dimension ON papers(topic,paper_id)"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS analysis_correction_dimension ON corrections(field,paper_id)"
    )

    # NULL marks releases produced before the frozen-year projection existed.
    if not any(
        row[1] == "year" for row in db.execute("PRAGMA table_info(analysis_inputs)")
    ):
        db.execute("ALTER TABLE analysis_inputs ADD COLUMN year INTEGER")


class TopicRepository:
    """只执行本地SQL；所有者和发布规则在服务中，训练与HDFS操作在工作器中。"""

    def __init__(self, db):
        self.db = db

    def job(self, identity):
        row = self.db.execute(
            "SELECT j.*,s.name AS series_name,s.library_key, "
            "EXISTS(SELECT 1 FROM analysis_publications p WHERE p.job_id=j.id) AS current_publication "
            "FROM analysis_jobs j JOIN analysis_series s ON s.id=j.series_id WHERE j.id=?",
            (identity,),
        ).fetchone()
        return dict(row) if row else None

    def series(self, identity):
        row = self.db.execute(
            """SELECT s.*,r.revision,p.job_id AS published_job,p.published
        FROM analysis_series s JOIN analysis_series_revision r ON r.series_id=s.id
        LEFT JOIN analysis_publications p ON p.series_id=s.id WHERE s.id=?""",
            (identity,),
        ).fetchone()
        return dict(row) if row else None

    def scope(self, params):
        """年份粒度筛选；来源主题为可选范围，不将它当作聚类真值。"""
        where, args = ["typeof(year)='integer'", "year BETWEEN ? AND ?"], [
            params["year_from"],
            params["year_to"],
        ]
        if params.get("source_topic") == "__missing__":
            where.append("COALESCE(topic,'')=''")
        elif params.get("source_topic"):
            where.append("topic=?")
            args.append(params["source_topic"])
        return " AND ".join(where), args

    def dimension_source(self, field):
        """仅允许两个受控列；排除已修正原值，再合并审核值，避免全行临时视图扫描。"""
        if field not in ("year", "topic"):
            raise ValueError("不支持的统计维度")
        if not self.db.execute(
            "SELECT 1 FROM corrections WHERE field=? LIMIT 1", (field,)
        ).fetchone():
            return "SELECT " + field + " AS value FROM papers"
        return (
            "SELECT p."
            + field
            + " AS value FROM papers p WHERE NOT EXISTS(SELECT 1 FROM corrections c WHERE c.paper_id=p.paper_id AND c.field='"
            + field
            + "') UNION ALL SELECT COALESCE(json_extract(c.value,'$'),p."
            + field
            + ") AS value FROM corrections c JOIN papers p ON p.paper_id=c.paper_id WHERE c.field='"
            + field
            + "'"
        )

    def settings(self):
        # 审核修正单独覆盖原值；从两条窄索引合并维度，语义与effective_view一致。
        year_source = self.dimension_source("year")
        years = [
            dict(year=r[0], count=r[1])
            for r in self.db.execute(
                "SELECT value,count(*) FROM ("
                + year_source
                + ") WHERE typeof(value)='integer' AND value BETWEEN 1900 AND ? GROUP BY value ORDER BY value DESC",
                (date.today().year,),
            )
        ]
        topic_source = self.dimension_source("topic")
        topics = [
            dict(value=r[0] or "__missing__", count=r[1])
            for r in self.db.execute(
                "SELECT value,count(*) FROM ("
                + topic_source
                + ") GROUP BY value ORDER BY count(*) DESC,value LIMIT 100"
            )
        ]
        series = [
            self.series(r[0])
            for r in self.db.execute(
                "SELECT id FROM analysis_series ORDER BY created DESC"
            )
        ]
        return dict(
            years=years,
            topics=topics,
            series=series,
            default_year=years[0]["year"] if years else None,
        )

    def year_counts(self, params):
        """在冻结输入的同一读取事务内统计全范围，区别实际收录和抽取样本。"""
        condition, args = self.scope(params)
        return {
            str(row[0]): row[1]
            for row in self.db.execute(
                "SELECT year,count(*) FROM "
                + effective_view(self.db)
                + " WHERE "
                + condition
                + " GROUP BY year",
                args,
            )
        }

    def input_rows(self, params):
        """调用方保持只读快照；游标流式输出，抽样仅取稳定身份顺序，不称随机抽样。"""
        condition, args = self.scope(params)
        table = effective_view(self.db)
        total = self.db.execute(
            "SELECT count(*) FROM " + table + " WHERE " + condition, args
        ).fetchone()[0]
        fields = "paper_id,title,year,doi,authors,venue,abstract,topic,source_record_id"
        cursor = self.db.execute(
            "SELECT "
            + fields
            + " FROM "
            + table
            + " WHERE "
            + condition
            + " ORDER BY paper_id"
            + (" LIMIT ?" if params["sample_size"] else ""),
            [*args, *([params["sample_size"]] if params["sample_size"] else [])],
        )
        return total, cursor

    def topics(self, job_id):
        return [
            {
                **dict(r),
                "label": classification_display_label(r["display_label"]),
                "original_label": classification_display_label(r["original_label"]),
            }
            for r in self.db.execute(
                "SELECT t.*,t.label AS original_label,COALESCE(n.label,t.label) AS display_label,COALESCE(n.summary,'') AS summary FROM analysis_topics t LEFT JOIN naming_publications n ON n.job_id=t.job_id AND n.topic_no=t.topic_no WHERE t.job_id=? ORDER BY t.member_count DESC,t.topic_no",
                (job_id,),
            )
        ]

    def topic(self, job_id, topic):
        """Return the label and keywords for one topic in a fixed release."""
        row = self.db.execute(
            "SELECT COALESCE(n.label,t.label) AS label,t.keywords,COALESCE(n.summary,'') AS summary FROM analysis_topics t LEFT JOIN naming_publications n ON n.job_id=t.job_id AND n.topic_no=t.topic_no WHERE t.job_id=? AND t.topic_no=?",
            (job_id, topic),
        ).fetchone()
        if row is None:
            return None
        return {**dict(row), "label": classification_display_label(row["label"])}

    def member_scope(self, job_id, topic, window=None, query=""):
        """Build the shared membership predicate for reading and adoption."""
        source = " FROM analysis_members m"
        args = [job_id, topic]
        where = " WHERE m.job_id=? AND m.topic_no=?"
        if window:
            source += (
                " JOIN analysis_inputs i ON i.job_id=m.job_id AND i.paper_id=m.paper_id"
            )
            where += " AND i.year BETWEEN ? AND ?"
            args.extend(window)
        if query:
            where += " AND instr(lower(p.title),lower(?))>0"
            args.append(query)
        return source, where, args

    def members(
        self, job_id, topic, offset, limit, *, window=None, query="", sort="relevance"
    ):
        """Read the effective book record while filtering by the frozen analysis year."""
        source, where, args = self.member_scope(job_id, topic, window, query)
        table = effective_view(self.db)
        joined = source + " JOIN " + table + " p ON p.paper_id=m.paper_id" + where
        count_sql = (
            joined
            if query
            else source + " JOIN papers p ON p.paper_id=m.paper_id" + where
        )
        total = self.db.execute("SELECT count(*)" + count_sql, args).fetchone()[0]
        year = (
            "i.year"
            if window
            else "(SELECT year FROM analysis_inputs WHERE job_id=m.job_id AND paper_id=m.paper_id)"
        )
        order = "analysis_year DESC," if sort == "newest" else ""
        rows = self.db.execute(
            f"SELECT p.*,m.distance,m.position,COALESCE({year},p.year) AS analysis_year"
            + joined
            + f" ORDER BY {order}m.position,m.paper_id LIMIT ? OFFSET ?",
            (*args, limit, offset),
        )
        return total, [dict(r) for r in rows]

    def replay(self, actor, token):
        row = self.db.execute(
            "SELECT * FROM analysis_requests WHERE actor=? AND token=?", (actor, token)
        ).fetchone()
        return dict(row) if row else None

    def remember(self, actor, token, digest, result):
        self.db.execute(
            "INSERT INTO analysis_requests VALUES(?,?,?,?)",
            (actor, token, digest, json.dumps(result, ensure_ascii=False)),
        )
        return result

    def latest_year(self):
        """默认年取有效审核书目，不以采集时间或系统当前年伪造数据覆盖。"""
        return self.db.execute(
            "SELECT max(year) FROM "
            + effective_view(self.db)
            + " WHERE typeof(year)='integer' AND year BETWEEN 1900 AND ?",
            (date.today().year,),
        ).fetchone()[0]

    def history(self, offset, limit):
        """分页目录、总数和全局运行标志，页面只解析小报告。"""
        rows = [
            self.job(r[0])
            for r in self.db.execute(
                "SELECT id FROM analysis_jobs ORDER BY created DESC,id LIMIT ? OFFSET ?",
                (limit, offset),
            )
        ]
        total = self.db.execute("SELECT count(*) FROM analysis_jobs").fetchone()[0]
        running = bool(
            self.db.execute(
                "SELECT 1 FROM analysis_jobs WHERE state IN ('queued','preparing','processing') LIMIT 1"
            ).fetchone()
        )
        running = running or bool(
            self.db.execute(
                "SELECT 1 FROM monthly_runs WHERE state IN ('queued','processing') LIMIT 1"
            ).fetchone()
        )
        return rows, total, running

    def active_job(self, series_id):
        """一个系列同一时刻只允许一个未完成训练。"""
        return bool(
            self.db.execute(
                "SELECT 1 FROM analysis_jobs WHERE series_id=? AND state IN ('queued','preparing','processing')",
                (series_id,),
            ).fetchone()
        )

    def create_series(self, identity, name, library_candidate, now):
        """数据库持久库身份使迁移目录后仍能追溯同一分析库。"""
        self.db.execute(
            "INSERT OR IGNORE INTO metadata VALUES('analysis_library_id',?)",
            (library_candidate,),
        )
        library = self.db.execute(
            "SELECT value FROM metadata WHERE key='analysis_library_id'"
        ).fetchone()[0]
        self.db.execute(
            "INSERT INTO analysis_series VALUES(?,?,?,?)",
            (identity, name, library, now),
        )
        self.db.execute("INSERT INTO analysis_series_revision VALUES(?,0)", (identity,))

    def create_job(self, identity, series, actor, params, now):
        """只登记任务；网页事务不碰文件、HDFS或模型。"""
        self.db.execute(
            "INSERT INTO analysis_jobs(id,series_id,actor,state,params,message,created,updated) VALUES(?,?,?,'queued',?,'等待HDFS/Spark分析队列',?,?)",
            (identity, series, actor, json.dumps(params, ensure_ascii=False), now, now),
        )

    def control(self, identity, state, message, now):
        """写入已核对的取消/重试决定，不在仓储推断用户意图。"""
        self.db.execute(
            "UPDATE analysis_jobs SET state=?,error='',message=?,updated=? WHERE id=?",
            (state, message, now, identity),
        )

    def input_missing(self, identity):
        """输入被回收则不能把不完整版本设为公开。"""
        return bool(
            self.db.execute(
                "SELECT 1 FROM analysis_inputs i LEFT JOIN papers p ON p.paper_id=i.paper_id WHERE i.job_id=? AND p.paper_id IS NULL LIMIT 1",
                (identity,),
            ).fetchone()
        )

    def publish(self, row, actor, labels, report, now):
        """在同一事务更新审核命名、公开指针及系列修订；旧模型和旧成员不改。"""
        if labels is not None:
            for n, label in labels.items():
                self.db.execute(
                    "UPDATE analysis_topics SET label=? WHERE job_id=? AND topic_no=?",
                    (label, row["id"], int(n)),
                )
        if row["state"] == "ready":
            self.db.execute(
                "UPDATE analysis_jobs SET report=? WHERE id=?",
                (json.dumps(report, ensure_ascii=False), row["id"]),
            )
        self.db.execute(
            "INSERT INTO analysis_publications VALUES(?,?,?,?) ON CONFLICT(series_id) DO UPDATE SET job_id=excluded.job_id,published=excluded.published,actor=excluded.actor",
            (row["series_id"], row["id"], now, actor),
        )
        self.db.execute(
            "UPDATE analysis_jobs SET state='published',message='已由管理员发布',updated=? WHERE id=?",
            (now, row["id"]),
        )
        self.db.execute(
            "UPDATE analysis_series_revision SET revision=revision+1 WHERE series_id=?",
            (row["series_id"],),
        )

    def withdraw(self, series_id):
        """撤下公开入口，保留历史分析和私人收藏；修订号永不因撤下归零。"""
        self.db.execute(
            "DELETE FROM analysis_publications WHERE series_id=?", (series_id,)
        )
        self.db.execute(
            "UPDATE analysis_series_revision SET revision=revision+1 WHERE series_id=?",
            (series_id,),
        )

    def representative_papers(self, ids):
        """按稳定身份读取当前有效的轻量书目，不回显内部ID充当题名。"""
        rows = {
            r["paper_id"]: dict(r)
            for r in self.db.execute(
                "SELECT paper_id,title,year,venue FROM "
                + effective_view(self.db)
                + " WHERE paper_id IN (SELECT value FROM json_each(?))",
                (json.dumps(ids),),
            )
        }
        return [rows[p] for p in ids if p in rows]

    def published_series(self):
        """仅列当前指针指向已发布且未失效的系列。"""
        return [
            r[0]
            for r in self.db.execute(
                "SELECT p.series_id FROM analysis_publications p JOIN analysis_jobs j ON j.id=p.job_id WHERE j.state='published' ORDER BY p.published DESC"
            )
        ]

    def adoption_members(self, job_id, topic, selected, window=None):
        """Resolve the complete selection against the same frozen membership as the page."""
        source, where, args = self.member_scope(job_id, topic, window)
        if selected is not None:
            where += " AND m.paper_id IN (SELECT value FROM json_each(?))"
            args.append(json.dumps(selected))
        return [
            r[0]
            for r in self.db.execute(
                "SELECT m.paper_id"
                + source
                + where
                + " ORDER BY m.position,m.paper_id LIMIT 10001",
                args,
            )
        ]

    def adoption_counts(self, collection_id, ids):
        """分别返回缺失公共成员和已有收藏；未知/缺失不能作为重复成功跳过。"""
        payload = json.dumps(ids)
        missing = self.db.execute(
            "SELECT count(*) FROM json_each(?) x LEFT JOIN papers p ON p.paper_id=x.value WHERE p.paper_id IS NULL",
            (payload,),
        ).fetchone()[0]
        present = self.db.execute(
            "SELECT count(*) FROM collection_items WHERE collection_id=? AND paper_id IN (SELECT value FROM json_each(?))",
            (collection_id, payload),
        ).fetchone()[0]
        return missing, present

    def adopt(self, collection_id, ids, now):
        """只追加成员，保留已有备注和文件选择；触发器同步工作区修订。"""
        self.db.executemany(
            "INSERT OR IGNORE INTO collection_items VALUES(?,?,?)",
            ((collection_id, p, now) for p in ids),
        )
