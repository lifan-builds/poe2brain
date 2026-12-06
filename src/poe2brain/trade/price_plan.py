# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Smart affix prioritization and progressive query relaxation for PoE2 price checks."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from poe2brain.models.common import AffixSide
from poe2brain.models.items import ItemRarity, ModDomain, ParsedItem, ParsedMod
from poe2brain.trade.ee2_bundle import EE2Bundle, get_default_bundle
from poe2brain.trade.stat_matcher import (
    DISCRETE_EXACT_MIN_RE,
    MatchedStat,
    _build_item_query_skeleton,
    build_item_trade_query,
    cap_unauth_stat_groups,
    match_item_trade_mods,
)

USES_REMAINING_TRADE_ID = "pseudo.pseudo_number_of_uses_remaining"
PSEUDO_TOTAL_ELE_RES_TRADE_ID = "pseudo.pseudo_total_elemental_resistance"
PSEUDO_TOTAL_CHAOS_RES_TRADE_ID = "pseudo.pseudo_total_chaos_resistance"

_TABLET_FALLBACK_TOP_RE = re.compile(
    r"(?:quantity of items found|rarity of items found|monster rarity|pack size"
    r"|rare monsters|waystones? found|wombgifts?|hiveblood|simulacrum splinters?"
    r"|logbooks?|runic monsters?|verisium|omens?|additional reroll|tribute"
    r"|additional breach|dropped by map boss)",
    re.I,
)
_TABLET_FALLBACK_HIGH_RE = re.compile(
    r"(?:effectiveness|experience|chance to contain .+ boss|additional random modifiers?"
    r"|defer|cost to reroll|abyssal depths|desecrated)",
    re.I,
)
_TABLET_FALLBACK_LOW_RE = re.compile(
    r"(?:gold found|chance to contain|rare chests?|rogue exile|summoning circle|shrines?)",
    re.I,
)

_GEAR_FILLER_RE = re.compile(
    r"(?:light radius|thorns|reflects?\s+#|reduced attribute requirements?"
    r"|stun threshold|stun (?:and block )?recovery|block recovery"
    r"|gain # (?:life|mana) per (?:enemy killed|kill)"
    r"|regenerate #(?:\.\d+)? life per second"
    r"|flask charges?|charm charges?|knockback|chance to flee|gold found"
    r"|freeze threshold|electrocute threshold|ailment threshold|daze)",
    re.I,
)

_GEAR_TOP_DRIVER_RE = re.compile(
    r"(?:increased movement speed|to spirit|critical hit chance|critical damage bonus"
    r"|increased attack speed|increased cast speed|gain #% of damage as extra"
    r"|to maximum life|to maximum energy shield|increased energy shield"
    r"|to chaos resistance|increased physical damage|adds # to # .+ damage"
    r"|rarity of items found|maximum honour|honour resistance"
    r"|merchants? have # additional|bosses drop # additional|quantity of relics)",
    re.I,
)

_GEAR_SECONDARY_RE = re.compile(
    r"(?:to (?:fire|cold|lightning|all elemental) resistance"
    r"|to (?:strength|dexterity|intelligence|all attributes)"
    r"|to maximum mana|increased spell damage|increased elemental damage"
    r"|increased (?:attack|projectile|lightning|cold|fire|chaos|minion) damage"
    r"|evasion rating|armour|block chance|area of effect|skill effect duration"
    r"|minion (?:maximum life|attack and cast speed))",
    re.I,
)


@dataclass(slots=True)
class ScoredItemMod:
    mod: ParsedMod
    matched: MatchedStat
    tier: int  # 4=uses anchor, 3=top driver, 2=high/secondary, 1=mid/tertiary, 0=filler
    score: float
    reason: str
    is_uses_anchor: bool = False
    affix_side: str | None = None

    @property
    def display_label(self) -> str:
        return self.mod.raw_text.strip() or self.matched.ref


@dataclass(slots=True)
class PriceQueryStep:
    strategy: str
    payload: dict[str, Any]
    matched_filters: list[str]
    dropped_filters: list[str]
    roll_tolerance: float


@dataclass(slots=True)
class PriceCheckPlan:
    steps: list[PriceQueryStep] = field(default_factory=list)
    extra_warnings: list[str] = field(default_factory=list)
    scored_mods: list[ScoredItemMod] = field(default_factory=list)


def _load_tablet_record(item: ParsedItem) -> Any | None:
    try:
        from poe2brain.knowledge.tablet.catalog import get_tablet_catalog, resolve_tablet_slug

        catalog = get_tablet_catalog()
        slug = resolve_tablet_slug(item.base_type or item.name or "", catalog)
        return catalog.get(slug)
    except (KeyError, OSError, ValueError):
        return None


