"""A local loot filter that adds the streamer's build upgrades on top of their usual filter.

The streamer keeps their filter (e.g. NeverSink from FilterBlade, an online filter the
game caches in "OnlineFilters/<id>"). We write one file, "DTechBot.filter", next to it:
our rules first (the first matching Show wins), then a copy of that filter unchanged.
The streamer picks "DTechBot" once in the game's options; we rewrite it when their
build changes or the base filter updates. No other file in the game folder is touched.

What the rules look for, from the equipped gear in their Path of Building code:
- Spirit: "+N to Spirit" on body armour and amulets, "N% increased Spirit" on sceptres.
- "+N to Level of all Minion Skills" on helmets, amulets and sceptres (minion builds).
Only tiers that beat what the streamer wears are highlighted:
- magic items drop identified, so a matching affix name ("Queen's") is a strong
  highlight with sound;
- rares drop unidentified, so only bases with an item level that can roll the best
  tier get a quiet border (and white sceptres/amulets, to craft on).

Affix names, values and item levels: game data via RePoE (repoe-fork, poe2 export,
2026-12-28); the base filter of the owner (NeverSink 1.0.2) uses the same names.
"""
from __future__ import annotations

import configparser
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from src.pob import PobBuild

log = logging.getLogger(__name__)

FILTER_NAME = "DTechBot"


@dataclass(frozen=True, slots=True)
class Tier:
    name: str  # affix name, as HasExplicitMod wants it
    ilvl: int  # item level needed to roll it
    lo: int
    hi: int


# "+N to Spirit" prefix (IncreasedSpirit1-8): body armour all tiers, amulets up to 5.
FLAT_SPIRIT = (
    Tier("Lady's", 16, 30, 33), Tier("Baronness'", 25, 34, 37), Tier("Viscountess'", 33, 38, 42),
    Tier("Marchioness'", 46, 43, 46), Tier("Countess'", 54, 47, 50), Tier("Duchess'", 60, 51, 53),
    Tier("Princess'", 65, 54, 56), Tier("Queen's", 78, 57, 61),
)
# "N% increased Spirit" prefix on sceptres (LocalIncreasedSpiritPercent1-8).
SCEPTRE_SPIRIT = (
    Tier("Lord's", 1, 20, 26), Tier("Baron's", 8, 27, 32), Tier("Viscount's", 16, 33, 38),
    Tier("Marquess'", 33, 39, 44), Tier("Count's", 46, 45, 50), Tier("Duke's", 60, 51, 55),
    Tier("Prince's", 75, 56, 60), Tier("King's", 82, 61, 65),
)
# "+N to Level of all Minion Skills": suffix on helmets (up to 2) and amulets (up to 3),
# prefix on sceptres (up to 4).
MINION_SUFFIX = (Tier("of the Taskmaster", 5, 1, 1), Tier("of the Despot", 41, 2, 2), Tier("of the Overseer", 75, 3, 3))
MINION_SCEPTRE = (
    Tier("Taskmaster's", 2, 1, 1), Tier("Despot's", 25, 2, 2),
    Tier("Overseer's", 55, 3, 3), Tier("Slavedriver's", 78, 4, 4),
)

MAX_TIERS = 4  # highlight at most the best few tiers that beat the current item


@dataclass(frozen=True, slots=True)
class Want:
    klass: str  # filter Class
    what: str  # Portuguese, for the chat line
    tiers: tuple[Tier, ...]
    craft_white: bool = False  # also highlight white bases to craft on


def _clean(line: str) -> str:
    """PoB item line -> plain text with ranged values resolved ("{range:0.5}+(30-33) to [Spirit|Spirit]")."""
    m = re.search(r"\{range:([\d.]+)\}", line)
    r = float(m.group(1)) if m else 0.5
    text = re.sub(r"\{[^}]*\}", "", line)
    text = re.sub(r"\[(?:[^|\]]+\|)?([^\]]+)\]", r"\1", text)

    def pick(mm: re.Match[str]) -> str:
        a, b = float(mm.group(1)), float(mm.group(2))
        return str(round(a + (b - a) * r))

    return re.sub(r"\((-?[\d.]+)-(-?[\d.]+)\)", pick, text).strip()


_FLAT_RE = re.compile(r"^\+?(\d+) to Spirit$", re.I)
_PCT_RE = re.compile(r"^(\d+)% increased Spirit$", re.I)
_MINION_RE = re.compile(r"^\+?(\d+) to Level of all Minion Skills$", re.I)


@dataclass(slots=True)
class ItemStats:
    flat_spirit: int = 0
    pct_spirit: int = 0
    minion_levels: int = 0


def item_stats(text: str) -> ItemStats:
    st = ItemStats()
    for raw in text.splitlines():
        line = _clean(raw)
        if m := _FLAT_RE.match(line):
            st.flat_spirit += int(m.group(1))
        elif m := _PCT_RE.match(line):
            st.pct_spirit += int(m.group(1))
        elif m := _MINION_RE.match(line):
            st.minion_levels += int(m.group(1))
    return st


