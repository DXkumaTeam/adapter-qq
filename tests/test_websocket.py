import asyncio
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
import json
from types import SimpleNamespace
from typing_extensions import override
from unittest.mock import AsyncMock

from nonebot.compat import type_validate_python
from nonebot.drivers import URL, Request, Timeout, WebSocket
from nonebot.exception import WebSocketClosed
from pydantic import ValidationError
import pytest

from nonebot.adapters.qq import Adapter
from nonebot.adapters.qq.adapter import _ConnectionState, _SessionStartLimiter
from nonebot.adapters.qq.bot import Bot
from nonebot.adapters.qq.config import BotInfo
from nonebot.adapters.qq.event import ReadyEvent
from nonebot.adapters.qq.models import Dispatch


class BlockingWebSocket(WebSocket):
    @property
    @override
    def closed(self) -> bool:
        return False

    @override
    async def accept(self) -> None:
        raise AssertionError

    @override
    async def close(self, code: int = 1000, reason: str = "") -> None:
        raise AssertionError

    @override
    async def receive(self) -> str | bytes:
        await asyncio.Future()
        raise AssertionError

    @override
    async def receive_text(self) -> str:
        raise AssertionError

    @override
    async def receive_bytes(self) -> bytes:
        raise AssertionError

    @override
    async def send_text(self, data: str) -> None:
        raise AssertionError

    @override
    async def send_bytes(self, data: bytes) -> None:
        raise AssertionError


class RequestCapturingAdapter(Adapter):
    def __init__(self, request_received: asyncio.Future[Request]):
        self.request_received = request_received
        self.bots = {}

    @override
    @asynccontextmanager
    async def websocket(self, setup: Request) -> AsyncGenerator[WebSocket, None]:
        self.request_received.set_result(setup)
        yield BlockingWebSocket(request=setup)


@pytest.mark.asyncio
async def test_gateway_request_disables_receive_timeout():
    request_received = asyncio.get_running_loop().create_future()
    adapter = RequestCapturingAdapter(request_received)
    bot_info = type_validate_python(BotInfo, {"id": "BOT", "secret": "SECRET"})
    bot = Bot(adapter, "BOT", bot_info)
    task = asyncio.create_task(
        adapter._forward_ws(
            bot,
            URL("wss://api.bot.qq.com/websocket"),
            _ConnectionState(shard=(0, 1), single_connection=True),
        )
    )

    try:
        request = await asyncio.wait_for(request_received, timeout=1)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert request.timeout == Timeout(
        connect=30.0,
        read=None,
        close=30.0,
    )


def _ready_payload(session_id: str = "SESSION_1", sequence: int = 1) -> str:
    return json.dumps(
        {
            "op": 0,
            "s": sequence,
            "t": "READY",
            "d": {
                "version": 1,
                "session_id": session_id,
                "user": {"id": "BOT", "username": "bot", "bot": True},
                "shard": [1, 2],
            },
        }
    )


READY_PAYLOAD = _ready_payload()
HELLO_PAYLOAD = json.dumps({"op": 10, "d": {"heartbeat_interval": 30000}})


class ScriptedWebSocket:
    def __init__(self, responses):
        self.responses = list(responses)
        self.sent: list[dict] = []

    async def send(self, data: str) -> None:
        self.sent.append(json.loads(data))

    async def receive(self) -> str:
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class FailingSendWebSocket(ScriptedWebSocket):
    async def send(self, data: str) -> None:
        raise RuntimeError("send failed")


class ScriptedAdapter(Adapter):
    """测试用 Adapter：绕过 __init__ 直接注入 bots/tasks/driver。"""

    closed_sockets: list[WebSocket]
    lifecycle: list[tuple[str, WebSocket]]

    def __init__(self, ws_factory):
        self.ws_factory = ws_factory
        self.closed_sockets = []
        self.lifecycle = []
        self.bots = {}
        self.tasks = set()
        self.driver = SimpleNamespace(  # type: ignore[assignment]
            _bot_connect=lambda bot: None,
            _bot_disconnect=lambda bot: None,
        )

    @override
    @asynccontextmanager
    async def websocket(self, setup: Request) -> AsyncGenerator[WebSocket, None]:
        ws = self.ws_factory()
        self.lifecycle.append(("open", ws))
        try:
            yield ws
        finally:
            self.closed_sockets.append(ws)
            self.lifecycle.append(("close", ws))


def _single_session_limiter() -> _SessionStartLimiter:
    return _SessionStartLimiter(remaining=1, max_concurrency=1)


def _spy_release_after_close(
    monkeypatch,
    adapter: ScriptedAdapter,
    limiter: _SessionStartLimiter,
    ws: ScriptedWebSocket,
) -> list[bool]:
    release_saw_closed: list[bool] = []
    original_release = limiter.release

    async def spy_release(permit):
        release_saw_closed.append(any(sock is ws for sock in adapter.closed_sockets))
        await original_release(permit)

    monkeypatch.setattr(limiter, "release", spy_release)
    return release_saw_closed


