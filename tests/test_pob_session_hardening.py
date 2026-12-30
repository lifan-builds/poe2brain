# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Replay the PoB2 1.0 session failures with synthetic builds and the bundled game data."""

from __future__ import annotations

from typing import Any

import pytest

from poe2brain.knowledge.tree import load_passive_tree_from_sqlite
from poe2brain.pob.audit_session import session_findings
from poe2brain.pob.eval_xml import evaluate_build_xml
from poe2brain.pob.service import BuildService

_GRENADE_NODES = [23373, 23428, 47623]
_THORNS = {
    "slot": "Body Armour",
    "title": "Belly of the Beast",
    "activeModLines": ["(25-30) to (35-40) Physical Thorns damage"],
}
_GAIN = "Gain 8% of Damage as Extra Fire Damage"


def _skill(name: str, **kwargs: Any) -> dict[str, Any]:
    return {"gems": [{"name": name, "level": 20}], **kwargs}


def _findings(*groups: dict, level: int = 90, **snapshot: Any):
    return session_findings({"skills": {"socketGroups": groups}, **snapshot}, level=level)


def _warnings(*groups: dict, **snapshot: Any):
    return {w.code: w for w in _findings(*groups, **snapshot).warnings}


@pytest.fixture(scope="module")
def replay_xml() -> str:
    # Build connected paths so the engine actually allocates each target on import.
    tree = load_passive_tree_from_sqlite()
    ids = set()
    for target in (64326, 38895, 2843, 11366, *_GRENADE_NODES):
        path = tree.shortest_path_between_nodes(50986, target)
        assert path
        ids.update(path)
    nodes = ",".join(map(str, sorted(ids)))
    return f"""<PathOfBuilding2>
<Build targetVersion="0_1" viewMode="TREE" level="90" className="Mercenary"
 characterLevelAutoMode="false" mainSocketGroup="1"/>
<Tree activeSpec="1"><Spec treeVersion="1_0" classId="2" ascendClassId="0" nodes="{nodes}">
<WeaponSet2 nodes="23373,23428,47623"/></Spec></Tree>
<Skills activeSkillSet="1"><SkillSet id="1">
<Skill enabled="true" set1="true" set2="false" includeInFullDPS="true">
<Gem nameSpec="Incendiary Shot" level="20" quality="0" enabled="true"/></Skill>
<Skill enabled="true" set1="true" set2="false">
<Gem nameSpec="Oil Grenade" level="20" quality="0" enabled="true"/></Skill>
<Skill enabled="true"><Gem nameSpec="Elemental Weakness" level="8" quality="0" enabled="true"/>
</Skill></SkillSet></Skills>
<Items activeItemSet="1">
<Item id="1">Rarity: NORMAL
Makeshift Crossbow</Item>
<Item id="2">Rarity: NORMAL
Elite Greathelm</Item>
<Item id="3">Rarity: UNIQUE
Belly of the Beast
Explorer Armour
Implicits: 0
25 to 35 Physical Thorns damage</Item>
<Item id="4">Rarity: NORMAL
Ultimate Life Flask</Item>
<ItemSet id="1"><Slot name="Weapon 1" itemId="1"/><Slot name="Helmet" itemId="2"/>
<Slot name="Body Armour" itemId="3"/><Slot name="Flask 1" itemId="4" active="false"/></ItemSet>
</Items>
<Config activeConfigSet="1"><ConfigSet id="1">
<Input name="conditionUsedFlaskRecently" boolean="true"/>
<CustomModifierBlock enabled="true">Used a Life Flask in the past 8 seconds
20% increased Damage during Flask effect</CustomModifierBlock>
<CustomModifierBlock enabled="false">Used a Mana Flask Recently</CustomModifierBlock>
</ConfigSet><ConfigSet id="2"><Input name="conditionOtherFlask" boolean="true"/></ConfigSet>
</Config></PathOfBuilding2>"""


