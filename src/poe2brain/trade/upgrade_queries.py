# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from copy import deepcopy
from typing import TYPE_CHECKING, Any

import httpx

from poe2brain.http import TradeRateLimited
from poe2brain.models.builds import SlotStatWeights, StatWeightEntry
from poe2brain.models.items import ModDomain, ParsedItem
from poe2brain.models.trade import CraftVsBuyVerdict, TradeListing
from poe2brain.trade.item_parser import base_equipment_profile
from poe2brain.trade.link_builder import SORT_PRESETS, build_weighted_sum_trade_query
from poe2brain.trade.ranking import budget_sort, price_filter, search_budget
from poe2brain.trade.trade2_client import (
    TRADE2_MAX_FETCH_BATCH,
    Trade2Client,
    TradeSearchResponse,
    with_trade_status,
)

if TYPE_CHECKING:
    from poe2brain.pob.profile import BuildSemanticProfile

__all__ = [
    "build_weighted_sum_trade_query",
    "compare_unfinished_upgrades",
    "converge_weighted_trade_query",
    "search_upgrade_listings",
    "targeted_upgrade_queries",
]


def upgrade_sort(query: dict[str, Any], sort: str) -> dict[str, str]:
    if sort not in SORT_PRESETS:
        raise ValueError(f"Unknown sort {sort!r}. Expected one of {sorted(SORT_PRESETS)}")
    if sort == "weight_desc":
        # Anonymous Trade2 accepts the leading PoB stat, not a weighted sum.
        for group in query["stats"]:
            if group["type"] == "weight":
                return dict(SORT_PRESETS[sort])
            if group["type"] == "count" and group["filters"]:
                return {"stat." + group["filters"][0]["id"]: "desc"}
        raise ValueError("weight_desc requires a weighted search or PoB stat weights")
    return dict(SORT_PRESETS[sort])


def slot_power_sort(
    query: dict[str, Any], metric: str, equipped_pdps: float | None
) -> dict[str, str]:
    """Select a public sort before sampling. PoB performs the final comparison."""
    if price_filter(query).get("max") is None:
        return {"price": "asc"}
    filters = query["filters"]
    category = filters["type_filters"]["filters"]["category"]["option"]
    groups = query["stats"]
    if metric != "TotalEHP":
        equipment = filters.get("equipment_filters", {}).get("filters", {})
        for key in ("edps", "dps", "pdps"):
            if "min" in equipment.get(key, {}):
                return {key: "desc"}
        if category in ("weapon.bow", "weapon.crossbow"):
            return {"pdps": "desc"}
        if (
            equipped_pdps
            and groups
            and groups[0]["filters"][0]["id"]
            in {"explicit.stat_1509134228", "explicit.stat_1940865751"}
        ):
            return {"pdps": "desc"}
        if category.startswith("weapon.") and category not in {
            "weapon.wand",
            "weapon.staff",
            "weapon.sceptre",
        }:
            return {"dps": "desc"}
    if groups:
        return upgrade_sort(query, "weight_desc")
    return budget_sort(query)


def _minimum_roll(stat: StatWeightEntry, fraction: float) -> float:
    assert stat.roll_min is not None and stat.roll_max is not None
    return min(stat.roll_max, math.ceil(stat.roll_min + (stat.roll_max - stat.roll_min) * fraction))


