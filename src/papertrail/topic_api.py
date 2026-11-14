"""主题模块HTTP参数适配；权限和事务规则由服务及既有HTTP边界负责。"""

from .topic_service import TopicService


def admin_get(db, user, path, query):
    service = TopicService(db, user)
    value = lambda key, default=None: query.get(key, [default])[0]
    if path.endswith("/monthly-status"):
        from .monthly_hotspots import MonthlyHotspots
        return MonthlyHotspots(db,user).status(value("id"))
    if path.endswith("/hotspot-default"):
        from .hotspot_policy import settings
        return settings(db, user)
    if path.endswith("/settings"):
        return service.settings()
    if path.endswith("/history"):
        return service.history(value("offset", 0), value("limit", 20))
    if path.endswith("/detail"):
        return service.detail(value("id"))
    if path.endswith("/members"):
        return service.members(
            value("series"),
            value("release"),
            value("topic"),
            value("offset", 0),
            value("limit", 20),
            admin=True,
        )
    raise ValueError("主题管理接口不存在")


def admin_post(db, user, path, data):
    service = TopicService(db, user)
    if path.endswith("/monthly-control"):
        from .monthly_hotspots import MonthlyHotspots
        return MonthlyHotspots(db,user).control(data)
    if path.endswith("/hotspot-default"):
        from .hotspot_policy import set_default
        return set_default(db, user, data)
    operation = {
        "generate": service.create,
        "control": service.control,
        "publish": service.publish,
    }.get(path.rsplit("/", 1)[-1])
    if operation is None:
        raise ValueError("主题管理操作不存在")
    return operation(data)
