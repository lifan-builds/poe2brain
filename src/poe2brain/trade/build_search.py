# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Compute shopping preferences without replacing the caller's loaded build."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from poe2brain.pob.bridge import Pob2Bridge
from poe2brain.pob.profile import BuildSemanticProfile
from poe2brain.pob.service import BuildService
from poe2brain.pob.slots import (
    ARMOUR_SLOTS,
    EQUIPMENT_SLOTS,
    JEWELLERY_SLOTS,
    normalize_slot_name,
    weapon_set_for_slot,
)
from poe2brain.trade.ee2_bundle import EE2Bundle
from poe2brain.trade.item_parser import resolve_slot_or_category

_JEWEL_SLOT_RE = re.compile(r"^jewel\s+(\d+)$", re.I)
_CASTER_WEAPON_CATEGORIES: frozenset[str] = frozenset(
    {"weapon.wand", "weapon.staff", "weapon.sceptre"}
)
_WEAPON_TYPE_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("crossbow", "crossbow"),
    ("quarterstaff", "quarterstaff"),
    ("warstaff", "quarterstaff"),
    ("bow", "bow"),
    ("spear", "spear"),
    ("mace", "mace"),
    ("sword", "sword"),
    ("axe", "axe"),
    ("claw", "claw"),
    ("dagger", "dagger"),
    ("flail", "flail"),
    ("wand", "wand"),
    ("staff", "staff"),
    ("sceptre", "sceptre"),
    ("talisman", "talisman"),
)


def _find_allocated_jewel_slot(summary: Mapping[str, Any]) -> str | None:
    """Resolve an allocated `Jewel <nodeId>` slot from build items or passive tree."""
    items = summary.get("items")
    fallback_slot: str | None = None
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, Mapping):
                continue
            raw_slot = str(item.get("slot") or "").strip()
            m = _JEWEL_SLOT_RE.fullmatch(raw_slot)
            if not m:
                continue
            canon = f"Jewel {m.group(1)}"
            rarity = str(item.get("rarity") or "").strip().lower()
            if rarity != "unique":
                return canon
            if fallback_slot is None:
                fallback_slot = canon
    if fallback_slot is not None:
        return fallback_slot
    tree = summary.get("tree")
    if isinstance(tree, Mapping):
        for key in ("allocatedJewelSocketIds", "jewelSocketIds"):
            ids = tree.get(key)
            if isinstance(ids, list) and ids:
                first = ids[0]
                if isinstance(first, int) or (isinstance(first, str) and first.isdigit()):
                    return f"Jewel {int(first)}"
    return None


def _is_inactive_target_weapon_set(
    summary: Mapping[str, Any], target_weapon_set: int | None
) -> bool:
    """Return True when `summary['items']` shows `target_weapon_set` is not the active set."""
    if target_weapon_set is None:
        return False
    items = summary.get("items")
    if not isinstance(items, list):
        return False
    saw_other_active = False
    for item in items:
        if not isinstance(item, Mapping):
            continue
        slot_name = str(item.get("slot") or "")
        item_ws = weapon_set_for_slot(slot_name)
        if item_ws is None:
            continue
        active_flag = item.get("active")
        if item_ws == target_weapon_set and active_flag is False:
            return True
        if item_ws != target_weapon_set and active_flag is True:
            saw_other_active = True
    return saw_other_active


def _infer_build_archetype(
    raw: Mapping[str, Any],
    summary: Mapping[str, Any],
    weight_labels: list[str],
    *,
    target_weapon_set: int | None = None,
    damage_type: str | None = None,
) -> dict[str, Any]:
    """Summarize build combat family, weapon classes, damage type, and crit profile."""
    weapon_classes: list[str] = []
    items = summary.get("items")
    if isinstance(items, list):
        weapon_items = [
            item
            for item in items
            if isinstance(item, Mapping) and str(item.get("slot") or "").startswith("Weapon ")
        ]
        if target_weapon_set is not None:
            scoped_weapons = [
                item
                for item in weapon_items
                if weapon_set_for_slot(str(item.get("slot") or "")) == target_weapon_set
            ]
        else:
            any_explicit_active = any(item.get("active") is True for item in weapon_items)
            scoped_weapons = [
                item
                for item in weapon_items
                if (
                    item.get("active") is True
                    if any_explicit_active
                    else item.get("active") is not False
                )
            ]
        for item in scoped_weapons:
            blob = f"{item.get('type') or ''} {item.get('baseName') or ''}".lower()
            for needle, canonical in _WEAPON_TYPE_KEYWORDS:
                if needle in blob and canonical not in weapon_classes:
                    weapon_classes.append(canonical)
                    break

    dps_source = str(raw.get("EffectiveDPSSource") or "").strip().lower()
    joined_labels = " ".join(weight_labels).lower()
    if dps_source == "minion" or "minion" in joined_labels:
        combat_family = "minion"
    elif (
        any(w in ("wand", "staff", "sceptre") for w in weapon_classes)
        or ("spell damage" in joined_labels or "cast speed" in joined_labels)
        and "attack speed" not in joined_labels
        and "attack damage" not in joined_labels
    ):
        combat_family = "spell"
    elif (
        weapon_classes
        or "attack" in joined_labels
        or "bow" in joined_labels
        or "crossbow" in joined_labels
    ):
        combat_family = "attack"
    else:
        combat_family = "unknown"

    crit_raw = raw.get("CritChance")
    if isinstance(crit_raw, (int, float)):
        uses_crit: bool | None = float(crit_raw) >= 15.0 or "critical" in joined_labels
    elif "critical" in joined_labels:
        uses_crit = True
    else:
        uses_crit = None

    return {
        "combat_family": combat_family,
        "damage_type": damage_type if damage_type is not None else raw.get("MainHitDamageType"),
        "weapon_classes": weapon_classes,
        "uses_crit": uses_crit,
    }


