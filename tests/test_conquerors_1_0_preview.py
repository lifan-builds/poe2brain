# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for PoE2 1.0.0 Conquerors of Wraeclast poe2db preview integration."""

from __future__ import annotations

import json
import sqlite3
import sys

import pytest

from poe2brain.config import BUNDLED_DATA_DIR, REPO_ROOT, get_gamedata_db_path
from poe2brain.crafting.pool_catalog import PoolCatalog
from poe2brain.filters.grammar import get_filter_gamedata_index
from poe2brain.knowledge.meta import MetaService
from poe2brain.knowledge.patch_deltas import lookup_1_0_delta
from poe2brain.knowledge.service import KnowledgeService

SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from gamedata.conquerors_parsers import (  # noqa: E402
    CONQUERORS_PREVIEW_FILENAME,
    parse_conquerors_html_bundle,
)


@pytest.fixture(scope="module")
def ks() -> KnowledgeService:
    return KnowledgeService()


def test_conquerors_html_parser_dedup_markup_and_cn_pairing() -> None:
    gems_us = """
    <div class="card"><h5 class="card-header">Conquerors of Wraeclast Gem /2</h5>
      <div class="row">
        <div class="col"><div class="d-flex"><div class="flex-grow-1">
          <div><a href="/us/Test_Slash">Test Slash</a></div>
          <div class="default">Attack</div>Legacy stub
        </div></div></div>
        <div class="col"><div class="d-flex"><div class="flex-grow-1">
          <div><a class="GemItem" href="Test_Slash">Test Slash</a></div>
          <div>Attack</div>
          <div>
            <div class="property">AoE, Melee, Physical</div>
            <div class="property">
              Copying the level of the Sword Slash gem this is socketed into
            </div>
            <div class="property">Tier: <span class="colourDefault">7</span></div>
            <div class="property">Level: <span class="colourDefault">13</span></div>
            <div class="property">Cost: <span class="colourDefault">14 Mana</span></div>
            <div class="property">Attack Damage: <span class="colourDefault">210%</span></div>
            <div class="requirements">Requires: Level 52, Dex 51, Str 51</div>
            <div class="requirements">Requires: Two Hand Sword</div>
            <div class="secDescrText">Cleave [Bleeding|Bleed] foes.</div>
            <div class="explicitMod">Deals 20% more damage to [Bleeding|Bleeding] enemies</div>
          </div>
        </div></div></div>
      </div>
    </div>
    """
    gems_cn = """
    <div class="card"><h5 class="card-header">Conquerors of Wraeclast Gem /2</h5>
      <div class="row">
        <div class="col"><div class="d-flex"><div class="flex-grow-1">
          <div><a href="/cn/Test_Slash">測試斬</a></div>
        </div></div></div>
        <div class="col"><div class="d-flex"><div class="flex-grow-1">
          <div><a href="Test_Slash">測試斬</a></div>
        </div></div></div>
      </div>
    </div>
    """
    uniques_us = """
    <div class="card"><h5 class="card-header">Conquerors of Wraeclast Unique /1</h5>
      <div class="row">
        <div class="col"><div class="d-flex"><div class="flex-grow-1">
          <div><a class="UniqueItem" href="Test_Blade">Test Blade</a> Vampiric Longsword</div>
          <div>
            <div class="property">Two Hand Sword</div>
            <div class="requirements">Requires: Level 42, 60 Str</div>
            <div class="implicitMod">Grants Skill: Level 19 Fangs of Testing</div>
            <div class="explicitMod">Gain 10% of Damage as Extra [Fire|Fire] Damage</div>
          </div>
        </div></div></div>
      </div>
    </div>
    """
    uniques_cn = """
    <div class="card"><h5 class="card-header">Conquerors of Wraeclast Unique /1</h5>
      <div class="row">
        <div class="col"><div class="d-flex"><div class="flex-grow-1">
          <div><a href="Test_Blade">測試之刃</a></div>
        </div></div></div>
      </div>
    </div>
    """
    items_us = """
    <div class="card"><h5 class="card-header">Conquerors of Wraeclast Item /1</h5>
      <div class="row">
        <div class="col"><div class="d-flex"><div class="flex-grow-1">
          <div><a class="CurrencyItem" href="Bloodvial_of_Test">Bloodvial of Test</a></div>
          <div>
            <div class="property">Stack Size: 20/20</div>
            <div class="property">Minimum Modifier Level: 65</div>
            <div class="explicitMod">
              Applies a [Bloodmark] in place of a suffix modifier of your choice
              on a Rare Weapon or Quiver
            </div>
          </div>
        </div></div></div>
      </div>
    </div>
    """
    items_cn = """
    <div class="card"><h5 class="card-header">Conquerors of Wraeclast Item /1</h5>
      <div class="row">
        <div class="col"><div class="d-flex"><div class="flex-grow-1">
          <div><a href="Bloodvial_of_Test">測試血瓶</a></div>
        </div></div></div>
      </div>
    </div>
    """
    parsed = parse_conquerors_html_bundle(
        gems_us_html=gems_us,
        gems_cn_html=gems_cn,
        uniques_us_html=uniques_us,
        uniques_cn_html=uniques_cn,
        items_us_html=items_us,
        items_cn_html=items_cn,
    )
    assert len(parsed["gems"]) == 1
    g = parsed["gems"][0]
    assert g["name"] == "Test Slash"
    assert g["gem_kind"] == "active"
    assert g["uncut_gem_tier"] == 7
    assert g["snapshot_level"] == 13
    assert g["mana_cost"] == 14
    assert g["attack_damage_pct"] == 210
    assert g["req_str"] == 51 and g["req_dex"] == 51
    assert "sword" in g["tags"]
    assert all(len(t) <= 22 for t in g["tags"])
    assert g["description"] == "Cleave Bleed foes."
    assert g["zh_tw"] == "測試斬"

    assert len(parsed["uniques"]) == 1
    u = parsed["uniques"][0]
    assert u["name"] == "Test Blade"
    assert u["base_type"] == "Vampiric Longsword"
    assert u["slot_category"] == "sword"
    assert u["req_level"] == 42
    assert u["granted_skills"] == [{"name": "Fangs of Testing", "level": 19}]
    assert u["zh_tw"] == "測試之刃"

    assert len(parsed["crafting_items"]) == 1
    it = parsed["crafting_items"][0]
    assert it["category"] == "bloodmark"
    assert it["min_mod_level_floor"] == 65
    assert it["omen_side_constraint"] == "suffix"
    assert it["target_classes"] == ["Weapon", "Quiver"]
    assert it["zh_tw"] == "測試血瓶"


