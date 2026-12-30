# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""End-to-end tests for official GGG PoE2 1.0.0 passive skill tree integration."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

from poe2brain.config import REPO_ROOT, get_gamedata_db_path
from poe2brain.knowledge.meta import MetaService
from poe2brain.knowledge.service import KnowledgeService
from poe2brain.knowledge.tree import (
    PassiveTree,
    load_knowledge_passive_tree,
    load_passive_tree_from_sqlite,
)
from poe2brain.ninja.xml_inspector import inspect_pob2_xml_or_code

SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from gamedata.tree_parsers import parse_passive_tree_bundle  # noqa: E402


def _make_ggg_1_0_raw_payload() -> dict:
    return {
        "tree": "Default",
        "classes": [
            {
                "name": "Marauder",
                "base_str": 15,
                "base_dex": 7,
                "base_int": 7,
                "ascendancies": [],
            },
            {
                "name": "Witch",
                "base_str": 7,
                "base_dex": 7,
                "base_int": 15,
                "ascendancies": [
                    {"id": "Witch3", "name": "Lich", "overridePairs": []},
                    {
                        "id": "Witch3b",
                        "name": "Abyssal Lich",
                        "overridePairs": {"2516": 11705},
                    },
                ],
            },
            {
                "name": "Duelist",
                "base_str": 11,
                "base_dex": 11,
                "base_int": 7,
                "ascendancies": [
                    {"id": "Duelist1", "name": "Master at Arms", "overridePairs": []},
                    {"id": "Duelist3", "name": None, "overridePairs": []},
                ],
            },
        ],
        "skillOverrides": {
            "11705": {
                "id": "AscendancyAltWitch3Notable7",
                "skill": 11705,
                "name": "Steward of Kulemak",
                "isNotable": True,
                "ascendancyId": "Witch3b",
                "stats": ["+1 to maximum [Minion|Minions]"],
            },
            "19007": {
                "id": "AscendancyDuelist1StyleSelection2Choice1",
                "skill": 19007,
                "name": "Redblade",
                "isNotable": True,
                "ascendancyId": "Duelist1",
                "grantedSkill": {
                    "baseType": "Forge of the Molten One",
                    "secDescrText": "Summon a [Fire] forge.",
                    "properties": [
                        {"name": "[Fire], [Attack]", "values": []},
                        {"name": "Cooldown Time", "values": [["4.00s", 0]]},
                    ],
                    "gemTabs": [
                        {
                            "pages": [
                                {
                                    "stats": ["Deals 100% [Fire] Damage"],
                                }
                            ]
                        }
                    ],
                },
                "stats": ["Grants Skill: <underline>{Forge of the Molten One}"],
            },
            "19993": {
                "id": "AscendancyDuelist1StyleSelection2Choice2",
                "skill": 19993,
                "name": "Mutewind",
                "isNotable": True,
                "ascendancyId": "Duelist1",
                "stats": ["Grants Skill: <underline>{Tempest of the Snowy Peaks}"],
            },
        },
        "nodes": {
            "root": {"group": 0, "orbit": 0, "orbitIndex": 0, "out": ["50986"], "in": []},
            "50986": {
                "id": "duelist_start",
                "skill": 50986,
                "name": "DUELIST",
                "classStartIndex": [0, 2],
                "stats": [],
                "out": ["62386"],
                "in": [],
            },
            "58058": {
                "id": "bow_mastery_art",
                "skill": 58058,
                "name": "Bow Mastery",
                "isMastery": True,
                "stats": [],
                "out": [],
                "in": [],
            },
            "34881": {
                "id": "unreleased_marauder_node",
                "skill": 34881,
                "name": "",
                "ascendancyId": "Marauder1",
                "stats": [],
                "out": [],
                "in": [],
            },
            "3610": {
                "id": "unreleased_duelist3_node",
                "skill": 3610,
                "name": "",
                "ascendancyId": "Duelist3",
                "stats": [],
                "out": [],
                "in": [],
            },
            "59451": {
                "id": "passive_keystone_withering_disintegration",
                "skill": 59451,
                "name": "Withering Disintegration",
                "isKeystone": True,
                "stats": [
                    "[Withered] you inflict also increases [Chaos] [Hit] Damage Taken\n"
                    "You deal no Damage over Time"
                ],
                "out": [],
                "in": [],
            },
            "54603": {
                "id": "fissure20_",
                "skill": 54603,
                "name": "Cataclysm",
                "isNotable": True,
                "recipe": [
                    "LiquidEnvy",
                    "ConcentratedLiquidSuffering",
                    "ConcentratedLiquidIsolation",
                ],
                "stats": ["Your [MoltenFissure|Molten Fissures] [Aftershock] every 4 seconds"],
                "out": [],
                "in": [],
            },
            "62386": {
                "id": "AscendancyDuelist1Start",
                "skill": 62386,
                "name": "Master at Arms",
                "ascendancyId": "Duelist1",
                "isAscendancyStart": True,
                "stats": [],
                "connections": [{"to": "34463", "orbit": 4}],
                "out": ["34463", "42459"],
                "in": ["50986"],
            },
            "34463": {
                "id": "AscendancyDuelist1Small1",
                "skill": 34463,
                "name": "Passive Points",
                "ascendancyId": "Duelist1",
                "stats": ["+2 Passive Skill Points"],
                "out": ["50042"],
                "in": ["62386"],
            },
            "50042": {
                "id": "AscendancyDuelist1Notable1",
                "skill": 50042,
                "name": "Manifold Master",
                "ascendancyId": "Duelist1",
                "isNotable": True,
                "stats": ["Gain an additional Weapon Set"],
                "out": ["32805"],
                "in": ["34463"],
            },
            "32805": {
                "id": "AscendancyDuelist1FreeWM",
                "skill": 32805,
                "name": "Weapon Mastery: Ruin",
                "ascendancyId": "Duelist1",
                "isNotable": True,
                "isFree": True,
                "stats": ["Strikes deal Splash Damage"],
                "out": [],
                "in": ["50042"],
            },
            "42459": {
                "id": "AscendancyDuelist1Small2",
                "skill": 42459,
                "name": "Attack Speed",
                "ascendancyId": "Duelist1",
                "stats": ["4% increased Attack Speed"],
                "out": ["635"],
                "in": ["62386"],
            },
            "635": {
                "id": "AscendancyDuelist1Lessons",
                "skill": 635,
                "name": "Lessons in War",
                "ascendancyId": "Duelist1",
                "isNotable": True,
                "isMultipleChoiceVariant": True,
                "stats": ["Select a Skill learned from your time with a Warband"],
                "variantEffects": [
                    {"effect": 19007, "stats": []},
                    {"effect": 19993, "stats": []},
                ],
                "out": [],
                "in": ["42459"],
            },
            "9000": {
                "id": "AscendancyWitch3Start",
                "skill": 9000,
                "name": "Lich",
                "ascendancyId": "Witch3",
                "isAscendancyStart": True,
                "stats": [],
                "out": ["9001"],
                "in": [],
            },
            "9001": {
                "id": "AscendancyWitch3Small1",
                "skill": 9001,
                "name": "Chaos Damage",
                "ascendancyId": "Witch3",
                "stats": ["10% increased Chaos Damage"],
                "out": ["2516"],
                "in": ["9000"],
            },
            "2516": {
                "id": "AscendancyWitch3Notable7",
                "skill": 2516,
                "name": "Price of Power",
                "ascendancyId": "Witch3",
                "isNotable": True,
                "stats": ["Non-Channelling Spells deal 25% more Damage"],
                "out": [],
                "in": ["9001"],
            },
        },
    }


