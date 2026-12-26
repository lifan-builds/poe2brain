# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for the self-retiring GGG 1.0.0 Lua passive tree compiler and runtime overlay."""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from poe2brain.config import BUNDLED_DATA_DIR
from poe2brain.pob.bridge import Pob2Bridge

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import sync_gamedata  # noqa: E402
from gamedata.tree_lua_compiler import (  # noqa: E402
    TREE_1_0_LUA_GZ_FILENAME,
    compile_ggg_1_0_tree_table,
    is_ggg_1_0_tree_export_payload,
    serialize_lua_value,
)


def _synthetic_ggg_1_0_payload() -> dict[str, Any]:
    return {
        "tree": "Default",
        "min_x": -1000,
        "min_y": -1000,
        "max_x": 1000,
        "max_y": 1000,
        "jewelSlots": [9001],
        "classes": [
            {"name": "Marauder", "base_str": 15, "base_dex": 7, "base_int": 7, "ascendancies": []},
            {
                "name": "Witch",
                "base_str": 7,
                "base_dex": 7,
                "base_int": 15,
                "ascendancies": [
                    {"id": "Witch3", "name": "Lich", "offsetX": 0, "offsetY": 0},
                    {
                        "id": "Witch3b",
                        "name": "Abyssal Lich",
                        "offsetX": 0,
                        "offsetY": 0,
                        "overridePairs": {"2001": 90001},
                    },
                ],
            },
            {
                "name": "Duelist",
                "base_str": 11,
                "base_dex": 11,
                "base_int": 7,
                "ascendancies": [
                    {"id": "Duelist1", "name": "Master at Arms", "offsetX": 0, "offsetY": 0},
                    {"id": "Duelist3", "name": None, "offsetX": 0, "offsetY": 0},
                ],
            },
        ],
        "groups": {
            "1": {"x": 0.0, "y": 0.0, "orbits": [0, 1], "nodes": ["100", "101", "9001"]},
            "2": {"x": 500.0, "y": 0.0, "orbits": [0, 1], "nodes": ["2000", "2001"]},
            "3": {"x": -500.0, "y": 0.0, "orbits": [0, 1], "nodes": ["3000", "3001"]},
        },
        "nodes": {
            "100": {
                "id": "WitchStart",
                "name": "Witch",
                "group": 1,
                "orbit": 0,
                "orbitIndex": 0,
                "x": 0.0,
                "y": 0.0,
                "classStartIndex": [1, 2],
                "out": ["101"],
            },
            "101": {
                "id": "AttrNode",
                "name": "Attribute",
                "group": 1,
                "orbit": 1,
                "orbitIndex": 0,
                "x": 0.0,
                "y": -82.0,
                "isGenericAttribute": True,
                "out": ["9001"],
            },
            "9001": {
                "id": "JewelSocket1",
                "name": "Jewel Socket",
                "group": 1,
                "orbit": 1,
                "orbitIndex": 3,
                "x": 82.0,
                "y": 0.0,
                "isJewelSocket": True,
                "out": [],
            },
            "9002": {
                "id": "voices_jewel_slot1",
                "name": "[SinisterJewelSockets|Sinister] [Jewel] Socket",
                "group": 1,
                "orbit": 1,
                "orbitIndex": 4,
                "x": -82.0,
                "y": 0.0,
                "isJewelSocket": True,
                "isBlighted": True,
                "stats": [],
                "out": [],
            },
            "2000": {
                "id": "AscendancyWitch3Start",
                "name": "Lich",
                "group": 2,
                "orbit": 0,
                "orbitIndex": 0,
                "x": 500.0,
                "y": 0.0,
                "ascendancyId": "Witch3",
                "isAscendancyStart": True,
                "out": ["2001"],
            },
            "2001": {
                "id": "LichNotable",
                "name": "Soulless Form",
                "group": 2,
                "orbit": 1,
                "orbitIndex": 0,
                "x": 500.0,
                "y": -82.0,
                "ascendancyId": "Witch3",
                "isNotable": True,
                "stats": ["+10% to Chaos Resistance"],
                "out": [],
            },
            "3000": {
                "id": "AscendancyDuelist1Start",
                "name": "Master at Arms",
                "group": 3,
                "orbit": 0,
                "orbitIndex": 0,
                "x": -500.0,
                "y": 0.0,
                "ascendancyId": "Duelist1",
                "isAscendancyStart": True,
                "out": ["3001"],
            },
            "3001": {
                "id": "LessonsInWar",
                "name": "Lessons in War",
                "group": 3,
                "orbit": 1,
                "orbitIndex": 0,
                "x": -500.0,
                "y": -82.0,
                "ascendancyId": "Duelist1",
                "isNotable": True,
                "isMultipleChoiceVariant": True,
                "variantEffects": [{"effect": 90002}],
                "unlockConstraint": {"nodes": [19007, 19993, 20051], "ascendancy": "Duelist1"},
                "stats": ["10% increased Attack Speed"],
                "out": [],
            },
        },
        "skillOverrides": {
            "26297": {"name": "Strength", "stats": ["+5 to Strength"]},
            "14927": {"name": "Dexterity", "stats": ["+5 to Dexterity"]},
            "57022": {"name": "Intelligence", "stats": ["+5 to Intelligence"]},
            "90001": {
                "name": "Umbral Well",
                "stats": ["Skeletal Minions grant Umbral Souls"],
            },
            "90002": {
                "name": "Redblade",
                "stats": ["Grants Skill: Forge of the Molten One"],
            },
        },
    }


