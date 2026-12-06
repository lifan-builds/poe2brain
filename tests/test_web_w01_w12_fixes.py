# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for Track 1 fixes: W01 (poe2.re Regex) & W12 (Sekhema 18-slot Altar & Trials)."""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.regex import (
    EXPEDITION_MOD_POOL,
    EXPEDITION_REGEX_PRESETS,
    build_poe2_regex,
    evaluate_poe2_search_regex,
    get_mod_catalog,
)
from poe2brain.knowledge.relic import (
    ALTAR_PRESET_BLOCKED_CELLS,
    ALTAR_PRESETS,
    POE2_HONOUR_RESISTANCE_CAP,
    pack_relics,
    parse_blocked_cells,
    plan_relic_loadout,
    plan_relics,
    run_relic_tool,
)
from poe2brain.knowledge.service import KnowledgeService

REPO_ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# W01a — Waystone Hazard Aliases, Unresolved Terms & 50-Char Budget Packing
# ---------------------------------------------------------------------------


def test_w01a_waystone_hazard_aliases_zero_fn_zero_fp() -> None:
    res = build_poe2_regex(
        domain="waystone",
        exclude=[
            "minus max res",
            "monster crit",
            "less recovery",
            "elemental penetration",
        ],
        max_chars=50,
    )
    assert res.within_client_limit is True
    assert res.char_length <= 50
    assert res.false_negatives == 0
    assert res.false_positives == 0
    assert res.unresolved_terms == []
    assert res.omitted_clauses == []
    assert res.regex.startswith('!"')

    # Verify exact 0% FN / 0% FP across EVERY real Waystones_top_tier normal mod in SQLite.
    cat = get_mod_catalog()
    ws_top = cat.rows_for_slugs(["Waystones_top_tier"], include_special_pools=False)
    target_mtypes = {
        "MapPlayerMaximumResists",
        "MapMonsterCritIncrease",
        "MapPlayerRecoveryRate",
        "MapMonstersElementalPenetration",
    }
    seen_targets: set[str] = set()
    for row in ws_top:
        tooltip = (
            f"Item Class: Waystones\nRarity: Rare\nWaystone (Tier 15)\n--------\n{row.rendered_hi}"
        )
        ev = evaluate_poe2_search_regex(res.regex, tooltip)
        if row.mod_type in target_mtypes:
            seen_targets.add(row.mod_type)
            assert ev.matched is False, (
                f"FN: excluded hazard {row.mod_type} ({row.rendered_hi!r}) passed {res.regex!r}"
            )
        else:
            assert ev.matched is True, (
                f"FP: non-excluded mod {row.mod_type} ({row.rendered_hi!r}) failed {res.regex!r}"
            )
    assert seen_targets == target_mtypes


def test_w01a_no_regen_alias_and_unresolved_terms_never_leak_silently() -> None:
    res = build_poe2_regex(
        domain="waystone",
        exclude=["no regen", "elemental reflect", "totally unknown bogus mod"],
        max_chars=50,
    )
    assert res.within_client_limit is True
    assert res.char_length <= 50
    assert res.unresolved_terms == ["elemental reflect", "totally unknown bogus mod"]
    assert any("Reflect" in w for w in res.warnings)
    assert any("totally unknown bogus mod" in w for w in res.warnings)
    # Unknown terms must NOT be leaked verbatim into the regex.
    assert "totally unknown" not in res.regex.lower()
    assert "reflect" not in res.regex.lower()
    # `no regen` must actively block PoE2's recovery-rate mod.
    recovery_ws = (
        "Item Class: Waystones\nRarity: Rare\nWaystone (Tier 15)\n--------\n"
        "Players have 40% less Recovery Rate of Life and Energy Shield"
    )
    clean_ws = (
        "Item Class: Waystones\nRarity: Rare\nWaystone (Tier 15)\n--------\n20% more Monster Life"
    )
    assert evaluate_poe2_search_regex(res.regex, recovery_ws).matched is False
    assert evaluate_poe2_search_regex(res.regex, clean_ws).matched is True


