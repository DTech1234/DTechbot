"""Path of Building 2 build codes: what the streamer copies with "Export > Copy".

A code is the build's XML, zlib-compressed and base64-encoded with "-" and "_" in
place of "+" and "/" (PathOfBuilding-PoE2 ImportTab.lua). The XML root is
<PathOfBuilding2>; <Build level className ascendClassName>; <Tree activeSpec> holds one
<Spec title nodes="1,2,3"> per passive tree (guides often have one per level range;
node numbers are the official tree export's node ids); <Skills> holds the gems
(<Gem nameSpec gemId ...>, gemId = "Metadata/Items/Gems/...", what .build files use).

Pure functions, no I/O.
"""
from __future__ import annotations

import base64
import re
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass, field

_CODE_RE = re.compile(r"^[A-Za-z0-9_\-+/=]{80,}$")
_LEVEL_RE = re.compile(r"(?<!\d)(\d{1,3})(?!\d)")
MAX_CODE_CHARS = 2_000_000


@dataclass(slots=True)
class TreeSpec:
    title: str
    nodes: set[int]
    level: int | None = None  # from a title like "Level 60" / "Lv 60" / "60"
    weapon_set: set[int] = field(default_factory=set)  # paid with weapon-set points


@dataclass(slots=True)
class SkillGroup:
    label: str
    gems: list[tuple[str, str, bool]]  # (name, gemId, is_support)

    @property
    def main(self) -> str:
        actives = [n for n, _, sup in self.gems if not sup]
        return actives[0] if actives else (self.label or "?")


@dataclass(slots=True)
class PobBuild:
    level: int = 1
    class_name: str = ""
    ascendancy: str = ""
    specs: list[TreeSpec] = field(default_factory=list)
    active: int = 0  # index into specs
    skills: list[SkillGroup] = field(default_factory=list)
    gear: dict[str, str] = field(default_factory=dict)  # slot ("Amulet", "Weapon 1"...) -> PoB item text
    minions: bool = False  # some skill (gem, passive or item) summons minions
    stats: dict[str, float] = field(default_factory=dict)  # PoB's <PlayerStat>: Life, LightningResist...

    @property
    def tree(self) -> TreeSpec | None:
        if not self.specs:
            return None
        return self.specs[min(self.active, len(self.specs) - 1)]

    def short(self) -> str:
        who = self.ascendancy or self.class_name or "?"
        n = len(self.tree.nodes) if self.tree else 0
        return f"{who} nível {self.level} ({n} passivas)"

    def spec_for_level(self, level: int) -> TreeSpec | None:
        """The guide tree to aim for at ``level``: the first one meant for a higher level.

        Only when every tree has a level in its title; otherwise the active tree."""
        if len(self.specs) > 1 and all(s.level is not None for s in self.specs):
            ordered = sorted(self.specs, key=lambda s: s.level or 0)
            for spec in ordered:
                if (spec.level or 0) > level:
                    return spec
            return ordered[-1]
        return self.tree


def decode_code(text: str) -> str | None:
    """A PoB code -> its XML text, or None if ``text`` isn't one."""
    code = "".join((text or "").split())
    if len(code) > MAX_CODE_CHARS or not _CODE_RE.match(code):
        return None
    raw = code.replace("-", "+").replace("_", "/")
    raw += "=" * (-len(raw) % 4)
    try:
        data = base64.b64decode(raw, validate=False)
    except ValueError:
        return None
    for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
        try:
            xml = zlib.decompress(data, wbits).decode("utf-8", "replace")
        except zlib.error:
            continue
        if "<PathOfBuilding" in xml[:500]:
            return xml
    return None


def looks_like_pob(text: str) -> bool:
    return decode_code(text) is not None


def parse_build(xml: str) -> PobBuild | None:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return None
    if not root.tag.startswith("PathOfBuilding"):
        return None
    out = PobBuild()
    b = root.find("Build")
    if b is not None:
        try:
            out.level = max(1, min(100, int(b.get("level", "1"))))
        except ValueError:
            pass
        out.class_name = b.get("className", "")
        out.ascendancy = b.get("ascendClassName", "")
        if out.ascendancy == "None":
            out.ascendancy = ""
        for st in b.findall("PlayerStat"):
            try:
                out.stats[st.get("stat", "")] = float(st.get("value", ""))
            except ValueError:
                pass
    tree = root.find("Tree")
    if tree is not None:
        for spec in tree.findall("Spec"):
            nodes = {int(n) for n in re.findall(r"\d+", spec.get("nodes", ""))}
            title = spec.get("title", "")
            m = _LEVEL_RE.search(title)
            weapon: set[int] = set()
            for child in spec:
                if child.tag.startswith("WeaponSet"):
                    weapon |= {int(n) for n in re.findall(r"\d+", child.get("nodes", ""))}
            out.specs.append(TreeSpec(title, nodes, int(m.group(1)) if m else None, weapon & nodes))
        try:
            out.active = max(0, int(tree.get("activeSpec", "1")) - 1)
        except ValueError:
            out.active = 0
    skills = root.find("Skills")
    if skills is not None:
        for skill in skills.iter("Skill"):
            if skill.get("enabled", "true") == "false":
                continue
            if any(g.get("skillMinion") for g in skill.findall("Gem")):
                out.minions = True
            # Skills granted by a passive or an item ("Tree:17754") aren't gems to socket.
            if ":" in skill.get("source", ""):
                continue
            gems = []
            for gem in skill.findall("Gem"):
                if gem.get("enabled", "true") == "false":
                    continue
                gem_id = gem.get("gemId", "")
                name = gem.get("nameSpec", "") or gem_id.rsplit("/", 1)[-1]
                gems.append((name, gem_id, "Support" in gem_id or "Support" in gem.get("skillId", "")))
            if gems:
                out.skills.append(SkillGroup(skill.get("label", ""), gems))
    out.gear = _gear(root.find("Items"))
    return out


def _gear(items: ET.Element | None) -> dict[str, str]:
    """Equipped item texts of the active item set, by slot name."""
    if items is None:
        return {}
    texts = {i.get("id", ""): (i.text or "") for i in items.findall("Item")}
    sets = items.findall("ItemSet")
    active = next((s for s in sets if s.get("id") == items.get("activeItemSet", "1")), None)
    holder = active if active is not None else (sets[0] if sets else items)
    gear: dict[str, str] = {}
    for slot in holder.findall("Slot"):
        text = texts.get(slot.get("itemId", "0"), "").strip()
        if text and slot.get("name"):
            gear[slot.get("name", "")] = text
    return gear


def read_code(text: str) -> PobBuild | None:
    xml = decode_code(text)
    return parse_build(xml) if xml else None
