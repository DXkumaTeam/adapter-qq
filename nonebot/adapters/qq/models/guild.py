from datetime import datetime, timezone
from enum import IntEnum
import json
import re
from typing import Any, Generic, TypeVar

from nonebot.compat import (
    PYDANTIC_V2,
    field_validator,
    model_fields,
    model_validator,
    type_validate_python,
)
from pydantic import BaseModel

from .common import MessageArk, MessageAttachment, MessageEmbed, MessageReference

if PYDANTIC_V2:
    GenericModel = BaseModel
else:
    from pydantic.generics import GenericModel

T = TypeVar("T")


def _str_if_int(v: Any) -> Any:
    """事件示例里部分 ID 是未加引号的整数，统一转成字符串。"""
    return str(v) if isinstance(v, int) else v


def _plain_rich_text(value: str) -> dict[str, Any]:
    return {"rich_objects": [{"type": 1, "text_info": {"text": value}}]}


def _normalize_rich_text(value: Any) -> Any:
    """把文档里的富文本输入统一成 RichText 字典。

    事件示例可能是 RichObject 列表；API 返回可能是普通字符串或 RichText
    JSON 字符串。只有结构像 RichText/RichObject 的 JSON 才按富文本解析，
    其余 JSON 标量（如 "2024"、"true"、'"quoted"'）和空数组按普通文本处理。
    """
    if isinstance(value, list):
        return {"rich_objects": value}
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return _plain_rich_text(value)
        if isinstance(parsed, dict) and (
            "paragraphs" in parsed or "rich_objects" in parsed
        ):
            return parsed
        if (
            isinstance(parsed, list)
            and parsed
            and all(isinstance(item, dict) and "type" in item for item in parsed)
        ):
            return {"rich_objects": parsed}
        return _plain_rich_text(value)
    return value


def _parse_unix_timestamp(v: Any, *, milliseconds: bool) -> Any:
    """解析文档里的数字时间戳字符串；pydantic v1 不接受 datetime 字段数字字符串"""
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)):
        seconds = float(v)
    elif isinstance(v, str) and re.fullmatch(r"[+-]?\d+(?:\.\d+)?", v.strip()):
        seconds = float(v.strip())
    else:
        return v
    if milliseconds:
        seconds /= 1000
    return datetime.fromtimestamp(seconds, tz=timezone.utc)


# Guild
class Guild(BaseModel):
    id: str
    name: str
    icon: str
    owner_id: str
    owner: bool
    member_count: int
    max_members: int
    description: str
    joined_at: datetime


# User
class User(BaseModel):
    id: str
    username: str | None = None
    avatar: str | None = None
    bot: bool | None = None
    union_openid: str | None = None
    union_user_account: str | None = None
    public_flags: int | None = None
    system: bool | None = None
    share_url: str | None = None
    welcome_msg: str | None = None


# Channel
class ChannelType(IntEnum):
    TEXT = 0  # 文字子频道
    # x = 1    # 保留，不可用
    VOICE = 2  # 语音子频道
    # x = 3    # 保留，不可用
    GROUP = 4  # 子频道分组
    LIVE = 10005  # 直播子频道
    APP = 10006  # 应用子频道
    DISCUSSION = 10007  # 论坛子频道


class ChannelSubType(IntEnum):
    TALK = 0  # 闲聊
    POST = 1  # 公告
    CHEAT = 2  # 攻略
    BLACK = 3  # 开黑


class PrivateType(IntEnum):
    PUBLIC = 0  # 公开频道
    ADMIN = 1  # 管理员和群主可见
    SPECIFIED_USER = 2  # 群主管理员+指定成员，可使用 修改子频道权限接口 指定成员


class SpeakPermission(IntEnum):
    INVALID = 0  # 无效类型
    EVERYONE = 1  # 所有人
    ADMIN = 2  # 群主管理员+指定成员，可使用 修改子频道权限接口 指定成员


class Channel(BaseModel):
    id: str
    guild_id: str
    name: str
    type: ChannelType | int
    sub_type: ChannelSubType | int
    position: int
    parent_id: str | None = None
    owner_id: str | None = None
    private_type: PrivateType | int | None = None
    speak_permission: SpeakPermission | int | None = None
    application_id: str | None = None
    permissions: str | None = None


# Member
class Member(BaseModel):
    user: User | None = None
    nick: str | None = None
    roles: list[str] | None = None
    joined_at: datetime
    deaf: bool | None = None
    mute: bool | None = None
    pending: bool | None = None


class GetRoleMembersReturn(BaseModel):
    data: list[Member]
    next: str


