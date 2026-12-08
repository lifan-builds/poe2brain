# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Cross-backend numerical parity tests between Rust `poe2_craft_core` cdylib and pure Python."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from poe2brain.crafting import _linalg
from poe2brain.crafting.hypergraph import (
    HypergraphSspSolver,
    JackpotSpec,
    parse_flex_expression,
    parse_jackpot_expression,
    plan_craft_v2,
)
from poe2brain.crafting.mdp_solver import PriceBook
from poe2brain.crafting.odds import simulate_odds_trials
from poe2brain.crafting.pool import CraftingState, ModPoolEngine
from poe2brain.crafting.profit import CraftProfitScanner
from poe2brain.models.items import ItemRarity


def _run_pure_python[T](fn: Callable[[], T]) -> T:
    saved_lib = _linalg._NATIVE_LIB
    saved_chk = _linalg._NATIVE_CHECKED
    try:
        _linalg._NATIVE_LIB = None
        _linalg._NATIVE_CHECKED = True
        return fn()
    finally:
        _linalg._NATIVE_LIB = saved_lib
        _linalg._NATIVE_CHECKED = saved_chk


def test_linear_solver_rust_python_parity() -> None:
    if not _linalg.has_native_craft_core():
        pytest.skip("Compiled poe2_craft_core cdylib not present")

    # 1. Small dense (n=8) + 2. Sparse M-matrix (n=64) + 3. Pivoting required (zero diagonal)
    for n in (8, 64):
        rows: list[list[tuple[int, float]]] = []
        rhs1 = [float((i % 7) + 1) for i in range(n)]
        rhs2 = [0.25 if i % 3 == 0 else -0.1 for i in range(n)]
        rhs3 = [1.0 / (i + 1) for i in range(n)]
        for i in range(n):
            row = [(i, 1.0)]
            if i + 1 < n:
                row.append((i + 1, -0.32))
            if i > 0:
                row.append((i - 1, -0.24))
            if i + 5 < n:
                row.append((i + 5, -0.14))
            rows.append(row)

        py_sols = _linalg._solve_multi_rhs_linear_py(n, rows, [rhs1, rhs2, rhs3])
        rs_sols = _linalg.solve_multi_rhs_linear(n, rows, [rhs1, rhs2, rhs3])
        assert len(rs_sols) == len(py_sols) == 3
        for p_vec, r_vec in zip(py_sols, rs_sols, strict=True):
            assert r_vec == pytest.approx(p_vec, abs=1e-11, rel=1e-11)

    # Zero-diagonal permutation system (forces dense pivoting fallback inside Rust)
    n_piv = 12
    piv_rows = [[((i + 1) % n_piv, 1.0), (i, 0.0)] for i in range(n_piv)]
    piv_rhs = [float(i + 1) for i in range(n_piv)]
    py_piv = _linalg._solve_multi_rhs_linear_py(n_piv, piv_rows, [piv_rhs])
    rs_piv = _linalg.solve_multi_rhs_linear(n_piv, piv_rows, [piv_rhs])
    assert rs_piv[0] == pytest.approx(py_piv[0], abs=1e-11)


def test_tarjan_scc_rust_python_parity() -> None:
    if not _linalg.has_native_craft_core():
        pytest.skip("Compiled poe2_craft_core cdylib not present")

    n_nodes = 320
    active_outs: list[list[tuple[int, float]] | None] = [None] * n_nodes
    indices_py = [-1] * n_nodes
    indices_py[0] = -2
    active_nodes: list[int] = []
    for s in range(1, n_nodes):
        if s % 17 == 0:
            indices_py[s] = -2
            continue
        active_nodes.append(s)
        outs: list[tuple[int, float]] = []
        if s % 4 == 0 and s >= 4:
            # Create small 4-node cycles
            outs.append((s - 3, 0.5))
            outs.append((0, 0.5))
        elif s + 1 < n_nodes:
            outs.append((s + 1, 0.7))
            outs.append((0, 0.3))
        else:
            outs.append((0, 1.0))
        active_outs[s] = outs

    indices_rs = list(indices_py)
    sccs_py = _linalg._tarjan_sccs_active_py(n_nodes, active_nodes, active_outs, indices_py)
    sccs_rs = _linalg.tarjan_sccs_active(n_nodes, active_nodes, active_outs, indices_rs)
    assert [sorted(c) for c in sccs_rs] == [sorted(c) for c in sccs_py]
    assert indices_rs == indices_py


