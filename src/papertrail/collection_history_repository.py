"""论文集历史存储：固定书目、条目依据与两父提交关系，不依赖公共论文或PDF永久存在。"""

import json


def initialize(db):
    """在集合迁移事务中增表；不更改旧表列序，不为旧集合虚构历史。"""
    statements = (
        """CREATE TABLE IF NOT EXISTS collection_commits(
        id TEXT PRIMARY KEY,collection_id INTEGER NOT NULL REFERENCES collections(id),
        number INTEGER NOT NULL,parent_id TEXT REFERENCES collection_commits(id),
        restored_from TEXT REFERENCES collection_commits(id),message TEXT NOT NULL,created TEXT NOT NULL,
        workspace_revision INTEGER NOT NULL,profile_json TEXT NOT NULL,digest TEXT NOT NULL,item_count INTEGER NOT NULL,
        UNIQUE(collection_id,number))""",
        # paper_id为逻辑引用，不能随公共库回收级联删除历史书目。
        """CREATE TABLE IF NOT EXISTS collection_snapshot_items(
        commit_id TEXT NOT NULL REFERENCES collection_commits(id),paper_id TEXT NOT NULL,
        added_at TEXT NOT NULL,note TEXT NOT NULL,selected_version TEXT,version_json TEXT,
        metadata_json TEXT NOT NULL,metadata_hash TEXT NOT NULL,PRIMARY KEY(commit_id,paper_id))""",
        """CREATE INDEX IF NOT EXISTS collection_snapshot_paper ON collection_snapshot_items(paper_id,commit_id)""",
        """CREATE TABLE IF NOT EXISTS collection_history_heads(
        collection_id INTEGER PRIMARY KEY REFERENCES collections(id),
        commit_id TEXT NOT NULL REFERENCES collection_commits(id),saved_revision INTEGER NOT NULL)""",
        # 单独记录请求，包括“内容未变”的结果。即使响应丢失后工作区又改变，重试也不能再次执行。
        """CREATE TABLE IF NOT EXISTS collection_history_requests(
        collection_id INTEGER NOT NULL REFERENCES collections(id),token TEXT NOT NULL,
        request_hash TEXT NOT NULL,result_json TEXT NOT NULL,PRIMARY KEY(collection_id,token))""",
        """CREATE TRIGGER IF NOT EXISTS collection_commit_immutable BEFORE UPDATE ON collection_commits
        BEGIN SELECT RAISE(ABORT,'collection history is immutable'); END""",
        """CREATE TRIGGER IF NOT EXISTS collection_snapshot_immutable BEFORE UPDATE ON collection_snapshot_items
        BEGIN SELECT RAISE(ABORT,'collection snapshot is immutable'); END""",
    )
    for sql in statements:
        db.execute(sql)

    from .collection_branch_repository import initialize as initialize_branches

    initialize_branches(db)


