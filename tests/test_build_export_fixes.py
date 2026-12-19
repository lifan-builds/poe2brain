# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Offline tests for .build exporter/importer fixes: VariantOverride, slot cap, WS labels."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from poe2brain.knowledge.tree import load_passive_tree
from poe2brain.pob.bridge import Pob2BridgeError
from poe2brain.pob.build_state import execute_pob_export
from poe2brain.pob.service import BuildService
from poe2brain.pob.slot_state import save_pob_slot_snapshot


def _make_crossbow_items_xml() -> str:
    return """
<Items activeItemSet="1">
  <Item id="1">
Rarity: RARE
Viper Fang
Dyad Crossbow
Implicits: 0
100% increased Physical Damage
  </Item>
  <Item id="2">
Rarity: RARE
Brimstone Bore
Bombard Crossbow
Implicits: 0
100% increased Physical Damage
  </Item>
  <ItemSet id="1" weaponSet="1">
    <Slot name="Weapon 1" itemId="1"/>
    <Slot name="Weapon 1 Swap" itemId="2"/>
  </ItemSet>
</Items>"""


_LEGACY_PATHFINDER = """<PathOfBuilding2>
<Build level="94" targetVersion="0_1" className="Ranger"
       ascendClassName="Pathfinder" mainSocketGroup="1"/>
<Tree activeSpec="1">
  <Spec treeVersion="1_0" classId="3" ascendClassId="3" classInternalId="4"
        ascendancyInternalId="Ranger3" nodes="50459,1583,16,41619,12183,16433,36676">
    <Overrides>
      <VariantOverride nodeId="16433" effectId="57253"/>
    </Overrides>
  </Spec>
</Tree>
<Skills activeSkillSet="1">
  <SkillSet id="1">
    <Skill enabled="true" label="Incendiary Shot">
      <Gem nameSpec="Incendiary Shot" level="20" quality="20"/>
    </Skill>
  </SkillSet>
</Skills>
</PathOfBuilding2>"""


def _path_uses_child() -> bool:
    # Select expectations from the installed 1.0 tree, independently of the importer.
    return 57253 in load_passive_tree(version="1_0").nodes


def _native_pathfinder() -> str:
    # Native 1.0 exports before and after PoB2 #2833.
    nodes = "16,1583,12183,16433,36676,41619,50459"
    override = '<Overrides><VariantOverride nodeId="16433" effectId="57253"/></Overrides>'
    if _path_uses_child():
        nodes += ",57253"
        override = ""
    return f"""<PathOfBuilding2>
<Build level="94" targetVersion="0_1" className="Ranger" ascendClassName="Pathfinder"/>
<Tree activeSpec="1">
  <Spec treeVersion="1_0" classId="2" ascendClassId="2" classInternalId="2"
        ascendancyInternalId="Ranger3" nodes="{nodes}">{override}</Spec>
</Tree>
</PathOfBuilding2>"""


def _assert_warrior(service: BuildService, slot: str) -> None:
    tree = service.inspect_build(slot)["tree"]
    nodes = {n["id"]: n for n in tree["ascendancyNodes"]}
    assert nodes[16433]["stringId"] == "AscendancyRanger3Notable8_Choice_"
    if not _path_uses_child():
        assert nodes[16433]["name"] == "Path of the Warrior"
        assert nodes[16433]["variantEffectId"] == 57253
        assert tree["variantOverrides"] == [
            {
                "nodeId": 16433,
                "effectId": 57253,
                "name": "Path of the Warrior",
                "stringId": "AscendancyRanger3Notable8_Choice_",
            }
        ]
        return
    assert nodes[16433]["name"] == "Path Seeker"
    assert nodes[57253]["name"] == "Path of the Warrior"
    assert nodes[57253]["stringId"] == "AscendancyRanger3Notable8_3"
    assert nodes[57253]["isMultipleChoiceOption"]
    assert "Can Allocate Passive Skills from the Warrior's starting point" in nodes[57253]["stats"]
    assert "Grants 4 Passive Skill Point" in nodes[57253]["stats"]
    assert 12795 not in nodes
    assert tree["variantOverrides"] == []


