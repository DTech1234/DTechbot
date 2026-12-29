"""Game-helper mode: web search on demand, honest 'don't know', jokes for small talk."""
from __future__ import annotations

from src.brain import NOT_FOUND_LINES, NOT_SURE_LINES, SEARCHING_LINES, Brain, _search_query
from src.budget import CallBudget
from src.search import MAX_RESULT_CHARS, format_results
from tests.conftest import FakeProvider, chat, make_settings


class FakeSearch:
    def __init__(self, result: str | None = "Resumo: Malenia fica em Elphael, no fundo da Haligtree.") -> None:
        self.result, self.queries = result, []

    async def search(self, query: str) -> str | None:
        self.queries.append(query)
        return self.result


def _brain(clock, replies, searcher=None, **kw) -> tuple[Brain, FakeProvider]:
    provider = FakeProvider(replies)
    brain = Brain(
        make_settings(**kw), provider, CallBudget(8, 800, clock), clock,
        persona="p", blocklist=(), searcher=searcher,
    )
    return brain, provider


def _owner(text: str):
    return chat(text, login="streamer", is_broadcaster=True)


def test_search_query_parsing() -> None:
    assert _search_query("<SEARCH> elden ring malenia local") == "elden ring malenia local"
    assert _search_query("<search>: Malenia onde fica.") == "Malenia onde fica"
    assert _search_query("<SEARCH>") == ""
    assert _search_query("vai de força, mano") is None
    assert _search_query(None) is None


async def test_streamer_question_searches_then_answers(clock) -> None:
    search = FakeSearch()
    brain, provider = _brain(
        clock, ["<SEARCH> elden ring onde fica malenia", "Fica em Elphael, lá no fundo da Haligtree, mano!"],
        searcher=search,
    )
    sent: list[str] = []

    async def notify(text: str) -> None:
        sent.append(text)

    reply = await brain.respond_to(_owner("dtechbot, onde fica a Malenia?"), notify=notify)
    assert reply == "Fica em Elphael, lá no fundo da Haligtree, mano!"
    assert search.queries == ["elden ring onde fica malenia"]
    assert len(sent) == 1 and sent[0] in SEARCHING_LINES
    second_prompt = provider.calls[1][1]
    assert "<web>" in second_prompt and "Haligtree" in second_prompt
    assert "NÃO CONFIÁVEL" in second_prompt


async def test_search_finds_nothing_says_so(clock) -> None:
    brain, provider = _brain(clock, ["<SEARCH> jogo obscuro chefe"], searcher=FakeSearch(None))
    reply = await brain.respond_to(_owner("dtechbot, como mata esse chefe?"))
    assert reply in NOT_FOUND_LINES
    assert len(provider.calls) == 1  # no second LLM call without results


async def test_without_search_model_unsure_admits_it(clock) -> None:
    brain, _ = _brain(clock, ["<SEARCH> qualquer coisa"])
    reply = await brain.respond_to(_owner("dtechbot, qual o drop raro desse boss?"))
    assert reply in NOT_SURE_LINES


async def test_viewers_never_trigger_search(clock) -> None:
    search = FakeSearch()
    brain, provider = _brain(clock, ["<SEARCH> algo"], searcher=search)
    reply = await brain.respond_to(chat("@dtechbot onde fica X?", mentions_bot=True))
    assert search.queries == []
    assert reply in NOT_SURE_LINES
    assert "<SEARCH>" not in provider.calls[0][1]  # search isn't offered to viewers


async def test_streamer_gets_longer_replies_viewers_short(clock) -> None:
    long = " ".join(["palavra"] * 30)
    brain, _ = _brain(clock, long)
    assert await brain.respond_to(_owner("dtechbot, explica a build")) == long
    reply = await brain.respond_to(chat("@dtechbot explica", login="v1", mentions_bot=True))
    assert reply is None or len(reply.split()) <= 20


