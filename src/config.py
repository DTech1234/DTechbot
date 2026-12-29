"""Settings loaded from environment/.env. All tunables live here."""
from __future__ import annotations

import os
from dataclasses import dataclass

from pathlib import Path

from dotenv import load_dotenv

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
# override=True: the .env file always wins. VS Code terminals (python.terminal.useEnvFile)
# copy .env into the environment when they open, so without this an edited .env was
# ignored until a new terminal was opened (2026-12-27: BOT_REPLY_MODE=voice read as chat).
load_dotenv(ENV_FILE, override=True)


def _get(name: str, default: str | None = None, *, required: bool = False) -> str:
    value = os.getenv(name, default)
    if required and not value:
        raise RuntimeError(f"Missing required setting: {name} (see .env.example)")
    return value or ""


def _num(name: str, default: float, cast: type, lo: float, hi: float) -> float:
    raw = (os.getenv(name) or "").strip()
    try:
        value = cast(raw) if raw else default
    except ValueError:
        raise RuntimeError(f"Setting {name} must be a number, got {raw!r}") from None
    return cast(min(max(value, lo), hi))


def _int(name: str, default: int, lo: int = 0, hi: int = 1_000_000) -> int:
    return int(_num(name, default, int, lo, hi))


def _float(name: str, default: float, lo: float = 0.0, hi: float = 86_400.0) -> float:
    return float(_num(name, default, float, lo, hi))


@dataclass(frozen=True, slots=True)
class Settings:
    # Twitch
    client_id: str
    client_secret: str
    bot_id: str
    owner_id: str
    bot_login: str
    channel_login: str
    oauth_port: int

    # LLM (OpenAI-compatible endpoint)
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_fallback_base_url: str
    llm_fallback_api_key: str
    llm_fallback_model: str
    llm_timeout_s: float
    llm_max_calls_per_min: int
    llm_max_calls_per_day: int

    # Behaviour
    language: str
    max_words: int
    max_chars: int
    min_send_interval_s: float
    unprompted_min_s: float
    unprompted_max_s: float
    mention_cooldown_s: float
    chat_history_size: int

    log_level: str

    # false: the bot only speaks when someone calls it (no spontaneous comments)
    unprompted_enabled: bool = False
    # false: no profanity warnings until the streamer turns them on ("dtechbot, liga os avisos de palavrão")
    profanity_warn: bool = False
    # true: credit the original author in chat at startup and on !creditos (see LICENSE)
    credit: bool = True

    # Game helper: longer replies to the streamer, optional web search
    help_max_words: int = 35
    help_max_chars: int = 300
    search_api_key: str = ""

    # Path of Exile 2 coach (local poe2db snapshot + poe.ninja prices)
    coach_max_words: int = 60
    coach_max_chars: int = 450
    poe2_prices: bool = True
    poe_ninja_league: str = ""  # empty: the current challenge league
    poe_ninja_contact: str = ""  # poe.ninja asks API users for a contact in the User-Agent
    # Item checks: Ctrl+C over an item in game -> sell / disenchant / salvage
    loot_check: bool = True
    loot_min_sell_exalted: float = 5.0  # below this an item isn't worth listing
    loot_reply: str = ""  # chat | voice | both; empty = same as reply_mode
    loot_announce: bool = False  # true: say the verdict right after Ctrl+C; false: only when asked
    loot_filter: bool = True
    poe_trade_contact: str = ""  # optional contact in the trade-site User-Agent

    # Voice (Phase 3)
    voice_enabled: bool = False
    voice_device: str = ""
    voice_model: str = "base"
    voice_language: str = "pt"
    voice_cpu_threads: int = 2
    voice_wake_words: tuple[str, ...] = ()

    # Vision (Phase 2)
    vision_enabled: bool = False
    vision_auto: bool = True  # also screenshot for spontaneous comments (false: only when asked)
    obs_host: str = "127.0.0.1"
    obs_port: int = 4455
    obs_password: str = ""
    obs_source: str = ""
    vision_width: int = 640
    vision_quality: int = 65

    # Spoken replies (edge-tts). reply_mode: chat | voice | both
    reply_mode: str = "chat"
    tts_voice: str = "pt-BR-AntonioNeural,pt-BR-FranciscaNeural"  # comma list: they race
    tts_rate: str = "+10%"
    tts_volume: str = "+0%"
    tts_device: str = ""
    tts_local_voice: str = "models/piper/pt_BR-faber-medium.onnx"  # Piper; empty = none
    tts_local_after_s: float = 3.0  # the local voice joins the race after this long
    tts_mute_mic: bool = True  # ignore the mic while the bot talks (no headphones = it hears itself)


