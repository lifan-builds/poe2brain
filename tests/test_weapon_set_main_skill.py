# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Item checks on builds whose main skill is granted by a weapon.

A minion main skill that is not usable in weapon set 2 crashed PoB2 on every check there
(CalcPerform.lua initMinionModDB: attempt to index field 'modDB'). A weapon that does not
grant the main skill was graded by the DPS of a skill the character would no longer have.
"""

import re
from collections.abc import Iterator

import pytest

from poe2brain.config import get_pob2_paths
from poe2brain.mcp import common
from poe2brain.mcp.trade_tools import execute_import_text
from poe2brain.pob import BuildService, Pob2Bridge
from poe2brain.upgrade_auditor import _is_safe_upgrade

SCEPTRE = """Rarity: RARE
Test Sceptre {name}
Rattling Sceptre
Spirit: 100
Implicits: 1
Grants Skill: Level 18 Skeletal Warrior Minion
Allies in your Presence deal {damage}% increased Damage
+30 to Intelligence"""

WAND = """Rarity: RARE
Plain Wand
Withered Wand
Implicits: 0
+10 to Intelligence"""

SHIELD = """Rarity: RARE
Test Shield
Splintered Tower Shield
Implicits: 0
+60 to maximum Life
+30% to Fire Resistance"""

FOCUS = """Rarity: RARE
Test Focus
Twig Focus
Implicits: 1
Grants Skill: Level 5 Chaos Bolt
+10 to Intelligence"""

RING = """Rarity: RARE
Test Ring
Gold Ring
Implicits: 0
+60 to maximum Life"""

STAFF = """Rarity: RARE
Test Staff
Ashen Staff
Implicits: 1
Grants Skill: Level 5 Firebolt
+10 to Intelligence"""


def _group(svc: BuildService, slot: str, skill: str, weapon_slot: str | None = None) -> int:
    for group in svc.inspect_build(slot=slot)["skills"]["socketGroups"]:
        if group.get("slot") == weapon_slot and any(g["name"] == skill for g in group["gems"]):
            return int(group["index"])
    raise AssertionError(f"no {skill} group from {weapon_slot}")


@pytest.fixture(scope="module")
def svc(tmp_path_factory: pytest.TempPathFactory) -> Iterator[BuildService]:
    paths = get_pob2_paths()
    if not paths.is_ready or not (paths.src_dir / "Data" / "Gems.lua").is_file():
        pytest.skip("Prepared local PoB2 runtime not present")
    mp = pytest.MonkeyPatch()
    mp.setenv("POE2BRAIN_POB2_DIR", str(paths.root_dir))
    mp.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path_factory.mktemp("cache")))
    service = BuildService(
        bridge=Pob2Bridge(use_daemon=False, auto_bootstrap=False), owns_bridge=True
    )
    try:
        service.create_character("Witch", level=88, slot="seed", name="Two Sets")
        service.set_gem_links(["Spark"], slot="seed", set_main=False, include_in_full_dps=False)
        service.equip_item(SCEPTRE.format(name="A", damage=74), target_slot="Weapon 1", slot="seed")
        service.equip_item(SHIELD, target_slot="Weapon 2", slot="seed")
        xml = service.export_build("seed", fmt="xml")
        group = _group(service, "seed", "Skeletal Warrior", "Weapon 1")
        service.load_build(xml, slot="one", skill_group=group)
        service.load_build(xml, slot="spark", skill_group=_group(service, "seed", "Spark"))
        service.equip_item(
            SCEPTRE.format(name="B", damage=40), target_slot="Weapon 1 Swap", slot="seed"
        )
        xml = service.export_build("seed", fmt="xml")
        group = _group(service, "seed", "Skeletal Warrior", "Weapon 1")
        service.load_build(xml, slot="both", skill_group=group)
        yield service
    finally:
        service.close()
        mp.undo()


def test_set_two_measures_the_same_skill_and_leaves_the_build_alone(svc: BuildService) -> None:
    before = svc.export_build("both", fmt="xml")
    stats = svc.get_stats(slot="both")
    assert stats.main_skill and "Skeletal Warrior" in stats.main_skill
    copy = svc.diff_item(
        SCEPTRE.format(name="B", damage=40), target_slot="Weapon 1 Swap", slot="both"
    )
    assert copy.full_dps_before > 0
    assert copy.full_dps_pct == pytest.approx(0.0, abs=0.01)
    assert not copy.loses_main_skill
    better = svc.diff_item(
        SCEPTRE.format(name="C", damage=60), target_slot="Weapon 1 Swap", slot="both"
    )
    assert better.full_dps_pct > 1
    assert better.weapon_set == 2
    first = svc.diff_item(SHIELD, target_slot="Weapon 2", slot="both")
    ring = svc.diff_item(RING, target_slot="Ring 1", slot="both")
    assert first.weapon_set == ring.weapon_set == 1
    assert not any("is not usable in weapon set" in w for w in better.warnings)
    assert svc.export_build("both", fmt="xml") == before
    assert svc.get_stats(slot="both").effective_dps == pytest.approx(stats.effective_dps)


def test_set_two_without_the_main_skill_names_the_measured_one(svc: BuildService) -> None:
    before = svc.export_build("one", fmt="xml")
    diff = svc.diff_item(WAND, target_slot="Weapon 1 Swap", slot="one")
    assert any("Skeletal Warrior is not usable in weapon set 2" in w for w in diff.warnings)
    assert not diff.loses_main_skill
    assert svc.export_build("one", fmt="xml") == before


def test_minion_gem_limited_to_set_one(svc: BuildService) -> None:
    svc.create_character("Witch", level=88, slot="gem", name="Limited")
    svc.set_gem_links(["Raging Spirits"], slot="gem", set_main=True, include_in_full_dps=False)
    index = _group(svc, "gem", "Raging Spirits")
    xml = svc.export_build("gem", fmt="xml")
    limited = xml.replace('set2="true"', 'set2="false"').replace('set3="true"', 'set3="false"')
    assert limited != xml
    svc.load_build(limited, slot="gem", skill_group=index)
    with pytest.raises(Exception, match="no other skill is"):
        svc.diff_item(WAND, target_slot="Weapon 1 Swap", slot="gem")
    svc.set_gem_links(["Spark"], slot="gem", set_main=False, include_in_full_dps=False)
    diff = svc.diff_item(WAND, target_slot="Weapon 1 Swap", slot="gem")
    assert "DPS before and after is for Spark" in str(diff.warnings)
    svc.set_gem_links(["Contagion"], slot="gem", set_main=False, include_in_full_dps=True)
    diff = svc.diff_item(WAND, target_slot="Weapon 1 Swap", slot="gem")
    assert "DPS is the build's Full DPS, other skill values are for Spark" in str(diff.warnings)


def test_weapon_without_the_main_skill_is_a_downgrade(svc: BuildService) -> None:
    diff = svc.diff_item(WAND, target_slot="Weapon 1", slot="one")
    assert diff.loses_main_skill and diff.is_brick
    assert diff.item_fit and diff.item_fit["verdict"] == "downgrade"
    assert any("Skeletal Warrior goes away with the replaced item" in w for w in diff.warnings)
    assert diff.full_dps_after == 0 and diff.full_dps_pct == -100
    kept = svc.diff_item(SCEPTRE.format(name="D", damage=80), target_slot="Weapon 1", slot="one")
    assert not kept.loses_main_skill


def test_no_ranking_recommends_losing_the_main_skill(
    svc: BuildService, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Better than the sceptre in every other way, so only the lost skill speaks against it.
    tanky = WAND.replace("+10 to Intelligence", "+200 to maximum Life\n+40% to Fire Resistance")
    weaker = SCEPTRE.format(name="E", damage=10)
    items = [{"id": "tanky", "itemText": tanky}, {"id": "weaker", "itemText": weaker}]
    for item in items:
        item["targetSlot"] = "Weapon 1"
    batch = svc.bridge.call("diff_items_batch", {"slot": "one", "items": items})
    assert [row["id"] for row in batch["ranking"]] == ["weaker", "tanky"]

    diff = svc.diff_item(tanky, target_slot="Weapon 1", slot="one")
    assert diff.total_ehp_pct > 0
    assert not _is_safe_upgrade(diff, svc.get_stats(slot="one"), diff.warnings, "ehp")

    monkeypatch.setattr(common, "get_build_service", lambda: svc)
    monkeypatch.setattr(common, "ensure_pob_slot_loaded", lambda *_a, **_k: None)
    report = execute_import_text("Item Class: Wands\n" + WAND.replace("Implicits: 0\n", ""), "one")
    assert "Loses the main skill" in str(report)


@pytest.mark.parametrize("weapon_slot", ["Weapon 1", "Weapon 1 Swap"])
def test_a_second_weapon_still_grants_the_main_skill(svc: BuildService, weapon_slot: str) -> None:
    diff = svc.diff_item(WAND, target_slot=weapon_slot, slot="both")
    assert not diff.loses_main_skill
    assert any("goes away with the replaced item" in w for w in diff.warnings)
    assert diff.full_dps_after == 0
    assert diff.item_fit and diff.item_fit["verdict"] == "downgrade"


@pytest.mark.parametrize(
    "main_from,both", [("Weapon 2", False), ("Weapon 2", True), ("Weapon 1", True)]
)
def test_two_hander_takes_the_off_hand_skill_away(
    svc: BuildService, main_from: str, both: bool
) -> None:
    grant = "Implicits: 1\nGrants Skill: Level 5 Chaos Bolt"
    main_hand = WAND.replace("Implicits: 0", grant) if both else WAND
    svc.create_character("Witch", level=88, slot="focus", name="Off-hand")
    svc.set_gem_links(["Spark"], slot="focus", set_main=False, include_in_full_dps=False)
    svc.equip_item(main_hand, target_slot="Weapon 1", slot="focus")
    svc.equip_item(FOCUS, target_slot="Weapon 2", slot="focus")
    xml = svc.export_build("focus", fmt="xml")
    svc.load_build(xml, slot="focus", skill_group=_group(svc, "focus", "Chaos Bolt", main_from))
    before = svc.export_build("focus", fmt="xml")
    staff = svc.diff_item(STAFF, target_slot="Weapon 1", slot="focus")
    assert staff.loses_main_skill and staff.full_dps_after == 0
    # Another one-hander leaves the off-hand and its skill in place.
    assert not svc.diff_item(WAND, target_slot="Weapon 1", slot="focus").loses_main_skill
    assert svc.export_build("focus", fmt="xml") == before


def test_gem_main_skill_is_never_lost_and_two_handers_drop_the_shield(svc: BuildService) -> None:
    assert not svc.diff_item(WAND, target_slot="Weapon 1", slot="spark").loses_main_skill
    staff = svc.diff_item(STAFF, target_slot="Weapon 1", slot="spark")
    assert not staff.loses_main_skill
    assert staff.total_ehp_pct < -1


def test_an_off_hand_shared_with_the_other_set_stays_there(svc: BuildService) -> None:
    svc.create_character("Witch", level=88, slot="shared", name="Shared off-hand")
    svc.set_gem_links(["Spark"], slot="shared", set_main=False, include_in_full_dps=False)
    svc.equip_item(WAND, target_slot="Weapon 1", slot="shared")
    svc.equip_item(FOCUS, target_slot="Weapon 2", slot="shared")
    xml = svc.export_build("shared", fmt="xml")
    item_id = re.search(r'<Slot[^>]*name="Weapon 2"[^>]*>', xml)[0]
    item_id = re.search(r'itemId="\d+"', item_id)[0]
    swap = re.search(r'<Slot[^>]*name="Weapon 2 Swap"[^>]*>', xml)[0]
    xml = xml.replace(swap, re.sub(r'itemId="\d+"', item_id, swap))
    svc.load_build(xml, slot="shared")
    groups = svc.inspect_build(slot="shared")["skills"]["socketGroups"]
    assert {g["slot"] for g in groups if g["sourceItemName"]} == {"Weapon 2", "Weapon 2 Swap"}
    xml = svc.export_build("shared", fmt="xml")
    group = _group(svc, "shared", "Chaos Bolt", "Weapon 2")
    svc.load_build(xml, slot="shared", skill_group=group)
    staff = svc.diff_item(STAFF, target_slot="Weapon 1", slot="shared")
    assert not staff.loses_main_skill
    assert staff.full_dps_after == 0
