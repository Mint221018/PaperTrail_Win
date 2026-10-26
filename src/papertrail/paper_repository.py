"""统一论文入库：稳定身份、不可变来源观测、逐字段依据及冲突，不在此调用网络。"""

import hashlib
import json

from .paper_model import SourceRecord, doi_key, PaperVersion, PaperIdentityConflict


def initialize(db):
    """只用单条DDL，绝不executescript隐式提交调用方的发布事务。"""
    for sql in (
        "CREATE TABLE IF NOT EXISTS paper_references(source_paper_id TEXT NOT NULL REFERENCES papers(paper_id),target_source_id TEXT NOT NULL,target_paper_id TEXT,observed_at TEXT,PRIMARY KEY(source_paper_id,target_source_id))",
        "CREATE INDEX IF NOT EXISTS idx_references_target_source ON paper_references(target_source_id)",
        "CREATE INDEX IF NOT EXISTS idx_papers_source_record ON papers(source_record_id)",
        "CREATE TABLE IF NOT EXISTS ingest_publications(batch TEXT PRIMARY KEY,report TEXT NOT NULL)",
        "CREATE INDEX IF NOT EXISTS idx_papers_normalized_doi ON papers(lower(trim(doi)))",
        "CREATE TABLE IF NOT EXISTS source_paper_map(source_id TEXT PRIMARY KEY,paper_id TEXT NOT NULL REFERENCES papers(paper_id))",
        """CREATE TABLE IF NOT EXISTS paper_observations(source TEXT NOT NULL,source_id TEXT NOT NULL,content_hash TEXT NOT NULL,
          paper_id TEXT NOT NULL REFERENCES papers(paper_id),batch TEXT NOT NULL,first_seen TEXT NOT NULL,last_seen TEXT NOT NULL,
          payload TEXT NOT NULL,issues TEXT NOT NULL,PRIMARY KEY(source,source_id,content_hash))""",
        """CREATE TABLE IF NOT EXISTS paper_field_origins(paper_id TEXT NOT NULL REFERENCES papers(paper_id),field TEXT NOT NULL,
          source TEXT NOT NULL,source_id TEXT NOT NULL,content_hash TEXT NOT NULL,observed_at TEXT NOT NULL,
          PRIMARY KEY(paper_id,field))""",
        """CREATE TABLE IF NOT EXISTS paper_field_conflicts(paper_id TEXT NOT NULL REFERENCES papers(paper_id),field TEXT NOT NULL,
          source_id TEXT NOT NULL,content_hash TEXT NOT NULL,current_json TEXT,incoming_json TEXT,reason TEXT NOT NULL,
          PRIMARY KEY(paper_id,field,source_id,content_hash))""",
        """CREATE TABLE IF NOT EXISTS paper_field_revisions(id INTEGER PRIMARY KEY,paper_id TEXT NOT NULL REFERENCES papers(paper_id),
          field TEXT NOT NULL,old_json TEXT,new_json TEXT,source_id TEXT NOT NULL,observed_at TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS paper_version_files(paper_id TEXT NOT NULL REFERENCES papers(paper_id),kind TEXT NOT NULL,
          sha256 TEXT NOT NULL,version TEXT,pdf_path TEXT NOT NULL,text_path TEXT,observed_at TEXT NOT NULL,
          PRIMARY KEY(paper_id,kind,sha256))""",
    ):
        db.execute(sql)


def find_identity(db, record, preferred_id=None):
    """来源身份与DOI必须一致；新DOI不能让旧身份漂移，冲突留在原始批次待核对。"""
    candidates = {
        r[0]
        for r in db.execute(
            "SELECT paper_id FROM papers WHERE source_record_id=?", (record.source_id,)
        )
    }
    candidates.update(
        r[0]
        for r in db.execute(
            "SELECT paper_id FROM source_paper_map WHERE source_id=?",
            (record.source_id,),
        )
    )
    # 兼容旧库URL/大小写DOI；不以题名相似自动合并，也不批量重写已有paper_id。
    if record.values["doi"]:
        value = record.values["doi"]
        aliases = [
            value,
            "https://doi.org/" + value,
            "http://doi.org/" + value,
            "https://dx.doi.org/" + value,
            "http://dx.doi.org/" + value,
            "doi:" + value,
            "doi: " + value,
        ]
        candidates.update(
            r[0]
            for r in db.execute(
                "SELECT paper_id FROM papers WHERE lower(trim(doi)) IN ("
                + ",".join("?" for _ in aliases)
                + ")",
                aliases,
            )
        )
    if preferred_id:
        candidates.add(preferred_id)
    if len(candidates) > 1:
        raise PaperIdentityConflict("论文来源与DOI指向不同身份，需核对后继续", paper_ids=candidates)
    return (
        next(iter(candidates))
        if candidates
        else hashlib.sha256(
            (
                "doi:" + record.values["doi"]
                if record.values["doi"]
                else "source:" + record.source_id
            ).encode()
        ).hexdigest()
    )


