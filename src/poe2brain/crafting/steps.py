# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Concrete rolls and legal single-currency actions on player items."""

from __future__ import annotations

import random
import re
from dataclasses import replace

from poe2brain.crafting.mechanics import OmenFlags
from poe2brain.crafting.pool import CraftingState, ModPoolEngine, OperatorSpec
from poe2brain.crafting.pool_catalog import _RANGE_OR_NUM_TOKEN_RE, _split_stat_clauses
from poe2brain.models.items import ParsedItem


def rolled_state(engine: ModPoolEngine, item: ParsedItem) -> CraftingState:
    """Preserve actual rolls when the catalog matches a tier or joins a hybrid affix."""
    if item.item_level is None or item.item_level < 1:
        raise ValueError("Provide an item with its Item Level.")
    if not item.identified or item.corrupted or item.mirrored or item.sanctified:
        raise ValueError("Use an identified, modifiable item.")
    state = engine.parse_state_from_item(item)
    explicit = iter(
        line for mod in item.crafting_mods() for line in _split_stat_clauses(mod.raw_text)
    )
    for i, mod in enumerate(state.mods):
        lines = [next(explicit) for _ in _split_stat_clauses(mod.stat_text)]
        state.mods[i] = replace(mod, stat_text="\n".join(lines))
    return state


def resolve_step(
    engine: ModPoolEngine, state: CraftingState, action: str, omens: list[str]
) -> tuple[OperatorSpec, OmenFlags]:
    lever = engine.resolve_lever(action)
    kernel = engine.kernel
    kernel.validate_preconditions(state, lever)
    spec = kernel.operator_for(lever)
    if not spec or spec.rule.unmodeled_outcomes:
        raise ValueError(f"Unmodeled currency action: {lever.name}")
    # The planner filters out some guaranteed grants (e.g. an Abyss mark).
    # Explicit grants are checked against their forced pool at the draw itself.
    if state.rarity not in spec.allowed_rarities or (
        not spec.rule.guaranteed and not kernel._operator_fits(spec, state, None)
    ):
        raise ValueError(f"Cannot apply {lever.name} to this {state.rarity} {state.base.name}.")
    entries = [engine.resolve_lever(om) for om in omens]
    for entry in entries:
        if entry.lever_id not in spec.compatible_omens:
            raise ValueError(f"{entry.name} is incompatible with {lever.name}.")
    if len({om.omen_side_constraint for om in entries if om.omen_side_constraint}) > 1:
        raise ValueError("Conflicting Omen sides.")
    flags = spec.omen_flags(entries)
    if flags.has_catalysing and not (state.catalyst_tag and state.quality):
        raise ValueError("Catalysing requires catalyst quality.")
    return spec, flags


def roll_text(text: str, rng: random.Random | None = None) -> str:
    """Sample each synced range at its stated precision, or take its rounded midpoint."""

    def roll(match: re.Match[str]) -> str:
        if match["num"] is not None:
            return match[0]
        bounds = match["lo"], match["hi"]
        scale = 10 ** max(len(v.partition(".")[2]) for v in bounds)
        lo, hi = sorted(round(float(v) * scale) for v in bounds)
        value = rng.randint(lo, hi) if rng else round((lo + hi) / 2)
        return f"{value / scale:g}"

    return _RANGE_OR_NUM_TOKEN_RE.sub(roll, "\n".join(_split_stat_clauses(text)))
