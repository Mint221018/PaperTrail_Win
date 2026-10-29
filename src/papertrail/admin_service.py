"""管理员应用服务：HTTP只分派白名单操作，业务规则由仓储和工作器负责。"""

import json

from . import admin_store as repository, enrichment_store
from .auth import require_admin, AccessError, current_user, create_account
from .source_budget import quota_view, budget_row
from . import credentials


def feedback_rows(db, user, admin=False):
    """返回当前用户或管理审核列表，不泄漏其他用户私有资料。"""
    where = "" if admin else " WHERE f.user_id=?"
    rows = db.execute(
        "SELECT f.*,p.title,a.username FROM data_feedback f JOIN papers p ON p.paper_id=f.paper_id JOIN accounts a ON a.id=f.user_id"
        + where
        + " ORDER BY f.created DESC LIMIT 100",
        () if admin else (user["id"],),
    ).fetchall()
    return {"items": [dict(r) for r in rows]}


def configuration(db, user=None, *, expanded=True):
    """页面所需的轻量计划、真实任务状态和选择项；不遍历论文或解析整页来源响应。"""
    from .admin_runs import preferences
    from .admin_history import page as history_page
    from .library_setup import baseline_ready

    plans = []
    for row in db.execute("SELECT * FROM sync_plans"):
        plan = dict(row)
        plan.update(group_name=repository.GROUPS[plan["group_id"]],
                    sources=json.loads(plan.pop("sources_json")))
        plan["baseline_ready"] = baseline_ready(plan)
        plans.append(plan)
    jobs = [dict(row) for row in db.execute(
        "SELECT id,state,fetched,published,day,window_end,window_expected AS day_total FROM sync_jobs "
        "WHERE NOT EXISTS(SELECT 1 FROM deleted_tasks d WHERE d.kind='sync' AND d.task_id=sync_jobs.id) "
        "ORDER BY id DESC LIMIT 20"
    )]
    active = history_page(db, {"state": ["active"], "limit": ["5"]})
    data = {
        "plans": plans, "jobs": jobs, "active_tasks": active,
        # 分析不属于收录/补全任务，单独计数，避免概览误报“无任务”。
        "topic_tasks": {row[0]: row[1] for row in db.execute(
            "SELECT state,count(*) FROM analysis_jobs "
            "WHERE state IN ('queued','preparing','processing','ready') GROUP BY state"
        )},
        "has_running": active.get("has_running", False),
        "preferences": preferences(db, user["id"]) if user else [],
        "paper_count": db.execute("SELECT count(*) FROM papers").fetchone()[0],
        "pending_feedback": db.execute(
            "SELECT count(*) FROM data_feedback WHERE state IN ('pending','verify')"
        ).fetchone()[0],
        "groups": repository.GROUPS, "yesterday": repository.yesterday(),
        "service_note": "后台随本地服务运行；任务状态实时读取，覆盖率由后台单独统计",
    }
    if expanded:
        from . import discovery
        data["dblp_snapshots"] = discovery.snapshots()
        data["discovery_jobs"] = [dict(r) for r in db.execute(
            "SELECT * FROM discovery_jobs ORDER BY id DESC LIMIT 30"
        )]
    return data


def source_settings(db, user=None):
    """额度按当前用户实时读取；共享缓存只保存公共统计，不缓存凭据。"""
    from .dashboard_statistics import statistics

    data = configuration(db, user)
    snapshot = statistics(db)
    value = snapshot["value"] or {}
    ready = snapshot["value"] is not None
    assets = value.get("assets", {})
    live_publications = value.get("publications", {})
    database = db.execute("PRAGMA database_list").fetchone()[2]
    credential = credentials.resolve(database, user["id"] if user else None)
    budget = quota_view(budget_row(db, credential, create=False), credential=credential)
    library = db.execute("SELECT value FROM metadata WHERE key='library_report'").fetchone()
    report = json.loads(library[0]) if library else {}
    from .runtime import project_root
    snapshots = sorted(
        (project_root() / "data/raw/dblp").glob("*/manifest.json"),
        key=lambda path: path.stat().st_mtime, reverse=True
    )
    dblp = {}
    if snapshots:
        record = json.loads(snapshots[0].read_text())
        dblp = {"snapshot": record.get("batch_id"), "observed": record.get("finished_at"),
                "status": record.get("status"), "bytes": record.get("identity", {}).get("bytes")}
    sources = [
        {
            "name": "Crossref",
            "mode": "已接入精确DOI出版登记与原始引文补全",
            "interactive": True,
        },
        {
            "name": "OpenAlex",
            "mode": "历史分区建库、每日元数据更新与参考文献书目补全已接通",
            "interactive": True,
            "budget": budget,
        },
        {
            "name": "arXiv",
            "mode": "已接入逐篇下载与断点恢复；只下载可确认身份的arXiv文件",
            "interactive": True,
            "report": {
                "downloaded_arxiv": (assets.get("complete", 0) if ready else None),
                "not_collected": (value["coverage"]["papers"] - sum(assets.values())) if ready else None,
                "unavailable": (assets.get("unavailable", 0) if ready else None),
                "failed_batches": (assets.get("failed", 0) if ready else None),
            },
        },
        {
            "name": "DBLP",
            "mode": "已接入独立关键词检索批次；批量快照命令继续保留",
            "interactive": True,
            "snapshot": dblp,
        },
        {
            "name": "DataCite",
            "mode": "已有书目核对命令；网页独立任务待接入",
            "interactive": False,
            "report": report.get("registry", {}),
        },
        {
            "name": "公开正式版",
            "mode": "已接入公开正式版获取；受来源开放和访问权限限制",
            "interactive": True,
            "report": {
                "downloaded_published": (live_publications.get("complete", 0) if ready else None),
                "unavailable": (live_publications.get("unavailable", 0) if ready else None),
                "needs_review": (live_publications.get("needs_review", 0) if ready else None),
                "no_open_pdf": (live_publications.get("no_open_pdf", 0) if ready else None),
            },
        },
    ]
    data.update(sources=sources, statistics=snapshot, enrichment={
        "coverage": value.get("coverage"), "jobs": [],
        "source_status": [dict(row) for row in db.execute("SELECT * FROM source_access ORDER BY source")],
        "metrics": value.get("metrics", []),
    })
    return data


