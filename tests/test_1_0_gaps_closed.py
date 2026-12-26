# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Regression tests for 1.0.0.2 / 11 Dec post/683 / Hotfixes 1-6 data & PoB2 868135ae calc gaps."""

from __future__ import annotations

from collections.abc import Generator

import pytest

from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.mechanics import explain_mechanic, verify_mechanics
from poe2brain.knowledge.patch_deltas import clear_patch_1_0_deltas_cache, lookup_1_0_delta
from poe2brain.knowledge.service import KnowledgeService
from poe2brain.models.builds import BuildStats
from poe2brain.pob.audit_synergies import _detect_unmodeled_poe2_mechanics
from poe2brain.pob.bridge import Pob2Bridge
from poe2brain.pob.service import BuildService
from poe2brain.pob.spirit.optimizer import optimize_spirit_reservations
from test_pob_1_0_overlay import (
    _connected_path_to_keystone,
    _minimal_pob_xml,
    _minimal_pob_xml_with_nodes,
)


@pytest.fixture(scope="module")
def bridge_1_0() -> Generator[Pob2Bridge, None, None]:
    with Pob2Bridge(use_daemon=False) as bridge:
        yield bridge


def test_mysticism_uses_energy_shield_only_when_full(bridge_1_0: Pob2Bridge) -> None:
    def stats(full: bool) -> dict:
        xml = _minimal_pob_xml(
            tree_version="1_0",
            skills=[("Arc", []), ("Grim Feast", ["Mysticism II"])],
            custom_mods="+500 to maximum Energy Shield",
            config_inputs={"conditionFullEnergyShield": ("boolean", str(full).lower())},
        )
        bridge_1_0.call("load_build_xml", {"xml": xml})
        return bridge_1_0.call("get_build_summary", {})["stats"]

    normal, full = stats(False), stats(True)
    assert normal["ManaCost"] == full["ESCost"] > 0
    assert normal["ESCost"] == full["ManaCost"] == 0
    assert full["TotalDPS"] == pytest.approx(normal["TotalDPS"] * 1.20, rel=0.002)


def test_knight_presence_requires_exactly_one_enemy(bridge_1_0: Pob2Bridge) -> None:
    def dps(count: int) -> float:
        xml = _minimal_pob_xml(
            tree_version="1_0",
            custom_mods="15% more Damage while a single Rare or Unique enemy is in your Presence",
            config_inputs={"multiplierNearbyRareOrUniqueEnemies": ("number", str(count))},
        )
        bridge_1_0.call("load_build_xml", {"xml": xml})
        return bridge_1_0.call("get_build_summary", {})["stats"]["TotalDPS"]

    base = dps(0)
    assert dps(2) == base > 0
    assert dps(1) == pytest.approx(base * 1.15, rel=0.002)


def test_hand_wraps_scale_before_quality_at_odd_levels(bridge_1_0: Pob2Bridge) -> None:
    def stats(gloves: str = "") -> dict:
        xml = _minimal_pob_xml(
            tree_version="1_0",
            level=17,
            skills=[("Living Bomb", [])],
            items=[(1, "Gloves", gloves)] if gloves else [],
        )
        bridge_1_0.call("load_build_xml", {"xml": xml})
        summary = bridge_1_0.call("get_build_summary", {})
        gem = summary["skills"]["socketGroups"][0]["gems"][0]
        assert gem["gemId"] == "Metadata/Items/Gems/SkillGemLivingBombPlayer"
        assert summary["stats"]["TotalDPS"] > 0
        return summary["stats"]

    base = stats()
    normal = stats(
        "Rarity: NORMAL\nFists of Stone\nQuality: 20\nImplicits: 2\n"
        "Has +3 to Evasion Rating per 2 player levels\n"
        "Has +1 to maximum Energy Shield per 2 player levels"
    )
    assert normal["Evasion"] - base["Evasion"] == 30
    assert normal["EnergyShield"] - base["EnergyShield"] == 10
    runic = stats(
        "Rarity: NORMAL\nRuneforged Fists of Stone\nQuality: 0\nImplicits: 3\n"
        "Has +2 to Evasion Rating per 2 player levels\n"
        "Has +1 to maximum Energy Shield per 2 player levels\n"
        "Has +1 to maximum Runic Ward per 2 player levels"
    )
    assert runic["Evasion"] - base["Evasion"] == 17
    assert runic["EnergyShield"] - base["EnergyShield"] == 8
    assert runic["Ward"] - base["Ward"] == 8


