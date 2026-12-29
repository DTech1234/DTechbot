"""Twitch chat layer: TwitchIO 3.x, EventSub `channel.chat.message` + Helix Send Chat Message.

Public API (see TwitchChat): ``incoming`` queue, ``start()``, ``send(text, priority=)``,
``send_wait_s(priority=)``, ``close()``.
Reads only the owner's channel, sends with the *app* access token (so the Chat Bot badge
shows), keeps the bot's user token (refresh-token rotation persisted in ``tokens.db``)
only for the EventSub subscription. No LLM logic lives here.
"""
from __future__ import annotations

import asyncio
import re
import difflib
import contextlib
import logging
import sqlite3
import time
from collections import OrderedDict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import twitchio
from twitchio import HTTPException, Scopes, eventsub, web
from twitchio.exceptions import InvalidTokenException, MessageRejectedError

from .config import Settings
from .local_https import make_ssl_context
from .models import ChatMessage
from .rate_guard import TWITCH_MAX_CHARS, SendRateGuard, truncate_text

__all__ = ["TwitchChat", "SendRateGuard", "detect_mention", "build_chat_message"]

log = logging.getLogger("dtechbot.twitch")

BOT_SCOPES = ("user:read:chat", "user:write:chat", "user:bot")
# Stream-assistant features (optional: chat keeps working without them).
BOT_MOD_SCOPES = ("moderator:manage:chat_messages", "moderator:manage:banned_users")
OWNER_SCOPES = ("channel:bot",)
OWNER_EXTRA_SCOPES = ("channel:manage:broadcast",)  # change title/game; owner token is stored

DEFAULT_TOKEN_DB = Path(__file__).resolve().parent.parent / "tokens.db"
INCOMING_MAXSIZE = 500
SEND_TIMEOUT_S = 15.0
PRIORITY_WAIT_S = 5.0  # a priority line waits this long for its turn instead of being dropped
SUPERVISOR_PERIOD_S = 30.0
INSTRUCTIONS_REMINDER_S = 600.0
SOCKET_DOWN_GRACE_S = 150.0  # TwitchIO's own reconnect backs off up to ~90 s; never race it
NL = chr(10)
SEEN_IDS_MAX = 200
DROP_LOG_PERIOD_S = 60.0


# --------------------------------------------------------------------------- pure helpers
def detect_mention(text: str, bot_login: str) -> bool:
    """True if ``text`` contains the bot login (with or without a leading @), case-insensitive."""
    login = bot_login.strip().lstrip("@").casefold()
    return bool(login) and login in text.casefold()


def build_chat_message(
    *,
    author_login: str,
    author_display: str,
    text: str,
    badge_set_ids: Iterable[str],
    bot_login: str,
    mentioned_user_ids: Iterable[str] = (),
    bot_id: str = "",
    author_id: str = "",
    message_id: str = "",
) -> ChatMessage:
    """Build the shared ChatMessage from primitive event data (easy to unit test)."""
    badges = set(badge_set_ids)
    mentioned = bool(bot_id) and bot_id in set(mentioned_user_ids)
    return ChatMessage(
        author_login=author_login,
        author_display=author_display,
        text=text,
        is_broadcaster="broadcaster" in badges,
        is_mod="moderator" in badges or "lead_moderator" in badges,
        mentions_bot=mentioned or detect_mention(text, bot_login),
        author_id=author_id,
        message_id=message_id,
    )



def pick_category(wanted: str, games: list[Any], min_ratio: float = 0.55) -> Any | None:
    """The category whose name is closest to `wanted` (exact match first), or None."""
    target = _squash(wanted)
    best, best_r = None, 0.0
    for g in games:
        name = _squash(str(g.name))
        if name == target:
            return g
        r = difflib.SequenceMatcher(None, target, name).ratio()
        if r > best_r:
            best, best_r = g, r
    return best if best_r >= min_ratio else None


def _squash(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))

class SeenIds:
    """Bounded LRU set of message ids, used to drop duplicate EventSub deliveries."""

    def __init__(self, maxsize: int = SEEN_IDS_MAX) -> None:
        self._max = maxsize
        self._ids: OrderedDict[str, None] = OrderedDict()

    def seen(self, msg_id: str | None) -> bool:
        """True if ``msg_id`` was already seen; otherwise remember it. Empty ids are never duplicates."""
        if not msg_id:
            return False
        if msg_id in self._ids:
            self._ids.move_to_end(msg_id)
            return True
        self._ids[msg_id] = None
        if len(self._ids) > self._max:
            self._ids.popitem(last=False)
        return False


