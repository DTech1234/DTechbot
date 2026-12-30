"""Spoken replies: text-to-speech with Microsoft Edge neural voices (edge-tts), played locally.

Every line races all the configured Edge voices (pt-BR Antonio and Francisca) and plays the
first audio that arrives. The free Edge service is sometimes slow (2-12 s) or drops the
connection, so a local Piper voice (CPU, offline, ~0.1 s per line) joins the race after
TTS_LOCAL_AFTER_S, or at once if every Edge voice failed: the bot always speaks.

The bot's voice reaches the stream through OBS: add an *Application Audio Capture* source for
the bot's python.exe (or pick TTS_DEVICE = a virtual cable that OBS captures).

Synthesis happens in the cloud (no CPU/GPU cost); MP3 decoding uses PyAV (already installed by
faster-whisper) and playback uses sounddevice, both in worker threads.
"""
from __future__ import annotations

import asyncio
import io
import logging
import re
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Callable, Protocol

import numpy as np

log = logging.getLogger("dtechbot.tts")

SYNTH_TIMEOUT_S = 20.0  # all attempts together
SYNTH_HEDGE_S = 4.0  # no audio yet after this long: start another attempt alongside
SYNTH_ATTEMPTS = 3  # per Edge voice
LOCAL_AFTER_S = 3.0  # the local voice joins the race after this long (0 = always at once)
MAX_QUEUED = 3  # lines waiting to be spoken; more than this and new lines are dropped
MIC_TAIL_S = 0.6  # keep the mic muted this long after playback (room echo)
MAX_SPOKEN_CHARS = 400
PIPER_LEVEL = 0.4  # Piper is ~2.4x louder than the Edge voices (measured RMS 0.20 vs 0.08)

REPLY_MODES = ("chat", "voice", "both")

_URL = re.compile(r"https?://\S+|www\.\S+", re.I)
_MENTION = re.compile(r"@(\w+)")
_MARKDOWN = re.compile(r"[`*_~#>|]+")
# Emoji and pictographs: spoken as their names ("rosto sorridente") otherwise.
_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\u200d\ufe0f\u2B50\u2B55\u2190-\u21FF]+"
)
_SPACES = re.compile(r"\s+")


def prepare_for_speech(text: str) -> str:
    """Make a chat line speakable: drop links, emoji and markdown; '@nick' becomes 'nick'."""
    text = _URL.sub("", text or "")
    text = _MENTION.sub(r"\1", text)
    text = _EMOJI.sub(" ", text)
    text = _MARKDOWN.sub(" ", text)
    text = _SPACES.sub(" ", text).strip()
    text = re.sub(r"\s+([,.!?;:])", r"\1", text)
    if not re.search(r"\w", text):
        return ""
    return text[:MAX_SPOKEN_CHARS]


def decode_mp3(data: bytes) -> tuple[np.ndarray, int]:
    """MP3 bytes -> (float32 mono samples, sample rate), via PyAV."""
    import av

    chunks: list[np.ndarray] = []
    rate = 24_000
    with av.open(io.BytesIO(data), format="mp3") as container:
        stream = container.streams.audio[0]
        rate = stream.codec_context.sample_rate or rate
        resampler = av.AudioResampler(format="flt", layout="mono", rate=rate)
        for frame in container.decode(stream):
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray().reshape(-1))
        for out in resampler.resample(None):
            chunks.append(out.to_ndarray().reshape(-1))
    if not chunks:
        return np.zeros(0, dtype=np.float32), rate
    return np.concatenate(chunks).astype(np.float32, copy=False), rate


class Synthesizer(Protocol):
    async def __call__(self, text: str) -> bytes: ...


LocalSynth = Callable[[str], tuple[np.ndarray, int]]  # blocking; runs in a worker thread


class PiperVoice:
    """Local text-to-speech with Piper (onnx, CPU). Robotic next to Edge, but never down."""

    name = "piper"

    def __init__(self, model_path: str, rate: str = "+0%", volume: str = "+0%") -> None:
        self.model_path = model_path
        self._gain = PIPER_LEVEL * max(0.0, 1.0 + _pct(volume) / 100.0)  # same scale as Edge
        self.name = f"piper:{Path(model_path).stem}"
        pct = _pct(rate)
        self._length_scale = 1.0 / max(0.5, 1.0 + pct / 100.0)  # +10% faster = shorter
        self._voice: Any = None

    def load(self) -> None:
        if self._voice is None:
            from piper_tts import PiperVoice as _Voice

            self._voice = _Voice.load(self.model_path)

    def __call__(self, text: str) -> tuple[np.ndarray, int]:
        from piper_tts import SynthesisConfig

        self.load()
        cfg = SynthesisConfig(length_scale=self._length_scale)
        chunks = [c.audio_float_array for c in self._voice.synthesize(text, syn_config=cfg)]
        rate = int(self._voice.config.sample_rate)
        if not chunks:
            return np.zeros(0, dtype=np.float32), rate
        samples = np.concatenate(chunks).astype(np.float32, copy=False)
        return np.clip(samples * self._gain, -1.0, 1.0), rate


