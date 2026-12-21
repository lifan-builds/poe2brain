# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from poe2brain.models.builds import BuildStats, CampaignSettings
from poe2brain.pob.slim import _has_passive_name, compute_empty_slots_summary


def _active_skill_names(
    skills_block: Mapping[str, Any] | None, calculated_group: int | None
) -> tuple[str | None, str | None, list[str]]:
    if not isinstance(skills_block, Mapping):
        return None, None, []
    main_skill: str | None = None
    source_skill: str | None = None
    source_group = skills_block.get("sourceSocketGroup")
    names: list[str] = []
    for grp in skills_block.get("socketGroups") or []:
        if not isinstance(grp, Mapping):
            continue
        act_name = grp.get("mainActiveSkillName")
        if isinstance(act_name, str) and act_name:
            group_names = [act_name]
        else:
            group_names = [
                gem["name"]
                for gem in grp.get("gems") or []
                if isinstance(gem, Mapping)
                and gem.get("enabled", True)
                and not gem.get("isSupport")
                and isinstance(gem.get("name"), str)
            ]
        if not group_names:
            continue
        if source_group is not None and grp.get("index") == source_group:
            source_skill = group_names[0]
        if grp.get("enabled", True):
            for name in group_names:
                if name not in names:
                    names.append(name)
            if grp.get("index") == calculated_group:
                main_skill = group_names[0]
    return main_skill, source_skill, names


def _parse_int_stat(val: Any, default: int = 0) -> int:
    if isinstance(val, bool):
        return default
    if isinstance(val, (int, float)):
        return int(round(float(val)))
    if isinstance(val, str):
        cleaned = re.sub(r"\^x[0-9A-Fa-f]{6}|\^\d", "", val)
        m = re.search(r"-?\d+", cleaned)
        if m:
            return int(m.group(0))
    return default


def _parse_resist_overcap(
    stats_dict: Mapping[str, Any],
    elem: str,
) -> float | None:
    snake_key = f"{elem.lower()}_resist_overcap"
    lua_key = f"{elem}ResistOverCap"
    raw_val = stats_dict.get(snake_key)
    if raw_val is None:
        raw_val = stats_dict.get(lua_key)
    if isinstance(raw_val, (int, float)) and not isinstance(raw_val, bool):
        return round(float(raw_val), 1)
    total_raw = stats_dict.get(f"{elem}ResistTotal")
    cap_raw = stats_dict.get(f"{elem}ResistMax")
    if (
        isinstance(total_raw, (int, float))
        and not isinstance(total_raw, bool)
        and isinstance(cap_raw, (int, float))
        and not isinstance(cap_raw, bool)
    ):
        return round(max(0.0, float(total_raw) - float(cap_raw)), 1)
    return None


# PoB2 ConfigOptions.lua "Elemental Resistance penalty" (default: Endgame).
RESISTANCE_PENALTY_LABELS = {
    0: "Act 1 (0%)",
    -10: "Act 2 (-10%)",
    -20: "Act 3 (-20%)",
    -30: "Act 4 (-30%)",
    -40: "Act 5 (-40%)",
    -50: "Act 6 (-50%)",
    -60: "Endgame (-60%)",
}
ENDGAME_RESISTANCE_PENALTY = -60
# Matches CAMPAIGN_DONE_LEVEL in pob/lua/modules/helpers.lua: from here on the campaign is done.
CAMPAIGN_DONE_LEVEL = 65


