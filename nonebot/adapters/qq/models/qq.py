from datetime import datetime, time, timedelta, timezone
from typing import Any, Literal, TypeAlias, TypeVar
from urllib.parse import urlparse

from nonebot.compat import PYDANTIC_V2, ConfigDict, field_validator
from pydantic import BaseModel, Field

from ._compat import after_model_validator

GroupMemberRole: TypeAlias = Literal["member", "admin", "owner"]
GroupRecvMsgSetting: TypeAlias = Literal["all", "only_mention", "mention_and_context"]


class FriendAuthor(BaseModel):
    id: str
    user_openid: str
    union_openid: str | None = None
    username: str | None = None
    avatar: str | None = None
    bot: bool = False


class FriendAddAuthor(BaseModel):
    union_openid: str | None = None


class GroupMemberAuthor(BaseModel):
    id: str
    bot: bool = False
    member_openid: str
    member_role: GroupMemberRole | None = None
    union_openid: str | None = None
    username: str | None = None
    member_nickname: str | None = None
    avatar: str | None = None


class GroupMentionUser(BaseModel):
    scope: Literal["single"]
    bot: bool
    id: str
    is_you: bool
    member_openid: str
    username: str
    member_nickname: str | None = None
    member_role: GroupMemberRole | None = None


class GroupMentionEveryone(BaseModel):
    # 文档 GroupMentionsUser 是单结构，scope=all|single；按 scope 拆分成两个
    # 模型，is_you 按文档为普通布尔值，不强制 True
    scope: Literal["all"]
    is_you: bool
    username: str
    member_nickname: str | None = None
    id: str | None = None
    bot: bool | None = None
    member_openid: str | None = None
    member_role: GroupMemberRole | None = None


GroupMention: TypeAlias = GroupMentionUser | GroupMentionEveryone


class NudgeUser(BaseModel):
    """戳一戳用户（单聊与群聊共用，字段按场景出现）。"""

    id: str
    username: str | None = None
    user_openid: str | None = None
    member_openid: str | None = None
    member_nickname: str | None = None
    union_openid: str | None = None
    bot: bool | None = None
    is_you: bool | None = None


# 文档按场景区分 C2CNudgeUser/GroupNudgeUser，但线格式无判别字段且字段可共存，
# 统一用 NudgeUser 建模，保留文档名称作为别名。
C2CNudgeUser: TypeAlias = NudgeUser
GroupNudgeUser: TypeAlias = NudgeUser


class Nudge(BaseModel):
    """戳一戳信息（message_type=104）"""

    from_: NudgeUser = Field(alias="from")
    to: NudgeUser
    action: str | None = None

    if PYDANTIC_V2:
        model_config: ConfigDict = ConfigDict(populate_by_name=True)
    else:

        class Config:
            allow_population_by_field_name = True


class Attachment(BaseModel):
    content_type: str
    filename: str | None = None
    height: int | None = None
    width: int | None = None
    size: int | None = None
    url: str | None = None
    voice_wav_url: str | None = None
    asr_refer_text: str | None = None

    @field_validator("url", mode="after")
    def check_url(cls, v: str):
        if v and not urlparse(v).hostname:
            return f"https://{v}"
        return v


class Media(BaseModel):
    file_info: str


class _QQMessageScene(BaseModel):
    ext: list[str]
    source: str

    def _get_ext(self, key: str) -> str | None:
        prefix = f"{key}="
        return next(
            (s.removeprefix(prefix) for s in self.ext if s.startswith(prefix)),
            None,
        )

    @property
    def msg_idx(self) -> str | None:
        """当前消息的引用索引。"""
        return self._get_ext("msg_idx")

    @property
    def ref_msg_idx(self) -> str | None:
        """当前消息所引用的原消息索引。"""
        return self._get_ext("ref_msg_idx")


class _ReplyAuthor(BaseModel):
    id: str | None = None
    bot: bool = False
    username: str | None = None
    union_openid: str | None = None
    union_user_account: str | None = None
    user_openid: str | None = None
    member_openid: str | None = None


class ArkData(BaseModel):
    """接收侧结构化卡片数据（message_type=3）"""

    prompt: str | None = None
    ark_type: str | None = None
    ark_name: str | None = None
    fields: dict[str, Any] | None = None


