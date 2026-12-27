# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Reduced 1.0 Conquerors exports. No accounts, item IDs, share codes or live builds."""

from __future__ import annotations

from xml.etree import ElementTree as ET

import pytest

from poe2brain.ninja.xml_inspector import inspect_pob2_xml_or_code
from poe2brain.pob import BuildService


@pytest.mark.parametrize(
    "asc,level,groups,selected,expected",
    [
        (
            "Infiltrator",
            91,
            [
                ["Ghost Dance", "Cooldown Recovery II"],
                ["Despair", "Efficiency II"],
                ["Wind Dancer", "Knockback"],
            ],
            2,
            None,
        ),
        (
            "Pathfinder",
            93,
            [
                ["Bow Shot", "Rapid Attacks I"],
                ["Poisonburst Arrow", "Pierce III"],
                ["War Banner", "Magnified Area II"],
            ],
            2,
            "Poisonburst Arrow",
        ),
        ("Stormweaver", 94, [["Spark", "Unleash"], ["Comet", "Zarokh's Refrain"]], 2, "Comet"),
        (
            "Infernalist",
            93,
            [["Summon Infernal Hound", "Hulking Minions"], ["Unearth", "Efficiency II"]],
            1,
            "Summon Infernal Hound",
        ),
        (
            "Titan",
            95,
            [["Mace Strike", "Rapid Attacks I"], ["Sunder", "Heft"], ["Berserk"]],
            2,
            "Sunder",
        ),
        (
            "Tactician",
            92,
            [["Crossbow Shot", "Brutality II"], ["Permafrost Bolts", "Elemental Armament II"]],
            1,
            "Crossbow Shot",
        ),
        (
            "Invoker",
            92,
            [["Ice Strike", "Rage III"], ["Tempest Bell", "Close Combat II"]],
            1,
            "Ice Strike",
        ),
        (
            "Amazon",
            91,
            [["Lightning Spear", "Innervate"], ["Primal Strikes", "Rapid Attacks II"]],
            2,
            "Primal Strikes",
        ),
        (
            "Abyssal Lich",
            82,
            [["Essence Drain", "Chain III"], ["Contagion", "Unleash"]],
            1,
            "Essence Drain",
        ),
        (
            "Master at Arms",
            91,
            [["Raise Shield"], ["Cast on Block"], ["War Banner", "Prolonged Duration II"]],
            3,
            None,
        ),
        (
            "Deadeye",
            94,
            [["Ice Shot", "Elemental Armament II"], ["Snipe", "Concentrated Area"]],
            1,
            "Ice Shot",
        ),
        ("Assassin", 93, [], 1, None),
        (
            "Warbringer",
            95,
            [["Shield Wall", "Rapid Attacks II"], ["Sunder", "Rapid Attacks I"]],
            1,
            "Shield Wall",
        ),
        (
            "Blood Mage",
            91,
            [["Bonestorm", "Rapid Casting II"], ["Exsanguinate", "Zenith II"]],
            1,
            "Bonestorm",
        ),
        (
            "Gemling Legionnaire",
            94,
            [["Oil Grenade", "Encroaching Ground"], ["Flameblast", "Concentrated Area"]],
            2,
            "Flameblast",
        ),
        (
            "Lich",
            90,
            [["Ember Fusillade", "Compressed Duration II"], ["Contagion", "Magnified Area II"]],
            1,
            "Ember Fusillade",
        ),
    ],
)
def test_ladder_skill_groups(asc, level, groups, selected, expected):
    root = ET.Element("PathOfBuilding2")
    build = ET.SubElement(
        root, "Build", ascendClassName=asc, level=str(level), mainSocketGroup=str(selected)
    )
    skills = ET.SubElement(root, "Skills")
    for names in groups:
        group = ET.SubElement(skills, "Skill")
        for name in names:
            ET.SubElement(group, "Gem", nameSpec=name)
    if asc == "Infernalist":
        ET.SubElement(build, "PlayerStat", stat="CombinedDPS", value="0")
        ET.SubElement(build, "MinionStat", stat="CombinedDPS", value="45067.16")
    result = inspect_pob2_xml_or_code(ET.tostring(root, encoding="unicode"))
    assert result.main_skill == expected
    assert result.support_gems == list(dict.fromkeys(g[1] for g in groups if len(g) > 1))
    if asc == "Infernalist":
        assert result.effective_dps == 45067.16 and result.combined_dps == 0


