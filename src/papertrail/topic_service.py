"""主题分析用例：管理员生成/核对/发布，普通用户读取发布结果及原子加入个人集合。"""

import hashlib
import json
import re
import time
import uuid
from datetime import date
from .auth import require_admin, AccessError
from .collection_service import CollectionService, CollectionConflict, text, integer
from .data_lifecycle import require_idle
from .topic_repository import TopicRepository
from .topic_quality import review_flags
from .topic_selection import (
    AUTO_K, MIN_K, MAX_K, SAMPLE_MINIMUM, SAMPLE_MAXIMUM, SAMPLE_RATE_PERCENT,
    SELECTION_METHOD,
)

from .topic_model import ALGORITHM, PHRASE_ALGORITHM, TOPIC_ALGORITHMS
from .topic_classification import CLASSIFICATION_ALGORITHM, CLASS_LABELS, classifier_available, classifier_runtime
from .topic_semantic import SEMANTIC_ALGORITHM, semantic_available, semantic_runtime


def digest(value):
    """固定参数与请求意图采用规范JSON指纹，不使用不稳定的Python hash。"""
    return hashlib.sha256(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


def job_summary(row):
    """目录只返回小报告，不载入输入书目、模型向量或全部成员。"""
    if not row:
        return None
    return {
        **{
            k: row.get(k)
            for k in (
                "id",
                "series_id",
                "series_name",
                "state",
                "attempt",
                "created",
                "updated",
                "message",
                "error",
                "input_sha",
            )
        },
        "current_publication": bool(row.get("current_publication")),
        "params": json.loads(row["params"]),
        "manifest": json.loads(row["manifest"]) if row.get("manifest") else None,
        "report": json.loads(row["report"]) if row.get("report") else None,
        "quality": review_flags(
            json.loads(row["report"]) if row.get("report") else None
        ),
    }


class TopicService:
    """使用调用方事务，任务创建与发布不执行文件、Spark或网络副作用。"""

    def __init__(self, db, user=None):
        self.db = db
        self.user = user
        self.repository = TopicRepository(db)

    def job(self, identity):
        """任务ID限定为本地UUID，未找到统一404。"""
        if not isinstance(identity, str) or not re.fullmatch("[a-f0-9]{32}", identity):
            raise AccessError("分析任务不存在", 404)
        row = self.repository.job(identity)
        if not row:
            raise AccessError("分析任务不存在", 404)
        return row

    def request(self, data, action, intent):
        """写入先鉴权再查回执，同token不能改意图，失败可用同请求安全重试。"""
        if not self.user:
            raise AccessError()
        token = data.get("request_token")
        if not isinstance(token, str) or not re.fullmatch(
            "[A-Za-z0-9_-]{8,100}", token
        ):
            raise ValueError("请求标识无效，请刷新后重试")
        key = digest(dict(action=action, intent=intent))
        old = self.repository.replay(self.user["id"], token)
        if old:
            if old["intent_hash"] != key:
                raise CollectionConflict("此请求已用于其他操作，请刷新后重新确认")
            return token, key, json.loads(old["result"])
        return token, key, None

    def finish(self, token, key, value):
        """与业务结果一起持久化幂等回执，调用方负责提交。"""
        return self.repository.remember(self.user["id"], token, key, value)

    def settings(self):
        """管理员读取现有年份、来源分类及系统集合系列。"""
        require_admin(self.user)
        available = semantic_available()
        return {
            **self.repository.settings(),
            "semantic_topics_available": available,
            "fixed_topics_available": classifier_available(),
            "group_sample": dict(
                minimum=SAMPLE_MINIMUM, maximum=SAMPLE_MAXIMUM,
                rate_percent=SAMPLE_RATE_PERCENT,
            ),
        }

    def history(self, offset=0, limit=20):
        """管理员分页查看分析目录与全局运行标记。"""
        require_admin(self.user)
        offset = integer(offset, "分页位置", 0)
        limit = integer(limit, "每页任务", 1)
        if limit > 100:
            raise ValueError("每页最多100项")
        rows, total, running = self.repository.history(offset, limit)
        return dict(
            items=[job_summary(row) for row in rows],
            total=total,
            has_running=running,
            offset=offset,
            limit=limit,
        )

    def detail(self, identity):
        """管理员读取固定分析报告、主题及受控归档位置。"""
        require_admin(self.user)
        row = self.job(identity)
        series = self.repository.series(row["series_id"])
        return dict(
            job=job_summary(row),
            series=series,
            topics=self.decorate_topics(row["id"]),
            storage=dict(local=row["local_root"], hdfs=row["hdfs_root"]),
        )

    def parameters(self, data):
        """明确整年范围、稳定抽样与聚类数；默认最新年份，空库不能伪造分析。"""
        latest = self.repository.latest_year()
        if latest is None:
            raise ValueError("本库还没有有效年份的论文，请先收录数据")
        first = integer(data.get("year_from", latest), "开始年份", 1900)
        last = integer(data.get("year_to", latest), "结束年份", 1900)
        if first > last or last > date.today().year:
            raise ValueError("请选择有效且不晚于今年的起止年份")
        size = integer(data.get("sample_size", 300), "分析篇数", 0)
        algorithm = data.get("algorithm", ALGORITHM)
        if algorithm not in TOPIC_ALGORITHMS:
            raise ValueError("请选择支持的主题算法")
        raw_k = data.get("k", 6)
        if algorithm == CLASSIFICATION_ALGORITHM:
            classifier_runtime()
            k = len(CLASS_LABELS)
        else:
            k = AUTO_K if raw_k == AUTO_K else integer(raw_k, "分组数", MIN_K)
        if size not in (0, 300, 1000):
            raise ValueError("请选择300篇、1000篇或全量")
        if k != AUTO_K and k > MAX_K:
            raise ValueError(f"手动分组数为{MIN_K}至{MAX_K}")
        topic = text(data.get("source_topic", ""), "来源主题", 300)
        if algorithm == SEMANTIC_ALGORITHM:
            semantic_runtime()
        return dict(
            year_from=first,
            year_to=last,
            sample_size=size,
            k=k,
            source_topic=topic,
            algorithm=algorithm,
            seed=39,
            text_rule="topic-text-v1",
            **({"k_selection_method": SELECTION_METHOD} if k == AUTO_K else {}),
        )

    def create(self, data):
        """管理员创建新分析版，已有系列的公开版本保持到再次确认发布。"""
        require_admin(self.user)
        require_idle(self.db)
        params = self.parameters(data)
        name = text(data.get("name", "主题论文集"), "系列名称", 100, True)
        # The server's sampling revision is not part of the user's request.
        # Keep replay hashes compatible when the default sampling policy changes.
        intent_params = {key: value for key, value in params.items() if key != "k_selection_method"}
        intent = dict(series_id=data.get("series_id"), name=name, params=intent_params)
        token, key, prior = self.request(data, "generate", intent)
        if prior is not None:
            return prior
        identity = data.get("series_id")
        if identity and (
            not isinstance(identity, str) or not re.fullmatch("[a-f0-9]{32}", identity)
        ):
            raise AccessError("系统论文集系列不存在", 404)
        series = self.repository.series(identity) if identity else None
        if identity and not series:
            raise AccessError("系统论文集系列不存在", 404)
        now = time.time()
        if series:
            if self.repository.active_job(identity):
                raise ValueError("此系列已有分析任务，请先查看或取消它")
        else:
            identity = uuid.uuid4().hex
            self.repository.create_series(identity, name, uuid.uuid4().hex, now)
        job = uuid.uuid4().hex
        self.repository.create_job(job, identity, self.user["id"], params, now)
        return self.finish(token, key, dict(created=True, id=job, series_id=identity))

    def control(self, data):
        """管理员显式取消或重试；重试复用已冻结输入。"""
        require_admin(self.user)
        require_idle(self.db)
        row = self.job(data.get("id"))
        action = data.get("action")
        if action not in ("cancel", "retry"):
            raise ValueError("未知分析操作")
        token, key, prior = self.request(
            data, "control", dict(id=row["id"], action=action)
        )
        if prior is not None:
            return prior
        if action == "cancel":
            if row["state"] not in (
                "queued",
                "preparing",
                "processing",
                "failed",
                "cancelled",
            ):
                raise ValueError("只能取消未发布的运行任务")
            state = "cancelled"
            message = "管理员已取消；不会发布部分结果"
        else:
            if row["state"] not in ("failed", "cancelled"):
                raise ValueError("只能重试失败或已取消的任务")
            state = "queued"
            message = "排队重试固定输入；如要纳入新论文请重新生成"
        self.repository.control(row["id"], state, message, time.time())
        return self.finish(token, key, dict(saved=True, id=row["id"], state=state))

    def publish(self, data):
        """核对发布修订后原子替换公开指针，已发布主题名称不可改写。"""
        require_admin(self.user)
        require_idle(self.db)
        row = self.job(data.get("id"))
        expected = integer(data.get("expected_revision"), "发布修订", 0)
        action = data.get("action", "publish")
        if action not in ("publish", "withdraw"):
            raise ValueError("未知发布操作")
        token, key, prior = self.request(
            data,
            "publish",
            dict(
                id=row["id"],
                action=action,
                expected=expected,
                labels=data.get("labels"),
                review_note=data.get("review_note"),
                coverage_review=data.get("coverage_review"),
            ),
        )
        if prior is not None:
            return prior
        series = self.repository.series(row["series_id"])
        if expected != series["revision"]:
            raise CollectionConflict("公开版本已变化，请刷新预览后再确认")
        if action == "publish":
            if row["state"] not in ("ready", "published"):
                raise ValueError("只有分析完成且未失效的结果可以发布")
            report = json.loads(row["report"] or "{}")
            if report.get("input_sha") != row[
                "input_sha"
            ] or not self.repository.topics(row["id"]):
                raise ValueError("缺少已校验的完整分析结果")
            if self.repository.input_missing(row["id"]):
                raise ValueError("部分输入论文已删除，请重新生成")
            flags = review_flags(report)
            note = text(
                data.get("review_note", report.get("review_note", "")),
                "人工核对说明",
                1000,
            )
            if flags["requires_review"] and len(note) < 10:
                raise ValueError(
                    "此结果需要额外核对，请填写至少10字的人工核对说明后发布"
                )
            if row["state"] == "ready":
                from .hotspot_statistics import coverage_review

                report["coverage_review"] = coverage_review(data.get("coverage_review"))
                report["review_policy"] = flags
                report["review_note"] = note
            elif data.get("coverage_review") is not None:
                raise ValueError("已发布版的覆盖声明不可改写，请生成新版")
            labels = data.get("labels")
            if labels is not None:
                if row["state"] != "ready" or not isinstance(labels, dict):
                    raise ValueError("仅首次发布时可核对命名，已发布版本不可改写")
                known = {str(t["topic_no"]) for t in self.repository.topics(row["id"])}
                if set(labels) != known:
                    raise ValueError("主题命名与预览不一致，请重新读取")
                checked = {n: text(v, "主题名称", 100, True) for n, v in labels.items()}
                report["reviewed_labels"] = checked
            self.repository.publish(
                row,
                self.user["id"],
                checked if labels is not None else None,
                report,
                time.time(),
            )
        else:
            self.repository.withdraw(series["id"])
        return self.finish(
            token, key, dict(saved=True, series_id=series["id"], revision=expected + 1)
        )

    def decorate_topics(self, job_id):
        """仅解析至多30组的摘要，代表书目按当前有效值显示，不在首页装载全部成员。"""
        result = []
        for t in self.repository.topics(job_id):
            ids = json.loads(t["representatives"])
            result.append(
                {
                    **{
                        k: t[k] for k in ("job_id", "topic_no", "label", "member_count", "summary", "original_label")
                    },
                    "keywords": json.loads(t["keywords"]),
                    "representatives": ids,
                    "representative_papers": self.repository.representative_papers(ids),
                }
            )
        return result

    def public_job(self, series_id, release=None):
        """只有存在当前发布入口的系列可公开访问；旧发布版可作为选取时的固定依据。"""
        if not isinstance(series_id, str) or not re.fullmatch(
            "[a-f0-9]{32}", series_id
        ):
            raise AccessError("系统论文集不存在", 404)
        series = self.repository.series(series_id)
        if not series or not series["published_job"]:
            raise AccessError("系统论文集尚未发布或已撤下", 404)
        row = self.job(release or series["published_job"])
        if row["series_id"] != series_id or row["state"] != "published":
            raise AccessError("此分析版本未公开", 404)
        return series, row

    def catalog(self, context=None):
        """List current collections and an optional still-public historical hotspot context."""
        from .hotspot_policy import default_month_window, default_publication

        def entry(series, job, stats_run=None):
            summary = job_summary(job)
            if stats_run:
                row = self.db.execute(
                    "SELECT id,report FROM monthly_runs WHERE id=? AND job_id=? AND state='ready'",
                    (stats_run, job["id"]),
                ).fetchone()
            else:
                row = self.db.execute(
                    "SELECT r.id,r.report FROM monthly_publications p JOIN monthly_runs r "
                    "ON r.id=p.run_id AND r.state='ready' WHERE p.job_id=?", (job["id"],)
                ).fetchone()
            if row:
                monthly = json.loads(row["report"])
                if monthly.get("published_once"):
                    months = monthly["months"]
                    summary["monthly"] = dict(
                        run_id=row["id"], months=[month["month"] for month in months],
                        default_window=default_month_window(months),
                    )
            return dict(series=series, job=summary, topics=self.decorate_topics(job["id"]))

        items = [entry(*self.public_job(identity)) for identity in self.repository.published_series()]
        source = default_publication(self.db)
        # Include an explicit historical context only if it is still publicly readable.
        # The base collection directory continues to list current versions only.
        extra = None
        override = context or source
        if override:
            try:
                series, job = self.public_job(override.get("series"), override.get("release"))
            except AccessError:
                pass
            else:
                requested = override.get("stats_run")
                extra = next((
                    item for item in items if item["job"]["id"] == job["id"]
                    and (not requested or item["job"].get("monthly", {}).get("run_id") == requested)
                ), None) or entry(series, job, requested)
                if requested and extra["job"].get("monthly", {}).get("run_id") != requested:
                    extra = None
        return dict(items=items, default_hotspot=source, hotspot_context=extra,
                    note="主题归纳结果，不是热点排名；发布时间不等于论文发表时间")

    @staticmethod
    def member_window(job, filters):
        """Return the displayed interval and the predicate required to enforce it."""
        params = json.loads(job["params"])
        first, last = params["year_from"], params["year_to"]
        if filters.get("year_from") is None and filters.get("year_to") is None:
            return (first, last), None
        start = integer(filters.get("year_from"), "开始年份", first)
        end = integer(filters.get("year_to"), "结束年份", start)
        if end > last:
            raise ValueError("请选择分析版本覆盖范围内的起止年份")
        if (start, end) == (first, last):
            return (start, end), None
        if not json.loads(job["manifest"] or "{}").get("frozen_member_years"):
            raise ValueError(
                "此旧版未登记成员冻结年份，请查看完整主题或请管理员生成新版"
            )
        return (start, end), (start, end)

    def members(
        self, series_id, release, topic, offset=0, limit=20, admin=False, filters=None
    ):
        """公开成员按固定发布版分页；未发布版仅管理员可查看。"""
        if not admin and filters and filters.get("stats_run"):
            from .monthly_hotspots import MonthlyHotspots
            return MonthlyHotspots(self.db,self.user).members({**filters,"series":series_id,"release":release,"topic":topic},offset,limit)
        if admin:
            require_admin(self.user)
            job = self.job(release)
            if job["series_id"] != series_id:
                raise AccessError("分析版本不属于此系列", 404)
            series = self.repository.series(series_id)
        else:
            series, job = self.public_job(series_id, release)
        topic = integer(topic, "主题编号", 0)
        offset = integer(offset, "分页位置", 0)
        limit = integer(limit, "每页篇数", 1)
        if limit > 100:
            raise ValueError("每页最多100篇")
        topic_info = self.repository.topic(job["id"], topic)
        if topic_info is None:
            raise AccessError("主题不存在", 404)
        filters = filters or {}
        interval, window = self.member_window(job, filters)
        query = text(filters.get("q", ""), "题名关键词", 120)
        sort = filters.get("sort", "relevance")
        if sort not in ("relevance", "newest"):
            raise ValueError("请选择有效排序")
        single_year = interval[0] == interval[1]
        total, items = self.repository.members(
            job["id"],
            topic,
            offset,
            limit,
            window=window,
            query=query,
            sort="relevance" if single_year else sort,
        )
        if single_year:
            # The release bounds establish the frozen year even for old projections.
            for item in items:
                item["analysis_year"] = interval[0]
        return dict(
            series=series,
            job=job_summary(job),
            total=total,
            items=items,
            offset=offset,
            limit=limit,
            topic_no=topic,
            topic=dict(
                label=topic_info["label"], summary=topic_info["summary"], keywords=json.loads(topic_info["keywords"])
            ),
            year_from=interval[0],
            year_to=interval[1],
        )

    def adopt(self, data):
        """将固定分析成员一次加入本人现有分支；重复不改备注，整次事务保护失败与重试。"""
        if not self.user:
            raise AccessError()
        require_idle(self.db)
        collections = CollectionService(self.db, self.user)
        fresh = data.get("new_collection")
        if fresh is not None and (
            not isinstance(fresh, dict) or data.get("collection_id") is not None
        ):
            raise ValueError("请选择已有论文集或填写新论文集")
        target = collections.owned(data.get("collection_id")) if fresh is None else None
        intent = {
            k: data.get(k)
            for k in (
                "collection_id",
                "new_collection",
                "series_id",
                "release",
                "topic_no",
                "paper_ids",
                "expected_revision",
                "expected_branch_id",
                "expected_branch_generation",
            )
        }
        intent.update({k: data[k] for k in ("year_from", "year_to","stats_run","month_to","months") if k in data})
        token, key, prior = self.request(data, "adopt", intent)
        if prior is not None:
            return prior
        series, job = self.public_job(data.get("series_id"), data.get("release"))
        topic = integer(data.get("topic_no"), "主题编号", 0)
        interval, window = self.member_window(job, data)
        if fresh is not None:
            target = collections.create(
                dict(
                    name=fresh.get("name"),
                    question=fresh.get("question", ""),
                    scope=fresh.get("scope", ""),
                    origin="系统主题 "
                    + series["name"]
                    + "；分析版 "
                    + job["id"]
                    + "；主题 "
                    + str(topic)
                    + f"；年份 {interval[0]}–{interval[1]}"
                    + (f"；月度统计版 {data['stats_run']}；截止 {data.get('month_to')}；窗口 {data.get('months',1)}个月" if data.get("stats_run") else ""),
                )
            )["collection"]
        else:
            if (
                data.get("expected_branch_id") != target["active_branch_id"]
                or data.get("expected_branch_generation") != target["branch_generation"]
            ):
                raise CollectionConflict("目标研究分支已切换，请刷新后再加入")
            collections.check_revision(target, data.get("expected_revision"))
        selected = data.get("paper_ids")
        if selected is not None and (
            not isinstance(selected, list)
            or not 1 <= len(selected) <= 500
            or any(not isinstance(p, str) for p in selected)
        ):
            raise ValueError("请选择1至500篇，或明确加入整组")
        if data.get('stats_run'):
            from .monthly_hotspots import MonthlyHotspots
            ids=MonthlyHotspots(self.db,self.user).selection({**data,'series':series['id'],'topic':topic},None if selected is None else sorted(set(selected)))
        else:
            ids = self.repository.adoption_members(
                job["id"],
                topic,
                None if selected is None else sorted(set(selected)),
                window,
            )
        if selected is not None and set(ids) != set(selected):
            raise ValueError("所选论文不属于这个分析版本的主题和时间范围")
        if not ids or len(ids) > 10000:
            raise ValueError("整组为空或超过10000篇，请分批选择加入")
        missing, existing = self.repository.adoption_counts(target["id"], ids)
        if missing:
            raise ValueError("部分论文已移除，请刷新系统论文集")
        if target["paper_count"] + len(ids) - existing > 10000:
            raise ValueError("加入后超过单集合10000篇，请拆分研究问题")
        self.repository.adopt(target["id"], ids, collections.now())
        return self.finish(
            token,
            key,
            dict(
                saved=True,
                added=len(ids) - existing,
                already_present=existing,
                collection=collections.owned(target["id"]),
                release=job["id"],
            ),
        )
