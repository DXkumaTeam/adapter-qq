from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING, TypeVar, cast
from typing_extensions import override

from nonebot.compat import model_dump
from nonebot.utils import escape_tag

from nonebot.adapters import Event as BaseEvent

from .message import Message
from .models import (
    AudioAction,
    AutoApproved,
    BotPermissionChangeItem,
    BotPermissionItem,
    ButtonInteraction,
    Channel,
    ForumAuditResult,
    ForumSourceInfo,
    FriendAddAuthor,
    FriendAuthor,
    GroupMemberAuthor,
    GroupMemberRole,
    GroupRecvMsgSetting,
    Guild,
    JoinRequest,
    Member,
    MessageAudited,
    MessageDelete,
    MessageReaction,
    Post,
    QQMessage,
    QQReplyMessage,
    Reply,
    RichText,
    SubscribeMsgTemplateResult,
    Thread,
    User,
)
from .models import Message as GuildMessage

E = TypeVar("E", bound="Event")


class EventType(str, Enum):
    # Init Event
    READY = "READY"
    RESUMED = "RESUMED"

    # GUILDS
    GUILD_CREATE = "GUILD_CREATE"
    GUILD_UPDATE = "GUILD_UPDATE"
    GUILD_DELETE = "GUILD_DELETE"
    CHANNEL_CREATE = "CHANNEL_CREATE"
    CHANNEL_UPDATE = "CHANNEL_UPDATE"
    CHANNEL_DELETE = "CHANNEL_DELETE"

    # GUILD_MEMBERS
    GUILD_MEMBER_ADD = "GUILD_MEMBER_ADD"
    GUILD_MEMBER_UPDATE = "GUILD_MEMBER_UPDATE"
    GUILD_MEMBER_REMOVE = "GUILD_MEMBER_REMOVE"

    # GUILD_MESSAGES
    MESSAGE_CREATE = "MESSAGE_CREATE"
    MESSAGE_DELETE = "MESSAGE_DELETE"

    # GUILD_MESSAGE_REACTIONS
    MESSAGE_REACTION_ADD = "MESSAGE_REACTION_ADD"
    MESSAGE_REACTION_REMOVE = "MESSAGE_REACTION_REMOVE"

    # DIRECT_MESSAGE
    DIRECT_MESSAGE_CREATE = "DIRECT_MESSAGE_CREATE"
    DIRECT_MESSAGE_DELETE = "DIRECT_MESSAGE_DELETE"

    # OPEN_FORUMS_EVENT
    OPEN_FORUM_THREAD_CREATE = "OPEN_FORUM_THREAD_CREATE"
    OPEN_FORUM_THREAD_UPDATE = "OPEN_FORUM_THREAD_UPDATE"
    OPEN_FORUM_THREAD_DELETE = "OPEN_FORUM_THREAD_DELETE"
    OPEN_FORUM_POST_CREATE = "OPEN_FORUM_POST_CREATE"
    OPEN_FORUM_POST_DELETE = "OPEN_FORUM_POST_DELETE"
    OPEN_FORUM_REPLY_CREATE = "OPEN_FORUM_REPLY_CREATE"
    OPEN_FORUM_REPLY_DELETE = "OPEN_FORUM_REPLY_DELETE"

    # AUDIO_OR_LIVE_CHANNEL_MEMBER
    AUDIO_OR_LIVE_CHANNEL_MEMBER_ENTER = "AUDIO_OR_LIVE_CHANNEL_MEMBER_ENTER"
    AUDIO_OR_LIVE_CHANNEL_MEMBER_EXIT = "AUDIO_OR_LIVE_CHANNEL_MEMBER_EXIT"

    # C2C_GROUP_AT_MESSAGES
    C2C_MESSAGE_CREATE = "C2C_MESSAGE_CREATE"
    GROUP_AT_MESSAGE_CREATE = "GROUP_AT_MESSAGE_CREATE"

    # C2C_GROUP_MESSAGE
    GROUP_MESSAGE_CREATE = "GROUP_MESSAGE_CREATE"

    # INTERACTION
    INTERACTION_CREATE = "INTERACTION_CREATE"

    # MESSAGE_AUDIT
    MESSAGE_AUDIT_PASS = "MESSAGE_AUDIT_PASS"
    MESSAGE_AUDIT_REJECT = "MESSAGE_AUDIT_REJECT"

    # FORUM_EVENT
    FORUM_THREAD_CREATE = "FORUM_THREAD_CREATE"
    FORUM_THREAD_UPDATE = "FORUM_THREAD_UPDATE"
    FORUM_THREAD_DELETE = "FORUM_THREAD_DELETE"
    FORUM_POST_CREATE = "FORUM_POST_CREATE"
    FORUM_POST_DELETE = "FORUM_POST_DELETE"
    FORUM_REPLY_CREATE = "FORUM_REPLY_CREATE"
    FORUM_REPLY_DELETE = "FORUM_REPLY_DELETE"
    FORUM_PUBLISH_AUDIT_RESULT = "FORUM_PUBLISH_AUDIT_RESULT"

    # AUDIO_ACTION
    AUDIO_START = "AUDIO_START"
    AUDIO_FINISH = "AUDIO_FINISH"
    AUDIO_ON_MIC = "AUDIO_ON_MIC"
    AUDIO_OFF_MIC = "AUDIO_OFF_MIC"

    # AT_MESSAGES
    AT_MESSAGE_CREATE = "AT_MESSAGE_CREATE"
    PUBLIC_MESSAGE_DELETE = "PUBLIC_MESSAGE_DELETE"

    # FRIEND_ROBOT_EVENT
    FRIEND_ADD = "FRIEND_ADD"
    FRIEND_DEL = "FRIEND_DEL"
    C2C_MSG_REJECT = "C2C_MSG_REJECT"
    C2C_MSG_RECEIVE = "C2C_MSG_RECEIVE"

    # GROUP_ROBOT_EVENT
    GROUP_ADD_ROBOT = "GROUP_ADD_ROBOT"
    GROUP_DEL_ROBOT = "GROUP_DEL_ROBOT"
    GROUP_MSG_REJECT = "GROUP_MSG_REJECT"
    GROUP_MSG_RECEIVE = "GROUP_MSG_RECEIVE"

    # GROUP_MEMBER_EVENT
    GROUP_MEMBER_ADD = "GROUP_MEMBER_ADD"
    GROUP_MEMBER_REMOVE = "GROUP_MEMBER_REMOVE"
    GROUP_MEMBER_ROLE_CHANGE = "GROUP_MEMBER_ROLE_CHANGE"

    GROUP_JOIN_REQUEST = "GROUP_JOIN_REQUEST"
    GROUP_BOT_PERMISSION_CHANGE = "GROUP_BOT_PERMISSION_CHANGE"
    GROUP_BOT_PROACTIVE_MSG_CHANGE = "GROUP_BOT_PROACTIVE_MSG_CHANGE"
    GROUP_BOT_RECV_SCOPE_CHANGE = "GROUP_BOT_RECV_SCOPE_CHANGE"

    # SUBSCRIBE_MESSAGE
    SUBSCRIBE_MESSAGE_STATUS = "SUBSCRIBE_MESSAGE_STATUS"