def test_tree_lua_compiler_schema_and_safety_invariants() -> None:
    tbl = compile_ggg_1_0_tree_table(_synthetic_ggg_1_0_payload())

    # Marauder (0 ascendancies) skipped; Witch & Duelist retained; None ascendancy skipped.
    class_names = [c["name"] for c in tbl["classes"]]
    assert class_names == ["Witch", "Duelist"]
    duelist = next(c for c in tbl["classes"] if c["name"] == "Duelist")
    assert [a["name"] for a in duelist["ascendancies"]] == ["Master at Arms"]
    assert duelist["ascendancies"][0]["background"]["image"] == "ClassesMaster at Arms"

    # Abyssal Lich replacement wiring + switchable start node
    witch = next(c for c in tbl["classes"] if c["name"] == "Witch")
    lich = next(a for a in witch["ascendancies"] if a["name"] == "Lich")
    abyss = next(a for a in witch["ascendancies"] if a["name"] == "Abyssal Lich")
    assert lich["replaceBy"] == "Abyssal Lich"
    assert abyss["replace"] == "Lich"
    assert tbl["nodes"][2000]["isSwitchable"] is True
    assert "Abyssal Lich" in tbl["nodes"][2000]["options"]
    assert tbl["nodes"][2001]["options"]["Abyssal Lich"]["name"] == "Umbral Well"

    # Missing unlockConstraint override IDs (19007/19993/20051) dropped cleanly
    assert "unlockConstraint" not in tbl["nodes"][3001]

    # Sinister Jewel Socket & #2711 multiple-choice variant metadata emitted cleanly
    assert tbl["nodes"][9002]["isJewelSocket"] is True
    assert tbl["nodes"][9002]["sinister"] is True
    assert tbl["nodes"][9002]["noRadius"] is True
    assert tbl["nodes"][3001]["isMultipleChoiceVariant"] is True
    assert tbl["nodes"][3001]["options"] == [
        {"effectId": 90002, "name": "Redblade", "stats": ["Grants Skill: Forge of the Molten One"]}
    ]

    # Exact GGG 1.0.0 orbit radii & headless assets present
    assert tbl["constants"]["orbitRadii"] == [0, 82, 164, 334, 488, 657, 839, 250, 1076, 1320]
    assert "CharacterLineConnectorNormal" in tbl["assets"]
    assert "ClassesMaster at Arms" in tbl["assets"]
    assert "BGTree" in tbl["assets"]

    lua_src = "return " + serialize_lua_value(tbl)
    assert "Lessons in War" in lua_src
    assert 'replaceBy="Abyssal Lich"' in lua_src
    assert "sinister=true" in lua_src
    assert "isMultipleChoiceVariant=true" in lua_src
    assert is_ggg_1_0_tree_export_payload(_synthetic_ggg_1_0_payload()) is True
    assert is_ggg_1_0_tree_export_payload({"nodes": {"1": {"skill": 1}}}) is False


