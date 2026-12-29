"""How to craft the copied item into gear for the streamer's build. Rules only, no LLM.

"dtechbot, como crafto esse item?" after a Ctrl+C: a few numbered steps naming the real
currency, omens, essences and runes, with poe.ninja prices. What each one does was copied
from poe2db.tw (2026-12-28, PoE2 1.0); which mods are prefixes or suffixes on which item
class from RePoE's poe2 export. Nothing here guesses odds: the mod weights aren't public.

Mechanics used (from those texts):
- Normal -> Magic: Orb of Transmutation (Greater: modifier level 44+); Magic gets one
  more mod with Orb of Augmentation; a Magic item holds 1 prefix + 1 suffix.
- Magic -> Rare: Regal Orb (+1 random mod; Omen of Sinistral/Dextral Coronation = only a
  prefix/suffix) or an Essence (+1 guaranteed mod). A Rare holds 3 prefixes + 3 suffixes.
- Rare: Exalted Orb adds a mod (Greater: level 35+; Omen of Sinistral/Dextral Exaltation =
  only a prefix/suffix); Orb of Annulment removes one (Omen of Sinistral/Dextral Annulment =
  only from that side); Perfect Essences / Alloys swap a random mod for a guaranteed one
  (Omen of Sinistral/Dextral Crystallisation = they remove only a prefix/suffix).
- Armour: Artificer's Orb adds a socket for a rune (Perfect Storm Rune: +22% Lightning Res).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from src.pob import PobBuild
from src.poe2item import Item
from src.prices import PriceBook

ARMOUR = ("Helmets", "Body Armours", "Gloves", "Boots", "Shields")
JEWELLERY = ("Amulets", "Rings")
CLASS_PT = {
    "Helmets": "elmo", "Body Armours": "armadura", "Gloves": "luvas", "Boots": "botas",
    "Shields": "escudo", "Amulets": "amuleto", "Rings": "anel", "Belts": "cinto",
    "Sceptres": "cetro",
}
# Portuguese agreement: (this, to the, -o/-a/-os/-as ending)
_GENDER = {"armadura": ("Essa", "pra", "a"), "luvas": ("Essas", "pras", "as"), "botas": ("Essas", "pras", "as")}
RES = ("fire", "cold", "lightning")
# Build mods each item class can roll (RePoE poe2 spawn tags).
CAN_ROLL = {
    "Helmets": ("minion_levels", "life", *RES, "chaos"),
    "Body Armours": ("spirit", "life", *RES, "chaos"),
    "Gloves": ("life", *RES, "chaos"),
    "Boots": ("move", "life", *RES, "chaos"),
    "Shields": ("life", *RES, "chaos"),
    "Amulets": ("minion_levels", "spirit", "life", *RES, "chaos"),
    "Rings": ("life", *RES, "chaos"),
    "Belts": ("life", *RES, "chaos"),
    "Sceptres": ("minion_levels", "spirit_pct", "minion_life"),
}
# Only from an Alloy, never from Exalted/Regal (poe2db: Mystic Alloy, Boots: +10–15 Spirit).
SWAP_ONLY = {"Boots": ("spirit",)}
PREFIX_KEYS = {"spirit", "spirit_pct", "life", "move"}  # minion_levels: prefix on sceptres only
LABEL = {
    "minion_levels": "nível de minion", "spirit": "Spirit", "spirit_pct": "% Spirit",
    "life": "vida", "fire": "resist. fogo", "cold": "resist. gelo",
    "lightning": "resist. raio", "chaos": "resist. caos", "move": "velocidade",
    "minion_life": "vida de minion",
}
# A roll at least this high is a keeper (roughly the upper tiers).
GOOD = {
    "minion_levels": 1, "spirit": 30, "spirit_pct": 30, "life": 60, "fire": 25, "cold": 25,
    "lightning": 25, "chaos": 13, "move": 20, "minion_life": 25,
}
_E = r"(Fire|Cold|Lightning)"
PATTERNS: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = (
    (re.compile(r"^\+?(\d+) to Level of all Minion Skills$", re.I), ("minion_levels",)),
    (re.compile(r"^\+?(\d+) to Spirit$", re.I), ("spirit",)),
    (re.compile(r"^(\d+)% increased Spirit$", re.I), ("spirit_pct",)),
    (re.compile(r"^\+?(\d+) to maximum Life$", re.I), ("life",)),
    (re.compile(rf"^\+?(\d+)% to {_E} Resistance$", re.I), ("@2",)),  # @n = element in group n
    (re.compile(rf"^\+?(\d+)% to {_E} and {_E} Resistances$", re.I), ("@2", "@3")),
    (re.compile(r"^\+?(\d+)% to all Elemental Resistances$", re.I), RES),
    (re.compile(r"^\+?(\d+)% to Chaos Resistance$", re.I), ("chaos",)),
    (re.compile(r"^(\d+)% increased Movement Speed$", re.I), ("move",)),
    (re.compile(r"^Minions have (\d+)% increased maximum Life$", re.I), ("minion_life",)),
)
# Magic -> Rare with a guaranteed mod (poe2db, Greater tier).
ESSENCES = {
    "lightning": ("Greater Essence of Grounding", "+31–35% resist. raio", (*ARMOUR, "Belts", *JEWELLERY)),
    "fire": ("Greater Essence of Insulation", "+31–35% resist. fogo", (*ARMOUR, "Belts", *JEWELLERY)),
    "cold": ("Greater Essence of Thawing", "+31–35% resist. gelo", (*ARMOUR, "Belts", *JEWELLERY)),
    "chaos": ("Greater Essence of Ruin", "+16–19% resist. caos", (*ARMOUR, "Belts", *JEWELLERY)),
    "life": ("Greater Essence of the Body", "+100–139 de vida", ("Belts", "Body Armours", "Helmets",
                                                                "Shields", "Amulets", "Boots", "Gloves")),
}
COMMAND = ("Greater Essence of Command", "aliados na sua Presença causam 75–89% mais dano")
RUNES = {
    "lightning": ("Perfect Storm Rune", "+22% resist. raio"),
    "fire": ("Perfect Desert Rune", "+22% resist. fogo"),
    "cold": ("Perfect Glacial Rune", "+22% resist. gelo"),
    "life": ("Perfect Body Rune", "+90 de vida"),
}
# Rare: swaps a random mod for a guaranteed one (poe2db).
SWAPS = {
    ("Helmets", "minion_levels"): ("Essence of Hysteria", "+1 nível de minion", False),
    ("Boots", "move"): ("Essence of Hysteria", "30% de velocidade", False),
    ("Boots", "spirit"): ("Mystic Alloy", "+10–15 Spirit", True),
    ("Body Armours", "life"): ("Perfect Essence of the Body", "8–10% mais vida máxima", True),
}
MAX_STEPS = 4
HINT = 'Fala "dtechbot, como crafto" pra receita inteira.'
WHITE_BASE_ILVL = 75  # white bases below this miss the top tiers (Spirit 78, King's 82...)
# "dtechbot, como eu crafto esse item?" (Whisper: "crafto", "crafte", "creft", "kraft"...)
_CRAFT_RE = re.compile(r"\b(?:c|k)r(?:a|e)ft\w*|\breceita\b")


@dataclass(slots=True)
class Affix:
    keys: tuple[str, ...]  # build stats it gives ((), for a mod the build doesn't use)
    value: int
    side: str  # prefix | suffix | "" (unknown: simple Ctrl+C)
    tier: int
    text: str

    @property
    def good(self) -> bool:
        return any(self.value >= GOOD[k] for k in self.keys)


def craft_intent(text: str) -> bool:
    return bool(_CRAFT_RE.search((text or "").casefold()))


def worth_crafting(item: Item, build: PobBuild) -> bool:
    """A base or a magic/rare item with something the build wants, still open to crafting."""
    if item.item_class not in CAN_ROLL or item.corrupted or item.unidentified:
        return False
    if item.rarity == "Normal":
        return item.item_level >= WHITE_BASE_ILVL
    if item.rarity not in ("Magic", "Rare"):
        return False
    good = [a for a in read_affixes(item) if a.good]
    if not good:
        return False
    steps = recipe(item, build)
    return bool(steps) and steps[0].startswith("🔨") and len(steps) > 1 and "limite" not in steps[1]


def side_of(key: str, item_class: str) -> str:
    if key == "minion_levels":
        return "prefix" if item_class == "Sceptres" else "suffix"
    return "prefix" if key in PREFIX_KEYS else "suffix"


def read_affixes(item: Item) -> list[Affix]:
    """Explicit affixes; the lines of a hybrid affix (advanced copy) are merged."""
    groups: dict[object, list] = {}
    for i, mod in enumerate(m for m in item.mods if m.kind in ("explicit", "fractured", "desecrated")):
        groups.setdefault(mod.affix or f"line{i}", []).append(mod)
    out: list[Affix] = []
    for mods in groups.values():
        keys: list[str] = []
        value = 0
        for mod in mods:
            for rx, ks in PATTERNS:
                if m := rx.match(mod.text):
                    value = max(value, int(m.group(1)))
                    keys += [m.group(int(k[1])).lower() if k.startswith("@") else k for k in ks]
                    break
        keys = [k for k in keys if k in CAN_ROLL.get(item.item_class, ()) + SWAP_ONLY.get(item.item_class, ())]
        side = mods[0].side or (side_of(keys[0], item.item_class) if keys else "")
        out.append(Affix(tuple(dict.fromkeys(keys)), value, side, mods[0].tier,
                         " / ".join(m.text for m in mods)))
    return out


def keys_in_text(text: str, item_class: str) -> set[str]:
    """Build stats a worn item (PoB text) already has at a good roll."""
    from src.lootfilter import _clean

    out: set[str] = set()
    for raw in text.splitlines():
        if "{rune}" in raw:
            continue
        line = _clean(raw)
        for rx, ks in PATTERNS:
            if m := rx.match(line):
                keys = [m.group(int(k[1])).lower() if k.startswith("@") else k for k in ks]
                out |= {k for k in keys if k in CAN_ROLL.get(item_class, ()) and int(m.group(1)) >= GOOD[k]}
                break
    return out


def _cost_of(prices: PriceBook | None):
    def cost(n: str) -> str:
        p = prices.get(n) if prices is not None else None
        return f" ({prices.format_value(p.divine).replace(' exalted', ' ex')})" if p else ""
    return cost


def base_tip(item_class: str, missing: list[str], prices: PriceBook | None = None, *, short: bool = False) -> str:
    """How to start a replacement for a weak slot, in one sentence (short: only the essence)."""
    cost = _cost_of(prices)
    start = f"Pega uma base branca item level {WHITE_BASE_ILVL}+, deixa mágica com Greater Orb of Transmutation"
    n = COMMAND[0] if item_class == "Sceptres" else next(
        (ESSENCES[k][0] for k in missing if k in ESSENCES and item_class in ESSENCES[k][2]), "Regal Orb")
    what = next((ESSENCES[k][1] for k in missing if k in ESSENCES and ESSENCES[k][0] == n), "")
    gives = f" ({what})" if what else ""
    if short:
        return f"Mesmo caminho, com {n}{cost(n)}{gives}."
    return f"{start} e vira raro com {n}{cost(n)}{gives}."


def first_step(item: Item, build: PobBuild, prices: PriceBook | None = None) -> str:
    """The first crafting step alone, for the line right after a Ctrl+C ("" if none)."""
    steps = recipe(item, build, prices) or []
    return steps[1].removeprefix("1) ") if len(steps) > 1 and steps[1].startswith("1) ") else ""


def wanted(item_class: str, build: PobBuild) -> list[str]:
    """Build stats this class can roll, most useful first (uncapped resistances go up)."""
    pool = CAN_ROLL.get(item_class, ())
    gaps = res_gaps(build)

    def rank(k: str) -> float:
        base = {"minion_levels": 100, "spirit": 80, "spirit_pct": 80, "minion_life": 50,
                "move": 70, "life": 45, "chaos": 15}.get(k, 20)
        if not build.minions and k in ("minion_levels", "spirit", "spirit_pct", "minion_life"):
            base = 5
        if k in RES and gaps.get(k, 0) > 0:
            base += 30  # an uncapped element comes before life and chaos
        return base + gaps.get(k, 0)  # 45 points missing on lightning -> ahead of life
    return sorted(pool, key=rank, reverse=True)


def res_gaps(build: PobBuild) -> dict[str, float]:
    """Resistance points under the cap, from the PoB character sheet."""
    names = {"fire": "FireResist", "cold": "ColdResist", "lightning": "LightningResist", "chaos": "ChaosResist"}
    out = {}
    for key, stat in names.items():
        if stat in build.stats:
            out[key] = max(0.0, 75 - build.stats[stat]) * (0.4 if key == "chaos" else 1)
    return out


def recipe(item: Item, build: PobBuild, prices: PriceBook | None = None) -> list[str] | None:
    """Numbered Portuguese steps to turn ``item`` into gear for ``build``, or None if not gear."""
    cls = item.item_class
    if cls not in CAN_ROLL or item.rarity not in ("Normal", "Magic", "Rare", "Unique"):
        return None
    name = CLASS_PT[cls]
    this, to, o = _GENDER.get(name, ("Esse", "pro", "o"))
    if item.unidentified:
        return ["Identifica ele primeiro (Scroll of Wisdom) que eu monto a receita."]
    if item.corrupted:
        return [f"{this} {name} está corrompid{o}: não aceita mais orbes de craft."]
    if item.rarity == "Unique":
        return ["Único não troca de mods: no máximo Divine Orb pra rolar os valores de novo."]

    cost = _cost_of(prices)
    want = wanted(cls, build)
    affixes = read_affixes(item)
    have = {k for a in affixes for k in a.keys if a.good}
    missing = [k for k in want if k not in have]
    gaps = res_gaps(build)
    sides_known = all(a.side for a in affixes)
    n_pre = sum(a.side == "prefix" for a in affixes)
    n_suf = sum(a.side == "suffix" for a in affixes)
    cap = 1 if item.rarity == "Magic" else 3
    open_pre, open_suf = max(0, cap - n_pre), max(0, cap - n_suf)

    head = f"🔨 Receita {to} {name} (item level {item.item_level or '?'})"
    good = [a for a in affixes if a.good]
    if good:
        head += ": já tem " + ", ".join(_fmt(a) for a in good[:3])
    gap_note = ", ".join(f"{LABEL[k]} em {build.stats.get(_STAT[k], 0):.0f}%"
                         for k in ("lightning", "fire", "cold") if gaps.get(k, 0) >= 15)
    if gap_note:
        head += f". Sua {gap_note}: priorizo isso"
    steps: list[str] = []

    if item.rarity == "Normal":
        top_p = next((k for k in want if side_of(k, cls) == "prefix"), None)
        top_s = next((k for k in want if side_of(k, cls) == "suffix"), None)
        hit = " ou ".join(LABEL[k] for k in (top_p, top_s) if k)
        orb = "Greater Orb of Transmutation" if item.item_level >= 44 else "Orb of Transmutation"
        steps.append(
            f"{orb}{cost(orb)} e depois Orb of Augmentation{cost('Orb of Augmentation')}: "
            f"o que você quer é {hit}. Se vier lixo, pega outra base branca (é barato)."
        )
        line, got = _to_rare(cls, missing, cost)
        steps.append(line)
        steps.append(_exalt_line(cls, [k for k in missing if k != got], 3, 3, cost, after=True))
    elif item.rarity == "Magic":
        if not good:
            return [f"{this} {name} mágic{o} não tem nada da sua build: começa de uma base branca."]
        if len(affixes) < 2:
            side = "sufixo" if open_suf else "prefixo"
            orb = "Greater Orb of Augmentation" if item.item_level >= 44 else "Orb of Augmentation"
            steps.append(f"{orb}{cost(orb)} pra tentar um {side} bom antes de virar raro.")
        line, got = _to_rare(cls, missing, cost)
        steps.append(line)
        rest = [k for k in missing if k != got]
        steps.append(_exalt_line(cls, rest, 3 - n_pre - (got in PREFIX_KEYS), 3 - n_suf, cost, after=True))
    else:  # Rare
        if not good:
            return [f"{this} {name} rar{o} não tem nenhum mod bom pra sua build: não vale gastar orbe. "
                    "Começa de uma base branca com item level alto."]
        if not sides_known and len(affixes) >= 6:
            return [head + ".", "Copia com Ctrl+Alt+C pra eu ver prefixos e sufixos: ele está cheio."]
        bad = [a for a in affixes if not a.good]
        line = _exalt_line(cls, missing, open_pre, open_suf, cost)
        if line:
            steps.append(line)
        if not line:  # no room where it matters: free one slot on the side of the best missing mod
            for k in missing:
                side = side_of(k, cls)
                side_bad = [a for a in bad if a.side == side]
                if side_bad:
                    steps.append(_annul_line(side, side_bad, affixes, [k], cost))
                    break
        extra = [k for k in SWAP_ONLY.get(cls, ()) if build.minions and k not in have]
        steps += _swap_lines(cls, missing + extra, bad, cost)
        if cls in JEWELLERY + ("Belts",) and sum(any(k in RES + ("chaos",) for k in a.keys) for a in good) >= 2:
            steps.append(
                f"Fechou? Sovereign Alloy{cost('Sovereign Alloy')} troca um mod aleatório por "
                "+20–30% no valor das resistências do item (usa só se tiver um mod ruim pra perder)."
            )
    if cls in ARMOUR:
        steps.append(_rune_line(gaps, cost, item.sockets))
    steps = [s for s in steps if s][:MAX_STEPS]
    if not steps:
        return [head + ".", "Já está no limite pra sua build: só Divine Orb se os valores vieram baixos."]
    return [head + "."] + [f"{i}) {s}" for i, s in enumerate(steps, 1)]


_STAT = {"fire": "FireResist", "cold": "ColdResist", "lightning": "LightningResist"}


def _fmt(a: Affix) -> str:
    k = a.keys[0]
    if k == "minion_levels":
        return f"+{a.value} nível de minion"
    if k == "spirit_pct":
        return f"{a.value}% Spirit"
    if k in RES and len(a.keys) > 1:
        return f"{a.value}% em {len(a.keys)} resistências"
    unit = "%" if k in (*RES, "chaos", "move", "minion_life") else ""
    return f"{a.value}{unit} {LABEL[k]}".replace("% resist.", "% resist.")


def _to_rare(cls: str, missing: list[str], cost) -> tuple[str, str]:
    """Magic -> Rare: an essence for the most needed mod it can guarantee, else Regal.
    Returns the step and the build stat it guarantees ("" if none)."""
    if cls == "Sceptres":
        n, what = COMMAND
        return f"Vira raro com {n}{cost(n)}: garante {what} (seus minions contam como aliados).", ""
    for k in missing:
        if k in ESSENCES and cls in ESSENCES[k][2]:
            n, what, _ = ESSENCES[k]
            return f"Vira raro com {n}{cost(n)}: garante {what}. (Regal Orb também serve, mas é sorte.)", k
    side = side_of(missing[0], cls) if missing else "prefix"
    omen = "Omen of Sinistral Coronation" if side == "prefix" else "Omen of Dextral Coronation"
    return f"Vira raro com Regal Orb{cost('Regal Orb')} + {omen}{cost(omen)} ativo: só {_pt(side)}.", ""


def _exalt_line(cls: str, missing: list[str], open_pre: int, open_suf: int, cost, *, after: bool = False) -> str:
    pre = [k for k in missing if side_of(k, cls) == "prefix"] if open_pre else []
    suf = [k for k in missing if side_of(k, cls) == "suffix"] if open_suf else []
    if not pre and not suf:
        return ""
    # Aim at the side holding the most useful missing mod.
    side = "prefix" if pre and (not suf or missing.index(pre[0]) < missing.index(suf[0])) else "suffix"
    targets = pre if side == "prefix" else suf
    omen = "Omen of Sinistral Exaltation" if side == "prefix" else "Omen of Dextral Exaltation"
    when = "Depois, raro: " if after else ""
    return (
        f"{when}Greater Exalted Orb{cost('Greater Exalted Orb')} com {omen}{cost(omen)} ativo "
        f"(só {_pt(side)}): busca {', '.join(LABEL[k] for k in targets[:3])}."
    )


def _annul_line(side: str, side_bad: list[Affix], affixes: list[Affix], targets: list[str], cost) -> str:
    worst_tier = max((a.tier for a in affixes), default=0)
    which = side_bad[0].text
    if side_bad[0].tier and side_bad[0].tier == worst_tier and len(side_bad) == 1:
        return (
            f"{_pt(side).capitalize()}s cheios. O fraco \"{which}\" é o de menor nível: Chaos Orb + "
            f"Omen of Whittling{cost('Omen of Whittling')} troca exatamente ele (caro)."
        )
    omen = "Omen of Sinistral Annulment" if side == "prefix" else "Omen of Dextral Annulment"
    return (
        f"{_pt(side).capitalize()}s cheios com mod fraco (\"{which}\"): Orb of Annulment"
        f"{cost('Orb of Annulment')} + {omen}{cost(omen)} tira um {_pt(side)} aleatório "
        f"(pode tirar um bom!), aí Exalted pra buscar {LABEL[targets[0]]}."
    )


def _swap_lines(cls: str, missing: list[str], bad: list[Affix], cost) -> list[str]:
    out = []
    for k in missing:
        swap = SWAPS.get((cls, k))
        if not swap:
            continue
        n, what, crystal = swap
        line = f"{n}{cost(n)} troca um mod aleatório por {what}"
        if crystal and bad and bad[0].side:
            omen = "Omen of Sinistral Crystallisation" if bad[0].side == "prefix" else "Omen of Dextral Crystallisation"
            line += f"; com {omen}{cost(omen)} ativo ele só tira {_pt(bad[0].side)} (onde está \"{bad[0].text}\")"
        else:
            line += " (pode tirar um mod bom: faz por último)"
        out.append(line + ".")
    return out


def _rune_line(gaps: dict[str, float], cost, sockets: int) -> str:
    worst = max(RES, key=lambda k: gaps.get(k, 0))
    key = worst if gaps.get(worst, 0) >= 10 else "life"
    n, what = RUNES[key]
    where = "Num soquete livre (se tiver)" if sockets else "Artificer's Orb" + cost("Artificer's Orb") + " abre um soquete, e nele"
    return f"{where}: {n}{cost(n)} = {what}."


def _pt(side: str) -> str:
    return "prefixo" if side == "prefix" else "sufixo"