def test_ggg_1_0_raw_schema_parsing_bundle_and_passive_tree() -> None:
    payload = _make_ggg_1_0_raw_payload()
    p_rows, fts_rows, anoint_rows, class_rows, tree_granted = parse_passive_tree_bundle(
        payload,
        tree_version="1_0",
        tree_source="standalone_json:data.json",
    )

    by_id = {row[0]: row for row in p_rows}
    # Unreleased classes/ascendancies & empty mastery art sprites excluded
    assert "58058" not in by_id
    assert "34881" not in by_id
    assert "3610" not in by_id

    # Multiline keystone stats & GGG markup cleaned
    wd = by_id["59451"]
    assert wd[2] == "Withering Disintegration"
    wd_stats = json.loads(wd[12])
    assert wd_stats == [
        "Withered you inflict also increases Chaos Hit Damage Taken",
        "You deal no Damage over Time",
    ]
    assert all("[" not in s and "<" not in s for s in wd_stats)

    # Anoint emotion tokens normalized from Liquid*/ConcentratedLiquid* to canonical short names
    assert len(anoint_rows) == 1
    assert anoint_rows[0][1] == "Cataclysm"
    assert anoint_rows[0][2:5] == ("Envy", "Suffering", "Isolation")
    assert anoint_rows[0][5] == "envy|suffering|isolation"

    # Variant choice options & Abyssal Lich override notable materialized
    assert by_id["19007"][2] == "Redblade"
    assert by_id["19007"][3] == "multiple_choice_option"
    assert "<underline>" not in by_id["19007"][12]
    assert "Grants Skill: Forge of the Molten One" in by_id["19007"][12]
    assert by_id["11705"][2] == "Steward of Kulemak"
    assert by_id["11705"][3] == "ascendancy_override"
    assert by_id["11705"][10] == "Abyssal Lich"

    # Empty ascendancy_start / class_start hubs are excluded from FTS5 search spam
    fts_ids = {r[1] for r in fts_rows}
    assert "62386" not in fts_ids
    assert "50986" not in fts_ids
    assert {"59451", "54603", "50042", "32805", "19007", "11705"}.issubset(fts_ids)

    # Released classes only (Marauder excluded)
    assert [r[2] for r in class_rows] == ["Witch", "Duelist"]

    # Embedded grantedSkill metadata extracted cleanly
    assert len(tree_granted) == 1
    assert tree_granted[0][1] == "Forge of the Molten One"
    assert tree_granted[0][6] == 4.0

    # PassiveTree.from_raw_dict handles GGG 1.0.0 natively with 0-1 BFS & Abyssal Lich replacement
    tree = PassiveTree.from_raw_dict(payload, tree_version="1_0", tree_source="test")
    assert set(tree.classes) == {"Witch", "Duelist"}
    assert set(tree.ascendancies) == {"Lich", "Abyssal Lich", "Master at Arms"}

    maa = tree.get_ascendancy("Master at Arms")
    assert maa is not None
    assert maa.notables_by_name["Manifold Master"].min_points == 2
    assert maa.notables_by_name["Weapon Mastery: Ruin"].min_points == 2
    assert maa.notables_by_name["Weapon Mastery: Ruin"].prereq_notables == ("Manifold Master",)
    lessons_opts = {o.name for o in maa.notables_by_name["Lessons in War"].choice_options}
    assert lessons_opts == {"Redblade", "Mutewind"}

    abyss = tree.get_ascendancy("Abyssal Lich")
    assert abyss is not None
    assert abyss.replaces == "Lich"
    assert "Steward of Kulemak" in abyss.notables_by_name


