# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Regression suite for Batch 1 Core P0/P1 parity fixes (#318, #320, #321, #326, #329)."""

from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.i18n.resolver import translate_query
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.service import KnowledgeService
from poe2brain.knowledge.tablet.inspect import inspect_tablet
from poe2brain.mcp import core_tools, knowledge_tools
from poe2brain.pob.upgrades import execute_rank_uniques

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def ks() -> KnowledgeService:
    return KnowledgeService(GamedataDB(auto_sync=False))


# ---------------------------------------------------------------------------
# 1. Removed / Unobtainable 1.0 Gems Default Filter + --include-unobtainable
# ---------------------------------------------------------------------------


def test_removed_1_0_gems_inactive_in_sqlite_and_rows_preserved(ks: KnowledgeService) -> None:
    leaked_four = ("Alignment I", "Alignment II", "Catha's Brilliance", "Refutation")
    for name in leaked_four:
        rows = ks.db.query_all("SELECT id, name, is_live_poe2 FROM gems WHERE name = ?", (name,))
        assert rows, f"{name} row must be preserved in SQLite for legacy build import compatibility"
        assert all(int(r["is_live_poe2"]) == 0 for r in rows), f"{name} must be is_live_poe2 = 0"
        fts = ks.db.query_all(
            "SELECT doc_type, doc_id FROM knowledge_fts WHERE doc_type = 'gem' AND title = ?",
            (name,),
        )
        assert not fts, f"{name} must not appear as a live gem in knowledge_fts"

    # Zero non-lineage/non-Kalguur support gems with support_tier = 0 may be live.
    tier0_live = ks.db.query_all(
        """
        SELECT id, name FROM gems
        WHERE is_live_poe2 = 1
          AND gem_kind = 'support'
          AND support_tier = 0
          AND lower(tags_json) NOT LIKE '%lineage%'
          AND lower(tags_json) NOT LIKE '%kalguur%'
        """
    )
    assert tier0_live == []


def test_inspect_gem_and_search_include_unobtainable_flag(ks: KnowledgeService) -> None:
    runner = CliRunner()

    # Known removed gems (both in patch_1_0_deltas and non-delta legacy Tier-0 supports)
    # return clear [1.0已移除/不可获取] filtered summaries by default instead of blind LookupError.
    for gem_name in (
        "Alignment I",
        "Catha's Brilliance",
        "Refutation",
        "Murderous Intent",
        "Unerring Power",
    ):
        default_res = ks.inspect_gem(gem_name)
        assert default_res.obtainable is False
        assert default_res.filtered_unobtainable is True
        assert default_res.warning is not None
        assert "[1.0已移除/不可获取]" in default_res.warning

        hist_res = ks.inspect_gem(gem_name, include_unobtainable=True)
        assert hist_res.obtainable is False
        assert hist_res.filtered_unobtainable is False
        assert hist_res.name.lower() == gem_name.lower()
        assert hist_res.warning is not None and "[1.0已移除/不可获取]" in hist_res.warning

    # Genuine nonexistent gem still raises LookupError.
    with pytest.raises(LookupError):
        ks.inspect_gem("TotallyNonexistentGemXYZ999")

    # Default search excludes removed gems, while --include-unobtainable includes them.
    default_hits = ks.search("Alignment I", category="gem")
    assert all(r.title != "Alignment I" for r in default_hits)
    hist_hits = ks.search("Alignment I", category="gem", include_unobtainable=True)
    assert any(
        r.title == "Alignment I" and r.metadata.get("obtainable") is False for r in hist_hits
    )

    # CLI & MCP surface filtered_unobtainable summary and support --include-unobtainable.
    cli_search = runner.invoke(app, ["wiki", "search", "Alignment", "--category", "gem", "--json"])
    assert cli_search.exit_code == 0, cli_search.output
    search_data = json.loads(cli_search.output)
    assert search_data.get("filtered_unobtainable")
    assert "[1.0已移除/不可获取]" in str(search_data.get("warning") or "")

    cli_gem = runner.invoke(
        app, ["wiki", "gem", "Murderous Intent", "--include-unobtainable", "--json"]
    )
    assert cli_gem.exit_code == 0, cli_gem.output
    gem_data = json.loads(cli_gem.output)
    assert gem_data["name"] == "Murderous Intent"
    assert gem_data["obtainable"] is False
    assert gem_data["filtered_unobtainable"] is False

    mcp_default = knowledge_tools.poe2_inspect_gem("Unerring Power")
    assert mcp_default["obtainable"] is False
    assert mcp_default["filtered_unobtainable"] is True
    mcp_hist = knowledge_tools.poe2_inspect_gem("Unerring Power", include_unobtainable=True)
    assert mcp_hist["obtainable"] is False
    assert mcp_hist["filtered_unobtainable"] is False

    mcp_search_def = core_tools.poe2_search_knowledge("Alignment", category="gem")
    assert mcp_search_def.get("filtered_unobtainable")
    mcp_search_inc = core_tools.poe2_search_knowledge(
        "Alignment", category="gem", include_unobtainable=True
    )
    assert any(r["title"] == "Alignment I" for r in mcp_search_inc["results"])

    # Possessive gem names & trailing "Support" suffix work in both default warning & opt-in search
    assert any(
        item["name"] == "Catha's Brilliance"
        for item in ks.find_filtered_unobtainable_gems("Catha's Brilliance", category="gem")
    )
    catha_hits = ks.search("Catha's Brilliance", category="gem", include_unobtainable=True)
    assert any(r.title == "Catha's Brilliance" for r in catha_hits)

    assert any(
        item["name"] == "Alignment I"
        for item in ks.find_filtered_unobtainable_gems("Alignment I Support", category="gem")
    )
    align_sup_hits = ks.search("Alignment I Support", category="gem", include_unobtainable=True)
    assert any(r.title == "Alignment I" for r in align_sup_hits)

    # Live canonical gems with inactive metadata alias rows (e.g. Spark) must NOT trigger warnings
    assert ks.find_filtered_unobtainable_gems("Spark", category="gem") == []
    mcp_spark = core_tools.poe2_search_knowledge("Spark", category="gem")
    assert not mcp_spark.get("filtered_unobtainable")


