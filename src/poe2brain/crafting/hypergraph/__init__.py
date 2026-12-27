# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Hypergraph Stochastic Shortest Path (SSP) v2 PoE2 crafting solver.

Supports:
- Conjunctive ``--want`` targets combined with disjunctive ``M-of-N`` ``--flex`` target groups
- ``--jackpot`` high-value alternative hits with stop-and-sell resale credit (``resale_ex``)
- Compressed hypergraph state transitions over active PoE2 currency/omen/essence/bone levers
- Exact Tarjan-SCC sparse-linear Howard Policy Iteration for expected cost, clicks, and restarts
- Multi-profile Pareto recommendations: ``optimal_ev``, ``safe_steady``, and ``low_click``
- Exact continue-vs-restart stop-loss evaluation from any half-crafted item state
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Literal

from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.crafting._linalg import (
    solve_multi_rhs_linear as _solve_multi_rhs_linear,
)
from poe2brain.crafting.hypergraph.graph_builder import _GraphBuilderMixin
from poe2brain.crafting.hypergraph.models import (
    FlexGroupSpec,
    HypergraphPlanSolution,
    HyperState,
    JackpotSpec,
    _estimate_jackpot_resale_ex,
    _guard_removed_lever_in_target,
    parse_flex_expression,
    parse_jackpot_expression,
)
from poe2brain.crafting.hypergraph.policy_solver import _PolicySolverMixin
from poe2brain.crafting.hypergraph.transitions import _TransitionsMixin
from poe2brain.crafting.mdp_solver import PriceBook, transfer_preview
from poe2brain.crafting.pool import (
    BaseItemEntry,
    CraftingState,
    ModPoolEngine,
    TargetSpec,
)
from poe2brain.models.crafting import (
    CraftActionEval,
    CraftPlanV2Result,
    FlexTargetGroupResult,
    JackpotValuationResult,
    TradeVsCraftComparison,
)
from poe2brain.models.items import ItemRarity, ParsedItem

__all__ = [
    "FlexGroupSpec",
    "HyperState",
    "HypergraphPlanSolution",
    "HypergraphSspSolver",
    "JackpotSpec",
    "_estimate_jackpot_resale_ex",
    "_guard_removed_lever_in_target",
    "_solve_multi_rhs_linear",
    "parse_flex_expression",
    "parse_jackpot_expression",
    "plan_craft_v2",
]


class HypergraphSspSolver(_GraphBuilderMixin, _TransitionsMixin, _PolicySolverMixin):
    """Exact Hypergraph Stochastic Shortest Path solver with M-of-N flex & jackpot credit."""


