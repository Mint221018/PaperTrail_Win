"""个人论文集仓储：独立工作区/条目表，保留旧成员表与公共论文身份。"""

import json
import sqlite3
import shutil
from contextlib import closing
import uuid
from pathlib import Path

from .store import connect


def initialize(db):
    """在调用方事务内新增结构；不改旧表列序，也不隐式提交迁移事务。"""
    statements = (
        """CREATE TABLE IF NOT EXISTS collection_workspaces(
        collection_id INTEGER PRIMARY KEY REFERENCES collections(id),
        question TEXT NOT NULL DEFAULT '',scope TEXT NOT NULL DEFAULT '',origin TEXT NOT NULL DEFAULT '',
        description TEXT NOT NULL DEFAULT '',
        revision INTEGER NOT NULL DEFAULT 0 CHECK(revision>=0),updated TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS collection_entry_settings(
        collection_id INTEGER NOT NULL,paper_id TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'included' CHECK(status IN ('candidate','included','excluded')),
        reason TEXT NOT NULL DEFAULT '',selected_version TEXT,version_evidence TEXT,
        PRIMARY KEY(collection_id,paper_id),
        FOREIGN KEY(collection_id,paper_id) REFERENCES collection_items(collection_id,paper_id) ON DELETE CASCADE)""",
        """INSERT OR IGNORE INTO collection_workspaces(collection_id,updated)
        SELECT id,created_at FROM collections""",
        """CREATE TRIGGER IF NOT EXISTS collection_workspace_created AFTER INSERT ON collections
        BEGIN INSERT INTO collection_workspaces(collection_id,updated) VALUES(NEW.id,NEW.created_at); END""",
    )
    for sql in statements:
        db.execute(sql)
    # 旧代码/数据回收也会增删成员。触发器使工作区修订覆盖所有写入者，防止旧页面覆盖变化。
    for operation, ref in (("INSERT", "NEW"), ("DELETE", "OLD")):
        db.execute(
            f"""CREATE TRIGGER IF NOT EXISTS collection_member_{operation.lower()}
        AFTER {operation} ON collection_items BEGIN
        UPDATE collection_workspaces SET revision=revision+1,
        updated=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE collection_id={ref}.collection_id; END"""
        )

    # A partially upgraded workspace can also reach the full migration.
    if "description" not in {r[1] for r in db.execute("PRAGMA table_info(collection_workspaces)")}:
        db.execute("ALTER TABLE collection_workspaces ADD COLUMN description TEXT NOT NULL DEFAULT ''")

    from .collection_history_repository import initialize as initialize_history

    initialize_history(db)