def _campaign_settings(
    config: Mapping[str, Any] | None, level: int
) -> tuple[CampaignSettings | None, str | None]:
    """Report the act penalty and quest rewards of a campaign character, with a warning when
    it still carries the Endgame penalty (resistances then read 10-60 points too low)."""
    if level >= CAMPAIGN_DONE_LEVEL or not isinstance(config, Mapping):
        return None, None
    cfg_input = config.get("input") if isinstance(config.get("input"), Mapping) else {}
    try:
        penalty = int(float(cfg_input.get("resistancePenalty")))
    except (TypeError, ValueError):
        penalty = ENDGAME_RESISTANCE_PENALTY
    label = RESISTANCE_PENALTY_LABELS.get(penalty, f"{penalty}%")
    taken: list[str] = []
    not_taken: list[str] = []
    for quest in config.get("questRewards") or []:
        if not isinstance(quest, Mapping):
            continue
        place = f"{quest.get('act') or ''} {quest.get('area') or ''}".strip()
        name = f"{place}: {quest.get('source') or ''}".strip(": ")
        if "qimah" in name.lower():
            continue  # Removed in 1.0 (same exclusion as pob/audit_campaign.py).
        if quest.get("selected"):
            taken.append(f"{name} ({' '.join(str(quest.get('reward') or '').split())})")
        elif quest.get("kind") == "choice":
            options = " / ".join(" ".join(str(o).split()) for o in quest.get("options") or [])
            not_taken.append(f"{name} (one of: {options})" if options else name)
        else:
            not_taken.append(f"{name} ({' '.join(str(quest.get('reward') or '').split())})")
    warning = None
    if penalty == ENDGAME_RESISTANCE_PENALTY:
        warning = (
            f"campaign_resistance_penalty: Level {level} character with the {label} "
            "resistance penalty. GGG's character data has no campaign progress, so a "
            "character still in the campaign shows resistances lower than in game. In PoB2 "
            "Configuration pick the Elemental Resistance penalty that matches the in-game "
            "character sheet and tick only the quest rewards the character has finished."
        )
    settings = CampaignSettings(
        resistance_penalty=penalty,
        resistance_penalty_label=label,
        quest_rewards_set=taken,
        quest_rewards_not_set=not_taken,
    )
    return settings, warning


