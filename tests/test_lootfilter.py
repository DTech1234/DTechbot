import base64
import zlib

from src.builds import BuildBook, build_intent
from src.lootfilter import LootFilter, _clean, item_stats, rules, wants
from src.pob import read_code

AMULET = """Rarity: RARE
Doom Locket
Solar Amulet
Item Level: 80
Implicits: 1
{tags:spirit}{range:0.5}+(10-15) to [Spirit|Spirit]
{range:1}+(43-46) to [Spirit|Spirit]
+2 to Level of all Minion Skills"""

BODY = """Rarity: RARE
Gale Shell
Vile Robe
+20 to [Spirit|Spirit]"""

SCEPTRE = """Rarity: MAGIC
Count's Rattling Sceptre
Rattling Sceptre
48% increased [Spirit|Spirit]"""


def code(items: bool = True) -> str:
    gear = ""
    if items:
        gear = (
            '<Items activeItemSet="1">'
            f"<Item id=\"1\">{AMULET}</Item><Item id=\"2\">{BODY}</Item><Item id=\"3\">{SCEPTRE}</Item>"
            '<ItemSet id="1"><Slot name="Amulet" itemId="1"/><Slot name="Body Armour" itemId="2"/>'
            '<Slot name="Weapon 1" itemId="3"/><Slot name="Helmet" itemId="0"/></ItemSet></Items>'
        )
    xml = (
        '<PathOfBuilding2><Build level="81" className="Witch" ascendClassName="Infernalist"/>'
        '<Tree activeSpec="1"><Spec nodes="1,2"/></Tree>'
        '<Skills><SkillSet><Skill enabled="true">'
        '<Gem nameSpec="Raise Zombie" gemId="Metadata/Items/Gem/SkillGemRaiseZombie" skillMinion="RaisedZombie"/>'
        f"</Skill></SkillSet></Skills>{gear}</PathOfBuilding2>"
    )
    return base64.b64encode(zlib.compress(xml.encode())).decode().replace("+", "-").replace("/", "_")


def test_pob_item_lines():
    assert _clean("{tags:spirit}{range:0.5}+(10-15) to [Spirit|Spirit]") == "+12 to Spirit"
    st = item_stats(AMULET)
    assert (st.flat_spirit, st.minion_levels) == (12 + 46, 2)
    assert item_stats(SCEPTRE).pct_spirit == 48


def test_wants_only_better_tiers():
    b = read_code(code())
    assert b.minions and set(b.gear) == {"Amulet", "Body Armour", "Weapon 1"}
    ws = {(w.klass, w.what): [t.name for t in w.tiers] for w in wants(b)}
    # body has 20 Spirit: the best 4 flat tiers
    assert ws[("Body Armours", "armadura >20 Spirit")] == ["Countess'", "Duchess'", "Princess'", "Queen's"]
    # the amulet already has 58 flat Spirit, more than any amulet tier (50): no amulet Spirit rule
    assert not any(k == "Amulets" and "Spirit" in w for k, w in ws)
    # sceptre at 48%: Count's (45-50) still might beat it, Duke's and up too
    assert ws[("Sceptres", "cetro >48% Spirit")] == ["Count's", "Duke's", "Prince's", "King's"]
    assert ws[("Amulets", "amuleto >+2 minion")] == ["of the Overseer"]
    assert ws[("Helmets", "elmo >+0 minion")] == ["of the Taskmaster", "of the Despot"]


def test_rules_text():
    text = rules(read_code(code()))
    assert 'HasExplicitMod >=1 "Count\'s" "Duke\'s" "Prince\'s" "King\'s"' in text
    assert 'Class == "Sceptres"' in text and "ItemLevel >= 78" in text  # Slavedriver's (minion) at 78
    assert "Rarity Normal\n" in text and "Rarity Rare\n" in text
    assert text.count("Show\n") >= 6


def test_writes_on_top_of_the_online_filter(tmp_path):
    game = tmp_path / "Path of Exile 2"
    (game / "OnlineFilters").mkdir(parents=True)
    (game / "OnlineFilters" / "abc123").write_text("#name:Witch_SemiStrict\nShow\n\tClass == \"Rings\"\n", encoding="utf-8")
    (game / "poe2_production_Config.ini").write_text("[UI]\nitem_filter=abc123\n", encoding="utf-8")
    other = game / "mine.filter"
    other.write_text("keep me", encoding="utf-8")
    lf = LootFilter(folder=game, state=tmp_path / "base.txt")
    msg = lf.write(read_code(code()))
    out = (game / "DTechBot.filter").read_text(encoding="utf-8")
    assert out.index("DTechBot: upgrades") < out.index("#name:Witch_SemiStrict")
    assert "Witch_SemiStrict" in msg and "\n" in msg
    assert other.read_text(encoding="utf-8") == "keep me"
    # once the streamer picks ours in game, the remembered base is still used
    (game / "poe2_production_Config.ini").write_text("[UI]\nitem_filter=DTechBot\n", encoding="utf-8")
    assert lf.base_path() == game / "OnlineFilters" / "abc123"
    assert not lf.base_changed()


async def test_build_book_filter_flow(tmp_path):
    game = tmp_path / "Path of Exile 2"
    (game / "BuildPlanner").mkdir(parents=True)
    book = BuildBook(
        data_dir=tmp_path / "builds", planner_dir=game / "BuildPlanner",
        tree_path=tmp_path / "missing.json", loot_filter=LootFilter(folder=game),
    )
    book.tree = None
    book.ensure_tree = _no_tree  # no download in tests
    assert build_intent("dtechbot, atualiza o filtro") == "filter"
    assert "copia ela no PoB" in await book.command("dtechbot, atualiza o filtro")
    book.copied(code(items=False))
    answer = await book.command("dtechbot, essa é a minha build")
    assert "Filtro DTechBot atualizado" in answer and "importa o personagem no PoB com itens" in answer
    assert "equipamento típico" in answer  # no gear: the level-80 baseline
    book.copied(code())
    answer = await book.command("dtechbot, essa é a minha build")
    assert "Filtro DTechBot atualizado" in answer
    assert (game / "DTechBot.filter").exists()


async def _no_tree():
    return None
