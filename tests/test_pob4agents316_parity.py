# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Regression tests for PoE2 1.0 compatibility fixes (WeGame quest hashes, Master at Arms points,
PoE2DB <WeaponSet3> export handling, and Unique multi-Desecrated item parsing).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch
from xml.etree import ElementTree as ET

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.crafting.pool import ModPoolEngine
from poe2brain.i18n.catalog import get_locale_catalog
from poe2brain.models.items import ItemRarity, ModDomain
from poe2brain.ninja.xml_inspector import decode_pob2_code_to_xml
from poe2brain.pob.build_state import (
    execute_pob_export,
    inspect_xml_weapon_sets,
    strip_weapon_set_from_xml,
)
from poe2brain.pob.guide_xml import (
    GuideBuildSpec,
    GuideGemSpec,
    GuideSkillGroup,
    synthesize_pob2_xml,
)
from poe2brain.pob.service import BuildService
from poe2brain.pob.tree_ops import analyze_weapon_set_tree
from poe2brain.pob.wegame import _quest_config_inputs, wegame_bundle_to_pob2_xml
from poe2brain.trade.advisor import TradeAdvisor
from poe2brain.trade.item_parser import parse_clipboard_item

FIXED_QUEST_HASHES = [
    34570,  # Act 1 Clearfell Beira (+10% Cold Res)
    46213,  # Act 1 Freythorn King in the Mists (+30 Spirit)
    17386,  # Act 1 Ogham Manor Candlemass (+20 max Life)
    49308,  # Act 2 Spires of Deshar Sisters of Garukhan (+10% Lightning Res)
    14354,  # Act 3 Azak Bog Ignagduk (+30 Spirit)
    49123,  # Act 3 Jiquani's Machinarium Blackjaw (+10% Fire Res)
    9654,  # Act 4 Eye of Hinekora Silent Hall (5% inc max Mana)
    48343,  # Interlude 2 Khari Crossing Molten Shrine (5% inc max Life)
    55625,  # Interlude 3 Kriar Village Lythara (+40 Spirit)
]

CHOICE_QUEST_HASHES = [
    22820,  # Clan Relics (Medallion)
    52660,  # Venom Draught
    61963,  # Karui Lesson (Tribal Medicine)
    30762,  # Tattoo of Tawhoa
    61559,  # Tattoo of Tasalio
    7855,  # Tattoo of Ngamahu
    64768,  # Goddess of Justice
]

ALL_FIXED_QUEST_VARS = {
    "questAct 1ClearfellBeira",
    "questAct 1FreythornKing In The Mists",
    "questAct 1Ogham ManorCandlemass",
    "questAct 2Spires of DesharSisters of Garukhan Shrine",
    "questAct 3Azak BogIgnagduk",
    "questAct 3Jiquani's MachinariumBlackjaw",
    "questAct 4Eye of HinekoraSilent Hall",
    "questInterlude 2Khari CrossingMolten Shrine",
    "questInterlude 3Kriar VillageLythara",
}


def _wegame_duelist_bundle(
    *,
    hashes: list[int],
    quest_stats: list[str] | None = None,
    skill_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "roleInfo": {"role": {"name": "DuelistQuest10", "level": 93, "class_name": "武器大师"}},
        "talentTree": {
            "talent_tree": {
                "hashes": hashes,
                "specialisations": {"set1": [], "set2": [], "set3": []},
                "skill_overrides": skill_overrides or {},
                "quest_stats": quest_stats if quest_stats is not None else [],
            }
        },
        "equipments": {"equipments": []},
        "skills": {"skills": []},
        "jewels": {"jewel_data": "[]"},
    }


def _config_inputs_map(xml_text: str) -> tuple[dict[str, str], dict[str, str]]:
    root = ET.fromstring(xml_text)
    bools: dict[str, str] = {}
    strings: dict[str, str] = {}
    for inp in root.findall("./Config/ConfigSet/Input"):
        name = inp.get("name") or ""
        if inp.get("boolean") is not None:
            bools[name] = str(inp.get("boolean"))
        if inp.get("string") is not None:
            strings[name] = str(inp.get("string"))
    return bools, strings


# ---------------------------------------------------------------------------
# 1. WeGame 1.0 QuestFlagRewardPassive* hashes
# ---------------------------------------------------------------------------