def test_w01a_waystone_50char_pack_rarity_and_4_exclusions_all_fit() -> None:
    res = build_poe2_regex(
        domain="waystone",
        min_item_rarity=100,
        min_pack_size=30,
        exclude=[
            "minus max res",
            "monster crit",
            "less recovery",
            "elemental penetration",
        ],
        max_chars=50,
    )
    assert res.within_client_limit is True
    assert res.char_length <= 50
    assert res.omitted_clauses == []
    assert res.unresolved_terms == []
    assert res.false_negatives == 0
    assert res.false_positives == 0

    good_35_125 = (
        "Item Class: Waystones\nRarity: Rare\nWaystone (Tier 15)\n--------\n"
        "Pack Size: +35% (augmented)\nItem Rarity: +125% (augmented)\n--------\n"
        "Monsters take 28% reduced Extra Damage from Critical Hits"
    )
    good_210_105 = (
        "Item Class: Waystones\nRarity: Rare\nWaystone (Tier 15)\n--------\n"
        "Pack Size: +210% (augmented)\nItem Rarity: +105% (augmented)\n--------\n"
        "20% more Monster Life"
    )
    low_pack = (
        "Item Class: Waystones\nRarity: Rare\nWaystone (Tier 15)\n--------\n"
        "Pack Size: +29% (augmented)\nItem Rarity: +150% (augmented)"
    )
    low_rarity = (
        "Item Class: Waystones\nRarity: Rare\nWaystone (Tier 15)\n--------\n"
        "Pack Size: +40% (augmented)\nItem Rarity: +99% (augmented)"
    )
    bad_minus_max = (
        "Item Class: Waystones\nRarity: Rare\nWaystone (Tier 15)\n--------\n"
        "Pack Size: +40% (augmented)\nItem Rarity: +150% (augmented)\n--------\n"
        "-7% maximum Player Resistances"
    )
    bad_pen = (
        "Item Class: Waystones\nRarity: Rare\nWaystone (Tier 15)\n--------\n"
        "Pack Size: +40% (augmented)\nItem Rarity: +150% (augmented)\n--------\n"
        "Monster Damage Penetrates 14% Elemental Resistances"
    )
    bad_rec = (
        "Item Class: Waystones\nRarity: Rare\nWaystone (Tier 15)\n--------\n"
        "Pack Size: +40% (augmented)\nItem Rarity: +150% (augmented)\n--------\n"
        "Players have 40% less Recovery Rate of Life and Energy Shield"
    )
    bad_crit = (
        "Item Class: Waystones\nRarity: Rare\nWaystone (Tier 15)\n--------\n"
        "Pack Size: +40% (augmented)\nItem Rarity: +150% (augmented)\n--------\n"
        "Monsters have 220% increased Critical Hit Chance\n"
        "Monsters have +25% Critical Damage Bonus"
    )

    assert evaluate_poe2_search_regex(res.regex, good_35_125).matched is True
    assert evaluate_poe2_search_regex(res.regex, good_210_105).matched is True
    assert evaluate_poe2_search_regex(res.regex, low_pack).matched is False
    assert evaluate_poe2_search_regex(res.regex, low_rarity).matched is False
    assert evaluate_poe2_search_regex(res.regex, bad_minus_max).matched is False
    assert evaluate_poe2_search_regex(res.regex, bad_pen).matched is False
    assert evaluate_poe2_search_regex(res.regex, bad_rec).matched is False
    assert evaluate_poe2_search_regex(res.regex, bad_crit).matched is False


