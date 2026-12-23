# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, Any

from poe2brain.cli._fast_common import (
    _emit_fast_error_raw,
    _emit_fast_json_raw,
    _fast_attach_runtime_notices,
    _fast_default_daemon_socket_path_str,
    _fast_game_realm,
    _fast_is_valid_slot_name,
    _fast_preferred_lang,
    _fast_slots_dir,
    _truthy_env,
)
from poe2brain.pob.slots import ARMOUR_SLOTS, EQUIPMENT_SLOTS, WEAPON_SLOTS

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

def _fast_parse_int_stat(val: Any, default: int = 0) -> int:
    if isinstance(val, bool):
        return default
    if isinstance(val, (int, float)):
        return int(round(float(val)))
    if isinstance(val, str):
        import re

        cleaned = re.sub(r"\^x[0-9A-Fa-f]{6}|\^\d", "", val)
        m = re.search(r"-?\d+", cleaned)
        if m:
            return int(m.group(0))
    return default


def _fast_parse_resist_overcap(stats_dict: Mapping[str, Any], elem: str) -> float | None:
    raw_val = stats_dict.get(f"{elem.lower()}_resist_overcap")
    if raw_val is None:
        raw_val = stats_dict.get(f"{elem}ResistOverCap")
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


def _fast_active_skill_names(
    skills_block: Mapping[str, Any] | None, calculated_group: int | None
) -> tuple[str | None, str | None, list[str]]:
    if not isinstance(skills_block, dict):
        return None, None, []
    main_skill: str | None = None
    source_skill: str | None = None
    source_group = skills_block.get("sourceSocketGroup")
    names: list[str] = []
    for grp in skills_block.get("socketGroups") or []:
        if not isinstance(grp, dict):
            continue
        act_name = grp.get("mainActiveSkillName")
        if isinstance(act_name, str) and act_name:
            group_names = [act_name]
        else:
            group_names = [
                gem["name"]
                for gem in grp.get("gems") or []
                if isinstance(gem, dict)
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


def _fast_float(stats_dict: Mapping[str, Any], *keys: str, default: float = 0.0) -> float:
    for k in keys:
        if k in stats_dict and stats_dict[k] is not None:
            return float(stats_dict[k])
    return default


def _fast_opt_float(stats_dict: Mapping[str, Any], *keys: str) -> float | None:
    for k in keys:
        if k in stats_dict and stats_dict[k] is not None:
            return float(stats_dict[k])
    return None


def _fast_opt_int(stats_dict: Mapping[str, Any], *keys: str) -> int | None:
    for k in keys:
        if k in stats_dict and stats_dict[k] is not None:
            return int(stats_dict[k])
    return None


def _summary_to_build_stats_dict(summary: Mapping[str, Any], slot: str) -> dict[str, Any]:
    """Pure-stdlib exact parity port of `pob.stats._to_build_stats(...).model_dump(mode='json')`."""
    from poe2brain.pob.slim import _has_passive_name, compute_empty_slots_summary

    stats_dict: Mapping[str, Any] = summary.get("stats") or {}
    character: Mapping[str, Any] | None = summary.get("character")
    skills: Mapping[str, Any] | None = summary.get("skills")
    tree: Mapping[str, Any] | None = summary.get("tree")
    config: Mapping[str, Any] | None = summary.get("config")
    items: Sequence[Any] | Mapping[str, Any] | None = summary.get("items")

    calc_skill_group = _fast_opt_int(stats_dict, "calculated_skill_group", "CalculatedSkillGroup")
    main_skill, source_skill, active_skills = _fast_active_skill_names(skills, calc_skill_group)
    alloc_count = 0
    if isinstance(tree, dict) and isinstance(tree.get("allocatedCount"), int):
        alloc_count = int(tree["allocatedCount"])
    elif isinstance(character, dict) and isinstance(character.get("passivePointsUsed"), int):
        alloc_count = int(character["passivePointsUsed"])

    keystones: list[str] = []
    notables: list[str] = []
    ascendancy_notables: list[str] = []
    if isinstance(tree, dict):
        notables = list(dict.fromkeys(n["name"] for n in tree.get("notables", []) if n.get("name")))
        ascendancy_notables = list(
            dict.fromkeys(
                n["name"]
                for n in tree.get("ascendancyNodes", [])
                if n.get("name") and (n.get("type") == "Notable" or n.get("isMultipleChoiceOption"))
            )
        )
        for ks in tree.get("keystones") or []:
            if isinstance(ks, dict) and ks.get("name"):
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
    eff_block = float(
        stats_dict.get(
            "effective_block_chance",
            stats_dict.get("EffectiveBlockChance", stats_dict.get("BlockChance", 0.0)),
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
    life_unres = float(
        stats_dict.get("LifeUnreserved", stats_dict.get("life_unreserved", life_val)) or life_val
    )
    es_val = float(stats_dict.get("EnergyShield", stats_dict.get("energy_shield", 0.0)) or 0.0)
    mana_val = float(stats_dict.get("Mana", stats_dict.get("mana", 0.0)) or 0.0)
    mana_unres = float(
        stats_dict.get("ManaUnreserved", stats_dict.get("mana_unreserved", mana_val)) or mana_val
    )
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

    str_tot = _fast_parse_int_stat(stats_dict.get("Str", stats_dict.get("str_total", 0)))
    dex_tot = _fast_parse_int_stat(stats_dict.get("Dex", stats_dict.get("dex_total", 0)))
    int_tot = _fast_parse_int_stat(stats_dict.get("Int", stats_dict.get("int_total", 0)))
    req_str = _fast_parse_int_stat(
        stats_dict.get("ReqStr", stats_dict.get("ReqStrString", stats_dict.get("req_str", 0)))
    )
    req_dex = _fast_parse_int_stat(
        stats_dict.get("ReqDex", stats_dict.get("ReqDexString", stats_dict.get("req_dex", 0)))
    )
    req_int = _fast_parse_int_stat(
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

    source_skill_group = (
        int(skills["sourceSocketGroup"])
        if isinstance(skills, dict) and skills.get("sourceSocketGroup") is not None
        else None
    )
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

    if isinstance(config, dict):
        if warning := config.get("campaignRewardWarning"):
            import_warnings.append(warning)
        cfg_input = config.get("input") if isinstance(config.get("input"), dict) else config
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
        if isinstance(character, dict)
        else stats_dict.get("ascendancy_name")
    )
    empty_slots_summary: str | None = None
    if resolved_items is not None:
        passive_pool: list[Any] = [*keystones, *notables, *ascendancy_notables]
        for pkey in ("keystones", "notables", "ascendancy_notables"):
            extra = stats_dict.get(pkey)
            if isinstance(extra, (list, tuple)):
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

    eff_dps_src = stats_dict.get("effective_dps_source", stats_dict.get("EffectiveDPSSource"))
    if eff_dps_src not in ("full_dps", "player", "minion", "none", None):
        eff_dps_src = None

    skill_groups_json = {
        str(int(group["index"])): str(group["mainActiveSkillName"])
        for group in (skills or {}).get("socketGroups", [])
        if isinstance(group, dict)
        and group.get("enabled", True)
        and group.get("mainActiveSkillName")
        and group.get("index") is not None
    }

    return {
        "class_name": character.get("className") if isinstance(character, dict) else None,
        "ascendancy_name": (
            character.get("ascendancyName") if isinstance(character, dict) else None
        ),
        "level": int(character.get("level", 1)) if isinstance(character, dict) else 1,
        "main_skill": resolved_main_skill,
        "source_skill_group": source_skill_group,
        "source_main_skill": source_skill,
        "skill_group_confirmed": skill_group_confirmed,
        "skill_groups": skill_groups_json,
        "calculated_skill_group": calc_skill_group,
        "weapon_set": _fast_opt_int(stats_dict, "weapon_set", "CalculatedWeaponSet"),
        "item_tab_weapon_set": (
            int(skills["itemTabWeaponSet"])
            if isinstance(skills, dict) and skills.get("itemTabWeaponSet") is not None
            else None
        ),
        "stats_source": "pob2_calculation",
        "full_dps": full_dps,
        "total_dps": total_dps,
        "combined_dps": comb_dps,
        "effective_dps": eff_dps,
        "effective_dps_source": eff_dps_src,
        "player_skill_dps": _fast_opt_float(stats_dict, "player_skill_dps", "PlayerSkillDPS"),
        "minion_skill_dps": _fast_opt_float(stats_dict, "minion_skill_dps", "MinionSkillDPS"),
        "total_ehp": _fast_float(stats_dict, "total_ehp", "TotalEHP"),
        "life": life_val,
        "life_unreserved": life_unres,
        "life_regen": _fast_float(stats_dict, "life_regen", "LifeRegenRecovery"),
        "energy_shield": es_val,
        "es_recharge": _fast_float(stats_dict, "es_recharge", "EnergyShieldRecharge"),
        "mana": mana_val,
        "mana_unreserved": mana_unres,
        "mana_regen": mana_regen,
        "mana_cost": mana_cost,
        "mana_per_second_cost": mana_ps_cost,
        "mana_net_sustain": round(mana_regen - mana_ps_cost, 2),
        "mana_payable": mana_payable,
        "mana_sustainable": mana_sustainable,
        "spirit_calculated": bool(
            stats_dict.get("spirit_calculated", stats_dict.get("SpiritCalculated", False))
        ),
        "spirit_total": int(round(float(stats_dict.get("Spirit", 0) or 0))),
        "spirit_reserved": int(round(float(stats_dict.get("SpiritReserved", 0) or 0))),
        "spirit_unreserved": int(round(float(stats_dict.get("SpiritUnreserved", 0) or 0))),
        "fire_resist": _fast_float(stats_dict, "fire_resist", "FireResist"),
        "cold_resist": _fast_float(stats_dict, "cold_resist", "ColdResist"),
        "lightning_resist": _fast_float(stats_dict, "lightning_resist", "LightningResist"),
        "fire_resist_overcap": _fast_parse_resist_overcap(stats_dict, "Fire"),
        "cold_resist_overcap": _fast_parse_resist_overcap(stats_dict, "Cold"),
        "lightning_resist_overcap": _fast_parse_resist_overcap(stats_dict, "Lightning"),
        "missing_fire_resist": _fast_float(
            stats_dict, "missing_fire_resist", "MissingFireResist"
        ),
        "missing_cold_resist": _fast_float(
            stats_dict, "missing_cold_resist", "MissingColdResist"
        ),
        "missing_lightning_resist": _fast_float(
            stats_dict, "missing_lightning_resist", "MissingLightningResist"
        ),
        "chaos_resist": _fast_float(stats_dict, "chaos_resist", "ChaosResist"),
        "chaos_resist_overcap": _fast_parse_resist_overcap(stats_dict, "Chaos"),
        "chaos_immune": chaos_immune,
        "phys_max_hit": _fast_float(stats_dict, "phys_max_hit", "PhysicalMaximumHitTaken"),
        "fire_max_hit": _fast_float(stats_dict, "fire_max_hit", "FireMaximumHitTaken"),
        "cold_max_hit": _fast_float(stats_dict, "cold_max_hit", "ColdMaximumHitTaken"),
        "lightning_max_hit": _fast_float(
            stats_dict, "lightning_max_hit", "LightningMaximumHitTaken"
        ),
        "chaos_max_hit": _fast_float(stats_dict, "chaos_max_hit", "ChaosMaximumHitTaken"),
        "block_chance": eff_block,
        "effective_block_chance": eff_block,
        "block_chance_max": block_max,
        "spell_block_chance": _fast_float(
            stats_dict,
            "spell_block_chance",
            "EffectiveSpellBlockChance",
            "SpellBlockChance",
        ),
        "deflection_chance": deflect_val,
        "deflect_chance": deflect_val,
        "evade_chance": _fast_float(stats_dict, "evade_chance", "EvadeChance"),
        "evasion": _fast_float(stats_dict, "evasion", "Evasion"),
        "armour": _fast_float(stats_dict, "armour", "Armour"),
        "physical_damage_reduction": _fast_float(
            stats_dict, "physical_damage_reduction", "PhysicalDamageReduction"
        ),
        "str_total": str_tot,
        "dex_total": dex_tot,
        "int_total": int_tot,
        "req_str": req_str,
        "req_dex": req_dex,
        "req_int": req_int,
        "attributes_met": attrs_met,
        "movement_speed_mod": round(ms_mod, 4),
        "movement_speed_while_using_skill": round(ms_skill, 4),
        "item_rarity_pct": round(iir_pct, 1),
        "attack_cast_speed": round(atk_cast_spd, 4),
        "crit_chance": round(crit_ch, 2),
        "crit_multiplier": round(crit_mult, 4),
        "allocated_nodes": alloc_count,
        "active_skills": active_skills,
        "keystones": keystones,
        "notables": notables,
        "ascendancy_notables": ascendancy_notables,
        "unresolved_equipment_slots": unresolved_eq,
        "import_warnings": import_warnings,
        "empty_slots_summary": empty_slots_summary,
        "slot": slot,
    }


def _fast_pob_stats(
    rest: list[str],
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> int | None:
    """Sub-55ms AF_UNIX socket fast-path for `poe2 pob stats` hitting the warm daemon LRU."""
    if _fast_preferred_lang() != "en":
        return None

    slot = "main"
    json_output = False
    i = 0
    n = len(rest)
    while i < n:
        tok = rest[i]
        if tok == "--json":
            json_output = True
            i += 1
        elif tok == "--slot":
            if i + 1 >= n:
                return None
            slot = rest[i + 1]
            i += 2
        elif tok.startswith("--slot="):
            slot = tok.split("=", 1)[1]
            i += 1
        else:
            return None

    if not _fast_is_valid_slot_name(slot):
        return _emit_fast_error_raw(
            error_code="POE2_INVALID_SLOT",
            error_type="ValueError",
            message=f"Invalid PoB2 slot name {slot!r}.",
            hint="Use alphanumeric, dot, underscore, hyphen, or Unicode slot names.",
            json_output=json_output,
            compact=compact,
            full=full,
            fields_raw=fields_raw,
            json_out=json_out,
            max_bytes=max_bytes,
        )

    if os.path.isfile(os.path.join(_fast_slots_dir(), f"{slot}.source.json")):
        return None
    snap_path = os.path.join(_fast_slots_dir(), f"{slot}.xml")
    if not os.path.isfile(snap_path):
        return _emit_fast_error_raw(
            error_code="POE2_INVALID_SLOT",
            error_type="ValueError",
            message=(
                f"No PoB2 build loaded in slot {slot!r}. Load one first via "
                f"poe2_pob_load / 'poe2 pob load <code_url_or_file> --slot {slot}'."
            ),
            hint="Verify input parameters against 'poe2 wiki' or SKILL.md.",
            json_output=json_output,
            compact=compact,
            full=full,
            fields_raw=fields_raw,
            json_out=json_out,
            max_bytes=max_bytes,
        )

    if (
        not json_output
        and sys.stdin.isatty()
        and sys.stderr.isatty()
        and _fast_game_realm() is None
    ):
        return None

    if os.name == "nt":
        return None
    sock_path = _fast_default_daemon_socket_path_str()
    if not os.path.exists(sock_path):
        return None

    import hashlib
    import json
    import socket

    if not hasattr(socket, "AF_UNIX"):
        return None

    try:
        with open(snap_path, encoding="utf-8") as fh:
            xml_text = fh.read()
    except OSError:
        return None
    tag = hashlib.sha256(xml_text.encode("utf-8")).hexdigest()

    def _rpc(
        conn: socket.socket,
        rfile: Any,
        req_id: int,
        method: str,
        params: dict[str, Any],
    ) -> dict[str, Any] | None:
        wire = (
            json.dumps(
                {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params},
                ensure_ascii=False,
                separators=(",", ":"),
            )
            + "\n"
        ).encode("utf-8")
        conn.sendall(wire)
        line = rfile.readline()
        if not line:
            return None
        resp = json.loads(line)
        if not isinstance(resp, dict) or "error" in resp:
            return None
        res = resp.get("result")
        return res if isinstance(res, dict) else None

    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(15.0)
            conn.connect(sock_path)
            rfile = conn.makefile("r", encoding="utf-8", errors="replace")
            try:
                state = _rpc(conn, rfile, 1, "slot_sync_tag", {"slot": slot})
                if state is None:
                    return None
                if not (state.get("exists") and state.get("syncTag") == tag):
                    loaded = _rpc(
                        conn,
                        rfile,
                        2,
                        "load_build_xml",
                        {"slot": slot, "xml": xml_text, "name": slot, "syncTag": tag},
                    )
                    if loaded is None:
                        return None
                summary = _rpc(
                    conn,
                    rfile,
                    3,
                    "get_build_summary",
                    {"slot": slot, "includeItemRaw": False},
                )
                if summary is None:
                    return None
            finally:
                try:
                    rfile.close()
                except OSError:
                    pass
    except (OSError, ValueError):
        return None

    from poe2brain.pob.slim import format_build_stats_compact, project_pob_stats

    out = _summary_to_build_stats_dict(summary, slot)
    if json_output:
        projected = project_pob_stats(out, full=full)
        if not _emit_fast_json_raw(
            projected,
            compact=compact,
            full=full,
            fields_raw=fields_raw,
            json_out=json_out,
            max_bytes=max_bytes,
            include_runtime_notices=True,
        ):
            return None
        return 0

    sys.stdout.write(format_build_stats_compact(out) + "\n")
    sys.stdout.flush()
    return 0


def _fast_pob_slots(
    rest: list[str],
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> int | None:
    if rest != ["--json"] or _fast_preferred_lang() != "en":
        return None
    slots_dir = _fast_slots_dir()
    saved: list[str] = []
    if os.path.isdir(slots_dir):
        try:
            saved = sorted(n[:-4] for n in os.listdir(slots_dir) if n.endswith(".xml"))
        except OSError:
            saved = []
    payload = {"persisted_slots": saved, "slots_dir": slots_dir}
    if not _emit_fast_json_raw(
        payload,
        compact=compact,
        full=full,
        fields_raw=fields_raw,
        json_out=json_out,
        max_bytes=max_bytes,
        include_runtime_notices=True,
    ):
        return None
    return 0


def _fast_pob_daemon_status(
    rest: list[str],
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> int | None:
    from poe2brain._subprocess import pid_is_alive

    if rest not in (["--json"], ["status", "--json"]) or _fast_preferred_lang() != "en":
        return None
    import socket

    sock = _fast_default_daemon_socket_path_str()
    base, _ext = os.path.splitext(sock)
    pid_path = base + ".pid"
    pid: int | None = None
    if os.path.isfile(pid_path):
        try:
            with open(pid_path, encoding="utf-8") as fh:
                pid = int(fh.read().strip())
        except (OSError, ValueError):
            pid = None
    running = False
    if os.path.exists(sock):
        use_tcp = os.name == "nt" or not hasattr(socket, "AF_UNIX")
        try:
            if use_tcp:
                import json

                with open(sock, encoding="utf-8") as fh:
                    meta = json.load(fh)
                with socket.create_connection(
                    (str(meta.get("host") or "127.0.0.1"), int(meta["port"])), timeout=0.25
                ):
                    running = True
            else:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                    s.settimeout(0.25)
                    s.connect(sock)
                    running = True
        except (OSError, ValueError, KeyError, TypeError):
            running = False
    payload = {
        "running": running,
        "socket_path": sock,
        "pid": pid,
        "pid_alive": pid_is_alive(pid),
    }
    if not _emit_fast_json_raw(
        payload,
        compact=compact,
        full=full,
        fields_raw=fields_raw,
        json_out=json_out,
        max_bytes=max_bytes,
        include_runtime_notices=True,
    ):
        return None
    return 0


def _fast_try_decode_share_code(raw: str) -> tuple[str | None, str | None]:
    import base64
    import zlib

    compact = "".join(raw.split())
    if not compact:
        return None, "POE2_MALFORMED_CODE"
    pad = "=" * ((4 - len(compact) % 4) % 4)
    try:
        compressed = base64.urlsafe_b64decode(compact + pad)
    except Exception:
        return None, "POE2_MALFORMED_CODE"
    try:
        xml_bytes = zlib.decompress(compressed)
    except zlib.error:
        try:
            xml_bytes = zlib.decompress(compressed, 16 + zlib.MAX_WBITS)
        except zlib.error:
            return None, "POE2_MALFORMED_CODE"
    xml_text = xml_bytes.decode("utf-8", errors="replace").strip()
    if not xml_text or "<" not in xml_text:
        return None, "POE2_MALFORMED_CODE"
    return xml_text, None


_FAST_CANONICAL_EQUIP_SLOTS = frozenset(
    (*EQUIPMENT_SLOTS, "Ring 3", "Arm 1", "Arm 2", "Leg 1", "Leg 2")
)

_FAST_CANONICAL_EQUIP_SLOTS_LOWER: frozenset[str] = frozenset(
    s.lower() for s in _FAST_CANONICAL_EQUIP_SLOTS
)

_FAST_JEWEL_SOCKET_PARENTS = frozenset(
    slot for pair in WEAPON_SLOTS.values() for slot in pair
).union(ARMOUR_SLOTS, ("Belt", "Ring 1", "Ring 2", "Ring 3"))

_FAST_JEWEL_SOCKET_PARENTS_LOWER: frozenset[str] = frozenset(
    s.lower() for s in _FAST_JEWEL_SOCKET_PARENTS
)

_FAST_RUNE_EQUIP_SLOT_ALIASES: frozenset[str] = frozenset(
    {
        "body armour",
        "body armor",
        "body",
        "chest",
        "helmet",
        "helm",
        "gloves",
        "boots",
        "weapon 1",
        "weapon1",
        "weapon 2",
        "weapon2",
        "weapon 1 swap",
        "weapon1 swap",
        "weapon 2 swap",
        "weapon2 swap",
    }
)


def _fast_is_valid_equip_slot(raw: str, *, case_insensitive: bool = False) -> bool:
    s = raw.strip()
    if not s:
        return False
    if case_insensitive:
        low = " ".join(s.lower().split())
        if low in _FAST_CANONICAL_EQUIP_SLOTS_LOWER:
            return True
        if low.startswith("jewel "):
            tail = low[6:]
            if tail.isdigit():
                return True
        marker = " jewel socket "
        if marker in low:
            parent, idx = low.rsplit(marker, 1)
            if parent in _FAST_JEWEL_SOCKET_PARENTS_LOWER and idx in {"1", "2", "3", "4", "5", "6"}:
                return True
        return False

    if s in _FAST_CANONICAL_EQUIP_SLOTS:
        return True
    if s.startswith("Jewel "):
        tail = s[6:]
        if tail.isdigit():
            return True
    marker = " Jewel Socket "
    if marker in s:
        parent, idx = s.rsplit(marker, 1)
        if parent in _FAST_JEWEL_SOCKET_PARENTS and idx in {"1", "2", "3", "4", "5", "6"}:
            return True
    return False


def _fast_is_valid_rune_equip_slot(raw: str) -> bool:
    key = " ".join(raw.strip().lower().split())
    return key in _FAST_RUNE_EQUIP_SLOT_ALIASES


def _fast_reject_equip_slot(
    equip_slot: str,
    *,
    rune_only: bool = False,
    json_output: bool,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> int:
    if rune_only:
        msg = (
            f"Unsupported equip_slot {equip_slot!r}; expected one of: Body Armour, Helmet, "
            "Gloves, Boots, Weapon 1, Weapon 2, Weapon 1 Swap, Weapon 2 Swap."
        )
        hint = (
            "Pass a socketable armour or weapon slot "
            "(e.g. 'Weapon 1', 'Body Armour', 'Helmet', 'Gloves', 'Boots')."
        )
    else:
        msg = (
            f"Unknown equipment slot {equip_slot!r}. Expected a canonical PoE2 equipment slot "
            "(e.g. 'Weapon 1', 'Weapon 2', 'Helmet', 'Body Armour', 'Gloves', 'Boots', 'Amulet', "
            "'Ring 1', 'Ring 2', 'Belt', 'Charm 1', 'Flask 1', 'Jewel <id>')."
        )
        hint = (
            "Pass a valid PoE2 equipment slot name "
            "(e.g. 'Weapon 1', 'Body Armour', 'Ring 1', 'Amulet', 'Belt', 'Helmet')."
        )
    return _emit_fast_error_raw(
        error_code="POE2_INVALID_EQUIP_SLOT",
        error_type="ValueError",
        message=msg,
        hint=hint,
        json_output=json_output,
        compact=compact,
        full=full,
        fields_raw=fields_raw,
        json_out=json_out,
        max_bytes=max_bytes,
    )


def _fast_parse_flags(
    rest: list[str],
    *,
    bool_flags: dict[str, str] | None = None,
    str_flags: dict[str, str] | None = None,
    int_flags: dict[str, str] | None = None,
    float_flags: dict[str, str] | None = None,
    list_str_flags: dict[str, str] | None = None,
    list_int_flags: dict[str, str] | None = None,
    max_positionals: int = 0,
) -> tuple[dict[str, Any], list[str]] | None:
    """Pure-stdlib CLI flag parser. Returns None on any unrecognized/malformed flag."""
    b_map = bool_flags or {}
    s_map = str_flags or {}
    i_map = int_flags or {}
    f_map = float_flags or {}
    ls_map = list_str_flags or {}
    li_map = list_int_flags or {}

    vals: dict[str, Any] = {}
    positionals: list[str] = []
    idx = 0
    n = len(rest)
    while idx < n:
        tok = rest[idx]
        if tok == "--lang":
            if idx + 1 >= n:
                return None
            lang_val = rest[idx + 1].strip().lower()
            if lang_val not in ("en", "en-us", "us"):
                return None
            idx += 2
            continue
        if tok.startswith("--lang="):
            lang_val = tok.split("=", 1)[1].strip().lower()
            if lang_val not in ("en", "en-us", "us"):
                return None
            idx += 1
            continue

        if tok in b_map:
            vals[b_map[tok]] = True
            idx += 1
            continue

        opt_name = tok
        inline_val: str | None = None
        if tok.startswith("-") and "=" in tok:
            opt_name, inline_val = tok.split("=", 1)

        if opt_name in s_map:
            if inline_val is None:
                if idx + 1 >= n:
                    return None
                raw_v = rest[idx + 1]
                idx += 2
            else:
                raw_v = inline_val
                idx += 1
            vals[s_map[opt_name]] = raw_v
            continue

        if opt_name in i_map:
            if inline_val is None:
                if idx + 1 >= n:
                    return None
                raw_v = rest[idx + 1]
                idx += 2
            else:
                raw_v = inline_val
                idx += 1
            try:
                vals[i_map[opt_name]] = int(raw_v)
            except ValueError:
                return None
            continue

        if opt_name in f_map:
            if inline_val is None:
                if idx + 1 >= n:
                    return None
                raw_v = rest[idx + 1]
                idx += 2
            else:
                raw_v = inline_val
                idx += 1
            try:
                vals[f_map[opt_name]] = float(raw_v)
            except ValueError:
                return None
            continue

        if opt_name in ls_map:
            if inline_val is None:
                if idx + 1 >= n:
                    return None
                raw_v = rest[idx + 1]
                idx += 2
            else:
                raw_v = inline_val
                idx += 1
            vals.setdefault(ls_map[opt_name], []).append(raw_v)
            continue

        if opt_name in li_map:
            if inline_val is None:
                if idx + 1 >= n:
                    return None
                raw_v = rest[idx + 1]
                idx += 2
            else:
                raw_v = inline_val
                idx += 1
            try:
                vals.setdefault(li_map[opt_name], []).append(int(raw_v))
            except ValueError:
                return None
            continue

        if tok.startswith("-"):
            return None

        if len(positionals) >= max_positionals:
            return None
        positionals.append(tok)
        idx += 1

    return vals, positionals


def _fast_ensure_background_daemon_conn(sock_path: str) -> Any | None:
    """Spawn the background PoB2 daemon directly in pure stdlib and return a connected socket."""
    import socket
    import subprocess
    import time

    if os.name == "nt" or not hasattr(socket, "AF_UNIX"):
        return None
    parent = os.path.dirname(sock_path)
    if parent:
        try:
            os.makedirs(parent, exist_ok=True)
        except OSError:
            return None
    base, _ext = os.path.splitext(sock_path)
    pid_path = base + ".pid"
    cmd = [
        sys.executable,
        "-m",
        "poe2brain.pob.daemon",
        "--socket",
        sock_path,
        "--pid-file",
        pid_path,
        "--idle-timeout",
        "300.0",
    ]
    env = os.environ.copy()
    env.pop("POE2BRAIN_POB_SOCKET", None)
    env["POE2BRAIN_POB_AUTO_DAEMON"] = "0"
    from poe2brain._subprocess import windows_no_window_kwargs

    try:
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            close_fds=True,
            start_new_session=True,
            **windows_no_window_kwargs(detached=True),
        )
    except OSError:
        return None

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if os.path.exists(sock_path):
            conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                conn.settimeout(120.0)
                conn.connect(sock_path)
                return conn
            except OSError:
                conn.close()
        time.sleep(0.012)
    return None


def _fast_daemon_cli_pob_exec(
    command: str,
    args: dict[str, Any],
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
    auto_start_daemon: bool = False,
    fail_on_verify_mismatch: bool = False,
) -> int | None:
    """Execute a high-level `poe2 pob <command>` RPC directly inside the warm PoB2 daemon."""
    if "poe2brain.mcp" in sys.modules or os.name == "nt":
        return None
    for key in ("slot", "borrow_from"):
        if args.get(key) and os.path.isfile(
            os.path.join(_fast_slots_dir(), f"{args[key]}.source.json")
        ):
            return None
    # Verify runtime notices can be attached cleanly BEFORE issuing any RPC (prevents
    # double-execution of mutating commands if an update notice requires Typer fallback).
    if _fast_attach_runtime_notices({}) is None:
        return None

    import json
    import socket

    if not hasattr(socket, "AF_UNIX"):
        return None

    sock_path = _fast_default_daemon_socket_path_str()
    conn: Any = None
    if os.path.exists(sock_path):
        c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            c.settimeout(120.0)
            c.connect(sock_path)
            conn = c
        except OSError:
            c.close()
            conn = None

    if conn is None:
        if (
            auto_start_daemon
            and not os.environ.get("POE2BRAIN_POB_SOCKET", "").strip()
            and _truthy_env("POE2BRAIN_POB_AUTO_DAEMON")
            and "PYTEST_CURRENT_TEST" not in os.environ
        ):
            conn = _fast_ensure_background_daemon_conn(sock_path)
        if conn is None:
            return None

    wire = (
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "cli_pob_exec",
                "params": {
                    "command": command,
                    "args": args,
                    "slotsDir": _fast_slots_dir(),
                },
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")

    try:
        with conn:
            if command == "nodes":
                # Minion builds measure every anoint, which can take minutes with many skills in
                # Full DPS. Giving up early would start the same ranking a second time.
                conn.settimeout(600.0)
            rfile = conn.makefile("r", encoding="utf-8", errors="replace")
            try:
                conn.sendall(wire)
                line = rfile.readline()
            finally:
                try:
                    rfile.close()
                except OSError:
                    pass
    except OSError:
        return None

    if not line:
        return None
    try:
        resp = json.loads(line)
    except ValueError:
        return None
    if not isinstance(resp, dict) or "error" in resp:
        return None

    result = resp.get("result")
    if not isinstance(result, dict):
        return None

    status = result.get("status")
    if status == "error":
        err_payload = result.get("error_payload")
        if not isinstance(err_payload, dict):
            return None
        _emit_fast_json_raw(
            err_payload,
            compact=compact,
            full=full,
            fields_raw=fields_raw,
            json_out=json_out,
            max_bytes=max_bytes,
            include_runtime_notices=False,
        )
        return 1

    if status != "ok":
        return None
    payload = result.get("payload")
    if not isinstance(payload, dict):
        return None

    if not _emit_fast_json_raw(
        payload,
        compact=compact,
        full=full,
        fields_raw=fields_raw,
        json_out=json_out,
        max_bytes=max_bytes,
        include_runtime_notices=True,
    ):
        return None
    if fail_on_verify_mismatch and not payload.get("passed", False):
        return 1
    return 0


def _fast_resolve_equip_list_paths(entries: list[str] | None) -> list[str] | None:
    if not entries:
        return entries
    out: list[str] = []
    for entry in entries:
        if "=" in entry:
            eq_s, rhs = entry.split("=", 1)
            rhs_s = rhs.strip()
            if "\n" not in rhs_s:
                cand = os.path.abspath(os.path.expanduser(rhs_s))
                if os.path.isfile(cand):
                    out.append(f"{eq_s.strip()}={cand}")
                    continue
        out.append(entry)
    return out


def _fast_check_slot_exists(
    slot: str,
    *,
    json_output: bool,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> int | None:
    err_kw: dict[str, Any] = {
        "json_output": json_output,
        "compact": compact,
        "full": full,
        "fields_raw": fields_raw,
        "json_out": json_out,
        "max_bytes": max_bytes,
    }
    if not _fast_is_valid_slot_name(slot):
        return _emit_fast_error_raw(
            error_code="POE2_INVALID_SLOT",
            error_type="ValueError",
            message=f"Invalid PoB2 slot name {slot!r}.",
            hint="Use alphanumeric, dot, underscore, hyphen, or Unicode slot names.",
            **err_kw,
        )
    snap_path = os.path.join(_fast_slots_dir(), f"{slot}.xml")
    if not os.path.isfile(snap_path):
        return _emit_fast_error_raw(
            error_code="POE2_INVALID_SLOT",
            error_type="ValueError",
            message=(
                f"No PoB2 build loaded in slot {slot!r}. Load one first via "
                f"poe2_pob_load / 'poe2 pob load <code_url_or_file> --slot {slot}'."
            ),
            hint="Verify input parameters against 'poe2 wiki' or SKILL.md.",
            **err_kw,
        )
    return None


def _fast_pob_daemon_command(
    sub: str,
    rest: list[str],
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> int | None:
    """Stdlib S10 equip-slot guard + warm-daemon `cli_pob_exec` fast-path for `poe2 pob`."""
    if _fast_preferred_lang() != "en":
        return None

    ctrl_kw: dict[str, Any] = {
        "compact": compact,
        "full": full,
        "fields_raw": fields_raw,
        "json_out": json_out,
        "max_bytes": max_bytes,
    }

    if sub in ("equip", "weights"):
        # S10 fast invalid --equip-slot reject (~22ms); valid slots fall back to Typer.
        parsed_eq = _fast_parse_flags(
            rest,
            bool_flags={
                "--json": "json_output",
                "--securable-only": "s1",
                "--include-whisper": "s2",
            },
            str_flags={
                "--equip-slot": "equip_slot",
                "--item-text": "item_text",
                "--file": "file_path",
                "--slot": "slot",
                "--objective": "objective",
                "--league": "league",
            },
            float_flags={"--max-exalted": "max_exalted"},
        )
        if parsed_eq is None:
            return None
        vals, _ = parsed_eq
        eq_slot = vals.get("equip_slot")
        if isinstance(eq_slot, str) and not _fast_is_valid_equip_slot(eq_slot):
            return _fast_reject_equip_slot(
                eq_slot, json_output=bool(vals.get("json_output")), **ctrl_kw
            )
        return None

    if sub == "eval-item":
        parsed = _fast_parse_flags(
            rest,
            bool_flags={"--json": "json_output"},
            str_flags={
                "--equip-slot": "equip_slot",
                "--item-text": "item_text",
                "--file": "file_path",
                "--slot": "slot",
            },
            float_flags={"--price-exalted": "price_exalted"},
        )
        if parsed is None:
            return None
        vals, _ = parsed
        json_output = bool(vals.get("json_output"))
        eq_slot = vals.get("equip_slot")
        if not isinstance(eq_slot, str):
            return None
        if not _fast_is_valid_equip_slot(eq_slot):
            return _fast_reject_equip_slot(eq_slot, json_output=json_output, **ctrl_kw)
        if not json_output:
            return None
        slot = str(vals.get("slot") or "main")
        slot_err = _fast_check_slot_exists(slot, json_output=True, **ctrl_kw)
        if slot_err is not None:
            return slot_err
        file_path = vals.get("file_path")
        if isinstance(file_path, str):
            abs_file = os.path.abspath(os.path.expanduser(file_path))
            if not os.path.isfile(abs_file):
                return _emit_fast_error_raw(
                    error_code="POE2_FILE_NOT_FOUND",
                    error_type="FileNotFoundError",
                    message=f"Item file not found: {file_path}",
                    hint="Verify the item file path exists and is readable.",
                    json_output=True,
                    **ctrl_kw,
                )
            vals["file_path"] = abs_file
        return _fast_daemon_cli_pob_exec(
            "eval-item",
            {
                "slot": slot,
                "equip_slot": eq_slot,
                "item_text": vals.get("item_text"),
                "file_path": vals.get("file_path"),
                "price_exalted": vals.get("price_exalted"),
            },
            **ctrl_kw,
        )

    if sub == "what-if":
        parsed = _fast_parse_flags(
            rest,
            bool_flags={
                "--json": "json_output",
                "--apply": "apply",
                "--borrow-main-skill": "borrow_main_skill",
                "--scenario-matrix": "scenario_matrix",
            },
            str_flags={
                "--slot": "slot",
                "--edit-slot": "edit_slot",
                "--borrow-from": "borrow_from",
                "--equip-slot": "equip_slot",
                "--item-file": "item_file",
                "--item-text": "item_text",
            },
            int_flags={
                "--set-quality": "set_quality",
                "--level": "level",
                "--main-skill-group": "main_skill_group",
                "--main-active-skill": "main_active_skill",
            },
            list_str_flags={
                "--equip": "equip",
                "--gem-edit": "gem_edit",
                "--add-mod": "add_mod",
                "--remove-mod": "remove_mod",
                "--config": "config_kv",
                "--borrow-slot": "borrow_slot",
            },
            list_int_flags={"--alloc-node": "alloc_node", "--dealloc-node": "dealloc_node"},
        )
        if parsed is None:
            return None
        vals, _ = parsed
        json_output = bool(vals.get("json_output"))
        for slot_key in ("equip_slot", "edit_slot"):
            eq_val = vals.get(slot_key)
            if isinstance(eq_val, str) and not _fast_is_valid_equip_slot(eq_val):
                return _fast_reject_equip_slot(eq_val, json_output=json_output, **ctrl_kw)
        for eq_entry in vals.get("equip") or []:
            if "=" in eq_entry:
                eq_head = eq_entry.split("=", 1)[0].strip()
                if not _fast_is_valid_equip_slot(eq_head):
                    return _fast_reject_equip_slot(eq_head, json_output=json_output, **ctrl_kw)
        if not json_output:
            return None
        slot = str(vals.get("slot") or "main")
        slot_err = _fast_check_slot_exists(slot, json_output=True, **ctrl_kw)
        if slot_err is not None:
            return slot_err
        borrow_from = vals.get("borrow_from")
        if isinstance(borrow_from, str) and borrow_from:
            b_err = _fast_check_slot_exists(borrow_from, json_output=True, **ctrl_kw)
            if b_err is not None:
                return b_err
        item_file = vals.get("item_file")
        if isinstance(item_file, str):
            abs_file = os.path.abspath(os.path.expanduser(item_file))
            if not os.path.isfile(abs_file):
                return _emit_fast_error_raw(
                    error_code="POE2_FILE_NOT_FOUND",
                    error_type="FileNotFoundError",
                    message=f"Item file not found: {item_file}",
                    hint="Verify the item file path exists and is readable.",
                    json_output=True,
                    **ctrl_kw,
                )
            vals["item_file"] = abs_file
        vals["equip"] = _fast_resolve_equip_list_paths(vals.get("equip"))
        vals["slot"] = slot
        vals.pop("json_output", None)
        return _fast_daemon_cli_pob_exec("what-if", vals, **ctrl_kw)

    if sub == "verify":
        parsed = _fast_parse_flags(
            rest,
            bool_flags={"--json": "json_output", "--fail-on-mismatch": "fail_on_mismatch"},
            str_flags={
                "--expect": "expect",
                "--metric": "metric",
                "--slot": "slot",
                "--equip-slot": "equip_slot",
                "--item-file": "item_file",
                "--item-text": "item_text",
                "--edit-slot": "edit_slot",
            },
            int_flags={"--set-quality": "set_quality", "--level": "level"},
            float_flags={"--tolerance": "tolerance"},
            list_str_flags={
                "--equip": "equip",
                "--add-mod": "add_mod",
                "--remove-mod": "remove_mod",
                "--config": "config_kv",
            },
            list_int_flags={"--alloc-node": "alloc_node", "--dealloc-node": "dealloc_node"},
        )
        if parsed is None:
            return None
        vals, _ = parsed
        json_output = bool(vals.get("json_output"))
        for slot_key in ("equip_slot", "edit_slot"):
            eq_val = vals.get(slot_key)
            if isinstance(eq_val, str) and not _fast_is_valid_equip_slot(eq_val):
                return _fast_reject_equip_slot(eq_val, json_output=json_output, **ctrl_kw)
        for eq_entry in vals.get("equip") or []:
            if "=" in eq_entry:
                eq_head = eq_entry.split("=", 1)[0].strip()
                if not _fast_is_valid_equip_slot(eq_head):
                    return _fast_reject_equip_slot(eq_head, json_output=json_output, **ctrl_kw)
        if not json_output or "expect" not in vals:
            return None
        slot = str(vals.get("slot") or "main")
        slot_err = _fast_check_slot_exists(slot, json_output=True, **ctrl_kw)
        if slot_err is not None:
            return slot_err
        item_file = vals.get("item_file")
        if isinstance(item_file, str):
            abs_file = os.path.abspath(os.path.expanduser(item_file))
            if not os.path.isfile(abs_file):
                return _emit_fast_error_raw(
                    error_code="POE2_FILE_NOT_FOUND",
                    error_type="FileNotFoundError",
                    message=f"Item file not found: {item_file}",
                    hint="Verify the item file path exists and is readable.",
                    json_output=True,
                    **ctrl_kw,
                )
            vals["item_file"] = abs_file
        vals["equip"] = _fast_resolve_equip_list_paths(vals.get("equip"))
        vals["slot"] = slot
        fail_on_mismatch = bool(vals.pop("fail_on_mismatch", False))
        vals.pop("json_output", None)
        return _fast_daemon_cli_pob_exec(
            "verify",
            vals,
            fail_on_verify_mismatch=fail_on_mismatch,
            **ctrl_kw,
        )

    if sub == "spirit":
        parsed = _fast_parse_flags(
            rest,
            bool_flags={"--json": "json_output", "--apply": "apply"},
            str_flags={"--slot": "slot", "--objective": "objective"},
            int_flags={"--weapon-set": "weapon_set", "--extra-spirit": "extra_spirit"},
            list_str_flags={
                "--include": "include",
                "--exclude": "exclude",
                "--candidates": "candidates",
            },
        )
        if parsed is None:
            return None
        vals, _ = parsed
        if not vals.get("json_output"):
            return None
        slot = str(vals.get("slot") or "main")
        slot_err = _fast_check_slot_exists(slot, json_output=True, **ctrl_kw)
        if slot_err is not None:
            return slot_err
        vals["slot"] = slot
        vals.pop("json_output", None)
        return _fast_daemon_cli_pob_exec("spirit", vals, **ctrl_kw)

    if sub == "nodes":
        parsed = _fast_parse_flags(
            rest,
            bool_flags={"--json": "json_output", "--include-keystones": "include_keystones"},
            str_flags={
                "--mode": "mode",
                "--slot": "slot",
                "--stat": "stat",
                "--query": "query",
            },
            int_flags={
                "--top": "top",
                "--max-dist": "max_dist",
                "--budget-points": "budget_points",
            },
        )
        if parsed is None:
            return None
        vals, _ = parsed
        if not vals.get("json_output"):
            return None
        if vals.get("mode") == "megalomaniac":
            return None
        slot = str(vals.get("slot") or "main")
        slot_err = _fast_check_slot_exists(slot, json_output=True, **ctrl_kw)
        if slot_err is not None:
            return slot_err
        vals["slot"] = slot
        vals.pop("json_output", None)
        return _fast_daemon_cli_pob_exec("nodes", vals, **ctrl_kw)

    if sub == "runes":
        parsed = _fast_parse_flags(
            rest,
            bool_flags={"--json": "json_output", "--offline-prices": "offline_prices"},
            str_flags={
                "--slot": "slot",
                "--objective": "objective",
                "--equip-slot": "equip_slot",
                "--league": "league",
            },
            float_flags={"--max-budget": "max_budget"},
        )
        if parsed is None:
            return None
        vals, _ = parsed
        json_output = bool(vals.get("json_output"))
        eq_slot = vals.get("equip_slot")
        if isinstance(eq_slot, str) and not _fast_is_valid_rune_equip_slot(eq_slot):
            return _fast_reject_equip_slot(
                eq_slot, rune_only=True, json_output=json_output, **ctrl_kw
            )
        if not json_output:
            return None
        slot = str(vals.get("slot") or "main")
        slot_err = _fast_check_slot_exists(slot, json_output=True, **ctrl_kw)
        if slot_err is not None:
            return slot_err
        vals["slot"] = slot
        vals.pop("json_output", None)
        return _fast_daemon_cli_pob_exec("runes", vals, **ctrl_kw)

    if sub == "radius-jewels":
        parsed = _fast_parse_flags(
            rest,
            bool_flags={"--json": "json_output"},
            str_flags={"--jewel": "jewel_name", "--slot": "slot", "--stat": "stat"},
            int_flags={"--max-dist": "max_dist", "--top": "top"},
        )
        if parsed is None:
            return None
        vals, _ = parsed
        if not vals.get("json_output"):
            return None
        slot = str(vals.get("slot") or "main")
        slot_err = _fast_check_slot_exists(slot, json_output=True, **ctrl_kw)
        if slot_err is not None:
            return slot_err
        vals["slot"] = slot
        vals.pop("json_output", None)
        return _fast_daemon_cli_pob_exec("radius-jewels", vals, **ctrl_kw)

    if sub == "tree":
        parsed = _fast_parse_flags(
            rest,
            bool_flags={"--json": "json_output"},
            str_flags={
                "--mode": "mode",
                "-m": "mode",
                "--slot": "slot",
                "--stat": "stat",
            },
            int_flags={"--max-dist": "max_dist", "--top": "top", "--max-evals": "max_evals"},
            list_str_flags={"--targets": "targets"},
        )
        if parsed is None:
            return None
        vals, _ = parsed
        if not vals.get("json_output"):
            return None
        clean_mode = str(vals.get("mode") or "rank-wheels").strip().lower()
        if clean_mode not in {"rank-wheels", "prune", "weapon-set", "steiner"}:
            return None
        slot = str(vals.get("slot") or "main")
        slot_err = _fast_check_slot_exists(slot, json_output=True, **ctrl_kw)
        if slot_err is not None:
            return slot_err
        vals["mode"] = clean_mode
        vals["slot"] = slot
        vals.pop("json_output", None)
        return _fast_daemon_cli_pob_exec("tree", vals, **ctrl_kw)

    if sub == "ablate":
        parsed = _fast_parse_flags(
            rest,
            bool_flags={"--json": "json_output"},
            str_flags={"--slot": "slot", "--kind": "kind", "--equip-slot": "equip_slot"},
            int_flags={"--top": "top", "--max-per-kind": "max_per_kind", "--pairs": "pairs"},
        )
        if parsed is None:
            return None
        vals, _ = parsed
        json_output = bool(vals.get("json_output"))
        eq_slot = vals.get("equip_slot")
        if isinstance(eq_slot, str) and not _fast_is_valid_equip_slot(
            eq_slot, case_insensitive=True
        ):
            return _fast_reject_equip_slot(eq_slot, json_output=json_output, **ctrl_kw)
        if not json_output:
            return None
        clean_kind = str(vals.get("kind") or "all").strip().lower()
        if clean_kind not in {"all", "node", "gem", "item", "config", "affix"}:
            return None
        if clean_kind == "affix" and not (isinstance(eq_slot, str) and eq_slot.strip()):
            return None
        slot = str(vals.get("slot") or "main")
        slot_err = _fast_check_slot_exists(slot, json_output=True, **ctrl_kw)
        if slot_err is not None:
            return slot_err
        vals["kind"] = clean_kind
        vals["slot"] = slot
        vals.pop("json_output", None)
        return _fast_daemon_cli_pob_exec("ablate", vals, **ctrl_kw)

    if sub == "calc-breakdown":
        parsed = _fast_parse_flags(
            rest,
            bool_flags={"--json": "json_output"},
            str_flags={"--slot": "slot"},
            int_flags={"--skill-group": "skill_group", "--max-mods": "max_mods"},
            max_positionals=1,
        )
        if parsed is None:
            return None
        vals, positionals = parsed
        if not vals.get("json_output"):
            return None
        slot = str(vals.get("slot") or "main")
        slot_err = _fast_check_slot_exists(slot, json_output=True, **ctrl_kw)
        if slot_err is not None:
            return slot_err
        vals["query"] = positionals[0] if positionals else "FullDPS"
        vals["slot"] = slot
        vals.pop("json_output", None)
        return _fast_daemon_cli_pob_exec("calc-breakdown", vals, **ctrl_kw)

    if sub in ("audit", "supports", "undo", "redo"):
        flags = {"--json": "json_output"}
        strings = {"--slot": "slot"}
        numbers = {}
        if sub == "supports":
            flags["--check-only"] = "check_only"
            strings.update({"--check-support": "check_support", "--replace-gem": "replace_gem"})
            numbers = {
                "--group": "group_index",
                "--replace-slot": "replace_gem_slot",
                "--top": "top_n",
            }
        parsed = _fast_parse_flags(
            rest, bool_flags=flags, str_flags=strings, int_flags=numbers
        )
        if parsed is None:
            return None
        vals, _ = parsed
        if not vals.get("json_output"):
            return None
        slot = str(vals.get("slot") or "main")
        slot_err = _fast_check_slot_exists(slot, json_output=True, **ctrl_kw)
        if slot_err is not None:
            return slot_err
        vals.pop("json_output")
        args = {**vals, "slot": slot}
        if sub == "audit":
            args["full"] = full
        return _fast_daemon_cli_pob_exec(sub, args, **ctrl_kw)

    return None


def _fast_pob_load_guard(
    rest: list[str],
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> int | None:
    """S10 fast-reject invalid PoE1 XML / malformed codes + cold-trimmed daemon fast-path load."""
    if _fast_preferred_lang() != "en":
        return None

    source: str | None = None
    slot = "main"
    skill_group: int | None = None
    json_output = False
    i = 0
    n = len(rest)
    while i < n:
        tok = rest[i]
        if tok == "--json":
            json_output = True
            i += 1
        elif tok == "--slot":
            if i + 1 >= n:
                return None
            slot = rest[i + 1]
            i += 2
        elif tok.startswith("--slot="):
            slot = tok.split("=", 1)[1]
            i += 1
        elif tok == "--level":
            if i + 1 >= n:
                return None
            i += 2
        elif tok.startswith("--level="):
            i += 1
        elif tok == "--skill-group":
            if i + 1 >= n:
                return None
            try:
                skill_group = int(rest[i + 1])
            except ValueError:
                return None
            i += 2
        elif tok.startswith("--skill-group="):
            try:
                skill_group = int(tok.split("=", 1)[1])
            except ValueError:
                return None
            i += 1
        elif tok.startswith("-"):
            return None
        elif source is None:
            source = tok
            i += 1
        else:
            return None

    err_kw: dict[str, Any] = {
        "json_output": json_output,
        "compact": compact,
        "full": full,
        "fields_raw": fields_raw,
        "json_out": json_out,
        "max_bytes": max_bytes,
    }
    ctrl_kw: dict[str, Any] = {
        "compact": compact,
        "full": full,
        "fields_raw": fields_raw,
        "json_out": json_out,
        "max_bytes": max_bytes,
    }

    if not _fast_is_valid_slot_name(slot):
        return _emit_fast_error_raw(
            error_code="POE2_INVALID_SLOT",
            error_type="ValueError",
            message=f"Invalid PoB2 slot name {slot!r}.",
            hint="Use alphanumeric, dot, underscore, hyphen, or Unicode slot names.",
            **err_kw,
        )

    if source is None:
        return None

    raw = source.strip()
    if not raw:
        return _emit_fast_error_raw(
            error_code="POE2_INVALID_INPUT",
            error_type="ValueError",
            message="Build source cannot be empty",
            hint=(
                "Pass a PoB2 eN... code, share URL (pobb.in or pastebin.com), "
                "<PathOfBuilding2> XML file, or GGG .build JSON."
            ),
            **err_kw,
        )

    low = raw.lower()
    if low.startswith(("http://", "https://")) or raw == "-":
        return None

    resolved_source = raw
    text_to_check = raw
    if "\n" not in raw and len(raw) < 512:
        cand = os.path.expanduser(raw)
        if os.path.isfile(cand):
            resolved_source = os.path.abspath(cand)
            try:
                with open(cand, encoding="utf-8", errors="replace") as fh:
                    text_to_check = fh.read().strip()
            except OSError:
                return None
            if not text_to_check:
                return _emit_fast_error_raw(
                    error_code="POE2_MALFORMED_CODE",
                    error_type="ValueError",
                    message=f"Build file {cand} is empty.",
                    hint="Provide a valid PoB2 share code or <PathOfBuilding2> XML export.",
                    **err_kw,
                )
        elif (
            low.endswith((".xml", ".build", ".json", ".txt", ".pob"))
            or raw.startswith(("/", "./", "../", "~/"))
            or "\\" in raw
            or (len(raw) >= 3 and raw[1] == ":" and raw[2] in ("/", "\\"))
        ):
            return _emit_fast_error_raw(
                error_code="POE2_FILE_NOT_FOUND",
                error_type="FileNotFoundError",
                message=f"Build file not found: {raw}",
                hint=(
                    "Verify the file path exists, or pass a PoB2 share code (eN...), "
                    "URL (pobb.in / poe.ninja), or GGG .build JSON."
                ),
                **err_kw,
            )

    if text_to_check.startswith("{"):
        return None

    head = text_to_check[:500]
    if text_to_check.startswith("<") or "<PathOfBuilding" in head:
        if "<PathOfBuilding2" not in head and "<PathOfBuilding" in head:
            return _emit_fast_error_raw(
                error_code="POE2_CROSS_GAME_XML",
                error_type="ValueError",
                message=(
                    "Unsupported root XML tag <PathOfBuilding>; expected <PathOfBuilding2> "
                    "(Path of Exile 1 builds are not compatible with Path of Exile 2)."
                ),
                hint=(
                    "Export the build from Path of Building Community (PoE2) "
                    "with a <PathOfBuilding2> root."
                ),
                **err_kw,
            )
        if json_output and "<PathOfBuilding2" in head:
            return _fast_daemon_cli_pob_exec(
                "load",
                {"source": resolved_source, "slot": slot, "skill_group": skill_group},
                auto_start_daemon=True,
                **ctrl_kw,
            )
        return None

    xml_text, err_code = _fast_try_decode_share_code(text_to_check)
    if err_code is not None or xml_text is None:
        return _emit_fast_error_raw(
            error_code="POE2_MALFORMED_CODE",
            error_type="ValueError",
            message="Invalid PoB2 share code (base64url/zlib decode failed).",
            hint=(
                "Pass a valid PoB2 eN... code, share URL (pobb.in or pastebin.com), "
                "<PathOfBuilding2> XML file, or GGG .build JSON."
            ),
            **err_kw,
        )

    xml_head = xml_text[:500]
    if "<PathOfBuilding2" not in xml_head and "<PathOfBuilding" in xml_head:
        return _emit_fast_error_raw(
            error_code="POE2_CROSS_GAME_XML",
            error_type="ValueError",
            message=(
                "Decoded share code contains PoE1 <PathOfBuilding> XML; expected <PathOfBuilding2> "
                "(Path of Exile 1 builds are not compatible with Path of Exile 2)."
            ),
            hint="Export the build from Path of Building Community (PoE2) instead of PoE1 PoB.",
            **err_kw,
        )
    if "<PathOfBuilding2" not in xml_head:
        return _emit_fast_error_raw(
            error_code="POE2_MALFORMED_CODE",
            error_type="ValueError",
            message="Decoded share code does not contain a <PathOfBuilding2> root element.",
            hint="Export a valid PoB2 share code from Path of Building Community (PoE2).",
            **err_kw,
        )
    if json_output:
        return _fast_daemon_cli_pob_exec(
            "load",
            {"source": resolved_source, "slot": slot, "skill_group": skill_group},
            auto_start_daemon=True,
            **ctrl_kw,
        )
    return None

