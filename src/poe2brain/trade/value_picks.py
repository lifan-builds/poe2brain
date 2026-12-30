# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Automated Stat-per-Price Value Ranking & Top-K Curated Buy Picks for PoE2 Softcore Trade."""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack, nullcontext
from copy import deepcopy
from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, Any, Literal, NamedTuple
from urllib.parse import parse_qs, urlparse

import httpx
from pydantic import Field

from poe2brain.config import (
    DEFAULT_LEAGUE,
    GGG_TRADE2_WEB_BASE_URL,
    GameRealm,
    get_cache_dir,
    get_game_realm,
    normalize_league_name,
    trade_league,
)
from poe2brain.http import TradeRateLimited
from poe2brain.knowledge.semantics import (
    DEFENCES,
    AugmentEffect,
    excludes_bolts,
    game_semantics,
    resistance_elements,
)
from poe2brain.models.builds import SlotStatWeights
from poe2brain.models.common import Poe2Model
from poe2brain.models.items import (
    ItemRarity,
    ItemRequirements,
    ModDomain,
    ParsedItem,
    ParsedMod,
)
from poe2brain.models.trade import CraftVsBuyVerdict, TradeListing
from poe2brain.pob.arguments import resolve_build_input
from poe2brain.pob.profile import (
    BuildSemanticProfile,
    added_damage_type,
    combat_variants,
    global_fire_gain,
)
from poe2brain.trade.cart import (
    CartEvaluator,
    CartSlot,
    JointCartReport,
    pob_cart_session,
    solve_joint_cart,
)
from poe2brain.trade.ee2_bundle import EE2Bundle, get_default_bundle
from poe2brain.trade.item_parser import (
    extract_socketed_rune_names,
    natural_gem_level,
    parse_clipboard_item,
    parsed_item_to_pob2_text,
    resolve_slot_or_category,
    resolve_trade_category,
)
from poe2brain.trade.link_builder import build_prefilled_trade_url
from poe2brain.trade.price_plan import (
    _GEAR_FILLER_RE,
    _GEAR_SECONDARY_RE,
    _GEAR_TOP_DRIVER_RE,
    _WEAPON_CLASSES_WITH_DPS,
    score_item_mods,
)
from poe2brain.trade.price_snapshot import load_offline_price_snapshot
from poe2brain.trade.ranking import eligible, frontier
from poe2brain.trade.socketables import (
    SocketableRecommendation,
    _with_runes,
    economy_price_fn,
    recommend_socketables,
)
from poe2brain.trade.stat_matcher import (
    DISCRETE_EXACT_MIN_RE,
    match_item_trade_mods,
    match_mod_line,
    resolve_natural_stat,
    validate_trade_budget,
)
from poe2brain.trade.trade2_client import (
    TRADE2_MAX_FETCH_BATCH,
    VALID_STATUS_OPTIONS,
    Trade2Client,
    derive_complete_total_dps,
    format_mod_line_display,
    format_parsed_item_for_pob2,
    parse_fetch_item,
    with_trade_status,
)

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService
    from poe2brain.pob.upgrades import LiveSlotUpgradeReport

CuratedPickRole = Literal[
    "best_overall_value",
    "best_budget_pick",
    "highest_roll_for_price",
    "top_value_pick",
]

# Deterministic Softcore Trade fallback ratios used only when live economy, caller rates,
# and local market snapshots are all unavailable.
FALLBACK_CURRENCY_RATES_EX: dict[str, float] = {
    "exalted": 1.0,
    "divine": 100.0,
    "chaos": 10.0,
    "annul": 15.0,
    "vaal": 1.0,
    "alch": 0.5,
    "regal": 0.25,
    "gcp": 2.0,
    "artificers": 0.5,
    "bauble": 0.5,
    "aug": 0.05,
    "transmute": 0.02,
    "chance": 0.5,
    "mirror": 50000.0,
}

_RANGE_TOKEN_RE = re.compile(r"\((?P<lo>[+-]?\d+(?:\.\d+)?)\s*-\s*(?P<hi>[+-]?\d+(?:\.\d+)?)\)")
_PLAIN_NUM_RE = re.compile(r"(?<!\d)[+-]?\d+(?:\.\d+)?")
_WS_RE = re.compile(r"\s+")
_STAT_SUFFIX_RE = re.compile(r"\.(stat_\d+(?:\|\d+)?)$")
_DETRIMENTAL_REDUCED_SUBJECT_RE = re.compile(
    r"(?:duration on you|effect of .+ on you|magnitude of .+ on you"
    r"|curses? on you|chill on you|shock on you|ignite on you|bleeding on you|poison on you"
    r"|mana cost|life cost|cost of skills|charges? used|attribute requirements?"
    r"|reload time|damage taken|critical strike multiplier against you|enemy critical)",
    re.I,
)
_PROPERTY_WEIGHT_ALIASES: dict[str, str] = {
    "pdps": "pdps",
    "physical dps": "pdps",
    "edps": "edps",
    "elemental dps": "edps",
    "dps": "dps",
    "total dps": "dps",
    "aps": "aps",
    "ar": "ar",
    "total armour": "ar",
    "ev": "ev",
    "total evasion": "ev",
    "es": "es",
    "total energy shield": "es",
    "ward": "ward",
    "block": "block",
    "block chance": "block",
    "quality": "quality",
    "rune sockets": "rune_sockets",
    "sockets": "rune_sockets",
    "gem level": "gem_level",
    "gem sockets": "gem_sockets",
}

_VALID_TRADE_PRICE_OPTIONS: frozenset[str] = frozenset(
    {
        "exalted_divine",
        "aug",
        "transmute",
        "exalted",
        "regal",
        "chaos",
        "vaal",
        "alch",
        "divine",
        "annul",
        "mirror",
    }
)


class CuratedValuePick(Poe2Model):
    permanent_url: str | None = None
    socket_plan: dict[str, Any] | None = Field(default=None, exclude_if=lambda v: v is None)
    gem_comparison: dict[str, Any] | None = Field(default=None, exclude_if=lambda v: v is None)
    finishing_plan: dict[str, Any] | None = Field(default=None, exclude_if=lambda v: v is None)
    rank: int
    pick_role: CuratedPickRole = "top_value_pick"
    listing_id: str
    item_name: str
    base_type: str
    label: str
    rarity: str = "rare"
    item_level: int | None = None
    required_level: int | None = None
    corrupted: bool = False
    quality: int = 0
    rune_sockets: int = 0
    gem_level: int | None = None
    natural_gem_level: int | None = Field(default=None, exclude_if=lambda v: v is None)
    gem_sockets: int | None = None
    sale_type: str = "securable"
    seller_account: str = "unknown"
    account_name: str = "unknown"
    price_amount: float
    price_currency: str
    price_ex: float
    price_div: float | None = None
    gold_fee: int | None = None
    stat_score: float = Field(ge=0.0, le=100.0)
    roll_percentile: float = Field(ge=0.0, le=100.0)
    raw_weighted_sum: float | None = None
    pob_gain_pct: float | None = None
    pob_delta: float | None = None
    ehp_gain_pct: float | None = None
    gain_per_ex: float | None = None
    comparable_median_ex: float | None = None
    discount_vs_median_pct: float | None = None
    value_score: float = Field(ge=0.0, le=100.0)
    pareto_optimal: bool = False
    standout_stats: list[str] = Field(default_factory=list)
    why_best_value: str
    # Account-pinned narrowed seller search URL (no listing ID; verify listing & rolls)
    buy_url: str
    top_off_applied: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)
    top_off_cost_ex: float | None = Field(default=None, exclude_if=lambda v: v is None)
    effective_total_cost_ex: float | None = Field(default=None, exclude_if=lambda v: v is None)
    physical_dps: float | None = Field(default=None, exclude_if=lambda v: v is None)
    elemental_dps: float | None = Field(default=None, exclude_if=lambda v: v is None)
    total_dps: float | None = Field(default=None, exclude_if=lambda v: v is None)
    armour: int | None = Field(default=None, exclude_if=lambda v: v is None)
    evasion: int | None = Field(default=None, exclude_if=lambda v: v is None)
    energy_shield: int | None = Field(default=None, exclude_if=lambda v: v is None)
    pob_item_text: str | None = None
    mods: list[str] = Field(default_factory=list)
    dead_mods: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)
    pinned_match_count: int | None = Field(default=None, exclude_if=lambda v: v is None)
    pin_verified: bool | None = Field(default=None, exclude_if=lambda v: v is None)
    standalone_compatible: bool = Field(default=True, exclude_if=lambda v: v)


class CuratedMarketSummary(Poe2Model):
    verification_receipt: dict[str, Any] = Field(default_factory=dict)
    filter_band: dict[str, Any] = Field(default_factory=dict)
    league: str = DEFAULT_LEAGUE
    total_market_matches: int | None = None
    fetched_count: int = 0
    eligible_count: int = 0
    deduplicated_count: int = 0
    skipped_unpriced_or_ineligible: int = 0
    skipped_non_securable: int = 0
    skipped_duplicate_seller_or_twin: int = 0
    min_price_ex: float | None = None
    median_price_ex: float | None = None
    p75_price_ex: float | None = None
    max_price_ex: float | None = None
    median_price_div: float | None = None
    divine_exalted: float | None = None
    median_gold_fee: int | None = None
    scoring_basis: str = "cohort_utility"
    pob_objective: str | None = Field(default=None, exclude_if=lambda v: v is None)
    currency_rate_source: str | None = Field(default=None, exclude_if=lambda v: v is None)
    currency_rate_warning: str | None = Field(default=None, exclude_if=lambda v: v is None)
    dual_pass: bool = False
    passes_executed: int = 1
    fixer_warnings: list[str] = Field(default_factory=list)


class CuratedValuePicksReport(Poe2Model):
    craft_vs_buy: CraftVsBuyVerdict | None = Field(default=None, exclude_if=lambda v: v is None)
    target_label: str
    slot: str | None = None
    category: str | None = None
    unique_name: str | None = None
    top_k: int = 3
    fallback_search_url: str | None = None
    retry_after_seconds: int | None = Field(default=None, exclude_if=lambda v: v is None)
    market_summary: CuratedMarketSummary
    top_picks: list[CuratedValuePick] = Field(default_factory=list)
    cart_candidates: list[CuratedValuePick] = Field(
        default_factory=list, exclude_if=lambda v: not v
    )
    warnings: list[str] = Field(default_factory=list)


class ShoppingListSlotResult(Poe2Model):
    craft_vs_buy: CraftVsBuyVerdict | None = Field(default=None, exclude_if=lambda v: v is None)
    slot: str
    target_label: str
    budget_ex: float | None = None
    fallback_search_url: str | None = None
    retry_after_seconds: int | None = Field(default=None, exclude_if=lambda v: v is None)
    market_summary: CuratedMarketSummary
    top_picks: list[CuratedValuePick] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class CuratedShoppingListReport(Poe2Model):
    league: str = DEFAULT_LEAGUE
    top_k_per_slot: int = 3
    total_slots: int = 0
    estimated_best_bundle_ex: float | None = None
    estimated_budget_bundle_ex: float | None = None
    estimated_best_bundle_div: float | None = None
    retry_after_seconds: int | None = Field(default=None, exclude_if=lambda v: v is None)
    slots: list[ShoppingListSlotResult] = Field(default_factory=list)
    joint_cart: JointCartReport | None = Field(default=None, exclude_if=lambda v: v is None)
    equip_order_warnings: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)
    socketables: list[SocketableRecommendation] = Field(
        default_factory=list, exclude_if=lambda v: not v
    )
    warnings: list[str] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _UniqueRollSpec:
    raw_line: str
    canonical_template: str
    inverted_template: str | None
    lo: float
    hi: float
    polarity: int  # +1: higher is better; -1: lower is better
    weight: float
    domain: str


@dataclass(slots=True)
class _CandidateRecord:
    listing: TradeListing
    parsed: ParsedItem
    raw_item: Mapping[str, Any] | None
    raw_utility: float
    raw_weighted_sum: float | None
    intrinsic_roll_pct: float | None
    standout_stats: list[str]
    pinpoint_filters: list[dict[str, Any]]
    twin_signature: tuple[Any, ...]
    stat_score: float = 0.0
    roll_percentile: float = 0.0
    pob_gain_pct: float | None = None
    pob_delta: float | None = None
    ehp_gain_pct: float | None = None
    gain_per_ex: float | None = None
    is_pob_brick: bool = False
    comparable_median_ex: float | None = None
    discount_vs_median_pct: float | None = None
    pareto_optimal: bool = False
    value_score: float = 0.0
    effective_cost_ex: float | None = None
    top_off_applied: list[str] = field(default_factory=list)
    top_off_cost_ex: float | None = None


_KNOWN_SINGLE_TOKEN_CATEGORIES: frozenset[str] = frozenset(
    {
        "weapon",
        "armour",
        "accessory",
        "jewel",
        "flask",
        "map",
        "gem",
        "currency",
        "card",
        "sanctum",
    }
)


_JEWEL_SLOT_RE = re.compile(r"^jewel\s+(\d+)$", re.I)


def _normalize_pob_equip_slot(raw: str | None) -> str | None:
    """Return canonical PoB2 equipment/jewel slot name (incl. Weapon 1/2 Swap), else None."""
    if not raw or not raw.strip():
        return None
    from poe2brain.pob.slots import EQUIPMENT_SLOTS, normalize_slot_name

    norm = normalize_slot_name(raw)
    if norm in EQUIPMENT_SLOTS:
        return norm
    jm = _JEWEL_SLOT_RE.fullmatch(norm)
    if jm:
        return f"Jewel {jm.group(1)}"
    return None


_CATEGORY_POB_SLOT: dict[str, str] = {
    "armour.helmet": "Helmet",
    "armour.chest": "Body Armour",
    "armour.gloves": "Gloves",
    "armour.boots": "Boots",
    "armour.shield": "Weapon 2",
    "armour.buckler": "Weapon 2",
    "armour.focus": "Weapon 2",
    "armour.quiver": "Weapon 2",
    "accessory.amulet": "Amulet",
    "accessory.belt": "Belt",
}


def _pob_slot_for_category(category: str | None) -> str | None:
    """Unambiguous PoB2 slot for a Trade2 category (`weapon.bow` -> `Weapon 1`).

    Returns None for rings, jewels, and flasks, which need an explicit slot.
    """
    if not category:
        return None
    if category.startswith("weapon."):
        return "Weapon 1"
    return _CATEGORY_POB_SLOT.get(category)


def default_pob_objective(
    *,
    category: str | None = None,
    slot: str | None = None,
) -> Literal["FullDPS", "balanced"]:
    """Default PoB2 objective: 'FullDPS' for primary weapons, 'balanced' for armour/hybrid slots."""
    trade_cat = _resolve_known_trade_category(category) or _resolve_known_trade_category(slot)
    if trade_cat:
        if trade_cat == "weapon" or trade_cat.startswith("weapon."):
            return "FullDPS"
        if trade_cat.startswith(("armour", "accessory", "flask")) or trade_cat == "jewel":
            return "balanced"
    norm_slot = _normalize_pob_equip_slot(slot)
    if norm_slot:
        if norm_slot in ("Weapon 1", "Weapon 1 Swap", "Weapon 1 Set 3"):
            return "FullDPS"
        return "balanced"
    return "balanced"


def resolve_pob_objective(
    pob_objective: str | None,
    *,
    category: str | None = None,
    slot: str | None = None,
) -> Literal["FullDPS", "TotalEHP", "balanced"]:
    """Resolve explicit objective overrides or pick the slot-appropriate default."""
    if (
        pob_objective is None
        or not pob_objective.strip()
        or pob_objective.strip().lower() == "auto"
    ):
        return default_pob_objective(category=category, slot=slot)
    from poe2brain.pob.arguments import normalize_pob_objective

    return normalize_pob_objective(pob_objective)


def _resolve_known_trade_category(raw: str | None) -> str | None:
    """Resolve `raw` to a Trade2 category only for explicit categories or known slots."""
    if not raw or not raw.strip():
        return None
    s = raw.strip()
    if "." in s and " " not in s:
        return s.lower()
    resolved = resolve_slot_or_category(s)
    if resolved is None:
        return None
    if "." in resolved or resolved.lower() in _KNOWN_SINGLE_TOKEN_CATEGORIES:
        return resolved.lower()
    return None


def _effective_cost_ex(rec: _CandidateRecord) -> float:
    if rec.effective_cost_ex is not None and rec.effective_cost_ex > 0:
        return rec.effective_cost_ex
    return rec.listing.price_exalted


_TERM_NUM_RE = r"[+-]?\d+(?:\.\d+)?"


def _term_pattern(terms: Sequence[str] | str | None) -> re.Pattern[str] | None:
    """Compile a case-insensitive whole-word alternation; `#` in a term matches any number."""
    if isinstance(terms, str):
        terms = [terms]
    alts = [
        re.escape(t.strip()).replace(r"\#", _TERM_NUM_RE) for t in terms or () if t and t.strip()
    ]
    return re.compile(r"(?<!\w)(?:" + "|".join(alts) + r")(?!\w)", re.I) if alts else None


def _strict_cap_price_ex(
    lst: TradeListing, rates_map: Mapping[str, float], fallback_slugs: frozenset[str]
) -> float:
    """Exalted-equivalent price for cap checks, never below the resolved live-rate conversion."""
    cur = lst.price_currency.strip().lower()
    unit = rates_map.get(cur)
    if unit is None or cur in fallback_slugs:
        return lst.price_exalted
    return max(lst.price_exalted, round(lst.price_amount * unit, 4))


def _split_exclusions(
    mods: Sequence[Any] | str | None, stats: list[Any] | str | None
) -> tuple[list[str], list[Any]]:
    terms = [mods] if isinstance(mods, str) else mods or ()
    structured = [stats] if isinstance(stats, str) else list(stats or ())
    structured.extend(term for term in terms if not isinstance(term, str))
    return [term for term in terms if isinstance(term, str)], structured


def _mod_filter(
    exclude_mods: Sequence[str] | str | None,
    require_any_stat: Sequence[str] | str | None,
) -> Callable[[Sequence[str]], bool] | None:
    mods = _term_pattern(exclude_mods)
    required = _term_pattern(require_any_stat)
    if not mods and not required:
        return None

    def accepts(lines: Sequence[str]) -> bool:
        if mods and any(mods.search(line) for line in lines):
            return False
        return required is None or any(required.search(line) for line in lines)

    return accepts


def _listing_exclusions(
    max_level: int | None,
    exclude_bases: Sequence[str] | str | None,
    accept_mods: Callable[[Sequence[str]], bool] | None,
) -> Callable[[TradeListing, ParsedItem], str | None]:
    """Compile the same restrictions for finished listings and crafting bases."""
    bases = _term_pattern(exclude_bases)

    def reason(lst: TradeListing, parsed: ParsedItem) -> str | None:
        level = lst.required_level or parsed.requirements.level
        if max_level is not None and level and level > max_level:
            return "required_level"
        if bases and bases.search(lst.base_type or parsed.base_type):
            return "excluded_base"
        if accept_mods and not accept_mods([*(m.raw_text for m in parsed.mods), *lst.mod_lines]):
            return "mod_filter"
        return None

    return reason


