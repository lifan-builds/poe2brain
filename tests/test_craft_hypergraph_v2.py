# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.crafting import (
    CraftingMod,
    CraftingPlanner,
    CraftingState,
    ModPoolEngine,
    RemovedLeverError,
    parse_flex_expression,
    parse_jackpot_expression,
    plan_craft_v2,
    recommend_craft_next,
)
from poe2brain.crafting.hypergraph import HypergraphSspSolver, HyperState
from poe2brain.crafting.mdp_solver import PriceBook
from poe2brain.mcp import common, crafting_tools
from poe2brain.models.items import ItemRarity

HALF_CRAFTED_RING = """Item Class: Rings
Rarity: Rare
Foe Loop
Prismatic Ring
--------
Requires: Level 60
--------
Item Level: 82
--------
+10% to all Elemental Resistances (implicit)
--------
+125 to maximum Life
+42% to Fire Resistance
"""

JACKPOT_RING = """Item Class: Rings
Rarity: Rare
Blight Band
Prismatic Ring
--------
Requires: Level 81
--------
Item Level: 82
--------
+10% to all Elemental Resistances (implicit)
--------
+26% to Chaos Resistance
+12 to Accuracy Rating
"""

COMPLETE_FLEX_RING = """Item Class: Rings
Rarity: Rare
Storm Knot
Prismatic Ring
--------
Requires: Level 82
--------
Item Level: 82
--------
+10% to all Elemental Resistances (implicit)
--------
+128 to maximum Life
+43% to Fire Resistance
+44% to Cold Resistance
"""


@pytest.fixture(scope="module")
def engine() -> ModPoolEngine:
    eng = ModPoolEngine()
    yield eng
    eng.close()


@pytest.fixture(scope="module")
def planner(engine: ModPoolEngine) -> CraftingPlanner:
    return CraftingPlanner(engine)


@pytest.mark.parametrize(
    "desec_id",
    ["AbyssModRingAmanamuSuffixLifeLeechAmount", "AbyssModRingAmuletAmanamuPrefixRemnantEffect"],
)
@pytest.mark.parametrize("target_indices", [(0, 4), (4, 0), (0, 4, 2)])
def test_desecrated_target_fracture_and_removal_successors(
    engine: ModPoolEngine, target_indices: tuple[int, ...], desec_id: str
) -> None:
    ring = engine.resolve_base("Prismatic Ring")
    specs = [
        engine.resolve_target("Rings", query, 82)
        for query in (
            "T1 maximum Life",
            "T1 maximum Mana",
            "T1 Fire Resistance",
            "T1 Cold Resistance",
            desec_id,
        )
    ]
    state = CraftingState(
        base=ring,
        ilvl=82,
        rarity=ItemRarity.RARE,
        mods=[CraftingMod.from_entry(sp.matching_entries[0]) for sp in specs],
    )
    solver = HypergraphSspSolver(
        engine,
        ring,
        82,
        want_specs=[specs[i] for i in target_indices],
        flex_raw_groups=(),
        jackpots=(),
        price_book=PriceBook.build(),
        base_cost_ex=1.0,
        can_restart=True,
        use_fallback_prices=True,
        init_state=state,
    )
    start = solver.abstract_state(state)
    before = state.clone()
    before.mods.pop()
    bone = next(a for a in solver._actions_rare_bone if not a.omens)
    revealed, _, _ = solver._expand_action(solver.abstract_state(before), bone)
    assert dict(revealed)[start] > 0

    fracture = solver._actions_rare_frac[0]
    too_few = state.clone()
    too_few.mods.pop(1)
    assert solver._expand_action(solver.abstract_state(too_few), fracture) is None
    outcomes, _, miss = solver._expand_action(start, fracture)
    locks = {nxt[8]: prob for nxt, prob in outcomes}
    assert miss == locks[0] == (5 - len(target_indices)) / 4
    assert sum(locks.values()) == 1
    for bit, idx in enumerate(target_indices):
        mod = state.mods[idx]
        direct = engine.evaluate_action(state, {mod.mod_id}, fracture.lever.name)
        assert locks.get(1 << bit, 0) == direct.hit_probability == (0 if idx == 4 else 0.25)

    # Protect each mod separately to obtain its exact removal probability from the kernel.
    for annul in solver._actions_rare_annul:
        omens = [om.name for om in annul.omens]
        expected: dict[HyperState, float] = defaultdict(float)
        for idx, mod in enumerate(state.mods):
            direct = engine.evaluate_action(
                state, set(), annul.lever.name, omens, protected_mod_ids={mod.mod_id}
            )
            if direct.collateral_remove_probability:
                after = state.clone()
                after.mods.pop(idx)
                expected[solver.abstract_state(after)] += direct.collateral_remove_probability
        removed, _, collateral = solver._expand_action(start, annul)
        assert dict(removed) == pytest.approx(expected)
        protected = {state.mods[i].mod_id for i in target_indices}
        direct = engine.evaluate_action(
            state, set(), annul.lever.name, omens, protected_mod_ids=protected
        )
        assert collateral == pytest.approx(direct.collateral_remove_probability)