def _pct(text: str) -> float:
    m = re.match(r"^\s*([+-]?\d+(?:\.\d+)?)\s*%\s*$", text or "")
    return float(m.group(1)) if m else 0.0


class EdgeVoice:
    """edge-tts synthesizer. Free and natural-sounding, but an unofficial API: it can break."""

    def __init__(self, voice: str, rate: str = "+0%", volume: str = "+0%", pitch: str = "+0Hz") -> None:
        self.voice = voice
        self.name = voice
        self.rate = rate
        self.volume = volume
        self.pitch = pitch

    async def __call__(self, text: str) -> bytes:
        import edge_tts

        comm = edge_tts.Communicate(
            text, self.voice, rate=self.rate, volume=self.volume, pitch=self.pitch
        )
        buf = bytearray()
        async for chunk in comm.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                buf.extend(chunk["data"])
        return bytes(buf)


def pick_output_device(spec: str) -> int | None:
    """TTS_DEVICE: empty = Windows default output, a number = device index, text = name substring."""
    spec = (spec or "").strip()
    if not spec:
        return None
    if spec.isdigit():
        return int(spec)
    import sounddevice as sd

    for i, dev in enumerate(sd.query_devices()):
        if dev["max_output_channels"] > 0 and spec.lower() in dev["name"].lower():
            return i
    log.warning("TTS_DEVICE %r not found; using the default output", spec)
    return None


def play_blocking(samples: np.ndarray, rate: int, device: int | None = None) -> None:
    """Play mono float32 samples to the end (worker thread)."""
    import sounddevice as sd

    with sd.OutputStream(samplerate=rate, channels=1, dtype="float32", device=device) as out:
        out.write(samples.reshape(-1, 1))


Player = Callable[[np.ndarray, int], None]