def test_lua_removed_supports_enforced_without_overlay_gate() -> None:
    lua_src = (REPO_ROOT / "src/poe2brain/pob/lua/modules/optimizers.lua").read_text(
        encoding="utf-8"
    )
    assert (
        "local excludeRemoved10 = (overlayActive or isNativePatch10) and not includeUnobtainable"
        in lua_src
    )
    bridge_lines = (
        (REPO_ROOT / "src/poe2brain/pob/lua/pob2_bridge.lua")
        .read_text(encoding="utf-8")
        .splitlines()
    )
    assert len(bridge_lines) < 450


# ---------------------------------------------------------------------------
# 2. Mechanics Retrieval Denoising + 1.0 CN Aliases + Max Charges Card
# ---------------------------------------------------------------------------


def test_mechanics_denoising_stopwords_and_nonsense(ks: KnowledgeService) -> None:
    for noise_q in ("the", "and", "of the", "Quantum Banana Exploder"):
        expl = ks.explain_mechanic(noise_q)
        assert expl.facts == [], (
            f"Expected 0 facts for {noise_q!r}, got {[f.slug for f in expl.facts]}"
        )
        assert expl.keywords == [], (
            f"Expected 0 keywords for {noise_q!r}, got {[k.term for k in expl.keywords]}"
        )

    # Formula-only indexed token (WhiteBaseFarm) still matches the IIR card
    formula_expl = ks.explain_mechanic("WhiteBaseFarm")
    assert any(
        f.slug == "item_rarity_diminishing_returns_and_negative_mf" for f in formula_expl.facts
    )


