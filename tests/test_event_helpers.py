from types import SimpleNamespace

from nonebot.compat import type_validate_python

from nonebot.adapters.qq.bot import _check_at_me
from nonebot.adapters.qq.event import (
    C2CMessageCreateEvent,
    GroupMessageCreateEvent,
    MessageCreateEvent,
)


def _mention(
    *,
    id: str,
    member_openid: str,
    username: str,
    bot: bool,
    is_you: bool,
) -> dict:
    return {
        "scope": "single",
        "bot": bot,
        "id": id,
        "is_you": is_you,
        "member_openid": member_openid,
        "username": username,
    }


def _group_event(
    content: str,
    mentions: list[dict],
    *,
    message_type: int | None = None,
    msg_elements: list[dict] | None = None,
) -> GroupMessageCreateEvent:
    data: dict = {
        "id": "1",
        "content": content,
        "timestamp": "2026-08-05T12:51:27+08:00",
        "author": {
            "id": "SENDER",
            "member_openid": "SENDER",
            "username": "sender",
            "bot": False,
        },
        "group_openid": "GROUP",
        "mentions": mentions,
    }
    if message_type is not None:
        data["message_type"] = message_type
    if msg_elements is not None:
        data["msg_elements"] = msg_elements
    return type_validate_python(GroupMessageCreateEvent, data)


def test_body_leading_at_bot_is_removed():
    event = _group_event(
        "<@BOT_MEMBER> hello",
        [
            _mention(
                id="BOT_ID",
                member_openid="BOT_MEMBER",
                username="bot",
                bot=True,
                is_you=True,
            )
        ],
    )
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT_ID", username="bot"))

    _check_at_me(bot, event)

    assert event.to_me is True
    assert "mention_user" not in [seg.type for seg in event.get_message()]
    assert event.get_message().extract_plain_text() == "hello"


def test_body_leading_at_bot_after_whitespace_is_removed():
    event = _group_event(
        " <@BOT_MEMBER> hello",
        [
            _mention(
                id="BOT_ID",
                member_openid="BOT_MEMBER",
                username="bot",
                bot=True,
                is_you=True,
            )
        ],
    )
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT_ID", username="bot"))

    _check_at_me(bot, event)

    assert event.to_me is True
    assert "mention_user" not in [seg.type for seg in event.get_message()]
    assert event.get_message().extract_plain_text() == "hello"


def test_group_message_preserves_leading_indentation():
    event = _group_event("   indented code", [])
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT_ID", username="bot"))

    _check_at_me(bot, event)

    assert event.get_message().extract_plain_text() == "   indented code"


def test_guild_leading_at_bot_after_whitespace_is_removed():
    event = type_validate_python(
        MessageCreateEvent,
        {
            "id": "1",
            "channel_id": "CHANNEL",
            "guild_id": "GUILD",
            "content": " <@!BOT_ID> hello",
            "timestamp": "2026-08-05T12:51:27+08:00",
            "author": {"id": "AUTHOR"},
        },
    )
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT_ID", username="bot"))

    _check_at_me(bot, event)

    assert event.to_me is True
    assert "mention_user" not in [seg.type for seg in event.get_message()]
    assert event.get_message().extract_plain_text() == "hello"


def test_c2c_quoted_trailing_at_bot_is_not_removed():
    event = type_validate_python(
        C2CMessageCreateEvent,
        {
            "id": "1",
            "content": "hi <@BOT_ID>",
            "timestamp": "2026-08-05T12:51:27+08:00",
            "author": {"id": "AUTHOR", "user_openid": "USER_OPENID"},
            "message_type": 103,
            "msg_elements": [{"content": "quoted <@BOT_ID>"}],
        },
    )
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT_ID", username="bot"))

    _check_at_me(bot, event)

    assert event.get_message()[-1].type == "mention_user"
    assert (
        event.get_message()
        .extract_content()
        .endswith('quoted <qqbot-at-user id="BOT_ID" />')
    )


def test_c2c_quoted_leading_at_bot_is_not_removed():
    event = type_validate_python(
        C2CMessageCreateEvent,
        {
            "id": "1",
            "content": "",
            "timestamp": "2026-08-05T12:51:27+08:00",
            "author": {"id": "AUTHOR", "user_openid": "USER_OPENID"},
            "message_type": 102,
            "msg_elements": [{"content": "<@BOT_ID>quoted"}],
        },
    )
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT_ID", username="bot"))

    _check_at_me(bot, event)

    assert event.get_message()[0].type == "mention_user"
    assert event.get_message().extract_plain_text() == "quoted"


def test_mid_message_at_bot_sets_to_me_without_removing_segment():
    event = _group_event(
        "hello <@BOT_MEMBER> middle <@OTHER_MEMBER>",
        [
            _mention(
                id="BOT_ID",
                member_openid="BOT_MEMBER",
                username="bot",
                bot=True,
                is_you=True,
            ),
            _mention(
                id="OTHER_ID",
                member_openid="OTHER_MEMBER",
                username="other bot",
                bot=True,
                is_you=False,
            ),
        ],
    )
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT_ID", username="bot"))

    _check_at_me(bot, event)

    assert event.to_me is True
    assert [seg.data["user_id"] for seg in event.get_message()["mention_user"]] == [
        "BOT_ID",
        "OTHER_MEMBER",
    ]
    assert event.get_message().extract_plain_text() == "hello  middle "


def test_other_bot_mention_does_not_set_to_me_or_get_rewritten():
    event = _group_event(
        "hi <@OTHER_MEMBER>",
        [
            _mention(
                id="OTHER_ID",
                member_openid="OTHER_MEMBER",
                username="other bot",
                bot=True,
                is_you=False,
            )
        ],
    )
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT_ID", username="bot"))

    _check_at_me(bot, event)

    assert event.to_me is False
    assert [seg.data["user_id"] for seg in event.get_message()["mention_user"]] == [
        "OTHER_MEMBER"
    ]
    assert "hi " in event.get_message().extract_plain_text()


def test_quoted_mention_matching_bot_id_does_not_set_to_me():
    event = _group_event(
        "hello",
        [],
        message_type=103,
        msg_elements=[{"content": "quoted <@BOT_MEMBER> tail"}],
    )
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT_MEMBER", username="bot"))

    _check_at_me(bot, event)

    assert event.to_me is False
    assert [seg.data["user_id"] for seg in event.get_message()["mention_user"]] == [
        "BOT_MEMBER"
    ]
    assert event.get_message().extract_plain_text() == "hello\nquoted  tail"


def test_trailing_quoted_mention_matching_bot_id_is_not_removed():
    event = _group_event(
        "hello",
        [],
        message_type=103,
        msg_elements=[{"content": "quoted <@BOT_MEMBER>"}],
    )
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT_MEMBER", username="bot"))

    _check_at_me(bot, event)

    assert event.to_me is False
    assert [seg.data["user_id"] for seg in event.get_message()["mention_user"]] == [
        "BOT_MEMBER"
    ]
    assert event.get_message().extract_plain_text() == "hello\nquoted "


def test_leading_quoted_mention_matching_bot_id_is_not_removed():
    event = _group_event(
        "",
        [],
        message_type=102,
        msg_elements=[{"content": "<@BOT_MEMBER>quoted"}],
    )
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT_MEMBER", username="bot"))

    _check_at_me(bot, event)

    assert event.to_me is False
    assert [seg.data["user_id"] for seg in event.get_message()["mention_user"]] == [
        "BOT_MEMBER"
    ]
    assert event.get_message().extract_plain_text() == "quoted"
