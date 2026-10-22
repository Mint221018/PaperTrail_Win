"""OpenAlex设置服务：账户隔离、真实验证与预算展示，HTTP层不处理密钥细节。"""

from urllib.error import URLError

from . import credentials
from .source_budget import OpenAlexClient, DeferredRequest, budget_row, quota_view
from .store import connect


def settings(database, user):
    """当前用户可见设置及其实际生效预算，不向普通用户借用服务级凭据。"""
    result = credentials.metadata(database, user["id"])
    try:
        credential = credentials.resolve(
            database, user["id"], allow_environment=user["role"] == "admin"
        )
        with connect(database) as db:
            result["budget"] = quota_view(
                budget_row(db, credential), credential=credential
            )
    except ValueError as error:
        result["storage_error"] = str(error)
    return result


def change(database, user, data, client_factory=None):
    """保存/验证/移除仅作用于当前会话用户；网络失败时仍保留已保存Key。"""
    client_factory = client_factory or OpenAlexClient
    action = data.get("action")
    if action == "remove":
        credentials.remove(database, user["id"])
        return {
            **settings(database, user),
            "message": "已移除个人Key，后续请求使用默认配置",
        }
    if action not in ("save", "verify"):
        raise ValueError("未知Key设置操作")
    if action == "save":
        credentials.save(database, user["id"], data.get("key"))
    credential = credentials.resolve(
        database, user["id"], allow_environment=user["role"] == "admin"
    )
    if not credential.key:
        return {
            **settings(database, user),
            "message": "未配置Key，仍可使用无Key访问；无需进行Key验证",
        }
    status, message = "valid", "OpenAlex验证通过，后续请求将使用当前Key"
    try:
        # 官方额度端点验证认证并读取响应头，不通过抓取论文列表来测试Key。
        client_factory(database, credential=credential).get(
            "https://api.openalex.org/rate-limit", require_list=False
        )
    except DeferredRequest as error:
        status = error.state
        message = (
            "Key未被接受，请确认邮箱已验证且Key正确"
            if status == "needs_auth"
            else str(error)
        )
    except (URLError, TimeoutError, OSError, ValueError):
        status, message = "unavailable", "Key已保留，当前无法完成验证，请稍后重试"
    if credential.revision and not credentials.record_verification(
        database, user["id"], credential.revision, status
    ):
        message = "验证期间Key设置已变更，请重新验证当前Key"
    return {**settings(database, user), "message": message}