def test_mechanics_1_0_cn_aliases_and_cards(ks: KnowledgeService) -> None:
    # 衰败 prioritizes Decay mechanic over Corrosion gem in general/mechanics lookups
    assert translate_query(ks.db, "衰败") == "Decay"
    decay_expl = ks.explain_mechanic("衰败")
    decay_slugs = [f.slug for f in decay_expl.facts]
    assert any("decay" in s for s in decay_slugs), (
        f"Expected Decay card for 衰败, got {decay_slugs}"
    )
    # Category-specific gem lookup still resolves Corrosion
    assert ks.inspect_gem("衰败").name == "Corrosion"

    # All 1.0 CN aliases translate and retrieve matching 1.0 cards
    expected_cards = {
        "坏死中毒": "necrotic_poison_decay_opening_blows_exposure_1_0",
        "坏死剧毒": "necrotic_poison_decay_opening_blows_exposure_1_0",
        "毒气云": "ravenous_swarm_and_skeletal_sniper_gas_1_0",
        "负稀有度": "item_rarity_diminishing_returns_and_negative_mf",
        "最大能量球": "maximum_charges_1_0_tree_cap",
        "丝克玛试炼": "trial_of_sekhemas_honour_relics_0_5",
        "圣物数量": "trial_of_sekhemas_honour_relics_0_5",
        "扎罗克": "sekhema_afflictions_boons_zarokh_readiness",
    }
    for zh_query, expected_slug in expected_cards.items():
        expl = ks.explain_mechanic(zh_query)
        slugs = [f.slug for f in expl.facts]
        assert expected_slug in slugs, f"{zh_query!r} -> {slugs} missing {expected_slug!r}"

    # Verify dedicated maximum_charges_1_0_tree_cap card and IIR empirical label
    mc_expl = ks.explain_mechanic("maximum Power Charges")
    assert any(f.slug == "maximum_charges_1_0_tree_cap" for f in mc_expl.facts)
    mc_card = next(f for f in mc_expl.facts if f.slug == "maximum_charges_1_0_tree_cap")
    assert "Overflowing Power" in mc_card.poe2_live_rule
    assert "Fervour" in mc_card.poe2_live_rule
    assert "Endurance" in mc_card.poe2_live_rule
    assert "3 base + 1 tree = 4" in mc_card.poe2_live_rule

    iir_expl = ks.explain_mechanic("item_rarity_diminishing_returns_and_negative_mf")
    iir_card = next(
        f for f in iir_expl.facts if f.slug == "item_rarity_diminishing_returns_and_negative_mf"
    )
    assert "[community empirical estimate]" in iir_card.poe2_live_rule
    assert "[社区经验估计]" in iir_card.poe2_live_rule


# ---------------------------------------------------------------------------
# 3A. CN/TW Tablet Inspection + Multi-Line Hybrid Mods + Overflow Warnings
# ---------------------------------------------------------------------------


def test_cn_rare_tablet_with_spaced_headers_and_plural_mods() -> None:
    cn_tablet = """物 品 类 别: 碑牌
稀 有 度: 稀有
诅咒之握
祭祀先驱石板
--------
剩余 10 次使用次数 (implicit)
为一张地图添加祭祀事件 (implicit)
--------
物品等级: 81
--------
地图包含 2 个额外的稀有宝箱
地图包含精华的几率提高 85%
地图拥有 2 个额外的随机词缀
"""
    report = inspect_tablet(item_text=cn_tablet)
    assert report.base_group_slug == "Ritual_Tablet"
    ev = report.item_evaluation
    assert ev is not None
    assert ev.rarity == "rare"
    assert ev.uses_remaining == 10
    assert ev.prefix_count == 1
    assert ev.suffix_count == 2
    assert ev.open_prefix_slots == 1
    assert ev.open_suffix_slots == 0
    assert ev.overflow_mod_count == 0
    assert ev.unclassified_mod_count == 0
    assert all(m.matched for m in ev.matched_mods)
    assert {m.mod_id for m in ev.matched_mods} == {
        "TowerRareChestCount1",
        "TowerAdditionalEssenceChance",
        "TowerMapAdditionalModifier",
    }


