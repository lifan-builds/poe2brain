# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Exact Tarjan-SCC Howard Policy Iteration, simulation percentiles, and Pareto profiles."""

from __future__ import annotations

import array
import math
import random
from collections import deque
from collections.abc import Sequence
from typing import Any, Literal

from poe2brain.crafting._linalg import (
    NativeHypergraph,
    has_native_craft_core,
    solve_multi_rhs_linear,
    tarjan_sccs_active,
)
from poe2brain.crafting.hypergraph.models import (
    _INF,
    _RESTART_ACTION,
    _SELL_JACKPOT_ACTION,
    _TERM_ID,
    _UNREACHABLE_ACTION,
    HypergraphPlanSolution,
    HyperState,
    _HyperTransition,
    _PolicyEvalMetrics,
)
from poe2brain.crafting.mdp_solver import _INT_TO_RARITY, _percentile
from poe2brain.models.crafting import CraftPolicyStep, CraftProfilePlan


class _PolicySolverMixin:
    """Policy evaluation, Howard PI, Monte Carlo percentiles, and profile synthesis."""

    def _get_native_hypergraph(
        self,
        states: list[HyperState | None],
        transitions: list[list[_HyperTransition]],
        normal_id: int | None,
    ) -> NativeHypergraph | None:
        """Pack the built hypergraph once into flat CSR arrays for native Rust PI/eval/MC."""
        if not has_native_craft_core():
            return None
        cache_key = (id(states), id(transitions), normal_id)
        cached = self._native_hg_cache.get(cache_key)
        if cached is not None:
            return cached

        n_states = len(states)
        state_jp_idx = array.array("i", [-1]) * n_states
        tr_offsets = array.array("I", [0, 0]) if n_states > 0 else array.array("I", [0])
        tr_base_cost = array.array("d")
        tr_raw_cost = array.array("d")
        tr_is_click = array.array("B")
        tr_col_prob = array.array("d")
        tr_chaos_floor = array.array("i")

        out_offsets = array.array("I", [0])
        out_nid = array.array("I")
        out_prob = array.array("d")
        rem_offsets = array.array("I", [0])
        rem_rid = array.array("I")
        rem_prob = array.array("d")

        ap_tr_off = tr_offsets.append
        ap_bc = tr_base_cost.append
        ap_rc = tr_raw_cost.append
        ap_ic = tr_is_click.append
        ap_cp = tr_col_prob.append
        ap_cf = tr_chaos_floor.append
        ap_oo = out_offsets.append
        ap_on = out_nid.append
        ap_op = out_prob.append
        ap_ro = rem_offsets.append
        ap_rr = rem_rid.append
        ap_rp = rem_prob.append

        n_trs_total = 0
        for s in range(1, n_states):
            st = states[s]
            assert st is not None
            state_jp_idx[s] = st[6]
            trs = transitions[s]
            for tr in trs:
                ap_bc(tr.cost_ex + tr.extra_penalty_ex)
                ap_rc(tr.cost_ex)
                ap_ic(1 if tr.action_idx >= 0 else 0)
                ap_cp(tr.collateral_brick_prob)
                f_i = tr.chaos_floor_idx
                ap_cf(f_i)
                if f_i >= 0:
                    for rid, pr in tr.chaos_rem_outcomes:
                        ap_rr(rid)
                        ap_rp(pr)
                else:
                    for nid, pr in tr.outcomes:
                        ap_on(nid)
                        ap_op(pr)
                ap_oo(len(out_nid))
                ap_ro(len(rem_rid))
                n_trs_total += 1
            ap_tr_off(n_trs_total)

        # Preserve exact reverse-progress Gauss-Seidel sweep order from `_get_pi_layout`
        use_lut = self._use_lut
        prog_lut = self._goal_progress_lut
        if use_lut:
            ordered = sorted(
                range(1, n_states),
                key=lambda s: (
                    0 if states[s][7] else 1,  # type: ignore[index]
                    -prog_lut[states[s][1]],  # type: ignore[index]
                    -(states[s][3] + states[s][4]),  # type: ignore[index]
                    -states[s][0],  # type: ignore[index]
                ),
            )
        else:
            ordered = sorted(
                range(1, n_states),
                key=lambda s: (
                    0 if states[s][7] else 1,  # type: ignore[index]
                    -self._goal_progress_score(states[s][1]),  # type: ignore[index]
                    -(states[s][3] + states[s][4]),  # type: ignore[index]
                    -states[s][0],  # type: ignore[index]
                ),
            )
        state_order = array.array("I", ordered)

        chaos_add_outs = self._chaos_add_outs
        n_chaos_floors = len(chaos_add_outs)
        n_rem_max = len(chaos_add_outs[0]) if n_chaos_floors > 0 else 0
        add_offsets = (
            array.array("I", [0]) if (n_chaos_floors > 0 and n_rem_max > 0) else array.array("I")
        )
        add_nid = array.array("I")
        add_prob = array.array("d")
        if n_chaos_floors > 0 and n_rem_max > 0:
            ap_ao = add_offsets.append
            ap_an = add_nid.append
            ap_ap = add_prob.append
            for f_i in range(n_chaos_floors):
                for sub in chaos_add_outs[f_i]:
                    if sub:
                        for nid, pr in sub:
                            ap_an(nid)
                            ap_ap(pr)
                    ap_ao(len(add_nid))

        native = NativeHypergraph(
            n_states=n_states,
            normal_id=normal_id,
            can_restart=self.can_restart,
            base_cost_ex=self.base_cost_ex,
            jackpot_resales=self.jackpot_resales,
            state_jp_idx=state_jp_idx,
            state_order=state_order,
            tr_offsets=tr_offsets,
            tr_base_cost=tr_base_cost,
            tr_raw_cost=tr_raw_cost,
            tr_is_click=tr_is_click,
            tr_col_prob=tr_col_prob,
            tr_chaos_floor=tr_chaos_floor,
            out_offsets=out_offsets,
            out_nid=out_nid,
            out_prob=out_prob,
            rem_offsets=rem_offsets,
            rem_rid=rem_rid,
            rem_prob=rem_prob,
            n_chaos_floors=n_chaos_floors,
            n_rem_max=n_rem_max,
            add_offsets=add_offsets,
            add_nid=add_nid,
            add_prob=add_prob,
        )
        self._native_hg_cache[cache_key] = native
        return native

    def evaluate_policy_exact(
        self,
        states: list[HyperState | None],
        transitions: list[list[_HyperTransition]],
        normal_id: int | None,
        policy_local: list[int],
        *,
        roots: Sequence[int] | None = None,
    ) -> _PolicyEvalMetrics:
        """Exact Tarjan-SCC sparse linear evaluation of cost, jackpot credit, clicks & restarts."""
        if roots is None or any(r is not None and 0 < r < len(states) for r in roots):
            native = self._get_native_hypergraph(states, transitions, normal_id)
            if native is not None:
                (
                    vals_net,
                    al_gross,
                    al_credit,
                    al_clicks,
                    be,
                    gammas,
                    r_net,
                    r_gross,
                    r_credit,
                    r_clicks,
                    r_restarts,
                    p_goal,
                    p_jp_by,
                    cred_by,
                ) = native.evaluate_policy_exact(policy_local, roots=roots)
                return _PolicyEvalMetrics(
                    policy_local=list(policy_local),
                    values_net=vals_net,
                    alphas_gross=al_gross,
                    alphas_credit=al_credit,
                    alphas_clicks=al_clicks,
                    betas=be,
                    gammas=gammas,
                    restart_net_ex=r_net,
                    restart_gross_ex=r_gross,
                    restart_credit_ex=r_credit,
                    restart_clicks=r_clicks,
                    restart_restarts=r_restarts,
                    p_goal_normal=p_goal,
                    p_jackpot_normal=sum(p_jp_by),
                    p_jackpot_by_idx=p_jp_by,
                    credit_by_jackpot_idx=cred_by,
                )
        n_states = len(states)
        n_jp = self.n_jackpots
        al_gross = [0.0] * n_states
        al_credit = [0.0] * n_states
        al_clicks = [0.0] * n_states
        be = [0.0] * n_states
        gammas = [[0.0] * n_states for _ in range(n_jp)]

        indices = [-1] * n_states
        indices[0] = -2
        active_nodes: list[int] = []
        active_outs: list[tuple[tuple[int, float], ...] | None] = [None] * n_states
        active_trs: list[_HyperTransition | None] = [None] * n_states

        if roots is not None:
            # Traverse ONLY states reachable from `roots` under `policy_local`
            indices = [-2] * n_states
            seen = [False] * n_states
            seen[0] = True
            rq: deque[int] = deque()
            for r in roots:
                if r is not None and 0 < r < n_states and not seen[r]:
                    seen[r] = True
                    rq.append(r)
            while rq:
                s = rq.popleft()
                pl = policy_local[s]
                if pl >= 0:
                    tr = transitions[s][pl]
                    outs = self.materialize_transition_outcomes(tr)
                    indices[s] = -1
                    active_nodes.append(s)
                    active_outs[s] = outs
                    active_trs[s] = tr
                    for nid, _ in outs:
                        if not seen[nid]:
                            seen[nid] = True
                            rq.append(nid)
                elif pl == _RESTART_ACTION:
                    be[s] = 1.0
                elif pl == _SELL_JACKPOT_ACTION:
                    st = states[s]
                    assert st is not None
                    j_idx = st[6]
                    al_credit[s] = self.jackpot_resales[j_idx] if j_idx >= 0 else 0.0
                    be[s] = 1.0
                    if 0 <= j_idx < n_jp:
                        gammas[j_idx][s] = 1.0
                else:
                    al_gross[s] = _INF
        else:
            for s in range(1, n_states):
                pl = policy_local[s]
                if pl >= 0:
                    tr = transitions[s][pl]
                    outs = self.materialize_transition_outcomes(tr)
                    active_nodes.append(s)
                    active_outs[s] = outs
                    active_trs[s] = tr
                else:
                    indices[s] = -2
                    if pl == _RESTART_ACTION:
                        be[s] = 1.0
                    elif pl == _SELL_JACKPOT_ACTION:
                        st = states[s]
                        assert st is not None
                        j_idx = st[6]
                        al_credit[s] = self.jackpot_resales[j_idx] if j_idx >= 0 else 0.0
                        be[s] = 1.0
                        if 0 <= j_idx < n_jp:
                            gammas[j_idx][s] = 1.0
                    else:
                        al_gross[s] = _INF

        sccs = tarjan_sccs_active(n_states, active_nodes, active_outs, indices)

        for comp in sccs:
            if len(comp) == 1:
                s = comp[0]
                tr = active_trs[s]
                assert tr is not None
                outs = active_outs[s]
                assert outs is not None
                p_self = 0.0
                sg = tr.cost_ex + tr.extra_penalty_ex
                sc = 0.0
                sk = 0.0 if tr.action_idx < 0 else 1.0
                sb = 0.0
                if n_jp:
                    s_gam = [0.0] * n_jp
                    for nid, pr in outs:
                        if nid == s:
                            p_self += pr
                        elif nid != 0:
                            sg += pr * al_gross[nid]
                            sc += pr * al_credit[nid]
                            sk += pr * al_clicks[nid]
                            sb += pr * be[nid]
                            for j in range(n_jp):
                                s_gam[j] += pr * gammas[j][nid]
                else:
                    for nid, pr in outs:
                        if nid == s:
                            p_self += pr
                        elif nid != 0:
                            sg += pr * al_gross[nid]
                            sk += pr * al_clicks[nid]
                            sb += pr * be[nid]
                denom = 1.0 - p_self
                if denom <= 1e-15:
                    al_gross[s] = _INF
                    be[s] = 1.0 if self.can_restart else 0.0
                else:
                    inv_d = 1.0 / denom
                    al_gross[s] = sg * inv_d
                    al_credit[s] = sc * inv_d
                    al_clicks[s] = sk * inv_d
                    be[s] = sb * inv_d
                    if n_jp:
                        for j in range(n_jp):
                            gammas[j][s] = s_gam[j] * inv_d
            else:
                m = len(comp)
                pos = {node: idx for idx, node in enumerate(comp)}
                if m <= 320:
                    rows: list[list[tuple[int, float]]] = []
                    rhs_g = [0.0] * m
                    rhs_b = [0.0] * m
                    rhs_c = [0.0] * m
                    rhs_k = [0.0] * m
                    rhs_gam = [[0.0] * m for _ in range(n_jp)]
                    for idx, s in enumerate(comp):
                        row_e: list[tuple[int, float]] = [(idx, 1.0)]
                        tr = active_trs[s]
                        assert tr is not None
                        outs = active_outs[s]
                        assert outs is not None
                        rg = tr.cost_ex + tr.extra_penalty_ex
                        rc = 0.0
                        rk = 0.0 if tr.action_idx < 0 else 1.0
                        rb = 0.0
                        for nid, pr in outs:
                            j_pos = pos.get(nid)
                            if j_pos is not None:
                                row_e.append((j_pos, -pr))
                            elif nid != 0:
                                rg += pr * al_gross[nid]
                                rk += pr * al_clicks[nid]
                                rb += pr * be[nid]
                                if n_jp:
                                    rc += pr * al_credit[nid]
                                    for j in range(n_jp):
                                        rhs_gam[j][idx] += pr * gammas[j][nid]
                        rows.append(row_e)
                        rhs_g[idx] = rg
                        rhs_b[idx] = rb
                        rhs_c[idx] = rc
                        rhs_k[idx] = rk
                    rhs_all: list[list[float]] = [rhs_g, rhs_b, rhs_k]
                    if n_jp:
                        rhs_all.append(rhs_c)
                    active_jp_rhs: list[int] = []
                    for j in range(n_jp):
                        if any(v > 0.0 for v in rhs_gam[j]):
                            rhs_all.append(rhs_gam[j])
                            active_jp_rhs.append(j)
                    sols = solve_multi_rhs_linear(m, rows, rhs_all)
                    sol_g, sol_b, sol_k = sols[0], sols[1], sols[2]
                    for idx, s in enumerate(comp):
                        al_gross[s] = sol_g[idx]
                        be[s] = sol_b[idx]
                        al_clicks[s] = sol_k[idx]
                    if n_jp:
                        sol_c = sols[3]
                        for idx, s in enumerate(comp):
                            al_credit[s] = sol_c[idx]
                        for offset, j in enumerate(active_jp_rhs):
                            sol_gj = sols[4 + offset]
                            for idx, s in enumerate(comp):
                                gammas[j][s] = sol_gj[idx]
                else:
                    for _ in range(600):
                        max_rel = 0.0
                        for s in comp:
                            tr = active_trs[s]
                            assert tr is not None
                            outs = active_outs[s]
                            assert outs is not None
                            ng = tr.cost_ex + tr.extra_penalty_ex
                            nc = 0.0
                            nk = 0.0 if tr.action_idx < 0 else 1.0
                            nb = 0.0
                            for nid, pr in outs:
                                if nid != 0:
                                    ng += pr * al_gross[nid]
                                    nc += pr * al_credit[nid]
                                    nk += pr * al_clicks[nid]
                                    nb += pr * be[nid]
                            rg = abs(ng - al_gross[s]) / max(1.0, abs(ng))
                            rb = abs(nb - be[s])
                            al_gross[s] = ng
                            al_credit[s] = nc
                            al_clicks[s] = nk
                            be[s] = nb
                            max_rel = max(max_rel, rg, rb)
                        if max_rel < 1e-10:
                            break
                    for j in range(n_jp):
                        for _ in range(300):
                            max_d = 0.0
                            for s in comp:
                                outs = active_outs[s]
                                assert outs is not None
                                ngj = sum(pr * gammas[j][nid] for nid, pr in outs if nid != 0)
                                max_d = max(max_d, abs(ngj - gammas[j][s]))
                                gammas[j][s] = ngj
                            if max_d < 1e-10:
                                break

        if self.can_restart and normal_id is not None:
            p_goal = max(0.0, min(1.0, 1.0 - be[normal_id]))
            if p_goal > 1e-15 and math.isfinite(al_gross[normal_id]):
                r_gross = (self.base_cost_ex + al_gross[normal_id]) / p_goal
                r_credit = al_credit[normal_id] / p_goal
                r_net = r_gross - r_credit
                r_clicks = al_clicks[normal_id] / p_goal
                r_restarts = be[normal_id] / p_goal
                p_jp_by = tuple(gammas[j][normal_id] for j in range(n_jp))
                cred_by = tuple(
                    (gammas[j][normal_id] * self.jackpot_resales[j]) / p_goal for j in range(n_jp)
                )
            else:
                r_gross = r_net = r_clicks = r_restarts = _INF
                r_credit = 0.0
                p_jp_by = tuple(0.0 for _ in range(n_jp))
                cred_by = tuple(0.0 for _ in range(n_jp))

            vals_net = [0.0] + [
                (al_gross[s] - al_credit[s] + be[s] * r_net) if math.isfinite(al_gross[s]) else _INF
                for s in range(1, n_states)
            ]
        else:
            p_goal = 1.0
            r_gross = r_net = r_clicks = r_restarts = _INF
            r_credit = 0.0
            p_jp_by = tuple(0.0 for _ in range(n_jp))
            cred_by = tuple(0.0 for _ in range(n_jp))
            vals_net = [0.0] + [
                (al_gross[s] - al_credit[s]) if math.isfinite(al_gross[s]) else _INF
                for s in range(1, n_states)
            ]

        return _PolicyEvalMetrics(
            policy_local=list(policy_local),
            values_net=vals_net,
            alphas_gross=al_gross,
            alphas_credit=al_credit,
            alphas_clicks=al_clicks,
            betas=be,
            gammas=gammas,
            restart_net_ex=r_net,
            restart_gross_ex=r_gross,
            restart_credit_ex=r_credit,
            restart_clicks=r_clicks,
            restart_restarts=r_restarts,
            p_goal_normal=p_goal,
            p_jackpot_normal=sum(p_jp_by),
            p_jackpot_by_idx=p_jp_by,
            credit_by_jackpot_idx=cred_by,
        )

    def _get_pi_layout(
        self,
        states: list[HyperState | None],
        transitions: list[list[_HyperTransition]],
        normal_id: int | None,
    ) -> dict[str, Any]:
        """Precompute and cache transition layout & itemgetters once per built hypergraph."""
        cache_key = (id(states), id(transitions), normal_id)
        cached = self._pi_layout_cache.get(cache_key)
        if cached is not None:
            return cached

        n_states = len(states)
        can_r = self.can_restart
        chaos_add_outs = self._chaos_add_outs
        n_chaos_floors = len(chaos_add_outs)

        jp_sinks: list[int] = []
        restart_sinks: list[int] = []
        jp_decisions: list[tuple[int, int, int]] = []
        # Each action state: (s, jp_idx, raw_direct, raw_chaos, raw_bcs)
        # raw_direct entry: (tag, base_c, is_click, col_p, local_i, *payload)
        #   tag=1: (n0, p0)
        #   tag=2: (n0, p0, n1, p1)
        #   tag=3: (n0, p0, n1, p1, n2, p2)
        #   tag=0: (probs_tup, getter, outs)
        # raw_chaos entry: (tag, base_c, is_click, col_p, local_i, f_i, *payload)
        raw_action_states: list[tuple[int, int, list[tuple[Any, ...]], list[tuple[Any, ...]]]] = []
        raw_state_costs: list[list[tuple[float, bool, float]]] = [[] for _ in range(n_states)]
        active_rids_sets: list[set[int]] = [set() for _ in range(n_chaos_floors)]

        for s in range(1, n_states):
            trs = transitions[s]
            st = states[s]
            assert st is not None
            jp_idx = st[6]

            if not trs:
                if can_r and s != normal_id:
                    if jp_idx >= 0:
                        jp_sinks.append(s)
                    else:
                        restart_sinks.append(s)
                continue

            if (
                can_r
                and s != normal_id
                and jp_idx >= 0
                and len(trs) == 1
                and trs[0].action_idx < 0
                and trs[0].cost_ex == 0.0
                and trs[0].extra_penalty_ex == 0.0
                and trs[0].collateral_brick_prob == 0.0
                and len(trs[0].outcomes) == 1
                and trs[0].outcomes[0][1] == 1.0
            ):
                raw_state_costs[s] = [(0.0, False, 0.0)]
                jp_decisions.append((s, jp_idx, trs[0].outcomes[0][0]))
                continue

            scosts: list[tuple[float, bool, float]] = []
            direct_raw: list[tuple[Any, ...]] = []
            chaos_raw: list[tuple[Any, ...]] = []
            for local_i, tr in enumerate(trs):
                base_c = tr.cost_ex + tr.extra_penalty_ex
                is_click = tr.action_idx >= 0
                col_p = tr.collateral_brick_prob
                scosts.append((base_c, is_click, col_p))
                if tr.chaos_floor_idx >= 0:
                    f_i = tr.chaos_floor_idx
                    r_outs = tr.chaos_rem_outcomes
                    r_set = active_rids_sets[f_i]
                    for rid, _ in r_outs:
                        r_set.add(rid)
                    nr = len(r_outs)
                    if nr == 1:
                        chaos_raw.append(
                            (1, base_c, is_click, col_p, local_i, f_i, r_outs[0][0], r_outs[0][1])
                        )
                    elif nr == 2:
                        chaos_raw.append(
                            (
                                2,
                                base_c,
                                is_click,
                                col_p,
                                local_i,
                                f_i,
                                r_outs[0][0],
                                r_outs[0][1],
                                r_outs[1][0],
                                r_outs[1][1],
                            )
                        )
                    elif nr == 3:
                        chaos_raw.append(
                            (
                                3,
                                base_c,
                                is_click,
                                col_p,
                                local_i,
                                f_i,
                                r_outs[0][0],
                                r_outs[0][1],
                                r_outs[1][0],
                                r_outs[1][1],
                                r_outs[2][0],
                                r_outs[2][1],
                            )
                        )
                    else:
                        chaos_raw.append((0, base_c, is_click, col_p, local_i, f_i, r_outs))
                else:
                    outs = tr.outcomes
                    no = len(outs)
                    if no == 1:
                        direct_raw.append(
                            (1, base_c, is_click, col_p, local_i, outs[0][0], outs[0][1])
                        )
                    elif no == 2:
                        direct_raw.append(
                            (
                                2,
                                base_c,
                                is_click,
                                col_p,
                                local_i,
                                outs[0][0],
                                outs[0][1],
                                outs[1][0],
                                outs[1][1],
                            )
                        )
                    elif no == 3:
                        direct_raw.append(
                            (
                                3,
                                base_c,
                                is_click,
                                col_p,
                                local_i,
                                outs[0][0],
                                outs[0][1],
                                outs[1][0],
                                outs[1][1],
                                outs[2][0],
                                outs[2][1],
                            )
                        )
                    else:
                        direct_raw.append((0, base_c, is_click, col_p, local_i, outs))
            raw_state_costs[s] = scosts
            if len(direct_raw) > 1:
                direct_raw.sort(key=lambda x: x[1])
            if len(chaos_raw) > 1:
                chaos_raw.sort(key=lambda x: x[1])
            can_hit_term = False
            for dt in direct_raw:
                tag = dt[0]
                if tag == 1:
                    if dt[5] == 0:
                        can_hit_term = True
                        break
                elif tag == 2:
                    if dt[5] == 0 or dt[7] == 0:
                        can_hit_term = True
                        break
                elif tag == 3:
                    if dt[5] == 0 or dt[7] == 0 or dt[9] == 0:
                        can_hit_term = True
                        break
                else:
                    if any(nid == 0 for nid, _ in dt[5]):
                        can_hit_term = True
                        break
            raw_action_states.append((s, jp_idx, direct_raw, chaos_raw, can_hit_term))

        # Order action_states in reverse-progress Gauss-Seidel order:
        # has_frac=True first (closed subgraph), then highest goal progress, then highest mod count
        raw_action_states.sort(
            key=lambda item: (
                0 if states[item[0]][7] else 1,  # type: ignore[index]
                -self._goal_progress_score(states[item[0]][1]),  # type: ignore[index]
                -(states[item[0]][3] + states[item[0]][4]),  # type: ignore[index]
                -states[item[0]][0],  # type: ignore[index]
            )
        )

        # Precompile chaos_add_outs dot-product descriptors for fast e_add evaluation
        compiled_add_by_floor: list[list[tuple[Any, ...]]] = []
        for f_i in range(n_chaos_floors):
            adds_f = chaos_add_outs[f_i]
            comp_f: list[tuple[Any, ...]] = []
            for rid in sorted(active_rids_sets[f_i]):
                sub = adds_f[rid]
                assert sub is not None
                ns = len(sub)
                if ns == 1:
                    comp_f.append((1, rid, sub[0][0], sub[0][1]))
                elif ns == 2:
                    comp_f.append((2, rid, sub[0][0], sub[0][1], sub[1][0], sub[1][1]))
                elif ns == 3:
                    comp_f.append(
                        (3, rid, sub[0][0], sub[0][1], sub[1][0], sub[1][1], sub[2][0], sub[2][1])
                    )
                else:
                    comp_f.append((0, rid, sub))
            compiled_add_by_floor.append(comp_f)

        layout = {
            "jp_sinks": jp_sinks,
            "restart_sinks": restart_sinks,
            "jp_decisions": jp_decisions,
            "raw_action_states": raw_action_states,
            "raw_state_costs": raw_state_costs,
            "compiled_add_by_floor": compiled_add_by_floor,
            "has_any_chaos": any(compiled_add_by_floor),
            "n_rem_max": len(chaos_add_outs[0]) if n_chaos_floors > 0 else 0,
        }
        self._pi_layout_cache[cache_key] = layout
        return layout

    def _solve_policy_iteration(
        self,
        states: list[HyperState | None],
        transitions: list[list[_HyperTransition]],
        normal_id: int | None,
        initial_policy: list[int],
        *,
        click_penalty_ex: float = 0.0,
        restart_penalty_ex: float = 0.0,
        collateral_penalty_ex: float = 0.0,
    ) -> list[int]:
        """Howard Policy Iteration over the hypergraph under a parameterized ergonomic objective."""
        native = self._get_native_hypergraph(states, transitions, normal_id)
        if native is not None:
            return native.solve_policy_iteration(
                initial_policy,
                click_penalty_ex=click_penalty_ex,
                restart_penalty_ex=restart_penalty_ex,
                collateral_penalty_ex=collateral_penalty_ex,
            )
        n_states = len(states)
        policy_local = list(initial_policy)
        eff_base_cost = self.base_cost_ex + restart_penalty_ex
        can_r = self.can_restart
        n_jp = self.n_jackpots
        jp_resales = self.jackpot_resales
        inf = _INF

        layout = self._get_pi_layout(states, transitions, normal_id)
        jp_sinks: list[int] = layout["jp_sinks"]
        restart_sinks: list[int] = layout["restart_sinks"]
        jp_decisions: list[tuple[int, int, int]] = layout["jp_decisions"]
        raw_action_states = layout["raw_action_states"]
        raw_state_costs = layout["raw_state_costs"]
        compiled_add_by_floor = layout["compiled_add_by_floor"]
        has_any_chaos: bool = layout["has_any_chaos"]
        n_chaos_floors = len(compiled_add_by_floor)
        n_rem_max: int = layout["n_rem_max"]

        # Reuse raw_action_states without copying tuples when collateral_penalty_ex == 0
        no_col = collateral_penalty_ex == 0.0
        add_click = click_penalty_ex if no_col else 0.0
        has_add_click = add_click != 0.0
        state_bc: list[list[float]] = [
            [
                base_c + (click_penalty_ex if is_c else 0.0) + collateral_penalty_ex * col_p
                for base_c, is_c, col_p in scosts
            ]
            for scosts in raw_state_costs
        ]

        if no_col:
            action_states = raw_action_states
        else:
            action_states = []
            for s, jp_idx, d_raw, c_raw, can_ht in raw_action_states:
                if d_raw:
                    d_sw = [
                        (
                            t[0],
                            t[1]
                            + (click_penalty_ex if t[2] else 0.0)
                            + collateral_penalty_ex * t[3],
                            *t[2:],
                        )
                        for t in d_raw
                    ]
                    if len(d_sw) > 1:
                        d_sw.sort(key=lambda x: x[1])
                else:
                    d_sw = d_raw
                if c_raw:
                    c_sw = [
                        (
                            t[0],
                            t[1]
                            + (click_penalty_ex if t[2] else 0.0)
                            + collateral_penalty_ex * t[3],
                            *t[2:],
                        )
                        for t in c_raw
                    ]
                    if len(c_sw) > 1:
                        c_sw.sort(key=lambda x: x[1])
                else:
                    c_sw = c_raw
                action_states.append((s, jp_idx, d_sw, c_sw, can_ht))

        e_add: list[list[float]] = [[0.0] * n_rem_max for _ in range(n_chaos_floors)]
        materialize = self.materialize_transition_outcomes

        # Persistent evaluation vectors across PI iterations for incremental dirty-SCC updates
        al = [0.0] * n_states
        al_gross_s = [0.0] * n_states if n_jp else al
        be = [0.0] * n_states
        active_outs: list[tuple[tuple[int, float], ...] | None] = [None] * n_states
        active_bc: list[float] = [0.0] * n_states

        def _eval_surrogate(changed_states: list[int] | None) -> tuple[list[float], float, float]:
            if changed_states is None:
                # Full evaluation on iteration 0
                indices = [-1] * n_states
                indices[0] = -2
                eval_nodes: list[int] = []
                for s in range(1, n_states):
                    pl = policy_local[s]
                    if pl >= 0:
                        tr = transitions[s][pl]
                        outs = (
                            tr.outcomes
                            if (tr.outcomes or tr.chaos_floor_idx < 0)
                            else materialize(tr)
                        )
                        eval_nodes.append(s)
                        active_outs[s] = outs
                        active_bc[s] = state_bc[s][pl]
                    else:
                        indices[s] = -2
                        active_outs[s] = None
                        if pl == _RESTART_ACTION:
                            al[s] = 0.0
                            if n_jp:
                                al_gross_s[s] = 0.0
                            be[s] = 1.0
                        elif pl == _SELL_JACKPOT_ACTION:
                            st = states[s]
                            assert st is not None
                            j_idx = st[6]
                            al[s] = -jp_resales[j_idx] if j_idx >= 0 else 0.0
                            if n_jp:
                                al_gross_s[s] = 0.0
                            be[s] = 1.0
                        else:
                            al[s] = inf
                            if n_jp:
                                al_gross_s[s] = inf
                            be[s] = 0.0
            else:
                # Incremental update: re-solve only nodes reaching a changed state
                for s in changed_states:
                    pl = policy_local[s]
                    if pl >= 0:
                        tr = transitions[s][pl]
                        outs = (
                            tr.outcomes
                            if (tr.outcomes or tr.chaos_floor_idx < 0)
                            else materialize(tr)
                        )
                        active_outs[s] = outs
                        active_bc[s] = state_bc[s][pl]
                    else:
                        active_outs[s] = None
                        if pl == _RESTART_ACTION:
                            al[s] = 0.0
                            if n_jp:
                                al_gross_s[s] = 0.0
                            be[s] = 1.0
                        elif pl == _SELL_JACKPOT_ACTION:
                            st = states[s]
                            assert st is not None
                            j_idx = st[6]
                            al[s] = -jp_resales[j_idx] if j_idx >= 0 else 0.0
                            if n_jp:
                                al_gross_s[s] = 0.0
                            be[s] = 1.0
                        else:
                            al[s] = inf
                            if n_jp:
                                al_gross_s[s] = inf
                            be[s] = 0.0

                rev_pol: list[list[int]] = [[] for _ in range(n_states)]
                for s in range(1, n_states):
                    outs_s = active_outs[s]
                    if outs_s is not None:
                        for nid, _ in outs_s:
                            if nid != 0 and nid != s:
                                rev_pol[nid].append(s)

                in_dirty = [False] * n_states
                dq: deque[int] = deque()
                for s in changed_states:
                    if not in_dirty[s]:
                        in_dirty[s] = True
                        dq.append(s)
                while dq:
                    v = dq.popleft()
                    for u in rev_pol[v]:
                        if not in_dirty[u]:
                            in_dirty[u] = True
                            dq.append(u)

                indices = [-2] * n_states
                eval_nodes = []
                for s in range(1, n_states):
                    if in_dirty[s] and active_outs[s] is not None:
                        indices[s] = -1
                        eval_nodes.append(s)

            sccs = tarjan_sccs_active(n_states, eval_nodes, active_outs, indices)

            for comp in sccs:
                if len(comp) == 1:
                    s = comp[0]
                    bc = active_bc[s]
                    outs = active_outs[s]
                    assert outs is not None
                    p_self = 0.0
                    sa = bc
                    sb = 0.0
                    if n_jp:
                        sg = bc
                        for nid, pr in outs:
                            if nid == s:
                                p_self += pr
                            elif nid != 0:
                                sa += pr * al[nid]
                                sg += pr * al_gross_s[nid]
                                sb += pr * be[nid]
                    elif can_r:
                        for nid, pr in outs:
                            if nid == s:
                                p_self += pr
                            elif nid != 0:
                                sa += pr * al[nid]
                                sb += pr * be[nid]
                    else:
                        for nid, pr in outs:
                            if nid == s:
                                p_self += pr
                            elif nid != 0:
                                sa += pr * al[nid]
                    denom = 1.0 - p_self
                    if denom <= 1e-15:
                        al[s] = inf
                        if n_jp:
                            al_gross_s[s] = inf
                        be[s] = 1.0 if can_r else 0.0
                    else:
                        inv_d = 1.0 / denom
                        al[s] = sa * inv_d
                        if n_jp:
                            al_gross_s[s] = sg * inv_d
                        if can_r:
                            be[s] = sb * inv_d
                else:
                    m = len(comp)
                    pos = {node: idx for idx, node in enumerate(comp)}
                    if m <= 320:
                        rows: list[list[tuple[int, float]]] = []
                        ra = [0.0] * m
                        rg = [0.0] * m if n_jp else ra
                        rb = [0.0] * m
                        for idx, s in enumerate(comp):
                            re_l: list[tuple[int, float]] = [(idx, 1.0)]
                            bc = active_bc[s]
                            outs = active_outs[s]
                            assert outs is not None
                            va = bc
                            vg = bc
                            vb = 0.0
                            for nid, pr in outs:
                                j = pos.get(nid)
                                if j is not None:
                                    re_l.append((j, -pr))
                                elif nid != 0:
                                    va += pr * al[nid]
                                    if n_jp:
                                        vg += pr * al_gross_s[nid]
                                    if can_r:
                                        vb += pr * be[nid]
                            rows.append(re_l)
                            ra[idx] = va
                            if n_jp:
                                rg[idx] = vg
                            if can_r:
                                rb[idx] = vb
                        if n_jp:
                            rhs_vec = [ra, rg, rb] if can_r else [ra, rg]
                        else:
                            rhs_vec = [ra, rb] if can_r else [ra]
                        sols = solve_multi_rhs_linear(m, rows, rhs_vec)
                        sa_l = sols[0]
                        if n_jp:
                            sg_l = sols[1]
                            sb_l = sols[2] if can_r else None
                            for idx, s in enumerate(comp):
                                al[s] = sa_l[idx]
                                al_gross_s[s] = sg_l[idx]
                                if sb_l is not None:
                                    be[s] = sb_l[idx]
                        else:
                            sb_l = sols[1] if can_r else None
                            for idx, s in enumerate(comp):
                                al[s] = sa_l[idx]
                                if sb_l is not None:
                                    be[s] = sb_l[idx]
                    else:
                        for _ in range(500):
                            md = 0.0
                            for s in comp:
                                bc = active_bc[s]
                                outs = active_outs[s]
                                assert outs is not None
                                na = bc
                                ng = bc
                                nb = 0.0
                                for nid, pr in outs:
                                    if nid != 0:
                                        na += pr * al[nid]
                                        if n_jp:
                                            ng += pr * al_gross_s[nid]
                                        if can_r:
                                            nb += pr * be[nid]
                                md = max(md, abs(na - al[s]) / max(1.0, abs(na)), abs(nb - be[s]))
                                al[s] = na
                                if n_jp:
                                    al_gross_s[s] = ng
                                if can_r:
                                    be[s] = nb
                            if md < 1e-9:
                                break

            if can_r and normal_id is not None:
                p_succ = 1.0 - be[normal_id]
                if p_succ > 1e-15 and math.isfinite(al[normal_id]):
                    gross_r = (eff_base_cost + al_gross_s[normal_id]) / p_succ
                    raw_r = (eff_base_cost + al[normal_id]) / p_succ
                    r_val = max(0.25 * gross_r, raw_r)
                else:
                    r_val = inf
                vals = [0.0] + [
                    (al[s] + be[s] * r_val) if math.isfinite(al[s]) else inf
                    for s in range(1, n_states)
                ]
            else:
                p_succ = 1.0
                r_val = inf
                vals = [0.0] + [al[s] for s in range(1, n_states)]
            return vals, r_val, p_succ

        sinks_initialized = False
        changed_states: list[int] | None = None
        for _ in range(25):
            vals, r_val, p_succ = _eval_surrogate(changed_states)
            if can_r and p_succ <= 1e-15:
                break
            next_changed: list[int] = []
            r_finite = math.isfinite(r_val)

            # Initialize zero-transition sink states once when r_val is finite
            if not sinks_initialized and can_r and r_finite:
                for s in restart_sinks:
                    if policy_local[s] != _RESTART_ACTION:
                        policy_local[s] = _RESTART_ACTION
                        next_changed.append(s)
                for s in jp_sinks:
                    if policy_local[s] != _SELL_JACKPOT_ACTION:
                        policy_local[s] = _SELL_JACKPOT_ACTION
                        next_changed.append(s)
                sinks_initialized = True

            if can_r and n_jp:
                sell_qs = (
                    [r_val - min(resale, 0.95 * r_val) for resale in jp_resales]
                    if r_finite
                    else [inf] * n_jp
                )
            else:
                sell_qs = []

            # Fast 2-way update for all jackpot decision nodes (hit_mask != 0, jp_idx >= 0)
            for s, jp_idx, cont_id in jp_decisions:
                cur_pl = policy_local[s]
                best_pl = cur_pl
                best_q = vals[s]
                tol = 1e-7 if best_q >= inf else max(1e-7, 1e-8 * abs(best_q))
                sq = sell_qs[jp_idx]
                if sq < best_q - tol:
                    best_q = sq
                    best_pl = _SELL_JACKPOT_ACTION
                    tol = max(1e-7, 1e-8 * abs(best_q))
                cq = vals[cont_id]
                if cq < best_q - tol:
                    best_q = cq
                    best_pl = 0
                if best_pl != cur_pl:
                    policy_local[s] = best_pl
                    vals[s] = best_q
                    next_changed.append(s)

            has_inf = max(vals) >= inf
            if not has_inf:
                min_v = min(vals)
                min_v_nt = min(vals[1:]) if n_states > 1 else 0.0
            else:
                min_v = min((v for v in vals if v < inf), default=0.0)
                min_v_nt = min_v
            min_v_lb = (min_v * (1.0 - 1e-9) if min_v >= 0.0 else min_v * (1.0 + 1e-9)) - 1e-9
            min_v_nt_lb = (
                min_v_nt * (1.0 - 1e-9) if min_v_nt >= 0.0 else min_v_nt * (1.0 + 1e-9)
            ) - 1e-9

            # Precompute E_add[f_idx][rid] once per iteration using unrolled dot products
            min_e_lb = min_v_lb
            if has_any_chaos:
                if not has_inf:
                    min_e_global = inf
                    for f_i in range(n_chaos_floors):
                        e_f = e_add[f_i]
                        for item in compiled_add_by_floor[f_i]:
                            tag = item[0]
                            if tag == 0:
                                acc = 0.0
                                for nid, pr in item[2]:
                                    acc += pr * vals[nid]
                                val_e = acc
                            elif tag == 2:
                                val_e = item[3] * vals[item[2]] + item[5] * vals[item[4]]
                            elif tag == 3:
                                val_e = (
                                    item[3] * vals[item[2]]
                                    + item[5] * vals[item[4]]
                                    + item[7] * vals[item[6]]
                                )
                            else:
                                val_e = item[3] * vals[item[2]]
                            e_f[item[1]] = val_e
                            if val_e < min_e_global:
                                min_e_global = val_e
                    if min_e_global < inf:
                        cand_e_lb = (
                            min_e_global * (1.0 - 1e-9)
                            if min_e_global >= 0.0
                            else min_e_global * (1.0 + 1e-9)
                        ) - 1e-9
                        if cand_e_lb > min_e_lb:
                            min_e_lb = cand_e_lb
                else:
                    for f_i in range(n_chaos_floors):
                        e_f = e_add[f_i]
                        for item in compiled_add_by_floor[f_i]:
                            tag = item[0]
                            if tag == 0:
                                acc = 0.0
                                for nid, pr in item[2]:
                                    vn = vals[nid]
                                    if vn >= inf:
                                        acc = inf
                                        break
                                    acc += pr * vn
                                e_f[item[1]] = acc
                            elif tag == 1:
                                v0 = vals[item[2]]
                                e_f[item[1]] = inf if v0 >= inf else item[3] * v0
                            elif tag == 2:
                                v0 = vals[item[2]]
                                v1 = vals[item[4]]
                                e_f[item[1]] = (
                                    inf if (v0 >= inf or v1 >= inf) else item[3] * v0 + item[5] * v1
                                )
                            else:
                                v0 = vals[item[2]]
                                v1 = vals[item[4]]
                                v2 = vals[item[6]]
                                e_f[item[1]] = (
                                    inf
                                    if (v0 >= inf or v1 >= inf or v2 >= inf)
                                    else item[3] * v0 + item[5] * v1 + item[7] * v2
                                )

            # Bellman improvement over active action states with unrolled dot products + bc pruning
            if not has_inf:
                for s, jp_idx, direct_l, chaos_l, can_ht in action_states:
                    cur_pl = policy_local[s]
                    best_pl = cur_pl
                    best_q = vals[s]
                    t_tol = 1e-8 * (-best_q if best_q < 0.0 else best_q)
                    tol = t_tol if t_tol > 1e-7 else 1e-7
                    best_thresh = best_q - tol

                    if can_r and s != normal_id:
                        if jp_idx >= 0:
                            sq = sell_qs[jp_idx]
                            if sq < best_thresh:
                                best_q = sq
                                best_pl = _SELL_JACKPOT_ACTION
                                t_tol = 1e-8 * (-best_q if best_q < 0.0 else best_q)
                                tol = t_tol if t_tol > 1e-7 else 1e-7
                                best_thresh = best_q - tol
                        elif r_val < best_thresh:
                            best_q = r_val
                            best_pl = _RESTART_ACTION
                            t_tol = 1e-8 * (-best_q if best_q < 0.0 else best_q)
                            tol = t_tol if t_tol > 1e-7 else 1e-7
                            best_thresh = best_q - tol

                    d_lb = min_v_lb if can_ht else min_v_nt_lb
                    if has_add_click:
                        cutoff = best_thresh - d_lb - add_click
                        for dt in direct_l:
                            bc = dt[1]
                            if bc >= cutoff:
                                break
                            bc_eff = bc + add_click if dt[2] else bc
                            tag = dt[0]
                            if tag == 0:
                                q = bc_eff
                                for nid, pr in dt[5]:
                                    q += pr * vals[nid]
                            elif tag == 1:
                                q = bc_eff + dt[6] * vals[dt[5]]
                            elif tag == 2:
                                q = bc_eff + dt[6] * vals[dt[5]] + dt[8] * vals[dt[7]]
                            else:
                                q = (
                                    bc_eff
                                    + dt[6] * vals[dt[5]]
                                    + dt[8] * vals[dt[7]]
                                    + dt[10] * vals[dt[9]]
                                )
                            if q < best_thresh:
                                best_q = q
                                best_pl = dt[4]
                                t_tol = 1e-8 * (-best_q if best_q < 0.0 else best_q)
                                tol = t_tol if t_tol > 1e-7 else 1e-7
                                best_thresh = best_q - tol
                                cutoff = best_thresh - d_lb - add_click

                        if chaos_l:
                            c_cutoff = best_thresh - min_e_lb - add_click
                            for ct in chaos_l:
                                bc = ct[1]
                                if bc >= c_cutoff:
                                    break
                                bc_eff = bc + add_click
                                e_f = e_add[ct[5]]
                                tag = ct[0]
                                if tag == 2:
                                    q = bc_eff + ct[7] * e_f[ct[6]] + ct[9] * e_f[ct[8]]
                                elif tag == 1:
                                    q = bc_eff + ct[7] * e_f[ct[6]]
                                elif tag == 3:
                                    q = (
                                        bc_eff
                                        + ct[7] * e_f[ct[6]]
                                        + ct[9] * e_f[ct[8]]
                                        + ct[11] * e_f[ct[10]]
                                    )
                                else:
                                    q = bc_eff
                                    for rid, pr in ct[6]:
                                        q += pr * e_f[rid]
                                if q < best_thresh:
                                    best_q = q
                                    best_pl = ct[4]
                                    t_tol = 1e-8 * (-best_q if best_q < 0.0 else best_q)
                                    tol = t_tol if t_tol > 1e-7 else 1e-7
                                    best_thresh = best_q - tol
                                    c_cutoff = best_thresh - min_e_lb - add_click
                    else:
                        cutoff = best_thresh - d_lb
                        for dt in direct_l:
                            bc = dt[1]
                            if bc >= cutoff:
                                break
                            tag = dt[0]
                            if tag == 0:
                                q = bc
                                for nid, pr in dt[5]:
                                    q += pr * vals[nid]
                            elif tag == 1:
                                q = bc + dt[6] * vals[dt[5]]
                            elif tag == 2:
                                q = bc + dt[6] * vals[dt[5]] + dt[8] * vals[dt[7]]
                            else:
                                q = (
                                    bc
                                    + dt[6] * vals[dt[5]]
                                    + dt[8] * vals[dt[7]]
                                    + dt[10] * vals[dt[9]]
                                )
                            if q < best_thresh:
                                best_q = q
                                best_pl = dt[4]
                                t_tol = 1e-8 * (-best_q if best_q < 0.0 else best_q)
                                tol = t_tol if t_tol > 1e-7 else 1e-7
                                best_thresh = best_q - tol
                                cutoff = best_thresh - d_lb

                        if chaos_l:
                            c_cutoff = best_thresh - min_e_lb
                            for ct in chaos_l:
                                bc = ct[1]
                                if bc >= c_cutoff:
                                    break
                                e_f = e_add[ct[5]]
                                tag = ct[0]
                                if tag == 2:
                                    q = bc + ct[7] * e_f[ct[6]] + ct[9] * e_f[ct[8]]
                                elif tag == 1:
                                    q = bc + ct[7] * e_f[ct[6]]
                                elif tag == 3:
                                    q = (
                                        bc
                                        + ct[7] * e_f[ct[6]]
                                        + ct[9] * e_f[ct[8]]
                                        + ct[11] * e_f[ct[10]]
                                    )
                                else:
                                    q = bc
                                    for rid, pr in ct[6]:
                                        q += pr * e_f[rid]
                                if q < best_thresh:
                                    best_q = q
                                    best_pl = ct[4]
                                    t_tol = 1e-8 * (-best_q if best_q < 0.0 else best_q)
                                    tol = t_tol if t_tol > 1e-7 else 1e-7
                                    best_thresh = best_q - tol
                                    c_cutoff = best_thresh - min_e_lb

                    if best_pl != cur_pl:
                        policy_local[s] = best_pl
                        vals[s] = best_q
                        if best_q < min_v_nt:
                            min_v_nt = best_q
                            min_v_nt_lb = (
                                min_v_nt * (1.0 - 1e-9)
                                if min_v_nt >= 0.0
                                else min_v_nt * (1.0 + 1e-9)
                            ) - 1e-9
                            if best_q < min_v:
                                min_v = best_q
                                min_v_lb = min_v_nt_lb
                        next_changed.append(s)
            else:
                for s, jp_idx, direct_l, chaos_l, _can_ht in action_states:
                    cur_pl = policy_local[s]
                    best_pl = cur_pl
                    best_q = vals[s]
                    tol = 1e-7 if best_q >= inf else max(1e-7, 1e-8 * abs(best_q))

                    if can_r and s != normal_id:
                        if jp_idx >= 0:
                            sq = sell_qs[jp_idx]
                            if sq < best_q - tol:
                                best_q = sq
                                best_pl = _SELL_JACKPOT_ACTION
                                tol = max(1e-7, 1e-8 * abs(best_q))
                        elif r_val < best_q - tol:
                            best_q = r_val
                            best_pl = _RESTART_ACTION
                            tol = max(1e-7, 1e-8 * abs(best_q))

                    cutoff = inf if best_q >= inf else (best_q - tol - min_v_lb - add_click)
                    for dt in direct_l:
                        bc = dt[1]
                        if bc >= cutoff:
                            break
                        bc_eff = bc + add_click if (add_click and dt[2]) else bc
                        tag = dt[0]
                        if tag == 0:
                            q = bc_eff
                            for nid, pr in dt[5]:
                                vn = vals[nid]
                                if vn >= inf:
                                    q = inf
                                    break
                                q += pr * vn
                        elif tag == 1:
                            v0 = vals[dt[5]]
                            q = inf if v0 >= inf else bc_eff + dt[6] * v0
                        elif tag == 2:
                            v0 = vals[dt[5]]
                            v1 = vals[dt[7]]
                            q = (
                                inf
                                if (v0 >= inf or v1 >= inf)
                                else bc_eff + dt[6] * v0 + dt[8] * v1
                            )
                        else:
                            v0 = vals[dt[5]]
                            v1 = vals[dt[7]]
                            v2 = vals[dt[9]]
                            q = (
                                inf
                                if (v0 >= inf or v1 >= inf or v2 >= inf)
                                else bc_eff + dt[6] * v0 + dt[8] * v1 + dt[10] * v2
                            )
                        if q < best_q - tol:
                            best_q = q
                            best_pl = dt[4]
                            tol = max(1e-7, 1e-8 * abs(best_q))
                            cutoff = best_q - tol - min_v_lb - add_click

                    if chaos_l:
                        for ct in chaos_l:
                            bc = ct[1]
                            if bc >= cutoff:
                                break
                            bc_eff = bc + add_click
                            e_f = e_add[ct[5]]
                            tag = ct[0]
                            if tag == 2:
                                v0 = e_f[ct[6]]
                                v1 = e_f[ct[8]]
                                q = (
                                    inf
                                    if (v0 >= inf or v1 >= inf)
                                    else bc_eff + ct[7] * v0 + ct[9] * v1
                                )
                            elif tag == 1:
                                v0 = e_f[ct[6]]
                                q = inf if v0 >= inf else bc_eff + ct[7] * v0
                            elif tag == 3:
                                v0 = e_f[ct[6]]
                                v1 = e_f[ct[8]]
                                v2 = e_f[ct[10]]
                                q = (
                                    inf
                                    if (v0 >= inf or v1 >= inf or v2 >= inf)
                                    else bc_eff + ct[7] * v0 + ct[9] * v1 + ct[11] * v2
                                )
                            else:
                                q = bc_eff
                                for rid, pr in ct[6]:
                                    ev_r = e_f[rid]
                                    if ev_r >= inf:
                                        q = inf
                                        break
                                    q += pr * ev_r
                            if q < best_q - tol:
                                best_q = q
                                best_pl = ct[4]
                                tol = max(1e-7, 1e-8 * abs(best_q))
                                cutoff = best_q - tol - min_v_lb - add_click

                    if best_pl != cur_pl:
                        policy_local[s] = best_pl
                        vals[s] = best_q
                        next_changed.append(s)

            if not next_changed:
                break
            changed_states = next_changed

        return policy_local

    def _build_proper_initial_policy(
        self,
        n_states: int,
        transitions: list[list[_HyperTransition]],
        normal_id: int | None,
    ) -> list[int]:
        # Fast-path when restartable: find one short positive-prob path normal_id -> _TERM_ID
        # and initialize all other states to _RESTART_ACTION (~4 active nodes on PI iter 0).
        if self.can_restart and normal_id is not None:
            parent: dict[int, tuple[int, int]] = {}
            visited_f = [False] * n_states
            visited_f[normal_id] = True
            fq: deque[int] = deque([normal_id])
            found_term = False
            while fq and not found_term:
                u = fq.popleft()
                for local_i, tr in enumerate(transitions[u]):
                    if tr.chaos_floor_idx >= 0:
                        continue
                    for nid, pr in tr.outcomes:
                        if pr <= 0.0:
                            continue
                        if nid == _TERM_ID:
                            parent[_TERM_ID] = (u, local_i)
                            found_term = True
                            break
                        if not visited_f[nid]:
                            visited_f[nid] = True
                            parent[nid] = (u, local_i)
                            fq.append(nid)
                    if found_term:
                        break
            if found_term:
                policy_local = [_RESTART_ACTION] * n_states
                policy_local[0] = _UNREACHABLE_ACTION
                cur = _TERM_ID
                while cur != normal_id:
                    prev_u, local_i = parent[cur]
                    policy_local[prev_u] = local_i
                    cur = prev_u
                return policy_local

        # General reverse BFS over non-Chaos transitions (non-restartable or Chaos-only path)
        rev_edges: list[list[tuple[int, int]]] = [[] for _ in range(n_states)]
        has_chaos = False
        for s in range(1, n_states):
            for local_i, tr in enumerate(transitions[s]):
                if tr.chaos_floor_idx >= 0:
                    has_chaos = True
                    continue
                for nid, _ in tr.outcomes:
                    rev_edges[nid].append((s, local_i))

        dist_to_term = [-1] * n_states
        dist_to_term[0] = 0
        policy_local = [_UNREACHABLE_ACTION] * n_states
        bfs_q: deque[int] = deque([0])
        while bfs_q:
            u = bfs_q.popleft()
            du = dist_to_term[u]
            for prev_s, local_i in rev_edges[u]:
                if dist_to_term[prev_s] == -1:
                    dist_to_term[prev_s] = du + 1
                    policy_local[prev_s] = local_i
                    bfs_q.append(prev_s)

        # If any required state still lacks a path to goal (e.g. non-restartable full-slot rare),
        # also propagate through factored Chaos transitions via rem_id -> add_outs.
        need_chaos_fallback = has_chaos and (
            (normal_id is not None and dist_to_term[normal_id] == -1)
            or (not self.can_restart and any(dist_to_term[s] == -1 for s in range(1, n_states)))
        )
        if need_chaos_fallback:
            chaos_add_outs = self._chaos_add_outs
            n_floors = len(chaos_add_outs)
            for _ in range(n_states):
                progressed = False
                rem_ok: list[list[bool]] = [
                    [
                        (sub is not None and any(dist_to_term[nid] != -1 for nid, _ in sub))
                        for sub in chaos_add_outs[f_i]
                    ]
                    for f_i in range(n_floors)
                ]
                for s in range(1, n_states):
                    if dist_to_term[s] != -1:
                        continue
                    for local_i, tr in enumerate(transitions[s]):
                        if tr.chaos_floor_idx >= 0:
                            ok_f = rem_ok[tr.chaos_floor_idx]
                            if any(ok_f[rid] for rid, _ in tr.chaos_rem_outcomes):
                                dist_to_term[s] = 1
                                policy_local[s] = local_i
                                bfs_q.append(s)
                                progressed = True
                                break
                while bfs_q:
                    u = bfs_q.popleft()
                    du = dist_to_term[u]
                    for prev_s, local_i in rev_edges[u]:
                        if dist_to_term[prev_s] == -1:
                            dist_to_term[prev_s] = du + 1
                            policy_local[prev_s] = local_i
                            bfs_q.append(prev_s)
                if not progressed:
                    break

        if self.can_restart:
            for s in range(1, n_states):
                if policy_local[s] == _UNREACHABLE_ACTION and s != normal_id:
                    policy_local[s] = _RESTART_ACTION
        return policy_local

    def simulate_policy_percentiles(
        self,
        states: list[HyperState | None],
        transitions: list[list[_HyperTransition]],
        metrics: _PolicyEvalMetrics,
        start_id: int,
        *,
        include_initial_base_cost: bool,
        n_sims: int = 2500,
        seed: int = 42,
    ) -> tuple[float, float, float]:
        """Fast renewal-reward Monte Carlo `(p50, p80, p95)` directly on the exact policy graph."""
        if start_id == _TERM_ID:
            return 0.0, 0.0, 0.0
        exact_v = (
            metrics.restart_net_ex
            if (include_initial_base_cost and self.can_restart and start_id == self._normal_id_ref)
            else (self.base_cost_ex if include_initial_base_cost else 0.0)
            + metrics.values_net[start_id]
        )
        if not math.isfinite(exact_v):
            return 0.0, 0.0, 0.0

        if seed >= 0:
            native = self._get_native_hypergraph(states, transitions, self._normal_id_ref)
            if native is not None:
                return native.simulate_policy_percentiles(
                    metrics.policy_local,
                    metrics.betas,
                    metrics.alphas_gross,
                    metrics.alphas_credit,
                    metrics.values_net,
                    metrics.restart_net_ex,
                    metrics.p_goal_normal,
                    start_id,
                    include_initial_base_cost,
                    n_sims,
                    seed,
                )

        policy_local = metrics.policy_local
        n_states = len(states)
        h_prob = [1.0] + [
            max(0.0, 1.0 - metrics.betas[s]) if self.can_restart else 1.0
            for s in range(1, n_states)
        ]
        rng = random.Random(seed)
        init_base = self.base_cost_ex if include_initial_base_cost else 0.0

        def _sample_success_cost(from_id: int, base_c: float) -> float:
            cur = from_id
            spend = base_c
            for _ in range(400):
                if cur == _TERM_ID:
                    return spend
                pl = policy_local[cur]
                if pl < 0:
                    return spend
                tr = transitions[cur][pl]
                spend += tr.cost_ex
                weighted = [
                    (nid, pr * h_prob[nid]) for nid, pr in tr.outcomes if pr * h_prob[nid] > 0.0
                ]
                tot = sum(w for _, w in weighted)
                if tot <= 0.0:
                    return spend
                r = rng.uniform(0.0, tot)
                acc = 0.0
                picked = weighted[-1][0]
                for nid, w in weighted:
                    acc += w
                    if r <= acc:
                        picked = nid
                        break
                cur = picked
            return spend

        def _sample_single_attempt(from_id: int, base_c: float) -> tuple[bool, float]:
            cur = from_id
            spend = base_c
            for _ in range(250):
                if cur == _TERM_ID:
                    return True, spend
                pl = policy_local[cur]
                if pl == _RESTART_ACTION:
                    return False, spend
                if pl == _SELL_JACKPOT_ACTION:
                    st = states[cur]
                    assert st is not None
                    j_idx = st[6]
                    credit = self.jackpot_resales[j_idx] if j_idx >= 0 else 0.0
                    return False, spend - credit
                if pl < 0:
                    return False, spend
                tr = transitions[cur][pl]
                spend += tr.cost_ex
                r = rng.random()
                acc = 0.0
                picked = tr.outcomes[-1][0]
                for nid, pr in tr.outcomes:
                    acc += pr
                    if r <= acc:
                        picked = nid
                        break
                cur = picked
            return False, spend

        p_succ_start = h_prob[start_id]
        if not self.can_restart or p_succ_start >= 1.0 - 1e-12:
            # Check deterministic single-path fast case
            if p_succ_start >= 1.0 - 1e-12:
                cur = start_id
                det_c = init_base
                is_det = True
                seen_d: set[int] = set()
                while cur != _TERM_ID:
                    if cur in seen_d:
                        is_det = False
                        break
                    seen_d.add(cur)
                    pl = policy_local[cur]
                    if pl < 0:
                        is_det = False
                        break
                    tr = transitions[cur][pl]
                    if len(tr.outcomes) != 1 or abs(tr.outcomes[0][1] - 1.0) > 1e-9:
                        is_det = False
                        break
                    det_c += tr.cost_ex
                    cur = tr.outcomes[0][0]
                if is_det:
                    return det_c, det_c, det_c
            samples = [_sample_success_cost(start_id, init_base) for _ in range(n_sims)]
            samples.sort()
            return (
                _percentile(samples, 0.50),
                _percentile(samples, 0.80),
                _percentile(samples, 0.95),
            )

        # Renewal-reward fast simulation from normal_id (and optional first attempt from start_id)
        norm_id = self._normal_id_ref if self._normal_id_ref is not None else start_id
        p_goal_norm = max(1e-12, metrics.p_goal_normal)
        beta_norm = max(0.0, min(1.0, 1.0 - p_goal_norm))

        succ_norm = [_sample_success_cost(norm_id, self.base_cost_ex) for _ in range(64)]
        mean_succ_norm = sum(succ_norm) / len(succ_norm)
        mean_att_norm = (
            self.base_cost_ex + metrics.alphas_gross[norm_id] - metrics.alphas_credit[norm_id]
        )
        exact_mean_fail = (
            (mean_att_norm - p_goal_norm * mean_succ_norm) / beta_norm
            if beta_norm > 1e-12
            else self.base_cost_ex
        )

        # Collect empirical non-goal attempt costs for dispersion (including jackpot credits)
        fail_samples: list[float] = []
        for _ in range(160):
            ok, c_att = _sample_single_attempt(norm_id, self.base_cost_ex)
            if not ok:
                fail_samples.append(c_att)
            if len(fail_samples) >= 80:
                break
        if fail_samples:
            emp_mean = sum(fail_samples) / len(fail_samples)
            shift = exact_mean_fail - emp_mean
            adj_fails = [x + shift for x in fail_samples]
            var_fail = sum((x - exact_mean_fail) ** 2 for x in adj_fails) / len(adj_fails)
            std_fail = math.sqrt(var_fail)
        else:
            adj_fails = []
            std_fail = 0.0

        log_q = math.log(max(1e-15, beta_norm)) if beta_norm > 0.0 else -1.0
        need_prefix_attempt = start_id != norm_id

        completed: list[float] = []
        append_c = completed.append
        rand = rng.random
        getrandbits = rng.getrandbits
        gauss = rng.gauss
        log_fn = math.log
        sqrt_fn = math.sqrt
        floor_fn = math.floor
        n_adj = len(adj_fails)
        adj_bits = n_adj.bit_length() if n_adj else 0
        # Exact bit-identical inlining of CPython Random._randbelow_with_getrandbits
        n_succ = len(succ_norm)
        succ_bits = n_succ.bit_length()
        for _ in range(n_sims):
            prefix_cost = 0.0
            if need_prefix_attempt:
                ok0, c0 = _sample_single_attempt(start_id, init_base)
                if ok0:
                    append_c(c0)
                    continue
                prefix_cost = c0

            if beta_norm <= 1e-15:
                k_fails = 0
            else:
                u = rand()
                if u < 1e-15:
                    u = 1e-15
                k_fails = int(floor_fn(log_fn(u) / log_q))
            idx_s = getrandbits(succ_bits)
            while idx_s >= n_succ:
                idx_s = getrandbits(succ_bits)
            c_succ = succ_norm[idx_s]
            if k_fails == 0:
                c_fail_sum = 0.0
            elif n_adj and k_fails <= 24:
                c_fail_sum = 0.0
                for _ in range(k_fails):
                    idx_f = getrandbits(adj_bits)
                    while idx_f >= n_adj:
                        idx_f = getrandbits(adj_bits)
                    c_fail_sum += adj_fails[idx_f]
            elif std_fail > 0.0:
                c_fail_sum = k_fails * exact_mean_fail + sqrt_fn(k_fails) * std_fail * gauss(
                    0.0, 1.0
                )
            else:
                c_fail_sum = k_fails * exact_mean_fail
            append_c(prefix_cost + c_fail_sum + c_succ)

        completed.sort()
        return (
            _percentile(completed, 0.50),
            _percentile(completed, 0.80),
            _percentile(completed, 0.95),
        )

    def extract_policy_steps(
        self,
        states: list[HyperState | None],
        transitions: list[list[_HyperTransition]],
        metrics: _PolicyEvalMetrics,
        start_id: int,
    ) -> tuple[list[CraftPolicyStep], list[str]]:
        """Extract canonical step-by-step playbook and jackpot stop-and-sell triggers."""
        steps: list[CraftPolicyStep] = []
        n_states = len(states)
        h_prob = [1.0] + [
            max(0.0, 1.0 - metrics.betas[s]) if self.can_restart else 1.0
            for s in range(1, n_states)
        ]
        cur_id = start_id
        visited: set[int] = set()
        step_idx = 0
        total_req = self._total_required_hits()

        while cur_id != _TERM_ID and cur_id not in visited and step_idx < 12:
            visited.add(cur_id)
            pl = metrics.policy_local[cur_id]
            if pl < 0:
                break
            tr = transitions[cur_id][pl]
            outs = self.materialize_transition_outcomes(tr)
            if tr.action_idx < 0:
                # Transparent 0-cost continue decision node (forfeiting jackpot sale)
                cur_id = outs[0][0]
                continue
            act = self.actions[tr.action_idx]
            cur_st = states[cur_id]
            assert cur_st is not None
            cur_v = metrics.values_net[cur_id]
            cur_prog = self._goal_progress_score(cur_st[1])

            candidates: list[tuple[float, float, int, float]] = []
            for nid, pr in outs:
                if nid == cur_id or nid in visited:
                    continue
                candidates.append((pr * h_prob[nid], -metrics.values_net[nid], nid, pr))
            if not candidates:
                break
            candidates.sort(reverse=True)
            top_win = candidates[0][0]
            best_nxt = candidates[0][2]
            for wm, _neg_v, nid, _pr in candidates:
                if top_win > 0.0 and wm < 0.20 * top_win:
                    break
                if nid == _TERM_ID:
                    best_nxt = _TERM_ID
                    break
                nst = states[nid]
                assert nst is not None
                if self._goal_progress_score(nst[1]) > cur_prog or nst[8] > cur_st[8]:
                    best_nxt = nid
                    break

            best_nxt_v = metrics.values_net[best_nxt]
            p_progress = sum(
                pr
                for nid, pr in tr.outcomes
                if nid == best_nxt
                or (nid != cur_id and metrics.values_net[nid] <= best_nxt_v + 1e-6)
            )
            step_idx += 1
            rarity_label = _INT_TO_RARITY[cur_st[0]].value.capitalize()
            when_desc = (
                f"{rarity_label} {self.base.name} "
                f"({cur_prog}/{total_req} goal progress"
                + (", fractured" if cur_st[8] != 0 else "")
                + f", {cur_st[3]}P/{cur_st[4]}S)"
            )
            miss_actions = {
                metrics.policy_local[nid]
                for nid, _ in tr.outcomes
                if nid != _TERM_ID and nid != best_nxt and metrics.values_net[nid] >= cur_v - 1e-6
            }
            if cur_st[8] != 0:
                on_miss = "repeat_on_fractured_base"
            elif not self.can_restart:
                on_miss = "repair_or_whittle"
            elif _SELL_JACKPOT_ACTION in miss_actions and _RESTART_ACTION in miss_actions:
                on_miss = "sell_jackpot_or_restart_base"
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
                    recommended_action=act.label,
                    lever_ids=list(act.lever_ids),
                    step_cost_exalted=round(act.cost_ex, 4),
                    transition_probability=round(min(1.0, max(0.0, p_progress)), 6),
                    on_miss=on_miss,
                )
            )
            cur_id = best_nxt

        # Collect active jackpot sell triggers under this policy
        jp_triggers: list[str] = []
        for j, jp in enumerate(self.jackpots):
            p_j = metrics.p_jackpot_by_idx[j] if j < len(metrics.p_jackpot_by_idx) else 0.0
            cred_j = (
                metrics.credit_by_jackpot_idx[j] if j < len(metrics.credit_by_jackpot_idx) else 0.0
            )
            if p_j > 0.0:
                jp_triggers.append(
                    f"Sell on {jp.spec.label} (+{jp.resale_ex:.1f} Ex resale, "
                    f"p={p_j * 100:.2f}%/base, E[credit]={cred_j:.2f} Ex)"
                )

        return steps, jp_triggers

    def solve_all_profiles(
        self,
        *,
        include_normal_anchor: bool = False,
        n_sims: int = 2500,
        seed: int = 42,
    ) -> tuple[HypergraphPlanSolution, dict[str, CraftProfilePlan]]:
        """Build hypergraph once and synthesize `optimal_ev`, `safe_steady`, and `low_click`."""
        defer_frac = bool(
            self.can_restart and not self.init_state.has_fractured and self._actions_rare_frac
        )
        states, state_to_id, transitions, normal_id, init_id = self.build_graph(
            include_normal_anchor=include_normal_anchor,
            allow_fracture=not defer_frac,
        )
        self._normal_id_ref = normal_id
        n_states = len(states)
        base_policy = self._build_proper_initial_policy(n_states, transitions, normal_id)

        # 1. Exact optimal EV policy
        opt_pol = self._solve_policy_iteration(states, transitions, normal_id, base_policy)
        opt_met = self.evaluate_policy_exact(states, transitions, normal_id, opt_pol)

        # Verify mathematically whether Fracturing Orb could improve any state; expand if so
        if defer_frac and self._may_fracture_improve(
            states, opt_met.values_net, opt_met.restart_net_ex
        ):
            states, state_to_id, transitions, normal_id, init_id = self.build_graph(
                include_normal_anchor=include_normal_anchor,
                allow_fracture=True,
            )
            self._normal_id_ref = normal_id
            n_states = len(states)
            base_policy = self._build_proper_initial_policy(n_states, transitions, normal_id)
            opt_pol = self._solve_policy_iteration(states, transitions, normal_id, base_policy)
            opt_met = self.evaluate_policy_exact(states, transitions, normal_id, opt_pol)

        start_is_normal = self.can_restart and normal_id is not None and init_id == normal_id
        ref_cost = (
            opt_met.restart_gross_ex
            if (start_is_normal and math.isfinite(opt_met.restart_gross_ex))
            else max(
                1.0,
                opt_met.values_net[init_id] if math.isfinite(opt_met.values_net[init_id]) else 10.0,
            )
        )

        # 2. Warm-started homotopy sweep on the SAME pre-built hypergraph (~6 fast solves)
        step_scale = max(0.5, self.base_cost_ex)
        eval_roots: tuple[int, ...] = (
            (normal_id,)
            if (normal_id is not None and normal_id == init_id)
            else ((normal_id, init_id) if normal_id is not None else (init_id,))
        )
        sweep_params: list[tuple[float, float, float, bool]] = [
            # (click_penalty_ex, restart_penalty_ex, collateral_penalty_ex, warm_from_chain)
            (0.0, 1.0 * step_scale, 0.0, True),
            (0.0, 2.5 * step_scale, 0.05 * ref_cost, False),
            (0.5, 1.5 * step_scale, 0.0, True),
            (2.5, 8.0 * step_scale, 0.0, True),
            (12.0, 35.0 * step_scale, 0.0, True),
        ]

        seen_policies: dict[tuple[int, ...], _PolicyEvalMetrics] = {tuple(opt_pol): opt_met}
        chain_pol = opt_pol
        for c_pen, r_pen, col_pen, advance_chain in sweep_params:
            pol = self._solve_policy_iteration(
                states,
                transitions,
                normal_id,
                chain_pol,
                click_penalty_ex=c_pen,
                restart_penalty_ex=r_pen,
                collateral_penalty_ex=col_pen,
            )
            if advance_chain:
                chain_pol = pol
            key = tuple(pol)
            if key not in seen_policies:
                met = self.evaluate_policy_exact(
                    states, transitions, normal_id, pol, roots=eval_roots
                )
                if math.isfinite(met.values_net[init_id]) and (
                    not self.can_restart or met.p_goal_normal > 1e-12
                ):
                    seen_policies[key] = met

        # Evaluate percentiles with Common Random Numbers (same seed) for fair tail comparison
        evaluated: list[tuple[_PolicyEvalMetrics, float, float, float, float, float, float]] = []
        for met in seen_policies.values():
            if start_is_normal:
                ev_net = met.restart_net_ex
                ev_gross = met.restart_gross_ex
                ev_clicks = met.restart_clicks
            else:
                ev_net = self.base_cost_ex + met.values_net[init_id]
                ev_gross = (
                    self.base_cost_ex
                    + met.alphas_gross[init_id]
                    + (
                        met.betas[init_id] * met.restart_gross_ex
                        if self.can_restart and math.isfinite(met.restart_gross_ex)
                        else 0.0
                    )
                )
                ev_clicks = met.alphas_clicks[init_id] + (
                    met.betas[init_id] * met.restart_clicks
                    if self.can_restart and math.isfinite(met.restart_clicks)
                    else 0.0
                )

            p50, p80, p95 = self.simulate_policy_percentiles(
                states,
                transitions,
                met,
                init_id,
                include_initial_base_cost=True,
                n_sims=n_sims,
                seed=seed,
            )
            evaluated.append((met, ev_net, ev_gross, p50, p80, p95, ev_clicks))

        # Select optimal_ev
        best_ev_entry = min(evaluated, key=lambda x: (x[1], x[5], x[6]))
        opt_net_val = max(1.0, abs(best_ev_entry[1]))

        # Select safe_steady: lowest P95 / P80 tail risk; if tied on absolute P95, prefer
        # higher per-base success rate / tighter relative tail spread within +35% EV budget.
        safe_pool = [
            e for e in evaluated if e[1] <= best_ev_entry[1] + max(15.0, 0.35 * opt_net_val)
        ] or [best_ev_entry]
        strictly_lower_p95 = [e for e in safe_pool if e[5] < best_ev_entry[5] - 1.0]
        if strictly_lower_p95:
            safe_entry = min(strictly_lower_p95, key=lambda x: (x[5], x[4], x[1]))
        else:
            # Prefer higher p_succ (fewer restarts / tighter P95-P50 spread) within +35% EV
            safe_entry = min(
                safe_pool,
                key=lambda x: (
                    (x[5] - x[3]) / max(1.0, x[1]),  # relative tail spread (P95 - P50) / EV
                    -(x[0].p_goal_normal if start_is_normal else (1.0 - x[0].betas[init_id])),
                    x[5],
                    x[1],
                ),
            )

        # Select low_click: minimal expected clicks & base restarts within practical EV ceiling
        click_pool = [
            e for e in evaluated if e[1] <= best_ev_entry[1] + max(25.0, 2.5 * opt_net_val)
        ] or evaluated
        low_click_entry = min(
            click_pool,
            key=lambda x: (
                x[6] + 2.0 * (x[0].restart_restarts if start_is_normal else x[0].betas[init_id]),
                x[6],
                x[1],
            ),
        )

        def _build_profile_plan(
            name: Literal["optimal_ev", "safe_steady", "low_click"],
            entry: tuple[_PolicyEvalMetrics, float, float, float, float, float, float],
        ) -> CraftProfilePlan:
            met, ev_net, ev_gross, p50, p80, p95, ev_clicks = entry
            if start_is_normal:
                ev_restarts = met.restart_restarts
                ev_credit = met.restart_credit_ex
                p_succ = met.p_goal_normal
                p_jp = met.p_jackpot_normal
            else:
                ev_restarts = (
                    met.betas[init_id] * (1.0 + met.restart_restarts)
                    if (self.can_restart and math.isfinite(met.restart_restarts))
                    else 0.0
                )
                ev_credit = max(0.0, ev_gross - ev_net)
                p_succ = max(0.0, 1.0 - met.betas[init_id]) if self.can_restart else 1.0
                p_jp = sum(met.gammas[j][init_id] for j in range(self.n_jackpots))

            div_rate = self.price_book.divine_rate_ex
            ev_div = (ev_net / div_rate) if (div_rate and div_rate > 0) else None
            steps, jp_trigs = self.extract_policy_steps(states, transitions, met, init_id)

            if name == "optimal_ev":
                summary = (
                    f"Minimum net expected cost ({ev_net:.1f} Ex, "
                    f"{ev_clicks:.1f} clicks, {ev_restarts:.1f} restarts)."
                )
            elif name == "safe_steady":
                if met is best_ev_entry[0]:
                    summary = (
                        f"Already tail-risk optimal (P80={p80:.1f} Ex, P95={p95:.1f} Ex, "
                        f"p_succ={p_succ * 100:.2f}%/base)."
                    )
                else:
                    summary = (
                        f"Lower variance & tail risk (P80={p80:.1f} Ex, P95={p95:.1f} Ex vs "
                        f"{best_ev_entry[5]:.1f} Ex; EV={ev_net:.1f} Ex)."
                    )
            else:
                if met is best_ev_entry[0]:
                    summary = (
                        f"Already minimal clicks ({ev_clicks:.1f} clicks, "
                        f"{ev_restarts:.1f} restarts, EV={ev_net:.1f} Ex)."
                    )
                else:
                    summary = (
                        f"Reduced clicks/restarts ({ev_clicks:.1f} clicks vs "
                        f"{best_ev_entry[6]:.1f}, {ev_restarts:.1f} restarts; EV={ev_net:.1f} Ex)."
                    )

            return CraftProfilePlan(
                profile=name,
                summary=summary,
                expected_cost_ex=round(ev_net, 2),
                gross_expected_cost_ex=round(ev_gross, 2),
                expected_jackpot_credit_ex=round(ev_credit, 2),
                expected_cost_divine=round(ev_div, 3) if ev_div is not None else None,
                p50_ex=round(p50, 2),
                p80_ex=round(p80, 2),
                p95_ex=round(p95, 2),
                expected_clicks=round(ev_clicks, 2),
                expected_restarts=round(ev_restarts, 2),
                success_probability_per_base=round(p_succ, 6),
                jackpot_probability_per_base=round(p_jp, 6),
                policy_steps=steps,
                jackpot_triggers=jp_trigs,
            )

        profiles: dict[str, CraftProfilePlan] = {
            "optimal_ev": _build_profile_plan("optimal_ev", best_ev_entry),
            "safe_steady": _build_profile_plan("safe_steady", safe_entry),
            "low_click": _build_profile_plan("low_click", low_click_entry),
        }

        sol = HypergraphPlanSolution(
            states=states,
            state_to_id=state_to_id,
            actions=self.actions,
            transitions=transitions,
            normal_state_id=normal_id,
            init_state_id=init_id,
            can_restart=self.can_restart,
            want_specs=self.want_specs,
            flex_groups=self.flex_groups,
            atom_specs=self.atom_specs,
            jackpots=self.jackpots,
            solver=self,
            optimal_metrics=best_ev_entry[0],
        )
        return sol, profiles

