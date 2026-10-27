"""研究分支的持久化：活动整理沿用旧成员表，非活动整理停放在独立私有表中。"""

import json
import uuid


def initialize(db):
    """由集合升级事务调用；旧线性历史归入主线，不改旧表列序或重写旧提交。"""
    for sql in (
        """CREATE TABLE IF NOT EXISTS collection_branches(
        id TEXT PRIMARY KEY,collection_id INTEGER NOT NULL REFERENCES collections(id),name TEXT NOT NULL,name_key TEXT NOT NULL,
        head_id TEXT REFERENCES collection_commits(id),draft_profile_json TEXT,draft_dirty INTEGER NOT NULL DEFAULT 0,
        created TEXT NOT NULL,updated TEXT NOT NULL,UNIQUE(collection_id,name_key))""",
        """CREATE TABLE IF NOT EXISTS collection_branch_active(
        collection_id INTEGER PRIMARY KEY REFERENCES collections(id),branch_id TEXT NOT NULL REFERENCES collection_branches(id),
        generation INTEGER NOT NULL DEFAULT 0)""",
        # 与历史一样使用逻辑paper_id，公共回收不得级联吞掉分支中的私人备注。
        """CREATE TABLE IF NOT EXISTS collection_branch_items(
        branch_id TEXT NOT NULL REFERENCES collection_branches(id),paper_id TEXT NOT NULL,added_at TEXT NOT NULL,
        note TEXT NOT NULL,selected_version TEXT,version_json TEXT,metadata_json TEXT NOT NULL,metadata_hash TEXT NOT NULL,
        PRIMARY KEY(branch_id,paper_id))""",
        # 删除分支只删除其可用指针和停放整理；提交出处仍需原名称，不能级联破坏合并历史。
        """CREATE TABLE IF NOT EXISTS collection_branch_deletions(
        branch_id TEXT PRIMARY KEY REFERENCES collection_branches(id),deleted_at TEXT NOT NULL)""",
        """CREATE TRIGGER IF NOT EXISTS protect_collection_main BEFORE INSERT ON collection_branch_deletions
        WHEN EXISTS(SELECT 1 FROM collection_branches WHERE id=NEW.branch_id AND name_key='主线')
        BEGIN SELECT RAISE(ABORT,'main branch cannot be deleted'); END""",
        """CREATE TRIGGER IF NOT EXISTS protect_collection_active BEFORE INSERT ON collection_branch_deletions
        WHEN EXISTS(SELECT 1 FROM collection_branch_active WHERE branch_id=NEW.branch_id)
        BEGIN SELECT RAISE(ABORT,'active branch cannot be deleted'); END""",
        "CREATE INDEX IF NOT EXISTS collection_branch_paper ON collection_branch_items(paper_id,branch_id)",
        """CREATE TABLE IF NOT EXISTS collection_commit_links(
        commit_id TEXT PRIMARY KEY REFERENCES collection_commits(id),branch_id TEXT NOT NULL REFERENCES collection_branches(id),
        second_parent_id TEXT REFERENCES collection_commits(id),base_id TEXT REFERENCES collection_commits(id))""",
        """CREATE TRIGGER IF NOT EXISTS collection_links_immutable BEFORE UPDATE ON collection_commit_links
        BEGIN SELECT RAISE(ABORT,'collection ancestry is immutable'); END""",
    ):
        db.execute(sql)
    for row in db.execute("SELECT id,created_at FROM collections").fetchall():
        ensure_default(db, row["id"], row["created_at"])
    # 迁移旧提交时只登记归属；既有分支提交的归属不可被覆盖。
    db.execute(
        """INSERT OR IGNORE INTO collection_commit_links(commit_id,branch_id)
    SELECT c.id,b.id FROM collection_commits c JOIN collection_branches b ON b.collection_id=c.collection_id AND b.name_key='主线'"""
    )


def ensure_default(db, collection_id, now):
    """为一个新集合创建主线和活动指针；没有历史时head为空，不制造提交。"""
    head = db.execute(
        "SELECT commit_id FROM collection_history_heads WHERE collection_id=?",
        (collection_id,),
    ).fetchone()
    db.execute(
        """INSERT OR IGNORE INTO collection_branches(id,collection_id,name,name_key,head_id,created,updated)
    VALUES(?,?,'主线','主线',?,?,?)""",
        (uuid.uuid4().hex, collection_id, head[0] if head else None, now, now),
    )
    db.execute(
        """INSERT OR IGNORE INTO collection_branch_active(collection_id,branch_id)
    SELECT collection_id,id FROM collection_branches WHERE collection_id=? AND name_key='主线'""",
        (collection_id,),
    )


