from collections.abc import Iterable
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any, Literal, TypedDict, Union, overload
from typing_extensions import NotRequired, Self, override

from nonebot.compat import type_validate_python

from nonebot.adapters import Message as BaseMessage
from nonebot.adapters import MessageSegment as BaseMessageSegment

from .models import ArkData as QQArkData
from .models import Attachment as QQAttachment
from .models import (
    GroupMentionEveryone,
    GroupMentionUser,
    InputNotify,
    MessageActionButton,
    MessageArk,
    MessageCard,
    MessageEmbed,
    MessageKeyboard,
    MessageMarkdown,
    MessagePromptKeyboard,
    MessageReference,
    MessageStream,
    QQMessage,
    QQReplyMessage,
)
from .models import Message as GuildMessage
from .utils import escape, exclude_none, unescape


class MessageSegment(BaseMessageSegment["Message"]):
    @classmethod
    @override
    def get_message_class(cls) -> type["Message"]:
        return Message

    @staticmethod
    def text(content: str) -> "Text":
        return Text("text", {"text": content})

    @staticmethod
    def emoji(id: str) -> "Emoji":
        return Emoji("emoji", data={"id": id})

    @staticmethod
    def mention_user(user_id: str, username: str | None = None) -> "MentionUser":
        data: "_MentionUserData" = {"user_id": str(user_id)}
        if username:
            data["username"] = username
        return MentionUser("mention_user", data)

    @staticmethod
    def mention_channel(channel_id: str) -> "MentionChannel":
        return MentionChannel("mention_channel", {"channel_id": str(channel_id)})

    @staticmethod
    def mention_everyone() -> "MentionEveryone":
        return MentionEveryone("mention_everyone", {})

    @staticmethod
    def image(url: str) -> "Attachment":
        return Attachment("image", data={"url": url})

    @staticmethod
    def file_image(
        data: bytes | BytesIO | Path, file_name: str | None = None
    ) -> "LocalAttachment":
        if isinstance(data, BytesIO):
            data = data.getvalue()
        elif isinstance(data, Path):
            if file_name is None:
                file_name = data.name
            data = data.read_bytes()
        return LocalAttachment(
            "file_image",
            data={"content": data, "file_name": file_name},
        )

    @staticmethod
    def audio(url: str) -> "Attachment":
        return Attachment("audio", data={"url": url})

    @staticmethod
    def file_audio(
        data: bytes | BytesIO | Path, file_name: str | None = None
    ) -> "LocalAttachment":
        if isinstance(data, BytesIO):
            data = data.getvalue()
        elif isinstance(data, Path):
            if file_name is None:
                file_name = data.name
            data = data.read_bytes()
        return LocalAttachment(
            "file_audio",
            data={"content": data, "file_name": file_name},
        )

    @staticmethod
    def video(url: str) -> "Attachment":
        return Attachment("video", data={"url": url})

    @staticmethod
    def file_video(
        data: bytes | BytesIO | Path, file_name: str | None = None
    ) -> "LocalAttachment":
        if isinstance(data, BytesIO):
            data = data.getvalue()
        elif isinstance(data, Path):
            if file_name is None:
                file_name = data.name
            data = data.read_bytes()
        return LocalAttachment(
            "file_video",
            data={"content": data, "file_name": file_name},
        )

    @staticmethod
    def file(url: str) -> "Attachment":
        return Attachment("file", data={"url": url})

    @staticmethod
    def file_file(
        data: bytes | BytesIO | Path, file_name: str | None = None
    ) -> "LocalAttachment":
        if isinstance(data, BytesIO):
            data = data.getvalue()
        elif isinstance(data, Path):
            if file_name is None:
                file_name = data.name
            data = data.read_bytes()
        return LocalAttachment(
            "file_file",
            data={"content": data, "file_name": file_name},
        )

    @staticmethod
    def ark(ark: MessageArk) -> "Ark":
        return Ark("ark", data={"ark": ark})

    @staticmethod
    def embed(embed: MessageEmbed) -> "Embed":
        return Embed("embed", data={"embed": embed})

    @staticmethod
    def markdown(markdown: str | MessageMarkdown) -> "Markdown":
        return Markdown(
            "markdown",
            data={
                "markdown": (
                    MessageMarkdown(content=markdown)
                    if isinstance(markdown, str)
                    else markdown
                )
            },
        )

    @staticmethod
    def keyboard(keyboard: MessageKeyboard) -> "Keyboard":
        return Keyboard("keyboard", data={"keyboard": keyboard})

    @staticmethod
    def card(card: MessageCard) -> "Card":
        return Card("card", data={"card": card})

    @staticmethod
    def input_notify(input_notify: InputNotify) -> "InputNotifySegment":
        return InputNotifySegment("input_notify", data={"input_notify": input_notify})

    @overload
    @staticmethod
    def reference(reference: MessageReference) -> "Reference": ...

    @overload
    @staticmethod
    def reference(reference: str, ignore_error: bool | None = None) -> "Reference": ...

    @staticmethod
    def reference(
        reference: str | MessageReference, ignore_error: bool | None = None
    ) -> "Reference":
        if isinstance(reference, MessageReference):
            return Reference("reference", data={"reference": reference})

        return Reference(
            "reference",
            data={
                "reference": MessageReference(
                    message_id=reference, ignore_get_message_error=ignore_error
                )
            },
        )

    @staticmethod
    def stream(
        state: Literal[1, 10, 11, 20],
        _id: str | None = None,
        index: int = 0,
        reset: bool | None = None,
    ) -> "Stream":
        _data = {
            "state": state,
            "index": index,
        }
        if _id is not None:
            _data["id"] = _id

        if reset is not None:
            _data["reset"] = reset

        return Stream("stream", data={"stream": MessageStream(**_data)})

    @staticmethod
    def prompt_keyboard(prompt_keyboard: MessagePromptKeyboard) -> "PromptKeyboard":
        return PromptKeyboard(
            "prompt_keyboard", data={"prompt_keyboard": prompt_keyboard}
        )

    @staticmethod
    def action_button(action_button: MessageActionButton) -> "ActionButton":
        return ActionButton("action_button", data={"action_button": action_button})

    @override
    def __add__(
        self, other: Union[str, "MessageSegment", Iterable["MessageSegment"]]
    ) -> "Message":
        return Message(self) + other

    @override
    def __radd__(
        self, other: Union[str, "MessageSegment", Iterable["MessageSegment"]]
    ) -> "Message":
        return Message(other) + self

    @override
    def is_text(self) -> bool:
        return self.type == "text"

    @classmethod
    @override
    def _validate(cls, value) -> Self:
        if isinstance(value, cls):
            return value
        if isinstance(value, MessageSegment):
            raise ValueError(f"Type {type(value)} can not be converted to {cls}")
        if not isinstance(value, dict):
            raise ValueError(f"Expected dict for MessageSegment, got {type(value)}")
        if "type" not in value:
            raise ValueError(
                f"Expected dict with 'type' for MessageSegment, got {value}"
            )
        _type = value["type"]
        if _type not in SEGMENT_TYPE_MAP:
            raise ValueError(f"Invalid MessageSegment type: {_type}")
        segment_type = SEGMENT_TYPE_MAP[_type]

        # casting value to subclass of MessageSegment
        if cls is MessageSegment:
            return type_validate_python(segment_type, value)
        # init segment instance directly if type matched
        if cls is segment_type:
            return segment_type(type=_type, data=value.get("data", {}))
        raise ValueError(f"Segment type {_type!r} can not be converted to {cls}")

    @classmethod
    def _validate_model_field(cls, value, field: str, model: type[Any]) -> Self:
        """校验并转换只有单个模型字段的段，如 embed/ark/markdown 等。"""
        instance = super()._validate(value)
        if field not in instance.data:
            raise ValueError(
                f"Expected dict with '{field}' in 'data' for {cls.__name__},"
                f" got {value}"
            )
        raw = instance.data[field]
        if not isinstance(raw, model):
            instance.data[field] = type_validate_python(model, raw)
        return instance


