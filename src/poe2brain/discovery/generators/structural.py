# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Generic structural detectors (no entity names): quality breakpoints, percent-max-life
debuffs, per-curse scalers, non-Barrageable spread projectiles and `cannot X` loop pruning.

They run over snapshot entities (via the MIG signals) and over live `poe2.sqlite` rows
(`scan_sqlite`).
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from pathlib import Path

DEFAULT_QUALITIES: tuple[int, ...] = (20, 26, 30, 41, 46)
_PER_QUALITY_RE = re.compile(
    r"^\s*([a-z][a-z0-9_%+]*)\s*:\s*([+-]?\d+(?:\.\d+)?)\s+per\s+1%\s+quality\s*$", re.I
)
_PROJECTILE_COUNT_STAT_RE = re.compile(r"number_of_(?:additional_)?projectiles", re.I)
_COUNT_STAT_RE = re.compile(r"number_of|maximum|limit|additional|_count|chains|pierce", re.I)
PCT_MAX_LIFE_RE = re.compile(
    r"(\d+(?:\.\d+)?)% of (?:their|its|the target's) maximum life as ([a-z ]+?) per second", re.I
)
_PER_CURSE_RE = re.compile(r"\bper curse on (?:the )?target\b|\bfor each curse on\b", re.I)
_IGNORE_LIMIT_RE = re.compile(r"\bignore(?:s|ing)? (?:the )?curse limit\b", re.I)
_INFINITE_DURATION_RE = re.compile(r"\binfinite duration\b|\bdo not expire\b", re.I)
_SPREAD_RE = re.compile(r"fired in a spread|\bin a spread\b|\bin a circle\b|\bin a cone\b", re.I)
_FIRES_N_RE = re.compile(r"\bfires? (\d+) (?:additional )?projectiles\b", re.I)


def parse_per_quality(line: str) -> tuple[str, float] | None:
    m = _PER_QUALITY_RE.match(line)
    return (m.group(1), float(m.group(2))) if m else None


def quality_breakpoints(
    per_quality: float, base: float = 1.0, qualities: tuple[int, ...] = DEFAULT_QUALITIES
) -> list[dict]:
    """Integer breakpoints of a count stat granted `per_quality` per 1% quality.

    Count stats floor to integers (`math.modf`), so the relative gain over the base count is
    `(base + floor(per_quality * Q)) / base`.
    """
    out = []
    for q in qualities:
        frac, whole = math.modf(per_quality * q + 1e-9)
        added = int(whole)
        out.append(
            {
                "quality": q,
                "raw": round(per_quality * q, 4),
                "added": added,
                "next_breakpoint_quality": math.ceil((added + 1) / per_quality)
                if per_quality > 0
                else None,
                "relative_gain": round((base + added) / base, 4) if base else None,
                "wasted_fraction": round(frac, 4),
            }
        )
    return out


def count_quality_breakpoints(lines: list[str], base: float = 1.0) -> list[dict]:
    hits = []
    for ln in lines:
        parsed = parse_per_quality(ln)
        if parsed and _COUNT_STAT_RE.search(parsed[0]) and parsed[1] > 0:
            stat, per_q = parsed
            hits.append(
                {
                    "stat_id": stat,
                    "per_quality": per_q,
                    "breakpoints": quality_breakpoints(per_q, base),
                }
            )
    return hits


def quality_projectiles_added(lines: list[str], quality: int = 20) -> int:
    """Integer projectiles added at `quality` by projectile-count `per 1% quality` stats."""
    return max(
        (
            next(b["added"] for b in h["breakpoints"] if b["quality"] == quality)
            for h in count_quality_breakpoints(lines)
            if _PROJECTILE_COUNT_STAT_RE.search(h["stat_id"])
        ),
        default=0,
    )


def percent_max_life_debuff(line: str) -> dict | None:
    m = PCT_MAX_LIFE_RE.search(line)
    if not m:
        return None
    return {"percent_per_second": float(m.group(1)), "debuff": " ".join(m.group(2).split())}


