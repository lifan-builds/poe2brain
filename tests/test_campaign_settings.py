# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Campaign characters: report the act penalty and quest rewards set in PoB2.

GGG's character data has no campaign progress. A level 29 Act 2 character imported into PoB2
kept the Endgame penalty: PoB2 showed fire -6 % / cold -39 % / lightning -49 % while the game
showed 44 / 21 / 1, and quest Spirit and life were missing.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from poe2brain.pob import BuildService, Pob2Bridge
from poe2brain.pob.stats import _campaign_settings, _to_build_stats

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
    settings, warning = _campaign_settings({"input": {}, "questRewards": QUESTS}, 29)
    assert settings is not None
    assert settings.resistance_penalty == -60
    assert settings.resistance_penalty_label == "Endgame (-60%)"
    assert warning and warning.startswith("campaign_resistance_penalty:")
    assert settings.quest_rewards_set == ["Act 1 Clearfell: Beira (+10% to Cold Resistance)"]
    assert "Act 1 Freythorn: King In The Mists (+30 to Spirit)" in settings.quest_rewards_not_set
    assert any("one of: 30% increased" in q for q in settings.quest_rewards_not_set)
    assert not any("Qimah" in q for q in settings.quest_rewards_not_set)


def test_act_set_by_player_has_no_warning() -> None:
    config = {"input": {"resistancePenalty": -10}, "questRewards": QUESTS}
    settings, warning = _campaign_settings(config, 29)
    assert settings is not None and settings.resistance_penalty_label == "Act 2 (-10%)"
    assert warning is None


def test_endgame_level_is_left_to_the_audit() -> None:
    assert _campaign_settings({"input": {}, "questRewards": QUESTS}, 80) == (None, None)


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


def test_import_without_notes_module_adds_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    from poe2brain.mcp.pob_tools import _notes_for_build

    monkeypatch.setitem(sys.modules, "poe2brain.notes", None)
    assert _notes_for_build("TestWitch", None) == {}
