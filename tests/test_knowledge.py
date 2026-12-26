# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from poe2brain.config import POE2_PATCH
from poe2brain.knowledge import (
    GAMEDATA_TABLES,
    GamedataDB,
    KnowledgeService,
    MetaService,
    sanitize_fts5_query,
)
from poe2brain.models.knowledge import (
    BaseItemSummary,
    GemSummary,
    KnowledgeRecord,
    UniqueSummary,
)


@pytest.fixture(scope="module")
def service() -> KnowledgeService:
    return KnowledgeService()


def test_gamedata_db_readonly_and_health(service: KnowledgeService) -> None:
    health = service.health_check()
    assert health.is_healthy is True
    assert health.patch == POE2_PATCH
    assert health.patch != "unknown"
    assert health.client_version == "1.0.0.5"
    for table in GAMEDATA_TABLES:
        assert health.table_counts[table] > 0

    assert health.table_counts["mechanics_facts"] >= 49
    assert health.table_counts["keywords"] >= 700
    assert health.table_counts["gems"] >= 1300
    assert health.table_counts["uniques"] >= 400
    assert health.table_counts["base_items"] >= 4000
    assert health.table_counts["augments"] >= 300
    assert health.table_counts["crafting_levers"] >= 290
    assert health.table_counts["runeforge_recipes"] >= 800

    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        service.db.connection.execute("CREATE TABLE forbidden_write (id INTEGER)")


def test_gamedata_db_auto_sync_when_missing(tmp_path: Path) -> None:
    target_db = tmp_path / "poe2_test.sqlite"
    fake_sync = tmp_path / "fake_sync.py"
    fake_sync.write_text(
        "import argparse, sqlite3\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('--out', required=True)\n"
        "args = p.parse_args()\n"
        "conn = sqlite3.connect(args.out)\n"
        "conn.execute('CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)')\n"
        "conn.execute(\"INSERT INTO meta VALUES ('patch', '1.0.0')\")\n"
        "conn.commit()\n"
        "conn.close()\n",
        encoding="utf-8",
    )

    with GamedataDB(target_db, auto_sync=True, sync_script=fake_sync) as db:
        assert target_db.is_file()
        assert db.get_meta()["patch"] == "1.0.0"

    missing_db = tmp_path / "missing.sqlite"
    with pytest.raises(FileNotFoundError):
        GamedataDB(missing_db, auto_sync=False).connect()


@pytest.mark.parametrize(
    "tricky_query",
    [
        "+5 to Level",
        "+5 lightning",
        "100% Chaos",
        "block 75%",
        "Chaos Inoculation",
        "Omen's",
        "Rakiata's Flow",
        'AND OR NOT NEAR () : * ^ - % "',
        "armor defense homogenizing scepter jeweler's",
        "",
        "   ",
        "+++---%%%:::()\"'",
    ],
)
def test_fts5_special_character_safety(service: KnowledgeService, tricky_query: str) -> None:
    results = service.search(tricky_query, limit=8)
    assert isinstance(results, list)
    for rec in results:
        assert isinstance(rec, KnowledgeRecord)

    if any(ch.isalnum() for ch in tricky_query):
        assert sanitize_fts5_query(tricky_query) != ""
        assert len(results) > 0
    else:
        assert sanitize_fts5_query(tricky_query) == ""
        assert results == []


