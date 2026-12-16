# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Offline 1.0.0 HF9 crafting regressions. Prices are scenarios in Ex, never market quotes."""

import asyncio
import json
import random
from dataclasses import replace

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.crafting import _linalg, mechanics
from poe2brain.crafting.hypergraph import plan_craft_v2
from poe2brain.crafting.mdp_solver import ForgeLocks, PendingTransfer, PriceBook
from poe2brain.crafting.planner import CraftingPlanner
from poe2brain.crafting.pool import CraftingMod, CraftingState, ModPoolEngine
from poe2brain.crafting.practice import execute_practice
from poe2brain.mcp.core_tools import poe2_module
from poe2brain.models.items import ItemRarity

PRICES = {
    "Sanguine Iron": 1,
    "Auric Gold": 1,
    "Incurable Hide": 1,
    "Orb of Annulment": 1,
    "Omen of Dextral Annulment": 1,
    "Omen of Sinistral Annulment": 1,
    "Fracturing Orb": 5,
    "Chaos Orb": 3,
}
CASES = [
    ("Gemini Bow", ["T1 increased Physical Damage", "T1 Adds Physical Damage"]),
    ("Gold Amulet", ["+3 to Level of all Spell Skills", "T1 increased Cast Speed"]),
    ("Vile Robe", ["T1 increased Energy Shield", "T1 to maximum Energy Shield"]),
    ("Gold Ring", ["T1 Fire Resistance", "T1 Cold Resistance", "T1 Lightning Resistance"]),
]


@pytest.fixture(scope="module")
def engine():
    with ModPoolEngine() as e:
        yield e


def prepared(engine, base, targets):
    b = engine.resolve_base(base)
    target = engine.resolve_target(b.poe2db_slug, targets[0], 82)
    state = CraftingState(
        b, 82, ItemRarity.RARE, [CraftingMod.from_entry(target.matching_entries[0])]
    )
    while len(state.mods) < 4:
        other = next(
            m
            for m, _ in engine.eligible_pool(state)
            if m.affix_side != target.affix_side and m.display_tier > 3
        )
        state.mods.append(CraftingMod.from_entry(other))
    return state


def test_all_mark_names_round_trip(engine):
    marks = engine.list_levers("forgemark") + engine.list_levers("bloodmark")
    assert len(marks) == 17
    for entry in marks:
        assert engine.resolve_lever(entry.name) == entry
        for locale in ("zh-CN", "zh-TW"):
            names = engine._conn.execute(
                "SELECT DISTINCT zh_name FROM entity_names WHERE en_name=? AND locale=?",
                (entry.name, locale),
            ).fetchall()
            assert names and all(engine.resolve_lever(row[0]) == entry for row in names)
    for name in ("破溃石", "破溃宝珠", "破裂石"):
        assert engine.resolve_lever(name).name == "Fracturing Orb"
    with pytest.raises(ValueError):
        engine.resolve_lever("不存在的印记")


@pytest.mark.parametrize("seed", range(8))
def test_video_two_cleanup_branches(engine, seed):
    st = prepared(engine, *CASES[0])
    rng = random.Random(seed)
    for index in range(1, 4):
        st = engine.kernel.mark(st, engine.resolve_lever("血色之铁"), index)
    assert (st.prefix_count, st.suffix_count) == (1, 3)
    ev = engine.evaluate_action(st, {st.mods[0].mod_id}, "Fracturing Orb")
    assert ev.hit_probability == 0.25
    st = engine.sample_transition(st, "破溃石", [], set(), rng)
    assert sum(m.fractured for m in st.mods) == 1
    direct = st.mods[0].fractured
    for _ in range(3 if direct else 2):
        st = engine.sample_transition(st, "annul", [] if direct else ["右旋廢止之兆"], set(), rng)
    if not direct:
        assert st.mods[-1].pending_mark and st.mods[-1].fractured
        with pytest.raises(ValueError, match="exploit_mode"):
            engine.kernel.reforge(st, rng)
        st = engine.kernel.reforge(st, rng, exploit_mode=True)
    assert st.mods[0].fractured and st.mods[0].display_tier == 1
    assert all(m.fractured and not m.pending_mark for m in st.mods)
    assert len(st.mods) == (1 if direct else 2)
    with pytest.raises(ValueError, match="Fractured"):
        engine.kernel.mark(st, engine.resolve_lever("Sanguine Iron"), 0)


