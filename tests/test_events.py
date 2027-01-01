import json

from nonebot.compat import type_validate_python
import pytest

from nonebot.adapters.qq import Adapter
from nonebot.adapters.qq.event import (
    AudioOrLiveChannelMemberEnterEvent,
    AudioOrLiveChannelMemberExitEvent,
    C2CMessageCreateEvent,
    ChannelCreateEvent,
    Event,
    ForumPostCreateEvent,
    ForumReplyCreateEvent,
    ForumThreadCreateEvent,
    FriendAddEvent,
    FriendDelEvent,
    GroupAddRobotEvent,
    GroupAtMessageCreateEvent,
    GroupBotPermissionChangeEvent,
    GroupBotProactiveMsgChangeEvent,
    GroupBotRecvScopeChangeEvent,
    GroupMemberRemoveEvent,
    GroupMemberRoleChangeEvent,
    GroupMessageCreateEvent,
    GuildCreateEvent,
    GuildDeleteEvent,
    GuildUpdateEvent,
    InteractionCreateEvent,
    MessageDeleteEvent,
    SubscribeMessageStatusEvent,
)
from nonebot.adapters.qq.models import (
    Dispatch,
    GetThreadsListReturn,
    GroupInfoReturn,
    Nudge,
    NudgeUser,
)


def _group_message() -> dict:
    return {
        "id": "1",
        "content": "hi",
        "timestamp": "2026-08-05T12:51:27+08:00",
        "author": {
            "id": "SENDER",
            "bot": False,
            "member_openid": "SENDER",
            "member_role": "member",
            "member_nickname": "昵称",
            "avatar": "https://example.com/avatar.png",
        },
        "group_id": "GROUP",
        "group_openid": "GROUP",
        "union_group_openid": "UNION_GROUP",
    }


def test_group_message_event_keeps_union_openid_and_author_fields():
    event = type_validate_python(GroupMessageCreateEvent, _group_message())

    assert event.union_group_openid == "UNION_GROUP"
    assert event.author.member_nickname == "昵称"
    assert event.author.avatar == "https://example.com/avatar.png"


def test_unknown_payload_falls_back_to_base_event():
    payload = type_validate_python(
        Dispatch,
        {
            "op": 0,
            "t": "UNKNOWN_EVENT",
            "id": "EVENT_ID",
            "d": {"foo": "bar"},
        },
    )

    event = Adapter.payload_to_event(payload)

    assert type(event) is Event
    assert event.event_id == "EVENT_ID"
    assert event.get_type() == "UNKNOWN_EVENT"
    assert event.get_event_name() == "UNKNOWN_EVENT"


def test_c2c_nudge_event_parses_nudge():
    event = type_validate_python(
        C2CMessageCreateEvent,
        {
            "id": "ROBOT1.0_nudge",
            "content": "小华戳了戳你",
            "timestamp": "2026-12-24T21:50:16+08:00",
            "author": {
                "id": "USER_OPENID",
                "username": "小华",
                "user_openid": "USER_OPENID",
                "union_openid": "USER_UNION_OPENID",
            },
            "message_type": 104,
            "nudge": {
                "from": {
                    "id": "USER_OPENID",
                    "username": "小华",
                    "user_openid": "USER_OPENID",
                    "union_openid": "USER_UNION_OPENID",
                },
                "to": {
                    "id": "BOT_OPENID",
                    "username": "机器人123",
                    "user_openid": "BOT_OPENID",
                    "union_openid": "BOT_UNION_OPENID",
                },
                "action": "戳一戳",
            },
        },
    )

    assert event.message_type == 104
    assert isinstance(event.nudge, Nudge)
    assert event.nudge.action == "戳一戳"
    assert event.nudge.from_.user_openid == "USER_OPENID"
    assert event.nudge.from_.member_openid is None
    assert event.nudge.to.user_openid == "BOT_OPENID"
    assert event.get_message().extract_plain_text() == "小华戳了戳你"


