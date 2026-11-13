"""命名用例：只创建任务和人工发布，不在事务内执行外部请求。"""

import json
import os
import re
import time
import uuid
from cryptography.fernet import InvalidToken
from .auth import require_admin, AccessError
from .collection_service import CollectionConflict, text, integer
from .credentials import _cipher
from .naming_prompts import (
    fingerprint, VERSION, MAX_INPUT_CHARS, MAX_OUTPUT_TOKENS,
    MAX_ESTIMATED_TASK_TOKENS, MAX_ATTEMPTS,
)
from .naming_repository import material, task_view, NamingRepository, sampling_policy
from .topic_service import TopicService

DEFAULT_MODEL = "deepseek-flash"


def configuration(db, database, secret=False):
    """后台Key优先于环境；模型同理，完整Key仅供服务端一次调用。"""
    row = NamingRepository(db).settings()
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    source = "环境变量" if key else "未配置"
    if row and row["encrypted_key"]:
        source = "管理员后台"
        if secret:
            try:
                key = _cipher(database).decrypt(row["encrypted_key"]).decode()
            except (InvalidToken, UnicodeDecodeError):
                raise ValueError(
                    "DeepSeekKey无法解密，请重新保存或检查配套主密钥"
                ) from None
        else:
            key = "configured"
    model = (
        row["model"]
        if row
        else os.environ.get("PAPERTRAIL_DEEPSEEK_MODEL", DEFAULT_MODEL)
    )
    value = dict(
        configured=bool(key),
        source=source,
        model=model,
        hint=row["hint"] if row and row["encrypted_key"] else ("••••" if key else ""),
        revision=row["revision"] if row else 0,
        prompt_version=VERSION,
        max_sample_count=sampling_policy()["maximum"],
        max_output_tokens=MAX_OUTPUT_TOKENS,
        max_attempts=MAX_ATTEMPTS,
        max_input_characters=MAX_INPUT_CHARS,
        max_estimated_task_tokens=MAX_ESTIMATED_TASK_TOKENS,
        sampling=sampling_policy(),
    )
    if secret:
        if key and not re.fullmatch(r"[A-Za-z0-9._~-]{10,512}", key):
            raise ValueError("DeepSeekKey格式无效，请检查配置")
        if not key:
            raise ValueError("请先在管理员后台配置DeepSeekKey，或设置DEEPSEEK_API_KEY")
        value["key"] = key
    return value


