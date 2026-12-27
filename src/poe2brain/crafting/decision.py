# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Compare single-action omen costs and full retry routes."""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

from poe2brain.config import POE2_PATCH
from poe2brain.crafting.mdp_solver import PriceBook
from poe2brain.crafting.mechanics import OperatorKind, fracture_excludes_desecrated
from poe2brain.crafting.odds import compute_confidence_tries
from poe2brain.crafting.planner import CraftingPlanner
from poe2brain.crafting.pool import CraftingMod, CraftingState, LeverEntry, ModPoolEngine
from poe2brain.crafting.pool_catalog import (
    _RANGE_OR_NUM_TOKEN_RE,
    TargetSpec,
    _extract_primary_roll_bounds,
)


def compare_omen_costs(
    planner: CraftingPlanner,
    state: CraftingState,
    lever: LeverEntry,
    target: str,
    prices: dict[str, float] | None,
    *,
    synthetic: bool,
    side_split: bool,
    protect_existing: bool,
) -> dict[str, Any]:
    engine = planner.engine
    spec = engine.kernel.operator_for(lever)
    if (
        not spec
        or spec.rule.unmodeled_outcomes
        or spec.kind
        not in {
            OperatorKind.EXALT,
            OperatorKind.REGAL,
            OperatorKind.AUGMENT,
            OperatorKind.TRANSMUTE,
            OperatorKind.CHAOS,
            OperatorKind.FRACTURE,
            OperatorKind.REGULAR_ESSENCE,
            OperatorKind.PERFECT_ESSENCE_OR_ALLOY,
        }
    ):
        raise ValueError(f"No single-step comparison model for {lever.name}")
    engine.kernel.validate_preconditions(state, lever)
    if state.rarity not in spec.allowed_rarities:
        raise ValueError(f"Requires {' or '.join(r.value for r in spec.allowed_rarities)} item")
    slug = state.base.poe2db_slug
    goal = engine.resolve_target(slug, target, ilvl=max(100, state.ilvl))
    ids = set(goal.matching_mod_ids)
    protected = set()
    if protect_existing and not synthetic:
        protected = {m.mod_id for m in planner._identify_implicit_protected_mods(state, [goal])}
    book = PriceBook.build(prices, use_fallback_prices=False)
    choices = [
        None,
        *(r.name for r in spec.omen_rules if engine.kernel._omen_fits(spec, r, state, False)),
    ]
    rows = []
    baseline_ev = None
    for name in choices:
        result = engine.evaluate_action(
            state,
            ids,
            lever.name,
            [name] if name else None,
            protected_mod_ids=protected,
            side_split=side_split,
        )
        p = result.hit_probability
        cost = book.action_cost(lever, result.omens)
        ev = cost / p if p and cost is not None else None
        if name is None:
            baseline_ev = ev
        ceiling = None
        if name and p and baseline_ev is not None:
            ceiling = baseline_ev * p - book.price_of(lever)
        rows.append(
            dict(
                omen=name,
                probability=p,
                step_ex=cost,
                expected_currency_ex=ev,
                break_even_omen_ex=ceiling,
                protected_loss=result.collateral_remove_probability,
                tries_90=compute_confidence_tries(p)["tries_90"],
                note=result.notes,
            )
        )
    priced = [r for r in rows if r["expected_currency_ex"] is not None and r["protected_loss"] == 0]
    best = min(priced, key=lambda r: r["expected_currency_ex"], default=None)
    coverage: dict[str, Any] = {"operator": spec.kind.value, "rarity": state.rarity.value}
    if spec.kind == OperatorKind.FRACTURE:
        coverage.update(
            min_mods=spec.rule.min_mods,
            excludes_desecrated=fracture_excludes_desecrated(spec.rule),
            one_attempt_per_item=True,
        )
    elif spec.rule.guaranteed:
        coverage.update(removes=spec.rule.removes, guaranteed=True)
    else:
        levels = [
            m.required_level
            for m in goal.matching_entries
            if m.source_pool == "normal" and m.weight > 0 and m.required_level >= spec.min_mod_level
        ]
        coverage.update(mod_floor=spec.min_mod_level, target_unlock_ilvl=min(levels, default=None))
        if levels and synthetic and spec.kind == OperatorKind.EXALT:
            # Include both affix sides: an unrestricted Exalt's denominator can
            # change when a tier on the opposite side unlocks.
            start = max(min(levels), state.base.drop_level, 1)
            if start <= state.ilvl:
                breaks = {
                    start,
                    *(
                        m.required_level
                        for m in engine.get_mod_tiers(slug, "normal")
                        if m.weight and start < m.required_level <= state.ilvl
                    ),
                }
                check = state.clone()
                for row in rows:

                    def probability(level: int, omen: str | None = row["omen"]) -> float:
                        check.ilvl = level
                        return engine.evaluate_action(
                            check,
                            ids,
                            lever.name,
                            [omen] if omen else None,
                            side_split=side_split,
                        ).hit_probability

                    p, level = max((probability(i), -i) for i in breaks)
                    row["best_ilvl"] = -level if p else None
                    row["best_probability"] = p
    return dict(
        base_type=state.base.name,
        ilvl=state.ilvl,
        target=goal.label,
        lever=lever.name,
        patch=POE2_PATCH,
        source="SQLite crafting_levers + mod_tiers",
        rules=coverage,
        confidence="synthetic starting item" if synthetic else "conditional on parsed item",
        cost_scope="Independent identical starts, currency only. Excludes base and reset costs.",
        side_split=side_split,
        choices=rows,
        lowest_priced_safe_action=(best["omen"] or "no_omen") if best else None,
    )


