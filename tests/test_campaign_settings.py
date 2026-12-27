# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Campaign characters: report the act penalty and quest rewards set in PoB2.

A level 29 Act 2 character kept PoB2's Endgame penalty after an import: PoB2 showed fire -6 %,
cold -39 % and lightning -49 % while the game showed 44 / 21 / 1, and quest Spirit was missing.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from poe2brain.cli._fast_pob import _summary_to_build_stats_dict
from poe2brain.mcp import common
from poe2brain.mcp.pob_tools import _notes_for_build, execute_pob_import_local
from poe2brain.pob import BuildService, Pob2Bridge
from poe2brain.pob.audit import audit_build
from poe2brain.pob.slim import campaign_settings
from poe2brain.pob.stats import _to_build_stats

QUESTS = [
    {
        "key": "questAct 1ClearfellBeira",
        "act": "Act 1",
        "area": "Clearfell",
        "source": "Beira",
        "kind": "fixed",
        "selected": True,
        "reward": "+10% to Cold Resistance",
        "options": [],
    },
    {
        "key": "questAct 1FreythornKing In The Mists",
        "act": "Act 1",
        "area": "Freythorn",
        "source": "King In The Mists",
        "kind": "fixed",
        "selected": False,
        "reward": "+30 to Spirit",
        "options": [],
    },
    {
        "key": "questAct 2Valley of the TitansMedallion",
        "act": "Act 2",
        "area": "Valley of the Titans",
        "source": "Medallion",
        "kind": "choice",
        "selected": False,
        "reward": None,
        "options": ["30% increased Charm Charges Gained", "+1 Charm Slot"],
    },
    {
        "key": "questInterlude 3Kriar VillageLythara",
        "act": "Interlude 3",
        "area": "Kriar Village",
        "source": "Lythara",
        "kind": "fixed",
        "selected": False,
        "reward": "+40 to Spirit",
        "options": [],
    },
    {
        "key": "questInterlude 3QimahSeven Pillars",
        "act": "Interlude 3",
        "area": "Qimah",
        "source": "Seven Pillars",
        "kind": "fixed",
        "selected": False,
        "reward": "+5% to all Elemental Resistances",
        "options": [],
    },
]


def test_campaign_character_on_endgame_penalty_warns() -> None:
    settings, warning = campaign_settings({"input": {}, "questRewards": QUESTS}, 29)
    assert settings is not None
    assert settings["resistance_penalty"] == -60
    assert settings["resistance_penalty_label"] == "Endgame (-60%)"
    assert warning and warning.startswith("campaign_resistance_penalty:")
    assert settings["quest_rewards_set"] == ["Act 1 Clearfell: Beira (+10% to Cold Resistance)"]
    assert "Act 1 Freythorn: King In The Mists (+30 to Spirit)" in settings["quest_rewards_not_set"]
    assert any("one of: 30% increased" in q for q in settings["quest_rewards_not_set"])
    assert not any("Qimah" in q for q in settings["quest_rewards_not_set"])
    assert (
        "Act 5 Blighted Crypt: Source of the Blight (+40 to Spirit)"
        in settings["quest_rewards_not_set"]
    )


def test_act_set_by_player_has_no_warning() -> None:
    config = {"input": {"resistancePenalty": -10}, "questRewards": QUESTS}
    settings, warning = campaign_settings(config, 29)
    assert settings is not None and settings["resistance_penalty_label"] == "Act 2 (-10%)"
    assert warning is None


def test_only_below_level_65() -> None:
    config = {"input": {}, "questRewards": QUESTS}
    assert campaign_settings(config, 64)[0] is not None
    assert campaign_settings(config, 65) == (None, None)
    assert campaign_settings(None, 29) == (None, None)


@pytest.mark.parametrize(
    "value,label",
    [
        (0, "Act 1 (0%)"),
        ("-10", "Act 2 (-10%)"),
        (-20.0, "Act 3 (-20%)"),
        (-30, "Act 4 (-30%)"),
        (-40, "Act 5 (-40%)"),
        (-50, "Act 6 (-50%)"),
        (-60, "Endgame (-60%)"),
        (-15, "-15%"),
        (None, "Endgame (-60%)"),
        ("abc", "Endgame (-60%)"),
        (float("nan"), "Endgame (-60%)"),
        (float("-inf"), "Endgame (-60%)"),
    ],
)
def test_penalty_labels(value: object, label: str) -> None:
    settings, warning = campaign_settings({"input": {"resistancePenalty": value}}, 29)
    assert settings is not None and settings["resistance_penalty_label"] == label
    assert (warning is not None) == (label == "Endgame (-60%)")


