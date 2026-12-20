"""Vision (Phase 2): small JPEG screenshots from OBS, only when the bot is about to speak.

No continuous capture: one OBS screenshot per unprompted comment (every few minutes) and
one per streamer mention. OBS scales and compresses the image itself.
"""
from __future__ import annotations

import asyncio
import base64
import io
import logging
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from src.config import Settings

log = logging.getLogger(__name__)
# obsws-python logs the OBS password at INFO when it connects, and full tracebacks on
# every failed connect. Never let either reach our logs.
logging.getLogger("obsws_python").setLevel(logging.CRITICAL)

GRAB_TIMEOUT_S = 4.0
WARN_EVERY_S = 300.0
RETRY_AFTER_FAIL_S = 30.0  # OBS down: don't make every reply wait for a timeout
THUMB_SIZE = (64, 36)


def thumbnail(jpeg: bytes) -> np.ndarray | None:
    """Tiny grayscale version of the frame, for change/black-screen checks."""
    try:
        from PIL import Image

        with Image.open(io.BytesIO(jpeg)) as img:
            img.draft("L", (THUMB_SIZE[0] * 2, THUMB_SIZE[1] * 2))  # fast JPEG downscale
            small = img.convert("L").resize(THUMB_SIZE)
            return np.asarray(small, dtype=np.float32)
    except Exception as exc:
        log.debug("could not decode frame: %s", exc)
        return None


class FrameGate:
    """Decides if a frame is worth sending to the AI.

    Skips black/loading screens and frames that barely changed since the last one sent,
    unless `force_after_s` has passed.
    """

    def __init__(
        self,
        *,
        min_diff: float = 6.0,
        dark_level: float = 12.0,
        force_after_s: float = 600.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._min_diff = min_diff
        self._dark = dark_level
        self._force = force_after_s
        self._clock = clock
        self._last: np.ndarray | None = None
        self._last_t = float("-inf")

    def check(self, thumb: np.ndarray | None) -> str:
        """'ok', or why the frame should not be sent: 'bad', 'dark', 'same'."""
        if thumb is None:
            return "bad"
        if float(thumb.mean()) < self._dark:
            return "dark"
        if self._last is not None:
            diff = float(np.abs(thumb - self._last).mean())
            # After force_after_s a small change is enough, but a frozen screen
            # (menu, passive tree, AFK) is still "same": no comment on it again.
            limit = self._min_diff if self._clock() - self._last_t < self._force else self._min_diff / 4
            if diff < limit:
                return "same"
        return "ok"

    def mark_sent(self, thumb: np.ndarray) -> None:
        self._last = thumb
        self._last_t = self._clock()


class ObsCamera:
    """Takes screenshots through OBS WebSocket v5. Never raises: returns None on failure."""

    def __init__(self, settings: "Settings") -> None:
        self._s = settings
        self._client: Any = None
        self._last_warn = float("-inf")
        self._lock = threading.Lock()  # a timed-out grab may still be running
        self._retry_at = float("-inf")

    def _warn(self, msg: str, *args: object) -> None:
        now = time.monotonic()
        if now - self._last_warn >= WARN_EVERY_S:
            self._last_warn = now
            log.warning(msg, *args)

    def _connect(self) -> Any:
        from obsws_python import ReqClient

        client = ReqClient(
            host=self._s.obs_host,
            port=self._s.obs_port,
            password=self._s.obs_password,
            timeout=3,
        )
        log.info("connected to OBS at %s:%d", self._s.obs_host, self._s.obs_port)
        return client

    def _grab_sync(self) -> bytes | None:
        if not self._lock.acquire(blocking=False):
            return None
        try:
            return self._grab_locked()
        finally:
            self._lock.release()

    def _grab_locked(self) -> bytes | None:
        try:
            if self._client is None:
                self._client = self._connect()
            source = self._s.obs_source
            if not source:
                # The program scene = exactly what viewers see (even in Studio Mode).
                source = self._client.get_current_program_scene().current_program_scene_name
            width = self._s.vision_width
            resp = self._client.get_source_screenshot(
                source, "jpeg", width, max(8, width * 9 // 16), self._s.vision_quality
            )
            data: str = resp.image_data
            return base64.b64decode(data.split(",", 1)[1] if "," in data else data)
        except Exception as exc:
            self._drop_client()
            self._warn(
                "OBS screenshot failed (%s: %s). Is OBS open with WebSocket on, port %d, "
                "right password in .env?",
                type(exc).__name__,
                self._mask(str(exc)[:200]),
                self._s.obs_port,
            )
            return None

    def _mask(self, text: str) -> str:
        pw = self._s.obs_password
        return text.replace(pw, "***") if pw else text

    def _drop_client(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            try:
                client.disconnect()
            except Exception:
                pass

    async def grab(self, timeout_s: float = GRAB_TIMEOUT_S) -> bytes | None:
        if time.monotonic() < self._retry_at:
            return None
        try:
            jpeg = await asyncio.wait_for(asyncio.to_thread(self._grab_sync), timeout_s)
        except TimeoutError:
            self._warn("OBS screenshot timed out (is the OBS WebSocket server on?)")
            jpeg = None
        if jpeg is None:
            self._retry_at = time.monotonic() + RETRY_AFTER_FAIL_S
        return jpeg

    def close(self) -> None:
        self._drop_client()