def _assert_warrior_xml(xml: str) -> None:
    spec = ET.fromstring(xml).find("Tree/Spec")
    allocated = set(spec.attrib["nodes"].split(","))
    assert "16433" in allocated
    assert ("57253" in allocated) == _path_uses_child()
    assert [v.attrib for v in spec.findall("Overrides/VariantOverride")] == (
        [] if _path_uses_child() else [{"nodeId": "16433", "effectId": "57253"}]
    )


@pytest.mark.parametrize("source", ["old", "native"])
def test_variant_override_pathfinder_path_seeker_roundtrip(
    build_service: BuildService, source: str
) -> None:
    service = build_service
    xml = _LEGACY_PATHFINDER if source == "old" else _native_pathfinder()
    service.load_build(xml, slot="pf_var")
    _assert_warrior(service, "pf_var")

    exported = service.export_build("pf_var", fmt="ggg_json")
    doc = json.loads(exported)
    assert service.last_export_diagnostics is not None
    child = _path_uses_child()
    assert service.last_export_diagnostics["variantOverridesExported"] == int(not child)
    ids = [p["id"] for p in doc["passives"]]
    assert ids.count("AscendancyRanger3Notable8_Choice_") == 1
    assert ids.count("AscendancyRanger3Notable8_3") == int(child)
    choice = doc["passives"][ids.index("AscendancyRanger3Notable8_Choice_")]
    assert choice.get("variant_effect_id") == (None if child else 57253)

    # Explicit className="Ranger" must preserve Pathfinder and its selected path.
    service.bridge.call(
        "load_ggg_build",
        {"slot": "pf_var_rt", "json": exported, "className": "Ranger", "level": 94},
    )
    rt_stats = service.get_stats("pf_var_rt")
    assert rt_stats.class_name == "Ranger"
    assert rt_stats.ascendancy_name == "Pathfinder"
    _assert_warrior(service, "pf_var_rt")

    rt_xml = service.export_build("pf_var_rt", fmt="xml")
    _assert_warrior_xml(rt_xml)
    service.load_build(rt_xml, slot="pf_reload")
    _assert_warrior(service, "pf_reload")


@pytest.mark.parametrize("source", ["map", "inline", "list"])
def test_variant_override_top_level_map_import(build_service: BuildService, source: str) -> None:
    """Restore the same selection from old .build overrides in each supported shape."""
    service = build_service
    doc = {
        "name": "Top-level override",
        "ascendancy": "Ranger3",
        "passives": [
            {"id": "ranger596", "weapon_set": 0},
            {"id": "AscendancyRanger3Start", "weapon_set": 0},
            {"id": "AscendancyRanger3Small8", "weapon_set": 0},
            {"id": "AscendancyRanger3Notable8_Choice_", "weapon_set": 0},
        ],
        "variant_overrides": {"16433": 57253},
        "skills": [{"id": "Incendiary Shot", "additional_text": "Level 20"}],
    }
    if source == "inline":
        del doc["variant_overrides"]
        doc["passives"][-1]["variant_effect_id"] = 57253
    elif source == "list":
        del doc["variant_overrides"]
        doc["variantOverrides"] = [{"nodeId": 16433, "effectId": 57253}]
    service.load_build(json.dumps(doc), slot="pf_top_vo", level=90)
    _assert_warrior(service, "pf_top_vo")
    rt_xml = service.export_build("pf_top_vo", fmt="xml")
    _assert_warrior_xml(rt_xml)
    service.load_build(rt_xml, slot="pf_top_reload")
    _assert_warrior(service, "pf_top_reload")


