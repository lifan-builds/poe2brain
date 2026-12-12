# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from poe2brain.models.builds import (
    BuildStats,
    SkillWeaponSetBinding,
    SpiritReservationEntry,
    WeaponSwapAudit,
    normalize_weapon_set_label,
    weapon_set_includes,
    weapon_sets_overlap,
)
from poe2brain.pob.spirit.optimizer import _stats_by_weapon_set
from poe2brain.pob.stats import _elemental_resistances, _spirit_reading, _to_build_stats


def _format_spirit_breakdown_entry(entry: Mapping[str, Any]) -> str:
    label = str(entry.get("label") or entry.get("skillName") or "Unknown")
    flat = int(round(float(entry.get("flatReserved") or 0)))
    pct = round(float(entry.get("percentReserved") or 0.0), 2)
    sup = int(round(float(entry.get("supportFlatReserved") or 0)))
    total = int(round(float(entry.get("totalReserved", entry.get("reserved", 0)) or 0)))
    item_granted = bool(entry.get("itemGranted")) or bool(entry.get("sourceItemName"))
    no_res = bool(entry.get("noReservation"))

    parts: list[str] = []
    if pct > 0.0:
        parts.append(f"{pct:g}%")
    if flat > 0:
        parts.append(str(flat))
    elif (item_granted or no_res) and pct == 0.0:
        parts.append("0 base, item-granted")
    if sup > 0:
        parts.append(f"+{sup} sup")
    if parts and (sup > 0 or pct > 0.0 or item_granted or no_res):
        detail = " ".join(parts)
        return f"{label} ({detail} = {total})" if total > 0 else f"{label} ({detail})"
    return f"{label} ({total})"


def _detect_duplicate_item_granted_spirit_groups(
    spirit_breakdown: Sequence[Any],
    spirit_reservations: Sequence[SpiritReservationEntry],
) -> list[dict[str, Any]]:
    """Detect manual Spirit skill groups duplicating an active item-granted copy."""
    rows: list[dict[str, Any]] = []
    if spirit_breakdown:
        for b in spirit_breakdown:
            if not isinstance(b, Mapping):
                continue
            lbl = str(b.get("label") or b.get("skillName") or "").strip()
            if not lbl:
                continue
            rows.append(
                {
                    "skill_name": lbl,
                    "group_index": b.get("groupIndex"),
                    "slot_name": b.get("slotName"),
                    "source_item_name": b.get("sourceItemName"),
                    "weapon_set": str(b.get("weaponSet") or "Both"),
                    "item_granted": bool(b.get("itemGranted")) or bool(b.get("sourceItemName")),
                    "no_reservation": bool(b.get("noReservation")),
                    "flat_reserved": int(round(float(b.get("flatReserved") or 0))),
                    "support_flat_reserved": int(round(float(b.get("supportFlatReserved") or 0))),
                    "total_reserved": int(round(float(b.get("totalReserved") or 0))),
                }
            )
    else:
        for sr in spirit_reservations:
            if not sr.enabled:
                continue
            rows.append(
                {
                    "skill_name": sr.skill_name,
                    "group_index": sr.group_index,
                    "slot_name": None,
                    "source_item_name": sr.source_item_name,
                    "weapon_set": sr.weapon_set,
                    "item_granted": sr.source_item_name is not None,
                    "no_reservation": sr.source_item_name is not None and sr.base_flat == 0.0,
                    "flat_reserved": int(round(sr.base_flat)),
                    "support_flat_reserved": max(0, sr.reserved - int(round(sr.base_flat))),
                    "total_reserved": sr.reserved,
                }
            )

    grants_by_skill: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if row["item_granted"] or row["no_reservation"]:
            grants_by_skill.setdefault(row["skill_name"].lower(), []).append(row)

    duplicates: list[dict[str, Any]] = []
    seen_manual: set[tuple[str, Any]] = set()
    for row in rows:
        if row["item_granted"] or row["no_reservation"] or row["total_reserved"] <= 0:
            continue
        low = row["skill_name"].lower()
        matching_grants = grants_by_skill.get(low) or []
        for grant in matching_grants:
            ws_a, ws_b = row["weapon_set"], grant["weapon_set"]
            if weapon_sets_overlap(ws_a, ws_b):
                sig = (low, row["group_index"])
                if sig not in seen_manual:
                    seen_manual.add(sig)
                    duplicates.append(
                        {
                            "skill_name": row["skill_name"],
                            "manual_group": row["group_index"],
                            "manual_total": row["total_reserved"],
                            "manual_flat": row["flat_reserved"],
                            "manual_support_flat": row["support_flat_reserved"],
                            "grant_group": grant["group_index"],
                            "grant_source": (
                                grant["source_item_name"] or grant["slot_name"] or "equipped item"
                            ),
                        }
                    )
                break
    return duplicates


