# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for resistance-inversion/ignore-res anti-synergy audits and 1.0 Forced Outcome math."""

from __future__ import annotations

import pytest

from poe2brain.models.builds import BuildStats
from poe2brain.pob.audit import _detect_resist_inversion_and_ignore_anti_synergies
from poe2brain.pob.bridge import Pob2Bridge
from poe2brain.pob.service import BuildService


def _base_stats(crit_chance: float = 55.0) -> BuildStats:
    return BuildStats(
        class_name="Witch",
        ascendancy_name="None",
        level=90,
        main_skill="Arc",
        total_dps=100000.0,
        full_dps=100000.0,
        effective_dps=100000.0,
        crit_chance=crit_chance,
    )


def test_resist_inversion_exposure_curse_and_penetration_anti_synergy() -> None:
    skills = {
        "socketGroups": [
            {
                "enabled": True,
                "gems": [
                    {"name": "Arc", "isSupport": False, "enabled": True},
                    {"name": "Rakiata's Flow", "isSupport": True, "enabled": True},
                    {"name": "Lightning Penetration", "isSupport": True, "enabled": True},
                ],
            },
            {
                "enabled": True,
                "gems": [
                    {"name": "Conductivity", "isSupport": False, "enabled": True},
                    {"name": "Frost Bomb", "isSupport": False, "enabled": True},
                ],
            },
        ]
    }
    findings = _detect_resist_inversion_and_ignore_anti_synergies(
        skills_info=skills,
        items=[],
        tree_info={},
        sust_stats=_base_stats(),
        lang="en",
    )
    codes = {c for c, _ in findings}
    assert "resist_inversion_exposure_curse_anti_synergy" in codes
    assert "resist_inversion_penetration_dead_weight" in codes

    # Leopold's Applause allows pen < 0% -> pen warning clears, curse/exposure stays
    findings_leopold = _detect_resist_inversion_and_ignore_anti_synergies(
        skills_info=skills,
        items=[{"name": "Leopold's Applause", "raw": "Leopold's Applause\nGloves"}],
        tree_info={},
        sust_stats=_base_stats(),
        lang="zh-CN",
    )
    codes_leo = {c for c, _ in findings_leopold}
    assert "resist_inversion_exposure_curse_anti_synergy" in codes_leo
    assert "resist_inversion_penetration_dead_weight" not in codes_leo
    assert any("反协同" in msg for _, msg in findings_leopold)


def test_invoker_sunder_my_enemies_penetration_dead_weight() -> None:
    skills = {
        "socketGroups": [
            {
                "enabled": True,
                "gems": [
                    {"name": "Ice Strike", "isSupport": False, "enabled": True},
                    {"name": "Cold Penetration", "isSupport": True, "enabled": True},
                ],
            }
        ]
    }
    tree = {
        "ascendancyNodes": [
            {
                "name": "Sunder my Enemies...",
                "stats": ["Critical Hits ignore Enemy Monster Elemental Resistances"],
            }
        ]
    }
    high_crit = _detect_resist_inversion_and_ignore_anti_synergies(
        skills_info=skills,
        items=[],
        tree_info=tree,
        sust_stats=_base_stats(crit_chance=65.0),
    )
    assert any(c == "ignore_ele_res_penetration_dead_weight" for c, _ in high_crit)

    low_crit = _detect_resist_inversion_and_ignore_anti_synergies(
        skills_info=skills,
        items=[],
        tree_info=tree,
        sust_stats=_base_stats(crit_chance=15.0),
    )
    assert not any(c == "ignore_ele_res_penetration_dead_weight" for c, _ in low_crit)


