"""发布版月度热点规则与查询；统计快照独立版本化，不重训系统论文集。"""

import json
import re
import time
import uuid
from datetime import date
from .auth import require_admin, AccessError
from .collection_service import integer
from .topic_service import TopicService, job_summary
from .topic_quality import review_flags
from .admin_store import effective_view
from .hotspot_policy import RISING_MIN_COUNT, default_month_window, rank_directions


def initialize(db):
    """附属统计表无论文物理外键；公共回收使所属分析失效后公开入口随之关闭。"""
    statements = """
      CREATE TABLE IF NOT EXISTS monthly_runs(
        id TEXT PRIMARY KEY,job_id TEXT NOT NULL,actor INTEGER NOT NULL,token TEXT NOT NULL,
        state TEXT NOT NULL,report TEXT,error TEXT NOT NULL DEFAULT '',created REAL NOT NULL,updated REAL NOT NULL,
        UNIQUE(actor,token));
      CREATE UNIQUE INDEX IF NOT EXISTS monthly_active ON monthly_runs(job_id) WHERE state IN ('queued','processing');
      CREATE TABLE IF NOT EXISTS monthly_inputs(
        run_id TEXT NOT NULL,paper_id TEXT NOT NULL,month TEXT,topic_no INTEGER,excluded INTEGER NOT NULL,
        PRIMARY KEY(run_id,paper_id));
      CREATE INDEX IF NOT EXISTS monthly_page ON monthly_inputs(run_id,topic_no,excluded,month,paper_id);
      CREATE TABLE IF NOT EXISTS monthly_publications(job_id TEXT PRIMARY KEY,run_id TEXT NOT NULL);
    """
    for statement in statements.split(";"):
        if statement.strip():
            db.execute(statement)


def shift(month, steps):
    """自然月位移，保留YYYY-MM协议格式。"""
    year, offset = divmod(int(month[:4]) * 12 + int(month[5:]) - 1 + steps, 12)
    return f"{year:04d}-{offset+1:02d}"


def window(through, width):
    """只接受1/2/3个月等长窗口，拒绝不合法或不受支持日期。"""
    if not isinstance(through, str) or not re.fullmatch(r"\d{4}-\d{2}", through):
        raise ValueError("请选择有效结束月份")
    date.fromisoformat(through + "-01")
    width = integer(width, "月份窗口", 1)
    if width not in (1, 2, 3):
        raise ValueError("请选择1、2或3个月")
    return (
        shift(through, 1 - width),
        through,
        shift(through, 1 - 2 * width),
        shift(through, -width),
    )