def test_search_across_categories_and_us_uk_spelling(service: KnowledgeService) -> None:
    plus_five = service.search("+5 lightning", limit=8)
    assert any("+5" in r.title and "Lightning" in r.title for r in plus_five)

    omen_hits = service.search("Omen's", limit=8)
    assert any("Omen" in r.title for r in omen_hits)

    us_homog = service.search("homogenizing omen", limit=6)
    uk_homog = service.search("homogenising omen", limit=6)
    assert any("Homogenising" in r.title for r in us_homog)
    assert any("Homogenising" in r.title for r in uk_homog)

    for cat, q, expected_kind in [
        ("mechanic_fact", "deflection", "mechanic_fact"),
        ("keyword", "Flammability", "keyword"),
        ("gem", "Spark", "gem"),
        ("unique", "Astramentis", "unique"),
        ("base_item", "Feathered Raiment", "base_item"),
        ("augment", "Iron Rune", "augment"),
        ("crafting_lever", "Omen of Whittling", "crafting_lever"),
        ("runeforge_recipe", "Runic Fork", "runeforge_recipe"),
    ]:
        hits = service.search(q, category=cat, limit=5)
        assert hits, f"Expected search hits for query={q!r} category={cat!r}"
        assert all(h.kind == expected_kind for h in hits)


def test_anti_hallucination_mechanics_explanations(service: KnowledgeService) -> None:
    conv = service.explain_mechanic("Damage Conversion")
    assert any(f.slug == "damage_conversion_two_step" for f in conv.facts)
    conv_fact = next(f for f in conv.facts if f.slug == "damage_conversion_two_step")
    assert "two-step" in conv_fact.poe2_live_rule.lower()
    assert "0%" in conv_fact.poe2_live_rule or "only" in conv_fact.poe2_live_rule.lower()
    assert conv_fact.formula_expr is not None
    assert conv.keywords

    block = service.explain_mechanic("block 75% cap")
    assert any(f.slug == "passive_block_cap_50_and_active_block" for f in block.facts)
    block_fact = next(f for f in block.facts if f.slug == "passive_block_cap_50_and_active_block")
    assert "50%" in block_fact.poe2_live_rule
    assert "75%" in block_fact.poe1_trap

    es = service.explain_mechanic("chaos damage energy shield bleed poison")
    assert any(f.slug == "energy_shield_chaos_2x_and_bleed_poison_bypass" for f in es.facts)
    es_fact = next(
        f for f in es.facts if f.slug == "energy_shield_chaos_2x_and_bleed_poison_bypass"
    )
    assert "twice" in es_fact.poe2_live_rule.lower() or "2" in (es_fact.formula_expr or "")
    assert "bleed" in es_fact.poe2_live_rule.lower() and "poison" in es_fact.poe2_live_rule.lower()

    gf = service.explain_mechanic("Grim Feast")
    assert any(f.slug == "grim_feast_minion_revival_rework" for f in gf.facts)
    gf_fact = next(f for f in gf.facts if f.slug == "grim_feast_minion_revival_rework")
    assert "minion" in gf_fact.poe2_live_rule.lower()

    sup = service.explain_mechanic("support gem limit lineage")
    slugs = {f.slug for f in sup.facts}
    assert "support_gems_0_3_tiered_freedom" in slugs or "lineage_supports_endgame" in slugs

    homog = service.explain_mechanic("Omen of Homogenising Exaltation")
    assert any(f.slug == "crafting_homogenising_and_recombinators_removed" for f in homog.facts)
    lever_hits = service.search("Omen of Homogenising Exaltation", category="crafting_lever")
    assert lever_hits
    assert lever_hits[0].metadata["is_active_drop_in_patch"] is False
    assert "REMOVED" in lever_hits[0].summary

    vertebrae = service.search("Preserved Vertebrae", category="crafting_lever")[0]
    assert vertebrae.metadata["is_active_drop_in_patch"] is False
    assert "[REMOVED/LEGACY]" in vertebrae.summary

    ci = service.explain_mechanic("CI")
    assert any(f.slug == "keystone_chaos_inoculation" for f in ci.facts)


