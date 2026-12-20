"""Pure send-rate guard and text helpers for Twitch chat. No I/O, no Twitch imports.

The clock is injectable so tests never sleep.
"""
from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

# Twitch: 20 msgs / 30 s per channel for non-mods, 500 chars per message.
HARD_CAP_PER_WINDOW = 20
WINDOW_S = 30.0
DUPLICATE_WINDOW_S = 30.0
TWITCH_MAX_CHARS = 500
TWITCH_FLOOR_INTERVAL_S = 1.0  # never send faster than 1 msg/s


@dataclass(frozen=True, slots=True)
class GuardDecision:
    allowed: bool
    reason: str = ""  # "", "interval", "window_cap", "duplicate"
    retry_after_s: float = 0.0


def normalize_text(text: str) -> str:
    """Collapse whitespace; used for sending and for duplicate comparison."""
    return " ".join(text.split())


def truncate_text(text: str, max_chars: int) -> str:
    """Normalize whitespace and cut to ``max_chars`` (never above Twitch's 500).

    Prefers cutting at a word boundary and appends an ellipsis when it cuts.
    """
    limit = max(1, min(max_chars, TWITCH_MAX_CHARS))
    text = normalize_text(text)
    if len(text) <= limit:
        return text
    if limit == 1:
        return text[:1]
    cut = text[: limit - 1]
    space = cut.rfind(" ")
    if space >= (limit - 1) * 0.6:
        cut = cut[:space]
    return cut.rstrip(" ,;:-") + "…"


class SendRateGuard:
    """Enforces a minimum interval, a sliding-window cap and duplicate suppression."""

    def __init__(
        self,
        min_interval_s: float,
        *,
        priority_min_interval_s: float = 3.0,
        max_per_window: int = HARD_CAP_PER_WINDOW,
        window_s: float = WINDOW_S,
        duplicate_window_s: float = DUPLICATE_WINDOW_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._min_interval_s = max(TWITCH_FLOOR_INTERVAL_S, min_interval_s)
        self._priority_interval_s = max(TWITCH_FLOOR_INTERVAL_S, priority_min_interval_s)
        self._max_per_window = max_per_window
        self._window_s = window_s
        self._dup_window_s = duplicate_window_s
        self._clock = clock
        self._sent: deque[float] = deque()
        self._last_sent: float | None = None
        self._recent_text: dict[str, float] = {}

    def _prune(self, now: float) -> None:
        while self._sent and now - self._sent[0] >= self._window_s:
            self._sent.popleft()
        for key in [k for k, t in self._recent_text.items() if now - t >= self._dup_window_s]:
            del self._recent_text[key]

    def _gate(self, now: float, priority: bool) -> GuardDecision:
        """Interval and window checks only (no duplicate rule). Expects a pruned state."""
        interval = self._priority_interval_s if priority else self._min_interval_s
        if self._last_sent is not None:
            wait = self._last_sent + interval - now
            if wait > 0:
                return GuardDecision(False, "interval", wait)
        if len(self._sent) >= self._max_per_window:
            return GuardDecision(False, "window_cap", self._sent[0] + self._window_s - now)
        return GuardDecision(True)

    def wait_s(self, priority: bool = False) -> float:
        """Seconds until interval/window checks pass (duplicates ignored). 0.0 = now."""
        now = self._clock()
        self._prune(now)
        d = self._gate(now, priority)
        return 0.0 if d.allowed else max(0.0, d.retry_after_s)

    def check(self, text: str, priority: bool = False) -> GuardDecision:
        """Would sending ``text`` now be allowed? Does not record anything."""
        now = self._clock()
        self._prune(now)

        gate = self._gate(now, priority)
        if not gate.allowed:
            return gate

        dup_at = self._recent_text.get(normalize_text(text).casefold())
        if dup_at is not None:
            return GuardDecision(False, "duplicate", dup_at + self._dup_window_s - now)

        return GuardDecision(True)

    def record(self, text: str) -> None:
        """Register that ``text`` was sent (or attempted) just now."""
        now = self._clock()
        self._prune(now)
        self._sent.append(now)
        self._last_sent = now
        self._recent_text[normalize_text(text).casefold()] = now

    def try_acquire(self, text: str, priority: bool = False) -> GuardDecision:
        """``check`` and, if allowed, ``record`` in one step."""
        decision = self.check(text, priority)
        if decision.allowed:
            self.record(text)
        return decision
