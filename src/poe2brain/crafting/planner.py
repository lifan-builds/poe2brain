# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import math
import random
from collections.abc import Sequence
from typing import Any

from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.crafting.mdp_solver import (
    _INF,
    _INT_TO_RARITY,
    _RARITY_TO_INT,
    _RESTART_ACTION,
    _TERM_ID,
    CraftingMdpSolver,
    MdpAction,
    MdpSolution,
    MdpState,
    PriceBook,
    _bone_family_for_base,
    _percentile,
    transfer_preview,
)
from poe2brain.crafting.pool import (
    AffixSide,
    BaseItemEntry,
    CraftingMod,
    CraftingState,
    ModPoolEngine,
    OperatorKind,
    PoolEvalResult,
    TargetSpec,
    compute_confidence_tries,
    simulate_odds_trials,
)
from poe2brain.crafting.pool_catalog import collect_1_0_crafting_pool_warnings
from poe2brain.models.crafting import (
    CraftActionEval,
    CraftPlanResult,
    CraftPolicyStep,
    TradeVsCraftComparison,
)
from poe2brain.models.items import ItemRarity, ParsedItem

__all__ = [
    "CraftingMdpSolver",
    "CraftingPlanner",
    "MdpAction",
    "MdpSolution",
    "MdpState",
    "PriceBook",
    "_INT_TO_RARITY",
    "_RARITY_TO_INT",
    "_bone_family_for_base",
    "_percentile",
]


