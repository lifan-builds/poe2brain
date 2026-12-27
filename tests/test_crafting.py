# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import pytest

from poe2brain.crafting import (
    CraftingMod,
    CraftingPlanner,
    CraftingState,
    ModPoolEngine,
    RemovedLeverError,
    exact_three_choice_unveil_prob,
)
from poe2brain.crafting.mechanics import OperatorKind, parse_currency_rule, parse_currency_text
from poe2brain.models.common import AffixSide
from poe2brain.models.items import ItemRarity, ModDomain, ParsedItem, ParsedMod


@pytest.fixture(scope="module")
def engine() -> ModPoolEngine:
    eng = ModPoolEngine()
    yield eng
    eng.close()


@pytest.fixture(scope="module")
def planner(engine: ModPoolEngine) -> CraftingPlanner:
    return CraftingPlanner(engine)


@pytest.mark.parametrize(
    ("name", "target", "allowed", "excluded"),
    [
        ("Potent Liquid Contempt", "Basic Jewel", "Ruby", "Time-Lost Ruby"),
        ("Ancient Potent Liquid Contempt", "Time-Lost Jewel", "Time-Lost Ruby", "Ruby"),
    ],
)
def test_synced_crafted_fractured_jewel_rules(
    engine: ModPoolEngine, name: str, target: str, allowed: str, excluded: str
) -> None:
    lever = engine.resolve_lever(name)
    rule = parse_currency_text(lever.category, lever.applies_to_rarities, lever.description)
    assert rule is not None and rule.kind == OperatorKind.PERFECT_ESSENCE_OR_ALLOY
    assert rule.from_rarities == (ItemRarity.RARE,) and rule.to_rarity == ItemRarity.RARE
    assert rule.removes == rule.adds == 1
    assert rule.guaranteed and rule.adds_fractured
    assert rule.item_classes == (target,)
    assert engine.lever_matches_base_class(engine.resolve_base(allowed), lever)
    if target == "Basic Jewel":
        assert rule.item_bases == ("Ruby", "Emerald", "Sapphire", "Diamond")
    for invalid in (excluded, "Timeless Jewel", "Prismatic Ring"):
        base = engine.resolve_base(invalid)
        assert not engine.lever_matches_base_class(base, lever)
        with pytest.raises(ValueError, match=target):
            engine.evaluate_action(
                CraftingState(base=base, ilvl=82, rarity=ItemRarity.RARE), set(), name
            )
    crafted = parse_currency_rule(engine.resolve_lever("Potent Liquid Melancholy"))
    assert crafted is not None and not crafted.adds_fractured
    breach = parse_currency_rule(engine.resolve_lever("Essence of the Breach"))
    assert breach is not None and breach.adds_fractured and not breach.item_classes


@pytest.mark.parametrize(
    ("names", "classes"),
    [
        (
            ("Crimson Iron", "Sanguine Iron", "Sovereign Iron", "Crimson Copper"),
            ("Weapon", "Quiver"),
        ),
        (("Scarlet Hide", "Incurable Hide", "Undying Hide", "Crimson Leather"), ("Armour", "Belt")),
        (("Vermilion Gold", "Auric Gold", "Eternal Gold", "Crimson Silver"), ("Amulet", "Ring")),
    ],
)
def test_synced_forgemark_tiers(
    engine: ModPoolEngine, names: tuple[str, ...], classes: tuple[str, ...]
) -> None:
    for name, floor, cap in zip(names, (1, 35, 50, 1), (64, None, None, 35), strict=True):
        lever = engine.resolve_lever(name)
        spec = engine.kernel.operator_for(lever)
        assert spec is not None
        rule = spec.rule
        assert rule == parse_currency_text(
            lever.category, lever.applies_to_rarities, lever.description
        )
        assert rule.kind == (
            OperatorKind.UPGRADING_FORGEMARK if cap == 35 else OperatorKind.FORGEMARK
        )
        assert rule.from_rarities == (ItemRarity.RARE,)
        assert rule.chooses_modifier and rule.removes == rule.adds == 1
        assert rule.side is None and rule.max_per_item is None
        assert rule.item_classes == classes
        assert spec.min_mod_level == floor and spec.max_item_level == cap
        if floor > 1:
            assert rule.min_mod_level == floor
        if cap == 35:
            assert rule.max_ilvl == 35


def test_synced_jewel_forgemark_and_upgrading_cap(engine: ModPoolEngine) -> None:
    rule = parse_currency_rule(engine.resolve_lever("Raw Bloodstone"))
    assert rule is not None and rule.kind == OperatorKind.FORGEMARK
    assert rule.chooses_modifier and rule.removes == rule.adds == 1
    assert rule.item_classes == ("Jewel",)
    assert rule.from_rarities == (ItemRarity.RARE,)
    assert rule.side is None and rule.max_per_item is None
    upgrade = engine.resolve_lever("Crimson Silver")
    state = CraftingState(
        base=engine.resolve_base("Prismatic Ring"), ilvl=35, rarity=ItemRarity.RARE
    )
    engine.kernel.validate_preconditions(state, upgrade)
    state.ilvl = 36
    with pytest.raises(ValueError, match="max item level 35"):
        engine.kernel.validate_preconditions(state, upgrade)


@pytest.mark.parametrize(
    ("name", "classes"),
    [
        ("Bloodvial of Komaki", ("Weapon",)),
        ("Bloodvial of Eldra", ("Armour",)),
        ("Bloodvial of Rithva", ("Amulet", "Ring")),
        ("Bloodvial of Sevira", ("Amulet", "Belt")),
    ],
)
def test_synced_bloodmark_replaces_one_chosen_suffix(
    engine: ModPoolEngine, name: str, classes: tuple[str, ...]
) -> None:
    lever = engine.resolve_lever(name)
    spec = engine.kernel.operator_for(lever)
    assert spec is not None and spec.kind == OperatorKind.BLOODMARK
    rule = spec.rule
    assert rule == parse_currency_rule(lever)
    assert rule.from_rarities == (ItemRarity.RARE,)
    assert rule.chooses_modifier and rule.removes == rule.adds == 1
    assert rule.side == AffixSide.SUFFIX
    assert rule.max_per_item == 1
    assert rule.item_classes == classes
    assert spec.min_mod_level == 65