def test_real_session_audit_and_zero_ablation(shared_pob_service: BuildService, replay_xml: str):
    svc = shared_pob_service
    with svc.ephemeral_slot("session") as slot:
        stats = svc.load_build(replay_xml, slot=slot)
        assert stats.effective_dps > 0
        report = svc.audit_build(slot=slot)
        ablation = svc.ablate_build(slot=slot, kind="node", top_k=20, max_candidates_per_kind=20)
    warnings = {w.code: w for w in report.unmodeled_mechanics}
    assert report.sheet_dps_unreliable
    assert warnings["invalid_flask_config"].skill_or_item == "conditionUsedFlaskRecently"
    assert warnings["unparsed_flask_condition"].skill_or_item == (
        "Used a Life Flask in the past 8 seconds"
    )
    flask = warnings["inactive_flask_condition"]
    assert flask.severity == "high" and "Crystal Elixir" in flask.skill_or_item
    assert (
        'Flask 1 active="true"' in flask.reason and 'conditionUsingLifeFlask="true"' in flask.reason
    )
    assert warnings["unparsed_heat_passive"].skill_or_item == "Danger Close"
    assert "BleedImmune" in warnings["pob_helmet_immunity_blindspot"].reason
    assert warnings["oil_ground_thorns_fire"].severity == "critical"
    assert "Volcanic Skin" in warnings["oil_ground_thorns_fire"].reason
    assert "Danger Close" not in warnings["oil_ground_thorns_fire"].reason
    ground = warnings["unmodeled_ground_damage_inheritance"].reason
    assert "150%" in ground and "unscalable" in ground and "Incendiary Shot" in ground
    assert "level 43" in warnings["curse_monster_level_cap"].reason
    assert "Oil Grenade" in warnings["weapon_set_passive_mismatch"].reason
    assert "Weapon Set 2" in warnings["weapon_set_passive_mismatch"].reason
    assert set(report.warning_codes) >= {"invalid_flask_config", "unparsed_heat_passive"}
    by_id = {e.target_id: e for e in ablation.entries}
    heat = by_id["node:64326"]
    assert heat.dps_delta_pct == 0
    assert heat.blindspot_note and "Incendiary Shot" in heat.blindspot_note
    assert "Skills consuming Heat" in heat.blindspot_note
    assert "BleedImmune" in by_id["node:2843"].blindspot_note
    assert {w.code for w in ablation.pob_blindspots} >= {
        "unparsed_heat_passive",
        "unmodeled_ground_damage_inheritance",
        "inactive_flask_condition",
    }


def test_real_eval_bare_flask_key_and_valid_config(
    shared_pob_service: BuildService, replay_xml: str
):
    key = '<Input name="conditionUsedFlaskRecently" boolean="true"/>'
    bare = replay_xml.replace(key, '<Input name="conditionUnknownFlask"/>')
    result = evaluate_build_xml(shared_pob_service, bare)
    warnings = {w["code"]: w for w in result["pob_blindspots"]}
    assert result["audit"] is None
    assert warnings["invalid_flask_config"]["skill_or_item"] == "conditionUnknownFlask"
    assert "unparsed_heat_passive" in warnings
    fixed = replay_xml.replace(key, '<Input name="conditionUsingLifeFlask" boolean="true"/>')
    fixed = fixed.replace('active="false"', 'active="true"').replace(
        "Used a Life Flask in the past 8 seconds", ""
    )
    audit = evaluate_build_xml(shared_pob_service, fixed, audit=True)["audit"]
    assert not {
        "invalid_flask_config",
        "unparsed_flask_condition",
        "inactive_flask_condition",
    }.intersection(audit["warning_codes"])


def test_flask_skill_and_support_and_disabled_gems():
    group = _skill("Oil Grenade")
    support = {"name": "Uhtred's Rite", "isSupport": True}
    group["gems"].append(support)
    boon = _skill("Alchemist's Boon")
    warning = _warnings(group, boon)["inactive_flask_condition"]
    assert "Uhtred's Rite" in warning.skill_or_item and "Alchemist's Boon" in warning.skill_or_item
    support["enabled"] = False
    assert "inactive_flask_condition" not in _warnings(group, {**boon, "enabled": False})


@pytest.mark.parametrize("flag", ["conditionUsingLifeFlask", "conditionUsingFlask", None])
def test_valid_flask_state_and_unconditional_recovery(flag):
    items = [{"slot": "Flask 1", "active": flag is None}]
    config = {"input": {flag: True}} if flag else {}
    assert not _warnings(items=items, config=config, tree={"allocatedNodeIds": [38895]})
    assert not _warnings(tree={"allocatedNodeIds": [24339]})
    mana = {"allocatedNodeIds": [8607]}
    warning = _warnings(tree=mana, items=items, config=config)["inactive_flask_condition"]
    assert "conditionUsingManaFlask" in warning.reason
    assert not _warnings(tree=mana, items=[{"slot": "Flask 2", "active": True}])


