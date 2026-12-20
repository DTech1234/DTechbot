r"""Mic test: prints everything the bot hears and marks when you called it.

Run:  .venv\Scripts\python.exe scripts\voice_test.py   (Ctrl+C to stop)
Nothing is sent to Twitch or to the AI.
"""
from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.audio import VoiceListener  # noqa: E402
from src.config import load_settings  # noqa: E402


def show(text: str, woke: bool) -> None:
    mark = "  >>> CHAMOU O BOT <<<" if woke else ""
    print(f"OUVI: {text}{mark}", flush=True)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    for noisy in ("faster_whisper", "huggingface_hub", "httpx"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    settings = load_settings()
    listener = VoiceListener(settings, on_wake=lambda _t: None, on_transcript=show)
    print("Carregando... (na primeira vez baixa o modelo de voz, ~150 MB)", flush=True)
    await listener.run()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nfim do teste")
