# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Live PoB2 Lua 1.0 overlay integration tests & Python `pob/` 1.0 engine refactor tests.

Source of truth: Official GGG PoE2 1.0.0 ("Conquerors of Wraeclast") Patch Notes
(https://pathofexile2.com/community/post/683).
"""

from __future__ import annotations

import math
import re
import shutil
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest

from poe2brain.config import get_pob2_paths
from poe2brain.models.builds import BuildStats, QuestRewardStatus
from poe2brain.pob.audit import (
    _CONDITIONAL_PADDING_SUPPORTS,
    _POB2_1_0_REMOVED_SUPPORTS,
    _audit_permanent_campaign_quests,
    _detect_pob2_1_0_calc_drift,
    is_pob2_1_0_calc_drift_active,
)
from poe2brain.pob.bridge import (
    BRIDGE_LUA_PATH,
    Pob2Bridge,
    has_native_pob2_1_0_data,
    resolve_default_patch_overlay,
)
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
    tree_version: str = "0_5",
    weapon_set: int | None = None,
    skills: list[tuple[str, list[str]]] | None = None,
    items: list[tuple[int, str, str]] | None = None,
    config_inputs: dict[str, tuple[str, str]] | None = None,
    custom_mods: str = "",
) -> str:
    """Build a minimal valid PoB2 XML (`0_5` or `1_0`) for live LuaJIT overlay verification."""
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

    class_ids_0_5: dict[str, tuple[int, int]] = {
        "Ranger": (1, 2),
        "Huntress": (2, 8),
        "Witch": (6, 1),
    }
    class_ids_1_0: dict[str, tuple[int, int]] = {
        "Witch": (1, 1),
        "Ranger": (2, 2),
        "Duelist": (3, 3),
        "Shadow": (4, 4),
        "Druid": (10, 11),
    }
    cls_map = class_ids_1_0 if tree_version == "1_0" else class_ids_0_5
    cls_id, cls_int_id = cls_map.get(class_name, (1, 1) if tree_version == "1_0" else (6, 1))
    ws_attr = f' weaponSet="{weapon_set}"' if weapon_set is not None else ""
    return (
        "<PathOfBuilding2>\n"
        f'  <Build level="{level}" targetVersion="0_1" className="{class_name}" '
        f'ascendClassName="{ascendancy_name}" mainSocketGroup="1"/>\n'
        '  <Tree activeSpec="1">\n'
        f'    <Spec treeVersion="{tree_version}" classId="{cls_id}" ascendClassId="0" '
        f'classInternalId="{cls_int_id}" nodes=""/>\n'
        "  </Tree>\n"
        '  <Skills activeSkillSet="1">\n'
        '    <SkillSet id="1">\n'
        + "\n".join(skill_blocks)
        + "\n    </SkillSet>\n"
        "  </Skills>\n"
        '  <Items activeItemSet="1">\n'
        + "\n".join(item_blocks)
        + f'\n    <ItemSet id="1"{ws_attr}>\n'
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
    with Pob2Bridge(use_daemon=False) as bridge:
        yield bridge


@pytest.fixture(scope="module")
def legacy_bridge(tmp_path_factory: pytest.TempPathFactory) -> Generator[Pob2Bridge, None, None]:
    """Exercise the legacy overlay with pre-export markers in an isolated PoB2 runtime."""
    source = get_pob2_paths()
    legacy = get_pob2_paths(tmp_path_factory.mktemp("legacy_pob2"))
    (legacy.src_dir / "Data").mkdir(parents=True)
    legacy.bin_dir.symlink_to(source.bin_dir, target_is_directory=True)
    legacy.runtime_dir.symlink_to(source.runtime_dir, target_is_directory=True)
    for subdir in ("", "Data"):
        for entry in (source.src_dir / subdir).iterdir():
            dest = legacy.src_dir / subdir / entry.name
            if entry.name not in {"Data", "Misc.lua", "Gems.lua"}:
                dest.symlink_to(entry, target_is_directory=entry.is_dir())

    misc = (source.src_dir / "Data/Misc.lua").read_text(encoding="utf-8")
    for key, old_value in (
        ("BasePoisonDuration", 2),
        ("BaseBleedingDuration", 5),
        ("BaseIgniteDuration", 4),
        ("BleedingHitDamagePercentPerMinute", 900),
    ):
        misc = re.sub(rf'\["{key}"\] = \d+', f'["{key}"] = {old_value}', misc)
    misc = misc.replace(
        "inevitableCritDamageBonusPerReroll = -50", "inevitableCritDamageBonusPerReroll = -30"
    )
    misc = misc.replace(
        '["PassiveTreeJewelDistanceMultiplier"] = 0.84',
        '["PassiveTreeJewelDistanceMultiplier"] = 1.2',
    )
    (legacy.src_dir / "Data/Misc.lua").write_text(misc, encoding="utf-8")
    gems = (source.src_dir / "Data/Gems.lua").read_text(encoding="utf-8")
    gems = gems.replace('name = "Shockburst Shards"', 'name = "Galvanic Shards"')
    gems = gems.replace('name = "Surprise Attack"', 'name = "Blind I"')
    (legacy.src_dir / "Data/Gems.lua").write_text(gems, encoding="utf-8")

    assert not has_native_pob2_1_0_data(legacy.src_dir)
    with Pob2Bridge(pob2_dir=legacy.root_dir, use_daemon=False, auto_bootstrap=False) as bridge:
        assert bridge.ping()["hasNative10Data"] is False
        yield bridge


def test_patch_overlay_defaults_follow_data_independently_of_tree(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from poe2brain.knowledge.db import GamedataDB
    from poe2brain.knowledge.mechanics import _load_probe_context

    monkeypatch.delenv("POE2BRAIN_POB_PATCH_OVERLAY", raising=False)
    assert has_native_pob2_1_0_data() is True
    probes = _load_probe_context(GamedataDB(auto_sync=False))
    assert probes.has_native_1_0_data is True
    assert probes.charm_limit_cap == 6
    assert is_pob2_1_0_calc_drift_active(loaded_tree_version="1_0") is False
    for version in ("0_5", "1_0"):
        assert resolve_default_patch_overlay(loaded_tree_version=version) == "off"
        assert (
            resolve_default_patch_overlay(loaded_tree_version=version, has_native_1_0_data=False)
            == "1.0"
        )

    fake_src = tmp_path / "src"
    (fake_src / "Data").mkdir(parents=True)
    assert not has_native_pob2_1_0_data(fake_src)
    (fake_src / "Data" / "Misc.lua").write_text(
        "data.inevitableCritDamageBonusPerReroll = -50\n", encoding="utf-8"
    )
    assert has_native_pob2_1_0_data(fake_src) is True
    assert resolve_default_patch_overlay(loaded_tree_version="1_0", pob2_src_dir=fake_src) == "off"

    fake_gems_src = tmp_path / "src_gems"
    (fake_gems_src / "Data").mkdir(parents=True)
    (fake_gems_src / "Data" / "Misc.lua").write_text(
        "data.inevitableCritDamageBonusPerReroll = -30\n", encoding="utf-8"
    )
    (fake_gems_src / "Data" / "Gems.lua").write_text(
        'name = "Shockburst Shards"\n', encoding="utf-8"
    )
    assert has_native_pob2_1_0_data(fake_gems_src) is True

    for marker in (
        '["BaseIgniteDuration"] = 5',
        '["BasePoisonDuration"] = 4, ["BaseBleedingDuration"] = 8',
    ):
        (fake_src / "Data/Misc.lua").write_text(marker, encoding="utf-8")
        assert has_native_pob2_1_0_data(fake_src)
        assert _load_probe_context(GamedataDB(auto_sync=False), tmp_path).has_native_1_0_data

    # Explicit env override still permits A/B diff mode
    monkeypatch.setenv("POE2BRAIN_POB_PATCH_OVERLAY", "off")
    assert resolve_default_patch_overlay(has_native_1_0_data=False) == "off"


def test_native_1_0_boot_and_import_without_legacy_parser(tmp_path: Path) -> None:
    lua = shutil.copytree(
        BRIDGE_LUA_PATH.parent, tmp_path / "lua", ignore=shutil.ignore_patterns("legacy_mods.lua")
    )
    with Pob2Bridge(bridge_lua_path=lua / BRIDGE_LUA_PATH.name, use_daemon=False) as bridge:
        assert bridge.ping()["hasNative10Data"] is True
        xml = _minimal_pob_xml(tree_version="1_0", skills=[("Fireball", [])])
        bridge.call("load_build_xml", {"slot": "native", "xml": xml})
        result = bridge.set_patch_overlay("1.0", slot="native", force_refresh=True)
        assert result["autoDisabledByNativeData"] is True
        assert result["stats"]["IgniteDuration"] == 5


def test_native_1_0_disables_formula_overlay(live_bridge: Pob2Bridge) -> None:
    ping = live_bridge.ping()
    assert ping["hasNative10Data"] is True
    assert ping["patchOverlay"] == "off"
    for mode in ("1.0", "off"):
        result = live_bridge.set_patch_overlay(mode)
        assert result["requested"] == mode
        assert result["hasNative10Data"] is True
        assert result["autoDisabledByNativeData"] is (mode == "1.0")
        assert result["patchOverlay"] == live_bridge.sync_patch_overlay() == "off"
        xml = _minimal_pob_xml(tree_version="1_0", skills=[("Fireball", [])])
        live_bridge.call("load_build_xml", {"slot": "native", "xml": xml})
        summary = live_bridge.call("get_build_summary", {"slot": "native"})
        assert summary["patchOverlay"] == "off"
        assert summary["stats"]["IgniteDuration"] == 5


def test_native_trap_and_mine_limits(live_bridge: Pob2Bridge) -> None:
    assert BuildStats().active_trap_limit is None
    assert BuildStats().active_mine_limit is None
    xml = _minimal_pob_xml(
        tree_version="1_0",
        custom_mods=(
            "Can have up to 2 additional Traps placed at a time\n"
            "Can have up to 3 additional Remote Mines placed at a time"
        ),
    )
    live_bridge.call("load_build_xml", {"slot": "limits", "xml": xml})
    stats = BuildService(bridge=live_bridge).get_stats(slot="limits")
    assert stats.active_trap_limit == 7 + 2
    assert stats.active_mine_limit == 3
    raw = BuildService(bridge=live_bridge).audit_build(slot="limits").raw_stats
    assert (raw.active_trap_limit, raw.active_mine_limit) == (9, 3)


def test_audit_restores_skill_selections_after_calculation_errors(tmp_path: Path) -> None:
    from poe2brain.pob.bridge import BRIDGE_LUA_PATH

    # Inject errors only in the temporary bridge process, after each selection changes.
    probe = """
ctx.methods.audit_failure_probe = function()
    local build = ctx.build
    local calcs = build.calcsTab.calcs
    local original = calcs.buildOutput
    local input = build.calcsTab.input
    local group = build.skillsTab.socketGroupList[1]
    input.skill_number = nil
    local gem = group.gemList[1]
    local originalSet = gem.statSet
    local groupFailed, partFailed = false, false
    calcs.buildOutput = function(b, mode, ...)
        if mode == "CALCULATOR" and b.mainSocketGroup == 2 then
            groupFailed = true
            error("alternate skill failure")
        elseif mode == "CALCULATOR" and gem.statSet ~= originalSet
            and gem.statSet[gem.skillId] == 1 then
            partFailed = true
            error("part failure")
        end
        return original(b, mode, ...)
    end
    ctx.methods.audit_build({slot = "main"})
    calcs.buildOutput = original
    return {
        groupFailed = groupFailed, partFailed = partFailed,
        main = build.mainSocketGroup, numberRestored = input.skill_number == nil,
        partRestored = gem.statSet == originalSet,
    }
end
"""
    (tmp_path / "modules").symlink_to(BRIDGE_LUA_PATH.parent / "modules", target_is_directory=True)
    script = tmp_path / "probe.lua"
    script.write_text(
        BRIDGE_LUA_PATH.read_text(encoding="utf-8").replace(
            "ctx.runRpcLoop()", probe + "ctx.runRpcLoop()"
        ),
        encoding="utf-8",
    )
    xml = _minimal_pob_xml(tree_version="1_0", skills=[("Arc", []), ("Fireball", [])])
    with Pob2Bridge(use_daemon=False, bridge_lua_path=script) as bridge:
        bridge.call("load_build_xml", {"xml": xml})
        assert bridge.call("audit_failure_probe", {}) == {
            "groupFailed": True,
            "partFailed": True,
            "main": 1,
            "numberRestored": True,
            "partRestored": True,
        }


def test_lua_1_0_overlay_default_on_and_rpc_toggle(legacy_bridge: Pob2Bridge) -> None:
    # Boots directly into "1.0" ON without needing an explicit set_patch_overlay call
    pong_default = legacy_bridge.call("ping")
    assert pong_default["patchOverlay"] == "1.0"

    xml = _minimal_pob_xml(skills=[("Arc", [])])
    legacy_bridge.call("load_build_xml", {"slot": "ov_ping", "xml": xml})
    sum_default = legacy_bridge.call("get_build_summary", {"slot": "ov_ping"})
    assert sum_default["patchOverlay"] == "1.0"

    # Explicit set_patch_overlay("off") remains callable for A/B diff tests
    res_off = legacy_bridge.set_patch_overlay("off")
    assert res_off["patchOverlay"] == "off"
    sum_off = legacy_bridge.call("get_build_summary", {"slot": "ov_ping"})
    assert sum_off["patchOverlay"] == "off"

    res_back = legacy_bridge.set_patch_overlay("1.0")
    assert res_back["patchOverlay"] == "1.0"
    assert legacy_bridge.call("ping")["patchOverlay"] == "1.0"


def test_lua_1_0_overlay_withered_dot_only_and_withering_disintegration_and_blackflame(
    legacy_bridge: Pob2Bridge,
) -> None:
    # A. Essence Drain (Chaos Hit + Chaos DoT) + Withering Presence with 10 Withered stacks
    ed_xml = _minimal_pob_xml(
        skills=[("Essence Drain", []), ("Withering Presence", [])],
        config_inputs={
            "multiplierWitheredStackCount": ("number", "10"),
        },
    )
    legacy_bridge.set_patch_overlay("off")
    legacy_bridge.call("load_build_xml", {"slot": "ov_ed", "xml": ed_xml})
    s_off = legacy_bridge.call("get_build_summary", {"slot": "ov_ed"})["stats"]

    legacy_bridge.set_patch_overlay("1.0")
    legacy_bridge.call("load_build_xml", {"slot": "ov_ed", "xml": ed_xml})
    s_on = legacy_bridge.call("get_build_summary", {"slot": "ov_ed"})["stats"]

    assert s_off["TotalDPS"] > 0 and s_on["TotalDPS"] > 0
    # Pre-2026-12 PoB2 0.5.5 applied +50% Chaos Hit taken (1.50x drop when overlay turns ON);
    # newer upstream PoB2 already migrated Withered to DoT-only (1.00x ratio, zero double-strip).
    ratio_off_on = s_off["TotalDPS"] / s_on["TotalDPS"]
    assert ratio_off_on == pytest.approx(1.50, rel=1e-3) or ratio_off_on == pytest.approx(
        1.0, rel=1e-3
    )
    assert pytest.approx(s_on["TotalDotDPS"], rel=1e-3) == s_off["TotalDotDPS"]

    # B. Withering Disintegration restores Chaos Hit (+50% over s_on) and zeroes all DoT
    wd_xml = _minimal_pob_xml(
        skills=[("Essence Drain", []), ("Withering Presence", [])],
        config_inputs={
            "multiplierWitheredStackCount": ("number", "10"),
        },
        custom_mods=(
            "Withered you inflict also increases Chaos Hit Damage Taken\n"
            "You deal no Damage over Time"
        ),
    )
    legacy_bridge.call("load_build_xml", {"slot": "ov_ed_wd", "xml": wd_xml})
    s_wd = legacy_bridge.call("get_build_summary", {"slot": "ov_ed_wd"})["stats"]
    assert pytest.approx(s_wd["TotalDPS"] / s_on["TotalDPS"], rel=1e-3) == 1.50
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
    legacy_bridge.set_patch_overlay("off")
    legacy_bridge.call("load_build_xml", {"slot": "ov_fb0", "xml": fb_no_bf})
    fb_off = legacy_bridge.call("get_build_summary", {"slot": "ov_fb0"})["stats"]

    legacy_bridge.set_patch_overlay("1.0")
    legacy_bridge.call("load_build_xml", {"slot": "ov_fb0", "xml": fb_no_bf})
    fb_on_nobf = legacy_bridge.call("get_build_summary", {"slot": "ov_fb0"})["stats"]
    legacy_bridge.call("load_build_xml", {"slot": "ov_fb1", "xml": fb_bf})
    fb_on_bf = legacy_bridge.call("get_build_summary", {"slot": "ov_fb1"})["stats"]

    assert pytest.approx(fb_on_nobf["TotalDPS"], rel=1e-3) == fb_off["TotalDPS"]
    assert pytest.approx(fb_on_bf["TotalDPS"] / fb_on_nobf["TotalDPS"], rel=1e-3) == 1.50
    assert pytest.approx(fb_on_bf["IgniteDPS"], rel=1e-3) == fb_on_nobf["IgniteDPS"]
    assert pytest.approx(fb_off["IgniteDuration"], rel=1e-3) == 4.0
    assert pytest.approx(fb_on_nobf["IgniteDuration"], rel=1e-3) == 5.0
    legacy_bridge.set_patch_overlay("1.0")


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
    # Pre-2026-12 PoB2 0.5.5 added +10% BASE -> 76%; newer PoB2 already caps at +10% FLAT -> 46%.
    upstream_already_1_0_cw = abs(off_20["CritChance"] - 46.0) < 0.05
    if not upstream_already_1_0_cw:
        assert pytest.approx(off_20["CritChance"], abs=0.05) == 76.0

    live_bridge.set_patch_overlay("1.0")
    live_bridge.call("load_build_xml", {"slot": "ov_cw20", "xml": _cw_xml(True, 20)})
    on_20 = live_bridge.call("get_build_summary", {"slot": "ov_cw20"})["stats"]
    # 1.0 caps at 10 stacks = +10% FLAT TOTAL -> 36% + 10% = 46% (never double-divided!)
    assert pytest.approx(on_20["CritChance"], abs=0.05) == 46.0
    if not upstream_already_1_0_cw:
        assert on_20["FullDPS"] < off_20["FullDPS"]
    assert on_20["FullDPS"] > base["FullDPS"]

    live_bridge.call("load_build_xml", {"slot": "ov_cw5", "xml": _cw_xml(True, 5)})
    on_5 = live_bridge.call("get_build_summary", {"slot": "ov_cw5"})["stats"]
    assert pytest.approx(on_5["CritChance"], abs=0.05) == 41.0

    # Round-trip restore OFF then back to native 1.0
    live_bridge.set_patch_overlay("off")
    live_bridge.call("load_build_xml", {"slot": "ov_cw20", "xml": _cw_xml(True, 20)})
    off_20_again = live_bridge.call("get_build_summary", {"slot": "ov_cw20"})["stats"]
    assert pytest.approx(off_20_again["CritChance"], abs=0.05) == off_20["CritChance"]
    live_bridge.set_patch_overlay("1.0")


def test_lua_1_0_local_weapon_inc_crit_native_support_regression(live_bridge: Pob2Bridge) -> None:
    """Verify upstream PoB2 Item.lua natively calculates 1.0 local '% inc Critical Hit Chance'."""
    live_bridge.set_patch_overlay("1.0")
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


@pytest.mark.parametrize("runtime", ["live_bridge", "legacy_bridge"])
def test_lua_1_0_overlay_6_charm_slots_and_pragmatism(
    request: pytest.FixtureRequest,
    runtime: str,
) -> None:
    live_bridge = request.getfixturevalue(runtime)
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
            (5, "Charm 4", "Rarity: NORMAL\nSilver Charm\nImplicits: 0\n"),
            (6, "Charm 5", "Rarity: NORMAL\nGolden Charm\nImplicits: 0\n"),
            (7, "Charm 6", amethyst_charm),
        ],
        config_inputs={"conditionUsingCharm": ("boolean", "true")},
        custom_mods="+3 Charm Slots",
    )
    live_bridge.set_patch_overlay("off")
    live_bridge.call("load_build_xml", {"slot": "ov_ch", "xml": charm_xml})
    s_off = live_bridge.call("get_build_summary", {"slot": "ov_ch"})["stats"]
    assert int(s_off["CharmLimit"]) == 6
    assert float(s_off["ChaosResist"]) == pytest.approx(18, abs=0.5)

    live_bridge.set_patch_overlay("1.0")
    live_bridge.call("load_build_xml", {"slot": "ov_ch", "xml": charm_xml})
    s_on = live_bridge.call("get_build_summary", {"slot": "ov_ch"})["stats"]
    assert int(s_on["CharmLimit"]) == 6
    # Amethyst Charm in Charm 6 (+18% Chaos Res base) now applies under 1.0 overlay!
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
    live_bridge.set_patch_overlay("1.0")


def test_lua_1_0_overlay_targe_grants_parry_and_restores_raise_shield(
    legacy_bridge: Pob2Bridge,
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
        s = legacy_bridge.call("get_build_summary", {"slot": slot_name})
        return [
            str(g.get("mainActiveSkillName") or "")
            for g in (s.get("skills") or {}).get("socketGroups") or []
            if g.get("slot") == "Weapon 2" or g.get("sourceItemName")
        ]

    legacy_bridge.set_patch_overlay("off")
    legacy_bridge.call("load_build_xml", {"slot": "ov_targe", "xml": targe_xml})
    assert "Raise Shield" in _granted_names("ov_targe")
    assert "Parry" not in _granted_names("ov_targe")

    legacy_bridge.set_patch_overlay("1.0")
    legacy_bridge.call("load_build_xml", {"slot": "ov_targe", "xml": targe_xml})
    assert "Parry" in _granted_names("ov_targe")
    assert "Raise Shield" not in _granted_names("ov_targe")

    legacy_bridge.set_patch_overlay("off")
    legacy_bridge.call("load_build_xml", {"slot": "ov_targe", "xml": targe_xml})
    assert "Raise Shield" in _granted_names("ov_targe")
    legacy_bridge.set_patch_overlay("1.0")


def test_lua_1_0_overlay_removed_supports_and_radius_jewels_and_fox_idol(
    legacy_bridge: Pob2Bridge,
) -> None:
    # A. list_valid_supports 1.0 exclusion + custom excludeGems
    la_xml = _minimal_pob_xml(
        class_name="Ranger",
        skills=[("Lightning Arrow", [])],
        items=[(1, "Weapon 1", "Rarity: RARE\nTest Bow\nShortbow\nImplicits: 0\n")],
    )
    legacy_bridge.set_patch_overlay("off")
    legacy_bridge.call("load_build_xml", {"slot": "ov_sup", "xml": la_xml})
    off_sup = legacy_bridge.call(
        "list_valid_supports", {"slot": "ov_sup", "groupIndex": 1, "rankByDps": False}
    )
    off_names = {str(r.get("name")) for r in off_sup["supports"]}
    assert "Heavy Projectiles I" in off_names
    assert "Pinpoint Critical" not in off_names
    assert int(off_sup.get("excludedRemoved10Count") or 0) == 0

    # Custom excludeGems works even when overlay is OFF
    custom_exc = legacy_bridge.call(
        "list_valid_supports",
        {
            "slot": "ov_sup",
            "groupIndex": 1,
            "rankByDps": False,
            "excludeGems": ["Heavy Projectiles I"],
        },
    )
    assert "Heavy Projectiles I" not in {str(r.get("name")) for r in custom_exc["supports"]}

    legacy_bridge.set_patch_overlay("1.0")
    on_sup = legacy_bridge.call(
        "list_valid_supports", {"slot": "ov_sup", "groupIndex": 1, "rankByDps": False}
    )
    on_names = {str(r.get("name")) for r in on_sup["supports"]}
    assert on_sup["patchOverlay"] == "1.0"
    # PoB2 #2778 removed Catharsis from the source catalog itself.
    assert "Catharsis" not in off_names
    assert int(on_sup["excludedRemoved10Count"]) == 41
    assert off_names - on_names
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
    legacy_bridge.set_patch_overlay("off")
    rj_off = legacy_bridge.call(
        "rank_radius_jewel_sockets",
        {"slot": "ov_sup", "jewelName": "Controlled Metamorphosis", "topN": 3},
    )
    assert pytest.approx(float(rj_off["radiusScale"]), abs=1e-4) == 1.0

    legacy_bridge.set_patch_overlay("1.0")
    rj_on = legacy_bridge.call(
        "rank_radius_jewel_sockets",
        {"slot": "ov_sup", "jewelName": "Controlled Metamorphosis", "topN": 3},
    )
    assert pytest.approx(float(rj_on["radiusScale"]), abs=1e-4) == 0.7

    mel_on = legacy_bridge.call(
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

    # C. The legacy fixture still uses PoB2 #2827's Item.lua and ModParser.lua.
    def idol_stats(*idols: str) -> dict[str, Any]:
        runes = "".join(f"Rune: {idol}\n" for idol in idols)
        chest = f"Rarity: RARE\nFox Chest\nHexer's Robe\nSockets: S S\n{runes}Implicits: 0\n"
        xml = _minimal_pob_xml(
            skills=[("Lightning Conduit", [])], items=[(1, "Body Armour", chest)]
        )
        legacy_bridge.call("load_build_xml", {"slot": "ov_fox", "xml": xml})
        return legacy_bridge.call("get_build_summary", {"slot": "ov_fox"})["stats"]

    for mode in ("off", "1.0"):
        legacy_bridge.set_patch_overlay(mode)
        plain = idol_stats()
        fox = idol_stats("Fox Idol")
        hawk = idol_stats("Hawk Idol")
        both = idol_stats("Fox Idol", "Hawk Idol")
        assert plain["TotalDPS"] > 0
        assert fox["TotalDPS"] == both["TotalDPS"] == plain["TotalDPS"]
        assert hawk["ColdResist"] == plain["ColdResist"]
        assert both["ColdResist"] == plain["ColdResist"] + 12

    # D. A socket-bound rune imported as a Chakra item must be reported as unplaced.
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
        '  <Items activeItemSet="1"><Item id="1">Legacy of Bramblejack</Item>'
        '<ItemSet id="1"><Slot name="Chakra" itemId="1"/>'
        "</ItemSet></Items>\n"
        '  <Config activeConfigSet="1"><ConfigSet id="1"/></Config>\n'
        "</PathOfBuilding2>\n"
    )
    legacy_bridge.set_patch_overlay("1.0")
    legacy_bridge.call("load_build_xml", {"slot": "ov_tat", "xml": tattoo_xml})
    tat_audit = legacy_bridge.call("audit_build", {"slot": "ov_tat"})
    unparsed_tat = tat_audit.get("unparsedModifiers") or []
    assert any(
        u["source"] == "Chakra" and u["line"] == "Legacy of Bramblejack"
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
    legacy_bridge.set_patch_overlay("1.0")


def test_fox_idol_bonded_quality_in_charge_audit(live_bridge: Pob2Bridge) -> None:
    # Exported rune text lists +5% even when inactive. With Wisdom of the Maji,
    # Barrage's alternate quality gives floor(5 * 0.5) = 2% charge retention.
    chest = (
        "Rarity: RARE\nFox Chest\nHexer's Robe\nSockets: S\nRune: Fox Idol\nImplicits: 2\n"
        "{enchant}{rune}Bonded: +5% to Quality of all Skills\n"
        "{enchant}{rune}Other Idols socketed in this item gain the benefits "
        "of their Bonded modifiers\n"
    )
    for maji, retention, suspect in ((False, 98, True), (True, 98, False), (True, 97, True)):
        xml = _minimal_pob_xml_with_nodes(
            tree_version="1_0",
            class_name="Druid",
            ascendancy_name="Shaman",
            nodes=[35535, 33824, 42253] if maji else [35535],
            skills=[("Barrage", [])],
            items=[
                (1, "Body Armour", chest + f"{retention}% chance to not remove Charges\n"),
                (2, "Weapon 1", "Rarity: RARE\nTest Bow\nShortbow\nImplicits: 0\n"),
            ],
            custom_mods="Gem Quality grants Socketed Skills an additional effect",
            config_inputs={"useFrenzyCharges": ("boolean", "true")},
        ).replace('ascendClassId="0"', 'ascendClassId="2"')
        live_bridge.call("load_build_xml", {"slot": "fox_audit", "xml": xml})
        audit = live_bridge.call("audit_build", {"slot": "fox_audit"})
        assert ("useFrenzyCharges" in {c["key"] for c in audit["culprits"]}) is suspect


def test_lua_1_0_overlay_tier2_ailments_and_exposure_and_what_if_scope(
    legacy_bridge: Pob2Bridge,
) -> None:
    # A. PoB2 now applies 30% Exposure natively, even with legacy gem data.
    exp_xml = _minimal_pob_xml(
        skills=[("Arc", ["Lightning Exposure"])],
        config_inputs={"conditionEnemyLightningExposure": ("boolean", "true")},
    )
    legacy_bridge.set_patch_overlay("off")
    legacy_bridge.call("load_build_xml", {"slot": "ov_exp", "xml": exp_xml})
    e_off1_st = legacy_bridge.call("get_build_summary", {"slot": "ov_exp"})["stats"]
    e_off1 = e_off1_st["TotalDPS"]

    legacy_bridge.set_patch_overlay("1.0")
    legacy_bridge.call("load_build_xml", {"slot": "ov_exp", "xml": exp_xml})
    e_on_st = legacy_bridge.call("get_build_summary", {"slot": "ov_exp"})["stats"]
    e_on = e_on_st["TotalDPS"]
    assert pytest.approx(e_on / e_off1, rel=1e-3) == 1.0
    assert pytest.approx(e_on_st["FullDPS"] / e_off1_st["FullDPS"], rel=1e-3) == 1.0

    legacy_bridge.set_patch_overlay("off")
    legacy_bridge.call("load_build_xml", {"slot": "ov_exp", "xml": exp_xml})
    e_off2 = legacy_bridge.call("get_build_summary", {"slot": "ov_exp"})["stats"]["TotalDPS"]
    assert pytest.approx(e_off2, rel=1e-5) == e_off1

    # B. The scoped patchOverlay="off" must restore the active formula overlay.
    legacy_bridge.set_patch_overlay("1.0")
    legacy_bridge.call("load_build_xml", {"slot": "ov_exp", "xml": exp_xml})
    wi = legacy_bridge.call(
        "simulate_what_if_fast",
        {"slot": "ov_exp", "patchOverlay": "off"},
    )
    assert pytest.approx(
        wi["beforeStats"]["TotalDPS"] / wi["afterStats"]["TotalDPS"], rel=1e-3
    ) == (1.0)
    assert legacy_bridge.call("ping")["patchOverlay"] == "1.0"

    # C. Poison duration 2s -> 4s
    pois_xml = _minimal_pob_xml(
        class_name="Ranger",
        skills=[("Poisonburst Arrow", [])],
        items=[(1, "Weapon 1", "Rarity: RARE\nTest Bow\nShortbow\nImplicits: 0\n")],
        custom_mods="100% chance to Poison on Hit",
    )
    legacy_bridge.set_patch_overlay("off")
    legacy_bridge.call("load_build_xml", {"slot": "ov_pois", "xml": pois_xml})
    p_off = legacy_bridge.call("get_build_summary", {"slot": "ov_pois"})["stats"]
    legacy_bridge.set_patch_overlay("1.0")
    legacy_bridge.call("load_build_xml", {"slot": "ov_pois", "xml": pois_xml})
    p_on = legacy_bridge.call("get_build_summary", {"slot": "ov_pois"})["stats"]
    assert pytest.approx(p_off["PoisonDuration"], rel=1e-3) == 2.0
    assert pytest.approx(p_on["PoisonDuration"], rel=1e-3) == 4.0

    # D. Bleed magnitude 15% -> 30% & duration 5s -> 8s
    bleed_xml = _minimal_pob_xml(
        class_name="Huntress",
        skills=[("Rake", [])],
        items=[(1, "Weapon 1", "Rarity: RARE\nTest Spear\nHardwood Spear\nImplicits: 0\n")],
        custom_mods="100% chance to inflict Bleeding on Hit",
    )
    legacy_bridge.set_patch_overlay("off")
    legacy_bridge.call("load_build_xml", {"slot": "ov_bld", "xml": bleed_xml})
    b_off = legacy_bridge.call("get_build_summary", {"slot": "ov_bld"})["stats"]
    legacy_bridge.set_patch_overlay("1.0")
    legacy_bridge.call("load_build_xml", {"slot": "ov_bld", "xml": bleed_xml})
    b_on = legacy_bridge.call("get_build_summary", {"slot": "ov_bld"})["stats"]
    assert pytest.approx(b_off["BleedDuration"], rel=1e-3) == 5.0
    assert pytest.approx(b_on["BleedDuration"], rel=1e-3) == 8.0
    assert b_on["BleedDPS"] > b_off["BleedDPS"] * 1.9
    legacy_bridge.set_patch_overlay("1.0")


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

    # Default patch_overlay="1.0" downgrades overlay-modeled rules to info with modeled tag,
    # while unmodeled Python rules remain high/medium!
    drifts_on = _detect_pob2_1_0_calc_drift(
        stats,
        skills_block,
        raw_pob_stats={"ChaosHitAverage": 5000.0, "TotalDPS": 50000.0},
        items=items,
        tree_info=tree_info,
        config_input=cfg_input,
        loaded_tree_version="0_5",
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


def test_audit_skips_qimah_but_keeps_lythara_spirit_quest() -> None:
    unselected = [
        QuestRewardStatus(
            key="quest_qimah",
            act="Interlude 2",
            area="Qimah",
            source="Seven Pillars",
            reward="+5% to all Elemental Resistances",
            kind="fixed",
            selected=False,
        ),
        QuestRewardStatus(
            key="questInterlude 3Kriar VillageLythara",
            act="Interlude 3",
            area="Kriar Village",
            source="Lythara",
            reward="+40 to Spirit",
            kind="fixed",
            selected=False,
        ),
    ]

    def _en(en: str, _zh: str) -> str:
        return en

    _, warns_10 = _audit_permanent_campaign_quests(
        sust_stats=BuildStats(level=85, spirit_total=60, spirit_calculated=True),
        char_info={"level": 85},
        items=[],
        unselected_quests=unselected,
        unknown_resists=set(),
        loc=_en,
    )
    assert not any("qimah" in w.lower() for w in warns_10)
    assert any("lythara" in w.lower() and "+40 to spirit" in w.lower() for w in warns_10)


def test_hc_audit_1_0_exposure_brass_dome_pain_attunement_pragmatism_ward() -> None:
    stats = BuildStats(
        level=90,
        life=3500.0,
        life_unreserved=3500.0,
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
    risks_list_10, _, _ = _evaluate_hc_rip_risks(
        stats,
        items=items,
        raw_pob_stats=overcap_raw,
        loaded_tree_version="0_5",
        lang="en",
    )
    risks_10 = {r.risk_id: r for r in risks_list_10}
    # 25% overcap FAILS native 1.0 30% Exposure unconditionally!
    assert "thin_resist_overcap" in risks_10
    assert "-30%" in risks_10["thin_resist_overcap"].summary
    assert "-10% to -5%" in risks_10["brass_dome_max_res_cap"].summary
    # The Brass Dome grants crit immunity, so it suppresses Pain Attunement enemy crit risk
    assert "pain_attunement_1_0_enemy_crit_bonus" not in risks_10
    assert "pragmatism_1_0_passive_charms" in risks_10
    assert "sekhemas_ward_honour_1_0" in risks_10
    assert "corrupted_blood_1_0_burst_doubler" in risks_10

    # Without Brass Dome & Pragmatism, Pain Attunement enemy crit & 6-Charm capacity both fire,
    # and permanent 1.0 HC rules remain active even on a future 1_0 PoB2 tree!
    items_plain = [it for it in items if it["name"] not in ("The Brass Dome", "Pragmatism")]
    risks_list_10_plain, _, _ = _evaluate_hc_rip_risks(
        stats,
        items=items_plain,
        raw_pob_stats=overcap_raw,
        loaded_tree_version="1_0",
        lang="en",
    )
    risks_10_plain = {r.risk_id: r for r in risks_list_10_plain}
    assert "thin_resist_overcap" in risks_10_plain
    assert "corrupted_blood_1_0_burst_doubler" in risks_10_plain
    assert "pain_attunement_1_0_enemy_crit_bonus" in risks_10_plain
    assert "charm_slots_1_0_capacity" in risks_10_plain
    assert "Rune of Liberation" in risks_10_plain["charm_slots_1_0_capacity"].summary
    assert _OFFICIAL_URL in risks_10_plain["charm_slots_1_0_capacity"].summary


def test_optimizer_1_0_excludes_vision_rune_caps_quipolatl_and_removed_supports() -> None:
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
    report = rank_support_gems(svc, group_index=1, check_support="Escalating Poison")
    assert any("single-stack" in w and "stack count" in w for w in report.warnings)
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


def test_spirit_1_0_grim_feast_withering_embrace_night_and_duplicate_uniqueness() -> None:
    assert "Grim Feast" not in _AUTO_CANDIDATE_NAMES

    # Withering Presence in native 1.0: high value for Ignite/Bleed DoT, very low for Chaos Hit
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

    # Palm of the Dreamer reduces ONLY local Shrine Sceptre base Spirit (-100),
    # leaving Campaign (+100) and other gear Spirit intact (NOT global 0 like Embrace the Night).
    palm_summary_on = {
        **embrace_summary,
        "patchOverlay": "1.0",
        "tree": {"allocatedCount": 80, "notables": [], "keystones": [], "ascendancyNodes": []},
        "items": [{"slot": "Weapon 2", "name": "Palm of the Dreamer", "baseName": "Sceptre"}],
    }
    rep_palm_on = optimize_spirit_reservations(
        BuildService(bridge=_SpiritStubBridge(palm_summary_on))  # type: ignore[arg-type]
    )
    assert rep_palm_on.capacity == 100
    assert any(s.skill_name == "Ghost Dance" for s in rep_palm_on.selected_skills)
    assert any("Palm of the Dreamer" in n and "local" in n.lower() for n in rep_palm_on.notes)

    # When Lua overlay is OFF (Spirit=200 = 100 campaign + 100 Sceptre), deduct local -100/-50 only
    palm_summary_off = {
        **palm_summary_on,
        "patchOverlay": "off",
        "stats": {
            **embrace_summary["stats"],
            "Spirit": 200,
            "SpiritReserved": 30,
            "SpiritUnreserved": 170,
        },
    }
    rep_palm_off = optimize_spirit_reservations(
        BuildService(bridge=_SpiritStubBridge(palm_summary_off))  # type: ignore[arg-type]
    )
    assert rep_palm_off.capacity == 100

    sacred_flame_off = {
        **palm_summary_off,
        "items": [{"slot": "Weapon 2", "name": "Sacred Flame", "baseName": "Shrine Sceptre"}],
    }
    rep_sf_off = optimize_spirit_reservations(
        BuildService(bridge=_SpiritStubBridge(sacred_flame_off))  # type: ignore[arg-type]
    )
    assert rep_sf_off.capacity == 150

    # Purity Sceptre support-Spirit bugfix: Vitality I (+20) linked to Purity of Fire is counted
    # even when pre-1.0 / overlay-OFF PoB2 reported 0 support reservation on Purity.
    purity_summary = {
        "patchOverlay": "off",
        "character": {"level": 85},
        "stats": {
            "CalculatedWeaponSet": 1,
            "SpiritCalculated": True,
            "Spirit": 100,
            "SpiritReserved": 30,
            "SpiritUnreserved": 70,
            "spiritBreakdown": [
                {
                    "label": "Purity of Fire",
                    "groupIndex": 1,
                    "slotName": "Weapon 1",
                    "flatReserved": 0,
                    "percentReserved": 0,
                    "supportFlatReserved": 0,
                    "totalReserved": 0,
                    "itemGranted": True,
                    "noReservation": True,
                    "weaponSet": "Set 1",
                    "sourceItemName": "Shrine Sceptre",
                    "supportAdders": ["Vitality I (+20)"],
                }
            ],
        },
        "skills": {
            "itemTabWeaponSet": 1,
            "socketGroups": [
                {
                    "index": 1,
                    "enabled": True,
                    "mainActiveSkillName": "Purity of Fire",
                    "slot": "Weapon 1",
                    "weaponSet": "Set 1",
                    "gems": [
                        {"name": "Purity of Fire", "isSupport": False, "enabled": True},
                        {"name": "Vitality I", "isSupport": True, "enabled": True},
                    ],
                },
                {
                    "index": 2,
                    "enabled": True,
                    "mainActiveSkillName": "Ghost Dance",
                    "weaponSet": "Both",
                    "gems": [{"name": "Ghost Dance", "isSupport": False, "enabled": True}],
                },
            ],
            "spiritReservations": [
                {
                    "groupIndex": 1,
                    "skillName": "Purity of Fire",
                    "enabled": True,
                    "weaponSet": "Set 1",
                    "baseFlat": 0,
                    "reserved": 0,
                    "itemGranted": True,
                    "noReservation": True,
                },
                {
                    "groupIndex": 2,
                    "skillName": "Ghost Dance",
                    "enabled": True,
                    "weaponSet": "Both",
                    "baseFlat": 30,
                    "reserved": 30,
                },
            ],
        },
        "tree": {"allocatedCount": 80, "notables": [], "keystones": [], "ascendancyNodes": []},
        "items": [],
        "config": {"unselectedQuestRewards": []},
    }
    rep_purity = optimize_spirit_reservations(
        BuildService(bridge=_SpiritStubBridge(purity_summary))  # type: ignore[arg-type]
    )
    purity_row = next(
        r for r in rep_purity.current_reservations if r.skill_name == "Purity of Fire"
    )
    assert purity_row.cost == 20
    assert purity_row.support_flat_reserved == 20
    assert any("Vitality I" in a for a in purity_row.support_adders)
    ws1_pool = next(p for p in rep_purity.weapon_set_pools if p.weapon_set == 1)
    assert ws1_pool.spirit_reserved == 50
    assert ws1_pool.spirit_unreserved == 50
    assert any("Purity" in n for n in rep_purity.notes)

    # Duplicate manual + item-granted persistent buff is force-dropped in native 1.0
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


def test_day0_upgrades_guide_importers_and_fix_gaps_1_0() -> None:
    # guide_importers: Spirit Walker -> Huntress (fixed bug) + Duelist/Shadow aliases
    assert _FALLBACK_ASCENDANCY_TO_CLASS["spiritwalker"] == ("Huntress", "Spirit Walker")
    assert _FALLBACK_ASCENDANCY_TO_CLASS["theknight"] == ("Duelist", "Knight")
    assert _FALLBACK_ASCENDANCY_TO_CLASS["themasteratarms"] == ("Duelist", "Master at Arms")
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

    # Unconditional native 1.0.0 gear & rune templates (zero env vars required)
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

    # fix_build_gaps unconditionally skips removed Interlude/Qimah quests in 1.0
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


def _connected_path_to_keystone(
    target_node_id: int,
    class_name: str = "Witch",
    *,
    tree_version: str = "0_5",
) -> list[int]:
    """Return a valid connected passive path from class start to `target_node_id`."""
    from collections import deque

    from poe2brain.knowledge.tree import PassiveTree, parse_lua_table

    # Use the overlay runtime's Lua tree. The 0_5 JSON export has null group entries.
    tree_path = get_pob2_paths().src_dir / "TreeData" / tree_version / "tree.lua"
    tree = PassiveTree.from_raw_dict(
        parse_lua_table(tree_path.read_text(encoding="utf-8")), tree_version=tree_version
    )
    start_id = tree.get_class(class_name).start_node_id  # type: ignore[union-attr]
    parent: dict[int, int | None] = {start_id: None}
    q: deque[int] = deque([start_id])
    while q:
        cur = q.popleft()
        if cur == target_node_id:
            break
        for nxt in tree.adjacency.get(cur, ()):
            nd = tree.nodes.get(nxt)
            if nxt not in parent and nd is not None and not nd.ascendancy_name:
                parent[nxt] = cur
                q.append(nxt)
    assert target_node_id in parent, f"No path from {start_id} to {target_node_id}"
    path: list[int] = []
    node: int | None = target_node_id
    while node is not None:
        path.append(node)
        node = parent[node]
    path.reverse()
    return path


def _minimal_pob_xml_with_nodes(
    *,
    nodes: list[int] | None = None,
    class_name: str = "Witch",
    ascendancy_name: str = "None",
    level: int = 80,
    tree_version: str = "0_5",
    weapon_set: int | None = None,
    skills: list[tuple[str, list[str]]] | None = None,
    items: list[tuple[int, str, str]] | None = None,
    config_inputs: dict[str, tuple[str, str]] | None = None,
    custom_mods: str = "",
) -> str:
    xml = _minimal_pob_xml(
        class_name=class_name,
        ascendancy_name=ascendancy_name,
        level=level,
        tree_version=tree_version,
        weapon_set=weapon_set,
        skills=skills,
        items=items,
        config_inputs=config_inputs,
        custom_mods=custom_mods,
    )
    if nodes:
        nodes_str = ",".join(str(n) for n in nodes)
        xml = xml.replace('nodes=""', f'nodes="{nodes_str}"', 1)
    return xml


def test_overlay_quality_cap_50_ab_and_audit_warning(legacy_bridge: Pob2Bridge) -> None:
    """50% on-item quality cap clamps >50% to 50% under 1.0 overlay and restores cleanly OFF."""
    weapon_70 = (
        "Rarity: RARE\n"
        "Overqual Edge\n"
        "Wooden Club\n"
        "Quality: 70\n"
        "Implicits: 0\n"
        "100% increased Physical Damage\n"
    )
    weapon_50 = weapon_70.replace("Quality: 70", "Quality: 50")
    chest_70 = (
        "Rarity: RARE\n"
        "Overqual Plate\n"
        "Full Plate\n"
        "Quality: 70\n"
        "Implicits: 0\n"
        "100% increased Armour\n"
    )
    chest_50 = chest_70.replace("Quality: 70", "Quality: 50")
    xml_70 = _minimal_pob_xml(
        skills=[("Mace Strike", [])],
        items=[(1, "Weapon 1", weapon_70), (2, "Body Armour", chest_70)],
    )
    xml_50 = _minimal_pob_xml(
        skills=[("Mace Strike", [])],
        items=[(1, "Weapon 1", weapon_50), (2, "Body Armour", chest_50)],
    )

    legacy_bridge.set_patch_overlay("1.0")
    legacy_bridge.call("load_build_xml", {"slot": "q50", "xml": xml_50})
    sum_50 = legacy_bridge.call("get_build_summary", {"slot": "q50"})

    legacy_bridge.call("load_build_xml", {"slot": "q70", "xml": xml_70})
    sum_70_on = legacy_bridge.call("get_build_summary", {"slot": "q70"})
    assert sum_70_on["stats"]["TotalDPS"] == pytest.approx(sum_50["stats"]["TotalDPS"], rel=0.01)
    assert sum_70_on["stats"]["Armour"] == pytest.approx(sum_50["stats"]["Armour"], rel=0.01)
    clamped = sum_70_on.get("qualityClampedItems") or []
    assert len(clamped) == 2
    assert all(c["originalQuality"] == 70 and c["clampedQuality"] == 50 for c in clamped)

    # Audit surfaces quality cap warning cleanly under 1.0 overlay
    svc = BuildService(bridge=legacy_bridge)
    audit_res = svc.audit_build(slot="q70")
    assert "pob2_1_0_drift_quality_cap_50" in audit_res.warning_codes
    q_um = next(
        u for u in audit_res.unmodeled_mechanics if u.code == "pob2_1_0_drift_quality_cap_50"
    )
    assert q_um.severity == "info"
    assert "[Modeled by Lua patch_1_0_overlay]" in q_um.reason

    # Toggling OFF restores unclamped 70% quality cleanly
    legacy_bridge.set_patch_overlay("off", slot="q70")
    sum_70_off = legacy_bridge.call("get_build_summary", {"slot": "q70"})
    assert sum_70_off["stats"]["TotalDPS"] > sum_70_on["stats"]["TotalDPS"] * 1.10
    assert sum_70_off["stats"]["Armour"] > sum_70_on["stats"]["Armour"] * 1.10
    assert (sum_70_off.get("qualityClampedItems") or []) == []
    legacy_bridge.set_patch_overlay("1.0", slot="q70")


def test_overlay_renamed_supports_skills_bases_and_rune_of_liberation(
    live_bridge: Pob2Bridge,
) -> None:
    """1.0 renamed supports/skills, Bladed Spear, and Rune of Liberation load transparently."""
    bladed_spear_with_lib = (
        "Rarity: RARE\n"
        "Liberation Spear\n"
        "Bladed Spear\n"
        "Sockets: S\n"
        "Rune: Rune of Liberation\n"
        "Implicits: 0\n"
        "80% increased Physical Damage\n"
    )
    belt_base = (
        "Rarity: RARE\n"
        "Two Charm Belt\n"
        "Plate Belt\n"
        "Implicits: 1\n"
        "Has 2 Charm Slots\n"
        "+40 to maximum Life\n"
    )
    xml = _minimal_pob_xml(
        class_name="Ranger",
        skills=[
            (
                "Shockburst Shards",
                [
                    "Surprise Attack",
                    "Blinding Potency",
                    "Find Weakness",
                    "Elemental Conflux",
                    "Polar Sparks",
                    "Pure Brutality",
                ],
            ),
            ("Galvanic Rounds", ["Acute Affliction", "Burst Nova"]),
            ("Projected Mirage", ["Phasing"]),
        ],
        items=[(1, "Weapon 1", bladed_spear_with_lib), (2, "Belt", belt_base)],
    )
    live_bridge.set_patch_overlay("1.0")
    live_bridge.call("load_build_xml", {"slot": "renames10", "xml": xml})
    summary = live_bridge.call("get_build_summary", {"slot": "renames10"})

    groups = summary["skills"]["socketGroups"]
    assert {g["name"] for g in groups[0]["gems"]} == {
        "Shockburst Shards", "Surprise Attack", "Blinding Potency", "Find Weakness",
        "Elemental Conflux", "Polar Sparks", "Pure Brutality",
    }
    assert {g["name"] for g in groups[1]["gems"]} == {
        "Galvanic Rounds", "Acute Affliction", "Burst Nova",
    }
    assert {g["name"] for g in groups[2]["gems"]} == {"Projected Mirage", "Phasing"}

    wep1 = next(it for it in summary["items"] if it["slot"] == "Weapon 1")
    assert wep1["baseName"] == "Bladed Spear"
    assert summary["stats"]["CharmLimit"] == 3
    assert not summary["renamedGems10"]

    live_bridge.set_patch_overlay("off", slot="renames10")
    sum_off = live_bridge.call("get_build_summary", {"slot": "renames10"})
    assert sum_off["stats"]["CharmLimit"] == 3
    live_bridge.set_patch_overlay("1.0", slot="renames10")


def test_overlay_1_0_item_mod_wording_caster_more_martial_crit_and_shields(
    legacy_bridge: Pob2Bridge,
) -> None:
    """1.0 Caster % more Spell/Ele/Phys Spell Damage, Martial local % inc Crit & Shield bases."""
    # 1. Caster Wand with 1.0 % more Elemental Spell Damage & % more Spell Damage
    wand_base = (
        "Rarity: RARE\n"
        "Plain Wand\n"
        "Attuned Wand\n"
        "Implicits: 0\n"
        "+20 to Intelligence\n"
    )
    wand_more = (
        "Rarity: RARE\n"
        "More Wand 1.0\n"
        "Attuned Wand\n"
        "Implicits: 0\n"
        "+20 to Intelligence\n"
        "40% more Elemental Spell Damage\n"
        "25% more Spell Damage\n"
    )
    legacy_bridge.set_patch_overlay("1.0")
    xml_cb = _minimal_pob_xml(skills=[("Arc", [])], items=[(1, "Weapon 1", wand_base)])
    legacy_bridge.call("load_build_xml", {"slot": "caster_base", "xml": xml_cb})
    dps_base = legacy_bridge.call("get_build_summary", {"slot": "caster_base"})["stats"]["TotalDPS"]

    xml_cm = _minimal_pob_xml(skills=[("Arc", [])], items=[(1, "Weapon 1", wand_more)])
    legacy_bridge.call("load_build_xml", {"slot": "caster_more", "xml": xml_cm})
    sum_more = legacy_bridge.call("get_build_summary", {"slot": "caster_more"})
    # 1.40 * 1.25 = 1.75x exact multiplicative scaling on Arc (Lightning = Elemental Spell)!
    assert sum_more["stats"]["TotalDPS"] == pytest.approx(dps_base * 1.75, rel=0.02)

    # 2. Martial Weapon with local % increased Critical Hit Chance alongside +3% flat crit
    club_flat_only = (
        "Rarity: RARE\n"
        "Crit Club Base\n"
        "Wooden Club\n"
        "Implicits: 0\n"
        "+3% to Critical Hit Chance\n"
    )
    club_local_inc = (
        "Rarity: RARE\n"
        "Crit Club 1.0\n"
        "Wooden Club\n"
        "Implicits: 0\n"
        "+3% to Critical Hit Chance\n"
        "60% increased Critical Hit Chance\n"
    )
    xml_mb = _minimal_pob_xml(
        skills=[("Mace Strike", [])], items=[(1, "Weapon 1", club_flat_only)]
    )
    legacy_bridge.call("load_build_xml", {"slot": "m_base", "xml": xml_mb})
    crit_base = legacy_bridge.call("get_build_summary", {"slot": "m_base"})["stats"]["CritChance"]
    xml_mi = _minimal_pob_xml(
        skills=[("Mace Strike", [])], items=[(1, "Weapon 1", club_local_inc)]
    )
    legacy_bridge.call("load_build_xml", {"slot": "m_inc", "xml": xml_mi})
    crit_inc = legacy_bridge.call("get_build_summary", {"slot": "m_inc"})["stats"]["CritChance"]
    assert crit_inc == pytest.approx(crit_base * 1.60, rel=0.03)

    # 3. Unknown 1.0 Tower Shield / Crest Shield / Targe base normalization
    for raw_base, expected_proxy in (
        ("Gilded Tower Shield", "Splintered Tower Shield"),
        ("Obsidian Crest Shield", "Blazon Crest Shield"),
        ("Sunforged Targe", "Hardwood Targe"),
    ):
        shield_txt = f"Rarity: RARE\nTest Shield\n{raw_base}\nImplicits: 0\n+50 to maximum Life\n"
        legacy_bridge.call(
            "load_build_xml",
            {"slot": "sh_test", "xml": _minimal_pob_xml(items=[(1, "Weapon 2", shield_txt)])},
        )
        sh_sum = legacy_bridge.call("get_build_summary", {"slot": "sh_test"})
        w2 = next(it for it in sh_sum["items"] if it["slot"] == "Weapon 2")
        assert w2["baseName"] == expected_proxy
        assert any(raw_base in e for e in (sh_sum.get("unmodeled10Elements") or []))


def test_overlay_reworked_and_new_keystones_ab(legacy_bridge: Pob2Bridge) -> None:
    """Check the overlay against the exported keystone wording."""
    # 1. Reworked Pain Attunement (Tree node 55048):
    #    - Full Life: the exported node already has no critical multiplier penalty.
    #    - Low Life: 1.0 grants 20% more Damage + 50% more enemy Critical Damage Bonus!
    pa_path = _connected_path_to_keystone(55048, class_name="Witch")
    xml_pa_full = _minimal_pob_xml_with_nodes(
        nodes=pa_path,
        skills=[("Arc", [])],
        config_inputs={"conditionFullLife": ("boolean", "true")},
    )
    legacy_bridge.set_patch_overlay("off")
    legacy_bridge.call("load_build_xml", {"slot": "pa_full", "xml": xml_pa_full})
    pa_full_off = legacy_bridge.call("get_build_summary", {"slot": "pa_full"})["stats"]

    legacy_bridge.set_patch_overlay("1.0", slot="pa_full")
    pa_full_on = legacy_bridge.call("get_build_summary", {"slot": "pa_full"})["stats"]
    assert pa_full_on["CritMultiplier"] > pa_full_off["CritMultiplier"] * 1.10
    assert pa_full_on["TotalDPS"] > pa_full_off["TotalDPS"]

    xml_no_pa_low = _minimal_pob_xml_with_nodes(
        nodes=pa_path[:-1],
        skills=[("Arc", [])],
        config_inputs={
            "conditionLowLife": ("boolean", "true"),
            "conditionBeenHitRecently": ("boolean", "true"),
        },
    )
    xml_pa_low = _minimal_pob_xml_with_nodes(
        nodes=pa_path,
        skills=[("Arc", [])],
        config_inputs={
            "conditionLowLife": ("boolean", "true"),
            "conditionBeenHitRecently": ("boolean", "true"),
        },
    )
    legacy_bridge.set_patch_overlay("1.0")
    legacy_bridge.call("load_build_xml", {"slot": "no_pa_low", "xml": xml_no_pa_low})
    no_pa_dps = legacy_bridge.call("get_build_summary", {"slot": "no_pa_low"})["stats"]["TotalDPS"]
    legacy_bridge.call("load_build_xml", {"slot": "pa_low", "xml": xml_pa_low})
    pa_low_dps = legacy_bridge.call("get_build_summary", {"slot": "pa_low"})["stats"]["TotalDPS"]
    assert pa_low_dps == pytest.approx(no_pa_dps * 1.20, rel=0.02)

    # Dance with Death no longer has a node in the exported tree. Its name
    # alone must not apply the old 25% more Skill Speed modifier.
    xml_dwd = _minimal_pob_xml(
        skills=[("Mace Strike", [])],
        items=[(1, "Weapon 1", "Rarity: NORMAL\nWooden Club\nImplicits: 0\n")],
        custom_mods="Dance with Death",
    )
    legacy_bridge.set_patch_overlay("off")
    legacy_bridge.call("load_build_xml", {"slot": "dwd", "xml": xml_dwd})
    dwd_speed_off = legacy_bridge.call("get_build_summary", {"slot": "dwd"})["stats"]["Speed"]
    legacy_bridge.set_patch_overlay("1.0", slot="dwd")
    dwd_speed_on = legacy_bridge.call("get_build_summary", {"slot": "dwd"})["stats"]["Speed"]
    assert dwd_speed_off == pytest.approx(dwd_speed_on * 1.25, rel=0.02)

    # 3. New Keystone: Embrace the Night -> 0 Spirit (overrides 100 base Spirit)
    xml_etn = _minimal_pob_xml(
        level=90,
        skills=[("Arc", [])],
        custom_mods="Embrace the Night\n+100 to Spirit",
    )
    legacy_bridge.set_patch_overlay("1.0")
    legacy_bridge.call("load_build_xml", {"slot": "etn", "xml": xml_etn})
    etn_stats = legacy_bridge.call("get_build_summary", {"slot": "etn"})["stats"]
    assert etn_stats["Spirit"] == pytest.approx(0.0, abs=0.01)

    # 4. New Keystone: Arcane Archery -> 50% reduced bonuses gained from Equipped Wand
    wand_txt = (
        "Rarity: RARE\nArcane Wand\nAttuned Wand\nImplicits: 0\n100% increased Spell Damage\n"
    )
    xml_aa_off = _minimal_pob_xml(skills=[("Arc", [])], items=[(1, "Weapon 1", wand_txt)])
    legacy_bridge.call("load_build_xml", {"slot": "aa_off", "xml": xml_aa_off})
    aa_base_dps = legacy_bridge.call("get_build_summary", {"slot": "aa_off"})["stats"]["TotalDPS"]
    xml_aa_on = _minimal_pob_xml(
        skills=[("Arc", [])],
        items=[(1, "Weapon 1", wand_txt)],
        custom_mods="Arcane Archery",
    )
    legacy_bridge.call("load_build_xml", {"slot": "aa_on", "xml": xml_aa_on})
    aa_on_dps = legacy_bridge.call("get_build_summary", {"slot": "aa_on"})["stats"]["TotalDPS"]
    # 100% inc -> 50% inc => DPS drops from 2.0x to 1.5x (0.75x ratio)
    assert aa_on_dps < aa_base_dps * 0.85

    # 5. New Keystone: Indomitable Will -> ES% Stun Threshold redirected to Mana%
    xml_iw = _minimal_pob_xml(
        skills=[("Arc", [])],
        custom_mods=(
            "+1000 to maximum Mana\n"
            "Gain additional Stun Threshold equal to 100% of maximum Energy Shield\n"
            "Indomitable Will"
        ),
    )
    legacy_bridge.set_patch_overlay("off")
    legacy_bridge.call("load_build_xml", {"slot": "iw", "xml": xml_iw})
    iw_stun_off = legacy_bridge.call("get_build_summary", {"slot": "iw"})["stats"]["StunThreshold"]
    legacy_bridge.set_patch_overlay("1.0", slot="iw")
    iw_stun_on = legacy_bridge.call("get_build_summary", {"slot": "iw"})["stats"]["StunThreshold"]
    assert iw_stun_on >= iw_stun_off + 900.0

    # 6. Unwavering Stance, Emergency Aid & Trarthan Ingenuity parse cleanly with 0 unparsed errors
    us_path = _connected_path_to_keystone(14540, class_name="Witch")
    xml_ks_all = _minimal_pob_xml_with_nodes(
        nodes=us_path,
        skills=[("Arc", [])],
        custom_mods="Emergency Aid\nTrarthan Ingenuity",
    )
    legacy_bridge.set_patch_overlay("1.0")
    legacy_bridge.call("load_build_xml", {"slot": "ks_all", "xml": xml_ks_all})
    audit_ks = legacy_bridge.call("audit_build", {"slot": "ks_all"})
    unparsed_lines = [
        str(u.get("line", "")).lower() for u in (audit_ks.get("unparsedModifiers") or [])
    ]
    assert not any("emergency aid" in ln or "trarthan ingenuity" in ln for ln in unparsed_lines)


def test_overlay_reworked_meta_uniques_ab(legacy_bridge: Pob2Bridge) -> None:
    """Verify exact post/683 deterministic stat overrides on top reworked meta Uniques."""
    brass_dome = (
        "Rarity: UNIQUE\n"
        "The Brass Dome\n"
        "Champion Cuirass\n"
        "Implicits: 0\n"
        "550% increased Armour\n"
        "-2% to all Maximum Elemental Resistances\n"
        "+250 to Stun Threshold\n"
        "Take no Extra Damage from Critical Hits\n"
    )
    rathpith = (
        "Rarity: UNIQUE\n"
        "Rathpith Globe\n"
        "Sacred Focus\n"
        "Implicits: 0\n"
        "80% increased Energy Shield\n"
        "+100 to maximum Life\n"
        "Non-Channelling Spells cost an additional 6% of your maximum Life\n"
        "Non-Channelling Spells have 3% increased Critical Hit Chance per 100 maximum Life\n"
        "Non-Channelling Spells deal 6% increased Damage per 100 maximum Life\n"
    )
    palm = (
        "Rarity: UNIQUE\n"
        "Palm of the Dreamer\n"
        "Shrine Sceptre\n"
        "Spirit: 100\n"
        "Implicits: 0\n"
        "+10 to all Attributes\n"
        "Gain 27% of Damage as Extra Chaos Damage\n"
    )
    alphas_howl = (
        "Rarity: UNIQUE\n"
        "Alpha's Howl\n"
        "Armoured Cap\n"
        "Implicits: 0\n"
        "90% increased Evasion Rating\n"
        "+100 to Spirit\n"
        "+60% to Cold Resistance\n"
    )
    trampletoe = (
        "Rarity: UNIQUE\n"
        "Trampletoe\n"
        "Trimmed Greaves\n"
        "Implicits: 0\n"
        "15% increased Movement Speed\n"
        "70% increased Armour\n"
    )
    doryanis = (
        "Rarity: UNIQUE\n"
        "Doryani's Prototype\n"
        "Scale Mail\n"
        "Implicits: 0\n"
        "75% increased Armour and Evasion\n"
        "+70 to maximum Life\n"
    )
    runeseeker = (
        "Rarity: UNIQUE\n"
        "Runeseeker's Call\n"
        "Runic Fork\n"
        "Sockets: S\n"
        "Rune: Body Rune\n"
        "Implicits: 0\n"
        "200% increased effect of Socketed Runes\n"
    )

    # Bundle 1: Brass Dome + Rathpith + Palm of the Dreamer + Alpha's Howl + Trampletoe
    xml_u1 = _minimal_pob_xml(
        skills=[("Arc", [])],
        items=[
            (1, "Weapon 1", palm),
            (2, "Weapon 2", rathpith),
            (3, "Body Armour", brass_dome),
            (4, "Helmet", alphas_howl),
            (5, "Boots", trampletoe),
        ],
        custom_mods="+200% to all Elemental Resistances\n+1000 to maximum Life",
    )
    legacy_bridge.set_patch_overlay("off")
    legacy_bridge.call("load_build_xml", {"slot": "u1", "xml": xml_u1})
    u1_off = legacy_bridge.call("get_build_summary", {"slot": "u1"})["stats"]

    legacy_bridge.set_patch_overlay("1.0", slot="u1")
    u1_on = legacy_bridge.call("get_build_summary", {"slot": "u1"})["stats"]

    # Brass Dome: -2% -> -5% max ele res (-3% fire/cold/lightning res cap)
    assert u1_off["FireResist"] - u1_on["FireResist"] == pytest.approx(3.0, abs=0.5)
    # Rathpith Globe: 3% -> 1% Spell Crit per 100 Max Life AND 6% -> 7% Life Cost (LifeCostBase)!
    assert u1_on["CritChance"] < u1_off["CritChance"]
    assert u1_off["LifeCost"] == pytest.approx(math.floor(u1_off["Life"] * 0.06), abs=1.0)
    assert u1_on["LifeCost"] == pytest.approx(math.floor(u1_on["Life"] * 0.07), abs=1.0)
    assert u1_on["LifeCost"] > u1_off["LifeCost"]
    # Palm of the Dreamer (-100 Spirit) + Alpha's Howl (-40 Spirit) = -140 Spirit delta!
    assert u1_off["Spirit"] - u1_on["Spirit"] == pytest.approx(140.0, abs=1.0)
    # Trampletoe: 15% -> 20% Movement Speed (+5% MS mod)
    assert u1_on["MovementSpeedMod"] > u1_off["MovementSpeedMod"]

    # Bundle 2: Doryani's Prototype (-30% Light Res) + Runeseeker's Call (200% -> 100% Rune Effect)
    xml_u2 = _minimal_pob_xml(
        skills=[("Arc", [])],
        items=[(1, "Weapon 1", runeseeker), (2, "Body Armour", doryanis)],
    )
    legacy_bridge.set_patch_overlay("off")
    legacy_bridge.call("load_build_xml", {"slot": "u2", "xml": xml_u2})
    u2_off = legacy_bridge.call("get_build_summary", {"slot": "u2"})["stats"]

    legacy_bridge.set_patch_overlay("1.0", slot="u2")
    u2_on = legacy_bridge.call("get_build_summary", {"slot": "u2"})["stats"]
    assert u2_off["LightningResist"] - u2_on["LightningResist"] == pytest.approx(30.0, abs=0.5)
    # Body Rune in Wand grants +45 ES before Rune Effect.
    assert u2_off["EnergyShield"] - u2_on["EnergyShield"] == pytest.approx(45.0, abs=1.5)


def test_overlay_1_0_sorcery_ward_beidat_radius_calcsetup_and_purity_spirit_ab(
    legacy_bridge: Pob2Bridge,
) -> None:
    """Verify A3 Sorcery Ward 5k cap, A5 CalcSetup -30% radius jewel shrink, A7 Purity support
    Spirit reservation fix, and A10 Infernalist Beidat 33% Life Reservation live in LuaJIT.
    """
    # 1. A3: Witch Hunter Sorcery Ward (Obsessive Rituals) capped at 5,000 sharedElementalAegis
    xml_sw = (
        "<PathOfBuilding2>\n"
        '  <Build level="90" targetVersion="0_1" className="Mercenary" '
        'ascendClassName="Witchhunter" mainSocketGroup="1"/>\n'
        '  <Tree activeSpec="1">\n'
        '    <Spec treeVersion="0_5" classId="4" ascendClassId="2" classInternalId="9" '
        'ascendancyInternalId="Mercenary2" nodes="7120,61897,38601"/>\n'
        "  </Tree>\n"
        '  <Skills activeSkillSet="1"><SkillSet id="1">'
        '<Skill enabled="true" mainActiveSkill="1" includeInFullDPS="true">'
        '<Gem nameSpec="Arc" level="20" quality="0" enabled="true"/>'
        "</Skill></SkillSet></Skills>\n"
        '  <Items activeItemSet="1">\n'
        '    <Item id="1">\n'
        "Rarity: RARE\nHuge Plate\nFull Plate\nImplicits: 0\n"
        "+20000 to Armour\n+20000 to Evasion Rating\n"
        "    </Item>\n"
        '    <ItemSet id="1"><Slot name="Body Armour" itemId="1"/></ItemSet>\n'
        "  </Items>\n"
        '  <Config activeConfigSet="1"><ConfigSet id="1"/></Config>\n'
        "</PathOfBuilding2>"
    )
    legacy_bridge.set_patch_overlay("off")
    legacy_bridge.call("load_build_xml", {"slot": "a3_sw", "xml": xml_sw})
    sw_off = legacy_bridge.call("get_build_summary", {"slot": "a3_sw"})["stats"]
    assert sw_off["sharedElementalAegis"] > 6000.0
    assert sw_off["Ward"] == 0

    legacy_bridge.set_patch_overlay("1.0", slot="a3_sw")
    sw_on = legacy_bridge.call("get_build_summary", {"slot": "a3_sw"})["stats"]
    assert sw_on["sharedElementalAegis"] == pytest.approx(5000.0, abs=1.0)
    assert sw_on["FireMaximumHitTaken"] < sw_off["FireMaximumHitTaken"]

    # 2. The exported Beidat passives already reserve 33% each.
    xml_beidat = (
        "<PathOfBuilding2>\n"
        '  <Build level="90" targetVersion="0_1" className="Witch" '
        'ascendClassName="Infernalist" mainSocketGroup="1"/>\n'
        '  <Tree activeSpec="1">\n'
        '    <Spec treeVersion="0_5" classId="6" ascendClassId="1" classInternalId="1" '
        'ascendancyInternalId="Witch1" '
        'nodes="32699,7793,18348,46016,24039,19482,36564,8854,46644"/>\n'
        "  </Tree>\n"
        '  <Skills activeSkillSet="1"><SkillSet id="1">'
        '<Skill enabled="true" mainActiveSkill="1" includeInFullDPS="true">'
        '<Gem nameSpec="Arc" level="20" quality="0" enabled="true"/>'
        "</Skill></SkillSet></Skills>\n"
        '  <Items activeItemSet="1"><ItemSet id="1"/></Items>\n'
        '  <Config activeConfigSet="1"><ConfigSet id="1"/></Config>\n'
        "</PathOfBuilding2>"
    )
    legacy_bridge.set_patch_overlay("off")
    legacy_bridge.call("load_build_xml", {"slot": "a10_beidat", "xml": xml_beidat})
    bd_off = legacy_bridge.call("get_build_summary", {"slot": "a10_beidat"})["stats"]
    assert bd_off["LifeReservedPercent"] == pytest.approx(75.0, abs=0.5)

    legacy_bridge.set_patch_overlay("1.0", slot="a10_beidat")
    bd_on = legacy_bridge.call("get_build_summary", {"slot": "a10_beidat"})["stats"]
    assert bd_on["LifeReservedPercent"] == pytest.approx(99.0, abs=0.5)
    assert bd_on["LifeUnreserved"] < bd_off["LifeUnreserved"]

    legacy_bridge.set_patch_overlay("off", slot="a10_beidat")
    bd_off2 = legacy_bridge.call("get_build_summary", {"slot": "a10_beidat"})["stats"]
    assert bd_off2["LifeReservedPercent"] == pytest.approx(75.0, abs=0.5)

    # 3. A7: Purity of Fire + Vitality I (+20 Spirit) support reservation bugfix in live LuaJIT
    xml_purity = (
        "<PathOfBuilding2>\n"
        '  <Build level="80" targetVersion="0_1" className="Witch" '
        'ascendClassName="None" mainSocketGroup="1"/>\n'
        '  <Tree activeSpec="1">'
        '<Spec treeVersion="0_5" classId="6" ascendClassId="0" classInternalId="1" nodes=""/>'
        "</Tree>\n"
        '  <Skills activeSkillSet="1"><SkillSet id="1">\n'
        '    <Skill enabled="true" slot="Weapon 1" source="Item:1:Test Shrine, Shrine Sceptre" '
        'mainActiveSkill="1">\n'
        '      <Gem nameSpec="Purity of Fire" skillId="PurityOfFirePlayer" level="19" '
        'quality="0" enabled="true"/>\n'
        '      <Gem nameSpec="Vitality I" level="1" quality="0" enabled="true"/>\n'
        "    </Skill>\n"
        "  </SkillSet></Skills>\n"
        '  <Items activeItemSet="1">\n'
        '    <Item id="1">\n'
        "Rarity: RARE\nTest Shrine\nShrine Sceptre (Purity of Fire)\nSpirit: 100\n"
        "Implicits: 1\nGrants Skill: Level 19 Purity of Fire\n"
        "    </Item>\n"
        '    <ItemSet id="1"><Slot name="Weapon 1" itemId="1"/></ItemSet>\n'
        "  </Items>\n"
        '  <Config activeConfigSet="1"><ConfigSet id="1"/></Config>\n'
        "</PathOfBuilding2>"
    )
    legacy_bridge.set_patch_overlay("off")
    legacy_bridge.call("load_build_xml", {"slot": "a7_purity", "xml": xml_purity})
    pu_off = legacy_bridge.call("get_build_summary", {"slot": "a7_purity"})["stats"]
    assert pu_off["SpiritReserved"] == 20

    legacy_bridge.set_patch_overlay("1.0", slot="a7_purity")
    pu_on = legacy_bridge.call("get_build_summary", {"slot": "a7_purity"})["stats"]
    assert pu_on["SpiritReserved"] == 20
    assert pu_on["SpiritUnreserved"] == pu_on["Spirit"] - 20
    pu_bd = next(r for r in pu_on["spiritBreakdown"] if r["label"] == "Purity of Fire")
    assert pu_bd["supportFlatReserved"] == 20
    assert pu_bd["totalReserved"] == 20

    # 4. A5: -30% Radius Jewel shrink wired into CalcSetup during get_build_summary / audit_build
    # Glaciation is outside the reduced radius of socket 61419.
    rad_nodes = set(_connected_path_to_keystone(61419, tree_version="1_0"))
    rad_nodes.update(_connected_path_to_keystone(41972, tree_version="1_0"))
    nodes_csv = ",".join(str(x) for x in sorted(rad_nodes))
    xml_rad = (
        "<PathOfBuilding2>\n"
        '  <Build level="80" targetVersion="0_1" className="Witch" '
        'ascendClassName="None" mainSocketGroup="1"/>\n'
        '  <Tree activeSpec="1">\n'
        f'    <Spec treeVersion="1_0" classId="1" ascendClassId="0" classInternalId="1" '
        f'nodes="{nodes_csv}">\n'
        '      <Sockets><Socket nodeId="61419" itemId="1"/></Sockets>\n'
        "    </Spec>\n"
        "  </Tree>\n"
        '  <Skills activeSkillSet="1"><SkillSet id="1">'
        '<Skill enabled="true" mainActiveSkill="1" includeInFullDPS="true">'
        '<Gem nameSpec="Arc" level="20" quality="0" enabled="true"/>'
        "</Skill></SkillSet></Skills>\n"
        '  <Items activeItemSet="1">\n'
        '    <Item id="1">\n'
        "Rarity: UNIQUE\nAgainst the Darkness\nTime-Lost Diamond\nRadius: Large\nImplicits: 0\n"
        "Notable Passive Skills in Radius also grant +10 to Spirit\n"
        "    </Item>\n"
        '    <ItemSet id="1"/>\n'
        "  </Items>\n"
        '  <Config activeConfigSet="1"><ConfigSet id="1"/></Config>\n'
        "</PathOfBuilding2>"
    )
    legacy_bridge.set_patch_overlay("off")
    legacy_bridge.call("load_build_xml", {"slot": "a5_rad", "xml": xml_rad})
    rad_off = legacy_bridge.call("get_build_summary", {"slot": "a5_rad"})["stats"]

    legacy_bridge.set_patch_overlay("1.0", slot="a5_rad")
    rad_on = legacy_bridge.call("get_build_summary", {"slot": "a5_rad"})["stats"]
    assert rad_on["Spirit"] < rad_off["Spirit"]

    legacy_bridge.set_patch_overlay("off", slot="a5_rad")
    rad_off2 = legacy_bridge.call("get_build_summary", {"slot": "a5_rad"})["stats"]
    assert rad_off2["Spirit"] == rad_off["Spirit"]
    legacy_bridge.set_patch_overlay("1.0", slot="a5_rad")


def test_audit_1_0_table_a_gap_fixes_a1_a3_a5_a7_a8_a9_a10() -> None:
    """Verify A1/A3/A5/A7/A8/A9/A10 audit.py & hc_audit.py rules against verbatim post/683."""
    # A1: Palm of the Dreamer & Sacred Flame specify local Sceptre Spirit; campaign quest audit
    # still fires for Palm of the Dreamer when total Spirit < 100.
    palm_items = [
        {"slot": "Weapon 1", "name": "Palm of the Dreamer", "baseName": "Shrine Sceptre"},
        {"slot": "Weapon 2", "name": "Sacred Flame", "baseName": "Shrine Sceptre"},
    ]
    a1_drifts = _detect_pob2_1_0_calc_drift(
        BuildStats(level=90, main_skill="Arc", active_skills=["Arc"]),
        None,
        items=palm_items,
        loaded_tree_version="0_5",
        patch_overlay="off",
        lang="en",
    )
    a1_by = {w.code: w for w in a1_drifts}
    assert "local" in a1_by["pob2_1_0_drift_palm_of_the_dreamer"].reason.lower()
    assert "local" in a1_by["pob2_1_0_drift_sacred_flame_spirit"].reason.lower()
    assert "by 2x" not in a1_by["pob2_1_0_drift_sacred_flame_spirit"].reason.lower()

    q_codes, _ = _audit_permanent_campaign_quests(
        sust_stats=BuildStats(level=85, spirit_total=60, spirit_calculated=True),
        char_info={"level": 85},
        items=[{"slot": "Weapon 1", "name": "Palm of the Dreamer", "raw": "100% reduced Spirit"}],
        unselected_quests=[],
        unknown_resists=set(),
        loc=lambda en, _zh: en,
    )
    assert "missing_campaign_spirit_quests" in q_codes

    # A3: Witchhunter Sorcery Ward checks sharedElementalAegis > 5000, NOT Ward > 5000
    wh_stats = BuildStats(level=90, ascendancy_name="Witchhunter", main_skill="Arc")
    wh_ward_only = _detect_pob2_1_0_calc_drift(
        wh_stats,
        None,
        raw_pob_stats={"Ward": 8000.0, "sharedElementalAegis": 0.0},
        loaded_tree_version="0_5",
        patch_overlay="off",
        lang="en",
    )
    assert not any(w.code == "pob2_1_0_drift_sorcery_ward" for w in wh_ward_only)

    wh_aegis = _detect_pob2_1_0_calc_drift(
        wh_stats,
        None,
        raw_pob_stats={"Ward": 0.0, "sharedElementalAegis": 8000.0},
        loaded_tree_version="0_5",
        patch_overlay="off",
        lang="en",
    )
    assert any(w.code == "pob2_1_0_drift_sorcery_ward" for w in wh_aegis)

    # HC Audit distinguishes Ward (Runic Ward) from Sorcery Ward (Elemental Barrier / Aegis 5k)
    hc_risks, _, _ = _evaluate_hc_rip_risks(
        BuildStats(
            level=90,
            life=3000.0,
            life_unreserved=3000.0,
            ascendancy_notables=["Sorcery Ward"],
        ),
        raw_pob_stats={"Ward": 0.0, "sharedElementalAegis": 5000.0},
        loaded_tree_version="0_5",
        lang="en",
    )
    sw_hc = next(r for r in hc_risks if r.risk_id == "sekhemas_ward_honour_1_0")
    assert "Runic Ward" in sw_hc.summary
    assert "sharedElementalAegis" in sw_hc.summary
    assert "including Sorcery Ward and Runic Ward" not in sw_hc.summary

    # A5: pob2_1_0_drift_radius_jewel_shrink is modeled_by_overlay=True
    rad_drifts_on = _detect_pob2_1_0_calc_drift(
        BuildStats(level=90, main_skill="Arc"),
        None,
        items=[
            {"slot": "Jewel 1", "name": "Against the Darkness", "baseName": "Time-Lost Diamond"}
        ],
        loaded_tree_version="0_5",
        patch_overlay="1.0",
        lang="en",
    )
    rad_um = next(w for w in rad_drifts_on if w.code == "pob2_1_0_drift_radius_jewel_shrink")
    assert rad_um.severity == "info"
    assert "[Modeled by Lua patch_1_0_overlay]" in rad_um.reason

    # A7 + A8 + A9 + A10: Spectres/Beasts, Loyalty, Purity, 2.4s spells, 13 skills/supports/uniques,
    # Grenades, Ballistas, Molten Fissures, Whirling Assault, Gemling 77 count
    full_skills = {
        "socketGroups": [
            {
                "enabled": True,
                "mainActiveSkillName": "Purity of Fire",
                "gems": [
                    {"name": "Purity of Fire", "isSupport": False, "enabled": True},
                    {"name": "Vitality I", "isSupport": True, "enabled": True},
                ],
            },
            {
                "enabled": True,
                "gems": [
                    {"name": "Bind Spectre", "isSupport": False, "enabled": True},
                    {"name": "Comet", "isSupport": False, "enabled": True},
                    {"name": "Lightning Conduit", "isSupport": False, "enabled": True},
                    {"name": "Skyfall", "isSupport": False, "enabled": True},
                    {"name": "Grim Pillars", "isSupport": False, "enabled": True},
                    {"name": "Explosive Grenade", "isSupport": False, "enabled": True},
                    {"name": "Artillery Ballista", "isSupport": False, "enabled": True},
                    {"name": "Volcanic Fissure", "isSupport": False, "enabled": True},
                    {"name": "Whirling Assault", "isSupport": False, "enabled": True},
                    {"name": "Loyalty", "isSupport": True, "enabled": True},
                    {"name": "Impending Doom", "isSupport": True, "enabled": True},
                    {"name": "Garukhan's Resolve", "isSupport": True, "enabled": True},
                    {"name": "Olroth's Conviction", "isSupport": True, "enabled": True},
                ],
            },
        ]
    }
    full_uniques = [
        {"slot": "Weapon 1", "name": "Atziri's Rule", "baseName": "Staff"},
        {"slot": "Flask 1", "name": "Olroth's Resolve", "baseName": "Ultimate Life Flask"},
        {"slot": "Body Armour", "name": "Reverie", "baseName": "Shaman Mantle"},
        {"slot": "Helmet", "name": "Immaculate Adherence", "baseName": "Circlet"},
        {"slot": "Weapon 1 Swap", "name": "Runeseeker's Call", "baseName": "Runic Fork"},
        {"slot": "Body Armour Swap", "name": "Doryani's Prototype", "baseName": "Scale Mail"},
    ]
    gemling_stats = BuildStats(
        level=90,
        ascendancy_name="Gemling Legionnaire",
        ascendancy_notables=["Advanced Thaumaturgy"],
        main_skill="Comet",
    )
    drifts_full = _detect_pob2_1_0_calc_drift(
        gemling_stats,
        full_skills,
        items=full_uniques,
        loaded_tree_version="0_5",
        patch_overlay="off",
        lang="en",
    )
    by_full = {w.code: w for w in drifts_full}
    for code in (
        "pob2_1_0_drift_spectre_tamed_beast",
        "pob2_1_0_drift_purity_support_spirit",
        "pob2_1_0_drift_loyalty_split",
        "pob2_1_0_drift_comet_cast_time",
        "pob2_1_0_drift_lightning_conduit",
        "pob2_1_0_drift_skyfall_cast_time",
        "pob2_1_0_drift_grim_pillars",
        "pob2_1_0_drift_impending_doom",
        "pob2_1_0_drift_garukhans_resolve",
        "pob2_1_0_drift_olroths_conviction",
        "pob2_1_0_drift_atziris_rule",
        "pob2_1_0_drift_olroths_resolve",
        "pob2_1_0_drift_reverie",
        "pob2_1_0_drift_immaculate_adherence",
        "pob2_1_0_drift_runeseekers_call",
        "pob2_1_0_drift_doryanis_prototype",
        "pob2_1_0_drift_grenade_cooldown_barrage",
        "pob2_1_0_drift_crossbow_totem_life",
        "pob2_1_0_drift_molten_fissures",
        "pob2_1_0_drift_whirling_as_movement",
        "pob2_1_0_drift_ascendancy_gemling",
    ):
        assert code in by_full, f"Missing expected drift warning: {code}"
        assert _OFFICIAL_URL in by_full[code].reason

    # A10: Exact Gemling count is 78 (NOT 68) in both EN and ZH
    assert "78 skills" in by_full["pob2_1_0_drift_ascendancy_gemling"].reason
    assert "68 skills" not in by_full["pob2_1_0_drift_ascendancy_gemling"].reason
    drifts_zh = _detect_pob2_1_0_calc_drift(
        gemling_stats, None, loaded_tree_version="0_5", lang="zh-CN"
    )
    gem_zh = next(w for w in drifts_zh if w.code == "pob2_1_0_drift_ascendancy_gemling")
    assert "78 个" in gem_zh.reason and "68 个" not in gem_zh.reason

    # Overlay ON downgrades overlay-modeled rules (Purity, Reverie, Runeseeker, Doryani) to info
    drifts_on = _detect_pob2_1_0_calc_drift(
        gemling_stats,
        full_skills,
        items=full_uniques,
        loaded_tree_version="0_5",
        patch_overlay="1.0",
        lang="en",
    )
    by_on = {w.code: w for w in drifts_on}
    for modeled_code in (
        "pob2_1_0_drift_purity_support_spirit",
        "pob2_1_0_drift_reverie",
        "pob2_1_0_drift_runeseekers_call",
        "pob2_1_0_drift_doryanis_prototype",
    ):
        assert by_on[modeled_code].severity == "info"
        assert "[Modeled by Lua patch_1_0_overlay]" in by_on[modeled_code].reason

    # Bare Purity of Fire with 0 supports must NOT false-positive purity support-Spirit warning
    bare_purity = _detect_pob2_1_0_calc_drift(
        BuildStats(level=90, main_skill="Arc"),
        {
            "socketGroups": [
                {
                    "enabled": True,
                    "mainActiveSkillName": "Purity of Fire",
                    "gems": [{"name": "Purity of Fire", "isSupport": False, "enabled": True}],
                }
            ]
        },
        loaded_tree_version="0_5",
        patch_overlay="off",
        lang="en",
    )
    assert not any(w.code == "pob2_1_0_drift_purity_support_spirit" for w in bare_purity)


def test_lua_1_0_overlay_umbral_well_varashta_arcane_archery_and_unbound_avatar(
    legacy_bridge: Pob2Bridge,
) -> None:
    """Live A/B LuaJIT tests for Umbral Well, Varashta/Arcane Archery & Unbound Avatar."""
    # 1. Abyssal Lich Umbral Well: 3x Frost Mage (+10% Extra Cold/soul) + 2x Cleric (+15% ES/soul)
    umbral_mod = (
        "Skeletal Minions you would create instead grant you Umbral Souls "
        "for each Minion you would have created"
    )
    xml_umbral = (
        "<PathOfBuilding2>\n"
        '  <Build level="80" targetVersion="0_1" className="Witch" '
        'ascendClassName="Abyssal Lich" mainSocketGroup="1"/>\n'
        '  <Tree activeSpec="1">'
        '<Spec treeVersion="0_5" classId="6" ascendClassId="0" nodes=""/>'
        "</Tree>\n"
        '  <Skills activeSkillSet="1"><SkillSet id="1">\n'
        '    <Skill enabled="true" mainActiveSkill="1" includeInFullDPS="true">'
        '<Gem nameSpec="Arc" level="20" quality="0" enabled="true"/></Skill>\n'
        '    <Skill enabled="true" mainActiveSkill="1">'
        '<Gem nameSpec="Skeletal Frost Mage" level="20" quality="0" enabled="true" count="3"/>'
        "</Skill>\n"
        '    <Skill enabled="true" mainActiveSkill="1">'
        '<Gem nameSpec="Skeletal Cleric" level="20" quality="0" enabled="true" count="2"/>'
        "</Skill>\n"
        "  </SkillSet></Skills>\n"
        '  <Items activeItemSet="1">\n'
        '    <Item id="1">\n'
        "Rarity: RARE\nTest Chest\nSilk Robe\nEnergy Shield: 100\nImplicits: 0\n"
        "+100 to maximum Energy Shield\n"
        "    </Item>\n"
        '    <ItemSet id="1"><Slot name="Body Armour" itemId="1"/></ItemSet>\n'
        "  </Items>\n"
        '  <Config activeConfigSet="1"><ConfigSet id="1">\n'
        f'    <Input name="customMods" string="{umbral_mod}"/>\n'
        "  </ConfigSet></Config>\n"
        "</PathOfBuilding2>"
    )
    legacy_bridge.set_patch_overlay("off")
    legacy_bridge.call("load_build_xml", {"slot": "deep_umbral", "xml": xml_umbral})
    u_off = legacy_bridge.call("get_build_summary", {"slot": "deep_umbral"})["stats"]
    legacy_bridge.set_patch_overlay("1.0", slot="deep_umbral")
    u_on = legacy_bridge.call("get_build_summary", {"slot": "deep_umbral"})["stats"]
    legacy_bridge.set_patch_overlay("off", slot="deep_umbral")
    u_off2 = legacy_bridge.call("get_build_summary", {"slot": "deep_umbral"})["stats"]

    # 3x Frost Mage grants +30% Damage as Extra Cold (1.30x Arc DPS)
    assert pytest.approx(u_on["TotalDPS"] / u_off["TotalDPS"], rel=1e-2) == 1.30
    # The exported Cleric data already grants 15% ES per soul.
    assert u_on["EnergyShield"] == u_off["EnergyShield"] == 213
    assert u_on["EnergyShieldRecharge"] == pytest.approx(26.6, abs=0.1)
    assert u_off2["TotalDPS"] == pytest.approx(u_off["TotalDPS"], rel=1e-6)
    assert u_off2["EnergyShield"] == pytest.approx(u_off["EnergyShield"], rel=1e-6)

    # 2. Varashta Instruments of Power: Focus ES (incl. Iron Rune) + global Desert Rune halved
    xml_varashta = (
        "<PathOfBuilding2>\n"
        '  <Build level="80" targetVersion="0_1" className="Sorceress" '
        'ascendClassName="Disciple of Varashta" mainSocketGroup="1"/>\n'
        '  <Tree activeSpec="1">'
        '<Spec treeVersion="0_5" classId="7" ascendClassId="3" nodes="35880,20701"/>'
        "</Tree>\n"
        '  <Skills activeSkillSet="1"><SkillSet id="1">\n'
        '    <Skill enabled="true" mainActiveSkill="1" includeInFullDPS="true">'
        '<Gem nameSpec="Arc" level="20" quality="0" enabled="true"/></Skill>\n'
        "  </SkillSet></Skills>\n"
        '  <Items activeItemSet="1">\n'
        '    <Item id="1">\n'
        "Rarity: RARE\nTest Focus\nTwig Focus\nSockets: S S\n"
        "Rune: Desert Rune\nRune: Iron Rune\nImplicits: 0\n"
        "+40 to maximum Energy Shield\n50% increased Spell Damage\n+20% to Cold Resistance\n"
        "    </Item>\n"
        '    <Item id="2">\n'
        "Rarity: RARE\nTest Staff\nAshen Staff\nImplicits: 0\n"
        "    </Item>\n"
        '    <ItemSet id="1">\n'
        '      <Slot name="Weapon 1" itemId="2"/>\n'
        '      <Slot name="Weapon 2" itemId="1"/>\n'
        "    </ItemSet>\n"
        "  </Items>\n"
        '  <Config activeConfigSet="1"><ConfigSet id="1"></ConfigSet></Config>\n'
        "</PathOfBuilding2>"
    )
    legacy_bridge.set_patch_overlay("off")
    legacy_bridge.call("load_build_xml", {"slot": "deep_iop", "xml": xml_varashta})
    v_off = legacy_bridge.call("get_build_summary", {"slot": "deep_iop"})["stats"]
    legacy_bridge.set_patch_overlay("1.0", slot="deep_iop")
    v_on = legacy_bridge.call("get_build_summary", {"slot": "deep_iop"})["stats"]
    legacy_bridge.set_patch_overlay("off", slot="deep_iop")
    v_off2 = legacy_bridge.call("get_build_summary", {"slot": "deep_iop"})["stats"]

    # Focus ES (60 w/ Iron Rune) halves to 30 ON; global Desert Rune stays halved (-43, no 2x cut)
    assert v_off["EnergyShield"] == pytest.approx(60.0, abs=0.5)
    assert v_on["EnergyShield"] == pytest.approx(30.0, abs=0.5)
    assert v_on["FireResist"] == pytest.approx(v_off["FireResist"], abs=0.5)
    assert v_on["ColdResist"] == pytest.approx(v_off["ColdResist"], abs=0.5)
    assert v_off2["EnergyShield"] == pytest.approx(60.0, abs=0.5)

    # 3. Arcane Archery: Bow (Weapon 1) + Wand (Weapon 2) w/ Desert Rune & +4 Level -> all halved
    legacy_bridge.set_patch_overlay("1.0")
    wand_raw = (
        "Rarity: RARE\n"
        "Augment Wand\n"
        "Attuned Wand\n"
        "Sockets: S\n"
        "Rune: Desert Rune\n"
        "Implicits: 0\n"
        "+4 to Level of all Lightning Spell Skills\n"
        "40% increased Spell Damage\n"
    )
    bow_raw = "Rarity: RARE\nShort Bow\nCrude Bow\nImplicits: 0\n"
    xml_wand_full = _minimal_pob_xml(
        class_name="Ranger",
        skills=[("Arc", [])],
        items=[(1, "Weapon 1", wand_raw)],
    )
    xml_bow_wand_aa = _minimal_pob_xml(
        class_name="Ranger",
        skills=[("Arc", [])],
        items=[(1, "Weapon 1", bow_raw), (2, "Weapon 2", wand_raw)],
        custom_mods="Arcane Archery",
    )
    xml_wand_only_aa = _minimal_pob_xml(
        class_name="Ranger",
        skills=[("Arc", [])],
        items=[(1, "Weapon 1", wand_raw)],
        custom_mods="Arcane Archery",
    )
    legacy_bridge.call("load_build_xml", {"slot": "deep_w0", "xml": xml_wand_full})
    s_w0 = legacy_bridge.call("get_build_summary", {"slot": "deep_w0"})["stats"]
    legacy_bridge.call("load_build_xml", {"slot": "deep_w1", "xml": xml_wand_only_aa})
    s_w1 = legacy_bridge.call("get_build_summary", {"slot": "deep_w1"})["stats"]
    legacy_bridge.call("load_build_xml", {"slot": "deep_bw", "xml": xml_bow_wand_aa})
    r_bw = legacy_bridge.call("get_build_summary", {"slot": "deep_bw"})
    s_bw = r_bw["stats"]
    equipped_bw = {it.get("slot"): it.get("baseName") for it in (r_bw.get("items") or [])}
    assert equipped_bw.get("Weapon 1") == "Crude Bow"
    assert equipped_bw.get("Weapon 2") == "Attuned Wand"
    # +4 -> +2 level, 40% -> 20% Spell Dmg, Desert Rune halved => substantial drop vs unhalved Wand
    assert s_w1["TotalDPS"] < s_w0["TotalDPS"] * 0.65
    assert s_bw["TotalDPS"] == pytest.approx(s_w1["TotalDPS"], rel=1e-4)

    # 4. Invoker Unbound Avatar: 50% more Elemental Damage + all damage contributes to ailments
    xml_inv_on = _minimal_pob_xml(
        class_name="Witch",
        ascendancy_name="None",
        skills=[("Arc", [])],
        config_inputs={"Unbound": ("boolean", "true")},
        custom_mods="Unbound Avatar",
    )
    xml_inv_inactive = _minimal_pob_xml(
        class_name="Witch",
        ascendancy_name="None",
        skills=[("Arc", [])],
        config_inputs={"Unbound": ("boolean", "false")},
        custom_mods="Unbound Avatar",
    )
    legacy_bridge.set_patch_overlay("off")
    legacy_bridge.call("load_build_xml", {"slot": "deep_inv", "xml": xml_inv_on})
    inv_off = legacy_bridge.call("get_build_summary", {"slot": "deep_inv"})["stats"]
    legacy_bridge.set_patch_overlay("1.0", slot="deep_inv")
    inv_on = legacy_bridge.call("get_build_summary", {"slot": "deep_inv"})["stats"]
    legacy_bridge.call("load_build_xml", {"slot": "deep_inv_no", "xml": xml_inv_inactive})
    inv_inactive = legacy_bridge.call("get_build_summary", {"slot": "deep_inv_no"})["stats"]
    legacy_bridge.set_patch_overlay("off", slot="deep_inv")
    inv_off2 = legacy_bridge.call("get_build_summary", {"slot": "deep_inv"})["stats"]

    assert pytest.approx(inv_on["TotalDPS"] / inv_off["TotalDPS"], rel=2e-3) == 1.50
    assert float(inv_off.get("IgniteDPS") or 0.0) == pytest.approx(0.0, abs=1e-6)
    assert float(inv_on.get("IgniteDPS") or 0.0) > 0.0
    assert inv_inactive["TotalDPS"] == pytest.approx(inv_off["TotalDPS"], rel=1e-3)
    assert inv_off2["TotalDPS"] == pytest.approx(inv_off["TotalDPS"], rel=1e-6)
    legacy_bridge.set_patch_overlay("1.0")


def test_audit_1_0_deep_drift_and_anti_synergy_alerts() -> None:
    """Verify all high-signal 1.0 drift & anti-synergy checks in audit.py and hc_audit.py."""
    stats = BuildStats(
        level=92,
        class_name="Witch",
        ascendancy_name="Infernalist",
        main_skill="Rake",
        active_skills=["Rake", "Tame Beast"],
        keystones=["Pain Attunement"],
        ascendancy_notables=[
            "Beidat's Gaze",
            "Beidat's Hand",
            "Beidat's Will",
            "Mind Phylacteries",
            "Sacred Flow",
        ],
        total_dps=120_000.0,
        combined_dps=120_000.0,
        life=2500.0,
        life_unreserved=25.0,
        energy_shield=3000.0,
    )
    skills_block = {
        "socketGroups": [
            {
                "enabled": True,
                "mainActiveSkillName": "Rake",
                "gems": [
                    {"name": "Rake", "isSupport": False, "enabled": True},
                    {"name": "Rakiata's Flow", "isSupport": True, "enabled": True},
                ],
            },
            {
                "enabled": True,
                "gems": [{"name": "Tame Beast", "isSupport": False, "enabled": True}],
            },
        ]
    }
    items = [
        {
            "slot": "Weapon 1",
            "name": "Fast Crossbow",
            "baseName": "Dyad Crossbow",
            "type": "Crossbow",
            "raw": "28% increased Reload Speed",
        },
        {
            "slot": "Belt",
            "name": "Coward's Legacy",
            "baseName": "Mail Belt",
            "type": "Belt",
            "rarity": "UNIQUE",
            "raw": "You count as on Low Life",
        },
        {
            "slot": "Body Armour",
            "name": "Pragmatism",
            "baseName": "Maji Platemail",
            "type": "Body Armour",
            "rarity": "UNIQUE",
            "runes": ["Fox Idol"],
            "raw": "Charms cannot be used\nRune: Fox Idol",
        },
        {
            "slot": "Helmet",
            "name": "Legacy of Elevore",
            "baseName": "Lace Hood",
            "type": "Helmet",
            "raw": "Legacy of Elevore",
        },
        {
            "slot": "Charm 1",
            "name": "Staunching Charm",
            "baseName": "Staunching Charm",
            "type": "Charm",
            "raw": "Used when you start Bleeding",
        },
        {
            "slot": "Ring 1",
            "name": "Wasted Breach",
            "baseName": "Breach Ring",
            "type": "Ring",
            "quality": 50,
            "raw": "+20% to Maximum Quality (fractured)",
        },
    ]

    drifts = _detect_pob2_1_0_calc_drift(
        stats,
        skills_block,
        items=items,
        loaded_tree_version="0_5",
        patch_overlay="1.0",
        lang="en",
    )
    by_code = {w.code: w for w in drifts}
    for expected in (
        "pob2_1_0_drift_rakiatas_flow",
        "pob2_1_0_drift_rake_bleed",
        "pob2_1_0_drift_crossbow_reload_fix",
        "pob2_1_0_drift_companion_caps",
        "pob2_1_0_anti_synergy_cowards_pain_attunement",
        "pob2_1_0_anti_synergy_pragmatism_charms",
        "pob2_1_0_anti_synergy_breach_ring_essence",
        "pob2_1_0_drift_fox_idol_body",
        "pob2_1_0_anti_synergy_triple_beidat_99",
    ):
        assert expected in by_code, f"Missing expected audit alert: {expected}"

    assert "Rake" in by_code["pob2_1_0_drift_rakiatas_flow"].reason
    assert by_code["pob2_1_0_drift_rake_bleed"].severity == "high"
    assert by_code["pob2_1_0_anti_synergy_cowards_pain_attunement"].severity == "high"
    assert by_code["pob2_1_0_anti_synergy_pragmatism_charms"].severity == "high"
    assert "Legacy of Elevore" in by_code["pob2_1_0_anti_synergy_pragmatism_charms"].reason
    assert "Mind Phylacteries" in by_code["pob2_1_0_anti_synergy_pragmatism_charms"].reason
    assert "Sacred Flow" in by_code["pob2_1_0_anti_synergy_pragmatism_charms"].reason
    assert by_code["pob2_1_0_anti_synergy_breach_ring_essence"].severity == "medium"
    assert by_code["pob2_1_0_anti_synergy_triple_beidat_99"].severity == "high"

    # HC Audit also raises critical risks for Coward's+Pain Attunement and 3x Beidat 99%
    hc_risks, _, _ = _evaluate_hc_rip_risks(
        stats, items=items, loaded_tree_version="0_5", lang="en"
    )
    hc_ids = {r.risk_id: r for r in hc_risks}
    assert "cowards_legacy_pain_attunement_crit_rip" in hc_ids
    assert hc_ids["cowards_legacy_pain_attunement_crit_rip"].severity == "critical"
    assert "infernalist_triple_beidat_99_lethal" in hc_ids
    assert hc_ids["infernalist_triple_beidat_99_lethal"].severity == "critical"

    # Negative / zero-false-positive checks:
    # - Crit immunity (The Brass Dome) suppresses Coward's+Pain Attunement rip alert
    # - Shaman Wisdom of the Maji suppresses non-Shaman Fox Idol Body Armour alert
    # - 2x Beidat (66% Auto-Low-Life) does NOT fire triple-Beidat lethal alert
    # - Non-Breach Ring with +20% to Maximum Quality does NOT fire Breach Ring trap
    # - Loyal Hellhound does NOT fire Companion caps alert; Armour Breaker does NOT fire Rake alert
    safe_stats = BuildStats(
        level=90,
        ascendancy_name="Shaman",
        main_skill="Armour Breaker",
        active_skills=["Armour Breaker", "Loyal Hellhound"],
        keystones=["Pain Attunement"],
        ascendancy_notables=["Wisdom of the Maji", "Beidat's Gaze", "Beidat's Hand"],
    )
    safe_items = [
        {
            "slot": "Body Armour",
            "name": "The Brass Dome",
            "baseName": "Champion Cuirass",
            "type": "Body Armour",
            "runes": ["Fox Idol"],
            "raw": "Take no Extra Damage from Critical Hits\nRune: Fox Idol",
        },
        {
            "slot": "Belt",
            "name": "Coward's Legacy",
            "baseName": "Mail Belt",
            "type": "Belt",
            "raw": "You count as on Low Life",
        },
        {
            "slot": "Ring 1",
            "name": "Good Ruby Ring",
            "baseName": "Ruby Ring",
            "type": "Ring",
            "raw": "+20% to Maximum Quality (fractured)",
        },
    ]
    safe_drifts = _detect_pob2_1_0_calc_drift(
        safe_stats, None, items=safe_items, loaded_tree_version="0_5", lang="en"
    )
    safe_codes = {w.code for w in safe_drifts}
    for banned in (
        "pob2_1_0_anti_synergy_cowards_pain_attunement",
        "pob2_1_0_drift_fox_idol_body",
        "pob2_1_0_anti_synergy_triple_beidat_99",
        "pob2_1_0_anti_synergy_breach_ring_essence",
        "pob2_1_0_drift_companion_caps",
        "pob2_1_0_drift_rake_bleed",
    ):
        assert banned not in safe_codes, f"Unexpected false-positive alert: {banned}"


def test_native_1_0_mechanics_decoupling_and_third_weapon_set_ab(
    live_bridge: Pob2Bridge,
) -> None:
    """Verify PoB2 native 1.0 tree/mechanics + decoupled overlay + #2684 weaponSet ABI."""
    live_bridge.set_patch_overlay("1.0")
    pong = live_bridge.ping()
    assert pong["treeVersion"] == "1_0"
    assert pong["hasNativeTree10"] is True
    assert pong["hasNative10Data"] is True
    assert pong["tree10OverlayActive"] is False
    assert pong["patchOverlay"] == "off"

    club = "Rarity: NORMAL\nWooden Club\nImplicits: 0\n"
    bow = "Rarity: NORMAL\nCrude Bow\nImplicits: 0\n"
    wand = (
        "Rarity: RARE\n"
        "Arcane Test Wand\n"
        "Withered Wand\n"
        "Implicits: 0\n"
        "100% increased Spell Damage\n"
    )

    # 1. Native ES -> Stun/Ailment Threshold (#2704) and cross-slot isolation
    p_ew = _connected_path_to_keystone(3894, class_name="Witch", tree_version="1_0")
    xml_ew = _minimal_pob_xml_with_nodes(
        nodes=p_ew,
        tree_version="1_0",
        skills=[("Arc", [])],
        custom_mods="+100 to maximum Energy Shield\n+3000 to maximum Mana",
    )
    xml_ew_high_es = _minimal_pob_xml_with_nodes(
        nodes=p_ew,
        tree_version="1_0",
        skills=[("Arc", [])],
        custom_mods="+3100 to maximum Energy Shield\n+3000 to maximum Mana",
    )
    live_bridge.call("load_build_xml", {"slot": "v25_ew", "xml": xml_ew})
    ew_before = live_bridge.call("get_build_summary", {"slot": "v25_ew"})["stats"]
    live_bridge.call("load_build_xml", {"slot": "v25_ew_high_es", "xml": xml_ew_high_es})
    ew_high_es = live_bridge.call("get_build_summary", {"slot": "v25_ew_high_es"})["stats"]
    ew_after = live_bridge.call("get_build_summary", {"slot": "v25_ew"})["stats"]
    assert ew_high_es["StunThreshold"] > ew_before["StunThreshold"]
    assert ew_high_es["AilmentThreshold"] > ew_before["AilmentThreshold"]
    assert ew_after["StunThreshold"] == pytest.approx(ew_before["StunThreshold"], abs=1e-6)
    assert ew_after["AilmentThreshold"] == pytest.approx(ew_before["AilmentThreshold"], abs=1e-6)

    # 2. Native #2705 Charge-consumed (Frenetic 40270), Flask-used (Potent Port 28195),
    #    Martial Weapon (Spellblade 49984), and #2706 Combat-state (Buried Blades 9675)
    p_sb = _connected_path_to_keystone(49984, class_name="Witch", tree_version="1_0")
    live_bridge.call(
        "load_build_xml",
        {
            "slot": "v25_sb_club",
            "xml": _minimal_pob_xml_with_nodes(
                nodes=p_sb, tree_version="1_0", items=[(1, "Weapon 1", club)]
            ),
        },
    )
    live_bridge.call(
        "load_build_xml",
        {
            "slot": "v25_sb_wand",
            "xml": _minimal_pob_xml_with_nodes(
                nodes=p_sb,
                tree_version="1_0",
                items=[(1, "Weapon 1", "Rarity: NORMAL\nWithered Wand\nImplicits: 0\n")],
            ),
        },
    )
    sb_club_dps = live_bridge.call("get_build_summary", {"slot": "v25_sb_club"})["stats"][
        "TotalDPS"
    ]
    sb_wand_dps = live_bridge.call("get_build_summary", {"slot": "v25_sb_wand"})["stats"][
        "TotalDPS"
    ]
    assert sb_club_dps > sb_wand_dps * 1.25

    p_pp = _connected_path_to_keystone(28195, class_name="Witch", tree_version="1_0")
    live_bridge.call(
        "load_build_xml",
        {"slot": "v25_pp_no", "xml": _minimal_pob_xml_with_nodes(nodes=p_pp, tree_version="1_0")},
    )
    live_bridge.call(
        "load_build_xml",
        {
            "slot": "v25_pp_yes",
            "xml": _minimal_pob_xml_with_nodes(
                nodes=p_pp,
                tree_version="1_0",
                config_inputs={"conditionUsingManaFlask": ("boolean", "true")},
            ),
        },
    )
    assert (
        live_bridge.call("get_build_summary", {"slot": "v25_pp_yes"})["stats"]["TotalDPS"]
        > live_bridge.call("get_build_summary", {"slot": "v25_pp_no"})["stats"]["TotalDPS"] * 1.15
    )

    p_bb = _connected_path_to_keystone(9675, class_name="Witch", tree_version="1_0")
    live_bridge.call(
        "load_build_xml",
        {"slot": "v25_bb_no", "xml": _minimal_pob_xml_with_nodes(nodes=p_bb, tree_version="1_0")},
    )
    live_bridge.call(
        "load_build_xml",
        {
            "slot": "v25_bb_yes",
            "xml": _minimal_pob_xml_with_nodes(
                nodes=p_bb,
                tree_version="1_0",
                config_inputs={"multiplierBuriedBladesInPresence": ("number", "1")},
            ),
        },
    )
    assert (
        live_bridge.call("get_build_summary", {"slot": "v25_bb_yes"})["stats"]["TotalDPS"]
        > live_bridge.call("get_build_summary", {"slot": "v25_bb_no"})["stats"]["TotalDPS"] * 1.05
    )

    # 3. Native #2698 Trarthan Ingenuity (33420): Grenade with Club ON vs OFF vs Wand
    p_ti = _connected_path_to_keystone(33420, class_name="Witch", tree_version="1_0")
    live_bridge.call(
        "load_build_xml",
        {
            "slot": "v25_ti_off",
            "xml": _minimal_pob_xml_with_nodes(
                tree_version="1_0",
                skills=[("Explosive Grenade", [])],
                items=[(1, "Weapon 1", club)],
            ),
        },
    )
    live_bridge.call(
        "load_build_xml",
        {
            "slot": "v25_ti_club",
            "xml": _minimal_pob_xml_with_nodes(
                nodes=p_ti,
                tree_version="1_0",
                skills=[("Explosive Grenade", [])],
                items=[(1, "Weapon 1", club)],
            ),
        },
    )
    live_bridge.call(
        "load_build_xml",
        {
            "slot": "v25_ti_wand",
            "xml": _minimal_pob_xml_with_nodes(
                nodes=p_ti,
                tree_version="1_0",
                skills=[("Explosive Grenade", [])],
                items=[(1, "Weapon 1", wand)],
            ),
        },
    )
    assert live_bridge.call("get_build_summary", {"slot": "v25_ti_off"})["stats"]["FullDPS"] == 0
    assert live_bridge.call("get_build_summary", {"slot": "v25_ti_club"})["stats"]["FullDPS"] > 0
    assert live_bridge.call("get_build_summary", {"slot": "v25_ti_wand"})["stats"]["FullDPS"] == 0

    # 4. Native #2703 Arcane Archery (55208): single 50% less scaling (ZERO double-apply!)
    p_aa = _connected_path_to_keystone(55208, class_name="Witch", tree_version="1_0")
    live_bridge.call(
        "load_build_xml",
        {
            "slot": "v25_aa_nowand",
            "xml": _minimal_pob_xml_with_nodes(
                nodes=p_aa, tree_version="1_0", items=[(1, "Weapon 1", bow)]
            ),
        },
    )
    live_bridge.call(
        "load_build_xml",
        {
            "slot": "v25_aa_wand",
            "xml": _minimal_pob_xml_with_nodes(
                nodes=p_aa,
                tree_version="1_0",
                items=[(1, "Weapon 1", bow), (2, "Weapon 2", wand)],
            ),
        },
    )
    aa_0 = live_bridge.call("get_build_summary", {"slot": "v25_aa_nowand"})["stats"]["TotalDPS"]
    aa_w = live_bridge.call("get_build_summary", {"slot": "v25_aa_wand"})["stats"]["TotalDPS"]
    # 100% inc Spell Damage wand halved once -> +50% inc (NOT +25% double-applied)
    assert aa_w / aa_0 == pytest.approx(1.462, rel=0.05)

    # 5. Native #2684 Third Weapon Set ABI (weaponSet=2 swap + Gain an additional Weapon Set)
    live_bridge.call(
        "load_build_xml",
        {
            "slot": "v25_ws2",
            "xml": _minimal_pob_xml(
                tree_version="1_0",
                weapon_set=2,
                items=[(1, "Weapon 1", club), (2, "Weapon 1 Swap", wand)],
            ),
        },
    )
    sm_ws2 = live_bridge.call("get_build_summary", {"slot": "v25_ws2", "includeWeaponSwap": True})
    assert sm_ws2["skills"]["itemTabWeaponSet"] == 2
    assert sm_ws2["skills"]["socketGroups"][0]["weaponSet3"] is True
    assert sm_ws2["weaponSwap"]["activeSet"] == 2
    assert sm_ws2["weaponSwap"]["alternateSet"] == 1
    assert sm_ws2["weaponSwap"]["weaponSetCount"] == 2
    assert sm_ws2["weaponSwap"]["weaponSet3Passives"] == 0
    assert sm_ws2["stats"]["TotalDPS"] > sm_ws2["weaponSwap"]["alternateStats"]["TotalDPS"] * 1.8

    live_bridge.call(
        "load_build_xml",
        {
            "slot": "v25_ws3",
            "xml": _minimal_pob_xml(
                tree_version="1_0",
                weapon_set=3,
                items=[
                    (1, "Weapon 1", club),
                    (2, "Weapon 1 Swap", club),
                    (3, "Weapon 1 Set 3", wand),
                ],
                custom_mods="Gain an additional Weapon Set",
            ),
        },
    )
    sm_ws3 = live_bridge.call("get_build_summary", {"slot": "v25_ws3", "includeWeaponSwap": True})
    assert sm_ws3["skills"]["itemTabWeaponSet"] == 3
    assert sm_ws3["weaponSwap"]["weaponSetCount"] == 3
    assert sm_ws3["stats"]["TotalDPS"] > sm_ws3["weaponSwap"]["alternateStats"]["TotalDPS"] * 1.8
    assert {entry["set"] for entry in sm_ws3["weaponSwap"]["alternateSets"]} == {1, 2}
    assert "weaponSet1NodeIds" in sm_ws3["tree"]
    assert "weaponSet2NodeIds" in sm_ws3["tree"]
    assert "weaponSet3NodeIds" in sm_ws3["tree"]

    # With activeSet=1 and 3 weapon sets unlocked, Set 3 is evaluated in alternateSets
    live_bridge.call(
        "load_build_xml",
        {
            "slot": "v25_ws1_with_ws3",
            "xml": _minimal_pob_xml(
                tree_version="1_0",
                weapon_set=1,
                items=[
                    (1, "Weapon 1", club),
                    (2, "Weapon 1 Set 3", wand),
                ],
                custom_mods="Gain an additional Weapon Set",
            ),
        },
    )
    sm_ws1_3 = live_bridge.call(
        "get_build_summary", {"slot": "v25_ws1_with_ws3", "includeWeaponSwap": True}
    )
    assert sm_ws1_3["weaponSwap"]["activeSet"] == 1
    assert sm_ws1_3["weaponSwap"]["alternateSet"] == 3
    alt_by_set = {entry["set"]: entry["stats"] for entry in sm_ws1_3["weaponSwap"]["alternateSets"]}
    assert 3 in alt_by_set
    assert alt_by_set[3]["TotalDPS"] > sm_ws1_3["stats"]["TotalDPS"] * 1.8


def test_rank_passive_notables_fast_env_and_defence_only_parity(
    live_bridge: Pob2Bridge,
) -> None:
    """`rank_passive_notables` resets 1.0 flags on fastEnv reuse and matches exact TotalEHP."""
    es_body = (
        "Rarity: RARE\n"
        "Regalia\n"
        "Vile Robe\n"
        "Implicits: 0\n"
        "+250 to maximum Energy Shield\n"
        "+80 to maximum Life\n"
        "+40% to Fire Resistance\n"
        "+40% to Cold Resistance\n"
        "+40% to Lightning Resistance\n"
    )
    xml = _minimal_pob_xml_with_nodes(
        nodes=[44871, 56216, 9485, 60685],
        class_name="Witch",
        tree_version="1_0",
        skills=[("Arc", []), ("Cast on Critical", ["Comet"])],
        items=[(1, "Body Armour", es_body)],
        custom_mods="10% increased maximum Energy Shield\n"
        "Pain Attunement\n"
        "Deal 20% more Damage for 8 seconds when you are Hit by an Enemy when on Low Life",
    )
    live_bridge.set_patch_overlay("1.0")
    live_bridge.call("load_build_xml", {"slot": "rank_ehp_10", "xml": xml})

    ranked = live_bridge.call(
        "rank_passive_notables",
        {
            "slot": "rank_ehp_10",
            "stat": "TotalEHP",
            "maxPathDist": 4,
            "sortBy": "perPoint",
            "topN": 5,
        },
    )
    assert ranked["elapsedMs"] < 10_000
    assert len(ranked["notables"]) > 0

    # Cross-check top ranked notable against full exact what_if (no fastEnv / no defence-only skip)
    top = ranked["notables"][0]
    path_ids = top["pathNodeIds"] or [top["nodeId"]]
    wf = BuildService(bridge=live_bridge).what_if(slot="rank_ehp_10", alloc_node_ids=path_ids)
    assert top["fullPathDelta"] == pytest.approx(wf.total_ehp_delta, abs=0.05)

    # Also verify offence ranking works cleanly after defence-only ranking restored calcs hooks
    ranked_dps = live_bridge.call(
        "rank_passive_notables",
        {
            "slot": "rank_ehp_10",
            "stat": "EffectiveDPS",
            "maxPathDist": 4,
            "sortBy": "perPoint",
            "topN": 5,
        },
    )
    assert ranked_dps["baseValue"] > 0
    assert len(ranked_dps["notables"]) > 0


def test_charm_duplicates_across_upstream_limit(live_bridge: Pob2Bridge) -> None:
    def fire_resist(names: tuple[str, ...]) -> float:
        xml = _minimal_pob_xml(
            tree_version="1_0",
            items=[
                (i, f"Charm {i}", f"Rarity: NORMAL\n{name} Charm\nImplicits: 0")
                for i, name in enumerate(names, 1)
            ],
            custom_mods="+4 Charm Slots",
            config_inputs={"conditionUsingCharm": ("boolean", "true")},
        )
        live_bridge.call("load_build_xml", {"slot": "duplicate_charms", "xml": xml})
        return live_bridge.call("get_build_summary", {"slot": "duplicate_charms"})["stats"][
            "FireResist"
        ]

    one = fire_resist(("Silver", "Golden", "Ruby"))
    assert fire_resist(("Silver", "Golden", "Ruby", "Ruby")) == one
    assert fire_resist(("Silver", "Ruby", "Ruby", "Golden")) == one


def test_hc_charm_trigger_requires_active_usable_slot(live_bridge: Pob2Bridge) -> None:
    from poe2brain.pob.hc_audit import audit_hc_readiness
    from poe2brain.pob.service import BuildService

    service = BuildService(bridge=live_bridge)
    for limit, active, expected in [
        (0, True, False),
        (1, True, False),
        (2, False, False),
        (2, True, True),
    ]:
        xml = _minimal_pob_xml(
            tree_version="1_0",
            items=[(1, "Charm 2", "Rarity: NORMAL\nAntidote Charm\nImplicits: 0")],
            custom_mods=f"+{limit} Charm Slots",
        )
        if not active:
            xml = xml.replace('active="true"', 'active="false"')
        service.load_build(xml, slot="hc_charms")
        report = audit_hc_readiness(
            service, slot="hc_charms", top_defensive_nodes=0, death_recap="Lethal: Poison 100/s"
        )
        assert report.death_recap_analysis["layers"][0]["charm_active"] is expected