async def _wait_until(predicate: Callable[[], bool], *, timeout: float = 1.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() >= deadline:
            raise AssertionError("condition not met")
        await asyncio.sleep(0.01)


def _make_bot(adapter: Adapter) -> Bot:
    bot_info = type_validate_python(BotInfo, {"id": "BOT", "secret": "SECRET"})
    bot = Bot(adapter, "BOT", bot_info)
    bot._get_authorization_header = AsyncMock(return_value="QQBot TOKEN")  # type: ignore[method-assign]
    adapter.bots["BOT"] = bot
    return bot


GATEWAY_URL = URL("wss://api.bot.qq.com/websocket")


@pytest.fixture
def fake_clock(monkeypatch):
    class FakeClock:
        def __init__(self):
            self.now = 0.0
            self.sleeps: list[float] = []

        def advance(self, delay: float) -> None:
            self.sleeps.append(delay)
            self.now += delay

    clock = FakeClock()
    monkeypatch.setattr(
        "nonebot.adapters.qq.adapter.time",
        SimpleNamespace(monotonic=lambda: clock.now),
    )

    async def fake_sleep(delay):
        clock.advance(delay)

    monkeypatch.setattr("nonebot.adapters.qq.adapter._limiter_sleep", fake_sleep)
    return clock


@pytest.fixture
def blocking_sleep(monkeypatch, fake_clock):
    """让 limiter 的 sleep 阻塞在事件上，并返回 (sleep_started, release_sleep)。"""
    sleep_started = asyncio.Event()
    release_sleep = asyncio.Event()

    async def sleep(delay):
        fake_clock.sleeps.append(delay)
        sleep_started.set()
        await release_sleep.wait()
        fake_clock.now += delay

    monkeypatch.setattr("nonebot.adapters.qq.adapter._limiter_sleep", sleep)
    return sleep_started, release_sleep


def _gateway_info(
    *,
    remaining: int = 1,
    shards: int = 2,
    max_concurrency: int = 1,
    total: int = 1000,
    reset_after: int | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        url="wss://api.bot.qq.com/websocket",
        shards=shards,
        session_start_limit=SimpleNamespace(
            total=total,
            remaining=remaining,
            reset_after=reset_after,
            max_concurrency=max_concurrency,
        ),
    )


async def _run_forward_ws(
    adapter: Adapter,
    bot: Bot,
    state: _ConnectionState,
) -> None:
    await asyncio.wait_for(
        adapter._forward_ws(bot, GATEWAY_URL, state),
        timeout=1,
    )


def _ready_ws_responses() -> list[str | Exception]:
    return [
        HELLO_PAYLOAD,
        READY_PAYLOAD,
        WebSocketClosed(4915),
    ]


async def _run_bot_websocket(
    monkeypatch,
    ws_factory,
    *,
    gateway_info: SimpleNamespace | None = None,
    shard: list[int] | None = None,
) -> tuple[Adapter, list[asyncio.Task]]:
    monkeypatch.setattr("nonebot.adapters.qq.adapter.RECONNECT_INTERVAL", 0)
    adapter = ScriptedAdapter(ws_factory)
    adapter.qq_config = SimpleNamespace(  # type: ignore[assignment]
        qq_custom_gateway_url=None
    )
    monkeypatch.setattr(
        Bot,
        "shard_url_get",
        AsyncMock(return_value=gateway_info or _gateway_info()),
    )
    monkeypatch.setattr(
        Bot, "_get_authorization_header", AsyncMock(return_value="QQBot TOKEN")
    )
    bot_config: dict[str, object] = {"id": "BOT", "secret": "SECRET"}
    if shard is not None:
        bot_config["shard"] = shard
    bot_info = type_validate_python(BotInfo, bot_config)
    await adapter.run_bot_websocket(bot_info)
    tasks = list(adapter.tasks)
    await asyncio.wait_for(asyncio.gather(*tasks), timeout=1)
    return adapter, tasks


@pytest.mark.asyncio
async def test_sharded_connection_identifies_even_if_bot_ready():
    adapter = ScriptedAdapter(lambda: None)
    bot = _make_bot(adapter)
    # 模拟 shard 0 已 READY，共享的 bot 处于 ready 状态
    bot.on_ready(
        type_validate_python(
            ReadyEvent,
            {
                "version": 1,
                "session_id": "SESSION_0",
                "user": {"id": "BOT", "username": "bot", "bot": True},
                "shard": [0, 2],
            },
        )
    )
    ws = ScriptedWebSocket([READY_PAYLOAD])

    state = _ConnectionState(shard=(1, 2), single_connection=True)
    result = await adapter._authenticate(bot, ws, state)  # type: ignore[arg-type]

    assert result is True
    assert ws.sent[0]["op"] == 2
    assert ws.sent[0]["d"]["shard"] == [1, 2]


@pytest.mark.asyncio
async def test_connection_resume_uses_its_own_state():
    adapter = ScriptedAdapter(lambda: None)
    bot = _make_bot(adapter)
    state = _ConnectionState(
        session_id="SESSION_1",
        sequence=42,
        shard=(1, 2),
        single_connection=True,
    )
    ws = ScriptedWebSocket([])

    result = await adapter._authenticate(bot, ws, state)  # type: ignore[arg-type]

    assert result is True
    assert ws.sent[0]["op"] == 6
    assert ws.sent[0]["d"]["session_id"] == "SESSION_1"
    assert ws.sent[0]["d"]["seq"] == 42


@pytest.mark.asyncio
async def test_fatal_close_code_stops_reconnecting(monkeypatch):
    monkeypatch.setattr("nonebot.adapters.qq.adapter.RECONNECT_INTERVAL", 0)
    ws = ScriptedWebSocket(
        [
            HELLO_PAYLOAD,
            READY_PAYLOAD,
            WebSocketClosed(4914),
        ]
    )
    adapter = ScriptedAdapter(lambda: ws)
    bot = _make_bot(adapter)

    await _run_forward_ws(
        adapter,
        bot,
        _ConnectionState(shard=(0, 1), single_connection=True),
    )

    # 只发过一次 Identify，没有再重连
    assert [p["op"] for p in ws.sent] == [2]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "close_code", [4001, 4002, 4006, 4007, 4010, 4011, 4012, 4013, 4014]
)
async def test_non_resumable_close_resets_state(monkeypatch, close_code):
    monkeypatch.setattr("nonebot.adapters.qq.adapter.RECONNECT_INTERVAL", 0)
    first_ws = ScriptedWebSocket(
        [
            HELLO_PAYLOAD,
            READY_PAYLOAD,
            WebSocketClosed(close_code),
        ]
    )
    second_ws = ScriptedWebSocket(
        [
            HELLO_PAYLOAD,
            WebSocketClosed(4915),
        ]
    )
    sockets = [first_ws, second_ws]
    adapter = ScriptedAdapter(lambda: sockets.pop(0))
    bot = _make_bot(adapter)
    state = _ConnectionState(shard=(1, 2), single_connection=True)

    await _run_forward_ws(adapter, bot, state)

    # 第一次 Identify 后遇到不可 Resume 的 QQ 错误码：重连后重新发送 Identify，
    # 同时连接状态与单连接 bot 会话都被清理
    assert first_ws.sent[0]["op"] == 2
    assert second_ws.sent[0]["op"] == 2
    assert not state.ready
    assert not bot.ready


@pytest.mark.asyncio
@pytest.mark.parametrize("close_code", [1000, 1006, 4008, 4009])
async def test_resumable_close_reconnects_with_resume(monkeypatch, close_code):
    monkeypatch.setattr("nonebot.adapters.qq.adapter.RECONNECT_INTERVAL", 0)
    hello = HELLO_PAYLOAD
    dispatch = json.dumps({"op": 0, "s": 42, "t": "GROUP_AT_MESSAGE_CREATE", "d": {}})
    first_ws = ScriptedWebSocket(
        [hello, READY_PAYLOAD, dispatch, WebSocketClosed(close_code)]
    )
    second_ws = ScriptedWebSocket([hello, WebSocketClosed(4915)])
    sockets = [first_ws, second_ws]
    adapter = ScriptedAdapter(lambda: sockets.pop(0))
    bot = _make_bot(adapter)

    await _run_forward_ws(
        adapter,
        bot,
        _ConnectionState(shard=(0, 1), single_connection=True),
    )

    assert [p["op"] for p in first_ws.sent] == [2]
    assert [p["op"] for p in second_ws.sent] == [6]
    assert second_ws.sent[0]["d"]["session_id"] == "SESSION_1"
    assert second_ws.sent[0]["d"]["seq"] == 42


@pytest.mark.asyncio
async def test_multi_shard_forward_ws_identifies_each_shard(monkeypatch):
    monkeypatch.setattr("nonebot.adapters.qq.adapter.RECONNECT_INTERVAL", 0)
    hello = HELLO_PAYLOAD
    ws_a = ScriptedWebSocket([hello, READY_PAYLOAD, WebSocketClosed(4915)])
    ws_b = ScriptedWebSocket([hello, READY_PAYLOAD, WebSocketClosed(4915)])
    sockets = [ws_a, ws_b]
    adapter = ScriptedAdapter(lambda: sockets.pop(0))
    bot = _make_bot(adapter)
    states = [
        _ConnectionState(shard=(0, 2), single_connection=False),
        _ConnectionState(shard=(1, 2), single_connection=False),
    ]

    await asyncio.wait_for(
        asyncio.gather(
            *(
                adapter._forward_ws(bot, URL("wss://api.bot.qq.com/websocket"), state)
                for state in states
            )
        ),
        timeout=1,
    )

    assert all(socket.sent[0]["op"] == 2 for socket in (ws_a, ws_b))
    assert sorted(socket.sent[0]["d"]["shard"] for socket in (ws_a, ws_b)) == [
        [0, 2],
        [1, 2],
    ]


