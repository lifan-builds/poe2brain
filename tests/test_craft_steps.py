# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import get_pob2_dir
from poe2brain.crafting.orb_value import _branches, _select, _summary, execute_orb_value
from poe2brain.crafting.pool import ModPoolEngine
from poe2brain.crafting.practice import execute_practice
from poe2brain.crafting.steps import resolve_step, rolled_state
from poe2brain.mcp import common, crafting_tools, pob_tools
from poe2brain.pob import BuildService, Pob2Bridge
from poe2brain.trade.item_parser import parse_clipboard_item

RING = """Item Class: Rings
Rarity: Rare
Storm Touch
Gold Ring
--------
Item Level: 82
--------
10% increased Rarity of Items found (implicit)
--------
+100 to maximum Life
+34% to Cold Resistance"""
MAGIC = """Rarity: Magic
Gold Ring
--------
Item Level: 82
--------
+34% to Cold Resistance"""


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(get_pob2_dir()))
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    monkeypatch.setenv("POE2BRAIN_NO_AUTO_UPDATE", "1")


def test_practice_cli_mcp_persist_replay_and_reject_illegal_step(tmp_path: Path) -> None:
    runner = CliRunner()
    args = ["craft", "practice"]
    cli = runner.invoke(
        app,
        [
            *args,
            "start",
            "lab",
            "--base",
            "Gold Ring",
            "--ilvl",
            "82",
            "--seed",
            "15",
            "--mod",
            "+100 to maximum Life",
            "--json",
        ],
    )
    assert cli.exit_code == 0, cli.output
    start = json.loads(cli.stdout)
    assert start["mods"][0]["text"] == "+100 to maximum Life"
    assert (tmp_path / "craft_practice" / "lab.json").exists()
    assert not any(g["family"] == "IncreasedLife" for g in start["pool"])
    assert sum(g["weight"] for g in start["pool"]) == start["pool_weight"]
    omen = "Omen of Dextral Exaltation"
    step = crafting_tools.poe2_craft_next(session="lab", apply="Exalted Orb", omen=omen)
    assert step["mods"][1]["side"] == "suffix"
    assert step["history"][1]["omens"] == [omen]
    assert step["pool_weight"] < start["pool_weight"]
    bad = crafting_tools.poe2_craft_next(session="lab", apply="Orb of Transmutation")
    assert bad["error_type"] == "ValueError"
    cli = runner.invoke(app, [*args, "show", "lab", "--json"])
    assert json.loads(cli.stdout)["history"] == step["history"]
    cli = runner.invoke(app, [*args, "undo", "lab", "--json"])
    assert json.loads(cli.stdout)["mods"] == start["mods"]
    cli = runner.invoke(app, [*args, "apply", "lab", "Exalted Orb", "--omen", omen, "--json"])
    assert json.loads(cli.stdout)["mods"] == step["mods"]
    assert crafting_tools.poe2_craft_next(session="lab", undo=True)["step"] == 0
    assert crafting_tools.poe2_craft_next(session="../lab")["error_type"] == "ValueError"


def test_practice_normal_to_rare_and_family_exclusion() -> None:
    with ModPoolEngine() as engine:
        start = execute_practice(engine, session="a", base="Gold Ring", ilvl=82, seed=1)
        assert start["rarity"] == "normal" and start["pool_weight"] > 0
        for count, step in enumerate(["transmute", "augment", "regal"], 1):
            item = execute_practice(engine, session="a", apply=step)
            assert len(item["mods"]) == count
            assert item["rarity"] == ("rare" if count == 3 else "magic")
        with pytest.raises(ValueError, match="Duplicate"):
            execute_practice(
                engine,
                session="b",
                base="Gold Ring",
                ilvl=82,
                mods=["+15 to maximum Life", "+110 to maximum Life"],
            )
        with pytest.raises(ValueError, match="incompatible"):
            execute_practice(engine, session="a", apply="Exalted Orb", omens=["Omen of Whittling"])


def test_exact_removals_essences_and_conditional_tier_weights() -> None:
    with ModPoolEngine() as engine:
        state = rolled_state(engine, parse_clipboard_item(RING))
        assert [m.stat_text for m in state.mods] == [
            "+100 to maximum Life",
            "+34% to Cold Resistance",
        ]
        spec, flags = resolve_step(engine, state, "Chaos Orb", ["Omen of Whittling"])
        chaos = list(_branches(engine, state, spec, flags))
        assert {r for r, _, _ in chaos} == {(0,)}
        assert sum(p for _, _, p in chaos) == pytest.approx(1)
        sub = state.clone()
        sub.mods.pop(0)
        pool = engine.eligible_pool(sub)
        assert chaos[0][2] == pytest.approx(pool[0][1] / sum(w for _, w in pool))
        assert all(m[0].family_id != sub.mods[0].family_id for _, m, _ in chaos)
        spec, flags = resolve_step(engine, state, "Annulment", ["Omen of Greater Annulment"])
        assert list(_branches(engine, state, spec, flags)) == [((0, 1), (), 1)]
        spec, flags = resolve_step(engine, state, "Perfect Essence of the Mind", [])
        assert [p for _, _, p in _branches(engine, state, spec, flags)] == [0.5, 0.5]
        magic = rolled_state(engine, parse_clipboard_item(MAGIC))
        spec, flags = resolve_step(engine, magic, "Essence of the Body", [])
        forced = list(_branches(engine, magic, spec, flags))
        assert len(forced) == 1 and forced[0][2] == 1
        assert "maximum Life" in forced[0][1][0].stat_text