async def test_unprompted_never_searches(clock) -> None:
    search = FakeSearch()
    brain, _ = _brain(clock, "<SEARCH> algo", searcher=search)
    clock.advance(10_000)
    assert await brain.maybe_unprompted(b"jpeg") is None
    assert search.queries == []


def test_format_results_strips_urls_and_caps() -> None:
    data = {
        "answer": "Malenia fica em Elphael.",
        "results": [{"title": "Wiki", "url": "https://x.com/a", "content": "texto " * 200}] * 5,
    }
    out = format_results(data)
    assert out is not None and out.startswith("Resumo: Malenia")
    assert "https://" not in out and len(out) <= MAX_RESULT_CHARS
    assert format_results({}) is None


def test_vary_opener_drops_repeated_vocative() -> None:
    from src.brain import vary_opener

    assert vary_opener("Mano, pega esse loot!", ["Mano, cuidado aí"]) == "Pega esse loot!"
    assert vary_opener("Mano, pega esse loot!", ["Boa jogada"]) == "Mano, pega esse loot!"
    assert vary_opener("Rapaz! Que boss", ["rapaz, olha isso"]) == "Que boss"
    assert vary_opener("Mano!", ["Mano, oi"]) == "Mano!"  # nothing left: keep
    assert vary_opener("Manopla nova!", ["Mano, oi"]) == "Manopla nova!"


async def test_current_game_goes_into_prompt(clock) -> None:
    brain, provider = _brain(clock, ["Vai de Gaius, mano."])
    brain.game = "Anno 117: Pax Romana"
    await brain.respond_to(_owner("dtechbot qual o melhor aqui?"))
    assert "Anno 117: Pax Romana" in provider.calls[-1][1]


def test_search_query_drops_closing_tag() -> None:
    assert _search_query("<SEARCH> poe 2 unstuck command‹/SEARCH›") == "poe 2 unstuck command"
    assert _search_query("<SEARCH> poe 2 spirit</SEARCH>") == "poe 2 spirit"


async def test_pin_pauses_unprompted_until_streamer_talks(clock) -> None:
    from src.assistant import Command

    brain, _ = _brain(clock, ["<CMD> fixar: Volto em 5 minutos!", "Bem-vindo de volta!"])

    async def act(cmd, msg):
        assert isinstance(cmd, Command) and cmd.kind == "fixar"
        return ""  # pinned: the pinned text is the reply

    await brain.respond_to(_owner("dtechbot fixa que eu volto em 5 minutos"), act=act)
    assert brain.away
    clock.advance(10_000)
    assert await brain.maybe_unprompted(b"jpeg") is None
    await brain.respond_to(_owner("dtechbot voltei"))
    assert not brain.away


async def test_unprompted_prompt_lists_past_topics(clock) -> None:
    brain, provider = _brain(clock, ["Essa árvore de passivas é gigante!"])
    clock.advance(10_000)
    assert await brain.maybe_unprompted(b"jpeg")
    clock.advance(10_000)
    await brain.maybe_unprompted(b"jpeg")
    assert "Essa árvore de passivas é gigante!" in provider.calls[-1][1]
    assert "NÃO repita o assunto" in provider.calls[-1][1]


def test_game_switch_never_keeps_the_current_game() -> None:
    from src.assistant import Command
    from src.brain import _fix_game_switch

    cur = "Path of Exile 2"
    fixed = _fix_game_switch(Command("jogo", "Path of Exile 2"), "DTechBot, coloca o jogo de Ranking Clouds.", cur)
    assert fixed.arg == "Ranking Clouds"
    ok = Command("jogo", "Elden Ring")
    assert _fix_game_switch(ok, "troca o jogo pra élden rim", cur) is ok
    back = Command("jogo", "Path of Exile 2")  # really asked for the current one
    assert _fix_game_switch(back, "volta o jogo pra Path of Exile 2", cur) is back
