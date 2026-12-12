# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoE2 1.0.0 (`Conquerors of Wraeclast`) launch-weekend PoB2-independent workflow tests."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from poe2brain.cli._fast_trade import (
    DAY0_1_0_TRADE_PRESETS_META,
    fast_parse_clipboard_item_dict,
)
from poe2brain.crafting.mechanics import (
    OperatorKind,
    fracture_excludes_desecrated,
    max_item_quality_cap,
    parse_omen_rule,
    sanctification_roll_range,
)
from poe2brain.crafting.pool import CraftingMod, CraftingState, ModPoolEngine
from poe2brain.crafting.pool_catalog import PoolCatalog, collect_1_0_crafting_pool_warnings
from poe2brain.filters.coop import (
    DAY0_FILTER_ARCHETYPES,
    get_archetype_filter_context,
    list_day0_filter_archetypes,
)
from poe2brain.filters.neversink import NeverSinkAdapter
from poe2brain.filters.validator import FilterValidator
from poe2brain.knowledge.regex import (
    build_poe2_regex,
    evaluate_poe2_search_regex,
    validate_poe2_regex_syntax,
)
from poe2brain.knowledge.regex.presets import KNOWN_WAYSTONE_HAZARDS, REGEX_PRESETS
from poe2brain.knowledge.regex.waystone_hazards import detect_archetypes_from_build
from poe2brain.models.builds import BuildStats
from poe2brain.models.items import ItemRarity
from poe2brain.trade.farming import recommend_farming_strategies
from poe2brain.trade.link_builder import TRADE_LINK_PRESETS, build_trade_link

DAY0_REGEX_PRESETS: tuple[str, ...] = (
    "campaign_duelist_sword",
    "campaign_shadow_dagger_trap",
    "craft_caster_prefix_1_0",
    "craft_martial_crit_1_0",
    "craft_gloves_crit_1_0",
    "waystone_1_0_failable_safe",
    "relic_sekhema_1_0_honour",
)

DAY0_TRADE_PRESETS: tuple[str, ...] = (
    "duelist_sword_starter",
    "targe_parry_starter",
    "shadow_dagger_trap",
    "caster_prefix_staff_1_0",
    "gloves_crit_chance_1_0",
    "charm_belt_6slot",
)


def _matches(expr: str, tooltip: str) -> bool:
    return evaluate_poe2_search_regex(expr, tooltip).matched


@pytest.mark.parametrize("preset_name", DAY0_REGEX_PRESETS)
def test_day0_1_0_regex_presets_fit_50_chars_and_validate(preset_name: str) -> None:
    assert preset_name in REGEX_PRESETS
    res_default = build_poe2_regex(preset=preset_name)
    res_50 = build_poe2_regex(preset=preset_name, max_chars=50)

    assert res_default.regex == res_50.regex
    assert res_default.char_length == len(res_default.regex) <= 50
    assert res_default.within_client_limit is True
    assert res_default.omitted_clauses == []
    assert res_default.unresolved_terms == []
    assert validate_poe2_regex_syntax(res_default.regex) == []


def test_day0_1_0_regex_preset_aliases_en_and_zh() -> None:
    alias_pairs = [
        ("决斗者开荒", "campaign_duelist_sword"),
        ("duelist_campaign", "campaign_duelist_sword"),
        ("暗影开荒", "campaign_shadow_dagger_trap"),
        ("shadow_campaign", "campaign_shadow_dagger_trap"),
        ("1.0法杖前缀", "craft_caster_prefix_1_0"),
        ("1.0武器暴击", "craft_martial_crit_1_0"),
        ("1.0暴击手套", "craft_gloves_crit_1_0"),
        ("1.0单命图安全", "waystone_1_0_failable_safe"),
        ("1.0丝克玛荣誉", "relic_sekhema_1_0_honour"),
    ]
    for alias, canonical in alias_pairs:
        r_alias = build_poe2_regex(preset=alias)
        r_canon = build_poe2_regex(preset=canonical)
        assert r_alias.regex == r_canon.regex


def test_day0_campaign_regex_presets_zero_fp_fn() -> None:
    duelist = build_poe2_regex(preset="campaign_duelist_sword").regex
    assert _matches(
        duelist, "Item Class: One Hand Swords\nRarity: Magic\nBroad Sword"
    )
    assert _matches(
        duelist, "Item Class: Two Hand Swords\nRarity: Normal\nIron Greatsword"
    )
    assert _matches(duelist, "Item Class: Targes\nRarity: Magic\nGolden Targe")
    assert _matches(
        duelist, "Item Class: Boots\nRarity: Magic\n20% increased Movement Speed"
    )
    assert _matches(
        duelist, "Item Class: Gloves\nRarity: Magic\nAdds 4 to 9 Physical Damage to Attacks"
    )
    # Zero FP on bare Physical Damage header or word "target"
    assert not _matches(
        duelist,
        "Item Class: Wands\nRarity: Normal\nPhysical Damage: 8-14\nHits target on cast",
    )

    shadow = build_poe2_regex(preset="campaign_shadow_dagger_trap").regex
    assert _matches(shadow, "Item Class: Daggers\nRarity: Magic\nCinquedea")
    assert _matches(shadow, "Item Class: Traps\nRarity: Magic\nRefined Trap")
    assert _matches(
        shadow, "Item Class: Rings\nRarity: Magic\n25% chance to Poison on Hit"
    )
    assert _matches(
        shadow, "Item Class: Gloves\nRarity: Magic\n22% increased Critical Hit Chance"
    )
    # Zero FP on "Straps" or bare weapon Critical Hit Chance header
    assert not _matches(
        shadow,
        "Item Class: Body Armours\nRarity: Normal\nLeather Straps\nCritical Hit Chance: 5.00%",
    )