class Speaker:
    """Queue of lines to say. ``speak`` synthesizes; ``run`` (a supervised task) plays them in order."""

    def __init__(
        self,
        synth: Synthesizer | Sequence[Synthesizer],
        player: Player | None = None,
        decoder: Callable[[bytes], tuple[np.ndarray, int]] = decode_mp3,
        device: int | None = None,
        *,
        local: LocalSynth | None = None,
        local_after_s: float | None = None,
    ) -> None:
        self._voices: list[Synthesizer] = list(synth) if isinstance(synth, (list, tuple)) else [synth]
        self._local = local
        self._local_after_s = LOCAL_AFTER_S if local_after_s is None else max(0.0, local_after_s)
        self._player: Player = player or (lambda s, r: play_blocking(s, r, device))
        self._decode = decoder
        self._queue: asyncio.Queue[tuple[np.ndarray, int, str]] = asyncio.Queue()
        self._playing = False
        self._quiet_until = 0.0

    @property
    def speaking(self) -> bool:
        """True while a line is playing or queued, and shortly after (used to mute the mic)."""
        return self._playing or not self._queue.empty() or time.monotonic() < self._quiet_until

    async def speak(self, text: str) -> bool:
        """Synthesize ``text`` and queue it. True if it will be spoken. Never raises."""
        line = prepare_for_speech(text)
        if not line:
            return False
        if self._queue.qsize() >= MAX_QUEUED:
            log.info("tts queue full; not speaking: %s", line[:80])
            return False
        audio = await self._race(line)
        if audio is None:
            return False
        samples, rate = audio
        self._queue.put_nowait((samples, rate, line))
        return True

    async def _race(self, line: str) -> tuple[np.ndarray, int] | None:
        """Ask every voice at once; play the first audio that arrives.

        Edge voices: an attempt that fails is retried at once, and one that hasn't answered
        after SYNTH_HEDGE_S gets a second attempt alongside (at most SYNTH_ATTEMPTS each).
        The local voice joins after local_after_s, or at once when no Edge attempt is left.
        """
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        deadline = t0 + SYNTH_TIMEOUT_S
        tasks: dict[asyncio.Task, int] = {}  # task -> voice index (-1 = local)
        launches = [0] * len(self._voices)
        local_started = False

        def launch(i: int) -> None:
            tasks[asyncio.create_task(self._edge_audio(self._voices[i], line))] = i
            launches[i] += 1

        def start_local() -> None:
            nonlocal local_started
            if self._local is not None and not local_started:
                local_started = True
                tasks[asyncio.create_task(asyncio.to_thread(self._local_audio, line))] = -1

        for i in range(len(self._voices)):
            launch(i)
        next_hedge = t0 + SYNTH_HEDGE_S
        try:
            while True:
                now = loop.time()
                if now >= t0 + self._local_after_s or (
                    not tasks and all(n >= SYNTH_ATTEMPTS for n in launches)
                ):
                    start_local()
                if now >= next_hedge:
                    for i, n in enumerate(launches):
                        if n < SYNTH_ATTEMPTS:
                            launch(i)
                    next_hedge = now + SYNTH_HEDGE_S
                if not tasks or now >= deadline:
                    break
                events = [deadline, next_hedge]
                if self._local is not None and not local_started:
                    events.append(t0 + self._local_after_s)
                timeout = max(0.0, min(events) - now)
                done, _ = await asyncio.wait(tasks, timeout=timeout,
                                             return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    i = tasks.pop(task)
                    name = self._voice_name(i)
                    exc = task.exception()
                    audio = None if exc is not None else task.result()
                    if audio is not None and audio[0].size:
                        log.info("tts: %s answered in %.1fs", name, loop.time() - t0)
                        return audio
                    log.info("tts %s failed: %s %s", name,
                             type(exc).__name__ if exc else "no audio", str(exc or "")[:100])
                    if i >= 0 and launches[i] < SYNTH_ATTEMPTS:
                        launch(i)  # this voice failed fast: try it again now
        finally:
            for task in tasks:
                task.cancel()
        log.warning("tts: no voice answered in %.0fs", loop.time() - t0)
        return None

    async def _edge_audio(self, voice: Synthesizer, line: str) -> tuple[np.ndarray, int] | None:
        mp3 = await voice(line)
        if not mp3:
            return None
        return await asyncio.to_thread(self._decode, mp3)

    def _local_audio(self, line: str) -> tuple[np.ndarray, int]:
        assert self._local is not None
        return self._local(line)

    def _voice_name(self, i: int) -> str:
        if i < 0:
            return str(getattr(self._local, "name", "local"))
        return str(getattr(self._voices[i], "name", f"voice{i}"))

    async def run(self) -> None:
        load = getattr(self._local, "load", None)
        if load is not None:  # load the local model now, not on the first reply
            try:
                await asyncio.to_thread(load)
            except Exception as exc:
                log.warning("local voice failed to load: %s %s", type(exc).__name__, exc)
                self._local = None
        while True:
            samples, rate, line = await self._queue.get()
            self._playing = True
            try:
                log.debug("speaking: %s", line[:120])
                await asyncio.to_thread(self._player, samples, rate)
            except Exception as exc:
                log.warning("audio playback failed: %s", exc)
            finally:
                self._playing = False
                self._quiet_until = time.monotonic() + MIC_TAIL_S


class SendsChat(Protocol):
    async def send(self, text: str, *, priority: bool = False) -> bool: ...


class Mouth:
    """Where the bot's replies go: chat, voice or both (BOT_REPLY_MODE).

    In voice mode a line that can't be spoken (TTS down) goes to chat instead, so a mention
    is still never left unanswered."""

    def __init__(self, chat: SendsChat, speaker: Speaker | None, mode: str = "chat") -> None:
        self._chat = chat
        self._speaker = speaker
        self.mode = mode if mode in REPLY_MODES else "chat"
        if speaker is None:
            self.mode = "chat"

    async def send(self, text: str, *, priority: bool = False) -> bool:
        if self.mode == "chat" or self._speaker is None:
            return await self._chat.send(text, priority=priority)
        if self.mode == "both":
            sent = await self._chat.send(text, priority=priority)
            spoken = await self._speaker.speak(text)
            return sent or spoken
        if await self._speaker.speak(text):
            return True
        log.info("tts unavailable; sending the reply to chat instead")
        return await self._chat.send(text, priority=priority)


def build_speaker(settings: Any) -> Speaker:
    """Edge voices from TTS_VOICE (comma-separated) plus the local Piper voice, if installed."""
    names = [v.strip() for v in str(settings.tts_voice).split(",") if v.strip()]
    voices = [EdgeVoice(n, rate=settings.tts_rate, volume=settings.tts_volume) for n in names]
    local = build_local_voice(getattr(settings, "tts_local_voice", ""), settings.tts_rate, settings.tts_volume)
    log.info(
        "voices: %s%s", ", ".join(names) or "(none)",
        f" + local {local.name} after {settings.tts_local_after_s:g}s" if local else " (no local voice)",
    )
    return Speaker(
        voices, device=pick_output_device(settings.tts_device),
        local=local, local_after_s=getattr(settings, "tts_local_after_s", LOCAL_AFTER_S),
    )


def build_local_voice(model_path: str, rate: str = "+0%", volume: str = "+0%") -> PiperVoice | None:
    """The Piper voice, or None (no model file, or piper-tts not installed)."""
    if not model_path:
        return None
    path = Path(model_path)
    if not path.is_absolute():
        path = Path(__file__).resolve().parent.parent / path  # relative to the project
    model_path = str(path)
    if not path.is_file():
        log.info("local voice model not found: %s (download it, see README)", model_path)
        return None
    try:
        import piper_tts  # noqa: F401
    except ImportError:
        log.info("piper-tts is not installed: no local voice")
        return None
    return PiperVoice(model_path, rate, volume)


async def say_once(speaker: Speaker, text: str) -> bool:
    """Speak one line and wait until it finishes (for scripts)."""
    runner = asyncio.create_task(speaker.run())
    try:
        if not await speaker.speak(text):
            return False
        while speaker.speaking:
            await asyncio.sleep(0.1)
        return True
    finally:
        runner.cancel()

