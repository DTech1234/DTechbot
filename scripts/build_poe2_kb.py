"""Build the local PoE2 knowledge base from poe2db.tw (run once; re-run after a big patch).

    .venv\\Scripts\\python.exe scripts\\build_poe2_kb.py [--refresh]

Polite by design: one request at a time, a pause between requests, every download
cached in data/poe2/cache/ (a re-run only fetches what is missing; --refresh re-fetches).
poe2db.tw content is CC BY-NC-SA 3.0 (personal, non-commercial use, with attribution);
the game data is (c) Grinding Gear Games. Keep data/ private (it is gitignored).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import poe2db  # noqa: E402

OUT_DIR = ROOT / "data" / "poe2"
CACHE = OUT_DIR / "cache"
USER_AGENT = "DTechBot-personal/0.1 (personal non-commercial Twitch companion; slow one-off crawl)"
DELAY_S = 1.5

LIST_PAGES = {  # page -> kind of its cards
    "Unique_item": "unique",
    "Keystone": "keystone",
    "Notable": "notable",
    "Lineage_Supports": "lineage support gem",
    # Crafting and endgame maps
    "Stackable_Currency": "currency",
    "Essence": "currency",
    "Omen": "omen",
    "Rune": "rune",
    "Tablet": "tablet",
    "Waystones": "map",
}
GEM_PAGES = {
    "Skill_Gems": "skill gem",
    "Spirit_Gems": "spirit gem",
    "Support_Gems": "support gem",
}


class Fetcher:
    def __init__(self, refresh: bool) -> None:
        self.refresh = refresh
        self.downloads = 0
        self._last = 0.0

    def get(self, url: str) -> str | None:
        path = CACHE / (hashlib.sha1(url.encode()).hexdigest() + ".html")
        if path.exists() and not self.refresh:
            return path.read_text(encoding="utf-8")
        wait = DELAY_S - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                text = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            if exc.code in (403, 429):
                sys.exit(f"poe2db answered HTTP {exc.code}: stopping (try again much later).")
            print(f"  ! HTTP {exc.code} for {url}")
            return None
        except (urllib.error.URLError, TimeoutError) as exc:
            print(f"  ! {type(exc).__name__} for {url}")
            return None
        self.downloads += 1
        path.write_text(text, encoding="utf-8")
        return text


def page_url(page: str) -> str:
    return f"{poe2db.BASE_URL}/us/{page}"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--refresh", action="store_true", help="re-download everything")
    args = ap.parse_args()
    CACHE.mkdir(parents=True, exist_ok=True)
    f = Fetcher(args.refresh)
    entries: list[dict] = []
    names: set[tuple[str, str]] = set()

    def add(name: str, kind: str, text: str, url: str) -> None:
        key = (name.casefold(), kind)
        if key in names:
            return
        names.add(key)
        entries.append({"name": name, "kind": kind, "text": text, "url": url})

    home = f.get(f"{poe2db.BASE_URL}/us/") or ""
    version = poe2db.page_version(home)
    print(f"poe2db game version: {version or '?'}")

    for page, kind in LIST_PAGES.items():
        html = f.get(page_url(page))
        cards = poe2db.parse_cards(html) if html else []
        print(f"{page}: {len(cards)} entries")
        for name, text in cards:
            add(name, kind, text, page_url(page))

    asc_page = f.get(page_url("Ascendancy_class")) or ""
    ascendancies = poe2db.ascendancy_links(asc_page)
    print(f"Ascendancies: {len(ascendancies)}")
    for base, asc in ascendancies:
        url = page_url(asc.replace(" ", "_"))
        html = f.get(url)
        parsed = poe2db.parse_ascendancy(html, asc, base) if html else None
        if parsed:
            add(parsed[0], "ascendancy", parsed[1], url)

    for page, kind in GEM_PAGES.items():
        html = f.get(page_url(page)) or ""
        links = poe2db.gem_links(html)
        print(f"{page}: {len(links)} gems (tooltips cached: "
              f"{sum((CACHE / (hashlib.sha1(h.encode()).hexdigest() + '.html')).exists() for _, _, h in links)})")
        for i, (name, href, hover) in enumerate(links, 1):
            tip = f.get(hover)
            parsed = poe2db.parse_hover(tip) if tip else None
            if parsed:
                add(parsed[0], kind, parsed[1], poe2db.BASE_URL + href)
            if i % 100 == 0:
                print(f"  {page}: {i}/{len(links)}")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with (OUT_DIR / "kb.jsonl").open("w", encoding="utf-8") as out:
        for e in entries:
            out.write(json.dumps(e, ensure_ascii=False) + "\n")
    counts: dict[str, int] = {}
    for e in entries:
        counts[e["kind"]] = counts.get(e["kind"], 0) + 1
    meta = {
        "source": "poe2db.tw",
        "license": "CC BY-NC-SA 3.0 (game content (c) Grinding Gear Games)",
        "game_version": version,
        "built": dt.date.today().isoformat(),
        "counts": counts,
    }
    (OUT_DIR / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"Done: {len(entries)} entries {counts}; {f.downloads} downloads -> {OUT_DIR / 'kb.jsonl'}")


if __name__ == "__main__":
    main()