def test_wegame_1_0_fixed_and_null_choice_quest_hashes() -> None:
    """All 16 hidden WeGame 1.0 quest hashes strip cleanly; 9 fixed apply, 7 null choices warn."""
    bundle = _wegame_duelist_bundle(
        hashes=[50986, 59779, *FIXED_QUEST_HASHES, *CHOICE_QUEST_HASHES],
        quest_stats=[],
        skill_overrides={str(h): None for h in CHOICE_QUEST_HASHES},
    )
    notes: list[str] = []
    xml_text, _ = wegame_bundle_to_pob2_xml(bundle, notes=notes)

    root = ET.fromstring(xml_text)
    spec = root.find("./Tree/Spec")
    assert spec is not None
    spec_nodes = {int(n) for n in (spec.get("nodes") or "").split(",") if n}
    assert 50986 in spec_nodes
    assert 59779 in spec_nodes
    assert spec_nodes.isdisjoint(set(FIXED_QUEST_HASHES) | set(CHOICE_QUEST_HASHES))

    # Zero false unknown_passive_nodes warnings from the 16 quest hashes
    assert not any("unknown_passive_nodes" in n for n in notes)
    meta = root.find("./Poe2Brain")
    assert meta is not None
    assert "unknown_passive_nodes" not in (meta.get("unmodeled") or "")

    # All 9 fixed campaign rewards enabled cleanly (+100 Spirit, resists, life, mana)
    bools, strings = _config_inputs_map(xml_text)
    enabled = {k for k, v in bools.items() if v == "true"}
    assert ALL_FIXED_QUEST_VARS.issubset(enabled)

    # Zero guessing on null choice overrides + explicit Config verification note
    assert not any(k.startswith("questAct ") for k in strings)
    assert any("Config" in n and "Clan Relics" in n and "Goddess of Justice" in n for n in notes)


def test_wegame_1_0_hybrid_quest_stats_and_hashes_no_double_match() -> None:
    """Pre-locking a fixed hash deducts its stat so identical-stat quests cannot double-match."""
    catalog = get_locale_catalog()
    # Freythorn (+30 Spirit) confirmed via hash AND echoed as "+30 to Spirit" in quest_stats ->
    # must NOT also match Ignagduk (+30 Spirit).
    inputs_same, _ = _quest_config_inputs(
        ["+30 [Spirit|精魂]"],
        catalog.quests,
        confirmed_vars={"questAct 1FreythornKing In The Mists"},
    )
    enabled_same = {var for var, typ, val in inputs_same if typ == "boolean" and val == "true"}
    assert enabled_same == {"questAct 1FreythornKing In The Mists"}

    # Freythorn (+30) via hash + "+60 to Spirit" in quest_stats -> matches Freythorn + Ignagduk.
    inputs_both, _ = _quest_config_inputs(
        ["+60 [Spirit|精魂]"],
        catalog.quests,
        confirmed_vars={"questAct 1FreythornKing In The Mists"},
    )
    enabled_both = {var for var, typ, val in inputs_both if typ == "boolean" and val == "true"}
    assert enabled_both == {
        "questAct 1FreythornKing In The Mists",
        "questAct 3Azak BogIgnagduk",
    }

    # Un-echoed confirmed fixed hash (34570: Beira +10% Cold Res) + choice reward sharing the
    # same normalized stat key in quest_stats (61559: Tasalio +5% Cold Res) -> Beira stays true
    # AND does NOT wipe the 5% Cold Res belonging to Tasalio!
    bundle_unechoed = _wegame_duelist_bundle(
        hashes=[50986, 34570, 61559],
        quest_stats=["+5% to Cold Resistance"],
        skill_overrides={"61559": None},
    )
    notes_unechoed: list[str] = []
    xml_unechoed, _ = wegame_bundle_to_pob2_xml(bundle_unechoed, notes=notes_unechoed)
    bools_u, strings_u = _config_inputs_map(xml_unechoed)
    assert bools_u.get("questAct 1ClearfellBeira") == "true"
    assert (
        strings_u.get("questAct 4Halls Of The DeadTasalio's Test")
        == "+5% to Cold Resistance"
    )
    assert not any("Tattoo of Tasalio" in n for n in notes_unechoed)

    # Hybrid echoed case: both Beira (+10% Cold Res) and Tasalio (+5% Cold Res) echoed in
    # quest_stats (+15% total) -> Beira consumes 10% and Tasalio still matches +5%.
    bundle_echoed = _wegame_duelist_bundle(
        hashes=[50986, 34570, 61559],
        quest_stats=["+15% to Cold Resistance"],
        skill_overrides={"61559": None},
    )
    xml_echoed, _ = wegame_bundle_to_pob2_xml(bundle_echoed)
    bools_e, strings_e = _config_inputs_map(xml_echoed)
    assert bools_e.get("questAct 1ClearfellBeira") == "true"
    assert (
        strings_e.get("questAct 4Halls Of The DeadTasalio's Test")
        == "+5% to Cold Resistance"
    )

    # Hybrid echoed fixed-only case: Beira (+10% Cold Res) echoed in quest_stats WITHOUT Tasalio
    # -> Beira consumes 10% so Tasalio (+5%) is NOT falsely matched.
    bundle_fixed_only = _wegame_duelist_bundle(
        hashes=[50986, 34570],
        quest_stats=["+10% to Cold Resistance"],
    )
    xml_fixed_only, _ = wegame_bundle_to_pob2_xml(bundle_fixed_only)
    bools_f, strings_f = _config_inputs_map(xml_fixed_only)
    assert bools_f.get("questAct 1ClearfellBeira") == "true"
    assert "questAct 4Halls Of The DeadTasalio's Test" not in strings_f