def _resolve_audit_ws2_flags(
    sust_stats_raw: Mapping[str, Any],
    ws_raw: Mapping[str, Any],
    items: Sequence[Mapping[str, Any]],
    skills_info: Mapping[str, Any] | None,
) -> tuple[bool, bool]:
    if "ws2Populated" in sust_stats_raw or "ws2TreeConfigured" in sust_stats_raw:
        ws2_pop = bool(sust_stats_raw.get("ws2Populated"))
        ws2_tree = (not ws2_pop) and bool(sust_stats_raw.get("ws2TreeConfigured"))
        return ws2_pop, ws2_tree
    if "ws2Populated" in ws_raw or "ws2TreeConfigured" in ws_raw:
        ws2_pop = bool(ws_raw.get("ws2Populated"))
        ws2_tree = (not ws2_pop) and bool(ws_raw.get("ws2TreeConfigured"))
        return ws2_pop, ws2_tree

    has_swap_weapon = any(
        isinstance(it, Mapping)
        and str(it.get("slot") or "")
        in ("Weapon 1 Swap", "Weapon 2 Swap", "Weapon 1 Set 3", "Weapon 2 Set 3")
        for it in items
    )
    has_ws2_skill = False
    if isinstance(skills_info, Mapping):
        for sg in skills_info.get("socketGroups") or ():
            if not isinstance(sg, Mapping) or not sg.get("enabled", True):
                continue
            is_ws2_only = (
                normalize_weapon_set_label(sg.get("weaponSet")) in ("Set 2", "Set 3", "Set 2+3")
                or (sg.get("weaponSet1") is False and sg.get("weaponSet2", True) is not False)
                or str(sg.get("slot") or "")
                in ("Weapon 1 Swap", "Weapon 2 Swap", "Weapon 1 Set 3", "Weapon 2 Set 3")
            )
            if not is_ws2_only:
                continue
            gems = sg.get("gems") or ()
            if sg.get("mainActiveSkillName") or any(
                isinstance(g, Mapping) and g.get("enabled", True) and not g.get("isSupport")
                for g in gems
            ):
                has_ws2_skill = True
                break
    has_ws2_tree = (
        int(ws_raw.get("weaponSet2Passives") or 0) > 0
        or int(ws_raw.get("weaponSet3Passives") or 0) > 0
    )
    ws2_pop = has_swap_weapon or has_ws2_skill
    ws2_tree = (not ws2_pop) and has_ws2_tree
    return ws2_pop, ws2_tree


