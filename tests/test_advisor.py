"""The build answer after Ctrl+C reaches the chat, and "o que eu melhoro" reads the character."""
import asyncio
from types import SimpleNamespace

from main import pack_lines
from src import twitch_bot
from src.advisor import could_beat, plan, plan_intent, weak_slots
from src.brain import is_strategy
from src.builds import BuildBook, build_intent
from src.knowledge import Entry, KnowledgeBase
from src.pob import PobBuild
from src.poe2item import parse_item
from src.poe2pt import PtTranslator
from src.twitch_bot import TwitchChat
from src.upgrade import judge, weights_for

STATS = {"Life": 1918, "EnergyShield": 933, "Spirit": 254, "SpiritUnreserved": 106,
         "FireResist": 69, "ColdResist": 78, "LightningResist": 71, "ChaosResist": 0}
GLOVES = "Rarity: RARE\nTorment Talons\nRighteous Cuffs\nItem Level: 54\n+54 to maximum Life\n+23% to Cold Resistance"
BODY = ("Rarity: RARE\nMorbid Mantle\nFlowing Raiment\nEnergy Shield: 297\nItem Level: 71\n+54 to Spirit\n"
        "+90 to maximum Life\n+40% to Fire Resistance")
AMULET = "Rarity: UNIQUE\nBonemeld\nGold Amulet\nItem Level: 69\n+2 to Level of all Minion Skills"


def _build(**gear) -> PobBuild:
    worn = {"Gloves": GLOVES, "Body Armour": BODY, "Amulet": AMULET} | gear
    return PobBuild(level=82, ascendancy="Infernalist", minions=True, stats=dict(STATS), gear=worn)


def _item(cls, rarity, base, *mods, ilvl=80, props=""):
    name = base if rarity in ("Normal", "Magic") else f"Doom Grip\n{base}"
    body = "--------\n" + "\n".join(mods) if mods else ""
    return parse_item(f"Item Class: {cls}\nRarity: {rarity}\n{name}\n--------\n{props}Item Level: {ilvl}\n{body}")


async def test_second_priority_line_waits_instead_of_being_dropped(tmp_path, monkeypatch):
    chat = TwitchChat(SimpleNamespace(min_send_interval_s=20.0, max_chars=300, help_max_chars=300,
                                      owner_id="1", bot_id="2", channel_login="x"), token_db=tmp_path / "t.db")
    said, now = [], [100.0]

    class Owner:
        async def send_message(self, text, **kw):
            said.append(text)
            return SimpleNamespace(sent=True, id="1")

    chat._client = SimpleNamespace(_http=SimpleNamespace(_app_token="t"), tokens={},
                                   create_partialuser=lambda *a: Owner())
    chat._guard._clock = lambda: now[0]

    async def sleep(s):
        now[0] += s

    monkeypatch.setattr(twitch_bot.asyncio, "sleep", sleep)
    assert await asyncio.gather(chat.send("a", priority=True), chat.send("b", priority=True)) == [True, True]
    assert said == ["a", "b"]
    assert await chat.send("c") is False  # unprompted lines still respect the 20 s gap


def test_pack_lines_joins_short_ones():
    assert pack_lines("📦 x → sucata\n🧩 vale\n\n") == ["📦 x → sucata 🧩 vale"]
    assert [len(p) for p in pack_lines("a" * 300 + "\n" + "b" * 300)] == [300, 300]


def test_plan_reads_the_character():
    build = _build()
    text = " ".join(plan(build))
    assert "fogo 69%, raio 71%" in text and "gelo" not in text.split(".")[0]
    assert "106 de 254" in text and "caos em 0%" in text
    assert [w.label for w in weak_slots(build)] == ["Luvas"]  # the unique amulet isn't judged
    assert "Luvas (item level 54)" in text and "Greater Essence" in text


