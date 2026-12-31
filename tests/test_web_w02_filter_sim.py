# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.filters import (
    FilterGenerator,
    FilterSimulator,
    FilterValidator,
    NeverSinkAdapter,
    SimulatedDropItem,
    parse_custom_rules,
    simulate_drop,
    simulate_preset,
)
from poe2brain.mcp.filter_tools import execute_filter_simulate
from poe2brain.models.filters import FilterCustomRules, StrictnessTier


def test_simulator_continue_cascade_and_all_conditions() -> None:
    filter_text = """
#===============================================================================
# [[0100]] Decorators
#===============================================================================
Show # $type->decorators $tier->ilvl82
\tRarity Rare
\tItemLevel >= 82
\tAreaLevel >= 75
\tSetTextColor 245 175 0
\tSetBorderColor 10 20 30 255
\tPlayEffect Yellow Temp
\tMinimapIcon 2 Yellow Circle
\tContinue

Show # $type->decorators $tier->corrupted_mod
\tCorrupted True
\tSockets >= 2
\tQuality >= 20
\tHasExplicitMod >=2 "Merciless" "Flaring"
\tWidth <= 2
\tHeight >= 3
\tSetBorderColor 255 0 0 255
\tPlayEffect Red
\tContinue

#===============================================================================
# [[0200]] Endgame Weapons
#===============================================================================
Show # $type->weapons $tier->bow_top
\tClass == "Bows"
\tBaseType "Zealot"
\tDropLevel >= 30
\tSetFontSize 44
\tSetBackgroundColor 25 10 40 245
\tPlayAlertSound 6 300
\tCustomAlertSoundOptional "poe2brain_pack/s_plus.wav" 280
\tMinimapIcon 0 Red Star

Hide # $type->fallback $tier->clutter
\tRarity <= Magic
\tStackSize < 5
\tSetFontSize 18
\tDisableDropSound True
"""
    sim = FilterSimulator.from_text(filter_text)

    # 1. Cascades through BOTH Continue blocks and terminates on bow_top
    god_bow = SimulatedDropItem(
        base_type="Zealot Bow",
        item_class="Bows",
        rarity="Rare",
        item_level=82,
        area_level=80,
        quality=20,
        sockets=2,
        corrupted=True,
        explicit_mods=["Merciless", "Flaring", "of Celebration"],
    )
    res = sim.evaluate(god_bow)
    assert res.matched is True
    assert res.action == "Show"
    assert res.meta_type == "weapons"
    assert res.meta_tier == "bow_top"
    assert res.section == "Endgame Weapons"
    assert len(res.cascade_trace) == 3
    assert [step.continued for step in res.cascade_trace] == [True, True, False]
    # Inherited text color from decorator #1, border+beam overridden by decorator #2,
    # font/bg/sound/icon set by terminal block #3
    assert res.font_size == 44
    assert res.text_color is not None and (res.text_color.r, res.text_color.g) == (245, 175)
    assert res.border_color is not None and (res.border_color.r, res.border_color.g) == (255, 0)
    assert res.background_color is not None and res.background_color.a == 245
    assert res.beam is not None and res.beam.color == "Red" and res.beam.temp is False
    assert res.minimap_icon is not None
    assert (res.minimap_icon.size, res.minimap_icon.color, res.minimap_icon.shape) == (
        0,
        "Red",
        "Star",
    )
    assert res.sound is not None and res.sound.sound == "6" and res.sound.volume == 300
    assert res.custom_sound is not None
    assert res.custom_sound.sound == "poe2brain_pack/s_plus.wav"
    assert res.custom_sound.kind == "custom_optional"

    # 2. Substring vs exact matching + Hide with DisableDropSound
    low_scroll = SimulatedDropItem(
        base_type="Scroll of Wisdom",
        rarity="Normal",
        stack_size=2,
        area_level=80,
    )
    hide_res = sim.evaluate(low_scroll)
    assert hide_res.matched is True
    assert hide_res.action == "Hide"
    assert hide_res.font_size == 18
    assert hide_res.disable_drop_sound is True
    assert len(hide_res.cascade_trace) == 1

    # 3. Unmatched item falls back to default Show with matched=False
    big_stack_unique = SimulatedDropItem(
        base_type="Heavy Belt",
        rarity="Unique",
        stack_size=1,
        area_level=80,
    )
    unmatched = sim.evaluate(big_stack_unique)
    assert unmatched.matched is False
    assert unmatched.action == "Show"
    assert unmatched.rule_line is None
    assert unmatched.cascade_trace == []


