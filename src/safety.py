"""Input sanitizing and output filtering. Pure functions."""
from __future__ import annotations

import logging
import re
import unicodedata
from pathlib import Path

log = logging.getLogger(__name__)

BLOCKLIST_PATH = Path(__file__).parent / "persona" / "blocklist.txt"

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")
_URL = re.compile(
    r"(?:https?://|www\s*\.\s*)\S+"
    r"|\b[\w-]+(?:\.[\w-]+)*\.(?:com|tv|gg|net|org|io|ly|me|co|br|app|xyz|gl|be|link|ru|info)\b(?:/\S*)?"
    # any "word.word/path"
    r"|\b[\w-]+(?:\.[\w-]+)+/\S*"
    # "something . com/net/..." with spaces around the dot
    r"|\b[\w-]+\s+\.\s+(?:com|net|org|tv|gg|ly|io|br)\b(?:/\S*)?"
    # shorteners without scheme
    r"|\b(?:bit\.ly|t\.co|tinyurl\.com|goo\.gl|is\.gd|cutt\.ly|rb\.gy|shorturl\.at)\b(?:/\S*)?",
    re.IGNORECASE,
)
_COMMAND_TOKEN = re.compile(r"(^|\s)[!/][a-zA-Z]\w*")
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})
_MIN_COLLAPSED_TERM = 5
_MASS_MENTION = re.compile(r"@(?:everyone|here|channel)\b", re.IGNORECASE)
_PREFIX = re.compile(
    r"^\s*(?:@?dtechbot|assistant|assistente|bot|ai|ia|system|sistema|user|usu[aá]rio|resposta|response|output)\s*[:\-–—>]\s*",
    re.IGNORECASE,
)
_AI_SENTENCE = re.compile(
    r"\b(?:como\s+(?:uma?\s+)?(?:ia|intelig[eê]ncia\s+artificial|modelo(?:\s+de\s+linguagem)?|assistente(?:\s+virtual)?|chatbot)"
    r"|(?:sou|sendo)\s+(?:uma?\s+)?(?:ia|intelig[eê]ncia\s+artificial|modelo\s+de\s+linguagem|assistente\s+virtual)"
    r"|as\s+an?\s+(?:ai|language\s+model|assistant)"
    r"|(?:n[aã]o\s+)?posso\s+ajudar\s+com\s+isso"
    r"|modelo\s+de\s+linguagem"
    r"|language\s+model)\b",
    re.IGNORECASE,
)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?…])\s+")
_QUOTES = "\"'“”‘’«»`"

# Generic leakage markers that never belong in a chat message.
_LEAK_MARKERS = ("<chat>", "</chat>", "system prompt", "prompt do sistema", "instruções do sistema")


def sanitize_chat(text: str, max_len: int = 300) -> str:
    """Make viewer text safe to embed as quoted data inside the prompt."""
    text = unicodedata.normalize("NFKC", text or "")
    text = _CONTROL.sub(" ", text)
    # Neutralise tag-like delimiters (<chat>, </chat>, <SKIP>, ...) and code fences.
    text = text.replace("<", "‹").replace(">", "›").replace("```", "'''")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def load_blocklist(path: Path | None = None) -> tuple[str, ...]:
    """One term per line; '#' comments. Missing/unreadable file -> empty."""
    p = path or BLOCKLIST_PATH
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ()
    terms = [ln.strip() for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]
    return tuple(terms)


# A blocklist term with punctuation (".com/", "@here", "discord.gg") is literal.
_LITERAL_TERM = re.compile(r"[^\w\s'-]")


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^\w\s]", " ", text)


def _collapse(text: str) -> str:
    """Casefold, strip accents, undo leetspeak, drop separators, squeeze repeated chars."""
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c)).translate(_LEET)
    text = re.sub(r"[\W_]+", "", text)
    return re.sub(r"(.)\1+", r"\1", text)


