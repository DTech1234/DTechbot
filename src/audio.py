"""Voice input (Phase 3): mic -> speech segments -> local Whisper -> wake-word check.

Everything runs on the CPU at low priority and no raw audio leaves the PC. Only an
utterance that says the bot's name becomes a message for the brain.
"""
from __future__ import annotations

import asyncio
import logging
import re
import sys
import unicodedata
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from src.config import Settings

log = logging.getLogger(__name__)

VOICE_WORDS_PATH = Path(__file__).parent / "persona" / "voice_words.txt"
WHISPER_RATE = 16_000
BLOCK_S = 0.03  # 30 ms analysis blocks
MAX_QUEUE_BLOCKS = 2_000  # ~60 s of audio; older blocks are dropped if we fall behind
# A working mic always picks up some room noise. Peaks this low for this long mean
# digital silence: the mic is muted, or another program holds it in exclusive mode.
DEAD_PEAK = 2e-4
DEAD_AFTER_S = 20.0
DEAD_WARN_EVERY_S = 300.0

# "dtechbot" as Whisper tends to spell it: "DTech Bot", "de tech bot", "detec bot"...
# Matched on the text with accents, punctuation and spaces removed.
_WAKE_COLLAPSED = re.compile(r"[dr][iey]?t+e?(?:ch|c|k|qu)+t?bo?t")


def normalize(text: str) -> str:
    """Lowercase, strip accents, keep only letters/digits separated by single spaces."""
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def is_wake(text: str, extra_words: tuple[str, ...] = ()) -> bool:
    """Does this transcript call the bot by name?"""
    norm = normalize(text)
    if _WAKE_COLLAPSED.search(norm.replace(" ", "")):
        return True
    for word in extra_words:
        w = normalize(word)
        if w and re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", norm):
            return True
    return False


def _same_game(a: str, b: str) -> bool:
    a, b = normalize(a), normalize(b)
    return bool(a and b) and (a in b or b in a)


def load_voice_words(path: Path = VOICE_WORDS_PATH, game: str | None = None) -> str:
    """Whisper's initial prompt: names it should spell right.

    The file has words for every game, then one ``[Game]`` section per game. A section
    is used only while the stream's category is that game: every word in the prompt
    can show up in a transcript where it wasn't said, so other games' names stay out.
    With no category known, only the section titles (game names) are added.

    Written as a sentence, with the bot name at the end. A prompt that starts with
    "DTechBot, ..." made Whisper begin every transcript with "DTechBot", which
    would wake the bot by mistake.
    """
    words: list[str] = []

    def add(w: str) -> None:
        if w not in words and w.lower() != "dtechbot":
            words.append(w)

    section: str | None = None
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            w = line.strip()
            if not w or w.startswith("#"):
                continue
            if w.startswith("[") and w.endswith("]"):
                section = w[1:-1].strip()
                if not game:
                    add(section)
                continue
            if section is None or (game and _same_game(section, game)):
                add(w)
    except OSError:
        pass
    # Whisper only uses the last ~224 tokens of the prompt; keep it short.
    names = f" Nomes: {', '.join(words[:50] + ['DTechBot'])}."
    return f"Live de jogos em português.{names}"


def echoes_prompt(text: str, prompt: str, run: int = 3, share: float = 0.7) -> bool:
    """Whisper sometimes "hears" its own prompt in noise or silence. Detect that.

    True if the transcript is part of the prompt, or if most of its words (`share`)
    come from runs of `run`+ words copied from the prompt. Saying one game name from
    the list ("bora jogar Anno 117 Pax Romana") is fine.
    """
    t = normalize(text)
    p = normalize(prompt)
    if not t:
        return True
    if t in p:
        return True
    tw, pw = t.split(), p.split()
    if len(tw) < run:
        return False
    grams = {tuple(pw[i : i + run]) for i in range(len(pw) - run + 1)}
    covered = [False] * len(tw)
    for i in range(len(tw) - run + 1):
        if tuple(tw[i : i + run]) in grams:
            for j in range(i, i + run):
                covered[j] = True
    return sum(covered) >= share * len(tw)


def resample(audio: np.ndarray, src_rate: int, dst_rate: int = WHISPER_RATE) -> np.ndarray:
    """Linear resampling; good enough for speech recognition."""
    if src_rate == dst_rate or audio.size == 0:
        return audio.astype(np.float32, copy=False)
    n_out = max(1, int(round(audio.size * dst_rate / src_rate)))
    x_out = np.linspace(0, audio.size - 1, n_out)
    return np.interp(x_out, np.arange(audio.size), audio).astype(np.float32)


