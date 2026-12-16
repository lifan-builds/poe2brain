# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Price finishing actions against the occupied affixes on a specific Trade2 base."""

from __future__ import annotations

import math
from collections.abc import Iterator
from itertools import product
from typing import Any

from poe2brain.crafting.auto_target import _DEFAULT_SLOT_CRAFT_BASES, _normalize_pattern
from poe2brain.crafting.mdp_solver import PriceBook
from poe2brain.crafting.mechanics import OmenEffect, OperatorKind, forced_mod_is_fractured
from poe2brain.crafting.pool import (
    CraftingState,
    ModEntry,
    ModPoolEngine,
    OperatorSpec,
    TargetSpec,
    _extract_all_roll_bounds,
)
from poe2brain.crafting.pool_catalog import _split_stat_clauses
from poe2brain.crafting.synthesize import apply_finishing_step, median_roll
from poe2brain.models.common import AffixSide
from poe2brain.models.items import ItemRarity, ModDomain, ParsedItem


def _roll_fraction(text: str, bounds: dict[str, float]) -> float | None:
    """Trade2 compares the average for paired flat damage rolls."""
    rolls = _extract_all_roll_bounds(text)
    low = bounds.get("min", -math.inf)
    high = bounds.get("max", math.inf)
    if not bounds or not rolls:
        return 1.0
    minimum = sum(a for a, _ in rolls) / len(rolls)
    maximum = sum(b for _, b in rolls) / len(rolls)
    if minimum > high or maximum < low:
        return 0.0
    if low <= minimum and maximum <= high:
        return 1.0
    if not all(a.is_integer() and b.is_integer() for a, b in rolls):
        return None
    ranges = [range(int(a), int(b) + 1) for a, b in rolls]
    return sum(low <= sum(r) / len(r) <= high for r in product(*ranges)) / math.prod(
        map(len, ranges)
    )


def _open(state: CraftingState, side: AffixSide) -> bool:
    if side == AffixSide.PREFIX:
        return state.has_open_prefix(ItemRarity.RARE)
    return state.has_open_suffix(ItemRarity.RARE)


def _opposite(side: AffixSide) -> AffixSide:
    return AffixSide.SUFFIX if side == AffixSide.PREFIX else AffixSide.PREFIX


def _removal_lines(item: ParsedItem, state: CraftingState, index: int) -> list[int]:
    # The state parser can join adjacent Trade2 lines into a single hybrid affix.
    explicit = [
        i
        for i, m in enumerate(item.mods)
        if m.domain in (ModDomain.EXPLICIT, ModDomain.FRACTURED, ModDomain.DESECRATED)
    ]
    cursor = 0
    for mod in state.mods[: index + 1]:
        size = 1
        if (
            len(_split_stat_clauses(mod.stat_text)) == 2
            and "\n" not in item.mods[explicit[cursor]].raw_text
        ):
            size = 2
        lines = explicit[cursor : cursor + size]
        cursor += size
    return lines


def _cost(plan: dict[str, Any], base: float, material: float | None) -> None:
    p = plan["hit_probability"]
    replacement = (1 - p) * base
    finish = (material + replacement) / p if material is not None else None
    plan.update(
        success_prob=p,
        craft_material_ex=material,
        base_replacement_cost=replacement,
        expected_finish_exalted=finish,
        expected_total_ex=base + finish if finish is not None else None,
    )


def _operators(engine: ModPoolEngine, state: CraftingState) -> Iterator[OperatorSpec]:
    for kind in (
        OperatorKind.REGULAR_ESSENCE,
        OperatorKind.PERFECT_ESSENCE_OR_ALLOY,
        OperatorKind.DESECRATION_BONE,
        OperatorKind.RESIST_FLUX,
    ):
        for spec in engine.kernel.operators_of_kind(kind):
            if state.rarity not in spec.allowed_rarities:
                continue
            if spec.max_item_level is not None and state.ilvl > spec.max_item_level:
                continue
            if not engine.lever_matches_base_class(state.base, spec.lever):
                continue
            # Legacy alloy tiers remain searchable after their grant has been removed.
            if (
                spec.lever.category == "alloy"
                and state.base.poe2db_slug not in spec.lever.forced_mods
            ):
                continue
            if kind == OperatorKind.REGULAR_ESSENCE and not spec.lever.name.startswith("Greater "):
                continue
            if kind == OperatorKind.DESECRATION_BONE and not spec.lever.name.startswith(
                "Preserved "
            ):
                continue
            yield spec


