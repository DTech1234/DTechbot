"""What to improve next on the streamer's character. Rules only, no LLM.

Reads the PoB code the streamer saved ("essa é a minha build"): uncapped resistances,
Spirit left unused, and the weakest equipped pieces for this build, each with a way to
fix it. Said after the build is saved, on "dtechbot, o que eu melhoro na build?", and
given to the coach, so free-form questions start from the real character.

Also decides whether a copied item could end up better than the worn one after crafting.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from src import craft, upgrade
from src.pob import PobBuild
from src.poe2item import Item

# PoB slot -> (Item Class, Portuguese name)
SLOTS = {
    "Weapon 1": ("Sceptres", "Cetro"), "Weapon 2": ("Shields", "Escudo"),
    "Helmet": ("Helmets", "Elmo"), "Body Armour": ("Body Armours", "Armadura"),
    "Gloves": ("Gloves", "Luvas"), "Boots": ("Boots", "Botas"), "Amulet": ("Amulets", "Amuleto"),
    "Ring 1": ("Rings", "Anel 1"), "Ring 2": ("Rings", "Anel 2"), "Belt": ("Belts", "Cinto"),
}
_ILVL_RE = re.compile(r"^Item Level: (\d+)", re.M)
WEAK = 0.85  # below this share of a decent piece's score, the slot is worth replacing
ENDGAME_ROLLS = 1.3
FREE_SPIRIT = 30  # unused Spirit worth mentioning
AFFIX_GAIN = 20.0  # score a well-aimed craft step may add (about +40 life or 40% resistance)
RES_PT = {"FireResist": "fogo", "ColdResist": "gelo", "LightningResist": "raio"}
# "o que eu melhoro na minha build?", "qual o próximo upgrade?", "o que eu crafto agora?"
_PLAN_RE = re.compile(
    r"\bproxim[oa]s? (?:passos?|upgrades?|melhorias?)\b"
    r"|\b(?:melhor(?:o|ar|aria|amos)|evolu\w+|turbina\w*|turnada|fortalec\w+|prioridade\w*)\b"
    r".*\b(?:build|personagem|char|equipamentos?|gear)\b"
    r"|\b(?:build|personagem|char|equipamentos?|gear)\b"
    r".*\b(?:melhor(?:o|ar|aria|amos)|evolu\w+|turbina\w*|fortalec\w+|prioridade\w*)\b"
)


# "tô morrendo muito", "tomando uns hit muito duro": the same plan
_DYING_RE = re.compile(
    r"\b(?:morrendo|morro|to fragil|muito fragil|de papel)\b"
    r"|\btom(?:o|ando|ei)\b.*\b(?:hits?|dano|porrada|pancada)\b"
)


# "como estão as minhas resistências?", "quanto de vida eu tenho?": read from the build, no LLM.
# Advice ("como aumento…", "qual resistência eu priorizo") stays with the coach.
_STAT_RES_RE = re.compile(r"\bresist\w*")
_STAT_SPIRIT_RE = re.compile(r"\b(?:spirit|espirito)\b")
_STAT_LIFE_RE = re.compile(r"\b(?:vida|energy shield|escudo de energia|mana|ehp)\b")
_STAT_ASK_RE = re.compile(
    r"\b(?:verific\w+|ve|ver|olha\w*|checa\w*|confer\w+|mostra\w*|fala|diz|como|qua(?:l|is)|quant[oa]s?)\b"
)
_STAT_MINE_RE = re.compile(r"\b(?:minhas?|meus?|eu|tenho|to|estou)\b")
_STAT_NOT_RE = re.compile(
    r"\b(?:aument\w+|sub(?:o|ir)|melhor\w*|arrum\w+|prioriz\w+|dev[oe]\w*|precis\w+|falta\w*|mais"
    r"|import\w+|suficiente|consigo|ganh\w+|perd\w+|gast\w+|us[oa]r?|bot[oa]|coloc\w+|craft\w*|por ?que"
    r"|item|itens|anel|aneis|amuleto|luvas?|botas?|cinto|elmo|armadura|cetro|escudo(?! de)|runas?|gemas?"
    r"|mapas?|tier|waystone|boss|chefe|minions?|lacaios?|inimigos?|monstros?)\b"
)


@dataclass(frozen=True, slots=True)
class Weak:
    slot: str  # PoB slot
    label: str
    item_class: str
    item_level: int
    ratio: float  # share of a decent piece's score
    missing: list[str]  # build stats it lacks, most useful first


def plan_intent(norm_text: str) -> bool:
    """Lowercased, no accents (builds._norm)."""
    return bool(_PLAN_RE.search(norm_text) or _DYING_RE.search(norm_text))


def stats_intent(norm_text: str) -> bool:
    """The streamer asks for their own character's numbers (lowercased, no accents)."""
    t = norm_text
    if _STAT_NOT_RE.search(t) or not _STAT_ASK_RE.search(t) or not _STAT_MINE_RE.search(t):
        return False
    if _STAT_RES_RE.search(t) or _STAT_SPIRIT_RE.search(t):
        return True
    return bool(_STAT_LIFE_RE.search(t) and re.search(r"\bquant[oa]", t))