def _bool(name: str, default: bool) -> bool:
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on", "sim")


def _choice(name: str, default: str, options: tuple[str, ...]) -> str:
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    if raw not in options:
        raise RuntimeError(f"Setting {name} must be one of {', '.join(options)}, got {raw!r}")
    return raw


def _signed_pct(name: str, default: str) -> str:
    """edge-tts wants '+10%' / '-5%'. Accept '10', '10%', '+10%'."""
    raw = (os.getenv(name) or "").strip().replace(" ", "")
    if not raw:
        return default
    num = raw.rstrip("%")
    try:
        value = max(-50, min(100, int(num)))
    except ValueError:
        raise RuntimeError(f"Setting {name} must be a percentage like +10%, got {raw!r}") from None
    return f"{value:+d}%"


def load_settings() -> Settings:
    return Settings(
        client_id=_get("TWITCH_CLIENT_ID", required=True),
        client_secret=_get("TWITCH_CLIENT_SECRET", required=True),
        bot_id=_get("TWITCH_BOT_ID", required=True),
        owner_id=_get("TWITCH_OWNER_ID", required=True),
        bot_login=_get("TWITCH_BOT_LOGIN", "dtechbot").lower(),
        channel_login=_get("TWITCH_CHANNEL_LOGIN", required=True).lower(),
        oauth_port=_int("TWITCH_OAUTH_PORT", 4343, 1024, 65535),
        llm_base_url=_get(
            "LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"
        ),
        llm_api_key=_get("LLM_API_KEY", required=True),
        llm_model=_get("LLM_MODEL", "gemini-3.5-flash-lite"),
        llm_fallback_base_url=_get("LLM_FALLBACK_BASE_URL", "https://openrouter.ai/api/v1"),
        llm_fallback_api_key=_get("LLM_FALLBACK_API_KEY", ""),
        llm_fallback_model=_get("LLM_FALLBACK_MODEL", ""),
        llm_timeout_s=_float("LLM_TIMEOUT_S", 8.0, 1.0, 30.0),
        llm_max_calls_per_min=_int("LLM_MAX_CALLS_PER_MIN", 8, 1, 60),
        llm_max_calls_per_day=_int("LLM_MAX_CALLS_PER_DAY", 800, 1, 100_000),
        language=_get("BOT_LANGUAGE", "pt-BR"),
        max_words=_int("BOT_MAX_WORDS", 20, 3, 60),
        max_chars=_int("BOT_MAX_CHARS", 200, 20, 500),
        min_send_interval_s=_float("BOT_MIN_SEND_INTERVAL_S", 20.0, 2.0),
        unprompted_min_s=_float("BOT_UNPROMPTED_MIN_S", 120.0, 30.0),
        unprompted_max_s=_float("BOT_UNPROMPTED_MAX_S", 300.0, 30.0),
        unprompted_enabled=_bool("BOT_UNPROMPTED", False),
        profanity_warn=_bool("BOT_PROFANITY_WARN", False),
        credit=_bool("BOT_CREDIT", True),
        mention_cooldown_s=_float("BOT_MENTION_COOLDOWN_S", 8.0, 1.0),
        chat_history_size=_int("BOT_CHAT_HISTORY_SIZE", 30, 1, 200),
        log_level=_get("LOG_LEVEL", "INFO"),
        voice_enabled=_bool("VOICE_ENABLED", True),
        voice_device=_get("VOICE_DEVICE", ""),
        voice_model=_get("VOICE_MODEL", "base"),
        voice_language=_get("VOICE_LANGUAGE", "pt"),
        voice_cpu_threads=_int("VOICE_CPU_THREADS", 2, 1, 8),
        help_max_words=_int("BOT_HELP_MAX_WORDS", 35, 5, 80),
        help_max_chars=_int("BOT_HELP_MAX_CHARS", 300, 50, 500),
        search_api_key=_get("TAVILY_API_KEY", ""),
        coach_max_words=_int("BOT_COACH_MAX_WORDS", 60, 10, 90),
        coach_max_chars=_int("BOT_COACH_MAX_CHARS", 450, 100, 500),
        poe2_prices=_bool("POE2_PRICES", True),
        poe_ninja_league=_get("POE_NINJA_LEAGUE", ""),
        poe_ninja_contact=_get("POE_NINJA_CONTACT", ""),
        loot_check=_bool("LOOT_CHECK", True),
        loot_min_sell_exalted=_float("LOOT_MIN_SELL_EXALTED", 5.0, 0.0, 100_000.0),
        loot_reply=_choice("LOOT_REPLY", "", ("", "chat", "voice", "both")),
        loot_announce=_bool("LOOT_ANNOUNCE", False),
        loot_filter=_bool("LOOT_FILTER", True),
        poe_trade_contact=_get("POE_TRADE_CONTACT", ""),
        vision_enabled=_bool("VISION_ENABLED", True),
        vision_auto=_bool("VISION_AUTO", True),
        obs_host=_get("OBS_HOST", "127.0.0.1"),
        obs_port=_int("OBS_PORT", 4455, 1, 65535),
        obs_password=_get("OBS_PASSWORD", ""),
        obs_source=_get("OBS_SOURCE", ""),
        vision_width=_int("VISION_WIDTH", 640, 160, 1280),
        vision_quality=_int("VISION_QUALITY", 65, 10, 95),
        reply_mode=_choice("BOT_REPLY_MODE", "chat", ("chat", "voice", "both")),
        tts_voice=_get("TTS_VOICE", "pt-BR-AntonioNeural,pt-BR-FranciscaNeural"),
        tts_local_voice=_get("TTS_LOCAL_VOICE", "models/piper/pt_BR-faber-medium.onnx"),
        tts_local_after_s=_float("TTS_LOCAL_AFTER_S", 3.0, 0.0, 20.0),
        tts_rate=_signed_pct("TTS_RATE", "+10%"),
        tts_volume=_signed_pct("TTS_VOLUME", "+0%"),
        tts_device=_get("TTS_DEVICE", ""),
        tts_mute_mic=_bool("TTS_MUTE_MIC", True),
        voice_wake_words=_wake_words(
            _get("VOICE_WAKE_WORDS", ""), _get("TWITCH_BOT_LOGIN", "dtechbot")
        ),
    )


def _wake_words(raw: str, bot_login: str) -> tuple[str, ...]:
    """VOICE_WAKE_WORDS plus the bot account's own name, when it isn't "dtechbot".

    "dtechbot" already has its own fuzzy pattern in audio.py. Another name is added
    as written ("meubot") and split ("meu bot"), the way Whisper often spells it."""
    words = [w.strip() for w in raw.split(",") if w.strip()]
    login = bot_login.strip().lstrip("@").lower()
    if login and login != "dtechbot":
        words.append(login)
        stem = login.removesuffix("bot")
        if login.endswith("bot") and len(stem) >= 3:
            words.append(f"{stem} bot")
    return tuple(dict.fromkeys(words))
