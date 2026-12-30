# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for official GGG PoE2 1.0.0 Item Filter Information (`news/1420`) integration."""

from __future__ import annotations

import json
import sqlite3
import sys

import pytest

from poe2brain.config import BUNDLED_DATA_DIR, REPO_ROOT, get_gamedata_db_path
from poe2brain.filters.grammar import (
    REMOVED_1_0_ITEMS,
    RENAMED_1_0_BASETYPES,
    RENAMED_1_0_SUPPORT_GEMS,
    SHIELD_1_0_CLASS_MAP,
    get_filter_gamedata_index,
)
from poe2brain.filters.neversink import heal_filter_text
from poe2brain.filters.validator import FilterValidator
from poe2brain.knowledge.service import KnowledgeService

SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from gamedata.filter_1_0_parsers import (  # noqa: E402
    FILTER_1_0_MANIFEST_FILENAME,
    parse_news_1420_payload,
)


@pytest.fixture(scope="module")
def ks() -> KnowledgeService:
    return KnowledgeService()


def test_parse_news_1420_payload_unit() -> None:
    synthetic = {
        "data": {
            "createTime": "2026-12-11T00:21:42+00:00",
            "content": [
                {"type": "heading", "content": [{"type": "text", "text": "Item Class Changes"}]},
                {"type": "paragraph", "content": [{"type": "text", "text": "Item Class: Targes"}]},
                {"type": "paragraph", "content": [{"type": "text", "text": "Hardwood Targe"}]},
                {"type": "heading", "content": [{"type": "text", "text": "New Items"}]},
                {"type": "paragraph", "content": [{"type": "text", "text": "Item class: Coin"}]},
                {"type": "paragraph", "content": [{"type": "text", "text": "Prospero's Coin"}]},
                {
                    "type": "paragraph",
                    "content": [{"type": "text", "text": "Item class: Skill Gems"}],
                },
                {"type": "paragraph", "content": [{"type": "text", "text": "Soul Extraction"}]},
                {"type": "heading", "content": [{"type": "text", "text": "Renamed Items"}]},
                {
                    "type": "paragraph",
                    "content": [
                        {
                            "type": "text",
                            "text": '"Ancient Greatblade" renamed to "Chieftain Sword"',
                        }
                    ],
                },
                {
                    "type": "paragraph",
                    "content": [
                        {
                            "type": "text",
                            "text": '"Flamepierce" renamed to "Innocence\'s Ambition"',
                        }
                    ],
                },
                {"type": "heading", "content": [{"type": "text", "text": "Removed Items"}]},
                {"type": "paragraph", "content": [{"type": "text", "text": "Marching Mace"}]},
                {
                    "type": "heading",
                    "content": [{"type": "text", "text": "Build Guide Information"}],
                },
                {
                    "type": "paragraph",
                    "content": [
                        {
                            "type": "text",
                            "text": "Metadata/Items/Gems/SkillGemSoulExtraction",
                        }
                    ],
                },
            ],
        }
    }
    parsed = parse_news_1420_payload(synthetic)
    assert parsed["shield_class_split"] == {"Targes": ["Hardwood Targe"]}
    assert parsed["new_items_by_class"]["Coin"] == ["Prospero's Coin"]
    assert parsed["renamed_items"][0] == {
        "old": "Ancient Greatblade",
        "new": "Chieftain Sword",
        "kind": "base_or_augment",
        "filter_class": "Two Hand Swords",
    }
    assert parsed["renamed_items"][1] == {
        "old": "Flamepierce",
        "new": "Innocence's Ambition",
        "kind": "gem",
    }
    assert parsed["removed_items"] == ["Marching Mace"]
    assert parsed["gem_metadata_map"] == {
        "Metadata/Items/Gems/SkillGemSoulExtraction": "Soul Extraction"
    }


def test_bundled_filter_1_0_manifest_invariants() -> None:
    path = BUNDLED_DATA_DIR / FILTER_1_0_MANIFEST_FILENAME
    assert path.is_file(), f"Missing {path}"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    assert manifest["patch"] == "1.0.0"
    assert sum(len(v) for v in manifest["shield_class_split"].values()) == 47
    assert len(manifest["new_items_by_class"]) == 32
    assert sum(len(v) for v in manifest["new_items_by_class"].values()) == 399
    assert len(manifest["renamed_items"]) == 54
    assert len(manifest["removed_items"]) == 92
    assert len(manifest["gem_metadata_ids"]) == 149
    assert len(manifest["gem_metadata_map"]) >= 140


