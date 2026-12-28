"""Credit to the original author, required by the LICENSE for streams that use DTechBot.

The bot posts CREDIT_LINE in chat once per run (once Twitch accepts it) and again
whenever a viewer types one of CREDIT_COMMANDS, at most once a minute.
BOT_CREDIT=false turns this off; the LICENSE then requires another visible credit
(a channel panel, the stream description or an overlay).
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from src.twitch_bot import TwitchChat

log = logging.getLogger("dtechbot.credits")

# No "https://" or ".com": channels that block links still show it, and it is never cut.
CREDIT_LINE = (
    "🤖 Este bot usa o DTechBot, criado por Daniel Abreu (DTech). "
    "Código aberto no GitHub: DTech1234/DTechbot"
)
CREDIT_COMMANDS = ("!creditos", "!créditos", "!credits", "!dtechbot")
COMMAND_COOLDOWN_S = 60.0
FIRST_TRY_S = 20.0  # let the Twitch client log in first
RETRY_S = 60.0
MAX_TRIES = 10


def is_credit_command(text: str) -> bool:
    words = text.strip().casefold().split()
    return bool(words) and words[0] in CREDIT_COMMANDS


class CreditCommand:
    """Answers !creditos in chat, at most once per COMMAND_COOLDOWN_S."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._last = float("-inf")

    def should_answer(self, text: str) -> bool:
        if not is_credit_command(text):
            return False
        now = self._clock()
        if now - self._last < COMMAND_COOLDOWN_S:
            return False
        self._last = now
        return True


async def credit_loop(chat: "TwitchChat") -> None:
    """Post the credit once per run; retry until Twitch accepts it (bounded)."""
    await asyncio.sleep(FIRST_TRY_S)
    for _ in range(MAX_TRIES):
        if await chat.send(CREDIT_LINE):
            log.info("credit posted in chat")
            break
        await asyncio.sleep(RETRY_S)
    else:
        log.warning("could not post the credit line in chat")
    await asyncio.Event().wait()  # done: stay idle so the supervisor doesn't restart it
