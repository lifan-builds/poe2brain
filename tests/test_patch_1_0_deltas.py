# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for PoE2 1.0.0 official patch-note deltas (`data/patch_1_0_deltas.json` & wiring)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from poe2brain.crafting import ModPoolEngine
from poe2brain.filters.grammar import get_filter_gamedata_index
from poe2brain.filters.neversink import heal_filter_text
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.patch_deltas import (
    PATCH_1_0_SOURCE_URL,
    PATCH_1_0C_HOTFIX_2_SOURCE_URL,
    PATCH_1_0C_SOURCE_URL,
    VALID_ENTITY_TYPES,
    Patch10Delta,
    clear_patch_1_0_deltas_cache,
    get_1_0_rename_map,
    get_1_0_reverse_rename_map,
    get_patch_1_0_deltas_path,
    list_1_0_deltas_for_names,
    load_1_0_deltas,
    lookup_1_0_delta,
    search_1_0_deltas,
)
from poe2brain.knowledge.service import KnowledgeService


@pytest.fixture(scope="module")
def ks() -> KnowledgeService:
    return KnowledgeService()


def test_patch_1_0_deltas_json_schema_and_boundary_invariants() -> None:
    path = get_patch_1_0_deltas_path()
    assert path.is_file(), f"Missing {path}"
    raw = path.read_text(encoding="utf-8")
    assert "promotion/" not in raw.lower(), "Boundary violation: promotion/ leaked into data JSON"

    payload = json.loads(raw)
    assert payload["patch"] == "1.0.0"
    assert payload["source_url"] == PATCH_1_0_SOURCE_URL
    entries = payload["entries"]
    assert isinstance(entries, list) and len(entries) >= 700

    seen_ids: set[str] = set()
    by_type: dict[str, int] = {}
    for item in entries:
        delta = Patch10Delta.model_validate(item)
        assert delta.id not in seen_ids, f"Duplicate id: {delta.id}"
        seen_ids.add(delta.id)
        assert delta.entity_type in VALID_ENTITY_TYPES
        assert delta.summary.strip()
        assert delta.details and all(d.strip() for d in delta.details)
        assert delta.source_section.strip()
        assert (
            delta.source_url
            in {
                "1.0.0": {PATCH_1_0_SOURCE_URL},
                "1.0.0c": {
                    PATCH_1_0C_SOURCE_URL,
                    PATCH_1_0C_HOTFIX_2_SOURCE_URL,
                    "https://pathofexile2.com/community/post/15301",
                    "https://pathofexile2.com/community/post/15409",
                },
                "1.0.1": {
                    f"https://pathofexile2.com/community/post/{post}"
                    for post in (24252, 24401, 24659, 25208, 25389, 26966)
                },
            }[delta.patch]
        )
        by_type[delta.entity_type] = by_type.get(delta.entity_type, 0) + 1

    # All 7 required entity types must be richly populated
    assert set(by_type) == VALID_ENTITY_TYPES
    assert by_type["ascendancy"] == 24  # 20 reworked/buffed + 4 new
    assert by_type["keystone"] == 9  # 3 reworked + 6 new
    assert by_type["support_gem"] >= 250
    assert by_type["skill_gem"] >= 150
    assert by_type["unique"] >= 150
    assert by_type["augment"] >= 40
    assert by_type["base_item"] >= 25
    assert [e["id"] for e in entries] == sorted(e["id"] for e in entries)


