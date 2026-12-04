"""进程内滑动窗口限频：每用户每群 1 秒 1 条。"""
from __future__ import annotations

import time
from collections import deque


class RateLimiter:
    def __init__(self, window_seconds: float = 1.0, max_events: int = 1):
        self.window = float(window_seconds)
        self.max_events = int(max_events)
        self._events: dict[tuple[str, str], deque] = {}

    def allow(self, group_key: str, name: str,
              now: float | None = None) -> bool:
        moment = time.monotonic() if now is None else float(now)
        key = (group_key, name)
        window = self._events.setdefault(key, deque())
        cutoff = moment - self.window
        while window and window[0] <= cutoff:
            window.popleft()
        if len(window) >= self.max_events:
            return False
        window.append(moment)
        if len(self._events) > 5000:
            stale = [k for k, v in self._events.items()
                     if not v or v[-1] < cutoff]
            for item in stale:
                self._events.pop(item, None)
        return True
