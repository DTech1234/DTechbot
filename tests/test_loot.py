"""Ctrl+C item checks: parsing, trade queries, verdicts, clipboard watcher, coach memory."""
from __future__ import annotations

import asyncio

from src.brain import Brain
from src.budget import CallBudget
from src.clipboard import watch_items
from src.loot import LootAdvisor, describe
from src.poe2item import Item, Mod, looks_like_item, parse_item
from src.prices import PriceBook, _slim
from src.trade import Listing, RateGate, TradeClient, TradeResult, build_stat_index, estimate, norm_stat
from tests.conftest import FakeProvider, chat, make_settings

RING_ADVANCED = """Item Class: Rings
Rarity: Rare
Rune Loop
Prismatic Ring
--------
Requires: Level 45
--------
Item Level: 79
--------
{ Implicit Modifier — Elemental, Fire, Cold, Lightning, Resistance }
+8(7-10)% to all Elemental Resistances
--------
{ Prefix Modifier "Vaporous" (Tier: 3) — Defences }
+143(124-151) to Evasion Rating
{ Suffix Modifier "of Warmth" (Tier: 1) — Mana }
8(8-12)% increased Mana Regeneration Rate
5% increased Light Radius
{ Suffix Modifier "of the Penguin" (Tier: 2) — Elemental, Cold, Resistance }
+15(11-15)% to Cold Resistance
"""

ARMOUR = """Item Class: Body Armours
Rarity: Rare
Hate Pelt
Soldier Cuirass
--------
Quality: +20% (augmented)
Armour: 3075 (augmented)
--------
Requires: Level 65, 121 (unmet) Str
--------
Sockets: S S S
--------
Item Level: 80
--------
54% increased Armour, Evasion and Energy Shield (rune)
--------
103% increased Armour
+70 to Armour
41% increased Armour
+256 to Armour (desecrated)
48% reduced Duration of Bleeding on You
--------
Corrupted
--------
Note: ~b/o 10 divine
"""

MAGIC = """Item Class: Rings
Rarity: Magic
Chilled Ruby Ring of the Brute
--------
Requires: Level 8
--------
Item Level: 10
--------
+20% to Fire Resistance (implicit)
--------
Adds 3 to 7 Cold damage to Attacks
+6 to Strength
"""

UNIQUE = """Item Class: Gloves
Rarity: Unique
Painter's Servant
Torn Gloves
--------
Energy Shield: 9
--------
Item Level: 20
--------
Gain 7% of Elemental Damage as Extra Cold Damage
--------
Bloodshed on the crimson shores,
longing for the endless sea.
"""

CURRENCY = """Item Class: Stackable Currency
Rarity: Currency
Chaos Orb
--------
Stack Size: 1,234/5,000
"""

STATS = {"result": [
    {"id": "explicit", "entries": [
        {"id": "explicit.life", "text": "# to maximum Life"},
        {"id": "explicit.armour_pct", "text": "#% increased Armour"},
        {"id": "explicit.armour", "text": "# to Armour"},
        {"id": "explicit.bleed", "text": "#% increased Duration of Bleeding on You"},
        {"id": "explicit.evasion", "text": "# to Evasion Rating"},
        {"id": "explicit.cold", "text": "+#% to Cold Resistance"},
        {"id": "explicit.manaregen", "text": "#% increased Mana Regeneration Rate"},
        {"id": "explicit.light", "text": "#% increased Light Radius"},
    ]},
    {"id": "desecrated", "entries": [{"id": "desecrated.armour", "text": "# to Armour"}]},
]}


# ----- parsing ------------------------------------------------------------------
def test_parse_advanced_rare() -> None:
    item = parse_item(RING_ADVANCED)
    assert (item.item_class, item.rarity, item.name, item.base) == ("Rings", "Rare", "Rune Loop", "Prismatic Ring")
    assert item.item_level == 79
    assert item.mods[0] == Mod("+8% to all Elemental Resistances", "implicit", 0)
    assert Mod("+143 to Evasion Rating", "explicit", 3) in item.mods
    # a header covers every line below it until the next header
    assert Mod("5% increased Light Radius", "explicit", 1) in item.mods
    assert item.mods[1].template == "+# to Evasion Rating" and item.mods[1].values == [143.0]


