"""Orchestration tests for main.chat_loop with fake chat/brain (no network)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

import main
from src.models import ChatMessage


class FakeChat:
    def __init__(self, wait: float = 0.0) -> None:
        self.incoming: asyncio.Queue[ChatMessage] = asyncio.Queue()
        self.sent: list[tuple[str, bool]] = []
        self.wait = wait

    def send_wait_s(self, *, priority: bool = False) -> float:
        return self.wait

    async def send(self, text: str, *, priority: bool = False) -> bool:
        self.sent.append((text, priority))
        return True


class FakeBrain:
    def __init__(self, reply: str | None = "opa", delay: float = 0.0) -> None:
        self.reply, self.delay = reply, delay
        self.observed: list[ChatMessage] = []
        self.calls = 0
        self.images: list[bytes | None] = []

    def observe(self, msg: ChatMessage) -> None:
        self.observed.append(msg)

    def is_addressed(self, msg: ChatMessage) -> bool:
        return "@dtechbot" in msg.text

    async def respond_to(
        self, msg: ChatMessage, image_jpeg: bytes | None = None, notify=None, act=None
    ) -> str | None:
        self.calls += 1
        self.images.append(image_jpeg)
        await asyncio.sleep(self.delay)
        return self.reply

    def llm_down_line(self) -> str:
        return "IA fora"


def _msg(text: str, *, broadcaster: bool = False, age_s: float = 0.0) -> ChatMessage:
    return ChatMessage(
        "user", "User", text, is_broadcaster=broadcaster,
        timestamp=datetime.now(timezone.utc) - timedelta(seconds=age_s),
    )


async def _run(
    chat: FakeChat, brain: FakeBrain, *msgs: ChatMessage, settle: float = 0.05, camera=None
) -> None:
    for m in msgs:
        chat.incoming.put_nowait(m)
    task = asyncio.create_task(main.chat_loop(chat, brain, camera))
    await asyncio.sleep(settle)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_replies_to_mention_with_priority_for_broadcaster() -> None:
    chat, brain = FakeChat(), FakeBrain()
    await _run(chat, brain, _msg("oi"), _msg("@dtechbot e aí", broadcaster=True))
    assert len(brain.observed) == 2
    assert chat.sent == [("opa", True)]


async def test_skips_stale_mentions_without_llm_call() -> None:
    chat, brain = FakeChat(), FakeBrain()
    await _run(chat, brain, _msg("@dtechbot oi", age_s=60))
    assert brain.calls == 0 and chat.sent == []


async def test_skips_llm_when_send_guard_busy() -> None:
    chat, brain = FakeChat(wait=30), FakeBrain()
    await _run(chat, brain, _msg("@dtechbot oi"))
    assert brain.calls == 0 and chat.sent == []


async def test_reply_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "REPLY_DEADLINE_S", 0.01)
    chat, brain = FakeChat(), FakeBrain(delay=1.0)
    await _run(chat, brain, _msg("@dtechbot oi"), settle=0.1)
    assert brain.calls == 1 and "IA fora" in str(chat.sent)  # never left unanswered


class FakeCamera:
    def __init__(self, jpeg: bytes | None = b"jpeg") -> None:
        self.jpeg, self.grabs = jpeg, 0

    async def grab(self, timeout_s: float = 4.0) -> bytes | None:
        self.grabs += 1
        return self.jpeg


async def test_streamer_mention_gets_screenshot_viewer_does_not() -> None:
    chat, brain, cam = FakeChat(), FakeBrain(), FakeCamera()
    await _run(
        chat, brain,
        _msg("@dtechbot que boss é esse?", broadcaster=True),
        _msg("@dtechbot oi"),
        camera=cam,
    )
    assert brain.images == [b"jpeg", None]
    assert cam.grabs == 1


async def test_mention_still_answered_when_obs_is_down() -> None:
    chat, brain = FakeChat(), FakeBrain()
    await _run(chat, brain, _msg("@dtechbot oi", broadcaster=True), camera=FakeCamera(None))
    assert brain.images == [None]
    assert chat.sent == [("opa", True)]
