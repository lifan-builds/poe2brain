# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Offline tests for the PoB2 1.0 blindspot and audit synergy layer."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from poe2brain.knowledge.db import GamedataDB
from poe2brain.models.builds import BuildStats
from poe2brain.pob.audit import audit_build
from poe2brain.pob.audit_synergies import (
    _detect_conditional_support_padding,
    _live_gem_catalog,
    _pob_explicit_lines,
    detect_1_0_blindspots,
)
from poe2brain.pob.service import BuildService

_GEMS = (
    (
        "Execute I",
        "support",
        "r",
        "Supports any Skill that Hits, causing it to deal more damage against targets on Low Life.",
    ),
    (
        "Execute III",
        "support",
        "r",
        "Supports any Skill that Hits, causing it to deal more damage "
        "against targets on Low Life, as well as dealing more damage while you are on Low Life.",
    ),
    (
        "Whirling Blades",
        "active",
        "g",
        "Spin forward and throw a volley of knives. Multiple "
        "knives can hit the same target. When Ambushing, throws additional knives.",
    ),
    ("Spark", "active", "b", "Launch a spray of sparking projectiles."),
    ("Cluster Grenade", "active", "g", "Fire a bouncing Grenade."),
    ("Scrap Collector", "spirit", "g", "Collecting Scraps will let you gain Ordnance."),
    ("Second Wind III", "support", "g", "Extra uses of that Cooldown and recover your Life."),
    ("Living Lightning I", "support", "b", "Trigger Living Lightning."),
    ("Elemental Discharge", "support", "b", "Consume Elemental Ailments on hit."),
    ("Brutality I", "support", "r", "Pure physical."),
    ("Heft", "support", "r", "More physical."),
    ("Martial Tempo", "support", "g", "Attack speed."),
    ("Arcane Surge", "support", "b", "Cast speed."),
)
_UNIQUES = (
    ("Greentusk", "[]"),
    ("Defiance of Destiny", json.dumps(["Recover 25% of Missing Life before being Hit"])),
)
_PASSIVES = ((49326, "Blind Effect", ["15% increased Blind Effect"]),)


@pytest.fixture()
def gamedata_db(tmp_path: Path) -> Path:
    path = tmp_path / "poe2.sqlite"
    con = sqlite3.connect(path)
    con.executescript(
        "CREATE TABLE gems (name TEXT, gem_kind TEXT, color TEXT, description TEXT, "
        "is_live_poe2 INTEGER);"
        "CREATE TABLE uniques (name TEXT, explicits_json TEXT, is_live_poe2 INTEGER);"
        "CREATE TABLE passive_nodes (node_id INTEGER, name TEXT, stats_json TEXT, "
        "tree_version TEXT);"
    )
    con.executemany("INSERT INTO gems VALUES (?, ?, ?, ?, 1)", _GEMS)
    con.executemany("INSERT INTO uniques VALUES (?, ?, 1)", _UNIQUES)
    con.executemany(
        "INSERT INTO passive_nodes VALUES (?, ?, ?, '1_0')",
        [(nid, name, json.dumps(stats)) for nid, name, stats in _PASSIVES],
    )
    con.commit()
    con.close()
    return path


def _gem(name: str, *, support: bool = False) -> dict[str, Any]:
    return {"name": name, "enabled": True, "isSupport": support}


def _skills(*gems: dict[str, Any], **group: Any) -> dict[str, Any]:
    return {
        "socketGroups": [
            {"index": 1, "enabled": True, "isMainSkill": True, "gems": list(gems), **group}
        ]
    }


def _unique(title: str, *lines: str, slot: str = "Helmet", base: str = "Base") -> dict[str, Any]:
    raw = "\n".join(["Rarity: UNIQUE", title, base, "Implicits: 0", *lines])
    return {
        "slot": slot,
        "title": title,
        "name": f"{title}, {base}",
        "rarity": "UNIQUE",
        "raw": raw,
    }


def _codes(warnings: list[Any]) -> list[str]:
    return [w.code for w in warnings]


def test_execute_i_ii_still_flag_enemy_low_life_padding(gamedata_db: Path) -> None:
    flags = _detect_conditional_support_padding(
        _skills(_gem("Spark"), _gem("Execute I", support=True)),
        BuildStats(life=1000, life_unreserved=1000),
        db_path=gamedata_db,
    )
    assert flags == [
        "Conditional support padding (Execute I): Execute only applies against Low-Life enemies"
        " — check true sustained DPS rather than execute-window tooltip."
    ]


