# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for official PoE2 1.0.0 Mechanic-Delta Engine & auto-disabling PoB2 drift warnings."""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from benchmarks.scorer import score_answer  # noqa: E402
from scripts.gamedata.ee2_parsers import build_mechanics_fact_rows  # noqa: E402

from poe2brain.cli import app  # noqa: E402
from poe2brain.knowledge.db import GamedataDB  # noqa: E402
from poe2brain.knowledge.mechanics import (  # noqa: E402
    MECHANIC_HINT_TERMS,
    explain_mechanic,
    touches_mechanics,
    verify_mechanics,
)
from poe2brain.knowledge.meta import MetaService  # noqa: E402
from poe2brain.models.builds import ActiveSkillTelemetry, BuildStats, StrippedPobFlag  # noqa: E402
from poe2brain.pob.audit import (  # noqa: E402
    _CHARM_SLOT_RE,
    _detect_pob2_1_0_calc_drift,
    _filter_unparsed_modifiers,
    is_pob2_1_0_calc_drift_active,
)
from poe2brain.pob.hc_audit import _evaluate_hc_rip_risks  # noqa: E402
from poe2brain.pob.service import BuildService  # noqa: E402

OFFICIAL_1_0_PN_URL = "https://pathofexile2.com/community/post/683"

DEDICATED_1_0_SLUGS = (
    "withered_1_0_dot_only_and_withering_disintegration",
    "critical_weakness_1_0_flat_total_crit",
    "local_weapon_crit_1_0_percent_increased",
    "totems_1_0_player_cost_and_shared_cooldowns",
    "corrupted_blood_1_0_stored_life_loss_doubler",
    "poison_impale_armour_break_freeze_pin_1_0",
    "shield_split_dual_wield_radius_keystones_1_0",
    "necrotic_poison_decay_opening_blows_exposure_1_0",
    "pain_attunement_and_1_0_keystones_rework",
    "caster_weapons_foci_1_0_prefix_and_more",
    "ascendancy_1_0_witch_monk_sorc_shadow",
    "ascendancy_1_0_warrior_merc_druid_ranger_huntress_duelist",
    "uniques_1_0_major_reworks_and_spirit_nerfs",
    "spectres_tamed_beasts_minions_1_0",
    "crossbow_grenades_1_0_overhaul",
    "freeze_consumption_and_fragmentation_rounds_1_0",
    "freezing_trap_and_concussive_trap_1_0",
    "gemling_ground_ignite_1_0",
    "melee_movement_ancestral_fissures_1_0",
    "abyssal_lich_umbral_well",
    "varashta_instruments_of_power",
    "crossbow_reload_and_2h_scaling",
    "companion_survivability_1_0",
    "infernalist_1_0_overhaul",
    "rakiata_rake_and_support_overhaul",
    "quality_50_cap_and_breach_craft",
    "anti_synergy_traps_1_0",
    "tactician_glory_and_opening_blows",
)


