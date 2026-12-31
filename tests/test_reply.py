import json
from pathlib import Path
from types import SimpleNamespace

from nonebot.compat import model_dump
import pytest

from nonebot.adapters.qq import Adapter
from nonebot.adapters.qq.bot import _check_reply
from nonebot.adapters.qq.event import GroupMessageCreateEvent
from nonebot.adapters.qq.models import Dispatch, QQReplyMessage


def create_event(
    *,
    content: str | None = None,
    mention_id: str = "REPLIED_USER",
    mention_user_id: str | None = None,
    mention_is_you: bool = False,
    mention_is_bot: bool = False,
    ref_msg_idx: str | None = "REFIDX_REPLY=",
    reply_author: dict | None = None,
) -> GroupMessageCreateEvent:
    with Path(__file__).with_name("events.json").open(encoding="utf-8") as file:
        payload_data = json.load(file)

    data = payload_data["d"]
    data["content"] = (
        f' <qqbot-at-user id="{mention_id}" /> zssm' if content is None else content
    )
    data["mentions"][0]["id"] = mention_user_id or mention_id
    data["mentions"][0]["member_openid"] = mention_id
    data["mentions"][0]["is_you"] = mention_is_you
    data["mentions"][0]["bot"] = mention_is_bot
    ext = ["msg_idx=REFIDX_CURRENT=", "auth_token=test"]
    if ref_msg_idx:
        ext.insert(0, f"ref_msg_idx={ref_msg_idx}")
    data["message_scene"]["ext"] = ext
    reply = data["msg_elements"][0]
    if reply_author is not None:
        reply["author"] = reply_author
    event = Adapter.payload_to_event(
        Dispatch(
            opcode=payload_data["op"],
            data=data,
            type=payload_data["t"],
            id=payload_data["id"],
        )
    )
    assert isinstance(event, GroupMessageCreateEvent)
    return event


@pytest.mark.asyncio
async def test_group_reply_removes_automatic_mention():
    event = create_event()
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT", username="bot"))

    await _check_reply(bot, event)

    assert event.reply is not None
    assert event.reply.content == "都登不上"
    assert [(segment.type, segment.data) for segment in event.get_message()] == [
        ("text", {"text": "zssm"}),
        ("text", {"text": "\n"}),
        ("text", {"text": "都登不上"}),
    ]


@pytest.mark.asyncio
async def test_group_reply_with_unindexed_summary():
    event = create_event(content="zssm")
    scene = event.message_scene
    assert scene is not None
    scene_before = model_dump(scene)
    ext_before = list(scene.ext)
    event.msg_elements = [QQReplyMessage(content="嵌套引用摘要")]
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT", username="bot"))

    await _check_reply(bot, event)

    assert event.reply is not None
    assert event.reply.content == "嵌套引用摘要"
    assert event.reply.msg_idx == "REFIDX_REPLY="
    assert event.msg_elements[0].msg_idx is None
    assert event.message_scene is scene
    assert scene.ext == ext_before
    assert model_dump(scene) == scene_before


def test_message_scene_indices():
    event = create_event()
    scene = event.message_scene
    assert scene is not None
    assert scene.msg_idx == "REFIDX_CURRENT="
    assert scene.ref_msg_idx == "REFIDX_REPLY="
    assert event.scene_msg_idx == "REFIDX_CURRENT="
    assert event.scene_ref_msg_idx == "REFIDX_REPLY="

    event.message_scene = None
    assert event.scene_msg_idx is None
    assert event.scene_ref_msg_idx is None


@pytest.mark.asyncio
async def test_group_reply_with_unindexed_summary_for_tmp_reference():
    # 文档示例 3：ref_msg_idx 为 TMP_，msg_elements 元素不带 msg_idx
    event = create_event(ref_msg_idx="TMP_xxxxxxxx")
    assert event.msg_elements is not None
    event.msg_elements[0].msg_idx = None
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT", username="bot"))

    await _check_reply(bot, event)

    assert event.reply is not None
    assert event.reply.content == "都登不上"
    assert event.reply.msg_idx == "TMP_xxxxxxxx"
    assert event.msg_elements[0].msg_idx is None


