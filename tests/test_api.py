import asyncio
from base64 import b64encode, encodebytes
from datetime import datetime, timedelta, timezone
import hashlib
import json
from types import SimpleNamespace
from typing import Any, cast

from nonebot.compat import model_dump, type_validate_python
from nonebot.drivers import URL, Request, Response
import pytest

from nonebot.adapters.qq.bot import (
    MD5_10M_BYTES,
    Bot,
    _retry_upload_call,
    _slice_upload_parts,
)
from nonebot.adapters.qq.config import BotInfo
from nonebot.adapters.qq.event import (
    C2CMessageCreateEvent,
    C2CMsgReceiveEvent,
    ForumPublishAuditResult,
    ForumThreadCreateEvent,
    GroupBotRecvScopeChangeEvent,
    GroupMessageCreateEvent,
    GroupMsgReceiveEvent,
    GuildMemberAddEvent,
    MessageReactionAddEvent,
    OpenForumThreadCreateEvent,
)
from nonebot.adapters.qq.exception import (
    ActionFailed,
    AuditException,
    MessageSegmentConflict,
    NetworkError,
)
from nonebot.adapters.qq.message import Message, MessageSegment
from nonebot.adapters.qq.models import (
    APIPermission,
    Button,
    Channel,
    ChannelPermissions,
    EmojiType,
    GroupAction,
    InlineKeyboard,
    InlineKeyboardRow,
    InputNotify,
    Menu,
    MenuItem,
    MessageArk,
    MessageCard,
    MessageCardContent,
    MessageEmbed,
    MessageKeyboard,
    MessageMarkdown,
    Panel,
    PanelItem,
    PanelRecord,
    PostC2CFilesPrepareReturn,
    PostGroupFilesPrepareReturn,
    QQMessage,
    RecommendChannel,
    RemindType,
    RichObject,
    RichText,
    RichTextInfo,
    SetMemberMuteState,
    SubMenuItem,
    SuggestPrompt,
    UploadConfig,
)


class CapturingAdapter:
    def __init__(self, response_content: dict[str, Any] | None = None):
        self.requests: list[Request] = []
        self.response_content = response_content or {}
        self.response_headers: dict[str, str] = {}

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
        return Response(
            200,
            headers=self.response_headers,
            content=json.dumps(self.response_content),
        )

    async def _call_api(self, bot: Bot, api: str, **data: Any) -> Any:
        handler = getattr(type(bot), api)
        return await handler.func(bot, **data)


def _bot_for_adapter(adapter: CapturingAdapter) -> Bot:
    bot_info = type_validate_python(BotInfo, {"id": "BOT", "secret": "SECRET"})
    return Bot(adapter, "BOT", bot_info)  # type: ignore[arg-type]


class TokenRefreshingAdapter(CapturingAdapter):
    """鉴权接口返回递增 token，API 响应按给定顺序回放。"""

    def __init__(self, api_responses: list[Response | Exception] | None = None):
        super().__init__()
        self.api_responses = list(api_responses or [])
        self.api_calls = 0
        self.api_auth_headers: list[str] = []

    async def request(self, request: Request) -> Response:
        self.requests.append(request)
        if request.url.path.endswith("getAppAccessToken"):
            token_calls = sum(
                1 for r in self.requests if r.url.path.endswith("getAppAccessToken")
            )
            return Response(
                200,
                content=json.dumps(
                    {"access_token": f"TOKEN{token_calls}", "expires_in": 7200}
                ),
            )
        self.api_calls += 1
        self.api_auth_headers.append(request.headers.get("Authorization", ""))
        if self.api_responses:
            response = self.api_responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response
        return Response(200, content=json.dumps({"id": "OK"}))


def create_bot(
    response_content: dict[str, Any] | None = None,
) -> tuple[Bot, CapturingAdapter]:
    adapter = CapturingAdapter(response_content)
    return _bot_for_adapter(adapter), adapter


CHANNEL_RESPONSE = {
    "id": "1",
    "guild_id": "GUILD",
    "name": "channel",
    "type": 0,
    "sub_type": 0,
    "position": 1,
}


def _upload_prepare_response() -> dict[str, Any]:
    return {
        "upload_id": "UPLOAD",
        "block_size": "4",
        "parts": [{"index": 0, "presigned_url": "https://upload/part"}],
        "upload_config": {"concurrency": 1, "retry_timeout": 5, "retry_delay": 1},
    }


def _make_upload_prepare(
    *,
    block_size: str = "4",
    parts: list[dict[str, Any]] | None = None,
    concurrency: int = 1,
) -> PostC2CFilesPrepareReturn:
    if parts is None:
        parts = [{"index": 0, "presigned_url": "https://upload/part"}]
    return type_validate_python(
        PostC2CFilesPrepareReturn,
        {
            "upload_id": "UPLOAD",
            "block_size": block_size,
            "parts": parts,
            "upload_config": {
                "concurrency": concurrency,
                "retry_timeout": 5,
                "retry_delay": 1,
            },
        },
    )


def _record_sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr("nonebot.adapters.qq.bot.asyncio.sleep", fake_sleep)
    return sleeps


@pytest.mark.asyncio
async def test_post_channels_uses_speak_permission_field():
    bot, adapter = create_bot(CHANNEL_RESPONSE)

    await bot.post_channels(
        guild_id="GUILD",
        name="channel",
        type=0,
        sub_type=0,
        position=1,
        speak_permission=1,
    )

    assert adapter.requests[-1].json == {
        "name": "channel",
        "type": 0,
        "sub_type": 0,
        "position": 1,
        "speak_permission": 1,
    }
    assert "speaking_permission" not in adapter.requests[-1].json


@pytest.mark.asyncio
async def test_patch_channel_uses_speak_permission_field():
    bot, adapter = create_bot(CHANNEL_RESPONSE)

    await bot.patch_channel(channel_id="CHANNEL", speak_permission=2, parent_id="1")

    assert adapter.requests[-1].json == {"speak_permission": 2, "parent_id": "1"}
    assert "speaking_permission" not in adapter.requests[-1].json


@pytest.mark.asyncio
async def test_patch_channel_keeps_type_sub_type_compat():
    bot, adapter = create_bot(CHANNEL_RESPONSE)

    await bot.patch_channel(channel_id="CHANNEL", name="renamed", type=0, sub_type=0)

    assert adapter.requests[-1].json == {
        "name": "renamed",
        "type": 0,
        "sub_type": 0,
    }


@pytest.mark.asyncio
async def test_post_channels_position_is_optional():
    bot, adapter = create_bot(CHANNEL_RESPONSE)

    await bot.post_channels(guild_id="GUILD", name="channel", type=0, sub_type=0)

    data = adapter.requests[-1].json
    assert data == {"name": "channel", "type": 0, "sub_type": 0}
    assert "position" not in data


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


def test_channel_permissions_parses_string_permissions():
    permissions = type_validate_python(
        ChannelPermissions,
        {"channel_id": "CHANNEL", "role_id": "ROLE", "permissions": "5"},
    )

    assert permissions.permissions == "5"


@pytest.mark.asyncio
async def test_post_channels_group_position_must_be_at_least_two():
    bot, adapter = create_bot(CHANNEL_RESPONSE)

    with pytest.raises(ValueError, match=">= 2"):
        await bot.post_channels(
            guild_id="GUILD", name="group", type=4, sub_type=0, position=1
        )

    await bot.post_channels(
        guild_id="GUILD", name="group", type=4, sub_type=0, position=2
    )
    assert adapter.requests[-1].json["position"] == 2


def test_upload_prepare_parses_block_size_as_string():
    prepare = type_validate_python(
        PostC2CFilesPrepareReturn,
        {
            "upload_id": "UPLOAD",
            "block_size": 10485760,
            "parts": [
                {
                    "index": 0,
                    "presigned_url": "https://upload/part",
                    "block_size": "10485760",
                }
            ],
            "upload_config": {"concurrency": 1, "retry_timeout": 300, "retry_delay": 1},
        },
    )

    assert prepare.block_size == "10485760"
    assert prepare.parts[0].block_size == "10485760"

    group_prepare = type_validate_python(
        PostGroupFilesPrepareReturn,
        {
            "upload_id": "UPLOAD",
            "block_size": 10485760,
            "parts": [
                {
                    "index": 0,
                    "presigned_url": "https://upload/part",
                    "block_size": 10485760,
                }
            ],
            "upload_config": {"concurrency": 1, "retry_timeout": 300, "retry_delay": 1},
        },
    )
    assert group_prepare.block_size == "10485760"
    assert group_prepare.parts[0].block_size == "10485760"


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
async def test_send_replies_to_c2c_message_event_with_user_openid():
    bot, adapter = create_bot()
    event = type_validate_python(
        C2CMessageCreateEvent,
        {
            "id": "MESSAGE",
            "content": "hi",
            "timestamp": "2026-08-05T12:51:27+08:00",
            "author": {"id": "AUTHOR_ID", "user_openid": "USER_OPENID"},
        },
    )

    await bot.send(event, "hi")

    assert adapter.requests[-1].url.path == "/v2/users/USER_OPENID/messages"
    assert adapter.requests[-1].json["msg_id"] == "MESSAGE"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("event_cls", "payload", "expected_path"),
    [
        pytest.param(
            C2CMessageCreateEvent,
            {
                "id": "MESSAGE",
                "content": "hi",
                "timestamp": "2026-08-05T12:51:27+08:00",
                "author": {"id": "AUTHOR_ID", "user_openid": "USER_OPENID"},
                "message_scene": {
                    "source": "default",
                    "ext": ["msg_idx=REFIDX_CURRENT=", "auth_token=test"],
                },
            },
            "/v2/users/USER_OPENID/messages",
            id="c2c",
        ),
        pytest.param(
            GroupMessageCreateEvent,
            {
                "id": "MESSAGE",
                "content": "hi",
                "timestamp": "2026-08-05T12:51:27+08:00",
                "group_openid": "GROUP",
                "author": {"id": "AUTHOR_ID", "member_openid": "MEMBER_OPENID"},
                "message_scene": {
                    "source": "default",
                    "ext": ["msg_idx=REFIDX_CURRENT=", "auth_token=test"],
                },
            },
            "/v2/groups/GROUP/messages",
            id="group",
        ),
    ],
)
async def test_send_message_event_uses_message_scene_msg_idx(
    event_cls: type[C2CMessageCreateEvent] | type[GroupMessageCreateEvent],
    payload: dict[str, Any],
    expected_path: str,
):
    bot, adapter = create_bot()
    event = type_validate_python(event_cls, payload)

    await bot.send(event, MessageSegment.reference("PLACEHOLDER") + "hi")

    request = adapter.requests[-1]
    assert request.url.path == expected_path
    assert request.json["msg_id"] == "MESSAGE"
    assert request.json["msg_seq"] == 1
    assert request.json["message_reference"]["message_id"] == "REFIDX_CURRENT="

    await bot.send(
        event,
        MessageSegment.reference("ROBOT1.0_OTHER", ignore_error=True) + "hi",
    )
    request = adapter.requests[-1]
    assert request.json["message_reference"] == {
        "message_id": "ROBOT1.0_OTHER",
        "ignore_get_message_error": True,
    }

    await bot.send(
        event,
        MessageSegment.reference("", ignore_error=True) + "hi",
    )
    request = adapter.requests[-1]
    assert request.json["message_reference"] == {
        "message_id": "REFIDX_CURRENT=",
        "ignore_get_message_error": True,
    }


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
async def test_send_replies_to_group_bot_recv_scope_change_event_keeps_compat():
    # 最新群消息接口文档 event_id 支持列表已移除该事件（changelog 20261218 曾称
    # 同步调整），当前保留历史兼容。
    bot, adapter = create_bot()
    event = GroupBotRecvScopeChangeEvent(
        event_id="EVENT",
        timestamp=datetime.now(timezone.utc),
        group_openid="GROUP",
        op_member_openid="OPERATOR",
        bot_openid="BOT",
        recv_msg_setting="all",
        previous_recv_msg_setting="only_mention",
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
        channel_id="CHANNEL",
        message=MessageSegment.stream(1, None, 0) + MessageSegment.text("hi"),
    )

    assert "stream" not in adapter.requests[-1].json


@pytest.mark.asyncio
async def test_send_to_dms_drops_unsupported_stream_field():
    bot, adapter = create_bot(GUILD_MESSAGE_RESPONSE)

    await bot.send_to_dms(
        guild_id="GUILD",
        message=MessageSegment.stream(1, None, 0) + MessageSegment.text("hi"),
    )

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


@pytest.mark.asyncio
async def test_group_text_mention_is_converted_to_markdown():
    bot, adapter = create_bot()

    await bot.send_to_group(
        group_openid="GROUP",
        message=MessageSegment.text("hi ")
        + MessageSegment.mention_user("USER")
        + MessageSegment.emoji("4"),
    )

    data = adapter.requests[-1].json
    assert data["msg_type"] == 2
    assert data["markdown"]["content"] == ('hi <qqbot-at-user id="USER" /><emoji:4>')
    assert "content" not in data


@pytest.mark.asyncio
async def test_c2c_text_mention_is_not_converted_to_markdown():
    bot, adapter = create_bot()

    await bot.send_to_c2c(
        openid="USER",
        message=MessageSegment.text("hi ") + MessageSegment.mention_user("USER2"),
    )

    data = adapter.requests[-1].json
    assert data["msg_type"] == 0
    assert data["content"] == 'hi <qqbot-at-user id="USER2" />'


@pytest.mark.asyncio
async def test_input_notify_segment_is_rejected_in_group():
    bot, _ = create_bot()
    message = MessageSegment.input_notify(InputNotify())

    with pytest.raises(MessageSegmentConflict, match="input_notify"):
        await bot.send_to_group(group_openid="GROUP", message=message)


def test_force_verify_image_resource_is_serialized():
    markdown = MessageMarkdown(content="# hi", force_verify_image_resource=True)

    assert model_dump(markdown, exclude_none=True) == {
        "content": "# hi",
        "force_verify_image_resource": True,
    }


@pytest.mark.asyncio
async def test_markdown_merge_preserves_force_verify_image_resource():
    bot, adapter = create_bot()

    await bot.send_to_c2c(
        openid="USER",
        message=MessageSegment.markdown(
            MessageMarkdown(content="# hi", force_verify_image_resource=True)
        )
        + MessageSegment.mention_user("USER"),
    )

    data = adapter.requests[-1].json
    assert data["msg_type"] == 2
    assert data["markdown"]["force_verify_image_resource"] is True
    assert data["markdown"]["content"] == '# hi<qqbot-at-user id="USER" />'