def _fallback_jewel_weights(
    raw: Mapping[str, Any],
    archetype: Mapping[str, Any],
    known: set[str],
) -> dict[str, float]:
    """Derive archetype-aware jewel weights when a build has no allocated jewel sockets yet."""
    weights: dict[str, float] = {}
    family = archetype.get("combat_family")
    dmg_type = str(raw.get("MainHitDamageType") or "").strip().lower()

    if family == "minion":
        candidates = [
            ("explicit.stat_1589917703", 2.0),  # Minions deal #% increased Damage
            ("explicit.stat_2482852589", 1.5),  # #% increased maximum Energy Shield
        ]
    elif family == "spell":
        candidates = [
            ("explicit.stat_2974417149", 1.8),  # #% increased Spell Damage
            ("explicit.stat_2891184298", 3.5),  # #% increased Cast Speed
            ("explicit.stat_2482852589", 1.4),  # #% increased maximum Energy Shield
        ]
    else:
        candidates = [
            ("explicit.stat_2843214518", 1.8),  # #% increased Attack Damage
            ("explicit.stat_681332047", 3.5),  # #% increased Attack Speed
            ("explicit.stat_1839076647", 1.6),  # #% increased Projectile Damage
            ("explicit.stat_2106365538", 1.2),  # #% increased Evasion Rating
        ]

    dmg_map = {
        "fire": "explicit.stat_3962278098",
        "cold": "explicit.stat_3291658075",
        "lightning": "explicit.stat_2231156303",
        "chaos": "explicit.stat_736967255",
        "physical": "explicit.stat_1509134228",
    }
    if dmg_tid := dmg_map.get(dmg_type):
        candidates.append((dmg_tid, 1.5))
    elif dmg_type in ("elemental", ""):
        candidates.append(("explicit.stat_3141070085", 1.5))

    if archetype.get("uses_crit") is True:
        candidates.extend(
            [
                ("explicit.stat_587431675", 1.5),  # #% increased Critical Hit Chance
                ("explicit.stat_3556824919", 1.8),  # #% increased Critical Damage Bonus
            ]
        )

    candidates.append(("explicit.stat_2901986750", 1.2))  # #% to all Elemental Resistances

    for tid, wt in candidates:
        if tid in known:
            weights[tid] = wt
    return weights


