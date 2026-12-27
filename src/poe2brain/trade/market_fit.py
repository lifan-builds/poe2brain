# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Narrow price-check searches to the item's own buyer market.

A level-38 helmet is bought by campaign characters, who cannot wear the thousands of
level-56+ helmets with the same mods. A Dexterity/Intelligence base is bought by
characters built for those attributes. Without these limits the cheapest comparables
are items the buyer could never use, and the estimate comes out far too low.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterable, Sequence
from typing import Any

from poe2brain.models.items import ItemRarity, ParsedItem
from poe2brain.models.trade import TradeListing

# Items whose level requirement is below this are "leveling" items with their own market.
LEVELING_LEVEL_CAP = 60
# Buyers a few levels above the requirement still want the item.
LEVEL_MARGIN = 5

OWN_ACCOUNT_ENV = "POE2BRAIN_PLAYER_ACCOUNT"

_LOG = logging.getLogger(__name__)

_GEAR_PREFIXES = ("armour.", "weapon.", "accessory.")
_ATTR_KEYS = (("strength", "str"), ("dexterity", "dex"), ("intelligence", "int"))


def is_gear(item: ParsedItem, trade_category: str | None) -> bool:
    return (
        item.rarity in (ItemRarity.NORMAL, ItemRarity.MAGIC, ItemRarity.RARE)
        and trade_category is not None
        and trade_category.startswith(_GEAR_PREFIXES)
    )


def market_fit_filters(
    item: ParsedItem,
    trade_category: str | None,
    *,
    match_level: bool = True,
    match_attributes: bool = True,
) -> tuple[dict[str, dict[str, int]], list[str]]:
    """Return trade2 `req_filters` entries and plain-language notes for the item.

    - match_level: a leveling item (required level 1..59) is compared only with items
      needing at most its level + LEVEL_MARGIN.
    - match_attributes: armour and weapons are compared only with bases that need the same
      attributes (a Dex/Int base with Dex/Int bases). The trade site keeps an item for
      `min 1` only when the base needs that attribute, so pure Int bases drop out of a
      Dex/Int search; that is the point (they are a different market).
    """
    filters: dict[str, dict[str, int]] = {}
    notes: list[str] = []
    if not is_gear(item, trade_category):
        return filters, notes
    req = item.requirements

    if match_level and 0 < req.level < LEVELING_LEVEL_CAP:
        cap = req.level + LEVEL_MARGIN
        filters["lvl"] = {"max": cap}
        notes.append(
            f"Leveling item (requires level {req.level}): compared only with items "
            f"needing level {cap} or less."
        )

    if match_attributes and trade_category and not trade_category.startswith("accessory."):
        needed = [(field, key) for field, key in _ATTR_KEYS if getattr(req, field, 0) > 0]
        if needed:
            for _field, key in needed:
                filters[key] = {"min": 1}
            names = "/".join(key.capitalize() for _f, key in needed)
            notes.append(f"Compared only with {names} bases (same attributes as this base).")
    return filters, notes


def apply_req_filters(payload: dict[str, Any], filters: dict[str, dict[str, int]]) -> None:
    """Merge `req_filters` into a trade2 search payload, keeping tighter existing bounds."""
    if not filters:
        return
    query = payload.setdefault("query", {})
    block = query.setdefault("filters", {}).setdefault("req_filters", {"filters": {}})
    target = block.setdefault("filters", {})
    for key, bounds in filters.items():
        cur = dict(target.get(key) or {})
        if "max" in bounds:
            cur["max"] = min(cur.get("max", bounds["max"]), bounds["max"])
        if "min" in bounds:
            cur["min"] = max(cur.get("min", bounds["min"]), bounds["min"])
        target[key] = cur


def resolve_own_accounts(own_account: str | Sequence[str] | None) -> list[str]:
    """The player's own trade accounts: the argument, else POE2BRAIN_PLAYER_ACCOUNT, else the
    `Trade account` lines of the player notes when that module is installed."""
    raw: Iterable[str]
    if own_account is None:
        env = os.environ.get(OWN_ACCOUNT_ENV, "")
        raw = env.split(",") if env.strip() else _notes_trade_accounts()
    elif isinstance(own_account, str):
        raw = own_account.split(",")
    else:
        raw = own_account
    return [name.strip() for name in raw if name and name.strip()]


def fitting_attributes(filters: dict[str, dict[str, int]]) -> frozenset[str] | None:
    """The attributes a comparable may require, when attribute matching is on (else None)."""
    attrs = frozenset(key for key in ("str", "dex", "int") if key in filters)
    return attrs or None


def needs_other_attributes(raw_entry: Any, allowed: frozenset[str]) -> bool:
    """True when a fetched listing's item requires an attribute outside `allowed`.

    The trade site cannot express "does not require Dex" (a `max` on an attribute drops every
    item without that requirement), so this runs on the fetched listings.
    """
    from poe2brain.trade.trade2_client import _parse_requirements

    item = raw_entry.get("item") if isinstance(raw_entry, dict) else None
    reqs = _parse_requirements((item or {}).get("requirements"))
    return any(getattr(reqs, field, 0) > 0 and key not in allowed for field, key in _ATTR_KEYS)


def _notes_trade_accounts() -> list[str]:
    try:
        from poe2brain.notes import trade_accounts  # optional: player notes

        return trade_accounts()
    except Exception as exc:  # a price check must not fail because of the notes
        if not (isinstance(exc, ModuleNotFoundError) and exc.name == "poe2brain.notes"):
            _LOG.warning("Player notes could not be read, own listings may count: %s", exc)
        return []


def split_own_listings(
    listings: Sequence[TradeListing], own_accounts: Sequence[str]
) -> tuple[list[TradeListing], list[TradeListing]]:
    """Split listings into (market, own).

    A name with its #1234 tag matches exactly; a name given without a tag matches that
    name with any tag.
    """
    if not own_accounts:
        return list(listings), []
    exact = {a.lower() for a in own_accounts if "#" in a}
    untagged = {a.lower() for a in own_accounts if "#" not in a}
    market: list[TradeListing] = []
    own: list[TradeListing] = []
    for row in listings:
        name = (row.account_name or "").strip().lower()
        if name and (name in exact or name.split("#", 1)[0] in untagged):
            own.append(row)
        else:
            market.append(row)
    return market, own
