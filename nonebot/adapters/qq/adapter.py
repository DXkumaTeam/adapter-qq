import asyncio
import binascii
from dataclasses import dataclass
import json
import sys
import time
from typing import Any, Literal, cast
from typing_extensions import override

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from nonebot.compat import PYDANTIC_V2, type_validate_json, type_validate_python
from nonebot.drivers import (
    URL,
    ASGIMixin,
    Driver,
    HTTPClientMixin,
    HTTPServerSetup,
    Request,
    Response,
    Timeout,
    WebSocket,
    WebSocketClientMixin,
)
from nonebot.exception import WebSocketClosed
from nonebot.utils import escape_tag

from nonebot import get_plugin_config
from nonebot.adapters import Adapter as BaseAdapter

from .bot import Bot
from .config import BotInfo, Config
from .event import EVENT_CLASSES, Event, EventType, MessageAuditEvent, ReadyEvent
from .exception import ApiNotAvailable
from .models import (
    Dispatch,
    Heartbeat,
    HeartbeatAck,
    Hello,
    Identify,
    InvalidSession,
    Opcode,
    Payload,
    PayloadType,
    Reconnect,
    Resume,
    WebhookVerify,
)
from .store import audit_result
from .utils import API, log

RECONNECT_INTERVAL = 3.0
# Webhook 签名时间戳允许的最大偏差（秒），用于拒绝过期请求重放
WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS = 300.0
# 文档：error-trace/websocket — 4008/4009 可继续 Resume；4000~4999 中其余 QQ
# 错误码需重新 Identify（错误码表把 4001/4002/4010~4014 标为不可重试 IDENTIFY，
# 但「简单处理逻辑」称其他错误重新发起 Identify，这里按后者处理）；
# 4914/4915 不可再连接。普通传输层关闭（无码或 <4000）按文档「断开重连后发
# Resume」保留会话。
WS_RESUMABLE_CLOSE_CODES = frozenset({4008, 4009})
WS_FATAL_CLOSE_CODES = frozenset({4914, 4915})
# 文档：max_concurrency 为每 5s 可创建的 Session 数
SESSION_START_WINDOW_SECONDS = 5.0
# 文档：total 为每 24 小时可创建 Session 数，重置后按该周期滚动
SESSION_START_RESET_INTERVAL_SECONDS = 24 * 60 * 60


def _is_qq_error_close_code(code: int | None) -> bool:
    return code is not None and 4000 <= code <= 4999


@dataclass
class _ConnectionState:
    """单个 WebSocket 连接的会话状态，分片时各连接独立维护。"""

    shard: tuple[int, int]
    single_connection: bool
    session_id: str | None = None
    sequence: int | None = None

    @property
    def ready(self) -> bool:
        return self.session_id is not None

    def reset(self) -> None:
        self.session_id = None
        self.sequence = None


async def _limiter_sleep(delay: float) -> None:
    await asyncio.sleep(delay)


@dataclass(eq=False)
class _SessionPermit:
    started_at: float
    cycle: int
    state: Literal["pending", "released", "consumed"] = "pending"


