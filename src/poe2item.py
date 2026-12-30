"""Parse the text Path of Exile 2 puts on the clipboard (Ctrl+C / Ctrl+Alt+C over an item).

English client; a Portuguese copy is first turned into English by src/poe2pt.py.
Pure functions, no I/O. The format (sections split by "--------"):

    Item Class: Rings
    Rarity: Rare
    Rune Loop            <- name (rare/unique)
    Prismatic Ring       <- base
    --------
    Requires: Level 45
    --------
    Item Level: 79
    --------
    +8% to all Elemental Resistances (implicit)
    --------
    +143 to Evasion Rating
    ...

Advanced copies add "{ Prefix Modifier "Vaporous" (Tier: 3) — Defences }" headers and
roll ranges ("+143(124-151)"), which are read too.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

SEP = "--------"
MOD_KINDS = ("implicit", "rune", "enchant", "crafted", "desecrated", "fractured")
_SUFFIX_RE = re.compile(r"\s+\((" + "|".join(MOD_KINDS) + r")\)\s*$")
_RANGE_RE = re.compile(r"(?<=\d)\((-?[\d.]+)-(-?[\d.]+)\)")
_NUM_RE = re.compile(r"\d+(?:\.\d+)?")
_HEADER_RE = re.compile(r"^\{\s*(.*?)\s*\}$")
_TIER_RE = re.compile(r"\(Tier:\s*(\d+)\)")
_PROPERTY_RE = re.compile(r"^[A-Z][A-Za-z' ]{1,40}:\s")
_INT_RE = re.compile(r"-?\d[\d,]*")
# Lines that are item flags or help text, never mods.
_FLAG_LINES = {"Corrupted", "Unidentified", "Fractured Item", "Mirrored", "Sanctified", "Unmodifiable"}
_HELP_PREFIXES = (
    "Right Click", "Place into", "Can be", "Shift click", "Use on", "Travel to",
    "Creates a", "Ctrl+", "Bring to", "Reforge", "Sacrifice",
)


@dataclass(frozen=True, slots=True)
class Mod:
    text: str  # as written, ranges and "(implicit)"-style tags removed
    kind: str = "explicit"  # explicit | implicit | rune | enchant | crafted | desecrated | fractured
    tier: int = 0  # only from advanced copies (Ctrl+Alt+C); 0 = unknown
    side: str = field(default="", compare=False)  # "prefix" | "suffix", only from advanced copies
    affix: int = field(default=0, compare=False)  # header it was under (a hybrid has 2 lines); 0 = unknown

    @property
    def template(self) -> str:
        """'+85 to maximum Life' -> '+# to maximum Life' (how the trade site names stats)."""
        return _NUM_RE.sub("#", self.text)

    @property
    def values(self) -> list[float]:
        return [float(n) for n in _NUM_RE.findall(self.text)]


@dataclass(slots=True)
class Item:
    item_class: str = ""
    rarity: str = ""  # Normal | Magic | Rare | Unique | Currency | Gem | ...
    name: str = ""
    base: str = ""
    item_level: int = 0
    quality: int = 0
    sockets: int = 0
    stack: int = 1
    corrupted: bool = False
    unidentified: bool = False
    mods: list[Mod] = field(default_factory=list)
    req_level: int = 0  # "Requires: Level 45"
    spirit: int = 0  # "Spirit: 100" property (sceptres)
    armour: int = 0  # "Armour: 208" property (armour)
    evasion: int = 0  # "Evasion Rating: 300" property (armour)
    energy_shield: int = 0  # "Energy Shield: 289" property (armour)
    dps: float = 0.0  # total weapon DPS (computed from Damage lines * Attacks per Second)

    @property
    def explicit(self) -> list[Mod]:
        return [m for m in self.mods if m.kind not in ("implicit", "rune", "enchant")]

    def short(self) -> str:
        """One-line description for logs and prompts."""
        parts = [self.rarity or "?", self.name]
        if self.base and self.base != self.name:
            parts.append(f"({self.base})")
        if self.item_level:
            parts.append(f"ilvl {self.item_level}")
        if self.stack > 1:
            parts.append(f"x{self.stack}")
        if self.corrupted:
            parts.append("corrompido")
        return " ".join(p for p in parts if p)


def looks_like_item(text: str) -> bool:
    """Cheap check before parsing: PoE2 item copies start with 'Item Class:' or 'Rarity:'
    (Portuguese client: 'Classe do Item:' / 'Raridade:')."""
    head = (text or "").lstrip()[:200]
    if head.startswith(("Classe do Item:", "Raridade:")):
        return "Raridade:" in head
    return (head.startswith("Item Class:") or head.startswith("Rarity:")) and "Rarity:" in head


def parse_item(text: str) -> Item | None:
    if not looks_like_item(text):
        return None
    sections = [
        [ln.strip() for ln in block.strip().splitlines() if ln.strip()]
        for block in text.replace("\r\n", "\n").split(SEP)
    ]
    sections = [s for s in sections if s]
    if not sections:
        return None
    item = Item()
    head = sections[0]
    names: list[str] = []
    for line in head:
        if line.startswith("Item Class:"):
            item.item_class = line.split(":", 1)[1].strip()
        elif line.startswith("Rarity:"):
            item.rarity = line.split(":", 1)[1].strip()
        else:
            names.append(line)
    if not item.rarity or not names:
        return None
    item.name = names[0]
    item.base = names[1] if len(names) > 1 else names[0]

    after_ilvl = False
    dmg_sum = 0.0
    aps = 0.0
    for sec in sections[1:]:
        props, sec_dmg, sec_aps = _read_properties_with_weapon(item, sec)
        dmg_sum += sec_dmg
        if sec_aps > 0:
            aps = sec_aps
        if any(ln.startswith("Item Level:") for ln in sec):
            after_ilvl = True
            continue
        if props:
            continue
        mods = _read_mods(sec, after_ilvl, item.rarity)
        item.mods.extend(mods)
    if dmg_sum > 0 and aps > 0:
        item.dps = round(dmg_sum * aps, 1)
    return item


_DMG_RANGE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)")
_DMG_PREFIXES = (
    "Physical Damage:", "Elemental Damage:", "Fire Damage:",
    "Cold Damage:", "Lightning Damage:", "Chaos Damage:",
)


def _dmg_avg(line: str) -> float:
    return sum((float(a) + float(b)) / 2.0 for a, b in _DMG_RANGE_RE.findall(line))


def _read_properties_with_weapon(item: Item, sec: list[str]) -> tuple[bool, float, float]:
    """Fill item fields from property/flag lines and extract weapon damage & APS."""
    only_props = _read_properties(item, sec)
    dmg = 0.0
    aps = 0.0
    for line in sec:
        if line.startswith(_DMG_PREFIXES):
            dmg += _dmg_avg(line)
        elif line.startswith("Attacks per Second:"):
            m = _NUM_RE.search(line)
            if m:
                aps = float(m.group(0))
    return only_props, dmg, aps


def _read_properties(item: Item, sec: list[str]) -> bool:
    """Fill item fields from property/flag lines. True if the section held only those."""
    only_props = True
    for line in sec:
        if line in _FLAG_LINES or line.startswith("Unidentified"):
            item.corrupted |= line == "Corrupted"
            item.unidentified |= line.startswith("Unidentified")
            continue
        if line.startswith("Item Level:"):
            item.item_level = _first_int(line)
        elif line.startswith("Quality:"):
            item.quality = _first_int(line)
        elif line.startswith("Sockets:"):
            item.sockets = len(line.split(":", 1)[1].split())
        elif line.startswith("Stack Size:"):
            item.stack = max(1, _first_int(line))
        elif line.startswith("Requires:"):
            m = re.search(r"(?:Level|Nível)\s*(\d+)", line)
            item.req_level = int(m.group(1)) if m else item.req_level
        elif line.startswith("Spirit:"):
            item.spirit = _first_int(line)
        elif line.startswith("Armour:"):
            item.armour = _first_int(line)
        elif line.startswith("Evasion Rating:"):
            item.evasion = _first_int(line)
        elif line.startswith("Energy Shield:"):
            item.energy_shield = _first_int(line)
        elif _PROPERTY_RE.match(line) and not line.startswith("Grants Skill:"):
            pass  # Armour: 300, Requires: Level 45, Note: ~b/o ...
        else:
            only_props = False
    return only_props


def _read_mods(sec: list[str], after_ilvl: bool, rarity: str) -> list[Mod]:
    if not after_ilvl or rarity in ("Currency", "Gem"):
        return []
    mods: list[Mod] = []
    kind, tier, side, affix = "", 0, "", 0
    for line in sec:
        header = _HEADER_RE.match(line)
        if header:
            label = header.group(1)
            t = _TIER_RE.search(label)
            tier = int(t.group(1)) if t else 0
            low = label.lower()
            side = "prefix" if "prefix modifier" in low else "suffix" if "suffix modifier" in low else ""
            affix += 1
            kind = next((k for k in MOD_KINDS if low.startswith(k)), "")
            if low.startswith("unique"):
                kind = "explicit"
            continue
        if line.startswith(_HELP_PREFIXES) or line in _FLAG_LINES:
            continue
        text = _RANGE_RE.sub("", line)
        text = text.replace(" (augmented)", "").strip()
        m = _SUFFIX_RE.search(text)
        line_kind = kind or "explicit"
        if m:
            line_kind = m.group(1)
            text = text[: m.start()].strip()
        if text:
            mods.append(Mod(text, line_kind, tier, side, affix if kind or side else 0))
    return mods


def _first_int(line: str) -> int:
    m = _INT_RE.search(line.split(":", 1)[1] if ":" in line else line)
    if not m:
        return 0
    try:
        return int(m.group(0).replace(",", ""))
    except ValueError:
        return 0