def test_en_multiline_hybrid_tablet_mods_and_overflow_warnings() -> None:
    hybrid_2line = """Item Class: Tablet
Rarity: Magic
Crystallised Precursor Tablet
--------
10 uses remaining (implicit)
--------
Item Level: 80
--------
Your Maps contain an additional Essence
Your Maps have +10% chance to contain an additional Essence
"""
    rep2 = inspect_tablet("irradiated", item_text=hybrid_2line)
    ev2 = rep2.item_evaluation
    assert ev2 is not None
    assert len(ev2.matched_mods) == 1
    assert ev2.matched_mods[0].matched is True
    assert ev2.matched_mods[0].mod_id == "TowerAdditionalEssence1"
    assert ev2.matched_mods[0].affix_side == "prefix"
    assert ev2.prefix_count == 1
    assert ev2.suffix_count == 0
    assert ev2.overflow_mod_count == 0
    assert ev2.unclassified_mod_count == 0

    hybrid_3line = """Item Class: Tablet
Rarity: Rare
Grim Tablet
Breach Precursor Tablet
--------
10 uses remaining (implicit)
Adds Breach to a Map (implicit)
--------
Item Level: 82
--------
Your Maps contain an additional Essence
Your Maps have +10% chance to contain an additional Essence
Essences in your Maps have +20% chance to contain an additional Essence
Your Maps have 7% increased Pack Size
"""
    rep3 = inspect_tablet(item_text=hybrid_3line)
    ev3 = rep3.item_evaluation
    assert ev3 is not None
    assert ev3.prefix_count == 2
    assert ev3.overflow_mod_count == 0
    assert ev3.unclassified_mod_count == 0
    assert len(ev3.matched_mods) == 2
    assert {m.mod_id for m in ev3.matched_mods} == {
        "TowerAdditionalEssence1",
        "TowerPackSizeIncrease1",
    }

    # Reversed 3-line Essence hybrid (both companions precede the guaranteed primary line)
    hybrid_3line_reversed = """Item Class: Tablet
Rarity: Rare
Grim Tablet
Breach Precursor Tablet
--------
10 uses remaining (implicit)
Adds Breach to a Map (implicit)
--------
Item Level: 82
--------
Essences in your Maps have +20% chance to contain an additional Essence
Your Maps have +10% chance to contain an additional Essence
Your Maps contain an additional Essence
Your Maps have 7% increased Pack Size
"""
    rep3_rev = inspect_tablet(item_text=hybrid_3line_reversed)
    ev3_rev = rep3_rev.item_evaluation
    assert ev3_rev is not None
    assert ev3_rev.prefix_count == 2
    assert ev3_rev.overflow_mod_count == 0
    assert ev3_rev.unclassified_mod_count == 0
    assert len(ev3_rev.matched_mods) == 2
    assert {m.mod_id for m in ev3_rev.matched_mods} == {
        "TowerAdditionalEssence1",
        "TowerPackSizeIncrease1",
    }

    # Explicit overflow + unclassified warning test (3 prefixes + 1 unknown line on Rare tablet)
    overflow_tablet = """Item Class: Tablet
Rarity: Rare
Brimming Tablet
Irradiated Precursor Tablet
--------
10 uses remaining (implicit)
--------
Item Level: 82
--------
7% increased Pack Size
12% increased Rarity of Items found
35% increased Rare Monsters
Completely Unrecognized Corrupted Mystery Line
"""
    rep_ov = inspect_tablet(item_text=overflow_tablet)
    ev_ov = rep_ov.item_evaluation
    assert ev_ov is not None
    assert ev_ov.prefix_count == 3
    assert ev_ov.overflow_mod_count >= 1
    assert ev_ov.unclassified_mod_count == 1
    assert any("overflow" in w.lower() for w in ev_ov.warnings)
    assert any("could not be classified" in w.lower() for w in ev_ov.warnings)

    # Independent Expedition suffixes sharing subject must stay separate (2 suffixes, 0 open)
    expedition_dual_suffix = """Item Class: Tablet
Rarity: Rare
Ancient Tablet
Expedition Precursor Tablet
--------
10 uses remaining (implicit)
Adds Expedition to a Map (implicit)
--------
Item Level: 82
--------
Expeditions contain 1 Additional Verisium Sentries in Map
Expeditions have +30% Surpassing chance to contain an additional Verisium Remnant
"""
    rep_exp = inspect_tablet(item_text=expedition_dual_suffix)
    ev_exp = rep_exp.item_evaluation
    assert ev_exp is not None
    assert ev_exp.suffix_count == 2
    assert ev_exp.open_suffix_slots == 0
    assert {m.mod_id for m in ev_exp.matched_mods} == {
        "TowerExpeditionAdditionalSentinels",
        "TowerExpeditionChanceForVerisiumRemnant",
    }


