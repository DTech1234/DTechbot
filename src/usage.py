"""Daily usage counters (LLM calls/tokens, web searches), kept in logs/usage.json.

Gemini's free-tier quotas can't be read through the API (only in AI Studio), so we count
ourselves. Tavily reports its own monthly usage (see scripts/usage.py).
"""
from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

USAGE_PATH = Path("logs") / "usage.json"
KEEP_DAYS = 62
WARN_SHARE = 0.8


class UsageMeter:
    def __init__(
        self,
        path: Path = USAGE_PATH,
        *,
        daily_call_limit: int | None = None,
        today: Callable[[], date] = date.today,
    ) -> None:
        self._path = path
        self._limit = daily_call_limit
        self._today = today
        self._lock = threading.Lock()
        self._data: dict[str, dict[str, int]] = self._load()
        self._warned_day = ""

    def _load(self) -> dict[str, dict[str, int]]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self) -> None:
        days = sorted(self._data)[-KEEP_DAYS:]
        self._data = {d: self._data[d] for d in days}
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, indent=1), encoding="utf-8")
            tmp.replace(self._path)
        except OSError as exc:
            log.debug("could not save usage: %s", exc)

    def _bump(self, **counts: int) -> dict[str, int]:
        day = self._today().isoformat()
        with self._lock:
            row = self._data.setdefault(day, {})
            for k, v in counts.items():
                row[k] = row.get(k, 0) + int(v or 0)
            self._save()
            return dict(row)

    def record_llm(self, prompt_tokens: int, completion_tokens: int, *, image: bool = False) -> None:
        row = self._bump(
            llm_calls=1, prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
            images=1 if image else 0,
        )
        day = self._today().isoformat()
        if self._limit and row["llm_calls"] >= WARN_SHARE * self._limit and self._warned_day != day:
            self._warned_day = day
            log.warning(
                "LLM usage today: %d of %d calls (bot's daily budget)", row["llm_calls"], self._limit
            )

    def record_search(self) -> None:
        self._bump(searches=1)

    def snapshot(self) -> dict[str, dict[str, int]]:
        with self._lock:
            return json.loads(json.dumps(self._data))


def usage_of(resp: Any) -> tuple[int, int]:
    """(prompt_tokens, completion_tokens) from an OpenAI-style response; 0s if missing."""
    u = getattr(resp, "usage", None)
    if u is None:
        return 0, 0
    return int(getattr(u, "prompt_tokens", 0) or 0), int(getattr(u, "completion_tokens", 0) or 0)