def test_bench_family_exclusion_and_risky_transfer(engine):
    st = prepared(engine, *CASES[2])
    vial = engine.resolve_lever("艾德拉血瓶")
    with pytest.raises(ValueError, match="suffix"):
        engine.kernel.mark(st, vial, 0)
    st = engine.kernel.mark(st, vial, 1)
    with pytest.raises(ValueError, match="Maximum 1"):
        engine.kernel.mark(st, vial, 2)
    st = engine.kernel.mark(st, engine.resolve_lever("无愈之皮"), 2)
    locked = st.clone()
    locked.mods[2] = replace(locked.mods[2], fractured=True)
    with pytest.raises(ValueError, match="exactly one"):
        engine.kernel.reforge(locked, random.Random(0), exploit_mode=True)
    st = engine.kernel.mark(st, engine.resolve_lever("不死皮革"), 3)
    for seed in range(20):
        revealed = engine.kernel.reforge(st, random.Random(seed))
        assert sum(m.fractured for m in revealed.mods) == 3
        assert "unknown" in revealed.mods[1].stat_text
        families = [f for m in revealed.mods for f in m.families]
        assert len(families) == len(set(families))
        assert (
            engine.sample_transition(revealed, "fracture", [], set(), random.Random(1)) == revealed
        )


@pytest.mark.parametrize("base,targets", CASES)
def test_real_goals_rank_transfer_only_when_profitable(engine, base, targets):
    p = CraftingPlanner(engine)
    state = prepared(engine, base, targets)
    before = p.plan_craft(base, 82, targets, PRICES, starting_state=state, n_sims=32)
    after = p.plan_craft(
        base, 82, targets, PRICES, starting_state=state, n_sims=32, exploit_mode=True
    )
    assert not any(s.exploit_mode for s in before.policy_steps)
    assert after.expected_cost_exalted < before.expected_cost_exalted
    setup = after.policy_steps[0]
    assert setup.exploit_mode and "未修复前可用" in setup.recommended_action
    assert setup.step_cost_exalted == 8
    assert [row["probability"] for row in setup.transfer_branches] == [0.25, 0.75]
    assert setup.transition_probability == 0.25
    direct, miss = setup.transfer_branches
    assert (direct["cleanup_cost_exalted"], direct["final_locks"]) == (3, 1)
    assert (miss["cleanup_cost_exalted"], miss["final_locks"]) in ((4, 2), (2, 3), (0, 4))
    assert after.fracture_transfer["target_lock_probability_if_unpatched"] == 1
    assert before.fracture_transfer is None


def test_transfer_cost_edges_and_hotfix_switch(engine, monkeypatch):
    base, targets = CASES[0]
    state = prepared(engine, base, targets)
    p = CraftingPlanner(engine)
    specs = [engine.resolve_target(state.base.poe2db_slug, t, 82) for t in targets]
    sol = p.solve_mdp(
        base, 82, specs, PriceBook.build(PRICES), starting_state=state, exploit_mode=True
    )
    edge = next(
        tr
        for tr in sol.transitions[sol.init_state_id]
        if sol.actions[tr.action_idx].transfer_branches
    )
    for nid, prob in edge.outcomes:
        pending = sol.states[nid][6]
        assert isinstance(pending, PendingTransfer)
        assert prob == (0.25 if pending.direct else 0.75)
        (cleanup,) = sol.transitions[nid]
        assert cleanup.cost_ex == (3 if pending.direct else 4)
        ((finished, mass),) = cleanup.outcomes
        st = sol.states[finished]
        assert st[7] == 1 and mass == 1 and st[3:5] == (1, int(not pending.direct))
        if not pending.direct:
            assert st[6] == ForgeLocks(0, 1)
            assert not sol.solver._remove_one_dist(st, side_con=None)[0]
    expensive = p.plan_craft(
        base,
        82,
        targets,
        {**PRICES, "Sanguine Iron": 1e6},
        starting_state=state,
        n_sims=16,
        exploit_mode=True,
    )
    assert not any(s.exploit_mode for s in expensive.policy_steps)
    monkeypatch.setattr(mechanics, "FRACTURE_TRANSFER_AVAILABLE", False)
    patched = p.plan_craft(
        base, 82, targets, PRICES, starting_state=state, n_sims=16, exploit_mode=True
    )
    assert not any(s.exploit_mode for s in patched.policy_steps)
    assert patched.fracture_transfer is None