def test_overlapping_time_lost_jewels_apply_once_per_socket(bridge_1_0: Pob2Bridge) -> None:
    # Two very large radii overlap at Glaciation (41972) on the native Witch tree.
    sockets = {1: 32763, 2: 61419}
    nodes = set()
    for target in (*sockets.values(), 41972):
        nodes.update(_connected_path_to_keystone(target, tree_version="1_0"))

    def stats(*ids: int) -> tuple[int, int]:
        items = [
            (
                i,
                f"Jewel {sockets[i]}",
                "Rarity: RARE\nTest Jewel\nTime-Lost Sapphire\nRadius: Small\nImplicits: 0\n"
                "Upgrades Radius to Very Large\n"
                f"Notable Passive Skills in Radius also grant +{i * 10} to Spirit\n"
                f"Notable Passive Skills in Radius also grant +{i * 3} to Strength",
            )
            for i in ids
        ]
        xml = _minimal_pob_xml_with_nodes(tree_version="1_0", nodes=sorted(nodes), items=items)
        bridge_1_0.call("load_build_xml", {"xml": xml})
        result = bridge_1_0.call("get_build_summary", {})["stats"]
        return result["Spirit"], result["Str"]

    spirit, strength = stats()
    assert stats(1) == stats(2) == (spirit + 20, strength + 6)
    assert stats(1, 2) == stats(2, 1) == (spirit + 40, strength + 12)


def test_native_1_0_trap_weapon_bases_load_equip_and_calculate(bridge_1_0: Pob2Bridge) -> None:
    """All 1.0 Trap bases from Data/Bases/traptool.lua equip into Weapon 1 and compute DPS."""
    ping = bridge_1_0.ping()
    assert ping["hasNative10Data"] is True
    assert ping["patchOverlay"] == "off"

    for idx, trap_base in enumerate(
        ("Basket Trap", "Clay Trap", "Clockwork Trap", "Masterwork Trap"),
        start=1,
    ):
        trap_raw = (
            f"Rarity: RARE\nTest {trap_base}\n{trap_base}\n"
            "Sockets: S\nRune: Greater Iron Rune\nImplicits: 1\n"
            "Grants Skill: Shrapnel Trap\n80% increased Physical Damage\n"
        )
        slot_id = f"trap_base_{idx}"
        bridge_1_0.call(
            "load_build_xml",
            {
                "slot": slot_id,
                "xml": _minimal_pob_xml(
                    class_name="Shadow",
                    ascendancy_name="Infiltrator",
                    level=85,
                    tree_version="1_0",
                    skills=[("Shrapnel Trap", [])],
                    items=[(1, "Weapon 1", trap_raw)],
                ),
            },
        )
        summary = bridge_1_0.call("get_build_summary", {"slot": slot_id})
        wep1 = next(it for it in summary["items"] if it["slot"] == "Weapon 1")
        assert wep1["baseName"] == trap_base
        assert wep1["type"] == "Trap"
        assert summary["stats"]["TotalDPS"] > 0