def test_group_nudge_event_parses_nudge_and_defaults_missing_author_fields():
    payload = _group_message()
    payload["content"] = "小华戳了戳你"
    payload["message_type"] = 104
    del payload["author"]["bot"]
    del payload["author"]["member_role"]
    payload["nudge"] = {
        "from": {
            "id": "SENDER",
            "username": "sender",
            "member_openid": "SENDER",
            "member_nickname": "昵称",
            "union_openid": "USER_UNION_OPENID",
        },
        "to": {
            "id": "BOT_MEMBER_OPENID",
            "username": "机器人123",
            "bot": True,
            "member_openid": "BOT_MEMBER_OPENID",
            "is_you": True,
            "member_nickname": "机器人123",
            "union_openid": "BOT_UNION_OPENID",
        },
        "action": "戳一戳",
    }

    for event_class in (GroupMessageCreateEvent, GroupAtMessageCreateEvent):
        event = type_validate_python(event_class, payload)

        assert event.message_type == 104
        assert event.author.bot is False
        assert event.author.member_role is None
        assert isinstance(event.nudge, Nudge)
        assert event.nudge.action == "戳一戳"
        assert event.nudge.from_.member_openid == "SENDER"
        assert event.nudge.from_.bot is None
        assert event.nudge.to.bot is True
        assert event.nudge.to.is_you is True
        assert event.union_group_openid == "UNION_GROUP"
        assert event.get_message().extract_plain_text() == "小华戳了戳你"


def test_nudge_accepts_python_field_name():
    nudge = Nudge(from_=NudgeUser(id="FROM"), to=NudgeUser(id="TO"), action="戳一戳")

    assert nudge.from_.id == "FROM"
    assert nudge.to.id == "TO"
    assert nudge.action == "戳一戳"


def test_group_robot_event_keeps_union_group_openid():
    event = type_validate_python(
        GroupAddRobotEvent,
        {
            "timestamp": 1784570534,
            "group_openid": "GROUP",
            "op_member_openid": "OPERATOR",
            "union_group_openid": "UNION_GROUP",
        },
    )

    assert event.union_group_openid == "UNION_GROUP"


def test_group_member_remove_keeps_user_openid_and_union_group_openid():
    event = type_validate_python(
        GroupMemberRemoveEvent,
        {
            "timestamp": 1784276759,
            "group_openid": "GROUP",
            "member_openid": "MEMBER",
            "user_openid": "USER",
            "union_group_openid": "UNION_GROUP",
        },
    )

    assert event.user_openid == "USER"
    assert event.union_group_openid == "UNION_GROUP"


def test_group_info_keeps_union_group_openid():
    info = type_validate_python(
        GroupInfoReturn,
        {
            "group_openid": "GROUP",
            "group_name": "name",
            "group_finger_memo": "",
            "group_class_text": "",
            "group_tags": [],
            "group_member_num": 1,
            "union_group_openid": "UNION_GROUP",
        },
    )

    assert info.union_group_openid == "UNION_GROUP"


def test_subscribe_message_status_event_is_registered():
    event = Adapter.payload_to_event(
        Dispatch(
            opcode=0,
            data={
                "openid": "USER",
                "result": [
                    {
                        "template_id": 1,
                        "custom_template_id": "tpl",
                        "op": 1,
                        "subscribe_id": "sub",
                        "subscribe_ts": 1,
                        "update_ts": 2,
                    }
                ],
            },
            type="SUBSCRIBE_MESSAGE_STATUS",
            id="SUBSCRIBE_MESSAGE_STATUS:1",
        )
    )

    assert isinstance(event, SubscribeMessageStatusEvent)
    assert event.get_user_id() == "USER"
    assert event.result[0].subscribe_id == "sub"


def test_interaction_event_keeps_new_resolved_fields():
    event = type_validate_python(
        InteractionCreateEvent,
        {
            "id": "INTERACTION",
            "type": 16,
            "version": 1,
            "timestamp": "2026-07-20T21:53:54+08:00",
            "scene": "c2c",
            "chat_type": 2,
            "user_openid": "USER",
            "application_id": "APP",
            "data": {
                "type": 16,
                "resolved": {
                    "action": "ENTER_STORY",
                    "message_scene": {"ext": ["disable_net_search=1"]},
                    "authorize_data": {"opt_scene": "dialog", "scope": "c2c_push"},
                },
            },
        },
    )

    assert event.data.type == 16
    assert event.data.resolved.action == "ENTER_STORY"
    assert event.data.resolved.message_scene is not None
    assert event.data.resolved.message_scene.ext == ["disable_net_search=1"]
    assert event.data.resolved.authorize_data is not None
    assert event.data.resolved.authorize_data.scope == "c2c_push"


