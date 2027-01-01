import json
from typing import Any

from nonebot.drivers import Response
from nonebot.exception import ActionFailed as BaseActionFailed
from nonebot.exception import AdapterException
from nonebot.exception import ApiNotAvailable as BaseApiNotAvailable
from nonebot.exception import NetworkError as BaseNetworkError
from nonebot.exception import NoLogException as BaseNoLogException

from .store import audit_result

_BODY_UNSET: Any = object()


def parse_json_body_with_error(
    content: str | bytes | None,
) -> tuple[Any, Exception | None]:
    """解析响应体 JSON，返回 (数据, 解析错误)。"""
    if not content:
        return None, None
    try:
        return json.loads(content), None
    except Exception as e:
        return None, e


def parse_json_body(content: str | bytes | None) -> Any:
    return parse_json_body_with_error(content)[0]


def get_error_code(body: Any, default: int | str | None = None) -> int | str | None:
    """读取业务错误码：优先 err_code，缺失时回退到鉴权接口的 code。"""
    if not isinstance(body, dict):
        return default
    code: int | str | None = body.get("err_code")
    if code is None:
        code = body.get("code", default)
    return code


def get_trace_id(response: Response, body: Any = _BODY_UNSET) -> str | None:
    """优先读取响应头 X-Tps-trace-ID，缺失时回退到响应体 trace_id。"""
    trace_id = response.headers.get("X-Tps-trace-ID")
    if trace_id:
        return str(trace_id)
    if body is _BODY_UNSET:
        body = parse_json_body(response.content)
    if not isinstance(body, dict):
        return None
    body_trace_id = body.get("trace_id")
    if body_trace_id in (None, ""):
        return None
    return str(body_trace_id)


class QQAdapterException(AdapterException):
    def __init__(self, *args: object):
        super().__init__("qq", *args)


class NoLogException(BaseNoLogException, QQAdapterException):
    pass


class ActionFailed(BaseActionFailed, QQAdapterException):
    def __init__(self, response: Response, body: Any = _BODY_UNSET):
        self.response = response

        self.body: dict | None = None
        parsed: Any
        if body is not _BODY_UNSET:
            parsed = body
        else:
            parsed = parse_json_body(response.content)
        if isinstance(parsed, dict):
            self.body = parsed
        super().__init__(response)

    @property
    def status_code(self) -> int:
        return self.response.status_code

    @property
    def code(self) -> int | str | None:
        if self.body is None:
            return None
        return get_error_code(self.body)

    @property
    def message(self) -> str | None:
        return None if self.body is None else self.body.get("message", None)

    @property
    def data(self) -> dict | None:
        return None if self.body is None else self.body.get("data", None)

    @property
    def trace_id(self) -> str | None:
        return get_trace_id(self.response, self.body)

    def __repr__(self) -> str:
        args = ("code", "message", "data", "trace_id")
        return (
            f"<ActionFailed: {self.status_code}, "
            + ", ".join(f"{k}={v}" for k in args if (v := getattr(self, k)) is not None)
            + ">"
        )

    def __str__(self):
        return self.__repr__()


class UnauthorizedException(ActionFailed):
    pass


class RateLimitException(ActionFailed):
    pass


class NetworkError(BaseNetworkError, QQAdapterException):
    def __init__(self, msg: str | None = None):
        super().__init__()
        self.msg: str | None = msg
        """错误原因"""

    def __repr__(self):
        return f"<NetWorkError message={self.msg}>"

    def __str__(self):
        return self.__repr__()


class ApiNotAvailable(BaseApiNotAvailable, QQAdapterException):
    pass


class AuditException(QQAdapterException):
    """消息审核"""

    def __init__(self, audit_id: str):
        super().__init__()
        self.audit_id = audit_id

    async def get_audit_result(self, timeout: float | None = None):
        """获取审核结果"""
        return await audit_result.fetch(self.audit_id, timeout)


class MessageSegmentConflict(QQAdapterException, ValueError):
    """消息内容或发送参数无法构造出合法的发送请求。

    包括互斥的消息段/字段组合、空消息以及 is_wakeup 与被动回复目标冲突等，
    在真正发起网络请求前于本地校验并抛出，避免构造出会被 QQ 官方 API 拒绝、
    或字段被静默丢弃/覆盖的非法请求；同时继承 ValueError，兼容直接调用 API
    时按参数错误捕获的写法。
    """

    def __init__(self, msg: str):
        super().__init__()
        self.msg = msg
        """冲突原因"""

    def __repr__(self) -> str:
        return f"<MessageSegmentConflict: {self.msg}>"

    def __str__(self) -> str:
        return self.__repr__()
