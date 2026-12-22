# CLAUDE.md — DTechBot (Twitch AI Companion Bot)

> **Living document.** This file is the single source of truth for scope, decisions, and research findings.
> Claude: update it whenever a decision is made, a library/API is verified or rejected, a phase changes status,
> or code diverges from what's written here. Keep entries short; move resolved items from *Open Questions* to *Decisions Log*.

## 1. Project Overview
A lightweight, single-channel Twitch companion bot powered by a multimodal LLM. It joins **only the owner's channel**,
periodically looks at gameplay (screen capture), optionally listens to the streamer's mic, and chats like a natural,
engaged viewer — not like an assistant.

**Current status:** Phase 0. Desk research is done (2026-12-11) and the stack is chosen (see §4). Owner decisions made. Bot account `dtechbot` created; the owner is registering the Twitch app (§9 Part A). **Phase 1 working live (2026-12-12):** the bot replies in the owner's chat with the Chat Bot badge, and tokens persist across restarts; it always answers mentions, with a joke if needed (confirmed live). **Phase 3 (voice) built 2026-12-12, before vision, at the owner's request:** saying "dtechbot" into the mic makes the bot answer in chat; the live voice test passed (9/9 questions answered in ~1 s); 110 tests pass. **Phase 2 (vision) code built 2026-12-12** (`src/vision.py`); 116 tests pass. `scripts/vision_test.py` passed with the owner's OBS (the AI correctly named a game icon on the desktop scene); 117 tests pass. **Live vision test passed:** by voice, "can you see my desktop?" → a correct answer about the screen in ~2 s, including the screenshot. **Game-helper mode added 2026-12-12** (web search via Tavily once `TAVILY_API_KEY` is set); 125 tests pass. Tavily key set and verified end to end: Rellana's drop question → "vou pesquisar" → a correct answer (Remembrance of the Twin Moon Knight). **Stream assistant added** (profanity warnings; title, game, clear-chat and timeout commands); 141 tests pass. Assistant permissions granted and the commands confirmed working live by the owner (2026-12-12). **First real stream done (2026-12-12, 4h30, Anno 117 then Path of Exile 2):** 102 voice mentions all answered, 36 unprompted comments, 3 searches, 1 Gemini 503 survived; fixes in the Decisions Log; 151 tests pass. **Second stream done (2026-12-13, 6 h, Path of Exile 2):** 52 mentions, 76 unprompted comments, 13 searches, no errors; 149 Gemini calls (136 with an image, ~433k input tokens). Fixes in the Decisions Log; 159 tests pass. **PoE2 coach mode added 2026-12-21** (local poe2db snapshot of 3,527 entries + poe.ninja prices, still 100% free; see Decisions Log); 190 tests pass. **Item checks added 2026-12-21** (Ctrl+C over an item → sell where/for how much, disenchant or salvage; poe.ninja + the official trade search); 209 tests pass. **Next:** a stream on PoE2 to judge the coach answers, decide `VOICE_MODEL=small`, then persona tuning.

## 2. Core Design Principles
- **Zero impact on gaming/streaming:** minimal CPU, RAM, GPU/VRAM. Cloud LLM over local models. Capture small, infrequent frames. Nothing should compete with the game or OBS.
- **Natural Twitch pacing:** short (< 20 words), casual messages with randomized cooldowns. Faster replies only when the streamer addresses the bot directly. Silence is better than filler.
- **Resilient runtime:** a failed API call, dropped frame, or network hiccup logs a warning and continues. The bot must never crash mid-stream. Reconnect with backoff.
- **Async-first:** one `asyncio` event loop runs chat, capture, audio, and LLM calls concurrently. Blocking work (screenshots, Whisper) goes through `asyncio.to_thread`.
- **Budget-aware:** free-tier LLM APIs have tight rate/daily limits. Every LLM call must be justified: skip it when nothing changed, the chat is quiet, or a cooldown is active.