def test_friend_add_event_keeps_scene_and_author():
    event = type_validate_python(
        FriendAddEvent,
        {
            "timestamp": "2026-08-05T12:51:27+08:00",
            "openid": "USER",
            "scene": 2004,
            "scene_param": "CALLBACK",
            "author": {"union_openid": "UNION"},
            "short_code": "SHORT",
        },
    )

    assert event.scene == 2004
    assert event.scene_param == "CALLBACK"
    assert event.author is not None
    assert event.author.union_openid == "UNION"
    assert event.short_code == "SHORT"


def _guild_payload() -> dict:
    return {
        "id": "123456789012345678",
        "name": "测试频道",
        "icon": "https://example.com/icon.png",
        "owner_id": "123456789012345678",
        "member_count": 10,
        "max_members": 1000,
        "description": "频道描述",
    }


def test_guild_events_parse_without_owner_field():
    for event_class in (GuildCreateEvent, GuildUpdateEvent, GuildDeleteEvent):
        event = type_validate_python(event_class, _guild_payload())
        assert event.owner is None
        assert event.joined_at is None
        assert event.op_user_id is None


def test_guild_delete_event_parses_joined_at_and_op_user():
    payload = _guild_payload()
    payload["op_user_id"] = "OPERATOR"
    payload["joined_at"] = "2024-01-01T00:00:00+00:00"

    event = type_validate_python(GuildDeleteEvent, payload)

    assert event.op_user_id == "OPERATOR"
    assert event.joined_at is not None


def test_channel_create_parses_without_op_user_id():
    event = type_validate_python(
        ChannelCreateEvent,
        {
            "id": "123456",
            "guild_id": "GUILD",
            "name": "新子频道",
            "type": 0,
            "sub_type": 0,
            "position": 1,
            "owner_id": "OWNER",
        },
    )

    assert event.op_user_id is None


def test_interaction_without_chat_type_derives_user_from_scene():
    event = type_validate_python(
        InteractionCreateEvent,
        {
            "application_id": "APP",
            "data": {"resolved": {"authorize_data": {}}},
            "id": "EVENT",
            "scene": "c2c",
            "timestamp": "2026-07-20T21:54:38+08:00",
            "type": 18,
            "user_openid": "USER",
            "version": 1,
        },
    )

    assert event.chat_type is None
    assert event.get_user_id() == "USER"
    assert event.get_session_id() == "friend_USER"


def test_audio_events_exported_from_package_root():
    import nonebot.adapters.qq as qq

    assert qq.AudioOrLiveChannelMemberEnterEvent is AudioOrLiveChannelMemberEnterEvent
    assert qq.AudioOrLiveChannelMemberExitEvent is AudioOrLiveChannelMemberExitEvent


def test_new_group_events_parse_doc_examples():
    permission = type_validate_python(
        GroupBotPermissionChangeEvent,
        {
            "timestamp": 1796119332,
            "group_openid": "GROUP",
            "bot_openid": "BOT",
            "op_member_openid": "OP",
            "changes": [
                {"permission": "recall_others_message", "enabled": True},
            ],
        },
    )
    assert permission.changes[0].enabled is True
    assert permission.get_session_id() == "group_GROUP_OP"

    proactive = type_validate_python(
        GroupBotProactiveMsgChangeEvent,
        {
            "timestamp": 1796119332,
            "group_openid": "GROUP",
            "bot_openid": "BOT",
            "op_member_openid": "OP",
            "allow_proactive_msg": False,
            "previous_allow_proactive_msg": True,
        },
    )
    assert proactive.previous_allow_proactive_msg is True

    scope = type_validate_python(
        GroupBotRecvScopeChangeEvent,
        {
            "timestamp": 1796119332,
            "group_openid": "GROUP",
            "bot_openid": "BOT",
            "op_member_openid": "OP",
            "recv_msg_setting": "all",
            "previous_recv_msg_setting": "only_mention",
        },
    )
    assert scope.recv_msg_setting == "all"

    role = type_validate_python(
        GroupMemberRoleChangeEvent,
        {
            "timestamp": 1796119332,
            "group_openid": "GROUP",
            "member_openid": "MEMBER",
            "op_member_openid": "OP",
            "member_role": "admin",
            "previous_member_role": "member",
            "admin_permissions": [
                {"permission": "remove_member", "group_authorized": True},
            ],
        },
    )
    assert role.admin_permissions is not None
    assert role.admin_permissions[0].permission == "remove_member"
    assert role.get_user_id() == "MEMBER"


