# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Budgeted equipment searches and ranking of the sampled asks."""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from copy import deepcopy
from typing import TYPE_CHECKING, Any

from poe2brain.knowledge.semantics import resistance_elements
from poe2brain.models.trade import TradeListing
from poe2brain.trade.ee2_bundle import EE2Bundle, get_default_bundle
from poe2brain.trade.item_parser import resolve_slot_or_category

if TYPE_CHECKING:
    from poe2brain.trade.trade2_client import Trade2Client, TradeSearchResponse

_AFFIX_SLOT_IDS = frozenset(
    {
        "pseudo.pseudo_number_of_prefix_mods",
        "pseudo.pseudo_number_of_suffix_mods",
        "pseudo.pseudo_number_of_empty_prefix_mods",
        "pseudo.pseudo_number_of_empty_suffix_mods",
    }
)

_LIFE = "pseudo.pseudo_total_life"
_RES = "pseudo.pseudo_total_resistance"
_MOVE = "explicit.stat_2250533757"
# Relative shopping preferences, expressed in points per unit. PoB weights take precedence.
_DEFENCE: dict[str, float] = {_LIFE: 1, _RES: 2}
_CHEST_DEFAULT: dict[str, float] = {
    **_DEFENCE,
    "explicit.stat_53045048": 0.35,  # # to Evasion Rating (Local)
    "explicit.stat_124859000": 1.2,  # #% increased Evasion Rating (Local)
    "explicit.stat_3484657501": 0.35,  # # to Armour (Local)
    "explicit.stat_1062208444": 1.2,  # #% increased Armour (Local)
    "explicit.stat_4052037485": 0.9,  # # to maximum Energy Shield (Local)
    "explicit.stat_4015621042": 1.2,  # #% increased Energy Shield
    "explicit.stat_3981240776": 3.0,  # # to Spirit
}
_GLOVES_DEFAULT: dict[str, float] = {
    **_DEFENCE,
    "explicit.stat_3032590688": 3.0,  # Adds # to # Physical Damage to Attacks
    "explicit.stat_1573130764": 2.5,  # Adds # to # Fire damage to Attacks
    "explicit.stat_4067062424": 2.5,  # Adds # to # Cold damage to Attacks
    "explicit.stat_1754445556": 2.5,  # Adds # to # Lightning damage to Attacks
    "explicit.stat_681332047": 5.0,  # #% increased Attack Speed
}
_RING_DEFAULT: dict[str, float] = {
    **_DEFENCE,
    "explicit.stat_3032590688": 3.0,  # Adds # to # Physical Damage to Attacks
    "explicit.stat_1573130764": 2.5,  # Adds # to # Fire damage to Attacks
    "explicit.stat_4067062424": 2.5,  # Adds # to # Cold damage to Attacks
    "explicit.stat_1754445556": 2.5,  # Adds # to # Lightning damage to Attacks
    "explicit.stat_681332047": 4.0,  # #% increased Attack Speed
    "explicit.stat_387439868": 2.0,  # #% increased Elemental Damage with Attacks
    "explicit.stat_3962278098": 2.0,  # #% increased Fire Damage
    "explicit.stat_2974417149": 2.0,  # #% increased Spell Damage
}
_JEWEL_DEFAULT: dict[str, float] = {
    "explicit.stat_2843214518": 2.0,  # #% increased Attack Damage
    "explicit.stat_2974417149": 2.0,  # #% increased Spell Damage
    "explicit.stat_681332047": 4.0,  # #% increased Attack Speed
    "explicit.stat_2891184298": 4.0,  # #% increased Cast Speed
    "explicit.stat_3556824919": 2.0,  # #% increased Critical Damage Bonus
    "explicit.stat_2106365538": 1.5,  # #% increased Evasion Rating
    "explicit.stat_2482852589": 1.5,  # #% increased maximum Energy Shield
    "explicit.stat_2901986750": 2.0,  # #% to all Elemental Resistances
}


def default_slot_stat_weights(category: str | None) -> dict[str, float]:
    """Return non-build default Trade2 stat weights for an equipment or jewel category."""
    cat = resolve_slot_or_category(category) if category else None
    if cat == "armour.quiver":
        return {
            "explicit.stat_1202301673": 40,
            "explicit.stat_681332047": 4,
            "explicit.stat_3032590688": 3,
        }
    if cat == "armour.boots":
        return {_MOVE: 5, **_DEFENCE}
    if cat == "armour.chest":
        return dict(_CHEST_DEFAULT)
    if cat == "armour.gloves":
        return dict(_GLOVES_DEFAULT)
    if cat == "accessory.ring":
        return dict(_RING_DEFAULT)
    if cat == "jewel":
        return dict(_JEWEL_DEFAULT)
    if cat and cat.startswith(("armour.", "accessory.")):
        return dict(_DEFENCE)
    return {}