def stats_text(build: PobBuild, norm_text: str) -> str:
    """The asked numbers, as Path of Building computed them when the build was saved."""
    s = build.stats
    if not s:
        return "Essa build veio sem os atributos. Importa o personagem no PoB com os itens e copia de novo."
    parts: list[str] = []
    if _STAT_RES_RE.search(norm_text):
        names = RES_PT | {"ChaosResist": "caos"}
        have = [(pt, s[k]) for k, pt in names.items() if k in s]
        if have:
            parts.append("Resistências: " + ", ".join(f"{pt} {v:.0f}%" for pt, v in have) + ".")
            low = [pt for pt, v in have if pt != "caos" and v < 75]
            if low:
                parts.append(f"Abaixo de 75%: {' e '.join(low)}.")
            elif s.get("ChaosResist", 75) < 30:
                parts.append("Os elementos estão ok, o buraco é o caos.")
    if _STAT_SPIRIT_RE.search(norm_text) and "Spirit" in s:
        parts.append(f"Spirit: {s['Spirit']:.0f}, com {s.get('SpiritUnreserved', 0):.0f} livres.")
    if _STAT_LIFE_RE.search(norm_text):
        names = {"Life": "vida", "EnergyShield": "energy shield", "Mana": "mana", "TotalEHP": "EHP"}
        have = [f"{pt} {s[k]:.0f}" for k, pt in names.items() if s.get(k)]
        if have:
            parts.append("Você tem " + ", ".join(have) + ".")
    if not parts:
        return "O PoB não trouxe esse atributo na build salva."
    return " ".join(parts) + f" Isso é da build salva, nível {build.level}."


def _score(build: PobBuild, text: str) -> float:
    return upgrade.stats_of_lines(text.splitlines()).score(upgrade.weights_for(build))


def _reference(cls: str, build: PobBuild) -> float:
    """Score of a decent piece: a good roll of each of the 4 mods the build wants most there
    (higher rolls from level 75 on, when the map drops allow them)."""
    weights = upgrade.weights_for(build)
    keys = craft.wanted(cls, build)[:4]
    ref = sum(craft.GOOD[k] * weights.get("res" if k in craft.RES else k, 0) for k in keys)
    return ref * (ENDGAME_ROLLS if build.level >= 75 else 1)