class SpeechSegmenter:
    """Energy-based voice activity detection with an adaptive noise floor.

    Feed fixed-size mono float32 blocks; get back finished utterances. Whisper's own
    VAD filter runs afterwards as a second pass, so this only needs to be roughly right.
    """

    def __init__(
        self,
        rate: int,
        *,
        block_s: float = BLOCK_S,
        start_blocks: int = 4,  # ~120 ms of speech to start
        end_silence_s: float = 0.8,
        pre_roll_s: float = 0.5,  # keeps the first syllable ("d" of dtechbot)
        min_utterance_s: float = 0.4,
        max_utterance_s: float = 15.0,
        min_rms: float = 0.006,
        ratio: float = 3.0,
    ) -> None:
        self.rate = rate
        self._start_blocks = start_blocks
        self._end_blocks = max(1, int(end_silence_s / block_s))
        self._min_samples = int(min_utterance_s * rate)
        self._max_samples = int(max_utterance_s * rate)
        self._min_rms = min_rms
        self._ratio = ratio
        self._noise = min_rms / ratio
        self._pre: deque[np.ndarray] = deque(maxlen=max(1, int(pre_roll_s / block_s)))
        self._buf: list[np.ndarray] = []
        self._buf_samples = 0
        self._speaking = False
        self._loud_run = 0
        self._quiet_run = 0

    def feed(self, block: np.ndarray) -> list[np.ndarray]:
        out: list[np.ndarray] = []
        rms = float(np.sqrt(np.mean(np.square(block)))) if block.size else 0.0
        loud = rms > max(self._min_rms, self._noise * self._ratio)
        if not self._speaking:
            # Track the background level only while nobody is talking.
            self._noise = 0.95 * self._noise + 0.05 * rms if not loud else self._noise
            self._pre.append(block)
            self._loud_run = self._loud_run + 1 if loud else 0
            if self._loud_run >= self._start_blocks:
                self._speaking = True
                self._buf = list(self._pre)
                self._buf_samples = sum(b.size for b in self._buf)
                self._pre.clear()
                self._quiet_run = 0
            return out
        self._buf.append(block)
        self._buf_samples += block.size
        self._quiet_run = 0 if loud else self._quiet_run + 1
        if self._quiet_run >= self._end_blocks or self._buf_samples >= self._max_samples:
            utt = np.concatenate(self._buf)
            self._reset()
            if utt.size >= self._min_samples:
                out.append(utt)
        return out

    def reset(self) -> None:
        """Forget the current utterance (e.g. the mic is muted while the bot speaks)."""
        self._reset()
        self._pre.clear()

    def _reset(self) -> None:
        self._speaking = False
        self._buf = []
        self._buf_samples = 0
        self._loud_run = 0
        self._quiet_run = 0


def lower_process_priority() -> None:
    """Keep the bot from competing with the game (Windows: BELOW_NORMAL)."""
    try:
        if sys.platform == "win32":
            import ctypes

            kernel32 = ctypes.windll.kernel32
            kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), 0x00004000)
        else:
            import os

            os.nice(5)
    except Exception as exc:  # cosmetic; never fatal
        log.debug("could not lower process priority: %s", exc)


def _pick_device(spec: str) -> int | None:
    """'' = system default; a number = device index; text = part of the device name."""
    import sounddevice as sd

    spec = spec.strip()
    if not spec:
        return None
    if spec.isdigit():
        return int(spec)
    for i, dev in enumerate(sd.query_devices()):
        if dev["max_input_channels"] > 0 and spec.lower() in dev["name"].lower():
            return i
    raise RuntimeError(f"No microphone matching VOICE_DEVICE={spec!r}")


