"""Local PoE2 knowledge base (poe2db snapshot in data/poe2/kb.jsonl).

Two lookups, both offline and free:
- `find(text)`: game names mentioned in free text (the streamer's words, which the
  voice transcription garbles), matched exactly or fuzzily.
- `search(query)`: keyword ranking (BM25) over names and texts, for the English
  terms the model writes after <SEARCH>.
Never raises on lookups; `load()` returns None when the KB hasn't been built yet.
"""
from __future__ import annotations

import difflib
import json
import logging
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

DEFAULT_DIR = Path(__file__).resolve().parent.parent / "data" / "poe2"

# Words that are also names of small game things: never matched alone (too common in talk).
_COMMON = frozenset(
    """
    build boss loot drop item items map mapa chat live stream skill skills gem gema gemas
    support suporte spirit life vida mana armour armor evasion energy shield damage dano
    fire cold lightning chaos physical minion minions totem curse herald bow spear sword
    mace staff wand quiver ring amulet belt boots gloves helmet jewel charm flask rune
    runes passive tree arvore poe exile path level nivel quest act ato area zone strength
    dexterity intelligence str dex int fury rage focus clarity vitality grace precision
    sorcery warcry banner aura buff time
    """.split()
)
# Function words dropped from keyword queries (English and Portuguese).
_STOP = frozenset(
    """
    a an the of to in on for with and or is are be by as at it this that what which how
    o os as um uma de do da dos das no na nos nas em pra para por com e ou que qual quais
    como onde quando se eu voce meu minha isso esse essa tem ter vale melhor
    """.split()
)


def normalize(text: str) -> str:
    """casefold, no accents, no apostrophes, words separated by single spaces."""
    t = unicodedata.normalize("NFKD", text.casefold())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"['’`]", "", t)
    return " ".join(re.findall(r"[a-z0-9]+", t))


@dataclass(frozen=True, slots=True)
class Entry:
    name: str
    kind: str
    text: str
    url: str = ""


class NameIndex:
    """Find known names (exact or close) inside a sentence."""

    def __init__(
        self,
        names: list[str],
        *,
        aliases: dict[str, str] | None = None,
        short_ok: set[str] | frozenset[str] = frozenset(),
        min_ratio: float = 0.86,
    ) -> None:
        self._min_ratio = min_ratio
        self._short_ok = {normalize(n) for n in short_ok}  # e.g. "Lich": short but specific
        self._exact: dict[str, str] = {}
        self._by_len: dict[int, list[str]] = {}
        pairs = [(n, n) for n in names] + list((aliases or {}).items())
        for alias, name in pairs:
            key = normalize(alias)
            if not key or key in self._exact:
                continue
            self._exact[key] = name
            self._by_len.setdefault(len(key.split()), []).append(key)
        self._max_tokens = min(6, max(self._by_len, default=1))

    def find(self, text: str, limit: int = 5) -> list[str]:
        """Names in `text`, longest matches first, without overlaps."""
        tokens = normalize(text).split()
        used = [False] * len(tokens)
        hits: list[str] = []

        def take(i: int, n: int, key: str) -> None:
            for j in range(i, i + n):
                used[j] = True
            name = self._exact[key]
            if name not in hits:
                hits.append(name)

        for fuzzy in (False, True):
            for n in range(self._max_tokens, 0, -1):
                if fuzzy and n == 1:
                    continue  # one fuzzy word matches too many things
                for i in range(len(tokens) - n + 1):
                    if any(used[i:i + n]):
                        continue
                    window = " ".join(tokens[i:i + n])
                    if n == 1 and window not in self._short_ok and (
                        len(window) < 5 or window in _COMMON
                    ):
                        continue
                    if not fuzzy:
                        if window in self._exact:
                            take(i, n, window)
                        continue
                    key = self._closest(window, n)
                    if key is not None:
                        take(i, n, key)
                    if len(hits) >= limit:
                        return hits
        return hits[:limit]

    def _closest(self, window: str, n: int) -> str | None:
        if len(window) < 6:
            return None
        best, best_ratio = None, self._min_ratio
        matcher = difflib.SequenceMatcher(autojunk=False)
        matcher.set_seq2(window)
        size = len(window)
        for key in self._by_len.get(n, ()):
            if abs(len(key) - size) > size * 0.25:
                continue
            matcher.set_seq1(key)
            if matcher.real_quick_ratio() < best_ratio or matcher.quick_ratio() < best_ratio:
                continue
            ratio = matcher.ratio()
            if ratio >= best_ratio:
                best, best_ratio = key, ratio
        return best