def summarize(report, through, width, *, today=None, compare_to=None):
    """从同一冻结统计版比较占比；分母包含有月份但未归组输入，不把缺失当零增长。"""
    first, last, prior_first, prior_last = window(through, width)
    today = today or date.today()
    months = {r["month"]: r for r in report["months"]}
    if through not in months:
        raise ValueError("所选月份不在此统计快照内")

    def period(start, end):
        return [r for m, r in months.items() if start <= m <= end]

    from .trend_comparison import baseline, changes

    def number(m):
        return int(m[:4]) * 12 + int(m[5:]) - 1

    def label(n):
        return f"{n//12:04d}-{n%12+1:02d}"

    if compare_to is not None:
        window(compare_to, 1)
    a, b, comparison_mode, missing = baseline(
        [number(m) for m, r in months.items() if r["eligible"]],
        number(first),
        int(width),
        number(compare_to) if compare_to else None,
    )
    prior_first, prior_last = label(a), label(b)
    current, previous = period(first, last), period(prior_first, prior_last)
    eligible = [sum(r["eligible"] for r in rs) for rs in (previous, current)]
    grouped = [sum(r["grouped"] for r in rs) for rs in (previous, current)]
    reasons = []
    required = [
        shift(start, i) for start in (prior_first, first) for i in range(int(width))
    ]
    complete_windows = all(m in months and months[m]["eligible"] for m in required)
    if not complete_windows:
        reasons.append("前后窗口有月份无可用数据")
    if through >= today.strftime("%Y-%m"):
        reasons.append("所选区间包含尚未结束的自然月")
    if not report["selection_complete"]:
        reasons.append("主题分析只选取了部分库内样本")
    if report["date_coverage"] < 0.6:
        reasons.append("可分月资料不足60%")
    if any(not n or k / n < 0.8 for n, k in zip(eligible, grouped)):
        reasons.append("至少一期参与归组的覆盖不足80%")
    if report.get("topic_quality_warning"):
        reasons.append("主题质量尚有提醒，变化仅作库内描述")
    counts = {}
    examples = {}
    start = max(min(months), shift(through, -11))
    timeline_counts = {}
    for r in report["groups"]:
        t = r["topic_no"]
        pair = counts.setdefault(t, [0, 0])
        if start <= r["month"] <= through:
            timeline_counts.setdefault(r["month"], {})[t] = r["count"]
        if prior_first <= r["month"] <= prior_last:
            pair[0] += r["count"]
        if first <= r["month"] <= last:
            pair[1] += r["count"]
            examples.setdefault(t, []).extend(r["representatives"])
    # 连续月份轴保留缺口：无记录不是0篇，图表用缺失标记。
    axis = []
    current_month = today.strftime("%Y-%m")
    while start <= through:
        row = months.get(start)
        observed = row and row["eligible"] > 0
        axis.append(dict(
            label=start, count=row["grouped"] if observed else None,
            population=row["eligible"] if observed else None,
            topic_counts=timeline_counts.get(start, {}) if observed else None,
            partial=start >= current_month,
        ))
        start = shift(start, 1)
    items = []
    for t, (before, now) in counts.items():
        if not now and not before:
            continue
        a = before / eligible[0] if eligible[0] else None
        b = now / eligible[1] if eligible[1] else None
        change = changes(before, now, eligible[0], eligible[1], RISING_MIN_COUNT)
        items.append(
            dict(
                topic_no=t,
                count=now,
                previous_count=before if eligible[0] else None,
                **change,
                representatives=list(dict.fromkeys(examples.get(t, [])))[:3],
            )
        )
    result = dict(
        status="ready",
        period="month",
        month_from=first,
        month_to=last,
        months=int(width),
        previous_from=prior_first,
        previous_to=prior_last,
        input_count=report.get("input_count"),
        eligible_count=eligible[1],
        usable_count=grouped[1],
        previous_eligible_count=eligible[0],
        previous_usable_count=grouped[0],
        current_observed=bool(eligible[1]),
        comparison_allowed=bool(eligible[0] and eligible[1]),
        comparison_mode=comparison_mode,
        comparison_gap_months=number(first) - number(prior_last) - 1,
        comparison_missing_months=[label(x) for x in missing],
        compare_to=compare_to,
        comparison_limited=bool(reasons),
        comparison_reasons=reasons,
        date_coverage=report["date_coverage"],
        unknown_month_count=report["unknown_month_count"],
        excluded_count=report["excluded_count"],
        timeline=axis,
        min_topic_count=RISING_MIN_COUNT,
        selection_complete=report["selection_complete"],
        items=items,
        frozen_at=report["frozen_at"],
        denominator="占比分母为该快照中有可靠月份、通过资料类型规则的全部输入，含未归组论文",
        note="库内已收录论文的活跃与占比变化，不代表全领域覆盖或已验证科研前沿",
    )
    return rank_directions(result, complete_windows=complete_windows and through < today.strftime("%Y-%m"))


