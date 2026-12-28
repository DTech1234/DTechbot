import json

from src.poe2item import looks_like_item, parse_item
from src.poe2pt import PtTranslator, is_portuguese

PT_STATS = {"result": [
    {"id": "implicit", "entries": [
        {"id": "implicit.stat_slow", "text": "Potência das penalidades de desaceleração em você aumentada em #%"},
    ]},
    {"id": "explicit", "entries": [
        {"id": "explicit.stat_evaloc", "text": "Evasão aumentada em #% (Local)"},
        {"id": "explicit.stat_evaglob", "text": "Evasão aumentada em #%"},
        {"id": "explicit.stat_life", "text": "+# de vida máxima"},
        {"id": "explicit.stat_fire", "text": "#% à resistência a dano de fogo"},
        {"id": "explicit.stat_req", "text": "Requisitos de atributo aumentados em #%"},
        {"id": "explicit.stat_dex", "text": "+# à Destreza"},
        {"id": "explicit.stat_adds", "text": "Adiciona # a # de dano de fogo"},
    ]},
]}
EN_STATS = {"result": [
    {"id": "implicit", "entries": [
        {"id": "implicit.stat_slow", "text": "#% increased Slowing Potency of Debuffs on You"},
    ]},
    {"id": "explicit", "entries": [
        {"id": "explicit.stat_evaloc", "text": "#% increased Evasion Rating (Local)"},
        {"id": "explicit.stat_evaglob", "text": "#% increased Evasion Rating"},
        {"id": "explicit.stat_life", "text": "+# to maximum Life"},
        {"id": "explicit.stat_fire", "text": "+#% to Fire Resistance"},
        {"id": "explicit.stat_req", "text": "#% increased Attribute Requirements"},
        {"id": "explicit.stat_dex", "text": "+# to Dexterity"},
        {"id": "explicit.stat_adds", "text": "Adds # to # Fire Damage"},
    ]},
]}
ITEMS = [json.dumps(d, ensure_ascii=False) for d in (
    {"name": "Casaco de Rastreador Ágil", "refName": "Swiftstalker Coat", "namespace": "ITEM",
     "craftable": {"category": "Body Armour"}},
    {"name": "Casaco de Rastreador Ágil Runiforjado", "refName": "Runeforged Swiftstalker Coat",
     "namespace": "ITEM", "craftable": {"category": "Body Armour"}},
    {"name": "Anel de Rubi", "refName": "Ruby Ring", "namespace": "ITEM", "craftable": {"category": "Ring"}},
    {"name": "Orbe Divino", "refName": "Divine Orb", "namespace": "ITEM", "craftable": {"category": "Currency"}},
    {"name": "Servas do Pintor", "refName": "Painter's Servant", "namespace": "UNIQUE"},
    {"name": "Luvas Rasgadas", "refName": "Torn Gloves", "namespace": "ITEM", "craftable": {"category": "Gloves"}},
)]

CHEST = """Classe do Item: Peitorais
Raridade: Raro
Ocultação do Carniçal
Casaco de Rastreador Ágil
--------
Evasão: 839 (augmented)
--------
Requer: Nível 65, 90 (augmented) Des
--------
Nível do Item: 75
--------
{ Modificador Implícito }
Potência das penalidades de desaceleração em você reduzida em 23(30-20)%
--------
{ Modificador de Prefixo "da Aparição"(Nível: 5) — Evasão }
Evasão aumentada em 60(56-67)%
{ Modificador de Prefixo "do Muflão"(Nível: 4) — Vida, Evasão }
Evasão aumentada em 26(21-26)%
+23(20-25) de vida máxima
{ Modificador de Sufixo "do Vulcão"(Nível: 3) — Elemental, Fogo, Resistência }
+32(31-35)% à resistência a dano de fogo
{ Modificador de Sufixo "do Talentoso"(Nível: 3) }
Requisitos de atributo reduzidos em 25%
{ Modificador de Sufixo "do Jaguar"(Nível: 2) — Atributo }
+29(28-30) à Destreza
"""


def _tr() -> PtTranslator:
    return PtTranslator(PT_STATS, EN_STATS, ITEMS)


def test_detects_portuguese_copies():
    assert is_portuguese(CHEST) and looks_like_item(CHEST)
    assert not is_portuguese("Item Class: Rings\nRarity: Rare")


def test_owner_chest_is_translated():
    item = parse_item(_tr().translate(CHEST))
    assert item is not None
    assert (item.item_class, item.rarity, item.base, item.item_level) == ("Body Armours", "Rare", "Swiftstalker Coat", 75)
    assert item.name == "Ocultação do Carniçal"
    texts = [(m.kind, m.tier, m.text) for m in item.mods]
    assert texts == [
        ("implicit", 0, "23% reduced Slowing Potency of Debuffs on You"),
        ("explicit", 5, "60% increased Evasion Rating"),
        ("explicit", 4, "26% increased Evasion Rating"),
        ("explicit", 4, "+23 to maximum Life"),
        ("explicit", 3, "+32% to Fire Resistance"),
        ("explicit", 3, "25% reduced Attribute Requirements"),
        ("explicit", 2, "+29 to Dexterity"),
    ]


def test_names_and_flags():
    tr = _tr()
    unique = parse_item(tr.translate(
        "Classe do Item: Luvas\nRaridade: Único\nServas do Pintor\nLuvas Rasgadas\n--------\n"
        "Nível do Item: 40\n--------\nCorrompido"))
    assert (unique.name, unique.base, unique.item_class, unique.corrupted) == (
        "Painter's Servant", "Torn Gloves", "Gloves", True)
    magic = parse_item(tr.translate(
        "Classe do Item: Anéis\nRaridade: Mágico\nAnel de Rubi Gélido do Bruto\n--------\n"
        "Nível do Item: 10\n--------\nAdiciona 2(1-3) a 5(4-6) de dano de fogo"))
    assert (magic.base, magic.item_class) == ("Ruby Ring", "Rings")
    assert magic.mods[0].text == "Adds 2 to 5 Fire Damage"
    orb = parse_item(tr.translate("Classe do Item: Moeda Empilhável\nRaridade: Moeda\nOrbe Divino\n--------\nTamanho da Pilha: 3/20"))
    assert (orb.name, orb.stack, orb.rarity) == ("Divine Orb", 3, "Currency")
    runeforged = tr.base("Casaco de Rastreador Ágil Runiforjado")
    assert runeforged == ("Runeforged Swiftstalker Coat", "Body Armour")
    unid = parse_item(tr.translate("Classe do Item: Anéis\nRaridade: Raro\nAnel de Rubi\n--------\nNível do Item: 10\n--------\nSem Identificação"))
    assert unid.unidentified


def test_unknown_mod_lines_stay_as_written():
    assert _tr().stat("Algo que não existe em 10%") is None