@pytest.mark.asyncio
async def test_heartbeat_uses_own_state_and_sends_null_sequence():
    adapter = ScriptedAdapter(lambda: None)
    ws_a = ScriptedWebSocket([])
    ws_b = ScriptedWebSocket([])
    state_a = _ConnectionState(
        session_id="A", sequence=7, shard=(0, 2), single_connection=False
    )
    state_b = _ConnectionState(session_id="B", shard=(1, 2), single_connection=False)
    tasks = [
        asyncio.create_task(adapter._heartbeat(ws_a, 1000, state_a)),
        asyncio.create_task(adapter._heartbeat(ws_b, 1000, state_b)),
    ]
    try:
        await _wait_until(lambda: bool(ws_a.sent and ws_b.sent))
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    assert ws_a.sent[0]["op"] == 1
    assert ws_a.sent[0]["d"] == 7
    assert ws_b.sent[0]["d"] is None


@pytest.mark.asyncio
async def test_manual_shard_single_connection_disconnects_on_fatal_close(monkeypatch):
    monkeypatch.setattr("nonebot.adapters.qq.adapter.RECONNECT_INTERVAL", 0)
    hello = HELLO_PAYLOAD
    ws = ScriptedWebSocket([hello, READY_PAYLOAD, WebSocketClosed(4915)])
    adapter = ScriptedAdapter(lambda: ws)
    bot = _make_bot(adapter)
    state = _ConnectionState(shard=(1, 2), single_connection=True)

    await _run_forward_ws(adapter, bot, state)

    assert bot.self_id not in adapter.bots


@pytest.mark.asyncio
async def test_loop_replies_to_server_heartbeat():
    adapter = ScriptedAdapter(lambda: None)
    bot = _make_bot(adapter)
    state = _ConnectionState(
        session_id="SESSION_1",
        sequence=42,
        shard=(0, 1),
        single_connection=True,
    )
    # 服务端心跳携带更新的 s，回复应使用最新序列号而非回显 d 或旧状态
    ws = ScriptedWebSocket(
        [json.dumps({"op": 1, "s": 43, "d": 99}), json.dumps({"op": 7})]
    )

    await adapter._loop(bot, ws, state)  # type: ignore[arg-type]

    assert ws.sent == [{"op": 1, "d": 43}]
    assert state.sequence == 43


def test_dispatch_sequence_excluded_from_serialization():
    payload = type_validate_python(Dispatch, {"op": 0, "s": 42, "t": "READY", "d": {}})

    assert payload.sequence == 42
    assert "s" not in json.loads(Adapter.payload_to_json(payload))


@pytest.mark.asyncio
async def test_data_to_payload_updates_sequence_for_non_dispatch():
    adapter = ScriptedAdapter(lambda: None)
    bot = _make_bot(adapter)
    state = _ConnectionState(
        session_id="SESSION_1",
        sequence=1,
        shard=(0, 1),
        single_connection=True,
    )

    payload = Adapter.data_to_payload(bot, json.dumps({"op": 11, "s": 9}), state)

    assert payload.sequence == 9
    assert state.sequence == 9

    # 后续 Resume 使用最新同步到的序列号
    ws = ScriptedWebSocket([])
    assert await adapter._authenticate(bot, ws, state) is True  # type: ignore[arg-type]
    assert ws.sent[0]["op"] == 6
    assert ws.sent[0]["d"]["seq"] == 9


@pytest.mark.asyncio
async def test_manual_shard_invalid_session_resets_bot():
    adapter = ScriptedAdapter(lambda: None)
    bot = _make_bot(adapter)
    bot.on_ready(
        type_validate_python(
            ReadyEvent,
            {
                "version": 1,
                "session_id": "SESSION_0",
                "user": {"id": "BOT", "username": "bot", "bot": True},
                "shard": [1, 2],
            },
        )
    )
    state = _ConnectionState(
        session_id="SESSION_0", shard=(1, 2), single_connection=True
    )
    ws = ScriptedWebSocket([json.dumps({"op": 9})])

    await adapter._loop(bot, ws, state)  # type: ignore[arg-type]

    assert not state.ready
    assert not bot.ready