_ASC_OF_RE = re.compile(r"^Ascendancy of the (\w[\w ]*?)\.")
_SUPPORT_Q_RE = re.compile(r"\b(suport\w*|support\w*|link\w*|gemas?)\b", re.IGNORECASE)
# Tags too broad to say a support fits a skill.
_WEAK_TAGS = frozenset({"Support", "Physical", "Fire", "Cold", "Lightning", "Chaos", "Duration", "AoE"})


def _tags(entry: Entry) -> set[str]:
    """Gem tags: the 2nd and 3rd ' | ' pieces ('Minion' / 'Physical, Duration, Undead')."""
    pieces = entry.text.split(" | ")[1:3]
    out: set[str] = set()
    for p in pieces:
        if ":" in p:
            break
        out.update(t.strip() for t in p.split(",") if t.strip())
    return out


def _with_classes(entries: list[Entry]) -> list[Entry]:
    """Add one entry per base class listing its ascendancies (poe2db has no such card)."""
    by_class: dict[str, list[str]] = {}
    for e in entries:
        if e.kind == "ascendancy":
            m = _ASC_OF_RE.match(e.text)
            if m:
                by_class.setdefault(m.group(1), []).append(e.name)
    names = {e.name for e in entries}
    extra = [
        Entry(base, "class", f"{base} (base class). Ascendancies: {', '.join(ascs)}")
        for base, ascs in by_class.items()
        if base not in names
    ]
    return entries + extra


def _pt_names(folder: Path) -> dict[str, str]:
    """Portuguese game client names -> English (Exiled Exchange 2's list, cached by trade.py)."""
    out: dict[str, str] = {}
    try:
        with (folder / "items_pt.ndjson").open(encoding="utf-8") as f:
            for line in f:
                d = json.loads(line)
                if isinstance(d.get("name"), str) and isinstance(d.get("refName"), str):
                    out.setdefault(d["name"], d["refName"])
    except (OSError, ValueError):
        pass  # not downloaded yet: English names only
    return out


