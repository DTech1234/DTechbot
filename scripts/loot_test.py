"""Check PoE2 items without Twitch or AI: sell (where, for how much), disenchant or salvage.

    .venv\\Scripts\\python.exe scripts\\loot_test.py            # watch: Ctrl+C items in game
    .venv\\Scripts\\python.exe scripts\\loot_test.py --once     # the item on the clipboard now
    .venv\\Scripts\\python.exe scripts\\loot_test.py item.txt   # an item text saved in a file

Uses poe.ninja prices (data/poe2/prices.json, refreshed if older than an hour) and the
official trade site for rares.
"""
from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8")

from src.clipboard import Clipboard, watch_items  # noqa: E402
from src.config import load_settings  # noqa: E402
from src.loot import read_item, LootAdvisor  # noqa: E402
from src.prices import PriceBook  # noqa: E402
from src.trade import TradeClient  # noqa: E402


async def main(args: list[str]) -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    s = load_settings()
    prices = PriceBook(s.poe_ninja_contact, s.poe_ninja_league)
    if prices.due():
        print("Atualizando preços do poe.ninja (~25 s)...")
        await prices.refresh()
    trade = TradeClient(prices.league or s.poe_ninja_league, s.poe_trade_contact)
    advisor = LootAdvisor(prices, trade, s.loot_min_sell_exalted)

    async def check(text: str) -> None:
        item = await read_item(text, trade)
        if item is None:
            print("Isso não parece um item do PoE2 (copie com Ctrl+C sobre o item no jogo).")
            return
        print(f"\n> {item.short()}  ({len(item.mods)} atributos)")
        for m in item.mods:
            print(f"    {m.kind:10} t{m.tier}  {m.text}")
        verdict = await advisor.check(item)
        print(f"  bot diz: {advisor.market_line(item, verdict)}")
        print(f"  [{verdict.action}] {verdict.text}")

    try:
        if args and args[0] != "--once":
            await check(Path(args[0]).read_text(encoding="utf-8"))
        elif args:
            await check(await asyncio.to_thread(Clipboard().read_text) or "")
        else:
            print("Copie itens no jogo com Ctrl+C (Ctrl+Alt+C dá mais detalhes). Ctrl+C aqui para sair.")
            await watch_items(check)
    finally:
        await trade.close()


if __name__ == "__main__":
    try:
        asyncio.run(main(sys.argv[1:]))
    except KeyboardInterrupt:
        pass