def test_sync_gamedata_refreshes_tree_1_0_lua_gz_from_ggg_json(tmp_path: Path) -> None:
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    ggg_json = tmp_path / "tree_1_0.json"
    ggg_json.write_text(json.dumps(_synthetic_ggg_1_0_payload()), encoding="utf-8")

    # Skips pre-1.0 versions, non-.json sources, and minimal non-GGG synthetic payloads
    assert sync_gamedata._maybe_refresh_tree_1_0_lua_gz(ggg_json, "0_5", bundled) is None
    lua_file = tmp_path / "tree.lua"
    lua_file.write_text("return {}", encoding="utf-8")
    assert sync_gamedata._maybe_refresh_tree_1_0_lua_gz(lua_file, "1_0", bundled) is None
    minimal_json = tmp_path / "minimal_1_0.json"
    minimal_json.write_text(json.dumps({"nodes": {"100": {"skill": 100}}}), encoding="utf-8")
    assert sync_gamedata._maybe_refresh_tree_1_0_lua_gz(minimal_json, "1_0", bundled) is None
    assert not (bundled / TREE_1_0_LUA_GZ_FILENAME).exists()

    # Compiles and atomically writes bundled tree_1_0.lua.gz for official GGG 1.0 JSON
    stats = sync_gamedata._maybe_refresh_tree_1_0_lua_gz(ggg_json, "1_0", bundled)
    assert stats is not None
    assert stats["nodes"] == 8
    payload = _synthetic_ggg_1_0_payload()
    node = next(v for v in payload["nodes"].values() if v.get("id") is not None)
    node["isOnlyWeaponSet"] = True
    ggg_json.write_text(json.dumps(payload), encoding="utf-8")
    sync_gamedata._maybe_refresh_tree_1_0_lua_gz(ggg_json, "1_0", bundled)
    assert b"isOnlyWeaponSet" in gzip.decompress((bundled / TREE_1_0_LUA_GZ_FILENAME).read_bytes())
    out_gz = bundled / TREE_1_0_LUA_GZ_FILENAME
    assert out_gz.is_file()
    raw_lua = gzip.decompress(out_gz.read_bytes()).decode("utf-8")
    assert raw_lua.startswith("return {")
    assert "sinister=true" in raw_lua
    assert "isMultipleChoiceVariant=true" in raw_lua


def test_compressed_wrapped_tree_compiles_same_archive(tmp_path: Path) -> None:
    payload = _synthetic_ggg_1_0_payload()
    source = tmp_path / "tree.JSON.GZ"
    source.write_bytes(gzip.compress(json.dumps({"passiveSkillTreeData": payload}).encode()))
    stats = sync_gamedata._maybe_refresh_tree_1_0_lua_gz(source, "1_0", tmp_path)
    assert stats is not None and stats["nodes"] == 8
    expected = "return " + serialize_lua_value(compile_ggg_1_0_tree_table(payload)) + "\n"
    assert gzip.decompress((tmp_path / TREE_1_0_LUA_GZ_FILENAME).read_bytes()).decode() == expected


def test_versioned_tree_consumers_use_the_catalog_archive(tmp_path, monkeypatch):
    from poe2brain import config
    from poe2brain.knowledge.tree import _bundled_groups
    from poe2brain.pob import bridge

    monkeypatch.setattr(config, "BUNDLED_DATA_DIR", tmp_path)
    db = tmp_path / "poe2_1.0.1.sqlite"
    db.touch()
    archive = tmp_path / "poe2_1.0.1.sqlite.tree_1_0.lua.gz"
    source = tmp_path / "tree.json"
    source.write_text(json.dumps(_synthetic_ggg_1_0_payload()), encoding="utf-8")
    sync_gamedata._maybe_refresh_tree_1_0_lua_gz(source, "1_0", tmp_path, output=archive)
    assert bridge.get_gamedata_tree_archive() == archive.resolve()
    assert _bundled_groups(db)
    legacy = tmp_path / "tree_1_0.lua.gz"
    archive.rename(legacy)
    assert bridge.get_gamedata_tree_archive() == legacy
    assert _bundled_groups(db)
    assert config.get_target_gamedata_tree_archive(db) == archive.resolve()


@pytest.mark.skipif(sys.platform == "win32", reason="Creating symlinks needs Windows privileges")
def test_output_alias_resolves_both_paths(tmp_path):
    from poe2brain.config import get_target_gamedata_tree_archive

    db = tmp_path / "poe2.sqlite"
    db.touch()
    alias = tmp_path / "other.sqlite"
    alias.symlink_to(db)
    assert get_target_gamedata_tree_archive(alias) == get_target_gamedata_tree_archive(db)


def test_bundled_tree_1_0_lua_gz_exists_and_inflates() -> None:
    gz_path = BUNDLED_DATA_DIR / TREE_1_0_LUA_GZ_FILENAME
    assert gz_path.is_file(), f"Missing bundled {gz_path}"
    raw = gzip.decompress(gz_path.read_bytes()).decode("utf-8")
    assert raw.startswith("return {")
    for marker in (
        'name="Duelist"',
        'name="Shadow"',
        'name="Master at Arms"',
        'name="Assassin"',
        'name="Withering Disintegration"',
        'name="Trarthan Ingenuity"',
        'name="Arcane Archery"',
    ):
        assert marker in raw
    assert raw.count("sinister=true") == 6
    assert raw.count("isMultipleChoiceVariant=true") == 21