def test_patch_1_0_removed_and_renamed_supports_coverage() -> None:
    deltas = load_1_0_deltas()
    removed_sups = {
        d.name for d in deltas if d.entity_type == "support_gem" and d.change_type == "removed"
    }
    assert len(removed_sups) >= 49
    for expected_removed in (
        "Admixture",
        "Alignment I",
        "Alignment III",
        "Armour Break I",
        "Armour Break III",
        "Barbs III",
        "Bleed I",
        "Bleed IV",
        "Blindside",
        "Bounty II",
        "Branching Fissures I",
        "Branching Fissures II",
        "Brutus' Brain",
        "Catha's Brilliance",
        "Catharsis",
        "Cold Penetration",
        "Commiserate",
        "Crackling Barrier",
        "Excise",
        "Execrate",
        "Fire Penetration I",
        "Fire Penetration II",
        "Incision",
        "Inexorable Critical I",
        "Inexorable Critical II",
        "Lightning Penetration",
        "Overreach",
        "Persistent Ground III",
        "Pin II",
        "Pin III",
        "Pinpoint Critical",
        "Poison I",
        "Poison III",
        "Practical Magic II",
        "Projectile Acceleration III",
        "Reinforced Totems I",
        "Remnant Potency III",
        "Rending Apex",
        "Syzygy",
        "Upwelling I",
        "Urgent Totems III",
        "Volatility",
    ):
        assert expected_removed in removed_sups, f"Missing removed support: {expected_removed}"

    # All 31 official renamed supports + renamed skills/bases/augments/uniques
    sup_renames = get_1_0_rename_map("support_gem")
    assert len(sup_renames) == 31
    expected_sup_renames = {
        "blind i": "Surprise Attack",
        "blind ii": "Blinding Potency",
        "ambush": "Find Weakness",
        "accelerated growth ii": "Malignant Growth",
        "ammo conservation iii": "Measured Ammo Conservation",
        "bidding iii": "Master's Will",
        "brutality iii": "Pure Brutality",
        "crescendo iii": "Ancestral Crescendo",
        "elemental armament iii": "Elemental Conflux",
        "empowered sparks i": "Charged Sparks",
        "empowered sparks ii": "Polar Sparks",
        "eternal flame iii": "Inferno",
        "fresh clip i": "Fresh Clip",
        "fresh clip ii": "Rapid Clip",
        "inhibitor": "Charge Inhibitor",
        "jagged ground ii": "Tectonic Ground",
        "nova projectiles ii": "Burst Nova",
        "overcharge": "Overamplification",
        "pin i": "Pin",
        "profanity ii": "Pervasive Profanity",
        "projectile acceleration ii": "Phasing",
        "projectile deceleration i": "Heavy Projectiles I",
        "projectile deceleration ii": "Heavy Projectiles II",
        "rapid attacks iii": "Frantic Rapid Attacks",
        "refraction iii": "Subjugation",
        "remnant potency ii": "Remnant Resonance",
        "rupture": "Compound Fracture",
        "stun iii": "Relentless Stun",
        "swift affliction iii": "Acute Affliction",
        "thrill of the kill": "Thrill of the Kill I",
        "upheaval ii": "Seismic Upheaval",
    }
    assert sup_renames == expected_sup_renames

    all_renames = get_1_0_rename_map()
    reverse_renames = get_1_0_reverse_rename_map()
    assert len(all_renames) == len(reverse_renames) == 44
    assert all_renames["mirage archer"] == "Projected Mirage"
    assert all_renames["galvanic shards"] == "Shockburst Shards"
    assert all_renames["shockburst rounds"] == "Galvanic Rounds"
    assert all_renames["sword spear"] == "Bladed Spear"
    assert all_renames["runeforged lace hood"] == "Runemastered Lace Hood"
    assert all_renames["rune of acrobatics"] == "Rune of Liberation"
    assert all_renames["legacy of a worthy foe"] == "Legacy of Eyes of the Runefather"
    assert all_renames["infernoclasp"] == "Molten Tenet"
    assert all_renames["kingsguard"] == "The Biting Gale"
    assert all_renames["aerisvane's wings"] == "Pledge of Absolution"
    assert reverse_renames["surprise attack"] == "Blind I"
    assert reverse_renames["projected mirage"] == "Mirage Archer"
    assert reverse_renames["bladed spear"] == "Sword Spear"
    assert reverse_renames["pledge of absolution"] == "Aerisvane's Wings"
    assert reverse_renames["runemastered lace hood"] == "Runeforged Lace Hood"

    # Each rename resolves to the same entry under both names, including mid-league changes.
    renamed_entries = [d for d in deltas if d.renamed_from]
    assert len(renamed_entries) == 44
    for entry in renamed_entries:
        assert entry.renamed_from is not None
        by_old = lookup_1_0_delta(entry.renamed_from, entity_type=entry.entity_type)
        assert by_old is not None and by_old.id == entry.id, (
            f"renamed_from lookup failed for {entry.renamed_from!r} ({entry.entity_type}): "
            f"got {by_old.id if by_old else None}, expected {entry.id}"
        )
        by_new = lookup_1_0_delta(entry.name, entity_type=entry.entity_type)
        assert by_new is not None and by_new.name == entry.name and by_new.patch >= entry.patch, (
            f"canonical lookup failed for {entry.name!r} ({entry.entity_type}): "
            f"got {by_new.id if by_new else None}, expected {entry.id}"
        )

    # Explicit regression for priority-inversion & cross-tier false positives
    fc2 = lookup_1_0_delta("Fresh Clip II", entity_type="support_gem")
    assert fc2 is not None and fc2.id == "support_gem:rapid_clip"
    ag2 = lookup_1_0_delta("Accelerated Growth II", entity_type="support_gem")
    assert ag2 is not None and ag2.id == "support_gem:malignant_growth"
    assert lookup_1_0_delta("Durability", entity_type="support_gem") is None
    assert lookup_1_0_delta("Durability I", entity_type="support_gem") is None
    dur2 = lookup_1_0_delta("Durability II", entity_type="support_gem")
    assert dur2 is not None and dur2.id == "support_gem:durability_ii"
    assert lookup_1_0_delta("Fan The Flames II", entity_type="support_gem") is None
    ftf = lookup_1_0_delta("Fan The Flames", entity_type="support_gem")
    assert ftf is not None and ftf.id == "support_gem:fan_the_flames"
    cc2 = lookup_1_0_delta("Corrupting Cry II", entity_type="support_gem")
    assert cc2 is not None and cc2.id == "support_gem:corrupting_cry"


