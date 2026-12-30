# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Structured build profile bridge from `pob4agents` / `poe2_ninja_character` to loot filters."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from poe2brain.config import get_gamedata_db_path
from poe2brain.filters.coop import (
    _build_filter_context_from_parts,
    _dedup_preserve_order,
    extract_build_filter_context_from_xml,
    merge_build_filter_contexts,
)
from poe2brain.filters.grammar import FilterGamedataIndex, get_filter_gamedata_index
from poe2brain.models.common import coerce_str_list
from poe2brain.models.filters import BuildFilterContext, StrictnessTier

BudgetTierName = Literal["starter", "mid", "endgame", "high_investment"]

BUDGET_TIER_STRICTNESS: dict[BudgetTierName, StrictnessTier] = {
    "starter": StrictnessTier.REGULAR,
    "mid": StrictnessTier.SEMI_STRICT,
    "endgame": StrictnessTier.STRICT,
    "high_investment": StrictnessTier.VERY_STRICT,
}

BUDGET_TIER_MIN_ILVL: dict[BudgetTierName, int] = {
    "starter": 75,
    "mid": 81,
    "endgame": 82,
    "high_investment": 82,
}

_BUDGET_TIER_ALIASES: dict[str, BudgetTierName] = {
    "starter": "starter",
    "league_start": "starter",
    "leaguestart": "starter",
    "budget": "starter",
    "low": "starter",
    "mid": "mid",
    "medium": "mid",
    "midgame": "mid",
    "endgame": "endgame",
    "late": "endgame",
    "high": "high_investment",
    "high_investment": "high_investment",
    "uber": "high_investment",
    "mirror": "high_investment",
}

STAT_GAP_BASES: dict[str, tuple[str, ...]] = {
    "strength": ("Amber Amulet", "Stellar Amulet"),
    "str": ("Amber Amulet", "Stellar Amulet"),
    "dexterity": ("Jade Amulet", "Stellar Amulet"),
    "dex": ("Jade Amulet", "Stellar Amulet"),
    "intelligence": ("Lapis Amulet", "Stellar Amulet"),
    "int": ("Lapis Amulet", "Stellar Amulet"),
    "spirit": ("Solar Amulet",),
    "attributes": ("Stellar Amulet",),
}


@lru_cache(maxsize=4)
def _load_unique_base_map(db_path_str: str) -> dict[str, str]:
    """Load lowercase unique name -> live PoE2 base_type from bundled `poe2.sqlite`."""
    con = sqlite3.connect(f"file:{db_path_str}?mode=ro", uri=True)
    try:
        mapping: dict[str, str] = {}
        for name, base_type in con.execute(
            "SELECT name, base_type FROM uniques "
            "WHERE is_live_poe2 = 1 AND name IS NOT NULL AND base_type IS NOT NULL"
        ):
            nm = str(name).strip()
            bt = str(base_type).strip()
            if nm and bt:
                mapping[nm.lower()] = bt
        return mapping
    finally:
        con.close()


def normalize_budget_tier(raw: str | None) -> BudgetTierName | None:
    if raw is None or not str(raw).strip():
        return None
    norm = str(raw).strip().lower().replace("-", "_").replace(" ", "_")
    if norm not in _BUDGET_TIER_ALIASES:
        valid = ", ".join(BUDGET_TIER_STRICTNESS)
        raise ValueError(f"Unsupported budget_tier {raw!r} (expected one of: {valid}).")
    return _BUDGET_TIER_ALIASES[norm]


def resolve_unique_bases(
    unique_names: Sequence[str],
    index: FilterGamedataIndex,
) -> tuple[list[str], dict[str, str]]:
    """Map unique item names to live PoE2 BaseTypes validated against `FilterGamedataIndex`."""
    unique_map = _load_unique_base_map(str(get_gamedata_db_path()))
    bases: list[str] = []
    resolved: dict[str, str] = {}
    for raw in unique_names:
        cleaned = str(raw).strip()
        if not cleaned:
            continue
        base = unique_map.get(cleaned.lower())
        if base is None and cleaned in index.live_poe2_basetypes:
            base = cleaned
        if (
            base
            and base in index.live_poe2_basetypes
            and base not in index.dormant_or_removed_basetypes
        ):
            resolved[cleaned] = base
            if base not in bases:
                bases.append(base)
    return bases, resolved


