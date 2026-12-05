"""사용법: python -m tracker crawl | build | all"""
from __future__ import annotations

import argparse
import os
from pathlib import Path

from . import crawl, ics, resolve, site

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site"


def build() -> None:
    confs = crawl.load_conferences()
    state = crawl.load_state()
    resolved = resolve.resolve_all(confs, state)
    OUT.mkdir(exist_ok=True)
    site_url = os.environ.get("SITE_URL", "")
    (OUT / "index.html").write_text(site.build(resolved, state.get("updated")), encoding="utf-8")
    (OUT / "calendar.ics").write_bytes(ics.build(resolved, site_url=site_url).encode("utf-8"))
    (OUT / "data.json").write_text(site.to_json(resolved, state.get("updated")), encoding="utf-8")
    n = sum(len(r["alerts"]) for r in resolved)
    print(f"빌드 완료: 학회 {len(resolved)}개, 알람 {n}건 → {OUT}")


def main() -> None:
    ap = argparse.ArgumentParser(prog="tracker")
    ap.add_argument("command", choices=["crawl", "build", "all"])
    ap.add_argument("--only", help="이 id 의 학회만 크롤링")
    args = ap.parse_args()
    if args.command in ("crawl", "all"):
        crawl.run(only=args.only)
    if args.command in ("build", "all"):
        build()


if __name__ == "__main__":
    main()
