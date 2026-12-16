# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Offline slot workflows against native PoB2 without a socket daemon."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from copy import deepcopy
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import get_pob2_dir, get_pob_slot_snapshot_path
from poe2brain.mcp import common, pob_tools
from poe2brain.pob import BuildService, Pob2Bridge
from poe2brain.pob.guide_importers import (
    GuideBuildSpec,
    GuideGemSpec,
    GuideItemSpec,
    GuideSkillGroup,
    synthesize_pob2_xml,
)


@pytest.fixture(scope="module")
def engine() -> Iterator[BuildService]:
    bridge = Pob2Bridge(pob2_dir=get_pob2_dir(), use_daemon=False, auto_bootstrap=False)
    with BuildService(bridge=bridge, owns_bridge=True) as svc:
        yield svc


@pytest.fixture(autouse=True)
def isolated(engine: BuildService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    monkeypatch.setenv("POE2BRAIN_NO_AUTO_UPDATE", "1")
    monkeypatch.setattr(common, "get_build_service", lambda: engine)


def _xml(level: int, skill: str = "Spark", life: int = 80) -> str:
    return synthesize_pob2_xml(
        GuideBuildSpec(
            title="Test",
            class_name="Sorceress",
            ascendancy_name="Stormweaver",
            level=level,
            skill_groups=[GuideSkillGroup(is_main=True, gems=[GuideGemSpec(skill)])],
            items=[
                GuideItemSpec(
                    slot="Ring 1",
                    raw_text=(
                        "Rarity: RARE\nTest Band\nGold Ring\nItem Level: 82\nImplicits: 0\n"
                        f"+{life} to maximum Life"
                    ),
                ),
            ],
        )
    )


def _cli(*args: str, code: int = 0) -> dict:
    result = CliRunner().invoke(app, ["pob", *args, "--json"])
    assert result.exit_code == code, (result.output, result.exception)
    return json.loads(result.stdout)


def test_reload_and_conflict_across_cli_and_mcp(tmp_path: Path, engine: BuildService) -> None:
    source = tmp_path / "test.xml"
    source.write_text(_xml(80))
    assert _cli("import-local", str(source))["stats"]["level"] == 80
    snapshot = get_pob_slot_snapshot_path()
    source.write_text(_xml(81))
    refreshed = pob_tools.poe2_pob_stats()
    assert refreshed["level"] == 81
    assert refreshed["local_sync"] == [
        {"slot": "main", "source_path": str(source.resolve()), "action": "reloaded"}
    ]
    assert "local_sync" not in _cli("stats")
    source.write_text(_xml(82))
    exported = _cli("export", "--format", "xml")
    assert exported["local_sync"][0]["action"] == "reloaded"
    assert ET.fromstring(exported["exported"]).find("Build").get("level") == "82"

    pob_tools.poe2_pob_what_if(level=83, apply=True)
    assert pob_tools.poe2_pob_stats()["level"] == 83
    edited = snapshot.read_bytes()
    source.write_text(_xml(84, "Arc", 50))
    disk = source.read_bytes()
    conflict = _cli("stats", code=1)
    assert conflict["error_code"] == "POE2_LOCAL_CONFLICT", conflict
    assert conflict["diff"]["stats"]["level"] == {"before": 83, "after": 84, "delta": 1}
    assert conflict["diff"]["skills"]["main"]["after"] == "Arc"
    assert conflict["diff"]["items"]["Ring 1"]["modifiers_changed"]
    assert pob_tools.poe2_pob_export(fmt="xml")["diff"] == conflict["diff"]
    assert pob_tools.poe2_pob_import_local(str(source))["error_type"] == "LocalSaveConflict"
    assert snapshot.read_bytes() == edited and source.read_bytes() == disk
    assert engine.get_stats().level == 83
    assert _cli("import-local", "--reload", "keep")["stats"]["level"] == 83
    assert pob_tools.poe2_pob_stats()["level"] == 83
    assert source.read_bytes() == disk
    source.write_text(_xml(85))
    assert pob_tools.poe2_pob_stats()["error_type"] == "LocalSaveConflict"
    assert pob_tools.poe2_pob_import_local(reload="source")["stats"]["level"] == 85
    source.write_text(_xml(86))
    assert _cli("stats")["level"] == 86
    pob_tools.poe2_pob_load(_xml(87))
    source.write_text(_xml(88))
    assert pob_tools.poe2_pob_stats()["level"] == 87


def test_checkpoint_restore_and_history(tmp_path: Path) -> None:
    slot = "history"
    source = tmp_path / "history.xml"
    source.write_text(_xml(80))
    before = pob_tools.poe2_pob_import_local(str(source), slot=slot)["stats"]
    snapshot = get_pob_slot_snapshot_path(slot)
    original = snapshot.read_bytes()
    saved = _cli("slots", "checkpoint", "save", "start", "--slot", slot)
    for stat in ("effective_dps", "total_ehp", "life", "fire_resist", "chaos_resist"):
        assert saved["stats"][stat] == before[stat]
    assert pob_tools.poe2_pob_undo(slot, checkpoint="save", name="start")["ok"] is False
    assert pob_tools.poe2_pob_undo("other", checkpoint="list")["checkpoints"] == []
    source.write_text(_xml(90, "Arc", 30))
    late = pob_tools.poe2_pob_undo(slot, checkpoint="save", name="late")
    changed = snapshot.read_bytes()
    diff = _cli("slots", "checkpoint", "diff", "start", "late", "--slot", slot)["diff"]
    assert diff["stats"]["life"]["delta"] == late["stats"]["life"] - before["life"]
    assert diff["skills"]["main"] == {"before": "Spark", "after": "Arc"}
    assert snapshot.read_bytes() == changed
    restored = pob_tools.poe2_pob_undo(slot, checkpoint="restore", name="start")
    assert snapshot.read_bytes() == original
    assert pob_tools.poe2_pob_stats(slot)["level"] == 80
    entries = _cli("slots", "checkpoint", "list", "--slot", slot)["checkpoints"]
    assert [e["name"] for e in entries] == ["start", "late", restored["pre_restore"]]
    assert entries[-1]["stats"] == late["stats"]
    assert pob_tools.poe2_pob_undo(slot)["stats"]["level"] == 90
    assert pob_tools.poe2_pob_redo(slot)["stats"]["level"] == 80
    _cli("slots", "checkpoint", "restore", restored["pre_restore"], "--slot", slot)
    assert snapshot.read_bytes() == changed
    _cli("slots", "--delete", slot)
    assert not snapshot.with_suffix(".source.json").exists()
    assert not snapshot.with_suffix(".checkpoints.json").exists()


def test_variants_recalculate_preserve_inactive_and_round_trip() -> None:
    root = ET.fromstring(_xml(90))
    root.find("Tree/Spec").set("title", "Mapping")
    geared = root.find("Items/ItemSet")
    geared.set("title", "Geared")
    bare = deepcopy(geared)
    bare.set("title", "Bare")
    bare.set("id", "7")
    bare.find("Slot[@name='Ring 1']").set("itemId", "0")
    root.find("Items").append(bare)
    level = pob_tools.poe2_pob_load(ET.tostring(root, encoding="unicode"))["life"]
    assert _cli("slots", "spec", "copy", "Boss")["active_id"] == 1
    assert pob_tools.poe2_pob_stats(spec="select", target="Boss")["active_id"] == 2
    assert _cli("slots", "itemset", "select", "7")["active_id"] == 7
    assert pob_tools.poe2_pob_stats()["life"] < level

    server = common.get_mcp_server("full")
    result = asyncio.run(
        server.call_tool(
            "poe2_pob_stats",
            {
                "itemset": "copy",
                "target": "Geared",
                "name": "Spare",
            },
        )
    )
    copied = json.loads(result[0].text)
    assert copied["copied_id"] == 8 and copied["active_id"] == 7
    assert _cli("slots", "itemset", "select", "Spare")["active_id"] == 8
    assert pob_tools.poe2_pob_stats()["life"] == level
    xml = pob_tools.poe2_pob_export(fmt="xml")["exported"]
    tree = ET.fromstring(xml)
    assert tree.find("Tree").get("activeSpec") == "2"
    assert [n.get("title") for n in tree.findall("Tree/Spec")] == ["Mapping", "Boss"]
    assert tree.find("Items").get("activeItemSet") == "8"
    assert [n.get("title") for n in tree.findall("Items/ItemSet")] == ["Geared", "Bare", "Spare"]
    assert pob_tools.poe2_pob_stats(itemset="select", target="unknown")["ok"] is False
    assert pob_tools.poe2_pob_stats(spec="copy", name="Boss")["ok"] is False
    assert pob_tools.poe2_pob_export(fmt="xml")["exported"] == xml
    pob_tools.poe2_pob_load(pob_tools.poe2_pob_export()["exported"], slot="new")
    assert pob_tools.poe2_pob_stats("new", spec="list")["active_id"] == 2
    assert len(pob_tools.poe2_pob_stats("new", itemset="list")["entries"]) == 3
    assert pob_tools.poe2_pob_undo()["stats"]["life"] < level
    assert pob_tools.poe2_pob_redo()["stats"]["life"] == level