def _reservation_details(
    skills_info: Mapping[str, Any], sust_stats_raw: Mapping[str, Any]
) -> tuple[list[SkillWeaponSetBinding], list[SpiritReservationEntry], list[Mapping[str, Any]]]:
    skill_weapon_sets: list[SkillWeaponSetBinding] = []
    for sg in skills_info.get("socketGroups") or []:
        if not sg.get("enabled", True):
            continue
        active_nm = sg.get("mainActiveSkillName")
        if not active_nm:
            gems_raw = sg.get("gems") or []
            active_nm = next(
                (
                    g.get("name")
                    for g in gems_raw
                    if g.get("enabled", True) and not g.get("isSupport")
                ),
                None,
            )
        if active_nm:
            skill_weapon_sets.append(
                SkillWeaponSetBinding(
                    group_index=int(sg.get("index") or 0),
                    skill_name=str(active_nm),
                    weapon_set=normalize_weapon_set_label(sg.get("weaponSet")),
                    weapon_set_locked=bool(sg.get("weaponSetLocked")),
                    slot=sg.get("slot") or None,
                    source_item_name=sg.get("sourceItemName") or None,
                    include_in_full_dps=bool(sg.get("includeInFullDPS")),
                )
            )

    spirit_breakdown_raw = (
        sust_stats_raw.get("spiritBreakdown")
        if isinstance(sust_stats_raw.get("spiritBreakdown"), list)
        else []
    )
    spirit_reservations: list[SpiritReservationEntry] = []
    for sr in skills_info.get("spiritReservations") or []:
        if not isinstance(sr, Mapping) or not sr.get("skillName"):
            continue
        spirit_reservations.append(
            SpiritReservationEntry(
                group_index=int(sr.get("groupIndex") or 0),
                skill_name=str(sr.get("skillName")),
                enabled=bool(sr.get("enabled", True)),
                weapon_set=normalize_weapon_set_label(sr.get("weaponSet")),
                active_in_weapon_set=bool(sr.get("activeInWeaponSet", True)),
                base_flat=round(float(sr.get("baseFlat") or 0.0), 2),
                base_percent=round(
                    float(sr.get("percentReserved", sr.get("basePercent", 0.0)) or 0.0), 2
                ),
                reserved=int(round(float(sr.get("totalReserved", sr.get("reserved", 0)) or 0))),
                source_item_name=sr.get("sourceItemName") or None,
            )
        )
    if not spirit_reservations and spirit_breakdown_raw:
        for sb in spirit_breakdown_raw:
            if not isinstance(sb, Mapping) or not sb.get("label"):
                continue
            spirit_reservations.append(
                SpiritReservationEntry(
                    group_index=int(sb.get("groupIndex") or 0),
                    skill_name=str(sb.get("label")),
                    enabled=True,
                    weapon_set=normalize_weapon_set_label(sb.get("weaponSet")),
                    active_in_weapon_set=True,
                    base_flat=round(float(sb.get("flatReserved") or 0.0), 2),
                    base_percent=round(float(sb.get("percentReserved") or 0.0), 2),
                    reserved=int(round(float(sb.get("totalReserved") or 0))),
                    source_item_name=sb.get("sourceItemName") or None,
                )
            )

    return skill_weapon_sets, spirit_reservations, spirit_breakdown_raw


def _alternate_build_stats(
    ws_raw: Mapping[str, Any],
    sust_stats: BuildStats,
    char_info: Mapping[str, Any] | None,
    skills_info: Mapping[str, Any],
    tree_info: Mapping[str, Any] | None,
) -> dict[int, BuildStats]:
    active = int(ws_raw.get("activeSet") or sust_stats.weapon_set or 1)
    rows = _stats_by_weapon_set(active, {}, ws_raw)
    del rows[active]
    primary = ws_raw.get("alternateSet")
    if primary and ws_raw.get("alternateStats"):
        rows.setdefault(primary, ws_raw["alternateStats"])
    return {
        number: _to_build_stats(
            {**rows[number], "CalculatedWeaponSet": number},
            character=char_info,
            skills=skills_info,
            tree=tree_info,
        )
        for number in sorted(rows, key=lambda n: n != primary)
    }


