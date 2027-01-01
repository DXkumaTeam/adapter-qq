from nonebot.compat import model_dump, type_validate_python
import pytest

from nonebot.adapters.qq.models import (
    DMS,
    Action,
    Button,
    ButtonInteraction,
    ButtonInteractionContent,
    ButtonInteractionData,
    GetGuildRolesReturn,
    InlineKeyboard,
    InlineKeyboardRow,
    Member,
    MessageArk,
    MessageArkKv,
    MessageEmbed,
    MessageKeyboard,
    Modal,
    Permission,
    PostC2CMessagesReturn,
    PostGroupMessagesReturn,
    PutThreadReturn,
    RenderData,
    Schedule,
    User,
)


def test_keyboard_button_modal_serialization():
    keyboard = MessageKeyboard(
        content=InlineKeyboard(
            rows=[
                InlineKeyboardRow(
                    buttons=[
                        Button(
                            id="button-id",
                            group_id="group-id",
                            action=Action(
                                type=1,
                                permission=Permission(type=2),
                                data="callback",
                                unsupport_tips="兼容文本",
                                modal=Modal(
                                    content="确认执行",
                                    confirm_text="确认",
                                    cancel_text="取消",
                                ),
                            ),
                        )
                    ]
                )
            ]
        )
    )

    assert model_dump(keyboard, exclude_none=True) == {
        "content": {
            "rows": [
                {
                    "buttons": [
                        {
                            "id": "button-id",
                            "group_id": "group-id",
                            "action": {
                                "type": 1,
                                "permission": {"type": 2},
                                "data": "callback",
                                "unsupport_tips": "兼容文本",
                                "modal": {
                                    "content": "确认执行",
                                    "confirm_text": "确认",
                                    "cancel_text": "取消",
                                },
                            },
                        }
                    ]
                }
            ]
        }
    }


def test_post_messages_return_ext_info():
    data = {
        "id": "ROBOT1.0_MESSAGE",
        "timestamp": "2026-11-03T12:43:27+08:00",
        "ext_info": {"ref_idx": "REFIDX_SENT=="},
    }

    for model in (PostGroupMessagesReturn, PostC2CMessagesReturn):
        result = type_validate_python(model, data)
        assert result.ext_info is not None
        assert result.ext_info.ref_idx == "REFIDX_SENT=="

        legacy = type_validate_python(model, {"id": "ROBOT1.0_MESSAGE"})
        assert legacy.ext_info is None


def test_ark_requires_template_and_kv():
    with pytest.raises(ValueError, match=r"(?i)required"):
        MessageArk(template_id=1)  # type: ignore[call-arg]

    ark = MessageArk(template_id=23, kv=[MessageArkKv(key="#title#", value="标题")])
    assert ark.kv[0].value == "标题"


def test_ark_kv_requires_value_or_obj():
    with pytest.raises(ValueError, match="缺少 value 或 obj"):
        MessageArk(template_id=23, kv=[MessageArkKv(key="#list#")])


def test_button_label_and_modal_limits():
    with pytest.raises(ValueError, match="10"):
        RenderData(label="一" * 11, visited_label="v")
    with pytest.raises(ValueError, match="style"):
        RenderData(label="v", style=2)
    assert RenderData(label="v", visited_label="一" * 11).visited_label == "一" * 11
    for style in (0, 1, 3, 4):
        assert RenderData(label="v", style=style).style == style
    with pytest.raises(ValueError, match="40"):
        Modal(content="一" * 41)
    with pytest.raises(ValueError, match="4"):
        Modal(confirm_text="一二三四五")


def test_button_interaction_version_defaults_to_one():
    resolved = ButtonInteractionContent()
    data = ButtonInteractionData(resolved=resolved)
    interaction = ButtonInteraction(
        id="INTERACTION",
        type=11,
        timestamp="2026-08-05T12:51:27+08:00",
        scene="c2c",
        application_id="APP",
        data=data,
    )
    assert interaction.version == 1

    explicit = ButtonInteraction(
        id="INTERACTION",
        type=11,
        version=2,
        timestamp="2026-08-05T12:51:27+08:00",
        scene="c2c",
        application_id="APP",
        data=data,
    )
    assert explicit.version == 2