@pytest.mark.asyncio
async def test_menu_get_and_put():
    bot, adapter = create_bot({"version": 1, "menu": {"items": []}})

    menu = await bot.get_menu()
    assert adapter.requests[-1].url.path == "/v2/menu"
    assert menu.version == 1

    await bot.put_menu(
        menu=Menu(
            items=[MenuItem(type="send_message", name="hi", send_message="hello")]
        )
    )
    assert adapter.requests[-1].method == "PUT"
    assert adapter.requests[-1].json == {
        "menu": {
            "items": [{"type": "send_message", "name": "hi", "send_message": "hello"}]
        }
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
async def test_c2c_stream_segment_passes_input_state():
    bot, adapter = create_bot({"id": "STREAM"})

    for state in (11, 20):
        await bot.send_to_c2c(
            openid="USER",
            message=MessageSegment.text("hi")
            + MessageSegment.stream(state, "STREAM_ID", 1),
        )
        assert adapter.requests[-1].json["input_state"] == state


@pytest.mark.asyncio
@pytest.mark.parametrize("input_state", [1, 10, 11, 20])
async def test_post_stream_messages_passes_input_state(input_state):
    bot, adapter = create_bot({"id": "STREAM"})

    await bot.post_stream_messages(
        openid="USER",
        content_raw="hi",
        index=0,
        input_state=input_state,
    )

    assert adapter.requests[-1].json["input_state"] == input_state


@pytest.mark.asyncio
async def test_c2c_stream_segment_passes_reset():
    bot, adapter = create_bot({"id": "STREAM"})

    await bot.send_to_c2c(
        openid="USER",
        message=MessageSegment.text("hi")
        + MessageSegment.stream(1, "STREAM_ID", 0, reset=True),
    )

    assert adapter.requests[-1].json["reset"] is True


@pytest.mark.asyncio
async def test_post_c2c_rejects_msg_id_with_event_id():
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="二选一"):
        await bot.post_c2c_messages(
            openid="USER", msg_type=0, content="hi", msg_id="MSG", event_id="EVENT"
        )


@pytest.mark.asyncio
async def test_c2c_stream_rejects_template_markdown():
    bot, _ = create_bot()

    with pytest.raises(MessageSegmentConflict, match="模板"):
        await bot.send_to_c2c(
            openid="USER",
            message=MessageSegment.markdown(MessageMarkdown(template_id=1))
            + MessageSegment.stream(1, None, 0),
        )


@pytest.mark.asyncio
async def test_c2c_stream_requires_content():
    bot, _ = create_bot()

    with pytest.raises(MessageSegmentConflict, match="至少需要"):
        await bot.send_to_c2c(openid="USER", message=MessageSegment.stream(1, None, 0))


@pytest.mark.asyncio
async def test_c2c_stream_rejects_whitespace_only_content():
    bot, _ = create_bot()

    with pytest.raises(MessageSegmentConflict, match="至少需要"):
        await bot.send_to_c2c(
            openid="USER",
            message=MessageSegment.text("  ") + MessageSegment.stream(1, None, 0),
        )


def test_suggest_prompt_validation():
    assert SuggestPrompt(text="继续").text == "继续"
    assert SuggestPrompt(text="字" * 20).text == "字" * 20

    with pytest.raises(ValueError, match="不能为空"):
        SuggestPrompt(text="  ")
    with pytest.raises(ValueError, match="20"):
        SuggestPrompt(text="字" * 21)


@pytest.mark.asyncio
async def test_post_c2c_messages_supports_suggest_prompt():
    bot, adapter = create_bot()

    await bot.post_c2c_messages(
        openid="USER",
        msg_type=0,
        content="hi",
        suggest_prompt=[SuggestPrompt(text="继续")],
    )
    assert adapter.requests[-1].json["suggest_prompt"] == [{"text": "继续"}]

    await bot.post_c2c_messages(
        openid="USER",
        msg_type=2,
        markdown=MessageMarkdown(content="**hi**"),
        suggest_prompt=[SuggestPrompt(text="继续")],
    )
    assert adapter.requests[-1].json["suggest_prompt"] == [{"text": "继续"}]

    with pytest.raises(ValueError, match="3"):
        await bot.post_c2c_messages(
            openid="USER",
            msg_type=0,
            content="hi",
            suggest_prompt=[SuggestPrompt(text=str(i)) for i in range(4)],
        )
    with pytest.raises(ValueError, match="msg_type=0/2"):
        await bot.post_c2c_messages(
            openid="USER",
            msg_type=7,
            suggest_prompt=[SuggestPrompt(text="继续")],
        )


@pytest.mark.asyncio
async def test_send_to_c2c_passes_suggest_prompt():
    bot, adapter = create_bot()

    await bot.send_to_c2c(
        openid="USER",
        message="hi",
        suggest_prompt=[SuggestPrompt(text="继续")],
    )

    assert adapter.requests[-1].json["suggest_prompt"] == [{"text": "继续"}]


@pytest.mark.asyncio
async def test_post_stream_messages_supports_suggest_prompt():
    bot, adapter = create_bot({"id": "STREAM"})

    await bot.post_stream_messages(
        openid="USER",
        content_raw="",
        index=2,
        input_state=20,
        stream_msg_id="STREAM_ID",
        suggest_prompt=[SuggestPrompt(text="继续")],
    )
    assert adapter.requests[-1].json["suggest_prompt"] == [{"text": "继续"}]

    with pytest.raises(ValueError, match="20"):
        await bot.post_stream_messages(
            openid="USER",
            content_raw="hi",
            index=0,
            input_state=10,
            suggest_prompt=[SuggestPrompt(text="继续")],
        )
    with pytest.raises(ValueError, match="3"):
        await bot.post_stream_messages(
            openid="USER",
            content_raw="",
            index=2,
            input_state=20,
            suggest_prompt=[SuggestPrompt(text=str(i)) for i in range(4)],
        )


@pytest.mark.asyncio
async def test_c2c_stream_empty_content_allows_suggest_prompt():
    bot, adapter = create_bot({"id": "STREAM"})

    await bot.send_to_c2c(
        openid="USER",
        message=MessageSegment.stream(20, "STREAM_ID", 2),
        suggest_prompt=[SuggestPrompt(text="继续")],
    )

    data = adapter.requests[-1].json
    assert data["content_raw"] == ""
    assert data["input_state"] == 20
    assert data["suggest_prompt"] == [{"text": "继续"}]

    with pytest.raises(MessageSegmentConflict, match="至少需要"):
        await bot.send_to_c2c(
            openid="USER",
            message=MessageSegment.stream(20, "STREAM_ID", 2),
        )

    with pytest.raises(ValueError, match="20"):
        await bot.send_to_c2c(
            openid="USER",
            message=MessageSegment.text("hi")
            + MessageSegment.stream(10, "STREAM_ID", 1),
            suggest_prompt=[SuggestPrompt(text="继续")],
        )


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

    with pytest.raises(ValueError, match="二选一"):
        await bot.post_join_approval_strategy(group_openids=[])
    with pytest.raises(ValueError, match="二选一"):
        await bot.post_join_approval_strategy(group_ids=[])


@pytest.mark.asyncio
async def test_join_approval_strategy_normalizes_empty_group_list():
    bot, adapter = create_bot({"strategy_id": "STRATEGY"})

    await bot.post_join_approval_strategy(group_openids=[], group_ids=[1])
    assert adapter.requests[-1].json == {"group_ids": [1]}

    adapter.response_content = {}
    await bot.patch_join_approval_strategy(
        strategy_id="STRATEGY",
        group_action=GroupAction(op="add", group_openids=["GROUP"], group_ids=[]),
    )
    assert adapter.requests[-1].json["group_action"] == {
        "op": "add",
        "group_openids": ["GROUP"],
    }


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


@pytest.mark.asyncio
async def test_media_image_prepare_complete_and_list():
    bot, adapter = create_bot(
        {
            "upload_id": "UPLOAD",
            "presigned_url": "https://upload.example.com/a.png",
            "expires_in": 60,
        }
    )

    prepare = await bot.post_media_image_prepare(
        file_name="a.png",
        file_size=4,
        content_type="image/png",
        md5="m" * 32,
        sha1="s" * 40,
    )
    assert adapter.requests[-1].url.path == "/v2/media-images/prepare"
    assert adapter.requests[-1].json["content_type"] == "image/png"
    assert adapter.requests[-1].json["file_size"] == 4
    assert prepare.upload_id == "UPLOAD"

    adapter.response_content = {
        "image_id": "IMAGE",
        "url": "qqbot-media://image/v1/token",
        "ttl": 7776000,
    }
    completed = await bot.post_media_image_complete(upload_id="UPLOAD", md5="m" * 32)
    assert completed.image_id == "IMAGE"
    assert completed.url == "qqbot-media://image/v1/token"

    adapter.response_content = {
        "images": [{"image_id": "IMAGE", "url": "qqbot-media://image/v1/token"}],
        "next_cursor": "",
        "total": 1,
    }
    images = await bot.get_media_images()
    assert adapter.requests[-1].url.path == "/v2/media-images"
    assert images.total == 1

    await bot.delete_media_image(image_id="IMAGE")
    assert adapter.requests[-1].url.path == "/v2/media-images/IMAGE/delete"
    assert adapter.requests[-1].method == "DELETE"


@pytest.mark.asyncio
async def test_small_local_file_uses_direct_upload_with_file_name():
    bot, adapter = create_bot({"file_info": "INFO"})

    await bot.send_to_c2c(openid="USER", message=MessageSegment.file_image(b"data"))

    request = next(
        request for request in adapter.requests if request.url.path.endswith("/files")
    )
    assert request.url.path == "/v2/users/USER/files"
    assert request.json["file_name"] == "image.png"
    assert request.json["file_type"] == 1
    assert request.json["file_data"]


@pytest.mark.asyncio
async def test_large_local_file_uses_chunked_upload():
    bot, adapter = create_bot(
        {
            "upload_id": "UPLOAD",
            "block_size": 5 * 1024 * 1024 + 1,
            "parts": [{"index": 0, "presigned_url": "https://upload/part"}],
            "upload_config": {
                "concurrency": 1,
                "retry_timeout": 5,
                "retry_delay": 1,
            },
        }
    )
    data = b"x" * (5 * 1024 * 1024 + 1)

    await bot.send_to_c2c(openid="USER", message=MessageSegment.file_image(data))

    paths = [request.url.path for request in adapter.requests]
    assert paths[1].endswith("/v2/users/USER/upload_prepare")
    file_request = next(
        request for request in adapter.requests if request.url.path.endswith("/files")
    )
    assert file_request.json["file_name"] == "image.png"
    assert file_request.json["file_type"] == 1
    assert file_request.json["upload_id"] == "UPLOAD"
    assert file_request.json["srv_send_msg"] is False


@pytest.mark.asyncio
async def test_large_group_file_uses_chunked_upload_with_file_type():
    bot, adapter = create_bot(
        {
            "upload_id": "UPLOAD",
            "block_size": 5 * 1024 * 1024 + 1,
            "parts": [{"index": 0, "presigned_url": "https://upload/part"}],
            "upload_config": {
                "concurrency": 1,
                "retry_timeout": 5,
                "retry_delay": 1,
            },
        }
    )
    data = b"x" * (5 * 1024 * 1024 + 1)

    await bot.send_to_group(
        group_openid="GROUP", message=MessageSegment.file_video(data)
    )

    paths = [request.url.path for request in adapter.requests]
    assert paths[1].endswith("/v2/groups/GROUP/upload_prepare")
    file_request = next(
        request for request in adapter.requests if request.url.path.endswith("/files")
    )
    assert file_request.json["file_name"] == "video.mp4"
    assert file_request.json["file_type"] == 2
    assert file_request.json["upload_id"] == "UPLOAD"
    assert file_request.json["srv_send_msg"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("segment", "expected_name"),
    [
        (MessageSegment.file_image(b"data"), "image.png"),
        (MessageSegment.file_image(b"\xff\xd8\xff\xe0data"), "image.jpg"),
        (MessageSegment.file_video(b"data"), "video.mp4"),
        (MessageSegment.file_audio(b"data"), "audio.silk"),
        (MessageSegment.file_file(b"data"), "default.bin"),
    ],
)
async def test_default_file_name_matches_file_type(segment, expected_name):
    bot, adapter = create_bot({"file_info": "INFO"})

    await bot.send_to_c2c(openid="USER", message=segment)

    request = next(
        request for request in adapter.requests if request.url.path.endswith("/files")
    )
    assert request.json["file_name"] == expected_name


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("data", "expected_name"),
    [
        (b"ID3\x04\x00\x00\x00\x00", "audio.mp3"),
        (b"RIFF\x00\x00\x00\x00WAVEfmt ", "audio.wav"),
        (b"\x02#!SILK_V3", "audio.silk"),
    ],
)
async def test_group_default_audio_file_name_matches_format(data, expected_name):
    bot, adapter = create_bot({"file_info": "INFO"})

    await bot.send_to_group(
        group_openid="GROUP", message=MessageSegment.file_audio(data)
    )

    request = next(
        request for request in adapter.requests if request.url.path.endswith("/files")
    )
    assert request.json["file_name"] == expected_name


@pytest.mark.asyncio
async def test_direct_upload_rejects_missing_or_invalid_fields():
    bot, _ = create_bot({"file_info": "INFO"})

    with pytest.raises(ValueError, match="file_name"):
        await bot.post_c2c_files(openid="USER", file_type=1, file_data=b"data")
    with pytest.raises(ValueError, match="file_name"):
        await bot.post_c2c_files(openid="USER", file_type=1, upload_id="UPLOAD")
    with pytest.raises(ValueError, match="5000000"):
        await bot.post_c2c_files(
            openid="USER",
            file_type=1,
            file_data=b"x" * (5 * 1000 * 1000 + 1),
            file_name="big.png",
        )
    with pytest.raises(ValueError, match="5000000"):
        await bot.post_c2c_files(
            openid="USER",
            file_type=1,
            file_data="x" * (5 * 1000 * 1000 + 1),
            file_name="big.png",
        )
    with pytest.raises(ValueError, match="http"):
        await bot.post_c2c_files(
            openid="USER", file_type=1, url="ftp://example.com/a.png"
        )
    with pytest.raises(ValueError, match="http"):
        await bot.post_c2c_files(
            openid="USER",
            file_type=1,
            file_data=b"data",
            file_name="a.png",
            url="ftp://example.com/a.png",
        )
    with pytest.raises(ValueError, match="file_type"):
        await bot.post_c2c_files(
            openid="USER", file_type=5, url="https://example.com/a.png"
        )
    with pytest.raises(ValueError, match="不支持"):
        await bot.post_c2c_files(
            openid="USER", file_type=1, file_data=b"data", file_name="a.gif"
        )
    with pytest.raises(ValueError, match="不支持"):
        await bot.post_c2c_files(
            openid="USER", file_type=3, file_data=b"data", file_name="a.mp3"
        )
    with pytest.raises(ValueError, match="扩展名"):
        await bot.post_c2c_files(
            openid="USER", file_type=1, file_data=b"data", file_name="image"
        )
    with pytest.raises(ValueError, match="必须提供"):
        await bot.post_c2c_files(openid="USER", file_type=1)
    with pytest.raises(ValueError, match="file_name"):
        await bot.post_group_files(group_openid="GROUP", file_type=1, file_data=b"data")
    with pytest.raises(ValueError, match="必须提供"):
        await bot.post_group_files(group_openid="GROUP", file_type=1)


