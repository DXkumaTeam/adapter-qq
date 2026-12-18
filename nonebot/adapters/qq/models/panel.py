from typing import Literal

from nonebot.compat import field_validator
from pydantic import BaseModel

from .menu import _display_len, _LinkMixin


# Command panel
class PanelItem(_LinkMixin):
    name: str | None = None
    desc: str | None = None
    type: Literal["command", "link"] | None = None
    only_admin: bool | None = None

    @field_validator("link")
    @classmethod
    def check_panel_link(cls, v: str | None):
        # 字段说明未写协议限制，但错误码 40030008 要求 URL 以 https:// 开头
        if v is not None and not v.lower().startswith("https://"):
            raise ValueError("面板 link 必须以 https:// 开头")
        return v

    @field_validator("name")
    @classmethod
    def check_name(cls, v: str | None):
        if v is not None and not 1 <= _display_len(v) <= 14:
            raise ValueError("面板元素 name 最多 14 个字符")
        return v

    @field_validator("desc")
    @classmethod
    def check_desc(cls, v: str | None):
        if v is not None and _display_len(v) > 30:
            raise ValueError("面板元素 desc 最多 30 个字符")
        return v


class Panel(BaseModel):
    items: list[PanelItem] | None = None
    remark: str | None = None
    version: int | None = None

    @field_validator("items")
    @classmethod
    def check_items(cls, v: list[PanelItem] | None):
        if v is not None and len(v) > 20:
            raise ValueError("items 不能超过 20 项")
        return v

    @field_validator("remark")
    @classmethod
    def check_remark(cls, v: str | None):
        # 面板文档只写“最多 255 个字符”，没有菜单的“约 N 个汉字”口径
        if v is not None and len(v) > 255:
            raise ValueError("remark 最多 255 个字符")
        return v


class PanelRecord(BaseModel):
    panel_id: str
    scope: Literal["c2c", "group", "channel", "dm"]
    target_type: Literal["all", "specific"] | None = None
    panel: Panel
    created_at: str | None = None
    updated_at: str | None = None
    version: int | None = None
    user_openids: list[str] | None = None
    group_openids: list[str] | None = None


class PanelListReturn(BaseModel):
    records: list[PanelRecord]
    next_cursor: str | None = None
    is_end: bool | None = None


class PanelReturn(BaseModel):
    panel_id: str


__all__ = [
    "Panel",
    "PanelItem",
    "PanelListReturn",
    "PanelRecord",
    "PanelReturn",
]