def test_patch_1_0_keystones_ascendancies_uniques_augments_and_bases_grounded() -> None:
    # 3 reworked + 6 new keystones
    pa = lookup_1_0_delta("Pain Attunement", "keystone")
    assert pa is not None and pa.change_type == "reworked"
    assert "20% more Damage for 8 seconds" in " ".join(pa.details)

    us = lookup_1_0_delta("Unwavering Stance", "keystone")
    assert us is not None and us.change_type == "reworked"
    assert "35% Heavy Stun" in " ".join(us.details)

    dwd = lookup_1_0_delta("Dance with Death", "keystone")
    assert dwd is not None and dwd.change_type == "removed"
    assert "Withering Disintegration" in dwd.summary

    for new_ks in (
        "Emergency Aid",
        "Trarthan Ingenuity",
        "Arcane Archery",
        "Withering Disintegration",
        "Indomitable Will",
        "Embrace the Night",
    ):
        hit = lookup_1_0_delta(new_ks, "keystone")
        assert hit is not None and hit.change_type == "added", f"Missing keystone: {new_ks}"

    # 4 new + 19 reworked ascendancies
    for new_asc in ("The Knight", "The Master at Arms", "The Assassin", "The Infiltrator"):
        hit = lookup_1_0_delta(new_asc, "ascendancy")
        assert hit is not None and hit.change_type == "added"
        assert hit.pob2_0_5_status == "missing_in_0_5"

    for reworked_asc in (
        "Warbringer",
        "Smith of Kitava",
        "Titan",
        "Oracle",
        "Tactician",
        "Witch Hunter",
        "Gemling Legionnaire",
        "Deadeye",
        "Pathfinder",
        "Spirit Walker",
        "Ritualist",
        "Blood Mage",
        "Infernalist",
        "Lich",
        "Abyssal Lich",
        "Disciple of Varashta",
        "Acolyte of Chayula",
        "Martial Artist",
        "Invoker",
    ):
        hit = lookup_1_0_delta(reworked_asc, "ascendancy")
        assert hit is not None, f"Missing ascendancy delta: {reworked_asc}"

    # Exact verbatim-grounded Uniques (and zero fabricated entries for unchanged Uniques)
    brass = lookup_1_0_delta("The Brass Dome", "unique")
    assert brass is not None and brass.change_type == "nerfed"
    assert "-10 to -5%" in brass.summary and "-5 to -1%" in brass.summary

    rath = lookup_1_0_delta("Rathpith Globe", "unique")
    assert rath is not None and "1%" in rath.summary and "7%" in rath.summary

    palm = lookup_1_0_delta("Palm of the Dreamer", "unique")
    assert palm is not None and "100% reduced Spirit" in palm.summary

    prag = lookup_1_0_delta("Pragmatism", "unique")
    assert prag is not None and prag.patch == "1.0.1" and "level 65" in prag.summary
    prag = next(d for d in load_1_0_deltas() if d.id == "unique:pragmatism")
    assert prag.pob2_0_5_status == "modeled_by_overlay"
    assert "Charms cannot be used" in prag.summary

    lorrata = lookup_1_0_delta("Splinter of Lorrata", "unique")
    assert lorrata is not None and "Necrotic" in lorrata.summary

    # Uniques untouched in official 1.0.0 PN must NOT have fabricated deltas
    for untouched in ("Astramentis", "Ingenuity", "Temporalis"):
        assert lookup_1_0_delta(untouched, "unique") is None

    # Key 1.0 Augments, Crafting Deltas & Base rules
    assert lookup_1_0_delta("Greater Vision Rune", "augment") is not None
    assert lookup_1_0_delta("Soul Core of Quipolatl", "augment") is not None
    assert lookup_1_0_delta("Fox Idol", "augment") is not None
    assert lookup_1_0_delta("Rune of Liberation", "augment") is not None
    assert lookup_1_0_delta("Legacy of Wanderlust", "augment") is not None
    assert lookup_1_0_delta("Aldur's Legacy", "augment") is not None

    frac_orb = lookup_1_0_delta("Fracturing Orb", "augment")
    assert frac_orb is not None and frac_orb.id == "augment:fracturing_orb"
    assert "4 Fracturable Modifiers" in frac_orb.summary
    assert any("Desecrated Modifiers" in line for line in frac_orb.details)

    e_breach = lookup_1_0_delta("Essence of the Breach", "augment")
    assert e_breach is not None and e_breach.id == "augment:essence_of_the_breach"
    assert "+20% to Maximum Quality" in e_breach.summary and "Fractured" in e_breach.summary

    contempt = lookup_1_0_delta("Liquid Contempt", "augment")
    assert contempt is not None and contempt.id == "augment:ancient_potent_liquid_contempt"
    assert "Fractured Modifiers" in contempt.details[0]

    celestial = lookup_1_0_delta("Celestial Alloy", "augment")
    assert celestial is not None and "5-8% increased Critical Hit Chance" in celestial.details[0]

    swift = lookup_1_0_delta("Swift Alloy", "augment")
    assert swift is not None and "0.75-1 Charges per Second" in swift.details[0]

    gemling = lookup_1_0_delta("Gemling Legionnaire", "ascendancy")
    assert gemling is not None and "78 skills" in gemling.summary
    assert "75 skills" not in gemling.summary and "68 skills" not in gemling.summary
    assert any("78 skills" in line for line in gemling.details)
    assert any("50% hard cap" in line for line in gemling.details)

    # 10/12/26 NZT addendum spot-checks
    redblade = lookup_1_0_delta("Redblade Banner", "unique")
    assert redblade is not None and "Redblade Ferocity" in redblade.summary
    acidic = lookup_1_0_delta("Acidic Concoction", "skill_gem")
    pathfinder = lookup_1_0_delta("Pathfinder", "ascendancy")
    for entry in (acidic, pathfinder):
        assert entry is not None
        assert "refreshes only those newly converted stacks" in entry.summary
        assert "Existing Necrotic Poisons expire on their original timers" in entry.summary
        assert any("transforms all poison on it" in line for line in entry.details)
    lifesprig_rune = lookup_1_0_delta("Legacy of Lifesprig", "augment")
    assert lifesprig_rune is not None and "Overgrown" in lifesprig_rune.summary
    stormweaver = lookup_1_0_delta("Stormweaver", "ascendancy")
    assert stormweaver is not None and "20% more damage" in stormweaver.summary
    sins_lament = lookup_1_0_delta("Sin's Lament", "support_gem")
    assert sins_lament is not None and sins_lament.change_type == "added"

    qual_cap = lookup_1_0_delta("Item Quality Cap", "base_item")
    assert qual_cap is not None
    assert any("worried Gemlings" in line for line in qual_cap.details)
    for base_name in (
        "Tower Shields",
        "Crest Shields",
        "Targes",
        "One Hand Swords",
        "Two Hand Swords",
        "Daggers",
        "Traps",
        "Bladed Spear",
        "Caster Staves",
        "Caster Wands",
        "Foci",
        "Two-Handed Martial Weapons",
        "Martial Weapons Local Crit",
        "Gloves",
        "Quivers",
        "Jewels",
    ):
        assert lookup_1_0_delta(base_name, "base_item") is not None, f"Missing base: {base_name}"