def test_parse_plain_rare_flags_and_kinds() -> None:
    item = parse_item(ARMOUR)
    assert item.quality == 20 and item.sockets == 3 and item.corrupted
    kinds = {m.text: m.kind for m in item.mods}
    assert kinds["54% increased Armour, Evasion and Energy Shield"] == "rune"
    assert kinds["+256 to Armour"] == "desecrated"
    assert "Note: ~b/o 10 divine" not in kinds and "Corrupted" not in kinds


def test_parse_magic_unique_currency() -> None:
    magic = parse_item(MAGIC)
    assert magic.name == magic.base == "Chilled Ruby Ring of the Brute"
    assert [m.kind for m in magic.mods] == ["implicit", "explicit", "explicit"]
    assert parse_item(UNIQUE).name == "Painter's Servant"
    cur = parse_item(CURRENCY)
    assert (cur.rarity, cur.name, cur.stack, cur.mods) == ("Currency", "Chaos Orb", 1234, [])


def test_not_an_item() -> None:
    assert not looks_like_item("minha senha é 123")
    assert parse_item("Rarity:") is None
    assert parse_item("") is None


# ----- trade queries ---------------------------------------------------------------
def _client(tmp_path) -> TradeClient:
    t = TradeClient("Conquerors", data_dir=tmp_path)
    t._stats = build_stat_index(STATS)
    t._currency = {"exalted": "Exalted Orb", "divine": "Divine Orb"}
    return t


def test_norm_stat() -> None:
    assert norm_stat("+#% to Cold Resistance") == norm_stat("#% to cold resistance")


def test_query_sums_repeated_stats_and_skips_noise(tmp_path) -> None:
    t = _client(tmp_path)
    q, matched = t._query(parse_item(ARMOUR), strict=True)
    filters = {f["id"]: f.get("value") for f in q["query"]["stats"][0]["filters"]}
    assert filters["explicit.armour_pct"] == {"min": int(144 * 0.85)}  # 103% + 41%
    assert filters["explicit.armour"] == {"min": int(326 * 0.85)}  # desecrated counts as explicit
    assert filters["explicit.bleed"] is None  # 'reduced' listed as negative 'increased'
    assert not any("rune" in k for k in filters)  # runes are player-added
    assert q["query"]["filters"]["type_filters"]["filters"]["category"] == {"option": "armour.chest"}
    assert matched == 3

    ring_q, _ = t._query(parse_item(RING_ADVANCED), strict=False)
    ids = [f["id"] for f in ring_q["query"]["stats"][0]["filters"]]
    assert "explicit.light" not in ids  # nobody pays for Light Radius
    assert ring_q["query"]["stats"][0]["type"] == "count"


def test_armour_uses_local_stats(tmp_path) -> None:
    # "% increased Evasion Rating" on a chest is the item's own (Local) stat on the trade site.
    t = _client(tmp_path)
    t._stats = build_stat_index({"result": [{"id": "explicit", "entries": [
        {"id": "explicit.eva_global", "text": "#% increased Evasion Rating"},
        {"id": "explicit.eva_local", "text": "#% increased Evasion Rating (Local)"},
    ]}]})
    chest = parse_item("Item Class: Body Armours\nRarity: Rare\nX\nSwiftstalker Coat\n--------\n"
                       "Item Level: 75\n--------\n60% increased Evasion Rating\n26% increased Evasion Rating")
    q, _ = t._query(chest, strict=True)
    assert q["query"]["stats"][0]["filters"] == [{"id": "explicit.eva_local", "value": {"min": int(86 * 0.85)}}]
    ring = parse_item("Item Class: Rings\nRarity: Rare\nX\nRuby Ring\n--------\n"
                      "Item Level: 75\n--------\n20% increased Evasion Rating")
    q, _ = t._query(ring, strict=True)
    assert q["query"]["stats"][0]["filters"][0]["id"] == "explicit.eva_global"


def test_unique_query_by_name(tmp_path) -> None:
    q, _ = _client(tmp_path)._query(parse_item(UNIQUE), strict=True)
    assert q["query"]["name"] == "Painter's Servant" and q["query"]["type"] == "Torn Gloves"


def test_rate_gate_follows_site_rules() -> None:
    now = [0.0]
    gate = RateGate("3:10:60", clock=lambda: now[0])
    gate.record({})
    assert gate.wait_s() == 0
    gate.record({})
    assert gate.wait_s() > 9  # keeps one hit of headroom
    now[0] = 11.0
    assert gate.wait_s() == 0
    gate.record({"X-Rate-Limit-Ip": "1:5:60"})
    assert gate.wait_s() > 4
    gate.block(30)
    assert gate.wait_s() >= 30


