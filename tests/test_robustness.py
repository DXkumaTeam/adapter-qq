import asyncio
from types import SimpleNamespace

from nonebot.drivers import Request
import pytest

from nonebot.adapters.qq import Adapter
from nonebot.adapters.qq.event import MessageAuditPassEvent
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


def test_webhook_signature_not_hex_returns_403():
    adapter = Adapter.__new__(Adapter)
    bot = SimpleNamespace(bot_info=SimpleNamespace(secret="SECRET"))
    request = Request(
        "POST",
        "https://example.com/qq/webhook",
        headers={
            "X-Signature-Ed25519": "not-hex",
            "X-Signature-Timestamp": "1",
        },
        content="{}",
    )

    response = adapter._check_signature(bot, request)

    assert response is not None
    assert response.status_code == 403


def test_empty_secret_does_not_hang():
    adapter = Adapter.__new__(Adapter)
    bot = SimpleNamespace(bot_info=SimpleNamespace(secret=""))

    with pytest.raises(ValueError, match="empty"):
        adapter._get_ed25519_key(bot)