def _to_build_stats(
    stats_dict: Mapping[str, Any],
    *,
    character: Mapping[str, Any] | None = None,
    skills: Mapping[str, Any] | None = None,
    tree: Mapping[str, Any] | None = None,
    config: Mapping[str, Any] | None = None,
    items: Sequence[Any] | Mapping[str, Any] | None = None,
    unmodeled_1_0_elements: Sequence[str] | None = None,
    renamed_gems_1_0: Sequence[str] | None = None,
    quality_clamped_items: Sequence[Mapping[str, Any]] | None = None,
) -> BuildStats:
    calc_skill_group = stats_dict.get(
        "CalculatedSkillGroup", stats_dict.get("calculated_skill_group")
    )
    main_skill, source_skill, active_skills = _active_skill_names(skills, calc_skill_group)
    alloc_count = 0
    if isinstance(tree, Mapping) and isinstance(tree.get("allocatedCount"), int):
        alloc_count = int(tree["allocatedCount"])
    elif isinstance(character, Mapping) and isinstance(character.get("passivePointsUsed"), int):
        alloc_count = int(character["passivePointsUsed"])

    keystones: list[str] = []
    notables: list[str] = []
    ascendancy_notables: list[str] = []
    if isinstance(tree, Mapping):
        notables = list(dict.fromkeys(n["name"] for n in tree.get("notables", []) if n.get("name")))
        ascendancy_notables = list(
            dict.fromkeys(
                n["name"]
                for n in tree.get("ascendancyNodes", [])
                if n.get("name")
                and (
                    n.get("type") == "Notable"
                    or n.get("isMultipleChoiceOption")
                    or n.get("isMultipleChoiceVariant")
                )
            )
        )
        for ks in tree.get("keystones") or []:
            if isinstance(ks, Mapping) and ks.get("name"):
                ks_name = str(ks["name"])
                if ks_name not in keystones:
                    keystones.append(ks_name)
    if stats_dict.get("ChaosInoculation") is True and "Chaos Inoculation" not in keystones:
        keystones.append("Chaos Inoculation")

    deflect_val = float(
        stats_dict.get(
            "deflect_chance",
            stats_dict.get(
                "deflection_chance",
                stats_dict.get("DeflectChance", stats_dict.get("Deflection", 0.0)),
            ),
        )
        or 0.0
    )
    block = float(stats_dict.get("block_chance", stats_dict.get("BlockChance", 0.0)))
    eff_block = float(
        stats_dict.get(
            "effective_block_chance",
            stats_dict.get("EffectiveBlockChance", block),
        )
        or 0.0
    )
    block_max = float(
        stats_dict.get("block_chance_max", stats_dict.get("BlockChanceMax", 50.0)) or 50.0
    )

    full_dps = float(stats_dict.get("FullDPS", stats_dict.get("full_dps", 0.0)) or 0.0)
    total_dps = float(stats_dict.get("TotalDPS", stats_dict.get("total_dps", 0.0)) or 0.0)
    comb_dps = float(stats_dict.get("CombinedDPS", stats_dict.get("combined_dps", 0.0)) or 0.0)
    eff_dps = float(
        stats_dict.get("EffectiveDPS", stats_dict.get("effective_dps", 0.0))
        or (full_dps if full_dps > 0 else (comb_dps if comb_dps > 0 else total_dps))
    )

    life_val = float(stats_dict.get("Life", stats_dict.get("life", 0.0)) or 0.0)
    raw_life_unres = stats_dict.get("LifeUnreserved", stats_dict.get("life_unreserved"))
    life_unres = life_val if raw_life_unres is None else float(raw_life_unres)
    es_val = float(stats_dict.get("EnergyShield", stats_dict.get("energy_shield", 0.0)) or 0.0)
    mana_val = float(stats_dict.get("Mana", stats_dict.get("mana", 0.0)) or 0.0)
    raw_mana_unres = stats_dict.get("ManaUnreserved", stats_dict.get("mana_unreserved"))
    mana_unres = mana_val if raw_mana_unres is None else float(raw_mana_unres)
    mana_regen = float(
        stats_dict.get("ManaRegenRecovery", stats_dict.get("mana_regen", 0.0)) or 0.0
    )
    mana_cost = float(stats_dict.get("ManaCost", stats_dict.get("mana_cost", 0.0)) or 0.0)
    mana_ps_cost = float(
        stats_dict.get("ManaPerSecondCost", stats_dict.get("mana_per_second_cost", 0.0)) or 0.0
    )
    es_protects_mana = bool(stats_dict.get("EnergyShieldProtectsMana"))
    payable_pool = mana_unres + (es_val if es_protects_mana else 0.0)
    mana_warn = bool(stats_dict.get("ManaCostWarning"))
    mana_payable = (mana_cost <= 0.0) or ((payable_pool >= mana_cost) and not mana_warn)
    is_totem_cast = (
        float(stats_dict.get("ActiveTotemLimit") or 0.0) > 0.0
        and float(stats_dict.get("TotemPlacementTime") or 0.0) > 0.0
    )
    mana_sustainable = mana_payable and (
        is_totem_cast or mana_ps_cost <= 0.0 or mana_regen >= mana_ps_cost
    )

    str_tot = _parse_int_stat(stats_dict.get("Str", stats_dict.get("str_total", 0)))
    dex_tot = _parse_int_stat(stats_dict.get("Dex", stats_dict.get("dex_total", 0)))
    int_tot = _parse_int_stat(stats_dict.get("Int", stats_dict.get("int_total", 0)))
    req_str = _parse_int_stat(
        stats_dict.get("ReqStr", stats_dict.get("ReqStrString", stats_dict.get("req_str", 0)))
    )
    req_dex = _parse_int_stat(
        stats_dict.get("ReqDex", stats_dict.get("ReqDexString", stats_dict.get("req_dex", 0)))
    )
    req_int = _parse_int_stat(
        stats_dict.get("ReqInt", stats_dict.get("ReqIntString", stats_dict.get("req_int", 0)))
    )
    attrs_met = (str_tot >= req_str) and (dex_tot >= req_dex) and (int_tot >= req_int)

    chaos_immune = (stats_dict.get("ChaosInoculation") is True) or (
        "Chaos Inoculation" in keystones
    )
    ms_mod = float(
        stats_dict.get(
            "movement_speed_mod",
            stats_dict.get(
                "EffectiveMovementSpeedMod",
                stats_dict.get("MovementSpeedMod", 1.0),
            ),
        )
        or 1.0
    )
    ms_skill = float(
        stats_dict.get(
            "movement_speed_while_using_skill",
            stats_dict.get("MovementSpeedWhileUsingSkill", 0.0),
        )
        or 0.0
    )
    atk_cast_spd = float(stats_dict.get("attack_cast_speed", stats_dict.get("Speed", 0.0)) or 0.0)
    crit_ch = float(stats_dict.get("crit_chance", stats_dict.get("CritChance", 0.0)) or 0.0)
    crit_mult = float(
        stats_dict.get("crit_multiplier", stats_dict.get("CritMultiplier", 0.0)) or 0.0
    )
    raw_iir_mod = stats_dict.get("EffectiveLootRarityMod")
    if "item_rarity_pct" in stats_dict and stats_dict["item_rarity_pct"] is not None:
        iir_pct = float(stats_dict["item_rarity_pct"])
    elif raw_iir_mod is not None and float(raw_iir_mod) != 0.0:
        iir_pct = (float(raw_iir_mod) - 1.0) * 100.0
    else:
        iir_pct = 0.0

    unresolved_eq = [str(x) for x in ((skills or {}).get("unresolvedEquipment") or [])]
    unresolved_sk = [str(x) for x in ((skills or {}).get("unresolvedSkills") or [])]
    unplaced_chakra = [str(x) for x in ((skills or {}).get("unplacedChakraRunes") or [])]
    filled_chakra = int((skills or {}).get("filledChakraSlots") or 0)
    empty_chakra = int((skills or {}).get("emptyChakraSlots") or 0)
    ambiguous_grants = [str(x) for x in ((skills or {}).get("ambiguousGrantedSkills") or [])]
    import_warnings: list[str] = []
    if unresolved_eq:
        import_warnings.append(
            f"Planner slots without full PoB item text ({', '.join(unresolved_eq)}) were left "
            "empty; passives, skills, and valid equipment are loaded."
        )
    if unresolved_sk:
        sk_list = ", ".join(unresolved_sk)
        import_warnings.append(
            f"Unrecognized skill/support gem(s) skipped during import ({sk_list}); "
            "verify gem names/tiers via 'poe2 wiki search'."
        )
    if unplaced_chakra:
        import_warnings.append(
            f"Chakra runes without slot coordinates ({', '.join(unplaced_chakra)}) have "
            "slot-dependent effects or exceed open Chakra slots and were omitted from stats."
        )
    elif empty_chakra > 0 and filled_chakra == 0 and "Runic Meridians" in ascendancy_notables:
        import_warnings.append(
            f"Runic Meridians unlocks {empty_chakra} body-tattoo Rune sockets, all currently "
            "empty (external/WeGame share APIs often omit tattooed body runes, causing lower "
            "ES/Evasion/Recharge/Move Speed than in-game)."
        )
    if ambiguous_grants:
        import_warnings.append(
            f"Skill(s) {', '.join(ambiguous_grants)} appear on equipped item/passive grants and "
            "as standalone socket groups — both remain enabled (check for duplicate Spirit "
            "reservation if you only use the item-granted version)."
        )

    raw_unmodeled_1_0 = (
        unmodeled_1_0_elements
        if unmodeled_1_0_elements is not None
        else (
            stats_dict.get("unmodeled10Elements")
            or stats_dict.get("unmodeled_1_0_elements")
            or ()
        )
    )
    unmodeled_1_0 = list(
        dict.fromkeys(str(x).strip() for x in raw_unmodeled_1_0 if str(x).strip())
    )
    if unmodeled_1_0:
        import_warnings.append(
            "unmodeled_1_0_elements: Build contains PoE2 1.0.0 element(s) not yet natively modeled "
            f"in upstream PoB2 data ({', '.join(unmodeled_1_0[:8])})."
        )
    raw_renamed_1_0 = (
        renamed_gems_1_0
        if renamed_gems_1_0 is not None
        else (stats_dict.get("renamedGems10") or stats_dict.get("renamed_gems_1_0") or ())
    )
    renamed_1_0 = list(dict.fromkeys(str(x).strip() for x in raw_renamed_1_0 if str(x).strip()))
    if renamed_1_0:
        import_warnings.append(
            "renamed_1_0_gems: Mapped 1.0 renamed gem(s) to upstream PoB2 legacy equivalents "
            f"({', '.join(renamed_1_0[:8])})."
        )
    clamped_items = [
        c for c in (quality_clamped_items or ()) if isinstance(c, Mapping)
    ]
    if clamped_items:
        clamped_desc = ", ".join(
            f"{c.get('slot', 'Item')} ({c.get('originalQuality')}%->{c.get('clampedQuality', 50)}%)"
            for c in clamped_items[:6]
        )
        import_warnings.append(
            f"quality_cap_50: 1.0 overlay clamped item quality > 50% down to 50% ({clamped_desc})."
        )

    source_skill_group = skills.get("sourceSocketGroup") if isinstance(skills, Mapping) else None
    skill_group_confirmed = bool(skills and skills.get("skillGroupConfirmed"))
    resolved_main_skill = stats_dict.get("CalculatedSkillName") or main_skill
    if (
        not skill_group_confirmed
        and source_skill_group is not None
        and calc_skill_group is not None
        and source_skill_group != calc_skill_group
    ):
        import_warnings.append(
            f"skill_group_mismatch: Saved build selected skill group #{source_skill_group} "
            f"({source_skill}), while PoB2 calculated group #{calc_skill_group} "
            f"({resolved_main_skill}). Confirm the intended skill with skill_group=<N>."
        )

    if isinstance(config, Mapping):
        if warning := config.get("campaignRewardWarning"):
            import_warnings.append(warning)
        cfg_input = config.get("input") if isinstance(config.get("input"), Mapping) else config
        enemy_boss = cfg_input.get("enemyIsBoss")
        custom_mods = str(config.get("customMods") or cfg_input.get("customMods") or "").strip()
        dewater_reasons: list[str] = []
        if enemy_boss not in ("Pinnacle", "Uber"):
            boss_lbl = str(enemy_boss) if enemy_boss else "None"
            dewater_reasons.append(f"enemyIsBoss={boss_lbl!r}")
        if custom_mods:
            dewater_reasons.append("non-empty customMods")
        if dewater_reasons:
            import_warnings.append(
                f"dewater_recommended: Build config has {', '.join(dewater_reasons)} — "
                "run poe2_pob_audit / audit_build for sustainable Pinnacle Boss numbers."
            )

    resolved_items: Sequence[Any] | Mapping[str, Any] | None = items
    if resolved_items is None:
        if "equipped_items" in stats_dict:
            resolved_items = stats_dict["equipped_items"]
        elif "items" in stats_dict:
            resolved_items = stats_dict["items"]

    asc_name = (
        character.get("ascendancyName") or character.get("ascendancy_name")
        if isinstance(character, Mapping)
        else stats_dict.get("ascendancy_name")
    )
    empty_slots_summary: str | None = None
    if resolved_items is not None:
        passive_pool: list[Any] = [*keystones, *notables, *ascendancy_notables]
        for pkey in ("keystones", "notables", "ascendancy_notables"):
            extra = stats_dict.get(pkey)
            if isinstance(extra, Sequence) and not isinstance(extra, (str, bytes)):
                passive_pool.extend(extra)
        has_giants_blood = _has_passive_name(passive_pool, "giants blood")
        is_ritualist = (
            str(asc_name or "").strip().lower() == "ritualist"
            or _has_passive_name(passive_pool, "unfurled finger")
        )
        empty_slots_summary = compute_empty_slots_summary(
            resolved_items,
            has_giants_blood=has_giants_blood,
            is_ritualist=is_ritualist,
        ).summary
    elif isinstance(stats_dict.get("empty_slots_summary"), str):
        empty_slots_summary = stats_dict["empty_slots_summary"]

    payload: dict[str, Any] = {
        **dict(stats_dict),
        "fire_resist_overcap": _parse_resist_overcap(stats_dict, "Fire"),
        "cold_resist_overcap": _parse_resist_overcap(stats_dict, "Cold"),
        "lightning_resist_overcap": _parse_resist_overcap(stats_dict, "Lightning"),
        "chaos_resist_overcap": _parse_resist_overcap(stats_dict, "Chaos"),
        "chaos_immune": chaos_immune,
        "movement_speed_mod": round(ms_mod, 4),
        "movement_speed_while_using_skill": round(ms_skill, 4),
        "item_rarity_pct": round(iir_pct, 1),
        "attack_cast_speed": round(atk_cast_spd, 4),
        "crit_chance": round(crit_ch, 2),
        "crit_multiplier": round(crit_mult, 4),
        "class_name": character.get("className") if isinstance(character, Mapping) else None,
        "ascendancy_name": (
            character.get("ascendancyName") if isinstance(character, Mapping) else None
        ),
        "level": int(character.get("level", 1)) if isinstance(character, Mapping) else 1,
        "main_skill": resolved_main_skill,
        "source_skill_group": source_skill_group,
        "source_main_skill": source_skill,
        "skill_group_confirmed": skill_group_confirmed,
        "skill_groups": {
            group["index"]: group["mainActiveSkillName"]
            for group in (skills or {}).get("socketGroups", [])
            if group.get("enabled", True) and group.get("mainActiveSkillName")
        },
        "item_tab_weapon_set": skills.get("itemTabWeaponSet") if skills else None,
        "combined_dps": comb_dps,
        "effective_dps": eff_dps,
        "life_unreserved": life_unres,
        "mana_unreserved": mana_unres,
        "mana_regen": mana_regen,
        "mana_cost": mana_cost,
        "mana_per_second_cost": mana_ps_cost,
        "mana_net_sustain": round(mana_regen - mana_ps_cost, 2),
        "mana_payable": mana_payable,
        "mana_sustainable": mana_sustainable,
        "spirit_total": int(round(float(stats_dict.get("Spirit", 0) or 0))),
        "spirit_reserved": int(round(float(stats_dict.get("SpiritReserved", 0) or 0))),
        "spirit_unreserved": int(round(float(stats_dict.get("SpiritUnreserved", 0) or 0))),
        "block_chance": block,
        "effective_block_chance": eff_block,
        "block_chance_max": block_max,
        "deflection_chance": deflect_val,
        "deflect_chance": deflect_val,
        "str_total": str_tot,
        "dex_total": dex_tot,
        "int_total": int_tot,
        "req_str": req_str,
        "req_dex": req_dex,
        "req_int": req_int,
        "attributes_met": attrs_met,
        "allocated_nodes": alloc_count,
        "active_skills": active_skills,
        "keystones": keystones,
        "notables": notables,
        "ascendancy_notables": ascendancy_notables,
        "unresolved_equipment_slots": unresolved_eq,
        "unmodeled_1_0_elements": unmodeled_1_0,
        "import_warnings": import_warnings,
        "empty_slots_summary": empty_slots_summary,
    }
    campaign, campaign_warning = _campaign_settings(config, int(payload["level"]))
    if campaign is not None:
        payload["campaign"] = campaign
    if campaign_warning:
        import_warnings.append(campaign_warning)
    return BuildStats.model_validate(payload)


def _spirit_reading(stats: BuildStats) -> str:
    return (
        f"Weapon Set {stats.weapon_set}: {stats.spirit_reserved}/{stats.spirit_total} "
        f"Spirit reserved ({stats.spirit_unreserved:+d} free)"
    )


def _elemental_resistances(stats: BuildStats) -> dict[str, tuple[float, float]]:
    return {
        "Fire": (stats.fire_resist, stats.missing_fire_resist),
        "Cold": (stats.cold_resist, stats.missing_cold_resist),
        "Lightning": (stats.lightning_resist, stats.missing_lightning_resist),
    }
