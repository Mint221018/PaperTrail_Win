"""集合用例与规则：所有者、并发、可选备注和真实登记版本，不访问外部来源。"""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone

from .auth import AccessError
from .collection_repository import CollectionRepository

DESCRIPTION_LIMIT = 1000


class CollectionConflict(ValueError):
    """工作区已被其他请求修改，HTTP返回409而不是覆盖较新整理。"""


def integer(value, label, minimum=1):
    """严格整数参数；拒绝布尔、浮点和负数，避免ID被隐式截断。"""
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, str))
        or not str(value).isascii()
        or not str(value).isdigit()
    ):
        raise ValueError(label + "须为整数")
    result = int(value)
    if result < minimum:
        raise ValueError(label + "超出范围")
    return result


def text(value, label, maximum, required=False):
    if (
        not isinstance(value, str)
        or len(value.strip()) > maximum
        or (required and not value.strip())
    ):
        raise ValueError(label + ("不能为空且" if required else "") + f"最多{maximum}字")
    if "\x00" in value:
        raise ValueError(label + "含无效字符")
    return value.strip()


@dataclass(frozen=True)
class VersionSelection:
    """引用现有版本登记；ID包含论文身份和文件指纹，不按下载时间杜撰作者v1。"""

    id: str
    kind: str
    sha256: str
    version: str | None
    label: str

    @classmethod
    def from_record(cls, paper_id, row):
        """将受信登记行转换为不含路径的版本引用；同一文件在不同论文下有不同ID。"""
        key = hashlib.sha256(
            json.dumps([paper_id, row["kind"], row["sha256"]], separators=(",", ":")).encode()
        ).hexdigest()
        kind = {"arxiv": "arXiv预印本", "published": "公开发表文件"}.get(row["kind"], row["kind"])
        label = kind + (" · " + row["version"] if row["version"] else "（版本号未知）")
        return cls(key, row["kind"], row["sha256"], row["version"], label)

    def value(self):
        """返回可序列化的版本标识、种类、原版本号和展示名称。"""
        return dict(
            id=self.id, kind=self.kind, sha256=self.sha256, version=self.version, label=self.label
        )