class QQReplyMessage(BaseModel):
    content: str = ""
    attachments: list[Attachment] | None = None
    message_type: int | None = None
    msg_idx: str | None = None
    author: _ReplyAuthor | None = None
    ark_data: ArkData | None = None
    msg_elements: list["QQReplyMessage"] | None = None
    parallel_message: "ParallelMessage | None" = None


class MsgNode(BaseModel):
    message_type: int | None = None
    content: str | None = None
    attachments: list[Attachment] | None = None
    ark_data: ArkData | None = None
    msg_elements: list[QQReplyMessage] | None = None


class ParallelMessage(BaseModel):
    msg_nodes: list[MsgNode]


class QQMessage(BaseModel):
    id: str
    content: str
    timestamp: str
    mentions: list[GroupMention] | None = None
    attachments: list[Attachment] | None = None
    message_scene: _QQMessageScene | None = None
    # 0=普通文本, 3=结构化卡片, 101=并行消息, 102=聊天记录, 103=引用消息, 104=戳一戳
    # 104 时 content 为戳一戳文案，nudge 携带发起/接收者信息
    message_type: int | None = None
    # 旧版顶层字段，保留兼容；事件索引请读取 scene_msg_idx / scene_ref_msg_idx
    msg_idx: str | None = None
    msg_elements: list[QQReplyMessage] | None = None
    ark_data: ArkData | None = None
    parallel_message: ParallelMessage | None = None
    nudge: Nudge | None = None

    def _get_scene_ext(self, key: str) -> str | None:
        scene = self.message_scene
        return scene._get_ext(key) if scene is not None else None

    @property
    def scene_msg_idx(self) -> str | None:
        """当前消息在 message_scene.ext 中的引用索引。"""
        return self._get_scene_ext("msg_idx")

    @property
    def scene_ref_msg_idx(self) -> str | None:
        """当前消息所引用的原消息在 message_scene.ext 中的索引。"""
        return self._get_scene_ext("ref_msg_idx")


class UserQQMessage(QQMessage):
    author: FriendAuthor


class GroupQQMessage(QQMessage):
    author: GroupMemberAuthor


class MessageExtInfo(BaseModel):
    ref_idx: str | None = None
    """引用消息索引，对应消息事件 `message_scene.ext` 中的 `msg_idx` 与 `ref_msg_idx`"""


class PostC2CMessagesReturn(BaseModel):
    id: str | None = None
    timestamp: datetime | None = None
    ext_info: MessageExtInfo | None = None


class PostStreamMessagesReturn(BaseModel):
    id: str | None = None
    timestamp: datetime | None = None
    ext_info: MessageExtInfo | None = None
    remain_msg_len: int | None = None


class UserInfoReturn(BaseModel):
    union_openid: str | None = None
    username: str | None = None
    avatar: str | None = None
    allow_proactive_msg: bool = False


class GenerateUrlLinkData(BaseModel):
    url: str


class GenerateUrlLinkReturn(BaseModel):
    data: GenerateUrlLinkData


class PostGroupMessagesReturn(BaseModel):
    id: str | None = None
    timestamp: datetime | None = None
    ext_info: MessageExtInfo | None = None


class PostC2CFilesReturn(BaseModel):
    file_uuid: str | None = None
    file_info: str | None = None
    ttl: int | None = None
    id: str | None = None
    raw_url: str | None = None


class _BlockSizeBase(BaseModel):
    block_size: str | None = None

    @field_validator("block_size", mode="before")
    @classmethod
    def normalize_block_size(cls, v: Any):
        return str(v) if isinstance(v, int) and not isinstance(v, bool) else v


class UploadPartItem(_BlockSizeBase):
    index: int
    presigned_url: str


class UploadConfig(BaseModel):
    concurrency: int = 1
    retry_timeout: int = 300
    retry_delay: int = 1


MediaImageContentType = Literal["image/png", "image/jpeg", "image/gif", "image/webp"]


class MediaImagePrepareReturn(BaseModel):
    upload_id: str
    presigned_url: str
    expires_in: int