def overview(db, user=None):
    """兼容旧概览URL；完整统计已经从HTTP关键路径移到只读后台缓存。"""
    return source_settings(db, user)


def get(db, user, path, query):
    """处理管理读操作，所有后台路径先校验管理员。"""
    if path == "/api/feedback":
        return feedback_rows(db, user)
    require_admin(user)
    if path.startswith("/api/admin/topics/"):
        from .topic_api import admin_get

        return admin_get(db,user,path,query)
    if path == "/api/admin/data":
        from .data_lifecycle import overview as data_overview

        return data_overview(db, query)
    if path == "/api/admin/data-detail":
        from .data_lifecycle import detail

        return detail(
            db,
            query.get("id", [""])[0],
            query.get("offset", ["0"])[0],
            query.get("limit", ["50"])[0],
            query.get("retained_offset", ["0"])[0],
        )
    if path == "/api/admin/task-delete-preview":
        from .task_management import preview

        return preview(db, query.get("key", [""])[0])
    if path == "/api/admin/data-papers":
        from .search import PaperSearchService

        return PaperSearchService().search(
            db, {k: v[0] for k, v in query.items()}, include_facets=False
        )
    if path == "/api/admin/sync-batches":
        from .sync_batches import history

        return history(
            db,
            query.get("job", ["0"])[0],
            query.get("offset", ["0"])[0],
            query.get("limit", ["25"])[0],
        )
    if path == "/api/admin/screening-audit":
        from .screening_audit import audit_cached

        database = db.execute("PRAGMA database_list").fetchone()[2]
        return audit_cached(
            database,
            int(query.get("job", ["0"])[0]),
            min(80, int(query.get("limit", ["80"])[0])),
        )
    if path == "/api/admin/history":
        from .admin_history import page

        return page(db, query)
    if path == "/api/admin/history-detail":
        from .admin_history import detail

        return detail(db, query.get("key", [""])[0])
    if path == "/api/admin/summary":
        return configuration(db, user, expanded=False)
    if path == "/api/admin/configuration":
        return configuration(db, user)
    if path == "/api/admin/sources":
        return source_settings(db, user)
    if path == "/api/admin/statistics":
        from .dashboard_statistics import statistics
        return statistics(db)
    if path == "/api/admin/overview":
        return overview(db, user)
    if path == "/api/admin/enrichment-job":
        return enrichment_store.detail(
            db,
            int(query.get("id", ["0"])[0]),
            query.get("offset", [0])[0],
            query.get("limit", [3000])[0],
        )
    if path == "/api/admin/feedback":
        return feedback_rows(db, user, True)
    if path == "/api/admin/job":
        job_id = int(query.get("id", ["0"])[0])
        job = db.execute("SELECT * FROM sync_jobs WHERE id=?", (job_id,)).fetchone()
        if not job:
            raise ValueError("任务不存在")
        return {
            "job": dict(job),
            "events": [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM sync_events WHERE job_id=? ORDER BY id DESC LIMIT 100",
                    (job_id,),
                )
            ],
        }
    if path == "/api/admin/review-detail":
        identity = int(query.get("id", ["0"])[0])
        feedback = db.execute(
            "SELECT * FROM data_feedback WHERE id=?", (identity,)
        ).fetchone()
        if not feedback:
            raise ValueError("反馈不存在")
        paper = dict(
            db.execute(
                "SELECT * FROM papers WHERE paper_id=?", (feedback["paper_id"],)
            ).fetchone()
        )
        return {
            "feedback": dict(feedback),
            "original": paper,
            "effective": repository.effective_paper(db, paper),
            "reviews": [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM feedback_reviews WHERE feedback_id=? ORDER BY id DESC",
                    (identity,),
                )
            ],
            "history": [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM correction_history WHERE paper_id=? ORDER BY id DESC",
                    (paper["paper_id"],),
                )
            ],
        }
    raise ValueError("未知管理接口")