def test_w01a_t15_juiced_50char_never_rounds_tier_down_to_t10() -> None:
    res = build_poe2_regex(domain="waystone", preset="t15_juiced", max_chars=50)
    assert res.within_client_limit is True
    assert res.char_length <= 50
    assert res.omitted_clauses == []
    assert "1[56]" in res.regex or "1[5-6]" in res.regex

    for tier in range(1, 15):
        low_t = (
            f"Item Class: Waystones\nRarity: Rare\nWaystone (Tier {tier})\n--------\n"
            "Pack Size: +30% (augmented)\nItem Rarity: +60% (augmented)"
        )
        assert evaluate_poe2_search_regex(res.regex, low_t).matched is False, (
            f"T{tier} must NOT match t15_juiced regex {res.regex!r}"
        )

    for tier in (15, 16):
        hi_pack = (
            f"Item Class: Waystones\nRarity: Rare\nWaystone (Tier {tier})\n--------\n"
            "Pack Size: +24% (augmented)\nItem Rarity: +15% (augmented)"
        )
        hi_iir = (
            f"Item Class: Waystones\nRarity: Rare\nWaystone (Tier {tier})\n--------\n"
            "Pack Size: +10% (augmented)\nItem Rarity: +110% (augmented)"
        )
        low_both = (
            f"Item Class: Waystones\nRarity: Rare\nWaystone (Tier {tier})\n--------\n"
            "Pack Size: +12% (augmented)\nItem Rarity: +20% (augmented)"
        )
        assert evaluate_poe2_search_regex(res.regex, hi_pack).matched is True
        assert evaluate_poe2_search_regex(res.regex, hi_iir).matched is True
        assert evaluate_poe2_search_regex(res.regex, low_both).matched is False

    # Opt-in es_ci hazards at 50 chars: still exact T15-T16, never rounded down, keeps hazards.
    res_haz = build_poe2_regex(
        domain="waystone",
        preset="t15_juiced",
        avoid_hazards=True,
        archetypes=["es_ci"],
        max_chars=50,
    )
    assert res_haz.within_client_limit is True
    assert res_haz.char_length <= 50
    assert '!"' in res_haz.regex
    t12 = (
        "Item Class: Waystones\nRarity: Rare\nWaystone (Tier 12)\n--------\n20% more Monster Life"
    )
    t15_safe = (
        "Item Class: Waystones\nRarity: Rare\nWaystone (Tier 15)\n--------\n20% more Monster Life"
    )
    t15_brick = (
        "Item Class: Waystones\nRarity: Rare\nWaystone (Tier 15)\n--------\n"
        "-8% maximum Player Resistances"
    )
    assert evaluate_poe2_search_regex(res_haz.regex, t12).matched is False
    assert evaluate_poe2_search_regex(res_haz.regex, t15_safe).matched is True
    assert evaluate_poe2_search_regex(res_haz.regex, t15_brick).matched is False


# ---------------------------------------------------------------------------
# W01b — Vendor 50-Char Presets (`boots_ms`, spirit + any)
# ---------------------------------------------------------------------------


def test_w01b_vendor_boots_ms_and_spirit_any_fit_50_chars() -> None:
    boots = build_poe2_regex(domain="vendor", preset="boots_ms", max_chars=50)
    assert boots.within_client_limit is True
    assert boots.char_length <= 50
    assert boots.omitted_clauses == []

    ms25 = "Item Class: Boots\nRarity: Magic\n--------\n25% increased Movement Speed"
    ms15 = "Item Class: Boots\nRarity: Magic\n--------\n15% increased Movement Speed"
    regen_moving = (
        "Item Class: Boots\nRarity: Rare\n--------\n"
        "45% increased Life Regeneration Rate while moving"
    )
    assert evaluate_poe2_search_regex(boots.regex, ms25).matched is True
    assert evaluate_poe2_search_regex(boots.regex, ms15).matched is False
    assert evaluate_poe2_search_regex(boots.regex, regen_moving).matched is False

    spirit_any = build_poe2_regex(
        domain="vendor",
        must_match=["spirit"],
        any_match=["+2 spell skills", "movement speed >= 20"],
        max_chars=50,
    )
    assert spirit_any.within_client_limit is True
    assert spirit_any.char_length <= 50
    assert spirit_any.omitted_clauses == []

    amu_spell = (
        "Item Class: Amulets\nRarity: Rare\n--------\n"
        "+42 to Spirit\n+2 to Level of all Spell Skills"
    )
    arm_ms = (
        "Item Class: Boots\nRarity: Rare\n--------\n+30 to Spirit\n25% increased Movement Speed"
    )
    spirit_only = (
        "Item Class: Amulets\nRarity: Rare\n--------\n+42 to Spirit\n+60 to maximum Life"
    )
    assert evaluate_poe2_search_regex(spirit_any.regex, amu_spell).matched is True
    assert evaluate_poe2_search_regex(spirit_any.regex, arm_ms).matched is True
    assert evaluate_poe2_search_regex(spirit_any.regex, spirit_only).matched is False


