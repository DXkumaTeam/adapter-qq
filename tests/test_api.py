import json
from typing import Any

from nonebot.compat import type_validate_python
from nonebot.drivers import URL, Request, Response
import pytest

from nonebot.adapters.qq.bot import Bot
from nonebot.adapters.qq.config import BotInfo
from nonebot.adapters.qq.exception import NetworkError
from nonebot.adapters.qq.message import MessageSegment
from nonebot.adapters.qq.models import Channel


class CapturingAdapter:
    def __init__(self, response_content: dict[str, Any] | None = None):
        self.requests: list[Request] = []
        self.response_content = response_content or {}

    def get_auth_base(self) -> URL:
        return URL("https://api.bot.qq.com/app/getAppAccessToken")

    def get_api_base(self) -> URL:
        return URL("https://api.bot.qq.com/")

    async def request(self, request: Request) -> Response:
        self.requests.append(request)
        if request.url.path.endswith("getAppAccessToken"):
            return Response(
                200,
                content=json.dumps({"access_token": "TOKEN", "expires_in": 7200}),
            )
        return Response(200, content=json.dumps(self.response_content))

    async def _call_api(self, bot: Bot, api: str, **data: Any) -> Any:
        handler = getattr(type(bot), api)
        return await handler.func(bot, **data)


def create_bot(
    response_content: dict[str, Any] | None = None,
) -> tuple[Bot, CapturingAdapter]:
    adapter = CapturingAdapter(response_content)
    bot_info = type_validate_python(BotInfo, {"id": "BOT", "secret": "SECRET"})
    return Bot(adapter, "BOT", bot_info), adapter  # type: ignore[arg-type]


CHANNEL_RESPONSE = {
    "id": "1",
    "guild_id": "GUILD",
    "name": "channel",
    "type": 0,
    "sub_type": 0,
    "position": 1,
}


@pytest.mark.asyncio
async def test_post_channels_uses_speak_permission_field():
    bot, adapter = create_bot(CHANNEL_RESPONSE)

    await bot.post_channels(
        guild_id="GUILD",
        name="channel",
        type=0,
        sub_type=0,
        speak_permission=1,
    )

    assert adapter.requests[-1].json == {
        "name": "channel",
        "type": 0,
        "sub_type": 0,
        "speak_permission": 1,
    }
    assert "speaking_permission" not in adapter.requests[-1].json


@pytest.mark.asyncio
async def test_patch_channel_uses_speak_permission_field():
    bot, adapter = create_bot(CHANNEL_RESPONSE)

    await bot.patch_channel(channel_id="CHANNEL", speak_permission=2)

    assert adapter.requests[-1].json == {"speak_permission": 2}
    assert "speaking_permission" not in adapter.requests[-1].json


def test_channel_parses_string_permissions():
    channel = type_validate_python(
        Channel,
        {
            "id": "1",
            "guild_id": "2",
            "name": "channel",
            "type": 0,
            "sub_type": 0,
            "position": 1,
            "permissions": "0",
        },
    )

    assert channel.permissions == "0"


@pytest.mark.asyncio
async def test_small_local_file_uses_direct_upload_with_file_name():
    bot, adapter = create_bot({"file_info": "INFO"})

    await bot.send_to_c2c(openid="USER", message=MessageSegment.file_image(b"data"))

    request = next(
        request for request in adapter.requests if request.url.path.endswith("/files")
    )
    assert request.url.path == "/v2/users/USER/files"
    assert request.json["file_name"] == "default.bin"
    assert request.json["file_type"] == 1
    assert request.json["file_data"]