def test_tier_ordering_and_community_weights_on_wands(engine: ModPoolEngine) -> None:
    # PoE2 1.0.0.2 replaced WeaponSpellDamage with WandMoreSpellDamage (MoreSpellDamageOnWeapon1..8)
    tiers = [
        m for m in engine.get_mod_tiers("Wands", "normal") if m.mod_type == "WandMoreSpellDamage"
    ]
    assert len(tiers) == 8
    tiers.sort(key=lambda m: m.display_tier)
    t1, t8 = tiers[0], tiers[-1]
    assert t1.display_tier == 1
    assert t1.internal_rank_asc == 8
    assert t1.required_level == 80
    assert t1.weight > 0
    assert t8.display_tier == 8
    assert t8.internal_rank_asc == 1
    assert t8.required_level == 1

    # Also verify descending-tier weight curve on IncreasedCastSpeed (7 tiers, T1=250 < T7=1000)
    cast_tiers = sorted(
        (m for m in engine.get_mod_tiers("Wands", "normal") if m.mod_type == "IncreasedCastSpeed"),
        key=lambda m: m.display_tier,
    )
    assert len(cast_tiers) == 7
    assert cast_tiers[-1].weight > cast_tiers[0].weight


def test_wand_lightning_spell_skills_dynamic_tag_blocking_and_withered_wand(
    engine: ModPoolEngine,
) -> None:
    attuned = engine.resolve_base("Attuned Wand")
    withered = engine.resolve_base("Withered Wand")

    lt_target = engine.resolve_target(
        "Wands", "GlobalLightningSpellGemsLevelWeaponPrefix4", ilvl=82
    )
    chaos_target = engine.resolve_target(
        "Wands", "GlobalChaosSpellGemsLevelWeaponPrefix4", ilvl=82
    )
    fire_suffix = engine.resolve_target("Wands", "IgniteChanceIncrease5", ilvl=82)
    cast_suffix = engine.resolve_target("Wands", "IncreasedCastSpeed7", ilvl=82)
    spell_prefix = engine.resolve_target("Wands", "MoreSpellDamageOnWeapon8", ilvl=82)

    # Withered Wand carries no_lightning_spell_mods -> +4 Lightning is 0.0, +4 Chaos > 0
    w_state = CraftingState(base=withered, ilvl=82, rarity=ItemRarity.RARE)
    res_lt_withered = engine.evaluate_action(
        w_state, set(lt_target.matching_mod_ids), "Exalted Orb"
    )
    res_ch_withered = engine.evaluate_action(
        w_state, set(chaos_target.matching_mod_ids), "Exalted Orb"
    )
    assert res_lt_withered.hit_probability == 0.0
    assert res_ch_withered.hit_probability > 0.0

    # Attuned Wand: before rolling +4 Lightning Spell Skills, Fire caster suffix is rollable
    a_state = CraftingState(base=attuned, ilvl=82, rarity=ItemRarity.RARE)
    fire_before = engine.evaluate_action(
        a_state, set(fire_suffix.matching_mod_ids), "Exalted Orb", ["Omen of Dextral Exaltation"]
    )
    cast_before = engine.evaluate_action(
        a_state, set(cast_suffix.matching_mod_ids), "Exalted Orb", ["Omen of Dextral Exaltation"]
    )
    spell_before = engine.evaluate_action(
        a_state, set(spell_prefix.matching_mod_ids), "Exalted Orb", ["Omen of Sinistral Exaltation"]
    )
    assert fire_before.hit_probability > 0.0

    # Rolling +4 Lightning Spell Skills injects adds_tags blocking Fire/Cold/Chaos/Phys caster mods
    lt_entry = lt_target.matching_entries[0]
    assert "no_fire_spell_mods" in lt_entry.adds_tags
    a_state.mods.append(CraftingMod.from_entry(lt_entry))

    fire_after = engine.evaluate_action(
        a_state, set(fire_suffix.matching_mod_ids), "Exalted Orb", ["Omen of Dextral Exaltation"]
    )
    cast_after = engine.evaluate_action(
        a_state, set(cast_suffix.matching_mod_ids), "Exalted Orb", ["Omen of Dextral Exaltation"]
    )
    spell_after = engine.evaluate_action(
        a_state, set(spell_prefix.matching_mod_ids), "Exalted Orb", ["Omen of Sinistral Exaltation"]
    )
    assert fire_after.hit_probability == 0.0
    # Pool shrinkage boosts neutral Cast Speed suffix and Spell Damage prefix probabilities!
    assert cast_after.hit_probability > cast_before.hit_probability
    assert spell_after.hit_probability > spell_before.hit_probability


def test_tiered_basic_orb_floors_and_gnawed_bone_ilvl_cap(engine: ModPoolEngine) -> None:
    attuned = engine.resolve_base("Attuned Wand")
    normal_st = CraftingState(base=attuned, ilvl=82, rarity=ItemRarity.NORMAL)

    t1_spell = engine.resolve_target("Wands", "MoreSpellDamageOnWeapon8", ilvl=82)
    low_mana = {
        m.mod_id for m in engine.get_mod_tiers("Wands", "normal") if m.mod_id == "IncreasedMana1"
    }

    p_basic = engine.evaluate_action(
        normal_st, set(t1_spell.matching_mod_ids), "Orb of Transmutation"
    ).hit_probability
    p_greater = engine.evaluate_action(
        normal_st, set(t1_spell.matching_mod_ids), "Greater Orb of Transmutation"
    ).hit_probability
    p_perfect = engine.evaluate_action(
        normal_st, set(t1_spell.matching_mod_ids), "Perfect Orb of Transmutation"
    ).hit_probability
    assert 0.0 < p_basic < p_greater < p_perfect

    # Perfect Transmutation (floor=70) culls ilvl-1 IncreasedMana1 completely
    assert (
        engine.evaluate_action(normal_st, low_mana, "Perfect Orb of Transmutation").hit_probability
        == 0.0
    )

    # Gnawed Jawbone enforces max_item_level=64
    rare_82 = CraftingState(base=attuned, ilvl=82, rarity=ItemRarity.RARE)
    with pytest.raises(ValueError, match="max item level 64"):
        engine.evaluate_action(rare_82, set(t1_spell.matching_mod_ids), "Gnawed Jawbone")