@pytest.mark.asyncio
async def test_direct_upload_sends_file_data_url_and_upload_id():
    bot, adapter = create_bot({"file_info": "INFO"})

    await bot.post_c2c_files(
        openid="USER", file_type=1, file_data=b"data", file_name="a.png"
    )
    assert adapter.requests[-1].json["file_name"] == "a.png"
    await bot.post_group_files(
        group_openid="GROUP", file_type=1, url="https://example.com/a.png"
    )
    assert adapter.requests[-1].json["url"] == "https://example.com/a.png"
    # file_type 文档标记为非必填，URL 上传可省略
    await bot.post_c2c_files(openid="USER", url="https://example.com/a.png")
    assert "file_type" not in adapter.requests[-1].json
    await bot.post_group_files(
        group_openid="GROUP",
        file_type=3,
        file_data=b"ID3data",
        file_name="a.mp3",
    )
    assert adapter.requests[-1].json["file_name"] == "a.mp3"
    await bot.post_c2c_files(
        openid="USER",
        file_type=1,
        upload_id="UPLOAD",
        file_name="a.png",
        url="",
    )
    assert adapter.requests[-1].json["upload_id"] == "UPLOAD"
    await bot.post_group_files(group_openid="GROUP", url="https://example.com/a.png")
    assert "file_type" not in adapter.requests[-1].json
    await bot.post_group_files(
        group_openid="GROUP",
        file_type=1,
        upload_id="UPLOAD",
        file_name="a.png",
        url="",
    )
    assert adapter.requests[-1].json["upload_id"] == "UPLOAD"
    await bot.post_c2c_files(
        openid="USER", file_type=4, url="https://example.com/a.anything"
    )
    assert adapter.requests[-1].json["file_type"] == 4


@pytest.mark.asyncio
async def test_direct_upload_extension_rules_by_upload_mode():
    bot, adapter = create_bot({"file_info": "INFO"})

    with pytest.raises(ValueError, match="不支持"):
        await bot.post_c2c_files(
            openid="USER", file_type=1, url="https://example.com/a.gif"
        )
    with pytest.raises(ValueError, match="不支持"):
        await bot.post_group_files(
            group_openid="GROUP",
            file_type=1,
            url="https://example.com/a.gif",
        )
    # URL 上传也校验 URL 路径后缀，即使同时给了无扩展名的 file_name
    with pytest.raises(ValueError, match="不支持"):
        await bot.post_c2c_files(
            openid="USER",
            file_type=1,
            url="https://example.com/a.gif",
            file_name="image",
        )
    # 二进制上传以 file_data/file_name 为准，不因并存 url 后缀被拒
    await bot.post_c2c_files(
        openid="USER",
        file_type=1,
        file_data=b"data",
        file_name="a.png",
        url="https://example.com/a.gif",
    )
    assert adapter.requests[-1].json["file_name"] == "a.png"
    # 群聊同样按上传方式校验后缀
    with pytest.raises(ValueError, match="不支持"):
        await bot.post_group_files(
            group_openid="GROUP",
            file_type=1,
            url="https://example.com/a.gif",
            file_name="image",
        )
    await bot.post_group_files(
        group_openid="GROUP",
        file_type=1,
        file_data=b"data",
        file_name="a.png",
        url="https://example.com/a.gif",
    )
    assert adapter.requests[-1].json["file_name"] == "a.png"
    # URL 上传时可选 file_name 若带后缀也要受支持
    with pytest.raises(ValueError, match="不支持"):
        await bot.post_c2c_files(
            openid="USER",
            file_type=1,
            url="https://example.com/download",
            file_name="image.gif",
        )
    with pytest.raises(ValueError, match="不支持"):
        await bot.post_group_files(
            group_openid="GROUP",
            file_type=1,
            url="https://example.com/download",
            file_name="image.gif",
        )
    # URL 上传的 file_name 可省略；可选 file_name 无后缀时不额外拦截
    await bot.post_c2c_files(
        openid="USER",
        file_type=1,
        url="https://example.com/download",
        file_name="image",
    )
    assert adapter.requests[-1].json["file_name"] == "image"
    await bot.post_c2c_files(
        openid="USER", file_type=1, url="https://example.com/download"
    )
    assert adapter.requests[-1].json["url"] == "https://example.com/download"
    await bot.post_group_files(
        group_openid="GROUP", file_type=1, url="https://example.com/download"
    )
    assert adapter.requests[-1].json["url"] == "https://example.com/download"


@pytest.mark.asyncio
async def test_direct_upload_validates_voice_file_type_per_target():
    bot, adapter = create_bot({"file_info": "INFO"})

    # C2C 语音仅支持 silk；群语音支持 silk/mp3/wav
    with pytest.raises(ValueError, match="不支持"):
        await bot.post_c2c_files(
            openid="USER", file_type=3, url="https://example.com/a.mp3"
        )
    with pytest.raises(ValueError, match="不支持"):
        await bot.post_c2c_files(
            openid="USER", file_type=3, url="https://example.com/a.wav"
        )
    await bot.post_c2c_files(
        openid="USER", file_type=3, url="https://example.com/a.silk"
    )
    await bot.post_group_files(
        group_openid="GROUP", file_type=3, url="https://example.com/a.mp3"
    )
    await bot.post_group_files(
        group_openid="GROUP", file_type=3, url="https://example.com/a.wav"
    )
    await bot.post_group_files(
        group_openid="GROUP", file_type=3, url="https://example.com/a.silk"
    )
    assert adapter.requests[-1].json["url"] == "https://example.com/a.silk"


@pytest.mark.asyncio
async def test_direct_upload_validates_base64_string_size():
    bot, adapter = create_bot({"file_info": "INFO"})

    # str 按 base64 解码后的二进制大小校验，编码后长度超过 5M 仍应通过
    encoded = b64encode(b"x" * 4_000_000).decode()
    assert len(encoded) > 5_000_000
    await bot.post_c2c_files(
        openid="USER", file_type=1, file_data=encoded, file_name="a.png"
    )
    assert adapter.requests[-1].json["file_data"] == encoded
    encoded_lines = encodebytes(b"x" * 4_000_000).decode()
    assert len(encoded_lines) > 5_000_000
    assert "\n" in encoded_lines
    await bot.post_c2c_files(
        openid="USER", file_type=1, file_data=encoded_lines, file_name="a.png"
    )
    assert adapter.requests[-1].json["file_data"] == encoded_lines
    with pytest.raises(ValueError, match="5000000"):
        await bot.post_c2c_files(
            openid="USER",
            file_type=1,
            file_data=b64encode(b"x" * 5_000_001).decode(),
            file_name="a.png",
        )


@pytest.mark.asyncio
async def test_upload_prepare_validates_file_type_and_extension():
    bot, adapter = create_bot(
        {
            "upload_id": "UPLOAD",
            "block_size": "1024",
            "parts": [
                {
                    "index": 0,
                    "presigned_url": "https://upload/part",
                    "block_size": "1024",
                }
            ],
            "upload_config": {"concurrency": 1, "retry_timeout": 5, "retry_delay": 1},
        }
    )

    with pytest.raises(ValueError, match="file_type"):
        await bot.post_c2c_upload_prepare(
            openid="USER",
            file_type=5,
            file_name="a.png",
            file_size=1,
            md5="m",
            sha1="s",
            md5_10m="m",
        )
    with pytest.raises(ValueError, match="file_type"):
        await bot.post_c2c_upload_prepare(
            openid="USER",
            file_type=None,  # type: ignore[arg-type]
            file_name="a.png",
            file_size=1,
            md5="m",
            sha1="s",
            md5_10m="m",
        )
    with pytest.raises(ValueError, match="file_name"):
        await bot.post_c2c_upload_prepare(
            openid="USER",
            file_type=1,
            file_name="",
            file_size=1,
            md5="m",
            sha1="s",
            md5_10m="m",
        )
    with pytest.raises(ValueError, match="不支持"):
        await bot.post_c2c_upload_prepare(
            openid="USER",
            file_type=1,
            file_name="a.mp4",
            file_size=1,
            md5="m",
            sha1="s",
            md5_10m="m",
        )
    with pytest.raises(ValueError, match="扩展名"):
        await bot.post_group_upload_prepare(
            group_openid="GROUP",
            file_type=3,
            file_name="audio",
            file_size=1,
            md5="m",
            sha1="s",
            md5_10m="m",
        )
    with pytest.raises(ValueError, match="file_type"):
        await bot.post_group_upload_prepare(
            group_openid="GROUP",
            file_type=None,  # type: ignore[arg-type]
            file_name="a.png",
            file_size=1,
            md5="m",
            sha1="s",
            md5_10m="m",
        )
    with pytest.raises(ValueError, match="file_name"):
        await bot.post_group_upload_prepare(
            group_openid="GROUP",
            file_type=1,
            file_name="",
            file_size=1,
            md5="m",
            sha1="s",
            md5_10m="m",
        )
    with pytest.raises(ValueError, match="不支持"):
        await bot.post_group_upload_prepare(
            group_openid="GROUP",
            file_type=3,
            file_name="a.ogg",
            file_size=1,
            md5="m",
            sha1="s",
            md5_10m="m",
        )

    await bot.post_c2c_upload_prepare(
        openid="USER",
        file_type=3,
        file_name="a.silk",
        file_size=1,
        md5="m",
        sha1="s",
        md5_10m="m",
    )
    assert adapter.requests[-1].json["file_name"] == "a.silk"
    await bot.post_group_upload_prepare(
        group_openid="GROUP",
        file_type=3,
        file_name="a.mp3",
        file_size=1,
        md5="m",
        sha1="s",
        md5_10m="m",
    )
    assert adapter.requests[-1].json["file_name"] == "a.mp3"
    await bot.post_group_upload_prepare(
        group_openid="GROUP",
        file_type=4,
        file_name="anything",
        file_size=1,
        md5="m",
        sha1="s",
        md5_10m="m",
    )
    assert adapter.requests[-1].json["file_type"] == 4


@pytest.mark.asyncio
async def test_post_c2c_messages_rejects_wakeup_with_msg_or_event():
    bot, _ = create_bot()

    with pytest.raises(MessageSegmentConflict, match="is_wakeup"):
        await bot.post_c2c_messages(
            openid="USER", msg_type=0, content="hi", msg_id="MSG", is_wakeup=True
        )
    with pytest.raises(MessageSegmentConflict, match="is_wakeup"):
        await bot.post_c2c_messages(
            openid="USER", msg_type=0, content="hi", event_id="EVENT", is_wakeup=True
        )


@pytest.mark.asyncio
async def test_access_token_business_error_is_reported():
    class AuthErrorAdapter(CapturingAdapter):
        async def request(self, request: Request) -> Response:
            self.requests.append(request)
            return Response(
                200, content=json.dumps({"code": 100007, "message": "appid invalid"})
            )

    adapter = AuthErrorAdapter()
    bot_info = type_validate_python(BotInfo, {"id": "BOT", "secret": "SECRET"})
    bot = Bot(adapter, "BOT", bot_info)  # type: ignore[arg-type]

    with pytest.raises(NetworkError, match="100007"):
        await bot.get_access_token()


def test_201_is_treated_as_success():
    bot, _ = create_bot()

    assert bot._handle_response(Response(201, content='{"id": "x"}')) == {"id": "x"}


@pytest.mark.asyncio
async def test_40011027_refreshes_token_and_retries_once():
    adapter = TokenRefreshingAdapter(
        [
            Response(
                200,
                content=json.dumps({"err_code": 40011027, "message": "token invalid"}),
            )
        ]
    )
    bot = _bot_for_adapter(adapter)

    user = await bot.me()

    assert user.id == "OK"
    assert adapter.api_calls == 2
    assert adapter.api_auth_headers == ["QQBot TOKEN1", "QQBot TOKEN2"]


@pytest.mark.asyncio
async def test_40011027_retries_only_once():
    expired = json.dumps({"err_code": 40011027, "message": "token invalid"})
    adapter = TokenRefreshingAdapter(
        [Response(200, content=expired), Response(200, content=expired)]
    )
    bot = _bot_for_adapter(adapter)

    with pytest.raises(ActionFailed) as exc_info:
        await bot.me()

    assert exc_info.value.code == 40011027
    assert adapter.api_calls == 2
    assert adapter.api_auth_headers == ["QQBot TOKEN1", "QQBot TOKEN2"]


@pytest.mark.asyncio
async def test_401_refreshes_token_and_retries_once():
    adapter = TokenRefreshingAdapter(
        [Response(401, content=json.dumps({"message": "unauthorized"}))]
    )
    bot = _bot_for_adapter(adapter)

    user = await bot.me()

    assert user.id == "OK"
    assert adapter.api_calls == 2
    assert adapter.api_auth_headers == ["QQBot TOKEN1", "QQBot TOKEN2"]


@pytest.mark.asyncio
async def test_other_error_code_does_not_refresh_token():
    adapter = TokenRefreshingAdapter(
        [
            Response(
                200,
                content=json.dumps({"err_code": 40054013, "message": "rejected"}),
            )
        ]
    )
    bot = _bot_for_adapter(adapter)

    with pytest.raises(ActionFailed) as exc_info:
        await bot.me()

    assert exc_info.value.code == 40054013
    assert adapter.api_calls == 1
    assert adapter.api_auth_headers == ["QQBot TOKEN1"]


@pytest.mark.asyncio
async def test_40011027_with_auth_false_does_not_refresh():
    adapter = TokenRefreshingAdapter(
        [Response(200, content=json.dumps({"err_code": 40011027}))]
    )
    bot = _bot_for_adapter(adapter)

    with pytest.raises(ActionFailed) as exc_info:
        await bot.put_upload_part(
            presigned_url="https://upload.example.com/part", data=b"chunk"
        )

    assert exc_info.value.code == 40011027
    assert adapter.api_calls == 1
    assert adapter.api_auth_headers == [""]
    assert all(not r.url.path.endswith("getAppAccessToken") for r in adapter.requests)