def plan_craft_v2(
    engine: ModPoolEngine,
    *,
    base: str | BaseItemEntry,
    ilvl: int = 82,
    want_mods: Sequence[str] = (),
    flex_exprs: Sequence[str] = (),
    jackpot_exprs: Sequence[str] = (),
    blocked_mods: Sequence[str] = (),
    currency_prices_ex: Mapping[str, float] | None = None,
    pricing: Mapping[str, Any] | None = None,
    starting_state: CraftingState | ParsedItem | None = None,
    base_cost_ex: float = 0.0,
    buy_price_ex: float | None = None,
    trade_url: str | None = None,
    league: str = DEFAULT_LEAGUE,
    n_sims: int = 2500,
    seed: int = 42,
    use_fallback_prices: bool = True,
    exploit_mode: bool = False,
) -> CraftPlanV2Result:
    """Solve a PoE2 Hypergraph SSP v2 craft plan with `--want`, `--flex`, and `--jackpot`."""
    wants = [w.strip() for w in want_mods if w and w.strip()]
    flexes = [f.strip() for f in flex_exprs if f and f.strip()]
    jps_raw = [j.strip() for j in jackpot_exprs if j and j.strip()]
    if not wants and not flexes:
        raise ValueError("Provide at least one --target/--want or --flex modifier goal.")
    if base_cost_ex < 0:
        raise ValueError(f"base_cost_ex must be >= 0, got {base_cost_ex}.")

    for expr in wants:
        _guard_removed_lever_in_target(engine, expr)

    if isinstance(starting_state, CraftingState):
        init_state = starting_state.clone()
    elif isinstance(starting_state, ParsedItem):
        from poe2brain.crafting.steps import rolled_state

        init_state = rolled_state(engine, starting_state)
    else:
        b_entry = base if isinstance(base, BaseItemEntry) else engine.resolve_base(base)
        init_state = CraftingState(base=b_entry, ilvl=ilvl, rarity=ItemRarity.NORMAL)
    if init_state.unresolved_sides:
        raise ValueError("Cannot plan with unknown affix sides. Paste advanced item text.")

    slug = init_state.base.poe2db_slug
    eff_ilvl = init_state.ilvl

    price_book = PriceBook.build(
        dict(currency_prices_ex) if currency_prices_ex is not None else None,
        use_fallback_prices=use_fallback_prices,
    )

    want_specs = [engine.resolve_item_target(init_state, w) for w in wants]

    flex_raw_groups: list[tuple[int, str, list[TargetSpec]]] = []
    for f_expr in flexes:
        req_cnt, alts = parse_flex_expression(f_expr)
        for alt in alts:
            _guard_removed_lever_in_target(engine, alt)
        alt_specs = [engine.resolve_target(slug, alt, eff_ilvl) for alt in alts]
        flex_raw_groups.append((req_cnt, f_expr, alt_specs))

    jackpot_specs: list[JackpotSpec] = []
    warnings: list[str] = []
    for jp_expr in jps_raw:
        mod_q, explicit_ex = parse_jackpot_expression(
            jp_expr, divine_rate_ex=price_book.divine_rate_ex
        )
        _guard_removed_lever_in_target(engine, mod_q)
        jp_sp = engine.resolve_target(slug, mod_q, eff_ilvl)
        if explicit_ex is None:
            est_ex = _estimate_jackpot_resale_ex(
                engine, init_state.base, eff_ilvl, jp_sp, price_book, base_cost_ex
            )
            jackpot_specs.append(
                JackpotSpec(spec=jp_sp, resale_ex=est_ex, pricing_source="auto_estimated")
            )
            warnings.append(
                f"Auto-estimated jackpot resale for {jp_sp.label} at {est_ex:.1f} Ex "
                f"(pass '<mod>:<ex>' to set an exact market price)."
            )
        else:
            jackpot_specs.append(
                JackpotSpec(spec=jp_sp, resale_ex=explicit_ex, pricing_source="explicit")
            )

    if note := price_book.fallback_note():

        warnings.append(note)

    all_target_specs = list(want_specs) + [sp for _, _, alts in flex_raw_groups for sp in alts]
    warnings.extend(engine.find_essence_tier_shortcuts(init_state.base, eff_ilvl, all_target_specs))

    blocked_groups: list[str] = []
    blocked_weight = 0
    clean_blocks = [b.strip() for b in blocked_mods if b and b.strip()]
    if clean_blocks:
        blocked_groups, blocked_fams = engine.resolve_blocked_families(slug, clean_blocks, eff_ilvl)
        colliding = [sp.family_id for sp in want_specs if sp.family_id in blocked_fams]
        if colliding:
            raise ValueError(
                f"Cannot block required target modifier family {colliding!r}; "
                "remove it from --block or --want."
            )
        if blocked_fams:
            probe_unblocked = CraftingState(
                base=init_state.base,
                ilvl=eff_ilvl,
                rarity=ItemRarity.RARE,
                mods=list(init_state.mods),
                quality=init_state.quality,
                catalyst_tag=init_state.catalyst_tag,
                extra_blocked_families=init_state.extra_blocked_families,
            )
            probe_blocked = probe_unblocked.clone()
            probe_blocked.extra_blocked_families = (
                probe_blocked.extra_blocked_families | blocked_fams
            )
            w_before = sum(w for _, w in engine.eligible_pool(probe_unblocked))
            w_after = sum(w for _, w in engine.eligible_pool(probe_blocked))
            blocked_weight = max(0, w_before - w_after)
            init_state.extra_blocked_families = init_state.extra_blocked_families | blocked_fams

    can_restart = starting_state is None or init_state.rarity == ItemRarity.NORMAL
    solver = HypergraphSspSolver(
        engine,
        init_state.base,
        eff_ilvl,
        want_specs=want_specs,
        flex_raw_groups=flex_raw_groups,
        jackpots=jackpot_specs,
        price_book=price_book,
        base_cost_ex=base_cost_ex,
        can_restart=can_restart,
        use_fallback_prices=use_fallback_prices,
        init_state=init_state,
        exploit_mode=exploit_mode,
    )
    sol, profiles = solver.solve_all_profiles(n_sims=n_sims, seed=seed)
    opt_prof = profiles["optimal_ev"]

    # Build top single-step candidate evaluations from init_state
    from poe2brain.crafting.planner import CraftingPlanner

    planner = CraftingPlanner(engine)
    cand_evals: list[CraftActionEval] = planner.evaluate_step(
        init_state.base.name,
        eff_ilvl,
        solver.atom_specs,
        starting_state=init_state,
        currency_prices_ex=dict(currency_prices_ex) if currency_prices_ex is not None else None,
        use_fallback_prices=use_fallback_prices,
        max_collateral_prob=0.0 if starting_state is None else 1.0,
    )[:8]

    # Build jackpot valuation summaries under optimal_ev
    opt_met = sol.optimal_metrics
    jp_results: list[JackpotValuationResult] = []
    for j, jp in enumerate(solver.jackpots):
        p_j = opt_met.p_jackpot_by_idx[j] if j < len(opt_met.p_jackpot_by_idx) else 0.0
        cred_j = opt_met.credit_by_jackpot_idx[j] if j < len(opt_met.credit_by_jackpot_idx) else 0.0
        jp_results.append(
            JackpotValuationResult(
                label=jp.spec.label,
                family_id=jp.spec.family_id,
                affix_side=jp.spec.affix_side,
                resale_ex=round(jp.resale_ex, 2),
                pricing_source=jp.pricing_source,
                hit_probability_per_base=round(p_j, 6),
                expected_credit_ex=round(cred_j, 2),
            )
        )

    flex_results = [
        FlexTargetGroupResult(
            required_count=grp.required_count,
            total_alternatives=len(grp.alternatives),
            expression=grp.expression,
            alternatives=[sp.label for sp in grp.alternatives],
        )
        for grp in solver.flex_groups
    ]
    target_descs = [sp.label for sp in solver.want_specs] + [
        f"FLEX {g.required_count}/{g.total_alternatives}: {' | '.join(g.alternatives)}"
        for g in flex_results
    ]

    trade_cmp: TradeVsCraftComparison | None = None
    if buy_price_ex is not None:
        exp_c = opt_prof.expected_cost_ex
        diff = buy_price_ex - exp_c
        if abs(diff) <= 0.05 * max(buy_price_ex, abs(exp_c), 1.0):
            rec: Literal["buy", "craft", "tie", "craft_only"] = "tie"
            rat = (
                f"Market price ({buy_price_ex:.1f} Ex) is within 5% of net expected craft cost "
                f"({exp_c:.1f} Ex); buying avoids P80 tail risk ({opt_prof.p80_ex:.1f} Ex)."
            )
        elif buy_price_ex < exp_c:
            rec = "buy"
            rat = (
                f"Buy on market: saves {exp_c - buy_price_ex:.1f} Ex vs net crafting EV "
                f"({exp_c:.1f} Ex, P80={opt_prof.p80_ex:.1f} Ex)."
            )
        else:
            rec = "craft"
            rat = (
                f"Craft it: net expected cost ({exp_c:.1f} Ex, P80={opt_prof.p80_ex:.1f} Ex) "
                f"saves {buy_price_ex - exp_c:.1f} Ex vs market ({buy_price_ex:.1f} Ex)."
            )
        trade_cmp = TradeVsCraftComparison(
            recommendation=rec,
            market_price_exalted=round(buy_price_ex, 2),
            expected_craft_exalted=round(exp_c, 2),
            savings_exalted=round(diff, 2),
            trade_url=trade_url,
            rationale=rat,
        )

    return CraftPlanV2Result(
        fracture_transfer=transfer_preview(
            engine, init_state, solver.atom_specs, price_book, exploit_mode
        ),
        base_type=init_state.base.name,
        base_group_slug=slug,
        item_level=eff_ilvl,
        league=league,
        **(pricing or {}),
        want_targets=[sp.label for sp in solver.want_specs],
        flex_groups=flex_results,
        jackpots=jp_results,
        target_descriptions=target_descs,
        base_cost_exalted=round(base_cost_ex, 3),
        expected_cost_exalted=opt_prof.expected_cost_ex,
        gross_expected_cost_exalted=opt_prof.gross_expected_cost_ex,
        expected_jackpot_credit_exalted=opt_prof.expected_jackpot_credit_ex,
        expected_cost_divine=opt_prof.expected_cost_divine,
        p50_cost_exalted=opt_prof.p50_ex,
        p80_cost_exalted=opt_prof.p80_ex,
        p95_cost_exalted=opt_prof.p95_ex,
        expected_clicks=opt_prof.expected_clicks,
        expected_restarts=opt_prof.expected_restarts,
        success_probability_per_base=opt_prof.success_probability_per_base,
        jackpot_probability_per_base=opt_prof.jackpot_probability_per_base,
        recommended_profile="optimal_ev",
        profiles=profiles,
        policy_steps=opt_prof.policy_steps,
        candidate_actions=cand_evals,
        trade_vs_craft=trade_cmp,
        state_count=len(sol.states),
        action_count=len(sol.actions),
        blocked_groups=blocked_groups,
        blocked_weight=blocked_weight,
        warnings=warnings,
    )