def test_execute_iii_without_self_low_life_source_gets_specific_note(gamedata_db: Path) -> None:
    (flag,) = _detect_conditional_support_padding(
        _skills(_gem("Spark"), _gem("Execute III", support=True)),
        BuildStats(life=1000, life_unreserved=1000),
        db_path=gamedata_db,
    )
    assert "Execute III deals More damage" in flag
    assert "while you are on Low Life" in flag
    assert "Coward's Legacy" in flag


@pytest.mark.parametrize(
    ("items", "stats"),
    [
        (
            [_unique("Coward's Legacy", "You count as on Low Life", slot="Belt")],
            BuildStats(life=1000, life_unreserved=1000),
        ),
        (
            [_unique("Atziri's Communion", slot="Body Armour")],
            BuildStats(life=1000, life_unreserved=1000),
        ),
        ([], BuildStats(life=1000, life_unreserved=300)),
        (
            [
                {
                    "slot": "Ring 1",
                    "rarity": "RARE",
                    "title": "Doom Loop",
                    "activeModLines": [
                        "You are considered on Low Life while at 75% of maximum Life or below"
                    ],
                }
            ],
            BuildStats(life=1000, life_unreserved=700),
        ),
    ],
)
def test_execute_iii_false_positive_suppressed_when_player_sits_on_low_life(
    gamedata_db: Path, items: list[dict[str, Any]], stats: BuildStats
) -> None:
    assert (
        _detect_conditional_support_padding(
            _skills(_gem("Spark"), _gem("Execute III", support=True)),
            stats,
            items=items,
            db_path=gamedata_db,
        )
        == []
    )


@pytest.mark.parametrize(
    ("unreserved", "warn"), [(1000, True), (751, True), (750, False), (700, False)]
)
def test_legacy_cowards_legacy_uses_active_threshold_for_execute_iii(
    gamedata_db: Path, unreserved: int, warn: bool
) -> None:
    belt = _unique("Coward's Legacy", "You count as on Low Life", slot="Belt")
    belt["activeModLines"] = [
        "You are considered on Low Life while at 75% of maximum Life or below instead"
    ]
    flags = _detect_conditional_support_padding(
        _skills(_gem("Spark"), _gem("Execute III", support=True)),
        BuildStats(life=1000, life_unreserved=unreserved),
        items=[belt],
        db_path=gamedata_db,
    )
    assert bool(flags) is warn


@pytest.mark.parametrize(
    "mod",
    [
        "",
        "You count as on Low Life while at 75% of maximum Life or below",
        "You count as on Low Life if you reached Low Life in the past 20 seconds",
    ],
)
def test_cowards_legacy_name_alone_cannot_suppress_execute_iii(gamedata_db: Path, mod: str) -> None:
    flags = _detect_conditional_support_padding(
        _skills(_gem("Spark"), _gem("Execute III", support=True)),
        BuildStats(life=1000, life_unreserved=1000),
        items=[_unique("Coward's Legacy", mod, slot="Belt")],
        db_path=gamedata_db,
    )
    assert len(flags) == 1


@pytest.mark.parametrize(
    ("stats", "warn"),
    [
        (BuildStats(life=1000), True),
        (BuildStats(life=1000, life_unreserved=1000), True),
        (BuildStats(life=1000, life_unreserved=351), True),
        (BuildStats(life=1000, life_unreserved=350), False),
    ],
)
def test_execute_iii_recovery_limit_alone_does_not_establish_low_life(
    gamedata_db: Path, stats: BuildStats, warn: bool
) -> None:
    belt = _unique(
        "Cat O' Nine Tails",
        "Life Recovery other than Flasks cannot Recover Life to above Low Life",
        slot="Belt",
    )
    flags = _detect_conditional_support_padding(
        _skills(_gem("Spark"), _gem("Execute III", support=True)),
        stats,
        items=[belt],
        db_path=gamedata_db,
    )
    assert bool(flags) is warn


def test_execute_iii_reservation_below_threshold_still_flags(gamedata_db: Path) -> None:
    flags = _detect_conditional_support_padding(
        _skills(_gem("Spark"), _gem("Execute III", support=True)),
        BuildStats(life=1000, life_unreserved=400),
        db_path=gamedata_db,
    )
    assert len(flags) == 1