def test_double_draw_groups_orders_and_counts_failed_evaluations(monkeypatch) -> None:
    with ModPoolEngine() as engine:
        state = rolled_state(engine, parse_clipboard_item(RING))
        spec, flags = resolve_step(engine, state, "Exalted Orb", ["Omen of Greater Exaltation"])
        choices = engine.eligible_pool(state)
        a = choices[0][0]
        b = next(m for m, _ in choices if a.family_id != m.family_id)
        monkeypatch.setattr(
            engine,
            "eligible_pool",
            lambda s, **kw: [
                (m, w) for m, w in [(a, 1), (b, 3)] if m.family_id not in s.blocked_families()
            ],
        )
        rows, count = _select(engine, state, spec, flags)
        assert count == 1 and rows[0]["probability"] == 1
    service = Mock()
    service.bridge.call.return_value = {
        "results": [{"ok": True, "after": {"EffectiveDPS": 10, "TotalEHP": None}}]
        + [{"ok": False}] * 60
    }
    report = execute_orb_value(
        service, item_text=RING, slot="main", equip_slot="Ring 1", orb="Exalted Orb"
    )
    assert report["evaluations"] == 60 < report["outcome_count"]
    assert report["unmodeled_mass"] == 1
    assert report["delta_ehp"] is report["delta_dps"] is report["chance_brick"] is None
    assert len(service.bridge.call.call_args.args[1]["items"]) == 61
    summary = _summary([{"x": -3, "probability": 0.1}, {"x": 5, "probability": 0.4}], "x")
    assert summary == {
        "mass": 0.5,
        "expected": 3.4,
        "p10": -3,
        "p50": 5,
        "p90": 5,
        "chance_improved": 0.8,
    }


def test_real_pob_orb_cli_mcp_against_pasted_item_without_mutation(monkeypatch) -> None:
    with BuildService(bridge=Pob2Bridge(use_daemon=False), owns_bridge=True) as service:
        service.create_character("Sorceress", "Stormweaver", level=85, slot="orb")
        service.set_gem_links(["Spark 20/20"], slot="orb", include_in_full_dps=True, set_main=True)
        monkeypatch.setattr(common, "get_build_service", lambda: service)
        path = common.save_pob_slot_snapshot(service, "orb")
        original = path.read_bytes()
        xml = service.export_build(slot="orb", fmt="xml")
        report = pob_tools.poe2_pob_eval_item(
            slot="orb", equip_slot="Ring 1", item_text=RING, orb="Orb of Annulment"
        )
        assert report["baseline"]["dps"] > 0
        assert report["unmodeled_mass"] == 0
        assert report["chance_brick"] == 0.5
        assert report["delta_ehp"]["expected"] < 0
        assert report["delta_dps"]["expected"] == 0
        assert report["outcome_count"] == 2
        result = CliRunner().invoke(
            app,
            [
                "craft",
                "orb-value",
                "--slot",
                "orb",
                "--equip-slot",
                "Ring 1",
                "--item-text",
                RING,
                "--orb",
                "Orb of Annulment",
                "--json",
            ],
        )
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout)["outcomes"] == report["outcomes"]
        assert service.export_build(slot="orb", fmt="xml") == xml
        assert path.read_bytes() == original


def test_hybrid_is_one_removal_and_fractured_roll_survives() -> None:
    text = """Rarity: Rare
Storm Reach
Warmonger Bow
--------
Item Level: 82
--------
77% increased Physical Damage
+185 to Accuracy Rating
18% increased Attack Speed (fractured)"""
    with ModPoolEngine() as engine:
        state = rolled_state(engine, parse_clipboard_item(text))
        assert len(state.mods) == 2
        assert state.mods[0].stat_text == "77% increased Physical Damage\n+185 to Accuracy Rating"
        spec, flags = resolve_step(engine, state, "Annulment", [])
        assert list(_branches(engine, state, spec, flags)) == [((0,), (), 1.0)]
        step = execute_practice(engine, session="bow", item_text=text, seed=7)
        assert step["mods"][1]["fractured"]
        step = execute_practice(engine, session="bow", apply="Annulment")
        assert [m["text"] for m in step["mods"]] == ["18% increased Attack Speed"]


def test_chaos_cap_keeps_every_removal_and_original_probabilities() -> None:
    with ModPoolEngine() as engine:
        state = rolled_state(engine, parse_clipboard_item(RING + "\n+33 to Strength"))
        spec, flags = resolve_step(engine, state, "Chaos Orb", [])
        rows, count = _select(engine, state, spec, flags)
        assert len(rows) == 60 < count
        assert {r["removed"][0] for r in rows} == {m.stat_text for m in state.mods}
        assert 0 < sum(r["probability"] for r in rows) < 1
