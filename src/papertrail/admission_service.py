"""收录申请用例：普通用户申请，管理员审核后由持久队列发布到公共论文库。"""

import time
import uuid
from .auth import AccessError, require_admin
from .data_lifecycle import require_idle
from .citation_identity import source_key, canonical_key
from .citation_repository import CitationRepository
from .ingest.publication import title_matches
from .admission_store import view


class AdmissionService:
    """HTTP边界提供短事务，本服务不联网、不启动Spark、不信任浏览器书目。"""

    def __init__(self, db, user):
        if not user:
            raise AccessError()
        self.db, self.user = db, user

    def create(self, data):
        """接收可靠来源键和可选说明，返回已有Paper或本人订阅的唯一活动申请。"""
        require_idle(self.db)
        key = source_key(data.get("source_id"))
        if not key:
            raise ValueError("请选择带可靠OpenAlex或DOI标识的引用节点")
        note = data.get("note", "")
        if not isinstance(note, str) or len(note) > 1000:
            raise ValueError("申请说明最多1000字")
        repo = CitationRepository(self.db)
        node = repo.resolve(key)
        if node["identity_status"] == "needs_review":
            raise ValueError("此节点存在身份冲突，请先由管理员核对数据")
        if node["kind"] == "paper":
            book = self.db.execute(
                "SELECT title FROM bibliographic_records WHERE source_id=?", (key,)
            ).fetchone()
            if book and book[0] and not title_matches(book[0], node["title"]):
                raise ValueError("同标识的题名存在冲突，请先反馈核对")
            return dict(existing=True, paper_id=node["paper_id"])
        target = node["id"]
        row = self.db.execute(
            "SELECT id FROM admission_requests WHERE target_key=? AND state NOT IN ('complete','rejected','cancelled')",
            (target,),
        ).fetchone()
        reused = bool(row)
        identity = row[0] if row else uuid.uuid4().hex
        now = time.time()
        if not row:
            self.db.execute(
                "INSERT INTO admission_requests(id,target_key,source_id,title,created,updated) VALUES(?,?,?,?,?,?)",
                (
                    identity,
                    target,
                    canonical_key(self.db, key) or key,
                    node["title"],
                    now,
                    now,
                ),
            )
        self.db.execute(
            "INSERT OR IGNORE INTO admission_subscribers VALUES(?,?,?,?)",
            (identity, self.user["id"], note.strip(), now),
        )
        return dict(
            existing=False, reused=reused, request=view(self.db, identity, self.user)
        )

    def rows(self):
        """返回最近100项：管理员查看全队列，普通用户仅查看本人申请。"""
        rows = self.db.execute(
            "SELECT r.id FROM admission_requests r"
            + (
                ""
                if self.user["role"] == "admin"
                else " JOIN admission_subscribers s ON s.request_id=r.id WHERE s.user_id=?"
            )
            + " ORDER BY r.updated DESC LIMIT 100",
            () if self.user["role"] == "admin" else (self.user["id"],),
        )
        return dict(items=[view(self.db, r[0], self.user) for r in rows])

    def detail(self, identity):
        """读取脱敏详情；非订阅者和未知ID统一返回404，防止枚举他人申请。"""
        if (
            self.user["role"] != "admin"
            and not self.db.execute(
                "SELECT 1 FROM admission_subscribers WHERE request_id=? AND user_id=?",
                (identity, self.user["id"]),
            ).fetchone()
        ):
            raise AccessError("申请不存在或无权访问", 404)
        result = view(self.db, identity, self.user)
        if not result:
            raise AccessError("申请不存在", 404)
        return dict(request=result)

    def control(self, data):
        """管理员按状态审核或控制任务；拒绝无效转换，并追加审计记录。"""
        require_admin(self.user)
        require_idle(self.db)
        job = self.detail(data.get("id"))["request"]
        action = data.get("action")
        reason = data.get("reason", "")
        if action in ("approve", "reject"):
            if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 1000:
                raise ValueError("请填写3—1000字审核理由")
            if action == "approve" and job["state"] in (
                "queued",
                "fetching",
                "processing",
                "waiting_source",
                "waiting_quota",
                "needs_auth",
                "paused",
                "complete",
            ):
                return self.detail(job["id"])
            if job["state"] != "pending":
                raise ValueError("该申请已处理，请刷新查看")
            state = "queued" if action == "approve" else "rejected"
            self.db.execute(
                "UPDATE admission_requests SET reviewer=?,decision=? WHERE id=?",
                (self.user["id"], reason.strip(), job["id"]),
            )
        elif action == "cancel" and job["state"] not in (
            "pending",
            "complete",
            "rejected",
            "cancelled",
        ):
            state = "cancelled"
            reason = "管理员停止本次收录；保留审核和原始资料，需重新申请才能重新抓取"
        elif action == "pause" and job["state"] in (
            "queued",
            "fetching",
            "processing",
            "waiting_source",
            "waiting_quota",
            "needs_auth",
        ):
            state = "paused"
            reason = "管理员暂停，保留当前检查点"
        elif action == "retry" and job["state"] in (
            "paused",
            "failed",
            "needs_review",
            "missing",
            "needs_auth",
            "waiting_source",
            "waiting_quota",
        ):
            state = "queued"
            reason = "管理员继续，复用已冻结来源资料"
        else:
            raise ValueError("此状态不允许该操作")
        self.db.execute(
            "INSERT INTO admission_reviews(request_id,reviewer,action,previous_state,reason,created) VALUES(?,?,?,?,?,?)",
            (job["id"], self.user["id"], action, job["state"], reason, time.time()),
        )
        self.db.execute(
            "UPDATE admission_requests SET state=?,next_run=0,message=?,updated=? WHERE id=?",
            (state, reason, time.time(), job["id"]),
        )
        return self.detail(job["id"])