def test_desecrated_flex_target_moves_with_symmetry_and_lock(engine: ModPoolEngine) -> None:
    ring = engine.resolve_base("Prismatic Ring")
    life, mana, fire, cold, lightning = [
        engine.resolve_target("Rings", f"T1 {query}", 82)
        for query in (
            "maximum Life",
            "maximum Mana",
            "Fire Resistance",
            "Cold Resistance",
            "Lightning Resistance",
        )
    ]
    state = CraftingState(
        base=ring,
        ilvl=82,
        rarity=ItemRarity.RARE,
        mods=[CraftingMod.from_entry(sp.matching_entries[0]) for sp in (life, mana, fire, cold)],
    )
    state.mods.append(CraftingMod.from_entry(lightning.matching_entries[0], is_desecrated=True))
    solver = HypergraphSspSolver(
        engine,
        ring,
        82,
        want_specs=[life],
        flex_raw_groups=[(2, "res", [fire, lightning])],
        jackpots=(),
        price_book=PriceBook.build(),
        base_cost_ex=1.0,
        can_restart=True,
        use_fallback_prices=True,
        init_state=state,
    )
    assert solver._sym_classes == ((1, 2),)
    start = solver.abstract_state(state)
    locked = state.clone()
    locked.mods[2] = replace(locked.mods[2], fractured=True)
    outcomes, _, _ = solver._expand_action(start, solver._actions_rare_frac[0])
    locked_state = solver.abstract_state(locked)
    assert dict(outcomes)[locked_state] == 0.25
    light = next(a for a in solver._actions_rare_annul if a.has_light)
    for concrete, abstract in ((state, start), (locked, locked_state)):
        after = concrete.clone()
        after.mods.pop()
        removed, _, collateral = solver._expand_action(abstract, light)
        assert removed == [(solver.abstract_state(after), 1.0)]
        assert collateral == 1.0


def test_flex_and_jackpot_expression_parsing() -> None:
    req, alts = parse_flex_expression(
        "2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"
    )
    assert req == 2
    assert alts == ["T1 Fire Resistance", "T1 Cold Resistance", "T1 Lightning Resistance"]

    req_default, alts_default = parse_flex_expression("T1 Fire Resistance|T1 Cold Resistance")
    assert req_default == 1
    assert len(alts_default) == 2

    with pytest.raises(ValueError, match="1 <= M <= N"):
        parse_flex_expression("3:T1 Fire Resistance|T1 Cold Resistance")
    with pytest.raises(ValueError, match="1 <= M <= N"):
        parse_flex_expression("0:T1 Fire Resistance|T1 Cold Resistance")
    with pytest.raises(ValueError, match="cannot be empty"):
        parse_flex_expression("   ")

    mod_q, px = parse_jackpot_expression("T1 Chaos Resistance:150")
    assert mod_q == "T1 Chaos Resistance"
    assert px == pytest.approx(150.0)

    mod_q2, px2 = parse_jackpot_expression("T1 Chaos Resistance:2d", divine_rate_ex=450.0)
    assert mod_q2 == "T1 Chaos Resistance"
    assert px2 == pytest.approx(900.0)

    mod_q3, px3 = parse_jackpot_expression("T1 Chaos Resistance")
    assert mod_q3 == "T1 Chaos Resistance"
    assert px3 is None

    with pytest.raises(ValueError, match="positive"):
        parse_jackpot_expression("T1 Chaos Resistance:0")


