# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Frozen PoE2 1.0 pre-league Softcore Trade sleeper & combo-blind-spot regression gate.

Strictly offline, zero live ladder data, zero hardcoded skill-name whitelists:
1. Static 1.0 pre-league mechanical sleeper scanner Top-10 surfaces `Belly of the Beast`; the
   hindsight `Incendiary Shot` + `Oil Grenade` combo pin is isolated under the
   `discovery_held_out` marker so the blind discovery benchmark has zero leakage.
2. `pob_parsers.py` extracts `additionalGrantedEffectId*` crossbow ammo fire-effect
   quality & alt-quality stats (`base_number_of_projectiles`), and `inspect_unique` /
   `day0` merge `patch_1_0_deltas` added unique mods (`Life Recovered from Flasks can Overflow`)
   even on pre-sync SQLite fixtures.
3. `audit_build` flags `sheet_dps_unreliable=True` with all 4 concrete
   `unmodeled_combo_factors` while keeping `EffectiveDPS` 100% faithful to upstream PoB2.
4. `ninja/scoring.py` preserves a Lv 97 `3,422` sheet-DPS combo build under `sleeper`
   and `league_start` presets (without forcing SSF unique-count penalties on SC Trade),
   `meta.py` removes the 42% HC+SSF weight and elevates `90+/All` climbers,
   `tree_ops.py` quantifies single-weapon locked dual Weapon Set I/II gains, and
   `day0_probe.py` no longer hardcodes `Gemling Legionnaire` to `Arc`.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import get_pob2_paths
