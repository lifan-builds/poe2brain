# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Regression tests for Patch 0.5.5 crafting, economy, trade, and mechanics audit fixes."""

from __future__ import annotations

import random
import sqlite3
from dataclasses import dataclass
from typing import Any

import pytest

from poe2brain.config import get_gamedata_db_path
from poe2brain.crafting.planner import CraftingMdpSolver, PriceBook
from poe2brain.crafting.pool import (
    AffixSide,
    CraftingMod,
    CraftingState,
    ItemRarity,
    ModEntry,
    ModPoolEngine,
    catalyst_weight_multiplier,
    exact_three_choice_unveil_prob,
    exact_three_choice_unveil_with_guaranteed_exclusive_prob,
    normalize_catalyst_tag,
)
from poe2brain.crafting.profit_specs import default_curated_recipes
from poe2brain.filters.sections import HIGHLIGHT_055_CANDIDATES, OFFLINE_BASELINE_EXALTED
from poe2brain.knowledge.service import KnowledgeService
from poe2brain.knowledge.tablet.blueprints import _GOAL_BLUEPRINTS
from poe2brain.models.builds import BuildStats
from poe2brain.models.common import SaleType
from poe2brain.models.trade import TradeListing
from poe2brain.trade.advisor import TradeAdvisor
from poe2brain.trade.economy_bosses import ENDGAME_BOSS_SPECS
from poe2brain.trade.economy_sources import _build_league_snapshot
from poe2brain.trade.farming import recommend_farming_strategies
from poe2brain.trade.item_parser import parse_clipboard_item
from poe2brain.trade.price_plan import PSEUDO_TOTAL_ELE_RES_TRADE_ID, build_price_check_plan
from poe2brain.trade.trade2_client import summarize_price_check


@pytest.fixture(scope="module")
def pool_engine() -> ModPoolEngine:
    return ModPoolEngine()


@pytest.fixture(scope="module")
def knowledge_service() -> KnowledgeService:
    return KnowledgeService()


def _synthetic_mod(mod_id: str, weight: int = 1000, pool: str = "normal") -> ModEntry:
    return ModEntry(
        mod_id=mod_id,
        mod_type=mod_id,
        family_id=mod_id,
        families=(mod_id,),
        base_group_slug="Rings",
        source_pool=pool,
        affix_side=AffixSide.PREFIX,
        affix_name="",
        internal_rank_asc=1,
        display_tier=1,
        required_level=1,
        weight=weight,
        weight_confidence="verified_community",
        boss_tag=None,
        currency_name=None,
        is_alloy=False,
        removes_mod=False,
        adds_tags=(),
        spawn_weights=(),
        mod_tags=(),
        stat_text=mod_id,
    )


def test_greater_transmute_and_augment_floor_is_44(pool_engine: ModPoolEngine) -> None:
    gt = pool_engine.resolve_lever("Greater Orb of Transmutation")
    ga = pool_engine.resolve_lever("Greater Orb of Augmentation")
    assert gt.min_mod_level_floor == 44
    assert ga.min_mod_level_floor == 44

    # Profit spec note reflects 44/70 floors and PoE2 family-exemption behavior (NOT 0.0%)
    recipes = default_curated_recipes()
    focus_recipes = [r for r in recipes if "44/70" in r.notes]
    assert focus_recipes
    assert all("55/70" not in r.notes for r in recipes)
    assert all("0.0% hit probability" not in r.notes for r in focus_recipes)

    # Confirm family-exemption: Greater/Perfect Transmutation boost +2 All Spell Skills on Focus
    focus = pool_engine.resolve_base("Twig Focus")
    st_norm = CraftingState(base=focus, ilvl=82, rarity=ItemRarity.NORMAL)
    p_basic = pool_engine.evaluate_action(
        st_norm, {"GlobalSpellGemsLevel2"}, "Orb of Transmutation"
    ).hit_probability
    p_greater = pool_engine.evaluate_action(
        st_norm, {"GlobalSpellGemsLevel2"}, "Greater Orb of Transmutation"
    ).hit_probability
    assert p_greater > p_basic > 0.0


