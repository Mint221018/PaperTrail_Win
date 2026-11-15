"""公开热点查询：只读取管理员发布的冻结汇总，不启动Spark或扫描论文正文。"""

import json
from datetime import date
from .collection_service import integer
from .topic_service import TopicService
from .topic_quality import review_flags
from .hotspot_statistics import summarize


class HotspotService:
    """按同一分析版选年度窗口，公开/撤下权限沿用系统论文集。"""

    def __init__(self, db, user=None):
        self.topics = TopicService(db, user)

    def statistics(self, query):
        """返回至多30组的统计，合法排序为论文量或可比占比变化，未知版本返回404。"""
        if not query.get("series"):
            from .hotspot_policy import default_publication

            source = default_publication(self.topics.db)
            if not source:
                return dict(status="needs_regeneration", reason="暂无默认热点统计", items=[])
            # Scope-free requests use exactly the publication used by paper labels.
            query = {**query, **source}
        if query.get("period") == "month":
            from .monthly_hotspots import MonthlyHotspots

            return MonthlyHotspots(self.topics.db, self.topics.user).statistics(query)
        series, job = self.topics.public_job(query.get("series"), query.get("release"))
        report = json.loads(job["report"] or "{}")
        params = json.loads(job["params"])
        manifest = json.loads(job["manifest"] or "{}")
        annual = report.get("annual")
        latest = (
            max(r["year"] for r in annual["years"]) if annual else params["year_to"]
        )
        first = integer(query.get("year_from", latest), "开始年份", 1900)
        last = integer(query.get("year_to", latest), "结束年份", 1900)
        sort = query.get("sort", "activity")
        if sort not in ("activity", "growth"):
            raise ValueError("请选择按论文量或占比变化排序")
        current_year = date.today().year
        result = summarize(
            report,
            manifest,
            params,
            first,
            last,
            current_year=current_year,
            quality=review_flags(report),
            compare_to=(
                integer(query["compare_to"], "比较年份", 1900)
                if query.get("compare_to")
                else None
            ),
        )
        labels = {t["topic_no"]: t for t in self.topics.decorate_topics(job["id"])}
        examples = {}
        for group in sorted(
            (annual or {}).get("groups", []), key=lambda group: -group["year"]
        ):
            if first <= group["year"] <= last:
                papers = examples.setdefault(group["topic_no"], [])
                papers.extend(
                    group.get("representatives", [])[: max(0, 2 - len(papers))]
                )
        books = {
            p["paper_id"]: p
            for p in self.topics.repository.representative_papers(
                [paper for papers in examples.values() for paper in papers]
            )
        }
        for item in result["items"]:
            n = item["topic_no"]
            item["topic"] = labels[n]
            if examples.get(n):
                item["representative_papers"] = [
                    books[p] for p in examples[n] if p in books
                ]
        if sort == "growth":
            result["items"] = sorted(
                (item for item in result["items"] if item.get("is_rising")),
                key=lambda item: (-item["delta_pp"], -item["count"], item["topic_no"]),
            )
        else:
            result["items"].sort(key=lambda t: (-t["count"], t["topic_no"]))
        if annual:
            known = {r["year"]: r for r in annual["years"]}
            start = max(min(known), last - 11)
            timeline_counts = {}
            for group in annual["groups"]:
                year = group["year"]
                if start <= year <= last:
                    timeline_counts.setdefault(year, {})[group["topic_no"]] = group["count"]
            result["timeline"] = []
            for year in range(start, last + 1):
                row = known.get(year)
                observed = row and row["input_count"] > 0
                result["timeline"].append(dict(
                    label=str(year), count=row["usable_count"] if observed else None,
                    population=row["usable_count"] if observed else None,
                    topic_counts=timeline_counts.get(year, {}) if observed else None,
                    partial=year >= current_year,
                ))
        result.update(
            series_id=series["id"],
            release=job["id"],
            input_sha=job["input_sha"],
            frozen_at=manifest.get("frozen_at"),
            sort=sort,
            note="库内主题活跃度，不代表全领域覆盖或当前科研前沿；覆盖依据为管理员声明",
        )
        return result