def test_live_oracle_forced_outcome_50_pct_penalty_and_inversion_audit() -> None:
    """Live LuaJIT A/B: Oracle Forced Outcome 1.0 50% miss penalty (was 30%) + audit integration."""
    bridge = Pob2Bridge()
    try:
        # Oracle (Druid ascendClassId=1) with Forced Outcome (55135) on 1_0 tree + Arc (~20% crit)
        xml_oracle = (
            "<PathOfBuilding2>"
            '<Build level="80" targetVersion="0_1" className="Druid" '
            'ascendClassName="Oracle" mainSocketGroup="1"/>'
            '<Tree activeSpec="1">'
            '<Spec treeVersion="1_0" classId="11" ascendClassId="1" nodes=""/>'
            "</Tree>"
            '<Skills activeSkillSet="1"><SkillSet id="1">'
            '<Skill enabled="true" mainActiveSkill="1" includeInFullDPS="true">'
            '<Gem nameSpec="Arc" level="20" quality="0" enabled="true"/>'
            "</Skill>"
            "</SkillSet></Skills>"
            '<Items activeItemSet="1"><ItemSet id="1"/></Items>'
            '<Config activeConfigSet="1"><ConfigSet id="1">'
            '<Input name="customMods" string="150% increased Critical Hit Chance\n'
            '+100% to Critical Damage Bonus"/>'
            "</ConfigSet></Config>"
            "</PathOfBuilding2>"
        )
        bridge.set_patch_overlay("off")
        bridge.call("load_build_xml", {"slot": "fo_test", "xml": xml_oracle})
        bridge.call("alloc_nodes", {"slot": "fo_test", "nodeIds": [55135], "includePath": True})
        s_off = bridge.call("get_build_summary", {"slot": "fo_test"})["stats"]

        bridge.set_patch_overlay("1.0", slot="fo_test")
        s_on = bridge.call("get_build_summary", {"slot": "fo_test"})["stats"]

        # Both guarantee 100% CritChance via Inevitable Critical Hits,
        # but 1.0 deepens missed-crit roll-down from 30% -> 50% less Crit Damage Bonus!
        assert s_off["CritChance"] == pytest.approx(100.0, abs=0.1)
        assert s_on["CritChance"] == pytest.approx(100.0, abs=0.1)
        assert s_on["CritMultiplier"] < s_off["CritMultiplier"]
        assert s_on["TotalDPS"] < s_off["TotalDPS"]
        # At ~22.5% pre-inevitable crit: 30% roll-down gives ~-59% less, 50% gives ~-69% less
        # -> exact CritMultiplier drop (1 + bonus*0.31) / (1 + bonus*0.41)
        assert 0.78 <= (s_on["CritMultiplier"] / s_off["CritMultiplier"]) <= 0.96

        # Live audit_build end-to-end detects Rakiata's Flow + Conductivity + Lightning Penetration
        xml_inv = (
            "<PathOfBuilding2>"
            '<Build level="85" targetVersion="0_1" className="Witch" '
            'ascendClassName="None" mainSocketGroup="1"/>'
            '<Tree activeSpec="1">'
            '<Spec treeVersion="0_5" classId="1" ascendClassId="0" nodes=""/>'
            "</Tree>"
            '<Skills activeSkillSet="1"><SkillSet id="1">'
            '<Skill enabled="true" mainActiveSkill="1" includeInFullDPS="true">'
            '<Gem nameSpec="Arc" level="20" quality="0" enabled="true"/>'
            '<Gem nameSpec="Rakiata\'s Flow" level="20" quality="0" enabled="true"/>'
            '<Gem nameSpec="Lightning Penetration" level="20" quality="0" enabled="true"/>'
            "</Skill>"
            '<Skill enabled="true" mainActiveSkill="1">'
            '<Gem nameSpec="Conductivity" level="20" quality="0" enabled="true"/>'
            "</Skill>"
            "</SkillSet></Skills>"
            '<Items activeItemSet="1"><ItemSet id="1"/></Items>'
            '<Config activeConfigSet="1"><ConfigSet id="1"/></Config>'
            "</PathOfBuilding2>"
        )
        svc = BuildService(bridge=bridge)
        svc.load_build(xml_inv, slot="inv_audit")
        rep = svc.audit_build(slot="inv_audit")
        assert "resist_inversion_exposure_curse_anti_synergy" in rep.warning_codes
        assert "resist_inversion_penetration_dead_weight" in rep.warning_codes
    finally:
        bridge.close()
