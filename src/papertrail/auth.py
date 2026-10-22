"""本机账户与会话：密码采用scrypt散列，会话令牌只在浏览器Cookie保存。"""

import hashlib
import hmac
import secrets
import time
from http.cookies import SimpleCookie
from pathlib import Path

from .store import connect
from . import credentials


class AccessError(Exception):
    """应用权限失败，status用于HTTP边界组织响应。"""

    def __init__(self, message="请先登录", status=401):
        super().__init__(message)
        self.status = status


def initialize(db):
    """只在服务初始化时建表与迁移，避免请求中DDL隐式提交业务事务。"""
    db.executescript("""
        CREATE TABLE IF NOT EXISTS accounts(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL,
            salt TEXT NOT NULL, password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('user','admin')));
        CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES accounts(id),expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS login_throttles(username TEXT PRIMARY KEY, failures INTEGER NOT NULL, retry_at REAL NOT NULL);
    """)
    credentials.initialize(db)
    if "owner_id" not in {r[1] for r in db.execute("PRAGMA table_info(collections)")}:
        db.execute(
            "ALTER TABLE collections ADD COLUMN owner_id INTEGER REFERENCES accounts(id)"
        )


def password_digest(password, salt):
    """使用独立随机盐计算密码散列，不保存明文密码。"""
    return hashlib.scrypt(
        password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1
    ).hex()


def create_account(db, username, password, role="user"):
    """创建账户；外部注册接口只能使用默认user角色。"""
    if not isinstance(username, str) or not 2 <= len(username.strip()) <= 40:
        raise ValueError("用户名需为2—40个字符")
    if (
        not isinstance(password, str)
        or not 10 <= len(password) <= 128
        or role not in ("user", "admin")
    ):
        raise ValueError("密码需为10—128个字符")
    salt = secrets.token_hex(16)
    cursor = db.execute(
        "INSERT INTO accounts(username,salt,password_hash,role) VALUES(?,?,?,?)",
        (username.strip(), salt, password_digest(password, salt), role),
    )
    return {"id": cursor.lastrowid, "username": username.strip(), "role": role}


def bootstrap(database):
    """首次启动生成随机管理员口令，存于Git忽略的本地文件；不使用固定默认密码。"""
    path = Path(database)
    with connect(path) as db:
        initialize(db)
        if db.execute("SELECT 1 FROM accounts WHERE role='admin'").fetchone():
            return None
        password = secrets.token_urlsafe(18)
        user = create_account(db, "admin", password, "admin")
        # 原本单用户原型的集合迁给本机初始管理员，不向新注册用户开放。
        db.execute(
            "UPDATE collections SET owner_id=? WHERE owner_id IS NULL", (user["id"],)
        )
        credential = path.with_name(path.stem + "-admin.txt")
        with credential.open("w") as stream:
            credential.chmod(0o600)
            stream.write(
                "PaperTrail本机初始管理员\n用户名：admin\n密码："
                + password
                + "\n请妥善保管，本文件不提交Git。\n"
            )
    return credential


def login(database, username, password, now=None):
    """校验密码并持久化会话；失败计数先提交再报错，连续失败暂缓一分钟。"""
    now = time.time() if now is None else now
    if (
        not isinstance(username, str)
        or not isinstance(password, str)
        or len(password) > 128
    ):
        raise ValueError("登录参数错误")
    with connect(database) as db:
        throttle = db.execute(
            "SELECT * FROM login_throttles WHERE username=?", (username,)
        ).fetchone()
        if throttle and throttle["retry_at"] > now:
            raise AccessError("登录尝试过多，请一分钟后重试", 429)
        row = db.execute(
            "SELECT * FROM accounts WHERE username=?", (username,)
        ).fetchone()
        salt = row["salt"] if row else "0" * 32
        valid = (
            hmac.compare_digest(
                password_digest(password, salt),
                row["password_hash"] if row else "0" * 128,
            )
            and row is not None
        )
        if valid:
            db.execute("DELETE FROM login_throttles WHERE username=?", (username,))
            token = secrets.token_urlsafe(32)
            db.execute("DELETE FROM sessions WHERE expires<?", (now,))
            db.execute(
                "INSERT INTO sessions VALUES(?,?,?)",
                (hashlib.sha256(token.encode()).hexdigest(), row["id"], now + 43200),
            )
            user = {k: row[k] for k in ("id", "username", "role")}
        else:
            failures = (throttle["failures"] if throttle else 0) + 1
            db.execute(
                "INSERT OR REPLACE INTO login_throttles VALUES(?,?,?)",
                (
                    username,
                    failures if failures < 5 else 0,
                    now + 60 if failures >= 5 else now,
                ),
            )
    if not valid:
        raise AccessError("用户名或密码不正确")
    return user, token


def current_user(db, cookie, required=True):
    """仅信任服务端会话，浏览器传入的role不具有权限意义。"""
    jar = SimpleCookie()
    try:
        jar.load(cookie or "")
        token = jar["papertrail_session"].value if "papertrail_session" in jar else ""
    except Exception:
        token = ""
    row = db.execute(
        "SELECT a.id,a.username,a.role FROM sessions s JOIN accounts a ON a.id=s.user_id WHERE s.token_hash=? AND s.expires>?",
        (hashlib.sha256(token.encode()).hexdigest(), time.time()),
    ).fetchone()
    if row:
        return dict(row)
    if required:
        raise AccessError()
    return None


def require_admin(user):
    """拒绝非管理员调用管理操作。"""
    if not user or user["role"] != "admin":
        raise AccessError("此操作需要管理员权限", 403)


def own_collection(db, identity, user):
    """核对集合所有者；无权访问时不披露集合是否存在。"""
    row = db.execute(
        "SELECT owner_id FROM collections WHERE id=?", (identity,)
    ).fetchone()
    if row is None or row[0] != user["id"]:
        raise AccessError("论文集不存在或无权访问", 404)