def _stat_exclusions(query: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    excluded: dict[str, list[dict[str, Any]]] = {}
    for group in query.get("stats", ()):
        if group["type"] == "not" and not group.get("disabled"):
            for f in group["filters"]:
                if not f.get("disabled"):
                    excluded.setdefault(f["id"], []).append(f.get("value", {}))
    return excluded


def _has_excluded_stat(
    item: ParsedItem, excluded: Mapping[str, list[dict[str, Any]]], bundle: EE2Bundle
) -> bool:
    """Reparse actual lines. Magnitude changes can leave the old listing rolls in mod.values."""

    def forbidden(tid: str, value: float | None, option: Any = None) -> bool:
        for bounds in excluded.get(tid, ()):
            if "option" in bounds and str(bounds["option"]) != str(option):
                continue
            if "min" not in bounds and "max" not in bounds:
                return True
            if value is not None and bounds.get("min", -math.inf) <= value <= bounds.get(
                "max", math.inf
            ):
                return True
        return False

    if not excluded:
        return False
    for mod in item.mods:
        stat = match_mod_line(mod.raw_text, mod.domain, bundle=bundle)
        ids = set(mod.trade_stat_ids)
        if stat:
            ids.update(stat.trade_ids)
        for raw_id in ids:
            tid, _, option = raw_id.partition("|")
            if tid not in excluded:
                continue
            if forbidden(
                tid,
                stat.value if stat else _mod_numeric_mean(mod),
                option or (stat.option_value if stat else None),
            ):
                return True
    if any(tid.startswith("pseudo.") for tid in excluded):
        totals: dict[str, float] = {}
        _evaluate_weighted_item(item, {}, {}, bundle, totals_out=totals)
        return any(forbidden(tid, value) for tid, value in totals.items())
    return False


def _dead_affix(
    text: str, profile: Mapping[str, Any], semantic: BuildSemanticProfile | None
) -> bool:
    if semantic and semantic.dead_affix(text):
        return True
    element = str(profile.get("damage_type") or "").lower()
    if element in {"ignite", "fire/ignite"}:
        element = "fire"
    # A legacy single-element preference selects flat rolls on the weapon.
    return (
        element in {"cold", "fire", "lightning"}
        and text.lower().startswith("add")
        and added_damage_type(text) in {"cold", "fire", "lightning"} - {element}
    )


def _equipment_rejection(
    item: ParsedItem,
    category: str | None,
    profile: Mapping[str, Any],
    semantic: BuildSemanticProfile | None = None,
    raw: Mapping[str, Any] | None = None,
) -> str | None:
    if not profile and not semantic:
        return None
    defence = str(profile.get("defence") or profile.get("defense") or "").lower()
    mode = str(profile.get("weapon_mode") or (semantic and semantic.weapon_mode) or "").lower()
    comparisons = semantic.slot_defences if semantic else {}
    base = game_semantics().base(item.base_type) if profile or mode or comparisons else None
    base_class = base.item_class if base else _pob_slot_for_category(category)
    required = comparisons.get(base_class)
    if required and not defence:
        # Compare the item's own defences before any character-wide conversions.
        def defence_value(key: str) -> int:
            value = getattr(item, key)
            if value is not None:
                return value
            return base.properties.get(key, 0) if base else 0

        if defence_value(required.higher) <= defence_value(required.lower):
            return "incompatible_defence_base"
    if defence and base_class in {"Helmet", "Gloves", "Boots", "Body Armour"}:
        wanted = re.findall(
            r"armour|evasion|energy_shield",
            defence.replace("armor", "armour").replace("energy shield", "energy_shield"),
        )
        actual = (base.defences if base else set()) or {k for k in DEFENCES if getattr(item, k)}
        if not wanted:
            raise ValueError("Use armour, evasion or energy shield for defence.")
        if semantic and semantic.evasion_to_armour and "armour" in wanted and "evasion" in actual:
            actual = (actual - {"evasion"}) | {"armour"}
        if wanted[0] not in actual or not actual.issubset(wanted):
            return "incompatible_defence_base"
    if (category == "weapon.crossbow" or base_class == "Crossbow") and mode in (
        "bolt",
        "bolts",
        "ammunition",
    ):
        explicit = bool(profile.get("weapon_mode"))
        if excludes_bolts(base, item, raw, prefer_bolts=explicit, blocking_only=not explicit):
            return "grenade_only_base"
    if profile.get("physical_thorns", semantic and semantic.forbid_global_extra_fire) and any(
        global_fire_gain(m.raw_text) for m in item.mods
    ):
        return "global_fire_gain"
    if any(_dead_affix(m.raw_text, profile, semantic) for m in item.mods):
        return "off_element_damage"
    return None


def _transform_weapon(
    transform: tuple[str, AugmentEffect],
    item: ParsedItem,
    raw: Mapping[str, Any] | None,
    quote: Mapping[str, Any],
    listing: TradeListing,
) -> tuple[ParsedItem, dict[str, Any], str] | None:
    """Model a local weapon transformation. Keep the listing and all its trade pins native."""
    _, runes = extract_socketed_rune_names(raw or {}, item.rune_sockets)
    if not runes:
        runes = re.findall(r"(?m)^Rune: (.+)$", listing.pob_item_text or "")
    installed = [name for name in runes if name != "None"]
    occupied = (
        len(installed)
        or len(item.socketed_runes)
        or sum(m.domain == ModDomain.RUNE for m in item.mods)
    )
    remaining = item.rune_sockets - occupied - 1
    if remaining < 0:
        return None
    augment, effect = transform
    unit = quote.get("price_ex")
    opportunity = quote.get("socket_opportunity_cost_ex")
    if not (
        unit and 0 < unit < math.inf and opportunity is not None and 0 <= opportunity < math.inf
    ):
        return None
    mods = []
    for mod in item.mods:
        if mod.domain == ModDomain.SKILL:
            mods.append(mod)
            continue
        text = effect.transform(mod.raw_text)
        mods.append(
            mod.model_copy(update={"raw_text": text, "trade_stat_ids": []})
            if text != mod.raw_text
            else mod
        )
    # Keep named runes in the simulated swap. Unnamed {rune} effects already
    # occupy sockets too, so only expose the known names and remaining space.
    simulated = item.model_copy(
        update={"mods": mods, "rune_sockets": len(installed) + 1 + remaining}
    )
    text = _with_runes(parsed_item_to_pob2_text(simulated), [*installed, augment])
    converted = simulated.model_copy(update={"rune_sockets": item.rune_sockets - 1})
    price = listing.price_exalted
    plan = {
        "socketable": augment,
        "scope": "weapon_only",
        f"global_{effect.target.lower()}_conversion_pct": 0,
        "sockets_used": 1,
        "remaining_sockets": remaining,
        "price_ex": unit,
        "price_source": quote.get("price_source", "supplied"),
        "socket_opportunity_cost_ex": opportunity,
        "base_price_ex": price,
        "total_ex": round(price + unit + opportunity, 4),
        "effective_mods": [format_mod_line_display(m) for m in mods],
    }
    return converted, plan, text


def _weapon_conversion(
    build_archetype: Mapping[str, Any],
) -> tuple[tuple[str, AugmentEffect] | None, Mapping[str, Any] | None]:
    for key in build_archetype:
        element, _, suffix = key.partition("_")
        if suffix != "conversion" or element not in game_semantics().weapon_transforms:
            continue
        quote = build_archetype[key]
        if not isinstance(quote, Mapping):
            raise ValueError(f"build_archetype.{key} must be a JSON object.")
        for price_key in ("price_ex", "socket_opportunity_cost_ex"):
            if price_key not in quote:
                continue
            value = quote[price_key]
            if (
                type(value) not in (int, float)
                or not 0 <= value < math.inf
                or (price_key == "price_ex" and value == 0)
            ):
                sign = "positive" if price_key == "price_ex" else "non-negative"
                raise ValueError(f"build_archetype.{key}.{price_key} must be finite and {sign}.")
        return game_semantics().weapon_transforms[element], quote
    return None, None


def _validate_curation_inputs(
    build_archetype: Mapping[str, Any] | None,
    equipped_item: ParsedItem | Mapping[str, Any] | str | None,
) -> ParsedItem | None:
    """Validate global and per-slot filters before resolving prices or searching."""
    if build_archetype is not None and not isinstance(build_archetype, Mapping):
        raise ValueError("build_archetype (--build-archetype) must be a JSON object.")
    _weapon_conversion(build_archetype or {})
    if equipped_item is None or isinstance(equipped_item, ParsedItem):
        return equipped_item
    try:
        if (
            isinstance(equipped_item, Mapping)
            and ParsedItem.model_fields.keys() & equipped_item.keys()
        ):
            return ParsedItem.model_validate({"base_type": "Equipped", **equipped_item})
        if isinstance(equipped_item, str) and re.search(
            r"(?m)^(?:Rarity|稀有度)[:：]\s*\w+", equipped_item
        ):
            return parse_clipboard_item(equipped_item)
    except ValueError as exc:
        raise ValueError(f"Invalid equipped_item (--equipped-item): {exc}") from exc
    raise ValueError("equipped_item (--equipped-item) must be an item object or clipboard text.")


def _equipped_metric(
    equipped: ParsedItem,
    profile: Mapping[str, Any],
    id_weights: Mapping[str, float],
    prop_weights: Mapping[str, float],
    bundle: EE2Bundle,
    semantic: BuildSemanticProfile | None = None,
) -> tuple[float | None, Callable[[ParsedItem], float | None]]:
    """Use the same units for both sides, even if only one weapon has panel DPS."""
    exclude_physical = semantic and "physical" in semantic.dead_damage_types
    exclude_chaos = semantic and "chaos" in semantic.dead_damage_types
    dead = [m for m in equipped.mods if _dead_affix(m.raw_text, profile, semantic)]
    if dead:
        kept = [m for m in equipped.mods if m not in dead]
        updates = {"mods": kept}
        if any(
            m.raw_text.lower().startswith("add")
            and added_damage_type(m.raw_text) in {"cold", "fire", "lightning"}
            for m in dead
        ):
            elemental = 0.0
            for mod in kept:
                if not mod.raw_text.lower().startswith("add") or added_damage_type(
                    mod.raw_text
                ) not in {"cold", "fire", "lightning"}:
                    continue
                stat = match_mod_line(mod.raw_text, mod.domain, bundle=bundle)
                if stat is None or stat.value is None or not equipped.attacks_per_second:
                    return None, lambda _: None
                elemental += stat.value * equipped.attacks_per_second
            updates["elemental_dps"] = elemental
            if equipped.total_dps is not None and equipped.elemental_dps is not None:
                updates["total_dps"] = equipped.total_dps - equipped.elemental_dps + elemental
            elif equipped.physical_dps is not None:
                updates["total_dps"] = equipped.physical_dps + elemental
            else:
                updates["total_dps"] = None
        equipped = equipped.model_copy(update=updates)

    def metric(item: ParsedItem) -> float | None:
        if exclude_physical:
            nonphysical = (
                max(0.0, item.total_dps - item.physical_dps)
                if not exclude_chaos
                and item.total_dps is not None
                and item.physical_dps is not None
                else item.elemental_dps
            )
            item = item.model_copy(update={"physical_dps": None, "total_dps": nonphysical})
        elif exclude_chaos and item.physical_dps is not None and item.elemental_dps is not None:
            item = item.model_copy(update={"total_dps": item.physical_dps + item.elemental_dps})
        if id_weights or prop_weights:
            return _evaluate_weighted_item(item, id_weights, prop_weights, bundle)[0]
        if equipped.total_dps is not None or (
            exclude_physical
            and (equipped.physical_dps is not None or equipped.elemental_dps is not None)
        ):
            return item.total_dps
        if equipped.physical_dps is not None:
            return item.physical_dps
        if (
            semantic
            and semantic.evasion_to_armour
            and not equipped.energy_shield
            and (equipped.armour or equipped.evasion)
        ):
            return (item.armour or 0) + (item.evasion or 0) if item.armour or item.evasion else None
        panels = [key for key in DEFENCES if getattr(equipped, key)]
        if len(panels) == 1:
            return getattr(item, panels[0])
        return None

    return metric(equipped), metric


def _matches_extra_query_bounds(
    lst: TradeListing, parsed: ParsedItem, inner_q: Mapping[str, Any]
) -> bool:
    """Recheck additional caller filter bounds (`ilvl`, `account`, gem bounds) post-fetch."""
    filters = inner_q.get("filters")
    if not isinstance(filters, Mapping):
        return True
    type_f = (
        filters.get("type_filters", {}).get("filters", {})
        if isinstance(filters.get("type_filters"), Mapping)
        else {}
    )
    ilvl_f = type_f.get("ilvl") if isinstance(type_f, Mapping) else None
    if isinstance(ilvl_f, Mapping):
        ilvl = lst.item_level if lst.item_level is not None else parsed.item_level
        if ilvl is not None:
            if isinstance(ilvl_f.get("min"), (int, float)) and ilvl < ilvl_f["min"]:
                return False
            if isinstance(ilvl_f.get("max"), (int, float)) and ilvl > ilvl_f["max"]:
                return False
    trade_f = (
        filters.get("trade_filters", {}).get("filters", {})
        if isinstance(filters.get("trade_filters"), Mapping)
        else {}
    )
    acct_f = trade_f.get("account") if isinstance(trade_f, Mapping) else None
    if isinstance(acct_f, Mapping) and acct_f.get("input"):
        want_acct = str(acct_f["input"]).strip().lower()
        if want_acct and lst.account_name.strip().lower() != want_acct:
            return False
    misc_f = (
        filters.get("misc_filters", {}).get("filters", {})
        if isinstance(filters.get("misc_filters"), Mapping)
        else {}
    )
    if isinstance(misc_f, Mapping):
        gl_f = misc_f.get("gem_level")
        if isinstance(gl_f, Mapping) and parsed.gem_level is not None:
            if isinstance(gl_f.get("min"), (int, float)) and parsed.gem_level < gl_f["min"]:
                return False
            if isinstance(gl_f.get("max"), (int, float)) and parsed.gem_level > gl_f["max"]:
                return False
        gs_f = misc_f.get("gem_sockets")
        if isinstance(gs_f, Mapping) and parsed.gem_sockets is not None:
            if isinstance(gs_f.get("min"), (int, float)) and parsed.gem_sockets < gs_f["min"]:
                return False
            if isinstance(gs_f.get("max"), (int, float)) and parsed.gem_sockets > gs_f["max"]:
                return False
    return True


def _extract_weight_group_bounds(
    base_query: Mapping[str, Any] | None,
) -> list[tuple[dict[str, float], float | None, float | None]]:
    """Extract `(stat_id_weights, min_bound, max_bound)` for bounded `weight` stat groups."""
    if not isinstance(base_query, Mapping):
        return []
    inner = base_query.get("query") if isinstance(base_query.get("query"), Mapping) else base_query
    if not isinstance(inner, Mapping):
        return []
    out: list[tuple[dict[str, float], float | None, float | None]] = []
    for grp in inner.get("stats") or ():
        if not isinstance(grp, Mapping) or grp.get("type") != "weight":
            continue
        val_map = grp.get("value", {})
        if not isinstance(val_map, Mapping):
            continue
        lo_raw = val_map.get("min")
        hi_raw = val_map.get("max")
        lo = float(lo_raw) if isinstance(lo_raw, (int, float)) else None
        hi = float(hi_raw) if isinstance(hi_raw, (int, float)) else None
        grp_weights: dict[str, float] = {}
        for flt in grp.get("filters") or ():
            if not isinstance(flt, Mapping):
                continue
            fid = str(flt.get("id") or "").strip()
            fval = flt.get("value")
            if fid and isinstance(fval, Mapping) and isinstance(fval.get("weight"), (int, float)):
                grp_weights[fid] = float(fval["weight"])
        if grp_weights:
            out.append((grp_weights, lo, hi))
    return out if any(lo is not None or hi is not None for _, lo, hi in out) else []


def _matches_weight_bounds(
    parsed: ParsedItem,
    raw_item: Mapping[str, Any] | None,
    weight_bounds: Sequence[tuple[dict[str, float], float | None, float | None]],
    bundle: EE2Bundle,
) -> bool:
    """Enforce `weight` stat-group min/max bounds post-fetch on both raw-entry and listing paths."""
    if not weight_bounds:
        return True
    for grp_weights, lo, hi in weight_bounds:
        if lo is None and hi is None:
            continue
        score: float | None = None
        if raw_item is not None:
            from poe2brain.trade.ranking import _weighted_score

            score = _weighted_score(raw_item, grp_weights, use_sum=len(weight_bounds) == 1)
        if score is None:
            w_sum, _, _ = _evaluate_weighted_item(parsed, grp_weights, {}, bundle)
            score = w_sum
        if lo is not None and score < lo:
            return False
        if hi is not None and score > hi:
            return False
    return True


def _solve_distinct_assignment(
    slot_pools: Sequence[Sequence[CuratedValuePick]],
    *,
    cost_fn: Callable[[CuratedValuePick], float],
) -> list[CuratedValuePick] | None:
    """Find a complete minimum-cost assignment of one pick per slot with distinct `listing_id`s.

    Returns `None` if any slot has no picks or no complete distinct assignment exists.
    Uses exact successive shortest augmenting paths on the slot-to-listing bipartite graph.
    """
    n_slots = len(slot_pools)
    if n_slots == 0 or any(not pool for pool in slot_pools):
        return None

    listing_to_idx: dict[str, int] = {}
    slot_edges: list[list[tuple[int, float, CuratedValuePick]]] = []
    for s_idx, pool in enumerate(slot_pools):
        best_for_lid: dict[int, tuple[float, CuratedValuePick]] = {}
        for p_idx, pick in enumerate(pool):
            key = pick.listing_id or f"__anon_{s_idx}_{p_idx}__"
            l_idx = listing_to_idx.setdefault(key, len(listing_to_idx))
            c_val = float(cost_fn(pick))
            prev = best_for_lid.get(l_idx)
            if prev is None or c_val < prev[0]:
                best_for_lid[l_idx] = (c_val, pick)
        slot_edges.append([(l_idx, c_val, p) for l_idx, (c_val, p) in best_for_lid.items()])

    n_listings = len(listing_to_idx)
    if n_listings < n_slots:
        return None

    src = 0
    sink = 1 + n_slots + n_listings
    n_nodes = sink + 1
    # Adjacency list of [to, rev_idx, cap, cost, pick_or_None]
    adj: list[list[list[Any]]] = [[] for _ in range(n_nodes)]

    def _add_edge(
        u: int, v: int, cap: int, cost: float, pick_ref: CuratedValuePick | None = None
    ) -> None:
        fwd = [v, len(adj[v]), cap, cost, pick_ref]
        rev = [u, len(adj[u]), 0, -cost, None]
        adj[u].append(fwd)
        adj[v].append(rev)

    for s_idx in range(n_slots):
        s_node = 1 + s_idx
        _add_edge(src, s_node, 1, 0.0)
        for l_idx, cost, pick_ref in slot_edges[s_idx]:
            l_node = 1 + n_slots + l_idx
            _add_edge(s_node, l_node, 1, cost, pick_ref)

    for l_idx in range(n_listings):
        l_node = 1 + n_slots + l_idx
        _add_edge(l_node, sink, 1, 0.0)

    eps = 1e-12
    for _ in range(n_slots):
        dist = [math.inf] * n_nodes
        parent_node = [-1] * n_nodes
        parent_edge = [-1] * n_nodes
        in_q = [False] * n_nodes
        dist[src] = 0.0
        queue = [src]
        in_q[src] = True
        head = 0
        while head < len(queue):
            u = queue[head]
            head += 1
            in_q[u] = False
            du = dist[u]
            for e_idx, edge in enumerate(adj[u]):
                v, _, cap, cost, _ = edge
                if cap > 0 and du + cost + eps < dist[v]:
                    dist[v] = du + cost
                    parent_node[v] = u
                    parent_edge[v] = e_idx
                    if not in_q[v]:
                        queue.append(v)
                        in_q[v] = True
        if not math.isfinite(dist[sink]):
            return None
        cur = sink
        while cur != src:
            u = parent_node[cur]
            e_idx = parent_edge[cur]
            edge = adj[u][e_idx]
            edge[2] -= 1
            adj[cur][edge[1]][2] += 1
            cur = u

    assigned: list[CuratedValuePick] = []
    for s_idx in range(n_slots):
        s_node = 1 + s_idx
        chosen: CuratedValuePick | None = None
        for edge in adj[s_node]:
            v, _, cap, _, pick_ref = edge
            if pick_ref is not None and v >= 1 + n_slots and cap == 0:
                chosen = pick_ref
                break
        if chosen is None:
            return None
        assigned.append(chosen)
    return assigned


def _joint_alternatives(
    pool: Sequence[CuratedValuePick],
    cart_candidates: Sequence[CuratedValuePick],
    *,
    max_viable: int = 3,
    max_cart_only: int = 2,
) -> list[CuratedValuePick]:
    """Lead-first standalone picks + picks that only work as part of the cart (distinct IDs)."""
    out: list[CuratedValuePick] = []
    for p in pool:
        if len(out) >= max_viable:
            break
        if p.listing_id not in {q.listing_id for q in out}:
            out.append(p)
    extra = [p for p in cart_candidates if p.listing_id not in {q.listing_id for q in out}]
    # The cart optimizes on price_ex. Keep the listing's ask on the public pick.
    return [
        p.model_copy(update={"price_ex": p.effective_total_cost_ex})
        if p.effective_total_cost_ex is not None
        else p
        for p in [*out, *extra[:max_cart_only]]
    ]


def _min_distinct_bundle_cost(slot_results: Sequence[ShoppingListSlotResult]) -> float | None:
    """Compute minimum total Exalted cost assigning each slot a distinct listing_id."""
    assigned = _solve_distinct_assignment(
        [s.top_picks for s in slot_results],
        cost_fn=lambda p: float(p.effective_total_cost_ex or p.price_ex),
    )
    if assigned is None:
        return None
    return round(sum(p.effective_total_cost_ex or p.price_ex for p in assigned), 4)


def _quantile(vals: Sequence[float], q: float) -> float | None:
    if not vals:
        return None
    ordered = sorted(vals)
    n = len(ordered)
    if n == 1:
        return round(ordered[0], 4)
    pos = max(0.0, min(1.0, q)) * (n - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return round(ordered[lo], 4)
    frac = pos - lo
    return round(ordered[lo] * (1.0 - frac) + ordered[hi] * frac, 4)


def _normalize_mod_template(line: str) -> str:
    masked = _RANGE_TOKEN_RE.sub("#", line)
    masked = _PLAIN_NUM_RE.sub("#", masked)
    clean = _WS_RE.sub(" ", masked.strip().lower()).lstrip("+")
    return clean


def _line_importance_weight(line: str) -> float:
    if DISCRETE_EXACT_MIN_RE.search(line):
        return 2.5
    if _GEAR_FILLER_RE.search(line):
        return 0.2
    if _GEAR_TOP_DRIVER_RE.search(line) or re.search(
        r"(?:equipped ring|magnitude of|extra .+ damage|additional|reservation)",
        line,
        re.I,
    ):
        return 1.5
    if _GEAR_SECONDARY_RE.search(line):
        return 1.0
    return 0.7


def _load_unique_roll_specs(unique_name: str) -> tuple[str | None, list[_UniqueRollSpec]]:
    from poe2brain.knowledge.db import GamedataDB

    try:
        with GamedataDB(auto_sync=False) as db:
            row = db.query_one(
                "SELECT slot_category, implicits_json, explicits_json FROM uniques "
                "WHERE name = ? COLLATE NOCASE AND is_live_poe2 = 1",
                (unique_name.strip(),),
            )
    except (OSError, RuntimeError, sqlite3.Error):
        return None, []
    if not row:
        return None, []

    category = resolve_slot_or_category(str(row["slot_category"]))
    specs: list[_UniqueRollSpec] = []
    for dom_name, raw_json in (
        ("implicit", row["implicits_json"]),
        ("explicit", row["explicits_json"]),
    ):
        lines = json.loads(raw_json) if raw_json else []
        for raw_line in lines:
            if not isinstance(raw_line, str):
                continue
            ranges = [(float(a), float(b)) for a, b in _RANGE_TOKEN_RE.findall(raw_line)]
            if not ranges or not any(a != b for a, b in ranges):
                continue
            lo = sum(min(a, b) for a, b in ranges) / len(ranges)
            hi = sum(max(a, b) for a, b in ranges) / len(ranges)
            if hi <= lo:
                continue
            tmpl = _normalize_mod_template(raw_line)
            inv_tmpl: str | None = None
            polarity = 1
            if re.search(r"\breduced\b", tmpl):
                inv_tmpl = re.sub(r"\breduced\b", "increased", tmpl, count=1)
                if not _DETRIMENTAL_REDUCED_SUBJECT_RE.search(raw_line):
                    polarity = -1
            elif re.search(r"\bless\b", tmpl):
                inv_tmpl = re.sub(r"\bless\b", "more", tmpl, count=1)
                if not _DETRIMENTAL_REDUCED_SUBJECT_RE.search(raw_line):
                    polarity = -1
            specs.append(
                _UniqueRollSpec(
                    raw_line=raw_line,
                    canonical_template=tmpl,
                    inverted_template=inv_tmpl,
                    lo=lo,
                    hi=hi,
                    polarity=polarity,
                    weight=_line_importance_weight(raw_line),
                    domain=dom_name,
                )
            )
    return category, specs


_SNAPSHOT_CURRENCY_NAME_TO_SLUG: tuple[tuple[str, str], ...] = (
    ("Divine Orb", "divine"),
    ("Chaos Orb", "chaos"),
    ("Orb of Annulment", "annul"),
    ("Vaal Orb", "vaal"),
    ("Orb of Alchemy", "alch"),
    ("Regal Orb", "regal"),
    ("Gemcutter's Prism", "gcp"),
    ("Artificer's Orb", "artificers"),
    ("Mirror of Kalandra", "mirror"),
)


def _probe_exchange_rate_ex(
    trade2_client: Trade2Client,
    want_slug: str,
    *,
    league: str,
) -> float | None:
    """Query `/api/trade2/exchange` for `want_slug` priced in Exalted Orbs."""
    exchange_fn = getattr(trade2_client, "exchange", None)
    if not callable(exchange_fn):
        return None
    try:
        resp = exchange_fn(have="exalted", want=want_slug, league=league)
    except (httpx.HTTPError, OSError, TradeRateLimited, ValueError, TypeError, AttributeError):
        return None
    offers = getattr(resp, "offers", None)
    if not isinstance(offers, Sequence) or isinstance(offers, (str, bytes)):
        return None
    ratios: list[float] = []
    for off in offers[:12]:
        have_c = getattr(off, "have_currency", None)
        want_c = getattr(off, "want_currency", None)
        ratio = getattr(off, "have_per_want", None)
        if (
            isinstance(have_c, str)
            and isinstance(want_c, str)
            and have_c.strip().lower() == "exalted"
            and want_c.strip().lower() == want_slug
            and isinstance(ratio, (int, float))
            and not isinstance(ratio, bool)
            and math.isfinite(float(ratio))
            and float(ratio) > 0
        ):
            ratios.append(float(ratio))
    if not ratios:
        return None
    return _quantile(ratios, 0.50)


def _format_fallback_currency_warning(league: str, rates: Mapping[str, float]) -> str:
    div_v = rates.get("divine", FALLBACK_CURRENCY_RATES_EX["divine"])
    chaos_v = rates.get("chaos", FALLBACK_CURRENCY_RATES_EX["chaos"])
    return (
        f"Live economy, cached snapshot, and Trade2 exchange rates were unavailable for "
        f"'{league}'; fell back to default currency ratios "
        f"(1 Divine = {div_v:g} Ex, 1 Chaos = {chaos_v:g} Ex)."
    )


def _format_partial_fallback_currency_warning(
    league: str,
    used_fallback_slugs: Sequence[str],
    rates: Mapping[str, float],
) -> str:
    bits = ", ".join(
        f"{slug}={rates.get(slug, FALLBACK_CURRENCY_RATES_EX.get(slug, 0.0)):g} Ex"
        for slug in sorted(set(used_fallback_slugs))
    )
    return (
        f"Used default fallback currency rate(s) for {bits} in '{league}' "
        "because live/snapshot/exchange rates did not include them."
    )


def _resolve_currency_rates_with_provenance(
    league: str = DEFAULT_LEAGUE,
    *,
    currency_rates: Mapping[str, float] | None = None,
    divine_exalted: float | None = None,
    trade2_client: Trade2Client | None = None,
    allow_live: bool = False,
    probe_exchange: bool = True,
) -> tuple[dict[str, float], float | None, str, frozenset[str]]:
    """Resolve `{slug: ex}` rates, `divine_exalted`, primary source, and fallback-filled slugs."""
    rates: dict[str, float] = {"exalted": 1.0}
    slug_source: dict[str, str] = {"exalted": "base"}

    if allow_live and trade2_client is not None:
        live_map, live_div = trade2_client._resolve_currency_rates(league)
        for k, v in live_map.items():
            if isinstance(v, (int, float)) and v > 0:
                slug = str(k).strip().lower()
                rates[slug] = float(v)
                slug_source[slug] = "live_economy"
        if live_div and live_div > 0:
            rates["divine"] = float(live_div)
            slug_source["divine"] = "live_economy"

    if currency_rates is None and ("divine" not in rates or "chaos" not in rates):
        snap = load_offline_price_snapshot(league, get_cache_dir())
        if snap is not None:
            for item_name, slug in _SNAPSHOT_CURRENCY_NAME_TO_SLUG:
                if slug in rates:
                    continue
                snap_val = snap.prices_ex.get(item_name) or snap.prices_ex.get(slug)
                if isinstance(snap_val, (int, float)) and snap_val > 0:
                    rates[slug] = float(snap_val)
                    slug_source[slug] = snap.source

    if probe_exchange and allow_live and trade2_client is not None and currency_rates is None:
        if "divine" not in rates:
            div_ex = _probe_exchange_rate_ex(trade2_client, "divine", league=league)
            if div_ex is not None and div_ex > 0:
                rates["divine"] = div_ex
                slug_source["divine"] = "trade2_exchange"
        if "chaos" not in rates:
            chaos_ex = _probe_exchange_rate_ex(trade2_client, "chaos", league=league)
            if chaos_ex is not None and chaos_ex > 0:
                rates["chaos"] = chaos_ex
                slug_source["chaos"] = "trade2_exchange"

    if currency_rates:
        for k, v in currency_rates.items():
            if isinstance(v, (int, float)) and v > 0:
                slug = str(k).strip().lower()
                rates[slug] = float(v)
                slug_source[slug] = "supplied"

    if divine_exalted is not None and divine_exalted > 0:
        rates["divine"] = float(divine_exalted)
        slug_source.setdefault("divine", "supplied")

    div_rate = rates.get("divine")
    fallback_slugs: set[str] = set()
    # Fill remaining standard Trade2 currency slugs from deterministic Softcore fallback ratios
    # without overwriting any live/snapshot/exchange/supplied rate.
    for slug, fb_val in FALLBACK_CURRENCY_RATES_EX.items():
        if slug == "divine" and currency_rates is not None and "divine" not in rates:
            # Caller explicitly passed a rate table omitting divine -> keep price_div None
            continue
        if slug not in rates:
            rates[slug] = fb_val
            fallback_slugs.add(slug)

    if currency_rates is not None:
        source = "supplied"
    elif "divine" in slug_source:
        source = slug_source["divine"]
    else:
        source = "fallback"

    if div_rate is None and currency_rates is None:
        div_rate = rates.get("divine")
    return rates, div_rate, source, frozenset(fallback_slugs)


def resolve_currency_rates_ex(
    league: str = DEFAULT_LEAGUE,
    *,
    currency_rates: Mapping[str, float] | None = None,
    divine_exalted: float | None = None,
    trade2_client: Trade2Client | None = None,
    allow_live: bool = False,
) -> tuple[dict[str, float], float | None, str]:
    """Resolve unified `{currency_slug: exalted_value}` rates + `divine_exalted` + source."""
    rates, div_rate, source, _ = _resolve_currency_rates_with_provenance(
        league,
        currency_rates=currency_rates,
        divine_exalted=divine_exalted,
        trade2_client=trade2_client,
        allow_live=allow_live,
    )
    return rates, div_rate, source


def _resolve_stat_weights_map(
    stat_weights: Mapping[str, float] | Sequence[Any] | SlotStatWeights | None,
    *,
    category: str | None,
    base_query: Mapping[str, Any] | None,
    bundle: EE2Bundle,
) -> tuple[dict[str, float], dict[str, float], dict[str, str]]:
    """Normalize explicit stat weights into `(trade_id_weights, prop_weights, id_labels)`."""
    id_weights: dict[str, float] = {}
    prop_weights: dict[str, float] = {}
    labels: dict[str, str] = {}

    raw_pairs: list[tuple[str, float, str | None]] = []
    if isinstance(stat_weights, SlotStatWeights):
        for entry in stat_weights.weights:
            if entry.weight > 0 and math.isfinite(entry.weight):
                raw_pairs.append((entry.stat_id, float(entry.weight), entry.stat_label))
    elif isinstance(stat_weights, Mapping):
        for k, v in stat_weights.items():
            w = float(v)
            if math.isfinite(w) and w != 0:
                raw_pairs.append((str(k).strip(), w, None))
    elif isinstance(stat_weights, Sequence) and not isinstance(stat_weights, (str, bytes)):
        for item in stat_weights:
            if hasattr(item, "stat_id") and hasattr(item, "weight"):
                w = float(item.weight)
                if math.isfinite(w) and w != 0:
                    raw_pairs.append((str(item.stat_id), w, getattr(item, "stat_label", None)))
            elif isinstance(item, Mapping):
                key = str(item.get("stat_id") or item.get("id") or item.get("stat") or "").strip()
                w = float(item.get("weight", 0.0))
                if key and math.isfinite(w) and w != 0:
                    raw_pairs.append((key, w, item.get("label")))
            elif isinstance(item, tuple) and len(item) >= 2:
                w = float(item[1])
                if math.isfinite(w) and w != 0:
                    raw_pairs.append((str(item[0]).strip(), w, None))
            elif isinstance(item, str) and item.strip():
                txt = item.strip()
                m = re.match(r"^(.+?)\s*[*:]\s*([+-]?\d+(?:\.\d+)?)\s*$", txt)
                if m:
                    raw_pairs.append((m.group(1).strip(), float(m.group(2)), None))
                else:
                    raw_pairs.append((txt, 1.0, None))

    if not raw_pairs and base_query is not None:
        q_inner = base_query.get("query") if "query" in base_query else base_query
        if isinstance(q_inner, Mapping):
            from poe2brain.trade.ranking import _primary_weight_group

            q_stats = [g for g in (q_inner.get("stats") or []) if isinstance(g, Mapping)]
            q_sort = base_query.get("sort") if isinstance(base_query.get("sort"), Mapping) else {}
            grp = _primary_weight_group(q_stats, q_sort)
            if grp is not None:
                for flt in grp.get("filters") or []:
                    if isinstance(flt, Mapping) and flt.get("id"):
                        w = float((flt.get("value") or {}).get("weight", 0.0))
                        if w != 0:
                            raw_pairs.append((str(flt["id"]), w, None))

    official_labels = {tid: text for _, tid, text in bundle.official_stats_flat}
    trade_cat = resolve_slot_or_category(category) if category else None

    for raw_key, weight, explicit_lbl in raw_pairs:
        low_key = _WS_RE.sub(" ", raw_key.lower().strip())
        if low_key in _PROPERTY_WEIGHT_ALIASES:
            pkey = _PROPERTY_WEIGHT_ALIASES[low_key]
            prop_weights[pkey] = weight
            labels[pkey] = explicit_lbl or raw_key
            continue
        if (
            raw_key in official_labels
            or "." in raw_key
            and raw_key.split(".", 1)[0]
            in {
                "explicit",
                "implicit",
                "pseudo",
                "fractured",
                "desecrated",
                "rune",
                "enchant",
                "crafted",
                "sanctum",
                "skill",
            }
        ):
            id_weights[raw_key] = weight
            labels[raw_key] = explicit_lbl or official_labels.get(raw_key, raw_key)
            continue

        domain_hint: str | None = None
        query_text = raw_key
        if ":" in raw_key:
            prefix, rest = raw_key.split(":", 1)
            if prefix.strip().lower() in {
                "explicit",
                "implicit",
                "pseudo",
                "fractured",
                "desecrated",
                "rune",
                "enchant",
                "crafted",
            }:
                domain_hint = prefix.strip().lower()
                query_text = rest.strip()

        hits = resolve_natural_stat(
            query_text,
            domain=domain_hint or "any",
            category=trade_cat,
            bundle=bundle,
            limit=3,
        )
        if not hits:
            continue
        best = hits[0]
        if best.equipment_filter_key:
            ekey = best.equipment_filter_key
            prop_weights[ekey] = weight
            labels[ekey] = explicit_lbl or best.ref
        elif best.trade_ids:
            tid = best.trade_ids[0]
            if best.option_value is not None and "|" not in tid:
                tid = f"{tid}|{best.option_value}"
            id_weights[tid] = weight
            labels[tid] = explicit_lbl or best.ref

    return id_weights, prop_weights, labels


def _mod_numeric_mean(mod: ParsedMod) -> float | None:
    if not mod.values:
        return None
    if len(mod.values) >= 2 and "adds " in mod.raw_text.lower() and " to " in mod.raw_text.lower():
        return (float(mod.values[0]) + float(mod.values[1])) / 2.0
    return float(mod.values[0])


_JEWEL_CORE_DOMAINS: frozenset[ModDomain] = frozenset(
    {ModDomain.EXPLICIT, ModDomain.FRACTURED, ModDomain.DESECRATED, ModDomain.CRAFTED}
)
_JEWEL_WEAPON_RES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("crossbow", re.compile(r"\bcrossbows?\b|\breload speed\b", re.I)),
    ("quarterstaff", re.compile(r"\bquarterstaves?\b|\bquarterstaff\b|\bwarstaves?\b", re.I)),
    ("bow", re.compile(r"\bbows?\b", re.I)),
    ("quiver", re.compile(r"\bquivers?\b", re.I)),
    ("spear", re.compile(r"\bspears?\b", re.I)),
    ("mace", re.compile(r"\bmaces?\b", re.I)),
    ("sword", re.compile(r"\bswords?\b", re.I)),
    ("axe", re.compile(r"\baxes?\b", re.I)),
    ("claw", re.compile(r"\bclaws?\b", re.I)),
    ("dagger", re.compile(r"\bdaggers?\b", re.I)),
    ("flail", re.compile(r"\bflails?\b", re.I)),
    ("wand", re.compile(r"\bwands?\b", re.I)),
    ("staff", re.compile(r"\bstaves?\b|\bstaff\b", re.I)),
    ("sceptre", re.compile(r"\bsceptres?\b", re.I)),
    ("shield", re.compile(r"\bshields?\b", re.I)),
    ("focus", re.compile(r"\bfocus(?:es)?\b|\bfoci\b", re.I)),
    ("totem", re.compile(r"\btotems?\b", re.I)),
    ("trap", re.compile(r"\btraps?\b", re.I)),
)
_JEWEL_MINION_RE = re.compile(r"\bminions?\b|\bundead\b|\bcompanions?\b|\bspectres?\b", re.I)
_JEWEL_SPELL_RE = re.compile(r"\bspells?\b|\bcast speed\b|\bcurses?\b", re.I)
_JEWEL_ATTACK_RE = re.compile(
    r"\battacks?\b|\bmelee\b|\baccuracy\b|\breload speed\b|\bweapon\b|\bbleed(?:ing)?\b", re.I
)
_JEWEL_CRIT_RE = re.compile(r"\bcritical\b", re.I)
_JEWEL_DEF_RES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("armour", re.compile(r"\barmour\b", re.I)),
    ("evasion", re.compile(r"\bevasion\b", re.I)),
    ("energy_shield", re.compile(r"\benergy shield\b", re.I)),
    ("block", re.compile(r"\bblock chance\b", re.I)),
)
_JEWEL_ELEMENT_RES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("fire", re.compile(r"\bfire\b|\bignit(?:e|es|ed)\b|\bburning\b", re.I)),
    ("cold", re.compile(r"\bcold\b|\bchill(?:s|ed)?\b|\bfreez(?:e|es)\b|\bfrozen\b", re.I)),
    ("lightning", re.compile(r"\blightning\b|\bshock(?:s|ed)?\b|\belectrocut(?:e|es|ed)\b", re.I)),
    ("chaos", re.compile(r"\bchaos\b|\bpoison(?:s|ed)?\b", re.I)),
)
_JEWEL_NON_OFFENCE_RE = re.compile(r"\bresistances?\b|\btaken\b|\bon you\b|\bagainst you\b", re.I)
_JEWEL_OFFENCE_RE = re.compile(
    r"\b(?:damage|speed|poison(?:s|ed)?|bleed(?:ing)?|ignit(?:e|es|ed)|penetrat(?:e|es|ion)"
    r"|magnitude)\b",
    re.I,
)
_JEWEL_ELEMENT_DAMAGE_TYPES: frozenset[str] = frozenset({"fire", "cold", "lightning", "chaos"})
_JEWEL_ATTACK_WEAPONS: frozenset[str] = frozenset(
    {
        "bow",
        "crossbow",
        "quarterstaff",
        "quiver",
        "spear",
        "mace",
        "sword",
        "axe",
        "claw",
        "dagger",
        "flail",
    }
)