def targeted_upgrade_queries(
    weights: SlotStatWeights, *, resistance_floors: dict[str, int] | None = None
) -> list[tuple[str, dict[str, Any]]]:
    """Search for high rolls and for mid rolls paired with the build's other needs."""
    # PoB2 orders weights by measured gain at the slot's typical roll, across stat units.
    stats = [
        stat
        for stat in weights.weights
        if stat.weight > 0
        and stat.roll_min is not None
        and stat.roll_max is not None
        and stat.roll_max > 0
    ]
    if not stats:
        return []
    template = dict(weights.trade2_weighted_filter)
    template["query"] = with_trade_status(template["query"])
    anchor = stats[0]
    resistance_filters = [
        {"id": f"pseudo.pseudo_total_{element}_resistance", "value": {"min": amount}}
        for element, amount in (resistance_floors or {}).items()
    ]
    levels = [s for s in stats if "to Level of all" in s.stat_label]
    companion = next((s for s in stats[1:] if anchor not in levels or s not in levels), None)
    queries = []
    strategies = []
    if (
        weights.equipped_physical_dps
        and weights.objective != "TotalEHP"
        and anchor.stat_id in {"explicit.stat_1509134228", "explicit.stat_1940865751"}
    ):
        payload = deepcopy(template)
        equipment = payload["query"]["filters"].setdefault("equipment_filters", {"filters": {}})
        pdps = equipment["filters"].setdefault("pdps", {})
        pdps["min"] = max(round(weights.equipped_physical_dps, 1), pdps.get("min", 0))
        if pdps["min"] <= pdps.get("max", math.inf):
            payload["query"]["stats"] = []
            payload["sort"] = (
                {"pdps": "desc"}
                if price_filter(payload["query"]).get("max") is not None
                else {"price": "asc"}
            )
            queries.append(("physical_dps", payload))
    else:
        strategies.append(("high_impact_affix", 0.75, None))
    if resistance_filters or companion:
        strategy = "resistance_preserving" if resistance_filters else "paired_affixes"
        strategies.append((strategy, 0.5, companion))

    for strategy, fraction, secondary in strategies:
        groups: list[dict[str, Any]] = []
        required_filters = []
        for stat, roll_fraction in ((anchor, fraction), (secondary, 0.25)):
            if stat is None:
                continue
            minimum = _minimum_roll(stat, roll_fraction)
            alternatives = [{"id": stat.stat_id, "value": {"min": minimum}}]
            # A projectile spell can use either level affix, even when a
            # higher spell damage roll makes levels the secondary filter.
            if stat in levels:
                for level in levels:
                    if level is stat:
                        continue
                    required = math.ceil(minimum * (stat.weight / level.weight))
                    if level.roll_max is not None and required <= level.roll_max:
                        alternatives.append({"id": level.stat_id, "value": {"min": required}})
            if len(alternatives) > 1:
                groups.append({"type": "count", "value": {"min": 1}, "filters": alternatives})
            else:
                required_filters.extend(alternatives)
        if strategy == "resistance_preserving":
            required_filters.extend(resistance_filters)
        if required_filters:
            groups.append({"type": "and", "filters": required_filters})
        payload = deepcopy(template)
        payload["query"]["stats"] = groups
        payload["sort"] = (
            {"stat." + anchor.stat_id: "desc"}
            if price_filter(payload["query"]).get("max") is not None
            else {"price": "asc"}
        )
        queries.append((strategy, payload))
    return queries


