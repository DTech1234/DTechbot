from __future__ import annotations

from src.assistant import (
    Assistant, Command, ProfanityWatch, find_profanity, load_words, match_user,
    parse_command, streamer_asked_for,
)
from src.brain import Brain
from src.budget import CallBudget
from tests.conftest import FakeClock, FakeProvider, chat, make_settings

WORDS = ("porra", "filho da puta", "cu")


def test_find_profanity_whole_words_only() -> None:
    assert find_profanity("que PORRA é essa", WORDS) == "porra"
    assert find_profanity("seu filho da puta", WORDS) == "filho da puta"
    assert find_profanity("cuidado com o boss", WORDS) is None  # "cu" inside a word
    assert find_profanity("escudo e cura", WORDS) is None


def test_default_list_loads() -> None:
    words = load_words()
    assert "porra" in words and "caralho" in words


def test_watch_warns_politely_with_cooldowns() -> None:
    clock = FakeClock()
    watch = ProfanityWatch(WORDS, per_user_s=600, global_s=30, clock=clock)
    first = watch.check(chat("porra, morri", login="ana"))
    assert first and "@ana" in first
    assert watch.check(chat("porra de novo", login="ana")) is None  # global cooldown
    clock.advance(31)
    assert watch.check(chat("porra", login="ana")) is None  # per-user cooldown
    assert watch.check(chat("porra", login="bia"))
    assert watch.check(chat("oi gente", login="caio")) is None


def test_watch_never_warns_streamer_or_mods() -> None:
    watch = ProfanityWatch(WORDS)
    assert watch.check(chat("porra", login="s", is_broadcaster=True)) is None
    assert watch.check(chat("porra", login="m", is_mod=True)) is None


def test_parse_command() -> None:
    assert parse_command("<CMD> titulo: Zerando Anno 117") == Command("titulo", "Zerando Anno 117")
    assert parse_command("<CMD> jogo: Elden Ring") == Command("jogo", "Elden Ring")
    assert parse_command("<CMD> limpar") == Command("limpar")
    assert parse_command("<CMD> timeout: @fulano 5") == Command("timeout", "fulano", 5)
    assert parse_command("<CMD> timeout: fulano") == Command("timeout", "fulano", 10)
    assert parse_command("<CMD> timeout: fulano 999").minutes == 60
    assert parse_command("<CMD> banir: fulano") is None
    assert parse_command("<CMD> titulo: Expedições Romanas </CMD>") == Command("titulo", "Expedições Romanas")
    assert parse_command("bora jogar") is None


def test_streamer_intent_guard() -> None:
    assert streamer_asked_for(Command("limpar"), "dtechbot, limpa o chat")
    assert streamer_asked_for(Command("titulo", "x"), "muda o título pra X")
    assert streamer_asked_for(Command("jogo", "x"), "troca a categoria")
    assert not streamer_asked_for(Command("limpar"), "dtechbot, que boss é esse?")
    # Asking for a suggestion is not an order (live bug 2026-12-12)
    assert not streamer_asked_for(Command("titulo", "x"), "E, DTechBot, sugeriria um bom título para essa live")
    assert not streamer_asked_for(Command("titulo", "x"), "que tipo de título você usaria para esse jogo?")
    assert streamer_asked_for(Command("titulo", "x"), "coloca esse título aí")
    assert streamer_asked_for(Command("jogo", "x"), "dtechbot, troca o jogo pra Elden Ring")


def test_match_user_fuzzy() -> None:
    known = ["fulano_123", "joaogamer", "ana"]
    assert match_user("fulano 123", known) == "fulano_123"
    assert match_user("joão gamer", known) == "joaogamer"
    assert match_user("zzz", known) is None


class FakeControls:
    def __init__(self, ok: bool = True) -> None:
        self.ok = ok
        self.calls: list[tuple] = []

    async def set_title(self, title):
        self.calls.append(("title", title)); return self.ok

    async def set_game(self, name):
        self.calls.append(("game", name)); return "Elden Ring" if self.ok else None

    async def clear_chat(self):
        self.calls.append(("clear",)); return self.ok

    async def timeout_user(self, user_id, minutes, reason):
        self.calls.append(("timeout", user_id, minutes)); return self.ok

    async def find_user_id(self, login):
        return None


def _owner(text: str):
    return chat(text, login="streamer", is_broadcaster=True)