def test_lookup_list_search_and_sqlite_table_interop(tmp_path: Path) -> None:
    # Lookup by old name, new name, CN alias, and deduplicating list_1_0_deltas_for_names
    assert lookup_1_0_delta("Ambush Support", "gem") == lookup_1_0_delta("Find Weakness", "gem")
    assert lookup_1_0_delta("苦痛灵曲", "keystone") == lookup_1_0_delta("Pain Attunement")
    assert lookup_1_0_delta("骑士", "ascendancy") == lookup_1_0_delta("The Knight")

    listed = list_1_0_deltas_for_names(
        ["Blind I", "Surprise Attack", "The Brass Dome", "Pain Attunement", "Nonexistent XYZ"]
    )
    assert [d.name for d in listed] == ["Surprise Attack", "The Brass Dome", "Pain Attunement"]

    cn_hits = search_1_0_deltas("塔盾", limit=5)
    assert cn_hits and cn_hits[0].name == "Tower Shields"

    # 1. SQLite DB WITHOUT patch_1_0_deltas table -> graceful fallback to JSON
    db_without = tmp_path / "no_deltas.sqlite"
    con = sqlite3.connect(db_without)
    con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    con.execute("INSERT INTO meta VALUES ('patch', '1.0.0')")
    con.commit()
    con.close()

    with GamedataDB(db_without, auto_sync=False) as db:
        assert db.has_table("patch_1_0_deltas") is False
        assert db.get_patch_1_0_deltas() is None
        fallback_hit = lookup_1_0_delta("Blind I", db=db)
        assert fallback_hit is not None and fallback_hit.name == "Surprise Attack"

    # 2. SQLite DB WITH patch_1_0_deltas table -> reads directly from SQLite cleanly
    db_with = tmp_path / "with_deltas.sqlite"
    con2 = sqlite3.connect(db_with)
    con2.execute(
        """
        CREATE TABLE patch_1_0_deltas (
            id TEXT PRIMARY KEY,
            entity_type TEXT NOT NULL,
            name TEXT NOT NULL,
            aliases_json TEXT NOT NULL DEFAULT '[]',
            change_type TEXT NOT NULL,
            renamed_from TEXT,
            summary TEXT NOT NULL,
            details_json TEXT NOT NULL DEFAULT '[]',
            pob2_0_5_status TEXT NOT NULL,
            source_section TEXT NOT NULL,
            source_url TEXT NOT NULL
        )
        """
    )
    con2.execute(
        "INSERT INTO patch_1_0_deltas VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "support_gem:surprise_attack",
            "support_gem",
            "Surprise Attack",
            json.dumps(["Blind I", "SQLite Alias"]),
            "renamed",
            "Blind I",
            "Loaded from SQLite patch_1_0_deltas table.",
            json.dumps(["SQLite detail line"]),
            "stale_in_0_5",
            "Support Gem Changes",
            PATCH_1_0_SOURCE_URL,
        ),
    )
    con2.commit()
    con2.close()

    clear_patch_1_0_deltas_cache()
    with GamedataDB(db_with, auto_sync=False) as db2:
        assert db2.has_table("patch_1_0_deltas") is True
        rows = db2.get_patch_1_0_deltas()
        assert rows is not None and len(rows) == 1
        sql_hit = lookup_1_0_delta("SQLite Alias", db=db2)
        assert sql_hit is not None
        assert sql_hit.name == "Surprise Attack"
        assert sql_hit.summary == "Loaded from SQLite patch_1_0_deltas table."
        assert get_1_0_rename_map(db=db2) == {"blind i": "Surprise Attack"}