class _SessionStartLimiter:
    """限制新建 WebSocket Session：5 秒滑动窗口内最多 max_concurrency 个，
    且不超过 remaining；remaining 耗尽后按 reset_after 等待重置。
    仅 Identify 新建 Session 时消耗配额。"""

    def __init__(
        self,
        remaining: int,
        max_concurrency: int,
        *,
        total: int | None = None,
        reset_after_ms: int | None = None,
    ):
        initial = max(remaining, 0)
        self.remaining = initial
        self.max_concurrency = max(max_concurrency, 1)
        self.total = max(total, initial) if total is not None else initial
        self._lock = asyncio.Lock()
        self._starts: list[_SessionPermit] = []
        self._pending: set[_SessionPermit] = set()
        self._cycle = 0
        self._wake = asyncio.Event()
        # 未提供 reset_after 视为没有重置计时；0 表示已到重置时间
        self._reset_at: float | None = None
        if reset_after_ms is not None and self.total > 0:
            self._reset_at = time.monotonic() + max(reset_after_ms, 0) / 1000

    def _wake_waiters(self) -> None:
        self._wake.set()
        self._wake = asyncio.Event()

    def _refresh_remaining(self, now: float) -> None:
        if self._reset_at is not None and now >= self._reset_at:
            self.remaining = self.total
            self._cycle += 1
            self._reset_at = now + SESSION_START_RESET_INTERVAL_SECONDS

    def _available_delay(self, now: float) -> float | None:
        """可立即获取返回 0；需等待返回秒数；等待在途许可释放返回 inf；
        无法恢复返回 None。"""
        self._refresh_remaining(now)
        if self.remaining > 0:
            return 0.0
        if self._reset_at is not None:
            return max(self._reset_at - now, 0.0)
        if self._pending:
            return float("inf")
        return None

    @staticmethod
    async def _cancel_tasks(*tasks: asyncio.Task) -> None:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _sleep_or_wake(self, delay: float, wake: asyncio.Event) -> None:
        if delay == float("inf"):
            await wake.wait()
            return
        sleep_task = asyncio.create_task(_limiter_sleep(delay))
        wake_task = asyncio.create_task(wake.wait())
        try:
            done, pending = await asyncio.wait(
                {sleep_task, wake_task}, return_when=asyncio.FIRST_COMPLETED
            )
        except BaseException:
            await self._cancel_tasks(sleep_task, wake_task)
            raise
        await self._cancel_tasks(*pending)
        for task in done:
            if not task.cancelled() and task.exception() is not None:
                raise task.exception()  # type: ignore[misc]

    def planned_shards(self, requested: int) -> int | None:
        """启动时规划分片连接数；配额耗尽且无法重置时返回 None。"""
        self._refresh_remaining(time.monotonic())
        if self.remaining > 0:
            return min(max(requested, 1), self.remaining)
        if self._reset_at is None or self.total <= 0:
            return None
        return min(max(requested, 1), self.total)

    async def acquire(self) -> _SessionPermit | None:
        """获取一次新建 Session 许可；无可用配额且无法恢复时返回 None。"""
        while True:
            async with self._lock:
                now = time.monotonic()
                delay = self._available_delay(now)
                if delay is None:
                    return None
                if delay <= 0:
                    self._starts = [
                        permit
                        for permit in self._starts
                        if now - permit.started_at < SESSION_START_WINDOW_SECONDS
                    ]
                    if len(self._starts) < self.max_concurrency:
                        permit = _SessionPermit(started_at=now, cycle=self._cycle)
                        self._starts.append(permit)
                        self._pending.add(permit)
                        self.remaining -= 1
                        return permit
                    delay = max(
                        SESSION_START_WINDOW_SECONDS
                        - (now - self._starts[0].started_at),
                        0.0,
                    )
                wake = self._wake
            await self._sleep_or_wake(delay, wake)

    def consume(self, permit: _SessionPermit) -> None:
        """Session 已创建（收到 READY），配额正式生效、不再回滚。"""
        if permit.state != "pending":
            return
        permit.state = "consumed"
        self._pending.discard(permit)
        self._refresh_remaining(time.monotonic())
        # 跨 reset 周期消费的许可在旧周期扣过配额，新周期需重新扣减
        if permit.cycle != self._cycle and self.remaining > 0:
            self.remaining -= 1
        self._wake_waiters()

    async def release(self, permit: _SessionPermit) -> None:
        """Session 未创建时回滚配额与窗口占用；已消费或重复调用为空操作。"""
        async with self._lock:
            if permit.state != "pending":
                return
            permit.state = "released"
            self._pending.discard(permit)
            self._refresh_remaining(time.monotonic())
            # 跨重置周期的旧许可只归还它所属周期的配额
            if permit.cycle == self._cycle and self.remaining < self.total:
                self.remaining += 1
            try:
                self._starts.remove(permit)
            except ValueError:
                # 槽位可能已被 5 秒窗口裁剪
                pass
            self._wake_waiters()


