from src.twitch_bot import build_chat_message, detect_mention


def test_mention_plain_login_case_insensitive():
    assert detect_mention("ei DTechBot, tudo bem?", "dtechbot")


def test_mention_with_at():
    assert detect_mention("@dtechbot olha isso", "dtechbot")
    assert detect_mention("@DTECHBOT", "dtechbot")


def test_no_mention():
    assert not detect_mention("boa jogada!", "dtechbot")
    assert not detect_mention("", "dtechbot")


def test_empty_login_never_matches():
    assert not detect_mention("anything", "")
    assert not detect_mention("anything", "@")


def test_build_message_flags_from_badges():
    msg = build_chat_message(
        author_login="streamer", author_display="Streamer", text="oi bot",
        badge_set_ids=["broadcaster", "subscriber"], bot_login="dtechbot",
    )
    assert msg.is_broadcaster and not msg.is_mod and not msg.mentions_bot
    assert msg.author_login == "streamer" and msg.author_display == "Streamer"


def test_build_message_mod_and_mention():
    msg = build_chat_message(
        author_login="m", author_display="M", text="@DTechBot hi",
        badge_set_ids=["moderator"], bot_login="dtechbot",
    )
    assert msg.is_mod and not msg.is_broadcaster and msg.mentions_bot


def test_build_message_mention_via_fragment_user_id():
    # Reply to the bot's message: Twitch may carry the mention only as a fragment.
    msg = build_chat_message(
        author_login="v", author_display="V", text="haha verdade",
        badge_set_ids=[], bot_login="dtechbot", mentioned_user_ids=["123"], bot_id="123",
    )
    assert msg.mentions_bot


def test_build_message_other_mentions_ignored():
    msg = build_chat_message(
        author_login="v", author_display="V", text="@someone hi",
        badge_set_ids=[], bot_login="dtechbot", mentioned_user_ids=["999"], bot_id="123",
    )
    assert not msg.mentions_bot