class CollectionBranchRepository:
    """执行分支SQL；调用方保证权限、短事务、修订和合并预览核对。"""

    def __init__(self, db):
        self.db = db

    def get(self, collection_id, identity):
        """联合集合ID定位分支，不允许跨集合读取或切换。"""
        r = self.db.execute(
            """SELECT * FROM collection_branches b WHERE collection_id=? AND id=?
            AND NOT EXISTS(SELECT 1 FROM collection_branch_deletions d WHERE d.branch_id=b.id)""",
            (collection_id, identity),
        ).fetchone()
        return dict(r) if r else None

    def list(self, collection_id):
        """列出分支及其已停放成员数、缺失数；活动分支数量由服务使用当前整理覆盖。"""
        return [
            dict(r)
            for r in self.db.execute(
                """SELECT b.*,
        (SELECT count(*) FROM collection_branch_items i WHERE i.branch_id=b.id) AS parked_count,
        (SELECT count(*) FROM collection_branch_items i LEFT JOIN papers p ON p.paper_id=i.paper_id
          WHERE i.branch_id=b.id AND p.paper_id IS NULL) AS missing_count
        FROM collection_branches b WHERE b.collection_id=?
        AND NOT EXISTS(SELECT 1 FROM collection_branch_deletions d WHERE d.branch_id=b.id)
        ORDER BY b.created,b.id""",
                (collection_id,),
            )
        ]

    def entries(self, branch_id):
        """读取非活动分支固定的私人整理，公共数据回收后也能保留原备注。"""
        return [
            dict(
                paper_id=r["paper_id"],
                added_at=r["added_at"],
                note=r["note"],
                selected_version=r["selected_version"],
                version=json.loads(r["version_json"]) if r["version_json"] else None,
                metadata=json.loads(r["metadata_json"]),
                metadata_hash=r["metadata_hash"],
            )
            for r in self.db.execute(
                "SELECT * FROM collection_branch_items WHERE branch_id=? ORDER BY paper_id",
                (branch_id,),
            )
        ]

    def park(self, branch_id, profile, items, head_id, dirty, now):
        """同一事务停放完整整理；不把未提交笔记伪装为历史提交。"""
        self.db.execute(
            "UPDATE collection_branches SET draft_profile_json=?,head_id=?,draft_dirty=?,updated=? WHERE id=?",
            (
                json.dumps(profile, ensure_ascii=False),
                head_id,
                int(dirty),
                now,
                branch_id,
            ),
        )
        self.db.execute(
            "DELETE FROM collection_branch_items WHERE branch_id=?", (branch_id,)
        )
        self.db.executemany(
            "INSERT INTO collection_branch_items VALUES(?,?,?,?,?,?,?,?)",
            [
                (
                    branch_id,
                    p["paper_id"],
                    p["added_at"],
                    p["note"],
                    p["selected_version"],
                    (
                        json.dumps(p["version"], ensure_ascii=False)
                        if p["version"]
                        else None
                    ),
                    json.dumps(p["metadata"], ensure_ascii=False, sort_keys=True),
                    p["metadata_hash"],
                )
                for p in items
            ],
        )

    def create(self, collection_id, name, head_id, profile, items, now):
        """从已保存阶段建立独立分支；名称唯一由数据库约束兜底。"""
        identity = uuid.uuid4().hex
        self.db.execute(
            "INSERT INTO collection_branches(id,collection_id,name,name_key,head_id,created,updated) VALUES(?,?,?,?,?,?,?)",
            (identity, collection_id, name, name.casefold(), head_id, now, now),
        )
        self.park(identity, profile, items, head_id, False, now)
        return identity

    def activate(self, collection_id, branch_id):
        """切换活动指针，代数只增不减，供旧页面及合并预览识别切换。"""
        self.db.execute(
            "UPDATE collection_branch_active SET branch_id=?,generation=generation+1 WHERE collection_id=?",
            (branch_id, collection_id),
        )

    def retire(self, branch, now):
        """移除非活动分支的整理与指针；留出处墓碑保全不可变提交，不删除公共论文或文件。"""
        self.db.execute(
            "INSERT INTO collection_branch_deletions(branch_id,deleted_at) VALUES(?,?)",
            (branch["id"], now),
        )
        self.db.execute(
            "DELETE FROM collection_branch_items WHERE branch_id=?", (branch["id"],)
        )
        # 名称可重新使用；控制字符不能出现在用户分支名中，避免墓碑键与正常名称碰撞。
        self.db.execute(
            """UPDATE collection_branches SET head_id=NULL,draft_profile_json=NULL,draft_dirty=0,
            name_key=?,updated=? WHERE id=?""",
            ("\x00deleted/" + branch["id"], now, branch["id"]),
        )

    def graph(self, collection_id):
        """读取本集合的两父提交边；不载入书目和PDF。"""
        return {
            r["id"]: tuple(p for p in (r["parent_id"], r["second_parent_id"]) if p)
            for r in self.db.execute(
                """SELECT c.id,c.parent_id,l.second_parent_id FROM collection_commits c
            LEFT JOIN collection_commit_links l ON l.commit_id=c.id WHERE c.collection_id=?""",
                (collection_id,),
            )
        }

    def missing_ids(self, items):
        """分块核对公共成员，避免依赖SQLite特定的最大参数数量。"""
        ids = [p["paper_id"] for p in items]
        found = set()
        for start in range(0, len(ids), 400):
            chunk = ids[start : start + 400]
            found.update(
                r[0]
                for r in self.db.execute(
                    "SELECT paper_id FROM papers WHERE paper_id IN ("
                    + ",".join("?" for _ in chunk)
                    + ")",
                    chunk,
                )
            )
        return sorted(set(ids) - found)