def test_simulator_clear_directives_and_exact_vs_substring() -> None:
    filter_text = """
Show # $type->deco $tier->add_beam
\tBaseType "Ring"
\tPlayEffect Cyan
\tMinimapIcon 1 Cyan Diamond
\tPlayAlertSound 2 300
\tContinue

Show # $type->exact $tier->clear_it
\tBaseType == "Prismatic Ring"
\tPlayEffect None
\tMinimapIcon -1
\tPlayAlertSound None
\tSetFontSize 34

Minimal # $type->minimal $tier->other_rings
\tBaseType "Ring"
\tSetFontSize 22
"""
    prismatic = simulate_drop(
        filter_text, SimulatedDropItem(base_type="Prismatic Ring", rarity="Normal")
    )
    assert prismatic.action == "Show"
    assert prismatic.beam is None
    assert prismatic.minimap_icon is None
    assert prismatic.sound is None
    assert prismatic.font_size == 34
    assert len(prismatic.cascade_trace) == 2

    # Exact match "Prismatic Ring" does NOT match "Amethyst Ring", which hits Minimal
    amethyst = simulate_drop(
        filter_text, SimulatedDropItem(base_type="Amethyst Ring", rarity="Normal")
    )
    assert amethyst.action == "Minimal"
    assert amethyst.beam is not None and amethyst.beam.color == "Cyan"
    assert amethyst.font_size == 22


def test_simulator_standard_preset_on_native_filter() -> None:
    gen = FilterGenerator()
    compiled = gen.generate(
        filter_name="sim_test_semi",
        strictness=StrictnessTier.SEMI_STRICT,
        use_live_economy=False,
    )
    batch = simulate_preset(compiled.filter_text, preset="standard")
    assert len(batch.results) == 8

    by_label = {r.item.label: r for r in batch.results}
    expected_labels = {
        "Divine Orb",
        "Exalted Orb",
        "Scroll of Wisdom",
        "ilvl 82 Zealot Bow",
        "T15 Waystone",
        "Omen of Whittling",
        "Greater Iron Rune",
        "Uncut Skill Gem Lv 20",
    }
    assert set(by_label) == expected_labels

    # High-value drops must be Shown with high-visibility styling
    assert by_label["Divine Orb"].action == "Show"
    assert by_label["Divine Orb"].font_size == 45
    assert by_label["Divine Orb"].beam is not None
    assert by_label["Divine Orb"].sound is not None

    assert by_label["Exalted Orb"].action == "Show"
    assert by_label["Omen of Whittling"].action == "Show"
    assert by_label["T15 Waystone"].action == "Show"
    assert by_label["Greater Iron Rune"].action == "Show"
    assert by_label["Uncut Skill Gem Lv 20"].action == "Show"
    # Scroll of Wisdom is hidden in endgame semi_strict
    assert by_label["Scroll of Wisdom"].action == "Hide"
    assert by_label["Scroll of Wisdom"].disable_drop_sound is True


