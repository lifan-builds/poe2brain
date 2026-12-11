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

    assert audit.patch_overlay == "1.0"
    from poe2brain.pob.slim import project_pob_audit

    slim_audit = project_pob_audit(audit.model_dump())
    assert slim_audit["patch_overlay"] == "1.0"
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

    # Stays active on TreeData/1_0 while upstream Data/*.lua is still 0.5.5,
    # and auto-disables cleanly once upstream ships native 1.0 .datc64 exports.
    assert is_pob2_1_0_calc_drift_active(loaded_tree_version="1_0") is True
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