def test_day0_crafting_waystone_and_relic_regex_presets_zero_fp_fn() -> None:
    caster = build_poe2_regex(preset="craft_caster_prefix_1_0").regex
    assert _matches(
        caster,
        "Item Class: Staves\nRarity: Rare\nPermafrost Staff\n"
        "+4 to Level of all Spell Skills\n45% more Spell Damage",
    )
    assert _matches(
        caster,
        "Item Class: Wands\nRarity: Rare\nGalvanic Wand\n"
        "+3 to Level of all Lightning Spell Skills\n35% more Lightning Damage",
    )
    assert _matches(
        caster,
        "Item Class: Foci\nRarity: Rare\nCrystal Focus\n35% more Spell Damage",
    )
    assert not _matches(
        caster,
        "Item Class: Staves\nRarity: Rare\nPermafrost Staff\n45% increased Spell Damage",
    )
    assert not _matches(
        caster,
        "Item Class: Bows\nRarity: Rare\nGemini Bow\n"
        "+4 to Level of all Projectile Skills\n45% more Physical Damage",
    )

    martial = build_poe2_regex(preset="craft_martial_crit_1_0").regex
    assert _matches(
        martial,
        "Item Class: One Hand Swords\nRarity: Rare\nDark Blade\n"
        "38% increased Critical Hit Chance (fractured)\n165% increased Physical Damage",
    )
    assert _matches(
        martial,
        "Item Class: Daggers\nRarity: Rare\nCinquedea\n"
        "32% increased Critical Hit Chance\n24% increased Attack Speed",
    )
    assert not _matches(
        martial,
        "Item Class: One Hand Swords\nRarity: Rare\nDark Blade\n"
        "Critical Hit Chance: 8.50%\n165% increased Physical Damage",
    )
    assert not _matches(
        martial,
        "Item Class: Wands\nRarity: Rare\nGalvanic Wand\n"
        "40% increased Critical Hit Chance for Spells\n12% increased Attack Speed",
    )

    gloves = build_poe2_regex(preset="craft_gloves_crit_1_0").regex
    assert _matches(
        gloves,
        "Item Class: Gloves\nRarity: Rare\nVaal Gauntlets\n"
        "28% increased Critical Hit Chance\n+82 to maximum Life",
    )
    assert _matches(
        gloves,
        "Item Class: Gloves\nRarity: Rare\nSirenscale Gloves\n"
        "16% increased Attack Speed\n+68 to maximum Energy Shield",
    )
    assert not _matches(
        gloves,
        "Item Class: Gloves\nRarity: Rare\nVaal Gauntlets\n"
        "30% increased Critical Damage Bonus\n+82 to maximum Life",
    )
    assert not _matches(
        gloves,
        "Item Class: Gloves\nRarity: Magic\nSirenscale Gloves\n"
        "Energy Shield: 62\n28% increased Critical Hit Chance",
    )

    waystone = build_poe2_regex(preset="waystone_1_0_failable_safe").regex
    assert _matches(
        waystone,
        "Item Class: Waystones\nWaystone Tier: 15\nWaystone Drop Chance: +140%\n"
        "35% increased number of Rare Monsters\n28% increased Pack Size",
    )
    for rippy_line in (
        "-8% maximum Player Resistances",
        "Monster Damage Penetrates 14% Elemental Resistances",
        "Players are Cursed with Elemental Weakness",
        "Players have 40% less Recovery Rate of Life and Energy Shield",
        "Monsters have 20% chance to inflict Bleeding on Hit",
        "Monsters have +25% Critical Damage Bonus",
        "Players deal no damage for 3 seconds every 10 seconds",
        "Monsters inflict Elemental Exposure on Hit",
        "Rare Monsters inflict Corrupted Blood on Hit",
    ):
        assert not _matches(
            waystone,
            f"Item Class: Waystones\nWaystone Tier: 15\n{rippy_line}",
        ), f"Should have rejected rippy mod: {rippy_line}"

    relic = build_poe2_regex(preset="relic_sekhema_1_0_honour").regex
    assert _matches(
        relic, "Item Class: Relics\n+36% to Honour Resistance"
    )
    assert _matches(
        relic, "Item Class: Relics\n28% increased maximum Honour"
    )
    assert _matches(
        relic, "Item Class: Relics\nBosses take 18% increased Damage"
    )
    assert not _matches(
        relic, "Item Class: Relics\n12% reduced Merchant Prices\n+40 to Runic Ward"
    )

    # Preserve architecture contract len == 20 and Duelist/Shadow archetype detection
    assert len(KNOWN_WAYSTONE_HAZARDS) == 20
    assert "attack" in detect_archetypes_from_build(BuildStats(ascendancy_name="The Knight"))
    assert "crit" in detect_archetypes_from_build(BuildStats(ascendancy_name="The Assassin"))
    assert "evasion" in detect_archetypes_from_build(BuildStats(ascendancy_name="The Infiltrator"))