# ---------------------------------------------------------------------------
# W01d — Expedition / Logbook Regex Domain
# ---------------------------------------------------------------------------


def test_w01d_expedition_domain_avoidances_and_targets_zero_fn_fp() -> None:
    res = build_poe2_regex(
        domain="expedition",
        any_match=["logbook quantity", "runic monsters", "pack size"],
        exclude=[
            "immune to cold",
            "immune to physical",
            "cannot be critically",
            "overwhelm",
            "culling strike",
        ],
        max_chars=50,
    )
    assert res.domain == "expedition"
    assert res.within_client_limit is True
    assert res.char_length <= 50
    assert res.omitted_clauses == []
    assert res.unresolved_terms == []
    assert res.false_negatives == 0
    assert res.false_positives == 0

    good_remnant = "35% increased Quantity of Expedition Logbooks dropped by Runic Monsters"
    good_runic = "25% increased number of Runic Monster Markers"
    good_pack = "20% increased Monster Pack Size"
    bad_cold = f"{good_remnant}\nMonsters are Immune to Cold Damage"
    bad_phys = f"{good_runic}\nMonsters are Immune to Physical Damage"
    bad_crit = f"{good_pack}\nMonsters cannot be Critically Hit"
    bad_overwhelm = f"{good_pack}\nMonsters Overwhelm 100% of Physical Damage Reduction"
    bad_cull = f"{good_pack}\nMonsters have Culling Strike"
    other_fire = f"{good_pack}\nMonsters are Immune to Fire Damage"

    assert evaluate_poe2_search_regex(res.regex, good_remnant).matched is True
    assert evaluate_poe2_search_regex(res.regex, good_runic).matched is True
    assert evaluate_poe2_search_regex(res.regex, good_pack).matched is True
    assert evaluate_poe2_search_regex(res.regex, bad_cold).matched is False
    assert evaluate_poe2_search_regex(res.regex, bad_phys).matched is False
    assert evaluate_poe2_search_regex(res.regex, bad_crit).matched is False
    assert evaluate_poe2_search_regex(res.regex, bad_overwhelm).matched is False
    assert evaluate_poe2_search_regex(res.regex, bad_cull).matched is False
    assert evaluate_poe2_search_regex(res.regex, other_fire).matched is True

    # Test all 5 damage immunities + block cleanly under 50 chars with 0 FN / 0 FP.
    imm_res = build_poe2_regex(
        domain="expedition",
        exclude=[
            "immune to fire",
            "immune to cold",
            "immune to lightning",
            "immune to physical",
            "immune to chaos",
            "block",
        ],
        max_chars=50,
    )
    assert imm_res.within_client_limit is True
    assert imm_res.char_length <= 50
    assert imm_res.false_negatives == 0
    assert imm_res.false_positives == 0
    excluded_mts = {
        "ExpeditionImmuneFire",
        "ExpeditionImmuneCold",
        "ExpeditionImmuneLightning",
        "ExpeditionImmunePhysical",
        "ExpeditionImmuneChaos",
        "ExpeditionMonsterBlock",
    }
    for mt, _, stat_text in EXPEDITION_MOD_POOL:
        ev = evaluate_poe2_search_regex(imm_res.regex, stat_text)
        if mt in excluded_mts:
            assert ev.matched is False, f"FN on {mt}: {stat_text!r} with {imm_res.regex!r}"
        else:
            assert ev.matched is True, f"FP on {mt}: {stat_text!r} with {imm_res.regex!r}"

    # Auto-inferred expedition domain when excluding remnant immunities directly.
    auto_exp = build_poe2_regex(
        exclude=["immune to cold", "immune to physical", "immune to critical"],
        max_chars=50,
    )
    assert auto_exp.domain == "expedition"
    assert auto_exp.within_client_limit is True
    assert auto_exp.char_length <= 50
    assert auto_exp.regex != ""

    # Every built-in expedition preset fits <= 50 chars with 0 FN / 0 FP.
    assert len(EXPEDITION_REGEX_PRESETS) >= 3
    for preset_name in EXPEDITION_REGEX_PRESETS:
        pr = build_poe2_regex(preset=preset_name, max_chars=50)
        assert pr.domain == "expedition"
        assert pr.within_client_limit is True
        assert pr.char_length <= 50
        assert pr.false_negatives == 0
        assert pr.false_positives == 0


