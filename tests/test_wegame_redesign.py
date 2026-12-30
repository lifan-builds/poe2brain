# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for WeGame structural redesign: PassiveTree metadata, SQLite DDS/radii & subset-sum."""

from __future__ import annotations

import base64
import json
from contextlib import closing
from unittest.mock import patch
from xml.etree import ElementTree as ET

import httpx
import pytest

from poe2brain.http import Poe2HttpClient
from poe2brain.i18n.catalog import get_locale_catalog
from poe2brain.knowledge.tree import try_load_passive_tree
from poe2brain.pob import wegame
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


def test_unresolved_links_preserve_context_and_annotations() -> None:
    unknown = {
        "baseType": "^1[Key|未知技能]\x00\n<&>",
        "properties": [{"name": "等级", "values": [["17 (最高)"]]}],
        "socketedItems": [
            {"typeLine": "元素穿透", "support": True},
            {"baseType": "新辅助", "properties": [{"name": "Quality", "values": [["+8%"]]}]},
        ],
    }
    bundle = {
        "notes": "第一行\n第二行 & <测试>",
        "skills": {
            "skills": [
                unknown,
                unknown,
                {"baseType": "独立技能"},
                {
                    "baseType": "Spark",
                    "inventoryId": "Skill",
                    "note": '保留 "注释"',
                    "socketedItems": [
                        {"baseType": "燃烧", "support": True, "note": "已知"},
                        {"baseType": "[词条](https://example.org)", "support": True},
                    ],
                },
            ]
        },
    }
    root = ET.fromstring(wegame_bundle_to_pob2_xml(bundle)[0])
    assert root.findtext("Notes").splitlines() == [
        "第一行",
        "第二行 & <测试>",
        "WeGame 未完整导入的技能连接",
        "未知技能 <&> L17 — 元素穿透 — 新辅助 Q8%",
        "独立技能",
        'Spark (保留 "注释") — 燃烧 (已知) — 词条',
    ]
    assert [(g.get("nameSpec"), g.get("note")) for g in root.findall(".//Gem")] == [
        ("Spark", '保留 "注释"'),
        ("Combustion", "已知"),
    ]
    assert "unknown_gem:词条" in root.find("Poe2Brain").get("unmodeled10Elements")


def test_wegame_skill_notes_are_bounded_by_codepoint() -> None:
    skills = [{"baseType": f"未知{i}" + "😀" * 200} for i in range(100)]
    xml, _ = wegame_bundle_to_pob2_xml({"skills": {"skills": skills}})
    notes = ET.fromstring(xml).findtext("Notes")
    assert len(notes) == 8192 and notes.endswith("…") and "😀" in notes


def test_granted_skills_keep_links_and_native_game_ids() -> None:
    bundle = {
        "equipments": {
            "equipments": [
                {
                    "inventoryId": "Boots",
                    "baseType": "Iron Greaves",
                    "grantedSkills": [{"values": [["等级 19 山岳之醒"]]}],
                }
            ]
        },
        "skills": {
            "skills": [
                {
                    "baseType": label,
                    "socketedItems": [
                        {"baseType": name, "support": True}
                        for name in ("无休晕眩", "元素穿透", "未知辅助")
                    ],
                }
                for label in ("大漠之沙", "天降巨锚", "山岳之醒")
            ]
        },
    }
    root = ET.fromstring(wegame_bundle_to_pob2_xml(bundle)[0])
    skills = root.findall(".//Skill")
    assert [s.find("Gem").get("gemId") for s in skills] == [
        "Metadata/Items/Gems/SkillGemAscendancySandOfTheSlums",
        "Metadata/Items/Gem/SkillGemAnchorDrop",
        "Metadata/Items/Gems/SkillGemMountainsWake",
    ]
    assert skills[-1].get("source") == "Item:1:Iron Greaves"
    for group in skills:
        assert [g.get("gemId") for g in group.findall("Gem")[1:]] == [
            "Metadata/Items/Gems/SupportGemOverpowerThree",
            "Metadata/Items/Gems/SupportGemElementalPenetration",
        ]
    assert root.findtext("Notes").splitlines()[1:] == [
        f"{name} — 无休晕眩 — 元素穿透 — 未知辅助" for name in ("大漠之沙", "天降巨锚", "山岳之醒")
    ]


