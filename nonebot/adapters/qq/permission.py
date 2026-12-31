from collections.abc import Collection

from nonebot.permission import Permission

from .event import (
    AtMessageCreateEvent,
    GroupAtMessageCreateEvent,
    GroupMessageCreateEvent,
    MessageCreateEvent,
)


def _guild_roles(event: object) -> Collection[str]:
    member = getattr(event, "member", None)
    return getattr(member, "roles", None) or ()


async def _guild_channel_admin(
    event: AtMessageCreateEvent | MessageCreateEvent,
) -> bool:
    return "5" in _guild_roles(event)


async def _guild_admin(event: AtMessageCreateEvent | MessageCreateEvent) -> bool:
    return "2" in _guild_roles(event)


async def _guild_owner(event: AtMessageCreateEvent | MessageCreateEvent) -> bool:
    return "4" in _guild_roles(event)


GUILD_CHANNEL_ADMIN: Permission = Permission(_guild_channel_admin)
"""匹配任意子频道管理员聊消息类型事件"""
GUILD_ADMIN: Permission = Permission(_guild_admin)
"""匹配任意频道管理员聊消息类型事件"""
GUILD_OWNER: Permission = Permission(_guild_owner)
"""匹配任意频道群主群消息类型事件"""


def _group_role(event: object) -> str | None:
    author = getattr(event, "author", None)
    return getattr(author, "member_role", None)


async def _group_member(
    event: GroupAtMessageCreateEvent | GroupMessageCreateEvent,
) -> bool:
    return _group_role(event) == "member"


async def _group_admin(
    event: GroupAtMessageCreateEvent | GroupMessageCreateEvent,
) -> bool:
    return _group_role(event) == "admin"


async def _group_owner(
    event: GroupAtMessageCreateEvent | GroupMessageCreateEvent,
) -> bool:
    return _group_role(event) == "owner"


GROUP_MEMBER: Permission = Permission(_group_member)
"""匹配任意群员群聊消息类型事件"""
GROUP_ADMIN: Permission = Permission(_group_admin)
"""匹配任意群管理员群聊消息类型事件"""
GROUP_OWNER: Permission = Permission(_group_owner)
"""匹配任意群主群聊消息类型事件"""

__all__ = [
    "GROUP_ADMIN",
    "GROUP_MEMBER",
    "GROUP_OWNER",
    "GUILD_ADMIN",
    "GUILD_CHANNEL_ADMIN",
    "GUILD_OWNER",
]