def _is_sceptre(text: str) -> bool:
    return any("Sceptre" in line for line in text.splitlines()[:4])


# Without gear in the PoB code: what a character around level 80 usually wears already,
# so only real upgrades light up (body 43-46 Spirit, amulet 34-37, sceptre 39-44%,
# +1 minion level on helmet and amulet, +2 on the sceptre).
BASELINE = {
    "body": ItemStats(flat_spirit=42), "amulet": ItemStats(flat_spirit=36, minion_levels=1),
    "helmet": ItemStats(minion_levels=1), "sceptre": ItemStats(pct_spirit=40, minion_levels=2),
}


def wants(build: PobBuild) -> list[Want]:
    """What to look for, given what the streamer wears now."""
    gear = build.gear
    if not gear:
        body, amulet, helmet, sceptre = (BASELINE[k] for k in ("body", "amulet", "helmet", "sceptre"))
        return _wants(build, body, amulet, helmet, sceptre)
    body = item_stats(gear.get("Body Armour", ""))
    amulet = item_stats(gear.get("Amulet", ""))
    helmet = item_stats(gear.get("Helmet", ""))
    weapons = [gear[s] for s in ("Weapon 1", "Weapon 2") if s in gear]
    sceptre = max((item_stats(w) for w in weapons if _is_sceptre(w)), key=lambda s: s.pct_spirit, default=ItemStats())
    return _wants(build, body, amulet, helmet, sceptre)


def _wants(build: PobBuild, body: ItemStats, amulet: ItemStats, helmet: ItemStats, sceptre: ItemStats) -> list[Want]:

    out = [
        Want("Body Armours", f"armadura >{body.flat_spirit} Spirit", _better(FLAT_SPIRIT, body.flat_spirit)),
        Want("Amulets", f"amuleto >{amulet.flat_spirit} Spirit", _better(FLAT_SPIRIT[:5], amulet.flat_spirit), True),
        Want("Sceptres", f"cetro >{sceptre.pct_spirit}% Spirit", _better(SCEPTRE_SPIRIT, sceptre.pct_spirit), True),
    ]
    if build.minions:
        out += [
            Want("Helmets", f"elmo >+{helmet.minion_levels} minion", _better(MINION_SUFFIX[:2], helmet.minion_levels)),
            Want("Amulets", f"amuleto >+{amulet.minion_levels} minion", _better(MINION_SUFFIX, amulet.minion_levels), True),
            Want("Sceptres", f"cetro >+{sceptre.minion_levels} minion", _better(MINION_SCEPTRE, sceptre.minion_levels), True),
        ]
    return [w for w in out if w.tiers]


def _better(tiers: tuple[Tier, ...], current: int) -> tuple[Tier, ...]:
    return tuple(t for t in tiers if t.hi > current)[-MAX_TIERS:]


def _q(names: list[str]) -> str:
    return " ".join(f'"{n}"' for n in names)


def rules(build: PobBuild) -> str:
    """Our block of filter rules (goes above the base filter)."""
    blocks: list[str] = [
        "#" + "=" * 78,
        f"# {FILTER_NAME}: upgrades for {build.short()}",
        "# Generated by DTechBot (github.com/DTech1234/DTechbot). Do not edit: it is rewritten.",
        "#" + "=" * 78,
        "",
    ]
    ws = wants(build)
    for w in ws:
        names = [t.name for t in w.tiers]
        blocks += [
            f"# {w.what}: magic, identified, with a better affix",
            "Show",
            "\tIdentified True",
            "\tCorrupted False",
            "\tMirrored False",
            "\tRarity Magic",
            f'\tClass == "{w.klass}"',
            f"\tHasExplicitMod >=1 {_q(names)}",
            "\tSetFontSize 45",
            "\tSetTextColor 255 255 255 255",
            "\tSetBorderColor 175 96 255 255",
            "\tSetBackgroundColor 60 20 110 255",
            "\tPlayAlertSound 2 300",
            "\tPlayEffect Purple",
            "\tMinimapIcon 0 Purple Star",
            "",
        ]
    # Unidentified rares (and white bases to craft) that can roll the best tier.
    best: dict[str, tuple[int, bool]] = {}
    for w in ws:
        ilvl = max(t.ilvl for t in w.tiers)
        prev = best.get(w.klass)
        best[w.klass] = (min(ilvl, prev[0]) if prev else ilvl, w.craft_white or (prev[1] if prev else False))
    for klass, (ilvl, white) in best.items():
        for rarity, ident in (("Rare", ["\tIdentified False"]), ("Normal", [])):
            if rarity == "Normal" and not white:
                continue
            blocks += [
                f"# {rarity} {klass} that can roll the best upgrade (item level {ilvl}+)",
                "Show",
                *ident,
                "\tCorrupted False",
                "\tMirrored False",
                f"\tRarity {rarity}",
                f'\tClass == "{klass}"',
                f"\tItemLevel >= {ilvl}",
                "\tSetBorderColor 175 96 255 255",
                "\tSetFontSize 40",
                "\tMinimapIcon 2 Purple Circle",
                "",
            ]
    return "\n".join(blocks)