@pytest.mark.asyncio
async def test_run_bot_websocket_retries_gateway_fetch_failure(monkeypatch):
    ws = ScriptedWebSocket(_ready_ws_responses())
    monkeypatch.setattr("nonebot.adapters.qq.adapter.RECONNECT_INTERVAL", 0)
    adapter = ScriptedAdapter(lambda: ws)
    adapter.qq_config = SimpleNamespace(  # type: ignore[assignment]
        qq_custom_gateway_url=None
    )
    shard_url_get = AsyncMock(
        side_effect=[RuntimeError("temporary failure"), _gateway_info()]
    )
    monkeypatch.setattr(Bot, "shard_url_get", shard_url_get)
    monkeypatch.setattr(
        Bot, "_get_authorization_header", AsyncMock(return_value="QQBot TOKEN")
    )
    bot_info = type_validate_python(BotInfo, {"id": "BOT", "secret": "SECRET"})

    await adapter.run_bot_websocket(bot_info)
    tasks = list(adapter.tasks)
    await asyncio.wait_for(asyncio.gather(*tasks), timeout=1)

    assert shard_url_get.await_count == 2
    assert ws.sent[0]["op"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("remaining", [0, -1])
async def test_run_bot_websocket_stops_when_session_start_limit_exhausted(
    monkeypatch, remaining
):
    ws_calls: list[None] = []
    adapter, tasks = await _run_bot_websocket(
        monkeypatch,
        lambda: ws_calls.append(None),
        gateway_info=_gateway_info(remaining=remaining),
    )

    assert not tasks
    assert not adapter.tasks
    assert not ws_calls


@pytest.mark.asyncio
async def test_session_start_limiter_throttles_batches(fake_clock, blocking_sleep):
    sleep_started, release_sleep = blocking_sleep
    limiter = _SessionStartLimiter(remaining=10, max_concurrency=2)

    assert await limiter.acquire()
    assert await limiter.acquire()
    third = asyncio.create_task(limiter.acquire())
    await asyncio.wait_for(sleep_started.wait(), timeout=1)
    assert not third.done()
    release_sleep.set()
    assert await asyncio.wait_for(third, timeout=1)
    assert fake_clock.sleeps == [5.0]
    assert limiter.remaining == 7


@pytest.mark.asyncio
async def test_session_start_limiter_expires_window_by_time(fake_clock):
    limiter = _SessionStartLimiter(remaining=5, max_concurrency=1)

    assert await limiter.acquire()
    # 窗口内需等待
    assert await limiter.acquire()
    assert fake_clock.sleeps == [5.0]
    # 安静超过 5 秒后无需再等待
    fake_clock.sleeps.clear()
    fake_clock.now += 10
    assert await limiter.acquire()
    assert fake_clock.sleeps == []


@pytest.mark.asyncio
async def test_session_start_limiter_enforces_remaining():
    limiter = _SessionStartLimiter(remaining=1, max_concurrency=10)

    permit = await limiter.acquire()
    assert permit
    limiter.consume(permit)
    assert not await limiter.acquire()
    assert limiter.remaining == 0


@pytest.mark.asyncio
async def test_session_start_limiter_resets_remaining_after_reset_after(fake_clock):
    limiter = _SessionStartLimiter(
        remaining=1, max_concurrency=1, total=1, reset_after_ms=5000
    )

    assert await limiter.acquire()
    assert limiter.remaining == 0
    assert await limiter.acquire()
    assert fake_clock.sleeps == [5.0]
    assert limiter.remaining == 0


@pytest.mark.asyncio
async def test_forward_ws_stops_when_remaining_exhausted_on_reconnect(monkeypatch):
    monkeypatch.setattr("nonebot.adapters.qq.adapter.RECONNECT_INTERVAL", 0)
    hello = HELLO_PAYLOAD
    ws = ScriptedWebSocket([hello, READY_PAYLOAD, WebSocketClosed(4006)])
    calls = 0
    sockets = [ws]

    def factory():
        nonlocal calls
        calls += 1
        return sockets.pop(0)

    adapter = ScriptedAdapter(factory)
    bot = _make_bot(adapter)
    state = _ConnectionState(shard=(0, 1), single_connection=True)
    limiter = _SessionStartLimiter(remaining=1, max_concurrency=10)

    await asyncio.wait_for(
        adapter._forward_ws(bot, GATEWAY_URL, state, limiter=limiter), timeout=1
    )

    assert calls == 1
    assert not state.ready
    assert limiter.remaining == 0


@pytest.mark.asyncio
async def test_forward_ws_resume_does_not_consume_remaining(monkeypatch):
    monkeypatch.setattr("nonebot.adapters.qq.adapter.RECONNECT_INTERVAL", 0)
    hello = HELLO_PAYLOAD
    ws = ScriptedWebSocket([hello, WebSocketClosed(4915)])
    adapter = ScriptedAdapter(lambda: ws)
    bot = _make_bot(adapter)
    state = _ConnectionState(
        session_id="SESSION_1",
        sequence=7,
        shard=(0, 1),
        single_connection=True,
    )
    limiter = _single_session_limiter()

    await asyncio.wait_for(
        adapter._forward_ws(bot, GATEWAY_URL, state, limiter=limiter), timeout=1
    )

    assert ws.sent[0]["op"] == 6
    assert limiter.remaining == 1
    # Resume 不占用窗口，后续 Identify 可立即获得配额
    assert await asyncio.wait_for(limiter.acquire(), timeout=0.1)
    assert limiter.remaining == 0


@pytest.mark.asyncio
async def test_forward_ws_resumes_after_loop_error(monkeypatch):
    monkeypatch.setattr("nonebot.adapters.qq.adapter.RECONNECT_INTERVAL", 0)
    first_ws = ScriptedWebSocket(
        [HELLO_PAYLOAD, READY_PAYLOAD, RuntimeError("loop failed")]
    )
    second_ws = ScriptedWebSocket([HELLO_PAYLOAD, WebSocketClosed(4915)])
    sockets = [first_ws, second_ws]
    adapter = ScriptedAdapter(lambda: sockets.pop(0))
    bot = _make_bot(adapter)
    state = _ConnectionState(shard=(0, 1), single_connection=True)

    await asyncio.wait_for(adapter._forward_ws(bot, GATEWAY_URL, state), timeout=1)

    assert [payload["op"] for payload in first_ws.sent] == [2]
    assert [payload["op"] for payload in second_ws.sent] == [6]
    assert second_ws.sent[0]["d"]["session_id"] == "SESSION_1"
    assert second_ws.sent[0]["d"]["seq"] == 1
    # 第一条连接关闭后才建立 Resume 连接
    assert adapter.lifecycle == [
        ("open", first_ws),
        ("close", first_ws),
        ("open", second_ws),
        ("close", second_ws),
    ]


@pytest.mark.asyncio
async def test_session_start_limiter_release_keeps_other_window_slot(fake_clock):
    limiter = _SessionStartLimiter(remaining=10, max_concurrency=1)

    permit_a = await limiter.acquire()
    assert permit_a
    fake_clock.now = 5.0
    permit_b = await limiter.acquire()
    assert permit_b
    await limiter.release(permit_a)
    permit_c = await limiter.acquire()
    assert permit_c
    assert fake_clock.sleeps == [5.0]


@pytest.mark.asyncio
async def test_session_start_limiter_release_removes_exact_window_slot(fake_clock):
    limiter = _SessionStartLimiter(remaining=10, max_concurrency=2)

    permit_a = await limiter.acquire()
    fake_clock.now = 1.0
    permit_b = await limiter.acquire()
    assert permit_a
    assert permit_b
    # t=4 时 a 若仍在窗口内会满槽并需睡到 t=5；释放 a 后应可立即获取
    fake_clock.now = 4.0
    await limiter.release(permit_a)
    assert await limiter.acquire()
    assert fake_clock.sleeps == []
    assert limiter.remaining == 8
    # 已释放的许可重复 release 不再多退配额
    await limiter.release(permit_a)
    assert limiter.remaining == 8
    # t=5.5 时必须仍受 b（t=1）约束等到 t=6，证明移除的是 a 而非 b
    fake_clock.now = 5.5
    assert await limiter.acquire()
    assert fake_clock.sleeps == [0.5]
    assert limiter.remaining == 7


@pytest.mark.asyncio
async def test_session_start_limiter_release_after_reset_only_refunds_old_cycle(
    fake_clock,
):
    limiter = _SessionStartLimiter(
        remaining=1, max_concurrency=10, total=2, reset_after_ms=1000
    )
    old_permit = await limiter.acquire()
    assert old_permit
    fake_clock.now = 1.0
    new_permit = await limiter.acquire()
    assert new_permit
    assert limiter.remaining == 1

    # 旧周期的许可在新周期失败时不归还新周期配额
    await limiter.release(old_permit)
    assert limiter.remaining == 1
    await limiter.release(new_permit)
    assert limiter.remaining == 2


@pytest.mark.asyncio
async def test_session_start_limiter_release_refreshes_after_reset(fake_clock):
    limiter = _SessionStartLimiter(
        remaining=1, max_concurrency=10, total=2, reset_after_ms=1000
    )
    old_permit = await limiter.acquire()
    assert old_permit
    fake_clock.now = 2.0

    # release 自身应触发重置刷新，但旧周期许可不再归还新周期配额
    await limiter.release(old_permit)

    assert limiter.remaining == 2


@pytest.mark.asyncio
async def test_session_start_limiter_total_zero_has_no_capacity():
    limiter = _SessionStartLimiter(
        remaining=0, max_concurrency=1, total=0, reset_after_ms=0
    )

    assert limiter.planned_shards(2) is None
    assert await limiter.acquire() is None


@pytest.mark.asyncio
async def test_session_start_limiter_reset_after_zero_resets_immediately(fake_clock):
    limiter = _SessionStartLimiter(
        remaining=0, max_concurrency=1, total=2, reset_after_ms=0
    )

    assert limiter.planned_shards(2) == 2
    assert await limiter.acquire()
    assert limiter.remaining == 1
    assert fake_clock.sleeps == []


@pytest.mark.asyncio
async def test_session_start_limiter_release_not_blocked_by_waiter(blocking_sleep):
    limiter = _SessionStartLimiter(remaining=5, max_concurrency=1)
    permit = await limiter.acquire()
    sleep_started, _ = blocking_sleep
    waiter = asyncio.create_task(limiter.acquire())
    await asyncio.wait_for(sleep_started.wait(), timeout=1)

    # release 不应被 waiter 的等待持锁阻塞，并应唤醒 waiter 立即获取
    await asyncio.wait_for(limiter.release(permit), timeout=0.1)
    waiter_permit = await asyncio.wait_for(waiter, timeout=1)

    assert waiter_permit
    assert limiter.remaining == 4


@pytest.mark.asyncio
async def test_session_start_limiter_acquire_waits_for_inflight_permit_release():
    limiter = _single_session_limiter()
    permit = await limiter.acquire()
    assert permit
    waiter = asyncio.create_task(limiter.acquire())
    await asyncio.sleep(0)
    assert not waiter.done()

    await limiter.release(permit)

    assert await asyncio.wait_for(waiter, timeout=1)
    assert limiter.remaining == 0


@pytest.mark.asyncio
async def test_session_start_limiter_consume_refreshes_after_reset(fake_clock):
    limiter = _SessionStartLimiter(
        remaining=1, max_concurrency=10, total=2, reset_after_ms=1000
    )
    permit = await limiter.acquire()
    assert permit
    assert limiter.remaining == 0

    fake_clock.now = 2.0
    limiter.consume(permit)

    assert limiter.remaining == 2
    assert await limiter.acquire()
    assert limiter.remaining == 1


@pytest.mark.asyncio
async def test_session_start_limiter_consume_unblocks_pending_waiter():
    limiter = _single_session_limiter()
    permit = await limiter.acquire()
    assert permit
    waiter = asyncio.create_task(limiter.acquire())
    await asyncio.sleep(0)
    assert not waiter.done()

    limiter.consume(permit)

    assert await asyncio.wait_for(waiter, timeout=1) is None


@pytest.mark.asyncio
async def test_acquire_release_wakes_during_reset(blocking_sleep):
    limiter = _SessionStartLimiter(
        remaining=1, max_concurrency=1, total=1, reset_after_ms=5000
    )
    permit = await limiter.acquire()
    sleep_started, _ = blocking_sleep
    waiter = asyncio.create_task(limiter.acquire())
    await asyncio.wait_for(sleep_started.wait(), timeout=1)

    await asyncio.wait_for(limiter.release(permit), timeout=0.1)
    waiter_permit = await asyncio.wait_for(waiter, timeout=1)

    assert waiter_permit
    assert limiter.remaining == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply",
    [
        json.dumps({"op": 9}),
        HELLO_PAYLOAD,
        json.dumps({"op": 0, "s": 1, "t": "RESUMED", "d": {}}),
    ],
)
async def test_identify_failure_rolls_back_session_quota(reply):
    adapter = ScriptedAdapter(lambda: None)
    bot = _make_bot(adapter)
    state = _ConnectionState(shard=(0, 1), single_connection=True)
    limiter = _single_session_limiter()
    ws = ScriptedWebSocket([reply])

    result = await adapter._authenticate(bot, ws, state, limiter=limiter)  # type: ignore[arg-type]

    assert result is None
    assert limiter.remaining == 1
    # 窗口占用也一并回滚
    assert await limiter.acquire()
    assert limiter.remaining == 0