class _JewelModClass(NamedTuple):
    family: str | None
    weapon: str | None
    crit: bool
    defence: str | None
    elements: frozenset[str]


@dataclass(slots=True)
class _JewelProfile:
    families: set[str] = field(default_factory=set)
    weapons: set[str] = field(default_factory=set)
    defences: set[str] = field(default_factory=set)
    elements: set[str] = field(default_factory=set)
    allow_crit: bool = False
    has_offence: bool = False

    @property
    def constrained(self) -> bool:
        return bool(
            self.families or self.weapons or self.defences or self.elements or self.has_offence
        )


def _classify_jewel_mod(text: str) -> _JewelModClass:
    """Classify a rare jewel line by whole-word tokens (family, weapon, crit, defence, elements)."""
    weapon_cls: str | None = None
    for wname, pat in _JEWEL_WEAPON_RES:
        if pat.search(text):
            weapon_cls = wname
            break

    combat_family: str | None = None
    if _JEWEL_MINION_RE.search(text):
        combat_family = "minion"
    elif _JEWEL_SPELL_RE.search(text) and not _JEWEL_ATTACK_RE.search(text):
        combat_family = "spell"
    elif _JEWEL_ATTACK_RE.search(text) or weapon_cls in _JEWEL_ATTACK_WEAPONS:
        combat_family = "attack"
    elif weapon_cls in ("wand", "staff", "focus"):
        combat_family = "spell"

    def_family = next((dname for dname, dpat in _JEWEL_DEF_RES if dpat.search(text)), None)
    elements = (
        frozenset()
        if _JEWEL_NON_OFFENCE_RE.search(text)
        else frozenset(name for name, pat in _JEWEL_ELEMENT_RES if pat.search(text))
    )
    return _JewelModClass(
        combat_family, weapon_cls, bool(_JEWEL_CRIT_RE.search(text)), def_family, elements
    )


def _jewel_profile(
    archetype: Mapping[str, Any] | None,
    id_weights: Mapping[str, float],
    weight_labels: Mapping[str, str],
) -> _JewelProfile:
    """Build the allowed jewel-mod profile from a build archetype and positive stat weights."""
    prof = _JewelProfile()
    if isinstance(archetype, Mapping):
        fam = archetype.get("combat_family")
        if fam in ("attack", "spell", "minion"):
            prof.families.add(str(fam))
            prof.has_offence = True
        prof.weapons.update(str(w) for w in archetype.get("weapon_classes") or ())
        dmg_type = str(archetype.get("damage_type") or "").strip().lower()
        if dmg_type in _JEWEL_ELEMENT_DAMAGE_TYPES:
            prof.elements.add(dmg_type)
        prof.allow_crit = archetype.get("uses_crit") is True

    for key, w in id_weights.items():
        if w <= 0:
            continue
        lbl = weight_labels.get(key, key)
        cls = _classify_jewel_mod(lbl)
        if cls.family:
            prof.families.add(cls.family)
            prof.has_offence = True
        if cls.weapon:
            prof.weapons.add(cls.weapon)
        if cls.defence:
            prof.defences.add(cls.defence)
        prof.elements |= cls.elements
        prof.allow_crit = prof.allow_crit or cls.crit
        prof.has_offence = prof.has_offence or bool(_JEWEL_OFFENCE_RE.search(lbl))

    if "bow" in prof.weapons:
        prof.weapons.add("quiver")
    if isinstance(archetype, Mapping) and archetype.get("uses_crit") is False:
        prof.allow_crit = False
    return prof


def _jewel_mod_is_off(cls: _JewelModClass, prof: _JewelProfile) -> bool:
    return (
        (cls.family is not None and bool(prof.families) and cls.family not in prof.families)
        or (cls.weapon is not None and bool(prof.weapons) and cls.weapon not in prof.weapons)
        or (cls.crit and prof.has_offence and not prof.allow_crit)
        or (cls.defence is not None and bool(prof.defences) and cls.defence not in prof.defences)
        or (bool(cls.elements) and bool(prof.elements) and cls.elements.isdisjoint(prof.elements))
    )


def _rare_jewel_weighted_multiplier(
    parsed: ParsedItem,
    matched_mod_ids: set[int],
    id_weights: Mapping[str, float],
    weight_labels: Mapping[str, str],
    archetype: Mapping[str, Any] | None = None,
) -> tuple[float, int, list[str]]:
    """Compute `(multiplier, live_count, dead_mod_lines)` for weighted rare jewels."""
    core_mods = [m for m in parsed.mods if m.domain in _JEWEL_CORE_DOMAINS]
    if not core_mods:
        return 1.0, 0, []

    prof = _jewel_profile(archetype, id_weights, weight_labels)
    live_count = 0
    dead: list[str] = []
    unmatched_neutral = 0
    for mod in core_mods:
        if id(mod) in matched_mod_ids:
            live_count += 1
        elif _jewel_mod_is_off(_classify_jewel_mod(mod.raw_text), prof):
            dead.append(mod.raw_text)
        else:
            unmatched_neutral += 1

    if live_count == 0 and (dead or unmatched_neutral > 0):
        return 0.05, 0, dead

    mult = max(0.20, 1.0 - 0.22 * len(dead) - 0.08 * unmatched_neutral)
    if live_count >= 3 and not dead:
        mult *= 1.0 + 0.05 * (live_count - 2)
    return round(mult, 4), live_count, dead


_COMPATIBLE_WEAPON_PAIRS: frozenset[frozenset[str]] = frozenset({frozenset({"bow", "quiver"})})


def _coherent_jewel_targets(
    classified: Sequence[_JewelModClass],
) -> set[tuple[str | None, str | None]]:
    """Enumerate `(family, weapon)` targets without mixing incompatible weapon lines."""
    families = {c.family for c in classified if c.family is not None}
    candidates: set[tuple[str | None, str | None]] = set()
    for fam in families:
        fam_weapons = {
            c.weapon
            for c in classified
            if c.weapon is not None and (c.family == fam or c.family is None)
        }
        if fam_weapons:
            candidates.update((fam, w) for w in fam_weapons)
        else:
            candidates.add((fam, None))
    candidates.update((None, c.weapon) for c in classified if c.family is None and c.weapon)
    return candidates


def _coherent_jewel_ok(cls: _JewelModClass, target: tuple[str | None, str | None]) -> bool:
    target_cf, target_wc = target
    cf_ok = cls.family is None or target_cf is None or cls.family == target_cf
    wc_ok = cls.weapon is None or (
        target_wc is not None
        and (
            cls.weapon == target_wc
            or frozenset({cls.weapon, target_wc}) in _COMPATIBLE_WEAPON_PAIRS
        )
    )
    return cf_ok and wc_ok


def _archetype_jewel_profile(archetype: Mapping[str, Any]) -> _JewelProfile:
    prof = _jewel_profile(archetype, {}, {})
    prof.allow_crit = archetype.get("uses_crit") is not False
    return prof


def _has_archetype_family(archetype: Mapping[str, Any] | None) -> bool:
    return isinstance(archetype, Mapping) and archetype.get("combat_family") in (
        "attack",
        "spell",
        "minion",
    )


def _rare_jewel_coherent_utility(
    mod_entries: Sequence[tuple[ParsedMod, float]],
    archetype: Mapping[str, Any] | None = None,
) -> float:
    """Score a rare jewel by its best coherent build subset, penalizing contradictory/dead lines."""
    if not mod_entries:
        return 0.0
    classified = [(_classify_jewel_mod(mod.raw_text), contrib) for mod, contrib in mod_entries]

    if isinstance(archetype, Mapping) and _has_archetype_family(archetype):
        prof = _archetype_jewel_profile(archetype)
        live_sum = sum(c for cls, c in classified if not _jewel_mod_is_off(cls, prof))
        dead_cnt = sum(1 for cls, _ in classified if _jewel_mod_is_off(cls, prof))
        return live_sum * max(0.20, 1.0 - 0.22 * dead_cnt)

    candidates = _coherent_jewel_targets([cls for cls, _ in classified])
    if not candidates:
        return sum(c for _, c in classified)

    best_score = 0.0
    for target in candidates:
        compat_sum = sum(c for cls, c in classified if _coherent_jewel_ok(cls, target))
        dead_cnt = sum(1 for cls, _ in classified if not _coherent_jewel_ok(cls, target))
        best_score = max(best_score, compat_sum * max(0.25, 1.0 - 0.20 * dead_cnt))
    return best_score


def _rare_jewel_dead_mods(
    parsed: ParsedItem,
    archetype: Mapping[str, Any] | None,
    id_weights: Mapping[str, float],
    weight_labels: Mapping[str, str],
    matched_mod_ids: set[int] | frozenset[int] = frozenset(),
) -> list[str]:
    """Return off-archetype (dead) rare jewel lines; falls back to the best coherent subset."""
    core = [m for m in parsed.mods if m.domain in _JEWEL_CORE_DOMAINS]
    classified = [_classify_jewel_mod(m.raw_text) for m in core]
    prof = (
        _archetype_jewel_profile(archetype)
        if not id_weights and isinstance(archetype, Mapping) and _has_archetype_family(archetype)
        else _jewel_profile(archetype, id_weights, weight_labels)
    )
    if prof.constrained:
        return [
            m.raw_text
            for m, cls in zip(core, classified, strict=True)
            if id(m) not in matched_mod_ids and _jewel_mod_is_off(cls, prof)
        ]
    targets = _coherent_jewel_targets(classified)
    if not targets:
        return []
    best = max(
        sorted(targets, key=repr),
        key=lambda t: sum(1 for cls in classified if _coherent_jewel_ok(cls, t)),
    )
    return [
        m.raw_text
        for m, cls in zip(core, classified, strict=True)
        if not _coherent_jewel_ok(cls, best)
    ]


def _evaluate_weighted_item(
    parsed: ParsedItem,
    id_weights: Mapping[str, float],
    prop_weights: Mapping[str, float],
    bundle: EE2Bundle,
    *,
    matched_mod_ids_out: set[int] | None = None,
    mod_contribs_out: dict[int, float] | None = None,
    totals_out: dict[str, float] | None = None,
) -> tuple[float, list[tuple[float, str]], list[dict[str, Any]]]:
    """Compute exact weighted sum across all mod domains, pseudo totals, and item properties."""
    totals: dict[str, float] = defaultdict(float)
    suffix_to_keys: dict[str, list[str]] = defaultdict(list)
    for wid in id_weights:
        if m := _STAT_SUFFIX_RE.search(wid):
            suffix_to_keys[m.group(1)].append(wid)

    pools = {
        "# to maximum Life": "pseudo.pseudo_total_life",
        "# to maximum Mana": "pseudo.pseudo_total_mana",
        "# to maximum Energy Shield": "pseudo.pseudo_total_energy_shield",
        "#% increased Movement Speed": "pseudo.pseudo_increased_movement_speed",
    }
    resistances: set[str] = set()
    contrib_lines: list[tuple[float, str]] = []
    pinpoints: list[tuple[float, dict[str, Any]]] = []

    for mod in parsed.mods:
        lookup_txt = re.sub(r"^bonded:\s*", "", mod.raw_text.strip(), flags=re.I)
        stat = match_mod_line(lookup_txt, mod.domain, bundle=bundle)
        val = (
            stat.value if (stat is not None and stat.value is not None) else _mod_numeric_mean(mod)
        )
        if val is None and stat is not None and stat.option_value is not None:
            val = 1.0
        if val is None:
            continue
        candidate_ids = list(
            dict.fromkeys([*(mod.trade_stat_ids or ()), *(stat.trade_ids if stat else ())])
        )
        matched_wkey: str | None = next((cid for cid in candidate_ids if cid in id_weights), None)
        if matched_wkey is None:
            for cid in candidate_ids:
                sm = _STAT_SUFFIX_RE.search(cid)
                if sm and sm.group(1) in suffix_to_keys:
                    # Allow rune/enchant/fractured/implicit/desecrated/crafted equivalents
                    candidates = [
                        k for k in suffix_to_keys[sm.group(1)] if k.startswith("explicit.")
                    ] or list(suffix_to_keys[sm.group(1)])
                    if candidates:
                        matched_wkey = candidates[0]
                        break
        if matched_wkey is not None:
            totals[matched_wkey] += float(val)
            w_contrib = float(val) * id_weights[matched_wkey]
            if matched_mod_ids_out is not None and w_contrib > 0:
                matched_mod_ids_out.add(id(mod))
            if mod_contribs_out is not None:
                mod_contribs_out[id(mod)] = mod_contribs_out.get(id(mod), 0.0) + w_contrib
            contrib_lines.append((w_contrib, format_mod_line_display(mod)))
            if candidate_ids and float(val) > 0 and (stat is None or stat.option_value is None):
                lead_id = candidate_ids[0]
                if "|" not in lead_id and not lead_id.startswith("rune."):
                    pinpoints.append((w_contrib, {"id": lead_id, "value": {"min": val}}))

        if stat is None:
            continue
        affix_pin = (
            _affix_pin_id(candidate_ids) if float(val) > 0 and stat.option_value is None else None
        )
        if pool := pools.get(stat.ref):
            totals[pool] += float(val)
            if pool in id_weights:
                w_contrib = float(val) * id_weights[pool]
                if matched_mod_ids_out is not None and w_contrib > 0:
                    matched_mod_ids_out.add(id(mod))
                if mod_contribs_out is not None:
                    mod_contribs_out[id(mod)] = mod_contribs_out.get(id(mod), 0.0) + w_contrib
                contrib_lines.append((w_contrib, format_mod_line_display(mod)))
                pinpoints.append((w_contrib, {"id": pool, "value": {"min": val}}))

        if stat.ref == "# to all Attributes":
            attrs = ["Strength", "Dexterity", "Intelligence"]
            totals["pseudo.pseudo_total_all_attributes"] += float(val)
        elif re.fullmatch(
            r"# to (?:Strength|Dexterity|Intelligence)"
            r"(?: and (?:Strength|Dexterity|Intelligence))?",
            stat.ref,
        ):
            attrs = stat.ref.removeprefix("# to ").split(" and ")
        else:
            attrs = []
        attr_contrib = 0.0
        if stat.ref == "# to all Attributes":
            attr_contrib += float(val) * id_weights.get("pseudo.pseudo_total_all_attributes", 0.0)
        for attr in attrs:
            totals["pseudo.pseudo_total_attributes"] += float(val)
            totals[f"pseudo.pseudo_total_{attr.lower()}"] += float(val)
            attr_contrib += float(val) * (
                id_weights.get("pseudo.pseudo_total_attributes", 0.0)
                + id_weights.get(f"pseudo.pseudo_total_{attr.lower()}", 0.0)
            )
        if attr_contrib > 0:
            if matched_mod_ids_out is not None:
                matched_mod_ids_out.add(id(mod))
            if mod_contribs_out is not None:
                mod_contribs_out[id(mod)] = mod_contribs_out.get(id(mod), 0.0) + attr_contrib
            contrib_lines.append((attr_contrib, format_mod_line_display(mod)))
            if affix_pin:
                pinpoints.append((attr_contrib, {"id": affix_pin, "value": {"min": val}}))

        elems = resistance_elements(stat.ref)
        if len(elems) == 3:
            totals["pseudo.pseudo_total_all_elemental_resistances"] += float(val)
        if elems:
            res_pseudo_contrib = 0.0
            for elem in elems:
                resistances.add(elem)
                totals["pseudo.pseudo_total_resistance"] += float(val)
                elem_key = f"pseudo.pseudo_total_{elem.lower()}_resistance"
                totals[elem_key] += float(val)
                if elem_key in id_weights:
                    res_pseudo_contrib += float(val) * id_weights[elem_key]
                if "pseudo.pseudo_total_resistance" in id_weights:
                    res_pseudo_contrib += float(val) * id_weights["pseudo.pseudo_total_resistance"]
                if elem != "Chaos":
                    totals["pseudo.pseudo_total_elemental_resistance"] += float(val)
                    if "pseudo.pseudo_total_elemental_resistance" in id_weights:
                        res_pseudo_contrib += (
                            float(val) * id_weights["pseudo.pseudo_total_elemental_resistance"]
                        )
            if res_pseudo_contrib > 0:
                if matched_mod_ids_out is not None:
                    matched_mod_ids_out.add(id(mod))
                if mod_contribs_out is not None:
                    mod_contribs_out[id(mod)] = (
                        mod_contribs_out.get(id(mod), 0.0) + res_pseudo_contrib
                    )
                contrib_lines.append((res_pseudo_contrib, format_mod_line_display(mod)))
                if affix_pin:
                    pinpoints.append((res_pseudo_contrib, {"id": affix_pin, "value": {"min": val}}))

    if resistances:
        totals["pseudo.pseudo_count_resistances"] = float(len(resistances))
        totals["pseudo.pseudo_count_elemental_resistances"] = float(len(resistances - {"Chaos"}))

    prop_values: dict[str, tuple[float | None, str]] = {
        "pdps": (parsed.physical_dps, f"{parsed.physical_dps or 0:g} pDPS"),
        "edps": (parsed.elemental_dps, f"{parsed.elemental_dps or 0:g} eDPS"),
        "dps": (parsed.total_dps, f"{parsed.total_dps or 0:g} DPS"),
        "aps": (parsed.attacks_per_second, f"{parsed.attacks_per_second or 0:g} APS"),
        "ar": (float(parsed.armour) if parsed.armour else None, f"{parsed.armour} Armour"),
        "ev": (float(parsed.evasion) if parsed.evasion else None, f"{parsed.evasion} Evasion"),
        "es": (
            float(parsed.energy_shield) if parsed.energy_shield else None,
            f"{parsed.energy_shield} ES",
        ),
        "ward": (float(parsed.ward) if parsed.ward else None, f"{parsed.ward} Ward"),
        "block": (parsed.block_chance, f"{parsed.block_chance or 0:g}% Block"),
        "spirit": (float(parsed.spirit) if parsed.spirit else None, f"{parsed.spirit} Spirit"),
        "quality": (float(parsed.quality) if parsed.quality > 0 else None, f"+{parsed.quality}% Q"),
        "rune_sockets": (
            float(parsed.rune_sockets) if parsed.rune_sockets > 0 else None,
            f"{parsed.rune_sockets} Sockets",
        ),
        "gem_level": (
            float(parsed.gem_level) if parsed.gem_level else None,
            f"Lv{parsed.gem_level}",
        ),
        "gem_sockets": (
            float(parsed.gem_sockets) if parsed.gem_sockets else None,
            f"{parsed.gem_sockets}S",
        ),
    }

    if totals_out is not None:
        totals_out.update(totals)
    weighted_sum = sum(totals[k] * w for k, w in id_weights.items() if k in totals)
    for pkey, pw in prop_weights.items():
        pval, plabel = prop_values.get(pkey, (None, ""))
        if pval is not None:
            c = pval * pw
            weighted_sum += c
            contrib_lines.append((c, plabel))

    contrib_lines.sort(key=lambda pair: pair[0], reverse=True)
    dedup_lines: list[tuple[float, str]] = []
    seen_txt: set[str] = set()
    for sc, txt in contrib_lines:
        if sc > 0 and txt not in seen_txt:
            seen_txt.add(txt)
            dedup_lines.append((sc, txt))

    pinpoints.sort(key=lambda pair: pair[0], reverse=True)
    top_pinpoints: list[dict[str, Any]] = []
    seen_pids: set[str] = set()
    for _, flt in pinpoints:
        fid = flt["id"]
        if fid not in seen_pids:
            seen_pids.add(fid)
            top_pinpoints.append(flt)
        if len(top_pinpoints) >= 2:
            break

    return round(weighted_sum, 4), dedup_lines, top_pinpoints


def _score_extra_item_layers(
    parsed: ParsedItem,
    raw_item: Mapping[str, Any] | None = None,
) -> tuple[float, list[tuple[float, str]]]:
    """Score non-explicit item layers: `runeMods`, `enchantMods`, `corruptedMods`, sockets, Q."""
    extra_utility = 0.0
    extra_highlights: list[tuple[float, str]] = []

    if parsed.rune_sockets > 0 and parsed.rarity != ItemRarity.GEM:
        sock_util = min(24.0, parsed.rune_sockets * 6.0)
        extra_utility += sock_util
        socketed_names: list[str] = []
        if isinstance(raw_item, Mapping):
            _, socketed_names = extract_socketed_rune_names(raw_item)
        if socketed_names:
            counts = Counter(socketed_names)
            summary_bits = [f"{name} x{cnt}" if cnt > 1 else name for name, cnt in counts.items()]
            sock_lbl = f"{parsed.rune_sockets} Sockets ({', '.join(summary_bits)})"
            extra_highlights.append((85.0, sock_lbl))
        else:
            extra_highlights.append((74.0, f"{parsed.rune_sockets} Sockets"))

    if parsed.quality > 0 and parsed.rarity != ItemRarity.GEM:
        extra_utility += min(12.0, (parsed.quality / 20.0) * 4.0)
        if parsed.quality >= 20:
            extra_highlights.append((52.0, f"+{parsed.quality}% Quality"))

    # Aggregate runeMods by normalized template so split socket lines and summed lines score alike
    rune_groups: dict[str, list[tuple[ParsedMod, str, float | None]]] = defaultdict(list)
    for mod in parsed.mods:
        if mod.domain == ModDomain.RUNE:
            clean_txt = re.sub(r"^bonded:\s*", "", mod.raw_text.strip(), flags=re.I)
            tmpl = _normalize_mod_template(clean_txt)
            rune_groups[tmpl].append((mod, clean_txt, _mod_numeric_mean(mod)))

    for entries in rune_groups.values():
        first_mod, clean_txt, _ = entries[0]
        num_vals = [v for _, _, v in entries if v is not None]
        w = _line_importance_weight(clean_txt)
        if num_vals:
            summed_val = sum(num_vals)
            if DISCRETE_EXACT_MIN_RE.search(clean_txt):
                mag = 1.65
            else:
                mag = min(2.4, 0.75 + math.log1p(abs(summed_val)) / 3.2)
            r_util = w * mag * 7.5
            if len(entries) > 1:
                sum_str = f"{summed_val:g}"
                replaced = _PLAIN_NUM_RE.sub(
                    f"+{sum_str}" if first_mod.raw_text.strip().startswith("+") else sum_str,
                    first_mod.raw_text,
                    count=1,
                )
                disp = f"{replaced} (rune)"
            else:
                disp = format_mod_line_display(first_mod)
            extra_utility += r_util
            extra_highlights.append((68.0 + r_util, disp))
        else:
            r_util = max(1.0, w) * 11.0
            extra_utility += r_util
            extra_highlights.append((72.0 + r_util, format_mod_line_display(first_mod)))

    for mod in parsed.mods:
        if mod.domain == ModDomain.ENCHANT:
            if "allocates " in mod.raw_text.lower():
                e_util = 16.0
                extra_utility += e_util
                extra_highlights.append((90.0, format_mod_line_display(mod)))
            else:
                w = max(0.9, _line_importance_weight(mod.raw_text))
                e_util = w * 10.5
                extra_utility += e_util
                extra_highlights.append((82.0, format_mod_line_display(mod)))
        elif mod.domain == ModDomain.CORRUPTED:
            w = max(1.0, _line_importance_weight(mod.raw_text))
            c_util = w * 11.5
            extra_utility += c_util
            extra_highlights.append((88.0, format_mod_line_display(mod)))

    return round(extra_utility, 4), extra_highlights


def _evaluate_unique_rolls(
    parsed: ParsedItem,
    specs: Sequence[_UniqueRollSpec],
    bundle: EE2Bundle,
    *,
    raw_item: Mapping[str, Any] | None = None,
) -> tuple[float | None, float, list[str], list[dict[str, Any]]]:
    """Score a unique item against `poe2.sqlite` roll ranges PLUS sockets/runes/enchants."""
    if not specs:
        return None, 0.0, [], []

    mod_by_tmpl: dict[str, list[tuple[ParsedMod, float, bool]]] = defaultdict(list)
    for mod in parsed.mods:
        if mod.domain in (ModDomain.RUNE, ModDomain.ENCHANT, ModDomain.CORRUPTED):
            continue
        val = _mod_numeric_mean(mod)
        if val is None:
            continue
        tmpl = _normalize_mod_template(mod.raw_text)
        mod_by_tmpl[tmpl].append((mod, val, False))

    total_w = 0.0
    weighted_pct_sum = 0.0
    highlights: list[tuple[float, str]] = []
    pinpoints: list[tuple[float, dict[str, Any]]] = []

    for spec in specs:
        hit_entry: tuple[ParsedMod, float, bool] | None = None
        if spec.canonical_template in mod_by_tmpl and mod_by_tmpl[spec.canonical_template]:
            hit_entry = mod_by_tmpl[spec.canonical_template][0]
        elif spec.inverted_template and spec.inverted_template in mod_by_tmpl:
            orig_mod, orig_val, _ = mod_by_tmpl[spec.inverted_template][0]
            hit_entry = (orig_mod, -orig_val, True)

        if hit_entry is None:
            continue
        mod, eff_val, was_inverted = hit_entry
        span = spec.hi - spec.lo
        if span <= 0:
            continue
        if spec.polarity >= 0:
            frac = (eff_val - spec.lo) / span
        else:
            frac = (spec.hi - eff_val) / span
        pct = max(0.0, min(100.0, frac * 100.0))
        total_w += spec.weight
        weighted_pct_sum += spec.weight * pct

        lo_disp = f"{spec.lo:g}"
        hi_disp = f"{spec.hi:g}"
        highlights.append(
            (
                spec.weight * (0.5 + frac) * 65.0,
                f"{mod.raw_text} [{lo_disp}-{hi_disp}, {pct:.0f}%]",
            )
        )
        if not was_inverted and spec.polarity >= 0:
            matched = match_mod_line(mod.raw_text, mod.domain, bundle=bundle)
            if (
                matched
                and matched.trade_ids
                and matched.value is not None
                and matched.value > 0
                and matched.option_value is None
            ):
                tid = matched.trade_ids[0]
                if "|" not in tid:
                    pinpoints.append(
                        (spec.weight * frac, {"id": tid, "value": {"min": matched.value}})
                    )

    extra_util, extra_hl = _score_extra_item_layers(parsed, raw_item)
    highlights.extend(extra_hl)

    if total_w <= 0:
        return None, 0.0, [h[1] for h in highlights[:4]], []

    intrinsic_pct = round(max(0.0, min(100.0, weighted_pct_sum / total_w)), 2)
    utility = round(intrinsic_pct + extra_util, 2)
    highlights.sort(key=lambda pair: pair[0], reverse=True)
    dedup_hl: list[str] = []
    for _, txt in highlights:
        if txt not in dedup_hl:
            dedup_hl.append(txt)
        if len(dedup_hl) >= 4:
            break
    pinpoints.sort(key=lambda pair: pair[0], reverse=True)
    return (
        intrinsic_pct,
        utility,
        dedup_hl,
        [flt for _, flt in pinpoints[:2]],
    )