_MAX_EXACT_P90_TERMS = 50_000


def _retry_p90(c: float, a: float, p: float, q: float) -> float | None:
    """Cost through first success. Early failures pay c, other attempts pay c+a."""
    tries = compute_confidence_tries(p)["tries_90"]
    if round(a * 10**9) == 0 or q == 1:
        return (c + a) * tries
    if q == p:
        return c * tries + a
    if round(c * 10**9) == 0:
        return a * compute_confidence_tries(p / q)["tries_90"]

    # Reserve the successful attempt. Sum paths crossing the remaining budget
    # with one more early or late failure. Each path crosses exactly once.
    unit = 10**9
    early = round(c * unit)
    late = early + round(a * unit)
    log_e, log_l = math.log1p(-q), math.log(q - p)

    # The probability of surviving this many failures is below machine precision.
    last = math.ceil(-40 / math.log1p(-p))
    max_budget = (tries - 1) * late
    if min(last, max_budget // early) > _MAX_EXACT_P90_TERMS:
        return None

    def mass(i: int, j: int) -> float:
        return math.exp(
            math.lgamma(i + j + 1) - math.lgamma(i + 1) - math.lgamma(j + 1) + i * log_e + j * log_l
        )

    def exceeds(budget: int) -> float:
        # For fixed j, exactly one i lies within an early failure of the boundary.
        early_tail = math.fsum(
            mass((budget - j * late) // early, j) for j in range(min(last, budget // late) + 1)
        )
        late_tail = math.fsum(
            mass(i, (budget - i * early) // late) for i in range(min(last, budget // early) + 1)
        )
        return (1 - q) * early_tail + (q - p) * late_tail

    lo, hi = -1, max_budget
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if exceeds(mid) > 0.1 + 1e-12:
            lo = mid
        else:
            hi = mid
    return (hi + late) / unit


def _hit_fractions(goal: TargetSpec) -> dict[str, float]:
    """A tier can straddle the requested primary roll. Count only qualifying values."""
    if goal.min_roll is None:
        return dict.fromkeys(goal.matching_mod_ids, 1.0)
    hits = {}
    for mod in goal.matching_entries:
        bounds = _extract_primary_roll_bounds(mod.stat_text)
        if not bounds or bounds[1] < goal.min_roll:
            continue
        low, high = bounds
        if low >= goal.min_roll:
            hits[mod.mod_id] = 1.0
            continue
        match = next(m for m in _RANGE_OR_NUM_TOKEN_RE.finditer(mod.stat_text) if m["lo"])
        scale = 10 ** max(len(match[v].partition(".")[2]) for v in ("lo", "hi"))
        first = math.ceil(Decimal(str(goal.min_roll)) * scale)
        hits[mod.mod_id] = (round(high * scale) - first + 1) / (round((high - low) * scale) + 1)
    return hits


class RollPlan(BaseModel, extra="forbid"):
    """Roll one or two missing affixes. Continue only if the first roll hits a target."""

    base: str | None = None
    ilvl: int = Field(default=82, ge=1)
    item_text: str | None = None
    targets: list[str] = Field(min_length=1, max_length=2)
    currencies: list[str] = Field(min_length=1, max_length=2)

    def odds(self, engine: ModPoolEngine) -> tuple[float, float]:
        from poe2brain.crafting.steps import resolve_step, rolled_state
        from poe2brain.trade.item_parser import parse_clipboard_item

        if bool(self.base) == bool(self.item_text) or len(self.targets) != len(self.currencies):
            raise ValueError("Give a base or item_text and one currency per missing target.")
        if self.item_text:
            state = rolled_state(engine, parse_clipboard_item(self.item_text))
            if state.unresolved_sides:
                raise ValueError(
                    "Cannot calculate roll odds with unknown affix sides. Paste advanced item text."
                )
        else:
            state = CraftingState(base=engine.resolve_base(self.base), ilvl=self.ilvl)
        targets = [engine.resolve_item_target(state, target) for target in self.targets]
        fractions = [_hit_fractions(target) for target in targets]
        if len(fractions) == 2 and fractions[0].keys() & fractions[1].keys():
            raise ValueError("Choose distinct affix targets.")

        def pool(start: CraftingState, currency: str):
            spec, _ = resolve_step(engine, start, currency, [])
            if spec.kind not in (
                OperatorKind.TRANSMUTE,
                OperatorKind.AUGMENT,
                OperatorKind.REGAL,
                OperatorKind.EXALT,
            ):
                raise ValueError("Use a single-draw currency for each roll.")
            rarity = spec.next_rarity or start.rarity
            return rarity, engine.eligible_pool(
                start, target_rarity=rarity, min_mod_level=spec.min_mod_level
            )

        rarity, first = pool(state, self.currencies[0])
        total = sum(w for _, w in first)
        hits = 0
        successes = []
        for mod, weight in first:
            goal = fractions[0] if mod.mod_id in fractions[0] else fractions[-1]
            hit = weight * goal.get(mod.mod_id, 0)
            if not hit:
                continue
            hits += hit
            if len(fractions) == 1:
                successes.append(hit)
                continue
            remaining = fractions[1] if goal is fractions[0] else fractions[0]
            next_state = state.clone()
            next_state.rarity = rarity
            next_state.mods.append(CraftingMod.from_entry(mod))
            _, second = pool(next_state, self.currencies[1])
            if second:
                hits2 = sum(w * remaining.get(entry.mod_id, 0) for entry, w in second)
                successes.append(hit * hits2 / sum(w for _, w in second))
        if not any(successes):
            raise ValueError("No eligible sequence can roll these targets.")
        return math.fsum(successes) / total, hits / total


class RetryRoute(BaseModel, extra="forbid", allow_inf_nan=False):
    """One independent attempt, including the price of a replacement base."""

    base_ex: float = Field(ge=0)
    attempt_ex: float = Field(ge=0)
    success: float | None = Field(default=None, gt=0, le=1)
    rolls: RollPlan | None = None
    continue_chance: float | None = Field(default=None, gt=0, le=1)
    continue_ex: float = Field(default=0, ge=0)
    finish_ex: float = Field(default=0, ge=0)

    def quote(self, finished: float | None) -> dict[str, Any]:
        if self.rolls is not None:
            if self.success is not None or self.continue_chance is not None:
                raise ValueError("Choose calculated rolls or supplied probabilities.")
            if len(self.rolls.currencies) == 2 and "continue_ex" not in self.model_fields_set:
                raise ValueError("Provide continue_ex for the second roll.")
            with ModPoolEngine() as engine:
                p, q = self.rolls.odds(engine)
        elif self.success is not None:
            p, q = self.success, self.continue_chance or 1.0
        else:
            raise ValueError("Provide rolls or a joint success probability.")
        if p > q:
            raise ValueError("Overall success cannot exceed the chance of continuing.")
        materials = self.attempt_ex + q * self.continue_ex
        c = self.base_ex + self.attempt_ex
        p90 = _retry_p90(c, self.continue_ex, p, q)
        return {
            **self.model_dump(exclude_none=True),
            "success": p,
            "continue_chance": q,
            "ev_ex": (self.base_ex + materials) / p + self.finish_ex,
            "p90_ex": p90 + self.finish_ex if p90 is not None else None,
            "base_breakeven_ex": (finished - self.finish_ex) * p - materials
            if finished is not None
            else None,
        }


def compare_route_costs(
    *,
    finished_ex: float | None = None,
    semi_finished: dict[str, Any] | None = None,
    from_zero: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare a finished ask to retrying a semi-finished item or a white/blue base."""
    if finished_ex is not None and (not math.isfinite(finished_ex) or finished_ex <= 0):
        raise ValueError("Use a positive finished price in Exalted.")
    routes = {
        name: RetryRoute.model_validate(spec).quote(finished_ex) if spec is not None else None
        for name, spec in (("semi_finished", semi_finished), ("from_zero", from_zero))
    }
    ev = {name: row["ev_ex"] for name, row in routes.items() if row is not None}
    flip = min(ev.values(), default=None)
    if finished_ex is not None:
        ev = {"finished": finished_ex, **ev}
    return {
        "finished_ex": finished_ex,
        **routes,
        "finished_breakeven_ex": flip,
        "winner": min(ev, key=ev.get) if ev else None,
        "assumptions": "Independent retries at the same price, zero resale on misses. "
        "Buy finished at or below the lowest crafting EV. Gold excluded.",
    }
