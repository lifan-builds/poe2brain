# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from poe2brain import cli, config
from poe2brain.cli import app
from poe2brain.config import CN_MARKET_URL, GameRealm
from poe2brain.mcp import (
    common,
    core_tools,
    filter_tools,
    knowledge_tools,
    ninja_tools,
    trade_tools,
)


def test_cli_mcp_share_realm_and_expose_15_tools(tmp_path, monkeypatch):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    runner = CliRunner()
    assert core_tools.poe2_status()["game_realm"] is None
    assert runner.invoke(app, ["init", "cn", "--json"]).exit_code == 0
    assert core_tools.poe2_status()["game_realm"] == "cn"
    assert core_tools.poe2_status()["default_league"] is None
    assert runner.invoke(app, ["init", "international", "--json"]).exit_code == 0
    assert core_tools.poe2_status()["game_realm"] == "international"
    names = {tool.name for tool in common.get_mcp_server("core")._tool_manager.list_tools()}
    assert len(names) == 15
    assert {
        "poe2_status",
        "poe2_filter_presets",
        "poe2_market_economy",
        "poe2_evaluate_upgrades",
    } <= names


def test_cn_prices_and_ladder_do_not_use_international_providers(tmp_path, monkeypatch):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    config.set_game_realm(GameRealm.CN)
    quote_res = trade_tools.poe2_market_economy(query="Divine Orb", mode="quote")
    assert CN_MARKET_URL in quote_res["hint"]
    assert ninja_tools.poe2_ninja_search()["error_type"] == "RealmUnavailableError"
    assert knowledge_tools.poe2_meta_ladder()["game_realm"] == "cn"
    result = CliRunner().invoke(app, ["econ", "price", "Divine Orb", "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["game_realm"] == "cn"


def test_ninja_hint_explains_how_to_override_saved_cn_realm(tmp_path, monkeypatch):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv("POE2_REALM", raising=False)
    config.set_game_realm(GameRealm.CN)

    with pytest.raises(config.RealmUnavailableError) as exc:
        common.get_ninja_service()
    assert "POE2_REALM=international" in exc.value.hint
    assert config.CN_IMPORT_HELP in exc.value.hint

    monkeypatch.setenv("POE2_REALM", "international")
    assert config.get_game_realm() == GameRealm.INTERNATIONAL


def test_cn_restyle_keeps_player_rules_and_marks_price_source(tmp_path, monkeypatch):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    config.set_game_realm(GameRealm.CN)
    source = 'Show\n    BaseType == "Divine Orb"\n    SetFontSize 40\n'
    result = filter_tools.poe2_filter_restyle(source=source)
    assert result["league"] is None
    assert result["price_source"] == "source_filter_priorities"
    assert result["filter_text"] == source
    assert result["injected_override_blocks"] == 0
    assert result["validation"]["valid"]


def test_first_terminal_use_prompts_once_and_json_is_noninteractive(tmp_path, monkeypatch):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    result = CliRunner().invoke(app, ["status", "--json"])
    assert json.loads(result.stdout)["game_realm"] is None
    answers = iter([GameRealm.CN])
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(cli.sys.stderr, "isatty", lambda: True)
    monkeypatch.setattr(cli, "_prompt_realm", lambda: next(answers))
    cli._choose_first_realm()
    cli._choose_first_realm()
    assert core_tools.poe2_status()["game_realm"] == "cn"


def test_cn_filter_install_and_reference_prices(tmp_path, monkeypatch):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    config.set_game_realm(GameRealm.CN)
    presets = filter_tools.poe2_filter_presets()
    assert presets["detected_poe2_filter_dir"] is None
    assert presets["default_league"] is None
    assert "--install-dir" in presets["install_hint"]
    managed = tmp_path / "WeGameFilters" / "current"
    blocked = filter_tools.poe2_filter_generate(install=True, install_dir=str(managed))
    assert "WeGameFilters" in blocked["error"]
    assert not managed.exists()

    preview = tmp_path / "preview.html"
    compiled = filter_tools.poe2_filter_restyle(
        source='Show\n    BaseType == "Divine Orb"\n',
        preview_html=str(preview),
        install=True,
        install_dir=str(tmp_path / "client"),
    )
    assert compiled["validation"]["valid"]
    assert (tmp_path / "client" / (compiled["filter_name"] + ".filter")).is_file()
    assert "国服" in preview.read_text(encoding="utf-8")


def test_cn_cached_market_snapshot_is_labelled_as_proxy(tmp_path, monkeypatch):
    from poe2brain.trade.price_snapshot import resolve_crafting_price_snapshot

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv("POE2BRAIN_PRICE_SNAPSHOT")
    config.set_game_realm(GameRealm.CN)
    bundle = tmp_path / "http" / "market_bundle"
    bundle.mkdir(parents=True)
    manifest = {"manifest": {"slices": [{"league": "Standard", "sha256": "abc"}]}}
    (bundle / "manifest_test.json").write_text(json.dumps(manifest))
    (bundle / "slice_abc.json.gz").write_text('{"crafting_prices_ex":{"Chaos Orb": 4}}')
    snap = resolve_crafting_price_snapshot("Standard")
    assert snap.region == "international_proxy_for_cn"
    assert snap.source == "cached_market_snapshot:Standard"
    assert snap.prices_ex["Chaos Orb"] == 4
