"""Stream assistant: polite profanity warnings and streamer-only channel commands.

Pure logic here (testable without Twitch). The Twitch calls live in twitch_bot.TwitchChat.
Commands come from the LLM as one line `<CMD> kind: argument`, only when replying to the
streamer, and are double-checked against the streamer's own words before running.
"""
from __future__ import annotations

import difflib
import logging
import random
import re
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from src.models import ChatMessage

log = logging.getLogger(__name__)

PROFANITY_PATH = Path(__file__).parent / "persona" / "profanity.txt"
CMD_TOKEN = "<CMD>"
_CMD_RE = re.compile(r"<\s*CMD\s*>\s*:?\s*([a-zA-Zçã]+)\s*:?\s*(.*)", re.IGNORECASE)

# The streamer's own message must contain one of these for a command to run, so a
# confused model (or text injected through chat) can't trigger an action on its own.
# Title/game also need an order verb: "qual seria um bom título?" asks for a suggestion,
# "muda o título para X" is an order (live bug 2026-12-12).
_ORDER_VERBS = (
    "muda", "mude", "mudar", "troca", "troque", "trocar", "coloca", "coloque", "colocar",
    "bota", "bote", "botar", "poe", "ponha", "por o", "altera", "altere", "alterar",
    "define", "defina", "atualiza", "atualize", "seta", "change", "set",
)
_INTENT = {
    "titulo": ("titul", "title", "nome da live"),
    "jogo": ("jogo", "game", "categoria"),
    "limpar": ("limp", "apag", "clear", "limbo"),  # Whisper: "Limbo Chat", "Limbo Shatch"
    "timeout": ("timeout", "time out", "taimaute", "castigo", "silenci", "cala", "suspend"),
    "fixar": ("fixa", "fixe", "fixo"),  # not "pin": it is inside "opiniao"
    # "desafixar" is how Whisper often spells it; "tirar o comentário que está fixado" too
    "desfixar": ("desfix", "desafix", "fixado", "fixada", "unpin"),
}
_NEEDS_ORDER_VERB = ("titulo", "jogo")
_KIND_ALIASES = {
    "titulo": "titulo", "title": "titulo",
    "jogo": "jogo", "game": "jogo", "categoria": "jogo",
    "limpar": "limpar", "clear": "limpar", "limpa": "limpar",
    "timeout": "timeout",
    "fixar": "fixar", "fixa": "fixar", "pin": "fixar",
    "desfixar": "desfixar", "desfixa": "desfixar", "unpin": "desfixar",
}

WARNING_LINES = (
    "@{user} opa, sem palavrão aqui, por favor! Bora manter o chat de boa.",
    "@{user} calma, guerreiro! Segura o palavrão que aqui é chat família.",
    "@{user} eita, olha a boca! Sem palavrão no chat, beleza?",
    "@{user} xiu! Palavrão não, mano. O chat agradece.",
)

DEFAULT_TIMEOUT_MIN = 10
MAX_TIMEOUT_MIN = 60
CONFIRM_WINDOW_S = 45.0
_CONFIRM_RE = re.compile(r"\bconfirm\w*", re.IGNORECASE)  # only an explicit "confirma"
_CANCEL_RE = re.compile(r"\b(n[aã]o|cancel\w*|deixa|esquece)\b", re.IGNORECASE)


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def load_words(path: Path = PROFANITY_PATH) -> tuple[str, ...]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        log.warning("%s missing; profanity warnings are off", path.name)
        return ()
    return tuple(_norm(w) for w in lines if w.strip() and not w.lstrip().startswith("#"))


def find_profanity(text: str, words: tuple[str, ...]) -> str | None:
    """First listed word/phrase found as whole word(s) in the text, else None."""
    padded = f" {_norm(text)} "
    for w in words:
        if w and f" {w} " in padded:
            return w
    return None


_PROFANITY_TOPIC_RE = re.compile(r"palavr|xinga|aviso")
_TOGGLE_OFF_RE = re.compile(r"\b(?:desativ\w*|deslig\w*|para\s+de|pare\s+de|chega\s+de|nao\s+(?:precisa|liga|avis\w*))\b")
_TOGGLE_ON_RE = re.compile(r"\b(?:ativ\w*|reativ\w*|lig\w*|volt\w*\s+a\s+avisar)\b")


