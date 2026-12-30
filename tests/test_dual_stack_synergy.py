# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for Wave 1 + Wave 2 dual-stack `pob4agents` + `poe2brain` synergy features."""

from __future__ import annotations

import json
import os
import stat
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import GameRealm, set_game_realm
from poe2brain.filters.build_profile import parse_build_profile, summarize_build_tailoring
from poe2brain.filters.grammar import get_filter_gamedata_index
from poe2brain.mcp import _MCP_TOOL_REGISTRY, core_tools, filter_tools, knowledge_tools, trade_tools
from poe2brain.models.trade import CurrencyQuote
from poe2brain.setup import doctor
from poe2brain.setup.mcp_clients import (
    check_dual_stack_tool_collisions,
    setup_mcp_clients,
)
from poe2brain.setup.pob4agents import clear_pob4agents_cache, detect_pob4agents
from poe2brain.trade.economy import EconomyService
from poe2brain.trade.economy_sources import (
    ReferenceRates,
    _candidate_alias_slugs,
    _LeagueSnapshot,
    _MergedMarketEntry,
)
from poe2brain.trade.farming import recommend_farming_strategies
from poe2brain.trade.upgrade_ev import (
    compute_confidence_tries,
    evaluate_craft_plan,
    evaluate_upgrades,
)

# Exact 10 MCP tools exported by Path-of-Agents/pob4agents (poe2/apps/mcp/src/tools/register.ts)
POB4AGENTS_MCP_TOOLS = frozenset(
    {
        "poe2_import_build",
        "poe2_diagnose_build",
        "poe2_inspect_build",
        "poe2_what_if",
        "poe2_export_build",
        "poe2_ground",
        "poe2_craft_and_item",
        "poe2_trade_and_regex",
        "poe2_get_guide",
        "poe2_submit_cookbook",
    }
)


