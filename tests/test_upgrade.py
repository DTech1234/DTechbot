from src.poe2item import parse_item
from src.pob import PobBuild
from src.upgrade import judge, stats_of_lines

WORN_AMULET = """Rarity: RARE
Doom Locket
Solar Amulet
{tags:spirit}+12 to [Spirit|Spirit]
+1 to Level of all Minion Skills
+40 to maximum Life
+20% to Fire Resistance"""

WORN_HELMET = """Rarity: RARE
Grim Visage
Kamasan Tiara
+70 to maximum Life
+30% to Cold Resistance
+25% to Lightning Resistance"""

COPIED_AMULET = """Item Class: Amulets
Rarity: Rare
Storm Charm
Solar Amulet
--------
Requires: Level 60
--------
Item Level: 79
--------
+14 to Spirit (implicit)
--------
+2 to Level of all Minion Skills
+38 to Spirit
+12% to all Elemental Resistances
"""

COPIED_HELMET_MAGIC = """Item Class: Helmets
Rarity: Magic
Despot's Kamasan Tiara of the Despot
--------
Requires: Level 70
--------
Item Level: 82
--------
+2 to Level of all Minion Skills
"""

COPIED_SCEPTRE = """Item Class: Sceptres
Rarity: Rare
Grave Song
Rattling Sceptre
--------
Spirit: 100
--------
Requires: Level 86
--------
Item Level: 84
--------
+3 to Level of all Minion Skills
50% increased Spirit
"""

UNID = """Item Class: Rings
Rarity: Rare
Iron Ring
--------
Item Level: 80
--------
Unidentified
"""


def build(gear=None):
    return PobBuild(level=81, class_name="Witch", ascendancy="Infernalist", minions=True, gear=gear or {})


def test_reads_pob_and_clipboard_stats():
    st = stats_of_lines(WORN_AMULET.splitlines())
    assert st.values == {"spirit": 12, "minion_levels": 1, "life": 40, "res": 20}
    item = parse_item(COPIED_AMULET)
    assert item.req_level == 60
    assert stats_of_lines([m.text for m in item.mods]).values["res"] == 36  # all ele res x3


def test_better_amulet_is_worth_equipping():
    line = judge(parse_item(COPIED_AMULET), build({"Amulet": WORN_AMULET}))
    assert line.startswith("Vale equipar:") and "+1 nível de minion" in line and "+40 Spirit" in line
    assert "perde 40 vida" in line


def test_magic_helmet_to_craft_and_rare_helmet_to_equip():
    # +2 minion levels alone would cost 70 life and 55% resistances: craft on it instead
    line = judge(parse_item(COPIED_HELMET_MAGIC), build({"Helmet": WORN_HELMET}))
    assert line.startswith("Dá pra craftar: tem +2 nível de minion")
    rare = COPIED_HELMET_MAGIC.replace("Rarity: Magic\nDespot's Kamasan Tiara of the Despot", "Rarity: Rare\nDoom Crown\nKamasan Tiara")
    rare += "+75 to maximum Life\n+30% to Cold Resistance\n+28% to Lightning Resistance\n"
    line = judge(parse_item(rare), build({"Helmet": WORN_HELMET}))
    assert line.startswith("Vale equipar") and "+2 nível de minion" in line


def test_level_requirement_and_sceptre_base():
    line = judge(parse_item(COPIED_SCEPTRE), build({"Weapon 1": "Rarity: RARE\nX\nVoltaic Staff\n+30 to maximum Life"}))
    assert line.startswith("Vale equipar") and "Spirit" in line
    assert "Só dá pra usar no nível 86" in line


def test_without_gear_and_unidentified():
    line = judge(parse_item(COPIED_AMULET), build())
    assert line.startswith("Bom pra sua build:") and "+2 nível de minion" in line
    assert "importa o personagem no PoB com itens" in line and "Dá pra tentar craftar" in line
    assert "Identifica" in judge(parse_item(UNID), build())
    assert judge(parse_item("Item Class: Stackable Currency\nRarity: Currency\nExalted Orb\n--------\nStack Size: 1/20"), build()) is None
