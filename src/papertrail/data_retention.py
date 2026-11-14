"""论文删除的数据库边界与文件归属；原始混合批次不能按目录猜测为某一篇独占。"""

import json
from pathlib import Path
from . import managed_storage as storage
from .runtime import project_root

SYSTEM_TABLES = {
    # 检索为可重建投影，FTS影子表不能逐表DELETE；论文删除触发器清理对应文档。
    "search_fts",
    "search_fts_data",
    "search_fts_idx",
    "search_fts_content",
    "search_fts_docsize",
    "search_fts_config",
    "search_documents",
    "search_dirty",
    "search_state",
    "os_index_state",
    "os_index_dirty",
    "accounts",
    "sessions",
    "login_throttles",
    "provider_credentials",
    "naming_settings",
    "source_budgets",
    "source_access",
    "admin_preferences",
    "collections",
    "collection_workspaces",
    "collection_commits",
    "collection_snapshot_items",
    "collection_history_heads",
    "collection_history_requests",
    "collection_branches",
    "collection_branch_active",
    "collection_branch_items",
    "collection_commit_links",
    "collection_branch_deletions",
}
LIFECYCLE_TABLES = {
    "lifecycle_jobs",
    "lifecycle_files",
    "lifecycle_events",
    "lifecycle_retained",
    "lifecycle_targets",
    "deleted_tasks",
    "retired_ingest_batches",
}


def tables(db):
    return {
        r[0]
        for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }


def columns(db, table):
    return [r[1] for r in db.execute('PRAGMA table_info("' + table + '")')]


def ordered_tables(db, selected):
    """父表先于子表，用于恢复；删除时反序，保持外键检查一直开启。"""
    selected = set(selected)
    result = []
    visiting = set()

    def visit(table):
        if table in result:
            return
        if table in visiting:
            raise ValueError("数据表存在循环依赖，不能自动清理")
        visiting.add(table)
        for row in db.execute('PRAGMA foreign_key_list("' + table + '")'):
            if row[2] in selected and row[2] != table:
                visit(row[2])
        visiting.remove(table)
        result.append(table)

    for table in sorted(selected):
        visit(table)
    # 历史审核表未声明外键，但恢复/删除仍要遵守其逻辑顺序。
    if "feedback_reviews" in result and "data_feedback" in result:
        result.remove("feedback_reviews")
        result.append("feedback_reviews")
    return result


def marker(db):
    """只追踪业务状态，不将登录会话或额度变化误认为论文内容变化。"""
    names = tables(db)
    result = {}
    for table in (
        "papers",
        "paper_observations",
        "collections",
        "collection_items",
        "collection_workspaces",
        "collection_commits",
        "collection_branches",
        "collection_branch_items",
        "collection_branch_deletions",
        "sync_jobs",
        "enrichment_jobs",
        "discovery_jobs",
        "admin_runs",
        "analysis_jobs",
        "citation_jobs",
        "admission_requests",
        "citation_edges",
        "citation_documents",
        "analysis_publications",
        "analysis_series_revision",
        "naming_tasks",
        "naming_revisions",
    ):
        if table in names:
            fields = columns(db, table)
            extra = ",max(updated)" if "updated" in fields else ""
            if "revision" in fields:
                extra += ",coalesce(sum(revision),0)"
            result[table] = list(
                db.execute(
                    "SELECT count(*)" + extra + ' FROM "' + table + '"'
                ).fetchone()
            )
    return result


def target_ids(db, params):
    scope = params.get("scope", "all")
    if scope == "all":
        return [r[0] for r in db.execute("SELECT paper_id FROM papers")]
    if scope == "papers":
        values = params.get("paper_ids")
        if (
            not isinstance(values, list)
            or not 1 <= len(values) <= 500
            or any(not isinstance(x, str) for x in values)
        ):
            raise ValueError("一次请选择1至500篇论文")
        ids = set(values)
        found = {
            r[0]
            for r in db.execute(
                "SELECT paper_id FROM papers WHERE paper_id IN ("
                + ",".join("?" for _ in ids)
                + ")",
                tuple(ids),
            )
        }
        if ids != found:
            raise ValueError("选择中包含不存在的论文，请刷新列表")
        return sorted(ids)
    if scope == "plan":
        identity = int(params.get("plan_id", 0))
        if not db.execute(
            "SELECT 1 FROM sync_plans WHERE id=?", (identity,)
        ).fetchone():
            raise ValueError("收录范围不存在")
        # 一篇论文属于多个范围时，从此范围清理仍保留其他范围所需论文。
        return [
            r[0]
            for r in db.execute(
                "SELECT paper_id FROM paper_memberships WHERE plan_id=? AND paper_id NOT IN (SELECT paper_id FROM paper_memberships WHERE plan_id!=?)",
                (identity, identity),
            )
        ]
    raise ValueError("请选择全部论文、指定范围或所选论文")


