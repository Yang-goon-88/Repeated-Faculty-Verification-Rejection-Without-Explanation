"""(선택) Claude API로 페이지에서 일정을 추출한다.

ANTHROPIC_API_KEY 가 있을 때만 동작한다. 규칙 기반 추출보다 정확하지만, 모델이 지어낸 값을
막기 위해 '근거 문장이 실제 페이지에 있는지'를 코드로 다시 확인하고, 없으면 버린다.
"""
from __future__ import annotations

import os
import re
from datetime import date
from typing import Optional

MODEL = os.environ.get("TRACKER_MODEL", "claude-opus-5-5")
MAX_CHARS = 60_000


def available() -> bool:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return False
    try:
        import anthropic  # noqa: F401
        import pydantic  # noqa: F401
    except ImportError:
        return False
    return True


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def extract(conf_name: str, pages: list[tuple[str, str]], today: date) -> dict:
    """pages: [(url, text)]. extract.extract 와 같은 모양의 dict 를 돌려준다."""
    import anthropic
    from pydantic import BaseModel

    class Field(BaseModel):
        value: Optional[str]  # YYYY-MM-DD
        quote: Optional[str]  # 페이지에서 그대로 옮긴 근거 문장

    class Schedule(BaseModel):
        start_date: Field
        end_date: Field
        abstract_open: Field
        abstract_deadline: Field
        city: Optional[str]
        country: Optional[str]

    body = ""
    for url, text in pages:
        if len(text) > MAX_CHARS:
            print(f"    [llm] {url}: {len(text)}자 중 앞 {MAX_CHARS}자만 사용")
            text = text[:MAX_CHARS]
        body += f"\n<page url=\"{url}\">\n{text}\n</page>\n"

    prompt = (
        f"Today is {today.isoformat()}. Below is text scraped from the official website of the "
        f"conference \"{conf_name}\". Extract the schedule of the NEXT edition (the one held after "
        "today): conference start/end date, the date abstract submission opens, and the regular "
        "abstract submission deadline (the current one, if it was extended; not late-breaking, "
        "not registration, not notification). Dates as YYYY-MM-DD. For each date give `quote`: a "
        "short passage copied verbatim from the page that states it. If the page does not state "
        "a date for the next edition, use null for both value and quote — never infer or guess, "
        "and never reuse dates of a past edition.\n" + body
    )
    client = anthropic.Anthropic()
    resp = client.messages.parse(
        model=MODEL,
        max_tokens=4000,
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": prompt}],
        output_format=Schedule,
    )
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        return {}
    parsed = resp.parsed_output
    haystack = _norm(" ".join(t for _, t in pages))
    out: dict = {}
    for name in ("start_date", "end_date", "abstract_open", "abstract_deadline"):
        f = getattr(parsed, name)
        if not f.value or not f.quote:
            continue
        try:
            date.fromisoformat(f.value)
        except ValueError:
            continue
        if _norm(f.quote) not in haystack:
            print(f"    [llm] {name}={f.value}: 근거 문장이 페이지에 없어 버림")
            continue
        out[name] = {"value": f.value, "snippet": f.quote.strip()[:300]}
    if parsed.city:
        out["city"] = {"value": parsed.city, "snippet": ""}
    if parsed.country:
        out["country"] = {"value": parsed.country, "snippet": ""}
    return out