def test_v2_native_and_python_price_click_and_mc_parity(engine, monkeypatch):
    base, targets = CASES[0]
    st = prepared(engine, base, targets)

    def plan():
        return plan_craft_v2(
            engine,
            base=base,
            want_mods=targets,
            starting_state=st,
            currency_prices_ex=PRICES,
            n_sims=128,
            seed=42,
            exploit_mode=True,
        )

    native = plan()
    assert native.policy_steps[0].exploit_mode
    monkeypatch.setattr(_linalg, "_NATIVE_LIB", None)
    monkeypatch.setattr(_linalg, "_NATIVE_CHECKED", True)
    fallback = plan()
    assert fallback.profiles == native.profiles
    assert fallback.expected_clicks >= 7


def test_cli_practice_and_lazy_craft_module(engine, monkeypatch, tmp_path):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    execute_practice(
        engine,
        session="hf9",
        base="Gold Ring",
        ilvl=82,
        seed=15,
        mods=["+100 to maximum Life", "+34% to Cold Resistance"],
    )
    result = CliRunner().invoke(
        app, ["craft", "practice", "apply", "hf9", "纯黄之金", "--mod-index", "2", "--json"]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["mods"][1]["pending_mark"] == "auric_gold"
    desc = json.loads(asyncio.run(poe2_module(action="describe", module="craft")))
    assert len(desc["tools"]) == 7
    tool = next(t for t in desc["tools"] if t["name"] == "poe2_craft_plan")
    assert "exploit_mode" in tool["inputSchema"]["properties"]
    with pytest.raises(ValueError, match="Whittling"):
        execute_practice(engine, session="hf9", apply="chaos", omens=["Omen of Whittling"])
    out = execute_practice(engine, session="hf9", apply="reforge")
    assert out["mods"][1]["fractured"]
    assert execute_practice(engine, session="hf9", undo=True)["mods"][1]["pending_mark"]


def test_upgrading_and_flux(engine):
    mods = [
        m
        for m in engine.get_mod_tiers("Helmets_int", "normal")
        if "to Level of all Minion Skills" in m.stat_text
    ]
    low = min(mods, key=lambda m: m.required_level)
    st = CraftingState(
        engine.resolve_base("Helmets_int"), 7, ItemRarity.RARE, [CraftingMod.from_entry(low)]
    )
    staged = engine.kernel.mark(st, engine.resolve_lever("Crimson Leather"), 0)
    [result] = engine.kernel.reforge(staged, random.Random(2)).mods
    assert result.fractured and result.required_level == 41
    goal = ["+2 to Level of all Minion Skills"]
    kwargs = dict(base=st.base.name, ilvl=7, starting_state=st, n_sims=8, use_fallback_prices=False)
    planner = CraftingPlanner(engine)
    with pytest.raises(ValueError, match="Upgrading Forgemark"):
        planner.plan_craft(target_mods=goal, currency_prices_ex={}, **kwargs)
    for plan in (
        planner.plan_craft(target_mods=goal, currency_prices_ex={"Crimson Leather": 2}, **kwargs),
        plan_craft_v2(engine, want_mods=goal, currency_prices_ex={"Crimson Leather": 2}, **kwargs),
    ):
        assert plan.policy_steps[0].lever_ids == ["crimson_leather"]
        assert plan.expected_cost_exalted == 2
    ring = engine.resolve_base("Gold Ring")
    cold = engine.resolve_target("Rings", "T1 Cold Resistance", 82).matching_entries[0]
    state = CraftingState(ring, 82, ItemRarity.RARE, [CraftingMod.from_entry(cold)])
    new = engine.sample_transition(state, "Blazing Flux", [], set(), random.Random(1))
    assert new.mods[0].family_id == "FireResistance" and new.mods[0].display_tier == 1
    assert not new.mods[0].fractured


def test_forgemark_final_roll_locks_new_hit_or_restarts(engine):
    target = engine.resolve_target("Rings", "T1 Fire Resistance", 82)
    low = engine.resolve_target("Rings", "T6 Fire Resistance", 82).matching_entries[-1]
    st = CraftingState(
        engine.resolve_base("Gold Ring"), 82, ItemRarity.RARE, [CraftingMod.from_entry(low)]
    )
    ev = engine.evaluate_action(st, set(target.matching_mod_ids), "Eternal Gold")
    sol = CraftingPlanner(engine).solve_mdp(
        st.base,
        82,
        [target],
        PriceBook.build({"Eternal Gold": 0.01}),
        starting_state=st,
        can_restart=True,
    )
    (edge,) = [
        tr
        for tr in sol.transitions[sol.init_state_id]
        if sol.actions[tr.action_idx].lever.name == "Eternal Gold"
    ]
    outcomes = dict(edge.outcomes)
    assert 0 < outcomes.pop(0) == pytest.approx(ev.hit_probability)
    ((brick, miss),) = outcomes.items()
    assert miss == pytest.approx(1 - ev.hit_probability)
    assert not sol.transitions[brick]


@pytest.mark.parametrize(
    "ilvl,old,want,lever",
    [
        (82, "T4 Cold Resistance", "T4 Fire Resistance", "Blazing Flux"),
        (35, "T7 Cold Resistance", "T6 Cold Resistance", "Crimson Silver"),
    ],
)
def test_concrete_tier_finish_in_both_planners(engine, ilvl, old, want, lever):
    src = engine.resolve_target("Rings", old, ilvl).matching_entries[-1]
    st = CraftingState(
        engine.resolve_base("Gold Ring"), ilvl, ItemRarity.RARE, [CraftingMod.from_entry(src)]
    )
    kwargs = dict(
        base=st.base.name,
        ilvl=ilvl,
        currency_prices_ex={lever: 0.1, "Chaos Orb": 10},
        starting_state=st,
        n_sims=16,
    )
    for plan in (
        CraftingPlanner(engine).plan_craft(target_mods=[want], **kwargs),
        plan_craft_v2(engine, want_mods=[want], **kwargs),
    ):
        assert plan.expected_cost_exalted == 0.1
        [step] = plan.policy_steps
        assert step.recommended_action.startswith(lever)
        assert step.transition_probability == 1
        assert not step.exploit_mode


def test_mixed_slots_preview_and_missing_quotes(engine):
    from poe2brain.crafting.mdp_solver import transfer_preview

    base, targets = CASES[2]
    st = prepared(engine, base, targets)
    spec = engine.resolve_target(st.base.poe2db_slug, targets[0], 82)
    for i in (1, 2):
        other = next(m for m, _ in engine.eligible_pool(st) if m.affix_side == spec.affix_side)
        st.mods[i] = CraftingMod.from_entry(other)
    prices = PriceBook.build(
        {"Bloodvial of Eldra": 0.2, "Incurable Hide": 1, "Fracturing Orb": 5},
        use_fallback_prices=False,
    )
    mixed = transfer_preview(engine, st, [spec], prices, True)
    assert mixed["setup_cost_exalted"] == pytest.approx(7.2)
    assert mixed["marks"] == ["Incurable Hide", "Incurable Hide", "Bloodvial of Eldra"]
    assert not mixed["can_prune_safely"]
    gap = transfer_preview(engine, st, [spec], PriceBook.build({}, use_fallback_prices=False), True)
    assert gap["setup_cost_exalted"] is None and gap["marks"] is None
    st.mods.pop()
    assert transfer_preview(engine, st, [spec], prices, True) is None


@pytest.mark.parametrize("v2", [False, True])
def test_next_step_shows_compound_branch_costs(monkeypatch, v2):
    from poe2brain.crafting import next_step
    from poe2brain.mcp.crafting_tools import execute_craft_next

    monkeypatch.setattr(next_step, "_resolve_currency_prices", lambda *a, **kw: (PRICES, {}, []))
    args = dict(
        item_text="""Rarity: Rare
Night Cry
Gemini Bow
--------
Item Level: 82
--------
175% increased Physical Damage
+18 to Dexterity
20% increased Critical Hit Chance
6% increased Attack Speed
""",
        target=CASES[0][1],
        v2=v2,
        offline_prices=True,
        max_options=100,
    )
    normal = execute_craft_next(**args)
    assert not any(o["exploit_mode"] for o in normal["options"])
    opted = execute_craft_next(**args, exploit_mode=True)
    option = next(o for o in opted["options"] if o["exploit_mode"])
    assert option["action_cost_ex"] == 8
    assert option["hit_probability"] == 0.25
    assert len(option["transfer_branches"]) == 2
    assert option["expected_total_cost_ex"] >= option["expected_step_cost_ex"] > 8


def test_video_body_armour_two_prefixes_and_two_suffixes(engine):
    base = engine.resolve_base("Glorious Plate")
    goal = "+50% of Armour also applies to Elemental Damage"
    spec = engine.resolve_target(base.poe2db_slug, goal, 82)
    keeper = replace(CraftingMod.from_entry(spec.matching_entries[0]), stat_text=goal)
    state = CraftingState(base, 82, ItemRarity.RARE, [keeper])
    for side in ("prefix", "prefix", "suffix"):
        junk = next(
            m
            for m, _ in engine.eligible_pool(state)
            if m.affix_side.value == side and m.display_tier > 3
        )
        state.mods.append(CraftingMod.from_entry(junk))
    assert state.prefix_count == state.suffix_count == 2
    plan = CraftingPlanner(engine).plan_craft(
        base.name,
        82,
        [goal],
        {**PRICES, "Bloodvial of Eldra": 0.1},
        starting_state=state,
        n_sims=8,
        exploit_mode=True,
    )
    assert not plan.policy_steps
    preview = plan.fracture_transfer
    assert preview["marks"] == ["Incurable Hide", "Incurable Hide", "Bloodvial of Eldra"]
    assert not preview["can_prune_safely"]
    for i, lever in enumerate(preview["marks"], 1):
        state = engine.kernel.mark(state, engine.resolve_lever(lever), i)
    # 03:47 shows a Greater Forgemark hit. 05:20 shows four locks, including the +50%.
    state.mods[1] = replace(state.mods[1], fractured=True)
    result = engine.kernel.reforge(state, random.Random(2), exploit_mode=True)
    assert all(m.fractured and not m.pending_mark for m in result.mods)
    assert result.mods[0] == replace(keeper, fractured=True)
    assert result.prefix_count == result.suffix_count == 2


def test_magic_essence_and_dextral_preparation(engine):
    base, targets = CASES[0]
    bow = engine.resolve_base(base)
    mods = [
        CraftingMod.from_entry(engine.resolve_target(bow.poe2db_slug, q, 82).matching_entries[-1])
        for q in (targets[0], "T5 Dexterity")
    ]
    st = CraftingState(bow, 82, ItemRarity.MAGIC, mods)
    prices = {
        **PRICES,
        "Essence of Haste": 0.01,
        "Omen of Dextral Exaltation": 0.01,
        "Regal Orb": 100,
        "Greater Regal Orb": 100,
        "Perfect Regal Orb": 100,
    }
    kwargs = dict(
        base=base,
        ilvl=82,
        currency_prices_ex=prices,
        starting_state=st,
        n_sims=16,
        exploit_mode=True,
    )
    for plan in (
        CraftingPlanner(engine).plan_craft(target_mods=targets, **kwargs),
        plan_craft_v2(engine, want_mods=targets, **kwargs),
    ):
        prep, orb = plan.policy_steps[:2]
        assert prep.lever_ids == ["essence_of_haste", "exalted_orb", "omen_of_dextral_exaltation"]
        assert prep.step_cost_exalted == 1.02
        assert "1P/3S" in orb.when_state and orb.exploit_mode


def test_corrupted_item_cannot_enter_mark_policy(engine):
    from poe2brain.models.items import ParsedItem

    base, goals = CASES[0]
    item = ParsedItem(base_type=base, item_level=82, rarity="rare", corrupted=True)
    kwargs = dict(base=base, ilvl=82, starting_state=item, exploit_mode=True, n_sims=4)
    with pytest.raises(ValueError, match="modifiable"):
        CraftingPlanner(engine).plan_craft(target_mods=goals, **kwargs)
    with pytest.raises(ValueError, match="modifiable"):
        plan_craft_v2(engine, want_mods=goals, **kwargs)
