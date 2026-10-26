"""执行记录的轻量SQL筛选/分页；只在选出当前页后读取步骤计数和复杂摘要。"""

CTE = """
WITH RECURSIVE nodes AS (
 SELECT 'run' category,id,kind actual_kind,state,created,sources FROM admin_runs
 UNION ALL SELECT 'sync',id,
 CASE WHEN purpose IN ('bootstrap','history','recheck') THEN purpose ELSE 'sync' END,
 state,created,sources_json FROM sync_jobs
 UNION ALL SELECT 'enrichment',id,'enrichment',state,created,sources_json FROM enrichment_jobs
 UNION ALL SELECT 'discovery',id,'discovery',state,created,sources FROM discovery_jobs
),
edges AS (
 SELECT 'run' parent_kind,run_id parent_id,kind child_kind,task_id child_id FROM admin_run_tasks
 UNION SELECT parent_kind,parent_id,child_kind,child_id FROM admin_task_children
 UNION SELECT 'sync',parent_sync_job,'enrichment',id FROM enrichment_jobs WHERE parent_sync_job IS NOT NULL
),
attached AS (
 SELECT e.child_kind,e.child_id FROM edges e
 JOIN nodes p ON p.category=e.parent_kind AND p.id=e.parent_id
 JOIN nodes c ON c.category=e.child_kind AND c.id=e.child_id WHERE c.created>=p.created
 UNION SELECT 'enrichment',id FROM enrichment_jobs WHERE parent_sync_job IS NOT NULL
),
roots AS (
 SELECT n.*,n.category||':'||n.id task_key FROM nodes n
 WHERE NOT EXISTS(SELECT 1 FROM attached a WHERE a.child_kind=n.category AND a.child_id=n.id)
 AND NOT EXISTS(SELECT 1 FROM deleted_tasks d WHERE d.kind=n.category AND d.task_id=n.id)
),
walk(task_key,category,id) AS (
 SELECT task_key,category,id FROM roots
 UNION
 SELECT w.task_key,e.child_kind,e.child_id FROM walk w JOIN edges e
 ON e.parent_kind=w.category AND e.parent_id=w.id
),
states AS (
 SELECT r.task_key,
 CASE WHEN r.category IN ('run','enrichment') THEN r.state
 WHEN max(n.state='failed') THEN 'failed'
 WHEN max(n.state='needs_auth') THEN 'needs_auth'
 WHEN max(n.state='paused') THEN 'paused'
 WHEN max(n.state NOT IN ('complete','completed_with_gaps','cancelled','waiting_source','waiting_quota')) THEN 'working'
 WHEN max(n.state='waiting_quota') THEN 'waiting_quota'
 WHEN max(n.state='waiting_source') THEN 'waiting_source'
 WHEN max(n.state='cancelled') THEN 'cancelled'
 WHEN max(n.state='completed_with_gaps') THEN 'completed_with_gaps'
 ELSE 'complete' END effective_state
 FROM roots r JOIN walk w ON w.task_key=r.task_key
 JOIN nodes n ON n.category=w.category AND n.id=w.id GROUP BY r.task_key
)
"""


def candidates(db, *, kind="", state="", source="", dates=None, offset=0, limit=20):
    """返回精确总数与当前页元数据，筛选保持父/子任务及来源语义，不扫描事项明细。"""
    dates = dates or {}
    clauses, args = ["1=1"], []
    if "start" in dates:
        clauses.append("r.created>=?")
        args.append(dates["start"])
    if "end" in dates:
        clauses.append("r.created<?")
        args.append(dates["end"] + 86400)
    if kind:
        clauses.append("r.actual_kind=?")
        args.append(kind)
    if state == "active":
        clauses.append("s.effective_state NOT IN ('complete','completed_with_gaps','cancelled')")
    elif state:
        clauses.append("s.effective_state=?")
        args.append(state)
    if source:
        clauses.append("""EXISTS (
        SELECT 1 FROM walk w JOIN nodes n ON n.category=w.category AND n.id=w.id
        WHERE w.task_key=r.task_key
        AND NOT (r.category='run' AND n.category!='run' AND n.created<r.created
                 AND n.state IN ('complete','completed_with_gaps','cancelled'))
        AND ((n.category='sync' AND ?='OpenAlex') OR (n.category='discovery' AND ?='DBLP')
          OR EXISTS(SELECT 1 FROM json_each(n.sources) j WHERE j.value=?))
        )""")
        args.extend([source] * 3)
    base = " FROM roots r JOIN states s ON s.task_key=r.task_key WHERE " + " AND ".join(clauses)
    total, running = db.execute(CTE + """SELECT count(*),coalesce(sum(
        s.effective_state NOT IN ('complete','completed_with_gaps','cancelled','paused','failed','needs_auth')),0)"""
                               + base, args).fetchone()
    rows = db.execute(CTE + "SELECT r.category,r.id" + base
                      + " ORDER BY r.created DESC,r.task_key DESC LIMIT ? OFFSET ?",
                      [*args, limit, offset]).fetchall()
    return list(rows), total, bool(running)
