# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for Guide-vs-Character target checklist & Act 1->Endgame GGG .build leveling packs."""

from __future__ import annotations

import json

from poe2brain.pob.bridge import Pob2Bridge
from poe2brain.pob.leveling_pack import build_ggg_milestone_pack
from poe2brain.pob.service import BuildService


def _build_xml(
    *,
    level: int = 85,
    items: list[tuple[int, str, str]],
    config_xml: str = "",
    tree_version: str = "1_0",
    nodes: str = "",
) -> str:
    items_xml = "\n".join(f'<Item id="{iid}">\n{txt}\n</Item>' for iid, _, txt in items)
    slots_xml = "\n".join(f'<Slot name="{sl}" itemId="{iid}"/>' for iid, sl, _ in items)
    return (
        "<PathOfBuilding2>"
        f'<Build level="{level}" targetVersion="0_1" className="Witch" '
        'ascendClassName="Lich" mainSocketGroup="1"/>'
        f'<Tree activeSpec="1"><Spec treeVersion="{tree_version}" classId="1" '
        f'ascendClassId="3" nodes="{nodes}"/></Tree>'
        '<Skills activeSkillSet="1"><SkillSet id="1">'
        '<Skill enabled="true" mainActiveSkill="1" includeInFullDPS="true">'
        '<Gem nameSpec="Arc" level="20" quality="0" enabled="true"/>'
        '<Gem nameSpec="Controlled Destruction" level="20" quality="0" enabled="true"/>'
        '<Gem nameSpec="Elemental Focus" level="20" quality="0" enabled="true"/>'
        '<Gem nameSpec="Lightning Penetration" level="20" quality="0" enabled="true"/>'
        "</Skill>"
        "</SkillSet></Skills>"
        f'<Items activeItemSet="1">{items_xml}<ItemSet id="1">{slots_xml}</ItemSet></Items>'
        f'<Config activeConfigSet="1"><ConfigSet id="1">{config_xml}</ConfigSet></Config>'
        "</PathOfBuilding2>"
    )


def test_build_ggg_milestone_pack_monotonic_unit() -> None:
    base_doc = {
        "name": "Lich Arc",
        "author": "tester",
        "ascendancy": "Lich",
        "passives": [
            {"id": f"node_{i}", "weapon_set": 0} for i in range(95)
        ]
        + [{"id": f"AscendancyWitch3Node{i}", "weapon_set": 0} for i in range(8)],
        "skills": [
            {
                "id": "Metadata/Items/Gems/SkillGemArc",
                "additional_text": "Level 20",
                "support_skills": ["Sup1", "Sup2", "Sup3", "Sup4", "Sup5"],
            }
        ],
        "inventory_slots": [{"inventory_id": "Weapon", "additional_text": "Wand"}],
    }
    pack = build_ggg_milestone_pack(base_doc, class_name="Witch", tree=None)
    assert pack["format"] == "ggg_build_pack"
    assert [m["id"] for m in pack["milestones"]] == [
        "act1",
        "act3",
        "act6",
        "early_maps",
        "endgame",
    ]
    counts = [m["passive_count"] for m in pack["milestones"]]
    assert counts == [16, 42, 68, 88, 95]
    # Act 1 omits ascendancy, caps supports to 2 and gem level to 5
    act1 = pack["milestones"][0]["build"]
    assert act1["ascendancy"] == ""
    assert len(act1["skills"][0]["support_skills"]) == 2
    assert act1["skills"][0]["additional_text"] == "Level 5"
    # Endgame preserves full links, level 20, and inventory
    endgame = pack["milestones"][-1]["build"]
    assert endgame["ascendancy"] == "Lich"
    assert len(endgame["skills"][0]["support_skills"]) == 5
    assert endgame["skills"][0]["additional_text"] == "Level 20"
    assert len(endgame["inventory_slots"]) == 1