def test_gem_lookup_reuses_live_name_and_alias_index(
    service: KnowledgeService, monkeypatch: pytest.MonkeyPatch
) -> None:
    from poe2brain.knowledge.inspectors import _gem_index

    _gem_index.cache_clear()
    queries = []
    original = GamedataDB.query_all

    def trace(db: GamedataDB, sql: str, *args: object) -> list[sqlite3.Row]:
        if "from gems" in sql.lower():
            queries.append(sql)
        return original(db, sql, *args)

    monkeypatch.setattr(GamedataDB, "query_all", trace)
    spark = service.inspect_gem("Spark", levels=[1])
    with GamedataDB(service.db.db_path) as db:
        from poe2brain.knowledge.inspectors import inspect_gem

        alias = inspect_gem(db, "sPaRkPlayer", levels=[20])
        assert alias.id == spark.id
        assert alias.recommended_supports == spark.recommended_supports
        assert [s.gem_level for s in alias.level_scaling] == [20]
        assert inspect_gem(db, "Pierce Support").name == "Pierce I"
        assert inspect_gem(db, "Martial Tempo").name == "Rapid Attacks I"
    assert len(queries) == 1


def test_patch_only_unique_separates_patch_notes_from_item_mods(service: KnowledgeService) -> None:
    unique = service.inspect_unique("Blue Tongue")
    assert unique.patch_1_0_delta is not None and unique.patch_1_0_delta.summary
    assert unique.explicits == unique.implicits == []
    assert unique.base_type is unique.item_class is unique.slot_category is None
    assert unique.drop_source is unique.req_level is unique.is_chanceable is None
    assert unique.has_variants is unique.is_live_poe2 is None
    renamed = service.inspect_unique("Pledge of Absolution")
    assert renamed.patch_1_0_delta is not None
    assert renamed.base_type == "Burnished Gauntlets"
    assert any("Decimating Strike" in mod for mod in renamed.explicits)
    assert renamed.patch_1_0_delta.renamed_from == "Aerisvane's Wings"
    assert "Decimating Strike" in renamed.patch_1_0_delta.summary


def test_inspect_gem_kinds_tiers_and_lineage(service: KnowledgeService) -> None:
    spark = service.inspect_gem("Spark")
    assert isinstance(spark, GemSummary)
    assert spark.gem_kind == "active"
    assert "spell" in spark.tags and "lightning" in spark.tags
    assert len(spark.recommended_supports) > 0

    grim = service.inspect_gem("Grim Feast")
    assert grim.gem_kind == "spirit"
    assert "minion" in grim.tags
    assert grim.spirit_energy_rule is not None
    assert grim.warning is not None and "MINION" in grim.warning.upper()

    coc = service.inspect_gem("Cast on Critical")
    assert coc.gem_kind == "meta"
    assert coc.spirit_energy_rule is not None and "Energy" in coc.spirit_energy_rule

    pierce = service.inspect_gem("Pierce")
    assert pierce.gem_kind == "support"
    assert pierce.support_tier == 1
    assert pierce.max_copies_per_char is None
    assert pierce.tier_variants == ["Pierce I", "Pierce II", "Pierce III"]
    assert len(pierce.compatible_gems) > 0

    rapid = service.inspect_gem("Martial Tempo")
    assert rapid.name == "Rapid Attacks I"
    assert rapid.gem_kind == "support"
    assert rapid.resolved_from == "Martial Tempo"

    rakiata = service.inspect_gem("Rakiata's Flow")
    assert rakiata.gem_kind == "lineage_support"
    assert rakiata.max_copies_per_char == 1
    assert "lineage" in rakiata.tags

    # Drop-disabled / removed / legacy Tier-0 support gems must never be marked live.
    for retired in (
        "Ferocity",
        "Bloodlust",
        "Commandment",
        "Overextend",
        "Ruthless",
        "Infernal Legion III",
        "Shock Conduction II",
        "Murderous Intent",
        "Lasting Ground",
        "Undermine",
        "Relentless Rage",
        "Flame Pillar",
    ):
        rows = service.db.query_all(
            "SELECT is_live_poe2, gem_kind FROM gems WHERE name = ?", (retired,)
        )
        assert rows and all(int(r["is_live_poe2"]) == 0 for r in rows), (
            f"{retired} must be non-live"
        )
        assert all(str(r["gem_kind"]) != "lineage_support" for r in rows)

    # Live Kalguuran white supports & Lineage supports remain live and properly classified.
    concussive = service.inspect_gem("Concussive Spells")
    assert concussive.gem_kind == "support"
    bhatair = service.inspect_gem("Bhatair's Vengeance")
    assert bhatair.gem_kind == "lineage_support"
    zarokh = service.inspect_gem("Zarokh's Revolt")
    assert zarokh.gem_kind == "lineage_support"


