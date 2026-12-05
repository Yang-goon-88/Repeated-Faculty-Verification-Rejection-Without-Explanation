"""학회 공식 사이트를 방문해 일정을 추출하고 data/state.json 에 기록한다."""
from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib import robotparser
from urllib.parse import urlparse

import requests
import yaml

from . import extract as rules
from . import gemini, llm

ROOT = Path(__file__).resolve().parent.parent
CONF_FILE = ROOT / "conferences.yaml"
STATE_FILE = ROOT / "data" / "state.json"
CHANGES_FILE = ROOT / "data" / "last_changes.md"
UA = "conference-schedule-tracker/1.0 (weekly academic deadline check; GitHub Actions)"
DATE_FIELDS = ("start_date", "end_date", "abstract_open", "abstract_deadline")
FIELD_KO = {"start_date": "개최 시작일", "end_date": "개최 종료일",
            "abstract_open": "초록 접수 시작", "abstract_deadline": "초록 마감",
            "city": "도시", "country": "국가"}


def load_conferences() -> list[dict]:
    return yaml.safe_load(CONF_FILE.read_text(encoding="utf-8")) or []


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"conferences": {}}


_robots: dict[str, robotparser.RobotFileParser | None] = {}


def allowed(url: str, session: requests.Session) -> bool:
    p = urlparse(url)
    base = f"{p.scheme}://{p.netloc}"
    if base not in _robots:
        rp = robotparser.RobotFileParser()
        try:
            r = session.get(base + "/robots.txt", timeout=15)
            if r.status_code == 200:
                rp.parse(r.text.splitlines())
                _robots[base] = rp
            else:
                _robots[base] = None
        except requests.RequestException:
            _robots[base] = None
    rp = _robots[base]
    return True if rp is None else rp.can_fetch(UA, url)


def fetch(url: str, session: requests.Session) -> tuple[str | None, dict]:
    info: dict = {"url": url}
    try:
        if not allowed(url, session):
            info["error"] = "robots.txt 가 수집을 허용하지 않음"
            return None, info
        r = session.get(url, timeout=30)
        info["status"] = r.status_code
        if r.status_code != 200:
            info["error"] = f"HTTP {r.status_code}"
            return None, info
        if "html" not in r.headers.get("content-type", "html"):
            info["error"] = "HTML 이 아님"
            return None, info
        return r.text, info
    except requests.RequestException as e:
        info["error"] = type(e).__name__
        return None, info


def plausible(field: str, value: str, conf: dict, today: date) -> bool:
    """추출값이 다음 회차 일정으로 말이 되는지 확인한다."""
    try:
        d = date.fromisoformat(value)
    except ValueError:
        return False
    if not (today - timedelta(days=30) <= d <= today + timedelta(days=800)):
        return False
    start = conf.get("start_date")
    if start and field in ("abstract_open", "abstract_deadline"):
        start = start if isinstance(start, date) else date.fromisoformat(str(start))
        if start >= today and not (start - timedelta(days=550) <= d < start):
            return False
    return True


class AiBudget:
    """AI 호출을 아끼는 장치.

    - 페이지의 날짜·초록 관련 문장이 지난번과 같으면 호출하지 않고 지난 결과를 다시 쓴다.
    - 한 번 실행에 AI_MAX_CALLS 회까지만 호출한다(기본 20). 못 한 학회는 다음 실행으로 넘어간다.
    - 한도 초과(429) 응답을 받으면 그 실행에서는 더 호출하지 않는다.
    """

    def __init__(self, provider):
        self.provider = provider
        self.left = int(os.environ.get("AI_MAX_CALLS") or 20)
        self.called = self.reused = self.skipped = self.failed = 0

    @staticmethod
    def fingerprint(texts: list[tuple[str, str]], today: date) -> str:
        # 달이 바뀌면 한 번은 다시 묻는다('다음 회차'의 기준이 오늘 날짜이므로)
        body = f"{today:%Y-%m}|" + "|".join(gemini.excerpt(t, 10**9) for _, t in texts)
        return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]

    def extract(self, conf: dict, texts, today: date, prev: dict) -> tuple[dict, str | None]:
        """(AI 추출값, 저장할 지문). 지문이 None 이면 이번에 결과를 얻지 못한 것."""
        fp = self.fingerprint(texts, today)
        if prev.get("ai_hash") == fp:
            self.reused += 1
            return prev.get("ai_found") or {}, fp
        if not self.provider or self.left <= 0:
            self.skipped += bool(self.provider)
            return {}, None  # 페이지가 바뀌었는데 다시 묻지 못했으면 옛 AI 값은 쓰지 않는다
        self.left -= 1
        self.called += 1
        try:
            res = self.provider.extract(conf["name"], texts, today)
        except Exception as e:  # API 장애가 전체 크롤링을 막지 않게 한다
            print(f"    [ai] 실패: {type(e).__name__}: {e}")
            if "429" in str(e) or "RateLimit" in type(e).__name__:
                print("    [ai] 호출 한도 초과 → 이번 실행에서는 AI 호출을 멈춥니다")
                self.left = 0
            else:
                self.left += 1  # 일시적 장애로 실패한 호출은 상한에서 빼지 않는다
                self.called -= 1
                self.failed += 1
            return {}, None  # 페이지가 바뀌었는데 다시 묻지 못했으면 옛 AI 값은 쓰지 않는다
        res = {f: {**v, "url": texts[0][0], "method": "AI"} for f, v in res.items()}
        return res, fp