@pytest.mark.asyncio
async def test_identify_receive_error_rolls_back_session_quota():
    adapter = ScriptedAdapter(lambda: None)
    bot = _make_bot(adapter)
    state = _ConnectionState(shard=(0, 1), single_connection=True)
    limiter = _single_session_limiter()
    ws = ScriptedWebSocket([WebSocketClosed(4006)])

    with pytest.raises(WebSocketClosed):
        await adapter._authenticate(bot, ws, state, limiter=limiter)  # type: ignore[arg-type]

    assert limiter.remaining == 1


@pytest.mark.asyncio
async def test_authenticate_does_not_release_caller_permit():
    adapter = ScriptedAdapter(lambda: None)
    bot = _make_bot(adapter)
    state = _ConnectionState(shard=(0, 1), single_connection=True)
    limiter = _single_session_limiter()
    permit = await limiter.acquire()
    assert permit
    ws = ScriptedWebSocket([json.dumps({"op": 9})])

    result = await adapter._authenticate(  # type: ignore[arg-type]
        bot, ws, state, limiter=limiter, permit=permit
    )

    assert result is None
    # 调用方传入的许可由 _forward_ws 释放，_authenticate 不提前回滚
    assert limiter.remaining == 0
    await limiter.release(permit)
    assert limiter.remaining == 1


@pytest.mark.asyncio
async def test_authenticate_consumes_caller_permit_on_ready():
    adapter = ScriptedAdapter(lambda: None)
    bot = _make_bot(adapter)
    state = _ConnectionState(shard=(0, 1), single_connection=True)
    limiter = _single_session_limiter()
    permit = await limiter.acquire()
    assert permit
    ws = ScriptedWebSocket([READY_PAYLOAD])

    result = await adapter._authenticate(  # type: ignore[arg-type]
        bot, ws, state, limiter=limiter, permit=permit
    )

    assert result is True
    assert limiter.remaining == 0
    await limiter.release(permit)
    # READY 已消费许可，调用方后续 release 不再归还配额
    assert limiter.remaining == 0


@pytest.mark.asyncio
async def test_authenticate_returns_false_without_quota():
    adapter = ScriptedAdapter(lambda: None)
    bot = _make_bot(adapter)
    state = _ConnectionState(shard=(0, 1), single_connection=True)
    limiter = _SessionStartLimiter(
        remaining=0, max_concurrency=1, total=0, reset_after_ms=0
    )
    ws = ScriptedWebSocket([])

    result = await adapter._authenticate(bot, ws, state, limiter=limiter)  # type: ignore[arg-type]

    assert result is False