@pytest.mark.parametrize(
    ("name", "level", "character", "cap", "recommend"),
    [
        ("Elemental Weakness", 8, 90, 43, 18),
        ("Temporal Chains", 12, 65, 61, 13),
        ("Despair", 17, 82, 78, 18),
        ("Vulnerability", 16, 77, 76, 17),
        ("Enfeeble", 1, 70, 20, 14),
    ],
)
def test_player_curse_caps_and_minimum_level(name, level, character, cap, recommend):
    group = _skill(name)
    group["gems"][0]["level"] = level
    reason = _warnings(group, level=character)["curse_monster_level_cap"].reason
    assert f"{name} level {level}" in reason
    assert f"monsters up to level {cap}" in reason and f"gem to level {recommend}" in reason


@pytest.mark.parametrize(
    ("name", "level", "character"),
    [("Despair", 18, 100), ("Despair", 17, 78), ("Enfeeble", 1, 64), ("Flammability", 8, 90)],
)
def test_no_curse_warning_without_applicable_cap(name, level, character):
    group = _skill(name)
    group["gems"][0]["level"] = level
    assert not _warnings(group, level=character)
    assert not _warnings(
        _skill("Despair", gems=[{"name": "Despair", "level": 8, "enabled": False}])
    )


@pytest.mark.parametrize("node", [11392, 11366, 18684])
def test_oil_thorns_global_passive_or_conversion(node):
    w = _warnings(_skill("Oil Grenade"), tree={"allocatedNodeIds": [node]}, items=[_THORNS])
    assert w["oil_ground_thorns_fire"].severity == "critical"


@pytest.mark.parametrize("slot", ["Weapon 1", "Jewel 123", "Gloves"])
def test_global_gain_on_equipment_and_allocated_jewels(slot):
    gear = {"slot": slot, "title": "Fire source", "activeModLines": [_GAIN]}
    tree = {"allocatedJewelSocketIds": [123]}
    w = _warnings(_skill("Oil Grenade"), items=[_THORNS, gear], tree=tree)
    assert "Fire source" in w["oil_ground_thorns_fire"].reason
    if slot.startswith("Jewel"):
        tree["allocatedJewelSocketIds"] = []
        assert not _warnings(_skill("Oil Grenade"), items=[_THORNS, gear], tree=tree)


@pytest.mark.parametrize(
    "line",
    [
        "Skills consuming Heat Gain 15% of Damage as Extra Fire damage",
        "Attacks Gain 20% of Damage as Extra Fire Damage",
        "Gain 10% of Damage as Extra Fire Damage with this Weapon",
        "Gain 15% of Cold Damage as Extra Fire Damage",
        "Gain 15% of Elemental Damage as Extra Fire Damage",
        "5% of Physical Damage taken as Fire Damage",
    ],
)
def test_oil_thorns_safe_scoped_modifiers(line):
    shot = _skill("Incendiary Shot")
    shot["gems"].append({"name": "Fire Attunement", "isSupport": True})
    gear = {"slot": "Weapon 1", "activeModLines": [line], "raw": _GAIN}
    w = _warnings(
        _skill("Oil Grenade"), shot, tree={"allocatedNodeIds": [64326]}, items=[_THORNS, gear]
    )
    assert "unparsed_heat_passive" in w
    assert "oil_ground_thorns_fire" not in w


def test_oil_needs_both_physical_thorns_and_enabled_oil():
    global_fire = {"slot": "Weapon 1", "activeModLines": [_GAIN]}
    assert not _warnings(_skill("Oil Grenade", enabled=False), items=[_THORNS, global_fire])
    assert not _warnings(
        _skill("Oil Grenade"), items=[global_fire], tree={"allocatedNodeIds": [11366]}
    )
    theft = {
        "slot": "Belt",
        "activeModLines": ["When you kill a Rare monster, you gain its Modifiers for 60 seconds"],
    }
    assert (
        "only if"
        in _warnings(_skill("Oil Grenade"), items=[_THORNS, theft])["oil_ground_thorns_fire"].reason
    )