# ---------------------------------------------------------------------------
# W12a — Sekhema 18-Slot Relic Altar, blocked_cells & Trade2 Securable URLs
# ---------------------------------------------------------------------------


def test_w12a_sekhema_full_altar_is_exact_18_slots_with_trade2_urls() -> None:
    assert ALTAR_PRESETS["full"] == (5, 4)
    assert ALTAR_PRESET_BLOCKED_CELLS["full"] == ((0, 0), (4, 0))
    assert plan_relic_loadout is plan_relics

    for goal in ("honour_cap", "quant_farm", "boss_carry", "speed_run", "balanced"):
        rep = plan_relic_loadout(goal, altar="full")
        p = rep.packed_altar
        assert p.cols == 5 and p.rows == 4
        assert p.total_cells == 20
        assert p.usable_cells == 18
        assert p.blocked_cells == [(0, 0), (4, 0)]
        assert p.cells_used == 18
        assert p.cells_free == 0
        assert p.exact_optimal is True
        assert p.totals.honour_resistance_capped == POE2_HONOUR_RESISTANCE_CAP == 75.0
        assert rep.stash_regex.within_client_limit is True
        assert rep.stash_regex.char_length <= 50
        assert rep.stash_regex.false_negatives == 0

        # No relic touches a blocked corner; each relic gets a valid securable Trade2 URL.
        blocked_set = set(p.blocked_cells)
        assert p.placed
        for placed in p.placed:
            assert not (set(placed.cells) & blocked_set)
            assert placed.trade_url is not None
            assert placed.trade_url.startswith("https://www.pathofexile.com/trade2/search/poe2/")
            qs = parse_qs(urlparse(placed.trade_url).query)
            assert "q" in qs
            payload = json.loads(unquote(qs["q"][0]))
            assert payload["query"]["status"]["option"] == "securable"
            assert payload["query"]["type"] == placed.relic_base
            assert (
                payload["query"]["filters"]["type_filters"]["filters"]["category"]["option"]
                == "sanctum.relic"
            )
            assert payload["query"]["stats"][0]["filters"]


def test_w12a_custom_blocked_cells_tuples_and_cli_string() -> None:
    assert parse_blocked_cells("0,0;4,3") == [(0, 0), (4, 3)]
    assert parse_blocked_cells(["0,0", "4,3"]) == [(0, 0), (4, 3)]
    assert parse_blocked_cells("none") == []

    rep_diag = plan_relic_loadout("honour_cap", altar="full", blocked_cells=[(0, 0), (4, 3)])
    p_diag = rep_diag.packed_altar
    assert p_diag.blocked_cells == [(0, 0), (4, 3)]
    assert p_diag.usable_cells == 18
    assert all((0, 0) not in pl.cells and (4, 3) not in pl.cells for pl in p_diag.placed)

    rep_str = run_relic_tool("plan", goal="quant_farm", altar="full", blocked_cells="0,0;4,3")
    assert rep_str.packed_altar.blocked_cells == [(0, 0), (4, 3)]  # type: ignore[union-attr]

    # Explicit empty blocked_cells unlocks all 20 cells on 5x4.
    rep_open = pack_relics(
        candidates=[
            {"name": f"Urn #{i}", "base": "Urn Relic", "relic_quantity_pct": 19}
            for i in range(1, 11)
        ],
        goal="quant_farm",
        altar="full",
        blocked_cells=[],
    )
    assert rep_open.blocked_cells == []
    assert rep_open.usable_cells == 20
    assert rep_open.cells_used == 20


