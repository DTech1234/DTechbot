import base64
import json
import zlib

from src.builds import BuildBook, build_intent
from src.passive_tree import PassiveTree, passive_points
from src.pob import decode_code, looks_like_pob, read_code

# A tiny tree: start(1) - 2 - 3(notable) - 4 ; 2 - 5 ; ascendancy start 10 - 11(notable)
TREE = {
    "classes": [{"name": "Witch", "ascendancies": [{"id": "Witch1", "name": "Infernalist"}]}],
    "nodes": {
        "root": {"out": ["1"], "in": []},
        "1": {"id": "witch_start", "name": "Witch", "classStartIndex": 3, "stats": [], "out": ["2"], "in": []},
        "2": {"id": "int1", "name": "Intelligence", "stats": ["+5 to Intelligence"], "out": ["3", "5"], "in": ["1"]},
        "3": {"id": "minion_notable1", "name": "Raise the Dead", "isNotable": True, "stats": [], "out": ["4"], "in": ["2"]},
        "4": {"id": "minion_life2", "name": "Minion Life", "stats": [], "out": [], "in": ["3"]},
        "5": {"id": "spell1", "name": "Spell Damage", "stats": [], "out": [], "in": ["2"]},
        "10": {"id": "AscendancyWitch1Start", "name": "Infernalist", "isAscendancyStart": True,
               "ascendancyId": "Witch1", "stats": [], "out": ["11"], "in": []},
        "11": {"id": "AscendancyWitch1Notable1", "name": "Pyromantic Pact", "isNotable": True,
               "ascendancyId": "Witch1", "stats": [], "out": [], "in": ["10"]},
    },
}


def code(level: int, specs: list[tuple[str, str]], active: int = 1, skills: str = "") -> str:
    tree = "".join(f'<Spec title="{t}" nodes="{n}" treeVersion="1_0"/>' for t, n in specs)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<PathOfBuilding2>'
        f'<Build level="{level}" className="Witch" ascendClassName="Infernalist"/>'
        f'<Tree activeSpec="{active}">{tree}</Tree><Skills>{skills}</Skills></PathOfBuilding2>'
    )
    return base64.b64encode(zlib.compress(xml.encode())).decode().replace("+", "-").replace("/", "_")


SKILLS = (
    '<SkillSet><Skill label="" enabled="true">'
    '<Gem nameSpec="Raise Zombie" gemId="Metadata/Items/Gems/SkillGemRaiseZombie" skillId="RaiseZombie"/>'
    '<Gem nameSpec="Minion Life" gemId="Metadata/Items/Gems/SupportGemMinionLife" skillId="SupportMinionLife"/>'
    "</Skill></SkillSet>"
)


def test_pob_code_round_trip():
    c = code(62, [("Atual", "1,2,5")], skills=SKILLS)
    assert looks_like_pob(c) and decode_code(c).startswith("<?xml")
    b = read_code(c)
    assert (b.level, b.class_name, b.ascendancy) == (62, "Witch", "Infernalist")
    assert b.tree.nodes == {1, 2, 5}
    assert b.skills[0].main == "Raise Zombie"
    assert not looks_like_pob("Item Class: Rings\nRarity: Rare")
    assert not looks_like_pob("x" * 200)


def test_guide_tree_for_my_level():
    c = code(90, [("Level 30", "1,2"), ("Level 60", "1,2,3"), ("Endgame 95", "1,2,3,4")], active=3)
    b = read_code(c)
    assert b.spec_for_level(20).title == "Level 30"
    assert b.spec_for_level(45).title == "Level 60"
    assert b.spec_for_level(99).title == "Endgame 95"
    untitled = read_code(code(90, [("A", "1"), ("B", "1,2")], active=2))
    assert untitled.spec_for_level(10).title == "B"  # no levels in titles: the active tree


def test_plan_walks_from_what_is_taken():
    tree = PassiveTree(TREE)
    plan = tree.plan({1, 2, 5}, {1, 2, 3, 4, 10, 11})
    assert plan.add == [3, 4, 11]  # each step touches something taken; starts are free
    assert plan.refund == [5]
    assert tree.ascendancy_id("Infernalist") == "Witch1"
    assert tree.describe(plan.add) == 'Notable "Raise the Dead" → Minion Life → Notable "Pyromantic Pact" (ascendência)'
    assert passive_points(1) == 0 and passive_points(70) == 69 + 24