def test_intents():
    for t in ("dtechbot o que eu melhoro na minha build", "qual o proximo upgrade",
              "esta na hora de dar uma turnada na nossa build", "to tomando uns hit muito duro",
              "to morrendo muito nos mapas"):
        assert plan_intent(t), t
    assert build_intent("DTechBot, como eu melhoro meu personagem?") == "plan"
    assert build_intent("dtechbot, essa é a minha build") == "mine"
    assert build_intent("qual a melhor build de monk?") is None
    assert is_strategy("essa fase do meu Atlas, eu devo usar uma pedraguia de quenível")
    assert not is_strategy("quanto vale um Temporalis?")


def test_copied_item_suggests_a_craft_only_when_it_can_win(tmp_path):
    book = BuildBook(data_dir=tmp_path, planner_dir=tmp_path)
    book.current = _build()
    good = _item("Gloves", "Rare", "Righteous Cuffs", "+45 to maximum Life", "+30% to Fire Resistance",
                 "+10 to Dexterity")
    line = book.judge(good)
    assert "dá pra craftar" in line and "Começa: " in line and "como crafto" in line
    assert "Base boa" in book.judge(_item("Gloves", "Normal", "Righteous Cuffs"))
    assert not could_beat(_item("Body Armours", "Normal", "Flowing Raiment"), book.current)
    assert not could_beat(_item("Amulets", "Normal", "Gold Amulet"), book.current)
    assert "Próximos passos" in book.craft(None)  # "o que eu crafto?" with nothing copied


def test_energy_shield_counts_for_a_hybrid_character():
    build = _build()
    assert weights_for(build)["es"] and "es" not in weights_for(PobBuild(level=82, stats={"Life": 2000}))
    more_life_no_es = _item("Body Armours", "Rare", "Plate", "+54 to Spirit", "+120 to maximum Life",
                            "+40% to Fire Resistance")
    assert "Vale equipar" not in judge(more_life_no_es, build)
    with_es = _item("Body Armours", "Rare", "Flowing Raiment", "+54 to Spirit", "+120 to maximum Life",
                    "+40% to Fire Resistance", props="Energy Shield: 420 (augmented)\n--------\n")
    assert "Energy Shield" in judge(with_es, build)


def test_portuguese_energy_shield_and_spirit_are_read():
    tr = PtTranslator({}, {}, [])
    item = parse_item(tr.translate("Classe do Item: Cetros\nRaridade: Raro\nX\nY\n--------\nEspírito: 100\n"
                                   "Escudo de Energia: 289 (augmented)\n--------\nNível do Item: 80\n"))
    assert (item.spirit, item.energy_shield) == (100, 289)


async def test_dying_in_another_game_is_not_a_poe2_question(tmp_path):
    book = BuildBook(data_dir=tmp_path, planner_dir=tmp_path)
    book.current = _build()
    assert await book.command("tô morrendo muito", poe2=False) is None
    assert "Próximos passos" in await book.command("tô morrendo muito", poe2=True)


def test_portuguese_names_find_the_entry():
    kb = KnowledgeBase([Entry("Raise Zombie", "skill gem", "Minion")], aliases={"Erguer Zumbi": "Raise Zombie"})
    assert [e.name for e in kb.find("o que faz o erguer zumbi?")] == ["Raise Zombie"]


async def test_strategy_question_searches_the_web_with_the_character_data():
    from src.brain import STRATEGY_TASK, Brain
    from src.budget import CallBudget
    from src.models import ChatMessage
    from tests.conftest import make_settings

    prompts, queries = [], []

    class LLM:
        async def complete(self, system, user, image_jpeg=None):
            prompts.append(user)
            return "<SEARCH> poe2 waystone tier" if len(prompts) == 1 else "Roda tier 11 primeiro."

    class Web:
        async def search(self, q):
            queries.append(q)
            return "Resumo: tier 11"

    brain = Brain(make_settings(), LLM(), CallBudget(8, 800), searcher=Web(),
                  knowledge=KnowledgeBase([Entry("Waystone (Tier 11)", "map", "Area Level: 75")]))
    brain.game = "Path of Exile 2"
    brain.build_context = lambda: "Fogo 69"
    reply = await brain.respond_to(ChatMessage(author_login="s", author_display="s", is_broadcaster=True,
                                               mentions_bot=True, text="que pedra-guia eu uso no atlas?"))
    assert queries == ["poe2 waystone tier"] and "tier 11" in reply
    assert "Fogo 69" in prompts[1] and "<web>" in prompts[1] and STRATEGY_TASK.strip()[:20] in prompts[1]