def test_new_group_events_dispatch_from_payload():
    from nonebot.adapters.qq.models import Dispatch

    event = Adapter.payload_to_event(
        Dispatch(
            opcode=0,
            type="GROUP_MEMBER_ROLE_CHANGE",
            id="EVENT",
            data={
                "timestamp": 1796119332,
                "group_openid": "GROUP",
                "member_openid": "MEMBER",
                "op_member_openid": "OP",
                "member_role": "admin",
                "previous_member_role": "member",
                "admin_permissions": [],
            },
        )
    )
    assert isinstance(event, GroupMemberRoleChangeEvent)


def test_forum_events_parse_doc_examples():
    thread = type_validate_python(
        ForumThreadCreateEvent,
        {
            "event_id": "E1",
            "guild_id": 47129941624960822,
            "channel_id": 1661124,
            "author_id": 144115218182563108,
            "thread_info": {
                "thread_id": "T1",
                "title": [{"type": 1, "text_info": {"text": "Test"}}],
                "content": [
                    {"type": 1, "text_info": {"text": "tencent"}},
                    {
                        "type": 5,
                        "channel_info": {
                            "channel_id": 1505272,
                            "channel_name": "#隐私子频道",
                        },
                    },
                    {
                        "type": 3,
                        "url_info": {
                            "url": "https://apple.com",
                            "display_text": "Apple",
                        },
                    },
                ],
                "date_time": "2021-12-30T15:17:34+08:00",
            },
        },
    )
    assert thread.guild_id == "47129941624960822"
    assert thread.thread_info.title.rich_objects is not None
    assert len(thread.thread_info.content.rich_objects or []) == 3

    post = type_validate_python(
        ForumPostCreateEvent,
        {
            "event_id": "E2",
            "guild_id": "47129941624960822",
            "channel_id": "1661124",
            "author_id": "144115218182563108",
            "post_info": {
                "thread_id": "T1",
                "post_id": "P1",
                "content": [
                    {"type": 1, "text_info": {"text": "test"}},
                    {"type": 4, "emoji_info": {"id": 109, "type": "1"}},
                ],
                "date_time": "2021-12-30T15:17:34+08:00",
            },
        },
    )
    assert post.post_info.post_id == "P1"

    reply = type_validate_python(
        ForumReplyCreateEvent,
        {
            "event_id": "E3",
            "guild_id": 47129941624960822,
            "channel_id": 1661124,
            "author_id": 144115218182563108,
            "reply_info": {
                "thread_id": "T1",
                "post_id": "P1",
                "reply_id": "R1",
                "content": [{"type": 1, "text_info": {"text": "Apple"}}],
                "date_time": "2021-12-30T15:17:34+08:00",
            },
        },
    )
    assert reply.reply_info.reply_id == "R1"


def test_forum_rich_text_handles_json_and_plain_strings():
    for value in [
        "2024",
        "true",
        "null",
        '"quoted"',
        "[1,2]",
        "[]",
        "{}",
        "普通文本",
    ]:
        event = type_validate_python(
            ForumThreadCreateEvent,
            {
                "event_id": "E1",
                "guild_id": "G",
                "channel_id": "C",
                "author_id": "A",
                "thread_info": {
                    "thread_id": "T1",
                    "title": value,
                    "content": value,
                    "date_time": "2021-12-30T15:17:34+08:00",
                },
            },
        )
        assert event.thread_info.title.rich_objects[0].text_info.text == value
        assert event.thread_info.content.rich_objects[0].text_info.text == value

    paragraphs = json.dumps(
        {"paragraphs": [{"elems": [{"text": {"text": "parsed"}, "type": 1}]}]}
    )
    rich_objects = json.dumps([{"type": 1, "text_info": {"text": "from-json"}}])
    event = type_validate_python(
        ForumThreadCreateEvent,
        {
            "event_id": "E2",
            "guild_id": "G",
            "channel_id": "C",
            "author_id": "A",
            "thread_info": {
                "thread_id": "T2",
                "title": rich_objects,
                "content": paragraphs,
                "date_time": "2021-12-30T15:17:34+08:00",
            },
        },
    )
    assert event.thread_info.title.rich_objects[0].text_info.text == "from-json"
    assert event.thread_info.content.paragraphs[0].elems[0].text.text == "parsed"


