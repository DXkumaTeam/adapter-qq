from nonebot.compat import type_validate_python

from nonebot.adapters.qq.event import GroupMessageCreateEvent
from nonebot.adapters.qq.message import Message
from nonebot.adapters.qq.models import GroupMentionEveryone, GroupMentionUser, QQMessage


def _qq_message(content: str, mentions=None) -> QQMessage:
    return QQMessage(
        id="1",
        content=content,
        timestamp="2024-01-01T00:00:00+00:00",
        mentions=mentions,
    )


def test_construct_recognizes_new_mention_everyone_tag():
    message = Message("before<qqbot-at-everyone />after")

    assert [(seg.type, seg.data) for seg in message] == [
        ("text", {"text": "before"}),
        ("mention_everyone", {}),
        ("text", {"text": "after"}),
    ]


def test_construct_still_recognizes_legacy_at_tags():
    # 旧版协议文档标注“即将弃用”，发送侧已切换新格式，但接收侧保留兜底识别
    message = Message("<@all>hi <@123>")

    assert [(seg.type, seg.data) for seg in message] == [
        ("mention_everyone", {}),
        ("text", {"text": "hi "}),
        ("mention_user", {"user_id": "123"}),
    ]


def test_construct_still_recognizes_literal_at_everyone():
    message = Message("hi @everyone bye")

    assert [(seg.type, seg.data) for seg in message] == [
        ("text", {"text": "hi "}),
        ("mention_everyone", {}),
        ("text", {"text": " bye"}),
    ]


def test_from_qq_message_recognizes_structured_mention_everyone():
    # GroupMentionEveryone 结构化数据下发"@全体成员"，content 文本里没有对应标签
    message = _qq_message(
        "hello",
        mentions=[GroupMentionEveryone(scope="all", is_you=True, username="bot")],
    )

    result = Message.from_qq_message(message)

    assert result["mention_everyone"] is not None
    assert [(seg.type, seg.data) for seg in result] == [
        ("mention_everyone", {}),
        ("text", {"text": "hello"}),
    ]


def test_from_qq_message_does_not_duplicate_mention_everyone():
    # content 里已经带了 <qqbot-at-everyone />，mentions 结构化数据也标了同一件事
    message = _qq_message(
        "<qqbot-at-everyone />hello",
        mentions=[GroupMentionEveryone(scope="all", is_you=True, username="bot")],
    )

    result = Message.from_qq_message(message)

    assert len(result["mention_everyone"]) == 1


def test_from_qq_message_still_handles_mention_user():
    message = _qq_message(
        "hi",
        mentions=[
            GroupMentionUser(
                scope="single",
                bot=False,
                id="123",
                is_you=False,
                member_openid="123",
                username="alice",
            )
        ],
    )

    result = Message.from_qq_message(message)

    ats = result["mention_user"]
    assert len(ats) == 1
    assert ats[0].data["user_id"] == "123"
    assert ats[0].data["username"] == "alice"


def test_group_message_event_group_id_is_optional():
    # 文档事件体不再列出 group_id，缺少时不应导致事件解析失败
    event = type_validate_python(
        GroupMessageCreateEvent,
        {
            "id": "1",
            "content": "hi",
            "timestamp": "2026-08-05T12:51:27+08:00",
            "author": {
                "id": "SENDER",
                "bot": False,
                "member_openid": "SENDER",
                "member_role": "member",
            },
            "group_openid": "GROUP",
        },
    )

    assert event.group_id is None