class MediaImageCompleteReturn(BaseModel):
    image_id: str
    url: str
    ttl: int | None = None
    preview_url: str | None = None


class MediaImage(BaseModel):
    image_id: str
    url: str
    file_name: str | None = None
    preview_url: str | None = None
    created_at: int | None = None
    expires_at: int | None = None


class MediaImageListReturn(BaseModel):
    images: list[MediaImage]
    next_cursor: str | None = None
    total: int | None = None


class _UploadPrepareReturn(_BlockSizeBase):
    upload_id: str
    block_size: str
    parts: list[UploadPartItem]
    upload_config: UploadConfig = Field(default_factory=UploadConfig)


class PostC2CFilesPrepareReturn(_UploadPrepareReturn):
    pass


class PostGroupFilesReturn(BaseModel):
    file_uuid: str | None = None
    file_info: str | None = None
    ttl: int | None = None
    id: str | None = None
    raw_url: str | None = None


class PostGroupFilesPrepareReturn(_UploadPrepareReturn):
    pass


class GroupMember(BaseModel):
    member_openid: str
    join_timestamp: datetime


class PostGroupMembersReturn(BaseModel):
    members: list[GroupMember]
    next_index: int | None = None


class GroupInfoReturn(BaseModel):
    group_openid: str
    group_name: str
    group_finger_memo: str
    group_class_text: str
    group_tags: list[str]
    group_member_num: int
    union_group_openid: str | None = None
    owner_openid: str | None = None
    owner_union_openid: str | None = None


BotPermission: TypeAlias = Literal[
    "remove_member", "recall_others_message", "at_all_members"
]


class BotPermissionItem(BaseModel):
    permission: BotPermission
    group_authorized: bool


class BotPermissionChangeItem(BaseModel):
    permission: BotPermission
    enabled: bool


class GroupBotStateReturn(BaseModel):
    member_openid: str
    joined_at: datetime
    allow_proactive_msg: bool
    recv_msg_setting: GroupRecvMsgSetting
    member_role: GroupMemberRole
    admin_permissions: list[BotPermissionItem] | None = None


class GroupAnnouncement(BaseModel):
    content: str
    publish_time: datetime
    pinned: bool
    publisher_openid: str
    publisher_name: str
    read_count: int
    images: list[str]
    type: Literal["announcement", "instruction"]


class GroupAnnouncementsReturn(BaseModel):
    announces: list[GroupAnnouncement]
    next_cursor: str


class MemberMuteState(BaseModel):
    member_openid: str
    mute_expire_at: datetime
    username: str
    union_openid: str | None = None


class MuteScheduleRule(BaseModel):
    task_id: str
    start_at: datetime
    end_at: datetime
    enabled: bool


class MuteRecurringRule(BaseModel):
    task_id: str
    weekdays: list[int]
    start_time: time
    end_time: time
    enabled: bool


class GlobalMuteRule(BaseModel):
    mode: Literal["none", "always", "schedule"]
    schedule_rules: list[MuteScheduleRule]
    recurring_rules: list[MuteRecurringRule]


class GroupRestrictChatSettingReturn(BaseModel):
    global_rule: GlobalMuteRule
    members: list[MemberMuteState]


class SetMemberMuteState(BaseModel):
    op: Literal["add", "update", "del"]
    member_openid: str
    mute_expire_at: str | datetime | timedelta | None = None

    @field_validator("mute_expire_at", mode="before")
    @classmethod
    def normalize_expire(cls, v):
        if isinstance(v, timedelta):
            return (datetime.now(timezone.utc) + v).astimezone().isoformat()
        if isinstance(v, datetime):
            if v.tzinfo is None:
                v = v.astimezone()
            return v.isoformat()
        return v


class ReviewQA(BaseModel):
    question: str
    answer: str


class VerifyInfo(BaseModel):
    method: str
    verify_message: str | None = None
    review_qa_list: list[ReviewQA] | None = None


class JoinRequest(BaseModel):
    join_request_id: str
    risk_tips: str | None = None
    union_openid: str | None = None
    member_openid: str
    username: str
    apply_at: datetime
    apply_source: Literal["self_apply", "invited"]
    invited_by: str | None = None
    bot: bool = False
    verify_info: VerifyInfo | None = None