def test_build_stats_carry_the_campaign_block() -> None:
    stats = _to_build_stats(
        {},
        character={"level": 29},
        config={"input": {"resistancePenalty": -60}, "questRewards": QUESTS},
    )
    assert stats.campaign is not None and stats.campaign.resistance_penalty == -60
    assert any(w.startswith("campaign_resistance_penalty:") for w in stats.import_warnings)
    endgame = _to_build_stats({}, character={"level": 90}, config={"input": {}})
    assert endgame.campaign is None
    assert not any("campaign_resistance_penalty" in w for w in endgame.import_warnings)


@pytest.mark.parametrize("level", [29, 90])
def test_the_fast_cli_path_reports_the_same(level: int) -> None:
    config = {"input": {"resistancePenalty": -60}, "questRewards": QUESTS}
    summary = {"stats": {}, "character": {"level": level}, "config": config}
    fast = _summary_to_build_stats_dict(summary, "main")
    full = _to_build_stats({}, character={"level": level}, config=config).model_dump(mode="json")
    assert fast["campaign"] == full["campaign"]
    assert (fast["campaign"] is not None) == (level < 65)
    assert fast["import_warnings"] == full["import_warnings"]


@pytest.fixture(scope="module")
def svc() -> Iterator[BuildService]:
    service = BuildService(bridge=Pob2Bridge(use_daemon=False), owns_bridge=True)
    try:
        yield service
    finally:
        service.close()


def test_live_pob2_campaign_character(svc: BuildService) -> None:
    svc.create_character("Witch", level=29, slot="campaign", name="Campaign Test")
    stats = svc.get_stats(slot="campaign")
    assert stats.campaign is not None
    assert stats.campaign.resistance_penalty == -60
    assert stats.campaign.quest_rewards_set or stats.campaign.quest_rewards_not_set
    assert any(w.startswith("campaign_resistance_penalty:") for w in stats.import_warnings)


def test_the_audit_reports_it_too(svc: BuildService) -> None:
    svc.create_character("Witch", level=29, slot="audited", name="Campaign Audit")
    audit = audit_build(service=svc, slot="audited")
    campaign = audit.raw_stats.campaign
    assert campaign is not None and campaign.resistance_penalty == -60
    assert audit.sustainable_pinnacle_stats.campaign == campaign
    assert any(w.startswith("campaign_resistance_penalty:") for w in audit.warnings)
    chinese = audit_build(service=svc, slot="audited", lang="zh-CN")
    assert any("终局抗性惩罚" in w for w in chinese.warnings)


def test_a_local_import_names_the_notes_character(
    svc: BuildService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc.create_character("Witch", level=29, slot="local", name="Local")
    save = tmp_path / "TestWitch.xml"
    save.write_text(svc.export_build("local", fmt="xml"), encoding="utf-8")
    known = {"name": "TestWitch", "fields": {"stage": "Act 3"}}
    module = SimpleNamespace(character_for_build={"TestWitch": known}.get)
    monkeypatch.setitem(sys.modules, "poe2brain.notes", module)
    monkeypatch.setattr(common, "get_build_service", lambda: svc)
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    result = execute_pob_import_local(name_or_path=str(save), slot="local2")
    assert result["notes_character"] == known
    assert result["stats"]["campaign"]["resistance_penalty"] == -60


def test_player_notes_are_optional(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "poe2brain.notes", None)
    assert _notes_for_build("TestWitch") == {}
    known = {"name": "TestWitch", "fields": {"stage": "Act 3"}}
    module = SimpleNamespace(character_for_build={"TestWitch": known}.get)
    monkeypatch.setitem(sys.modules, "poe2brain.notes", module)
    assert _notes_for_build("TestWitch") == {"notes_character": known}
    assert _notes_for_build("Other") == {}


@pytest.mark.parametrize(
    "error",
    [OSError("disk gone"), ModuleNotFoundError("No module named 'yaml'", name="yaml")],
)
def test_failing_notes_do_not_fail_the_import(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def broken(_name: str) -> None:
        raise error

    module = SimpleNamespace(character_for_build=broken)
    monkeypatch.setitem(sys.modules, "poe2brain.notes", module)
    assert str(error) in _notes_for_build("TestWitch")["notes_error"]