class _TextData(TypedDict):
    text: str


@dataclass
class Text(MessageSegment):
    if TYPE_CHECKING:
        data: _TextData

    @override
    def __str__(self) -> str:
        return escape(self.data["text"])


class _EmojiData(TypedDict):
    id: str


@dataclass
class Emoji(MessageSegment):
    if TYPE_CHECKING:
        data: _EmojiData

    @override
    def __str__(self) -> str:
        return f"<emoji:{self.data['id']}>"


class _MentionUserData(TypedDict):
    user_id: str
    username: NotRequired[str]
    is_bot: NotRequired[bool]
    is_you: NotRequired[bool]


@dataclass
class MentionUser(MessageSegment):
    if TYPE_CHECKING:
        data: _MentionUserData

    @override
    def __str__(self) -> str:
        return f'<qqbot-at-user id="{self.data["user_id"]}" />'


class _MentionChannelData(TypedDict):
    channel_id: str


@dataclass
class MentionChannel(MessageSegment):
    if TYPE_CHECKING:
        data: _MentionChannelData

    @override
    def __str__(self) -> str:
        return f"<#{self.data['channel_id']}>"


class _MentionEveryoneData(TypedDict):
    pass


@dataclass
class MentionEveryone(MessageSegment):
    if TYPE_CHECKING:
        data: _MentionEveryoneData

    @override
    def __str__(self) -> str:
        return "<qqbot-at-everyone />"