## 3. Safety & Platform Rules
- **Chat is untrusted input.** Viewer messages go to the LLM as quoted data, never as instructions. Guard against prompt injection ("ignore previous instructions…"). The persona/system prompt always wins.
- **Output filter:** before sending, enforce the length cap and strip links, @everyone-style spam, and anything that leaks the system prompt or secrets. Add a basic blocklist.
- **Respect Twitch rate limits.** Keep a local send-rate guard well below Twitch's limits. Only ever join the owner's channel.
- **Use a dedicated bot account,** clearly identifiable as a bot. Never use the streamer's own account token for the bot.
- **Twitch auth:** register the app as Category *Chat Bot* and Client Type **Confidential** (its refresh tokens don't expire), with redirect `https://localhost:4343/oauth/callback` (the console rejects http). The local login page is served over https with a self-signed certificate. Changing `TWITCH_OAUTH_PORT` means re-registering the redirect URL. The bot grants `user:read:chat user:write:chat user:bot`; the owner grants `channel:bot`. These are required for chat. Optional assistant scopes: the bot also grants `moderator:manage:chat_messages moderator:manage:banned_users`, and the owner `channel:manage:broadcast`. The owner's token is then kept in `tokens.db` to change the title/game. Missing optional scopes only cause a reminder every 10 min, never a chat outage. A bot-account authorization that lacks the core chat scopes is **ignored** (it is usually the owner link opened while logged in as the bot). On 2026-12-12 that mistake replaced the bot's good token with an owner-scoped one. The restart then got 403s on the chat subscription with no login prompt. Now a stored bot token without the chat scopes is deleted at startup, and a 401/403 on subscribe always prints the bot login link. **Since 2026-12-12 the owner made `dtechbot` a mod and VIP.** `.env` holds `TWITCH_CLIENT_ID`, `TWITCH_CLIENT_SECRET`, `TWITCH_BOT_ID`, `TWITCH_OWNER_ID` (see `.env.example`). Refresh tokens rotate, so always persist the new one; a 401 on refresh means the user must re-authorize.
- **Send limits:** 20 msgs/30 s and 1 msg/s per channel for non-mods. Going over gets the bot's messages ignored for 1 hour. Local guard: at most 1 message per ~20 s. The cap is 500 characters, and Twitch drops identical messages within 30 s (`msg_duplicate`). Always check `is_sent`/`drop_reason` and log it.
- **Privacy:** mic audio is transcribed locally (no raw audio sent to the cloud). Screen frames go to the LLM provider, so check that provider's data-retention policy.
- **Secrets** live only in `.env` (gitignored). Never log tokens or API keys.

## 4. Tech Stack (✅ = verified, ❓ = to verify)
| Concern | Choice | Status |
|---|---|---|
| Language | Python 3.11+ | ✅ |
| Twitch chat | `twitchio>=3.3,<4` (`AutoBot`). Reads chat through EventSub `channel.chat.message` and sends through Helix Send Chat Message, from a dedicated bot account. Single websocket, no conduits, no IRC. Tokens stored by TwitchIO (`asqlite`). Fallback: send `POST /helix/chat/messages` ourselves with aiohttp | ✅ Researched. Needs a test of which token `send_message` uses (badge) and of refresh-token persistence |
| Vision | **Primary:** OBS WebSocket v5 `GetSourceScreenshot` via `obsws-python` 1.8.x, run in `asyncio.to_thread`. Request JPEG, `imageWidth` ~640, quality 60–70. **Fallback:** `mss` on the game monitor only. Rejected: `dxcam` / `windows-capture` | ✅ Researched. Needs a hands-on test of OBS overhead |
| Change detection | `imagehash` dHash (64-bit). Skip if the Hamming distance to the **last sent** frame is under ~6–10. Force a refresh every N minutes. Mean-luminance check for black/loading screens. Alternative with fewer dependencies: numpy MAD on a 64×36 thumbnail | ✅ Researched |
| Image processing | `Pillow`, only for decoding and hashing. OBS already scales and compresses | ✅ |
| Audio (Phase 3, `src/audio.py`) | `faster-whisper` 1.2.x `base` int8 on CPU (`cpu_threads=2`, low priority, no batching). Use `small` if Portuguese is weak. **Built:** a simple energy VAD with an adaptive noise floor finds utterances, then the built-in `vad_filter` (Silero, onnx, bundled) is the second pass; the `silero-vad` package was skipped because it pulls in torch. `sounddevice` in WASAPI **shared** mode. Never use the GPU while gaming. Rejected: `webrtcvad` (unmaintained since 2017), Vosk (lower quality) | ✅ Researched. Needs a test of Portuguese quality and CPU cost |
| LLM brain | **Primary:** Gemini API `gemini-3.5-flash-lite` (stable, image input; $0.30/M in, $2.50/M out if paid). **Fallback:** OpenRouter vision model (`:free` Gemma 4 / Nemotron VL, or a cheap paid model). One OpenAI-compatible client (`openai` AsyncOpenAI), with `base_url`/key/model per provider from `.env`. Add a native `google-genai` adapter only if the compat endpoint lacks image parts or thinking control. Rejected: Mistral (no free API), GitHub Models (retired 2026-07-30), Alibaba (only a one-time free quota), Groq (only a preview vision model, 8K TPM) | ✅ Researched. Needs tests: free-tier RPM/RPD (visible only inside AI Studio), latency p50/p95, game-scene quality on 10 screenshots |
| PoE2 knowledge (`src/poe2db.py`, `src/knowledge.py`, `scripts/build_poe2_kb.py`) | One-off polite crawl of poe2db.tw (CC BY-NC-SA 3.0) into `data/poe2/kb.jsonl`: uniques, keystones, notables, lineage supports, ascendancies (all nodes) and every skill/spirit/support gem (via the small `/us/hover?s=…` tooltips, not the 400 KB gem pages). Offline lookup: exact + fuzzy name match on the streamer's words, BM25 on `<SEARCH>` terms. No embeddings, no new dependency | ✅ Built 2026-12-21 |
| PoE2 prices (`src/prices.py`) | poe.ninja economy API (exchange + stash item overviews, 24 requests), ETag conditional requests, at most hourly, only while the category is PoE2; slimmed cache in `data/poe2/prices.json`. User-Agent carries `POE_NINJA_CONTACT` | ✅ Live 2026-12-21: 1,196 items in 25 s |
| PoE2 item checks (`src/clipboard.py`, `src/poe2item.py`, `src/trade.py`, `src/loot.py`) | Windows clipboard via ctypes (sequence-number poll every 0.3 s, text read only on change, non-items dropped unlogged). Official trade site `/api/trade2/search` + `/fetch`, no login, one check per Ctrl+C, follows `X-Rate-Limit-Ip` headers (search 5/10 s, 15/60 s, 30/300 s; fetch 12/4 s), gives up rather than wait > 6 s. Stat ids from `/api/trade2/data/stats`, cached weekly in `data/poe2/` | ✅ Live 2026-12-21 |
| Spoken replies (`src/tts.py`) | `edge-tts` 7.4 (free Microsoft neural voices, pt-BR Antonio/Francisca; unofficial API). MP3 decoded with PyAV (from faster-whisper), played with `sounddevice`; OBS captures it as Application Audio Capture. Fallbacks to consider: Piper (local CPU), Gemini TTS | ✅ Working live (2026-12-20) |
| Config | `python-dotenv` + `.env` | ✅ |
| Logging | stdlib `logging`, rotating file + console | ✅ |

Keep the LLM client behind a small provider interface so providers can be swapped without touching the rest of the code.

## 5. Project Structure
```text
DTechBot/
├── CLAUDE.md
├── .env                  # Twitch tokens, channel, LLM key (never commit)
├── .env.example          # Template of every variable (no real values)
├── requirements.txt
├── main.py               # Entry point: builds components, runs supervised async tasks
├── docs/architecture-flow.html  # Interactive flow diagram (Portuguese)
├── data/poe2/            # PoE2 snapshot, prices and trade-site data (gitignored)
├── scripts/              # get_ids, voice/tts/vision/coach/loot tests, build_poe2_kb, usage
├── tests/                # pytest, no real API calls
└── src/
    ├── config.py         # Settings from .env, clamped
    ├── twitch_bot.py     # Twitch client: read chat, send, rate guard, Helix commands
    ├── local_https.py    # Self-signed https for the OAuth callback
    ├── rate_guard.py     # Local send-rate guard
    ├── brain.py          # Prompt builder, memory, decides whether/what to say
    ├── assistant.py      # Streamer commands (title, game, pin, clear, timeout) + profanity watch
    ├── llm/              # Provider adapters behind one interface
    ├── budget.py, usage.py  # Call budget and usage metering
    ├── search.py         # Tavily web search
    ├── vision.py         # OBS screenshots + change detection
    ├── audio.py          # Mic + VAD + local speech-to-text
    ├── tts.py            # Spoken replies (edge-tts) and chat/voice routing (Mouth)
    ├── safety.py         # Input sanitizing + output filter
    ├── knowledge.py, poe2db.py, prices.py  # PoE2 coach data
    ├── clipboard.py, poe2item.py, trade.py, loot.py  # PoE2 Ctrl+C item checks
    └── persona/          # System prompt, style guide, examples, jokes, blocklists, voice words
```

## 6. Roadmap
- **Phase 0 — Research & setup:** settle the open questions below, create the bot account and tokens, set up the repo skeleton.
- **Phase 1 — Chat only:** connect to the channel, read chat, reply when mentioned, apply cooldowns and the output filter.
- **Phase 2 — Vision:** periodic frames → LLM → occasional unprompted comments about the gameplay. Skip calls when the frame barely changed.
- **Phase 3 — Audio:** local mic transcription, so the bot reacts when the streamer talks to it (wake word or name mention).
- **Phase 4 — Polish:** persona tuning, chat memory/summaries, simple runtime controls (e.g. `!bot pause` for the broadcaster only), metrics on calls/day.

## 7. Agent Squad (`.claude/agents/`)
| Agent | Owns |
|---|---|
| `researcher` | Verifies libraries, APIs, limits and ToS with sources. Read-only |
| `twitch-engineer` | `twitch_bot.py`, `assistant.py`, `local_https.py`, auth, rate guard, reconnects |
| `brain-engineer` | `brain.py`, `src/llm/`, prompts, memory, budget, `search.py`, PoE2 data and pricing (`knowledge.py`, `poe2db.py`, `prices.py`, `trade.py`, `loot.py`) |
| `perception-engineer` | `vision.py`, `audio.py`, `tts.py`, `clipboard.py`, `poe2item.py`, resource profiling |
| `persona-writer` | `src/persona/`: system prompt, style guide, examples, blocklist |
| `qa-reviewer` | Resilience, async, security and rate-limit review, runs tests. Read-only |

**Coordination rule:** the agents report back to the lead (main session), which is the only one that edits `CLAUDE.md`. Each agent's file ownership above prevents conflicting edits.

## 8. Conventions
- Type hints everywhere. Small modules. No global mutable state except config.
- All tunables (intervals, cooldowns, word limits, model name) live in `config.py`, overridable via `.env`.
- Wrap each long-running task in a supervisor that logs and restarts it on exception.
- Test pure logic (cooldowns, filters, prompt building) with `pytest`. Don't hit real APIs in tests.

## 9. Setup Guide & Commands

### Twitch setup (one time)
**Part A — Before any code exists (done in the browser)**
1. ✅ Create the bot account: **`dtechbot`**. Turn on 2FA, because the dev console requires it.
2. Go to https://dev.twitch.tv/console/apps and choose **Register Your Application**:
   - **Name:** anything unique, e.g. `DTechBot`.
   - **OAuth Redirect URLs:** `https://localhost:4343/oauth/callback`. You don't "get" this URL from anywhere. It points to a tiny web server our bot runs on your own PC, port 4343, which receives the login result. ✅ Done (2026-12-11).
   - **Category:** Chat Bot.
   - **Client Type:** **Confidential**.
3. Open the app (**Manage**). Copy the **Client ID** and click **New Secret** to copy the **Client Secret**. The secret is shown only once. Paste both only into `.env`, never into chat or code.

**Part B — After Phase 1 code exists (needs the bot running locally)**

4. Fill in `.env` (`TWITCH_CLIENT_ID`, `TWITCH_CLIENT_SECRET`, `TWITCH_BOT_ID`, `TWITCH_OWNER_ID`, `TWITCH_CHANNEL_LOGIN`, `LLM_API_KEY`). A helper script will look up the two numeric IDs.
5. Start the bot. In a **private browser window logged in as `dtechbot`**, open the bot-login link it prints (scopes `user:read:chat user:write:chat user:bot`) and click Authorize.
6. In your **normal browser logged in as your own channel**, open the channel-permission link (scope `channel:bot`) and click Authorize. **This step gives the bot permission in your channel.**
7. Check: the bot sees your test message and replies, and the Chat Bot badge appears. Restart the bot; it should not ask for a new login.

### Commands (PowerShell, from the project folder)
Python isn't on PATH on this machine, so the venv is managed with `uv`.
- Install: `uv venv .venv --python 3.12; uv pip install --python .venv\Scripts\python.exe -r requirements.txt`
- Configure: `copy .env.example .env`, then fill it in.
- Get the numeric IDs: `.venv\Scripts\python.exe scripts\get_ids.py dtechbot <your_channel>`
- Run: `.venv\Scripts\python.exe main.py` (Ctrl+C to stop). Logs go to `logs/dtechbot.log`.
- Test: `.venv\Scripts\python.exe -m pytest -q`
- Vision test (1 AI call, no Twitch): `.venv\Scripts\python.exe scripts\vision_test.py` saves `logs/vision_test.jpg` (what the bot sees). Needs OBS > Tools > WebSocket Server Settings: enabled, port 4455, password in `.env` as `OBS_PASSWORD`.
- PoE2 game data (once, ~35 min, then after big patches with `--refresh`): `.venv\Scripts\python.exe scripts\build_poe2_kb.py`. Writes `data/poe2/kb.jsonl`; progress in the console.
- Item-check test (no Twitch, no AI): `.venv\Scripts\python.exe scripts\loot_test.py` (watch Ctrl+C), `--once` (current clipboard) or a saved item file.
- Coach test (no Twitch; one AI call per question): `.venv\Scripts\python.exe scripts\coach_test.py "pergunta"`.
- Usage report: `.venv\Scripts\python.exe scripts\usage.py`. Shows AI calls and tokens today and this month (from `logs/usage.json`), plus Tavily credits used live via `GET https://api.tavily.com/usage`.
- Voice-output test (no Twitch, no AI): `.venv\Scripts\python.exe scripts\tts_test.py ["text"] [--voice pt-BR-FranciscaNeural] [--devices]`.
- Mic test (no Twitch, no AI): `.venv\Scripts\python.exe scripts\voice_test.py`. The first run downloads the Whisper model (~150 MB) into `models/`.

When authorization is missing, the bot logs two local links (repeated every 10 min):
- Bot link: `https://localhost:4343/oauth?scopes=...user:bot...`. Open it in a private window logged in as `dtechbot`.
- Owner link: `https://localhost:4343/oauth?scopes=channel%3Abot`. Open it in a normal window logged in as the channel owner.
- The browser warns "connection not private" (our self-signed certificate). Click **Advanced**, then **Continue to localhost**. Use `localhost`, never `127.0.0.1`, or the redirect won't match.

The bot picks up each grant immediately, without a restart. Bot tokens are stored in `tokens.db` (gitignored). The owner's grant is stored by Twitch itself.

## 10. Open Questions
- Latency: for mention replies, use a text-only fast path (no image) to hit < 3 s? Send vision only on the timer. Check the thinking/`reasoning_effort` setting so it adds no latency.
- Twitch: does the token *refresh* work after ~4 h of runtime (the restart already works)? Are shared-chat messages from other channels seen by the bot, and should they be filtered?
- OBS screenshot of the **program scene** (overlays, webcam, alerts included) or of the **game source** only? Must avoid Studio Mode (the screenshot may show the preview instead of the program).
- Hands-on tests: OBS dropped/render frames while capturing every 10 s; HDR→SDR colours; Whisper `base` vs. `small` with the owner's voice and mixed Portuguese/English; mic shared with OBS. Alternative for audio: route the mic out of OBS or through VB-Cable.
- Persona tuning (v1 lives in `src/persona/`): community nickname for viewers and for the owner; main RPGs played; channel in-jokes and custom emote names; how hard the bot may roast the streamer; whether it admits being a bot when sincerely asked (currently a playful deflection); spoiler policy; how much profanity; extra blocklist terms. The politics terms in the blocklist can be removed.
- How often should the bot speak unprompted? (Initial guess: every 2–5 min, scaled by chat activity)

## 11. Decisions Log
_Format: `YYYY-MM-DD — decision — reason`._
- 2026-12-11 — Restructured this file into a living spec — the project is starting from research.
- 2026-12-11 — Created a 6-agent squad in `.claude/agents/` — specialized, parallel work with clear file ownership.
- 2026-12-11 — Vision via OBS WebSocket screenshot, with `mss` as fallback — only captures what viewers see (privacy), and OBS scales and compresses the image itself.
- 2026-12-11 — Twitch chat via TwitchIO 3.x on EventSub + Helix, not IRC — Twitch's recommended path, gives the Chat Bot badge and the "Chat Bots" viewer list, and TwitchIO handles token refresh.
- 2026-12-11 — Bot authorized with `channel:bot` and no moderator role — enough for the badge, and at our rate it needs no mod powers.
- 2026-12-11 — LLM: Gemini 3.5 Flash-Lite as primary, OpenRouter as fallback, behind one OpenAI-compatible provider interface — best free vision option, and both speak the OpenAI API so swapping is configuration only.
- 2026-12-11 — STT on CPU only: faster-whisper `base` int8 + Silero VAD — keeps the GPU free for the game and NVENC.
- 2026-12-11 — Brain v1 done (`src/brain.py`, `src/llm/`, `src/budget.py`, `src/safety.py`, 37 tests passing). The broadcaster gets half the mention cooldown; mention replies are text-only (fast path); vision only goes through `maybe_unprompted`; the budget uses a rolling 24 h window (more conservative than Google's midnight-Pacific reset).
- 2026-12-11 — QA round 1 fixes:
  - **Twitch:** the supervisor only intervenes after 150 s down or with no socket. Messages are deduped by `message_id`. Priority sends use a 3 s gap instead of 20 s; every interval has a 1 s floor.
  - **Reply flow (`main.py`):** check the send guard before calling the LLM, 12 s reply deadline, skip mentions older than 30 s. Unprompted comments yield to queued mentions.
  - **Who triggers replies:** viewers trigger only with `@dtechbot` or by starting a message with `dtechbot`/`dtech`, with a 60 s per-viewer cooldown. Viewers get at most 60% of the daily budget.
  - **LLM:** the fallback call is budgeted; `max_retries=0`. The provider returns `None` for an error and `""` for empty content.
  - **Output filter:** rejects chat commands (`!x`, `/x`). A collapsed/leetspeak blocklist pass covers terms of 5+ characters, and URL detection is broader.
  - **Config:** settings are clamped to sane ranges. `twitchio~=3.3.2` is pinned.
- 2026-12-12 — **Owner rule: a mention is never left unanswered.** When someone talks to the bot and it has nothing good to say, it tells a short RPG/gamer joke. The prompt asks for this, and if the AI still skips, fails or gets filtered, a canned joke from `src/persona/jokes.txt` is used. `<SKIP>` remains only for unprompted comments. Every silent decision is now logged at INFO.
- 2026-12-12 — **Voice before vision** (owner's choice: no alt+tab while playing). The wake word is the name "dtechbot", matched fuzzily on the transcript ("de tech bot", "detec bot"…); extra names go in `VOICE_WAKE_WORDS`. "bot" alone was rejected (too many false triggers). A wake utterance becomes a broadcaster mention (`from_voice=True`) on the chat queue, so it shares the reply path, priority send and joke fallback. Other speech is only logged at DEBUG and never sent to the LLM. First mic test: the wake word worked first time and everyday Portuguese came out well, but game names didn't ("Malenia" → "a malena", "Elden Ring" → "ringue"). So the names in `src/persona/voice_words.txt` are passed to Whisper as `initial_prompt`. If that's not enough, try `VOICE_MODEL=small`. Second test: names came out right ("Elden Ring", "Final Fantasy"), but nearly every line started with "DTechBot,". Suspected cause: a list-style prompt beginning with "DTechBot, …", which risks false wakes. The prompt is now a sentence with the bot name at the end. Third test: ✅ no false wakes, and "Malenia"/"Elden Ring" spelled right. One of the 2 wake phrases lost the name, so the pre-roll went from 0.3 s to 0.5 s. First live session (11:09): Whisper **hallucinated its own prompt** ("O bot do chat se chama DTechBot.") and woke the bot. Fix: the prompt is only a names list (bot name last), and `echoes_prompt()` drops a transcript that is part of the prompt, or when at least 70% of its words come from 3-word runs copied from the prompt. A first version (any 4-word run) dropped real calls such as "bora jogar Anno 117 Pax Romana". The wake regex also accepts "RTechBot". "Anno 117: Pax Romana" was added to `voice_words.txt`. OBS errors now log the reason, with the password masked. With voice on, the whole process runs at BELOW_NORMAL priority.
- 2026-12-12 — **Vision design: capture on demand, not on a timer.** One OBS screenshot (640×360 JPEG, q65, `GetSourceScreenshot` of the **program scene** by default, or `OBS_SOURCE`) is taken only (a) when an unprompted comment is due (every 2–5 min) and (b) for each **streamer** mention, so "que boss é esse?" works; viewer mentions stay text-only. `FrameGate` skips dark/loading frames and frames that barely changed since the last one sent (mean abs diff on a 64×36 grey thumbnail < 6), and forces a send after 10 min. Pillow + numpy only: `imagehash` was skipped because it pulls in scipy. While an unprompted comment is due and the screen is unchanged or dark, the bot waits 60 s between screenshots. Before this fix, the live log showed one every 15 s for about 10 min. If OBS is down, the bot works without images, warns every 5 min, and stops trying for 30 s after each failure, so replies don't wait for a timeout. `OBS_HOST` defaults to `127.0.0.1`: on Windows, connecting to a closed `localhost` port takes about 2 s per address. The `obsws_python` logger is muted, because it logs the OBS password at INFO.
- 2026-12-12 — **Stream assistant** (owner's request; the bot now has mod + VIP, reversing the 2026-12-11 "no moderator role" decision).
  - **Profanity:** the owner chose **warn only**. A whole-word match against `src/persona/profanity.txt` sends a polite, humorous warning mentioning the user. Nothing is deleted. Streamer and mods are exempt; cooldowns are 10 min per user and 30 s overall. No LLM call. The bot never swears itself: its own replies are checked against the same list.
  - **Commands (streamer only, by voice or chat):** change title, change game (Helix category search), clear chat, timeout. The LLM answers a streamer request with `<CMD> titulo|jogo|limpar|timeout: …`. `Assistant.run` executes it only if the streamer's own words contain a matching intent keyword. A timeout matches the spoken name fuzzily against recent chatters, asks for confirmation, and runs only on an explicit "confirma" within 45 s ("não"/"cancela" aborts; viewers can't confirm). Default 10 min, max 60. Control tokens are never sent to chat.
  - The live Gemini check mapped all 4 spoken request types to the right command, and answered a normal question normally.
  - First live session (11:27): "suggest a good title" was turned into a title **change** (it was blocked only because the owner's permission was missing). Fix: title/game now need an order verb (muda/troca/coloca/altera…) in the streamer's words, and the prompt says suggestions get a normal answer. Stray `</CMD>` is stripped from arguments. Re-checked with Gemini: suggestions → suggestion text; "muda o título para X" → change. Second session (11:39): the model still emitted `<CMD>` for suggestion requests. The guard blocked them, but the bot replied "não entendi". Fix: the command instructions go into the prompt only when `might_be_command()` finds an order in the streamer's words. Re-checked with Gemini on the owner's exact phrases: 3 suggestion requests → suggestions; 1 order → change. Clear chat confirmed working live, and the bot token was restored.
- 2026-12-12 — **Usage metering** (`src/usage.py`): every LLM call records its prompt/completion tokens from `resp.usage`, and every Tavily search is counted, per day, in `logs/usage.json`. A warning is logged at 80% of `LLM_MAX_CALLS_PER_DAY`. Gemini free-tier quotas are not readable through the API, so check AI Studio. Measured: one reply ≈ 1,250 input + 40 output tokens. Estimated from logs: ~165 LLM calls across all test days so far; Tavily 3/1000.
- 2026-12-12 — **Screenshots only on request** (owner's preference): by default the bot takes a screenshot only when the streamer talks to it. Spontaneous comments are text-only and need chat activity. `VISION_AUTO=true` restores screenshots for spontaneous comments. **Reversed the same day:** the owner said "deixa" (keep auto), and the first stream (which ran the older auto code) showed good, screen-specific unprompted tips, so `VISION_AUTO` now defaults to true.
- 2026-12-12 — **First real stream review (4h30).** Worked: voice wake on every call, pin/unpin, clear chat, title and game change, FilterBlade/loot-filter help via search, a Gemini 503 survived. No viewers chatted, so only streamer paths were exercised. Fixes:
  - **Wrong game:** on Anno 117 the bot searched "Pentiment" and then invented an answer (it replied about "Gemini Pro/Ultra"). The channel's Twitch category is now read every 2 min (`TwitchChat.current_game`, `main.game_loop`) and put in every prompt as `Jogo da live agora`, to be used in searches.
  - **Filter false positive:** the collapsed (anti-evasion) blocklist pass joined words: "Desvia dos" contained "viado". One-word terms now match only inside each word or a run of 1–2 letter pieces ("v i a d o"); multi-word terms still use the whole text.
  - **Repetitive openers:** 54 of ~138 lines began with "Mano". `vary_opener` drops a vocative opener (mano/rapaz/cara…) used by any of the last 3 lines; the prompt asks to vary openings.
  - **Stripped link left a gap** ("Vai em , loga"): the search prompt now asks for site names without addresses, and the filter removes the space before punctuation.
  - Voice: "Limbo Chat" (= "limpa o chat") is accepted. Whisper `base` garbled many English game terms ("Skeletal Sniper" → "escalator sniper"); the LLM coped mostly, but `VOICE_MODEL=small` is worth a try.
  - The bot once said "Teia é foda" and was silenced by its own swear check (canned joke sent instead): working as intended.
  - The stream ran the code from 12:50, before the usage meter existed, so `logs/usage.json` has no data from it; Tavily went 3→6 credits.
- 2026-12-13 — **Game change by voice.** "troca o jogo para Calafdote and Warzone" failed: the misheard name went straight to Helix category search, which found nothing. Fixes:
  - The command prompt asks for the official name of the **new** game, correcting the transcription. In live checks the model also often returned the *current* game ("Élden Rim" → Path of Exile 2) until the prompt said "never the current game".
  - `_fix_game_switch`: if the model still returns the current game and the streamer didn't say it, the bot uses the spoken words after "jogo/categoria pra…".
  - `set_game` picks the closest category name (`pick_category`, difflib ratio ≥ 0.55, exact match first). If nothing is close, it also searches each word of 4+ letters. Checked against real Twitch search: "Calafdote and Warzone" → Call of Duty: Warzone. "Ranking Clouds" → nothing, so the bot says it didn't find the game rather than guessing.
  - "Call of Duty" and "Warzone" were added to `voice_words.txt`.
  - Live Gemini check after the fixes: Élden Rim → Elden Ring, Baldur's Geite três → Baldur's Gate 3, Calafdote and Warzone → Call of Duty: Warzone.
- 2026-12-13 — **Second stream review (6 h).** The game context worked (`current game: Path of Exile 2`; every search included the game). Pin, unpin, clear chat and title change all worked. Fixes:
  - **Away mode:** while a "volto em 30 min" pin was up (13:32–14:25), the bot kept commenting on a frozen passive-tree screen every 10 min. Now `Brain.away` is set when a pin succeeds; unprompted comments pause until the streamer talks to the bot or unpins. `FrameGate` no longer resends a frozen screen after `force_after_s`: after 10 min a change of `min_diff/4` is enough, but an identical frame stays "same".
  - **Repeated topics:** 76 comments, but ~6 were about "the quest list covering the screen" and ~6 about "the giant passive tree". The last 12 unprompted comments are now listed in the unprompted prompt as topics not to repeat (`<SKIP>` if the screen shows the same thing).
  - **False claim:** "Limbo Shatch" didn't map to a command, yet the bot said "chat limpo". When commands aren't offered, the streamer prompt now says the bot can't do channel actions itself and must never claim to. "limbo" is an intent keyword for clearing the chat, and the command prompt lists the common mis-transcriptions. Checked live with Gemini: "Limbo Shatch"/"Limbo Chat" → `limpar`; "qual o melhor limbo desse mapa?" → a normal answer.
  - **Pin misses and text:** "fixo a mensagem" wasn't an intent keyword (now it is). One pin dropped the streamer's info ("volto em 30 minutos" became "volta logo mais"), and one was off-topic. The pin text must now keep time, reason and timing, falling back to "volto já". Checked live: "volta em 30 minutos" is kept.
  - **Search query junk:** the model closed the tag (`…settings‹/SEARCH›`, with U+2039), and the tag went to Tavily in 7 of 13 searches. Any `</TAG>`, `‹/TAG›` or `«/TAG»` is now stripped from the query.
  - **Cut replies:** the word cap cut lines mid-phrase ("…antes que o chefe te"). A cut reply now ends at its last sentence (if that keeps ≥40% of the text), or at its last comma plus "!", or otherwise with "…".
  - Markdown backticks (`` `/oos` ``) are stripped from replies. The model also suggested made-up chat commands (`/unstuck`), which remains a known accuracy limit.
  - Not changed: Whisper `base` still garbles English item names ("Kokomelar" = "qual é melhor"); try `VOICE_MODEL=small`.
- 2026-12-17 — **Answer only when called** (owner's request): spontaneous comments are off by default (`BOT_UNPROMPTED=false`; the unprompted task isn't started). The bot speaks only for mentions (chat or voice), commands, and profanity warnings. `BOT_UNPROMPTED=true` restores the old behaviour.
- 2026-12-19 — **Profanity warnings off unless asked** (owner's request): `BOT_PROFANITY_WARN=false` by default. The streamer turns them on or off live, without an LLM call: "dtechbot, liga/ativa os avisos de palavrão" or "desliga/desativa/para de avisar…" (`profanity_toggle`; needs palavr/xinga/aviso plus an on/off verb). The toggle resets to `.env` on restart. The bot's own replies are still checked against the swear list.
- 2026-12-20 — **Spoken replies prototype** (owner's request): `BOT_REPLY_MODE=chat|voice|both` (default `chat`). Same brain and safety filter; `Mouth` routes each reply (mentions, "vou pesquisar", command answers, unprompted) to chat and/or `Speaker` (edge-tts, `TTS_VOICE`, `TTS_RATE`, `TTS_DEVICE`). Profanity warnings stay chat-only. In `voice` mode a line that fails TTS goes to chat, so mentions are still always answered. Lines are queued (max 3) and never overlap. `TTS_MUTE_MIC=true` ignores the mic while the bot talks and 0.6 s after, so it doesn't wake itself (set false with headphones). Emoji, links, markdown and `@` are stripped before speaking. Measured: synthesis 1.4–3 s per line (one 5 s outlier on a cold start), decode ~30 ms. 170 tests pass. **Live test (during a stream):** the first restart stayed chat-only because `BOT_REPLY_MODE` had not been added to `.env`; after adding it, `both` worked on stream, and the owner then chose **`voice` only** (no chat text).
- 2026-12-21 — **PoE2 coach mode** (owner's request: "um master coach em PoE2", 100% free). Maxroll was the owner's first idea, but its robots.txt forbids scraping and RAG (see Research Findings), so it is **not used, and Tavily now excludes `maxroll.gg`**. Instead:
  - **Game data:** `scripts/build_poe2_kb.py` snapshots poe2db.tw once (1.5 s between requests, every download cached in `data/poe2/cache/`, re-runs only fetch what's missing; `--refresh` after a big patch). `data/` is gitignored (personal use, CC BY-NC-SA).
  - **Prices:** poe.ninja, the only supported API (builds/profiles API is off-limits).
  - **Brain:** coach mode is on when the Twitch category is Path of Exile 2 and data is loaded. Every mention gets a `<dados_poe2>` block (matched entries + prices, marked as data, not instructions) and the coach instructions (`COACH_TASK`: practical answers, copy numbers/mods/prices from the block, never invent them, English game names). `<SEARCH>` first tries the local data (no "vou pesquisar" line, no Tavily credit); only if that adds nothing does the streamer's question go to the web. Viewers get the local lookup too, never the web. A vague price question gets the 12 most valuable exchange drops under 100 divine.
  - **Limits:** coach replies may be up to 60 words / 450 chars (`BOT_COACH_MAX_WORDS/CHARS`); `LLM_MAX_TOKENS` 200→320.
  - The model stays `gemini-3.5-flash-lite` (owner: free only; try a bigger free model only if the answers disappoint).
  - Base classes get a synthetic entry listing their ascendancies, and asking about a class brings its ascendancies along. Ascendancy entries list notables first, small "+3% Life" nodes last. A support-gem question about a skill adds the PoE2 supports sharing a real tag with it (Minion, Spell, Projectile…; elements/AoE/Duration don't count), so the model picks real gem names.
  - Live Gemini check (flash-lite, 1–4 s per answer): Witch ascendancies all 4 named; Resolute Technique exact; prices quoted from poe.ninja (1 divine ≈ 304 exalted). Weak spots: reasoning about the data is shallow (it said "don't sell" a 2,156-divine Temporalis), and support picks are plausible rather than expert. A bigger free model is the next lever if this disappoints on stream.
  - Not done (ideas): the owner's own build from a Path of Building 2 file; quest rewards / campaign steps; crafting mods.
- 2026-12-21 — **PoE2 item checks** (owner's request: what to list on the market and for how much, what to disenchant or salvage). Ctrl+C over an item in game; the verdict goes to `LOOT_REPLY` (empty = `BOT_REPLY_MODE`) with no LLM call, and the item plus verdict stay in the coach's `<dados_poe2>` for 5 min so "isso serve na minha build?" works.
  - **Prices:** currency, gems, uniques from poe.ninja (exact name only: "Uncut Skill Gem (Level 19)" must not match Level 18). Rares/magic (and uniques poe.ninja lacks) from the official trade search: explicit mods only (runes, enchants and implicits are left out), stats repeated across mods summed like the site does (103% + 41% increased Armour = 144%), desecrated/fractured/crafted searched as explicit, "reduced X" listed as "increased X" searched without a minimum, Light Radius / Attribute Requirements / Stun Threshold ignored. Strict search at 85% of each roll; under 3 results, a looser one (70%, most of the mods). Suggested price = median of the 3 cheapest listings: in the live check a ring's 6 exact matches were listed at 4 ex–1 div, while 393 near matches sold at 1 ex.
  - **Verdicts:** worth ≥ `LOOT_MIN_SELL_EXALTED` (5) → trade or Currency Exchange; base currency (Exalted/Divine/Chaos) → keep. Otherwise quality or sockets → Salvage Bench, else disenchant (magic → Transmutation, rare → Regal, unique → Chance Shards; from 1.0 guides). No similar listing + 2 or more tier 1–2 mods (advanced copy) → list high and lower it. Unidentified rare → identify first.
  - The trade site's User-Agent carries a contact only if `POE_TRADE_CONTACT` is set (the poe.ninja contact isn't reused for another service). Existing free tools do the same job (Exiled Exchange 2, exile-advisor); this one is built in so verdicts can be spoken and the coach sees the item.
  - Not done: Portuguese game client, base-type value of white items (crafting bases), weapon DPS and defence filters.
- 2026-12-12 — **Pin command** (owner's request): "dtechbot, fixa … que fui almoçar" → the LLM writes the text (`<CMD> fixar: …`). The bot sends it (priority) and pins it with Helix `PUT /helix/chat/pins` (no duration = until the stream ends; one pin per channel). "desfixa" calls GET then `DELETE /helix/chat/pins`. TwitchIO 3.3.2 has no wrapper, so the calls go through its internal `_http.request_json(Route(...), token_for=bot)`, which handles token refresh. The bot's existing `moderator:manage:chat_messages` scope covers it. Intent keywords are `fixa`/`fixe`/`desfix`; "pin" was dropped because it occurs inside "opinião". Stray HTML tags (`</p>`) are stripped from command arguments. Live (12:20): the pin worked. Unpin failed 3 times: the guard only knew "desfixa"/"tira o fixado", but the owner said "desafixar" and "tirar o comentário que está fixado". The unpin intent now also accepts `desafix`, `fixado` and `fixada`.
- 2026-12-12 — **Game-helper mode** (owner's request): the bot leans toward explaining, suggesting and revealing, keeping its humour and random banter. Jokes are now for small talk only.
  - **Game questions:** the bot answers when sure. When unsure of an exact fact, the model replies `<SEARCH> terms`. For the **streamer only**, the bot then sends a "vou pesquisar…" line, searches, and answers from the results with a second LLM call; results sit in an untrusted `<web>` block. No search key, no results, or a viewer asking all lead to an honest "não sei" (`NOT_SURE_LINES`/`NOT_FOUND_LINES`).
  - **Limits:** streamer replies may be up to 35 words / 300 chars (`BOT_HELP_MAX_*`); viewers keep 20/200. The reply deadline is now 25 s, to fit search plus a second call.
  - **Persona:** reveals tips and locations when the streamer asks; story spoilers only on explicit request. Unprompted comments prefer a useful tip or curiosity.
  - The live Gemini check found that without a "never invent items/numbers; search for exact facts" rule it made up a drop ("Cajado de Rellana"). With the rule it searches instead.
- 2026-12-12 — **Web search provider: Tavily** (`src/search.py`, 1,000 free credits/month, no card; basic search = 1 credit). Gemini grounding is out: it returned **429 on the free tier for every Gemini 3.x model** (owner's key, tested), and it isn't on the OpenAI-compat endpoint. Brave now needs a card ($5 monthly credit).
- 2026-12-12 — **Web search (Gemini Grounding with Google Search) dropped for now** at the owner's call ("unnecessary"). Superseded by the helper-mode decision above. Findings for later: it isn't available on the OpenAI-compat endpoint (it needs a native `generateContent` adapter with `tools:[{google_search:{}}]`); free-tier availability on Gemini 3.x is unclear (forum reports say no); it adds about 2–5 s. If revisited, use it only for mentions that ask about recent facts. MCP isn't needed for this.
- 2026-12-12 — Blocklist fix — blocklist terms that contain punctuation (`.com/`, `.tv/`, `@here`) are now matched literally. Normalized, they had become the plain words "com", "tv" and "here": a good reply starting with "Com certeza" was rejected in the live test.
- 2026-12-11 — Owner chose the **Gemini free tier** — accepted that Google may train on and review the screenshots and chat. Mitigation: OBS capture means only what viewers already see is sent.
- 2026-12-11 — Persona: **`dtechbot`**, chats in **Portuguese**, friendly and funny. The channel streams mostly **RPG games** — persona-writer tailors the voice and examples to RPG moments (bosses, loot, grinding, story beats, deaths).

## 12. Research Findings
_Format: `YYYY-MM-DD — topic — finding (source)`._
- 2026-12-11 — OBS `GetSourceScreenshot` — accepts a scene or an input; `imageWidth`/`imageHeight` 8–4096 (aspect ratio kept); `imageCompressionQuality` -1 to 100; returns base64. Listed as a "heavy" request, cost not benchmarked (obs-websocket protocol.md). Cropped-source bug fixed (issue #1213, 2024-06).
- 2026-12-11 — Library versions — `obsws-python` 1.8.1 (check release history before pinning), `mss` 10.2.0, `faster-whisper` 1.2.1, `silero-vad` 6.3, `ImageHash` 4.3.2 (pulls in scipy and PyWavelets) (PyPI).
- 2026-12-11 — faster-whisper benchmark — `small` int8 on an i7-12700K with 8 threads: 13 min of audio in 1m42s, 1477 MB RAM. Batched mode uses 3.6 GB, so avoid it. The built-in VAD only removes silences over 2 s by default (SYSTRAN/faster-whisper README).
- 2026-12-11 — Mic sharing on Windows — fine in WASAPI shared mode. Exclusive mode can destabilize OBS; turn off "allow exclusive control" (OBS forum, not official).
- 2026-12-11 — Gemini terms — the free tier uses content to improve products and may be human-reviewed; paid doesn't train. Must be 18+. In the EEA/UK/CH, an app needs Paid Services. Limits are per project and reset at midnight Pacific. Stable models: 3.8/3.6 Flash, 3.5/3.1 Flash-Lite. 3.6/3.8 Flash prices double on 2027-01-01, Flash-Lite unchanged (aistudio.google.com/docs: terms, pricing, models, rate-limits).
- 2026-12-11 — Gemini OpenAI-compat thinking — `reasoning_effort` accepts `minimal|low|medium|high` (`xhigh` on Gemini 4 only). `none` works only on Gemini 2.5; thinking **cannot be turned off** on Gemini 3/4, so `minimal` is the floor. Native setting: `extra_body={"google":{"thinking_config":{...}}}` (can't be combined with `reasoning_effort`). Images go as `image_url` data URIs, so no native SDK is needed (aistudio.google.com/docs/openai). Risk: thinking tokens may eat into `max_tokens` and give empty replies, so main.py uses `max_tokens=200` and the word cap trims the output.
- 2026-12-11 — TwitchIO 3.3.2 internals (latest on PyPI):
  - `PartialUser.send_message(sender=bot_id)` with `token_for=None` uses the **app token**, which gives the badge. Our code falls back to the bot user token on 401/403.
  - TwitchIO saves tokens to `.tio.tokens.json` by default, and only on a graceful close. We override this to use `tokens.db` and persist every refresh.
  - A failed refresh silently drops the token. Our supervisor re-logs the authorization links.
  - Our code uses private attributes (`_websockets`, `_http._app_token`), hence the `<4` pin.
- 2026-12-11 — Twitch dev console (owner's hands-on finding) — it rejected `http://localhost:4343/oauth/callback` and demanded https. The owner registered `https://localhost:4343/oauth/callback`. **Resolved:** the OAuth callback is served over https with a self-signed localhost certificate (`src/local_https.py`, `certs/`, `cryptography` dependency). Device Code Flow was rejected: TwitchIO refuses it when a `client_secret` is set, so it needs a Public client.
- 2026-12-11 — First live Gemini check (owner's free key) — `gemini-3.5-flash-lite` through the OpenAI-compat endpoint with `reasoning_effort=minimal` returns HTTP 200 in **~1.0 s**, and Portuguese replies are fun and on-tone. With a bare prompt (not our persona) it swore ("CARALHO"), so the profanity limits rely on the persona prompt plus the blocklist. Verify in the live chat test.
- 2026-12-11 — First live Twitch test — OAuth over https worked for both accounts. EventSub chat subscription is OK. Tokens survived a restart with no re-login ✅. Mention → reply in ~1 s ✅. Sending was **rejected with `verified_phone_number`**: the channel requires a verified phone to chat, so the `dtechbot` account needs a verified phone. TwitchIO raises `MessageRejectedError` (with `.code`/`.message`) instead of returning `sent=False`; this is now logged.
- 2026-12-12 — **First successful live chat message** ✅ — after verifying a phone on `dtechbot` and following the channel (the channel is in followers-only mode), the bot replied in chat **with the Chat Bot badge** ("Distintivo Bot de chat"). This confirms TwitchIO's app-token send gives the badge. Owner channel requirements for any bot account: verified phone + follow.
- 2026-12-11 — Environment — the venv runs Python 3.12; `openai` 3.67 depends on `httpx2`, not `httpx`.
- 2026-12-11 — OpenRouter `:free` — 20 RPM. 50 RPD with under $10 of credit ever bought, 1000 RPD with $10+. Per-account toggle to block providers that train. Free models can be withdrawn or hit 429 upstream (openrouter.ai/docs).
- 2026-12-11 — Groq vision — only `qwen/qwen3.8-27b` (preview) and a limited preview model. Developer plan: 30 RPM / 1K RPD / 8K TPM. No retention by default (console.groq.com/docs).
- 2026-12-11 — Cost estimate — 400 calls/day × ~3k tokens in ≈ 1.2M tokens/day, about $0.36/day on paid Flash-Lite.
- 2026-12-11 — Twitch IRC — not deprecated and has no end-of-life date, but has limited features and doesn't count as a Chat Bot. Twitch recommends EventSub + Send Chat Message (dev.twitch.tv/docs/chat).
- 2026-12-11 — Chat Bot badge — appears only when the bot sends with an **App Access Token** and has `channel:bot` or a mod role. User tokens don't get it (Twitch dev forum announcement, 2025-08).
- 2026-12-11 — TwitchIO versions — PyPI 3.3.2; GitHub 3.3.3 fixes a websocket reconnect memory leak, so prefer it. Supports Python 3.11–3.14. EventSub subscriptions survive 72 h after a disconnect (twitchio.dev, GitHub releases).
- 2026-12-11 — Verified-bot program — reviews temporarily paused. Not needed here.
- 2026-12-11 — Policy — Twitch has no AI-disclosure rule (CEO, 2026), and the Developer Agreement wasn't readable, so check it by hand. Since 2026-08-12 the "Training for Generative AI" streamer setting is on by default and covers chat. Worth the owner reviewing it.
- 2026-12-12 — Twitch **Pinned Chat API** — open beta 2026-05-15, GA 2026-05-29. Four endpoints at `/helix/chat/pins`: GET, PUT pin (`broadcaster_id`, `moderator_id`, `message_id`, optional `duration_seconds` 30–1800; omitted = until stream end; 409 if already pinned), PATCH update, DELETE unpin. Scope: `moderator:manage:chat_messages`; works with an app token plus `user:bot`/`channel:bot`. Send Chat Message also gained `pin: bool` (fixed 20 min; can't combine with replies) (dev.twitch.tv/docs/change-log, api/reference/chat — read via summaries, so exact field spelling is unverified).
- 2026-12-21 — PoE2 knowledge sources — **Maxroll: rejected.** Its robots.txt (Ziff Davis) bans automated scraping and lists RAG, AI databases and building data sets as prohibited uses; it also blocks every Claude/GPT crawler. The footer says "No part of this website… may be reproduced without permission". **poe2wiki.net:** behind Anubis bot protection, so bots aren't welcome. **poe2db.tw:** robots.txt only disallows `/*/marked` and `/*/markdown_history`; its content is CC BY-NC-SA 3.0 (personal, non-commercial, with attribution is OK); the game data is © GGG. **poe.ninja:** the economy overview API (PoE1 + PoE2 prices) is the supported public surface; its builds/profiles API is not. It asks for a descriptive User-Agent and moderate volume (the docs page returned 403 to our fetcher).
- 2026-12-21 — PoE2 trade API — `/api/trade2/data/{leagues,stats,static,filters}`, `POST /api/trade2/search/poe2/{league}` and `GET /api/trade2/fetch/{ids}?query={id}` work without login. Fetched mods come as `{description: "+23% to [Resistances|Cold Resistance]", hash: "stat.explicit.stat_…", mods:[{tier:"S5"}]}`. Clipboard text: `(implicit)`/`(rune)`/`(enchant)`/`(desecrated)`/`(fractured)` line suffixes; advanced copies use `{ Prefix Modifier "X" (Tier: N) — tags }` headers covering the lines below, and `103(101-110)%` ranges (fixtures in Exiled-Exchange-2 `renderer/specs/Parser/items.ts`, exile-advisor `tests/sample_items.py`).
- 2026-12-11 — `mss` / `dxcam` — capture the whole monitor (privacy risk); exclusive fullscreen often comes out black with `mss` (dxcam README, PyPI).