def test_whittling_lowest_ilvl_removal_and_ties(engine: ModPoolEngine) -> None:
    attuned = engine.resolve_base("Attuned Wand")
    t1_lt = engine.resolve_target(
        "Wands", "GlobalLightningSpellGemsLevelWeaponPrefix4", ilvl=82
    ).matching_entries[0]
    t1_sp = engine.resolve_target("Wands", "MoreSpellDamageOnWeapon8", ilvl=82).matching_entries[0]
    junk_int1 = next(
        m for m in engine.get_mod_tiers("Wands", "normal") if m.mod_id == "Intelligence1"
    )
    target_cast = engine.resolve_target("Wands", "IncreasedCastSpeed", ilvl=82)

    st = CraftingState(
        base=attuned,
        ilvl=82,
        rarity=ItemRarity.RARE,
        mods=[
            CraftingMod.from_entry(t1_lt),  # req_lvl 81
            CraftingMod.from_entry(t1_sp),  # req_lvl 80
            CraftingMod.from_entry(junk_int1),  # req_lvl 1
        ],
    )
    protected = {t1_lt.mod_id, t1_sp.mod_id}

    raw_chaos = engine.evaluate_action(
        st, set(target_cast.matching_mod_ids), "Chaos Orb", protected_mod_ids=protected
    )
    whittle_chaos = engine.evaluate_action(
        st,
        set(target_cast.matching_mod_ids),
        "Chaos Orb",
        ["Omen of Whittling"],
        protected_mod_ids=protected,
    )
    assert raw_chaos.collateral_remove_probability == pytest.approx(2.0 / 3.0)
    assert whittle_chaos.collateral_remove_probability == 0.0
    assert whittle_chaos.hit_probability > 0.0

    # Tie check: two ilvl-1 mods -> Whittling splits 50/50 across tied min_ilvl=1 mods
    mana1 = next(m for m in engine.get_mod_tiers("Wands", "normal") if m.mod_id == "IncreasedMana1")
    st.mods.append(CraftingMod.from_entry(mana1))
    whittle_tied = engine.evaluate_action(
        st,
        set(target_cast.matching_mod_ids),
        "Chaos Orb",
        ["Omen of Whittling"],
        protected_mod_ids={t1_lt.mod_id, t1_sp.mod_id, mana1.mod_id},
    )
    assert whittle_tied.collateral_remove_probability == pytest.approx(0.5)


def test_perfect_essence_crystallisation_and_abyss_mark_loop(engine: ModPoolEngine) -> None:
    attuned = engine.resolve_base("Attuned Wand")
    t1_sp = engine.resolve_target("Wands", "MoreSpellDamageOnWeapon8", ilvl=82).matching_entries[0]
    t1_mana = next(
        m for m in engine.get_mod_tiers("Wands", "normal") if m.mod_id == "IncreasedMana11"
    )
    junk_int1 = next(
        m for m in engine.get_mod_tiers("Wands", "normal") if m.mod_id == "Intelligence1"
    )

    st = CraftingState(
        base=attuned,
        ilvl=82,
        rarity=ItemRarity.RARE,
        mods=[
            CraftingMod.from_entry(t1_sp),  # Prefix (protected)
            CraftingMod.from_entry(t1_mana),  # Prefix (protected)
            CraftingMod.from_entry(junk_int1),  # Suffix (junk)
        ],
    )
    protected = {t1_sp.mod_id, t1_mana.mod_id}

    # Dextral Crystallisation restricts Perfect Essence removal strictly to the junk Suffix
    perf_sorc = engine.resolve_lever("Perfect Essence of Sorcery")
    forced_id = perf_sorc.forced_mods["Wands"]

    without_omen = engine.evaluate_action(
        st, {forced_id}, "Perfect Essence of Sorcery", protected_mod_ids=protected
    )
    with_dextral = engine.evaluate_action(
        st,
        {forced_id},
        "Perfect Essence of Sorcery",
        ["Omen of Dextral Crystallisation"],
        protected_mod_ids=protected,
    )
    assert without_omen.collateral_remove_probability == pytest.approx(2.0 / 3.0)
    assert with_dextral.collateral_remove_probability == 0.0
    assert with_dextral.hit_probability == 1.0

    # Essence of the Abyss + Dextral Crystallisation places Mark of the Abyssal Lord safely
    mark_eval = engine.evaluate_action(
        st,
        {"MarkOfTheAbyssalLord"},
        "Essence of the Abyss",
        ["Omen of Dextral Crystallisation"],
        protected_mod_ids=protected,
    )
    assert mark_eval.hit_probability == 1.0
    assert mark_eval.collateral_remove_probability == 0.0


def test_desecration_three_choice_unveil_echoes_and_omen_of_light(engine: ModPoolEngine) -> None:
    attuned = engine.resolve_base("Attuned Wand")
    st = CraftingState(base=attuned, ilvl=82, rarity=ItemRarity.RARE)
    amanamu_mods = [
        m for m, _ in engine.eligible_pool(st, source_pool="desecrated", boss_tag="amanamu")
    ]
    assert len(amanamu_mods) >= 3
    target_id = {amanamu_mods[0].mod_id}

    # Verify exact_three_choice_unveil_prob on uniform N-item pool equals 3/N
    n_pool = len(amanamu_mods)
    uniform_pool = [(m, 1000) for m in amanamu_mods]
    p3 = exact_three_choice_unveil_prob(uniform_pool, target_id)
    assert p3 == pytest.approx(min(1.0, 3.0 / n_pool), rel=1e-6)

    res_liege = engine.evaluate_action(st, target_id, "Ancient Jawbone", ["Omen of the Liege"])
    res_liege_echoes = engine.evaluate_action(
        st, target_id, "Ancient Jawbone", ["Omen of the Liege", "Omen of Abyssal Echoes"]
    )
    assert res_liege.hit_probability == pytest.approx(p3, rel=1e-6)
    assert res_liege_echoes.hit_probability == pytest.approx(1.0 - (1.0 - p3) ** 2, rel=1e-6)

    # Second bone is blocked until Annul + Omen of Light removes the Desecrated mod (100%)
    t1_sp = engine.resolve_target("Wands", "MoreSpellDamageOnWeapon8", ilvl=82).matching_entries[0]
    st.mods.append(CraftingMod.from_entry(t1_sp))
    st.mods.append(CraftingMod.from_entry(amanamu_mods[1], is_desecrated=True))
    blocked_bone = engine.evaluate_action(st, target_id, "Ancient Jawbone")
    assert blocked_bone.hit_probability == 0.0

    light_annul = engine.evaluate_action(
        st,
        set(),
        "Orb of Annulment",
        ["Omen of Light"],
        protected_mod_ids={t1_sp.mod_id},
    )
    assert light_annul.hit_probability == 1.0
    assert light_annul.collateral_remove_probability == 0.0


