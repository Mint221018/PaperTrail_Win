"""来源记录的共享Spark schema，确保采集、质量校验和处理读取同一字段协议。"""

def source_schema():
    """返回来源JSONL的固定schema，缺失字段保持null。"""
    from pyspark.sql import types as T
    from .paper_model import SCHEMA_VERSION
    return T.StructType([
        T.StructField(name, kind, True, metadata={"papertrail_schema_version": SCHEMA_VERSION}) for name, kind in [
            ("source", T.StringType()), ("source_record_id", T.StringType()),
            ("batch_id", T.StringType()), ("collected_at", T.StringType()),
            ("title", T.StringType()), ("year", T.LongType()),
            ("publication_date", T.StringType()), ("document_type", T.StringType()),
            ("doi", T.StringType()), ("authors", T.ArrayType(T.StringType())),
            ("venue", T.StringType()), ("abstract", T.StringType()),
            # 附加来源质量字段只进入原始记录/Parquet，不要求改现有业务表。
            *[(name, T.StringType()) for name in (
                "abstract_original", "abstract_status", "abstract_reason", "abstract_rule_version",
                "abstract_source", "abstract_source_id", "abstract_observed_at", "abstract_evidence",
                "abstract_recovery_reason",
            )],
            ("references", T.ArrayType(T.StringType())), ("cited_by_count", T.LongType()),
            ("topic", T.StringType()), ("source_updated_at", T.StringType()),
            ("venue_source_id", T.StringType()), ("topic_id", T.StringType()),
            ("primary_field_id", T.StringType()), ("primary_subfield_id", T.StringType()),
            ("is_retracted", T.BooleanType()), ("sample_year", T.LongType()),
            ("sample_query", T.StringType()), ("scope_version", T.StringType()),
            ("date_precision", T.StringType()), ("original_venue", T.StringType()),
            ("catalog_entry_id", T.StringType()), ("ccf_rank", T.StringType()),
            ("ccf_edition", T.StringType()), ("paper_eligibility", T.StringType()),
            ("_corrupt_record", T.StringType()),
        ]
    ])
