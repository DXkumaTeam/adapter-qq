from types import SimpleNamespace

from nonebot.permission import Permission
import pytest

from nonebot.adapters.qq.permission import (
    GROUP_ADMIN,
    GROUP_MEMBER,
    GROUP_OWNER,
    GUILD_ADMIN,
    GUILD_CHANNEL_ADMIN,
    GUILD_OWNER,
)

GUILD_PERMISSIONS = [
    (GUILD_CHANNEL_ADMIN, "5"),
    (GUILD_ADMIN, "2"),
    (GUILD_OWNER, "4"),
]
GROUP_PERMISSIONS = [
    (GROUP_MEMBER, "member"),
    (GROUP_ADMIN, "admin"),
    (GROUP_OWNER, "owner"),
]


async def _run_permission(permission: Permission, event: object) -> bool:
    return any([await checker.call(event) for checker in permission.checkers])


@pytest.mark.asyncio
@pytest.mark.parametrize(("permission", "role"), GUILD_PERMISSIONS)
async def test_guild_permission_matches_role(permission, role):
    event = SimpleNamespace(member=SimpleNamespace(roles=[role]))

    assert await _run_permission(permission, event) is True


@pytest.mark.asyncio
@pytest.mark.parametrize(("permission", "role"), GUILD_PERMISSIONS)
async def test_guild_permission_rejects_missing_member_or_roles(permission, role):
    assert await _run_permission(permission, SimpleNamespace()) is False
    assert (
        await _run_permission(
            permission, SimpleNamespace(member=SimpleNamespace(roles=None))
        )
        is False
    )
    assert (
        await _run_permission(
            permission, SimpleNamespace(member=SimpleNamespace(roles=[]))
        )
        is False
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(("permission", "role"), GROUP_PERMISSIONS)
async def test_group_permission_matches_role(permission, role):
    event = SimpleNamespace(author=SimpleNamespace(member_role=role))

    assert await _run_permission(permission, event) is True


@pytest.mark.asyncio
@pytest.mark.parametrize(("permission", "role"), GROUP_PERMISSIONS)
async def test_group_permission_rejects_missing_author_or_role(permission, role):
    assert await _run_permission(permission, SimpleNamespace()) is False
    assert (
        await _run_permission(
            permission, SimpleNamespace(author=SimpleNamespace(member_role=None))
        )
        is False
    )
    # 单聊作者没有 member_role，不应因此抛异常
    assert (
        await _run_permission(permission, SimpleNamespace(author=SimpleNamespace()))
        is False
    )
