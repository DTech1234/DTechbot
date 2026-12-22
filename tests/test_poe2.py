"""PoE2 coach: poe2db parsing, local knowledge lookups, poe.ninja prices, brain wiring."""
from __future__ import annotations

from src import poe2db
from src.brain import NOT_SURE_LINES, Brain
from src.budget import CallBudget
from src.knowledge import Entry, KnowledgeBase, NameIndex, is_poe2, normalize
from src.prices import Price, PriceBook, _slim, wants_price
from tests.conftest import FakeProvider, chat, make_settings

# ----- poe2db parsing ---------------------------------------------------------
CARDS = """
<div class="row"><div class="col"><div class="d-flex"><a class="UniqueItem" href="/us/Winters_Bite">
<span class="uniqueName">Winter&#39;s Bite</span> <span class="uniqueTypeLine">Glass Shank</span></a>
<div>Daggers</div><div class="explicitMod">Adds <span class='mod-value'>(8<span class="ndash">—</span>10)</span> Cold Damage</div>
</div></div><div class="col"><div class="card name-value p-1"><div class="name">Hash</div><div class="value">1</div></div></div>
<div class="col"><a href="/us/Resolute_Technique">Resolute Technique</a><div class="explicitMod">Never deal Critical Hits</div></div>
</div><p>Wikis Content is available under CC BY-NC-SA 3.0</p><div class="col"><a href="x">Footer</a></div>
"""

HOVER = """<div class="itemName">Unearth</div><div class="secDescrText">Raise spikes of bone.</div>
<div class="explicitMod"><span class="secondary collapse">bone cone angle [40]</span></div>
<div class="explicitMod">Limit <span>(8 — 20)</span> Bone Constructs</div>
<div>Skills can be managed in the Skills Panel.</div>"""


def test_parse_cards_names_text_and_skips_noise() -> None:
    cards = poe2db.parse_cards(CARDS)
    assert [n for n, _ in cards] == ["Winter's Bite", "Resolute Technique"]  # no metadata, no footer
    assert "Adds (8 — 10) Cold Damage" in cards[0][1]


def test_parse_hover_drops_internal_stats() -> None:
    name, text = poe2db.parse_hover(HOVER)
    assert name == "Unearth"
    assert "Limit (8 — 20) Bone Constructs" in text
    assert "cone angle" not in text and "Skills Panel" not in text


def test_hover_url_and_version() -> None:
    assert poe2db.hover_url("?s=abc%3D").startswith("https://poe2db.tw/us/hover?s=abc")
    assert poe2db.hover_url("https://cdn.poe2db.tw/x") == "https://cdn.poe2db.tw/x"
    assert poe2db.page_version("Version 1.0.0 ... Version 1.0.0C ... Version 1.0.0B") == "1.0.0C"


def test_ascendancy_links_only_from_base_classes() -> None:
    page = (
        '<div class="col"><a href="Witch">Witch</a><a href="Infernalist">Infernalist</a>'
        '<a href="Lich">Lich</a></div><div class="col"><a href="x">Beidat\'s Gaze</a>'
        '<a href="Witch">Witch</a></div>'
    )
    assert poe2db.ascendancy_links(page) == [("Witch", "Infernalist"), ("Witch", "Lich")]


# ----- knowledge base ---------------------------------------------------------
ENTRIES = [
    Entry("Skeletal Sniper", "skill gem", "Skeletal Sniper | Minion | Summons a skeleton archer"),
    Entry("Raise Zombie", "skill gem", "Raise Zombie | Minion | Physical, Duration, Undead | Consume a Corpse to create a Zombie"),
    Entry("Temporalis", "unique", "Temporalis Silk Robe | Skills have -2 seconds to Cooldown"),
    Entry("Infernalist", "ascendancy", "Ascendancy of the Witch. Nodes: Loyal Hellhound"),
    Entry("Minion Instability", "support gem", "Minion Instability | Support | Fire, Minion | Minions explode when on Low Life"),
]


def test_normalize() -> None:
    assert normalize("Winter's  Bite!") == "winters bite"
    assert normalize("Árvore Passiva") == "arvore passiva"