def test_declarative_custom_rules_on_generate_and_validate_and_simulate() -> None:
    custom = parse_custom_rules(
        highlight_bases=["Zealot Bow:82", "Prismatic Ring:82"],
        hide_classes=["One Hand Maces"],
        min_gem_level=19,
        chancing_bases=["Heavy Belt", "Stellar Amulet"],
    )
    assert custom is not None

    gen = FilterGenerator()
    compiled = gen.generate(
        filter_name="custom_build_test",
        strictness=StrictnessTier.STRICT,
        use_live_economy=False,
        custom_rules=custom,
    )
    assert compiled.validation.valid is True
    assert compiled.validation.error_count == 0
    assert compiled.custom_rules is not None

    sim = FilterSimulator.from_text(compiled.filter_text)

    # 1. Highlight base ilvl 82 Zealot Bow -> Show with beam, icon, sound
    bow_82 = sim.evaluate(
        SimulatedDropItem(base_type="Zealot Bow", rarity="Rare", item_level=82, area_level=80)
    )
    assert bow_82.action == "Show"
    assert bow_82.meta_type == "custom_override"
    assert bow_82.meta_tier == "highlight_base_ilvl82"
    assert bow_82.beam is not None
    assert bow_82.minimap_icon is not None
    assert bow_82.sound is not None

    # Low ilvl Zealot Bow does NOT hit the ilvl 82 highlight rule
    bow_75 = sim.evaluate(
        SimulatedDropItem(base_type="Zealot Bow", rarity="Normal", item_level=75, area_level=80)
    )
    assert bow_75.meta_type != "custom_override"
    assert bow_75.action == "Hide"

    # Prismatic Ring ilvl 82 matches custom highlight
    ring_82 = sim.evaluate(
        SimulatedDropItem(base_type="Prismatic Ring", rarity="Normal", item_level=82, area_level=80)
    )
    assert ring_82.action == "Show"
    assert ring_82.meta_type == "custom_override"

    # 2. Chancing base Normal Heavy Belt -> Show with chancing style
    belt_norm = sim.evaluate(
        SimulatedDropItem(base_type="Heavy Belt", rarity="Normal", item_level=78, area_level=80)
    )
    assert belt_norm.action == "Show"
    assert belt_norm.meta_tier == "chancing_base"
    assert belt_norm.beam is not None
    assert belt_norm.border_color is not None

    # Rare Heavy Belt does NOT match chancing_base (Normal only)
    belt_rare = sim.evaluate(
        SimulatedDropItem(base_type="Heavy Belt", rarity="Rare", item_level=78, area_level=80)
    )
    assert belt_rare.meta_tier != "chancing_base"

    # 3. Hide class One Hand Maces -> hides Normal/Magic/Rare, NEVER hides Unique!
    mace_rare = sim.evaluate(
        SimulatedDropItem(
            base_type="Wooden Club",
            item_class="One Hand Maces",
            rarity="Rare",
            item_level=80,
            area_level=80,
        )
    )
    assert mace_rare.action == "Hide"
    assert mace_rare.meta_tier == "hide_class"

    mace_unique = sim.evaluate(
        SimulatedDropItem(
            base_type="Wooden Club",
            item_class="One Hand Maces",
            rarity="Unique",
            item_level=80,
            area_level=80,
        )
    )
    assert mace_unique.action == "Show"
    assert mace_unique.meta_tier != "hide_class"

    # 4. Min gem level 19 -> shows >= 19, hides < 19
    gem_19 = sim.evaluate(
        SimulatedDropItem(
            base_type="Uncut Skill Gem (Level 19)",
            item_class="Uncut Skill Gems",
            gem_level=19,
            item_level=19,
            area_level=80,
        )
    )
    assert gem_19.action == "Show"
    assert gem_19.meta_tier == "min_gem_level_19_show"

    gem_18 = sim.evaluate(
        SimulatedDropItem(
            base_type="Uncut Spirit Gem (Level 18)",
            item_class="Uncut Spirit Gems",
            gem_level=18,
            item_level=18,
            area_level=80,
        )
    )
    assert gem_18.action == "Hide"
    assert gem_18.meta_tier == "min_gem_level_19_hide"

    support_gem = sim.evaluate(
        SimulatedDropItem(
            base_type="Uncut Support Gem",
            item_class="Uncut Support Gems",
            gem_level=5,
            item_level=55,
            area_level=80,
        )
    )
    assert support_gem.action == "Show"
    assert support_gem.meta_type != "custom_override"


def test_custom_rules_restyle_base_only_and_precedence(tmp_path: Path) -> None:
    base_filter = tmp_path / "base_local.filter"
    base_filter.write_text(
        """Show # $type->currency $tier->t1
\tBaseType == "Divine Orb"
\tSetFontSize 45
\tSetTextColor 255 0 0 255
\tPlayAlertSound 6 300

Show # $type->fallback $tier->any
\tSetFontSize 30
""",
        encoding="utf-8",
    )
    out_filter = tmp_path / "restyled_custom.filter"
    custom = FilterCustomRules(
        highlight_bases=["Zealot Bow:82"],
        hide_classes=["Bows"],
        chancing_bases=["Heavy Belt"],
        min_gem_level=19,
    )
    adapter = NeverSinkAdapter()
    compiled = adapter.restyle_and_heal(
        source_filter_path=base_filter,
        base_only=True,
        custom_rules=custom,
        output_path=out_filter,
    )
    assert compiled.validation.valid is True
    assert compiled.validation.error_count == 0
    assert compiled.injected_override_blocks == 5
    assert out_filter.is_file()

    # Validate freshly from disk
    disk_report = FilterValidator().validate_file(out_filter)
    assert disk_report.valid is True
    assert disk_report.error_count == 0

    # Precedence: highlight-base Zealot Bow:82 beats hide-class Bows!
    sim = FilterSimulator.from_text(compiled.filter_text)
    zealot_82 = sim.evaluate(
        SimulatedDropItem(base_type="Zealot Bow", rarity="Rare", item_level=82, area_level=80)
    )
    assert zealot_82.action == "Show"
    assert zealot_82.meta_tier == "highlight_base_ilvl82"

    other_bow = sim.evaluate(
        SimulatedDropItem(base_type="Gemini Bow", rarity="Rare", item_level=82, area_level=80)
    )
    assert other_bow.action == "Hide"
    assert other_bow.meta_tier == "hide_class"