def _abstract_evidence_record(record):
    """恢复摘要单独留ACL来源观测，避免将替代文本误记为OpenAlex提供。"""
    raw = record.raw
    if (
        raw.get("abstract_status") != "recovered"
        or raw.get("abstract_source") != "acl_anthology"
    ):
        return None
    from .abstracts import acl_identity

    identity = acl_identity(record.values.get("doi"))
    if (
        not identity
        or raw.get("abstract_source_id")
        != "https://aclanthology.org/" + identity["anthology_id"] + "/"
    ):
        return None
    return SourceRecord.from_mapping(
        {
            "source": "acl_anthology",
            "source_record_id": raw["abstract_source_id"],
            "batch_id": record.batch,
            "collected_at": record.observed_at,
            "title": record.values["title"],
            "year": record.values["year"],
            "doi": record.values["doi"],
            "authors": [],
            "abstract": record.values["abstract"],
            "abstract_evidence": raw.get("abstract_evidence"),
        }
    )


def merge_source(db, raw, preferred_id=None):
    """在调用方事务内合入观测；空值不覆盖，跨源冲突留证据，同源较新值保留修订。

    返回身份、是否新增、实际字段修改数与来源格式问题；人工有效修订仍由corrections层覆盖。
    """
    from .data_lifecycle import require_idle

    require_idle(db)
    record = SourceRecord.from_mapping(raw)
    initialize(db)
    identity = find_identity(db, record, preferred_id)
    previous = db.execute(
        "SELECT * FROM papers WHERE paper_id=?", (identity,)
    ).fetchone()
    current = dict(previous) if previous else {}
    if previous and record.source != "legacy":
        from .ingest.publication import title_matches

        if not title_matches(current["title"], record.values["title"]):
            raise PaperIdentityConflict("相同标识的题名明显冲突，原始批次保留待核对", paper_ids=[identity])
    columns = {r[1] for r in db.execute("PRAGMA table_info(papers)")}
    values = dict(record.values)
    abstract_record = _abstract_evidence_record(record)
    changed = 0
    if previous:
        for key, incoming in values.items():
            field_record = (
                abstract_record if key == "abstract" and abstract_record else record
            )
            if key not in columns or incoming is None or incoming == []:
                continue
            old = current.get(key)
            if key == "authors":
                old = json.loads(old or "[]")
            origin = db.execute(
                "SELECT * FROM paper_field_origins WHERE paper_id=? AND field=?",
                (identity, key),
            ).fetchone()
            same = old == incoming or (key == "doi" and doi_key(old) == incoming)
            # 不同版本可能摘要不同；跨源仅填缺失，不能假定来源优先级等于内容版本优先级。
            replace = (
                old is None
                or old == ""
                or old == []
                or (
                    origin
                    and origin["source_id"] == field_record.source_id
                    and field_record.observed_at > origin["observed_at"]
                    and key != "doi"
                )
            )
            if record.source == "legacy" and not same:
                # 基线是对旧值的留档，不顺带执行规范化修正（例如URL形式DOI）。
                continue
            if same:
                if not origin and record.source == "legacy":
                    db.execute(
                        "INSERT OR IGNORE INTO paper_field_origins VALUES(?,?,?,?,?,?)",
                        (
                            identity,
                            key,
                            field_record.source,
                            field_record.source_id,
                            field_record.content_hash,
                            field_record.observed_at,
                        ),
                    )
                elif (
                    origin
                    and origin["source_id"] == field_record.source_id
                    and field_record.observed_at > origin["observed_at"]
                ):
                    db.execute(
                        "UPDATE paper_field_origins SET observed_at=?,content_hash=? WHERE paper_id=? AND field=?",
                        (
                            field_record.observed_at,
                            field_record.content_hash,
                            identity,
                            key,
                        ),
                    )
                continue
            if not replace:
                db.execute(
                    "INSERT OR IGNORE INTO paper_field_conflicts VALUES(?,?,?,?,?,?,?)",
                    (
                        identity,
                        key,
                        field_record.source_id,
                        field_record.content_hash,
                        json.dumps(old, ensure_ascii=False),
                        json.dumps(incoming, ensure_ascii=False),
                        "跨来源或标识变化，保留当前值待核对",
                    ),
                )
                continue
            db.execute(
                "UPDATE papers SET " + key + "=? WHERE paper_id=?",
                (
                    (
                        json.dumps(incoming, ensure_ascii=False)
                        if key == "authors"
                        else incoming
                    ),
                    identity,
                ),
            )
            db.execute(
                "INSERT INTO paper_field_revisions(paper_id,field,old_json,new_json,source_id,observed_at) VALUES(?,?,?,?,?,?)",
                (
                    identity,
                    key,
                    json.dumps(old, ensure_ascii=False),
                    json.dumps(incoming, ensure_ascii=False),
                    field_record.source_id,
                    field_record.observed_at,
                ),
            )
            db.execute(
                "INSERT OR REPLACE INTO paper_field_origins VALUES(?,?,?,?,?,?)",
                (
                    identity,
                    key,
                    field_record.source,
                    field_record.source_id,
                    field_record.content_hash,
                    field_record.observed_at,
                ),
            )
            changed += 1
    else:
        selected = {k: v for k, v in values.items() if k in columns}
        selected.update(paper_id=identity, source_record_id=record.source_id)
        selected["authors"] = json.dumps(selected["authors"], ensure_ascii=False)
        db.execute(
            "INSERT INTO papers("
            + ",".join(selected)
            + ") VALUES("
            + ",".join("?" for _ in selected)
            + ")",
            list(selected.values()),
        )
        for key, value in values.items():
            field_record = (
                abstract_record if key == "abstract" and abstract_record else record
            )
            if key in columns and value is not None and value != []:
                db.execute(
                    "INSERT INTO paper_field_origins VALUES(?,?,?,?,?,?)",
                    (
                        identity,
                        key,
                        field_record.source,
                        field_record.source_id,
                        field_record.content_hash,
                        field_record.observed_at,
                    ),
                )
        changed = len(selected) - 2
    db.execute(
        "INSERT OR IGNORE INTO source_paper_map VALUES(?,?)",
        (record.source_id, identity),
    )
    # 被引论文可能晚于引用者入库；新别名出现时反向补上已有关系，不必重抓引用者。
    # 来源边保留原始标识，不把来自两家的相同引文关系虚报成两篇独立论文。
    aliases = [record.source_id]
    if record.values["doi"]:
        canonical = "https://doi.org/" + record.values["doi"]
        db.execute(
            "INSERT OR IGNORE INTO source_paper_map VALUES(?,?)", (canonical, identity)
        )
        aliases.append(canonical)
    db.executemany(
        "UPDATE paper_references SET target_paper_id=? WHERE target_source_id=? AND target_paper_id IS NULL",
        [(identity, alias) for alias in aliases],
    )
    for observation in [record] + ([abstract_record] if abstract_record else []):
        db.execute(
            """INSERT INTO paper_observations VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(source,source_id,content_hash)
          DO UPDATE SET last_seen=max(last_seen,excluded.last_seen)""",
            (
                observation.source,
                observation.source_id,
                observation.content_hash,
                identity,
                observation.batch,
                observation.observed_at,
                observation.observed_at,
                json.dumps(observation.raw, ensure_ascii=False),
                json.dumps(observation.issues),
            ),
        )
    return {
        "paper_id": identity,
        "added": not bool(previous),
        "changed_fields": changed,
        "issues": list(record.issues),
    }


def remember_version(db, paper_id, kind, record):
    """只登记有文件及指纹依据的版本，重复同文件不复制；旧文件保留历史引用。"""
    if not record.get("sha256") or not record.get("pdf_path"):
        return
    version = PaperVersion(
        kind,
        record.get("version"),
        record["sha256"],
        record["pdf_path"],
        record.get("text_path"),
    )
    initialize(db)
    db.execute(
        "INSERT OR IGNORE INTO paper_version_files VALUES(?,?,?,?,?,?,?)",
        (
            paper_id,
            version.kind,
            version.sha256,
            version.version,
            version.pdf_path,
            version.text_path,
            record.get("observed_at") or "unknown",
        ),
    )


def identity_for_source(db, source_id):
    """读取任一已确认来源别名对应的稳定身份；旧库未建映射时兼容主来源列。"""
    row = db.execute(
        "SELECT paper_id FROM papers WHERE source_record_id=?", (source_id,)
    ).fetchone()
    if row:
        return row[0]
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='source_paper_map'"
    ).fetchone():
        row = db.execute(
            "SELECT paper_id FROM source_paper_map WHERE source_id=?", (source_id,)
        ).fetchone()
        return row[0] if row else None
    return None