def test_find_exact_and_fuzzy_names() -> None:
    kb = KnowledgeBase(ENTRIES)
    assert [e.name for e in kb.find("dtechbot, o skeletal sniper é bom?")] == ["Skeletal Sniper"]
    # voice transcription garbles names
    assert [e.name for e in kb.find("e esse skeletal snyper aí")] == ["Skeletal Sniper"]
    assert kb.find("bora farmar um mapa") == []
    assert [e.name for e in KnowledgeBase([Entry("Lich", "ascendancy", "x")]).find("o lich é bom?")] == ["Lich"]


def test_single_common_words_never_match() -> None:
    idx = NameIndex(["Life", "Spark", "Contagion"])
    assert idx.find("minha life tá baixa") == []
    assert idx.find("contagion ou spark?") == ["Contagion", "Spark"]


def test_search_ranks_by_keywords() -> None:
    kb = KnowledgeBase(ENTRIES)
    assert kb.search("zombie corpse")[0].name == "Raise Zombie"
    assert kb.search("de que para o") == []


def test_context_is_bounded_and_labelled() -> None:
    kb = KnowledgeBase(ENTRIES, {"game_version": "1.0.0C", "built": "2026-12-21"})
    ctx = kb.context("temporalis vale?", max_chars=300)
    assert ctx.startswith("[unique] Temporalis:")
    assert len(ctx) <= 300
    assert kb.label == "versão do jogo 1.0.0C, dados de 2026-12-21"
    assert kb.context("nada a ver") is None


def test_is_poe2() -> None:
    assert is_poe2("Path of Exile 2")
    assert not is_poe2("Path of Exile")
    assert not is_poe2(None)


# ----- prices -----------------------------------------------------------------
def _book(tmp_path, clock=lambda: 10_000.0) -> PriceBook:
    book = PriceBook("me@example", "Conquerors", cache_path=tmp_path / "p.json", clock=clock)
    book._bodies = {
        "exchange:Currency": _slim({
            "core": {"rates": {"exalted": 300.0}},
            "items": [{"id": "divine", "name": "Divine Orb"}, {"id": "alch", "name": "Orb of Alchemy"}],
            "lines": [{"id": "divine", "primaryValue": 1.0}, {"id": "alch", "primaryValue": 0.003}],
        }),
        "stash:UniqueArmours": _slim({
            "core": {"rates": {"exalted": 300.0}},
            "lines": [
                {"name": "Temporalis", "baseType": "Silk Robe", "primaryValue": 12.5, "listingCount": 19},
                {"name": "Temporalis", "baseType": "Silk Robe", "primaryValue": 99, "listingCount": 2, "corrupted": True},
                {"name": "Hateforge", "baseType": "Moulded Mitts", "primaryValue": 0.1, "listingCount": 3},
            ],
        }),
    }
    book._rebuild()
    book.updated = 10_000.0 - 600
    return book


def test_user_agent_has_contact(tmp_path) -> None:
    assert "contact: me@example" in PriceBook("me@example", cache_path=tmp_path / "x").user_agent


def test_price_lookup_and_format(tmp_path) -> None:
    book = _book(tmp_path)
    assert book.exalted_per_divine == 300.0
    [p] = book.find("quanto vale a temporalis?")
    assert p == Price("Temporalis", "UniqueArmours", 12.5, 19, "Silk Robe")  # corrupted ignored
    assert book.format_value(12.5) == "~12.5 divine"
    assert book.format_value(0.1) == "~30 exalted"
    assert book.format_value(0.002) == "~0.6 exalted"
    assert book.format_value(0.0001) == "menos de 0.1 exalted (quase nada)"
    assert book.find("quanto ta a divine?")[0].name == "Divine Orb"  # short name
    assert book.find("um orb of alchemy")[0].name == "Orb of Alchemy"
    assert "preço incerto" in book.fmt(book.find("hateforge")[0])


def test_price_context(tmp_path) -> None:
    book = _book(tmp_path)
    ctx = book.context("temporalis vale quanto?")
    assert "liga Conquerors, atualizado há 10 min" in ctx and "Temporalis (Silk Robe)" in ctx
    vague = book.context("o que vale a pena vender?")
    assert "Drops de troca que mais valem" in vague
    assert "Divine Orb" in vague and "Temporalis" not in vague  # uniques are asked by name
    assert book.context("bora jogar") is None
    assert wants_price("isso vende?") and not wants_price("bora")


