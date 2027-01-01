import asyncio
import json
import time
from types import SimpleNamespace

from nonebot.compat import type_validate_python
from nonebot.drivers import Request, Response
import pytest

from nonebot.adapters.qq import Adapter
from nonebot.adapters.qq.event import MessageAuditPassEvent
from nonebot.adapters.qq.exception import ActionFailed
from nonebot.adapters.qq.models import WebhookVerify
from nonebot.adapters.qq.store import AuditResultStore


def _audit_event(audit_id: str, message_id: str) -> MessageAuditPassEvent:
    return MessageAuditPassEvent(
        audit_id=audit_id,
        message_id=message_id,
        audit_time="2024-01-01T00:00:00+00:00",
        create_time="2024-01-01T00:00:00+00:00",
    )


@pytest.mark.asyncio
async def test_audit_result_before_fetch_is_not_lost():
    store = AuditResultStore()
    store.add_result(_audit_event("AUDIT", "MESSAGE"))

    result = await asyncio.wait_for(store.fetch("AUDIT"), 1)

    assert result.message_id == "MESSAGE"


@pytest.mark.asyncio
async def test_audit_result_after_consumed_fetch_is_kept():
    store = AuditResultStore()
    store.add_result(_audit_event("AUDIT", "FIRST"))
    first = await asyncio.wait_for(store.fetch("AUDIT"), 1)
    store.add_result(_audit_event("AUDIT", "SECOND"))

    result = await asyncio.wait_for(store.fetch("AUDIT"), 1)

    assert first.message_id == "FIRST"
    assert result.message_id == "SECOND"


@pytest.mark.asyncio
async def test_concurrent_audit_fetches_both_receive_result():
    store = AuditResultStore()
    first = asyncio.create_task(store.fetch("AUDIT"))
    second = asyncio.create_task(store.fetch("AUDIT"))
    await asyncio.sleep(0)

    store.add_result(_audit_event("AUDIT", "MESSAGE"))
    results = await asyncio.wait_for(asyncio.gather(first, second), 1)

    assert [result.message_id for result in results] == ["MESSAGE", "MESSAGE"]


@pytest.mark.asyncio
async def test_timed_out_audit_fetch_does_not_remove_other_waiter():
    store = AuditResultStore()
    timed_out = asyncio.create_task(store.fetch("AUDIT", timeout=0.05))
    remaining = asyncio.create_task(store.fetch("AUDIT"))
    await asyncio.sleep(0)

    with pytest.raises(asyncio.TimeoutError):
        await timed_out
    store.add_result(_audit_event("AUDIT", "MESSAGE"))

    result = await asyncio.wait_for(remaining, 1)
    assert result.message_id == "MESSAGE"


def _webhook_context(secret: str = "SECRET") -> tuple[Adapter, SimpleNamespace]:
    adapter = Adapter.__new__(Adapter)
    bot = SimpleNamespace(bot_info=SimpleNamespace(secret=secret))
    return adapter, bot


@pytest.fixture
def webhook_context() -> tuple[Adapter, SimpleNamespace]:
    return _webhook_context()


def _webhook_request(
    adapter: Adapter,
    bot: SimpleNamespace,
    *,
    body: str = "{}",
    timestamp: str | None = None,
    signature: str | None = None,
) -> Request:
    timestamp = str(int(time.time())) if timestamp is None else timestamp
    if signature is None:
        signature = (
            adapter._get_ed25519_key(bot).sign(f"{timestamp}{body}".encode()).hex()
        )
    return Request(
        "POST",
        "https://example.com/qq/webhook",
        headers={
            "X-Signature-Ed25519": signature,
            "X-Signature-Timestamp": timestamp,
        },
        content=body,
    )


def test_webhook_signature_not_hex_returns_403(webhook_context):
    adapter, bot = webhook_context
    request = _webhook_request(adapter, bot, signature="not-hex")

    response = adapter._check_signature(bot, request)

    assert response is not None
    assert response.status_code == 403
    assert response.content == "Invalid signature"