def test_inspect_base_item_live_poe1_trap_and_expert_prefix(service: KnowledgeService) -> None:
    wand_82 = service.inspect_base_item("Dueling Wand", ilvl=82)
    assert isinstance(wand_82, BaseItemSummary)
    assert wand_82.found is True
    assert wand_82.is_live_poe2 is True
    assert wand_82.poe2db_slug == "Wands"
    # PoE2 1.0 moved Wand +Level of Spell Skills from Suffix to Prefix (capped at +4, req ilvl 75)
    assert any("+4 to Level" in m.stat_text for m in wand_82.top_prefixes)
    assert all(m.display_tier == 1 and m.required_level <= 82 for m in wand_82.top_prefixes)

    wand_60 = service.inspect_base_item("Dueling Wand", ilvl=60)
    assert not any("+4 to Level" in m.stat_text for m in wand_60.top_prefixes)

    regalia = service.inspect_base_item("Vaal Regalia")
    assert regalia.found is False
    assert regalia.is_live_poe2 is False
    assert regalia.is_poe1_base_trap is True
    assert regalia.warning is not None and "POE1 BASE TRAP" in regalia.warning
    assert "Feathered Raiment" in regalia.suggested_bases
    assert len(regalia.top_prefixes) > 0

    vise = service.inspect_base_item("Stygian Vise")
    assert vise.found is False
    assert vise.is_poe1_base_trap is True
    assert vise.poe2db_slug == "Belts"
    assert len(vise.suggested_bases) > 0

    expert_bow = service.inspect_base_item("Expert Dualstring Bow")
    assert expert_bow.found is False
    assert expert_bow.is_live_poe2 is False
    assert expert_bow.is_stale_prefix_trap is True
    assert expert_bow.warning is not None and "Expert" in expert_bow.warning
    assert "Gemini Bow" in expert_bow.suggested_bases

    expert_wand = service.inspect_base_item("Expert Hexblaster Wand")
    assert expert_wand.found is False
    assert expert_wand.is_stale_prefix_trap is True
    assert "Dueling Wand" in expert_wand.suggested_bases

    # Word-boundary regression: "Orb of Scouring" must NOT match "ring" -> Rings!
    scour = service.inspect_base_item("Orb of Scouring")
    assert scour.found is False
    assert scour.is_live_poe2 is False
    assert scour.poe2db_slug is None
    assert scour.item_class != "Ring"
    assert scour.suggested_bases == []

    homog_item = service.inspect_base_item("Omen of Homogenising Exaltation")
    assert homog_item.is_live_poe2 is False
    assert homog_item.warning is not None