def test_native_1_0_keystones_exposure_ward_varashta_quality_and_uniques(
    bridge_1_0: Pob2Bridge,
) -> None:
    """Verify 7 native-1.0 calculation rules still missing from upstream PoB2 868135ae."""
    # 1. Pain Attunement (55048): 1.20x Low-Life More Damage, zero Full-Life penalty, 0 unparsed
    pa_path = _connected_path_to_keystone(55048, class_name="Witch", tree_version="1_0")
    bridge_1_0.call(
        "load_build_xml",
        {
            "slot": "gap_pa_full",
            "xml": _minimal_pob_xml_with_nodes(
                nodes=pa_path,
                class_name="Witch",
                tree_version="1_0",
                skills=[("Arc", [])],
                config_inputs={"conditionFullLife": ("boolean", "true")},
            ),
        },
    )
    bridge_1_0.call(
        "load_build_xml",
        {
            "slot": "gap_pa_low",
            "xml": _minimal_pob_xml_with_nodes(
                nodes=pa_path,
                class_name="Witch",
                tree_version="1_0",
                skills=[("Arc", [])],
                config_inputs={
                    "conditionLowLife": ("boolean", "true"),
                    "conditionBeenHitRecently": ("boolean", "true"),
                },
            ),
        },
    )
    pa_full = bridge_1_0.call("get_build_summary", {"slot": "gap_pa_full"})["stats"]
    pa_low = bridge_1_0.call("get_build_summary", {"slot": "gap_pa_low"})["stats"]
    no_hit = bridge_1_0.call(
        "set_config", {"slot": "gap_pa_low", "values": {"conditionBeenHitRecently": False}}
    )["stats"]
    assert no_hit["TotalDPS"] == pytest.approx(pa_full["TotalDPS"], rel=0.02)
    assert pa_low["TotalDPS"] == pytest.approx(pa_full["TotalDPS"] * 1.20, rel=0.02)
    assert not bridge_1_0.call("audit_build", {"slot": "gap_pa_low"}).get("unparsedModifiers")

    # 2. Exposure -30% base (Lightning Exposure support applies -50% effect -> -15% = 1.15x)
    bridge_1_0.call(
        "load_build_xml",
        {
            "slot": "gap_exp_off",
            "xml": _minimal_pob_xml(
                tree_version="1_0",
                skills=[("Arc", ["Lightning Exposure"])],
                config_inputs={"enemyLightningResist": ("number", "0")},
            ),
        },
    )
    bridge_1_0.call(
        "load_build_xml",
        {
            "slot": "gap_exp_on",
            "xml": _minimal_pob_xml(
                tree_version="1_0",
                skills=[("Arc", ["Lightning Exposure"])],
                config_inputs={
                    "conditionEnemyLightningExposure": ("boolean", "true"),
                    "enemyLightningResist": ("number", "0"),
                },
            ),
        },
    )
    dps_exp_off = bridge_1_0.call("get_build_summary", {"slot": "gap_exp_off"})["stats"]["TotalDPS"]
    dps_exp_on = bridge_1_0.call("get_build_summary", {"slot": "gap_exp_on"})["stats"]["TotalDPS"]
    assert dps_exp_on / dps_exp_off == pytest.approx(1.15, rel=0.01)

    # 3. Witchhunter Sorcery Ward capped at 5,000 sharedElementalAegis
    xml_sw = (
        "<PathOfBuilding2>\n"
        '  <Build level="90" targetVersion="0_1" className="Mercenary" '
        'ascendClassName="Witchhunter" mainSocketGroup="1"/>\n'
        '  <Tree activeSpec="1">\n'
        '    <Spec treeVersion="1_0" classId="9" ascendClassId="2" classInternalId="9" '
        'ascendancyInternalId="Mercenary2" nodes="7120,61897,38601"/>\n'
        "  </Tree>\n"
        '  <Skills activeSkillSet="1"><SkillSet id="1">'
        '<Skill enabled="true" mainActiveSkill="1" includeInFullDPS="true">'
        '<Gem nameSpec="Arc" level="20" quality="0" enabled="true"/>'
        "</Skill></SkillSet></Skills>\n"
        '  <Items activeItemSet="1">\n'
        '    <Item id="1">\n'
        "Rarity: RARE\nHuge Plate\nFull Plate\nImplicits: 0\n"
        "+20000 to Armour\n+20000 to Evasion Rating\n"
        "    </Item>\n"
        '    <ItemSet id="1"><Slot name="Body Armour" itemId="1"/></ItemSet>\n'
        "  </Items>\n"
        '  <Config activeConfigSet="1"><ConfigSet id="1"/></Config>\n'
        "</PathOfBuilding2>"
    )
    bridge_1_0.call("load_build_xml", {"slot": "gap_sw", "xml": xml_sw})
    sw_stats = bridge_1_0.call("get_build_summary", {"slot": "gap_sw"})["stats"]
    assert sw_stats["sharedElementalAegis"] == pytest.approx(5000.0, abs=1.0)

    # 4. Disciple of Varashta Instruments of Power halves Focus local ES + socketed Iron Rune
    xml_iop = (
        "<PathOfBuilding2>\n"
        '  <Build level="80" targetVersion="0_1" className="Sorceress" '
        'ascendClassName="Disciple of Varashta" mainSocketGroup="1"/>\n'
        '  <Tree activeSpec="1">'
        '<Spec treeVersion="1_0" classId="7" ascendClassId="3" nodes="35880,20701"/>'
        "</Tree>\n"
        '  <Skills activeSkillSet="1"><SkillSet id="1">'
        '<Skill enabled="true" mainActiveSkill="1" includeInFullDPS="true">'
        '<Gem nameSpec="Arc" level="20" quality="0" enabled="true"/></Skill>'
        "</SkillSet></Skills>\n"
        '  <Items activeItemSet="1">\n'
        '    <Item id="1">\n'
        "Rarity: RARE\nTest Focus\nTwig Focus\nSockets: S\n"
        "Rune: Iron Rune\nImplicits: 0\n+40 to maximum Energy Shield\n"
        "    </Item>\n"
        '    <Item id="2">\nRarity: RARE\nTest Staff\nAshen Staff\nImplicits: 0\n    </Item>\n'
        '    <ItemSet id="1"><Slot name="Weapon 1" itemId="2"/>'
        '<Slot name="Weapon 2" itemId="1"/></ItemSet>\n'
        "  </Items>\n"
        '  <Config activeConfigSet="1"><ConfigSet id="1"/></Config>\n'
        "</PathOfBuilding2>"
    )
    bridge_1_0.call("load_build_xml", {"slot": "gap_iop", "xml": xml_iop})
    iop_stats = bridge_1_0.call("get_build_summary", {"slot": "gap_iop"})["stats"]
    assert iop_stats["EnergyShield"] == pytest.approx(30.0, abs=1.5)

    # 5. Embrace the Night (14793), Indomitable Will (16498), Unwavering Stance (14540)
    etn_path = _connected_path_to_keystone(14793, class_name="Shadow", tree_version="1_0")
    bridge_1_0.call(
        "load_build_xml",
        {
            "slot": "gap_etn",
            "xml": _minimal_pob_xml_with_nodes(
                nodes=etn_path,
                class_name="Shadow",
                level=85,
                tree_version="1_0",
                skills=[("Arc", [])],
                custom_mods="+100 to Spirit",
            ),
        },
    )
    etn = bridge_1_0.call("get_build_summary", {"slot": "gap_etn"})["stats"]
    assert etn["Spirit"] == 0
    assert etn["Nightguard"] == etn["UnreservedNightguard"] == 950
    assert not bridge_1_0.call("audit_build", {"slot": "gap_etn"}).get("unparsedModifiers")

    iw_path = _connected_path_to_keystone(16498, class_name="Witch", tree_version="1_0")
    bridge_1_0.call(
        "load_build_xml",
        {
            "slot": "gap_iw_no",
            "xml": _minimal_pob_xml_with_nodes(
                nodes=iw_path[:-1],
                class_name="Witch",
                tree_version="1_0",
                skills=[("Arc", [])],
                custom_mods=(
                    "+1000 to maximum Mana\n"
                    "Gain additional Stun Threshold equal to 100% of maximum Energy Shield"
                ),
            ),
        },
    )
    bridge_1_0.call(
        "load_build_xml",
        {
            "slot": "gap_iw_yes",
            "xml": _minimal_pob_xml_with_nodes(
                nodes=iw_path,
                class_name="Witch",
                tree_version="1_0",
                skills=[("Arc", [])],
                custom_mods=(
                    "+1000 to maximum Mana\n"
                    "Gain additional Stun Threshold equal to 100% of maximum Energy Shield"
                ),
            ),
        },
    )
    stun_no = bridge_1_0.call("get_build_summary", {"slot": "gap_iw_no"})["stats"]["StunThreshold"]
    stun_yes = bridge_1_0.call("get_build_summary", {"slot": "gap_iw_yes"})["stats"][
        "StunThreshold"
    ]
    assert stun_yes >= stun_no + 900.0
    assert not bridge_1_0.call("audit_build", {"slot": "gap_iw_yes"}).get("unparsedModifiers")

    # 6. 50% Quality Cap + Palm of the Dreamer (no 2x deduct) + Original Sin + Radiant Grief
    palm_raw = (
        "Rarity: UNIQUE\nPalm of the Dreamer\nShrine Sceptre\nQuality: 70\n"
        "Spirit: 100\nImplicits: 0\n100% reduced Spirit\n+10 to all Attributes\n"
    )
    orig_sin_raw = (
        "Rarity: UNIQUE\nOriginal Sin\nAmethyst Ring\nImplicits: 0\n"
        "Chaos Resistance of Enemies in your Presence is 0\n"
    )
    radiant_raw = (
        "Rarity: UNIQUE\nRadiant Grief\nLace Hood\nImplicits: 0\n"
        "+30% to Fire Resistance\n100% increased Light Radius\n"
        "Increases and Reductions to Light Radius also apply to Ignite Magnitude\n"
    )
    bridge_1_0.call(
        "load_build_xml",
        {
            "slot": "gap_uniques",
            "xml": _minimal_pob_xml(
                tree_version="1_0",
                skills=[("Hexblast", []), ("Ghost Dance", [])],
                items=[
                    (1, "Weapon 1", palm_raw),
                    (2, "Ring 1", orig_sin_raw),
                    (3, "Helmet", radiant_raw),
                ],
                config_inputs={"enemyChaosResist": ("number", "50")},
                custom_mods="+100 to Spirit",
            ),
        },
    )
    sum_u = bridge_1_0.call("get_build_summary", {"slot": "gap_uniques"})
    assert sum_u["hasNative10Data"] is True
    # Campaign default (+100) + custom_mods (+100) + Palm of the Dreamer (0 local, was +100) = 200
    assert sum_u["stats"]["Spirit"] == pytest.approx(200.0, abs=1.0)
    assert len(sum_u["qualityClampedItems"]) == 1
    assert sum_u["qualityClampedItems"][0]["clampedQuality"] == 50
    assert not bridge_1_0.call("audit_build", {"slot": "gap_uniques"}).get("unparsedModifiers")

    # Spirit optimizer must NOT double-deduct Palm of the Dreamer -100 on live native-1.0 summary
    svc = BuildService(bridge=bridge_1_0)
    sp_rep = optimize_spirit_reservations(svc, slot="gap_uniques")
    assert sp_rep.capacity == 200

    # Radiant Grief Light Radius scales Ignite DPS on Fireball
    bridge_1_0.call(
        "load_build_xml",
        {
            "slot": "gap_rg_0",
            "xml": _minimal_pob_xml(
                tree_version="1_0",
                skills=[("Fireball", [])],
                custom_mods="100% chance to Ignite",
            ),
        },
    )
    bridge_1_0.call(
        "load_build_xml",
        {
            "slot": "gap_rg_1",
            "xml": _minimal_pob_xml(
                tree_version="1_0",
                skills=[("Fireball", [])],
                items=[(1, "Helmet", radiant_raw)],
                custom_mods="100% chance to Ignite",
            ),
        },
    )
    ign_0 = bridge_1_0.call("get_build_summary", {"slot": "gap_rg_0"})["stats"]["IgniteDPS"]
    ign_1 = bridge_1_0.call("get_build_summary", {"slot": "gap_rg_1"})["stats"]["IgniteDPS"]
    assert ign_1 > ign_0 * 1.8