def _exc_summary(exc: BaseException) -> str:
    """Type name plus HTTP status when present; never the raw message (may echo request data)."""
    status = getattr(exc, "status", None)
    return f"{type(exc).__name__}" + (f" (HTTP {status})" if status else "")


def _check_private_api(client: Any) -> list[str]:
    """Names of the private TwitchIO attributes we rely on that are missing."""
    missing: list[str] = []
    if not hasattr(client, "_websockets"):
        missing.append("_websockets")
    http = getattr(client, "_http", None)
    for name in ("_app_token", "_has_loaded"):
        if http is None or not hasattr(http, name):
            missing.append(f"_http.{name}")
    if not hasattr(client, "tokens"):
        missing.append("tokens")
    return missing


def _split_scopes(scope: str | list[str]) -> set[str]:
    return set(scope.split()) if isinstance(scope, str) else set(scope)


# --------------------------------------------------------------------------- token storage
class TokenStore:
    """Tiny sqlite3 store for managed user tokens. Synchronous; calls are rare and fast."""

    def __init__(self, path: Path) -> None:
        self._path = path
        with self._connect() as con:
            con.execute(
                "CREATE TABLE IF NOT EXISTS tokens ("
                "user_id TEXT PRIMARY KEY, token TEXT NOT NULL, refresh TEXT NOT NULL, "
                "updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._path, timeout=5)

    def load(self) -> list[tuple[str, str, str]]:
        with contextlib.closing(self._connect()) as con:
            return [(r[0], r[1], r[2]) for r in con.execute("SELECT user_id, token, refresh FROM tokens")]

    def delete(self, user_id: str) -> None:
        with contextlib.closing(self._connect()) as con, con:
            con.execute("DELETE FROM tokens WHERE user_id = ?", (user_id,))

    def save(self, user_id: str, token: str, refresh: str) -> None:
        with contextlib.closing(self._connect()) as con, con:
            con.execute(
                "INSERT INTO tokens (user_id, token, refresh, updated_at) VALUES (?, ?, ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(user_id) DO UPDATE SET token=excluded.token, refresh=excluded.refresh, "
                "updated_at=CURRENT_TIMESTAMP",
                (user_id, token, refresh),
            )


# --------------------------------------------------------------------------- TwitchIO client
class _Client(twitchio.Client):
    """TwitchIO client wired to our settings. Owned and driven by TwitchChat."""

    def __init__(self, chat: TwitchChat) -> None:
        s = chat.settings
        super().__init__(
            client_id=s.client_id,
            client_secret=s.client_secret,
            bot_id=s.bot_id,
            # Twitch only accepts an https redirect URI, so serve the OAuth callback over https with a
            # self-signed localhost cert -> redirect URI https://localhost:<oauth_port>/oauth/callback
            adapter=web.AiohttpAdapter(host="localhost", port=s.oauth_port, ssl_context=make_ssl_context()),
            fetch_client_user=False,
        )
        self._chat = chat
        self._wake = asyncio.Event()
        self._supervisor: asyncio.Task[None] | None = None
        self._last_instructions = 0.0
        self._last_state = ""
        self._down_since: float | None = None
        self._seen = SeenIds()
        self._last_extras_notice = float("-inf")

    # ---- token persistence (rotating refresh tokens must always be saved)
    async def load_tokens(self, path: str | None = None, /) -> None:
        store, s = self._chat.store, self._chat.settings
        for user_id, token, refresh in await asyncio.to_thread(store.load):
            if user_id not in (s.bot_id, s.owner_id):
                continue
            who = "bot" if user_id == s.bot_id else "owner"
            try:
                resp = await super().add_token(token, refresh)  # refreshes if needed -> event_token_refreshed
            except InvalidTokenException:
                log.warning("Stored %s token is invalid and could not be refreshed; re-authorization needed.", who)
                continue
            if user_id == s.bot_id and not set(BOT_SCOPES) <= set(getattr(resp, "scopes", None) or ()):
                # A token without chat permissions would only get 403s: drop it so the login
                # instructions are shown again.
                self.remove_token(user_id)
                await asyncio.to_thread(store.delete, user_id)
                log.warning("Stored bot token lacks chat permissions; removed it. Please authorize the bot again.")
        with contextlib.suppress(Exception):
            self._http._has_loaded = True

    async def add_token(self, token: str, refresh: str) -> Any:
        resp = await super().add_token(token, refresh)
        if resp.user_id:
            await self._persist(resp.user_id)
        return resp

    async def save_tokens(self, path: str | None = None, /) -> None:
        for user_id in list(self.tokens):
            await self._persist(user_id)

    async def _persist(self, user_id: str) -> None:
        data = self.tokens.get(user_id)
        if data is None:
            return
        try:
            await asyncio.to_thread(self._chat.store.save, user_id, data["token"], data["refresh"])
        except Exception:
            log.exception("Could not persist the token for user %s", user_id)

    async def event_token_refreshed(self, payload: twitchio.TokenRefreshedPayload) -> None:
        try:
            await asyncio.to_thread(self._chat.store.save, payload.user_id, payload.token, payload.refresh_token)
            log.debug("Persisted refreshed token for user %s", payload.user_id)
        except Exception:
            log.exception("Could not persist the refreshed token for user %s", payload.user_id)

    # ---- OAuth flow
    async def event_oauth_authorized(self, payload: twitchio.authentication.UserTokenPayload) -> None:
        s = self._chat.settings
        uid, login = payload.user_id, payload.user_login
        granted = _split_scopes(payload.scope)
        if uid == s.bot_id:
            missing = set(BOT_SCOPES) - granted
            if missing:
                # Usually the OWNER link opened while logged in as the bot. Keeping this token
                # would replace the good one and break chat/moderation, so refuse it.
                log.warning(
                    "WRONG ACCOUNT: the channel-owner link was opened while logged in as '%s'. "
                    "Ignored (the bot's permissions are unchanged). Open that link in your NORMAL "
                    "browser, logged in as '%s'.", s.bot_login, s.channel_login,
                )
                self._wake.set()
                return
            if set(BOT_MOD_SCOPES) <= granted:
                log.info("Bot can now moderate (clear chat, timeouts).")
            await self.add_token(payload.access_token, payload.refresh_token)
            log.info("Bot account '%s' authorized.", login)
        elif uid == s.owner_id:
            # channel:bot is recorded by Twitch itself. The owner's token is kept only when it
            # can change the title/game (channel:manage:broadcast).
            if "channel:bot" in granted:
                log.info("Channel owner '%s' granted channel:bot.", login)
            else:
                log.warning("Channel owner authorized without channel:bot; open the owner link again.")
            if set(OWNER_EXTRA_SCOPES) <= granted:
                await self.add_token(payload.access_token, payload.refresh_token)
                log.info("Owner granted title/game changes.")
            if set(BOT_SCOPES) <= granted:
                log.warning(
                    "The bot scopes were authorized while logged in as the OWNER. Use a private window logged in "
                    "as '%s' for the bot link.", s.bot_login,
                )
        else:
            log.warning("Ignoring authorization from unexpected account '%s'.", login)
        self._wake.set()

    def _urls(self) -> tuple[str, str]:
        bot = self.adapter.get_authorization_url(scopes=Scopes(BOT_SCOPES + BOT_MOD_SCOPES), force_verify=True)  # type: ignore[attr-defined]
        owner = self.adapter.get_authorization_url(scopes=Scopes(OWNER_SCOPES + OWNER_EXTRA_SCOPES), force_verify=True)  # type: ignore[attr-defined]
        return bot, owner

    def _log_instructions(self, need_bot: bool, need_owner: bool) -> None:
        s = self._chat.settings
        bot_url, owner_url = self._urls()
        lines = [
            "TWITCH LOGIN NEEDED (one time only). Keep the bot running, then:",
            "  Your browser will warn 'Your connection is not private' (it is our own local page, this is safe).",
            "  Click 'Advanced', then 'Continue to localhost (unsafe)'. Firefox: 'Advanced', then 'Accept the Risk and Continue'.",
        ]
        step = 1
        if need_bot:
            lines.append(
                f"  {step}) BOT account: open a PRIVATE window, log in to Twitch as '{s.bot_login}', paste this link, "
                f"click Authorize:{NL}     {bot_url}"
            )
            step += 1
        if need_owner:
            lines.append(
                f"  {step}) YOUR account: in your normal browser, logged in as '{s.channel_login}', open this link and "
                f"click Authorize:{NL}     {owner_url}"
            )
        log.warning(NL.join(lines))

    # ---- lifecycle
    async def event_ready(self) -> None:
        missing = _check_private_api(self)
        log.info("TwitchIO %s ready.", getattr(twitchio, "__version__", "unknown"))
        if missing:
            log.error(
                "TwitchIO %s lacks internal attributes this bot relies on: %s. Sending/reconnect handling will "
                "not work; install the version pinned in requirements.txt.",
                getattr(twitchio, "__version__", "unknown"), ", ".join(missing),
            )
        self._supervisor = asyncio.create_task(self._supervise(), name="twitch-supervisor")

    async def close(self, **options: Any) -> None:
        if self._supervisor:
            self._supervisor.cancel()
            self._supervisor = None
        await super().close(**options)

    def _ws_state(self) -> str:
        """"up", "none" (no websocket entry at all) or "down" (entries exist, none connected)."""
        socks = self._websockets.get(self._chat.settings.bot_id, {})
        if not socks:
            return "none"
        return "up" if any(ws.connected for ws in socks.values()) else "down"

    def _should_intervene(self, now: float) -> tuple[bool, bool]:
        """(intervene, may_delete_subs). Pure bookkeeping on ``_down_since``."""
        state = self._ws_state()
        if state == "up":
            self._down_since = None
            return False, False
        if state == "none":
            self._down_since = None
            return True, True
        if self._down_since is None:
            self._down_since = now
        down_for = now - self._down_since
        if down_for > SOCKET_DOWN_GRACE_S:
            return True, True
        return False, False  # TwitchIO is (probably) reconnecting; leave it alone

    async def _auth_state(self) -> tuple[bool, bool] | None:
        """(bot_authorized, owner_authorized) per Twitch, or None if it can't be determined."""
        s = self._chat.settings
        try:
            auths = await self.fetch_auth_by_users([s.bot_id, s.owner_id])
        except Exception as exc:
            log.debug("Could not fetch authorization state: %s", _exc_summary(exc))
            return None
        by_id = {a.user.id: a for a in auths}
        bot, owner = by_id.get(s.bot_id), by_id.get(s.owner_id)
        bot_ok = bool(bot and bot.authorised and set(BOT_SCOPES) <= set(bot.scopes))
        owner_ok = bool(owner and owner.authorised and "channel:bot" in set(owner.scopes))
        if bot_ok and owner_ok:
            self._notice_extras(
                need_bot=not set(BOT_MOD_SCOPES) <= set(bot.scopes),  # type: ignore[union-attr]
                need_owner=not (
                    set(OWNER_EXTRA_SCOPES) <= set(owner.scopes)  # type: ignore[union-attr]
                    and s.owner_id in self.tokens
                ),
            )
        return bot_ok, owner_ok

    def _notice_extras(self, *, need_bot: bool, need_owner: bool) -> None:
        """Optional assistant permissions: chat works without them, so just remind now and then."""
        if not (need_bot or need_owner):
            return
        now = time.monotonic()
        if now - self._last_extras_notice < INSTRUCTIONS_REMINDER_S:
            return
        self._last_extras_notice = now
        s = self._chat.settings
        bot_url, owner_url = self._urls()
        lines = ["OPTIONAL: to use the stream-assistant commands, authorize once more (same steps as before):"]
        if need_bot:
            lines.append(
                f"  - Clear chat / timeouts: PRIVATE window logged in as '{s.bot_login}':{NL}     {bot_url}"
            )
        if need_owner:
            lines.append(
                f"  - Change title / game: normal window logged in as '{s.channel_login}':{NL}     {owner_url}"
            )
        log.warning(NL.join(lines))

    async def _try_subscribe(self, delete_stale: bool = True) -> bool:
        s = self._chat.settings
        state = await self._auth_state()
        bot_ok = s.bot_id in self.tokens and (state is None or state[0])
        owner_ok = state is None or state[1]
        if not (bot_ok and owner_ok):
            now = asyncio.get_running_loop().time()
            key = f"{bot_ok}/{owner_ok}"
            if key != self._last_state or now - self._last_instructions > INSTRUCTIONS_REMINDER_S:
                self._last_state, self._last_instructions = key, now
                self._log_instructions(need_bot=not bot_ok, need_owner=not owner_ok)
            return False

        if delete_stale:
            with contextlib.suppress(Exception):  # stale subs from a dead session can cause 409s
                await self.delete_all_eventsub_subscriptions(token_for=s.bot_id)
        try:
            resp = await self.subscribe_websocket(
                eventsub.ChatMessageSubscription(broadcaster_user_id=s.owner_id, user_id=s.bot_id),
                as_bot=True,
            )
        except HTTPException as exc:
            if exc.status in (401, 403):
                log.warning("Twitch refused the chat subscription (HTTP %s): authorization looks incomplete.", exc.status)
                now = asyncio.get_running_loop().time()
                if self._last_state != "refused" or now - self._last_instructions > INSTRUCTIONS_REMINDER_S:
                    self._last_state, self._last_instructions = "refused", now
                    self._log_instructions(need_bot=True, need_owner=False)
            else:
                log.warning("Chat subscription failed (HTTP %s); will retry.", exc.status)
            return False
        except Exception as exc:
            log.warning("Chat subscription failed (%s); will retry.", type(exc).__name__)
            return False
        if resp is None:
            return False
        self._last_state = ""
        log.info("Subscribed to chat of channel '%s' (owner id %s).", s.channel_login, s.owner_id)
        return True

    async def _supervise(self) -> None:
        """Keeps the chat subscription alive. TwitchIO reconnects sockets itself; this covers
        first-time auth, sockets Twitch closed for good, and failed initial subscribes."""
        delay = 5.0
        while True:
            try:
                intervene, may_delete = self._should_intervene(asyncio.get_running_loop().time())
                if not intervene:
                    delay = 5.0
                    period = SUPERVISOR_PERIOD_S
                else:
                    ok = await self._try_subscribe(delete_stale=may_delete)
                    if ok:
                        self._down_since = None
                    delay = SUPERVISOR_PERIOD_S if ok else min(delay * 2, 60.0)
                    period = delay
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Supervisor pass failed; continuing.")
                period = delay = min(delay * 2, 60.0)
            self._wake.clear()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=period)

    # ---- chat events
    async def event_message(self, payload: twitchio.ChatMessage) -> None:
        s = self._chat.settings
        if payload.chatter.id == s.bot_id:
            return
        if payload.broadcaster.id != s.owner_id:
            return
        if self._seen.seen(getattr(payload, "id", None)):
            log.debug("Duplicate chat event dropped.")
            return
        msg = build_chat_message(
            author_login=payload.chatter.name or "",
            author_display=payload.chatter.display_name or payload.chatter.name or "",
            text=payload.text,
            badge_set_ids=(b.set_id for b in payload.badges),
            bot_login=s.bot_login,
            mentioned_user_ids=(m.id for m in payload.mentions),
            bot_id=s.bot_id,
            author_id=str(payload.chatter.id or ""),
            message_id=str(getattr(payload, "id", "") or ""),
        )
        self._chat._enqueue(msg)

    async def event_subscription_revoked(self, payload: Any) -> None:
        log.warning("EventSub subscription revoked by Twitch; re-authorization may be needed.")
        self._wake.set()


