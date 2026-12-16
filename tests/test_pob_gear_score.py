# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app, pob_cmds
from poe2brain.config import get_pob2_dir
from poe2brain.mcp import common, pob_tools
from poe2brain.pob import BuildService, Pob2Bridge
from poe2brain.pob.gear_score import execute_gear_score

RING = """Rarity: RARE
Trial Grip
Gold Ring
Item Level: 82
Implicits: 1
10% increased Rarity of Items found
+50 to maximum Life
+30% to Fire Resistance
+25 to Strength
Adds 3 to 6 Physical Damage to Attacks
Unrecorded Modifier
{fractured}+33 to Intelligence"""


@pytest.fixture(scope="module")
def ranger() -> Iterator[BuildService]:
    with BuildService(bridge=Pob2Bridge(use_daemon=False), owns_bridge=True) as svc:
        svc.create_character("Ranger", level=80, slot="gear")
        svc.equip_item(RING, target_slot="Ring 1", slot="gear")
        svc.equip_item(
            "Rarity: RARE\nTrial Mail\nIron Cuirass\nImplicits: 0\n+33 to maximum Life",
            target_slot="Body Armour",
            slot="gear",
        )
        svc.set_config(custom_mods="+100% to Fire Resistance", slot="gear")
        yield svc


def test_gear_score_measures_each_line_without_changing_build(ranger: BuildService) -> None:
    original = ranger.export_build(slot="gear", fmt="xml")
    history = ranger.list_slots()
    report = execute_gear_score(ranger, slot="gear")
    assert ranger.export_build(slot="gear", fmt="xml") == original
    assert ranger.list_slots() == history
    items = {item["equipment_slot"]: item["lines"] for item in report["items"]}
    assert set(items) == {"Body Armour", "Ring 1"}
    assert items["Body Armour"][0]["weakest"]
    lines = items["Ring 1"]
    assert sum(row["weakest"] for row in lines) == 1
    scores = [row["score"] for row in lines if row["score"] is not None]
    assert scores == sorted(scores, reverse=True)
    by_index = {row["index"]: row for row in lines}
    assert by_index[1]["group"] == "implicit"
    assert by_index[1]["max_roll_delta"] is None
    life = by_index[2]
    assert life["display_tier"] == 5 and life["roll_percentile"] == 52.6
    assert life["max_roll"] == "+139 to maximum Life"
    assert life["removal_delta"]["TotalEHP"] < 0 < life["max_roll_delta"]["TotalEHP"]
    fire = by_index[3]
    assert fire["must_not_remove"] and not fire["weakest"]
    assert fire["requirements"] == {"MissingFireResist": 25}
    assert fire["removal_delta"]["MissingFireResist"] == 25
    assert fire["max_roll_delta"]["MissingFireResist"] == 0
    strength = by_index[4]
    assert strength["must_not_remove"] and strength["requirements"]["Str"] > 0
    damage = by_index[5]
    assert damage["max_roll"] == "Adds 19 to 32 Physical Damage to Attacks"
    assert damage["removal_delta"]["CombinedDPS"] < 0 < damage["max_roll_delta"]["CombinedDPS"]
    unsupported = by_index[6]
    assert unsupported["score"] is unsupported["removal_delta"] is None
    assert unsupported["must_not_remove"] is None and not unsupported["weakest"]
    assert by_index[7]["group"] == "fractured"
    assert by_index[7]["max_roll_delta"]["CombinedDPS"] == 0
    assert report["evaluations"] == 12


def test_named_rune_and_pob_range_are_measured(ranger: BuildService) -> None:
    ranger.create_character("Ranger", level=80, slot="rune")
    ranger.equip_item(
        "Rarity: RARE\nTrial Mail\nIron Cuirass\nSockets: S\nRune: Desert Rune\n"
        "Implicits: 0\n{range:0.5}+(40-59) to maximum Life",
        target_slot="Body Armour",
        slot="rune",
    )
    report = execute_gear_score(ranger, slot="rune")
    lines = report["items"][0]["lines"]
    fire = next(row for row in lines if row["text"] == "+14% to Fire Resistance")
    assert fire["group"] == "rune" and fire["must_not_remove"]
    assert fire["removal_delta"]["MissingFireResist"] == 14
    life = next(row for row in lines if row["group"] == "explicit")
    assert life["display_tier"] is not None and life["max_roll"] == "+250 to maximum Life"
    assert life["max_roll_delta"]["TotalEHP"] > 0