def test_bundled_conquerors_preview_json_invariants() -> None:
    path = BUNDLED_DATA_DIR / CONQUERORS_PREVIEW_FILENAME
    assert path.is_file(), f"Missing {path}"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["patch"] == "1.0.0"
    assert data["league"] == "Conquerors of Wraeclast"
    assert len(data["gems"]) == 104
    assert len(data["uniques"]) == 20
    assert len(data["crafting_items"]) == 6
    for g in data["gems"]:
        assert g["description"].strip(), f"Missing description on {g['name']}"
        assert all(len(t) <= 22 for t in g["tags"]), f"Long tag on {g['name']}: {g['tags']}"
    for u in data["uniques"]:
        assert u["base_type"].strip(), f"Missing base_type on {u['name']}"
        assert u["slot_category"] != "unknown", f"Unknown slot on {u['name']}"
        assert u["explicits"], f"Missing explicits on {u['name']}"
    for it in data["crafting_items"]:
        assert it["target_classes"], f"Missing target_classes on {it['name']}"
        assert it["description"].strip()


def test_sqlite_meta_and_conquerors_inspectors(ks: KnowledgeService) -> None:
    conn = sqlite3.connect(get_gamedata_db_path())
    try:
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
    finally:
        conn.close()

    if meta.get("source_pipeline") == "direct-datc64":
        assert meta["client_version"] == "1.0.0.2"
        assert int(meta["gems_count"]) >= 1300
        assert int(meta["uniques_count"]) >= 530
        assert int(meta["crafting_levers_count"]) >= 310
        assert int(meta["granted_skills_count"]) >= 1100
    else:
        assert int(meta["conquerors_preview_gems_supplemented_count"]) == 100
        assert int(meta["conquerors_preview_uniques_supplemented_count"]) == 20
        assert int(meta["conquerors_preview_levers_supplemented_count"]) == 6
        assert int(meta["conquerors_preview_granted_supplemented_count"]) >= 15

    # Active, spirit, support, and newly revealed gems + Chinese lookup
    wc = ks.inspect_gem("Worldcutter")
    assert wc.gem_kind == "active"
    assert wc.uncut_gem_tier == 11
    assert wc.req_str == 51 and wc.req_dex == 51
    assert wc.level_scaling
    if meta.get("source_pipeline") == "direct-datc64":
        assert wc.level_scaling[0].mana_cost == 20
    else:
        assert wc.level_scaling[0].attack_damage_pct == 282

    ap = ks.inspect_gem("Arcane Parry")
    assert ap.gem_kind == "spirit"
    assert ap.spirit_cost == 30

    bv = ks.inspect_gem("Blade Vortex")
    assert bv.gem_kind == "active"
    assert "area" in bv.tags and ("channelling" in bv.tags or "dagger" in bv.tags)

    guillotine = ks.inspect_gem("Guillotine")
    assert guillotine.cooldown == 10.0
    assert guillotine.patch_1_0_delta is not None
    assert guillotine.patch_1_0_delta.change_type == "added"

    shrapnel = ks.inspect_gem("Shrapnel Trap")
    assert "trap" in shrapnel.tags
    assert shrapnel.patch_1_0_delta is not None

    cyclone_zh = ks.inspect_gem("旋风斩")
    assert cyclone_zh.name == "Cyclone"
    assert cyclone_zh.uncut_gem_tier == 7

    ek_zh = ks.inspect_gem("虚空匕首")
    assert ek_zh.name == "Ethereal Knives"

    # Conquerors uniques + Molten Tenet official 1.0.0 stats + Chinese lookup
    abyssus = ks.inspect_unique("Abyssus")
    assert abyssus.base_type == "Goliath Greathelm"
    assert abyssus.slot_category == "helmet"
    assert abyssus.req_level == 58
    assert any("Rage" in line for line in abyssus.explicits)
    assert abyssus.patch_1_0_delta is not None
    assert "Goliath Greathelm" in abyssus.patch_1_0_delta.summary

    abyssus_zh = ks.inspect_unique("深渊之唤")
    assert abyssus_zh.name == "Abyssus"

    windripper_zh = ks.inspect_unique("裂风")
    assert windripper_zh.name == "Windripper"
    assert windripper_zh.base_type == "Greatbow"

    tenet = ks.inspect_unique("Molten Tenet")
    assert tenet.base_type == "Plate Belt"
    assert tenet.req_level == 24
    assert any("+(10-20) to Strength" in line for line in tenet.explicits)
    assert any("Armour also applies to Fire Damage" in line for line in tenet.explicits)
    assert tenet.patch_1_0_delta is not None
    assert tenet.patch_1_0_delta.renamed_from == "Infernoclasp"

    # Patch 1.0 deltas enriched (no 1-line stubs left for Conquerors uniques/gems)
    agnar_delta = lookup_1_0_delta("Agnar", entity_type="unique")
    assert agnar_delta is not None and "Vampiric Longsword" in agnar_delta.summary
    assert len(agnar_delta.details) >= 4