def test_day0_duelist_and_shadow_filter_archetypes_generate_valid_filters() -> None:
    listed = set(list_day0_filter_archetypes())
    assert listed == set(DAY0_FILTER_ARCHETYPES) == {
        "duelist_leveling",
        "duelist_endgame",
        "shadow_leveling",
        "shadow_endgame",
    }

    duelist_ctx = get_archetype_filter_context("决斗者", stage="leveling")
    assert duelist_ctx.class_name == "Duelist"
    assert "One Hand Swords" in duelist_ctx.weapon_filter_classes
    assert "Two Hand Swords" in duelist_ctx.weapon_filter_classes
    assert "Targes" in duelist_ctx.offhand_filter_classes

    shadow_ctx = get_archetype_filter_context("暗影", stage="endgame")
    assert shadow_ctx.class_name == "Shadow"
    assert "Daggers" in shadow_ctx.weapon_filter_classes
    assert "Traps" in shadow_ctx.weapon_filter_classes

    adapter = NeverSinkAdapter()
    base_filter = 'Show\n    Class == "Currency"\n    SetFontSize 40\n'
    for arch in ("duelist_leveling", "duelist_endgame", "shadow_leveling", "shadow_endgame"):
        res = adapter.restyle_and_heal(base_filter, archetype=arch)
        assert res.validation.valid, f"{arch} failed validation: {res.validation.diagnostics}"
        if arch == "duelist_leveling":
            assert '"One Hand Swords"' in res.filter_text
            assert '"Two Hand Swords"' in res.filter_text
            assert '"Targes"' in res.filter_text
        elif arch == "shadow_leveling":
            assert '"Daggers"' in res.filter_text
            assert '"Traps"' in res.filter_text


def test_pre_1_0_filter_validation_and_healing_covers_all_1_0_migrations() -> None:
    legacy_filter = """
Show # exact Shields class
    Class == "Shields"
    SetFontSize 36

Show # substring Shields misses Targes
    Class "Shields"
    SetFontSize 34

Show # Round Shields removed
    Class == "Round Shields"
    SetFontSize 36

Show # Sword Spear renamed to Bladed Spear
    Class == "Spears"
    BaseType == "Sword Spear"
    SetFontSize 38

Show # Vision Runes removed in 1.0
    Class == "Socketable"
    BaseType == "Greater Vision Rune" "Vision Rune"
    SetFontSize 40

Show # renamed & removed 1.0 support gems
    Class == "Support Gems"
    BaseType == "Cold Penetration" "Ambush Support" "Mirage Archer" "Catharsis" "Volatility"
    SetFontSize 38
"""
    pre = FilterValidator().validate_text(legacy_filter)
    codes = {d.code for d in pre.diagnostics}
    assert not pre.valid
    assert "unknown_class" in codes
    assert any(
        d.code == "unknown_class" and "Targes" in (d.suggestion or "")
        for d in pre.diagnostics
    )
    assert "legacy_shield_substring_misses_targes" in codes
    assert "renamed_1_0_basetype" in codes
    assert "removed_1_0_vision_rune" in codes
    assert "renamed_1_0_support_gem" in codes
    assert "obsolete_1_0_support_gem" in codes

    healed = NeverSinkAdapter().restyle_and_heal(legacy_filter, base_only=False)
    assert healed.validation.valid, healed.validation.diagnostics
    assert '"Tower Shields" "Crest Shields" "Targes"' in healed.filter_text
    assert 'Class == "Targes"' in healed.filter_text
    assert '"Bladed Spear"' in healed.filter_text
    assert '"Sword Spear"' not in healed.filter_text
    assert '"Greater Vision Rune"' not in healed.filter_text
    assert '"Vision Rune"' not in healed.filter_text
    assert '"Elemental Penetration"' in healed.filter_text
    assert '"Find Weakness"' in healed.filter_text
    assert '"Projected Mirage"' in healed.filter_text
    assert '"Catharsis"' not in healed.filter_text
    assert '"Volatility"' not in healed.filter_text


