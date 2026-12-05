"""캘린더 구독용 .ics 생성.

구글 캘린더는 '구독한' 캘린더의 알림(VALARM)을 무시한다. 그래서 알람 6종을 각각 별도의
종일 일정으로 만든다. 알림이 울리지 않아도 그날 캘린더에 일정이 보이고, 애플 캘린더처럼
VALARM 을 지키는 앱에서는 당일 오전 9시에 알림도 울린다.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

STATUS_KO = {"confirmed": "확정", "provisional": "검색 확인·원문 재확인 필요", "auto": "자동추출·미확인", "conflict": "충돌·확인 필요",
             "estimated": "예상(지난 회차 기준)", "unknown": "미발표"}


def _esc(s: str) -> str:
    return (s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r", "").replace("\n", "\\n"))


def _fold(line: str) -> str:
    """RFC 5545: 한 줄은 75옥텟 이하. UTF-8 글자가 잘리지 않게 접는다."""
    out, cur, size = [], "", 0
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > 73:
            out.append(cur)
            cur, size = " ", 1
        cur += ch
        size += n
    out.append(cur)
    return "\r\n".join(out)


def _event(uid: str, day: date, end: date | None, summary: str, desc: str, url: str | None,
           stamp: str, alarm: bool) -> list[str]:
    last = (end or day) + timedelta(days=1)
    lines = ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{stamp}",
             f"DTSTART;VALUE=DATE:{day:%Y%m%d}", f"DTEND;VALUE=DATE:{last:%Y%m%d}",
             f"SUMMARY:{_esc(summary)}", f"DESCRIPTION:{_esc(desc)}", "TRANSP:TRANSPARENT"]
    if url:
        lines.append(f"URL:{url}")
    if alarm:
        lines += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_esc(summary)}",
                  "TRIGGER:PT9H", "END:VALARM"]
    lines.append("END:VEVENT")
    return lines


def build(resolved: list[dict], today: date | None = None, site_url: str = "") -> str:
    today = today or date.today()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//conference-schedule-tracker//KO",
             "CALSCALE:GREGORIAN", "METHOD:PUBLISH", "X-WR-CALNAME:국외 학술대회 초록 일정",
             "X-WR-CALDESC:초록 접수 시작·마감 알람과 학술대회 개최일", "X-WR-TIMEZONE:Asia/Seoul",
             "REFRESH-INTERVAL;VALUE=DURATION:PT12H", "X-PUBLISHED-TTL:PT12H"]
    cutoff = today - timedelta(days=30)
    horizon = today + timedelta(days=365)  # 캘린더도 오늘부터 1년 치만 싣는다(2주마다 다시 만들어 굴러간다)
    for r in resolved:
        short = r["acronym"] or r["name"]
        cred = r["credibility"]
        about = f"정식 명칭: {r['full_name']}\n"
        if r.get("target"):
            about += f"주 타겟: {r['target']}\n"
        if r.get("focus"):
            about += f"성격: {r['focus']}\n"
        tail = (f"{about}신뢰성: {cred['grade']} ({cred['label']}, {cred['score']}점)\n"
                f"초록 안내: {r['abstract_url'] or r['homepage'] or '-'}")
        if site_url:
            tail += f"\n전체 목록: {site_url}"
        d = r["dates"]
        year = (d["start_date"]["value"] or today).year
        for a in r["alerts"]:
            if not (cutoff <= a["date"] <= horizon):
                continue
            # 제목은 '학회명 [일정]' 순서. 확정이 아닌 날짜와 다음 회차는 뒤에 괄호로 덧붙인다.
            tags = [t for t in ({"estimated": "예상", "conflict": "확인 필요", "auto": "미확인"}.get(a["status"]),
                                "다음 회차" if a["next_cycle"] else None) if t]
            summary = f"{short} [{a['label']}]" + (f" ({'·'.join(tags)})" if tags else "")
            desc = (f"{a['label']} — 기준일 {a['target']:%Y-%m-%d} "
                    f"({STATUS_KO[a['status']]})\n{tail}")
            if a["status"] == "estimated":
                desc += "\n※ 공식 발표 전입니다. 지난 회차 일정으로 추정한 날짜라 실제와 다를 수 있습니다."
            if a["status"] == "conflict":
                desc += "\n※ 확인된 값과 크롤링 값이 달라 더 이른 날짜로 표시했습니다. 공식 사이트를 확인하세요."
            lines += _event(f"{r['id']}-{a['target'].year}-{a['code']}@conference-schedule-tracker", a["date"],
                            None, summary, desc, r["abstract_url"] or r["homepage"], stamp, True)
        s, e = d["start_date"]["value"], d["end_date"]["value"]
        if s and (e or s) >= cutoff and s <= horizon:
            place = ", ".join(x for x in (r["city"], r["country"]) if x)
            lines += _event(f"{r['id']}-{year}-conf@conference-schedule-tracker", s, e,
                            f"{short} [학회 개최]" + (f" · {place}" if place else ""),
                            tail, r["homepage"], stamp, False)
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(l) for l in lines) + "\r\n"
