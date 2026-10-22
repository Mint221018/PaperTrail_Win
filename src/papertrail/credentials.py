"""账户级外部凭据：密文入库、本机主密钥独立保存，公开接口绝不回传Key。"""

import hashlib
import os
import re
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from .store import connect


@dataclass(frozen=True)
class Credential:
    """单次请求使用的凭据快照；repr不输出秘密，scope标识真实共享预算。"""

    key: str | None = field(repr=False)
    scope: str
    label: str
    revision: str | None = None


def initialize(db):
    """只在服务初始化建表；验证结果与凭据修订对应，避免旧验证覆盖新Key。"""
    db.execute(
        """CREATE TABLE IF NOT EXISTS provider_credentials(
        user_id INTEGER PRIMARY KEY REFERENCES accounts(id),encrypted_key BLOB NOT NULL,
        hint TEXT NOT NULL,revision TEXT NOT NULL,updated REAL NOT NULL,
        verification TEXT NOT NULL DEFAULT 'not_verified',verified_at REAL,checked_at REAL)"""
    )


def _cipher(database, create=False):
    """独立0600主密钥；原子发布完整文件，首次并发保存也不会读到半个密钥。"""
    path = Path(database).with_name(Path(database).stem + "-secrets.key")
    if create and not path.exists():
        fd, temporary = tempfile.mkstemp(prefix=".papertrail-vault-", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(Fernet.generate_key())
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temporary, path)
            except FileExistsError:
                pass
        finally:
            Path(temporary).unlink(missing_ok=True)
    try:
        path.chmod(0o600)
        return Fernet(path.read_bytes())
    except (OSError, ValueError):
        raise ValueError("本机Key存储不可用，请检查主密钥文件或重新保存Key") from None


def credential_for_key(key, label, revision=None):
    """同一个Key即使由不同账户保存，也共用预算；切换Key不继承匿名封锁。"""
    scope = (
        "openalex:" + hashlib.sha256(key.encode()).hexdigest() if key else "openalex"
    )
    return Credential(key, scope, label, revision)


def resolve(database, user_id=None, allow_environment=True):
    """内部解析当前凭据；只用于调用者账户或任务所属账户，不读取其他用户Key。"""
    if user_id is not None:
        with connect(database) as db:
            row = db.execute(
                "SELECT * FROM provider_credentials WHERE user_id=?", (user_id,)
            ).fetchone()
        if row:
            try:
                key = _cipher(database).decrypt(row["encrypted_key"]).decode()
            except (InvalidToken, UnicodeDecodeError):
                raise ValueError("已保存Key无法解密，请重新保存") from None
            return credential_for_key(key, "我的OpenAlexKey", row["revision"])
    key = os.environ.get("OPENALEX_API_KEY") if allow_environment else None
    return credential_for_key(key, "服务配置的Key" if key else "无Key访问")


def save(database, user_id, key):
    """校验输入、加密保存。不会重置来源预算，也不会恢复管理员暂停的任务。"""
    if not isinstance(key, str) or not re.fullmatch(
        r"[A-Za-z0-9._~-]{10,512}", key.strip()
    ):
        raise ValueError("Key需为10—512个字符，请粘贴完整Key，不能含空格或换行")
    key = key.strip()
    encrypted = _cipher(database, create=True).encrypt(key.encode())
    with connect(database) as db:
        db.execute(
            """INSERT INTO provider_credentials(user_id,encrypted_key,hint,revision,updated)
            VALUES(?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET encrypted_key=excluded.encrypted_key,
            hint=excluded.hint,revision=excluded.revision,updated=excluded.updated,
            verification='not_verified',verified_at=NULL,checked_at=NULL""",
            (user_id, encrypted, "••••" + key[-4:], uuid.uuid4().hex, time.time()),
        )
        # 唤醒此账户尚未暂停的等待任务重新选择凭据；旧预算行仍保留，不能绕过相同Key限额。
        db.execute(
            "UPDATE sync_jobs SET next_run=0 WHERE actor=? AND state IN ('waiting_quota','waiting_source')",
            (user_id,),
        )


def remove(database, user_id):
    """移除当前账户设置；后续请求回到明确的默认配置，匿名预算不会被清零。"""
    with connect(database) as db:
        db.execute("DELETE FROM provider_credentials WHERE user_id=?", (user_id,))
        db.execute(
            "UPDATE sync_jobs SET next_run=0 WHERE actor=? AND state IN ('waiting_quota','waiting_source')",
            (user_id,),
        )


def record_verification(database, user_id, revision, status):
    """只更新被验证的同一修订；耗尽或网络失败不能伪装成认证通过。"""
    now = time.time()
    with connect(database) as db:
        return bool(
            db.execute(
                """UPDATE provider_credentials SET verification=?,checked_at=?,
            verified_at=CASE WHEN ?='valid' THEN ? ELSE verified_at END WHERE user_id=? AND revision=?""",
                (status, now, status, now, user_id, revision),
            ).rowcount
        )


def metadata(database, user_id):
    """返回当前账户自己的脱敏信息；绝不返回密文、主密钥或凭据摘要。"""
    with connect(database) as db:
        row = db.execute(
            """SELECT hint,updated,verification,verified_at,checked_at
            FROM provider_credentials WHERE user_id=?""",
            (user_id,),
        ).fetchone()
    return {"configured": bool(row), **(dict(row) if row else {})}
