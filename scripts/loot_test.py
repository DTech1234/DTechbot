"""Check PoE2 items without Twitch or AI: sell (where, for how much), disenchant or salvage.

    .venv\\Scripts\\python.exe scripts\\loot_test.py            # watch: Ctrl+C (market), Shift+Ctrl+C (build)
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

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from src.clipboard import Clipboard, watch_items  # noqa: E402
from src.config import load_settings  # noqa: E402
from src.loot import read_item, LootAdvisor  # noqa: E402
from src.pob import read_code  # noqa: E402
from src.upgrade import judge  # noqa: E402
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

    mine = None  # the saved "minha build" (data/builds/current.txt), for the build line
    try:
        mine = read_code((ROOT / "data" / "builds" / "current.txt").read_text(encoding="utf-8"))
    except OSError:
        pass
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
        if mine is not None:
            print(f"  pra build: {judge(item, mine) or '-'}")
        print(f"  [{verdict.action}] {verdict.text}")


    async def check_build(text: str) -> None:
        item = await read_item(text, trade) if text else None
        if item is None:
            print("Shift+Ctrl+C: nenhum item copiado. Dá Ctrl+C nele antes.")
            return
        print(f"\n[Shift+Ctrl+C] {item.short()}\n  pra build: {(judge(item, mine) if mine else None) or '-'}")

    try:
        if args and args[0] != "--once":
            await check(Path(args[0]).read_text(encoding="utf-8"))
        elif args:
            await check(await asyncio.to_thread(Clipboard().read_text) or "")
        else:
            print("No jogo: Ctrl+C = mercado, Shift+Ctrl+C = build (com Alt = mais detalhes). Ctrl+C aqui para sair.")
            await watch_items(check, on_build_item=check_build)
    finally:
        await trade.close()


if __name__ == "__main__":
    try:
        asyncio.run(main(sys.argv[1:]))
    except KeyboardInterrupt:
        pass