def test_path_seeker_only_selects_a_linked_option(build_service: BuildService) -> None:
    xml = _LEGACY_PATHFINDER.replace("57253", "12795")
    build_service.load_build(xml, slot="sorceress_path")
    nodes = build_service.inspect_build("sorceress_path")["tree"]["ascendancyNodes"]
    if not _path_uses_child():
        path = next(n for n in nodes if n["id"] == 16433)
        assert path["variantEffectId"] == 12795
        assert path["name"] == "Path of the Sorceress"
        build_service.load_build(xml.replace("12795", "19007"), slot="bad_choice")
        assert not build_service.inspect_build("bad_choice")["tree"]["variantOverrides"]
        return
    assert {n["id"]: n["name"] for n in nodes if n.get("isMultipleChoiceOption")} == {
        12795: "Path of the Sorceress"
    }
    # A real Warband effect and a connected non-option are both invalid here.
    for effect in (19007, 36676):
        with pytest.raises(Pob2BridgeError, match=f"Invalid choice {effect} for Path Seeker"):
            build_service.load_build(xml.replace("12795", str(effect)), slot="bad_choice")
    with pytest.raises(Pob2BridgeError, match="Conflicting choices"):
        build_service.load_build(xml.replace('36676"', '36676,57253"'), slot="mixed")


def test_default_weapon_attack_dedup_and_supported_preservation(
    build_service: BuildService,
) -> None:
    """Strip empty default weapon attacks on .build export while preserving supported ones."""
    service = build_service
    xml = f"""<PathOfBuilding2>
<Build level="94" targetVersion="0_1" className="Ranger"
       ascendClassName="Pathfinder" mainSocketGroup="1"/>
<Skills activeSkillSet="1">
  <SkillSet id="1">
    <Skill enabled="true" set1="true" set2="false" label="Incendiary Shot">
      <Gem nameSpec="Incendiary Shot" level="20" quality="20"/>
    </Skill>
    <Skill enabled="true" set1="false" set2="true" label="Oil Grenade">
      <Gem nameSpec="Oil Grenade" level="20" quality="20"/>
    </Skill>
  </SkillSet>
</Skills>
{_make_crossbow_items_xml()}
</PathOfBuilding2>"""

    service.load_build(xml, slot="pf_xbow")
    ggg = service.export_build("pf_xbow", fmt="ggg_json")
    doc = json.loads(ggg)
    skill_ids = [s["id"] for s in doc["skills"]]
    assert not any("SkillGemPlayerDefault" in sid for sid in skill_ids)
    assert len(doc["skills"]) == 2
    assert service.last_export_diagnostics is not None
    assert len(service.last_export_diagnostics["strippedDefaultWeaponAttacks"]) == 2

    # Round-trip restores weapon attacks cleanly from equipped Crossbows
    service.load_build(ggg, slot="pf_xbow_rt", level=94)
    rt_skills = service.get_stats("pf_xbow_rt").skill_groups
    assert "Crossbow Shot" in rt_skills.values()

    # Now verify a SUPPORTED default weapon attack IS preserved in .build skills[]
    xml_supported_default = """<PathOfBuilding2>
<Build level="80" targetVersion="0_1" className="Ranger"
       ascendClassName="Deadeye" mainSocketGroup="2"/>
<Skills activeSkillSet="1">
  <SkillSet id="1">
    <Skill enabled="true" label="Supported Bow Shot">
      <Gem nameSpec="Bow Shot" gemId="Metadata/Items/Gem/SkillGemPlayerDefaultBow" level="20"/>
      <Gem nameSpec="Rapid Attacks I" level="1"/>
    </Skill>
    <Skill enabled="true" label="Lightning Arrow">
      <Gem nameSpec="Lightning Arrow" level="20"/>
    </Skill>
  </SkillSet>
</Skills>
</PathOfBuilding2>"""
    service.load_build(xml_supported_default, slot="bow_sup")
    doc_sup = json.loads(service.export_build("bow_sup", fmt="ggg_json"))
    sup_ids = [s["id"] for s in doc_sup["skills"]]
    assert any("SkillGemPlayerDefaultBow" in sid for sid in sup_ids)