def _evaluate_general_item_utility(
    parsed: ParsedItem,
    *,
    trade_category: str | None,
    bundle: EE2Bundle,
    cohort_stat_maxima: Mapping[str, float],
    raw_item: Mapping[str, Any] | None = None,
    build_archetype: Mapping[str, Any] | None = None,
) -> tuple[float | None, float, list[str], list[dict[str, Any]]]:
    """General data-driven utility scorer across all PoE2 mod layers and item classes."""
    highlights: list[tuple[float, str]] = []
    pinpoints: list[tuple[float, dict[str, Any]]] = []

    if parsed.rarity == ItemRarity.GEM or (trade_category and trade_category.startswith("gem")):
        lvl = parsed.gem_level or 1
        socks = parsed.gem_sockets or 0
        qual = parsed.quality or 0
        lvl_score = min(50.0, max(0.0, (lvl - 14) / 7.0) * 42.0 + (8.0 if lvl >= 21 else 0.0))
        sock_score = min(35.0, max(0, socks - 1) * 8.75)
        qual_score = min(15.0, (qual / 23.0) * 15.0)
        corrupt_adj = -4.0 if (parsed.corrupted and lvl < 21 and qual <= 20 and socks < 5) else 0.0
        gem_pct = round(max(0.0, min(100.0, lvl_score + sock_score + qual_score + corrupt_adj)), 2)
        parts: list[str] = [f"Lv{lvl}"]
        if socks:
            parts.append(f"{socks} Sockets")
        if qual:
            parts.append(f"+{qual}% Quality")
        if parsed.corrupted:
            parts.append("Corrupted")
        return gem_pct, gem_pct, [" / ".join(parts)], []

    # Panel contributions (weapons & defences) normalized against cohort maxima
    panel_score = 0.0
    if trade_category in _WEAPON_CLASSES_WITH_DPS and parsed.total_dps and parsed.total_dps > 0:
        max_dps = max(cohort_stat_maxima.get("__panel_dps__", 0.0), parsed.total_dps)
        max_pdps = max(cohort_stat_maxima.get("__panel_pdps__", 0.0), parsed.physical_dps or 0.0)
        dps_ratio = parsed.total_dps / max_dps if max_dps > 0 else 0.0
        pdps_ratio = (
            (parsed.physical_dps / max_pdps)
            if (
                parsed.physical_dps
                and max_pdps > 0
                and parsed.physical_dps >= 0.6 * parsed.total_dps
            )
            else dps_ratio
        )
        panel_score += 55.0 * max(dps_ratio, pdps_ratio)
        if parsed.physical_dps and parsed.physical_dps >= 0.6 * parsed.total_dps:
            highlights.append((95.0, f"{parsed.physical_dps:.1f} pDPS"))
        else:
            highlights.append((95.0, f"{parsed.total_dps:.1f} DPS"))
        if parsed.critical_hit_chance:
            highlights.append((60.0, f"{parsed.critical_hit_chance:g}% Crit"))
        if parsed.attacks_per_second:
            highlights.append((58.0, f"{parsed.attacks_per_second:g} APS"))

    def_panel_pts = (
        42.0
        if trade_category in ("armour.chest", "armour.shield", "armour.buckler", "armour.focus")
        else 24.0
    )
    for def_key, def_val, def_lbl in (
        ("__panel_es__", parsed.energy_shield, "ES"),
        ("__panel_ev__", parsed.evasion, "Evasion"),
        ("__panel_ar__", parsed.armour, "Armour"),
        ("__panel_ward__", parsed.ward, "Ward"),
    ):
        if def_val and def_val > 0:
            dmax = max(cohort_stat_maxima.get(def_key, 0.0), float(def_val))
            if dmax > 0:
                panel_score += def_panel_pts * (float(def_val) / dmax)
                highlights.append((72.0, f"{def_val} {def_lbl}"))

    if parsed.spirit and parsed.spirit > 0:
        smax = max(cohort_stat_maxima.get("__panel_spirit__", 0.0), float(parsed.spirit))
        panel_score += 25.0 * (float(parsed.spirit) / smax)
        highlights.append((88.0, f"{parsed.spirit} Spirit"))

    # Match and tier-score affixes across implicit, explicit, fractured, desecrated, crafted
    explicit_like = sum(
        1
        for m in parsed.mods
        if m.domain
        in (
            ModDomain.EXPLICIT,
            ModDomain.FRACTURED,
            ModDomain.DESECRATED,
            ModDomain.CRAFTED,
        )
    )
    matched_pairs = match_item_trade_mods(
        parsed,
        trade_category=trade_category,
        explicit_like_count=explicit_like,
        collapse_to_explicit=False,
        bundle=bundle,
    )
    extra_domains = (ModDomain.RUNE, ModDomain.ENCHANT, ModDomain.CORRUPTED)
    core_pairs = [(m, st) for m, st in matched_pairs if m.domain not in extra_domains]
    matched_mod_ids = {id(m) for m, _ in core_pairs}
    scored_mods = score_item_mods(parsed, core_pairs, trade_category=trade_category)

    mod_utility = 0.0
    jewel_mod_contribs: list[tuple[ParsedMod, float]] = []
    is_non_unique_jewel = trade_category == "jewel" and parsed.rarity != ItemRarity.UNIQUE
    ranged_pct_sum = 0.0
    ranged_w_sum = 0.0
    tier_weights = {4: 2.2, 3: 1.8, 2: 1.2, 1: 0.7, 0: 0.15}

    for sm in scored_mods:
        tw = tier_weights.get(sm.tier, 0.5)
        val = sm.matched.value if sm.matched.value is not None else _mod_numeric_mean(sm.mod)
        fullness = 0.65
        if sm.mod.roll_ranges and sm.mod.values:
            lo = sum(r.min for r in sm.mod.roll_ranges) / len(sm.mod.roll_ranges)
            hi = sum(r.max for r in sm.mod.roll_ranges) / len(sm.mod.roll_ranges)
            v_mean = _mod_numeric_mean(sm.mod) or lo
            fullness = 1.0 if hi <= lo else max(0.0, min(1.0, (v_mean - lo) / (hi - lo)))
            ranged_pct_sum += tw * (fullness * 100.0)
            ranged_w_sum += tw
        elif val is not None and val > 0:
            ref_max = cohort_stat_maxima.get(sm.matched.ref, abs(float(val)))
            if ref_max > 0:
                fullness = max(0.1, min(1.0, float(val) / ref_max))
        elif val is None:
            fullness = 0.8

        contrib = tw * (0.35 + 0.65 * fullness) * 18.0
        if is_non_unique_jewel and sm.mod.domain in _JEWEL_CORE_DOMAINS:
            jewel_mod_contribs.append((sm.mod, contrib))
        else:
            mod_utility += contrib
        if sm.tier >= 1:
            highlights.append((sm.score * (0.5 + 0.5 * fullness), format_mod_line_display(sm.mod)))
            if (
                sm.matched.trade_ids
                and val is not None
                and val > 0
                and sm.matched.option_value is None
            ):
                tid = sm.matched.trade_ids[0]
                if "|" not in tid and not tid.startswith("rune."):
                    pinpoints.append((sm.score * fullness, {"id": tid, "value": {"min": val}}))

    # Score any unmatched implicit/explicit/fractured/desecrated/crafted lines so zero layers drop
    for mod in parsed.mods:
        if id(mod) in matched_mod_ids or mod.domain in (*extra_domains, ModDomain.SKILL):
            continue
        w = _line_importance_weight(mod.raw_text)
        dom_mult = 1.2 if mod.domain in (ModDomain.FRACTURED, ModDomain.DESECRATED) else 1.0
        u_contrib = w * 14.0 * dom_mult
        if is_non_unique_jewel and mod.domain in _JEWEL_CORE_DOMAINS:
            jewel_mod_contribs.append((mod, u_contrib))
        else:
            mod_utility += u_contrib
        highlights.append((w * 48.0 * dom_mult, format_mod_line_display(mod)))

    if is_non_unique_jewel and jewel_mod_contribs:
        mod_utility += _rare_jewel_coherent_utility(jewel_mod_contribs, build_archetype)

    extra_util, extra_hl = _score_extra_item_layers(parsed, raw_item)
    highlights.extend(extra_hl)
    raw_utility = panel_score + mod_utility + extra_util
    intrinsic_pct = round(ranged_pct_sum / ranged_w_sum, 2) if ranged_w_sum > 0 else None

    highlights.sort(key=lambda pair: pair[0], reverse=True)
    dedup_hl: list[str] = []
    for _, txt in highlights:
        if txt not in dedup_hl:
            dedup_hl.append(txt)
        if len(dedup_hl) >= 4:
            break

    pinpoints.sort(key=lambda pair: pair[0], reverse=True)
    dedup_pins: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for _, flt in pinpoints:
        if flt["id"] not in seen_ids:
            seen_ids.add(flt["id"])
            dedup_pins.append(flt)
        if len(dedup_pins) >= 2:
            break

    return intrinsic_pct, round(raw_utility, 4), dedup_hl, dedup_pins


def _build_narrowed_buy_url(
    listing: TradeListing,
    parsed: ParsedItem,
    *,
    league: str,
    trade_category: str | None,
    pinpoint_filters: Sequence[dict[str, Any]],
    status: str = "securable",
    web_base_url: str = GGG_TRADE2_WEB_BASE_URL,
    bundle: EE2Bundle | None = None,
) -> str:
    """Construct an account-pinned `?q=` Trade2 narrowed seller search URL.

    Trade2 URLs do not accept a listing ID and pin at most two stat minimums, so multiple
    similar items from the same seller can match; verify the listing and rolls before buying.
    Without scoring pins, the item's strongest numeric affixes are pinned instead.
    """
    inner: dict[str, Any] = {"status": {"option": status}}
    # Trade2 resolves `name` only for uniques; procedural rare names fail with HTTP 400
    # "Unknown item name".
    if listing.item_name and parsed.rarity == ItemRarity.UNIQUE:
        inner["name"] = listing.item_name
    if listing.base_type and listing.base_type != "Unknown Base":
        inner["type"] = listing.base_type

    filters: dict[str, Any] = {}
    inner["filters"] = filters

    type_f: dict[str, Any] = {}
    if trade_category:
        type_f["category"] = {"option": trade_category}
    ilvl = listing.item_level or parsed.item_level
    if ilvl is not None and ilvl > 0:
        type_f["ilvl"] = {"min": int(ilvl), "max": int(ilvl)}
    if type_f:
        filters["type_filters"] = {"filters": type_f}

    if parsed.rune_sockets > 0 and parsed.rarity != ItemRarity.GEM:
        filters["equipment_filters"] = {
            "filters": {
                "total_augment_sockets": {
                    "min": parsed.rune_sockets,
                    "max": parsed.rune_sockets,
                }
            }
        }

    trade_f: dict[str, Any] = {}
    acct = listing.account_name.strip()
    if acct and acct.lower() != "unknown":
        trade_f["account"] = {"input": acct}
    curr = listing.price_currency.strip().lower()
    if curr in _VALID_TRADE_PRICE_OPTIONS:
        trade_f["price"] = {
            "option": curr,
            "min": listing.price_amount,
            "max": listing.price_amount,
        }
    else:
        trade_f["price"] = {"max": math.ceil(listing.price_exalted * 1.05)}
    filters["trade_filters"] = {"filters": trade_f}

    misc_f: dict[str, Any] = {
        "corrupted": {"option": "true" if listing.corrupted else "false"},
    }
    if parsed.rarity == ItemRarity.GEM:
        if parsed.gem_level:
            misc_f["gem_level"] = {"min": parsed.gem_level}
        if parsed.gem_sockets:
            misc_f["gem_sockets"] = {"min": parsed.gem_sockets}
        if parsed.quality > 0:
            filters.setdefault("type_filters", {"filters": {}})["filters"]["quality"] = {
                "min": parsed.quality
            }
    filters["misc_filters"] = {"filters": misc_f}

    pins = list(pinpoint_filters[:2]) or _fallback_affix_pins(parsed, bundle)
    inner["stats"] = [{"type": "and", "filters": pins}]
    return build_prefilled_trade_url(
        league, {"query": inner, "sort": {"price": "asc"}}, web_base_url=web_base_url
    )


_PIN_AFFIX_PREFIXES = ("explicit.", "implicit.", "fractured.", "desecrated.", "crafted.")


def _affix_pin_id(trade_ids: Sequence[str]) -> str | None:
    return next((t for t in trade_ids if t.startswith(_PIN_AFFIX_PREFIXES) and "|" not in t), None)


def _fallback_affix_pins(
    parsed: ParsedItem, bundle: EE2Bundle | None, *, limit: int = 2
) -> list[dict[str, Any]]:
    """Top numeric explicit/implicit affixes resolved to Trade2 stat IDs (`min` = own roll)."""
    ranked: list[tuple[float, str, float]] = []
    seen: set[str] = set()
    for mod in parsed.mods:
        if mod.domain not in (*_JEWEL_CORE_DOMAINS, ModDomain.IMPLICIT):
            continue
        st = match_mod_line(mod.raw_text, mod.domain, bundle=bundle)
        if st is None or st.value is None or st.value <= 0 or st.option_value is not None:
            continue
        tid = _affix_pin_id([*(mod.trade_stat_ids or ()), *st.trade_ids])
        if tid is None or tid in seen:
            continue
        seen.add(tid)
        ranked.append((_line_importance_weight(mod.raw_text), tid, float(st.value)))
    ranked.sort(key=lambda r: -r[0])
    return [{"id": tid, "value": {"min": val}} for _, tid, val in ranked[:limit]]


def _curated_fallback(
    url: str | None,
    base_query: Mapping[str, Any] | None,
    *,
    league: str,
    status: str,
    band: Mapping[str, Any],
    rates: Mapping[str, float],
) -> str | None:
    """Tighten a copy of the actual fallback, preserving its stat groups, sort and filters."""
    if url:
        encoded = parse_qs(urlparse(url).query).get("q")
        if not encoded:
            return url
        try:
            payload = json.loads(encoded[0])
        except ValueError:
            return url
        if not isinstance(payload, dict) or not isinstance(payload.get("query"), dict):
            return url
    elif base_query and band["action"] == "tighten":
        payload = deepcopy(base_query if "query" in base_query else {"query": base_query})
    else:
        return url
    query = payload["query"]
    changed = query.get("status") != {"option": status}
    query["status"] = {"option": status}
    if "max_price_ex" in band:
        filters = query.setdefault("filters", {})
        trade = filters.setdefault("trade_filters", {"filters": {}})["filters"]
        price = trade.setdefault("price", {})
        unit = rates.get(price.get("option", "exalted"))
        if unit and band["max_price_ex"] / unit < price.get("max", math.inf):
            price["max"] = round(band["max_price_ex"] / unit, 4)
            changed = True
    return build_prefilled_trade_url(league, payload) if changed or not url else url


def _add_exact_stat_pin(stat_id: str, value: float, payload: dict[str, Any]) -> None:
    payload["query"]["stats"][0]["filters"].append(
        {"id": stat_id, "value": {"min": value, "max": value}}
    )


def _set_exact_filter(group: str, key: str, value: float, payload: dict[str, Any]) -> None:
    filters = payload["query"].setdefault("filters", {})
    filters.setdefault(group, {"filters": {}}).setdefault("filters", {})[key] = {
        "min": value,
        "max": value,
    }


def _pin_tighteners(
    pick: CuratedValuePick, payload: Mapping[str, Any], bundle: EE2Bundle
) -> list[Callable[[dict[str, Any]], None]]:
    """Ordered distinguishing filters: unpinned exact stat rolls, defences, quality, req level."""
    pinned = {f.get("id") for g in payload["query"].get("stats") or () for f in g["filters"]}
    out: list[Callable[[dict[str, Any]], None]] = []
    for line in pick.mods:
        m = _MOD_LINE_SUFFIX_DOMAIN_RE.match(line)
        text, dom = (m.group("txt"), m.group("dom")) if m else (line, "explicit")
        if dom in ("rune", "skill"):
            continue
        st = match_mod_line(text, dom, bundle=bundle)
        if st is None or st.value is None or st.option_value is not None or not st.trade_ids:
            continue
        tid = st.trade_ids[0]
        if "|" in tid or tid in pinned:
            continue
        pinned.add(tid)
        out.append(partial(_add_exact_stat_pin, tid, st.value))
    for key, val in (("ar", pick.armour), ("ev", pick.evasion), ("es", pick.energy_shield)):
        if val:
            out.append(partial(_set_exact_filter, "equipment_filters", key, val))
    if pick.quality:
        out.append(partial(_set_exact_filter, "misc_filters", "quality", pick.quality))
    if pick.required_level:
        out.append(partial(_set_exact_filter, "req_filters", "lvl", pick.required_level))
    return out


def verify_pinned_buy_link(
    pick: CuratedValuePick,
    *,
    trade2_client: Trade2Client,
    league: str = DEFAULT_LEAGUE,
    bundle: EE2Bundle | None = None,
    max_rounds: int = 4,
) -> CuratedValuePick:
    """Tighten an account-pinned buy link until Trade2 proves `pinned_match_count == 1`.

    Each round adds one distinguishing filter and keeps it only while the target listing
    still matches. `pin_verified` is True only for an exact (non-`inexact`) single result
    that is the pick itself.
    """
    payload = json.loads(parse_qs(urlparse(pick.buy_url).query)["q"][0])
    status = (payload["query"].get("status") or {}).get("option", "securable")

    def _search(body: Mapping[str, Any]) -> tuple[int, list[str], bool]:
        resp = trade2_client.search(
            body, league=league, status_option=status, sort={"price": "asc"}
        )
        return resp.total, list(resp.result), bool(resp.inexact)

    total, ids, inexact = _search(payload)
    if pick.listing_id in ids:
        rounds = 0
        for tighten in _pin_tighteners(pick, payload, bundle or get_default_bundle()):
            if (total <= 1 and not inexact) or rounds >= max_rounds:
                break
            cand = deepcopy(payload)
            tighten(cand)
            c_total, c_ids, c_inexact = _search(cand)
            rounds += 1
            if c_total >= 1 and pick.listing_id in c_ids:
                payload, total, ids, inexact = cand, c_total, c_ids, c_inexact
    return pick.model_copy(
        update={
            "buy_url": build_prefilled_trade_url(league, payload),
            "pinned_match_count": total,
            "pin_verified": not inexact and total == 1 and ids == [pick.listing_id],
        }
    )


def verify_pinned_buy_links(
    picks: Sequence[CuratedValuePick],
    *,
    trade2_client: Trade2Client,
    league: str = DEFAULT_LEAGUE,
    bundle: EE2Bundle | None = None,
    max_rounds: int = 4,
) -> tuple[list[CuratedValuePick], list[str], int | None]:
    """Verify each pick's buy link.

    Returns `(picks, warnings, retry_after_seconds)`. On a Trade2 error the remaining picks
    are returned unverified; a rate limit also yields its delay so callers stop all further
    verification and keep links closed until it expires.
    """
    out: list[CuratedValuePick] = []
    for idx, pick in enumerate(picks):
        try:
            out.append(
                verify_pinned_buy_link(
                    pick,
                    trade2_client=trade2_client,
                    league=league,
                    bundle=bundle,
                    max_rounds=max_rounds,
                )
            )
        except httpx.HTTPError as exc:
            out.extend(picks[idx:])
            return (
                out,
                [
                    f"Buy-link pin verification stopped ({type(exc).__name__}); "
                    f"{len(picks) - idx} pick(s) left unverified."
                ],
                exc.retry_after if isinstance(exc, TradeRateLimited) else None,
            )
    return out, [], None


_POB_TAG_TO_DOMAIN: dict[str, ModDomain] = {
    "enchant": ModDomain.ENCHANT,
    "rune": ModDomain.RUNE,
    "implicit": ModDomain.IMPLICIT,
    "fractured": ModDomain.FRACTURED,
    "desecrated": ModDomain.DESECRATED,
    "crafted": ModDomain.CRAFTED,
    "corrupted": ModDomain.CORRUPTED,
    "skill": ModDomain.SKILL,
}
_POB_PREFIX_TAG_RE = re.compile(r"^\{([a-z_]+)\}(.+)$", re.I)
_MOD_LINE_SUFFIX_DOMAIN_RE = re.compile(
    r"^(?P<txt>.+?)\s+\((?P<dom>enchant|rune|implicit|fractured|desecrated|crafted|corrupted|skill)\)$",
    re.I,
)


_DMG_RANGE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)")


def _apply_listing_panel_fields(parsed: ParsedItem, lst: TradeListing) -> None:
    """Backfill any missing panel DPS/defence fields on `parsed` from `TradeListing`."""
    if parsed.physical_dps is None and lst.physical_dps is not None:
        parsed.physical_dps = lst.physical_dps
    if parsed.elemental_dps is None and lst.elemental_dps is not None:
        parsed.elemental_dps = lst.elemental_dps
    if parsed.total_dps is None and lst.total_dps is not None:
        parsed.total_dps = lst.total_dps
    parsed.total_dps = derive_complete_total_dps(
        parsed.physical_dps, parsed.elemental_dps, parsed.total_dps
    )
    if parsed.attacks_per_second is None and lst.attacks_per_second is not None:
        parsed.attacks_per_second = lst.attacks_per_second
    if parsed.critical_hit_chance is None and lst.critical_hit_chance is not None:
        parsed.critical_hit_chance = lst.critical_hit_chance
    if parsed.armour is None and lst.armour is not None:
        parsed.armour = lst.armour
    if parsed.evasion is None and lst.evasion is not None:
        parsed.evasion = lst.evasion
    if parsed.energy_shield is None and lst.energy_shield is not None:
        parsed.energy_shield = lst.energy_shield
    if parsed.ward is None and lst.ward is not None:
        parsed.ward = lst.ward
    if parsed.block_chance is None and lst.block_chance is not None:
        parsed.block_chance = lst.block_chance
    if parsed.spirit is None and lst.spirit is not None:
        parsed.spirit = lst.spirit


def _parsed_item_from_listing(lst: TradeListing, bundle: EE2Bundle) -> ParsedItem:
    """Reconstruct `ParsedItem` faithfully from a `TradeListing` (`pob_item_text` + `mod_lines`)."""
    txt = (lst.pob_item_text or "").strip()
    if txt and "--------" in txt:
        parsed_clip = parse_clipboard_item(txt, bundle=bundle)
        parsed_clip.corrupted |= lst.corrupted
        if lst.required_level:
            parsed_clip.requirements.level = lst.required_level
        if parsed_clip.gem_level is None and lst.gem_level is not None:
            parsed_clip.gem_level = lst.gem_level
        if parsed_clip.gem_sockets is None and lst.gem_sockets is not None:
            parsed_clip.gem_sockets = lst.gem_sockets
        _apply_listing_panel_fields(parsed_clip, lst)
        return parsed_clip

    rarity = ItemRarity.UNIQUE if lst.item_name and not txt else ItemRarity.RARE
    if lst.rarity:
        try:
            rarity = ItemRarity(lst.rarity.strip().lower())
        except ValueError:
            pass
    quality = int(lst.quality) if lst.quality is not None else 0
    rune_sockets = int(lst.rune_sockets) if lst.rune_sockets is not None else 0
    sanctified = False
    mods: list[ParsedMod] = []

    armour_v: int | None = lst.armour
    evasion_v: int | None = lst.evasion
    es_v: int | None = lst.energy_shield
    ward_v: int | None = lst.ward
    block_v: float | None = lst.block_chance
    spirit_v: int | None = lst.spirit
    aps_v: float | None = lst.attacks_per_second
    crit_v: float | None = lst.critical_hit_chance
    pdps_v: float | None = lst.physical_dps
    edps_v: float | None = lst.elemental_dps
    tdps_v: float | None = lst.total_dps
    phys_avg: float | None = None
    ele_avg: float | None = None
    chaos_avg: float | None = None

    if txt:
        lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
        implicits_idx: int | None = None
        implicits_count = 0
        for idx, line in enumerate(lines):
            low = line.lower()
            if low.startswith("rarity:"):
                raw_r = line.split(":", 1)[1].strip().lower()
                try:
                    rarity = ItemRarity(raw_r)
                except ValueError:
                    rarity = ItemRarity.UNIQUE if "unique" in raw_r else ItemRarity.RARE
            elif low.startswith("quality:"):
                m = _PLAIN_NUM_RE.search(line)
                if m:
                    quality = int(abs(float(m.group(0))))
            elif low.startswith("sockets:"):
                spec = line.split(":", 1)[1].strip()
                rune_sockets = len([tok for tok in spec.split() if tok])
            elif low.startswith("armour:") and armour_v is None:
                if m := _PLAIN_NUM_RE.search(line):
                    armour_v = int(float(m.group(0)))
            elif low.startswith(("evasion:", "evasion rating:")) and evasion_v is None:
                if m := _PLAIN_NUM_RE.search(line):
                    evasion_v = int(float(m.group(0)))
            elif low.startswith("energy shield:") and es_v is None:
                if m := _PLAIN_NUM_RE.search(line):
                    es_v = int(float(m.group(0)))
            elif low.startswith("ward:") and ward_v is None:
                if m := _PLAIN_NUM_RE.search(line):
                    ward_v = int(float(m.group(0)))
            elif low.startswith(("block chance:", "chance to block:")) and block_v is None:
                if m := _PLAIN_NUM_RE.search(line):
                    block_v = float(m.group(0))
            elif low.startswith("spirit:") and spirit_v is None:
                if m := _PLAIN_NUM_RE.search(line):
                    spirit_v = int(float(m.group(0)))
            elif low.startswith("attacks per second:") and aps_v is None:
                if m := _PLAIN_NUM_RE.search(line):
                    aps_v = float(m.group(0))
            elif low.startswith("critical hit chance:") and crit_v is None:
                if m := _PLAIN_NUM_RE.search(line):
                    crit_v = float(m.group(0))
            elif low.startswith("physical dps:") and pdps_v is None:
                if m := _PLAIN_NUM_RE.search(line):
                    pdps_v = float(m.group(0))
            elif low.startswith("elemental dps:") and edps_v is None:
                if m := _PLAIN_NUM_RE.search(line):
                    edps_v = float(m.group(0))
            elif low.startswith(("total dps:", "dps:")) and tdps_v is None:
                if m := _PLAIN_NUM_RE.search(line):
                    tdps_v = float(m.group(0))
            elif low.startswith("physical damage:"):
                ranges = _DMG_RANGE_RE.findall(line)
                if ranges:
                    phys_avg = sum((float(a) + float(b)) / 2.0 for a, b in ranges)
            elif low.startswith(
                ("elemental damage:", "fire damage:", "cold damage:", "lightning damage:")
            ):
                ranges = _DMG_RANGE_RE.findall(line)
                if ranges:
                    ele_avg = (ele_avg or 0.0) + sum((float(a) + float(b)) / 2.0 for a, b in ranges)
            elif low.startswith("chaos damage:"):
                ranges = _DMG_RANGE_RE.findall(line)
                if ranges:
                    chaos_avg = (chaos_avg or 0.0) + sum(
                        (float(a) + float(b)) / 2.0 for a, b in ranges
                    )
            elif low.startswith("implicits:"):
                implicits_idx = idx
                m = _PLAIN_NUM_RE.search(line)
                implicits_count = int(float(m.group(0))) if m else 0
                break

        has_dmg_props = bool(
            aps_v and aps_v > 0 and any(v is not None for v in (phys_avg, ele_avg, chaos_avg))
        )
        chaos_dps: float | None = None
        if has_dmg_props:
            assert aps_v is not None
            if pdps_v is None and phys_avg is not None:
                pdps_v = round(phys_avg * aps_v, 2)
            if edps_v is None and ele_avg is not None:
                edps_v = round(ele_avg * aps_v, 2)
            if chaos_avg is not None:
                chaos_dps = round(chaos_avg * aps_v, 2)
        tdps_v = derive_complete_total_dps(
            pdps_v,
            edps_v,
            tdps_v,
            chaos_dps=chaos_dps,
            has_damage_props=has_dmg_props,
        )

        if implicits_idx is not None:
            body = lines[implicits_idx + 1 :]
            for offset, raw_mod in enumerate(body):
                if raw_mod in ("Corrupted", "Sanctified", "Mirrored", "Unidentified"):
                    if raw_mod == "Sanctified":
                        sanctified = True
                    continue
                default_dom = ModDomain.IMPLICIT if offset < implicits_count else ModDomain.EXPLICIT
                clean_mod = raw_mod
                tm = _POB_PREFIX_TAG_RE.match(raw_mod)
                if tm:
                    dom = _POB_TAG_TO_DOMAIN.get(tm.group(1).lower(), default_dom)
                    clean_mod = tm.group(2).strip()
                else:
                    dom = default_dom
                if clean_mod.lower().startswith("grants skill:"):
                    dom = ModDomain.SKILL
                mods.append(
                    ParsedMod(
                        raw_text=clean_mod,
                        domain=dom,
                        values=[float(v) for v in _PLAIN_NUM_RE.findall(clean_mod)],
                        bonded=clean_mod.lower().startswith("bonded:"),
                    )
                )
    else:
        tdps_v = derive_complete_total_dps(pdps_v, edps_v, tdps_v)

    if mods and lst.mod_lines:
        # PoB2 text omits `{corrupted}` tags to stay compatible with Item.lua; restore
        # `ModDomain.CORRUPTED` from `lst.mod_lines` so listing-only curation matches raw fetch.
        corrupted_counts: Counter[str] = Counter()
        for raw_line in lst.mod_lines:
            sm = _MOD_LINE_SUFFIX_DOMAIN_RE.match(raw_line.strip())
            if sm and sm.group("dom").lower() == "corrupted":
                corrupted_counts[sm.group("txt").strip()] += 1
        if corrupted_counts:
            for mod in mods:
                if mod.domain == ModDomain.EXPLICIT and corrupted_counts.get(mod.raw_text, 0) > 0:
                    mod.domain = ModDomain.CORRUPTED
                    corrupted_counts[mod.raw_text] -= 1

    if not mods and lst.mod_lines:
        for raw_line in lst.mod_lines:
            sm = _MOD_LINE_SUFFIX_DOMAIN_RE.match(raw_line.strip())
            if sm:
                clean_mod = sm.group("txt").strip()
                dom = _POB_TAG_TO_DOMAIN.get(sm.group("dom").lower(), ModDomain.EXPLICIT)
            else:
                clean_mod = raw_line.strip()
                dom = ModDomain.EXPLICIT
            if clean_mod:
                mods.append(
                    ParsedMod(
                        raw_text=clean_mod,
                        domain=dom,
                        values=[float(v) for v in _PLAIN_NUM_RE.findall(clean_mod)],
                        bonded=clean_mod.lower().startswith("bonded:"),
                    )
                )

    resolved_gem_sockets: int | None = None
    if lst.gem_level is not None:
        rarity = ItemRarity.GEM
    if rarity == ItemRarity.GEM:
        if lst.gem_sockets is not None:
            resolved_gem_sockets = int(lst.gem_sockets)
        elif rune_sockets > 0:
            resolved_gem_sockets = rune_sockets

    return ParsedItem(
        rarity=rarity,
        name=lst.item_name,
        base_type=lst.base_type,
        item_level=lst.item_level,
        identified=True,
        quality=quality,
        spirit=spirit_v,
        armour=armour_v,
        evasion=evasion_v,
        energy_shield=es_v,
        ward=ward_v,
        block_chance=block_v,
        physical_dps=pdps_v,
        elemental_dps=edps_v,
        total_dps=tdps_v,
        attacks_per_second=aps_v,
        critical_hit_chance=crit_v,
        rune_sockets=rune_sockets if rarity != ItemRarity.GEM else 0,
        gem_level=lst.gem_level if rarity == ItemRarity.GEM else None,
        gem_sockets=resolved_gem_sockets,
        requirements=ItemRequirements(level=lst.required_level or 0),
        corrupted=lst.corrupted,
        sanctified=sanctified,
        fractured=any(m.domain == ModDomain.FRACTURED for m in mods),
        mods=mods,
    )