def test_inspector_and_search_1_0_delta_wiring(ks: KnowledgeService) -> None:
    # Gem inspector: existing changed gem, renamed 1.0 name, removed 1.0 support, brand-new 1.0 gem
    spark = ks.inspect_gem("Spark")
    assert spark.patch_1_0_delta is not None and spark.patch_1_0_delta.name == "Spark"

    sa = ks.inspect_gem("Surprise Attack")
    assert sa.name == "Surprise Attack"
    assert sa.patch_1_0_delta is not None and sa.patch_1_0_delta.renamed_from == "Blind I"

    fw = ks.inspect_gem("Find Weakness")
    assert fw.name == "Find Weakness"
    assert fw.patch_1_0_delta is not None and fw.patch_1_0_delta.renamed_from == "Ambush"

    pm = ks.inspect_gem("Projected Mirage")
    assert pm.name == "Projected Mirage"
    assert pm.patch_1_0_delta is not None and pm.patch_1_0_delta.renamed_from == "Mirage Archer"

    cyclone = ks.inspect_gem("Cyclone")
    assert cyclone.name == "Cyclone"
    assert cyclone.gem_kind == "active"
    assert cyclone.patch_1_0_delta is not None and cyclone.patch_1_0_delta.patch == "1.0.1"
    assert "~28%" in cyclone.patch_1_0_delta.details[0]

    ele_pen = ks.inspect_gem("Elemental Penetration")
    assert ele_pen.name == "Elemental Penetration"
    assert ele_pen.gem_kind == "support"
    assert ele_pen.patch_1_0_delta is not None and ele_pen.patch_1_0_delta.change_type == "added"

    bleed = ks.inspect_gem("Bleed I")
    assert bleed.patch_1_0_delta is not None and bleed.patch_1_0_delta.change_type == "removed"
    assert bleed.warning is not None and "REMOVED" in bleed.warning

    # Unique inspector: changed, untouched, renamed, brand-new
    dome = ks.inspect_unique("The Brass Dome")
    assert dome.patch_1_0_delta is not None and "-10 to -5%" in dome.patch_1_0_delta.summary

    astra = ks.inspect_unique("Astramentis")
    assert astra.patch_1_0_delta is None

    tenet = ks.inspect_unique("Molten Tenet")
    assert tenet.name == "Molten Tenet"
    assert tenet.patch_1_0_delta is not None
    assert tenet.patch_1_0_delta.renamed_from == "Infernoclasp"

    abyssus = ks.inspect_unique("Abyssus")
    assert abyssus.name == "Abyssus"
    assert abyssus.patch_1_0_delta is not None and abyssus.patch_1_0_delta.change_type == "added"

    # Base item inspector: changed class, renamed base, split shield, new weapon class
    wand = ks.inspect_base_item("Dueling Wand")
    assert wand.patch_1_0_delta is not None and wand.patch_1_0_delta.name == "Caster Wands"

    bladed = ks.inspect_base_item("Bladed Spear")
    assert bladed.found is True and bladed.name == "Bladed Spear"
    assert bladed.patch_1_0_delta is not None
    assert bladed.patch_1_0_delta.renamed_from == "Sword Spear"

    targes = ks.inspect_base_item("Targes")
    assert targes.found is True and targes.item_class == "Targes"
    assert targes.patch_1_0_delta is not None and "Parry" in targes.patch_1_0_delta.summary

    daggers = ks.inspect_base_item("Daggers")
    assert daggers.found is True and daggers.patch_1_0_delta is not None
    assert daggers.patch_1_0_delta.change_type == "added"

    # Augment inspector: changed, renamed, brand-new
    iron = next(a for a in ks.inspect_augment("Iron Rune") if a.name == "Iron Rune")
    assert iron.patch_1_0_delta is not None and "60%" in iron.patch_1_0_delta.summary

    lib = ks.inspect_augment("Rune of Liberation")
    assert lib and lib[0].name == "Rune of Liberation"
    assert lib[0].patch_1_0_delta is not None
    assert lib[0].patch_1_0_delta.renamed_from == "Rune of Acrobatics"

    vizoma = ks.inspect_augment("Soul Core of Vizoma")
    assert vizoma and vizoma[0].name == "Soul Core of Vizoma"
    assert vizoma[0].patch_1_0_delta is not None

    # Ascendancy inspector: reworked + new + class-level
    if ks.list_ascendancies():
        bm = ks.inspect_ascendancy("Blood Mage")
        assert getattr(bm, "patch_1_0_delta", None) is not None
        assert bm.patch_1_0_delta.name == "Blood Mage"  # type: ignore[attr-defined]

        duelist = ks.inspect_ascendancy("Duelist")
        assert {d.name for d in duelist.patch_1_0_deltas} == {  # type: ignore[attr-defined]
            "The Knight",
            "The Master at Arms",
        }

    # KnowledgeService.search: explicit category, brand-new 1.0 entities, and ranking preservation
    delta_only = ks.search("Brass Dome", category="patch_delta", limit=5)
    assert delta_only and all(r.kind == "patch_delta" for r in delta_only)
    assert delta_only[0].title == "The Brass Dome"

    wd_hits = ks.search("Withering Disintegration", limit=5)
    assert wd_hits and any(
        r.kind == "patch_delta" and r.title == "Withering Disintegration" for r in wd_hits
    )

    sa_hits = ks.search("Surprise Attack", limit=5)
    assert sa_hits and any(r.kind == "gem" and r.title == "Surprise Attack" for r in sa_hits)
    assert any(r.kind == "patch_delta" and r.title == "Surprise Attack" for r in sa_hits)

    cjk_hits = ks.search("凋零瓦解", limit=5)
    assert cjk_hits and any(r.title == "Withering Disintegration" for r in cjk_hits)

    # Existing entity records also carry compact patch_1_0_delta metadata
    dome_search = ks.search("The Brass Dome", category="unique", limit=3)
    assert dome_search and dome_search[0].kind == "unique"
    assert dome_search[0].metadata["patch_1_0_delta"]["change_type"] == "nerfed"