# ---------------------------------------------------------------------------
# 3B. Full 5,073-Node Offline Passive Tree Search (`poe2 wiki tree`)
# ---------------------------------------------------------------------------


def test_offline_passive_tree_search_5073_nodes_and_zero_or_noise(ks: KnowledgeService) -> None:
    report = ks.search_passive_tree("maximum Power Charges", limit=20)
    assert report.total_nodes_scanned >= 5073
    hit_ids = {h.node_id for h in report.hits}
    hit_names = {h.name for h in report.hits}
    # Must include Notable + Oracle small unlock nodes #13228/#39102/#43486
    assert "65204" in hit_ids  # Overflowing Power
    assert "54289" in hit_ids  # Gift of the Plains
    assert {"13228", "39102", "43486"}.issubset(hit_ids)
    # Zero OR noise (must NOT return unrelated "Power" nodes missing "maximum")
    assert "Lust for Power" not in hit_names
    assert "Thirst for Power" not in hit_names

    oracle_small = next(h for h in report.hits if h.node_id == "13228")
    assert oracle_small.badge == "[Passive]"
    assert oracle_small.unlock_constraint == "Oracle (The Unseen Path)"
    assert oracle_small.stats

    # Stopword-only and nonsense queries return 0 hits
    assert ks.search_passive_tree("the").count == 0
    assert ks.search_passive_tree("Quantum Banana Exploder").count == 0

    # CLI `poe2 wiki tree` renders badges, stats, and Unlock: constraints
    runner = CliRunner()
    cli_text = runner.invoke(app, ["wiki", "tree", "maximum Power Charges", "--limit", "10"])
    assert cli_text.exit_code == 0, cli_text.output
    assert "[Notable]" in cli_text.output
    assert "[Passive]" in cli_text.output
    assert "Unlock:" in cli_text.output
    assert "Oracle (The Unseen Path)" in cli_text.output

    cli_json = runner.invoke(app, ["wiki", "tree", "#13228", "--json"])
    assert cli_json.exit_code == 0, cli_json.output
    parsed = json.loads(cli_json.output)
    assert parsed["count"] == 1
    assert parsed["hits"][0]["node_id"] == "13228"

    # MCP category="tree" routes to full offline passive search
    mcp_tree = core_tools.poe2_search_knowledge("maximum Power Charges", category="tree", limit=10)
    assert mcp_tree["total_nodes_scanned"] >= 5073
    assert any(h["node_id"] == "13228" for h in mcp_tree["hits"])

    # Non-Oracle unlock prerequisites (#2024 Ambush Damage -> #10451 Teachings of the Brotherhood)
    n2024 = ks.search_passive_tree("#2024", limit=5)
    assert n2024.count == 1
    assert n2024.hits[0].unlock_constraint == "Requires: Teachings of the Brotherhood (#10451)"

    # Plural -ses ("curses") & spelling-synonym inflections ("defenses", "scepters")
    curses_dur = ks.search_passive_tree("curses duration", limit=10)
    curse_dur = ks.search_passive_tree("curse duration", limit=10)
    assert curses_dur.matched_count > 0
    assert {h.node_id for h in curses_dur.hits} == {h.node_id for h in curse_dur.hits}

    defenses_hits = ks.search_passive_tree("greatest defenses", limit=10)
    assert any(h.name == "Greatest Defence" for h in defenses_hits.hits)

    scepters_hits = ks.search_passive_tree("scepters", limit=20)
    assert any(h.name == "Lord of the Wilds" for h in scepters_hits.hits)