class MonthlyHotspots:
    """管理员创建/预览/发布独立统计版；用户只读取已发布且所属主题有效的版本。"""

    def __init__(self, db, user=None):
        self.db = db
        self.user = user
        self.topics = TopicService(db, user)

    def status(self, job_id):
        """仅管理员读取最新任务及已发布指针，报告不含论文正文。"""
        require_admin(self.user)
        self.topics.job(job_id)
        row = self.db.execute(
            "SELECT * FROM monthly_runs WHERE job_id=? ORDER BY created DESC,id DESC LIMIT 1",
            (job_id,),
        ).fetchone()
        published = self.db.execute(
            "SELECT run_id FROM monthly_publications WHERE job_id=?", (job_id,)
        ).fetchone()
        return dict(
            task=(
                {
                    **dict(row),
                    "report": json.loads(row["report"]) if row["report"] else None,
                }
                if row
                else None
            ),
            published_run=published[0] if published else None,
        )

    def control(self, data):
        """网页事务只登记任务或原子发布；重试新建快照，不覆盖旧版。"""
        require_admin(self.user)
        from .data_lifecycle import require_idle

        require_idle(self.db)
        job = self.topics.job(data.get("id"))
        if job["state"] != "published":
            raise ValueError("请先发布系统论文集，再生成月度统计")
        action = data.get("action", "generate")
        if action == "generate":
            token = data.get("request_token")
            if not isinstance(token, str) or not 8 <= len(token) <= 100:
                raise ValueError("缺少有效请求标识")
            prior = self.db.execute(
                "SELECT id,job_id FROM monthly_runs WHERE actor=? AND token=?",
                (self.user["id"], token),
            ).fetchone()
            if prior:
                if prior["job_id"] != job["id"]:
                    raise ValueError("请求标识已用于其他分析")
                return dict(id=prior["id"])
            active = self.db.execute(
                "SELECT id FROM monthly_runs WHERE job_id=? AND state IN ('queued','processing')",
                (job["id"],),
            ).fetchone()
            if active:
                return dict(id=active[0])
            identity = uuid.uuid4().hex
            now = time.time()
            self.db.execute(
                "INSERT INTO monthly_runs(id,job_id,actor,token,state,created,updated) VALUES(?,?,?,?,'queued',?,?)",
                (identity, job["id"], self.user["id"], token, now, now),
            )
            return dict(id=identity)
        if action == "cancel":
            row = self.db.execute(
                "SELECT state FROM monthly_runs WHERE id=? AND job_id=?",
                (data.get("run_id"), job["id"]),
            ).fetchone()
            if not row or row["state"] not in ("queued", "processing", "cancelled"):
                raise ValueError("只能取消排队或运行中的统计")
            self.db.execute(
                "UPDATE monthly_runs SET state='cancelled',updated=? WHERE id=?",
                (time.time(), data["run_id"]),
            )
            return dict(cancelled=True)
        if action != "publish":
            raise ValueError("统计操作无效")
        current = self.db.execute(
            "SELECT run_id FROM monthly_publications WHERE job_id=?", (job["id"],)
        ).fetchone()
        if current and current[0] == data.get("run_id"):
            return dict(published=True, run_id=current[0])
        if data.get("expected_run") != (current[0] if current else None):
            raise ValueError("统计公开版本已变化，请刷新预览")
        run = self.db.execute(
            "SELECT * FROM monthly_runs WHERE id=? AND job_id=? AND state='ready'",
            (data.get("run_id"), job["id"]),
        ).fetchone()
        if not run:
            raise ValueError("统计尚未就绪，请等待或检查任务错误")
        report = json.loads(run["report"])
        report["published_once"] = True
        self.db.execute(
            "UPDATE monthly_runs SET report=? WHERE id=?",
            (json.dumps(report, ensure_ascii=False), run["id"]),
        )
        self.db.execute(
            "INSERT INTO monthly_publications VALUES(?,?) ON CONFLICT(job_id) DO UPDATE SET run_id=excluded.run_id",
            (job["id"], run["id"]),
        )
        return dict(published=True, run_id=run["id"])

    def public_run(self, query):
        series, job = self.topics.public_job(query.get("series"), query.get("release"))
        published = self.db.execute(
            "SELECT run_id FROM monthly_publications WHERE job_id=?", (job["id"],)
        ).fetchone()
        if not published:
            raise AccessError("管理员尚未发布此分析版的月度统计", 404)
        identity = query.get("stats_run") or published[0]
        # 旧统计只有曾公开才可读；预览任务的随机ID不构成公开权限。
        row = self.db.execute(
            "SELECT * FROM monthly_runs WHERE id=? AND job_id=?", (identity, job["id"])
        ).fetchone()
        history = json.loads(row["report"]) if row and row["report"] else {}
        if not row or row["state"] != "ready" or not history.get("published_once"):
            raise AccessError("统计版本未公开", 404)
        return series, job, dict(row), history

    def statistics(self, query):
        """查询时只读取有界月度汇总，不扫描原论文或启动Spark。"""
        series, job, run, report = self.public_run(query)
        if not report["months"]:
            return dict(
                status="needs_dates",
                reason="此统计快照没有可靠月份，可继续查看年度分布",
                items=[],
            )
        default = default_month_window(report["months"])
        through = query.get("month_to") or (default or {}).get("month_to") or report["months"][-1]["month"]
        width = query.get("months", default["months"] if default and not query.get("month_to") else 1)
        result = summarize(report, through, width, compare_to=query.get("compare_to") or None)
        sort = query.get("sort", "activity")
        if sort not in ("activity", "growth"):
            raise ValueError("请选择活跃或升温方向")
        labels = {r["topic_no"]: r for r in self.topics.decorate_topics(job["id"])}
        for item in result["items"]:
            item["topic"] = labels[item["topic_no"]]
            item["representative_papers"] = (
                self.topics.repository.representative_papers(
                    item.pop("representatives")
                )
            )
        if sort == "growth":
            result["items"] = [
                i
                for i in result["items"]
                if i["is_rising"]
            ]
        result["items"].sort(
            key=lambda i: (
                -(i["delta_pp"] if sort == "growth" else i["count"]),
                -i["count"], i["topic_no"],
            )
        )
        result.update(
            series_id=series["id"],
            release=job["id"],
            stats_run=run["id"],
            sort=sort,
            available_months=[r["month"] for r in report["months"]],
        )
        return result

    def selection(self, query, selected=None):
        """收藏范围与阅读范围一致；冻结统计版决定月份，不能误加入整年成员。"""
        self.members(query, 0, 1)  # 复用公开权限、主题和月份范围核验。
        _, job, run, _ = self.public_run(query)
        first, last, _, _ = window(query.get("month_to"), query.get("months", 1))
        sql = "SELECT i.paper_id FROM monthly_inputs i JOIN papers p ON p.paper_id=i.paper_id WHERE i.run_id=? AND i.topic_no=? AND i.excluded=0 AND i.month BETWEEN ? AND ?"
        args = [run["id"], integer(query.get("topic"), "主题编号", 0), first, last]
        if selected is not None:
            sql += " AND i.paper_id IN (SELECT value FROM json_each(?))"
            args.append(json.dumps(selected))
        return [
            r[0]
            for r in self.db.execute(
                sql + " ORDER BY i.month DESC,i.paper_id LIMIT 10001", args
            )
        ]

    def members(self, query, offset=0, limit=20):
        """按冻结统计月和成员精确分页，当前书目仅用于显示；已删除论文不计入可读总数。"""
        series, job, run, report = self.public_run(query)
        first, last, _, _ = window(query.get("month_to"), query.get("months", 1))
        if not report["months"]:
            raise ValueError("此统计版没有可靠月份，请查看年度分布")
        if first < report["months"][0]["month"] or last > report["months"][-1]["month"]:
            raise ValueError("月份超出统计范围")
        topic = integer(query.get("topic"), "主题编号", 0)
        label = self.topics.repository.topic(job["id"], topic)
        if not label:
            raise AccessError("主题不存在", 404)
        offset = integer(offset, "分页位置", 0)
        limit = integer(limit, "每页篇数", 1)
        if limit > 100:
            raise ValueError("每页最多100篇")
        q = query.get("q", "")
        if not isinstance(q, str) or len(q) > 120:
            raise ValueError("题名关键词最多120字")
        sort = query.get("sort", "relevance")
        if sort not in ("relevance", "newest"):
            raise ValueError("请选择有效排序")
        order = (
            "i.month DESC,m.position,i.paper_id"
            if sort == "newest"
            else "m.position,i.paper_id"
        )
        where = (
            " FROM monthly_inputs i JOIN analysis_members m ON m.job_id=? AND m.paper_id=i.paper_id JOIN "
            + effective_view(self.db)
            + " p ON p.paper_id=i.paper_id WHERE i.run_id=? AND i.topic_no=? AND i.excluded=0 AND i.month BETWEEN ? AND ? AND instr(lower(p.title),lower(?))>0"
        )
        args = (job["id"], run["id"], topic, first, last, q)
        total = self.db.execute("SELECT count(*)" + where, args).fetchone()[0]
        items = [
            dict(r)
            for r in self.db.execute(
                "SELECT p.*,i.month AS analysis_month,m.distance,m.position"
                + where
                + " ORDER BY "
                + order
                + " LIMIT ? OFFSET ?",
                (*args, limit, offset),
            )
        ]
        return dict(
            series=series,
            job=job_summary(job),
            topic_no=topic,
            topic=dict(label=label["label"], summary=label["summary"], keywords=json.loads(label["keywords"])),
            year_from=int(first[:4]),
            year_to=int(last[:4]),
            month_from=first,
            month_to=last,
            stats_run=run["id"],
            months=int(query.get("months", 1)),
            total=total,
            items=items,
            offset=offset,
            limit=limit,
        )