from poe2brain.knowledge.day0 import build_day0_trigger_and_enabler_catalog
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.inspectors.uniques import inspect_unique
from poe2brain.knowledge.meta import AscendancyShareEntry, LadderModeSnapshot, MetaService
from poe2brain.knowledge.patch_deltas import Patch10Delta
from poe2brain.knowledge.service import KnowledgeService
from poe2brain.knowledge.sleeper_scanner import scan_mechanical_sleepers
from poe2brain.mcp import knowledge_tools
from poe2brain.models.ninja import NinjaClassStatistic, NinjaSnapshotInfo
from poe2brain.ninja.scoring import filter_and_rank_builds, parse_search_query
from poe2brain.pob.audit_synergies import detect_unmodeled_combo_factors
from poe2brain.pob.bridge import Pob2Bridge
from poe2brain.pob.day0_probe import _auto_select_templates, _pick_live_bases
from poe2brain.pob.service import BuildService
from poe2brain.pob.slim import project_pob_audit
from poe2brain.pob.tree_ops import (
    SingleWeaponDualSetComparison,
    compare_single_weapon_dual_set,
    run_tree_tool,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = str(REPO_ROOT / "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)


def test_p1_1_static_1_0_sleeper_scanner_top10_surfaces_belly() -> None:
    """Zero ladder data: static 1.0 gamedata + patch deltas surface Belly of the Beast."""
    report = scan_mechanical_sleepers(limit=10)
    assert report.target_mode == "sc_trade"
    assert "Gemling Legionnaire" in report.alt_quality_ascendancies
    assert len(report.top_skills) == 10
    assert report.top_combos, "Expected multi-skill ground/ailment combo candidates"

    top10_unique_names = [u.name for u in report.top_uniques]
    assert len(top10_unique_names) == 10
    assert "Belly of the Beast" in top10_unique_names
    belly = next(u for u in report.top_uniques if u.name == "Belly of the Beast")
    assert "flask_instant_overflow_recovery" in belly.enabler_categories
    assert any("Overflow" in m for m in belly.matched_mods)

    # CLI (`poe2 wiki sleepers --json`) and MCP (`poe2_scan_sleepers`) parity
    runner = CliRunner()
    cli_res = runner.invoke(app, ["wiki", "sleepers", "--limit", "10", "--json"])
    assert cli_res.exit_code == 0, cli_res.output
    cli_data = json.loads(cli_res.stdout)
    assert [s["name"] for s in cli_data["top_skills"]] == [s.name for s in report.top_skills]
    assert "Belly of the Beast" in {u["name"] for u in cli_data["top_uniques"]}

    mcp_data = knowledge_tools.poe2_scan_sleepers(category="all", limit=10)
    assert [s["name"] for s in mcp_data["top_skills"]] == [s.name for s in report.top_skills]
    assert "Belly of the Beast" in {u["name"] for u in mcp_data["top_uniques"]}


@pytest.mark.discovery_held_out
def test_p1_1_held_out_incendiary_shot_oil_grenade_combo_regression() -> None:
    """HINDSIGHT REGRESSION (held out of the blind discovery benchmark).

    This pins a combo that was known before the scanner was tuned, so it must never count as a
    blind rediscovery. `benchmarks/discovery` flags the matching ground-truth tuple as
    `contaminated` and reports `BlindRecall@20` without it.
    """
    report = scan_mechanical_sleepers(limit=10)
    top10_skill_names = [s.name for s in report.top_skills]
    assert "Incendiary Shot" in top10_skill_names
    assert "Oil Grenade" in top10_skill_names

    by_skill = {s.name: s for s in report.top_skills}
    inc = by_skill["Incendiary Shot"]
    oil = by_skill["Oil Grenade"]
    assert inc.sheet_dps_unreliable is True
    assert oil.sheet_dps_unreliable is True
    assert "Gemling Legionnaire" in inc.alt_quality_ascendancies
    assert "Gemling Legionnaire" in oil.alt_quality_ascendancies
    assert "Oil Grenade" in inc.synergy_partners
    assert "Incendiary Shot" in oil.synergy_partners
    assert "patch_faster_to_more_rapidly" in inc.leverage_signals
    assert "patch_increased_to_more" in inc.leverage_signals
    assert "alt_quality_extra_projectiles" in inc.leverage_signals

    top_combo_sets = [frozenset(c.skills) for c in report.top_combos[:5]]
    assert frozenset({"Incendiary Shot", "Oil Grenade"}) in top_combo_sets
    combo = next(
        c for c in report.top_combos if frozenset(c.skills) == {"Incendiary Shot", "Oil Grenade"}
    )
    assert "Gemling Legionnaire" in combo.recommended_ascendancies
    assert combo.sheet_dps_unreliable is True


def test_p0_2_crossbow_ammo_alt_quality_extraction_and_stale_unique_delta_merge(
    tmp_path: Path,
) -> None:
    """Verify `additionalGrantedEffectId*` quality merge and dynamic unique delta mod sync."""
    from gamedata.pob_parsers import (
        merge_gem_pob_quality_stats,
        parse_pob_gems,
        parse_pob_skills,
    )

    gems_lua = tmp_path / "Gems.lua"
    skills_dir = tmp_path / "Skills"
    skills_dir.mkdir()
    gems_lua.write_text(
        """return {
\t["Metadata/Items/Gems/SkillGemIncendiaryShot"] = {
\t\tname = "Incendiary Shot",
\t\tbaseTypeName = "Load Incendiary Shot",
\t\tgemType = "Attack",
\t\tgrantedEffectId = "IncendiaryShotAmmoPlayer",
\t\tadditionalGrantedEffectId1 = "IncendiaryShotPlayer",
\t\ttags = { strength = true, dexterity = true, attack = true, fire = true, merging = true },
\t\treqStr = 50,
\t\treqDex = 50,
\t\treqInt = 0,
\t\tTier = 3,
\t},
}
""",
        encoding="utf-8",
    )
    (skills_dir / "act_str.lua").write_text(
        """skills["IncendiaryShotAmmoPlayer"] = {
\tname = "Load Incendiary Shot",
\tqualityStats = {
\t\t{ "dummy_stat_display_nothing", 0.001, { } },
\t},
\taltQualityStats = {
\t},
}
skills["IncendiaryShotPlayer"] = {
\tname = "Incendiary Shot",
\thidden = true,
\tqualityStats = {
\t\t{ "ignite_duration_+%_per_shotgun_pellet_hit", 0.75, { } },
\t},
\taltQualityStats = {
\t\t{ "base_number_of_projectiles", 0.2, { } },
\t},
}
""",
        encoding="utf-8",
    )
    parsed_gems = parse_pob_gems(gems_lua)
    parsed_skills = parse_pob_skills(skills_dir)
    gem_entry = parsed_gems["Metadata/Items/Gems/SkillGemIncendiaryShot"]
    assert gem_entry["additional_granted_effect_ids"] == ["IncendiaryShotPlayer"]
    q_stats, aq_stats = merge_gem_pob_quality_stats(gem_entry, parsed_skills)
    assert q_stats == ["ignite_duration_+%_per_shotgun_pellet_hit: 0.75 per 1% quality"]
    assert aq_stats == ["base_number_of_projectiles: 0.2 per 1% quality"]

    # Bundled SQLite check
    ks = KnowledgeService()
    inc_gem = ks.inspect_gem("Incendiary Shot")
    assert any("base_number_of_projectiles" in a for a in inc_gem.alt_quality_stats)
    belly_live = ks.inspect_unique("Belly of the Beast")
    assert "Life Recovered from Flasks can Overflow" in belly_live.explicits

    day0_cat = build_day0_trigger_and_enabler_catalog()
    active_names = {s.name for s in day0_cat.active_skills}
    assert {"Incendiary Shot", "Oil Grenade"} <= active_names
    overflow_uniques = {
        u.name for u in day0_cat.enabler_uniques["flask_instant_overflow_recovery"]
    }
    assert "Belly of the Beast" in overflow_uniques

    # Frozen pre-sync SQLite fixture WITHOUT Overflow in `uniques.explicits_json`:
    # `inspect_unique` and `scan_mechanical_sleepers` must still merge `patch_1_0_deltas` cleanly.
    stale_db = tmp_path / "stale_pre_1_0.sqlite"
    con = sqlite3.connect(stale_db)
    try:
        con.executescript(
            """
            CREATE TABLE uniques (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                base_type TEXT NOT NULL,
                slot_category TEXT NOT NULL,
                req_level INTEGER,
                implicits_json TEXT NOT NULL,
                explicits_json TEXT NOT NULL,
                is_live_poe2 INTEGER NOT NULL,
                drop_source TEXT,
                has_variants INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE base_items (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                item_class TEXT NOT NULL,
                is_live_poe2 INTEGER NOT NULL
            );
            CREATE TABLE gems (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                gem_kind TEXT NOT NULL,
                req_str INTEGER DEFAULT 0,
                req_dex INTEGER DEFAULT 0,
                req_int INTEGER DEFAULT 0,
                tags_json TEXT NOT NULL,
                quality_stats_json TEXT NOT NULL,
                alt_quality_stats_json TEXT NOT NULL,
                description TEXT,
                is_live_poe2 INTEGER NOT NULL
            );
            """
        )
        con.execute(
            "INSERT INTO base_items VALUES ('b1', 'Explorer Armour', 'Body Armour', 1)"
        )
        con.execute(
            "INSERT INTO uniques VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "u_belly",
                "Belly of the Beast",
                "Explorer Armour",
                "body armour",
                32,
                "[]",
                json.dumps(
                    [
                        "(100-150)% increased Armour and Evasion",
                        "+(100-150) to maximum Life",
                        "Life Recovery from Flasks is instant",
                    ]
                ),
                1,
                None,
                0,
            ),
        )
        con.commit()
    finally:
        con.close()

    with GamedataDB(stale_db, auto_sync=False) as gdb:
        insp_stale = inspect_unique(gdb, "Belly of the Beast")
    assert "Life Recovery from Flasks is instant" in insp_stale.explicits
    assert "Life Recovered from Flasks can Overflow" in insp_stale.explicits

    frozen_delta = Patch10Delta(
        id="unique:belly_of_the_beast",
        entity_type="unique",
        name="Belly of the Beast",
        change_type="buffed",
        summary=(
            "Now also provides Life Recovered from Flasks can Overflow. "
            "Existing items will be unaffected by this change."
        ),
        details=[
            "Now also provides Life Recovered from Flasks can Overflow. "
            "Existing items will be unaffected by this change."
        ],
        pob2_0_5_status="stale_in_0_5",
        source_section="Unique Items",
    )
    stale_scan = scan_mechanical_sleepers(
        db_path=stale_db,
        deltas=[frozen_delta],
        category="uniques",
        limit=5,
    )
    assert stale_scan.top_uniques[0].name == "Belly of the Beast"
    assert "Life Recovered from Flasks can Overflow" in stale_scan.top_uniques[0].matched_mods

    # Verify bundled unique rows and playable gem mechanics after sync fixes
    with GamedataDB(auto_sync=False) as live_db:
        bof = inspect_unique(live_db, "Birth of Fury")
        assert "Grants Skill: Flamewalker" in bof.explicits
        assert not any("Drop Ignited Ground while moving" in m for m in bof.explicits)
        cadiro = inspect_unique(live_db, "Cadiro's Gambit")
        assert not any("60% increased Damage" in m for m in cadiro.explicits)

    day0_cat = build_day0_trigger_and_enabler_catalog()
    hoa = next((g for g in day0_cat.meta_and_spirit_gems if g.name == "Herald of Ash"), None)
    assert hoa is not None and hoa.spirit_reservation_l20 == 30
    ftrap = next((g for g in day0_cat.active_skills if g.name == "Fire Trap"), None)
    assert ftrap is not None and ftrap.mana_cost_l20 == 51 and ftrap.cooldown == 6.0

    # Verify bundled vs PoB-rebuilt `parse_pob_skill_mechanics` factor parity
    from gamedata.pob_parsers import parse_pob_skill_mechanics

    pob_paths = get_pob2_paths()
    if (pob_paths.src_dir / "Data" / "Skills").is_dir():
        rebuilt_rows = [
            r
            for r in parse_pob_skill_mechanics(pob_paths.src_dir / "Data" / "Skills")
            if r[1] in ("Incendiary Shot", "Oil Grenade")
        ]
        assert rebuilt_rows
        rebuilt_db = tmp_path / "rebuilt_sm.sqlite"
        rcon = sqlite3.connect(rebuilt_db)
        try:
            rcon.execute(
                """
                CREATE TABLE skill_mechanics (
                    skill_id TEXT PRIMARY KEY,
                    name TEXT,
                    cast_time REAL,
                    crit_chance REAL,
                    cooldown REAL,
                    spirit_res_l1 REAL,
                    spirit_res_l20 REAL,
                    mana_cost_l1 REAL,
                    mana_cost_l20 REAL,
                    skill_types_json TEXT,
                    stat_sets_json TEXT,
                    level_scaling_json TEXT
                )
                """
            )
            rcon.executemany(
                "INSERT INTO skill_mechanics VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rebuilt_rows,
            )
            rcon.commit()
        finally:
            rcon.close()
        rebuilt_flag, rebuilt_factors, _ = detect_unmodeled_combo_factors(
            ["Incendiary Shot", "Oil Grenade"],
            db_path=rebuilt_db,
        )
        assert rebuilt_flag is True
        rebuilt_prefixes = {f.split(":", 1)[0] for f in rebuilt_factors}
        assert {
            "merged_fragment_shotgun",
            "dot_acceleration_more_rapidly",
            "resource_or_fragment_more_scaling",
            "ground_damage_inheritance",
        } <= rebuilt_prefixes


def _build_synthetic_dilian_xml(*, shared_extra_nodes: list[int] | None = None) -> str:
    ms = MetaService()
    tree = ms.get_tree()
    asc = tree.get_ascendancy("Gemling Legionnaire")
    assert asc is not None
    paths = tree.all_shortest_paths("Gemling Legionnaire")
    thaum_nodes = paths.get("Advanced Thaumaturgy", [[]])[0]
    trunk = [*tree.connected_small_nodes("Mercenary", count=16), 44605]
    all_nodes = list(dict.fromkeys([*trunk, *thaum_nodes, *(shared_extra_nodes or ())]))
    nodes_csv = ",".join(str(n) for n in all_nodes)
    bases = _pick_live_bases()
    with GamedataDB() as db:
        xbow_rows = db.query_all(
            "SELECT name FROM base_items WHERE is_live_poe2 = 1 AND item_class = 'Crossbow' "
            "AND name NOT LIKE 'Runeforged %' AND name NOT LIKE 'Runemastered %' "
            "ORDER BY drop_level DESC, name ASC"
        )
    xbow_base = str(xbow_rows[0]["name"]) if xbow_rows else "Bombard Crossbow"
    amulet_base = bases["amulet"]
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<PathOfBuilding2>\n"
        '  <Build level="94" targetVersion="0_1" className="Mercenary" '
        'ascendClassName="Gemling Legionnaire" mainSocketGroup="1" '
        'characterLevelAutoMode="false"/>\n'
        '  <Tree activeSpec="1">\n'
        f'    <Spec treeVersion="1_0" classId="{asc.class_index}" '
        f'ascendClassId="{asc.ascendancy_id}" classInternalId="{asc.class_internal_id}" '
        f'ascendancyInternalId="{asc.internal_id}" nodes="{nodes_csv}"/>\n'
        "  </Tree>\n"
        f"""  <Items activeItemSet="1">
    <Item id="1">
Rarity: RARE
Dilian Siege Crossbow
{xbow_base}
Implicits: 0
Adds 45 to 95 Physical Damage
Adds 65 to 130 Fire Damage
135% increased Physical Damage
+3 to Level of all Projectile Skills
    </Item>
    <Item id="2">
Rarity: UNIQUE
Belly of the Beast
Explorer Armour
Implicits: 0
140% increased Armour and Evasion
+145 to maximum Life
+135 to Stun Threshold
Life Recovery from Flasks is instant
Life Recovered from Flasks can Overflow
    </Item>
    <Item id="3">
Rarity: RARE
Dilian Amulet
{amulet_base}
Implicits: 0
+120 to Strength
+120 to Dexterity
+120 to Intelligence
+95 to maximum Life
    </Item>
    <ItemSet id="1" title="Default">
      <Slot name="Weapon 1" itemId="1"/>
      <Slot name="Body Armour" itemId="2"/>
      <Slot name="Amulet" itemId="3"/>
    </ItemSet>
  </Items>
  <Skills activeSkillSet="1">
    <SkillSet id="1">
      <Skill enabled="true" includeInFullDPS="true">
        <Gem nameSpec="Incendiary Shot" level="20" quality="20" enabled="true"/>
      </Skill>
      <Skill enabled="true" includeInFullDPS="true">
        <Gem nameSpec="Oil Grenade" level="20" quality="20" enabled="true"/>
      </Skill>
      <Skill enabled="true" includeInFullDPS="false">
        <Gem nameSpec="Tornado" level="20" quality="20" enabled="true"/>
      </Skill>
    </SkillSet>
  </Skills>
  <Config activeConfigSet="1">
    <ConfigSet id="1">
      <Input name="enemyIsBoss" string="Pinnacle"/>
    </ConfigSet>
  </Config>
</PathOfBuilding2>"""
    )


