from collections.abc import Callable
from typing import Any

from nonebot.compat import PYDANTIC_V2

if PYDANTIC_V2:
    from nonebot.compat import model_validator
else:
    from pydantic import root_validator


def after_model_validator(func: Callable[[Any], Any]) -> Any:
    """兼容 pydantic v1/v2 的 after model validator。

    pydantic v1 的 root_validator 只接收 (cls, values) 且 values 是字典，
    这里临时构造实例来复用同一份基于实例的校验逻辑。
    """
    if PYDANTIC_V2:
        return model_validator(mode="after")(func)

    def check(cls, values):
        func(cls.construct(**values))
        return values

    check.__name__ = func.__name__
    return root_validator(skip_on_failure=True, allow_reuse=True)(check)
