"""Trade searches for the streamer's gear: one link per slot, up to their level.

"dtechbot, procura equipamento" runs a few searches on the official trade site (one
POST each, following its rate limits) and writes data/builds/equipamento.html with a
link per slot, then opens it in the browser on the streamer's PC. Links never go to
the Twitch chat (the output filter drops links there anyway).

The searches follow the build: a minion build wants minion levels and Spirit (more and
stronger minions), and every build wants life and resistances (not dying in seconds).
Values scale down below level 70 so a low-level character still finds items.
Stat ids are the trade site's (/api/trade2/data/stats); where two ids share a text
("# to Spirit" exists twice) both go in a "count" group, which works as "either".
"""
from __future__ import annotations

import html
import logging
import re
import webbrowser
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from src.pob import PobBuild
from src.trade import LISTING_STATUS

log = logging.getLogger(__name__)

TRADE_PAGE = "https://www.pathofexile.com/trade2/search/poe2"

MINION_LEVELS = ["explicit.stat_2162097452"]  # +# to Level of all Minion Skills
SPIRIT_FLAT = ["explicit.stat_3981240776", "explicit.stat_2704225257"]  # +# to Spirit
SPIRIT_PCT = ["explicit.stat_3984865854", "explicit.stat_1416406066"]  # #% increased Spirit
MINION_LIFE = ["explicit.stat_770672621"]  # Minions have #% increased maximum Life
MINION_DAMAGE = ["explicit.stat_1589917703"]  # Minions deal #% increased Damage
LIFE = ["pseudo.pseudo_total_life"]
ELE_RES = ["pseudo.pseudo_total_elemental_resistance"]
MOVE = ["pseudo.pseudo_increased_movement_speed"]


@dataclass(frozen=True, slots=True)
class Need:
    ids: list[str]
    min: float


@dataclass(frozen=True, slots=True)
class Slot:
    label: str  # Portuguese, shown on the page
    category: str  # trade category
    needs: tuple[Need, ...]  # all of these
    why: str
    any_of: tuple[Need, ...] = field(default=())  # and at least one of these


def slots(level: int, minions: bool) -> list[Slot]:
    k = min(1.0, max(0.3, level / 70))  # lower bars for a low-level character

    def n(ids: list[str], value: float) -> Need:
        return Need(ids, max(1, round(value * k)))

    out: list[Slot] = []
    if minions:
        out += [
            Slot("Cetro", "weapon.sceptre", (Need(MINION_LEVELS, 2), n(SPIRIT_PCT, 30)),
                 "Mais nível de minion e mais Spirit: minions mais fortes e mais minions.",
                 (n(MINION_LIFE, 25),)),
            Slot("Amuleto", "accessory.amulet", (Need(MINION_LEVELS, 2),),
                 "Nível de minion com Spirit ou vida.", (n(SPIRIT_FLAT, 30), n(LIFE, 50))),
            Slot("Elmo", "armour.helmet", (Need(MINION_LEVELS, 1), n(LIFE, 60)),
                 "Nível de minion e vida pra você."),
            Slot("Armadura de corpo", "armour.chest", (n(SPIRIT_FLAT, 40), n(LIFE, 80)),
                 "Spirit pra mais minions e vida pra aguentar."),
            Slot("Cinto de minion", "accessory.belt", (),
                 "Cintos que dão dano ou vida aos minions.", (n(MINION_DAMAGE, 15), n(MINION_LIFE, 15))),
        ]
    else:
        out += [
            Slot("Amuleto", "accessory.amulet", (n(LIFE, 60), n(ELE_RES, 40)), "Vida e resistências."),
            Slot("Elmo", "armour.helmet", (n(LIFE, 60), n(ELE_RES, 40)), "Vida e resistências."),
            Slot("Armadura de corpo", "armour.chest", (n(LIFE, 90), n(ELE_RES, 40)), "Vida e resistências."),
        ]
    out += [
        Slot("Luvas", "armour.gloves", (n(LIFE, 60), n(ELE_RES, 60)), "Vida e resistências pra não morrer rápido."),
        Slot("Botas", "armour.boots", (n(MOVE, 20), n(LIFE, 50), n(ELE_RES, 40)),
             "Velocidade pra fugir, vida e resistências."),
        Slot("Anel", "accessory.ring", (n(LIFE, 40), n(ELE_RES, 60)), "Vida e resistências (compre dois)."),
        Slot("Cinto", "accessory.belt", (n(LIFE, 70), n(ELE_RES, 40)), "Vida e resistências."),
    ]
    return out


def _group(need: Need) -> dict:
    filters = [{"id": i, "value": {"min": need.min}} for i in need.ids]
    if len(filters) == 1:
        return {"type": "and", "filters": filters}
    return {"type": "count", "value": {"min": 1}, "filters": filters}


