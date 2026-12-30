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


async def test_speaker_retries_when_voice_service_fails(monkeypatch) -> None:
    import src.tts as tts

    monkeypatch.setattr(tts, "SYNTH_HEDGE_S", 0.05)
    calls = []

    async def flaky(text: str) -> bytes:
        calls.append(text)
        if len(calls) == 1:
            raise ConnectionError("closed before audio")
        if len(calls) == 2:
            await asyncio.sleep(1)  # stalls: a hedged attempt starts alongside
        return b"mp3"

    sp = Speaker(flaky, player=lambda s, r: None,
                 decoder=lambda b: (np.ones(10, dtype=np.float32), 24000))
    assert await sp.speak("oi") is True
    assert len(calls) == 3


async def test_speaker_gives_up_after_attempts(monkeypatch) -> None:
    import src.tts as tts

    monkeypatch.setattr(tts, "SYNTH_HEDGE_S", 0.01)

    async def down(text: str) -> bytes:
        raise ConnectionError("down")

    sp = Speaker(down, player=lambda s, r: None,
                 decoder=lambda b: (np.ones(10, dtype=np.float32), 24000))
    assert await sp.speak("oi") is False


async def test_slow_first_attempt_still_wins(monkeypatch) -> None:
    import src.tts as tts

    monkeypatch.setattr(tts, "SYNTH_HEDGE_S", 0.02)
    calls = []

    async def slow_then_stuck(text: str) -> bytes:
        calls.append(text)
        if len(calls) == 1:
            await asyncio.sleep(0.1)  # slow but fine: not cancelled by the hedges
            return b"first"
        await asyncio.sleep(10)
        return b"late"

    got = []
    sp = Speaker(slow_then_stuck, player=lambda s, r: None,
                 decoder=lambda b: (got.append(b) or np.ones(10, dtype=np.float32), 24000))
    assert await sp.speak("oi") is True
    assert got == [b"first"] and len(calls) == 3


# ----- voice race ---------------------------------------------------------------------
def _named(name: str, delay: float, fail: bool = False):
    async def voice(text: str) -> bytes:
        await asyncio.sleep(delay)
        if fail:
            raise ConnectionError("closed")
        return name.encode()

    voice.name = name  # type: ignore[attr-defined]
    return voice


def _decode_name(b: bytes):
    return np.full(4, float(len(b)), dtype=np.float32), 1000 + len(b)


async def test_fastest_edge_voice_wins() -> None:
    played = []
    sp = Speaker([_named("antonio", 0.2), _named("francisca", 0.01)],
                 player=lambda s, r: played.append(r), decoder=_decode_name, local_after_s=5)
    assert await sp.speak("oi") is True
    _, rate, _ = sp._queue.get_nowait()
    assert rate == 1000 + len("francisca")


async def test_local_voice_joins_when_edge_is_slow(monkeypatch) -> None:
    import src.tts as tts

    monkeypatch.setattr(tts, "SYNTH_HEDGE_S", 10)
    local_calls = []

    def local(text: str):
        local_calls.append(text)
        return np.ones(8, dtype=np.float32), 22050

    sp = Speaker([_named("antonio", 5)], player=lambda s, r: None, decoder=_decode_name,
                 local=local, local_after_s=0.05)
    assert await sp.speak("oi") is True
    assert sp._queue.get_nowait()[1] == 22050 and local_calls == ["oi"]


async def test_local_voice_at_once_when_edge_fails() -> None:
    sp = Speaker([_named("antonio", 0, fail=True), _named("francisca", 0, fail=True)],
                 player=lambda s, r: None, decoder=_decode_name,
                 local=lambda t: (np.ones(8, dtype=np.float32), 22050), local_after_s=10)
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    assert await sp.speak("oi") is True
    assert loop.time() - t0 < 1  # didn't wait for local_after_s
    assert sp._queue.get_nowait()[1] == 22050


async def test_local_after_zero_races_from_the_start() -> None:
    sp = Speaker([_named("antonio", 0.5)], player=lambda s, r: None, decoder=_decode_name,
                 local=lambda t: (np.ones(8, dtype=np.float32), 22050), local_after_s=0)
    assert await sp.speak("oi") is True
    assert sp._queue.get_nowait()[1] == 22050


def test_build_speaker_reads_voice_list(tmp_path) -> None:
    from types import SimpleNamespace

    from src.tts import build_speaker

    s = SimpleNamespace(tts_voice="pt-BR-AntonioNeural, pt-BR-FranciscaNeural", tts_rate="+10%",
                        tts_volume="+0%", tts_device="", tts_local_voice=str(tmp_path / "none.onnx"),
                        tts_local_after_s=3.0)
    sp = build_speaker(s)
    assert [v.name for v in sp._voices] == ["pt-BR-AntonioNeural", "pt-BR-FranciscaNeural"]
    assert sp._local is None  # model file missing: no local voice, no crash


def test_local_voice_follows_the_volume_setting() -> None:
    from types import SimpleNamespace

    from src.tts import PIPER_LEVEL, PiperVoice

    pytest.importorskip("piper_tts")
    v = PiperVoice("x.onnx", volume="-40%")
    v._voice = SimpleNamespace(
        synthesize=lambda text, syn_config: [SimpleNamespace(audio_float_array=np.ones(4, dtype=np.float32))],
        config=SimpleNamespace(sample_rate=22050),
    )
    assert np.allclose(v("oi")[0], PIPER_LEVEL * 0.6)
