"""Portuguese (pt-BR) PoE2 client: turn a pt Ctrl+C into the English text the parser reads.

Labels ("Classe do Item:", "Raridade: Raro", "Nível do Item:"...) use the client's own
strings (from Exiled Exchange 2's pt client_strings). Mod lines are matched against the
Brazilian trade site's stat list (br.pathofexile.com/api/trade2/data/stats), which uses
the same stat ids as the English site, so each pt line becomes the English stat text
with the same numbers. Base types, uniques, currency and gems are renamed with Exiled
Exchange 2's pt item list (MIT; name -> refName, plus the base's item category).

Pure functions plus one class built from those three data sets; no I/O here.
"""
from __future__ import annotations

import json
import re
from typing import Iterable

from src.poe2item import SEP, _RANGE_RE

PT_HEADS = ("Classe do Item:", "Raridade:")
LABELS = (
    ("Classe do Item: ", "Item Class: "),
    ("Raridade: ", "Rarity: "),
    ("Nível do Item: ", "Item Level: "),
    ("Qualidade: ", "Quality: "),
    ("Encaixes: ", "Sockets: "),
    ("Tamanho da Pilha: ", "Stack Size: "),
    ("Requer: ", "Requires: "),
    ("Escudo de Energia: ", "Energy Shield: "),
    ("Espírito: ", "Spirit: "),
    ("Nota: ", "Note: "),
    ("Concede Habilidade: ", "Grants Skill: "),
)
RARITY = {
    "Normal": "Normal", "Mágico": "Magic", "Raro": "Rare", "Único": "Unique",
    "Gema": "Gem", "Moeda": "Currency", "Carta de Adivinhação": "Divination Card",
}
FLAGS = {
    "Corrompido": "Corrupted", "Corrompido Duas Vezes": "Corrupted", "Espelhado": "Mirrored",
    "Santificado": "Sanctified", "Não Modificável": "Unmodifiable", "Item Rompido": "Fractured Item",
}
_UNIDENTIFIED = re.compile(r"^Sem Identificação")
# "{ Modificador de Prefixo "da Aparição"(Nível: 5) — Evasão }"
HEADER_WORDS = (
    ("Modificador de Prefixo", "Prefix Modifier"),
    ("Modificador de Sufixo", "Suffix Modifier"),
    ("Modificador Implícito", "Implicit Modifier"),
    ("Modificador Único Vaal", "Unique Modifier"),
    ("Modificador Único", "Unique Modifier"),
    ("Melhoria de Corrupção", "Enchant Modifier"),
    ("Melhoria", "Enchant Modifier"),
    ("Profanado:", "Desecrated"),
    ("Rompido:", "Fractured"),
    ("Criou", "Crafted"),
)
_TIER_PT = re.compile(r"\(Nível:\s*(\d+)\)")
# Line tags: the pt client may keep them in English ("(augmented)" is); accept both.
LINE_TAGS = {
    "implícito": "implicit", "runa": "rune", "encantamento": "enchant", "criado": "crafted",
    "profanado": "desecrated", "rompido": "fractured",
}
_TAG_RE = re.compile(r"\s+\(([^()]+)\)\s*$")
_NUM_RE = re.compile(r"\d+(?:[.,]\d+)?")
_REDUCED = re.compile(r"\breduzid([oa]s?)\b")
_LEVEL_SUFFIX = re.compile(r"^(.*?)\s*\(Nível (\d+)\)$")

# Exiled Exchange 2 "craftable.category" -> English client Item Class
CLASS_OF = {
    "Body Armour": "Body Armours", "Helmet": "Helmets", "Gloves": "Gloves", "Boots": "Boots",
    "Shield": "Shields", "CrestShield": "Shields", "Targe": "Shields", "Focus": "Foci",
    "Buckler": "Bucklers", "Quiver": "Quivers", "Ring": "Rings", "Amulet": "Amulets",
    "Belt": "Belts", "Dagger": "Daggers", "One Hand Sword": "One Hand Swords",
    "One Hand Axe": "One Hand Axes", "One Hand Mace": "One Hand Maces",
    "Two Hand Sword": "Two Hand Swords", "Two Hand Axe": "Two Hand Axes",
    "Two Hand Mace": "Two Hand Maces", "Spear": "Spears", "Flail": "Flails",
    "Warstaff": "Quarterstaves", "Talisman": "Talismans", "Bow": "Bows", "Crossbow": "Crossbows",
    "Wand": "Wands", "Sceptre": "Sceptres", "Staff": "Staves", "Jewel": "Jewels",
    "Charm": "Charms", "Relic": "Relics", "Map": "Waystones", "Currency": "Stackable Currency",
    "Omen": "Stackable Currency", "UncutSkillGem": "Uncut Skill Gems",
}


def is_portuguese(text: str) -> bool:
    return (text or "").lstrip().startswith(PT_HEADS)


def _norm(text: str) -> str:
    """Same comparison key as trade.norm_stat: '+#% x' == '#% x', case and spaces ignored."""
    t = text.lower().replace("+#", "#").replace("−", "-")
    return " ".join(t.split())


