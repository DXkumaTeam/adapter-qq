from nonebot.compat import model_dump, type_validate_python
import pytest

from nonebot.adapters.qq.models import (
    Action,
    Button,
    InlineKeyboard,
    InlineKeyboardRow,
    MessageArk,
    MessageArkKv,
    MessageKeyboard,
    Modal,
    PostC2CMessagesReturn,
    PostGroupMessagesReturn,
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
                                data="callback",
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
                                "data": "callback",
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
    from nonebot.adapters.qq.models import Modal, RenderData

    with pytest.raises(ValueError, match="10"):
        RenderData(label="一" * 11)
    with pytest.raises(ValueError, match="40"):
        Modal(content="一" * 41)
    with pytest.raises(ValueError, match="4"):
        Modal(confirm_text="一二三四五")


def test_action_data_required_for_callback_and_command():
    from nonebot.adapters.qq.models import Action

    with pytest.raises(ValueError, match="必填"):
        Action(type=1)
    with pytest.raises(ValueError, match="必填"):
        Action(type=2)

    assert Action(type=0).data is None
    assert Action(type=1, data="callback").data == "callback"