def profanity_toggle(text: str) -> bool | None:
    """True/False when the streamer asks to turn profanity warnings on/off, else None."""
    t = _norm(text)
    if not _PROFANITY_TOPIC_RE.search(t):
        return None
    if _TOGGLE_OFF_RE.search(t):  # first: "desativa"/"desliga" contain "ativa"/"liga"
        return False
    if _TOGGLE_ON_RE.search(t):
        return True
    return None


class ProfanityWatch:
    """Decides when to post a polite warning. Streamer and mods are never warned."""

    def __init__(
        self,
        words: tuple[str, ...],
        *,
        enabled: bool = True,
        per_user_s: float = 600.0,
        global_s: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
        rng: random.Random | None = None,
    ) -> None:
        self._words = words
        self.enabled = enabled
        self._per_user = per_user_s
        self._global = global_s
        self._clock = clock
        self._rng = rng or random.Random()
        self._user_last: dict[str, float] = {}
        self._last = float("-inf")
        self._last_line = ""

    def check(self, msg: ChatMessage) -> str | None:
        if not self.enabled or msg.is_broadcaster or msg.is_mod or not self._words:
            return None
        if find_profanity(msg.text, self._words) is None:
            return None
        now = self._clock()
        user = msg.author_login.lower()
        if now - self._last < self._global or now - self._user_last.get(user, float("-inf")) < self._per_user:
            return None
        self._last = now
        self._user_last[user] = now
        options = [ln for ln in WARNING_LINES if ln != self._last_line] or list(WARNING_LINES)
        self._last_line = self._rng.choice(options)
        return self._last_line.format(user=msg.author_display or msg.author_login)


@dataclass(frozen=True, slots=True)
class Command:
    kind: str  # titulo | jogo | limpar | timeout
    arg: str = ""
    minutes: int = DEFAULT_TIMEOUT_MIN


def parse_command(raw: str | None) -> Command | None:
    """'<CMD> titulo: Zerando Anno 117' -> Command('titulo', 'Zerando Anno 117')."""
    if not raw or "<" not in raw:
        return None
    m = _CMD_RE.search(raw)
    if m is None:
        return None
    kind = _KIND_ALIASES.get(_norm(m.group(1)))
    if kind is None:
        return None
    arg = m.group(2).splitlines()[0] if m.group(2) else ""
    arg = re.sub(r"<\s*/?\s*[a-zA-Z]{1,10}\s*/?\s*>", "", arg)  # stray tags: </CMD>, </p>, <br>
    arg = arg.strip().strip("\"'“”").strip()
    if kind == "timeout":
        parts = arg.split()
        minutes = DEFAULT_TIMEOUT_MIN
        if len(parts) >= 2 and parts[-1].isdigit():
            minutes = int(parts[-1])
            parts = parts[:-1]
        user = parts[0].lstrip("@") if parts else ""
        return Command("timeout", user, max(1, min(minutes, MAX_TIMEOUT_MIN)))
    if kind in ("limpar", "desfixar"):
        return Command(kind)
    if kind == "fixar":
        return Command("fixar", arg.lstrip("/!. ")[:300])
    return Command(kind, arg[:140])


def streamer_asked_for(cmd: Command, streamer_text: str) -> bool:
    text = _norm(streamer_text)
    if not any(_norm(k) in text for k in _INTENT[cmd.kind]):
        return False
    if cmd.kind in _NEEDS_ORDER_VERB:
        padded = f" {text} "
        return any(f" {v} " in padded for v in _ORDER_VERBS)
    return True


def might_be_command(streamer_text: str) -> bool:
    """Does the streamer's message look like an order for any command? Only then is the
    model told about commands, so "sugere um título" gets a suggestion, not a change."""
    return any(streamer_asked_for(Command(kind, "x"), streamer_text) for kind in _INTENT)


def match_user(spoken: str, known: list[str]) -> str | None:
    """Best match for a (maybe misheard) name among recent chatters' logins."""
    target = _norm(spoken).replace(" ", "")
    if not target:
        return None
    pool = {k.lower(): k for k in known}
    if target in pool:
        return pool[target]
    squashed = {_norm(k).replace(" ", ""): k for k in known}
    hit = difflib.get_close_matches(target, list(squashed), n=1, cutoff=0.6)
    return squashed[hit[0]] if hit else None


