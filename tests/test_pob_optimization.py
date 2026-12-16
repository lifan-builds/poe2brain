# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import get_pob2_dir
from poe2brain.mcp import common, pob_tools
from poe2brain.pob import BuildService, Pob2Bridge
from poe2brain.pob.optimization import _gaps, _links, _tree_search, execute_optimization
from poe2brain.pob.tree_ops import _build_passives


@pytest.fixture(scope="module")
def spark() -> Iterator[BuildService]:
    with BuildService(bridge=Pob2Bridge(use_daemon=False), owns_bridge=True) as svc:
        svc.create_character("Sorceress", level=90)
        svc.set_gem_links(["Spark 1/0"])
        svc.set_config(custom_mods="+200 to all Attributes\n500% increased Mana Regeneration Rate")
        svc.equip_item(
            "Rarity: RARE\nTrial Mail\nIron Cuirass\nSockets: S\nImplicits: 0\n+40 to maximum Life",
            target_slot="Body Armour",
        )
        svc.load_build(svc.export_build(fmt="xml"))
        yield svc


def test_family_exclusion_and_resource_gaps() -> None:
    gems = [
        {"gemId": "a", "gemFamily": "A", "families": ["a", "shared"]},
        {"gemId": "b", "gemFamily": "B", "families": ["shared"]},
        {"gemId": "c", "gemFamily": "C"},
    ]
    assert list(_links(gems, 2)) == [("a", "c"), ("b", "c")]
    assert not list(_links(gems, 3))
    stats = dict(
        Str=20,
        ReqStr=21,
        Dex=20,
        ReqDex=1,
        Int=10,
        ReqInt=5,
        Life=100,
        ManaCost=11,
        ManaUnreserved=10,
        ManaPerSecondCost=20,
        ManaRegenRecovery=12,
        SpiritUnreserved=-2,
        MissingFireResist=2,
        MissingColdResist=0,
    )
    assert _gaps(stats, 105, True, True) == {
        "Str": 1,
        "Life": 5,
        "Fire": 2,
        "Lightning": None,
        "Spirit": 2,
        "Mana": 1,
        "ManaRegenRecovery": 4,
    }


def test_local_search_crosses_a_neutral_travel_node(monkeypatch) -> None:
    # A greedy first step toward 2 misses the stronger branch 3 -> 4.
    edges = {1: {2, 3}, 2: {1}, 3: {1, 4}, 4: {3}}
    graph = SimpleNamespace(
        adjacency=edges,
        passive_ids={2, 3, 4},
        nodes={
            i: SimpleNamespace(
                is_class_start=i == 1,
                is_free_allocate=False,
                is_jewel_socket=False,
                is_multiple_choice=False,
                is_keystone=False,
                is_notable=False,
                stats=[],
            )
            for i in edges
        },
        reachable_within=lambda roots, n: {i: 1 for r in roots for i in edges[r] - roots},
    )
    summary = {
        "tree": {
            "allocatedNodeIds": [1],
            "weaponSet1NodeIds": [],
            "weaponSet2NodeIds": [],
            "weaponSet3NodeIds": [],
        },
        "character": {"level": 3, "passivePointsUsed": 0, "goldRespecPerPoint": 1},
    }
    monkeypatch.setattr(
        "poe2brain.pob.optimization._build_passives", lambda *_: (graph, {1}, summary)
    )

    def measure(change):
        path = change["added"]
        assert len(path) <= 2 and not change["removed"]
        value = 30 if path == [3, 4] else 15 if 2 in path else 10
        return {"tree": {"allocatedNodeIds": [1, *path]}, "stats": {"CombinedDPS": value}}

    plans = _tree_search(
        None, "test", measure, {"CombinedDPS": 10}, "CombinedDPS", 2, 9, lambda s: {}
    )
    assert plans["greedy"]["added"] == [2]
    assert plans["improved"]["added"] == [3, 4]
    assert plans["local_evals"] > 0


def test_connected_refund_and_both_plans(spark: BuildService) -> None:
    slot = "refund"
    spark.create_character("Sorceress", level=2, slot=slot)
    spark.set_gem_links(["Spark 1/0"], slot=slot)
    graph, start, _ = _build_passives(spark, slot, None)
    leaf = next(
        i
        for i in graph.reachable_within(start, 1)
        if "damage" not in " ".join(graph.nodes[i].stats).lower()
    )
    spark.alloc_passive_nodes([leaf], slot=slot)
    spark.load_build(spark.export_build(slot, fmt="xml"), slot=slot)
    before = spark.export_build(slot, fmt="xml")
    result = execute_optimization(spark, slot=slot, mode="respec", points=2, max_evals=8)
    assert result["evaluations"] == 1 + result["greedy_evals"] + result["local_evals"] <= 8
    assert result["improved"]["net_gain"] >= result["greedy"]["net_gain"] > 0
    for plan in (result["greedy"], result["improved"]):
        assert plan["removed"] == [leaf]
        assert plan["points"] == 2
        assert plan["added"][0] in graph.reachable_within(start, 1)
        assert (
            plan["respec_gold"]
            == spark.estimate_gold_respec_cost(2, refunded_passives=1).total_gold_cost
        )
        assert plan["net_gain"] == pytest.approx(
            plan["after"]["CombinedDPS"] - result["before"]["CombinedDPS"]
        )
    assert spark.export_build(slot, fmt="xml") == before