class Event(BaseEvent):
    __type__: EventType

    # event id from payload id
    event_id: str | None = None

    @override
    def get_event_name(self) -> str:
        return self.__type__

    @override
    def get_event_description(self) -> str:
        return escape_tag(str(model_dump(self)))

    @override
    def get_message(self) -> Message:
        raise ValueError("Event has no message!")

    @override
    def get_user_id(self) -> str:
        raise ValueError("Event has no context!")

    @override
    def get_session_id(self) -> str:
        raise ValueError("Event has no context!")

    @override
    def is_tome(self) -> bool:
        return False


EVENT_CLASSES: dict[str, type[Event]] = {}


def register_event_class(event_class: type[E]) -> type[E]:
    EVENT_CLASSES[event_class.__type__.value] = event_class
    return event_class


# Meta Event
class MetaEvent(Event):
    @override
    def get_type(self) -> str:
        return "meta_event"


@register_event_class
class ReadyEvent(MetaEvent):
    __type__ = EventType.READY
    version: int
    session_id: str
    user: User
    shard: tuple[int, int]


@register_event_class
class ResumedEvent(MetaEvent):
    __type__ = EventType.RESUMED


# Notice Event
class NoticeEvent(Event):
    @override
    def get_type(self) -> str:
        return "notice"