def test_perfect_essence_full_side_constrained_removal(pool_engine: ModPoolEngine) -> None:
    wand = pool_engine.resolve_base("Attuned Wand")
    perf_sorc = pool_engine.resolve_lever("Perfect Essence of Sorcery")
    forced = pool_engine._lookup_forced_mod_entry(wand, perf_sorc)
    assert forced is not None
    forced_side = forced.affix_side
    other_side = AffixSide.PREFIX if forced_side == AffixSide.SUFFIX else AffixSide.SUFFIX

    # Pick 3 distinct mods on the SAME side as forced (filling all 3 slots) + 1 protected other-side
    same_side_mods = [
        m for m in pool_engine.get_mod_tiers("Wands", "normal") if m.affix_side == forced_side
    ]
    picked_same: list[ModEntry] = []
    seen_fams = set(forced.families)
    for m in same_side_mods:
        if not (set(m.families) & seen_fams):
            picked_same.append(m)
            seen_fams.update(m.families)
            if len(picked_same) == 3:
                break
    assert len(picked_same) == 3

    other_mod = next(
        m for m in pool_engine.get_mod_tiers("Wands", "normal") if m.affix_side == other_side
    )
    st = CraftingState(
        base=wand,
        ilvl=82,
        rarity=ItemRarity.RARE,
        mods=[
            CraftingMod.from_entry(picked_same[0]),
            CraftingMod.from_entry(picked_same[1]),
            CraftingMod.from_entry(picked_same[2]),
            CraftingMod.from_entry(other_mod),  # protected opposite side
        ],
    )
    protected = {other_mod.mod_id}

    # With target side 3/3 full, un-omened Perfect Essence MUST remove only from the full side
    res = pool_engine.evaluate_action(
        st,
        {forced.mod_id},
        "Perfect Essence of Sorcery",
        protected_mod_ids=protected,
    )
    assert res.eligible_pool_weight == 3
    assert res.collateral_remove_probability == pytest.approx(0.0)
    assert res.hit_probability == pytest.approx(1.0)

    # Opposite-side Crystallisation omen cannot free a slot on the full side
    opp_omen = (
        "Omen of Sinistral Crystallisation"
        if forced_side == AffixSide.SUFFIX
        else "Omen of Dextral Crystallisation"
    )
    bad = pool_engine.evaluate_action(
        st,
        {forced.mod_id},
        "Perfect Essence of Sorcery",
        omens=[opp_omen],
        protected_mod_ids=protected,
    )
    assert bad.hit_probability == 0.0

    # sample_transition must preserve the protected opposite-side mod across repeated rolls
    rng = random.Random(42)
    for _ in range(20):
        nxt = pool_engine.sample_transition(
            st, "Perfect Essence of Sorcery", None, {forced.mod_id}, rng
        )
        mod_ids = {m.mod_id for m in nxt.mods}
        assert other_mod.mod_id in mod_ids
        assert forced.mod_id in mod_ids
        full_count = nxt.suffix_count if forced_side == AffixSide.SUFFIX else nxt.prefix_count
        assert full_count == 3


