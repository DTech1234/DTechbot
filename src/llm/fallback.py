"""Try the primary provider, then the fallback when the primary yields nothing.

Provider contract: None = error, "" = the call worked but the content was empty
(typically thinking tokens ate max_tokens).
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable

from src.llm.base import LLMProvider

log = logging.getLogger(__name__)

_EMPTY_LOG_EVERY_S = 600.0


class FallbackProvider:
    def __init__(
        self,
        primary: LLMProvider,
        fallback: LLMProvider | None = None,
        *,
        budget_check: Callable[[], bool] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._primary = primary
        self._fallback = fallback
        self.budget_check = budget_check
        self._clock = clock
        self._last_empty_log = float("-inf")

    async def complete(
        self, system: str, user: str, image_jpeg: bytes | None = None
    ) -> str | None:
        result = await self._safe(self._primary, system, user, image_jpeg)
        if result:
            return result
        if result == "":
            now = self._clock()
            if now - self._last_empty_log >= _EMPTY_LOG_EVERY_S:
                self._last_empty_log = now
                log.info(
                    "Primary LLM returned empty content (thinking tokens may be eating "
                    "max_tokens); consider raising max_tokens"
                )
        if self._fallback is None:
            return None
        if self.budget_check is not None:
            try:
                allowed = self.budget_check()
            except Exception:
                allowed = False
            if not allowed:
                log.warning("Fallback LLM skipped: budget exhausted")
                return None
        log.warning("Primary LLM returned nothing; trying fallback provider")
        return await self._safe(self._fallback, system, user, image_jpeg)

    @staticmethod
    async def _safe(
        provider: LLMProvider, system: str, user: str, image_jpeg: bytes | None
    ) -> str | None:
        try:
            return await provider.complete(system, user, image_jpeg)
        except Exception as exc:  # providers should not raise; be defensive anyway
            log.warning("LLM provider raised %s", type(exc).__name__)
            return None