def test_fracturing_orb_and_removed_levers_guard(
    engine: ModPoolEngine, planner: CraftingPlanner
) -> None:
    attuned = engine.resolve_base("Attuned Wand")
    mods_4 = [
        CraftingMod.from_entry(
            engine.resolve_target("Wands", "MoreSpellDamageOnWeapon8", ilvl=82).matching_entries[0]
        ),
        CraftingMod.from_entry(
            next(
                m for m in engine.get_mod_tiers("Wands", "normal") if m.mod_id == "IncreasedMana11"
            )
        ),
        CraftingMod.from_entry(
            next(m for m in engine.get_mod_tiers("Wands", "normal") if m.mod_id == "Intelligence8")
        ),
        CraftingMod.from_entry(
            next(
                m
                for m in engine.get_mod_tiers("Wands", "normal")
                if m.mod_id == "IncreasedCastSpeed7"
            )
        ),
    ]
    st_3 = CraftingState(base=attuned, ilvl=82, rarity=ItemRarity.RARE, mods=mods_4[:3])
    st_4 = CraftingState(base=attuned, ilvl=82, rarity=ItemRarity.RARE, mods=mods_4)

    assert engine.evaluate_action(st_3, {mods_4[0].mod_id}, "Fracturing Orb").hit_probability == 0.0
    assert engine.evaluate_action(
        st_4, {mods_4[0].mod_id}, "Fracturing Orb"
    ).hit_probability == pytest.approx(0.25)

    for removed_name in (
        "Omen of Homogenising Exaltation",
        "Omen of Homogenising Coronation",
        "Omen of Recombination",
        "Recombinator",
    ):
        with pytest.raises(RemovedLeverError):
            engine.resolve_lever(removed_name)
        with pytest.raises(RemovedLeverError):
            planner.evaluate_step("Attuned Wand", 82, ["T1 Spell Damage"], lever=removed_name)

    for poe1_orb in (
        "Orb of Scouring",
        "Orb of Alteration",
        "Orb of Fusing",
        "Chromatic Orb",
        "Fossil",
        "Resonator",
        "Harvest",
        "Eldritch",
        "Crafting Bench",
    ):
        with pytest.raises(RemovedLeverError):
            engine.resolve_lever(poe1_orb)

    # Ensure Altered Collarbone is NOT false-positived by the PoE1 Alteration guard
    assert engine.resolve_lever("Altered Collarbone").name == "Altered Collarbone"


def test_anti_zero_price_guard_and_end_to_end_plan_craft(planner: CraftingPlanner) -> None:
    with pytest.raises(ValueError, match="refusing to price unknown currencies at 0"):
        planner.evaluate_step(
            "Attuned Wand",
            82,
            ["T2 Spell Damage"],
            lever="Perfect Orb of Transmutation",
            currency_prices_ex={},
            use_fallback_prices=False,
        )

    plan = planner.plan_craft(
        base="Attuned Wand",
        ilvl=82,
        target_mods=["T2 Spell Damage", "T2 Increased Cast Speed"],
        currency_prices_ex={"Exalted Orb": 1.0, "Divine Orb": 450.0},
        base_cost_ex=2.0,
        buy_price_ex=500.0,
        n_sims=1500,
        seed=123,
    )
    assert plan.base_type == "Attuned Wand"
    assert plan.expected_cost_exalted > 2.0
    assert plan.expected_cost_divine is not None and plan.expected_cost_divine > 0.0
    assert plan.p50_cost_exalted <= plan.p80_cost_exalted <= plan.p95_cost_exalted
    assert len(plan.policy_steps) >= 2
    assert len(plan.candidate_actions) >= 1
    assert plan.trade_vs_craft is not None
    assert plan.trade_vs_craft.recommendation in ("craft", "buy", "tie")

    mid_item = ParsedItem(
        rarity=ItemRarity.RARE,
        base_type="Attuned Wand",
        item_level=82,
        mods=[
            ParsedMod(
                raw_text="(52-57)% more Spell Damage",
                domain=ModDomain.FRACTURED,
                affix_side=AffixSide.PREFIX,
                display_tier=1,
            ),
            ParsedMod(
                raw_text="+(5-8) to Intelligence",
                domain=ModDomain.EXPLICIT,
                affix_side=AffixSide.SUFFIX,
                display_tier=8,
            ),
        ],
    )
    mid_plan = planner.plan_craft(
        base="Attuned Wand",
        ilvl=82,
        target_mods=["MoreSpellDamageOnWeapon8", "T2 Increased Cast Speed"],
        starting_state=mid_item,
        buy_price_ex=10.0,
        n_sims=800,
        seed=99,
    )
    assert mid_plan.expected_cost_exalted > 0.0
    assert mid_plan.trade_vs_craft is not None


def test_gamedata_no_poe1_keyword_leak_and_removed_omens_not_live(engine: ModPoolEngine) -> None:
    cur = engine._conn.cursor()
    for poe1_orb in ("Orb of Alteration", "Orb of Scouring", "Orb of Fusing", "Chromatic Orb"):
        kw_hits = cur.execute(
            "SELECT COUNT(*) FROM keywords WHERE term = ?", (poe1_orb,)
        ).fetchone()[0]
        fts_kw = cur.execute(
            "SELECT COUNT(*) FROM knowledge_fts WHERE doc_type = 'keyword' AND title = ?",
            (poe1_orb,),
        ).fetchone()[0]
        assert kw_hits == 0, f"PoE1 currency {poe1_orb} leaked into keywords!"
        assert fts_kw == 0, f"PoE1 currency {poe1_orb} leaked into knowledge_fts!"

    for removed_omen in (
        "Omen of Homogenising Exaltation",
        "Omen of Homogenising Coronation",
        "Omen of Recombination",
    ):
        rows = cur.execute(
            "SELECT is_live_poe2 FROM base_items WHERE name = ?", (removed_omen,)
        ).fetchall()
        assert all(int(r[0]) == 0 for r in rows), f"{removed_omen} must have is_live_poe2=0!"