# Guild Event
class GuildEvent(NoticeEvent, Guild):
    # GUILD_CREATE/UPDATE/DELETE 事件体不带 owner；DELETE 示例还省略
    # joined_at/op_user_id，均按可选处理，避免整个事件解析失败。
    owner: bool | None = None
    joined_at: datetime | None = None
    op_user_id: str | None = None


@register_event_class
class GuildCreateEvent(GuildEvent):
    __type__ = EventType.GUILD_CREATE


@register_event_class
class GuildUpdateEvent(GuildEvent):
    __type__ = EventType.GUILD_UPDATE


@register_event_class
class GuildDeleteEvent(GuildEvent):
    __type__ = EventType.GUILD_DELETE


# Channel Event
class ChannelEvent(NoticeEvent, Channel):
    # 文档示例不带 op_user_id，按可选处理避免事件整体解析失败
    op_user_id: str | None = None


@register_event_class
class ChannelCreateEvent(ChannelEvent):
    __type__ = EventType.CHANNEL_CREATE


@register_event_class
class ChannelUpdateEvent(ChannelEvent):
    __type__ = EventType.CHANNEL_UPDATE


@register_event_class
class ChannelDeleteEvent(ChannelEvent):
    __type__ = EventType.CHANNEL_DELETE


# Audio/Live Channel Member Event
class AudioOrLiveChannelMemberEvent(NoticeEvent):
    guild_id: str
    channel_id: str
    channel_type: int | None = None
    """2-音视频子频道 5-直播子频道"""
    user_id: str
    op_user_id: str | None = None
    # 文档示例不含 timestamp，按可选处理
    timestamp: datetime | None = None

    @override
    def get_user_id(self) -> str:
        return self.user_id

    @override
    def get_session_id(self) -> str:
        return f"guild_{self.guild_id}_channel_{self.channel_id}_{self.user_id}"


@register_event_class
class AudioOrLiveChannelMemberEnterEvent(AudioOrLiveChannelMemberEvent):
    __type__ = EventType.AUDIO_OR_LIVE_CHANNEL_MEMBER_ENTER


@register_event_class
class AudioOrLiveChannelMemberExitEvent(AudioOrLiveChannelMemberEvent):
    __type__ = EventType.AUDIO_OR_LIVE_CHANNEL_MEMBER_EXIT


# Guild Member Event
class GuildMemberEvent(NoticeEvent, Member):
    guild_id: str
    op_user_id: str
    # 事件体没有 channel_id；载荷若带了就记下来，便于 send() 被动回复
    channel_id: str | None = None

    @override
    def get_user_id(self) -> str:
        return self.user.id  # type: ignore

    @override
    def get_event_description(self) -> str:
        return escape_tag(
            f"Notice {getattr(self.user, 'username', None)}"
            f"@[Guild:{self.guild_id}] Roles:{self.roles}"
        )

    @override
    def get_session_id(self) -> str:
        return f"guild_{self.guild_id}_{self.user.id}"  # type: ignore


@register_event_class
class GuildMemberAddEvent(GuildMemberEvent):
    __type__ = EventType.GUILD_MEMBER_ADD


@register_event_class
class GuildMemberUpdateEvent(GuildMemberEvent):
    __type__ = EventType.GUILD_MEMBER_UPDATE


@register_event_class
class GuildMemberRemoveEvent(GuildMemberEvent):
    __type__ = EventType.GUILD_MEMBER_REMOVE


# Message Event
class MessageEvent(Event):
    to_me: bool = False

    if TYPE_CHECKING:
        message: Message
        original_message: Message

    @override
    def get_type(self) -> str:
        return "message"

    @override
    def is_tome(self) -> bool:
        return self.to_me


class GuildMessageEvent(MessageEvent, GuildMessage):
    reply: GuildMessage | None = None
    """
    :说明: 消息中提取的回复消息，内容为 ``get_message_of_id`` API 返回结果

    :类型: ``Optional[GuildMessage]``
    """

    @override
    def get_user_id(self) -> str:
        return self.author.id

    @override
    def get_session_id(self) -> str:
        return f"guild_{self.guild_id}_channel_{self.channel_id}_{self.author.id}"

    @override
    def get_event_description(self) -> str:
        return escape_tag(
            f"Message {self.id} from "
            f"{getattr(self.author, 'username', None)}"
            f"@[Guild:{self.guild_id}/{self.channel_id}] "
            f"Roles:{getattr(self.member, 'roles', None)}: {self.get_message()!r}"
        )

    @override
    def get_message(self) -> Message:
        if not hasattr(self, "message"):
            self.message = Message.from_guild_message(self)
        return self.message