def test_wegame_1_0_choice_quest_non_null_skill_overrides_resolve() -> None:
    """Non-null choice skill_overrides merge stats + granted* into PoB2 choice Config inputs."""
    bundle = _wegame_duelist_bundle(
        hashes=[50986, 59779, 52660, 30762, 64768],
        quest_stats=[],
        skill_overrides={
            "52660": {"stats": ["25% increased Mana Regeneration Rate"]},
            "30762": {"grantedDexterity": 5, "stats": []},
            "64768": {"stats": ["无法识别的神秘奖励词缀"]},
        },
    )
    notes: list[str] = []
    xml_text, _ = wegame_bundle_to_pob2_xml(bundle, notes=notes)
    _bools, strings = _config_inputs_map(xml_text)

    assert (
        strings.get("questAct 3Venom CryptsVenom Draught")
        == "25% increased Mana Regeneration Rate"
    )
    assert strings.get("questAct 4Halls Of The DeadTawhoa's Test") == "+5 to Dexterity"
    assert any("未能自动翻译" in n and "无法识别的神秘奖励词缀" in n for n in notes)


def test_wegame_1_0_quest_hashes_stripped_even_without_tree() -> None:
    """Quest reward hashes never leak into <Spec nodes> even when passive tree is unavailable."""
    bundle = _wegame_duelist_bundle(hashes=[50986, *FIXED_QUEST_HASHES[:3]], quest_stats=[])
    with patch("poe2brain.pob.wegame.try_load_passive_tree", return_value=None):
        xml_text, _ = wegame_bundle_to_pob2_xml(bundle)
    root = ET.fromstring(xml_text)
    spec = root.find("./Tree/Spec")
    assert spec is not None
    spec_nodes = {int(n) for n in (spec.get("nodes") or "").split(",") if n}
    assert spec_nodes == {50986}


def test_wegame_1_0_fixed_quest_hashes_roundtrip_live_pob2(
    shared_pob_service: BuildService,
) -> None:
    """Live PoB2 loads a WeGame 1.0 bundle with hash-only fixed rewards and yields 100 Spirit."""
    bundle = _wegame_duelist_bundle(
        hashes=[50986, 59779, *FIXED_QUEST_HASHES],
        quest_stats=[],
    )
    xml_text, _ = wegame_bundle_to_pob2_xml(bundle)
    stats = shared_pob_service.load_build(xml_text, slot="wegame_q10_rt")
    assert stats.spirit_total == pytest.approx(100.0)


# ---------------------------------------------------------------------------
# 2. Master at Arms (3 weapon sets) passive & Ascendancy point counting
# ---------------------------------------------------------------------------