def _twin_signature(listing: TradeListing, parsed: ParsedItem) -> tuple[Any, ...]:
    source_lines = (
        [f"{m.domain.value}:{m.raw_text}" for m in parsed.mods]
        if parsed.mods
        else list(listing.mod_lines)
    )
    norm_mods = tuple(
        sorted(
            re.sub(
                r"[+-]?\d+(?:\.\d+)?",
                lambda m: str(int(round(float(m.group(0)) / 2.0) * 2)),
                line.lower().strip(),
            )
            for line in source_lines
        )
    )
    return (
        (listing.item_name or "").lower(),
        listing.base_type.lower(),
        listing.corrupted,
        parsed.rune_sockets,
        parsed.quality // 5,
        parsed.gem_level,
        parsed.gem_sockets,
        norm_mods,
    )


def _evaluate_pob_deltas(
    records: list[_CandidateRecord],
    *,
    build_xml: str | None,
    build_service: BuildService | None,
    build_slot: str | None,
    equip_slot: str | None,
    pob_objective: str,
    pob_eval_fn: Callable[[Sequence[dict[str, Any]]], Mapping[str, Mapping[str, Any]]] | None,
) -> bool:
    """Populate `pob_gain_pct`, `pob_delta`, `ehp_gain_pct`, `gain_per_ex` when a build is given."""
    if pob_eval_fn is None and not build_xml and build_service is None:
        return False

    resolved_equip_slot = _normalize_pob_equip_slot(equip_slot) or equip_slot
    needs_jewel_socket = bool(
        (resolved_equip_slot and resolved_equip_slot.strip().lower() in ("jewel", "jewels"))
        or (
            not resolved_equip_slot
            and records
            and _resolve_known_trade_category(records[0].parsed.item_class) == "jewel"
        )
    )
    if needs_jewel_socket:
        resolved_equip_slot = None

    items_payload: list[dict[str, Any]] = []
    for rec in records:
        txt = rec.listing.pob_item_text
        if not txt:
            continue
        entry: dict[str, Any] = {"id": rec.listing.listing_id, "itemText": txt}
        if resolved_equip_slot:
            entry["targetSlot"] = resolved_equip_slot
        items_payload.append(entry)
    if not items_payload:
        return False

    def _bind_jewel_slot_if_needed(svc: BuildService, slot_name: str) -> None:
        if not needs_jewel_socket:
            return
        from poe2brain.trade.build_search import _find_allocated_jewel_slot

        try:
            summary = svc.inspect_build(slot=slot_name)
        except (OSError, RuntimeError, ValueError):
            return
        j_slot = _find_allocated_jewel_slot(summary)
        if j_slot:
            for item_entry in items_payload:
                item_entry["targetSlot"] = j_slot

    results_by_id: dict[str, Mapping[str, Any]] = {}
    if pob_eval_fn is not None:
        results_by_id = dict(pob_eval_fn(items_payload))
    else:
        if build_service is None:
            from poe2brain.pob.service import get_default_build_service

            build_service = get_default_build_service()
        slots = (
            build_service.ephemeral_slot("value_picks_eval")
            if build_xml
            else nullcontext(build_slot or "main")
        )
        with slots as slot_to_use:
            if build_xml:
                build_service.load_build(build_xml, slot=slot_to_use)
            _bind_jewel_slot_if_needed(build_service, slot_to_use)
            raw_batch = build_service.bridge.call(
                "diff_items_batch", {"slot": slot_to_use, "items": items_payload}
            )
            for row in raw_batch.get("results") or []:
                if isinstance(row, Mapping) and row.get("ok") and row.get("id"):
                    results_by_id[str(row["id"])] = row
    if not results_by_id:
        return False

    obj_norm = pob_objective.strip().lower()
    any_scored = False
    for rec in records:
        row = results_by_id.get(rec.listing.listing_id)
        if not row:
            continue
        pct_map = row.get("pctChange") if isinstance(row.get("pctChange"), Mapping) else {}
        delta_map = row.get("delta") if isinstance(row.get("delta"), Mapping) else {}
        before_map = row.get("before") if isinstance(row.get("before"), Mapping) else {}
        after_map = row.get("after") if isinstance(row.get("after"), Mapping) else {}
        warns = [str(w) for w in (row.get("warnings") or ())]

        dps_pct = _pick_first_float(pct_map, ("EffectiveDPS", "FullDPS", "TotalDPS"))
        dps_delta = _pick_first_float(delta_map, ("EffectiveDPS", "FullDPS", "TotalDPS"))
        ehp_pct = _pick_first_float(pct_map, ("TotalEHP",))
        ehp_delta = _pick_first_float(delta_map, ("TotalEHP",))

        if dps_pct is None and dps_delta is not None:
            base_dps = _pick_first_float(before_map, ("EffectiveDPS", "FullDPS", "TotalDPS"))
            if base_dps and base_dps > 0:
                dps_pct = (dps_delta / base_dps) * 100.0
        if ehp_pct is None and ehp_delta is not None:
            base_ehp = _pick_first_float(before_map, ("TotalEHP",))
            if base_ehp and base_ehp > 0:
                ehp_pct = (ehp_delta / base_ehp) * 100.0

        if obj_norm in ("totalehp", "ehp", "defence", "defense"):
            gain_pct = ehp_pct
            gain_delta = ehp_delta
        elif obj_norm == "balanced":
            if dps_pct is not None or ehp_pct is not None:
                gain_pct = (dps_pct or 0.0) + 0.6 * (ehp_pct or 0.0)
            else:
                gain_pct = None
            gain_delta = dps_delta if dps_delta is not None else ehp_delta
        else:
            gain_pct = dps_pct
            gain_delta = dps_delta

        is_brick = bool(row.get("is_brick") or row.get("mainSkillLost")) or any(
            w.startswith(("Unmet ", "Insufficient Spirit")) for w in warns
        )
        if not is_brick and before_map and after_map:
            for elem in ("Fire", "Cold", "Lightning"):
                b_res = before_map.get(f"{elem}Resist")
                a_res = after_map.get(f"{elem}Resist")
                if (
                    isinstance(b_res, (int, float))
                    and isinstance(a_res, (int, float))
                    and b_res >= 75
                    and a_res < 75
                ):
                    is_brick = True

        rec.is_pob_brick = is_brick
        rec.top_off_applied = [str(s) for s in (row.get("top_off_applied") or ()) if s]
        rec.top_off_cost_ex = _pick_first_float(row, ("top_off_cost_exalted",)) or None
        # PoB's total includes the ask, but excludes any conversion or self-quality plan.
        total = _pick_first_float(row, ("effective_total_cost_exalted",))
        # A previously evaluated total may include a stale currency conversion.
        extra = max(rec.top_off_cost_ex or 0, (total or 0) - rec.listing.price_exalted)
        if extra > 0:
            rec.effective_cost_ex = round(_effective_cost_ex(rec) + extra, 4)

        eff_cost = _effective_cost_ex(rec)
        if gain_pct is not None:
            rec.pob_gain_pct = round(float(gain_pct), 2)
            rec.gain_per_ex = round(float(gain_pct) / eff_cost, 4)
            any_scored = True
        if gain_delta is not None:
            rec.pob_delta = round(float(gain_delta), 2)
        if ehp_pct is not None:
            rec.ehp_gain_pct = round(float(ehp_pct), 2)

    return any_scored


def _pick_first_float(mapping: Mapping[str, Any], keys: Sequence[str]) -> float | None:
    for k in keys:
        v = mapping.get(k)
        if isinstance(v, (int, float)) and math.isfinite(float(v)):
            return float(v)
    return None


def _ordinal(val: float) -> str:
    n = int(round(val))
    if 11 <= (n % 100) <= 13:
        return f"{n}th"
    suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _format_why_best_value(
    rec: _CandidateRecord,
    *,
    role: CuratedPickRole,
    scoring_basis: str,
) -> str:
    role_prefix = {
        "best_overall_value": "Best value",
        "best_budget_pick": "Best budget pick",
        "highest_roll_for_price": "Highest roll for price",
        "top_value_pick": "Strong value",
    }[role]

    price_str = f"{rec.listing.price_exalted:g} Ex"
    if rec.listing.price_currency != "exalted":
        price_str = f"{rec.listing.price_amount:g} {rec.listing.price_currency} ({price_str})"
    if rec.top_off_applied and rec.effective_cost_ex is not None:
        price_str = (
            f"{rec.effective_cost_ex:g} Ex all-in ({price_str} ask + "
            f"{', '.join(rec.top_off_applied)})"
        )
    elif rec.effective_cost_ex is not None:
        price_str = f"{rec.effective_cost_ex:g} Ex all-in ({price_str} ask)"

    parts: list[str] = []
    if rec.pob_gain_pct is not None and rec.gain_per_ex is not None:
        ehp_bit = (
            f", EHP {rec.ehp_gain_pct:+.1f}%"
            if rec.ehp_gain_pct is not None and abs(rec.ehp_gain_pct) >= 0.1
            else ""
        )
        parts.append(f"PoB2 {rec.pob_gain_pct:+.1f}% ({rec.gain_per_ex:+.2f}%/Ex{ehp_bit})")
    if scoring_basis == "unique_roll_range":
        parts.append(f"{_ordinal(rec.roll_percentile)}-pct unique rolls")
    elif rec.raw_weighted_sum is not None:
        parts.append(f"weighted sum {rec.raw_weighted_sum:g} ({_ordinal(rec.roll_percentile)}-pct)")
    else:
        parts.append(f"stat score {rec.stat_score:.0f}/100 ({_ordinal(rec.roll_percentile)}-pct)")

    standout = "; ".join(rec.standout_stats[:3])
    if standout:
        parts.append(f"[{standout}]")

    med_clause = ""
    if (
        rec.comparable_median_ex is not None
        and rec.discount_vs_median_pct is not None
        and abs(rec.discount_vs_median_pct) >= 1.0
    ):
        if rec.discount_vs_median_pct > 0:
            med_clause = (
                f" — {rec.discount_vs_median_pct:.0f}% below "
                f"{rec.comparable_median_ex:g} Ex comparable median"
            )
        else:
            med_clause = (
                f" — {abs(rec.discount_vs_median_pct):.0f}% above "
                f"{rec.comparable_median_ex:g} Ex comparable median for top-end roll"
            )
    return f"{role_prefix}: {', '.join(parts)} at {price_str}{med_clause}."


_GemKey = tuple[str, int, int]


def _gem_key(item: ParsedItem) -> _GemKey | None:
    if item.gem_level is None or item.gem_sockets is None:
        return None
    return item.base_type, item.gem_level, item.gem_sockets


def _compare_gems(
    pairs: Sequence[tuple[TradeListing, ParsedItem, Mapping[str, Any] | None]],
    clean_prices: Mapping[_GemKey, float],
    clean_price: float | None,
    gcp: float | None,
    allow_degraded: bool,
    league: str,
    status: str,
    reject_baseline: Callable[[ParsedItem], str | None],
) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    """Only compare like-for-like gems. A missing quote cannot certify a bargain."""
    clean = dict(clean_prices)
    corrupted: dict[_GemKey, float] = {}
    degraded: dict[str, _GemKey] = {}
    targets: set[_GemKey] = set()
    clean_rejections: dict[_GemKey, str] = {}
    reasons: dict[str, str] = {}
    comparisons: dict[str, dict[str, Any]] = {}
    for listing, item, _ in pairs:
        if item.rarity != ItemRarity.GEM:
            continue
        key = _gem_key(item)
        if item.corrupted:
            natural = natural_gem_level(
                item.requirements.level or listing.required_level, item.base_type
            )
            if natural and item.gem_level is not None and item.gem_level < natural:
                if not allow_degraded:
                    reasons[listing.listing_id] = "degraded_gem"
                    if key and item.quality >= 20:
                        degraded[listing.listing_id] = (key[0], natural, key[2])
                continue
            if item.quality < 20:
                continue
            if key is None or natural is None:
                reasons[listing.listing_id] = "unverified_gem_level_or_sockets"
                continue
            targets.add(key)
            if reason := reject_baseline(item):
                reasons[listing.listing_id] = reason
            else:
                corrupted[key] = min(listing.price_exalted, corrupted.get(key, math.inf))
        elif item.quality == 0 and key:
            clean[key] = min(listing.price_exalted, clean.get(key, math.inf))
    by_key = {}
    targets.update(degraded.values())
    for key in targets:
        base = clean.get(key, clean_price)
        if not base or not 0 < base < math.inf or not gcp or not 0 < gcp < math.inf:
            continue
        total = round(base + 4 * gcp, 4)
        # A separate price quote has no listing in the candidate set. Compare
        # its finished 20Q gem on the same level and socket count either way.
        projected = ParsedItem(
            base_type=key[0],
            rarity=ItemRarity.GEM,
            gem_level=key[1],
            gem_sockets=key[2],
            quality=20,
        )
        if reason := reject_baseline(projected):
            clean_rejections[key] = reason
            if key not in corrupted:
                continue
        buy_clean = key not in clean_rejections and total <= corrupted.get(key, math.inf)
        by_key[key] = {
            "gem": key[0],
            "gem_level": key[1],
            "sockets": key[2],
            "clean_base_ex": base,
            "gcp_price_ex": gcp,
            "gcp_count": 4,
            "clean_plus_4gcp_ex": total,
            "clean_projected_quality": projected.quality,
            "clean_baseline_rejection": clean_rejections.get(key),
            "corrupted_ex": corrupted.get(key),
            "verdict": "buy_clean_plus_4gcp" if buy_clean else "buy_corrupted_non_degraded",
        }
        if buy_clean:
            from poe2brain.trade.link_builder import build_trade_link

            by_key[key]["clean_url"] = build_trade_link(
                category="gem.activegem",
                base_type=key[0],
                gem_level=key[1],
                gem_sockets=key[2],
                max_quality=0,
                corrupted=False,
                status=status,
                league=league,
                live=False,
            ).prefilled_url
    for listing, item, _ in pairs:
        lid = listing.listing_id
        key = degraded.get(lid) or _gem_key(item)
        if key not in targets or (item.quality < 20 if item.corrupted else item.quality != 0):
            continue
        if not item.corrupted and key in clean_rejections:
            reasons[lid] = clean_rejections[key]
        if key not in by_key:
            if item.corrupted:
                reasons.setdefault(lid, "unverified_self_quality")
            continue
        detail = by_key[key]
        comparisons[lid] = detail
        if (
            item.corrupted
            and key not in clean_rejections
            and listing.price_exalted >= detail["clean_plus_4gcp_ex"]
        ):
            reasons.setdefault(lid, "self_quality_cheaper")
        elif not item.corrupted and (
            "clean_url" not in detail or listing.price_exalted > detail["clean_base_ex"]
        ):
            reasons.setdefault(lid, "more_expensive_gem")
    return reasons, comparisons