def test_rate_limit_survives_a_restart(tmp_path) -> None:
    now = [1000.0]
    first = TradeClient("L", data_dir=tmp_path, clock=lambda: now[0])
    first._search_gate.block(1800)
    first._save_limits()
    now[0] += 600
    again = TradeClient("L", data_dir=tmp_path, clock=lambda: now[0])
    assert 1190 < again.wait_s() <= 1200
    now[0] += 1300
    assert TradeClient("L", data_dir=tmp_path, clock=lambda: now[0]).wait_s() == 0


REAL_RULES = "5:10:60,15:60:300,30:300:1800,600:21600:3600"


def test_six_hour_count_does_not_block_the_next_search() -> None:
    # Real headers, 2026-12-29: 184 searches in 6 h were once read as 184 just now.
    now = [0.0]
    gate = RateGate(REAL_RULES, clock=lambda: now[0])
    gate.record({"X-Rate-Limit-Ip": REAL_RULES})
    gate.sync("1:10:0,2:60:0,2:300:0,184:21600:0")
    assert gate.wait_s() == 0


def test_rate_gate_believes_the_sites_count() -> None:
    now = [0.0]
    gate = RateGate(REAL_RULES, clock=lambda: now[0])
    gate.record({})
    gate.sync("1:10:0,1:60:0,29:300:0,40:21600:0")  # a browser used the other 28
    assert 0 < gate.wait_s() <= 60  # one left: go slowly
    gate.sync("1:10:0,1:60:0,30:300:0,41:21600:0")
    assert gate.wait_s() > 290  # none left
    now[0] = 301
    assert gate.wait_s() == 0
    gate.sync(None)


async def test_skipped_loose_search_is_not_nothing_similar(tmp_path) -> None:
    t = _client(tmp_path)
    t._search_gate.block(300)

    async def run(query, matched):
        return TradeResult(0, [], matched)

    t._run = run
    assert await t.price(parse_item(ARMOUR)) is None


async def test_same_item_is_searched_once(tmp_path) -> None:
    t = _client(tmp_path)
    calls = []

    async def run(query, matched):
        calls.append(query)
        return TradeResult(40, _ex(12, 15, 18), matched)

    t._run = run
    ring = parse_item(RING_ADVANCED)
    assert await t.price(ring) == await t.price(ring)
    assert len(calls) == 1


async def test_nothing_similar_is_not_called_a_failure(tmp_path) -> None:
    ring = parse_item("Item Class: Rings\nRarity: Rare\nX\nRuby Ring\n--------\nItem Level: 75\n--------\n"
                      "+20 to maximum Life")
    advisor = LootAdvisor(_prices(tmp_path), FakeTrade(TradeResult(0, [], 4)), 5)
    assert advisor.market_line(ring, await advisor.check(ring)).startswith("Não achei nenhum parecido")


async def test_rate_limited_line_says_when_to_retry(tmp_path) -> None:
    trade = FakeTrade(None)
    trade.wait_s = lambda: 1500.0
    advisor = LootAdvisor(_prices(tmp_path), trade, 5)
    ring = parse_item(RING_ADVANCED)
    line = advisor.market_line(ring, await advisor.check(ring))
    assert "daqui a 25 min" in line and "sucata" not in line


def test_estimate_uses_cheapest_few() -> None:
    assert estimate([4, 7, 30, 300, 300]) == (7, 4)
    assert estimate([]) is None
    assert estimate([4, 300, 300], few=True) == (4, 4)  # 2-3 asking prices aren't a market
    # Low-ball price-fixer outliers (< 25% of the 4th cheapest) are trimmed when >= 6 listings.
    assert estimate([1, 1, 15, 18, 20, 22, 25]) == (18, 1)


