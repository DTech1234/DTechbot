"""Is the copied item good for the streamer's build? Rules only, no LLM.

On each Ctrl+C the item is compared with what the streamer wears in the same slot
(their Path of Building code, "essa é a minha build"), on the stats a build cares about:
- minion builds: minion skill levels, Spirit (more minions), minion life/damage/speed;
- everyone: life, resistances, and movement speed on boots (not dying in seconds);
- characters with a real Energy Shield pool: the piece's Energy Shield.
Each stat has a weight; the difference decides:
- "Vale equipar: +1 nível de minion, +25 Spirit (perde 30 de vida)."
- "Dá pra craftar: ..." a magic or rare item with a strong build affix and room for more;
- "Pra sua build não melhora o que você usa." otherwise.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from src.lootfilter import _clean
from src.pob import PobBuild
from src.poe2item import Item

# Item Class (clipboard) -> PoB slots it can go in
SLOTS = {
    "Helmets": ("Helmet",), "Body Armours": ("Body Armour",), "Gloves": ("Gloves",),
    "Boots": ("Boots",), "Amulets": ("Amulet",), "Rings": ("Ring 1", "Ring 2"),
    "Belts": ("Belt",), "Foci": ("Weapon 2",), "Shields": ("Weapon 2",),
    "Bucklers": ("Weapon 2",), "Quivers": ("Weapon 2",),
}
WEAPONS = (
    "Sceptres", "Wands", "Staves", "Quarterstaves", "Claws", "Daggers", "One Hand Swords",
    "One Hand Axes", "One Hand Maces", "Spears", "Flails", "Two Hand Swords", "Two Hand Axes",
    "Two Hand Maces", "Talismans", "Bows", "Crossbows",
)

_ELEMENTS = r"(?:Fire|Cold|Lightning)"
PATTERNS: tuple[tuple[str, re.Pattern[str], float], ...] = (
    ("minion_levels", re.compile(r"^\+?(\d+) to Level of all Minion Skills$", re.I), 1),
    ("spirit", re.compile(r"^\+?(\d+) to Spirit$", re.I), 1),
    ("spirit_pct", re.compile(r"^(\d+)% increased Spirit$", re.I), 1),
    ("life", re.compile(r"^\+?(\d+) to maximum Life$", re.I), 1),
    ("res", re.compile(rf"^\+?(\d+)% to {_ELEMENTS} Resistance$", re.I), 1),
    ("res", re.compile(rf"^\+?(\d+)% to {_ELEMENTS} and {_ELEMENTS} Resistances$", re.I), 2),
    ("res", re.compile(r"^\+?(\d+)% to all Elemental Resistances$", re.I), 3),
    ("chaos", re.compile(r"^\+?(\d+)% to Chaos Resistance$", re.I), 1),
    ("minion_life", re.compile(r"^Minions have (\d+)% increased maximum Life$", re.I), 1),
    ("minion_damage", re.compile(r"^Minions deal (\d+)% increased Damage$", re.I), 1),
    ("minion_speed", re.compile(r"^Minions have (\d+)% increased Attack and Cast Speed$", re.I), 1),
    ("es", re.compile(r"^Energy Shield: (\d+)", re.I), 1),  # the item's total, not one mod
    ("move", re.compile(r"^(\d+)% increased Movement Speed$", re.I), 1),
)
# How much one point of each stat is worth, roughly in "Spirit points".
WEIGHTS_MINION = {
    "minion_levels": 25, "spirit": 1, "spirit_pct": 1, "life": 0.5, "res": 0.5, "chaos": 0.3,
    "minion_life": 0.6, "minion_damage": 0.6, "minion_speed": 2, "move": 1.5,
}
WEIGHTS_OTHER = {"spirit": 0.3, "spirit_pct": 0.3, "life": 0.6, "res": 0.6, "chaos": 0.4, "move": 1.5}
ES_WEIGHT = 0.25  # half of life: no Spirit-like value, and it needs a recharge window
ES_SHARE = 0.25  # Energy Shield counts when it is at least this share of life
NAMES = {
    "es": "{:+d} Energy Shield",
    "minion_levels": "{:+d} nível de minion", "spirit": "{:+d} Spirit", "spirit_pct": "{:+d}% Spirit",
    "life": "{:+d} vida", "res": "{:+d}% resistência", "chaos": "{:+d}% resist. caos",
    "minion_life": "{:+d}% vida de minion", "minion_damage": "{:+d}% dano de minion",
    "minion_speed": "{:+d}% velocidade de minion", "move": "{:+d}% velocidade",
}
# A single affix this strong makes an item worth crafting on (for minion builds).
CRAFT_WORTHY = {"minion_levels": 2, "spirit": 43, "spirit_pct": 45, "minion_life": 36}
MAX_EXPLICIT = 6  # 3 prefixes + 3 suffixes
NO_GAIN = "Pra sua build não melhora o que você usa."
MIN_GAIN = 8.0  # score difference that counts as an upgrade


@dataclass(slots=True)
class Stats:
    values: dict[str, int] = field(default_factory=dict)

    def add(self, key: str, value: int) -> None:
        self.values[key] = self.values.get(key, 0) + value

    def score(self, weights: dict[str, float]) -> float:
        return sum(v * weights.get(k, 0) for k, v in self.values.items())


def stats_of_lines(lines: list[str]) -> Stats:
    st = Stats()
    for raw in lines:
        if "{rune}" in raw:  # PoB text: runes can go in the new item too, so they don't count
            continue
        line = _clean(raw)
        for key, rx, mult in PATTERNS:
            if m := rx.match(line):
                st.add(key, int(m.group(1)) * int(mult))
                break
    return st


def weights_for(build: PobBuild) -> dict[str, float]:
    weights = dict(WEIGHTS_MINION if build.minions else WEIGHTS_OTHER)
    if build.stats.get("EnergyShield", 0) >= ES_SHARE * build.stats.get("Life", 1) > 0:
        weights["es"] = ES_WEIGHT
    return weights


def is_sceptre_text(text: str) -> bool:
    return any("Sceptre" in line for line in text.splitlines()[:4])


def item_stats(item: Item, *, worn_sceptre: bool) -> Stats:
    st = stats_of_lines([m.text for m in item.mods if m.kind != "rune"])
    if item.energy_shield:
        st.add("es", item.energy_shield)
    # A sceptre's own Spirit counts when it would replace a non-sceptre; against
    # another sceptre both have the base, so only the "% increased" mods differ.
    if item.item_class == "Sceptres" and item.spirit and not worn_sceptre:
        pct = st.values.pop("spirit_pct", 0)
        st.add("spirit", round(item.spirit * (1 + pct / 100)))
    return st


def worn_slots(item: Item) -> tuple[str, ...]:
    if item.item_class in SLOTS:
        return SLOTS[item.item_class]
    if item.item_class in WEAPONS:
        return ("Weapon 1",)
    return ()


def judge(item: Item, build: PobBuild) -> str | None:
    """One Portuguese line about the item for this build, or None if it isn't gear."""
    slots = worn_slots(item)
    if not slots or item.rarity not in ("Normal", "Magic", "Rare", "Unique"):
        return None
    if item.unidentified:
        return "Identifica ele pra eu ver se serve na sua build."
    weights = weights_for(build)
    worn = [build.gear[s] for s in slots if s in build.gear]
    worn_text = min(worn, key=lambda t: stats_of_lines(t.splitlines()).score(weights)) if worn else ""
    mine = item_stats(item, worn_sceptre=is_sceptre_text(worn_text))
    later = (
        f" Só dá pra usar no nível {item.req_level}."
        if item.req_level and item.req_level > build.level else ""
    )
    craft = _craft_line(item) if build.minions else None

    if not build.gear:
        good = _best_parts(mine, weights, 3)
        if not good or mine.score(weights) < 2 * MIN_GAIN:
            return craft + later if craft else None
        hint = f" {craft}" if craft else ""
        return (
            f"Bom pra sua build: {good}.{hint}{later} "
            "(importa o personagem no PoB com itens pra eu comparar com o seu)"
        )

    theirs = stats_of_lines(worn_text.splitlines()) if worn_text else Stats()
    diff = Stats({k: mine.values.get(k, 0) - theirs.values.get(k, 0)
                  for k in set(mine.values) | set(theirs.values) if weights.get(k)})
    gain = diff.score(weights)
    if gain >= max(MIN_GAIN, 0.1 * theirs.score(weights)):
        ups = _best_parts(Stats({k: v for k, v in diff.values.items() if v > 0}), weights, 3)
        downs = _best_parts(Stats({k: v for k, v in diff.values.items() if v < 0}), weights, 2, worst=True)
        loss = f" (perde {downs.replace('-', '')})" if downs else ""
        return f"Vale equipar: {ups}{loss}.{later}"
    if craft:
        return craft + later
    return NO_GAIN if mine.score(weights) else None


def _best_parts(st: Stats, weights: dict[str, float], n: int, *, worst: bool = False) -> str:
    items = [(k, v) for k, v in st.values.items() if weights.get(k) and v]
    items.sort(key=lambda kv: kv[1] * weights[kv[0]], reverse=not worst)
    return ", ".join(NAMES[k].format(v) for k, v in items[:n])


def _craft_line(item: Item) -> str | None:
    if item.corrupted or item.rarity not in ("Magic", "Rare"):
        return None
    explicit = [m for m in item.mods if m.kind == "explicit"]
    st = stats_of_lines([m.text for m in explicit])
    strong = [k for k, need in CRAFT_WORTHY.items() if st.values.get(k, 0) >= need]
    if not strong:
        return None
    what = ", ".join(NAMES[k].format(st.values[k]) for k in strong)
    if item.rarity == "Magic":
        return f"Dá pra craftar: tem {what}."
    if len(explicit) < MAX_EXPLICIT:
        free = MAX_EXPLICIT - len(explicit)
        return f"Dá pra tentar craftar: tem {what} e espaço pra mais {free} afixo(s) com Exalted Orb."
    return None