async def test_title_game_clear_run_directly() -> None:
    c = FakeControls()
    a = Assistant(c)
    assert "Zerando" in await a.run(Command("titulo", "Zerando"), _owner("muda o título pra Zerando"))
    assert "Elden Ring" in await a.run(Command("jogo", "elden"), _owner("muda o jogo pra elden"))
    assert "limp" in (await a.run(Command("limpar"), _owner("limpa o chat"))).lower()
    assert c.calls == [("title", "Zerando"), ("game", "elden"), ("clear",)]


async def test_command_without_streamer_intent_is_ignored() -> None:
    c = FakeControls()
    a = Assistant(c)
    await a.run(Command("limpar"), _owner("dtechbot, gostou do boss?"))
    assert c.calls == []


async def test_timeout_needs_confirmation() -> None:
    clock = FakeClock()
    c = FakeControls()
    a = Assistant(c, clock=clock)
    a.observe(chat("oi", login="fulano_123", author_id="777"))
    ask = await a.run(Command("timeout", "fulano 123", 5), _owner("dá timeout no fulano"))
    assert "@fulano_123" in ask and "confirma" in ask
    assert c.calls == []
    assert await a.handle_pending(_owner("pode crer")) is None  # not an explicit confirm
    done = await a.handle_pending(_owner("dtechbot, confirma"))
    assert done and "fulano_123" in done
    assert c.calls == [("timeout", "777", 5)]


async def test_timeout_cancel_and_expiry() -> None:
    clock = FakeClock()
    c = FakeControls()
    a = Assistant(c, clock=clock)
    a.observe(chat("oi", login="bob", author_id="1"))
    await a.run(Command("timeout", "bob"), _owner("timeout no bob"))
    assert "cancelado" in await a.handle_pending(_owner("não, cancela"))
    await a.run(Command("timeout", "bob"), _owner("timeout no bob"))
    clock.advance(60)
    assert await a.handle_pending(_owner("confirma")) is None
    assert c.calls == []


async def test_viewer_cannot_confirm() -> None:
    c = FakeControls()
    a = Assistant(c)
    a.observe(chat("oi", login="bob", author_id="1"))
    await a.run(Command("timeout", "bob"), _owner("timeout no bob"))
    assert await a.handle_pending(chat("confirma", login="bob")) is None
    assert c.calls == []


async def test_brain_routes_command_to_act(clock) -> None:
    provider = FakeProvider("<CMD> titulo: Zerando Anno 117")
    brain = Brain(make_settings(), provider, CallBudget(8, 800, clock), clock, persona="p", blocklist=())
    seen = []

    async def act(cmd, msg):
        seen.append(cmd)
        return "Título trocado: Zerando Anno 117"

    reply = await brain.respond_to(_owner("dtechbot, muda o título pra Zerando Anno 117"), act=act)
    assert reply == "Título trocado: Zerando Anno 117"
    assert seen == [Command("titulo", "Zerando Anno 117")]
    assert "<CMD> titulo" in provider.calls[0][1]


async def test_viewer_command_output_is_not_executed(clock) -> None:
    provider = FakeProvider("<CMD> limpar")
    brain = Brain(make_settings(), provider, CallBudget(8, 800, clock), clock, persona="p", blocklist=())
    seen = []

    async def act(cmd, msg):
        seen.append(cmd)
        return "x"

    reply = await brain.respond_to(chat("@dtechbot limpa o chat", mentions_bot=True), act=act)
    assert seen == []
    assert reply and "<CMD>" not in reply and "CMD" not in reply  # never leaks the token


async def test_bot_never_swears(clock) -> None:
    provider = FakeProvider("porra, que boss difícil")
    brain = Brain(
        make_settings(), provider, CallBudget(8, 800, clock), clock,
        persona="p", blocklist=(), profanity=("porra",),
    )
    reply = await brain.respond_to(_owner("dtechbot, e esse boss?"))
    assert reply and "porra" not in reply.lower()  # falls back to a clean joke


async def test_suggestion_request_gets_no_command_option(clock) -> None:
    provider = FakeProvider("Que tal 'Construindo Roma sem dormir'?")
    brain = Brain(make_settings(), provider, CallBudget(8, 800, clock), clock, persona="p", blocklist=())
    seen = []

    async def act(cmd, msg):
        seen.append(cmd)
        return "x"

    reply = await brain.respond_to(
        _owner("DTechBot, você poderia sugerir um título para essa live?"), act=act
    )
    assert reply == "Que tal 'Construindo Roma sem dormir'?"
    assert "<CMD>" not in provider.calls[0][1]
    assert seen == []


