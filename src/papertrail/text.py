"""摘要有效性规则，供来源适配与Spark处理共用，避免占位文本冒充研究内容。"""
ABSTRACT_PLACEHOLDERS = ("no description provided", "no abstract available", "abstract unavailable")


def clean_abstract(value):
    """将空白或明确的占位摘要转为空值，其余文本保留；不按模糊前缀删除正文。"""
    if not value or not value.strip() or value.strip().rstrip(".").lower() in ABSTRACT_PLACEHOLDERS:
        return None
    return value.strip()


def usable_abstract(column):
    """返回与Python规则对应的Spark表达式，不启动Python UDF。"""
    from pyspark.sql import functions as F
    stripped = F.trim(column)
    placeholder = F.lower(F.regexp_replace(stripped, r"\.+$", "")).isin(*ABSTRACT_PLACEHOLDERS)
    return F.when((F.length(stripped) > 0) & ~placeholder, stripped)
