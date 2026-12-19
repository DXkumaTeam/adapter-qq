from collections.abc import Callable
from typing import Any, TypeVar, cast
from typing_extensions import ParamSpec

from nonebot.compat import PYDANTIC_V2

if PYDANTIC_V2:
    from nonebot.compat import model_validator
else:
    from pydantic import root_validator

_P = ParamSpec("_P")
_R = TypeVar("_R")


def after_model_validator(func: Callable[_P, _R]) -> Callable[_P, _R]:
    """兼容 pydantic v1/v2 的 after model validator。

    pydantic v1 的 root_validator 只接收 (cls, values) 且 values 是字典，
    这里临时构造实例来复用同一份基于实例的校验逻辑。只支持只读校验
    （检查并抛错或返回 self）；在 v1 下修改 self 字段或返回替换实例不会生效。
    """
    if PYDANTIC_V2:
        return cast(Callable[_P, _R], model_validator(mode="after")(func))

    def check(cls: type[Any], values: dict[str, Any]) -> dict[str, Any]:
        func(cls.construct(**values))
        return values

    check.__name__ = func.__name__
    return cast(
        Callable[_P, _R],
        root_validator(skip_on_failure=True, allow_reuse=True)(check),
    )