_RANGE = re.compile(r"\((\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)\)")
_UNIQUE_PRIORITY = (
    "increased Magnitude of Poison",
    "increased Movement Speed",
    "chance to Poison on Hit",
    "Leeches",
    "to Level of all",
    "to maximum Life",
    "increased Attack Speed",
    "increased Cast Speed",
    "to Accuracy Rating",
    "to Evasion Rating",
)


def _unique_roll(name: str, bundle: EE2Bundle) -> tuple[str | None, str | None]:
    """Select a variable, beneficial roll from synced text. Fixed lines cannot break ties."""
    from poe2brain.knowledge.db import GamedataDB

    with GamedataDB(auto_sync=False) as db:
        row = db.query_one(
            "SELECT slot_category, explicits_json FROM uniques WHERE name = ? COLLATE NOCASE "
            "AND is_live_poe2 = 1",
            (name,),
        )
    if not row:
        return None, None
    category = resolve_slot_or_category(row["slot_category"])
    mods = json.loads(row["explicits_json"])
    by_text = bundle.official_stats_by_domain["explicit"]
    for phrase in _UNIQUE_PRIORITY:
        for mod in mods:
            if phrase not in mod or not any(float(a) < float(b) for a, b in _RANGE.findall(mod)):
                continue
            template = _RANGE.sub("#", mod).removeprefix("+")
            if template == "# to Evasion Rating" and category == "armour.chest":
                return category, "ev"
            if ids := by_text.get(template):
                return category, ids[0]
    return category, None


def price_filter(query: Mapping[str, Any]) -> dict[str, Any]:
    return query.get("filters", {}).get("trade_filters", {}).get("filters", {}).get("price", {})


def has_affix_slots(groups: Sequence[Mapping[str, Any]]) -> bool:
    """Only ordinary slot counts need the anonymous Trade2 complexity limits."""
    return any(f["id"] in _AFFIX_SLOT_IDS for group in groups for f in group["filters"])


def budget_sort(
    query: dict[str, Any], *, category: str | None = None, bundle: EE2Bundle | None = None
) -> dict[str, str]:
    """Add one soft scoring group when needed. Never replace explicit stat requirements."""
    if price_filter(query).get("max") is None:
        return {"price": "asc"}
    groups = query.setdefault("stats", [])
    if has_affix_slots(groups):
        return {"price": "asc"}
    for index, group in enumerate(groups):
        if group["type"] == "weight" and group["filters"]:
            return {f"statgroup.{index}": "desc"}
    filters = query["filters"]
    equipment = filters.get("equipment_filters", {}).get("filters", {})
    for key in ("pdps", "edps", "dps", "es", "ev", "ar"):
        if "min" in equipment.get(key, {}):
            return {key: "desc"}
    types = filters.get("type_filters", {}).get("filters", {})
    category = category or types.get("category", {}).get("option")
    roll = None
    if isinstance(query.get("name"), str):
        unique_category, roll = _unique_roll(query["name"], bundle or get_default_bundle())
        category = category or unique_category
    if isinstance(query.get("type"), str):
        hits = (bundle or get_default_bundle()).find_item(query["type"], namespace="ITEM")
        if hits:
            base = hits[0]
            category = category or resolve_slot_or_category(
                base.get("craftable", {}).get("category")
            )
            defences = {"es", "ar", "ev"}.intersection(base.get("armour", {}))
            if (
                len(defences) == 1
                and not query.get("name")
                and not any(g["filters"] for g in groups)
            ):
                return {defences.pop(): "desc"}
    if category in ("weapon.bow", "weapon.crossbow"):
        return {"pdps": "desc"}
    if roll == "ev":
        return {"ev": "desc"}
    if roll:
        weights = {roll: 1}
    elif category in ("weapon.wand", "weapon.staff", "weapon.sceptre") and any(
        g["filters"] and g["type"] != "not" for g in groups
    ):
        # Spellcasters can have no attack panel. Prefer requested spell levels and damage.
        weights = {
            "explicit.stat_124131830": 35,
            "explicit.stat_2974417149": 1,
            "explicit.stat_2891184298": 3,
        }
    elif category and category.startswith("weapon") and category != "weapon.sceptre":
        return {"dps": "desc"}
    elif query.get("name"):
        return {"price": "asc"}
    elif default_weights := default_slot_stat_weights(category):
        weights = default_weights
    else:
        return {"price": "asc"}

    # Prefer the requested numeric rolls over generic slot defaults.
    requested = {
        f["id"]: round(100 / f["value"]["min"], 4)
        for g in groups
        if g["type"] in ("and", "count")
        for f in g["filters"]
        if f.get("value", {}).get("min", 0) > 0
        and "option" not in f["value"]
        and "|" not in f["id"]
    }
    floor = 1 if roll else (20 if category == "jewel" else 60)
    if requested and not roll:
        weights = requested
    elif not roll:
        # Added damage alternatives share units, so their mean rolls can be summed.
        flat = {
            "explicit.stat_3032590688",
            "explicit.stat_1573130764",
            "explicit.stat_4067062424",
            "explicit.stat_1754445556",
        }
        damage = {
            f["id"]: 1
            for g in groups
            if g["type"] in ("and", "count")
            for f in g["filters"]
            if f["id"] in flat
        }
        if damage:
            weights = damage
            floor = 1
    groups[:] = [g for g in groups if g["filters"]]
    if len(groups) >= 3:
        present = {f["id"] for g in groups for f in g["filters"] if f.get("id")}
        sort_id = next((tid for tid in weights if tid in present), None)
        if sort_id is None:
            return {"price": "asc"}
        return {"stat." + sort_id: "desc"}
    # For generic gear a single decent roll can qualify. A unique needs only its variable stat.
    groups.insert(
        0,
        {
            "type": "weight",
            "value": {"min": floor},
            "filters": [
                {"id": tid, "value": {"weight": weight}} for tid, weight in weights.items()
            ],
        },
    )
    return {"statgroup.0": "desc"}