def test_removed_lever_and_slot_feasibility_guards(engine: ModPoolEngine) -> None:
    with pytest.raises(RemovedLeverError):
        plan_craft_v2(
            engine,
            base="Prismatic Ring",
            ilvl=82,
            flex_exprs=["1:Omen of Homogenising Exaltation|T1 Fire Resistance"],
        )

    with pytest.raises(ValueError, match="exceeding"):
        plan_craft_v2(
            engine,
            base="Prismatic Ring",
            ilvl=82,
            want_mods=["T1 Fire Resistance", "T1 Cold Resistance"],
            flex_exprs=["2:T1 Lightning Resistance|T1 Chaos Resistance"],
        )


def test_hypergraph_v2_conjunctive_parity_and_flex_advantage(
    engine: ModPoolEngine, planner: CraftingPlanner
) -> None:
    v1 = planner.plan_craft(
        "Prismatic Ring",
        82,
        ["T1 maximum Life", "T1 Fire Resistance"],
        base_cost_ex=2.0,
        n_sims=1200,
    )
    v2_conj = plan_craft_v2(
        engine,
        base="Prismatic Ring",
        ilvl=82,
        want_mods=["T1 maximum Life", "T1 Fire Resistance"],
        base_cost_ex=2.0,
        n_sims=1200,
    )
    assert v2_conj.solver == "hypergraph_ssp_v2"
    assert v2_conj.expected_cost_exalted == pytest.approx(v1.expected_cost_exalted, rel=0.03)

    # Disjunctive 2-of-3 res + T2 Life must be cheaper than 2 specific T1 res + T2 Life
    v2_flex = plan_craft_v2(
        engine,
        base="Prismatic Ring",
        ilvl=82,
        want_mods=["T2 maximum Life"],
        flex_exprs=["2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"],
        base_cost_ex=2.0,
        n_sims=1500,
    )
    v2_strict = plan_craft_v2(
        engine,
        base="Prismatic Ring",
        ilvl=82,
        want_mods=["T2 maximum Life", "T1 Fire Resistance", "T1 Cold Resistance"],
        base_cost_ex=2.0,
        n_sims=1500,
    )
    assert len(v2_flex.flex_groups) == 1
    assert v2_flex.flex_groups[0].required_count == 2
    assert v2_flex.flex_groups[0].total_alternatives == 3
    assert v2_flex.expected_cost_exalted < v2_strict.expected_cost_exalted

    # Verify all 3 profiles exist with exact metrics and valid ordering
    assert set(v2_flex.profiles.keys()) == {"optimal_ev", "safe_steady", "low_click"}
    opt = v2_flex.profiles["optimal_ev"]
    safe = v2_flex.profiles["safe_steady"]
    low = v2_flex.profiles["low_click"]

    for prof in (opt, safe, low):
        assert prof.expected_cost_ex > 0
        assert prof.p50_ex <= prof.p80_ex + 1e-6 <= prof.p95_ex + 1e-6
        assert prof.expected_clicks > 0
        assert prof.expected_restarts >= 0
        assert 0.0 < prof.success_probability_per_base <= 1.0
        assert len(prof.policy_steps) >= 1

    assert opt.expected_cost_ex <= safe.expected_cost_ex + 0.05
    assert low.expected_clicks <= opt.expected_clicks + 0.05
    assert low.expected_restarts <= opt.expected_restarts + 0.05