@pytest.mark.asyncio
async def test_large_local_file_uses_chunked_upload():
    bot, adapter = create_bot(
        {
            "upload_id": "UPLOAD",
            "block_size": 5 * 1024 * 1024 + 1,
            "parts": [{"index": 0, "presigned_url": "https://upload/part"}],
            "upload_config": {
                "concurrency": 1,
                "retry_timeout": 5,
                "retry_delay": 1,
            },
        }
    )
    data = b"x" * (5 * 1024 * 1024 + 1)

    await bot.send_to_c2c(openid="USER", message=MessageSegment.file_image(data))

    paths = [request.url.path for request in adapter.requests]
    assert paths[1].endswith("/v2/users/USER/upload_prepare")
    file_request = next(
        request for request in adapter.requests if request.url.path.endswith("/files")
    )
    assert file_request.json["file_name"] == "default.bin"
    assert file_request.json["file_type"] == 1
    assert file_request.json["upload_id"] == "UPLOAD"


@pytest.mark.asyncio
async def test_large_group_file_uses_chunked_upload_with_file_type():
    bot, adapter = create_bot(
        {
            "upload_id": "UPLOAD",
            "block_size": 5 * 1024 * 1024 + 1,
            "parts": [{"index": 0, "presigned_url": "https://upload/part"}],
            "upload_config": {
                "concurrency": 1,
                "retry_timeout": 5,
                "retry_delay": 1,
            },
        }
    )
    data = b"x" * (5 * 1024 * 1024 + 1)

    await bot.send_to_group(
        group_openid="GROUP", message=MessageSegment.file_video(data)
    )

    paths = [request.url.path for request in adapter.requests]
    assert paths[1].endswith("/v2/groups/GROUP/upload_prepare")
    file_request = next(
        request for request in adapter.requests if request.url.path.endswith("/files")
    )
    assert file_request.json["file_name"] == "default.bin"
    assert file_request.json["file_type"] == 2
    assert file_request.json["upload_id"] == "UPLOAD"


@pytest.mark.asyncio
async def test_access_token_business_error_is_reported():
    class AuthErrorAdapter(CapturingAdapter):
        async def request(self, request: Request) -> Response:
            self.requests.append(request)
            return Response(
                200, content=json.dumps({"code": 100007, "message": "appid invalid"})
            )

    adapter = AuthErrorAdapter()
    bot_info = type_validate_python(BotInfo, {"id": "BOT", "secret": "SECRET"})
    bot = Bot(adapter, "BOT", bot_info)  # type: ignore[arg-type]

    with pytest.raises(NetworkError, match="100007"):
        await bot.get_access_token()


def test_201_is_treated_as_success():
    bot, _ = create_bot()

    assert bot._handle_response(Response(201, content='{"id": "x"}')) == {"id": "x"}


@pytest.mark.asyncio
async def test_upload_prepare_and_part_finish_send_string_sizes():
    data = b"x" * (5 * 1024 * 1024 + 1)
    bot, adapter = create_bot(
        {
            "upload_id": "UPLOAD",
            "block_size": len(data),
            "parts": [{"index": 0, "presigned_url": "https://upload/part"}],
            "upload_config": {"concurrency": 1, "retry_timeout": 5, "retry_delay": 1},
        }
    )

    await bot.send_to_c2c(openid="USER", message=MessageSegment.file_image(data))

    prepare_request = next(
        request
        for request in adapter.requests
        if request.url.path.endswith("/upload_prepare")
    )
    finish_request = next(
        request
        for request in adapter.requests
        if request.url.path.endswith("/upload_part_finish")
    )
    assert prepare_request.json["file_size"] == str(len(data))
    assert finish_request.json["block_size"] == str(len(data))


@pytest.mark.asyncio
async def test_chunk_part_uses_part_block_size():
    data = b"x" * (5 * 1024 * 1024 + 1)
    bot, adapter = create_bot(
        {
            "upload_id": "UPLOAD",
            "block_size": len(data),
            "parts": [
                {
                    "index": 0,
                    "presigned_url": "https://upload/part",
                    "block_size": 5,
                }
            ],
            "upload_config": {"concurrency": 1, "retry_timeout": 5, "retry_delay": 1},
        }
    )

    await bot.send_to_c2c(openid="USER", message=MessageSegment.file_image(data))

    finish_request = next(
        request
        for request in adapter.requests
        if request.url.path.endswith("/upload_part_finish")
    )
    assert finish_request.json["block_size"] == "5"
