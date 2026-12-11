# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from functools import lru_cache
from typing import Any

from poe2brain.knowledge.db import GamedataDB
from poe2brain.models.builds import (
    BuildStats,
    QuestRewardStatus,
)
from poe2brain.pob.stats import _elemental_resistances


@lru_cache(maxsize=1)
def _load_permanent_campaign_quests() -> dict[str, Any]:
    """Load PoE2 1.0.0 permanent campaign quest rewards from SQLite `quest_rewards`."""
    spirit_quests: list[dict[str, Any]] = []
    resist_quests: list[dict[str, Any]] = []
    stat_quests: list[dict[str, Any]] = []
    skill_point_quests: list[dict[str, Any]] = []
    total_spirit = 0
    total_skill_points = 0

    try:
        with GamedataDB() as db:
            rows = db.query_all(
                "SELECT act, act_label, area, source, reward_kind, stat_text, quest_points "
                "FROM quest_rewards ORDER BY act, area_level"
            )
    except (OSError, ValueError):
        rows = []

    for row in rows:
        kind = str(row["reward_kind"] or "").strip().lower()
        act_lbl = str(row["act_label"] or f"Act {row['act']}").strip()
        area = str(row["area"] or "").strip()
        src = str(row["source"] or "").strip()
        hay = f"{act_lbl} {area} {src}".lower()
        if "interlude" in hay or "qimah" in hay:
            continue
        stat_txt = str(row["stat_text"] or "").strip()
        q_pts = int(row["quest_points"] or 0)
        entry = {
            "act_label": act_lbl,
            "area": area,
            "source": src,
            "stat_text": stat_txt,
            "quest_points": q_pts,
            "label": f"{act_lbl} {area}: {src} ({stat_txt})",
        }
        if kind == "skill_points" or q_pts > 0:
            skill_point_quests.append(entry)
            total_skill_points += q_pts
        elif kind == "permanent_stat":
            low = stat_txt.lower()
            if "spirit" in low:
                spirit_quests.append(entry)
                m_sp = re.search(r"\+(\d+)\s+to\s+spirit", low)
                if m_sp:
                    total_spirit += int(m_sp.group(1))
            elif "resistance" in low:
                resist_quests.append(entry)
            else:
                stat_quests.append(entry)

    return {
        "spirit_quests": spirit_quests,
        "resist_quests": resist_quests,
        "stat_quests": stat_quests,
        "skill_point_quests": skill_point_quests,
        "total_spirit": max(total_spirit, 100),
        "total_skill_points": max(total_skill_points, 24),
    }


def _is_removed_interlude_quest(q: QuestRewardStatus) -> bool:
    hay = f"{q.act} {q.area} {q.source}".lower()
    return "interlude" in hay or "qimah" in hay


def _has_spirit_disabled_modifier(
    sust_stats: BuildStats,
    items: Sequence[Mapping[str, Any]],
) -> bool:
    for it in items:
        if not isinstance(it, Mapping):
            continue
        raw_low = str(it.get("raw") or "").lower()
        if (
            "cannot gain spirit" in raw_low
            or "spirit is 0" in raw_low
            or "have no spirit" in raw_low
        ):
            return True
    for ks in sust_stats.keystones:
        low_ks = ks.lower()
        if "no spirit" in low_ks or "embrace the night" in low_ks:
            return True
    return False