@pytest.mark.asyncio
async def test_group_reply_treats_empty_summary_msg_idx_as_missing():
    event = create_event()
    assert event.msg_elements is not None
    event.msg_elements[0].msg_idx = ""
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT", username="bot"))

    await _check_reply(bot, event)

    assert event.reply is not None
    assert event.reply.content == "都登不上"
    assert event.reply.msg_idx == "REFIDX_REPLY="
    assert event.msg_elements[0].msg_idx == ""


@pytest.mark.asyncio
async def test_group_reply_matches_indexed_element_among_multiple():
    event = create_event()
    elements = [
        QQReplyMessage(content="other", msg_idx="REFIDX_OTHER="),
        QQReplyMessage(content="target", msg_idx="REFIDX_REPLY="),
    ]
    event.msg_elements = elements
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT", username="bot"))

    await _check_reply(bot, event)

    assert event.reply is elements[1]


@pytest.mark.asyncio
async def test_group_reply_ignores_multiple_unindexed_elements():
    event = create_event(content="zssm")
    event.msg_elements = [
        QQReplyMessage(content="first"),
        QQReplyMessage(content="second"),
    ]
    original_message = event.get_message().copy()
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT", username="bot"))

    await _check_reply(bot, event)

    assert event.reply is None
    assert event.get_message() == original_message


@pytest.mark.asyncio
async def test_group_reply_requires_matching_reference_index():
    event = create_event(ref_msg_idx="REFIDX_OTHER=")
    original_message = event.get_message().copy()
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT", username="bot"))

    await _check_reply(bot, event)

    assert event.reply is None
    assert event.get_message() == original_message


@pytest.mark.asyncio
async def test_group_reply_preserves_mismatched_leading_mention():
    event = create_event(
        reply_author={
            "id": "ACTUAL_AUTHOR",
            "member_openid": "ACTUAL_AUTHOR",
            "username": "actual author",
            "bot": False,
        }
    )
    original_message = event.get_message().copy()
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT", username="bot"))

    await _check_reply(bot, event)

    assert event.reply is not None
    assert event.get_message() == original_message


@pytest.mark.asyncio
async def test_group_reply_to_bot_remains_to_me():
    event = create_event(mention_id="BOT", mention_is_you=True)
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT", username="bot"))

    await _check_reply(bot, event)

    assert event.to_me is True
    assert event.get_message().extract_plain_text() == "zssm\n都登不上"


@pytest.mark.asyncio
async def test_group_reply_matches_mention_by_member_openid():
    event = create_event(
        mention_id="MEMBER_OPENID",
        mention_user_id="USER_ID",
        mention_is_bot=True,
    )
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT", username="bot"))

    await _check_reply(bot, event)

    assert event.to_me is False
    assert event.get_message().extract_plain_text() == "zssm\n都登不上"


@pytest.mark.asyncio
async def test_group_reply_to_other_bot_is_not_to_me():
    event = create_event(
        mention_id="OTHER_BOT_MEMBER",
        mention_user_id="OTHER_BOT_ID",
        mention_is_bot=True,
        mention_is_you=False,
    )
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT", username="bot"))

    await _check_reply(bot, event)

    assert event.to_me is False
    assert event.get_message().extract_plain_text() == "zssm\n都登不上"


@pytest.mark.asyncio
async def test_group_reply_matches_author_id_via_mention_member_openid():
    event = create_event(
        mention_id="MEMBER_OPENID",
        mention_user_id="AUTHOR_ID",
        mention_is_you=True,
        reply_author={"id": "AUTHOR_ID", "username": "author", "bot": False},
    )
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT", username="bot"))

    await _check_reply(bot, event)

    assert event.to_me is True
    assert event.get_message().extract_plain_text() == "zssm\n都登不上"


@pytest.mark.asyncio
async def test_group_message_without_reference_is_not_a_reply():
    event = create_event(ref_msg_idx=None)
    original_message = event.get_message().copy()
    bot = SimpleNamespace(self_info=SimpleNamespace(id="BOT", username="bot"))

    await _check_reply(bot, event)

    assert event.reply is None
    assert event.get_message() == original_message
