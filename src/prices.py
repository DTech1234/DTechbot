"""PoE2 item prices from poe.ninja's economy API (its supported public surface).

poe.ninja asks for: a descriptive User-Agent with a contact, cached/conditional
requests (ETag), and no fast polling (PoE2 data refreshes about hourly). So the bot
refreshes at most once an hour, only while the stream is on PoE2, one request at a
time, and keeps the last data in data/poe2/prices.json across restarts.
Never raises: a failed refresh keeps the old prices.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import aiohttp

from src.knowledge import DEFAULT_DIR, NameIndex

log = logging.getLogger(__name__)

API = "https://poe.ninja/poe2/api/economy"
EXCHANGE_TYPES = (
    "Currency", "Fragments", "Abyss", "UncutGems", "LineageSupportGems", "Essences",
    "SoulCores", "Idols", "Runes", "Ritual", "Expedition", "Delirium", "Breach",
    "Verisium", "Forgemarks",
)
ITEM_TYPES = (
    "UniqueWeapons", "UniqueArmours", "UniqueAccessories", "UniqueFlasks", "UniqueCharms",
    "UniqueJewels", "UniqueSanctumRelics", "UniqueTablets", "PrecursorTablets",
)
REFRESH_S = 3600.0
REQUEST_GAP_S = 1.0
_PRICE_INTENT_RE = re.compile(
    r"\b(pre[cç]o|vale|valor|quanto|vend[aeio]|caro|barat|lucr|divine|exalt|trade|negoci)",
    re.IGNORECASE,
)


def wants_price(text: str) -> bool:
    """Does the streamer ask about value/selling?"""
    return bool(_PRICE_INTENT_RE.search(text or ""))


@dataclass(frozen=True, slots=True)
class Price:
    name: str
    category: str
    divine: float  # value in Divine Orbs (poe.ninja's PoE2 primary currency)
    listings: int = 0  # 0 when unknown (exchange items report volume instead)
    base: str = ""


class PriceBook:
    def __init__(
        self,
        contact: str = "",
        league: str = "",
        *,
        cache_path: Path = DEFAULT_DIR / "prices.json",
        clock=time.time,
    ) -> None:
        who = f"; contact: {contact}" if contact else ""
        self.user_agent = f"DTechBot/0.1 (personal Twitch companion bot{who})"
        self.league = league
        self._cache_path = cache_path
        self._clock = clock
        self._etags: dict[str, str] = {}
        self._bodies: dict[str, dict] = {}
        self.updated = 0.0
        self.exalted_per_divine = 0.0
        self._prices: dict[str, Price] = {}
        self._index = NameIndex([])
        self._load_cache()

    # ----- queries ------------------------------------------------------------
    @property
    def ready(self) -> bool:
        return bool(self._prices)

    def get(self, name: str) -> Price | None:
        """Exact name only (item checks must not confuse 'Level 19' with 'Level 18')."""
        return self._prices.get(name)

    def find(self, text: str, limit: int = 4) -> list[Price]:
        return [self._prices[n] for n in self._index.find(text, limit=limit) if n in self._prices]

    def top(self, n: int = 12, max_divine: float = 100.0) -> list[Price]:
        """Valuable currency-like drops (for 'what is worth picking up/selling?').

        Exchange items only (uniques have their own names to ask about), and nothing
        above `max_divine`: nobody needs to be told a Mirror is worth keeping.
        """
        pool = [
            p for p in self._prices.values()
            if p.category not in ITEM_TYPES and p.divine <= max_divine
        ]
        return sorted(pool, key=lambda p: -p.divine)[:n]

    def fmt(self, p: Price) -> str:
        name = f"{p.name} ({p.base})" if p.base and p.base != p.name else p.name
        value = self.format_value(p.divine)
        note = " (poucos anúncios, preço incerto)" if 0 < p.listings < 5 else ""
        return f"{name} [{p.category}]: {value}{note}"

    def format_value(self, divine: float) -> str:
        if divine >= 1:
            return f"~{divine:.1f} divine"
        ex = divine * self.exalted_per_divine
        if ex >= 0.95:
            return f"~{ex:.0f} exalted"
        if ex >= 0.1:
            return f"~{ex:.1f} exalted"
        return "menos de 0.1 exalted (quase nada)"

    def context(self, text: str, query: str | None = None) -> str | None:
        """Price lines for items named in `text`/`query`; the top list for a vague price question."""
        if not self.ready:
            return None
        hits = self.find(text) + (self.find(query) if query else [])
        lines = list(dict.fromkeys(self.fmt(p) for p in hits))
        if not lines and wants_price(text):
            lines = ["Drops de troca que mais valem agora (até 100 divine): "
                     + "; ".join(self.fmt(p) for p in self.top())]
        if not lines:
            return None
        age_min = max(0, int((self._clock() - self.updated) / 60))
        head = (
            f"poe.ninja, liga {self.league or '?'}, atualizado há {age_min} min; "
            f"1 divine = {self.exalted_per_divine:.0f} exalted"
        )
        return head + "\n" + "\n".join(lines)

    # ----- refresh ------------------------------------------------------------
    def due(self) -> bool:
        return self._clock() - self.updated >= REFRESH_S

    async def refresh(self, session: aiohttp.ClientSession | None = None) -> bool:
        """Fetch every category (conditional requests). True if prices are usable."""
        own = session is None
        if own:
            session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=20),
                headers={"User-Agent": self.user_agent},
            )
        try:
            if not self.league:
                leagues = await self._get_json(session, f"{API}/leagues", {})
                if isinstance(leagues, list) and leagues and isinstance(leagues[0], dict):
                    self.league = str(leagues[0].get("id") or "")
                if not self.league:
                    log.warning("poe.ninja: no current league; prices off")
                    return self.ready
            ok = 0
            for kind, types in (("exchange", EXCHANGE_TYPES), ("stash", ITEM_TYPES)):
                for t in types:
                    path = "exchange/current/overview" if kind == "exchange" else "stash/current/item/overview"
                    body = await self._get_json(
                        session, f"{API}/{path}", {"league": self.league, "type": t}
                    )
                    if body is _CACHED and f"{kind}:{t}" in self._bodies:
                        ok += 1  # unchanged since the last refresh
                    elif isinstance(body, dict):
                        self._bodies[f"{kind}:{t}"] = _slim(body)
                        ok += 1
                    await asyncio.sleep(REQUEST_GAP_S)
            if ok:
                self._rebuild()
                self.updated = self._clock()
                self._save_cache()
                log.info("poe.ninja prices: %d items, league %s", len(self._prices), self.league)
            else:
                log.warning("poe.ninja prices: refresh failed; keeping the old ones")
        except Exception as exc:  # never crash the bot over prices
            log.warning("poe.ninja prices failed: %s", type(exc).__name__)
        finally:
            if own:
                await session.close()
        return self.ready

    async def _get_json(self, session: aiohttp.ClientSession, url: str, params: dict) -> object:
        key = url + "?" + "&".join(f"{k}={v}" for k, v in sorted(params.items()))
        headers = {"If-None-Match": self._etags[key]} if key in self._etags else {}
        try:
            async with session.get(url, params=params, headers=headers) as resp:
                if resp.status == 304:
                    return _CACHED
                if resp.status != 200:
                    log.info("poe.ninja %s -> HTTP %s", params.get("type", "leagues"), resp.status)
                    return None
                etag = resp.headers.get("ETag")
                if etag:
                    self._etags[key] = etag
                return await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            log.info("poe.ninja %s failed: %s", params.get("type", "leagues"), type(exc).__name__)
            return None

    def _rebuild(self) -> None:
        prices: dict[str, Price] = {}
        for key, body in self._bodies.items():
            kind, category = key.split(":", 1)
            if not isinstance(body, dict):
                continue
            rate = (body.get("core") or {}).get("rates", {}).get("exalted")
            if isinstance(rate, (int, float)) and rate > 0:
                self.exalted_per_divine = float(rate)
            if kind == "exchange":
                names = {
                    i.get("id"): i.get("name")
                    for i in body.get("items") or []
                    if isinstance(i, dict)
                }
                for line in body.get("lines") or []:
                    name = names.get(line.get("id"))
                    value = line.get("primaryValue")
                    if name and isinstance(value, (int, float)):
                        prices.setdefault(name, Price(name, category, float(value)))
            else:
                for line in body.get("lines") or []:
                    name, value = line.get("name"), line.get("primaryValue")
                    if not name or not isinstance(value, (int, float)) or line.get("corrupted"):
                        continue
                    p = Price(name, category, float(value), int(line.get("listingCount") or 0),
                              str(line.get("baseType") or ""))
                    old = prices.get(name)
                    # Several bases/variants: keep the one with the most listings.
                    if old is None or p.listings > old.listings:
                        prices[name] = p
        if prices:
            self._prices = prices
            self._index = NameIndex(list(prices), aliases=_aliases(prices))

    # ----- cache ----------------------------------------------------------------
    def _save_cache(self) -> None:
        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "league": self.league,
                "updated": self.updated,
                "exalted_per_divine": self.exalted_per_divine,
                "prices": [asdict(p) for p in self._prices.values()],
            }
            self._cache_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        except OSError as exc:
            log.info("could not save the price cache: %s", type(exc).__name__)

    def _load_cache(self) -> None:
        try:
            data = json.loads(self._cache_path.read_text(encoding="utf-8"))
            prices = {p["name"]: Price(**p) for p in data.get("prices", [])}
        except (OSError, ValueError, TypeError, KeyError):
            return
        if not prices or (self.league and data.get("league") != self.league):
            return
        self.league = self.league or str(data.get("league") or "")
        self.updated = float(data.get("updated") or 0.0)
        self.exalted_per_divine = float(data.get("exalted_per_divine") or 0.0)
        self._prices = prices
        self._index = NameIndex(list(prices), aliases=_aliases(prices))


def _aliases(prices: dict[str, Price]) -> dict[str, str]:
    """Short names players use: 'divine' = Divine Orb, 'alchemy' = Orb of Alchemy."""
    out: dict[str, str] = {}
    for name in prices:
        if name.endswith(" Orb"):
            short = name[: -len(" Orb")]
        elif name.startswith("Orb of "):
            short = name[len("Orb of "):]
        else:
            continue
        out[short] = name
        if short.endswith("ed"):  # 'exalt' for Exalted Orb
            out[short[:-2]] = name
    return out


_CACHED = object()  # a 304: this category didn't change
_LINE_KEYS = ("id", "name", "baseType", "primaryValue", "listingCount", "corrupted")


def _slim(body: dict) -> dict:
    """Keep only what pricing needs (the raw unique lists are ~1 MB of mods and icons)."""
    core = body.get("core") if isinstance(body.get("core"), dict) else {}
    return {
        "core": {"rates": core.get("rates") or {}},
        "items": [
            {"id": i.get("id"), "name": i.get("name")}
            for i in body.get("items") or []
            if isinstance(i, dict)
        ],
        "lines": [
            {k: line.get(k) for k in _LINE_KEYS}
            for line in body.get("lines") or []
            if isinstance(line, dict)
        ],
    }