def can_score_publicly(payload: Mapping[str, Any]) -> bool:
    """The public endpoint cannot submit a weighted-sum group, even with price sorting."""
    groups = payload["query"]["stats"]
    return any(g["type"] == "weight" and g["filters"] for g in groups)


def _primary_weight_group(
    groups: Sequence[dict[str, Any]], sort: Mapping[str, str]
) -> dict[str, Any] | None:
    for key in sort:
        if key.startswith("statgroup.") and key[10:].isdigit():
            idx = int(key[10:])
            if 0 <= idx < len(groups) and groups[idx]["type"] == "weight":
                return groups[idx]
    return next((g for g in groups if g["type"] == "weight"), None)


def public_budget_body(payload: dict[str, Any]) -> dict[str, Any]:
    """Keep every hard group. Use one public count group when space permits."""
    body = deepcopy(payload)
    groups = body["query"]["stats"]
    # Public Trade2 rejects every weight group. Sample on the active weighted sum,
    # leaving room for mandatory groups. Recheck all sums against the fetched rows.
    group = _primary_weight_group(groups, body["sort"])
    if group is not None:
        groups[:] = [group, *(g for g in groups if g["type"] != "weight")]
        by_weight = any(k.startswith("statgroup.") for k in body["sort"])
        terms = [term for term in group["filters"] if term["value"]["weight"] > 0]
        # Limit the public sample to ten preferences. Keep the complete sum on
        # the browser link and in the scorer, including negative preferences.
        terms = terms[:10]
        if len(groups) > 3 or not terms:
            groups.pop(0)
            if by_weight:
                # Trade2 can sort only by a stat present in the submitted groups.
                # Sample strong required rolls when no count group fits.
                numeric = [
                    f["id"]
                    for g in groups
                    if g["type"] in ("and", "count")
                    for f in g["filters"]
                    if "min" in f.get("value", {})
                ]
                lead = next((t["id"] for t in terms if t["id"] in numeric), None)
                if lead is None and numeric:
                    lead = numeric[0]
                body["sort"] = {"stat." + lead: "desc"} if lead else {"price": "asc"}
            return body
        # At least one positive term must contribute >= min_sum / n.
        share = group.get("value", {}).get("min", 1) / len(terms)
        group.update(type="count", value={"min": 1}, filters=terms)
        for term in terms:
            bounds = term["value"]
            weight = bounds.pop("weight")
            if "max" not in bounds:
                bounds["min"] = max(bounds.get("min", 1), math.floor(share / weight))
        if by_weight:
            body["sort"] = {"stat." + terms[0]["id"]: "desc"}
    return body


