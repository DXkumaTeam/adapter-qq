from typing import Literal
from urllib.parse import urlparse

from nonebot.compat import field_validator, model_validator
from pydantic import BaseModel


def _display_len(text: str) -> int:
    """按微信/QQ 文档口径计长：中文等非 ASCII 字符算 2。"""
    return sum(2 if ord(char) > 127 else 1 for char in text)


# Custom menu
class MenuSwitch(BaseModel):
    switch_id: str | None = None
    default: bool | None = None


class _MenuLinkMixin(BaseModel):
    link: str | None = None

    @field_validator("link")
    @classmethod
    def check_link(cls, v: str | None):
        if v is not None and urlparse(v).scheme != "https":
            raise ValueError("link 必须是 https 地址")
        return v


class SubMenuItem(_MenuLinkMixin):
    name: str | None = None
    type: Literal["send_message", "link"] | None = None
    send_message: str | None = None

    @field_validator("name")
    @classmethod
    def check_name(cls, v: str | None):
        if v is not None and not 1 <= _display_len(v) <= 14:
            raise ValueError("子菜单 name 长度必须为 1-14")
        return v

    @model_validator(mode="after")
    def check_type_field(self):
        if self.type == "send_message" and self.send_message is None:
            raise ValueError("type=send_message 时必须提供 send_message")
        if self.type == "link" and self.link is None:
            raise ValueError("type=link 时必须提供 link")
        return self


class MenuItem(_MenuLinkMixin):
    name: str | None = None
    type: Literal["switch", "send_message", "link", "menu"] | None = None
    sub_menu_items: list[SubMenuItem] | None = None
    send_message: str | None = None
    switch: MenuSwitch | None = None

    @field_validator("name")
    @classmethod
    def check_name(cls, v: str | None):
        if v is not None and not 1 <= _display_len(v) <= 10:
            raise ValueError("name 长度必须为 1-10")
        return v

    @field_validator("sub_menu_items")
    @classmethod
    def check_sub_items(cls, v: list[SubMenuItem] | None):
        if v is not None and len(v) > 5:
            raise ValueError("sub_menu_items 不能超过 5 项")
        return v

    @model_validator(mode="after")
    def check_type_field(self):
        required = {
            "send_message": self.send_message,
            "link": self.link,
            "switch": self.switch,
            "menu": self.sub_menu_items,
        }
        if self.type is not None and not required.get(self.type):
            raise ValueError(f"type={self.type} 时缺少对应字段")
        return self


class Menu(BaseModel):
    items: list[MenuItem] | None = None

    @field_validator("items")
    @classmethod
    def check_items(cls, v: list[MenuItem] | None):
        if v is not None and len(v) > 10:
            raise ValueError("items 不能超过 10 项")
        return v


class MenuReturn(BaseModel):
    version: int | None = None
    menu: Menu | None = None


class MenuVersionReturn(BaseModel):
    version: int | None = None


# Command panel
class PanelItem(_MenuLinkMixin):
    name: str | None = None
    desc: str | None = None
    type: Literal["command", "link"] | None = None
    only_admin: bool | None = None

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
        if v is not None and _display_len(v) > 255:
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
    "Menu",
    "MenuItem",
    "MenuReturn",
    "MenuSwitch",
    "MenuVersionReturn",
    "Panel",
    "PanelItem",
    "PanelListReturn",
    "PanelRecord",
    "PanelReturn",
    "SubMenuItem",
]