class JoinRequestListReturn(BaseModel):
    list: list[JoinRequest]
    next_cursor: str


class SubscribeMsgTemplateResult(BaseModel):
    template_id: int | None = None
    custom_template_id: str | None = None
    op: int
    subscribe_id: str | None = None
    subscribe_ts: int | None = None
    update_ts: int | None = None


_GroupIdT = TypeVar("_GroupIdT")


def _normalize_group_list(value: Any) -> Any:
    """把空列表/空元组视为未传，其余原样交给 pydantic 校验。"""
    if isinstance(value, (list, tuple)):
        return list(value) or None
    return value


def _normalize_group_sources(
    group_openids: list[str] | None,
    group_ids: list[_GroupIdT] | None,
) -> tuple[list[str] | None, list[_GroupIdT] | None]:
    """把空列表视为未传，并校验 group_openids/group_ids 二选一与数量上限。"""
    group_openids = _normalize_group_list(group_openids)
    group_ids = _normalize_group_list(group_ids)
    if (group_openids is None) == (group_ids is None):
        raise ValueError("group_openids 与 group_ids 必须二选一")
    groups = group_openids if group_openids is not None else group_ids
    if groups is not None and len(groups) > 100:
        raise ValueError("group_openids/group_ids 最多 100 个")
    return group_openids, group_ids


class GroupAction(BaseModel):
    op: Literal["add", "del"]
    group_openids: list[str] | None = None
    group_ids: list[int | str] | None = None

    @field_validator("group_openids", "group_ids", mode="before")
    @classmethod
    def normalize_empty_group_list(cls, v: Any):
        return _normalize_group_list(v)

    @after_model_validator
    def check_groups(self):
        # pydantic v1 的 after validator 不能改写字段，
        # 空列表归一化由 before validator 完成
        _normalize_group_sources(self.group_openids, self.group_ids)
        return self


class JoinApprovalStrategy(BaseModel):
    strategy_id: str
    group_openids: list[str] | None = None
    group_ids: list[int | str] | None = None
    whitelist_user_count: int | None = None
    is_enable: Literal["on", "off"] | None = None
    expire_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    remark: str | None = None

    @field_validator("remark")
    @classmethod
    def check_remark(cls, v: str | None):
        if v is not None and len(v) > 255:
            raise ValueError("remark 最多 255 个字符")
        return v


class JoinApprovalStrategyListReturn(BaseModel):
    strategies: list[JoinApprovalStrategy]
    next_cursor: str | None = None


class JoinApprovalStrategyReturn(BaseModel):
    strategy_id: str
    is_enable: Literal["on", "off"] | None = None
    expire_at: str | None = None


class JoinApprovalStrategyUpdateReturn(BaseModel):
    is_enable: Literal["on", "off"] | None = None
    expire_at: str | None = None


class WhitelistUsersReturn(BaseModel):
    strategy_id: str
    whitelist_user_count: int | None = None
    updated_at: str | None = None


class AutoApproved(BaseModel):
    strategy_id: str


class MessageActionButton(BaseModel):
    template_id: Literal["1", "10"] = "1"  # 待废弃字段！！！
    callback_data: str | None = None
    feedback: bool | None = None  # 反馈按钮（赞踩按钮）
    tts: bool | None = None  # TTS 语音播放按钮
    re_generate: bool | None = None  # 重新生成按钮
    stop_generate: bool | None = None  # 停止生成按钮


class PromptAction(BaseModel):
    type: Literal[2] = 2


class PromptRenderData(BaseModel):
    label: str
    style: Literal[2] = 2


class PromptButton(BaseModel):
    render_data: PromptRenderData
    action: PromptAction


class PromptRow(BaseModel):
    buttons: list[PromptButton]


class PromptContent(BaseModel):
    rows: list[PromptRow]


class PromptKeyboardModel(BaseModel):
    content: PromptContent


class MessagePromptKeyboard(BaseModel):
    keyboard: PromptKeyboardModel