def test_hypergraph_v2_jackpot_lowers_net_expected_cost(engine: ModPoolEngine) -> None:
    no_jp = plan_craft_v2(
        engine,
        base="Prismatic Ring",
        ilvl=82,
        want_mods=["T2 maximum Life"],
        flex_exprs=["2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"],
        base_cost_ex=2.0,
        n_sims=1200,
    )
    with_jp = plan_craft_v2(
        engine,
        base="Prismatic Ring",
        ilvl=82,
        want_mods=["T2 maximum Life"],
        flex_exprs=["2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"],
        jackpot_exprs=["T1 Chaos Resistance:150"],
        base_cost_ex=2.0,
        n_sims=1200,
    )
    assert len(with_jp.jackpots) == 1
    assert with_jp.jackpots[0].pricing_source == "explicit"
    assert with_jp.jackpots[0].resale_ex == pytest.approx(150.0)
    assert with_jp.expected_jackpot_credit_exalted > 0.0
    assert with_jp.expected_cost_exalted < no_jp.expected_cost_exalted
    assert with_jp.expected_cost_exalted == pytest.approx(
        with_jp.gross_expected_cost_exalted - with_jp.expected_jackpot_credit_exalted, abs=0.05
    )

    # Auto-estimated jackpot pricing without `:price` suffix also works cleanly
    auto_jp = plan_craft_v2(
        engine,
        base="Zealot Bow",
        ilvl=82,
        want_mods=["T2 Physical Damage"],
        jackpot_exprs=["T1 Elemental Damage with Attacks"],
        base_cost_ex=2.0,
        n_sims=800,
    )
    assert len(auto_jp.jackpots) == 1
    assert auto_jp.jackpots[0].pricing_source == "auto_estimated"
    assert auto_jp.jackpots[0].resale_ex > 0.0


def test_craft_next_v2_flex_jackpot_and_stop_loss(
    engine: ModPoolEngine, planner: CraftingPlanner
) -> None:
    # Half-crafted ring already has T1 Life + T1 Fire Res; wants T1 Life + 2-of-3 Ele Res
    rep = recommend_craft_next(
        engine,
        planner,
        item_text=HALF_CRAFTED_RING,
        target_mods=["T1 maximum Life"],
        flex_exprs=["2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"],
        base_cost_ex=2.0,
        offline_prices=True,
    )
    assert rep.solver_mode == "hypergraph_v2"
    assert rep.stop_loss_verdict == "continue"
    assert rep.continue_ev_ex is not None
    assert rep.restart_ev_ex is not None
    assert rep.continue_ev_ex < rep.restart_ev_ex
    assert rep.ev_savings_continuing_ex is not None and rep.ev_savings_continuing_ex > 0
    assert len(rep.flex_groups) == 1
    assert rep.flex_groups[0]["matched_count"] == 1
    assert rep.flex_groups[0]["satisfied"] is False
    assert rep.recommended_option is not None
    assert rep.recommended_option.collateral_brick_prob == 0.0

    # Complete ring -> already_complete
    done_rep = recommend_craft_next(
        engine,
        planner,
        item_text=COMPLETE_FLEX_RING,
        target_mods=["T1 maximum Life"],
        flex_exprs=["2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"],
        offline_prices=True,
    )
    assert done_rep.stop_loss_verdict == "already_complete"
    assert done_rep.continue_ev_ex == 0.0

    # Jackpot ring (0 target hits, T1 Chaos Resistance valued at 300 Ex) -> sell jackpot!
    jp_rep = recommend_craft_next(
        engine,
        planner,
        item_text=JACKPOT_RING,
        target_mods=["T2 maximum Life"],
        flex_exprs=["2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"],
        jackpot_exprs=["T1 Chaos Resistance:300"],
        base_cost_ex=2.0,
        offline_prices=True,
    )
    assert jp_rep.stop_loss_verdict == "sell_or_restart"
    assert jp_rep.sell_jackpot_recommended is True
    assert len(jp_rep.jackpot_hits) == 1
    assert jp_rep.sell_jackpot_ev_ex is not None
    assert jp_rep.restart_ev_ex is not None
    assert jp_rep.sell_jackpot_ev_ex < jp_rep.restart_ev_ex