def summary(build: PobBuild) -> str:
    ws = wants(build)
    if not ws:
        return "Seu equipamento já tem os melhores tiers de Spirit e minion que dá pra destacar."
    guess = "" if build.gear else " (sem itens no código do PoB: usei o equipamento típico do nível 80)"
    return (
        f"Destaco{guess}: " + ", ".join(w.what for w in ws)
        + ". Mágico com o afixo certo = estrela roxa e som; raro e branco que podem rolar o melhor tier = borda roxa."
    )


# ----- the game folder ---------------------------------------------------------------------


def game_dir() -> Path:
    return Path.home() / "Documents" / "My Games" / "Path of Exile 2"


def _filter_meta(text: str) -> str:
    m = re.search(r"^#name:(.+)$", text[:2000], re.M)
    return m.group(1).strip() if m else ""


class LootFilter:
    """Writes <game dir>/DTechBot.filter = our rules + the streamer's base filter."""

    def __init__(self, folder: Path | None = None, state: Path | None = None) -> None:
        self.folder = folder if folder is not None else game_dir()
        self._state = state  # remembers the base filter once ours is selected in game
        self._base_mtime = 0.0
        self.base_name = ""

    @property
    def path(self) -> Path:
        return self.folder / f"{FILTER_NAME}.filter"

    def base_path(self) -> Path | None:
        """The filter the streamer uses (from the game's config), never ours."""
        chosen = self._config_filter()
        if chosen and chosen.removesuffix(".filter") != FILTER_NAME:
            for cand in (self.folder / "OnlineFilters" / chosen, self.folder / chosen, self.folder / f"{chosen}.filter"):
                if cand.is_file():
                    self._remember(cand)
                    return cand
        remembered = self._remembered()
        if remembered is not None and remembered.is_file():
            return remembered
        try:
            online = sorted((self.folder / "OnlineFilters").iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            online = []
        return next((p for p in online if p.is_file()), None)

    def _config_filter(self) -> str:
        cfg = self.folder / "poe2_production_Config.ini"
        try:
            text = cfg.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        m = re.search(r"^item_filter=(.*)$", text, re.M)
        return m.group(1).strip() if m else ""

    def _remembered(self) -> Path | None:
        if self._state is None:
            return None
        try:
            return Path(self._state.read_text(encoding="utf-8").strip())
        except OSError:
            return None

    def _remember(self, path: Path) -> None:
        if self._state is None:
            return
        try:
            self._state.parent.mkdir(parents=True, exist_ok=True)
            self._state.write_text(str(path), encoding="utf-8")
        except OSError:
            pass

    def write(self, build: PobBuild) -> str | None:
        """Rewrite our filter; chat lines ("\n"-separated), or None if the game folder isn't there."""
        if not self.folder.is_dir():
            log.info("PoE2 folder not found (%s): loot filter not written", self.folder)
            return None
        base = self.base_path()
        base_text = ""
        if base is not None:
            try:
                base_text = base.read_text(encoding="utf-8", errors="replace")
                self._base_mtime = base.stat().st_mtime
            except OSError as exc:
                log.warning("could not read the base loot filter: %s", type(exc).__name__)
        self.base_name = _filter_meta(base_text) or (base.name if base else "")
        body = rules(build) + "\n\n" + base_text
        tmp = self.path.with_suffix(".filter.tmp")
        try:
            tmp.write_text(body, encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:
            log.warning("could not write %s: %s", self.path.name, exc)
            return None
        log.info("wrote %s (base: %s)", self.path.name, self.base_name or "none")
        on = f" em cima do seu {self.base_name}" if self.base_name else ""
        return (
            f"Filtro {FILTER_NAME} atualizado{on}. No jogo: Opções → Jogo → Filtro de itens → "
            f"{FILTER_NAME} (se já estiver nele, recarrega).\n{summary(build)}"
        )

    def base_changed(self) -> bool:
        base = self.base_path()
        try:
            return base is not None and base.stat().st_mtime > self._base_mtime + 1
        except OSError:
            return False


_FILTER_RE = re.compile(r"\bfiltro\b")
_DO_RE = re.compile(r"\b(?:atualiza\w*|refaz\w*|refa[cz]\w*|gera\w*|cria\w*|faz|faca|monta\w*|muda\w*)\b")


def filter_intent(norm_text: str) -> bool:
    """'dtechbot, atualiza o filtro' (text already lowercased without accents)."""
    return bool(_FILTER_RE.search(norm_text) and _DO_RE.search(norm_text))