def test_custom_rules_reject_invalid_basetype_and_class() -> None:
    gen = FilterGenerator()
    with pytest.raises(ValueError, match="Unknown PoE2"):
        gen.generate(
            use_live_economy=False,
            custom_rules=FilterCustomRules(highlight_bases=["NotARealBaseType123:82"]),
        )
    with pytest.raises(ValueError, match="dormant or removed"):
        gen.generate(
            use_live_economy=False,
            custom_rules=FilterCustomRules(highlight_bases=["Orb of Alteration"]),
        )
    with pytest.raises(ValueError, match="Unknown PoE2"):
        gen.generate(
            use_live_economy=False,
            custom_rules=FilterCustomRules(hide_classes=["TotallyFakeClass"]),
        )


def test_simulate_clipboard_item_file_and_cli_roundtrip(tmp_path: Path) -> None:
    runner = CliRunner()
    out_filter = tmp_path / "cli_custom.filter"

    gen_res = runner.invoke(
        app,
        [
            "filter",
            "generate",
            "--strictness",
            "semi_strict",
            "--offline",
            "--highlight-base",
            "Zealot Bow:82",
            "--chancing-base",
            "Heavy Belt",
            "--hide-class",
            "One Hand Maces",
            "--min-gem-level",
            "19",
            "--out",
            str(out_filter),
            "--json",
        ],
    )
    assert gen_res.exit_code == 0, gen_res.output
    gen_payload = json.loads(gen_res.stdout)
    assert gen_payload["validation"]["valid"] is True
    assert gen_payload["validation"]["error_count"] == 0
    assert out_filter.is_file()

    # CLI simulate --preset standard --json
    preset_res = runner.invoke(
        app,
        ["filter", "simulate", str(out_filter), "--preset", "standard", "--json"],
    )
    assert preset_res.exit_code == 0, preset_res.output
    preset_payload = json.loads(preset_res.stdout)
    assert len(preset_payload["results"]) == 8
    by_label = {r["item"]["label"]: r for r in preset_payload["results"]}
    assert by_label["Divine Orb"]["action"] == "Show"
    assert by_label["ilvl 82 Zealot Bow"]["action"] == "Show"
    assert by_label["ilvl 82 Zealot Bow"]["meta_tier"] == "highlight_base_ilvl82"
    assert by_label["Scroll of Wisdom"]["action"] == "Hide"
    assert by_label["Uncut Skill Gem Lv 20"]["action"] == "Show"

    # CLI simulate single drop
    single_res = runner.invoke(
        app,
        [
            "filter",
            "simulate",
            str(out_filter),
            "--base",
            "Heavy Belt",
            "--rarity",
            "Normal",
            "--ilvl",
            "78",
            "--json",
        ],
    )
    assert single_res.exit_code == 0, single_res.output
    single_payload = json.loads(single_res.stdout)
    assert single_payload["action"] == "Show"
    assert single_payload["meta_tier"] == "chancing_base"

    # CLI simulate --item-file (Ctrl+C clipboard item)
    clip_file = tmp_path / "bow_clip.txt"
    clip_file.write_text(
        """Item Class: Bows
Rarity: Rare
Storm Song
Zealot Bow
--------
Quality: +20% (augmented)
Physical Damage: 120-210
--------
Sockets: S S
--------
Item Level: 82
--------
175% increased Physical Damage
Adds 35 to 60 Physical Damage
""",
        encoding="utf-8",
    )
    clip_payload = execute_filter_simulate(
        filter_file_or_text=str(out_filter),
        item_file=clip_file,
        area_level=80,
    )
    assert clip_payload["action"] == "Show"
    assert clip_payload["meta_tier"] == "highlight_base_ilvl82"
    assert clip_payload["item"]["base_type"] == "Zealot Bow"
    assert clip_payload["item"]["item_level"] == 82
    assert clip_payload["item"]["sockets"] == 2


def test_clipboard_affix_name_and_stat_count_as_one_explicit() -> None:
    from poe2brain.filters.simulator import drop_item_from_clipboard

    item = drop_item_from_clipboard("""Item Class: Bows
Rarity: Rare
Doom Wing
Artillery Bow
--------
Item Level: 82
--------
{ Prefix Modifier "Merciless" (Tier: 1) }
150% increased Physical Damage
""")
    assert item.explicit_mods == ["Merciless"]
    result = simulate_drop(
        'Hide\n\tHasExplicitMod >=2\nShow\n\tHasExplicitMod == "Merciless"', item
    )
    assert result.matched and result.action == "Show"