def test_catalysing_exaltation_multiplier_defence_tag_and_clear(
    pool_engine: ModPoolEngine,
) -> None:
    assert normalize_catalyst_tag("Defence Modifiers") == "defences"
    assert normalize_catalyst_tag("Defense Modifiers") == "defences"
    assert normalize_catalyst_tag("Life Modifiers") == "life"

    assert catalyst_weight_multiplier(0) == pytest.approx(1.0)
    assert catalyst_weight_multiplier(20) == pytest.approx(5.0)
    assert catalyst_weight_multiplier(40) == pytest.approx(7.4)

    ring = pool_engine.resolve_base("Breach Ring")
    st_def = CraftingState(
        base=ring,
        ilvl=82,
        rarity=ItemRarity.RARE,
        mods=[],
        quality=20,
        catalyst_tag="defence",  # singular form from clipboard must normalize to "defences"
    )
    plain_pool = dict(pool_engine.eligible_pool(st_def, use_catalyst=False))
    cat_pool = dict(pool_engine.eligible_pool(st_def, use_catalyst=True))
    def_mods = [m for m in plain_pool if "defences" in m.mod_tags]
    assert def_mods, "Expected Rings pool to contain 'defences' tagged modifiers"
    sample_mod = def_mods[0]
    assert cat_pool[sample_mod] == int(round(plain_pool[sample_mod] * 5.0))

    # sample_transition must clear both quality AND catalyst_tag after Catalysing Exaltation
    rng = random.Random(7)
    nxt = pool_engine.sample_transition(
        st_def, "Exalted Orb", ["Omen of Catalysing Exaltation"], set(), rng
    )
    assert nxt.quality == 0
    assert nxt.catalyst_tag is None

    # Omen of Catalysing Exaltation must NOT be emitted or boosted on Jewels
    jewel = pool_engine.resolve_base("Emerald")
    st_jewel = CraftingState(
        base=jewel, ilvl=82, rarity=ItemRarity.RARE, mods=[], quality=20, catalyst_tag="attack"
    )
    jewel_actions = pool_engine.enumerate_legal_actions(st_jewel)
    assert not any("Omen of Catalysing Exaltation" in a.omens for a in jewel_actions)

    # MDP action cost includes catalyst re-stacking cost (prevents infinite free catalyst reuse)
    def_target = pool_engine.resolve_target("Rings", sample_mod.mod_id, ilvl=82)
    pb = PriceBook(
        prices_by_key={"exalted_orb": 1.0, "omen_of_catalysing_exaltation": 16.0},
        category_floors_ex={},
        divine_rate_ex=450.0,
    )
    solver = CraftingMdpSolver(
        pool_engine,
        ring,
        82,
        [def_target],
        pb,
        10.0,
        can_restart=False,
        use_fallback_prices=True,
        init_state=st_def,
    )
    cat_acts = [a for a in solver.actions if a.has_catalysing and a.lever.name == "Exalted Orb"]
    assert cat_acts
    # 1 Ex + 16 Ex omen = 17 Ex; restocking 20% Carapace Catalyst adds strictly > 0 cost
    assert all(a.cost_ex > 17.0 for a in cat_acts)


def test_unomened_desecration_guaranteed_exclusive_at_ilvl_65_plus(
    pool_engine: ModPoolEngine,
) -> None:
    e_hit = _synthetic_mod("excl_hit", 1000, "desecrated")
    e_miss = _synthetic_mod("excl_miss", 1000, "desecrated")
    n_miss1 = _synthetic_mod("norm_miss1", 1000, "normal")
    n_miss2 = _synthetic_mod("norm_miss2", 1000, "normal")

    excl = [(e_hit, 1000), (e_miss, 1000)]
    comb = [(e_hit, 1000), (e_miss, 1000), (n_miss1, 1000), (n_miss2, 1000)]

    # Exclusive target: P(hit) = 1 - (1/2)*(2/3)*(1/2) = 5/6 (vs flat 3/4)
    p_excl = exact_three_choice_unveil_with_guaranteed_exclusive_prob(excl, comb, {"excl_hit"})
    assert p_excl == pytest.approx(5.0 / 6.0)
    assert p_excl > exact_three_choice_unveil_prob(comb, {"excl_hit"})

    # Normal target: slot 1 MUST miss (picks from excl), draws 2-3 from 3 remaining -> P(hit) = 2/3
    excl_no_hit = [(e_hit, 1000), (e_miss, 1000)]
    p_norm = exact_three_choice_unveil_with_guaranteed_exclusive_prob(
        excl_no_hit, comb, {"norm_miss1"}
    )
    assert p_norm == pytest.approx(2.0 / 3.0)
    assert p_norm < exact_three_choice_unveil_prob(comb, {"norm_miss1"})

    # Live engine on ilvl 82 Emerald Jewel uses guaranteed-exclusive unveil
    jewel = pool_engine.resolve_base("Emerald")
    st_jewel = CraftingState(base=jewel, ilvl=82, rarity=ItemRarity.RARE, mods=[])
    norm_mod = next(m for m in pool_engine.get_mod_tiers("Emerald", "normal") if m.weight > 0)
    desec_mod = next(m for m in pool_engine.get_mod_tiers("Emerald", "desecrated") if m.weight > 0)
    elig_comb = pool_engine.eligible_pool(st_jewel, source_pool="desecrated_combined")
    flat_norm = exact_three_choice_unveil_prob(elig_comb, {norm_mod.mod_id})
    flat_desec = exact_three_choice_unveil_prob(elig_comb, {desec_mod.mod_id})

    ev_norm = pool_engine.evaluate_action(st_jewel, {norm_mod.mod_id}, "Preserved Cranium")
    ev_desec = pool_engine.evaluate_action(st_jewel, {desec_mod.mod_id}, "Preserved Cranium")
    assert ev_norm.hit_probability < flat_norm
    assert ev_desec.hit_probability > flat_desec