def _master_at_arms_xml(*, include_ws3: bool = True) -> str:
    # Connected Duelist (50986) + Master at Arms (62386) tree in 1_0:
    # Base normal (2 pts): 59779, 59915
    # WS1 (2 paid + 1 free): 11311, 38057, 8478 (Weapon Mastery: Malice, isFreeAllocate=true)
    # WS2 (2 paid + 1 free): 42350, 61438, 13437 (Weapon Mastery: Conviction, isFreeAllocate=true)
    # WS3 (3 paid + 1 free): 97, 2455, 48588, 18262 (Weapon Mastery: Consideration, free)
    # Ascendancy paid (8 pts): 34463, 50042 (Manifold Master), 42459, 635, 45394, 30726, 1276, 27144
    spec = GuideBuildSpec(
        title="MasterAtArmsPoints",
        class_name="Duelist",
        ascendancy_name="Master at Arms",
        level=93,
        passive_node_ids=[
            50986,
            59779,
            59915,
            62386,
            34463,
            50042,
            42459,
            635,
            45394,
            30726,
            1276,
            27144,
        ],
        weapon_set1_node_ids=[11311, 38057, 8478],
        weapon_set2_node_ids=[42350, 61438, 13437],
        weapon_set3_node_ids=[97, 2455, 48588, 18262] if include_ws3 else [],
        skill_groups=[GuideSkillGroup(gems=[GuideGemSpec(name="Spark")])],
    )
    return synthesize_pob2_xml(spec)


def test_master_at_arms_3_weapon_sets_and_free_nodes_point_counting(
    shared_pob_service: BuildService,
) -> None:
    """Free Weapon Mastery nodes never inflate WS budgets; net passives & 8/8 Asc stay exact."""
    # 3-weapon-set Master at Arms build
    slot3 = "maa_points_3ws"
    shared_pob_service.load_build(_master_at_arms_xml(include_ws3=True), slot=slot3)
    summary3 = shared_pob_service.bridge.call(
        "get_build_summary", {"slot": slot3, "includeWeaponSwap": True}
    )
    char3 = summary3["character"]
    tree3 = summary3["tree"]
    ws3 = summary3["weaponSwap"]

    # Free Weapon Mastery nodes (8478, 13437, 18262) stay visible in weaponSet*NodeIds
    # but must NOT inflate WS1/WS2/WS3 point budgets or ws*_points_used.
    assert ws3["weaponSet1Passives"] == 2
    assert ws3["weaponSet2Passives"] == 2
    assert ws3["weaponSet3Passives"] == 3
    assert tree3["weaponSet1NodeIds"] == [8478, 11311, 38057]
    assert tree3["weaponSet2NodeIds"] == [13437, 42350, 61438]
    assert tree3["weaponSet3NodeIds"] == [97, 2455, 18262, 48588]
    assert {8478, 13437, 18262}.issubset(set(tree3["nonRefundableNodeIds"]))

    # Ascendancy points must remain 8 (never misassigned from WS3)
    assert char3["ascendancyPointsUsed"] == 8
    # Net passive points: 2 base + max(2, 2, 3) = 5 (NOT raw 9)
    assert char3["passivePointsUsed"] == 5

    ws_report = analyze_weapon_set_tree(shared_pob_service, slot=slot3)
    assert ws_report.ws1_points_used == 2
    assert ws_report.ws2_points_used == 2
    assert ws_report.ws3_points_used == 3

    # 2-weapon-set build parity (WS1=2, WS2=2, WS3=0 -> net passives = 2 + 2 = 4, asc = 8)
    slot2 = "maa_points_2ws"
    shared_pob_service.load_build(_master_at_arms_xml(include_ws3=False), slot=slot2)
    summary2 = shared_pob_service.bridge.call(
        "get_build_summary", {"slot": slot2, "includeWeaponSwap": True}
    )
    assert summary2["weaponSwap"]["weaponSet1Passives"] == 2
    assert summary2["weaponSwap"]["weaponSet2Passives"] == 2
    assert summary2["weaponSwap"]["weaponSet3Passives"] == 0
    assert summary2["character"]["ascendancyPointsUsed"] == 8
    assert summary2["character"]["passivePointsUsed"] == 4


# ---------------------------------------------------------------------------
# 3. PoE2DB <WeaponSet3> export warning & side-effect-free weapon-set stripping
# ---------------------------------------------------------------------------