def test_intents():
    assert build_intent("dtechbot, essa é a minha build") == "mine"
    assert build_intent("dtechbot salva minha build") == "mine"
    assert build_intent("dtechbot, essa é a build alvo") == "target"
    assert build_intent("dtechbot vou seguir essa build") == "target"
    assert build_intent("dtechbot, quais passivas eu pego agora?") == "next"
    assert build_intent("dtechbot qual a próxima passiva") == "next"
    assert build_intent("dtechbot, volta pra minha build anterior") == "back"
    assert build_intent("dtechbot qual a melhor passiva pra minion?") is None  # coach question
    assert build_intent("dtechbot olha o item do ctrl c") is None


async def test_book_flow_writes_planner_files(tmp_path):
    tree_path = tmp_path / "tree.json"
    tree_path.write_text(json.dumps(TREE), encoding="utf-8")
    planner = tmp_path / "Path of Exile 2" / "BuildPlanner"
    planner.parent.mkdir()
    book = BuildBook(data_dir=tmp_path / "builds", planner_dir=planner, tree_path=tree_path)

    assert "Copia o código" in await book.command("essa é a minha build")
    assert "Build copiada: Infernalist nível 62" in book.copied(code(62, [("x", "1,2,5")], skills=SKILLS))
    answer = await book.command("dtechbot, essa é a minha build")
    assert answer.startswith("Salvei sua build: Infernalist nível 62") and "Minha build" in answer

    book.copied(code(90, [("Level 60", "1,2,3"), ("Level 90", "1,2,3,4,10,11")], active=2))
    answer = await book.command("dtechbot essa é a build alvo")
    assert "Faltam 3 passivas" in answer and 'Notable "Raise the Dead"' in answer  # level 62 aims at the Lv 90 tree
    assert "1 passivas suas não estão no guia" in answer

    target = json.loads((planner / "DTechBot - Alvo.build").read_text(encoding="utf-8"))
    assert target["ascendancy"] == "Witch1" and target["author"] == "DTechBot"
    ids = {p if isinstance(p, str) else p["id"]: p for p in target["passives"]}
    assert "witch_start" not in ids and "AscendancyWitch1Start" not in ids  # starts are free
    assert ids["minion_notable1"]["additional_text"].startswith("<green>{DTechBot: próximo passo 1")
    assert ids["minion_life2"]["level_interval"] == [60, 100]  # only in the Lv 90 tree
    mine = list(planner.glob("DTechBot - Minha build *.build"))
    assert len(mine) == 1
    saved = json.loads(mine[0].read_text(encoding="utf-8"))
    assert saved["skills"] == [{"id": "Metadata/Items/Gems/SkillGemRaiseZombie",
                                "support_skills": ["Metadata/Items/Gems/SupportGemMinionLife"]}]
    assert "Suas builds salvas" in await book.command("dtechbot volta pra build anterior")
    assert "Build do streamer: Infernalist nível 62" in book.context()

    again = BuildBook(data_dir=tmp_path / "builds", planner_dir=planner, tree_path=tree_path)
    await again.load()
    assert again.current.level == 62 and again.target.level == 90


def test_points_skip_free_and_weapon_set_nodes():
    data = json.loads(json.dumps(TREE))
    data["nodes"]["5"]["isFree"] = True  # a 1.0 tattoo: costs no point
    data["nodes"]["11"]["grantedPassivePoints"] = 2
    tree = PassiveTree(data)
    assert tree.main_points_used({1, 2, 3, 5}) == 2
    assert tree.main_points_used({1, 2, 3, 5}, {3}) == 1  # weapon-set node
    assert tree.granted_points({10, 11}) == 2
    assert tree.plan({1, 2, 5}, {1, 2}).refund == []  # never "refund" a free node
    xml = (
        '<PathOfBuilding2><Build level="81" className="Witch" ascendClassName="Infernalist"/>'
        '<Tree activeSpec="1"><Spec nodes="1,2,3"><WeaponSet1 nodes="3"/></Spec></Tree>'
        '<Skills><SkillSet><Skill enabled="true" source="Tree:17754">'
        '<Gem nameSpec="Summon Infernal Hound" gemId="Metadata/Items/Gem/SkillGemAscendancySummonInfernalHound"/>'
        "</Skill></SkillSet></Skills></PathOfBuilding2>"
    )
    c = base64.b64encode(zlib.compress(xml.encode())).decode().replace("+", "-").replace("/", "_")
    b = read_code(c)
    assert b.tree.weapon_set == {3}
    assert b.skills == []  # granted by a passive, not a gem to socket