def test_link_requirements_and_joint_verification(spark: BuildService, monkeypatch) -> None:
    spark.switch_slot("main")
    before = spark.export_build(fmt="xml")
    history = spark.list_slots()
    calls = []
    real = spark.bridge.call

    def track(method, params=None, **kwargs):
        if method == "optimization_trial":
            calls.append(params)
        return real(method, params, **kwargs)

    monkeypatch.setattr(spark.bridge, "call", track)
    supports = execute_optimization(spark, slot="main", mode="supports", sockets=3, max_evals=14)
    assert supports["evaluations"] == len(calls) <= 14
    assert set(supports["combinations_by_size"]) == {2, 3}
    best = supports["best"]
    assert 2 <= len(best["support_ids"]) <= 3
    assert best["links"][0] == "Spark"
    assert best["delta"]["CombinedDPS"] == best["net_gain"] > 0
    assert best["after"]["ManaCost"] > 0
    assert sum(best["after"]["Req" + a] for a in ("Dex", "Int")) > 0
    assert not supports["unmet_constraints"]
    calls.clear()
    joint = execute_optimization(spark, slot="main", mode="joint", points=2, max_evals=36)
    assert joint["evaluations"] == len(calls) <= 36
    assert calls[-1]["keep"] and not calls[-1]["change"]
    assert all(call["slot"].startswith("__opt_") for call in calls)
    assert all(joint["stage_evaluations"].values())
    assert joint["passes"] >= 2
    assert joint["net_gain"] > 0
    assert joint["net_gain"] == pytest.approx(
        sum(c["delta"]["CombinedDPS"] for c in joint["changes"])
    )
    assert {"respec", "supports", "gem_levels"} <= {c["stage"] for c in joint["changes"]}
    assert spark.export_build(fmt="xml") == before
    assert spark.list_slots() == history


def test_joint_ehp_uses_real_sockets(spark: BuildService) -> None:
    before = spark.export_build(fmt="xml")
    result = execute_optimization(
        spark, slot="main", mode="joint", goal="ehp", points=0, max_evals=13
    )
    rune = next(c for c in result["changes"] if c["stage"] == "runes")
    assert len(rune["change"]["runes"]["Body Armour"]) == 1
    assert rune["delta"]["TotalEHP"] > 0
    assert result["net_gain"] > 0
    assert result["evaluations"] <= 13
    assert spark.export_build(fmt="xml") == before


def test_cli_mcp_previews_and_limits(spark: BuildService, monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(get_pob2_dir()))
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    monkeypatch.setenv("POE2BRAIN_NO_AUTO_UPDATE", "1")
    monkeypatch.setattr(common, "get_build_service", lambda: spark)
    snapshot = common.save_pob_slot_snapshot(spark, "main")
    original = snapshot.read_bytes()
    cases = [
        (
            ["respec", "--cap-resists", "--min-life", "9999"],
            pob_tools.poe2_pob_tree,
            dict(mode="respec", cap_resists=True, min_life=9999),
            "improved",
        ),
        (
            ["supports", "--optimize", "--sockets", "3"],
            pob_tools.poe2_pob_supports,
            dict(optimize=True, sockets=3),
            "best",
        ),
        (
            ["optimize", "--goal", "ehp"],
            pob_tools.poe2_pob_what_if,
            dict(optimize_goal="ehp"),
            "after",
        ),
    ]
    for cmd, fn, kwargs, key in cases:
        out = fn(max_evals=1, **kwargs)
        cli = CliRunner().invoke(app, ["pob", *cmd, "--max-evals", "1", "--json"])
        assert cli.exit_code == 0, cli.output
        data = json.loads(cli.stdout)
        assert data["evaluations"] == out["evaluations"] == 1
        assert data[key] == out[key]
        if key == "improved":
            assert set(out[key]["unmet_constraints"]) == {"Life", "Fire", "Cold", "Lightning"}
    assert (
        pob_tools.poe2_pob_what_if(optimize_goal="dps", apply=True)["error_type"] == "ValueError"
    )
    assert snapshot.read_bytes() == original
