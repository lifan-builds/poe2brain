# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoE2 1.0.0 character import resilience & per-build 1.0 entity delta audit tests.

Source of truth: Official GGG PoE2 1.0.0 ("Conquerors of Wraeclast") Patch Notes
(https://pathofexile2.com/community/post/683).
"""

from __future__ import annotations

import json
from collections.abc import Generator
from typing import Any
from xml.etree import ElementTree as ET

import pytest

from poe2brain.pob.audit import _collect_build_1_0_entity_deltas, is_pob2_1_0_calc_drift_active
from poe2brain.pob.bridge import Pob2Bridge
from poe2brain.pob.guide_importers import (
    GuideBuildSpec,
    GuideGemSpec,
    GuideItemSpec,
    GuideSkillGroup,
    synthesize_pob2_xml,
)
from poe2brain.pob.service import BuildService
from poe2brain.pob.wegame import wegame_bundle_to_pob2_xml

_OFFICIAL_URL = "https://pathofexile2.com/community/post/683"


@pytest.fixture(scope="module")
def live_bridge() -> Generator[Pob2Bridge, None, None]:
    bridge = Pob2Bridge(use_daemon=False)
    try:
        yield bridge
    finally:
        try:
            bridge.set_patch_overlay("1.0")
        except Exception:
            pass
        bridge.close()


def test_xml_import_resilience_duelist_shadow_tree_1_0_and_unknown_nodes(
    live_bridge: Pob2Bridge,
) -> None:
    xml_duelist = (
        "<PathOfBuilding2>\n"
        '  <Build level="90" targetVersion="0_1" className="Duelist" '
        'ascendClassName="The Knight" mainSocketGroup="1"/>\n'
        '  <Tree activeSpec="1">\n'
        '    <Spec treeVersion="1_0" classId="99" ascendClassId="2" classInternalId="999" '
        'ascendancyInternalId="Duelist1" nodes="55048,999991,999992,999993">\n'
        "      <Sockets>\n"
        '        <Socket nodeId="888881" itemId="1"/>\n'
        "      </Sockets>\n"
        "    </Spec>\n"
        "  </Tree>\n"
        '  <Skills activeSkillSet="1">\n'
        '    <SkillSet id="1">\n'
        '      <Skill enabled="true" mainActiveSkill="1" includeInFullDPS="true">\n'
        '        <Gem nameSpec="Shockburst Shards" level="20" quality="0" enabled="true"/>\n'
        '        <Gem nameSpec="Surprise Attack" level="20" quality="0" enabled="true"/>\n'
        '        <Gem nameSpec="Brand New 1.0 Sword Slash" level="20" quality="0" '
        'enabled="true"/>\n'
        "      </Skill>\n"
        "    </SkillSet>\n"
        "  </Skills>\n"
        '  <Items activeItemSet="1">\n'
        '    <Item id="1">\n'
        "Rarity: RARE\n"
        "Knight's Blade\n"
        "Tempered One Hand Sword\n"
        "Implicits: 0\n"
        "80% increased Physical Damage\n"
        "    </Item>\n"
        '    <Item id="2">\n'
        "Rarity: RARE\n"
        "Knight's Targe\n"
        "Ironbark Targe\n"
        "Implicits: 0\n"
        "+60 to maximum Life\n"
        "    </Item>\n"
        '    <ItemSet id="1">\n'
        '      <Slot name="Weapon 1" itemId="1"/>\n'
        '      <Slot name="Weapon 2" itemId="2"/>\n'
        "    </ItemSet>\n"
        "  </Items>\n"
        '  <Config activeConfigSet="1"><ConfigSet id="1"/></Config>\n'
        "</PathOfBuilding2>"
    )

    svc = BuildService(bridge=live_bridge)
    stats = svc.load_build(xml_duelist, slot="res_duelist")
    assert stats.level == 90
    ping = live_bridge.ping()
    has_tree_1_0 = bool(ping.get("tree10OverlayActive") or ping.get("hasNativeTree10"))
    joined = " | ".join(stats.unmodeled_1_0_elements)
    if has_tree_1_0:
        # Bundled/native TreeData/1_0 resolves Duelist & Knight while filtering bogus IDs.
        assert stats.class_name == "Duelist"
        assert stats.ascendancy_name == "Knight"
    else:
        assert stats.class_name == "Mercenary"
        assert "class:Duelist" in joined
        assert "ascendancy:The Knight" in joined
        assert "tree_version:1_0" in joined
    assert "unknown_passive_nodes:3" in joined
    assert "unknown_jewel_sockets:1" in joined
    assert "unknown_gem:Brand New 1.0 Sword Slash" in joined
    assert any("unmodeled_1_0_elements:" in w for w in stats.import_warnings)

    # Verify Shadow / The Assassin XML also loads cleanly (natively on 1_0 or Monk fallback on 0_5)
    xml_shadow = (
        "<PathOfBuilding2>\n"
        '  <Build level="88" targetVersion="0_1" className="Shadow" '
        'ascendClassName="The Assassin" mainSocketGroup="1"/>\n'
        '  <Tree activeSpec="1">\n'
        '    <Spec treeVersion="1_0" classId="100" ascendClassId="1" '
        'nodes="999901,999902"/>\n'
        "  </Tree>\n"
        '  <Skills activeSkillSet="1">\n'
        '    <SkillSet id="1">\n'
        '      <Skill enabled="true" mainActiveSkill="1" includeInFullDPS="true">\n'
        '        <Gem nameSpec="Arc" level="20" quality="0" enabled="true"/>\n'
        '        <Gem nameSpec="Find Weakness" level="20" quality="0" enabled="true"/>\n'
        "      </Skill>\n"
        "    </SkillSet>\n"
        "  </Skills>\n"
        '  <Items activeItemSet="1">\n'
        '    <Item id="1">\n'
        "Rarity: RARE\n"
        "Shadow Blade\n"
        "Wicked Dagger\n"
        "Implicits: 0\n"
        "+30% to Critical Hit Chance\n"
        "    </Item>\n"
        '    <Item id="2">\n'
        "Rarity: RARE\n"
        "Shadow Trap\n"
        "Frostbite Trap\n"
        "Implicits: 0\n"
        "+40 to Intelligence\n"
        "    </Item>\n"
        '    <ItemSet id="1">\n'
        '      <Slot name="Weapon 1" itemId="1"/>\n'
        '      <Slot name="Weapon 2" itemId="2"/>\n'
        "    </ItemSet>\n"
        "  </Items>\n"
        '  <Config activeConfigSet="1"><ConfigSet id="1"/></Config>\n'
        "</PathOfBuilding2>"
    )
    shadow_stats = svc.load_build(xml_shadow, slot="res_shadow")
    shadow_joined = " | ".join(shadow_stats.unmodeled_1_0_elements)
    if has_tree_1_0:
        assert shadow_stats.class_name == "Shadow"
        assert shadow_stats.ascendancy_name == "Assassin"
    else:
        assert shadow_stats.class_name == "Monk"
        assert "class:Shadow" in shadow_joined
        assert "ascendancy:The Assassin" in shadow_joined
    assert "unknown_passive_nodes:2" in shadow_joined
    # Ensure XML slot persistence survives switching back to res_duelist
    duelist_again = svc.get_stats(slot="res_duelist")
    assert any("unknown_passive_nodes:3" in x for x in duelist_again.unmodeled_1_0_elements)
    if has_tree_1_0:
        assert duelist_again.class_name == "Duelist"
        # Also verify explicit 0_5 XML with 1.0 Duelist still falls back cleanly to Mercenary
        xml_05_duelist = xml_duelist.replace('treeVersion="1_0"', 'treeVersion="0_5"')
        fb_stats = svc.load_build(xml_05_duelist, slot="res_duelist_05")
        assert fb_stats.class_name == "Mercenary"
        assert any("class:Duelist" in x for x in fb_stats.unmodeled_1_0_elements)
    else:
        assert any("class:Duelist" in x for x in duelist_again.unmodeled_1_0_elements)


def test_ggg_character_json_and_build_json_import_resilience(live_bridge: Pob2Bridge) -> None:
    """GGG character JSON & .build JSON with 1.0 Duelist/Shadow & unknown nodes never crash."""
    char_payload = {
        "character": {
            "name": "Shadow10Launch",
            "class": "The Infiltrator",
            "level": 85,
            "league": "Conquerors of Wraeclast",
            "passives": {
                "hashes": [999111, 999222, 999333],
                "specialisations": {"set1": [999444]},
                "skill_overrides": {},
                "jewel_data": {},
                "quest_stats": [],
            },
            "equipment": [
                {
                    "inventoryId": "Weapon",
                    "name": "Nightfang",
                    "typeLine": "Shadowsteel Dagger",
                    "baseType": "Dagger",
                    "frameType": 2,
                    "explicitMods": ["+40 to Intelligence"],
                },
                {
                    "inventoryId": "Offhand",
                    "name": "Aegis",
                    "typeLine": "Gilded Crest Shield",
                    "baseType": "Crest Shield",
                    "frameType": 2,
                    "explicitMods": ["+50 to maximum Life"],
                },
            ],
            "jewels": [],
            "skills": [
                {
                    "baseType": "Projected Mirage",
                    "typeLine": "Projected Mirage",
                    "socketedItems": [
                        {
                            "baseType": "Surprise Attack",
                            "typeLine": "Surprise Attack",
                            "support": True,
                        }
                    ],
                }
            ],
        }
    }
    svc = BuildService(bridge=live_bridge)
    stats = svc.import_ggg_character_json(json.dumps(char_payload), slot="ggg_shadow")
    assert stats.level == 85
    # On native PoB2 1_0 tree, "The Infiltrator" resolves natively to Shadow / Infiltrator
    assert stats.class_name == "Shadow"
    assert stats.ascendancy_name == "Infiltrator"
    joined = " | ".join(stats.unmodeled_1_0_elements)
    assert "unknown_passive_nodes:4" in joined

    # GGG .build planner JSON with Duelist / The Master at Arms
    planner_doc = {
        "name": "Duelist Planner 1.0",
        "ascendancy": "The Master at Arms",
        "passives": [],
        "skills": [
            {
                "id": "Shockburst Shards",
                "support_skills": ["Surprise Attack", "Find Weakness"],
            }
        ],
        "inventory_slots": [],
    }
    p_stats = svc.load_build(json.dumps(planner_doc), slot="ggg_duelist", level=92)
    assert p_stats.level == 92
    assert p_stats.class_name == "Duelist"
    assert p_stats.ascendancy_name == "Master at Arms"


def test_wegame_and_guide_synthesizer_1_0_resilience_roundtrip(live_bridge: Pob2Bridge) -> None:
    """WeGame bundle & guide synthesizer handle Duelist/Shadow, unknown nodes & 1.0 renames."""
    wegame_bundle: dict[str, Any] = {
        "roleInfo": {"role": {"name": "DuelistCN", "level": 91, "class_name": "决斗者"}},
        "talentTree": {
            "talent_tree": {
                "hashes": [55048, 9998881, 9998882],
                "specialisations": {"set1": [], "set2": []},
                "skill_overrides": {},
                "quest_stats": [],
            }
        },
        "equipments": {
            "equipments": [
                {
                    "inventoryId": "Weapon",
                    "name": "测试长剑",
                    "baseType": "Tempered Sword",
                    "typeLine": "Tempered Sword",
                    "frameType": 2,
                    "explicitMods": ["+20 to Strength"],
                },
                {
                    "inventoryId": "Offhand",
                    "name": "测试圆盾",
                    "baseType": "Sunforged Targe",
                    "typeLine": "Sunforged Targe",
                    "frameType": 2,
                    "explicitMods": ["+50 to maximum Life"],
                },
            ]
        },
        "skills": {
            "skills": [
                {
                    "inventoryId": "Skill",
                    "baseType": "Shockburst Shards",
                    "typeLine": "Shockburst Shards",
                    "socketedItems": [
                        {
                            "baseType": "Surprise Attack",
                            "typeLine": "Surprise Attack",
                            "support": True,
                        },
                        {
                            "baseType": "Find Weakness",
                            "typeLine": "Find Weakness",
                            "support": True,
                        },
                        {
                            "baseType": "Unseen 1.0 Blade Skill",
                            "typeLine": "Unseen 1.0 Blade Skill",
                            "support": True,
                        },
                    ],
                }
            ]
        },
        "jewels": {},
    }
    notes: list[str] = []
    wg_xml, char_name = wegame_bundle_to_pob2_xml(wegame_bundle, notes=notes)
    assert char_name == "DuelistCN"
    assert 'className="Duelist"' in wg_xml
    assert "SkillGemGalvanicShards" in wg_xml and (
        "Shockburst Shards" in wg_xml or "Galvanic Shards" in wg_xml
    )
    assert "SupportGemBlind" in wg_xml and ("Surprise Attack" in wg_xml or "Blind I" in wg_xml)
    assert "SupportGemAmbush" in wg_xml and ("Find Weakness" in wg_xml or "Ambush" in wg_xml)
    assert "unknown_passive_nodes:2" in wg_xml
    assert "unknown_gem:Unseen 1.0 Blade Skill" in wg_xml
    assert any("1.0" in n for n in notes)

    svc = BuildService(bridge=live_bridge)
    wg_stats = svc.load_build(wg_xml, slot="wg_duelist")
    assert wg_stats.level == 91
    assert wg_stats.class_name == "Duelist"
    assert any("unknown_passive_nodes:2" in x for x in wg_stats.unmodeled_1_0_elements)
    wg_summary = live_bridge.call("get_build_summary", {"slot": "wg_duelist"})
    wg_gem_names = {g["name"] for g in wg_summary["skills"]["socketGroups"][0]["gems"]}
    assert wg_gem_names & {"Galvanic Shards", "Shockburst Shards"}
    assert wg_gem_names & {"Blind I", "Surprise Attack"}
    assert wg_gem_names & {"Ambush", "Find Weakness"}

    # Guide synthesizer with Shadow / The Assassin + renamed support + unknown passive node
    guide_spec = GuideBuildSpec(
        title="Shadow Assassin 1.0 Guide",
        class_name="Shadow",
        ascendancy_name="The Assassin",
        level=90,
        skill_groups=[
            GuideSkillGroup(
                gems=[
                    GuideGemSpec(name="Projected Mirage", is_support=False),
                    GuideGemSpec(name="Surprise Attack", is_support=True),
                    GuideGemSpec(name="Blinding Potency", is_support=True),
                ],
                is_main=True,
            )
        ],
        items=[
            GuideItemSpec(
                slot="Weapon 1",
                name="Shadow Fang",
                base_type="Wicked Dagger",
                rarity="RARE",
                explicits=["+30 to Dexterity"],
            )
        ],
        passive_node_ids=[55048, 9997771],
    )
    guide_xml = synthesize_pob2_xml(guide_spec)
    assert 'className="Shadow"' in guide_xml
    assert "SkillGemMirageArcher" in guide_xml and (
        "Projected Mirage" in guide_xml or "Mirage Archer" in guide_xml
    )
    assert "SupportGemBlindTwo" in guide_xml and (
        "Blinding Potency" in guide_xml or "Blind II" in guide_xml
    )
    assert "unknown_passive_nodes:1" in guide_xml

    g_stats = svc.load_build(guide_xml, slot="guide_shadow")
    assert g_stats.class_name == "Shadow"
    assert g_stats.ascendancy_name == "Assassin"
    assert any("unknown_passive_nodes:1" in x for x in g_stats.unmodeled_1_0_elements)
    g_summary = live_bridge.call("get_build_summary", {"slot": "guide_shadow"})
    g_gem_names = {g["name"] for g in g_summary["skills"]["socketGroups"][0]["gems"]}
    assert g_gem_names & {"Mirage Archer", "Projected Mirage"}
    assert g_gem_names & {"Blind I", "Surprise Attack"}
    assert g_gem_names & {"Blind II", "Blinding Potency"}


def test_audit_surfaces_per_build_1_0_entity_deltas_and_auto_disables_on_1_0_tree(
    live_bridge: Pob2Bridge,
) -> None:
    """`audit_build` populates concrete `patch_1_0_entity_deltas` for equipped build entities."""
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
    from collections import deque

    from poe2brain.knowledge.tree import try_load_passive_tree

    tree = try_load_passive_tree()
    assert tree is not None
    start_id = tree.get_class("Witch").start_node_id  # type: ignore[union-attr]
    parent: dict[int, int | None] = {start_id: None}
    q: deque[int] = deque([start_id])
    while q:
        cur = q.popleft()
        if cur == 55048:
            break
        for nxt in tree.adjacency.get(cur, ()):
            nd = tree.nodes.get(nxt)
            if nxt not in parent and nd is not None and not nd.ascendancy_name:
                parent[nxt] = cur
                q.append(nxt)
    pa_nodes: list[int] = []
    node: int | None = 55048
    while node is not None:
        pa_nodes.append(node)
        node = parent[node]
    pa_nodes_csv = ",".join(str(n) for n in reversed(pa_nodes))

    xml = (
        "<PathOfBuilding2>\n"
        '  <Build level="90" targetVersion="0_1" className="Witch" '
        'ascendClassName="Blood Mage" mainSocketGroup="1"/>\n'
        '  <Tree activeSpec="1">\n'
        '    <Spec treeVersion="1_0" classId="1" ascendClassId="2" classInternalId="1" '
        f'ascendancyInternalId="Witch2" nodes="{pa_nodes_csv}"/>\n'
        "  </Tree>\n"
        '  <Skills activeSkillSet="1">\n'
        '    <SkillSet id="1">\n'
        '      <Skill enabled="true" mainActiveSkill="1" includeInFullDPS="true">\n'
        '        <Gem nameSpec="Spark" level="20" quality="0" enabled="true"/>\n'
        '        <Gem nameSpec="Surprise Attack" level="20" quality="0" enabled="true"/>\n'
        "      </Skill>\n"
        "    </SkillSet>\n"
        "  </Skills>\n"
        '  <Items activeItemSet="1">\n'
        f'    <Item id="1">\n{brass_dome}\n    </Item>\n'
        f'    <Item id="2">\n{rathpith}\n    </Item>\n'
        '    <ItemSet id="1">\n'
        '      <Slot name="Body Armour" itemId="1"/>\n'
        '      <Slot name="Weapon 2" itemId="2"/>\n'
        "    </ItemSet>\n"
        "  </Items>\n"
        '  <Config activeConfigSet="1"><ConfigSet id="1"/></Config>\n'
        "</PathOfBuilding2>"
    )

    svc = BuildService(bridge=live_bridge)
    svc.load_build(xml, slot="audit_deltas")
    audit = svc.audit_build(slot="audit_deltas")

    from poe2brain.pob.bridge import has_native_pob2_1_0_data
    from poe2brain.pob.slim import project_pob_audit

    native_1_0 = has_native_pob2_1_0_data()
    expected_overlay = "off" if native_1_0 else "1.0"
    assert audit.patch_overlay == expected_overlay
    slim_audit = project_pob_audit(audit.model_dump())
    assert slim_audit["patch_overlay"] == expected_overlay
    if not native_1_0:
        assert "patch_1_0_entity_deltas" in audit.warning_codes
        deltas_by_type: dict[str, set[str]] = {}
        for d in audit.patch_1_0_entity_deltas:
            assert d["source_url"] == _OFFICIAL_URL
            deltas_by_type.setdefault(d["entity_type"], set()).add(d["name"])

        assert "Blood Mage" in deltas_by_type.get("ascendancy", set())
        assert "Pain Attunement" in deltas_by_type.get("keystone", set())
        assert "The Brass Dome" in deltas_by_type.get("unique", set())
        assert "Rathpith Globe" in deltas_by_type.get("unique", set())
        assert "Spark" in deltas_by_type.get("skill_gem", set())
        assert "Surprise Attack" in deltas_by_type.get("support_gem", set())

    # Stays active on TreeData/1_0 when upstream Data/*.lua is still 0.5.5,
    # and auto-disables cleanly once upstream ships native 1.0 .datc64 exports.
    assert (
        is_pob2_1_0_calc_drift_active(loaded_tree_version="1_0", has_native_1_0_data=False)
        is True
    )
    assert (
        is_pob2_1_0_calc_drift_active(loaded_tree_version="1_0", has_native_1_0_data=True)
        is False
    )
    assert (
        _collect_build_1_0_entity_deltas(
            sust_stats=audit.sustainable_pinnacle_stats,
            skills_block=None,
            loaded_tree_version="1_0",
            has_native_1_0_data=True,
        )
        == []
    )


def test_equipment_slot_aliases_and_explicit_third_weapon_set() -> None:
    from types import SimpleNamespace

    from poe2brain.pob.fix_gaps.stages import _resolve_active_weapon_set
    from poe2brain.pob.slots import EQUIPMENT_SLOTS, normalize_slot_name, weapon_set_for_slot

    assert all(normalize_slot_name(slot) == slot for slot in EQUIPMENT_SLOTS)
    assert {f"Charm {i}" for i in range(1, 7)} <= set(EQUIPMENT_SLOTS)
    for hand in (1, 2):
        assert normalize_slot_name(f"Weapon {hand} Set 2") == f"Weapon {hand} Swap"
        assert weapon_set_for_slot(f"weapon_{hand}_set_3") == 3
    assert _resolve_active_weapon_set(SimpleNamespace(weapon_set=3), {}) == 3
    assert _resolve_active_weapon_set(SimpleNamespace(), {"weaponSwap": {"activeSet": 3}}) == 3
    assert _resolve_active_weapon_set(SimpleNamespace(item_tab_weapon_set=3), {}) == 3
    for binding in ({"slot": "Weapon 2 Set 3"}, {"weaponSet": "Set 3"}):
        skills = {"socketGroups": [{"isMainSkill": True, **binding}], "itemTabWeaponSet": 1}
        assert _resolve_active_weapon_set(SimpleNamespace(), {"skills": skills}) == 3


def test_maxroll_set_history_and_union_of_allocations() -> None:
    from xml.etree import ElementTree as ET

    from poe2brain.pob.guide_importers import _extract_build_spec_from_dict

    history = [
        {"set": 1, "add": [32805, 49122]},
        {"set": 2, "id": 8478},
        {"set": 3, "id": 49122},
        {"set": 3, "add": [18262, 13437]},
        {"remove": [13437]},
    ]
    spec = _extract_build_spec_from_dict(
        {"class": "Duelist", "passives": {"variants": [{"history": history}]}},
        default_title="Weapon masteries",
    )
    assert spec is not None and spec.passive_node_ids == []
    assert spec.weapon_set1_node_ids == [32805]
    assert spec.weapon_set2_node_ids == [8478]
    assert spec.weapon_set3_node_ids == [49122, 18262]
    spec.passive_node_ids = [50042, 32805]
    xml = ET.fromstring(synthesize_pob2_xml(spec)).find("Tree/Spec")
    assert xml is not None and xml.get("nodes") == "50042,32805,8478,49122,18262"
    assert xml.find("WeaponSet3").get("nodes") == "49122,18262"


def test_passive_url_mastery_and_warband_roundtrip(live_bridge: Pob2Bridge) -> None:
    import base64
    import struct
    from xml.etree import ElementTree as ET

    from poe2brain.pob.guide_importers import decode_passive_tree_url

    raw = struct.pack(">IBBB3HBB4H", 6, 3, 1, 3, 42459, 635, 50042, 0, 2, 19007, 635, 1234, 50042)
    code = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    result = decode_passive_tree_url(f"https://pathofexile2.com/passive-skill-tree/{code}")
    spec = ET.fromstring(result.pob_xml).find("Tree/Spec")
    assert spec is not None and spec.get("masteryEffects") == "{50042,1234}"
    assert spec.find("Overrides/VariantOverride").attrib == {"nodeId": "635", "effectId": "19007"}
    live_bridge.call("load_build_xml", {"slot": "redblade", "xml": result.pob_xml})
    tree = live_bridge.call("get_build_summary", {"slot": "redblade"})["tree"]
    lesson = next(node for node in tree["ascendancyNodes"] if node["id"] == 635)
    assert lesson["name"] == "Redblade"
    assert "Grants Skill: Forge of the Molten One" in lesson["stats"]


def test_spirit_set_numbers_breakdown_and_missing_calculations() -> None:
    from types import SimpleNamespace

    from poe2brain.pob.spirit.optimizer import optimize_spirit_reservations

    def stats(ws: int, total: int) -> dict[str, Any]:
        return {
            "CalculatedWeaponSet": ws,
            "SpiritCalculated": True,
            "Spirit": total,
            "SpiritReserved": ws * 10,
            "SpiritUnreserved": total - ws * 10,
            "spiritBreakdown": [
                {"label": "Blink", "totalReserved": ws * 10, "weaponSet": f"Set {ws}"}
            ],
        }

    one, two, three = stats(1, 100), stats(2, 150), stats(3, 230)
    swap = {
        "alternateStats": one,
        "alternateSet": 1,
        "weaponSetCount": 3,
        "alternateSets": [{"set": 3, "stats": three}, {"set": 1, "stats": one}],
    }
    summary = {"stats": two, "weaponSwap": swap}
    service = SimpleNamespace(bridge=SimpleNamespace(call=lambda *_: summary))
    report = optimize_spirit_reservations(service, weapon_set=3)
    assert [
        (p.weapon_set, p.spirit_total, p.spirit_reserved, p.spirit_unreserved)
        for p in report.weapon_set_pools
    ] == [(1, 100, 10, 90), (2, 150, 20, 130), (3, 230, 30, 200)]
    assert report.capacity == 230
    assert report.spirit_breakdown[0].total_reserved == 30
    assert report.current_reservations[0].cost == 30

    swap["alternateSets"] = {"1": one, "3": three}
    assert optimize_spirit_reservations(service, weapon_set=3).capacity == 230

    swap["alternateSets"] = [{"set": 1, "stats": one}]
    missing = optimize_spirit_reservations(service, weapon_set=3)
    assert missing.capacity is None
    pool = missing.weapon_set_pools[2]
    assert not pool.spirit_calculated
    assert pool.spirit_total is pool.spirit_reserved is pool.spirit_unreserved is None
    assert json.loads(missing.model_dump_json())["weapon_set_pools"][2]["spirit_total"] is None

    summary["weaponSwap"] = {"alternate": stats(3, 0)}
    legacy = optimize_spirit_reservations(service, weapon_set=3)
    assert legacy.capacity == 0
    assert legacy.weapon_set_pools[2].spirit_calculated
    assert legacy.weapon_set_pools[0].spirit_total is None


def test_native_three_weapon_set_spirit_budgets(live_bridge: Pob2Bridge) -> None:
    from poe2brain.pob.spirit.optimizer import optimize_spirit_reservations

    spec = GuideBuildSpec(
        title="Manifold Master",
        class_name="Duelist",
        ascendancy_name="The Master at Arms",
        passive_node_ids=[34463, 50042],
        weapon_set1_node_ids=[32805],
        weapon_set2_node_ids=[8478],
        weapon_set3_node_ids=[49122],
        skill_groups=[GuideSkillGroup(gems=[GuideGemSpec(name="Spark")])],
        items=[
            GuideItemSpec(
                slot=slot,
                raw_text=(
                    "Rarity: RARE\nDusk Bite\nWithered Wand\nImplicits: 0\n"
                    f"+{amount} to Spirit"
                ),
            )
            for slot, amount in (("Weapon 1", 10), ("Weapon 1 Set 2", 40), ("Weapon 1 Set 3", 75))
        ],
    )
    service = BuildService(bridge=live_bridge)
    service.load_build(synthesize_pob2_xml(spec), slot="three_sets")
    tree = live_bridge.call("get_build_summary", {"slot": "three_sets"})["tree"]
    assert [tree[f"weaponSet{i}NodeIds"] for i in (1, 2, 3)] == [[32805], [8478], [49122]]
    report = optimize_spirit_reservations(service, slot="three_sets", weapon_set=3)
    first, second, third = report.weapon_set_pools
    assert second.spirit_total - first.spirit_total == 30
    assert third.spirit_total - first.spirit_total == 65
    assert report.capacity == third.spirit_total


@pytest.mark.parametrize("active", [1, 2])
def test_build_header_only_reconciles_active_spec(live_bridge: Pob2Bridge, active: int) -> None:
    specs = [(3, 2), (3, 1), (4, 0)]
    header = "Knight" if active == 1 else "Master at Arms"
    guide = GuideBuildSpec(title="Multi", class_name="Duelist", ascendancy_name=header)
    root = ET.fromstring(synthesize_pob2_xml(guide))
    tree = root.find("Tree")
    tree.clear()
    tree.set("activeSpec", str(active))
    for index, (cid, asc) in enumerate(specs, 1):
        ET.SubElement(
            tree,
            "Spec",
            treeVersion="1_0",
            classId=str(cid),
            ascendClassId=str(0 if index == active else asc),
            nodes="",
        )
    service = BuildService(bridge=live_bridge)
    service.load_build(ET.tostring(root, encoding="unicode"), slot="multi_spec")
    root = ET.fromstring(service.export_build("multi_spec", fmt="xml"))
    assert [
        (int(s.get("classId")), int(s.get("ascendClassId"))) for s in root.findall("Tree/Spec")
    ] == specs


@pytest.mark.parametrize(
    ("effect", "name"), [(19007, "Redblade"), (19993, "Mutewind"), (20051, "Brinerot")]
)
def test_ggg_variant_choice_round_trip(live_bridge: Pob2Bridge, effect: int, name: str) -> None:
    service = BuildService(bridge=live_bridge)
    spec = GuideBuildSpec(
        title=name,
        class_name="Duelist",
        ascendancy_name="Master at Arms",
        passive_node_ids=[42459, 635],
        variant_overrides={635: effect},
    )
    service.load_build(synthesize_pob2_xml(spec), slot="warband")
    exported = service.export_build("warband", fmt="ggg_json")
    assert [
        p["variant_effect_id"] for p in json.loads(exported)["passives"] if "variant_effect_id" in p
    ] == [effect]
    service.load_build(exported, slot="warband_copy")
    nodes = service.inspect_build("warband_copy")["tree"]["ascendancyNodes"]
    assert next(n["name"] for n in nodes if n["id"] == 635) == name
    xml = service.export_build("warband_copy", fmt="xml")
    assert ET.fromstring(xml).find("Tree/Spec/Overrides/VariantOverride").attrib == {
        "nodeId": "635",
        "effectId": str(effect),
    }
    service.load_build(xml, slot="warband_reload")
    assert service.inspect_build("warband_reload")["tree"]["variantOverrides"] == [
        {
            "nodeId": 635,
            "effectId": effect,
            "name": name,
            "stringId": "AscendancyDuelist1StyleSelection2",
        }
    ]


def test_unused_third_set_without_swap_equipment(live_bridge: Pob2Bridge) -> None:
    service = BuildService(bridge=live_bridge)
    spec = GuideBuildSpec(
        title="Manifold Master",
        class_name="Duelist",
        ascendancy_name="Master at Arms",
        passive_node_ids=[34463, 50042],
    )
    service.load_build(synthesize_pob2_xml(spec), slot="empty_swap")
    report = service.optimize_spirit("empty_swap", weapon_set=3)
    assert report.capacity == report.weapon_set_pools[0].spirit_total == 100
    tree = service.analyze_weapon_set_tree("empty_swap")
    assert tree.ws3_unused_points == tree.ws1_unused_points > 0


def test_inactive_set_item_diff_and_spirit_apply(live_bridge: Pob2Bridge) -> None:
    service = BuildService(bridge=live_bridge)
    slot = "alternate_calc"
    spec = GuideBuildSpec(
        title="Alternate set",
        class_name="Duelist",
        ascendancy_name="Master at Arms",
        passive_node_ids=[34463, 50042],
        skill_groups=[
            GuideSkillGroup(gems=[GuideGemSpec(name=name)]) for name in ("Spark", "Herald of Ice")
        ],
        items=[
            GuideItemSpec(
                slot="Weapon 1 Set 3",
                name="Night Cry",
                base_type="Withered Wand",
                explicits=["+75 to Spirit"],
            )
        ],
    )
    root = ET.fromstring(synthesize_pob2_xml(spec))
    root.find("Skills/SkillSet/Skill").set("includeInFullDPS", "true")
    service.load_build(ET.tostring(root, encoding="unicode"), slot=slot)
    candidate = {
        "targetSlot": "Weapon 1 Set 3",
        "itemText": "Rarity: RARE\nDawn\nWithered Wand\nImplicits: 0\n"
        "+95 to Spirit\n100% increased Spell Damage",
    }
    single = live_bridge.call("diff_item", {"slot": slot, **candidate})
    batch = live_bridge.call("diff_items_batch", {"slot": slot, "items": [candidate]})
    for diff in (single, batch["results"][0]):
        assert diff["before"]["Spirit"] == 175
        assert diff["delta"]["Spirit"] == 20
        assert diff["delta"]["TotalDPS"] > 0
        assert diff["delta"]["FullDPS"] > 0
    assert service.get_stats(slot).item_tab_weapon_set == 1

    report = service.optimize_spirit(
        slot, weapon_set=3, exclude_skills=["Herald of Ice"], apply=True
    )
    assert report.applied
    assert "Herald of Ice" in {s.skill_name for s in report.dropped_skills}
    assert not service.inspect_build(slot)["skills"]["socketGroups"][1]["enabled"]
    assert report.pob_verified_unreserved_after == 175
    assert service.get_stats(slot).spirit_unreserved == 100


def test_planner_roundtrip_keeps_global_skills_and_supports(live_bridge: Pob2Bridge) -> None:
    service = BuildService(bridge=live_bridge)
    doc = json.dumps(
        {
            "name": "Global skill effects",
            "ascendancy": "Witch3b",
            "skills": [
                {
                    "id": "Essence Drain",
                    "additional_text": "Level 18, 20% Quality",
                    "support_skills": ["Swift Affliction II"],
                },
                {"id": "Herald of Ice", "additional_text": "Level 18"},
            ],
        }
    )
    stats = service.load_build(doc, slot="globals", level=80)
    assert stats.main_skill == "Essence Drain"
    assert stats.player_skill_dps > 0
    assert stats.spirit_reserved == 30
    exported = json.loads(service.export_build("globals", fmt="ggg_json"))
    assert len(exported["skills"]) == 2
    assert len(exported["skills"][0]["support_skills"]) == 1
    assert exported["skills"][0]["additional_text"] == "Level 18, 20% Quality"
    xml = service.export_build("globals", fmt="xml")
    assert len(ET.fromstring(xml).findall(".//SkillSet/Skill")) == 2
    restored = service.load_build(xml, slot="restored_globals")
    assert restored.skill_groups == stats.skill_groups
    assert restored.spirit_reserved == stats.spirit_reserved


def test_planner_export_preserves_selected_group_without_reordering_slot(
    live_bridge: Pob2Bridge,
) -> None:
    service = BuildService(bridge=live_bridge)
    xml = """<PathOfBuilding2><Build level="80" targetVersion="0_1" mainSocketGroup="2"/>
        <Skills><SkillSet id="1">
            <Skill enabled="true"><Gem nameSpec="Arc" level="18"/></Skill>
            <Skill enabled="true"><Gem nameSpec="Spark" level="18"/>
                <Gem nameSpec="Rapid Casting II" level="1"/></Skill>
        </SkillSet></Skills></PathOfBuilding2>"""
    original = service.load_build(xml, slot="selected_planner")
    doc = service.export_build("selected_planner", fmt="ggg_json")
    assert service.get_stats(slot="selected_planner").skill_groups == original.skill_groups
    selected = service.load_build(doc, slot="selected_copy", level=80)
    assert selected.main_skill == original.main_skill == "Spark"
    assert selected.skill_groups == {1: "Spark", 2: "Arc"}
    assert len(json.loads(doc)["skills"][0]["support_skills"]) == 1


def test_planner_does_not_duplicate_granted_sword_attack(live_bridge: Pob2Bridge) -> None:
    service = BuildService(bridge=live_bridge)
    xml = """<PathOfBuilding2>
        <Build level="80" targetVersion="0_1" className="Duelist" ascendClassName="Master at Arms"/>
        <Tree activeSpec="1"><Spec treeVersion="1_0" classId="2" ascendClassId="1"
            classInternalId="3" ascendancyInternalId="Duelist1" nodes="42459,635">
            <Overrides><VariantOverride nodeId="635" effectId="20051"/></Overrides></Spec></Tree>
        <Skills><SkillSet id="1"><Skill enabled="true">
            <Gem nameSpec="Charged Slash" level="18"/></Skill></SkillSet></Skills>
        <Items activeItemSet="1"><Item id="1">
Rarity: RARE
Dusk Vow
Mortuary Sword
Implicits: 0
100% increased Physical Damage
        </Item><ItemSet id="1"><Slot name="Weapon 1" itemId="1"/></ItemSet></Items>
        </PathOfBuilding2>"""
    original = service.load_build(xml, slot="sword")
    assert "Sword Slash" in original.skill_groups.values()
    doc = service.export_build("sword", fmt="ggg_json")
    restored = service.load_build(doc, slot="sword_copy", level=80)
    assert sorted(restored.skill_groups.values()) == sorted(original.skill_groups.values())


def test_name_only_grant_is_checked_after_binding(live_bridge: Pob2Bridge) -> None:
    service = BuildService(bridge=live_bridge)
    xml = """<PathOfBuilding2>
        <Build level="80" targetVersion="0_1" className="Huntress" ascendClassName="Spirit Walker"/>
        <Tree activeSpec="1"><Spec treeVersion="1_0" classId="6" ascendClassId="2"
            classInternalId="8" ascendancyInternalId="Huntress2" nodes="37769,62743"/></Tree>
        <Skills><SkillSet id="1">
            <Skill enabled="true"><Gem nameSpec="Wild Protector" level="18"/></Skill>
            <Skill enabled="true"><Gem nameSpec="Missing Gem" level="18"/></Skill>
        </SkillSet></Skills></PathOfBuilding2>"""
    stats = service.load_build(xml, slot="bear")
    assert stats.main_skill == "Wild Protector"
    assert stats.minion_skill_dps and stats.minion_skill_dps > 0
    assert "unknown_gem:Wild Protector" not in stats.unmodeled_1_0_elements
    assert "unknown_gem:Missing Gem" in stats.unmodeled_1_0_elements


def test_skill_part_audit_uses_gem_stat_set_and_restores_selection(
    live_bridge: Pob2Bridge,
) -> None:
    service = BuildService(bridge=live_bridge)
    xml = """<PathOfBuilding2><Build level="80" targetVersion="0_1" mainSocketGroup="1"/>
        <Skills><SkillSet id="1"><Skill enabled="true"><Gem nameSpec="Ice Nova" level="18">
            <StatSetIndex grantedEffect="IceNovaPlayer" index="2"/>
        </Gem></Skill></SkillSet></Skills></PathOfBuilding2>"""
    stats = service.load_build(xml, slot="nova")
    report = service.audit_build("nova")
    assert report.active_skill_telemetry is not None
    base, infused = report.active_skill_telemetry.parts
    assert infused.label == "Cold-Infused"
    assert infused.combined_dps > base.combined_dps > 0
    assert infused.combined_dps == pytest.approx(
        report.sustainable_pinnacle_stats.combined_dps, abs=0.01
    )
    assert service.get_stats(slot="nova").combined_dps == pytest.approx(stats.combined_dps)
    saved = ET.fromstring(service.export_build("nova", fmt="xml"))
    assert saved.find(".//StatSetIndex[@grantedEffect='IceNovaPlayer']").get("index") == "2"


def test_xml_omitted_quality_matches_explicit_zero(live_bridge: Pob2Bridge) -> None:
    service = BuildService(bridge=live_bridge)
    xml = """<PathOfBuilding2><Build level="80" targetVersion="0_1"/>
        <Skills><SkillSet id="1"><Skill enabled="true">
            <Gem nameSpec="Arc" level="18"/><Gem nameSpec="Rapid Casting II" level="1"/>
        </Skill></SkillSet></Skills></PathOfBuilding2>"""
    implicit = service.load_build(xml, slot="implicit_quality")
    explicit = service.load_build(xml.replace("<Gem ", '<Gem quality="0" '), slot="zero_q")
    assert implicit.player_skill_dps == explicit.player_skill_dps > 0


def test_trap_support_checks_throw_and_trigger_on_same_gem(live_bridge: Pob2Bridge) -> None:
    service = BuildService(bridge=live_bridge)
    xml = """<PathOfBuilding2><Build level="80" targetVersion="0_1"/>
        <Skills><SkillSet id="1"><Skill enabled="true">
            <Gem nameSpec="Cluster Trap" level="18" quality="20"/>
        </Skill></SkillSet></Skills><Items activeItemSet="1"><Item id="1">
Rarity: RARE
Dusk Vow
Refined Trap
Implicits: 0
100% increased Physical Damage
        </Item><ItemSet id="1"><Slot name="Weapon 1" itemId="1"/></ItemSet></Items>
        </PathOfBuilding2>"""
    service.load_build(xml, slot="throw")
    for name, compatible in (
        ("Cooldown Recovery II", True),
        ("Heavy Projectiles II", True),
        ("Rapid Casting II", False),
    ):
        result = live_bridge.call(
            "list_valid_supports", {"slot": "throw", "groupIndex": 1, "checkSupport": name}
        )
        assert result["supportCheck"]["compatible"] is compatible
        assert any(row["name"] == name for row in result["supports"]) is compatible


def test_doedre_cast_time_follows_actual_roll(live_bridge: Pob2Bridge) -> None:
    service = BuildService(bridge=live_bridge)
    xml = """<PathOfBuilding2><Build level="80" targetVersion="0_1"/>
        <Skills><SkillSet id="1"><Skill enabled="true">
            <Gem nameSpec="Arc" level="18" quality="0"/>
        </Skill></SkillSet></Skills><Items activeItemSet="1"><Item id="1">
Rarity: UNIQUE
Doedre's Tenure
Stitched Gloves
Implicits: 0
100% increased Spell Damage
{mod}
        </Item><ItemSet id="1"><Slot name="Gloves" itemId="1"/></ItemSet></Items>
        </PathOfBuilding2>"""
    base = service.load_build(xml.format(mod=""), slot="cast_base")
    old = service.load_build(xml.format(mod="20% reduced Cast Speed"), slot="cast_old")
    mod = "Spells have +0.1 second to Total Cast Time"
    new = service.load_build(xml.format(mod=mod), slot="cast_new")
    assert old.attack_cast_speed == pytest.approx(base.attack_cast_speed * 0.8, abs=0.001)
    assert 1 / new.attack_cast_speed == pytest.approx(1 / base.attack_cast_speed + 0.1, abs=0.001)
    assert mod not in [m.line for m in service.audit_build("cast_new").unparsed_modifiers]


def test_refined_trap_implicit_increases_limit(live_bridge: Pob2Bridge) -> None:
    service = BuildService(bridge=live_bridge)
    xml = """<PathOfBuilding2><Build level="80" targetVersion="0_1"/>
        <Skills><SkillSet id="1"><Skill enabled="true">
            <Gem nameSpec="Cluster Trap" level="18" quality="20"/>
        </Skill></SkillSet></Skills><Items activeItemSet="1"><Item id="1">
Rarity: RARE
Dusk Vow
Refined Trap
Implicits: 1
+1 to Trap Limit
100% increased Physical Damage
        </Item><ItemSet id="1"><Slot name="Weapon 1" itemId="1"/></ItemSet></Items>
        </PathOfBuilding2>"""
    base = service.load_build(
        xml.replace("Implicits: 1\n+1 to Trap Limit", "Implicits: 0"), slot="base"
    )
    actual = service.load_build(xml, slot="trap_limit")
    assert base.active_trap_limit == 7
    assert actual.active_trap_limit == base.active_trap_limit + 1
    assert "+1 to Trap Limit" not in [
        item.line for item in service.audit_build("trap_limit").unparsed_modifiers
    ]


def test_crossbow_bolt_keeps_its_native_level_cost(live_bridge: Pob2Bridge) -> None:
    service = BuildService(bridge=live_bridge)
    xml = """<PathOfBuilding2><Build level="80" targetVersion="0_1"/>
        <Skills><SkillSet id="1"><Skill enabled="true">
            <Gem nameSpec="Permafrost Bolts" level="{level}" quality="0"/>
        </Skill></SkillSet></Skills><Items activeItemSet="1"><Item id="1">
Rarity: NORMAL
Esoteric Crossbow
Implicits: 0
        </Item><ItemSet id="1"><Slot name="Weapon 1" itemId="1"/></ItemSet></Items>
        </PathOfBuilding2>"""
    for level, expected in [(18, 38), (17, 35), (18, 38)]:
        stats = service.load_build(xml.format(level=level), slot="ammo")
        assert stats.mana_cost == expected
        assert stats.mana_per_second_cost > 0
        audit = service.audit_build("ammo").sustainable_pinnacle_stats
        assert audit.mana_cost == expected
