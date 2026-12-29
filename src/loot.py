"""What to do with a copied PoE2 item: sell it (where and for how much), disenchant or salvage.

Flow: the streamer presses Ctrl+C over an item in game -> parse_item -> LootAdvisor.check.
The streamer then asks "dtechbot, olha o item do Ctrl+C" and hears the standard line
(market_line): "É sucata." or "Testa no mercado por X orbs do tipo Y." (LOOT_ANNOUNCE=true
also says it right after the copy).
Prices: poe.ninja (currency, uniques, gems; refreshed hourly) first, then the official
trade site for rares/magic (and uniques poe.ninja doesn't know). No LLM call: the verdict
is instant and free. The brain also gets the last item, so a follow-up question by voice
("dtechbot, isso serve na minha build?") can use it.

Vendor rules in PoE2 1.0: disenchanting gives shards (magic -> Transmutation Shards,
rare -> Regal Shards, unique -> Chance Shards; 10 shards = 1 orb). The Salvage Bench turns
quality into quality currency and sockets into Artificer's Shards.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
import unicodedata
from dataclasses import dataclass, replace
from typing import Callable

from src.poe2item import Item, parse_item
from src.poe2pt import is_portuguese
from src.prices import PriceBook
from src.trade import IGNORED_RE, TradeClient, TradeResult, estimate

log = logging.getLogger(__name__)

BASE_CURRENCY = {"Exalted Orb", "Divine Orb", "Chaos Orb", "Mirror of Kalandra"}
SHARDS = {"Magic": "Transmutation Shards", "Rare": "Regal Shards", "Unique": "Chance Shards"}
STACKABLE_RARITIES = {"Currency", "Gem", "Divination Card"}


@dataclass(frozen=True, slots=True)
class Verdict:
    action: str  # sell_exchange | sell_trade | keep | disenchant | salvage | vendor | identify | unknown
    text: str  # short pt-BR line for chat/voice
    value_ex: float | None = None  # estimated value, in Exalted Orbs
    sure: bool = True  # False: no price found (a junk verdict by default, not a known low value)
    wait_s: float = 0.0  # the trade site is limiting us for this long
    few: bool = False  # the price comes from very few similar listings


class LootAdvisor:
    def __init__(self, prices: PriceBook | None, trade: TradeClient | None,
                 min_sell_ex: float = 5.0) -> None:
        self.prices = prices
        self.trade = trade
        self.min_sell_ex = min_sell_ex

    # ----- money helpers ----------------------------------------------------------
    @property
    def rate(self) -> float:
        """Exalted per Divine (poe.ninja); 0 when unknown."""
        return self.prices.exalted_per_divine if self.prices is not None else 0.0

    def ninja_ex(self, name: str) -> float | None:
        if self.prices is None or not self.rate:
            return None
        p = self.prices.get(name)
        return p.divine * self.rate if p is not None else None

    def to_ex(self, amount: float, currency: str) -> float | None:
        if currency == "Exalted Orb":
            return amount
        if currency == "Divine Orb" and self.rate:
            return amount * self.rate
        unit = self.ninja_ex(currency)
        return amount * unit if unit is not None else None

    def orbs(self, ex: float) -> tuple[str, str]:
        """A listing price: (amount, orb type). Divine from ~1 divine up, else Exalted."""
        if self.rate and ex >= self.rate * 0.95:
            d = ex / self.rate
            amount = f"{d:.0f}" if d >= 10 else f"{d:.1f}".removesuffix(".0")
            return amount.replace(".", ","), "Divine"
        return f"{max(1, round(ex))}", "Exalted"

    def market_line(self, item: Item, v: Verdict) -> str:
        """The standard answer: "É sucata." or "Testa no mercado por X orbs do tipo Y."."""
        if v.action in ("sell_trade", "sell_exchange"):
            if v.value_ex is None:
                return "Testa no mercado com preço alto e vai baixando: não achei nenhum parecido à venda."
            amount, orb = self.orbs(v.value_ex)
            plural = "orb" if amount == "1" else "orbs"
            doubt = " Só achei uns poucos parecidos, então é chute." if v.few else ""
            return f"Testa no mercado por {amount} {plural} do tipo {orb}.{doubt}"
        if v.action == "identify":
            return v.text
        if v.action == "keep" and item.name in BASE_CURRENCY:
            return "Não é pra vender: é moeda de troca, guarda."
        if not v.sure and v.wait_s > 0:
            when = f"{v.wait_s:.0f} s" if v.wait_s < 90 else f"{v.wait_s / 60:.0f} min"
            return f"Sem preço agora: o site do trade limitou minhas buscas. Guarda e copia de novo daqui a {when}."
        if v.action == "unknown" and v.sure and item.rarity in ("Rare", "Unique"):
            return "Não achei nenhum parecido à venda. Se os atributos forem bons, anuncia alto; senão é sucata."
        if not v.sure or v.action == "unknown":
            return "Não consegui o preço agora: testa no mercado e vê se alguém chama."
        if v.action == "keep":
            return "É sucata por enquanto: junta mais antes de vender."
        hint = {
            "disenchant": "desencanta no vendedor.",
            "salvage": "recicla no Salvage Bench.",
            "vendor": "vende pro vendedor.",
        }.get(v.action, "")
        return f"É sucata: {hint}" if hint else "É sucata."

    def money(self, ex: float) -> str:
        if self.rate and ex >= self.rate * 0.95:
            d = ex / self.rate
            text = f"{d:.0f}" if d >= 10 else f"{d:.1f}".removesuffix(".0")
            return f"{text} divine"
        if ex >= 1.5:
            return f"{ex:.0f} exalted"
        if ex >= 0.95:
            return "1 exalted"
        return "menos de 1 exalted"

    # ----- the verdict ----------------------------------------------------------------
    async def check(self, item: Item) -> Verdict:
        if item.rarity in STACKABLE_RARITIES or item.item_class.startswith(("Stackable", "Uncut")):
            return self._stackable(item)
        if item.unidentified:
            if item.rarity == "Rare":
                return Verdict("identify", "Identifica primeiro com um Scroll of Wisdom, aí eu vejo os atributos.")
            if item.rarity == "Unique":
                return Verdict("identify", "Unique não identificado: identifica pra eu saber qual é.")
            if item.rarity == "Magic":
                return Verdict("disenchant", "Mágico não identificado quase nunca vale nada: desencanta pra pegar Transmutation Shards.")
        if item.rarity == "Unique":
            return await self._unique(item)
        if item.rarity in ("Rare", "Magic"):
            return await self._rare(item)
        return self._junk(item, None, "item branco")

    def _stackable(self, item: Item) -> Verdict:
        unit = self.ninja_ex(item.name)
        if unit is None:
            return Verdict("unknown", f"Não tenho preço pra {item.name} no poe.ninja. Confere no Currency Exchange.")
        total = unit * item.stack
        each = f" (cada um ~{self.money(unit)})" if item.stack > 1 else ""
        worth = (f"{item.stack}x {item.name} valem ~{self.money(total)}{each}." if item.stack > 1
                 else f"{item.name} vale ~{self.money(total)}.")
        if item.name in BASE_CURRENCY:
            return Verdict("keep", f"{worth} É moeda de troca, guarda.", total)
        if total >= self.min_sell_ex:
            return Verdict("sell_exchange", f"{worth} Se não for usar, vende no Currency Exchange.", total)
        return Verdict("keep", f"{worth} Vale pouco: usa ou junta mais antes de vender.", total)

    async def _unique(self, item: Item) -> Verdict:
        ninja = self.ninja_ex(item.name)
        if ninja is not None:
            p = self.prices.get(item.name) if self.prices else None
            unsure = " Poucos anúncios, preço incerto." if p is not None and 0 < p.listings < 5 else ""
            corrupted = " Corrompido costuma valer menos." if item.corrupted else ""
            if ninja >= self.min_sell_ex:
                return Verdict(
                    "sell_trade",
                    f"{item.name} vale uns {self.money(ninja)} no poe.ninja. Anuncia no trade.{unsure}{corrupted}",
                    ninja,
                )
            return self._junk(item, ninja, item.name)
        result = await self.trade.price(item) if self.trade is not None else None
        return self._from_trade(item, result, item.name)

    async def _rare(self, item: Item) -> Verdict:
        if self.trade is None:
            return self._junk(item, None, "esse item", unknown=True)
        result = await self.trade.price(item)
        return self._from_trade(item, result, "esse item")

    def _from_trade(self, item: Item, result: TradeResult | None, label: str) -> Verdict:
        if result is None:
            wait = getattr(self.trade, "wait_s", lambda: 0.0)()
            return replace(self._junk(item, None, label, unknown=True), wait_s=wait)
        if result.total == 0 or not result.listings:
            if item.rarity == "Magic":
                return self._junk(item, None, label)
            high = sum(1 for m in item.explicit if 1 <= m.tier <= 2 and not IGNORED_RE.search(m.text))
            if high >= 2:
                return Verdict(
                    "sell_trade",
                    f"Não achei nenhum parecido à venda, e ele tem {high} atributos de tier alto: "
                    "pode valer bem. Anuncia alto e vai baixando se ninguém chamar.",
                )
            return Verdict(
                "unknown",
                "Não achei nenhum parecido à venda. Se os atributos forem bons pra alguma build, "
                "anuncia alto e vê se alguém morde; senão desencanta. Ctrl+Alt+C me mostra os tiers.",
            )
        values = [v for v in (self.to_ex(x.amount, x.currency) for x in result.listings) if v is not None]
        est = estimate(values, few=result.few)
        if est is None:
            return self._junk(item, None, label, unknown=True)
        suggested, cheapest = est
        top = max(values[: min(len(values), 5)])
        unsure = " Poucos parecidos, preço incerto." if result.few or result.relaxed else ""
        if suggested >= self.min_sell_ex:
            span = (f"de {self.money(cheapest)} a {self.money(top)}"
                    if self.money(top) != self.money(cheapest) else f"por {self.money(cheapest)}")
            return Verdict(
                "sell_trade",
                f"Esse vale! Anuncia por uns {self.money(suggested)}. Parecidos à venda {span} "
                f"({result.total} anúncios).{unsure}",
                suggested,
                few=result.few,
            )
        return self._junk(item, suggested, label)

    def _junk(self, item: Item, value_ex: float | None, label: str, *, unknown: bool = False) -> Verdict:
        sure = not unknown
        if unknown:
            head = "Não consegui o preço agora."
        elif value_ex is not None:
            head = f"Não vale vender: {label} sai por {self.money(value_ex)}."
        else:
            head = "Não vale vender."
        if item.rarity == "Unique":
            return Verdict("disenchant", f"{head} Desencanta no vendedor pra pegar Chance Shards.", value_ex, sure)
        if item.quality > 0 or item.sockets > 0:
            what = " e ".join(
                w for w, ok in (("a qualidade", item.quality > 0), ("os sockets", item.sockets > 0)) if ok
            )
            return Verdict("salvage", f"{head} Recicla no Salvage Bench: {what} vira material.", value_ex, sure)
        shards = SHARDS.get(item.rarity)
        if shards:
            return Verdict("disenchant", f"{head} Desencanta no vendedor pra pegar {shards}.", value_ex, sure)
        return Verdict("vendor", f"{head} Vende pro vendedor por gold ou deixa no chão.", value_ex, sure)


def describe(item: Item, verdict: Verdict | None = None) -> str:
    """The checked item and its verdict, for the coach's follow-up answers."""
    lines = [item.short()]
    mods = [f"{m.text} ({m.kind}{f', tier {m.tier}' if m.tier else ''})" for m in item.mods[:12]]
    if mods:
        lines.append("Atributos: " + "; ".join(mods))
    if verdict is not None:
        lines.append(f"Veredito do preço: {verdict.text}")
    return "\n".join(lines)


