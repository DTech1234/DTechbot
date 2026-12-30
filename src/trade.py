"""Price checks on the official PoE2 trade site (pathofexile.com/trade2), one per Ctrl+C.

This is what price-check overlays (Exiled Exchange 2, exile-advisor) do: one search plus
one fetch per item the player asks about, never polling. The site sends its rate limits
in X-Rate-Limit-* headers; we follow them, back off on 429, and give up instead of
waiting long. Searches need no login. Never raises.

Stat names come from /api/trade2/data/stats (cached in data/poe2/, refreshed weekly).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

import aiohttp

from src.knowledge import DEFAULT_DIR
from src.poe2item import Item, Mod

log = logging.getLogger(__name__)

SITE = "https://www.pathofexile.com/api/trade2"
SITE_PT = "https://br.pathofexile.com/api/trade2"  # same stat ids, Portuguese texts
# Portuguese names of bases, uniques, currency and gems (Exiled Exchange 2, MIT)
EE2_ITEMS_PT = (
    "https://raw.githubusercontent.com/Kvan7/Exiled-Exchange-2/master/"
    "renderer/public/data/pt/items.ndjson"
)
DATA_MAX_AGE_S = 7 * 24 * 3600
MAX_WAIT_S = 60.0  # checks queue up for the rate limit; one that would wait longer is skipped
LOOSE_MAX_WAIT_S = 6.0  # the optional second search isn't worth holding the queue
FETCH_N = 10
# "securable" = Instant Buyout (sold through Ange's tabs): nearly the whole market. "online"
# is only the few in-person sellers, whose prices are wishes (2 of 399 listings, 162 vs 1 ex).
CACHE_S = 900.0  # the same item copied again: reuse the answer instead of searching
LISTING_STATUS = "securable"
FEW_LISTINGS = 5  # fewer similar items than this: asking prices, not a market
MIN_ROLL = 0.85  # search for items with at least 85% of each roll

# Item Class (clipboard) -> trade category
CATEGORIES = {
    "Helmets": "armour.helmet", "Body Armours": "armour.chest", "Gloves": "armour.gloves",
    "Boots": "armour.boots", "Quivers": "armour.quiver", "Shields": "armour.shield",
    "Foci": "armour.focus", "Bucklers": "armour.buckler",
    "Amulets": "accessory.amulet", "Rings": "accessory.ring", "Belts": "accessory.belt",
    "Claws": "weapon.claw", "Daggers": "weapon.dagger", "One Hand Swords": "weapon.onesword",
    "One Hand Axes": "weapon.oneaxe", "One Hand Maces": "weapon.onemace", "Spears": "weapon.spear",
    "Flails": "weapon.flail", "Two Hand Swords": "weapon.twosword", "Two Hand Axes": "weapon.twoaxe",
    "Two Hand Maces": "weapon.twomace", "Quarterstaves": "weapon.warstaff",
    "Talismans": "weapon.talisman", "Bows": "weapon.bow", "Crossbows": "weapon.crossbow",
    "Wands": "weapon.wand", "Sceptres": "weapon.sceptre", "Staves": "weapon.staff",
    "Jewels": "jewel", "Life Flasks": "flask.life", "Mana Flasks": "flask.mana",
    "Charms": "flask.charm", "Waystones": "map.waystone", "Tablet": "map.tablet",
    "Tablets": "map.tablet", "Relics": "sanctum.relic",
}
# Which mods go in a search: runes/enchants are player-added, implicits come with the base.
SEARCH_KINDS = ("explicit", "crafted", "desecrated", "fractured")
_SPACE_RE = re.compile(r"\s+")
# Mods no buyer pays for: left out of searches so they don't hide similar items.
IGNORED_RE = re.compile(
    r"Light Radius|Attribute Requirements|Stun Threshold|"
    r"Physical Thorns damage|Life per enemy killed|Mana per enemy killed|"
    r"reduced (?:Chill|Shock|Ignite) duration",
    re.IGNORECASE,
)
# Discrete small-integer mods whose exact value drives 5x-20x price jumps
# (+4 Minion Skills must NEVER be searched as +3; Has 2/3 Charm Slots never as 1).
EXACT_INT_RE = re.compile(r"Level of all|Charm Slot", re.IGNORECASE)
# Implicits that define the item's market value (belts' charm slots, Solar Amulet spirit).
KEY_IMPLICIT_RE = re.compile(r"Charm Slot|to Spirit", re.IGNORECASE)
# Single-element/chaos resistance rolls <= 10% (e.g. T8 "+6% Lightning Res") are filler:
# keeping them in the search matches +35% Res endgame items instead of comparable trash.
SINGLE_RES_RE = re.compile(r"to (?:Fire|Cold|Lightning|Chaos) Resistance$", re.IGNORECASE)
TINY_RES_MAX = 10.0
# Bases whose implicit/granted skill itself drives price (keep exact type in query).
VALUED_BASES = frozenset({"Rattling Sceptre", "Solar Amulet"})
# Attack weapons whose price is driven primarily by total DPS (avoid comparing 90 DPS vs 400 DPS).
ATTACK_WEAPONS = frozenset({
    "weapon.claw", "weapon.dagger", "weapon.onesword", "weapon.oneaxe", "weapon.onemace",
    "weapon.spear", "weapon.flail", "weapon.twosword", "weapon.twoaxe", "weapon.twomace",
    "weapon.warstaff", "weapon.talisman", "weapon.bow", "weapon.crossbow",
})


def norm_stat(text: str) -> str:
    """Compare clipboard templates with trade stat texts: '+#% to X' == '#% to X'."""
    t = text.lower().replace("+#", "#").replace("−", "-")
    return _SPACE_RE.sub(" ", t).strip()


@dataclass(frozen=True, slots=True)
class Listing:
    amount: float
    currency: str  # full name, e.g. "Exalted Orb"


@dataclass(frozen=True, slots=True)
class TradeResult:
    total: int  # how many matching items are listed
    listings: list[Listing]  # cheapest first
    matched: int  # mods used in the search
    relaxed: bool = False  # the strict search found too little; this one is looser

    @property
    def few(self) -> bool:
        return self.total < FEW_LISTINGS


class RateGate:
    """Follows the trade site's own rules, e.g. 'X-Rate-Limit-Ip: 5:10:60,15:60:300'."""

    def __init__(self, default: str, clock=time.monotonic) -> None:
        self._clock = clock
        self._rules = _parse_rules(default)
        self._hits: list[float] = []
        self._site: dict[float, tuple[int, float]] = {}  # window -> (hits the site counted, when)
        self.blocked_until = 0.0

    def wait_s(self) -> float:
        now = self._clock()
        wait = max(0.0, self.blocked_until - now)
        for hits, period in self._rules:
            recent = [t for t in self._hits if now - t < period]
            if len(recent) >= max(1, hits - 1):  # keep one hit of headroom
                wait = max(wait, period - (now - recent[0]) + 0.1)
                continue
            used, at = self._site.get(period, (0, now))
            spare = hits - used - sum(1 for t in self._hits if t > at)
            if spare > 1 or now - at >= period:
                continue
            # Someone else on this IP used it up; we don't know when those hits expire.
            pause = min(60.0, 2 * period / hits) if spare == 1 else (period if period <= 600 else period / 10)
            wait = max(wait, pause - (now - at))
        return wait

    def record(self, headers: "aiohttp.typedefs.LooseHeaders | dict") -> None:
        now = self._clock()
        self._hits.append(now)
        longest = max((p for _, p in self._rules), default=60)
        self._hits = [t for t in self._hits if now - t < longest]
        rules = headers.get("X-Rate-Limit-Ip") if headers else None
        if rules:
            parsed = _parse_rules(rules)
            if parsed:
                self._rules = parsed

    def sync(self, state: str | None) -> None:
        """Note the site's own count ('X-Rate-Limit-Ip-State: 1:10:0,28:300:0,184:21600:0'):
        other programs on this PC use the same limits. Each window is counted apart: 184
        searches in 6 hours say nothing about the last 10 seconds."""
        now = self._clock()
        for used, period in _parse_rules(state or ""):
            self._site[period] = (used, now)

    def block(self, seconds: float) -> None:
        self.blocked_until = max(self.blocked_until, self._clock() + seconds)

    def dump(self) -> dict:
        """State as ages in seconds, so it can be saved and survive a restart."""
        now = self._clock()
        return {
            "blocked_s": max(0.0, self.blocked_until - now),
            "ages": [now - t for t in self._hits],
            "site": [[period, used, now - at] for period, (used, at) in self._site.items()],
        }

    def restore(self, state: dict, elapsed_s: float) -> None:
        now = self._clock()
        if state.get("blocked_s", 0) > elapsed_s:
            self.block(state["blocked_s"] - elapsed_s)
        self._hits = sorted(now - a - elapsed_s for a in state.get("ages", []))
        self._site = {p: (used, now - age - elapsed_s) for p, used, age in state.get("site", [])}