def _audit_permanent_campaign_quests(
    *,
    sust_stats: BuildStats,
    char_info: Mapping[str, Any] | None,
    items: Sequence[Mapping[str, Any]],
    unselected_quests: Sequence[QuestRewardStatus],
    unknown_resists: set[str],
    loc: Any,
) -> tuple[list[str], list[str]]:
    """Audit Acts 1–6 permanent campaign rewards (Spirit +100, Resists, Life/Mana, +24 Passives)."""
    if sust_stats.level < 65:
        return [], []

    catalog = _load_permanent_campaign_quests()
    codes: list[str] = []
    warns: list[str] = []

    effective_unselected = [q for q in unselected_quests if not _is_removed_interlude_quest(q)]
    fixed_unselected = [q for q in effective_unselected if q.kind == "fixed"]
    choice_unselected = [q for q in effective_unselected if q.kind == "choice"]

    # 1. Permanent Campaign Spirit (+100 across Acts 1–6; Interludes removed in 1.0)
    fixed_unselected_spirit = [
        q for q in fixed_unselected if "spirit" in str(q.reward or "").lower()
    ]
    expected_spirit = int(catalog["total_spirit"])
    spirit_short = (
        sust_stats.spirit_calculated
        and sust_stats.spirit_total < expected_spirit
        and not _has_spirit_disabled_modifier(sust_stats, items)
    )
    if fixed_unselected_spirit or spirit_short:
        codes.append("missing_campaign_spirit_quests")
        if fixed_unselected_spirit:
            missed_str = ", ".join(
                f"{q.act} {q.area}: {q.source} ({q.reward})" for q in fixed_unselected_spirit
            )
            warns.append(
                loc(
                    f"Missing permanent campaign Spirit quest reward(s): {missed_str} — "
                    f"completing all Acts 1–6 campaign Spirit bosses grants +{expected_spirit} "
                    "base Spirit.",
                    f"缺少剧情永久精魂奖励：{missed_str}——"
                    f"完成第 1–6 章全部剧情精魂首领可永久获得 +{expected_spirit} 基础精魂。",
                )
            )
        else:
            deficit = expected_spirit - sust_stats.spirit_total
            spirit_q_rows = [
                q
                for q in catalog["spirit_quests"]
                if "interlude" not in str(q.get("label") or "").lower()
                and "qimah" not in str(q.get("label") or "").lower()
            ]
            spirit_names = ", ".join(q["label"] for q in spirit_q_rows) or (
                "Act 1 Freythorn: King In The Mists (+30 Spirit), "
                "Act 3 Azak Bog: Ignagduk (+30 Spirit)"
            )
            warns.append(
                loc(
                    f"Total Spirit ({sust_stats.spirit_total}) is below the +{expected_spirit} "
                    f"permanent campaign baseline (short by {deficit}) — check permanent Spirit "
                    f"quests: {spirit_names}, plus Acts 5–6 Spirit quests (Interludes were "
                    "removed in 1.0.0).",
                    f"总精魂（{sust_stats.spirit_total}）低于剧情永久基准 "
                    f"+{expected_spirit}（差 {deficit}）——"
                    f"请排查永久精魂任务：{spirit_names}，以及第 5–6 章精魂任务"
                    "（1.0.0 已移除旧章节过渡任务）。",
                )
            )

    # 2. Permanent Campaign Elemental Resistance Quests (fixed + uncapped choice)
    fixed_unselected_res = [
        q for q in fixed_unselected if "resistance" in str(q.reward or "").lower()
    ]
    uncapped_eles = {
        rn.lower()
        for rn, (_val, missing) in _elemental_resistances(sust_stats).items()
        if missing > 0 and rn not in unknown_resists
    }
    choice_res_matches: list[str] = []
    if uncapped_eles:
        for q in choice_unselected:
            opts_low = " ".join(q.options).lower()
            if "all elemental resistances" in opts_low or any(
                f"{el} resistance" in opts_low for el in uncapped_eles
            ):
                choice_res_matches.append(f"{q.act} {q.area}: {q.source}")

    if fixed_unselected_res:
        codes.append("missing_campaign_resist_quests")
        missed_res = ", ".join(
            f"{q.act} {q.area}: {q.source} ({q.reward})" for q in fixed_unselected_res
        )
        warns.append(
            loc(
                f"Missing permanent campaign Elemental Resistance quest(s): {missed_res} — "
                "reclaim free permanent resistances before spending gear suffixes.",
                f"缺少剧情永久元素抗性任务：{missed_res}——建议先补齐永久抗性再消耗装备后缀。",
            )
        )
    elif choice_res_matches:
        codes.append("missing_campaign_resist_quests")
        fixed_ref = ", ".join(q["label"] for q in catalog["resist_quests"])
        warns.append(
            loc(
                "Uncapped elemental resistance with unselected campaign resist choice quest(s) "
                f"({', '.join(choice_res_matches)}); also verify fixed +10% quests ({fixed_ref}).",
                f"元素抗性未满且仍有未选剧情抗性奖励（{'、'.join(choice_res_matches)}）；"
                f"同时确认固定 +10% 抗性任务（{fixed_ref}）已完成。",
            )
        )

    # 3. Other explicitly disabled fixed permanent stat quests (Life / Mana)
    other_fixed = [
        q
        for q in fixed_unselected
        if q not in fixed_unselected_spirit and q not in fixed_unselected_res
    ]
    if other_fixed:
        codes.append("missing_fixed_campaign_quests")
        missed_other = ", ".join(f"{q.act} {q.area}: {q.source} ({q.reward})" for q in other_fixed)
        warns.append(
            loc(
                f"Missing fixed permanent campaign stat reward(s): {missed_other}.",
                f"缺少固定剧情永久属性奖励：{missed_other}。",
            )
        )

    # 4. Permanent Campaign Passive Skill Points (12x +2 = +24 Weapon Set Passive Skill Points)
    campaign_pts = int(catalog["total_skill_points"])
    expected_passives = max(0, sust_stats.level - 1) + campaign_pts
    used_passives: int | None = None
    if isinstance(char_info, Mapping) and isinstance(char_info.get("passivePointsUsed"), int):
        used_passives = int(char_info["passivePointsUsed"])
    elif sust_stats.allocated_nodes >= 0:
        used_passives = int(sust_stats.allocated_nodes)

    if used_passives is not None and (expected_passives - used_passives) >= 2:
        missing_pts = expected_passives - used_passives
        codes.append("missing_campaign_passive_points")
        book_names = ", ".join(
            f"{q['act_label']} {q['source']}" for q in catalog["skill_point_quests"][:6]
        )
        more_books = (
            f" (+{len(catalog['skill_point_quests']) - 6} more)"
            if len(catalog["skill_point_quests"]) > 6
            else ""
        )
        warns.append(
            loc(
                f"Passive skill points allocated ({used_passives}/{expected_passives} expected for "
                f"Lv{sust_stats.level} + {campaign_pts} campaign quest points) — missing "
                f"{missing_pts} point(s). Verify +2 campaign skill-point books "
                f"({book_names}{more_books}).",
                f"已分配天赋点偏低（{used_passives}/{expected_passives}，"
                f"含 Lv{sust_stats.level} 升级与 +{campaign_pts} 剧情任务点），"
                f"缺少 {missing_pts} 点——请核对 +2 剧情技能书任务（{book_names}{more_books}）。",
            )
        )

    if any(re.match(r"(?:Act\s*)?[56]\b", q.act, re.I) for q in effective_unselected):
        warns.append(
            loc(
                "Check Acts 5–6 for these rewards. The Interludes were removed in 1.0.",
                "请核对第 5–6 章的奖励，1.0 已移除旧过渡章节。",
            )
        )
    return codes, warns