def build_preferences(
    source: str,
    category: str | None,
    bundle: EE2Bundle,
    *,
    slot: str | None = None,
) -> dict[str, Any]:
    """Use PoB2's marginal gains for the equipped slot, with explicit deficit bonuses."""
    explicit_slot: str | None = None
    is_jewel = category == "jewel"
    if slot and slot.strip():
        norm_slot = normalize_slot_name(slot)
        jm = _JEWEL_SLOT_RE.fullmatch(norm_slot)
        if jm:
            explicit_slot = f"Jewel {jm.group(1)}"
            is_jewel = True
        elif norm_slot.lower() in ("jewel", "jewels"):
            is_jewel = True
        elif norm_slot in EQUIPMENT_SLOTS:
            explicit_slot = norm_slot
        if not category:
            category = resolve_slot_or_category(explicit_slot or slot)
            if category == "jewel":
                is_jewel = True

    resolved_slot = explicit_slot
    if not resolved_slot and not is_jewel:
        if category and (category == "weapon" or category.startswith("weapon.")):
            resolved_slot = "Weapon 1"
        elif category in ("armour.shield", "armour.quiver", "armour.focus", "armour.buckler"):
            resolved_slot = "Weapon 2"
        else:
            resolved_slot = next(
                (
                    s
                    for s in (*ARMOUR_SLOTS, *JEWELLERY_SLOTS)
                    if resolve_slot_or_category(s) == category
                ),
                None,
            )
    if not is_jewel and (not resolved_slot or not category):
        raise ValueError("from_build requires an equipment category, base or slot preset.")
    if is_jewel and not category:
        category = "jewel"

    measured = None
    with BuildService(bridge=Pob2Bridge(use_daemon=False), owns_bridge=True) as service:
        character = service.load_build(source)
        summary = service.inspect_build(include_item_raw=True)
        raw = summary.get("raw_pob_stats") or {}
        if is_jewel and not resolved_slot:
            resolved_slot = _find_allocated_jewel_slot(summary)
        if resolved_slot:
            try:
                measured = service.compute_slot_trade_weights(resolved_slot, metric="balanced")
            except (RuntimeError, ValueError):
                if not is_jewel:
                    raise
                measured = None

    gaps = {
        element: raw.get(f"Missing{element}Resist")
        for element in ("Fire", "Cold", "Lightning", "Chaos")
        if element != "Chaos" or not raw.get("ChaosInoculation")
    }
    weights: dict[str, float] = {}
    # Scale each resistance point by the current shortfall, up to 4x. Do not also
    # weight individual resistance suffixes already included by these pseudos.
    if category and not category.startswith("weapon") and not is_jewel:
        for element, gap in gaps.items():
            if gap is not None and gap > 0:
                weights[f"pseudo.pseudo_total_{element.lower()}_resistance"] = round(
                    min(100, gap) / 25, 4
                )
    free = raw.get("SpiritUnreserved") if raw.get("SpiritCalculated") else None
    deficit = max(0, -free) if free is not None else None
    if deficit and category in ("armour.chest", "accessory.amulet"):
        weights["explicit:spirit"] = round(min(100, deficit) / 20, 4)
    known = {tid for _, tid, _ in bundle.official_stats_flat}
    measured_labels: list[str] = []
    if measured is not None:
        for entry in measured.weights:
            if entry.weight <= 0 or entry.stat_id not in known:
                continue
            if (
                not is_jewel
                and "Resistance" in entry.stat_label
                and "Penetrate" not in entry.stat_label
            ):
                continue
            if "Spirit" in entry.stat_label and "explicit:spirit" in weights:
                continue
            weights[entry.stat_id] = entry.weight
            measured_labels.append(entry.stat_label)
            if len(weights) >= 10:
                break

    target_ws = weapon_set_for_slot(resolved_slot) if resolved_slot else None
    if measured is not None and measured.main_hit_damage_type:
        dmg_type: str | None = measured.main_hit_damage_type
    elif _is_inactive_target_weapon_set(summary, target_ws) and measured is not None:
        eq_p = measured.equipped_physical_dps or 0.0
        eq_e = measured.equipped_elemental_dps or 0.0
        if eq_e > eq_p:
            dmg_type = "Elemental"
        elif eq_p > eq_e:
            dmg_type = "Physical"
        else:
            dmg_type = None
    else:
        dmg_type = raw.get("MainHitDamageType")

    archetype = _infer_build_archetype(
        raw,
        summary,
        measured_labels,
        target_weapon_set=target_ws,
        damage_type=dmg_type,
    )
    if not weights and is_jewel:
        weights = _fallback_jewel_weights(raw, archetype, known)
    if not weights:
        raise ValueError(
            f"No positive PoB2 trade weights for {resolved_slot or category}. "
            "Check the selected build."
        )

    # Trade2 excludes jewellery, quivers, and jewels entirely for an attribute range,
    # even a maximum. These bases have no attribute requirements.
    has_attributes = (
        not is_jewel and resolved_slot not in JEWELLERY_SLOTS and category != "armour.quiver"
    )
    is_attack_weapon = bool(
        category
        and (
            category == "weapon"
            or (category.startswith("weapon.") and category not in _CASTER_WEAPON_CATEGORIES)
        )
    )
    min_pdps: float | None = None
    min_edps: float | None = None
    min_dps: float | None = None
    if is_attack_weapon and measured is not None:
        eq_pdps = measured.equipped_physical_dps
        eq_edps = measured.equipped_elemental_dps
        eq_tdps = measured.equipped_total_dps
        if dmg_type == "Physical":
            if eq_pdps and eq_pdps > 0:
                min_pdps = eq_pdps
            elif eq_tdps and eq_tdps > 0:
                min_dps = eq_tdps
        else:
            total_cand = (
                eq_tdps
                if (eq_tdps and eq_tdps > 0)
                else ((eq_pdps or 0.0) + (eq_edps or 0.0) or None)
            )
            if total_cand and total_cand > 0:
                min_dps = round(float(total_cand), 1)
            if (
                eq_edps
                and eq_edps > 0
                and (not eq_pdps or eq_edps >= 0.8 * (total_cand or eq_edps))
            ):
                min_edps = round(float(eq_edps), 1)

    return {
        "slot": resolved_slot,
        "skill": character.main_skill,
        "damage_type": dmg_type,
        "archetype": archetype,
        "semantic_profile": BuildSemanticProfile.from_summary(
            {**summary, "weaponSet": target_ws} if target_ws is not None else summary
        ).model_dump(mode="json"),
        "missing_resistance": gaps,
        "spirit_deficit": deficit,
        "max_level": None if is_jewel else character.level,
        "max_str": raw.get("Str") if has_attributes else None,
        "max_dex": raw.get("Dex") if has_attributes else None,
        "max_int": raw.get("Int") if has_attributes else None,
        "min_spirit": deficit if deficit and category == "weapon.sceptre" else None,
        "min_pdps": min_pdps,
        "min_edps": min_edps,
        "min_dps": min_dps,
        "weights": weights,
    }