@pytest.mark.asyncio
async def test_server_error_retries_with_exponential_backoff_and_cap(monkeypatch):
    sleeps = _record_sleeps(monkeypatch)
    monkeypatch.setattr("nonebot.adapters.qq.bot.random.uniform", lambda a, b: 0.25)
    server_error = json.dumps({"err_code": 50000001, "message": "internal error"})
    adapter = TokenRefreshingAdapter(
        [Response(200, content=server_error) for _ in range(3)]
    )
    bot = _bot_for_adapter(adapter)

    with pytest.raises(ActionFailed) as exc_info:
        await bot.me()

    assert exc_info.value.code == 50000001
    assert adapter.api_calls == 3
    assert adapter.api_auth_headers == ["QQBot TOKEN1"] * 3
    assert sleeps == [1.25, 2.25]


@pytest.mark.asyncio
async def test_server_error_retry_reuses_msg_id_and_msg_seq(monkeypatch):
    sleeps = _record_sleeps(monkeypatch)
    monkeypatch.setattr("nonebot.adapters.qq.bot.random.uniform", lambda a, b: 0.0)

    class FlakyAdapter(CapturingAdapter):
        def __init__(self):
            super().__init__()
            self.api_calls = 0
            self.bodies: list[dict[str, Any]] = []

        async def request(self, request: Request) -> Response:
            self.requests.append(request)
            if request.url.path.endswith("getAppAccessToken"):
                return Response(
                    200,
                    content=json.dumps({"access_token": "TOKEN", "expires_in": 7200}),
                )
            self.api_calls += 1
            self.bodies.append(dict(request.json))
            if self.api_calls == 1:
                return Response(
                    200,
                    content=json.dumps(
                        {"err_code": 50000001, "message": "internal error"}
                    ),
                )
            return Response(200, content=json.dumps({"id": "MSG"}))

    adapter = FlakyAdapter()
    bot = _bot_for_adapter(adapter)
    event = type_validate_python(
        C2CMessageCreateEvent,
        {
            "id": "MESSAGE",
            "content": "hi",
            "timestamp": "2026-08-05T12:51:27+08:00",
            "author": {"id": "AUTHOR_ID", "user_openid": "USER_OPENID"},
        },
    )

    await bot.send(event, "hi")

    assert adapter.api_calls == 2
    assert sleeps == [1.0]
    assert adapter.bodies[0]["msg_id"] == "MESSAGE"
    assert adapter.bodies[0]["msg_seq"] == 1
    assert adapter.bodies[1]["msg_id"] == "MESSAGE"
    assert adapter.bodies[1]["msg_seq"] == 1


def test_action_failed_trace_id_falls_back_to_body():
    body_response = Response(
        400, content=json.dumps({"err_code": 1, "trace_id": "BODY"})
    )
    assert ActionFailed(body_response).trace_id == "BODY"

    header_response = Response(
        400,
        headers={"X-Tps-trace-ID": "HEADER"},
        content=json.dumps({"trace_id": "BODY"}),
    )
    assert ActionFailed(header_response).trace_id == "HEADER"

    assert ActionFailed(Response(400, content="not json")).trace_id is None

    non_object = ActionFailed(Response(400, content="[1, 2]"))
    assert non_object.body is None
    assert non_object.trace_id is None
    assert "ActionFailed" in repr(non_object)


def test_handle_response_logs_body_trace_id(monkeypatch):
    logs: list[tuple[str, object]] = []
    monkeypatch.setattr(
        "nonebot.adapters.qq.bot.log",
        lambda level, message=None, *args: logs.append((level, message)),
    )
    bot, _ = create_bot()
    body = {"trace_id": "BODY", "id": "x"}

    assert bot._handle_response(Response(200, content=json.dumps(body))) == body
    assert any(level == "TRACE" and "BODY" in str(message) for level, message in logs)


def test_handle_response_parses_body_once(monkeypatch):
    bot, _ = create_bot()
    content = json.dumps({"id": "x"})
    calls = 0
    real_loads = json.loads

    def counting_loads(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_loads(*args, **kwargs)

    monkeypatch.setattr(json, "loads", counting_loads)

    assert bot._handle_response(Response(200, content=content)) == {"id": "x"}
    assert calls == 1


@pytest.mark.asyncio
async def test_media_image_put_sets_content_type():
    bot, adapter = create_bot()

    await bot.put_media_image(
        presigned_url="https://upload.example.com/a.png",
        data=b"data",
        content_type="image/png",
    )

    request = adapter.requests[-1]
    assert request.method == "PUT"
    assert request.headers["Content-Type"] == "image/png"
    assert "Authorization" not in request.headers
    assert "X-Union-Appid" not in request.headers


@pytest.mark.asyncio
async def test_upload_part_put_has_no_qq_authorization():
    bot, adapter = create_bot()

    await bot.put_upload_part(
        presigned_url="https://upload.example.com/part", data=b"chunk"
    )

    request = adapter.requests[-1]
    assert request.method == "PUT"
    assert "Authorization" not in request.headers
    assert "X-Union-Appid" not in request.headers


@pytest.mark.asyncio
async def test_upload_media_image_forwards_content_type_to_put():
    bot, adapter = create_bot(
        {
            "upload_id": "UPLOAD",
            "presigned_url": "https://upload.example.com/a.png",
            "expires_in": 60,
            "image_id": "IMAGE",
            "url": "qqbot-media://image/v1/token",
            "ttl": 7776000,
        }
    )

    await bot.upload_media_image(
        file_name="a.png", content_type="image/png", data=b"data"
    )

    put_request = next(
        request for request in adapter.requests if request.method == "PUT"
    )
    assert put_request.headers["Content-Type"] == "image/png"


@pytest.mark.asyncio
async def test_patch_guild_mute_multi_member_parses_user_ids():
    bot, adapter = create_bot({"user_ids": ["1", "2"]})

    result = await bot.patch_guild_mute_multi_member(
        guild_id="GUILD", user_ids=["1", "2"], mute_seconds=60
    )

    request = adapter.requests[-1]
    assert request.method == "PATCH"
    assert request.url.path == "/guilds/GUILD/mute"
    assert request.json == {"user_ids": ["1", "2"], "mute_seconds": "60"}
    assert result.user_ids == ["1", "2"]


@pytest.mark.asyncio
async def test_patch_guild_mute_omits_unset_timestamp():
    bot, adapter = create_bot()

    await bot.patch_guild_mute(guild_id="GUILD", mute_seconds=60)
    assert adapter.requests[-1].json == {"mute_seconds": "60"}

    await bot.patch_guild_member_mute(
        guild_id="GUILD", user_id="USER", mute_end_timestamp=123
    )
    assert adapter.requests[-1].json == {"mute_end_timestamp": "123"}


def test_action_failed_reads_err_code_field():
    error = ActionFailed(
        Response(200, content=json.dumps({"err_code": 40093001, "message": "x"}))
    )

    assert error.code == 40093001


def test_handle_response_raises_on_err_code_in_2xx():
    bot, _ = create_bot()

    with pytest.raises(ActionFailed) as exc_info:
        bot._handle_response(Response(200, content='{"err_code": 40093001}'))

    assert exc_info.value.code == 40093001


def test_handle_response_accepts_zero_err_code():
    bot, _ = create_bot()

    assert bot._handle_response(
        Response(200, content='{"err_code": 0, "id": "x"}')
    ) == {"err_code": 0, "id": "x"}


@pytest.mark.asyncio
async def test_upload_prepare_md5_10m_uses_documented_window():
    data = b"x" * (MD5_10M_BYTES + 1)
    bot, adapter = create_bot(
        {
            "upload_id": "UPLOAD",
            "block_size": len(data),
            "parts": [{"index": 0, "presigned_url": "https://upload/part"}],
            "upload_config": {"concurrency": 1, "retry_timeout": 5, "retry_delay": 1},
        }
    )

    await bot.send_to_c2c(openid="USER", message=MessageSegment.file_image(data))

    prepare_request = next(
        request
        for request in adapter.requests
        if request.url.path.endswith("/upload_prepare")
    )
    assert (
        prepare_request.json["md5_10m"] == hashlib.md5(data[:MD5_10M_BYTES]).hexdigest()
    )
    assert (
        hashlib.md5(data[:MD5_10M_BYTES]).hexdigest() != hashlib.md5(data).hexdigest()
    )
    finish_request = next(
        request
        for request in adapter.requests
        if request.url.path.endswith("/upload_part_finish")
    )
    assert prepare_request.json["file_size"] == str(len(data))
    assert finish_request.json["block_size"] == str(len(data))


@pytest.mark.asyncio
async def test_send_replies_to_message_reaction_event():
    bot, adapter = create_bot(GUILD_MESSAGE_RESPONSE)
    event = type_validate_python(
        MessageReactionAddEvent,
        {
            "event_id": "EVENT",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "user_id": "USER",
            "guild_id": "GUILD",
            "channel_id": "CHANNEL",
            "target": {"id": "MESSAGE", "type": 0},
            "emoji": {"id": "1", "type": 1},
        },
    )

    await bot.send(event=event, message="hi")

    request = adapter.requests[-1]
    assert request.url.path == "/channels/CHANNEL/messages"
    assert request.json["event_id"] == "EVENT"


@pytest.mark.asyncio
async def test_send_replies_to_guild_member_event_with_channel():
    bot, adapter = create_bot(GUILD_MESSAGE_RESPONSE)
    event = type_validate_python(
        GuildMemberAddEvent,
        {
            "event_id": "EVENT",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "guild_id": "GUILD",
            "channel_id": "CHANNEL",
            "op_user_id": "OPERATOR",
            "joined_at": datetime.now(timezone.utc).isoformat(),
            "user": {"id": "USER", "username": "user"},
        },
    )

    await bot.send(event=event, message="hi")

    request = adapter.requests[-1]
    assert request.url.path == "/channels/CHANNEL/messages"
    assert request.json["event_id"] == "EVENT"


@pytest.mark.asyncio
async def test_send_guild_member_event_with_explicit_channel_id():
    bot, adapter = create_bot(GUILD_MESSAGE_RESPONSE)
    event = type_validate_python(
        GuildMemberAddEvent,
        {
            "event_id": "EVENT",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "guild_id": "GUILD",
            "op_user_id": "OPERATOR",
            "joined_at": datetime.now(timezone.utc).isoformat(),
            "user": {"id": "USER", "username": "user"},
        },
    )

    await bot.send(event=event, message="hi", channel_id="CHANNEL")

    request = adapter.requests[-1]
    assert request.url.path == "/channels/CHANNEL/messages"
    assert request.json["event_id"] == "EVENT"


@pytest.mark.asyncio
async def test_send_guild_member_event_without_channel_hints_manual_route():
    bot, _ = create_bot(GUILD_MESSAGE_RESPONSE)
    event = type_validate_python(
        GuildMemberAddEvent,
        {
            "event_id": "EVENT",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "guild_id": "GUILD",
            "op_user_id": "OPERATOR",
            "joined_at": datetime.now(timezone.utc).isoformat(),
            "user": {"id": "USER", "username": "user"},
        },
    )

    with pytest.raises(RuntimeError, match="send_to_channel"):
        await bot.send(event=event, message="hi")


@pytest.mark.asyncio
async def test_send_replies_to_forum_thread_event():
    bot, adapter = create_bot(GUILD_MESSAGE_RESPONSE)
    event = type_validate_python(
        ForumThreadCreateEvent,
        {
            "event_id": "EVENT",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "guild_id": "GUILD",
            "channel_id": "CHANNEL",
            "author_id": "USER",
            "thread_info": {
                "thread_id": "THREAD",
                "content": "{}",
                "date_time": datetime.now(timezone.utc).isoformat(),
                "title": "{}",
            },
        },
    )

    await bot.send(event=event, message="hi")

    request = adapter.requests[-1]
    assert request.url.path == "/channels/CHANNEL/messages"
    assert request.json["event_id"] == "EVENT"


@pytest.mark.asyncio
async def test_get_channel_online_nums():
    bot, adapter = create_bot({"online_nums": 42})

    result = await bot.get_channel_online_nums(channel_id="CHANNEL")

    assert adapter.requests[-1].url.path == "/channels/CHANNEL/online_nums"
    assert result.online_nums == 42


@pytest.mark.asyncio
async def test_embed_segment_is_rejected_in_c2c():
    bot, _ = create_bot()
    message = MessageSegment.embed(MessageEmbed(prompt="prompt"))

    with pytest.raises(MessageSegmentConflict):
        await bot.send_to_c2c(openid="USER", message=message)


@pytest.mark.asyncio
async def test_embed_segment_is_rejected_in_group():
    bot, _ = create_bot()
    message = MessageSegment.embed(MessageEmbed(prompt="prompt"))

    with pytest.raises(MessageSegmentConflict):
        await bot.send_to_group(group_openid="GROUP", message=message)


@pytest.mark.asyncio
async def test_ark_segment_still_sets_msg_type_3():
    bot, adapter = create_bot()

    await bot.send_to_c2c(
        openid="USER", message=MessageSegment.ark(MessageArk(template_id=1, kv=[]))
    )

    assert adapter.requests[-1].json["msg_type"] == 3


@pytest.mark.asyncio
async def test_group_ark_segment_keeps_legacy_msg_type_3():
    bot, adapter = create_bot()

    await bot.send_to_group(
        group_openid="GROUP",
        message=MessageSegment.ark(MessageArk(template_id=1, kv=[])),
    )

    assert adapter.requests[-1].json["msg_type"] == 3
    assert adapter.requests[-1].json["ark"]["template_id"] == 1


@pytest.mark.asyncio
async def test_chunk_part_uses_part_block_size():
    data = b"x" * (5 * 1024 * 1024 + 1)
    bot, adapter = create_bot(
        {
            "upload_id": "UPLOAD",
            "block_size": "1",
            "parts": [
                {
                    "index": 0,
                    "presigned_url": "https://upload/part",
                    "block_size": len(data),
                }
            ],
            "upload_config": {"concurrency": 1, "retry_timeout": 5, "retry_delay": 1},
        }
    )

    await bot.send_to_c2c(openid="USER", message=MessageSegment.file_image(data))

    finish_request = next(
        request
        for request in adapter.requests
        if request.url.path.endswith("/upload_part_finish")
    )
    assert finish_request.json["block_size"] == str(len(data))


@pytest.mark.asyncio
async def test_upload_media_image_rejects_oversized_data():
    bot, _ = create_bot()
    data = b"x" * (10 * 1000 * 1000 + 1)

    with pytest.raises(ValueError, match="10000000"):
        await bot.upload_media_image(
            file_name="a.png", content_type="image/png", data=data
        )


@pytest.mark.asyncio
async def test_channel_send_rejects_audio_segment():
    bot, _ = create_bot()

    with pytest.raises(MessageSegmentConflict, match="audio/video/file"):
        await bot.send_to_channel(
            channel_id="CHANNEL", message=MessageSegment.audio("https://e/a.silk")
        )


@pytest.mark.asyncio
async def test_upload_media_image_rejects_unknown_extension():
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="扩展名"):
        await bot.upload_media_image(
            file_name="a.bmp", content_type="image/png", data=b"data"
        )