class Adapter(BaseAdapter):
    @override
    def __init__(self, driver: Driver, **kwargs: Any):
        super().__init__(driver, **kwargs)

        self.qq_config: Config = get_plugin_config(Config)

        self.tasks: set["asyncio.Task"] = set()
        self.setup()

    @classmethod
    @override
    def get_name(cls) -> str:
        return "QQ"

    def setup(self) -> None:
        if not isinstance(self.driver, HTTPClientMixin):
            raise RuntimeError(
                f"Current driver {self.config.driver} does not support "
                "http client requests! "
                "QQ Adapter need a HTTPClient Driver to work."
            )

        if any(bot.use_websocket for bot in self.qq_config.qq_bots) and not isinstance(
            self.driver, WebSocketClientMixin
        ):
            raise RuntimeError(
                f"Current driver {self.config.driver} does not support "
                "websocket client! "
                "QQ Adapter need a WebSocketClient Driver to work."
            )

        if not all(
            bot.use_websocket for bot in self.qq_config.qq_bots
        ) and not isinstance(self.driver, ASGIMixin):
            raise RuntimeError(
                f"Current driver {self.config.driver} does not support "
                "ASGI server! "
                "QQ Adapter need a ASGI Driver to receive webhook."
            )
        self.on_ready(self.startup)
        self.driver.on_shutdown(self.shutdown)

    async def startup(self) -> None:
        api_base = self.get_api_base()
        log("DEBUG", f"QQ api base url: <y>{escape_tag(str(api_base))}</y>")

        if isinstance(self.driver, ASGIMixin):
            self.setup_http_server(
                HTTPServerSetup(
                    URL("/qq/"),
                    "POST",
                    f"{self.get_name()} Root Webhook",
                    self._handle_http,
                ),
            )
            self.setup_http_server(
                HTTPServerSetup(
                    URL("/qq/webhook"),
                    "POST",
                    f"{self.get_name()} Webhook",
                    self._handle_http,
                ),
            )
            self.setup_http_server(
                HTTPServerSetup(
                    URL("/qq/webhook/"),
                    "POST",
                    f"{self.get_name()} Webhook Slash",
                    self._handle_http,
                ),
            )

        for bot in self.qq_config.qq_bots:
            if not bot.use_websocket:
                continue
            task = asyncio.create_task(self.run_bot_websocket(bot))
            task.add_done_callback(self.tasks.discard)
            self.tasks.add(task)

    async def shutdown(self) -> None:
        for task in self.tasks:
            if not task.done():
                task.cancel()

        await asyncio.gather(
            *(asyncio.wait_for(task, timeout=10) for task in self.tasks),
            return_exceptions=True,
        )

    async def run_bot_websocket(self, bot_info: BotInfo) -> None:
        bot = Bot(self, bot_info.id, bot_info)

        # get sharded gateway url；启动期获取失败时持续重试，避免 Bot 永久离线
        while True:
            try:
                gateway_info = await bot.shard_url_get()
                ws_url = URL(gateway_info.url)
                if self.qq_config.qq_custom_gateway_url:
                    ws_url = self.qq_config.qq_custom_gateway_url
                break
            except Exception as e:
                log(
                    "ERROR",
                    "<r><bg #f8bbd0>Failed to get gateway info.</bg #f8bbd0></r>",
                    e,
                )
                await asyncio.sleep(RECONNECT_INTERVAL)

        limit = gateway_info.session_start_limit
        limiter = _SessionStartLimiter(
            remaining=limit.remaining,
            max_concurrency=limit.max_concurrency,
            total=limit.total,
            reset_after_ms=limit.reset_after,
        )
        shards = limiter.planned_shards(gateway_info.shards or 1)
        if shards is None:
            self._log_session_limit_exhausted()
            return

        # start connection in single shard mode
        if bot_info.shard is not None:
            state = _ConnectionState(shard=bot_info.shard, single_connection=True)
            task = asyncio.create_task(
                self._forward_ws(bot, ws_url, state, limiter=limiter)
            )
            task.add_done_callback(self.tasks.discard)
            self.tasks.add(task)
            return

        # start connection in sharding mode
        # 每个机器人创建的连接数不能超过 remaining（耗尽后按重置后的 total），
        # 每 5 秒最多启动 max_concurrency 个 Session
        for i in range(shards):
            state = _ConnectionState(shard=(i, shards), single_connection=shards == 1)
            task = asyncio.create_task(
                self._forward_ws(bot, ws_url, state, limiter=limiter)
            )
            task.add_done_callback(self.tasks.discard)
            self.tasks.add(task)

    @staticmethod
    def _log_session_limit_exhausted() -> None:
        log(
            "ERROR",
            "<r><bg #f8bbd0>Failed to establish connection to QQ "
            "because of session start limit.</bg #f8bbd0></r>",
        )

    @staticmethod
    def _reset_connection(bot: Bot, state: _ConnectionState) -> None:
        state.reset()
        if state.single_connection:
            bot.reset()

    async def _forward_ws(
        self,
        bot: Bot,
        ws_url: URL,
        state: _ConnectionState,
        limiter: _SessionStartLimiter | None = None,
    ) -> None:
        # ws setup request
        request = Request(
            "GET",
            ws_url,
            timeout=Timeout(connect=30.0, read=None, close=30.0),
        )
        heartbeat_task: "asyncio.Task | None" = None

        while True:
            # Resume 不新建 Session，不占用 remaining；新建 Session 先取得许可
            # 再连接，旧连接关闭后才在 finally 回滚未消费许可并退避重连
            permit: _SessionPermit | None = None
            if not state.ready and limiter is not None:
                permit = await limiter.acquire()
                if permit is None:
                    self._log_session_limit_exhausted()
                    return
            try:
                async with self.websocket(request) as ws:
                    log(
                        "DEBUG",
                        (
                            "WebSocket Connection to "
                            f"{escape_tag(str(ws_url))} established"
                        ),
                    )

                    try:
                        heartbeat_interval = await self._hello(bot, ws, state)
                        if heartbeat_interval is not None:
                            auth_result = await self._authenticate(
                                bot, ws, state, limiter=limiter, permit=permit
                            )
                            if auth_result is False:
                                self._log_session_limit_exhausted()
                                return
                            if auth_result:
                                heartbeat_task = asyncio.create_task(
                                    self._heartbeat(ws, heartbeat_interval, state)
                                )

                                # process events
                                await self._loop(bot, ws, state)
                    except WebSocketClosed as e:
                        log(
                            "ERROR",
                            "<r><bg #f8bbd0>WebSocket Closed</bg #f8bbd0></r>",
                            e,
                        )
                        if e.code in WS_FATAL_CLOSE_CODES:
                            log(
                                "ERROR",
                                f"WebSocket closed with fatal code {e.code}, "
                                "stop reconnecting",
                            )
                            return
                        if (
                            _is_qq_error_close_code(e.code)
                            and e.code not in WS_RESUMABLE_CLOSE_CODES
                        ):
                            # 4006/4007 等 QQ 错误码不能 Resume，下次重新 Identify
                            self._reset_connection(bot, state)
                    except Exception as e:
                        log(
                            "ERROR",
                            (
                                "<r><bg #f8bbd0>"
                                "Error while process data from websocket "
                                f"{escape_tag(str(ws_url))}. Trying to reconnect..."
                                "</bg #f8bbd0></r>"
                            ),
                            e,
                        )
                    finally:
                        if heartbeat_task:
                            heartbeat_task.cancel()
                            heartbeat_task = None
                        if state.single_connection and bot.self_id in self.bots:
                            self.bot_disconnect(bot)

            except Exception as e:
                log(
                    "ERROR",
                    (
                        "<r><bg #f8bbd0>"
                        "Error while setup websocket to "
                        f"{escape_tag(str(ws_url))}. Trying to reconnect..."
                        "</bg #f8bbd0></r>"
                    ),
                    e,
                )
            finally:
                if permit is not None and limiter is not None:
                    await limiter.release(permit)

            await asyncio.sleep(RECONNECT_INTERVAL)

    async def _hello(
        self,
        bot: Bot,
        ws: WebSocket,
        state: _ConnectionState,
    ) -> int | None:
        """接收并处理服务器的 Hello 事件"""
        try:
            payload = await self.receive_payload(bot, ws, state)
            assert isinstance(payload, Hello), (
                f"Received unexpected payload: {payload!r}"
            )
            return payload.data.heartbeat_interval
        except WebSocketClosed:
            # 交给 _forward_ws 按关闭码决定重置、停止或 resume
            raise
        except Exception as e:
            log(
                "ERROR",
                (
                    "<r><bg #f8bbd0>"
                    "Error while receiving server hello event"
                    "</bg #f8bbd0></r>"
                ),
                e,
            )

    async def _authenticate(
        self,
        bot: Bot,
        ws: WebSocket,
        state: _ConnectionState,
        limiter: _SessionStartLimiter | None = None,
        permit: _SessionPermit | None = None,
    ) -> Literal[True, False] | None:
        """鉴权连接"""
        owned_permit: _SessionPermit | None = None
        try:
            if not state.ready:
                token = await bot._get_authorization_header()
                payload = type_validate_python(
                    Identify,
                    {
                        "data": {
                            "token": token,
                            "intents": bot.bot_info.intent.to_int(),
                            "shard": state.shard,
                            "properties": {
                                "$os": sys.platform,
                                "$language": f"python {sys.version}",
                                "$sdk": "NoneBot2",
                            },
                        }
                    },
                )
                if limiter is not None and permit is None:
                    owned_permit = await limiter.acquire()
                    if owned_permit is None:
                        return False
                    permit = owned_permit
            else:
                payload = type_validate_python(
                    Resume,
                    {
                        "data": {
                            "token": await bot._get_authorization_header(),
                            "session_id": state.session_id,
                            "seq": state.sequence if state.sequence is not None else 0,
                        }
                    },
                )

            try:
                await ws.send(self.payload_to_json(payload))
            except Exception as e:
                log(
                    "ERROR",
                    "<r><bg #f8bbd0>Error while sending "
                    + ("Identify" if isinstance(payload, Identify) else "Resume")
                    + " event</bg #f8bbd0></r>",
                    e,
                )
                return

            ready_event = None
            if isinstance(payload, Identify):
                # https://bot.q.qq.com/wiki/develop/api/gateway/reference.html#_2-%E9%89%B4%E6%9D%83%E8%BF%9E%E6%8E%A5
                # 鉴权成功之后，后台会下发一个 Ready Event；收到 READY 即服务端
                # 已创建 Session，之后本地解析/handle 异常不再回滚配额
                payload = await self.receive_payload(bot, ws, state)
                if isinstance(payload, InvalidSession):
                    log(
                        "WARNING",
                        "Received invalid session event from server. "
                        "Try to reconnect...",
                    )
                    return
                elif not isinstance(payload, Dispatch):
                    log(
                        "ERROR",
                        "Received unexpected payload while authenticating: "
                        f"{escape_tag(repr(payload))}",
                    )
                    return

                if (
                    payload.type == EventType.READY
                    and limiter is not None
                    and permit is not None
                ):
                    limiter.consume(permit)

                ready_event = self.payload_to_event(payload)
                if not isinstance(ready_event, ReadyEvent):
                    log(
                        "ERROR",
                        "Received unexpected event while authenticating: "
                        f"{escape_tag(repr(ready_event))}",
                    )
                    return

                bot.on_ready(ready_event)
                state.session_id = ready_event.session_id
                if state.sequence is None:
                    state.sequence = payload.sequence

            # only connect for single shard
            if bot.self_id not in self.bots:
                self.bot_connect(bot)
                log(
                    "INFO",
                    f"<y>Bot {escape_tag(bot.self_id)}</y> connected",
                )

            if ready_event:
                task = asyncio.create_task(bot.handle_event(ready_event))
                task.add_done_callback(self.tasks.discard)
                self.tasks.add(task)

            return True
        finally:
            if owned_permit is not None and limiter is not None:
                await limiter.release(owned_permit)

    async def _send_heartbeat(self, ws: WebSocket, state: _ConnectionState) -> None:
        payload = type_validate_python(Heartbeat, {"data": state.sequence})
        try:
            await ws.send(self.payload_to_json(payload))
        except Exception as e:
            log("WARNING", "Error while sending heartbeat, Ignored!", e)

    async def _heartbeat(
        self,
        ws: WebSocket,
        heartbeat_interval: int,
        state: _ConnectionState,
    ):
        """心跳"""
        while True:
            if state.ready:
                log("TRACE", f"Heartbeat {state.sequence}")
                await self._send_heartbeat(ws, state)
            await asyncio.sleep(heartbeat_interval / 1000)

    async def _loop(
        self,
        bot: Bot,
        ws: WebSocket,
        state: _ConnectionState,
    ):
        """接收并处理事件"""
        while True:
            payload = await self.receive_payload(bot, ws, state)
            log(
                "TRACE",
                f"Received payload: {escape_tag(repr(payload))}",
            )
            if isinstance(payload, Dispatch):
                self.dispatch_event(bot, payload)
            elif isinstance(payload, Heartbeat):
                log("TRACE", "Received heartbeat from server")
                await self._send_heartbeat(ws, state)
            elif isinstance(payload, HeartbeatAck):
                log("TRACE", "Heartbeat ACK")
                continue
            elif isinstance(payload, Reconnect):
                log(
                    "WARNING",
                    "Received reconnect event from server. Try to reconnect...",
                )
                break
            elif isinstance(payload, InvalidSession):
                self._reset_connection(bot, state)
                log(
                    "ERROR",
                    "Received invalid session event from server. Try to reconnect...",
                )
                break
            else:
                log(
                    "WARNING",
                    f"Unknown payload from server: {escape_tag(repr(payload))}",
                )

    async def receive_payload(
        self,
        bot: Bot,
        ws: WebSocket,
        state: _ConnectionState,
    ) -> Payload:
        return self.data_to_payload(bot, await ws.receive(), state)

    async def _handle_http(self, request: Request) -> Response:
        bot_id = request.headers.get("X-Bot-Appid")
        if not bot_id:
            log("WARNING", "Missing X-Bot-Appid header in request")
            return Response(403, content="Missing X-Bot-Appid header")
        elif bot_id in self.bots:
            bot = cast(Bot, self.bots[bot_id])
        elif bot_info := next(
            (bot_info for bot_info in self.qq_config.qq_bots if bot_info.id == bot_id),
            None,
        ):
            bot = Bot(self, bot_id, bot_info)
        else:
            log("ERROR", f"Bot {bot_id} not found")
            return Response(403, content="Bot not found")

        if request.content is None:
            return Response(400, content="Missing request content")

        try:
            payload = self.data_to_payload(bot, request.content)
        except Exception as e:
            log(
                "ERROR",
                "<r><bg #f8bbd0>Error while parsing data from webhook</bg #f8bbd0></r>",
                e,
            )
            return Response(400, content="Invalid request content")

        log(
            "TRACE",
            f"Received payload: {escape_tag(repr(payload))}",
        )
        if isinstance(payload, WebhookVerify):
            log("INFO", "Received qq webhook verify request")
            return self._webhook_verify(bot, payload)

        if self.qq_config.qq_verify_webhook and (
            response := self._check_signature(bot, request)
        ):
            return response

        # ensure bot self info
        if not bot._self_info:
            bot.self_info = await bot.me()

        if bot.self_id not in self.bots:
            self.bot_connect(bot)

        if isinstance(payload, Dispatch):
            self.dispatch_event(bot, payload)

        return Response(
            200,
            headers={"Content-Type": "application/json"},
            content=json.dumps({"op": Opcode.HTTP_CALLBACK_ACK, "d": 0}),
        )

    def _get_ed25519_key(self, bot: Bot) -> Ed25519PrivateKey:
        secret = bot.bot_info.secret.encode()
        if not secret:
            raise ValueError("Bot secret cannot be empty")
        seed = secret
        while len(seed) < 32:
            seed += secret
        seed = seed[:32]
        return Ed25519PrivateKey.from_private_bytes(seed)

    def _webhook_verify(self, bot: Bot, payload: WebhookVerify) -> Response:
        plain_token = payload.data.plain_token
        event_ts = payload.data.event_ts
        # 回调校验请求未带签名；若 plain_token 本身是 JSON 对象，调用方可把任意
        # 事件 body 当 token 换取 timestamp+body 的签名，形成验签预言机。
        try:
            parsed_token = json.loads(plain_token)
        except (TypeError, ValueError):
            parsed_token = None
        if isinstance(parsed_token, dict):
            log("WARNING", "Invalid webhook verify plain_token")
            return Response(400, content="Invalid plain_token")

        try:
            private_key = self._get_ed25519_key(bot)
        except Exception as e:
            log("ERROR", "Failed to create private key", e)
            return Response(500, content="Failed to create private key")

        msg = f"{event_ts}{plain_token}".encode()
        try:
            signature = private_key.sign(msg)
            signature_hex = binascii.hexlify(signature).decode()
        except Exception as e:
            log("ERROR", "Failed to sign message", e)
            return Response(500, content="Failed to sign message")

        return Response(
            200,
            content=json.dumps(
                {"plain_token": plain_token, "signature": signature_hex}
            ),
        )

    def _check_signature(self, bot: Bot, request: Request) -> Response | None:
        signature = request.headers.get("X-Signature-Ed25519")
        timestamp = request.headers.get("X-Signature-Timestamp")
        if not signature or not timestamp:
            log("WARNING", "Missing signature or timestamp in request")
            return Response(403, content="Missing signature or timestamp")

        if request.content is None:
            return Response(400, content="Missing request content")

        try:
            timestamp_value = int(timestamp)
        except (TypeError, ValueError):
            log("WARNING", "Signature timestamp is not an integer")
            return Response(403, content="Invalid signature timestamp")
        now = time.time()
        if (
            timestamp_value < now - WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS
            or timestamp_value > now + WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS
        ):
            log("WARNING", "Signature timestamp is outside tolerance")
            return Response(403, content="Invalid signature timestamp")

        try:
            private_key = self._get_ed25519_key(bot)
            public_key = private_key.public_key()
        except Exception as e:
            log("ERROR", "Failed to create public key", e)
            return Response(500, content="Failed to create public key")

        try:
            signature = binascii.unhexlify(signature)
        except (binascii.Error, ValueError):
            log("WARNING", "Signature is not valid hex")
            return Response(403, content="Invalid signature")
        if len(signature) != 64 or signature[63] & 224 != 0:
            log("WARNING", "Invalid signature in request")
            return Response(403, content="Invalid signature")

        body = (
            request.content.encode()
            if isinstance(request.content, str)
            else request.content
        )
        msg = timestamp.encode() + body
        try:
            public_key.verify(signature, msg)
        except InvalidSignature:
            log("WARNING", "Invalid signature in request")
            return Response(403, content="Invalid signature")
        except Exception as e:
            log("ERROR", "Failed to verify signature", e)
            return Response(403, content="Failed to verify signature")

    def get_auth_base(self) -> URL:
        return URL(str(self.qq_config.qq_auth_base))

    def get_api_base(self) -> URL:
        return URL(str(self.qq_config.qq_api_base))

    @staticmethod
    def data_to_payload(
        bot: Bot,
        data: str | bytes,
        state: _ConnectionState | None = None,
    ) -> Payload:
        payload = type_validate_json(PayloadType, data)
        if state is not None and payload.sequence is not None:
            state.sequence = payload.sequence
        if isinstance(payload, Dispatch):
            bot.on_dispatch(payload)
        return payload

    @staticmethod
    def payload_to_json(payload: Payload) -> str:
        if PYDANTIC_V2:
            return payload.model_dump_json(by_alias=True)

        return payload.json(by_alias=True)

    def dispatch_event(self, bot: Bot, payload: Dispatch):
        try:
            event = self.payload_to_event(payload)
        except Exception as e:
            log(
                "WARNING",
                f"Failed to parse event {escape_tag(repr(payload))}",
                e,
            )
        else:
            if isinstance(event, MessageAuditEvent):
                audit_result.add_result(event)
            task = asyncio.create_task(bot.handle_event(event))
            task.add_done_callback(self.tasks.discard)
            self.tasks.add(task)

    @staticmethod
    def payload_to_event(payload: Dispatch) -> Event:
        EventClass = EVENT_CLASSES.get(payload.type, None)
        data = payload.data if isinstance(payload.data, dict) else {}
        if EventClass is None:
            log("WARNING", f"Unknown payload type: {payload.type}")
            event = type_validate_python(Event, {"event_id": payload.id, **data})
            event.__type__ = payload.type  # type: ignore
            return event
        return type_validate_python(EventClass, {"event_id": payload.id, **data})

    @override
    async def _call_api(self, bot: Bot, api: str, **data: Any) -> Any:
        log("DEBUG", f"Bot {bot.bot_info.id} calling API <y>{api}</y>")
        api_handler: API | None = getattr(bot.__class__, api, None)
        if api_handler is None:
            raise ApiNotAvailable
        return await api_handler(bot, **data)