class KnowledgeBase:
    def __init__(
        self, entries: list[Entry], meta: dict | None = None, aliases: dict[str, str] | None = None
    ) -> None:
        entries = _with_classes(entries)
        self.entries = entries
        self.meta = meta or {}
        self._by_name: dict[str, list[int]] = {}
        for i, e in enumerate(entries):
            self._by_name.setdefault(e.name, []).append(i)
        self.names = NameIndex(
            list(self._by_name),
            aliases={pt: en for pt, en in (aliases or {}).items() if en in self._by_name},
            short_ok={e.name for e in entries if e.kind in ("ascendancy", "class")},
        )
        # BM25 index; names count three times so "Raise Zombie" ranks its own gem first.
        self._tf: list[Counter[str]] = []
        df: Counter[str] = Counter()
        for e in entries:
            name_tokens = normalize(e.name).split()
            tf = Counter(normalize(e.text).split())
            for t in name_tokens:
                tf[t] += 3
            self._tf.append(tf)
            df.update(tf.keys())
        n = max(1, len(entries))
        self._idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}
        self._avg_len = sum(sum(tf.values()) for tf in self._tf) / n if self._tf else 1.0

    @classmethod
    def load(cls, folder: Path = DEFAULT_DIR) -> "KnowledgeBase | None":
        path = folder / "kb.jsonl"
        if not path.exists():
            return None
        entries: list[Entry] = []
        try:
            with path.open(encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        d = json.loads(line)
                        entries.append(Entry(d["name"], d["kind"], d["text"], d.get("url", "")))
            meta_path = folder / "meta.json"
            meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
        except (OSError, ValueError, KeyError) as exc:
            log.warning("PoE2 knowledge base unreadable (%s): rebuild it", type(exc).__name__)
            return None
        return cls(entries, meta, _pt_names(folder)) if entries else None

    @property
    def label(self) -> str:
        """'versão 1.0.0C, de 2026-12-21' for the prompt."""
        version = self.meta.get("game_version") or "?"
        built = self.meta.get("built") or "?"
        return f"versão do jogo {version}, dados de {built}"

    def get(self, name: str) -> list[Entry]:
        return [self.entries[i] for i in self._by_name.get(name, ())]

    def find(self, text: str, limit: int = 4) -> list[Entry]:
        out: list[Entry] = []
        for name in self.names.find(text, limit=limit):
            out.extend(self.get(name))
        return out[:limit]

    def search(self, query: str, limit: int = 4) -> list[Entry]:
        terms = [t for t in normalize(query).split() if t not in _STOP and len(t) > 1]
        if not terms:
            return []
        k1, b = 1.2, 0.75
        scores: list[tuple[float, int]] = []
        for i, tf in enumerate(self._tf):
            length = sum(tf.values())
            s = 0.0
            for t in terms:
                f = tf.get(t)
                if f:
                    s += self._idf[t] * f * (k1 + 1) / (f + k1 * (1 - b + b * length / self._avg_len))
            if s > 0:
                scores.append((s, i))
        scores.sort(reverse=True)
        return [self.entries[i] for _, i in scores[:limit]]

    def supports_for(self, skill: Entry, limit: int = 30) -> list[Entry]:
        """Support gems sharing a meaningful tag with `skill` (best overlap first)."""
        wanted = _tags(skill) - _WEAK_TAGS
        if not wanted:
            return []
        scored = []
        for e in self.entries:
            if e.kind not in ("support gem", "lineage support gem"):
                continue
            common = (_tags(e) - _WEAK_TAGS) & wanted
            if common:
                scored.append((-len(common), e.name, e))
        scored.sort(key=lambda t: (t[0], t[1]))
        out: list[Entry] = []
        for _, name, e in scored:
            if all(o.name != name for o in out):  # lineage gems are listed twice on poe2db
                out.append(e)
        return out[:limit]

    def context(self, text: str, query: str | None = None, max_chars: int = 2400) -> str | None:
        """Plain-text digest of the entries that fit `text` (and `query`), or None."""
        picked: list[Entry] = []
        for e in self.find(text) + (self.find(query) + self.search(query) if query else []):
            if e not in picked:
                picked.append(e)
            if e.kind == "class":  # "witch ascendancies?": bring the ascendancies along
                for asc in e.text.split("Ascendancies: ", 1)[-1].split(", "):
                    for a in self.get(asc):
                        if a not in picked:
                            picked.append(a)
        if not picked:
            return None
        supports = ""
        if _SUPPORT_Q_RE.search(f"{text} {query or ''}"):
            skill = next((e for e in picked if e.kind in ("skill gem", "spirit gem")), None)
            fits = self.supports_for(skill) if skill else []
            if fits:
                supports = (
                    f"Gemas de suporte do PoE2 com tags em comum com {skill.name} "
                    f"({', '.join(sorted(_tags(skill)))}): "
                    + "; ".join(f"{e.name} ({', '.join(sorted(_tags(e) - {'Support'}))})" for e in fits)
                )
                max_chars -= len(supports) + 1
        per_entry = max(300, max_chars // min(len(picked), 5))
        parts: list[str] = [supports] if supports else []
        used = 0
        for e in picked:
            line = f"[{e.kind}] {e.name}: {_shorten(e.text, per_entry)}"
            if used + len(line) > max_chars:
                break
            parts.append(line)
            used += len(line) + 1
        return "\n".join(parts) or None


def _shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"


def is_poe2(game: str | None) -> bool:
    """Is the Twitch category Path of Exile 2?"""
    if not game:
        return False
    g = normalize(game)
    return "path of exile 2" in g or g in ("poe 2", "poe2")
