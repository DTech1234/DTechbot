"""OpenAI-compatible chat adapter (Gemini compat endpoint, OpenRouter, ...)."""
from __future__ import annotations

import base64
import logging
from typing import Any

import openai

from src.usage import UsageMeter, usage_of

log = logging.getLogger(__name__)


def default_reasoning_effort(base_url: str, model: str) -> str | None:
    """Lowest thinking setting the Gemini compat endpoint documents for this model.

    Gemini 2.5: "none" disables thinking. Gemini 3.x/4: thinking cannot be turned
    off, "minimal" is the lowest level. Other providers: send nothing.
    """
    name = model.lower().removeprefix("models/")
    if "gemini" not in name or "googleapis.com" not in base_url.lower():
        return None
    return "none" if "2.5" in name else "minimal"


# Prompts carrying looked-up data are answered at a lower temperature: at 0.9 the model
# miscopied numbers (life 1918 -> "1980").
DATA_BLOCKS = ("<dados_poe2>", "<web>")
DATA_TEMPERATURE = 0.3


class OpenAICompatProvider:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout_s: float = 10.0,
        *,
        max_tokens: int = 80,
        temperature: float = 0.9,
        reasoning_effort: str | None = "auto",
        client: Any | None = None,
        meter: UsageMeter | None = None,
    ) -> None:
        self._model = model
        self.meter = meter
        self._max_tokens = max_tokens
        self._temperature = temperature
        self._effort: str | None = (
            default_reasoning_effort(base_url, model)
            if reasoning_effort == "auto"
            else reasoning_effort
        )
        self._client = client or openai.AsyncOpenAI(
            base_url=base_url, api_key=api_key, timeout=timeout_s, max_retries=0
        )

    def _messages(self, system: str, user: str, image_jpeg: bytes | None) -> list[dict]:
        if image_jpeg:
            b64 = base64.b64encode(image_jpeg).decode("ascii")
            content: Any = [
                {"type": "text", "text": user},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
            ]
        else:
            content = user
        return [{"role": "system", "content": system}, {"role": "user", "content": content}]

    async def _create(self, messages: list[dict], temperature: float) -> Any:
        kwargs: dict[str, Any] = dict(
            model=self._model,
            messages=messages,
            max_tokens=self._max_tokens,
            temperature=temperature,
        )
        if self._effort:
            kwargs["reasoning_effort"] = self._effort
        return await self._client.chat.completions.create(**kwargs)

    async def complete(
        self, system: str, user: str, image_jpeg: bytes | None = None
    ) -> str | None:
        messages = self._messages(system, user, image_jpeg)
        temperature = self._temperature
        if any(b in user for b in DATA_BLOCKS):
            temperature = min(temperature, DATA_TEMPERATURE)
        try:
            try:
                resp = await self._create(messages, temperature)
            except (openai.BadRequestError, openai.UnprocessableEntityError):
                if not self._effort:
                    raise
                log.warning("reasoning_effort=%r rejected; retrying without it", self._effort)
                self._effort = None
                resp = await self._create(messages, temperature)
            text = resp.choices[0].message.content
            if self.meter is not None:
                self.meter.record_llm(*usage_of(resp), image=bool(image_jpeg))
        except Exception as exc:
            # Never log the exception text: it can echo key fragments or the response body.
            log.warning(
                "LLM call failed (%s, status=%s)",
                type(exc).__name__,
                getattr(exc, "status_code", None),
            )
            return None
        text = (text or "").strip()
        if not text:
            log.debug("LLM returned empty content")
            return ""  # distinct from None (error): lets FallbackProvider hint at max_tokens
        return text