def test_inspect_unique_and_augment_and_runeforge(service: KnowledgeService) -> None:
    astra = service.inspect_unique("Astramentis")
    assert isinstance(astra, UniqueSummary)
    assert astra.name == "Astramentis"
    assert astra.base_type == "Stellar Amulet"
    assert astra.item_class == "Amulet"
    assert astra.is_live_poe2 is True
    assert any("Attributes" in line for line in astra.explicits)

    mageblood = service.inspect_unique("Mageblood")
    assert mageblood.has_variants is True
    assert not any(line.startswith("Has Alt Variant") for line in mageblood.explicits)
    assert not any(line.startswith("Selected Variant") for line in mageblood.explicits)

    iron_runes = service.inspect_augment("Iron Rune")
    assert iron_runes
    iron = next(a for a in iron_runes if a.name == "Iron Rune")
    assert iron.augment_type == "Rune"
    assert iron.is_socket_bound is False
    assert iron.can_overwrite_in_socket is True
    assert len(iron.slot_effects) > 0
    assert len(iron.shaman_bonded_effects) > 0

    atziri_core = service.inspect_augment("Atziri's Soul Core of Inoculation")
    assert atziri_core
    assert atziri_core[0].is_socket_bound is True
    assert atziri_core[0].can_overwrite_in_socket is False
    assert atziri_core[0].limit_count == 1

    idols = service.inspect_augment("Carved Cunning")
    assert idols and idols[0].augment_type == "Idol"
    assert idols[0].limit_id == "AncientAugment"
    assert idols[0].is_ancient_augment is True
    assert len(idols[0].shaman_bonded_effects) > 0

    ancient_augs = service.inspect_augment("远古增幅", limit=20)
    assert len(ancient_augs) == 16
    assert all(a.is_ancient_augment and a.limit_id == "AncientAugment" for a in ancient_augs)
    assert {a.augment_type for a in ancient_augs} == {"Abyssal Eye", "Idol", "Rune", "Soul Core"}
    splinters = service.inspect_augment("Ancient Rune of Splinters", limit=3)
    assert splinters and splinters[0].name == "Ancient Rune of Splinters"
    assert splinters[0].is_ancient_augment is False
    assert splinters[0].limit_id != "AncientAugment"

    glory = service.explain_mechanic("荣耀")
    assert any(f.slug == "glory_mechanic_and_pob2_limits" for f in glory.facts)
    bm = service.explain_mechanic("血法 Sanguimancy")
    assert any(f.slug == "blood_mage_free_sanguimancy_node" for f in bm.facts)

    fork_recipes = service.search_runeforge("Runic Fork")
    assert len(fork_recipes) >= 3
    assert all(r.output_item == "Runemastered Runic Fork" for r in fork_recipes)
    assert any("Projectiles" in imp for r in fork_recipes for imp in r.result_implicits)

    remnant_recipes = service.search_runeforge("Adaptive Alloy")
    assert remnant_recipes
    assert remnant_recipes[0].category == "kalguuran_remnant_recipe"
    assert remnant_recipes[0].output_item != "Adaptive"
    assert len(remnant_recipes[0].rune_sequence_ids) >= 3

    pchaos_remnants = service.search_runeforge("Perfect Chaos Orb")
    assert pchaos_remnants
    assert any(
        r.category == "kalguuran_remnant_recipe" and "Perfect Chaos Orb" in r.output_item
        for r in pchaos_remnants
    )


def test_search_classes_and_ascendancies_via_knowledge_service(service: KnowledgeService) -> None:
    assert MetaService is not None
    if not service.list_ascendancies():
        pytest.skip("PoB2 TreeData/0_5 not bootstrapped")

    for q_asc, expected_class in [
        ("Gemling Legionnaire", "Mercenary"),
        ("Martial Artist", "Monk"),
        ("Disciple of Varashta", "Sorceress"),
        ("Abyssal Lich", "Witch"),
        ("Spirit Walker", "Huntress"),
        ("Stormweaver", "Sorceress"),
    ]:
        hits = service.search(q_asc, limit=5)
        assert hits, f"Expected hits for {q_asc}"
        assert hits[0].kind == "ascendancy"
        assert hits[0].title == q_asc
        assert hits[0].category == expected_class

    notable_hits = service.search("Way of the Stonefist", category="ascendancy", limit=5)
    assert notable_hits and notable_hits[0].title == "Martial Artist"

    cls_hits = service.search("Sorceress", category="class", limit=5)
    assert cls_hits and cls_hits[0].kind == "class" and cls_hits[0].title == "Sorceress"
    assert set(cls_hits[0].metadata["ascendancies"]) == {
        "Stormweaver",
        "Chronomancer",
        "Disciple of Varashta",
    }