async def read_item(text: str, trade: TradeClient | None) -> Item | None:
    """Parse a Ctrl+C copy; a Portuguese game client's copy is translated to English first."""
    if is_portuguese(text):
        tr = await trade.portuguese() if trade is not None else None
        if tr is None:
            return None
        text = tr.translate(text)
    return parse_item(text)


# "dtechbot, olha o item do Ctrl C" (Whisper: "control C", "contro c", "ctrl+c", "copiei"...)
_ITEM_WORD = re.compile(r"\bite(?:m|ns|ms)\b")
_COPY_WORD = re.compile(r"\b(?:ctrl|ctl|control|controle|contro|contrl|copi\w*|clipboard)\b")


def asks_item_check(text: str) -> bool:
    """Does the streamer ask about the item they copied with Ctrl+C?"""
    norm = unicodedata.normalize("NFKD", text.casefold())
    norm = "".join(c for c in norm if not unicodedata.combining(c))
    norm = " ".join(re.sub(r"[^a-z0-9]+", " ", norm).split())
    return bool(_ITEM_WORD.search(norm) and _COPY_WORD.search(norm))


class ItemChecks:
    """The last Ctrl+C check, so the streamer can ask for its verdict by voice or chat."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, keep_s: float = 300.0) -> None:
        self._clock = clock
        self._keep_s = keep_s
        self._last: tuple[float, str] | None = None  # (when, standard line)
        self._item: tuple[float, Item] | None = None  # (when, the item), for "como crafto"
        self._done = asyncio.Event()
        self._done.set()

    def started(self, item: Item | None = None) -> None:
        if item is not None:
            self._item = (self._clock(), item)
        self._done.clear()

    def last_item(self) -> Item | None:
        """The last item copied in the past few minutes, or None."""
        if self._item is None or self._clock() - self._item[0] > self._keep_s:
            return None
        return self._item[1]

    def answered(self, item: Item, line: str) -> None:
        """A build check (Shift+Ctrl+C): done at once, a market check may still be running."""
        self._item = (self._clock(), item)
        self._last = (self._clock(), line)

    def finished(self, line: str | None) -> None:
        if line:
            self._last = (self._clock(), line)
        self._done.set()

    async def latest(self, wait_s: float = 20.0) -> str | None:
        """The standard line of the last check (waits for one still running), or None."""
        if not self._done.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._done.wait(), wait_s)
        if self._last is None or self._clock() - self._last[0] > self._keep_s:
            return None
        return self._last[1]