_SAMPLE_WS3_EXPORT_XML = """<?xml version="1.0" encoding="UTF-8"?>
<PathOfBuilding2>
  <Build level="93" className="Duelist" ascendClassName="Master at Arms"/>
  <Tree activeSpec="1">
    <SocketIdURL nodeId="901"/>
    <SocketIdURL nodeId="902"/>
    <Spec title="Main" treeVersion="1_0" nodes="10,20,301,302,500,901,902">
      <WeaponSet1 nodes="20,500"/>
      <WeaponSet2 nodes="20"/>
      <WeaponSet3 nodes="301,302,500,901,902"/>
      <Overrides>
        <AttributeOverride strNodes="10,301,500" dexNodes="302" intNodes="20"/>
        <Override nodeId="301" dn="Custom"/>
        <Override nodeId="500" dn="Shared"/>
      </Overrides>
      <Sockets>
        <Socket nodeId="901" itemId="1"/>
        <Socket nodeId="902" itemId="2"/>
      </Sockets>
    </Spec>
    <Spec title="Alt" treeVersion="1_0" nodes="10,902">
      <Sockets>
        <Socket nodeId="902" itemId="2"/>
      </Sockets>
    </Spec>
  </Tree>
  <Items activeItemSet="1">
    <ItemSet id="1" weaponSet="3" useSecondWeaponSet="false"/>
  </Items>
</PathOfBuilding2>
"""


def test_strip_weapon_set3_preserves_shared_nodes_and_other_spec_sockets() -> None:
    """Stripping WS3 removes exclusive WS3 nodes/tags/overrides/orphaned sockets cleanly."""
    info = inspect_xml_weapon_sets(_SAMPLE_WS3_EXPORT_XML)
    assert info["has_weapon_set3"] is True
    assert info["ws3_count"] == 5

    stripped_xml, report = strip_weapon_set_from_xml(_SAMPLE_WS3_EXPORT_XML, 3)
    assert report["weapon_set"] == 3
    # 500 is shared with WeaponSet1 so it MUST be preserved; 301, 302, 901, 902 are exclusive to WS3
    assert report["removed_nodes"] == [301, 302, 901, 902]
    assert inspect_xml_weapon_sets(stripped_xml)["has_weapon_set3"] is False

    root = ET.fromstring(stripped_xml)
    spec1 = root.findall("./Tree/Spec")[0]
    assert spec1.find("WeaponSet3") is None
    assert spec1.get("nodes") == "10,20,500"
    attr_ov = spec1.find("./Overrides/AttributeOverride")
    assert attr_ov is not None
    assert attr_ov.get("strNodes") == "10,500"
    assert attr_ov.get("dexNodes") == ""
    assert attr_ov.get("intNodes") == "20"
    assert [ov.get("nodeId") for ov in spec1.findall("./Overrides/Override")] == ["500"]
    assert spec1.findall("./Sockets/Socket") == []

    # Socket 901 was orphaned -> removed from SocketIdURL; 902 is still in Alt spec -> kept.
    sock_urls = [el.get("nodeId") for el in root.findall("./Tree/SocketIdURL")]
    assert sock_urls == ["902"]

    # Active weaponSet="3" reset to "1"
    item_set = root.find("./Items/ItemSet")
    assert item_set is not None
    assert item_set.get("weaponSet") == "1"