def test_knowledge_service_delegates_match_submodules_directly() -> None:
    from poe2brain.knowledge import inspectors, mechanics, service

    ks = service.KnowledgeService()
    assert ks.explain_mechanic("chaos inoculation") == mechanics.explain_mechanic(
        ks.db, "chaos inoculation"
    )
    assert ks.inspect_gem("Spark") == inspectors.inspect_gem(ks.db, "Spark")
    assert ks.inspect_base_item("Vaal Regalia") == inspectors.inspect_base_item(
        ks.db, "Vaal Regalia"
    )
    assert ks.inspect_unique("Headhunter") == inspectors.inspect_unique(ks.db, "Headhunter")
    assert ks.inspect_augment("Iron Rune", limit=3) == inspectors.inspect_augment(
        ks.db, "Iron Rune", limit=3
    )
    assert ks.search_runeforge("remnant", limit=3) == inspectors.search_runeforge(
        ks.db, "remnant", limit=3
    )


def test_knowledge_1_0_catalog_relic_tablet_and_day0_alignment() -> None:
    from poe2brain.knowledge import day0, meta_catalog, relic
    from poe2brain.knowledge.tablet import blueprints as tablet_bp
    from poe2brain.knowledge.tablet import data as tablet_data

    # All 27 ascendancies cataloged (10 native 1.0.0 classes); Duelist/Shadow are NOT trap classes
    assert len(meta_catalog._ASCENDANCY_PROFILES) == 27
    for asc in ("The Knight", "The Master at Arms", "The Assassin", "The Infiltrator"):
        assert asc in meta_catalog._ASCENDANCY_PROFILES
    for native_1_0 in (
        "duelist",
        "shadow",
        "assassin",
        "theassassin",
        "infiltrator",
        "theinfiltrator",
        "knight",
        "theknight",
        "masteratarms",
        "themasteratarms",
    ):
        assert native_1_0 not in meta_catalog.POE1_OR_UNRELEASED_TRAP_CLASSES
    for poe1_trap in ("trickster", "saboteur", "slayer", "gladiator", "champion", "scion"):
        assert poe1_trap in meta_catalog.POE1_OR_UNRELEASED_TRAP_CLASSES
    chayula = meta_catalog._ASCENDANCY_PROFILES["Acolyte of Chayula"]
    assert "volatility/inner turmoil removed" in str(chayula["summary"]).lower()
    assert "volatility" not in " ".join(chayula["archetypes"]).lower()

    # Relic planner & inspector surface Sekhemas 1.0 Ward (Runic Ward) -> Honour loss rule (A3)
    relic_plan = relic.plan_relics()
    plan_notes = " ".join(relic_plan.sekhema_notes)
    assert "Ward (Runic Ward" in plan_notes and "Honour loss" in plan_notes
    assert "5,000 Elemental Barrier" in plan_notes
    assert "including Witch Hunter Sorcery Ward" not in plan_notes

    urn_insp = relic.inspect_relic("Urn Relic")
    urn_notes = " ".join(urn_insp.notes)
    assert "Ward (Runic Ward)" in urn_notes and "Honour loss" in urn_notes
    assert "5,000 Elemental Barrier" in urn_notes
    assert "Ward (Sorcery Ward / Runic Ward)" not in urn_notes

    # Tablet blueprints use Forgemaster's Bench (never Reforging Bench)
    bp_text = str(tablet_bp._GOAL_BLUEPRINTS) + str(tablet_data.TABLET_REGEX_PRESET_SPECS)
    assert "Forgemaster's Bench" in bp_text
    assert "Reforging Bench" not in bp_text

    # Day-0 regex catches new 1.0 wording without version lock-in
    ailment_pat = next(pat for tag, pat, _ in day0._TAG_PATTERNS if tag == "ailment_bridge")
    assert ailment_pat.search("Poisons you inflict are Necrotic Poison")
    assert ailment_pat.search("Inflicts Decay on Hit")
    assert ailment_pat.search("Opening Blows against Full Life")