def test_price_cache_roundtrip(tmp_path) -> None:
    book = _book(tmp_path)
    book._save_cache()
    again = PriceBook(cache_path=tmp_path / "p.json", clock=lambda: 10_000.0)
    assert again.ready and again.league == "Conquerors"
    assert again.find("temporalis")[0].divine == 12.5
    assert not again.due()


# ----- brain wiring -----------------------------------------------------------
def _coach(clock, replies, game="Path of Exile 2", **kw) -> tuple[Brain, FakeProvider]:
    provider = FakeProvider(replies)
    brain = Brain(
        make_settings(coach_max_words=60, coach_max_chars=450), provider,
        CallBudget(8, 800, clock), clock, persona="p", blocklist=(),
        knowledge=KnowledgeBase(ENTRIES, {"game_version": "1.0.0C", "built": "2026-12-21"}),
        **kw,
    )
    brain.game = game
    return brain, provider


def _owner(text: str):
    return chat(text, login="streamer", is_broadcaster=True)


async def test_coach_puts_game_data_in_prompt(clock) -> None:
    brain, provider = _coach(clock, ["Temporalis dá -2s de cooldown nas skills, brabo pra minion!"])
    reply = await brain.respond_to(_owner("dtechbot, o que faz a temporalis?"))
    assert reply.startswith("Temporalis")
    prompt = provider.calls[0][1]
    assert "<dados_poe2>" in prompt and "Skills have -2 seconds" in prompt
    assert "coach PRO de Path of Exile 2" in prompt
    assert prompt.index("<dados_poe2>") < prompt.index("Tarefa:")


async def test_coach_off_for_other_games(clock) -> None:
    brain, provider = _coach(clock, ["boa!"], game="Elden Ring")
    await brain.respond_to(_owner("dtechbot, o que faz a temporalis?"))
    assert "<dados_poe2>" not in provider.calls[0][1]


async def test_search_answers_from_local_data_without_web(clock) -> None:
    class NoWeb:
        async def search(self, query):  # pragma: no cover - must not be called
            raise AssertionError("web search used")

    brain, provider = _coach(
        clock, ["<SEARCH> Raise Zombie corpse", "Raise Zombie consome um Corpse pra criar o zumbi!"],
        searcher=NoWeb(),
    )
    reply = await brain.respond_to(_owner("dtechbot, como funciona o zumbi?"))
    assert reply == "Raise Zombie consome um Corpse pra criar o zumbi!"
    assert "Consume a Corpse" in provider.calls[1][1]


async def test_viewer_gets_local_lookup_but_never_web(clock) -> None:
    brain, provider = _coach(clock, ["<SEARCH> unknown thing xyz"])
    reply = await brain.respond_to(chat("@dtechbot o que é xyz?", mentions_bot=True))
    assert reply in NOT_SURE_LINES
    assert len(provider.calls) == 1


def test_class_entry_brings_its_ascendancies() -> None:
    kb = KnowledgeBase(ENTRIES + [Entry("Lich", "ascendancy", "Ascendancy of the Witch. Notables: x")])
    ctx = kb.context("quais as ascendências da witch?")
    assert "[class] Witch" in ctx and "Ascendancies: Infernalist, Lich" in ctx
    assert "[ascendancy] Infernalist" in ctx and "[ascendancy] Lich" in ctx


def test_support_question_lists_fitting_supports() -> None:
    kb = KnowledgeBase(ENTRIES + [
        Entry("Spell Echo", "support gem", "Spell Echo | Support | Spell | Repeats"),
        Entry("Brutus' Brain", "support gem", "Brutus' Brain | Support, Lineage, Minion | Tier: 1"),
        Entry("Brutus' Brain", "lineage support gem", "Brutus' Brain | Support, Lineage, Minion | Tier: 1"),
    ])
    ctx = kb.context("que suporte eu coloco no raise zombie?")
    assert "com tags em comum com Raise Zombie" in ctx
    assert "Minion Instability" in ctx and ctx.count("Brutus' Brain") == 1
    assert "Spell Echo" not in ctx
    assert "suporte" not in (kb.context("o que faz o raise zombie?") or "").split("]")[0]