@pytest.mark.asyncio
async def test_forward_ws_stops_on_authenticate_false(monkeypatch):
    ws = ScriptedWebSocket([HELLO_PAYLOAD])
    calls = 0

    def factory():
        nonlocal calls
        calls += 1
        return ws

    adapter = ScriptedAdapter(factory)
    bot = _make_bot(adapter)
    state = _ConnectionState(shard=(0, 1), single_connection=True)
    limiter = _single_session_limiter()
    loop = AsyncMock()
    heartbeat = AsyncMock()
    monkeypatch.setattr(adapter, "_authenticate", AsyncMock(return_value=False))
    monkeypatch.setattr(adapter, "_loop", loop)
    monkeypatch.setattr(adapter, "_heartbeat", heartbeat)

    await asyncio.wait_for(
        adapter._forward_ws(bot, GATEWAY_URL, state, limiter=limiter), timeout=1
    )

    assert calls == 1
    loop.assert_not_awaited()
    heartbeat.assert_not_called()
    assert adapter.closed_sockets == [ws]
    assert limiter.remaining == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        json.dumps({"op": 9}),
        WebSocketClosed(4006),
        RuntimeError("receive failed"),
    ],
)
async def test_forward_ws_retries_identify_after_failure(monkeypatch, failure):
    monkeypatch.setattr("nonebot.adapters.qq.adapter.RECONNECT_INTERVAL", 0)
    hello = HELLO_PAYLOAD
    first_ws = ScriptedWebSocket([hello, failure])
    second_ws = ScriptedWebSocket([hello, READY_PAYLOAD, WebSocketClosed(4915)])
    sockets = [first_ws, second_ws]
    adapter = ScriptedAdapter(lambda: sockets.pop(0))
    bot = _make_bot(adapter)
    state = _ConnectionState(shard=(0, 1), single_connection=True)
    limiter = _single_session_limiter()

    await asyncio.wait_for(
        adapter._forward_ws(bot, GATEWAY_URL, state, limiter=limiter), timeout=1
    )

    assert not sockets
    assert second_ws.sent[0]["op"] == 2
    assert limiter.remaining == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "make_ws",
    [
        pytest.param(
            lambda: ScriptedWebSocket([HELLO_PAYLOAD, json.dumps({"op": 9})]),
            id="invalid_session",
        ),
        pytest.param(lambda: ScriptedWebSocket(["invalid"]), id="hello_failure"),
        pytest.param(
            lambda: ScriptedWebSocket([WebSocketClosed(4006)]), id="hello_closed"
        ),
        pytest.param(lambda: FailingSendWebSocket([HELLO_PAYLOAD]), id="send_failure"),
        pytest.param(
            lambda: ScriptedWebSocket(
                [
                    HELLO_PAYLOAD,
                    json.dumps({"op": 0, "s": 1, "t": "RESUMED", "d": {}}),
                ]
            ),
            id="resumed_dispatch",
        ),
        pytest.param(
            lambda: ScriptedWebSocket([HELLO_PAYLOAD, WebSocketClosed(4006)]),
            id="identify_closed",
        ),
        pytest.param(
            lambda: ScriptedWebSocket([HELLO_PAYLOAD, RuntimeError("receive failed")]),
            id="identify_error",
        ),
    ],
)
async def test_forward_ws_releases_quota_before_reconnect_backoff(monkeypatch, make_ws):
    ws = make_ws()
    monkeypatch.setattr("nonebot.adapters.qq.adapter.RECONNECT_INTERVAL", 5)
    adapter = ScriptedAdapter(lambda: ws)
    bot = _make_bot(adapter)
    state = _ConnectionState(shard=(0, 1), single_connection=True)
    limiter = _single_session_limiter()
    release_saw_closed = _spy_release_after_close(monkeypatch, adapter, limiter, ws)
    task = asyncio.create_task(
        adapter._forward_ws(bot, GATEWAY_URL, state, limiter=limiter)
    )
    try:
        await _wait_until(
            lambda: bool(adapter.closed_sockets) and limiter.remaining == 1
        )
        # 严格验证：release 执行时旧连接已关闭，之后才进入 backoff
        assert release_saw_closed == [True]
        assert adapter.closed_sockets == [ws]
        assert limiter.remaining == 1
        assert not task.done()
        assert await asyncio.wait_for(limiter.acquire(), timeout=0.1)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("responses", "expected_ops"),
    [
        pytest.param(
            [HELLO_PAYLOAD, WebSocketClosed(4914)], [2], id="close_after_identify_4914"
        ),
        pytest.param(
            [HELLO_PAYLOAD, WebSocketClosed(4915)], [2], id="close_after_identify_4915"
        ),
        pytest.param([WebSocketClosed(4914)], [], id="close_at_hello_4914"),
        pytest.param([WebSocketClosed(4915)], [], id="close_at_hello_4915"),
    ],
)
async def test_forward_ws_stops_on_fatal_close_and_releases_permit(
    monkeypatch, responses, expected_ops
):
    ws = ScriptedWebSocket(responses)
    adapter = ScriptedAdapter(lambda: ws)
    bot = _make_bot(adapter)
    state = _ConnectionState(shard=(0, 1), single_connection=True)
    limiter = _single_session_limiter()
    release_saw_closed = _spy_release_after_close(monkeypatch, adapter, limiter, ws)

    await asyncio.wait_for(
        adapter._forward_ws(bot, GATEWAY_URL, state, limiter=limiter), timeout=1
    )

    assert [payload["op"] for payload in ws.sent] == expected_ops
    assert adapter.closed_sockets == [ws]
    assert release_saw_closed == [True]
    assert limiter.remaining == 1
    assert bot.self_id not in adapter.bots
    assert adapter.lifecycle == [("open", ws), ("close", ws)]