class CollectionHistoryRepository:
    """只处理本地参数化SQL；所有者、内容指纹、恢复策略由服务核对。"""

    def __init__(self, db):
        self.db = db

    def head(self, collection_id):
        """读取最近保存及其工作区修订；没有历史时返回None。"""
        row = self.db.execute(
            """SELECT c.*,(SELECT number FROM collection_commits pc WHERE pc.id=c.parent_id) AS parent_number,
            (SELECT number FROM collection_commits mc WHERE mc.id=l.second_parent_id) AS merge_parent_number,h.saved_revision,l.second_parent_id AS merge_parent_id,l.base_id AS merge_base_id,l.branch_id AS created_branch_id,b.name AS created_branch_name
            FROM collection_history_heads h JOIN collection_commits c ON c.id=h.commit_id
            LEFT JOIN collection_commit_links l ON l.commit_id=c.id LEFT JOIN collection_branches b ON b.id=l.branch_id WHERE h.collection_id=?""",
            (collection_id,),
        ).fetchone()
        return dict(row) if row else None

    def get(self, collection_id, identity):
        """以集合和提交共同定位，防止把另一集合的版本用作恢复目标。"""
        row = self.db.execute(
            """SELECT c.*,(SELECT number FROM collection_commits pc WHERE pc.id=c.parent_id) AS parent_number,
            (SELECT number FROM collection_commits mc WHERE mc.id=l.second_parent_id) AS merge_parent_number,l.second_parent_id AS merge_parent_id,l.base_id AS merge_base_id,l.branch_id AS created_branch_id,b.name AS created_branch_name
            FROM collection_commits c LEFT JOIN collection_commit_links l ON l.commit_id=c.id
            LEFT JOIN collection_branches b ON b.id=l.branch_id WHERE c.collection_id=? AND c.id=?""",
            (collection_id, identity),
        ).fetchone()
        return dict(row) if row else None

    def list(self, collection_id, offset, limit, scope="active"):
        """按范围分页：默认活动分支可达双亲；all只按所属集合读取全部阶段。"""
        cte = """WITH RECURSIVE edges(child,parent) AS (
          SELECT id,parent_id FROM collection_commits WHERE collection_id=? AND parent_id IS NOT NULL
          UNION ALL SELECT l.commit_id,l.second_parent_id FROM collection_commit_links l JOIN collection_commits c ON c.id=l.commit_id
          WHERE c.collection_id=? AND l.second_parent_id IS NOT NULL),
          reachable(id) AS (SELECT commit_id FROM collection_history_heads WHERE collection_id=?
          UNION SELECT e.parent FROM edges e JOIN reachable r ON r.id=e.child) """
        args = (collection_id, collection_id, collection_id, collection_id)
        condition = " c.collection_id=? AND c.id IN (SELECT id FROM reachable)"
        if scope == "all":
            # 全分支图直接按集合分页，不把未合并分支混成活动分支的祖先。
            cte, args, condition = "", (collection_id,), " c.collection_id=?"
        rows = self.db.execute(
            cte
            + """SELECT c.*,(SELECT number FROM collection_commits pc WHERE pc.id=c.parent_id) AS parent_number,
            (SELECT number FROM collection_commits mc WHERE mc.id=l.second_parent_id) AS merge_parent_number,l.second_parent_id AS merge_parent_id,l.base_id AS merge_base_id,l.branch_id AS created_branch_id,b.name AS created_branch_name
            FROM collection_commits c LEFT JOIN collection_commit_links l ON l.commit_id=c.id
            LEFT JOIN collection_branches b ON b.id=l.branch_id WHERE """
            + condition
            + " ORDER BY c.number DESC LIMIT ? OFFSET ?",
            (*args, limit, offset),
        ).fetchall()
        total = self.db.execute(
            cte + "SELECT count(*) FROM collection_commits c WHERE " + condition, args
        ).fetchone()[0]
        return [dict(r) for r in rows], total

    def branch_heads(self, collection_id):
        """图形仅需分支名称与头指针，不加载各分支的完整整理内容。"""
        return [
            dict(r)
            for r in self.db.execute(
                "SELECT b.id,b.name,b.head_id FROM collection_branches b WHERE b.collection_id=? "
                "AND NOT EXISTS(SELECT 1 FROM collection_branch_deletions d WHERE d.branch_id=b.id) ORDER BY b.created,b.id",
                (collection_id,),
            )
        ]

    def entries(self, identity, offset=0, limit=None):
        """读取固定条目，JSON不叠加当前公共修订；分页之外只用于有规模上限的保存/比较/导出。"""
        rows = self.db.execute(
            "SELECT * FROM collection_snapshot_items WHERE commit_id=? ORDER BY paper_id"
            + (" LIMIT ? OFFSET ?" if limit else ""),
            (identity, limit, offset) if limit else (identity,),
        ).fetchall()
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
            for r in rows
        ]

    def missing(self, identity):
        """统计历史成员中已不在公共库的论文，返回至多20个标识；不会重建公共记录。"""
        query = "FROM collection_snapshot_items i LEFT JOIN papers p ON p.paper_id=i.paper_id WHERE i.commit_id=? AND p.paper_id IS NULL"
        count = self.db.execute("SELECT count(*) " + query, (identity,)).fetchone()[0]
        ids = [
            r[0]
            for r in self.db.execute(
                "SELECT i.paper_id " + query + " LIMIT 20", (identity,)
            )
        ]
        return count, ids

    def request(self, collection_id, token):
        """查找幂等请求；调用方仍须先核对集合所有者及意图指纹。"""
        row = self.db.execute(
            "SELECT request_hash,result_json FROM collection_history_requests WHERE collection_id=? AND token=?",
            (collection_id, token),
        ).fetchone()
        return dict(row) if row else None

    def remember(self, collection_id, token, fingerprint, result):
        """与历史和工作区写入处于同一事务；失败一并回滚。"""
        self.db.execute(
            "INSERT INTO collection_history_requests VALUES(?,?,?,?)",
            (collection_id, token, fingerprint, json.dumps(result, ensure_ascii=False)),
        )

    def insert(self, commit, items):
        """追加不可变提交和条目；父提交的归属由服务保证。"""
        self.db.execute(
            """INSERT INTO collection_commits(id,collection_id,number,parent_id,restored_from,message,created,
        workspace_revision,profile_json,digest,item_count) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            tuple(
                commit[k]
                for k in (
                    "id",
                    "collection_id",
                    "number",
                    "parent_id",
                    "restored_from",
                    "message",
                    "created",
                    "workspace_revision",
                    "profile_json",
                    "digest",
                    "item_count",
                )
            ),
        )
        self.db.executemany(
            "INSERT INTO collection_snapshot_items VALUES(?,?,?,?,?,?,?,?)",
            [
                (
                    commit["id"],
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
        self.db.execute(
            """INSERT INTO collection_commit_links(commit_id,branch_id,second_parent_id,base_id)
        SELECT ?,branch_id,?,? FROM collection_branch_active WHERE collection_id=?""",
            (
                commit["id"],
                commit.get("merge_parent_id"),
                commit.get("merge_base_id"),
                commit["collection_id"],
            ),
        )
        self.mark_saved(
            commit["collection_id"], commit["id"], commit["workspace_revision"]
        )

    def mark_saved(self, collection_id, identity, revision):
        """保存位置与工作区修订单独维护，不更新历史正文。"""
        self.db.execute(
            """INSERT INTO collection_history_heads VALUES(?,?,?) ON CONFLICT(collection_id)
        DO UPDATE SET commit_id=excluded.commit_id,saved_revision=excluded.saved_revision""",
            (collection_id, identity, revision),
        )
        self.db.execute(
            """UPDATE collection_branches SET head_id=?,draft_dirty=0,updated=strftime('%Y-%m-%dT%H:%M:%fZ','now')
        WHERE id=(SELECT branch_id FROM collection_branch_active WHERE collection_id=?)""",
            (identity, collection_id),
        )

    def restore_workspace(self, collection_id, profile, items, now):
        """只恢复私人整理；成员的公共论文必须事先存在。原文及公共元数据不回滚。"""
        self.db.execute(
            "UPDATE collections SET name=? WHERE id=?", (profile["name"], collection_id)
        )
        self.db.execute(
            """UPDATE collection_workspaces SET question=?,scope=?,origin=?,description=?,revision=revision+1,updated=?
        WHERE collection_id=?""",
            (
                profile["question"],
                profile["scope"],
                profile["origin"],
                profile.get("description", ""),
                now,
                collection_id,
            ),
        )
        # 明确整组替换；成员触发器仍推进修订，其他标签页的旧保存会被拒绝。
        self.db.execute(
            "DELETE FROM collection_items WHERE collection_id=?", (collection_id,)
        )
        self.db.executemany(
            "INSERT INTO collection_items(collection_id,paper_id,added_at) VALUES(?,?,?)",
            [(collection_id, p["paper_id"], p["added_at"]) for p in items],
        )
        self.db.executemany(
            """INSERT INTO collection_entry_settings(collection_id,paper_id,status,reason,selected_version,version_evidence)
        VALUES(?,?,'included',?,?,?)""",
            [
                (
                    collection_id,
                    p["paper_id"],
                    p["note"],
                    p["selected_version"],
                    (
                        json.dumps(p["version"], ensure_ascii=False)
                        if p["version"]
                        else None
                    ),
                )
                for p in items
            ],
        )