def test_execute_pob_export_ws3_warning_and_side_effect_free_drop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """pob export warns on <WeaponSet3> and supports side-effect-free drop_weapon_set=3."""
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    snap = tmp_path / "pob_slots" / "ws3slot.xml"
    snap.parent.mkdir(parents=True, exist_ok=True)
    snap.write_text(_SAMPLE_WS3_EXPORT_XML, encoding="utf-8")

    class _DummyService:
        pass

    # 1. Default export emits PoE2DB compatibility warning for <WeaponSet3>
    res_warn = execute_pob_export(_DummyService(), "ws3slot", "code")  # type: ignore[arg-type]
    assert "warnings" in res_warn
    assert any("poe2db.tw" in w and "<WeaponSet3>" in w for w in res_warn["warnings"])
    assert "<WeaponSet3" in decode_pob2_code_to_xml(res_warn["exported"])

    # 2. Export with drop_weapon_set=3 strips WS3, suppresses warning, and leaves snapshot untouched
    res_drop = execute_pob_export(
        _DummyService(),  # type: ignore[arg-type]
        "ws3slot",
        "code",
        drop_weapon_set=3,
    )
    assert "warnings" not in res_drop
    assert res_drop["dropped_weapon_set"]["removed_nodes"] == [301, 302, 901, 902]
    assert "<WeaponSet3" not in decode_pob2_code_to_xml(res_drop["exported"])
    assert snap.read_text(encoding="utf-8") == _SAMPLE_WS3_EXPORT_XML

    # 3. CLI --drop-weapon-set 3 JSON check
    runner = CliRunner()
    with patch("poe2brain.cli.pob_cmds.get_build_service", return_value=_DummyService()):
        cli_warn = runner.invoke(
            app, ["pob", "export", "--slot", "ws3slot", "--format", "xml", "--json"]
        )
        assert cli_warn.exit_code == 0, cli_warn.output
        payload_warn = json.loads(cli_warn.stdout)
        assert any("poe2db.tw" in w for w in payload_warn["warnings"])

        cli_drop = runner.invoke(
            app,
            [
                "pob",
                "export",
                "--slot",
                "ws3slot",
                "--format",
                "xml",
                "--drop-weapon-set",
                "3",
                "--json",
            ],
        )
        assert cli_drop.exit_code == 0, cli_drop.output
        payload_drop = json.loads(cli_drop.stdout)
        assert "warnings" not in payload_drop
        assert "<WeaponSet3" not in payload_drop["exported"]

    # 4. MCP poe2_pob_export parity (warns by default, strips side-effect-free on drop_weapon_set=3)
    from poe2brain.mcp import common as mcp_common
    from poe2brain.mcp.pob_tools import poe2_pob_export

    with patch.object(mcp_common, "get_build_service", return_value=_DummyService()):
        mcp_warn = poe2_pob_export(slot="ws3slot", fmt="xml")
        assert any("poe2db.tw" in w for w in mcp_warn["warnings"])
        mcp_drop = poe2_pob_export(slot="ws3slot", fmt="xml", drop_weapon_set=3)
        assert "warnings" not in mcp_drop
        assert "<WeaponSet3" not in mcp_drop["exported"]
        assert snap.read_text(encoding="utf-8") == _SAMPLE_WS3_EXPORT_XML


# ---------------------------------------------------------------------------
# 4. Unique Abyssal multi-Desecrated item invariance (Heart of the Well)
# ---------------------------------------------------------------------------


def test_unique_multi_desecrated_heart_of_the_well_accepted_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Heart of the Well (4 Desecrated mods) parses, imports, and triages with zero false errors."""
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    heart_clipboard = (
        "Item Class: Jewels\n"
        "Rarity: Unique\n"
        "Heart of the Well\n"
        "Diamond\n"
        "--------\n"
        "Item Level: 82\n"
        "--------\n"
        "Gain 10% of Damage as Extra Fire Damage (desecrated)\n"
        "8% increased Attack Speed (desecrated)\n"
        "+12% to Critical Damage Bonus (desecrated)\n"
        "15% increased Mana Regeneration Rate (desecrated)\n"
    )
    parsed = parse_clipboard_item(heart_clipboard)
    assert parsed.rarity == ItemRarity.UNIQUE
    assert parsed.name == "Heart of the Well"
    assert len(parsed.mods) == 4
    assert all(m.domain == ModDomain.DESECRATED for m in parsed.mods)

    engine = ModPoolEngine()
    state = engine.parse_state_from_item(parsed)
    assert state.rarity == ItemRarity.UNIQUE
    assert len(state.mods) == 4
    assert all(m.is_desecrated for m in state.mods)

    triage = TradeAdvisor().triage_clipboard_dump([heart_clipboard], live_trade=False)
    assert triage.total_items == 1

    # WeGame Unique Abyssal jewel with 4 desecrated mod_descriptions (type == 2)
    bundle = {
        "roleInfo": {"role": {"name": "HeartTest", "level": 90, "class_name": "Duelist"}},
        "talentTree": {
            "talent_tree": {"hashes": [50986], "specialisations": {}, "quest_stats": []}
        },
        "equipments": {"equipments": []},
        "skills": {"skills": []},
        "jewels": {
            "jewel_data": json.dumps(
                [
                    {
                        "socket_id": "PassiveJewel_0",
                        "jewel": {
                            "display_name": "泉井之心",
                            "name": "宝钻",
                            "rarity": 3,
                            "level": 82,
                            "mod_descriptions": [
                                {
                                    "type": 2,
                                    "values": [
                                        "Gain 10% of Damage as Extra Fire Damage",
                                        "8% increased Attack Speed",
                                        "+12% to Critical Damage Bonus",
                                        "15% increased Mana Regeneration Rate",
                                    ],
                                }
                            ],
                        },
                    }
                ]
            )
        },
    }
    xml_text, _ = wegame_bundle_to_pob2_xml(bundle)
    assert xml_text.count("{desecrated}") == 4
    assert "Heart of the Well" in xml_text
