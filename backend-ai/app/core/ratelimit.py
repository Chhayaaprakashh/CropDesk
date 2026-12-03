"""Small in-memory sliding-window rate limiter (single process; use a shared store if you scale out)."""
from __future__ import annotations

import time
from collections import deque


class RateLimiter:
    def __init__(self, limit: int, window_s: float, clock=time.monotonic):
        self.limit, self.window, self.clock = limit, window_s, clock
        self._hits: dict[str, deque[float]] = {}

    def _live(self, key: str) -> deque[float]:
        q = self._hits.setdefault(key, deque())
        cutoff = self.clock() - self.window
        while q and q[0] <= cutoff:
            q.popleft()
        if not q:
            del self._hits[key]
            return self._hits.setdefault(key, deque())
        return q

    def blocked(self, key: str) -> bool:
        return len(self._live(key)) >= self.limit

    def record(self, key: str) -> None:
        self._live(key).append(self.clock())

    def hit(self, key: str) -> bool:
        """Record an attempt; False means the caller is over the limit."""
        if self.blocked(key):
            return False
        self.record(key)
        return True