def weak_slots(build: PobBuild) -> list[Weak]:
    """Equipped rares below a decent level for this build, weakest first (uniques are a choice)."""
    out = []
    for slot, (cls, label) in SLOTS.items():
        text = build.gear.get(slot)
        if not text or "Rarity: UNIQUE" in text:
            continue
        if slot == "Weapon 1" and not upgrade.is_sceptre_text(text):
            continue
        if slot == "Weapon 2" and "Shield" not in text:
            continue
        ref = _reference(cls, build)
        if not ref:
            continue
        ratio = _score(build, text) / ref
        have = craft.keys_in_text(text, cls)
        missing = [k for k in craft.wanted(cls, build) if k not in have]
        m = _ILVL_RE.search(text)
        if ratio < WEAK and missing:
            out.append(Weak(slot, label, cls, int(m.group(1)) if m else 0, ratio, missing))
    return sorted(out, key=lambda w: w.ratio)


def sheet(build: PobBuild) -> str:
    """Character numbers from PoB, for the coach."""
    names = {
        "Life": "Vida", "EnergyShield": "Energy Shield", "Mana": "Mana", "Spirit": "Spirit",
        "SpiritUnreserved": "Spirit livre", "FireResist": "Fogo %", "ColdResist": "Gelo %",
        "LightningResist": "Raio %", "ChaosResist": "Caos %", "TotalEHP": "EHP",
    }
    return ", ".join(f"{pt} {build.stats[k]:.0f}" for k, pt in names.items() if k in build.stats)


def plan(build: PobBuild, prices=None) -> list[str]:
    """Portuguese lines, most urgent first."""
    if not build.stats and not build.gear:
        return ["Importa o personagem no PoB com os itens e copia de novo: só com a árvore eu não vejo o que falta."]
    lines: list[str] = []
    low = [(pt, build.stats[k]) for k, pt in RES_PT.items() if k in build.stats and build.stats[k] < 75]
    if low:
        lines.append("Resistência abaixo do teto de 75%: " + ", ".join(f"{pt} {v:.0f}%" for pt, v in low) + ".")
    free = build.stats.get("SpiritUnreserved", 0)
    if free >= FREE_SPIRIT:
        use = "mais um minion ou skill persistente" if build.minions else "mais uma skill persistente"
        lines.append(f"Spirit parado: {free:.0f} de {build.stats.get('Spirit', 0):.0f} livres no PoB. Dá pra ligar {use}.")
    for i, w in enumerate(weak_slots(build)[:2]):
        wants = ", ".join(craft.LABEL[k] for k in w.missing[:3])
        lines.append(f"{w.label} (item level {w.item_level or '?'}) é ponto fraco: falta {wants}. "
                     + craft.base_tip(w.item_class, w.missing, prices, short=i > 0))
    chaos = build.stats.get("ChaosResist")
    if chaos is not None and chaos < 30 and build.level >= 75:
        lines.append(f"Resistência a caos em {chaos:.0f}%: aproveita quando trocar anel ou luva.")
    return lines or ["Nada gritante: resistências no teto e nenhuma peça fraca. Agora é buscar valores maiores."]


def plan_text(build: PobBuild, prices=None) -> str:
    lines = plan(build, prices)
    if len(lines) == 1:
        return f"🎯 {lines[0]}"
    return "🎯 Próximos passos:\n" + "\n".join(f"{i}) {s}" for i, s in enumerate(lines, 1))


def could_beat(item: Item, build: PobBuild) -> bool:
    """Could this item, crafted, end up clearly better than what is worn in its slot?"""
    slots = upgrade.worn_slots(item)
    worn = [build.gear[s] for s in slots if s in build.gear]
    if not worn:
        return True
    if any("Rarity: UNIQUE" in t for t in worn) and len(worn) == 1:
        return False  # a unique is there for its effect: don't suggest crafting over it
    weights = upgrade.weights_for(build)
    now = min(_score(build, t) for t in worn)
    mine = upgrade.item_stats(item, worn_sceptre=any(upgrade.is_sceptre_text(t) for t in worn))
    room = upgrade.MAX_EXPLICIT - len(craft.read_affixes(item))
    return mine.score(weights) + AFFIX_GAIN * min(room, 3 if item.rarity == "Rare" else 4) >= now + upgrade.MIN_GAIN
