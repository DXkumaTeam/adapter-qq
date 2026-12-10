from typing import Literal

from pydantic import BaseModel


# Custom menu
class MenuSwitch(BaseModel):
    switch_id: str | None = None
    default: bool | None = None


class SubMenuItem(BaseModel):
    name: str | None = None
    type: Literal["send_message", "link"] | None = None
    send_message: str | None = None
    link: str | None = None


class MenuItem(BaseModel):
    name: str | None = None
    type: Literal["switch", "send_message", "link", "menu"] | None = None
    sub_menu_items: list[SubMenuItem] | None = None
    send_message: str | None = None
    link: str | None = None
    switch: MenuSwitch | None = None


class Menu(BaseModel):
    items: list[MenuItem] | None = None


class MenuReturn(BaseModel):
    version: int | None = None
    menu: Menu | None = None


class MenuVersionReturn(BaseModel):
    version: int | None = None


# Command panel
class PanelItem(BaseModel):
    name: str | None = None
    desc: str | None = None
    type: Literal["command", "link"] | None = None
    only_admin: bool | None = None
    link: str | None = None


class Panel(BaseModel):
    items: list[PanelItem] | None = None
    remark: str | None = None
    version: int | None = None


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
