"""사람이 확인한 값(conferences.yaml)과 크롤링 값(state.json)을 합쳐 최종 일정을 정한다.

원칙
- 둘이 같거나 크롤링 값이 없으면: 확인값 사용 → '확정'
  (단, needs_review 항목은 크롤링 값과 일치하기 전까지 '검색 확인')
- 확인값이 없고 크롤링 값만 있으면: 크롤링 값 사용 → '자동추출'(사람 확인 전)
- 둘이 다르면: 초록 일정은 더 이른 날짜를, 개최일은 확인값을 사용 → '충돌'. 마감일을 늦게 잘못 아는 것이 가장 위험하므로
  항상 이른 쪽으로 알람을 건다.
- 둘 다 없으면: 지난 회차 일정에 주기를 더해 추정 → '예상'. 그것도 없으면 '미발표'.
"""
from __future__ import annotations

from datetime import date, timedelta

from dateutil.relativedelta import relativedelta

from . import credibility

DATE_FIELDS = ("start_date", "end_date", "abstract_open", "abstract_deadline")
ALERTS = [  # (기준 필드, 코드, 표시, 며칠/몇 달 전)
    ("abstract_open", "open-1m", "초록 접수 시작 1달 전", relativedelta(months=1)),
    ("abstract_open", "open-1w", "초록 접수 시작 1주 전", relativedelta(days=7)),
    ("abstract_open", "open-0", "초록 접수 시작일", relativedelta()),
    ("abstract_deadline", "due-1w", "초록 마감 1주 전", relativedelta(days=7)),
    ("abstract_deadline", "due-1d", "초록 마감 하루 전", relativedelta(days=1)),
    ("abstract_deadline", "due-0", "초록 마감일", relativedelta()),
]


def _d(v) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v))
    except ValueError:
        return None


def resolve_one(conf: dict, st: dict, today: date) -> dict:
    found = st.get("found") or {}
    curated = {f: _d(conf.get(f)) for f in DATE_FIELDS}
    prev_open, prev_due = _d(conf.get("prev_abstract_open")), _d(conf.get("prev_abstract_deadline"))
    city, country, edition = conf.get("city"), conf.get("country"), conf.get("edition")
    rolled = False
    last = curated["end_date"] or curated["start_date"]
    if last and last < today:
        # 목록에 적힌 회차가 이미 끝났다 → 그 일정을 '지난 회차'로 넘기고 다음 회차를 기다린다
        rolled = True
        prev_open = curated["abstract_open"] or prev_open
        prev_due = curated["abstract_deadline"] or prev_due
        curated = dict.fromkeys(DATE_FIELDS)
        city = country = edition = None

    dates: dict = {}
    for f in DATE_FIELDS:
        cur = curated[f]
        cr = _d((found.get(f) or {}).get("value"))
        info = found.get(f) or {}
        if cur and (not cr or cr == cur):
            # needs_review 항목은 크롤링 값과 일치해야 '확정'으로 올린다
            ok = bool(cr) or not conf.get("needs_review")
            dates[f] = {"value": cur, "status": "confirmed" if ok else "provisional"}
        elif cr and not cur:
            dates[f] = {"value": cr, "status": "auto", "snippet": info.get("snippet"),
                        "url": info.get("url"), "method": info.get("method")}
        elif cur and cr:
            # 초록 일정은 이른 쪽으로(늦게 아는 것이 위험), 개최일은 사람이 확인한 값을 유지
            pick = min(cur, cr) if f.startswith("abstract") else cur
            dates[f] = {"value": pick, "status": "conflict", "curated": cur, "crawled": cr,
                        "snippet": info.get("snippet"), "url": info.get("url"),
                        "method": info.get("method")}
        else:
            dates[f] = {"value": None, "status": "unknown"}

    # 일정이 없거나 이미 마감됐으면, 알고 있는 가장 최근 접수 일정에 개최 주기를 더해 추정한다
    period = {"annual": 1, "biennial": 2}.get(conf.get("frequency"))
    start = dates["start_date"]["value"]
    due, opn = dates["abstract_deadline"]["value"], dates["abstract_open"]["value"]
    closed = bool(due and due < today)
    window = (due - opn) if (due and opn) else (prev_due - prev_open) if (prev_due and prev_open) else None
    next_call = None

    def shift(d):
        n = period
        while d + relativedelta(years=n) < today:
            n += period
        return d + relativedelta(years=n)

    if closed and period:
        nd = shift(due)
        no = shift(opn) if opn else (nd - window if window else None)
        if no and no >= nd:
            no = nd - window if window else None
        next_call = {"abstract_deadline": {"value": nd, "status": "estimated", "basis": due},
                     "abstract_open": {"value": no, "status": "estimated" if no else "unknown",
                                       "basis": opn}}
    elif not closed and period:
        est_due = None
        if not due and prev_due:
            est_due = shift(prev_due)
            if (start and est_due >= start) or (opn and est_due <= opn):
                est_due = None
            else:
                dates["abstract_deadline"] = {"value": est_due, "status": "estimated", "basis": prev_due}
        ref_due = due or est_due
        if not opn:
            est = (ref_due - window) if (ref_due and window) else shift(prev_open) if prev_open else None
            if est and not (ref_due and est >= ref_due) and not (start and est >= start):
                dates["abstract_open"] = {"value": est, "status": "estimated",
                                          "basis": prev_open or opn}

    alerts = []
    for src in (dates, next_call or {}):
        for field, code, label, delta in ALERTS:
            base = src.get(field) or {}
            if base.get("value"):
                alerts.append({"date": base["value"] - delta, "code": code, "label": label,
                               "target": base["value"], "status": base["status"],
                               "next_cycle": src is next_call})
    alerts.sort(key=lambda a: a["date"])

    pages = st.get("pages") or []
    out = {
        "id": conf["id"], "name": conf["name"], "acronym": conf.get("acronym"),
        "full_name": conf.get("full_name") or conf["name"], "target": conf.get("target"),
        "focus": conf.get("focus"),
        "fields": conf.get("fields") or [], "organizer": conf.get("organizer"),
        "homepage": conf.get("homepage"), "abstract_url": conf.get("abstract_url"),
        "edition": edition, "city": city, "country": country,
        "format": None if rolled else conf.get("format"),
        "frequency": conf.get("frequency"), "notes": conf.get("notes"),
        "sources": conf.get("sources") or [], "verified_on": _d(conf.get("verified_on")),
        "rolled_over": rolled, "needs_review": bool(conf.get("needs_review")),
        "dates": dates, "call_closed": closed, "next_call": next_call, "alerts": alerts,
        "credibility": credibility.assess(conf, today),
        "crawl": {"checked_at": st.get("checked_at"), "last_ok": st.get("last_ok"),
                  "errors": [f"{p['url']}: {p['error']}" for p in pages if p.get("error")],
                  "pages": len(pages)},
    }
    if not city and (found.get("city") or {}).get("value") and not rolled:
        out["city"] = found["city"]["value"]
        out["country"] = (found.get("country") or {}).get("value")
    return out


def resolve_all(confs: list[dict], state: dict, today: date | None = None) -> list[dict]:
    today = today or date.today()
    res = [resolve_one(c, (state.get("conferences") or {}).get(c["id"], {}), today) for c in confs]

    def key(r):
        nxt = [a["date"] for a in r["alerts"] if a["date"] >= today]
        return (min(nxt) if nxt else date.max, r["name"])
    return sorted(res, key=key)
