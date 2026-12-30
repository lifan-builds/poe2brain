# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for Wave 1 dual-stack `pob4agents` + `poe2brain` synergy features."""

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
from poe2brain.mcp import _MCP_TOOL_REGISTRY, core_tools, filter_tools, trade_tools
from poe2brain.models.trade import CurrencyQuote
from poe2brain.setup import doctor
from poe2brain.setup.pob4agents import clear_pob4agents_cache, detect_pob4agents
from poe2brain.trade.economy import EconomyService
from poe2brain.trade.economy_sources import (
    ReferenceRates,
    _candidate_alias_slugs,
    _LeagueSnapshot,
    _MergedMarketEntry,
)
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


def _mock_pob2_binary(tmp_path: Path, *, version: str = "0.3.1", with_engine: bool = True) -> Path:
    bin_path = tmp_path / "pob2"
    bin_path.write_text(f"#!/bin/sh\necho 'pob2 {version}'\n", encoding="utf-8")
    bin_path.chmod(bin_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    runtime_dir = tmp_path / "pob4agents2"
    engine_poe2 = runtime_dir / "engine" / "PoE2"
    engine_poe2.mkdir(parents=True)
    if with_engine:
        (engine_poe2 / "Launch.lua").write_text("-- mock launch\n", encoding="utf-8")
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
        ("Chaos Orb", "currency", 15.0),
        ("Omen of Whittling", "ritual", 300.0),
        ("Omen of Dextral Erasure", "ritual", 150.0),
        ("Greater Essence of Torment", "essences", 25.0),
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