def test_craft_profit_slim_default_and_full_mode_cli_and_mcp() -> None:
    runner = CliRunner()

    # Slim default CLI payload must be < 15 KB
    slim_res = runner.invoke(
        app, ["craft", "profit", "--offline-prices", "--sims", "400", "--json"]
    )
    assert slim_res.exit_code == 0, slim_res.output
    slim_bytes = len(slim_res.stdout.encode("utf-8"))
    assert slim_bytes < 15_000, f"Expected slim craft profit < 15 KB, got {slim_bytes} bytes"
    slim_data = json.loads(slim_res.stdout)
    assert slim_data["_payload_mode"] == "slim"
    assert slim_data["total_recipes_evaluated"] == 18
    assert slim_data["profitable_count"] >= 1
    assert len(slim_data["evaluations"]) == 18
    assert "execution_steps" not in slim_data["evaluations"][0]
    assert "confidence" in slim_data["evaluations"][0]
    assert "top_overall" not in slim_data

    # Full CLI payload with --full returns complete execution_steps & quotes
    full_res = runner.invoke(
        app, ["craft", "profit", "--offline-prices", "--sims", "400", "--full", "--json"]
    )
    assert full_res.exit_code == 0, full_res.output
    full_data = json.loads(full_res.stdout)
    assert full_data["_payload_mode"] == "full"
    assert len(full_data["evaluations"][0]["execution_steps"]) >= 1
    assert "base_market_quote" in full_data["evaluations"][0]
    assert "top_overall" in full_data

    # MCP slim default vs full=True
    mcp_slim = crafting_tools.poe2_scan_craft_profit(offline_prices=True, sims=300)
    assert mcp_slim["_payload_mode"] == "slim"
    assert len(json.dumps(mcp_slim).encode("utf-8")) < 15_000

    mcp_full = crafting_tools.poe2_scan_craft_profit(offline_prices=True, sims=300, full=True)
    assert mcp_full["_payload_mode"] == "full"
    assert "execution_steps" in mcp_full["evaluations"][0]