def test_cross_pool_resolution_sunk_cost_restart_and_fracture_checkpoint(
    engine: ModPoolEngine, planner: CraftingPlanner
) -> None:
    horror_boots = engine.resolve_target(
        "Boots_int", "60% increased effect of Socketed Augment Items", ilvl=80
    )
    assert "EssenceLocalRuneAndSoulCoreEffect1" in horror_boots.matching_mod_ids

    staff_plus3_all = engine.resolve_target("Staves", "+3 to Level of all Spell Skills", ilvl=81)
    assert "GlobalSpellGemsLevelTwoHandWeaponPrefix4" in staff_plus3_all.matching_mod_ids
    assert "EssenceSpellSkillLevel2HPrefix1" in staff_plus3_all.matching_mod_ids

    wand_t2_cast = engine.resolve_target("Wands", "T2 Increased Cast Speed", ilvl=82)
    assert "AlloyCastSpeedDamageAsExtraColdHybridOneHand1" in wand_t2_cast.matching_mod_ids

    wand_t1_spell = engine.resolve_target("Wands", "T1 Spell Damage", ilvl=82)
    assert "MoreSpellDamageOnWeapon8" in wand_t1_spell.matching_mod_ids
    assert "MoreSpellDamageOnWeapon6" not in wand_t1_spell.matching_mod_ids

    league_like_prices = {
        "Exalted Orb": 1.0,
        "Divine Orb": 450.0,
        "Chaos Orb": 36.0,
        "Perfect Orb of Transmutation": 13.5,
        "Greater Orb of Transmutation": 2.5,
        "Orb of Transmutation": 2.2,
        "Omen of Sinistral Erasure": 9500.0,
        "Omen of Dextral Erasure": 6450.0,
        "Fracturing Orb": 3600.0,
        "Greater Chaos Orb": 123.0,
        "Perfect Essence of Sorcery": 56.0,
        "Omen of Sinistral Crystallisation": 110.0,
    }
    wand_1m = planner.plan_craft(
        base="Galvanic Wand",
        ilvl=81,
        target_mods=["GlobalLightningSpellGemsLevelWeaponPrefix4"],
        currency_prices_ex=league_like_prices,
        base_cost_ex=5.0,
        n_sims=1200,
        seed=42,
    )
    assert wand_1m.expected_cost_exalted < 2500.0

    staff_plan = planner.plan_craft(
        base="Paralysing Staff",
        ilvl=81,
        target_mods=["+3 to Level of all Spell Skills", "T1 Spell Damage"],
        currency_prices_ex=league_like_prices,
        base_cost_ex=10.0,
        n_sims=1000,
        seed=42,
    )
    assert staff_plan.expected_cost_exalted < 2500.0
    assert any(
        "Perfect Essence of Sorcery" in s.recommended_action for s in staff_plan.policy_steps
    )

    # 3-T1 stochastic Wand: Bellman finds << 250k Ex under league prices AND endogenously
    # discovers the 4-mod Fracturing Orb checkpoint when Fracturing Orb lowers Bellman V*!
    wand_3m = planner.plan_craft(
        base="Attuned Wand",
        ilvl=82,
        target_mods=[
            "+4 to Level of all Lightning Spell Skills",
            "T1 Spell Damage",
            "T1 Cast Speed",
        ],
        currency_prices_ex=league_like_prices,
        base_cost_ex=0.0,
        n_sims=800,
        seed=42,
    )
    assert wand_3m.expected_cost_exalted < 250000.0

    # 3-T1 pure-stochastic Attuned Wand (no deterministic Alloy shortcut): Bellman endogenously
    # discovers the 4-mod Fracturing Orb checkpoint when Fracturing Orb lowers Bellman V*!
    wand_3m_ref = planner.plan_craft(
        base="Attuned Wand",
        ilvl=82,
        target_mods=[
            "+4 to Level of all Lightning Spell Skills",
            "T1 Critical Spell Damage Bonus",
            "T1 Critical Hit Chance for Spells",
        ],
        base_cost_ex=5.0,
        n_sims=800,
        seed=42,
    )
    assert any(s.recommended_action == "Fracturing Orb" for s in wand_3m_ref.policy_steps)
    assert wand_3m_ref.expected_cost_exalted < 50000.0