class ChannelControls(Protocol):
    async def set_title(self, title: str) -> bool: ...
    async def set_game(self, name: str) -> str | None: ...
    async def clear_chat(self) -> bool: ...
    async def timeout_user(self, user_id: str, minutes: int, reason: str) -> bool: ...
    async def find_user_id(self, login: str) -> str | None: ...
    async def pin_message(self, text: str) -> bool: ...
    async def unpin_message(self) -> bool: ...


class Assistant:
    """Runs streamer commands against the channel and keeps the timeout confirmation."""

    def __init__(
        self,
        controls: ChannelControls,
        *,
        clock: Callable[[], float] = time.monotonic,
        recent_max: int = 200,
    ) -> None:
        self._c = controls
        self._clock = clock
        self._recent: OrderedDict[str, str] = OrderedDict()  # login -> user id
        self._recent_max = recent_max
        self._pending: tuple[Command, str, str, float] | None = None  # cmd, login, id, expires

    def observe(self, msg: ChatMessage) -> None:
        if msg.is_broadcaster or not msg.author_login:
            return
        login = msg.author_login.lower()
        self._recent[login] = msg.author_id
        self._recent.move_to_end(login)
        while len(self._recent) > self._recent_max:
            self._recent.popitem(last=False)

    async def handle_pending(self, msg: ChatMessage) -> str | None:
        """Streamer's answer to 'confirma o timeout?'. None if nothing is pending."""
        if self._pending is None or not msg.is_broadcaster:
            return None
        cmd, login, user_id, expires = self._pending
        if self._clock() > expires:
            self._pending = None
            return None
        if _CANCEL_RE.search(msg.text):
            self._pending = None
            return "Beleza, timeout cancelado."
        if not _CONFIRM_RE.search(msg.text):
            return None
        self._pending = None
        ok = await self._c.timeout_user(user_id, cmd.minutes, "Pedido do streamer")
        log.info("timeout %s %d min -> %s", login, cmd.minutes, ok)
        if ok:
            return f"Feito: @{login} de castigo por {cmd.minutes} min."
        return "Não consegui dar o timeout. Ele tem permissão de moderador? Olha o terminal."

    async def run(self, cmd: Command, msg: ChatMessage) -> str:
        """Execute (or stage) a command the streamer asked for. Returns the chat reply."""
        if not streamer_asked_for(cmd, msg.text):
            log.warning("ignored command %s: the streamer's message didn't ask for it", cmd.kind)
            return "Hmm, não entendi o que era pra fazer. Repete?"
        log.info("streamer command: %s %r", cmd.kind, cmd.arg)
        if cmd.kind == "titulo":
            if not cmd.arg:
                return "Qual título? Fala de novo com o título."
            ok = await self._c.set_title(cmd.arg)
            return f"Título trocado: {cmd.arg}" if ok else _NO_PERMISSION
        if cmd.kind == "jogo":
            if not cmd.arg:
                return "Qual jogo? Fala de novo com o nome."
            name = await self._c.set_game(cmd.arg)
            return f"Jogo trocado para {name}!" if name else f"Não achei '{cmd.arg}' na Twitch (ou estou sem permissão)."
        if cmd.kind == "limpar":
            ok = await self._c.clear_chat()
            return "Chat limpinho!" if ok else _NO_PERMISSION
        if cmd.kind == "fixar":
            if not cmd.arg:
                return "O que é pra fixar? Fala de novo com a mensagem."
            ok = await self._c.pin_message(cmd.arg)
            return "" if ok else "Não consegui fixar. Olha o terminal."  # the pinned text is the reply
        if cmd.kind == "desfixar":
            ok = await self._c.unpin_message()
            return "Desfixado!" if ok else "Não consegui desfixar. Olha o terminal."
        # timeout: resolve the name, then ask for confirmation
        login = match_user(cmd.arg, list(self._recent))
        user_id = self._recent.get(login, "") if login else ""
        if login and not user_id:
            user_id = await self._c.find_user_id(login) or ""
        if not login or not user_id:
            return f"Não achei ninguém chamado '{cmd.arg}' no chat."
        self._pending = (cmd, login, user_id, self._clock() + CONFIRM_WINDOW_S)
        return f"Timeout de {cmd.minutes} min em @{login}? Fala 'dtechbot, confirma' ou digita 'confirma'."


_NO_PERMISSION = (
    "Não consegui. Falta permissão: abre o link de autorização que apareceu no terminal."
)

ActFn = Callable[[Command, ChatMessage], Awaitable[str]]
