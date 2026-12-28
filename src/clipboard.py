"""Watch the Windows clipboard for PoE2 item copies (Ctrl+C over an item in game).

No new dependency: ctypes + user32/kernel32. The loop only asks Windows for the
clipboard's sequence number (a counter, no data) a few times a second. The text is read
only when that number changes, and anything that isn't a PoE2 item is dropped without
being logged or kept, because the clipboard may hold private things.
"""
from __future__ import annotations

import asyncio
import logging
import sys
from typing import Awaitable, Callable

from src.poe2item import looks_like_item
from src.pob import looks_like_pob

log = logging.getLogger(__name__)

POLL_S = 0.3
CF_UNICODETEXT = 13
MAX_CHARS = 20_000
REPEAT_S = 20.0  # the same item is checked again only after this long


def _win32():
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    return ctypes, user32, kernel32


class Clipboard:
    """Windows clipboard text. `available` is False elsewhere (the watcher then idles)."""

    def __init__(self) -> None:
        self.available = sys.platform == "win32"
        self._api = None
        if self.available:
            try:
                self._api = _win32()
            except (OSError, AttributeError) as exc:
                log.info("clipboard unavailable: %s", type(exc).__name__)
                self.available = False

    def sequence(self) -> int:
        if self._api is None:
            return 0
        return int(self._api[1].GetClipboardSequenceNumber())

    def read_text(self) -> str | None:
        """Current clipboard text, or None (no text, or another program holds it)."""
        if self._api is None:
            return None
        ctypes, user32, kernel32 = self._api
        if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return None
        if not user32.OpenClipboard(None):
            return None
        try:
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return None
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return None
            try:
                return ctypes.wstring_at(ptr)[:MAX_CHARS]
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()


async def watch_items(
    on_item: Callable[[str], Awaitable[None]],
    clipboard: Clipboard | None = None,
    poll_s: float = POLL_S,
    on_build: Callable[[str], Awaitable[None]] | None = None,
) -> None:
    """Call `on_item(text)` for each new PoE2 item text copied to the clipboard, and
    `on_build(code)` for each Path of Building build code ("Ctrl+C de build")."""
    clip = clipboard or Clipboard()
    if not clip.available:
        log.info("item checks off: the clipboard is only readable on Windows")
        return
    last_seq = clip.sequence()  # ignore whatever was copied before the bot started
    last_text, last_at = "", 0.0
    loop = asyncio.get_running_loop()
    while True:
        await asyncio.sleep(poll_s)
        seq = clip.sequence()
        if seq == last_seq:
            continue
        last_seq = seq
        text = await asyncio.to_thread(clip.read_text)
        if not text:
            continue
        if on_build is not None and not looks_like_item(text):
            if await asyncio.to_thread(looks_like_pob, text):
                if text != last_text or loop.time() - last_at >= REPEAT_S:
                    last_text, last_at = text, loop.time()
                    await on_build(text)
            continue  # not an item: never logged
        if not looks_like_item(text):
            continue  # not a PoE2 item: never logged
        if text == last_text and loop.time() - last_at < REPEAT_S:
            continue  # the same item copied again right away
        last_text, last_at = text, loop.time()
        await on_item(text)