def test_query_preserves_exact_minion_levels_spirit_and_base(tmp_path) -> None:
    t = _client(tmp_path)
    t._stats = build_stat_index({"result": [
        {"id": "explicit", "entries": [
            {"id": "explicit.minion_lvl", "text": "# to Level of all Minion Skills"},
            {"id": "explicit.life", "text": "# to maximum Life"},
            {"id": "explicit.thorns", "text": "# to # Physical Thorns damage"},
        ]},
        {"id": "implicit", "entries": [
            {"id": "implicit.charm_slot", "text": "Has # Charm Slot"},
        ]},
    ]})
    sceptre = parse_item(
        "Item Class: Sceptres\nRarity: Rare\nEmpyrean Weaver\nRattling Sceptre\n--------\n"
        "Spirit: 148\n--------\nItem Level: 80\n--------\n"
        "+4 to Level of all Minion Skills\n60 to 92 Physical Thorns damage"
    )
    q_strict, _ = t._query(sceptre, strict=True)
    q_loose, _ = t._query(sceptre, strict=False)
    assert q_strict["query"]["type"] == "Rattling Sceptre"
    assert q_strict["query"]["filters"]["equipment_filters"]["filters"]["spirit"] == {"min": 125.0}
    fs = {f["id"]: f.get("value") for f in q_strict["query"]["stats"][0]["filters"]}
    fl = {f["id"]: f.get("value") for f in q_loose["query"]["stats"][0]["filters"]}
    assert fs == {"explicit.minion_lvl": {"min": 4.0}}  # never downgraded to 3
    assert fl == {"explicit.minion_lvl": {"min": 4.0}}  # never downgraded to 2

    belt = parse_item(
        "Item Class: Belts\nRarity: Rare\nGale Tether\nLong Belt\n--------\n"
        "Item Level: 82\n--------\nHas 2 Charm Slots (implicit)\n--------\n+143 to maximum Life"
    )
    qb, _ = t._query(belt, strict=True)
    fb = {f["id"]: f.get("value") for f in qb["query"]["stats"][0]["filters"]}
    assert fb["implicit.charm_slot"] == {"min": 2.0}
    assert fb["explicit.life"] == {"min": 121.0}


def test_weapon_dps_bounds_prevent_comparing_trash_vs_endgame(tmp_path) -> None:
    t = _client(tmp_path)
    t._stats = build_stat_index({"result": [{"id": "explicit", "entries": [
        {"id": "explicit.leech", "text": "Leeches #% of Physical Damage as Life"},
        {"id": "explicit.cold", "text": "Adds # to # Cold Damage"},
    ]}]})
    spear = parse_item(
        "Item Class: Spears\nRarity: Rare\nHate Edge\nPronged Spear\n--------\n"
        "Physical Damage: 24-71\nCold Damage: 6-15 (cold)\nAttacks per Second: 1.55\n--------\n"
        "Item Level: 73\n--------\nAdds 6 to 15 Cold Damage\nLeeches 9.73% of Physical Damage as Life"
    )
    assert abs(spear.dps - 89.9) < 0.2
    qs, _ = t._query(spear, strict=True)
    dps_filter = qs["query"]["filters"]["equipment_filters"]["filters"]["dps"]
    assert dps_filter["min"] == 76.0
    assert dps_filter["max"] == 112.0


def test_armour_skips_tiny_res_and_caps_defences(tmp_path) -> None:
    t = _client(tmp_path)
    t._stats = build_stat_index({"result": [{"id": "explicit", "entries": [
        {"id": "explicit.ms", "text": "#% increased Movement Speed"},
        {"id": "explicit.light_res", "text": "#% to Lightning Resistance"},
        {"id": "explicit.all_res", "text": "#% to all Elemental Resistances"},
        {"id": "explicit.int", "text": "# to Intelligence"},
    ]}]})
    boots = parse_item(
        "Item Class: Boots\nRarity: Rare\nLoath Road\nApostle Leggings\n--------\n"
        "Armour: 208 (augmented)\nEnergy Shield: 57 (augmented)\n--------\n"
        "Item Level: 78\n--------\n"
        "25% increased Movement Speed\n+6% to Lightning Resistance\n+23 to Intelligence\n"
        "+8% to all Elemental Resistances"
    )
    qb, _ = t._query(boots, strict=True)
    ids = {f["id"] for f in qb["query"]["stats"][0]["filters"]}
    assert "explicit.light_res" not in ids  # T8 +6% skipped
    assert "explicit.all_res" in ids  # +8% All Ele Res kept
    eq = qb["query"]["filters"]["equipment_filters"]["filters"]
    assert eq["ar"]["max"] == 301.0  # 208 * 1.45
    assert eq["es"]["max"] == 82.0   # 57 * 1.45