def where_for(db, table, job_id, alias=""):
    """返回内部白名单SQL条件；目标身份始终来自持久化选择，外部文本不拼入SQL。"""
    # 部分回收保留申请与审核历史，完成指针在delete_metadata中清空；全库清空仍正常删除。
    if table in ("admission_requests", "admission_subscribers", "admission_reviews"):
        return None, ()
    fields = columns(db, table)
    prefix = alias + "." if alias else ""
    chosen = "SELECT paper_id FROM main.lifecycle_targets WHERE operation_id=?"
    if "paper_id" in fields:
        return prefix + "paper_id IN (" + chosen + ")", (job_id,)
    if "source_paper_id" in fields:
        return prefix + "source_paper_id IN (" + chosen + ")", (job_id,)
    if table in ("analysis_publications", "naming_tasks", "naming_revisions", "naming_publications"):
        inputs = "recovery.analysis_inputs" if alias == "r" else "analysis_inputs"
        return (
            prefix
            + "job_id IN (SELECT job_id FROM "
            + inputs
            + " WHERE paper_id IN ("
            + chosen
            + "))",
            (job_id,),
        )
    if table == "feedback_reviews":
        return (
            prefix
            + "feedback_id IN (SELECT id FROM data_feedback WHERE paper_id IN ("
            + chosen
            + "))",
            (job_id,),
        )
    return None, ()


def delete_metadata(db, operation, params):
    """文件全部回收后才提交数据库删除；账号、凭据、额度和空集合定义保留。"""
    names = tables(db)
    if params.get("scope") == "all":
        selected = (names - SYSTEM_TABLES - LIFECYCLE_TABLES) | {"deleted_tasks"}
        for table in reversed(ordered_tables(db, selected)):
            db.execute('DELETE FROM "' + table + '"')
        return sorted(selected)
    selected = []
    if "admission_requests" in names:
        db.execute(
            "UPDATE admission_requests SET paper_id=NULL,state='cancelled',message='关联论文已回收；历史审核保留，重新收录需新申请',work_json=NULL,report_json=NULL,local_root=NULL,hdfs_root=NULL,updated=strftime('%s','now') WHERE paper_id IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?)",
            (operation,),
        )
    if "citation_roots" in names:
        db.execute(
            """UPDATE citation_jobs SET state='cancelled',archive_json=NULL,message='任务资料包含已回收论文，已停止继续抓取',updated=strftime('%s','now')
        WHERE id IN (SELECT job_id FROM citation_roots WHERE paper_id IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?) UNION SELECT job_id FROM citation_items WHERE paper_id IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?))""",
            (operation, operation),
        )
    if "analysis_inputs" in names:
        db.execute(
            """UPDATE analysis_jobs SET state='invalidated',message='分析输入包含已回收论文，请重新生成',updated=strftime('%s','now')
            WHERE id IN (SELECT job_id FROM analysis_inputs WHERE paper_id IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?))""",
            (operation,),
        )
    # 先记录原始批次失效；即使混合批次文件因共享保留，也不能重放旧回执复活已删论文。
    if "paper_observations" in names:
        db.execute(
            "INSERT OR IGNORE INTO retired_ingest_batches SELECT DISTINCT batch,? FROM paper_observations WHERE paper_id IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?)",
            (operation, operation),
        )
    db.execute(
        "UPDATE sync_days SET state='removed' WHERE plan_id IN (SELECT DISTINCT plan_id FROM paper_memberships WHERE paper_id IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?))",
        (operation,),
    )
    db.execute(
        "UPDATE sync_plans SET completed_day=NULL WHERE id IN (SELECT DISTINCT plan_id FROM paper_memberships WHERE paper_id IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?))",
        (operation,),
    )
    for table in names - SYSTEM_TABLES - LIFECYCLE_TABLES:
        condition, args = where_for(db, table, operation)
        if condition:
            selected.append(table)
    if "paper_references" in names:
        db.execute(
            "UPDATE paper_references SET target_paper_id=NULL WHERE target_paper_id IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?)",
            (operation,),
        )
    if "citation_edges" in names:
        db.execute(
            "UPDATE citation_edges SET target_paper_id=NULL WHERE target_paper_id IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?)",
            (operation,),
        )
    for table in reversed(ordered_tables(db, selected)):
        condition, args = where_for(db, table, operation)
        db.execute('DELETE FROM "' + table + '" WHERE ' + condition, args)
    if params.get("scope") == "plan":
        # 只移除此范围关系；共享论文、其他范围与个人集合中的引用保持有效。
        db.execute(
            "DELETE FROM paper_memberships WHERE plan_id=?", (int(params["plan_id"]),)
        )
        db.execute(
            "UPDATE sync_days SET state='removed' WHERE plan_id=?",
            (int(params["plan_id"]),),
        )
        db.execute(
            "UPDATE sync_plans SET completed_day=NULL WHERE id=?",
            (int(params["plan_id"]),),
        )
        for table in ("sync_pages", "sync_seen"):
            db.execute(
                "DELETE FROM "
                + table
                + " WHERE job_id IN (SELECT id FROM sync_jobs WHERE plan_id=?)",
                (int(params["plan_id"]),),
            )
            if table not in selected:
                selected.append(table)

    return selected