def crawl_one(conf: dict, session: requests.Session, today: date, ai: AiBudget, prev: dict) -> dict:
    urls: list[str] = []
    for u in [conf.get("abstract_url"), conf.get("homepage"), *(conf.get("crawl_urls") or [])]:
        if u and u not in urls:
            urls.append(u)
    pages, texts, found = [], [], {}
    for url in urls:
        html, info = fetch(url, session)
        if html:
            text, _ = rules.html_to_text(html)
            info["chars"] = len(text)
            if len(text) < 300:
                info["error"] = "본문이 거의 없음(자바스크립트로 그리는 사이트일 수 있음)"
            else:
                texts.append((url, text))
                res = rules.extract(html, today)
                for f in DATE_FIELDS:
                    if f in res and f not in found and plausible(f, res[f]["value"], conf, today):
                        found[f] = {**res[f], "url": url, "method": "규칙"}
        pages.append(info)
        time.sleep(1.5)
    ai_found, ai_hash = {}, prev.get("ai_hash")
    if texts:
        ai_found, ai_hash = ai.extract(conf, texts, today, prev)
        for f, v in ai_found.items():
            if f in DATE_FIELDS and not plausible(f, v["value"], conf, today):
                continue
            found[f] = v
    if "start_date" in found and "end_date" not in found:
        found.pop("start_date")
    return {"pages": pages, "found": found, "ai_found": ai_found, "ai_hash": ai_hash}


def run(only: str | None = None, today: date | None = None) -> None:
    today = today or date.today()
    confs = load_conferences()
    state = load_state()
    # 유료 Claude 키가 있으면 그것을, 없으면 무료 Gemini 키를, 둘 다 없으면 규칙만 쓴다
    provider = llm if llm.available() else gemini if gemini.available() else None
    ai = AiBudget(provider)
    how = {llm: f"Claude({llm.MODEL}) + 규칙", gemini: f"Gemini 무료({gemini.MODEL}) + 규칙"}
    print(f"크롤링 시작: {len(confs)}개 학회, 추출 방식 = {how.get(provider, '규칙')}"
          + (f", AI 호출 상한 {ai.left}회" if provider else ""))

    # AI 호출 상한에 걸릴 때를 대비해, 초록 마감이 아직 안 지났거나 모르는 학회부터 처리한다
    def urgent(c):
        d = c.get("abstract_deadline")
        d = d if isinstance(d, date) else date.fromisoformat(str(d)) if d else None
        return 0 if (d is None or d >= today) else 1
    confs = sorted(confs, key=urgent)
    session = requests.Session()
    session.headers["User-Agent"] = UA
    changes: list[str] = []
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for conf in confs:
        cid = conf["id"]
        if only and cid != only:
            continue
        print(f"- {cid}")
        prev = state["conferences"].get(cid, {})
        res = crawl_one(conf, session, today, ai, prev)
        ok = any("error" not in p for p in res["pages"])
        entry = {"checked_at": now, "pages": res["pages"],
                 "found": res["found"], "history": prev.get("history", []),
                 "ai_found": res["ai_found"], "ai_hash": res["ai_hash"]}
        if not ok:
            # 접속 실패 시에는 지난번 추출값을 지우지 않는다
            entry["found"] = prev.get("found", {})
            entry["last_ok"] = prev.get("last_ok")
        else:
            entry["last_ok"] = now
            for f, v in res["found"].items():
                old = (prev.get("found", {}).get(f) or {}).get("value")
                curated = conf.get(f)
                curated = curated.isoformat() if isinstance(curated, date) else curated
                if v["value"] != old and v["value"] != curated:
                    entry["history"].append({"at": now, "field": f, "old": old, "new": v["value"]})
                    base = f"기존 확인값 {curated}" if curated else "기존 확인값 없음"
                    changes.append(
                        f"- **{conf.get('acronym') or conf['name']}** {FIELD_KO.get(f, f)}: "
                        f"`{v['value']}` 감지 ({base})\n  - 근거: \"{v['snippet'][:200]}\"\n"
                        f"  - 출처: {v['url']} ({v['method']} 추출)")
        entry["history"] = entry["history"][-30:]
        state["conferences"][cid] = entry
        for p in res["pages"]:
            print(f"    {p.get('status', '-')} {p['url']} {p.get('error', '')}")
        for f, v in res["found"].items():
            print(f"    {f} = {v['value']} [{v['method']}]")
    state["updated"] = now
    STATE_FILE.parent.mkdir(exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    if changes:
        CHANGES_FILE.write_text(
            "자동 크롤링이 사람이 확인한 값과 다른 일정을 찾았습니다. 공식 사이트에서 확인한 뒤 "
            "`conferences.yaml` 을 고쳐 주세요. 확인 전까지 알람은 둘 중 **더 이른 날짜** 기준으로 "
            "울립니다.\n\n" + "\n".join(changes) + "\n", encoding="utf-8")
    elif CHANGES_FILE.exists():
        CHANGES_FILE.unlink()
    if provider:
        print(f"AI 호출 {ai.called}회 (변경 없어 재사용 {ai.reused}곳, 상한으로 다음 실행으로 미룸 {ai.skipped}곳, 일시 장애로 실패 {ai.failed}곳)")
    print(f"완료. 새로 감지된 변경 {len(changes)}건")
