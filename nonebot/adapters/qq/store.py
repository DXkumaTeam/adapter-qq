import asyncio
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .event import MessageAuditEvent


class AuditResultStore:
    def __init__(self) -> None:
        self._futures: dict[str, asyncio.Future] = {}
        self._pending: dict[str, "MessageAuditEvent"] = {}

    def add_result(self, result: "MessageAuditEvent"):
        audit_id = result.audit_id
        if not audit_id:
            raise ValueError("audit_id cannot be empty")
        future = self._futures.get(audit_id)
        if future is not None and not future.done():
            future.set_result(result)
        else:
            # 审核事件早于 fetch 到达，或结果已被消费，先缓存
            self._pending[audit_id] = result

    async def fetch(
        self, audit_id: str, timeout: float | None = None
    ) -> "MessageAuditEvent":
        future = asyncio.get_event_loop().create_future()
        self._futures[audit_id] = future
        if result := self._pending.pop(audit_id, None):
            future.set_result(result)
        try:
            return await asyncio.wait_for(future, timeout)
        finally:
            self._futures.pop(audit_id, None)


audit_result = AuditResultStore()