def test_might_be_command() -> None:
    from src.assistant import might_be_command

    assert might_be_command("dtechbot, muda o título para X")
    assert might_be_command("consegue limpar o chat pra mim?")
    assert might_be_command("dá um timeout no fulano")
    assert not might_be_command("DTechBot sugere um título para essa live.")
    assert not might_be_command("você tem alguma sugestão de título para nossa Live de Anno 117?")


class PinControls(FakeControls):
    async def pin_message(self, text):
        self.calls.append(("pin", text)); return self.ok

    async def unpin_message(self):
        self.calls.append(("unpin",)); return self.ok


def test_parse_pin_commands() -> None:
    assert parse_command("<CMD> fixar: Fui almoçar, volto às 13h!") == Command("fixar", "Fui almoçar, volto às 13h!")
    assert parse_command("<CMD> fixar: /ban fulano") == Command("fixar", "ban fulano")  # never a chat command
    assert parse_command("<CMD> desfixar") == Command("desfixar")
    assert parse_command("<CMD> fixar: Volto às 13h PogChamp</p>") == Command("fixar", "Volto às 13h PogChamp")


async def test_pin_and_unpin() -> None:
    from src.assistant import might_be_command

    c = PinControls()
    a = Assistant(c)
    req = "DTechBot fixa um comentario falando que fui almoçar e volto 13 horas"
    assert might_be_command(req)
    assert await a.run(Command("fixar", "Fui almoçar, volto às 13h!"), _owner(req)) == ""
    assert await a.run(Command("desfixar"), _owner("dtechbot, desfixa aquilo")) == "Desfixado!"
    assert c.calls == [("pin", "Fui almoçar, volto às 13h!"), ("unpin",)]
    assert not might_be_command("dtechbot, qual sua opinião sobre esse boss?")


def test_unpin_phrases_from_live_log() -> None:
    for said in (
        "DTechBot, voltei mais cedo, pode desafixar o comentário.",
        "DTechBot, já um sei, pode tirar o comentário que está fixado.",
        "DTechBot pode tirar o comentário que está fixado, já voltei do almoço.",
    ):
        assert streamer_asked_for(Command("desfixar"), said), said


def test_voice_variants_seen_live_2026_12_13() -> None:
    from src.assistant import Command, streamer_asked_for

    assert streamer_asked_for(Command("limpar"), "DTechBot, Limbo Shatch, per favor.")
    assert streamer_asked_for(Command("fixar", "x"), "DTechBot, fixo a mensagem que eu volto já.")


def test_pick_category_handles_misheard_names() -> None:
    from types import SimpleNamespace as G

    from src.twitch_bot import pick_category

    games = [G(name=n) for n in ("Warzone", "Call of Duty: Warzone", "World of Warcraft", "Call of Duty")]
    assert pick_category("Calafdote and Warzone", games).name == "Call of Duty: Warzone"
    assert pick_category("call of duty", games).name == "Call of Duty"  # exact wins
    assert pick_category("Elden Ring", games) is None  # nothing close: don't guess


def test_profanity_toggle_by_streamer_words() -> None:
    from src.assistant import profanity_toggle

    assert profanity_toggle("dtechbot, liga os avisos de palavrão") is True
    assert profanity_toggle("DTechBot ativa o aviso de palavrões") is True
    assert profanity_toggle("dtechbot desliga os avisos de palavrão") is False
    assert profanity_toggle("dtechbot, desativa o aviso de palavrões") is False
    assert profanity_toggle("dtechbot para de avisar os palavrões") is False
    assert profanity_toggle("dtechbot não precisa avisar palavrão") is False
    assert profanity_toggle("dtechbot liga o chat") is None
    assert profanity_toggle("dtechbot, qual palavra mágica abre a porta?") is None


def test_watch_disabled_is_silent_until_enabled() -> None:
    watch = ProfanityWatch(WORDS, enabled=False)
    assert watch.check(chat("porra, morri", login="ana")) is None
    watch.enabled = True
    assert watch.check(chat("porra, morri", login="ana"))
