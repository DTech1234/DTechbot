"""Parsers for poe2db.tw pages (PoE2 game data, CC BY-NC-SA 3.0; game content (c) GGG).

Pure functions: HTML in, (name, text) out. The crawler is scripts/build_poe2_kb.py.
"""
from __future__ import annotations

import html as _html
import re

BASE_URL = "https://poe2db.tw"

_SCRIPT_RE = re.compile(r"<(script|style)\b.*?</\1>", re.IGNORECASE | re.DOTALL)
# Internal stat ids shown collapsed on poe2db ("bone cone angle [40]"): noise for the bot.
_HIDDEN_RE = re.compile(r'<span class="secondary collapse">.*?</span>', re.DOTALL)
_BLOCK_TAG_RE = re.compile(r"<(?:br|/div|/li|/tr|/h\d|/p)\b[^>]*>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
_LINK_RE = re.compile(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL)
_HOVER_LINK_RE = re.compile(
    r'<a\b[^>]*data-hover="([^"]+)"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL
)
# "mana globe is lava [1]", "max demon form stacks [10]": internal stats, lowercase + [n]
_STAT_ID_RE = re.compile(r"^[a-z][a-z0-9 _%+\-]*\[[-\d,. ]+\]$")
_MINOR_NODE_RE = re.compile(r"^(?:Minions (?:deal|have|Revive) )?[\d.]+% [\w ]+$")
_TITLE_RE = re.compile(r"<title>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_VERSION_RE = re.compile(r"Version\s+(\d+\.\d+(?:\.\d+)?[A-Za-z]?)")


def clean_text(fragment: str) -> str:
    """HTML fragment -> one line of plain text ('(8 — 10)' ranges kept)."""
    x = _SCRIPT_RE.sub(" ", fragment)
    x = _HIDDEN_RE.sub(" ", x)
    x = _BLOCK_TAG_RE.sub(" | ", x)
    x = _html.unescape(_TAG_RE.sub(" ", x))
    x = re.sub(r"\s+", " ", x)
    x = re.sub(r"\s+([,.%)])", r"\1", x)
    x = re.sub(r"\(\s+", "(", x)
    x = re.sub(r"(\s*\|\s*)+", " | ", x)
    pieces = [p for p in x.split(" | ") if not _STAT_ID_RE.match(p.strip())]
    return " | ".join(pieces).strip(" |")


def _body(page: str) -> str:
    """The page without its footer (license and site links)."""
    cut = len(page)
    for marker in ("Wikis Content is available", "<footer"):
        i = page.find(marker)
        if i != -1:
            cut = min(cut, i)
    return page[:cut]


# Base classes listed on the Ascendancy_class page (cards after them are nodes, not classes).
BASE_CLASSES = (
    "Ranger", "Huntress", "Shadow", "Monk", "Witch", "Sorceress", "Warrior",
    "Duelist", "Mercenary", "Druid", "Marauder", "Templar",
)


def _link_text(fragment: str) -> str:
    return clean_text(fragment).replace(" | ", " ").strip()


def parse_cards(page: str) -> list[tuple[str, str]]:
    """Entries of a poe2db list page (each `<div class="col">` card): (name, text).

    The name is the first link with text. Duplicate names keep the first card.
    """
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for block in _body(page).split('<div class="col">')[1:]:
        if block.lstrip().startswith('<div class="card name-value'):
            continue  # metadata cards (ids, hashes, tags)
        name = ""
        unique = re.search(r'<span class="uniqueName">(.*?)</span>', block, re.DOTALL)
        if unique:
            name = _link_text(unique.group(1))
        if not name:
            for _, label in _LINK_RE.findall(block):
                name = _link_text(label)
                if name:
                    break
        text = clean_text(block)
        if not name or not text or name.casefold() in seen:
            continue
        seen.add(name.casefold())
        out.append((name, text))
    return out


def gem_links(page: str) -> list[tuple[str, str, str]]:
    """(name, page path, hover URL) for every gem linked on a gem list page."""
    out: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for hover, href, label in _HOVER_LINK_RE.findall(page):
        name = _link_text(label)
        if not name or not href.startswith("/us/") or href in seen:
            continue
        seen.add(href)
        out.append((name, href, hover_url(hover)))
    return out


def hover_url(hover: str) -> str:
    """poe2db data-hover attribute -> absolute URL of the small tooltip HTML."""
    hover = _html.unescape(hover)
    if hover.startswith("http"):
        return hover
    if hover.startswith("?"):
        return f"{BASE_URL}/us/hover{hover}"
    return f"{BASE_URL}/{hover.lstrip('/')}"


def parse_hover(fragment: str) -> tuple[str, str] | None:
    """A tooltip (gem, item) -> (name, text)."""
    m = re.search(r'<div class="itemName[^"]*">(.*?)</div>', fragment, re.DOTALL)
    name = _link_text(m.group(1)) if m else ""
    text = clean_text(fragment)
    text = re.sub(r"\s*\|?\s*Skills can be managed in the Skills Panel\.?", "", text)
    if not name or not text:
        return None
    return name, text


def ascendancy_links(page: str) -> list[tuple[str, str]]:
    """(class, ascendancy) pairs from the Ascendancy_class page cards."""
    out: list[tuple[str, str]] = []
    for block in _body(page).split('<div class="col">')[1:]:
        names = [_link_text(label) for _, label in _LINK_RE.findall(block)]
        names = [n for n in names if n]
        if len(names) >= 2 and names[0] in BASE_CLASSES:
            base = names[0]
            out.extend((base, asc) for asc in names[1:] if asc != base)
    seen: set[str] = set()
    return [(b, a) for b, a in out if not (a in seen or seen.add(a))]


def parse_ascendancy(page: str, name: str, base_class: str) -> tuple[str, str] | None:
    """All nodes of one ascendancy page merged into one entry."""
    nodes: list[str] = []
    minor: list[str] = []
    noise = re.compile(
        rf"\s*\|?\s*Ascendancy:\s*{re.escape(name)}\s*\|?\s*Character:\s*{re.escape(base_class)}\s*\|?\s*",
        re.IGNORECASE,
    )
    seen: set[str] = set()
    for node_name, text in parse_cards(page):
        body = noise.sub(" | ", text).strip(" |")
        if body.casefold().startswith(node_name.casefold()):
            body = body[len(node_name):].strip(" |:")
        if node_name.casefold() == name.casefold() and not body:
            continue
        line = f"{node_name}: {body}" if body else node_name
        if line.casefold() in seen:
            continue
        seen.add(line.casefold())
        # Small "+3% Life" nodes go last, so a shortened entry keeps the notables.
        (minor if _MINOR_NODE_RE.match(body) else nodes).append(line)
    if not nodes and not minor:
        return None
    text = f"Ascendancy of the {base_class}. Notables: " + " || ".join(nodes)
    if minor:
        text += " || Small nodes: " + "; ".join(minor)
    return name, text


def page_version(page: str) -> str:
    """Latest 'Version x.y.z' named on the poe2db home page ('' if none)."""
    versions = _VERSION_RE.findall(page)
    return max(versions, key=_version_key) if versions else ""


def _version_key(v: str) -> tuple:
    nums = re.findall(r"\d+", v)
    letter = v[-1] if v[-1].isalpha() else ""
    return tuple(int(n) for n in nums) + (letter,)


def page_title(page: str) -> str:
    m = _TITLE_RE.search(page)
    return clean_text(m.group(1)).split(" - ")[0] if m else ""
