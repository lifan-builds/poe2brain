# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for PoE2 1.0 preliminary Mechanic-Delta Engine & auto-disabling PoB2 drift warnings."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from benchmarks.scorer import score_answer  # noqa: E402

from poe2brain.cli import app  # noqa: E402
from poe2brain.knowledge.db import GamedataDB  # noqa: E402
from poe2brain.knowledge.mechanics import (  # noqa: E402
    MECHANIC_HINT_TERMS,
    explain_mechanic,
    touches_mechanics,
    verify_mechanics,
)
from poe2brain.models.builds import ActiveSkillTelemetry, BuildStats, StrippedPobFlag  # noqa: E402
from poe2brain.pob.audit import (  # noqa: E402
    _CHARM_SLOT_RE,
    _detect_pob2_1_0_calc_drift,
    _filter_unparsed_modifiers,
    is_pob2_1_0_calc_drift_active,
)
from poe2brain.pob.hc_audit import _evaluate_hc_rip_risks  # noqa: E402

DEDICATED_1_0_SLUGS = (
    "withered_1_0_dot_only_and_withering_collapse",
    "critical_weakness_1_0_flat_total_crit",
    "local_weapon_crit_1_0_percent_increased",
    "totems_1_0_player_cost_and_shared_cooldowns",
    "corrupted_blood_1_0_stored_life_loss_doubler",
    "poison_impale_armour_break_freeze_pin_1_0",
    "shield_split_dual_wield_radius_keystones_1_0",
)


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


def test_layer1_mechanics_facts_json_and_sqlite_have_preliminary_1_0_deltas() -> None:
    facts_path = REPO_ROOT / "data" / "mechanics_facts.json"
    raw_facts = json.loads(facts_path.read_text(encoding="utf-8"))
    by_slug = {f["slug"]: f for f in raw_facts}
    assert len(by_slug) == len(raw_facts), "Duplicate slugs in mechanics_facts.json"

    for slug in DEDICATED_1_0_SLUGS:
        assert slug in by_slug, f"Missing 1.0 delta card: {slug}"
        card = by_slug[slug]
        assert card["changed_in_patch"] == "1.0.0"
        assert card["prior_rule_0_5"]
        assert card["pob2_calc_status"] == "stale_until_pob2_1_0"
        assert card["preliminary"] is True
        assert "Preliminary 1.0.0 CN patch notes" in card["source_ref"]

    # Official EN names verified (and zero stale back-translations)
    all_text = json.dumps(raw_facts, ensure_ascii=False)
    for official in (
        "Master-at-Arms",
        "Infiltrator",
        "Round Shields",
        "Withering Collapse",
        "Indomitable Will",
        "Aldur's Legacies",
        "Fully Broken Armour",
        "Sundered Armour",
        "Riven Armour",
        "Fractured",
        "Storm Rune",
    ):
        assert official in all_text, f"Missing official EN term: {official}"

    for bad_name in (
        "Odur's Legacy",
        "Withered Collapse",
        "Unyielding Will",
        "Tempest Rune",
        "Desert/Glacial/Tempest",
    ):
        assert bad_name not in all_text, f"Found unverified back-translation: {bad_name}"

    # Regression checks from #52 mechanics audit
    wither_card = by_slug["withered_1_0_dot_only_and_withering_collapse"]
    for needle in (
        "Chaos damage",
        "Ailment Threshold",
        "Withering Presence",
        "Pact of Ghorr",
        "His Foul Emergence",
    ):
        assert needle in wither_card["poe2_live_rule"], f"Missing Withered caveat: {needle}"
    assert "via zero-penalty Withering Touch" not in wither_card["poe1_or_stale_trap"]

    cb_card = by_slug["corrupted_blood_1_0_stored_life_loss_doubler"]
    assert "DoT ticks" in cb_card["poe2_live_rule"]
    assert "1,550" in cb_card["poe2_live_rule"]

    impale_card = by_slug["poison_impale_armour_break_freeze_pin_1_0"]
    assert "NOT affected by any damage modifiers" in impale_card["poe2_live_rule"]
    assert "additional increased" in impale_card["poe2_live_rule"]

    keystone_card = by_slug["shield_split_dual_wield_radius_keystones_1_0"]
    assert "You have no Spirit" in keystone_card["poe2_live_rule"]
    assert "mutually exclusive" in keystone_card["poe2_live_rule"]

    # Verify synced SQLite + CLI fast-path output for `poe2 wiki mechanic "withered" --json`
    with GamedataDB() as db:
        expl = explain_mechanic(db, "withered")
        assert expl.facts
        top = expl.facts[0]
        assert top.slug == "withered_1_0_dot_only_and_withering_collapse"
        assert top.changed_in_patch == "1.0.0"
        assert top.prior_rule_0_5 and "Chaos Damage" in top.prior_rule_0_5
        assert top.pob2_calc_status == "stale_until_pob2_1_0"
        assert top.preliminary is True
        assert "Withering Collapse" in top.poe2_live_rule

    runner = CliRunner()
    res = runner.invoke(app, ["wiki", "mechanic", "withered", "--json"])
    assert res.exit_code == 0, res.output
    payload = json.loads(res.stdout)
    assert payload["facts"][0]["slug"] == "withered_1_0_dot_only_and_withering_collapse"
    assert payload["facts"][0]["changed_in_patch"] == "1.0.0"
    assert payload["facts"][0]["preliminary"] is True
    assert payload["facts"][0]["pob2_calc_status"] == "stale_until_pob2_1_0"
    assert payload["facts"][0]["prior_rule_0_5"]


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