def _audit_spirit_reservations(
    sust_stats: BuildStats,
    alternates: Mapping[int, BuildStats],
    ws_raw: Mapping[str, Any],
    spirit_reservations: Sequence[SpiritReservationEntry],
    spirit_breakdown_raw: Sequence[Mapping[str, Any]],
    ws2_populated: bool,
    ws2_tree_configured: bool,
    warning_codes: list[str],
    warnings: list[str],
    _loc: Callable[[str, str], str],
) -> tuple[bool, set[int]]:
    active_set = int(ws_raw.get("activeSet") or sust_stats.weapon_set or 1)
    shared_labels = {
        normalize_weapon_set_label(b.get("weaponSet") or "Both")
        for b in spirit_breakdown_raw
        if int(round(float(b.get("totalReserved") or 0))) > 0
        or float(b.get("percentReserved") or 0.0) > 0.0
    } | {
        sr.weapon_set
        for sr in spirit_reservations
        if sr.enabled and (sr.reserved > 0 or sr.base_percent > 0.0)
    }
    shared_sets = {
        number
        for number in (1, 2, 3)
        if number != active_set
        and any(
            weapon_set_includes(label, active_set) and weapon_set_includes(label, number)
            for label in shared_labels
        )
    }
    is_dual_ws_spirit_overlap = False
    if sust_stats.spirit_calculated and sust_stats.spirit_unreserved < 0:
        readings = [_spirit_reading(sust_stats)]
        readings.extend(
            _spirit_reading(alt) for alt in alternates.values() if alt.spirit_calculated
        )
        if spirit_breakdown_raw:
            active_res = [
                _format_spirit_breakdown_entry(b)
                for b in spirit_breakdown_raw
                if isinstance(b, Mapping)
                and (
                    int(round(float(b.get("totalReserved") or 0))) > 0
                    or float(b.get("percentReserved") or 0.0) > 0.0
                )
            ]
        else:
            active_res = [
                f"{sr.skill_name} ({sr.reserved})"
                for sr in spirit_reservations
                if sr.enabled and sr.active_in_weapon_set and sr.reserved > 0
            ]
        res_detail = f" Active reservations: {', '.join(active_res)}." if active_res else ""
        alt_spirit_ok = any(
            alt.spirit_calculated and alt.spirit_unreserved >= 0 for alt in alternates.values()
        )
        if ws2_populated and (alt_spirit_ok or shared_sets):
            is_dual_ws_spirit_overlap = True
            warning_codes.append("spirit_dual_weapon_set_overlap")
            three_sets = 3 in alternates or active_set == 3
            set_advice = (
                "Assign persistent buffs separately for Weapon Sets 1, 2 and 3 in PoB2."
                if three_sets
                else "PoB2 defaults generic persistent auras/buffs to 'Both' "
                "weapon sets simultaneously — assign per-set buffs to Set 1 vs Set 2 in PoB2 "
                "rather than treating this as an impossible Spirit overload."
            )
            set_advice_zh = (
                "请在 PoB2 中为武器组 1、2、3 分别分配持续增益。"
                if three_sets
                else "PoB2 默认将通用光环同时计入两套武器组，"
                "请在 PoB2 中区分武器组 1 与武器组 2 分配。"
            )
            warnings.append(
                _loc(
                    f"Dual-weapon-set Spirit overlap on group #{sust_stats.calculated_skill_group} "
                    f"({sust_stats.main_skill}), "
                    + ". ".join(readings)
                    + f".{res_detail} {set_advice}",
                    f"双武器组精魂重叠：技能组 #{sust_stats.calculated_skill_group}"
                    f"（{sust_stats.main_skill}）精魂 {sust_stats.spirit_total}，"
                    f"保留 {sust_stats.spirit_reserved}，剩余 {sust_stats.spirit_unreserved:+d}。"
                    f"{set_advice_zh}",
                )
            )
        else:
            warning_codes.append("spirit_over_reserved")
            tree_only_note = (
                " Weapon Set 2 only has passive tree overrides (no swap gear or WS2-exclusive "
                "skills), so this is a real Spirit overload."
                if ws2_tree_configured
                else " Check which set and persistent buffs are toggled on in game."
            )
            tree_only_note_zh = (
                "武器组 2 仅有天赋差异（无副手切枪或专属技能），属于真实的精魂超载。"
                if ws2_tree_configured
                else "请核对游戏内当前武器组实际开启的持续技能。"
            )
            warnings.append(
                _loc(
                    f"PoB2 skill group #{sust_stats.calculated_skill_group} "
                    f"({sust_stats.main_skill}), "
                    + ". ".join(readings)
                    + f".{res_detail}{tree_only_note}",
                    f"精魂超额保留：技能组 #{sust_stats.calculated_skill_group}"
                    f"（{sust_stats.main_skill}）精魂 {sust_stats.spirit_total}，"
                    f"保留 {sust_stats.spirit_reserved}，剩余 {sust_stats.spirit_unreserved:+d}。"
                    f"{tree_only_note_zh}",
                )
            )
    if (
        ws_raw.get("hasWeaponSwap")
        and ws_raw.get("alternateSet")
        and ws_raw["alternateSet"] not in alternates
    ):
        warning_codes.append("weapon_swap_same_set")
        warnings.append(
            f"PoB2 kept skill group #{sust_stats.calculated_skill_group} on Weapon Set "
            f"{sust_stats.weapon_set}. No separate calculation for Weapon Set "
            f"{ws_raw['alternateSet']}."
        )
    return is_dual_ws_spirit_overlap, shared_sets


