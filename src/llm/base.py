"""Provider interface. Implementations must never raise: return None on failure."""
from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class LLMProvider(Protocol):
    async def complete(
        self, system: str, user: str, image_jpeg: bytes | None = None
    ) -> str | None:
        """Return the model's text, None on error, "" if the call worked but the content was empty."""
        ...