def test_action_transition_kernel_parity_and_runtime_guardrails(
    engine: ModPoolEngine,
) -> None:
    import random

    bow = engine.resolve_base("Gemini Bow")
    robe = engine.resolve_base("Vile Robe")
    ring = engine.resolve_base("Amethyst Ring")
    jewel = engine.resolve_base("Ruby")
    rng = random.Random(2026)

    assert engine.bone_family_for_base(bow) == "Jawbone"
    assert engine.bone_family_for_base(robe) == "Rib"
    assert engine.bone_family_for_base(ring) == "Collarbone"
    # PoE2 1.0 added Preserved Cranium for Jewels
    assert engine.bone_family_for_base(jewel) == "Cranium"

    with pytest.raises(ValueError, match="Ancient Jawbone"):
        engine.evaluate_action(
            CraftingState(base=bow, ilvl=82, rarity=ItemRarity.RARE), set(), "Ancient Rib"
        )
    with pytest.raises(ValueError, match="Preserved Rib"):
        engine.evaluate_action(
            CraftingState(base=robe, ilvl=82, rarity=ItemRarity.RARE), set(), "Preserved Jawbone"
        )
    with pytest.raises(ValueError, match="Gnawed Collarbone"):
        engine.evaluate_action(
            CraftingState(base=ring, ilvl=60, rarity=ItemRarity.RARE), set(), "Gnawed Rib"
        )
    with pytest.raises(ValueError, match="Preserved Cranium"):
        engine.evaluate_action(
            CraftingState(base=jewel, ilvl=82, rarity=ItemRarity.RARE), set(), "Preserved Jawbone"
        )

    cold_t1 = engine.resolve_target("Bows", "ColdDamage", ilvl=82).matching_entries[0]
    crit_t3 = engine.resolve_target("Bows", "t3 CriticalStrikeChanceIncrease", ilvl=82)
    st_norm = CraftingState(base=bow, ilvl=82, rarity=ItemRarity.NORMAL)
    st_magic = CraftingState(
        base=bow, ilvl=82, rarity=ItemRarity.MAGIC, mods=[CraftingMod.from_entry(cold_t1)]
    )

    ev_norm = engine.evaluate_action(st_norm, set(crit_t3.matching_mod_ids), "Orb of Alchemy")
    ev_magic = engine.evaluate_action(
        st_magic,
        set(crit_t3.matching_mod_ids),
        "Orb of Alchemy",
        protected_mod_ids={cold_t1.mod_id},
    )
    assert ev_norm.hit_probability > 0.0
    assert ev_magic.hit_probability == pytest.approx(ev_norm.hit_probability, rel=1e-6)
    assert ev_magic.collateral_remove_probability == 1.0

    alch_hits = 0
    for _ in range(1500):
        nxt = engine.sample_transition(
            st_magic, "Orb of Alchemy", None, set(crit_t3.matching_mod_ids), rng
        )
        assert nxt.rarity == ItemRarity.RARE
        assert len(nxt.mods) == 4
        if any(m.mod_id in crit_t3.matching_mod_ids for m in nxt.mods):
            alch_hits += 1
    assert abs((alch_hits / 1500.0) - ev_magic.hit_probability) < 0.025

    st_rare_1m = CraftingState(
        base=bow, ilvl=82, rarity=ItemRarity.RARE, mods=[CraftingMod.from_entry(cold_t1)]
    )
    ev_ge = engine.evaluate_action(
        st_rare_1m,
        set(crit_t3.matching_mod_ids),
        "Greater Exalted Orb",
        ["Omen of Greater Exaltation"],
    )
    ge_hits = 0
    for _ in range(1500):
        nxt = engine.sample_transition(
            st_rare_1m,
            "Greater Exalted Orb",
            ["Omen of Greater Exaltation"],
            set(crit_t3.matching_mod_ids),
            rng,
        )
        assert len(nxt.mods) == 3
        if any(m.mod_id in crit_t3.matching_mod_ids for m in nxt.mods):
            ge_hits += 1
    assert abs((ge_hits / 1500.0) - ev_ge.hit_probability) < 0.025
    legal_rare = engine.enumerate_legal_actions(st_rare_1m)
    assert any(
        a.lever_name == "Exalted Orb" and "Omen of Greater Exaltation" in a.omens
        for a in legal_rare
    )

    bow_mods = engine.get_mod_tiers("Bows", "normal")
    prefs: list[CraftingMod] = []
    suffs: list[CraftingMod] = []
    seen_fams: set[str] = set()
    for m in bow_mods:
        if m.weight <= 0 or m.family_id in seen_fams:
            continue
        if m.affix_side == AffixSide.PREFIX and len(prefs) < 3:
            prefs.append(CraftingMod.from_entry(m))
            seen_fams.add(m.family_id)
        elif m.affix_side == AffixSide.SUFFIX and len(suffs) < 2:
            suffs.append(CraftingMod.from_entry(m))
            seen_fams.add(m.family_id)

    st_3p1s = CraftingState(base=bow, ilvl=82, rarity=ItemRarity.RARE, mods=[*prefs, suffs[0]])
    pref_ess = engine.resolve_lever("Perfect Essence of Abrasion")
    forced_abr = engine._lookup_forced_mod_entry(bow, pref_ess)
    assert forced_abr is not None and forced_abr.affix_side == AffixSide.PREFIX

    ev_3p_dex = engine.evaluate_action(
        st_3p1s, {forced_abr.mod_id}, pref_ess.name, ["Omen of Dextral Crystallisation"]
    )
    assert ev_3p_dex.hit_probability == 0.0
    for _ in range(50):
        nxt_pe = engine.sample_transition(
            st_3p1s, pref_ess.name, ["Omen of Dextral Crystallisation"], {forced_abr.mod_id}, rng
        )
        assert nxt_pe.prefix_count <= 3
        nxt_pe_bare = engine.sample_transition(
            st_3p1s, pref_ess.name, None, {forced_abr.mod_id}, rng
        )
        assert nxt_pe_bare.prefix_count <= 3

    ev_bone_full_p = engine.evaluate_action(
        st_3p1s, set(), "Preserved Jawbone", ["Omen of Sinistral Necromancy"]
    )
    assert "Full-affix overwrite" in ev_bone_full_p.notes
    nxt_bone = engine.sample_transition(
        st_3p1s, "Preserved Jawbone", ["Omen of Sinistral Necromancy"], set(), rng
    )
    assert nxt_bone.prefix_count == 3
    assert nxt_bone.has_desecrated is True
    assert len(nxt_bone.mods) == 4

    reg_on_rare = engine.evaluate_action(st_3p1s, set(), "Greater Essence of Seeking")
    assert reg_on_rare.hit_probability == 0.0
    assert "Magic" in reg_on_rare.notes and "Perfect Essence" in reg_on_rare.notes
    perf_on_magic = engine.evaluate_action(st_magic, set(), "Perfect Essence of Abrasion")
    assert perf_on_magic.hit_probability == 0.0
    assert "Rare" in perf_on_magic.notes and "Regal" in perf_on_magic.notes

    st_5m = CraftingState(base=bow, ilvl=82, rarity=ItemRarity.RARE, mods=[*prefs, *suffs])
    ev_frac5 = engine.evaluate_action(st_5m, {prefs[0].mod_id}, "Fracturing Orb")
    assert ev_frac5.hit_probability == pytest.approx(0.2)
    assert ev_frac5.warnings and "25.0%" in ev_frac5.warnings[0]
    assert "WARNING" in ev_frac5.notes


def test_pool_engine_catalog_delegation_and_cache_aliasing() -> None:
    from poe2brain.crafting import pool

    with pool.ModPoolEngine() as eng:
        assert eng._conn is eng._catalog._conn
        assert eng._levers_by_key is eng._catalog._levers_by_key
        assert eng._all_levers is eng._catalog._all_levers
        assert eng._mods_by_slug is eng._catalog._mods_by_slug
        assert eng._bases_cache is eng._catalog._bases_cache

        base = eng.resolve_base("Galvanic Wand")
        assert base.poe2db_slug == "Wands"
        lv = eng.resolve_lever("Celestial Alloy")
        forced = eng._lookup_forced_mod_entry(base, lv)
        assert forced is not None
        assert forced.is_alloy is True