def restore_metadata(db, operation, params, backup):
    """从私有快照恢复受影响行；拒绝覆盖新数据，恢复后所有未完成任务均暂停。"""
    if params.get("scope") == "all":
        for table in params["cleared_tables"]:
            if db.execute('SELECT count(*) FROM "' + table + '"').fetchone()[0]:
                raise ValueError("清空后已有新数据，请勿直接覆盖恢复")
    elif db.execute(
        "SELECT 1 FROM papers WHERE paper_id IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?) LIMIT 1",
        (operation,),
    ).fetchone():
        raise ValueError("部分论文已重新收录，需先核对，不能覆盖恢复")
    db.execute("ATTACH DATABASE ? AS recovery", (str(backup),))
    for table in ordered_tables(db, params["cleared_tables"]):
        current = columns(db, table)
        original = [
            r[1] for r in db.execute('PRAGMA recovery.table_info("' + table + '")')
        ]
        if current != original:
            raise ValueError("数据库格式已变化，不能直接恢复旧快照")
        condition, args = (
            where_for(db, table, operation, "r")
            if params.get("scope") != "all"
            else (None, ())
        )
        if table == "paper_memberships" and params.get("scope") == "plan":
            condition, args = "r.plan_id=?", (int(params["plan_id"]),)
        if table in ("sync_pages", "sync_seen") and params.get("scope") == "plan":
            condition, args = (
                "r.job_id IN (SELECT id FROM recovery.sync_jobs WHERE plan_id=?)",
                (int(params["plan_id"]),),
            )

        # 审核历史条件必须在快照内查父反馈；当前反馈可能尚未恢复。
        if table == "feedback_reviews" and condition:
            condition = condition.replace(
                "FROM data_feedback", "FROM recovery.data_feedback"
            )
        fields = ",".join('"' + x + '"' for x in current)
        db.execute(
            'INSERT INTO main."'
            + table
            + '" ('
            + fields
            + ") SELECT "
            + ",".join('r."' + x + '"' for x in current)
            + ' FROM recovery."'
            + table
            + '" r'
            + (" WHERE " + condition if condition else ""),
            args,
        )
    db.execute("DELETE FROM retired_ingest_batches WHERE operation_id=?", (operation,))
    if "paper_references" in tables(db):
        db.execute(
            "UPDATE paper_references SET target_paper_id=(SELECT paper_id FROM source_paper_map WHERE source_id=target_source_id) WHERE target_paper_id IS NULL"
        )
    for table in ("sync_jobs", "enrichment_jobs", "discovery_jobs", "admin_runs"):
        db.execute(
            "UPDATE "
            + table
            + " SET state='paused' WHERE state NOT IN ('complete','completed_with_gaps','cancelled')"
        )
    if "citation_jobs" in tables(db):
        db.execute(
            "UPDATE citation_jobs SET state='cancelled',message='恢复数据后需手动创建或重试引用任务',archive_json=NULL WHERE state NOT IN ('complete','completed_with_gaps','cancelled')"
        )
    db.execute("UPDATE sync_plans SET schedule_enabled=0")
    if "analysis_jobs" in tables(db):
        db.execute(
            "UPDATE analysis_jobs SET state='cancelled',message='恢复数据后需手动重试分析' WHERE state IN ('queued','preparing','processing')"
        )
        # 部分恢复不能使已失效的主题版自动重新公开；管理员须明确重新分析。
        db.execute(
            "DELETE FROM analysis_publications WHERE job_id IN (SELECT id FROM analysis_jobs WHERE state='invalidated')"
        )