class VoiceListener:
    """Listens to the mic and calls on_wake(transcript) when the bot is called by name."""

    def __init__(
        self,
        settings: "Settings",
        on_wake: Callable[[str], None],
        *,
        on_transcript: Callable[[str, bool], None] | None = None,
        muted: Callable[[], bool] | None = None,
        game: Callable[[], str | None] | None = None,
    ) -> None:
        self._s = settings
        self._muted = muted  # True while the bot itself is talking: ignore the mic
        self._on_wake = on_wake
        self._on_transcript = on_transcript
        self._model: Any = None
        self._game = game  # the stream's category: picks the game's words for Whisper
        self._prompts: dict[str | None, str] = {}
        self._prompt = self._prompt_for(None)
        self._dead_warned = float("-inf")  # last "mic gives only silence" warning
        self._reopened = False  # reopened once for this silent spell already

    def _prompt_for(self, game: str | None) -> str:
        if game not in self._prompts:
            self._prompts[game] = load_voice_words(game=game)
            if game:
                log.info("voice words for %s loaded", game)
        return self._prompts[game]

    def _load_model(self) -> Any:
        from faster_whisper import WhisperModel

        log.info("loading Whisper '%s' (CPU, int8)...", self._s.voice_model)
        model = WhisperModel(
            self._s.voice_model,
            device="cpu",
            compute_type="int8",
            cpu_threads=self._s.voice_cpu_threads,
            num_workers=1,
            download_root="models",
        )
        log.info("Whisper ready")
        return model

    def _transcribe(self, audio: np.ndarray) -> str:
        segments, _ = self._model.transcribe(
            audio,
            language=self._s.voice_language or None,
            beam_size=1,
            vad_filter=True,
            condition_on_previous_text=False,
            without_timestamps=True,
            initial_prompt=self._prompt,
        )
        return " ".join(seg.text.strip() for seg in segments).strip()

    async def run(self) -> None:
        import sounddevice as sd

        if self._model is None:
            self._model = await asyncio.to_thread(self._load_model)
        device = _pick_device(self._s.voice_device)
        info = sd.query_devices(device, kind="input")
        rate = int(info["default_samplerate"])
        block = max(1, int(rate * BLOCK_S))
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=MAX_QUEUE_BLOCKS)

        def push(data: np.ndarray) -> None:
            if queue.full():
                queue.get_nowait()  # drop the oldest; we're behind
            queue.put_nowait(data)

        def callback(indata: np.ndarray, frames: int, t: Any, status: Any) -> None:
            # PortAudio thread: hand a copy to the event loop, do nothing else here.
            loop.call_soon_threadsafe(push, indata[:, 0].copy())

        segmenter = SpeechSegmenter(rate)
        stream = sd.InputStream(
            device=device, channels=1, samplerate=rate, blocksize=block,
            dtype="float32", callback=callback,
        )
        log.info("listening on mic: %s (%d Hz)", info["name"], rate)
        dead_blocks, dead_limit = 0, int(DEAD_AFTER_S / BLOCK_S)
        with stream:
            while True:
                data = await queue.get()
                if data.size and float(np.max(np.abs(data))) < DEAD_PEAK:
                    dead_blocks += 1
                    if dead_blocks == dead_limit:
                        now = loop.time()
                        if now - self._dead_warned > DEAD_WARN_EVERY_S:
                            self._dead_warned = now
                            log.warning(
                                "the mic '%s' has given only silence for %.0fs: is it muted, or "
                                "is another program holding it (Windows Sound > Recording > "
                                "Properties > Advanced > untick 'Allow applications to take "
                                "exclusive control')?", info["name"], DEAD_AFTER_S,
                            )
                        if not self._reopened:
                            self._reopened = True
                            log.info("reopening the mic")
                            return  # the supervisor starts the listener again
                else:
                    if dead_blocks >= dead_limit:
                        log.info("the mic is picking up sound again")
                    dead_blocks = 0
                    self._reopened = False
                if self._muted is not None and self._muted():
                    segmenter.reset()  # drop anything half-heard (likely the bot's own voice)
                    continue
                for utt in segmenter.feed(data):
                    audio = resample(utt, rate)
                    if self._game is not None:
                        self._prompt = self._prompt_for(self._game())
                    try:
                        text = await asyncio.to_thread(self._transcribe, audio)
                    except Exception as exc:
                        log.warning("transcription failed: %s", exc)
                        continue
                    if not text:
                        continue
                    if echoes_prompt(text, self._prompt):
                        log.info("voice ignored (Whisper echoed its prompt): %s", text[:120])
                        continue
                    woke = is_wake(text, self._s.voice_wake_words)
                    if self._on_transcript:
                        self._on_transcript(text, woke)
                    if woke:
                        log.info("voice (wake): %s", text[:200])
                        self._on_wake(text)
                    else:
                        log.debug("voice: %s", text[:200])