class CraftingPlanner:
    """Exact single-step evaluator & Bellman Policy-Iteration PoE2 crafting planner."""

    def __init__(self, pool_engine: ModPoolEngine | None = None) -> None:
        self.engine = pool_engine or ModPoolEngine()
        self._last_policy: tuple[tuple, MdpSolution] | None = None

    def _coerce_state(
        self,
        base: str | BaseItemEntry,
        ilvl: int,
        starting_state: CraftingState | ParsedItem | None,
    ) -> CraftingState:
        if isinstance(starting_state, CraftingState):
            return starting_state.clone()
        if isinstance(starting_state, ParsedItem):
            from poe2brain.crafting.steps import rolled_state

            return rolled_state(self.engine, starting_state)
        b_entry = base if isinstance(base, BaseItemEntry) else self.engine.resolve_base(base)
        return CraftingState(base=b_entry, ilvl=ilvl, rarity=ItemRarity.NORMAL)

    def _format_action_label(self, lever_name: str, omens: list[str] | tuple[str, ...]) -> str:
        if not omens:
            return lever_name
        return f"{lever_name} + {' + '.join(omens)}"

    def _identify_implicit_protected_mods(
        self,
        state: CraftingState,
        specs: Sequence[TargetSpec],
    ) -> list[CraftingMod]:
        """Identify existing unfractured high-tier mods when caller passed only missing targets."""
        if not state.mods or any(sp.is_satisfied_by(state) for sp in specs):
            return []
        blocked_target_fams = {sp.family_id for sp in specs if sp.is_family_blocked_by_junk(state)}
        return [
            m
            for m in state.mods
            if not m.fractured
            and (m.display_tier <= 3 or m.is_desecrated)
            and not any(f in blocked_target_fams for f in m.families)
        ]

    def _spec_for_existing_mod(self, base_slug: str, mod: CraftingMod) -> TargetSpec:
        """Create an exact `TargetSpec` matching `mod` (and higher tiers in the same ladder)."""
        same_ladder = [
            e
            for e in self.engine.get_mod_tiers(base_slug)
            if e.family_id == mod.family_id
            and e.affix_side == mod.affix_side
            and (
                e.mod_id == mod.mod_id
                or (e.source_pool == "normal" and e.display_tier <= mod.display_tier)
            )
        ]
        if not same_ladder:
            same_ladder = [
                e for e in self.engine.get_mod_tiers(base_slug) if e.mod_id == mod.mod_id
            ]
        mids = frozenset({mod.mod_id, *(e.mod_id for e in same_ladder)})
        return TargetSpec(
            label=f"{mod.stat_text.splitlines()[0]} (<=T{mod.display_tier})",
            affix_side=mod.affix_side,
            mod_type=mod.mod_type,
            family_id=mod.family_id,
            matching_mod_ids=mids,
            matching_entries=tuple(same_ladder),
            max_display_tier=mod.display_tier,
            defaulted_to_t1=False,
        )

    def _estimate_protected_reacquire_penalty(
        self,
        base: BaseItemEntry,
        ilvl: int,
        prot_mods: Sequence[CraftingMod],
        price_book: PriceBook,
        base_cost_ex: float,
        *,
        use_fallback_prices: bool,
    ) -> float:
        """Compute exact pool-derived replacement cost for implicit protected non-target mods."""
        if not prot_mods:
            return 0.0
        norm = CraftingState(base=base, ilvl=ilvl, rarity=ItemRarity.NORMAL)
        trans_lv = self.engine.resolve_lever("Orb of Transmutation")
        trans_c = price_book.price_of(trans_lv)
        if trans_c is None:
            raise ValueError("Unpriced Orb of Transmutation; cannot cost implicit re-roll risk")
        joint_p = 1.0
        for pm in prot_mods:
            ev = self.engine.evaluate_action(norm, {pm.mod_id}, "Orb of Transmutation")
            p_m = max(1e-5, ev.hit_probability)
            joint_p *= p_m
        # Scale by joint odds to reflect true difficulty of re-hitting multiple T1s together
        return min(1_000_000.0, max(500.0, (base_cost_ex + trans_c + 1.0) / max(1e-7, joint_p)))

    def solve_mdp(
        self,
        base: str | BaseItemEntry,
        ilvl: int,
        specs: list[TargetSpec],
        price_book: PriceBook,
        *,
        starting_state: CraftingState | None = None,
        base_cost_ex: float = 0.0,
        can_restart: bool | None = None,
        use_fallback_prices: bool = True,
        protect_existing: bool = True,
        include_normal_anchor: bool = False,
        exploit_mode: bool = False,
    ) -> MdpSolution:
        """Solve the exact Bellman MDP over `(base, ilvl, specs)` for `plan_craft` & `next_step`."""
        init_state = self._coerce_state(base, ilvl, starting_state)
        if init_state.unresolved_sides:
            raise ValueError("Cannot plan with unknown affix sides. Paste advanced item text.")
        eff_can_restart = (
            (starting_state is None or init_state.rarity == ItemRarity.NORMAL)
            if can_restart is None
            else can_restart
        )

        mdp_specs = list(specs)
        extra_prot_mods: list[CraftingMod] = []
        extra_prot_penalty = 0.0

        if protect_existing and starting_state is not None:
            implicit_mods = self._identify_implicit_protected_mods(init_state, specs)
            if implicit_mods:
                # Promote <= 2 implicit protected mods (total <= 3) directly to exact MDP targets
                if len(specs) + len(implicit_mods) <= 3:
                    existing_fams = {sp.family_id for sp in mdp_specs}
                    for pm in implicit_mods:
                        if pm.family_id not in existing_fams:
                            mdp_specs.append(
                                self._spec_for_existing_mod(init_state.base.poe2db_slug, pm)
                            )
                            existing_fams.add(pm.family_id)
                else:
                    extra_prot_mods = implicit_mods
                    extra_prot_penalty = self._estimate_protected_reacquire_penalty(
                        init_state.base,
                        init_state.ilvl,
                        implicit_mods,
                        price_book,
                        base_cost_ex,
                        use_fallback_prices=use_fallback_prices,
                    )

        solver = CraftingMdpSolver(
            self.engine,
            init_state.base,
            init_state.ilvl,
            mdp_specs,
            price_book,
            base_cost_ex,
            can_restart=eff_can_restart,
            use_fallback_prices=use_fallback_prices,
            init_state=init_state,
            extra_protected_mods=extra_prot_mods,
            extra_protected_penalty_ex=extra_prot_penalty,
            exploit_mode=exploit_mode,
        )
        if init_state.extra_blocked_families:
            solver.fixed_extra_fams = solver.fixed_extra_fams | init_state.extra_blocked_families
        return solver.solve(include_normal_anchor=include_normal_anchor)

    def evaluate_step(
        self,
        base: str,
        ilvl: int,
        target_mods: list[str | dict[str, Any] | TargetSpec],
        *,
        starting_state: CraftingState | ParsedItem | None = None,
        lever: str | None = None,
        omens: list[str] | None = None,
        currency_prices_ex: dict[str, float] | None = None,
        use_fallback_prices: bool = True,
        max_collateral_prob: float = 1.0,
        protect_existing_targets: bool = True,
        side_split: bool = False,
        simulate: int | None = None,
        sim_seed: int = 42,
    ) -> list[CraftActionEval]:
        state = self._coerce_state(base, ilvl, starting_state)
        specs = [
            self.engine.resolve_target(state.base.poe2db_slug, t, state.ilvl) for t in target_mods
        ]
        unsatisfied = [sp for sp in specs if not sp.is_satisfied_by(state)]
        active_specs = unsatisfied or specs

        target_ids: set[str] = set()
        for sp in active_specs:
            target_ids.update(sp.matching_mod_ids)

        protected_ids: set[str] = set()
        if protect_existing_targets:
            for sp in specs:
                if sp.is_satisfied_by(state):
                    protected_ids.update(sp.matching_mod_ids)
            if starting_state is not None and not protected_ids and state.mods:
                for m in self._identify_implicit_protected_mods(state, specs):
                    protected_ids.add(m.mod_id)

        price_book = PriceBook.build(currency_prices_ex, use_fallback_prices=use_fallback_prices)

        if lever is not None:
            pairs: list[tuple[str, list[str]]] = [(lever, omens or [])]
        else:
            legal = self.engine.enumerate_legal_actions(
                state, target_ids, include_recovery=False, protected_ids=protected_ids
            )
            pairs = [(a.lever_name, list(a.omens)) for a in legal]

        scored_evals: list[tuple[float, CraftActionEval]] = []
        for lv_name, om_list in pairs:
            res: PoolEvalResult = self.engine.evaluate_action(
                state,
                target_ids,
                lv_name,
                om_list,
                protected_mod_ids=protected_ids,
                side_split=side_split,
            )
            if lever is None and res.hit_probability <= 0:
                continue
            if res.collateral_remove_probability > max_collateral_prob:
                continue

            step_cost = price_book.action_cost(res.lever, res.omens)
            if step_cost is None:
                if lever is not None:
                    raise ValueError(
                        f"Missing positive market price for {lv_name!r} (+ {om_list}); "
                        "refusing to price unknown currencies at 0."
                    )
                continue

            exp_att = (1.0 / res.hit_probability) if res.hit_probability > 0 else None
            exp_cost = (step_cost * exp_att) if exp_att is not None else None
            ci = compute_confidence_tries(res.hit_probability, step_cost)
            sim_fields = (
                simulate_odds_trials(res.hit_probability, step_cost, simulate, seed=sim_seed)
                if simulate is not None
                else {}
            )
            note = res.notes
            if res.collateral_remove_probability > 0:
                col_str = f"collateral_risk={res.collateral_remove_probability:.1%}"
                note = f"{note}; {col_str}" if note else col_str
            elif protect_existing_targets and protected_ids:
                safe_str = "collateral_risk=0.0%"
                note = f"{note}; {safe_str}" if note else safe_str

            lever_id_full = res.lever.lever_id
            if res.omens:
                lever_id_full = "+".join([res.lever.lever_id, *(o.lever_id for o in res.omens)])

            scored_evals.append(
                (
                    res.collateral_remove_probability,
                    CraftActionEval(
                        lever_id=lever_id_full,
                        action_label=self._format_action_label(
                            res.lever.name, [o.name for o in res.omens]
                        ),
                        step_cost_exalted=round(step_cost, 4),
                        hit_probability=res.hit_probability,
                        expected_attempts_to_hit=round(exp_att, 3) if exp_att is not None else None,
                        expected_cost_to_hit_exalted=(
                            round(exp_cost, 3) if exp_cost is not None else None
                        ),
                        **ci,
                        **sim_fields,
                        eligible_pool_weight=res.eligible_pool_weight,
                        target_weight=res.target_weight,
                        notes=note or None,
                    ),
                )
            )

        scored_evals.sort(
            key=lambda item: (
                (0 if item[0] == 0.0 else 1) if (protect_existing_targets and protected_ids) else 0,
                round(item[0], 6) if (protect_existing_targets and protected_ids) else 0.0,
                (
                    item[1].expected_cost_to_hit_exalted
                    if item[1].expected_cost_to_hit_exalted is not None
                    else _INF
                ),
                -item[1].hit_probability,
            )
        )
        return [ev for _, ev in scored_evals]

    def _extract_policy_steps(
        self,
        sol: MdpSolution,
        base_name: str,
        user_specs_count: int,
    ) -> list[CraftPolicyStep]:
        """Extract canonical optimal playbook along the most-likely winning path under `pi*`."""
        steps: list[CraftPolicyStep] = []
        h_prob = [1.0] + [
            max(0.0, 1.0 - sol.betas[s]) if sol.can_restart else 1.0
            for s in range(1, len(sol.states))
        ]
        cur_id = sol.init_state_id
        visited: set[int] = set()
        step_idx = 0

        while cur_id != _TERM_ID and cur_id not in visited and step_idx < 12:
            visited.add(cur_id)
            act_idx = sol.policy[cur_id]
            if act_idx < 0:
                break
            act = sol.actions[act_idx]
            cur_st = sol.states[cur_id]
            assert cur_st is not None
            cur_v = sol.values[cur_id]
            cur_hit_cnt = cur_st[1].bit_count()

            tr = next((t for t in sol.transitions[cur_id] if t.action_idx == act_idx), None)
            if tr is None:
                break

            # Select canonical forward successor by Doob winning weight P(s'|s) * h(s'),
            # prioritizing states that strictly make progress (hit / fracture lock / lower V*) and
            # avoiding vanishingly rare miracle teleports or revisiting visited states.
            candidates: list[tuple[float, float, int, float]] = []
            for nid, pr in tr.outcomes:
                if nid == cur_id or nid in visited:
                    continue
                win_mass = pr * h_prob[nid]
                vn = sol.values[nid]
                # Prefer outcomes that actually win with meaningful conditional share
                candidates.append((win_mass, -vn, nid, pr))
            if not candidates:
                break
            # Among outcomes that advance state (prefer hitting a target or locking fracture when
            # its winning share is within 5x of the top winning path, else follow dominant path)
            candidates.sort(reverse=True)
            top_win = candidates[0][0]
            best_nxt = candidates[0][2]
            for wm, _neg_v, nid, _pr in candidates:
                if top_win > 0.0 and wm < 0.20 * top_win:
                    break
                if nid == _TERM_ID:
                    best_nxt = _TERM_ID
                    break
                nst = sol.states[nid]
                assert nst is not None
                if nst[1].bit_count() > cur_hit_cnt or nst[7] > cur_st[7]:
                    best_nxt = nid
                    break

            best_nxt_v = sol.values[best_nxt]
            p_progress = sum(
                pr
                for nid, pr in tr.outcomes
                if nid == best_nxt or (nid != cur_id and sol.values[nid] <= best_nxt_v + 1e-6)
            )

            step_idx += 1
            rarity_label = _INT_TO_RARITY[cur_st[0]].value.capitalize()
            hit_now = cur_hit_cnt
            locked_now = cur_st[7] != 0
            when_desc = (
                f"{rarity_label} {base_name} "
                f"({min(hit_now, user_specs_count)}/{user_specs_count} targets hit"
                + (", fractured" if locked_now else "")
                + f", {cur_st[3]}P/{cur_st[4]}S)"
            )
            miss_actions = {
                sol.policy[nid]
                for nid, _ in tr.outcomes
                if nid != _TERM_ID and nid != best_nxt and sol.values[nid] >= cur_v - 1e-6
            }
            if act.transfer_branches:
                p_progress = act.transfer_branches[0]["probability"]
                on_miss = "follow_pending_mark_branch"
            elif act.transfer_cleanup:
                when_desc += " — orb on " + ("mark" if act.remaining_marks else "target")
                on_miss = "continue_policy"
            elif locked_now:
                on_miss = "repeat_on_fractured_base"
            elif not sol.can_restart:
                on_miss = "repair_or_whittle"
            elif miss_actions == {_RESTART_ACTION}:
                on_miss = "restart_base"
            elif _RESTART_ACTION in miss_actions:
                on_miss = "restart_base_or_continue"
            else:
                on_miss = "continue_policy"

            steps.append(
                CraftPolicyStep(
                    step_index=step_idx,
                    when_state=when_desc,
                    transfer_branches=list(act.transfer_branches) or None,
                    exploit_mode=act.kind == OperatorKind.FRACTURE_TRANSFER,
                    recommended_action=act.label,
                    lever_ids=list(act.lever_ids),
                    step_cost_exalted=round(act.cost_ex, 4),
                    transition_probability=round(min(1.0, max(0.0, p_progress)), 6),
                    on_miss=on_miss,
                )
            )
            cur_id = best_nxt

        return steps

    def _simulate_tail_risk_costs(
        self,
        sol: MdpSolution,
        init_state: CraftingState,
        base_cost_ex: float,
        *,
        n_sims: int,
        seed: int,
    ) -> tuple[float, float, float]:
        """Compute `(p50, p80, p95)` via Monte Carlo rollouts under optimal policy `pi*(s)`."""
        rng = random.Random(seed)
        all_target_ids = {mid for sp in sol.specs for mid in sp.matching_mod_ids}
        init_id = sol.init_state_id
        exact_v = (
            sol.restart_cost_ex
            if (sol.can_restart and init_id == sol.normal_state_id)
            else base_cost_ex + sol.values[init_id]
        )

        if init_id == _TERM_ID:
            return 0.0, 0.0, 0.0

        # Deterministic zero-variance fast check (p_succ == 1.0 and every policy step is p == 1.0)
        p_succ_exact = max(0.0, min(1.0, 1.0 - sol.betas[init_id])) if sol.can_restart else 1.0
        if p_succ_exact >= 1.0 - 1e-12:
            cur = init_id
            det_cost = base_cost_ex
            is_det = True
            seen_d: set[int] = set()
            while cur != _TERM_ID:
                if cur in seen_d:
                    is_det = False
                    break
                seen_d.add(cur)
                a_idx = sol.policy[cur]
                if a_idx < 0:
                    is_det = False
                    break
                tr = next(t for t in sol.transitions[cur] if t.action_idx == a_idx)
                if len(tr.outcomes) != 1 or abs(tr.outcomes[0][1] - 1.0) > 1e-9:
                    is_det = False
                    break
                det_cost += tr.cost_ex
                cur = tr.outcomes[0][0]
            if is_det:
                return det_cost, det_cost, det_cost

        def _run_concrete_attempt() -> tuple[bool, float]:
            st = init_state.clone()
            spend = base_cost_ex
            max_steps = 250 if not sol.can_restart else 20
            for _ in range(max_steps):
                abs_st = sol.solver.abstract_state(st)
                if abs_st[1] == sol.full_hit_mask:
                    return True, spend
                act = sol.action_for_state(abs_st)
                if act is None:
                    return False, spend
                if act.kind in (OperatorKind.FORGEMARK, OperatorKind.FRACTURE_TRANSFER):
                    # Compound moves have conditional costs. Follow their graph edges, including
                    # the two different cleanup continuations, instead of rolling a bare orb.
                    cur = sol.state_to_id.get(abs_st)
                    if cur is None:
                        cur = sol.state_to_id[(*abs_st[:8], False, abs_st[9])]
                    for _ in range(max_steps):
                        if cur == _TERM_ID or sol.policy[cur] < 0:
                            return cur == _TERM_ID, spend
                        tr = next(
                            t for t in sol.transitions[cur] if t.action_idx == sol.policy[cur]
                        )
                        spend += tr.cost_ex
                        ids, weights = zip(*tr.outcomes, strict=True)
                        cur = rng.choices(ids, weights)[0]
                    return False, spend
                spend += act.cost_ex
                st = self.engine.sample_transition(
                    st, act.lever.name, [o.name for o in act.omens], all_target_ids, rng
                )
            return False, spend

        # Conditional-on-success rollout via Doob h-transform of pi*(s) (for rare crafts)
        h_prob = [1.0] + [
            max(0.0, 1.0 - sol.betas[s]) if sol.can_restart else 1.0
            for s in range(1, len(sol.states))
        ]

        def _sample_success_attempt_cost() -> float:
            cur = init_id
            spend = base_cost_ex
            for _ in range(500):
                if cur == _TERM_ID:
                    return spend
                a_idx = sol.policy[cur]
                if a_idx < 0:
                    return spend
                tr = next(t for t in sol.transitions[cur] if t.action_idx == a_idx)
                spend += tr.cost_ex
                weighted_next = [
                    (nid, pr * h_prob[nid]) for nid, pr in tr.outcomes if pr * h_prob[nid] > 0.0
                ]
                tot = sum(w for _, w in weighted_next)
                if tot <= 0.0:
                    return spend
                r = rng.uniform(0.0, tot)
                acc = 0.0
                picked = weighted_next[-1][0]
                for nid, w in weighted_next:
                    acc += w
                    if r <= acc:
                        picked = nid
                        break
                cur = picked
            return spend

        # Run bounded concrete kernel rollouts (<3ms) to collect empirical fail/succ samples
        concrete_budget = min(40, max(16, n_sims // 25))
        fail_costs: list[float] = []
        succ_costs: list[float] = []
        for _ in range(concrete_budget):
            ok, c_att = _run_concrete_attempt()
            if ok:
                succ_costs.append(c_att)
                if len(succ_costs) >= 20 and (not sol.can_restart or len(fail_costs) >= 20):
                    break
            else:
                fail_costs.append(c_att)

        # Build n_sims tail-risk samples using exact renewal-reward geometry under pi*(s)
        completed: list[float] = []
        if not sol.can_restart:
            completed.extend(succ_costs)
            while len(completed) < n_sims:
                completed.append(_sample_success_attempt_cost())
        else:
            if len(succ_costs) < 20:
                for _ in range(32):
                    succ_costs.append(_sample_success_attempt_cost())
            mean_succ = sum(succ_costs) / len(succ_costs)
            mean_attempt = base_cost_ex + sol.alphas[init_id]
            beta_0 = max(0.0, min(1.0, sol.betas[init_id]))
            # Exact unbiased mean fail cost from Bellman renewal identity:
            # E[C_attempt] = p_succ * E[C|succ] + beta_0 * E[C|fail]
            if beta_0 > 1e-12:
                exact_mean_fail = max(
                    base_cost_ex, (mean_attempt - p_succ_exact * mean_succ) / beta_0
                )
            else:
                exact_mean_fail = base_cost_ex
            if fail_costs:
                emp_mean = sum(fail_costs) / len(fail_costs)
                # Preserve exact Bellman mean while keeping empirical dispersion when available
                scale_f = (exact_mean_fail / emp_mean) if emp_mean > 1e-9 else 1.0
                adj_fails = [x * scale_f for x in fail_costs]
                var_fail = sum((x - exact_mean_fail) ** 2 for x in adj_fails) / len(adj_fails)
                std_fail = math.sqrt(var_fail)
            else:
                adj_fails = []
                std_fail = 0.0

            log_q = math.log(max(1e-15, beta_0)) if beta_0 > 0.0 else -1.0
            for _ in range(n_sims):
                if p_succ_exact >= 1.0 - 1e-12 or beta_0 <= 1e-15:
                    k_fails = 0
                else:
                    u = max(1e-15, rng.random())
                    k_fails = int(math.floor(math.log(u) / log_q))
                c_succ = rng.choice(succ_costs)
                if k_fails == 0:
                    c_fail_sum = 0.0
                elif adj_fails and k_fails <= 16:
                    c_fail_sum = sum(rng.choice(adj_fails) for _ in range(k_fails))
                elif std_fail > 0.0:
                    c_fail_sum = max(
                        0.0,
                        k_fails * exact_mean_fail
                        + math.sqrt(k_fails) * std_fail * rng.gauss(0.0, 1.0),
                    )
                else:
                    c_fail_sum = k_fails * exact_mean_fail
                completed.append(c_fail_sum + c_succ)

        completed.sort()
        p50 = _percentile(completed, 0.50)
        p80 = _percentile(completed, 0.80)
        p95 = _percentile(completed, 0.95)
        if not math.isfinite(p50):
            p50 = p80 = p95 = exact_v
        return p50, p80, p95

    def plan_craft(
        self,
        base: str,
        ilvl: int = 82,
        target_mods: list[str | dict[str, Any] | TargetSpec] | None = None,
        currency_prices_ex: dict[str, float] | None = None,
        *,
        blocked_mods: Sequence[str] | None = None,
        starting_state: CraftingState | ParsedItem | None = None,
        base_cost_ex: float = 0.0,
        buy_price_ex: float | None = None,
        trade_url: str | None = None,
        league: str = DEFAULT_LEAGUE,
        n_sims: int = 3000,
        seed: int = 42,
        use_fallback_prices: bool = True,
        exploit_mode: bool = False,
    ) -> CraftPlanResult:
        if not target_mods:
            raise ValueError("plan_craft requires at least 1 target modifier.")

        init_state = self._coerce_state(base, ilvl, starting_state)
        if init_state.unresolved_sides:
            raise ValueError("Cannot plan with unknown affix sides. Paste advanced item text.")
        specs = [self.engine.resolve_item_target(init_state, t) for t in target_mods]

        blocked_groups: list[str] = []
        blocked_weight = 0
        if blocked_mods:
            blocked_groups, blocked_fams = self.engine.resolve_blocked_families(
                init_state.base.poe2db_slug, blocked_mods, init_state.ilvl
            )
            colliding = [sp.family_id for sp in specs if sp.family_id in blocked_fams]
            if colliding:
                raise ValueError(
                    f"Cannot block target modifier family {colliding!r}; "
                    "remove it from --block or --target."
                )
            if blocked_fams:
                probe_unblocked = CraftingState(
                    base=init_state.base,
                    ilvl=init_state.ilvl,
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
                w_before = sum(w for _, w in self.engine.eligible_pool(probe_unblocked))
                w_after = sum(w for _, w in self.engine.eligible_pool(probe_blocked))
                blocked_weight = max(0, w_before - w_after)
                init_state.extra_blocked_families = init_state.extra_blocked_families | blocked_fams

        req_p = sum(1 for s in specs if s.affix_side == AffixSide.PREFIX)
        req_s = sum(1 for s in specs if s.affix_side == AffixSide.SUFFIX)
        if req_p > init_state.base.max_prefixes or req_s > init_state.base.max_suffixes:
            raise ValueError(
                f"Targets require {req_p}P/{req_s}S, exceeding {init_state.base.name} "
                f"slot limits ({init_state.base.max_prefixes}P/{init_state.base.max_suffixes}S)."
            )
        fam_sides = [s.family_id for s in specs]
        if len(set(fam_sides)) < len(fam_sides):
            raise ValueError(
                f"Target modifiers share mutually-exclusive family_id in {fam_sides!r} "
                "and cannot coexist on the same item."
            )

        price_book = PriceBook.build(currency_prices_ex, use_fallback_prices=use_fallback_prices)
        warnings: list[str] = []
        if note := price_book.fallback_note():
            warnings.append(note)

        if any(
            e.weight_confidence == "patch_estimate" for sp in specs for e in sp.matching_entries
        ):
            warnings.append("Modifier frequencies are estimates based on the 1.0.1 patch notes.")
        unmeasured_specs = [
            sp.label
            for sp in specs
            if any(e.weight_confidence == "equal_unmeasured" for e in sp.matching_entries)
        ]
        if unmeasured_specs:
            joined_specs = ", ".join(unmeasured_specs)
            warnings.append(
                f"Uniform tier weights assumed on non-recombinatable pool for: {joined_specs}."
            )

        warnings.extend(
            self.engine.find_essence_tier_shortcuts(init_state.base, init_state.ilvl, specs)
        )
        warnings.extend(collect_1_0_crafting_pool_warnings(init_state.base, specs))

        candidate_actions = self.evaluate_step(
            init_state.base.name,
            init_state.ilvl,
            specs,
            starting_state=init_state,
            currency_prices_ex=currency_prices_ex,
            use_fallback_prices=use_fallback_prices,
            max_collateral_prob=0.0 if starting_state is None else 1.0,
        )[:8]

        # Keep one policy per planner. A different rollout seed, sample count or
        # market comparison needs new estimates, but the Bellman graph is identical.
        key = (
            init_state,
            starting_state is not None,
            specs,
            price_book.prices_by_key,
            base_cost_ex,
            use_fallback_prices,
            exploit_mode,
        )
        previous = self._last_policy
        if previous is not None and key == previous[0]:
            sol = previous[1]
        else:
            sol = self.solve_mdp(
                init_state.base,
                init_state.ilvl,
                specs,
                price_book,
                starting_state=(
                    init_state if (starting_state is not None or blocked_groups) else None
                ),
                base_cost_ex=base_cost_ex,
                can_restart=(starting_state is None or init_state.rarity == ItemRarity.NORMAL),
                use_fallback_prices=use_fallback_prices,
                protect_existing=True,
                exploit_mode=exploit_mode,
            )
            self._last_policy = (key, sol)

        policy_steps = self._extract_policy_steps(sol, init_state.base.name, len(specs))

        if sol.init_state_id == _TERM_ID:
            exp_cost_ex = 0.0
            p_succ_eff = 1.0
        elif sol.can_restart and sol.init_state_id == sol.normal_state_id:
            exp_cost_ex = sol.restart_cost_ex
            p_succ_eff = max(1e-9, min(1.0, 1.0 - sol.betas[sol.init_state_id]))
        else:
            exp_cost_ex = base_cost_ex + sol.values[sol.init_state_id]
            p_succ_eff = (
                max(1e-9, min(1.0, 1.0 - sol.betas[sol.init_state_id])) if sol.can_restart else 1.0
            )

        if not math.isfinite(exp_cost_ex):
            exp_cost_ex = 0.0
            p50 = p80 = p95 = 0.0
            warnings.append("No finite-cost crafting path found from the current item state.")
        else:
            p50, p80, p95 = self._simulate_tail_risk_costs(
                sol, init_state, base_cost_ex, n_sims=n_sims, seed=seed
            )

        exp_div = (
            exp_cost_ex / price_book.divine_rate_ex
            if (price_book.divine_rate_ex is not None and price_book.divine_rate_ex > 0)
            else None
        )

        trade_cmp: TradeVsCraftComparison | None = None
        if buy_price_ex is not None:
            diff = buy_price_ex - exp_cost_ex
            if abs(diff) <= 0.05 * max(buy_price_ex, exp_cost_ex, 1.0):
                rec = "tie"
                rationale = (
                    f"Market price ({buy_price_ex:.1f} Ex) is within 5% of expected craft cost "
                    f"({exp_cost_ex:.1f} Ex); buying avoids p80 tail risk ({p80:.1f} Ex)."
                )
            elif buy_price_ex < exp_cost_ex:
                rec = "buy"
                rationale = (
                    f"Buy on market: saves {exp_cost_ex - buy_price_ex:.1f} Ex on average vs "
                    f"crafting ({exp_cost_ex:.1f} Ex expected, {p80:.1f} Ex p80)."
                )
            else:
                rec = "craft"
                rationale = (
                    f"Craft it: expected cost ({exp_cost_ex:.1f} Ex, p80={p80:.1f} Ex) saves "
                    f"{buy_price_ex - exp_cost_ex:.1f} Ex vs market ({buy_price_ex:.1f} Ex)."
                )
            trade_cmp = TradeVsCraftComparison(
                recommendation=rec,
                market_price_exalted=round(buy_price_ex, 2),
                expected_craft_exalted=round(exp_cost_ex, 2),
                savings_exalted=round(diff, 2),
                trade_url=trade_url,
                rationale=rationale,
            )

        return CraftPlanResult(
            fracture_transfer=transfer_preview(
                self.engine, init_state, specs, price_book, exploit_mode
            ),
            base_type=init_state.base.name,
            item_level=init_state.ilvl,
            league=league,
            target_descriptions=[s.label for s in specs],
            base_cost_exalted=round(base_cost_ex, 3),
            expected_cost_exalted=round(exp_cost_ex, 2),
            expected_cost_divine=round(exp_div, 3) if exp_div is not None else None,
            p50_cost_exalted=round(p50, 2),
            p80_cost_exalted=round(p80, 2),
            p95_cost_exalted=round(p95, 2),
            success_probability_per_base=round(p_succ_eff, 6),
            policy_steps=policy_steps,
            candidate_actions=candidate_actions,
            trade_vs_craft=trade_cmp,
            blocked_groups=blocked_groups,
            blocked_weight=blocked_weight,
            warnings=warnings,
        )
