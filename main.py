"""DTechBot entry point: wires Twitch chat, the brain and the LLM, then runs the async tasks."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Awaitable, Callable

from src.audio import VoiceListener, lower_process_priority
from src.assistant import Assistant, ProfanityWatch, load_words, profanity_toggle
from src.brain import Brain
from src.budget import CallBudget
from src.config import Settings, load_settings
from src.credits import CREDIT_LINE, CreditCommand, credit_loop
from src.llm.fallback import FallbackProvider
from src.llm.openai_compat import OpenAICompatProvider
from src.models import ChatMessage
from src.search import TavilySearch
from src.knowledge import KnowledgeBase, is_poe2
from src.prices import PriceBook
from src.clipboard import Clipboard, watch_items
from src.loot import ItemChecks, LootAdvisor, asks_item_check, describe, read_item
from src.builds import BuildBook
from src.trade import TradeClient
from src.usage import UsageMeter
from src.twitch_bot import TwitchChat
from src.tts import Mouth, build_speaker
from src.vision import FrameGate, ObsCamera, thumbnail

log = logging.getLogger("dtechbot")

UNPROMPTED_TICK_S = 15.0
FRAME_RETRY_S = 60.0  # screen unchanged/dark: wait this long before another OBS screenshot
STALE_MESSAGE_S = 30.0  # don't answer mentions older than this
GAME_REFRESH_S = 120.0  # how often to re-read the channel's Twitch category
REPLY_DEADLINE_S = 25.0  # hard cap on one reply (LLM, maybe web search + 2nd LLM call)
MAX_SEND_WAIT_S = 10.0  # if the send guard needs longer than this, skip the reply
HEALTHY_RUN_S = 120.0
ITEM_CHECK_DEADLINE_S = 20.0  # one Ctrl+C price check (trade search + fetch, maybe twice)
MENTION_GRAB_TIMEOUT_S = 2.5  # a streamer reply waits at most this long for a frame  # a task that ran this long resets its restart backoff
# Gemini 3.x can't fully disable thinking; thinking tokens may count toward max_tokens.
# Keep headroom here — safety.filter_output enforces the real word limit.
LLM_MAX_TOKENS = 320  # coach replies run up to ~60 words


def setup_logging(level: str) -> None:
    Path("logs").mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S")
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    file = RotatingFileHandler("logs/dtechbot.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    file.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(level.upper())
    root.addHandler(console)
    root.addHandler(file)
    for noisy in ("httpx", "httpx2", "openai", "aiohttp.access", "faster_whisper", "huggingface_hub"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def build_provider(s: Settings, meter: UsageMeter | None = None) -> FallbackProvider:
    primary = OpenAICompatProvider(
        s.llm_base_url, s.llm_api_key, s.llm_model, s.llm_timeout_s,
        max_tokens=LLM_MAX_TOKENS, meter=meter,
    )
    fallback = None
    if s.llm_fallback_api_key and s.llm_fallback_model:
        fallback = OpenAICompatProvider(
            s.llm_fallback_base_url,
            s.llm_fallback_api_key,
            s.llm_fallback_model,
            s.llm_timeout_s,
            max_tokens=LLM_MAX_TOKENS,
            meter=meter,
        )
    return FallbackProvider(primary, fallback)


async def supervise(name: str, factory: Callable[[], Awaitable[None]]) -> None:
    """Run a long-lived task forever; log and restart it with backoff if it crashes."""
    loop = asyncio.get_running_loop()
    delay = 2.0
    while True:
        started = loop.time()
        try:
            await factory()
            log.warning("task %s exited; restarting", name)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("task %s crashed; restarting in %.0fs", name, delay)
        if loop.time() - started > HEALTHY_RUN_S:
            delay = 2.0  # it ran fine for a while: don't keep the long backoff forever
        await asyncio.sleep(delay)
        delay = min(delay * 2, 60.0)


def _age_s(msg: ChatMessage) -> float:
    return (datetime.now(timezone.utc) - msg.timestamp).total_seconds()


async def chat_loop(
    chat: TwitchChat,
    brain: Brain,
    camera: ObsCamera | None = None,
    assistant: Assistant | None = None,
    watch: ProfanityWatch | None = None,
    mouth: Mouth | None = None,
    credit: CreditCommand | None = None,
    items: ItemChecks | None = None,
    item_out: Mouth | None = None,
    builds: BuildBook | None = None,
) -> None:
    out = mouth or chat  # replies: chat, voice or both (BOT_REPLY_MODE)
    while True:
        msg = await chat.incoming.get()
        brain.observe(msg)
        if credit is not None and credit.should_answer(msg.text):
            await chat.send(CREDIT_LINE)  # !creditos: always in chat (LICENSE)
            continue
        if assistant is not None:
            assistant.observe(msg)
            # "confirma" / "cancela" for a staged timeout (typed or by voice)
            answer = await assistant.handle_pending(msg)
            if answer:
                await out.send(answer, priority=True)
                continue
        if watch is not None and msg.is_broadcaster and brain.is_addressed(msg):
            # "dtechbot, liga/desliga os avisos de palavrão": no LLM call needed
            toggle = profanity_toggle(msg.text)
            if toggle is not None:
                watch.enabled = toggle
                log.info("profanity warnings %s by the streamer", "on" if toggle else "off")
                await out.send(
                    "Beleza, vou avisar quem soltar palavrão no chat! 🛡️" if toggle
                    else "Fechado, não vou mais comentar os palavrões do chat. 🤐",
                    priority=True,
                )
                continue
        if items is not None and msg.is_broadcaster and brain.is_addressed(msg) \
                and asks_item_check(msg.text):
            # "dtechbot, olha o item do Ctrl+C": the standard verdict, no LLM call
            line = await items.latest(ITEM_CHECK_DEADLINE_S)
            line = line or "Não vi nenhum item no Ctrl+C. Copia o item no jogo e me chama de novo."
            log.info("item verdict asked: %s", line)
            await (item_out or out).send(line, priority=True)
            continue
        if builds is not None and msg.is_broadcaster and brain.is_addressed(msg):
            # "essa é a minha build" / "build alvo" / "quais passivas eu pego?": no LLM call
            answer = await builds.command(msg.text)
            if answer:
                log.info("build answer: %s", answer[:200])
                await (item_out or out).send(answer, priority=True)
                continue
        if watch is not None:
            warning = watch.check(msg)
            if warning:
                log.info("profanity warning for %s", msg.author_login)
                await chat.send(warning)
        if not brain.is_addressed(msg):
            log.info("chat (not for bot) %s: %s", msg.author_login, msg.text[:100])
            continue
        log.info("mention from %s: %s", msg.author_login, msg.text[:200])
        if _age_s(msg) > STALE_MESSAGE_S:
            log.info("skipping stale mention from %s", msg.author_login)
            continue
        priority = msg.is_broadcaster
        # Don't spend an LLM call on a reply the send guard would drop anyway.
        if chat.send_wait_s(priority=priority) > MAX_SEND_WAIT_S:
            log.info("send guard busy; not replying to %s", msg.author_login)
            continue
        # The streamer may be asking about the game ("que boss é esse?"): show the screen.
        image = None
        if camera is not None and msg.is_broadcaster:
            image = await camera.grab(MENTION_GRAB_TIMEOUT_S)
        try:
            notify = (lambda text: out.send(text, priority=True)) if priority else None
            act = assistant.run if (assistant is not None and priority) else None
            reply = await asyncio.wait_for(
                brain.respond_to(msg, image, notify, act), REPLY_DEADLINE_S
            )
        except TimeoutError:
            log.warning("reply to %s timed out after %.0fs", msg.author_login, REPLY_DEADLINE_S)
            continue
        if not reply:
            continue
        wait = chat.send_wait_s(priority=priority)
        if wait > MAX_SEND_WAIT_S:
            continue
        if wait > 0:
            await asyncio.sleep(wait)
        log.info("reply to %s: %s", msg.author_login, reply)
        await out.send(reply, priority=priority)


async def unprompted_loop(
    chat: TwitchChat,
    brain: Brain,
    camera: ObsCamera | None = None,
    gate: FrameGate | None = None,
    mouth: Mouth | None = None,
) -> None:
    out = mouth or chat
    gate = gate or FrameGate()
    loop = asyncio.get_running_loop()
    next_grab = 0.0
    while True:
        await asyncio.sleep(UNPROMPTED_TICK_S)
        # Mentions come first: stay quiet while any are queued or a send would be blocked.
        if not chat.incoming.empty() or chat.send_wait_s() > 0:
            continue
        image = None
        if camera is not None and brain.unprompted_due() and loop.time() >= next_grab:
            jpeg = await camera.grab()
            if jpeg is not None:
                thumb = thumbnail(jpeg)
                verdict = gate.check(thumb)
                if verdict == "ok" and thumb is not None:
                    image = jpeg
                    gate.mark_sent(thumb)
                else:
                    next_grab = loop.time() + FRAME_RETRY_S
                    log.debug("frame not sent to AI (%s screen)", verdict)
        try:
            text = await asyncio.wait_for(brain.maybe_unprompted(image), REPLY_DEADLINE_S)
        except TimeoutError:
            log.warning("unprompted comment timed out")
            continue
        if text and chat.incoming.empty():
            log.info("unprompted: %s", text)
            await out.send(text)


async def game_loop(chat: TwitchChat, brain: Brain, every_s: float = GAME_REFRESH_S) -> None:
    """Keep brain.game in step with the channel's Twitch category."""
    await asyncio.sleep(5)  # let the Twitch client log in first
    while True:
        game = await chat.current_game()
        if game and game != brain.game:
            log.info("current game: %s", game)
            brain.game = game
        await asyncio.sleep(every_s)