@pytest.mark.asyncio
async def test_upload_media_image_rejects_jpg_suffix():
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="扩展名"):
        await bot.upload_media_image(
            file_name="a.jpg", content_type="image/jpeg", data=b"data"
        )


@pytest.mark.asyncio
async def test_upload_media_image_rejects_content_type_mismatch():
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="不一致"):
        await bot.upload_media_image(
            file_name="a.png", content_type="image/jpeg", data=b"data"
        )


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


def test_markdown_rejects_conflicting_template_fields():
    with pytest.raises(ValueError, match="二选一"):
        type_validate_python(
            MessageMarkdown, {"template_id": 1, "custom_template_id": "tpl"}
        )
    with pytest.raises(ValueError, match="互斥"):
        type_validate_python(
            MessageMarkdown,
            {"content": "hi", "params": [{"key": "k", "values": ["v"]}]},
        )

    markdown = type_validate_python(
        MessageMarkdown,
        {"template_id": 1, "params": [{"key": "k", "values": ["v"]}]},
    )
    assert markdown.params is not None


def test_keyboard_requires_exactly_one_payload():
    with pytest.raises(ValueError, match="只能提供一个"):
        type_validate_python(MessageKeyboard, {})
    with pytest.raises(ValueError, match="只能提供一个"):
        type_validate_python(MessageKeyboard, {"id": "1", "content": {"rows": []}})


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


def test_menu_item_link_type_requires_link():
    with pytest.raises(ValueError, match="缺少对应字段"):
        MenuItem(type="link")


def test_menu_limits_items_and_sub_items():
    with pytest.raises(ValueError, match="10"):
        Menu(items=[MenuItem() for _ in range(11)])
    with pytest.raises(ValueError, match="对应字段"):
        MenuItem(type="menu", sub_menu_items=[])


def test_menu_link_must_be_https():
    with pytest.raises(ValueError, match="https"):
        MenuItem(type="link", link="http://example.com")
    with pytest.raises(ValueError, match="http/https"):
        MenuItem(type="link", link="ftp://example.com")
    assert MenuItem(type="link", link="HTTPS://example.com").link == (
        "HTTPS://example.com"
    )


def test_panel_link_must_be_https():
    with pytest.raises(ValueError, match="https"):
        PanelItem(type="link", link="http://example.com")
    with pytest.raises(ValueError, match="http/https"):
        PanelItem(type="link", link="ftp://example.com")
    assert PanelItem(type="link", link="HTTPS://example.com").link == (
        "HTTPS://example.com"
    )


@pytest.mark.asyncio
async def test_strategy_remark_limit():
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="255"):
        await bot.post_join_approval_strategy(group_openids=["G"], remark="一" * 256)


def test_panel_limits_request_items():
    with pytest.raises(ValueError, match="20"):
        Panel(items=[PanelItem() for _ in range(21)])


def test_panel_record_tolerates_server_values():
    # 响应模型不套用请求侧限制：服务端可返回超过 20 个 openid 或未配 target_type
    record = PanelRecord(
        panel_id="P",
        scope="c2c",
        target_type="all",
        panel=Panel(),
        user_openids=[str(i) for i in range(21)],
    )

    assert len(record.user_openids) == 21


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
        channel_id="CHANNEL",
        message=MessageSegment.card(_card()) + MessageSegment.text("hi"),
    )
    assert "card" not in adapter.requests[-1].json

    await bot.send_to_channel(
        channel_id="CHANNEL",
        message=MessageSegment.input_notify(InputNotify()) + MessageSegment.text("hi"),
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
async def test_post_panel_validates_target():
    bot, adapter = create_bot({"panel_id": "PANEL"})

    with pytest.raises(ValueError, match="必须提供"):
        await bot.post_panel(scope="c2c", panel=Panel(), target_type="specific")
    with pytest.raises(ValueError, match="target_type"):
        await bot.post_panel(scope="c2c", panel=Panel(), user_openids=["U"])
    with pytest.raises(ValueError, match="target_type=all"):
        await bot.post_panel(
            scope="c2c", panel=Panel(), target_type="all", user_openids=["U"]
        )
    with pytest.raises(ValueError, match="仅适用于"):
        await bot.post_panel(scope="group", panel=Panel(), user_openids=["U"])
    with pytest.raises(ValueError, match="仅适用于"):
        await bot.post_panel(scope="channel", panel=Panel(), user_openids=["U"])
    with pytest.raises(ValueError, match="target_type"):
        await bot.post_panel(
            scope="c2c",
            panel=Panel(),
            target_type=cast(Any, ""),
            user_openids=["U"],
        )
    with pytest.raises(ValueError, match="target_type"):
        await bot.post_panel(scope="c2c", panel=Panel(), target_type=cast(Any, "bogus"))
    with pytest.raises(ValueError, match="仅适用于"):
        await bot.post_panel(
            scope="group",
            panel=Panel(),
            user_openids=[f"U{i}" for i in range(21)],
        )
    with pytest.raises(ValueError, match="仅适用于"):
        await bot.post_panel(
            scope="channel",
            panel=Panel(),
            target_type="specific",
            group_openids=["G"],
        )
    with pytest.raises(ValueError, match="仅适用于"):
        await bot.post_panel(
            scope="c2c", panel=Panel(), target_type=None, group_openids=["G"]
        )

    await bot.post_panel(
        scope="group", panel=Panel(), target_type="all", user_openids=[]
    )
    assert adapter.requests[-1].json == {
        "scope": "group",
        "target_type": "all",
        "panel": {},
    }


@pytest.mark.asyncio
async def test_put_panel_target_requires_openids():
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="至少提供一个"):
        await bot.put_panel_target(panel_id="PANEL", op="add")


@pytest.mark.asyncio
async def test_dms_send_rejects_file_segment():
    bot, _ = create_bot()

    with pytest.raises(MessageSegmentConflict, match="audio/video/file"):
        await bot.send_to_dms(
            guild_id="GUILD", message=MessageSegment.file("https://e/a.bin")
        )


@pytest.mark.asyncio
async def test_card_rejects_mention_segment():
    bot, _ = create_bot()

    with pytest.raises(MessageSegmentConflict):
        await bot.send_to_c2c(
            openid="USER",
            message=MessageSegment.card(_card()) + MessageSegment.mention_user("USER"),
        )


@pytest.mark.asyncio
async def test_generate_url_link_rejects_long_callback_data():
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="32"):
        await bot.generate_url_link(callback_data="x" * 33)


@pytest.mark.asyncio
async def test_get_reaction_users_parses_return_model():
    bot, adapter = create_bot(
        {"users": [{"id": "USER"}], "cookie": "C", "is_end": True}
    )

    result = await bot.get_reaction_users(
        channel_id="CHANNEL", message_id="M", type=1, id="E"
    )

    assert result.users[0].id == "USER"
    assert result.is_end is True
    assert adapter.requests[-1].url.path.endswith("/reactions/1/E")


@pytest.mark.asyncio
async def test_reaction_paths_serialize_emoji_type_enum():
    bot, adapter = create_bot(
        {"users": [{"id": "USER"}], "cookie": "C", "is_end": True}
    )

    await bot.put_message_reaction(
        channel_id="CHANNEL", message_id="M", type=EmojiType.SYSTEM, id="E"
    )
    assert adapter.requests[-1].url.path.endswith("/reactions/1/E")

    await bot.delete_own_message_reaction(
        channel_id="CHANNEL", message_id="M", type=EmojiType.SYSTEM, id="E"
    )
    assert adapter.requests[-1].url.path.endswith("/reactions/1/E")

    await bot.get_reaction_users(
        channel_id="CHANNEL", message_id="M", type=EmojiType.SYSTEM, id="E"
    )
    assert adapter.requests[-1].url.path.endswith("/reactions/1/E")


@pytest.mark.asyncio
async def test_get_reaction_users_validates_limit_and_omits_limit_with_cookie():
    bot, adapter = create_bot({"users": [], "cookie": "C", "is_end": True})
    for invalid in (0, 51, 1.5, True):
        with pytest.raises(ValueError, match="1-50"):
            await bot.get_reaction_users(
                channel_id="CHANNEL",
                message_id="M",
                type=1,
                id="E",
                limit=invalid,
            )

    await bot.get_reaction_users(
        channel_id="CHANNEL", message_id="M", type=1, id="E", limit=50
    )
    assert adapter.requests[-1].url.query["limit"] == "50"

    await bot.get_reaction_users(
        channel_id="CHANNEL",
        message_id="M",
        type=1,
        id="E",
        cookie="C",
        limit=10,
    )
    query = adapter.requests[-1].url.query
    assert query["cookie"] == "C"
    assert "limit" not in query


@pytest.mark.asyncio
async def test_post_guild_announces_returns_model():
    bot, adapter = create_bot({"guild_id": "GUILD", "message_id": "M"})

    result = await bot.post_guild_announces(
        guild_id="GUILD", message_id="M", channel_id="CHANNEL"
    )

    assert result.guild_id == "GUILD"
    assert adapter.requests[-1].url.path == "/guilds/GUILD/announces"
    assert adapter.requests[-1].json["channel_id"] == "CHANNEL"


@pytest.mark.asyncio
async def test_post_guild_announces_validates_message_and_recommend_channels():
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="channel_id"):
        await bot.post_guild_announces(guild_id="GUILD", message_id="M")
    with pytest.raises(ValueError, match="最多 3"):
        await bot.post_guild_announces(
            guild_id="GUILD",
            announces_type=1,
            recommend_channels=[
                RecommendChannel(channel_id=str(index)) for index in range(4)
            ],
        )


@pytest.mark.asyncio
async def test_channel_announces_deprecated_endpoints():
    bot, adapter = create_bot(
        {"guild_id": "GUILD", "channel_id": "CHANNEL", "message_id": "M"}
    )

    result = await bot.post_channel_announces(channel_id="CHANNEL", message_id="M")

    assert result.message_id == "M"
    assert adapter.requests[-1].url.path == "/channels/CHANNEL/announces"
    assert adapter.requests[-1].json == {"message_id": "M"}

    await bot.delete_channel_announces(channel_id="CHANNEL", message_id="M")

    assert adapter.requests[-1].method == "DELETE"
    assert adapter.requests[-1].url.path == "/channels/CHANNEL/announces/M"


@pytest.mark.asyncio
async def test_guild_role_and_audio_validations():
    bot, adapter = create_bot()

    with pytest.raises(ValueError, match="1-400"):
        await bot.get_members(guild_id="GUILD", limit=1.5)
    with pytest.raises(ValueError, match="1-400"):
        await bot.get_members(guild_id="GUILD", limit=401)
    with pytest.raises(ValueError, match="1-400"):
        await bot.get_role_members(guild_id="GUILD", role_id="ROLE", limit=1.5)
    with pytest.raises(ValueError, match="1-400"):
        await bot.get_role_members(guild_id="GUILD", role_id="ROLE", limit=401)
    with pytest.raises(ValueError, match="至少需要"):
        await bot.post_guild_role(guild_id="GUILD")
    with pytest.raises(ValueError, match="至少需要"):
        await bot.patch_guild_role(guild_id="GUILD", role_id="ROLE")
    with pytest.raises(ValueError, match="audio_url"):
        await bot.audio_control(channel_id="CHANNEL", status=0)

    await bot.audio_control(
        channel_id="CHANNEL", status=0, audio_url="https://example.com/a.mp3"
    )
    assert adapter.requests[-1].url.path == "/channels/CHANNEL/audio"
    assert adapter.requests[-1].json["audio_url"] == "https://example.com/a.mp3"


@pytest.mark.asyncio
async def test_guild_role_color_must_be_uint32():
    role = {
        "id": "ROLE",
        "name": "role",
        "color": 0xFFFFFFFF,
        "hoist": False,
        "number": 0,
        "member_limit": 2000,
    }
    bot, adapter = create_bot({"role_id": "ROLE", "role": role})

    for invalid in (-1, 0x100000000, 1.5, True):
        with pytest.raises(ValueError, match="color"):
            await bot.post_guild_role(guild_id="GUILD", color=invalid)
        with pytest.raises(ValueError, match="color"):
            await bot.patch_guild_role(guild_id="GUILD", role_id="ROLE", color=invalid)

    await bot.post_guild_role(guild_id="GUILD", color=0xFFFFFFFF)
    assert adapter.requests[-1].json["color"] == 0xFFFFFFFF
    assert isinstance(adapter.requests[-1].json["color"], int)

    adapter.response_content = {
        "guild_id": "GUILD",
        "role_id": "ROLE",
        "role": role,
    }
    await bot.patch_guild_role(guild_id="GUILD", role_id="ROLE", color=0)
    assert adapter.requests[-1].json["color"] == 0


@pytest.mark.asyncio
async def test_guild_member_role_requires_channel_for_role_five():
    bot, adapter = create_bot()

    for method in (bot.put_guild_member_role, bot.delete_guild_member_role):
        with pytest.raises(ValueError, match="channel_id"):
            await method(guild_id="GUILD", role_id="5", user_id="USER")
        await method(
            guild_id="GUILD", role_id="5", user_id="USER", channel_id="CHANNEL"
        )
        assert adapter.requests[-1].json == {"channel": {"id": "CHANNEL"}}
        await method(guild_id="GUILD", role_id="6", user_id="USER")
        assert adapter.requests[-1].json is None


@pytest.mark.asyncio
async def test_put_thread_serializes_rich_text():
    bot, adapter = create_bot({"task_id": "TASK", "create_time": "1645503180"})
    content = RichText(
        rich_objects=[RichObject(type=1, text_info=RichTextInfo(text="hi"))]
    )

    await bot.put_thread(channel_id="CHANNEL", title="title", content=content, format=4)

    request = adapter.requests[-1]
    assert request.url.path == "/channels/CHANNEL/threads"
    assert request.json["format"] == 4
    assert json.loads(request.json["content"]) == {
        "rich_objects": [{"type": 1, "text_info": {"text": "hi"}}]
    }


def test_api_permission_auth_status_is_int():
    permission = type_validate_python(
        APIPermission,
        {"path": "/x", "method": "GET", "auth_status": 0},
    )

    assert permission.auth_status == 0


def test_handle_audit_accepts_null_data():
    bot, _ = create_bot()

    assert bot._handle_response(Response(200, content='{"data": null}')) == {
        "data": None
    }