def search_budget(
    trade: Trade2Client, payload: dict[str, Any], *, league: str, securable_only: bool | None = None
) -> tuple[TradeSearchResponse, dict[str, Any]]:
    """Run a generated scoring group within public complexity limits, widening it once."""
    body = public_budget_body(payload)
    wider = deepcopy(body)
    groups = payload["query"]["stats"]
    group = _primary_weight_group(groups, payload["sort"]) or groups[0]
    if group["type"] == "weight":
        # Try one strong roll first. On sparse markets include balanced rolls that
        # together meet the same sum, which is always enforced after fetching.
        if (
            len(body["query"]["stats"]) == 1 + sum(g["type"] != "weight" for g in groups)
            and len(group["filters"]) > 1
            and group.get("value", {}).get("min", 0) > 0
            and all(set(t["value"]) == {"weight"} for t in group["filters"])
        ):
            for term in body["query"]["stats"][0]["filters"]:
                term["value"]["min"] *= 2
    else:
        soft = wider["query"]["stats"][0]
        soft["value"]["min"] = 1
        for term in soft["filters"]:
            term["value"]["min"] = max(1, math.floor(term["value"]["min"] / 2))
    first = trade.search(body, league=league, securable_only=securable_only, sort=body["sort"])
    if first.total >= 3 or first.inexact:
        return first, body
    if wider != body:
        page = trade.search(wider, league=league, securable_only=securable_only, sort=wider["sort"])
        if page.total > first.total:
            return page, wider
    return first, body


def eligible(listing: TradeListing, query: Mapping[str, Any]) -> bool:
    """Recheck mutable listing details after fetch, including the original currency unit."""
    filters = query.get("filters", {})
    trade = filters.get("trade_filters", {}).get("filters", {})
    price = trade.get("price", {})
    currency = price.get("option")
    amount = listing.price_exalted
    if currency == "exalted_divine" and listing.price_currency not in ("exalted", "divine"):
        return False
    if currency and currency != "exalted_divine":
        if listing.price_currency != currency:
            return False
        amount = listing.price_amount
    fee = trade.get("fee", {}).get("max")
    level = filters.get("req_filters", {}).get("filters", {}).get("lvl", {})
    corruption = (
        filters.get("misc_filters", {}).get("filters", {}).get("corrupted", {}).get("option")
    )
    return (
        0 < amount <= price.get("max", math.inf)
        and amount >= price.get("min", 0)
        and (query["status"]["option"] != "securable" or listing.is_instant_buyout)
        and (fee is None or (listing.fee is not None and listing.fee <= fee))
        and (
            listing.required_level is None
            or level.get("min", 0) <= listing.required_level <= level.get("max", math.inf)
        )
        and (corruption is None or str(listing.corrupted).lower() == corruption)
    )


def frontier(points: Sequence[tuple[str, float, float]]) -> set[str]:
    """Return IDs not dominated in (higher gain, lower cost) space, retaining exact ties."""
    best = -math.inf
    ids = set()
    last_price = None
    for lid, gain, price in sorted(points, key=lambda p: (p[2], -p[1])):
        if gain > best or (gain == best and price == last_price):
            ids.add(lid)
            best, last_price = gain, price
    return ids