def test_ascendancy_warnings_after_shroud_hotfix4_reversal() -> None:
    warns = _detect_unmodeled_poe2_mechanics(
        BuildStats(
            main_skill="Shroud",
            active_skills=["Shroud", "Summon Squire"],
            ascendancy_notables=[
                "Lessons in War",
                "Target: Maligaro's Workshop",
                "Lethal Venom",
                "Esteemed Mentor",
                "Order of the Keepers",
            ],
        ),
        None,
    )
    codes = {w.code for w in warns}
    for expected in (
        "unmodeled_master_at_arms_weapon_mastery",
        "unmodeled_infiltrator_heist_trap_notables",
        "unmodeled_assassin_necrotic_poison",
        "unmodeled_knight_squire_banners",
        "unmodeled_order_of_the_keepers_ring_mirror",
    ):
        assert expected in codes, f"Missing unmodeled warning: {expected}"

    assert "unmodeled_shroud_hotfix4_nonlethal" not in codes


def test_11_dec_and_hotfixes_1_6_mechanics_deltas_and_fts_search() -> None:
    """Verify FTS mechanic_fact search, finalized Caster %More tiers, and Hotfixes 1-6 deltas."""
    clear_patch_1_0_deltas_cache()
    ks = KnowledgeService()

    # 1. KnowledgeService FTS mechanic search works for body/tag queries
    nightguard_hits = ks.search("Nightguard", category="mechanic", limit=5)
    assert any(r.id == "pain_attunement_and_1_0_keystones_rework" for r in nightguard_hits)
    hotfix_hits = ks.search("Hotfix 4 Shroud", category="mechanic", limit=5)
    assert any(r.id == "hotfixes_1_0_0_launch_week_deltas" for r in hotfix_hits)

    # 2. Mechanics facts updated with 1.0.0.2 .datc64 tiers & 11 Dec / Hotfix 1-6 rules
    with GamedataDB() as db:
        caster = explain_mechanic(db, "caster_weapons_foci_1_0_prefix_and_more").facts[0]
        assert "await upstream" not in caster.poe2_live_rule.lower()
        for tier_str in ("20–57%", "32–99%", "10–21%", "Puppet Master"):
            assert tier_str in caster.poe2_live_rule

        ed = explain_mechanic(db, "essence_drain_and_contagion_decay_1_0").facts[0]
        assert "+0.1 second to Total Cast Time" in ed.poe2_live_rule
        assert "15–25% reduced Cast Speed" not in ed.poe2_live_rule

        hf = explain_mechanic(db, "hotfixes_1_0_0_launch_week_deltas").facts[0]
        for term in ("Hotfix 4", "Hotfix 5", "Compound Fracture", "40–145%", "Stout Crossbow"):
            assert term in hf.poe2_live_rule

        recovery = (
            "Every 4 seconds, Recover 1 Life for every 0.2 "
            "Life Recovery per second from Regeneration"
        )
        assert recovery in hf.poe2_live_rule
        igniferis = db.query_one("SELECT explicits_json FROM uniques WHERE name = 'Igniferis'")
        assert recovery not in igniferis["explicits_json"]
        assert "Recover 4 Life for every 0.5" in igniferis["explicits_json"]
        restriction = "CANNOT kill enemies with Hits and CANNOT inflict Damaging Ailments"
        assert restriction in hf.poe2_live_rule
        assert "Gemling Mage's Lightning Slam skill now deals 75% less Damage" in hf.poe2_live_rule
        assert "post/4505" in hf.source_ref

        ver = verify_mechanics(db)
        assert ver.conflict_count == 0

    # 3. Patch 1.0 deltas resolve 11 Dec & Hotfix 1-6 entries cleanly
    cf = lookup_1_0_delta("Rupture", "support_gem")
    assert cf is not None and cf.name == "Compound Fracture" and cf.renamed_from == "Rupture"
    assert lookup_1_0_delta("Compound Fracture", "support_gem") == cf

    orig_sin = lookup_1_0_delta("Original Sin", "unique")
    assert orig_sin is not None and "Presence is 0" in orig_sin.summary

    sun = lookup_1_0_delta("Sunsplinter", "unique")
    assert sun is not None and "+2/+1/+1" in sun.summary

    stout = lookup_1_0_delta("Stout Crossbow", "base_item")
    assert stout is not None and stout.change_type == "removed"

    ae = lookup_1_0_delta("Armour Explosion", "support_gem")
    assert ae is not None and "40-145%" in ae.summary

    ign = lookup_1_0_delta("Igniferis", "unique")
    assert ign is not None and ign.patch == "1.0.0c"
    assert "4 Life per 0.5 Life Regen/s" in ign.summary

    shroud = lookup_1_0_delta("Shroud", "skill_gem")
    assert shroud is not None and shroud.patch == "1.0.0c"
    assert "Hits can kill and damaging ailments are allowed again" in shroud.summary

    titan = lookup_1_0_delta("Titan", "ascendancy")
    assert titan is not None and "Hulking Form" in titan.summary