def semi_recipes(engine: ModPoolEngine, slot: str, ilvl: int) -> dict[str, Any]:
    base = engine.resolve_base(_DEFAULT_SLOT_CRAFT_BASES.get(slot.strip().lower(), slot))
    rows = []
    for rarity in (ItemRarity.MAGIC, ItemRarity.RARE):
        state = CraftingState(base=base, rarity=rarity, ilvl=ilvl)
        for spec in _operators(engine, state):
            if spec.kind == OperatorKind.RESIST_FLUX and rarity == ItemRarity.MAGIC:
                continue
            forced = engine._lookup_forced_mod_entry(base, spec.lever)
            if spec.rule.guaranteed and not forced:
                continue
            rows.append(
                {
                    "lever": spec.lever.name,
                    "kind": spec.kind.value,
                    "rarity": rarity.value,
                    "grant": forced.stat_text if forced else None,
                    "side": forced.affix_side if forced else None,
                    "side_omens": {r.side.value: r.name for r in spec.omen_rules if r.side},
                    "boss_omens": {r.boss: r.name for r in spec.omen_rules if r.boss},
                }
            )
    return {"slot": slot, "base": base.name, "ilvl": ilvl, "recipes": rows}


def finishing_options(
    engine: ModPoolEngine,
    prices: PriceBook,
    item: ParsedItem,
    label: str,
    bounds: dict[str, float],
    side: str | None,
    retained: set[str],
    *,
    base_price: float = 0,
    lever: str | None = None,
    removal_side: str | None = None,
    protected_mod_ids: set[str] | None = None,
    target_ids: frozenset[str] | None = None,
    semi_finished: bool = True,
) -> tuple[list[dict[str, Any]], str | None]:
    if item.item_level is None:
        return [], "Missing item level"
    if (
        item.corrupted
        or item.sanctified
        or item.mirrored
        or item.veiled_desecrated
        or not item.identified
        or item.rarity not in (ItemRarity.RARE, ItemRarity.MAGIC)
    ):
        return [], "Item cannot be finished"
    try:
        state = engine.parse_state_from_item(item)
    except ValueError as exc:
        return [], str(exc)
    if any(m.mod_id.startswith("Unknown_") for m in state.mods) or any(
        m.domain == ModDomain.CRAFTED for m in item.mods
    ):
        return [], "Unresolved existing affix"
    pattern = _normalize_pattern(label)
    existing = {_normalize_pattern(m.stat_text) for m in state.mods}
    if pattern in existing or (target_ids and any(m.mod_id in target_ids for m in state.mods)):
        return [], "Target family already present"
    retained = {_normalize_pattern(m) for m in retained}
    protected = set(protected_mod_ids or ())
    # Aggregate floors refer to contributions from several affixes, including
    # implicits. Keep the contributing explicits without protecting unrelated junk.
    for requirement in tuple(retained):
        if "total" in requirement and "resistance" in requirement:
            elements = ("fire", "cold", "lightning", "chaos")
            tag = next((f"{e}_resistance" for e in elements if e in requirement), "resistance")
            protected.update(m.mod_id for m in state.mods if tag in m.mod_tags)
            retained.remove(requirement)
        elif requirement == "# total maximum life":
            protected.update(m.mod_id for m in state.mods if "life" in m.mod_tags)
            retained.remove(requirement)
    protected.update(m.mod_id for m in state.mods if _normalize_pattern(m.stat_text) in retained)
    if not retained.issubset(existing):
        protected.update(m.mod_id for m in state.mods)

    def matches(mod: ModEntry) -> bool:
        if side and mod.affix_side != side:
            return False
        if target_ids is not None:
            return mod.mod_id in target_ids
        return _normalize_pattern(mod.stat_text) == pattern or (
            not label and lever is not None and lever != "Exalted Orb"
        )

    options = []

    def add(
        spec: OperatorSpec,
        mod: ModEntry,
        probability: float,
        *,
        omens: tuple[str, ...] = (),
        collateral: float = 0,
        removed: int | None = None,
        n: int = 0,
    ) -> None:
        if probability <= 0:
            return
        unit = prices.action_cost(spec.lever, [engine.resolve_lever(o) for o in omens])
        domain = ModDomain.EXPLICIT
        if spec.kind == OperatorKind.DESECRATION_BONE:
            domain = ModDomain.DESECRATED
        elif forced_mod_is_fractured(spec.rule, mod.stat_text):
            domain = ModDomain.FRACTURED
        step = {
            "lever": spec.lever.name,
            "omens": list(omens),
            "remove_indices": _removal_lines(item, state, removed) if removed is not None else [],
            "removed_mod_id": state.mods[removed].mod_id if removed is not None else None,
            "added_mod_id": mod.mod_id,
            "rolled_mod": median_roll(mod.stat_text, bounds),
            "domain": domain.value,
            "rarity": (spec.next_rarity or state.rarity).value,
        }
        plan = {
            "lever": spec.lever.name,
            "omens": list(omens),
            "steps": [step],
            "hit_probability": probability,
            "collateral_remove_probability": collateral,
            "unit_price_exalted": unit,
            "n_removable": n,
            "removal_probability": 1 / n if n else None,
        }
        _cost(plan, base_price, unit)
        options.append(plan)

    tiers = [m for m in engine.get_mod_tiers(state.base.poe2db_slug) if matches(m)]
    if item.rarity == ItemRarity.RARE and lever in (None, "Exalted Orb"):
        exalt = engine.kernel.operator_for(engine.resolve_lever("Exalted Orb"))
        hits = []
        for mod in tiers:
            if mod.source_pool != "normal" or not _open(state, mod.affix_side):
                continue
            odds = engine.evaluate_action(state, {mod.mod_id}, exalt.lever.name)
            fraction = _roll_fraction(mod.stat_text, bounds)
            if odds.hit_probability and fraction:
                hits.append((mod, odds.hit_probability * fraction))
        if hits:
            total = sum(p for _, p in hits)
            cumulative = 0.0
            for mod, p in sorted(hits, key=lambda h: h[0].display_tier):
                cumulative += p
                if cumulative >= total / 2:
                    add(exalt, mod, total)
                    break

    for spec in _operators(engine, state):
        lv = spec.lever
        if lever and lv.name != lever:
            continue
        if spec.kind == OperatorKind.RESIST_FLUX:
            if not semi_finished:
                continue
            choices, _ = engine.kernel.flux_choices(state, spec.rule)
            conversions = []
            for i, dest in choices.items():
                if dest and matches(dest) and state.mods[i].mod_id not in protected:
                    fraction = _roll_fraction(dest.stat_text, bounds)
                    if fraction:
                        conversions.append((dest, i, fraction))
            # Any expendable source meeting the bound succeeds. Render the median
            # successful tier when several sources can supply it.
            if conversions:
                total = sum(f for _, _, f in conversions)
                cumulative = 0.0
                for dest, i, fraction in sorted(conversions, key=lambda c: c[0].display_tier):
                    cumulative += fraction
                    if cumulative >= total / 2:
                        add(
                            spec,
                            dest,
                            total / len(choices),
                            removed=i,
                            n=len(choices),
                            collateral=sum(state.mods[j].mod_id in protected for j in choices)
                            / len(choices),
                        )
                        break
            continue
        if spec.kind == OperatorKind.DESECRATION_BONE:
            if not (label or target_ids):
                continue
            if not semi_finished or state.has_desecrated or state.has_abyss_mark:
                continue
            for mod in tiers:
                if mod.source_pool != "desecrated" or not _open(state, mod.affix_side):
                    continue
                omens = [r.name for r in spec.omen_rules if r.boss and r.boss == mod.boss_tag]
                if _open(state, _opposite(mod.affix_side)):
                    omens.extend(r.name for r in spec.omen_rules if r.side == mod.affix_side)
                odds = engine.evaluate_action(state, {mod.mod_id}, lv.name, omens)
                fraction = _roll_fraction(mod.stat_text, bounds)
                if fraction:
                    add(spec, mod, odds.hit_probability * fraction, omens=tuple(omens))
            continue
        mod = engine._lookup_forced_mod_entry(state.base, lv)
        if not mod or not matches(mod):
            continue
        fraction = _roll_fraction(mod.stat_text, bounds)
        if not fraction:
            continue
        if spec.kind == OperatorKind.REGULAR_ESSENCE:
            odds = engine.evaluate_action(state, {mod.mod_id}, lv.name)
            add(spec, mod, odds.hit_probability * fraction)
            continue
        # Removal and grant can be on different sides. Price a specific disposable
        # affix, keeping fractures out of the denominator and protected rolls in it.
        sides = [
            r
            for r in spec.omen_rules
            if OmenEffect.SIDE_ONLY in r.effects and (not removal_side or r.side == removal_side)
        ]
        for rule in sides if semi_finished else [None]:
            indices = engine._removable_indices(state, side_constraint=rule.side if rule else None)
            names = (rule.name,) if rule else ()
            for i in indices:
                if state.mods[i].mod_id in protected:
                    continue
                keep = {state.mods[j].mod_id for j in indices if j != i}
                odds = engine.evaluate_action(
                    state, {mod.mod_id}, lv.name, list(names), protected_mod_ids=keep
                )
                add(
                    spec,
                    mod,
                    odds.hit_probability * fraction,
                    omens=names,
                    removed=i,
                    n=len(indices),
                    collateral=odds.collateral_remove_probability,
                )

    options.sort(key=lambda o: (o["expected_finish_exalted"] or math.inf, -o["hit_probability"]))
    return options, None if options else "No eligible craft reaches this roll"