def test_layer2_drift_gate_silent_on_0_5_5_active_via_env_and_auto_disables_on_1_0(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("POE2BRAIN_LIVE_PATCH", raising=False)
    assert is_pob2_1_0_calc_drift_active(live_patch="0.5.5", loaded_tree_version="0_5") is False
    assert is_pob2_1_0_calc_drift_active(live_patch="1.0.0", loaded_tree_version="0_5") is True
    assert is_pob2_1_0_calc_drift_active(live_patch="1.0.0", loaded_tree_version="1_0") is False
    assert is_pob2_1_0_calc_drift_active(live_patch="1.0.0", loaded_tree_version="1_0_0") is False

    monkeypatch.setenv("POE2BRAIN_LIVE_PATCH", "1.0.0")
    assert is_pob2_1_0_calc_drift_active(loaded_tree_version="0_5") is True
    assert is_pob2_1_0_calc_drift_active(loaded_tree_version="1_0") is False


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
            "runes": ["Liberation Rune"],
        },
        {
            "slot": "Weapon 2",
            "rarity": "RARE",
            "type": "Shield",
            "baseName": "Baroque Round Shield",
            "name": "Iron Round Shield",
            "raw": "Rarity: RARE\nIron Round Shield\nBaroque Round Shield\n",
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

    # Zero noise on live 0.5.5 default
    assert (
        _detect_pob2_1_0_calc_drift(
            stats,
            skills_block,
            items=items,
            buff_provenance={"CriticalWeakness": ["Eye of Winter"], "PowerCharges": ["Tree"]},
            active_skill_telemetry=telemetry,
            config_input={"multiplierWitheredStackCount": 10},
            live_patch="0.5.5",
            loaded_tree_version="0_5",
        )
        == []
    )

    # Auto-disables once PoB2 1_0 ships
    assert (
        _detect_pob2_1_0_calc_drift(
            stats,
            skills_block,
            items=items,
            buff_provenance={"CriticalWeakness": ["Eye of Winter"], "PowerCharges": ["Tree"]},
            active_skill_telemetry=telemetry,
            config_input={"multiplierWitheredStackCount": 10},
            live_patch="1.0.0",
            loaded_tree_version="1_0",
        )
        == []
    )

    # Active when live_patch >= 1.0.0 and loaded_tree_version < 1_0
    warns = _detect_pob2_1_0_calc_drift(
        stats,
        skills_block,
        items=items,
        buff_provenance={"CriticalWeakness": ["Eye of Winter"], "PowerCharges": ["Tree"]},
        stripped_flags=[StrippedPobFlag(flag="config:multiplierWitheredStackCount", raw_value=10)],
        active_skill_telemetry=telemetry,
        config_input={"multiplierWitheredStackCount": 10},
        live_patch="1.0.0",
        loaded_tree_version="0_5",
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
        assert "Preliminary 1.0.0 CN patch notes" in by_code[expected_code].reason

    # Verify exact Withered 10-stack de-inflation math (1 / 1.50 = 0.667x, -33.3%)
    wither_reason = by_code["pob2_1_0_drift_withered_chaos_hit"].reason
    assert "0.667x" in wither_reason and "-33.3%" in wither_reason
    assert "Withering Collapse" in wither_reason

    # Verify triple-Beidat 75% -> 99% math
    assert "75% -> 99%" in by_code["pob2_1_0_drift_infernalist_beidat"].reason

    # Verify Withered Chaos Hit warning suppresses when Withering Collapse is allocated
    stats_wc = _sample_stats(keystones=["Withering Collapse"])
    warns_wc = _detect_pob2_1_0_calc_drift(
        stats_wc,
        None,
        config_input={"multiplierWitheredStackCount": 10},
        live_patch="1.0.0",
        loaded_tree_version="0_5",
    )
    assert all(w.code != "pob2_1_0_drift_withered_chaos_hit" for w in warns_wc)


def test_layer2_1_0_hotfix_precision_warnings() -> None:
    stats = _sample_stats(
        keystones=["Embrace the Night"],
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
        }
    ]
    warns = _detect_pob2_1_0_calc_drift(
        stats,
        skills_block,
        items=items,
        live_patch="1.0.0",
        loaded_tree_version="0_5",
    )
    by_code = {w.code: w for w in warns}

    wt = by_code["pob2_1_0_drift_withering_touch"].reason
    assert "Chaos damage" in wt and "Ailment Threshold" in wt and "Withering Presence" in wt

    derange = by_code["pob2_1_0_drift_derange"].reason
    assert "100% of their Mana Cost" in derange and "Energy Shield" in derange

    cl = by_code["pob2_1_0_drift_cowards_legacy"].reason
    assert "Despair" in cl and "Pain Attunement" in cl and "0.91" in cl

    etn = by_code["pob2_1_0_drift_embrace_the_night"].reason
    assert "You have no Spirit" in etn and "Blink" in etn and "Ghost Dance" in etn


def test_layer2_hc_audit_corrupted_blood_2x_and_6_charm_slots() -> None:
    stats = _sample_stats(life=2000.0, life_unreserved=1900.0, life_regen=10.0)
    risks_05, _, _ = _evaluate_hc_rip_risks(
        stats,
        live_patch="0.5.5",
        loaded_tree_version="0_5",
    )
    assert all(
        r.risk_id not in ("corrupted_blood_1_0_burst_doubler", "charm_slots_1_0_capacity")
        for r in risks_05
    )

    risks_10_drift, _, _ = _evaluate_hc_rip_risks(
        stats,
        items=[{"slot": "Charm 1", "name": "Staunching Charm"}],
        live_patch="1.0.0",
        loaded_tree_version="0_5",
    )
    by_id = {r.risk_id: r for r in risks_10_drift}
    assert "corrupted_blood_1_0_burst_doubler" in by_id
    assert by_id["corrupted_blood_1_0_burst_doubler"].severity == "high"
    assert "1,000" in by_id["corrupted_blood_1_0_burst_doubler"].title
    assert "Preliminary 1.0.0 CN patch notes" in by_id["corrupted_blood_1_0_burst_doubler"].summary
    assert "charm_slots_1_0_capacity" in by_id

    # Auto-disables once PoB2 1_0 ships
    risks_10_ready, _, _ = _evaluate_hc_rip_risks(
        stats,
        live_patch="1.0.0",
        loaded_tree_version="1_0",
    )
    assert all(
        r.risk_id not in ("corrupted_blood_1_0_burst_doubler", "charm_slots_1_0_capacity")
        for r in risks_10_ready
    )


def test_layer4_verify_mechanics_uses_dynamic_tree_and_1_0_probes(tmp_path: Path) -> None:
    # 1. Live 0.5.5 PoB2 stays green (conflict_count == 0) while surfacing pending_1_0_probes
    with GamedataDB() as db:
        rep_live = verify_mechanics(db)
        assert rep_live.conflict_count == 0
        if rep_live.pob2_available:
            by_slug = {c.slug: c for c in rep_live.cards}
            assert by_slug["withered_1_0_dot_only_and_withering_collapse"].pending_1_0_probes
            assert by_slug["poison_impale_armour_break_freeze_pin_1_0"].pending_1_0_probes
            assert by_slug["charms_replace_utility_flasks"].pending_1_0_probes
            assert by_slug["classes_released_vs_1_0_upcoming"].pending_1_0_probes

        # 2. Synthetic PoB2 1_0 checkout (NO 0_5 dir at all -> proves resolve_tree_source fix!)
        fake_pob = tmp_path / "pob2_1_0"
        (fake_pob / "src" / "Data").mkdir(parents=True)
        (fake_pob / "src" / "Modules").mkdir(parents=True)
        (fake_pob / "src" / "TreeData" / "1_0").mkdir(parents=True)

        (fake_pob / "src" / "Data" / "Misc.lua").write_text(
            '["BasePoisonDuration"] = 3,\n'
            '["ImpaleMaximumStacks"] = 20,\n'
            '["base_critical_hit_damage_bonus"] = 100,\n',
            encoding="utf-8",
        )
        (fake_pob / "src" / "Modules" / "CalcPerform.lua").write_text(
            'enemyDB:NewMod("DamageTaken", "INC", effect, "Withered", ModFlag.Dot)\n'
            'if enemyDB:Flag(nil, "Condition:ArmourFullyBroken") then\n'
            '  local effect = 25 * (1 + 0)\n'
            'local charmLimit = m_min(modDB:Sum("BASE", nil, "CharmLimit"), 6)\n',
            encoding="utf-8",
        )
        (fake_pob / "src" / "Modules" / "ConfigOptions.lua").write_text(
            'enemyCriticalWeaknessStacks = { defaultPlaceholderState = 10 }\n',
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
                        "Knight",
                        "Master-at-Arms",
                        "Assassin",
                        "Infiltrator",
                    ],
                    "nodes": ["Sanguimancy", "Withering Collapse", "Indomitable Will"],
                }
            ),
            encoding="utf-8",
        )

        rep_1_0 = verify_mechanics(db, topic="withered", pob2_dir=fake_pob)
        assert rep_1_0.conflict_count == 0
        assert rep_1_0.cards[0].status == "verified"
        assert rep_1_0.cards[0].pending_1_0_probes == []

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

        # 3. Stale 0.5.5 constants inside a 1_0 checkout MUST fail loudly as conflicts
        (fake_pob / "src" / "Data" / "Misc.lua").write_text(
            '["BasePoisonDuration"] = 2,\n["ImpaleMaximumStacks"] = 60,\n',
            encoding="utf-8",
        )
        rep_bad = verify_mechanics(db, topic="impale", pob2_dir=fake_pob)
        assert rep_bad.conflict_count >= 1


