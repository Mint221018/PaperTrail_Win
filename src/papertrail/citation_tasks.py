"""用户引用任务服务：冻结本人集合分支、明确追溯范围、持久进度及控制权限。"""

import hashlib
import json
import time
import uuid
from datetime import date
from .auth import AccessError
from .collection_service import CollectionService, CollectionConflict, integer
from .citation_repository import CitationRepository
from .citation_identity import source_key, canonical_key
from .citation_tasks_store import job_view


def parameters(data, kind):
    """年份限制继续展开，不截断已发现的原文引用；数量是实际工作预算。"""
    bounds = {
        "depth": (1, 5, 1),
        "lookback": (0, 100, 0 if kind == "collection" else 5),
        "max_nodes": (1, 10000, 5000 if kind == "collection" else 1000),
        "max_edges": (1, 100000, 10000),
    }
    direction = data.get("direction", "outgoing")
    if (
        direction not in ("outgoing", "incoming")
        or kind == "collection"
        and direction != "outgoing"
    ):
        raise ValueError("引用补全方向无效；集合入口只补参考文献")
    out = {"direction": direction}
    for name, (minimum, maximum, default) in bounds.items():
        value = integer(data.get(name, default), name, minimum)
        if value > maximum:
            raise ValueError(name + "超出允许范围")
        out[name] = value
    if kind == "collection" and out["depth"] != 1:
        raise ValueError("集合补全默认只处理成员的一层引用；多层请从单篇开始")
    if direction == "incoming":
        first = integer(data.get("year_from", 2020), "开始年份", 1900)
        last = integer(data.get("year_to", date.today().year), "结束年份", 1900)
        if first > last or last > date.today().year:
            raise ValueError("引用者年份范围无效")
        out.update(year_from=first, year_to=last, crossref=False)
        return out
    out["crossref"] = data.get("crossref", True)
    if type(out["crossref"]) is not bool:
        raise ValueError("Crossref补漏开关无效")
    return out


