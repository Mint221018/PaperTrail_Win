"""OpenAlex收录范围规则：区分主要分类与任一主题相关，不承诺完整覆盖。

类别依据官方fields/17的11个子领域。来源分类是模型预测，跨学科和未分类
记录仍可能遗漏；本模块只保证请求过滤与响应核对使用同一项范围约定。
"""

COMPUTER_FIELD_ID = "17"
COMPUTER_SUBFIELD_IDS = frozenset(str(value) for value in range(1702, 1713))


def _validated_group(group_id):
    if isinstance(group_id, bool) or not isinstance(group_id, (str, int)):
        raise ValueError("请选择有效的计算机论文范围")
    try:
        group_id = int(group_id)
    except ValueError as error:
        raise ValueError("请选择有效的计算机论文范围") from error
    if group_id not in (0, -1) and str(group_id) not in COMPUTER_SUBFIELD_IDS:
        raise ValueError("请选择有效的计算机论文范围")
    return group_id


def group_filter(group_id):
    """返回所选范围的OpenAlex过滤项；未知范围抛出ValueError。

    0表示计算机主要分类，-1表示任一主题与计算机有关；其他值限定主要子领域。
    日期和分页由调用方另加，避免范围规则与采集检查点混在一起。
    """
    group_id = _validated_group(group_id)
    if group_id == 0:
        return "primary_topic.field.id:17"
    if group_id == -1:
        return "topics.field.id:17"
    return f"primary_topic.subfield.id:{group_id}"


def _entity_id(entity):
    if not isinstance(entity, dict):
        return ""
    value = entity.get("id")
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return ""
    return str(value).rstrip("/").rsplit("/", 1)[-1]


def _is_computer_topic(topic):
    if not isinstance(topic, dict):
        return False
    field_id = _entity_id(topic.get("field"))
    if field_id:
        # 有明确学科时以其为准；缺字段的旧缓存才按已知子领域向上推断。
        return field_id == COMPUTER_FIELD_ID
    return _entity_id(topic.get("subfield")) in COMPUTER_SUBFIELD_IDS


def work_matches_group(work, group_id):
    """核对一条来源记录是否满足所选范围；缺失或异常分类不猜测为命中。

    主要分类仅检查primary_topic；相关范围合并topics及primary_topic，兼容
    来源或旧缓存未在topics中重复主要主题的情况。未知范围抛出ValueError。
    """
    group_id = _validated_group(group_id)
    if not isinstance(work, dict):
        return False
    primary = work.get("primary_topic")
    if group_id == 0:
        return _is_computer_topic(primary)
    if group_id == -1:
        topics = work.get("topics")
        topics = topics if isinstance(topics, list) else []
        return any(_is_computer_topic(topic) for topic in [primary, *topics])
    return isinstance(primary, dict) and _entity_id(primary.get("subfield")) == str(
        group_id
    )
