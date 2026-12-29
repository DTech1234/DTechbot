r"""PoE2 coach test: asks the bot questions as the streamer, with the game set to PoE2.

Run:  .venv\Scripts\python.exe scripts\coach_test.py ["pergunta"] ["outra pergunta"] [--web]
No Twitch. Uses 1-2 AI calls per question (a second one when the bot looks things up).
Shows what local data went into the prompt. --web also allows a Tavily search.
"""
from __future__ import annotations

import asyncio
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import main  # noqa: E402
from src.brain import Brain  # noqa: E402
from src.budget import CallBudget  # noqa: E402
from src.builds import BuildBook  # noqa: E402
from src.config import load_settings  # noqa: E402
from src.knowledge import KnowledgeBase  # noqa: E402
from src.models import ChatMessage  # noqa: E402
from src.prices import PriceBook  # noqa: E402
from src.search import TavilySearch  # noqa: E402

DEFAULT_QUESTIONS = (
    "dtechbot, o que faz o skeletal sniper?",
    "dtechbot, quais as ascendências da witch e qual é melhor pra minion?",
    "dtechbot, quanto tá valendo uma divine em exalted?",
    "dtechbot, o que vale a pena pegar do chão pra vender?",
)


async def run(questions: list[str], web: bool) -> None:
    logging.basicConfig(level=logging.INFO, format="  · %(name)s: %(message)s")
    for noisy in ("httpx", "openai", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    settings = load_settings()
    kb = KnowledgeBase.load()
    if kb is None:
        print("Sem base do PoE2: rode scripts\\build_poe2_kb.py primeiro.")
    prices = PriceBook(settings.poe_ninja_contact, settings.poe_ninja_league)
    if prices.due():
        print("Atualizando preços do poe.ninja (~25 s)...")
        await prices.refresh()
    searcher = TavilySearch(settings.search_api_key) if web and settings.search_api_key else None
    brain = Brain(
        settings, main.build_provider(settings),
        CallBudget(settings.llm_max_calls_per_min, settings.llm_max_calls_per_day),
        searcher=searcher, knowledge=kb, prices=prices, per_user_cooldown_s=0,
    )
    brain.game = "Path of Exile 2"
    builds = BuildBook(prices=prices)  # the saved "minha build", as in the live bot
    await builds.load()
    brain.build_context = builds.context
    for q in questions:
        print(f"\n> {q}")
        msg = ChatMessage(
            author_login=settings.channel_login, author_display=settings.channel_login,
            text=q, is_broadcaster=True, mentions_bot=True, from_voice=True,
        )
        t = time.monotonic()
        reply = await brain.respond_to(msg, notify=lambda s: _print_async(f"  (bot) {s}"))
        print(f"  bot ({time.monotonic() - t:.1f} s): {reply}")
        await asyncio.sleep(settings.mention_cooldown_s / 2 + 0.5)  # streamer cooldown


async def _print_async(text: str) -> None:
    print(text)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--web"]
    asyncio.run(run(args or list(DEFAULT_QUESTIONS), "--web" in sys.argv))
