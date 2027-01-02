import asyncio
from base64 import b64decode, b64encode
import binascii
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from enum import IntEnum
import hashlib
import json
from pathlib import Path
import random
import re
import time
from typing import (
    IO,
    TYPE_CHECKING,
    Any,
    Literal,
    NoReturn,
    TypeAlias,
    TypeVar,
    cast,
    overload,
)
from typing_extensions import Never, override
from urllib.parse import urlparse

from nonebot.compat import model_dump, type_validate_python
from nonebot.drivers import Request, Response
from nonebot.message import handle_event
from pydantic import BaseModel

from nonebot.adapters import Bot as BaseBot

from .config import BotInfo
from .event import (
    C2CMessageCreateEvent,
    C2CMsgReceiveEvent,
    DirectMessageCreateEvent,
    Event,
    ForumEvent,
    ForumPublishAuditResult,
    FriendAddEvent,
    GroupAddRobotEvent,
    GroupAtMessageCreateEvent,
    GroupBotRecvScopeChangeEvent,
    GroupMemberAddEvent,
    GroupMessageCreateEvent,
    GroupMsgReceiveEvent,
    GuildMemberEvent,
    GuildMessageEvent,
    InteractionCreateEvent,
    MessageReactionEvent,
    QQMessageEvent,
    ReadyEvent,
)
from .exception import (
    ActionFailed,
    ApiNotAvailable,
    AuditException,
    MessageSegmentConflict,
    NetworkError,
    RateLimitException,
    UnauthorizedException,
    get_error_code,
    get_trace_id,
    parse_json_body_with_error,
)
from .message import (
    Message,
    MessageSegment,
    is_you_mention_data,
    mention_identity_ids,
)
from .models import (
    DMS,
    Announces,
    APIPermissionDemand,
    APIPermissionDemandIdentify,
    AudioControl,
    AudioStatus,
    BatchMuteReturn,
    BatchRemoveMembersReturn,
    Channel,
    ChannelPermissions,
    ChannelSubType,
    ChannelType,
    Dispatch,
    EmojiType,
    GenerateUrlLinkReturn,
    GetGuildAPIPermissionReturn,
    GetGuildRolesReturn,
    GetReactionUsersReturn,
    GetRoleMembersReturn,
    GetThreadReturn,
    GetThreadsListReturn,
    GroupAction,
    GroupAnnouncementsReturn,
    GroupBotStateReturn,
    GroupInfoReturn,
    GroupMemberBlacklistReturn,
    GroupMemberInfo,
    GroupMembersReturn,
    GroupRestrictChatSettingReturn,
    Guild,
    InputNotify,
    JoinApprovalStrategyListReturn,
    JoinApprovalStrategyReturn,
    JoinApprovalStrategyUpdateReturn,
    JoinRequestListReturn,
    Media,
    MediaImageCompleteReturn,
    MediaImageContentType,
    MediaImageListReturn,
    MediaImagePrepareReturn,
    Member,
    MemberBlacklistOpReturn,
    Menu,
    MenuReturn,
    MenuVersionReturn,
    MessageActionButton,
    MessageArk,
    MessageCard,
    MessageEmbed,
    MessageKeyboard,
    MessageMarkdown,
    MessagePromptKeyboard,
    MessageReference,
    MessageSetting,
    MessageStream,
    OnlineNumsReturn,
    Panel,
    PanelListReturn,
    PanelRecord,
    PanelReturn,
    PatchGuildRoleReturn,
    PinsMessage,
    PostC2CFilesPrepareReturn,
    PostC2CFilesReturn,
    PostC2CMessagesReturn,
    PostGroupFilesPrepareReturn,
    PostGroupFilesReturn,
    PostGroupMembersReturn,
    PostGroupMessagesReturn,
    PostGuildRoleReturn,
    PostStreamMessagesReturn,
    PrivateType,
    PutThreadReturn,
    RecommendChannel,
    RemindType,
    RichText,
    Schedule,
    SetMemberMuteState,
    ShardUrlGetReturn,
    SpeakPermission,
    SuggestPrompt,
    UploadConfig,
    UrlGetReturn,
    User,
    UserInfoReturn,
    WhitelistUsersReturn,
)
from .models import Message as GuildMessage
from .utils import API, exclude_none, log, resolve_group_sources

if TYPE_CHECKING:
    from .adapter import Adapter

# 分片转存 BDH 通道异常，请重试
FILE_BDH_ERROR_CODE = 40093001
# 发送数据超时，请稍后重试（预上传/分片完成/文件合并错误码表均列出）
FILE_UPLOAD_TIMEOUT_ERROR_CODE = 850027
FILE_UPLOAD_RETRY_ERROR_CODES = frozenset(
    {FILE_BDH_ERROR_CODE, FILE_UPLOAD_TIMEOUT_ERROR_CODE}
)
_UPLOAD_RESULT = TypeVar("_UPLOAD_RESULT")

# AccessToken 无效或过期，文档要求刷新 token 后重试一次
TOKEN_INVALID_ERROR_CODE = 40011027

# 文档：服务端内部错误 50000000~59999999 采用指数退避+随机抖动重试，需限制总次数
SERVER_ERROR_CODE_MIN = 50000000
SERVER_ERROR_CODE_MAX = 59999999
SERVER_ERROR_MAX_RETRIES = 2
SERVER_ERROR_RETRY_BASE_DELAY = 1.0

# 流式消息状态：20 表示消息发送完成，可携带 suggest_prompt
STREAM_STATE_COMPLETE = 20

QQMessageType: TypeAlias = Literal[0, 1, 2, 3, 4, 6, 7, 8]
GroupMessageType: TypeAlias = Literal[0, 1, 2, 3, 4, 7, 8]

DEFAULT_FILENAME = "default.bin"
# 富媒体默认文件名需带对应类型的扩展名：图片 png/jpg、视频 mp4、语音 silk
DEFAULT_FILENAMES = {
    1: "image.png",
    2: "video.mp4",
    3: "audio.silk",
}
# 文档：图片支持 png/jpg（兼容 .jpeg 别名），视频支持 mp4，语音单聊支持 silk、
# 群聊支持 silk/mp3/wav；文件类型 4 不限制扩展名
FILE_TYPE_EXTENSIONS: dict[int, frozenset[str]] = {
    1: frozenset({".png", ".jpg", ".jpeg"}),
    2: frozenset({".mp4"}),
    3: frozenset({".silk"}),
}
GROUP_FILE_TYPE_EXTENSIONS: dict[int, frozenset[str]] = {
    **FILE_TYPE_EXTENSIONS,
    3: frozenset({".silk", ".mp3", ".wav"}),
}

# 文档规定 file_data 二进制直传上限为 5 MB，超过后走分片上传
FILE_UPLOAD_DIRECT_LIMIT = 5 * 1000 * 1000
MD5_10M_BYTES = 10002432

MEDIA_IMAGE_MAX_SIZE = 10 * 1000 * 1000
FILE_MAX_SIZE = 200 * 1000 * 1000
MEDIA_IMAGE_CONTENT_TYPE_BY_SUFFIX = {
    ".png": "image/png",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}

# markdown 段可以直接合并这些结构化标签段的字符串表示：它们不需要转义，且
# 消息本身已经显式带了 markdown 段，不存在"隐式转 markdown"的问题。
_MARKDOWN_MERGEABLE_TAG_TYPES = (
    "mention_user",
    "mention_everyone",
    "mention_channel",
    "emoji",
)

# 各发送目标接口没有的消息段字段：群聊直接拒绝，子频道/DMS 静默剔除
_UNSUPPORTED_SEGMENTS_BY_TARGET: dict[str, tuple[str, ...]] = {
    "group": ("input_notify", "stream", "prompt_keyboard", "action_button"),
    "guild": ("input_notify", "card", "stream", "prompt_keyboard", "action_button"),
}

# 能独立构成消息内容的段；reference/keyboard 等只能依附于内容段
_CONTENT_SEGMENT_TYPES = frozenset(
    {
        "text",
        "emoji",
        "mention_user",
        "mention_everyone",
        "mention_channel",
        "embed",
        "ark",
        "ark_data",
        "markdown",
        "input_notify",
        "card",
        "stream",
        "prompt_keyboard",
        "action_button",
        "image",
        "audio",
        "video",
        "file",
        "file_image",
        "file_audio",
        "file_video",
        "file_file",
    }
)

# 走 msg_type=7 媒体字段的段类型
_MEDIA_SEGMENT_TYPES = (
    "image",
    "video",
    "audio",
    "file",
    "file_image",
    "file_video",
    "file_audio",
    "file_file",
)

# _extract_send_message 与 _extract_guild_image 对每个字段只取最后一段，
# 以下字段在普通消息与子频道/DMS 中都会因重复段被静默覆盖
_SHARED_DUPLICATE_SEGMENT_TYPES = (
    "embed",
    "ark",
    "ark_data",
    "reference",
    "keyboard",
)
# 默认拦截普通消息的独占字段；markdown 由 _merge_markdown_with_tags 合并或校验
_DEFAULT_DUPLICATE_SEGMENT_TYPES = (
    *_SHARED_DUPLICATE_SEGMENT_TYPES,
    "card",
    "input_notify",
    "stream",
    "prompt_keyboard",
    "action_button",
)
# 子频道/DMS 不合并 markdown，且图片也通过 [-1] 提取，需一并拦截重复段
_GUILD_DUPLICATE_SEGMENT_TYPES = (
    *_SHARED_DUPLICATE_SEGMENT_TYPES,
    "markdown",
    "image",
    "file_image",
)


def _stringify(value: Any) -> str:
    if isinstance(value, IntEnum):
        return str(value.value)
    return str(value)


def _str_or_none(value: Any) -> str | None:
    return _stringify(value) if value is not None else None


def _validate_media_url(url: str) -> None:
    if urlparse(url).scheme not in ("http", "https"):
        raise ValueError("媒体 url 必须为 http/https 地址")


def _default_file_name(
    file_type: int | None,
    data: bytes | str | None = None,
    *,
    is_group: bool = False,
) -> str:
    if isinstance(data, bytes):
        if file_type == 1 and data.startswith(b"\xff\xd8\xff"):
            return "image.jpg"
        if is_group and file_type == 3:
            if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
                return "audio.wav"
            if data.startswith(b"ID3") or (
                len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0
            ):
                return "audio.mp3"
    return DEFAULT_FILENAMES.get(file_type, DEFAULT_FILENAME)


def _decode_file_data(file_data: bytes | str) -> bytes:
    if isinstance(file_data, bytes):
        return file_data
    # str 按 base64 解码后的二进制内容处理（容忍换行/空白），
    # 无法解码时退回 UTF-8 字节内容
    try:
        return b64decode("".join(file_data.split()), validate=True)
    except (binascii.Error, ValueError):
        return file_data.encode()


def _file_data_size(file_data: bytes | str) -> int:
    return len(_decode_file_data(file_data))


def _validate_file_type(file_type: int | None) -> None:
    if file_type is None:
        return
    if (
        isinstance(file_type, bool)
        or not isinstance(file_type, int)
        or file_type not in (1, 2, 3, 4)
    ):
        raise ValueError("file_type 必须为 1-4 的整数")


def _validate_file_extension(
    file_type: int | None,
    *,
    file_name: str | None = None,
    url: str | None = None,
    is_group: bool = False,
    require_extension: bool = False,
) -> None:
    if file_type is None or file_type == 4:
        return
    extensions = GROUP_FILE_TYPE_EXTENSIONS if is_group else FILE_TYPE_EXTENSIONS
    allowed = extensions.get(file_type)
    if not allowed:
        return
    supported = "/".join(sorted(allowed))
    suffixes: list[str] = []
    if file_name:
        suffix = Path(file_name).suffix.lower()
        if not suffix and require_extension:
            raise ValueError(
                f"file_type={file_type} 的 file_name 必须带扩展名，支持：{supported}"
            )
        suffixes.append(suffix)
    if url:
        url_suffix = Path(urlparse(url).path).suffix.lower()
        if url_suffix:
            suffixes.append(url_suffix)
    for suffix in suffixes:
        if suffix and suffix not in allowed:
            raise ValueError(
                f"file_type={file_type} 不支持 {suffix} 文件，支持：{supported}"
            )


def _validate_prepare_file(
    file_type: int | None, file_name: str | None, *, is_group: bool
) -> None:
    if file_type is None:
        raise ValueError("file_type 必填")
    _validate_file_type(file_type)
    if not file_name:
        raise ValueError("file_name 必填")
    _validate_file_extension(
        file_type,
        file_name=file_name,
        is_group=is_group,
        require_extension=True,
    )


def _validate_file_upload(
    *,
    file_type: int | None,
    url: str | None,
    file_data: str | bytes | None,
    file_name: str | None,
    upload_id: str | None,
    is_group: bool = False,
) -> None:
    _validate_file_type(file_type)
    if upload_id is not None:
        if not file_name:
            raise ValueError("分片上传合并时 file_name 必填")
        _validate_file_extension(
            file_type,
            file_name=file_name,
            is_group=is_group,
            require_extension=True,
        )
        return
    if url is not None:
        _validate_media_url(url)
    has_file_data = file_data is not None
    if not has_file_data and url is None:
        raise ValueError("必须提供 url、file_data 或 upload_id 之一")
    if has_file_data:
        if not file_name:
            raise ValueError("二进制上传时 file_name 必填")
        if _file_data_size(file_data) > FILE_UPLOAD_DIRECT_LIMIT:
            raise ValueError(
                f"二进制直传 file_data 不能超过 {FILE_UPLOAD_DIRECT_LIMIT} 字节，"
                "超过请使用 URL 或分片上传"
            )
    # 二进制直传以 file_data + file_name 为准，url 仅校验 http/https；
    # URL 上传校验 URL 路径后缀，可选的 file_name 若带后缀也应受支持
    _validate_file_extension(
        file_type,
        file_name=file_name,
        url=None if has_file_data else url,
        is_group=is_group,
        require_extension=has_file_data,
    )


def _slice_upload_parts(
    prepare: PostC2CFilesPrepareReturn | PostGroupFilesPrepareReturn,
    file_data: bytes,
) -> list[tuple[int, str, bytes]]:
    """校验分片 index/block_size/总大小并按顺序切分文件数据。"""
    parts = sorted(prepare.parts, key=lambda part: part.index)
    if [part.index for part in parts] != list(range(len(parts))):
        raise ValueError("上传分片 index 必须从 0 开始且连续不重复")
    chunks: list[tuple[int, str, bytes]] = []
    offset = 0
    for part in parts:
        raw_size = part.block_size or prepare.block_size
        try:
            size = int(raw_size)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"上传分片 {part.index} 的 block_size 无效：{raw_size!r}"
            ) from exc
        if size <= 0:
            raise ValueError(f"上传分片 {part.index} 的 block_size 必须大于 0")
        chunk = file_data[offset : offset + size]
        if not chunk:
            raise ValueError(f"上传分片数量或总大小与文件大小 {len(file_data)} 不一致")
        chunks.append((part.index, part.presigned_url, chunk))
        offset += len(chunk)
    if offset != len(file_data):
        raise ValueError(f"上传分片总大小 {offset} 与文件大小 {len(file_data)} 不一致")
    return chunks


def _validate_int_range(value: Any, *, name: str, minimum: int, maximum: int) -> None:
    if value is None:
        return
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise ValueError(f"{name} 必须为 {minimum}-{maximum} 的整数")


def _validate_role_fields(
    name: str | None, color: int | None, hoist: bool | None
) -> None:
    if name is None and color is None and hoist is None:
        raise ValueError("至少需要提供 name、color、hoist 之一")
    _validate_int_range(color, name="color", minimum=0, maximum=0xFFFFFFFF)


def _validate_member_role_channel(role_id: str, channel_id: str | None) -> None:
    if role_id == "5" and not channel_id:
        raise ValueError("role_id=5（子频道管理员）必须提供 channel_id")


_RFC3339_RE = re.compile(
    r"(?P<date>\d{4}-\d{2}-\d{2})[Tt ]"
    r"(?P<time>\d{2}:\d{2}:\d{2})"
    r"(?:\.(?P<fraction>\d+))?"
    r"(?P<tz>[Zz]|[+-]\d{2}:\d{2}(?::\d{2}(?:\.(?P<tz_fraction>\d+))?)?)?"
)