def test_gear_score_cli_and_mcp(
    ranger: BuildService, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(get_pob2_dir()))
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    monkeypatch.setenv("POE2BRAIN_NO_AUTO_UPDATE", "1")
    monkeypatch.setattr(common, "get_build_service", lambda: ranger)
    monkeypatch.setattr(pob_cmds, "get_build_service", lambda: ranger)
    snapshot = common.save_pob_slot_snapshot(ranger, "gear")
    original = snapshot.read_bytes()
    result = pob_tools.poe2_pob_eval_item(slot="gear", gear_score=True, equip_slot="chest")
    assert [item["equipment_slot"] for item in result["items"]] == ["Body Armour"]
    args = ["pob", "eval-item", "--gear-score", "--slot", "gear", "--equip-slot", "Body Armour"]
    runner = CliRunner()
    cli = runner.invoke(app, [*args, "--json"])
    assert cli.exit_code == 0, cli.output
    assert json.loads(cli.stdout)["items"] == result["items"]
    human = runner.invoke(app, args)
    assert human.exit_code == 0 and "Weakest" in human.stdout
    assert runner.invoke(app, [*args, "--item-text", RING]).exit_code != 0
    for options in ({"rank_uniques_slot": "Helmet"}, {"item_text": RING}, {"equip_slot": "Belt"}):
        error = pob_tools.poe2_pob_eval_item(slot="gear", gear_score=True, **options)
        assert error["error_type"] == "ValueError"
    assert snapshot.read_bytes() == original


def test_gear_score_global_budget_and_missing_results() -> None:
    svc = Mock()
    raw = "Rarity: RARE\nTrial Grip\nGold Ring\nImplicits: 0\n" + "+50 to maximum Life\n" * 41
    svc.inspect_build.return_value = {
        "items": [
            {"slot": slot, "name": "Trial Grip", "baseName": "Gold Ring", "raw": raw}
            for slot in ("Ring 1", "Ring 2")
        ]
    }
    svc.bridge.call.return_value = {"results": [{"ok": False}] * 80}
    report = execute_gear_score(svc)
    svc.bridge.call.assert_called_once()
    method, params = svc.bridge.call.call_args.args
    assert method == "diff_items_batch"
    assert len(params["items"]) == report["evaluations"] == 80
    assert report["skipped_by_limit"] == 84
    for item in report["items"]:
        assert sum(p["targetSlot"] == item["equipment_slot"] for p in params["items"]) == 40
        assert len(item["lines"]) == 41
        for row in item["lines"]:
            assert row["removal_delta"] is row["max_roll_delta"] is row["score"] is None
            assert not row["weakest"]


def test_best_available_tier_and_missing_pob_field() -> None:
    svc = Mock()
    raw = (
        "Rarity: RARE\nTrial Grip\nGold Ring\nImplicits: 0\n"
        "{desecrated}+10 to Strength and Intelligence\n+9999 to maximum Life"
    )
    svc.inspect_build.return_value = {
        "items": [{"slot": "Ring 1", "name": "Trial Grip", "baseName": "Gold Ring", "raw": raw}]
    }

    def evaluate(method: str, params: dict) -> dict:
        before = dict.fromkeys(params["fields"], 100)
        after = {**before, "CombinedDPS": None, "MissingChaosResist": 105}
        return {"results": [{"ok": True, "before": before, "after": after}] * len(params["items"])}

    svc.bridge.call.side_effect = evaluate
    rolled, invalid = execute_gear_score(svc)["items"][0]["lines"]
    assert rolled["display_tier"] == 2
    assert rolled["max_roll"] == "+15 to Strength and Intelligence"
    assert rolled["max_roll_delta"]["CombinedDPS"] is rolled["score"] is None
    assert rolled["must_not_remove"] and rolled["requirements"] == {"MissingChaosResist": 5}
    assert invalid["display_tier"] is invalid["max_roll"] is invalid["max_roll_delta"] is None