def test_dec_8_post_683_unique_renames_additions_and_exact_wording(
    ks: KnowledgeService,
) -> None:
    """Verify Dec 8 post/683 unique renames, additions, and exact ascendancy/support wording."""
    candle = lookup_1_0_delta("Candlemaker", "unique")
    assert candle is not None and "Candlemaker's Incinerate" in candle.summary
    assert any("Fire Infusion" in d for d in candle.details)

    lorrata = lookup_1_0_delta("The Splinter of Lorrata", "unique")
    assert lorrata is not None and lorrata.id == "unique:splinter_of_lorrata"
    assert "Necrotic" in lorrata.summary

    veno = lookup_1_0_delta("Venopuncture", "unique")
    assert veno is not None
    assert "Bleeding Enemies you Kill with Hits Shatter" in veno.summary

    struggle = lookup_1_0_delta("Strugglescream", "unique")
    assert struggle is not None and "Corrupted into a Rare" in struggle.summary

    # Aerisvane's Wings -> Pledge of Absolution (resolves via BOTH old and new names!)
    pledge = lookup_1_0_delta("Pledge of Absolution", "unique")
    assert pledge is not None and pledge.renamed_from == "Aerisvane's Wings"
    assert lookup_1_0_delta("Aerisvane's Wings", "unique") == pledge

    # Runeforged Lace Hood -> Runemastered Lace Hood (lost 30-50% Ignite Mag)
    hood = lookup_1_0_delta("Runemastered Lace Hood", "base_item")
    assert hood is not None and hood.renamed_from == "Runeforged Lace Hood"
    assert "30-50% increased Ignite Magnitude" in hood.summary
    assert lookup_1_0_delta("Runeforged Lace Hood", "base_item") == hood

    # 4 revised new 1.0 Uniques resolve cleanly by canonical name AND Dec 7 alias
    for new_name, old_alias in (
        ("Benevolence", "Keepers' Oblation"),
        ("Graveturn Bell", "Dead Ringer"),
        ("Sable Edge", "Rod of Enervation"),
        ("Vile Communion", "Feast of Entropy"),
    ):
        hit = lookup_1_0_delta(new_name, "unique")
        assert hit is not None and hit.change_type == "added", f"Missing unique: {new_name}"
        assert lookup_1_0_delta(old_alias, "unique") == hit

    # Arakaali's Lust 40% cap bugfix + Disciple of Varashta L3370 augment bugfix
    arakaali = lookup_1_0_delta("Arakaali's Lust", "support_gem")
    assert arakaali is not None and "40%" in arakaali.summary and "320%" in arakaali.summary

    varashta = lookup_1_0_delta("Disciple of Varashta", "ascendancy")
    assert varashta is not None and "Instruments of Power" in varashta.summary
    assert any("augments socketed" in d.lower() for d in varashta.details)

    # Exact Invoker Unbound Avatar wording + Shadow 2nd ascendancy = The Infiltrator (zero Prowler)
    invoker = lookup_1_0_delta("Invoker", "ascendancy")
    assert invoker is not None and "50% more Elemental Damage" in invoker.summary
    assert "no longer grants more chance or buildup" in " ".join(invoker.details)
    assert lookup_1_0_delta("The Infiltrator", "ascendancy") is not None
    assert lookup_1_0_delta("Prowler", "ascendancy") is None
    raw_json = get_patch_1_0_deltas_path().read_text(encoding="utf-8")
    assert "prowler" not in raw_json.lower()
    assert "crystalline potential" not in raw_json.lower()

    # Live KnowledgeService inspection resolves Candlemaker, Splinter of Lorrata & Pledge cleanly
    insp_candle = ks.inspect_unique("Candlemaker")
    assert insp_candle.patch_1_0_delta is not None
    assert "Candlemaker's Incinerate" in insp_candle.patch_1_0_delta.summary
    insp_pledge = ks.inspect_unique("Pledge of Absolution")
    assert insp_pledge.patch_1_0_delta is not None
    assert insp_pledge.patch_1_0_delta.renamed_from == "Aerisvane's Wings"


