r"""Voice-output test: the bot says one line out loud (no Twitch, no AI).

Run:
  .venv\Scripts\python.exe scripts\tts_test.py
  .venv\Scripts\python.exe scripts\tts_test.py "Fala, chat! Bora derrotar esse boss?"
  .venv\Scripts\python.exe scripts\tts_test.py --voice pt-BR-FranciscaNeural --rate +20%
  .venv\Scripts\python.exe scripts\tts_test.py --local-after 0   (the local Piper voice at once)
  .venv\Scripts\python.exe scripts\tts_test.py --devices     (list audio outputs for TTS_DEVICE)

Same voice race as the bot: the Edge voices in TTS_VOICE (comma-separated) plus the local
Piper voice (TTS_LOCAL_VOICE) after TTS_LOCAL_AFTER_S. Uses the .env values unless given here.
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

from types import SimpleNamespace  # noqa: E402

from src.tts import build_speaker, say_once  # noqa: E402

DEFAULT_LINE = "Fala, chat! Aqui é o DTechBot. Se o boss te pegar, pelo menos o loot fica bonito."


def list_devices() -> None:
    import sounddevice as sd

    default_out = sd.default.device[1]
    for i, dev in enumerate(sd.query_devices()):
        if dev["max_output_channels"] > 0:
            mark = "  <- padrão" if i == default_out else ""
            print(f"{i:3d}  {dev['name']}{mark}")


async def main() -> None:
    load_dotenv(override=True)
    p = argparse.ArgumentParser()
    p.add_argument("text", nargs="?", default=DEFAULT_LINE)
    p.add_argument("--voice", default=os.getenv("TTS_VOICE") or "pt-BR-AntonioNeural,pt-BR-FranciscaNeural")
    p.add_argument("--local", default=os.getenv("TTS_LOCAL_VOICE", "models/piper/pt_BR-faber-medium.onnx"))
    p.add_argument("--local-after", type=float, default=float(os.getenv("TTS_LOCAL_AFTER_S") or 3.0))
    p.add_argument("--rate", default=os.getenv("TTS_RATE") or "+10%")
    p.add_argument("--volume", default=os.getenv("TTS_VOLUME") or "+0%")
    p.add_argument("--device", default=os.getenv("TTS_DEVICE") or "")
    p.add_argument("--devices", action="store_true", help="list audio outputs and exit")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    if args.devices:
        list_devices()
        return

    speaker = build_speaker(SimpleNamespace(
        tts_voice=args.voice, tts_rate=args.rate, tts_volume=args.volume, tts_device=args.device,
        tts_local_voice=args.local, tts_local_after_s=args.local_after,
    ))
    print(f"Vozes: {args.voice} + local depois de {args.local_after:g}s. Falando: {args.text}", flush=True)
    t0 = time.monotonic()
    ok = await say_once(speaker, args.text)
    if ok:
        print(f"Pronto ({time.monotonic() - t0:.1f}s no total, incluindo a fala).")
    else:
        print("Falhou: veja o aviso acima (sem internet? voz com nome errado?).")


if __name__ == "__main__":
    asyncio.run(main())