def migrate(database_path):
    """首次启用时备份有集合的旧库，再原子增表；失败回滚，返回备份路径供启动日志记录。

    备份使用SQLite backup API，不能复制运行中单个.db文件；不在每个HTTP请求迁移。
    """
    path = Path(database_path)
    with connect(path) as db:
        required = {
            "collection_workspaces",
            "collection_entry_settings",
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
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if required <= names:
            # Adding a defaulted text column is a metadata-only migration. Acquire
            # the write lock before rechecking in case another server starts too.
            if "description" not in {r[1] for r in db.execute("PRAGMA table_info(collection_workspaces)")}:
                db.execute("BEGIN IMMEDIATE")
                if "description" not in {r[1] for r in db.execute("PRAGMA table_info(collection_workspaces)")}:
                    db.execute("ALTER TABLE collection_workspaces ADD COLUMN description TEXT NOT NULL DEFAULT ''")
            return None
        backup_path = None
        if db.execute("SELECT 1 FROM collections LIMIT 1").fetchone():
            folder = path.parent / (path.stem + "-backups")
            folder.mkdir(parents=True, exist_ok=True)
            # 大库不能写到磁盘耗尽才发现备份失败；预留少量余量，失败时不触碰新结构。
            required = (
                db.execute("PRAGMA page_count").fetchone()[0]
                * db.execute("PRAGMA page_size").fetchone()[0]
            )
            available = shutil.disk_usage(folder).free
            if available < required + max(64 * 1024 * 1024, required // 20):
                raise ValueError(
                    f"集合升级前完整备份需要约{required / 1024**3:.2f}GB及少量余量，"
                    f"当前可用{available / 1024**3:.2f}GB；请释放空间后重试，原集合未改动"
                )
            backup_path = folder / ("before-collections-v1-" + uuid.uuid4().hex + ".db")
            # 备份同样包含账户及加密凭据，文件从创建时即只允许本机用户访问。
            backup_path.touch(mode=0o600, exist_ok=False)
            try:
                with closing(sqlite3.connect(backup_path)) as target:
                    db.backup(target)
            except BaseException:
                backup_path.unlink(missing_ok=True)
                raise
        db.execute("BEGIN IMMEDIATE")
        initialize(db)
        return str(backup_path) if backup_path else None


class CollectionRepository:
    """仅执行参数化SQL；权限、并发与版本归属由集合服务协调。"""

    def __init__(self, db):
        self.db = db

    def get(self, identity):
        """按集合ID返回含工作区修订与成员数的记录；不存在时返回None，不做授权判断。"""
        row = self.db.execute(
            """SELECT c.*,w.question,w.scope,w.origin,w.description,w.revision,w.updated,
        a.branch_id AS active_branch_id,a.generation AS branch_generation,b.name AS active_branch_name,
        (SELECT count(*) FROM collection_items i WHERE i.collection_id=c.id) AS paper_count
        FROM collections c JOIN collection_workspaces w ON w.collection_id=c.id
        LEFT JOIN collection_branch_active a ON a.collection_id=c.id LEFT JOIN collection_branches b ON b.id=a.branch_id WHERE c.id=?""",
            (identity,),
        ).fetchone()
        return dict(row) if row else None

    def list(self, owner=None, isolated=True):
        """返回指定所有者的集合；isolated=False仅供旧匿名隔离夹具兼容。"""
        rows = self.db.execute(
            "SELECT id FROM collections"
            + (" WHERE owner_id=?" if isolated else "")
            + " ORDER BY id",
            (owner,) if isolated else (),
        ).fetchall()
        return [self.get(row[0]) for row in rows]

    def create(self, owner, name, question, scope, origin, now, *, description=""):
        """创建集合及初始研究信息，返回完整工作区；调用方负责校验和事务。"""
        cursor = self.db.execute(
            "INSERT INTO collections(name,created_at,owner_id) VALUES(?,?,?)", (name, now, owner)
        )
        self.db.execute(
            "UPDATE collection_workspaces SET question=?,scope=?,origin=?,description=? WHERE collection_id=?",
            (question, scope, origin, description, cursor.lastrowid),
        )
        from .collection_branch_repository import ensure_default

        ensure_default(self.db, cursor.lastrowid, now)
        return self.get(cursor.lastrowid)

    def deletion_state(self, identity):
        """Read short branch and history summaries for a consistent delete preview."""
        branches = self.db.execute(
            """SELECT b.id,b.head_id,b.updated,b.draft_dirty,d.deleted_at
            FROM collection_branches b LEFT JOIN collection_branch_deletions d ON d.branch_id=b.id
            WHERE b.collection_id=? ORDER BY b.id""",
            (identity,),
        ).fetchall()
        history = self.db.execute(
            "SELECT count(*),max(number) FROM collection_commits WHERE collection_id=?",
            (identity,),
        ).fetchone()
        return [tuple(branch) for branch in branches], tuple(history)

    def deleted_preview(self, owner, identity):
        """Read the owner-scoped receipt without retaining the deleted bibliography."""
        row = self.db.execute(
            "SELECT value FROM metadata WHERE key=?",
            (f"collection-deletion:{owner}:{identity}",),
        ).fetchone()
        return row[0] if row else None

    def delete(self, owner, identity, preview):
        """Delete the private aggregate in foreign-key order within one write transaction."""
        # Citation jobs have frozen roots and shared results. Detach their old
        # navigation link while keeping task progress and public citation data.
        if self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='citation_jobs'"
        ).fetchone():
            self.db.execute(
                "UPDATE citation_jobs SET collection_id=NULL,branch_id=NULL,branch_generation=NULL "
                "WHERE collection_id=?", (identity,),
            )
        branches = "SELECT id FROM collection_branches WHERE collection_id=?"
        commits = "SELECT id FROM collection_commits WHERE collection_id=?"
        # Remove pointers to the commit graph before removing the whole graph.
        self.db.execute("DELETE FROM collection_branch_active WHERE collection_id=?", (identity,))
        self.db.execute("DELETE FROM collection_history_heads WHERE collection_id=?", (identity,))
        self.db.execute("DELETE FROM collection_history_requests WHERE collection_id=?", (identity,))
        self.db.execute(f"DELETE FROM collection_commit_links WHERE commit_id IN ({commits})", (identity,))
        self.db.execute(f"DELETE FROM collection_snapshot_items WHERE commit_id IN ({commits})", (identity,))
        self.db.execute(f"DELETE FROM collection_branch_items WHERE branch_id IN ({branches})", (identity,))
        self.db.execute(f"DELETE FROM collection_branch_deletions WHERE branch_id IN ({branches})", (identity,))
        self.db.execute("DELETE FROM collection_branches WHERE collection_id=?", (identity,))
        self.db.execute("DELETE FROM collection_commits WHERE collection_id=?", (identity,))
        # Existing foreign-key cascade cleans up each item's note and version choice.
        self.db.execute("DELETE FROM collection_items WHERE collection_id=?", (identity,))
        self.db.execute("DELETE FROM collection_workspaces WHERE collection_id=?", (identity,))
        self.db.execute("DELETE FROM collections WHERE id=? AND owner_id=?", (identity, owner))
        self.db.execute(
            "INSERT INTO metadata(key,value) VALUES(?,?)",
            (f"collection-deletion:{owner}:{identity}", preview),
        )

    def edit(self, identity, name, question, scope, description, now):
        """更新研究信息并推进修订号；必须在服务完成并发核对的写事务内调用。"""
        self.db.execute("UPDATE collections SET name=? WHERE id=?", (name, identity))
        self.db.execute(
            "UPDATE collection_workspaces SET question=?,scope=?,description=?,revision=revision+1,updated=? WHERE collection_id=?",
            (question, scope, description, now, identity),
        )

    def entry(self, collection_id, paper_id):
        """读取成员及可选备注/版本；旧状态只保留供历史核对，不控制成员资格。"""
        row = self.db.execute(
            """SELECT i.*,coalesce(s.status,'included') AS status,
        coalesce(s.reason,'') AS reason,s.selected_version,s.version_evidence FROM collection_items i
        LEFT JOIN collection_entry_settings s USING(collection_id,paper_id)
        WHERE i.collection_id=? AND i.paper_id=?""",
            (collection_id, paper_id),
        ).fetchone()
        return dict(row) if row else None

    def entries(self, identity, limit=None, offset=0):
        """稳定分页读取成员；limit=None仅用于兼容一次固定当前整理的清单导出。"""
        return [
            dict(row)
            for row in self.db.execute(
                """SELECT p.*,i.added_at,
        'included' AS entry_status,coalesce(s.reason,'') AS entry_reason,
        s.selected_version,s.version_evidence FROM collection_items i JOIN papers p ON p.paper_id=i.paper_id
        LEFT JOIN collection_entry_settings s ON s.collection_id=i.collection_id AND s.paper_id=i.paper_id
        WHERE i.collection_id=? ORDER BY i.added_at DESC,i.paper_id"""
                + (" LIMIT ? OFFSET ?" if limit else ""),
                (identity, limit, offset) if limit else (identity,),
            )
        ]

    def summary_sample(self, identity, count, limit):
        """Sample evenly by stable member ID so the latest additions don't dominate."""
        size = min(count, limit)
        positions = [(2 * i + 1) * count // (2 * size) for i in range(size)]
        return [
            dict(row)
            for row in self.db.execute(
                """WITH ordered AS (
                    SELECT paper_id, row_number() OVER (ORDER BY paper_id) - 1 AS position
                    FROM collection_items WHERE collection_id=?
                )
                SELECT p.paper_id,p.title,p.abstract FROM ordered o JOIN papers p ON p.paper_id=o.paper_id
                WHERE o.position IN (SELECT value FROM json_each(?)) ORDER BY o.position""",
                (identity, json.dumps(positions)),
            )
        ]

    def versions(self, paper_id):
        """返回该论文已登记文件的身份依据；不读PDF、不判断文件此刻可用性。"""
        if not self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='paper_version_files' AND type='table'"
        ).fetchone():
            return []
        return [
            dict(row)
            for row in self.db.execute(
                "SELECT kind,sha256,version FROM paper_version_files WHERE paper_id=? ORDER BY kind,sha256",
                (paper_id,),
            )
        ]

    def add(self, identity, paper_id, now):
        """追加已核对论文，返回是否新增；触发器推进修订，重复追加不覆盖属性。"""
        return bool(
            self.db.execute(
                "INSERT OR IGNORE INTO collection_items(collection_id,paper_id,added_at) VALUES(?,?,?)",
                (identity, paper_id, now),
            ).rowcount
        )

    def remove(self, identity, paper_id):
        """解除一个集合的成员关联，级联清理其设置；不删除公共论文或文件。"""
        self.db.execute(
            "DELETE FROM collection_items WHERE collection_id=? AND paper_id=?",
            (identity, paper_id),
        )

    def save_entry(self, identity, paper_id, status, reason, version, evidence, now):
        """保存备注和版本引用并推进修订；status仅兼容旧列，不代表可配置成员资格。"""
        self.db.execute(
            """INSERT INTO collection_entry_settings(collection_id,paper_id,status,reason,selected_version,version_evidence)
        VALUES(?,?,?,?,?,?) ON CONFLICT(collection_id,paper_id) DO UPDATE SET status=excluded.status,reason=excluded.reason,
        selected_version=excluded.selected_version,version_evidence=excluded.version_evidence""",
            (
                identity,
                paper_id,
                status,
                reason,
                version,
                json.dumps(evidence, ensure_ascii=False) if evidence else None,
            ),
        )
        self.db.execute(
            "UPDATE collection_workspaces SET revision=revision+1,updated=? WHERE collection_id=?",
            (now, identity),
        )
