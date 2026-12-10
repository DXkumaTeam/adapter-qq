import json
from typing import Any

from nonebot.compat import type_validate_python
from nonebot.drivers import URL, Request, Response
import pytest

from nonebot.adapters.qq.bot import Bot
from nonebot.adapters.qq.config import BotInfo
from nonebot.adapters.qq.models import Channel, Menu, MenuItem, Panel, PanelItem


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
async def test_menu_get_and_put():
    bot, adapter = create_bot({"version": 1, "menu": {"items": []}})

    menu = await bot.get_menu()
    assert adapter.requests[-1].url.path == "/v2/menu"
    assert menu.version == 1

    await bot.put_menu(menu=Menu(items=[MenuItem(type="send_message", name="hi")]))
    assert adapter.requests[-1].method == "PUT"
    assert adapter.requests[-1].json == {
        "menu": {"items": [{"type": "send_message", "name": "hi"}]}
    }


@pytest.mark.asyncio
async def test_panel_crud():
    bot, adapter = create_bot({"panel_id": "PANEL"})

    result = await bot.post_panel(
        scope="c2c",
        panel=Panel(items=[PanelItem(type="command", name="hi")]),
    )
    assert adapter.requests[-1].url.path == "/v2/panels"
    assert adapter.requests[-1].json["scope"] == "c2c"
    assert result.panel_id == "PANEL"

    await bot.put_panel(panel_id="PANEL", panel=Panel(remark="remark"))
    assert adapter.requests[-1].url.path == "/v2/panels/PANEL"
    assert adapter.requests[-1].json == {"panel": {"remark": "remark"}}

    await bot.put_panel_target(panel_id="PANEL", op="add", user_openids=["USER"])
    assert adapter.requests[-1].url.path == "/v2/panels/PANEL/target"
    assert adapter.requests[-1].json == {"op": "add", "user_openids": ["USER"]}

    await bot.delete_panel(panel_id="PANEL")
    assert adapter.requests[-1].method == "DELETE"


@pytest.mark.asyncio
async def test_get_panels_and_panel_detail():
    bot, adapter = create_bot(
        {
            "records": [
                {
                    "panel_id": "PANEL",
                    "scope": "c2c",
                    "panel": {"items": []},
                }
            ],
            "next_cursor": "",
            "is_end": True,
        }
    )

    result = await bot.get_panels(scope="c2c", limit=10)
    assert adapter.requests[-1].url.path == "/v2/panels"
    assert adapter.requests[-1].url.query["scope"] == "c2c"
    assert result.records[0].panel_id == "PANEL"

    adapter.response_content = {
        "panel_id": "PANEL",
        "scope": "c2c",
        "panel": {"items": []},
    }
    detail = await bot.get_panel(panel_id="PANEL")
    assert adapter.requests[-1].url.path == "/v2/panels/PANEL"
    assert detail.panel_id == "PANEL"
