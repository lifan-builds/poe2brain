# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Budget-aware Rune / Soul Core recommendations for open sockets, verified in PoB2."""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import Field

from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.models.common import Poe2Model
from poe2brain.trade.cart import EHP_WEIGHT, CartEvaluator, cart_gain

_FAMILY_TOKENS = frozenset({"weapon", "martial weapon", "caster weapon", "armour", "all equipment"})
_CASTER_CATEGORIES = frozenset({"weapon.wand", "weapon.staff", "weapon.sceptre"})
_KEY_SPLIT_RE = re.compile(r",\s*|\s+or\s+")


class SocketableOption(Poe2Model):
    name: str
    augment_type: str
    effect: str
    unit_price_ex: float
    sockets_filled: int
    total_cost_ex: float
    dps_gain_pct: float | None = None
    ehp_gain_pct: float | None = None
    gain_per_ex: float | None = None


class SocketableRecommendation(Poe2Model):
    slot: str
    equip_slot: str
    item_label: str
    open_sockets: int
    max_unit_price_ex: float
    options: list[SocketableOption] = Field(default_factory=list)
    skipped_over_budget: int = 0
    skipped_unpriced: int = 0
    skipped_failed: int = Field(default=0, exclude_if=lambda v: not v)
    simulation_error: str | None = Field(default=None, exclude_if=lambda v: v is None)


@dataclass(frozen=True, slots=True)
class AugmentEntry:
    name: str
    augment_type: str
    required_level: int
    limit_count: int | None
    slot_effects: Mapping[str, Sequence[str]]


def _norm(token: str) -> str:
    return token.strip().lower().removesuffix("s")


def load_augment_catalog() -> list[AugmentEntry]:
    """Live Runes and Soul Cores with per-slot effects from the bundled gamedata SQLite."""
    from poe2brain.knowledge.db import GamedataDB

    with GamedataDB() as db:
        rows = db.query_all(
            """
            SELECT name, augment_type, required_level, limit_count, slot_effects_json
            FROM augments
            WHERE is_live_poe2 = 1
              AND augment_type IN ('Rune', 'Soul Core')
              AND name NOT LIKE '[DNT%'
            ORDER BY name
            """
        )
    return [
        AugmentEntry(
            name=str(r["name"]),
            augment_type=str(r["augment_type"]),
            required_level=int(r["required_level"] or 0),
            limit_count=r["limit_count"],
            slot_effects=json.loads(r["slot_effects_json"] or "{}"),
        )
        for r in rows
    ]


def augment_slot_tokens(trade_category: str | None) -> frozenset[str]:
    """Augment effect keys applicable to a Trade2 category (`weapon.crossbow` -> Crossbow,
    Martial Weapon, Weapon, All Equipment)."""
    from poe2brain.trade.item_parser import EE2_CATEGORY_TO_TRADE

    if not trade_category:
        return frozenset()
    tokens = {_norm(k) for k, v in EE2_CATEGORY_TO_TRADE.items() if v == trade_category}
    tokens.add("all equipment")
    if trade_category.startswith("weapon."):
        tokens.add("weapon")
        tokens.add(
            "caster weapon" if trade_category in _CASTER_CATEGORIES else "martial weapon"
        )
    elif trade_category.startswith("armour.") and trade_category != "armour.quiver":
        tokens.add("armour")
    return frozenset(tokens)


def augment_effect_for(
    slot_effects: Mapping[str, Sequence[str]], tokens: frozenset[str]
) -> str | None:
    """Return the most specific matching effect text (exact item class beats family keys)."""
    best: tuple[bool, str] | None = None
    for key, lines in slot_effects.items():
        parts = {_norm(p) for p in _KEY_SPLIT_RE.split(key)}
        if not lines or not parts & tokens:
            continue
        specific = not parts <= _FAMILY_TOKENS
        if best is None or (specific and not best[0]):
            best = (specific, "; ".join(str(x) for x in lines))
    return best[1] if best else None


_EMPTY_RUNE = "Rune: None"


def _socket_state(item_text: str) -> tuple[int, Counter[str]]:
    sockets = 0
    installed: Counter[str] = Counter()
    for line in item_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("Sockets:"):
            sockets = len(stripped.split(":", 1)[1].split())
        elif stripped.startswith("Rune:") and stripped != _EMPTY_RUNE:
            installed[stripped.removeprefix("Rune:").strip()] += 1
    return max(0, sockets - installed.total()), installed


def open_socket_count(item_text: str) -> int:
    """Count empty augment sockets: `Sockets:` minus installed `Rune:` lines (`None` is empty)."""
    return _socket_state(item_text)[0]


def _with_runes(item_text: str, runes: Sequence[str]) -> str:
    """Fill `Rune: None` positions in place, then append after the last socket/rune line."""
    queue = list(runes)
    out: list[str] = []
    insert_at: int | None = None
    for line in item_text.splitlines():
        stripped = line.strip()
        if stripped == _EMPTY_RUNE and queue:
            out.append(f"Rune: {queue.pop(0)}")
        else:
            out.append(line)
        if stripped.startswith(("Sockets:", "Rune:")):
            insert_at = len(out)
    if queue and insert_at is not None:
        out[insert_at:insert_at] = [f"Rune: {r}" for r in queue]
    return "\n".join(out)


