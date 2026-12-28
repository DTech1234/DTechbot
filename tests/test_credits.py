from src.brain import Brain
from src.config import _wake_words
from src.credits import CREDIT_LINE, CreditCommand, is_credit_command
from src.audio import is_wake
from src.safety import filter_output


def test_credit_commands():
    assert is_credit_command("!creditos")
    assert is_credit_command("  !Créditos por favor")
    assert is_credit_command("!dtechbot")
    assert not is_credit_command("quais os creditos?")
    assert not is_credit_command("")


def test_credit_command_cooldown():
    now = [0.0]
    cmd = CreditCommand(clock=lambda: now[0])
    assert cmd.should_answer("!creditos")
    now[0] = 30
    assert not cmd.should_answer("!creditos")
    now[0] = 61
    assert cmd.should_answer("!credits")
    assert not cmd.should_answer("oi")


def test_credit_line_survives_the_output_filter():
    # No link the filter or a link-blocking channel would remove.
    out = filter_output(CREDIT_LINE, 60, 500, ())
    assert "DTech1234/DTechbot" in out
    assert "Daniel Abreu" in out
    assert len(CREDIT_LINE) <= 500


def test_wake_words_add_another_bot_name():
    assert _wake_words("", "dtechbot") == ()
    assert _wake_words("robozinho", "DTechBot") == ("robozinho",)
    assert _wake_words("", "MeuBot") == ("meubot", "meu bot")
    assert is_wake("meu bot, que boss é esse?", _wake_words("", "meubot"))
    assert _wake_words("", "xbot") == ("xbot",)


def test_persona_uses_the_bot_account_name():
    assert "dtechbot" in Brain._load_persona("dtechbot").lower()
    persona = Brain._load_persona("meubot")
    assert "meubot" in persona
    assert "dtechbot" not in persona.lower()