def search_upgrade_listings(
    trade: Trade2Client,
    queries: list[tuple[str, dict[str, Any]]],
    *,
    league: str,
    securable_only: bool,
    both_price_ends: bool = False,
    fetch_limit: int = TRADE2_MAX_FETCH_BATCH,
) -> tuple[
    list[tuple[str, dict[str, str], TradeSearchResponse]], dict[str, str], list[TradeListing], int
]:
    """Fetch each sampled listing once and retain the search URL that found it."""
    strategy, broad_query = queries[0]
    groups = broad_query["query"].get("stats", [])
    primary = broad_query["sort"]
    if (
        strategy == "broad"
        and price_filter(broad_query["query"]).get("max") is not None
        and groups
        and groups[0]["type"] in ("count", "weight")
        and next(iter(primary)).startswith(("stat.", "statgroup."))
    ):
        first, broad_query = search_budget(
            trade, broad_query, league=league, securable_only=securable_only
        )
        primary = broad_query["sort"]
    else:
        first = trade.search(
            broad_query, league=league, securable_only=securable_only, sort=primary
        )
    pages = [(strategy, primary, first)]
    if both_price_ends and (first.inexact or first.total > min(fetch_limit, len(first.result))):
        other = {"price": "desc" if primary == {"price": "asc"} else "asc"}
        last = trade.search(broad_query, league=league, securable_only=securable_only, sort=other)
        pages.append((strategy, other, last))
    url_by_id = {}
    per_page = max(1, fetch_limit // len(pages))
    for _, order, page in pages:
        ids = page.result[:per_page]
        if both_price_ends and "price" in order and per_page > 1 and len(page.result) > per_page:
            ids = [
                page.result[round(i * (len(page.result) - 1) / (per_page - 1))]
                for i in range(per_page)
            ]
        url_by_id.update(dict.fromkeys(ids, page.trade_url))
    for strategy, query in queries[1:]:
        page = trade.search(query, league=league, securable_only=securable_only, sort=query["sort"])
        pages.append((strategy, query["sort"], page))
        url_by_id.update(dict.fromkeys(page.result[:TRADE2_MAX_FETCH_BATCH], page.trade_url))
    raw = trade.fetch(list(url_by_id), browser_url=first.trade_url) if url_by_id else []
    listings = trade.parse_listings(raw, league=league) if raw else []
    return pages, url_by_id, listings, len(raw)


def _open_affix_queries(
    payload: dict[str, Any],
    labels: dict[str, str],
    *,
    include_semi_finished: bool = True,
    currency_rates: dict[str, float] | None = None,
) -> Iterator[tuple[dict[str, Any], str, dict[str, float], str, set[str]]]:
    """Replace exactly one explicit requirement, keeping other groups and price limits."""
    from poe2brain.crafting.auto_target import _normalize_pattern
    from poe2brain.knowledge.regex.catalog import get_mod_catalog
    from poe2brain.trade.link_builder import (
        _TRADE_CAT_TO_MOD_SLUGS,
        affix_filter,
        exalted_price_bounds,
        semi_finished_filters,
    )

    # A complete item's scoring group must not require the affix we intend to craft.
    payload = deepcopy(payload)
    query = payload["query"] = with_trade_status(payload["query"])
    price = price_filter(query)
    if "option" in price:
        if currency_rates is None:
            from poe2brain.trade.value_picks import resolve_currency_rates_ex

            currency_rates, _, _ = resolve_currency_rates_ex()
        exalted_price_bounds(price, currency_rates)
    query["stats"] = [g for g in query["stats"] if g["type"] != "weight"]
    category = (
        query.get("filters", {})
        .get("type_filters", {})
        .get("filters", {})
        .get("category", {})
        .get("option")
    )
    if not category:
        return
    prefixes = tuple(
        slug
        for key, slugs in _TRADE_CAT_TO_MOD_SLUGS.items()
        if key == category or key.startswith(category + ".")
        for slug in slugs
    )
    catalog = get_mod_catalog()

    pools: dict[str, dict[str, set[str]]] = {}
    for slug in catalog.all_slugs:
        if slug.startswith(prefixes):
            for row in catalog.by_slug[slug]:
                source = "perfect_essence" if row.is_alloy else row.source_pool
                if source in ("normal", "essence", "perfect_essence", "desecrated"):
                    pattern = _normalize_pattern(row.stat_text)
                    pools.setdefault(pattern, {}).setdefault(row.affix_side, set()).add(source)

    for index, group in enumerate(query["stats"]):
        alternative = (
            group["type"] == "count" and group["value"] == {"min": 1} and len(group["filters"]) > 1
        )
        if group["type"] != "and" and not alternative:
            continue
        for pos, target in enumerate(group["filters"]):
            tid = target["id"]
            if not tid.startswith(("explicit.", "desecrated.")) or tid not in labels:
                continue
            label = labels[tid]
            desecrated = tid.startswith("desecrated.")
            matches = pools.get(_normalize_pattern(label), {})
            if not include_semi_finished and len(matches) != 1:
                continue
            for side, sources in matches.items():
                if desecrated:
                    if not include_semi_finished or "desecrated" not in sources:
                        continue
                    sources = {"desecrated"}
                opposite = "suffix" if side == "prefix" else "prefix"
                body = deepcopy(payload)
                relaxed = body["query"]
                if alternative:
                    relaxed["stats"][index] = {"type": "and", "filters": []}
                    missing = [{"id": f["id"]} for f in group["filters"]]
                else:
                    relaxed["stats"][index]["filters"].pop(pos)
                    missing = [{"id": tid}]
                retained = {
                    _normalize_pattern(labels.get(f["id"], f["id"]))
                    for g in relaxed["stats"]
                    if g["type"] != "not"
                    for f in g["filters"]
                }
                semi_finished_filters(relaxed["filters"])
                body["sort"] = {"price": "asc"}
                variants = []
                if not include_semi_finished:
                    if len(relaxed["stats"]) < 3:
                        relaxed["stats"].append({"type": "not", "filters": missing})
                    variants.append((None, [affix_filter(side)]))
                else:
                    if "normal" in sources:
                        variants.append(("rare", [affix_filter(side)]))
                    if "essence" in sources:
                        variants.append(
                            (
                                "magic",
                                [affix_filter("prefix", "1..1"), affix_filter("suffix", "1..1")],
                            )
                        )
                    if "perfect_essence" in sources:
                        variants.append(("rare", [affix_filter(side, "1..1")]))
                        variants.append(
                            ("rare", [affix_filter(opposite, "1..1"), affix_filter(side)])
                        )
                        # A full opposite side also allows replacing a mod on the target side.
                        variants.append(
                            ("rare", [affix_filter(opposite, "3..3"), affix_filter(side, "1..3")])
                        )
                    if "desecrated" in sources:
                        variants.append(
                            ("rare", [affix_filter(side), affix_filter(opposite, "3..3")])
                        )
                    if (
                        not desecrated
                        and side == "suffix"
                        and label.lower().endswith(" resistance")
                    ):
                        variants.append(("rare", [affix_filter("suffix", "1..3")]))
                for rarity, slots in variants:
                    variant = deepcopy(body)
                    q = variant["query"]
                    if rarity:
                        q["filters"]["type_filters"]["filters"]["rarity"] = {"option": rarity}
                    q["stats"][index]["filters"].extend(slots)
                    yield variant, tid, target.get("value", {}), side, retained


def _verdict(floor: float | None, rows: list[dict[str, Any]]) -> CraftVsBuyVerdict:
    best = next(
        (
            r
            for r in rows
            if r["expected_total_exalted"] is not None and r["within_budget"] is not False
        ),
        None,
    )
    if not best:
        return CraftVsBuyVerdict(finished_floor_ex=floor)
    plan = best["options"][0]
    total = best["expected_total_exalted"]
    savings = floor - total if floor is not None else None
    return CraftVsBuyVerdict(
        finished_floor_ex=floor,
        best_semi_base_ex=best["listing_exalted"],
        craft_material_ex=plan["craft_material_ex"],
        success_prob=plan["hit_probability"],
        expected_total_ex=total,
        savings_ex=savings,
        savings_ratio=savings / floor if floor else None,
        verdict=("CRAFT" if savings > 0 else "BUY_FINISHED") if savings is not None else None,
        listing_id=best["listing_id"],
        trade_url=best["trade_url"],
        lever=plan["lever"],
        omens=plan["omens"],
    )


_DEFENCE_FIELDS = {
    "armour": "armour",
    "evasion": "evasion",
    "evasion rating": "evasion",
    "energy shield": "energy_shield",
}


def _local_panel_rolls(item: ParsedItem) -> Counter[str]:
    """Local panel contributions only. Global gains and conditional damage do not count."""
    from poe2brain.crafting.pool_catalog import _split_stat_clauses

    values: Counter[str] = Counter()
    for mod in item.mods:
        for line in _split_stat_clauses(mod.raw_text):
            if match := re.fullmatch(
                r"(\d+)% increased (Physical Damage|Attack Speed)", line, re.I
            ):
                values[match[2].lower()] += int(match[1])
            elif match := re.fullmatch(
                r"Adds (\d+) to (\d+) (Physical|Cold|Fire|Lightning|Chaos) Damage", line, re.I
            ):
                # Keep paired rolls in integer units until averaging the hit.
                values[match[3].lower()] += int(match[1]) + int(match[2])
            elif match := re.fullmatch(
                r"\+?(\d+) to (?:maximum )?(Armour|Evasion Rating|Energy Shield)", line, re.I
            ):
                values[_DEFENCE_FIELDS[match[2].lower()]] += int(match[1])
            elif match := re.fullmatch(r"(\d+)% increased (.+)", line, re.I):
                names = re.split(r", | and ", match[2].lower())
                if all(name in _DEFENCE_FIELDS for name in names):
                    for name in names:
                        values[_DEFENCE_FIELDS[name] + "%"] += int(match[1])
    return values


def _rolled_equipment_panel(base: ParsedItem, rolled: ParsedItem) -> ParsedItem:
    """Apply changed local rolls to the listing panel, including removed affixes."""
    before, after = _local_panel_rolls(base), _local_panel_rolls(rolled)
    if before == after:
        return rolled
    defences = {}
    for field in ("armour", "evasion", "energy_shield"):
        measured = getattr(base, field)
        flat = after[field] - before[field]
        old_scale = 100 + before[field + "%"]
        new_scale = 100 + after[field + "%"]
        if measured is None or (not flat and old_scale == new_scale):
            continue
        # The measured panel already includes quality and the original local increases.
        unscaled = measured * 100 / old_scale + flat * (1 + base.quality / 100)
        defences[field] = max(0, math.floor(unscaled * new_scale / 100 + 0.5))
    if defences:
        return rolled.model_copy(update=defences)
    _, props, _ = base_equipment_profile(base.base_type)
    speed = 1 + before["attack speed"] / 100
    aps = base.attacks_per_second or props.get("attacks_per_second", 0) * speed
    if not aps:
        return rolled
    speed_ratio = (1 + after["attack speed"] / 100) / speed
    phys_scale = (1 + before["physical damage"] / 100) * (1 + base.quality / 100)
    old_phys = base.physical_dps
    if old_phys is None:
        if "physical_damage_min" not in props or "physical_damage_max" not in props:
            return rolled
        old_phys = (
            (props["physical_damage_min"] + props["physical_damage_max"] + before["physical"])
            / 2
            * phys_scale
            * aps
        )
    delta = after.copy()
    delta.subtract(before)
    phys = (old_phys + delta["physical"] / 2 * phys_scale * aps) * (
        (100 + after["physical damage"]) / (100 + before["physical damage"])
    )
    elemental_delta = sum(delta[k] for k in ("fire", "cold", "lightning")) / 2 * aps
    total = base.total_dps
    if total is not None:
        total += phys - old_phys + elemental_delta + delta["chaos"] / 2 * aps
    return rolled.model_copy(
        update={
            "physical_dps": round(phys * speed_ratio, 2),
            "total_dps": round(total * speed_ratio, 2) if total is not None else None,
            "attacks_per_second": round(aps * speed_ratio, 2),
            "elemental_dps": round((base.elemental_dps + elemental_delta) * speed_ratio, 2)
            if base.elemental_dps is not None
            else None,
        }
    )


def compare_unfinished_upgrades(
    trade: Trade2Client,
    target_query: tuple[str, dict[str, Any]],
    complete_url: str | None,
    complete_listings: list[TradeListing],
    *,
    league: str,
    securable_only: bool,
    max_price: float | None,
    level: int | None,
    include_semi_finished: bool = False,
    currency_rates: dict[str, float] | None = None,
    exclude_listing_ids: set[str] | None = None,
    reject_listing: Callable[[TradeListing, ParsedItem], bool | str | None] | None = None,
    accept_mods: Callable[[Sequence[str]], bool] | None = None,
    accept_equipment: Callable[[ParsedItem], bool] | None = None,
) -> dict[str, Any]:
    from poe2brain.crafting.mdp_solver import PriceBook
    from poe2brain.crafting.pool import ModPoolEngine
    from poe2brain.crafting.synthesize import synthesize_expected_item
    from poe2brain.trade.ee2_bundle import get_default_bundle
    from poe2brain.trade.finishing import finishing_options
    from poe2brain.trade.price_snapshot import resolve_crafting_prices
    from poe2brain.trade.trade2_client import parse_fetch_item
    from poe2brain.trade.value_picks import (
        _extract_weight_group_bounds,
        _has_excluded_stat,
        _matches_weight_bounds,
        _stat_exclusions,
    )

    strategy, payload = target_query
    ids = {row.listing_id for row in complete_listings}
    ids.update(exclude_listing_ids or ())
    query = payload["query"]
    equipment = query.get("filters", {}).get("equipment_filters", {}).get("filters", {})
    # Only the caller's exclusions apply to the result. The relaxed base search
    # can also add a temporary "not" for the very stat we plan to craft.
    excluded = _stat_exclusions(query)
    complete = sorted(
        (row for row in complete_listings if not securable_only or row.is_instant_buyout),
        key=lambda row: row.price_exalted,
    )
    benchmark = complete[0].price_exalted if complete else None
    bundle = get_default_bundle()
    labels = {tid: text for _, tid, text in bundle.official_stats_flat}
    weights = _extract_weight_group_bounds(query)

    def accept_item(candidate: ParsedItem) -> bool:
        # Listing lines can still contain a removed affix and lack the new grant.
        if accept_mods and not accept_mods([m.raw_text for m in candidate.mods]):
            return False
        if accept_equipment and not accept_equipment(_rolled_equipment_panel(item, candidate)):
            return False
        if _has_excluded_stat(candidate, excluded, bundle):
            return False
        return _matches_weight_bounds(candidate, None, weights, bundle)

    variants = list(
        _open_affix_queries(
            payload,
            labels,
            include_semi_finished=include_semi_finished,
            currency_rates=currency_rates,
        )
    )
    prices, meta = resolve_crafting_prices(league) if variants else (None, {})
    book = PriceBook.build({**(prices or {}), "Exalted Orb": 1.0}, use_fallback_prices=False)
    comparisons = []
    seen = set()
    searches = []
    # Different target families can relax to the same search, even when the
    # variants for a single target are interleaved. Fetch each listing once.
    grouped = {}
    for variant in variants:
        grouped.setdefault(json.dumps(variant[0], sort_keys=True), []).append(variant)
    fetched = {}
    with ModPoolEngine() as engine:
        for alternatives in grouped.values():
            body = alternatives[0][0]
            page = trade.search(
                body, league=league, securable_only=securable_only, sort={"price": "asc"}
            )
            searches.append(
                {
                    "targets": [
                        {"stat": labels[tid], "stat_id": tid, "bounds": bounds}
                        for _, tid, bounds, _, _ in alternatives
                    ],
                    "open_side": alternatives[0][3],
                    "trade_url": page.trade_url,
                    "market_matches": page.total,
                }
            )
            sample = [lid for lid in page.result if lid not in ids][:TRADE2_MAX_FETCH_BATCH]
            if not sample:
                continue
            missing = [lid for lid in sample if lid not in fetched]
            if missing:
                raw = trade.fetch(missing, browser_url=page.trade_url)
                items = {entry["id"]: entry["item"] for entry in raw}
                for listing in trade.parse_listings(
                    raw, league=league, currency_rates=currency_rates
                ):
                    lid = listing.listing_id
                    fetched[lid] = listing, parse_fetch_item(items[lid])
            for lid in sample:
                if lid not in fetched:
                    continue
                listing, item = fetched[lid]
                if (
                    listing.price_exalted <= 0
                    or (reject_listing and reject_listing(listing, item))
                    or (securable_only and not listing.is_instant_buyout)
                    or (max_price is not None and listing.price_exalted > max_price)
                    or (
                        level is not None
                        and listing.required_level is not None
                        and listing.required_level > level
                    )
                ):
                    continue
                for _, tid, bounds, side, retained in alternatives:
                    label = labels[tid]
                    key = (lid, tid, side, tuple(sorted(bounds.items())), frozenset(retained))
                    if key in seen:
                        continue
                    seen.add(key)
                    options, reason = finishing_options(
                        engine,
                        book,
                        item,
                        label,
                        bounds,
                        side,
                        retained,
                        base_price=listing.price_exalted,
                        semi_finished=include_semi_finished,
                        target_domain=ModDomain(tid.partition(".")[0]),
                        excluded_rolls=excluded.get(tid, ()),
                        accept_item=accept_item
                        if accept_mods or weights or excluded or accept_equipment
                        else None,
                        equipment_filters=equipment.keys(),
                    )
                    cost = options[0]["expected_finish_exalted"] if options else None
                    total = options[0]["expected_total_ex"] if options else None
                    if options and cost is None:
                        reason = (
                            "Missing material price"
                            if include_semi_finished
                            else "Missing essence price"
                        )
                    comparisons.append(
                        {
                            "listing_id": listing.listing_id,
                            "base_type": listing.base_type,
                            "trade_url": page.trade_url,
                            "missing_stat": label,
                            "missing_stat_id": tid,
                            "bounds": bounds,
                            "open_side": side,
                            "listing_exalted": listing.price_exalted,
                            "options": options,
                            **(
                                {
                                    "listing": listing.model_dump(mode="json"),
                                    "expected_item_text": synthesize_expected_item(
                                        item, options[0]
                                    ),
                                }
                                if include_semi_finished and cost is not None
                                else {}
                            ),
                            "reason": reason,
                            "expected_finish_exalted": cost,
                            "expected_total_exalted": total,
                            "savings_exalted": benchmark - total
                            if benchmark is not None and total is not None
                            else None,
                            "within_budget": total <= max_price
                            if total is not None and max_price is not None
                            else None,
                        }
                    )
    comparisons.sort(key=lambda x: x["expected_total_exalted"] or math.inf)
    return {
        "strategy": strategy,
        "complete_trade_url": complete_url,
        "reason": None if variants else "No target with a known craftable affix side",
        "complete_min_exalted": benchmark,
        "complete_listings": [
            {"listing_id": row.listing_id, "price_exalted": row.price_exalted} for row in complete
        ],
        "searches": searches,
        "comparisons": comparisons,
        **meta,
        **(
            {
                "craft_vs_buy": _verdict(benchmark, comparisons).model_dump(mode="json"),
                "divine_exalted": book.divine_rate_ex,
            }
            if include_semi_finished
            else {}
        ),
        "cost_basis": "Expected cost = (base ask + materials) / success probability. "
        "Each miss consumes a replacement base.",
    }


def converge_weighted_trade_query(
    payload: dict[str, Any],
    *,
    league: str,
    rates: dict[str, float],
    client: Trade2Client | None = None,
    search_budget: int = 3,
    category: str | None = None,
    profile: BuildSemanticProfile | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[TradeListing]]:
    """Bracket public candidate counts, then check the actual weighted sum and build fit.

    The anonymous endpoint only supports count groups. Never report its total as
    the number of verified weighted matches. Keep explicit price bounds hard.
    """
    from poe2brain.trade.link_builder import build_prefilled_trade_url, exalted_price_bounds
    from poe2brain.trade.ranking import (
        can_score_publicly,
        eligible,
        public_budget_body,
        rank_listings,
    )
    from poe2brain.trade.trade2_client import parse_fetch_item
    from poe2brain.trade.value_picks import _equipment_rejection

    if not can_score_publicly(payload):
        raise ValueError("Adaptive search requires a weighted stat group")
    if not 1 <= search_budget <= 4:
        raise ValueError("Search budget must be between 1 and 4")
    body = deepcopy(payload)
    query = body["query"]
    query["status"] = {"option": "securable"}
    selected_idx = next(
        (
            int(k[10:])
            for k in (body.get("sort") or {})
            if k.startswith("statgroup.")
            and k[10:].isdigit()
            and 0 <= int(k[10:]) < len(query["stats"])
            and query["stats"][int(k[10:])]["type"] == "weight"
        ),
        next(i for i, g in enumerate(query["stats"]) if g["type"] == "weight"),
    )
    body["sort"] = {f"statgroup.{selected_idx}": "desc"}
    trade = query.setdefault("filters", {}).setdefault("trade_filters", {"filters": {}})["filters"]
    trade.pop("account", None)
    price = trade.setdefault("price", {})
    exalted_price_bounds(price, rates)
    cap = price.get("max", math.inf)
    hard_floor = price.get("min", min(0.1, cap))
    start_floor = price.get("min", min(1.0, cap))
    group = query["stats"][selected_idx]
    bounds = group.setdefault("value", {})
    weights = [term["value"]["weight"] for term in group["filters"] if term["value"]["weight"] > 0]
    if not weights:
        raise ValueError("Adaptive search requires a positive weight")
    ceiling = bounds.get("max", math.inf)
    start = min(ceiling, bounds.get("min", 20 * max(weights)))
    if start <= 0:
        raise ValueError("Use a positive weight threshold for adaptive search")
    # Check at most two pages, even if repeated probes encounter many junk listings.
    # Reuse overlapping IDs when widening a sparse page.
    fetched = {}
    pages = 0

    def check_page(result: TradeSearchResponse, criteria: dict) -> tuple[list[TradeListing], int]:
        ids = result.result[:35]
        missing = [key for key in ids if key not in fetched]
        if missing:
            for entry in client.fetch(missing, query_id=result.id, max_items=35):
                fetched[entry["id"]] = entry
        raw = [fetched[key] for key in ids if key in fetched]
        listings = []
        for entry in raw:
            row = client.parse_listing(
                entry, league=league, currency_rates=rates, allow_economy_lookup=False
            )
            if not row or not eligible(row, criteria["query"]):
                continue
            item = entry["item"]
            if profile and _equipment_rejection(
                parse_fetch_item(item), category, {}, profile, item
            ):
                continue
            listings.append(row)
        return rank_listings(listings, raw, criteria), len(raw)

    low, high, scale = 0.0, None, 1.0
    steps = []
    selected = None
    best_distance = math.inf
    rows = []
    previous = None
    retry_after = failure = inspected = chosen = None
    try:
        for attempt in range(search_budget):
            bounds["min"] = min(ceiling, round(start * scale, 5))
            price["min"] = min(cap, max(hard_floor, round(start_floor * scale, 4)))
            public = public_budget_body(body)
            if public == previous or client is None:
                break
            previous = public
            result = client.search(public, league=league, securable_only=True)
            count = result.total
            step = {
                "min_weight": bounds["min"],
                "floor_ex": price["min"],
                "count": count,
                "inexact": result.inexact,
            }
            steps.append(step)
            distance = max(10 - count, count - 35, 0)
            if distance < best_distance:
                best_distance = distance
                selected = (deepcopy(body), result, attempt)
            if distance == 0 or (pages and attempt == search_budget - 1):
                if not result.result:
                    break
                verified, checked = check_page(result, body)
                pages += 1
                step["eligible_count"] = len(verified)
                if inspected is None or len(verified) > len(rows):
                    rows, inspected, chosen = verified, checked, attempt
                    selected = (deepcopy(body), result, attempt)
                if len(verified) >= 10 or pages == 2:
                    break
                count = len(verified)
            if count > 35:
                low = scale
            else:
                high = scale
            scale = (low + high) / 2 if high is not None else scale * 2
        if selected is not None and inspected is None:
            criteria, result, chosen = selected
            if result.result:
                rows, inspected = check_page(result, criteria)
                steps[chosen]["eligible_count"] = len(rows)
    except TradeRateLimited as exc:
        retry_after = exc.retry_after
        failure = str(exc)
    except (httpx.HTTPError, OSError) as exc:
        failure = type(exc).__name__
    if selected is not None:
        body, _, chosen = selected
    else:
        bounds["min"] = start
        price["min"] = start_floor
    trace = {
        "steps": steps,
        "initial_count": steps[0]["count"] if steps else None,
        "selected_step": chosen,
        "final_count": steps[chosen]["count"] if chosen is not None else None,
        "inspected": inspected,
        "eligible_count": len(rows) if inspected is not None else None,
        "converged": 10 <= len(rows) <= 35 if inspected is not None else None,
        "url": build_prefilled_trade_url(league, body),
        "retry_after_seconds": retry_after,
        "failure": failure,
    }
    return body, trace, rows
