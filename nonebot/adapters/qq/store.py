import asyncio
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .event import MessageAuditEvent


class AuditResultStore:
    def __init__(self) -> None:
        self._waiters: dict[str, set[asyncio.Future]] = {}
        self._pending: dict[str, "MessageAuditEvent"] = {}

    def add_result(self, result: "MessageAuditEvent"):
        audit_id = result.audit_id
        if not audit_id:
            raise ValueError("audit_id cannot be empty")
        waiters = self._waiters.pop(audit_id, None)
        if waiters:
            for future in waiters:
                if not future.done():
                    future.set_result(result)
        else:
            # 审核事件早于 fetch 到达，或结果已被消费，先缓存
            self._pending[audit_id] = result

    async def fetch(
        self, audit_id: str, timeout: float | None = None
    ) -> "MessageAuditEvent":
        if result := self._pending.pop(audit_id, None):
            return result
        future = asyncio.get_running_loop().create_future()
        self._waiters.setdefault(audit_id, set()).add(future)
        try:
            return await asyncio.wait_for(future, timeout)
        finally:
            waiters = self._waiters.get(audit_id)
            if waiters is not None:
                waiters.discard(future)
                if not waiters:
                    self._waiters.pop(audit_id, None)


audit_result = AuditResultStore()