@pytest.mark.parametrize(
    ("armour", "evasion", "flag"), [(42, 20, "BleedImmune"), (20, 42, "PoisonImmune")]
)
def test_helmet_ratio_needs_a_missing_flag(armour, evasion, flag):
    helmet = {"slot": "Helmet", "armour": armour, "evasion": evasion}
    snapshot = {"items": [helmet], "tree": {"allocatedNodeIds": [2843]}}
    assert flag in _findings(**snapshot).node_notes[2843]
    assert not _warnings(**snapshot, rawStats={flag: True})
    helmet["armour"] = evasion
    assert not _warnings(**snapshot)
    del helmet["evasion"]
    assert not _warnings(**snapshot)


def test_heat_bound_to_other_set_is_idle_and_not_tagged_as_active():
    tree = {"allocatedNodeIds": [64326], "weaponSet2NodeIds": [64326]}
    shot = _skill("Incendiary Shot", weaponSet="Set 1")
    oil = _skill("Oil Grenade", weaponSet="Set 2")
    found = _findings(shot, oil, tree=tree)
    assert not found.node_notes
    assert found.warnings[0].code == "weapon_set_passive_mismatch"
    assert (
        "Weapon Set 2" in found.warnings[0].reason and "Incendiary Shot" in found.warnings[0].reason
    )
    shared = _findings({**shot, "weaponSet": "Both"}, oil, tree=tree)
    assert 64326 in shared.node_notes
    assert "weapon_set_passive_mismatch" not in {w.code for w in shared.warnings}
    assert not _findings(_skill("Rapid Shot"), tree={"allocatedNodeIds": [64326]}).node_notes


def test_grenade_small_passives_and_distinct_weapon_sets():
    tree = {"allocatedNodeIds": _GRENADE_NODES, "weaponSet1NodeIds": _GRENADE_NODES}
    wrong = _skill("Oil Grenade", weaponSet1=False)
    disabled = _skill("Explosive Grenade", enabled=False)
    w = _warnings(wrong, disabled, tree=tree)["weapon_set_passive_mismatch"]
    assert "Weapon Set 1" in w.reason and "3 Grenade" in w.reason
    assert not _warnings(_skill("Oil Grenade"), tree=tree)
    assert not _warnings(wrong, tree={"allocatedNodeIds": _GRENADE_NODES})
    assert not _warnings(wrong, tree={"allocatedNodeIds": [23373], "weaponSet1NodeIds": [23373]})
    tree = {"notables": [{"id": 58714, "weaponSet": 3}]}
    assert "weapon_set_passive_mismatch" in _warnings(
        _skill("Oil Grenade", weaponSet="Both"), tree=tree
    )
    assert not _warnings(_skill("Explosive Grenade", weaponSet="Set 3"), tree=tree)


def test_oil_ground_requires_a_source_on_the_same_weapon_set():
    oil = _skill("Oil Barrage", weaponSet="Set 2")
    source = {"slot": "Weapon 1", "activeModLines": [_GAIN]}
    assert "oil_ground_thorns_fire" not in _warnings(oil, items=[_THORNS, source])
    source["slot"] = "Weapon 1 Swap"
    warning = _warnings(oil, items=[_THORNS, source])["oil_ground_thorns_fire"]
    assert warning.skill_or_item == "Oil Barrage"


def test_shared_weapon_comparison(shared_pob_service, replay_xml):
    svc = shared_pob_service
    xml = replay_xml.replace('set1="true" set2="false">', 'set1="false" set2="true">').replace(
        '<Slot name="Helmet"', '<Slot name="Weapon 1 Swap" itemId="1"/><Slot name="Helmet"'
    )
    with svc.ephemeral_slot("shared") as slot:
        svc.load_build(xml, slot=slot)
        report = svc.what_if(
            slot=slot,
            main_skill_group=2,
            equip_items={
                "Weapon 1": "Rarity: RARE\nTest Bow\nMakeshift Crossbow\n"
                "Implicits: 0\nAdds 100 to 200 Physical Damage"
            },
        )
        assert report.baseline_stats.weapon_set == report.after_stats.weapon_set == 2
        assert report.after_stats.item_tab_weapon_set == 2
        assert report.after_stats.player_skill_dps > report.baseline_stats.player_skill_dps
        assert svc.get_stats(slot=slot).weapon_set == 1


