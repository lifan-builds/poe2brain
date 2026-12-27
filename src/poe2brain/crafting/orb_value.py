# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tier-weighted single-step crafting deltas against the pasted PoB item."""

from __future__ import annotations

import math
from collections.abc import Iterator
from functools import lru_cache
from itertools import combinations, islice, zip_longest
from typing import TYPE_CHECKING, Any

from poe2brain.crafting.mechanics import OmenFlags, OperatorKind
from poe2brain.crafting.pool import (
    CraftingMod,
    CraftingState,
    ModEntry,
    ModPoolEngine,
    OperatorSpec,
)
from poe2brain.crafting.steps import resolve_step, roll_text, rolled_state
from poe2brain.models.enums import ItemRarity
from poe2brain.models.items import EXPLICIT_DOMAINS
from poe2brain.pob.gear_score import _FIELDS, requirement_losses
from poe2brain.pob.slots import normalize_slot_name
from poe2brain.trade.item_parser import parse_clipboard_item, parsed_item_to_pob2_text

if TYPE_CHECKING:
    from poe2brain.pob import BuildService

_MAX_OUTCOMES = 60
_IMPACT_TAGS = {"damage", "critical", "speed", "gem", "life", "defences", "resistance", "attribute"}


def _draw(pool: list[tuple[ModEntry, int]]) -> Iterator[tuple[ModEntry, float]]:
    total = sum(w for _, w in pool)
    for entry, weight in pool:
        yield entry, weight / total


def _branches(
    engine: ModPoolEngine,
    state: CraftingState,
    spec: OperatorSpec,
    flags: OmenFlags,
) -> Iterator[tuple[tuple[int, ...], tuple[ModEntry, ...], float]]:
    """Yield removed affix indices, added tiers and unconditional branch probability."""
    if spec.kind == OperatorKind.EXALT:

        def pool_for(item: CraftingState) -> list[tuple[ModEntry, int]]:
            return engine.eligible_pool(
                item,
                side_constraint=flags.side_con,
                min_mod_level=spec.min_mod_level,
                use_catalyst=flags.has_catalysing,
            )

        for first, p in _draw(pool_for(state)):
            if flags.has_greater_exalt:
                sub = state.clone()
                sub.mods.append(CraftingMod.from_entry(first))
                pool = pool_for(sub)
                if pool:
                    for second, q in _draw(pool):
                        yield (), (first, second), p * q
                    continue
            yield (), (first,), p
    elif spec.kind == OperatorKind.RESIST_FLUX:
        choices, reason = engine.kernel.flux_choices(state, spec.rule)
        if not choices or None in choices.values():
            raise ValueError(reason or "No equivalent resistance tier in the synced pool")
        for idx, dest in choices.items():
            yield (idx,), (dest,), 1 / len(choices)
    elif spec.kind == OperatorKind.REGULAR_ESSENCE:
        entry = engine._lookup_forced_mod_entry(state.base, spec.lever)
        if entry and engine.kernel.can_apply_forced_mod(state, entry, ItemRarity.RARE):
            yield (), (entry,), 1.0
    elif spec.kind == OperatorKind.PERFECT_ESSENCE_OR_ALLOY:
        pools = engine.kernel._forced_pools_after_removal(state, spec.lever, flags.side_con)
        if any(pools.values()):
            for idx, pool in pools.items():
                if not pool:
                    yield (idx,), (), 1 / len(pools)
                for entry, q in _draw(pool):
                    yield (idx,), (entry,), q / len(pools)
    elif spec.kind in (OperatorKind.ANNUL, OperatorKind.CHAOS):
        eligible = engine._removable_indices(
            state,
            side_constraint=flags.side_con,
            only_desecrated=flags.has_light,
            whittling=flags.has_whittling,
        )
        count = 2 if flags.has_greater_annul and len(eligible) >= 2 else 1
        for removed in combinations(eligible, count):
            p = 1 / math.comb(len(eligible), count)
            if spec.kind == OperatorKind.ANNUL:
                yield removed, (), p
            else:
                sub = state.clone()
                sub.mods.pop(removed[0])
                pool = engine.eligible_pool(sub, min_mod_level=spec.min_mod_level)
                if not pool:
                    yield removed, (), p
                for entry, q in _draw(pool):
                    yield removed, (entry,), p * q
    else:
        raise ValueError(f"Orb valuation does not model {spec.lever.name}.")