# Role
class Role(BaseModel):
    id: str
    name: str
    color: int
    hoist: bool
    number: int
    member_limit: int


class GetGuildRolesReturn(BaseModel):
    guild_id: str
    roles: list[Role]
    role_num_limit: str

    @field_validator("role_num_limit", mode="before")
    @classmethod
    def normalize_role_num_limit(cls, v: Any):
        return _str_if_int(v)


class PostGuildRoleReturn(BaseModel):
    role_id: str
    role: Role


class PatchGuildRoleReturn(BaseModel):
    guild_id: str
    role_id: str
    role: Role


# Channel Permission
class ChannelPermissions(BaseModel):
    channel_id: str
    user_id: str | None = None
    role_id: str | None = None
    permissions: str


# Message
class Message(BaseModel):
    id: str
    channel_id: str
    guild_id: str
    content: str | None = None
    timestamp: datetime | None = None
    edited_timestamp: datetime | None = None
    mention_everyone: bool | None = None
    author: User
    attachments: list[MessageAttachment] | None = None
    embeds: list[MessageEmbed] | None = None
    mentions: list[User] | None = None
    member: Member | None = None
    ark: MessageArk | None = None
    seq: int | None = None
    """文档标注 2022-08-01 后废弃，保留兼容。"""
    seq_in_channel: str | None = None
    message_reference: MessageReference | None = None
    src_guild_id: str | None = None


# Message Delete Event
class MessageDelete(BaseModel):
    message: Message
    op_user: User


# Message Setting
class MessageSetting(BaseModel):
    disable_create_dm: bool
    disable_push_msg: bool
    channel_ids: list[str]
    channel_push_max_num: int


# DMS
class DMS(BaseModel):
    guild_id: str | None = None
    channel_id: str | None = None
    create_time: datetime | None = None

    @field_validator("create_time", mode="before")
    @classmethod
    def parse_create_time(cls, v: Any) -> Any:
        return _parse_unix_timestamp(v, milliseconds=False)


# Announce
class RecommendChannel(BaseModel):
    channel_id: str | None = None
    introduce: str | None = None


class Announces(BaseModel):
    guild_id: str | None = None
    channel_id: str | None = None
    message_id: str | None = None
    announces_type: int | None = None
    recommend_channels: list[RecommendChannel] | None = None


# Pins
class PinsMessage(BaseModel):
    guild_id: str
    channel_id: str
    message_ids: list[str]


# Schedule（文档 2026-12-23 已标记【已下线】，仅作历史兼容保留）
class RemindType(IntEnum):
    """频道日程提醒类型（文档 2026-12-23 已标记【已下线】，仅作历史兼容保留）。"""

    NO_REMIND = 0
    REMIND_START = 1
    REMIND_5_MIN = 2
    REMIND_15_MIN = 3
    REMIND_30_MIN = 4
    REMIND_60_MIN = 5


class Schedule(BaseModel):
    """频道日程（文档 2026-12-23 已标记【已下线】，仅作历史兼容保留）。"""

    id: str
    name: str
    description: str | None = None
    start_timestamp: datetime
    end_timestamp: datetime
    creator: Member | None = None
    jump_channel_id: str | None = None
    remind_type: RemindType | int | None = None

    @field_validator("start_timestamp", "end_timestamp", mode="before")
    @classmethod
    def parse_timestamp(cls, v: Any):
        # 文档为毫秒时间戳字符串
        return _parse_unix_timestamp(v, milliseconds=True)


# Emoji Reaction
class EmojiType(IntEnum):
    SYSTEM = 1
    CUSTOM = 2


class Emoji(BaseModel):
    id: str
    type: int


class ReactionTargetType(IntEnum):
    MESSAGE = 0
    FEED = 1
    COMMENT = 2
    REPLY = 3


class ReactionTarget(BaseModel):
    id: str
    type: ReactionTargetType | str


class MessageReaction(BaseModel):
    user_id: str
    guild_id: str
    channel_id: str
    target: ReactionTarget
    emoji: Emoji


class GetReactionUsersReturn(BaseModel):
    users: list[User]
    cookie: str
    is_end: bool


class OnlineNumsReturn(BaseModel):
    online_nums: int


# Audio
class AudioStatus(IntEnum):
    START = 0
    PAUSE = 1
    RESUME = 2
    STOP = 3


class AudioControl(BaseModel):
    audio_url: str | None = None
    text: str | None = None
    status: AudioStatus | int


class AudioAction(BaseModel):
    guild_id: str
    channel_id: str
    audio_url: str | None = None
    text: str | None = None


