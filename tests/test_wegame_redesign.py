# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for WeGame structural redesign: PassiveTree metadata, SQLite DDS/radii & subset-sum."""

from __future__ import annotations

import base64
import json
from xml.etree import ElementTree as ET

from poe2brain.i18n.catalog import get_locale_catalog
from poe2brain.knowledge.tree import try_load_passive_tree
from poe2brain.pob.wegame import _quest_config_inputs, wegame_bundle_to_pob2_xml


def _make_icon_url(dds_path: str, leaf: str) -> str:
    payload = (
        base64.urlsafe_b64encode(json.dumps([25, 14, {"f": dds_path}]).encode())
        .decode()
        .rstrip("=")
    )
    return f"https://poecdn.game.qq.com/gen/image/{payload}/abc123/{leaf}.png"


def test_wegame_quest_subset_sum_exact_and_extensible() -> None:
    catalog = get_locale_catalog()
    expected = {
        30: {"questAct 1FreythornKing In The Mists"},
        40: {"questInterlude 3Kriar VillageLythara"},
        60: {"questAct 1FreythornKing In The Mists", "questAct 3Azak BogIgnagduk"},
        70: {"questAct 1FreythornKing In The Mists", "questInterlude 3Kriar VillageLythara"},
        100: {
            "questAct 1FreythornKing In The Mists",
            "questAct 3Azak BogIgnagduk",
            "questInterlude 3Kriar VillageLythara",
        },
    }
    for spirit_total, exp_vars in expected.items():
        inputs, _ = _quest_config_inputs([f"+{spirit_total} [Spirit|精魂]"], catalog.quests)
        enabled = {var for var, _typ, val in inputs if val == "true"}
        assert enabled == exp_vars

    extended_quests = [
        *catalog.quests,
        {
            "var": "questAct 5NewBoss",
            "info": "NewBoss",
            "kind": "permanent_stat",
            "stat_text": "+20 to Spirit",
            "options": [],
        },
    ]
    for total, exp_count in ((20, 1), (50, 2), (90, 3), (120, 4)):
        inputs, _ = _quest_config_inputs([f"+{total} [Spirit|精魂]"], extended_quests)
        enabled = {var for var, _typ, val in inputs if val == "true"}
        assert len(enabled) == exp_count
        if total in (20, 50, 90, 120):
            assert "questAct 5NewBoss" in enabled


def test_wegame_uses_passive_tree_metadata_sqlite_dds_and_jewel_radii() -> None:
    tree = try_load_passive_tree()
    adonia_icon = _make_icon_url(
        "2DItems/Weapons/OneHandWeapons/Wands/Uniques/CourtlyDiscord",
        "CourtlyDiscord",
    )
    bundle = {
        "roleInfo": {
            "role": {"name": "树元数据测试", "level": 92, "class_name": "武圣"},
        },
        "talentTree": {
            "talent_tree": {
                "hashes": [44683],
                "specialisations": {"set1": [], "set2": []},
                "skill_overrides": {},
                "quest_stats": ["+70 [Spirit|精魂]"],
            }
        },
        "equipments": {
            "equipments": [
                {
                    "inventoryId": "Weapon",
                    "name": "完全未知国服暗金名",
                    "baseType": "未知法杖基底",
                    "frameType": 3,
                    "ilvl": 82,
                    "icon": adonia_icon,
                    "explicitMods": [{"description": "[Spell|法术]伤害提高 40%"}],
                }
            ]
        },
        "skills": {"skills": []},
        "jewels": {
            "jewel_data": json.dumps(
                [
                    {
                        "socket_id": "PassiveJewel_0",
                        "jewel": {
                            "display_name": "深渊之愿",
                            "name": "宝钻",
                            "rarity": 3,
                            "level": 82,
                            "icon": _make_icon_url("2DItems/Jewels/RitualJewel", "RitualJewel"),
                            "mod_descriptions": [],
                        },
                    },
                    {
                        "socket_id": "PassiveJewel_1",
                        "jewel": {
                            "display_name": "不朽之恨",
                            "name": "永恒珠宝",
                            "rarity": 3,
                            "level": 82,
                            "icon": _make_icon_url(
                                "2DItems/Jewels/TimelessJewelAbyss", "TimelessJewelAbyss"
                            ),
                            "mod_descriptions": [],
                        },
                    },
                ],
                ensure_ascii=False,
            )
        },
    }

    xml_str, char_name = wegame_bundle_to_pob2_xml(bundle)
    assert char_name == "树元数据测试"

    root = ET.fromstring(xml_str)
    spec = root.find("./Tree/Spec")
    assert spec is not None
    if tree is not None:
        assert spec.attrib["treeVersion"] == tree.tree_version
        ma_info = tree.get_ascendancy("Martial Artist")
        assert ma_info is not None
        assert spec.attrib["classId"] == str(ma_info.class_index)
        assert spec.attrib["ascendClassId"] == str(ma_info.ascendancy_id)

    assert "Adonia's Ego" in xml_str
    assert "From Nothing" in xml_str
    assert "Radius: Small" in xml_str
    assert "Undying Hate" in xml_str
    assert "Radius: Very Large" in xml_str


