# SPDX-License-Identifier: GPL-3.0-only
"""Key stats a player compares when buying: life, ES, resistances, DPS, speed...

Both sides of a comparison (your equipped item from the clipboard, and a trade
listing) are reduced to the same small dict of numbers, keyed by KEY_STATS, so the
dashboard can show "+18 life, -6% fire res, DPS +12%" and a weighted score.

Weights are per-user now and will come from the build profile (PoB2 stat weights)
later; nothing here depends on where they come from.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

# key -> (zh label, trade stat numbers that feed it). Ids are the domain-less
# "stat_<n>" part so implicit/explicit/rune/desecrated lines add up together.
KEY_STATS: dict[str, tuple[str, tuple[str, ...]]] = {
    "life": ("最大生命", ("stat_3299347043",)),
    "es": ("能量護盾", ("stat_3489782002", "stat_4052037485")),
    "mana": ("最大魔力", ("stat_1050105434",)),
    "spirit": ("精魂", ("stat_2704225257", "stat_3981240776")),
    "fire_res": ("火焰抗性", ("stat_3372524247",)),
    "cold_res": ("冰冷抗性", ("stat_4220027924",)),
    "lightning_res": ("閃電抗性", ("stat_1671376347",)),
    "chaos_res": ("混沌抗性", ("stat_2923486259",)),
    "all_ele_res": ("全元素抗性", ("stat_2901986750",)),
    "str": ("力量", ("stat_4080418644",)),
    "dex": ("敏捷", ("stat_3261801346",)),
    "int": ("智慧", ("stat_328541901",)),
    "all_attr": ("全屬性", ("stat_1379411836", "stat_2897413282")),
    "move_speed": ("移動速度", ("stat_2250533757",)),
    "attack_speed": ("攻擊速度", ("stat_210067635", "stat_681332047")),
    "cast_speed": ("施放速度", ("stat_2891184298",)),
    "crit": ("暴擊率", ("stat_587431675",)),
    "spell_dmg": ("法術傷害", ("stat_2974417149",)),
}

# Derived totals shown to the player (what actually matters for caps).
DERIVED: dict[str, str] = {
    "total_fire_res": "火抗合計",
    "total_cold_res": "冰抗合計",
    "total_lightning_res": "電抗合計",
    "total_ele_res": "元素抗性總和",
    "total_str": "力量合計",
    "total_dex": "敏捷合計",
    "total_int": "智慧合計",
    "armour": "護甲",
    "evasion": "閃避值",
    "es_total": "能量護盾（裝備）",
    "dps": "DPS",
}

DEFAULT_WEIGHTS: dict[str, float] = {
    "life": 1.0,
    "es_total": 0.5,
    "total_ele_res": 1.0,
    "chaos_res": 0.8,
    "move_speed": 3.0,
    "total_str": 0.3,
    "total_dex": 0.3,
    "total_int": 0.3,
    "spirit": 1.0,
    "dps": 0.0,  # weapons: shown as %; weight it once a build says DPS matters
}

LABELS: dict[str, str] = {k: v[0] for k, v in KEY_STATS.items()} | DERIVED

_ID_TO_KEY: dict[str, str] = {sid: key for key, (_, ids) in KEY_STATS.items() for sid in ids}
_NUM = re.compile(r"[+-]?\d+(?:\.\d+)?")

# Property names for defences, EN + zh-TW + zh-CN.
_PROP_KEYS = {
    "armour": ("armour", "護甲"),
    "evasion": ("evasion", "閃避"),
    "es_total": ("energy shield", "能量護盾", "能量护盾"),
}


def _stat_num(stat_id: str | None) -> str | None:
    if not stat_id:
        return None
    m = re.search(r"stat_\d+", str(stat_id))
    return m.group(0) if m else None


def line_value(text: str) -> float | None:
    """'+68 to maximum Life' -> 68; 'Adds 10 to 20 ...' -> 15 (average)."""
    nums = [float(x) for x in _NUM.findall(text or "")]
    if not nums:
        return None
    if len(nums) >= 2 and re.search(r"\bto\b|至", text):
        return (nums[0] + nums[1]) / 2
    v = nums[0]
    if re.search(r"reduced|減少|降低|less", text, re.I) and v > 0:
        v = -v
    return v


def from_stat_lines(lines: Iterable[tuple[str | None, str]]) -> dict[str, float]:
    """(trade stat id, display text) pairs -> KEY_STATS sums."""
    out: dict[str, float] = {}
    for stat_id, text in lines:
        key = _ID_TO_KEY.get(_stat_num(stat_id) or "")
        if not key:
            continue
        v = line_value(text)
        if v is not None:
            out[key] = out.get(key, 0.0) + v
    return out


def with_derived(
    base: Mapping[str, float], extra: Mapping[str, float] | None = None
) -> dict[str, float]:
    s = dict(base)
    allres = s.get("all_ele_res", 0.0)
    allattr = s.get("all_attr", 0.0)
    for el in ("fire", "cold", "lightning"):
        v = s.get(f"{el}_res", 0.0) + allres
        if v:
            s[f"total_{el}_res"] = v
    tot = sum(s.get(f"total_{el}_res", 0.0) for el in ("fire", "cold", "lightning"))
    if tot:
        s["total_ele_res"] = tot
    for a in ("str", "dex", "int"):
        v = s.get(a, 0.0) + allattr
        if v:
            s[f"total_{a}"] = v
    for k, v in (extra or {}).items():
        if v:
            s[k] = float(v)
    return {k: round(v, 2) for k, v in s.items()}


def props_defences(props: Iterable[Mapping[str, Any]]) -> dict[str, float]:
    out: dict[str, float] = {}
    for p in props:
        name = str(p.get("name") or "").lower()
        vals = p.get("values") or []
        if not vals:
            continue
        for key, needles in _PROP_KEYS.items():
            if any(n in name for n in needles) and "%" not in name:
                n = _NUM.findall(str(vals[0]))
                if n:
                    out[key] = float(n[0])
    return out


def item_keystats(summary_rows: list[dict[str, Any]], parsed: Any) -> dict[str, float]:
    """Key stats of a clipboard item (rows from item_view.item_rows + ParsedItem)."""
    lines = []
    for r in summary_rows:
        stat = r.get("stat") or {}
        for tid in stat.get("trade_ids") or []:
            lines.append((tid, r.get("text", "")))
            break
    extra = {
        "armour": getattr(parsed, "armour", None) or 0,
        "evasion": getattr(parsed, "evasion", None) or 0,
        "es_total": getattr(parsed, "energy_shield", None) or 0,
        "dps": getattr(parsed, "total_dps", None) or 0,
    }
    return with_derived(from_stat_lines(lines), extra)


def listing_keystats(listing: Mapping[str, Any]) -> dict[str, float]:
    lines = [(m.get("stat"), m.get("text", "")) for m in listing.get("mods") or []]
    extra = props_defences(listing.get("props") or [])
    if listing.get("dps"):
        extra["dps"] = listing["dps"].get("total") or 0
    return with_derived(from_stat_lines(lines), extra)


RES_KEYS = {
    "fire": ("total_fire_res", "火抗"),
    "cold": ("total_cold_res", "冰抗"),
    "lightning": ("total_lightning_res", "電抗"),
    "chaos": ("chaos_res", "混抗"),
}


def resist_effect(
    candidate: Mapping[str, float],
    current: Mapping[str, float],
    character: Mapping[str, float],
    default_cap: float = 75,
) -> list[dict[str, Any]]:
    """What swapping does to the character's resistances, counting only what fills the cap.

    `character` holds the sheet totals now (with `current` equipped). Over-cap gains are
    worth nothing; dropping below the cap is shown as a gap.
    """
    out = []
    for el, (key, label) in RES_KEYS.items():
        if el not in character or character[el] in (None, ""):
            continue
        now = float(character[el])
        cap = float(character.get(f"cap_{el}") or default_cap)
        after = now - current.get(key, 0.0) + candidate.get(key, 0.0)
        if after == now:
            continue
        gain = min(after, cap) - min(now, cap)
        out.append(
            {
                "el": el,
                "label": label,
                "now": round(now, 1),
                "after": round(after, 1),
                "cap": cap,
                "gain": round(gain, 1),
                "gap": round(max(0.0, cap - after), 1),
                "over": round(max(0.0, after - cap), 1),
            }
        )
    return out


def compare(
    candidate: Mapping[str, float],
    current: Mapping[str, float],
    weights: Mapping[str, float] | None = None,
    character: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """Deltas over the stats either side has, plus a weighted score.

    With a character sheet, resistances score by how much of the cap they fill.
    """
    weights = DEFAULT_WEIGHTS if weights is None else weights
    res = resist_effect(candidate, current, character or {})
    res_els = {r["el"] for r in res}
    skip = set()
    if res_els:
        skip |= {"total_ele_res"} | {RES_KEYS[e][0] for e in res_els}
    score = 0.0
    for r in res:
        w = weights.get("chaos_res" if r["el"] == "chaos" else "total_ele_res", 1.0)
        score += w * r["gain"]
    shown = [k for k in LABELS if (k in candidate or k in current) and k not in skip]
    deltas = []
    for k in shown:
        if k in (
            "fire_res",
            "cold_res",
            "lightning_res",
            "all_ele_res",
            "str",
            "dex",
            "int",
            "all_attr",
        ):
            continue  # shown through their totals
        d = round(candidate.get(k, 0.0) - current.get(k, 0.0), 2)
        if d == 0:
            continue
        entry: dict[str, Any] = {"key": k, "label": LABELS[k], "delta": d}
        if k == "dps" and current.get("dps"):
            entry["pct"] = round(d / current["dps"] * 100, 1)
        deltas.append(entry)
        score += weights.get(k, 0.0) * d
    deltas.sort(key=lambda e: -abs(weights.get(e["key"], 0.1) * e["delta"]))
    return {"score": round(score, 1), "deltas": deltas, "res": res}
