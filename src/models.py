"""Shared data types passed between modules. Keep this file dependency-free."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass(frozen=True, slots=True)
class ChatMessage:
    """A chat message received from Twitch (untrusted content)."""

    author_login: str
    author_display: str
    text: str
    is_broadcaster: bool = False
    is_mod: bool = False
    mentions_bot: bool = False
    from_voice: bool = False  # transcribed from the streamer's mic, not typed
    author_id: str = ""  # Twitch user id (needed for timeouts)
    message_id: str = ""
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True, slots=True)
class Frame:
    """A captured gameplay frame (Phase 2)."""

    jpeg: bytes
    width: int
    height: int
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