@pytest.mark.asyncio
async def test_forward_ws_releases_after_close_on_token_failure(monkeypatch):
    ws = ScriptedWebSocket([HELLO_PAYLOAD])
    monkeypatch.setattr("nonebot.adapters.qq.adapter.RECONNECT_INTERVAL", 5)
    adapter = ScriptedAdapter(lambda: ws)
    bot = _make_bot(adapter)
    bot._get_authorization_header = AsyncMock(side_effect=RuntimeError("token"))  # type: ignore[method-assign]
    state = _ConnectionState(shard=(0, 1), single_connection=True)
    limiter = _single_session_limiter()
    release_saw_closed = _spy_release_after_close(monkeypatch, adapter, limiter, ws)
    task = asyncio.create_task(
        adapter._forward_ws(bot, GATEWAY_URL, state, limiter=limiter)
    )
    try:
        await _wait_until(
            lambda: bool(adapter.closed_sockets) and limiter.remaining == 1
        )
        assert ws.sent == []
        assert release_saw_closed == [True]
        assert not task.done()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_forward_ws_resume_hello_4006_resets_and_identifies(monkeypatch):
    monkeypatch.setattr("nonebot.adapters.qq.adapter.RECONNECT_INTERVAL", 0)
    first_ws = ScriptedWebSocket([WebSocketClosed(4006)])
    second_ws = ScriptedWebSocket(
        [
            HELLO_PAYLOAD,
            _ready_payload(session_id="SESSION_2", sequence=42),
            WebSocketClosed(4915),
        ]
    )
    sockets = [first_ws, second_ws]
    adapter = ScriptedAdapter(lambda: sockets.pop(0))
    bot = _make_bot(adapter)
    state = _ConnectionState(
        session_id="SESSION_1",
        sequence=7,
        shard=(0, 1),
        single_connection=True,
    )
    limiter = _single_session_limiter()

    await asyncio.wait_for(
        adapter._forward_ws(bot, GATEWAY_URL, state, limiter=limiter), timeout=1
    )

    # Resume 重连在 Hello 阶段收到 4006，应重置会话并重新获取许可 Identify
    assert first_ws.sent == []
    assert [payload["op"] for payload in second_ws.sent] == [2]
    assert state.session_id == "SESSION_2"
    assert state.sequence == 42
    assert bot.ready
    assert limiter.remaining == 0
    assert adapter.lifecycle == [
        ("open", first_ws),
        ("close", first_ws),
        ("open", second_ws),
        ("close", second_ws),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("close_code", [1000, 1006, 4008, 4009])
async def test_forward_ws_resume_hello_resumable_close_keeps_session(
    monkeypatch, close_code
):
    monkeypatch.setattr("nonebot.adapters.qq.adapter.RECONNECT_INTERVAL", 0)
    first_ws = ScriptedWebSocket([WebSocketClosed(close_code)])
    second_ws = ScriptedWebSocket([HELLO_PAYLOAD, WebSocketClosed(4915)])
    sockets = [first_ws, second_ws]
    adapter = ScriptedAdapter(lambda: sockets.pop(0))
    bot = _make_bot(adapter)
    state = _ConnectionState(
        session_id="SESSION_1",
        sequence=7,
        shard=(0, 1),
        single_connection=False,
    )

    await asyncio.wait_for(adapter._forward_ws(bot, GATEWAY_URL, state), timeout=1)

    # 可恢复关闭不重置会话，下次仍发送 Resume
    assert first_ws.sent == []
    assert [payload["op"] for payload in second_ws.sent] == [6]
    resume = second_ws.sent[0]["d"]
    assert resume["session_id"] == "SESSION_1"
    assert resume["seq"] == 7
    assert state.session_id == "SESSION_1"
    assert state.ready


@pytest.mark.asyncio
async def test_forward_ws_retries_identify_after_ready_parse_failure(monkeypatch):
    monkeypatch.setattr("nonebot.adapters.qq.adapter.RECONNECT_INTERVAL", 0)
    hello = HELLO_PAYLOAD
    malformed_ready = json.dumps({"op": 0, "s": 1, "t": "READY", "d": {}})
    first_ws = ScriptedWebSocket([hello, malformed_ready])
    second_ws = ScriptedWebSocket([hello, READY_PAYLOAD, WebSocketClosed(4915)])
    sockets = [first_ws, second_ws]
    adapter = ScriptedAdapter(lambda: sockets.pop(0))
    bot = _make_bot(adapter)
    state = _ConnectionState(shard=(0, 1), single_connection=True)
    limiter = _SessionStartLimiter(remaining=2, max_concurrency=2)

    await asyncio.wait_for(
        adapter._forward_ws(bot, GATEWAY_URL, state, limiter=limiter), timeout=1
    )

    assert not sockets
    assert second_ws.sent[0]["op"] == 2
    assert limiter.remaining == 0


@pytest.mark.asyncio
async def test_forward_ws_other_shard_connects_after_failed_identify_releases(
    monkeypatch,
):
    monkeypatch.setattr("nonebot.adapters.qq.adapter.RECONNECT_INTERVAL", 0)
    hello = HELLO_PAYLOAD
    failing_ws = ScriptedWebSocket([hello, json.dumps({"op": 9})])
    ready_ws = ScriptedWebSocket([hello, READY_PAYLOAD, WebSocketClosed(4915)])
    sockets = [failing_ws, ready_ws]
    adapter = ScriptedAdapter(lambda: sockets.pop(0))
    bot = _make_bot(adapter)
    limiter = _single_session_limiter()

    async def run_shard(shard: int) -> None:
        state = _ConnectionState(shard=(shard, 2), single_connection=False)
        await adapter._forward_ws(bot, GATEWAY_URL, state, limiter=limiter)

    await asyncio.wait_for(
        asyncio.gather(run_shard(0), run_shard(1)),
        timeout=1,
    )

    # 第一个分片占配额后 Identify 失败并 release，第二个分片被唤醒并成功建连
    assert not sockets
    assert failing_ws.sent[0]["op"] == 2
    assert ready_ws.sent[0]["op"] == 2
    assert limiter.remaining == 0


@pytest.mark.asyncio
async def test_forward_ws_waiter_woken_by_other_shard_release_during_reset(
    blocking_sleep,
):
    hello = HELLO_PAYLOAD
    ws = ScriptedWebSocket([hello, READY_PAYLOAD, WebSocketClosed(4915)])
    adapter = ScriptedAdapter(lambda: ws)
    bot = _make_bot(adapter)
    state = _ConnectionState(shard=(1, 2), single_connection=False)
    limiter = _SessionStartLimiter(
        remaining=1, max_concurrency=1, total=1, reset_after_ms=5000
    )
    held = await limiter.acquire()
    assert held
    sleep_started, _ = blocking_sleep
    task = asyncio.create_task(
        adapter._forward_ws(bot, GATEWAY_URL, state, limiter=limiter)
    )
    await asyncio.wait_for(sleep_started.wait(), timeout=1)

    # 另一分片释放配额应唤醒等待 reset_after 的连接，而非睡满重置
    await limiter.release(held)
    await asyncio.wait_for(task, timeout=1)

    assert ws.sent[0]["op"] == 2
    assert state.ready
    assert limiter.remaining == 0


@pytest.mark.asyncio
async def test_ready_parse_failure_keeps_consumed_quota():
    adapter = ScriptedAdapter(lambda: None)
    bot = _make_bot(adapter)
    state = _ConnectionState(shard=(0, 1), single_connection=True)
    limiter = _single_session_limiter()
    ws = ScriptedWebSocket([json.dumps({"op": 0, "s": 1, "t": "READY", "d": {}})])

    with pytest.raises(ValidationError):
        await adapter._authenticate(bot, ws, state, limiter=limiter)  # type: ignore[arg-type]

    # 服务端已下发 READY 创建 Session，本地解析失败不回滚配额
    assert limiter.remaining == 0


@pytest.mark.asyncio
async def test_ready_on_ready_error_keeps_consumed_quota():
    def raise_on_ready(_event):
        raise RuntimeError("on_ready")

    adapter = ScriptedAdapter(lambda: None)
    bot = _make_bot(adapter)
    bot.on_ready = raise_on_ready  # type: ignore[method-assign]
    state = _ConnectionState(shard=(0, 1), single_connection=True)
    limiter = _single_session_limiter()
    ws = ScriptedWebSocket([READY_PAYLOAD])

    with pytest.raises(RuntimeError, match="on_ready"):
        await adapter._authenticate(bot, ws, state, limiter=limiter)  # type: ignore[arg-type]

    assert limiter.remaining == 0


@pytest.mark.asyncio
async def test_identify_send_failure_rolls_back_session_quota():
    adapter = ScriptedAdapter(lambda: None)
    bot = _make_bot(adapter)
    state = _ConnectionState(shard=(0, 1), single_connection=True)
    limiter = _single_session_limiter()
    ws = FailingSendWebSocket([])

    result = await adapter._authenticate(bot, ws, state, limiter=limiter)  # type: ignore[arg-type]

    assert result is None
    assert limiter.remaining == 1
    assert await limiter.acquire()


@pytest.mark.asyncio
async def test_token_failure_does_not_consume_quota():
    adapter = ScriptedAdapter(lambda: None)
    bot = _make_bot(adapter)
    bot._get_authorization_header = AsyncMock(side_effect=RuntimeError("token"))  # type: ignore[method-assign]
    state = _ConnectionState(shard=(0, 1), single_connection=True)
    limiter = _SessionStartLimiter(remaining=1, max_concurrency=10)
    ws = ScriptedWebSocket([])

    with pytest.raises(RuntimeError):
        await adapter._authenticate(bot, ws, state, limiter=limiter)  # type: ignore[arg-type]

    assert limiter.remaining == 1


@pytest.mark.asyncio
async def test_forward_ws_connect_failure_does_not_consume_remaining(monkeypatch):
    monkeypatch.setattr("nonebot.adapters.qq.adapter.RECONNECT_INTERVAL", 0)
    hello = HELLO_PAYLOAD
    second_ws = ScriptedWebSocket([hello, READY_PAYLOAD, WebSocketClosed(4915)])
    calls = 0

    def factory():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("connect failed")
        return second_ws

    adapter = ScriptedAdapter(factory)
    bot = _make_bot(adapter)
    state = _ConnectionState(shard=(0, 1), single_connection=True)
    limiter = _SessionStartLimiter(remaining=1, max_concurrency=10)

    await asyncio.wait_for(
        adapter._forward_ws(bot, GATEWAY_URL, state, limiter=limiter), timeout=1
    )

    assert calls == 2
    assert second_ws.sent[0]["op"] == 2
    assert limiter.remaining == 0


@pytest.mark.asyncio
async def test_forward_ws_failed_hello_does_not_consume_remaining(monkeypatch):
    monkeypatch.setattr("nonebot.adapters.qq.adapter.RECONNECT_INTERVAL", 0)
    hello = HELLO_PAYLOAD
    first_ws = ScriptedWebSocket(["invalid"])
    second_ws = ScriptedWebSocket([hello, READY_PAYLOAD, WebSocketClosed(4915)])
    sockets = [first_ws, second_ws]
    adapter = ScriptedAdapter(lambda: sockets.pop(0))
    bot = _make_bot(adapter)
    state = _ConnectionState(shard=(0, 1), single_connection=True)
    limiter = _SessionStartLimiter(remaining=1, max_concurrency=10)

    await asyncio.wait_for(
        adapter._forward_ws(bot, GATEWAY_URL, state, limiter=limiter), timeout=1
    )

    assert not sockets
    assert second_ws.sent[0]["op"] == 2
    assert limiter.remaining == 0


@pytest.mark.asyncio
async def test_run_bot_websocket_waits_reset_after_when_remaining_zero(
    monkeypatch, fake_clock
):
    ws = ScriptedWebSocket(_ready_ws_responses())
    _, tasks = await _run_bot_websocket(
        monkeypatch,
        lambda: ws,
        gateway_info=_gateway_info(
            remaining=0, shards=1, max_concurrency=1, total=1, reset_after=5000
        ),
    )

    assert len(tasks) == 1
    assert ws.sent[0]["op"] == 2
    assert fake_clock.sleeps == [5.0]


@pytest.mark.asyncio
async def test_run_bot_websocket_manual_shard_waits_reset_after(
    monkeypatch, fake_clock
):
    ws = ScriptedWebSocket(_ready_ws_responses())
    _, tasks = await _run_bot_websocket(
        monkeypatch,
        lambda: ws,
        gateway_info=_gateway_info(
            remaining=0, shards=2, max_concurrency=1, total=1, reset_after=5000
        ),
        shard=[1, 2],
    )

    assert len(tasks) == 1
    assert ws.sent[0]["d"]["shard"] == [1, 2]
    assert fake_clock.sleeps == [5.0]


@pytest.mark.asyncio
async def test_run_bot_websocket_shards_share_reset_after_wait(monkeypatch, fake_clock):
    all_sockets = [ScriptedWebSocket(_ready_ws_responses()) for _ in range(2)]
    pending_sockets = list(all_sockets)
    await _run_bot_websocket(
        monkeypatch,
        lambda: pending_sockets.pop(0),
        gateway_info=_gateway_info(
            remaining=0, shards=2, max_concurrency=2, total=2, reset_after=5000
        ),
    )

    assert not pending_sockets
    assert sorted(sock.sent[0]["d"]["shard"] for sock in all_sockets) == [
        [0, 2],
        [1, 2],
    ]
    # 两个分片各自等待到 reset_after 后均被重置
    assert fake_clock.sleeps == [5.0, 5.0]


@pytest.mark.asyncio
async def test_run_bot_websocket_reset_after_zero_starts_immediately(
    monkeypatch, fake_clock
):
    ws = ScriptedWebSocket(_ready_ws_responses())
    await _run_bot_websocket(
        monkeypatch,
        lambda: ws,
        gateway_info=_gateway_info(
            remaining=0, shards=1, max_concurrency=1, total=1, reset_after=0
        ),
    )

    assert ws.sent[0]["op"] == 2
    assert fake_clock.sleeps == []


@pytest.mark.asyncio
async def test_run_bot_websocket_multi_shard_reset_after_zero_starts_immediately(
    monkeypatch, fake_clock
):
    all_sockets = [ScriptedWebSocket(_ready_ws_responses()) for _ in range(2)]
    pending_sockets = list(all_sockets)
    await _run_bot_websocket(
        monkeypatch,
        lambda: pending_sockets.pop(0),
        gateway_info=_gateway_info(
            remaining=0, shards=2, max_concurrency=2, total=2, reset_after=0
        ),
    )

    assert not pending_sockets
    assert sorted(sock.sent[0]["d"]["shard"] for sock in all_sockets) == [
        [0, 2],
        [1, 2],
    ]
    assert fake_clock.sleeps == []


@pytest.mark.asyncio
@pytest.mark.parametrize("shards", [1, 2])
async def test_run_bot_websocket_stops_when_total_zero(monkeypatch, shards):
    ws_calls: list[None] = []
    _, tasks = await _run_bot_websocket(
        monkeypatch,
        lambda: ws_calls.append(None),
        gateway_info=_gateway_info(
            remaining=0, shards=shards, max_concurrency=1, total=0, reset_after=0
        ),
    )

    assert not tasks
    assert not ws_calls


@pytest.mark.asyncio
async def test_run_bot_websocket_caps_shards_and_throttles_sessions(
    monkeypatch, fake_clock
):
    all_sockets = [ScriptedWebSocket(_ready_ws_responses()) for _ in range(3)]
    pending_sockets = list(all_sockets)
    await _run_bot_websocket(
        monkeypatch,
        lambda: pending_sockets.pop(0),
        gateway_info=_gateway_info(remaining=3, shards=5, max_concurrency=2),
    )

    assert not pending_sockets
    assert [sock.sent[0]["d"]["shard"] for sock in all_sockets] == [
        [0, 3],
        [1, 3],
        [2, 3],
    ]
    # max_concurrency=2：前两个连接后等待 5s，第三个连接是最后一批无需再等
    assert fake_clock.sleeps == [5.0]


@pytest.mark.asyncio
async def test_run_bot_websocket_manual_shard_disconnects_on_fatal_close(monkeypatch):
    ws = ScriptedWebSocket(_ready_ws_responses())
    adapter, _ = await _run_bot_websocket(
        monkeypatch,
        lambda: ws,
        shard=[1, 2],
    )

    assert ws.sent[0]["d"]["shard"] == [1, 2]
    assert not adapter.bots


@pytest.mark.asyncio
async def test_run_bot_websocket_sharded_keeps_bot_connected(monkeypatch):
    hello = HELLO_PAYLOAD
    first_ws = ScriptedWebSocket([hello, READY_PAYLOAD, WebSocketClosed(4006)])
    reconnect_ws = ScriptedWebSocket([hello, WebSocketClosed(4915)])
    other_shard_ws = ScriptedWebSocket([hello, WebSocketClosed(4915)])
    all_sockets = [first_ws, reconnect_ws, other_shard_ws]
    sockets = list(all_sockets)
    adapter, _ = await _run_bot_websocket(
        monkeypatch,
        lambda: sockets.pop(0),
        gateway_info=_gateway_info(remaining=3, max_concurrency=3),
    )

    # 两个分片各自 Identify；4006 后重置连接状态重新 Identify（非 Resume）
    assert [socket.sent[0]["op"] for socket in all_sockets] == [2, 2, 2]
    assert sorted(socket.sent[0]["d"]["shard"] for socket in all_sockets) == [
        [0, 2],
        [0, 2],
        [1, 2],
    ]
    # 多分片不会因为单个连接关闭而重置 bot 会话或断开 bot
    assert "BOT" in adapter.bots
    assert adapter.bots["BOT"].session_id == "SESSION_1"