def curate_value_picks(
    *,
    raw_entries: Sequence[Mapping[str, Any]] | None = None,
    listings: Sequence[TradeListing] | None = None,
    league: str = DEFAULT_LEAGUE,
    stat_weights: Mapping[str, float] | Sequence[Any] | SlotStatWeights | None = None,
    unique_name: str | None = None,
    category: str | None = None,
    slot: str | None = None,
    target_label: str | None = None,
    securable_only: bool = True,
    status: str | None = None,
    max_price_exalted: float | None = None,
    min_price_exalted: float | None = None,
    min_quality: int | None = None,
    max_quality: int | None = None,
    corrupted: bool | Literal["yes", "no", "any"] | None = None,
    max_level: int | None = None,
    top_k: int = 3,
    currency_rates: Mapping[str, float] | None = None,
    divine_exalted: float | None = None,
    fallback_search_url: str | None = None,
    total_market_matches: int | None = None,
    inexact: bool = False,
    base_query: Mapping[str, Any] | None = None,
    build_xml: str | None = None,
    build_service: BuildService | None = None,
    build_slot: str | None = None,
    equip_slot: str | None = None,
    pob_objective: str | None = None,
    pob_eval_fn: Callable[[Sequence[dict[str, Any]]], Mapping[str, Mapping[str, Any]]]
    | None = None,
    build_profile: BuildSemanticProfile | None = None,
    build_archetype: Mapping[str, Any] | None = None,
    equipped_item: ParsedItem | Mapping[str, Any] | str | None = None,
    allow_degraded_gems: bool = False,
    clean_gem_price_ex: float | None = None,
    gcp_price_ex: float | None = None,
    clean_gem_prices: Mapping[_GemKey, float] | None = None,
    exclude_listing_ids: set[str] | None = None,
    dual_pass: bool = False,
    passes_executed: int = 1,
    allow_live_rate_lookup: bool = False,
    currency_rate_source: str | None = None,
    fallback_currency_slugs: frozenset[str] | None = None,
    trade2_client: Trade2Client | None = None,
    bundle: EE2Bundle | None = None,
    exclude_mods: Sequence[Any] | str | None = None,
    exclude_stats: list[Any] | str | None = None,
    exclude_bases: Sequence[str] | str | None = None,
    require_any_stat: Sequence[str] | str | None = None,
    zero_dead_mods: bool = False,
    verify_pins: bool = False,
    include_cart_candidates: bool = False,
    eligible_listings_out: list[TradeListing] | None = None,
) -> CuratedValuePicksReport:
    """Normalize, score, deduplicate, and curate Top-K stat-per-price value picks.

    `max_price_exalted` is enforced on the live-rate Exalted equivalent (a 2 Chaos listing at
    6.35 Ex/Chaos fails a 10 Ex cap). `exclude_mods`/`exclude_bases`/`require_any_stat` are
    whole-word terms (`#` matches any number); `zero_dead_mods` drops rare jewels carrying
    off-archetype lines; `verify_pins` tightens buy links until Trade2 proves a single match.
    `include_cart_candidates` also returns PoB2-incompatible-alone picks (e.g. a ring that
    uncaps Fire Resistance by itself) as `cart_candidates` for joint-cart solving only.
    """
    if top_k < 1:
        raise ValueError("top_k must be at least 1.")
    validate_trade_budget(max_price_exalted)
    equipped_item = _validate_curation_inputs(build_archetype, equipped_item)

    resolved_status = (
        status.strip().lower()
        if status is not None
        else ("securable" if securable_only else "available")
    )
    if resolved_status not in VALID_STATUS_OPTIONS:
        raise ValueError(
            f"Invalid status {status!r}; expected one of {sorted(VALID_STATUS_OPTIONS)}"
        )
    if resolved_status == "onlineleague" and trade2_client is None:
        raise ValueError(
            "Cannot verify status='onlineleague' on offline/supplied listings; "
            "use 'securable', 'online', 'available', or 'any'."
        )
    securable_only = resolved_status == "securable"
    require_online = resolved_status == "online"

    bundle = bundle or get_default_bundle()
    norm_league = normalize_league_name(league)
    rates_map, div_rate, resolved_rate_source, resolved_fallback_slugs = (
        _resolve_currency_rates_with_provenance(
            norm_league,
            currency_rates=currency_rates,
            divine_exalted=divine_exalted,
            trade2_client=trade2_client,
            allow_live=(
                trade2_client is not None and currency_rates is None and divine_exalted is None
            ),
        )
    )
    eff_rate_source = currency_rate_source or resolved_rate_source
    eff_fallback_slugs = (
        fallback_currency_slugs if fallback_currency_slugs is not None else resolved_fallback_slugs
    )
    currency_rate_warning = (
        _format_fallback_currency_warning(norm_league, rates_map)
        if eff_rate_source == "fallback"
        else None
    )

    corrupt_filter: bool | None
    if corrupted in (None, "any"):
        corrupt_filter = None
    elif corrupted in (True, "yes", "true"):
        corrupt_filter = True
    elif corrupted in (False, "no", "false"):
        corrupt_filter = False
    else:
        raise ValueError(f"Unsupported corrupted filter {corrupted!r}")

    raw_by_id: dict[str, Mapping[str, Any]] = {}
    if raw_entries:
        for entry in raw_entries:
            if not isinstance(entry, Mapping):
                continue
            item_obj = entry.get("item") if isinstance(entry.get("item"), Mapping) else {}
            lid = str(entry.get("id") or item_obj.get("id") or "")
            if lid:
                raw_by_id[lid] = entry

    inner_elig_query: Mapping[str, Any] | None = None
    if isinstance(base_query, Mapping):
        cand_inner = (
            base_query.get("query") if isinstance(base_query.get("query"), Mapping) else base_query
        )
        inner_elig_query = with_trade_status(cand_inner, status_option=resolved_status)
    weight_group_bounds = _extract_weight_group_bounds(base_query)
    exclude_mods, exclude_stats = _split_exclusions(exclude_mods, exclude_stats)
    accept_mods = _mod_filter(exclude_mods, require_any_stat)
    listing_rejection = _listing_exclusions(max_level, exclude_bases, accept_mods)
    over_cap_examples: list[str] = []

    query = (base_query or {}).get("query", base_query or {})
    quality = query.get("filters", {}).get("type_filters", {}).get("filters", {}).get("quality", {})
    if min_quality is None:
        min_quality = quality.get("min")
    if max_quality is None:
        max_quality = quality.get("max")
    excluded = _stat_exclusions(query)
    if exclude_stats:
        from poe2brain.trade.link_builder import build_trade_link

        link = build_trade_link(
            category=category, slot=slot, exclude_stats=exclude_stats, live=False
        )
        for tid, bounds in _stat_exclusions(link.trade2_query["query"]).items():
            excluded.setdefault(tid, []).extend(bounds)
    rejected: Counter[str] = Counter()
    unverified: list[str] = []
    fetched_count = len(listings if listings is not None else raw_entries or ())
    eligible_pairs: list[tuple[TradeListing, ParsedItem, Mapping[str, Any] | None]] = []
    clean_prices = dict(clean_gem_prices or {})

    def collect(lst: TradeListing | None, raw: Mapping[str, Any] | None) -> None:
        if lst is None or lst.price_exalted <= 0 or lst.price_amount <= 0:
            rejected["unpriced"] += 1
            return
        if exclude_listing_ids and lst.listing_id in exclude_listing_ids:
            rejected["excluded_listing"] += 1
            return
        if securable_only and not lst.is_instant_buyout:
            rejected["non_securable"] += 1
            return
        if require_online and not lst.online:
            rejected["offline"] += 1
            return
        # Carry the same converted ask through quotes, socket plans, PoB and ranking.
        ask = _strict_cap_price_ex(lst, rates_map, eff_fallback_slugs)
        if max_price_exalted is not None and ask > max_price_exalted:
            if lst.price_currency.strip().lower() != "exalted":
                over_cap_examples.append(f"{lst.price_amount:g} {lst.price_currency} = {ask:g} Ex")
            rejected["price_bounds"] += 1
            return
        if min_price_exalted is not None and ask < min_price_exalted:
            rejected["price_bounds"] += 1
            return
        if ask != lst.price_exalted:
            lst = lst.model_copy(update={"price_exalted": ask})
        if lst.gem_level and not lst.corrupted and not lst.quality and lst.gem_sockets is not None:
            key = (lst.base_type, lst.gem_level, lst.gem_sockets)
            clean_prices[key] = min(lst.price_exalted, clean_prices.get(key, math.inf))
        if corrupt_filter is not None and lst.corrupted != corrupt_filter:
            rejected["corruption_filter"] += 1
            return
        if inner_elig_query is not None and not eligible(lst, inner_elig_query):
            rejected["query_bounds"] += 1
            return
        parsed = (
            parse_fetch_item(raw) if raw is not None else _parsed_item_from_listing(lst, bundle)
        )
        if parsed.rarity == ItemRarity.GEM and not parsed.requirements.level:
            parsed.requirements.level = lst.required_level or int((raw or {}).get("req_lvl") or 0)
        if reason := listing_rejection(lst, parsed):
            rejected[reason] += 1
            return
        if _has_excluded_stat(parsed, excluded, bundle):
            rejected["excluded_stat"] += 1
            return
        if inner_elig_query is not None and not _matches_extra_query_bounds(
            lst, parsed, inner_elig_query
        ):
            rejected["query_bounds"] += 1
            return
        if raw is not None and not lst.pob_item_text:
            lst = lst.model_copy(
                update={"pob_item_text": format_parsed_item_for_pob2(parsed, item_obj=raw)}
            )
        eligible_pairs.append((lst, parsed, raw))

    if listings is not None:
        for lst in listings:
            entry = raw_by_id.get(lst.listing_id, {})
            collect(lst, entry["item"] if isinstance(entry.get("item"), Mapping) else None)
    elif raw_entries is not None:
        with ExitStack() as stack:
            client = trade2_client or stack.enter_context(Trade2Client())
            for entry in raw_entries:
                if not isinstance(entry, Mapping):
                    rejected["invalid_entry"] += 1
                    continue
                listing = client.parse_listing(
                    entry,
                    league=norm_league,
                    currency_rates=rates_map,
                    allow_economy_lookup=allow_live_rate_lookup and trade2_client is not None,
                )
                collect(listing, entry["item"] if isinstance(entry.get("item"), Mapping) else None)

    inferred_unique = unique_name
    if not inferred_unique and eligible_pairs:
        uniq_names = {
            p.name for _, p, _ in eligible_pairs if p.rarity == ItemRarity.UNIQUE and p.name
        }
        if len(uniq_names) == 1:
            inferred_unique = next(iter(uniq_names))

    unique_cat: str | None = None
    unique_specs: list[_UniqueRollSpec] = []
    if inferred_unique:
        unique_cat, unique_specs = _load_unique_roll_specs(inferred_unique)

    trade_cat = (
        _resolve_known_trade_category(category)
        or _resolve_known_trade_category(slot)
        or unique_cat
        or (resolve_trade_category(eligible_pairs[0][1], bundle) if eligible_pairs else None)
    )
    resolved_label = (
        target_label
        or inferred_unique
        or slot
        or category
        or (eligible_pairs[0][0].base_type if eligible_pairs else "Trade2 Picks")
    )

    id_weights, prop_weights, weight_labels = _resolve_stat_weights_map(
        stat_weights,
        category=trade_cat,
        base_query=base_query,
        bundle=bundle,
    )
    has_explicit_weights = bool(id_weights or prop_weights)
    from poe2brain.trade.ranking import default_slot_stat_weights

    is_auto_default_jewel_weights = (
        trade_cat == "jewel"
        and stat_weights is None
        and build_archetype is None
        and not prop_weights
        and bool(id_weights)
        and id_weights == default_slot_stat_weights("jewel")
    )

    warnings: list[str] = []
    if currency_rate_warning is not None:
        warnings.append(currency_rate_warning)
    if over_cap_examples:
        warnings.append(
            f"Rejected {len(over_cap_examples)} listing(s) above the {max_price_exalted:g} Ex cap "
            f"after live currency conversion (e.g. {over_cap_examples[0]})."
        )

    from poe2brain.trade.link_builder import calibrate_filter_band

    resolved_target_slot = (
        _normalize_pob_equip_slot(equip_slot)
        or equip_slot
        or _normalize_pob_equip_slot(slot)
        or slot
    )

    variants = {}
    if build_xml:
        try:
            build_xml, _ = resolve_build_input(build_xml)
        except OSError:
            if pob_eval_fn is None:
                raise
            build_xml = None
    if build_xml and build_xml.startswith("<"):
        build_profile, variants = combat_variants(
            build_xml, build_profile, target_slot=resolved_target_slot
        )
    profile = build_archetype or {}
    transform, quote = _weapon_conversion(profile)
    snapshot = None
    if "snapshot" in eff_rate_source or (quote is not None and "price_ex" not in quote):
        snapshot = load_offline_price_snapshot(norm_league, get_cache_dir())
    if quote is not None and "price_ex" not in quote and transform:
        augment, _ = transform
        if snapshot and augment in snapshot.prices_ex:
            quote = {
                **quote,
                "price_ex": snapshot.prices_ex[augment],
                "price_source": snapshot.source,
            }
        elif allow_live_rate_lookup and trade2_client:
            with economy_price_fn(norm_league) as price_fn:
                quote = {**quote, "price_ex": price_fn(augment), "price_source": "live_economy"}
    baseline = None
    if equipped_item is not None:
        baseline, measure = _equipped_metric(
            equipped_item, profile, id_weights, prop_weights, bundle, build_profile
        )

    def reject_baseline(item: ParsedItem) -> str | None:
        # The clean quote is a 0Q input. Apply the requested bounds to the finished gem.
        if (min_quality is not None and item.quality < min_quality) or (
            max_quality is not None and item.quality > max_quality
        ):
            return "quality_bounds"
        if equipped_item is None:
            return None
        metric = measure(item)
        if baseline is None or metric is None:
            return "unverified_baseline"
        return "no_equipped_improvement" if metric <= baseline else None

    gcp = (
        gcp_price_ex
        if gcp_price_ex is not None
        else (rates_map.get("gcp") if "gcp" not in eff_fallback_slugs else None)
    )
    gem_reasons, gem_comparisons = _compare_gems(
        eligible_pairs,
        clean_prices,
        clean_gem_price_ex,
        gcp,
        allow_degraded_gems,
        norm_league,
        resolved_status,
        reject_baseline,
    )
    native_items: dict[str, ParsedItem] = {}
    socket_plans: dict[str, dict[str, Any]] = {}
    adjusted_costs: dict[str, float] = {}
    checked = []
    for listing, item, raw in eligible_pairs:
        lid = listing.listing_id
        reason = gem_reasons.get(lid) or _equipment_rejection(
            item, trade_cat, profile, build_profile, raw
        )
        cost = listing.price_exalted
        if (
            reason == "off_element_damage"
            and quote is not None
            and transform
            and (trade_cat or "").startswith("weapon.")
        ):
            converted = _transform_weapon(transform, item, raw, quote, listing)
            if converted is None:
                reason = "conversion_unavailable"
            else:
                native_items[lid] = item
                item, plan, item_text = converted
                socket_plans[lid] = plan
                cost = plan["total_ex"]
                reason = _equipment_rejection(item, trade_cat, profile, build_profile, raw)
                if not reason and (
                    _has_excluded_stat(item, excluded, bundle)
                    or (accept_mods and not accept_mods([m.raw_text for m in item.mods]))
                ):
                    reason = "excluded_converted_mod"
                listing = listing.model_copy(update={"pob_item_text": item_text})
        if not reason and lid in gem_comparisons and not item.corrupted:
            native_items[lid] = item
            detail = gem_comparisons[lid]
            cost = detail["clean_plus_4gcp_ex"]
            item = item.model_copy(update={"quality": detail["clean_projected_quality"]})
            listing = listing.model_copy(update={"pob_item_text": parsed_item_to_pob2_text(item)})
        if not reason and not _matches_weight_bounds(
            item, None if lid in native_items else raw, weight_group_bounds, bundle
        ):
            reason = "weight_bounds"
        if not reason and max_price_exalted is not None and cost > max_price_exalted:
            reason = "all_in_over_budget"
        if not reason:
            reason = reject_baseline(item)
        if reason:
            rejected[reason] += 1
            if reason.startswith("unverified") and reason not in unverified:
                unverified.append(reason)
            continue
        if cost != listing.price_exalted:
            adjusted_costs[lid] = cost
        checked.append((listing, item, raw))
    eligible_pairs = checked
    band = calibrate_filter_band(
        total_market_matches,
        inexact=inexact,
        prices_ex=[lst.price_exalted for lst, _, _ in checked],
    )
    if band["action"] == "tighten":
        unverified.append("tightened_listing_count")
    fallback_search_url = _curated_fallback(
        fallback_search_url,
        base_query,
        league=norm_league,
        status=resolved_status,
        band=band,
        rates=rates_map,
    )
    if total_market_matches is None or inexact:
        unverified.append("market_count")
    receipt = {
        "applied_exclusions": {
            "exclude_mods": exclude_mods,
            "exclude_bases": exclude_bases,
            "exclude_stats": excluded,
            "require_any_stat": require_any_stat,
            "build_archetype": profile,
            "zero_dead_mods": zero_dead_mods,
            "allow_degraded_gems": allow_degraded_gems,
            "equipped_metric": baseline,
            "max_level": max_level,
            "max_price_ex": max_price_exalted,
            "min_quality": min_quality,
            "max_quality": max_quality,
            "status": resolved_status,
            "corrupted": corrupt_filter,
        },
        "rejected_by_reason": rejected,
        "currency_basis": {
            "currency": "exalted",
            "source": eff_rate_source,
            "divine_ex": div_rate,
            "gcp_ex": gcp,
        },
        "snapshot_basis": {
            "league": norm_league,
            "fetched": fetched_count,
            "market_matches": total_market_matches,
            "inexact": inexact,
            "prices_as_of": snapshot.as_of if snapshot else None,
            "source": snapshot.source if snapshot else eff_rate_source,
        },
        "gem_comparisons": list(
            {(v["gem"], v["gem_level"], v["sockets"]): v for v in gem_comparisons.values()}.values()
        ),
        "unverified_steps": unverified,
    }

    if build_profile:
        receipt["build_profile"] = build_profile.model_dump(mode="json")
    dead_by_id: dict[str, list[str]] = {}
    if trade_cat == "jewel":
        dead_weights = id_weights if not is_auto_default_jewel_weights else {}
        kept_pairs: list[tuple[TradeListing, ParsedItem, Mapping[str, Any] | None]] = []
        for pair in eligible_pairs:
            if pair[1].rarity != ItemRarity.UNIQUE:
                # Positively weighted matched mods count as live, exactly as in weighted scoring.
                weighted_ids: set[int] = set()
                if dead_weights:
                    _evaluate_weighted_item(
                        pair[1],
                        id_weights,
                        prop_weights,
                        bundle,
                        matched_mod_ids_out=weighted_ids,
                    )
                dead = _rare_jewel_dead_mods(
                    pair[1], build_archetype, dead_weights, weight_labels, weighted_ids
                )
                if dead and zero_dead_mods:
                    continue
                dead_by_id[pair[0].listing_id] = dead
            kept_pairs.append(pair)
        if len(kept_pairs) < len(eligible_pairs):
            warnings.append(
                f"Excluded {len(eligible_pairs) - len(kept_pairs)} rare jewel(s) carrying "
                "dead/off-archetype mods (zero_dead_mods)."
            )
            rejected["dead_jewel_mod"] += len(eligible_pairs) - len(kept_pairs)
            eligible_pairs = kept_pairs

    skipped_non_securable = rejected["non_securable"]
    skipped_unpriced = sum(rejected.values()) - skipped_non_securable - rejected["excluded_listing"]
    if not eligible_pairs:
        for comparison in receipt["gem_comparisons"]:
            if not fallback_search_url and "clean_url" in comparison:
                fallback_search_url = comparison["clean_url"]
                break
        if fetched_count > 0 and skipped_non_securable > 0:
            warnings.append(
                f"Skipped {skipped_non_securable} whisper-only listing(s); "
                "pass securable_only=False to include non-instant-buyout asks."
            )
        elif fetched_count > 0:
            warnings.append("No fetched listings passed price/eligibility filters.")
        return CuratedValuePicksReport(
            target_label=resolved_label,
            slot=slot or equip_slot,
            category=trade_cat,
            unique_name=inferred_unique,
            top_k=top_k,
            fallback_search_url=fallback_search_url,
            market_summary=CuratedMarketSummary(
                league=norm_league,
                total_market_matches=total_market_matches,
                fetched_count=fetched_count,
                verification_receipt=receipt,
                filter_band=band,
                eligible_count=0,
                deduplicated_count=0,
                skipped_unpriced_or_ineligible=skipped_unpriced,
                skipped_non_securable=skipped_non_securable,
                skipped_duplicate_seller_or_twin=0,
                divine_exalted=div_rate,
                scoring_basis="none",
                currency_rate_source=eff_rate_source,
                currency_rate_warning=currency_rate_warning,
                dual_pass=dual_pass,
                passes_executed=passes_executed,
            ),
            top_picks=[],
            warnings=warnings,
        )

    if currency_rate_warning is None and eff_fallback_slugs:
        used_fb = sorted(
            {
                lst.price_currency.strip().lower()
                for lst, _, _ in eligible_pairs
                if lst.price_currency.strip().lower() in eff_fallback_slugs
            }
        )
        if used_fb:
            currency_rate_warning = _format_partial_fallback_currency_warning(
                norm_league, used_fb, rates_map
            )
            warnings.append(currency_rate_warning)

    # Pre-scan cohort maxima for general rare/weapon/jewel normalization
    cohort_maxima: dict[str, float] = defaultdict(float)
    for _, p_item, _ in eligible_pairs:
        if p_item.total_dps:
            cohort_maxima["__panel_dps__"] = max(cohort_maxima["__panel_dps__"], p_item.total_dps)
        if p_item.physical_dps:
            cohort_maxima["__panel_pdps__"] = max(
                cohort_maxima["__panel_pdps__"], p_item.physical_dps
            )
        if p_item.energy_shield:
            cohort_maxima["__panel_es__"] = max(
                cohort_maxima["__panel_es__"], float(p_item.energy_shield)
            )
        if p_item.evasion:
            cohort_maxima["__panel_ev__"] = max(
                cohort_maxima["__panel_ev__"], float(p_item.evasion)
            )
        if p_item.armour:
            cohort_maxima["__panel_ar__"] = max(cohort_maxima["__panel_ar__"], float(p_item.armour))
        if p_item.ward:
            cohort_maxima["__panel_ward__"] = max(
                cohort_maxima["__panel_ward__"], float(p_item.ward)
            )
        if p_item.spirit:
            cohort_maxima["__panel_spirit__"] = max(
                cohort_maxima["__panel_spirit__"], float(p_item.spirit)
            )
        for mod in p_item.mods:
            st = match_mod_line(mod.raw_text, mod.domain, bundle=bundle)
            v = st.value if (st and st.value is not None) else _mod_numeric_mean(mod)
            if st and v is not None and v > 0:
                cohort_maxima[st.ref] = max(cohort_maxima[st.ref], float(v))

    scoring_basis = "cohort_utility"
    records: list[_CandidateRecord] = []
    for lst, p_item, raw_item in eligible_pairs:
        raw_w_sum: float | None = None
        intrinsic_pct: float | None = None
        standouts: list[str] = []
        pinpoints: list[dict[str, Any]] = []

        if has_explicit_weights:
            scoring_basis = "explicit_weights"
            matched_w_ids: set[int] = set()
            mod_contribs: dict[int, float] = {}
            w_sum, contrib_lines, pinpoints = _evaluate_weighted_item(
                p_item,
                id_weights,
                prop_weights,
                bundle,
                matched_mod_ids_out=matched_w_ids,
                mod_contribs_out=mod_contribs,
            )
            raw_w_sum = w_sum
            extra_bonus = 0.0
            base_scale = max(abs(w_sum), 10.0)
            _, extra_hl = _score_extra_item_layers(p_item, raw_item)
            if "rune_sockets" not in prop_weights and p_item.rune_sockets > 0:
                extra_bonus += 0.03 * base_scale * min(4, p_item.rune_sockets)
            if "quality" not in prop_weights and p_item.quality >= 20:
                extra_bonus += 0.02 * base_scale
            existing_txts = {txt for _, txt in contrib_lines}
            extra_unweighted_hl: list[str] = []
            for mod in p_item.mods:
                if mod.domain in (ModDomain.ENCHANT, ModDomain.CORRUPTED, ModDomain.RUNE):
                    disp = format_mod_line_display(mod)
                    if disp not in existing_txts:
                        extra_bonus += 0.08 * base_scale
                        extra_unweighted_hl.append(disp)
            for _, htxt in extra_hl:
                if htxt not in existing_txts and htxt not in extra_unweighted_hl:
                    extra_unweighted_hl.append(htxt)
            raw_util = max(0.0, w_sum + extra_bonus)
            if trade_cat == "jewel" and p_item.rarity != ItemRarity.UNIQUE:
                if is_auto_default_jewel_weights:
                    core_contribs = [
                        (mod, mod_contribs.get(id(mod), 0.0))
                        for mod in p_item.mods
                        if mod.domain in _JEWEL_CORE_DOMAINS
                    ]
                    coherent_w = _rare_jewel_coherent_utility(core_contribs, None)
                    raw_w_sum = round(coherent_w, 4)
                    raw_util = round(max(0.0, coherent_w + extra_bonus), 4)
                else:
                    j_mult, _live_cnt, _dead_lines = _rare_jewel_weighted_multiplier(
                        p_item,
                        matched_w_ids,
                        id_weights,
                        weight_labels,
                        build_archetype,
                    )
                    raw_util = round(raw_util * j_mult, 4)
            merged_standouts = [txt for _, txt in contrib_lines[:3]]
            for htxt in extra_unweighted_hl:
                if len(merged_standouts) >= 4:
                    break
                if htxt not in merged_standouts:
                    merged_standouts.append(htxt)
            standouts = merged_standouts or list(lst.mod_lines[:3])
            if unique_specs and p_item.rarity == ItemRarity.UNIQUE:
                u_pct, _, _, _ = _evaluate_unique_rolls(
                    p_item, unique_specs, bundle, raw_item=raw_item
                )
                intrinsic_pct = u_pct
        elif unique_specs and p_item.rarity == ItemRarity.UNIQUE:
            u_pct, u_util, u_hl, u_pins = _evaluate_unique_rolls(
                p_item, unique_specs, bundle, raw_item=raw_item
            )
            if u_pct is not None:
                scoring_basis = "unique_roll_range"
                intrinsic_pct = u_pct
                raw_util = u_util
                standouts = u_hl or list(lst.mod_lines[:3])
                pinpoints = u_pins
            else:
                intrinsic_pct, raw_util, standouts, pinpoints = _evaluate_general_item_utility(
                    p_item,
                    trade_category=trade_cat,
                    bundle=bundle,
                    cohort_stat_maxima=cohort_maxima,
                    raw_item=raw_item,
                    build_archetype=build_archetype,
                )
        else:
            intrinsic_pct, raw_util, standouts, pinpoints = _evaluate_general_item_utility(
                p_item,
                trade_category=trade_cat,
                bundle=bundle,
                cohort_stat_maxima=cohort_maxima,
                raw_item=raw_item,
                build_archetype=build_archetype,
            )

        records.append(
            _CandidateRecord(
                listing=lst,
                parsed=p_item,
                raw_item=raw_item,
                raw_utility=raw_util,
                raw_weighted_sum=raw_w_sum,
                intrinsic_roll_pct=intrinsic_pct,
                standout_stats=standouts or list(lst.mod_lines[:3]),
                pinpoint_filters=pinpoints,
                twin_signature=_twin_signature(lst, p_item),
                effective_cost_ex=adjusted_costs.get(lst.listing_id),
            )
        )

    # Normalize stat_score and roll_percentile to [0, 100]
    max_util = max((r.raw_utility for r in records), default=0.0)
    unique_denom = max(100.0, max_util)
    sorted_utils = sorted(r.raw_utility for r in records)
    n_rec = len(records)
    for rec in records:
        if scoring_basis == "unique_roll_range" and rec.intrinsic_roll_pct is not None:
            rec.roll_percentile = round(max(0.0, min(100.0, rec.intrinsic_roll_pct)), 1)
            rec.stat_score = round(
                max(0.0, min(100.0, (rec.raw_utility / unique_denom) * 100.0)), 1
            )
        elif rec.parsed.rarity == ItemRarity.GEM and rec.intrinsic_roll_pct is not None:
            rec.roll_percentile = round(max(0.0, min(100.0, rec.intrinsic_roll_pct)), 1)
            rec.stat_score = rec.roll_percentile
        else:
            cardinal = (rec.raw_utility / max_util * 100.0) if max_util > 0 else 50.0
            rec.stat_score = round(max(0.0, min(100.0, cardinal)), 1)
            if rec.intrinsic_roll_pct is not None:
                rec.roll_percentile = round(max(0.0, min(100.0, rec.intrinsic_roll_pct)), 1)
            elif n_rec == 1:
                rec.roll_percentile = rec.stat_score
            else:
                below = sum(1 for u in sorted_utils if u < rec.raw_utility)
                equal = sum(1 for u in sorted_utils if u == rec.raw_utility)
                emp_pct = ((below + 0.5 * (equal - 1)) / max(1, n_rec - 1)) * 100.0
                rec.roll_percentile = round(
                    max(0.0, min(100.0, 0.55 * cardinal + 0.45 * emp_pct)), 1
                )

    effective_pob_objective = resolve_pob_objective(
        pob_objective, category=trade_cat, slot=equip_slot or slot
    )

    def evaluate(candidates: list[_CandidateRecord], xml: str | None) -> bool:
        return _evaluate_pob_deltas(
            candidates,
            build_xml=xml,
            build_service=build_service,
            build_slot=build_slot,
            equip_slot=resolved_target_slot,
            pob_objective=effective_pob_objective,
            pob_eval_fn=pob_eval_fn,
        )

    if variants and records and pob_eval_fn is None:
        # Rank by the state that does not assume nearby enemies. Measure both
        # from the original asks, including independent top-off costs.
        results = {}
        for i, (label, xml) in reversed(list(enumerate(variants.items()))):
            candidates = [replace(r) for r in records] if i else records
            measured = evaluate(candidates, xml)
            if not i:
                pob_active = measured
            results[label] = {
                r.listing.listing_id: {
                    "gain_pct": r.pob_gain_pct,
                    "ehp_gain_pct": r.ehp_gain_pct,
                    "is_brick": r.is_pob_brick,
                }
                for r in candidates
            }
        receipt["combat_evaluations"] = results
    else:
        pob_active = evaluate(records, build_xml)
    if max_price_exalted is not None:
        affordable = [r for r in records if _effective_cost_ex(r) <= max_price_exalted]
        if removed := len(records) - len(affordable):
            rejected["all_in_over_budget"] += removed
            skipped_unpriced += removed
            records = affordable
            pob_active = any(r.pob_gain_pct is not None for r in records)
    if eligible_listings_out is not None:
        # The craft-vs-buy floor needs all affordable asks, before seller deduplication.
        eligible_listings_out.extend(
            r.listing.model_copy(update={"price_exalted": _effective_cost_ex(r)})
            if r.effective_cost_ex is not None
            else r.listing
            for r in records
        )
    if pob_active:
        scoring_basis = (
            f"pob2_and_{scoring_basis}" if scoring_basis != "cohort_utility" else "pob2_delta"
        )

    # One seller can offer both a safe solo pick and a stronger item needing another swap.
    cart_records = []
    if include_cart_candidates:
        cart_records = sorted(
            (r for r in records if r.is_pob_brick and (r.pob_gain_pct or 0) > 0),
            key=lambda r: (-(r.pob_gain_pct or 0.0), _effective_cost_ex(r), r.listing.listing_id),
        )[:top_k]

    # Deduplicate seller stash-walls & dominated identical twins BEFORE median/value scoring
    # so a single seller's 10 overpriced clones cannot skew the market median or monopolize Top-K.
    max_pos_pob = max(
        (r.pob_gain_pct for r in records if r.pob_gain_pct is not None and not r.is_pob_brick),
        default=0.0,
    )

    def _quality_metric(rec: _CandidateRecord) -> float:
        if pob_active:
            if rec.is_pob_brick or rec.pob_gain_pct is None or rec.pob_gain_pct <= 0:
                return max(0.0, rec.stat_score * 0.15)
            pob_norm = (rec.pob_gain_pct / max_pos_pob * 100.0) if max_pos_pob > 0 else 0.0
            return min(100.0, 0.78 * pob_norm + 0.22 * rec.stat_score)
        return rec.stat_score

    # Pre-rank per seller so each seller retains their strongest efficiency/quality listing
    prelim_prices = [_effective_cost_ex(r) for r in records]
    prelim_med = _quantile(prelim_prices, 0.50) or 10.0
    anchor_p0 = max(2.0, 0.35 * prelim_med)

    def _raw_efficiency(rec: _CandidateRecord) -> float:
        q = _quality_metric(rec)
        if q <= 0:
            return 0.0
        cost = _effective_cost_ex(rec)
        if pob_active and not rec.is_pob_brick and (rec.pob_gain_pct or 0.0) > 0:
            return (float(rec.pob_gain_pct) ** 1.15) / (cost + anchor_p0)
        return (q**1.35) / (cost + anchor_p0)

    records.sort(
        key=lambda r: (
            r.is_pob_brick,
            -_raw_efficiency(r),
            -_quality_metric(r),
            _effective_cost_ex(r),
            r.listing.listing_id,
        )
    )

    deduped_records: list[_CandidateRecord] = []
    seen_sellers: set[str] = set()
    seller_dup_counts: dict[str, int] = defaultdict(int)
    seen_twins: list[tuple[tuple[Any, ...], float, float]] = []
    skipped_dups = 0

    for rec in records:
        acct_raw = rec.listing.account_name.strip()
        acct_key = acct_raw.lower() if acct_raw and acct_raw.lower() != "unknown" else ""
        if acct_key and acct_key in seen_sellers:
            seller_dup_counts[acct_raw] += 1
            skipped_dups += 1
            continue
        q_rec = _quality_metric(rec)
        is_dominated_twin = any(
            sig == rec.twin_signature
            and prev_price <= rec.listing.price_exalted
            and prev_q >= q_rec - 0.5
            for sig, prev_price, prev_q in seen_twins
        )
        if is_dominated_twin:
            skipped_dups += 1
            continue
        if acct_key:
            seen_sellers.add(acct_key)
        seen_twins.append((rec.twin_signature, rec.listing.price_exalted, q_rec))
        deduped_records.append(rec)

    fixer_warnings: list[str] = []
    for seller, extra in sorted(seller_dup_counts.items(), key=lambda kv: kv[1], reverse=True):
        if extra >= 2:
            fixer_warnings.append(f"Collapsed {extra} duplicate listings from seller '{seller}'.")

    dedup_prices = [r.listing.price_exalted for r in deduped_records]
    batch_min_ex = _quantile(dedup_prices, 0.0)
    batch_med_ex = _quantile(dedup_prices, 0.50)
    batch_p75_ex = _quantile(dedup_prices, 0.75)
    batch_max_ex = _quantile(dedup_prices, 1.0)
    p0 = max(2.0, 0.35 * (batch_med_ex or 10.0))

    fees = [
        float(r.listing.fee)
        for r in deduped_records
        if r.listing.fee is not None and r.listing.fee >= 0
    ]
    med_fee_raw = _quantile(fees, 0.50)
    med_gold_fee = int(round(med_fee_raw)) if med_fee_raw is not None else None

    # Pareto frontier on (quality_metric, effective_cost_ex)
    pareto_points = [
        (r.listing.listing_id, round(_quality_metric(r), 3), _effective_cost_ex(r))
        for r in deduped_records
        if not r.is_pob_brick and _quality_metric(r) > 0
    ]
    pareto_ids = frontier(pareto_points) if pareto_points else set()

    eff_by_id: dict[str, float] = {}
    for rec in deduped_records:
        q_i = _quality_metric(rec)
        cost_i = _effective_cost_ex(rec)
        rec.pareto_optimal = rec.listing.listing_id in pareto_ids
        if q_i <= 0 or rec.is_pob_brick:
            eff_by_id[rec.listing.listing_id] = 0.0
        elif pob_active and (rec.pob_gain_pct or 0.0) > 0:
            eff_by_id[rec.listing.listing_id] = (float(rec.pob_gain_pct) ** 1.15) / (cost_i + p0)
        else:
            eff_by_id[rec.listing.listing_id] = (q_i**1.35) / (cost_i + p0)

        # Dominance-aware comparable-tier peers:
        # similar quality (|Q_j - Q_i| <= 15), worse-yet-pricier (dominated by i),
        # or better-and-cheaper (dominates i).
        p_i = cost_i
        peers = [
            _effective_cost_ex(other)
            for other in deduped_records
            if abs(_quality_metric(other) - q_i) <= 15.0
            or (_quality_metric(other) <= q_i and _effective_cost_ex(other) >= p_i)
            or (_quality_metric(other) >= q_i and _effective_cost_ex(other) <= p_i)
        ]
        if len(peers) < 2 and len(deduped_records) >= 2:
            nearest = sorted(
                deduped_records,
                key=lambda o: (abs(_quality_metric(o) - q_i), _effective_cost_ex(o)),
            )[: min(3, len(deduped_records))]
            peers = [_effective_cost_ex(o) for o in nearest]
        comp_med = _quantile(peers, 0.50)
        rec.comparable_median_ex = comp_med
        if comp_med is not None and comp_med > 0:
            rec.discount_vs_median_pct = round(((comp_med - p_i) / comp_med) * 100.0, 1)

    max_eff = max(eff_by_id.values(), default=0.0)
    for rec in deduped_records:
        q_i = _quality_metric(rec)
        eff_norm = (eff_by_id[rec.listing.listing_id] / max_eff * 100.0) if max_eff > 0 else 0.0
        disc_pct = rec.discount_vs_median_pct or 0.0
        disc_score = max(0.0, min(100.0, 50.0 + disc_pct))
        pareto_bonus = 5.0 if (rec.pareto_optimal and q_i >= 25.0) else 0.0
        raw_val_score = 0.52 * eff_norm + 0.28 * q_i + 0.15 * disc_score + pareto_bonus
        if rec.is_pob_brick:
            raw_val_score *= 0.2
        rec.value_score = round(max(0.0, min(100.0, raw_val_score)), 2)

    deduped_records.sort(
        key=lambda r: (
            r.is_pob_brick,
            -r.value_score,
            -_quality_metric(r),
            _effective_cost_ex(r),
            r.listing.listing_id,
        )
    )

    # Balanced Top-K selection:
    # #1 Best overall value, plus best budget pick (cheaper, >=55% of best quality & >=35 quality)
    # and highest roll-for-price (stronger quality than #1) when available!
    viable_pool = [r for r in deduped_records if not r.is_pob_brick]
    if deduped_records and not viable_pool:
        warnings.append(
            f"All {len(deduped_records)} candidate listing(s) failed PoB2 build compatibility "
            "checks (unmet attribute/Spirit requirements or broken elemental resistances); "
            "no build-compatible picks returned."
        )
    if pob_active and (equipped_item or any((r.pob_gain_pct or 0.0) > 0 for r in viable_pool)):
        viable_pool = [r for r in viable_pool if (r.pob_gain_pct or 0.0) > 0]

    selected: list[tuple[CuratedPickRole, _CandidateRecord]] = []
    used_ids: set[str] = set()

    if viable_pool:
        best_overall = viable_pool[0]
        selected.append(("best_overall_value", best_overall))
        used_ids.add(best_overall.listing.listing_id)
        best_q = max(_quality_metric(r) for r in viable_pool)
        q_slot1 = _quality_metric(best_overall)
        p_slot1 = _effective_cost_ex(best_overall)

        if top_k >= 2:
            min_budget_q = max(35.0, 0.55 * best_q)
            budget_candidates = [
                r
                for r in viable_pool
                if r.listing.listing_id not in used_ids
                and _effective_cost_ex(r) <= 0.80 * p_slot1
                and _quality_metric(r) >= min_budget_q
            ]
            if budget_candidates:
                budget_pick = max(
                    budget_candidates,
                    key=lambda r: (r.value_score, -_effective_cost_ex(r)),
                )
                selected.append(("best_budget_pick", budget_pick))
                used_ids.add(budget_pick.listing.listing_id)

        if len(selected) < top_k:
            higher_roll_candidates = [
                r
                for r in viable_pool
                if r.listing.listing_id not in used_ids and _quality_metric(r) > q_slot1 + 0.5
            ]
            if higher_roll_candidates:
                high_pick = max(
                    higher_roll_candidates,
                    key=lambda r: (r.value_score, _quality_metric(r), -_effective_cost_ex(r)),
                )
                selected.append(("highest_roll_for_price", high_pick))
                used_ids.add(high_pick.listing.listing_id)

        for rec in viable_pool:
            if len(selected) >= top_k:
                break
            if rec.listing.listing_id not in used_ids:
                selected.append(("top_value_pick", rec))
                used_ids.add(rec.listing.listing_id)

    # Keep #1 best_overall_value first, order remaining picks by descending value_score
    if len(selected) > 2:
        selected = [
            selected[0],
            *sorted(
                selected[1:],
                key=lambda pair: (-pair[1].value_score, _effective_cost_ex(pair[1])),
            ),
        ]

    def _to_div(ex_val: float | None) -> float | None:
        if ex_val is None or div_rate is None or div_rate <= 0:
            return None
        return round(ex_val / div_rate, 4)

    def _make_pick(
        idx: int, role: CuratedPickRole, rec: _CandidateRecord, *, standalone: bool = True
    ) -> CuratedValuePick:
        lst = rec.listing
        p_item = native_items.get(lst.listing_id, rec.parsed)
        lbl = f"{lst.item_name or ''} {lst.base_type}".strip() or lst.base_type
        buy_url = _build_narrowed_buy_url(
            lst,
            p_item,
            league=norm_league,
            trade_category=trade_cat,
            pinpoint_filters=[] if lst.listing_id in native_items else rec.pinpoint_filters,
            status=resolved_status,
            bundle=bundle,
        )
        resolved_item_name = (lst.item_name or "").strip() or lst.base_type
        mods_out = [format_mod_line_display(m) for m in p_item.mods] or list(lst.mod_lines)
        return CuratedValuePick(
            rank=idx,
            pick_role=role,
            listing_id=lst.listing_id,
            item_name=resolved_item_name,
            base_type=lst.base_type,
            label=lbl,
            rarity=p_item.rarity.value,
            item_level=lst.item_level or p_item.item_level,
            required_level=lst.required_level or (p_item.requirements.level or None),
            corrupted=lst.corrupted,
            quality=p_item.quality,
            rune_sockets=p_item.rune_sockets,
            gem_level=p_item.gem_level,
            natural_gem_level=natural_gem_level(p_item.requirements.level, p_item.base_type)
            if p_item.gem_level
            else None,
            gem_sockets=p_item.gem_sockets,
            sale_type=lst.sale_type.value,
            seller_account=lst.account_name,
            account_name=lst.account_name,
            price_amount=lst.price_amount,
            price_currency=lst.price_currency,
            price_ex=round(lst.price_exalted, 4),
            price_div=_to_div(lst.price_exalted),
            gold_fee=lst.fee,
            stat_score=rec.stat_score,
            roll_percentile=rec.roll_percentile,
            raw_weighted_sum=rec.raw_weighted_sum,
            pob_gain_pct=rec.pob_gain_pct,
            pob_delta=rec.pob_delta,
            ehp_gain_pct=rec.ehp_gain_pct,
            gain_per_ex=rec.gain_per_ex,
            comparable_median_ex=rec.comparable_median_ex,
            discount_vs_median_pct=rec.discount_vs_median_pct,
            value_score=rec.value_score,
            pareto_optimal=rec.pareto_optimal,
            standout_stats=rec.standout_stats,
            why_best_value=_format_why_best_value(rec, role=role, scoring_basis=scoring_basis),
            buy_url=buy_url,
            permanent_url=_build_narrowed_buy_url(
                lst.model_copy(update={"account_name": ""}),
                p_item,
                league=norm_league,
                trade_category=trade_cat,
                status=resolved_status,
                bundle=bundle,
                pinpoint_filters=[] if lst.listing_id in native_items else rec.pinpoint_filters,
            ),
            socket_plan=socket_plans.get(lst.listing_id),
            gem_comparison=gem_comparisons.get(lst.listing_id),
            top_off_applied=list(rec.top_off_applied),
            top_off_cost_ex=rec.top_off_cost_ex,
            effective_total_cost_ex=rec.effective_cost_ex,
            physical_dps=p_item.physical_dps,
            elemental_dps=p_item.elemental_dps,
            total_dps=p_item.total_dps,
            armour=p_item.armour,
            evasion=p_item.evasion,
            energy_shield=p_item.energy_shield,
            pob_item_text=lst.pob_item_text,
            mods=mods_out,
            dead_mods=dead_by_id.get(lst.listing_id, []),
            standalone_compatible=standalone,
        )

    top_picks = [
        _make_pick(idx, role, rec) for idx, (role, rec) in enumerate(selected[:top_k], start=1)
    ]
    cart_candidates = [
        _make_pick(idx, "top_value_pick", rec, standalone=False)
        for idx, rec in enumerate(cart_records, start=1)
    ]
    pin_retry_after: int | None = None
    if verify_pins and trade2_client is not None:
        top_picks, pin_warnings, pin_retry_after = verify_pinned_buy_links(
            top_picks, trade2_client=trade2_client, league=norm_league, bundle=bundle
        )
        warnings.extend(pin_warnings)

    if band["action"] == "tighten" and top_picks and not fallback_search_url:
        fallback_search_url = top_picks[0].permanent_url
    if skipped_dups:
        rejected["duplicate_seller_or_twin"] = skipped_dups
    if len(deduped_records) > len(viable_pool):
        rejected["pob_incompatible_or_no_gain"] = len(deduped_records) - len(viable_pool)
    if any(p.pin_verified is not True for p in top_picks):
        unverified.append("listing_availability")
    if any(p.pob_gain_pct is None for p in top_picks):
        unverified.append("pob_delta")
    summary = CuratedMarketSummary(
        league=norm_league,
        total_market_matches=total_market_matches,
        fetched_count=fetched_count,
        verification_receipt=receipt,
        filter_band=band,
        eligible_count=len(records),
        deduplicated_count=len(deduped_records),
        skipped_unpriced_or_ineligible=skipped_unpriced,
        skipped_non_securable=skipped_non_securable,
        skipped_duplicate_seller_or_twin=skipped_dups,
        min_price_ex=batch_min_ex,
        median_price_ex=batch_med_ex,
        p75_price_ex=batch_p75_ex,
        max_price_ex=batch_max_ex,
        median_price_div=_to_div(batch_med_ex),
        divine_exalted=div_rate,
        median_gold_fee=med_gold_fee,
        scoring_basis=scoring_basis,
        pob_objective=effective_pob_objective if pob_active else None,
        currency_rate_source=eff_rate_source,
        currency_rate_warning=currency_rate_warning,
        dual_pass=dual_pass,
        passes_executed=passes_executed,
        fixer_warnings=fixer_warnings,
    )
    return CuratedValuePicksReport(
        target_label=resolved_label,
        slot=slot or equip_slot,
        category=trade_cat,
        unique_name=inferred_unique,
        top_k=top_k,
        fallback_search_url=fallback_search_url,
        retry_after_seconds=pin_retry_after,
        market_summary=summary,
        top_picks=top_picks,
        cart_candidates=cart_candidates,
        warnings=warnings,
    )