def test_searches_instant_buyout_listings(tmp_path) -> None:
    # "online" sees only in-person sellers: 2 of 399 listings, and 162 ex for a 1 ex item.
    q, _ = _client(tmp_path)._query(parse_item(RING_ADVANCED), strict=True)
    assert q["query"]["status"] == {"option": "securable"}


async def test_few_listings_are_called_a_guess(tmp_path) -> None:
    ring = parse_item(RING_ADVANCED)
    advisor = LootAdvisor(_prices(tmp_path), FakeTrade(TradeResult(2, _ex(12, 180), 4)), 5)
    line = advisor.market_line(ring, await advisor.check(ring))
    assert line.startswith("Testa no mercado por 12 orbs do tipo Exalted.") and "chute" in line


# ----- verdicts --------------------------------------------------------------------
def _prices(tmp_path) -> PriceBook:
    book = PriceBook(cache_path=tmp_path / "p.json")
    book._bodies = {
        "exchange:Currency": _slim({
            "core": {"rates": {"exalted": 300.0}},
            "items": [{"id": "d", "name": "Divine Orb"}, {"id": "c", "name": "Chaos Orb"},
                      {"id": "e", "name": "Exalted Orb"}, {"id": "g", "name": "Greater Essence of Ice"}],
            "lines": [{"id": "d", "primaryValue": 1.0}, {"id": "c", "primaryValue": 0.04},
                      {"id": "e", "primaryValue": 1 / 300}, {"id": "g", "primaryValue": 0.01}],
        }),
        "stash:UniqueArmours": _slim({"lines": [
            {"name": "Painter's Servant", "baseType": "Torn Gloves", "primaryValue": 0.001, "listingCount": 30},
            {"name": "Temporalis", "baseType": "Silk Robe", "primaryValue": 2.0, "listingCount": 3},
        ]}),
    }
    book._rebuild()
    return book


class FakeTrade:
    def __init__(self, result: TradeResult | None) -> None:
        self.result = result
        self.calls: list[Item] = []

    async def price(self, item: Item) -> TradeResult | None:
        self.calls.append(item)
        return self.result


def _ex(*amounts) -> list[Listing]:
    return [Listing(a, "Exalted Orb") for a in amounts]


async def test_rare_worth_selling(tmp_path) -> None:
    trade = FakeTrade(TradeResult(40, _ex(12, 15, 18, 40) + [Listing(1, "Divine Orb")], 4))
    v = await LootAdvisor(_prices(tmp_path), trade, 5).check(parse_item(RING_ADVANCED))
    assert v.action == "sell_trade" and v.value_ex == 15
    assert "Anuncia por uns 15 exalted" in v.text and "de 12 exalted a 1 divine" in v.text


async def test_cheap_rare_with_quality_goes_to_salvage(tmp_path) -> None:
    v = await LootAdvisor(_prices(tmp_path), FakeTrade(TradeResult(90, _ex(1, 1, 2), 3)), 5).check(parse_item(ARMOUR))
    assert v.action == "salvage" and "Salvage Bench" in v.text and "qualidade e os sockets" in v.text


async def test_cheap_magic_disenchants(tmp_path) -> None:
    v = await LootAdvisor(_prices(tmp_path), FakeTrade(TradeResult(9, _ex(1), 2)), 5).check(parse_item(MAGIC))
    assert v.action == "disenchant" and "Transmutation Shards" in v.text


async def test_no_similar_with_high_tiers(tmp_path) -> None:
    v = await LootAdvisor(_prices(tmp_path), FakeTrade(TradeResult(0, [], 4)), 5).check(parse_item(RING_ADVANCED))
    assert v.action == "sell_trade" and "2 atributos de tier alto" in v.text


async def test_trade_down_is_honest(tmp_path) -> None:
    v = await LootAdvisor(_prices(tmp_path), FakeTrade(None), 5).check(parse_item(MAGIC))
    assert v.text.startswith("Não consegui o preço agora")


async def test_unique_from_poe_ninja(tmp_path) -> None:
    trade = FakeTrade(None)
    advisor = LootAdvisor(_prices(tmp_path), trade, 5)
    cheap = await advisor.check(parse_item(UNIQUE))
    assert cheap.action == "disenchant" and "Chance Shards" in cheap.text and not trade.calls
    temporalis = parse_item(UNIQUE.replace("Painter's Servant", "Temporalis").replace("Torn Gloves", "Silk Robe"))
    v = await advisor.check(temporalis)
    assert v.action == "sell_trade" and "2 divine" in v.text and "preço incerto" in v.text


