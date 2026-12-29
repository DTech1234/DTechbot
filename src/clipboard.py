"""Watch the Windows clipboard for PoE2 item copies (Ctrl+C over an item in game).

No new dependency: ctypes + user32/kernel32. The loop only asks Windows for the
clipboard's sequence number (a counter, no data) a few times a second. The text is read
only when that number changes, and anything that isn't a PoE2 item is dropped without
being logged or kept, because the clipboard may hold private things.

Ctrl+C / Ctrl+Alt+C = market check; with Shift held = check for the streamer's build. Only
the state of Shift, Ctrl and C is read (no keyboard hook), to tell the two apart.
"""
from __future__ import annotations

import asyncio
import logging
import sys
from typing import Awaitable, Callable

from src.poe2item import looks_like_item
from src.pob import looks_like_pob

log = logging.getLogger(__name__)

POLL_S = 0.03  # short, to catch a quick tap of the shortcut
READ_TRIES = 5  # the game may still hold the clipboard right after the copy
PRESS_KEEP_S = 1.0  # a copy belongs to a shortcut pressed at most this long before it
NO_COPY_S = 0.6  # Shift+Ctrl+C with no copy after this long: use the last copied item
LAST_ITEM_S = 300.0
GAME_TITLE = "path of exile 2"
VK_SHIFT, VK_CONTROL, VK_C = 0x10, 0x11, 0x43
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


class CopyKeys:
    """Tells Ctrl+C from Shift+Ctrl+C by polling the state of those three keys."""

    def __init__(self) -> None:
        self._user32 = None
        self._was_down = False
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            u = ctypes.WinDLL("user32", use_last_error=True)
            u.GetAsyncKeyState.argtypes = [ctypes.c_int]
            u.GetAsyncKeyState.restype = ctypes.c_ushort
            u.GetForegroundWindow.restype = wintypes.HWND
            u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            self._user32 = u
            self._buffer = ctypes.create_unicode_buffer(256)

    def pressed(self) -> str | None:
        """"build" (Shift+Ctrl+C) or "market" (Ctrl+C) once per press, else None."""
        if self._user32 is None:
            return None
        state = self._user32.GetAsyncKeyState
        c = state(VK_C)  # 0x8000 = down now, 0x0001 = tapped since the last poll
        down = bool(c & 0x8000)
        new = (down or bool(c & 1)) and not self._was_down
        self._was_down = down
        if not new or not state(VK_CONTROL) & 0x8000:
            return None
        return "build" if state(VK_SHIFT) & 0x8000 else "market"

    def in_game(self) -> bool:
        """Is PoE2 the window in front? (the title is compared, never logged)"""
        if self._user32 is None:
            return False
        self._user32.GetWindowTextW(self._user32.GetForegroundWindow(), self._buffer, 256)
        return self._buffer.value.strip().casefold() == GAME_TITLE


async def watch_items(
    on_item: Callable[[str], Awaitable[None]],
    clipboard: Clipboard | None = None,
    poll_s: float = POLL_S,
    on_build: Callable[[str], Awaitable[None]] | None = None,
    on_build_item: Callable[[str], Awaitable[None]] | None = None,
    keys: CopyKeys | None = None,
) -> None:
    """Call `on_item(text)` for each PoE2 item copied with Ctrl+C, `on_build_item(text)` for
    Shift+Ctrl+C, and `on_build(code)` for each Path of Building code ("Ctrl+C de build").

    If the game copies nothing with Shift held, `on_build_item` gets the last copied item,
    or "" when there is none. The callbacks should return fast: copies aren't seen meanwhile.
    """
    clip = clipboard or Clipboard()
    if not clip.available:
        log.info("item checks off: the clipboard is only readable on Windows")
        return
    keys = keys or CopyKeys()
    loop = asyncio.get_running_loop()
    last_seq = clip.sequence()  # ignore whatever was copied before the bot started
    last_key: tuple[str, bool] = ("", False)  # what was handled last: (text, for the build?)
    last_at = 0.0
    item_text, item_at = "", 0.0
    press, press_at = None, 0.0
    waiting = False  # Shift+Ctrl+C pressed in game, no copy seen yet

    def repeated(text: str, build: bool) -> bool:
        nonlocal last_key, last_at
        if (text, build) == last_key and loop.time() - last_at < REPEAT_S:
            return True
        last_key, last_at = (text, build), loop.time()
        return False

    while True:
        await asyncio.sleep(poll_s)
        now = loop.time()
        new_press = keys.pressed()
        if new_press:
            press, press_at = new_press, now
            waiting = new_press == "build" and on_build_item is not None and keys.in_game()
        seq = clip.sequence()
        if seq == last_seq:
            if waiting and now - press_at >= NO_COPY_S:
                waiting = False
                text = item_text if item_text and now - item_at < LAST_ITEM_S else ""
                log.info("Shift+Ctrl+C copied nothing: %s", "using the last item" if text else "no recent item")
                if not repeated(text, True):
                    await on_build_item(text)
            continue
        last_seq = seq
        waiting = False
        # Decided before the read, so a later key press can't change this copy's kind.
        for_build = on_build_item is not None and press == "build" and now - press_at <= PRESS_KEEP_S
        text = None
        for attempt in range(READ_TRIES):
            text = await asyncio.to_thread(clip.read_text)
            if text or attempt == READ_TRIES - 1:
                break
            await asyncio.sleep(poll_s)
        if not text:
            continue
        if not looks_like_item(text):  # never logged
            if on_build is not None and await asyncio.to_thread(looks_like_pob, text):
                if not repeated(text, False):
                    await on_build(text)
            continue
        item_text, item_at = text, loop.time()
        if repeated(text, for_build):
            continue  # the same item copied again right away
        await (on_build_item if for_build else on_item)(text)
