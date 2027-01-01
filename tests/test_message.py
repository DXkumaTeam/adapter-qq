from nonebot.compat import type_validate_python

from nonebot.adapters.qq.event import GroupMessageCreateEvent
from nonebot.adapters.qq.message import Message, MessageSegment
from nonebot.adapters.qq.models import (
    Attachment,
    GroupMentionEveryone,
    GroupMentionUser,
    QQMessage,
    QQReplyMessage,
)
from nonebot.adapters.qq.models import Message as GuildMessage


def _qq_message(content: str, mentions=None, attachments=None) -> QQMessage:
    return QQMessage(
        id="1",
        content=content,
        timestamp="2024-01-01T00:00:00+00:00",
        mentions=mentions,
        attachments=attachments,
    )


def test_construct_recognizes_new_mention_everyone_tag():
    message = Message("before<qqbot-at-everyone />after")

    assert [(seg.type, seg.data) for seg in message] == [
        ("text", {"text": "before"}),
        ("mention_everyone", {}),
        ("text", {"text": "after"}),
    ]


def test_construct_recognizes_emoji_tag():
    message = Message("hi<emoji:4>")

    assert [(seg.type, seg.data) for seg in message] == [
        ("text", {"text": "hi"}),
        ("emoji", {"id": "4"}),
    ]


def test_construct_recognizes_emoji_only_message():
    message = Message("<emoji:4>")

    assert [(seg.type, seg.data) for seg in message] == [("emoji", {"id": "4"})]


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
    assert ats[0].data["is_bot"] is False
    assert ats[0].data["is_you"] is False


def test_from_qq_message_matches_mention_by_member_openid():
    message = _qq_message(
        '<qqbot-at-user id="MEMBER_OPENID" /> hello',
        mentions=[
            GroupMentionUser(
                scope="single",
                bot=True,
                id="USER_ID",
                is_you=False,
                member_openid="MEMBER_OPENID",
                username="other bot",
            )
        ],
    )

    result = Message.from_qq_message(message)

    ats = result["mention_user"]
    assert len(ats) == 1
    assert ats[0].data["user_id"] == "MEMBER_OPENID"
    assert ats[0].data["username"] == "other bot"
    assert ats[0].data["is_bot"] is True
    assert ats[0].data["is_you"] is False


def test_from_qq_message_synthesizes_mention_with_bot_and_you_flags():
    message = _qq_message(
        "hi",
        mentions=[
            GroupMentionUser(
                scope="single",
                bot=True,
                id="USER_ID",
                is_you=True,
                member_openid="MEMBER_OPENID",
                username="self bot",
            )
        ],
    )

    result = Message.from_qq_message(message)

    ats = result["mention_user"]
    assert len(ats) == 1
    assert ats[0].data["user_id"] == "MEMBER_OPENID"
    assert ats[0].data["username"] == "self bot"
    assert ats[0].data["is_bot"] is True
    assert ats[0].data["is_you"] is True


def test_from_qq_message_accepts_mention_everyone_with_is_you_false():
    message = _qq_message(
        "hi",
        mentions=[GroupMentionEveryone(scope="all", is_you=False, username="alice")],
    )

    result = Message.from_qq_message(message)

    assert result["mention_everyone"] is not None


def test_voice_attachment_is_audio_with_asr_fields():
    message = _qq_message(
        "",
        attachments=[
            Attachment(
                content_type="voice",
                url="https://example.com/voice.silk",
                filename="voice.silk",
                width=1,
                height=2,
                size=3,
                voice_wav_url="https://example.com/voice.wav",
                asr_refer_text="你好",
            )
        ],
    )

    result = Message.from_qq_message(message)

    assert [(seg.type, seg.data) for seg in result] == [
        (
            "audio",
            {
                "url": "https://example.com/voice.silk",
                "filename": "voice.silk",
                "width": 1,
                "height": 2,
                "size": 3,
                "voice_wav_url": "https://example.com/voice.wav",
                "asr_refer_text": "你好",
            },
        )
    ]


def test_inbound_ark_data_is_preserved_as_segment():
    message = type_validate_python(
        QQMessage,
        {
            "id": "1",
            "content": "",
            "timestamp": "2026-08-05T12:51:27+08:00",
            "message_type": 3,
            "ark_data": {
                "ark_type": "miniapp",
                "ark_name": "小程序",
                "fields": {"title": "标题", "jump_url": "https://example.com"},
            },
        },
    )

    segments = Message.from_qq_message(message)

    assert len(segments) == 1
    assert segments[0].type == "ark_data"
    assert segments[0].data["ark_data"].ark_name == "小程序"
    assert segments[0].data["ark_data"].fields == {
        "title": "标题",
        "jump_url": "https://example.com",
    }


