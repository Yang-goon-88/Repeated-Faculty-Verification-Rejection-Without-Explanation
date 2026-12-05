"""학회 공식 사이트를 방문해 일정을 추출하고 data/state.json 에 기록한다."""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib import robotparser
from urllib.parse import urlparse

import requests
import yaml

from . import extract as rules
from . import ghmodels, llm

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


def crawl_one(conf: dict, session: requests.Session, today: date, ai) -> dict:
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
    if ai and texts:
        try:
            res = ai.extract(conf["name"], texts, today)
            for f, v in res.items():
                if f in DATE_FIELDS and not plausible(f, v["value"], conf, today):
                    continue
                found[f] = {**v, "url": texts[0][0], "method": "AI"}
        except Exception as e:  # API 장애가 전체 크롤링을 막지 않게 한다
            print(f"    [ai] 실패: {type(e).__name__}: {e}")
    if "start_date" in found and "end_date" not in found:
        found.pop("start_date")
    return {"pages": pages, "found": found}


def run(only: str | None = None, today: date | None = None) -> None:
    today = today or date.today()
    confs = load_conferences()
    state = load_state()
    # 유료 Claude 키가 있으면 그것을, 없으면 무료 GitHub Models 를, 둘 다 없으면 규칙만 쓴다
    ai = llm if llm.available() else ghmodels if ghmodels.available() else None
    how = {llm: f"Claude({llm.MODEL}) + 규칙", ghmodels: f"GitHub Models({ghmodels.MODEL}) + 규칙"}
    print(f"크롤링 시작: {len(confs)}개 학회, 추출 방식 = {how.get(ai, '규칙')}")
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
        res = crawl_one(conf, session, today, ai)
        ok = any("error" not in p for p in res["pages"])
        entry = {"checked_at": now, "pages": res["pages"],
                 "found": res["found"], "history": prev.get("history", [])}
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
    print(f"완료. 새로 감지된 변경 {len(changes)}건")
