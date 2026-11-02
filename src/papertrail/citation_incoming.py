"""反向补全：年份过滤的OpenAlex引用者游标、逐页原始依据与有界多层检查点。"""

import json
import time
from datetime import datetime, timezone
from .store import connect, write_retry
from .citation_repository import CitationRepository
from .citation_identity import source_key
from .citation_provider import fetch_openalex, fetch_incoming
from .citation_worker import save_book, aliases, TTL
from .paper_model import doi_key
from .ingest.publication import title_matches


def advance(worker, job, item):
    """请求不占写事务；页缓存与页内偏移分开，限额/暂停/崩溃后不丢掉未发布项。"""
    params = json.loads(job["params"])
    client = worker.client(job)
    with connect(worker.database) as db:
        repo = CitationRepository(db)
        known = repo.resolve(item["source_id"], item["paper_id"])
        cached = worker.cached(db, {**item, "phase": "metadata"})
    record = (
        cached
        if cached is not False
        else fetch_openalex(client, [item["source_id"]], "metadata").get(
            item["source_id"]
        )
    )

    def root_problem(db, reason):
        db.execute(
            "UPDATE citation_items SET state='needs_review',reason=? WHERE job_id=? AND source_id=?",
            (reason, job["id"], item["source_id"]),
        )

    if (
        not record
        or record.get("error")
        or known["identity_status"] == "needs_review"
        or known.get("doi")
        and record.get("doi")
        and doi_key(known["doi"]) != doi_key(record["doi"])
        or known.get("paper_id")
        and record.get("title")
        and not title_matches(known["title"], record["title"])
    ):
        write_retry(
            worker.database,
            lambda db: root_problem(db, "未取得可核对的OpenAlex身份，未反向抓取"),
        )
        return
    key = record["id"]
    if not source_key(key) or not key.startswith("https://openalex.org/W"):
        write_retry(
            worker.database,
            lambda db: root_problem(db, "没有OpenAlex身份，暂不能查询引用者"),
        )
        return
    worker.check(job["id"])

    def save_root(db):
        from .data_lifecycle import blocked

        row = db.execute(
            "SELECT state FROM citation_jobs WHERE id=?", (job["id"],)
        ).fetchone()
        if not row or row[0] == "cancelled" or blocked(db):
            return
        for alias in aliases(record, item["source_id"]):
            save_book(db, alias, record, "openalex")
            db.execute(
                "INSERT INTO citation_documents VALUES(?, 'openalex','metadata',?,'complete',?,?) ON CONFLICT(source_id,provider,phase) DO UPDATE SET record_json=excluded.record_json,fetched_at=CASE WHEN ? THEN citation_documents.fetched_at ELSE excluded.fetched_at END",
                (
                    alias,
                    item["paper_id"],
                    json.dumps(record, ensure_ascii=False),
                    time.time(),
                    cached is not False,
                ),
            )

    write_retry(worker.database, save_root)
    cursor = item["source_cursor"]
    args = (key, params["year_from"], params["year_to"], cursor)
    with connect(worker.database) as db:
        row = db.execute(
            "SELECT record_json,fetched_at FROM citation_incoming_pages WHERE source_id=? AND year_from=? AND year_to=? AND cursor=?",
            args,
        ).fetchone()
    reusable = bool(
        row and time.time() - row["fetched_at"] < TTL and not item["refresh"]
    )
    page = json.loads(row["record_json"]) if reusable else fetch_incoming(client, *args)
    worker.check(job["id"])

    def publish(db):
        from .data_lifecycle import blocked

        current = db.execute(
            "SELECT * FROM citation_jobs WHERE id=?", (job["id"],)
        ).fetchone()
        if not current or current["state"] == "cancelled" or blocked(db):
            return
        limits = json.loads(current["params"])
        repo = CitationRepository(db)
        if not reusable:
            db.execute(
                "INSERT INTO citation_incoming_pages(source_id,year_from,year_to,cursor,record_json,fetched_at,paper_id) VALUES(?,?,?,?,?,?,?) ON CONFLICT(source_id,year_from,year_to,cursor) DO UPDATE SET record_json=excluded.record_json,fetched_at=excluded.fetched_at,paper_id=COALESCE(excluded.paper_id,citation_incoming_pages.paper_id)",
                (
                    *args,
                    json.dumps(page, ensure_ascii=False),
                    time.time(),
                    item["paper_id"],
                ),
            )
        visited = db.execute(
            "SELECT count(*) FROM citation_items WHERE job_id=? AND started=1",
            (job["id"],),
        ).fetchone()[0]
        added = processed = rejected = 0
        offset = item["cursor"]
        limited = False
        target = repo.resolve(key, item["paper_id"])
        for citing in page["records"][offset:]:
            existing = db.execute(
                "SELECT 1 FROM citation_items i LEFT JOIN bibliographic_records b ON b.source_id=i.source_id WHERE i.job_id=? AND (i.source_id=? OR b.canonical_id=?)",
                (job["id"], citing["id"], citing["id"]),
            ).fetchone()
            if (
                current["seen_edges"] + processed >= limits["max_edges"]
                or not existing
                and visited >= limits["max_nodes"]
            ):
                limited = True
                break
            processed += 1
            offset += 1
            source = repo.resolve(citing["id"])
            if (
                not citing["verified_cites"]
                or source["identity_status"] == "needs_review"
                or source.get("doi")
                and citing.get("doi")
                and doi_key(source["doi"]) != doi_key(citing["doi"])
                or source.get("paper_id")
                and not title_matches(source["title"], citing["title"] or "")
            ):
                rejected += 1
                continue
            # 新OpenAlex身份也必须核对库内同DOI论文，不能只校验已经存在的来源映射。
            doi_node = (
                repo.resolve(source_key(citing["doi"]))
                if doi_key(citing.get("doi"))
                else None
            )
            if doi_node and (
                doi_node["identity_status"] == "needs_review"
                or doi_node.get("paper_id")
                and not title_matches(doi_node["title"], citing["title"] or "")
            ):
                rejected += 1
                continue
            if doi_node and doi_node.get("paper_id"):
                source = doi_node
            if source["id"] == target["id"]:
                continue
            for alias in aliases(citing, citing["id"]):
                save_book(db, alias, citing, "openalex")
            stamp = datetime.now(timezone.utc).isoformat()
            edge = (citing["id"], key, "openalex")
            added += db.execute(
                "INSERT OR IGNORE INTO citation_edges VALUES(?,?,?,?,?,?)",
                (*edge, source.get("paper_id"), target.get("paper_id"), stamp),
            ).rowcount
            db.execute(
                "INSERT OR IGNORE INTO citation_job_edges VALUES(?,?,?,?)",
                (job["id"], *edge),
            )
            if source.get("paper_id"):
                db.execute(
                    "INSERT OR IGNORE INTO paper_references VALUES(?,?,?,?)",
                    (source["paper_id"], key, target.get("paper_id"), stamp),
                )
            if not existing:
                visited += 1
                expand = item["depth"] + 1 < limits["depth"]
                db.execute(
                    "INSERT INTO citation_items(job_id,source_id,paper_id,depth,root_year,phase,state,started,reason) VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        job["id"],
                        citing["id"],
                        source.get("paper_id"),
                        item["depth"] + 1,
                        item["root_year"],
                        "incoming" if expand else "metadata",
                        "pending" if expand else "complete",
                        1,
                        (
                            "引用者书目及关系已保存；达到层数边界"
                            if not expand
                            else "继续寻找引用它的论文"
                        ),
                    ),
                )
        next_cursor = page["next_cursor"]
        done = offset >= len(page["records"]) and not next_cursor
        reason = "来源查询范围内已处理完毕；不代表找齐全世界引用者"
        state = (
            "needs_review"
            if done and rejected + item["incoming_rejected"]
            else "complete" if done else "pending"
        )
        if offset >= len(page["records"]) and next_cursor:
            offset = 0
            cursor_after = next_cursor
        else:
            cursor_after = cursor
        db.execute(
            "UPDATE citation_items SET cursor=?,source_cursor=?,state=?,refresh=?,incoming_rejected=incoming_rejected+?,reason=? WHERE job_id=? AND source_id=?",
            (
                offset,
                cursor_after,
                state,
                0 if done else item["refresh"],
                rejected,
                reason,
                job["id"],
                item["source_id"],
            ),
        )
        db.execute(
            "UPDATE citation_jobs SET seen_edges=seen_edges+?,new_edges=new_edges+?,updated=? WHERE id=?",
            (processed, added, time.time(), job["id"]),
        )
        if limited:
            db.execute(
                "UPDATE citation_jobs SET state=CASE WHEN state='paused' THEN state ELSE 'limited' END,message='达到引用者处理上限，提高上限后从当前页继续' WHERE id=?",
                (job["id"],),
            )

    write_retry(worker.database, publish)
