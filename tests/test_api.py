from datetime import datetime, timezone
import json
from typing import Any

from nonebot.compat import type_validate_python
from nonebot.drivers import URL, Request, Response
import pytest

from nonebot.adapters.qq.bot import Bot
from nonebot.adapters.qq.config import BotInfo
from nonebot.adapters.qq.event import C2CMsgReceiveEvent, GroupMsgReceiveEvent
from nonebot.adapters.qq.message import MessageSegment
from nonebot.adapters.qq.models import (
    Channel,
    InputNotify,
    MessageCard,
    MessageCardContent,
    MessageMarkdown,
)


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


GUILD_MESSAGE_RESPONSE = {
    "id": "MESSAGE",
    "channel_id": "CHANNEL",
    "guild_id": "GUILD",
    "author": {"id": "BOT"},
}


@pytest.mark.asyncio
async def test_send_replies_to_c2c_msg_receive_event():
    bot, adapter = create_bot()
    event = C2CMsgReceiveEvent(
        event_id="EVENT",
        timestamp=datetime.now(timezone.utc),
        openid="USER",
    )

    await bot.send(event, "hi")

    request = adapter.requests[-1]
    assert request.url.path == "/v2/users/USER/messages"
    assert request.json["content"] == "hi"
    assert request.json["event_id"] == "EVENT"


@pytest.mark.asyncio
async def test_send_replies_to_group_msg_receive_event():
    bot, adapter = create_bot()
    event = GroupMsgReceiveEvent(
        event_id="EVENT",
        timestamp=datetime.now(timezone.utc),
        group_openid="GROUP",
        op_member_openid="OPERATOR",
    )

    await bot.send(event, "hi")

    request = adapter.requests[-1]
    assert request.url.path == "/v2/groups/GROUP/messages"
    assert request.json["content"] == "hi"
    assert request.json["event_id"] == "EVENT"


@pytest.mark.asyncio
async def test_send_to_channel_drops_unsupported_stream_field():
    bot, adapter = create_bot(GUILD_MESSAGE_RESPONSE)

    await bot.send_to_channel(
        channel_id="CHANNEL", message=MessageSegment.stream(1, None, 0)
    )

    assert "stream" not in adapter.requests[-1].json


@pytest.mark.asyncio
async def test_send_to_dms_drops_unsupported_stream_field():
    bot, adapter = create_bot(GUILD_MESSAGE_RESPONSE)

    await bot.send_to_dms(guild_id="GUILD", message=MessageSegment.stream(1, None, 0))

    assert adapter.requests[-1].url.path == "/dms/GUILD/messages"
    assert "stream" not in adapter.requests[-1].json


def _card() -> MessageCard:
    return MessageCard(
        type="tuwen",
        content=MessageCardContent(
            title="标题",
            description="描述",
            url="https://example.com",
            pic_url="https://example.com/a.png",
        ),
    )


@pytest.mark.asyncio
async def test_send_to_c2c_card_sets_msg_type_8():
    bot, adapter = create_bot()

    await bot.send_to_c2c(openid="USER", message=MessageSegment.card(_card()))

    data = adapter.requests[-1].json
    assert data["msg_type"] == 8
    assert data["card"]["type"] == "tuwen"
    assert "content" not in data


@pytest.mark.asyncio
async def test_send_to_c2c_input_notify_sets_msg_type_6():
    bot, adapter = create_bot()

    await bot.send_to_c2c(
        openid="USER",
        message=MessageSegment.input_notify(
            InputNotify(input_type=1, input_second=30)
        ),
        is_wakeup=True,
    )

    data = adapter.requests[-1].json
    assert data["msg_type"] == 6
    assert data["input_notify"] == {"input_type": 1, "input_second": 30}
    assert data["is_wakeup"] is True


@pytest.mark.asyncio
async def test_send_to_group_card_sets_msg_type_8():
    bot, adapter = create_bot()

    await bot.send_to_group(group_openid="GROUP", message=MessageSegment.card(_card()))

    data = adapter.requests[-1].json
    assert data["msg_type"] == 8
    assert data["card"]["type"] == "tuwen"


def test_force_verify_image_resource_is_serialized():
    markdown = MessageMarkdown(content="# hi", force_verify_image_resource=True)

    assert markdown.dict(exclude_none=True) == {
        "content": "# hi",
        "force_verify_image_resource": True,
    }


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