def test_gem_regressions(shared_pob_service, replay_xml):
    svc = shared_pob_service
    with svc.ephemeral_slot("gems") as slot:
        svc.load_build(
            replay_xml.replace('level="8" quality="0"', 'level="18" quality="20"'), slot=slot
        )
        result = svc.what_if(
            slot=slot,
            gem_edits=[dict(skill_group=3, gem="Elemental Weakness", op="set", level=8, quality=5)],
        )
        warnings = " ".join(result.warnings)
        assert "18" in warnings and "8" in warnings and "20" in warnings and "5" in warnings
        assert "only affects monsters" in warnings


def test_what_if_apply_preserves_main_skill_with_empty_borrow_slots(shared_pob_service, replay_xml):
    svc = shared_pob_service
    with svc.ephemeral_slot("apply_main") as slot, svc.ephemeral_slot("donor") as donor:
        svc.load_build(replay_xml, slot=slot)
        svc.load_build(replay_xml, slot=donor)
        before_skill = svc.get_stats(slot=slot).main_skill
        report = svc.what_if(
            slot=slot,
            borrow_from_slot=donor,
            borrow_slots=[],
            main_skill_group=2,
            apply=True,
        )
        assert before_skill != "Oil Grenade"
        assert report.applied is True
        assert report.no_op is False
        assert svc.get_stats(slot=slot).main_skill == "Oil Grenade"


def test_corrupted_curse_level_and_swap_warnings(shared_pob_service, replay_xml):
    from types import SimpleNamespace

    from poe2brain.pob.audit_session import gem_swap_warnings

    # Synthetic unit checks: level 17 + corruptLevel +1 = 18 clears Lv82+ cap; -1 drops to 16.
    plus_one = _skill("Elemental Weakness")
    plus_one["gems"][0].update({"level": 17, "corruptLevel": 1})
    assert "curse_monster_level_cap" not in _warnings(plus_one, level=97)

    minus_one = _skill("Elemental Weakness")
    minus_one["gems"][0].update({"level": 18, "corruptLevel": -1})
    w_minus = _warnings(minus_one, level=97)["curse_monster_level_cap"]
    assert "level 17" in w_minus.reason

    boosted = _skill("Temporal Chains")
    boosted["gems"][0].update({"level": 16, "corruptLevel": 0, "effectiveLevel": 18})
    assert "curse_monster_level_cap" not in _warnings(boosted, level=97)

    # gem_swap_warnings detects dropping corruption +1 -> 0 as a level decrease (21 -> 20).
    before = {
        "skills": {
            "socketGroups": [
                {
                    "index": 1,
                    "enabled": True,
                    "gems": [
                        {
                            "name": "Incendiary Shot",
                            "level": 20,
                            "corruptLevel": 1,
                            "quality": 20,
                        }
                    ],
                }
            ]
        },
        "stats": SimpleNamespace(level=95),
    }
    after = {
        "skills": {
            "socketGroups": [
                {
                    "index": 1,
                    "enabled": True,
                    "gems": [
                        {
                            "name": "Incendiary Shot",
                            "level": 20,
                            "corruptLevel": 0,
                            "quality": 20,
                        }
                    ],
                }
            ]
        },
        "stats": SimpleNamespace(level=95),
    }
    assert any(
        "Incendiary Shot level decreased from 21 to 20." in w
        for w in gem_swap_warnings(before, after)
    )

    # Live PoB2 audit: level 17 uncorrupted warns; level 17 with corruptLevel="1" clears the cap.
    svc = shared_pob_service
    ew_17_plain = replay_xml.replace(
        '<Gem nameSpec="Elemental Weakness" level="8" quality="0" enabled="true"/>',
        '<Gem nameSpec="Elemental Weakness" level="17" quality="20" enabled="true"/>',
    )
    ew_17_corrupt = replay_xml.replace(
        '<Gem nameSpec="Elemental Weakness" level="8" quality="0" enabled="true"/>',
        '<Gem nameSpec="Elemental Weakness" level="17" quality="20" enabled="true" '
        'corrupted="true" corruptLevel="1"/>',
    )
    with svc.ephemeral_slot("ew_plain") as s1, svc.ephemeral_slot("ew_corrupt") as s2:
        svc.load_build(ew_17_plain, slot=s1)
        svc.load_build(ew_17_corrupt, slot=s2)
        audit_plain = svc.audit_build(slot=s1)
        audit_corrupt = svc.audit_build(slot=s2)
    assert any(w.code == "curse_monster_level_cap" for w in audit_plain.unmodeled_mechanics)
    assert not any(w.code == "curse_monster_level_cap" for w in audit_corrupt.unmodeled_mechanics)