def test_self_blind_effect_modparser_bug_flagged_from_items_and_small_passives(
    gamedata_db: Path,
) -> None:
    decree = _unique("Decree of Acuity", "You are Blind", "The Effect of Blind on you is reversed")
    tree = {"treeVersion": "1_0", "allocatedNodeIds": [49326]}
    warnings, unreliable = detect_1_0_blindspots(
        BuildStats(), _skills(_gem("Spark")), [decree], tree, db_path=gamedata_db
    )
    (blind,) = [w for w in warnings if w.code == "pob2_self_blind_effect_unmodeled"]
    assert "ModParser.lua:2441" in blind.reason
    assert "EnemyModifier" in blind.reason
    assert "Evasion/Accuracy" in blind.reason
    assert unreliable is False

    notable_tree = {
        "notables": [{"name": "Disorientation", "stats": ["25% increased Blind Effect"]}]
    }
    warnings, _ = detect_1_0_blindspots(
        BuildStats(), None, [decree], notable_tree, db_path=gamedata_db
    )
    assert "pob2_self_blind_effect_unmodeled" in _codes(warnings)

    assert "pob2_self_blind_effect_unmodeled" not in _codes(
        detect_1_0_blindspots(BuildStats(), None, [decree], {}, db_path=gamedata_db)[0]
    )
    blind_ring = {
        "slot": "Ring 1",
        "rarity": "RARE",
        "title": "Ring",
        "activeModLines": ["20% increased Blind Effect"],
    }
    assert "pob2_self_blind_effect_unmodeled" not in _codes(
        detect_1_0_blindspots(BuildStats(), None, [blind_ring], tree, db_path=gamedata_db)[0]
    )


def test_missing_1_0_unique_mods_marks_sheet_unreliable(gamedata_db: Path) -> None:
    zero_mod = _unique("Greentusk", slot="Weapon 1", base="Sword")
    modelled = _unique(
        "Defiance of Destiny", "Recover 25% of Missing Life before being Hit", slot="Amulet"
    )
    no_raw_empty_in_data = {"slot": "Weapon 2", "title": "Greentusk", "rarity": "UNIQUE"}
    no_raw_with_data = {"slot": "Amulet", "title": "Defiance of Destiny", "rarity": "UNIQUE"}
    rare = {
        "slot": "Ring 1",
        "title": "Doom Loop",
        "rarity": "RARE",
        "raw": "Rarity: RARE\nDoom Loop\nRuby Ring\nImplicits: 0",
    }

    warnings, unreliable = detect_1_0_blindspots(
        BuildStats(), None, [zero_mod, modelled, rare], {}, db_path=gamedata_db
    )
    assert [w.skill_or_item for w in warnings] == ["Greentusk"]
    assert warnings[0].code == "unmodeled_missing_1_0_unique_mods"
    assert "0-mod" in warnings[0].reason
    assert unreliable is True

    warnings, unreliable = detect_1_0_blindspots(
        BuildStats(), None, [no_raw_empty_in_data, no_raw_with_data], {}, db_path=gamedata_db
    )
    assert _codes(warnings) == ["unmodeled_missing_1_0_unique_mods"]
    assert unreliable is True


def test_pob_explicit_lines_skip_implicits_and_flags() -> None:
    raw = "Rarity: UNIQUE\nX\nY\nImplicits: 2\n{enchant}A\nB\nC\nCorrupted"
    assert _pob_explicit_lines(raw) == ["C"]
    assert _pob_explicit_lines("Rarity: UNIQUE\nX\nY\nImplicits: 0\nCorrupted") == []
    assert _pob_explicit_lines("no marker") is None


