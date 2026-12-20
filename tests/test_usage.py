from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from src.usage import UsageMeter, usage_of


def test_meter_counts_per_day_and_persists(tmp_path, caplog) -> None:
    path = tmp_path / "usage.json"
    day = [date(2026, 12, 12)]
    m = UsageMeter(path, daily_call_limit=5, today=lambda: day[0])
    for _ in range(4):
        m.record_llm(1000, 20, image=True)
    m.record_search()
    snap = UsageMeter(path).snapshot()["2026-12-12"]
    assert snap == {"llm_calls": 4, "prompt_tokens": 4000, "completion_tokens": 80, "images": 4, "searches": 1}
    assert "4 of 5 calls" in caplog.text  # warns at 80% of the bot's daily budget
    day[0] = date(2026, 12, 13)
    m.record_llm(10, 1)
    assert m.snapshot()["2026-12-13"]["llm_calls"] == 1


def test_usage_of() -> None:
    resp = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=12, completion_tokens=3))
    assert usage_of(resp) == (12, 3)
    assert usage_of(SimpleNamespace()) == (0, 0)