def test_support_suffixes_preserve_exact_and_distinct_gem_readings() -> None:
    labels = ["元素穿透" + suffix for suffix in ("（辅）", "(辅)", "辅助", "輔助", "（輔）")]
    labels.extend(["連擊終結II（輔）", "朽坏", "衰敗", "元素汇流辅助", "大漠之沙（辅）"])
    skill = {
        "baseType": "元素汇流",
        "socketedItems": [{"baseType": n, "support": True} for n in labels],
    }
    xml, _ = wegame_bundle_to_pob2_xml({"skills": {"skills": [skill]}})
    assert [g.get("nameSpec") for g in ET.fromstring(xml).findall(".//Gem")] == [
        "Elemental Conflux",
        *(["Elemental Penetration"] * 5),
        "Combo Finisher II",
        "Decay",
        "Corrosion",
        "Elemental Confluence",
    ]
    assert "unknown_gem:大漠之沙（辅）" in xml


def test_triggered_gems_use_tw_base_aliases_without_shadowing_regular_gems() -> None:
    labels = ["鮮血新星", "埋藏之刃", "血肉塊", "穿刺利刃", "映月光束", "劇毒膿包", "Spark"]
    xml, _ = wegame_bundle_to_pob2_xml({"skills": {"skills": [{"baseType": n} for n in labels]}})
    root = ET.fromstring(xml)
    assert root.find("Notes") is None
    gems = root.findall(".//Gem")
    assert [g.get("nameSpec") for g in gems] == [
        "Blood Nova",
        "Buried Blade",
        "Flesh Chunks",
        "Impaling Blade",
        "Moonbeams",
        "Toxic Pustules",
        "Spark",
    ]
    assert gems[-1].get("gemId") == "Metadata/Items/Gems/SkillGemSpark"


def test_transient_wegame_retries_only_the_failed_endpoint(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        endpoint = request.url.path.split("/")[-1]
        calls.append(endpoint)
        if endpoint == "GetSkills":
            code = [8000014, "8000014", "0"][calls.count(endpoint) - 1]
            return httpx.Response(200, json={"result": {"error_code": code}})
        return httpx.Response(200, json={"role": {"role_id": 1}})

    with (
        closing(Poe2HttpClient(sync_transport=httpx.MockTransport(respond))) as http,
        patch.object(wegame.time, "sleep") as sleep,
    ):
        bundle = wegame.fetch_wegame_bundle("a" * 20, http_client=http)
        assert wegame.fetch_wegame_bundle("a" * 20, http_client=http) == bundle
    assert calls == [
        "GetRoleInfo",
        "GetTalentTree",
        "GetEquipments",
        "GetSkills",
        "GetSkills",
        "GetSkills",
        "GetJewels",
        "GetRoleProfile",
    ]
    assert [call.args[0] for call in sleep.call_args_list] == [0.5, 1]


@pytest.mark.parametrize(
    ("status", "code", "timeout", "delays"),
    [
        (200, 8000014, 20, [0.5, 1, 1.5]),
        (200, 8000014, 0.1, []),
        (200, 8000015, 20, []),
        (503, 8000014, 20, []),
    ],
)
def test_wegame_error_and_timeout_limits(status, code, timeout, delays) -> None:
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(status, json={"result": {"error_code": code}})

    with (
        closing(
            Poe2HttpClient(timeout=timeout, sync_transport=httpx.MockTransport(respond))
        ) as http,
        patch.object(wegame.time, "sleep") as sleep,
        pytest.raises(
            httpx.HTTPStatusError if status == 503 else ValueError,
            match=str(status if status == 503 else code),
        ),
    ):
        wegame._post_wegame_json(http, "GetSkills", {})
    assert [call.args[0] for call in sleep.call_args_list] == delays
    assert len(calls) == len(delays) + 1


@pytest.mark.parametrize("prop", ["符文结界", "符文結界", "符文保護"])
def test_runic_ward_headers(prop, tmp_path, monkeypatch):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))

    from poe2brain.pob.cn import normalize_item_text_for_pob2
    from poe2brain.trade.item_parser import parse_clipboard_item

    raw = (
        f"Rarity: Rare\nMagic Hat\nIron Crown\n--------\n{prop}：254\n--------\n+20 to maximum Life"
    )
    item = parse_clipboard_item(raw)
    assert item.ward == 254
    assert [m.raw_text for m in item.mods] == ["+20 to maximum Life"]
    assert prop not in normalize_item_text_for_pob2(raw)
    assert "Runic Ward: 254" in normalize_item_text_for_pob2(
        f"Rarity: NORMAL\nIron Crown\n{prop}: 254"
    )