class _AttachmentData(TypedDict):
    url: str
    filename: NotRequired[str]
    width: NotRequired[int]
    height: NotRequired[int]
    size: NotRequired[int]
    voice_wav_url: NotRequired[str]
    asr_refer_text: NotRequired[str]


@dataclass
class Attachment(MessageSegment):
    if TYPE_CHECKING:
        data: _AttachmentData

    @override
    def __str__(self) -> str:
        return f"<attachment[{self.type}]:{self.data['url']}>"


class _ArkDataData(TypedDict):
    ark_data: QQArkData


@dataclass
class ArkDataSegment(MessageSegment):
    """接收侧结构化卡片数据段（message_type=3）"""

    if TYPE_CHECKING:
        data: _ArkDataData

    @override
    def __str__(self) -> str:
        ark_name = self.data["ark_data"].ark_name or self.data["ark_data"].ark_type
        return f"<ark_data:{ark_name}>"

    @classmethod
    @override
    def _validate(cls, value) -> Self:
        return cls._validate_model_field(value, "ark_data", QQArkData)


class _LocalAttachmentData(TypedDict):
    content: bytes
    file_name: str | None


@dataclass
class LocalAttachment(MessageSegment):
    if TYPE_CHECKING:
        data: _LocalAttachmentData

    @override
    def __str__(self) -> str:
        return f"<local_attachment[{self.type}]>"


class _EmbedData(TypedDict):
    embed: MessageEmbed


@dataclass
class Embed(MessageSegment):
    if TYPE_CHECKING:
        data: _EmbedData

    @override
    def __str__(self) -> str:
        return f"<embed:{self.data['embed']!r}>"

    @classmethod
    @override
    def _validate(cls, value) -> Self:
        return cls._validate_model_field(value, "embed", MessageEmbed)


class _ArkData(TypedDict):
    ark: MessageArk


@dataclass
class Ark(MessageSegment):
    if TYPE_CHECKING:
        data: _ArkData

    @override
    def __str__(self) -> str:
        return f"<ark:{self.data['ark']!r}>"

    @classmethod
    @override
    def _validate(cls, value) -> Self:
        return cls._validate_model_field(value, "ark", MessageArk)


class _ReferenceData(TypedDict):
    reference: MessageReference


@dataclass
class Reference(MessageSegment):
    if TYPE_CHECKING:
        data: _ReferenceData

    @override
    def __str__(self) -> str:
        return f"<reference:{self.data['reference'].message_id}>"

    @classmethod
    @override
    def _validate(cls, value) -> Self:
        return cls._validate_model_field(value, "reference", MessageReference)


class _MarkdownData(TypedDict):
    markdown: MessageMarkdown


@dataclass
class Markdown(MessageSegment):
    if TYPE_CHECKING:
        data: _MarkdownData

    @override
    def __str__(self) -> str:
        return f"<markdown:{self.data['markdown']!r}>"

    @classmethod
    @override
    def _validate(cls, value) -> Self:
        return cls._validate_model_field(value, "markdown", MessageMarkdown)


class _KeyboardData(TypedDict):
    keyboard: MessageKeyboard


