import asyncio
import logging
from types import SimpleNamespace

from src.models import ChatMessage
from src.twitch_bot import SOCKET_DOWN_GRACE_S, SeenIds, TwitchChat, _Client, _check_private_api


def test_seen_ids_detects_duplicates_and_ignores_empty():
    seen = SeenIds()
    assert not seen.seen("a")
    assert seen.seen("a")
    assert not seen.seen("")
    assert not seen.seen(None)
    assert not seen.seen("")


def test_seen_ids_is_bounded_lru():
    seen = SeenIds(maxsize=3)
    for i in "abc":
        assert not seen.seen(i)
    assert seen.seen("a")  # refresh a; b is now oldest
    assert not seen.seen("d")  # evicts b
    assert not seen.seen("b")  # b forgotten (and evicts c)
    assert seen.seen("a")


def test_private_api_check():
    ok = SimpleNamespace(_websockets={}, tokens={}, _http=SimpleNamespace(_app_token=None, _has_loaded=False))
    assert _check_private_api(ok) == []
    bad = SimpleNamespace(tokens={}, _http=SimpleNamespace(_app_token=None))
    assert _check_private_api(bad) == ["_websockets", "_http._has_loaded"]


def _chat(tmp_path):
    s = SimpleNamespace(min_send_interval_s=20.0, max_chars=300)
    return TwitchChat(s, token_db=tmp_path / "t.db")  # type: ignore[arg-type]


def test_send_wait_s_and_priority(tmp_path):
    chat = _chat(tmp_path)
    assert chat.send_wait_s() == 0.0
    chat._guard.record("x")
    assert 0 < chat.send_wait_s(priority=True) <= 3.0
    assert chat.send_wait_s() > chat.send_wait_s(priority=True)


def test_queue_overflow_drops_oldest_and_counts(tmp_path, caplog):
    async def run():
        chat = _chat(tmp_path)
        chat.incoming = asyncio.Queue(maxsize=2)
        for i in range(5):
            chat._enqueue(ChatMessage(author_login="a", author_display="A", text=str(i)))
        return chat

    with caplog.at_level(logging.WARNING, logger="dtechbot.twitch"):
        chat = asyncio.run(run())
    assert chat.dropped_count == 3
    assert [chat.incoming.get_nowait().text for _ in range(2)] == ["3", "4"]
    assert len([r for r in caplog.records if "dropped" in r.message]) == 1  # rate-limited log


def test_close_is_idempotent_and_start_returns(tmp_path):
    async def run():
        chat = _chat(tmp_path)
        await chat.close()
        await chat.close()
        await asyncio.wait_for(chat.start(), 2)

    asyncio.run(run())


def _fake_client(socks, bot_id="b"):
    c = object.__new__(_Client)
    c._chat = SimpleNamespace(settings=SimpleNamespace(bot_id=bot_id))
    c._websockets = {bot_id: socks} if socks is not None else {}
    c._down_since = None
    return c


def test_supervisor_waits_out_twitchio_reconnect():
    down = SimpleNamespace(connected=False)
    c = _fake_client({"s": down})
    assert c._should_intervene(100.0) == (False, False)
    assert c._should_intervene(100.0 + SOCKET_DOWN_GRACE_S - 1) == (False, False)
    assert c._should_intervene(100.0 + SOCKET_DOWN_GRACE_S + 1) == (True, True)


def test_supervisor_resets_when_socket_returns_and_acts_when_no_entry():
    sock = SimpleNamespace(connected=False)
    c = _fake_client({"s": sock})
    c._should_intervene(0.0)
    sock.connected = True
    assert c._should_intervene(500.0) == (False, False)
    assert c._down_since is None
    sock.connected = False
    assert c._should_intervene(501.0) == (False, False)  # timer restarted
    assert _fake_client({})._should_intervene(0.0) == (True, True)