def test_p0_1_and_p0_4_audit_unreliable_flag_and_single_weapon_dual_set_gain(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify `audit_build` flags all 4 unmodeled patterns and dual-set primitive measures gains."""
    preprovisioned_paths = get_pob2_paths()
    if not preprovisioned_paths.is_ready:
        pytest.skip("Headless PoB2 runtime not pre-provisioned")

    isolated_cache = tmp_path / "isolated_cache"
    isolated_cache.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(isolated_cache))

    bridge = Pob2Bridge(
        pob2_dir=preprovisioned_paths.root_dir,
        use_daemon=False,
        auto_bootstrap=False,
        idle_timeout_seconds=0.0,
    )
    svc = BuildService(bridge=bridge, owns_bridge=True)
    try:
        base_xml = _build_synthetic_dilian_xml()
        loaded_stats = svc.load_build(base_xml, slot="dilian_reg")

        audit = svc.audit_build(slot="dilian_reg")
        assert audit.sheet_dps_unreliable is True
        assert "sheet_dps_unreliable" in audit.warning_codes
        factor_prefixes = {f.split(":", 1)[0] for f in audit.unmodeled_combo_factors}
        assert {
            "merged_fragment_shotgun",
            "dot_acceleration_more_rapidly",
            "resource_or_fragment_more_scaling",
            "ground_damage_inheritance",
        } <= factor_prefixes
        assert any("alt-quality extra projectiles" in f for f in audit.unmodeled_combo_factors)
        # HARD RULE 3: EffectiveDPS remains 100% faithful to upstream PoB2 (no heuristic mult)
        assert audit.sustainable_pinnacle_stats.effective_dps == pytest.approx(
            loaded_stats.effective_dps, rel=1e-4
        )

        # Slim projection keeps `sheet_dps_unreliable` and `unmodeled_combo_factors` when active
        slim = project_pob_audit(audit.model_dump(mode="json"), full=False)
        assert slim["sheet_dps_unreliable"] is True
        assert len(slim["unmodeled_combo_factors"]) >= 4

        # Single-weapon dual Weapon Set I (projectile/ignite branch: 8092, 59028, 41210)
        # vs Weapon Set II (cooldown + AoE branch: 57039, 11037, 14572), both connected to 44605.
        import xml.etree.ElementTree as ET

        dual_cmp = compare_single_weapon_dual_set(
            svc,
            slot="dilian_reg",
            ws1_node_ids=[8092, 59028, 41210],
            ws2_node_ids=[57039, 11037, 14572],
            ws1_skill_group=1,
            ws2_skill_group=2,
        )
        assert dual_cmp.locked_weapon_item_id == 1
        parsed_dual = ET.fromstring(dual_cmp.dual_set_xml)
        swap_slots = [
            sl
            for sl in parsed_dual.findall("./Items/ItemSet/Slot")
            if sl.get("name") == "Weapon 1 Swap"
        ]
        assert len(swap_slots) == 1 and swap_slots[0].get("itemId") == "1"
        assert dual_cmp.within_point_budget is True
        assert dual_cmp.swap_attributes_safe is True
        assert dual_cmp.set1_metrics.combined_dps_after > dual_cmp.set1_metrics.combined_dps_before
        assert dual_cmp.set1_metrics.ignite_dps_after > dual_cmp.set1_metrics.ignite_dps_before
        assert dual_cmp.set2_metrics is not None
        assert dual_cmp.set2_metrics.cooldown_before is not None
        assert dual_cmp.set2_metrics.cooldown_after is not None
        assert dual_cmp.set2_metrics.cooldown_after < dual_cmp.set2_metrics.cooldown_before
        assert dual_cmp.set2_metrics.cooldown_delta is not None
        assert dual_cmp.set2_metrics.cooldown_delta < 0.0

        # Unified `run_tree_tool(mode="weapon-set", targets=...)` route
        via_tree_tool = run_tree_tool(
            svc,
            mode="weapon-set",
            slot="dilian_reg",
            targets=["ws1:8092,59028,41210", "ws2:57039,11037,14572", "sg1:1", "sg2:2"],
        )
        assert isinstance(via_tree_tool, SingleWeaponDualSetComparison)
        assert via_tree_tool.set1_metrics.combined_dps_after == pytest.approx(
            dual_cmp.set1_metrics.combined_dps_after
        )

        # Validation guards: overlapping set passives, equal skill groups, unverified Set II
        with pytest.raises(ValueError, match="both Weapon Set I and II"):
            compare_single_weapon_dual_set(
                svc,
                slot="dilian_reg",
                ws1_node_ids=[8092],
                ws2_node_ids=[8092],
                ws1_skill_group=1,
                ws2_skill_group=2,
            )
        with pytest.raises(ValueError, match="distinct socket groups"):
            compare_single_weapon_dual_set(
                svc,
                slot="dilian_reg",
                ws1_node_ids=[8092],
                ws2_node_ids=[57039],
                ws1_skill_group=1,
                ws2_skill_group=1,
            )
        unverified_set2 = compare_single_weapon_dual_set(
            svc,
            slot="dilian_reg",
            ws1_node_ids=[8092, 59028, 41210],
            ws2_node_ids=[57039, 11037, 14572],
            ws1_skill_group=1,
            ws2_skill_group=None,
        )
        assert unverified_set2.set2_metrics is None
        assert unverified_set2.swap_attributes_safe is False
    finally:
        svc.close()


def test_p1_1_lv97_3422_dps_build_survives_ninja_sleeper_and_sc_trade_meta_climb() -> None:
    """Lv 97 3,422 sheet-DPS Dilian build is preserved by `sleeper` & `league_start` presets."""
    snap = NinjaSnapshotInfo(
        league_name="Conquerors of Wraeclast",
        league_url="conquerorsofwraeclast",
        mode="sc_trade",
        total_characters=60000,
        class_statistics=[
            NinjaClassStatistic(
                class_name="Mercenary",
                ascendancy_name="Gemling Legionnaire",
                share_pct=1.88,
                character_count=1128,
            ),
            NinjaClassStatistic(
                class_name="Ranger",
                ascendancy_name="Deadeye",
                share_pct=18.5,
                character_count=11100,
            ),
        ],
    )
    lv97_dilian = {
        "account": "FrozenPreLeague#1001",
        "character": "DilianLv97",
        "league": "Conquerors of Wraeclast",
        "mode": "sc_trade",
        "class_name": "Mercenary",
        "ascendancy_name": "Gemling Legionnaire",
        "level": 97,
        "main_skill": "Incendiary Shot",
        "active_skills": ["Incendiary Shot", "Oil Grenade", "Tornado", "Wind Dancer"],
        "support_gems": ["Elemental Armament II", "Ignite III"],
        "unique_items": ["Belly of the Beast"],
        "weapon_types": ["Crossbow"],
        "keystones": [],
        "ascendancy_notables": ["Advanced Thaumaturgy"],
        "effective_dps": 3422.0,
        "dewatered_dps": 3422.0,
        "total_ehp": 24500.0,
        "dewatered_ehp": 24500.0,
        "life": 3250.0,
        "movement_speed_mod": 1.32,
        "movement_speed_while_using_skill": 0.75,
    }
    low_lvl_bait = {
        **lv97_dilian,
        "character": "LowLevelLowDps",
        "level": 71,
        "effective_dps": 3422.0,
        "dewatered_dps": 3422.0,
    }

    q_sleeper = parse_search_query(preset="sleeper")
    ranked_sleeper = filter_and_rank_builds(
        [lv97_dilian, low_lvl_bait],
        q_sleeper,
        primary_snap=snap,
    )
    matched_chars = [r["character"] for r in ranked_sleeper.top_records]
    assert "DilianLv97" in matched_chars
    assert "LowLevelLowDps" not in matched_chars

    dilian_rec = ranked_sleeper.top_records[0]
    assert dilian_rec["effective_dps"] == 3422.0
    assert dilian_rec["sheet_dps_unreliable"] is True
    assert len(dilian_rec["unmodeled_combo_factors"]) >= 4
    assert dilian_rec["sleeper_score"] > 0.0

    # Softcore Trade `league_start` does NOT force `eff_ssf_first=True` (no Belly unique penalty)
    q_starter = parse_search_query(preset="league_start")
    assert q_starter.eff_ssf_first is False
    ranked_starter = filter_and_rank_builds([lv97_dilian], q_starter, primary_snap=snap)
    assert len(ranked_starter.top_records) == 1
    assert ranked_starter.top_records[0]["character"] == "DilianLv97"

    # Softcore Trade MetaService composite: 0% HC/SSF weight + 90+/All climb ratio
    ms = MetaService()
    sc_snap = LadderModeSnapshot(
        league_name="Conquerors of Wraeclast",
        mode="sc_trade",
        source="poeninja_build_index",
        total_characters=60000,
        sampled_characters=60000,
        ascendancy_shares=[
            AscendancyShareEntry(
                ascendancy_name="Master at Arms",
                class_name="Duelist",
                share_pct=17.0,
                lv90_share_pct=4.0,
                character_count=10200,
            ),
            AscendancyShareEntry(
                ascendancy_name="Gemling Legionnaire",
                class_name="Mercenary",
                share_pct=1.88,
                lv90_share_pct=18.76,
                character_count=1128,
            ),
        ],
    )
    hc_heavy = LadderModeSnapshot(
        league_name="HC Conquerors of Wraeclast",
        mode="hc_trade",
        hardcore=True,
        source="poeninja_build_index",
        ascendancy_shares=[
            AscendancyShareEntry(
                ascendancy_name="Master at Arms",
                class_name="Duelist",
                share_pct=35.0,
                character_count=3500,
            )
        ],
    )
    rankings_no_hc = ms._compute_ascendancy_rankings({"sc_trade": sc_snap})
    rankings_with_hc = ms._compute_ascendancy_rankings(
        {"sc_trade": sc_snap, "hc_trade": hc_heavy}
    )
    by_asc_no_hc = {r.ascendancy_name: r for r in rankings_no_hc}
    by_asc_with_hc = {r.ascendancy_name: r for r in rankings_with_hc}

    # 0% HC weight pollution in Softcore Trade composite_score
    assert (
        by_asc_no_hc["Master at Arms"].composite_score
        == by_asc_with_hc["Master at Arms"].composite_score
    )
    # 1.88% -> 18.76% (90+/All ~ 9.98x) late-blooming climber beats 17% -> 4% campaign trap
    gem_rank = by_asc_with_hc["Gemling Legionnaire"]
    maa_rank = by_asc_with_hc["Master at Arms"]
    assert gem_rank.lv90_to_all_ratio == pytest.approx(9.98, abs=0.05)
    assert maa_rank.lv90_to_all_ratio == pytest.approx(0.24, abs=0.02)
    assert gem_rank.composite_score > maa_rank.composite_score

    # Day-0 probe no longer hardcodes Gemling (`has_alt_q`) to `Arc`
    gem_detail = ms.inspect_ascendancy("Gemling Legionnaire", blind=True).primary
    assert gem_detail is not None
    templates = _auto_select_templates(gem_detail)
    assert all(skill_ovr != "Arc" for (_tpl, _bow, _norm, skill_ovr) in templates)
    assert templates[0][0] == "attack_eva_crit"


def test_pr21_round2_coderabbit_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression coverage for PR #21 Round-2 CodeRabbit findings across all modules."""
    import importlib.util
    import sqlite3
    import xml.etree.ElementTree as ET
    from contextlib import contextmanager

    from poe2brain.knowledge.meta import compute_ascendancy_cohort_shares
    from poe2brain.knowledge.patch_deltas import (
        extract_added_unique_mods,
        lookup_1_0_delta,
    )
    from poe2brain.models.builds import BuildStats
    from poe2brain.pob.audit_synergies import (
        _combo_skill_cache_store,
        _detect_resist_inversion_and_ignore_anti_synergies,
        _skill_traits_cache_store,
        _skill_traits_for_names,
        detect_unmodeled_combo_factors,
    )
    from poe2brain.pob.tree_ops import build_single_weapon_dual_set_xml

    # 1. No unmeasured `10-100x` range claim in skill reference or audit warning
    pob_ref = (REPO_ROOT / ".agents/skills/poe2brain/references/pob.md").read_text(encoding="utf-8")
    audit_src = (REPO_ROOT / "src/poe2brain/pob/audit.py").read_text(encoding="utf-8")
    for text in (pob_ref, audit_src):
        assert "10–100" not in text
        assert "10-100" not in text
    assert "sheet_dps_unreliable" in pob_ref

    # 2 & 3. Same lv90 denominator (including unascended) + published ladder bundle parity
    ms = MetaService()
    ms._ensure_tree_loaded()
    shares_unasc = compute_ascendancy_cohort_shares(
        asc_counts={"Witchhunter": 1},
        sampled_total=2,
        lv90_asc_counts={"Witchhunter": 1},
        lv90_total=2,
        asc_to_class=ms._asc_to_class,
    )
    assert shares_unasc[0].share_pct == 50.0
    assert shares_unasc[0].lv90_share_pct == 50.0
    rankings_same = ms._compute_ascendancy_rankings(
        {
            "sc_trade": LadderModeSnapshot(
                league_name="Conquerors of Wraeclast",
                mode="sc_trade",
                source="ggg_oauth_ladder",
                total_characters=2,
                sampled_characters=2,
                ascendancy_shares=shares_unasc,
            )
        }
    )
    wh_rank = next(r for r in rankings_same if r.ascendancy_name == "Witchhunter")
    assert wh_rank.lv90_to_all_ratio == 1.0

    script_path = REPO_ROOT / "scripts/sync_build_index.py"
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    try:
        spec = importlib.util.spec_from_file_location("_sync_build_index_test", script_path)
        assert spec is not None and spec.loader is not None
        sbi_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sbi_mod)
    finally:
        sys.path.remove(str(REPO_ROOT / "scripts"))

    # 12 rows so rows 11-12 fall outside truncated `xp_leaders[:10]`
    ladder_rows = [
        {"account": f"a{i}", "character": f"c{i}", "level": 95, "class_name": "Witchhunter"}
        for i in range(10)
    ] + [
        {"account": "a11", "character": "c11", "level": 92, "class_name": "Mercenary"},
        {"account": "a12", "character": "c12", "level": 80, "class_name": "Gemling Legionnaire"},
    ]
    bundle_dict = sbi_mod._summarize_ggg_mode_ladder(
        ms,
        league_name="Conquerors of Wraeclast",
        mode_key="sc_trade",
        rows=ladder_rows,
        total_characters=12,
    )
    bundle_snap = LadderModeSnapshot.model_validate(bundle_dict)
    by_asc = {e.ascendancy_name: e for e in bundle_snap.ascendancy_shares}
    # 11 chars >= 90 (10 Witchhunter + 1 unascended Mercenary); 0 Gemling >= 90
    assert by_asc["Witchhunter"].lv90_share_pct == round((10 / 11) * 100.0, 2)
    assert by_asc["Gemling Legionnaire"].lv90_share_pct == 0.0
    # When no lv90 characters exist, lv90_share_pct remains None
    low_bundle = sbi_mod._summarize_ggg_mode_ladder(
        ms,
        league_name="Conquerors of Wraeclast",
        mode_key="sc_trade",
        rows=[{"account": "a1", "character": "c1", "level": 75, "class_name": "Witchhunter"}],
        total_characters=1,
    )
    assert low_bundle["ascendancy_shares"][0]["lv90_share_pct"] is None

    # 4 & 5. Restrictive "Skills which ..." preserved; compound historical adjustment skipped
    surefooted = lookup_1_0_delta("Surefooted Sigil", entity_type="unique")
    thunderstep = lookup_1_0_delta("Thunderstep", entity_type="unique")
    sunsplinter = lookup_1_0_delta("Sunsplinter", entity_type="unique")
    tidebreaker = lookup_1_0_delta("Tidebreaker", entity_type="unique")
    assert extract_added_unique_mods(surefooted) == [
        "Skills which leap into the air grant Agility when you land"
    ]
    ts_added = extract_added_unique_mods(thunderstep)
    assert "Skills" not in ts_added
    assert "Skills which Leap into the air Trigger Thunderous Impact when you land" in ts_added
    assert extract_added_unique_mods(sunsplinter) == []
    assert extract_added_unique_mods(tidebreaker) == ["Grants Skill: Anchor Drop"]
    with GamedataDB() as db:
        sf_row = db.query_one("SELECT explicits_json FROM uniques WHERE name = 'Surefooted Sigil'")
        sp_row = db.query_one("SELECT explicits_json FROM uniques WHERE name = 'Sunsplinter'")
        ts_row = db.query_one("SELECT explicits_json FROM uniques WHERE name = 'Thunderstep'")
        assert sf_row is not None and "Skills" not in json.loads(sf_row["explicits_json"])
        assert (
            "Skills which leap into the air grant Agility when you land"
            in json.loads(sf_row["explicits_json"])
        )
        assert sp_row is not None and not any(
            "Cold/Fire/Lightning" in m for m in json.loads(sp_row["explicits_json"])
        )
        assert ts_row is not None and "Skills" not in json.loads(ts_row["explicits_json"])

    # 6 & 7. Case-insensitive cold lookup & atomic trait cache on SQLite failure
    _combo_skill_cache_store.cache_clear()
    low_unrel, low_factors, _ = detect_unmodeled_combo_factors(["incendiary shot"])
    canon_unrel, canon_factors, _ = detect_unmodeled_combo_factors(["Incendiary Shot"])
    assert low_unrel is True and canon_unrel is True
    assert low_factors == canon_factors

    _skill_traits_cache_store.cache_clear()
    low_traits = _skill_traits_for_names(["blink"])
    assert "cooldown" in low_traits.get("blink", set())

    _skill_traits_cache_store.cache_clear()
    orig_query_all = GamedataDB.query_all
    fail_once = {"done": False}

    def _flaky_query_all(self: GamedataDB, sql: str, params: tuple = ()) -> list:
        if not fail_once["done"] and "FROM skill_mechanics" in sql:
            fail_once["done"] = True
            raise sqlite3.OperationalError("database is locked")
        return orig_query_all(self, sql, params)

    monkeypatch.setattr(GamedataDB, "query_all", _flaky_query_all)
    with pytest.raises(sqlite3.OperationalError):
        _skill_traits_for_names(["Blink"])
    # Retry after transient lock must reload traits rather than returning a poisoned empty set
    recovered = _skill_traits_for_names(["Blink"])
    assert "cooldown" in recovered.get("blink", set())

    # 8. `_pick_live_bases` no longer runs dead crossbow lookup
    assert "crossbow" not in _pick_live_bases()

    # 9. Anti-synergy checks ignore disabled/inactive item modifiers
    crit_stats = BuildStats(crit_chance=55.0)
    skills_cold = {
        "socketGroups": [
            {
                "enabled": True,
                "isMainSkill": True,
                "mainActiveSkillName": "Comet",
                "gems": [{"name": "Comet", "enabled": True, "isSupport": False, "tags": ["cold"]}],
            }
        ]
    }
    tree_sunder = {
        "ascendancyNodes": [
            {
                "name": "Sunder my Enemies...",
                "weaponSet": "All",
                "stats": ["Critical Hits ignore Enemy Monster Elemental Resistances"],
            }
        ]
    }
    disabled_item = {
        "slot": "Ring 1",
        "raw": "{disabled}Damage Penetrates 15% Cold Resistance",
        "activeModLines": {},
    }
    enabled_item = {
        "slot": "Ring 1",
        "raw": "Damage Penetrates 15% Cold Resistance",
        "activeModLines": ["Damage Penetrates 15% Cold Resistance"],
    }
    assert (
        _detect_resist_inversion_and_ignore_anti_synergies(
            skills_info=skills_cold,
            items=[disabled_item],
            tree_info=tree_sunder,
            sust_stats=crit_stats,
        )
        == []
    )
    enabled_hits = _detect_resist_inversion_and_ignore_anti_synergies(
        skills_info=skills_cold,
        items=[enabled_item],
        tree_info=tree_sunder,
        sust_stats=crit_stats,
    )
    assert any(code == "ignore_ele_res_penetration_dead_weight" for code, _ in enabled_hits)

    # 10, 11, 12, 14. `build_single_weapon_dual_set_xml` XML invariants
    sample_xml = """<?xml version="1.0" encoding="UTF-8"?>
<PathOfBuilding2>
  <Build mainSocketGroup="1"/>
  <Tree activeSpec="1">
    <Spec treeVersion="1_0" nodes="10,20,30,40">
      <WeaponSet3 nodes="20,40"/>
    </Spec>
  </Tree>
  <Items activeItemSet="1">
    <ItemSet id="1">
      <Slot name="Weapon 1" itemId="1"/>
      <Slot name="Weapon 2" itemId="0"/>
      <Slot name="Weapon 2 Swap" itemId="9"/>
    </ItemSet>
  </Items>
  <Skills activeSkillSet="1">
    <SkillSet id="1">
      <Skill label="Main" set1="true" set2="true" set3="true"/>
      <Skill label="Setup" set1="true" set2="true" set3="true"/>
      <Skill label="Aura" set1="true" set2="true" set3="true"/>
    </SkillSet>
  </Skills>
</PathOfBuilding2>"""
    out_xml, locked_id = build_single_weapon_dual_set_xml(
        sample_xml,
        ws1_node_ids=[20],
        ws2_node_ids=[30],
        ws1_skill_group=1,
        ws2_skill_group=2,
        active_weapon_set=1,
    )
    assert locked_id == 1
    out_root = ET.fromstring(out_xml)
    spec_out = out_root.find("./Tree/Spec")
    assert spec_out is not None
    # Node 20 moved to WeaponSet1, stripped from WeaponSet3; node 40 preserved in WeaponSet3
    assert spec_out.find("WeaponSet1").get("nodes") == "20"  # type: ignore[union-attr]
    assert spec_out.find("WeaponSet3").get("nodes") == "40"  # type: ignore[union-attr]
    # Empty Weapon 2 clears Weapon 2 Swap
    swap2_el = out_root.find("./Items/ItemSet/Slot[@name='Weapon 2 Swap']")
    assert swap2_el is not None and swap2_el.get("itemId") == "0"
    # Selected groups have set3="false"; unselected group 3 untouched
    sks = out_root.findall("./Skills/SkillSet/Skill")
    assert (sks[0].get("set1"), sks[0].get("set2"), sks[0].get("set3")) == (
        "true",
        "false",
        "false",
    )
    assert (sks[1].get("set1"), sks[1].get("set2"), sks[1].get("set3")) == (
        "false",
        "true",
        "false",
    )
    assert sks[2].get("set3") == "true"

    # Empty Weapon 1 rejected
    no_w1_xml = sample_xml.replace(
        '<Slot name="Weapon 1" itemId="1"/>', '<Slot name="Weapon 1" itemId="0"/>'
    )
    with pytest.raises(ValueError, match="equipped Weapon 1"):
        build_single_weapon_dual_set_xml(no_w1_xml, ws1_node_ids=[20], ws2_node_ids=[30])
    # Invalid skill group indices rejected (0 and out-of-range)
    with pytest.raises(ValueError, match="ws1_skill_group=0"):
        build_single_weapon_dual_set_xml(
            sample_xml, ws1_node_ids=[20], ws2_node_ids=[30], ws1_skill_group=0
        )
    with pytest.raises(ValueError, match="ws2_skill_group=99"):
        build_single_weapon_dual_set_xml(
            sample_xml, ws1_node_ids=[20], ws2_node_ids=[30], ws1_skill_group=1, ws2_skill_group=99
        )

    # 13, 14, 15, 16, 17. `compare_single_weapon_dual_set` candidate cap, validation, and restore
    class _StubBridge:
        def __init__(
            self, *, drop_ws1: bool = False, base_extra_ws: int = 20, cand_extra_ws: int = 0
        ) -> None:
            self.calls: list[tuple[str, dict]] = []
            self.drop_ws1 = drop_ws1
            self.base_extra_ws = base_extra_ws
            self.cand_extra_ws = cand_extra_ws
            self.loaded_xml: str = sample_xml

        def call(self, method: str, params: dict) -> dict:
            self.calls.append((method, dict(params)))
            if method == "export_build_xml":
                return {"xml": sample_xml}
            if method == "load_build_xml":
                self.loaded_xml = str(params["xml"])
                return {"ok": True}
            if method == "get_build_summary":
                is_cand = "<WeaponSet1" in self.loaded_xml and params["slot"] != "candidate"
                extra = self.cand_extra_ws if is_cand else self.base_extra_ws
                return {
                    "stats": {
                        "EffectiveDPS": 1000.0,
                        "CombinedDPS": 1000.0,
                        "TotalEHP": 5000.0,
                        "PassivePointsToWeaponSetPoints": extra,
                    },
                    "character": {
                        "className": "Mercenary",
                        "ascendancyName": "Witchhunter",
                        "level": 90,
                    },
                    "skills": {"mainSocketGroup": 1},
                    "tree": {
                        "treeVersion": "1_0",
                        "weaponSet1NodeIds": [] if self.drop_ws1 else [44605],
                        "weaponSet2NodeIds": [10873],
                    },
                }
            return {"ok": True}

    class _StubService:
        def __init__(self, bridge: _StubBridge, *, fail_clone: bool = False) -> None:
            self.bridge = bridge
            self.fail_clone = fail_clone

        def list_slots(self) -> dict:
            return {"activeSlot": "main"}

        @contextmanager
        def _scratch_slot(self, source_slot: str, **kwargs):
            if self.fail_clone:
                raise RuntimeError("clone_slot exploded")
            yield "__dual_ws_test"

    # Early validation failure (`ws1_skill_group=0`) restores `main` via `switch_slot`
    b_early = _StubBridge()
    svc_early = _StubService(b_early)
    with pytest.raises(ValueError, match="ws1_skill_group=0"):
        compare_single_weapon_dual_set(
            svc_early,  # type: ignore[arg-type]
            slot="candidate",
            ws1_node_ids=[44605],
            ws2_node_ids=[10873],
            ws1_skill_group=0,
        )
    assert ("switch_slot", {"slot": "main", "createIfMissing": False}) in b_early.calls

    # Unknown passive ID rejected before scratch & restores `main`
    b_unk = _StubBridge()
    svc_unk = _StubService(b_unk)
    with pytest.raises(ValueError, match="Unknown passive node ID"):
        compare_single_weapon_dual_set(
            svc_unk,  # type: ignore[arg-type]
            slot="candidate",
            ws1_node_ids=[999999],
            ws2_node_ids=[10873],
            ws1_skill_group=1,
            ws2_skill_group=2,
        )
    assert ("switch_slot", {"slot": "main", "createIfMissing": False}) in b_unk.calls

    # Clone error inside `_scratch_slot` restores `main` (scratch_entered stays False)
    b_clone = _StubBridge()
    svc_clone = _StubService(b_clone, fail_clone=True)
    with pytest.raises(RuntimeError, match="clone_slot exploded"):
        compare_single_weapon_dual_set(
            svc_clone,  # type: ignore[arg-type]
            slot="candidate",
            ws1_node_ids=[44605],
            ws2_node_ids=[10873],
            ws1_skill_group=1,
            ws2_skill_group=2,
        )
    assert ("switch_slot", {"slot": "main", "createIfMissing": False}) in b_clone.calls

    # Candidate drops Weapon Master bonus (base=44 -> candidate=24)
    b_cap = _StubBridge(base_extra_ws=20, cand_extra_ws=0)
    svc_cap = _StubService(b_cap)
    cmp_cap = compare_single_weapon_dual_set(
        svc_cap,  # type: ignore[arg-type]
        slot="candidate",
        ws1_node_ids=[44605],
        ws2_node_ids=[10873],
        ws1_skill_group=1,
        ws2_skill_group=2,
    )
    assert cmp_cap.max_weapon_set_points == 24

    # Loaded candidate dropping a requested node raises even without local tree_graph
    b_drop = _StubBridge(drop_ws1=True)
    svc_drop = _StubService(b_drop)
    monkeypatch.setattr("poe2brain.pob.tree_ops.load_passive_tree_graph", lambda *_a, **_k: None)
    with pytest.raises(ValueError, match="dropped or failed to allocate"):
        compare_single_weapon_dual_set(
            svc_drop,  # type: ignore[arg-type]
            slot="candidate",
            ws1_node_ids=[44605],
            ws2_node_ids=[10873],
            ws1_skill_group=1,
            ws2_skill_group=2,
        )


