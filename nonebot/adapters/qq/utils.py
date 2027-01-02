from collections.abc import Awaitable, Callable
from functools import partial
from typing import TYPE_CHECKING, Any, Concatenate, Generic, TypeVar, overload
from typing_extensions import ParamSpec

from nonebot.utils import logger_wrapper

if TYPE_CHECKING:
    from .bot import Bot

B = TypeVar("B", bound="Bot")
R = TypeVar("R")
P = ParamSpec("P")
_GroupIdT = TypeVar("_GroupIdT")

log = logger_wrapper("QQ")


def normalize_group_list(value: Any) -> Any:
    """把空列表/空元组视为未传，其余原样交给 pydantic 校验。"""
    if isinstance(value, (list, tuple)):
        return list(value) or None
    return value


def resolve_group_sources(
    group_openids: list[str] | None,
    group_ids: list[_GroupIdT] | None,
) -> tuple[list[str] | None, list[_GroupIdT] | None]:
    """归一化并校验 group_openids/group_ids 二选一与数量上限。"""
    group_openids = normalize_group_list(group_openids)
    group_ids = normalize_group_list(group_ids)
    if (group_openids is None) == (group_ids is None):
        raise ValueError("group_openids 与 group_ids 必须二选一")
    group_count = 0 if group_openids is None else len(group_openids)
    if group_ids is not None:
        group_count = len(group_ids)
    if group_count > 100:
        raise ValueError("group_openids/group_ids 最多 100 个")
    return group_openids, group_ids


def escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def unescape(s: str) -> str:
    return s.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def exclude_none(data: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if v is not None}


class API(Generic[B, P, R]):
    def __init__(self, func: Callable[Concatenate[B, P], Awaitable[R]]) -> None:
        self.func = func

    def __set_name__(self, owner: type[B], name: str) -> None:
        self.name = name

    @overload
    def __get__(self, obj: None, objtype: type[B]) -> "API[B, P, R]": ...

    @overload
    def __get__(self, obj: B, objtype: type[B] | None) -> Callable[P, Awaitable[R]]: ...

    def __get__(
        self, obj: B | None, objtype: type[B] | None = None
    ) -> "API[B, P, R] | Callable[P, Awaitable[R]]":
        if obj is None:
            return self

        return partial(obj.call_api, self.name)  # type: ignore

    async def __call__(self, inst: B, *args: P.args, **kwds: P.kwargs) -> R:
        return await self.func(inst, *args, **kwds)