def _weapon_trigger_xml(label, implicit):
    bundle = {
        "equipments": {
            "equipments": [
                {
                    "inventoryId": "Weapon3",
                    "baseType": "Wand",
                    "implicitMods": [f"Grants Skill: {implicit}"],
                    "grantedSkills": [{"values": [[f"等级 20 {label}"]]}],
                }
            ]
        },
        "skills": {
            "skills": [
                {
                    "baseType": label,
                    "socketedItems": [{"baseType": "Rapid Attacks II", "support": True}],
                }
            ]
        },
    }
    return wegame_bundle_to_pob2_xml(bundle)[0]


@pytest.mark.parametrize(
    "label, name, skill_id",
    [
        ("Bone Shrapnel", "Bone Shrapnel Explosion", "TriggeredBoneShrapnelOnPinPlayer"),
        ("Ice Fragments", "Ice Fragments", "IceFragmentsPlayer"),
    ],
)
def test_item_grant_uses_engine_name_and_prefers_native_active(label, name, skill_id):
    xml = _weapon_trigger_xml(label, label)
    assert xml.count("Grants Skill:") == 1 and f"Grants Skill: Level 20 {name}" in xml
    active = ET.fromstring(xml).find(".//Skill/Gem")
    assert active.get("nameSpec") == name and active.get("skillId") == skill_id


def test_weapon_trigger_uses_engine_effect_with_supports(private_pob_service):
    xml = _weapon_trigger_xml("陨坑", "Crater")
    assert xml.count("Grants Skill:") == 1 and "Grants Skill: Level 20 Crater" in xml
    group = ET.fromstring(xml).find(".//Skill")
    assert group.get("source") == "Item:1:Withered Wand"
    assert group.get("slot") == "Weapon 1 Set 3" and group.get("set3") == "true"
    active = group.find("Gem")
    assert active.get("skillId") == "TriggeredCraterFromEnduranceChargePlayer"
    assert "gemId" not in active.attrib
    svc = private_pob_service
    stats = svc.load_build(xml, slot="trigger")
    assert stats.weapon_set == 3
    assert not any("Crater" in warning for warning in stats.unmodeled_1_0_elements)
    assert not any("Unknown gem" in warning for warning in stats.import_warnings)
    skill = svc.inspect_build("trigger")["skills"]["socketGroups"][0]
    assert skill["sourceItemName"] == "Withered Wand"
    assert skill["slot"] == "Weapon 1 Set 3"
    assert skill["mainActiveSkillName"] == "Crater"
    assert skill["gems"][0]["skillId"] == active.get("skillId")
    assert skill["gems"][1]["name"] == "Rapid Attacks II"
    assert skill["gems"][1]["isSupport"]
    batch = svc.bridge.call(
        "ablate_slots_batch",
        {"slot": "trigger", "scenarios": [{"id": "weapon", "unequipSlots": [skill["slot"]]}]},
    )
    assert batch["results"][0]["reason"] == "main_skill_item_grant"
    saved = svc.export_build(slot="trigger", fmt="xml")
    svc.unequip_item(skill["slot"], slot="trigger")
    assert not svc.inspect_build("trigger")["skills"]["socketGroups"]
    svc.load_build(saved, slot="trigger")
    restored = svc.inspect_build("trigger")["skills"]["socketGroups"][0]
    assert restored["gems"] == skill["gems"]
    svc.equip_item(
        "Rarity: NORMAL\nWithered Wand\nImplicits: 0", target_slot=skill["slot"], slot="trigger"
    )
    assert not svc.inspect_build("trigger")["skills"]["socketGroups"]