@dataclass
class Keyboard(MessageSegment):
    if TYPE_CHECKING:
        data: _KeyboardData

    @override
    def __str__(self) -> str:
        return f"<keyboard:{self.data['keyboard']!r}>"

    @classmethod
    @override
    def _validate(cls, value) -> Self:
        return cls._validate_model_field(value, "keyboard", MessageKeyboard)


class _CardData(TypedDict):
    card: MessageCard


@dataclass
class Card(MessageSegment):
    if TYPE_CHECKING:
        data: _CardData

    @override
    def __str__(self) -> str:
        return f"<card:{self.data['card']!r}>"

    @classmethod
    @override
    def _validate(cls, value) -> Self:
        return cls._validate_model_field(value, "card", MessageCard)


class _InputNotifyData(TypedDict):
    input_notify: InputNotify


@dataclass
class InputNotifySegment(MessageSegment):
    if TYPE_CHECKING:
        data: _InputNotifyData

    @override
    def __str__(self) -> str:
        return f"<input_notify:{self.data['input_notify']!r}>"

    @classmethod
    @override
    def _validate(cls, value) -> Self:
        return cls._validate_model_field(value, "input_notify", InputNotify)


class _ActionButtonData(TypedDict):
    action_button: MessageActionButton


@dataclass
class ActionButton(MessageSegment):
    """当前文档已不再列为发送字段，保留兼容。"""

    if TYPE_CHECKING:
        data: _ActionButtonData

    @override
    def __str__(self) -> str:
        return f"<action_button:{self.data['action_button']!r}>"

    @classmethod
    @override
    def _validate(cls, value) -> Self:
        return cls._validate_model_field(value, "action_button", MessageActionButton)


class _PromptKeyboardData(TypedDict):
    prompt_keyboard: MessagePromptKeyboard


@dataclass
class PromptKeyboard(MessageSegment):
    """当前文档已不再列为发送字段，保留兼容。"""

    if TYPE_CHECKING:
        data: _PromptKeyboardData

    @override
    def __str__(self) -> str:
        return f"<prompt_keyboard:{self.data['prompt_keyboard']!r}>"

    @classmethod
    @override
    def _validate(cls, value) -> Self:
        return cls._validate_model_field(
            value, "prompt_keyboard", MessagePromptKeyboard
        )


class _StreamData(TypedDict):
    stream: MessageStream


@dataclass
class Stream(MessageSegment):
    """C2C 流式消息段，由 send_to_c2c 路由到流式消息接口。"""

    if TYPE_CHECKING:
        data: _StreamData

    @override
    def __str__(self) -> str:
        return f"<stream:{self.data['stream']!r}>"

    @classmethod
    @override
    def _validate(cls, value) -> Self:
        return cls._validate_model_field(value, "stream", MessageStream)


SEGMENT_TYPE_MAP: dict[str, type[MessageSegment]] = {
    "text": Text,
    "emoji": Emoji,
    "mention_user": MentionUser,
    "mention_channel": MentionChannel,
    "mention_everyone": MentionEveryone,
    "image": Attachment,
    "ark_data": ArkDataSegment,
    "file_image": LocalAttachment,
    "audio": Attachment,
    "file_audio": LocalAttachment,
    "video": Attachment,
    "file_video": LocalAttachment,
    "file": Attachment,
    "file_file": LocalAttachment,
    "ark": Ark,
    "embed": Embed,
    "markdown": Markdown,
    "keyboard": Keyboard,
    "card": Card,
    "input_notify": InputNotifySegment,
    "reference": Reference,
    "stream": Stream,
    "prompt_keyboard": PromptKeyboard,
    "action_button": ActionButton,
}


def mention_identity_ids(user: GroupMentionUser | GroupMentionEveryone) -> set[str]:
    return {value for value in (user.member_openid, user.id) if value}


def is_you_mention_data(data: dict[str, Any]) -> bool:
    """优先读取 is_you；兼容只带旧 is_bot（旧实现把 is_you 写入 is_bot）的数据。"""
    return bool(data.get("is_you", data.get("is_bot", False)))


