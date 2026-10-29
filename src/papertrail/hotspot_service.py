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
        series, job = self.topics.public_job(query.get("series"), query.get("release"))
        report = json.loads(job["report"] or "{}")
        params = json.loads(job["params"])
        manifest = json.loads(job["manifest"] or "{}")
        annual = report.get("annual")
        latest = max(r["year"] for r in annual["years"]) if annual else params["year_to"]
        first = integer(query.get("year_from", latest), "开始年份", 1900)
        last = integer(query.get("year_to", latest), "结束年份", 1900)
        sort = query.get("sort", "activity")
        if sort not in ("activity", "growth"):
            raise ValueError("请选择按论文量或占比变化排序")
        result = summarize(report, manifest, params, first, last,
                           current_year=date.today().year, quality=review_flags(report))
        labels = {t["topic_no"]: t for t in self.topics.decorate_topics(job["id"])}
        for item in result["items"]:
            item["topic"] = labels[item["topic_no"]]
        if sort == "growth":
            # 不可比较项在可比较项之后，不把None伪装成0或制造无限增长。
            result["items"].sort(key=lambda t: (t["delta_pp"] is None, -(t["delta_pp"] or 0), -t["count"], t["topic_no"]))
        else:
            result["items"].sort(key=lambda t: (-t["count"], t["topic_no"]))
        result.update(series_id=series["id"], release=job["id"], input_sha=job["input_sha"],
                      frozen_at=manifest.get("frozen_at"), sort=sort,
                      note="库内主题活跃度，不代表全领域覆盖或当前科研前沿；覆盖依据为管理员声明")
        return result
