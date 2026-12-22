"""Web search for game questions (Tavily: 1,000 free searches/month, no card).

Results are untrusted web text: the brain puts them in a <web> block as data only.
Never raises: returns None when search is off, fails or finds nothing.
"""
from __future__ import annotations

import logging
import re
from typing import Protocol

import aiohttp

log = logging.getLogger(__name__)

TAVILY_URL = "https://api.tavily.com/search"
MAX_RESULT_CHARS = 1_500
EXCLUDED_DOMAINS = ("maxroll.gg",)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


class Searcher(Protocol):
    async def search(self, query: str) -> str | None: ...


def _clean(text: str, limit: int) -> str:
    text = _CONTROL.sub(" ", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def format_results(data: dict) -> str | None:
    """Tavily JSON -> short plain-text digest for the prompt (no URLs)."""
    parts: list[str] = []
    answer = _clean(str(data.get("answer") or ""), 500)
    if answer:
        parts.append(f"Resumo: {answer}")
    for item in (data.get("results") or [])[:3]:
        if not isinstance(item, dict):
            continue
        title = _clean(str(item.get("title") or ""), 100)
        content = _clean(str(item.get("content") or ""), 350)
        if content:
            parts.append(f"- {title}: {content}" if title else f"- {content}")
    text = "\n".join(parts)[:MAX_RESULT_CHARS]
    return text or None


class TavilySearch:
    def __init__(self, api_key: str, *, timeout_s: float = 6.0, meter=None) -> None:
        self._key = api_key
        self._meter = meter
        self._timeout = aiohttp.ClientTimeout(total=timeout_s)

    async def search(self, query: str) -> str | None:
        body = {
            "query": query[:200],
            "search_depth": "basic",  # 1 credit
            "max_results": 3,
            "include_answer": True,
            # Maxroll forbids automated retrieval / RAG of its content (robots.txt, 2026-12-21).
            "exclude_domains": list(EXCLUDED_DOMAINS),
        }
        try:
            async with aiohttp.ClientSession(timeout=self._timeout) as session:
                async with session.post(
                    TAVILY_URL, json=body, headers={"Authorization": f"Bearer {self._key}"}
                ) as resp:
                    if resp.status != 200:
                        log.warning("web search failed: HTTP %s", resp.status)
                        return None
                    data = await resp.json()
            if self._meter is not None:
                self._meter.record_search()
        except Exception as exc:
            log.warning("web search failed: %s", type(exc).__name__)
            return None
        result = format_results(data if isinstance(data, dict) else {})
        log.info("web search %r -> %s", query[:80], "ok" if result else "nothing")
        return result