async def test_currency_stack(tmp_path) -> None:
    advisor = LootAdvisor(_prices(tmp_path), None, 5)
    chaos = await advisor.check(parse_item(CURRENCY))
    assert chaos.action == "keep" and "moeda de troca" in chaos.text  # base currency is money
    essence = parse_item(CURRENCY.replace("Chaos Orb", "Greater Essence of Ice").replace("1,234", "3"))
    v = await advisor.check(essence)
    assert v.action == "sell_exchange" and "Currency Exchange" in v.text and "cada um ~3 exalted" in v.text
    unknown = await advisor.check(parse_item(CURRENCY.replace("Chaos Orb", "Orb of Nowhere")))
    assert unknown.action == "unknown"


async def test_unidentified_rare(tmp_path) -> None:
    text = RING_ADVANCED.replace("Item Level: 79", "Item Level: 79\n--------\nUnidentified")
    v = await LootAdvisor(_prices(tmp_path), FakeTrade(None), 5).check(parse_item(text))
    assert v.action == "identify"


# ----- the standard line ("É sucata" / "Testa no mercado por X orbs do tipo Y") ------
async def test_market_line_sell_in_exalted_and_divine(tmp_path) -> None:
    advisor = LootAdvisor(_prices(tmp_path), FakeTrade(TradeResult(40, _ex(12, 15, 18, 40), 4)), 5)
    ring = parse_item(RING_ADVANCED)
    v = await advisor.check(ring)
    assert advisor.market_line(ring, v) == "Testa no mercado por 15 orbs do tipo Exalted."
    temporalis = parse_item(UNIQUE.replace("Painter's Servant", "Temporalis").replace("Torn Gloves", "Silk Robe"))
    v = await advisor.check(temporalis)
    assert advisor.market_line(temporalis, v) == "Testa no mercado por 2 orbs do tipo Divine."
    assert advisor.orbs(450) == ("1,5", "Divine")
    assert advisor.orbs(300) == ("1", "Divine")
    assert advisor.orbs(3600) == ("12", "Divine")


async def test_market_line_junk_and_unknown(tmp_path) -> None:
    advisor = LootAdvisor(_prices(tmp_path), FakeTrade(TradeResult(9, _ex(1), 2)), 5)
    magic = parse_item(MAGIC)
    assert advisor.market_line(magic, await advisor.check(magic)) == "É sucata: desencanta no vendedor."
    armour = parse_item(ARMOUR)
    assert advisor.market_line(armour, await advisor.check(armour)) == "É sucata: recicla no Salvage Bench."
    down = LootAdvisor(_prices(tmp_path), FakeTrade(None), 5)
    line = down.market_line(magic, await down.check(magic))
    assert line.startswith("Não consegui o preço") and "sucata" not in line
    high = LootAdvisor(_prices(tmp_path), FakeTrade(TradeResult(0, [], 4)), 5)
    ring = parse_item(RING_ADVANCED)
    assert high.market_line(ring, await high.check(ring)).startswith("Testa no mercado com preço alto")
    chaos = parse_item(CURRENCY)
    assert "guarda" in down.market_line(chaos, await down.check(chaos))


def test_asks_item_check() -> None:
    from src.loot import asks_item_check
    for said in ("dtechbot, olha o item do Ctrl C", "DTechBot olha o item do control C",
                 "dtechbot, e esse item que eu copiei?", "dtechbot avalia o item do ctrl+c"):
        assert asks_item_check(said), said
    for said in ("dtechbot, que item é esse no chão?", "dtechbot, aperta control", "dtechbot oi"):
        assert not asks_item_check(said), said


async def test_item_checks_waits_for_a_running_check() -> None:
    import asyncio
    from src.loot import ItemChecks
    now = [0.0]
    checks = ItemChecks(clock=lambda: now[0], keep_s=300)
    assert await checks.latest(0.01) is None
    checks.started()
    asyncio.get_running_loop().call_later(0.05, checks.finished, "É sucata.")
    assert await checks.latest(2) == "É sucata."
    now[0] = 301
    assert await checks.latest(0.01) is None  # too old