def test_thread_list_api_keeps_plain_title_and_json_content():
    result = type_validate_python(
        GetThreadsListReturn,
        {
            "is_finish": 1,
            "threads": [
                {
                    "guild_id": "75827011639035987",
                    "channel_id": "2324603",
                    "author_id": "144115218680332809",
                    "thread_info": {
                        "thread_id": "B_5910136270030100",
                        "title": "帖子标题1",
                        "content": json.dumps(
                            {
                                "paragraphs": [
                                    {
                                        "elems": [
                                            {
                                                "text": {"text": "正文"},
                                                "type": 1,
                                            }
                                        ],
                                        "props": {},
                                    }
                                ]
                            }
                        ),
                        "date_time": "2022-02-21T12:08:57+08:00",
                    },
                }
            ],
        },
    )

    info = result.threads[0].thread_info
    assert isinstance(info.title, str)
    assert info.title == "帖子标题1"
    assert info.content.paragraphs[0].elems[0].text.text == "正文"


def test_audio_event_without_timestamp_parses():
    event = type_validate_python(
        AudioOrLiveChannelMemberEnterEvent,
        {
            "guild_id": "GUILD",
            "channel_id": "CHANNEL",
            "channel_type": 2,
            "user_id": "USER",
        },
    )
    assert event.timestamp is None


def test_friend_del_keeps_author_union_openid():
    event = type_validate_python(
        FriendDelEvent,
        {
            "openid": "USER",
            "timestamp": 1784570524,
            "author": {"union_openid": "UNION"},
        },
    )
    assert event.author is not None
    assert event.author.union_openid == "UNION"


def test_audio_channel_member_events_are_registered():
    data = {
        "guild_id": "GUILD",
        "channel_id": "CHANNEL",
        "channel_type": 2,
        "user_id": "USER",
        "timestamp": "2026-07-20T21:54:38+08:00",
    }

    enter = type_validate_python(AudioOrLiveChannelMemberEnterEvent, data)
    exit_event = type_validate_python(AudioOrLiveChannelMemberExitEvent, data)

    assert enter.channel_type == 2
    assert enter.get_session_id() == "guild_GUILD_channel_CHANNEL_USER"
    assert exit_event.get_user_id() == "USER"


def test_known_event_name_is_plain_string():
    event = type_validate_python(GroupMessageCreateEvent, _group_message())

    assert type(event.get_event_name()) is str
    assert event.get_event_name() == "GROUP_MESSAGE_CREATE"


def test_message_delete_event_uses_operator_user_id():
    event = type_validate_python(
        MessageDeleteEvent,
        {
            "event_id": "EVENT",
            "message": {
                "id": "MESSAGE",
                "channel_id": "CHANNEL",
                "guild_id": "GUILD",
                "author": {"id": "AUTHOR"},
            },
            "op_user": {"id": "OPERATOR"},
        },
    )

    assert event.get_user_id() == "OPERATOR"
    assert event.get_session_id() == "guild_GUILD_channel_CHANNEL_OPERATOR"


@pytest.mark.parametrize(
    "name",
    [
        "HelloData",
        "HTTPCallbackAck",
        "IdentifyData",
        "ResumeData",
        "WebhookVerifyData",
    ],
)
def test_payload_models_are_exported_from_models_package(name):
    from nonebot.adapters.qq import models as models_module
    from nonebot.adapters.qq.models import payload as payload_models

    assert getattr(models_module, name) is getattr(payload_models, name)


def test_missing_public_exports_are_available():
    import nonebot.adapters.qq as qq
    from nonebot.adapters.qq import event as event_module
    from nonebot.adapters.qq import models as models_module
    from nonebot.adapters.qq.models import guild as guild_models
    from nonebot.adapters.qq.models import qq as qq_models

    assert "UploadPartItem" in qq_models.__all__
    assert models_module.UploadPartItem is qq_models.UploadPartItem
    assert "PlatImage" in guild_models.__all__
    assert models_module.PlatImage is guild_models.PlatImage
    assert "register_event_class" in event_module.__all__
    assert qq.register_event_class is event_module.register_event_class