# ---------------------------------------------------------------------------
# W12b — Sekhema Afflictions/Boons & Trial of Chaos / Ultimatum Mechanics Facts
# ---------------------------------------------------------------------------


def test_w12b_mechanics_facts_sekhema_and_ultimatum_cards(tmp_path: Path) -> None:
    facts_path = REPO_ROOT / "data" / "mechanics_facts.json"
    raw_facts = json.loads(facts_path.read_text(encoding="utf-8"))
    by_slug = {f["slug"]: f for f in raw_facts}

    assert "sekhema_afflictions_boons_zarokh_readiness" in by_slug
    sek = by_slug["sekhema_afflictions_boons_zarokh_readiness"]
    sek_rule = sek["poe2_live_rule"]
    for phrase in (
        "no Energy Shield",
        "no Armour",
        "no Evasion",
        "50% less Damage",
        "Deceptive Mirror",
        "Hungry Fangs",
        "Hare Foot",
        "Silver Tongue",
        "Ominous Gift",
        "75%",
        "Zarokh",
    ):
        assert phrase.lower() in sek_rule.lower(), f"Missing {phrase!r} in Sekhema card"
    assert "sekhema" in sek["tags"]
    assert "affliction" in sek["tags"]

    assert "trial_of_chaos_ultimatum_hazards_readiness" in by_slug
    ult = by_slug["trial_of_chaos_ultimatum_hazards_readiness"]
    ult_rule = ult["poe2_live_rule"]
    for phrase in (
        "Stalking Ruin",
        "Impending Doom",
        "Blood Globules",
        "Volatile Fiends",
        "Lightning Runes",
        "Petrification Statues",
        "Lethal Rare Monsters",
        "Soul Core",
        "Trialmaster",
    ):
        assert phrase.lower() in ult_rule.lower(), f"Missing {phrase!r} in Ultimatum card"
    assert "ultimatum" in ult["tags"]
    assert "trialmaster" in ult["tags"]

    assert re.search(r"75%", sek["formula_expr"])
    assert re.search(r"7\s*stacks", ult["formula_expr"])

    # Load updated mechanics_facts.json into an isolated SQLite copy and verify KnowledgeService.
    tmp_db = tmp_path / "poe2_test.sqlite"
    shutil.copy2(REPO_ROOT / "data" / "poe2.sqlite", tmp_db)
    conn = sqlite3.connect(tmp_db)
    try:
        conn.execute("DELETE FROM mechanics_facts")
        for f in raw_facts:
            conn.execute(
                "INSERT INTO mechanics_facts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    f["slug"],
                    f["title"],
                    f.get("category", "general"),
                    json.dumps(f.get("tags", []), ensure_ascii=False),
                    f.get("poe1_or_stale_trap", ""),
                    f.get("poe2_live_rule", ""),
                    f.get("formula_expr"),
                    f.get("source_ref", ""),
                    f.get("patch_verified", "0.5.5"),
                ),
            )
        conn.commit()
    finally:
        conn.close()

    svc = KnowledgeService(db=GamedataDB(tmp_db, auto_sync=False))
    try:
        ult_res = svc.explain_mechanic("ultimatum")
        assert any(
            fact.slug == "trial_of_chaos_ultimatum_hazards_readiness" for fact in ult_res.facts
        )
        sek_res = svc.explain_mechanic("sekhema")
        assert any(
            fact.slug == "sekhema_afflictions_boons_zarokh_readiness" for fact in sek_res.facts
        )
    finally:
        svc.db.close()