def test_hypergraph_solver_and_mc_rust_python_parity() -> None:
    if not _linalg.has_native_craft_core():
        pytest.skip("Compiled poe2_craft_core cdylib not present")

    with ModPoolEngine() as eng:
        for wants, flexes, jps, prices in (
            (
                ["T2 maximum Life"],
                ["2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"],
                ["T1 Chaos Resistance:150"],
                None,
            ),
            (
                ["T1 maximum Life", "T1 Fire Resistance"],
                [],
                [],
                {"Fracturing Orb": 5.0},
            ),
        ):
            rs_res = plan_craft_v2(
                eng,
                base="Prismatic Ring",
                ilvl=82,
                want_mods=wants,
                flex_exprs=flexes,
                jackpot_exprs=jps,
                currency_prices_ex=prices,
                base_cost_ex=2.0,
                n_sims=2000,
                seed=42,
            )
            py_res = _run_pure_python(
                lambda wants=wants, flexes=flexes, jps=jps, prices=prices: plan_craft_v2(
                    eng,
                    base="Prismatic Ring",
                    ilvl=82,
                    want_mods=wants,
                    flex_exprs=flexes,
                    jackpot_exprs=jps,
                    currency_prices_ex=prices,
                    base_cost_ex=2.0,
                    n_sims=2000,
                    seed=42,
                )
            )
            assert rs_res.state_count == py_res.state_count
            for key in ("optimal_ev", "safe_steady", "low_click"):
                rp, pp = rs_res.profiles[key], py_res.profiles[key]
                assert rp.expected_cost_ex == pytest.approx(pp.expected_cost_ex, abs=1e-9)
                assert rp.gross_expected_cost_ex == pytest.approx(
                    pp.gross_expected_cost_ex, abs=1e-9
                )
                assert rp.expected_jackpot_credit_ex == pytest.approx(
                    pp.expected_jackpot_credit_ex, abs=1e-9
                )
                assert rp.expected_clicks == pytest.approx(pp.expected_clicks, abs=1e-9)
                assert rp.expected_restarts == pytest.approx(pp.expected_restarts, abs=1e-9)
                assert rp.p50_ex == pytest.approx(pp.p50_ex, abs=1e-9)
                assert rp.p80_ex == pytest.approx(pp.p80_ex, abs=1e-9)
                assert rp.p95_ex == pytest.approx(pp.p95_ex, abs=1e-9)

        # Direct low-level unrounded parity check on raw policy metrics
        base = eng.resolve_base("Prismatic Ring")
        slug = base.poe2db_slug
        pb = PriceBook.build(None, use_fallback_prices=True)
        w_specs = [eng.resolve_target(slug, "T2 maximum Life", 82)]
        req_cnt, alts = parse_flex_expression(
            "2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"
        )
        flex_raw = [
            (
                req_cnt,
                "2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance",
                [eng.resolve_target(slug, a, 82) for a in alts],
            )
        ]
        jp_q, jp_ex = parse_jackpot_expression("T1 Chaos Resistance:150")
        assert jp_ex is not None
        jp_specs = [JackpotSpec(spec=eng.resolve_target(slug, jp_q, 82), resale_ex=jp_ex)]
        solver = HypergraphSspSolver(
            eng,
            base,
            82,
            want_specs=w_specs,
            flex_raw_groups=flex_raw,
            jackpots=jp_specs,
            price_book=pb,
            base_cost_ex=2.0,
            can_restart=True,
            use_fallback_prices=True,
            init_state=CraftingState(base=base, ilvl=82, rarity=ItemRarity.NORMAL),
        )
        states, _, trs, norm_id, _ = solver.build_graph(allow_fracture=False)
        solver._normal_id_ref = norm_id
        init_pol = solver._build_proper_initial_policy(len(states), trs, norm_id)

        rs_pol = solver._solve_policy_iteration(states, trs, norm_id, init_pol)
        rs_met = solver.evaluate_policy_exact(states, trs, norm_id, rs_pol)
        py_pol = _run_pure_python(
            lambda: solver._solve_policy_iteration(states, trs, norm_id, init_pol)
        )
        py_met = _run_pure_python(
            lambda: solver.evaluate_policy_exact(states, trs, norm_id, py_pol)
        )
        assert rs_pol == py_pol
        assert rs_met.restart_net_ex == pytest.approx(py_met.restart_net_ex, abs=1e-9)
        assert rs_met.restart_gross_ex == pytest.approx(py_met.restart_gross_ex, abs=1e-9)
        assert rs_met.restart_clicks == pytest.approx(py_met.restart_clicks, abs=1e-9)
        assert rs_met.values_net == pytest.approx(py_met.values_net, abs=1e-9)


def test_odds_and_profit_scanner_mc_rust_python_parity() -> None:
    if not _linalg.has_native_craft_core():
        pytest.skip("Compiled poe2_craft_core cdylib not present")

    for p, cost, n_trials, seed in (
        (0.015, 3.5, 5000, 42),
        (0.25, 1.0, 2000, 1337),
        (0.002, None, 3000, 7),
    ):
        rs_o = simulate_odds_trials(p, cost, n_trials, seed=seed)
        py_o = _run_pure_python(
            lambda p=p, cost=cost, n_trials=n_trials, seed=seed: simulate_odds_trials(
                p, cost, n_trials, seed=seed
            )
        )
        assert rs_o == py_o

    with ModPoolEngine() as eng:
        sc = CraftProfitScanner(pool_engine=eng)
        rs_rep = sc.scan(live_economy=False, live_trade=False, n_sims=1200, seed=77)
        py_rep = _run_pure_python(
            lambda: sc.scan(live_economy=False, live_trade=False, n_sims=1200, seed=77)
        )
        assert len(rs_rep.evaluations) == len(py_rep.evaluations) == 15
        for re, pe in zip(rs_rep.evaluations, py_rep.evaluations, strict=True):
            assert re.recipe_id == pe.recipe_id
            assert re.expected_cost_exalted == pytest.approx(pe.expected_cost_exalted, abs=1e-9)
            assert re.expected_profit_ex == pytest.approx(pe.expected_profit_ex, abs=1e-9)
            assert re.p50_ex == pytest.approx(pe.p50_ex, abs=1e-9)
            assert re.p80_ex == pytest.approx(pe.p80_ex, abs=1e-9)
            assert re.p95_ex == pytest.approx(pe.p95_ex, abs=1e-9)
