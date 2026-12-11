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
def names_1_0() -> dict[str, str]:
    """English -> Taiwan name of things 1.0 added (poe2db.tw us/tw pages), for what the
    other tables don't have yet."""
    p = Path(__file__).parent / "data" / "zh_tw_1_0_names.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except OSError:
        return {}


@lru_cache(maxsize=1)
def _names() -> dict[str, str]:
    """Chinese -> English item names. The trade-site table wins; names read from the
    Taiwan client's own data (base_names_zh_tw.json) fill in what it lacks."""
    out: dict[str, str] = {}
    for fname in ("base_names_zh_tw.json", "zh_tw_item_names.json"):
        p = Path(__file__).parent / "data" / fname
        try:
            out.update(json.loads(p.read_text(encoding="utf-8")))
        except OSError:
            continue
    for en, zh in names_1_0().items():
        out.setdefault(zh, en)
    return out


def item_name_to_english(name: str | None) -> str | None:
    if not name or not is_cjk(name):
        return name
    return _names().get(name.strip(), name)


@lru_cache(maxsize=1)
def _names_zh() -> dict[str, str]:
    out: dict[str, str] = {}
    for fname in ("zh_tw_item_names.json", "base_names_zh_tw.json"):
        p = Path(__file__).parent / "data" / fname
        try:
            for zh, en in json.loads(p.read_text(encoding="utf-8")).items():
                out.setdefault(en, zh)
        except OSError:
            continue
    for en, zh in names_1_0().items():
        out.setdefault(en, zh)
    return out


@lru_cache(maxsize=1)
def _rare_words() -> dict[str, str]:
    """English -> Traditional Chinese rare item name words (game table Words)."""
    p = Path(__file__).parent / "data" / "rare_words_zh_tw.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except OSError:
        return {}


def item_name_to_chinese(name: str | None) -> str | None:
    """English base/unique/rare name -> the name the Taiwan client shows.

    Base types and uniques come from the official name table; a rare name is one
    prefix word plus one suffix word, each looked up in the game's word table. If any
    part is unknown the English name is kept, never a guess.
    """
    if not name or is_cjk(name):
        return name
    n = name.strip()
    if n in _names_zh():
        return _names_zh()[n]
    words = _rare_words()
    parts = n.split(" ")
    if words and len(parts) == 2 and all(p in words for p in parts):
        return f"{words[parts[0]]} {words[parts[1]]}"
    return name