def test_handle_response_raises_audit_exception():
    bot, _ = create_bot()
    content = json.dumps({"data": {"message_audit": {"audit_id": "AUDIT"}}})

    with pytest.raises(AuditException) as exc_info:
        bot._handle_response(Response(200, content=content))

    assert exc_info.value.audit_id == "AUDIT"


@pytest.mark.asyncio
async def test_channel_send_rejects_message_with_only_filtered_fields():
    bot, _ = create_bot()

    with pytest.raises(MessageSegmentConflict, match="至少需要一个内容字段"):
        await bot.send_to_channel(
            channel_id="CHANNEL", message=MessageSegment.card(_card())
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


def test_handle_response_falls_back_to_code_field():
    bot, _ = create_bot()

    with pytest.raises(ActionFailed) as exc_info:
        bot._handle_response(Response(200, content='{"code": 40093001}'))

    assert exc_info.value.code == 40093001


def test_handle_response_empty_2xx_returns_none():
    bot, _ = create_bot()

    assert bot._handle_response(Response(204)) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("error_code", [40093001, 850027])
async def test_c2c_upload_prepare_retries_retryable_errors(monkeypatch, error_code):
    sleeps = _record_sleeps(monkeypatch)
    adapter = TokenRefreshingAdapter(
        [
            Response(200, content=json.dumps({"err_code": error_code})),
            Response(200, content=json.dumps(_upload_prepare_response())),
            Response(200),
            Response(200),
            Response(200, content=json.dumps({"file_uuid": "FILE"})),
        ]
    )
    bot = _bot_for_adapter(adapter)

    result = await bot.post_c2c_upload(
        openid="USER", file_type=1, file_name="a.png", file_data=b"data"
    )

    assert result.file_uuid == "FILE"
    prepare_requests = [
        request
        for request in adapter.requests
        if request.url.path.endswith("/upload_prepare")
    ]
    assert len(prepare_requests) == 2
    assert sleeps == [1]


@pytest.mark.asyncio
@pytest.mark.parametrize("error_code", [40093001, 850027])
async def test_upload_part_finish_retries_retryable_errors(monkeypatch, error_code):
    sleeps = _record_sleeps(monkeypatch)
    adapter = TokenRefreshingAdapter(
        [
            Response(200, content=json.dumps(_upload_prepare_response())),
            Response(200),
            Response(200, content=json.dumps({"err_code": error_code})),
            Response(200),
            Response(200, content=json.dumps({"file_uuid": "FILE"})),
        ]
    )
    bot = _bot_for_adapter(adapter)

    result = await bot.post_c2c_upload(
        openid="USER", file_type=1, file_name="a.png", file_data=b"data"
    )

    assert result.file_uuid == "FILE"
    finish_requests = [
        request
        for request in adapter.requests
        if request.url.path.endswith("/upload_part_finish")
    ]
    assert len(finish_requests) == 2
    assert sleeps == [1]


@pytest.mark.asyncio
async def test_group_upload_retries_prepare_and_files_merge(monkeypatch):
    sleeps = _record_sleeps(monkeypatch)
    adapter = TokenRefreshingAdapter(
        [
            Response(200, content=json.dumps({"err_code": 40093001})),
            Response(200, content=json.dumps(_upload_prepare_response())),
            Response(200),
            Response(200),
            Response(200, content=json.dumps({"err_code": 850027})),
            Response(200, content=json.dumps({"file_uuid": "GROUP_FILE"})),
        ]
    )
    bot = _bot_for_adapter(adapter)

    result = await bot.post_group_upload(
        group_openid="GROUP", file_type=1, file_name="a.png", file_data=b"data"
    )

    assert result.file_uuid == "GROUP_FILE"
    prepare_requests = [
        request
        for request in adapter.requests
        if request.url.path.endswith("/groups/GROUP/upload_prepare")
    ]
    files_requests = [
        request
        for request in adapter.requests
        if request.url.path.endswith("/groups/GROUP/files")
    ]
    assert len(prepare_requests) == 2
    assert len(files_requests) == 2
    assert sleeps == [1, 1]


@pytest.mark.asyncio
async def test_upload_part_put_retries_network_error(monkeypatch):
    sleeps = _record_sleeps(monkeypatch)
    adapter = TokenRefreshingAdapter(
        [
            Response(200, content=json.dumps(_upload_prepare_response())),
            NetworkError("upload disconnected"),
            Response(200),
            Response(200),
            Response(200, content=json.dumps({"file_uuid": "FILE"})),
        ]
    )
    bot = _bot_for_adapter(adapter)

    result = await bot.post_c2c_upload(
        openid="USER", file_type=1, file_name="a.png", file_data=b"data"
    )

    assert result.file_uuid == "FILE"
    put_requests = [request for request in adapter.requests if request.method == "PUT"]
    assert len(put_requests) == 2
    assert sleeps == [1]


@pytest.mark.asyncio
async def test_upload_prepare_does_not_retry_non_retryable_error(monkeypatch):
    sleeps = _record_sleeps(monkeypatch)
    adapter = TokenRefreshingAdapter(
        [Response(200, content=json.dumps({"err_code": 850019}))]
    )
    bot = _bot_for_adapter(adapter)

    with pytest.raises(ActionFailed) as exc_info:
        await bot.post_c2c_upload(
            openid="USER", file_type=1, file_name="a.png", file_data=b"data"
        )

    assert exc_info.value.code == 850019
    assert len(adapter.requests) == 2
    assert sleeps == []


@pytest.mark.asyncio
async def test_upload_part_retry_timeout_zero_stops_after_first_failure(monkeypatch):
    bot, _ = create_bot()
    put_calls = 0

    async def fail_put(*, presigned_url: str, data: bytes) -> None:
        nonlocal put_calls
        put_calls += 1
        raise NetworkError("upload disconnected")

    async def finish(**kwargs: Any) -> None:
        raise AssertionError

    monkeypatch.setattr(bot, "put_upload_part", fail_put)

    with pytest.raises(NetworkError):
        await bot._upload_part(
            "UPLOAD",
            0,
            "https://upload/part",
            b"data",
            finish,
            upload_config=UploadConfig(retry_timeout=0, retry_delay=1),
        )

    assert put_calls == 1


@pytest.mark.asyncio
async def test_upload_prepare_does_not_retry_http_5xx(monkeypatch):
    sleeps = _record_sleeps(monkeypatch)
    adapter = TokenRefreshingAdapter([Response(500, content="server error")])
    bot = _bot_for_adapter(adapter)

    with pytest.raises(ActionFailed) as exc_info:
        await bot.post_c2c_upload(
            openid="USER", file_type=1, file_name="a.png", file_data=b"data"
        )

    assert exc_info.value.status_code == 500
    prepare_requests = [
        request
        for request in adapter.requests
        if request.url.path.endswith("/upload_prepare")
    ]
    assert len(prepare_requests) == 1
    assert sleeps == []


@pytest.mark.asyncio
async def test_retry_upload_call_stops_before_deadline(monkeypatch):
    now = 0.0
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        nonlocal now
        sleeps.append(delay)
        now += delay

    calls = 0

    async def fail() -> None:
        nonlocal calls
        calls += 1
        raise NetworkError("upload disconnected")

    monkeypatch.setattr(
        "nonebot.adapters.qq.bot.time",
        SimpleNamespace(monotonic=lambda: now),
    )
    monkeypatch.setattr("nonebot.adapters.qq.bot.asyncio.sleep", fake_sleep)

    with pytest.raises(NetworkError):
        await _retry_upload_call(
            fail,
            upload_config=UploadConfig(retry_timeout=5, retry_delay=1),
            operation="test",
        )

    assert calls == 5
    assert sleeps == [1, 1, 1, 1]


@pytest.mark.asyncio
async def test_retry_upload_call_skips_wait_when_delay_exceeds_timeout(monkeypatch):
    sleeps: list[float] = []
    calls = 0

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    async def fail() -> None:
        nonlocal calls
        calls += 1
        raise NetworkError("upload disconnected")

    monkeypatch.setattr(
        "nonebot.adapters.qq.bot.time",
        SimpleNamespace(monotonic=lambda: 0.0),
    )
    monkeypatch.setattr("nonebot.adapters.qq.bot.asyncio.sleep", fake_sleep)

    with pytest.raises(NetworkError):
        await _retry_upload_call(
            fail,
            upload_config=UploadConfig(retry_timeout=1, retry_delay=3),
            operation="test",
        )

    assert calls == 1
    assert sleeps == []


def test_upload_config_defaults_follow_documentation():
    default_config = UploadConfig()
    assert default_config.concurrency == 1
    assert default_config.retry_timeout == 300
    assert default_config.retry_delay == 1

    partial_config = type_validate_python(UploadConfig, {"retry_delay": 2})
    assert partial_config.concurrency == 1
    assert partial_config.retry_timeout == 300
    assert partial_config.retry_delay == 2

    prepare = type_validate_python(
        PostC2CFilesPrepareReturn,
        {"upload_id": "UPLOAD", "block_size": "5", "parts": []},
    )
    assert prepare.upload_config.concurrency == 1
    assert prepare.upload_config.retry_timeout == 300
    assert prepare.upload_config.retry_delay == 1

    partial_prepare = type_validate_python(
        PostC2CFilesPrepareReturn,
        {
            "upload_id": "UPLOAD",
            "block_size": "5",
            "parts": [],
            "upload_config": {"concurrency": 2},
        },
    )
    assert partial_prepare.upload_config.concurrency == 2
    assert partial_prepare.upload_config.retry_timeout == 300
    assert partial_prepare.upload_config.retry_delay == 1

    group_prepare = type_validate_python(
        PostGroupFilesPrepareReturn,
        {"upload_id": "UPLOAD", "block_size": "5", "parts": []},
    )
    assert group_prepare.upload_config.concurrency == 1
    assert group_prepare.upload_config.retry_timeout == 300
    assert group_prepare.upload_config.retry_delay == 1

    partial_group_prepare = type_validate_python(
        PostGroupFilesPrepareReturn,
        {
            "upload_id": "UPLOAD",
            "block_size": "5",
            "parts": [],
            "upload_config": {"retry_timeout": 10},
        },
    )
    assert partial_group_prepare.upload_config.concurrency == 1
    assert partial_group_prepare.upload_config.retry_timeout == 10
    assert partial_group_prepare.upload_config.retry_delay == 1


@pytest.mark.asyncio
async def test_upload_media_image_completes_with_etag():
    bot, adapter = create_bot(
        {
            "upload_id": "UPLOAD",
            "presigned_url": "https://upload.example.com/a.png",
            "expires_in": 60,
            "image_id": "IMAGE",
            "url": "qqbot-media://image/v1/token",
        }
    )
    adapter.response_headers = {"ETag": '"abc123"'}

    await bot.upload_media_image(
        file_name="a.png", content_type="image/png", data=b"data"
    )

    complete_request = next(
        request
        for request in adapter.requests
        if request.url.path.endswith("/v2/media-images/complete")
    )
    assert complete_request.json["md5"] == "abc123"


def test_sub_menu_name_counts_chinese_as_two():
    SubMenuItem(name="一二三四五六七")
    with pytest.raises(ValueError, match="1-14"):
        SubMenuItem(name="一二三四五六七八")


def test_sub_menu_type_requires_matching_field():
    SubMenuItem(type="send_message", name="发送", send_message="hi")
    SubMenuItem(type="link", name="链接", link="https://example.com")
    with pytest.raises(ValueError, match="send_message"):
        SubMenuItem(type="send_message", name="发送")
    with pytest.raises(ValueError, match="link"):
        SubMenuItem(type="link", name="链接")


def test_group_action_requires_single_group_source_within_limit():
    with pytest.raises(ValueError, match="二选一"):
        GroupAction(op="add")
    with pytest.raises(ValueError, match="二选一"):
        GroupAction(op="add", group_openids=[])
    with pytest.raises(ValueError, match="二选一"):
        GroupAction(op="add", group_ids=[])
    with pytest.raises(ValueError, match="二选一"):
        GroupAction(op="add", group_openids=["GROUP"], group_ids=[1])
    with pytest.raises(ValueError, match="100"):
        GroupAction(op="add", group_openids=[f"GROUP{i}" for i in range(101)])

    action = GroupAction(op="add", group_openids=["GROUP"], group_ids=[])
    assert action.group_ids is None
    assert model_dump(action, exclude_none=True) == {
        "op": "add",
        "group_openids": ["GROUP"],
    }
    reverse = GroupAction(op="del", group_openids=[], group_ids=[1])
    assert reverse.group_openids is None
    assert model_dump(reverse, exclude_none=True) == {"op": "del", "group_ids": [1]}
    tuple_action = GroupAction(op="add", group_openids=("GROUP",), group_ids=())
    assert tuple_action.group_ids is None
    assert model_dump(tuple_action, exclude_none=True) == {
        "op": "add",
        "group_openids": ["GROUP"],
    }


def test_panel_item_and_remark_limits():
    with pytest.raises(ValueError, match="14"):
        PanelItem(name="一" * 8)
    with pytest.raises(ValueError, match="30"):
        PanelItem(desc="一" * 16)
    with pytest.raises(ValueError, match="255"):
        Panel(remark="x" * 256)


@pytest.mark.asyncio
async def test_get_panels_validates_limit():
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="1-50"):
        await bot.get_panels(scope="c2c", limit=51)


@pytest.mark.asyncio
async def test_post_panel_validates_scope_target_combination():
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="仅支持"):
        await bot.post_panel(scope="channel", panel=Panel(), target_type="specific")
    with pytest.raises(ValueError, match="仅适用于"):
        await bot.post_panel(
            scope="group",
            panel=Panel(),
            target_type="specific",
            user_openids=["U"],
            group_openids=["G"],
        )


@pytest.mark.asyncio
async def test_c2c_rejects_empty_message():
    bot, _ = create_bot()

    with pytest.raises(MessageSegmentConflict, match="不能为空"):
        await bot.send_to_c2c(openid="USER", message="  ")


@pytest.mark.asyncio
async def test_c2c_rejects_reference_only_message():
    bot, _ = create_bot()

    with pytest.raises(MessageSegmentConflict, match="不能为空"):
        await bot.send_to_c2c(
            openid="USER", message=MessageSegment.reference("REFIDX_A")
        )


@pytest.mark.asyncio
async def test_c2c_accepts_reference_with_text():
    bot, adapter = create_bot()

    await bot.send_to_c2c(
        openid="USER", message=MessageSegment.reference("REFIDX_A") + "hi"
    )

    data = adapter.requests[-1].json
    assert data["content"] == "hi"
    assert data["message_reference"]["message_id"] == "REFIDX_A"