def test_webhook_signature_accepts_fresh_signature(webhook_context):
    adapter, bot = webhook_context

    assert adapter._check_signature(bot, _webhook_request(adapter, bot)) is None


def test_webhook_signature_rejects_huge_timestamp_without_overflow(webhook_context):
    adapter, bot = webhook_context

    response = adapter._check_signature(
        bot, _webhook_request(adapter, bot, timestamp="9" * 400)
    )

    assert response is not None
    assert response.status_code == 403
    assert response.content == "Invalid signature timestamp"


def test_webhook_signature_rejects_stale_timestamp(webhook_context):
    adapter, bot = webhook_context
    stale = str(int(time.time()) - 1000)

    response = adapter._check_signature(
        bot, _webhook_request(adapter, bot, timestamp=stale)
    )

    assert response is not None
    assert response.status_code == 403
    assert response.content == "Invalid signature timestamp"


def test_webhook_signature_rejects_non_integer_timestamp(webhook_context):
    adapter, bot = webhook_context

    response = adapter._check_signature(
        bot, _webhook_request(adapter, bot, timestamp="not-number")
    )

    assert response is not None
    assert response.status_code == 403
    assert response.content == "Invalid signature timestamp"


def test_webhook_signature_rejects_non_ascii_header(webhook_context):
    adapter, bot = webhook_context

    response = adapter._check_signature(
        bot, _webhook_request(adapter, bot, signature="签名")
    )

    assert response is not None
    assert response.status_code == 403
    assert response.content == "Invalid signature"


def test_empty_secret_does_not_hang():
    adapter, bot = _webhook_context("")

    with pytest.raises(ValueError, match="empty"):
        adapter._get_ed25519_key(bot)


def test_webhook_verify_accepts_regular_plain_token(webhook_context):
    adapter, bot = webhook_context
    payload = type_validate_python(
        WebhookVerify,
        {
            "op": 13,
            "d": {"plain_token": "Arq0D5A61EgUu4OxUvOp", "event_ts": "1725442341"},
        },
    )

    response = adapter._webhook_verify(bot, payload)

    assert response.status_code == 200
    body = json.loads(response.content)
    assert body["plain_token"] == "Arq0D5A61EgUu4OxUvOp"
    assert len(body["signature"]) == 128


def test_webhook_verify_rejects_json_object_plain_token(webhook_context):
    adapter, bot = webhook_context
    event_body = json.dumps(
        {"op": 0, "t": "GROUP_AT_MESSAGE_CREATE", "id": "EVENT", "d": {}}
    )
    payload = type_validate_python(
        WebhookVerify,
        {"op": 13, "d": {"plain_token": event_body, "event_ts": "1725442341"}},
    )

    response = adapter._webhook_verify(bot, payload)

    assert response.status_code == 400
    assert response.content == "Invalid plain_token"


@pytest.mark.asyncio
async def test_audit_result_store_bounds_pending_results():
    store = AuditResultStore(max_pending=2)
    store.add_result(_audit_event("A", "FIRST"))
    store.add_result(_audit_event("B", "SECOND"))
    store.add_result(_audit_event("C", "THIRD"))

    with pytest.raises(asyncio.TimeoutError):
        await store.fetch("A", timeout=0.01)
    assert (await store.fetch("B")).message_id == "SECOND"
    assert (await store.fetch("C")).message_id == "THIRD"

    default_store = AuditResultStore()
    for index in range(AuditResultStore.DEFAULT_MAX_PENDING + 10):
        default_store.add_result(_audit_event(f"AUDIT_{index}", "M"))
    with pytest.raises(asyncio.TimeoutError):
        await default_store.fetch("AUDIT_0", timeout=0.01)
    assert (await default_store.fetch("AUDIT_10")).message_id == "M"


def test_action_failed_sets_adapter_name_and_falls_back_to_code():
    error = ActionFailed(
        Response(
            400,
            content=json.dumps({"err_code": None, "code": 40093001}),
        )
    )

    assert error.code == 40093001
    assert error.adapter_name == "qq"
