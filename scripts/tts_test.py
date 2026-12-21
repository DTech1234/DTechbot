r"""Voice-output test: the bot says one line out loud (no Twitch, no AI).

Run:
  .venv\Scripts\python.exe scripts\tts_test.py
  .venv\Scripts\python.exe scripts\tts_test.py "Fala, chat! Bora derrotar esse boss?"
  .venv\Scripts\python.exe scripts\tts_test.py --voice pt-BR-FranciscaNeural --rate +20%
  .venv\Scripts\python.exe scripts\tts_test.py --devices     (list audio outputs for TTS_DEVICE)

Uses TTS_VOICE / TTS_RATE / TTS_VOLUME / TTS_DEVICE from .env unless given here.
Voices: pt-BR-AntonioNeural (male), pt-BR-FranciscaNeural (female).
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

from src.tts import EdgeVoice, Speaker, pick_output_device, say_once  # noqa: E402

DEFAULT_LINE = "Fala, chat! Aqui é o DTechBot. Se o boss te pegar, pelo menos o loot fica bonito."


def list_devices() -> None:
    import sounddevice as sd

    default_out = sd.default.device[1]
    for i, dev in enumerate(sd.query_devices()):
        if dev["max_output_channels"] > 0:
            mark = "  <- padrão" if i == default_out else ""
            print(f"{i:3d}  {dev['name']}{mark}")


async def main() -> None:
    load_dotenv()
    p = argparse.ArgumentParser()
    p.add_argument("text", nargs="?", default=DEFAULT_LINE)
    p.add_argument("--voice", default=os.getenv("TTS_VOICE") or "pt-BR-AntonioNeural")
    p.add_argument("--rate", default=os.getenv("TTS_RATE") or "+10%")
    p.add_argument("--volume", default=os.getenv("TTS_VOLUME") or "+0%")
    p.add_argument("--device", default=os.getenv("TTS_DEVICE") or "")
    p.add_argument("--devices", action="store_true", help="list audio outputs and exit")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    if args.devices:
        list_devices()
        return

    voice = EdgeVoice(args.voice, rate=args.rate, volume=args.volume)
    speaker = Speaker(voice, device=pick_output_device(args.device))
    print(f"Voz: {args.voice} ({args.rate}). Falando: {args.text}", flush=True)
    t0 = time.monotonic()
    ok = await say_once(speaker, args.text)
    if ok:
        print(f"Pronto ({time.monotonic() - t0:.1f}s no total, incluindo a fala).")
    else:
        print("Falhou: veja o aviso acima (sem internet? voz com nome errado?).")


if __name__ == "__main__":
    asyncio.run(main())
