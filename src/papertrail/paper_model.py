"""论文统一协议v1：身份、来源观测与展示书目分开，不把缺失当零或空事实。"""

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

SCHEMA_VERSION = 1
BIBLIO_FIELDS = (
    "title",
    "year",
    "publication_date",
    "doi",
    "authors",
    "venue",
    "abstract",
    "topic",
)


def doi_key(value):
    """规范化可靠DOI；无效值返回None，保留原始输入供来源审计。"""
    if not isinstance(value, str):
        return None
    value = re.sub(
        r"^https?://(?:dx\.)?doi\.org/|^doi:\s*", "", value.strip(), flags=re.I
    ).lower()
    return value if re.fullmatch(r"10\.\d{4,9}/\S+", value) else None


def text(value):
    """只接收非空文字；空白、错误类型不转换成伪造内容。"""
    return value.strip() if isinstance(value, str) and value.strip() else None


class PaperIdentityConflict(ValueError):
    """受控身份冲突；候选身份只用于隔离记录，不表示这些论文应该合并。"""

    def __init__(self, message, *, paper_ids=()):
        super().__init__(message)
        self.paper_ids = tuple(sorted(set(paper_ids)))


@dataclass(frozen=True)
class SourceRecord:
    """一次可重放来源观测。核心身份/题名/年份/来源/时间缺失时拒绝正式入库。

    可选字段格式不符时剔除有效值并保留issues，原始raw不改变。参考目标可早于2020，
    主体范围由采集计划另行校验；该模型不强制所有引文满足主体的年份限制。
    """

    source: str
    source_id: str
    batch: str
    observed_at: str
    values: dict[str, Any]
    raw: dict[str, Any] = field(repr=False)
    issues: tuple[str, ...] = ()

    @classmethod
    def from_mapping(cls, raw):
        source, sid = text(raw.get("source")), text(raw.get("source_record_id"))
        batch, observed = text(raw.get("batch_id")), text(raw.get("collected_at"))
        title, year = text(raw.get("title")), raw.get("year")
        if (
            not all((source, sid, batch, observed, title))
            or type(year) is not int
            or not 1000 <= year <= datetime.now(timezone.utc).year
        ):
            raise ValueError("论文缺少有效来源、题名、年份或采集依据")
        try:
            stamp = datetime.fromisoformat(observed.replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                raise ValueError("必须记录时区")
            observed = stamp.astimezone(timezone.utc).isoformat()
        except (TypeError, ValueError) as error:
            raise ValueError("来源观测时间须为带时区ISO时间") from error
        issues = []
        values = {
            key: text(raw.get(key))
            for key in BIBLIO_FIELDS
            if key not in ("year", "authors")
        }
        values.update(title=title, year=year)
        from .text import abstract_issue, clean_abstract

        issue = abstract_issue(values.get("abstract"), title)
        if issue not in (None, "missing"):
            issues.append("abstract_" + issue)
        values["abstract"] = clean_abstract(values.get("abstract"), title)
        values["doi"] = doi_key(raw.get("doi"))
        if raw.get("doi") and not values["doi"]:
            issues.append("invalid_doi")
        authors = raw.get("authors")
        if isinstance(authors, str):
            try:
                authors = json.loads(authors)
            except ValueError:
                authors = None
        values["authors"] = (
            [a.strip() for a in authors if text(a)] if isinstance(authors, list) else []
        )
        if not values["authors"]:
            issues.append("missing_authors")
        if raw.get("publication_date"):
            try:
                day = date.fromisoformat(raw["publication_date"])
                if day.year != year:
                    raise ValueError("年份不一致")
            except (TypeError, ValueError):
                values["publication_date"] = None
                issues.append("invalid_publication_date")
        from .publication_dates import describe

        date_info = describe(year, values.get("publication_date"))
        values["publication_date_precision"] = date_info["date_precision"]
        values["publication_date_value"] = date_info["publication_date"]
        count = raw.get("cited_by_count")
        values["cited_by_count"] = count if type(count) is int and count >= 0 else None
        if count is not None and values["cited_by_count"] is None:
            issues.append("invalid_citation_count")
        values["citation_observed_at"] = (
            observed if values["cited_by_count"] is not None else None
        )
        return cls(source, sid, batch, observed, values, dict(raw), tuple(issues))

    @property
    def content_hash(self):
        """重读同内容只更新最近观测，不因抓取时间/批次改变制造数据修订。"""
        payload = {
            k: v
            for k, v in self.raw.items()
            if k
            not in (
                "batch_id",
                "collected_at",
                "citation_observed_at",
                "abstract_observed_at",
            )
        }
        # 补充来源的观测时刻也不是内容变化；XML指纹、来源与文本本身仍参与内容校验。
        if isinstance(payload.get("abstract_evidence"), str):
            try:
                evidence = json.loads(payload["abstract_evidence"])
                if isinstance(evidence, dict):
                    evidence.pop("observed_at", None)
                    payload["abstract_evidence"] = evidence
            except ValueError:
                pass
        return hashlib.sha256(
            json.dumps(
                payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")
            ).encode()
        ).hexdigest()


@dataclass(frozen=True)
class PaperVersion:
    """有文件依据的内容版本；version未知保留None，不根据抓取时间捏造v1。"""

    kind: str
    version: str | None
    sha256: str
    pdf_path: str
    text_path: str | None


@dataclass(frozen=True)
class Paper:
    """统一论文业务对象；当前展示书目不是原始来源，版本文件和引文按需读取。"""

    paper_id: str
    bibliography: dict[str, Any]
    source_record_id: str
    missing: tuple[str, ...]
    identifiers: tuple[str, ...] = ()
    versions: tuple[PaperVersion, ...] = ()

    @classmethod
    def load(cls, db, paper_id):
        """按需组合书目、已确认来源别名和文件版本；大量参考文献另走分页接口。"""
        row = db.execute(
            "SELECT * FROM papers WHERE paper_id=?", (paper_id,)
        ).fetchone()
        if not row:
            return None
        from .publication_dates import annotate

        paper = cls.from_row(annotate(db, dict(row)))
        tables = {
            r[0]
            for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        aliases = (
            tuple(
                r[0]
                for r in db.execute(
                    "SELECT source_id FROM source_paper_map WHERE paper_id=? ORDER BY source_id",
                    (paper_id,),
                )
            )
            if "source_paper_map" in tables
            else (row["source_record_id"],)
        )
        versions = (
            tuple(
                PaperVersion(
                    r["kind"], r["version"], r["sha256"], r["pdf_path"], r["text_path"]
                )
                for r in db.execute(
                    "SELECT * FROM paper_version_files WHERE paper_id=? ORDER BY kind,sha256",
                    (paper_id,),
                )
            )
            if "paper_version_files" in tables
            else ()
        )
        return cls(
            paper.paper_id,
            paper.bibliography,
            paper.source_record_id,
            paper.missing,
            aliases,
            versions,
        )

    @classmethod
    def from_row(cls, row):
        values = dict(row)
        if not re.fullmatch(r"[a-f0-9]{64}", values.get("paper_id", "")):
            raise ValueError("内部论文身份无效")
        authors = values.get("authors")
        try:
            authors = json.loads(authors) if isinstance(authors, str) else authors
        except ValueError:
            authors = []
        values["authors"] = authors if isinstance(authors, list) else []
        fields = {key: values.get(key) for key in BIBLIO_FIELDS}
        from .publication_dates import describe

        info = values.get("date_quality") or describe(
            values.get("year"), values.get("publication_date")
        )
        fields.update(
            publication_date=info["publication_date"],
            publication_date_precision=info["date_precision"],
            source_publication_date=values.get(
                "source_publication_date", values.get("publication_date")
            ),
        )
        missing = tuple(
            k
            for k in ("authors", "abstract", "venue", "doi", "topic")
            if not fields.get(k)
        )
        return cls(values["paper_id"], fields, values["source_record_id"], missing)

    def summary(self):
        """返回仅包含书目完整性的信息；不把书目缺失等同于下载失败。"""
        return {
            "schema_version": SCHEMA_VERSION,
            "missing_fields": list(self.missing),
            "fields": {
                key: {
                    "state": "missing" if key in self.missing else "available",
                    "reason": (
                        "当前未取得，需按来源补充；不代表该信息不存在"
                        if key in self.missing
                        else "已有展示值，来源依据单独保存"
                    ),
                }
                for key in ("authors", "abstract", "venue", "doi", "topic")
            },
            "has_bibliography": bool(
                self.bibliography.get("title") and self.bibliography.get("year")
            ),
        }