def test_button_requires_documented_fields():
    with pytest.raises(ValueError, match=r"(?i)required"):
        RenderData()  # type: ignore[call-arg]
    with pytest.raises(ValueError, match=r"(?i)required"):
        Action(type=0)  # type: ignore[call-arg]
    with pytest.raises(ValueError, match="0-3"):
        Permission(type=4)
    with pytest.raises(ValueError, match="0/1/2"):
        Action(type=3, permission=Permission(type=0), unsupport_tips="x")


def test_keyboard_accepts_send_doc_example_without_optional_fields():
    keyboard = type_validate_python(
        MessageKeyboard,
        {
            "content": {
                "rows": [
                    {
                        "buttons": [
                            {
                                "id": "btn_signin",
                                "render_data": {"label": "签到", "style": 1},
                                "action": {
                                    "type": 2,
                                    "permission": {"type": 2},
                                    "data": "/签到",
                                    "enter": True,
                                },
                            }
                        ]
                    }
                ]
            }
        },
    )

    button = keyboard.content.rows[0].buttons[0]
    assert button.render_data.visited_label is None
    assert button.action.unsupport_tips is None


def test_modal_content_must_not_contain_url():
    with pytest.raises(ValueError, match="URL"):
        Modal(content="详见 https://example.com")
    assert Modal(content="确认执行").content == "确认执行"


def test_embed_prompt_is_optional():
    assert MessageEmbed().prompt is None


def test_action_data_required_for_callback_and_command():
    with pytest.raises(ValueError, match="必填"):
        Action(type=1, permission=Permission(type=2), unsupport_tips="x")
    with pytest.raises(ValueError, match="必填"):
        Action(type=2, permission=Permission(type=2), unsupport_tips="x")

    assert (
        Action(type=0, permission=Permission(type=2), unsupport_tips="x").data is None
    )
    assert (
        Action(
            type=1,
            permission=Permission(type=2),
            data="callback",
            unsupport_tips="x",
        ).data
        == "callback"
    )


def test_user_and_member_keep_documented_fields():
    user = type_validate_python(
        User,
        {
            "id": "5777414462219517083",
            "username": "阳光小助手",
            "avatar": "https://example.com/a.png",
            "bot": True,
            "union_openid": "UNION",
            "union_user_account": "",
            "public_flags": 0,
            "system": False,
            "share_url": "https://example.com/share",
            "welcome_msg": "欢迎加入我们的群聊",
        },
    )
    assert user.public_flags == 0
    assert user.system is False
    assert user.share_url == "https://example.com/share"
    assert user.welcome_msg == "欢迎加入我们的群聊"

    member = type_validate_python(
        Member,
        {
            "user": {"id": "U", "public_flags": 0, "system": False},
            "nick": "",
            "roles": ["1"],
            "joined_at": "2021-12-09T15:53:41+08:00",
            "deaf": False,
            "mute": False,
            "pending": False,
        },
    )
    assert member.deaf is False
    assert member.mute is False
    assert member.pending is False
    assert member.user is not None
    assert member.user.public_flags == 0


def test_schedule_and_thread_timestamps_accept_numeric_strings():
    schedule = type_validate_python(
        Schedule,
        {
            "id": "1",
            "name": "日程",
            "start_timestamp": "1642076400000",
            "end_timestamp": "1642076400123",
        },
    )
    assert schedule.start_timestamp.timestamp() == pytest.approx(1642076400.0)
    assert schedule.end_timestamp.timestamp() == pytest.approx(1642076400.123)

    thread = type_validate_python(
        PutThreadReturn, {"task_id": "TASK", "create_time": "1645503180"}
    )
    assert thread.create_time.timestamp() == pytest.approx(1645503180.0)


def test_dms_create_time_accepts_numeric_string():
    dms = type_validate_python(
        DMS,
        {
            "guild_id": "GUILD",
            "channel_id": "CHANNEL",
            "create_time": "1642545606",
        },
    )
    assert dms.create_time.timestamp() == pytest.approx(1642545606.0)


def test_guild_roles_return_keeps_role_num_limit_string():
    result = type_validate_python(
        GetGuildRolesReturn,
        {"guild_id": "GUILD", "roles": [], "role_num_limit": "30"},
    )
    assert result.role_num_limit == "30"

    numeric = type_validate_python(
        GetGuildRolesReturn,
        {"guild_id": "GUILD", "roles": [], "role_num_limit": 30},
    )
    assert numeric.role_num_limit == "30"