def test_conquerors_crafting_levers_mechanics_granted_and_filter_index(
    ks: KnowledgeService,
) -> None:
    catalog = PoolCatalog(get_gamedata_db_path())
    try:
        scarlet = catalog.resolve_lever("Scarlet Hide")
        assert scarlet.category == "forgemark"
        assert scarlet.max_item_level == 64
        assert "Belt" in scarlet.target_classes and "Body Armour" in scarlet.target_classes

        crimson = catalog.resolve_lever("Crimson Iron")
        assert crimson.category == "forgemark"
        assert crimson.max_item_level == 64
        assert crimson.target_classes == ("Weapon", "Quiver")

        vermilion = catalog.resolve_lever("Vermilion Gold")
        assert vermilion.category == "forgemark"
        assert vermilion.max_item_level == 64
        assert vermilion.target_classes == ("Amulet", "Ring")

        komaki = catalog.resolve_lever("Bloodvial of Komaki")
        assert komaki.category == "bloodmark"
        assert komaki.min_mod_level_floor == 65
        assert komaki.omen_side_constraint is not None
        assert komaki.omen_side_constraint.value == "suffix"
        assert komaki.target_classes == ("Weapon",)

        eldra = catalog.resolve_lever("Bloodvial of Eldra")
        assert eldra.category == "bloodmark"
        assert eldra.min_mod_level_floor == 65

        rithva = catalog.resolve_lever("Bloodvial of Rithva")
        assert rithva.category == "bloodmark"
        assert rithva.min_mod_level_floor == 65
        assert rithva.target_classes == ("Amulet", "Ring")
    finally:
        catalog.close()

    # Search in English and Chinese + mechanics explanation
    fm_hits = ks.search("Scarlet Hide", limit=5)
    assert fm_hits and any(r.title == "Scarlet Hide" for r in fm_hits)

    zh_fm = ks.search("鲜红皮革", limit=5)
    assert zh_fm and any(r.title == "Scarlet Hide" for r in zh_fm)

    zh_bv = ks.search("科马凯的血瓶", limit=5)
    assert zh_bv and any(r.title == "Bloodvial of Komaki" for r in zh_bv)

    expl = ks.explain_mechanic("Forgemark")
    assert expl.facts and any(
        f.slug == "conquerors_forgemarks_and_bloodmarks" for f in expl.facts
    )

    # Filter gamedata index recognizes all 6 crafting currencies and Conquerors uniques
    fidx = get_filter_gamedata_index()
    for currency in (
        "Scarlet Hide",
        "Crimson Iron",
        "Vermilion Gold",
        "Bloodvial of Komaki",
        "Bloodvial of Eldra",
        "Bloodvial of Rithva",
    ):
        assert currency in fidx.live_poe2_basetypes, f"{currency} missing from filter live_bases"
        assert "Stackable Currency" in fidx.basetype_to_classes[currency]
    assert "Abyssus" in fidx.uniques_by_basetype.get("Goliath Greathelm", ())

    # MetaService loads unique-granted 1.0.0 skills cleanly as list[str] constant_stats
    ms = MetaService()
    g_index = ms._load_granted_skill_index()
    assert "fangs of agnar" in g_index
    assert isinstance(g_index["fangs of agnar"].constant_stats, list)
    assert any("Agnar" in s for s in g_index["fangs of agnar"].constant_stats)
    assert "perfect squall" in g_index