class CollectionService:
    """在调用方短事务中完成一个集合操作；服务不提交、不重放文件或网络副作用。"""

    def __init__(self, db, user, enforce_auth=True):
        self.db, self.user, self.enforce_auth = db, user, enforce_auth
        self.repository = CollectionRepository(db)

    def owned(self, identity):
        """核对ID与所有者并返回工作区；不存在与越权统一返回404。"""
        identity = integer(identity, "论文集ID")
        row = self.repository.get(identity)
        if row is None or (
            self.enforce_auth and (not self.user or row["owner_id"] != self.user["id"])
        ):
            raise AccessError("论文集不存在或无权访问", 404)
        return row

    def check_revision(self, row, value):
        """校验预期修订号；格式错误抛ValueError，过期抛CollectionConflict。"""
        if integer(value, "工作区修订号", 0) != row["revision"]:
            raise CollectionConflict("论文集已发生变化，请刷新后核对，再重新保存")

    def list(self):
        """列出当前账号集合及服务端研究信息，不读取浏览器备注。"""
        return {
            "items": self.repository.list(self.user["id"] if self.user else None, self.enforce_auth)
        }

    def create(self, data):
        """校验名称/研究说明并创建空集合；所有者只从会话取得。"""
        name = text(data.get("name"), "论文集名称", 100, True)
        question = text(data.get("question", ""), "研究问题", 4000)
        scope = text(data.get("scope", ""), "范围条件", 2000)
        origin = text(data.get("origin", ""), "来源说明", 1000)
        description = text(data.get("description", ""), "论文集简介", DESCRIPTION_LIMIT)
        row = self.repository.create(
            self.user["id"] if self.user else None, name, question, scope, origin, self.now(),
            description=description,
        )
        return {"id": row["id"], "collection": row}

    def delete_preview(self, identity):
        """Return the impact of deleting an owned collection and pin it for confirmation."""
        if not self.user:
            raise AccessError()
        row = self.owned(identity)
        if row["owner_id"] != self.user["id"]:
            raise AccessError("论文集不存在或无权访问", 404)
        branches, history = self.repository.deletion_state(row["id"])
        values = [row["id"], row["owner_id"], row["revision"], row["branch_generation"],
                  branches, history]
        token = hashlib.sha256(json.dumps(values).encode("utf-8")).hexdigest()
        return dict(
            id=row["id"], name=row["name"], paper_count=row["paper_count"],
            branch_count=sum(branch[-1] is None for branch in branches),
            history_count=history[0], preview_token=token,
        )

    def delete(self, data):
        """Recheck the preview under the write lock and support an identical retry."""
        if not self.user:
            raise AccessError()
        identity = integer(data.get("collection_id"), "论文集ID")
        owner = self.user["id"]
        token = data.get("preview_token")
        deleted = self.repository.deleted_preview(owner, identity)
        if deleted and token == deleted:
            return dict(deleted=True, collection_id=identity)
        preview = self.delete_preview(identity)
        if token != preview["preview_token"]:
            raise CollectionConflict("论文集已发生变化，请重新查看删除范围")
        self.repository.delete(owner, identity, token)
        return dict(deleted=True, collection_id=identity)

    def edit(self, data):
        """按预期修订编辑研究信息；内容未变时不产生新修订。"""
        row = self.owned(data.get("collection_id"))
        self.check_revision(row, data.get("expected_revision"))
        values = (
            text(data.get("name"), "论文集名称", 100, True),
            text(data.get("question", ""), "研究问题", 4000),
            text(data.get("scope", ""), "范围条件", 2000),
            text(data.get("description", row["description"]), "论文集简介", DESCRIPTION_LIMIT),
        )
        changed = values != (row["name"], row["question"], row["scope"], row["description"])
        if changed:
            self.repository.edit(row["id"], *values, self.now())
        return {"saved": True, "changed": changed, "collection": self.repository.get(row["id"])}

    def versions(self, paper_id):
        """返回已核对论文对应的登记选项；没有文件时返回空列表，不猜测v1。"""
        return [
            VersionSelection.from_record(paper_id, r).value()
            for r in self.repository.versions(paper_id)
        ]

    def decorate(self, paper, with_versions=True):
        """为条目附加固定选择及登记状态；with_versions控制是否返回全部选项。"""
        evidence = json.loads(paper.pop("version_evidence") or "null")
        options = self.versions(paper["paper_id"]) if with_versions or evidence else []
        paper.update(
            selected_version_info=evidence,
            selected_version_registered=any(v["id"] == paper["selected_version"] for v in options),
            version=evidence["label"] if evidence else None,
        )
        if with_versions:
            paper["version_options"] = options
        return paper

    def workspace(self, identity, offset=0, limit=20, expected=None):
        """读取所有者工作区及最多100条成员；expected可用于拒绝过期读取。"""
        row = self.owned(identity)
        offset, limit = integer(offset, "起始位置", 0), integer(limit, "每页数量")
        if limit > 100:
            raise ValueError("每页最多100篇")
        if expected is not None:
            self.check_revision(row, expected)
        rows = [self.decorate(p) for p in self.repository.entries(row["id"], limit, offset)]
        return {
            "collection": row,
            "items": rows,
            "total": row["paper_count"],
            "offset": offset,
            "limit": limit,
        }

    def all_items(self, identity):
        """兼容旧清单导出，返回同一读取事务固定的研究信息和全部成员。"""
        row = self.owned(identity)
        return {
            "collection": row,
            "items": [self.decorate(p, False) for p in self.repository.entries(row["id"])],
        }

    def add(self, data):
        """将现有公共论文追加到本人集合；重复请求保留原备注和版本选择并返回changed=False。"""
        row = self.owned(data.get("collection_id"))
        # 检索页可能仍停留在切换前的分支。多分支时必须携带明确上下文，避免收藏串线。
        expected_branch = data.get("expected_branch_id")
        if (
            expected_branch is None
            and self.db.execute(
                "SELECT count(*) FROM collection_branches b WHERE collection_id=? AND NOT EXISTS(SELECT 1 FROM collection_branch_deletions d WHERE d.branch_id=b.id)", (row["id"],)
            ).fetchone()[0]
            > 1
        ):
            raise CollectionConflict("论文集有多个分支，请刷新并明确选择加入的研究分支")
        if expected_branch is not None and expected_branch != row["active_branch_id"]:
            raise CollectionConflict("活动分支已切换，请刷新后重新选择加入")
        if (
            data.get("expected_branch_generation") is not None
            and integer(data["expected_branch_generation"], "分支代数", 0)
            != row["branch_generation"]
        ):
            raise CollectionConflict("研究分支已发生切换，请刷新后重新加入")
        paper_id = text(data.get("paper_id"), "论文ID", 256, True)
        if not self.db.execute("SELECT 1 FROM papers WHERE paper_id=?", (paper_id,)).fetchone():
            raise ValueError("论文不存在，请刷新检索结果")
        # 旧检索接口只追加成员；重复追加不得重置已经选定的版本或备注。
        if data.get("expected_revision") is not None:
            self.check_revision(row, data["expected_revision"])
        changed = self.repository.add(row["id"], paper_id, self.now())
        return {"saved": True, "changed": changed, "collection": self.repository.get(row["id"])}

    def change_entry(self, data):
        """校验修订后编辑备注/版本或移出成员；在集合中即代表已加入。"""
        row = self.owned(data.get("collection_id"))
        paper_id = text(data.get("paper_id"), "论文ID", 256, True)
        entry = self.repository.entry(row["id"], paper_id)
        action = data.get("action", "edit")
        if action not in ("edit", "remove"):
            raise ValueError("条目操作无效")
        if not entry:
            if action == "remove":
                return {"saved": True, "changed": False, "collection": row}
            raise AccessError("论文集内没有这篇论文", 404)
        self.check_revision(row, data.get("expected_revision"))
        if action == "remove":
            self.repository.remove(row["id"], paper_id)
        else:
            # 成员关系就是已加入。保留旧列供历史核对，不再把筛选状态作为编辑项。
            # 旧页面若仍提交排除状态，应明确刷新，不能静默接受却产生另一种含义。
            if data.get("status", "included") != "included":
                raise ValueError("加入论文集即已纳入，无需筛选状态；请刷新页面，移除请使用移出操作")
            reason = text(data.get("reason", ""), "备注", 2000)
            key = data.get("selected_version")
            if key is not None and not isinstance(key, str):
                raise ValueError("选定版本无效")
            options = {v["id"]: v for v in self.versions(paper_id)}
            evidence = options.get(key)
            if key and evidence is None:
                # 已登记资产后来被回收时允许保留原选择，不能因此误选最新文件。
                if key != entry["selected_version"]:
                    raise ValueError("该版本不属于这篇论文或尚未登记，请刷新后选择")
                evidence = json.loads(entry["version_evidence"])
            key = key or None
            old = (entry["reason"], entry["selected_version"])
            if old == (reason, key):
                return {"saved": True, "changed": False, "collection": row}
            self.repository.save_entry(
                row["id"], paper_id, entry["status"], reason, key, evidence, self.now()
            )
        return {"saved": True, "changed": True, "collection": self.repository.get(row["id"])}

    @staticmethod
    def now():
        """生成带时区UTC时间，不根据浏览器时钟判断并发或版本。"""
        return datetime.now(timezone.utc).isoformat()