def test_ark_data_segment_validation_converts_dict_to_model():
    message = type_validate_python(
        Message,
        [
            {
                "type": "ark_data",
                "data": {
                    "ark_data": {
                        "ark_type": "miniapp",
                        "ark_name": "小程序",
                    }
                },
            }
        ],
    )

    assert message[0].data["ark_data"].ark_name == "小程序"
    assert str(message[0]) == "<ark_data:小程序>"


def test_from_guild_message_does_not_duplicate_mention_everyone():
    message = GuildMessage(
        id="1",
        channel_id="CHANNEL",
        guild_id="GUILD",
        content="@everyone hi",
        mention_everyone=True,
        author={"id": "AUTHOR"},
    )

    result = Message.from_guild_message(message)

    assert len(result["mention_everyone"]) == 1
    assert result.extract_plain_text() == " hi"


def test_from_guild_message_prepends_structured_mention_everyone():
    message = GuildMessage(
        id="1",
        channel_id="CHANNEL",
        guild_id="GUILD",
        content="hi",
        mention_everyone=True,
        author={"id": "AUTHOR"},
    )

    result = Message.from_guild_message(message)

    assert [(seg.type, seg.data) for seg in result] == [
        ("mention_everyone", {}),
        ("text", {"text": "hi"}),
    ]


def test_inbound_nested_msg_elements_are_preserved():
    message = type_validate_python(
        QQMessage,
        {
            "id": "1",
            "content": "",
            "timestamp": "2026-08-05T12:51:27+08:00",
            "message_type": 103,
            "msg_elements": [
                {
                    "msg_idx": "REFIDX_A",
                    "content": "outer",
                    "msg_elements": [
                        {"msg_idx": "REFIDX_B", "content": "inner"},
                    ],
                }
            ],
        },
    )

    assert message.msg_elements is not None
    assert message.msg_elements[0].msg_elements is not None
    assert message.msg_elements[0].msg_elements[0].content == "inner"


def test_inbound_103_quote_without_content_uses_elements():
    message = type_validate_python(
        QQMessage,
        {
            "id": "1",
            "content": "",
            "timestamp": "2026-08-05T12:51:27+08:00",
            "message_type": 103,
            "msg_elements": [{"msg_idx": "REFIDX_A", "content": "被引用内容"}],
        },
    )

    assert Message.from_qq_message(message).extract_plain_text() == "被引用内容"


def test_inbound_103_quote_does_not_suppress_body_mentions():
    message = type_validate_python(
        QQMessage,
        {
            "id": "1",
            "content": "hi",
            "timestamp": "2026-08-05T12:51:27+08:00",
            "message_type": 103,
            "mentions": [
                {
                    "scope": "single",
                    "bot": False,
                    "id": "BODY",
                    "is_you": False,
                    "member_openid": "BODY",
                    "username": "body",
                }
            ],
            "msg_elements": [
                {"msg_idx": "REFIDX_A", "content": '<qqbot-at-user id="QUOTE" />'}
            ],
        },
    )

    result = Message.from_qq_message(message)

    assert [seg.data["user_id"] for seg in result["mention_user"]] == [
        "BODY",
        "QUOTE",
    ]


def test_inbound_103_whitespace_content_has_no_leading_newline():
    message = type_validate_python(
        QQMessage,
        {
            "id": "1",
            "content": " ",
            "timestamp": "2026-08-05T12:51:27+08:00",
            "message_type": 103,
            "msg_elements": [{"msg_idx": "REFIDX_A", "content": "quote"}],
        },
    )

    assert Message.from_qq_message(message).extract_plain_text() == " quote"


def test_inbound_parallel_message_is_preserved():
    message = type_validate_python(
        QQMessage,
        {
            "id": "1",
            "content": "",
            "timestamp": "2026-08-05T12:51:27+08:00",
            "message_type": 101,
            "parallel_message": {"msg_nodes": [{"message_type": 0, "content": "node"}]},
        },
    )

    assert message.parallel_message is not None
    assert message.parallel_message.msg_nodes[0].content == "node"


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