def test_knowledge_service_surfaces_patch_1_0_deltas(service: KnowledgeService) -> None:
    hits = service.search("Surprise Attack", category="patch_delta", limit=5)
    assert hits and hits[0].kind == "patch_delta"
    assert hits[0].title == "Surprise Attack"
    assert hits[0].metadata["renamed_from"] == "Blind I"

    dome = service.inspect_unique("The Brass Dome")
    assert dome.patch_1_0_delta is not None
    assert dome.patch_1_0_delta.change_type == "nerfed"

    cyclone = service.inspect_gem("Cyclone")
    assert cyclone.name == "Cyclone"
    assert cyclone.patch_1_0_delta is not None
    assert cyclone.patch_1_0_delta.patch == "1.0.1"
    assert "~28%" in cyclone.patch_1_0_delta.details[0]

    # A4: Beetlebite no longer drops from The King in the Mists (moved to Act 2 in 1.0.0)
    king_report = service.inspect_boss("The King in the Mists")
    assert king_report.bosses
    king_notes = " ".join(king_report.bosses[0].notes)
    assert "Ingenuity" in king_notes
    assert "Beetlebite" not in king_notes


def test_inspect_exact_localized_names_by_category(service: KnowledgeService) -> None:
    assert service.inspect_gem("瀆神").name == "Blasphemy"
    assert service.inspect_augment("充能符文", limit=1)[0].name == "Charging Rune"


@pytest.mark.parametrize(
    "name, category, expected",
    [("瀆神", "gem", "Blasphemy"), ("充能符文", "augment", "Charging Rune")],
)
def test_search_exact_localized_names_by_category(
    service: KnowledgeService, name: str, category: str, expected: str
) -> None:
    assert [hit.title for hit in service.search(name, category, 1)] == [expected]


def test_infusion_verification_obeys_limit(service: KnowledgeService) -> None:
    report = service.verify_mechanics("infusion", limit=1)
    assert report.checked_cards == 1
    assert [card.slug for card in report.cards] == ["elemental_infusions"]


def test_explain_mechanic_resolves_skill_and_keystone_entities(service: KnowledgeService) -> None:
    trap = service.explain_mechanic("Freezing Trap", limit=3)
    assert trap.entity is not None and trap.entity.kind == "active_gem"
    assert "freezing_trap_and_concussive_trap_1_0" in [f.slug for f in trap.facts]
    assert "Freeze" in [k.term for k in trap.keywords]

    cyclone = service.explain_mechanic("Cyclone", limit=3)
    assert cyclone.entity is not None and "channelling" in cyclone.entity.tags
    assert all("runeforg" not in f.slug and "anvil" not in f.slug for f in cyclone.facts)

    keystone = service.explain_mechanic("Chaos Inoculation", limit=3)
    assert keystone.entity is not None and keystone.entity.kind == "keystone"
    assert keystone.facts[0].slug == "keystone_chaos_inoculation"


def test_indexed_passive_prefix_preserves_like_wildcards(service: KnowledgeService) -> None:
    db = service.db
    for text in ("Poison", "Fire", "cha_s", "spell%", "[a]", "a?b", "x*y"):
        traced: list[str] = []
        db.connection.set_trace_callback(traced.append)
        try:
            service.search(text)
        finally:
            db.connection.set_trace_callback(None)
        names = next(sql for sql in traced if "lower(en_name) GLOB" in sql)
        old = db.query_all(
            "SELECT DISTINCT en_name FROM entity_names WHERE category = 'passive' "
            "AND (lower(en_name) = ? OR lower(en_name) LIKE ?) LIMIT 12",
            (text.lower(), text.lower() + "%"),
        )
        assert db.query_all(names) == old
        if text == "Poison":
            nodes = next(sql for sql in traced if "lower(name) GLOB" in sql)
            for sql, index in ((names, "idx_entity_names_en"), (nodes, "idx_passive_nodes_name")):
                plan = db.query_all("EXPLAIN QUERY PLAN " + sql)
                assert any("SEARCH" in row[3] and index in row[3] for row in plan)
