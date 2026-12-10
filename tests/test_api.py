import json
from typing import Any

from nonebot.compat import type_validate_python
from nonebot.drivers import URL, Request, Response
import pytest

from nonebot.adapters.qq.bot import Bot
from nonebot.adapters.qq.config import BotInfo
from nonebot.adapters.qq.exception import MessageSegmentConflict
from nonebot.adapters.qq.message import MessageSegment
from nonebot.adapters.qq.models import Channel, MessageMarkdown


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
async def test_get_user_info():
    bot, adapter = create_bot(
        {
            "username": "user",
            "avatar": "https://example.com/a.png",
            "allow_proactive_msg": True,
        }
    )

    info = await bot.get_user_info(user_openid="USER")

    assert adapter.requests[-1].url.path == "/v2/users/USER/info"
    assert info.username == "user"
    assert info.allow_proactive_msg is True


def test_stream_segment_id_is_optional():
    segment = MessageSegment.stream(1, index=0)

    assert segment.data["stream"].id is None
    assert segment.data["stream"].index == 0


@pytest.mark.asyncio
async def test_c2c_stream_segment_routes_to_stream_api():
    bot, adapter = create_bot({"id": "STREAM"})

    await bot.send_to_c2c(
        openid="USER",
        message=MessageSegment.text("hi") + MessageSegment.stream(1, None, 0),
    )

    request = adapter.requests[-1]
    assert request.url.path == "/v2/users/USER/stream_messages"
    assert request.json["content_raw"] == "hi"
    assert request.json["input_state"] == 1
    assert request.json["index"] == 0
    assert request.json["content_type"] == "text"


@pytest.mark.asyncio
async def test_c2c_stream_rejects_other_segments():
    bot, _ = create_bot({"id": "STREAM"})

    with pytest.raises(MessageSegmentConflict, match="只能与 text/markdown"):
        await bot.send_to_c2c(
            openid="USER",
            message=MessageSegment.stream(1, None, 0)
            + MessageSegment.image("https://example.com/a.png"),
        )


@pytest.mark.asyncio
async def test_c2c_stream_allows_wakeup_with_msg_id():
    bot, adapter = create_bot({"id": "STREAM"})

    await bot.send_to_c2c(
        openid="USER",
        message=MessageSegment.text("hi") + MessageSegment.stream(1, None, 0),
        msg_id="MSG",
        is_wakeup=True,
    )

    data = adapter.requests[-1].json
    assert data["is_wakeup"] is True
    assert data["msg_id"] == "MSG"


@pytest.mark.asyncio
async def test_c2c_non_stream_still_rejects_wakeup_with_msg_id():
    bot, _ = create_bot()

    with pytest.raises(MessageSegmentConflict, match="is_wakeup"):
        await bot.send_to_c2c(openid="USER", message="hi", msg_id="MSG", is_wakeup=True)


@pytest.mark.asyncio
async def test_c2c_stream_segment_uses_markdown_content():
    bot, adapter = create_bot({"id": "STREAM"})

    await bot.send_to_c2c(
        openid="USER",
        message=MessageSegment.markdown(MessageMarkdown(content="**hi**"))
        + MessageSegment.stream(10, "STREAM_ID", 1),
    )

    request = adapter.requests[-1]
    assert request.json["content_raw"] == "**hi**"
    assert request.json["content_type"] == "markdown"
    assert request.json["input_state"] == 10
    assert request.json["stream_msg_id"] == "STREAM_ID"


@pytest.mark.asyncio
async def test_post_stream_messages():
    bot, adapter = create_bot({"id": "STREAM", "remain_msg_len": 100})

    result = await bot.post_stream_messages(
        openid="USER",
        content_raw="hello",
        index=0,
        input_state=1,
        content_type="markdown",
        input_mode="replace",
        msg_id="MSG",
        msg_seq=1,
    )

    request = adapter.requests[-1]
    assert request.url.path == "/v2/users/USER/stream_messages"
    assert request.json == {
        "input_mode": "replace",
        "input_state": 1,
        "index": 0,
        "content_type": "markdown",
        "content_raw": "hello",
        "msg_id": "MSG",
        "msg_seq": 1,
    }
    assert result.id == "STREAM"
    assert result.remain_msg_len == 100


@pytest.mark.asyncio
async def test_generate_url_link():
    bot, adapter = create_bot({"data": {"url": "https://example.com/link"}})

    result = await bot.generate_url_link(callback_data="cb")

    request = adapter.requests[-1]
    assert request.url.path == "/v2/generate_url_link"
    assert request.json == {"callback_data": "cb"}
    assert result.data.url == "https://example.com/link"


@pytest.mark.asyncio
async def test_generate_url_link_rejects_long_callback_data():
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="32"):
        await bot.generate_url_link(callback_data="x" * 33)
