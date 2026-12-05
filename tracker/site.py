"""정적 웹페이지(site/index.html)를 만든다. 데이터는 페이지 안에 JSON 으로 넣는다."""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

TEMPLATE = Path(__file__).with_name("template.html")


def _default(o):
    if isinstance(o, (date, datetime)):
        return o.isoformat()
    raise TypeError(type(o))


def to_json(resolved: list[dict], updated: str | None) -> str:
    return json.dumps({"updated": updated, "built": date.today().isoformat(),
                       "conferences": resolved}, ensure_ascii=False, default=_default)


def build(resolved: list[dict], updated: str | None) -> str:
    data = to_json(resolved, updated).replace("</", "<\\/")
    return TEMPLATE.read_text(encoding="utf-8").replace("/*__DATA__*/null", data)