# Forum
class ElemType(IntEnum):
    UNSUPPORTED = 0
    TEXT = 1
    IMAGE = 2
    VIDEO = 3
    URL = 4


class TextProps(BaseModel):
    font_bold: bool | None = None
    italic: bool | None = None
    underline: bool | None = None


class TextElem(BaseModel):
    text: str
    props: TextProps | None = None


class PlatImage(BaseModel):
    url: str | None = None
    width: int | None = None
    height: int | None = None
    image_id: str | None = None


class ImageElem(BaseModel):
    plat_image: PlatImage | None = None
    third_url: str | None = None
    width_percent: float | None = None


class VideoElem(BaseModel):
    third_url: str


class URLElem(BaseModel):
    url: str
    desc: str | None = None


class Elem(BaseModel):
    type: ElemType
    text: TextElem | None = None
    image: ImageElem | None = None
    video: VideoElem | None = None
    url: URLElem | None = None

    @model_validator(mode="before")
    @classmethod
    def infer_type(cls, values: dict):
        if values.get("type") is not None:
            return values

        if values.get("text") is not None:
            values["type"] = ElemType.TEXT
        elif values.get("image") is not None:
            values["type"] = ElemType.IMAGE
        elif values.get("video") is not None:
            values["type"] = ElemType.VIDEO
        elif values.get("url") is not None:
            values["type"] = ElemType.URL
        else:
            # Unsupported element type
            values["type"] = ElemType.UNSUPPORTED

        return values


class Alignment(IntEnum):
    LEFT = 0
    MIDDLE = 1
    RIGHT = 2


class ParagraphProps(BaseModel):
    alignment: Alignment | None = None


class Paragraph(BaseModel):
    elems: list[Elem]
    props: ParagraphProps | None = None


class RichTextInfo(BaseModel):
    text: str | None = None


class RichAtInfo(BaseModel):
    type: int | None = None
    user_info: dict[str, Any] | None = None
    role_info: dict[str, Any] | None = None
    guild_info: dict[str, Any] | None = None


class RichURLInfo(BaseModel):
    url: str
    display_text: str | None = None


class RichEmojiInfo(BaseModel):
    id: str | int | None = None
    type: str | int | None = None
    name: str | None = None
    url: str | None = None


class RichChannelInfo(BaseModel):
    channel_id: str | int
    channel_name: str | None = None


class RichObject(BaseModel):
    """论坛事件示例里的富文本元素（与 RichText.paragraphs 并存）。"""

    type: int
    text_info: RichTextInfo | None = None
    at_info: RichAtInfo | None = None
    url_info: RichURLInfo | None = None
    emoji_info: RichEmojiInfo | None = None
    channel_info: RichChannelInfo | None = None


class RichText(BaseModel):
    paragraphs: list[Paragraph] | None = None
    rich_objects: list[RichObject] | None = None

    @model_validator(mode="before")
    @classmethod
    def normalize(cls, value: Any):
        return _normalize_rich_text(value)


class ThreadObjectInfo(BaseModel):
    thread_id: str
    content: RichText
    date_time: datetime

    @field_validator("thread_id", mode="before")
    @classmethod
    def coerce_thread_id(cls, v: Any):
        return _str_if_int(v)

    @field_validator("content", mode="before")
    @classmethod
    def parse_content(cls, v):
        if isinstance(v, (str, list)):
            # 先转成 dict，pydantic v1 的 parse_obj_as(BaseModel, ...) 不接受 list/str
            return type_validate_python(RichText, _normalize_rich_text(v))
        return v


_T_Title = TypeVar("_T_Title", str, RichText)


class ThreadInfo(ThreadObjectInfo, GenericModel, Generic[_T_Title]):
    # 事件推送拿到的title可能是RichText JSON字符串或 RichObject 列表，
    # API 调用返回的 title 是普通文本
    title: _T_Title

    @field_validator("title", mode="before")
    @classmethod
    def parse_title(cls, v):
        if PYDANTIC_V2:
            title_is_rich_text = (
                next(f for f in model_fields(cls) if f.name == "title").annotation
                is RichText
            )
        else:
            # pydantic v1 泛型字段的 annotation 是 DeferredType，实际类型在 outer_type_
            title_is_rich_text = cls.__fields__["title"].outer_type_ is RichText
        if title_is_rich_text:
            if isinstance(v, (str, list)):
                v = _normalize_rich_text(v)
            return type_validate_python(RichText, v)
        return v


