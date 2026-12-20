from __future__ import annotations

import pytest

from src.config import Settings
from src.models import ChatMessage


class FakeClock:
    def __init__(self, t: float = 1000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, s: float) -> None:
        self.t += s


class FakeProvider:
    def __init__(self, replies: list[str | None] | str | None = "boa!") -> None:
        self.replies = replies if isinstance(replies, list) else [replies]
        self.calls: list[tuple[str, str, bytes | None]] = []

    async def complete(self, system, user, image_jpeg=None):
        self.calls.append((system, user, image_jpeg))
        i = min(len(self.calls) - 1, len(self.replies) - 1)
        return self.replies[i]


def make_settings(**kw) -> Settings:
    base = dict(
        client_id="x", client_secret="x", bot_id="1", owner_id="2", bot_login="dtechbot",
        channel_login="streamer", oauth_port=4343, llm_base_url="http://x", llm_api_key="k",
        llm_model="m", llm_fallback_base_url="", llm_fallback_api_key="", llm_fallback_model="",
        llm_timeout_s=10.0, llm_max_calls_per_min=8, llm_max_calls_per_day=800,
        language="pt-BR", max_words=20, max_chars=200, min_send_interval_s=20.0,
        unprompted_min_s=120.0, unprompted_max_s=300.0, mention_cooldown_s=8.0,
        chat_history_size=5, log_level="INFO", help_max_words=35, help_max_chars=300,
    )
    base.update(kw)
    return Settings(**base)


def chat(text: str, login: str = "viewer1", **kw) -> ChatMessage:
    return ChatMessage(author_login=login, author_display=login, text=text, **kw)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()
