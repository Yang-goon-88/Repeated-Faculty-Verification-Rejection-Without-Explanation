"""(무료) Google Gemini API 무료 등급으로 페이지에서 일정을 추출한다.

Google AI Studio 에서 결제 수단 없이 키를 만들 수 있다. 무료 등급에는 분당·하루 호출 제한이
있으므로 페이지 전체가 아니라 날짜·초록 관련 문장 주변만 잘라 보내고, 호출 사이에 쉰다.
무료 등급으로 보낸 내용은 Google 제품 개선에 쓰일 수 있으나, 여기서 보내는 것은 공개된
학회 웹페이지 본문뿐이다.

llm.py(Claude)와 마찬가지로, 모델이 댄 근거 문장이 실제 페이지에 있을 때만 값을 받아들인다.
"""
from __future__ import annotations

import json
import os
import re
import time
from datetime import date

import requests

MODEL = os.environ.get("GEMINI_MODEL") or "gemini-flash-latest"
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
MAX_CHARS = 40_000  # 분당 토큰 제한을 넘지 않게
FIELDS = ("start_date", "end_date", "abstract_open", "abstract_deadline")
KEY = re.compile(r"abstract|submission|deadline|call for|important dates|key dates|20\d{2}", re.I)


def available() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY"))


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def excerpt(text: str, budget: int) -> str:
    """날짜·초록 관련 줄과 그 앞뒤 두 줄만 남긴다."""
    lines = text.split("\n")
    keep: set[int] = set()
    for i, ln in enumerate(lines):
        if KEY.search(ln):
            keep.update(range(max(0, i - 2), min(len(lines), i + 3)))
    out, size, last = [], 0, -1
    for i in sorted(keep):
        piece = ("…\n" if last >= 0 and i != last + 1 else "") + lines[i]
        if size + len(piece) > budget:
            break
        out.append(piece)
        size += len(piece) + 1
        last = i
    return "\n".join(out)


def extract(conf_name: str, pages: list[tuple[str, str]], today: date) -> dict:
    per_page = MAX_CHARS // max(1, len(pages))
    body = "".join(f'\n<page url="{u}">\n{excerpt(t, per_page)}\n</page>\n' for u, t in pages)
    prompt = (
        f"Today is {today.isoformat()}. Below are excerpts scraped from the official website of "
        f"the conference \"{conf_name}\". Extract the schedule of the NEXT edition (held after "
        "today). Return JSON with keys start_date, end_date, abstract_open, abstract_deadline. "
        "Each is an object {\"value\": \"YYYY-MM-DD\" or null, \"quote\": string or null}. "
        "abstract_deadline is the regular abstract (or paper/poster) submission deadline — the "
        "current one if it was extended; NOT late-breaking, workshop, registration, notification "
        "or account-creation dates. `quote` must be a short passage copied verbatim from the "
        "excerpts that states the date. If a date is not stated for the next edition, use null "
        "for both. Never guess, and never reuse dates of a past edition.\n" + body
    )
    for attempt in (1, 2):  # 서버 과부하(503)·시간 초과는 흔하므로 한 번만 다시 시도한다
        try:
            resp = requests.post(
                ENDPOINT.format(model=MODEL), timeout=120,
                headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"],
                         "Content-Type": "application/json"},
                json={"contents": [{"parts": [{"text": prompt}]}],
                      "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}})
        except requests.Timeout:
            if attempt == 2:
                raise
            resp = None
        time.sleep(7)  # 무료 등급의 분당 호출 제한을 넘지 않게
        if resp is not None and resp.status_code not in (500, 503):
            break
        time.sleep(20)
    if resp.status_code != 200:
        raise RuntimeError(f"Gemini HTTP {resp.status_code}: {resp.text[:200]}")
    try:
        content = resp.json()["candidates"][0]["content"]["parts"][0]["text"] or ""
    except (ValueError, KeyError, IndexError):
        raise RuntimeError(f"Gemini 응답 형식 오류 ({resp.headers.get('content-type')}): "
                           f"{resp.text[:200]!r}")
    m = re.search(r"\{.*\}", content, re.S)  # ```json 울타리 등 군더더기 제거
    if not m:
        raise RuntimeError(f"Gemini 가 JSON 을 주지 않음: {content[:200]!r}")
    data = json.loads(m.group(0))
    haystack = _norm(" ".join(t for _, t in pages))
    out: dict = {}
    for name in FIELDS:
        f = data.get(name) or {}
        value, quote = f.get("value"), f.get("quote")
        if not value or not quote:
            continue
        try:
            date.fromisoformat(value)
        except (ValueError, TypeError):
            continue
        if _norm(quote) not in haystack:
            print(f"    [ai] {name}={value}: 근거 문장이 페이지에 없어 버림")
            continue
        out[name] = {"value": value, "snippet": quote.strip()[:300]}
    return out