class PtTranslator:
    def __init__(self, pt_stats: dict, en_stats: dict, ee2_items: Iterable[str]) -> None:
        # pt stat line -> (stat id, line number); explicit first so it wins ties.
        self._pt: dict[str, tuple[str, int]] = {}
        groups = sorted(pt_stats.get("result") or [], key=lambda g: g.get("id") != "explicit")
        for group in groups:
            for e in group.get("entries") or []:
                text, sid = e.get("text"), e.get("id")
                if isinstance(text, str) and isinstance(sid, str):
                    for i, line in enumerate(text.split("\n")):
                        self._pt.setdefault(_norm(line), (sid, i))
        self._en: dict[str, list[str]] = {}
        for group in en_stats.get("result") or []:
            for e in group.get("entries") or []:
                if isinstance(e.get("text"), str) and isinstance(e.get("id"), str):
                    self._en.setdefault(e["id"], e["text"].split("\n"))
        self._bases: dict[str, tuple[str, str]] = {}  # pt base -> (en base, category)
        self._uniques: dict[str, str] = {}
        self._names: dict[str, str] = {}  # currency, gems, other items
        for line in ee2_items:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            pt, en = d.get("name"), d.get("refName")
            if not isinstance(pt, str) or not isinstance(en, str):
                continue
            category = (d.get("craftable") or {}).get("category") or ""
            if d.get("namespace") == "UNIQUE":
                self._uniques.setdefault(pt, en)
            else:
                self._names.setdefault(pt, en)
                if category:
                    self._bases.setdefault(pt, (en, category))
        # longest first, so "Casaco de Rastreador Ágil Runiforjado" beats its shorter base
        self._base_list = sorted(self._bases, key=len, reverse=True)

    @property
    def ready(self) -> bool:
        return bool(self._pt and self._en and self._bases)

    # ----- names ----------------------------------------------------------------
    def base(self, pt: str) -> tuple[str, str] | None:
        """pt base type (exact, or inside a magic item's name) -> (English base, category)."""
        if pt in self._bases:
            return self._bases[pt]
        for name in self._base_list:
            if name in pt:
                return self._bases[name]
        return None

    def name(self, pt: str) -> str:
        """Currency, gem or other item name -> English ("Orbe Divino" -> "Divine Orb")."""
        if pt in self._names:
            return self._names[pt]
        m = _LEVEL_SUFFIX.match(pt)  # "Gema de Habilidade Bruta (Nível 19)"
        if m and m.group(1) in self._names:
            return f"{self._names[m.group(1)]} (Level {m.group(2)})"
        return pt

    # ----- mods ------------------------------------------------------------------
    def stat(self, line: str) -> str | None:
        """One pt mod line (ranges already removed) -> the English line, or None."""
        nums = _NUM_RE.findall(line)
        key = _norm(_NUM_RE.sub("#", line))
        inverted = False
        found = self._pt.get(key)
        if found is None and _REDUCED.search(key):
            found = self._pt.get(_REDUCED.sub(r"aumentad\1", key))
            inverted = found is not None
        if found is None:
            return None
        sid, i = found
        lines = self._en.get(sid)
        if not lines or i >= len(lines):
            return None
        en = lines[i].replace(" (Local)", "")
        if inverted:
            en = en.replace("increased", "reduced", 1)
        parts = en.split("#")
        if len(parts) - 1 != len(nums):
            return None
        out = parts[0]
        for n, rest in zip(nums, parts[1:]):
            out += n.replace(",", ".") + rest
        return out

    # ----- whole copy ------------------------------------------------------------
    def translate(self, text: str) -> str:
        """A pt clipboard copy as the English client would write it (best effort)."""
        blocks = text.replace("\r\n", "\n").split(SEP)
        out_blocks = [self._head(blocks[0])]
        after_ilvl = False
        for block in blocks[1:]:
            lines = [ln.strip() for ln in block.strip().split("\n") if ln.strip()]
            out = [self._line(ln, after_ilvl) for ln in lines]
            if any(ln.startswith("Nível do Item:") for ln in lines):
                after_ilvl = True
            out_blocks.append("\n".join(out))
        return f"\n{SEP}\n".join(out_blocks)

    def _head(self, block: str) -> str:
        cls, rarity, names = "", "", []
        for ln in (x.strip() for x in block.strip().split("\n")):
            if not ln:
                continue
            if ln.startswith("Classe do Item:"):
                cls = ln.split(":", 1)[1].strip()
            elif ln.startswith("Raridade:"):
                r = ln.split(":", 1)[1].strip()
                rarity = RARITY.get(r, r)
            else:
                names.append(ln)
        base_en, category = "", ""
        if names:
            found = self.base(names[-1]) if rarity in ("Rare", "Unique", "Magic", "Normal") else None
            if found:
                base_en, category = found
        if rarity == "Unique" and names:
            names = [self._uniques.get(names[0], names[0])] + ([base_en or names[1]] if len(names) > 1 else [])
        elif rarity == "Rare" and len(names) > 1:
            names = [names[0], base_en or names[1]]
        elif rarity in ("Magic", "Normal") and names:
            names = [base_en or names[0]]
        elif names:
            names = [self.name(names[0])] + names[1:]
        item_class = CLASS_OF.get(category, "") or cls
        if rarity == "Currency" and not category:
            item_class = "Stackable Currency"
        head = [f"Item Class: {item_class}", f"Rarity: {rarity}", *names]
        return "\n".join(head)

    def _line(self, ln: str, after_ilvl: bool) -> str:
        for pt, en in LABELS:
            if ln.startswith(pt):
                return en + ln[len(pt):]
        if ln in FLAGS:
            return FLAGS[ln]
        if _UNIDENTIFIED.match(ln):
            return "Unidentified"
        if ln.startswith("{") and ln.endswith("}"):
            for pt, en in HEADER_WORDS:
                ln = ln.replace(pt, en)
            return _TIER_PT.sub(r"(Tier: \1)", ln)
        if not after_ilvl:
            return ln
        body, tag = ln.replace(" (augmented)", ""), ""
        m = _TAG_RE.search(body)
        if m:
            word = m.group(1).strip().lower()
            if word in LINE_TAGS.values() or word in LINE_TAGS:
                tag = f" ({LINE_TAGS.get(word, word)})"
                body = body[: m.start()]
        body = _RANGE_RE.sub("", body).strip()
        en = self.stat(body)
        return (en or body) + tag