def _write_synthetic_0_5_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Create a hermetic synthetic 0_5 tree.json under POE2BRAIN_POB2_DIR."""
    tree_0_5 = tmp_path / "pob2_0_5" / "PathOfBuilding-PoE2" / "src" / "TreeData" / "0_5"
    tree_0_5.mkdir(parents=True, exist_ok=True)
    inf_1_0 = MetaService().inspect_ascendancy("Infernalist").primary
    assert inf_1_0 is not None
    added_1_0 = {"Infernal Covenant", "Loyal Pack", "Vassal of K'Tash"}
    removed_1_0 = ["Bringer of Flame", "Grinning Immolation", "Seething Body"]
    inf_0_5_names = [n for n in inf_1_0.notable_names if n not in added_1_0] + removed_1_0
    nodes: dict[str, dict] = {
        str(10000 + i): {
            "skill": 10000 + i,
            "name": name,
            "isNotable": True,
            "ascendancyName": "Infernalist",
            "stats": [f"Synthetic 0_5 stat for {name}"],
        }
        for i, name in enumerate(inf_0_5_names, start=1)
    }
    nodes["52703"] = {
        "skill": 52703,
        "name": "Gore Spike",
        "isNotable": True,
        "ascendancyName": "Blood Mage",
        "stats": ["1% increased Critical Damage Bonus per 40 Life"],
    }
    payload = {
        "tree": "Default",
        "classes": [
            {
                "name": "Witch",
                "base_str": 7,
                "base_dex": 7,
                "base_int": 15,
                "ascendancies": [
                    {"id": "Witch1", "name": "Infernalist"},
                    {"id": "Witch2", "name": "Blood Mage"},
                ],
            }
        ],
        "nodes": nodes,
        "groups": {},
    }
    (tree_0_5 / "tree.json").write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(tmp_path / "pob2_0_5"))


def test_bundled_sqlite_1_0_tree_roundtrip_meta_search_and_anoints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_synthetic_0_5_tree(tmp_path, monkeypatch)
    db_path = get_gamedata_db_path()
    conn = sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True)
    try:
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
    finally:
        conn.close()

    assert meta["tree_version"] == "1_0"
    assert int(meta["passive_tree_classes_count"]) == 10
    assert int(meta["passive_nodes_count"]) >= 5000
    assert int(meta["anoints_count"]) >= 950
    assert int(meta["granted_skills_tree_supplemented_count"]) >= 30

    tree = load_passive_tree_from_sqlite(db_path)
    assert tree.tree_version == "1_0"
    assert len(tree.classes) == 10
    assert len(tree.ascendancies) == 27
    assert {"Duelist", "Shadow"}.issubset(tree.classes)
    assert {"Master at Arms", "Knight", "Assassin", "Infiltrator", "Abyssal Lich"}.issubset(
        tree.ascendancies
    )
    assert {
        "Arcane Archery",
        "Embrace the Night",
        "Emergency Aid",
        "Indomitable Will",
        "Trarthan Ingenuity",
        "Withering Disintegration",
    }.issubset(set(tree.keystones_by_id.values()))
    assert "Dance with Death" not in set(tree.keystones_by_id.values())

    # Default knowledge tree prefers bundled 1.0 SQLite over 0.5 PoB2
    ktree = load_knowledge_passive_tree()
    assert ktree.tree_version == "1_0"

    # MetaService loads full 1.0.0 Duelist/Shadow/Infernalist/Chayula ascendancies & hydrates skills
    ms = MetaService()
    assert ms.tree_version == "1_0"
    maa = ms.inspect_ascendancy("Master at Arms").primary
    assert maa is not None and maa.notable_count == 28
    assert maa.choice_option_count == 12
    assert len(maa.granted_skill_details) >= 6

    knight = ms.inspect_ascendancy("Knight").primary
    assert knight is not None and knight.notable_count == 7
    assert knight.choice_option_count == 7
    assert "Honourbound Blade" in {g.name for g in knight.granted_skill_details}

    assassin = ms.inspect_ascendancy("Assassin").primary
    assert assassin is not None and assassin.notable_count == 8
    assert "Lethal Venom" in assassin.notable_names

    infiltrator = ms.inspect_ascendancy("Infiltrator").primary
    assert infiltrator is not None and infiltrator.notable_count == 8
    assert "The Grand Heist" in infiltrator.notable_names

    abyss = ms.inspect_ascendancy("Abyssal Lich").primary
    assert abyss is not None and abyss.replaces_ascendancy == "Lich"
    assert {"Steward of Kulemak", "Umbral Well", "Unwilling Offering", "Eternal Life"}.issubset(
        set(abyss.notable_names)
    )

    # Exact 1.0 vs 0_5 patch diff on Infernalist
    inf_diff = ms.inspect_ascendancy("Infernalist", diff_from="0_5").primary
    assert inf_diff is not None and inf_diff.patch_diff is not None
    assert set(inf_diff.patch_diff.added_notables) == {
        "Infernal Covenant",
        "Loyal Pack",
        "Vassal of K'Tash",
    }
    assert set(inf_diff.patch_diff.removed_notables) == {
        "Bringer of Flame",
        "Grinning Immolation",
        "Seething Body",
    }

    # KnowledgeService hydrates 1.0 passive_node records & anoints cleanly
    ks = KnowledgeService()
    wd_hits = ks.search("Withering Disintegration", category="keystone", limit=5)
    assert wd_hits and wd_hits[0].kind == "passive_node"
    assert wd_hits[0].title == "Withering Disintegration"
    assert wd_hits[0].metadata["tree_version"] == "1_0"

    ghorr = ks.search("Surrender to Ghorr", limit=5)
    assert ghorr and ghorr[0].kind == "passive_node"
    assert ghorr[0].metadata["ascendancy_name"] == "Infernalist"

    an = ks.inspect_anoint("Cataclysm", offline_prices=True)
    assert an.matches and an.matches[0].emotions_short == ["Envy", "Suffering", "Isolation"]


def test_xml_inspector_routes_1_0_vs_0_5_tree_node_id_collisions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_synthetic_0_5_tree(tmp_path, monkeypatch)
    # Node 52703 was "Gore Spike" in 0_5 and became "Sanguine Tides" in 1_0;
    # Node 59451 is the new 1_0 keystone "Withering Disintegration".
    xml_1_0 = (
        '<PathOfBuilding2><Build level="90" className="Witch" ascendClassName="Blood Mage" '
        'mainSocketGroup="1"/><Tree activeSpec="1"><Spec treeVersion="1_0" '
        'nodes="59451,52703"/></Tree></PathOfBuilding2>'
    )
    insp_1_0 = inspect_pob2_xml_or_code(xml_1_0)
    assert insp_1_0.tree_version == "1_0"
    assert "Withering Disintegration" in insp_1_0.keystones
    assert "Sanguine Tides" in insp_1_0.ascendancy_notables
    assert "Gore Spike" not in insp_1_0.ascendancy_notables

    xml_0_5 = (
        '<PathOfBuilding2><Build level="90" className="Witch" ascendClassName="Blood Mage" '
        'mainSocketGroup="1"/><Tree activeSpec="1"><Spec treeVersion="0_5" '
        'nodes="52703"/></Tree></PathOfBuilding2>'
    )
    insp_0_5 = inspect_pob2_xml_or_code(xml_0_5)
    assert insp_0_5.tree_version == "0_5"
    assert "Gore Spike" in insp_0_5.ascendancy_notables


def test_missing_historical_tree_leaves_reused_node_unresolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(tmp_path))
    xml = (
        '<PathOfBuilding2><Build className="Witch" ascendClassName="Infernalist"/>'
        '<Tree><Spec treeVersion="0_5" nodes="13174"/></Tree></PathOfBuilding2>'
    )
    current = inspect_pob2_xml_or_code(xml.replace("0_5", "1_0"))
    assert "Vassal of K'Tash" in current.ascendancy_notables
    old = inspect_pob2_xml_or_code(xml)
    assert old.tree_version == "0_5"
    assert not old.ascendancy_notables and not old.keystones and not old.passive_notables


def test_default_tree_skips_older_pob_and_uses_newer_pob(monkeypatch: pytest.MonkeyPatch) -> None:
    from poe2brain.knowledge import tree
    from poe2brain.ninja.xml_inspector import _select_inspector_tree

    path = get_gamedata_db_path()
    sqlite_tree = load_passive_tree_from_sqlite(path)
    monkeypatch.setattr(tree, "try_load_passive_tree_from_sqlite", lambda _: sqlite_tree)
    calls = []
    newer = object()

    def load(*, version: str) -> object:
        calls.append(version)
        return newer

    monkeypatch.setattr(tree, "load_passive_tree", load)
    for version in ("0_5", sqlite_tree.tree_version):
        monkeypatch.setattr(tree, "discover_latest_tree_version", lambda v=version: v)
        assert _select_inspector_tree(path, None, None) is sqlite_tree
    assert calls == []
    monkeypatch.setattr(tree, "discover_latest_tree_version", lambda: "2_0")
    assert _select_inspector_tree(path, None, None) is newer
    assert calls == ["2_0"]