def test_get_reply_message_expands_nested_elements_without_message_type():
    event = type_validate_python(
        GroupMessageCreateEvent,
        {
            "id": "1",
            "content": "hi",
            "timestamp": "2026-08-05T12:51:27+08:00",
            "author": {
                "id": "SENDER",
                "member_openid": "SENDER",
            },
            "group_openid": "GROUP",
            "reply": {
                "content": "outer",
                "msg_elements": [
                    {
                        "content": "inner",
                        "msg_elements": [{"content": "deep"}],
                    }
                ],
            },
        },
    )

    reply = event.get_reply_message()

    assert reply is not None
    assert reply.extract_plain_text() == "outerinnerdeep"


def test_parallel_message_nodes_are_flattened():
    message = QQMessage(
        id="1",
        content="",
        timestamp="2024-01-01T00:00:00+00:00",
        message_type=101,
        parallel_message={
            "msg_nodes": [
                {"message_type": 0, "content": "a"},
                {
                    "message_type": 3,
                    "attachments": [
                        {"content_type": "image/png", "url": "https://e/x.png"}
                    ],
                },
                {"message_type": 0, "content": "b"},
            ]
        },
    )

    result = Message.from_qq_message(message)

    assert [seg.type for seg in result] == ["text", "image", "text", "text"]
    assert "".join(seg.data["text"] for seg in result["text"]) == "a\nb"


def test_parallel_message_node_nested_elements_are_flattened():
    message = QQMessage(
        id="1",
        content="",
        timestamp="2024-01-01T00:00:00+00:00",
        message_type=101,
        parallel_message={
            "msg_nodes": [
                {
                    "content": "node",
                    "msg_elements": [
                        {
                            "content": "inner",
                            "msg_elements": [{"content": "deep"}],
                        }
                    ],
                }
            ]
        },
    )

    result = Message.from_qq_message(message)

    assert result.extract_plain_text() == "nodeinnerdeep"


def test_nested_element_without_message_type_expands_parallel_message():
    message = QQMessage(
        id="1",
        content="",
        timestamp="2024-01-01T00:00:00+00:00",
        message_type=102,
        msg_elements=[
            {
                "parallel_message": {
                    "msg_nodes": [
                        {"message_type": 0, "content": "a"},
                        {"message_type": 0, "content": "b"},
                    ]
                }
            }
        ],
    )

    result = Message.from_qq_message(message)

    assert result.extract_plain_text() == "a\nb"


def test_nested_empty_parallel_message_falls_back_to_msg_elements():
    message = QQMessage(
        id="1",
        content="",
        timestamp="2024-01-01T00:00:00+00:00",
        message_type=102,
        msg_elements=[
            {
                "parallel_message": {"msg_nodes": []},
                "msg_elements": [{"content": "fallback"}],
            }
        ],
    )

    result = Message.from_qq_message(message)

    assert result.extract_plain_text() == "fallback"


def test_nested_parallel_message_does_not_expand_msg_elements_twice():
    message = QQMessage(
        id="1",
        content="",
        timestamp="2024-01-01T00:00:00+00:00",
        message_type=102,
        msg_elements=[
            {
                "parallel_message": {"msg_nodes": [{"content": "node"}]},
                "msg_elements": [{"content": "extra"}],
            }
        ],
    )

    result = Message.from_qq_message(message)

    assert result.extract_plain_text() == "node"


def test_chat_record_elements_are_flattened():
    message = QQMessage(
        id="1",
        content="聊天记录",
        timestamp="2024-01-01T00:00:00+00:00",
        message_type=102,
        msg_elements=[
            {"content": "first"},
            {
                "content": "",
                "attachments": [
                    {"content_type": "image/png", "url": "https://e/x.png"}
                ],
            },
        ],
    )

    result = Message.from_qq_message(message)

    assert [seg.type for seg in result] == ["text", "text", "image"]
    assert "".join(seg.data["text"] for seg in result["text"]) == "聊天记录first"


def test_group_mentions_keep_documented_fields():
    user, everyone = type_validate_python(
        list[GroupMentionUser | GroupMentionEveryone],
        [
            {
                "scope": "single",
                "bot": False,
                "id": "1",
                "is_you": False,
                "member_openid": "1",
                "username": "alice",
                "member_role": "admin",
            },
            {
                "scope": "all",
                "is_you": True,
                "username": "bot",
                "id": "2",
                "bot": True,
                "member_openid": "2",
                "member_role": "owner",
            },
        ],
    )

    assert isinstance(user, GroupMentionUser)
    assert user.member_role == "admin"
    assert isinstance(everyone, GroupMentionEveryone)
    assert everyone.member_openid == "2"


