"""逐条隔离可解释的论文身份冲突；调用方保有整批事务与不可变来源文件。"""

from .paper_model import PaperIdentityConflict, doi_key
from .paper_repository import merge_source


def merge_publication_record(db, raw):
    """返回(融合结果, 待核对条目)，仅身份冲突可隔离；其他错误必须中止整批。

    保存点必须嵌套在发布事务中，不能逐条提交。冲突不建立来源别名、不更新论文或引用；
    待核对条目随发布回执原子保存，原始证据仍由冻结批次负责。
    """
    if not db.in_transaction:
        raise RuntimeError("逐条隔离需要外层发布事务")
    db.execute("SAVEPOINT papertrail_publication_record")
    try:
        merged = merge_source(db, raw)
    except PaperIdentityConflict as error:
        db.execute("ROLLBACK TO papertrail_publication_record")
        db.execute("RELEASE papertrail_publication_record")
        existing = []
        for identity in error.paper_ids:
            row = db.execute(
                "SELECT paper_id,title,doi,source_record_id FROM papers WHERE paper_id=?",
                (identity,),
            ).fetchone()
            if row:
                existing.append(dict(row))
        return None, {
            "state": "pending",
            "source": raw.get("source"),
            "source_id": raw.get("source_record_id"),
            "incoming_title": raw.get("title"),
            "incoming_doi": doi_key(raw.get("doi")),
            "reason": str(error),
            "existing_papers": existing,
        }
    except BaseException:
        db.execute("ROLLBACK TO papertrail_publication_record")
        db.execute("RELEASE papertrail_publication_record")
        raise
    else:
        db.execute("RELEASE papertrail_publication_record")
        return merged, None