def test_timeless_jewel_and_distinct_crossbow_links(build_service: BuildService) -> None:
    nodes = (
        "11178,11916,14926,21755,21762,27082,28175,28370,2847,32349,34061,3446,39448,45"
        "990,48635,50609,50986,51561,52125,52442,54099,54258,54282,56608,56910,57880,59"
        "915,62498,6269,63526,64471,8493,97"
    )
    xml = f"""<PathOfBuilding2>
    <Build targetVersion="0_1" viewMode="TREE" level="92"
        characterLevelAutoMode="false" mainSocketGroup="1"/>
    <Tree activeSpec="1"><Spec treeVersion="1_0" classId="9" ascendClassId="1"
    nodes="{nodes}">
    <Sockets><Socket nodeId="54258" itemId="1"/></Sockets></Spec></Tree>
    <Items activeItemSet="1"><Item id="1">
Rarity: UNIQUE
Undying Hate
Timeless Jewel
Radius: Very Large
Implicits: 0
Glorifying the defilement of 30898 souls in tribute to Amanamu
Passives in radius are Conquered by the Abyssals
Historic
{{desecrated}}Conquered Attribute Passive Skills also grant +6 to Strength
    </Item><Item id="2">
Rarity: NORMAL
Esoteric Crossbow
Implicits: 0
    </Item><ItemSet id="1"><Slot name="Weapon 1" itemId="2"/></ItemSet></Items>
    <Skills><SkillSet id="1">
    <Skill enabled="true" source="Default Attack" slot="Weapon 1" set1="true" set2="false">
      <Gem nameSpec="Crossbow Shot" level="20" skillId="MeleeCrossbowPlayer"/>
      <Gem nameSpec="Deliberation" level="1"/>
    </Skill>
    <Skill enabled="true" set1="true" set2="false">
      <Gem nameSpec="Crossbow Shot" level="20" skillId="MeleeCrossbowPlayer"/>
      <Gem nameSpec="Multishot II" level="1"/>
    </Skill></SkillSet></Skills></PathOfBuilding2>"""
    slot = "conquerors_crossbow"
    stats = build_service.load_build(xml, slot=slot)
    assert stats.main_skill == "Crossbow Shot" and stats.effective_dps > 0
    assert "Sacrifice of Flesh" in stats.keystones
    for reload in (False, True):
        if reload:
            saved = build_service.bridge.call("export_build_xml", {"slot": slot})["xml"]
            build_service.load_build(saved, slot=slot)
        summary = build_service.bridge.call("get_build_summary", {"slot": slot})
        assert [
            [g["name"] for g in group["gems"]] for group in summary["skills"]["socketGroups"][:2]
        ] == [["Crossbow Shot", "Deliberation"], ["Crossbow Shot", "Multishot II"]]
    assert build_service.audit_build(slot).raw_stats.effective_dps == pytest.approx(
        stats.effective_dps
    )


def test_blood_price_uses_actual_attack_life_cost(build_service: BuildService) -> None:
    xml = """<PathOfBuilding2><Build targetVersion="0_1" level="92" characterLevelAutoMode="false"/>
    <Skills><SkillSet id="1"><Skill enabled="true">
    <Gem nameSpec="{skill}" level="20" quality="0"/></Skill></SkillSet></Skills>
    <Items activeItemSet="1"><Item id="1">
Rarity: UNIQUE
Blood Price
Fierce Greathelm
Implicits: 0
Blood Magic
{mod}
    </Item><Item id="2">
Rarity: NORMAL
Giant Maul
Implicits: 0
    </Item><ItemSet id="1"><Slot name="Helmet" itemId="1"/><Slot name="Weapon 1" itemId="2"/>
    </ItemSet></Items></PathOfBuilding2>"""
    slot = "blood_price"

    def dps(skill: str, mod: str = "") -> float:
        return build_service.load_build(xml.format(skill=skill, mod=mod), slot=slot).total_dps

    base = dps("Sunder")
    cost = build_service.bridge.call("get_build_summary", {"slot": slot})["stats"]["LifeCost"]
    assert cost > 0
    for roll in (15, 20):
        mod = f"Attacks gain added Physical damage equal to {roll}% of their Life Cost"
        flat = int(cost * roll / 100)
        expected = dps("Sunder", f"Adds {flat} to {flat} Physical Damage to Attacks")
        assert expected > base
        assert dps("Sunder", mod) == pytest.approx(expected)
    assert dps("Arc", mod) == pytest.approx(dps("Arc"))


def test_reworked_unique_rolls_match_search_and_inspection() -> None:
    from poe2brain.knowledge.service import KnowledgeService

    service = KnowledgeService()
    price = service.inspect_unique("Blood Price")
    assert any("(15-20)% of their Life Cost" in line for line in price.explicits)
    assert "15-20%" in price.patch_1_0_delta.summary
    assert "Grants Skill: Siren's Scales" in service.inspect_unique("Nightscale").implicits
    assert any("Total Cast Time" in m for m in service.inspect_unique("Doedre's Tenure").explicits)


def test_grasping_wounds_spends_runic_ward_on_lethal_hits(build_service: BuildService) -> None:
    xml = """<PathOfBuilding2>
    <Build targetVersion="0_1" level="91" characterLevelAutoMode="false"/>
    <Tree activeSpec="1"><Spec treeVersion="1_0" classId="1" ascendClassId="2"
        nodes="3165,8415,59822,56162,17386,48343,9654,34570,49308,49123,14354,46213,55625"/></Tree>
    <Items activeItemSet="1"><Item id="1">
Rarity: NORMAL
Runeforged Bound Sandals
Quality: 0
Implicits: 0
    </Item><ItemSet id="1"><Slot name="Boots" itemId="1"/></ItemSet></Items>
    <Poe2Brain preserveQuestRewards="true"/></PathOfBuilding2>"""
    stats = build_service.load_build(xml, slot="blood_mage_ward")
    assert stats.life == 1233 and stats.energy_shield == 64
    # The old calculation effectively allowed 42 Ward to tank 8 full hits.
    assert stats.total_ehp == pytest.approx(1272.57, abs=0.01)