def _mock_pob2_binary(
    tmp_path: Path,
    *,
    version: str = "0.3.1",
    with_engine: bool = True,
    with_tree_1_0: bool = True,
) -> Path:
    bin_path = tmp_path / "pob2"
    bin_path.write_text(f"#!/bin/sh\necho 'pob2 {version}'\n", encoding="utf-8")
    bin_path.chmod(bin_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    runtime_dir = tmp_path / "pob4agents2"
    engine_poe2 = runtime_dir / "engine" / "PoE2"
    engine_poe2.mkdir(parents=True, exist_ok=True)
    if with_engine:
        (engine_poe2 / "Launch.lua").write_text("-- mock launch\n", encoding="utf-8")
    if with_tree_1_0:
        tree_1_0 = engine_poe2 / "TreeData" / "1_0"
        tree_1_0.mkdir(parents=True, exist_ok=True)
        (tree_1_0 / "tree.json").write_text("{}", encoding="utf-8")
    return bin_path


def _mock_economy_service() -> EconomyService:
    svc = EconomyService()
    league = "Conquerors of Wraeclast"
    rates = ReferenceRates(
        league=league,
        exalted=1.0,
        chaos_exalted=15.0,
        divine_exalted=100.0,
        chaos_per_divine=6.67,
        rates_in_exalted={"exalted": 1.0, "chaos": 15.0, "divine": 100.0},
    )
    raw_items = [
        ("Divine Orb", "currency", 100.0),
        ("Exalted Orb", "currency", 1.0),
        ("Chaos Orb", "currency", 15.0),
        ("Orb of Alchemy", "currency", 2.0),
        ("Orb of Annulment", "currency", 40.0),
        ("Omen of Whittling", "ritual", 300.0),
        ("Omen of Dextral Erasure", "ritual", 150.0),
        ("Omen of Dextral Exaltation", "ritual", 80.0),
        ("Greater Essence of Torment", "essences", 25.0),
        ("Greater Iron Rune", "runes", 12.0),
        ("Distilled Fear", "delirium", 30.0),
        ("Hand of Wisdom and Action", "unique", 400.0),
        ("Ingenuity", "unique", 800.0),
    ]
    entries_by_id: dict[str, _MergedMarketEntry] = {}
    alias_to_id: dict[str, str] = {}
    for name, category, ex in raw_items:
        slugs = _candidate_alias_slugs(name)
        item_id = slugs[0]
        quote = CurrencyQuote(
            id=item_id,
            name=name,
            category=category,
            exalted=ex,
            divine=round(ex / 100.0, 4),
            chaos=round(ex / 15.0, 4),
            league=league,
            source="mock_live",
        )
        entries_by_id[item_id] = _MergedMarketEntry(
            id=item_id,
            name=name,
            category=category,
            league=league,
            item_id=None,
            base_type=None,
            scout_exalted=ex,
            ninja_exalted=ex,
            volume_divine=50.0,
            max_volume_currency="divine",
            change_7d_pct=0.0,
            quote=quote,
        )
        for slug in slugs:
            alias_to_id[slug] = item_id

    snap = _LeagueSnapshot(
        fetched_at=time.time(),
        rates=rates,
        entries_by_id=entries_by_id,
        alias_to_id=alias_to_id,
        updated_at="2026-04-01T00:00:00Z",
    )
    svc._snapshots[league] = snap
    return svc


def test_zero_mcp_tool_name_collision_with_pob4agents() -> None:
    poe2brain_tools = frozenset(fn.__name__ for fn in _MCP_TOOL_REGISTRY)
    assert poe2brain_tools.isdisjoint(POB4AGENTS_MCP_TOOLS)


def test_detect_pob4agents_present_and_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clear_pob4agents_cache()
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("POB2_BIN", raising=False)
    monkeypatch.delenv("POB4AGENTS_BIN", raising=False)
    monkeypatch.delenv("POB2_ENGINE_DIR", raising=False)

    # 1. Present with mock binary + engine + alive daemon PID
    if os.name != "nt":
        bin_path = _mock_pob2_binary(tmp_path, version="0.3.1", with_engine=True)
        runtime_dir = tmp_path / "pob4agents2"
        (runtime_dir / "daemon_poe2.json").write_text(
            json.dumps({"pid": os.getpid()}), encoding="utf-8"
        )
        monkeypatch.setenv("POB2_BIN", str(bin_path))
        monkeypatch.setenv("POB2_RUNTIME_DIR", str(runtime_dir))

        detected = detect_pob4agents()
        assert detected["detected"] is True
        assert detected["version"] == "0.3.1"
        assert detected["engine_ready"] is True
        assert detected["daemon_running"] is True
        assert "pob2_lua_sim" in detected["capabilities"]
        assert detected["install_hint"] is None

        status = core_tools.poe2_status()
        assert status["tool_count"] == 15
        assert status["dual_stack_ready"] is True
        assert status["pob4agents"]["version"] == "0.3.1"

        doc = doctor.run_doctor(repo_dir=tmp_path, home=tmp_path)
        assert doc["dual_stack_ready"] is True
        assert doc["pob4agents"]["detected"] is True

        runner = CliRunner()
        ver = runner.invoke(app, ["version", "--json"])
        assert ver.exit_code == 0
        ver_json = json.loads(ver.stdout)
        assert ver_json["dual_stack_ready"] is True
        assert ver_json["pob4agents"]["detected"] is True

    # 2. Absent when POB2_BIN points to missing path
    clear_pob4agents_cache()
    monkeypatch.setenv("POB2_BIN", str(tmp_path / "missing_pob2"))
    monkeypatch.setenv("POB2_RUNTIME_DIR", str(tmp_path / "missing_runtime"))
    absent = detect_pob4agents()
    assert absent["detected"] is False
    assert absent["binary_path"] is None
    assert absent["engine_ready"] is False
    assert absent["install_hint"]
    assert core_tools.poe2_status()["dual_stack_ready"] is False


def test_build_profile_filter_bridge_generates_validated_tailored_filter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    set_game_realm(GameRealm.INTERNATIONAL)

    # Combined pob4agents summary + items + agent upgrade needs
    pob4agents_profile = {
        "summary": {
            "build": {
                "className": "Monk",
                "ascendClassName": "Acolyte of Chayula",
                "level": 96,
                "mainSkill": "Ice Shot",
            },
            "defence": {
                "Armour": 0,
                "Evasion": 7940,
                "EnergyShield": 1262,
                "FireResist": 68,
                "ColdResist": 75,
                "LightningResist": 75,
                "ChaosResist": 15,
                "SpiritUnreserved": -40,
            },
            "attrDeficits": {"dex": 18},
        },
        "items": {
            "items": [
                {"slot": "Weapon 1", "rarity": "Rare", "baseName": "Gemini Bow"},
                {"slot": "Body Armour", "rarity": "Rare", "baseName": "Sleek Jacket"},
                {
                    "slot": "Gloves",
                    "rarity": "Unique",
                    "name": "Hand of Wisdom and Action, Furtive Wraps",
                    "baseName": "Furtive Wraps",
                },
            ]
        },
        "target_bases": ["Gemini Bow", "Sleek Jacket"],
        "target_uniques": ["Hand of Wisdom and Action", "Headhunter"],
        "target_omens": ["Omen of Whittling"],
        "crafting_currencies": ["Greater Essence of Torment"],
        "budget_tier": "endgame",
    }

    idx = get_filter_gamedata_index()
    ctx = parse_build_profile(pob4agents_profile, index=idx)
    assert ctx.class_name == "Monk"
    assert ctx.ascendancy_name == "Acolyte of Chayula"
    assert ctx.budget_tier == "endgame"
    assert ctx.min_ilvl == 82
    assert "fire" in ctx.uncapped_resists
    assert "chaos" in ctx.uncapped_resists
    assert "spirit" in ctx.stat_gaps
    assert "dexterity" in ctx.stat_gaps
    assert "Gemini Bow" in ctx.target_bases
    assert "Omen of Whittling" in ctx.target_crafting_items

    summary = summarize_build_tailoring(ctx, idx)
    assert "Headhunter" in summary["target_uniques_resolved"]
    assert summary["target_uniques_resolved"]["Headhunter"] == "Heavy Belt"
    assert "Solar Amulet" in summary["stat_gap_bases"]

    # End-to-end MCP tool generation + validation
    out_filter = tmp_path / "monk_endgame.filter"
    res = filter_tools.poe2_filter_generate(
        build_profile=pob4agents_profile,
        offline=True,
        out_path=str(out_filter),
    )
    assert "error" not in res
    assert res["strictness"] == "strict"  # auto-selected from budget_tier="endgame"
    assert res["validation"]["valid"] is True
    assert res["validation"]["error_count"] == 0
    assert res["build_tailoring"]["budget_tier"] == "endgame"

    filter_text = out_filter.read_text(encoding="utf-8")
    assert "Gemini Bow" in filter_text
    assert "Heavy Belt" in filter_text
    assert "Omen of Whittling" in filter_text
    assert "Solar Amulet" in filter_text
    recheck = filter_tools.poe2_filter_validate(filter_text)
    assert recheck["valid"] is True and recheck["error_count"] == 0

    # CLI `--build-profile <json_file>` parity
    profile_file = tmp_path / "profile.json"
    profile_file.write_text(json.dumps(pob4agents_profile), encoding="utf-8")
    cli_out = tmp_path / "cli_monk.filter"
    runner = CliRunner()
    cli_res = runner.invoke(
        app,
        [
            "filter",
            "generate",
            "--build-profile",
            str(profile_file),
            "--offline",
            "--out",
            str(cli_out),
            "--json",
        ],
    )
    assert cli_res.exit_code == 0, cli_res.output
    cli_payload = json.loads(cli_res.stdout)
    assert cli_payload["validation"]["valid"] is True
    assert cli_payload["build_tailoring"]["target_bases"] == ["Gemini Bow", "Sleek Jacket"]


def test_confidence_tries_and_craft_ev_math() -> None:
    ci = compute_confidence_tries(0.25, step_cost_exalted=40.0)
    assert ci["tries_mean"] == 4.0
    assert ci["tries_63"] == 4
    assert ci["tries_80"] == 6
    assert ci["tries_90"] == 9
    assert ci["cost_mean_ex"] == 160.0
    assert ci["cost_80_ex"] == 240.0
    assert ci["cost_90_ex"] == 360.0

    # Zero probability returns None (never fake 0.0)
    zero_ci = compute_confidence_tries(0.0, step_cost_exalted=50.0)
    assert zero_ci["tries_mean"] is None
    assert zero_ci["cost_mean_ex"] is None

    svc = _mock_economy_service()
    craft = evaluate_craft_plan(
        svc,
        {
            "name": "Whittling Suffix Finish",
            "base_cost_div": 2.0,
            "buy_price_div": 20.0,
            "steps": [
                {
                    "name": "Omen of Whittling + Chaos reroll",
                    "materials": {"Omen of Whittling": 1, "Chaos Orb": 1},
                    "hit_probability": 0.25,
                }
            ],
        },
    )
    # Attempt cost = 300 + 15 = 315 Ex (3.15 Div). Mean 4 tries = 1260 Ex + 200 Ex base = 1460 Ex
    assert craft["total_mean_ex"] == 1460.0
    assert craft["total_mean_div"] == 14.6
    assert craft["total_p80_div"] == 20.9
    assert craft["missing_prices"] == []
    assert craft["buy_vs_craft"]["verdict"] == "craft_expected_cheaper"
    assert craft["buy_vs_craft"]["p80_beats_buy"] is False

    # Missing price stays None and is listed explicitly (anti-defensive, never 0.0)
    missing = evaluate_craft_plan(
        svc,
        {
            "name": "Unpriced Mythic Step",
            "steps": [
                {"name": "Unknown", "materials": {"Nonexistent Orb of Nothing": 1}}
            ],
        },
    )
    assert missing["total_mean_ex"] is None
    assert missing["missing_prices"] == ["Nonexistent Orb of Nothing"]


def test_evaluate_upgrades_mcp_and_cli_ranking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    set_game_realm(GameRealm.INTERNATIONAL)
    svc = _mock_economy_service()

    candidates = [
        {
            "name": "Ingenuity Belt",
            "slot": "Belt",
            "item_query": "Ingenuity",
            "dps_delta": 40000,
            "dps_delta_pct": 16.0,
            "ehp_delta": 0,
            "ehp_delta_pct": 0.0,
        },
        {
            "name": "HOWA Gloves",
            "slot": "Gloves",
            "item_query": "Hand of Wisdom and Action",
            "dps_delta": 36000,
            "dps_delta_pct": 14.4,
            "ehp_delta": 1200,
            "ehp_delta_pct": 6.0,
        },
        {
            "name": "Crafted Gemini Bow",
            "slot": "Weapon 1",
            "price_div": 12.0,
            "dps_delta": 60000,
            "dps_delta_pct": 24.0,
            "craft_plan": {
                "base_cost_div": 1.0,
                "steps": [
                    {
                        "name": "Essence slam",
                        "materials": {
                            "Greater Essence of Torment": 4,
                            "Omen of Dextral Erasure": 1,
                        },
                        "hit_probability": 0.5,
                    }
                ],
            },
        },
    ]

    ranked = evaluate_upgrades(svc, candidates=candidates, budget="10d")
    assert ranked["candidate_count"] == 3
    assert ranked["budget_div"] == 10.0
    # Crafted Gemini Bow: 4*25+150=250 Ex/try -> 2 tries=500 Ex + 100 Ex base = 600 Ex (6 Div)
    # 24% / 6 Div = 4.0%/Div vs HOWA (14.4 + 0.5*6.0) / 4 = 4.35 -> HOWA ranks #1.
    by_name = {c["name"]: c for c in ranked["candidates"]}
    assert by_name["Crafted Gemini Bow"]["recommended_acquisition"] == "craft"
    assert by_name["Crafted Gemini Bow"]["effective_cost_div"] == 6.0
    assert by_name["Crafted Gemini Bow"]["dps_per_divine"] == 10000.0
    assert by_name["HOWA Gloves"]["rank"] == 1
    assert by_name["HOWA Gloves"]["within_budget"] is True
    assert by_name["Ingenuity Belt"]["effective_cost_div"] == 8.0

    # MCP + CLI integration via monkeypatched economy service
    monkeypatch.setattr("poe2brain.mcp.common.get_economy_service", lambda: svc)
    mcp_res = trade_tools.poe2_evaluate_upgrades(candidates=candidates, budget="10d")
    assert "error" not in mcp_res
    assert mcp_res["candidates"][0]["name"] == "HOWA Gloves"

    cand_file = tmp_path / "candidates.json"
    cand_file.write_text(json.dumps(candidates), encoding="utf-8")
    runner = CliRunner()
    cli_res = runner.invoke(
        app,
        ["econ", "evaluate", str(cand_file), "--budget", "10d", "--json"],
    )
    assert cli_res.exit_code == 0, cli_res.output
    cli_payload = json.loads(cli_res.stdout)
    assert cli_payload["candidates"][0]["name"] == "HOWA Gloves"


def test_pob2_version_and_tree_1_0_compatibility_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.name == "nt":
        pytest.skip("POSIX shell mock binary")

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("POB4AGENTS_BIN", raising=False)
    monkeypatch.delenv("POB2_ENGINE_DIR", raising=False)

    # 1. Compatible 0.3.1 + TreeData/1_0 -> 0 warnings, dual_stack_ready=True
    ok_dir = tmp_path / "ok"
    ok_dir.mkdir()
    ok_bin = _mock_pob2_binary(ok_dir, version="0.3.1", with_engine=True, with_tree_1_0=True)
    clear_pob4agents_cache()
    monkeypatch.setenv("POB2_BIN", str(ok_bin))
    monkeypatch.setenv("POB2_RUNTIME_DIR", str(ok_dir / "pob4agents2"))
    det_ok = detect_pob4agents()
    assert det_ok["version_ok"] is True
    assert det_ok["tree_1_0_ready"] is True
    assert det_ok["compatibility_warnings"] == []
    doc_ok = doctor.run_doctor(repo_dir=tmp_path, home=tmp_path)
    assert doc_ok["dual_stack_ready"] is True
    assert not [i for i in doc_ok["issues"] if i["code"].startswith("pob2_")]

    # 2. Outdated 0.1.6 -> version_ok=False, dual_stack_ready=False, pob2_outdated issue
    old_dir = tmp_path / "old"
    old_dir.mkdir()
    old_bin = _mock_pob2_binary(old_dir, version="0.1.6", with_engine=True, with_tree_1_0=True)
    clear_pob4agents_cache()
    monkeypatch.setenv("POB2_BIN", str(old_bin))
    monkeypatch.setenv("POB2_RUNTIME_DIR", str(old_dir / "pob4agents2"))
    det_old = detect_pob4agents()
    assert det_old["version_ok"] is False
    assert any("0.3.0" in w for w in det_old["compatibility_warnings"])
    doc_old = doctor.run_doctor(repo_dir=tmp_path, home=tmp_path)
    assert doc_old["dual_stack_ready"] is False
    old_codes = {i["code"] for i in doc_old["issues"]}
    assert "pob2_outdated" in old_codes

    # 3. 0.3.1 missing TreeData/1_0 -> tree_1_0_ready=False, pob2_tree_1_0_missing issue
    notree_dir = tmp_path / "notree"
    notree_dir.mkdir()
    notree_bin = _mock_pob2_binary(
        notree_dir, version="0.3.1", with_engine=True, with_tree_1_0=False
    )
    clear_pob4agents_cache()
    monkeypatch.setenv("POB2_BIN", str(notree_bin))
    monkeypatch.setenv("POB2_RUNTIME_DIR", str(notree_dir / "pob4agents2"))
    det_nt = detect_pob4agents()
    assert det_nt["version_ok"] is True
    assert det_nt["tree_1_0_ready"] is False
    assert any("1_0" in w for w in det_nt["compatibility_warnings"])
    doc_nt = doctor.run_doctor(repo_dir=tmp_path, home=tmp_path)
    nt_issues = {i["code"]: i for i in doc_nt["issues"]}
    assert "pob2_tree_1_0_missing" in nt_issues
    assert "bootstrap" in nt_issues["pob2_tree_1_0_missing"]["fix"]


def test_setup_mcp_with_pob4agents_unified_config_and_zero_collisions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.name == "nt":
        pytest.skip("POSIX shell mock binary")

    clear_pob4agents_cache()
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    bin_path = _mock_pob2_binary(tmp_path, version="0.3.1", with_engine=True, with_tree_1_0=True)
    monkeypatch.setenv("POB2_BIN", str(bin_path))
    monkeypatch.setenv("POB2_RUNTIME_DIR", str(tmp_path / "pob4agents2"))

    col = check_dual_stack_tool_collisions()
    assert col["collision_count"] == 0
    assert col["collisions"] == []
    assert col["poe2brain_tool_count"] == 15
    assert col["pob4agents_tool_count"] == 10
    assert col["combined_tool_count"] == 25

    res = setup_mcp_clients(
        clients=["generic", "claude", "cursor", "codex"],
        with_pob4agents=True,
        dry_run=True,
        home=tmp_path,
        repo_dir=tmp_path,
    )
    assert res["ok"] is True
    assert res["with_pob4agents"] is True
    assert res["tool_collision_check"]["collision_count"] == 0
    assert res["combined_tool_count"] == 25
    assert res["pob4agents"]["binary_path"] == str(bin_path)
    assert set(res["entries"].keys()) == {"pob4agents", "poe2brain"}
    assert res["entries"]["pob4agents"]["command"] == str(bin_path)

    by_id = res["clients"]
    generic_cfg = json.loads(by_id["generic"]["json"])
    assert set(generic_cfg["mcpServers"].keys()) == {"pob4agents", "poe2brain"}
    claude_cfg = json.loads(by_id["claude"]["snippet"])
    assert set(claude_cfg["mcpServers"].keys()) == {"pob4agents", "poe2brain"}
    assert "[mcp_servers.pob4agents]" in by_id["codex"]["snippet"]
    assert "[mcp_servers.poe2brain]" in by_id["codex"]["snippet"]

    # Streamable HTTP URL mode
    http_res = setup_mcp_clients(
        clients=["generic"],
        with_pob4agents=True,
        pob4agents_url="http://127.0.0.1:38420/mcp",
        dry_run=True,
        home=tmp_path,
        repo_dir=tmp_path,
    )
    assert http_res["entries"]["pob4agents"]["url"] == "http://127.0.0.1:38420/mcp"

    # CLI parity
    runner = CliRunner()
    cli_res = runner.invoke(
        app,
        ["setup-mcp", "--with-pob4agents", "--client", "generic", "--dry-run", "--json"],
    )
    assert cli_res.exit_code == 0, cli_res.output
    cli_payload = json.loads(cli_res.stdout)
    assert cli_payload["with_pob4agents"] is True
    assert cli_payload["tool_collision_check"]["collision_count"] == 0


def test_direct_pob2_shopping_list_and_craft_plan_ingestion_with_farming_hours(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    set_game_realm(GameRealm.INTERNATIONAL)
    svc = _mock_economy_service()

    # Farming strategy emits estimated_div_per_hour
    farm_plan = recommend_farming_strategies(svc, stage="mid")
    assert farm_plan["strategies"]
    assert farm_plan["strategies"][0]["estimated_div_per_hour"] is not None
    assert farm_plan["strategies"][0]["estimated_div_per_hour"] > 0

    # Real pob2 0.3.1 `pob2 trade shopping-list --json` schema
    pob2_shopping_list = {
        "ok": True,
        "game": "poe2",
        "tier": "L0",
        "searchApiCalls": 0,
        "realm": "poe2",
        "league": "Conquerors of Wraeclast",
        "currency": "exalted",
        "economyBasis": "live",
        "maxLevel": 96,
        "items": [
            {
                "slot": "Gloves",
                "name": "Hand of Wisdom and Action, Furtive Wraps",
                "baseType": "Furtive Wraps",
                "rarity": "UNIQUE",
                "queryKind": "unique_exact",
                "tradeUrl": "https://www.pathofexile.com/trade2/search/poe2/mock_howa",
                "loadBearingTags": ["intelligence_stack"],
            },
            {
                "slot": "Weapon 1",
                "name": "Viper Volley, Gemini Bow",
                "baseType": "Gemini Bow",
                "rarity": "RARE",
                "queryKind": "rare_weighted",
                "tradeUrl": "https://www.pathofexile.com/trade2/search/poe2/mock_bow",
                "loadBearingTags": ["phys_dps", "additional_arrow"],
            },
        ],
        "consumables": [
            {
                "kind": "socketable",
                "name": "Greater Iron Rune",
                "quantity": 2,
                "unitPriceEx": None,
                "totalPriceEx": None,
                "tradeUrl": "https://www.pathofexile.com/trade2/search/poe2/mock_rune",
            },
            {
                "kind": "anoint_emotion",
                "name": "Distilled Fear",
                "quantity": 3,
                "unitPriceEx": 30,
                "totalPriceEx": 90,
                "tradeUrl": "https://www.pathofexile.com/trade2/search/poe2/mock_distilled",
            },
        ],
        "warnings": [],
    }

    sl_res = evaluate_upgrades(
        svc,
        shopping_list=pob2_shopping_list,
        farming_div_per_hour=4.0,
    )
    assert sl_res["candidate_count"] == 2
    assert sl_res["farming_benchmark"]["estimated_div_per_hour"] == 4.0
    by_slot = {c["slot"]: c for c in sl_res["candidates"]}
    assert by_slot["Gloves"]["buy_cost_div"] == 4.0
    assert by_slot["Gloves"]["hours_to_fund"] == 1.0
    assert by_slot["Weapon 1"]["buy_cost_div"] is None  # rare_weighted stays None
    assert by_slot["Weapon 1"]["trade_url"].endswith("mock_bow")
    sl_summary = sl_res["shopping_list_summary"]
    assert sl_summary["uniques_total_div"] == 4.0
    # 2 * 12 Ex (Greater Iron Rune) + 3 * 30 Ex (Distilled Fear) = 114 Ex = 1.14 Div
    assert sl_summary["consumables_total_ex"] == 114.0
    assert sl_summary["consumables_total_div"] == 1.14
    assert sl_summary["known_total_div"] == 5.14
    assert sl_summary["known_total_hours_to_fund"] == round(5.14 / 4.0, 2)

    # Real pob2 0.3.1 `pob2 craft plan --json` (v1) + `craft plan-v2 --json` (ssp_v2)
    pob2_craft_v1 = {
        "ok": True,
        "game": "poe2",
        "patch": "0.5",
        "baseType": "Gemini Bow",
        "baseSlug": "gemini_bow",
        "ilvl": 82,
        "targets": ["increased Physical Damage"],
        "expectedCostEx": 950.0,
        "expectedCostDiv": 9.5,
        "p50CostEx": 700.0,
        "p80CostEx": 1300.0,
        "p95CostEx": 2100.0,
        "restartRate": 0.12,
        "recommendation": "Craft looks competitive",
        "buyPriceEx": 1200.0,
        "buyVsCraft": {"verdict": "craft", "savingsEx": 250.0},
        "policySteps": [
            {
                "stepIndex": 1,
                "stage": "prefix",
                "action": "Chaos Orb",
                "omens": ["Omen of Whittling"],
                "goal": "Hit T2+ Phys",
                "stepCostEx": 320.0,
                "hitProbability": 0.5,
                "onMiss": "retry",
            },
            {
                "stepIndex": 2,
                "stage": "suffix",
                "action": "Exalted Orb",
                "omens": ["Omen of Dextral Exaltation"],
                "goal": "Finish suffix",
                "stepCostEx": 85.0,
                "hitProbability": 0.5,
                "onMiss": "retry",
            },
        ],
    }
    pob2_craft_v2 = {
        "ok": True,
        "game": "poe2",
        "engine": "ssp_v2",
        "baseType": "Sleek Jacket",
        "ilvl": 82,
        "mustHaveTargets": ["increased Evasion Rating"],
        "recommendedProfile": "balanced",
        "verdict": "craft",
        "buyPriceEx": 900.0,
        "routes": [
            {
                "profileId": "balanced",
                "expectedCostEx": 420.0,
                "expectedCostDiv": 4.2,
                "p50CostEx": 350.0,
                "p80CostEx": 580.0,
                "p95CostEx": 900.0,
                "restartRate": 0.05,
                "policySteps": [
                    {
                        "stepIndex": 1,
                        "stage": "prefix",
                        "action": "Greater Essence of Torment",
                        "omens": [],
                        "goal": "Lock lightning/evasion",
                        "stepCostEx": 25.0,
                        "hitProbability": 0.5,
                    }
                ],
            }
        ],
    }

    craft_v1_res = evaluate_upgrades(
        svc,
        craft_plan=pob2_craft_v1,
        farming_div_per_hour=5.0,
    )
    v1_out = craft_v1_res["craft_plan"]
    # Step 1: Omen of Whittling (300) + Chaos (15) = 315 Ex * 2 tries = 630 Ex
    # Step 2: Omen of Dextral Exaltation (80) + Exalted (1) = 81 Ex * 2 tries = 162 Ex
    # Total mean = 792 Ex = 7.92 Div vs buy 12 Div -> craft_expected_cheaper
    assert v1_out["total_mean_ex"] == 792.0
    assert v1_out["total_mean_div"] == 7.92
    assert v1_out["buy_vs_craft"]["verdict"] == "craft_expected_cheaper"
    assert v1_out["pob2_mdp_reference"]["expected_cost_div"] == 9.5
    assert v1_out["hours_to_fund_mean"] == round(7.92 / 5.0, 2)
    assert v1_out["buy_vs_craft"]["hours_to_fund_buy"] == round(12.0 / 5.0, 2)

    craft_v2_res = evaluate_upgrades(
        svc,
        craft_plan=pob2_craft_v2,
        farming_div_per_hour=5.0,
    )
    v2_out = craft_v2_res["craft_plan"]
    assert v2_out["pob2_mdp_reference"]["source_schema"] == "pob2_craft_plan_v2"
    assert v2_out["total_mean_ex"] == 50.0  # 25 Ex * 2 tries
    assert v2_out["hours_to_fund_mean"] == 0.1

    # CLI stdin (`-`) auto-detection for both shopping-list and craft plan
    monkeypatch.setattr("poe2brain.mcp.common.get_economy_service", lambda: svc)
    runner = CliRunner()
    cli_sl = runner.invoke(
        app,
        ["econ", "evaluate", "-", "--stage", "mid", "--json"],
        input=json.dumps(pob2_shopping_list),
    )
    assert cli_sl.exit_code == 0, cli_sl.output
    cli_sl_json = json.loads(cli_sl.stdout)
    assert cli_sl_json["shopping_list_summary"]["known_total_div"] == 5.14
    assert cli_sl_json["farming_benchmark"]["estimated_div_per_hour"] > 0

    cli_cp = runner.invoke(
        app,
        ["econ", "evaluate", "-", "--div-per-hour", "4", "--json"],
        input=json.dumps(pob2_craft_v1),
    )
    assert cli_cp.exit_code == 0, cli_cp.output
    cli_cp_json = json.loads(cli_cp.stdout)
    assert cli_cp_json["craft_plan"]["total_mean_ex"] == 792.0
    assert cli_cp_json["craft_plan"]["hours_to_fund_mean"] == round(7.92 / 4.0, 2)


def test_next_milestone_diff_loot_filter_and_timeline_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    set_game_realm(GameRealm.INTERNATIONAL)

    current_profile = {
        "summary": {
            "build": {
                "className": "Monk",
                "ascendClassName": "Acolyte of Chayula",
                "level": 84,
                "mainSkill": "Ice Shot",
            },
            "defence": {
                "FireResist": 65,
                "ColdResist": 75,
                "LightningResist": 75,
                "ChaosResist": 0,
            },
        },
        "equipped_bases": ["Sleek Jacket", "Cultist Bow"],
        "unique_items": ["Hand of Wisdom and Action"],
    }
    milestone_profile = {
        "character": "TopChayula_Week4",
        "class": "Monk",
        "ascendancy": "Acolyte of Chayula",
        "level": 96,
        "skills": ["Ice Shot"],
        "equipped_bases": ["Sleek Jacket", "Gemini Bow", "Falconer's Jacket"],
        "unique_items": ["Hand of Wisdom and Action", "Headhunter"],
        "target_omens": ["Omen of Whittling"],
        "crafting_currencies": ["Greater Essence of Torment"],
    }

    out_filter = tmp_path / "milestone_diff.filter"
    res = filter_tools.poe2_filter_generate(
        build_profile=current_profile,
        milestone_profile=milestone_profile,
        offline=True,
        out_path=str(out_filter),
    )
    assert "error" not in res
    assert res["validation"]["valid"] is True
    assert res["validation"]["error_count"] == 0
    assert res["validation"]["warning_count"] == 0

    diff = res["milestone_diff"]
    assert diff["mode"] == "next_milestone_diff"
    assert diff["level_delta"] == 12
    assert "Gemini Bow" in diff["upgrade_bases"]
    assert "Falconer's Jacket" in diff["upgrade_bases"]
    assert "Sleek Jacket" in diff["already_equipped_bases"]
    assert "Sleek Jacket" not in diff["upgrade_bases"]
    assert "Headhunter" in diff["new_target_uniques"]
    assert "Hand of Wisdom and Action" in diff["already_owned_uniques"]
    assert "Hand of Wisdom and Action" not in diff["new_target_uniques"]
    assert "Omen of Whittling" in diff["target_crafting_items"]

    text = out_filter.read_text(encoding="utf-8")
    assert "Next Milestone Diff" in text
    assert "Gemini Bow" in text
    assert "Falconer's Jacket" in text
    assert "Heavy Belt" in text  # Headhunter base
    assert "Omen of Whittling" in text
    # Generic PoB catch-all weapon block must be suppressed in milestone diff mode
    assert "pob_top_weapons_ilvl81" not in text

    # probe_timeline=True report mode (single input with >=2 snapshots)
    timeline_report = {
        "earliest_available_label": "day-3",
        "stepping_stone_label": "week-2",
        "latest_available_label": "week-4",
        "probed_points": [
            {
                "label": "day-3",
                "available": True,
                "class": "Monk",
                "ascendancy": "Acolyte of Chayula",
                "level": 82,
                "equipped_bases": ["Sleek Jacket"],
                "unique_items": [],
            },
            {
                "label": "week-2",
                "available": True,
                "class": "Monk",
                "ascendancy": "Acolyte of Chayula",
                "level": 93,
                "equipped_bases": ["Sleek Jacket", "Gemini Bow"],
                "unique_items": ["Headhunter"],
            },
        ],
    }
    tl_out = tmp_path / "timeline_diff.filter"
    tl_res = filter_tools.poe2_filter_generate(
        milestone_profile=timeline_report,
        offline=True,
        out_path=str(tl_out),
    )
    assert tl_res["validation"]["valid"] is True
    assert tl_res["validation"]["error_count"] == 0
    assert tl_res["milestone_diff"]["current_label"] == "day-3"
    assert tl_res["milestone_diff"]["target_label"] == "week-2"
    assert tl_res["milestone_diff"]["upgrade_bases"] == ["Gemini Bow"]

    # CLI `--milestone-profile` parity
    cur_f = tmp_path / "cur.json"
    ms_f = tmp_path / "ms.json"
    cur_f.write_text(json.dumps(current_profile), encoding="utf-8")
    ms_f.write_text(json.dumps(milestone_profile), encoding="utf-8")
    cli_out = tmp_path / "cli_diff.filter"
    runner = CliRunner()
    cli_res = runner.invoke(
        app,
        [
            "filter",
            "generate",
            "--build-profile",
            str(cur_f),
            "--milestone-profile",
            str(ms_f),
            "--offline",
            "--out",
            str(cli_out),
            "--json",
        ],
    )
    assert cli_res.exit_code == 0, cli_res.output
    cli_payload = json.loads(cli_res.stdout)
    assert cli_payload["validation"]["valid"] is True
    assert cli_payload["milestone_diff"]["upgrade_bases"] == ["Gemini Bow", "Falconer's Jacket"]


def test_discover_combos_emits_pob2_verify_snippets() -> None:
    combos = knowledge_tools.poe2_discover_combos(mode="combos", top_k=5)
    assert "error" not in combos
    assert combos["hypotheses"]
    for c in combos["hypotheses"]:
        verify = c.get("pob2_verify")
        assert isinstance(verify, dict)
        assert verify["ground"].startswith("pob2 ground ")
        assert "--json" in verify["ground"]
        assert verify["what_if"].startswith("pob2 ")
        assert "--json" in verify["what_if"]

    structural = knowledge_tools.poe2_discover_combos(mode="structural", top_k=5)
    assert "error" not in structural
    assert structural["detectors"]
    checked = 0
    for rows in structural["detectors"].values():
        for row in rows[:3]:
            if isinstance(row, dict):
                verify = row.get("pob2_verify")
                assert isinstance(verify, dict)
                assert verify["ground"].startswith("pob2 ground ")
                assert verify["what_if"].startswith("pob2 what-if ")
                checked += 1
    assert checked > 0