def _audit_weapon_swaps(
    sust_stats: BuildStats,
    alternates: Mapping[int, BuildStats],
    ws_raw: Mapping[str, Any],
    ws2_populated: bool,
    shared_sets: set[int],
    unknown_resists: set[str],
    warning_codes: list[str],
    warnings: list[str],
) -> WeaponSwapAudit | None:
    active_set = int(ws_raw.get("activeSet") or sust_stats.weapon_set or 1)
    primary: WeaponSwapAudit | None = None
    for number, alt_stats in alternates.items():
        swap_warns: list[str] = []
        if not alt_stats.attributes_met:
            swap_warns.append(
                f"Weapon Set {number} FAILS attribute requirements "
                f"(Str {alt_stats.str_total}/{alt_stats.req_str}, "
                f"Dex {alt_stats.dex_total}/{alt_stats.req_dex}, "
                f"Int {alt_stats.int_total}/{alt_stats.req_int}) — "
                "swapping silently disables gear/gems!"
            )
        if alt_stats.spirit_calculated and alt_stats.spirit_unreserved < 0:
            if (
                ws2_populated
                and sust_stats.spirit_calculated
                and sust_stats.spirit_unreserved >= 0
                and number in shared_sets
            ):
                warning_codes.append("spirit_dual_weapon_set_overlap")
                detail = (
                    "Check buffs shared with Weapon Set 3."
                    if 3 in (sust_stats.weapon_set, number)
                    else "PoB2 defaults generic persistent buffs to 'Both' weapon sets "
                    "simultaneously."
                )
                warnings.append(
                    f"Dual-weapon-set Spirit overlap on alternate Weapon Set "
                    f"{number}: {_spirit_reading(alt_stats)} — {detail}"
                )
            else:
                swap_warns.append(
                    f"PoB2 skill group #{alt_stats.calculated_skill_group} "
                    f"({alt_stats.main_skill}), {_spirit_reading(alt_stats)}. "
                    "Check which reservations are enabled on this set."
                )
        newly_uncapped = []
        alternate_resistances = _elemental_resistances(alt_stats)
        for rn, (base_r, base_missing) in _elemental_resistances(sust_stats).items():
            alt_r, alt_missing = alternate_resistances[rn]
            if (
                rn not in unknown_resists
                and base_missing == 0
                and alt_missing > 0
                and alt_r < base_r
            ):
                newly_uncapped.append(rn.lower())
                swap_warns.append(
                    f"Swapping to Weapon Set {number} "
                    f"uncaps {rn} Resistance ({base_r:g}% -> {alt_r:g}%)."
                )
        ehp_drop = (
            ((sust_stats.total_ehp - alt_stats.total_ehp) / sust_stats.total_ehp * 100.0)
            if sust_stats.total_ehp > 0
            else 0.0
        )
        if ehp_drop >= 20.0:
            swap_warns.append(
                f"Swapping to Weapon Set {number} cuts TotalEHP by "
                f"-{ehp_drop:.1f}% ({sust_stats.total_ehp:,.0f} -> {alt_stats.total_ehp:,.0f})."
            )
        warnings.extend(f"[WEAPON SWAP] {message}" for message in swap_warns)
        if primary is not None:
            primary.swap_warnings.extend(swap_warns)
            continue
        primary = WeaponSwapAudit(
            has_weapon_swap=True,
            active_set=active_set,
            alternate_set=number,
            alternate_skill_group=alt_stats.calculated_skill_group,
            alternate_main_skill=alt_stats.main_skill,
            weapon_set1_passives=int(ws_raw.get("weaponSet1Passives") or 0),
            weapon_set2_passives=int(ws_raw.get("weaponSet2Passives") or 0),
            weapon_set3_passives=int(ws_raw.get("weaponSet3Passives") or 0),
            alternate_full_dps=round(alt_stats.effective_dps, 2),
            alternate_total_ehp=round(alt_stats.total_ehp, 2),
            ehp_drop_pct=round(ehp_drop, 2),
            alternate_spirit_calculated=alt_stats.spirit_calculated,
            alternate_spirit_total=alt_stats.spirit_total,
            alternate_spirit_reserved=alt_stats.spirit_reserved,
            alternate_spirit_unreserved=alt_stats.spirit_unreserved,
            alternate_attributes_met=alt_stats.attributes_met,
            alternate_resists={
                "fire": round(alt_stats.fire_resist, 1),
                "cold": round(alt_stats.cold_resist, 1),
                "lightning": round(alt_stats.lightning_resist, 1),
                "chaos": round(alt_stats.chaos_resist, 1),
            },
            newly_uncapped_resists=newly_uncapped,
            swap_warnings=swap_warns,
        )
    if primary is None:
        return None
    return primary.model_copy(update={"stats_by_set": {active_set: sust_stats, **alternates}})