@contextmanager
def economy_price_fn(league: str = DEFAULT_LEAGUE) -> Iterator[Callable[[str], float | None]]:
    """Yield a cached economy quote lookup in Exalted and close its client on exit.

    A quote counts only when it is for exactly the requested augment (fuzzy matches such as
    Greater Iron Rune for Iron Rune are rejected); otherwise the price is None, never 0.0.
    """
    from poe2brain.trade.economy import EconomyService, normalize_market_slug

    cache: dict[str, float | None] = {}

    def _price(name: str) -> float | None:
        if name not in cache:
            try:
                quote = econ.get_price(name, league=league)
            except (httpx.HTTPError, OSError):
                quote = None
            exact = quote is not None and normalize_market_slug(name) in {
                normalize_market_slug(quote.name),
                normalize_market_slug(quote.id),
            }
            cache[name] = float(quote.exalted) if exact else None
        return cache[name]

    with EconomyService() as econ:
        yield _price


def recommend_socketables(
    items: Sequence[Mapping[str, Any]],
    *,
    evaluator: CartEvaluator,
    max_unit_price_ex: float,
    price_fn: Callable[[str], float | None],
    character_level: int | None = None,
    top_k: int = 3,
    catalog: Sequence[AugmentEntry] | None = None,
) -> list[SocketableRecommendation]:
    """Rank affordable Runes / Soul Cores for each item's open sockets by PoB2 gain.

    `items` are `{slot, equip_slot, label, item_text, trade_category}`. Every candidate unit
    must cost at most `max_unit_price_ex`; unpriced candidates are skipped, never priced 0.
    Each socketed variant is diffed against the same item with empty sockets, so weapon
    runes (e.g. Iron vs Desert vs penetration cores) compare on real DPS deltas.
    """
    if not math.isfinite(max_unit_price_ex) or max_unit_price_ex < 0:
        raise ValueError(f"max_unit_price_ex must be finite and >= 0: {max_unit_price_ex!r}")
    catalog = load_augment_catalog() if catalog is None else catalog
    recs: list[SocketableRecommendation] = []
    for item in items:
        text = str(item["item_text"])
        open_n, installed = _socket_state(text)
        if open_n <= 0:
            continue
        tokens = augment_slot_tokens(item.get("trade_category"))
        cands: list[tuple[AugmentEntry, str, float, int]] = []
        over = unpriced = 0
        for aug in catalog:
            if character_level is not None and aug.required_level > character_level:
                continue
            fill = open_n
            if aug.limit_count is not None:
                fill = min(fill, aug.limit_count - installed[aug.name])
            if fill <= 0:
                continue
            effect = augment_effect_for(aug.slot_effects, tokens)
            if not effect:
                continue
            unit = price_fn(aug.name)
            if unit is None or not math.isfinite(unit) or unit <= 0:
                unpriced += 1
            elif unit > max_unit_price_ex:
                over += 1
            else:
                cands.append((aug, effect, unit, fill))

        eq = str(item["equip_slot"])
        rows = (
            evaluator.diff_batch(
                [
                    {"id": "__empty__", "targetSlot": eq, "itemText": text},
                    *(
                        {
                            "id": aug.name,
                            "targetSlot": eq,
                            "itemText": _with_runes(text, [aug.name] * fill),
                        }
                        for aug, _, _, fill in cands
                    ),
                ]
            )
            if cands
            else {}
        )
        base_after = (rows.get("__empty__") or {}).get("after") or {}
        sim_error = (
            "PoB2 rejected the empty-socket baseline; socket gains were not simulated."
            if cands and not base_after
            else None
        )
        options: list[SocketableOption] = []
        failed = 0
        for aug, effect, unit, fill in cands if not sim_error else ():
            after = (rows.get(aug.name) or {}).get("after") or {}
            if not after:
                failed += 1
                continue
            dps, ehp = cart_gain(after, base_after)
            total = unit * fill
            gain = None if dps is None and ehp is None else (dps or 0.0) + EHP_WEIGHT * (ehp or 0.0)
            options.append(
                SocketableOption(
                    name=aug.name,
                    augment_type=aug.augment_type,
                    effect=effect,
                    unit_price_ex=unit,
                    sockets_filled=fill,
                    total_cost_ex=total,
                    dps_gain_pct=dps,
                    ehp_gain_pct=ehp,
                    gain_per_ex=round(gain / total, 4) if gain is not None and total > 0 else None,
                )
            )
        options.sort(
            key=lambda o: (
                o.dps_gain_pct is None and o.ehp_gain_pct is None,
                -((o.dps_gain_pct or 0.0) + EHP_WEIGHT * (o.ehp_gain_pct or 0.0)),
                o.total_cost_ex,
                o.name,
            )
        )
        recs.append(
            SocketableRecommendation(
                slot=str(item.get("slot") or eq),
                equip_slot=eq,
                item_label=str(item.get("label") or eq),
                open_sockets=open_n,
                max_unit_price_ex=max_unit_price_ex,
                options=options[:top_k],
                skipped_over_budget=over,
                skipped_unpriced=unpriced,
                skipped_failed=failed,
                simulation_error=sim_error,
            )
        )
    return recs


__all__ = [
    "AugmentEntry",
    "SocketableOption",
    "SocketableRecommendation",
    "augment_effect_for",
    "augment_slot_tokens",
    "economy_price_fn",
    "load_augment_catalog",
    "open_socket_count",
    "recommend_socketables",
]