def test_named_combo_blindspots_require_every_part(gamedata_db: Path) -> None:
    skills = {
        "socketGroups": [
            {
                "index": 1,
                "enabled": True,
                "gems": [_gem("Cluster Grenade"), _gem("Second Wind III", support=True)],
            },
            {
                "index": 2,
                "enabled": True,
                "gems": [
                    _gem("Spark"),
                    _gem("Living Lightning I", support=True),
                    _gem("Elemental Discharge", support=True),
                ],
            },
        ],
        "spiritReservations": [{"skillName": "Scrap Collector", "enabled": True}],
    }
    items = [
        _unique("Greentusk", "Placeholder", slot="Weapon 1", base="Sword"),
        _unique("Blueflame Bracers", "100% of Fire Damage Converted to Cold Damage", slot="Gloves"),
        _unique("Defiance of Destiny", "Recover 25% of Missing Life", slot="Amulet"),
        _unique("Svalinn", "Chance to Block Damage is Lucky", slot="Weapon 2"),
    ]
    warnings, unreliable = detect_1_0_blindspots(
        BuildStats(), skills, items, {}, db_path=gamedata_db
    )
    by_code = {w.code: w for w in warnings}
    assert by_code["unmodeled_scrap_ordnance_cd_bypass"].skill_or_item == (
        "Cluster Grenade + Scrap Collector + Second Wind III"
    )
    assert "cooldown" in by_code["unmodeled_scrap_ordnance_cd_bypass"].reason
    assert by_code["unmodeled_defiance_on_block"].skill_or_item == "Defiance of Destiny + Svalinn"
    assert "Blocked Hits" in by_code["unmodeled_defiance_on_block"].reason
    assert by_code["unmodeled_greentusk_living_lightning_frenzy"].skill_or_item == (
        "Greentusk + Living Lightning I"
    )
    assert "Frenzy" in by_code["unmodeled_greentusk_living_lightning_frenzy"].reason
    assert by_code["unmodeled_double_ailment_discharge"].skill_or_item == (
        "Blueflame Bracers + Elemental Discharge"
    )
    assert "Gain" in by_code["unmodeled_double_ailment_discharge"].reason
    assert unreliable is True

    partial, partial_unreliable = detect_1_0_blindspots(
        BuildStats(),
        {"socketGroups": skills["socketGroups"][:1]},
        items[2:3],
        {},
        db_path=gamedata_db,
    )
    assert partial == []
    assert partial_unreliable is False

    items_only, _ = detect_1_0_blindspots(BuildStats(), None, items, {}, db_path=gamedata_db)
    assert _codes(items_only) == ["unmodeled_defiance_on_block"]


def test_grenade_combo_requires_linked_enabled_support(gamedata_db: Path) -> None:
    skills = _skills(_gem("Cluster Grenade"))
    skills["spiritReservations"] = [{"skillName": "Scrap Collector", "enabled": True}]
    skills["socketGroups"].append(
        {"index": 2, "gems": [_gem("Spark"), _gem("Second Wind III", support=True)]}
    )
    support = _gem("Second Wind III", support=True)
    support["enabled"] = False
    skills["socketGroups"][0]["gems"].append(support)
    assert detect_1_0_blindspots(BuildStats(), skills, [], {}, db_path=gamedata_db) == ([], False)

    support["enabled"] = True
    warnings, unreliable = detect_1_0_blindspots(
        BuildStats(), skills, [], {}, db_path=gamedata_db
    )
    assert _codes(warnings) == ["unmodeled_scrap_ordnance_cd_bypass"]
    assert unreliable
    skills["spiritReservations"][0]["enabled"] = False
    assert detect_1_0_blindspots(BuildStats(), skills, [], {}, db_path=gamedata_db) == ([], False)


@pytest.mark.parametrize(
    ("reservation", "expected"),
    [
        ({"enabled": True, "activeInWeaponSet": False}, False),
        ({"enabled": False, "activeInWeaponSet": True}, False),
        ({"enabled": True, "activeInWeaponSet": True}, True),
        ({}, True),
    ],
)
def test_scrap_collector_requires_active_reservation(
    gamedata_db: Path, reservation: dict[str, bool], expected: bool
) -> None:
    skills = _skills(_gem("Cluster Grenade"), _gem("Second Wind III", support=True))
    skills["spiritReservations"] = [{"skillName": "Scrap Collector", **reservation}]
    warnings, unreliable = detect_1_0_blindspots(
        BuildStats(), skills, [], {}, db_path=gamedata_db
    )
    assert _codes(warnings) == (["unmodeled_scrap_ordnance_cd_bypass"] if expected else [])
    assert unreliable is expected