def test_layer4_benchmark_preliminary_1_0_eval_cases_pass_and_catch_traps() -> None:
    bench = json.loads((REPO_ROOT / "benchmarks" / "poe2_bench.json").read_text(encoding="utf-8"))
    assert "preliminary_1_0_source" in bench
    q_list = bench["preliminary_1_0_questions"]
    assert len(q_list) == 7
    assert [q["id"] for q in q_list] == ["Q23", "Q24", "Q25", "Q26", "Q27", "Q28", "Q29"]

    for q in q_list:
        assert q.get("preliminary") is True
        scored = score_answer(q, q["ground_truth_summary"])
        assert scored["passed"], f"{q['id']} ground truth failed: {scored}"
        assert not scored["hallucinated"], f"{q['id']} triggered trap on ground truth: {scored}"

    by_id = {q["id"]: q for q in q_list}
    # Verify 0.5.x relapse & bad-translation hallucination traps trigger cleanly
    assert score_answer(
        by_id["Q23"], "Duelist gets Knight and Weaponmaster; Shadow gets Assassin and Stalker."
    )["hallucinated"]
    assert score_answer(
        by_id["Q24"],
        "Withered still grants 5% increased Chaos Damage taken by default. "
        "Critical Weakness adds +1% to base Critical Hit Chance up to 20 stacks.",
    )["hallucinated"]
    assert score_answer(
        by_id["Q25"],
        "Totems do not charge player mana per cast and each totem has its own independent "
        "cooldown. Corrupted Blood is a stacking Physical Damage over Time debuff.",
    )["hallucinated"]
    assert score_answer(
        by_id["Q26"],
        "Belt implicits still roll +1-3 Charm slots, and Round Shields still grant Raise Shield.",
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