def _build_stat_desc_pass(
    cap_payload: Mapping[str, Any],
    *,
    unique_name: str | None,
    category: str | None,
    bundle: EE2Bundle | None = None,
) -> tuple[dict[str, Any], dict[str, str]] | None:
    """Build Pass-2 stat/weight/panel/sockets-descending query body WITHIN `price.max`."""
    from poe2brain.trade.ranking import budget_sort, can_score_publicly, public_budget_body

    bundle = bundle or get_default_bundle()
    base = deepcopy(dict(cap_payload))

    if can_score_publicly(base):
        pub = public_budget_body(base)
        psort = dict(pub.get("sort") or {})
        if psort and psort != {"price": "asc"}:
            return pub, psort

    orig_sort = dict(base.get("sort") or {})
    if orig_sort and "price" not in orig_sort:
        return base, orig_sort

    if unique_name:
        u_cat, u_specs = _load_unique_roll_specs(unique_name)
        category = category or u_cat
        for sp in sorted(u_specs, key=lambda s: s.weight, reverse=True):
            if sp.polarity < 0:
                continue
            st = match_mod_line(
                _RANGE_TOKEN_RE.sub(str(int(round(sp.hi))), sp.raw_line),
                ModDomain.IMPLICIT if sp.domain == "implicit" else ModDomain.EXPLICIT,
                bundle=bundle,
            )
            if st and st.trade_ids and "|" not in st.trade_ids[0] and st.option_value is None:
                lead_tid = st.trade_ids[0]
                alt = deepcopy(base)
                groups = [
                    g
                    for g in (alt.get("query", {}).get("stats") or [])
                    if isinstance(g, Mapping) and g.get("filters") and g.get("type") != "weight"
                ]
                if len(groups) < 3:
                    groups.append({"type": "and", "filters": [{"id": lead_tid}]})
                    alt.setdefault("query", {})["stats"] = groups
                    sort_spec = {"stat." + lead_tid: "desc"}
                    alt["sort"] = sort_spec
                    return alt, sort_spec

    trial = deepcopy(base)
    q_inner = trial.setdefault("query", {})
    q_inner.setdefault("filters", {})
    q_inner.setdefault("stats", [])
    bsort = budget_sort(q_inner, category=category, bundle=bundle)
    trial["sort"] = bsort
    if can_score_publicly(trial):
        pub = public_budget_body(trial)
        psort = dict(pub.get("sort") or {})
        if psort and psort != {"price": "asc"}:
            return pub, psort
    elif bsort and bsort != {"price": "asc"}:
        return trial, dict(bsort)

    for grp in q_inner.get("stats") or []:
        if isinstance(grp, Mapping) and grp.get("type") in ("and", "count"):
            for flt in grp.get("filters") or []:
                fid = str((flt or {}).get("id") or "")
                fval = (flt or {}).get("value") or {}
                if fid and "|" not in fid and "option" not in fval:
                    sort_spec = {"stat." + fid: "desc"}
                    alt = deepcopy(base)
                    alt["sort"] = sort_spec
                    return alt, sort_spec

    # Fixed-roll unique or generic equipment fallback: discover pre-socketed bargains under cap
    if unique_name or (category and category.startswith(("weapon", "armour"))):
        alt = deepcopy(base)
        eq_f = (
            alt.setdefault("query", {})
            .setdefault("filters", {})
            .setdefault("equipment_filters", {"filters": {}})["filters"]
        )
        if "total_augment_sockets" not in eq_f:
            eq_f["total_augment_sockets"] = {"min": 1}
            alt["sort"] = {"price": "asc"}
            return alt, {"price": "asc"}

    alt = deepcopy(base)
    alt["sort"] = {"ilvl": "desc"}
    return alt, {"ilvl": "desc"}