# --------------------------------------------------------------------------- public facade
class TwitchChat:
    """Chat in/out for the owner's channel. See module docstring."""

    def __init__(self, settings: Settings, *, token_db: Path | str | None = None) -> None:
        self.settings = settings
        self.incoming: asyncio.Queue[ChatMessage] = asyncio.Queue(maxsize=INCOMING_MAXSIZE)
        self.store = TokenStore(Path(token_db) if token_db else DEFAULT_TOKEN_DB)
        self._guard = SendRateGuard(settings.min_send_interval_s)
        self._send_lock = asyncio.Lock()
        self._client: _Client | None = None
        self._closing = False
        self._closed_event = asyncio.Event()
        self._dropped = 0
        self._dropped_logged_at: float | None = None

    @property
    def dropped_count(self) -> int:
        """Messages dropped from ``incoming`` because the consumer was too slow."""
        return self._dropped

    def _enqueue(self, msg: ChatMessage) -> None:
        if self.incoming.full():
            with contextlib.suppress(asyncio.QueueEmpty):
                self.incoming.get_nowait()  # drop the oldest; fresh chat matters more
            self._dropped += 1
            now = time.monotonic()
            if self._dropped_logged_at is None or now - self._dropped_logged_at >= DROP_LOG_PERIOD_S:
                self._dropped_logged_at = now
                log.warning("Incoming queue full; dropped oldest message(s). Total dropped so far: %d", self._dropped)
        self.incoming.put_nowait(msg)

    async def start(self) -> None:
        """Connect and run until close(). Never raises on transient errors."""
        backoff = 5.0
        loop = asyncio.get_running_loop()
        while not self._closing:
            client = _Client(self)
            self._client = client
            began = loop.time()
            try:
                await client.start()
            except asyncio.CancelledError:
                with contextlib.suppress(Exception):
                    await client.close()
                raise
            except Exception as exc:
                log.warning("Twitch client stopped (%s); restarting in %.0fs.", _exc_summary(exc), backoff)
            finally:
                self._client = None
                with contextlib.suppress(Exception):
                    await client.close()
            if self._closing:
                break
            if loop.time() - began > 120:
                backoff = 5.0
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._closed_event.wait(), timeout=backoff)
            backoff = min(backoff * 2, 60.0)

    def send_wait_s(self, *, priority: bool = False) -> float:
        """Seconds until a send would pass the interval/window checks (duplicates ignored). 0.0 = now."""
        try:
            return self._guard.wait_s(priority)
        except Exception:
            return 0.0

    async def send(self, text: str, *, priority: bool = False) -> bool:
        """Rate-guard, truncate and send ``text``. True only if Twitch accepted it. Never raises.

        ``priority=True`` uses the shorter priority interval (e.g. replies to direct mentions)."""
        try:
            return bool(await self._send(text, priority))
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Unexpected error while sending a chat message")
            return False

    async def _send(self, text: str, priority: bool = False) -> str | None:
        s = self.settings
        client = self._client
        if client is None or not getattr(getattr(client, "_http", None), "_app_token", None):
            log.warning("send() called before the Twitch client is ready; message dropped.")
            return None
        text = truncate_text(text, TWITCH_MAX_CHARS)  # the brain already applied its own limits
        if not text:
            return None

        async with self._send_lock:
            decision = self._guard.try_acquire(text, priority)
            if priority and decision.reason == "interval" and decision.retry_after_s <= PRIORITY_WAIT_S:
                # Second line of the same answer: hold it (the lock keeps the order).
                await asyncio.sleep(decision.retry_after_s + 0.05)
                decision = self._guard.try_acquire(text, priority)
            if not decision.allowed:
                log.info("Send blocked by rate guard (%s, retry in %.1fs).", decision.reason, decision.retry_after_s)
                return None
            owner = client.create_partialuser(s.owner_id, s.channel_login)
            try:
                try:  # app token => Chat Bot badge
                    sent = await asyncio.wait_for(owner.send_message(text, sender=s.bot_id), SEND_TIMEOUT_S)
                except HTTPException as exc:
                    if exc.status not in (401, 403) or s.bot_id not in client.tokens:
                        raise
                    log.warning("App-token send refused (HTTP %s); retrying with the bot user token (no badge).", exc.status)
                    sent = await asyncio.wait_for(
                        owner.send_message(text, sender=s.bot_id, token_for=s.bot_id), SEND_TIMEOUT_S
                    )
            except MessageRejectedError as exc:
                log.warning("Twitch rejected the message: code=%s reason=%s", exc.code, exc.message)
                return None
            except HTTPException as exc:
                log.warning("Send failed: %s", _exc_summary(exc))
                return None
            except asyncio.TimeoutError:
                log.warning("Send timed out after %.0fs.", SEND_TIMEOUT_S)
                return None
            except Exception as exc:
                log.warning("Send failed: %s", _exc_summary(exc))
                return None

        if not sent.sent:
            log.warning("Twitch dropped the message: %s (%s)", sent.dropped_code, sent.dropped_message)
            return None
        log.info("Sent (%d chars): %s", len(text), text)
        return str(sent.id or "") or "sent"

    # ---- stream-assistant controls (assistant.ChannelControls). Never raise.
    async def _call(self, what: str, fn: Any) -> Any:
        client = self._client
        if client is None:
            log.warning("%s: Twitch client not ready", what)
            return None
        try:
            return await asyncio.wait_for(fn(client), SEND_TIMEOUT_S)
        except HTTPException as exc:
            hint = " (missing permission: open the OPTIONAL link in the log)" if exc.status in (401, 403) else ""
            log.warning("%s failed: %s%s", what, _exc_summary(exc), hint)
        except Exception as exc:
            log.warning("%s failed: %s", what, _exc_summary(exc))
        return None

    async def current_game(self) -> str | None:
        """The channel's current Twitch category name (app token), or None."""
        s = self.settings

        async def go(c: _Client) -> str | None:
            info = await c.fetch_channel(s.owner_id)
            return (info.game_name or None) if info is not None else None

        return await self._call("current_game", go)

    async def set_title(self, title: str) -> bool:
        s = self.settings

        async def go(c: _Client) -> bool:
            if s.owner_id not in c.tokens:
                log.warning("set_title: no owner token yet (open the OPTIONAL owner link in the log)")
                return False
            await c.create_partialuser(s.owner_id, s.channel_login).modify_channel(title=title[:140])
            return True

        return bool(await self._call("set_title", go))

    async def set_game(self, name: str) -> str | None:
        s = self.settings

        async def go(c: _Client) -> str | None:
            if s.owner_id not in c.tokens:
                log.warning("set_game: no owner token yet (open the OPTIONAL owner link in the log)")
                return None
            async def search(q: str) -> list[Any]:
                return [g async for g in c.search_categories(q, first=10, max_results=10)]

            games = await search(name)
            first = games[0] if games else None
            game = pick_category(name, games)
            if game is None:
                # Misheard by voice ("Calafdote and Warzone"): search each longer word
                # and keep the closest-sounding category.
                words = sorted({w for w in re.findall(r"\w+", name) if len(w) >= 4}, key=len, reverse=True)
                for w in words[:3]:
                    games += await search(w)
                game = pick_category(name, games) or first
            if game is None:
                return None
            log.info("set_game: %r -> %r", name, game.name)
            await c.create_partialuser(s.owner_id, s.channel_login).modify_channel(game_id=str(game.id))
            return str(game.name)

        return await self._call("set_game", go)

    async def clear_chat(self) -> bool:
        s = self.settings

        async def go(c: _Client) -> bool:
            owner = c.create_partialuser(s.owner_id, s.channel_login)
            await owner.delete_chat_messages(moderator=s.bot_id, token_for=s.bot_id)
            return True

        return bool(await self._call("clear_chat", go))

    async def timeout_user(self, user_id: str, minutes: int, reason: str) -> bool:
        s = self.settings

        async def go(c: _Client) -> bool:
            owner = c.create_partialuser(s.owner_id, s.channel_login)
            await owner.timeout_user(
                moderator=s.bot_id, user=c.create_partialuser(user_id),
                duration=max(1, min(minutes, 60)) * 60, reason=reason[:500], token_for=s.bot_id,
            )
            return True

        return bool(await self._call("timeout", go))

    async def pin_message(self, text: str) -> bool:
        """Send `text` and pin it (until the stream ends, or until unpinned/replaced)."""
        try:
            msg_id = await self._send(text, priority=True)
        except Exception as exc:
            log.warning("pin: send failed: %s", _exc_summary(exc))
            return False
        if not msg_id or msg_id == "sent":
            return False
        s = self.settings

        async def go(c: _Client) -> bool:
            from twitchio.http import Route

            params = {"broadcaster_id": s.owner_id, "moderator_id": s.bot_id, "message_id": msg_id}
            # Helix "Pin Chat Message" (GA 2026-05-29); TwitchIO 3.3.2 has no wrapper yet.
            await c._http.request_json(Route("PUT", "chat/pins", params=params, token_for=s.bot_id))
            return True

        return bool(await self._call("pin", go))

    async def unpin_message(self) -> bool:
        s = self.settings

        async def go(c: _Client) -> bool:
            from twitchio.http import Route

            params = {"broadcaster_id": s.owner_id, "moderator_id": s.bot_id}
            data = await c._http.request_json(Route("GET", "chat/pins", params=params, token_for=s.bot_id))
            pinned = (data or {}).get("data") or []
            if not pinned:
                return True  # nothing pinned: already done
            params = {**params, "message_id": pinned[0]["message_id"]}
            await c._http.request_json(Route("DELETE", "chat/pins", params=params, token_for=s.bot_id))
            return True

        return bool(await self._call("unpin", go))

    async def find_user_id(self, login: str) -> str | None:
        async def go(c: _Client) -> str | None:
            users = await c.fetch_users(logins=[login])
            return str(users[0].id) if users else None

        return await self._call("find_user", go)

    async def close(self) -> None:
        """Idempotent; a second call is a no-op. ``start()`` returns after this."""
        if self._closing:
            return
        self._closing = True
        self._closed_event.set()
        client = self._client
        if client is not None:
            with contextlib.suppress(Exception):
                await client.close()
