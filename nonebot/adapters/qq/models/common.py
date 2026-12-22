from datetime import datetime
import re
from typing import Literal
from urllib.parse import urlparse

from nonebot.compat import field_validator
from pydantic import BaseModel

from ._compat import after_model_validator


# Message Attachment
class MessageAttachment(BaseModel):
    url: str

    @field_validator("url", mode="after")
    @classmethod
    def check_url(cls, v: str):
        if v and not urlparse(v).hostname:
            return f"https://{v}"
        return v


# Message Embed
class MessageEmbedThumbnail(BaseModel):
    url: str


class MessageEmbedField(BaseModel):
    name: str | None = None


class MessageEmbed(BaseModel):
    title: str | None = None
    description: str | None = None
    # 文档字段表未标必填，但发送时 QQ 端以它作为弹窗内容，收/发两侧都按可选处理
    prompt: str | None = None
    thumbnail: MessageEmbedThumbnail | None = None
    fields: list[MessageEmbedField] | None = None


# Message Ark
class MessageArkObjKv(BaseModel):
    key: str
    value: str


class MessageArkObj(BaseModel):
    obj_kv: list[MessageArkObjKv] | None = None


class MessageArkKv(BaseModel):
    key: str
    value: str | None = None
    obj: list[MessageArkObj] | None = None


class MessageArk(BaseModel):
    template_id: int
    kv: list[MessageArkKv]

    @after_model_validator
    def check_kv(self):
        for item in self.kv:
            if item.value is None and not item.obj:
                raise ValueError(f"ark 变量 {item.key} 缺少 value 或 obj")
        return self


# Message Reference
class MessageReference(BaseModel):
    message_id: str
    ignore_get_message_error: bool | None = None


# Message Markdown
class MessageMarkdownParams(BaseModel):
    key: str | None = None
    values: list[str] | None = None


class MessageMarkdown(BaseModel):
    # 文档已标废弃；QQ 端部分场景仍可用，保留兼容
    template_id: int | None = None
    custom_template_id: str | None = None
    params: list[MessageMarkdownParams] | None = None
    content: str | None = None
    force_verify_image_resource: bool | None = None

    @after_model_validator
    def check_template_or_content(self):
        if self.template_id is not None and self.custom_template_id is not None:
            raise ValueError("template_id 与 custom_template_id 二选一")
        has_template = (
            self.template_id is not None or self.custom_template_id is not None
        )
        if has_template and self.content is not None:
            raise ValueError("template_id/custom_template_id 与 content 互斥")
        if self.content is not None and self.params is not None:
            raise ValueError("content 与 params 互斥")
        if not has_template and self.content is None:
            raise ValueError("template_id/custom_template_id 与 content 必须提供一个")
        return self


# Message Card (image-text card)
class MessageCardContent(BaseModel):
    title: str
    description: str
    url: str
    pic_url: str

    @field_validator("title")
    @classmethod
    def check_title(cls, v: str):
        if not 1 <= len(v) <= 50:
            raise ValueError("title 长度必须为 1-50")
        return v

    @field_validator("description")
    @classmethod
    def check_description(cls, v: str):
        if not 1 <= len(v) <= 200:
            raise ValueError("description 长度必须为 1-200")
        return v

    @field_validator("url", "pic_url")
    @classmethod
    def check_https_url(cls, v: str):
        if len(v) > 1024 or urlparse(v).scheme != "https":
            raise ValueError("url/pic_url 必须是长度不超过 1024 的 https 地址")
        return v


class MessageCard(BaseModel):
    type: Literal["tuwen"]
    content: MessageCardContent


class SuggestPrompt(BaseModel):
    text: str
    """建议文本，点击后直接作为用户消息发送。"""

    @field_validator("text")
    @classmethod
    def check_text(cls, v: str):
        if not v.strip():
            raise ValueError("suggest_prompt.text 不能为空")
        if len(v) > 20:
            raise ValueError("suggest_prompt 每条建议最多 20 个汉字")
        return v


# Typing state
class InputNotify(BaseModel):
    input_type: Literal[1] = 1
    input_second: int | None = None

    @field_validator("input_second")
    @classmethod
    def check_input_second(cls, v: int | None):
        if v is not None and not 0 < v <= 60:
            raise ValueError("input_second 必须为 1-60")
        return v


# Message Keyboard
# 消息键盘结构。msg-btn 页把下列字段标为必填，autogen 字段表却统一标“否”；
# 客户端渲染依赖它们，这里按 msg-btn 从严
class Permission(BaseModel):
    type: int
    specify_role_ids: list[str] | None = None
    specify_user_ids: list[str] | None = None

    @field_validator("type")
    @classmethod
    def check_type(cls, v: int):
        if v not in (0, 1, 2, 3):
            raise ValueError("permission.type 必须为 0-3")
        return v


