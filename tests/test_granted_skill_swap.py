# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Swapping an item that grants the main skill must keep measuring that skill.

PoB2 drops an item-granted skill's socket group on a swap and adds a new one at the end, so a
main skill kept by position turned into another skill: an exact copy of the equipped sceptre
scored +140 % and a Level 2 sceptre scored the same as a Level 20 one.
"""

from collections.abc import Iterator

import pytest

from poe2brain.config import get_pob2_paths
from poe2brain.pob import BuildService, Pob2Bridge

SCEPTRE = """Rarity: RARE
Test Sceptre {level}
Rattling Sceptre
Spirit: 100
Implicits: 1
Grants Skill: Level {level} Skeletal Warrior Minion
Allies in your Presence deal 59% increased Damage
+9 to Intelligence"""

WAND = """Rarity: RARE
Plain Wand
Withered Wand
Implicits: 0
+10 to Intelligence"""

AMULET = """Rarity: RARE
Test Amulet
Amber Amulet
Implicits: 0
+50 to Intelligence
+30 to Strength"""

BOOTS = """Rarity: RARE
Test Boots
Threaded Shoes
Evasion: 35
Energy Shield: 15
Implicits: 0
15% increased Movement Speed
+11% to Fire Resistance"""


def _warrior_group(svc: BuildService, slot: str) -> int:
    groups = svc.inspect_build(slot=slot)["skills"]["socketGroups"]
    for group in groups:
        if group["sourceItemName"] and any(g["name"] == "Skeletal Warrior" for g in group["gems"]):
            return int(group["index"])
    raise AssertionError("no item-granted Skeletal Warrior group")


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
        service.create_character("Witch", level=29, slot="seed", name="Sceptre Test")
        # A normal gem group first, so the sceptre's skill is not group 1.
        service.set_gem_links(
            ["Raging Spirits"], slot="seed", set_main=False, include_in_full_dps=False
        )
        # Enough attributes that the character can use the sceptre's Level 8 skill.
        service.equip_item(AMULET, target_slot="Amulet", slot="seed")
        service.equip_item(SCEPTRE.format(level=8), target_slot="Weapon 1", slot="seed")
        service.equip_item(BOOTS, target_slot="Boots", slot="seed")
        # A group after the sceptre's: a swap moves the sceptre's group to the end, so this one
        # takes its place. That index shift is what made the main skill silently change.
        service.set_gem_links(["Contagion"], slot="seed", set_main=False, include_in_full_dps=False)
        group = _warrior_group(service, "seed")
        groups = service.inspect_build(slot="seed")["skills"]["socketGroups"]
        assert group < len(groups), "the sceptre's group must not be the last one"
        xml = service.export_build("seed", fmt="xml")
        service.load_build(xml, slot="main", skill_group=group)
        yield service
    finally:
        service.close()
        mp.undo()


def test_copy_of_equipped_skill_item_scores_zero(svc: BuildService) -> None:
    stats = svc.get_stats(slot="main")
    assert stats.main_skill and "Skeletal Warrior" in stats.main_skill
    diff = svc.diff_item(SCEPTRE.format(level=8), target_slot="Weapon 1", slot="main")
    assert diff.full_dps_pct == pytest.approx(0.0, abs=0.01)
    assert diff.item_fit and diff.item_fit["verdict"] != "upgrade"
    assert not diff.loses_main_skill


def test_granted_skill_level_of_the_new_item_counts(svc: BuildService) -> None:
    low = svc.diff_item(SCEPTRE.format(level=2), target_slot="Weapon 1", slot="main")
    assert low.full_dps_pct < -10
    assert low.granted_skill == "Skeletal Warrior"
    assert (low.granted_skill_level_before, low.granted_skill_level_after) == (8, 2)
    assert low.item_fit and low.item_fit["verdict"] == "downgrade"
    # Above what the character can use it is capped, so it is not an upgrade either.
    high = svc.diff_item(SCEPTRE.format(level=20), target_slot="Weapon 1", slot="main")
    assert high.granted_skill_level_after is not None and high.granted_skill_level_after <= 8 + 2
    assert high.full_dps_pct >= low.full_dps_pct


def test_item_without_the_main_skill_is_flagged(svc: BuildService) -> None:
    diff = svc.diff_item(WAND, target_slot="Weapon 1", slot="main")
    assert diff.loses_main_skill and diff.is_brick
    assert diff.item_fit and diff.item_fit["verdict"] == "downgrade"
    assert any("does not grant it" in w for w in diff.warnings)


def test_real_equip_keeps_the_main_skill(svc: BuildService) -> None:
    xml = svc.export_build("main", fmt="xml")
    svc.load_build(xml, slot="equip", skill_group=_warrior_group(svc, "main"))
    before = svc.get_stats(slot="equip")
    preview = svc.diff_item(SCEPTRE.format(level=2), target_slot="Weapon 1", slot="equip")
    after = svc.equip_item(SCEPTRE.format(level=2), target_slot="Weapon 1", slot="equip")
    assert after.main_skill == before.main_skill
    assert after.effective_dps == pytest.approx(preview.full_dps_after)


def test_other_slots_unchanged(svc: BuildService) -> None:
    diff = svc.diff_item(BOOTS, target_slot="Boots", slot="main")
    assert diff.full_dps_pct == pytest.approx(0.0, abs=0.01)
    assert diff.total_ehp_pct == pytest.approx(0.0, abs=0.01)
    assert diff.granted_skill is None and not diff.loses_main_skill