@register_event_class
class MessageCreateEvent(GuildMessageEvent):
    __type__ = EventType.MESSAGE_CREATE


@register_event_class
class MessageDeleteEvent(NoticeEvent, MessageDelete):
    __type__ = EventType.MESSAGE_DELETE

    @override
    def get_session_id(self) -> str:
        return (
            f"guild_{self.message.guild_id}_"
            f"channel_{self.message.channel_id}_{self.op_user.id}"
        )


@register_event_class
class AtMessageCreateEvent(GuildMessageEvent):
    __type__ = EventType.AT_MESSAGE_CREATE

    to_me: bool = True


@register_event_class
class PublicMessageDeleteEvent(MessageDeleteEvent):
    __type__ = EventType.PUBLIC_MESSAGE_DELETE


@register_event_class
class DirectMessageCreateEvent(GuildMessageEvent):
    __type__ = EventType.DIRECT_MESSAGE_CREATE

    to_me: bool = True

    @override
    def get_event_description(self) -> str:
        return escape_tag(
            f"Message {self.id} from "
            f"{getattr(self.author, 'username', None)}: {self.get_message()!r}"
        )


@register_event_class
class DirectMessageDeleteEvent(MessageDeleteEvent):
    __type__ = EventType.DIRECT_MESSAGE_DELETE


class QQMessageEvent(MessageEvent, QQMessage):
    reply: QQReplyMessage | None = None
    _reply_seq: int = 0

    @property
    def scene_msg_idx(self) -> str | None:
        """当前消息在 message_scene 中的引用索引。"""
        return self.message_scene.msg_idx if self.message_scene else None

    @property
    def scene_ref_msg_idx(self) -> str | None:
        """当前消息所引用的原消息在 message_scene 中的索引。"""
        return self.message_scene.ref_msg_idx if self.message_scene else None

    @override
    def get_message(self) -> Message:
        if not hasattr(self, "message"):
            self.message = Message.from_qq_message(self)
        return self.message

    def get_reply_message(self) -> Message | None:
        if self.reply:
            return Message.from_qq_reply(self.reply)


@register_event_class
class C2CMessageCreateEvent(QQMessageEvent):
    __type__ = EventType.C2C_MESSAGE_CREATE

    author: FriendAuthor
    to_me: bool = True

    @override
    def get_user_id(self) -> str:
        return self.author.user_openid

    @override
    def get_session_id(self) -> str:
        return f"friend_{self.author.user_openid}"

    @override
    def get_event_description(self) -> str:
        return escape_tag(
            f"Message {self.id} from {self.author.id}: {self.get_message()!r}"
        )


@register_event_class
class GroupMessageCreateEvent(QQMessageEvent):
    __type__ = EventType.GROUP_MESSAGE_CREATE

    author: GroupMemberAuthor
    group_id: str | None = None
    group_openid: str
    union_group_openid: str | None = None

    @override
    def get_message(self) -> Message:
        # tmp fix to remove space before text due to at not in content
        msg = Message.from_qq_message(self)
        if msg and msg[0].type == "text":
            msg[0].data["text"] = msg[0].data["text"].lstrip()
        if not hasattr(self, "message"):
            self.message = msg
        return self.message

    @override
    def get_user_id(self) -> str:
        return self.author.member_openid

    @override
    def get_session_id(self) -> str:
        return f"group_{self.group_openid}_{self.author.member_openid}"

    @override
    def get_event_description(self) -> str:
        return escape_tag(
            f"Message {self.id} from "
            f"{self.author.member_openid}@[Group:{self.group_openid}]: "
            f"{self.get_message()!r}"
        )


@register_event_class
class GroupAtMessageCreateEvent(GroupMessageCreateEvent):
    __type__ = EventType.GROUP_AT_MESSAGE_CREATE

    to_me: bool = True