@pytest.mark.parametrize("preset_name", DAY0_TRADE_PRESETS)
def test_day0_1_0_trade2_presets_offline_and_fast_mirror(preset_name: str) -> None:
    assert preset_name in TRADE_LINK_PRESETS
    assert preset_name in DAY0_1_0_TRADE_PRESETS_META
    meta_cat, meta_aliases = DAY0_1_0_TRADE_PRESETS_META[preset_name]
    spec = TRADE_LINK_PRESETS[preset_name]
    assert spec.category == meta_cat
    assert spec.aliases == meta_aliases

    res = build_trade_link(preset=preset_name, live=False)
    assert res.preset == preset_name
    assert res.category == meta_cat
    assert res.prefilled_url.startswith("https://www.pathofexile.com/trade2/search/poe2/")
    q = res.trade2_query["query"]
    assert sum(1 for g in q["stats"] if g.get("filters")) <= 3

    # Also verify first EN and last ZH alias resolve identically
    for alias in (meta_aliases[0], meta_aliases[-1]):
        res_alias = build_trade_link(preset=alias, live=False)
        assert res_alias.preset == preset_name
        assert res_alias.trade2_query == res.trade2_query

    if preset_name == "targe_parry_starter":
        eq = q["filters"]["equipment_filters"]["filters"]
        assert eq["ar"] == {"min": 1}
        assert eq["ev"] == {"min": 1}
        assert eq["block"] == {"min": 20.0}
    elif preset_name == "caster_prefix_staff_1_0":
        assert any("Prefix" in w and "post/683" in w for w in res.warnings)


def test_fast_trade_1_0_trap_and_bladed_spear_parsing() -> None:
    trap_item = fast_parse_clipboard_item_dict(
        "Item Class: Traps\nRarity: Rare\nNight Snare\nRefined Trap\n"
        "--------\nItem Level: 82\n--------\n105% increased Trap Damage\n"
    )
    assert trap_item["base_type"] == "Refined Trap"
    assert trap_item["stale_base_warnings"] == []

    bladed = fast_parse_clipboard_item_dict(
        "Item Class: Spears\nRarity: Rare\nWar Fang\nBladed Spear\n"
        "--------\nItem Level: 82\n--------\n120% increased Physical Damage\n"
    )
    assert bladed["stale_base_warnings"] == []

    old_spear = fast_parse_clipboard_item_dict(
        "Item Class: Spears\nRarity: Rare\nWar Fang\nSword Spear\n"
        "--------\nItem Level: 82\n--------\n120% increased Physical Damage\n"
    )
    assert any("Bladed Spear" in w for w in old_spear["stale_base_warnings"])