def search_and_curate_picks(
    *,
    include_semi_finished: bool = False,
    build_profile: BuildSemanticProfile | None = None,
    build_archetype: Mapping[str, Any] | None = None,
    equipped_item: ParsedItem | Mapping[str, Any] | str | None = None,
    allow_degraded_gems: bool = False,
    clean_gem_price_ex: float | None = None,
    gcp_price_ex: float | None = None,
    league: str = DEFAULT_LEAGUE,
    slot: str | None = None,
    equip_slot: str | None = None,
    category: str | None = None,
    base_type: str | None = None,
    unique_name: str | None = None,
    rarity: str | None = None,
    preset: str | None = None,
    stats: list[Any] | dict[str, Any] | str | None = None,
    any_stats: list[Any] | str | None = None,
    min_any_match: int | None = None,
    weighted_stats: dict[str, float] | list[Any] | None = None,
    min_weight: float | None = None,
    max_weight: float | None = None,
    exclude_stats: list[Any] | str | None = None,
    min_price: float | int | str | None = None,
    max_price: float | int | str | None = None,
    price_currency: str | None = None,
    max_gold_fee: int | None = None,
    securable_only: bool = True,
    status: str | None = None,
    corrupted: bool | Literal["yes", "no", "any"] | None = None,
    min_ilvl: int | None = None,
    max_level: int | None = None,
    min_quality: int | None = None,
    min_dps: float | None = None,
    min_pdps: float | None = None,
    min_edps: float | None = None,
    min_ar: int | None = None,
    min_ev: int | None = None,
    min_es: int | None = None,
    min_spirit: int | None = None,
    min_sockets: int | None = None,
    gem_level: int | None = None,
    min_gem_level: int | None = None,
    gem_sockets: int | None = None,
    min_gem_sockets: int | None = None,
    from_build: str | None = None,
    build_service: BuildService | None = None,
    build_slot: str | None = None,
    pob_objective: str | None = None,
    top_k: int = 3,
    sample_limit: int = 20,
    dual_pass: bool = True,
    exclude_listing_ids: set[str] | None = None,
    trade2_client: Trade2Client | None = None,
    extra_link_kwargs: Mapping[str, Any] | None = None,
    exclude_mods: Sequence[Any] | str | None = None,
    exclude_bases: Sequence[str] | str | None = None,
    require_any_stat: Sequence[str] | str | None = None,
    zero_dead_mods: bool = False,
    verify_pins: bool = False,
    include_cart_candidates: bool = False,
) -> CuratedValuePicksReport:
    """Dual-pass Trade2 search (`price: asc` + stat/weight/sockets-desc within cap) & Top-K.

    `equip_slot` overrides the solo PoB2 target. `slot` sets the display label and Trade2 link.
    """
    from poe2brain.trade.link_builder import _infer_category_from_item, build_trade_link
    from poe2brain.trade.ranking import can_score_publicly, has_affix_slots, public_budget_body

    equipped_item = _validate_curation_inputs(build_archetype, equipped_item)
    if top_k < 1:
        raise ValueError("top_k must be at least 1.")

    if from_build:
        from_build, _ = resolve_build_input(from_build)
    resolved_league = trade_league(league)
    eff_slot = slot or (_normalize_pob_equip_slot(category) if category else None)
    eff_category = category or _resolve_known_trade_category(eff_slot)
    if eff_slot and category and _normalize_pob_equip_slot(category) == eff_slot:
        eff_category = _resolve_known_trade_category(eff_slot)
    if status is not None:
        resolved_status = status.strip().lower()
        if resolved_status not in VALID_STATUS_OPTIONS:
            raise ValueError(
                f"Invalid status {status!r}; expected one of {sorted(VALID_STATUS_OPTIONS)}"
            )
        eff_securable_only = resolved_status == "securable"
    else:
        resolved_status = "securable" if securable_only else "available"
        eff_securable_only = bool(securable_only)

    if include_semi_finished and base_type and not (eff_category or unique_name or preset):
        eff_category = _infer_category_from_item(
            base_type=base_type, unique_name=None, bundle=get_default_bundle()
        )
    exclude_mods, exclude_stats = _split_exclusions(exclude_mods, exclude_stats)
    link_res = build_trade_link(
        preset=preset,
        category=eff_category,
        slot=eff_slot,
        base_type=base_type,
        unique_name=unique_name,
        rarity=rarity,
        stats=[stats] if isinstance(stats, str) else stats,
        any_stats=[any_stats] if isinstance(any_stats, str) else any_stats,
        min_any_match=min_any_match,
        weighted_stats=weighted_stats,
        min_weight=min_weight,
        max_weight=max_weight,
        exclude_stats=exclude_stats or None,
        min_price=min_price,
        max_price=max_price,
        price_currency=price_currency,
        max_gold_fee=max_gold_fee,
        status=resolved_status,
        corrupted=corrupted,
        min_ilvl=min_ilvl,
        max_level=max_level,
        min_quality=min_quality,
        min_dps=min_dps,
        min_pdps=min_pdps,
        min_edps=min_edps,
        min_ar=min_ar,
        min_ev=min_ev,
        min_es=min_es,
        min_spirit=min_spirit,
        min_sockets=min_sockets,
        gem_level=gem_level,
        min_gem_level=min_gem_level,
        gem_sockets=gem_sockets,
        min_gem_sockets=min_gem_sockets,
        from_build=from_build,
        league=resolved_league,
        live=False,
        defer_price_conversion=get_game_realm() != GameRealm.CN,
        **(dict(extra_link_kwargs) if extra_link_kwargs else {}),
    )

    if get_game_realm() == GameRealm.CN:
        return CuratedValuePicksReport(
            target_label=unique_name or base_type or slot or eff_category or "CN Trade2",
            slot=slot,
            category=link_res.category,
            unique_name=unique_name,
            top_k=top_k,
            fallback_search_url=link_res.trade_url,
            market_summary=CuratedMarketSummary(
                league=resolved_league,
                scoring_basis="cn_offline_link",
            ),
            top_picks=[],
            warnings=[
                *link_res.warnings,
                "CN realm requires browser login; open fallback_search_url and paste candidate "
                "items into poe2 trade import-text for offline ranking.",
            ],
        )

    payload = deepcopy(link_res.trade2_query)
    owns_client = trade2_client is None
    client = trade2_client or Trade2Client()
    fallback_url = link_res.prefilled_url
    warnings = list(link_res.warnings)
    retry_after: int | None = None

    try:
        effective_rates, div_rate, rate_source, fallback_slugs = (
            _resolve_currency_rates_with_provenance(
                resolved_league,
                trade2_client=client,
                allow_live=True,
            )
        )
        if rate_source == "fallback":
            warnings.append(_format_fallback_currency_warning(resolved_league, effective_rates))

        trade_filters = (
            payload["query"].get("filters", {}).get("trade_filters", {}).get("filters", {})
        )
        price_f = trade_filters.get("price", {})
        if include_semi_finished or has_affix_slots(payload["query"]["stats"]):
            from poe2brain.trade.link_builder import exalted_price_bounds

            exalted_price_bounds(price_f, effective_rates)
            fallback_url = build_prefilled_trade_url(resolved_league, payload)
        has_caller_cap = isinstance(price_f.get("max"), (int, float))
        max_ex_cap: float | None = None
        if has_caller_cap:
            p_opt = price_f.get("option")
            if p_opt in (None, "exalted", "exalted_divine"):
                max_ex_cap = float(price_f["max"])
            elif p_opt in effective_rates:
                max_ex_cap = round(float(price_f["max"]) * effective_rates[p_opt], 4)

        cap = max(4, min(int(sample_limit), TRADE2_MAX_FETCH_BATCH * 3))
        per_pass = max(2, (cap + 1) // 2) if dual_pass else cap

        # Pass 1: price:asc floor / bargain discovery
        pass1_body = (
            public_budget_body(deepcopy(payload))
            if can_score_publicly(payload)
            else deepcopy(payload)
        )
        pass1_body["sort"] = {"price": "asc"}
        pass1_resp = client.search(
            pass1_body,
            league=resolved_league,
            status_option=resolved_status,
            securable_only=eff_securable_only,
            sort={"price": "asc"},
        )
        passes_executed = 1
        dual_pass_active = False

        fetched_by_id: dict[str, Mapping[str, Any]] = {}
        pass2_ids: list[str] = []
        pass2_query_id: str | None = None

        if dual_pass:
            cap_payload = deepcopy(payload)
            if not has_caller_cap:
                prelim_ids = list(pass1_resp.result[:per_pass])
                prelim_ex: list[float] = []
                if prelim_ids:
                    prelim_rows = client.fetch(
                        prelim_ids,
                        query_id=pass1_resp.id or None,
                        max_items=len(prelim_ids),
                        browser_url=pass1_resp.trade_url,
                    )
                    for idx_r, row in enumerate(prelim_rows):
                        if not isinstance(row, Mapping):
                            continue
                        item_obj = row.get("item") if isinstance(row.get("item"), Mapping) else {}
                        rid = str(
                            row.get("id")
                            or item_obj.get("id")
                            or (prelim_ids[idx_r] if idx_r < len(prelim_ids) else "")
                        )
                        if rid:
                            fetched_by_id[rid] = row
                        plst = client.parse_listing(
                            row, league=resolved_league, currency_rates=effective_rates
                        )
                        if plst is not None and eligible(plst, pass1_body["query"]):
                            prelim_ex.append(plst.price_exalted)
                med_p = _quantile(prelim_ex, 0.50) or 10.0
                min_p = min(prelim_ex) if prelim_ex else 5.0
                derived_max_ex = float(max(10, math.ceil(max(med_p * 4.0, min_p * 6.0))))
                trade_filters_map = (
                    cap_payload.setdefault("query", {})
                    .setdefault("filters", {})
                    .setdefault("trade_filters", {"filters": {}})
                    .setdefault("filters", {})
                )
                existing_price = dict(trade_filters_map.get("price") or {})
                existing_opt = existing_price.get("option")
                existing_min = existing_price.get("min")
                if existing_opt and existing_opt not in ("exalted", "exalted_divine"):
                    unit_rate = effective_rates.get(str(existing_opt).lower())
                    if unit_rate and unit_rate > 0:
                        converted_max = round(derived_max_ex / unit_rate, 4)
                        if isinstance(existing_min, (int, float)) and converted_max < float(
                            existing_min
                        ):
                            converted_max = round(float(existing_min) * 4.0, 4)
                        existing_price["max"] = converted_max
                else:
                    eff_max = derived_max_ex
                    if isinstance(existing_min, (int, float)) and eff_max < float(existing_min):
                        eff_max = round(float(existing_min) * 4.0, 4)
                    existing_price["max"] = eff_max
                trade_filters_map["price"] = existing_price

            pass2_spec = _build_stat_desc_pass(
                cap_payload,
                unique_name=unique_name or link_res.unique_name,
                category=link_res.category or eff_category,
            )
            if pass2_spec is not None:
                pass2_body, pass2_sort = pass2_spec
                try:
                    pass2_resp = client.search(
                        pass2_body,
                        league=resolved_league,
                        status_option=resolved_status,
                        securable_only=eff_securable_only,
                        sort=pass2_sort,
                    )
                    passes_executed += 1
                    dual_pass_active = True
                    pass2_ids = list(pass2_resp.result)
                    pass2_query_id = pass2_resp.id or None
                except TradeRateLimited as exc:
                    retry_after = max(retry_after or 0, exc.retry_after)
                    warnings.append(
                        f"Pass 2 (stat-desc) search rate-limited (wait {exc.retry_after}s); "
                        "returned Pass 1 (price: asc) results only — higher-roll listings may "
                        "remain outside the sample."
                    )
                except httpx.HTTPError as exc:
                    warnings.append(
                        f"Pass 2 (stat-desc) search failed ({type(exc).__name__}); "
                        "returned Pass 1 (price: asc) results only — higher-roll listings may "
                        "remain outside the sample."
                    )

        # Union & deduplicate candidate IDs across Pass 1 (price:asc) and Pass 2 (stat-desc)
        merged_ids: list[str] = []
        seen_cids: set[str] = set()
        for seq in (
            pass1_resp.result[:per_pass],
            pass2_ids[:per_pass],
            pass2_ids[per_pass:],
            pass1_resp.result[per_pass:],
        ):
            for cid in seq:
                if cid and cid not in seen_cids:
                    seen_cids.add(cid)
                    merged_ids.append(cid)
                if len(merged_ids) >= cap:
                    break
            if len(merged_ids) >= cap:
                break

        unfetched_ids = [cid for cid in merged_ids if cid not in fetched_by_id]
        raw_rows: list[Mapping[str, Any]] = []
        if not fetched_by_id:
            raw_rows = (
                client.fetch(
                    unfetched_ids,
                    query_id=pass2_query_id or pass1_resp.id or None,
                    max_items=len(unfetched_ids),
                    browser_url=pass1_resp.trade_url,
                )
                if unfetched_ids
                else []
            )
        else:
            if unfetched_ids:
                try:
                    extra_rows = client.fetch(
                        unfetched_ids,
                        query_id=pass2_query_id or pass1_resp.id or None,
                        max_items=len(unfetched_ids),
                        browser_url=pass1_resp.trade_url,
                    )
                    for idx_r, row in enumerate(extra_rows):
                        if not isinstance(row, Mapping):
                            continue
                        item_obj = row.get("item") if isinstance(row.get("item"), Mapping) else {}
                        rid = str(
                            row.get("id")
                            or item_obj.get("id")
                            or (unfetched_ids[idx_r] if idx_r < len(unfetched_ids) else "")
                        )
                        if rid:
                            fetched_by_id[rid] = row
                except TradeRateLimited as exc:
                    retry_after = max(retry_after or 0, exc.retry_after)
                    warnings.append(
                        f"Additional Trade2 fetch rate-limited (wait {exc.retry_after}s); "
                        f"curated from {len(fetched_by_id)} already-fetched Pass 1 listing(s)."
                    )
                except httpx.HTTPError as exc:
                    warnings.append(
                        f"Additional Trade2 fetch failed ({type(exc).__name__}); "
                        f"curated from {len(fetched_by_id)} already-fetched Pass 1 listing(s)."
                    )
            raw_rows = [fetched_by_id[cid] for cid in merged_ids if cid in fetched_by_id]

        context = link_res.build_context or {}
        eff_weights: Any = weighted_stats
        if eff_weights is None and context.get("weights"):
            eff_weights = context["weights"]
        inferred_profile = context.get("archetype")

        # The largest hit channel describes a build, not an exclusive damage requirement.
        if inferred_profile and link_res.category != "jewel":
            inferred_profile = {k: v for k, v in inferred_profile.items() if k != "damage_type"}
        build_archetype = {**(inferred_profile or {}), **(build_archetype or {})} or None
        clean_prices: dict[_GemKey, float] = {}
        gem_targets: set[_GemKey] = set()
        for row in raw_rows:
            raw = row.get("item") or {}
            if raw.get("corrupted") and (
                raw.get("frameType") == 4 or str(raw.get("rarity")).lower() == "gem"
            ):
                gem = parse_fetch_item(raw)
                if gem.quality >= 20 and (key := _gem_key(gem)):
                    natural = natural_gem_level(gem.requirements.level, gem.base_type)
                    gem_targets.add((key[0], max(key[1], natural or key[1]), key[2]))
        if gem_targets and retry_after is None:
            if gcp_price_ex is None and "gcp" in fallback_slugs:
                gcp_price_ex = _probe_exchange_rate_ex(client, "gcp", league=resolved_league)
            if clean_gem_price_ex is None:
                clean_body = deepcopy(pass1_body)
                misc = (
                    clean_body["query"]
                    .setdefault("filters", {})
                    .setdefault("misc_filters", {"filters": {}})["filters"]
                )
                misc["corrupted"] = {"option": "false"}
                misc.pop("twice_corrupted", None)
                clean_body["query"]["filters"].setdefault("type_filters", {"filters": {}})[
                    "filters"
                ]["quality"] = {"max": 0}
                if len(gem_targets) == 1:
                    gem_name, level, sockets = next(iter(gem_targets))
                    clean_body["query"]["type"] = gem_name
                    misc["gem_level"] = {"min": level, "max": level}
                    misc["gem_sockets"] = {"min": sockets, "max": sockets}
                try:
                    page = client.search(
                        clean_body,
                        league=resolved_league,
                        status_option=resolved_status,
                        securable_only=eff_securable_only,
                        sort={"price": "asc"},
                    )
                    rows = (
                        client.fetch(
                            page.result[:TRADE2_MAX_FETCH_BATCH],
                            query_id=page.id,
                            browser_url=page.trade_url,
                        )
                        if page.result
                        else []
                    )
                    for row in rows:
                        item = parse_fetch_item(row["item"])
                        key = _gem_key(item)
                        if item.corrupted or item.quality or key not in gem_targets:
                            continue
                        listing = client.parse_listing(
                            row,
                            league=resolved_league,
                            currency_rates=effective_rates,
                            allow_economy_lookup=False,
                        )
                        if listing and eligible(listing, clean_body["query"]):
                            clean_prices[key] = min(
                                listing.price_exalted, clean_prices.get(key, math.inf)
                            )
                except TradeRateLimited as exc:
                    retry_after = exc.retry_after
                    warnings.append("Clean gem price check rate limited.")
                except httpx.HTTPError:
                    warnings.append("Clean gem price check unavailable.")
        target_slot = (
            _normalize_pob_equip_slot(equip_slot)
            or equip_slot
            or _normalize_pob_equip_slot(eff_slot)
            or context.get("slot")
            or eff_slot
        )
        # Native inspection measures hybrid item defences that the XML omits.
        # A link for a different slot can also describe a different weapon set.
        if (
            build_profile is None
            and from_build
            and target_slot
            and target_slot == _normalize_pob_equip_slot(context.get("slot"))
            and context.get("semantic_profile")
        ):
            build_profile = BuildSemanticProfile.model_validate(context["semantic_profile"])
        complete: list[TradeListing] = []
        report = curate_value_picks(
            raw_entries=raw_rows,
            eligible_listings_out=complete if include_semi_finished else None,
            league=resolved_league,
            stat_weights=eff_weights,
            unique_name=unique_name or link_res.unique_name,
            category=link_res.category or eff_category,
            slot=eff_slot,
            target_label=(
                unique_name or base_type or eff_slot or link_res.category or "Trade2 Picks"
            ),
            securable_only=eff_securable_only,
            status=resolved_status,
            max_price_exalted=max_ex_cap,
            corrupted=corrupted,
            max_level=max_level,
            top_k=top_k,
            currency_rates=effective_rates,
            divine_exalted=div_rate,
            fallback_search_url=fallback_url,
            total_market_matches=pass1_resp.total,
            inexact=pass1_resp.inexact,
            base_query=payload,
            build_xml=from_build,
            build_profile=build_profile,
            build_service=build_service,
            build_slot=build_slot,
            equip_slot=target_slot,
            pob_objective=pob_objective,
            build_archetype=build_archetype,
            equipped_item=equipped_item,
            allow_degraded_gems=allow_degraded_gems,
            clean_gem_price_ex=clean_gem_price_ex,
            clean_gem_prices=clean_prices,
            gcp_price_ex=gcp_price_ex,
            exclude_listing_ids=exclude_listing_ids,
            dual_pass=dual_pass_active,
            passes_executed=passes_executed,
            allow_live_rate_lookup=True,
            currency_rate_source=rate_source,
            fallback_currency_slugs=fallback_slugs,
            trade2_client=client,
            exclude_mods=exclude_mods,
            exclude_bases=exclude_bases,
            require_any_stat=require_any_stat,
            zero_dead_mods=zero_dead_mods,
            verify_pins=verify_pins and retry_after is None,
            include_cart_candidates=include_cart_candidates,
        )
        if include_semi_finished and retry_after is None and report.retry_after_seconds is None:
            from poe2brain.trade.upgrade_queries import compare_unfinished_upgrades

            try:
                accept_mods = _mod_filter(exclude_mods, require_any_stat)
                inferred = report.market_summary.verification_receipt.get("build_profile")
                semantic = (
                    BuildSemanticProfile.model_validate(inferred) if inferred else build_profile
                )

                if equipped_item is not None:
                    bundle = get_default_bundle()
                    ids, props, _ = _resolve_stat_weights_map(
                        eff_weights, category=report.category, base_query=payload, bundle=bundle
                    )
                    baseline, measure = _equipped_metric(
                        equipped_item, build_archetype or {}, ids, props, bundle, semantic
                    )

                def accept_equipment(item: ParsedItem) -> bool:
                    if _equipment_rejection(item, report.category, build_archetype or {}, semantic):
                        return False
                    if equipped_item is None:
                        return True
                    metric = measure(item)
                    return metric is not None and baseline is not None and metric > baseline

                comparison = compare_unfinished_upgrades(
                    client,
                    ("requested_affixes", payload),
                    fallback_url,
                    complete,
                    league=resolved_league,
                    securable_only=eff_securable_only,
                    max_price=max_ex_cap,
                    level=max_level,
                    include_semi_finished=True,
                    currency_rates=effective_rates,
                    exclude_listing_ids=exclude_listing_ids,
                    reject_listing=_listing_exclusions(max_level, exclude_bases, accept_mods),
                    accept_mods=accept_mods,
                    accept_equipment=accept_equipment
                    if build_archetype or semantic or equipped_item is not None
                    else None,
                )
                report.craft_vs_buy = CraftVsBuyVerdict.model_validate(comparison["craft_vs_buy"])
                if comparison["reason"]:
                    warnings.append(comparison["reason"])
            except TradeRateLimited as exc:
                retry_after = exc.retry_after
                warnings.append(f"Semi-finished search rate limited. Wait {retry_after}s.")
            except httpx.HTTPError as exc:
                warnings.append(f"Semi-finished search failed ({type(exc).__name__}).")
        if retry_after is not None:
            report.retry_after_seconds = retry_after
            if verify_pins:
                warnings.append(f"Buy-link pin verification skipped: wait {retry_after}s.")
        for w in warnings:
            if w not in report.warnings:
                report.warnings.append(w)
        return report
    except TradeRateLimited as exc:
        retry_after = max(retry_after or 0, exc.retry_after)
        return CuratedValuePicksReport(
            target_label=unique_name or base_type or slot or eff_category or "Trade2 Picks",
            slot=slot,
            category=link_res.category or eff_category,
            unique_name=unique_name,
            top_k=top_k,
            fallback_search_url=fallback_url,
            retry_after_seconds=retry_after,
            market_summary=CuratedMarketSummary(
                league=resolved_league,
                scoring_basis="offline_fallback",
            ),
            top_picks=[],
            warnings=[*warnings, str(exc)],
        )
    except httpx.HTTPError as exc:
        return CuratedValuePicksReport(
            target_label=unique_name or base_type or slot or eff_category or "Trade2 Picks",
            slot=slot,
            category=link_res.category or eff_category,
            unique_name=unique_name,
            top_k=top_k,
            fallback_search_url=fallback_url,
            retry_after_seconds=retry_after,
            market_summary=CuratedMarketSummary(
                league=resolved_league,
                scoring_basis="offline_fallback",
            ),
            top_picks=[],
            warnings=[*warnings, f"Live Trade2 fetch unavailable ({type(exc).__name__})."],
        )
    finally:
        if owns_client:
            client.close()


_SPEC_EXTRA_LINK_KEYS: frozenset[str] = frozenset(
    {
        "sort",
        "max_ilvl",
        "max_quality",
        "max_any_match",
        "count_groups",
        "weight_groups",
        "max_dps",
        "max_pdps",
        "max_edps",
        "min_aps",
        "max_aps",
        "min_crit",
        "max_crit",
        "max_reload_time",
        "max_ar",
        "max_ev",
        "max_es",
        "min_ward",
        "min_block",
        "max_block",
        "max_spirit",
        "max_rune_sockets",
        "min_rune_sockets",
        "max_sockets",
        "min_empty_sockets",
        "min_level",
        "max_str",
        "max_dex",
        "max_int",
        "min_map_tier",
        "max_map_tier",
        "min_revives",
        "min_pack_size",
        "min_map_bonus",
        "min_map_iir",
        "min_map_gold",
        "min_map_exp",
        "ultimatum_hint",
        "max_gem_level",
        "max_gem_sockets",
        "min_area_level",
        "min_stack_size",
        "min_unidentified_tier",
        "twice_corrupted",
        "identified",
        "fractured",
        "desecrated",
        "veiled",
        "sanctified",
        "mirrored",
        "crafted",
        "mutated",
        "foreseeing",
        "indexed",
        "collapse_by_account",
        "sale_type",
        "seller_account",
    }
)


def _resolve_price_bounds_exalted(
    min_price: float | int | str | None,
    max_price: float | int | str | None,
    *,
    price_currency: str | None,
    rates_map: Mapping[str, float],
) -> tuple[float | None, float | None, str | None]:
    """Resolve `(min_ex, max_ex, shared_currency)` with link_builder's shared-currency rules.

    Mixed bounds such as `min_price="2d", max_price=5` share `"divine"` (2–5 Divine).
    Rejects conflicting currencies, inverted ranges, and unconvertible currencies.
    """
    from poe2brain.trade.link_builder import VALID_PRICE_CURRENCIES, _parse_price_bound

    min_amt, min_cur = _parse_price_bound(min_price)
    max_amt, max_cur = _parse_price_bound(max_price)
    if min_cur and max_cur and min_cur != max_cur:
        raise ValueError(
            f"Conflicting min_price currency ({min_cur}) and max_price currency ({max_cur})."
        )
    eff_cur = max_cur or min_cur
    if price_currency is not None:
        c_low = str(price_currency).strip().lower()
        c_alias = {"d": "divine", "div": "divine", "c": "chaos", "e": "exalted", "ex": "exalted"}
        explicit = c_alias.get(c_low, c_low)
        if explicit not in VALID_PRICE_CURRENCIES:
            raise ValueError(
                f"Invalid price_currency {price_currency!r}; "
                f"expected one of {sorted(VALID_PRICE_CURRENCIES)}"
            )
        if eff_cur and eff_cur != explicit:
            raise ValueError(
                f"Conflicting price currency ({eff_cur}) and price_currency ({explicit})."
            )
        eff_cur = explicit

    if min_amt is not None and max_amt is not None and min_amt > max_amt:
        raise ValueError(f"min_price ({min_price!r}) cannot exceed max_price ({max_price!r}).")

    if min_amt is None and max_amt is None:
        return None, None, eff_cur

    if eff_cur is None or eff_cur in ("exalted", "exalted_divine"):
        unit_rate = 1.0
    else:
        found = rates_map.get(eff_cur)
        if found is None or found <= 0:
            raise ValueError(
                f"Cannot convert price bound ({eff_cur!r}) to Exalted: "
                "missing currency conversion rate."
            )
        unit_rate = float(found)

    min_ex = round(min_amt * unit_rate, 4) if min_amt is not None else None
    max_ex = round(max_amt * unit_rate, 4) if max_amt is not None else None
    return min_ex, max_ex, eff_cur


def curate_shopping_list(
    shopping_list: Sequence[Mapping[str, Any]],
    *,
    include_semi_finished: bool = False,
    build_profile: BuildSemanticProfile | None = None,
    build_archetype: Mapping[str, Any] | None = None,
    equipped_item: ParsedItem | Mapping[str, Any] | str | None = None,
    allow_degraded_gems: bool = False,
    clean_gem_price_ex: float | None = None,
    gcp_price_ex: float | None = None,
    league: str = DEFAULT_LEAGUE,
    top_k: int = 3,
    securable_only: bool = True,
    status: str | None = None,
    from_build: str | None = None,
    build_service: BuildService | None = None,
    build_slot: str | None = None,
    pob_objective: str | None = None,
    currency_rates: Mapping[str, float] | None = None,
    divine_exalted: float | None = None,
    trade2_client: Trade2Client | None = None,
    exclude_mods: Sequence[Any] | str | None = None,
    exclude_bases: Sequence[str] | str | None = None,
    require_any_stat: Sequence[str] | str | None = None,
    zero_dead_mods: bool = False,
    verify_pins: bool = False,
    joint_cart: bool = False,
    socket_budget_ex: float | None = None,
    cart_evaluator: CartEvaluator | None = None,
    socket_price_fn: Callable[[str], float | None] | None = None,
) -> CuratedShoppingListReport:
    """Evaluate a multi-slot Softcore Trade shopping list, curating Top-K picks per slot.

    Filter kwargs are defaults for specs that omit them. `joint_cart` equips every slot's
    lead together in a scratch PoB2 slot (swapping to #2/#3 picks until res/attributes/Spirit
    hold) and plans a safe equip order; `socket_budget_ex` ranks Runes / Soul Cores for open
    sockets (per-unit cap); `verify_pins` proves each displayed buy link matches one listing.
    Live shopping without an injected client owns one Trade2 client for searches and pins.
    """
    if (
        trade2_client is None
        and get_game_realm() != GameRealm.CN
        and any(
            isinstance(spec, Mapping) and "raw_entries" not in spec and "listings" not in spec
            for spec in shopping_list
        )
    ):
        call_args = dict(locals())
        with Trade2Client() as owned_client:
            return curate_shopping_list(**{**call_args, "trade2_client": owned_client})
    if not shopping_list:
        raise ValueError("Provide at least one slot/item entry in shopping_list.")
    equipped_item = _validate_curation_inputs(build_archetype, equipped_item)
    for idx, spec in enumerate(shopping_list, start=1):
        if not isinstance(spec, Mapping):
            raise ValueError(f"shopping_list entry #{idx} must be an object/dict.")
        _validate_curation_inputs(spec.get("build_archetype"), spec.get("equipped_item"))
    if top_k < 1:
        raise ValueError("top_k must be at least 1.")

    if status is not None:
        default_status = status.strip().lower()
        if default_status not in VALID_STATUS_OPTIONS:
            raise ValueError(
                f"Invalid status {status!r}; expected one of {sorted(VALID_STATUS_OPTIONS)}"
            )
        default_securable = default_status == "securable"
    else:
        default_status = "securable" if securable_only else "available"
        default_securable = bool(securable_only)

    # An injected cart backend owns the build. Slots can still opt into a
    # separate build or supply their own per-listing evaluator.
    if cart_evaluator is not None and (joint_cart or socket_budget_ex is not None):
        from_build = None
    norm_league = normalize_league_name(league)
    rates_map, div_rate, rate_source, fallback_slugs = _resolve_currency_rates_with_provenance(
        norm_league,
        currency_rates=currency_rates,
        divine_exalted=divine_exalted,
        trade2_client=trade2_client,
        allow_live=trade2_client is not None and currency_rates is None and divine_exalted is None,
    )

    slot_results: list[ShoppingListSlotResult] = []
    slot_requested_top_k: list[int] = []
    slot_candidate_pools: list[list[CuratedValuePick]] = []
    slot_equip_slots: list[str | None] = []
    slot_categories: list[str | None] = []
    slot_cart_candidates: list[list[CuratedValuePick]] = []
    report_warnings: list[str] = []
    if rate_source == "fallback":
        report_warnings.append(_format_fallback_currency_warning(norm_league, rates_map))
    rate_limited_retry_after: int | None = None
    n_total_slots = len(shopping_list)

    for idx, raw_spec in enumerate(shopping_list, start=1):
        spec = dict(raw_spec)
        explicit_slot_raw = spec.get("slot") or spec.get("equip_slot")
        explicit_slot = str(explicit_slot_raw).strip() if explicit_slot_raw else None
        slot_name = str(
            explicit_slot
            or spec.get("unique_name")
            or spec.get("unique")
            or spec.get("base_type")
            or spec.get("base")
            or spec.get("category")
            or f"Slot {idx}"
        ).strip()
        slot_top_k = int(spec.get("max_picks", spec.get("top_k", top_k)))
        if slot_top_k < 1:
            raise ValueError(f"shopping_list entry #{idx} top_k must be at least 1.")
        # Collect enough distinct candidates per slot so global distinct-listing assignment
        # never loses a feasible bundle due to greedy per-slot reservation.
        pool_top_k = max(slot_top_k, min(n_total_slots, 10))

        if spec.get("status") is not None:
            slot_status = str(spec["status"]).strip().lower()
            if slot_status not in VALID_STATUS_OPTIONS:
                raise ValueError(
                    f"Invalid status {spec['status']!r}; "
                    f"expected one of {sorted(VALID_STATUS_OPTIONS)}"
                )
            slot_sec = slot_status == "securable"
        elif "securable_only" in spec and spec["securable_only"] is not None:
            slot_sec = bool(spec["securable_only"])
            slot_status = "securable" if slot_sec else "available"
        else:
            slot_status = default_status
            slot_sec = default_securable

        u_name = spec.get("unique_name") or spec.get("unique")
        b_type = spec.get("base_type") or spec.get("base")
        cat = spec.get("category") or _resolve_known_trade_category(explicit_slot)
        weights = spec.get("weighted_stats") or spec.get("stat_weights") or spec.get("weights")
        max_p = spec.get("max_price")
        if max_p is None and spec.get("max_price_exalted") is not None:
            max_p = float(spec["max_price_exalted"])
        min_p = spec.get("min_price")

        slot_filters: dict[str, Any] = {
            "build_profile": build_profile,
            "build_archetype": spec.get("build_archetype", build_archetype),
            "equipped_item": spec.get("equipped_item", equipped_item),
            "allow_degraded_gems": spec.get("allow_degraded_gems", allow_degraded_gems),
            "clean_gem_price_ex": spec.get("clean_gem_price_ex", clean_gem_price_ex),
            "gcp_price_ex": spec.get("gcp_price_ex", gcp_price_ex),
            "exclude_mods": spec.get("exclude_mods", exclude_mods),
            "exclude_bases": spec.get("exclude_bases", exclude_bases),
            "require_any_stat": spec.get("require_any_stat", require_any_stat),
            "zero_dead_mods": bool(spec.get("zero_dead_mods", zero_dead_mods)),
        }
        slot_max_level = spec.get("max_level", spec.get("max_req_level"))
        slot_equip = (
            _normalize_pob_equip_slot(spec.get("equip_slot"))
            or spec.get("equip_slot")
            or _normalize_pob_equip_slot(explicit_slot)
            or _pob_slot_for_category(
                _resolve_known_trade_category(explicit_slot) or _resolve_known_trade_category(cat)
            )
        )

        min_budget_ex, budget_ex, _shared_cur = _resolve_price_bounds_exalted(
            min_p,
            max_p,
            price_currency=spec.get("price_currency"),
            rates_map=rates_map,
        )

        slot_extra_kwargs: dict[str, Any] = {}
        if isinstance(spec.get("extra_link_kwargs"), Mapping):
            slot_extra_kwargs.update(spec["extra_link_kwargs"])
        for extra_k in _SPEC_EXTRA_LINK_KEYS:
            if extra_k in spec and spec[extra_k] is not None:
                slot_extra_kwargs[extra_k] = spec[extra_k]

        if "raw_entries" in spec or "listings" in spec:
            sub = curate_value_picks(
                raw_entries=spec.get("raw_entries"),
                listings=spec.get("listings"),
                league=norm_league,
                stat_weights=weights,
                unique_name=u_name,
                category=cat,
                slot=explicit_slot or slot_name,
                target_label=spec.get("label") or u_name or b_type or slot_name,
                securable_only=slot_sec,
                status=slot_status,
                max_price_exalted=budget_ex,
                min_price_exalted=min_budget_ex,
                min_quality=spec.get("min_quality"),
                max_quality=slot_extra_kwargs.get("max_quality"),
                corrupted=spec.get("corrupted"),
                max_level=slot_max_level,
                top_k=pool_top_k,
                currency_rates=rates_map,
                divine_exalted=div_rate,
                fallback_search_url=spec.get("fallback_search_url"),
                total_market_matches=spec.get("total_market_matches"),
                inexact=spec.get("inexact", False),
                exclude_stats=spec.get("exclude_stats"),
                base_query=spec.get("base_query"),
                build_xml=spec.get("build_xml") or from_build,
                build_service=build_service,
                build_slot=spec.get("build_slot") or build_slot,
                equip_slot=slot_equip,
                pob_objective=spec.get("pob_objective") or pob_objective,
                pob_eval_fn=spec.get("pob_eval_fn"),
                allow_live_rate_lookup=False,
                currency_rate_source=rate_source,
                fallback_currency_slugs=fallback_slugs,
                trade2_client=None,
                include_cart_candidates=joint_cart,
                **slot_filters,
            )
        elif rate_limited_retry_after is not None:
            from poe2brain.trade.link_builder import build_trade_link

            offline_link = build_trade_link(
                preset=spec.get("preset"),
                category=cat,
                slot=explicit_slot,
                base_type=b_type,
                unique_name=u_name,
                rarity=spec.get("rarity"),
                stats=[spec["stats"]] if isinstance(spec.get("stats"), str) else spec.get("stats"),
                any_stats=(
                    [spec["any_stats"]]
                    if isinstance(spec.get("any_stats"), str)
                    else spec.get("any_stats")
                ),
                min_any_match=spec.get("min_any_match"),
                weighted_stats=weights,
                min_weight=spec.get("min_weight"),
                max_weight=spec.get("max_weight"),
                exclude_stats=(
                    [spec["exclude_stats"]]
                    if isinstance(spec.get("exclude_stats"), str)
                    else spec.get("exclude_stats")
                ),
                min_price=min_p,
                max_price=max_p,
                price_currency=spec.get("price_currency"),
                max_gold_fee=spec.get("max_gold_fee"),
                status=slot_status,
                corrupted=spec.get("corrupted"),
                min_ilvl=spec.get("min_ilvl"),
                max_level=slot_max_level,
                min_quality=spec.get("min_quality"),
                min_dps=spec.get("min_dps"),
                min_pdps=spec.get("min_pdps"),
                min_edps=spec.get("min_edps"),
                min_ar=spec.get("min_ar"),
                min_ev=spec.get("min_ev"),
                min_es=spec.get("min_es"),
                min_spirit=spec.get("min_spirit"),
                min_sockets=spec.get("min_sockets"),
                gem_level=spec.get("gem_level"),
                min_gem_level=spec.get("min_gem_level"),
                gem_sockets=spec.get("gem_sockets"),
                min_gem_sockets=spec.get("min_gem_sockets"),
                from_build=spec.get("from_build") or from_build,
                league=norm_league,
                live=False,
                **slot_extra_kwargs,
            )
            sub = CuratedValuePicksReport(
                target_label=spec.get("label") or u_name or b_type or slot_name,
                slot=explicit_slot or slot_name,
                category=offline_link.category or cat,
                unique_name=u_name,
                top_k=slot_top_k,
                fallback_search_url=offline_link.prefilled_url,
                retry_after_seconds=rate_limited_retry_after,
                market_summary=CuratedMarketSummary(
                    league=norm_league,
                    scoring_basis="offline_fallback",
                ),
                top_picks=[],
                warnings=[
                    *offline_link.warnings,
                    f"Skipped live Trade2 search due to active rate limit "
                    f"(wait {rate_limited_retry_after}s before retrying or opening links).",
                ],
            )
        else:
            sub = search_and_curate_picks(
                include_semi_finished=spec.get("include_semi_finished", include_semi_finished),
                league=norm_league,
                slot=explicit_slot,
                equip_slot=slot_equip,
                category=cat,
                base_type=b_type,
                unique_name=u_name,
                rarity=spec.get("rarity"),
                preset=spec.get("preset"),
                stats=spec.get("stats"),
                any_stats=spec.get("any_stats"),
                min_any_match=spec.get("min_any_match"),
                weighted_stats=weights,
                min_weight=spec.get("min_weight"),
                max_weight=spec.get("max_weight"),
                exclude_stats=spec.get("exclude_stats"),
                min_price=min_p,
                max_price=max_p,
                price_currency=spec.get("price_currency"),
                max_gold_fee=spec.get("max_gold_fee"),
                securable_only=slot_sec,
                status=slot_status,
                corrupted=spec.get("corrupted"),
                min_ilvl=spec.get("min_ilvl"),
                max_level=slot_max_level,
                min_quality=spec.get("min_quality"),
                min_dps=spec.get("min_dps"),
                min_pdps=spec.get("min_pdps"),
                min_edps=spec.get("min_edps"),
                min_ar=spec.get("min_ar"),
                min_ev=spec.get("min_ev"),
                min_es=spec.get("min_es"),
                min_spirit=spec.get("min_spirit"),
                min_sockets=spec.get("min_sockets"),
                gem_level=spec.get("gem_level"),
                min_gem_level=spec.get("min_gem_level"),
                gem_sockets=spec.get("gem_sockets"),
                min_gem_sockets=spec.get("min_gem_sockets"),
                from_build=spec.get("from_build") or from_build,
                build_service=build_service,
                build_slot=spec.get("build_slot") or build_slot,
                pob_objective=spec.get("pob_objective") or pob_objective,
                top_k=pool_top_k,
                trade2_client=trade2_client,
                extra_link_kwargs=slot_extra_kwargs or None,
                include_cart_candidates=joint_cart,
                **slot_filters,
            )

        if sub.retry_after_seconds:
            rate_limited_retry_after = max(
                rate_limited_retry_after or 0, int(sub.retry_after_seconds)
            )

        if not sub.top_picks:
            report_warnings.append(f"No eligible curated picks found for {slot_name!r}.")

        slot_requested_top_k.append(slot_top_k)
        slot_candidate_pools.append(list(sub.top_picks))
        slot_equip_slots.append(slot_equip)
        slot_categories.append(sub.category)
        slot_cart_candidates.append(list(sub.cart_candidates))
        slot_results.append(
            ShoppingListSlotResult(
                slot=slot_name,
                target_label=sub.target_label,
                craft_vs_buy=sub.craft_vs_buy,
                budget_ex=budget_ex,
                fallback_search_url=sub.fallback_search_url,
                retry_after_seconds=sub.retry_after_seconds,
                market_summary=sub.market_summary,
                top_picks=list(sub.top_picks[:slot_top_k]),
                warnings=sub.warnings,
            )
        )

    # Select globally distinct leads across all slots before finalizing displayed top_picks
    # and bundle totals, so a shared top listing never starves a single-option sibling slot.
    assigned_best = _solve_distinct_assignment(
        slot_candidate_pools,
        cost_fn=lambda p: (
            (100.0 - float(p.value_score)) + 1e-6 * float(p.effective_total_cost_ex or p.price_ex)
        ),
    )
    best_ex: float | None = None
    bud_ex: float | None = None
    if assigned_best is not None:
        for s_idx, (pool, req_k, lead_pick) in enumerate(
            zip(slot_candidate_pools, slot_requested_top_k, assigned_best, strict=True)
        ):
            reordered = [lead_pick, *(p for p in pool if p is not lead_pick)][:req_k]
            slot_results[s_idx].top_picks = [
                p.model_copy(update={"rank": rank_idx})
                for rank_idx, p in enumerate(reordered, start=1)
            ]
        best_ex = round(sum(p.effective_total_cost_ex or p.price_ex for p in assigned_best), 4)
        bud_ex = _min_distinct_bundle_cost(slot_results)
    elif slot_results and all(slot_candidate_pools):
        report_warnings.append(
            "No complete distinct-listing bundle assignment exists across all shopping-list slots."
        )

    joint_report: JointCartReport | None = None
    equip_warnings: list[str] = []
    socket_recs: list[SocketableRecommendation] = []
    if (joint_cart or socket_budget_ex is not None) and not (
        cart_evaluator is not None or from_build or build_service is not None
    ):
        report_warnings.append(
            "Joint cart / socketable PoB2 simulation needs from_build or a build_service; skipped."
        )
    elif joint_cart or socket_budget_ex is not None:
        with ExitStack() as stack:
            evaluator = cart_evaluator or stack.enter_context(
                pob_cart_session(
                    build_service=build_service,
                    build_xml=from_build,
                    build_slot=build_slot or "main",
                )
            )
            cart_picks: list[CuratedValuePick | None] = [
                res.top_picks[0] if res.top_picks else None for res in slot_results
            ]
            if joint_cart:
                cart_idx: list[int] = []
                not_simulated: list[str] = []
                for i, (eq, pick) in enumerate(zip(slot_equip_slots, cart_picks, strict=True)):
                    if pick is None and not slot_cart_candidates[i]:
                        continue
                    if not eq:
                        not_simulated.append(
                            f"{slot_results[i].slot} (ambiguous PoB2 slot; pass slot or "
                            "equip_slot, e.g. 'Ring 2')"
                        )
                    elif eq.endswith(" Swap"):
                        not_simulated.append(f"{slot_results[i].slot} ({eq}: inactive set)")
                    elif any(slot_equip_slots[j] == eq for j in cart_idx):
                        not_simulated.append(
                            f"{slot_results[i].slot} (duplicate PoB2 target {eq}; pass a "
                            "distinct equip_slot)"
                        )
                    else:
                        cart_idx.append(i)
                joint_report, equip_warnings, chosen = solve_joint_cart(
                    [
                        CartSlot(
                            slot=slot_results[i].slot,
                            equip_slot=str(slot_equip_slots[i]),
                            picks=_joint_alternatives(
                                [*slot_results[i].top_picks[:1], *slot_candidate_pools[i]],
                                slot_cart_candidates[i],
                            ),
                        )
                        for i in cart_idx
                    ],
                    evaluator,
                    reserved_ids=frozenset(
                        p.listing_id
                        for k, p in enumerate(cart_picks)
                        if p is not None and k not in cart_idx
                    ),
                )
                joint_report.skipped_slots.extend(not_simulated)
                promoted = False
                for i, pick in zip(cart_idx, chosen, strict=True):
                    lead = cart_picks[i]
                    if pick is None or (lead is not None and pick.listing_id == lead.listing_id):
                        continue
                    if not pick.standalone_compatible and not joint_report.feasible:
                        continue
                    pick = next(
                        p
                        for p in [*slot_candidate_pools[i], *slot_cart_candidates[i]]
                        if p.listing_id == pick.listing_id
                    )
                    pool = [
                        pick,
                        *(p for p in slot_candidate_pools[i] if p.listing_id != pick.listing_id),
                    ]
                    slot_results[i].top_picks = [
                        p.model_copy(update={"rank": r})
                        for r, p in enumerate(pool[: slot_requested_top_k[i]], start=1)
                    ]
                    cart_picks[i] = slot_results[i].top_picks[0]
                    promoted = True
                if promoted:
                    leads = [p for p in cart_picks if p is not None]
                    best_ex = (
                        round(sum(p.effective_total_cost_ex or p.price_ex for p in leads), 4)
                        if len({p.listing_id for p in leads}) == len(cart_picks)
                        else None
                    )
            if socket_budget_ex is not None:
                char_level = (evaluator.measure([]).get("character") or {}).get("level")
                if socket_price_fn is None:
                    socket_price_fn = stack.enter_context(economy_price_fn(norm_league))
                socket_recs = recommend_socketables(
                    [
                        {
                            "slot": slot_results[i].slot,
                            "equip_slot": slot_equip_slots[i],
                            "label": pick.label,
                            "item_text": pick.pob_item_text,
                            "trade_category": slot_categories[i],
                        }
                        for i, pick in enumerate(cart_picks)
                        if pick is not None and pick.pob_item_text and slot_equip_slots[i]
                    ],
                    evaluator=evaluator,
                    max_unit_price_ex=float(socket_budget_ex),
                    price_fn=socket_price_fn,
                    character_level=char_level if isinstance(char_level, int) else None,
                )
        if cleanup_warning := getattr(evaluator, "cleanup_warning", None):
            report_warnings.append(cleanup_warning)

    if verify_pins and trade2_client is None:
        report_warnings.append(
            "Buy-link pin verification skipped: offline shopping list has no Trade2 client."
        )
    elif verify_pins and rate_limited_retry_after is not None:
        report_warnings.append(
            f"Buy-link pin verification skipped: Trade2 rate limit active "
            f"(wait {rate_limited_retry_after}s)."
        )
    elif verify_pins and trade2_client is not None:
        for s_idx, res in enumerate(slot_results):
            res.top_picks, pin_warnings, pin_retry = verify_pinned_buy_links(
                res.top_picks, trade2_client=trade2_client, league=norm_league
            )
            res.warnings.extend(pin_warnings)
            if pin_retry is not None:
                res.retry_after_seconds = max(res.retry_after_seconds or 0, pin_retry)
                rate_limited_retry_after = max(rate_limited_retry_after or 0, pin_retry)
                report_warnings.append(
                    f"Buy-link pin verification rate-limited (wait {pin_retry}s); "
                    f"{len(slot_results) - s_idx - 1} later slot(s) left unverified."
                )
                break

    best_div = (
        round(best_ex / div_rate, 4)
        if (best_ex is not None and div_rate is not None and div_rate > 0)
        else None
    )

    return CuratedShoppingListReport(
        league=norm_league,
        top_k_per_slot=top_k,
        total_slots=len(slot_results),
        estimated_best_bundle_ex=best_ex,
        estimated_budget_bundle_ex=bud_ex,
        estimated_best_bundle_div=best_div,
        retry_after_seconds=rate_limited_retry_after,
        slots=slot_results,
        joint_cart=joint_report,
        equip_order_warnings=equip_warnings,
        socketables=socket_recs,
        warnings=report_warnings,
    )


def curate_from_live_upgrade_report(
    report: LiveSlotUpgradeReport,
    *,
    top_k: int = 3,
    divine_exalted: float | None = None,
) -> CuratedValuePicksReport:
    """Curate Top-K best stat/PoB-gain-per-Ex picks from an evaluated `LiveSlotUpgradeReport`."""
    candidates = list(report.candidates)
    listings = [c.listing for c in candidates]
    by_id: dict[str, dict[str, Any]] = {}
    for cand in candidates:
        diff = cand.upgrade_diff
        top_steps = list(cand.top_off_applied)
        top_cost = cand.top_off_cost_exalted
        if cand.finishing_plan:
            top_steps = [*cand.finishing_plan["omens"], cand.finishing_plan["lever"]]
            top_cost = cand.finishing_plan["expected_finish_exalted"]
        eff_cost = cand.effective_total_cost_exalted
        if top_steps and eff_cost is None:
            eff_cost = cand.listing.price_exalted + float(top_cost)
        by_id[cand.listing.listing_id] = {
            "id": cand.listing.listing_id,
            "ok": True,
            "is_brick": diff.is_brick,
            "warnings": list(diff.warnings),
            "top_off_applied": top_steps,
            "top_off_cost_exalted": top_cost,
            "effective_total_cost_exalted": eff_cost,
            "pctChange": {
                "EffectiveDPS": diff.full_dps_pct,
                "FullDPS": diff.full_dps_pct,
                "TotalDPS": diff.total_dps_pct,
                "TotalEHP": diff.total_ehp_pct,
            },
            "delta": {
                "EffectiveDPS": diff.full_dps_delta,
                "FullDPS": diff.full_dps_delta,
                "TotalEHP": diff.total_ehp_delta,
            },
        }

    slot_weights = report.slot_weights
    base_q = slot_weights.trade2_weighted_filter or None
    curated = curate_value_picks(
        listings=listings,
        league=report.league,
        stat_weights=slot_weights,
        slot=report.equipment_slot,
        target_label=report.equipment_slot or "Slot Upgrades",
        securable_only=report.securable_only,
        max_price_exalted=report.max_price_exalted,
        top_k=top_k,
        divine_exalted=divine_exalted,
        fallback_search_url=report.trade_url,
        total_market_matches=report.total_market_matches,
        base_query=base_q,
        equip_slot=report.equipment_slot,
        pob_objective=report.metric,
        pob_eval_fn=lambda _items: by_id,
    )
    curated.craft_vs_buy = report.craft_vs_buy
    plans = {c.listing.listing_id: c.finishing_plan for c in candidates if c.finishing_plan}
    for pick in curated.top_picks:
        pick.finishing_plan = plans.get(pick.listing_id)
    return curated


__all__ = [
    "CuratedMarketSummary",
    "CuratedPickRole",
    "CuratedShoppingListReport",
    "CuratedValuePick",
    "CuratedValuePicksReport",
    "FALLBACK_CURRENCY_RATES_EX",
    "ShoppingListSlotResult",
    "curate_from_live_upgrade_report",
    "curate_shopping_list",
    "curate_value_picks",
    "default_pob_objective",
    "resolve_currency_rates_ex",
    "resolve_pob_objective",
    "search_and_curate_picks",
    "verify_pinned_buy_link",
    "verify_pinned_buy_links",
]