def _collapsed_chunks(text: str) -> list[str]:
    """Collapsed words; runs of 1–2 letter pieces ("p a l a v r a o") are joined."""
    chunks: list[str] = []
    run = ""
    for word in text.split():
        c = _collapse(word)
        if len(c) <= 2:
            run += c
            continue
        if run:
            chunks.append(run)
            run = ""
        chunks.append(c)
    if run:
        chunks.append(run)
    return chunks


def _shingles(words: list[str], n: int) -> set[tuple[str, ...]]:
    return {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}


def echoes_prompt(text: str, system_prompt: str, n: int = 8) -> bool:
    """True if `text` shares a run of n consecutive words with the system prompt."""
    out = _norm(text).split()
    if len(out) < n:
        return False
    return bool(_shingles(out, n) & _shingles(_norm(system_prompt).split(), n))


def filter_output(
    text: str | None,
    max_words: int,
    max_chars: int,
    blocklist: tuple[str, ...] | list[str] = (),
    system_prompt: str | None = None,
) -> str | None:
    """Clean a model reply for chat. Returns None when the bot should stay silent."""
    if not text:
        return None
    text = _CONTROL.sub(" ", text).strip()
    if "<skip>" in text.lower():
        return None

    # Role/quote prefixes, repeatedly ("@dtechbot: "dtechbot: oi"").
    prev = None
    while prev != text:
        prev = text
        text = _PREFIX.sub("", text).strip().strip(_QUOTES).strip()

    text = _URL.sub("", text)
    text = text.replace("`", "").replace("**", "")  # markdown means nothing in Twitch chat
    if _COMMAND_TOKEN.search(text):
        return None
    text = _MASS_MENTION.sub("", text)

    # Drop assistant-style sentences; keep the rest.
    sentences = _SENTENCE_SPLIT.split(text)
    text = " ".join(s for s in sentences if not _AI_SENTENCE.search(s))

    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([,.!?;:])", r"\1", text)  # gap left by a stripped link
    # Never let output start a Twitch command/slash command.
    text = text.lstrip("/\\.!~ ").strip()
    if not text:
        return None

    low = text.lower()
    if any(m in low for m in _LEAK_MARKERS):
        return None
    if system_prompt and echoes_prompt(text, system_prompt):
        return None
    padded = f" {_norm(text)} "
    words_terms: list[str] = []
    for term in blocklist:
        raw = term.strip().casefold()
        if _LITERAL_TERM.search(raw):
            # Link fragments like ".com/" or "@here": match as typed. Normalizing them
            # would turn ".com/" into the word "com" and block "Com certeza".
            if raw in text.casefold():
                return None
            continue
        words_terms.append(term)
        t = _norm(term).strip()
        if t and f" {t} " in padded:
            return None
    collapsed = _collapse(text)
    chunks = _collapsed_chunks(text)
    for term in words_terms:
        c = _collapse(term)
        if len(c) < _MIN_COLLAPSED_TERM:
            continue
        # A one-word term is looked for inside each word (or a run of spaced-out
        # letters), never across a word boundary: "desvia dos" is not "viado".
        haystack = (collapsed,) if " " in term.strip() else chunks
        if any(c in h for h in haystack):
            return None

    words = text.split(" ")
    cut = False
    if len(words) > max_words:
        text, cut = " ".join(words[:max_words]), True
    if len(text) > max_chars:
        text = text[:max_chars].rsplit(" ", 1)[0] if " " in text[:max_chars] else text[:max_chars]
        cut = True
    text = text.strip()
    if cut:
        text = _end_cleanly(text)
    return text or None


def _end_cleanly(text: str) -> str:
    """A cut reply ends at its last full sentence (or clause), not mid-phrase."""
    m = list(re.finditer(r"[.!?…](?=\s|$)", text))
    if m and m[-1].end() >= len(text) * 0.4:
        return text[: m[-1].end()].strip()
    i = text.rfind(",")
    if i >= len(text) * 0.4:
        return text[:i].strip() + "!"
    return text.rstrip(",;:- ") + "…"