# ----- clipboard watcher -------------------------------------------------------------
class FakeClipboard:
    available = True

    def __init__(self, texts: list[str]) -> None:
        self.texts = texts
        self.seq = 0

    def sequence(self) -> int:
        if self.texts and self.seq < 50:
            self.seq += 1
        return self.seq

    def read_text(self) -> str | None:
        return self.texts.pop(0) if self.texts else None


async def test_watcher_only_passes_items() -> None:
    got: list[str] = []
    clip = FakeClipboard(["senha secreta", RING_ADVANCED, RING_ADVANCED, MAGIC])

    async def on_item(text: str) -> None:
        got.append(text)

    task = asyncio.create_task(watch_items(on_item, clip, poll_s=0.001))
    for _ in range(200):
        await asyncio.sleep(0.001)
        if not clip.texts:
            break
    await asyncio.sleep(0.01)
    task.cancel()
    assert got == [RING_ADVANCED, MAGIC]  # not the password; the repeat copy skipped


class FakeKeys:
    def __init__(self, presses: list[str | None], in_game: bool = True) -> None:
        self.presses = presses
        self.game = in_game

    def pressed(self) -> str | None:
        return self.presses.pop(0) if self.presses else None

    def in_game(self) -> bool:
        return self.game


async def _watch(clip, keys, monkeypatch) -> list[tuple[str, str]]:
    monkeypatch.setattr("src.clipboard.NO_COPY_S", 0.02)
    got: list[tuple[str, str]] = []

    async def market(text: str) -> None:
        got.append(("market", text))

    async def build(text: str) -> None:
        got.append(("build", text))

    task = asyncio.create_task(watch_items(market, clip, 0.001, on_build_item=build, keys=keys))
    await asyncio.sleep(0.3)
    task.cancel()
    return got


async def test_shift_sends_the_copy_to_the_build_check(monkeypatch) -> None:
    clip = FakeClipboard([RING_ADVANCED, RING_ADVANCED, MAGIC])
    got = await _watch(clip, FakeKeys(["market", "build", "market"]), monkeypatch)
    assert got == [("market", RING_ADVANCED), ("build", RING_ADVANCED), ("market", MAGIC)]


async def test_shift_without_a_copy_uses_the_last_item(monkeypatch) -> None:
    class Once(FakeClipboard):
        def sequence(self) -> int:  # one copy, then nothing more
            self.seq += 1
            return min(self.seq, 2)

    got = await _watch(Once([RING_ADVANCED]), FakeKeys(["market", "build"]), monkeypatch)
    assert got == [("market", RING_ADVANCED), ("build", RING_ADVANCED)]
    empty = FakeClipboard([])
    assert await _watch(empty, FakeKeys(["build"]), monkeypatch) == [("build", "")]
    outside = FakeKeys(["build"], in_game=False)  # e.g. the browser's own Shift+Ctrl+C
    assert await _watch(empty, outside, monkeypatch) == []


async def test_a_busy_clipboard_is_read_again(monkeypatch) -> None:
    class Busy(FakeClipboard):
        def sequence(self) -> int:
            self.seq += 1
            return min(self.seq, 2)

    got = await _watch(Busy([None, None, MAGIC]), FakeKeys([]), monkeypatch)
    assert got == [("market", MAGIC)]


# ----- coach memory --------------------------------------------------------------------
async def test_coach_sees_last_item(clock) -> None:
    provider = FakeProvider(["Serve sim, tem resistência!"])
    brain = Brain(
        make_settings(coach_max_words=60, coach_max_chars=450), provider,
        CallBudget(8, 800, clock), clock, persona="p", blocklist=(),
        prices=_prices_ready(),
    )
    brain.game = "Path of Exile 2"
    item = parse_item(RING_ADVANCED)
    from src.loot import Verdict
    brain.remember_item(describe(item, Verdict("disenchant", "Desencanta.")))
    await brain.respond_to(chat("dtechbot, esse anel serve pra mim?", login="streamer", is_broadcaster=True))
    prompt = provider.calls[0][1]
    assert "Último item que o streamer copiou" in prompt and "Rune Loop" in prompt
    assert "+15% to Cold Resistance (explicit, tier 2)" in prompt
    clock.advance(400)
    await brain.respond_to(chat("dtechbot, e agora?", login="streamer", is_broadcaster=True))
    assert "Último item" not in provider.calls[-1][1]  # forgotten after 5 min


def _prices_ready() -> PriceBook:
    import tempfile
    from pathlib import Path
    return _prices(Path(tempfile.mkdtemp()))