class MessageStream(BaseModel):
    state: Literal[1, 10, 11, 20]
    """1: 生成中, 10: 生成结束, 11: 自动建议生成中, 20: 消息发送完成。
    需要发送自动建议时，正文结束后不能发送 10，只在 20 状态携带 suggest_prompt。"""
    id: str | None = None
    """第一条不用填写，第二条需要填写第一个分片返回的 msgID"""
    index: int
    """从 0 开始递增"""
    reset: bool | None = None
    """只能用于流式消息没有发送完成时，reset 时 index 需要从 0 开始，需要填写流式 id"""


class GroupMemberInfo(BaseModel):
    member_openid: str
    username: str | None = None
    member_role: GroupMemberRole | None = None
    bot: bool
    joined_at: datetime | None = None
    union_openid: str | None = None


class GroupMembersReturn(BaseModel):
    members: list[GroupMemberInfo]
    next_cursor: str | None = None


class BatchRemoveMembersReturn(BaseModel):
    remove_members_result: str | None = None
    add_to_member_blacklist_fail_openids: list[str] = Field(default_factory=list)


class BatchMuteReturn(BaseModel):
    user_ids: list[str] = Field(default_factory=list)


class BlacklistUser(BaseModel):
    union_openid: str | None = None
    member_openid: str
    username: str | None = None
    banned_at: datetime | None = None
    bot: bool


class GroupMemberBlacklistReturn(BaseModel):
    users: list[BlacklistUser]
    next_cursor: str | None = None


class MemberBlacklistOpReturn(BaseModel):
    fail_openids: list[str] = Field(default_factory=list)


if PYDANTIC_V2:
    QQReplyMessage.model_rebuild()
else:
    QQReplyMessage.update_forward_refs()


__all__ = [
    "ArkData",
    "Attachment",
    "AutoApproved",
    "BatchMuteReturn",
    "BatchRemoveMembersReturn",
    "BlacklistUser",
    "BotPermission",
    "BotPermissionChangeItem",
    "BotPermissionItem",
    "C2CNudgeUser",
    "FriendAddAuthor",
    "FriendAuthor",
    "GenerateUrlLinkData",
    "GenerateUrlLinkReturn",
    "GlobalMuteRule",
    "GroupAction",
    "GroupAnnouncement",
    "GroupAnnouncementsReturn",
    "GroupBotStateReturn",
    "GroupInfoReturn",
    "GroupMember",
    "GroupMemberAuthor",
    "GroupMemberBlacklistReturn",
    "GroupMemberInfo",
    "GroupMemberRole",
    "GroupMembersReturn",
    "GroupMention",
    "GroupMentionEveryone",
    "GroupMentionUser",
    "GroupNudgeUser",
    "GroupQQMessage",
    "GroupRecvMsgSetting",
    "GroupRestrictChatSettingReturn",
    "JoinApprovalStrategy",
    "JoinApprovalStrategyListReturn",
    "JoinApprovalStrategyReturn",
    "JoinApprovalStrategyUpdateReturn",
    "JoinRequest",
    "JoinRequestListReturn",
    "Media",
    "MediaImage",
    "MediaImageCompleteReturn",
    "MediaImageContentType",
    "MediaImageListReturn",
    "MediaImagePrepareReturn",
    "MemberBlacklistOpReturn",
    "MemberMuteState",
    "MessageActionButton",
    "MessageExtInfo",
    "MessagePromptKeyboard",
    "MessageStream",
    "MsgNode",
    "MuteRecurringRule",
    "MuteScheduleRule",
    "Nudge",
    "NudgeUser",
    "ParallelMessage",
    "PostC2CFilesPrepareReturn",
    "PostC2CFilesReturn",
    "PostC2CMessagesReturn",
    "PostGroupFilesPrepareReturn",
    "PostGroupFilesReturn",
    "PostGroupMembersReturn",
    "PostGroupMessagesReturn",
    "PostStreamMessagesReturn",
    "PromptAction",
    "PromptButton",
    "PromptContent",
    "PromptKeyboardModel",
    "PromptRenderData",
    "PromptRow",
    "QQMessage",
    "QQReplyMessage",
    "ReviewQA",
    "SetMemberMuteState",
    "SubscribeMsgTemplateResult",
    "UploadConfig",
    "UploadPartItem",
    "UserInfoReturn",
    "UserQQMessage",
    "VerifyInfo",
    "WhitelistUsersReturn",
]