class ForumSourceInfo(BaseModel):
    guild_id: str
    channel_id: str
    author_id: str

    @field_validator("guild_id", "channel_id", "author_id", mode="before")
    @classmethod
    def coerce_ids(cls, v: Any):
        return _str_if_int(v)


class Thread(ForumSourceInfo, GenericModel, Generic[_T_Title]):
    thread_info: ThreadInfo[_T_Title]


class PostInfo(ThreadObjectInfo):
    post_id: str

    @field_validator("post_id", mode="before")
    @classmethod
    def coerce_post_id(cls, v: Any):
        return _str_if_int(v)


class Post(ForumSourceInfo):
    post_info: PostInfo


class ReplyInfo(ThreadObjectInfo):
    post_id: str
    reply_id: str

    @field_validator("post_id", "reply_id", mode="before")
    @classmethod
    def coerce_ids(cls, v: Any):
        return _str_if_int(v)


class Reply(ForumSourceInfo):
    reply_info: ReplyInfo


class ForumAuditType(IntEnum):
    THREAD = 1
    POST = 2
    REPLY = 3


class ForumAuditResult(ForumSourceInfo):
    thread_id: str
    post_id: str
    reply_id: str
    type: ForumAuditType
    result: int | None = None
    err_msg: str | None = None

    @field_validator("thread_id", "post_id", "reply_id", mode="before")
    @classmethod
    def coerce_ids(cls, v: Any):
        return _str_if_int(v)


class GetThreadsListReturn(BaseModel):
    threads: list[Thread[str]]
    is_finish: bool


class GetThreadReturn(BaseModel):
    thread: Thread[str]


class PutThreadReturn(BaseModel):
    task_id: str
    create_time: datetime

    @field_validator("create_time", mode="before")
    @classmethod
    def parse_create_time(cls, v: Any):
        # 文档为秒时间戳字符串
        return _parse_unix_timestamp(v, milliseconds=False)


# API Permission
class APIPermission(BaseModel):
    path: str
    method: str
    desc: str | None = None
    auth_status: int


class APIPermissionDemandIdentify(BaseModel):
    path: str | None = None
    method: str | None = None


class APIPermissionDemand(BaseModel):
    guild_id: str
    channel_id: str
    api_identify: APIPermissionDemandIdentify
    title: str
    desc: str


class GetGuildAPIPermissionReturn(BaseModel):
    apis: list[APIPermission]


# WebSocket
class UrlGetReturn(BaseModel):
    url: str


class SessionStartLimit(BaseModel):
    total: int
    remaining: int
    reset_after: int
    max_concurrency: int


class ShardUrlGetReturn(BaseModel):
    url: str
    shards: int
    session_start_limit: SessionStartLimit


__all__ = [
    "DMS",
    "APIPermission",
    "APIPermissionDemand",
    "APIPermissionDemandIdentify",
    "Alignment",
    "Announces",
    "AudioAction",
    "AudioControl",
    "AudioStatus",
    "Channel",
    "ChannelPermissions",
    "ChannelSubType",
    "ChannelType",
    "Elem",
    "ElemType",
    "Emoji",
    "EmojiType",
    "ForumAuditResult",
    "ForumAuditType",
    "ForumSourceInfo",
    "GetGuildAPIPermissionReturn",
    "GetGuildRolesReturn",
    "GetReactionUsersReturn",
    "GetRoleMembersReturn",
    "GetThreadReturn",
    "GetThreadsListReturn",
    "Guild",
    "ImageElem",
    "Member",
    "Message",
    "MessageDelete",
    "MessageReaction",
    "MessageSetting",
    "OnlineNumsReturn",
    "Paragraph",
    "ParagraphProps",
    "PatchGuildRoleReturn",
    "PinsMessage",
    "PlatImage",
    "Post",
    "PostGuildRoleReturn",
    "PostInfo",
    "PrivateType",
    "PutThreadReturn",
    "ReactionTarget",
    "ReactionTargetType",
    "RecommendChannel",
    "RemindType",
    "Reply",
    "ReplyInfo",
    "RichAtInfo",
    "RichChannelInfo",
    "RichEmojiInfo",
    "RichObject",
    "RichText",
    "RichTextInfo",
    "RichURLInfo",
    "Role",
    "Schedule",
    "SessionStartLimit",
    "ShardUrlGetReturn",
    "SpeakPermission",
    "TextElem",
    "TextProps",
    "Thread",
    "ThreadInfo",
    "ThreadObjectInfo",
    "URLElem",
    "UrlGetReturn",
    "User",
    "VideoElem",
]