def test_unrevealed_desecrated_mod_fracture_and_whittling(pool_engine: ModPoolEngine) -> None:
    wand = pool_engine.resolve_base("Attuned Wand")
    normal_mods = [
        m for m in pool_engine.get_mod_tiers("Wands", "normal") if m.required_level >= 50
    ]
    picked: list[ModEntry] = []
    seen_fams: set[str] = set()
    for m in normal_mods:
        if not (set(m.families) & seen_fams):
            picked.append(m)
            seen_fams.update(m.families)
            if len(picked) == 3:
                break
    assert len(picked) == 3

    unrevealed = CraftingMod(
        mod_id="UnrevealedDesecrated1",
        mod_type="UnrevealedDesecrated",
        family_id="UnrevealedDesecrated",
        families=("UnrevealedDesecrated",),
        affix_side=AffixSide.SUFFIX,
        display_tier=1,
        required_level=82,  # even if stored as 82, whittling treats unrevealed as req_lvl=1
        stat_text="Desecrated Suffix",
        is_desecrated=True,
        is_unrevealed=True,
    )
    st = CraftingState(
        base=wand,
        ilvl=82,
        rarity=ItemRarity.RARE,
        mods=[
            CraftingMod.from_entry(picked[0]),
            CraftingMod.from_entry(picked[1]),
            CraftingMod.from_entry(picked[2]),
            unrevealed,
        ],
    )

    # 3 real + 1 unrevealed qualifies for Fracture with 1/3 odds per real mod
    fr = pool_engine.evaluate_action(st, {picked[0].mod_id}, "Fracturing Orb")
    assert fr.eligible_pool_weight == 3
    assert fr.hit_probability == pytest.approx(1.0 / 3.0)

    rng = random.Random(123)
    for _ in range(25):
        nxt = pool_engine.sample_transition(st, "Fracturing Orb", None, {picked[0].mod_id}, rng)
        fractured_mods = [m for m in nxt.mods if m.fractured]
        assert len(fractured_mods) == 1
        assert not fractured_mods[0].is_unrevealed

    # Whittling treats unrevealed desecrated mod as effective req_lvl=1 -> 0% collateral on 3 real
    protected = {picked[0].mod_id, picked[1].mod_id, picked[2].mod_id}
    wh = pool_engine.evaluate_action(
        st,
        set(),
        "Chaos Orb",
        omens=["Omen of Whittling"],
        protected_mod_ids=protected,
    )
    assert wh.collateral_remove_probability == pytest.approx(0.0)


def test_legal_multi_omen_stacks_in_kernel(pool_engine: ModPoolEngine) -> None:
    ring = pool_engine.resolve_base("Breach Ring")
    life_mod = next(
        m for m in pool_engine.get_mod_tiers("Rings", "normal") if m.affix_side == AffixSide.PREFIX
    )
    st = CraftingState(
        base=ring,
        ilvl=82,
        rarity=ItemRarity.RARE,
        mods=[CraftingMod.from_entry(life_mod)],
        quality=20,
        catalyst_tag="defences",
    )
    actions = pool_engine.enumerate_legal_actions(st)
    omen_sets = {(a.lever_name, frozenset(a.omens)) for a in actions}

    assert ("Chaos Orb", frozenset({"Omen of Whittling", "Omen of Sinistral Erasure"})) in omen_sets
    assert ("Chaos Orb", frozenset({"Omen of Whittling", "Omen of Dextral Erasure"})) in omen_sets
    assert (
        "Exalted Orb",
        frozenset({"Omen of Sinistral Exaltation", "Omen of Catalysing Exaltation"}),
    ) in omen_sets
    assert (
        "Exalted Orb",
        frozenset({"Omen of Dextral Exaltation", "Omen of Greater Exaltation"}),
    ) in omen_sets
    assert (
        "Preserved Collarbone",
        frozenset({"Omen of Sinistral Necromancy", "Omen of the Liege", "Omen of Abyssal Echoes"}),
    ) in omen_sets