@register_event_class
class InteractionCreateEvent(NoticeEvent, ButtonInteraction):
    __type__ = EventType.INTERACTION_CREATE

    def _chat_target(self) -> tuple[str, str]:
        if self.chat_type in (0, None) and self.data.resolved.user_id:
            return "guild", cast(str, self.data.resolved.user_id)
        elif self.chat_type in (1, None) and self.group_member_openid:
            return "group", cast(str, self.group_member_openid)
        elif self.chat_type in (2, None) and self.user_openid:
            return "friend", cast(str, self.user_openid)
        raise ValueError(f"Unknown chat_type: {self.chat_type}")

    @override
    def get_user_id(self) -> str:
        return self._chat_target()[1]

    @override
    def get_session_id(self) -> str:
        kind, user_id = self._chat_target()
        if kind == "guild":
            return f"guild_{self.guild_id}_channel_{self.channel_id}_{user_id}"
        elif kind == "group":
            return f"group_{self.group_openid}_{user_id}"
        return f"friend_{user_id}"


# Message Audit Event
class MessageAuditEvent(NoticeEvent, MessageAudited): ...


@register_event_class
class MessageAuditPassEvent(MessageAuditEvent):
    __type__ = EventType.MESSAGE_AUDIT_PASS


@register_event_class
class MessageAuditRejectEvent(MessageAuditEvent):
    __type__ = EventType.MESSAGE_AUDIT_REJECT


# Message Reaction Event
class MessageReactionEvent(NoticeEvent, MessageReaction):
    @override
    def get_user_id(self) -> str:
        return self.user_id

    @override
    def get_session_id(self) -> str:
        return f"guild_{self.guild_id}_channel_{self.channel_id}_{self.user_id}"


@register_event_class
class MessageReactionAddEvent(MessageReactionEvent):
    __type__ = EventType.MESSAGE_REACTION_ADD


@register_event_class
class MessageReactionRemoveEvent(MessageReactionEvent):
    __type__ = EventType.MESSAGE_REACTION_REMOVE


# Audio Event
class AudioEvent(NoticeEvent, AudioAction): ...


@register_event_class
class AudioStartEvent(AudioEvent):
    __type__ = EventType.AUDIO_START


@register_event_class
class AudioFinishEvent(AudioEvent):
    __type__ = EventType.AUDIO_FINISH


@register_event_class
class AudioOnMicEvent(AudioEvent):
    __type__ = EventType.AUDIO_ON_MIC


@register_event_class
class AudioOffMicEvent(AudioEvent):
    __type__ = EventType.AUDIO_OFF_MIC


# Forum Event
class ForumEvent(NoticeEvent, ForumSourceInfo):
    @override
    def get_user_id(self) -> str:
        return self.author_id

    @override
    def get_session_id(self) -> str:
        return f"guild_{self.guild_id}_channel_{self.channel_id}_{self.author_id}"


class ForumThreadEvent(ForumEvent, Thread[RichText]): ...


@register_event_class
class ForumThreadCreateEvent(ForumThreadEvent):
    __type__ = EventType.FORUM_THREAD_CREATE


@register_event_class
class ForumThreadUpdateEvent(ForumThreadEvent):
    __type__ = EventType.FORUM_THREAD_UPDATE


@register_event_class
class ForumThreadDeleteEvent(ForumThreadEvent):
    __type__ = EventType.FORUM_THREAD_DELETE


class ForumPostEvent(ForumEvent, Post): ...


@register_event_class
class ForumPostCreateEvent(ForumPostEvent):
    __type__ = EventType.FORUM_POST_CREATE


@register_event_class
class ForumPostDeleteEvent(ForumPostEvent):
    __type__ = EventType.FORUM_POST_DELETE


class ForumReplyEvent(ForumEvent, Reply): ...


@register_event_class
class ForumReplyCreateEvent(ForumReplyEvent):
    __type__ = EventType.FORUM_REPLY_CREATE


@register_event_class
class ForumReplyDeleteEvent(ForumReplyEvent):
    __type__ = EventType.FORUM_REPLY_DELETE


@register_event_class
class ForumPublishAuditResult(ForumEvent, ForumAuditResult):
    __type__ = EventType.FORUM_PUBLISH_AUDIT_RESULT


class OpenForumEvent(NoticeEvent, ForumSourceInfo):
    @override
    def get_user_id(self) -> str:
        return self.author_id

    @override
    def get_session_id(self) -> str:
        return f"guild_{self.guild_id}_channel_{self.channel_id}_{self.author_id}"


@register_event_class
class OpenForumThreadCreateEvent(OpenForumEvent):
    __type__ = EventType.OPEN_FORUM_THREAD_CREATE


@register_event_class
class OpenForumThreadUpdateEvent(OpenForumEvent):
    __type__ = EventType.OPEN_FORUM_THREAD_UPDATE