async def price_loop(brain: Brain, prices: PriceBook, every_s: float = 300.0) -> None:
    """Refresh poe.ninja prices (at most hourly, see PriceBook.due) while the stream is on PoE2."""
    await asyncio.sleep(15)  # let the game category arrive first
    while True:
        if is_poe2(brain.game) and prices.due():
            await prices.refresh()
        await asyncio.sleep(every_s)


async def loot_loop(
    brain: Brain, advisor: LootAdvisor, out: Mouth, checks: ItemChecks, announce: bool = False,
    builds: BuildBook | None = None,
) -> None:
    """Ctrl+C over an item in game -> where to sell it and for how much, or disenchant/salvage."""
    refreshing: set[asyncio.Task] = set()

    async def on_item(text: str) -> None:
        item = await read_item(text, advisor.trade)
        if item is None:
            log.info("could not read the copied item")
            return
        prices = advisor.prices
        if prices is not None and not prices.ready:
            await prices.refresh()  # first check ever: prices are needed now
        elif prices is not None and prices.due() and not refreshing:
            task = asyncio.create_task(prices.refresh())  # don't make this check wait
            refreshing.add(task)
            task.add_done_callback(refreshing.discard)
        checks.started()
        line = None
        try:
            verdict = await asyncio.wait_for(advisor.check(item), ITEM_CHECK_DEADLINE_S)
            line = advisor.market_line(item, verdict)
        except TimeoutError:
            log.warning("item check timed out: %s", item.short())
            return
        finally:
            checks.finished(line)
        log.debug("item check: %s -> %s: %s", item.short(), verdict.action, verdict.text)
        brain.remember_item(describe(item, verdict))
        if announce:
            # The send is logged ("Sent ..."), so the line isn't logged twice.
            await out.send(f"📦 {item.name} → {line}", priority=True)
        else:
            log.info("item check: %s → %s", item.name, line)

    async def on_build(code: str) -> None:
        if builds is None:
            return
        answer = builds.copied(code)
        if answer:
            await out.send(answer, priority=True)

    await watch_items(on_item, on_build=on_build)