def test_essence_breach_req_lvl_0_and_preserved_cranium_jewel_bone(
    pool_engine: ModPoolEngine,
) -> None:
    for slug in ("Rings", "Amulets"):
        eb = [
            m
            for m in pool_engine.get_mod_tiers(slug, "perfect_essence")
            if m.mod_id == "EssenceBreach"
        ]
        assert eb, f"Missing EssenceBreach on {slug}"
        assert all(m.required_level == 0 for m in eb)

    cranium = pool_engine.resolve_lever("Preserved Cranium")
    assert cranium.category == "bone"
    assert "Jewel" in cranium.target_classes
    assert cranium.min_mod_level_floor == 1


def test_chaos_denominated_league_base_currency_scaling() -> None:
    # Chaos-denominated league (e.g. 0.5 Runes of Aldur):
    # 1 Chaos = 90.91 Ex, 1 Div = 5 Chaos = 454.55 Ex
    scout_refs = [
        {"ApiId": "chaos", "RelativePrice": 1.0},
        {"ApiId": "exalted", "RelativePrice": 0.011},
        {"ApiId": "divine", "RelativePrice": 5.0},
    ]
    scout_items = [
        {
            "ApiId": "headhunter",
            "CategoryApiId": "belt",
            "Name": "Headhunter",
            "Text": "Headhunter",
            "Type": "Heavy Belt",
            "ItemId": 1001,
            "CurrentPrice": 200.0,  # 200 Chaos -> ~18,181.8 Ex (~40 Div)
        }
    ]
    snap_auto = _build_league_snapshot(
        league="Runes of Aldur",
        fetched_at=1000.0,
        scout_refs=scout_refs,
        scout_items=scout_items,
        ninja_payloads={},
    )
    assert snap_auto.rates.exalted == pytest.approx(1.0)
    assert snap_auto.rates.chaos_exalted == pytest.approx(1.0 / 0.011, rel=1e-4)
    assert snap_auto.rates.divine_exalted == pytest.approx(5.0 / 0.011, rel=1e-4)
    hh = snap_auto.entries_by_id["headhunter"]
    assert hh.scout_exalted == pytest.approx(200.0 / 0.011, rel=1e-4)

    # Explicit scout_base_currency="chaos" with ninja fallback when exalted is absent from refs
    snap_explicit = _build_league_snapshot(
        league="Runes of Aldur",
        fetched_at=1000.0,
        scout_refs=[{"ApiId": "chaos", "RelativePrice": 1.0}],
        scout_items=scout_items,
        ninja_payloads={
            "Currency": {"core": {"primary": "divine", "rates": {"exalted": 450.0, "chaos": 5.0}}}
        },
        scout_base_currency="chaos",
    )
    assert snap_explicit.rates.chaos_exalted == pytest.approx(90.0, rel=1e-4)
    assert snap_explicit.entries_by_id["headhunter"].scout_exalted == pytest.approx(
        18000.0, rel=1e-4
    )


def test_summarize_price_check_excludes_mirror_placeholders() -> None:
    listings = [
        TradeListing(
            listing_id="m1",
            base_type="Breach Ring",
            price_amount=1.0,
            price_currency="mirror",
            price_exalted=250_000.0,
            sale_type=SaleType.WHISPER,
            account_name="showcase_acct",
        ),
        *[
            TradeListing(
                listing_id=f"e{i}",
                base_type="Breach Ring",
                price_amount=amt,
                price_currency="exalted",
                price_exalted=amt,
                sale_type=SaleType.SECURABLE,
                fee=120,
                account_name=f"seller_{i}",
            )
            for i, amt in enumerate([100.0, 110.0, 120.0, 130.0])
        ],
    ]
    res = summarize_price_check(listings, league="Forbidden Rites")
    assert res.distribution.count_total == 4
    assert res.recommended_market_value_exalted == pytest.approx(115.0)
    assert any("Mirror-priced" in w for w in res.fixer_warnings)

    # Pure mirror listings are preserved with a warning
    only_mirror = summarize_price_check([listings[0]], league="Forbidden Rites")
    assert only_mirror.distribution.count_total == 1
    assert any("Mirror of Kalandra" in w for w in only_mirror.fixer_warnings)