@register_event_class
class OpenForumThreadDeleteEvent(OpenForumEvent):
    __type__ = EventType.OPEN_FORUM_THREAD_DELETE


@register_event_class
class OpenForumPostCreateEvent(OpenForumEvent):
    __type__ = EventType.OPEN_FORUM_POST_CREATE


@register_event_class
class OpenForumPostDeleteEvent(OpenForumEvent):
    __type__ = EventType.OPEN_FORUM_POST_DELETE


@register_event_class
class OpenForumReplyCreateEvent(OpenForumEvent):
    __type__ = EventType.OPEN_FORUM_REPLY_CREATE


@register_event_class
class OpenForumReplyDeleteEvent(OpenForumEvent):
    __type__ = EventType.OPEN_FORUM_REPLY_DELETE


# Friend Robot Event
class FriendRobotEvent(NoticeEvent):
    timestamp: datetime
    openid: str

    @override
    def get_user_id(self) -> str:
        return self.openid

    @override
    def get_session_id(self) -> str:
        return f"friend_{self.openid}"


@register_event_class
class FriendAddEvent(FriendRobotEvent):
    __type__ = EventType.FRIEND_ADD
    scene: int | None = None
    scene_param: str | None = None
    author: FriendAddAuthor | None = None
    short_code: str | None = None


@register_event_class
class FriendDelEvent(FriendRobotEvent):
    __type__ = EventType.FRIEND_DEL
    author: FriendAddAuthor | None = None


@register_event_class
class C2CMsgRejectEvent(FriendRobotEvent):
    __type__ = EventType.C2C_MSG_REJECT


@register_event_class
class C2CMsgReceiveEvent(FriendRobotEvent):
    __type__ = EventType.C2C_MSG_RECEIVE


# Group Robot Event
class GroupRobotEvent(NoticeEvent):
    timestamp: datetime
    group_openid: str
    op_member_openid: str
    union_group_openid: str | None = None

    @override
    def get_user_id(self) -> str:
        return self.op_member_openid

    @override
    def get_session_id(self) -> str:
        return f"group_{self.group_openid}_{self.op_member_openid}"


@register_event_class
class GroupAddRobotEvent(GroupRobotEvent):
    __type__ = EventType.GROUP_ADD_ROBOT


@register_event_class
class GroupDelRobotEvent(GroupRobotEvent):
    __type__ = EventType.GROUP_DEL_ROBOT


@register_event_class
class GroupMsgRejectEvent(GroupRobotEvent):
    __type__ = EventType.GROUP_MSG_REJECT


@register_event_class
class GroupMsgReceiveEvent(GroupRobotEvent):
    __type__ = EventType.GROUP_MSG_RECEIVE


# Group Member Event
class GroupMemberEvent(NoticeEvent):
    timestamp: datetime
    group_openid: str
    member_openid: str
    union_group_openid: str | None = None

    @override
    def get_user_id(self) -> str:
        return self.member_openid

    @override
    def get_session_id(self) -> str:
        return f"group_{self.group_openid}_{self.member_openid}"


@register_event_class
class GroupMemberAddEvent(GroupMemberEvent):
    __type__ = EventType.GROUP_MEMBER_ADD


@register_event_class
class GroupMemberRemoveEvent(GroupMemberEvent):
    __type__ = EventType.GROUP_MEMBER_REMOVE

    user_openid: str | None = None


@register_event_class
class GroupMemberRoleChangeEvent(GroupMemberEvent):
    __type__ = EventType.GROUP_MEMBER_ROLE_CHANGE

    op_member_openid: str
    member_role: GroupMemberRole
    previous_member_role: GroupMemberRole
    admin_permissions: list[BotPermissionItem] | None = None


@register_event_class
class GroupBotPermissionChangeEvent(GroupRobotEvent):
    __type__ = EventType.GROUP_BOT_PERMISSION_CHANGE

    bot_openid: str
    changes: list[BotPermissionChangeItem]


@register_event_class
class GroupBotProactiveMsgChangeEvent(GroupRobotEvent):
    __type__ = EventType.GROUP_BOT_PROACTIVE_MSG_CHANGE

    bot_openid: str
    allow_proactive_msg: bool
    previous_allow_proactive_msg: bool