def voice_message(settings: Settings, transcript: str) -> ChatMessage:
    """What the streamer said to the bot by voice, as a broadcaster mention."""
    login = settings.channel_login
    return ChatMessage(
        author_login=login, author_display=login, text=transcript,
        is_broadcaster=True, mentions_bot=True, from_voice=True,
    )


async def run() -> None:
    settings = load_settings()
    setup_logging(settings.log_level)
    log.info("starting dtechbot for #%s (model %s)", settings.channel_login, settings.llm_model)

    chat = TwitchChat(settings)
    meter = UsageMeter(daily_call_limit=settings.llm_max_calls_per_day)
    knowledge = await asyncio.to_thread(KnowledgeBase.load)
    if knowledge is None:
        log.info("PoE2 game data not found: run scripts\\build_poe2_kb.py to build it")
    else:
        log.info("PoE2 game data: %d entries (%s)", len(knowledge.entries), knowledge.label)
    prices = (
        PriceBook(settings.poe_ninja_contact, settings.poe_ninja_league)
        if settings.poe2_prices else None
    )
    if prices is not None and not settings.poe_ninja_contact:
        log.info("poe.ninja asks for a contact: set POE_NINJA_CONTACT in .env")
    brain = Brain(
        settings,
        build_provider(settings, meter),
        CallBudget(settings.llm_max_calls_per_min, settings.llm_max_calls_per_day),
        searcher=(
            TavilySearch(settings.search_api_key, meter=meter) if settings.search_api_key else None
        ),
        profanity=load_words(),
        knowledge=knowledge,
        prices=prices,
    )
    assistant = Assistant(chat)
    watch = ProfanityWatch(load_words(), enabled=settings.profanity_warn)
    log.info("profanity warnings are %s", "on" if watch.enabled else "off (ask the bot to turn them on)")
    log.info("web search is %s", "on" if settings.search_api_key else "off (no TAVILY_API_KEY)")

    loot_mode = settings.loot_reply or settings.reply_mode
    speaker = None
    if settings.reply_mode != "chat" or loot_mode != "chat":
        speaker = build_speaker(settings)
        log.info(
            "spoken replies on (%s, voice %s); add the bot's python.exe to OBS as Application Audio Capture",
            settings.reply_mode, settings.tts_voice,
        )
    mouth = Mouth(chat, speaker, settings.reply_mode)
    trade = None
    if settings.loot_check and Clipboard().available:
        trade = TradeClient(
            (prices.league if prices else "") or settings.poe_ninja_league,
            settings.poe_trade_contact,
        )
        advisor = LootAdvisor(prices, trade, settings.loot_min_sell_exalted)
        log.info(
            "item checks on: Ctrl+C over an item in PoE2, then ask 'olha o item do Ctrl+C' (answers by %s%s)",
            loot_mode, ", also right after the copy" if settings.loot_announce else "",
        )
    elif settings.loot_check:
        log.info("item checks off: the clipboard is only readable on Windows")

    camera = ObsCamera(settings) if settings.vision_enabled else None
    if camera is None:
        log.info("vision is off (VISION_ENABLED=false)")
    credit = CreditCommand() if settings.credit else None
    checks = ItemChecks() if trade is not None else None
    builds = BuildBook() if trade is not None else None
    if builds is not None:
        await builds.load()
        brain.build_context = builds.context
    loot_out = Mouth(chat, speaker, loot_mode)
    tasks = [
        asyncio.create_task(supervise("twitch", chat.start)),
        asyncio.create_task(
            supervise(
                "chat",
                lambda: chat_loop(
                    chat, brain, camera, assistant, watch, mouth, credit, checks, loot_out,
                    builds,
                ),
            )
        ),
        asyncio.create_task(supervise("game", lambda: game_loop(chat, brain))),
    ]
    if settings.credit:
        tasks.append(asyncio.create_task(supervise("credit", lambda: credit_loop(chat))))
    else:
        log.info("chat credit off (BOT_CREDIT=false): show the credit another way (see LICENSE)")
    if prices is not None:
        tasks.append(asyncio.create_task(supervise("prices", lambda: price_loop(brain, prices))))
    if trade is not None and checks is not None:
        tasks.append(
            asyncio.create_task(
                supervise(
                    "loot",
                    lambda: loot_loop(
                        brain, advisor, loot_out, checks, settings.loot_announce, builds
                    ),
                )
            )
        )
    if speaker is not None:
        tasks.append(asyncio.create_task(supervise("tts", speaker.run)))
    if settings.unprompted_enabled:
        tasks.append(
            asyncio.create_task(
                supervise(
                    "unprompted",
                    # VISION_AUTO=false: screenshots only when the streamer talks to the bot.
                    lambda: unprompted_loop(
                        chat, brain, camera if settings.vision_auto else None, mouth=mouth
                    ),
                )
            )
        )
    else:
        log.info("spontaneous comments are off: the bot only answers when called")
    if settings.voice_enabled:
        lower_process_priority()
        muted = (lambda: speaker.speaking) if (speaker is not None and settings.tts_mute_mic) else None
        voice = VoiceListener(
            settings,
            lambda text: chat.incoming.put_nowait(voice_message(settings, text)),
            muted=muted,
            game=lambda: brain.game,
        )
        tasks.append(asyncio.create_task(supervise("voice", voice.run)))
    else:
        log.info("voice is off (VOICE_ENABLED=false)")
    try:
        await asyncio.gather(*tasks)
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        try:
            await asyncio.wait_for(chat.close(), 5.0)
        except (TimeoutError, Exception):
            log.warning("Twitch client did not close cleanly")
        if camera is not None:
            camera.close()
        if trade is not None:
            await trade.close()
        log.info("dtechbot stopped")


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