def test_price_plan_aggregates_multiple_elemental_resistances_to_pseudo() -> None:
    dual_res_boots = """Item Class: Boots
Rarity: Rare
Storm Tread
Sekhema Sandals
--------
Item Level: 82
--------
35% increased Movement Speed (fractured)
+42% to Lightning Resistance
+35% to Cold Resistance
15% increased Light Radius
"""
    parsed = parse_clipboard_item(dual_res_boots)
    plan = build_price_check_plan(parsed, roll_tolerance=0.9)
    s0 = plan.steps[0]
    stat_ids = {
        flt["id"]: flt.get("value")
        for grp in s0.payload["query"]["stats"]
        for flt in grp.get("filters", [])
    }
    assert PSEUDO_TOTAL_ELE_RES_TRADE_ID in stat_ids
    # (42 + 35) * 0.9 = 69.3 -> min 69
    assert stat_ids[PSEUDO_TOTAL_ELE_RES_TRADE_ID] == {"min": 69}
    assert any("total Elemental Resistance" in f for f in s0.matched_filters)

    # Fractured elemental res stays separate AND contributes to pseudo total floor
    frac_res_ring = """Item Class: Rings
Rarity: Rare
Aegis Band
Gold Ring
--------
Item Level: 82
--------
+45% to Lightning Resistance (fractured)
+40% to Cold Resistance
+40% to Fire Resistance
"""
    parsed_ring = parse_clipboard_item(frac_res_ring)
    rplan = build_price_check_plan(parsed_ring, roll_tolerance=0.9)
    rs0 = rplan.steps[0]
    r_ids = {
        flt["id"]: flt.get("value")
        for grp in rs0.payload["query"]["stats"]
        for flt in grp.get("filters", [])
    }
    # Total ele res = 45 (fractured) + 40 + 40 = 125; floor = int(125 * 0.9) = 112 (NOT 72)
    assert r_ids[PSEUDO_TOTAL_ELE_RES_TRADE_ID] == {"min": 112}


def test_dump_triage_protects_clean_3t1_rare() -> None:
    clean_3t1_ring = """Item Class: Rings
Rarity: Rare
Miracle Band
Amethyst Ring
--------
Item Level: 82
--------
+13% to Chaos Resistance (implicit)
--------
+120 to maximum Life
+45% to Fire Resistance
+45% to Cold Resistance
"""
    advisor = TradeAdvisor()
    report = advisor.triage_clipboard_dump(clean_3t1_ring, live_trade=False)
    assert len(report.entries) == 1
    entry = report.entries[0]
    assert entry.bucket == "sell_instant"
    assert "Do NOT half-craft clean 3T1" in entry.recommended_next_step


def test_sqlite_055_live_gem_and_unique_flags() -> None:
    conn = sqlite3.connect(str(get_gamedata_db_path()))
    try:
        removed_gems = conn.execute(
            "SELECT name, is_live_poe2 FROM gems "
            "WHERE name IN ("
            "'Bloodlust', 'Commandment', 'Infernal Legion III', 'Lasting Ground', "
            "'Murderous Intent', 'Overextend', 'Shock Conduction II', 'Undermine'"
            ")"
        ).fetchall()
        assert len({name for name, _ in removed_gems}) == 8
        assert all(live == 0 for _, live in removed_gems)

        live_uniques = conn.execute(
            "SELECT name, is_live_poe2 FROM uniques "
            "WHERE name IN "
            "('Reverie', 'Eshtera''s Path', 'Safrin''s Resolve', 'Zaida''s Longevity')"
        ).fetchall()
        assert len(live_uniques) == 4
        assert all(live == 1 for _, live in live_uniques)
    finally:
        conn.close()