def test_live_target_checklist_and_ggg_build_pack() -> None:
    bridge = Pob2Bridge()
    try:
        svc = BuildService(bridge=bridge)

        # Current character (slot_a): weak wand, weak chest, missing resists, no shock config
        cur_wand = (
            "Rarity: RARE\nStarter Wand\nAttuned Wand\nImplicits: 0\n"
            "20% increased Spell Damage"
        )
        cur_chest = (
            "Rarity: RARE\nStarter Robe\nSilk Robe\nImplicits: 0\n"
            "+30 to maximum Life"
        )
        # Target guide (slot_b): +4 wand + spell dmg + crit, high-life/res chest, shock config
        tgt_wand = (
            "Rarity: RARE\nEndgame Wand\nAttuned Wand\nImplicits: 0\n"
            "+4 to Level of all Lightning Spell Skills\n"
            "90% increased Spell Damage\n"
            "40% increased Critical Hit Chance for Spells\n"
            "25% increased Cast Speed"
        )
        tgt_chest = (
            "Rarity: RARE\nEndgame Robe\nSilk Robe\nImplicits: 0\n"
            "+120 to maximum Life\n"
            "+140 to maximum Energy Shield\n"
            "+40% to Fire Resistance\n"
            "+40% to Cold Resistance"
        )

        svc.load_build(
            _build_xml(items=[(1, "Weapon 1", cur_wand), (2, "Body Armour", cur_chest)]),
            slot="cur_char",
        )
        svc.load_build(
            _build_xml(
                items=[(1, "Weapon 1", tgt_wand), (2, "Body Armour", tgt_chest)],
                config_xml='<Input name="conditionEnemyShocked" boolean="true"/>',
            ),
            slot="target_guide",
        )

        checklist = svc.compare_target_checklist("cur_char", "target_guide")
        # 1. Hard warnings surface uncapped resists on cur_char FIRST
        hw_codes = {w["code"] for w in checklist["hard_warnings"]}
        assert "uncapped_fire_res" in hw_codes

        # 2. Per-slot target stat coverage
        cov_by_slot = {r["equipment_slot"]: r for r in checklist["slot_stat_coverage"]}
        assert "Weapon 1" in cov_by_slot
        assert cov_by_slot["Weapon 1"]["matched_count"] < cov_by_slot["Weapon 1"]["target_count"]
        assert "+Gem Level" in cov_by_slot["Weapon 1"]["missing_stats"]
        assert "Fire Resist" in cov_by_slot["Body Armour"]["missing_stats"]

        # 3. Config diff catches target_guide turning on conditionEnemyShocked
        cfg_opts = {c["option"]: c for c in checklist["config_diff"]}
        assert "conditionEnemyShocked" in cfg_opts
        assert cfg_opts["conditionEnemyShocked"]["set_by"] == "target_guide"

        # 4. Ranked single-slot mutation ROI: Endgame Wand (#1) beats Endgame Robe on DPS!
        roi = checklist["mutation_roi"]
        assert len(roi) >= 2
        assert roi[0]["rank"] == 1
        assert roi[0]["equipment_slot"] == "Weapon 1"
        assert roi[0]["dps_delta"] > 0
        assert roi[0]["dps_delta_pct"] > 50.0

        # 5. Live multi-milestone GGG .build pack export on 1_0 tree with real BFS path
        bridge.call(
            "alloc_nodes",
            {"slot": "target_guide", "nodeIds": [59451], "includePath": True},
        )
        pack_raw = svc.export_build(slot="target_guide", fmt="ggg_build_pack", name="Lich Arc")
        pack = json.loads(pack_raw)
        assert pack["format"] == "ggg_build_pack"
        assert pack["class_name"] == "Witch"
        assert len(pack["milestones"]) == 5
        m_counts = [m["passive_count"] for m in pack["milestones"]]
        # Monotonically non-decreasing across Act 1 -> Endgame
        assert m_counts == sorted(m_counts)
        assert m_counts[-1] >= 15
        # Act 1 is strictly smaller than Endgame when build has >16 nodes
        if m_counts[-1] > 16:
            assert m_counts[0] == 16
        # Every milestone produces valid GGG .build keys
        for m in pack["milestones"]:
            bdoc = m["build"]
            expected_keys = {
                "name",
                "author",
                "ascendancy",
                "passives",
                "skills",
                "inventory_slots",
            }
            assert expected_keys.issubset(bdoc.keys())
    finally:
        bridge.close()