def test_wegame_unknown_base_is_reported_instead_of_silently_guessed() -> None:
    from poe2brain.pob.wegame import _resolve_equipment_identity

    catalog = get_locale_catalog()
    gaps: list[str] = []
    _, _, ring_base = _resolve_equipment_identity(
        {"inventoryId": "Ring", "baseType": "未知测试戒指", "frameType": 2}, catalog, gaps
    )
    _, _, weapon_base = _resolve_equipment_identity(
        {"inventoryId": "Weapon", "baseType": "未知测试物品", "frameType": 2}, catalog, gaps
    )
    assert ring_base == catalog.default_base_by_class["Ring"]
    assert weapon_base == "未知测试物品"
    assert gaps == [f"未知测试戒指→{ring_base}（按类别近似）", "未知测试物品（无法识别）"]


def test_wegame_native_class_and_ascendancy_names() -> None:
    from poe2brain.pob.wegame import _resolve_class_and_ascendancy

    tree = try_load_passive_tree()
    assert tree is not None and tree.tree_version == "1_0"
    assert (len(tree.classes), len(tree.ascendancies)) == (10, 27)
    catalog = get_locale_catalog()
    expected = {name: (name, "") for name in tree.classes}
    expected.update({name: (asc.class_name, name) for name, asc in tree.ascendancies.items()})
    names = {name: name for name in expected}
    for category in ("class", "ascendancy"):
        names.update(catalog.zh_to_en_by_category[category])
    for name in ("Knight", "Master at Arms", "Assassin", "Infiltrator"):
        names[f"The {name}"] = name
    assert {"萬兵之主", "潛伏者", "魂靈行者", "深淵妖巫"} <= names.keys()
    for raw, canonical in names.items():
        gaps: list[str] = []
        assert _resolve_class_and_ascendancy(raw, catalog, tree, gaps) == expected[canonical], raw
        assert not gaps


def test_wegame_three_sets_and_one_gem_rename_lookup() -> None:
    from unittest.mock import patch

    from poe2brain.pob import wegame

    bundle = {
        "roleInfo": {"role": {"class_name": "萬兵之主"}},
        "talentTree": {
            "talent_tree": {
                "hashes": [50042, 32805],
                "specialisations": {"set1": [32805], "set2": [8478], "set3": [49122, 999999]},
            }
        },
        "equipments": {
            "equipments": [
                {"inventoryId": "Weapon2", "baseType": "Wand"},
                {
                    "inventoryId": "Weapon3",
                    "baseType": "Wand",
                    "grantedSkills": [{"values": [["Level 1 Spark"]]}],
                },
                {"inventoryId": "Offhand3", "baseType": "Focus"},
            ]
        },
        "skills": {
            "skills": [
                {"baseType": "Spark"},
                {
                    "baseType": "Shockburst Shards",
                    "inventoryId": "Skill",
                    "socketedItems": [{"baseType": "Surprise Attack", "support": True}],
                },
            ]
        },
    }
    with patch.object(
        wegame, "_get_1_0_gem_reverse_rename_map", wraps=wegame._get_1_0_gem_reverse_rename_map
    ) as lookup:
        xml, _ = wegame_bundle_to_pob2_xml(bundle)
        lookup.assert_called_once_with()
    root = ET.fromstring(xml)
    spec = root.find("Tree/Spec")
    assert spec is not None and spec.get("ascendancyInternalId") == "Duelist1"
    assert spec.get("nodes") == "50042,32805,8478,49122"
    for ws, nid in enumerate(("32805", "8478", "49122"), 1):
        assert spec.get(f"weaponSet{ws}Nodes") == nid
        assert spec.find(f"WeaponSet{ws}").get("nodes") == nid
    assert "unknown_passive_nodes:1" in xml
    assert [s.get("name") for s in root.findall("Items/ItemSet/Slot")] == [
        "Weapon 1 Swap",
        "Weapon 1 Set 3",
        "Weapon 2 Set 3",
    ]
    skill = root.find("Skills/SkillSet/Skill")
    assert skill is not None and skill.get("slot") == "Weapon 1 Set 3"
    assert [skill.get(f"set{i}") for i in (1, 2, 3)] == ["false", "false", "true"]
