import json
from typing import Any

from nonebot.compat import type_validate_python
from nonebot.drivers import URL, Request, Response
import pytest

from nonebot.adapters.qq.bot import Bot
from nonebot.adapters.qq.config import BotInfo
from nonebot.adapters.qq.models import Channel


class CapturingAdapter:
    def __init__(self, response_content: dict[str, Any] | None = None):
        self.requests: list[Request] = []
        self.response_content = response_content or {}
        self.response_headers: dict[str, str] = {}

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
        return Response(
            200,
            headers=self.response_headers,
            content=json.dumps(self.response_content),
        )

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
async def test_media_image_prepare_complete_and_list():
    bot, adapter = create_bot(
        {
            "upload_id": "UPLOAD",
            "presigned_url": "https://upload.example.com/a.png",
            "expires_in": 60,
        }
    )

    prepare = await bot.post_media_image_prepare(
        file_name="a.png",
        file_size=4,
        content_type="image/png",
        md5="m" * 32,
        sha1="s" * 40,
    )
    assert adapter.requests[-1].url.path == "/v2/media-images/prepare"
    assert adapter.requests[-1].json["content_type"] == "image/png"
    assert adapter.requests[-1].json["file_size"] == 4
    assert prepare.upload_id == "UPLOAD"

    adapter.response_content = {
        "image_id": "IMAGE",
        "url": "qqbot-media://image/v1/token",
        "ttl": 7776000,
    }
    completed = await bot.post_media_image_complete(upload_id="UPLOAD", md5="m" * 32)
    assert completed.image_id == "IMAGE"
    assert completed.url == "qqbot-media://image/v1/token"

    adapter.response_content = {
        "images": [{"image_id": "IMAGE", "url": "qqbot-media://image/v1/token"}],
        "next_cursor": "",
        "total": 1,
    }
    images = await bot.get_media_images()
    assert adapter.requests[-1].url.path == "/v2/media-images"
    assert images.total == 1

    await bot.delete_media_image(image_id="IMAGE")
    assert adapter.requests[-1].url.path == "/v2/media-images/IMAGE/delete"
    assert adapter.requests[-1].method == "DELETE"


@pytest.mark.asyncio
async def test_media_image_put_sets_content_type():
    bot, adapter = create_bot()

    await bot.put_media_image(
        presigned_url="https://upload.example.com/a.png",
        data=b"data",
        content_type="image/png",
    )

    request = adapter.requests[-1]
    assert request.method == "PUT"
    assert request.headers["Content-Type"] == "image/png"


@pytest.mark.asyncio
async def test_upload_media_image_forwards_content_type_to_put():
    bot, adapter = create_bot(
        {
            "upload_id": "UPLOAD",
            "presigned_url": "https://upload.example.com/a.png",
            "expires_in": 60,
            "image_id": "IMAGE",
            "url": "qqbot-media://image/v1/token",
            "ttl": 7776000,
        }
    )

    await bot.upload_media_image(
        file_name="a.png", content_type="image/png", data=b"data"
    )

    put_request = next(
        request for request in adapter.requests if request.method == "PUT"
    )
    assert put_request.headers["Content-Type"] == "image/png"


@pytest.mark.asyncio
async def test_upload_media_image_rejects_oversized_data():
    bot, _ = create_bot()
    data = b"x" * (10 * 1000 * 1000 + 1)

    with pytest.raises(ValueError, match="10000000"):
        await bot.upload_media_image(
            file_name="a.png", content_type="image/png", data=data
        )


@pytest.mark.asyncio
async def test_upload_media_image_rejects_unknown_extension():
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="扩展名"):
        await bot.upload_media_image(
            file_name="a.bmp", content_type="image/png", data=b"data"
        )


@pytest.mark.asyncio
async def test_upload_media_image_rejects_content_type_mismatch():
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="不一致"):
        await bot.upload_media_image(
            file_name="a.png", content_type="image/jpeg", data=b"data"
        )


@pytest.mark.asyncio
async def test_upload_media_image_completes_with_etag():
    bot, adapter = create_bot(
        {
            "upload_id": "UPLOAD",
            "presigned_url": "https://upload.example.com/a.png",
            "expires_in": 60,
            "image_id": "IMAGE",
            "url": "qqbot-media://image/v1/token",
        }
    )
    adapter.response_headers = {"ETag": '"abc123"'}

    await bot.upload_media_image(
        file_name="a.png", content_type="image/png", data=b"data"
    )

    complete_request = next(
        request
        for request in adapter.requests
        if request.url.path.endswith("/v2/media-images/complete")
    )
    assert complete_request.json["md5"] == "abc123"


@pytest.mark.asyncio
async def test_upload_prepare_rejects_file_over_200mb():
    bot, _ = create_bot()

    with pytest.raises(ValueError, match="不能超过 200000000"):
        await bot.post_c2c_upload_prepare(
            openid="USER",
            file_type=4,
            file_name="big.bin",
            file_size=200000001,
            md5="m",
            sha1="s",
            md5_10m="m10",
        )

    with pytest.raises(ValueError, match="不能超过 200000000"):
        await bot.post_group_upload_prepare(
            group_openid="GROUP",
            file_type=4,
            file_name="big.bin",
            file_size=200000001,
            md5="m",
            sha1="s",
            md5_10m="m10",
        )