def _parse_rfc3339(value: str) -> datetime:
    """解析 RFC3339 日期时间，兼容 Python 3.10 的 Z、小数秒与秒级时区偏移。"""
    match = _RFC3339_RE.fullmatch(value)
    if match is None:
        raise ValueError(f"invalid RFC3339 datetime: {value!r}")
    normalized = f"{match.group('date')}T{match.group('time')}"
    if fraction := match.group("fraction"):
        # Python 3.10 的 fromisoformat 最多接受 6 位小数秒，截断到微秒精度
        normalized += f".{fraction[:6].ljust(6, '0')}"
    tz = match.group("tz")
    if tz:
        if tz in ("Z", "z"):
            normalized += "+00:00"
        else:
            if tz_fraction := match.group("tz_fraction"):
                tz = f"{tz.split('.', 1)[0]}.{tz_fraction[:6].ljust(6, '0')}"
            normalized += tz
    return datetime.fromisoformat(normalized)


def _is_retryable_server_error(code: Any) -> bool:
    try:
        value = int(code)
    except (TypeError, ValueError):
        return False
    return SERVER_ERROR_CODE_MIN <= value <= SERVER_ERROR_CODE_MAX


def _server_error_retry_delay(attempt: int) -> float:
    base = SERVER_ERROR_RETRY_BASE_DELAY * (2**attempt)
    return base + random.uniform(0, SERVER_ERROR_RETRY_BASE_DELAY)


def _is_retryable_upload_error(exc: ActionFailed | NetworkError) -> bool:
    if isinstance(exc, NetworkError):
        return True
    try:
        code = int(exc.code)
    except (TypeError, ValueError):
        return False
    return code in FILE_UPLOAD_RETRY_ERROR_CODES


async def _retry_upload_call(
    call: Callable[[], Awaitable[_UPLOAD_RESULT]],
    *,
    upload_config: UploadConfig,
    operation: str,
) -> _UPLOAD_RESULT:
    """在 retry_timeout 秒内按 retry_delay 重试可恢复的上传失败。"""
    deadline = time.monotonic() + max(upload_config.retry_timeout, 0)
    attempt = 0
    while True:
        try:
            return await call()
        except (ActionFailed, NetworkError) as e:
            now = time.monotonic()
            if not _is_retryable_upload_error(e) or now >= deadline:
                raise
            delay = max(upload_config.retry_delay, 0)
            if now + delay >= deadline:
                raise
            attempt += 1
            log(
                "DEBUG",
                f"Upload {operation} failed ({e!r}), "
                f"retry {attempt} after {delay:.2f}s.",
            )
            await asyncio.sleep(delay)
            if time.monotonic() >= deadline:
                raise


def _check_suggest_prompt_count(suggest_prompt: list[SuggestPrompt] | None) -> None:
    if suggest_prompt and len(suggest_prompt) > 3:
        raise ValueError("suggest_prompt 一个消息最多 3 个自动建议")


def _dump_suggest_prompt(
    suggest_prompt: list[SuggestPrompt] | None,
) -> list[dict[str, Any]] | None:
    """序列化自动建议字段；数量校验由调用方负责。"""
    if not suggest_prompt:
        return None
    return [model_dump(item, exclude_none=True) for item in suggest_prompt]


def _validate_msg_target(msg_id: str | None, event_id: str | None) -> None:
    if msg_id is not None and event_id is not None:
        raise ValueError("msg_id 与 event_id 必须二选一")


def _validate_c2c_options(
    *,
    msg_type: int,
    msg_id: str | None,
    event_id: str | None,
    is_wakeup: bool | None,
    suggest_prompt: list[SuggestPrompt] | None,
) -> None:
    """校验单聊普通消息的主动唤醒与自动建议参数。"""
    if is_wakeup and (msg_id is not None or event_id is not None):
        raise MessageSegmentConflict(
            "is_wakeup 不能与 msg_id/event_id 同时使用：主动唤醒与被动回复互斥"
        )
    _check_suggest_prompt_count(suggest_prompt)
    if suggest_prompt and msg_type not in (0, 2):
        raise ValueError("suggest_prompt 只能用于文本或 Markdown 消息（msg_type=0/2）")


async def _check_reply(
    bot: "Bot",
    event: GuildMessageEvent | QQMessageEvent,
) -> None:
    """检查消息中存在的回复，赋值 `event.reply`, `event.to_me`。

    参数:
        bot: Bot 对象
        event: MessageEvent 对象
    """
    if isinstance(event, GuildMessageEvent):
        if event.message_reference is None:
            return
        try:
            event.reply = await bot.get_message_of_id(
                channel_id=event.channel_id,
                message_id=event.message_reference.message_id,
            )
            if event.reply.author.id == bot.self_info.id:
                event.to_me = True
        except Exception as e:
            log("WARNING", f"Error when getting message reply info: {e!r}", e)
    else:
        if event.message_type != 103 or not event.msg_elements:
            return
        ref_msg_idx = event.scene_ref_msg_idx
        if not ref_msg_idx:
            return
        event.reply = next(
            (
                element
                for element in event.msg_elements
                if element.msg_idx == ref_msg_idx
            ),
            None,
        )
        if event.reply is None:
            # 嵌套引用可能只返回一条不含 msg_idx 的摘要（如文档示例的 TMP_ 索引）；
            # 仅当单元素且自身无 msg_idx 时采用摘要，避免误用其他消息。
            if len(event.msg_elements) != 1:
                return
            summary = event.msg_elements[0]
            if summary.msg_idx:
                return
            # 在副本的 msg_idx 字段补入 ref_msg_idx，供下游按索引追踪引用，
            # 同时保留原始摘要载荷。
            event.reply = deepcopy(summary)
            event.reply.msg_idx = ref_msg_idx
        if (
            event.reply.author
            and event.reply.author.bot
            and event.reply.author.username == bot.self_info.username
        ):
            event.to_me = True

        if not isinstance(event, GroupMessageCreateEvent):
            return
        message = event.get_message()
        mention_index = 0
        while (
            mention_index < len(message)
            and message[mention_index].type == "text"
            and not message[mention_index].data["text"].strip()
        ):
            mention_index += 1
        if (
            mention_index >= len(message)
            or message[mention_index].type != "mention_user"
        ):
            return

        mention = message[mention_index]
        mention_id = mention.data.get("user_id")
        author = event.reply.author
        author_ids = (
            {
                value
                for value in (author.id, author.user_openid, author.member_openid)
                if value
            }
            if author
            else set()
        )
        mentions = event.mentions or []
        if author_ids:
            # 回复作者与 mentions 里的用户可能分别只带 id / member_openid，
            # 通过同一条 mention 记录把两种标识关联起来
            matched_ids = set(author_ids)
            for user in mentions:
                user_ids = mention_identity_ids(user)
                if author_ids & user_ids:
                    matched_ids |= user_ids
            if mention_id not in matched_ids:
                return

        # 当前 QQ 群引用消息可能不下发 MsgElement.author；这种情况下，引用消息
        # 正文开头的首个用户提及是 QQ 客户端自动添加的回复对象。
        else:
            mention_ids = {
                value for user in mentions for value in mention_identity_ids(user)
            }
            if mention_id not in mention_ids:
                return

        if is_you_mention_data(mention.data):
            event.to_me = True
        del message[: mention_index + 1]
        if message and message[0].type == "text":
            message[0].data["text"] = message[0].data["text"].lstrip()
            if not message[0].data["text"]:
                del message[0]
        if not message:
            message.append(MessageSegment.text(""))


def _qq_message_quote_length(event: QQMessageEvent) -> int:
    """计算事件末尾由 msg_elements 展开出的引用/聊天记录段数量。"""
    if not event.msg_elements:
        return 0
    quote = Message()
    if event.message_type == 103:
        if event.content.strip():
            quote.append(MessageSegment.text("\n"))
    elif event.message_type != 102 or event.parallel_message is not None:
        return 0
    for element in event.msg_elements:
        quote.extend(Message.from_qq_reply(element))
    return len(quote)


def _check_at_me(
    bot: "Bot",
    event: GuildMessageEvent | QQMessageEvent,
):
    message = event.get_message()
    if not message:
        message.append(MessageSegment.text(""))
    if isinstance(event, GroupAtMessageCreateEvent):
        event.original_message = message.copy()
        event.original_message.insert(0, MessageSegment.mention_user(bot.self_info.id))
        if message and message[0].type == "text":
            message[0].data["text"] = message[0].data["text"].lstrip()
            if not message[0].data["text"]:
                del message[0]
        if not message:
            message.append(MessageSegment.text(""))
        return
    if (
        isinstance(event, GuildMessageEvent)
        and event.mentions is not None
        and bot.self_info.id in {user.id for user in event.mentions}
    ):
        event.to_me = True

    if isinstance(event, GroupMessageCreateEvent):
        for seg in message:
            if seg.type != "mention_user":
                continue
            if is_you_mention_data(seg.data):
                seg.data["user_id"] = bot.self_info.id
                event.to_me = True

    event.original_message = message.copy()

    def _is_at_me_seg(segment: MessageSegment) -> bool:
        if segment.type == "mention_user":
            if isinstance(event, GroupMessageCreateEvent):
                # 嵌套引用/聊天记录里的 mention 没有 is_you，不能只按 user_id
                # 等于机器人 id 就当成正文 @bot
                return is_you_mention_data(segment.data)
            return segment.data.get("user_id") == bot.self_info.id
        # group_mention_user 段目前没有生成方，保留兼容旧数据
        if segment.type == "group_mention_user":
            return is_you_mention_data(segment.data)
        return False

    message = event.get_message()

    # ensure message is not empty
    if not message:
        message.append(MessageSegment.text(""))

    quote_length = (
        _qq_message_quote_length(event) if isinstance(event, QQMessageEvent) else 0
    )
    body_end = max(len(message) - quote_length, 0)

    deleted = False
    leading_index = 0
    while (
        leading_index < body_end
        and message[leading_index].type == "text"
        and not message[leading_index].data["text"].strip()
    ):
        leading_index += 1

    if leading_index < body_end and _is_at_me_seg(message[leading_index]):
        del message[: leading_index + 1]
        body_end -= leading_index + 1
        deleted = True
        event.to_me = True
        if body_end > 0 and message and message[0].type == "text":
            message[0].data["text"] = message[0].data["text"].lstrip()
            if not message[0].data["text"]:
                del message[0]
                body_end -= 1

    if not deleted and body_end > 0:
        # check the last body segment (trailing quote segments stay untouched)
        i = body_end - 1
        last_msg_seg = message[i]
        if (
            last_msg_seg.type == "text"
            and not last_msg_seg.data["text"].strip()
            and i >= 1
        ):
            i -= 1
            last_msg_seg = message[i]

        if _is_at_me_seg(last_msg_seg):
            deleted = True
            event.to_me = True
            del message[i:body_end]

    if not message:
        message.append(MessageSegment.text(""))