def paper_files(db, operation):
    """按已登记文件定位；其他论文也引用的文件或混合原始批次明确保留。"""
    ids = {
        r[0]
        for r in db.execute(
            "SELECT paper_id FROM lifecycle_targets WHERE operation_id=?", (operation,)
        )
    }
    names = tables(db)
    owners = {}
    retained = []

    def add(pid, path, kind):
        if not path:
            return
        try:
            relative = storage.relative_local(path)
        except ValueError:
            if pid in ids:
                retained.append(
                    {"path": str(path), "reason": "旧路径越界或有符号链接，未自动清理"}
                )
            return
        item = owners.setdefault(relative, {"owners": set(), "kind": kind})
        item["owners"].add(pid)

    if "paper_assets" in names:
        for row in db.execute("SELECT paper_id,pdf_path,text_path FROM paper_assets"):
            add(row[0], row[1], "arxiv")
            add(row[0], row[2], "text")
    if "paper_version_files" in names:
        for row in db.execute(
            "SELECT paper_id,pdf_path,text_path FROM paper_version_files"
        ):
            add(row[0], row[1], "version")
            add(row[0], row[2], "text")
    if "paper_publications" in names:
        for row in db.execute("SELECT paper_id,record_json FROM paper_publications"):
            record = json.loads(row[1])
            add(row[0], record.get("pdf_path"), "published")
            add(row[0], record.get("text_path"), "text")
    if "enrichment_items" in names:
        for row in db.execute("SELECT paper_id,details FROM enrichment_items"):
            record = json.loads(row[1])
            add(row[0], record.get("batch_directory"), "arxiv_metadata")
    result = []
    for path, entry in owners.items():
        if not entry["owners"] & ids:
            continue
        if entry["owners"] - ids:
            retained.append({"path": path, "reason": "其他论文仍引用此文件"})
            continue
        if storage.local_path(path).exists():
            result.append(
                {
                    "backend": "local",
                    "path": path,
                    "kind": entry["kind"],
                    "bytes": storage.measure("local", path),
                }
            )
        # 原文JSON侧车只随同名PDF一起删除，其他论文有同路径关联时已在上面保留。
        if path.endswith(".pdf"):
            side = str(Path(path).with_suffix(".json"))
            if storage.local_path(side).exists():
                result.append(
                    {
                        "backend": "local",
                        "path": side,
                        "kind": "file_metadata",
                        "bytes": storage.measure("local", side),
                    }
                )
    batches = [
        r[0]
        for r in db.execute(
            "SELECT DISTINCT batch FROM paper_observations WHERE paper_id IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?)",
            (operation,),
        )
    ]
    for batch in batches:
        if db.execute(
            "SELECT 1 FROM paper_observations WHERE batch=? AND paper_id NOT IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?) LIMIT 1",
            (batch, operation),
        ).fetchone():
            retained.append(
                {"path": batch, "reason": "原始/处理批次混有其他论文，整批保留"}
            )
            continue
        receipt = db.execute(
            "SELECT report FROM ingest_publications WHERE batch=?", (batch,)
        ).fetchone()
        if not receipt:
            retained.append(
                {"path": batch, "reason": "历史批次未登记完整位置，不能猜测删除"}
            )
            continue
        report = json.loads(receipt[0])
        raw = report.get("local_raw")
        if raw:
            path = str(Path(raw).parent)
            result.append(
                {
                    "backend": "local",
                    "path": path,
                    "kind": "raw_processed",
                    "bytes": storage.measure("local", path),
                }
            )
        if report.get("batch"):
            result.append(
                {
                    "backend": "hdfs",
                    "path": report["batch"],
                    "kind": "raw_processed",
                    "bytes": storage.measure("hdfs", report["batch"]),
                }
            )
    if "enrichment_jobs" in names:
        for row in db.execute(
            "SELECT DISTINCT j.id,j.archive_path FROM enrichment_jobs j JOIN enrichment_papers p ON p.job_id=j.id WHERE p.paper_id IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?)",
            (operation,),
        ):
            shared = db.execute(
                "SELECT 1 FROM enrichment_papers WHERE job_id=? AND paper_id NOT IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?) LIMIT 1",
                (row[0], operation),
            ).fetchone()
            if row[1] and shared:
                retained.append(
                    {"path": row[1], "reason": "补全归档含其他论文，保留共享副本"}
                )
            elif row[1]:
                result.append(
                    {
                        "backend": "hdfs",
                        "path": row[1],
                        "kind": "enrichment_archive",
                        "bytes": storage.measure("hdfs", row[1]),
                    }
                )
    if "analysis_inputs" in names:
        for row in db.execute(
            """SELECT DISTINCT j.id,j.local_root,j.hdfs_root FROM analysis_jobs j JOIN analysis_inputs i ON i.job_id=j.id
            WHERE i.paper_id IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?)""",
            (operation,),
        ):
            shared = db.execute(
                "SELECT 1 FROM analysis_inputs WHERE job_id=? AND paper_id NOT IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?) LIMIT 1",
                (row[0], operation),
            ).fetchone()
            for backend, path in (("local", row[1]), ("hdfs", row[2])):
                if not path:
                    continue
                if shared:
                    retained.append(
                        {
                            "path": path,
                            "reason": "分析归档混有其他论文，整批保留；相关系统集合会撤下并标为失效",
                        }
                    )
                elif storage.exists(backend, path):
                    result.append(
                        dict(
                            backend=backend,
                            path=path,
                            kind="topic_analysis",
                            bytes=storage.measure(backend, path),
                        )
                    )
    if "citation_jobs" in names:
        for row in db.execute(
            "SELECT DISTINCT j.local_root,j.hdfs_root FROM citation_jobs j WHERE j.id IN (SELECT job_id FROM citation_roots WHERE paper_id IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?) UNION SELECT job_id FROM citation_items WHERE paper_id IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?))",
            (operation, operation),
        ):
            for backend, path in (("local", row[0]), ("hdfs", row[1])):
                if path and storage.exists(backend, path):
                    result.append(
                        dict(
                            backend=backend,
                            path=path,
                            kind="citation_analysis",
                            bytes=storage.measure(backend, path),
                        )
                    )
    parameters = json.loads(
        db.execute(
            "SELECT params FROM lifecycle_jobs WHERE id=?", (operation,)
        ).fetchone()[0]
    )
    if parameters.get("scope") == "plan":
        for row in db.execute(
            "SELECT b.report FROM sync_publish_batches b JOIN sync_jobs j ON j.id=b.job_id WHERE j.plan_id=? AND b.report IS NOT NULL",
            (parameters["plan_id"],),
        ):
            report = json.loads(row[0])
            raw = report.get("local_raw")
            if not raw:
                continue
            batch = Path(raw).parent.name
            if db.execute(
                "SELECT 1 FROM paper_observations WHERE batch=? AND paper_id NOT IN (SELECT paper_id FROM lifecycle_targets WHERE operation_id=?) LIMIT 1",
                (batch, operation),
            ).fetchone():
                retained.append(
                    {
                        "path": batch,
                        "reason": "此范围的批次仍被其他论文使用，保留共享原始数据",
                    }
                )
                continue
            local = str(Path(raw).parent)
            if storage.local_path(local).exists():
                result.append(
                    {
                        "backend": "local",
                        "path": local,
                        "kind": "raw_processed",
                        "bytes": storage.measure("local", local),
                    }
                )
            if report.get("batch"):
                result.append(
                    {
                        "backend": "hdfs",
                        "path": report["batch"],
                        "kind": "raw_processed",
                        "bytes": storage.measure("hdfs", report["batch"]),
                    }
                )
    elif db.execute("SELECT 1 FROM sync_pages LIMIT 1").fetchone():
        retained.append(
            {
                "path": "SQLite/sync_pages",
                "reason": "分页缓存可能混合其他论文；按范围或全库清理时才整体移除",
            }
        )
    retained.append(
        {
            "path": "data/enrichment/cache及未登记历史目录",
            "reason": "共享/归属未确认的缓存保留；完整清空论文库时可统一清理",
        }
    )
    # 去重及父目录覆盖，不能先移动父目录再把子文件误报为不存在。
    unique = {(r["backend"], r["path"]): r for r in result}
    result = [
        r
        for (backend, path), r in unique.items()
        if not any(
            backend == other_backend and path.startswith(other_path.rstrip("/") + "/")
            for other_backend, other_path in unique
            if other_path != path
        )
    ]
    return result, retained
