"""Sliding-window call budget (per minute and per day). Pure, clock-injectable."""
from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable

KIND_VIEWER = "viewer"  # viewer mentions: capped to a share of the daily budget
KIND_OTHER = "other"  # broadcaster replies, unprompted comments, fallback calls


class CallBudget:
    def __init__(
        self,
        max_per_min: int,
        max_per_day: int,
        clock: Callable[[], float] = time.monotonic,
        *,
        viewer_share: float = 0.6,
    ) -> None:
        self._max_min = max_per_min
        self._max_day = max_per_day
        self._max_viewer_day = int(max_per_day * max(0.0, min(1.0, viewer_share)))
        self._clock = clock
        self._min: deque[float] = deque()
        self._day: deque[float] = deque()
        self._viewer_day: deque[float] = deque()

    @staticmethod
    def _prune(q: deque[float], now: float, window: float) -> None:
        while q and now - q[0] >= window:
            q.popleft()

    def try_acquire(self, kind: str = KIND_OTHER) -> bool:
        """Reserve one call if the limits allow it; otherwise return False.

        kind="viewer" additionally counts against the reserved viewer share of the
        daily budget, so viewers cannot starve broadcaster/unprompted calls.
        """
        now = self._clock()
        self._prune(self._min, now, 60.0)
        self._prune(self._day, now, 86400.0)
        self._prune(self._viewer_day, now, 86400.0)
        if len(self._min) >= self._max_min or len(self._day) >= self._max_day:
            return False
        if kind == KIND_VIEWER:
            if len(self._viewer_day) >= self._max_viewer_day:
                return False
            self._viewer_day.append(now)
        self._min.append(now)
        self._day.append(now)
        return True

    @property
    def used_today(self) -> int:
        self._prune(self._day, self._clock(), 86400.0)
        return len(self._day)