def post(db, user, path, data):
    """分派受控管理写操作，事务及身份由HTTP边界建立。"""
    if path == "/api/feedback":
        from .data_lifecycle import require_idle

        require_idle(db)
        return repository.feedback(db, user, data)
    require_admin(user)
    from . import data_lifecycle

    if path.startswith("/api/admin/topics/"):
        from .topic_api import admin_post

        return admin_post(db,user,path,data)
    if path == "/api/admin/data-preview":
        return data_lifecycle.create_preview(db, user["id"], data)
    if path == "/api/admin/data-action":
        return data_lifecycle.request_action(
            db,
            user["id"],
            data.get("id"),
            data.get("action"),
            data.get("confirmation", ""),
        )
    if path == "/api/admin/task-delete":
        from .task_management import request_delete

        if not data.get("preview_hash"):
            raise ValueError("请先查看任务删除预览")
        return request_delete(
            db,
            user["id"],
            data.get("key", ""),
            data.get("confirmation", ""),
            data["preview_hash"],
        )
    data_lifecycle.require_idle(db)
    if path == "/api/admin/establish":
        from .library_setup import establish

        return establish(db, user["id"], data)
    if path == "/api/admin/backfill":
        if not data.get("start") or not data.get("end"):
            raise ValueError("请明确选择历史日期")
        existing = db.execute(
            "SELECT id FROM sync_jobs WHERE plan_id=? AND state NOT IN ('complete','cancelled')",
            (int(data["plan_id"]),),
        ).fetchone()
        job = repository.enqueue(
            db, data["plan_id"], user["id"], data["start"], data["end"], historical=True
        )
        return {"key": "sync:" + str(job["id"]), "reused": bool(existing)}
    if path == "/api/admin/actions":
        from .admin_runs import start

        return start(db, user["id"], data.get("action"))
    if path == "/api/admin/preferences":
        from .admin_runs import save_preferences

        return save_preferences(db, user["id"], data.get("sources"))
    if path == "/api/admin/history-control":
        from .admin_history import parse_key
        from .admin_runs import control

        kind, identity = parse_key(data.get("key", ""))
        return control(db, kind, identity, data.get("action"))
    if path == "/api/admin/discovery":
        from . import discovery

        return discovery.enqueue(db, user["id"], data)
    if path == "/api/admin/discovery-control":
        from . import discovery

        return discovery.control(db, data["job_id"], data["action"])
    if path == "/api/admin/plan":
        return repository.create_plan(
            db,
            data["group_id"],
            data["start_day"],
            data.get("sources", list(enrichment_store.STAGES)),
        )
    if path == "/api/admin/plan-sources":
        selected = enrichment_store.stages(data.get("sources"))
        changed = db.execute(
            "UPDATE sync_plans SET sources_json=? WHERE id=?",
            (json.dumps(selected), int(data["plan_id"])),
        ).rowcount
        if not changed:
            raise ValueError("计划不存在")
        return {"saved": True, "sources": selected}
    if path == "/api/admin/enrichment":
        return enrichment_store.enqueue(
            db,
            user["id"],
            data.get("sources"),
            data.get("limit", 300),
            data.get("paper_ids"),
            data.get("only_missing", True),
        )
    if path == "/api/admin/enrichment-control":
        return enrichment_store.control(db, int(data["job_id"]), data["action"])
    if path == "/api/admin/update":
        return repository.enqueue(
            db, data["plan_id"], user["id"], data.get("start"), data.get("end")
        )
    if path == "/api/admin/control":
        repository.control(db, data["job_id"], data["action"])
        return {"saved": True}
    if path == "/api/admin/schedule":
        identity = int(data["plan_id"])
        if type(data.get("enabled")) is not bool:
            raise ValueError("计划开关无效")
        changed = db.execute(
            "UPDATE sync_plans SET schedule_enabled=?,credential_owner=CASE WHEN ? THEN ? ELSE credential_owner END WHERE id=?",
            (int(data["enabled"]), int(data["enabled"]), user["id"], identity),
        ).rowcount
        if not changed:
            raise ValueError("计划不存在")
        return {"saved": True}
    if path == "/api/admin/review":
        return repository.review(db, user, data)
    raise ValueError("未知管理操作")