def _weighted_score(
    item: Mapping[str, Any], weights: dict[str, float], *, use_sum: bool = True
) -> float | None:
    from poe2brain.trade.stat_matcher import match_mod_line
    from poe2brain.trade.trade2_client import parse_structured_mods

    for entry in item.get("pseudoMods", []) if use_sum else ():
        text = entry if isinstance(entry, str) else entry.get("description", "")
        if match := re.search(r"Sum: ([+-]?[\d.]+)", text):
            return float(match[1])
    totals: dict[str, float] = defaultdict(float)
    pools = {
        "# to maximum Life": _LIFE,
        "# to maximum Mana": "pseudo.pseudo_total_mana",
        "# to maximum Energy Shield": "pseudo.pseudo_total_energy_shield",
        "#% increased Movement Speed": "pseudo.pseudo_increased_movement_speed",
    }
    resistances = set()
    for mod in parse_structured_mods(item):
        stat = match_mod_line(mod.raw_text, mod.domain)
        if stat is None or stat.value is None:
            continue
        ids = mod.trade_stat_ids or stat.trade_ids
        if tid := next((i for i in ids if i in weights), None):
            totals[tid] += stat.value
        if pool := pools.get(stat.ref):
            totals[pool] += stat.value
        if stat.ref == "# to all Attributes":
            attributes = ["Strength", "Dexterity", "Intelligence"]
            totals["pseudo.pseudo_total_all_attributes"] += stat.value
        elif re.fullmatch(
            r"# to (?:Strength|Dexterity|Intelligence)"
            r"(?: and (?:Strength|Dexterity|Intelligence))?",
            stat.ref,
        ):
            attributes = stat.ref.removeprefix("# to ").split(" and ")
        else:
            attributes = []
        for attribute in attributes:
            totals["pseudo.pseudo_total_attributes"] += stat.value
            totals[f"pseudo.pseudo_total_{attribute.lower()}"] += stat.value
        elements = resistance_elements(stat.ref)
        if len(elements) == 3:
            totals["pseudo.pseudo_total_all_elemental_resistances"] += stat.value
        for element in elements:
            resistances.add(element)
            totals[_RES] += stat.value
            totals[f"pseudo.pseudo_total_{element.lower()}_resistance"] += stat.value
            if element != "Chaos":
                totals["pseudo.pseudo_total_elemental_resistance"] += stat.value
    if resistances:
        totals["pseudo.pseudo_count_resistances"] = len(resistances)
        totals["pseudo.pseudo_count_elemental_resistances"] = len(resistances - {"Chaos"})
    contributions = [totals[key] * weight for key, weight in weights.items() if key in totals]
    return round(sum(contributions), 6) if contributions else None


def rank_listings(
    listings: list[TradeListing], raw: Sequence[Mapping[str, Any]], payload: Mapping[str, Any]
) -> list[TradeListing]:
    """Rank a bounded sample by the intended metric, before seller deduplication or slicing."""
    sort = payload["sort"]
    metric = next(iter(sort))
    weighted = can_score_publicly(payload)
    if not weighted and (sort[metric] != "desc" or metric == "price"):
        return listings
    sums = {
        f"statgroup.{i}": (
            {f["id"]: f["value"]["weight"] for f in group["filters"]},
            group.get("value", {}),
        )
        for i, group in enumerate(payload["query"]["stats"])
        if group["type"] == "weight"
    }
    primary = metric if metric in sums else next(iter(sums), None)
    items = {r.get("id") or r["item"].get("id"): r["item"] for r in raw if "item" in r}
    points = []
    accepted = []
    for row in listings:
        item = items.get(row.listing_id, {})
        if weighted:
            scores = {
                key: _weighted_score(item, weights, use_sum=len(sums) == 1)
                for key, (weights, _) in sums.items()
            }
            if any(
                bounds
                and (
                    scores[key] is None
                    or not bounds.get("min", -math.inf)
                    <= scores[key]
                    <= bounds.get("max", math.inf)
                )
                for key, (_, bounds) in sums.items()
            ):
                continue
            score = scores[primary]
        elif metric.startswith("stat."):
            score = _weighted_score(item, {metric[5:]: 1})
        else:
            score = item.get("extended", {}).get(metric)
            if score is None and metric in ("ar", "es", "ev"):
                from poe2brain.trade.trade2_client import parse_fetch_item

                parsed = parse_fetch_item(item)
                score = {"ar": parsed.armour, "ev": parsed.evasion, "es": parsed.energy_shield}[
                    metric
                ]
        accepted.append(row)
        if score is not None:
            row.attribute_score = float(score)
            row.score_per_exalted = round(float(score) / row.price_exalted, 6)
            points.append((row.listing_id, float(score), row.price_exalted))
    listings = accepted
    if not points:
        return listings
    efficient = frontier(points)
    best_value = max(points, key=lambda p: (p[1] / p[2], p[1], -p[2]))
    for row in listings:
        if row.attribute_score is not None:
            row.pareto_optimal = row.listing_id in efficient
            row.best_value = row.listing_id == best_value[0] and best_value[1] > 0
    if weighted and metric not in sums:
        return listings  # Preserve an explicit price or panel sort.
    return sorted(
        listings,
        key=lambda r: (
            r.attribute_score is None,
            (1 if sort[metric] == "asc" else -1) * (r.attribute_score or 0),
            r.price_exalted,
        ),
    )
