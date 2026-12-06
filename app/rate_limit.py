"""Per-customer rate limiting (step 12b): protects LLM cost, returns 429 + Retry-After.

`limits` directly (moving window, in-memory storage) instead of slowapi: the key is the
authenticated customer (not the client IP), and the limit string lives in Settings.

In-memory counters are per process. With more than one API process/task (step 15) the
counters must move to shared storage (`limits` supports Redis: swap MemoryStorage for
RedisStorage) or to the edge (WAF rate-based rule, step 16).
"""

import math
import time
from dataclasses import dataclass, field

from limits import RateLimitItem, parse
from limits.storage import MemoryStorage
from limits.strategies import MovingWindowRateLimiter


@dataclass(frozen=True)
class Decision:
    allowed: bool
    retry_after_s: int = 0  # whole seconds, for the Retry-After header


@dataclass
class CustomerRateLimiter:
    """One limiter per limit string; `hit(namespace, customer_id)` per request."""

    limit: str  # e.g. "20/minute", "5/second;100/hour"
    _items: list[RateLimitItem] = field(init=False)
    _limiter: MovingWindowRateLimiter = field(init=False)

    def __post_init__(self) -> None:
        self._items = [parse(part) for part in self.limit.split(";") if part.strip()]
        if not self._items:
            raise ValueError(f"empty rate limit: {self.limit!r}")
        self._limiter = MovingWindowRateLimiter(MemoryStorage())

    def hit(self, namespace: str, key: str) -> Decision:
        # test-then-hit: a rejected request must not consume quota in the other windows.
        for item in self._items:
            if not self._limiter.test(item, namespace, key):
                stats = self._limiter.get_window_stats(item, namespace, key)
                return Decision(False, max(1, math.ceil(stats.reset_time - time.time())))
        for item in self._items:
            self._limiter.hit(item, namespace, key)
        return Decision(True)
