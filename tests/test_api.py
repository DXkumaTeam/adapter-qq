import json
from typing import Any

from nonebot.compat import type_validate_python
from nonebot.drivers import URL, Request, Response
import pytest

from nonebot.adapters.qq.bot import Bot
from nonebot.adapters.qq.config import BotInfo
from nonebot.adapters.qq.models import Channel, GroupAction


class CapturingAdapter:
    def __init__(self, response_content: dict[str, Any] | None = None):
        self.requests: list[Request] = []
        self.response_content = response_content or {}

    def get_auth_base(self) -> URL:
        return URL("https://api.bot.qq.com/app/getAppAccessToken")

    def get_api_base(self) -> URL:
        return URL("https://api.bot.qq.com/")

    async def request(self, request: Request) -> Response:
        self.requests.append(request)
        if request.url.path.endswith("getAppAccessToken"):
            return Response(
                200,
                content=json.dumps({"access_token": "TOKEN", "expires_in": 7200}),
            )
        return Response(200, content=json.dumps(self.response_content))

    async def _call_api(self, bot: Bot, api: str, **data: Any) -> Any:
        handler = getattr(type(bot), api)
        return await handler.func(bot, **data)


def create_bot(
    response_content: dict[str, Any] | None = None,
) -> tuple[Bot, CapturingAdapter]:
    adapter = CapturingAdapter(response_content)
    bot_info = type_validate_python(BotInfo, {"id": "BOT", "secret": "SECRET"})
    return Bot(adapter, "BOT", bot_info), adapter  # type: ignore[arg-type]


CHANNEL_RESPONSE = {
    "id": "1",
    "guild_id": "GUILD",
    "name": "channel",
    "type": 0,
    "sub_type": 0,
    "position": 1,
}


@pytest.mark.asyncio
async def test_post_channels_uses_speak_permission_field():
    bot, adapter = create_bot(CHANNEL_RESPONSE)

    await bot.post_channels(
        guild_id="GUILD",
        name="channel",
        type=0,
        sub_type=0,
        speak_permission=1,
    )

    assert adapter.requests[-1].json == {
        "name": "channel",
        "type": 0,
        "sub_type": 0,
        "speak_permission": 1,
    }
    assert "speaking_permission" not in adapter.requests[-1].json


@pytest.mark.asyncio
async def test_patch_channel_uses_speak_permission_field():
    bot, adapter = create_bot(CHANNEL_RESPONSE)

    await bot.patch_channel(channel_id="CHANNEL", speak_permission=2)

    assert adapter.requests[-1].json == {"speak_permission": 2}
    assert "speaking_permission" not in adapter.requests[-1].json


def test_channel_parses_string_permissions():
    channel = type_validate_python(
        Channel,
        {
            "id": "1",
            "guild_id": "2",
            "name": "channel",
            "type": 0,
            "sub_type": 0,
            "position": 1,
            "permissions": "0",
        },
    )

    assert channel.permissions == "0"


@pytest.mark.asyncio
async def test_join_approval_strategy_crud():
    bot, adapter = create_bot(
        {
            "strategy_id": "STRATEGY",
            "is_enable": "on",
            "expire_at": "2027-08-05T15:30:16+08:00",
        }
    )

    created = await bot.post_join_approval_strategy(
        group_openids=["GROUP"], is_enable="on"
    )
    assert adapter.requests[-1].url.path == "/v2/groups/join_approval_strategy"
    assert adapter.requests[-1].json == {
        "group_openids": ["GROUP"],
        "is_enable": "on",
    }
    assert created.strategy_id == "STRATEGY"

    adapter.response_content = {"is_enable": "off"}
    updated = await bot.patch_join_approval_strategy(
        strategy_id="STRATEGY",
        is_enable="off",
        group_action=GroupAction(op="del", group_openids=["GROUP"]),
    )
    assert adapter.requests[-1].json == {
        "is_enable": "off",
        "group_action": {"op": "del", "group_openids": ["GROUP"]},
    }
    assert updated.is_enable == "off"

    await bot.delete_join_approval_strategy(strategy_id="STRATEGY")
    assert adapter.requests[-1].method == "DELETE"

    await bot.execute_join_approval_strategy(strategy_id="STRATEGY")
    assert adapter.requests[-1].url.path == (
        "/v2/groups/join_approval_strategy/STRATEGY/execute"
    )


@pytest.mark.asyncio
async def test_join_approval_strategy_group_limits():
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="二选一"):
        await bot.post_join_approval_strategy()

    with pytest.raises(ValueError, match="最多 100"):
        await bot.post_join_approval_strategy(group_ids=list(range(101)))

    with pytest.raises(ValueError, match="二选一"):
        await bot.post_join_approval_strategy(group_ids=[1], group_openids=["GROUP"])


@pytest.mark.asyncio
async def test_whitelist_users_limit():
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="最多 10000"):
        await bot.post_join_approval_strategy_whitelist_users(
            strategy_id="STRATEGY", op="add", whitelist_users=["1"] * 10001
        )


@pytest.mark.asyncio
async def test_join_approval_strategy_list_and_whitelist():
    bot, adapter = create_bot(
        {
            "strategies": [{"strategy_id": "STRATEGY", "is_enable": "on"}],
            "next_cursor": "",
        }
    )

    result = await bot.get_join_approval_strategies(limit=10)
    assert adapter.requests[-1].url.query["limit"] == "10"
    assert result.strategies[0].strategy_id == "STRATEGY"

    adapter.response_content = {
        "strategy_id": "STRATEGY",
        "whitelist_user_count": 2,
    }
    whitelist = await bot.post_join_approval_strategy_whitelist_users(
        strategy_id="STRATEGY", op="add", whitelist_users=["123"]
    )
    assert adapter.requests[-1].json == {
        "op": "add",
        "whitelist_users": ["123"],
    }
    assert whitelist.whitelist_user_count == 2