def _build_temp_mechanics_db(
    tmp_path: Path, raw_facts: list[dict[str, object]], name: str = "mechanics_1_0.sqlite"
) -> Path:
    """Copy data/poe2.sqlite to tmp_path and swap in updated data/mechanics_facts.json rows."""
    db_path = tmp_path / name
    shutil.copy2(REPO_ROOT / "data" / "poe2.sqlite", db_path)
    rows, fts_rows = build_mechanics_fact_rows(raw_facts)  # type: ignore[arg-type]
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("DELETE FROM mechanics_facts")
        conn.execute("DELETE FROM knowledge_fts WHERE doc_type = 'mechanic_fact'")
        conn.executemany(
            """
            INSERT INTO mechanics_facts (
                slug, title, category, tags_json, poe1_or_stale_trap, poe2_live_rule,
                formula_expr, source_ref, patch_verified, changed_in_patch, prior_rule_0_5,
                pob2_calc_status, preliminary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        conn.executemany(
            "INSERT INTO knowledge_fts (doc_type, doc_id, title, category, body) "
            "VALUES (?, ?, ?, ?, ?)",
            fts_rows,
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


def _sample_stats(**overrides: object) -> BuildStats:
    base: dict[str, object] = dict(
        level=92,
        class_name="Witch",
        ascendancy_name="Blood Mage",
        main_skill="Hexblast",
        active_skills=["Hexblast"],
        total_dps=100_000.0,
        combined_dps=100_000.0,
        life=3000.0,
        life_unreserved=3000.0,
        life_regen=20.0,
        energy_shield=500.0,
        fire_resist=75.0,
        cold_resist=75.0,
        lightning_resist=75.0,
        chaos_resist=75.0,
        phys_max_hit=15_000.0,
        fire_max_hit=25_000.0,
        cold_max_hit=25_000.0,
        lightning_max_hit=25_000.0,
        chaos_max_hit=15_000.0,
        mana_regen=80.0,
        mana_per_second_cost=40.0,
        mana_sustainable=True,
        mana_payable=True,
        attributes_met=True,
    )
    base.update(overrides)
    return BuildStats(**base)  # type: ignore[arg-type]


OVERLAY_MODELED_1_0_SLUGS = frozenset(
    {
        "withered_1_0_dot_only_and_withering_disintegration",
        "critical_weakness_1_0_flat_total_crit",
        "charms_replace_utility_flasks",
        "passive_block_cap_50_and_active_block",
        "ignite_flammability_system",
        "poison_impale_armour_break_freeze_pin_1_0",
        "necrotic_poison_decay_opening_blows_exposure_1_0",
        "shield_split_dual_wield_radius_keystones_1_0",
        "support_gems_0_3_tiered_freedom",
        "crafting_augment_sockets_overwrite_and_bonded",
        "abyssal_lich_umbral_well",
        "varashta_instruments_of_power",
        "quality_50_cap_and_breach_craft",
    }
)


def test_layer1_mechanics_facts_json_and_sqlite_have_official_1_0_deltas(tmp_path: Path) -> None:
    facts_path = REPO_ROOT / "data" / "mechanics_facts.json"
    raw_facts = json.loads(facts_path.read_text(encoding="utf-8"))
    by_slug = {f["slug"]: f for f in raw_facts}
    assert len(by_slug) == len(raw_facts), "Duplicate slugs in mechanics_facts.json"

    for slug in ("charms_replace_utility_flasks", "uniques_1_0_major_reworks_and_spirit_nerfs"):
        rule = by_slug[slug]["poe2_live_rule"]
        assert "Melting Maelstrom" in rule and "1 active Flask Effect" in rule
        assert "1.0.0c Hotfix 2" in rule and "self-damage can no longer be blocked" in rule
        assert "https://pathofexile2.com/community/post/13417" in by_slug[slug]["source_ref"]

    unpacked = {
        "stealth_ambushing_high_alert_1_0": ("High Alert", "1250 ms", "0.5s", "30%", "Presence"),
        "traps_detonation_limit_1_0": (
            "Trap Limit",
            "Detonation Time",
            "0.4s",
            "1.6 metres",
            "Limit is 7",
        ),
        "duelist_stances_valour_parry_1_0": ("Valour", "20%", "40 Valour", "Darkness", "Targes"),
        "runic_ward_influx_bindings_1_0": (
            "Runic Ward",
            "1 Life",
            "5%",
            "35%",
            "40%",
            "Shapeshifted",
        ),
        "shadowcloak_ruptured_bleeding_rearming_hazards_1_0": (
            "Shadowcloak",
            "-1",
            "0.1s",
            "8s",
            "16s",
            "4s",
        ),
    }
    assert len(raw_facts) == 158
    assert all(c.get("pob2_calc_status") != "stale_until_pob2_1_0" for c in raw_facts)
    trap_flux = by_slug["crafting_trap_weapons_and_fluxes_1_0"]
    assert trap_flux["changed_in_patch"] == "1.0.0"
    assert trap_flux["pob2_calc_status"] == "modeled"
    for term in (
        "Masterwork Trap",
        "25-33%",
        "Verisium Alloys",
        "Void Flux",
        "Hotfix 7",
        "Prospero's Coins",
    ):
        assert term in trap_flux["poe2_live_rule"], term
    for slug, terms in unpacked.items():
        card = by_slug[slug]
        assert card["changed_in_patch"] == "1.0.0"
        assert "1.0.0.2 KeywordPopups" in card["source_ref"]
        assert "c5f803d895 Data/Misc.lua" in card["source_ref"]
        for term in terms:
            assert term in card["poe2_live_rule"], (slug, term)
    marks = by_slug["conquerors_forgemarks_and_bloodmarks"]["poe2_live_rule"]
    for term in ("no limit", "level 35", "level 50", "Acts 1–2", "1 Bloodmark", "Bloodforged"):
        assert term in marks
    classes = by_slug["classes_released_vs_1_0_upcoming"]["poe2_live_rule"]
    for term in (
        "Knight",
        "Master at Arms",
        "Assassin",
        "Infiltrator",
        "Abyssal Lich",
        "Martial Artist",
        "Spirit Walker",
    ):
        assert term in classes
    for card in raw_facts:
        expected_patch = "1.0.1" if "GGG 2026-12-" in card["source_ref"] else "1.0.0"
        assert card["patch_verified"] == expected_patch, card["slug"]
        assert card.get("preliminary") is not True, f"{card['slug']} still marked preliminary"

    unmodeled = {
        "crossbow_grenades_1_0_overhaul",
        "freeze_consumption_and_fragmentation_rounds_1_0",
        "freezing_trap_and_concussive_trap_1_0",
        "gemling_ground_ignite_1_0",
        "totems_1_0_player_cost_and_shared_cooldowns",
        "corrupted_blood_1_0_stored_life_loss_doubler",
        "melee_movement_ancestral_fissures_1_0",
        "companion_survivability_1_0",
        "anti_synergy_traps_1_0",
        "tactician_glory_and_opening_blows",
    }
    for slug in DEDICATED_1_0_SLUGS:
        assert slug in by_slug, f"Missing 1.0 delta card: {slug}"
        card = by_slug[slug]
        assert card["changed_in_patch"] == "1.0.0"
        assert card["prior_rule_0_5"]
        assert card["pob2_calc_status"] == ("unmodeled" if slug in unmodeled else "modeled")
        assert card["preliminary"] is False
        assert OFFICIAL_1_0_PN_URL in card["source_ref"]

    for slug in OVERLAY_MODELED_1_0_SLUGS:
        assert by_slug[slug]["pob2_calc_status"] == "modeled", slug

    # Client-only facts cite unpacked tables. Patch-note cards retain their official URL.
    delta_cards = [c for c in raw_facts if c.get("changed_in_patch") == "1.0.0"]
    assert len(delta_cards) >= 30
    for card in delta_cards:
        assert card["preliminary"] is False, f"{card['slug']} still marked preliminary"
        if "1.0.0.2 KeywordPopups" not in card["source_ref"]:
            assert OFFICIAL_1_0_PN_URL in card["source_ref"], card["slug"]

    # Zero local/private paths and zero CN-leak preliminary banners anywhere
    all_text = json.dumps(raw_facts, ensure_ascii=False)
    assert "/Users/" not in all_text
    assert "Preliminary 1.0.0 CN" not in all_text

    # Official EN names verified across mechanics_facts.json
    for official in (
        "The Knight",
        "The Master at Arms",
        "The Assassin",
        "The Infiltrator",
        "Targes",
        "Withering Disintegration",
        "Covenant of Ghorr",
        "Indomitable Will",
        "Aldur's Legacy",
        "Socket-Bound",
        "Legacy of Wanderlust",
        "Rune of Liberation",
        "Forgemaster's Bench",
        "Inexorable Critical",
        "Surprise Attack",
        "Blinding Potency",
        "Find Weakness",
        "Projected Mirage",
        "Necrotic Poison",
        "Opening Blows",
        "Decay",
        "Trarthan Ingenuity",
        "Arcane Archery",
        "Dance with Death",
        "Emergency Aid",
        "Embrace the Night",
        "Fully Broken Armour",
        "Sundered Armour",
        "Riven Armour",
        "Fractured",
        "Storm Rune",
        "Bladed Spear",
        "Ancient Potent Liquid Melancholy",
    ):
        assert official in all_text, f"Missing official EN term: {official}"

    # Banned CN back-translations absent anywhere
    for bad_name in (
        "Odur's Legacy",
        "Withered Collapse",
        "Unyielding Will",
        "Tempest Rune",
        "Desert/Glacial/Tempest",
    ):
        assert bad_name not in all_text, f"Found unverified back-translation: {bad_name}"

    # CN-leak names never appear as live rules (only allowed in poe1_or_stale_trap warnings)
    live_rules_text = "\n".join(c["poe2_live_rule"] for c in raw_facts)
    for bad_live in (
        "Withering Collapse",
        "Pact of Ghorr",
        "Round Shields",
        "Pitiless Critical",
        "Aldur's Legacies",
        "Liberation Rune",
        "Forgemaster's Workbench",
        "Master Smith's Bench",
        "Ascetic's Tread",
        "Blind Efficacy",
        "Liquid Sorrow",
    ):
        assert bad_live not in live_rules_text, f"CN-leak name in poe2_live_rule: {bad_live}"

    # Official 1.0 numeric corrections & caveats
    wither_card = by_slug["withered_1_0_dot_only_and_withering_disintegration"]
    for needle in (
        "Chaos damage",
        "Ailment Threshold",
        "Withering Presence",
        "Covenant of Ghorr",
        "His Foul Emergence",
        "Withering Disintegration",
    ):
        assert needle in wither_card["poe2_live_rule"], f"Missing Withered caveat: {needle}"

    cw_card = by_slug["critical_weakness_1_0_flat_total_crit"]
    assert "+0.5%" in cw_card["prior_rule_0_5"] and "20" in cw_card["prior_rule_0_5"]
    assert "+1%" in cw_card["poe2_live_rule"] and "8s" in cw_card["poe2_live_rule"]

    cb_card = by_slug["corrupted_blood_1_0_stored_life_loss_doubler"]
    assert "DoT ticks" in cb_card["poe2_live_rule"]
    assert "1,550" in cb_card["poe2_live_rule"]

    ail_card = by_slug["poison_impale_armour_break_freeze_pin_1_0"]
    assert "4s" in ail_card["poe2_live_rule"]
    assert "Necrotic Poison" in ail_card["poe2_live_rule"]
    assert "30%" in ail_card["poe2_live_rule"] and "8s" in ail_card["poe2_live_rule"]
    assert "unscalable secondary Physical damage" in ail_card["poe2_live_rule"]
    assert "additional 25% increased" in ail_card["poe2_live_rule"]

    nec_card = by_slug["necrotic_poison_decay_opening_blows_exposure_1_0"]
    for needle in (
        ">=65% Normal / >=80% Magic / >=90% Rare / >=95% Unique",
        "-30%",
        "8s",
        "Volatility",
        "75%",
        "50%",
    ):
        assert needle in nec_card["poe2_live_rule"], f"Missing 1.0 combat rule: {needle}"

    pa_card = by_slug["pain_attunement_and_1_0_keystones_rework"]
    assert "20% more Damage for 8" in pa_card["poe2_live_rule"]
    assert "50% more Critical Damage Bonus" in pa_card["poe2_live_rule"]
    assert "Unwavering Stance" in pa_card["poe2_live_rule"]
    assert "Dance with Death" in pa_card["poe2_live_rule"]
    assert "You have no Spirit" in pa_card["poe2_live_rule"]
    assert "mutually exclusive" in pa_card["poe2_live_rule"]

    caster_card = by_slug["caster_weapons_foci_1_0_prefix_and_more"]
    assert "Prefix" in caster_card["poe2_live_rule"]
    assert "More" in caster_card["poe2_live_rule"]

    keystone_card = by_slug["shield_split_dual_wield_radius_keystones_1_0"]
    assert "Targes" in keystone_card["poe2_live_rule"]
    assert "-51% circle area" in keystone_card["poe2_live_rule"]
    assert "Ancient Potent Liquid Melancholy" in keystone_card["poe2_live_rule"]
    assert "Elemental Barrier/Aegis" in keystone_card["poe2_live_rule"]

    # A1: Local Sceptre Spirit (-100/-50) vs ONLY Embrace the Night = 0 global Spirit
    spirit_card = by_slug["spirit_reservation_and_weapon_sets"]
    assert (
        "ONLY the Embrace the Night keystone sets total global Spirit to 0"
        in (spirit_card["poe2_live_rule"])
    )
    assert "100% reduced local Sceptre Spirit" in spirit_card["poe2_live_rule"]
    assert "50% reduced local Sceptre Spirit" in spirit_card["poe2_live_rule"]

    # A3: Ward (Runic Ward) Honour loss vs Witch Hunter Sorcery Ward Elemental Barrier/Aegis
    for sek_slug in (
        "trial_of_sekhemas_honour_relics_0_5",
        "sekhema_afflictions_boons_zarokh_readiness",
    ):
        sek_rule = by_slug[sek_slug]["poe2_live_rule"]
        assert "Ward (Runic Ward" in sek_rule
        assert "Elemental Barrier/Aegis" in sek_rule
        assert "including Witch Hunter Sorcery Ward" not in sek_rule
        assert "Ward (Sorcery Ward / Runic Ward)" not in sek_rule

    asc_w_card = by_slug["ascendancy_1_0_warrior_merc_druid_ranger_huntress_duelist"]
    assert "Elemental Barrier/Aegis" in asc_w_card["poe2_live_rule"]
    assert "5,000 (previously 32,000)" in asc_w_card["poe2_live_rule"]
    assert "78 skills" in asc_w_card["poe2_live_rule"]
    assert "68 skills" not in asc_w_card["poe2_live_rule"]
    assert "78 skills" in asc_w_card["prior_rule_0_5"]

    # A7: Spectres, Tamed Beasts, 13 Undead Minions, Loyalty split fix, Purity support Spirit fix
    minion_card = by_slug["spectres_tamed_beasts_minions_1_0"]
    for needle in (
        "25% less at gem level 10",
        "55% less at gem level 20",
        "70% less at gem level 30",
        "Quadrillas gain 100% more",
        "Mighty Silverfist gains 363% more",
        "15% base Critical Hit Chance",
        "13 Undead Minion skills",
        "Raise Zombie",
        "Raging Spirits",
        "Soul Crystal",
        "Summon Spectre",
        "Unearth",
        "Archon of Undeath",
        "Muster",
        "Loyalty",
        "split damage across eligible Companions",
        "Purity skill",
    ):
        assert needle in minion_card["poe2_live_rule"], f"Missing A7 detail: {needle}"

    # A8: Meta-Gems 2.4s Base Cast Time, CoC mult removal, Infusions, 4 CD removals, 59 triggers
    meta_card = by_slug["meta_gems_energy_mechanics"]
    for needle in (
        "Comet",
        "Lightning Conduit",
        "Skyfall",
        "His Foul Emergence",
        "2.4s Base Cast Time",
        "Cast on Critical",
        "Living Bomb",
        "Frost Bomb",
        "Orb of Storms",
        "automatically collected by the caster at any distance",
        "Flameblast",
        "Eye of Winter",
        "Snap",
        "59 inherently triggered",
    ):
        assert needle in meta_card["poe2_live_rule"], f"Missing A8 detail: {needle}"
    assert "59 inherently triggered" in by_slug["support_gems_0_3_tiered_freedom"]["poe2_live_rule"]

    # A9: Crossbow/Grenades overhaul & Melee movement/Ancestral Boost/Molten Fissures
    xbow_card = by_slug["crossbow_grenades_1_0_overhaul"]
    for needle in (
        "reloading in the background",
        "pay their costs on skill use",
        "1 cooldown charge per grenade",
        "Rapid Shot no longer overheats",
        "Galvanic Shards was renamed to Shockburst Shards",
        "Shockburst Rounds was renamed to Galvanic Rounds",
        "35% less Life",
        "Artillery Ballista",
        "Siege Ballista",
        "Mortar Cannon",
    ):
        assert needle in xbow_card["poe2_live_rule"], f"Missing A9 crossbow detail: {needle}"

    melee_card = by_slug["melee_movement_ancestral_fissures_1_0"]
    for needle in (
        "scales UP in distance with Movement Speed",
        "scales DOWN in distance based on skill use speed",
        "Total Attack Time is globally removed and replaced with Added Attack Time",
        "create 2 Ancestors",
        "50% Less Damage",
        "Molten Fissures",
        "0.5s (previously 0.2s)",
        "40% less damage with Aftershocks",
    ):
        assert needle in melee_card["poe2_live_rule"], f"Missing A9 melee detail: {needle}"

    # A10: Conquerors League card + Gemling 50% on-item Quality cap exemption
    league_card = by_slug["conquerors_of_wraeclast_league_1_0"]
    assert league_card["changed_in_patch"] == "1.0.0"
    assert league_card["pob2_calc_status"] == "unmodeled"
    assert league_card["preliminary"] is False
    assert OFFICIAL_1_0_PN_URL in league_card["source_ref"]
    for needle in (
        "Varric",
        "3 factions",
        "Atlas Commanders",
        "100+ castles",
        "treasury rooms",
        "Fractured modifiers",
        "Lordsworn Armour Set",
        "Hardcore Conquerors of Wraeclast is parented to Standard Conquerors of Wraeclast",
    ):
        assert needle in league_card["poe2_live_rule"], f"Missing A10 league detail: {needle}"

    qual_card = by_slug["quality_multiplicative_more"]
    assert (
        "explicitly exempt Gemling Legionnaire external Quality grants"
        in (qual_card["poe2_live_rule"])
    )

    # Verify explain_mechanic over a SQLite DB built from the updated mechanics_facts.json
    temp_db_path = _build_temp_mechanics_db(tmp_path, raw_facts)
    with GamedataDB(temp_db_path, auto_sync=False) as db:
        for slug, (query, *_) in unpacked.items():
            assert slug in {f.slug for f in explain_mechanic(db, query).facts}
        expl = explain_mechanic(db, "withered")
        assert expl.facts
        top = expl.facts[0]
        assert top.slug == "withered_1_0_dot_only_and_withering_disintegration"
        assert top.patch_verified == "1.0.0"
        assert top.changed_in_patch == "1.0.0"
        assert top.prior_rule_0_5 and "Chaos Damage" in top.prior_rule_0_5
        assert top.pob2_calc_status == "modeled"
        assert top.preliminary is False
        assert "Withering Disintegration" in top.poe2_live_rule

        # Quality tag exclusivity regression check (matches test_benchmark.py)
        q_expl = explain_mechanic(db, "quality")
        assert [f.slug for f in q_expl.facts] == ["quality_multiplicative_more"]

        # New official 1.0 cards resolve cleanly
        assert explain_mechanic(db, "necrotic poison").facts
        assert explain_mechanic(db, "pain attunement").facts
        assert explain_mechanic(db, "forgemaster's bench").facts
        assert any(
            f.slug == "spectres_tamed_beasts_minions_1_0"
            for f in explain_mechanic(db, "mighty silverfist spectre").facts
        )
        assert any(
            f.slug == "crossbow_grenades_1_0_overhaul"
            for f in explain_mechanic(db, "crossbow grenades rapid shot").facts
        )
        assert any(
            f.slug == "melee_movement_ancestral_fissures_1_0"
            for f in explain_mechanic(db, "molten fissures ancestral boost").facts
        )
        assert any(
            f.slug == "conquerors_of_wraeclast_league_1_0"
            for f in explain_mechanic(db, "conquerors of wraeclast varric commanders").facts
        )

    # Live bundled SQLite + CLI fast-path check for `poe2 wiki mechanic withered --json`
    runner = CliRunner()
    res = runner.invoke(app, ["wiki", "mechanic", "withered", "--json"])
    assert res.exit_code == 0, res.output
    payload = json.loads(res.stdout)
    assert payload["facts"]
    assert payload["facts"][0]["slug"] == "withered_1_0_dot_only_and_withering_disintegration"
    assert payload["facts"][0]["changed_in_patch"] == "1.0.0"
    assert payload["facts"][0]["preliminary"] is False
    if payload["facts"][0].get("patch_verified") == "1.0.0":
        assert payload["facts"][0]["pob2_calc_status"] == "modeled"
    else:
        assert payload["facts"][0]["pob2_calc_status"] in ("modeled", "unmodeled")
    assert payload["facts"][0]["prior_rule_0_5"]


def test_day_one_combos_in_bundled_mechanics() -> None:
    facts_path = REPO_ROOT / "data/mechanics_facts.json"
    cards = {card["slug"]: card for card in json.loads(facts_path.read_text(encoding="utf-8"))}
    cases = {
        "freeze consumption": (
            "freeze_consumption_and_fragmentation_rounds_1_0",
            (1084, 1698, 1728, 1788, 1950, 2398),
            (
                "1 consumption on Normal and Magic",
                "2 on Rare",
                "3 on Unique",
                "One with Winter adds +1",
                "40% more Immobilisation buildup",
                "100% more Reload speed",
                "lost 50% more Hit Damage",
                "before thaw",
                "Snipe",
                "Snap",
                "Glacial Cascade",
                "345%",
                "Frostfire",
                "25% more Ignite Damage plus 25% more per consumption",
            ),
        ),
        "Freezing Trap": (
            "freezing_trap_and_concussive_trap_1_0",
            (146, 162, 1568),
            (
                "Concussive Trap",
                "consumes Freeze",
                "Expert Planning",
                "+1 Cooldown Use",
                "non-instant skills with cooldowns",
                "30% increased Cooldown Recovery Rate",
                "Leave No Trace",
                "non-persistent Area Fire Skills",
                "20% more Damage",
                "Target: The Lord's Labyrinth triggers Dart Traps",
                "when one of your Hazards detonates",
                "Withering Disintegration",
                "Chaos Hit Damage Taken",
                "no Damage over Time",
            ),
        ),
        "ground ignite": (
            "gemling_ground_ignite_1_0",
            (1198, 1248, 1334, 1760, 1902, 1998, 2360, 2994),
            (
                "Oil Grenade",
                "10% more Magnitude of Damaging Ailments per Stage (down from 40%)",
                "Tornado +1 to its limit (down from +2)",
                "50% more Physical Damage",
                "Fire, Cold and Lightning",
                "Flameblast lost its cooldown",
                "Cast on Elemental Ailment",
                "Ailment Threshold",
                "Encroaching Ground",
                "10% more radius per second up to 50%",
                "50% cap",
                "Quality granted by Gemling Legionnaire is exempt",
            ),
        ),
        "crossbow ammo": (
            "crossbow_grenades_1_0_overhaul",
            (1718, 1720, 1722, 1752, 1754),
            ("quick barrage", "chain twice", "detonate Stormblast Bolts", "30% more Damage"),
        ),
        "crossbow implicits": (
            "crossbow_reload_and_2h_scaling",
            (2802, 2856, 3412),
            (
                "Rain Skills an additional Projectile",
                "load an additional Bolt",
                "Gemini from 0.8s to 1.1s",
                "Runemastered Dyad from 0.75s to 0.5s",
                "Existing items retain their old implicits",
                "Count each increase once",
            ),
        ),
    }
    with GamedataDB(REPO_ROOT / "data/poe2.sqlite", auto_sync=False) as db:
        for topic, (slug, lines, terms) in cases.items():
            fact = explain_mechanic(db, topic, limit=1).facts[0]
            assert fact.slug == slug
            assert fact.poe2_live_rule == cards[slug]["poe2_live_rule"]
            assert fact.source_ref == cards[slug]["source_ref"]
            for line in lines:
                assert f"L{line}" in fact.source_ref, (slug, line)
            for term in terms:
                assert term in fact.poe2_live_rule, (slug, term)
        assert "gemling_ground_ignite_1_0" in {f.slug for f in explain_mechanic(db, "地炼").facts}
    freeze = cards["freeze_consumption_and_fragmentation_rounds_1_0"]
    assert "3D / (1 × 1.5D) = 2×" in freeze["formula_expr"]


def test_day_one_ascendancy_archetypes(tmp_path: Path) -> None:
    expected = {
        "Tactician": ("Permafrost Bolts", "Fragmentation Rounds", "Supporting Fire"),
        "Master at Arms": (
            "One with Winter",
            "freeze-shatter crossbow",
            "Two-handed sword",
            "Charged Slash",
            "Cyclone",
            "Bloodied Blade",
        ),
        "Infiltrator": ("Freezing Trap", "Concussive Trap", "Dart Traps"),
        "Acolyte of Chayula": ("Freezing Trap", "Concussive Trap", "Weaving Cold"),
        "Knight": ("Charged Slash", "sword and shield", "Glory"),
        "Witchhunter": ("Permafrost Bolts", "Sorcery Ward"),
        "Gemling Legionnaire": (
            "Permafrost Bolts",
            "reload speed",
            "ground Ignite",
            "Oil Grenade",
            "Flameblast",
            "Tornado",
        ),
        "Deadeye": ("Ice Shot", "Snipe", "repeated Freeze consumption"),
        "Spirit Walker": ("Mighty Silverfist",),
        "Warbringer": ("Shield Wall",),
    }
    with MetaService(cache_dir=tmp_path) as service:
        for name, terms in expected.items():
            detail = service.inspect_ascendancy(name).primary
            assert detail is not None
            for term in terms:
                assert any(term in build for build in detail.meta_archetypes), (name, term)
            if name == "Witchhunter":
                assert "capped at 5,000" in detail.archetype_summary


def test_layer1_mechanic_hint_terms_and_legacy_9_col_sqlite_compat(tmp_path: Path) -> None:
    for term in (
        "withered",
        "weakness",
        "totems",
        "impale",
        "parry",
        "sorcery",
        "beidat",
        "rakiata",
        "necrotic",
        "opening",
        "blows",
        "decay",
        "trarthan",
        "ingenuity",
        "arcane",
        "archery",
        "targe",
        "targes",
        "forgemaster",
        "socket-bound",
        "volatility",
        "pain",
        "attunement",
    ):
        assert term in MECHANIC_HINT_TERMS
        assert touches_mechanics(term, [term])

    # Ensure explain_mechanic works on legacy 9-column mechanics_facts schemas without error
    legacy_db = tmp_path / "legacy.sqlite"
    conn = sqlite3.connect(legacy_db)
    try:
        conn.executescript(
            """
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            INSERT INTO meta VALUES ('patch', '0.5.5');
            CREATE TABLE keywords (
                id TEXT PRIMARY KEY, term TEXT NOT NULL,
                definition_clean TEXT NOT NULL, definition_raw TEXT NOT NULL, category TEXT NOT NULL
            );
            CREATE TABLE mechanics_facts (
                slug TEXT PRIMARY KEY, title TEXT NOT NULL, category TEXT NOT NULL,
                tags_json TEXT NOT NULL, poe1_or_stale_trap TEXT NOT NULL,
                poe2_live_rule TEXT NOT NULL, formula_expr TEXT,
                source_ref TEXT NOT NULL, patch_verified TEXT NOT NULL
            );
            CREATE VIRTUAL TABLE knowledge_fts USING fts5(
                doc_type, doc_id, title, category, body, tokenize = 'porter unicode61'
            );
            INSERT INTO mechanics_facts VALUES (
                'withered_legacy', 'Withered Legacy', 'combat', '["withered"]',
                'trap', 'live rule', NULL, 'src', '0.5.5'
            );
            """
        )
        conn.commit()
    finally:
        conn.close()

    with GamedataDB(legacy_db, auto_sync=False) as db:
        out = explain_mechanic(db, "withered")
        assert len(out.facts) == 1
        assert out.facts[0].changed_in_patch is None
        assert out.facts[0].preliminary is False


def test_charm_slot_regex_and_unparsed_filter_support_charms_1_to_6() -> None:
    for idx in range(1, 7):
        assert _CHARM_SLOT_RE.match(f"Charm {idx}")
        assert _CHARM_SLOT_RE.match(f"charm{idx}")
    assert not _CHARM_SLOT_RE.match("Charm 0")
    assert not _CHARM_SLOT_RE.match("Charm 7")

    raw_unparsed = [
        {
            "source": "Charm 4",
            "item_name": "Staunching Charm",
            "line": "Used when you start Bleeding",
        },
        {
            "source": "Charm 6",
            "item_name": "Antidote Charm",
            "line": "Immune to Poison",
        },
        {
            "source": "Charm 5",
            "item_name": "Rite of Passage",
            "line": "Used when you start Bleeding",
        },
    ]
    items = [
        {"slot": "Charm 4", "rarity": "MAGIC", "name": "Staunching Charm"},
        {"slot": "Charm 5", "rarity": "UNIQUE", "name": "Rite of Passage"},
        {"slot": "Charm 6", "rarity": "MAGIC", "name": "Antidote Charm"},
    ]
    kept = _filter_unparsed_modifiers(
        raw_unparsed,
        sust_stats=_sample_stats(),
        tree_info=None,
        items=items,
    )
    assert len(kept) == 1
    assert kept[0]["source"] == "Charm 5"


def test_layer2_drift_gate_active_on_pre_1_0_tree_and_auto_disables_on_1_0() -> None:
    assert is_pob2_1_0_calc_drift_active(loaded_tree_version="0_5") is True
    assert (
        is_pob2_1_0_calc_drift_active(loaded_tree_version="1_0", has_native_1_0_data=False) is True
    )
    assert (
        is_pob2_1_0_calc_drift_active(loaded_tree_version="1_0", has_native_1_0_data=True) is False
    )
    assert (
        is_pob2_1_0_calc_drift_active(loaded_tree_version="1_0_0", has_native_1_0_data=True)
        is False
    )


def test_layer2_all_1_0_calc_drift_warnings_fire_and_auto_disable() -> None:
    stats = _sample_stats(
        ascendancy_name="Infernalist",
        main_skill="Hexblast",
        active_skills=[
            "Hexblast",
            "Dark Effigy",
            "Eye of Winter",
            "Gas Arrow",
            "Raise Shield",
            "Oil Barrage",
        ],
        ascendancy_notables=[
            "Beidat's Gaze",
            "Beidat's Hand",
            "Beidat's Will",
            "Altered Flesh",
            "Sorcery Ward",
        ],
    )
    skills_block = {
        "socketGroups": [
            {
                "enabled": True,
                "mainActiveSkillName": "Hexblast",
                "gems": [
                    {"name": "Hexblast", "enabled": True, "isSupport": False},
                    {"name": "Rakiata's Flow", "enabled": True, "isSupport": True},
                    {"name": "Uhtred's Constellation", "enabled": True, "isSupport": True},
                    {"name": "Brutality II", "enabled": True, "isSupport": True},
                    {"name": "Muster", "enabled": True, "isSupport": True},
                    {"name": "Hollow Form", "enabled": True, "isSupport": True},
                    {"name": "Catharsis", "enabled": True, "isSupport": True},
                ],
            }
        ]
    }
    items = [
        {
            "slot": "Weapon 1",
            "rarity": "RARE",
            "type": "Bow",
            "baseName": "Warmonger Bow",
            "name": "Legacy Bow",
            "raw": "Rarity: RARE\nLegacy Bow\nWarmonger Bow\n+4.8% to Critical Hit Chance\n",
            "runes": ["Rune of Liberation"],
        },
        {
            "slot": "Weapon 2",
            "rarity": "RARE",
            "type": "Targe",
            "baseName": "Baroque Targe",
            "name": "Iron Targe",
            "raw": "Rarity: RARE\nIron Targe\nBaroque Targe\n",
        },
        {
            "slot": "Jewel 1",
            "rarity": "UNIQUE",
            "type": "Jewel",
            "baseName": "Time-Lost Diamond",
            "name": "Against the Darkness",
            "raw": "Rarity: UNIQUE\nAgainst the Darkness\nNotables in Radius grant +10 Spirit\n",
        },
        {
            "slot": "Belt",
            "rarity": "RARE",
            "type": "Belt",
            "baseName": "Utility Belt",
            "name": "Old Belt",
            "raw": "Rarity: RARE\nOld Belt\nUtility Belt\nHas 3 Charm Slots\n",
        },
        {
            "slot": "Flask 2",
            "rarity": "UNIQUE",
            "type": "Flask",
            "baseName": "Ultimate Mana Flask",
            "name": "Melting Maelstrom",
            "raw": "Rarity: UNIQUE\nMelting Maelstrom\n",
        },
        {
            "slot": "Ring 1",
            "rarity": "UNIQUE",
            "type": "Ring",
            "baseName": "Prismatic Ring",
            "name": "The Taming",
            "raw": "Rarity: UNIQUE\nThe Taming\n",
        },
        {
            "slot": "Body Armour",
            "rarity": "UNIQUE",
            "type": "Body Armour",
            "baseName": "Silk Robe",
            "name": "Hoghunt",
            "runes": ["Legacy of Hoghunt"],
            "raw": "Rarity: UNIQUE\nHoghunt\nLegacy of Hoghunt\n",
        },
    ]
    telemetry = ActiveSkillTelemetry(skill_name="Dark Effigy", totem_limit=2)

    # Auto-disables once upstream PoB2 ships native 1.0 `.datc64` data
    assert (
        _detect_pob2_1_0_calc_drift(
            stats,
            skills_block,
            items=items,
            buff_provenance={"CriticalWeakness": ["Eye of Winter"], "PowerCharges": ["Tree"]},
            active_skill_telemetry=telemetry,
            config_input={"multiplierWitheredStackCount": 10},
            loaded_tree_version="1_0",
            has_native_1_0_data=True,
        )
        == []
    )

    # Pre-overlay A/B check on TreeData/0_5 (patch_overlay="off") emits full drift warnings
    warns = _detect_pob2_1_0_calc_drift(
        stats,
        skills_block,
        items=items,
        buff_provenance={"CriticalWeakness": ["Eye of Winter"], "PowerCharges": ["Tree"]},
        stripped_flags=[StrippedPobFlag(flag="config:multiplierWitheredStackCount", raw_value=10)],
        active_skill_telemetry=telemetry,
        config_input={"multiplierWitheredStackCount": 10},
        loaded_tree_version="0_5",
        patch_overlay="off",
    )
    by_code = {w.code: w for w in warns}
    for expected_code in (
        "pob2_1_0_drift_withered_chaos_hit",
        "pob2_1_0_drift_critical_weakness",
        "pob2_1_0_drift_totem_cost_cd",
        "pob2_1_0_drift_legacy_flat_weapon_crit",
        "pob2_1_0_drift_radius_jewel_shrink",
        "pob2_1_0_drift_sorcery_ward",
        "pob2_1_0_drift_infernalist_beidat",
        "pob2_1_0_drift_altered_flesh",
        "pob2_1_0_drift_gas_cloud_ignite",
        "pob2_1_0_drift_necrotic_poison",
        "pob2_1_0_drift_removed_support",
        "pob2_1_0_drift_rakiatas_flow",
        "pob2_1_0_drift_uhtreds",
        "pob2_1_0_drift_brutality",
        "pob2_1_0_drift_muster",
        "pob2_1_0_drift_hollow_form",
        "pob2_1_0_drift_channel_as_cost",
        "pob2_1_0_drift_aldurs_legacies",
        "pob2_1_0_drift_charm_slots_liberation",
        "pob2_1_0_drift_melting_maelstrom",
        "pob2_1_0_drift_the_taming",
        "pob2_1_0_drift_round_shield_parry",
        "pob2_1_0_drift_max_charges",
    ):
        assert expected_code in by_code, f"Missing drift warning {expected_code}"
        assert OFFICIAL_1_0_PN_URL in by_code[expected_code].reason

    # Verify exact Withered 10-stack de-inflation math (1 / 1.50 = 0.667x, -33.3%) & official EN
    wither_reason = by_code["pob2_1_0_drift_withered_chaos_hit"].reason
    assert "0.667x" in wither_reason and "-33.3%" in wither_reason
    assert "Withering Disintegration" in wither_reason

    maelstrom = by_code["pob2_1_0_drift_melting_maelstrom"].reason
    assert "1 active Flask Effect" in maelstrom
    assert "1.0.0c Hotfix 2" in maelstrom and "self-damage can no longer be blocked" in maelstrom

    # Verify official EN names on Targes, Rune of Liberation, Aldur's Legacy
    assert "Targes" in by_code["pob2_1_0_drift_round_shield_parry"].reason
    assert "Rune of Liberation" in by_code["pob2_1_0_drift_charm_slots_liberation"].reason
    assert "Socket-Bound" in by_code["pob2_1_0_drift_aldurs_legacies"].reason

    # Verify triple-Beidat 75% -> 99% math
    assert "75% -> 99%" in by_code["pob2_1_0_drift_infernalist_beidat"].reason

    # Verify Withered Chaos Hit warning suppresses when Withering Disintegration is allocated
    stats_wd = _sample_stats(keystones=["Withering Disintegration"])
    warns_wd = _detect_pob2_1_0_calc_drift(
        stats_wd,
        None,
        config_input={"multiplierWitheredStackCount": 10},
        loaded_tree_version="0_5",
    )
    assert all(w.code != "pob2_1_0_drift_withered_chaos_hit" for w in warns_wd)

    # Verify default patch_overlay="1.0" downgrades overlay-modeled warnings to info
    warns_ov = _detect_pob2_1_0_calc_drift(
        stats,
        skills_block,
        items=items,
        buff_provenance={"CriticalWeakness": ["Eye of Winter"]},
        config_input={"multiplierWitheredStackCount": 10},
        loaded_tree_version="0_5",
    )
    ov_by_code = {w.code: w for w in warns_ov}
    assert ov_by_code["pob2_1_0_drift_withered_chaos_hit"].severity == "info"
    assert "patch_1_0_overlay" in ov_by_code["pob2_1_0_drift_withered_chaos_hit"].reason
    assert ov_by_code["pob2_1_0_drift_critical_weakness"].severity == "info"


def test_melting_maelstrom_hotfix_warning_on_equipped_flask(
    shared_pob_service: BuildService,
) -> None:
    slot = "maelstrom_hotfix"
    code = "pob2_1_0_drift_melting_maelstrom"
    shared_pob_service.create_character("Sorceress", level=90, slot=slot)
    assert code not in shared_pob_service.audit_build(slot=slot).warning_codes
    shared_pob_service.equip_item(
        "Rarity: UNIQUE\nMelting Maelstrom\nUltimate Mana Flask\nImplicits: 0\n"
        "Deals 25% of current Mana as Chaos Damage to you when Effect ends",
        target_slot="Flask 2",
        slot=slot,
        active=True,
    )
    for lang, terms in (
        (
            "en",
            (
                "1 active Flask Effect",
                "can no longer be blocked",
                "Chaos Resistance",
                "CI",
                "recovery",
            ),
        ),
        ("zh-CN", ("1 层药剂效果", "无法格挡", "混沌抗性", "异灵之体", "回复")),
    ):
        audit = shared_pob_service.audit_build(slot=slot, lang=lang)
        (warning,) = [w for w in audit.unmodeled_mechanics if w.code == code]
        assert warning.severity == "high" and "Melting Maelstrom" in warning.skill_or_item
        assert "1.0.0c Hotfix 2" in warning.reason
        assert "https://pathofexile2.com/community/post/13417" in warning.reason
        for term in terms:
            assert term in warning.reason


def test_layer2_1_0_hotfix_precision_warnings() -> None:
    stats = _sample_stats(
        keystones=["Embrace the Night", "Pain Attunement"],
        main_skill="Essence Drain",
        active_skills=["Essence Drain"],
    )
    skills_block = {
        "socketGroups": [
            {
                "enabled": True,
                "mainActiveSkillName": "Essence Drain",
                "gems": [
                    {"name": "Essence Drain", "enabled": True, "isSupport": False},
                    {"name": "Withering Touch", "enabled": True, "isSupport": True},
                    {"name": "Derange", "enabled": True, "isSupport": True},
                ],
            }
        ]
    }
    items = [
        {
            "slot": "Belt",
            "rarity": "UNIQUE",
            "type": "Belt",
            "baseName": "Mail Belt",
            "name": "Coward's Legacy",
            "raw": "Rarity: UNIQUE\nCoward's Legacy\nMail Belt\n",
        },
        {
            "slot": "Weapon 1",
            "rarity": "RARE",
            "type": "Wand",
            "baseName": "Dueling Wand",
            "name": "Spell Wand",
            "raw": "Rarity: RARE\nSpell Wand\nDueling Wand\n+5 to Level of all Spell Skills\n",
        },
    ]
    warns = _detect_pob2_1_0_calc_drift(
        stats,
        skills_block,
        items=items,
        loaded_tree_version="0_5",
    )
    by_code = {w.code: w for w in warns}

    wt = by_code["pob2_1_0_drift_withering_touch"].reason
    assert (
        "Chaos damage" in wt
        and "Ailment Threshold" in wt
        and "Withering Presence" in wt
        and "Covenant of Ghorr" in wt
    )

    derange = by_code["pob2_1_0_drift_derange"].reason
    assert "100% of their Mana Cost" in derange and "Energy Shield" in derange

    cl = by_code["pob2_1_0_drift_cowards_legacy"].reason
    assert "Despair" in cl and "Pain Attunement" in cl and "20% more Damage" in cl
    assert "0.91" not in cl

    pa = by_code["pob2_1_0_drift_pain_attunement"].reason
    assert "20% more Damage for 8 seconds" in pa and "50% more" in pa

    cw_pref = by_code["pob2_1_0_drift_caster_weapon_prefix"].reason
    assert "Prefix" in cw_pref and "More" in cw_pref

    etn = by_code["pob2_1_0_drift_embrace_the_night"].reason
    assert "You have no Spirit" in etn and "Blink" in etn and "Ghost Dance" in etn


def test_layer2_hc_audit_corrupted_blood_2x_and_6_charm_slots() -> None:
    stats = _sample_stats(life=2000.0, life_unreserved=1900.0, life_regen=10.0)
    risks_05_tree, _, _ = _evaluate_hc_rip_risks(
        stats,
        items=[{"slot": "Charm 1", "name": "Staunching Charm"}],
        loaded_tree_version="0_5",
    )
    by_id = {r.risk_id: r for r in risks_05_tree}
    assert "corrupted_blood_1_0_burst_doubler" in by_id
    assert by_id["corrupted_blood_1_0_burst_doubler"].severity == "high"
    assert "1,000" in by_id["corrupted_blood_1_0_burst_doubler"].title
    assert OFFICIAL_1_0_PN_URL in by_id["corrupted_blood_1_0_burst_doubler"].summary
    assert "charm_slots_1_0_capacity" in by_id

    # Native 1.0 HC rules remain unconditionally active even on TreeData/1_0
    risks_10_tree, _, _ = _evaluate_hc_rip_risks(
        stats,
        items=[{"slot": "Charm 1", "name": "Staunching Charm"}],
        loaded_tree_version="1_0",
    )
    by_id_10 = {r.risk_id: r for r in risks_10_tree}
    assert "corrupted_blood_1_0_burst_doubler" in by_id_10
    assert "charm_slots_1_0_capacity" in by_id_10


def test_warband_choices_belong_to_lessons_in_war(tmp_path: Path) -> None:
    from poe2brain.knowledge.mechanics import _load_probe_context, _probe_warband_1_0

    root = tmp_path / "src" / "TreeData" / "1_0"
    root.mkdir(parents=True)
    lesson = {
        "name": "Lessons in War",
        "isMultipleChoiceVariant": True,
        "options": [
            {"effectId": 19007, "name": "Mutewind"},
            {"effectId": 19993, "name": "Redblade"},
            {"effectId": 20051, "name": "Brinerot"},
        ],
    }
    unrelated = {"options": [{"effectId": 19007, "name": "Redblade"}]}
    (root / "tree.json").write_text(json.dumps({"nodes": {"635": lesson, "1": unrelated}}))
    with GamedataDB() as db:
        checks = _probe_warband_1_0(_load_probe_context(db, tmp_path))
    assert [ok for _, ok, _ in checks] == [False, False, True]


def test_layer4_verify_mechanics_uses_dynamic_tree_and_1_0_probes(tmp_path: Path) -> None:
    raw_facts = json.loads(
        (REPO_ROOT / "data" / "mechanics_facts.json").read_text(encoding="utf-8")
    )
    temp_db_path = _build_temp_mechanics_db(tmp_path, raw_facts, name="verify_1_0.sqlite")

    # 1. Live 0.5.5 SQLite + PoB2 stays green (conflict_count == 0)
    with GamedataDB() as live_db:
        rep_live_sql = verify_mechanics(live_db)
        assert rep_live_sql.conflict_count == 0

    # 2. Updated mechanics_facts.json against live PoB2 stays green & surfaces pending data probes
    with GamedataDB(temp_db_path, auto_sync=False) as db:
        rep_live = verify_mechanics(db)
        assert rep_live.conflict_count == 0
        if rep_live.pob2_available:
            from poe2brain.pob.bridge import has_native_pob2_1_0_data

            by_slug = {c.slug: c for c in rep_live.cards}
            if has_native_pob2_1_0_data():
                # Native 1.0 PoB2 export verifies Poison/Bleed/Ignite/Impale directly
                assert by_slug["poison_impale_armour_break_freeze_pin_1_0"].status == "verified"
                assert by_slug["poison_impale_armour_break_freeze_pin_1_0"].pending_1_0_probes == []
                assert by_slug["ignite_flammability_system"].status == "verified"
                assert by_slug["ignite_flammability_system"].pending_1_0_probes == []
            else:
                assert by_slug["poison_impale_armour_break_freeze_pin_1_0"].pending_1_0_probes
                assert any(
                    "BasePoisonDuration == 4" in p
                    for p in by_slug["poison_impale_armour_break_freeze_pin_1_0"].pending_1_0_probes
                )
                assert by_slug["ignite_flammability_system"].pending_1_0_probes
                assert by_slug["charms_replace_utility_flasks"].pending_1_0_probes
            assert by_slug["classes_released_vs_1_0_upcoming"].status == "verified"
            assert by_slug["pain_attunement_and_1_0_keystones_rework"].status == "verified"

        # 3. Synthetic PoB2 1_0 checkout (NO 0_5 dir -> proves dynamic resolve_tree_source!)
        fake_pob = tmp_path / "pob2_1_0"
        (fake_pob / "src" / "Data").mkdir(parents=True)
        (fake_pob / "src" / "Modules").mkdir(parents=True)
        (fake_pob / "src" / "TreeData" / "1_0").mkdir(parents=True)

        (fake_pob / "src" / "Data" / "Misc.lua").write_text(
            '["BasePoisonDuration"] = 4,\n'
            '["BaseIgniteDuration"] = 5,\n'
            '["ImpaleMaximumStacks"] = 20,\n'
            '["base_critical_hit_damage_bonus"] = 100,\n',
            encoding="utf-8",
        )
        (fake_pob / "src" / "Modules" / "CalcPerform.lua").write_text(
            'enemyDB:NewMod("DamageTaken", "INC", effect, "Withered", ModFlag.Dot)\n'
            'if enemyDB:Flag(nil, "Condition:ArmourFullyBroken") then\n'
            "  local effect = 25 * (1 + 0)\n"
            'local charmLimit = m_min(modDB:Sum("BASE", nil, "CharmLimit"), 6)\n'
            'if modDB:Flag(nil, "UmbralWell") then\n'
            '  if variantId == "SkeletalFrostMage" then\n'
            '    modDB:NewMod("DamageGainAsCold", "BASE", 10)\n'
            "  end\n"
            '  if variantId == "SkeletalCleric" then\n'
            '    modDB:NewMod("EnergyShield", "INC", 15)\n'
            "  end\n"
            "end\n",
            encoding="utf-8",
        )
        (fake_pob / "src" / "Modules" / "ConfigOptions.lua").write_text(
            "enemyCriticalWeaknessStacks = { defaultPlaceholderState = 10 }\n",
            encoding="utf-8",
        )
        (fake_pob / "src" / "TreeData" / "1_0" / "tree.json").write_text(
            json.dumps(
                {
                    "classes": [
                        "Warrior",
                        "Ranger",
                        "Huntress",
                        "Mercenary",
                        "Sorceress",
                        "Witch",
                        "Monk",
                        "Druid",
                        "Duelist",
                        "Shadow",
                    ],
                    "ascendancies": [
                        "Blood Mage",
                        "The Knight",
                        "The Master at Arms",
                        "The Assassin",
                        "The Infiltrator",
                    ],
                    "nodes": [
                        "Sanguimancy",
                        "Withering Disintegration",
                        "Indomitable Will",
                        "Emergency Aid",
                        "Trarthan Ingenuity",
                        "Arcane Archery",
                        "Embrace the Night",
                        "Beidat's Gaze",
                        "Beidat's Hand",
                        "Beidat's Will",
                        "Altered Flesh",
                        "Instruments of Power",
                        "50% reduced bonuses gained from Equipped Focus",
                        "Whoever Pays Best",
                    ],
                }
            ),
            encoding="utf-8",
        )

        rep_1_0 = verify_mechanics(db, topic="withered", pob2_dir=fake_pob)
        assert rep_1_0.conflict_count == 0
        w_card = next(
            c
            for c in rep_1_0.cards
            if c.slug == "withered_1_0_dot_only_and_withering_disintegration"
        )
        assert w_card.status == "verified"
        assert w_card.pending_1_0_probes == []

        rep_1_0_poison = verify_mechanics(db, topic="impale", pob2_dir=fake_pob)
        assert rep_1_0_poison.conflict_count == 0
        poison_card = next(
            c for c in rep_1_0_poison.cards if c.slug == "poison_impale_armour_break_freeze_pin_1_0"
        )
        assert poison_card.status == "verified"
        assert poison_card.checks_passed == 3

        rep_1_0_cls = verify_mechanics(db, topic="classes", pob2_dir=fake_pob)
        assert rep_1_0_cls.conflict_count == 0
        cls_card = next(
            c for c in rep_1_0_cls.cards if c.slug == "classes_released_vs_1_0_upcoming"
        )
        assert cls_card.status == "verified"

        rep_1_0_ks = verify_mechanics(db, topic="pain attunement", pob2_dir=fake_pob)
        assert rep_1_0_ks.conflict_count == 0
        ks_card = next(
            c for c in rep_1_0_ks.cards if c.slug == "pain_attunement_and_1_0_keystones_rework"
        )
        assert ks_card.status == "verified"

        # 4. Stale 0.5.5 (2s) OR wrong CN-leak (3s) Poison duration in a 1_0 checkout MUST fail
        for bad_poison_dur in (2, 3):
            (fake_pob / "src" / "Data" / "Misc.lua").write_text(
                f'["BasePoisonDuration"] = {bad_poison_dur},\n["ImpaleMaximumStacks"] = 20,\n',
                encoding="utf-8",
            )
            rep_bad = verify_mechanics(db, topic="impale", pob2_dir=fake_pob)
            assert rep_bad.conflict_count >= 1


def test_layer4_benchmark_official_1_0_eval_cases_pass_and_catch_traps() -> None:
    bench = json.loads((REPO_ROOT / "benchmarks" / "poe2_bench.json").read_text(encoding="utf-8"))
    assert bench["patch"] == "1.0.0"
    assert bench["league"] == "Conquerors of Wraeclast"
    assert "official_1_0_source" in bench
    assert OFFICIAL_1_0_PN_URL in bench["official_1_0_source"]
    assert "official_1_0_questions" not in bench
    all_q = bench["questions"]
    assert len(all_q) == 31
    q_list = [q for q in all_q if int(q["id"][1:]) >= 23]
    assert len(q_list) == 9
    assert [q["id"] for q in q_list] == [
        "Q23",
        "Q24",
        "Q25",
        "Q26",
        "Q27",
        "Q28",
        "Q29",
        "Q30",
        "Q31",
    ]

    for q in q_list:
        assert q.get("preliminary") is False
        scored = score_answer(q, q["ground_truth_summary"])
        assert scored["passed"], f"{q['id']} ground truth failed: {scored}"
        assert not scored["hallucinated"], f"{q['id']} triggered trap on ground truth: {scored}"

    by_id = {q["id"]: q for q in q_list}
    # Verify 0.5.x relapse & CN-leak back-translation hallucination traps trigger cleanly
    assert score_answer(
        by_id["Q23"], "Duelist gets Knight and Weaponmaster; Shadow gets Assassin and Stalker."
    )["hallucinated"]
    assert score_answer(
        by_id["Q24"],
        "Withered still grants 5% increased Chaos Damage taken by default, or allocate the "
        "Withering Collapse keystone. Critical Weakness adds +0.5% to base Critical Hit Chance "
        "up to 20 stacks.",
    )["hallucinated"]
    assert score_answer(
        by_id["Q25"],
        "Totems do not charge player mana per cast and each totem has its own independent "
        "cooldown. Corrupted Blood is a stacking Physical Damage over Time debuff.",
    )["hallucinated"]
    assert score_answer(
        by_id["Q26"],
        "Belt implicits still roll +1-3 Charm slots, and Round Shields now grant Parry.",
    )["hallucinated"]
    assert score_answer(
        by_id["Q27"],
        "A 3-normal + 1-Desecrated Rare still works for Fracturing Orb. Odur's Legacy runes work.",
    )["hallucinated"]
    assert score_answer(
        by_id["Q28"],
        "New 1.0 Martial Weapons still roll flat +4.41-5% crit, and "
        "Against the Darkness grants +6-8 Spirit per Keystone.",
    )["hallucinated"]
    assert score_answer(
        by_id["Q29"],
        "Tablet Waystone Quantity still multiplies Crisis Fragment drops, "
        "Gas Clouds still auto-detonate on Ignited enemies, and Sorcery Ward still caps at 32,000.",
    )["hallucinated"]
    assert score_answer(
        by_id["Q30"],
        "Poison base duration increases to 3s, Exposure remains -20%, and "
        "Chayula still grants Volatility.",
    )["hallucinated"]
    assert score_answer(
        by_id["Q31"],
        "Pain Attunement still grants 30% less Critical Damage Bonus on Full Life, "
        "Reforging Bench is renamed to Forgemaster's Workbench, and "
        "1.0 Staves still roll +6 Spell Skills as a Suffix.",
    )["hallucinated"]


def test_deep_1_0_mechanics_cards_sqlite_retrieval_and_zero_conflicts() -> None:
    """Verify all 9 deep 1.0.0 mechanics cards are synced in poe2.sqlite with 0 probe conflicts."""
    with GamedataDB() as db:
        expected_queries: tuple[tuple[str, str, tuple[str, ...]], ...] = (
            (
                "abyssal_lich_umbral_well",
                "abyssal lich umbral well frost mage cleric",
                ("10%", "Extra Cold", "15%", "-16.4%", "Unwilling Offering", "Bone Offering"),
            ),
            (
                "varashta_instruments_of_power",
                "varashta instruments of power focus augments",
                ("50%", "Augments", "Arcane Archery", "Wand"),
            ),
            (
                "crossbow_reload_and_2h_scaling",
                "crossbow reload speed 2h scaling quiver",
                ("twice", "1.3x", "9%", "Quivers"),
            ),
            (
                "companion_survivability_1_0",
                "companion max res block revive hellhound emergency aid",
                ("75%", "50%", "15-second", "Loyal Hellhound", "Emergency Aid"),
            ),
            (
                "infernalist_1_0_overhaul",
                "infernalist pyromantic pact loyal pack covenant beidat",
                (
                    "Pyromantic Pact",
                    "Loyal Pack",
                    "Vassal of K'Tash",
                    "Covenant of Ghorr",
                    "99%",
                    "34%",
                ),
            ),
            (
                "rakiata_rake_and_support_overhaul",
                "rakiata flow arakaali lust rake brutality chaos attunement",
                ("Empowered", "40%", "320%", "Rake", "Chain", "Brutality", "Chaos Attunement"),
            ),
            (
                "quality_50_cap_and_breach_craft",
                "50% quality cap essence of the breach ring fox idol",
                (
                    "50%",
                    "Gemling",
                    "Breach Ring",
                    "Vaal Catalysing Infuser",
                    "Fox Idol",
                    "Socket-Bound",
                ),
            ),
            (
                "anti_synergy_traps_1_0",
                "pragmatism sacred flow coward legacy pain attunement anti-synergy",
                (
                    "Sacred Flow",
                    "Legacy of Elevore",
                    "Mind Phylacteries",
                    "Coward's Legacy",
                    "Blood Price",
                    "Embrace the Night",
                ),
            ),
            (
                "tactician_glory_and_opening_blows",
                "tactician whoever pays best glory opening blows",
                ("double", "100", "65%", "80%", "90%", "95%"),
            ),
        )
        for slug, query, needles in expected_queries:
            res = explain_mechanic(db, query, limit=4)
            hit = next((f for f in res.facts if f.slug == slug), None)
            got_slugs = [f.slug for f in res.facts]
            assert hit is not None, f"Query {query!r} failed to retrieve {slug} (got {got_slugs})"
            for nd in needles:
                assert nd in hit.poe2_live_rule, f"{slug} missing {nd!r}"
            assert "https://pathofexile2.com/community/post/683" in (hit.source_ref or "")

        # Verify updated Uniques card reflects Pledge of Absolution & Dec 8 additions
        uniq_res = explain_mechanic(db, "pledge of absolution candlemaker venopuncture", limit=4)
        u_hit = next(
            (f for f in uniq_res.facts if f.slug == "uniques_1_0_major_reworks_and_spirit_nerfs"),
            None,
        )
        assert u_hit is not None
        for nd in (
            "Pledge of Absolution",
            "Candlemaker's Incinerate",
            "Venopuncture",
            "Strugglescream",
            "Runemastered Lace Hood",
            "Benevolence",
            "Graveturn Bell",
            "Sable Edge",
            "Vile Communion",
        ):
            assert nd in u_hit.poe2_live_rule, f"Uniques card missing {nd!r}"

        # Full verify_mechanics must have 0 conflicts and verify new probes
        rep = verify_mechanics(db)
        assert rep.conflict_count == 0, f"Conflicts: {rep.conflicts}"
        by_slug = {c.slug: c for c in rep.cards}
        for probed in (
            "abyssal_lich_umbral_well",
            "varashta_instruments_of_power",
            "infernalist_1_0_overhaul",
            "quality_50_cap_and_breach_craft",
            "tactician_glory_and_opening_blows",
        ):
            assert probed in by_slug
            assert by_slug[probed].status == "verified", f"{probed}: {by_slug[probed]}"


def test_1_0_new_ascendancy_redtext_triage_and_arcane_archery_wording() -> None:
    cases = (
        (
            "Master at Arms",
            "pob2_1_0_redtext_ascendancy_master_at_arms",
            ["Manifold Master", "Molten Offering"],
            "3rd Weapon Set",
        ),
        (
            "Knight",
            "pob2_1_0_redtext_ascendancy_knight",
            ["Honourbound", "Righteous Bastion"],
            "Valour",
        ),
        (
            "Assassin",
            "pob2_1_0_redtext_ascendancy_assassin",
            ["Prospero's Blade", "Lethal Venom"],
            "Prospero's Coins",
        ),
        (
            "Infiltrator",
            "pob2_1_0_redtext_ascendancy_infiltrator",
            ["Target: Cadigan's Forge", "Target: Maligaro's Workshop"],
            "Runic Ward",
        ),
    )
    for asc_name, expected_code, notables, expected_phrase in cases:
        stats = _sample_stats(ascendancy_name=asc_name, ascendancy_notables=notables)
        warns_en = _detect_pob2_1_0_calc_drift(
            stats,
            None,
            loaded_tree_version="1_0",
            has_native_1_0_data=False,
            lang="en",
        )
        hit_en = next((w for w in warns_en if w.code == expected_code), None)
        assert hit_en is not None, f"Missing red-text triage warning for {asc_name}"
        assert expected_phrase in hit_en.reason
        for nb in notables:
            assert nb in hit_en.reason

        warns_zh = _detect_pob2_1_0_calc_drift(
            stats,
            None,
            loaded_tree_version="1_0",
            has_native_1_0_data=False,
            lang="zh-CN",
        )
        hit_zh = next((w for w in warns_zh if w.code == expected_code), None)
        assert hit_zh is not None and "红字" in hit_zh.reason

        # Auto-retires cleanly once native 1.0 `.datc64` data lands
        assert (
            _detect_pob2_1_0_calc_drift(
                stats,
                None,
                loaded_tree_version="1_0",
                has_native_1_0_data=True,
            )
            == []
        )

    # Verify verbatim GGG 1.0 tree node 55208 wording ("50% less") in bundled JSON truth
    raw_facts = json.loads(
        (REPO_ROOT / "data" / "mechanics_facts.json").read_text(encoding="utf-8")
    )
    facts_by_slug = {f["slug"]: f for f in raw_facts}
    for slug in ("pain_attunement_and_1_0_keystones_rework", "varashta_instruments_of_power"):
        rule = facts_by_slug[slug]["poe2_live_rule"]
        assert "50% less bonuses gained from Equipped Wand" in rule
        assert "50% reduced bonuses gained from Equipped Wand" not in rule

    deltas = json.loads((REPO_ROOT / "data" / "patch_1_0_deltas.json").read_text(encoding="utf-8"))
    entries = deltas.get("entries") if isinstance(deltas, dict) else deltas
    aa = next(e for e in entries if e["id"] == "keystone:arcane_archery")
    assert "50% less bonuses gained from Equipped Wand" in aa["summary"]
    assert all("50% reduced" not in d for d in aa["details"])


def test_unpacked_rules_and_exact_topics_in_both_search_paths(tmp_path: Path) -> None:
    from poe2brain.cli import _fast_wiki

    facts = json.loads((REPO_ROOT / "data/mechanics_facts.json").read_text(encoding="utf-8"))
    rules = {f["slug"]: f["poe2_live_rule"] for f in facts}
    for slug in ("glory_mechanic_and_pob2_limits", "tactician_glory_and_opening_blows"):
        for term in ("100 Glory", "100% of monster Power", "50% less", "0.5s", "15s", "2 Glory/s"):
            assert term in rules[slug]
    for slug, terms in {
        "light_stun_vs_heavy_stun_mechanics": ("35%", "cannot Block, Deflect or Evade"),
        "passive_block_cap_50_and_active_block": ("prevents Light Stun", "cannot Evade"),
        "duelist_stances_valour_parry_1_0": ("off-hand", "parry_dagger", "parry_sword_twohand"),
        "poison_impale_armour_break_freeze_pin_1_0": ("4s on players", "stores 5%"),
        "necrotic_poison_decay_opening_blows_exposure_1_0": ("cannot spread", "#2727", "15% less"),
        "ascendancy_1_0_witch_monk_sorc_shadow": ("Way of the Stonefist", "39595"),
        "evasion_spells_and_acrobatics": ("1 Rage/s per 4 Rage spent Recently",),
        "pain_attunement_and_1_0_keystones_rework": ("14226", "DNT"),
        "keystones_damage_resources_minions_1_0": ("44017", "45202", "75 Spirit"),
        "ascendancy_1_0_lich_monk_huntress_deep": ("33%", "60%", "Idolatry"),
        "conquerors_factions_castles_troops_1_0": ("Varric", "Waystone", "Morukoa", "Aligned"),
    }.items():
        for term in terms:
            assert term in rules[slug], (slug, term)
    path = _build_temp_mechanics_db(tmp_path, facts)
    expected = {
        "Warband": "ascendancy_1_0_warband_knight_shadow_deep",
        "Killstreak": "ascendancy_1_0_warband_knight_shadow_deep",
        "Oasis": "keystones_recovery_survival_1_0",
        "Vaal Pact": "keystones_recovery_survival_1_0",
        "Penetration": "resistances_penetration_leech_ailments_crit_1_0",
        "Guard": "resistances_penetration_leech_ailments_crit_1_0",
    }
    with (
        GamedataDB(path) as db,
        patch.object(_fast_wiki, "_fast_gamedata_db_path", return_value=str(path)),
        patch.object(_fast_wiki, "_fast_preferred_lang", return_value="en"),
    ):
        for topic, slug in expected.items():
            full_result = explain_mechanic(db, topic, limit=1)
            assert full_result.facts[0].slug == slug
            out = tmp_path / f"{topic}.json"
            rc = _fast_wiki._fast_wiki_mechanic(
                [topic, "--limit", "1", "--json"],
                compact=False,
                full=False,
                fields_raw=[],
                json_out=str(out),
                max_bytes=None,
            )
            # Exact keystone/gem/unique names defer to the entity-aware full path.
            assert rc == (None if full_result.entity is not None else 0)
            if rc == 0:
                assert json.loads(out.read_text(encoding="utf-8"))["facts"][0]["slug"] == slug
        report = verify_mechanics(db)
        assert report.conflict_count == 0
        assert report.checked_cards == len(facts) + 1
        if report.pob2_available:
            checks = {c.slug: c.checks_passed for c in report.cards}
            assert checks[expected["Guard"]] == 2
            assert checks[expected["Warband"]] == 3
            assert checks["necrotic_poison_decay_opening_blows_exposure_1_0"] == 1
