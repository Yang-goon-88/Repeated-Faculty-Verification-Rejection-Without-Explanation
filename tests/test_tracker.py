from datetime import date

from tracker import credibility, extract, ics, resolve

TODAY = date(2026, 12, 5)


def ex(html):
    return extract.extract(f"<html><body>{html}</body></html>", TODAY)


def test_deadline_and_open_keywords_before_date():
    r = ex("<p>Abstract submission opens: 1 February 2027</p>"
           "<p>Abstract submission deadline: March 15, 2027</p>"
           "<p>Early bird registration deadline: 1 May 2027</p>"
           "<p>Notification of acceptance: 20 April 2027</p>")
    assert r["abstract_open"]["value"] == "2027-02-01"
    assert r["abstract_deadline"]["value"] == "2027-03-15"


def test_table_layout_date_first():
    r = ex("<table><tr><td>15 January 2027</td><td>Abstract submission closes</td></tr>"
           "<tr><td>1 March 2027</td><td>Registration opens</td></tr></table>")
    assert r["abstract_deadline"]["value"] == "2027-01-15"
    assert "abstract_open" not in r


def test_struck_through_old_deadline_is_ignored():
    r = ex("<p>Abstract deadline: <s>10 January 2027</s> extended to 24 January 2027</p>")
    assert r["abstract_deadline"]["value"] == "2027-01-24"


def test_late_breaking_and_registration_not_taken_as_deadline():
    r = ex("<p>Late-breaking abstract deadline: 1 June 2027</p>"
           "<p>Registration closes 10 June 2027</p>")
    assert "abstract_deadline" not in r


def test_conference_range_formats():
    for text, s, e in [("12–15 June 2027", "2027-06-12", "2027-06-15"),
                       ("June 12-15, 2027", "2027-06-12", "2027-06-15"),
                       ("30 May – 2 June 2027", "2027-05-30", "2027-06-02"),
                       ("April 30 - May 3, 2027", "2027-04-30", "2027-05-03")]:
        r = extract.extract(f"<html><head><title>Congress {text}</title></head>"
                            f"<body><h1>Welcome</h1><p>Join us {text} in Berlin.</p></body></html>", TODAY)
        assert (r["start_date"]["value"], r["end_date"]["value"]) == (s, e), text


def test_past_dates_ignored():
    assert "abstract_deadline" not in ex("<p>Abstract deadline: 1 March 2025</p>")


def conf(**kw):
    base = {"id": "x", "name": "X Congress", "acronym": "X", "frequency": "annual",
            "credibility": {"organizer_type": "professional_society", "edition_count": 20,
                            "abstracts_peer_reviewed": True},
            "organizer": "X Society", "sources": ["https://x.org"]}
    return {**base, **kw}


def state(**found):
    return {"found": {k: {"value": v, "snippet": "s", "url": "u", "method": "규칙"}
                      for k, v in found.items()}}


def test_six_alerts_with_correct_offsets():
    r = resolve.resolve_one(conf(abstract_open="2027-03-31", abstract_deadline="2027-05-31"), {}, TODAY)
    got = {a["code"]: a["date"].isoformat() for a in r["alerts"]}
    assert got == {"open-1m": "2027-02-28", "open-1w": "2027-03-24", "open-0": "2027-03-31",
                   "due-1w": "2027-05-24", "due-1d": "2027-05-30", "due-0": "2027-05-31"}


def test_conflict_uses_earlier_date():
    r = resolve.resolve_one(conf(abstract_deadline="2027-03-15"), state(abstract_deadline="2027-03-01"), TODAY)
    d = r["dates"]["abstract_deadline"]
    assert d["status"] == "conflict" and d["value"] == date(2027, 3, 1)
    r = resolve.resolve_one(conf(abstract_deadline="2027-03-15"), state(abstract_deadline="2027-03-29"), TODAY)
    assert r["dates"]["abstract_deadline"]["value"] == date(2027, 3, 15)


def test_crawled_value_fills_gap_and_match_confirms():
    r = resolve.resolve_one(conf(), state(abstract_deadline="2027-03-01"), TODAY)
    assert r["dates"]["abstract_deadline"]["status"] == "auto"
    c = conf(abstract_deadline="2027-03-01", needs_review=True)
    assert resolve.resolve_one(c, {}, TODAY)["dates"]["abstract_deadline"]["status"] == "provisional"
    assert resolve.resolve_one(c, state(abstract_deadline="2027-03-01"), TODAY)["dates"]["abstract_deadline"]["status"] == "confirmed"


def test_estimate_from_previous_cycle():
    r = resolve.resolve_one(conf(prev_abstract_open="2026-01-10", prev_abstract_deadline="2026-03-10"), {}, TODAY)
    assert r["dates"]["abstract_deadline"] == {"value": date(2027, 3, 10), "status": "estimated", "basis": date(2026, 3, 10)}
    assert r["dates"]["abstract_open"]["value"] == date(2027, 1, 10)


def test_closed_call_estimates_next_cycle():
    r = resolve.resolve_one(conf(abstract_open="2026-08-01", abstract_deadline="2026-10-01",
                                 start_date="2027-05-01", end_date="2027-05-03", frequency="biennial"), {}, TODAY)
    assert r["call_closed"]
    assert r["next_call"]["abstract_deadline"]["value"] == date(2028, 10, 1)
    assert r["next_call"]["abstract_open"]["value"] == date(2028, 8, 1)
    assert any(a["next_cycle"] and a["code"] == "due-0" for a in r["alerts"])


