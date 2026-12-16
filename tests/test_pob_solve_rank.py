# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from poe2brain import mcp_server
from poe2brain.cli import app
from poe2brain.config import get_pob2_dir
from poe2brain.pob import BuildService, Pob2Bridge
from poe2brain.pob.upgrades import execute_rank_uniques
from poe2brain.pob.what_if import execute_solve_for


@pytest.fixture(scope="module")
def ranger() -> Iterator[BuildService]:
    with BuildService(bridge=Pob2Bridge(use_daemon=False), owns_bridge=True) as svc:
        svc.create_character("Ranger", level=80)
        svc.set_config(custom_mods="+12% to Fire Resistance")
        yield svc


def test_minimum_resistance_and_unreachable_cap(ranger: BuildService) -> None:
    original = ranger.export_build(fmt="xml")
    history = ranger.list_slots()
    before = ranger.get_stats().fire_resist
    for threshold in (75, 76, before):
        result = execute_solve_for(
            ranger,
            slot="main",
            solve_for="+#% to Fire Resistance",
            target=f"FireResist={threshold}",
        )
        assert result["before_stats"]["FireResist"] == before
        assert result["after_stats"]["FireResist"] == min(75, threshold)
        assert result["value_needed"] == (threshold - before if threshold <= 75 else None)
        assert result["evaluations"] <= 12
    assert ranger.export_build(fmt="xml") == original
    assert ranger.list_slots() == history


def test_damage_ratio_and_missing_output(ranger: BuildService) -> None:
    result = execute_solve_for(
        ranger,
        slot="main",
        solve_for="Adds # to #*2 Physical Damage to Attacks",
        target="CombinedDPS>=150",
    )
    roll = result["value_needed"]
    assert 0 < roll <= result["max_value"]
    assert result["modifier"] == f"Adds {roll} to {2 * roll} Physical Damage to Attacks"
    assert result["before_stats"]["CombinedDPS"] < 150 <= result["after_stats"]["CombinedDPS"]
    assert 0 < result["evaluations"] <= 12
    missing = execute_solve_for(
        ranger, slot="main", solve_for="+# to maximum Life", target="UnknownOutput=1"
    )
    assert missing["value_needed"] is None
    assert missing["before_stats"]["UnknownOutput"] is None
    assert missing["after_stats"]["UnknownOutput"] is None


def test_rank_body_armour_limit_and_requirements(ranger: BuildService) -> None:
    original = ranger.export_build(fmt="xml")
    history = ranger.list_slots()
    report = execute_rank_uniques(
        ranger, slot="main", rank_uniques_slot="Body Armour", metric="TotalEHP", limit=5
    )
    assert report["candidate_count"] >= 77
    rows = report["ranked"]
    assert len(rows) == 5
    gains = [row["delta"]["TotalEHP"] for row in rows]
    assert gains == sorted(gains, reverse=True)
    assert gains[0] > 0
    assert any(row["attribute_violations"] for row in rows)
    assert ranger.export_build(fmt="xml") == original
    assert ranger.list_slots() == history


def test_offhand_caps_and_incompatible_items(ranger: BuildService) -> None:
    report = execute_rank_uniques(
        ranger, slot="main", rank_uniques_slot="Weapon 2", metric="ColdResist", limit=60
    )
    shield = next(row for row in report["ranked"] if row["name"] == "Kaltenhalt")
    assert shield["delta"]["ColdResist"] == 40
    assert shield["delta"]["ColdResistMax"] == 5
    assert shield["resist_caps"]["ColdResist"] == 80
    incompatible = [row for row in report["unmodeled"] if row["reason"] == "incompatible_slot"]
    assert incompatible and all(row["delta"] is None for row in incompatible)


def test_cli_and_mcp_modes(
    ranger: BuildService, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(get_pob2_dir()))
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    monkeypatch.setenv("POE2BRAIN_NO_AUTO_UPDATE", "1")
    monkeypatch.setattr(mcp_server, "get_build_service", lambda: ranger)
    snapshot = mcp_server.save_pob_slot_snapshot(ranger, "main")
    original = snapshot.read_bytes()
    runner = CliRunner()
    target = f"Life={ranger.get_stats().life + 25}"
    template = "+# to maximum Life"
    solved = mcp_server.poe2_pob_what_if(solve_for=template, target=target)
    assert solved["after_stats"]["Life"] >= solved["threshold"]
    rejected = mcp_server.poe2_pob_what_if(solve_for=template, target=target, apply=True)
    assert rejected["error_type"] == "ValueError"
    cli = runner.invoke(
        app, ["pob", "what-if", "--solve-for", template, "--target", target, "--json"]
    )
    assert cli.exit_code == 0, cli.output
    assert json.loads(cli.stdout)["value_needed"] == solved["value_needed"]

    ranked = mcp_server.poe2_pob_eval_item(rank_uniques_slot="Ring 2", limit=60)
    rows = ranked["ranked"]
    assert rows[0]["delta"]["CombinedDPS"] > 0
    ring = next(row for row in rows if row["name"] == "Andvarius")
    assert ring["delta"]["FireResist"] == -20
    assert ring["resist_caps"]["FireResist"] == 75
    assert len(rows) + len(ranked["unmodeled"]) == ranked["candidate_count"]
    assert all(row["delta"] is None for row in ranked["unmodeled"])
    cli = runner.invoke(
        app, ["pob", "eval-item", "--rank-uniques", "Ring 2", "--limit", "2", "--json"]
    )
    assert cli.exit_code == 0, cli.output
    assert json.loads(cli.stdout)["ranked"] == rows[:2]
    assert snapshot.read_bytes() == original