def evaluate_finishing_plan(
    engine: ModPoolEngine,
    prices: PriceBook,
    item: ParsedItem,
    target_spec: TargetSpec | dict[str, Any],
    *,
    max_steps: int = 2,
) -> dict[str, Any] | None:
    """Cheapest eligible plan. A second target ('then') must keep the first grant."""
    if max_steps < 1:
        return None
    target = (
        {"target_ids": target_spec.matching_mod_ids, "side": target_spec.affix_side}
        if isinstance(target_spec, TargetSpec)
        else dict(target_spec)
    )
    follow = target.pop("then", None)
    base = target.get("base_price", 0)
    retained = set(target.pop("retained", ()))
    plans, _ = finishing_options(
        engine,
        prices,
        item,
        target.pop("label", ""),
        target.pop("bounds", {}),
        target.pop("side", None),
        retained,
        **target,
    )
    if not follow or not plans:
        return plans[0] if plans else None
    combined = []
    for plan in plans:
        step = plan["steps"][0]
        keep = set(target.get("protected_mod_ids", ())) | {step["added_mod_id"]}
        keep.update(follow.get("protected_mod_ids", ()))
        rest = evaluate_finishing_plan(
            engine,
            prices,
            apply_finishing_step(item, step),
            {
                **follow,
                "protected_mod_ids": keep,
                "base_price": base,
                "retained": retained.union([step["rolled_mod"]], follow.get("retained", ())),
            },
            max_steps=max_steps - 1,
        )
        if rest is None:
            continue
        p = plan["hit_probability"]
        material = None
        if plan["craft_material_ex"] is not None and rest["craft_material_ex"] is not None:
            material = plan["craft_material_ex"] + p * rest["craft_material_ex"]
        plan["steps"].extend(rest["steps"])
        plan["hit_probability"] *= rest["hit_probability"]
        _cost(plan, base, material)
        combined.append(plan)
    return min(combined, key=lambda o: o["expected_total_ex"] or math.inf, default=None)