def test_sqlite_gamedata_and_metadata_id_integration(ks: KnowledgeService) -> None:
    conn = sqlite3.connect(get_gamedata_db_path())
    try:
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
    finally:
        conn.close()

    if meta.get("source_pipeline") == "direct-datc64":
        assert meta["client_version"] == "1.0.0.5"
        assert int(meta["base_items_count"]) >= 5000
        assert int(meta["augments_count"]) >= 315
        assert int(meta["crafting_levers_count"]) >= 315
        assert int(meta["gems_count"]) >= 1300
    else:
        assert int(meta["filter_1_0_shields_reclassified_count"]) == 47
        assert int(meta["filter_1_0_bases_promoted_live_count"]) >= 60
        assert int(meta["filter_1_0_bases_marked_removed_count"]) >= 85
        assert int(meta["filter_1_0_bases_supplemented_count"]) >= 90
        assert int(meta["filter_1_0_augments_supplemented_count"]) == 12
        assert int(meta["filter_1_0_levers_supplemented_count"]) == 12
        assert int(meta["filter_1_0_gems_metadata_linked_count"]) >= 60
        assert int(meta["filter_1_0_gems_supplemented_count"]) >= 75

    # Shield 3-way split in base_items
    assert ks.inspect_base_item("Splintered Tower Shield").item_class == "Tower Shield"
    assert ks.inspect_base_item("Hardwood Targe").item_class == "Targe"
    assert ks.inspect_base_item("Blazon Crest Shield").item_class == "Crest Shield"

    # Promoted dormant RePoE2 bases + brand-new 1.0.0 bases + renamed bases
    for nm, expected_class in (
        ("Goliath Greathelm", "Helmet"),
        ("Greatbow", "Bow"),
        ("Kalguuran Shortsword", "One Hand Sword"),
        ("Montante", "Two Hand Sword"),
        ("Chieftain Sword", "Two Hand Sword"),
        ("Crescent Dagger", "Dagger"),
        ("Jaw Trap", "Trap"),
        ("Scarlet Pendant", "Amulet"),
        ("Loaded Belt", "Belt"),
        ("Sevira's First Signet", "Pinnacle Key"),
        ("Prospero's Coin", "Coin"),
    ):
        b = ks.inspect_base_item(nm)
        assert b.found is True, f"{nm} not found"
        assert b.is_live_poe2 is True, f"{nm} not live"
        assert b.item_class == expected_class, f"{nm}: {b.item_class} != {expected_class}"

    # Remaining 12 Conquerors currencies wired into crafting_levers
    con = sqlite3.connect(f"file:{get_gamedata_db_path()}?mode=ro", uri=True)
    try:
        levers = dict(
            con.execute(
                "SELECT name, category FROM crafting_levers "
                "WHERE name IN ('Sanguine Iron', 'Sovereign Iron', 'Bloodvial of Sevira', "
                "'Mark of Silas', 'Raw Bloodstone')"
            ).fetchall()
        )
    finally:
        con.close()
    assert levers["Sanguine Iron"] == "forgemark"
    assert levers["Sovereign Iron"] == "forgemark"
    assert levers["Bloodvial of Sevira"] == "bloodmark"
    assert levers["Mark of Silas"] == "currency"
    assert levers["Raw Bloodstone"] == "forgemark"

    # Official 1.0.0 Augments (11 Legacy + Soul Core of Vizoma + renames)
    for aug_name in (
        "Legacy of Seske's Spoon",
        "Legacy of Aegis Aurora",
        "Legacy of Eyes of the Runefather",
        "Rune of Liberation",
    ):
        hits = ks.inspect_augment(aug_name)
        assert hits and any(a.name == aug_name for a in hits), f"Missing augment: {aug_name}"

    # Official GGG Metadata/Items/Gems/... ID resolution + supplemented 1.0.0 gems
    vs = ks.inspect_gem("Metadata/Items/Gems/SkillGemViperStrike")
    assert vs.name == "Viper Strike"
    amp = ks.inspect_gem("Metadata/Items/Gems/SupportGemAmplification")
    assert amp.name == "Amplification"
    se = ks.inspect_gem("Metadata/Items/Gems/SkillGemSoulExtraction")
    assert se.name == "Soul Extraction"
    assert ks.inspect_gem("Eviscerate").gem_kind == "active"
    assert ks.inspect_gem("Armour Implosion").gem_kind == "support"


