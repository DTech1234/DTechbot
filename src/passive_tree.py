"""The official PoE2 passive tree (github.com/grindinggear/poe2-skilltree-export, data.json).

Each node: numeric key (the id Path of Building uses), "id" (the PassiveSkills id that
in-game .build files use, e.g. "AscendancyWitch1Notable2"), name, stats, flags
(isNotable, isKeystone, ascendancyId, classStartIndex...) and links ("out"/"in").

`plan` turns "where I am" + "where the guide goes" into the order to take the missing
passives: a breadth-first walk from the allocated ones, so every step is next to
something already taken.
"""
from __future__ import annotations

import json
from collections import deque
from dataclasses import dataclass
from pathlib import Path

TREE_URL = "https://raw.githubusercontent.com/grindinggear/poe2-skilltree-export/main/data.json"
# Quest passive points by character level, if the campaign quests were done
# (PathOfBuilding-PoE2 Build.lua acts table).
QUEST_POINTS = ((65, 24), (61, 20), (54, 16), (46, 12), (33, 8), (16, 4))


@dataclass(frozen=True, slots=True)
class Node:
    skill: int
    id: str
    name: str
    stats: tuple[str, ...]
    notable: bool = False
    keystone: bool = False
    ascendancy: str = ""  # e.g. "Witch1"
    start: bool = False  # class or ascendancy start: free, never "taken"
    mastery: bool = False
    free: bool = False  # costs no point (1.0 "isFree" nodes: tattoos, Karui skulls...)
    grants: int = 0  # passive points it gives (some ascendancy nodes)

    @property
    def kind(self) -> str:
        if self.keystone:
            return "keystone"
        if self.notable:
            return "notable"
        return "pequena"


@dataclass(slots=True)
class Plan:
    add: list[int]  # missing passives, in an order that can be taken
    refund: list[int]  # taken but not in the guide
    unreachable: int = 0


def passive_points(level: int) -> int:
    """Main-tree points at ``level`` (level ups + campaign quest points)."""
    quest = next((q for lv, q in QUEST_POINTS if level >= lv), 0)
    return max(0, level - 1) + quest


def _int(value: object) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


class PassiveTree:
    def __init__(self, data: dict) -> None:
        self.nodes: dict[int, Node] = {}
        self._links: dict[int, set[int]] = {}
        self.ascendancies: dict[str, str] = {}  # "Infernalist" -> "Witch1"
        for cls in data.get("classes") or []:
            for a in cls.get("ascendancies") or []:
                if a.get("id") and a.get("name"):
                    self.ascendancies[str(a["name"])] = str(a["id"])
        for key, n in (data.get("nodes") or {}).items():
            if not str(key).isdigit() or not n.get("id"):
                continue
            skill = int(key)
            self.nodes[skill] = Node(
                skill=skill,
                id=str(n["id"]),
                name=str(n.get("name") or ""),
                stats=tuple(str(s) for s in n.get("stats") or ()),
                notable=bool(n.get("isNotable")),
                keystone=bool(n.get("isKeystone")),
                ascendancy=str(n.get("ascendancyId") or ""),
                start=bool(n.get("isAscendancyStart")) or "classStartIndex" in n,
                mastery=bool(n.get("isMastery")),
                free=bool(n.get("isFree")),
                grants=_int(n.get("grantedPassivePoints")),
            )
            links = self._links.setdefault(skill, set())
            for other in list(n.get("out") or []) + list(n.get("in") or []):
                if str(other).isdigit():
                    links.add(int(other))
                    self._links.setdefault(int(other), set()).add(skill)

    @classmethod
    def load(cls, path: Path) -> "PassiveTree | None":
        try:
            return cls(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return None

    def ascendancy_id(self, name: str) -> str:
        return self.ascendancies.get(name, "")

    def plan(self, current: set[int], target: set[int]) -> Plan:
        """Order the guide's missing passives so each one touches what's already taken."""
        known = {n for n in target if n in self.nodes}
        have = {n for n in current if n in self.nodes}
        # Class and ascendancy starts are free: walking starts from them too.
        seeds = have | {n for n in known if self.nodes[n].start}
        missing = known - have
        order: list[int] = []
        seen = set(seeds)
        queue = deque(sorted(seeds))
        while queue:
            node = queue.popleft()
            for nxt in sorted(self._links.get(node, ())):
                if nxt in missing and nxt not in seen:
                    seen.add(nxt)
                    order.append(nxt)
                    queue.append(nxt)
        # Main tree first, ascendancy after: their points come from different places
        # (levels and quests vs. the Trials), so they never compete.
        order = [n for n in order if not self.nodes[n].start]
        order.sort(key=lambda n: bool(self.nodes[n].ascendancy))
        rest = [n for n in sorted(missing - seen) if not self.nodes[n].start]
        refund = sorted(n for n in have - known if not self.nodes[n].start and not self.nodes[n].free)
        return Plan(order + rest, refund, len(rest))

    def main_points_used(self, nodes: set[int], weapon_set: set[int] = frozenset()) -> int:
        """Main-tree points spent: free nodes and weapon-set nodes don't count (as in PoB2)."""
        return sum(
            1 for n in nodes - weapon_set
            if n in self.nodes and not self.nodes[n].start
            and not self.nodes[n].ascendancy and not self.nodes[n].free
        )

    def granted_points(self, nodes: set[int]) -> int:
        """Extra passive points from taken nodes ("Grants 1 Passive Skill Point")."""
        return sum(self.nodes[n].grants for n in nodes if n in self.nodes)

    def describe(self, nodes: list[int], limit: int = 8) -> str:
        """'Spell Damage, Intelligence x2 → Notable "Wither Away" (stats)...' for chat or the coach."""
        parts: list[str] = []
        smalls: list[str] = []

        def flush() -> None:
            if smalls:
                counts: dict[str, int] = {}
                for s in smalls:
                    counts[s] = counts.get(s, 0) + 1
                parts.append(", ".join(f"{k} x{v}" if v > 1 else k for k, v in counts.items()))
                smalls.clear()

        shown = 0
        for skill in nodes:
            node = self.nodes.get(skill)
            if node is None or node.mastery:
                continue
            if shown >= limit:
                break
            shown += 1
            if node.notable or node.keystone:
                flush()
                label = "Keystone" if node.keystone else "Notable"
                where = " (ascendência)" if node.ascendancy else ""
                parts.append(f'{label} "{node.name}"{where}')
            else:
                smalls.append(node.name or "?")
        flush()
        return " → ".join(parts)