def test_dual_set_rejects_weapon_locked_groups_and_mismatched_calc_set() -> None:
    """Reject weapon-slot-locked groups bound to the wrong set & verify CalculatedWeaponSet."""
    from contextlib import contextmanager

    from poe2brain.pob.tree_ops import build_single_weapon_dual_set_xml

    locked_xml = """<?xml version="1.0" encoding="UTF-8"?>
<PathOfBuilding2>
  <Build mainSocketGroup="1"/>
  <Tree activeSpec="1">
    <Spec treeVersion="1_0" nodes="44605,10873"/>
  </Tree>
  <Items activeItemSet="1">
    <ItemSet id="1">
      <Slot name="Weapon 1" itemId="1"/>
    </ItemSet>
  </Items>
  <Skills activeSkillSet="1">
    <SkillSet id="1">
      <Skill label="GemMain" set1="true" set2="true" set3="true"/>
      <Skill label="W1Granted" source="Item:1:Crossbow" slot="Weapon 1"
             set1="true" set2="false" set3="false"/>
      <Skill label="SwapGranted" source="Item:1:Crossbow" slot="Weapon 1 Swap"
             set1="false" set2="true" set3="false"/>
      <Skill label="W1Default" source="Default Attack" slot="Weapon 1"
             set1="true" set2="false" set3="false"/>
    </SkillSet>
  </Skills>
</PathOfBuilding2>"""

    # Weapon 1-granted and Default Attack groups cannot be bound to Set II
    with pytest.raises(ValueError, match="locked to Weapon Set 1"):
        build_single_weapon_dual_set_xml(
            locked_xml, ws1_node_ids=[44605], ws2_node_ids=[10873],
            ws1_skill_group=1, ws2_skill_group=2,
        )
    with pytest.raises(ValueError, match="locked to Weapon Set 1"):
        build_single_weapon_dual_set_xml(
            locked_xml, ws1_node_ids=[44605], ws2_node_ids=[10873],
            ws1_skill_group=1, ws2_skill_group=4,
        )
    # Weapon 1 Swap-granted group cannot be bound to Set I
    with pytest.raises(ValueError, match="locked to Weapon Set 2"):
        build_single_weapon_dual_set_xml(
            locked_xml, ws1_node_ids=[44605], ws2_node_ids=[10873],
            ws1_skill_group=3, ws2_skill_group=1,
        )
    # Matching slots (Weapon 1 -> Set I, Weapon 1 Swap -> Set II) succeed cleanly
    ok_xml, locked_id = build_single_weapon_dual_set_xml(
        locked_xml, ws1_node_ids=[44605], ws2_node_ids=[10873],
        ws1_skill_group=2, ws2_skill_group=3, active_weapon_set=2,
    )
    assert locked_id == 1
    assert 'mainSocketGroup="3"' in ok_xml

    # Runtime CalculatedWeaponSet mismatch during Set II measurement raises
    class _MismatchBridge:
        def __init__(self) -> None:
            self.loaded_xml = locked_xml

        def call(self, method: str, params: dict) -> dict:
            if method == "export_build_xml":
                return {"xml": locked_xml}
            if method == "load_build_xml":
                self.loaded_xml = str(params["xml"])
                return {"ok": True}
            if method == "get_build_summary":
                # Always report CalculatedWeaponSet=1 even when Set II was requested
                return {
                    "stats": {
                        "EffectiveDPS": 1000.0,
                        "CombinedDPS": 1000.0,
                        "TotalEHP": 5000.0,
                        "CalculatedWeaponSet": 1,
                    },
                    "character": {
                        "className": "Mercenary",
                        "ascendancyName": "Gemling Legionnaire",
                        "level": 90,
                    },
                    "skills": {"mainSocketGroup": 1},
                    "tree": {
                        "treeVersion": "1_0",
                        "weaponSet1NodeIds": [44605],
                        "weaponSet2NodeIds": [10873],
                    },
                }
            return {"ok": True}

    class _MismatchService:
        def __init__(self) -> None:
            self.bridge = _MismatchBridge()

        def list_slots(self) -> dict:
            return {"activeSlot": "main"}

        @contextmanager
        def _scratch_slot(self, source_slot: str, **kwargs):
            yield "__dual_ws_mismatch"

    with pytest.raises(ValueError, match="Weapon Set 1 instead of expected Weapon Set 2"):
        compare_single_weapon_dual_set(
            _MismatchService(),  # type: ignore[arg-type]
            slot="main",
            ws1_node_ids=[44605],
            ws2_node_ids=[10873],
            ws1_skill_group=2,
            ws2_skill_group=3,
        )
