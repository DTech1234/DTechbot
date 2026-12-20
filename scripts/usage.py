r"""Usage report: AI calls/tokens per day and Tavily searches this month.

Run:  .venv\Scripts\python.exe scripts\usage.py
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx2 as httpx  # noqa: E402  (installed with openai)

from src.config import load_settings  # noqa: E402
from src.usage import UsageMeter  # noqa: E402


def bar(used: float, limit: float) -> str:
    share = min(1.0, used / limit) if limit else 0.0
    return f"[{'#' * round(share * 20):<20}] {share:.0%}"


def main() -> None:
    s = load_settings()
    data = UsageMeter().snapshot()
    today = date.today().isoformat()
    month = today[:7]
    t = data.get(today, {})
    print("== Gemini (IA) ==")
    print(f"Hoje: {t.get('llm_calls', 0)} chamadas, {t.get('prompt_tokens', 0):,} tokens de entrada, "
          f"{t.get('completion_tokens', 0):,} de saída, {t.get('images', 0)} com imagem")
    print(f"  limite do próprio bot: {s.llm_max_calls_per_day}/dia  {bar(t.get('llm_calls', 0), s.llm_max_calls_per_day)}")
    m_calls = sum(v.get("llm_calls", 0) for d, v in data.items() if d.startswith(month))
    m_tok = sum(v.get("prompt_tokens", 0) + v.get("completion_tokens", 0) for d, v in data.items() if d.startswith(month))
    print(f"Este mês: {m_calls} chamadas, {m_tok:,} tokens")
    print("  Limites do plano grátis do Google: só aparecem no AI Studio")
    print("  (aistudio.google.com > Usage / Rate limits). Erros 429 no log = limite atingido.")
    print()
    print("== Tavily (pesquisa) ==")
    if not s.search_api_key:
        print("sem TAVILY_API_KEY")
        return
    try:
        r = httpx.get("https://api.tavily.com/usage",
                      headers={"Authorization": f"Bearer {s.search_api_key}"}, timeout=15)
        acc = r.json().get("account", {}) if r.status_code == 200 else {}
    except Exception as exc:
        print(f"não consegui consultar: {type(exc).__name__}")
        return
    used, limit = acc.get("plan_usage", 0), acc.get("plan_limit") or 1000
    print(f"Este mês: {used} de {limit} créditos  {bar(used, limit)}  (renova dia 1)")


if __name__ == "__main__":
    main()