def test_live_gem_catalog_retries_after_query_error_and_caches_misses(gamedata_db: Path) -> None:
    names = ["Execute III", "Unknown Gem"]
    with (
        patch.object(GamedataDB, "query_all", side_effect=sqlite3.OperationalError("locked")),
        pytest.raises(sqlite3.OperationalError, match="locked"),
    ):
        _live_gem_catalog(names, gamedata_db)

    result = _live_gem_catalog(names, gamedata_db)
    assert set(result) == {"execute iii"}
    assert result["execute iii"]["support"]["color"] == "r"
    with patch.object(GamedataDB, "query_all") as query:
        assert _live_gem_catalog(names, gamedata_db) == result
        query.assert_not_called()


def test_shotgun_multi_hit_detected_from_verbatim_gem_text(gamedata_db: Path) -> None:
    warnings, unreliable = detect_1_0_blindspots(
        BuildStats(),
        _skills(_gem("Whirling Blades"), _gem("Spark")),
        [],
        {},
        db_path=gamedata_db,
    )
    (shotgun,) = warnings
    assert shotgun.code == "unmodeled_shotgun_multi_hit"
    assert shotgun.skill_or_item == "Whirling Blades"
    assert "Multiple knives can hit the same target" in shotgun.reason
    assert unreliable is True


def _gem_studded_skills(ws2_supports: list[str]) -> dict[str, Any]:
    return {
        "socketGroups": [
            {
                "index": 1,
                "enabled": True,
                "weaponSet": "All",
                "gems": [
                    _gem("Spark"),
                    _gem("Brutality I", support=True),
                    _gem("Martial Tempo", support=True),
                    _gem("Arcane Surge", support=True),
                ],
            },
            {
                "index": 2,
                "enabled": True,
                "weaponSet": "Set 1",
                "slot": "Weapon 1",
                "weaponSetLocked": True,
                "gems": [_gem("Spark"), _gem("Heft", support=True)],
            },
            {
                "index": 3,
                "enabled": True,
                "weaponSet": "Set 2",
                "slot": "Weapon 1 Swap",
                "weaponSetLocked": True,
                "gems": [_gem("Spark"), *[_gem(s, support=True) for s in ws2_supports]],
            },
        ]
    }


def test_gem_studded_weapon_swap_imbalance_is_critical(gamedata_db: Path) -> None:
    stats = BuildStats(ascendancy_notables=["Gem Studded"])
    warnings, unreliable = detect_1_0_blindspots(
        stats, _gem_studded_skills(["Arcane Surge"]), [], {}, db_path=gamedata_db
    )
    (studded,) = warnings
    assert studded.code == "gem_studded_weapon_swap_imbalance"
    assert studded.severity == "critical"
    assert "Weapon Set I has R/G/B 2/1/1 (most numerous: R)" in studded.reason
    assert "Weapon Set II has R/G/B 1/1/2 (most numerous: B)" in studded.reason
    assert unreliable is False

    balanced, _ = detect_1_0_blindspots(
        stats, _gem_studded_skills(["Heft"]), [], {}, db_path=gamedata_db
    )
    assert balanced == []

    no_node, _ = detect_1_0_blindspots(
        BuildStats(), _gem_studded_skills(["Arcane Surge"]), [], {}, db_path=gamedata_db
    )
    assert no_node == []

    via_tree, _ = detect_1_0_blindspots(
        BuildStats(),
        _gem_studded_skills(["Arcane Surge"]),
        [],
        {"ascendancyNodes": [{"name": "Gem Studded", "stats": []}]},
        db_path=gamedata_db,
    )
    assert _codes(via_tree) == ["gem_studded_weapon_swap_imbalance"]


@pytest.mark.parametrize(
    "binding",
    [
        {"weaponSet": "Set 3"},
        {"weaponSet1": False, "weaponSet2": False, "weaponSet3": True},
        {"slot": "Weapon 1 Set 3"},
    ],
)
def test_gem_studded_checks_configured_third_set(
    gamedata_db: Path, binding: dict[str, Any]
) -> None:
    stats = BuildStats(ascendancy_notables=["Gem Studded"])
    skills = _gem_studded_skills(["Heft"])
    gem = _gem("Arcane Surge", support=True)
    skills["socketGroups"].append({"index": 4, "gems": [_gem("Spark"), gem], **binding})
    warnings, _ = detect_1_0_blindspots(stats, skills, [], {}, db_path=gamedata_db)
    (warning,) = warnings
    assert warning.code == "gem_studded_weapon_swap_imbalance"
    assert "Weapon Set III has R/G/B 1/1/2 (most numerous: B)" in warning.reason

    gem["name"] = "Heft"
    assert detect_1_0_blindspots(stats, skills, [], {}, db_path=gamedata_db) == ([], False)


