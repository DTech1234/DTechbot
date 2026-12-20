r"""Vision test: takes one screenshot from OBS, saves it, and asks the AI what it sees.

Run:  .venv\Scripts\python.exe scripts\vision_test.py
Saves logs\vision_test.jpg (what the bot sees). Uses 1 AI call. Nothing goes to Twitch.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import main  # noqa: E402
from src.config import load_settings  # noqa: E402
from src.vision import ObsCamera, thumbnail  # noqa: E402


async def run() -> None:
    settings = load_settings()
    cam = ObsCamera(settings)
    jpeg = await cam.grab()
    cam.close()
    if jpeg is None:
        print("FALHOU: nao consegui a imagem do OBS.")
        print("Confira: OBS aberto > Ferramentas > Configuracoes do servidor WebSocket >")
        print("'Ativar servidor WebSocket' marcado, porta 4455, e a senha igual a OBS_PASSWORD no .env")
        return
    out = Path("logs") / "vision_test.jpg"
    out.parent.mkdir(exist_ok=True)
    out.write_bytes(jpeg)
    thumb = thumbnail(jpeg)
    bright = float(thumb.mean()) if thumb is not None else 0.0
    print(f"OK: imagem de {len(jpeg) // 1024} KB salva em {out} (brilho medio {bright:.0f}/255)")
    provider = main.build_provider(settings)
    reply = await provider.complete(
        "Responda em português do Brasil, em uma frase curta.",
        "Descreva o que está acontecendo nesta imagem de uma live de jogos.",
        jpeg,
    )
    print("A IA viu:", reply)


if __name__ == "__main__":
    asyncio.run(run())