@register_event_class
class GroupBotRecvScopeChangeEvent(GroupRobotEvent):
    __type__ = EventType.GROUP_BOT_RECV_SCOPE_CHANGE

    bot_openid: str
    recv_msg_setting: GroupRecvMsgSetting
    previous_recv_msg_setting: GroupRecvMsgSetting


@register_event_class
class GroupJoinRequestEvent(NoticeEvent, JoinRequest):
    __type__ = EventType.GROUP_JOIN_REQUEST

    group_openid: str
    auto_approved: AutoApproved | None = None

    @override
    def get_user_id(self) -> str:
        return self.member_openid

    @override
    def get_session_id(self) -> str:
        return f"group_{self.group_openid}_{self.member_openid}"


@register_event_class
class SubscribeMessageStatusEvent(NoticeEvent):
    __type__ = EventType.SUBSCRIBE_MESSAGE_STATUS

    group_openid: str | None = None
    openid: str | None = None
    result: list[SubscribeMsgTemplateResult]

    @override
    def get_user_id(self) -> str:
        return self.openid or self.group_openid or ""

    @override
    def get_session_id(self) -> str:
        if self.group_openid:
            return f"group_{self.group_openid}_{self.openid or ''}"
        return f"friend_{self.openid or ''}"


__all__ = [
    "EVENT_CLASSES",
    "AtMessageCreateEvent",
    "AudioEvent",
    "AudioFinishEvent",
    "AudioOffMicEvent",
    "AudioOnMicEvent",
    "AudioOrLiveChannelMemberEnterEvent",
    "AudioOrLiveChannelMemberEvent",
    "AudioOrLiveChannelMemberExitEvent",
    "AudioStartEvent",
    "C2CMessageCreateEvent",
    "C2CMsgReceiveEvent",
    "C2CMsgRejectEvent",
    "ChannelCreateEvent",
    "ChannelDeleteEvent",
    "ChannelEvent",
    "ChannelUpdateEvent",
    "DirectMessageCreateEvent",
    "DirectMessageDeleteEvent",
    "Event",
    "EventType",
    "ForumEvent",
    "ForumPostCreateEvent",
    "ForumPostDeleteEvent",
    "ForumPostEvent",
    "ForumPublishAuditResult",
    "ForumReplyCreateEvent",
    "ForumReplyDeleteEvent",
    "ForumReplyEvent",
    "ForumThreadCreateEvent",
    "ForumThreadDeleteEvent",
    "ForumThreadEvent",
    "ForumThreadUpdateEvent",
    "FriendAddEvent",
    "FriendDelEvent",
    "FriendRobotEvent",
    "GroupAddRobotEvent",
    "GroupAtMessageCreateEvent",
    "GroupBotPermissionChangeEvent",
    "GroupBotProactiveMsgChangeEvent",
    "GroupBotRecvScopeChangeEvent",
    "GroupDelRobotEvent",
    "GroupJoinRequestEvent",
    "GroupMemberAddEvent",
    "GroupMemberEvent",
    "GroupMemberRemoveEvent",
    "GroupMemberRoleChangeEvent",
    "GroupMessageCreateEvent",
    "GroupMsgReceiveEvent",
    "GroupMsgRejectEvent",
    "GroupRobotEvent",
    "GuildCreateEvent",
    "GuildDeleteEvent",
    "GuildEvent",
    "GuildMemberAddEvent",
    "GuildMemberEvent",
    "GuildMemberRemoveEvent",
    "GuildMemberUpdateEvent",
    "GuildMessageEvent",
    "GuildUpdateEvent",
    "InteractionCreateEvent",
    "MessageAuditEvent",
    "MessageAuditPassEvent",
    "MessageAuditRejectEvent",
    "MessageCreateEvent",
    "MessageDeleteEvent",
    "MessageEvent",
    "MessageReactionAddEvent",
    "MessageReactionEvent",
    "MessageReactionRemoveEvent",
    "MetaEvent",
    "NoticeEvent",
    "OpenForumEvent",
    "OpenForumPostCreateEvent",
    "OpenForumPostDeleteEvent",
    "OpenForumReplyCreateEvent",
    "OpenForumReplyDeleteEvent",
    "OpenForumThreadCreateEvent",
    "OpenForumThreadDeleteEvent",
    "OpenForumThreadUpdateEvent",
    "PublicMessageDeleteEvent",
    "QQMessageEvent",
    "ReadyEvent",
    "ResumedEvent",
    "SubscribeMessageStatusEvent",
]