@pytest.mark.asyncio
async def test_group_rejects_empty_message():
    bot, _ = create_bot()

    with pytest.raises(MessageSegmentConflict, match="不能为空"):
        await bot.send_to_group(group_openid="GROUP", message="")


@pytest.mark.asyncio
async def test_card_allows_keyboard_segment():
    bot, adapter = create_bot({"id": "MESSAGE"})

    await bot.send_to_c2c(
        openid="USER",
        message=MessageSegment.card(_card())
        + MessageSegment.keyboard(MessageKeyboard(content=InlineKeyboard())),
    )

    assert adapter.requests[-1].json["msg_type"] == 8


@pytest.mark.asyncio
async def test_upload_prepare_rejects_file_over_200mb():
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="不能超过 200000000"):
        await bot.post_c2c_upload_prepare(
            openid="USER",
            file_type=4,
            file_name="big.bin",
            file_size=200000001,
            md5="m",
            sha1="s",
            md5_10m="m10",
        )

    with pytest.raises(ValueError, match="不能超过 200000000"):
        await bot.post_group_upload_prepare(
            group_openid="GROUP",
            file_type=4,
            file_name="big.bin",
            file_size=200000001,
            md5="m",
            sha1="s",
            md5_10m="m10",
        )


@pytest.mark.asyncio
async def test_get_group_announces_parses_and_uses_query():
    bot, adapter = create_bot(
        {
            "announces": [
                {
                    "content": "入群须知",
                    "publish_time": "2026-12-03T16:20:34+08:00",
                    "pinned": False,
                    "publisher_openid": "PUB",
                    "publisher_name": "owner",
                    "read_count": 0,
                    "images": [],
                    "type": "instruction",
                }
            ],
            "next_cursor": "",
        }
    )

    result = await bot.get_group_announces(group_openid="GROUP", limit=10)

    request = adapter.requests[-1]
    assert request.url.path == "/v2/groups/GROUP/announces"
    assert request.url.query["limit"] == "10"
    assert result.announces[0].type == "instruction"

    with pytest.raises(ValueError, match="1-50"):
        await bot.get_group_announces(group_openid="GROUP", limit=51)


@pytest.mark.asyncio
async def test_group_info_and_bot_state_keep_new_fields():
    bot, _ = create_bot(
        {
            "group_openid": "GROUP",
            "group_name": "群",
            "group_finger_memo": "",
            "group_class_text": "",
            "group_tags": [],
            "group_member_num": 1,
            "owner_openid": "OWNER",
            "owner_union_openid": "U_OWNER",
        }
    )

    info = await bot.get_group_info(group_id="GROUP")

    assert info.owner_openid == "OWNER"
    assert info.owner_union_openid == "U_OWNER"

    bot, _ = create_bot(
        {
            "member_openid": "BOT",
            "joined_at": "2025-06-15T14:30:00+08:00",
            "allow_proactive_msg": False,
            "recv_msg_setting": "only_mention",
            "member_role": "admin",
            "admin_permissions": [
                {"permission": "remove_member", "group_authorized": True}
            ],
        }
    )
    state = await bot.get_group_bot_state(group_id="GROUP")
    assert state.admin_permissions is not None
    assert state.admin_permissions[0].group_authorized is True


@pytest.mark.asyncio
async def test_group_list_limits():
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="1-50"):
        await bot.get_group_join_request_list(group_id="GROUP", limit=51)

    with pytest.raises(ValueError, match="1-100"):
        await bot.get_group_member_blacklist(group_openid="GROUP", limit=101)


@pytest.mark.asyncio
async def test_group_member_blacklist_get_uses_query_params():
    bot, adapter = create_bot({"users": [], "next_cursor": ""})

    await bot.get_group_member_blacklist(group_openid="GROUP", limit=10)

    request = adapter.requests[-1]
    assert request.json is None
    assert request.url.query["limit"] == "10"


@pytest.mark.asyncio
async def test_batch_remove_group_members_limit():
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="1-20"):
        await bot.batch_remove_group_members(
            group_openid="GROUP", member_openids=["U"] * 21
        )


@pytest.mark.asyncio
async def test_media_url_requires_http_scheme():
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="http/https"):
        await bot.send_to_c2c(
            openid="USER", message=MessageSegment.image("ftp://example.com/a.png")
        )


@pytest.mark.asyncio
async def test_ark_data_without_text_uses_prompt_as_content():
    bot, adapter = create_bot()
    message = Message.from_qq_message(
        QQMessage(
            id="1",
            content="",
            timestamp="2024-01-01T00:00:00+00:00",
            message_type=3,
            ark_data={"prompt": "卡片摘要", "ark_name": "小程序"},
        )
    )

    await bot.send_to_c2c(openid="USER", message=message)

    assert adapter.requests[-1].json["content"] == "卡片摘要"


@pytest.mark.asyncio
async def test_ark_data_with_text_keeps_text_only():
    bot, adapter = create_bot()
    message = Message.from_qq_message(
        QQMessage(
            id="1",
            content="",
            timestamp="2024-01-01T00:00:00+00:00",
            message_type=3,
            ark_data={"prompt": "卡片摘要", "ark_name": "小程序"},
        )
    )

    await bot.send_to_c2c(openid="USER", message=message + MessageSegment.text("hi"))

    assert adapter.requests[-1].json["content"] == "hi"


@pytest.mark.asyncio
async def test_more_group_and_guild_limits():
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="最多 20"):
        await bot.set_group_members_mute(
            group_id="GROUP",
            members=[
                SetMemberMuteState(op="add", member_openid=str(i)) for i in range(21)
            ],
        )

    with pytest.raises(ValueError, match="30 天"):
        await bot.set_group_members_mute(
            group_id="GROUP",
            members=[
                SetMemberMuteState(
                    op="add",
                    member_openid="U",
                    mute_expire_at=datetime.now(timezone.utc) + timedelta(days=31),
                )
            ],
        )

    # 恰好 30 天不应因时间流逝被误判
    await bot.set_group_members_mute(
        group_id="GROUP",
        members=[
            SetMemberMuteState(
                op="add", member_openid="U", mute_expire_at=timedelta(days=30)
            )
        ],
    )

    with pytest.raises(ValueError, match="1-20"):
        await bot.post_group_member_blacklist(
            group_openid="GROUP", op="add", member_openids=["U"] * 21
        )
    with pytest.raises(ValueError, match="1-50"):
        await bot.get_join_approval_strategies(limit=51)

    with pytest.raises(ValueError, match="1-100"):
        await bot.guilds(limit=101)

    with pytest.raises(ValueError, match="1-400"):
        await bot.get_members(guild_id="GUILD", limit=401)


@pytest.mark.asyncio
async def test_mute_accepts_naive_timestamp_string():
    bot, _ = create_bot()

    await bot.set_group_members_mute(
        group_id="GROUP",
        members=[
            SetMemberMuteState(
                op="add",
                member_openid="U",
                mute_expire_at=(datetime.now(timezone.utc) + timedelta(days=10))
                .replace(tzinfo=None)
                .isoformat(),
            )
        ],
    )


@pytest.mark.asyncio
async def test_mute_validates_rfc3339_and_handles_z_suffix():
    bot, adapter = create_bot()
    future = (
        (datetime.now(timezone.utc) + timedelta(days=31))
        .isoformat()
        .replace("+00:00", "Z")
    )
    with pytest.raises(ValueError, match="30 天"):
        await bot.set_group_members_mute(
            group_id="GROUP",
            members=[
                SetMemberMuteState(op="add", member_openid="U", mute_expire_at=future)
            ],
        )

    near = (
        (datetime.now(timezone.utc) + timedelta(days=29))
        .isoformat()
        .replace("+00:00", "Z")
    )
    await bot.set_group_members_mute(
        group_id="GROUP",
        members=[SetMemberMuteState(op="add", member_openid="U", mute_expire_at=near)],
    )
    assert adapter.requests[-1].json["members"][0]["mute_expire_at"] == near

    with pytest.raises(ValueError, match="mute_expire_at"):
        await bot.set_group_members_mute(
            group_id="GROUP",
            members=[
                SetMemberMuteState(
                    op="add", member_openid="U", mute_expire_at="not-a-date"
                )
            ],
        )
    with pytest.raises(ValueError, match="mute_expire_at"):
        await bot.set_group_members_mute(
            group_id="GROUP",
            members=[
                SetMemberMuteState(op="add", member_openid="U", mute_expire_at="")
            ],
        )

    await bot.set_group_members_mute(
        group_id="GROUP",
        members=[SetMemberMuteState(op="del", member_openid="U", mute_expire_at="")],
    )
    assert adapter.requests[-1].json["members"][0]["op"] == "del"

    nano_future = (datetime.now(timezone.utc) + timedelta(days=31)).strftime(
        "%Y-%m-%dT%H:%M:%S"
    ) + ".123456789Z"
    with pytest.raises(ValueError, match="30 天"):
        await bot.set_group_members_mute(
            group_id="GROUP",
            members=[
                SetMemberMuteState(
                    op="add", member_openid="U", mute_expire_at=nano_future
                )
            ],
        )
    nano_near = (datetime.now(timezone.utc) + timedelta(days=29)).strftime(
        "%Y-%m-%dT%H:%M:%S"
    ) + ".123456789Z"
    await bot.set_group_members_mute(
        group_id="GROUP",
        members=[
            SetMemberMuteState(op="add", member_openid="U", mute_expire_at=nano_near)
        ],
    )
    assert adapter.requests[-1].json["members"][0]["mute_expire_at"] == nano_near

    lower_z = (
        (datetime.now(timezone.utc) + timedelta(days=29))
        .isoformat()
        .replace("+00:00", "z")
    )
    await bot.set_group_members_mute(
        group_id="GROUP",
        members=[
            SetMemberMuteState(op="add", member_openid="U", mute_expire_at=lower_z)
        ],
    )
    assert adapter.requests[-1].json["members"][0]["mute_expire_at"] == lower_z

    offset = timezone(timedelta(seconds=30))
    offset_future = datetime.now(offset) + timedelta(days=31)
    with pytest.raises(ValueError, match="30 天"):
        await bot.set_group_members_mute(
            group_id="GROUP",
            members=[
                SetMemberMuteState(
                    op="add", member_openid="U", mute_expire_at=offset_future
                )
            ],
        )
    offset_near = datetime.now(offset) + timedelta(days=29)
    await bot.set_group_members_mute(
        group_id="GROUP",
        members=[
            SetMemberMuteState(op="add", member_openid="U", mute_expire_at=offset_near)
        ],
    )
    assert (
        adapter.requests[-1].json["members"][0]["mute_expire_at"]
        == offset_near.isoformat()
    )

    with pytest.raises(ValueError, match="RFC3339"):
        await bot.set_group_members_mute(
            group_id="GROUP",
            members=[
                SetMemberMuteState(
                    op="add", member_openid="U", mute_expire_at="2026-08-05"
                )
            ],
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "kwargs"),
    [
        ("guilds", {"limit": 1.5}),
        ("guilds", {"limit": True}),
        ("get_panels", {"scope": "c2c", "limit": 1.5}),
        ("get_panels", {"scope": "c2c", "limit": True}),
        ("get_group_announces", {"group_openid": "GROUP", "limit": 1.5}),
        ("get_group_announces", {"group_openid": "GROUP", "limit": True}),
        ("get_group_join_request_list", {"group_id": "GROUP", "limit": 1.5}),
        ("get_group_join_request_list", {"group_id": "GROUP", "limit": True}),
        ("get_join_approval_strategies", {"limit": 1.5}),
        ("get_join_approval_strategies", {"limit": True}),
        ("get_group_member_blacklist", {"group_openid": "GROUP", "limit": 1.5}),
        ("get_group_member_blacklist", {"group_openid": "GROUP", "limit": True}),
    ],
)
async def test_paginated_limits_require_integers(method, kwargs):
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="的整数"):
        await getattr(bot, method)(**kwargs)


@pytest.mark.asyncio
async def test_join_request_list_uses_query_params():
    bot, adapter = create_bot({"list": [], "next_cursor": ""})

    await bot.get_group_join_request_list(group_id="GROUP", limit=10)

    request = adapter.requests[-1]
    assert request.json is None
    assert request.url.query["limit"] == "10"


@pytest.mark.asyncio
async def test_approval_strategy_list_uses_query_params():
    bot, adapter = create_bot({"strategies": [], "next_cursor": ""})

    await bot.get_join_approval_strategies(cursor="CUR", limit=10)

    request = adapter.requests[-1]
    assert request.json is None
    assert request.url.query["cursor"] == "CUR"
    assert request.url.query["limit"] == "10"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("put_channel_permissions", "/channels/C/members/U/permissions"),
        ("put_channel_roles_permissions", "/channels/C/roles/R/permissions"),
    ],
)
async def test_put_channel_permissions_omits_none_fields(method, path):
    bot, adapter = create_bot({})

    if method == "put_channel_permissions":
        await bot.put_channel_permissions(channel_id="C", user_id="U", add=1)
    else:
        await bot.put_channel_roles_permissions(channel_id="C", role_id="R", remove=4)

    request = adapter.requests[-1]
    assert request.method == "PUT"
    assert request.url.path == path
    expected = {"add": "1"} if method == "put_channel_permissions" else {"remove": "4"}
    assert request.json == expected


@pytest.mark.asyncio
async def test_send_omits_undocumented_timestamp_by_default():
    bot, adapter = create_bot()

    await bot.send_to_c2c(openid="USER", message="hi")
    assert "timestamp" not in adapter.requests[-1].json

    await bot.send_to_group(group_openid="GROUP", message="hi")
    assert "timestamp" not in adapter.requests[-1].json


@pytest.mark.asyncio
async def test_post_messages_send_timestamp_only_when_given():
    bot, adapter = create_bot()

    await bot.post_c2c_messages(
        openid="USER", msg_type=0, content="hi", timestamp=1700000000
    )
    assert adapter.requests[-1].json["timestamp"] == 1700000000

    await bot.post_group_messages(
        group_openid="GROUP",
        msg_type=0,
        content="hi",
        timestamp=datetime.fromtimestamp(1700000000, tz=timezone.utc),
    )
    assert adapter.requests[-1].json["timestamp"] == 1700000000


@pytest.mark.asyncio
async def test_c2c_stream_omits_reset_by_default():
    bot, adapter = create_bot({"id": "STREAM"})

    await bot.send_to_c2c(
        openid="USER",
        message=MessageSegment.text("hi") + MessageSegment.stream(1, "STREAM_ID", 0),
    )

    assert "reset" not in adapter.requests[-1].json