def _resolve_live_basetypes(
    raw_names: Sequence[str],
    index: FilterGamedataIndex,
) -> list[str]:
    ci_lookup = {bt.lower(): bt for bt in index.basetype_to_classes}
    out: list[str] = []
    for raw in raw_names:
        cleaned = str(raw).strip()
        if not cleaned:
            continue
        canon = cleaned if cleaned in index.basetype_to_classes else ci_lookup.get(cleaned.lower())
        if (
            canon
            and canon in index.live_poe2_basetypes
            and canon not in index.dormant_or_removed_basetypes
            and canon not in out
        ):
            out.append(canon)
    return out


def _first_float(mapping: Mapping[str, Any], *keys: str) -> float | None:
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return float(val)
    return None


def _first_str(mapping: Mapping[str, Any], *keys: str) -> str | None:
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _extract_pob4agents_items(payload: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """Extract equipped base names and unique titles from `pob2 items --json` or `ninja` JSON."""
    raw_bases: list[str] = []
    uniques: list[str] = []

    raw_items = payload.get("items") or payload.get("equipped_items") or []
    if isinstance(raw_items, Sequence) and not isinstance(raw_items, (str, bytes)):
        for item in raw_items:
            if not isinstance(item, Mapping):
                continue
            bname = _first_str(item, "baseName", "base_type", "baseType", "base")
            if bname and bname != "Unknown":
                raw_bases.append(bname)
            rarity = str(item.get("rarity") or "").strip().lower()
            if rarity == "unique":
                title = _first_str(item, "title", "name")
                if title:
                    uniques.append(title.split(",", 1)[0].strip())
    return raw_bases, uniques


def _normalize_resist_gaps(raw_gaps: Sequence[str]) -> list[str]:
    valid = {"fire", "cold", "lightning", "chaos"}
    out: list[str] = []
    for raw in raw_gaps:
        tok = str(raw).strip().lower().removesuffix("_resist").removesuffix(" resist")
        if tok in valid and tok not in out:
            out.append(tok)
    return out


def _normalize_stat_gaps(
    raw_gaps: Sequence[str],
    attr_deficits: Mapping[str, Any] | None,
) -> list[str]:
    out: list[str] = []
    alias_map = {
        "str": "strength",
        "strength": "strength",
        "dex": "dexterity",
        "dexterity": "dexterity",
        "int": "intelligence",
        "intelligence": "intelligence",
        "spirit": "spirit",
        "attr": "attributes",
        "attributes": "attributes",
    }
    for raw in raw_gaps:
        canon = alias_map.get(str(raw).strip().lower())
        if canon and canon not in out:
            out.append(canon)
    if isinstance(attr_deficits, Mapping):
        for key, val in attr_deficits.items():
            canon = alias_map.get(str(key).strip().lower())
            if not canon:
                continue
            is_deficit = (
                (isinstance(val, (int, float)) and not isinstance(val, bool) and val != 0)
                or (isinstance(val, bool) and val)
            )
            if is_deficit and canon not in out:
                out.append(canon)
    return out


def coerce_build_profile_mapping(profile: Mapping[str, Any] | str | Path) -> dict[str, Any]:
    """Parse a structured build profile dict, JSON string, or `.json` file path once at boundary."""
    if isinstance(profile, Mapping):
        return dict(profile)
    if isinstance(profile, Path):
        data = json.loads(profile.read_text(encoding="utf-8"))
    else:
        trimmed = str(profile).strip()
        if not trimmed:
            raise ValueError("build_profile cannot be empty.")
        if trimmed.startswith("{"):
            data = json.loads(trimmed)
        else:
            cand = Path(trimmed).expanduser()
            if not cand.is_file():
                raise FileNotFoundError(f"Build profile JSON file not found: {profile}")
            data = json.loads(cand.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("build_profile must be a JSON object.")
    return data


def parse_build_profile(
    profile: Mapping[str, Any] | str | Path,
    *,
    index: FilterGamedataIndex | None = None,
) -> BuildFilterContext:
    """Convert a `pob4agents` export, `poe2_ninja_character` JSON, or agent profile dict into
    a validated `BuildFilterContext` for precision loot filter generation."""
    idx = index or get_filter_gamedata_index()
    raw = coerce_build_profile_mapping(profile)

    # Support combined wrapper `{"summary": ..., "items": ...}` or `{"character": ...}`
    merged: dict[str, Any] = dict(raw)
    for wrapper_key in ("summary", "diagnose", "character"):
        nested = raw.get(wrapper_key)
        if isinstance(nested, Mapping):
            for k, v in nested.items():
                merged.setdefault(k, v)
    items_wrapper = raw.get("items")
    if isinstance(items_wrapper, Mapping) and "items" in items_wrapper:
        merged["items"] = items_wrapper["items"]

    # If a `pob_code` / `pob_xml` is embedded (e.g. `poe2_ninja_character`), parse it as baseline.
    base_ctx: BuildFilterContext | None = None
    embedded_pob = _first_str(merged, "pob_code", "pob_xml", "xml")
    if embedded_pob:
        base_ctx = extract_build_filter_context_from_xml(embedded_pob, index=idx)

    build_meta = (
        merged.get("build")
        if isinstance(merged.get("build"), Mapping)
        else merged.get("buildInfo")
        if isinstance(merged.get("buildInfo"), Mapping)
        else {}
    )
    defence = (
        merged.get("defence")
        if isinstance(merged.get("defence"), Mapping)
        else merged.get("coreStats")
        if isinstance(merged.get("coreStats"), Mapping)
        else {}
    )

    class_name = _first_str(merged, "class_name", "className", "class") or _first_str(
        build_meta, "className", "class_name", "class"
    )
    ascendancy_name = _first_str(
        merged, "ascendancy_name", "ascendClassName", "ascendancy"
    ) or _first_str(build_meta, "ascendClassName", "ascendancy_name", "ascendancy")
    raw_level = (
        merged.get("level")
        or build_meta.get("level")
        or (base_ctx.level if base_ctx else 85)
    )
    level = max(1, min(100, int(raw_level)))
    main_skill = _first_str(merged, "main_skill", "mainSkill", "activeSkill") or _first_str(
        build_meta, "mainSkill", "main_skill"
    )
    if not main_skill and isinstance(merged.get("skills"), Sequence) and not isinstance(
        merged.get("skills"), (str, bytes)
    ):
        first_skill = merged["skills"][0] if merged["skills"] else None
        if isinstance(first_skill, str):
            main_skill = first_skill.strip() or None
        elif isinstance(first_skill, Mapping):
            main_skill = _first_str(first_skill, "name", "skill", "mainSkill")

    item_bases, item_uniques = _extract_pob4agents_items(merged)
    weapon_bases = coerce_str_list(merged.get("weapon_bases"), split_delimiters=True, dedupe=True)
    armour_bases = coerce_str_list(merged.get("armour_bases"), split_delimiters=True, dedupe=True)
    explicit_target_bases = coerce_str_list(
        merged.get("target_bases") or merged.get("upgrade_bases"),
        split_delimiters=True,
        dedupe=True,
    )
    equipped_bases = _dedup_preserve_order(
        [
            *coerce_str_list(merged.get("equipped_bases"), split_delimiters=True, dedupe=True),
            *item_bases,
            *weapon_bases,
            *armour_bases,
        ]
    )

    fire_res = _first_float(defence, "FireResist", "fire_resist")
    cold_res = _first_float(defence, "ColdResist", "cold_resist")
    light_res = _first_float(defence, "LightningResist", "lightning_resist")
    chaos_res = _first_float(defence, "ChaosResist", "chaos_resist")

    ctx = _build_filter_context_from_parts(
        class_name=class_name or (base_ctx.class_name if base_ctx else None),
        ascendancy_name=ascendancy_name or (base_ctx.ascendancy_name if base_ctx else None),
        level=level,
        main_skill=main_skill or (base_ctx.main_skill if base_ctx else None),
        raw_base_names=equipped_bases,
        armour=_first_float(defence, "Armour", "armour") or 0.0,
        evasion=_first_float(defence, "Evasion", "evasion") or 0.0,
        energy_shield=_first_float(defence, "EnergyShield", "energy_shield") or 0.0,
        fire_resist=fire_res,
        cold_resist=cold_res,
        lightning_resist=light_res,
        chaos_resist=chaos_res,
        idx=idx,
    )

    if base_ctx is not None:
        ctx = merge_build_filter_contexts([base_ctx, ctx])

    # Explicit overrides & build-specific targets (zero LuaJIT required)
    explicit_resists = _normalize_resist_gaps(
        [
            *coerce_str_list(merged.get("resist_gaps"), split_delimiters=True, dedupe=True),
            *coerce_str_list(merged.get("uncapped_resists"), split_delimiters=True, dedupe=True),
        ]
    )
    # Also detect tight overcap (<10%) from pob4agents defence snapshot when resists sit at 75.
    for res_name, overcap_key in (
        ("fire", "FireResistOverCap"),
        ("cold", "ColdResistOverCap"),
        ("lightning", "LightningResistOverCap"),
    ):
        overcap = _first_float(defence, overcap_key)
        if overcap is not None and overcap < 0 and res_name not in explicit_resists:
            explicit_resists.append(res_name)
    ctx.uncapped_resists = _dedup_preserve_order([*ctx.uncapped_resists, *explicit_resists])

    # Negative Spirit unreserved in pob4agents defence indicates a Spirit gap.
    extra_stat_gaps = coerce_str_list(merged.get("stat_gaps"), split_delimiters=True, dedupe=True)
    spirit_unres = _first_float(defence, "SpiritUnreserved", "spirit_unreserved")
    if spirit_unres is not None and spirit_unres < 0:
        extra_stat_gaps.append("spirit")
    attr_deficits = merged.get("attrDeficits") or merged.get("attr_deficits")
    ctx.stat_gaps = _normalize_stat_gaps(
        extra_stat_gaps,
        attr_deficits if isinstance(attr_deficits, Mapping) else None,
    )

    ctx.target_bases = _resolve_live_basetypes(
        _dedup_preserve_order([*weapon_bases, *armour_bases, *explicit_target_bases]),
        idx,
    )

    raw_uniques = _dedup_preserve_order(
        [
            *coerce_str_list(merged.get("target_uniques"), split_delimiters=True, dedupe=True),
            *coerce_str_list(merged.get("uniques"), split_delimiters=True, dedupe=True),
            *item_uniques,
        ]
    )
    ctx.target_uniques = raw_uniques

    raw_crafting = _dedup_preserve_order(
        [
            *coerce_str_list(merged.get("target_omens"), split_delimiters=True, dedupe=True),
            *coerce_str_list(merged.get("crafting_currencies"), split_delimiters=True, dedupe=True),
            *coerce_str_list(
                merged.get("target_crafting_items"), split_delimiters=True, dedupe=True
            ),
        ]
    )
    ctx.target_crafting_items = _resolve_live_basetypes(raw_crafting, idx)

    ctx.budget_tier = normalize_budget_tier(merged.get("budget_tier"))
    raw_min_ilvl = merged.get("min_ilvl")
    if raw_min_ilvl is not None:
        ilvl_val = int(raw_min_ilvl)
        if not (1 <= ilvl_val <= 100):
            raise ValueError(f"build_profile min_ilvl must be in [1, 100], got {ilvl_val}.")
        ctx.min_ilvl = ilvl_val
    elif ctx.budget_tier is not None:
        ctx.min_ilvl = BUDGET_TIER_MIN_ILVL[ctx.budget_tier]

    return ctx


def summarize_build_tailoring(
    ctx: BuildFilterContext,
    index: FilterGamedataIndex,
) -> dict[str, Any]:
    """Return compact audit metadata describing what build-aware highlights were compiled."""
    unique_bases, unique_map = resolve_unique_bases(ctx.target_uniques, index)
    stat_gap_bases: list[str] = []
    for gap in ctx.stat_gaps:
        for base in STAT_GAP_BASES.get(gap, ()):
            if base in index.live_poe2_basetypes and base not in stat_gap_bases:
                stat_gap_bases.append(base)
    return {
        "class_name": ctx.class_name,
        "ascendancy_name": ctx.ascendancy_name,
        "main_skill": ctx.main_skill,
        "level": ctx.level,
        "budget_tier": ctx.budget_tier,
        "min_ilvl": ctx.min_ilvl,
        "weapon_filter_classes": list(ctx.weapon_filter_classes),
        "offhand_filter_classes": list(ctx.offhand_filter_classes),
        "target_bases": list(ctx.target_bases),
        "target_uniques_resolved": unique_map,
        "target_unique_bases": unique_bases,
        "target_crafting_items": list(ctx.target_crafting_items),
        "uncapped_resists": list(ctx.uncapped_resists),
        "stat_gaps": list(ctx.stat_gaps),
        "stat_gap_bases": stat_gap_bases,
    }