class NamingService:
    """管理员共用系统配置；所有发布操作保存人工修订且不修改分析成员。"""

    def __init__(self, db, database, user):
        if not user:
            raise AccessError()
        require_admin(user)
        self.db, self.database, self.user = db, database, user
        self.repository = NamingRepository(db)

    def settings(self):
        return configuration(self.db, self.database)

    def configure(self, data):
        """不因保存Key自动付费验证；并发配置要求最新修订号。"""
        current = self.settings()
        if data.get("expected_revision") != current["revision"]:
            raise CollectionConflict("模型配置已变化，请刷新后重新保存")
        action = data.get("action")
        if action not in ("save", "remove"):
            raise ValueError("未知模型配置操作")
        model = data.get("model", current["model"])
        if not isinstance(model, str) or not re.fullmatch(
            r"[A-Za-z0-9._:-]{1,100}", model
        ):
            raise ValueError("请填写有效模型名称")
        old = self.repository.settings()
        encrypted, hint = (old["encrypted_key"], old["hint"]) if old else (None, None)
        if action == "remove":
            encrypted, hint = None, None
        elif data.get("key"):
            key = data["key"]
            if not isinstance(key, str) or not re.fullmatch(
                r"[A-Za-z0-9._~-]{10,512}", key.strip()
            ):
                raise ValueError("Key需为10—512个字符，不得包含空白或换行")
            key = key.strip()
            encrypted = _cipher(self.database, create=True).encrypt(key.encode())
            hint = "••••" + key[-4:]
        self.repository.save_settings(
            encrypted, hint, model, current["revision"] + 1, time.time()
        )
        return dict(saved=True, message="配置已保存；未自动调用模型")

    def topic(self, job_id, number, check_inputs=False):
        """只有已完成且成员仍在库的分析允许生成与发布。"""
        topics = TopicService(self.db, self.user)
        job = topics.job(job_id)
        if job["state"] not in ("ready", "published"):
            raise ValueError("请先完成主题分析，再生成名称与简介")
        if check_inputs and topics.repository.input_missing(job_id):
            raise ValueError("分析输入已有论文被删除，请重新生成分析")
        number = integer(number, "主题编号", 0)
        row = self.repository.topic(job_id, number)
        if not row:
            raise AccessError("主题不存在", 404)
        return row

    def status(self, job_id, number):
        number = integer(number, "主题编号", 0)
        self.topic(job_id, number)
        rows = self.repository.tasks(job_id, number)
        publication = self.repository.publication(job_id, number)
        history = self.repository.revisions(job_id, number)
        return dict(
            items=[task_view(r) for r in rows],
            publication=dict(publication) if publication else None,
            history=history,
            sampling=sampling_policy(),
        )

    def task(self, identity):
        if not isinstance(identity, str) or not re.fullmatch("[a-f0-9]{32}", identity):
            raise AccessError("命名任务不存在", 404)
        row = self.repository.task(identity)
        if not row:
            raise AccessError("命名任务不存在", 404)
        return row

    def detail(self, identity):
        return task_view(self.task(identity), full=True)

    def generate(self, data):
        """冻结分层样本与提示词；同请求回执、同材料缓存，明确重新生成才另付费。"""
        from .data_lifecycle import require_idle

        require_idle(self.db)
        topic = self.topic(data.get("job_id"), data.get("topic_no"), check_inputs=True)
        token = data.get("request_token")
        if not isinstance(token, str) or not re.fullmatch(
            r"[A-Za-z0-9_-]{8,100}", token
        ):
            raise ValueError("请求标识无效，请刷新后重试")
        old = self.repository.request_task(self.user["id"], token)
        if old:
            if old["job_id"] != topic["job_id"] or old["topic_no"] != topic["topic_no"]:
                raise CollectionConflict("请求标识已用于另一组论文")
            return dict(task=task_view(old), reused=True)
        settings = self.settings()
        if not settings["configured"]:
            raise ValueError("请先配置DeepSeekKey，再生成名称与简介")
        pending = self.repository.pending(topic["job_id"], topic["topic_no"])
        if pending:
            return dict(task=task_view(pending), reused=True)
        snapshot = material(self.db, topic["job_id"], topic["topic_no"])
        if not snapshot["papers"]:
            raise ValueError("该组没有可用论文材料，不能生成命名")
        digest, frozen = fingerprint(snapshot, settings["model"])
        if not data.get("force"):
            cached = self.repository.cached(digest, topic["job_id"], topic["topic_no"])
            if cached:
                return dict(task=task_view(cached), reused=True)
        if self.repository.queue_count() >= 30:
            raise ValueError("已有30项命名待处理，请等待或取消部分任务")
        now, identity = time.time(), uuid.uuid4().hex
        self.repository.insert_task(
            identity,
            topic,
            self.user["id"],
            token,
            digest,
            settings["model"],
            VERSION,
            frozen,
            now,
        )
        return dict(task=task_view(self.task(identity)), reused=False)

    def cancel(self, data):
        """取消阻止后续重试和结果落库；已发送的API请求不能保证退费。"""
        row = self.task(data.get("id"))
        self.repository.cancel(row["id"], time.time())
        return dict(saved=True)

    def publish(self, data):
        """名称单独修订，乐观锁防止旧弹框覆盖其他管理员；不重写Spark结果。"""
        from .data_lifecycle import require_idle

        require_idle(self.db)
        row = self.task(data.get("id"))
        self.topic(row["job_id"], row["topic_no"], check_inputs=True)
        if row["state"] != "ready":
            raise ValueError("只有生成完成的命名任务可以发布")
        result = json.loads(row["result"])
        if result["status"] == "insufficient_evidence":
            raise ValueError("模型证据不足，请先补充材料或重新聚类")
        label = text(data.get("label"), "论文集名称", 100, True)
        summary = text(data.get("summary"), "论文集简介", 1000, True)
        old = self.repository.publication(row["job_id"], row["topic_no"])
        # 完全相同的请求重复提交视为成功；其他旧修订均要求重新核对。
        revision = old["revision"] if old else 0
        if data.get("expected_revision") != revision:
            last = self.repository.revision_task(
                row["job_id"], row["topic_no"], revision
            )
            if (
                old
                and old["label"] == label
                and old["summary"] == summary
                and last
                and last[0] == row["id"]
            ):
                return dict(saved=True, revision=revision)
            raise CollectionConflict("名称或简介已被修改，请刷新后重新核对")
        revision += 1
        self.repository.publish(
            row, revision, label, summary, self.user["id"], time.time()
        )
        return dict(saved=True, revision=revision)