def test_patch_1_0_crafting_deltas_forgemarks_fluxes_traps_and_hotfix7() -> None:
    fm = lookup_1_0_delta("Forgemarks", "augment")
    assert fm is not None and fm.change_type == "added"
    assert lookup_1_0_delta("Sovereign Iron", "augment") == fm
    assert lookup_1_0_delta("Raw Bloodstone", "augment") == fm
    assert "Forgemaster's Bench" in fm.summary

    bm = lookup_1_0_delta("Bloodmarks", "augment")
    assert bm is not None and bm.change_type == "added"
    assert lookup_1_0_delta("Bloodvial of Komaki", "augment") == bm
    assert "65" in bm.summary

    flux = lookup_1_0_delta("Resistance Fluxes", "augment")
    assert flux is not None and lookup_1_0_delta("Void Flux", "augment") == flux
    assert "duplicate" in flux.summary.lower()

    sanct = lookup_1_0_delta("Omen of Sanctification", "augment")
    assert sanct is not None and "78%" in sanct.summary and "122%" in sanct.summary

    chaotic = lookup_1_0_delta("Ritual Chaotic Omens", "augment")
    assert chaotic is not None and chaotic.change_type == "removed"
    assert lookup_1_0_delta("Omen of Chaotic Rarity", "augment") == chaotic

    traps = lookup_1_0_delta("Traps", "base_item")
    assert traps is not None and traps.change_type == "added"
    assert "2H Perfect Essences" in traps.summary

    assassin = lookup_1_0_delta("The Assassin", "ascendancy")
    assert assassin is not None and "Hotfix 7" in assassin.summary
    assert any("Prospero's Coins" in d for d in assassin.details)


def test_1_0_0c_entity_lookups_and_sources(ks: KnowledgeService) -> None:
    entries = [d for d in load_1_0_deltas() if d.patch == "1.0.0c"]
    assert len(entries) == 69
    for entry in entries:
        if entry.id == "unique:melting_maelstrom":
            assert entry.source_url == "https://pathofexile2.com/community/post/13417"
            assert "Hotfix 2" in entry.summary and "unblockable" in entry.summary
            assert "one Flask Effect" in entry.summary
        elif "Hotfix" in entry.source_section and entry.id.split(":")[1].startswith("ggg_"):
            assert entry.source_url.rsplit("/", 1)[1] in ("15301", "15409")
        else:
            assert entry.source_url == "https://pathofexile2.com/community/post/12865"
        latest = lookup_1_0_delta(entry.name, entry.entity_type, db=ks.db)
        assert latest == entry or (latest and latest.name == entry.name and latest.patch == "1.0.1")
        hits = ks.search(entry.name, category="patch_delta", limit=5)
        hit = next(hit for hit in hits if hit.id == entry.id)
        assert hit.patch == entry.patch and hit.summary.startswith(("1.0.0c:", "[1.0.0c "))


@pytest.mark.parametrize(
    ("topic", "rule"),
    [
        ("army", "50% more Army Power"),
        ("reforging", "Crimson Silver has been renamed to Sanguar Oil"),
        ("supplies", "Verisium Alloys from completing Maps while using Expedition Tablets"),
        ("missions", "Outlaw Convoy"),
        ("bloodmark", "30%, instead of 1%"),
        ("sevira", "/recheck_achievements"),
        ("maps", "Cabaret, Cloister, Colony, Domicile, Ghetto, Mausoleum"),
        ("campaign_bosses", "Lumerius' triple pulse slam"),
        ("atlas", "Unstable Breaches can now spawn alongside Breach Hives"),
        ("atlas_master", "Dam the River Atlas Master Option"),
        ("vulnerability", "-9,300 Total Armour"),
        ("minions", "Natural Order"),
        ("cascade", "Ruzhan's Brand"),
        ("poison", "Ambushing Hits inflict Poison"),
        ("igniferis", "This change affects existing items"),
        ("explosive_shot", "0-20% more Reload Speed"),
        ("perfect_draw", "Perfect Dash from Perfect Draw could not hit"),
        ("returning", "Returning Projectiles cannot be copied"),
        ("infusions", "at maximum Infusions"),
        ("warcries", "including triggered attacks"),
        ("ascendancy", "starting point cleared"),
        ("passives", "Passive Skill Tree reset"),
        ("reshaping", "Socket count will be reduced to 2"),
        ("skill_timing", "half the attack speed"),
        ("shroud", "damaging ailments has been removed"),
        ("supports", "neither melee nor projectile"),
        ("attacks", "Blazing Glare"),
        ("skill_display", "purely a descriptive change"),
        ("bosses", "quest version"),
        ("areas", "Raucous Menagerie"),
        ("uniques", "Thunderstep Unique Boots from dropping"),
        ("coins", "Intricate Sigils"),
        ("jewel", "Bleed Duration on You"),
        ("crafting", "Martial Weapons could not be used on Traps"),
        ("quests", "Medallion, Goddess of Justice"),
        ("coop", "async trades by Player 2"),
        ("interface", "Y/TRIANGLE"),
        ("stability", "4 instance crashes"),
    ],
)
def test_1_0_0c_mechanic_rules(ks: KnowledgeService, topic: str, rule: str) -> None:
    slug = f"patch_1_0_0c_{topic}"
    fact = ks.explain_mechanic(slug).facts[0]
    assert fact.slug == slug and fact.changed_in_patch == "1.0.0c"
    assert PATCH_1_0C_SOURCE_URL in fact.source_ref
    assert rule in fact.poe2_live_rule
    if topic == "stability":
        assert "https://pathofexile2.com/community/post/13080" in fact.source_ref
        assert "Fixed an instance crash introduced in 1.0.0c." in fact.poe2_live_rule
        assert "1.0.0c Hotfix 2 fixed two instance crashes" in fact.poe2_live_rule
        assert "https://pathofexile2.com/community/post/13854" in fact.source_ref
        assert "1.0.0c Hotfix 3" in fact.poe2_live_rule
        assert (
            "texture unloading" in fact.poe2_live_rule
            and "Restart the client" in fact.poe2_live_rule
        )
    if topic in {"bosses", "uniques", "stability"}:
        assert PATCH_1_0C_HOTFIX_2_SOURCE_URL in fact.source_ref
    if topic == "bosses":
        assert "damage The Vermin Lord too early" in fact.poe2_live_rule
    if topic == "uniques":
        assert (
            "Melting Maelstrom" in fact.poe2_live_rule
            and "can no longer be blocked" in fact.poe2_live_rule
        )