async def test_each_shortcut_sends_one_answer(tmp_path, monkeypatch):
    import main
    from src.loot import ItemChecks, LootAdvisor

    copy = ("Item Class: Gloves\nRarity: Rare\nDoom Grip\nRighteous Cuffs\n--------\nItem Level: 80\n--------\n"
            "+45 to maximum Life\n+30% to Fire Resistance\n+10 to Dexterity\n")

    async def copies(on_item, on_build=None, on_build_item=None):
        await on_item(copy)
        await on_build_item(copy)
        await on_build_item("")

    sent = []

    class Out:
        async def send(self, text, *, priority=False):
            sent.append(text)
            return True

    monkeypatch.setattr(main, "watch_items", copies)
    book = BuildBook(data_dir=tmp_path, planner_dir=tmp_path)
    book.current = _build()
    brain = SimpleNamespace(remember_item=lambda text: None)
    checks = ItemChecks()
    await main.loot_loop(brain, LootAdvisor(None, None), Out(), checks, True, book)
    assert len(sent) == 3
    market = next(s for s in sent if s.startswith("📦 Doom Grip"))
    build = next(s for s in sent if s.startswith("🧩 Doom Grip"))
    assert "🧩" not in market and "Começa: " in build
    assert any("Não vi o item" in s for s in sent)
    assert checks.last_item().name == "Doom Grip"  # "como crafto" works after either shortcut
    sent.clear()
    await main.loot_loop(brain, LootAdvisor(None, None), Out(), ItemChecks(), False, book)
    assert not any(s.startswith("📦") for s in sent) and len(sent) == 2  # Shift always answers


async def test_slow_market_check_does_not_delay_the_build_answer(tmp_path, monkeypatch):
    import asyncio

    import main
    from src.loot import ItemChecks, LootAdvisor

    copy = "Item Class: Gloves\nRarity: Rare\nDoom Grip\nRighteous Cuffs\n--------\n+45 to maximum Life\n"
    order = []

    class Slow(LootAdvisor):
        async def check(self, item):
            await asyncio.sleep(0.05)
            return await super().check(item)

    class Out:
        async def send(self, text, *, priority=False):
            order.append(text[0])
            return True

    async def copies(on_item, on_build=None, on_build_item=None):
        await on_item(copy)
        await asyncio.sleep(0.01)
        await on_build_item(copy)

    monkeypatch.setattr(main, "watch_items", copies)
    book = BuildBook(data_dir=tmp_path, planner_dir=tmp_path)
    brain = SimpleNamespace(remember_item=lambda text: None)
    await main.loot_loop(brain, Slow(None, None), Out(), ItemChecks(), True, book)
    assert order == ["🧩", "📦"]


def test_stats_questions_are_answered_from_the_build():
    for said in ("DTechBot, como estão as minhas resistências?", "verifica minhas resistencias dtechbot",
                 "DTechBot, consegue verificar as resistências que eu tenho?", "quanto de vida eu tenho?",
                 "quanto spirit eu tenho livre?"):
        assert build_intent(said) == "stats", said
    for said in ("como aumento minha resistência a raio?", "qual resistência eu priorizo?",
                 "minhas resistências dão pra mapa tier 12?", "qual a resistência desse boss?",
                 "como está a minha vida?", "quanto de vida meus minions têm?"):
        assert build_intent(said) != "stats", said


async def test_stats_answer(tmp_path):
    book = BuildBook(data_dir=tmp_path, planner_dir=tmp_path)
    assert "me passa a sua build" in await book.command("como estão minhas resistências?")
    book.current = _build()
    text = await book.command("como estão minhas resistências?")
    assert "fogo 69%, gelo 78%, raio 71%, caos 0%" in text and "fogo e raio" in text
    assert "1918" in await book.command("quanto de vida eu tenho?")
    assert await book.command("como estão minhas resistências?", poe2=False) is None
