"""학회 웹페이지 텍스트에서 날짜를 뽑아내는 규칙 기반 추출기.

웹페이지마다 구조가 달라서 100% 맞지 않는다. 그래서 결과에는 항상 근거 문장(snippet)을
붙이고, 사람이 확인한 값(conferences.yaml)과 다르면 resolve 단계에서 '충돌'로 표시한다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from bs4 import BeautifulSoup

MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7,
    "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_M = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
      r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?")
_D = r"(\d{1,2})(?:st|nd|rd|th)?"
_DASH = r"\s*(?:-|–|—|to|through)\s*"
_Y = r"(20\d{2})"
_F = re.IGNORECASE

# 기간(학회 개최일) 패턴: 긴 것부터 시도
RANGE_PATTERNS = [
    # 30 May – 2 June 2027
    (re.compile(rf"\b{_D}\s+({_M}){_DASH}{_D}\s+({_M}),?\s+{_Y}", _F), "d1 m1 d2 m2 y"),
    # May 30 – June 2, 2027
    (re.compile(rf"\b({_M})\s+{_D}{_DASH}({_M})\s+{_D},?\s+{_Y}", _F), "m1 d1 m2 d2 y"),
    # 12–15 June 2027
    (re.compile(rf"\b{_D}{_DASH}{_D}\s+({_M}),?\s+{_Y}", _F), "d1 d2 m y"),
    # June 12–15, 2027
    (re.compile(rf"\b({_M})\s+{_D}{_DASH}{_D},?\s+{_Y}", _F), "m d1 d2 y"),
]
SINGLE_PATTERNS = [
    (re.compile(rf"\b{_D}\s+({_M}),?\s+{_Y}", _F), "d m y"),       # 15 January 2027
    (re.compile(rf"\b({_M})\s+{_D},?\s+{_Y}", _F), "m d y"),       # January 15, 2027
    (re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b"), "y m d"),       # 2027-01-15
]

ABSTRACT_KW = re.compile(
    r"abstract|call for (?:papers|submissions|proposals|posters)|submission|"
    r"\bposters?\b|\bpapers?\b|proposals?", _F)
DEADLINE_KW = re.compile(
    r"deadline|clos(?:es|ed|ing|e)\b|\bdue\b|submit by|last day|extended|until|no later than", _F)
OPEN_KW = re.compile(r"\bopen(?:s|ed|ing)?\b|launch|now accepting|begins?\b", _F)
# 초록 일정이 아닌 날짜를 걸러내기 위한 단어
EXCLUDE_KW = re.compile(
    r"registration|early[- ]?bird|notif|acceptance|accepted|decision|hotel|housing|"
    r"late[- ]breaking|scholarship|award|grant|camera[- ]ready|sponsor|exhibit|"
    r"visa|cancell?ation|refund|review(?:er)?s?\b|workshop|tutorial|panel|symposi|"
    r"doctoral|consortium|account|profile", _F)


@dataclass
class Mention:
    start: date
    end: date | None
    pos: int
    endpos: int


@dataclass
class Candidate:
    value: date
    snippet: str
    score: float
    end: date | None = None


def html_to_text(html: str) -> tuple[str, str]:
    """(본문 텍스트, 제목·헤더 텍스트)를 돌려준다. 취소선(연장 전 옛 마감일)은 버린다."""
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "template", "svg", "del", "s", "strike"]):
        tag.decompose()
    for tag in soup.find_all(style=re.compile(r"line-through", _F)):
        tag.decompose()
    head_bits = [t.get_text(" ", strip=True) for t in soup.find_all(["title", "h1"])]
    for meta in soup.find_all("meta", attrs={"name": "description"}):
        head_bits.append(meta.get("content", ""))
    for meta in soup.find_all("meta", attrs={"property": "og:description"}):
        head_bits.append(meta.get("content", ""))
    text = soup.get_text("\n")
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln), " | ".join(b for b in head_bits if b)


def _month(s: str) -> int:
    return MONTHS[s[:3].lower()]


def _mk(y, m, d) -> date | None:
    try:
        return date(int(y), int(m), int(d))
    except ValueError:
        return None


def find_mentions(text: str) -> list[Mention]:
    """텍스트 안의 모든 날짜/기간 언급. 기간으로 잡힌 부분은 단일 날짜로 다시 잡지 않는다."""
    out: list[Mention] = []
    taken: list[tuple[int, int]] = []

    def free(a, b):
        return all(b <= s or a >= e for s, e in taken)

    for rx, kind in RANGE_PATTERNS:
        for m in rx.finditer(text):
            if not free(m.start(), m.end()):
                continue
            g = m.groups()
            if kind == "d1 m1 d2 m2 y":
                s, e = _mk(g[4], _month(g[1]), g[0]), _mk(g[4], _month(g[3]), g[2])
            elif kind == "m1 d1 m2 d2 y":
                s, e = _mk(g[4], _month(g[0]), g[1]), _mk(g[4], _month(g[2]), g[3])
            elif kind == "d1 d2 m y":
                s, e = _mk(g[3], _month(g[2]), g[0]), _mk(g[3], _month(g[2]), g[1])
            else:
                s, e = _mk(g[3], _month(g[0]), g[1]), _mk(g[3], _month(g[0]), g[2])
            if s and e and s <= e:
                out.append(Mention(s, e, m.start(), m.end()))
                taken.append((m.start(), m.end()))
    for rx, kind in SINGLE_PATTERNS:
        for m in rx.finditer(text):
            if not free(m.start(), m.end()):
                continue
            g = m.groups()
            if kind == "d m y":
                d = _mk(g[2], _month(g[1]), g[0])
            elif kind == "m d y":
                d = _mk(g[2], _month(g[0]), g[1])
            else:
                d = _mk(g[0], g[1], g[2])
            if d:
                out.append(Mention(d, None, m.start(), m.end()))
                taken.append((m.start(), m.end()))
    out.sort(key=lambda x: x.pos)
    return out


def _classify(ctx: str, before: bool, strict: bool = True) -> tuple[str | None, float]:
    """날짜 앞(before=True) 또는 뒤 문맥으로 'deadline' / 'open' / None 을 판정한다."""
    if not ctx:
        return None, 0.0
    found = {}
    for label, rx in (("abstract", ABSTRACT_KW), ("deadline", DEADLINE_KW),
                      ("open", OPEN_KW), ("exclude", EXCLUDE_KW)):
        ms = list(rx.finditer(ctx))
        if ms:
            # 날짜까지의 거리(작을수록 가깝다)
            found[label] = len(ctx) - ms[-1].end() if before else ms[0].start()
    if "abstract" not in found:
        return None, 0.0
    # '등록 마감', 'late-breaking 초록 마감', '채택 통보' 같은 날짜는 버린다
    if strict and "exclude" in found and (found["exclude"] <= 60 or found["exclude"] <= found["abstract"]):
        return None, 0.0
    kinds = {k: v for k, v in found.items() if k in ("deadline", "open")}
    if not kinds:
        return None, 0.0
    kind = min(kinds, key=kinds.get)
    bonus = 0.3 if kind == "deadline" and re.search(r"extended", ctx, _F) else 0
    return kind, 1.0 + bonus


def extract(html: str, today: date) -> dict:
    """HTML 한 장에서 초록 오픈/마감, 학회 개최 기간 후보를 뽑는다."""
    text, head = html_to_text(html)
    mentions = find_mentions(text)
    lo, hi = today - timedelta(days=30), today + timedelta(days=800)
    deadlines: list[Candidate] = []
    opens: list[Candidate] = []
    ranges: dict[tuple[date, date], float] = {}
    snippets: dict[tuple[date, date], str] = {}
    head_ranges = {(m.start, m.end) for m in find_mentions(head) if m.end}

    singles = []
    for i, m in enumerate(mentions):
        prev_end = mentions[i - 1].endpos if i else 0
        next_start = mentions[i + 1].pos if i + 1 < len(mentions) else len(text)
        b0 = max(prev_end, m.pos - 140)
        a1 = min(next_start, m.endpos + 70)
        snippet = re.sub(r"\s+", " ", text[b0:a1]).strip()
        if m.end:  # 기간 → 학회 개최일 후보
            if m.start >= today and (m.end - m.start).days <= 7:
                key = (m.start, m.end)
                ranges[key] = ranges.get(key, 0) + 1 + (3 if key in head_ranges else 0)
                snippets.setdefault(key, snippet)
            continue
        if lo <= m.start <= hi:
            bctx, actx = text[b0:m.pos], text[m.endpos:a1]
            singles.append((m, snippet, _classify(bctx, True), _classify(actx, False),
                            _classify(bctx, True, False)[0], _classify(actx, False, False)[0]))

    # 페이지가 '설명 → 날짜' 순서인지 '날짜 → 설명' 순서(일정표)인지 먼저 정한다.
    # 한 페이지 안에서는 한 가지 순서만 쓰므로, 섞어서 읽으면 옆 칸의 설명을 잘못 붙이게 된다.
    # (순서 판정에는 제외어를 적용하지 않은 결과를 쓴다. 제외된 줄도 순서의 증거이기 때문)
    n_before = sum(1 for x in singles if x[4])
    n_after = sum(1 for x in singles if x[5])
    first = next((x for x in singles if x[4] or x[5]), None)
    date_first = n_after > n_before or (n_after == n_before and first and not first[4])
    for m, snippet, bf, af, _, _ in singles:
        kind, score = af if date_first else bf
        if kind == "deadline":
            deadlines.append(Candidate(m.start, snippet, score))
        elif kind == "open":
            opens.append(Candidate(m.start, snippet, score))

    for key in head_ranges:
        if key[0] >= today and (key[1] - key[0]).days <= 7 and key not in ranges:
            ranges[key] = 3
            snippets[key] = head[:200]

    result: dict = {"chars": len(text)}

    def best(cands: list[Candidate]) -> Candidate | None:
        if not cands:
            return None
        agg: dict[date, Candidate] = {}
        for c in cands:
            if c.value in agg:
                agg[c.value].score += c.score
            else:
                agg[c.value] = Candidate(c.value, c.snippet, c.score)
        # 점수가 같으면 더 이른 날짜(늦게 알리는 것보다 일찍 알리는 쪽이 안전)
        return sorted(agg.values(), key=lambda c: (-c.score, c.value))[0]

    d, o = best(deadlines), best(opens)
    if d:
        result["abstract_deadline"] = {"value": d.value.isoformat(), "snippet": d.snippet}
    if o and (not d or o.value < d.value):
        result["abstract_open"] = {"value": o.value.isoformat(), "snippet": o.snippet}
    if ranges:
        (s, e), _ = sorted(ranges.items(), key=lambda kv: (-kv[1], kv[0][0]))[0]
        result["start_date"] = {"value": s.isoformat(), "snippet": snippets[(s, e)]}
        result["end_date"] = {"value": e.isoformat(), "snippet": snippets[(s, e)]}
    return result
