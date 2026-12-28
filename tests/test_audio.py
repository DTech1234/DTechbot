from __future__ import annotations

import numpy as np
import pytest

import main
from src.audio import SpeechSegmenter, is_wake, normalize, resample
from src.brain import Brain
from src.budget import CallBudget
from tests.conftest import FakeProvider, make_settings


@pytest.mark.parametrize(
    "text",
    [
        "DTechBot, que boss é esse?",
        "dtechbot o que você acha",
        "Ô D-Tech Bot, me ajuda aqui",
        "de tech bot, tá aí?",
        "Detec bot, fala comigo",
        "e aí ditechbot",
        "DTEKBOT",
    ],
)
def test_wake_variants(text: str) -> None:
    assert is_wake(text)


@pytest.mark.parametrize(
    "text",
    [
        "vou pegar esse loot agora",
        "tecnologia de ponta",
        "Legendas pela comunidade Amara.org",
        "o robô do jogo é chato",
        "",
    ],
)
def test_no_wake(text: str) -> None:
    assert not is_wake(text)


def test_extra_wake_words() -> None:
    assert is_wake("ô robozinho, olha isso", ("robozinho",))
    assert not is_wake("robozinhos", ("robozinho",))


def test_normalize() -> None:
    assert normalize("  Ação, DTech-Bot!! ") == "acao dtech bot"


def test_resample_length() -> None:
    audio = np.zeros(44_100, dtype=np.float32)
    assert resample(audio, 44_100).size == 16_000
    assert resample(audio, 16_000) is not None


def _blocks(rms: float, n: int, size: int = 480) -> list[np.ndarray]:
    rng = np.random.default_rng(0)
    return [(rng.standard_normal(size) * rms).astype(np.float32) for _ in range(n)]


def test_segmenter_finds_one_utterance() -> None:
    seg = SpeechSegmenter(16_000)
    out = []
    for b in _blocks(0.001, 50) + _blocks(0.1, 40) + _blocks(0.001, 40):
        out += seg.feed(b)
    assert len(out) == 1
    assert 1.0 < out[0].size / 16_000 < 2.5  # ~1.2 s speech + pre-roll + tail


def test_segmenter_ignores_short_click() -> None:
    seg = SpeechSegmenter(16_000)
    out = []
    for b in _blocks(0.001, 50) + _blocks(0.2, 2) + _blocks(0.001, 50):
        out += seg.feed(b)
    assert out == []


def test_segmenter_caps_long_speech() -> None:
    seg = SpeechSegmenter(16_000, max_utterance_s=2.0)
    out = []
    for b in _blocks(0.001, 20) + _blocks(0.1, 200):
        out += seg.feed(b)
    assert len(out) >= 2
    assert all(u.size <= 2.0 * 16_000 + 480 for u in out)


async def test_voice_message_is_broadcaster_mention(clock) -> None:
    s = make_settings()
    msg = main.voice_message(s, "dtechbot, que jogo é esse?")
    assert msg.is_broadcaster and msg.mentions_bot and msg.from_voice
    provider = FakeProvider("é Elden Ring, mano")
    brain = Brain(s, provider, CallBudget(8, 800, clock), clock, persona="p", blocklist=())
    assert brain.is_addressed(msg)
    assert await brain.respond_to(msg) == "é Elden Ring, mano"
    assert "microfone" in provider.calls[0][1]


def test_voice_words_prompt(tmp_path) -> None:
    from src.audio import load_voice_words

    f = tmp_path / "w.txt"
    f.write_text("# comment\nElden Ring\nMalenia\nElden Ring\n", encoding="utf-8")
    prompt = load_voice_words(f)
    assert "Elden Ring, Malenia," in prompt
    assert prompt.count("Elden Ring") == 1
    assert not prompt.startswith("DTechBot")
    assert load_voice_words(tmp_path / "missing.txt").endswith("DTechBot.")


def test_voice_words_follow_the_game(tmp_path) -> None:
    from src.audio import load_voice_words

    f = tmp_path / "w.txt"
    f.write_text("chat\nboss\n\n[Path of Exile 2]\nExalted Orb\nCtrl C\n\n[Elden Ring]\nElden Ring\nTarnished\n",
                 encoding="utf-8")
    poe = load_voice_words(f, "Path of Exile 2")
    assert "Exalted Orb" in poe and "chat" in poe and "Tarnished" not in poe
    elden = load_voice_words(f, "ELDEN RING")
    assert "Tarnished" in elden and "Exalted" not in elden
    none = load_voice_words(f)  # no category: only game names
    assert "Path of Exile 2" in none and "Elden Ring" in none
    assert "Tarnished" not in none and "Exalted" not in none
    other = load_voice_words(f, "Minecraft")
    assert "chat" in other and "Tarnished" not in other and "Elden Ring" not in other
    real = load_voice_words(game="Path of Exile 2")
    assert "Divine Orb" in real and "Tarnished" not in real and "Malenia" not in real


def test_whisper_prompt_echo_is_ignored() -> None:
    from src.audio import echoes_prompt, load_voice_words

    prompt = load_voice_words(game="Anno 117: Pax Romana")
    assert echoes_prompt("O bot do chat se chama DTechBot.", "Live de RPG em português. O bot do chat se chama DTechBot.")
    assert echoes_prompt("DTechBot.", prompt)
    assert echoes_prompt("Nomes: título, chat, live", prompt)
    assert echoes_prompt("", prompt)
    assert not echoes_prompt("DTechBot, qual a fraqueza da Malenia?", prompt)
    assert not echoes_prompt("acho que vou jogar Anno 117 hoje", prompt)
    assert "Pax Romana" in prompt
    # Real calls that mention a listed game must pass (live bug 2026-12-12).
    for real in (
        "E aí, DTechBot, para jogar esse joguinho aqui, Anno 117, Pax Romana.",
        "Nenha, DTechBot, bora jogar esse joguinho aqui, Anno 117, Pax Romana.",
    ):
        assert not echoes_prompt(real, prompt)
        assert is_wake(real)
    assert is_wake("E o RTechBot, bora jogar")
    assert echoes_prompt("Live de jogos em português. Nomes: título", prompt)
