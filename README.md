# DTechBot 🤖🎮

A lightweight AI companion for a single Twitch channel. It sits in chat like an engaged viewer: it answers when you call it by voice or in chat, looks at your gameplay through OBS, searches the web for game facts, and handles a few moderator chores. All of this runs without slowing down your game or stream.

The bot speaks **Portuguese (pt-BR)** and is tuned for RPG streams. It is friendly and funny, and it never leaves a mention unanswered: when it has nothing useful to say, it tells a gamer joke.

## Features

- **💬 Chat replies.** Answers `@dtechbot` mentions with short, casual messages (under ~20 words), with cooldowns and a send-rate guard well below Twitch's limits.
- **🎙️ Voice wake word.** Say "dtechbot" into your mic and it answers in chat in about 1 s. Speech is transcribed **locally** on the CPU with faster-whisper, and no audio leaves your PC.
- **🔊 Spoken replies.** It can answer out loud instead of (or as well as) typing in chat, with a natural pt-BR neural voice (edge-tts). OBS puts the voice on stream, and the bot mutes its own mic listening while it talks.
- **👀 Vision on demand.** When you ask it something like "que boss é esse?", it takes one small OBS screenshot (640×360 JPEG) and sends it to the AI. Dark, loading or unchanged frames are skipped.
- **🔎 Game helper.** For exact facts (drops, builds, locations) it searches the web with Tavily and answers from the results instead of making things up.
- **🛠️ Stream assistant (streamer only, by voice or chat):**
  - change the stream title or game category
  - pin or unpin a message ("fixa que fui almoçar")
  - clear the chat
  - time out a viewer (only after you say "confirma")
  - turn profanity warnings on or off
- **🛡️ Safety.** Chat is treated as untrusted data (prompt-injection guard). Every reply is checked for length and stripped of links and blocklisted words, and the bot never swears.
- **💸 Budget-aware.** Built for free API tiers: rate and daily call caps, plus a usage meter (`logs/usage.json`).

## How it works

```text
 Mic ──► local VAD + faster-whisper ──┐
                                      │  (wake word "dtechbot")
 Twitch chat (EventSub) ──────────────┼──► Brain ──► LLM (Gemini / OpenRouter)
                                      │      │           │
 OBS screenshot (on demand) ──────────┘      │      optional Tavily search
                                             ▼
                          Safety filter ──► Rate guard ──► Twitch chat (Helix)
```

Everything runs in one `asyncio` event loop. Blocking work (screenshots, Whisper) runs in threads, and each long-running task is supervised so a failed API call or network hiccup never crashes the bot mid-stream. An interactive diagram is in [docs/architecture-flow.html](docs/architecture-flow.html).

## Tech stack

| Concern | Choice |
|---|---|
| Language | Python 3.11+ |
| Twitch | [TwitchIO](https://twitchio.dev) 3.3 (EventSub + Helix, Chat Bot badge) |
| AI | Gemini `gemini-3.5-flash-lite` through the OpenAI-compatible API, with OpenRouter as fallback |
| Vision | OBS WebSocket v5 (`obsws-python`) + Pillow/numpy change detection |
| Voice | `faster-whisper` (`base`, int8, CPU) + `sounddevice` |
| Web search | Tavily (1,000 free credits/month) |

## Getting started

### 1. Requirements

- Windows with Python 3.11+ (developed with [uv](https://github.com/astral-sh/uv) and Python 3.12)
- A **separate Twitch account** for the bot, with 2FA and a verified phone. It must follow the channel if the channel is in followers-only mode.
- A Gemini API key from [Google AI Studio](https://aistudio.google.com)
- Optional: OBS with the WebSocket server enabled (vision), a Tavily key (web search)

### 2. Install

```powershell
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
copy .env.example .env
```

### 3. Register a Twitch app

At [dev.twitch.tv/console/apps](https://dev.twitch.tv/console/apps), register an application:

- **OAuth Redirect URL:** `https://localhost:4343/oauth/callback`
- **Category:** Chat Bot
- **Client Type:** Confidential

Copy the Client ID and a new Client Secret into `.env`, then look up the numeric user IDs:

```powershell
.venv\Scripts\python.exe scripts\get_ids.py <bot_login> <your_channel>
```

Fill in the rest of `.env` (see [.env.example](.env.example) for every option).

### 4. Run and authorize

```powershell
.venv\Scripts\python.exe main.py
```

On first run the bot prints two local links:

1. **Bot link.** Open it in a private window logged in as the **bot account** and click Authorize.
2. **Owner link** (`channel:bot`). Open it in your normal browser logged in as **your channel** and click Authorize.

Your browser will warn about the self-signed localhost certificate. Click *Advanced → Continue to localhost*. Tokens are saved in `tokens.db`, so restarts don't ask again.

## Configuration highlights

All settings live in `.env`. Some useful ones:

| Variable | Default | What it does |
|---|---|---|
| `VOICE_ENABLED` | `true` | Mic wake word |
| `VOICE_MODEL` | `base` | Use `small` for better accuracy at more CPU cost |
| `VISION_ENABLED` | `true` | OBS screenshots (needs `OBS_PASSWORD`) |
| `BOT_UNPROMPTED` | `false` | Allow spontaneous comments every few minutes |
| `BOT_PROFANITY_WARN` | `false` | Warn viewers who swear (can also be toggled live by voice) |
| `BOT_REPLY_MODE` | `chat` | `chat`, `voice` (speak only) or `both` |
| `TTS_VOICE` | `pt-BR-AntonioNeural` | Or `pt-BR-FranciscaNeural` |
| `TAVILY_API_KEY` | empty | Enables web search for game questions |
| `LLM_MAX_CALLS_PER_DAY` | `800` | Daily AI call budget |

The persona (system prompt, style guide, jokes, blocklists and voice vocabulary) is in [src/persona/](src/persona/).

## Useful scripts

| Command | Purpose |
|---|---|
| `scripts\voice_test.py` | Test the mic and wake word (no Twitch, no AI) |
| `scripts\tts_test.py` | Say one line out loud with the bot's voice (`--devices` lists outputs) |
| `scripts\vision_test.py` | Take one OBS screenshot and ask the AI about it (saves `logs/vision_test.jpg`) |
| `scripts\usage.py` | AI calls/tokens today and this month, plus Tavily credits |
| `python -m pytest -q` | Run the test suite |

Run each script with `.venv\Scripts\python.exe`.

## Project layout

```text
main.py              entry point: wires components, supervises tasks
src/
  twitch_bot.py      chat read/send, auth, reconnects, Helix commands
  brain.py           prompt building, memory, whether and what to say
  assistant.py       streamer commands (title, game, pin, clear, timeout)
  audio.py           mic + VAD + local speech-to-text
  vision.py          OBS capture and change detection
  search.py          Tavily web search
  safety.py          input sanitizing and output filter
  rate_guard.py      send-rate limiting
  budget.py, usage.py  API call budget and metering
  llm/               provider adapters (OpenAI-compatible + fallback)
  persona/           system prompt, examples, jokes, blocklists
tests/               pytest suite (no real API calls)
```

## Privacy notes

- Mic audio is transcribed locally and never uploaded.
- Screenshots and chat go to the AI provider. Gemini's free tier may use that data to improve its products, so the bot only captures what OBS already shows your viewers.
- Secrets live only in `.env`, which is gitignored together with `tokens.db` and `certs/`.

## Status

The bot has been used live on real streams. Next on the roadmap: persona tuning, chat memory and summaries, and simple runtime controls. Design decisions and research notes are kept in [CLAUDE.md](CLAUDE.md).
