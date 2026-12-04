# SPDX-License-Identifier: GPL-3.0-only
"""Translate zh-TW (Traditional Chinese client) mod lines to English templates.

Data: buyer/data/zh_tw_stat_map.json, generated from Exiled-Exchange-2 (MIT) by
scripts/build_buyer_zh_tw_stats.py. Used only to find the trade stat id; the
dashboard keeps showing the original Chinese text.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

_NUM = re.compile(r"[+-]?\d+(?:\.\d+)?")
_CJK = re.compile(r"[㐀-鿿]")


@lru_cache(maxsize=1)
def _map() -> dict[str, str]:
    p = Path(__file__).parent / "data" / "zh_tw_stat_map.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except OSError:
        return {}


def is_cjk(text: str) -> bool:
    return bool(_CJK.search(text or ""))


def to_english(line: str) -> str | None:
    nums = _NUM.findall(line)
    key = _NUM.sub("#", line).replace(" ", "").strip()
    tpl = _map().get(key)
    if tpl is None:
        return None
    it = iter(nums)

    def fill(m: re.Match[str]) -> str:
        raw = next(it, "0")
        sign = m.group(1)
        mag = raw.lstrip("+-")
        if sign:
            return sign + mag
        return ("-" + mag) if raw.startswith("-") else mag

    return re.sub(r"([+-]?)#", fill, tpl).strip()


@lru_cache(maxsize=1)
def _names() -> dict[str, str]:
    p = Path(__file__).parent / "data" / "zh_tw_item_names.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except OSError:
        return {}


def item_name_to_english(name: str | None) -> str | None:
    if not name or not is_cjk(name):
        return name
    return _names().get(name.strip(), name)