def _select(
    engine: ModPoolEngine, state: CraftingState, spec: OperatorSpec, flags: OmenFlags
) -> tuple[list[dict[str, Any]], int]:
    # Order does not matter to PoB. Merge both orders of a double draw before ranking.
    groups = {}
    midpoint = lru_cache(None)(roll_text)
    for removed, added, p in _branches(engine, state, spec, flags):
        kept = tuple(m.stat_text for i, m in enumerate(state.mods) if i not in removed)
        rolls = tuple(midpoint(m.stat_text) for m in added)
        key = tuple(sorted(kept + rolls))
        if key in groups:
            groups[key]["probability"] += p
            continue
        groups[key] = {
            "removed": [state.mods[i].stat_text for i in removed],
            "added": list(rolls),
            "tiers": [m.display_tier for m in added],
            "probability": p,
            "lines": kept + rolls,
            "impact": sum(
                1 / m.display_tier for m in added if _IMPACT_TAGS.intersection(m.mod_tags)
            ),
        }
    if not groups:
        raise ValueError(f"No eligible outcomes for {spec.lever.name}.")
    # Each Chaos removal is equally likely. A smaller replacement pool can otherwise
    # crowd every other removal out of the batch, hiding the loss of a required stat.
    by_removal = {}
    for row in sorted(groups.values(), key=lambda r: (-r["probability"], -r["impact"])):
        by_removal.setdefault(tuple(row["removed"]), []).append(row)
    if len(groups) > _MAX_OUTCOMES:
        # Spend a fifth of the budget on high-tier offensive and defensive affixes.
        split = _MAX_OUTCOMES * 4 // (5 * len(by_removal))
        for branch in by_removal.values():
            branch[split:] = sorted(branch[split:], key=lambda r: -r["impact"])
    ranked = (r for batch in zip_longest(*by_removal.values()) for r in batch if r)
    return list(islice(ranked, _MAX_OUTCOMES)), len(groups)


def _summary(rows: list[dict[str, Any]], key: str) -> dict[str, float] | None:
    values = sorted((r[key], r["probability"]) for r in rows if r[key] is not None)
    if not values:
        return None
    mass = math.fsum(p for _, p in values)
    result = {
        "mass": mass,
        "expected": math.fsum(x * p for x, p in values) / mass,
        "chance_improved": math.fsum(p for x, p in values if x > 0) / mass,
    }
    cumulative = 0
    for value, p in values:
        cumulative += p
        for q in (10, 50, 90):
            if cumulative >= mass * q / 100:
                result.setdefault(f"p{q}", value)
    return result


def execute_orb_value(
    service: BuildService,
    *,
    item_text: str,
    equip_slot: str,
    slot: str,
    orb: str,
    omens: list[str] | None = None,
) -> dict[str, Any]:
    item = parse_clipboard_item(item_text)
    with ModPoolEngine() as engine:
        state = rolled_state(engine, item)
        spec, flags = resolve_step(engine, state, orb, omens or [])
        rows, count = _select(engine, state, spec, flags)

    equip_slot = normalize_slot_name(equip_slot)
    # Header keeps actual quality, sockets, enchants, runes and implicits.
    header = item.model_copy(
        update={
            "rarity": spec.next_rarity or item.rarity,
            "mods": [m for m in item.mods if m.domain not in EXPLICIT_DOMAINS],
        }
    )
    prefix = parsed_item_to_pob2_text(header)
    texts = [parsed_item_to_pob2_text(item)]
    for row in rows:
        texts.append(prefix + "\n".join(row.pop("lines")) + "\n")
        del row["impact"]
    batch = service.bridge.call(
        "diff_items_batch",
        {
            "slot": slot,
            "fields": [*_FIELDS, "EffectiveDPS", "SpiritUnreserved"],
            "items": [{"targetSlot": equip_slot, "itemText": text} for text in texts],
        },
    )
    baseline, *results = batch["results"]
    if not baseline["ok"]:
        raise ValueError(f"PoB could not evaluate the pasted item in {equip_slot}.")
    before = baseline["after"]
    modeled = []
    for row, result in zip(rows, results, strict=True):
        if not result["ok"]:
            continue
        after = result["after"]
        for name, stat in (("delta_dps", "EffectiveDPS"), ("delta_ehp", "TotalEHP")):
            a, b = after[stat], before[stat]
            row[name] = a - b if a is not None and b is not None else None
        if row["delta_dps"] is None and row["delta_ehp"] is None:
            continue
        losses, brick = requirement_losses(before, after)
        a, b = after["SpiritUnreserved"], before["SpiritUnreserved"]
        if a is not None and b is not None and a < min(b, 0):
            losses["Spirit"] = min(b, 0) - a
            brick = True
        row.update(brick=brick, deficits=losses)
        modeled.append(row)
    mass = math.fsum(r["probability"] for r in modeled)
    brick_mass = math.fsum(r["probability"] for r in modeled if r["brick"] is not None)
    return {
        "slot": slot,
        "equip_slot": equip_slot,
        "orb": spec.lever.name,
        "omens": omens or [],
        "baseline": {"dps": before["EffectiveDPS"], "ehp": before["TotalEHP"]},
        "method": "Rounded tier midpoints. Statistics conditional on measured probability mass.",
        "outcome_count": count,
        "evaluations": len(rows),
        "unmodeled_mass": max(0, 1 - mass),
        "delta_dps": _summary(modeled, "delta_dps"),
        "delta_ehp": _summary(modeled, "delta_ehp"),
        "brick_mass_measured": brick_mass,
        "chance_brick": (
            math.fsum(r["probability"] for r in modeled if r["brick"]) / brick_mass
            if brick_mass
            else None
        ),
        "outcomes": modeled,
    }
