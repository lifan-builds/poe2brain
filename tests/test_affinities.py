# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from collections import Counter
from contextlib import closing
from xml.etree import ElementTree as ET

import pytest

from poe2brain.cli._fast_trade import fast_parse_clipboard_item_dict
from poe2brain.config import BUNDLED_DATA_DIR, REPO_ROOT
from poe2brain.knowledge.affinities import SOVEREIGN, affinity_catalog, granted_affinity
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.inspectors.uniques import inspect_unique
from poe2brain.models.builds import BuildStats
from poe2brain.pob.audit_synergies import audit_affinities
from poe2brain.pob.service import BuildService
from poe2brain.pob.slots import WEAPON_SLOTS
from poe2brain.trade.ee2_bundle import get_default_bundle
from poe2brain.trade.item_parser import parse_clipboard_item
from poe2brain.trade.stat_matcher import build_item_trade_query


def test_catalog_matches_official_options():
    official = json.loads((BUNDLED_DATA_DIR / "ee2/trade2_official_stats.json").read_text())
    grants = {e["id"]: e["text"] for e in official["explicit"] if e["text"].endswith(" Affinity")}
    rows = affinity_catalog().values()
    assert len(grants) == len(rows) == len({a["slug"] for a in rows}) == 97
    assert Counter(a["tier"] for a in rows) == {"Lesser": 19, "Moderate": 59, "Greater": 19}
    assert len({a["tag"] for a in rows}) == 19
    for row in rows:
        assert granted_affinity(grants[row["trade_stat_id"]]) == row
        assert granted_affinity(row["name_zh"]) == row
        assert granted_affinity("賦予" + row["name_en"]) == row
        if row["name_tw"]:
            assert granted_affinity(row["name_tw"]) == row
        n = {"Lesser": 3, "Moderate": 5, "Greater": 7}[row["tier"]]
        assert len(row["effect_text"].splitlines()) == row["required_count"] == n
    assert granted_affinity("Grants a random Lesser Affinity") is None


@pytest.mark.parametrize(
    "name,verb", [(SOVEREIGN, "Grants "), ("苍白王谕", "获得 "), ("蒼白君主的號令", "賦予")]
)
def test_inspect_affinities_and_parse_item(name, verb):
    text = f"Rarity: Unique\n{name}\nDiamond\n--------\n{verb}Greater Agility Affinity"
    with GamedataDB() as db:
        assert len(inspect_unique(db, name).affinities) == 97
        rolls = inspect_unique(db, text).affinities
    assert len(rolls) == 1 and rolls[0]["tag"] == "Speed"
    assert fast_parse_clipboard_item_dict(text)["affinities"] == rolls
    for bundle in (None, get_default_bundle()):
        item = parse_clipboard_item(text, bundle)
        assert item.name == SOVEREIGN and item.affinities == rolls
        assert item.mods[0].trade_stat_ids == ["explicit.stat_2541588780|13"]
        assert not item.unrecognized_mods
        filters = build_item_trade_query(item)["query"]["stats"][0]["filters"]
        assert filters == [{"id": "explicit.stat_2541588780|13"}]


def test_no_jewel_does_no_work():
    def no_scan():
        raise AssertionError("inspected gear without a socketed jewel")
        yield

    assert audit_affinities(None, no_scan(), BuildStats(), {}, None) == []
    jewel = {"slot": "Jewel 123", "activeModLines": ["Grants Lesser Molten Affinity"]}
    tree = {"allocatedJewelSocketIds": [123], "weaponSet3NodeIds": [123]}
    assert audit_affinities(jewel, no_scan(), BuildStats(weapon_set=2), {}, tree) == []


@pytest.mark.parametrize("ws", [1, 2, 3])
def test_affinity_slots_and_thresholds(ws):
    jewel = {"activeModLines": ["Grants Lesser Molten Affinity", "Grants Moderate Molten Affinity"]}
    slots = [
        "Ring 1",
        "Boots",
        "Helmet",
        "Flask 1",
        "Charm 1",
        "Jewel 11",
        *[pair[0] for pair in WEAPON_SLOTS.values()],
    ]
    gear = [
        {"slot": slot, "activeModLines": ["+40% to Fire Resistance", "15% increased Fire Damage"]}
        for slot in slots
    ]
    a, b = audit_affinities(jewel, gear, BuildStats(weapon_set=ws), {}, None)
    assert a.count == b.count == 4
    assert a.unlocked and a.shortfall == 0 and len(a.active_effects) == 3
    assert not b.unlocked and b.shortfall == 1 and len(b.active_effects) == 4
    assert b.matching_slots == ["Boots", "Helmet", "Ring 1", WEAPON_SLOTS[ws][0]]


def test_conflicts_only_for_active_effects_and_sources():
    jewel = {
        "activeModLines": [
            f"Grants {s} Affinity"
            for s in ("Greater Molten", "Moderate Berserk", "Lesser Vitae", "Greater Entropy")
        ]
    }
    slots = ["Ring 1", "Ring 2", "Helmet", "Boots", "Body Armour", "Amulet"]
    gear = [
        {
            "slot": s,
            "activeModLines": [
                "+10 to maximum Life",
                "5% increased Attack Speed",
                "+30% to Fire Resistance",
                "+20% to Chaos Resistance",
            ],
        }
        for s in slots
    ]
    gear[0]["title"] = "Original Sin"
    stats = BuildStats(weapon_set=1, keystones=["Chaos Inoculation", "Primal Hunger"])
    group = {"gems": [{"name": "Rakiata's Flow", "isSupport": True}]}
    skills = {"socketGroups": [group]}
    fire, rage, life, chaos = audit_affinities(jewel, gear, stats, skills, None)
    assert set(fire.conflicts) == {"Rakiata's Flow", "Original Sin"}
    assert set(rage.conflicts) == {"Primal Hunger"}
    assert set(life.conflicts) == {"Chaos Inoculation"}
    assert "Original Sin" in chaos.conflicts
    assert not audit_affinities(jewel, gear[:4], stats, skills, None)[0].conflicts
    group["weaponSet"] = "Set 3"
    assert not audit_affinities(jewel, gear[1:], stats, skills, None)[0].conflicts


def test_chaos_inoculation_does_not_disable_minion_life_or_resists():
    jewel = {"activeModLines": ["Grants Moderate Leadership Affinity"]}
    gear = [
        {"slot": slot, "modTags": ["Minion"]} for slot in ("Ring 1", "Ring 2", "Helmet", "Boots")
    ]
    stats = BuildStats(keystones=["Chaos Inoculation"])
    (row,) = audit_affinities(jewel, gear, stats, {}, None)
    assert len(row.active_effects) == 4 and not row.conflicts


def test_socketed_sovereign_in_real_audit():
    root = ET.parse(REPO_ROOT / "benchmarks/fixtures/amazon_ice_shot.xml").getroot()
    root.find('Items/Item[@id="2"]').text = f"""Rarity: UNIQUE
{SOVEREIGN}
Diamond
Implicits: 0
Grants Lesser Molten Affinity
Grants Moderate Hunger Affinity
Grants Greater Glacial Affinity"""
    with closing(BuildService(owns_bridge=True)) as svc:
        svc.load_build(ET.tostring(root, encoding="unicode"), slot="sovereign")
        rows = svc.audit_build(slot="sovereign").affinities
        assert [row.tag for row in rows] == ["Fire", "Life", "Cold"]
        assert rows[0].unlocked and rows[1].shortfall > 0
        svc.unequip_item("Jewel 32763", slot="sovereign")
        assert not svc.audit_build(slot="sovereign").affinities