def test_pure_stdlib_cold_start_invariant_for_mechanics_and_fast_trade() -> None:
    probe = (
        "import json, sys; "
        "import poe2brain.crafting.mechanics as mech; "
        "import poe2brain.cli._fast_trade as ft; "
        "assert mech.max_item_quality_cap() == 50; "
        "assert mech.sanctification_roll_range() == (0.78, 1.22); "
        "assert mech.fracture_excludes_desecrated() is True; "
        "assert len(ft.DAY0_1_0_TRADE_PRESETS_META) == 6; "
        "forbidden = [m for m in ('poe2brain.setup', 'poe2brain.config', "
        "'pydantic', 'click', 'rich', 'typer', 'httpx') if m in sys.modules]; "
        "print(json.dumps(forbidden))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(proc.stdout) == []


def test_crafting_1_0_alloys_fracture_quality_sanctification_and_base_pools() -> None:
    assert max_item_quality_cap() == 50
    assert sanctification_roll_range() == (0.78, 1.22)
    assert fracture_excludes_desecrated() is True

    eng = ModPoolEngine()
    # 1.0 class base resolution (never false-matching Trapper Hood / Daggerfoot Shoes / Warstaff)
    expected_slugs = {
        "Targe": "Shields_str_dex",
        "Round Shield": "Shields_str_dex",
        "Tower Shield": "Shields_str",
        "Crest Shield": "Shields_str_int",
        "Trap": "Traps",
        "Refined Trap": "Traps",
        "One Hand Sword": "One_Hand_Swords",
        "Two Hand Sword": "Two_Hand_Swords",
        "Dagger": "Daggers",
        "Staff": "Staves",
        "Bladed Spear": "Spears",
    }
    cat = PoolCatalog()
    for query, slug in expected_slugs.items():
        b_cat = cat.resolve_base(query)
        assert b_cat.poe2db_slug == slug, f"{query} resolved to {b_cat.name} ({b_cat.poe2db_slug})"
        assert b_cat.is_live_poe2 is True
        b = eng.resolve_base(query)
        assert b.poe2db_slug == slug, f"{query} resolved to {b.name} ({b.poe2db_slug})"
        assert len(eng.get_mod_tiers(b.poe2db_slug)) > 100

    # Martial weapon local crit 1.0 migration: 1.0.0.2 natively uses % increased Critical Hit
    # Chance (`LocalCriticalStrikeChance`), while synthetic legacy flat-crit specs still warn.
    from poe2brain.crafting.pool import AffixSide, TargetSpec

    sword = eng.resolve_base("One Hand Sword")
    crit_spec = eng.resolve_target(sword.poe2db_slug, "LocalCriticalStrikeChance", 82)
    assert crit_spec.matching_entries
    assert all(
        "increased critical hit chance" in e.stat_text.lower()
        for e in crit_spec.matching_entries
    )
    legacy_flat_crit = TargetSpec(
        label="+(4.0-5.0)% to Critical Hit Chance",
        affix_side=AffixSide.SUFFIX,
        mod_type="LocalBaseCriticalStrikeChance",
        family_id="LocalBaseCriticalStrikeChance",
        matching_mod_ids=frozenset({"LocalBaseCriticalStrikeChance1"}),
        matching_entries=(),
    )
    warnings = collect_1_0_crafting_pool_warnings(sword, [legacy_flat_crit])
    assert any("increased Critical Hit Chance" in w for w in warnings)

    # Omen of Sinistral/Dextral Crystallisation works with Verisium Alloys + shorthand aliases
    dex_omen = eng.resolve_lever("dextral_crystallisation")
    sin_omen = eng.resolve_lever("sinistral_crystallisation")
    assert parse_omen_rule(dex_omen).target == OperatorKind.PERFECT_ESSENCE_OR_ALLOY  # type: ignore[union-attr]
    assert parse_omen_rule(sin_omen).target == OperatorKind.PERFECT_ESSENCE_OR_ALLOY  # type: ignore[union-attr]

    mods = eng.get_mod_tiers(sword.poe2db_slug, "normal")
    p1 = next(
        m
        for m in mods
        if m.affix_side.value == "prefix" and m.family_id != "LocalAccuracyRating"
    )
    p2 = next(
        m
        for m in mods
        if m.affix_side.value == "prefix"
        and m.family_id not in {p1.family_id, "LocalAccuracyRating"}
    )
    s1 = next(m for m in mods if m.affix_side.value == "suffix")
    s2 = next(m for m in mods if m.affix_side.value == "suffix" and m.family_id != s1.family_id)
    rare_sword = CraftingState(
        base=sword,
        ilvl=82,
        rarity=ItemRarity.RARE,
        mods=[
            CraftingMod.from_entry(p1),
            CraftingMod.from_entry(p2),
            CraftingMod.from_entry(s1),
            CraftingMod.from_entry(s2),
        ],
    )
    ev_alloy = eng.evaluate_action(
        rare_sword,
        set(),
        "Celestial Alloy",
        ["Omen of Dextral Crystallisation"],
        protected_mod_ids={p1.mod_id, p2.mod_id},
    )
    assert ev_alloy.collateral_remove_probability == 0.0

    # Fracturing Orb requires >=4 non-Desecrated mods
    desec = next(
        m
        for m in eng.get_mod_tiers(sword.poe2db_slug, "desecrated")
        if m.family_id not in {p1.family_id, p2.family_id, s1.family_id, s2.family_id}
    )
    st_3_plus_desec = CraftingState(
        base=sword,
        ilvl=82,
        rarity=ItemRarity.RARE,
        mods=[
            CraftingMod.from_entry(p1),
            CraftingMod.from_entry(p2),
            CraftingMod.from_entry(s1),
            CraftingMod.from_entry(desec, is_desecrated=True),
        ],
    )
    assert (
        eng.evaluate_action(st_3_plus_desec, {p1.mod_id}, "Fracturing Orb").hit_probability == 0.0
    )
    st_4_plus_desec = CraftingState(
        base=sword,
        ilvl=82,
        rarity=ItemRarity.RARE,
        mods=[
            CraftingMod.from_entry(p1),
            CraftingMod.from_entry(p2),
            CraftingMod.from_entry(s1),
            CraftingMod.from_entry(s2),
            CraftingMod.from_entry(desec, is_desecrated=True),
        ],
    )
    assert (
        eng.evaluate_action(st_4_plus_desec, {p1.mod_id}, "Fracturing Orb").hit_probability == 0.25
    )


def test_day1_farming_strategies_reference_1_0_regex_presets() -> None:
    class _EmptyEcon:
        def get_reference_rates(self, league: str, force_refresh: bool = False):  # type: ignore[no-untyped-def]
            return type("_R", (), {"divine_exalted": 400.0})()

        def get_category_market_summary(self, *args, **kwargs):  # type: ignore[no-untyped-def]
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

    report = recommend_farming_strategies(_EmptyEcon(), stage="day1")  # type: ignore[arg-type]
    by_id = {s["id"]: s for s in report["strategies"]}
    assert any(
        "waystone_1_0_failable_safe" in cmd
        for cmd in by_id["fortress_atlas_rush"]["recommended_commands"]
    )
    assert any(
        "relic_sekhema_1_0_honour" in cmd
        for cmd in by_id["sekhema_trials"]["recommended_commands"]
    )


def test_king_in_the_mists_1_0_drop_table_excludes_beetlebite() -> None:
    from poe2brain.models.trade import CurrencyQuote
    from poe2brain.trade.economy_bosses import ENDGAME_BOSS_SPECS, calculate_boss_ev

    king_spec = next(s for s in ENDGAME_BOSS_SPECS if s["id"] == "king_in_the_mists")
    drop_names = [d[0] for d in king_spec["drops"]]
    assert "Beetlebite" not in drop_names
    assert drop_names == [
        "From Nothing",
        "Ingenuity",
        "Pragmatism",
        "The Burden of Shadows",
    ]
    assert sum(float(d[2]) for d in king_spec["drops"]) == pytest.approx(1.0)

    prices = {
        "An Audience with the King": 100.0,
        "From Nothing": 500.0,
        "Ingenuity": 400.0,
        "Pragmatism": 200.0,
        "The Burden of Shadows": 100.0,
    }

    def _quote(name: str) -> CurrencyQuote | None:
        val = prices.get(name)
        if val is None:
            return None
        return CurrencyQuote(
            id=name.lower().replace(" ", "-"),
            name=name,
            category="unique",
            league="Conquerors of Wraeclast",
            exalted=val,
            divine=val / 400.0,
            source="test",
        )

    rep = calculate_boss_ev(
        "Conquerors of Wraeclast",
        divine_exalted=400.0,
        get_price_fn=_quote,
        encounter="king",
    )
    assert len(rep["encounters"]) == 1
    king = rep["encounters"][0]
    assert all(d["name"] != "Beetlebite" for d in king["chase_drops"])
    expected_ev = 500.0 * 0.14 + 400.0 * 0.20 + 200.0 * 0.33 + 100.0 * 0.33
    assert king["unique_ev_ex"] == pytest.approx(expected_ev, abs=0.05)


def test_collect_1_0_crafting_pool_warnings_alloys_jewels_and_wand_bleed() -> None:
    from poe2brain.crafting.pool import AffixSide, TargetSpec

    eng = ModPoolEngine()

    def _legacy_spec(
        mod_type: str, label: str, *, side: AffixSide = AffixSide.SUFFIX
    ) -> TargetSpec:
        return TargetSpec(
            label=label,
            affix_side=side,
            mod_type=mod_type,
            family_id=mod_type,
            matching_mod_ids=frozenset({mod_type}),
            matching_entries=(),
        )

    # 1. Celestial Alloy on Martial Weapons (L2660): 1.0.0.2 natively ships
    # AlloyAccuracyCritChanceHybrid1 (Accuracy + 5-8% increased Crit Chance); synthetic legacy
    # Attack Speed hybrid still triggers the 1.0 warning while unrelated Phys is silent.
    sword = eng.resolve_base("One Hand Sword")
    celestial_live = eng.resolve_target(sword.poe2db_slug, "AlloyAccuracyCritChanceHybrid1", 82)
    assert celestial_live.matching_entries
    cel_legacy = _legacy_spec(
        "AlloyAccuracyAttackSpeedHybrid", "Accuracy Rating; increased Attack Speed"
    )
    cel_warns = collect_1_0_crafting_pool_warnings(sword, [cel_legacy])
    assert any(
        "Celestial Alloy" in w and "5–8% increased Critical Hit Chance" in w for w in cel_warns
    )
    phys_spec = eng.resolve_target(sword.poe2db_slug, "LocalIncreasedPhysicalDamagePercent", 82)
    assert all(
        "Celestial Alloy" not in w
        for w in collect_1_0_crafting_pool_warnings(sword, [phys_spec])
    )

    # 2. Swift Alloy on Belts (L2662) — warns on Flask Charges/s, silent on unrelated Life
    belt = eng.resolve_base("Heavy Belt")
    swift_spec = eng.resolve_target(belt.poe2db_slug, "AlloyFlaskChargesPerSecond1", 82)
    swift_warns = collect_1_0_crafting_pool_warnings(belt, [swift_spec])
    assert any("Swift Alloy" in w and "0.75–1" in w for w in swift_warns)
    life_spec = eng.resolve_target(belt.poe2db_slug, "maximum Life", 82)
    assert all(
        "Swift Alloy" not in w for w in collect_1_0_crafting_pool_warnings(belt, [life_spec])
    )

    # 3. Purged Jewel mod pools (L2898–2938): already purged from live 1.0.0.2 SQLite while
    # generic Crit Damage / generic Attack Speed remain; synthetic legacy specs still warn.
    diamond = eng.resolve_base("Diamond")
    sapphire = eng.resolve_base("Sapphire")
    for slug, purged_id in (
        ("Sapphire", "JewelCriticalChance"),
        ("Diamond", "JewelAttackCriticalDamage"),
        ("Diamond", "JewelBleedingChance"),
        ("Diamond", "JewelBowSpeed"),
    ):
        with pytest.raises(ValueError):
            eng.resolve_target(slug, purged_id, 82)

    assert any(
        "Critical Hit Chance" in w
        for w in collect_1_0_crafting_pool_warnings(
            sapphire, [_legacy_spec("CriticalStrikeChance", "15% increased Critical Hit Chance")]
        )
    )
    assert any(
        "Weapon- and skill-type-specific Critical Damage" in w
        for w in collect_1_0_crafting_pool_warnings(
            sapphire, [eng.resolve_target("Sapphire", "JewelSpellCriticalDamage", 82)]
        )
    )
    assert any(
        "Weapon- and skill-type-specific Critical Damage" in w
        for w in collect_1_0_crafting_pool_warnings(
            diamond,
            [
                _legacy_spec(
                    "AttackCriticalStrikeMultiplier",
                    "15% increased Critical Damage Bonus for Attacks",
                )
            ],
        )
    )
    # Generic Critical Damage Bonus still rolls on all jewel types (L2900)
    assert (
        collect_1_0_crafting_pool_warnings(
            sapphire, [eng.resolve_target("Sapphire", "JewelCriticalDamage", 82)]
        )
        == []
    )

    for mtype, txt, label in (
        ("BaseChanceToBleed", "10% chance to inflict Bleeding on Hit", "Bleeding on Hit"),
        ("BaseChanceToPoison", "10% chance to Poison on Hit", "Poison on Hit"),
        ("AttacksBlindOnHitChance", "10% chance to Blind Enemies on Hit", "Blind on Hit"),
        ("DazeBuildup", "10% chance to Daze on Hit", "Daze on Hit"),
        ("IncisionChance", "10% chance to inflict Incision on Hit", "Incision on Hit"),
    ):
        j_warns = collect_1_0_crafting_pool_warnings(diamond, [_legacy_spec(mtype, txt)])
        assert any(label in w for w in j_warns), f"{mtype}: {j_warns}"

    bow_as_warns = collect_1_0_crafting_pool_warnings(
        diamond, [_legacy_spec("BowAttackSpeedForJewel", "6% increased Attack Speed with Bows")]
    )
    assert any("Weapon-specific Attack Speed" in w for w in bow_as_warns)
    # Generic Attack Speed still rolls on Jewels (L2934)
    assert (
        collect_1_0_crafting_pool_warnings(
            diamond, [eng.resolve_target("Diamond", "JewelAttackSpeed", 82)]
        )
        == []
    )

    # 4. Wand Desecrated Bleed (L2938) -> replaced by 74–89% increased Damage Over Time
    wand = eng.resolve_base("Galvanic Wand")
    wand_bleed = eng.resolve_target(wand.poe2db_slug, "AbyssModWandUlamanPrefixBleedMagnitude", 82)
    wand_warns = collect_1_0_crafting_pool_warnings(wand, [wand_bleed])
    assert any("74–89% increased Damage Over Time" in w for w in wand_warns)


def test_day0_valour_and_stealth_conflicts_use_enabled_skill_mechanics() -> None:
    from poe2brain.pob.audit_synergies import _detect_resource_and_stealth_conflicts

    stats = BuildStats(
        active_skills=[
            "Honourbound Blade",
            "Maul",
            "Eclipse",
            "Duplicity",
            "Purity of Fire",
            "Skeletal Sniper",
            "Skeletal Sniper Minion",
            "Ancestral Warrior Totem",
            "Blink",
            "Fire Trap",
        ]
    )
    findings = dict(_detect_resource_and_stealth_conflicts(stats, {}, {}, [], lambda en, zh: en))
    assert "Rage / Darkness" in findings["valour_rage_darkness_conflict"]
    assert "no Presence" in findings["stealth_presence_conflict"]
    assert findings["stealth_minion_totem_conflict"].count("Skeletal Sniper") == 1
    assert "Ancestral Warrior Totem" in findings["stealth_minion_totem_conflict"]
    cooldown = findings["stealth_cooldown_conflict"]
    assert "Blink" in cooldown and "Fire Trap" not in cooldown
    assert "Traps regain one" in cooldown

    trap = BuildStats(keystones=["Stealth", "Valour"], active_skills=["Fire Trap"])
    skills = {
        "socketGroups": [
            {"enabled": False, "gems": [{"name": "Rage"}, {"name": "Blink"}]},
            {
                "gems": [
                    {"name": "Darkness", "enabled": False},
                    {"name": "Minion Pact", "isSupport": True},
                ]
            },
        ]
    }
    assert not _detect_resource_and_stealth_conflicts(
        trap, skills, {}, [{"raw": "Against the Darkness"}], lambda en, zh: en
    )


def test_day0_death_recap_mixed_hit_and_dot() -> None:
    from poe2brain.pob.hc_audit import parse_death_recap_text

    parsed = parse_death_recap_text(
        "Damage source: Fire Lord\nPrevious hit: 250 Cold\n"
        "Lethal hit: 1,234 Physical + 550 Lightning\n"
        "Lethal DoT: Poison 47.5/s\nLethal: Corrupted Blood"
    )
    assert parsed["source"] == "Fire Lord"
    assert parsed["lethal_types"] == ["physical", "lightning", "poison", "corrupted blood"]
    assert [e["amount"] for e in parsed["events"]] == [250, 1234, 550, 47.5, None]
    assert [e["kind"] for e in parsed["events"]] == ["hit", "hit", "hit", "dot", "stored"]
    assert parse_death_recap_text("Bleeding, Chaos, Ignite, Fire")["lethal_types"] == [
        "bleed",
        "chaos",
        "ignite",
        "fire",
    ]
    assert parse_death_recap_text("Death Recap")["events"] == []
    mixed = parse_death_recap_text(
        "Source: Fire Lord | Lethal Hit: 6,000 damage (Physical); Non-lethal DoT: Chaos 25"
    )
    assert mixed["source"] == "Fire Lord" and mixed["lethal_types"] == ["physical"]
    assert mixed["events"][0]["amount"] == 6000 and mixed["events"][0]["kind"] == "hit"


def test_day0_campaign_act_six_note_and_milestones() -> None:
    from poe2brain.models.builds import QuestRewardStatus
    from poe2brain.pob.audit import _audit_permanent_campaign_quests
    from poe2brain.pob.leveling_pack import DEFAULT_BUILD_MILESTONES

    assert all("interlude" not in step.label.lower() for step in DEFAULT_BUILD_MILESTONES)
    _, warnings = _audit_permanent_campaign_quests(
        sust_stats=BuildStats(level=85, allocated_nodes=108),
        char_info=None,
        items=[],
        unknown_resists=set(),
        loc=lambda en, zh: en,
        unselected_quests=[
            QuestRewardStatus(
                key="six", act="Act 6", area="Area", source="Boss", kind="fixed", reward="+10 Life"
            )
        ],
    )
    assert "Acts 5–6" in warnings[-1] and "Interludes" in warnings[-1]


def test_day0_valour_only_conflicts_with_player_resources() -> None:
    from poe2brain.pob.audit_synergies import _detect_resource_and_stealth_conflicts

    def conflicts(skill: str) -> dict[str, str]:
        stats = BuildStats(active_skills=["Honourbound Blade", skill])
        return dict(_detect_resource_and_stealth_conflicts(stats, {}, {}, [], lambda en, zh: en))

    code = "valour_rage_darkness_conflict"
    assert code not in conflicts("Skeletal Reaver")
    assert "Rage" in conflicts("Maul")[code]
    assert "equal amount" in conflicts("Maul")[code]
    stats = BuildStats(active_skills=["Honourbound"], keystones=["Embrace the Night"])
    assert not _detect_resource_and_stealth_conflicts(stats, {}, {}, [], lambda en, zh: en)
    assert "Darkness" in conflicts("Grim Bargain")[code]


def test_day0_death_recap_labelled_continuations_and_mixed_segments() -> None:
    from poe2brain.pob.hc_audit import parse_death_recap_text

    (event,) = parse_death_recap_text("Lethal hit:\nDamage type: Fire\nAmount: 6,000")["events"]
    assert event == {"kind": "hit", "damage_type": "fire", "amount": 6000, "lethal": True}
    mixed = parse_death_recap_text("Lethal hit: 999,999 Fire + Poison 50/s")
    assert [(e["damage_type"], e["kind"], e["amount"]) for e in mixed["events"]] == [
        ("fire", "hit", 999999),
        ("poison", "dot", 50),
    ]


def test_day0_inversion_only_matches_the_same_empowered_elemental_hit() -> None:
    from poe2brain.pob.audit_synergies import _detect_resist_inversion_and_ignore_anti_synergies

    flow = {"name": "Rakiata's Flow", "isSupport": True}
    pen = {"name": "Elemental Penetration", "isSupport": True}
    cold = {"name": "Cold Exposure", "isSupport": True}
    arc = {"weaponSet": "Set 3", "gems": [{"name": "Arc"}, flow]}
    other = {"weaponSet": "Set 3", "gems": [{"name": "Ice Strike"}, pen, cold]}
    config = {"conditionEmpowered": True, "conditionEnemyColdExposure": True}
    item = {"slot": "Weapon 1 Swap", "raw": "Damage Penetrates 10% Lightning Resistance"}

    def findings() -> dict[str, str]:
        return dict(
            _detect_resist_inversion_and_ignore_anti_synergies(
                skills_info={"socketGroups": [arc, other]},
                items=[item],
                tree_info={},
                sust_stats=BuildStats(main_skill="Arc"),
                config_raw={"input": config},
            )
        )

    assert not findings()
    arc["gems"].extend([cold, {"name": "Fire Penetration", "isSupport": True}])
    assert not findings()
    item["slot"] = "Weapon 1 Set 3"
    warning = "resist_inversion_penetration_dead_weight"
    assert "Weapon Set 3" in findings()[warning]
    config["conditionEnemyLightningExposure"] = True
    assert "resist_inversion_exposure_curse_anti_synergy" in findings()
    arc["gems"].append(pen)
    config["conditionEmpowered"] = False
    assert not findings()
