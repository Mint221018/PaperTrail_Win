"""命名HTTP适配；设置验证在事务结束后请求来源，其他写入统一短事务。"""

from .store import connect, write_retry
from .naming_service import NamingService, configuration
from .naming_provider import DeepSeekClient, ProviderFailure


def get(database, user, path, query):
    value = lambda key: query.get(key, [None])[0]
    with connect(database) as db:
        service = NamingService(db, database, user)
        if path.endswith("/settings"):
            return service.settings()
        if path.endswith("/status"):
            return service.status(value("job_id"), value("topic_no"))
        if path.endswith("/detail"):
            return service.detail(value("id"))
    raise ValueError("命名接口不存在")


def post(database, user, path, data):
    action = path.rsplit("/", 1)[-1]
    if action == "verify":
        with connect(database) as db:
            NamingService(db, database, user)
            config = configuration(db, database, secret=True)
        try:
            response = DeepSeekClient().complete(
                config["key"],
                config["model"],
                [
                    dict(role="system", content="仅返回JSON。"),
                    dict(role="user", content='返回 {"ok":true}'),
                ],
                max_tokens=32,
            )
            return dict(
                message="连接成功；实际可用模型：" + config["model"],
                usage=response["usage"],
            )
        except ProviderFailure as failure:
            return dict(message=str(failure), valid=False)
    methods = {
        "settings": "configure",
        "generate": "generate",
        "cancel": "cancel",
        "publish": "publish",
    }
    if action not in methods:
        raise ValueError("命名操作不存在")
    return write_retry(
        database,
        lambda db: getattr(NamingService(db, database, user), methods[action])(data),
    )