class Modal(BaseModel):
    content: str | None = None
    confirm_text: str | None = None
    cancel_text: str | None = None

    @field_validator("content")
    @classmethod
    def check_content(cls, v: str | None):
        if v is not None and len(v) > 40:
            raise ValueError("modal content 最多 40 个字符")
        if v is not None and re.search(r"(?:https?://|www\.)\S+", v, re.IGNORECASE):
            raise ValueError("modal content 不能包含 URL")
        return v

    @field_validator("confirm_text", "cancel_text")
    @classmethod
    def check_button_text(cls, v: str | None):
        if v is not None and len(v) > 4:
            raise ValueError("modal 按钮文字最多 4 个字符")
        return v


class Action(BaseModel):
    type: int
    permission: Permission
    data: str | None = None
    reply: bool | None = None
    enter: bool | None = None
    anchor: int | None = None
    modal: Modal | None = None
    # 消息按钮指南标必填，但消息发送接口文档标“否”且示例省略
    unsupport_tips: str | None = None
    click_limit: int | None = None  # deprecated
    at_bot_show_channel_list: bool | None = None  # deprecated

    @field_validator("type")
    @classmethod
    def check_type(cls, v: int):
        if v not in (0, 1, 2):
            raise ValueError("action.type 必须为 0/1/2")
        return v

    @after_model_validator
    def check_data(self):
        if self.type in (1, 2) and self.data is None:
            raise ValueError("action.data 在 type=1/2 时必填")
        return self


class RenderData(BaseModel):
    label: str
    # 消息按钮指南标必填，但消息发送接口文档写“不传则保持不变”且示例省略
    visited_label: str | None = None
    style: int | None = None

    @field_validator("label")
    @classmethod
    def check_label(cls, v: str):
        if len(v) > 10:
            raise ValueError("按钮 label 最多 10 个字符")
        return v

    @field_validator("style")
    @classmethod
    def check_style(cls, v: int | None):
        if v is not None and v not in (0, 1, 3, 4):
            raise ValueError("按钮 style 必须为 0/1/3/4")
        return v


class Button(BaseModel):
    id: str | None = None
    group_id: str | None = None
    render_data: RenderData | None = None
    action: Action | None = None


class InlineKeyboardRow(BaseModel):
    buttons: list[Button] | None = None

    @field_validator("buttons")
    @classmethod
    def check_buttons(cls, v: list[Button] | None):
        if v is not None and len(v) > 5:
            raise ValueError("每行按钮不能超过 5 个")
        return v


class InlineKeyboard(BaseModel):
    rows: list[InlineKeyboardRow] | None = None

    @field_validator("rows")
    @classmethod
    def check_rows(cls, v: list[InlineKeyboardRow] | None):
        if v is not None and len(v) > 5:
            raise ValueError("键盘行数不能超过 5")
        return v


class MessageKeyboard(BaseModel):
    id: str | None = None
    content: InlineKeyboard | None = None

    @after_model_validator
    def check_id_or_content(self):
        if (self.id is None) == (self.content is None):
            raise ValueError("id 与 content 必须且只能提供一个")
        return self


# Message Audit Event
class MessageAudited(BaseModel):
    audit_id: str
    message_id: str | None = None
    user_openid: str | None = None
    group_openid: str | None = None
    guild_id: str | None = None
    channel_id: str | None = None
    audit_time: datetime
    create_time: datetime | None = None
    seq_in_channel: str | None = None


# Interaction Event
class InteractionMessageScene(BaseModel):
    ext: list[str] | None = None


class AuthorizeData(BaseModel):
    opt_scene: str | None = None
    scope: str | None = None


class ButtonInteractionContent(BaseModel):
    user_id: str | None = None
    message_id: str | None = None
    feature_id: str | None = None
    button_id: str | None = None
    button_data: str | None = None
    checked: int | None = None
    feedback_opt: str | None = None
    action: str | None = None
    message_scene: InteractionMessageScene | None = None
    authorize_data: AuthorizeData | None = None


class ButtonInteractionData(BaseModel):
    type: int | None = None
    resolved: ButtonInteractionContent


class ButtonInteraction(BaseModel):
    id: str
    type: Literal[11, 12, 13, 14, 15, 16, 17, 18, 19]
    version: int = 1
    timestamp: str
    scene: str
    chat_type: int | None = None
    guild_id: str | None = None
    channel_id: str | None = None
    user_openid: str | None = None
    group_openid: str | None = None
    group_member_openid: str | None = None
    application_id: str
    data: ButtonInteractionData


__all__ = [
    "Action",
    "AuthorizeData",
    "Button",
    "ButtonInteraction",
    "ButtonInteractionContent",
    "ButtonInteractionData",
    "InlineKeyboard",
    "InlineKeyboardRow",
    "InputNotify",
    "InteractionMessageScene",
    "MessageArk",
    "MessageArkKv",
    "MessageArkObj",
    "MessageArkObjKv",
    "MessageAttachment",
    "MessageAudited",
    "MessageCard",
    "MessageCardContent",
    "MessageEmbed",
    "MessageEmbedField",
    "MessageEmbedThumbnail",
    "MessageKeyboard",
    "MessageMarkdown",
    "MessageMarkdownParams",
    "MessageReference",
    "Modal",
    "Permission",
    "RenderData",
    "SuggestPrompt",
]
