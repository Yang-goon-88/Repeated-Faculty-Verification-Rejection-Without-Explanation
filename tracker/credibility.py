"""학술대회 신뢰성 평가.

간호학·의학 분야에는 CS 의 CORE 랭킹 같은 공인 학회 등급이 없다. 그래서 Think.Check.Attend
(thinkcheckattend.org) 점검 항목을 바탕으로 한 자체 기준표로 점수를 매기고, 항목별 근거를
그대로 보여준다. 점수는 '약탈적 학회가 아닐 가능성'의 지표이지 학문적 위상의 순위가 아니다.

확인하지 못한 항목은 감점하지 않고 '확인된 항목' 안에서만 점수를 낸다. 정보를 못 찾은 것과
신뢰도가 낮은 것은 다르기 때문이다. 대신 확인된 항목이 4개 미만이면 A 등급을 주지 않는다.
"""
from __future__ import annotations

from datetime import date

# 약탈적(가짜) 학술대회로 널리 지목된 주최사. 이름이나 도메인에 걸리면 등급과 무관하게 '위험'.
PREDATORY = [
    "omics", "conference series", "conferenceseries", "waset", "pulsus", "allied academies",
    "alliedacademies", "magnus group", "magnusconferences", "scientific federation",
    "scientificfederation", "meetings international", "euroscicon", "longdom", "iferp",
    "world academy of science, engineering and technology", "bioleagues", "scitechnol",
    "ome conferences", "inovine", "hilaris", "lexis", "me conferences", "peers alley",
]

ORG_TYPES = {
    "international_federation": ("국제 연맹·국제기구 산하", 35),
    "professional_society": ("전문 학술단체·전문직 협회", 35),
    "university": ("대학·연구기관", 25),
    "academic_publisher": ("학술 출판사(색인 학술지 연계)", 25),
    "commercial": ("영리 기획사", 5),
    "unknown": ("주최 단체 미확인", 0),
}

GRADES = [(85, "A", "매우 높음"), (70, "B", "높음"), (50, "C", "보통"), (0, "D", "확인 필요")]


def assess(conf: dict, today: date | None = None) -> dict:
    today = today or date.today()
    c = conf.get("credibility") or {}
    hay = " ".join(str(conf.get(k, "")) for k in ("name", "organizer", "homepage", "abstract_url")).lower()
    hit = next((p for p in PREDATORY if p in hay), None)
    if hit:
        return {"score": 0, "grade": "위험", "label": "약탈적 학회 의심", "known": 1, "total": 1,
                "items": [{"name": "약탈적 주최사 목록", "points": 0, "max": 0, "ok": False, "known": True,
                           "evidence": f"주최·주소에 '{hit}' 포함. 초록을 내지 않는 것을 권합니다."}]}
    items = []

    def add(name, points, mx, known, evidence):
        items.append({"name": name, "points": points if known else 0, "max": mx,
                      "known": known, "ok": known and points >= mx * 0.6, "evidence": evidence})

    otype = c.get("organizer_type", "unknown")
    label, pts = ORG_TYPES.get(otype, ORG_TYPES["unknown"])
    ev = f"{conf.get('organizer') or '미확인'} ({label})"
    if c.get("organizer_notes"):
        ev += f" — {c['organizer_notes']}"
    add("주최 단체", pts, 35, otype != "unknown", ev)

    years = today.year - int(c["first_held_year"]) if c.get("first_held_year") else None
    editions = c.get("edition_count")
    if (years is not None and years >= 20) or (editions and editions >= 15):
        pts = 20
    elif (years is not None and years >= 8) or (editions and editions >= 5):
        pts = 14
    elif (years is not None and years >= 3) or (editions and editions >= 2):
        pts = 8
    else:
        pts = 0
    bits = []
    if c.get("first_held_year"):
        bits.append(f"{c['first_held_year']}년 첫 개최")
    if editions:
        bits.append(f"{editions}회째")
    add("개최 이력", pts, 20, bool(bits), ", ".join(bits) or "확인하지 못함")

    pr = c.get("abstracts_peer_reviewed")
    add("초록 동료심사", 20 if pr else 0, 20, pr is not None,
        c.get("peer_review_note") or ("심사 절차 명시됨" if pr else
                                      "심사 없음" if pr is False else "확인하지 못함"))

    pub = c.get("abstracts_published_in")
    add("초록집 출판", 15 if pub else 0, 15, pub is not None, pub or "확인하지 못함")

    src = conf.get("sources") or []
    add("공식 출처", 10, 10, bool(src),
        f"공식 페이지 {len(src)}건 기준" if src else "공식 페이지를 확인하지 못함")

    known = [i for i in items if i["known"]]
    known_max = sum(i["max"] for i in known)
    score = round(100 * sum(i["points"] for i in known) / known_max) if known_max else 0
    grade, label = next((g, l) for th, g, l in GRADES if score >= th)
    # 확인된 항목이 적으면 점수가 높아도 A 를 주지 않는다
    if len(known) < 4 and grade == "A":
        grade, label = "B", "높음"
    return {"score": score, "grade": grade, "label": label, "known": len(known),
            "total": len(items), "items": items}