def test_irregular_frequency_is_not_estimated():
    r = resolve.resolve_one(conf(frequency=None, prev_abstract_deadline="2026-03-10"), {}, TODAY)
    assert r["dates"]["abstract_deadline"]["status"] == "unknown" and not r["alerts"]


def test_past_edition_rolls_over():
    r = resolve.resolve_one(conf(start_date="2026-06-01", end_date="2026-06-03", city="Rome",
                                 abstract_deadline="2026-01-15"), {}, TODAY)
    assert r["rolled_over"] and r["city"] is None
    assert r["dates"]["abstract_deadline"]["value"] == date(2027, 1, 15)
    assert r["dates"]["abstract_deadline"]["status"] == "estimated"


def test_credibility_predatory_and_missing_info():
    bad = credibility.assess(conf(organizer="Conference Series LLC"), TODAY)
    assert bad["grade"] == "위험"
    sparse = credibility.assess({"name": "Y", "organizer": "Y Academy", "sources": ["u"],
                                 "credibility": {"organizer_type": "professional_society"}}, TODAY)
    assert sparse["grade"] == "B" and sparse["known"] == 2  # 정보 부족은 감점 아님, 단 A 는 안 줌
    assert credibility.assess(conf(credibility={"organizer_type": "commercial"}), TODAY)["grade"] == "D"


def test_ics_is_valid_and_stable():
    r = [resolve.resolve_one(conf(abstract_open="2027-03-31", abstract_deadline="2027-05-31",
                                  start_date="2027-09-01", end_date="2027-09-03", city="Rome",
                                  country="Italy", homepage="https://x.org",
                                  full_name="X World Congress", target="연구자", focus="연구 전반"), {}, TODAY)]
    out = ics.build(r, TODAY)
    assert out.startswith("BEGIN:VCALENDAR\r\n") and out.endswith("END:VCALENDAR\r\n")
    assert out.count("BEGIN:VEVENT") == 7 and out.count("BEGIN:VALARM") == 6
    assert all(len(line.encode()) <= 75 for line in out.split("\r\n"))
    unfolded = out.replace("\r\n ", "")
    assert "정식 명칭: X World Congress\\n주 타겟: 연구자\\n성격: 연구 전반\\n" in unfolded
    assert "UID:x-2027-due-0@conference-schedule-tracker" in unfolded
    assert "SUMMARY:X [초록 마감일]\r\n" in unfolded and "SUMMARY:X [학회 개최] · Rome\\, Italy" in unfolded
    assert "DTSTART;VALUE=DATE:20270531" in unfolded
    assert "DTSTART;VALUE=DATE:20270901\r\nDTEND;VALUE=DATE:20270904" in unfolded


def test_conference_date_conflict_keeps_curated_value():
    r = resolve.resolve_one(conf(start_date="2028-06-20", end_date="2028-06-21"),
                            state(start_date="2027-04-28", end_date="2027-04-30"), TODAY)
    assert r["dates"]["start_date"]["value"] == date(2028, 6, 20)
    assert r["dates"]["start_date"]["status"] == "conflict"


def test_workshop_and_account_deadlines_not_taken():
    r = ex("<p>Workshop proposal submission deadline: 15 December 2026</p>"
           "<p>OpenReview account for paper submission due January 15, 2027</p>"
           "<p>Poster abstract submission deadline: January 30, 2027</p>")
    assert r["abstract_deadline"]["value"] == "2027-01-30"


def test_free_ai_excerpt_keeps_date_lines_within_budget():
    from tracker import gemini
    text = "\n".join(["menu"] * 50 + ["Abstract submission deadline", "15 January 2027"] + ["footer"] * 50)
    out = gemini.excerpt(text, 500)
    assert "15 January 2027" in out and "Abstract submission deadline" in out and len(out) <= 500


def test_ai_budget_reuses_unchanged_pages_and_respects_cap(monkeypatch):
    from tracker import crawl

    class Fake:
        calls = 0

        def extract(self, name, texts, today):
            Fake.calls += 1
            return {"abstract_deadline": {"value": "2027-03-01", "snippet": "q"}}

    monkeypatch.setenv("AI_MAX_CALLS", "1")
    texts = [("https://x.org", "Abstract deadline\n1 March 2027")]
    ai = crawl.AiBudget(Fake())
    found, fp = ai.extract({"name": "X"}, texts, TODAY, {})
    assert Fake.calls == 1 and found["abstract_deadline"]["method"] == "AI" and fp
    # 같은 내용이면 다시 부르지 않고 지난 결과를 쓴다
    ai2 = crawl.AiBudget(Fake())
    again, fp2 = ai2.extract({"name": "X"}, texts, TODAY, {"ai_hash": fp, "ai_found": found})
    assert Fake.calls == 1 and again == found and fp2 == fp and ai2.reused == 1
    # 내용이 바뀌면 부르되, 상한을 넘으면 부르지 않는다
    changed = [("https://x.org", "Abstract deadline\n15 March 2027")]
    ai2.extract({"name": "X"}, changed, TODAY, {"ai_hash": fp, "ai_found": found})
    assert Fake.calls == 2
    _, fp3 = ai2.extract({"name": "Y"}, [("u", "Deadline 2 April 2027")], TODAY, {})
    assert Fake.calls == 2 and fp3 is None and ai2.skipped == 1