def test_skill_slot_cap_guard_standard_gemling_and_unset_rings(
    build_service: BuildService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Enforce 9-slot budget warning, +3 Gemling Integrated Efficiency, +1 per Unset Ring."""
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    service = build_service

    eleven_skills = [
        "Incendiary Shot",
        "Oil Grenade",
        "Tornado",
        "Rapid Shot",
        "Withering Presence",
        "Scrap Collector",
        "Berserk",
        "Elemental Weakness",
        "Wind Dancer",
        "Alchemist's Boon",
        "Emergency Reload",
    ]

    def _build_xml(
        *,
        skills: list[str],
        class_name: str = "Ranger",
        asc_name: str = "Pathfinder",
        nodes: str = "50459,1583",
        unset_rings: int = 0,
    ) -> str:
        sk_xml = "\n".join(
            f'<Skill enabled="true" label="{s}"><Gem nameSpec="{s}" level="20"/></Skill>'
            for s in skills
        )
        items_block = ""
        if unset_rings > 0:
            item_tags = []
            slot_tags = []
            for idx in range(1, unset_rings + 1):
                item_tags.append(
                    f'<Item id="{idx}">\nRarity: RARE\nTest Band {idx}\nUnset Ring\n'
                    "Implicits: 1\nGrants 1 additional Skill Slot\n+40 to maximum Life\n</Item>"
                )
                slot_tags.append(f'<Slot name="Ring {idx}" itemId="{idx}"/>')
            items_block = (
                f'<Items activeItemSet="1">{"".join(item_tags)}'
                f'<ItemSet id="1">{"".join(slot_tags)}</ItemSet></Items>'
            )
        return (
            f'<PathOfBuilding2><Build level="90" targetVersion="0_1" '
            f'className="{class_name}" ascendClassName="{asc_name}" mainSocketGroup="1"/>'
            f'<Tree activeSpec="1"><Spec treeVersion="1_0" nodes="{nodes}"/></Tree>'
            f'<Skills activeSkillSet="1"><SkillSet id="1">{sk_xml}</SkillSet></Skills>'
            f"{items_block}</PathOfBuilding2>"
        )

    # 1) 9 socketed skills on standard Pathfinder -> OK (0 overflow, 0 warnings)
    service.load_build(_build_xml(skills=eleven_skills[:9]), slot="cap_9")
    service.export_build("cap_9", fmt="ggg_json")
    assert service.last_export_warnings == []
    assert service.last_export_diagnostics is not None
    assert service.last_export_diagnostics["skillSlotsUsed"] == 9
    assert service.last_export_diagnostics["skillSlotBudget"] == 9
    assert service.last_export_diagnostics["skillSlotOverflow"] == 0

    # 2) 11 socketed skills on standard Pathfinder -> OVERFLOW (+2 over 9 cap)
    service.load_build(_build_xml(skills=eleven_skills), slot="cap_11")
    save_pob_slot_snapshot(service, "cap_11")
    res_11 = execute_pob_export(service, "cap_11", "ggg_json")
    assert res_11.get("warnings"), "Expected skill-slot overflow warning"
    assert "11" in res_11["warnings"][0] and "9" in res_11["warnings"][0]
    assert res_11["diagnostics"]["skillSlotsUsed"] == 11
    assert res_11["diagnostics"]["skillSlotBudget"] == 9
    assert res_11["diagnostics"]["skillSlotOverflow"] == 2

    # 3) 11 socketed skills with 2 Unset Rings equipped -> budget 11 -> OK!
    service.load_build(_build_xml(skills=eleven_skills, unset_rings=2), slot="cap_unset2")
    service.export_build("cap_unset2", fmt="ggg_json")
    assert service.last_export_warnings == []
    assert service.last_export_diagnostics is not None
    assert service.last_export_diagnostics["skillSlotBudget"] == 11
    assert service.last_export_diagnostics["budgetBreakdown"]["equippedItems"] == 2

    # 4) Gemling Legionnaire with Integrated Efficiency (57819) -> budget 12 -> 11 skills OK!
    service.load_build(
        _build_xml(
            skills=eleven_skills,
            class_name="Mercenary",
            asc_name="Gemling Legionnaire",
            nodes="50986,55536,3084,30996,18146,57819",
        ),
        slot="cap_gemling",
    )
    service.export_build("cap_gemling", fmt="ggg_json")
    assert service.last_export_warnings == []
    assert service.last_export_diagnostics is not None
    assert service.last_export_diagnostics["skillSlotBudget"] == 12
    assert service.last_export_diagnostics["budgetBreakdown"]["ascendancyPassives"] == 3


def test_weapon_set_labels_in_additional_text_and_roundtrip(build_service: BuildService) -> None:
    """Dual weapon sets emit | Weapon Set I / II / Both labels and round-trip cleanly."""
    service = build_service
    xml = f"""<PathOfBuilding2>
<Build level="94" targetVersion="0_1" className="Ranger"
       ascendClassName="Pathfinder" mainSocketGroup="1"/>
<Skills activeSkillSet="1">
  <SkillSet id="1">
    <Skill enabled="true" set1="true" set2="false" label="Incendiary Shot">
      <Gem nameSpec="Incendiary Shot" level="20" quality="20"/>
      <Gem nameSpec="Swift Affliction II" level="1"/>
    </Skill>
    <Skill enabled="true" set1="false" set2="true" label="Oil Grenade">
      <Gem nameSpec="Oil Grenade" level="20" quality="20"/>
      <Gem nameSpec="Elemental Focus" level="1"/>
    </Skill>
    <Skill enabled="true" set1="true" set2="true" label="Tornado">
      <Gem nameSpec="Tornado" level="19" quality="15"/>
    </Skill>
  </SkillSet>
</Skills>
{_make_crossbow_items_xml()}
</PathOfBuilding2>"""

    service.load_build(xml, slot="ws_labels")
    ggg = service.export_build("ws_labels", fmt="ggg_json")
    doc = json.loads(ggg)
    by_id = {s["id"]: s for s in doc["skills"]}
    assert (
        by_id["Metadata/Items/Gem/SkillGemIncendiaryShot"]["additional_text"]
        == "Level 20, 20% Quality | Weapon Set I"
    )
    assert (
        by_id["Metadata/Items/Gem/SkillGemOilGrenade"]["additional_text"]
        == "Level 20, 20% Quality | Weapon Set II"
    )
    assert (
        by_id["Metadata/Items/Gems/SkillGemTornado"]["additional_text"]
        == "Level 19, 15% Quality | Both"
    )

    # Full .build -> PoB2 XML round-trip preserves level, quality, set1/set2, zero unresolvedSkills
    res = service.bridge.call("load_ggg_build", {"slot": "ws_labels_rt", "json": ggg, "level": 94})
    assert not res.get("unresolvedSkills")
    rt_xml = service.export_build("ws_labels_rt", fmt="xml")
    root = ET.fromstring(rt_xml)
    by_label = {sk.get("label"): sk for sk in root.findall(".//SkillSet/Skill") if sk.get("label")}

    inc = by_label["Incendiary Shot"]
    assert (inc.get("set1"), inc.get("set2")) == ("true", "false")
    inc_gem = inc.find("Gem")
    assert inc_gem is not None and (inc_gem.get("level"), inc_gem.get("quality")) == ("20", "20")

    oil = by_label["Oil Grenade"]
    assert (oil.get("set1"), oil.get("set2")) == ("false", "true")
    oil_gem = oil.find("Gem")
    assert oil_gem is not None and (oil_gem.get("level"), oil_gem.get("quality")) == ("20", "20")

    tor = by_label["Tornado"]
    assert (tor.get("set1"), tor.get("set2")) == ("true", "true")
    tor_gem = tor.find("Gem")
    assert tor_gem is not None and (tor_gem.get("level"), tor_gem.get("quality")) == ("19", "15")


def test_stale_weapon_set_author_note_replaced_by_group_flags(
    build_service: BuildService,
) -> None:
    """Stale 'Weapon Set I' author notes on Set-2-only skills must not override Set II flags."""
    service = build_service
    xml = f"""<PathOfBuilding2>
<Build level="94" targetVersion="0_1" className="Ranger"
       ascendClassName="Pathfinder" mainSocketGroup="1"/>
<Skills activeSkillSet="1">
  <SkillSet id="1">
    <Skill enabled="true" set1="false" set2="true" label="Oil Grenade">
      <Gem nameSpec="Oil Grenade" level="20" quality="20" note="Weapon Set I"/>
    </Skill>
    <Skill enabled="true" set1="false" set2="true" label="Incendiary Shot">
      <Gem nameSpec="Incendiary Shot" level="20" quality="20" note="Bossing | Weapon Set I"/>
    </Skill>
    <Skill enabled="true" set1="true" set2="false" label="Tornado">
      <Gem nameSpec="Tornado" level="19" quality="0" note="Swap weapon set on boss"/>
    </Skill>
  </SkillSet>
</Skills>
{_make_crossbow_items_xml()}
</PathOfBuilding2>"""

    service.load_build(xml, slot="stale_ws")
    ggg = service.export_build("stale_ws", fmt="ggg_json")
    doc = json.loads(ggg)
    by_id = {s["id"]: s for s in doc["skills"]}
    assert by_id["Metadata/Items/Gem/SkillGemOilGrenade"]["additional_text"] == "Weapon Set II"
    assert (
        by_id["Metadata/Items/Gem/SkillGemIncendiaryShot"]["additional_text"]
        == "Bossing | Weapon Set II"
    )
    assert (
        by_id["Metadata/Items/Gems/SkillGemTornado"]["additional_text"]
        == "Swap weapon set on boss | Weapon Set I"
    )

    # Round-trip must restore the authoritative Set II / Set I bindings, not stale Set I!
    service.bridge.call("load_ggg_build", {"slot": "stale_ws_rt", "json": ggg, "level": 94})
    rt_root = ET.fromstring(service.export_build("stale_ws_rt", fmt="xml"))
    by_label = {
        sk.get("label"): sk for sk in rt_root.findall(".//SkillSet/Skill") if sk.get("label")
    }
    assert (by_label["Oil Grenade"].get("set1"), by_label["Oil Grenade"].get("set2")) == (
        "false",
        "true",
    )
    assert (
        by_label["Incendiary Shot"].get("set1"),
        by_label["Incendiary Shot"].get("set2"),
    ) == ("false", "true")
    assert (by_label["Tornado"].get("set1"), by_label["Tornado"].get("set2")) == (
        "true",
        "false",
    )


def test_selected_third_weapon_set_preserves_set3_exclusion(
    build_service: BuildService,
) -> None:
    """When itemSet.weaponSet == 3 without WS3 items/nodes, set3=false exports as Set I / II."""
    service = build_service
    xml = """<PathOfBuilding2>
<Build level="85" targetVersion="0_1" className="Duelist"
       ascendClassName="Master at Arms" mainSocketGroup="1"/>
<Tree activeSpec="1">
  <Spec treeVersion="1_0" classId="3" ascendClassId="1" nodes="34463,50042"/>
</Tree>
<Skills activeSkillSet="1">
  <SkillSet id="1">
    <Skill enabled="true" set1="true" set2="true" set3="false" label="Spark">
      <Gem nameSpec="Spark" level="20" quality="0"/>
    </Skill>
  </SkillSet>
</Skills>
<Items activeItemSet="1">
  <ItemSet id="1" weaponSet="3"/>
</Items>
</PathOfBuilding2>"""

    service.load_build(xml, slot="ws3_sel")
    ggg = service.export_build("ws3_sel", fmt="ggg_json")
    doc = json.loads(ggg)
    assert doc["skills"][0]["additional_text"] == "Level 20 | Weapon Set I / II"

    service.bridge.call("load_ggg_build", {"slot": "ws3_sel_rt", "json": ggg, "level": 85})
    rt_root = ET.fromstring(service.export_build("ws3_sel_rt", fmt="xml"))
    spark = next(sk for sk in rt_root.findall(".//SkillSet/Skill") if sk.get("label") == "Spark")
    assert (spark.get("set1"), spark.get("set2"), spark.get("set3")) == (
        "true",
        "true",
        "false",
    )
