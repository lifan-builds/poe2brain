# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Evaluating an item in another weapon set when the main skill comes from a weapon.

A minion build whose main skill is granted by the weapon in set 1 (a Rattling Sceptre's
Skeletal Warrior) crashed PoB2 on every item check in set 2 (`Weapon 1 Swap`):
CalcPerform.lua initMinionModDB: attempt to index field 'modDB' (a nil value). The set-1
weapon's skill does not exist while set 2 is calculated.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from poe2brain.config import get_pob2_paths
from poe2brain.pob import BuildService, Pob2Bridge

SCEPTRE = """Rarity: RARE
Test Sceptre {name}
Rattling Sceptre
Spirit: 100
Implicits: 1
Grants Skill: Level 18 Skeletal Warrior Minion
Allies in your Presence deal {damage}% increased Damage
+30 to Intelligence"""


def _warrior_group(svc: BuildService, slot: str, weapon_slot: str) -> int:
    for group in svc.inspect_build(slot=slot)["skills"]["socketGroups"]:
        names = [g["name"] for g in group["gems"]]
        if group.get("slot") == weapon_slot and "Skeletal Warrior" in names:
            return int(group["index"])
    raise AssertionError(f"no Skeletal Warrior group from {weapon_slot}")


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
        service.equip_item(SCEPTRE.format(name="A", damage=74), target_slot="Weapon 1", slot="seed")
        service.equip_item(
            SCEPTRE.format(name="B", damage=40), target_slot="Weapon 1 Swap", slot="seed"
        )
        xml = service.export_build("seed", fmt="xml")
        group = _warrior_group(service, "seed", "Weapon 1")
        service.load_build(xml, slot="main", skill_group=group)
        yield service
    finally:
        service.close()
        mp.undo()


def test_item_check_in_set_two_with_a_set_one_weapon_skill(svc: BuildService) -> None:
    stats = svc.get_stats(slot="main")
    assert stats.main_skill and "Skeletal Warrior" in stats.main_skill
    diff = svc.diff_item(
        SCEPTRE.format(name="C", damage=60), target_slot="Weapon 1 Swap", slot="main"
    )
    assert diff.full_dps_after is not None
    after = svc.get_stats(slot="main")
    assert after.main_skill == stats.main_skill
    assert after.effective_dps == pytest.approx(stats.effective_dps)


def test_copy_of_the_set_two_weapon_scores_zero(svc: BuildService) -> None:
    diff = svc.diff_item(
        SCEPTRE.format(name="B", damage=40), target_slot="Weapon 1 Swap", slot="main"
    )
    assert diff.full_dps_pct == pytest.approx(0.0, abs=0.01)
    assert not diff.loses_main_skill