def test_bundled_gamedata_backs_text_driven_detectors() -> None:
    catalog = _live_gem_catalog(["Execute III", "Execute II", "Whirling Blades", "Gem Studded"])
    assert "while you are on low life" in catalog["execute iii"]["support"]["description"].lower()
    assert (
        "while you are on low life" not in catalog["execute ii"]["support"]["description"].lower()
    )
    assert "can hit the same target" in catalog["whirling blades"]["active"]["description"]
    assert catalog["execute iii"]["support"]["color"] in {"r", "g", "b"}


class _AuditBridge:
    request_timeout = 30.0

    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload

    def call(self, method: str, params: Any = None, timeout: Any = None) -> dict[str, Any]:
        if method == "audit_build":
            return self.payload
        if method == "get_build_summary":
            return {"items": self.payload["items"], "config": {}}
        raise AssertionError(f"Unexpected RPC {method}")


@pytest.mark.parametrize("set_count", [2, 3])
def test_audit_build_surfaces_blindspots_and_critical_tag(set_count: int) -> None:
    stats = {"Life": 1000, "LifeUnreserved": 1000, "FullDPS": 1000.0, "TotalEHP": 5000.0}
    groups = _gem_studded_skills(["Arcane Surge"])["socketGroups"]
    groups[0]["isMainSkill"] = True
    groups[0]["mainActiveSkillName"] = "Spark"
    payload = {
        "character": {
            "level": 90,
            "className": "Mercenary",
            "ascendancyName": "Gemling Legionnaire",
        },
        "rawStats": stats,
        "sustainableStats": stats,
        "skills": {"socketGroups": groups},
        "weaponSwap": {"weaponSetCount": set_count},
        "tree": {
            "treeVersion": "1_0",
            "allocatedNodeIds": [],
            "notables": [],
            "keystones": [],
            "ascendancyNodes": [{"name": "Gem Studded", "stats": []}],
        },
        "items": [_unique("Greentusk", slot="Weapon 1", base="Sword")],
        "config": {},
    }
    audit = audit_build(
        BuildService(bridge=_AuditBridge(payload), owns_bridge=False),  # type: ignore[arg-type]
        "main",
        lang="en",
    )
    codes = _codes(audit.unmodeled_mechanics)
    assert "gem_studded_weapon_swap_imbalance" in codes
    studded = next(w for w in audit.unmodeled_mechanics if w.skill_or_item == "Gem Studded")
    assert ("Weapon Set III" in studded.reason) is (set_count == 3)
    assert "unmodeled_missing_1_0_unique_mods" in codes
    assert audit.sheet_dps_unreliable is True
    assert "sheet_dps_unreliable" in audit.warning_codes
    assert any(
        w.startswith("[CRITICAL] Unmodeled PoB2 mechanic (Gem Studded)") for w in audit.warnings
    )


@pytest.mark.parametrize("es", [1, 399, 400])
def test_small_es_does_not_mask_low_chaos_mitigation(es):
    stats = {
        "Life": 3000,
        "LifeUnreserved": 3000,
        "EnergyShield": es,
        "ChaosResist": 10,
        "ChaosMaximumHitTaken": 3500,
    }
    payload = {
        "character": {"level": 90, "className": "Mercenary"},
        "rawStats": stats,
        "sustainableStats": stats,
        "items": [],
        "tree": {},
        "skills": {},
        "config": {},
    }
    audit = audit_build(
        BuildService(bridge=_AuditBridge(payload), owns_bridge=False),  # type: ignore[arg-type]
        "main",
        lang="en",
    )
    codes = {r.risk_id for r in audit.hc_rip_risks}
    assert ("chaos_2x_es_vulnerability" in codes) == (es >= 400)
    assert ("low_chaos_mitigation" in codes) == (es < 400)
    assert any(w.startswith("[HIGH] Low Chaos Mitigation") for w in audit.warnings) == (es < 400)
    es_warning = any(w.startswith("[CRITICAL] Chaos Hits Deal 2x ES") for w in audit.warnings)
    assert es_warning == (es >= 400)