def test_live_pob2_tree_1_0_overlay_classes_keystones_and_self_retire(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    bridge = Pob2Bridge()
    try:
        ping = bridge.ping()
        assert "1_0" in (ping.get("availableTreeVersions") or [])
        assert ping.get("tree10OverlayActive") is True or ping.get("hasNativeTree10") is True

        def _xml(
            class_name: str,
            asc_name: str,
            cid: int,
            aid: int,
            *,
            tv: str = "1_0",
            skills: list[str] | None = None,
            config_xml: str = "",
        ) -> str:
            skill_tags = "".join(
                f'<Skill enabled="true" mainActiveSkill="1" includeInFullDPS="true">'
                f'<Gem nameSpec="{sk}" level="20" quality="0" enabled="true"/></Skill>'
                for sk in (skills or [])
            )
            return (
                "<PathOfBuilding2>"
                f'<Build level="80" targetVersion="0_1" className="{class_name}" '
                f'ascendClassName="{asc_name}" mainSocketGroup="1"/>'
                f'<Tree activeSpec="1"><Spec treeVersion="{tv}" classId="{cid}" '
                f'ascendClassId="{aid}" nodes=""/></Tree>'
                f'<Skills activeSkillSet="1"><SkillSet id="1">{skill_tags}</SkillSet></Skills>'
                '<Items activeItemSet="1"><ItemSet id="1"/></Items>'
                f'<Config activeConfigSet="1"><ConfigSet id="1">{config_xml}</ConfigSet></Config>'
                "</PathOfBuilding2>"
            )

        # Native 1.0 Duelist (Master at Arms), Shadow (Assassin), Witch (Abyssal Lich)
        for slot, cls, asc, cid, aid, exp_str, exp_dex, exp_int in (
            ("t10_duelist", "Duelist", "Master at Arms", 3, 1, 11, 11, 7),
            ("t10_shadow", "Shadow", "Assassin", 4, 1, 7, 11, 11),
            ("t10_lich", "Witch", "Abyssal Lich", 1, 4, 7, 7, 15),
        ):
            bridge.call("load_build_xml", {"slot": slot, "xml": _xml(cls, asc, cid, aid)})
            sm = bridge.call("get_build_summary", {"slot": slot})
            assert sm["character"]["className"] == cls
            assert sm["character"]["ascendancyName"] == asc
            assert sm["character"]["treeVersion"] == "1_0"
            assert sm["stats"]["Str"] == exp_str
            assert sm["stats"]["Dex"] == exp_dex
            assert sm["stats"]["Int"] == exp_int

        assert len(bridge.call("list_classes", {"slot": "t10_duelist"})["classes"]) == 10

        # Auto-path real GGG 1.0.0 keystone Withering Disintegration (59451) from Witch start
        ed_xml = _xml(
            "Witch",
            "None",
            1,
            0,
            skills=["Essence Drain", "Withering Presence"],
            config_xml='<Input name="multiplierWitheredStackCount" number="10"/>',
        )
        bridge.call("load_build_xml", {"slot": "t10_wd", "xml": ed_xml})
        s0 = bridge.call("get_build_summary", {"slot": "t10_wd"})["stats"]
        bridge.call("alloc_nodes", {"slot": "t10_wd", "nodeIds": [59451], "includePath": True})
        sm1 = bridge.call("get_build_summary", {"slot": "t10_wd"})
        assert any(k["name"] == "Withering Disintegration" for k in sm1["tree"]["keystones"])
        assert sm1["stats"]["TotalDPS"] / s0["TotalDPS"] == pytest.approx(1.50, rel=1e-3)
        assert float(sm1["stats"].get("TotalDotDPS") or 0.0) == pytest.approx(0.0, abs=1e-6)

        # 0_5 baseline still loads untouched
        bridge.call(
            "load_build_xml",
            {"slot": "t05_ranger", "xml": _xml("Ranger", "Deadeye", 2, 1, tv="0_5")},
        )
        r05 = bridge.call("get_build_summary", {"slot": "t05_ranger"})
        assert r05["character"]["treeVersion"] == "0_5"
        assert r05["character"]["className"] == "Ranger"
    finally:
        bridge.close()

    # Verify missing bundled overlay yields cleanly to 0_5 only (self-retirement path)
    if not ping.get("hasNativeTree10"):
        import poe2brain.config as config

        monkeypatch.setattr(config, "BUNDLED_DATA_DIR", tmp_path)
        monkeypatch.delenv("POE2BRAIN_TREE_1_0_LUA_GZ", raising=False)
        b2 = Pob2Bridge()
        try:
            p2 = b2.ping()
            assert p2.get("tree10OverlayActive") is False
            assert "1_0" not in (p2.get("availableTreeVersions") or [])
        finally:
            b2.close()