def test_triggered_client_label_and_support_do_not_collide():
    skills = [
        {"baseType": "Bone Shrapnel", "inventoryId": "Weapon"},
        {"baseType": "Spark", "socketedItems": [{"baseType": "Crater", "support": True}]},
    ]
    xml, _ = wegame_bundle_to_pob2_xml({"skills": {"skills": skills}})
    trigger, spark, support = ET.fromstring(xml).findall(".//Gem")
    assert trigger.get("skillId") == "TriggeredBoneShrapnelOnPinPlayer"
    assert spark.get("gemId").endswith("SkillGemSpark")
    assert support.get("gemId").endswith("SupportGemCrater")


def test_switchable_ascendancy_link_identity():
    def group(name, ws, support):
        return {
            "baseType": name,
            "weaponSet": ws,
            "socketedItems": [{"baseType": support, "support": True}],
        }

    groups = [
        group("大漠之沙", 1, "Rapid Attacks II"),
        group("Sand of the Dunes", 1, "Rapid Attacks II"),
        group("大漠之沙", 3, "Rapid Attacks II"),
        group("大漠之沙", 1, "Elemental Penetration"),
    ]
    xml, _ = wegame_bundle_to_pob2_xml(
        {
            "roleInfo": {"role": {"class_name": "万兵之主"}},
            "talentTree": {"talent_tree": {"hashes": [30726]}},
            "skills": {"skills": groups},
        }
    )
    skills = ET.fromstring(xml).findall(".//Skill")
    assert [s.get("set3") for s in skills] == ["false", "true", "false"]
    assert [s.findall("Gem")[1].get("nameSpec") for s in skills] == [
        "Rapid Attacks II",
        "Rapid Attacks II",
        "Elemental Penetration",
    ]