def test_abyss_mark_requires_explicit_target(engine: ModPoolEngine) -> None:
    ring = engine.resolve_base("Gold Ring")
    mod = engine.get_mod_tiers("Rings", "normal")[0]
    state = CraftingState(ring, 82, ItemRarity.RARE, [CraftingMod.from_entry(mod)])
    miss = engine.evaluate_action(state, {"FireResist8"}, "Essence of the Abyss")
    assert miss.hit_probability == miss.target_weight == 0
    assert not miss.matching_tiers
    hit = engine.evaluate_action(state, {"MarkOfTheAbyssalLord"}, "Essence of the Abyss")
    assert hit.hit_probability == 1


@pytest.mark.parametrize("side", ["Sinistral", "Dextral"])
def test_annulment_omens_do_not_bias_exalt(engine: ModPoolEngine, side: str) -> None:
    import random

    state = CraftingState(engine.resolve_base("Gold Ring"), 82, ItemRarity.RARE)
    ids = {"FireResist8"}
    omens = [f"Omen of {side} Annulment"]
    plain = engine.evaluate_action(state, ids, "Exalted Orb")
    actual = engine.evaluate_action(state, ids, "Exalted Orb", omens)
    assert actual.hit_probability == plain.hit_probability > 0
    for seed in range(5):
        assert engine.sample_transition(state, "Exalted Orb", omens, ids, random.Random(seed)) == (
            engine.sample_transition(state, "Exalted Orb", [], ids, random.Random(seed))
        )


@pytest.mark.parametrize(
    ("base", "name"),
    [("Ruby", "Potent Liquid Contempt"), ("Time-Lost Ruby", "Ancient Potent Liquid Contempt")],
)
def test_weighted_fractured_liquid_outcomes(engine: ModPoolEngine, base: str, name: str) -> None:
    import random

    jewel = engine.resolve_base(base)
    normal = engine.get_mod_tiers(jewel.poe2db_slug, "normal")
    state = CraftingState(jewel, 82, ItemRarity.RARE, [CraftingMod.from_entry(normal[0])])
    ids = {"CraftedJewelAdditionalPrefixAllowed", "CraftedJewelAdditionalSuffixAllowed"}
    for mid in ids:
        target = engine.resolve_target(jewel.poe2db_slug, mid, 82)
        assert target.matching_mod_ids == {mid}
        result = engine.evaluate_action(state, set(target.matching_mod_ids), name)
        assert (result.target_weight, result.eligible_pool_weight) == (1000, 2000)
        assert result.hit_probability == 0.5
        assert [m.mod_id for m in result.matching_tiers] == [mid]
    samples = [engine.sample_transition(state, name, [], ids, random.Random(i)) for i in range(20)]
    assert {s.mods[0].mod_id for s in samples} == ids
    assert all(s.mods[0].fractured and s.crafted_count == 1 for s in samples)
    full = samples[0]
    with pytest.raises(ValueError,match="Maximum 1 crafted"):
        engine.evaluate_action(full,ids,name)
    second = full.clone()
    second.crafted_modifier_limit = 2
    assert engine.evaluate_action(second,ids,name).notes == "No removable mods"
    # Two locked prefixes leave only the suffix grant available after removing a suffix.
    state.mods = [CraftingMod.from_entry(m, fractured=True) for m in normal[:2]]
    suffix = next(m for m in normal if m.affix_side == AffixSide.SUFFIX)
    state.mods.append(CraftingMod.from_entry(suffix))
    result = engine.evaluate_action(state, {"CraftedJewelAdditionalPrefixAllowed"}, name)
    assert result.hit_probability == 1
    assert result.eligible_pool_weight == 1000
    assert engine.sample_transition(state, name, [], ids, random.Random(1)).mods[-1].fractured


def test_explicit_tier_above_item_level_is_unavailable(engine: ModPoolEngine) -> None:
    for target in ("T1 Fire Resistance", {"query": "Fire Resistance", "tier": 1}):
        with pytest.raises(ValueError, match="higher item level"):
            engine.resolve_target("Rings", target, 70)
    assert engine.resolve_target("Rings", "Fire Resistance", 70).max_display_tier == 3


def test_forgemark_upgrading_bloodmark_and_trap_weapon_evaluation(engine: ModPoolEngine) -> None:
    trap = engine.resolve_base("Masterwork Trap")
    assert trap.poe2db_slug == "Traps"
    for lv_name in (
        "Sovereign Iron",
        "Sanguine Iron",
        "Crimson Iron",
        "Crimson Copper",
        "Bloodvial of Komaki",
    ):
        assert engine.lever_matches_base_class(trap, engine.resolve_lever(lv_name)), lv_name

    # Normalized Trap & Sapphire weights (no 1 vs 1000 scale distortion)
    trap_weights = {m.weight for m in engine.get_mod_tiers("Traps", "normal")}
    sapphire_weights = {m.weight for m in engine.get_mod_tiers("Sapphire", "normal")}
    assert 1 not in trap_weights and 1 not in sapphire_weights

    # 1. Forgemark (Sovereign Iron): 0% collateral w/ protected mod; blocked if Fractured
    junk_phys = engine.resolve_target("Traps", "T6 Physical Damage", 82).matching_entries[0]
    kept_dex = engine.resolve_target("Traps", "T1 to Dexterity", 82).matching_entries[0]
    want_limit = engine.resolve_target("Traps", "+2 to Trap Limit", 82)
    st = CraftingState(
        base=trap,
        ilvl=82,
        rarity=ItemRarity.RARE,
        mods=[CraftingMod.from_entry(junk_phys), CraftingMod.from_entry(kept_dex)],
    )
    ev_fm = engine.evaluate_action(
        st, set(want_limit.matching_mod_ids), "Sovereign Iron", protected_mod_ids={kept_dex.mod_id}
    )
    assert ev_fm.hit_probability > 0.0
    assert ev_fm.collateral_remove_probability == 0.0
    assert "floor=50" in ev_fm.notes

    st_frac = st.clone()
    st_frac.mods[1] = CraftingMod.from_entry(kept_dex, fractured=True)
    ev_frac = engine.evaluate_action(st_frac, set(want_limit.matching_mod_ids), "Sovereign Iron")
    assert ev_frac.hit_probability == 0.0
    assert "already has a Fractured" in ev_frac.notes

    # 2. Upgrading Forgemark (Crimson Copper, ilvl <= 35): upgrades T8 -> T7 deterministically
    normal_phys = sorted(
        (m for m in engine.get_mod_tiers("Traps", "normal") if m.family_id == "PhysicalDamage"),
        key=lambda m: m.internal_rank_asc,
    )
    low_m, nxt_m = normal_phys[0], normal_phys[1]
    assert nxt_m.required_level <= 35
    st_act = CraftingState(
        base=trap, ilvl=35, rarity=ItemRarity.RARE, mods=[CraftingMod.from_entry(low_m)]
    )
    ev_up = engine.evaluate_action(st_act, {nxt_m.mod_id}, "Crimson Copper")
    assert ev_up.hit_probability == 1.0
    assert ev_up.collateral_remove_probability == 0.0
    assert [m.mod_id for m in ev_up.matching_tiers] == [nxt_m.mod_id]

    # 3. Bloodmark (Bloodvial of Komaki): Suffix-only, 0% collateral, unmodeled pool gap
    ev_bm = engine.evaluate_action(st, set(), "Bloodvial of Komaki")
    assert ev_bm.hit_probability == 0.0
    assert ev_bm.collateral_remove_probability == 0.0
    assert "Bloodforged" in ev_bm.notes
    ev_bm_frac = engine.evaluate_action(st_frac, set(), "Bloodvial of Komaki")
    assert "already has a Fractured" in ev_bm_frac.notes


