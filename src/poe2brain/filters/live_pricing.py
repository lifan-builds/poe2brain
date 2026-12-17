# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Price exact filter bases from a merged economy slice, in Exalted Orbs per item."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from poe2brain.filters.grammar import (
    REMOVED_1_0_VISION_RUNES,
    RENAMED_1_0_BASETYPES,
    FilterGamedataIndex,
)
from poe2brain.filters.sections import FUNGIBLE_FILTER_CLASSES
from poe2brain.trade.economy_sources import POE2SCOUT_UNIQUE_CATEGORIES

CURRENCY_CLASSES = (FUNGIBLE_FILTER_CLASSES - {"Tablet"}) | {
    "Currency",
    "Coin",
    "Expedition Logbook",
    "Incubators",
}
CHASE = {"Mirror of Kalandra", "Divine Orb", "Hinekora's Lock"}
TIERS = ("T0", "T1", "T2", "T3")


@dataclass(frozen=True)
class PriceTiers:
    currency: dict[str, list[str]]
    unique: dict[str, list[str]]
    shared: dict[str, list[str]]
    shared_max_ex: dict[str, float | None]
    thresholds: dict[str, float]
    skipped: list[str]

    def summary(self) -> dict[str, Any]:
        return {
            "thresholds_ex": self.thresholds,
            "currency": {k: len(v) for k, v in self.currency.items()},
            "unique": {k: len(v) for k, v in self.unique.items()},
            "multi_unique_ambiguous": {k: len(v) for k, v in self.shared.items()},
            "shared_max_ex": self.shared_max_ex,
            "skipped_market_names": self.skipped,
        }


def _price(value: Any) -> float | None:
    if isinstance(value, (int, float)) and math.isfinite(value) and value > 0:
        return float(value)
    return None


def tier_prices(
    index: FilterGamedataIndex,
    payload: Mapping[str, Any],
    *,
    min_currency_ex: float = 1,
    min_unique_ex: float = 3,
) -> PriceTiers:
    if any(not math.isfinite(x) or x < 0 for x in (min_currency_ex, min_unique_ex)):
        raise ValueError("Exalted cutoffs must be finite and non-negative")

    # The market can lag a client rename. Only emit tokens from the game index.
    prices: dict[str, float] = {}
    skipped: set[str] = set()
    valid = index.live_poe2_basetypes - index.dormant_or_removed_basetypes
    names = {b: set(ns) for b, ns in index.uniques_by_basetype.items() if b in valid}
    maxima: dict[str, float] = {}

    def currency(name: str, value: float, *, fallback: bool = False) -> None:
        base = RENAMED_1_0_BASETYPES.get(name.lower(), name)
        classes = index.basetype_to_classes.get(base, frozenset())
        # Map fragments and vault keys have client records but no live flag.
        if (
            not classes & CURRENCY_CLASSES
            or base in REMOVED_1_0_VISION_RUNES
            or base in index.dormant_or_removed_basetypes
            or (
                base not in valid
                and not classes & {"Map Fragments", "Vault Keys", "Breachstones", "Incubators"}
            )
        ):
            if not fallback:
                skipped.add(name)
            return
        if not fallback or base not in prices:
            prices[base] = max(value, prices.get(base, value))

    for row in payload.get("entries") or []:
        name = row["name"]
        value = _price((row.get("quote") or {}).get("exalted"))
        category = row.get("category")
        if category in POE2SCOUT_UNIQUE_CATEGORIES or category == "unique":
            base = row.get("base_type")
            if base not in valid:
                if value:
                    skipped.add(f"{name} ({base})")
                continue
            # A corrupted quote for the same unique is not another possible identity.
            names.setdefault(base, set()).add(name.removesuffix(" (Corrupted)"))
            if value:
                maxima[base] = max(value, maxima.get(base, value))
        elif value and category not in {
            "precursortablets",
            "uncutgems",
            "lineagesupportgems",
            "waystones",
        }:
            currency(name, value)

    for name, raw in (payload.get("crafting_prices_ex") or {}).items():
        if value := _price(raw):
            currency(name, value, fallback=True)

    rates = payload.get("rates") or {}
    for name, key in (("Divine Orb", "divine_exalted"), ("Chaos Orb", "chaos_exalted")):
        if value := _price(rates.get(key)):
            prices[name] = value
    prices["Exalted Orb"] = 1.0
    thresholds = {
        "T0": min(100, prices["Divine Orb"] / 2) if "Divine Orb" in prices else 100,
        "T1": min(25, prices.get("Chaos Orb", 25)),
        "T2": 5,
        "min_currency": min_currency_ex,
        "min_unique": min_unique_ex,
    }

    def tier(ex: float | None) -> str:
        if ex is None:
            return "unpriced"
        return next((t for t in TIERS[:3] if ex >= thresholds[t]), "T3")

    currencies: dict[str, list[str]] = defaultdict(list)
    for base in sorted(prices.keys() | CHASE):
        if base in CHASE:
            bucket = "T0" if base in prices else "chase_unpriced"
        else:
            bucket = "hide" if prices[base] < min_currency_ex else tier(prices[base])
        currencies[bucket].append(base)

    unique: dict[str, list[str]] = defaultdict(list)
    shared: dict[str, list[str]] = defaultdict(list)
    shared_max: dict[str, float | None] = {}
    for base, possible in sorted(names.items()):
        ex = maxima.get(base)
        if len(possible) > 1:
            shared[tier(ex)].append(base)
            shared_max[base] = ex
        elif ex is None:
            unique["unpriced"].append(base)
        elif ex < min_unique_ex:
            # A market-only base cannot prove that this is the sole possible drop.
            unique["hide" if base in index.uniques_by_basetype else "unconfirmed"].append(base)
        else:
            unique[tier(ex)].append(base)

    return PriceTiers(currencies, unique, shared, shared_max, thresholds, sorted(skipped))