def stored_debuff_bonus(
    hit_life_loss: float,
    max_life: float,
    percent_per_second: float,
    seconds: float,
    *,
    cap_fraction: float = 0.5,
) -> float:
    """Extra Life loss from a stored percent-of-max-Life pool doubled by the next Hit.

    Matches `blood_fever_percent_max_life_cb`: pool = min(cap, pct * t) * MaxLife and the next
    Life loss removes up to that much to double itself.
    """
    stored = min(cap_fraction, percent_per_second / 100.0 * seconds) * max_life
    return min(hit_life_loss, stored)


def curse_count_scaler(lines: list[str]) -> dict | None:
    blob = " ".join(lines)
    if not _PER_CURSE_RE.search(blob):
        return None
    return {
        "per_curse": True,
        "ignores_curse_limit": bool(_IGNORE_LIMIT_RE.search(blob)),
        "infinite_duration": bool(_INFINITE_DURATION_RE.search(blob)),
        "unbounded": bool(_IGNORE_LIMIT_RE.search(blob)),
    }


def unmodeled_spread_projectiles(
    skill_types: list[str],
    lines: list[str],
    projectile_count: float | None = None,
    *,
    quality_added: float = 0.0,
) -> dict | None:
    """Multi-projectile skills without `Barrageable`: PoB2 sheet DPS counts one projectile.

    The base count is the largest `Fires N Projectiles` / `projectile_count` (default 1);
    `quality_added` projectiles from quality are added on top of it.
    """
    if "Barrageable" in skill_types or "Projectile" not in skill_types:
        return None
    counts = [float(m.group(1)) for ln in lines for m in _FIRES_N_RE.finditer(ln)]
    n = max([*counts, projectile_count or 0.0], default=0.0) or 1.0
    n += quality_added
    spread = any(_SPREAD_RE.search(ln) for ln in lines)
    if n <= 1 and not spread:
        return None
    return {
        "projectiles": n or None,
        "spread_wording": spread,
        "sheet_dps_upper_multiplier": n or None,
    }


def scan_sqlite(db_path: Path) -> dict[str, list[dict]]:
    """Run the structural detectors over live gems, uniques and passive nodes (read-only)."""
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    out: dict[str, list[dict]] = {
        "quality_breakpoints": [],
        "percent_max_life_debuff": [],
        "curse_count_scaler": [],
        "unmodeled_spread_projectiles": [],
    }
    try:
        types: dict[str, list[str]] = {}
        for r in con.execute("SELECT name, skill_types_json FROM skill_mechanics"):
            types.setdefault(str(r["name"]), json.loads(r["skill_types_json"] or "[]"))
        for g in con.execute(
            "SELECT name, description, quality_stats_json, alt_quality_stats_json "
            "FROM gems WHERE is_live_poe2 = 1"
        ):
            q_lines = [
                *json.loads(g["quality_stats_json"] or "[]"),
                *json.loads(g["alt_quality_stats_json"] or "[]"),
            ]
            bps = count_quality_breakpoints([str(x) for x in q_lines])
            if bps:
                out["quality_breakpoints"].append({"name": g["name"], "hits": bps})
            spread = unmodeled_spread_projectiles(
                types.get(str(g["name"]), []),
                [str(g["description"] or ""), *map(str, q_lines)],
                quality_added=quality_projectiles_added([str(x) for x in q_lines]),
            )
            if spread:
                out["unmodeled_spread_projectiles"].append({"name": g["name"], **spread})
        rows = [
            (
                str(r["name"]),
                [
                    *json.loads(r["implicits_json"] or "[]"),
                    *json.loads(r["explicits_json"] or "[]"),
                ],
            )
            for r in con.execute(
                "SELECT name, implicits_json, explicits_json FROM uniques WHERE is_live_poe2 = 1"
            )
        ]
        rows += [
            (str(r["name"]), json.loads(r["stats_json"] or "[]"))
            for r in con.execute("SELECT name, stats_json FROM passive_nodes")
        ]
        for name, lines in rows:
            lines = [str(x) for x in lines]
            for ln in lines:
                hit = percent_max_life_debuff(ln)
                if hit:
                    out["percent_max_life_debuff"].append({"name": name, "line": ln, **hit})
            curse = curse_count_scaler(lines)
            if curse:
                out["curse_count_scaler"].append({"name": name, **curse})
    finally:
        con.close()
    return out