def test_resistance_flux_rules_and_breach_ring_warning(engine: ModPoolEngine) -> None:
    from poe2brain.crafting.pool_catalog import collect_1_0_crafting_pool_warnings

    for name, expected_dst in (
        ("Blazing Flux", "fire"),
        ("Chilling Flux", "cold"),
        ("Crackling Flux", "lightning"),
        ("Void Flux", "chaos"),
    ):
        rule = parse_currency_rule(engine.resolve_lever(name))
        assert rule is not None and rule.kind == OperatorKind.RESIST_FLUX
        assert rule.flux_to_type == expected_dst
        assert expected_dst not in rule.flux_from_types

    ring = engine.resolve_base("Prismatic Ring")
    t1_cold = engine.resolve_target("Rings", "T1 Cold Resistance", 82).matching_entries[0]
    t1_light = engine.resolve_target("Rings", "T1 Lightning Resistance", 82).matching_entries[0]
    t1_fire = engine.resolve_target("Rings", "T1 Fire Resistance", 82)
    t1_chaos = engine.resolve_target("Rings", "T1 Chaos Resistance", 82)

    # Single Cold -> Fire via Blazing Flux: 100% hit, 0% collateral
    st1 = CraftingState(
        base=ring, ilvl=82, rarity=ItemRarity.RARE, mods=[CraftingMod.from_entry(t1_cold)]
    )
    ev1 = engine.evaluate_action(st1, set(t1_fire.matching_mod_ids), "Blazing Flux")
    assert ev1.hit_probability == 1.0 and ev1.collateral_remove_probability == 0.0

    # Void Flux on single Cold -> Chaos: 100% hit
    ev_void = engine.evaluate_action(st1, set(t1_chaos.matching_mod_ids), "Void Flux")
    assert ev_void.hit_probability == 1.0

    # Two eligible resists with one protected -> 50% hit / 50% collateral
    st2 = CraftingState(
        base=ring,
        ilvl=82,
        rarity=ItemRarity.RARE,
        mods=[CraftingMod.from_entry(t1_cold), CraftingMod.from_entry(t1_light)],
    )
    ev2 = engine.evaluate_action(
        st2, set(t1_fire.matching_mod_ids), "Blazing Flux", protected_mod_ids={t1_light.mod_id}
    )
    assert ev2.hit_probability == 0.5 and ev2.collateral_remove_probability == 0.5

    # Duplicate resistance blocked: already has Fire Resistance -> 0%
    st_dup = CraftingState(
        base=ring,
        ilvl=82,
        rarity=ItemRarity.RARE,
        mods=[CraftingMod.from_entry(t1_cold), CraftingMod.from_entry(t1_fire.matching_entries[0])],
    )
    ev_dup = engine.evaluate_action(st_dup, set(t1_fire.matching_mod_ids), "Blazing Flux")
    assert ev_dup.hit_probability == 0.0 and "duplicate" in ev_dup.notes.lower()

    # Breach Ring + Essence of the Breach 1.0 anti-synergy warning
    breach_ring = engine.resolve_base("Breach Ring")
    max_q = engine.resolve_target("Rings", "EssenceBreach", 82)
    breach_warns = collect_1_0_crafting_pool_warnings(breach_ring, [max_q])
    assert any("50%" in w and "Breach Ring" in w for w in breach_warns)
    assert collect_1_0_crafting_pool_warnings(ring, [max_q]) == []


def test_omen_of_putrefaction_corrupted_six_desecrated_mods(tmp_path, monkeypatch):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))

    from poe2brain.trade.item_parser import parse_clipboard_item

    raw = """Rarity: Rare
Doom Grip
Iron Ring
--------
Item Level: 82
--------
+70 to maximum Life (desecrated)
+60 to maximum Mana (desecrated)
Adds 1 to 2 Fire Damage to Attacks (desecrated)
+20% to Cold Resistance (desecrated)
+18% to Fire Resistance (desecrated)
+19% to Lightning Resistance (desecrated)
--------
Corrupted"""
    parsed = parse_clipboard_item(raw)
    assert parsed.corrupted and not parsed.veiled_desecrated
    assert (parsed.prefix_count, parsed.suffix_count) == (3, 3)
    assert (parsed.open_prefixes, parsed.open_suffixes) == (0, 0)
    assert [m.domain for m in parsed.mods] == [ModDomain.DESECRATED] * 6


def test_imported_fractured_liquid_respects_crafted_capacity(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))

    from poe2brain.trade.item_parser import parse_clipboard_item

    item=parse_clipboard_item("""Item Class: Jewels
Rarity: Rare
Glory Eye
Ruby
--------
Item Level: 82
--------
+1 Prefix Modifier allowed (fractured)
+10 to Strength""")
    state=engine.parse_state_from_item(item)
    assert state.crafted_count==1
    assert state.mods[0].fractured and state.mods[0].crafted
    actions=engine.enumerate_legal_actions(state)
    assert actions
    assert all(not parse_currency_rule(engine.resolve_lever(a.lever_name)).adds_crafted
               for a in actions)
