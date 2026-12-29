from src.craft import craft_intent, read_affixes, recipe, worth_crafting
from src.pob import PobBuild
from src.poe2item import parse_item


def _build(**stats) -> PobBuild:
    base = {"FireResist": 75, "ColdResist": 75, "LightningResist": 30, "ChaosResist": 0}
    base.update(stats)
    return PobBuild(level=81, minions=True, stats=base, gear={"Helmet": "+2 to Level of all Minion Skills"})


AMULET = """Item Class: Amulets
Rarity: Rare
Doom Charm
Gold Amulet
--------
Item Level: 81
--------
{ Prefix Modifier "Countess'" (Tier: 1) — Spirit }
+48(47-50) to Spirit
{ Prefix Modifier "Glinting" (Tier: 6) — Damage }
+12(10-14) to Accuracy Rating
{ Suffix Modifier "of the Overseer" (Tier: 1) — Minion }
+3 to Level of all Minion Skills
{ Suffix Modifier "of the Lightning" (Tier: 4) — Elemental, Lightning, Resistance }
+22(21-25)% to Lightning Resistance
"""

HELMET = """Item Class: Helmets
Rarity: Magic
Fecund Ancestral Tiara of the Despot
--------
Item Level: 82
--------
{ Prefix Modifier "Fecund" (Tier: 1) — Life }
+165(160-179) to maximum Life
{ Suffix Modifier "of the Despot" (Tier: 1) — Minion }
+2 to Level of all Minion Skills
"""

FULL_PREFIXES = """Item Class: Body Armours
Rarity: Rare
Grim Shell
Flowing Raiment
--------
Item Level: 82
--------
{ Prefix Modifier "Queen's" (Tier: 1) — Spirit }
+58(57-61) to Spirit
{ Prefix Modifier "Prime" (Tier: 1) — Life }
+230(225-250) to maximum Life
{ Prefix Modifier "Shining" (Tier: 7) — Defences }
+20(15-25) to maximum Energy Shield
{ Suffix Modifier "of Ephij" (Tier: 1) — Elemental, Lightning, Resistance }
+42(41-45)% to Lightning Resistance
"""


def test_affix_sides_and_hybrid_lines():
    item = parse_item(AMULET)
    affixes = read_affixes(item)
    assert [a.side for a in affixes] == ["prefix", "prefix", "suffix", "suffix"]
    assert [a.keys for a in affixes] == [("spirit",), (), ("minion_levels",), ("lightning",)]
    assert [a.good for a in affixes] == [True, False, True, False]


def test_rare_with_open_suffix_targets_the_uncapped_resistance():
    steps = recipe(parse_item(AMULET), _build())
    assert steps[0].startswith("🔨 Receita pro amuleto")
    assert "raio em 30%" in steps[0]
    assert "Omen of Dextral Exaltation" in steps[1] and "resist. raio" in steps[1]
    assert all(len(s) < 300 for s in steps)  # one chat message per line


def test_magic_becomes_rare_with_the_essence_for_the_gap():
    steps = recipe(parse_item(HELMET), _build())
    text = "\n".join(steps)
    assert "Greater Essence of Grounding" in text  # lightning res is the gap
    assert "Perfect Storm Rune" in text  # helmet = armour: socket + rune
    assert "Hysteria" not in text  # it already has minion levels


def test_full_prefixes_free_a_slot_only_when_it_matters():
    build = _build(LightningResist=75)
    steps = recipe(parse_item(FULL_PREFIXES), build)
    text = "\n".join(steps)
    # suffixes are open: exalt there, no annulment needed for them
    assert "Omen of Dextral Exaltation" in text
    assert "Annulment" not in text


def test_nothing_good_means_no_recipe():
    ring = """Item Class: Rings
Rarity: Rare
Rune Loop
Prismatic Ring
--------
Item Level: 79
--------
+143 to Evasion Rating
8% increased Mana Regeneration Rate
+15% to Cold Resistance
"""
    item = parse_item(ring)
    assert "não vale gastar orbe" in recipe(item, _build())[0]
    assert not worth_crafting(item, _build())


def test_corrupted_unique_and_white_bases():
    corrupted = parse_item(HELMET + "--------\nCorrupted\n")
    assert corrupted.corrupted and "corrompido" in recipe(corrupted, _build())[0]
    white = parse_item("Item Class: Body Armours\nRarity: Normal\nFlowing Raiment\n--------\nItem Level: 82\n")
    steps = recipe(white, _build())
    assert "Transmutation" in steps[1] and "Spirit" in steps[1]
    assert worth_crafting(white, _build())
    low = parse_item("Item Class: Body Armours\nRarity: Normal\nFlowing Raiment\n--------\nItem Level: 40\n")
    assert not worth_crafting(low, _build())


def test_craft_intent():
    assert craft_intent("dtechbot, como eu crafto esse item?")
    assert craft_intent("DTechBot, me passa a receita")
    assert craft_intent("dtechbot como craftar isso")
    assert not craft_intent("dtechbot, olha o item do ctrl c")