def test_filter_validator_and_healer_enforce_official_news_1420_rules() -> None:
    idx = get_filter_gamedata_index()
    assert len(SHIELD_1_0_CLASS_MAP) == 47
    assert len(REMOVED_1_0_ITEMS) == 92
    assert "Coin" in idx.valid_filter_classes
    assert "Prospero's Coin" in idx.live_poe2_basetypes
    assert "Coin" in idx.basetype_to_classes["Prospero's Coin"]
    assert "Sevira's First Signet" in idx.live_poe2_basetypes
    assert "Pinnacle Keys" in idx.basetype_to_classes["Sevira's First Signet"]
    assert "Sanguine Iron" in idx.live_poe2_basetypes
    assert "Legacy of Seske's Spoon" in idx.live_poe2_basetypes
    assert "Chieftain Sword" in idx.live_poe2_basetypes
    assert "Marching Mace" in idx.dormant_or_removed_basetypes
    assert "Marching Mace" not in idx.live_poe2_basetypes
    assert RENAMED_1_0_BASETYPES["ancient greatblade"] == "Chieftain Sword"
    assert RENAMED_1_0_BASETYPES["rune of acrobatics"] == "Rune of Liberation"
    assert RENAMED_1_0_SUPPORT_GEMS["galvanic shards"] == "Shockburst Shards"
    assert RENAMED_1_0_SUPPORT_GEMS["shockburst rounds"] == "Galvanic Rounds"
    assert RENAMED_1_0_SUPPORT_GEMS["flamepierce"] == "Innocence's Ambition"

    validator = FilterValidator(idx)

    # 1. Valid 1.0.0 filter using brand-new classes, currencies, augments, bases, and split shields
    valid_1_0_filter = """
Show
    Class == "Coin"
    BaseType == "Prospero's Coin"
    SetFontSize 45

Show
    Class == "Pinnacle Keys"
    BaseType == "Sevira's First Signet" "Sevira's Second Signet" "Sevira's Third Signet"
    SetFontSize 45

Show
    Class == "Stackable Currency"
    BaseType == "Sanguine Iron" "Sovereign Iron" "Bloodvial of Sevira" "Mark of Silas"
    SetFontSize 45

Show
    Class == "Augment"
    BaseType == "Legacy of Seske's Spoon" "Legacy of Eyes of the Runefather" "Rune of Liberation"
    SetFontSize 42

Show
    Class == "Two Hand Swords" "One Hand Swords" "Daggers" "Traps"
    BaseType == "Chieftain Sword" "Kalguuran Shortsword" "Crescent Dagger" "Jaw Trap"
    SetFontSize 38

Show
    Class == "Tower Shields" "Targes" "Crest Shields"
    BaseType == "Splintered Tower Shield" "Hardwood Targe" "Blazon Crest Shield"
    SetFontSize 36
"""
    rep_ok = validator.validate_text(valid_1_0_filter)
    assert rep_ok.valid is True, [d.model_dump() for d in rep_ok.diagnostics]
    assert rep_ok.error_count == 0

    # 2. Stale 0.5.5 filter with renamed bases/augments/gems & removed 1.0.0 bases -> healed
    stale_filter = """
Show
    Class == "Two Hand Swords"
    BaseType == "Ancient Greatblade"
    SetFontSize 40

Show
    Class == "Augment"
    BaseType == "Rune of Acrobatics" "Legacy of A Worthy Foe"
    SetFontSize 42

Show
    Class == "One Hand Maces"
    BaseType == "Marching Mace" "Lumen Mace"
    SetFontSize 36

Show
    Class == "Skill Gems"
    BaseType == "Galvanic Shards" "Shockburst Rounds"
    SetFontSize 40

Show
    Class == "Support Gems"
    BaseType == "Flamepierce" "Freezefork" "Projectile Deceleration II" "Living Lightning"
    SetFontSize 40
"""
    rep_stale = validator.validate_text(stale_filter)
    codes = {d.code for d in rep_stale.diagnostics}
    assert "renamed_1_0_basetype" in codes
    assert "dormant_or_removed_item" in codes
    assert "renamed_1_0_support_gem" in codes

    heal_rep = heal_filter_text(stale_filter, index=idx)
    healed_text = heal_rep.healed_text
    assert heal_rep.fixes_applied
    assert '"Chieftain Sword"' in healed_text
    assert '"Rune of Liberation"' in healed_text
    assert '"Legacy of Eyes of the Runefather"' in healed_text
    assert '"Marching Mace"' not in healed_text
    assert '"Lumen Mace"' in healed_text
    assert '"Shockburst Shards"' in healed_text
    assert '"Galvanic Rounds"' in healed_text
    assert '"Innocence\'s Ambition"' in healed_text
    assert '"Sin\'s Lament"' in healed_text
    assert '"Heavy Projectiles II"' in healed_text
    assert '"Living Lightning I"' in healed_text

    rep_healed = validator.validate_text(healed_text)
    assert rep_healed.valid is True, [d.model_dump() for d in rep_healed.diagnostics]
    assert rep_healed.error_count == 0