def _score_tablet_mod(
    mod: ParsedMod,
    matched: MatchedStat,
    tablet_rec: Any | None,
) -> ScoredItemMod:
    if USES_REMAINING_TRADE_ID in matched.trade_ids or "uses remaining" in matched.ref.lower():
        return ScoredItemMod(
            mod=mod,
            matched=matched,
            tier=4,
            score=100.0,
            reason="uses_remaining",
            is_uses_anchor=True,
            affix_side="implicit",
        )

    if tablet_rec is not None:
        from poe2brain.knowledge.tablet.inspect import _match_tablet_explicit_mod

        pool = [*tablet_rec.prefixes, *tablet_rec.suffixes]
        hit, roll_q = _match_tablet_explicit_mod(
            mod.raw_text,
            mod.affix_name,
            mod.affix_side,
            mod.values,
            pool,
        )
        if hit is not None:
            tags = set(hit.value_tags)
            rq_frac = (roll_q / 100.0) if roll_q is not None else 0.5
            if "top_tier" in tags:
                return ScoredItemMod(
                    mod=mod,
                    matched=matched,
                    tier=3,
                    score=90.0 + 10.0 * rq_frac,
                    reason="tablet:top_tier",
                    affix_side=hit.affix_side,
                )
            if "high_value" in tags:
                return ScoredItemMod(
                    mod=mod,
                    matched=matched,
                    tier=2,
                    score=70.0 + 10.0 * rq_frac,
                    reason="tablet:high_value",
                    affix_side=hit.affix_side,
                )
            if "mid_value" in tags:
                return ScoredItemMod(
                    mod=mod,
                    matched=matched,
                    tier=1,
                    score=45.0 + 10.0 * rq_frac,
                    reason="tablet:mid_value",
                    affix_side=hit.affix_side,
                )
            label = "tablet:low_value" if "low_value" in tags else "tablet:utility"
            return ScoredItemMod(
                mod=mod,
                matched=matched,
                tier=0,
                score=15.0 + 5.0 * rq_frac,
                reason=label,
                affix_side=hit.affix_side,
            )

    text = f"{mod.raw_text} {matched.ref}"
    side = mod.affix_side.value if mod.affix_side in (AffixSide.PREFIX, AffixSide.SUFFIX) else None
    if _TABLET_FALLBACK_TOP_RE.search(text):
        return ScoredItemMod(
            mod=mod,
            matched=matched,
            tier=3,
            score=88.0,
            reason="tablet:top_tier",
            affix_side=side,
        )
    if _TABLET_FALLBACK_HIGH_RE.search(text):
        return ScoredItemMod(
            mod=mod,
            matched=matched,
            tier=2,
            score=68.0,
            reason="tablet:high_value",
            affix_side=side,
        )
    if _TABLET_FALLBACK_LOW_RE.search(text):
        return ScoredItemMod(
            mod=mod,
            matched=matched,
            tier=0,
            score=14.0,
            reason="tablet:low_value",
            affix_side=side,
        )
    return ScoredItemMod(
        mod=mod,
        matched=matched,
        tier=1,
        score=42.0,
        reason="tablet:mid_value",
        affix_side=side,
    )


def _score_gear_mod(
    mod: ParsedMod,
    matched: MatchedStat,
    trade_category: str | None,
) -> ScoredItemMod:
    side = mod.affix_side.value if mod.affix_side in (AffixSide.PREFIX, AffixSide.SUFFIX) else None
    tier_bonus = 3.0 if (mod.display_tier is not None and mod.display_tier <= 2) else 0.0
    if mod.domain == ModDomain.DESECRATED:
        tier_bonus += 2.0

    if mod.domain == ModDomain.FRACTURED:
        return ScoredItemMod(
            mod=mod,
            matched=matched,
            tier=3,
            score=98.0 + tier_bonus,
            reason="fractured",
            affix_side=side,
        )

    raw_and_ref = f"{mod.raw_text} {matched.ref}"
    if matched.discrete_exact or DISCRETE_EXACT_MIN_RE.search(raw_and_ref):
        return ScoredItemMod(
            mod=mod,
            matched=matched,
            tier=3,
            score=95.0 + tier_bonus,
            reason="discrete_breakpoint",
            affix_side=side,
        )

    if _GEAR_FILLER_RE.search(matched.ref) or _GEAR_FILLER_RE.search(mod.raw_text):
        return ScoredItemMod(
            mod=mod,
            matched=matched,
            tier=0,
            score=10.0,
            reason="filler",
            affix_side=side,
        )

    if _GEAR_TOP_DRIVER_RE.search(matched.ref) or _GEAR_TOP_DRIVER_RE.search(mod.raw_text):
        low = matched.ref.lower()
        base = 86.0
        if "movement speed" in low:
            base = 94.0 if trade_category == "armour.boots" else 86.0
        elif "to spirit" in low:
            base = 93.0
        elif "critical" in low or "attack speed" in low or "cast speed" in low:
            base = 88.0
        elif "honour" in low or "relic" in low or "merchants" in low:
            base = 90.0 if trade_category == "sanctum.relic" else 84.0
        return ScoredItemMod(
            mod=mod,
            matched=matched,
            tier=3,
            score=base + tier_bonus,
            reason="core_driver",
            affix_side=side,
        )

    if _GEAR_SECONDARY_RE.search(matched.ref) or _GEAR_SECONDARY_RE.search(mod.raw_text):
        low = matched.ref.lower()
        base = 72.0 if "resistance" in low else 67.0
        return ScoredItemMod(
            mod=mod,
            matched=matched,
            tier=2,
            score=base + tier_bonus,
            reason="secondary_driver",
            affix_side=side,
        )

    return ScoredItemMod(
        mod=mod,
        matched=matched,
        tier=1,
        score=42.0 + tier_bonus,
        reason="tertiary",
        affix_side=side,
    )


