# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Live PoB2 Lua 1.0 overlay integration tests & Python `pob/` 1.0 engine refactor tests.

Source of truth: Official GGG PoE2 1.0.0 ("Conquerors of Wraeclast") Patch Notes
(https://pathofexile2.com/community/post/683).
"""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

import pytest

from poe2brain.models.builds import BuildStats, QuestRewardStatus
from poe2brain.pob.audit import (
    _CONDITIONAL_PADDING_SUPPORTS,
    _POB2_1_0_REMOVED_SUPPORTS,
    _audit_permanent_campaign_quests,
    _detect_pob2_1_0_calc_drift,
    is_live_patch_1_0_or_newer,
    is_pob2_1_0_calc_drift_active,
)
from poe2brain.pob.bridge import Pob2Bridge, resolve_default_patch_overlay
from poe2brain.pob.day0_probe import _template_items_and_skill
from poe2brain.pob.fix_gaps.stages import fix_build_gaps
from poe2brain.pob.guide_importers import _FALLBACK_ASCENDANCY_TO_CLASS
from poe2brain.pob.hc_audit import _evaluate_hc_rip_risks
from poe2brain.pob.optimizer import optimize_rune_sockets, rank_support_gems
from poe2brain.pob.service import BuildService
from poe2brain.pob.spirit.optimizer import optimize_spirit_reservations
from poe2brain.pob.spirit.scoring import (
    _AUTO_CANDIDATE_NAMES,
    _detect_archetype,
    _lookup_skill_mechanics,
    _score_spirit_skill,
)
from poe2brain.pob.upgrades import _classify_topoff_slot_profile

_OFFICIAL_URL = "https://pathofexile2.com/community/post/683"


def _minimal_pob_xml(
    *,
    class_name: str = "Witch",
    ascendancy_name: str = "None",
    level: int = 80,
    skills: list[tuple[str, list[str]]] | None = None,
    items: list[tuple[int, str, str]] | None = None,
    config_inputs: dict[str, tuple[str, str]] | None = None,
    custom_mods: str = "",
) -> str:
    """Build a minimal valid PoB2 `0_5` XML for live LuaJIT overlay verification."""
    skill_blocks: list[str] = []
    for idx, (active_name, supports) in enumerate(skills or [("Arc", [])], start=1):
        gem_lines = [
            f'        <Gem nameSpec="{active_name}" level="20" quality="0" enabled="true"/>'
        ]
        for sup in supports:
            gem_lines.append(
                f'        <Gem nameSpec="{sup}" level="20" quality="0" enabled="true"/>'
            )
        inc_full = ' includeInFullDPS="true"' if idx == 1 else ""
        skill_blocks.append(
            f'      <Skill enabled="true" slot="" mainActiveSkill="1"{inc_full}>\n'
            + "\n".join(gem_lines)
            + "\n      </Skill>"
        )

    item_blocks: list[str] = []
    slot_blocks: list[str] = []
    for item_id, slot_name, raw_text in items or []:
        item_blocks.append(f'    <Item id="{item_id}">\n{raw_text}\n    </Item>')
        active_attr = ' active="true"' if slot_name.startswith("Charm ") else ""
        slot_blocks.append(f'      <Slot name="{slot_name}" itemId="{item_id}"{active_attr}/>')

    cfg_lines: list[str] = []
    for key, (val_kind, val_str) in (config_inputs or {}).items():
        cfg_lines.append(f'      <Input name="{key}" {val_kind}="{val_str}"/>')
    if custom_mods:
        escaped = (
            custom_mods.replace("&", "&amp;")
            .replace('"', "&quot;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )
        cfg_lines.append(f'      <Input name="customMods" string="{escaped}"/>')

    class_ids: dict[str, tuple[int, int]] = {
        "Ranger": (1, 2),
        "Huntress": (2, 8),
        "Witch": (6, 1),
    }
    cls_id, cls_int_id = class_ids.get(class_name, (6, 1))
    return (
        "<PathOfBuilding2>\n"
        f'  <Build level="{level}" targetVersion="0_1" className="{class_name}" '
        f'ascendClassName="{ascendancy_name}" mainSocketGroup="1"/>\n'
        '  <Tree activeSpec="1">\n'
        f'    <Spec treeVersion="0_5" classId="{cls_id}" ascendClassId="0" '
        f'classInternalId="{cls_int_id}" nodes=""/>\n'
        "  </Tree>\n"
        '  <Skills activeSkillSet="1">\n'
        '    <SkillSet id="1">\n'
        + "\n".join(skill_blocks)
        + "\n    </SkillSet>\n"
        "  </Skills>\n"
        '  <Items activeItemSet="1">\n'
        + "\n".join(item_blocks)
        + '\n    <ItemSet id="1">\n'
        + "\n".join(slot_blocks)
        + "\n    </ItemSet>\n"
        "  </Items>\n"
        '  <Config activeConfigSet="1">\n'
        '    <ConfigSet id="1">\n'
        + "\n".join(cfg_lines)
        + "\n    </ConfigSet>\n"
        "  </Config>\n"
        "</PathOfBuilding2>\n"
    )


@pytest.fixture(scope="module")
def live_bridge() -> Generator[Pob2Bridge, None, None]:
    """Single live LuaJIT bridge for fast deterministic 1.0 overlay verification."""
    bridge = Pob2Bridge(use_daemon=False)
    bridge.set_patch_overlay("off")
    try:
        yield bridge
    finally:
        try:
            bridge.set_patch_overlay("off")
        except Exception:
            pass
        bridge.close()


# ---------------------------------------------------------------------------
# 1. Patch-gating & lifecycle invariants
# ---------------------------------------------------------------------------


def test_patch_overlay_defaults_off_on_0_5_5_and_auto_disables_on_tree_1_0(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("POE2BRAIN_LIVE_PATCH", raising=False)
    monkeypatch.delenv("POE2BRAIN_POB_PATCH_OVERLAY", raising=False)
    assert is_live_patch_1_0_or_newer(live_patch="0.5.5") is False
    assert is_pob2_1_0_calc_drift_active(live_patch="0.5.5", loaded_tree_version="0_5") is False
    assert resolve_default_patch_overlay(loaded_tree_version="0_5") == "off"

    monkeypatch.setenv("POE2BRAIN_LIVE_PATCH", "1.0.0")
    assert is_live_patch_1_0_or_newer() is True
    assert is_pob2_1_0_calc_drift_active(loaded_tree_version="0_5") is True
    assert resolve_default_patch_overlay(loaded_tree_version="0_5") == "1.0"

    # Auto-disables cleanly once upstream PoB2 ships TreeData/1_0
    assert is_pob2_1_0_calc_drift_active(loaded_tree_version="1_0") is False
    assert resolve_default_patch_overlay(loaded_tree_version="1_0") == "off"


def test_lua_1_0_overlay_default_off_and_rpc_toggle(live_bridge: Pob2Bridge) -> None:
    live_bridge.set_patch_overlay("off")
    pong_off = live_bridge.call("ping")
    assert pong_off["patchOverlay"] == "off"

    xml = _minimal_pob_xml(skills=[("Arc", [])])
    live_bridge.call("load_build_xml", {"slot": "ov_ping", "xml": xml})
    sum_off = live_bridge.call("get_build_summary", {"slot": "ov_ping"})
    assert sum_off["patchOverlay"] == "off"

    res_on = live_bridge.set_patch_overlay("1.0")
    assert res_on["patchOverlay"] == "1.0"
    sum_on = live_bridge.call("get_build_summary", {"slot": "ov_ping"})
    assert sum_on["patchOverlay"] == "1.0"

    res_back = live_bridge.set_patch_overlay("off")
    assert res_back["patchOverlay"] == "off"
    assert live_bridge.call("ping")["patchOverlay"] == "off"


# ---------------------------------------------------------------------------
# 2. Live Lua Overlay Mechanics: Withered, Crit Weakness, Local Crit, Charms,
#    Targes, Supports, Radius Jewels, Fox Idol, Socket-Bound Tattoos, Ailments,
#    Exposure, and What-If Scoped Toggle
# ---------------------------------------------------------------------------


def test_lua_1_0_overlay_withered_dot_only_and_withering_disintegration_and_blackflame(
    live_bridge: Pob2Bridge,
) -> None:
    # A. Essence Drain (Chaos Hit + Chaos DoT) + Withering Presence with 10 Withered stacks
    ed_xml = _minimal_pob_xml(
        skills=[("Essence Drain", []), ("Withering Presence", [])],
        config_inputs={
            "multiplierWitheredStackCount": ("number", "10"),
        },
    )
    live_bridge.set_patch_overlay("off")
    live_bridge.call("load_build_xml", {"slot": "ov_ed", "xml": ed_xml})
    s_off = live_bridge.call("get_build_summary", {"slot": "ov_ed"})["stats"]

    live_bridge.set_patch_overlay("1.0")
    live_bridge.call("load_build_xml", {"slot": "ov_ed", "xml": ed_xml})
    s_on = live_bridge.call("get_build_summary", {"slot": "ov_ed"})["stats"]

    assert s_off["TotalDPS"] > 0 and s_on["TotalDPS"] > 0
    # 1.0 strips +50% Chaos Hit taken -> exact 1.50x drop on Hit DPS (both TotalDPS & FullDPS!)
    assert pytest.approx(s_off["TotalDPS"] / s_on["TotalDPS"], rel=1e-3) == 1.50
    assert pytest.approx(s_off["FullDPS"] / s_on["FullDPS"], rel=1e-3) == 1.50
    # Chaos DoT still benefits from +50% DamageTakenOverTime
    assert pytest.approx(s_on["TotalDotDPS"], rel=1e-3) == s_off["TotalDotDPS"]

    # B. Withering Disintegration restores Chaos Hit (+50%) and zeroes all DoT
    wd_xml = _minimal_pob_xml(
        skills=[("Essence Drain", []), ("Withering Presence", [])],
        config_inputs={
            "multiplierWitheredStackCount": ("number", "10"),
        },
        custom_mods="Withering Disintegration",
    )
    live_bridge.call("load_build_xml", {"slot": "ov_ed_wd", "xml": wd_xml})
    s_wd = live_bridge.call("get_build_summary", {"slot": "ov_ed_wd"})["stats"]
    assert pytest.approx(s_wd["TotalDPS"], rel=1e-3) == s_off["TotalDPS"]
    assert float(s_wd.get("TotalDotDPS") or 0.0) == pytest.approx(0.0, abs=1e-6)

    # C. Blackflame ring + Fireball + 10 Withered stacks: Fire Hit +50%, Ignite NOT double-dipped
    fb_no_bf = _minimal_pob_xml(
        skills=[("Fireball", []), ("Withering Presence", [])],
        config_inputs={
            "multiplierWitheredStackCount": ("number", "10"),
            "enemyFireResist": ("number", "0"),
            "enemyChaosResist": ("number", "0"),
        },
    )
    fb_bf = _minimal_pob_xml(
        skills=[("Fireball", []), ("Withering Presence", [])],
        items=[
            (
                1,
                "Ring 1",
                "Rarity: UNIQUE\nBlackflame\nAmethyst Ring\nImplicits: 0\n"
                "Enemies Ignited by you take Chaos Damage instead of Fire Damage from Ignite\n",
            )
        ],
        config_inputs={
            "multiplierWitheredStackCount": ("number", "10"),
            "enemyFireResist": ("number", "0"),
            "enemyChaosResist": ("number", "0"),
        },
    )
    live_bridge.set_patch_overlay("off")
    live_bridge.call("load_build_xml", {"slot": "ov_fb0", "xml": fb_no_bf})
    fb_off = live_bridge.call("get_build_summary", {"slot": "ov_fb0"})["stats"]

    live_bridge.set_patch_overlay("1.0")
    live_bridge.call("load_build_xml", {"slot": "ov_fb0", "xml": fb_no_bf})
    fb_on_nobf = live_bridge.call("get_build_summary", {"slot": "ov_fb0"})["stats"]
    live_bridge.call("load_build_xml", {"slot": "ov_fb1", "xml": fb_bf})
    fb_on_bf = live_bridge.call("get_build_summary", {"slot": "ov_fb1"})["stats"]

    assert pytest.approx(fb_on_nobf["TotalDPS"], rel=1e-3) == fb_off["TotalDPS"]
    assert pytest.approx(fb_on_bf["TotalDPS"] / fb_on_nobf["TotalDPS"], rel=1e-3) == 1.50
    assert pytest.approx(fb_on_bf["IgniteDPS"], rel=1e-3) == fb_on_nobf["IgniteDPS"]
    assert pytest.approx(fb_off["IgniteDuration"], rel=1e-3) == 4.0
    assert pytest.approx(fb_on_nobf["IgniteDuration"], rel=1e-3) == 5.0
    live_bridge.set_patch_overlay("off")


def test_lua_1_0_overlay_critical_weakness_flat_10_cap_and_round_trip(
    live_bridge: Pob2Bridge,
) -> None:
    def _cw_xml(enabled: bool, stacks: int) -> str:
        cfg: dict[str, tuple[str, str]] = {}
        if enabled:
            cfg["conditionEnemyCriticalWeakness"] = ("boolean", "true")
            cfg["enemyCriticalWeaknessStacks"] = ("number", str(stacks))
        return _minimal_pob_xml(
            skills=[("Arc", [])],
            config_inputs=cfg,
            custom_mods="300% increased Critical Hit Chance",
        )

    live_bridge.set_patch_overlay("off")
    live_bridge.call("load_build_xml", {"slot": "ov_cw0", "xml": _cw_xml(False, 0)})
    base = live_bridge.call("get_build_summary", {"slot": "ov_cw0"})["stats"]
    # Arc 9% base * (1 + 300%) = 36%
    assert pytest.approx(base["CritChance"], abs=0.05) == 36.0

    live_bridge.call("load_build_xml", {"slot": "ov_cw20", "xml": _cw_xml(True, 20)})
    off_20 = live_bridge.call("get_build_summary", {"slot": "ov_cw20"})["stats"]
    # Upstream 0.5.5 adds +10% BASE -> (9 + 10) * 4 = 76%
    assert pytest.approx(off_20["CritChance"], abs=0.05) == 76.0

    live_bridge.set_patch_overlay("1.0")
    live_bridge.call("load_build_xml", {"slot": "ov_cw20", "xml": _cw_xml(True, 20)})
    on_20 = live_bridge.call("get_build_summary", {"slot": "ov_cw20"})["stats"]
    # 1.0 caps at 10 stacks = +10% FLAT TOTAL -> 36% + 10% = 46%
    assert pytest.approx(on_20["CritChance"], abs=0.05) == 46.0
    assert on_20["FullDPS"] < off_20["FullDPS"]
    assert on_20["FullDPS"] > base["FullDPS"]

    live_bridge.call("load_build_xml", {"slot": "ov_cw5", "xml": _cw_xml(True, 5)})
    on_5 = live_bridge.call("get_build_summary", {"slot": "ov_cw5"})["stats"]
    assert pytest.approx(on_5["CritChance"], abs=0.05) == 41.0

    # Round-trip restore OFF
    live_bridge.set_patch_overlay("off")
    live_bridge.call("load_build_xml", {"slot": "ov_cw20", "xml": _cw_xml(True, 20)})
    off_20_again = live_bridge.call("get_build_summary", {"slot": "ov_cw20"})["stats"]
    assert pytest.approx(off_20_again["CritChance"], abs=0.05) == 76.0


def test_lua_1_0_local_weapon_inc_crit_native_support_regression(live_bridge: Pob2Bridge) -> None:
    """Verify upstream PoB2 Item.lua natively calculates 1.0 local '% inc Critical Hit Chance'."""
    live_bridge.set_patch_overlay("off")
    bow_base = "Rarity: RARE\nBase Bow\nShortbow\nImplicits: 0\n"
    bow_crit = (
        "Rarity: RARE\nCrit Bow\nShortbow\nImplicits: 0\n"
        "60% increased Critical Hit Chance\n"
    )
    xml_base = _minimal_pob_xml(
        class_name="Ranger",
        skills=[("Lightning Arrow", [])],
        items=[(1, "Weapon 1", bow_base)],
    )
    xml_crit = _minimal_pob_xml(
        class_name="Ranger",
        skills=[("Lightning Arrow", [])],
        items=[(1, "Weapon 1", bow_crit)],
    )
    live_bridge.call("load_build_xml", {"slot": "ov_loc0", "xml": xml_base})
    st0 = live_bridge.call("get_build_summary", {"slot": "ov_loc0"})["stats"]
    live_bridge.call("load_build_xml", {"slot": "ov_loc1", "xml": xml_crit})
    st1 = live_bridge.call("get_build_summary", {"slot": "ov_loc1"})["stats"]
    # Shortbow 5% base * 1.60 = 8% local crit chance
    assert pytest.approx(st1["CritChance"] / st0["CritChance"], rel=1e-2) == 1.60


def test_lua_1_0_overlay_6_charm_slots_and_pragmatism(live_bridge: Pob2Bridge) -> None:
    belt_raw = (
        "Rarity: RARE\nSix Charm Belt\nPlate Belt\nImplicits: 1\n"
        "Has 3 Charm Slots\n+40 to maximum Life\n"
    )
    ruby_charm = "Rarity: NORMAL\nRuby Charm\nImplicits: 0\n"
    sapphire_charm = "Rarity: NORMAL\nSapphire Charm\nImplicits: 0\n"
    topaz_charm = "Rarity: NORMAL\nTopaz Charm\nImplicits: 0\n"
    amethyst_charm = "Rarity: NORMAL\nAmethyst Charm\nImplicits: 0\n"
    charm_xml = _minimal_pob_xml(
        skills=[("Arc", [])],
        items=[
            (1, "Belt", belt_raw),
            (2, "Charm 1", ruby_charm),
            (3, "Charm 2", sapphire_charm),
            (4, "Charm 3", topaz_charm),
            (5, "Charm 4", amethyst_charm),
        ],
        config_inputs={"conditionUsingCharm": ("boolean", "true")},
        custom_mods="+3 Charm Slots",
    )
    live_bridge.set_patch_overlay("off")
    live_bridge.call("load_build_xml", {"slot": "ov_ch", "xml": charm_xml})
    s_off = live_bridge.call("get_build_summary", {"slot": "ov_ch"})["stats"]
    assert int(s_off["CharmLimit"]) == 3
    assert float(s_off["ChaosResist"]) == pytest.approx(0.0, abs=0.5)

    live_bridge.set_patch_overlay("1.0")
    live_bridge.call("load_build_xml", {"slot": "ov_ch", "xml": charm_xml})
    s_on = live_bridge.call("get_build_summary", {"slot": "ov_ch"})["stats"]
    assert int(s_on["CharmLimit"]) == 6
    # Amethyst Charm in Charm 4 (+18% Chaos Res base) now applies under 1.0 overlay!
    assert float(s_on["ChaosResist"]) == pytest.approx(18.0, abs=0.5)

    # Pragmatism disables active charm buffs while keeping passive +17% Chaos Res
    prag_xml = _minimal_pob_xml(
        skills=[("Arc", [])],
        items=[
            (1, "Belt", belt_raw),
            (
                2,
                "Body Armour",
                "Rarity: UNIQUE\nPragmatism\nExplorer Armour\nImplicits: 0\n"
                "+17% to Chaos Resistance\nHas 3 Charm Slots\nCharms cannot be used\n",
            ),
            (3, "Charm 1", ruby_charm),
            (4, "Charm 4", amethyst_charm),
        ],
        config_inputs={"conditionUsingCharm": ("boolean", "true")},
    )
    live_bridge.call("load_build_xml", {"slot": "ov_prag", "xml": prag_xml})
    s_prag = live_bridge.call("get_build_summary", {"slot": "ov_prag"})["stats"]
    # Active Amethyst Charm (+18%) must NOT apply on top of Pragmatism (+17%)
    assert float(s_prag["ChaosResist"]) == pytest.approx(17.0, abs=0.5)
    live_bridge.set_patch_overlay("off")


def test_lua_1_0_overlay_targe_grants_parry_and_restores_raise_shield(
    live_bridge: Pob2Bridge,
) -> None:
    targe_xml = _minimal_pob_xml(
        skills=[("Arc", [])],
        items=[
            (
                1,
                "Weapon 2",
                "Rarity: RARE\nTest Targe\nHardwood Targe\nImplicits: 1\n"
                "Grants Skill: Raise Shield\n+40 to Armour\n",
            )
        ],
    )

    def _granted_names(slot_name: str) -> list[str]:
        s = live_bridge.call("get_build_summary", {"slot": slot_name})
        return [
            str(g.get("mainActiveSkillName") or "")
            for g in (s.get("skills") or {}).get("socketGroups") or []
            if g.get("slot") == "Weapon 2" or g.get("sourceItemName")
        ]

    live_bridge.set_patch_overlay("off")
    live_bridge.call("load_build_xml", {"slot": "ov_targe", "xml": targe_xml})
    assert "Raise Shield" in _granted_names("ov_targe")
    assert "Parry" not in _granted_names("ov_targe")

    live_bridge.set_patch_overlay("1.0")
    live_bridge.call("load_build_xml", {"slot": "ov_targe", "xml": targe_xml})
    assert "Parry" in _granted_names("ov_targe")
    assert "Raise Shield" not in _granted_names("ov_targe")

    live_bridge.set_patch_overlay("off")
    live_bridge.call("load_build_xml", {"slot": "ov_targe", "xml": targe_xml})
    assert "Raise Shield" in _granted_names("ov_targe")


def test_lua_1_0_overlay_removed_supports_and_radius_jewels_and_fox_idol(
    live_bridge: Pob2Bridge,
) -> None:
    # A. list_valid_supports 1.0 exclusion + custom excludeGems
    la_xml = _minimal_pob_xml(
        class_name="Ranger",
        skills=[("Lightning Arrow", [])],
        items=[(1, "Weapon 1", "Rarity: RARE\nTest Bow\nShortbow\nImplicits: 0\n")],
    )
    live_bridge.set_patch_overlay("off")
    live_bridge.call("load_build_xml", {"slot": "ov_sup", "xml": la_xml})
    off_sup = live_bridge.call(
        "list_valid_supports", {"slot": "ov_sup", "groupIndex": 1, "rankByDps": False}
    )
    off_names = {str(r.get("name")) for r in off_sup["supports"]}
    assert "Pinpoint Critical" in off_names
    assert "Bleed I" in off_names
    assert int(off_sup.get("excludedRemoved10Count") or 0) == 0

    # Custom excludeGems works even when overlay is OFF
    custom_exc = live_bridge.call(
        "list_valid_supports",
        {
            "slot": "ov_sup",
            "groupIndex": 1,
            "rankByDps": False,
            "excludeGems": ["Pinpoint Critical"],
        },
    )
    assert "Pinpoint Critical" not in {str(r.get("name")) for r in custom_exc["supports"]}

    live_bridge.set_patch_overlay("1.0")
    on_sup = live_bridge.call(
        "list_valid_supports", {"slot": "ov_sup", "groupIndex": 1, "rankByDps": False}
    )
    on_names = {str(r.get("name")) for r in on_sup["supports"]}
    assert on_sup["patchOverlay"] == "1.0"
    assert int(on_sup["excludedRemoved10Count"]) >= 45
    for removed_gem in (
        "Pinpoint Critical",
        "Bleed I",
        "Poison I",
        "Volatility",
        "Catharsis",
        "Inexorable Critical I",
        "Cold Penetration",
    ):
        assert removed_gem not in on_names

    # B. Radius Jewels: -30% radiusScale + Ancient Potent Liquid Melancholy Large downgrade
    live_bridge.set_patch_overlay("off")
    rj_off = live_bridge.call(
        "rank_radius_jewel_sockets",
        {"slot": "ov_sup", "jewelName": "Controlled Metamorphosis", "topN": 3},
    )
    assert pytest.approx(float(rj_off["radiusScale"]), abs=1e-4) == 1.0

    live_bridge.set_patch_overlay("1.0")
    rj_on = live_bridge.call(
        "rank_radius_jewel_sockets",
        {"slot": "ov_sup", "jewelName": "Controlled Metamorphosis", "topN": 3},
    )
    assert pytest.approx(float(rj_on["radiusScale"]), abs=1e-4) == 0.7

    mel_on = live_bridge.call(
        "rank_radius_jewel_sockets",
        {
            "slot": "ov_sup",
            "jewelName": "Ancient Potent Liquid Melancholy",
            "maxPathDist": 99,
            "topN": 3,
        },
    )
    assert pytest.approx(float(mel_on["radiusScale"]), abs=1e-4) == 0.7
    assert mel_on["jewelName"] == "Ancient Potent Liquid Melancholy"

    # C. Fox Idol Body Armour self-bonded (+5% Quality) stripped ON, active OFF
    # Lightning Conduit scales DPS directly with Gem Quality (+5% Quality OFF -> stripped ON)
    fox_xml = _minimal_pob_xml(
        skills=[("Lightning Conduit", [])],
        items=[
            (
                1,
                "Body Armour",
                "Rarity: RARE\nFox Chest\nHexer's Robe\nSockets: S S\n"
                "Rune: Fox Idol\nImplicits: 0\n+50 to maximum Energy Shield\n",
            )
        ],
    )
    nofox_xml = _minimal_pob_xml(
        skills=[("Lightning Conduit", [])],
        items=[
            (
                1,
                "Body Armour",
                "Rarity: RARE\nPlain Chest\nHexer's Robe\nSockets: S S\n"
                "Implicits: 0\n+50 to maximum Energy Shield\n",
            )
        ],
    )
    live_bridge.set_patch_overlay("off")
    live_bridge.call("load_build_xml", {"slot": "ov_nofox", "xml": nofox_xml})
    plain_dps = live_bridge.call("get_build_summary", {"slot": "ov_nofox"})["stats"]["TotalDPS"]
    live_bridge.call("load_build_xml", {"slot": "ov_fox", "xml": fox_xml})
    fox_off_dps = live_bridge.call("get_build_summary", {"slot": "ov_fox"})["stats"]["TotalDPS"]
    assert fox_off_dps > plain_dps * 1.02

    live_bridge.set_patch_overlay("1.0")
    live_bridge.call("load_build_xml", {"slot": "ov_fox", "xml": fox_xml})
    fox_on_dps = live_bridge.call("get_build_summary", {"slot": "ov_fox"})["stats"]["TotalDPS"]
    assert pytest.approx(fox_on_dps, rel=1e-4) == plain_dps

    # D. Socket-Bound Runes (Aldur's Legacy / Astrid's Creativity) rejected in Tattoo RuneSlots
    tattoo_xml = (
        "<PathOfBuilding2>\n"
        '  <Build level="80" targetVersion="0_1" className="Monk" '
        'ascendClassName="Martial Artist" mainSocketGroup="1"/>\n'
        '  <Tree activeSpec="1">\n'
        '    <Spec treeVersion="0_5" classId="8" ascendClassId="1" '
        'classInternalId="10" ascendancyInternalId="Monk1" nodes="11495,20437,39552"/>\n'
        "  </Tree>\n"
        '  <Skills activeSkillSet="1"><SkillSet id="1">'
        '<Skill enabled="true" includeInFullDPS="true">'
        '<Gem nameSpec="Arc" level="20" quality="0" enabled="true"/>'
        "</Skill></SkillSet></Skills>\n"
        '  <Items activeItemSet="1"><ItemSet id="1">'
        '<RuneSlot slotName="Body Armour Rune #1" runeName="Legacy of Bramblejack"/>'
        "</ItemSet></Items>\n"
        '  <Config activeConfigSet="1"><ConfigSet id="1"/></Config>\n'
        "</PathOfBuilding2>\n"
    )
    live_bridge.set_patch_overlay("1.0")
    live_bridge.call("load_build_xml", {"slot": "ov_tat", "xml": tattoo_xml})
    tat_audit = live_bridge.call("audit_build", {"slot": "ov_tat"})
    unparsed_tat = tat_audit.get("unparsedModifiers") or []
    assert any(
        "socket-bound" in str(u).lower() and "legacy of bramblejack" in str(u).lower()
        for u in unparsed_tat
    )

    # E. optimizers.lua matches both Crystallised Immunities and Crystal Immunities
    from pathlib import Path

    opt_lua = (
        Path(__file__).resolve().parents[1]
        / "src/poe2brain/pob/lua/modules/optimizers.lua"
    ).read_text(encoding="utf-8")
    assert '"Crystallised Immunities"' in opt_lua
    assert '"Crystal Immunities"' in opt_lua
    live_bridge.set_patch_overlay("off")


def test_lua_1_0_overlay_tier2_ailments_and_exposure_and_what_if_scope(
    live_bridge: Pob2Bridge,
) -> None:
    # A. Exposure (-20% -> -30% = exact 1.30 / 1.20 ratio + exact round-trip restore!)
    exp_xml = _minimal_pob_xml(
        skills=[("Arc", ["Lightning Exposure"])],
        config_inputs={"conditionEnemyLightningExposure": ("boolean", "true")},
    )
    live_bridge.set_patch_overlay("off")
    live_bridge.call("load_build_xml", {"slot": "ov_exp", "xml": exp_xml})
    e_off1_st = live_bridge.call("get_build_summary", {"slot": "ov_exp"})["stats"]
    e_off1 = e_off1_st["TotalDPS"]

    live_bridge.set_patch_overlay("1.0")
    live_bridge.call("load_build_xml", {"slot": "ov_exp", "xml": exp_xml})
    e_on_st = live_bridge.call("get_build_summary", {"slot": "ov_exp"})["stats"]
    e_on = e_on_st["TotalDPS"]
    assert pytest.approx(e_on / e_off1, rel=1e-3) == 1.30 / 1.20
    assert pytest.approx(e_on_st["FullDPS"] / e_off1_st["FullDPS"], rel=1e-3) == 1.30 / 1.20

    live_bridge.set_patch_overlay("off")
    live_bridge.call("load_build_xml", {"slot": "ov_exp", "xml": exp_xml})
    e_off2 = live_bridge.call("get_build_summary", {"slot": "ov_exp"})["stats"]["TotalDPS"]
    assert pytest.approx(e_off2, rel=1e-5) == e_off1

    # B. simulate_what_if_fast scoped patchOverlay="1.0" does NOT leak overlay state
    wi = live_bridge.call(
        "simulate_what_if_fast",
        {"slot": "ov_exp", "patchOverlay": "1.0"},
    )
    assert pytest.approx(
        wi["afterStats"]["TotalDPS"] / wi["beforeStats"]["TotalDPS"], rel=1e-3
    ) == (1.30 / 1.20)
    assert live_bridge.call("ping")["patchOverlay"] == "off"

    # C. Poison duration 2s -> 4s
    pois_xml = _minimal_pob_xml(
        class_name="Ranger",
        skills=[("Poisonburst Arrow", [])],
        items=[(1, "Weapon 1", "Rarity: RARE\nTest Bow\nShortbow\nImplicits: 0\n")],
        custom_mods="100% chance to Poison on Hit",
    )
    live_bridge.set_patch_overlay("off")
    live_bridge.call("load_build_xml", {"slot": "ov_pois", "xml": pois_xml})
    p_off = live_bridge.call("get_build_summary", {"slot": "ov_pois"})["stats"]
    live_bridge.set_patch_overlay("1.0")
    live_bridge.call("load_build_xml", {"slot": "ov_pois", "xml": pois_xml})
    p_on = live_bridge.call("get_build_summary", {"slot": "ov_pois"})["stats"]
    assert pytest.approx(p_off["PoisonDuration"], rel=1e-3) == 2.0
    assert pytest.approx(p_on["PoisonDuration"], rel=1e-3) == 4.0

    # D. Bleed magnitude 15% -> 30% & duration 5s -> 8s
    bleed_xml = _minimal_pob_xml(
        class_name="Huntress",
        skills=[("Rake", [])],
        items=[(1, "Weapon 1", "Rarity: RARE\nTest Spear\nHardwood Spear\nImplicits: 0\n")],
        custom_mods="100% chance to inflict Bleeding on Hit",
    )
    live_bridge.set_patch_overlay("off")
    live_bridge.call("load_build_xml", {"slot": "ov_bld", "xml": bleed_xml})
    b_off = live_bridge.call("get_build_summary", {"slot": "ov_bld"})["stats"]
    live_bridge.set_patch_overlay("1.0")
    live_bridge.call("load_build_xml", {"slot": "ov_bld", "xml": bleed_xml})
    b_on = live_bridge.call("get_build_summary", {"slot": "ov_bld"})["stats"]
    assert pytest.approx(b_off["BleedDuration"], rel=1e-3) == 5.0
    assert pytest.approx(b_on["BleedDuration"], rel=1e-3) == 8.0
    assert b_on["BleedDPS"] > b_off["BleedDPS"] * 1.9
    live_bridge.set_patch_overlay("off")


# ---------------------------------------------------------------------------
# 3. Python `pob/` 1.0 Engine Refactor Unit Tests
# ---------------------------------------------------------------------------


def test_audit_1_0_official_names_support_tables_and_uhtred_precision() -> None:
    assert len(_POB2_1_0_REMOVED_SUPPORTS) >= 50
    for expected_removed in (
        "inexorable critical i",
        "inexorable critical ii",
        "cold penetration",
        "fire penetration i",
        "fire penetration ii",
        "lightning penetration",
        "admixture",
        "alignment i",
        "branching fissures i",
        "upwelling i",
        "upwelling ii",
        "pinpoint critical",
        "volatility",
        "catharsis",
    ):
        assert expected_removed in _POB2_1_0_REMOVED_SUPPORTS
    assert "pitiless critical" not in _POB2_1_0_REMOVED_SUPPORTS
    assert any(k == "find weakness" for k, _ in _CONDITIONAL_PADDING_SUPPORTS)

    # Uhtred's Omen must NOT false-positive as Uhtred's Constellation
    base_stats = BuildStats(level=90, main_skill="Arc", active_skills=["Arc"])
    skills_omen = {
        "socketGroups": [
            {
                "enabled": True,
                "gems": [
                    {"name": "Arc", "isSupport": False, "enabled": True},
                    {"name": "Uhtred's Omen", "isSupport": True, "enabled": True},
                ],
            }
        ]
    }
    drifts_omen = _detect_pob2_1_0_calc_drift(
        base_stats,
        skills_omen,
        live_patch="1.0.0",
        loaded_tree_version="0_5",
        lang="en",
    )
    assert not any(w.code == "pob2_1_0_drift_uhtreds" for w in drifts_omen)

    skills_const = {
        "socketGroups": [
            {
                "enabled": True,
                "gems": [
                    {"name": "Arc", "isSupport": False, "enabled": True},
                    {"name": "Uhtred's Constellation", "isSupport": True, "enabled": True},
                    {"name": "Inexorable Critical I", "isSupport": True, "enabled": True},
                ],
            }
        ]
    }
    drifts_const = _detect_pob2_1_0_calc_drift(
        base_stats,
        skills_const,
        live_patch="1.0.0",
        loaded_tree_version="0_5",
        lang="en",
    )
    codes = {w.code for w in drifts_const}
    assert "pob2_1_0_drift_uhtreds" in codes
    assert "pob2_1_0_drift_removed_support" in codes
    assert all(_OFFICIAL_URL in w.reason for w in drifts_const)
    assert all("preliminary" not in w.reason.lower() for w in drifts_const)


def test_audit_1_0_new_drift_rules_and_overlay_modeled_severity() -> None:
    stats = BuildStats(
        level=90,
        class_name="Witch",
        ascendancy_name="Blood Mage",
        main_skill="Essence Drain",
        active_skills=["Essence Drain", "Gas Arrow", "Tame Beast"],
        keystones=["Pain Attunement"],
        total_dps=50000.0,
    )
    cfg_input = {
        "multiplierWitheredStackCount": 10,
        "conditionEnemyCriticalWeakness": True,
        "enemyCriticalWeaknessStacks": 10,
    }
    tree_info = {
        "keystones": [{"name": "Pain Attunement"}],
        "notables": [],
        "ascendancyNodes": [{"name": "Gore Spike"}],
    }
    items = [
        {
            "slot": "Weapon 1",
            "name": "Caster Wand",
            "baseName": "Attuned Wand",
            "type": "Wand",
            "raw": "+4 to Level of all Spell Skills\n80% increased Spell Damage",
        },
        {
            "slot": "Weapon 2",
            "name": "Targe",
            "baseName": "Hardwood Targe",
            "type": "Targe",
            "raw": "Grants Skill: Raise Shield",
        },
        {
            "slot": "Gloves",
            "name": "Crit Gloves",
            "baseName": "Intricate Gloves",
            "type": "Gloves",
            "raw": "+30% to Critical Damage Bonus",
        },
        {
            "slot": "Body Armour",
            "name": "Fox Chest",
            "baseName": "Hexer's Robe",
            "type": "Body Armour",
            "runes": ["Fox Idol"],
            "raw": "Rune: Fox Idol\nSanctified",
        },
    ]
    skills_block = {
        "socketGroups": [
            {
                "enabled": True,
                "gems": [
                    {"name": "Essence Drain", "isSupport": False, "enabled": True},
                    {"name": "Raise Shield", "isSupport": False, "enabled": True},
                ],
            }
        ]
    }

    drifts_off = _detect_pob2_1_0_calc_drift(
        stats,
        skills_block,
        raw_pob_stats={"ChaosHitAverage": 5000.0, "TotalDPS": 50000.0},
        items=items,
        tree_info=tree_info,
        config_input=cfg_input,
        live_patch="1.0.0",
        loaded_tree_version="0_5",
        patch_overlay="off",
        lang="en",
    )
    by_code_off = {w.code: w for w in drifts_off}
    for expected in (
        "pob2_1_0_drift_withered_chaos_hit",
        "pob2_1_0_drift_critical_weakness",
        "pob2_1_0_drift_pain_attunement",
        "pob2_1_0_drift_caster_weapon_prefix",
        "pob2_1_0_drift_glove_crit_swap",
        "pob2_1_0_drift_fox_idol_body",
        "pob2_1_0_drift_sanctification_range",
        "pob2_1_0_drift_round_shield_parry",
        "pob2_1_0_drift_necrotic_poison",
        "pob2_1_0_drift_companion_caps",
        "pob2_1_0_drift_ascendancy_blood_mage",
    ):
        assert expected in by_code_off, f"Missing expected drift warning: {expected}"

    assert by_code_off["pob2_1_0_drift_withered_chaos_hit"].severity == "high"
    assert by_code_off["pob2_1_0_drift_critical_weakness"].severity == "high"
    assert by_code_off["pob2_1_0_drift_fox_idol_body"].severity == "medium"

    # With Lua overlay ON, overlay-modeled rules downgrade to info with modeled tag,
    # while unmodeled Python rules remain high/medium!
    drifts_on = _detect_pob2_1_0_calc_drift(
        stats,
        skills_block,
        raw_pob_stats={"ChaosHitAverage": 5000.0, "TotalDPS": 50000.0},
        items=items,
        tree_info=tree_info,
        config_input=cfg_input,
        live_patch="1.0.0",
        loaded_tree_version="0_5",
        patch_overlay="1.0",
        lang="en",
    )
    by_code_on = {w.code: w for w in drifts_on}
    assert by_code_on["pob2_1_0_drift_withered_chaos_hit"].severity == "info"
    assert (
        "[Modeled by Lua patch_1_0_overlay]"
        in by_code_on["pob2_1_0_drift_withered_chaos_hit"].reason
    )
    assert by_code_on["pob2_1_0_drift_critical_weakness"].severity == "info"
    assert by_code_on["pob2_1_0_drift_fox_idol_body"].severity == "info"
    assert by_code_on["pob2_1_0_drift_caster_weapon_prefix"].severity == "high"
    assert by_code_on["pob2_1_0_drift_ascendancy_blood_mage"].severity == "high"


def test_audit_interlude_quests_gated_under_1_0() -> None:
    unselected = [
        QuestRewardStatus(
            key="quest_interlude_spirit",
            act="Interlude 3",
            area="Qimah",
            source="Qimah Pillar",
            reward="+40 to Spirit",
            kind="fixed",
            selected=False,
        )
    ]

    def _en(en: str, _zh: str) -> str:
        return en

    _, warns_055 = _audit_permanent_campaign_quests(
        sust_stats=BuildStats(level=85, spirit_total=60, spirit_calculated=True),
        char_info={"level": 85},
        items=[],
        unselected_quests=unselected,
        unknown_resists=set(),
        loc=_en,
        is_1_0_drift=False,
    )
    assert any("interlude" in w.lower() or "qimah" in w.lower() for w in warns_055)

    _, warns_10 = _audit_permanent_campaign_quests(
        sust_stats=BuildStats(level=85, spirit_total=60, spirit_calculated=True),
        char_info={"level": 85},
        items=[],
        unselected_quests=unselected,
        unknown_resists=set(),
        loc=_en,
        is_1_0_drift=True,
    )
    assert not any("qimah" in w.lower() or "lythara" in w.lower() for w in warns_10)
    assert any("acts 5–6" in w.lower() for w in warns_10)


def test_hc_audit_1_0_exposure_brass_dome_pain_attunement_pragmatism_ward() -> None:
    stats = BuildStats(
        level=90,
        life=3500.0,
        energy_shield=1500.0,
        fire_resist=75.0,
        cold_resist=75.0,
        lightning_resist=75.0,
        fire_resist_overcap=25.0,
        cold_resist_overcap=25.0,
        lightning_resist_overcap=25.0,
        chaos_resist=60.0,
        phys_max_hit=12000.0,
        keystones=["Pain Attunement"],
        ascendancy_notables=["Sorcery Ward"],
    )
    items = [
        {"slot": "Body Armour", "name": "The Brass Dome", "baseName": "Maji Platemail"},
        {"slot": "Belt", "name": "Pragmatism", "baseName": "Plate Belt"},
        {"slot": "Charm 1", "name": "Staunching Charm", "baseName": "Staunching Charm"},
    ]

    overcap_raw = {
        "FireResistOverCap": 25.0,
        "ColdResistOverCap": 25.0,
        "LightningResistOverCap": 25.0,
    }
    risks_list_055, _, _ = _evaluate_hc_rip_risks(
        stats,
        items=items,
        raw_pob_stats=overcap_raw,
        live_patch="0.5.5",
        loaded_tree_version="0_5",
        lang="en",
    )
    risks_055 = {r.risk_id: r for r in risks_list_055}
    # 25% overcap clears 0.5.5 20% Exposure cleanly
    assert "thin_resist_overcap" not in risks_055
    assert "-5% to -1%" in risks_055["brass_dome_max_res_cap"].summary
    assert "pain_attunement_1_0_enemy_crit_bonus" not in risks_055
    assert "sekhemas_ward_honour_1_0" not in risks_055

    risks_list_10, _, _ = _evaluate_hc_rip_risks(
        stats,
        items=items,
        raw_pob_stats=overcap_raw,
        live_patch="1.0.0",
        loaded_tree_version="0_5",
        patch_overlay="1.0",
        lang="en",
    )
    risks_10 = {r.risk_id: r for r in risks_list_10}
    # 25% overcap FAILS 1.0 30% Exposure!
    assert "thin_resist_overcap" in risks_10
    assert "-30%" in risks_10["thin_resist_overcap"].summary
    assert "-10% to -5%" in risks_10["brass_dome_max_res_cap"].summary
    # The Brass Dome grants crit immunity, so it suppresses Pain Attunement enemy crit risk
    assert "pain_attunement_1_0_enemy_crit_bonus" not in risks_10
    assert "pragmatism_1_0_passive_charms" in risks_10
    assert "sekhemas_ward_honour_1_0" in risks_10

    # Without Brass Dome & Pragmatism, Pain Attunement enemy crit & 6-Charm capacity both fire!
    items_plain = [it for it in items if it["name"] not in ("The Brass Dome", "Pragmatism")]
    risks_list_10_plain, _, _ = _evaluate_hc_rip_risks(
        stats,
        items=items_plain,
        raw_pob_stats=overcap_raw,
        live_patch="1.0.0",
        loaded_tree_version="0_5",
        patch_overlay="1.0",
        lang="en",
    )
    risks_10_plain = {r.risk_id: r for r in risks_list_10_plain}
    assert "pain_attunement_1_0_enemy_crit_bonus" in risks_10_plain
    assert "charm_slots_1_0_capacity" in risks_10_plain
    assert "Rune of Liberation" in risks_10_plain["charm_slots_1_0_capacity"].summary
    assert _OFFICIAL_URL in risks_10_plain["charm_slots_1_0_capacity"].summary


def test_optimizer_1_0_excludes_vision_rune_caps_quipolatl_and_removed_supports(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("POE2BRAIN_LIVE_PATCH", "1.0.0")

    captured: dict[str, Any] = {}

    class _StubBridge:
        request_timeout = 30.0

        def call(self, method: str, params: dict[str, Any] | None = None, **_: Any) -> Any:
            captured[method] = params or {}
            if method == "list_valid_supports":
                return {"supports": [], "socketedGems": [], "count": 0}
            if method == "get_build_summary":
                return {
                    "character": {"level": 90},
                    "stats": {
                        "FireResist": 75.0,
                        "ColdResist": 75.0,
                        "LightningResist": 75.0,
                        "ChaosResist": 65.0,
                        "Life": 3000.0,
                        "EnergyShield": 500.0,
                        "Spirit": 100,
                        "SpiritReserved": 60,
                        "SpiritUnreserved": 40,
                    },
                    "skills": {"socketGroups": []},
                    "tree": {"allocatedCount": 80, "notables": [], "keystones": []},
                    "items": [
                        {
                            "slot": "Weapon 1",
                            "name": "Dual Socket Bow",
                            "baseName": "Shortbow",
                            "type": "Bow",
                            "runeSockets": 2,
                            "runes": ["Greater Iron Rune", "Greater Iron Rune"],
                            "raw": (
                                "Rarity: RARE\nDual Socket Bow\nShortbow\n"
                                "Sockets: S S\nRune: Greater Iron Rune\n"
                                "Rune: Greater Iron Rune\nImplicits: 0\n"
                            ),
                        },
                        {
                            "slot": "Body Armour",
                            "name": "Fox Chest",
                            "baseName": "Hexer's Robe",
                            "type": "Body Armour",
                            "runeSockets": 2,
                            "runes": ["Fox Idol"],
                            "raw": "Rarity: RARE\nFox Chest\nHexer's Robe\nSockets: S S\n"
                            "Rune: Fox Idol\nImplicits: 0\n",
                        },
                    ],
                }
            if method == "diff_items_batch":
                return {
                    "results": [
                        {
                            "ok": True,
                            "id": it["id"],
                            "label": it["label"],
                            "delta": {"EffectiveDPS": 100.0, "TotalEHP": 0.0},
                            "pctChange": {"EffectiveDPS": 2.0, "TotalEHP": 0.0},
                            "after": {},
                        }
                        for it in (params or {}).get("items", [])
                    ]
                }
            if method == "measure_budget_combination":
                return {"stats": {}}
            return {}

    svc = BuildService(bridge=_StubBridge())  # type: ignore[arg-type]

    # 1. rank_support_gems passes 1.0 removed supports as excludeGems
    rank_support_gems(svc, group_index=1)
    exc = set(captured["list_valid_supports"].get("excludeGems") or [])
    assert "pinpoint critical" in exc
    assert "inexorable critical i" in exc
    assert len(exc) >= 50

    # 2. optimize_rune_sockets excludes Greater Vision Rune, caps Quipolatl at 1, warns Fox Idol
    rep = optimize_rune_sockets(svc, equip_slot="Weapon 1", offline_prices=True)
    cand_names = {c.augment_name for c in rep.slot_candidates}
    assert "Greater Vision Rune" not in cand_names
    quip = next(
        (c for c in rep.slot_candidates if c.augment_name == "Soul Core of Quipolatl"),
        None,
    )
    assert quip is not None
    assert quip.sockets_filled == 1
    assert "Limit 1" in quip.effect_summary
    # Confirm batch payload did NOT stack 2x Soul Core of Quipolatl
    quip_batch = next(
        it for it in captured["diff_items_batch"]["items"] if it["id"] == "Soul Core of Quipolatl"
    )
    assert quip_batch["itemText"].count("Rune: Soul Core of Quipolatl") == 1
    assert any("Fox Idol" in n for n in rep.notes)


def test_spirit_1_0_grim_feast_withering_embrace_night_and_duplicate_uniqueness(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert "Grim Feast" not in _AUTO_CANDIDATE_NAMES

    monkeypatch.setenv("POE2BRAIN_LIVE_PATCH", "1.0.0")

    # Withering Presence in 1.0: high value for Ignite/Bleed DoT, very low for Chaos Hit
    ignite_stats = BuildStats(main_skill="Incinerate", active_skills=["Incinerate"])
    ignite_arch = _detect_archetype(ignite_stats, {"socketGroups": []}, [])
    assert ignite_arch["dot"] is True
    sc_dot, _, rat_dot = _score_spirit_skill(
        "Withering Presence",
        cost=30,
        skill_types=["Aura", "Buff"],
        objective="dps",
        archetype=ignite_arch,
        is_equipped=False,
    )

    chaos_hit_stats = BuildStats(main_skill="Hexblast", active_skills=["Hexblast"])
    chaos_hit_arch = _detect_archetype(chaos_hit_stats, {"socketGroups": []}, [])
    assert chaos_hit_arch["chaos"] is True and chaos_hit_arch["dot"] is False
    sc_hit, _, rat_hit = _score_spirit_skill(
        "Withering Presence",
        cost=30,
        skill_types=["Aura", "Buff"],
        objective="dps",
        archetype=chaos_hit_arch,
        is_equipped=False,
    )
    assert sc_dot > sc_hit * 4.0
    assert "ALL DoT" in rat_dot
    assert "DoT-only" in rat_hit

    # Withering Disintegration restores high value for Chaos Hit
    wd_stats = BuildStats(
        main_skill="Hexblast",
        active_skills=["Hexblast"],
        keystones=["Withering Disintegration"],
    )
    wd_arch = _detect_archetype(wd_stats, {"socketGroups": []}, [])
    sc_wd, _, _ = _score_spirit_skill(
        "Withering Presence",
        cost=30,
        skill_types=["Aura", "Buff"],
        objective="dps",
        archetype=wd_arch,
        is_equipped=False,
    )
    assert sc_wd > sc_hit * 4.0

    # Projected Mirage lookup fallback on 0.5.5 SQLite resolves Mirage Archer (60 Spirit)
    from poe2brain.knowledge.db import GamedataDB
    from poe2brain.pob.spirit.optimizer import _SpiritKnowledgeView

    with GamedataDB() as db:
        r_name, r_cost, _ = _lookup_skill_mechanics(_SpiritKnowledgeView(db), "Projected Mirage")
        assert r_cost == 60
        assert r_name in ("Projected Mirage", "Mirage Archer")

    # Embrace the Night short-circuits Spirit knapsack & Spirit-gain recommendations
    class _SpiritStubBridge:
        def __init__(self, summary: dict[str, Any]) -> None:
            self._summary = summary

        def call(self, method: str, params: dict[str, Any] | None = None, **_: Any) -> Any:
            if method == "get_build_summary":
                return self._summary
            return {}

    embrace_summary = {
        "character": {"level": 85},
        "stats": {
            "CalculatedWeaponSet": 1,
            "SpiritCalculated": True,
            "Spirit": 100,
            "SpiritReserved": 30,
            "SpiritUnreserved": 70,
        },
        "skills": {
            "itemTabWeaponSet": 1,
            "socketGroups": [
                {
                    "index": 1,
                    "enabled": True,
                    "mainActiveSkillName": "Ghost Dance",
                    "weaponSet": "Both",
                    "gems": [{"name": "Ghost Dance", "isSupport": False, "enabled": True}],
                }
            ],
            "spiritReservations": [
                {
                    "groupIndex": 1,
                    "skillName": "Ghost Dance",
                    "enabled": True,
                    "weaponSet": "Both",
                    "baseFlat": 30,
                    "reserved": 30,
                }
            ],
        },
        "tree": {
            "allocatedCount": 80,
            "notables": [],
            "keystones": [{"name": "Embrace the Night"}],
            "ascendancyNodes": [],
        },
        "items": [],
        "config": {"unselectedQuestRewards": []},
    }
    svc_embrace = BuildService(bridge=_SpiritStubBridge(embrace_summary))  # type: ignore[arg-type]
    rep_embrace = optimize_spirit_reservations(svc_embrace)
    assert rep_embrace.capacity == 0
    assert rep_embrace.selected_skills == []
    assert any(s.skill_name == "Ghost Dance" for s in rep_embrace.dropped_skills)
    assert rep_embrace.next_breakpoint.kind == "none"
    assert any("Embrace the Night" in n for n in rep_embrace.notes)

    # Duplicate manual + item-granted persistent buff is force-dropped in 1.0 even with spare Spirit
    dup_summary = {
        "character": {"level": 85},
        "stats": {
            "CalculatedWeaponSet": 1,
            "SpiritCalculated": True,
            "Spirit": 160,
            "SpiritReserved": 60,
            "SpiritUnreserved": 100,
        },
        "skills": {
            "itemTabWeaponSet": 1,
            "socketGroups": [
                {
                    "index": 1,
                    "enabled": True,
                    "mainActiveSkillName": "Blink",
                    "weaponSet": "Both",
                    "gems": [{"name": "Blink", "isSupport": False, "enabled": True}],
                },
                {
                    "index": 2,
                    "enabled": True,
                    "mainActiveSkillName": "Blink",
                    "weaponSet": "Both",
                    "gems": [{"name": "Blink", "isSupport": False, "enabled": True}],
                },
            ],
            "spiritReservations": [
                {
                    "groupIndex": 1,
                    "skillName": "Blink",
                    "enabled": True,
                    "weaponSet": "Both",
                    "baseFlat": 0,
                    "reserved": 0,
                    "itemGranted": True,
                    "noReservation": True,
                    "sourceItemName": "Sands of Silk",
                },
                {
                    "groupIndex": 2,
                    "skillName": "Blink",
                    "enabled": True,
                    "weaponSet": "Both",
                    "baseFlat": 60,
                    "reserved": 60,
                },
            ],
        },
        "tree": {"allocatedCount": 80, "notables": [], "keystones": [], "ascendancyNodes": []},
        "items": [],
        "config": {"unselectedQuestRewards": []},
    }
    svc_dup = BuildService(bridge=_SpiritStubBridge(dup_summary))  # type: ignore[arg-type]
    rep_dup = optimize_spirit_reservations(svc_dup)
    assert "Blink" in rep_dup.duplicate_granted_skills
    assert any(s.duplicate_of_item_grant for s in rep_dup.dropped_skills)
    assert not any(s.duplicate_of_item_grant for s in rep_dup.selected_skills)


def test_day0_upgrades_guide_importers_and_fix_gaps_1_0(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # guide_importers: Spirit Walker -> Huntress (fixed bug) + Duelist/Shadow aliases
    assert _FALLBACK_ASCENDANCY_TO_CLASS["spiritwalker"] == ("Huntress", "Spirit Walker")
    assert _FALLBACK_ASCENDANCY_TO_CLASS["theknight"] == ("Duelist", "Knight")
    assert _FALLBACK_ASCENDANCY_TO_CLASS["themasteratarms"] == ("Duelist", "Master-at-Arms")
    assert _FALLBACK_ASCENDANCY_TO_CLASS["theassassin"] == ("Shadow", "Assassin")
    assert _FALLBACK_ASCENDANCY_TO_CLASS["theinfiltrator"] == ("Shadow", "Infiltrator")

    dummy_bases = {
        "wand": "Attuned Wand",
        "staff": "Chiming Staff",
        "focus": "Crystal Focus",
        "es_chest": "Hexer's Robe",
        "es_helm": "Twig Circlet",
        "es_gloves": "Torn Gloves",
        "es_boots": "Straw Sandals",
        "eva_es_chest": "Waxed Jacket",
        "eva_es_helm": "Feathered Tiara",
        "eva_es_gloves": "Gauze Wraps",
        "eva_es_boots": "Laced Boots",
        "arm_chest": "Full Plate",
        "arm_helm": "Rusted Greathelm",
        "arm_gloves": "Stocky Mitts",
        "arm_boots": "Rough Greaves",
        "bow": "Shortbow",
        "warstaff": "Wrapped Quarterstaff",
        "mace1h": "Wooden Club",
        "shield": "Splintered Tower Shield",
        "amulet": "Solar Amulet",
        "ring": "Gold Ring",
        "belt": "Plate Belt",
    }

    # On 0.5.5 default
    monkeypatch.delenv("POE2BRAIN_LIVE_PATCH", raising=False)
    assert _classify_topoff_slot_profile("Weapon 1", "Attuned Wand")[2] == (
        "30% increased Spell Damage"
    )
    _, caster_055, _ = _template_items_and_skill("caster_es_crit", dummy_bases)
    gloves_055 = next(txt for _, sl, txt in caster_055 if sl == "Gloves")
    assert "+30% to Critical Damage Bonus" in gloves_055
    _, atk_055, _ = _template_items_and_skill("attack_eva_crit", dummy_bases, use_bow=True)
    wep_055 = next(txt for _, sl, txt in atk_055 if sl == "Weapon 1")
    assert "+3% to Critical Hit Chance" in wep_055

    # On 1.0.0 live patch
    monkeypatch.setenv("POE2BRAIN_LIVE_PATCH", "1.0.0")
    assert _classify_topoff_slot_profile("Weapon 1", "Attuned Wand")[2] == (
        "50% increased Spell Damage"
    )
    assert _classify_topoff_slot_profile("Weapon 1", "Chiming Staff")[2] == (
        "50% increased Spell Damage"
    )
    _, caster_10, _ = _template_items_and_skill("caster_es_crit", dummy_bases)
    gloves_10 = next(txt for _, sl, txt in caster_10 if sl == "Gloves")
    assert "Critical Damage Bonus" not in gloves_10
    assert "increased Critical Hit Chance" in gloves_10
    _, atk_10, _ = _template_items_and_skill("attack_eva_crit", dummy_bases, use_bow=True)
    wep_10 = next(txt for _, sl, txt in atk_10 if sl == "Weapon 1")
    assert "60% increased Critical Hit Chance" in wep_10
    assert "+3% to Critical Hit Chance" not in wep_10

    # fix_build_gaps skips removed Interlude/Qimah quests under 1.0
    class _FixGapStub:
        def call(self, method: str, params: dict[str, Any] | None = None, **_: Any) -> Any:
            return {
                "character": {"level": 85},
                "stats": {
                    "FireResist": 60.0,
                    "ColdResist": 75.0,
                    "LightningResist": 75.0,
                    "ChaosResist": 65.0,
                    "Str": 150,
                    "Dex": 150,
                    "Int": 150,
                },
                "items": [],
                "skills": {"socketGroups": []},
                "tree": {"allocatedCount": 80, "notables": [], "keystones": []},
                "config": {
                    "unselectedQuestRewards": [
                        {
                            "key": "quest_qimah",
                            "act": "Interlude 2",
                            "area": "Qimah",
                            "source": "Seven Pillars",
                            "reward": "+5% to all Elemental Resistances",
                            "kind": "fixed",
                            "selected": False,
                        }
                    ]
                },
            }

    fg = fix_build_gaps(BuildService(bridge=_FixGapStub()), verify_in_pob=False)  # type: ignore[arg-type]
    assert not any(
        "interlude" in st.action.lower() or "qimah" in st.action.lower() for st in fg.steps
    )