def test_nested_chat_record_elements_are_flattened():
    message = QQMessage(
        id="1",
        content="",
        timestamp="2024-01-01T00:00:00+00:00",
        message_type=102,
        msg_elements=[
            {
                "message_type": 102,
                "content": "outer",
                "msg_elements": [{"content": "nested"}],
            }
        ],
    )

    result = Message.from_qq_message(message)

    assert "".join(seg.data["text"] for seg in result["text"]) == "outernested"


def test_deeply_nested_elements_without_message_type_are_flattened():
    message = QQMessage(
        id="1",
        content="",
        timestamp="2024-01-01T00:00:00+00:00",
        message_type=102,
        msg_elements=[
            {
                "message_type": 102,
                "content": "outer",
                "msg_elements": [
                    {
                        "content": "inner",
                        "msg_elements": [{"content": "deep"}],
                    }
                ],
            }
        ],
    )

    result = Message.from_qq_message(message)

    assert result.extract_plain_text() == "outerinnerdeep"


def test_ark_data_is_not_plain_content():
    message = Message.from_qq_message(
        QQMessage(
            id="1",
            content="",
            timestamp="2024-01-01T00:00:00+00:00",
            message_type=3,
            ark_data={"ark_name": "小程序"},
        )
    )

    assert message.extract_content() == ""


def test_segment_factories_return_mapped_classes():
    from nonebot.adapters.qq import message as message_module
    from nonebot.adapters.qq.message import MessageSegment

    assert message_module.SEGMENT_TYPE_MAP["stream"] is message_module.Stream
    assert message_module.SEGMENT_TYPE_MAP["prompt_keyboard"] is (
        message_module.PromptKeyboard
    )
    assert message_module.SEGMENT_TYPE_MAP["action_button"] is (
        message_module.ActionButton
    )

    stream = MessageSegment.stream(1, index=0)
    assert type(stream) is message_module.Stream


def test_reply_parallel_message_is_expanded():
    reply = QQReplyMessage(
        message_type=101,
        parallel_message={"msg_nodes": [{"content": "first"}, {"content": "second"}]},
    )

    result = Message.from_qq_message(reply)

    assert result.extract_plain_text() == "first\nsecond"


def test_group_mention_everyone_accepts_is_you_false_from_raw():
    (everyone,) = type_validate_python(
        list[GroupMentionUser | GroupMentionEveryone],
        [{"scope": "all", "is_you": False, "username": "alice"}],
    )

    assert isinstance(everyone, GroupMentionEveryone)


def test_message_and_segment_add_parse_string_like_construct():
    assert [seg.type for seg in Message("a") + "<emoji:4>"] == ["text", "emoji"]
    assert [seg.type for seg in "<emoji:4>" + Message("a")] == ["emoji", "text"]
    assert [seg.type for seg in MessageSegment.text("a") + "<emoji:4>"] == [
        "text",
        "emoji",
    ]
    assert [seg.type for seg in "<emoji:4>" + MessageSegment.text("a")] == [
        "emoji",
        "text",
    ]


def test_top_level_102_parallel_message_is_expanded():
    message = QQMessage(
        id="1",
        content="",
        timestamp="2024-01-01T00:00:00+00:00",
        message_type=102,
        parallel_message={
            "msg_nodes": [
                {"message_type": 0, "content": "a"},
                {"message_type": 0, "content": "b"},
            ]
        },
        msg_elements=[{"content": "extra"}],
    )

    result = Message.from_qq_message(message)

    assert result.extract_plain_text() == "a\nb"


def test_top_level_102_content_precedes_parallel_message():
    message = QQMessage(
        id="1",
        content="聊天记录",
        timestamp="2024-01-01T00:00:00+00:00",
        message_type=102,
        parallel_message={
            "msg_nodes": [
                {"message_type": 0, "content": "a"},
                {"message_type": 0, "content": "b"},
            ]
        },
    )

    result = Message.from_qq_message(message)

    assert result.extract_plain_text() == "聊天记录a\nb"


def test_top_level_102_empty_parallel_message_falls_back_to_msg_elements():
    message = QQMessage(
        id="1",
        content="",
        timestamp="2024-01-01T00:00:00+00:00",
        message_type=102,
        parallel_message={"msg_nodes": []},
        msg_elements=[{"content": "fallback"}],
    )

    result = Message.from_qq_message(message)

    assert result.extract_plain_text() == "fallback"
