"""集合历史用例：固定书目、线性追加、解释差异，以及保留当前整理的安全恢复。"""

import hashlib
import json
import re
import uuid

from . import admin_store
from .auth import AccessError
from .collection_service import CollectionService, CollectionConflict, integer, text
from .collection_history_repository import CollectionHistoryRepository

MAX_ITEMS = 10000
PROFILE = ("name", "question", "scope", "origin", "description")
BIB_FIELDS = (
    "paper_id",
    "title",
    "year",
    "publication_date",
    "doi",
    "authors",
    "venue",
    "abstract",
    "topic",
    "source_record_id",
)


def canonical(value):
    """固定排序与编码；指纹表示完整内容，不以题名或抓取时间充当身份。"""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fingerprint(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def digest_profile(profile):
    """An empty description has the same meaning as a pre-upgrade profile."""
    return {k: v for k, v in profile.items() if k != "description" or v}


def content_digest(profile, items):
    """加入时间不参与内容比较；同成员/备注/版本/书目不因重加或重试产生无意义提交。"""
    return fingerprint(
        dict(
            profile=digest_profile(profile),
            items=[
                {k: v for k, v in p.items() if k != "added_at"}
                for p in sorted(items, key=lambda p: p["paper_id"])
            ],
        )
    )


def private_digest(profile, items):
    """恢复只比较私人整理；公共书目更正不能被误报为可回滚的个人修改。"""
    return fingerprint(
        dict(
            profile=digest_profile(profile),
            items=[
                {k: p[k] for k in ("paper_id", "note", "selected_version", "version")}
                for p in sorted(items, key=lambda p: p["paper_id"])
            ],
        )
    )


def summary(commit):
    """只返回历史目录需要的字段，不泄露本机文件路径或其他用户数据。"""
    if not commit:
        return None
    return {
        k: commit.get(k)
        for k in (
            "id",
            "number",
            "parent_id",
            "restored_from",
            "message",
            "created",
            "workspace_revision",
            "digest",
            "item_count",
            "parent_number",
            "merge_parent_number",
            "merge_parent_id",
            "merge_base_id",
            "created_branch_name",
            "created_branch_id",
        )
    }


class CollectionHistoryService:
    """由HTTP调用方开启一致读或短写事务；服务内部不提交、不访问外部来源和文件。"""

    def __init__(self, db, user, enforce_auth=True):
        self.db = db
        self.collections = CollectionService(db, user, enforce_auth)
        self.repository = CollectionHistoryRepository(db)

    def commit(self, collection_id, identity):
        """查找属于当前集合的历史；不存在与跨集合访问统一404。"""
        if not isinstance(identity, str) or not re.fullmatch("[a-f0-9]{32}", identity):
            raise AccessError("历史记录不存在或无权访问", 404)
        row = self.repository.get(collection_id, identity)
        if not row:
            raise AccessError("历史记录不存在或无权访问", 404)
        return row

    def capture(self, row):
        """从同一事务固定成员及有效书目；只读该集合，不扫描整库，不复制PDF。"""
        if row["paper_count"] > MAX_ITEMS:
            raise ValueError(
                f"单个论文集历史保存最多{MAX_ITEMS}篇，请按研究问题拆分论文集"
            )
        items = []
        for p in self.collections.repository.entries(row["id"]):
            book = admin_store.effective_paper(self.db, p)
            metadata = {k: book.get(k) for k in BIB_FIELDS}
            items.append(
                dict(
                    paper_id=p["paper_id"],
                    added_at=p["added_at"],
                    note=p["entry_reason"],
                    selected_version=p["selected_version"],
                    version=(
                        json.loads(p["version_evidence"])
                        if p["version_evidence"]
                        else None
                    ),
                    metadata=metadata,
                    metadata_hash=fingerprint(metadata),
                )
            )
        profile = {k: row[k] for k in PROFILE}
        return profile, items

    def list(self, identity, offset=0, limit=20, scope="active"):
        """分页列出历史；修改提示仅表示私人整理，不把书目后台变化误称为已保存。"""
        row = self.collections.owned(identity)
        offset, limit = self.page(offset, limit)
        if scope not in ("active", "all"):
            raise ValueError("请选择全部分支或当前分支历史")
        records, total = self.repository.list(row["id"], offset, limit, scope)
        head = self.repository.head(row["id"])
        return dict(
            collection=row,
            items=[summary(c) for c in records],
            head=summary(head),
            total=total,
            offset=offset,
            limit=limit,
            has_workspace_changes=not head or head["saved_revision"] != row["revision"],
            scope=scope,
            branches=self.repository.branch_heads(row["id"]),
        )

    @staticmethod
    def page(offset, limit):
        offset, limit = integer(offset, "起始位置", 0), integer(limit, "每页数量")
        if limit > 100:
            raise ValueError("每页最多100条")
        return offset, limit

    def snapshot(self, identity, commit_id, offset=0, limit=20, all_items=False):
        """历史详情/导出只读取保存时书目；公共论文被回收后仍可查阅。"""
        row = self.collections.owned(identity)
        commit = self.commit(row["id"], commit_id)
        offset, limit = self.page(offset, limit)
        entries = self.repository.entries(
            commit["id"], 0 if all_items else offset, None if all_items else limit
        )
        items = []
        for p in entries:
            items.append(
                {
                    **p["metadata"],
                    "added_at": p["added_at"],
                    "entry_reason": p["note"],
                    "selected_version": p["selected_version"],
                    "selected_version_info": p["version"],
                    "version": p["version"]["label"] if p["version"] else None,
                    "metadata_hash": p["metadata_hash"],
                }
            )
        count, ids = self.repository.missing(commit["id"])
        return dict(
            collection={**json.loads(commit["profile_json"]), "id": row["id"]},
            commit=summary(commit),
            items=items,
            total=commit["item_count"],
            offset=0 if all_items else offset,
            limit=len(items) if all_items else limit,
            missing_count=count,
            missing_ids=ids,
        )

    def compare(self, identity, from_id, to_id="current", offset=0, limit=20):
        """比较指定历史与当前或另一历史；分别解释成员、备注、文件版本和书目变化。"""
        row = self.collections.owned(identity)
        before = self.commit(row["id"], from_id)
        a_profile = json.loads(before["profile_json"])
        a = self.repository.entries(before["id"])
        if to_id == "current":
            b_profile, b = self.capture(row)
            target = dict(
                id="current", label="当前整理", workspace_revision=row["revision"]
            )
        else:
            after = self.commit(row["id"], to_id)
            b_profile = json.loads(after["profile_json"])
            b = self.repository.entries(after["id"])
            target = dict(id=after["id"], label="K" + str(after["number"]))
        offset, limit = self.page(offset, limit)
        changes, counts = self.changes(a, b)
        names = dict(
            name="论文集名称", question="研究问题", scope="范围条件", origin="来源说明",
            description="论文集简介",
        )
        return dict(
            collection=row,
            source=summary(before),
            target=target,
            counts=counts,
            profile_changes=[
                dict(field=k, label=names[k], before=a_profile.get(k, ""), after=b_profile.get(k, ""))
                for k in PROFILE
                if a_profile.get(k, "") != b_profile.get(k, "")
            ],
            items=changes[offset : offset + limit],
            total=len(changes),
            offset=offset,
            limit=limit,
        )

    @staticmethod
    def changes(before, after):
        """稳定身份匹配，题名更正只算书目修改，不产生移出后又新增的假变化。"""
        a = {p["paper_id"]: p for p in before}
        b = {p["paper_id"]: p for p in after}
        changes = []
        counts = dict(added=0, removed=0, modified=0)
        for key in sorted(a.keys() | b.keys()):
            x, y = a.get(key), b.get(key)
            kind = "added" if x is None else "removed" if y is None else "modified"
            fields = []
            if x and y:
                if x["note"] != y["note"]:
                    fields.append("note")
                if (x["selected_version"], x["version"]) != (
                    y["selected_version"],
                    y["version"],
                ):
                    fields.append("version")
                if x["metadata_hash"] != y["metadata_hash"]:
                    fields.append("metadata")
                if not fields:
                    continue

            def short(p):
                return (
                    None
                    if p is None
                    else dict(
                        title=p["metadata"].get("title"),
                        note=p["note"],
                        version=p["version"]["label"] if p["version"] else None,
                        metadata_hash=p["metadata_hash"],
                    )
                )

            counts[kind] += 1
            changes.append(
                dict(
                    paper_id=key,
                    title=(y or x)["metadata"].get("title"),
                    kind=kind,
                    fields=fields,
                    metadata_changes=[
                        dict(
                            field=k,
                            before=x["metadata"].get(k),
                            after=y["metadata"].get(k),
                        )
                        for k in BIB_FIELDS
                        if x and y and x["metadata"].get(k) != y["metadata"].get(k)
                    ],
                    before=short(x),
                    after=short(y),
                )
            )
        return changes, counts

    def request_context(self, data, action):
        """授权在重放前完成；相同token只能对应同一完整意图，网络重试可返回原结果。"""
        row = self.collections.owned(data.get("collection_id"))
        token = data.get("request_token")
        if not isinstance(token, str) or not re.fullmatch(
            "[A-Za-z0-9_-]{8,100}", token
        ):
            raise ValueError("保存请求标识无效，请刷新后重试")
        expected = integer(data.get("expected_revision"), "工作区修订号", 0)
        message = text(data.get("message", ""), "保存说明", 500, True)
        intent = dict(
            action=action,
            revision=expected,
            message=message,
            target=data.get("commit_id") if action == "restore" else None,
        )
        digest = fingerprint(intent)
        prior = self.repository.request(row["id"], token)
        if prior:
            if prior["request_hash"] != digest:
                raise CollectionConflict("此请求标识已用于其他内容，请刷新后重新操作")
            return row, token, digest, json.loads(prior["result_json"])
        self.collections.check_revision(row, expected)
        return row, token, digest, None

    def append(
        self,
        row,
        profile,
        items,
        message,
        restored_from=None,
        second_parent=None,
        merge_base=None,
    ):
        """追加到当前分支head；序号在整个集合递增，第二父记录合入来源，不改旧提交。"""
        head = self.repository.head(row["id"])
        c = dict(
            id=uuid.uuid4().hex,
            collection_id=row["id"],
            number=self.db.execute(
                "SELECT coalesce(max(number),0)+1 FROM collection_commits WHERE collection_id=?",
                (row["id"],),
            ).fetchone()[0],
            parent_id=head["id"] if head else None,
            parent_number=head["number"] if head else None,
            merge_parent_number=(
                self.repository.get(row["id"], second_parent)["number"]
                if second_parent
                else None
            ),
            restored_from=restored_from,
            merge_parent_id=second_parent,
            merge_base_id=merge_base,
            created_branch_name=row.get("active_branch_name"),
            message=message,
            created=self.collections.now(),
            workspace_revision=row["revision"],
            profile_json=canonical(profile),
            digest=content_digest(profile, items),
            item_count=len(items),
        )
        self.repository.insert(c, items)
        return c

    def save(self, data):
        """保存整个当前整理；相同内容不堆叠历史，相同请求重放返回第一次结果。"""
        row, token, digest, prior = self.request_context(data, "save")
        if prior is not None:
            return prior
        profile, items = self.capture(row)
        head = self.repository.head(row["id"])
        changed = not head or head["digest"] != content_digest(profile, items)
        if changed:
            head = self.append(row, profile, items, data["message"].strip())
        else:
            self.repository.mark_saved(row["id"], head["id"], row["revision"])
        result = dict(
            saved=True, changed=bool(changed), commit=summary(head), collection=row
        )
        self.repository.remember(row["id"], token, digest, result)
        return result

    def restore_preview(self, identity, commit_id):
        """只读预览恢复影响与缺失成员，不预先改动工作区或创建保护记录。"""
        row = self.collections.owned(identity)
        target = self.commit(row["id"], commit_id)
        profile, items = self.capture(row)
        head = self.repository.head(row["id"])
        target_items = self.repository.entries(target["id"])
        changes, counts = self.changes(items, target_items)
        book_differences = sum("metadata" in p["fields"] for p in changes)
        counts["modified"] = sum(
            p["kind"] == "modified"
            and any(f in ("note", "version") for f in p["fields"])
            for p in changes
        )
        no_change = private_digest(profile, items) == private_digest(
            json.loads(target["profile_json"]), target_items
        )
        missing, ids = self.repository.missing(target["id"])
        current_digest = content_digest(profile, items)
        return dict(
            collection=row,
            target=summary(target),
            counts=counts,
            missing_count=missing,
            missing_ids=ids,
            will_preserve_current=(not head or head["digest"] != current_digest)
            and not no_change,
            no_change=no_change,
            metadata_differences=book_differences,
            profile_changed=digest_profile(profile) != digest_profile(json.loads(target["profile_json"])),
        )

    def restore(self, data):
        """恢复为新历史；未保存整理先生成保护记录，缺失公共成员时整次拒绝并回滚。"""
        row, token, digest, prior = self.request_context(data, "restore")
        if prior is not None:
            return prior
        target = self.commit(row["id"], data.get("commit_id"))
        missing, _ = self.repository.missing(target["id"])
        if missing:
            raise ValueError(
                f"有{missing}篇论文已从公共库移除，请先在数据管理中恢复；仍可查看和导出该历史"
            )
        profile, items = self.capture(row)
        head = self.repository.head(row["id"])
        current_digest = content_digest(profile, items)
        preserved = None
        if private_digest(profile, items) == private_digest(
            json.loads(target["profile_json"]), self.repository.entries(target["id"])
        ):
            result = dict(
                saved=True,
                changed=False,
                commit=summary(head),
                collection=row,
                preserved=None,
            )
        else:
            if not head or head["digest"] != current_digest:
                preserved = self.append(row, profile, items, "恢复前自动保存当前整理")
            profile = json.loads(target["profile_json"])
            items = self.repository.entries(target["id"])
            self.repository.restore_workspace(
                row["id"], profile, items, self.collections.now()
            )
            row = self.collections.owned(row["id"])
            restored = self.append(
                row, profile, items, data["message"].strip(), target["id"]
            )
            result = dict(
                saved=True,
                changed=True,
                commit=summary(restored),
                collection=row,
                preserved=summary(preserved),
            )
        self.repository.remember(row["id"], token, digest, result)
        return result