class Message(BaseMessage[MessageSegment]):
    @classmethod
    @override
    def get_segment_class(cls) -> type[MessageSegment]:
        return MessageSegment

    @override
    def __add__(self, other: str | MessageSegment | Iterable[MessageSegment]) -> Self:
        return super().__add__(other)

    @override
    def __radd__(self, other: str | MessageSegment | Iterable[MessageSegment]) -> Self:
        return super().__radd__(other)

    @staticmethod
    @override
    def _construct(msg: str) -> Iterable[MessageSegment]:
        text_begin = 0
        for embed in re.finditer(
            r"\<(?P<type>(?:@|#|emoji:))!?(?P<id>\w+?)\>"
            r"|\<(?P<at_user>qqbot-at-user) id=\"(?P<at_user_id>\w+)\"\s/\>"
            r"|\<(?P<everyone>qqbot-at-everyone)\s/\>"
            r"|(?P<literal_everyone>@everyone)\b"
            r"|\<faceType=(?P<faceType>\d+),faceId=\"(?P<faceId>\d+)\",ext=\"[\w\=]+\"\>",
            msg,
        ):
            content = msg[text_begin : embed.pos + embed.start()]
            if content:
                yield Text("text", {"text": unescape(content)})
            text_begin = embed.pos + embed.end()
            if embed.group("type") == "@":
                # 旧版协议，文档标注即将弃用，保留兜底识别
                if embed.group("id") == "all":
                    yield MessageSegment.mention_everyone()
                else:
                    yield MentionUser("mention_user", {"user_id": embed.group("id")})
            elif embed.group("type") == "#":
                yield MentionChannel(
                    "mention_channel", {"channel_id": embed.group("id")}
                )
            elif embed.group("type") == "emoji:":
                yield Emoji("emoji", {"id": embed.group("id")})
            elif embed.group("at_user") == "qqbot-at-user":
                yield MentionUser(
                    "mention_user", {"user_id": embed.group("at_user_id")}
                )
            elif embed.group("everyone") == "qqbot-at-everyone" or embed.group(
                "literal_everyone"
            ):
                yield MessageSegment.mention_everyone()
            elif embed.group("faceType") and embed.group("faceId") != "0":
                yield Emoji("emoji", {"id": embed["faceId"]})
        content = msg[text_begin:]
        if content:
            yield Text("text", {"text": unescape(msg[text_begin:])})

    @classmethod
    def from_guild_message(cls, message: GuildMessage) -> Self:
        msg = cls()
        if message.content:
            msg.extend(Message(message.content))
        if message.mention_everyone and not msg["mention_everyone"]:
            msg.insert(0, MessageSegment.mention_everyone())
        if message.attachments:
            msg.extend(
                MessageSegment.image(seg.url) for seg in message.attachments if seg.url
            )
        if message.embeds:
            msg.extend(Embed("embed", data={"embed": seg}) for seg in message.embeds)
        if message.ark:
            msg.append(Ark("ark", data={"ark": message.ark}))
        return msg

    @classmethod
    def _extend_qq_content(
        cls,
        msg: Self,
        content: str | None,
        attachments: list[QQAttachment] | None,
        ark_data: QQArkData | None,
    ) -> None:
        if content:
            msg.extend(Message(content))
        if attachments:

            def content_type(seg: QQAttachment):
                ct = seg.content_type.split("/", maxsplit=1)[0]
                if ct == "voice":
                    return "audio"
                if ct in {"image", "audio", "file", "video"}:
                    return ct
                return "file"

            msg.extend(
                Attachment(
                    content_type(seg),
                    data=exclude_none(
                        {
                            "url": seg.url,
                            "filename": seg.filename,
                            "width": seg.width,
                            "height": seg.height,
                            "size": seg.size,
                            "voice_wav_url": seg.voice_wav_url,
                            "asr_refer_text": seg.asr_refer_text,
                        }
                    ),
                )
                for seg in attachments
                if seg.url
            )
        if ark_data:
            msg.append(ArkDataSegment("ark_data", data={"ark_data": ark_data}))

    @classmethod
    def from_qq_message(cls, message: QQMessage | QQReplyMessage) -> Self:
        return cls._from_qq_message(message)

    @classmethod
    def from_qq_reply(cls, reply: QQReplyMessage) -> Self:
        return cls._from_qq_message(reply, expand_children=True)

    @classmethod
    def _from_qq_message(
        cls,
        message: QQMessage | QQReplyMessage,
        *,
        expand_children: bool = False,
    ) -> Self:
        msg = cls()
        # if isinstance(message, QQMessage) and message.msg_elements:
        #     msg.append(Reference("reference", {
        #         "reference": MessageReference(
        #             message_id=message.msg_elements[0].msg_idx
        #         ),
        #         "message": message.msg_elements[0]
        #     }))
        parallel_message = message.parallel_message
        is_parallel_message_type = message.message_type in (101, 102)
        should_expand_parallel = parallel_message is not None and (
            is_parallel_message_type
            or (expand_children and message.message_type is None)
        )
        # 102 聊天记录与 msg_elements 路径一致，先放正文再放并行记录内容
        expand_parallel_after_content = (
            should_expand_parallel and message.message_type == 102
        )
        parallel_expanded = False

        def extend_parallel() -> bool:
            assert parallel_message is not None
            before_count = len(msg)
            for index, node in enumerate(parallel_message.msg_nodes):
                if index and node.content:
                    msg.append(Text("text", {"text": "\n"}))
                cls._extend_qq_content(
                    msg, node.content, node.attachments, node.ark_data
                )
                for element in node.msg_elements or []:
                    msg.extend(cls._from_qq_message(element, expand_children=True))
            return len(msg) > before_count

        if should_expand_parallel and not expand_parallel_after_content:
            parallel_expanded = extend_parallel()
        cls._extend_qq_content(
            msg, message.content, message.attachments, message.ark_data
        )
        if expand_parallel_after_content:
            parallel_expanded = extend_parallel()

        group_mentions: list[GroupMentionUser] = []
        mentions_everyone = False
        if isinstance(message, QQMessage) and message.mentions:
            group_mentions = [
                m for m in message.mentions if isinstance(m, GroupMentionUser)
            ]
            mentions_everyone = any(
                isinstance(m, GroupMentionEveryone) for m in message.mentions
            )
        mentions_by_key = {
            key: mention
            for mention in group_mentions
            for key in mention_identity_ids(mention)
        }

        # QQMessage.mentions 会用 GroupMentionEveryone 结构化地下发"@全体成员"，
        # 不依赖 content 文本解析；content 里如果也带了对应标签，_construct 已经
        # 生成过 mention_everyone 段，这里避免重复插入。
        if mentions_everyone and not msg["mention_everyone"]:
            msg.insert(0, MessageSegment.mention_everyone())

        ats = msg["mention_user"]
        if not ats:
            for mention in group_mentions:
                data: _MentionUserData = {
                    "user_id": mention.member_openid or mention.id,
                    "username": mention.username,
                    "is_bot": mention.bot,
                    "is_you": mention.is_you,
                }
                segment = MentionUser("mention_user", data)
                if mention.is_you:
                    msg.insert(0, segment)
                else:
                    msg.append(segment)
        else:
            for at in ats:
                mention = mentions_by_key.get(at.data["user_id"])
                if mention:
                    at.data["username"] = mention.username
                    at.data["is_bot"] = mention.bot
                    at.data["is_you"] = mention.is_you

        # 引用/聊天记录内容放在最后，避免其中的 @ 提前占位、压掉正文的结构化
        # mentions 与 @全体成员。103 的 msg_elements 是被引用内容，即使同时带
        # parallel_message 也要展开；101/102 若 parallel_message 为空同样回退到
        # msg_elements；递归子元素可能省略 message_type，若已展开 parallel_message
        # 则不再重复展开 msg_elements
        if message.msg_elements and (
            message.message_type == 103
            or ((is_parallel_message_type or expand_children) and not parallel_expanded)
        ):
            for index, element in enumerate(message.msg_elements):
                # 103 的元素是被引用内容，与本条正文之间用换行隔开
                if (
                    message.message_type == 103
                    and index == 0
                    and message.content.strip()
                ):
                    msg.append(Text("text", {"text": "\n"}))
                msg.extend(cls._from_qq_message(element, expand_children=True))
        return msg

    def extract_content(self, escape_text: bool = True) -> str:
        return "".join(
            seg.data["text"] if not escape_text and seg.type == "text" else str(seg)
            for seg in self
            if seg.type
            in (
                "text",
                "emoji",
                "mention_user",
                "mention_everyone",
                "mention_channel",
            )
        )

    @override
    def extract_plain_text(self) -> str:
        return "".join(seg.data["text"] for seg in self if seg.is_text())