def _parse_rules(spec: str) -> list[tuple[int, float]]:
    out = []
    for part in (spec or "").split(","):
        bits = part.strip().split(":")
        if len(bits) >= 2:
            try:
                out.append((int(bits[0]), float(bits[1])))
            except ValueError:
                continue
    return out


class TradeClient:
    def __init__(
        self,
        league: str = "",
        contact: str = "",
        *,
        data_dir: Path = DEFAULT_DIR,
        clock=time.time,
    ) -> None:
        who = f"; contact: {contact}" if contact else ""
        self.user_agent = f"DTechBot/0.1 (personal PoE2 price check{who})"
        self.league = league
        self._dir = data_dir
        self._clock = clock
        self._session: aiohttp.ClientSession | None = None
        self._search_gate = RateGate("5:10:60,15:60:300,30:300:1800")
        self._fetch_gate = RateGate("12:4:10,16:12:300,50:300:300")
        self._cache: dict[str, tuple[float, TradeResult]] = {}  # query -> (when, result)
        self._limits_file = data_dir / "trade_limits_v2.json"  # v1 held wrong counts
        self._load_limits()
        self._stats: dict[str, dict[str, str]] = {}  # kind -> normalized text -> stat id
        self._currency: dict[str, str] = {}  # trade id ('exalted') -> name ('Exalted Orb')
        self._pt: object = None  # PtTranslator once loaded (Portuguese game client)

    # ----- rate limits across restarts ------------------------------------------
    def _load_limits(self) -> None:
        try:
            data = json.loads(self._limits_file.read_text(encoding="utf-8"))
            elapsed = max(0.0, self._clock() - float(data["saved"]))
            self._search_gate.restore(data["search"], elapsed)
            self._fetch_gate.restore(data["fetch"], elapsed)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass  # no file yet, or unreadable: start fresh

    def _save_limits(self) -> None:
        try:
            self._limits_file.write_text(json.dumps({
                "saved": self._clock(),
                "search": self._search_gate.dump(), "fetch": self._fetch_gate.dump(),
            }), encoding="utf-8")
        except OSError:
            pass

    def wait_s(self) -> float:
        """Seconds until the trade site accepts another price check."""
        return max(self._search_gate.wait_s(), self._fetch_gate.wait_s())

    # ----- public ---------------------------------------------------------------
    async def price(self, item: Item) -> TradeResult | None:
        """Cheapest listings like `item`, or None (no data, rate limited, network...)."""
        try:
            if not await self._ensure_data():
                return None
            query, matched = self._query(item, strict=True)
            if query is None:
                return None
            key = json.dumps(query, sort_keys=True)
            cached = self._cache.get(key)
            if cached is not None and self._clock() - cached[0] < CACHE_S:
                return cached[1]
            result = await self._search_similar(item, query, matched)
            if result is not None:
                self._cache = {k: v for k, v in self._cache.items() if self._clock() - v[0] < CACHE_S}
                self._cache[key] = (self._clock(), result)
            return result
        except Exception as exc:  # never crash the bot over a price check
            log.warning("trade price check failed: %s", type(exc).__name__)
            return None

    async def _search_similar(self, item: Item, query: dict, matched: int) -> TradeResult | None:
        """The strict search, then a looser one when it finds too few."""
        result = await self._run(query, matched)
        if result is not None and result.total < FEW_LISTINGS and matched >= 3 and item.rarity != "Unique":
            loose, matched2 = self._query(item, strict=False)
            if loose is not None:
                # with nothing found yet, the second search is the only answer: wait for it
                busy = self.wait_s() > (LOOSE_MAX_WAIT_S if result.total else MAX_WAIT_S)
                second = None if busy else await self._run(loose, matched2)
                if second is None and result.total == 0:
                    return None  # the looser search didn't run: not "nothing similar"
                if second is not None and second.total > result.total:
                    return TradeResult(second.total, second.listings, matched2, relaxed=True)
        return result

    def stat_id(self, mod: Mod) -> str | None:
        """Trade stat id for a clipboard mod ('explicit.stat_3299347043'), or None."""
        found = self._lookup(mod)
        return found[0] if found else None

    async def portuguese(self):
        """A PtTranslator for the Portuguese game client, or None if its data can't be had."""
        if self._pt is not None:
            return self._pt
        from src.poe2pt import PtTranslator

        en = await self._data_file("stats")
        pt = await self._data_file("trade_stats_pt.json", url=f"{SITE_PT}/data/stats")
        names = await self._data_file("items_pt.ndjson", url=EE2_ITEMS_PT, raw=True)
        if not (isinstance(en, dict) and isinstance(pt, dict) and isinstance(names, str)):
            log.warning("Portuguese item data unavailable: can't read this Ctrl+C now")
            return None
        tr = PtTranslator(pt, en, names.splitlines())
        if tr.ready:
            self._pt = tr
            return tr
        return None

    def _lookup(self, mod: Mod, local: bool = False) -> tuple[str, bool] | None:
        """(stat id, inverted). Inverted: '10% reduced X' is listed as 'increased X' (negative).

        ``local``: armour and weapons list their own defences/damage as separate
        "(Local)" stats ("60% increased Evasion Rating" on a chest is local)."""
        # Buyers filter by explicit stats; fractured/desecrated/crafted rolls count there too.
        # Implicits (e.g. belt Charm Slots, Solar Amulet Spirit) live in the "implicit" group.
        if mod.kind == "implicit":
            groups = ("implicit",)
        elif mod.kind != "explicit":
            groups = ("explicit", mod.kind)
        else:
            groups = ("explicit",)
        key = norm_stat(mod.template)
        alt = key.replace(" reduced ", " increased ") if " reduced " in key else None
        candidates = [(key, False)]
        if "charm slots" in key:
            candidates.append((key.replace("charm slots", "charm slot"), False))
        if alt:
            candidates.append((alt, True))
        for g in groups:
            table = self._stats.get(g, {})
            for k, inverted in candidates:
                if local and f"{k} (local)" in table:
                    return table[f"{k} (local)"], inverted
                if k in table:
                    return table[k], inverted
        return None

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    # ----- query building -------------------------------------------------------
    def _query(self, item: Item, *, strict: bool) -> tuple[dict | None, int]:
        type_filters: dict = {}
        q: dict = {"status": {"option": LISTING_STATUS}}
        if item.rarity == "Unique":
            if not item.name or item.unidentified:
                return None, 0
            q["name"] = item.name
            if item.base and item.base != item.name:
                q["type"] = item.base
            type_filters["rarity"] = {"option": "unique"}
            matched = 1
        else:
            # The trade site sums a stat over all its mods (two '% increased Armour'
            # lines are one stat): add the rolls up the same way.
            rolls: dict[str, tuple[float | None, bool]] = {}
            local = CATEGORIES.get(item.item_class, "").startswith(("armour.", "weapon."))
            for mod in item.mods:
                is_key_implicit = mod.kind == "implicit" and bool(KEY_IMPLICIT_RE.search(mod.text))
                if (mod.kind not in SEARCH_KINDS and not is_key_implicit) or IGNORED_RE.search(mod.text):
                    continue
                found = self._lookup(mod, local)
                if found is None:
                    log.debug("no trade stat for: %s", mod.text)
                    continue
                sid, inverted = found
                v = None if inverted else _roll(mod)
                # Drop tiny single-element resistance filler (e.g. T8 "+6% Lightning Resistance")
                if v is not None and v <= TINY_RES_MAX and SINGLE_RES_RE.search(mod.text):
                    continue
                exact = bool(EXACT_INT_RE.search(mod.text))
                if sid in rolls:
                    old_v, old_exact = rolls[sid]
                    rolls[sid] = (None if old_v is None or v is None else old_v + v, old_exact or exact)
                else:
                    rolls[sid] = (v, exact)
            filters = []
            for sid, (v, exact) in rolls.items():
                f: dict = {"id": sid}
                if v is not None:
                    # Never multiply discrete +Levels / Charm Slots by 0.85 or 0.7.
                    min_v = float(int(v)) if exact else _floor(v * (MIN_ROLL if strict else 0.7))
                    f["value"] = {"min": min_v}
                filters.append(f)
            if not filters:
                return None, 0
            matched = len(filters)
            if strict:
                q["stats"] = [{"type": "and", "filters": filters}]
            else:  # most of the mods, not all
                need = max(min(2, matched), matched - max(1, matched // 3))
                q["stats"] = [{"type": "count", "value": {"min": need}, "filters": filters}]
            type_filters["rarity"] = {"option": "nonunique"}
            category = CATEGORIES.get(item.item_class)
            if category:
                type_filters["category"] = {"option": category}
            if item.base in VALUED_BASES or (not category and item.base):
                q["type"] = item.base
            if item.spirit > 0 and category == "weapon.sceptre":
                q.setdefault("filters", {})["equipment_filters"] = {
                    "filters": {"spirit": {"min": _floor(item.spirit * (MIN_ROLL if strict else 0.75))}}
                }
            elif item.dps > 0 and category in ATTACK_WEAPONS:
                q.setdefault("filters", {})["equipment_filters"] = {
                    "filters": {
                        "dps": {
                            "min": _floor(item.dps * (MIN_ROLL if strict else 0.7)),
                            "max": _floor(item.dps * (1.25 if strict else 1.4)),
                        }
                    }
                }
            elif category and category.startswith("armour."):
                # Cap defences so low-base/low-tier boots (208 AR / 57 ES) never match 500 AR / 150 ES gear.
                eq: dict = {}
                max_mult = 1.45 if strict else 1.6
                if item.armour > 0:
                    eq["ar"] = {"max": _floor(item.armour * max_mult)}
                if item.evasion > 0:
                    eq["ev"] = {"max": _floor(item.evasion * max_mult)}
                if item.energy_shield > 0:
                    eq["es"] = {"max": _floor(item.energy_shield * max_mult)}
                if eq:
                    q.setdefault("filters", {})["equipment_filters"] = {"filters": eq}
        q.setdefault("filters", {})["type_filters"] = {"filters": type_filters}
        return {"query": q, "sort": {"price": "asc"}}, matched

    # ----- http -------------------------------------------------------------------
    async def _run(self, query: dict, matched: int) -> TradeResult | None:
        league = self.league or "Standard"
        body = await self._request(
            "POST", f"{SITE}/search/poe2/{quote(league)}", self._search_gate, json_body=query
        )
        if not isinstance(body, dict):
            return None
        ids = [i for i in body.get("result") or [] if isinstance(i, str)][:FETCH_N]
        total = int(body.get("total") or 0)
        if not ids:
            return TradeResult(total, [], matched)
        fetched = await self._request(
            "GET", f"{SITE}/fetch/{','.join(ids)}", self._fetch_gate,
            params={"query": str(body.get("id") or "")},
        )
        if not isinstance(fetched, dict):
            return None  # listings exist but their prices didn't come: not "nothing similar"
        listings: list[Listing] = []
        for r in (fetched or {}).get("result") or [] if isinstance(fetched, dict) else []:
            price = ((r or {}).get("listing") or {}).get("price") or {}
            amount, cur = price.get("amount"), price.get("currency")
            if isinstance(amount, (int, float)) and amount > 0 and isinstance(cur, str):
                listings.append(Listing(float(amount), self._currency.get(cur, cur)))
        return TradeResult(total, listings, matched)

    async def search_id(self, query: dict, *, max_wait_s: float = 30.0) -> tuple[str, int] | None:
        """Run one search and return (search id, total listed), for a link to the site."""
        league = self.league or "Standard"
        body = await self._request(
            "POST", f"{SITE}/search/poe2/{quote(league)}", self._search_gate,
            json_body=query, max_wait_s=max_wait_s,
        )
        if not isinstance(body, dict) or not body.get("id"):
            return None
        return str(body["id"]), int(body.get("total") or 0)

    async def _request(self, method: str, url: str, gate: RateGate, *,
                       json_body: dict | None = None, params: dict | None = None,
                       max_wait_s: float = MAX_WAIT_S) -> object:
        wait = gate.wait_s()
        if wait > max_wait_s:
            log.info("trade site rate limit: skipping the price check (%.0fs to wait)", wait)
            return None
        if wait > 0:
            await asyncio.sleep(wait)
        session = self._get_session()
        try:
            async with session.request(method, url, json=json_body, params=params) as resp:
                gate.record(resp.headers)
                gate.sync(resp.headers.get("X-Rate-Limit-Ip-State"))
                if resp.status == 429:
                    retry = resp.headers.get("Retry-After") or "60"
                    gate.block(float(retry) if retry.isdigit() else 60.0)
                    log.warning("trade site said 429; pausing price checks for %ss", retry)
                self._save_limits()
                if resp.status == 429:
                    return None
                if resp.status != 200:
                    log.info("trade site %s -> HTTP %s", url.rsplit("/", 2)[-2], resp.status)
                    return None
                return await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            log.info("trade site request failed: %s", type(exc).__name__)
            return None

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=10),
                headers={"User-Agent": self.user_agent},
            )
        return self._session

    # ----- static data ------------------------------------------------------------
    async def _ensure_data(self) -> bool:
        if self._stats and self._currency:
            return True
        stats = await self._data_file("stats")
        static = await self._data_file("static")
        if isinstance(stats, dict):
            self._stats = build_stat_index(stats)
        if isinstance(static, dict):
            self._currency = build_currency_names(static)
        return bool(self._stats)

    async def _data_file(self, name: str, *, url: str = "", raw: bool = False) -> object:
        """Static data, cached in data/poe2/ for a week. ``raw``: text, not JSON."""
        filename = name if url else f"trade_{name}.json"
        path = self._dir / filename
        try:
            if self._clock() - path.stat().st_mtime < DATA_MAX_AGE_S:
                text = path.read_text(encoding="utf-8")
                return text if raw else json.loads(text)
        except (OSError, ValueError):
            pass
        session = self._get_session()
        try:
            async with session.get(url or f"{SITE}/data/{name}") as resp:
                if resp.status != 200:
                    log.info("trade data %s -> HTTP %s", filename, resp.status)
                    return None
                body = await resp.text() if raw else await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            log.info("trade data %s failed: %s", filename, type(exc).__name__)
            return None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body if raw else json.dumps(body, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
        return body


def build_stat_index(stats: dict) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for group in stats.get("result") or []:
        kind = str(group.get("id") or "")
        table = out.setdefault(kind, {})
        for e in group.get("entries") or []:
            text, sid = e.get("text"), e.get("id")
            if isinstance(text, str) and isinstance(sid, str):
                for line in text.split("\n"):  # multi-line stats: index each line
                    table.setdefault(norm_stat(line), sid)
    return out


def build_currency_names(static: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for group in static.get("result") or []:
        for e in group.get("entries") or []:
            if isinstance(e.get("id"), str) and e.get("text"):
                out[e["id"]] = str(e["text"])
    return out


def _roll(mod: Mod) -> float | None:
    """The number a trade filter compares: the roll, or the average of 'Adds X to Y'."""
    v = mod.values
    if len(v) == 1:
        return v[0]
    if len(v) == 2 and " to " in mod.text and mod.text.startswith("Adds"):
        return (v[0] + v[1]) / 2
    return None


def _floor(x: float) -> float:
    return float(int(x)) if x >= 1 else round(x, 2)


def estimate(values_ex: list[float], *, few: bool = False) -> tuple[float, float] | None:
    """(suggested price, cheapest) in exalted from cheapest-first listing prices.

    ``few``: too few similar items for a market price, so only the cheapest one counts.
    With enough listings, trim obvious low-ball price-fixer outliers (< 25% of the 4th cheapest)."""
    vals = sorted(v for v in values_ex if v > 0)
    if not vals:
        return None
    if few:
        return vals[0], vals[0]
    cheapest = vals[0]
    if len(vals) >= 6:
        ref = vals[3]
        clean = [v for v in vals if v >= ref * 0.25]
        if len(clean) >= 3:
            vals = clean
    head = vals[:3]  # asking prices above the cheapest real few rarely sell
    return statistics.median(head), cheapest
