from __future__ import annotations

import asyncio

import numpy as np
import pytest

from src.tts import Mouth, Speaker, prepare_for_speech


def test_prepare_drops_links_emoji_and_markdown() -> None:
    text = "Olha @fulano, vai em https://x.com/a 🔥😂 e usa `/oos` **agora**!"
    assert prepare_for_speech(text) == "Olha fulano, vai em e usa /oos agora!"


def test_prepare_empty_when_nothing_to_say() -> None:
    assert prepare_for_speech("🔥🔥 😂") == ""
    assert prepare_for_speech("") == ""


class FakeChat:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send(self, text: str, *, priority: bool = False) -> bool:
        self.sent.append(text)
        return True


def make_speaker(fail: bool = False) -> Speaker:
    async def synth(text: str) -> bytes:
        if fail:
            raise ConnectionError("offline")
        return text.encode()

    def decode(data: bytes) -> tuple[np.ndarray, int]:
        return np.ones(10, dtype=np.float32), 24_000

    return Speaker(synth, player=lambda s, r: None, decoder=decode)


@pytest.mark.asyncio
async def test_mouth_chat_mode_only_chats() -> None:
    chat = FakeChat()
    sp = make_speaker()
    mouth = Mouth(chat, sp, "chat")
    assert await mouth.send("oi")
    assert chat.sent == ["oi"]
    assert not sp.speaking


@pytest.mark.asyncio
async def test_mouth_voice_mode_speaks_not_chats() -> None:
    chat = FakeChat()
    sp = make_speaker()
    mouth = Mouth(chat, sp, "voice")
    assert await mouth.send("oi chat")
    assert chat.sent == []
    assert sp.speaking  # queued


@pytest.mark.asyncio
async def test_mouth_voice_mode_falls_back_to_chat_when_tts_fails() -> None:
    chat = FakeChat()
    sp = make_speaker(fail=True)
    mouth = Mouth(chat, sp, "voice")
    assert await mouth.send("oi chat")
    assert chat.sent == ["oi chat"]


@pytest.mark.asyncio
async def test_mouth_both_mode() -> None:
    chat = FakeChat()
    sp = make_speaker()
    mouth = Mouth(chat, sp, "both")
    assert await mouth.send("oi chat")
    assert chat.sent == ["oi chat"]
    assert sp.speaking


def test_mouth_without_speaker_is_chat() -> None:
    assert Mouth(FakeChat(), None, "voice").mode == "chat"


@pytest.mark.asyncio
async def test_speaker_plays_in_order_and_unmutes_after() -> None:
    order: list[int] = []

    async def synth(text: str) -> bytes:
        return text.encode()

    def decode(data: bytes) -> tuple[np.ndarray, int]:
        return np.full(4, float(data.decode()[-1]), dtype=np.float32), 24_000

    sp = Speaker(synth, player=lambda s, r: order.append(int(s[0])), decoder=decode)
    runner = asyncio.create_task(sp.run())
    try:
        assert await sp.speak("linha 1")
        assert await sp.speak("linha 2")
        for _ in range(50):
            if len(order) == 2:
                break
            await asyncio.sleep(0.01)
        assert order == [1, 2]
    finally:
        runner.cancel()


@pytest.mark.asyncio
async def test_speaker_drops_when_queue_full() -> None:
    sp = make_speaker()
    results = [await sp.speak(f"linha {i}") for i in range(5)]  # nothing is playing them
    assert results == [True, True, True, False, False]
