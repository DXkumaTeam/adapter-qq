import asyncio
from collections import OrderedDict
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .event import MessageAuditEvent


class AuditResultStore:
    DEFAULT_MAX_PENDING = 256

    def __init__(self, max_pending: int = DEFAULT_MAX_PENDING) -> None:
        if max_pending < 1:
            raise ValueError("max_pending must be positive")
        self._max_pending = max_pending
        self._waiters: dict[str, set[asyncio.Future]] = {}
        self._pending: OrderedDict[str, "MessageAuditEvent"] = OrderedDict()

    def add_result(self, result: "MessageAuditEvent"):
        audit_id = result.audit_id
        if not audit_id:
            raise ValueError("audit_id cannot be empty")
        waiters = self._waiters.pop(audit_id, None)
        if waiters:
            self._pending.pop(audit_id, None)
            for future in waiters:
                if not future.done():
                    future.set_result(result)
        else:
            # 审核事件早于 fetch 到达，或结果已被消费，先缓存；超出上限时淘汰最旧项
            self._pending[audit_id] = result
            self._pending.move_to_end(audit_id)
            while len(self._pending) > self._max_pending:
                self._pending.popitem(last=False)

    async def fetch(
        self, audit_id: str, timeout: float | None = None
    ) -> "MessageAuditEvent":
        result = self._pending.pop(audit_id, None)
        if result is not None:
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