def test_wegame_multiline_custom_mods_and_karui_lesson_preserve_newlines(shared_pob_service):
    bundle = {
        "roleInfo": {"role": {"name": "自定义词缀测试", "level": 97, "class_name": "古灵使徒"}},
        "talentTree": {
            "talent_tree": {
                "hashes": [60287, 61963],
                "specialisations": {"set1": [], "set2": [], "set3": []},
                "skill_overrides": {
                    "60287": {
                        "id": "AscendancyMercenary3Notable2_1",
                        "stats": [
                            "所有需要[Strength|力量]的技能等级 +2",
                            "+20 最大生命",
                        ],
                    },
                    "61963": {
                        "id": "QuestFlagRewardPassiveAct4KaomTotemUsed",
                        "stats": ["[Armour|护甲]，[Evasion|闪避]与[EnergyShield|能量护盾]提高 30%"],
                    },
                },
                "quest_stats": [],
            }
        },
        "equipments": {"equipments": []},
        "skills": {"skills": []},
    }
    xml_str, _ = wegame_bundle_to_pob2_xml(bundle)
    root = ET.fromstring(xml_str)
    # Karui Lesson (61963) matches the native quest choice instead of leaking into customMods.
    quest_inp = root.find(
        "./Config/ConfigSet/Input[@name='questAct 4Eye of HinekoraTribal Medicine']"
    )
    assert quest_inp is not None
    assert "Armour, Evasion and Energy Shield" in (quest_inp.get("string") or "")

    # Multi-line custom modifiers use PoB2's native <CustomModifierBlock>, never attribute &#10;.
    assert root.find("./Config/ConfigSet/Input[@name='customMods']") is None
    block = root.find("./Config/ConfigSet/CustomModifierBlock")
    assert block is not None and block.text is not None
    assert block.text.splitlines() == [
        "+2 to Level of all Skills with a Strength requirement",
        "+20 to maximum Life",
    ]

    with shared_pob_service.ephemeral_slot("wegame_custom_mods") as slot:
        shared_pob_service.load_build(xml_str, slot=slot)
        insp = shared_pob_service.inspect_build(slot)
    cfg = insp["config"]
    assert cfg["customMods"].splitlines() == [
        "+2 to Level of all Skills with a Strength requirement",
        "+20 to maximum Life",
    ]
    assert cfg["unparsedCustomMods"] == []
    tribal = next(
        q for q in cfg["questRewards"] if q["key"] == "questAct 4Eye of HinekoraTribal Medicine"
    )
    assert tribal["selected"] is True
    assert tribal["reward"] == "30% increased Armour, Evasion and Energy Shield"


def test_wegame_corrupted_gem_level_and_flag_roundtrip(shared_pob_service):
    bundle = {
        "roleInfo": {"role": {"name": "腐化宝石测试", "level": 97, "class_name": "古灵使徒"}},
        "talentTree": {"talent_tree": {"hashes": []}},
        "equipments": {"equipments": []},
        "skills": {
            "skills": [
                {
                    "baseType": "元素要害",
                    "inventoryId": "Skill",
                    "corrupted": True,
                    "properties": [
                        {"name": "等级", "values": [["18", 1]]},
                        {"name": "", "values": [["技能石等级 17", 0]]},
                        {"name": "", "values": [["由腐化 +1 等级", 1]]},
                        {"name": "[Quality|品质]", "values": [["+20%", 1]]},
                    ],
                },
                {
                    "baseType": "永恒狂怒",
                    "inventoryId": "Skill",
                    "corrupted": True,
                    "properties": [
                        {"name": "等级", "values": [["14", 0]]},
                        {"name": "[Quality|品质]", "values": [["+23%", 1]]},
                    ],
                },
            ]
        },
    }
    xml_str, _ = wegame_bundle_to_pob2_xml(bundle)
    root = ET.fromstring(xml_str)
    ew = root.find(".//Gem[@nameSpec='Elemental Weakness']")
    er = root.find(".//Gem[@nameSpec='Eternal Rage']")
    assert ew is not None and ew.get("level") == "17"
    assert ew.get("corrupted") == "true" and ew.get("corruptLevel") == "1"
    assert er is not None and er.get("corrupted") == "true" and er.get("corruptLevel") is None

    with shared_pob_service.ephemeral_slot("wegame_corrupt_gem") as slot:
        shared_pob_service.load_build(xml_str, slot=slot)
        insp = shared_pob_service.inspect_build(slot)
        audit = shared_pob_service.audit_build(slot=slot)
    gems_by_name = {
        g["name"]: g for sg in insp["skills"]["socketGroups"] for g in sg["gems"]
    }
    ew_gem = gems_by_name["Elemental Weakness"]
    assert ew_gem["level"] == 17
    assert ew_gem["corruptLevel"] == 1
    assert ew_gem["corrupted"] is True
    assert ew_gem["effectiveLevel"] == 18
    assert gems_by_name["Eternal Rage"]["corrupted"] is True
    assert gems_by_name["Eternal Rage"]["corruptLevel"] == 0
    assert not any(w.code == "curse_monster_level_cap" for w in audit.unmodeled_mechanics)