def score_item_mods(
    item: ParsedItem,
    matched_pairs: Sequence[tuple[ParsedMod, MatchedStat]],
    *,
    trade_category: str | None,
) -> list[ScoredItemMod]:
    """Score all matched mods on `item` into value tiers (0=filler .. 3=top driver, 4=anchor)."""
    tablet_rec = _load_tablet_record(item) if trade_category == "map.tablet" else None
    scored: list[ScoredItemMod] = []
    for mod, matched in matched_pairs:
        if trade_category == "map.tablet":
            scored.append(_score_tablet_mod(mod, matched, tablet_rec))
        else:
            scored.append(_score_gear_mod(mod, matched, trade_category))
    return scored


_WEAPON_LOCAL_DMG_RE = re.compile(
    r"(?:^\d+(?:\.\d+)?%?\s+increased\s+physical\s+damage$"
    r"|^#%?\s+increased\s+physical\s+damage$"
    r"|^adds\s+(?:#|\d+(?:\.\d+)?)\s+to\s+(?:#|\d+(?:\.\d+)?)\s+"
    r"(?:physical|fire|cold|lightning|chaos)\s+damage$"
    r"|^(?:\d+(?:\.\d+)?|#)%?\s+increased\s+attack\s+speed$)",
    re.I,
)

_WEAPON_CLASSES_WITH_DPS: frozenset[str] = frozenset(
    {
        "weapon.bow",
        "weapon.crossbow",
        "weapon.warstaff",
        "weapon.spear",
        "weapon.onemace",
        "weapon.twomace",
        "weapon.onesword",
        "weapon.twosword",
        "weapon.oneaxe",
        "weapon.twoaxe",
        "weapon.claw",
        "weapon.dagger",
        "weapon.runedagger",
        "weapon.flail",
        "weapon.talisman",
        "weapon.wand",
        "weapon.sceptre",
        "weapon.staff",
    }
)


def _is_weapon_local_damage_mod(sm: ScoredItemMod) -> bool:
    """Return True when a weapon mod's contribution is already captured by weapon DPS filters."""
    ref_clean = re.sub(r"\s+", " ", sm.matched.ref.strip())
    raw_clean = re.sub(r"\s+", " ", sm.mod.raw_text.strip())
    return bool(_WEAPON_LOCAL_DMG_RE.match(ref_clean) or _WEAPON_LOCAL_DMG_RE.match(raw_clean))


def _weapon_dps_filter_bounds(
    item: ParsedItem,
    *,
    dps_factor: float,
    include_secondary_dps: bool = True,
) -> tuple[dict[str, dict[str, float]], list[str]]:
    """Compute `equipment_filters.filters` DPS thresholds (`pdps`/`edps`/`dps`) for a weapon."""
    tot = item.total_dps
    if tot is None or tot <= 0:
        return {}, []
    pdps = item.physical_dps or 0.0
    edps = item.elemental_dps or 0.0
    out_filters: dict[str, dict[str, float]] = {}
    labels: list[str] = []
    pct_int = int(round(dps_factor * 100))

    if pdps >= 0.75 * tot and edps < 0.15 * tot:
        min_p = round(pdps * dps_factor, 1)
        out_filters["pdps"] = {"min": min_p}
        labels.append(f"Weapon pDPS >= {min_p:g} ({pct_int}% of {pdps:g})")
    elif edps >= 0.75 * tot and pdps < 0.15 * tot:
        min_e = round(edps * dps_factor, 1)
        out_filters["edps"] = {"min": min_e}
        labels.append(f"Weapon eDPS >= {min_e:g} ({pct_int}% of {edps:g})")
    else:
        min_d = round(tot * dps_factor, 1)
        out_filters["dps"] = {"min": min_d}
        labels.append(f"Weapon DPS >= {min_d:g} ({pct_int}% of {tot:g})")
        if include_secondary_dps and pdps >= 0.50 * tot:
            sec_factor = max(0.75, dps_factor - 0.05)
            min_p = round(pdps * sec_factor, 1)
            out_filters["pdps"] = {"min": min_p}
            labels.append(f"Weapon pDPS >= {min_p:g} ({int(round(sec_factor * 100))}% of {pdps:g})")
        elif include_secondary_dps and edps >= 0.50 * tot:
            sec_factor = max(0.75, dps_factor - 0.05)
            min_e = round(edps * sec_factor, 1)
            out_filters["edps"] = {"min": min_e}
            labels.append(f"Weapon eDPS >= {min_e:g} ({int(round(sec_factor * 100))}% of {edps:g})")
    return out_filters, labels


_SINGLE_ELE_RES_RE = re.compile(
    r"^[+-]?(?:#|\d+(?:\.\d+)?)%?\s+to\s+(?:fire|cold|lightning)\s+resistance$",
    re.I,
)
_DUAL_ELE_RES_RE = re.compile(
    r"^[+-]?(?:#|\d+(?:\.\d+)?)%?\s+to\s+(?:fire|cold|lightning)\s+and\s+"
    r"(?:fire|cold|lightning)\s+resistances?$",
    re.I,
)
_ALL_ELE_RES_RE = re.compile(
    r"^[+-]?(?:#|\d+(?:\.\d+)?)%?\s+to\s+all\s+elemental\s+resistances?$",
    re.I,
)
_SINGLE_CHAOS_RES_RE = re.compile(
    r"^[+-]?(?:#|\d+(?:\.\d+)?)%?\s+to\s+chaos\s+resistance$",
    re.I,
)
_ELE_CHAOS_RES_RE = re.compile(
    r"^[+-]?(?:#|\d+(?:\.\d+)?)%?\s+to\s+(?:fire|cold|lightning)\s+and\s+chaos\s+resistances?$",
    re.I,
)