@pytest.mark.parametrize(
    ("old", "new", "zh"),
    [
        ("Crimson Copper", "Sanguar Resin", "腥红铜锭"),
        ("Crimson Leather", "Sanguar Thread", "腥紅皮革"),
        ("Crimson Silver", "Sanguar Oil", "赤红之银"),
    ],
)
def test_1_0_0c_renames_preserve_crafts_and_heal_filters(
    ks: KnowledgeService, old: str, new: str, zh: str
) -> None:
    assert ks.db.query_one("SELECT id FROM base_items WHERE name = ?", (old,)) is None
    with ModPoolEngine() as engine:
        lever = engine.resolve_lever(new)
        assert lever == engine.resolve_lever(old) == engine.resolve_lever(zh)
        assert lever.name == new and lever.max_item_level == 35
    assert lookup_1_0_delta(zh, "augment", db=ks.db) == lookup_1_0_delta(new, "augment")
    row = ks.db.query_one(
        "SELECT zh_names FROM knowledge_cjk_fts WHERE title=? AND doc_type='patch_delta'", (new,)
    )
    assert zh in row[0]
    index = get_filter_gamedata_index()
    result = heal_filter_text(f'Show\n    BaseType == "{old}"\n', index=index)
    assert f'"{new}"' in result.healed_text and old not in result.healed_text


def test_1_0_0c_gem_quality_unique_mods_and_desert_adept(ks: KnowledgeService) -> None:
    assert ks.inspect_gem("Blazing Glare", include_unobtainable=True).crit_chance == 7
    for name, expected in [
        ("Explosive Shot", "more Reload Speed (%): +20"),
        ("Perfect Draw", "increased Cooldown Recovery Rate (%): +20"),
        ("Warmth", "increased speed of Recoup Effects (%): +10"),
    ]:
        gem = ks.inspect_gem(name, include_unobtainable=True)
        [effect] = gem.quality_20_effects
        assert expected in effect
    assert ks.inspect_gem("Exsanguinate").req_weights["int"] == 0
    mods = ks.inspect_unique("Atsak's Sight").explicits
    assert "Ambushing Hits inflict Poison" in mods and "Critical Hits Poison the enemy" not in mods
    stats = ks.db.query_one("SELECT stats_json FROM atlas_nodes WHERE name = 'Desert Adept'")[0]
    assert "15% increased chance to have an Additional Rare Monster" in stats
    assert "20% increased chance of Monster Modifiers" in stats
    assert "doubled Effectiveness" not in stats and "Toughness" not in stats
    assert "30% increased chance to be Perfect Essences" in stats


@pytest.mark.parametrize(
    ("skill", "support"),
    [
        ("Living Bomb", "Spell Cascade"),
        ("Untether", "Spell Cascade"),
        ("Ruzhan, the Blazing Sword", "Spell Cascade"),
        ("Blades of the Blackguard", "Magnified Area I"),
        ("Sand of the Dunes", "Sandstorm"),
        ("Sand of the Dunes", "Eroding Sands"),
    ],
)
def test_1_0_0c_support_pairs(ks: KnowledgeService, skill: str, support: str) -> None:
    forward = ks.match_supports_for_skill(skill, include_unobtainable=True)
    assert support in {row.name for row in forward.supports}
    reverse = ks.match_skills_for_support(support, include_unobtainable=True)
    assert skill in {row.name for row in reverse.skills}
