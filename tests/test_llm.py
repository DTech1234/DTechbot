import base64
from types import SimpleNamespace

import httpx2 as httpx
import openai

from src.llm.fallback import FallbackProvider
from src.llm.openai_compat import OpenAICompatProvider, default_reasoning_effort
from tests.conftest import FakeProvider


def _resp(text):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])


def _bad_request():
    req = httpx.Request("POST", "http://x")
    return openai.BadRequestError("bad", response=httpx.Response(400, request=req), body=None)


class FakeClient:
    def __init__(self, outcomes):
        self.outcomes, self.calls = list(outcomes), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kw):
        self.calls.append(kw)
        o = self.outcomes.pop(0)
        if isinstance(o, Exception):
            raise o
        return o


GEM = "https://generativelanguage.googleapis.com/v1beta/openai/"


def test_default_effort():
    assert default_reasoning_effort(GEM, "gemini-3.5-flash-lite") == "minimal"
    assert default_reasoning_effort(GEM, "gemini-2.5-flash") == "none"
    assert default_reasoning_effort("https://openrouter.ai/api/v1", "google/gemma") is None


async def test_image_part_and_params():
    c = FakeClient([_resp(" oi ")])
    p = OpenAICompatProvider(GEM, "k", "gemini-3.5-flash-lite", client=c)
    assert await p.complete("sys", "usr", b"JPEG") == "oi"
    kw = c.calls[0]
    assert kw["max_tokens"] == 80 and kw["reasoning_effort"] == "minimal"
    part = kw["messages"][1]["content"][1]
    assert part["image_url"]["url"] == "data:image/jpeg;base64," + base64.b64encode(b"JPEG").decode()


async def test_reasoning_rejected_degrades_and_remembers():
    c = FakeClient([_bad_request(), _resp("ok"), _resp("ok2")])
    p = OpenAICompatProvider(GEM, "k", "gemini-3.5-flash-lite", client=c)
    assert await p.complete("s", "u") == "ok"
    assert "reasoning_effort" in c.calls[0] and "reasoning_effort" not in c.calls[1]
    assert await p.complete("s", "u") == "ok2"
    assert "reasoning_effort" not in c.calls[2]


async def test_errors_and_empty_return_none():
    p = OpenAICompatProvider("http://x", "k", "m", client=FakeClient([RuntimeError("boom")]))
    assert await p.complete("s", "u") is None
    p = OpenAICompatProvider("http://x", "k", "m", client=FakeClient([_resp(None)]))
    assert await p.complete("s", "u") == ""  # empty content, distinct from None (error)


async def test_error_log_has_no_exception_text(caplog):
    c = FakeClient([RuntimeError("secret-key-AIza123")])
    p = OpenAICompatProvider("http://x", "k", "m", client=c)
    with caplog.at_level("DEBUG"):
        assert await p.complete("s", "u") is None
    assert "RuntimeError" in caplog.text and "AIza123" not in caplog.text


def test_client_has_no_sdk_retries():
    p = OpenAICompatProvider("http://x", "k", "m")
    assert p._client.max_retries == 0


async def test_fallback_budget_check_gates_fallback():
    allow = {"v": False}
    fb = FallbackProvider(FakeProvider(None), FakeProvider("b"), budget_check=lambda: allow["v"])
    assert await fb.complete("s", "u") is None
    allow["v"] = True
    assert await fb.complete("s", "u") == "b"
    # primary success never consults the budget
    fb2 = FallbackProvider(FakeProvider("a"), FakeProvider("b"), budget_check=lambda: 1 / 0)
    assert await fb2.complete("s", "u") == "a"


async def test_empty_primary_logs_info_once_and_uses_budgeted_fallback(caplog):
    t = {"now": 0.0}
    fb = FallbackProvider(FakeProvider(""), FakeProvider("b"), budget_check=lambda: True,
                          clock=lambda: t["now"])
    with caplog.at_level("INFO"):
        assert await fb.complete("s", "u") == "b"
        assert await fb.complete("s", "u") == "b"
        assert caplog.text.count("consider raising") == 1
        t["now"] = 601.0
        await fb.complete("s", "u")
        assert caplog.text.count("consider raising") == 2
    nf = FallbackProvider(FakeProvider(""), FakeProvider("b"), budget_check=lambda: False)
    assert await nf.complete("s", "u") is None


async def test_fallback_provider():
    assert await FallbackProvider(FakeProvider("a"), FakeProvider("b")).complete("s", "u") == "a"
    assert await FallbackProvider(FakeProvider(None), FakeProvider("b")).complete("s", "u") == "b"
    assert await FallbackProvider(FakeProvider(None), None).complete("s", "u") is None
