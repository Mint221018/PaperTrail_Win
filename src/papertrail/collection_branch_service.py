"""研究分支用例：保留独立整理，预览三方合并，确认时原子写入两父历史。"""

import json
import re

from .auth import AccessError
from .collection_service import CollectionConflict, integer, text
from .collection_history_service import (
    CollectionHistoryService,
    content_digest,
    private_digest,
    fingerprint,
    summary,
    MAX_ITEMS,
)
from .collection_branch_repository import CollectionBranchRepository
from .collection_merge import ancestors, common_base, three_way


def branch_digest(profile, items):
    """论文集名称共用，不因另一分支更名把本分支标成未保存笔记。"""
    return private_digest({**profile, "name": ""}, items)


class CollectionBranchService:
    """所有操作使用调用方的事务；不请求外部来源、不复制论文原文。"""

    def __init__(self, db, user, enforce_auth=True):
        self.db = db
        self.history = CollectionHistoryService(db, user, enforce_auth)
        self.collections = self.history.collections
        self.repository = CollectionBranchRepository(db)

    def branch(self, collection_id, identity):
        """核对分支归属；外部ID与跨集合访问统一404。"""
        if not isinstance(identity, str) or not re.fullmatch("[a-f0-9]{32}", identity):
            raise AccessError("研究分支不存在或无权访问", 404)
        row = self.repository.get(collection_id, identity)
        if not row:
            raise AccessError("研究分支不存在或无权访问", 404)
        return row

    def list(self, identity):
        """只返回分支目录与缺失提示；不在集合首页载入所有分支的全文书目。"""
        row = self.collections.owned(identity)
        head = self.history.repository.head(row["id"])
        items = []
        for b in self.repository.list(row["id"]):
            active = b["id"] == row["active_branch_id"]
            saved = (
                self.history.repository.get(row["id"], b["head_id"])
                if b["head_id"]
                else None
            )
            items.append(
                dict(
                    id=b["id"],
                    name=b["name"],
                    active=active,
                    is_main=b["name_key"] == "主线",
                    head=summary(saved),
                    paper_count=row["paper_count"] if active else b["parked_count"],
                    missing_count=0 if active else b["missing_count"],
                    has_draft_changes=(
                        (not head or head["saved_revision"] != row["revision"])
                        if active
                        else bool(b["draft_dirty"])
                    ),
                )
            )
        return dict(collection=row, items=items)

    def context(self, data, action, intent):
        """先鉴权，再重放同一意图的回执；新请求才检查全局递增修订，旧标签页不能串分支。"""
        row = self.collections.owned(data.get("collection_id"))
        token = data.get("request_token")
        if not isinstance(token, str) or not re.fullmatch(
            "[A-Za-z0-9_-]{8,100}", token
        ):
            raise ValueError("请求标识无效，请刷新后重试")
        expected = integer(data.get("expected_revision"), "工作区修订号", 0)
        digest = fingerprint(dict(action=action, revision=expected, intent=intent))
        prior = self.history.repository.request(row["id"], token)
        if prior:
            if prior["request_hash"] != digest:
                raise CollectionConflict("此请求标识已用于其他内容，请刷新后重新操作")
            return row, token, digest, json.loads(prior["result_json"])
        self.collections.check_revision(row, expected)
        return row, token, digest, None

    def remember(self, row, token, digest, result):
        """与分支指针、停放整理和合并历史一并提交，网络重试返回原结果。"""
        self.history.repository.remember(row["id"], token, digest, result)
        return result

    def park_current(self, row):
        """停放活动分支的完整当前整理；不强迫用户先提交，也不丢弃尚未提交的笔记。"""
        profile, items = self.history.capture(row)
        head = self.history.repository.head(row["id"])
        dirty = not head or branch_digest(profile, items) != branch_digest(
            json.loads(head["profile_json"]),
            self.history.repository.entries(head["id"]),
        )
        self.repository.park(
            row["active_branch_id"],
            profile,
            items,
            head["id"] if head else None,
            dirty,
            self.collections.now(),
        )

    def activate(self, row, target):
        """载入目标前核对所有公共成员；任一步失败，调用事务回滚停放、指针和成员变动。"""
        profile = json.loads(target["draft_profile_json"] or "null")
        items = self.repository.entries(target["id"])
        if profile is None:
            raise ValueError("此分支尚未保存可切换的整理，请刷新后核对")
        missing = self.repository.missing_ids(items)
        if missing:
            raise ValueError(
                f"此分支有{len(missing)}篇论文已从公共库移除，请先在数据管理中恢复"
            )
        self.park_current(row)
        self.repository.activate(row["id"], target["id"])
        # 集合名称共用；研究问题/范围/来源说明随分支独立保存。
        profile["name"] = row["name"]
        self.history.repository.restore_workspace(
            row["id"], profile, items, self.collections.now()
        )
        current = self.collections.owned(row["id"])
        if target["head_id"]:
            head = self.history.commit(row["id"], target["head_id"])
            clean = branch_digest(profile, items) == branch_digest(
                json.loads(head["profile_json"]),
                self.history.repository.entries(head["id"]),
            )
            self.history.repository.mark_saved(
                row["id"], head["id"], current["revision"] if clean else -1
            )
        else:
            self.db.execute(
                "DELETE FROM collection_history_heads WHERE collection_id=?",
                (row["id"],),
            )
        # 活动整理只保留一份真值；旧停放副本清空，避免移出后还暗存过期的草稿。
        self.db.execute(
            "DELETE FROM collection_branch_items WHERE branch_id=?", (target["id"],)
        )
        self.db.execute(
            "UPDATE collection_branches SET draft_profile_json=NULL,draft_dirty=0 WHERE id=?",
            (target["id"],),
        )
        return current

    def create(self, data):
        """从明确保存阶段创建，可选择立即切换；重复请求不得重复建分支。"""
        name = text(data.get("name"), "分支名称", 60, True)
        if any(ord(char) < 32 or ord(char) == 127 for char in name):
            raise ValueError("分支名称不能包含换行或控制字符")
        checkout = data.get("checkout", True)
        if not isinstance(checkout, bool):
            raise ValueError("是否切换须为布尔值")
        intent = dict(name=name, commit_id=data.get("commit_id"), checkout=checkout)
        row, token, digest, prior = self.context(data, "branch-create", intent)
        if prior is not None:
            return prior
        commit = self.history.commit(row["id"], data.get("commit_id"))
        if self.db.execute(
            "SELECT 1 FROM collection_branches WHERE collection_id=? AND name_key=?",
            (row["id"], name.casefold()),
        ).fetchone():
            raise ValueError("该分支名称已存在，请换一个名称")
        profile = json.loads(commit["profile_json"])
        profile["name"] = row["name"]
        identity = self.repository.create(
            row["id"],
            name,
            commit["id"],
            profile,
            self.history.repository.entries(commit["id"]),
            self.collections.now(),
        )
        if checkout:
            row = self.activate(row, self.branch(row["id"], identity))
        return self.remember(
            row,
            token,
            digest,
            dict(saved=True, changed=True, branch_id=identity, collection=row),
        )

    def switch(self, data):
        """原子切换研究分支；停放未提交整理，已有历史、公共论文与文件保持原样。"""
        row, token, digest, prior = self.context(
            data, "branch-switch", dict(branch_id=data.get("branch_id"))
        )
        if prior is not None:
            return prior
        target = self.branch(row["id"], data.get("branch_id"))
        changed = target["id"] != row["active_branch_id"]
        if changed:
            row = self.activate(row, target)
        return self.remember(
            row, token, digest, dict(saved=True, changed=changed, collection=row)
        )

    def delete_preview(self, identity, branch_id):
        """只读说明删除范围；指纹覆盖分支状态和其他保存位置，确认前必须重新核对。"""
        row = self.collections.owned(identity)
        target = self.branch(row["id"], branch_id)
        if target["name_key"] == "主线":
            raise ValueError("主线是论文集的主分支，不能删除")
        if target["id"] == row["active_branch_id"]:
            raise ValueError("不能删除当前分支，请先切换到主线或其他分支")
        branches = self.repository.list(row["id"])
        graph = self.repository.graph(row["id"])
        elsewhere = set()
        for other in branches:
            if other["id"] != target["id"] and other["head_id"]:
                elsewhere.update(ancestors(graph, other["head_id"]))
        unique = (
            ancestors(graph, target["head_id"]) - elsewhere
            if target["head_id"]
            else set()
        )
        pin = fingerprint(
            dict(
                revision=row["revision"],
                active=row["active_branch_id"],
                generation=row["branch_generation"],
                target=target["id"],
                heads=[
                    (b["id"], b["head_id"], b["updated"], b["draft_dirty"])
                    for b in branches
                ],
            )
        )
        return dict(
            collection=row,
            branch=dict(id=target["id"], name=target["name"]),
            paper_count=next(
                b["parked_count"] for b in branches if b["id"] == target["id"]
            ),
            has_unsaved_changes=bool(target["draft_dirty"]),
            exclusive_stages=len(unique),
            preview_token=pin,
        )

    def delete(self, data):
        """经预览和名称确认后删除分支整理；同请求重试返回原回执，不伤及两父历史。"""
        intent = dict(
            branch_id=data.get("branch_id"),
            preview=data.get("preview_token"),
            confirmation_name=data.get("confirmation_name"),
        )
        row, token, digest, prior = self.context(data, "branch-delete", intent)
        if prior is not None:
            return prior
        preview = self.delete_preview(row["id"], data.get("branch_id"))
        if data.get("preview_token") != preview["preview_token"]:
            raise CollectionConflict("分支状态已变化，请重新查看删除范围后确认")
        if data.get("confirmation_name") != preview["branch"]["name"]:
            raise ValueError("请输入完整分支名称以确认删除")
        self.repository.retire(
            self.branch(row["id"], data.get("branch_id")), self.collections.now()
        )
        return self.remember(
            row,
            token,
            digest,
            dict(deleted=True, branch_id=preview["branch"]["id"], collection=row),
        )

    def plan(self, identity, source_id, resolutions=None, expected_token=None):
        """在一致读取中重算合并计划；未保存的来源分支必须先保存，绝不悄悄漏合笔记。"""
        row = self.collections.owned(identity)
        source = self.branch(row["id"], source_id)
        if source["id"] == row["active_branch_id"]:
            raise ValueError("请选择另一个研究分支合入当前分支")
        ours = self.history.repository.head(row["id"])
        profile, items = self.history.capture(row)
        # 在解释冲突选择前核对预览，来源已变化时返回409，而不是把旧冲突ID误报为格式错误。
        pin = fingerprint(
            dict(
                collection_id=row["id"],
                branch_id=row["active_branch_id"],
                generation=row["branch_generation"],
                revision=row["revision"],
                ours=ours["id"] if ours else None,
                current=content_digest(profile, items),
                source=source["id"],
                source_head=source["head_id"],
                source_updated=source["updated"],
                source_dirty=source["draft_dirty"],
            )
        )
        if expected_token is not None and pin != expected_token:
            raise CollectionConflict("分支或整理已变化，请重新预览；现有内容未被覆盖")
        if source["draft_dirty"]:
            raise ValueError(
                "合入分支还有尚未保存为历史的整理，请先切换到该分支并保存研究阶段"
            )
        if not source["head_id"]:
            raise ValueError("合入分支尚未保存研究阶段")
        if not ours:
            raise ValueError("请先保存当前分支的第一个研究阶段")
        theirs = self.history.commit(row["id"], source["head_id"])
        graph = self.repository.graph(row["id"])
        base_id = common_base(graph, ours["id"], theirs["id"])
        base = self.history.commit(row["id"], base_id)
        already = theirs["id"] in ancestors(graph, ours["id"])
        if already:
            if resolutions:
                raise ValueError("该分支历史已合入，无需处理冲突")
            merged = dict(profile=profile, items=items, conflicts=[], unresolved=0)
        else:
            merged = three_way(
                json.loads(base["profile_json"]),
                self.history.repository.entries(base_id),
                profile,
                items,
                json.loads(theirs["profile_json"]),
                self.history.repository.entries(theirs["id"]),
                resolutions,
            )
        if len(merged["items"]) > MAX_ITEMS:
            raise ValueError(f"合并后超过单集合{MAX_ITEMS}篇上限，请按研究问题拆分")
        preserve = not already and content_digest(profile, items) != ours["digest"]
        mode = (
            "up_to_date"
            if already
            else (
                "fast_forward"
                if not preserve and ours["id"] in ancestors(graph, theirs["id"])
                else "merge"
            )
        )
        changes, counts = self.history.changes(items, merged["items"])
        counts["modified"] = sum(
            c["kind"] == "modified"
            and any(f in ("note", "version") for f in c["fields"])
            for c in changes
        )
        changes = [
            c
            for c in changes
            if c["kind"] != "modified"
            or any(f in ("note", "version") for f in c["fields"])
        ]
        return dict(
            collection=row,
            source=source,
            ours=ours,
            theirs=theirs,
            base=base,
            mode=mode,
            preview_token=pin,
            preserve=preserve,
            current_profile=profile,
            current_items=items,
            merged=merged,
            changes=changes,
            counts=counts,
            missing=self.repository.missing_ids(merged["items"]),
        )

    def response(self, plan, offset=0, limit=20):
        """分页输出冲突与最终成员差异，不向客户端传文件路径或整个分支书目。"""
        offset, limit = self.history.page(offset, limit)
        m = plan["merged"]
        row = plan["collection"]
        labels = {"question": "研究问题", "scope": "范围条件", "origin": "来源说明"}
        return dict(
            collection=row,
            source=dict(id=plan["source"]["id"], name=plan["source"]["name"]),
            ours=summary(plan["ours"]),
            theirs=summary(plan["theirs"]),
            base=summary(plan["base"]),
            mode=plan["mode"],
            preview_token=plan["preview_token"],
            will_preserve_current=plan["preserve"],
            counts=plan["counts"],
            result_count=len(m["items"]),
            conflict_count=len(m["conflicts"]),
            unresolved_count=m["unresolved"],
            conflicts=m["conflicts"][offset : offset + limit],
            changes=plan["changes"][offset : offset + limit],
            change_total=len(plan["changes"]),
            offset=offset,
            limit=limit,
            profile_changes=[
                dict(
                    field=k,
                    label=labels[k],
                    before=plan["current_profile"][k],
                    after=m["profile"][k],
                )
                for k in labels
                if plan["current_profile"][k] != m["profile"][k]
            ],
            missing_count=len(plan["missing"]),
            missing_ids=plan["missing"][:20],
        )

    def preview(self, identity, source_id, offset=0, limit=20):
        """只读获取自动结果和待核对冲突；取消预览不会改变分支。"""
        return self.response(self.plan(identity, source_id), offset, limit)

    def checked_plan(self, data):
        """重算并核对用户看过的预览，防止另一标签页修改来源后仍确认旧结果。"""
        row = self.collections.owned(data.get("collection_id"))
        self.collections.check_revision(row, data.get("expected_revision"))
        token = data.get("preview_token")
        if not isinstance(token, str) or not re.fullmatch("[a-f0-9]{64}", token):
            raise ValueError("合并预览标识无效，请重新预览")
        return self.plan(
            row["id"],
            data.get("source_branch_id"),
            data.get("resolutions", {}),
            expected_token=token,
        )

    def check(self, data):
        """核对全部冲突选择并生成最终预览，仍不写入；允许分页查阅最终变动。"""
        plan = self.checked_plan(data)
        if plan["merged"]["unresolved"]:
            raise ValueError(
                f"还有{plan['merged']['unresolved']}项冲突未处理，请逐项选择"
            )
        return self.response(plan, data.get("offset", 0), data.get("limit", 20))

    def merge(self, data):
        """确认合并：复核预览、公共成员及冲突，保护当前整理，再快进或写两父提交。"""
        message = text(data.get("message", "合并研究分支"), "合并说明", 500, True)
        intent = dict(
            source=data.get("source_branch_id"),
            preview=data.get("preview_token"),
            resolutions=data.get("resolutions", {}),
            message=message,
        )
        row, token, digest, prior = self.context(data, "branch-merge", intent)
        if prior is not None:
            return prior
        plan = self.checked_plan(data)
        if plan["merged"]["unresolved"]:
            raise ValueError("仍有未处理冲突，不能合并")
        if plan["missing"]:
            raise ValueError(
                f"合并结果有{len(plan['missing'])}篇论文不在公共库，请先恢复公共数据或重新处理冲突"
            )
        preserved = None
        head = plan["ours"]
        if plan["mode"] != "up_to_date":
            if plan["preserve"]:
                preserved = self.history.append(
                    row,
                    plan["current_profile"],
                    plan["current_items"],
                    "合并前自动保存当前整理",
                )
            self.history.repository.restore_workspace(
                row["id"],
                plan["merged"]["profile"],
                plan["merged"]["items"],
                self.collections.now(),
            )
            row = self.collections.owned(row["id"])
            if plan["mode"] == "fast_forward":
                head = plan["theirs"]
                self.history.repository.mark_saved(
                    row["id"], head["id"], row["revision"]
                )
            else:
                # 新合并提交以当前有效公共书目固定结果，旧阶段的书目不被覆盖。
                profile, items = self.history.capture(row)
                head = self.history.append(
                    row,
                    profile,
                    items,
                    message,
                    second_parent=plan["theirs"]["id"],
                    merge_base=plan["base"]["id"],
                )
        return self.remember(
            row,
            token,
            digest,
            dict(
                saved=True,
                changed=plan["mode"] != "up_to_date",
                mode=plan["mode"],
                commit=summary(head),
                preserved=summary(preserved),
                collection=row,
                counts=plan["counts"],
            ),
        )