class CitationTaskService:
    """所有写入在调用方短事务中完成，创建任务不会在HTTP请求中抓外网。"""

    def __init__(self, db, user):
        self.db, self.user = db, user

    def require_user(self):
        if not self.user:
            raise AccessError("请先登录，再补全引用资料")

    def owned(self, identity):
        self.require_user()
        row = self.db.execute(
            "SELECT * FROM citation_jobs WHERE id=?", (identity,)
        ).fetchone()
        if (
            not row
            or row["actor"] != self.user["id"]
            and self.user.get("role") != "admin"
        ):
            raise AccessError("任务不存在或无权访问", 404)
        return dict(row)

    def create(self, data):
        """冻结起点及当前分支；重复活动范围复用任务，活动范围保护请求重试。"""
        from .data_lifecycle import require_idle

        self.require_user()
        require_idle(self.db)
        kind = "collection" if data.get("collection_id") else "paper"
        params = parameters(data, kind)
        collection = None
        repo = CitationRepository(self.db)
        roots = []
        if kind == "collection":
            collection = CollectionService(self.db, self.user).owned(
                data["collection_id"]
            )
            for name, current in [
                ("expected_branch_id", collection["active_branch_id"]),
                ("expected_branch_generation", collection["branch_generation"]),
            ]:
                if data.get(name) is not None and str(data[name]) != str(current):
                    raise CollectionConflict("论文集分支已切换，请刷新后重试")
            rows = self.db.execute(
                "SELECT paper_id FROM collection_items WHERE collection_id=? ORDER BY paper_id LIMIT 10001",
                (collection["id"],),
            ).fetchall()
            if not rows:
                raise ValueError("论文集为空，请先加入论文")
            if len(rows) > params["max_nodes"]:
                raise ValueError("集合成员超过当前论文处理上限，请提高上限后重试")
            papers = [repo.paper(row[0]) for row in rows]
            label = collection["name"] + " · 一层引用"
        elif data.get("paper_id"):
            paper = repo.paper(data["paper_id"])
            if not paper:
                raise AccessError("论文不存在", 404)
            papers = [paper]
            label = paper["title"]
        elif source_key(data.get("source_id")):
            papers = [repo.resolve(source_key(data["source_id"]))]
            label = papers[0]["title"]
        else:
            raise ValueError("请选择论文或本人论文集")
        for paper in papers:
            key = canonical_key(
                self.db, paper.get("reference_source_id") or paper["source_record_id"]
            ) or source_key(paper.get("doi"))
            if not key and paper.get("paper_id"):
                row = self.db.execute(
                    "SELECT source_id FROM source_paper_map WHERE paper_id=? AND source_id LIKE 'https://openalex.org/W%' ORDER BY source_id LIMIT 1",
                    (paper["paper_id"],),
                ).fetchone()
                key = source_key(row[0]) if row else None
            if kind == "paper" and not key:
                raise ValueError("这篇论文没有可靠OpenAlex或DOI标识，暂不能自动补全")
            roots.append(
                dict(
                    source_id=key or "unavailable:" + paper["paper_id"],
                    paper_id=paper.get("paper_id"),
                    year=paper.get("year"),
                )
            )
        label += " · " + (
            "引用它的论文" if params["direction"] == "incoming" else "它引用的论文"
        )
        identity = uuid.uuid4().hex
        now = time.time()
        signature = hashlib.sha256(
            json.dumps(
                [
                    kind,
                    roots,
                    params,
                    collection["active_branch_id"] if collection else None,
                ],
                sort_keys=True,
            ).encode()
        ).hexdigest()
        old = self.db.execute(
            "SELECT id FROM citation_jobs WHERE actor=? AND signature=? AND state NOT IN ('complete','completed_with_gaps','cancelled')",
            (self.user["id"], signature),
        ).fetchone()
        if old:
            return dict(job=job_view(self.db, old[0]), reused=True)
        self.db.execute(
            "INSERT INTO citation_jobs(id,actor,kind,label,collection_id,branch_id,branch_generation,params,signature,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                identity,
                self.user["id"],
                kind,
                label,
                collection["id"] if collection else None,
                collection["active_branch_id"] if collection else None,
                collection["branch_generation"] if collection else None,
                json.dumps(params),
                signature,
                now,
                now,
            ),
        )
        for root in roots:
            self.db.execute(
                "INSERT OR IGNORE INTO citation_roots VALUES(?,?,?,?)",
                (identity, root["source_id"], root["paper_id"], root["year"]),
            )
            self.db.execute(
                "INSERT OR IGNORE INTO citation_items(job_id,source_id,paper_id,depth,root_year,phase,state,reason) VALUES(?,?,?,0,?,?,?,?)",
                (
                    identity,
                    root["source_id"],
                    root["paper_id"],
                    root["year"],
                    "incoming" if params["direction"] == "incoming" else "relations",
                    "pending" if source_key(root["source_id"]) else "missing",
                    "" if source_key(root["source_id"]) else "缺少可靠来源标识",
                ),
            )
        return dict(job=job_view(self.db, identity), reused=False)

    def list(self):
        """普通用户仅见本人任务；管理员可核查所有用户的公共引用补全执行。"""
        self.require_user()
        rows = self.db.execute(
            "SELECT id FROM citation_jobs"
            + ("" if self.user.get("role") == "admin" else " WHERE actor=?")
            + " ORDER BY created DESC LIMIT 100",
            () if self.user.get("role") == "admin" else (self.user["id"],),
        )
        return dict(items=[job_view(self.db, row[0]) for row in rows])

    def detail(self, identity, offset=0):
        self.owned(identity)
        offset = integer(offset, "起始位置", 0)
        rows = self.db.execute(
            """SELECT i.*,COALESCE(p.title,b.title,'题名待补全') AS title FROM citation_items i
         LEFT JOIN papers p ON p.paper_id=i.paper_id LEFT JOIN bibliographic_records b ON b.source_id=i.source_id
         WHERE i.job_id=? ORDER BY i.depth,i.source_id LIMIT 50 OFFSET ?""",
            (identity, offset),
        )
        return dict(
            job=job_view(self.db, identity),
            items=[dict(row) for row in rows],
            offset=offset,
            limit=50,
        )

    def control(self, data):
        """暂停/取消不回滚共享成果；恢复只处理未完成项，限制续跑需显式增大预算。"""
        job = self.owned(data.get("id"))
        action = data.get("action")
        params = json.loads(job["params"])
        if action == "pause":
            state = "paused"
        elif action == "cancel":
            state = "cancelled"
        elif action in ("resume", "retry"):
            if job["state"] == "cancelled":
                raise ValueError("已取消任务不能恢复；需要时请创建新任务")
            conflict = self.db.execute(
                "SELECT id FROM citation_jobs WHERE actor=? AND signature=? AND id<>? AND state NOT IN ('complete','completed_with_gaps','cancelled')",
                (job["actor"], job["signature"], job["id"]),
            ).fetchone()
            if conflict:
                raise CollectionConflict("同一范围已有活动任务，请先查看该任务")
            if (
                job["state"] in ("complete", "completed_with_gaps", "cancelled")
                and action != "retry"
            ):
                raise ValueError("任务已结束；需要时可创建新的缺项补全")
            for name, maximum in [("max_nodes", 10000), ("max_edges", 100000)]:
                if name in data:
                    value = integer(data[name], name)
                    if not params[name] <= value <= maximum:
                        raise ValueError("续跑只能提高允许范围内的上限")
                    params[name] = value
            if job["state"] == "limited" and params == json.loads(job["params"]):
                raise ValueError("请提高处理上限后继续，或取消任务")
            state = "queued"
            if action == "retry":
                self.db.execute(
                    "UPDATE citation_items SET cursor=0,source_cursor='*',incoming_rejected=0 WHERE job_id=? AND phase='incoming' AND state IN ('failed','missing','needs_review','missing_year')",
                    (job["id"],),
                )
                # 缺项重试可能添加新边；旧归档仍留在受控任务目录，使用新修订重做统计。
                self.db.execute(
                    "UPDATE citation_jobs SET archive_json=NULL,archive_revision=archive_revision+1 WHERE id=?",
                    (job["id"],),
                )
                self.db.execute(
                    "UPDATE citation_items SET state='pending',refresh=1,reason='' WHERE job_id=? AND state IN ('failed','missing','needs_review','missing_year')",
                    (job["id"],),
                )
        else:
            raise ValueError("任务操作无效")
        if job["state"] in (
            "complete",
            "completed_with_gaps",
            "cancelled",
        ) and action in ("pause", "cancel"):
            raise ValueError("任务已结束")
        self.db.execute(
            "UPDATE citation_jobs SET state=?,params=?,next_run=0,message=?,updated=? WHERE id=?",
            (
                state,
                json.dumps(params),
                (
                    "暂停保留进度；当前来源响应可能完成"
                    if state == "paused"
                    else (
                        "已取消；已入库的共享关系保留"
                        if state == "cancelled"
                        else "继续处理未完成资料"
                    )
                ),
                time.time(),
                job["id"],
            ),
        )
        return dict(job=job_view(self.db, job["id"]))