def query(slot: Slot, level: int) -> dict:
    stats = [_group(n) for n in slot.needs]
    if slot.any_of:
        stats.append({
            "type": "count", "value": {"min": 1},
            "filters": [{"id": i, "value": {"min": n.min}} for n in slot.any_of for i in n.ids],
        })
    return {
        "query": {
            "status": {"option": LISTING_STATUS},
            "stats": stats,
            "filters": {
                "type_filters": {"filters": {
                    "category": {"option": slot.category},
                    "rarity": {"option": "nonunique"},
                }},
                "req_filters": {"filters": {"lvl": {"max": level}}},
                "trade_filters": {"filters": {"sale_type": {"option": "priced"}}},
            },
        },
        "sort": {"price": "asc"},
    }


def _needs_text(slot: Slot) -> str:
    names = {
        MINION_LEVELS[0]: "+{} nível de minion", SPIRIT_FLAT[0]: "+{} Spirit", SPIRIT_PCT[0]: "{}% Spirit",
        MINION_LIFE[0]: "{}% vida de minion", MINION_DAMAGE[0]: "{}% dano de minion",
        LIFE[0]: "+{} vida", ELE_RES[0]: "{}% resistência elemental", MOVE[0]: "{}% velocidade",
    }
    parts = [names[n.ids[0]].format(n.min) for n in slot.needs]
    if slot.any_of:
        parts.append("e " + " ou ".join(names[n.ids[0]].format(n.min) for n in slot.any_of))
    return ", ".join(parts)


@dataclass(slots=True)
class Found:
    slot: Slot
    url: str = ""
    total: int = 0


async def run(trade, build: PobBuild) -> list[Found]:
    """One search per slot (rate-limited by the trade client); a failed one keeps no link."""
    found: list[Found] = []
    league = trade.league or "Standard"
    for slot in slots(build.level, build.minions):
        res = await trade.search_id(query(slot, build.level))
        f = Found(slot)
        if res is not None:
            sid, total = res
            f.url, f.total = f"{TRADE_PAGE}/{quote(league)}/{sid}", total
        found.append(f)
    return found


def page(found: list[Found], build: PobBuild, league: str) -> str:
    rows = []
    for f in found:
        link = (
            f'<a href="{html.escape(f.url)}" target="_blank">abrir no trade</a> · {f.total} à venda'
            if f.url else "a busca falhou (limite do site?): tenta de novo em 1 minuto"
        )
        rows.append(
            f"<tr><td><b>{html.escape(f.slot.label)}</b><br><small>{html.escape(f.slot.why)}</small></td>"
            f"<td>{html.escape(_needs_text(f.slot))}</td><td>{link}</td></tr>"
        )
    when = datetime.now().strftime("%d/%m/%Y %H:%M")
    return f"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8"><title>DTechBot · equipamento</title>
<style>
body{{font-family:system-ui,sans-serif;background:#18181b;color:#efeff1;margin:2rem;line-height:1.45}}
h1{{font-size:1.4rem}} table{{border-collapse:collapse;width:100%;max-width:1000px}}
td{{border-bottom:1px solid #333;padding:.6rem .8rem;vertical-align:top}} small{{color:#adadb8}}
a{{color:#bf94ff;font-weight:600}} p{{max-width:1000px;color:#adadb8}}
</style></head><body>
<h1>Equipamento para {html.escape(build.short())}</h1>
<p>Buscas no trade oficial (liga {html.escape(league)}), só itens que você já pode usar (nível ≤ {build.level}),
com preço, do mais barato pro mais caro. Gerado pelo DTechBot em {when}. Os valores mínimos são um ponto de partida:
no site dá pra apertar ou afrouxar cada um.</p>
<table>{''.join(rows)}</table>
</body></html>"""


_EQUIP_RE = re.compile(r"\b(?:equipamento\w*|equipo|gear|itens pra minha build)\b")
_SEARCH_RE = re.compile(r"\b(?:procura\w*|busca\w*|acha\w*|link\w*|monta\w*|pesquisa\w*|ach[ae])\b")


def gear_intent(norm_text: str) -> bool:
    """'dtechbot, procura equipamento pra minha build' (lowercased, no accents)."""
    return bool(_EQUIP_RE.search(norm_text) and _SEARCH_RE.search(norm_text))


def save_and_open(text: str, path: Path, *, open_browser: bool = True) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    except OSError as exc:
        log.warning("could not write %s: %s", path.name, exc)
        return False
    if open_browser:
        try:
            webbrowser.open(path.resolve().as_uri())
        except Exception as exc:  # no browser: the file is still there
            log.info("could not open the browser: %s", type(exc).__name__)
    return True