def _classify_resist_contribution(sm: ScoredItemMod) -> tuple[float, float]:
    """Return `(ele_res_total, chaos_res_total)` contributed by a non-fractured resist mod.

    Fractured resistance mods return `(0.0, 0.0)` so fractured anchors are never collapsed.
    `+X% to all Elemental Resistances` contributes `3 * X` to total Elemental Resistance;
    dual elemental resistances (`Fire and Cold`, etc.) contribute `2 * X`.
    """
    if sm.mod.domain == ModDomain.FRACTURED:
        return 0.0, 0.0
    val = sm.matched.value
    if val is None and sm.mod.values:
        val = sm.mod.values[0]
    if val is None or val <= 0:
        return 0.0, 0.0
    ref_clean = re.sub(r"\s+", " ", sm.matched.ref.strip())
    raw_clean = re.sub(r"\s+", " ", sm.mod.raw_text.strip())
    for txt in (ref_clean, raw_clean):
        if _ALL_ELE_RES_RE.match(txt):
            return 3.0 * float(val), 0.0
        if _DUAL_ELE_RES_RE.match(txt):
            return 2.0 * float(val), 0.0
        if _ELE_CHAOS_RES_RE.match(txt):
            return float(val), float(val)
        if _SINGLE_ELE_RES_RE.match(txt):
            return float(val), 0.0
        if _SINGLE_CHAOS_RES_RE.match(txt):
            return 0.0, float(val)
    return 0.0, 0.0


def _build_payload_for_selection(
    item: ParsedItem,
    *,
    selected_mods: Sequence[ScoredItemMod],
    all_mods: Sequence[ScoredItemMod],
    strategy: str,
    status: str,
    roll_tolerance: float,
    collapse_to_explicit: bool,
    max_price_exalted: float | None,
    uses_min_override: int | None,
    uses_max_override: int | None,
    drop_rune_sockets: bool,
    bundle: EE2Bundle,
    equipment_dps_filters: dict[str, dict[str, float]] | None = None,
    equipment_dps_labels: Sequence[str] = (),
    dps_covered_mod_ids: set[int] | None = None,
    extra_and_filters: Sequence[dict[str, Any]] = (),
    extra_matched_labels: Sequence[str] = (),
    dropped_reason_overrides: dict[int, str] | None = None,
) -> PriceQueryStep:
    fuzzy_pct = max(0.0, (1.0 - roll_tolerance) * 100.0)
    query, and_filters, filters_block, _cat, _exp = _build_item_query_skeleton(
        item,
        status=status,
        roll_tolerance=roll_tolerance,
        collapse_to_explicit=collapse_to_explicit,
        max_price_exalted=max_price_exalted,
        drop_rune_sockets=drop_rune_sockets,
        bundle=bundle,
    )
    extra_stat_groups: list[dict[str, Any]] = []
    selected_ids = {id(sm) for sm in selected_mods}
    covered_ids = dps_covered_mod_ids or set()
    reason_overrides = dropped_reason_overrides or {}
    matched_labels: list[str] = [*equipment_dps_labels, *extra_matched_labels]
    dropped_labels: list[str] = []

    if equipment_dps_filters:
        eq_f = filters_block.setdefault("equipment_filters", {"filters": {}})["filters"]
        for k, v in equipment_dps_filters.items():
            eq_f[k] = dict(v)

    for flt in extra_and_filters:
        and_filters.append(dict(flt))

    for sm in all_mods:
        if id(sm) not in selected_ids:
            if id(sm) in reason_overrides:
                reason_lbl = reason_overrides[id(sm)]
            elif id(sm) in covered_ids:
                reason_lbl = "covered by weapon DPS"
            else:
                reason_lbl = sm.reason
            dropped_labels.append(f"{sm.display_label} ({reason_lbl})")
            continue
        if sm.is_uses_anchor:
            if uses_min_override is None and uses_max_override is None:
                dropped_labels.append(f"{sm.display_label} (relaxed)")
                continue
            built = sm.matched.to_trade_stat_group(
                min_override=float(uses_min_override) if uses_min_override is not None else None,
                max_override=float(uses_max_override) if uses_max_override is not None else None,
            )
            if uses_min_override is not None and uses_max_override is not None:
                matched_labels.append(
                    f"{uses_min_override}-{uses_max_override} uses remaining"
                )
            elif uses_min_override is not None:
                matched_labels.append(f">={uses_min_override} uses remaining")
            else:
                matched_labels.append(f"<={uses_max_override} uses remaining")
        else:
            built = sm.matched.to_trade_stat_group(fuzzy_pct=fuzzy_pct)
            matched_labels.append(sm.display_label)

        if built["kind"] == "single":
            and_filters.append(built["filter"])
        else:
            extra_stat_groups.append(built["group"])

    cap_unauth_stat_groups(and_filters, extra_stat_groups)
    query["stats"].extend(extra_stat_groups)
    if filters_block:
        query["filters"] = filters_block

    return PriceQueryStep(
        strategy=strategy,
        payload={"query": query, "sort": {"price": "asc"}},
        matched_filters=matched_labels,
        dropped_filters=dropped_labels,
        roll_tolerance=roll_tolerance,
    )