def test_refresh_passive_unlock_constraints_preserves_1_0_nodes_against_0_5_tree(
    tmp_path: Path,
) -> None:
    import sys

    scripts_dir = str(REPO_ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from sync_gamedata import _refresh_passive_unlock_constraints

    # Build a synthetic PoB2 TreeData/0_5 checkout that knows Oracle #13228 but lacks 1.0 #2024.
    pob_src_dir = tmp_path / "pob_src"
    pob_data_dir = pob_src_dir / "Data"
    pob_data_dir.mkdir(parents=True)
    tree_0_5 = pob_src_dir / "TreeData" / "0_5"
    tree_0_5.mkdir(parents=True)
    (tree_0_5 / "tree.lua").write_text(
        """return {
    nodes = {
        [13228] = {
            skill = 13228,
            isOnlyWeaponSet = true,
            name = "Gain Maximum Power Charges on Gaining Power Charge",
            unlockConstraint = { ascendancy = "Oracle", nodes = { [1] = 5571 } },
        },
    },
}
""",
        encoding="utf-8",
    )

    # Seed an isolated SQLite passive_nodes table with pre-existing 1.0 constraint on #2024.
    db_path = tmp_path / "test_unlock.sqlite"
    with sqlite3.connect(db_path) as con:
        con.execute(
            """
            CREATE TABLE passive_nodes (
                node_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                unlock_constraint_json TEXT NOT NULL DEFAULT '{}'
            )
            """
        )
        con.executemany(
            "INSERT INTO passive_nodes VALUES (?, ?, ?)",
            [
                ("2024", "Ambush Damage", '{"nodes": ["10451"]}'),
                ("10451", "Teachings of the Brotherhood", "{}"),
                ("13228", "Gain Maximum Power Charges on Gaining Power Charge", "{}"),
            ],
        )
        # Empty bundled_dir forces fallback to 0_5 tree; #2024 MUST NOT be reset to "{}".
        empty_bundled = tmp_path / "empty_bundled"
        empty_bundled.mkdir()
        updated = _refresh_passive_unlock_constraints(con.cursor(), empty_bundled, pob_data_dir)
        assert updated == 1
        flag = "SELECT is_only_weapon_set FROM passive_nodes WHERE node_id='13228'"
        assert con.execute(flag).fetchone() == (1,)
        con.execute("UPDATE passive_nodes SET is_only_weapon_set=0 WHERE node_id='13228'")
        _refresh_passive_unlock_constraints(con.cursor(), empty_bundled, pob_data_dir)
        assert con.execute(flag).fetchone() == (0,)
        row_2024 = con.execute(
            "SELECT unlock_constraint_json FROM passive_nodes WHERE node_id = '2024'"
        ).fetchone()
        row_13228 = con.execute(
            "SELECT unlock_constraint_json FROM passive_nodes WHERE node_id = '13228'"
        ).fetchone()
        assert json.loads(row_2024[0]) == {"nodes": ["10451"]}
        assert json.loads(row_13228[0]) == {"ascendancy": "Oracle", "nodes": ["5571"]}

        # When bundled_dir has a 1.0 tree, 1.0 precedence MUST win over an installed 0_5 tree.
        con.execute("UPDATE passive_nodes SET unlock_constraint_json = '{}' WHERE node_id = '2024'")
        bundled_1_0 = tmp_path / "bundled_1_0"
        bundled_1_0.mkdir()
        (bundled_1_0 / "tree_1_0.json").write_text(
            json.dumps(
                {
                    "nodes": {
                        "2024": {
                            "skill": 2024,
                            "name": "Ambush Damage",
                            "unlockConstraint": {"nodes": [10451]},
                        },
                        "13228": {
                            "skill": 13228,
                            "name": "Gain Maximum Power Charges on Gaining Power Charge",
                            "unlockConstraint": {"ascendancy": "Oracle", "nodes": [5571]},
                        },
                    }
                }
            ),
            encoding="utf-8",
        )
        updated_1_0 = _refresh_passive_unlock_constraints(con.cursor(), bundled_1_0, pob_data_dir)
        assert updated_1_0 == 2
        row_2024_after = con.execute(
            "SELECT unlock_constraint_json FROM passive_nodes WHERE node_id = '2024'"
        ).fetchone()
        assert json.loads(row_2024_after[0]) == {"nodes": ["10451"]}

        # Bundled tree_1_0.lua.gz MUST decode cleanly via load_tree_payload and win over 0_5.
        import gzip

        con.execute("UPDATE passive_nodes SET unlock_constraint_json = '{}' WHERE node_id = '2024'")
        bundled_lua_gz = tmp_path / "bundled_lua_gz"
        bundled_lua_gz.mkdir()
        lua_gz_path = bundled_lua_gz / "tree_1_0.lua.gz"
        lua_gz_src = """return {
    nodes = {
        [2024] = {
            skill = 2024,
            name = "Ambush Damage",
            unlockConstraint = { nodes = { [1] = 10451 } },
        },
        [13228] = {
            skill = 13228,
            name = "Gain Maximum Power Charges on Gaining Power Charge",
            unlockConstraint = { ascendancy = "Oracle", nodes = { [1] = 5571 } },
        },
    },
}
"""
        with gzip.open(lua_gz_path, "wt", encoding="utf-8") as gz_f:
            gz_f.write(lua_gz_src)
        updated_lua_gz = _refresh_passive_unlock_constraints(
            con.cursor(), bundled_lua_gz, pob_data_dir
        )
        assert updated_lua_gz == 2
        row_2024_gz = con.execute(
            "SELECT unlock_constraint_json FROM passive_nodes WHERE node_id = '2024'"
        ).fetchone()
        assert json.loads(row_2024_gz[0]) == {"nodes": ["10451"]}


# ---------------------------------------------------------------------------
# 4. Deterministic Unique Slot Ranking (No LIMIT 60, Composite Keys, NaN Guard)
# ---------------------------------------------------------------------------


def test_rank_uniques_removes_limit_60_composite_keys_total_order_and_nan_guard() -> None:
    captured: dict[str, Any] = {}

    class _FakeBridge:
        def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
            assert method == "eval_uniques"
            captured["params"] = params
            fields = params["fields"]
            before = {f: 100.0 for f in fields}
            before.update(
                {
                    "MissingFireResist": 0.0,
                    "MissingColdResist": 0.0,
                    "MissingLightningResist": 0.0,
                    "MissingChaosResist": 0.0,
                }
            )
            results: dict[str, Any] = {}
            cands = params["candidates"]
            for idx, c in enumerate(cands):
                after = dict(before)
                if idx == 0:
                    # Inject NaN metric -> must be guarded and placed in unmodeled
                    after["CombinedDPS"] = float("nan")
                elif idx == 1:
                    # Inject Inf metric -> must be guarded and placed in unmodeled
                    after["CombinedDPS"] = float("inf")
                elif idx in (2, 3, 4):
                    # Tie on CombinedDPS -> break by TotalEHP desc, name asc, base_type asc
                    after["CombinedDPS"] = 500.0
                    after["TotalEHP"] = 200.0 if idx == 4 else 150.0
                else:
                    after["CombinedDPS"] = 120.0
                    after["TotalEHP"] = 110.0
                results[c["key"]] = {"after": after}
            return {"before": before, "results": results}

    class _FakeService:
        bridge = _FakeBridge()

    report = execute_rank_uniques(
        _FakeService(),  # type: ignore[arg-type]
        slot="main",
        rank_uniques_slot="Body Armour",
        metric="CombinedDPS",
        limit=10,
    )
    assert report["candidate_count"] >= 77, "Must evaluate all 77+ body armours without LIMIT 60"
    assert len(captured["params"]["candidates"]) == report["candidate_count"]
    assert all("|" in c["key"] and "baseType" in c for c in captured["params"]["candidates"])

    # NaN & Inf rows were safely filtered into unmodeled with reason="missing_metric"
    nan_inf_reasons = [u for u in report["unmodeled"] if u.get("reason") == "missing_metric"]
    assert len(nan_inf_reasons) == 2

    # All ranked deltas are finite and strictly follow (-delta_metric, -delta_ehp, name, base_type)
    ranked = report["ranked"]
    assert len(ranked) == 10
    assert all(math.isfinite(r["delta"]["CombinedDPS"]) for r in ranked)
    # Row with higher TotalEHP tie-breaker must rank #1 ahead of lower-EHP tied peers
    assert ranked[0]["delta"]["CombinedDPS"] == 400.0
    assert ranked[0]["delta"]["TotalEHP"] == 100.0
    # Among equal DPS & equal EHP ties (idx 2 & 3), alphabetical (name, base_type) order holds
    assert (ranked[1]["name"], ranked[1]["base_type"]) < (ranked[2]["name"], ranked[2]["base_type"])


# ---------------------------------------------------------------------------
# 5. CN/TW Template Generalization & 100% Localization Coverage
# ---------------------------------------------------------------------------


def test_zh_item_modifiers_plural_generalization_and_zero_gaps() -> None:
    with sqlite3.connect(REPO_ROOT / "data" / "poe2.sqlite") as con:
        row = con.execute(
            "SELECT en_template FROM zh_item_modifiers WHERE zh_template = ?",
            ("地图包含 # 个额外的稀有宝箱",),
        ).fetchone()
        assert row is not None, "Generalized plural CN tablet modifier template must be in SQLite"
        assert "#" in row[0] and "Rare Chest" in row[0]

    import sys

    scripts_dir = str(REPO_ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from sync_build_names_zh import check_localization_gaps

    gap_report = check_localization_gaps(REPO_ROOT / "data" / "poe2.sqlite")
    for category, stats in gap_report.items():
        assert stats["zh_cn_pct"] == 100.0, f"zh-CN gap in {category}: {stats['missing_zh_cn'][:5]}"
        assert stats["zh_tw_pct"] == 100.0, f"zh-TW gap in {category}: {stats['missing_zh_tw'][:5]}"


# ---------------------------------------------------------------------------
# 6. Live PoB2 Bridge Parity Checks (Removed Supports + Composite Unique Keys)
# ---------------------------------------------------------------------------


def test_pob2_bridge_removed_supports_and_composite_unique_keys() -> None:
    from poe2brain.pob import BuildService, Pob2Bridge

    with BuildService(bridge=Pob2Bridge(use_daemon=False), owns_bridge=True) as svc:
        svc.create_character("Ranger", level=80)
        svc.set_gem_links(["Lightning Arrow"], label="Main", set_main=True)

        # Direct list_valid_supports excludes 1.0-removed & legacy Tier-0 supports by default
        supports = svc.list_valid_supports(slot="main", rank_by_dps=False)
        names_low = {str(s.get("name", "")).lower() for s in supports}
        for removed in (
            "alignment i",
            "alignment ii",
            "catha's brilliance",
            "brutus' brain",
            "murderous intent",
        ):
            assert removed not in names_low, f"{removed} leaked into list_valid_supports"

        # Opting into include_unobtainable=True returns historical removed & legacy Tier-0 supports
        unobt_supports = svc.list_valid_supports(
            slot="main", rank_by_dps=False, include_unobtainable=True
        )
        unobt_names_low = {str(s.get("name", "")).lower() for s in unobt_supports}
        assert "alignment i" in unobt_names_low

        # Murderous Intent (legacy=true, Tier=0, requires EmpowersOtherSkill) on Infernal Cry:
        # excluded by default, returned when include_unobtainable=True.
        svc.set_gem_links(["Infernal Cry"], label="Warcry", set_main=True)
        warcry_default = {
            str(s.get("name", "")).lower()
            for s in svc.list_valid_supports(slot="main", rank_by_dps=False)
        }
        assert "murderous intent" not in warcry_default
        warcry_unobt = {
            str(s.get("name", "")).lower()
            for s in svc.list_valid_supports(
                slot="main", rank_by_dps=False, include_unobtainable=True
            )
        }
        assert "murderous intent" in warcry_unobt

        # Composite (name, baseType) lookup resolves distinct Grand Spectrum jewels
        eval_res = svc.bridge.call(
            "eval_uniques",
            {
                "slot": "main",
                "targetSlot": "Jewel 1",
                "fields": ["TotalEHP", "CombinedDPS"],
                "candidates": [
                    {"name": "Grand Spectrum", "baseType": "Ruby", "key": "Grand Spectrum|Ruby"},
                    {
                        "name": "Grand Spectrum",
                        "baseType": "Emerald",
                        "key": "Grand Spectrum|Emerald",
                    },
                    {
                        "name": "Grand Spectrum",
                        "baseType": "Sapphire",
                        "key": "Grand Spectrum|Sapphire",
                    },
                ],
            },
        )
        results = eval_res["results"]
        assert set(results.keys()) == {
            "Grand Spectrum|Ruby",
            "Grand Spectrum|Emerald",
            "Grand Spectrum|Sapphire",
        }
        # All three templates must exist (not missing_template)
        for key, row in results.items():
            assert row.get("error") != "missing_template", f"Missing composite template for {key}"
