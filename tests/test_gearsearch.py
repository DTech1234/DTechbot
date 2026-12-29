import asyncio

from src import gearsearch
from src.builds import BuildBook, build_intent
from src.pob import PobBuild


class FakeTrade:
    league = "Fate of the Vaal"

    def __init__(self):
        self.queries = []

    async def search_id(self, query, *, max_wait_s=30.0):
        self.queries.append(query)
        return f"id{len(self.queries)}", 7


def test_minion_slots_and_query():
    labels = [s.label for s in gearsearch.slots(81, True)]
    assert labels[:2] == ["Cetro", "Amuleto"] and "Botas" in labels
    q = gearsearch.query(gearsearch.slots(81, True)[0], 81)["query"]
    assert q["filters"]["req_filters"]["filters"]["lvl"] == {"max": 81}
    assert q["filters"]["type_filters"]["filters"]["category"] == {"option": "weapon.sceptre"}
    spirit = q["stats"][1]  # two "% increased Spirit" ids: either one
    assert spirit["type"] == "count" and len(spirit["filters"]) == 2
    low = gearsearch.slots(20, False)
    assert min(n.min for s in low for n in s.needs) < 20  # lower bars at low level


def test_gear_intent():
    assert build_intent("dtechbot, procura equipamento pra minha build") == "gear"
    assert build_intent("dtechbot monta os links de equipamento") == "gear"
    assert build_intent("dtechbot quanto vale esse anel no trade?") is None


async def test_gear_search_writes_page(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(gearsearch.webbrowser, "open", lambda url: opened.append(url))
    trade = FakeTrade()
    book = BuildBook(data_dir=tmp_path, planner_dir=tmp_path / "bp", tree_path=tmp_path / "t.json", trade=trade)
    sent = []

    async def notify(text):
        sent.append(text)

    book.notify = notify
    assert "Primeiro me passa" in book.start_gear_search()
    book.current = PobBuild(level=81, class_name="Witch", ascendancy="Infernalist", minions=True)
    assert "nível 81" in book.start_gear_search()
    await book._gear_task
    page = (tmp_path / "equipamento.html").read_text(encoding="utf-8")
    assert "trade2/search/poe2/Fate%20of%20the%20Vaal/id1" in page and "7 à venda" in page
    assert opened and sent and "buscas pro nível 81" in sent[0]
    assert "http" not in sent[0]  # links stay on the page, never in chat
