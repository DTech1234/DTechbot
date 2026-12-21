"""Spoken replies: text-to-speech with Microsoft Edge neural voices (edge-tts), played locally.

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
from typing import Any, Callable, Protocol

import numpy as np

log = logging.getLogger("dtechbot.tts")

SYNTH_TIMEOUT_S = 10.0
MAX_QUEUED = 3  # lines waiting to be spoken; more than this and new lines are dropped
MIC_TAIL_S = 0.6  # keep the mic muted this long after playback (room echo)
MAX_SPOKEN_CHARS = 400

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


class EdgeVoice:
    """edge-tts synthesizer. Free and natural-sounding, but an unofficial API: it can break."""

    def __init__(self, voice: str, rate: str = "+0%", volume: str = "+0%", pitch: str = "+0Hz") -> None:
        self.voice = voice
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
        synth: Synthesizer,
        player: Player | None = None,
        decoder: Callable[[bytes], tuple[np.ndarray, int]] = decode_mp3,
        device: int | None = None,
    ) -> None:
        self._synth = synth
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
        try:
            mp3 = await asyncio.wait_for(self._synth(line), SYNTH_TIMEOUT_S)
            if not mp3:
                log.warning("tts returned no audio")
                return False
            samples, rate = await asyncio.to_thread(self._decode, mp3)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("tts failed: %s", exc)
            return False
        if samples.size == 0:
            return False
        self._queue.put_nowait((samples, rate, line))
        return True

    async def run(self) -> None:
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
    voice = EdgeVoice(settings.tts_voice, rate=settings.tts_rate, volume=settings.tts_volume)
    return Speaker(voice, device=pick_output_device(settings.tts_device))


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