def test_cli_plan_v2_and_next_v2_strict_offline_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Ensure --offline-prices NEVER invokes live network EconomyService
    def _forbid_network(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Live network economy call attempted under --offline-prices!")

    monkeypatch.setattr(
        "poe2brain.trade.economy.EconomyService.get_bulk_crafting_prices", _forbid_network
    )
    monkeypatch.setattr(
        "poe2brain.trade.economy.EconomyService.get_reference_rates", _forbid_network
    )

    runner = CliRunner()

    # 1. `poe2 craft plan` auto-activates v2 when --flex is passed
    r_plan = runner.invoke(
        app,
        [
            "craft",
            "plan",
            "--base",
            "Prismatic Ring",
            "--ilvl",
            "82",
            "--want",
            "T2 maximum Life",
            "--flex",
            "2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance",
            "--base-cost",
            "2",
            "--sims",
            "800",
            "--offline-prices",
            "--json",
        ],
    )
    assert r_plan.exit_code == 0, r_plan.output
    p_data = json.loads(r_plan.stdout)
    assert p_data["solver"] == "hypergraph_ssp_v2"
    assert p_data["price_source"].startswith("pinned_snapshot:") and p_data["prices_as_of"]
    assert set(p_data["profiles"].keys()) == {"optimal_ev", "safe_steady", "low_click"}

    # 2. `poe2 craft plan-v2` subcommand works identically with --jackpot
    r_v2 = runner.invoke(
        app,
        [
            "craft",
            "plan-v2",
            "--base",
            "Prismatic Ring",
            "--ilvl",
            "82",
            "--want",
            "T2 maximum Life",
            "--flex",
            "2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance",
            "--jackpot",
            "T1 Chaos Resistance:150",
            "--base-cost",
            "2",
            "--sims",
            "800",
            "--offline-prices",
            "--json",
        ],
    )
    assert r_v2.exit_code == 0, r_v2.output
    v2_data = json.loads(r_v2.stdout)
    assert v2_data["solver"] == "hypergraph_ssp_v2"
    assert v2_data["price_source"].startswith("pinned_snapshot:") and v2_data["prices_as_of"]
    assert v2_data["expected_jackpot_credit_exalted"] > 0
    assert v2_data["expected_cost_exalted"] < p_data["expected_cost_exalted"]

    # 3. `poe2 craft next` with --item-file, --want, --flex, --offline-prices
    ring_file = tmp_path / "half_ring.txt"
    ring_file.write_text(HALF_CRAFTED_RING, encoding="utf-8")
    r_next = runner.invoke(
        app,
        [
            "craft",
            "next",
            "--item-file",
            str(ring_file),
            "--want",
            "T1 maximum Life",
            "--flex",
            "2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance",
            "--base-cost",
            "2",
            "--offline-prices",
            "--json",
        ],
    )
    assert r_next.exit_code == 0, r_next.output
    n_data = json.loads(r_next.stdout)
    assert n_data["solver_mode"] == "hypergraph_v2"
    assert n_data["stop_loss_verdict"] == "continue"
    assert n_data["continue_ev_ex"] < n_data["restart_ev_ex"]
    assert n_data["price_source"].startswith("pinned_snapshot:") and n_data["prices_as_of"]

    # 4. All 6 crafting MCP tools are registered cleanly (no duplicate crafting tools added)
    craft_tools = [fn.__name__ for fn in common.full_registry() if "craft" in fn.__name__]
    assert craft_tools == [
        "poe2_craft_odds",
        "poe2_craft_plan",
        "poe2_scan_craft_profit",
        "poe2_craft_semi_plan",
        "poe2_craft_next",
        "poe2_craft_sweetspot",
        "poe2_craft_omens",
    ]


_AMANAMU_PREFIX = "AbyssModRingAmuletAmanamuPrefixRemnantEffect"


def _ring_solvers(engine, targets, mods, *, fractured=(), jackpots=()):
    from poe2brain.crafting.mdp_solver import CraftingMdpSolver

    ring = engine.resolve_base("Gold Ring")
    by_id = {m.mod_id: m for m in engine.get_mod_tiers("Rings")}
    state = CraftingState(
        ring, 82, ItemRarity.RARE,
        [CraftingMod.from_entry(by_id[mid], fractured=mid in fractured) for mid in mods],
    )
    specs = [engine.resolve_target("Rings", target, 82) for target in targets]
    args = dict(price_book=PriceBook.build(), base_cost_ex=1, can_restart=True,
                use_fallback_prices=True, init_state=state)
    mdp = CraftingMdpSolver(engine, ring, 82, specs, **args)
    hyper = HypergraphSspSolver(engine, ring, 82, want_specs=specs, flex_raw_groups=(),
                                jackpots=jackpots, **args)
    return state, mdp, hyper


def test_mdp_fracture_excludes_desecrated_target_from_threshold_and_draw(engine):
    state, solver, _ = _ring_solvers(
        engine, ["FireResist8", _AMANAMU_PREFIX],
        [_AMANAMU_PREFIX, "FireResist8", "IncreasedLife1", "ColdResist1", "IncreasedMana1"],
    )
    fracture = solver._actions_rare_frac[0]
    outcomes, _ = solver._expand_action(solver.abstract_state(state), fracture)
    assert {s[7]: p for s, p in outcomes} == {0: 0.75, 1: 0.25}
    state.mods.pop()
    assert solver._expand_action(solver.abstract_state(state), fracture) is None


def test_crafted_limit_applies_to_both_planners(engine):
    from dataclasses import replace

    state, mdp, hyper = _ring_solvers(engine, ["EssenceBreach"], ["IncreasedLife1"])
    state.mods[0] = replace(state.mods[0], crafted=True)
    for solver in (mdp, hyper):
        action = next(a for a in solver._actions_rare_perf if not a.omens)
        state.crafted_modifier_limit = 1
        assert solver._expand_action(solver.abstract_state(state), action) is None
        state.crafted_modifier_limit = 2
        assert solver._expand_action(solver.abstract_state(state), action)


def test_breach_first_hit_is_forced_and_locked(engine):
    state, solver, _ = _ring_solvers(engine, ["EssenceBreach"], ["IncreasedLife1"])
    action = next(a for a in solver._actions_rare_perf if not a.omens)
    outcomes, _ = solver._expand_action(solver.abstract_state(state), action)
    assert [(s[6], s[7], p) for s, p in outcomes] == [(True, 1, 1.0)]
    plan = plan_craft_v2(engine, base="Gold Ring", want_mods=["EssenceBreach"], base_cost_ex=10)
    assert plan.expected_cost_exalted == pytest.approx(75.17, abs=0.01)


def test_bones_are_enumerated_after_fracture(engine):
    _, _, solver = _ring_solvers(
        engine, ["FireResist8", _AMANAMU_PREFIX], ["FireResist8"], fractured=["FireResist8"]
    )
    _, _, transitions, _, init = solver.build_graph()
    bones = {a.action_idx for a in solver._actions_rare_bone}
    assert any(t.action_idx in bones and dict(t.outcomes).get(0, 0) > 0 for t in transitions[init])


@pytest.mark.parametrize("echoes", [False, True])
def test_jackpot_is_disjoint_from_prioritized_unveil(engine, echoes):
    from poe2brain.crafting.hypergraph import JackpotSpec

    jp = engine.resolve_target("Rings", "AbyssModRingAmanamuSuffixLifeLeechAmount", 82)
    _, _, solver = _ring_solvers(engine, [_AMANAMU_PREFIX], [], jackpots=[JackpotSpec(jp, 50)])
    hit, _, jackpots, mp, ms = solver._desecrate_unveil_probs(
        (), 0, -1, open_p=True, open_s=True, boss_tag="amanamu", floor=1, has_echoes=echoes
    )
    draws = 2 if echoes else 1
    assert hit == pytest.approx(1 - (5 / 8) ** draws)
    # Three choices from eight equal-weight families, six of which miss both.
    assert dict(jackpots)[0] == pytest.approx((5 / 8) ** draws - (20 / 56) ** draws)
    assert hit + dict(jackpots)[0] + mp + ms == pytest.approx(1)


@pytest.mark.parametrize(
    ("desec", "ordinary", "side"),
    [(_AMANAMU_PREFIX, "IncreasedLife1", "prefix"),
     ("AbyssModRingAmanamuSuffixLifeLeechAmount", "ColdResist1", "suffix")],
)
def test_annul_splits_ordinary_and_desecrated_junk(engine, desec, ordinary, side):
    state, _, solver = _ring_solvers(engine, ["FireResist8"], [ordinary, desec])
    action = next(a for a in solver._actions_rare_annul if a.side_con and a.side_con.value == side)
    outcomes, _, _ = solver._expand_action(solver.abstract_state(state), action)
    assert {bool(s[5]): p for s, p in outcomes} == {False: 0.5, True: 0.5}


@pytest.mark.parametrize(
    ("mods", "expected"),
    [
        (["IncreasedLife1", "ColdResist4"], {(0, 2, 0): 1}),
        (["IncreasedLife1", "ColdResist1"], {(0, 2, 0): 0.5, (1, 1, 0): 0.5}),
        (["IncreasedLife8", "ColdResist1"], {(1, 1, 0): 1}),
        (["IncreasedLife1", "ColdResist4", "IncreasedMana1"],
         {(1, 2, 0): 0.5, (1, 2, 2): 0.5}),
    ],
)
def test_whittling_removes_only_minimum_level_ties(engine, mods, expected):
    state, mdp, hyper = _ring_solvers(engine, ["FireResist8", "IncreasedMana12"],
                                      ["FireResist8", *mods])
    v1, _ = mdp._remove_one_dist(mdp.abstract_state(state), side_con=None, whittling=True)
    v2, _, _ = hyper._removal_dist(hyper.abstract_state(state), side_con=None,
                                   has_whittling=True, has_light=False)
    for outcomes in (v1, v2):
        assert {(s[3], s[4], s[2]): p for s, p in outcomes} == expected
