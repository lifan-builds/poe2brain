# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import math
from collections.abc import Iterator
from copy import deepcopy
from itertools import groupby
from operator import itemgetter
from typing import Any

from poe2brain.models.builds import SlotStatWeights, StatWeightEntry
from poe2brain.models.trade import TradeListing
from poe2brain.trade.link_builder import SORT_PRESETS, build_weighted_sum_trade_query
from poe2brain.trade.ranking import budget_sort, price_filter, search_budget
from poe2brain.trade.trade2_client import TRADE2_MAX_FETCH_BATCH, Trade2Client, TradeSearchResponse

__all__ = [
    "build_weighted_sum_trade_query",
    "compare_unfinished_upgrades",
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
        payload = deepcopy(weights.trade2_weighted_filter)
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
        payload = deepcopy(weights.trade2_weighted_filter)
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
) -> Iterator[tuple[dict[str, Any], str, dict[str, float], str, set[str]]]:
    """Replace exactly one explicit requirement, keeping other groups and price limits."""
    from poe2brain.crafting.auto_target import _normalize_pattern
    from poe2brain.knowledge.regex.catalog import get_mod_catalog
    from poe2brain.trade.link_builder import _TRADE_CAT_TO_MOD_SLUGS
    from poe2brain.trade.stat_matcher import build_natural_trade_query

    # A complete item's scoring group must not require the affix we intend to craft.
    payload = deepcopy(payload)
    query = payload["query"]
    query["stats"] = [g for g in query["stats"] if g["type"] != "weight"]
    category = query["filters"]["type_filters"]["filters"]["category"]["option"]
    prefixes = tuple(
        slug
        for key, slugs in _TRADE_CAT_TO_MOD_SLUGS.items()
        if key == category or key.startswith(category + ".")
        for slug in slugs
    )
    catalog = get_mod_catalog()
    sides: dict[str, set[str]] = {}
    for slug in catalog.all_slugs:
        if slug.startswith(prefixes):
            for row in catalog.by_slug[slug]:
                if row.source_pool in ("normal", "essence"):
                    sides.setdefault(_normalize_pattern(row.stat_text), set()).add(row.affix_side)

    for index, group in enumerate(query["stats"]):
        alternative = (
            group["type"] == "count" and group["value"] == {"min": 1} and len(group["filters"]) > 1
        )
        if group["type"] != "and" and not alternative:
            continue
        for pos, target in enumerate(group["filters"]):
            tid = target["id"]
            if not tid.startswith("explicit.") or tid not in labels:
                continue
            label = labels[tid]
            matches = sides.get(_normalize_pattern(label), set())
            if len(matches) != 1:
                continue
            side = next(iter(matches))
            empty = build_natural_trade_query(
                category=category, stat_constraints=[f"empty {side} >= 1"]
            )["query"]["stats"][0]["filters"][0]
            body = deepcopy(payload)
            relaxed = body["query"]
            if alternative:
                relaxed["stats"][index] = {"type": "and", "filters": [empty]}
                missing = [{"id": f["id"]} for f in group["filters"]]
            else:
                relaxed["stats"][index]["filters"][pos] = empty
                missing = [{"id": tid}]
            retained = {
                _normalize_pattern(labels.get(f["id"], f["id"]))
                for g in relaxed["stats"]
                for f in g["filters"]
                if f != empty
            }
            if len(relaxed["stats"]) < 3:
                relaxed["stats"].append({"type": "not", "filters": missing})
            misc = relaxed["filters"].setdefault("misc_filters", {"filters": {}})
            misc["filters"]["corrupted"] = {"option": "false"}
            body["sort"] = {"price": "asc"}
            yield body, label, target.get("value", {}), side, retained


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
) -> dict[str, Any]:
    from poe2brain.crafting.mdp_solver import PriceBook
    from poe2brain.crafting.pool import ModPoolEngine
    from poe2brain.trade.ee2_bundle import get_default_bundle
    from poe2brain.trade.finishing import finishing_options
    from poe2brain.trade.price_snapshot import resolve_crafting_prices
    from poe2brain.trade.trade2_client import parse_fetch_item

    strategy, payload = target_query
    ids = {row.listing_id for row in complete_listings}
    complete = sorted(complete_listings, key=lambda row: row.price_exalted)
    benchmark = complete[0].price_exalted if complete else None
    labels = {tid: text for _, tid, text in get_default_bundle().official_stats_flat}
    variants = list(_open_affix_queries(payload, labels))
    prices, meta = resolve_crafting_prices(league) if variants else (None, {})
    book = PriceBook.build({**(prices or {}), "Exalted Orb": 1.0}, use_fallback_prices=False)
    comparisons = []
    searches = []
    with ModPoolEngine() as engine:
        # Equivalent level affixes on the same side share a single search and fetch.
        for body, targets in groupby(variants, key=itemgetter(0)):
            alternatives = list(targets)
            page = trade.search(
                body, league=league, securable_only=securable_only, sort={"price": "asc"}
            )
            searches.append(
                {
                    "targets": [
                        {"stat": label, "bounds": bounds} for _, label, bounds, _, _ in alternatives
                    ],
                    "open_side": alternatives[0][3],
                    "trade_url": page.trade_url,
                    "market_matches": page.total,
                }
            )
            sample = [lid for lid in page.result if lid not in ids][:TRADE2_MAX_FETCH_BATCH]
            if not sample:
                continue
            raw = trade.fetch(sample, browser_url=page.trade_url)
            items = {entry["id"]: entry["item"] for entry in raw}
            for listing in trade.parse_listings(raw, league=league):
                if (
                    listing.listing_id not in sample
                    or listing.price_exalted <= 0
                    or (securable_only and not listing.is_instant_buyout)
                    or (max_price is not None and listing.price_exalted > max_price)
                    or (
                        level is not None
                        and listing.required_level is not None
                        and listing.required_level > level
                    )
                ):
                    continue
                item = parse_fetch_item(items[listing.listing_id])
                for _, label, bounds, side, retained in alternatives:
                    options, reason = finishing_options(
                        engine, book, item, label, bounds, side, retained
                    )
                    cost = options[0]["expected_finish_exalted"] if options else None
                    total = listing.price_exalted + cost if cost is not None else None
                    comparisons.append(
                        {
                            "listing_id": listing.listing_id,
                            "base_type": listing.base_type,
                            "trade_url": page.trade_url,
                            "missing_stat": label,
                            "bounds": bounds,
                            "open_side": side,
                            "listing_exalted": listing.price_exalted,
                            "options": options,
                            "reason": reason
                            if not options or cost is not None
                            else "Missing essence price",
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
        "cost_basis": "Ask plus currency per hit (unit price / hit probability). "
        "A miss can consume the slot. Replacement bases and recovery are excluded.",
    }