class Bot(BaseBot):
    adapter: "Adapter"

    @override
    def __init__(self, adapter: "Adapter", self_id: str, bot_info: BotInfo):
        super().__init__(adapter, self_id)

        # Bot 配置信息
        self.bot_info: BotInfo = bot_info

        # Bot 自身信息
        self._self_info: User | None = None
        # Bot 当前 session id，可用于 Resume 重连
        self._session_id: str | None = None
        # Bot 当前事件序号，可用于 Resume 重连
        self._sequence: int | None = None

        # 群聊机器人鉴权信息
        self._access_token: str | None = None
        self._expires_in: datetime | None = None

    @override
    def __getattr__(self, name: str) -> NoReturn:
        raise AttributeError(
            f'"{self.__class__.__name__}" object has no attribute "{name}"'
        )

    @property
    def self_info(self) -> User:
        """Bot 自身信息，仅当 Bot 连接鉴权完成后可用"""
        if self._self_info is None:
            raise RuntimeError(f"Bot {self.bot_info} is not connected!")
        return self._self_info

    @self_info.setter
    def self_info(self, info: User):
        self._self_info = info

    @property
    def ready(self) -> bool:
        """Bot 是否已经准备就绪"""
        return self._session_id is not None

    @property
    def session_id(self) -> str:
        """Bot 当前的 session id"""
        if self._session_id is None:
            raise RuntimeError(f"Bot {self.self_id} is not connected!")
        return self._session_id

    @property
    def sequence(self) -> int:
        """Bot 当前事件序列号"""
        if self._sequence is None:
            raise RuntimeError(f"Bot {self.bot_info.id} is not connected!")
        return self._sequence

    def on_ready(self, event: ReadyEvent) -> None:
        self._self_info = event.user
        self._session_id = event.session_id

    def on_dispatch(self, payload: Dispatch) -> None:
        self._sequence = payload.sequence

    def reset(self) -> None:
        """清理 Bot 连接信息"""
        self._session_id = None
        self._sequence = None

    async def get_access_token(self) -> str:
        if self._access_token is None or (
            self._expires_in
            and datetime.now(timezone.utc) > self._expires_in - timedelta(seconds=60)
        ):
            request = Request(
                "POST",
                self.adapter.get_auth_base(),
                json={
                    "appId": self.bot_info.id,
                    "clientSecret": self.bot_info.secret,
                },
            )
            resp = await self.adapter.request(request)
            if resp.status_code != 200 or not resp.content:
                raise NetworkError(
                    f"Get authorization failed with status code {resp.status_code}."
                    " Please check your config."
                )
            data = json.loads(resp.content)
            if (
                not isinstance(data, dict)
                or "access_token" not in data
                or "expires_in" not in data
            ):
                # 文档规定鉴权失败仍返回 HTTP 200，错误信息在 code/message 中
                code = data.get("code") if isinstance(data, dict) else None
                message = data.get("message") if isinstance(data, dict) else None
                if code is not None:
                    raise NetworkError(
                        f"Get authorization failed with code {code}: {message}."
                        " Please check your config."
                    )
                raise NetworkError(
                    f"Get authorization failed with invalid response {data!r}."
                    " Please check your config."
                )
            self._access_token = cast(str, data["access_token"])
            self._expires_in = datetime.now(timezone.utc) + timedelta(
                seconds=int(data["expires_in"])
            )
        return self._access_token

    async def _get_authorization_header(self) -> str:
        """获取当前 Bot 的鉴权信息"""
        return f"QQBot {await self.get_access_token()}"

    async def get_authorization_header(self) -> dict[str, str]:
        """获取当前 Bot 的鉴权信息"""
        return {
            "Authorization": await self._get_authorization_header(),
            "X-Union-Appid": self.bot_info.id,
        }

    async def handle_event(self, event: Event) -> None:
        if isinstance(event, (GuildMessageEvent, QQMessageEvent)):
            await _check_reply(self, event)
            _check_at_me(self, event)
        await handle_event(self, event)

    @staticmethod
    def _prepare_message(message: str | Message | MessageSegment) -> Message:
        _message = MessageSegment.text(message) if isinstance(message, str) else message
        _message = _message if isinstance(_message, Message) else Message(_message)
        return _message

    @staticmethod
    def _extract_send_message(
        message: Message,
        msg_ref_id: str | None = None,
        escape_text: bool = True,
    ) -> dict[str, Any]:
        kwargs = {}
        content = message.extract_content(escape_text) or None
        if content is not None and not content.strip():
            content = None
        if content is None and (ark_data := message["ark_data"]):
            # 接收侧卡片没有可回传的 ark 模板，退化为可读文本，避免空消息
            card = ark_data[-1].data["ark_data"]
            if card.prompt and card.prompt.strip():
                content = card.prompt
            else:
                content = f"[{card.ark_name or card.ark_type or '卡片'}]"
        kwargs["content"] = content
        if embed := (message["embed"] or None):
            kwargs["embed"] = embed[-1].data["embed"]
        if ark := (message["ark"] or None):
            kwargs["ark"] = ark[-1].data["ark"]
        if markdown := (message["markdown"] or None):
            kwargs["markdown"] = markdown[-1].data["markdown"]
        if reference := (message["reference"] or None):
            ref = reference[-1].data["reference"]
            # 非消息 ID 格式的占位符（空串、PLACEHOLDER 等）填入当前事件的
            # msg_idx；显式引用 ID（REFIDX_.../ROBOT1.0_...）与忽略错误标志保留
            if msg_ref_id and not ref.message_id.startswith(("REFIDX", "ROBOT1.0_")):
                ref = MessageReference(
                    message_id=msg_ref_id,
                    ignore_get_message_error=ref.ignore_get_message_error,
                )
            kwargs["message_reference"] = ref
        if keyboard := (message["keyboard"] or None):
            kwargs["keyboard"] = keyboard[-1].data["keyboard"]
        if card := (message["card"] or None):
            kwargs["card"] = card[-1].data["card"]
        if input_notify := (message["input_notify"] or None):
            kwargs["input_notify"] = input_notify[-1].data["input_notify"]
        if stream := (message["stream"] or None):
            kwargs["stream"] = stream[-1].data["stream"]
        if prompt_keyboard := (message["prompt_keyboard"] or None):
            kwargs["prompt_keyboard"] = prompt_keyboard[-1].data["prompt_keyboard"]
        if action_button := (message["action_button"] or None):
            kwargs["action_button"] = action_button[-1].data["action_button"]
        return kwargs

    @staticmethod
    def _check_empty_message(message: Message) -> None:
        if not any(
            seg.type in _CONTENT_SEGMENT_TYPES
            and (seg.type != "text" or seg.data.get("text", "").strip())
            for seg in message
        ):
            raise MessageSegmentConflict("消息不能为空")

    @staticmethod
    def _check_guild_media(message: Message) -> None:
        """子频道/DMS 接口只能通过 image/file_image 发送图片。

        type/overview 的能力表称频道视频/语音可收发，但发送接口字段只有
        image/file_image，这里按接口字段拒绝，待实机确认。
        """
        unsupported = (
            message["audio"]
            + message["video"]
            + message["file"]
            + message["file_audio"]
            + message["file_video"]
            + message["file_file"]
        )
        if unsupported:
            raise MessageSegmentConflict(
                "子频道/DMS 消息暂不支持 audio/video/file 段，"
                "请改用 image 或 file_image 段"
            )

    @staticmethod
    def _extract_guild_image(message: Message) -> dict[str, Any]:
        kwargs = {}
        if image := (message["image"] or None):
            kwargs["image"] = image[-1].data["url"]
        if file_image := (message["file_image"] or None):
            kwargs["file_image"] = file_image[-1].data["content"]
        return kwargs

    @staticmethod
    def _extract_qq_media(
        message: Message, *, is_group: bool = False
    ) -> dict[str, Any]:
        kwargs = {}
        file_segment = None
        if image := message["image"]:
            kwargs["file_type"] = 1
            kwargs["url"] = image[-1].data["url"]
        elif video := message["video"]:
            kwargs["file_type"] = 2
            kwargs["url"] = video[-1].data["url"]
        elif audio := message["audio"]:
            kwargs["file_type"] = 3
            kwargs["url"] = audio[-1].data["url"]
        elif file := message["file"]:
            kwargs["file_type"] = 4
            kwargs["url"] = file[-1].data["url"]
        elif file_image := message["file_image"]:
            kwargs["file_type"] = 1
            file_segment = file_image[-1]
        elif file_video := message["file_video"]:
            kwargs["file_type"] = 2
            file_segment = file_video[-1]
        elif file_audio := message["file_audio"]:
            kwargs["file_type"] = 3
            file_segment = file_audio[-1]
        elif file_file := message["file_file"]:
            kwargs["file_type"] = 4
            file_segment = file_file[-1]

        if file_segment is not None:
            content = file_segment.data["content"]
            kwargs["file_data"] = content
            kwargs["file_name"] = file_segment.data["file_name"] or _default_file_name(
                kwargs.get("file_type"), content, is_group=is_group
            )
        elif url := kwargs.get("url"):
            _validate_media_url(url)
        return kwargs

    @staticmethod
    def _mergeable_tag_segments(message: Message) -> Message:
        """消息里可以直接合并进 markdown 段的结构化标签段。"""
        return Message(
            seg for seg in message if seg.type in _MARKDOWN_MERGEABLE_TAG_TYPES
        )

    @staticmethod
    def _check_group_unsupported_segments(message: Message) -> None:
        """群聊消息接口缺少的字段在发送前统一拒绝。"""
        for seg_type in _UNSUPPORTED_SEGMENTS_BY_TARGET["group"]:
            if message[seg_type]:
                raise MessageSegmentConflict(
                    f"群聊消息不支持 {seg_type} 段：QQ 官方群聊消息接口没有"
                    f" {seg_type} 字段"
                )

    @staticmethod
    def _check_duplicate_segments(
        message: Message,
        *,
        segment_types: tuple[str, ...] = _DEFAULT_DUPLICATE_SEGMENT_TYPES,
    ) -> None:
        """检查会被 `_extract_send_message` 的 `[-1]` 静默丢弃的重复段。

        默认检查普通消息的独占字段；markdown 由 `_merge_markdown_with_tags`
        合并或单独校验。传入 `segment_types` 可指定目标接口需要拦截的字段。
        """
        for seg_type in segment_types:
            if len(message[seg_type]) > 1:
                raise MessageSegmentConflict(
                    f"一条消息里不能包含多个 {seg_type} 段：QQ 官方 API 只会使用"
                    "其中一个，其余会被静默丢弃"
                )

    @staticmethod
    def _check_markdown_text_ark_conflicts(message: Message) -> None:
        """markdown/ark 与文本类段的互斥：自由文本转义不可靠不能隐式合并，ark
        是结构化卡片数据无法合并，模板 markdown 没有自由文本位置。
        """
        text_segs = [seg for seg in message["text"] if seg.data.get("text", "").strip()]
        text_like = (
            text_segs + Bot._mergeable_tag_segments(message) + message["ark_data"]
        )
        markdown_segs = message["markdown"]
        ark_segs = message["ark"]
        template_markdown_segs = [
            seg
            for seg in markdown_segs
            if seg.data["markdown"].template_id is not None
            or seg.data["markdown"].custom_template_id is not None
        ]

        if template_markdown_segs and (len(markdown_segs) > 1 or text_like):
            raise MessageSegmentConflict(
                "模板 markdown 段（template_id/custom_template_id）不支持与其他"
                " markdown 段或 text/mention_user/mention_everyone/"
                "mention_channel/emoji/ark_data 段混排：模板消息没有自由文本位置，"
                "无法合并"
            )
        if markdown_segs and text_segs:
            raise MessageSegmentConflict(
                "markdown 段不能与 text 段混排：QQ 官方 API 要求发送 markdown"
                " 消息时 content 字段必须为空，自由文本又无法安全地自动转义合并"
                "进 markdown，请把文本内容写进 markdown 段本身，或者不要在同一条"
                "消息里使用 markdown 段"
            )
        if markdown_segs and message["ark_data"]:
            raise MessageSegmentConflict(
                "markdown 段不能与 ark_data 混排：QQ 官方 API 要求发送 markdown"
                " 消息时 content 字段必须为空，而 ark_data 会回退填充 content"
            )
        if ark_segs and (markdown_segs or text_like):
            raise MessageSegmentConflict(
                "ark 段不能与 markdown 段或 text/mention_user/mention_everyone/"
                "mention_channel/emoji/ark_data 段混排：QQ 官方 API 要求发送"
                " markdown 消息时 content/ark 字段必须为空"
            )

    @staticmethod
    def _convert_group_mentions_to_markdown(message: Message) -> Message:
        """群聊接口的文本消息不渲染 @/表情标签，带标签的纯文本消息转成 markdown。

        文档 text-chain 规定群聊 @用户仅 markdown 消息支持；卡片/ark/embed 自带
        内容、媒体消息有独立 msg_type，均保持原样。

        text-chain 另称 emoji 与跳转子频道标签“仅频道可用”，群聊文本仍会原样
        转出 `<emoji:id>`/`<#id>`；客户端若不支持会按字面显示，不做静默丢弃。
        """
        if not (
            message["mention_user"]
            or message["mention_everyone"]
            or message["mention_channel"]
            or message["emoji"]
        ):
            return message
        if (
            message["markdown"]
            or message["card"]
            or message["ark"]
            or message["embed"]
            or any(message[seg_type] for seg_type in _MEDIA_SEGMENT_TYPES)
        ):
            return message
        content = message.extract_content(escape_text=False)
        if not content:
            return message
        remaining = Message(
            seg for seg in message if seg.type in ("keyboard", "reference")
        )
        return Message(MessageSegment.markdown(MessageMarkdown(content=content))) + (
            remaining
        )

    @staticmethod
    def _check_media_conflicts(message: Message) -> None:
        """媒体段跟文本/embed/ark/markdown/keyboard 或同类媒体混排时，
        msg_type=7 只让 media 字段生效，其余内容会被静默丢弃。
        """
        media_segs = [
            seg for seg_type in _MEDIA_SEGMENT_TYPES for seg in message[seg_type]
        ]
        text_like = (
            any(seg.data.get("text", "").strip() for seg in message["text"])
            or Bot._mergeable_tag_segments(message)
            or message["ark_data"]
        )
        if media_segs and (
            text_like
            or message["markdown"]
            or message["ark"]
            or message["embed"]
            or message["keyboard"]
        ):
            raise MessageSegmentConflict(
                "image/video/audio/file 等媒体段不能与 embed/ark/markdown/keyboard"
                " 或文本/@/表情/卡片数据混排：msg_type=7 时只有 media 字段生效，"
                "混排内容不会被发送"
            )
        if len(media_segs) > 1:
            raise MessageSegmentConflict(
                "一条消息里只能包含一个媒体段（image/video/audio/file 等）："
                "多个媒体段时只有一个会被实际发送，其余会被静默丢弃"
            )

    @staticmethod
    def _check_keyboard_requires_markdown(message: Message, *, is_group: bool) -> None:
        """keyboard（c2c 还包括 prompt_keyboard/action_button）会让消息被判定为
        msg_type=2，而 markdown 字段在 msg_type=2 时必填，单独使用会导致请求
        缺少必填字段。
        """
        # card 消息允许附带 keyboard，不要求 markdown
        markdown_dependents = Message() if message["card"] else message["keyboard"]
        if not is_group:
            markdown_dependents = (
                markdown_dependents
                + message["prompt_keyboard"]
                + message["action_button"]
            )
        if markdown_dependents and not message["markdown"]:
            raise MessageSegmentConflict(
                "keyboard/prompt_keyboard/action_button 段必须与 markdown 段一起"
                "使用：QQ 官方 API 会把这些段判定为 msg_type=2（Markdown），而"
                " markdown 字段在 msg_type=2 时必填，单独使用会导致请求缺少必填字段"
            )

    @staticmethod
    def _check_card_and_input_notify_conflicts(message: Message) -> None:
        """card（msg_type=8）和 input_notify（msg_type=6）各自独占消息内容。"""
        media_segs = [
            seg for seg_type in _MEDIA_SEGMENT_TYPES for seg in message[seg_type]
        ]
        card_segs = message["card"]
        input_notify_segs = message["input_notify"]

        def other_content(include_keyboard: bool = True) -> bool:
            return bool(
                any(seg.data.get("text", "").strip() for seg in message["text"])
                or message["mention_user"]
                or message["mention_everyone"]
                or message["mention_channel"]
                or message["emoji"]
                or message["markdown"]
                or message["ark"]
                or message["ark_data"]
                or message["embed"]
                or (include_keyboard and message["keyboard"])
                or message["prompt_keyboard"]
                or message["action_button"]
                or media_segs
            )

        # 卡片文档字段表允许选填 keyboard，示例未带；放宽为可与 keyboard 同发
        if card_segs and other_content(include_keyboard=False):
            raise MessageSegmentConflict(
                "card 段不能与其他内容段（含 ark_data）混排：QQ 官方 API 发送"
                " card 消息时 msg_type=8，content 等字段必须为空"
            )
        if input_notify_segs and (message["card"] or other_content()):
            raise MessageSegmentConflict(
                "input_notify 段不能与其他内容段混排：QQ 官方 API 使用"
                " msg_type=6 单独发送输入中状态"
            )

    @staticmethod
    def _merge_markdown_with_tags(message: Message) -> Message:
        """把纯 content 形式的 markdown 段（可能不止一个）与结构化标签段按消息里
        的原始顺序合并成一个 markdown 段；没有需要合并的场景时原样返回。
        """
        markdown_segs = message["markdown"]
        mergeable_tag_segs = Bot._mergeable_tag_segments(message)
        if not markdown_segs or (len(markdown_segs) == 1 and not mergeable_tag_segs):
            return message

        merge_types = {"markdown", *_MARKDOWN_MERGEABLE_TAG_TYPES}
        parts: list[str] = []
        for seg in message:
            if seg.type == "markdown":
                parts.append(seg.data["markdown"].content or "")
            elif seg.type in merge_types:
                parts.append(str(seg))
        force_verify_values = {
            seg.data["markdown"].force_verify_image_resource
            for seg in markdown_segs
            if seg.data["markdown"].force_verify_image_resource is not None
        }
        if len(force_verify_values) > 1:
            raise MessageSegmentConflict(
                "多个 markdown 段的 force_verify_image_resource 不一致，无法合并"
            )
        force_verify = next(iter(force_verify_values), None)
        merged_markdown = Message(
            MessageSegment.markdown(
                MessageMarkdown(
                    content="".join(parts),
                    force_verify_image_resource=force_verify,
                )
            )
        )
        remaining = Message(seg for seg in message if seg.type not in merge_types)
        return merged_markdown + remaining

    @staticmethod
    def _resolve_message_conflicts(message: Message, *, is_group: bool) -> Message:
        """校验并规整 C2C/群聊消息中的消息段组合，拒绝会违反官方 API 限制、或
        被静默丢弃的字段组合；能安全合并的组合（见 `_merge_markdown_with_tags`）
        会被合并而不是拒绝，返回值就是处理后的 Message。
        """
        if is_group:
            Bot._check_group_unsupported_segments(message)
        Bot._check_duplicate_segments(message)
        Bot._check_markdown_text_ark_conflicts(message)
        Bot._check_media_conflicts(message)
        Bot._check_card_and_input_notify_conflicts(message)
        if is_group:
            had_ark_data = bool(message["ark_data"])
            converted = Bot._convert_group_mentions_to_markdown(message)
            if converted is not message and had_ark_data:
                raise MessageSegmentConflict(
                    "群聊文本带 @/表情时会自动转成 markdown，此时不能再携带"
                    " ark_data：markdown 消息的 content 必须为空，卡片摘要会被丢弃"
                )
            message = converted
        Bot._check_keyboard_requires_markdown(message, is_group=is_group)
        return Bot._merge_markdown_with_tags(message)

    @staticmethod
    def _resolve_qq_msg_type(
        message: Message, kwargs: dict[str, Any], *, is_group: bool
    ) -> QQMessageType:
        """根据发送参数和消息段决定 C2C/群聊消息的 msg_type。

        群聊接口缺少的字段（input_notify、prompt_keyboard 等）在群聊场景下
        不参与判断；不合法的组合（embed、群聊 input_notify）在此拒绝。
        """
        if kwargs.get("card"):
            return 8
        if kwargs.get("input_notify"):
            if is_group:
                raise MessageSegmentConflict("input_notify 段不支持在群聊消息中发送")
            return 6
        if kwargs.get("embed"):
            raise MessageSegmentConflict(
                "embed 段不支持在单聊/群聊消息中发送，请改用 markdown 或 ark 段"
            )
        if kwargs.get("ark"):
            # 文档 msg_type 列表只列 0/2/6/7/8（群聊 0/2/7/8）且字段表无 ark，
            # 但 markdown 说明仍提到 ark；按历史兼容保留 3，待实机确认
            return 3
        markdown_dependents = kwargs.get("markdown") or kwargs.get("keyboard")
        if not is_group:
            markdown_dependents = (
                markdown_dependents
                or kwargs.get("prompt_keyboard")
                or kwargs.get("action_button")
            )
        if markdown_dependents:
            return 2
        if any(message[seg_type] for seg_type in _MEDIA_SEGMENT_TYPES):
            return 7
        return 0

    async def _build_qq_media(
        self,
        message: Message,
        *,
        msg_type: int,
        is_group: bool,
        openid: str | None = None,
        group_openid: str | None = None,
    ) -> Media | None:
        """为 msg_type=7 的消息上传媒体并构造 media 字段；大文件走分片上传。"""
        if msg_type != 7:
            return None
        media_kwargs = self._extract_qq_media(message, is_group=is_group)
        file_data = media_kwargs.get("file_data")
        chunked = False
        if isinstance(file_data, (bytes, str)):
            decoded = _decode_file_data(file_data)
            if len(decoded) > FILE_UPLOAD_DIRECT_LIMIT:
                chunked = True
                media_kwargs["file_data"] = decoded
        if is_group:
            assert group_openid is not None
            if chunked:
                media_info = await self.post_group_upload(
                    group_openid=group_openid, srv_send_msg=False, **media_kwargs
                )
            else:
                media_info = await self.post_group_files(
                    group_openid=group_openid, srv_send_msg=False, **media_kwargs
                )
        else:
            assert openid is not None
            if chunked:
                media_info = await self.post_c2c_upload(
                    openid=openid, srv_send_msg=False, **media_kwargs
                )
            else:
                media_info = await self.post_c2c_files(
                    openid=openid, srv_send_msg=False, **media_kwargs
                )
        return Media(file_info=media_info.file_info) if media_info.file_info else None

    def _prepare_guild_send(
        self, message: str | Message | MessageSegment
    ) -> dict[str, Any]:
        """子频道/DMS 共用的前置处理：准备消息并删除不支持的段。"""
        message = self._prepare_message(message)
        self._check_guild_media(message)
        self._check_duplicate_segments(
            message, segment_types=_GUILD_DUPLICATE_SEGMENT_TYPES
        )
        kwargs = self._extract_send_message(message=message, escape_text=True)
        # 频道的发送字段表未列 keyboard，这里保留透传兼容
        for key in _UNSUPPORTED_SEGMENTS_BY_TARGET["guild"]:
            kwargs.pop(key, None)
        kwargs.update(self._extract_guild_image(message))
        return kwargs

    async def send_to_dms(
        self,
        guild_id: str,
        message: str | Message | MessageSegment,
        msg_id: str | None = None,
        event_id: str | None = None,
    ) -> GuildMessage:
        kwargs = self._prepare_guild_send(message)
        return await self.post_dms_messages(
            guild_id=guild_id,
            msg_id=msg_id,
            event_id=event_id,
            **kwargs,
        )

    async def send_to_channel(
        self,
        channel_id: str,
        message: str | Message | MessageSegment,
        msg_id: str | None = None,
        event_id: str | None = None,
    ) -> GuildMessage:
        kwargs = self._prepare_guild_send(message)
        return await self.post_messages(
            channel_id=channel_id,
            msg_id=msg_id,
            event_id=event_id,
            **kwargs,
        )

    async def send_to_c2c(
        self,
        openid: str,
        message: str | Message | MessageSegment,
        msg_id: str | None = None,
        msg_seq: int | None = None,
        event_id: str | None = None,
        msg_ref_id: str | None = None,
        is_wakeup: bool | None = None,
        suggest_prompt: list[SuggestPrompt] | None = None,
    ) -> PostC2CMessagesReturn | PostC2CFilesReturn:
        message = self._prepare_message(message)
        self._check_empty_message(message)
        message = self._resolve_message_conflicts(message, is_group=False)
        kwargs = self._extract_send_message(
            message=message, msg_ref_id=msg_ref_id, escape_text=True
        )
        if stream := kwargs.pop("stream", None):
            # stream 段走独立的流式消息接口，该接口只有 content_raw 字段；
            # 先判断再上传媒体，避免拒绝前白传一遍文件
            unsupported = (
                message["card"]
                or message["ark"]
                or message["embed"]
                or message["input_notify"]
                or message["keyboard"]
                or message["prompt_keyboard"]
                or message["action_button"]
                or message["reference"]
                or any(message[seg_type] for seg_type in _MEDIA_SEGMENT_TYPES)
            )
            if unsupported:
                raise MessageSegmentConflict(
                    "stream 段只能与 text/markdown 一起使用：流式消息接口没有"
                    " 卡片/ark/embed/input_notify/键盘/媒体字段"
                )
            markdown = kwargs.get("markdown")
            if (
                markdown is not None
                and markdown.template_id is None
                and markdown.custom_template_id is None
            ):
                content_raw = markdown.content or kwargs.get("content") or ""
            elif markdown is not None:
                raise MessageSegmentConflict(
                    "模板 markdown 段没有 content，无法用于流式消息，"
                    "请改用带 content 的 markdown 段"
                )
            else:
                content_raw = kwargs.get("content") or ""
            if not content_raw.strip() and not (
                stream.state == STREAM_STATE_COMPLETE and suggest_prompt
            ):
                raise MessageSegmentConflict(
                    "stream 段至少需要一段文本或 content 形式的 markdown 内容"
                    f"（状态 {STREAM_STATE_COMPLETE} 携带 suggest_prompt 时可为空）"
                )
            return await self.post_stream_messages(
                openid=openid,
                content_raw=content_raw,
                index=stream.index,
                input_state=stream.state,
                content_type="markdown" if markdown is not None else "text",
                stream_msg_id=stream.id,
                reset=stream.reset,
                event_id=event_id,
                msg_id=msg_id,
                msg_seq=msg_seq,
                is_wakeup=is_wakeup,
                suggest_prompt=suggest_prompt,
            )
        _validate_msg_target(msg_id, event_id)
        msg_type = self._resolve_qq_msg_type(message, kwargs, is_group=False)
        # 普通消息接口的主动唤醒与被动回复互斥；流式接口允许 is_wakeup 搭配
        # msg_id（文档：is_wakeup=true 时跳过有效期校验）。
        _validate_c2c_options(
            msg_type=msg_type,
            msg_id=msg_id,
            event_id=event_id,
            is_wakeup=is_wakeup,
            suggest_prompt=suggest_prompt,
        )
        kwargs["media"] = await self._build_qq_media(
            message, msg_type=msg_type, is_group=False, openid=openid
        )

        return await self.post_c2c_messages(
            openid=openid,
            msg_type=msg_type,
            msg_id=msg_id,
            msg_seq=msg_seq,
            event_id=event_id,
            is_wakeup=is_wakeup,
            suggest_prompt=suggest_prompt,
            **kwargs,
        )

    async def send_to_group(
        self,
        group_openid: str,
        message: str | Message | MessageSegment,
        msg_id: str | None = None,
        msg_seq: int | None = None,
        event_id: str | None = None,
        msg_ref_id: str | None = None,
    ) -> PostGroupMessagesReturn | PostGroupFilesReturn:
        message = self._prepare_message(message)
        self._check_empty_message(message)
        message = self._resolve_message_conflicts(message, is_group=True)
        kwargs = self._extract_send_message(
            message=message, msg_ref_id=msg_ref_id, escape_text=True
        )
        _validate_msg_target(msg_id, event_id)
        msg_type = self._resolve_qq_msg_type(message, kwargs, is_group=True)
        kwargs["media"] = await self._build_qq_media(
            message,
            msg_type=msg_type,
            is_group=True,
            group_openid=group_openid,
        )

        return await self.post_group_messages(
            group_openid=group_openid,
            # 群聊不支持 msg_type=6；resolver 在该分支已提前拒绝
            msg_type=cast("GroupMessageType", msg_type),
            msg_id=msg_id,
            msg_seq=msg_seq,
            event_id=event_id,
            **kwargs,
        )

    @override
    async def send(
        self,
        event: Event,
        message: str | Message | MessageSegment,
        **kwargs,
    ) -> Any:
        if isinstance(event, DirectMessageCreateEvent):
            # 私信需要使用 post_dms_messages
            # https://bot.q.qq.com/wiki/develop/api/openapi/dms/post_dms_messages.html#%E5%8F%91%E9%80%81%E7%A7%81%E4%BF%A1
            return await self.send_to_dms(
                guild_id=event.guild_id,
                message=message,
                msg_id=event.id,
            )
        elif isinstance(event, GuildMessageEvent):
            return await self.send_to_channel(
                channel_id=event.channel_id,
                message=message,
                msg_id=event.id,
            )
        elif isinstance(event, C2CMessageCreateEvent):
            event._reply_seq += 1
            return await self.send_to_c2c(
                openid=event.author.user_openid,
                message=message,
                msg_id=event.id,
                msg_seq=event._reply_seq,
                msg_ref_id=event.scene_msg_idx,
            )
        elif isinstance(event, GroupMessageCreateEvent):
            event._reply_seq += 1
            return await self.send_to_group(
                group_openid=event.group_openid,
                message=message,
                msg_id=event.id,
                msg_seq=event._reply_seq,
                msg_ref_id=event.scene_msg_idx,
            )
        elif isinstance(event, (GroupMsgReceiveEvent, GroupBotRecvScopeChangeEvent)):
            # 最新群消息接口文档的 event_id 支持列表仅列 INTERACTION_CREATE、
            # GROUP_ADD_ROBOT；GROUP_MSG_RECEIVE 已下线，
            # GROUP_BOT_RECV_SCOPE_CHANGE 最新接口页也未列（changelog 20261218
            # 仍称同步调整），二者保留历史兼容。
            return await self.send_to_group(
                group_openid=event.group_openid,
                message=message,
                event_id=event.event_id,
            )
        elif isinstance(event, C2CMsgReceiveEvent):
            # 文档允许 C2C_MSG_RECEIVE 事件通过 event_id 被动回复
            return await self.send_to_c2c(
                openid=event.openid,
                message=message,
                event_id=event.event_id,
            )
        elif isinstance(event, (MessageReactionEvent, ForumEvent)) and not isinstance(
            event, ForumPublishAuditResult
        ):
            # 文档允许反应与论坛主题/帖子/回复事件携带 event_id 在子频道被动回复；
            # FORUM_PUBLISH_AUDIT_RESULT 与 OPEN_FORUM_* 未列入支持列表
            return await self.send_to_channel(
                channel_id=event.channel_id,
                message=message,
                event_id=event.event_id,
            )
        elif isinstance(event, InteractionCreateEvent):
            if gid := event.group_openid:
                return await self.send_to_group(
                    group_openid=gid, event_id=event.event_id, message=message
                )
            elif cid := event.channel_id:
                return await self.send_to_channel(
                    channel_id=cid, event_id=event.event_id, message=message
                )
            elif uid := event.user_openid:
                return await self.send_to_c2c(
                    openid=uid, event_id=event.event_id, message=message
                )
            elif gid := event.guild_id:
                return await self.send_to_dms(
                    guild_id=gid, event_id=event.event_id, message=message
                )
        elif isinstance(event, GroupAddRobotEvent):
            return await self.send_to_group(
                group_openid=event.group_openid,
                message=message,
                event_id=event.event_id,
            )
        elif isinstance(event, FriendAddEvent):
            return await self.send_to_c2c(
                openid=event.get_user_id(), message=message, event_id=event.event_id
            )
        elif isinstance(event, GroupMemberAddEvent):
            # 文档的 event_id 支持列表未列 GROUP_MEMBER_ADD，保留现有行为待实机确认
            return await self.send_to_group(
                group_openid=event.group_openid,
                message=message,
                event_id=event.event_id,
            )
        elif isinstance(event, GuildMemberEvent):
            # 文档允许 GUILD_MEMBER_ADD/UPDATE/REMOVE 用 event_id 被动回复，但
            # 事件体没有 channel_id：需由调用方通过 send(..., channel_id=...)
            # 指定，载荷恰好带了该字段时也可自动路由。
            channel_id = event.channel_id or kwargs.get("channel_id")
            if channel_id:
                return await self.send_to_channel(
                    channel_id=channel_id,
                    message=message,
                    event_id=event.event_id,
                )
            raise RuntimeError(
                "GUILD_MEMBER_* 事件没有 channel_id，请使用 "
                "send(event, message, channel_id=...) 或 "
                "send_to_channel(channel_id=..., event_id=event.event_id) 回复"
            )

        raise RuntimeError("Event cannot be replied to!")

    # API request methods
    @staticmethod
    def _audit_id_from_body(body: Any) -> str | None:
        if not isinstance(body, dict):
            return None
        data = body.get("data")
        if not isinstance(data, dict):
            return None
        message_audit = data.get("message_audit")
        if not isinstance(message_audit, dict):
            return None
        return message_audit.get("audit_id") or None

    def _handle_audit(self, response: Response, body: Any) -> None:
        if 200 <= response.status_code <= 202:
            if audit_id := self._audit_id_from_body(body):
                raise AuditException(audit_id)

    def _handle_response(self, response: Response) -> Any:
        parsed, parse_error = parse_json_body_with_error(response.content)

        if trace_id := get_trace_id(response, parsed):
            log(
                "TRACE",
                f"Called API {response.request and response.request.url} "
                f"response {response.status_code} with trace id {trace_id}",
            )

        self._handle_audit(response, parsed)

        body = parsed if isinstance(parsed, dict) else None
        # 文档规定 201/202 为异步成功（如进入审核），仍可能带返回体
        if 200 <= response.status_code < 300:
            if not response.content:
                return None
            if parse_error is not None:
                raise parse_error
            data = parsed
            # 平台可能以 2xx + 非零 err_code（或鉴权接口的 code）表示业务失败
            code = get_error_code(data, 0)
            if code not in (None, 0, "0"):
                raise ActionFailed(response, body=body)
            return data
        elif response.status_code == 401:
            raise UnauthorizedException(response, body=body)
        elif response.status_code in (404, 405):
            raise ApiNotAvailable
        elif response.status_code == 429:
            raise RateLimitException(response, body=body)
        else:
            raise ActionFailed(response, body=body)

    async def _request(
        self,
        request: Request,
        *,
        return_response: bool = False,
        with_auth: bool = True,
    ) -> Any:
        # 预签名 URL 直传（COS 等第三方域名）不能带 QQ 鉴权头，也不会走 token 刷新
        if with_auth:
            request.headers.update(await self.get_authorization_header())

        token_refreshed = False
        retry_attempt = 0
        while True:
            try:
                response = await self.adapter.request(request)
            except Exception as e:
                raise NetworkError("API request failed") from e

            try:
                result = self._handle_response(response)
                return response if return_response else result
            except ActionFailed as e:
                if (
                    with_auth
                    and not token_refreshed
                    and (
                        isinstance(e, UnauthorizedException)
                        or str(e.code) == str(TOKEN_INVALID_ERROR_CODE)
                    )
                ):
                    log("DEBUG", "Access token expired, try to refresh it.")
                    # try to refresh access token
                    self._access_token = None
                    try:
                        request.headers.update(await self.get_authorization_header())
                    except Exception:
                        raise e from None
                    token_refreshed = True
                    continue
                if (
                    _is_retryable_server_error(e.code)
                    and retry_attempt < SERVER_ERROR_MAX_RETRIES
                ):
                    delay = _server_error_retry_delay(retry_attempt)
                    retry_attempt += 1
                    log(
                        "DEBUG",
                        f"Server error {e.code}, retry {retry_attempt}/"
                        f"{SERVER_ERROR_MAX_RETRIES} after {delay:.2f}s.",
                    )
                    await asyncio.sleep(delay)
                    continue
                raise

    # User API
    @API
    async def me(self) -> User:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath("users/@me"),
        )
        return type_validate_python(User, await self._request(request))

    @API
    async def guilds(
        self,
        *,
        before: str | None = None,
        after: str | None = None,
        limit: int | None = None,
    ) -> list[Guild]:
        _validate_int_range(limit, name="limit", minimum=1, maximum=100)
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath("users", "@me", "guilds"),
            params=exclude_none({"before": before, "after": after, "limit": limit}),
        )
        return type_validate_python(list[Guild], await self._request(request))

    # Menu API
    @API
    async def get_menu(self) -> MenuReturn:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath("v2", "menu"),
        )
        return type_validate_python(MenuReturn, await self._request(request))

    @API
    async def put_menu(self, *, menu: Menu) -> MenuVersionReturn:
        request = Request(
            "PUT",
            self.adapter.get_api_base().joinpath("v2", "menu"),
            json={"menu": model_dump(menu, exclude_none=True)},
        )
        return type_validate_python(MenuVersionReturn, await self._request(request))

    # Panel API
    @API
    async def get_panels(
        self,
        *,
        scope: Literal["c2c", "group", "channel", "dm"],
        cursor: str | None = None,
        limit: int | None = None,
    ) -> PanelListReturn:
        _validate_int_range(limit, name="limit", minimum=1, maximum=50)
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath("v2", "panels"),
            params=exclude_none({"scope": scope, "cursor": cursor, "limit": limit}),
        )
        return type_validate_python(PanelListReturn, await self._request(request))

    @API
    async def post_panel(
        self,
        *,
        scope: Literal["c2c", "group", "channel", "dm"],
        panel: Panel,
        target_type: Literal["all", "specific"] | None = None,
        user_openids: list[str] | None = None,
        group_openids: list[str] | None = None,
    ) -> PanelReturn:
        user_openids = user_openids or None
        group_openids = group_openids or None
        for allowed_scope, field_name, openids in (
            ("c2c", "user_openids", user_openids),
            ("group", "group_openids", group_openids),
        ):
            if openids and scope != allowed_scope:
                raise ValueError(f"{field_name} 仅适用于 {allowed_scope} 场景")
        if target_type not in (None, "all", "specific"):
            raise ValueError("target_type 只能为 all 或 specific")
        if scope in ("channel", "dm") and target_type == "specific":
            raise ValueError("channel/dm 场景仅支持 target_type=all")
        for openids in (user_openids, group_openids):
            if openids is not None and len(openids) > 20:
                raise ValueError("openid 列表每次不能超过 20 个")
        if target_type != "specific" and (user_openids or group_openids):
            if target_type == "all":
                raise ValueError("target_type=all 时不能提供 openid 列表")
            raise ValueError("提供 openid 列表时必须指定 target_type=specific")
        if target_type == "specific":
            if scope == "c2c" and not user_openids:
                raise ValueError("c2c 场景 target_type=specific 必须提供 user_openids")
            if scope == "group" and not group_openids:
                raise ValueError(
                    "group 场景 target_type=specific 必须提供 group_openids"
                )
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath("v2", "panels"),
            json=exclude_none(
                {
                    "scope": scope,
                    "target_type": target_type,
                    "user_openids": user_openids,
                    "group_openids": group_openids,
                    "panel": model_dump(panel, exclude_none=True),
                }
            ),
        )
        return type_validate_python(PanelReturn, await self._request(request))

    @API
    async def get_panel(self, *, panel_id: str) -> PanelRecord:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath("v2", "panels", panel_id),
        )
        return type_validate_python(PanelRecord, await self._request(request))

    @API
    async def put_panel(self, *, panel_id: str, panel: Panel) -> MenuVersionReturn:
        request = Request(
            "PUT",
            self.adapter.get_api_base().joinpath("v2", "panels", panel_id),
            json={"panel": model_dump(panel, exclude_none=True)},
        )
        return type_validate_python(MenuVersionReturn, await self._request(request))

    @API
    async def delete_panel(self, *, panel_id: str) -> None:
        request = Request(
            "DELETE",
            self.adapter.get_api_base().joinpath("v2", "panels", panel_id),
        )
        return await self._request(request)

    @API
    async def put_panel_target(
        self,
        *,
        panel_id: str,
        op: Literal["add", "del"],
        user_openids: list[str] | None = None,
        group_openids: list[str] | None = None,
    ) -> None:
        if not (user_openids or group_openids):
            raise ValueError("user_openids 与 group_openids 至少提供一个")
        for openids in (user_openids, group_openids):
            if openids is not None and len(openids) > 20:
                raise ValueError("openid 列表每次不能超过 20 个")
        request = Request(
            "PUT",
            self.adapter.get_api_base().joinpath("v2", "panels", panel_id, "target"),
            json=exclude_none(
                {
                    "op": op,
                    "user_openids": user_openids,
                    "group_openids": group_openids,
                }
            ),
        )
        return await self._request(request)

    # Guild API
    @API
    async def get_guild(self, *, guild_id: str) -> Guild:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath("guilds", guild_id),
        )
        return type_validate_python(Guild, await self._request(request))

    # Channel API
    @API
    async def get_channels(self, *, guild_id: str) -> list[Channel]:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath("guilds", guild_id, "channels"),
        )
        return type_validate_python(list[Channel], await self._request(request))

    @API
    async def get_channel(self, *, channel_id: str) -> Channel:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath("channels", channel_id),
        )
        return type_validate_python(Channel, await self._request(request))

    @API
    async def get_channel_online_nums(self, *, channel_id: str) -> OnlineNumsReturn:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath("channels", channel_id, "online_nums"),
        )
        return type_validate_python(OnlineNumsReturn, await self._request(request))

    @API
    async def post_channels(
        self,
        *,
        guild_id: str,
        name: str,
        type: ChannelType | int,
        sub_type: ChannelSubType | int,
        position: int | None = None,
        parent_id: str | None = None,
        private_type: PrivateType | int | None = None,
        private_user_ids: list[str] | None = None,
        speak_permission: SpeakPermission | int | None = None,
        application_id: str | None = None,
    ) -> Channel:
        # 文档字段表 position 标非必填；不传由服务端追加到分组末尾；
        # 分组类型（ChannelType.GROUP）position 必须 >= 2（1 被未分组占用）
        if type == ChannelType.GROUP and position is not None and position < 2:
            raise ValueError("分组类型 position 必须 >= 2")
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath("guilds", guild_id, "channels"),
            json=exclude_none(
                {
                    "name": name,
                    "type": type,
                    "sub_type": sub_type,
                    "position": position,
                    "parent_id": parent_id,
                    "private_type": private_type,
                    "private_user_ids": private_user_ids,
                    "speak_permission": speak_permission,
                    "application_id": application_id,
                }
            ),
        )
        return type_validate_python(Channel, await self._request(request))

    @API
    async def patch_channel(
        self,
        *,
        channel_id: str,
        name: str | None = None,
        # 文档请求体未列出 type/sub_type，保留参数兼容旧调用，仅在显式传入时发送
        type: ChannelType | int | None = None,
        sub_type: ChannelSubType | int | None = None,
        position: int | None = None,
        parent_id: str | None = None,
        private_type: int | None = None,
        speak_permission: SpeakPermission | int | None = None,
    ) -> Channel:
        request = Request(
            "PATCH",
            self.adapter.get_api_base().joinpath("channels", channel_id),
            json=exclude_none(
                {
                    "name": name,
                    "type": type,
                    "sub_type": sub_type,
                    "position": position,
                    "parent_id": parent_id,
                    "private_type": private_type,
                    "speak_permission": speak_permission,
                }
            ),
        )
        return type_validate_python(Channel, await self._request(request))

    @API
    async def delete_channel(self, *, channel_id: str) -> None:
        request = Request(
            "DELETE",
            self.adapter.get_api_base().joinpath("channels", channel_id),
        )
        return await self._request(request)

    # Member API
    @API
    async def get_members(
        self,
        *,
        guild_id: str,
        after: str | None = None,
        limit: int | None = None,
    ) -> list[Member]:
        _validate_int_range(limit, name="limit", minimum=1, maximum=400)
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath("guilds", guild_id, "members"),
            params=exclude_none({"after": after, "limit": limit}),
        )
        return type_validate_python(list[Member], await self._request(request))

    @API
    async def get_role_members(
        self,
        *,
        guild_id: str,
        role_id: str,
        start_index: str | None = None,
        limit: int | None = None,
    ) -> GetRoleMembersReturn:
        _validate_int_range(limit, name="limit", minimum=1, maximum=400)
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath(
                "guilds", guild_id, "roles", role_id, "members"
            ),
            params=exclude_none({"start_index": start_index, "limit": limit}),
        )
        return type_validate_python(GetRoleMembersReturn, await self._request(request))

    @API
    async def get_member(self, *, guild_id: str, user_id: str) -> Member:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath(
                "guilds", guild_id, "members", user_id
            ),
        )
        return type_validate_python(Member, await self._request(request))

    @API
    async def delete_member(
        self,
        *,
        guild_id: str,
        user_id: str,
        add_blacklist: bool | None = None,
        delete_history_msg_days: Literal[-1, 0, 3, 7, 15, 30] | None = None,
    ) -> None:
        request = Request(
            "DELETE",
            self.adapter.get_api_base().joinpath(
                "guilds", guild_id, "members", user_id
            ),
            json=exclude_none(
                {
                    "add_blacklist": add_blacklist,
                    "delete_history_msg_days": delete_history_msg_days,
                }
            ),
        )
        return await self._request(request)

    # Role API
    @API
    async def get_guild_roles(self, *, guild_id: str) -> GetGuildRolesReturn:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath("guilds", guild_id, "roles"),
        )
        return type_validate_python(GetGuildRolesReturn, await self._request(request))

    @API
    async def post_guild_role(
        self,
        *,
        guild_id: str,
        name: str | None = None,
        color: int | None = None,
        hoist: bool | None = None,
    ) -> PostGuildRoleReturn:
        _validate_role_fields(name, color, hoist)
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath("guilds", guild_id, "roles"),
            json=exclude_none(
                {
                    "name": name,
                    "color": color,
                    "hoist": int(hoist) if hoist is not None else None,
                }
            ),
        )
        return type_validate_python(PostGuildRoleReturn, await self._request(request))

    @API
    async def patch_guild_role(
        self,
        *,
        guild_id: str,
        role_id: str,
        name: str | None = None,
        color: int | None = None,
        hoist: bool | None = None,
    ) -> PatchGuildRoleReturn:
        _validate_role_fields(name, color, hoist)
        request = Request(
            "PATCH",
            self.adapter.get_api_base().joinpath("guilds", guild_id, "roles", role_id),
            json=exclude_none(
                {
                    "name": name,
                    "color": color,
                    "hoist": int(hoist) if hoist is not None else None,
                }
            ),
        )
        return type_validate_python(PatchGuildRoleReturn, await self._request(request))

    @API
    async def delete_guild_role(self, *, guild_id: str, role_id: str) -> None:
        request = Request(
            "DELETE",
            self.adapter.get_api_base().joinpath("guilds", guild_id, "roles", role_id),
        )
        return await self._request(request)

    @API
    async def put_guild_member_role(
        self,
        *,
        guild_id: str,
        role_id: str,
        user_id: str,
        channel_id: str | None = None,
    ) -> None:
        _validate_member_role_channel(role_id, channel_id)
        request = Request(
            "PUT",
            self.adapter.get_api_base().joinpath(
                "guilds", guild_id, "members", user_id, "roles", role_id
            ),
            json={"channel": {"id": channel_id}} if channel_id is not None else None,
        )
        return await self._request(request)

    @API
    async def delete_guild_member_role(
        self,
        *,
        guild_id: str,
        role_id: str,
        user_id: str,
        channel_id: str | None = None,
    ) -> None:
        _validate_member_role_channel(role_id, channel_id)
        request = Request(
            "DELETE",
            self.adapter.get_api_base().joinpath(
                "guilds", guild_id, "members", user_id, "roles", role_id
            ),
            json={"channel": {"id": channel_id}} if channel_id is not None else None,
        )
        return await self._request(request)

    # Permission API
    @API
    async def get_channel_permissions(
        self, *, channel_id: str, user_id: str
    ) -> ChannelPermissions:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath(
                "channels", channel_id, "members", user_id, "permissions"
            ),
        )
        return type_validate_python(ChannelPermissions, await self._request(request))

    @API
    async def put_channel_permissions(
        self,
        *,
        channel_id: str,
        user_id: str,
        add: int | None = None,
        remove: int | None = None,
    ) -> None:
        request = Request(
            "PUT",
            self.adapter.get_api_base().joinpath(
                "channels", channel_id, "members", user_id, "permissions"
            ),
            json=exclude_none(
                {"add": _str_or_none(add), "remove": _str_or_none(remove)}
            ),
        )
        return await self._request(request)

    @API
    async def get_channel_roles_permissions(
        self, *, channel_id: str, role_id: str
    ) -> ChannelPermissions:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath(
                "channels", channel_id, "roles", role_id, "permissions"
            ),
        )
        return type_validate_python(ChannelPermissions, await self._request(request))

    @API
    async def put_channel_roles_permissions(
        self,
        *,
        channel_id: str,
        role_id: str,
        add: int | None = None,
        remove: int | None = None,
    ) -> None:
        request = Request(
            "PUT",
            self.adapter.get_api_base().joinpath(
                "channels", channel_id, "roles", role_id, "permissions"
            ),
            json=exclude_none(
                {"add": _str_or_none(add), "remove": _str_or_none(remove)}
            ),
        )
        return await self._request(request)

    # Message API
    @API
    async def get_message_of_id(
        self, *, channel_id: str, message_id: str
    ) -> GuildMessage:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath(
                "channels", channel_id, "messages", message_id
            ),
        )
        result = await self._request(request)
        if isinstance(result, dict) and "message" in result:
            result = result["message"]
        return type_validate_python(GuildMessage, result)

    @staticmethod
    def _parse_send_message(data: dict[str, Any]) -> dict[str, Any]:
        data = exclude_none(data)
        data = {
            k: model_dump(v, exclude_none=True) if isinstance(v, BaseModel) else v
            for k, v in data.items()
        }
        if file_image := data.pop("file_image", None):
            # 使用 multipart/form-data
            multipart_files: dict[str, Any] = {"file_image": ("file_image", file_image)}
            multipart_data: dict[str, Any] = {}
            for k, v in data.items():
                if isinstance(v, (dict, list)):
                    # 当字段类型为对象或数组时需要将字段序列化为 JSON 字符串后进行调用
                    # https://bot.q.qq.com/wiki/develop/api/openapi/message/post_messages.html#content-type
                    multipart_files[k] = (
                        k,
                        json.dumps({k: v}).encode("utf-8"),
                        "application/json",
                    )
                else:
                    multipart_data[k] = v
            params = {"files": multipart_files, "data": multipart_data}
        else:
            params = {"json": data}
        return params

    @staticmethod
    def _check_guild_message_content(
        *,
        content: str | None,
        embed: MessageEmbed | None,
        ark: MessageArk | None,
        image: str | None,
        file_image: bytes | IO[bytes] | None,
        markdown: MessageMarkdown | None,
    ) -> None:
        has_image = image is not None and bool(image.strip())
        has_file_image = file_image is not None and not (
            isinstance(file_image, bytes) and not file_image
        )
        if not (
            (content is not None and content.strip())
            or embed is not None
            or ark is not None
            or has_image
            or has_file_image
            or markdown is not None
        ):
            raise MessageSegmentConflict("子频道/DMS 消息至少需要一个内容字段")

    @staticmethod
    def _prepare_guild_message_params(
        *,
        content: str | None = None,
        embed: MessageEmbed | None = None,
        ark: MessageArk | None = None,
        message_reference: MessageReference | None = None,
        image: str | None = None,
        file_image: bytes | IO[bytes] | None = None,
        markdown: MessageMarkdown | None = None,
        msg_id: str | None = None,
        event_id: str | None = None,
        keyboard: MessageKeyboard | None = None,
    ) -> dict[str, Any]:
        Bot._check_guild_message_content(
            content=content,
            embed=embed,
            ark=ark,
            image=image,
            file_image=file_image,
            markdown=markdown,
        )
        data = {
            "content": content,
            "embed": embed,
            "ark": ark,
            "message_reference": message_reference,
            "image": image,
            "file_image": file_image,
            "markdown": markdown,
            "msg_id": msg_id,
            "event_id": event_id,
            "keyboard": keyboard,
        }
        return Bot._parse_send_message(data)

    @API
    async def post_messages(
        self,
        *,
        channel_id: str,
        content: str | None = None,
        embed: MessageEmbed | None = None,
        ark: MessageArk | None = None,
        message_reference: MessageReference | None = None,
        image: str | None = None,
        file_image: bytes | IO[bytes] | None = None,
        markdown: MessageMarkdown | None = None,
        msg_id: str | None = None,
        event_id: str | None = None,
        keyboard: MessageKeyboard | None = None,
    ) -> GuildMessage:
        params = self._prepare_guild_message_params(
            content=content,
            embed=embed,
            ark=ark,
            message_reference=message_reference,
            image=image,
            file_image=file_image,
            markdown=markdown,
            msg_id=msg_id,
            event_id=event_id,
            keyboard=keyboard,
        )
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath("channels", channel_id, "messages"),
            **params,
        )
        return type_validate_python(GuildMessage, await self._request(request))

    @API
    async def delete_message(
        self,
        *,
        channel_id: str,
        message_id: str,
        hidetip: bool | None = None,
    ) -> None:
        request = Request(
            "DELETE",
            self.adapter.get_api_base().joinpath(
                "channels", channel_id, "messages", message_id
            ),
            params={"hidetip": str(hidetip).lower()} if hidetip is not None else None,
        )
        return await self._request(request)

    # Message Setting API
    @API
    async def get_message_setting(self, *, guild_id: str) -> MessageSetting:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath(
                "guilds", guild_id, "message", "setting"
            ),
        )
        return type_validate_python(MessageSetting, await self._request(request))

    # DMS API
    @API
    async def post_dms(self, *, recipient_id: str, source_guild_id: str) -> DMS:
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath("users", "@me", "dms"),
            json=exclude_none(
                {"recipient_id": recipient_id, "source_guild_id": source_guild_id}
            ),
        )
        return type_validate_python(DMS, await self._request(request))

    @API
    async def post_dms_messages(
        self,
        *,
        guild_id: str,
        content: str | None = None,
        embed: MessageEmbed | None = None,
        ark: MessageArk | None = None,
        message_reference: MessageReference | None = None,
        image: str | None = None,
        file_image: bytes | IO[bytes] | None = None,
        markdown: MessageMarkdown | None = None,
        msg_id: str | None = None,
        event_id: str | None = None,
        keyboard: MessageKeyboard | None = None,
    ) -> GuildMessage:
        params = self._prepare_guild_message_params(
            content=content,
            embed=embed,
            ark=ark,
            message_reference=message_reference,
            image=image,
            file_image=file_image,
            markdown=markdown,
            msg_id=msg_id,
            event_id=event_id,
            keyboard=keyboard,
        )
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath("dms", guild_id, "messages"),
            **params,
        )
        return type_validate_python(GuildMessage, await self._request(request))

    @API
    async def delete_dms_message(
        self, *, guild_id: str, message_id: str, hidetip: bool | None = None
    ) -> None:
        request = Request(
            "DELETE",
            self.adapter.get_api_base().joinpath(
                "dms", guild_id, "messages", message_id
            ),
            params={"hidetip": str(hidetip).lower()} if hidetip is not None else None,
        )
        return await self._request(request)

    # Mute API
    @API
    async def patch_guild_mute(
        self,
        *,
        guild_id: str,
        mute_end_timestamp: int | datetime | None = None,
        mute_seconds: int | timedelta | None = None,
    ) -> None:
        if isinstance(mute_end_timestamp, datetime):
            mute_end_timestamp = int(mute_end_timestamp.timestamp())

        if isinstance(mute_seconds, timedelta):
            mute_seconds = int(mute_seconds.total_seconds())

        request = Request(
            "PATCH",
            self.adapter.get_api_base().joinpath("guilds", guild_id, "mute"),
            json=exclude_none(
                {
                    "mute_end_timestamp": _str_or_none(mute_end_timestamp),
                    "mute_seconds": _str_or_none(mute_seconds),
                }
            ),
        )
        return await self._request(request)

    @API
    async def patch_guild_member_mute(
        self,
        *,
        guild_id: str,
        user_id: str,
        mute_end_timestamp: int | datetime | None = None,
        mute_seconds: int | timedelta | None = None,
    ) -> None:
        if isinstance(mute_end_timestamp, datetime):
            mute_end_timestamp = int(mute_end_timestamp.timestamp())

        if isinstance(mute_seconds, timedelta):
            mute_seconds = int(mute_seconds.total_seconds())

        request = Request(
            "PATCH",
            self.adapter.get_api_base().joinpath(
                "guilds", guild_id, "members", user_id, "mute"
            ),
            json=exclude_none(
                {
                    "mute_end_timestamp": _str_or_none(mute_end_timestamp),
                    "mute_seconds": _str_or_none(mute_seconds),
                }
            ),
        )
        return await self._request(request)

    @API
    async def patch_guild_mute_multi_member(
        self,
        *,
        guild_id: str,
        user_ids: list[str],
        mute_end_timestamp: int | datetime | None = None,
        mute_seconds: int | timedelta | None = None,
    ) -> BatchMuteReturn:
        if isinstance(mute_end_timestamp, datetime):
            mute_end_timestamp = int(mute_end_timestamp.timestamp())

        if isinstance(mute_seconds, timedelta):
            mute_seconds = int(mute_seconds.total_seconds())

        request = Request(
            "PATCH",
            self.adapter.get_api_base().joinpath("guilds", guild_id, "mute"),
            json=exclude_none(
                {
                    "user_ids": user_ids,
                    "mute_end_timestamp": _str_or_none(mute_end_timestamp),
                    "mute_seconds": _str_or_none(mute_seconds),
                }
            ),
        )
        return type_validate_python(BatchMuteReturn, await self._request(request))

    # Announce API
    @API
    async def post_guild_announces(
        self,
        *,
        guild_id: str,
        message_id: str | None = None,
        channel_id: str | None = None,
        announces_type: int | None = None,
        recommend_channels: list[RecommendChannel] | None = None,
    ) -> Announces:
        """创建频道公告（文档已标记【已下线】，仅作历史兼容保留）。"""
        if message_id and not channel_id:
            raise ValueError("message_id 有值时 channel_id 必填")
        if recommend_channels is not None and len(recommend_channels) > 3:
            raise ValueError("recommend_channels 最多 3 个")
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath("guilds", guild_id, "announces"),
            json=exclude_none(
                {
                    "message_id": message_id,
                    "channel_id": channel_id,
                    "announces_type": announces_type,
                    "recommend_channels": (
                        [model_dump(r, exclude_none=True) for r in recommend_channels]
                        if recommend_channels is not None
                        else None
                    ),
                }
            ),
        )
        return type_validate_python(Announces, await self._request(request))

    @API
    async def delete_guild_announces(self, *, guild_id: str, message_id: str) -> None:
        """删除频道公告（文档已标记【已下线】，仅作历史兼容保留）。"""
        request = Request(
            "DELETE",
            self.adapter.get_api_base().joinpath(
                "guilds", guild_id, "announces", message_id
            ),
        )
        return await self._request(request)

    @API
    async def post_channel_announces(
        self, *, channel_id: str, message_id: str
    ) -> Announces:
        """创建子频道公告（2022-03-15 后废弃，仅作历史兼容保留）。"""
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath("channels", channel_id, "announces"),
            json={"message_id": message_id},
        )
        return type_validate_python(Announces, await self._request(request))

    @API
    async def delete_channel_announces(
        self, *, channel_id: str, message_id: str
    ) -> None:
        """删除子频道公告（2022-03-15 后废弃，仅作历史兼容保留）。"""
        request = Request(
            "DELETE",
            self.adapter.get_api_base().joinpath(
                "channels", channel_id, "announces", message_id
            ),
        )
        return await self._request(request)

    # Pins API
    @API
    async def put_pins_message(
        self, *, channel_id: str, message_id: str
    ) -> PinsMessage:
        request = Request(
            "PUT",
            self.adapter.get_api_base().joinpath(
                "channels", channel_id, "pins", message_id
            ),
        )
        return type_validate_python(PinsMessage, await self._request(request))

    @API
    async def delete_pins_message(self, *, channel_id: str, message_id: str) -> None:
        request = Request(
            "DELETE",
            self.adapter.get_api_base().joinpath(
                "channels", channel_id, "pins", message_id
            ),
        )
        return await self._request(request)

    @API
    async def get_pins_message(self, *, channel_id: str) -> PinsMessage:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath("channels", channel_id, "pins"),
        )
        return type_validate_python(PinsMessage, await self._request(request))

    # Schedule API（文档 2026-12-23 已标记【已下线】，以下接口仅作历史兼容保留）
    @API
    async def get_schedules(
        self, *, channel_id: str, since: int | datetime | None = None
    ) -> list[Schedule]:
        """获取频道日程列表（文档 2026-12-23 已标记【已下线】，仅作历史兼容保留）。"""
        # 文档示例与 Tencent botpy 都用 GET + JSON body 传 since，非 query。
        if isinstance(since, datetime):
            since = int(since.timestamp() * 1000)

        request = Request(
            "GET",
            self.adapter.get_api_base() / f"channels/{channel_id}/schedules",
            json=exclude_none({"since": since}),
        )
        return type_validate_python(list[Schedule], await self._request(request))

    @API
    async def get_schedule(self, *, channel_id: str, schedule_id: str) -> Schedule:
        """获取频道日程详情（文档 2026-12-23 已标记【已下线】，仅作历史兼容保留）。"""
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath(
                "channels", channel_id, "schedules", schedule_id
            ),
        )
        return type_validate_python(Schedule, await self._request(request))

    @API
    async def post_schedule(
        self,
        *,
        channel_id: str,
        name: str,
        description: str | None = None,
        start_timestamp: int | datetime,
        end_timestamp: int | datetime,
        jump_channel_id: str | None = None,
        remind_type: RemindType | int,
    ) -> Schedule:
        """创建频道日程（文档 2026-12-23 已标记【已下线】，仅作历史兼容保留）。"""
        if isinstance(start_timestamp, datetime):
            start_timestamp = int(start_timestamp.timestamp() * 1000)

        if isinstance(end_timestamp, datetime):
            end_timestamp = int(end_timestamp.timestamp() * 1000)

        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath("channels", channel_id, "schedules"),
            json={
                "schedule": exclude_none(
                    {
                        "name": name,
                        "description": description,
                        "start_timestamp": _str_or_none(start_timestamp),
                        "end_timestamp": _str_or_none(end_timestamp),
                        "jump_channel_id": _str_or_none(jump_channel_id),
                        "remind_type": _str_or_none(remind_type),
                    }
                )
            },
        )
        return type_validate_python(Schedule, await self._request(request))

    @API
    async def patch_schedule(
        self,
        *,
        channel_id: str,
        schedule_id: str,
        name: str | None = None,
        description: str | None = None,
        start_timestamp: int | datetime | None = None,
        end_timestamp: int | datetime | None = None,
        jump_channel_id: str | None = None,
        remind_type: RemindType | int | None = None,
    ) -> Schedule:
        """修改频道日程（文档 2026-12-23 已标记【已下线】，仅作历史兼容保留）。"""
        if isinstance(start_timestamp, datetime):
            start_timestamp = int(start_timestamp.timestamp() * 1000)

        if isinstance(end_timestamp, datetime):
            end_timestamp = int(end_timestamp.timestamp() * 1000)

        request = Request(
            "PATCH",
            self.adapter.get_api_base().joinpath(
                "channels", channel_id, "schedules", schedule_id
            ),
            json={
                "schedule": exclude_none(
                    {
                        "name": name,
                        "description": description,
                        "start_timestamp": _str_or_none(start_timestamp),
                        "end_timestamp": _str_or_none(end_timestamp),
                        "jump_channel_id": _str_or_none(jump_channel_id),
                        "remind_type": _str_or_none(remind_type),
                    }
                )
            },
        )
        return type_validate_python(Schedule, await self._request(request))

    @API
    async def delete_schedule(self, *, channel_id: str, schedule_id: str) -> None:
        """删除频道日程（文档 2026-12-23 已标记【已下线】，仅作历史兼容保留）。"""
        request = Request(
            "DELETE",
            self.adapter.get_api_base().joinpath(
                "channels", channel_id, "schedules", schedule_id
            ),
        )
        return await self._request(request)

    @API
    async def put_message_reaction(
        self, *, channel_id: str, message_id: str, type: EmojiType | int, id: str
    ) -> None:
        request = Request(
            "PUT",
            self.adapter.get_api_base().joinpath(
                "channels",
                channel_id,
                "messages",
                message_id,
                "reactions",
                _stringify(type),
                id,
            ),
        )
        return await self._request(request)

    @API
    async def delete_own_message_reaction(
        self, *, channel_id: str, message_id: str, type: EmojiType | int, id: str
    ) -> None:
        request = Request(
            "DELETE",
            self.adapter.get_api_base().joinpath(
                "channels",
                channel_id,
                "messages",
                message_id,
                "reactions",
                _stringify(type),
                id,
            ),
        )
        return await self._request(request)

    @API
    async def get_reaction_users(
        self,
        *,
        channel_id: str,
        message_id: str,
        type: EmojiType | int,
        id: str,
        cookie: str | None = None,
        limit: int | None = None,
    ) -> GetReactionUsersReturn:
        _validate_int_range(limit, name="limit", minimum=1, maximum=50)
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath(
                "channels",
                channel_id,
                "messages",
                message_id,
                "reactions",
                _stringify(type),
                id,
            ),
            # 文档：limit 只在首次请求（未携带 cookie）时设置
            params=exclude_none(
                {"cookie": cookie, "limit": limit if not cookie else None}
            ),
        )
        return type_validate_python(
            GetReactionUsersReturn, await self._request(request)
        )

    # Audio API
    @API
    async def audio_control(
        self,
        *,
        channel_id: str,
        audio_url: str | None = None,
        text: str | None = None,
        status: AudioStatus | int,
    ) -> dict[Never, Never]:
        if status == AudioStatus.START and not audio_url:
            raise ValueError("status=0（开始播放）时必须提供 audio_url")
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath("channels", channel_id, "audio"),
            json=model_dump(
                AudioControl(audio_url=audio_url, text=text, status=status),
                exclude_none=True,
            ),
        )
        return await self._request(request)

    @API
    async def put_mic(self, *, channel_id: str) -> dict[Never, Never]:
        request = Request(
            "PUT",
            self.adapter.get_api_base().joinpath("channels", channel_id, "mic"),
        )
        return await self._request(request)

    @API
    async def delete_mic(self, *, channel_id: str) -> dict[Never, Never]:
        request = Request(
            "DELETE",
            self.adapter.get_api_base().joinpath("channels", channel_id, "mic"),
        )
        return await self._request(request)

    # Forum API
    @API
    async def get_threads_list(self, *, channel_id: str) -> GetThreadsListReturn:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath("channels", channel_id, "threads"),
        )
        return type_validate_python(GetThreadsListReturn, await self._request(request))

    @API
    async def get_thread(self, *, channel_id: str, thread_id: str) -> GetThreadReturn:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath(
                "channels", channel_id, "threads", thread_id
            ),
        )
        return type_validate_python(GetThreadReturn, await self._request(request))

    @overload
    async def put_thread(
        self,
        *,
        channel_id: str,
        title: str,
        content: str,
        format: Literal[1, 2, 3],
    ) -> PutThreadReturn: ...

    @overload
    async def put_thread(
        self,
        *,
        channel_id: str,
        title: str,
        content: RichText,
        format: Literal[4],
    ) -> PutThreadReturn: ...

    @API
    async def put_thread(
        self,
        *,
        channel_id: str,
        title: str,
        content: str | RichText,
        format: Literal[1, 2, 3, 4],
    ) -> PutThreadReturn:
        request = Request(
            "PUT",
            self.adapter.get_api_base().joinpath("channels", channel_id, "threads"),
            json=exclude_none(
                {
                    "title": title,
                    "content": (
                        json.dumps(model_dump(content, exclude_none=True))
                        if isinstance(content, RichText)
                        else content
                    ),
                    "format": format,
                }
            ),
        )
        return type_validate_python(PutThreadReturn, await self._request(request))

    @API
    async def delete_thread(self, *, channel_id: str, thread_id: str) -> None:
        request = Request(
            "DELETE",
            self.adapter.get_api_base().joinpath(
                "channels", channel_id, "threads", thread_id
            ),
        )
        return await self._request(request)

    # API Permission API
    @API
    async def get_guild_api_permission(
        self, *, guild_id: str
    ) -> GetGuildAPIPermissionReturn:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath("guilds", guild_id, "api_permission"),
        )
        return type_validate_python(
            GetGuildAPIPermissionReturn, await self._request(request)
        )

    @API
    async def post_api_permission_demand(
        self,
        *,
        guild_id: str,
        channel_id: str,
        api_identify: APIPermissionDemandIdentify,
        desc: str,
    ) -> APIPermissionDemand:
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath(
                "guilds", guild_id, "api_permission", "demand"
            ),
            json=exclude_none(
                {
                    "channel_id": channel_id,
                    "api_identify": model_dump(api_identify, exclude_none=True),
                    "desc": desc,
                }
            ),
        )
        return type_validate_python(APIPermissionDemand, await self._request(request))

    # WebSocket API
    @API
    async def url_get(self) -> UrlGetReturn:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath("gateway"),
        )
        return type_validate_python(UrlGetReturn, await self._request(request))

    @API
    async def shard_url_get(self) -> ShardUrlGetReturn:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath("gateway", "bot"),
        )
        return type_validate_python(ShardUrlGetReturn, await self._request(request))

    # Interaction API
    @API
    async def put_interaction(
        self, *, interaction_id: str, code: Literal[0, 1, 2, 3, 4, 5] | None = None
    ) -> None:
        request = Request(
            "PUT",
            self.adapter.get_api_base().joinpath("interactions", interaction_id),
            json=exclude_none({"code": code}),
        )
        return await self._request(request)

    # C2C API
    @API
    async def post_c2c_messages(
        self,
        *,
        openid: str,
        # 文档只列 0/2/6/7/8；1/3/4 为历史兼容（3 仍用于 ark）
        msg_type: QQMessageType,
        content: str | None = None,
        markdown: MessageMarkdown | None = None,
        keyboard: MessageKeyboard | None = None,
        media: Media | None = None,
        ark: MessageArk | None = None,
        embed: MessageEmbed | None = None,
        image: None = None,
        message_reference: MessageReference | None = None,
        stream: MessageStream | None = None,
        prompt_keyboard: MessagePromptKeyboard | None = None,
        action_button: MessageActionButton | None = None,
        card: MessageCard | None = None,
        input_notify: InputNotify | None = None,
        suggest_prompt: list[SuggestPrompt] | None = None,
        is_wakeup: bool | None = None,
        event_id: str | None = None,
        msg_id: str | None = None,
        msg_seq: int | None = None,
        timestamp: int | datetime | None = None,
    ) -> PostC2CMessagesReturn:
        # stream/prompt_keyboard/action_button/image 未列入当前文档字段表，
        # 按接口实测保留；timestamp 文档请求表未列，仅在调用方显式传入时发送
        # tmp fix. content must not be none if sending media
        # if media is not None and not content:
        #    content = " "

        if isinstance(timestamp, datetime):
            timestamp = int(timestamp.timestamp())

        _validate_msg_target(msg_id, event_id)
        _validate_c2c_options(
            msg_type=msg_type,
            msg_id=msg_id,
            event_id=event_id,
            is_wakeup=is_wakeup,
            suggest_prompt=suggest_prompt,
        )
        suggest_json = _dump_suggest_prompt(suggest_prompt)

        json_data = exclude_none(
            {
                "msg_type": msg_type,
                "content": content,
                "markdown": (
                    model_dump(markdown, exclude_none=True)
                    if markdown is not None
                    else None
                ),
                "keyboard": (
                    model_dump(keyboard, exclude_none=True)
                    if keyboard is not None
                    else None
                ),
                "media": (
                    model_dump(media, exclude_none=True) if media is not None else None
                ),
                "ark": (
                    model_dump(ark, exclude_none=True) if ark is not None else None
                ),
                "embed": (
                    model_dump(embed, exclude_none=True) if embed is not None else None
                ),
                "image": image,
                "message_reference": (
                    model_dump(message_reference, exclude_none=True)
                    if message_reference is not None
                    else None
                ),
                "stream": (
                    model_dump(stream, exclude_none=True, exclude_unset=True)
                    if stream is not None
                    else None
                ),
                "prompt_keyboard": (
                    model_dump(prompt_keyboard, exclude_none=True, exclude_unset=True)
                    if prompt_keyboard is not None
                    else None
                ),
                "action_button": (
                    model_dump(action_button, exclude_none=True)
                    if action_button is not None
                    else None
                ),
                "card": (
                    model_dump(card, exclude_none=True) if card is not None else None
                ),
                "input_notify": (
                    model_dump(input_notify, exclude_none=True)
                    if input_notify is not None
                    else None
                ),
                "suggest_prompt": suggest_json,
                "is_wakeup": is_wakeup,
                "event_id": event_id,
                "msg_id": msg_id,
                "msg_seq": msg_seq,
                # 文档请求字段表未列出 timestamp，仅在显式传入时发送
                "timestamp": timestamp,
            }
        )
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath("v2", "users", openid, "messages"),
            json=json_data,
        )
        return type_validate_python(PostC2CMessagesReturn, await self._request(request))

    @API
    async def post_c2c_files(
        self,
        *,
        openid: str,
        file_type: Literal[1, 2, 3, 4] | None = None,
        url: str | None = None,
        srv_send_msg: bool = True,
        file_data: str | bytes | None = None,
        file_name: str | None = None,
        upload_id: str | None = None,
    ) -> PostC2CFilesReturn:
        _validate_file_upload(
            file_type=file_type,
            url=url,
            file_data=file_data,
            file_name=file_name,
            upload_id=upload_id,
            is_group=False,
        )
        if isinstance(file_data, bytes):
            file_data = b64encode(file_data).decode()

        if upload_id is not None:
            data = exclude_none(
                {
                    "upload_id": upload_id,
                    "file_name": file_name,
                    "file_type": file_type,
                    "srv_send_msg": srv_send_msg,
                }
            )
        else:
            data = exclude_none(
                {
                    "file_type": file_type,
                    "url": url,
                    "srv_send_msg": srv_send_msg,
                    "file_data": file_data,
                    "file_name": file_name,
                }
            )

        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath("v2", "users", openid, "files"),
            json=data,
        )
        return type_validate_python(PostC2CFilesReturn, await self._request(request))

    async def post_c2c_upload(
        self,
        openid: str,
        file_type: Literal[1, 2, 3, 4],
        file_name: str,
        file_data: bytes,
        srv_send_msg: bool = True,
    ) -> PostC2CFilesReturn:
        prepare = await self.post_c2c_upload_prepare(
            openid=openid,
            file_type=file_type,
            file_name=file_name,
            file_size=len(file_data),
            md5=hashlib.md5(file_data).hexdigest(),
            sha1=hashlib.sha1(file_data).hexdigest(),
            md5_10m=hashlib.md5(file_data[:MD5_10M_BYTES]).hexdigest(),
        )
        await self._upload_parts(
            prepare,
            file_data,
            lambda index, url, data, semaphore, config: self._upload_part(
                prepare.upload_id,
                index,
                url,
                data,
                lambda **kwargs: self.post_c2c_upload_part_finish(
                    openid=openid, **kwargs
                ),
                semaphore,
                upload_config=config,
            ),
        )
        return await _retry_upload_call(
            lambda: self.post_c2c_files(
                openid=openid,
                file_type=file_type,
                srv_send_msg=srv_send_msg,
                upload_id=prepare.upload_id,
                file_name=file_name,
            ),
            upload_config=prepare.upload_config,
            operation="c2c files merge",
        )

    async def _upload_part(
        self,
        upload_id: str,
        index: int,
        presigned_url: str,
        data: bytes,
        finish: Callable[..., Awaitable[None]],
        semaphore: asyncio.Semaphore | None = None,
        *,
        upload_config: UploadConfig,
    ) -> None:
        async with semaphore or nullcontext():
            await _retry_upload_call(
                lambda: self.put_upload_part(presigned_url=presigned_url, data=data),
                upload_config=upload_config,
                operation=f"part {index} PUT",
            )
            md5 = hashlib.md5(data).hexdigest()
            await _retry_upload_call(
                lambda: finish(
                    upload_id=upload_id,
                    part_index=index,
                    block_size=len(data),
                    md5=md5,
                ),
                upload_config=upload_config,
                operation=f"part {index} finish",
            )

    @staticmethod
    async def _upload_parts(
        prepare: PostC2CFilesPrepareReturn | PostGroupFilesPrepareReturn,
        file_data: bytes,
        make_part: Callable[
            [int, str, bytes, asyncio.Semaphore, UploadConfig], Awaitable[None]
        ],
    ) -> None:
        chunks = _slice_upload_parts(prepare, file_data)
        semaphore = asyncio.Semaphore(max(prepare.upload_config.concurrency, 1))
        tasks: list[asyncio.Task[None]] = []
        try:
            for index, presigned_url, chunk in chunks:
                tasks.append(
                    asyncio.create_task(
                        make_part(
                            index,
                            presigned_url,
                            chunk,
                            semaphore,
                            prepare.upload_config,
                        )
                    )
                )
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)

    @API
    async def post_c2c_upload_prepare(
        self,
        *,
        openid: str,
        file_type: Literal[1, 2, 3, 4],
        file_name: str,
        file_size: int,
        md5: str,
        sha1: str,
        md5_10m: str,
    ) -> PostC2CFilesPrepareReturn:
        _validate_prepare_file(file_type, file_name, is_group=False)
        if file_size > FILE_MAX_SIZE:
            raise ValueError(
                f"文件不能超过 {FILE_MAX_SIZE} 字节，当前为 {file_size} 字节"
            )
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath(
                "v2", "users", openid, "upload_prepare"
            ),
            json={
                "file_type": file_type,
                "file_name": file_name,
                "file_size": str(file_size),
                "md5": md5,
                "sha1": sha1,
                "md5_10m": md5_10m,
            },
        )
        return type_validate_python(
            PostC2CFilesPrepareReturn,
            await _retry_upload_call(
                lambda: self._request(request),
                upload_config=UploadConfig(),
                operation="c2c upload prepare",
            ),
        )

    @API
    async def put_upload_part(self, *, presigned_url: str, data: bytes) -> None:
        request = Request("PUT", presigned_url, content=data)
        return await self._request(request, with_auth=False)

    @API
    async def post_c2c_upload_part_finish(
        self, *, openid: str, upload_id: str, part_index: int, block_size: int, md5: str
    ) -> None:
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath(
                "v2", "users", openid, "upload_part_finish"
            ),
            json={
                "upload_id": upload_id,
                "part_index": part_index,
                "block_size": str(block_size),
                "md5": md5,
            },
        )
        return await self._request(request)

    # Media material API
    @API
    async def post_media_image_prepare(
        self,
        *,
        file_name: str,
        file_size: int,
        content_type: MediaImageContentType,
        md5: str,
        sha1: str,
    ) -> MediaImagePrepareReturn:
        if file_size > MEDIA_IMAGE_MAX_SIZE:
            raise ValueError(
                f"素材图片不能超过 {MEDIA_IMAGE_MAX_SIZE} 字节，当前为 {file_size} 字节"
            )
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath("v2", "media-images", "prepare"),
            json={
                "file_name": file_name,
                "file_size": file_size,
                "content_type": content_type,
                "md5": md5,
                "sha1": sha1,
            },
        )
        return type_validate_python(
            MediaImagePrepareReturn, await self._request(request)
        )

    @API
    async def put_media_image(
        self,
        *,
        presigned_url: str,
        data: bytes,
        content_type: MediaImageContentType,
    ) -> str | None:
        request = Request(
            "PUT",
            presigned_url,
            headers={"Content-Type": content_type},
            content=data,
        )
        response = await self._request(request, return_response=True, with_auth=False)
        etag = response.headers.get("ETag")
        return etag.strip('"') if etag else None

    @API
    async def post_media_image_complete(
        self, *, upload_id: str, md5: str
    ) -> MediaImageCompleteReturn:
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath("v2", "media-images", "complete"),
            json={"upload_id": upload_id, "md5": md5},
        )
        return type_validate_python(
            MediaImageCompleteReturn, await self._request(request)
        )

    @API
    async def get_media_images(
        self, *, cursor: str | None = None
    ) -> MediaImageListReturn:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath("v2", "media-images"),
            params=exclude_none({"cursor": cursor}),
        )
        return type_validate_python(MediaImageListReturn, await self._request(request))

    @API
    async def delete_media_image(self, *, image_id: str) -> None:
        request = Request(
            "DELETE",
            self.adapter.get_api_base().joinpath(
                "v2", "media-images", image_id, "delete"
            ),
        )
        return await self._request(request)

    async def upload_media_image(
        self,
        *,
        file_name: str,
        content_type: MediaImageContentType,
        data: bytes,
    ) -> MediaImageCompleteReturn:
        """完整上传一张素材图片，返回可写入 Markdown 的 qqbot-media URL。"""
        if len(data) > MEDIA_IMAGE_MAX_SIZE:
            raise ValueError(
                f"素材图片不能超过 {MEDIA_IMAGE_MAX_SIZE} 字节，当前为 {len(data)} 字节"
            )
        expected_content_type = MEDIA_IMAGE_CONTENT_TYPE_BY_SUFFIX.get(
            Path(file_name).suffix.lower()
        )
        if expected_content_type is None:
            raise ValueError(
                "素材图片扩展名必须为 .png/.jpeg/.gif/.webp，"
                f"当前为 {Path(file_name).suffix or '(无扩展名)'}"
            )
        if expected_content_type != content_type:
            raise ValueError(
                f"扩展名 {Path(file_name).suffix} 与 content_type "
                f"{content_type} 不一致，应为 {expected_content_type}"
            )
        prepare = await self.post_media_image_prepare(
            file_name=file_name,
            file_size=len(data),
            content_type=content_type,
            md5=hashlib.md5(data).hexdigest(),
            sha1=hashlib.sha1(data).hexdigest(),
        )
        etag = await self.put_media_image(
            presigned_url=prepare.presigned_url,
            data=data,
            content_type=content_type,
        )
        return await self.post_media_image_complete(
            upload_id=prepare.upload_id,
            md5=etag or hashlib.md5(data).hexdigest(),
        )

    @API
    async def delete_c2c_message(self, *, openid: str, message_id: str) -> None:
        request = Request(
            "DELETE",
            self.adapter.get_api_base().joinpath(
                "v2", "users", openid, "messages", message_id
            ),
        )
        return await self._request(request)

    @API
    async def get_user_info(self, *, user_openid: str) -> UserInfoReturn:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath("v2", "users", user_openid, "info"),
        )
        return type_validate_python(UserInfoReturn, await self._request(request))

    @API
    async def post_stream_messages(
        self,
        *,
        openid: str,
        content_raw: str,
        index: int,
        input_state: Literal[1, 10, 11, 20],
        content_type: Literal["text", "markdown"] = "markdown",
        input_mode: Literal["append", "replace"] = "append",
        stream_msg_id: str | None = None,
        reset: bool | None = None,
        suggest_prompt: list[SuggestPrompt] | None = None,
        event_id: str | None = None,
        msg_id: str | None = None,
        msg_seq: int | None = None,
        is_wakeup: bool | None = None,
    ) -> PostStreamMessagesReturn:
        """流式发送单聊消息，每个分片使用相同的 stream_msg_id。"""
        _validate_msg_target(msg_id, event_id)
        _check_suggest_prompt_count(suggest_prompt)
        suggest_json = _dump_suggest_prompt(suggest_prompt)
        if suggest_json is not None and input_state != STREAM_STATE_COMPLETE:
            raise ValueError(
                f"suggest_prompt 只能在状态为 {STREAM_STATE_COMPLETE} 的消息中携带"
            )
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath(
                "v2", "users", openid, "stream_messages"
            ),
            json=exclude_none(
                {
                    "input_mode": input_mode,
                    "input_state": input_state,
                    "index": index,
                    "content_type": content_type,
                    "content_raw": content_raw,
                    "suggest_prompt": suggest_json,
                    "event_id": event_id,
                    "msg_id": msg_id,
                    "stream_msg_id": stream_msg_id,
                    "msg_seq": msg_seq,
                    "is_wakeup": is_wakeup,
                    # reset 未列入当前文档请求字段表，仅在显式设置时透传
                    "reset": reset,
                }
            ),
        )
        return type_validate_python(
            PostStreamMessagesReturn, await self._request(request)
        )

    @API
    async def generate_url_link(
        self, *, callback_data: str | None = None
    ) -> GenerateUrlLinkReturn:
        if callback_data is not None and len(callback_data) > 32:
            raise ValueError("callback_data 不能超过 32 个字符")
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath("v2", "generate_url_link"),
            json=exclude_none({"callback_data": callback_data}),
        )
        return type_validate_python(GenerateUrlLinkReturn, await self._request(request))

    # Group API
    @API
    async def post_group_messages(
        self,
        *,
        group_openid: str,
        # 文档只列 0/2/7/8（群聊没有 input_notify）；1/3/4 为历史兼容（3 用于 ark）
        msg_type: GroupMessageType,
        content: str | None = None,
        markdown: MessageMarkdown | None = None,
        keyboard: MessageKeyboard | None = None,
        media: Media | None = None,
        ark: MessageArk | None = None,
        embed: MessageEmbed | None = None,
        image: None = None,
        message_reference: MessageReference | None = None,
        card: MessageCard | None = None,
        event_id: str | None = None,
        msg_id: str | None = None,
        msg_seq: int | None = None,
        timestamp: int | datetime | None = None,
    ) -> PostGroupMessagesReturn:
        # image 未列入当前文档字段表，按接口实测保留；
        # timestamp 文档请求表未列，仅在调用方显式传入时发送
        # tmp fix. content must not be none if sending media
        # if media is not None and not content:
        #    content = " "

        if isinstance(timestamp, datetime):
            timestamp = int(timestamp.timestamp())

        _validate_msg_target(msg_id, event_id)

        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath(
                "v2", "groups", group_openid, "messages"
            ),
            json=exclude_none(
                {
                    "msg_type": msg_type,
                    "content": content,
                    "markdown": (
                        model_dump(markdown, exclude_none=True)
                        if markdown is not None
                        else None
                    ),
                    "keyboard": (
                        model_dump(keyboard, exclude_none=True)
                        if keyboard is not None
                        else None
                    ),
                    "media": (
                        model_dump(media, exclude_none=True)
                        if media is not None
                        else None
                    ),
                    "ark": (
                        model_dump(ark, exclude_none=True) if ark is not None else None
                    ),
                    "embed": (
                        model_dump(embed, exclude_none=True)
                        if embed is not None
                        else None
                    ),
                    "image": image,
                    "message_reference": (
                        model_dump(message_reference, exclude_none=True)
                        if message_reference is not None
                        else None
                    ),
                    "card": (
                        model_dump(card, exclude_none=True)
                        if card is not None
                        else None
                    ),
                    "event_id": event_id,
                    "msg_id": msg_id,
                    "msg_seq": msg_seq,
                    # 文档请求字段表未列出 timestamp，仅在显式传入时发送
                    "timestamp": timestamp,
                }
            ),
        )
        return type_validate_python(
            PostGroupMessagesReturn, await self._request(request)
        )

    @API
    async def post_group_files(
        self,
        *,
        group_openid: str,
        file_type: Literal[1, 2, 3, 4] | None = None,
        url: str | None = None,
        srv_send_msg: bool = True,
        file_data: str | bytes | None = None,
        file_name: str | None = None,
        upload_id: str | None = None,
    ) -> PostGroupFilesReturn:
        _validate_file_upload(
            file_type=file_type,
            url=url,
            file_data=file_data,
            file_name=file_name,
            upload_id=upload_id,
            is_group=True,
        )
        if isinstance(file_data, bytes):
            file_data = b64encode(file_data).decode()

        if upload_id is not None:
            data = exclude_none(
                {
                    "upload_id": upload_id,
                    "file_name": file_name,
                    "file_type": file_type,
                    "srv_send_msg": srv_send_msg,
                }
            )
        else:
            data = exclude_none(
                {
                    "file_type": file_type,
                    "url": url,
                    "srv_send_msg": srv_send_msg,
                    "file_data": file_data,
                    "file_name": file_name,
                }
            )

        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath("v2", "groups", group_openid, "files"),
            json=data,
        )
        return type_validate_python(PostGroupFilesReturn, await self._request(request))

    async def post_group_upload(
        self,
        group_openid: str,
        file_type: Literal[1, 2, 3, 4],
        file_name: str,
        file_data: bytes,
        srv_send_msg: bool = True,
    ) -> PostGroupFilesReturn:
        prepare = await self.post_group_upload_prepare(
            group_openid=group_openid,
            file_type=file_type,
            file_name=file_name,
            file_size=len(file_data),
            md5=hashlib.md5(file_data).hexdigest(),
            sha1=hashlib.sha1(file_data).hexdigest(),
            md5_10m=hashlib.md5(file_data[:MD5_10M_BYTES]).hexdigest(),
        )
        await self._upload_parts(
            prepare,
            file_data,
            lambda index, url, data, semaphore, config: self._upload_part(
                prepare.upload_id,
                index,
                url,
                data,
                lambda **kwargs: self.post_group_upload_part_finish(
                    group_openid=group_openid, **kwargs
                ),
                semaphore,
                upload_config=config,
            ),
        )
        return await _retry_upload_call(
            lambda: self.post_group_files(
                group_openid=group_openid,
                file_type=file_type,
                srv_send_msg=srv_send_msg,
                upload_id=prepare.upload_id,
                file_name=file_name,
            ),
            upload_config=prepare.upload_config,
            operation="group files merge",
        )

    @API
    async def post_group_upload_prepare(
        self,
        *,
        group_openid: str,
        file_type: Literal[1, 2, 3, 4],
        file_name: str,
        file_size: int,
        md5: str,
        sha1: str,
        md5_10m: str,
    ) -> PostGroupFilesPrepareReturn:
        _validate_prepare_file(file_type, file_name, is_group=True)
        if file_size > FILE_MAX_SIZE:
            raise ValueError(
                f"文件不能超过 {FILE_MAX_SIZE} 字节，当前为 {file_size} 字节"
            )
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath(
                "v2", "groups", group_openid, "upload_prepare"
            ),
            json={
                "file_type": file_type,
                "file_name": file_name,
                "file_size": str(file_size),
                "md5": md5,
                "sha1": sha1,
                "md5_10m": md5_10m,
            },
        )
        return type_validate_python(
            PostGroupFilesPrepareReturn,
            await _retry_upload_call(
                lambda: self._request(request),
                upload_config=UploadConfig(),
                operation="group upload prepare",
            ),
        )

    @API
    async def post_group_upload_part_finish(
        self,
        group_openid: str,
        upload_id: str,
        part_index: int,
        block_size: int,
        md5: str,
    ) -> None:
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath(
                "v2", "groups", group_openid, "upload_part_finish"
            ),
            json={
                "upload_id": upload_id,
                "part_index": part_index,
                "block_size": str(block_size),
                "md5": md5,
            },
        )
        return await self._request(request)

    @API
    async def delete_group_message(self, *, group_openid: str, message_id: str) -> None:
        request = Request(
            "DELETE",
            self.adapter.get_api_base().joinpath(
                "v2", "groups", group_openid, "messages", message_id
            ),
        )
        return await self._request(request)

    @API
    async def post_group_members(
        self,
        *,
        group_id: str,
        limit: int | None = None,
        start_index: int | None = None,
    ) -> PostGroupMembersReturn:
        """分页获取群成员（旧 POST 接口，保留兼容）。当前文档收录的是
        GET /v2/groups/{group_openid}/members（见 get_group_members）。"""
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath("v2", "groups", group_id, "members"),
            json=exclude_none({"limit": limit, "start_index": start_index}),
        )
        return type_validate_python(
            PostGroupMembersReturn, await self._request(request)
        )

    @API
    async def get_group_info(
        self,
        *,
        group_id: str,
    ) -> GroupInfoReturn:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath("v2", "groups", group_id, "info"),
        )
        return type_validate_python(GroupInfoReturn, await self._request(request))

    @API
    async def get_group_bot_state(
        self,
        *,
        group_id: str,
    ) -> GroupBotStateReturn:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath("v2", "groups", group_id, "bot_state"),
        )
        return type_validate_python(GroupBotStateReturn, await self._request(request))

    @API
    async def get_group_announces(
        self,
        *,
        group_openid: str,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> GroupAnnouncementsReturn:
        """查询群公告与入群须知列表（需白名单权限）。

        文档把 cursor/limit 列在“请求体”下，但请求示例与同组 GET 分页接口一致，
        走 query 参数。
        """
        _validate_int_range(limit, name="limit", minimum=1, maximum=50)
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath(
                "v2", "groups", group_openid, "announces"
            ),
            params=exclude_none({"cursor": cursor, "limit": limit}),
        )
        return type_validate_python(
            GroupAnnouncementsReturn, await self._request(request)
        )

    @API
    async def get_group_mute_setting(
        self,
        *,
        group_id: str,
    ) -> GroupRestrictChatSettingReturn:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath(
                "v2", "groups", group_id, "restrict_chat_setting"
            ),
        )
        return type_validate_python(
            GroupRestrictChatSettingReturn, await self._request(request)
        )

    @API
    async def set_group_members_mute(
        self, *, group_id: str, members: list[SetMemberMuteState]
    ) -> None:
        if len(members) > 20:
            raise ValueError("members 单次最多 20 个")
        now = datetime.now(timezone.utc)
        for member in members:
            raw_expire_at = member.mute_expire_at
            if raw_expire_at is None:
                continue
            if not isinstance(raw_expire_at, str):
                continue
            if not raw_expire_at:
                if member.op == "del":
                    continue
                raise ValueError("mute_expire_at 不能为空")
            try:
                expire_at = _parse_rfc3339(raw_expire_at)
            except ValueError as exc:
                raise ValueError(
                    f"mute_expire_at 不是合法的 RFC3339 时间：{raw_expire_at!r}"
                ) from exc
            if expire_at.tzinfo is None:
                expire_at = expire_at.astimezone()
            # 允许 1 分钟误差：timedelta 在模型校验时换算，到这里复核时已过了一小段时间
            if expire_at - now > timedelta(days=30, minutes=1):
                raise ValueError("禁言时长最多 30 天")
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath(
                "v2", "groups", group_id, "restrict_chat_setting"
            ),
            json={"members": [model_dump(m, exclude_none=True) for m in members]},
        )
        return await self._request(request)

    @API
    async def get_group_join_request_list(
        self,
        *,
        group_id: str,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> JoinRequestListReturn:
        _validate_int_range(limit, name="limit", minimum=1, maximum=50)
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath(
                "v2", "groups", group_id, "join_request_list"
            ),
            # 文档字段表写“请求体”但 GET 示例无 body，按 query 发送更稳妥
            params=exclude_none({"cursor": cursor, "limit": limit}),
        )
        return type_validate_python(JoinRequestListReturn, await self._request(request))

    @API
    async def approval_join_request(
        self,
        *,
        group_id: str,
        member_openid: str,
        op: Literal["approve", "decline"],
        join_request_id: str | None = None,
        reject_reason: str | None = None,
        add_to_member_blacklist: bool | None = None,
    ) -> None:
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath(
                "v2", "groups", group_id, "approval_join_request", member_openid
            ),
            json=exclude_none(
                {
                    "op": op,
                    "join_request_id": join_request_id,
                    "reject_reason": reject_reason,
                    "add_to_member_blacklist": add_to_member_blacklist,
                }
            ),
        )
        return await self._request(request)

    # Join approval strategy API
    @API
    async def get_join_approval_strategies(
        self,
        *,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> JoinApprovalStrategyListReturn:
        _validate_int_range(limit, name="limit", minimum=1, maximum=50)
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath(
                "v2", "groups", "join_approval_strategy"
            ),
            # 文档字段表写“请求体”，但 GET 示例只有 {}，按 query 发送更稳妥
            params=exclude_none({"cursor": cursor, "limit": limit}),
        )
        return type_validate_python(
            JoinApprovalStrategyListReturn, await self._request(request)
        )

    @API
    async def post_join_approval_strategy(
        self,
        *,
        group_openids: list[str] | None = None,
        group_ids: list[int] | None = None,
        is_enable: Literal["on", "off"] | None = None,
        expire_at: str | None = None,
        remark: str | None = None,
    ) -> JoinApprovalStrategyReturn:
        group_openids, group_ids = resolve_group_sources(group_openids, group_ids)
        if remark is not None and len(remark) > 255:
            raise ValueError("remark 不能超过 255 个字符")
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath(
                "v2", "groups", "join_approval_strategy"
            ),
            json=exclude_none(
                {
                    "group_openids": group_openids,
                    "group_ids": group_ids,
                    "is_enable": is_enable,
                    "expire_at": expire_at,
                    "remark": remark,
                }
            ),
        )
        return type_validate_python(
            JoinApprovalStrategyReturn, await self._request(request)
        )

    @API
    async def patch_join_approval_strategy(
        self,
        *,
        strategy_id: str,
        is_enable: Literal["on", "off"] | None = None,
        expire_at: str | None = None,
        group_action: GroupAction | None = None,
        remark: str | None = None,
    ) -> JoinApprovalStrategyUpdateReturn:
        if remark is not None and len(remark) > 255:
            raise ValueError("remark 不能超过 255 个字符")
        request = Request(
            "PATCH",
            self.adapter.get_api_base().joinpath(
                "v2", "groups", "join_approval_strategy", strategy_id
            ),
            json=exclude_none(
                {
                    "is_enable": is_enable,
                    "expire_at": expire_at,
                    "group_action": (
                        model_dump(group_action, exclude_none=True)
                        if group_action is not None
                        else None
                    ),
                    "remark": remark,
                }
            ),
        )
        return type_validate_python(
            JoinApprovalStrategyUpdateReturn, await self._request(request)
        )

    @API
    async def delete_join_approval_strategy(self, *, strategy_id: str) -> None:
        request = Request(
            "DELETE",
            self.adapter.get_api_base().joinpath(
                "v2", "groups", "join_approval_strategy", strategy_id
            ),
        )
        return await self._request(request)

    @API
    async def execute_join_approval_strategy(self, *, strategy_id: str) -> None:
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath(
                "v2", "groups", "join_approval_strategy", strategy_id, "execute"
            ),
            json={},
        )
        return await self._request(request)

    @API
    async def post_join_approval_strategy_whitelist_users(
        self,
        *,
        strategy_id: str,
        op: Literal["add", "del"],
        whitelist_users: list[str],
    ) -> WhitelistUsersReturn:
        if len(whitelist_users) > 10000:
            raise ValueError("whitelist_users 单次最多 10000 个")
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath(
                "v2",
                "groups",
                "join_approval_strategy",
                strategy_id,
                "whitelist_users",
            ),
            json={"op": op, "whitelist_users": whitelist_users},
        )
        return type_validate_python(WhitelistUsersReturn, await self._request(request))

    @API
    async def get_group_members(
        self,
        *,
        group_openid: str,
        cursor: str | None = None,
    ) -> GroupMembersReturn:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath(
                "v2", "groups", group_openid, "members"
            ),
            params=exclude_none({"cursor": cursor}),
        )
        return type_validate_python(GroupMembersReturn, await self._request(request))

    @API
    async def get_group_member(
        self,
        *,
        group_openid: str,
        member_openid: str,
    ) -> GroupMemberInfo:
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath(
                "v2", "groups", group_openid, "members", member_openid
            ),
        )
        return type_validate_python(GroupMemberInfo, await self._request(request))

    @API
    async def batch_remove_group_members(
        self,
        *,
        group_openid: str,
        member_openids: list[str],
        # 文档请求体仅列 member_openids，保留该额外字段兼容
        add_to_member_blacklist: bool | None = None,
    ) -> BatchRemoveMembersReturn:
        if not 1 <= len(member_openids) <= 20:
            raise ValueError("member_openids 必须为 1-20 个")
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath(
                "v2", "groups", group_openid, "batch_remove_members"
            ),
            json=exclude_none(
                {
                    "member_openids": member_openids,
                    "add_to_member_blacklist": add_to_member_blacklist,
                }
            ),
        )
        return type_validate_python(
            BatchRemoveMembersReturn, await self._request(request)
        )

    @API
    async def get_group_member_blacklist(
        self,
        *,
        group_openid: str,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> GroupMemberBlacklistReturn:
        _validate_int_range(limit, name="limit", minimum=1, maximum=100)
        request = Request(
            "GET",
            self.adapter.get_api_base().joinpath(
                "v2", "groups", group_openid, "member_blacklist"
            ),
            # 文档字段表写“请求体”但 GET 示例无 body，按 query 发送更稳妥
            params=exclude_none({"cursor": cursor, "limit": limit}),
        )
        return type_validate_python(
            GroupMemberBlacklistReturn, await self._request(request)
        )

    @API
    async def post_group_member_blacklist(
        self,
        *,
        group_openid: str,
        op: Literal["add", "del"],
        member_openids: list[str],
    ) -> MemberBlacklistOpReturn:
        if not 1 <= len(member_openids) <= 20:
            raise ValueError("member_openids 必须为 1-20 个")
        request = Request(
            "POST",
            self.adapter.get_api_base().joinpath(
                "v2", "groups", group_openid, "member_blacklist"
            ),
            json=exclude_none({"op": op, "member_openids": member_openids}),
        )
        return type_validate_python(
            MemberBlacklistOpReturn, await self._request(request)
        )