SCHEDULE_RESPONSE = {
    "id": "SCHEDULE",
    "name": "日程",
    "start_timestamp": "2026-01-01T00:00:00+08:00",
    "end_timestamp": "2026-01-01T01:00:00+08:00",
}


@pytest.mark.asyncio
async def test_schedule_jump_channel_id_serialized_as_string():
    bot, adapter = create_bot(SCHEDULE_RESPONSE)

    await bot.post_schedule(
        channel_id="CHANNEL",
        name="日程",
        start_timestamp=1,
        end_timestamp=2,
        jump_channel_id="JUMP",
        remind_type=1,
    )
    assert adapter.requests[-1].json["schedule"]["jump_channel_id"] == "JUMP"
    assert adapter.requests[-1].json["schedule"]["start_timestamp"] == "1"
    assert adapter.requests[-1].json["schedule"]["end_timestamp"] == "2"
    assert adapter.requests[-1].json["schedule"]["remind_type"] == "1"

    await bot.post_schedule(
        channel_id="CHANNEL",
        name="日程",
        start_timestamp=1,
        end_timestamp=2,
        remind_type=RemindType.REMIND_START,
    )
    assert adapter.requests[-1].json["schedule"]["remind_type"] == "1"

    await bot.patch_schedule(
        channel_id="CHANNEL",
        schedule_id="SCHEDULE",
        jump_channel_id=123,  # type: ignore[arg-type]
    )
    assert adapter.requests[-1].json["schedule"]["jump_channel_id"] == "123"


@pytest.mark.asyncio
async def test_put_interaction_code_is_optional():
    bot, adapter = create_bot()

    await bot.put_interaction(interaction_id="INTERACTION")
    assert adapter.requests[-1].url.path == "/interactions/INTERACTION"
    assert adapter.requests[-1].json == {}

    await bot.put_interaction(interaction_id="INTERACTION", code=2)
    assert adapter.requests[-1].json == {"code": 2}


@pytest.mark.asyncio
async def test_send_to_c2c_validates_media_options_before_upload():
    large = MessageSegment.file_image(b"x" * 5_000_001)
    bot, adapter = create_bot()

    with pytest.raises(MessageSegmentConflict, match="is_wakeup"):
        await bot.send_to_c2c(openid="USER", message=large, msg_id="M", is_wakeup=True)
    with pytest.raises(ValueError, match="二选一"):
        await bot.send_to_c2c(openid="USER", message=large, msg_id="M", event_id="E")
    with pytest.raises(ValueError, match="msg_type=0/2"):
        await bot.send_to_c2c(
            openid="USER",
            message=large,
            suggest_prompt=[SuggestPrompt(text="继续")],
        )
    assert adapter.requests == []


@pytest.mark.asyncio
async def test_send_to_group_validates_msg_id_event_id_before_upload():
    bot, adapter = create_bot()

    with pytest.raises(ValueError, match="二选一"):
        await bot.send_to_group(
            group_openid="GROUP",
            message=MessageSegment.file_image(b"x" * 5_000_001),
            msg_id="M",
            event_id="E",
        )
    assert adapter.requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["channel", "dms"])
@pytest.mark.parametrize(
    ("message", "segment_type"),
    [
        (
            MessageSegment.markdown("a") + MessageSegment.markdown("b"),
            "markdown",
        ),
        (
            MessageSegment.image("https://e/a.png")
            + MessageSegment.image("https://e/b.png"),
            "image",
        ),
        (
            MessageSegment.file_image(b"a") + MessageSegment.file_image(b"b"),
            "file_image",
        ),
        (
            MessageSegment.embed(MessageEmbed(prompt="a"))
            + MessageSegment.embed(MessageEmbed(prompt="b")),
            "embed",
        ),
    ],
)
async def test_guild_send_rejects_duplicate_segments(target, message, segment_type):
    bot, _ = create_bot()

    kwargs = {"channel_id": "CHANNEL"} if target == "channel" else {"guild_id": "GUILD"}
    sender = bot.send_to_channel if target == "channel" else bot.send_to_dms
    with pytest.raises(MessageSegmentConflict, match=f"多个 {segment_type}"):
        await sender(message=message, **kwargs)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("message", "expected_type"),
    [
        (
            MessageSegment.text("  ") + MessageSegment.markdown("**hi**"),
            2,
        ),
        (
            MessageSegment.text("  ") + MessageSegment.card(_card()),
            8,
        ),
        (
            MessageSegment.text("  ") + MessageSegment.input_notify(InputNotify()),
            6,
        ),
    ],
)
async def test_c2c_blank_text_does_not_conflict_with_exclusive_content(
    message, expected_type
):
    bot, adapter = create_bot()

    await bot.send_to_c2c(openid="USER", message=message)

    data = adapter.requests[-1].json
    assert data["msg_type"] == expected_type
    assert "content" not in data


@pytest.mark.asyncio
async def test_ark_data_falls_back_when_text_is_whitespace():
    bot, adapter = create_bot()
    message = Message.from_qq_message(
        QQMessage(
            id="1",
            content="",
            timestamp="2024-01-01T00:00:00+00:00",
            message_type=3,
            ark_data={"prompt": "卡片摘要", "ark_name": "小程序"},
        )
    ) + MessageSegment.text("  ")

    await bot.send_to_c2c(openid="USER", message=message)

    assert adapter.requests[-1].json["content"] == "卡片摘要"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ark_data", "expected"),
    [
        ({"ark_name": "小程序"}, "[小程序]"),
        ({"ark_type": "miniapp"}, "[miniapp]"),
        ({}, "[卡片]"),
    ],
)
async def test_minimal_ark_data_always_produces_content(ark_data, expected):
    bot, adapter = create_bot()
    message = Message.from_qq_message(
        QQMessage(
            id="1",
            content="",
            timestamp="2024-01-01T00:00:00+00:00",
            message_type=3,
            ark_data=ark_data,
        )
    )

    await bot.send_to_c2c(openid="USER", message=message)

    assert adapter.requests[-1].json["content"] == expected


@pytest.mark.asyncio
async def test_upload_parts_sorts_indexes_and_slices_by_part_size():
    bot, _ = create_bot()
    prepare = _make_upload_prepare(
        block_size="2",
        parts=[
            {"index": 1, "presigned_url": "https://upload/1"},
            {"index": 0, "presigned_url": "https://upload/0"},
        ],
        concurrency=2,
    )
    seen: dict[int, tuple[str, bytes]] = {}

    async def make_part(index, url, data, semaphore, config):
        seen[index] = (url, data)

    await bot._upload_parts(prepare, b"abcd", make_part)

    assert seen == {
        0: ("https://upload/0", b"ab"),
        1: ("https://upload/1", b"cd"),
    }


@pytest.mark.asyncio
async def test_upload_parts_treats_zero_concurrency_as_one():
    bot, _ = create_bot()
    prepare = _make_upload_prepare(
        block_size="2",
        parts=[{"index": 0, "presigned_url": "https://upload/0"}],
        concurrency=0,
    )
    seen: list[int] = []

    async def make_part(index, url, data, semaphore, config):
        async with semaphore:
            seen.append(index)

    await asyncio.wait_for(bot._upload_parts(prepare, b"ab", make_part), timeout=1)
    assert seen == [0]


@pytest.mark.asyncio
async def test_upload_parts_accepts_shorter_last_chunk_from_default_block_size():
    bot, _ = create_bot()
    prepare = _make_upload_prepare(
        block_size="4",
        parts=[
            {"index": 0, "presigned_url": "https://upload/0"},
            {"index": 1, "presigned_url": "https://upload/1"},
            {"index": 2, "presigned_url": "https://upload/2"},
        ],
    )
    seen: dict[int, bytes] = {}

    async def make_part(index, url, data, semaphore, config):
        seen[index] = data

    await bot._upload_parts(prepare, b"abcdefghij", make_part)

    assert seen == {0: b"abcd", 1: b"efgh", 2: b"ij"}


@pytest.mark.asyncio
async def test_upload_parts_cancels_pending_tasks_when_part_fails():
    bot, _ = create_bot()
    prepare = _make_upload_prepare(
        block_size="1",
        parts=[
            {"index": 0, "presigned_url": "https://upload/0"},
            {"index": 1, "presigned_url": "https://upload/1"},
        ],
    )
    started = asyncio.Event()
    cancelled: list[int] = []

    async def make_part(index, url, data, semaphore, config):
        if index == 0:
            await started.wait()
            raise RuntimeError("part failed")
        started.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            cancelled.append(index)
            raise

    with pytest.raises(RuntimeError, match="part failed"):
        await bot._upload_parts(prepare, b"ab", make_part)
    assert cancelled == [1]


@pytest.mark.parametrize(
    ("parts", "error"),
    [
        ([{"index": 1, "presigned_url": "https://upload/1"}], "index"),
        (
            [
                {"index": 0, "presigned_url": "https://upload/0"},
                {"index": 0, "presigned_url": "https://upload/0"},
            ],
            "index",
        ),
        (
            [
                {
                    "index": 0,
                    "presigned_url": "https://upload/0",
                    "block_size": "2",
                },
                {
                    "index": 1,
                    "presigned_url": "https://upload/1",
                    "block_size": "bad",
                },
            ],
            "block_size",
        ),
        (
            [
                {
                    "index": 0,
                    "presigned_url": "https://upload/0",
                    "block_size": "0",
                }
            ],
            "大于 0",
        ),
        (
            [
                {
                    "index": 0,
                    "presigned_url": "https://upload/0",
                    "block_size": "-1",
                }
            ],
            "大于 0",
        ),
        (
            [
                {
                    "index": 0,
                    "presigned_url": "https://upload/0",
                    "block_size": "2",
                },
                {
                    "index": 1,
                    "presigned_url": "https://upload/1",
                    "block_size": "1",
                },
            ],
            "不一致",
        ),
    ],
)
def test_slice_upload_parts_validates_parts(parts, error):
    prepare = _make_upload_prepare(block_size="2", parts=parts)

    with pytest.raises(ValueError, match=error):
        _slice_upload_parts(prepare, b"abcd")


@pytest.mark.parametrize("block_size", ["0", "-1"])
def test_slice_upload_parts_rejects_non_positive_default_block_size(block_size):
    prepare = _make_upload_prepare(block_size=block_size)

    with pytest.raises(ValueError, match="大于 0"):
        _slice_upload_parts(prepare, b"abcd")


@pytest.mark.asyncio
async def test_upload_parts_validates_before_starting_tasks():
    bot, _ = create_bot()
    prepare = _make_upload_prepare(
        block_size="2",
        parts=[{"index": 1, "presigned_url": "https://upload/1"}],
    )
    started: list[int] = []

    async def make_part(index, url, data, semaphore, config):
        started.append(index)

    with pytest.raises(ValueError, match="index"):
        await bot._upload_parts(prepare, b"abcd", make_part)
    await asyncio.sleep(0)
    assert started == []


@pytest.mark.asyncio
async def test_base64_string_over_direct_limit_uses_chunked_upload():
    data = b"x" * 5_000_001
    encoded = b64encode(data).decode()
    bot, adapter = create_bot(
        {
            "upload_id": "UPLOAD",
            "block_size": str(len(data)),
            "parts": [{"index": 0, "presigned_url": "https://upload/part"}],
            "upload_config": {"concurrency": 1, "retry_timeout": 5, "retry_delay": 1},
            "file_info": "INFO",
        }
    )

    await bot.send_to_c2c(
        openid="USER", message=Message(MessageSegment.file_image(encoded))
    )

    paths = [request.url.path for request in adapter.requests]
    assert any(path.endswith("/upload_prepare") for path in paths)
    assert any(path.endswith("/upload_part_finish") for path in paths)
    put_request = next(
        request for request in adapter.requests if request.method == "PUT"
    )
    assert put_request.content == data
    merge_request = next(
        request for request in adapter.requests if request.url.path.endswith("/files")
    )
    assert merge_request.json["upload_id"] == "UPLOAD"
    assert "file_data" not in merge_request.json


@pytest.mark.asyncio
async def test_send_rejects_forum_audit_and_open_forum_as_passive_reply():
    bot, _ = create_bot(GUILD_MESSAGE_RESPONSE)
    audit_event = type_validate_python(
        ForumPublishAuditResult,
        {
            "event_id": "EVENT",
            "guild_id": "GUILD",
            "channel_id": "CHANNEL",
            "author_id": "USER",
            "thread_id": "THREAD",
            "post_id": "POST",
            "reply_id": "REPLY",
            "type": 1,
            "result": 0,
            "err_msg": "",
        },
    )
    open_forum_event = type_validate_python(
        OpenForumThreadCreateEvent,
        {
            "event_id": "EVENT",
            "guild_id": "GUILD",
            "channel_id": "CHANNEL",
            "author_id": "USER",
        },
    )

    for event in (audit_event, open_forum_event):
        with pytest.raises(RuntimeError, match="Event cannot be replied to"):
            await bot.send(event=event, message="hi")


@pytest.mark.asyncio
@pytest.mark.parametrize("method_name", ["post_messages", "post_dms_messages"])
async def test_guild_post_messages_requires_content_field(method_name):
    bot, _ = create_bot(GUILD_MESSAGE_RESPONSE)
    sender = getattr(bot, method_name)
    kwargs = (
        {"channel_id": "CHANNEL"}
        if method_name == "post_messages"
        else {"guild_id": "GUILD"}
    )

    with pytest.raises(MessageSegmentConflict, match="至少需要一个内容字段"):
        await sender(**kwargs)
    with pytest.raises(MessageSegmentConflict, match="至少需要一个内容字段"):
        await sender(content="  ", **kwargs)
    with pytest.raises(MessageSegmentConflict, match="至少需要一个内容字段"):
        await sender(image="", **kwargs)
    with pytest.raises(MessageSegmentConflict, match="至少需要一个内容字段"):
        await sender(file_image=b"", **kwargs)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "message",
    [
        MessageSegment.image(""),
        MessageSegment.image("  "),
        MessageSegment.file_image(b""),
    ],
)
async def test_guild_send_rejects_empty_media_content(message):
    bot, _ = create_bot(GUILD_MESSAGE_RESPONSE)

    with pytest.raises(MessageSegmentConflict, match="至少需要一个内容字段"):
        await bot.send_to_channel(channel_id="CHANNEL", message=message)


def test_handle_response_falls_back_to_code_when_err_code_is_null():
    bot, _ = create_bot()

    with pytest.raises(ActionFailed) as exc_info:
        bot._handle_response(
            Response(200, content='{"err_code": null, "code": 40093001}')
        )

    assert exc_info.value.code == 40093001


def test_handle_response_falls_back_to_code_when_err_code_is_null_ok():
    bot, _ = create_bot()

    assert bot._handle_response(Response(200, content='{"err_code": null}')) == {
        "err_code": None
    }
