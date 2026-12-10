import json
from typing import Any

from nonebot.compat import type_validate_python
from nonebot.drivers import URL, Request, Response
import pytest

from nonebot.adapters.qq.bot import Bot
from nonebot.adapters.qq.config import BotInfo
from nonebot.adapters.qq.exception import MessageSegmentConflict
from nonebot.adapters.qq.message import MessageSegment
from nonebot.adapters.qq.models import (
    Button,
    Channel,
    InlineKeyboard,
    InlineKeyboardRow,
    InputNotify,
    MessageCard,
    MessageCardContent,
    MessageKeyboard,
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
        message=MessageSegment.input_notify(InputNotify(input_type=1, input_second=30)),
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


def test_segment_map_accepts_stream_segments():
    segment = type_validate_python(
        MessageSegment,
        {"type": "stream", "data": {"stream": {"state": 1, "index": 0}}},
    )

    assert segment.type == "stream"
    assert segment.data["stream"].index == 0


def test_markdown_rejects_template_with_content():
    with pytest.raises(ValueError, match="互斥"):
        type_validate_python(MessageMarkdown, {"template_id": 1, "content": "content"})


def test_keyboard_requires_exactly_one_payload():
    with pytest.raises(ValueError, match="只能提供一个"):
        type_validate_python(MessageKeyboard, {})


def test_input_notify_rejects_seconds_over_60():
    with pytest.raises(ValueError, match="1-60"):
        InputNotify(input_second=61)


def test_card_rejects_http_and_overlong_title():
    with pytest.raises(ValueError, match="https"):
        MessageCardContent(
            title="t", description="d", url="http://a", pic_url="https://b"
        )
    with pytest.raises(ValueError, match="1-50"):
        MessageCardContent(
            title="t" * 51, description="d", url="https://a", pic_url="https://b"
        )


@pytest.mark.asyncio
async def test_channel_send_ignores_card_and_input_notify_fields():
    bot, adapter = create_bot(
        {
            "id": "MESSAGE",
            "channel_id": "CHANNEL",
            "guild_id": "GUILD",
            "author": {"id": "BOT"},
        }
    )

    await bot.send_to_channel(
        channel_id="CHANNEL", message=MessageSegment.card(_card())
    )
    assert "card" not in adapter.requests[-1].json

    await bot.send_to_channel(
        channel_id="CHANNEL", message=MessageSegment.input_notify(InputNotify())
    )
    assert "input_notify" not in adapter.requests[-1].json


@pytest.mark.asyncio
async def test_c2c_text_is_escaped():
    bot, adapter = create_bot()

    await bot.send_to_c2c(openid="USER", message="a & b < c")

    assert adapter.requests[-1].json["content"] == "a &amp; b &lt; c"


@pytest.mark.asyncio
async def test_is_wakeup_conflicts_with_msg_id():
    bot, _ = create_bot()

    with pytest.raises(MessageSegmentConflict):
        await bot.send_to_c2c(openid="USER", message="hi", msg_id="M", is_wakeup=True)


def test_keyboard_limits_rows_and_buttons():
    with pytest.raises(ValueError, match="5"):
        InlineKeyboard(rows=[InlineKeyboardRow() for _ in range(6)])
    with pytest.raises(ValueError, match="5"):
        InlineKeyboardRow(buttons=[Button() for _ in range(6)])


@pytest.mark.asyncio
async def test_card_rejects_mention_segment():
    bot, _ = create_bot()

    with pytest.raises(MessageSegmentConflict):
        await bot.send_to_c2c(
            openid="USER",
            message=MessageSegment.card(_card()) + MessageSegment.mention_user("USER"),
        )


@pytest.mark.asyncio
async def test_input_notify_rejects_emoji_segment():
    bot, _ = create_bot()

    with pytest.raises(MessageSegmentConflict):
        await bot.send_to_c2c(
            openid="USER",
            message=MessageSegment.input_notify(InputNotify())
            + MessageSegment.emoji("1"),
        )


@pytest.mark.asyncio
async def test_card_allows_keyboard_segment():
    bot, adapter = create_bot({"id": "MESSAGE"})

    await bot.send_to_c2c(
        openid="USER",
        message=MessageSegment.card(_card())
        + MessageSegment.keyboard(MessageKeyboard(content=InlineKeyboard())),
    )

    assert adapter.requests[-1].json["msg_type"] == 8