def test_055_mechanics_facts_and_endgame_updates(knowledge_service: KnowledgeService) -> None:
    # Verify key new & updated 0.5.5 facts are indexed and retrievable
    expected_queries = [
        ("minion ailment magnitude", "minion_ailment_inflictor_scope_rule"),
        ("bones of ullr spectre undead scope", "minion_tag_scope_three_tier_taxonomy"),
        ("infernal legion", "infernal_legion_0_5_rework_mechanics"),
        ("compounding ignite bleed moving", "bleed_moving_exemption_and_compounding_ignite"),
        ("frenzy power endurance charges", "charges_zero_inherent_passive_bonus"),
        ("penetration resistance floor", "penetration_zero_floor_and_damage_taken_as"),
        ("allies in your presence stack", "allies_in_presence_non_stacking_0_5"),
        ("runic ward kalguuran", "runic_ward_and_kalguuran_skills_0_5"),
        ("breach genesis tree hiveblood catalysts", "breach_genesis_tree_hiveblood_0_5"),
        ("simulacrum 7 waves expedition ritual", "endgame_0_5_expedition_delirium_ritual_reworks"),
        ("greater transmutation floor", "crafting_tiered_basic_orbs_floors"),
        ("vaal pact leech", "leech_one_second_and_40k_hit_cap"),
        ("sekhemas honour runic ward", "trial_of_sekhemas_honour_relics_0_5"),
    ]
    for query, slug in expected_queries:
        res = knowledge_service.explain_mechanic(query)
        slugs = [f.slug for f in res.facts]
        assert slug in slugs, f"Query {query!r} did not retrieve {slug!r} (got {slugs})"

    # Verify Penetration formula preserves negative post-curse res & exact Kalguuran skill names
    pen_fact = next(
        f
        for f in knowledge_service.explain_mechanic("penetration resistance floor").facts
        if f.slug == "penetration_zero_floor_and_damage_taken_as"
    )
    assert pen_fact.formula_expr and "if PostReduce > 0 else PostReduce" in pen_fact.formula_expr

    ward_fact = next(
        f
        for f in knowledge_service.explain_mechanic("runic ward kalguuran").facts
        if f.slug == "runic_ward_and_kalguuran_skills_0_5"
    )
    for skill_name in ("Triskelion Cascade", "Frostflame Nova", "Hollow Shell", "Repulsion"):
        assert skill_name in ward_fact.poe2_live_rule
    assert "at 1 Life" in ward_fact.poe2_live_rule

    # Verify quality fact still returns strictly quality_multiplicative_more + includes truncation
    q_res = knowledge_service.explain_mechanic("quality")
    assert [f.slug for f in q_res.facts] == ["quality_multiplicative_more"]
    assert "floor()" in q_res.facts[0].poe2_live_rule

    # Verify deprecated Calamity Fragments removed from filter sections
    for name in (
        "Primary Calamity Fragment",
        "Secondary Calamity Fragment",
        "Tertiary Calamity Fragment",
    ):
        assert name not in OFFLINE_BASELINE_EXALTED
        assert name not in HIGHLIGHT_055_CANDIDATES

    # Verify deprecated Exotic Coinage / Rog / Tujen copy removed from boss/tablet/farming guides
    olroth = next(b for b in ENDGAME_BOSS_SPECS if b["id"] == "olroth_expedition")
    assert "Exotic Coinage" not in olroth["tip"]
    for bp in _GOAL_BLUEPRINTS.values():
        joined = " ".join(bp.synergy_notes) + " " + " ".join(s.role for s in bp.slots)
        assert "Tujen" not in joined
        assert "Rog " not in joined

    # Verify farming.py includes runic_ward in Sekhema honour pool & updated Breach/Expedition steps
    @dataclass
    class _FakeRates:
        divine_exalted: float = 400.0

    class _StubEcon:
        def get_reference_rates(self, league: str, force_refresh: bool = False) -> _FakeRates:
            return _FakeRates()

        def get_category_market_summary(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            return {
                "categories": [],
                "priced_count": 0,
                "liquid_count": 0,
                "total_volume_divine": 0.0,
                "volume_weighted_change_7d_pct": None,
                "median_liquid_divine": 0.0,
                "p90_liquid_divine": 0.0,
                "top_liquid_items": [],
                "entry_tickets": [],
            }

    stats = BuildStats(life=1500.0, energy_shield=1500.0)
    stats.__dict__["runic_ward"] = 1000.0  # simulate Runic Ward stat when present
    rep = recommend_farming_strategies(_StubEcon(), build_stats=stats)  # type: ignore[arg-type]
    assert rep["build_profile"]["honour_pool_est"] == pytest.approx(4000.0)
    exp_loop = next(s for s in rep["strategies"] if s["id"] == "expedition_olroth")
    assert all("Cash out Tujen" not in step for step in exp_loop["execution_steps"])
    assert any("Ruins of Kingsmarch" in step for step in exp_loop["execution_steps"])
    breach_loop = next(s for s in rep["strategies"] if s["id"] == "breach_speed")
    assert any("Genesis Tree" in step for step in breach_loop["execution_steps"])