def _select_top_synergy(
    ranked_non_anchor: Sequence[ScoredItemMod], *, is_tablet: bool
) -> list[ScoredItemMod]:
    if len(ranked_non_anchor) <= 2:
        return list(ranked_non_anchor)
    if is_tablet:
        top_prefix = next(
            (m for m in ranked_non_anchor if m.affix_side == "prefix" and m.tier >= 1), None
        )
        top_suffix = next(
            (m for m in ranked_non_anchor if m.affix_side == "suffix" and m.tier >= 1), None
        )
        if top_prefix is not None and top_suffix is not None:
            return [top_prefix, top_suffix]
    return list(ranked_non_anchor[:2])


def build_price_check_plan(
    item: ParsedItem,
    *,
    status: str = "securable",
    roll_tolerance: float = 0.9,
    collapse_to_explicit: bool = True,
    max_price_exalted: float | None = None,
    bundle: EE2Bundle | None = None,
) -> PriceCheckPlan:
    """Build an ordered, deduplicated ladder of Trade2 price-check queries.

    Liquid items succeed on Step 1 (1 HTTP call). Sparse Rare gear and Precursor Tablets
    automatically prune filler affixes first and progressively relax roll tolerance / low-impact
    modifiers until sufficient Instant Buyout comparables are found.
    """
    if bundle is None:
        bundle = get_default_bundle()

    _q, _and, _fb, trade_category, explicit_like_count = _build_item_query_skeleton(
        item,
        status=status,
        roll_tolerance=roll_tolerance,
        collapse_to_explicit=collapse_to_explicit,
        max_price_exalted=max_price_exalted,
        bundle=bundle,
    )
    matched_pairs = match_item_trade_mods(
        item,
        trade_category=trade_category,
        explicit_like_count=explicit_like_count,
        collapse_to_explicit=collapse_to_explicit,
        bundle=bundle,
    )

    non_relaxable = (
        not item.identified
        or item.rarity not in (ItemRarity.MAGIC, ItemRarity.RARE)
        or trade_category == "map.waystone"
    )
    if non_relaxable:
        payload = build_item_trade_query(
            item,
            status=status,
            roll_tolerance=roll_tolerance,
            collapse_to_explicit=collapse_to_explicit,
            max_price_exalted=max_price_exalted,
            bundle=bundle,
        )
        if item.rarity == ItemRarity.CURRENCY and not payload["query"].get("type"):
            payload["query"]["type"] = item.base_type
            payload["query"].pop("filters", None)
        return PriceCheckPlan(
            steps=[
                PriceQueryStep(
                    strategy="exact",
                    payload=payload,
                    matched_filters=[m.raw_text.strip() for m, _ in matched_pairs],
                    dropped_filters=[],
                    roll_tolerance=roll_tolerance,
                )
            ]
        )

    scored = score_item_mods(item, matched_pairs, trade_category=trade_category)
    uses_anchor = next((sm for sm in scored if sm.is_uses_anchor), None)
    non_anchor = [sm for sm in scored if not sm.is_uses_anchor]
    ranked = sorted(non_anchor, key=lambda sm: (sm.tier, sm.score), reverse=True)

    matched_mod_ids = {id(m) for m, _ in matched_pairs}
    unmatched_explicit = [
        m.raw_text.strip()
        for m in item.mods
        if id(m) not in matched_mod_ids
        and m.domain
        in (ModDomain.EXPLICIT, ModDomain.FRACTURED, ModDomain.DESECRATED, ModDomain.CRAFTED)
        and m.raw_text.strip()
    ]

    is_tablet = trade_category == "map.tablet"
    uses_val = (
        int(uses_anchor.matched.value)
        if (uses_anchor and uses_anchor.matched.value is not None)
        else None
    )
    is_depleted_tablet = is_tablet and uses_val is not None and uses_val <= 3
    extra_warnings: list[str] = []
    if is_depleted_tablet:
        extra_warnings.append(
            f"Depleted tablet ({uses_val} uses remaining) — capped to <=3 uses to avoid "
            "comparing against fresh 10-use tablets."
        )
    if unmatched_explicit:
        preview = ", ".join(unmatched_explicit[:3])
        suffix = f" (+{len(unmatched_explicit) - 3} more)" if len(unmatched_explicit) > 3 else ""
        extra_warnings.append(
            f"{len(unmatched_explicit)} mod line(s) could not be matched to trade2 stats "
            f"and were excluded: {preview}{suffix}."
        )

    def _uses_bounds(pass_idx: int) -> tuple[int | None, int | None]:
        if uses_val is None:
            return None, None
        if is_depleted_tablet:
            if pass_idx == 1:
                return None, uses_val
            if pass_idx in (2, 3):
                return None, 3
            return None, None
        if pass_idx == 1:
            if uses_val >= 6:
                return max(1, uses_val - 1), None
            return (uses_val, None) if uses_val >= 4 else (None, None)
        if pass_idx == 2:
            return (max(1, uses_val - 2), None) if uses_val >= 5 else (None, None)
        if pass_idx == 3:
            return (6, None) if uses_val >= 8 else (None, None)
        return None, None

    is_weapon_with_dps = bool(
        trade_category in _WEAPON_CLASSES_WITH_DPS
        and item.total_dps is not None
        and item.total_dps > 0
    )
    if is_weapon_with_dps:
        local_dmg_mods = [sm for sm in ranked if _is_weapon_local_damage_mod(sm)]
        local_dmg_ids = {id(sm) for sm in local_dmg_mods}
        non_local_mods = [sm for sm in ranked if id(sm) not in local_dmg_ids and sm.tier >= 1]
        non_local_high = [sm for sm in non_local_mods if sm.tier >= 2]
        w_candidates: list[PriceQueryStep] = []

        def _add_weapon_step(
            strategy: str,
            mods_sel: Sequence[ScoredItemMod],
            tol: float,
            *,
            dps_factor: float,
            include_secondary_dps: bool = True,
            drop_sockets: bool = False,
        ) -> None:
            dps_f, dps_lbls = _weapon_dps_filter_bounds(
                item,
                dps_factor=dps_factor,
                include_secondary_dps=include_secondary_dps,
            )
            w_candidates.append(
                _build_payload_for_selection(
                    item,
                    selected_mods=mods_sel,
                    all_mods=scored,
                    strategy=strategy,
                    status=status,
                    roll_tolerance=tol,
                    collapse_to_explicit=collapse_to_explicit,
                    max_price_exalted=max_price_exalted,
                    uses_min_override=None,
                    uses_max_override=None,
                    drop_rune_sockets=drop_sockets,
                    bundle=bundle,
                    equipment_dps_filters=dps_f,
                    equipment_dps_labels=dps_lbls,
                    dps_covered_mod_ids=local_dmg_ids,
                )
            )

        base_dps_factor = max(0.85, min(0.95, float(roll_tolerance)))
        # Step 1: DPS anchor (>=90%) + high-value non-local stats (+Skills, Crit, Extra Arrow)
        _add_weapon_step(
            "weapon_dps_core",
            non_local_high[:3] if non_local_high else non_local_mods[:2],
            roll_tolerance,
            dps_factor=base_dps_factor,
            include_secondary_dps=True,
            drop_sockets=False,
        )
        # Step 2: DPS anchor (>=90%) + top 2 non-local drivers (relaxed roll tolerance)
        if len(non_local_high) >= 2:
            _add_weapon_step(
                "weapon_dps_relaxed",
                non_local_high[:2],
                min(roll_tolerance, 0.85),
                dps_factor=base_dps_factor,
                include_secondary_dps=False,
                drop_sockets=False,
            )
        # Step 3: DPS anchor (>=90%) + top 1 non-local driver (+Skills / Crit / Arrow)
        if non_local_mods:
            _add_weapon_step(
                "weapon_dps_synergy",
                non_local_mods[:1],
                min(roll_tolerance, 0.80),
                dps_factor=base_dps_factor,
                include_secondary_dps=False,
                drop_sockets=True,
            )
        # Step 4: DPS floor (>=85%) — NEVER drop DPS anchor to price as 5-Ex junk base!
        _add_weapon_step(
            "weapon_dps_floor",
            [],
            min(roll_tolerance, 0.75),
            dps_factor=max(0.80, base_dps_factor - 0.05),
            include_secondary_dps=False,
            drop_sockets=True,
        )

        w_deduped: list[PriceQueryStep] = []
        w_seen: set[str] = set()
        for step in w_candidates:
            sig = json.dumps(step.payload, sort_keys=True, separators=(",", ":"))
            if sig not in w_seen:
                w_seen.add(sig)
                w_deduped.append(step)
        return PriceCheckPlan(
            steps=w_deduped, extra_warnings=extra_warnings, scored_mods=scored
        )

    # Single-mod or zero-mod Magic/Rare items need only one exact pass (plus base_floor if needed)
    if len(ranked) <= 1:
        s1_min, s1_max = _uses_bounds(1)
        sel1 = (
            [uses_anchor] if (uses_anchor and (s1_min is not None or s1_max is not None)) else []
        ) + list(ranked)
        steps: list[PriceQueryStep] = [
            _build_payload_for_selection(
                item,
                selected_mods=sel1,
                all_mods=scored,
                strategy="exact",
                status=status,
                roll_tolerance=roll_tolerance,
                collapse_to_explicit=collapse_to_explicit,
                max_price_exalted=max_price_exalted,
                uses_min_override=s1_min,
                uses_max_override=s1_max,
                drop_rune_sockets=False,
                bundle=bundle,
            )
        ]
        if ranked:
            floor_min = 8 if (uses_val is not None and uses_val >= 8) else None
            floor_max = 3 if is_depleted_tablet else None
            sel_floor = (
                [uses_anchor]
                if (uses_anchor and (floor_min is not None or floor_max is not None))
                else []
            )
            steps.append(
                _build_payload_for_selection(
                    item,
                    selected_mods=sel_floor,
                    all_mods=scored,
                    strategy="base_floor",
                    status=status,
                    roll_tolerance=min(roll_tolerance, 0.75),
                    collapse_to_explicit=collapse_to_explicit,
                    max_price_exalted=max_price_exalted,
                    uses_min_override=floor_min,
                    uses_max_override=floor_max,
                    drop_rune_sockets=True,
                    bundle=bundle,
                )
            )
        return PriceCheckPlan(steps=steps, extra_warnings=extra_warnings, scored_mods=scored)

    candidates: list[PriceQueryStep] = []

    def _add_step(
        strategy: str,
        mods_sel: Sequence[ScoredItemMod],
        tol: float,
        *,
        uses_min: int | None,
        uses_max: int | None = None,
        drop_sockets: bool = False,
        extra_and_filters: Sequence[dict[str, Any]] = (),
        extra_matched_labels: Sequence[str] = (),
        dropped_reason_overrides: dict[int, str] | None = None,
    ) -> None:
        full_sel = list(mods_sel)
        if uses_anchor is not None and (uses_min is not None or uses_max is not None):
            full_sel.insert(0, uses_anchor)
        candidates.append(
            _build_payload_for_selection(
                item,
                selected_mods=full_sel,
                all_mods=scored,
                strategy=strategy,
                status=status,
                roll_tolerance=tol,
                collapse_to_explicit=collapse_to_explicit,
                max_price_exalted=max_price_exalted,
                uses_min_override=uses_min,
                uses_max_override=uses_max,
                drop_rune_sockets=drop_sockets,
                bundle=bundle,
                extra_and_filters=extra_and_filters,
                extra_matched_labels=extra_matched_labels,
                dropped_reason_overrides=dropped_reason_overrides,
            )
        )

    non_filler = [sm for sm in ranked if sm.tier >= 1]
    has_filler = len(non_filler) < len(ranked)

    s1_min, s1_max = _uses_bounds(1)
    if len(ranked) >= 3 and has_filler and len(non_filler) >= 2:
        _add_step("smart_core", non_filler, roll_tolerance, uses_min=s1_min, uses_max=s1_max)
    elif len(non_filler) == 0:
        _add_step(
            "smart_core", ranked[:2], min(roll_tolerance, 0.85), uses_min=s1_min, uses_max=s1_max
        )
    else:
        _add_step("exact", ranked, roll_tolerance, uses_min=s1_min, uses_max=s1_max)

    # Multi-resist gear (2+ elemental resistance lines): on first relaxation, collapse individual
    # elemental resistances into `pseudo.pseudo_total_elemental_resistance` (and Chaos Resistance
    # into `pseudo.pseudo_total_chaos_resistance`) alongside core drivers (Life/ES/MS/Spirit/etc.),
    # matching Exile Exchange 2 and preventing rate-limit-burning multi-step relaxation loops.
    ele_res_entries: list[tuple[ScoredItemMod, float, float]] = []
    chaos_res_entries: list[tuple[ScoredItemMod, float]] = []
    if not is_tablet:
        for sm in ranked:
            ele_c, chaos_c = _classify_resist_contribution(sm)
            if ele_c > 0:
                ele_res_entries.append((sm, ele_c, chaos_c))
            if chaos_c > 0:
                chaos_res_entries.append((sm, chaos_c))

    total_ele_res = sum(ele_c for _, ele_c, _ in ele_res_entries)
    total_chaos_res = sum(chaos_c for _, chaos_c in chaos_res_entries)

    if not is_tablet and len(ele_res_entries) >= 2 and total_ele_res > 0:
        ele_ids = {id(sm) for sm, _, _ in ele_res_entries}
        chaos_ids = {id(sm) for sm, _ in chaos_res_entries} if total_chaos_res > 0 else set()
        collapsed_ids = ele_ids | chaos_ids
        collapse_reasons: dict[int, str] = {}
        for sm, _ele_c, chaos_c in ele_res_entries:
            collapse_reasons[id(sm)] = (
                "collapsed into pseudo Total Ele+Chaos Res"
                if chaos_c > 0
                else "collapsed into pseudo Total Ele Res"
            )
        for sm, _chaos_c in chaos_res_entries:
            if id(sm) not in collapse_reasons:
                collapse_reasons[id(sm)] = "collapsed into pseudo Total Chaos Res"

        non_res_ranked = [sm for sm in ranked if id(sm) not in collapsed_ids]
        non_res_core = [sm for sm in non_res_ranked if sm.tier >= 3]
        non_res_secondary = [sm for sm in non_res_ranked if sm.tier == 2]

        # Step 1 (first relaxation): pseudo Total Ele Res (>=85%) + pseudo Chaos Res (>=85%) +
        # core drivers (Life/ES/Movement Speed/Spirit/Fractured/+Skills).
        p1_tol = min(roll_tolerance, 0.85)
        p1_pct = int(round(p1_tol * 100))
        ele_min_1 = max(1, int(math.floor(total_ele_res * p1_tol)))
        p1_filters: list[dict[str, Any]] = [
            {"id": PSEUDO_TOTAL_ELE_RES_TRADE_ID, "value": {"min": ele_min_1}}
        ]
        p1_labels: list[str] = [
            f"Total Elemental Resistance >= {ele_min_1}% ({p1_pct}% of {total_ele_res:g}%)"
        ]
        if total_chaos_res > 0:
            chaos_min_1 = max(1, int(math.floor(total_chaos_res * p1_tol)))
            p1_filters.append(
                {"id": PSEUDO_TOTAL_CHAOS_RES_TRADE_ID, "value": {"min": chaos_min_1}}
            )
            p1_labels.append(
                f"Total Chaos Resistance >= {chaos_min_1}% ({p1_pct}% of {total_chaos_res:g}%)"
            )
        p1_mods = non_res_core[:3] if non_res_core else non_res_secondary[:2]
        _add_step(
            "pseudo_resist_core",
            p1_mods,
            p1_tol,
            uses_min=None,
            extra_and_filters=p1_filters,
            extra_matched_labels=p1_labels,
            dropped_reason_overrides=collapse_reasons,
        )

        # Step 2 (broader fallback if Step 1 has <3 comps): pseudo Total Ele Res (>=80%) +
        # top 1 core driver (or pseudo Chaos Res if no non-resist core driver).
        p2_tol = min(roll_tolerance, 0.80)
        p2_pct = int(round(p2_tol * 100))
        ele_min_2 = max(1, int(math.floor(total_ele_res * p2_tol)))
        p2_filters: list[dict[str, Any]] = [
            {"id": PSEUDO_TOTAL_ELE_RES_TRADE_ID, "value": {"min": ele_min_2}}
        ]
        p2_labels: list[str] = [
            f"Total Elemental Resistance >= {ele_min_2}% ({p2_pct}% of {total_ele_res:g}%)"
        ]
        p2_reasons = {
            mid: lbl for mid, lbl in collapse_reasons.items() if mid in ele_ids
        }
        if not non_res_core and total_chaos_res > 0:
            chaos_min_2 = max(1, int(math.floor(total_chaos_res * min(p2_tol, 0.75))))
            p2_filters.append(
                {"id": PSEUDO_TOTAL_CHAOS_RES_TRADE_ID, "value": {"min": chaos_min_2}}
            )
            p2_labels.append(
                f"Total Chaos Resistance >= {chaos_min_2}% "
                f"({int(round(min(p2_tol, 0.75) * 100))}% of {total_chaos_res:g}%)"
            )
            p2_reasons = dict(collapse_reasons)
        p2_mods = non_res_core[:1] if non_res_core else non_res_secondary[:1]
        _add_step(
            "pseudo_resist_relaxed",
            p2_mods,
            p2_tol,
            uses_min=None,
            drop_sockets=True,
            extra_and_filters=p2_filters,
            extra_matched_labels=p2_labels,
            dropped_reason_overrides=p2_reasons,
        )

        # Step 3 (last-resort floor): keep top core anchor (e.g. fractured MS or Life), or
        # pseudo Total Ele Res floor if the item has no non-resist core drivers.
        if non_res_core:
            _add_step(
                "base_floor",
                non_res_core[:1],
                min(roll_tolerance, 0.70),
                uses_min=None,
                drop_sockets=True,
            )
        else:
            p3_tol = min(roll_tolerance, 0.75)
            ele_min_3 = max(1, int(math.floor(total_ele_res * p3_tol)))
            _add_step(
                "base_floor",
                [],
                p3_tol,
                uses_min=None,
                drop_sockets=True,
                extra_and_filters=[
                    {"id": PSEUDO_TOTAL_ELE_RES_TRADE_ID, "value": {"min": ele_min_3}}
                ],
                extra_matched_labels=[
                    f"Total Elemental Resistance >= {ele_min_3}% "
                    f"({int(round(p3_tol * 100))}% of {total_ele_res:g}%)"
                ],
                dropped_reason_overrides={
                    mid: lbl for mid, lbl in collapse_reasons.items() if mid in ele_ids
                },
            )
    else:
        high_drivers = [sm for sm in ranked if sm.tier >= 2]
        s2_mods = high_drivers[:3] if len(high_drivers) >= 2 else (non_filler[:2] or ranked[:2])
        s2_min, s2_max = _uses_bounds(2)
        _add_step(
            "relaxed_core", s2_mods, min(roll_tolerance, 0.80), uses_min=s2_min, uses_max=s2_max
        )

        s3_mods = _select_top_synergy(non_filler or ranked, is_tablet=is_tablet)
        s3_min, s3_max = _uses_bounds(3)
        _add_step(
            "top_synergy",
            s3_mods,
            min(roll_tolerance, 0.75),
            uses_min=s3_min,
            uses_max=s3_max,
            drop_sockets=True,
        )

        s4_mods = non_filler[:1] if non_filler else []
        s4_min = 8 if (not s4_mods and uses_val is not None and uses_val >= 8) else None
        s4_max = 3 if (not s4_mods and is_depleted_tablet) else None
        _add_step(
            "base_floor",
            s4_mods,
            min(roll_tolerance, 0.70),
            uses_min=s4_min,
            uses_max=s4_max,
            drop_sockets=True,
        )

    # Deduplicate identical query payloads while keeping the first (strictest) strategy label
    deduped: list[PriceQueryStep] = []
    seen_sigs: set[str] = set()
    for step in candidates:
        sig = json.dumps(step.payload, sort_keys=True, separators=(",", ":"))
        if sig not in seen_sigs:
            seen_sigs.add(sig)
            deduped.append(step)

    return PriceCheckPlan(steps=deduped, extra_warnings=extra_warnings, scored_mods=scored)
