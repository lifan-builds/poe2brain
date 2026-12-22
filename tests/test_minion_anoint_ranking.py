# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Anoint ranking for builds whose damage comes from minions.

The text estimate that picks anoint candidates scores bonuses for the player's own skill. On minion
builds it filled the 45 measured candidates with spell or attack notables, so the ranking came back
empty or missed the best anoint.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest

from poe2brain.pob.optimizer import rank_passive_upgrades
from poe2brain.pob.service import BuildService

SPELL_NODES = [
    {
        "id": 1000 + i,
        "name": f"Spell Notable {i}",
        "type": "Notable",
        "allocated": False,
        "recipe": ["Ire", "Greed", "Fear"],
        "stats": [f"{50 + i}% increased Spell Damage"],
    }
    for i in range(60)
]
ALLY_STATS = ["Allies in your Presence have 6% increased Attack Speed"]
MINION_NODES = [
    {
        "id": node_id,
        "name": name,
        "type": "Notable",
        "allocated": False,
        "recipe": ["Envy", "Despair", "Isolation"],
        "stats": stats,
    }
    for node_id, name, stats in (
        (1, "Ally Speed", ALLY_STATS),
        (2, "Ally Speed In Jewel Radius", ALLY_STATS),
        (3, "Lead", ["Minions deal 30% increased Damage if you've Hit Recently"]),
    )
]


class _MinionBridge:
    """PoB2 stand-in: minions deal the damage, `deltas` holds each notable's measured gain."""

    request_timeout: float = 15.0

    def __init__(
        self, deltas: Mapping[int, float], config: Mapping[str, Any] | None = None
    ) -> None:
        self.deltas = deltas
        self.config = dict(config or {})
        self.measured: list[int] = []
        self.methods: list[str] = []

    def call(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        self.methods.append(method)
        stats = {
            "EffectiveDPS": 1000.0,
            "EffectiveDPSSource": "minion",
            "MinionSkillDPS": 1000.0,
            "PlayerSkillDPS": 0.0,
            "FullDPS": 0.0,
        }
        if method == "get_build_summary":
            return {
                "character": {"level": 88, "className": "Witch"},
                "stats": stats,
                "skills": {"mainSkillName": "Skeletal Warrior Minion", "socketGroups": []},
                "items": [
                    {"slot": "Weapon 1", "type": "Sceptre", "baseName": "Sceptre", "raw": ""}
                ],
                "tree": {"allocatedCount": 100},
                "config": {"input": self.config},
            }
        if method == "get_stats":
            return {"stats": stats, "character": {"level": 88, "className": "Witch"}}
        if method == "search_nodes":
            return {"nodes": [*SPELL_NODES, *MINION_NODES]}
        if method == "call_batch":
            ids = list((params or {})["calls"][0]["params"]["nodeIds"])
            self.measured = ids
            rows = [
                {
                    "nodeId": nid,
                    "ok": True,
                    "delta": self.deltas.get(nid, 0.0),
                    "pct": self.deltas.get(nid, 0.0) / 10.0,
                }
                for nid in ids
            ]
            return {"results": [{"ok": True, "result": {"results": rows}}]}
        raise AssertionError(f"Unexpected RPC: {method}")


def _rank(bridge: _MinionBridge) -> list[Any]:
    svc = BuildService(bridge=bridge, owns_bridge=False)  # type: ignore[arg-type]
    return rank_passive_upgrades(svc, slot="main", mode="anoint", top_n=5)


def test_minion_build_measures_every_candidate() -> None:
    bridge = _MinionBridge({1: 35.0, 2: 80.0})
    ranked = _rank(bridge)
    assert set(bridge.measured) == {n["id"] for n in [*SPELL_NODES, *MINION_NODES]}
    # Same text, different effect: each one keeps its own measured value.
    assert [(u.name, u.single_node_delta) for u in ranked] == [
        ("Ally Speed In Jewel Radius", 80.0),
        ("Ally Speed", 35.0),
    ]


def test_minion_build_without_a_gain_returns_an_empty_ranking() -> None:
    bridge = _MinionBridge({})
    assert _rank(bridge) == []
    assert "rank_passive_notables" not in bridge.methods


@pytest.mark.parametrize(("config", "noted"), [({}, True), ({"conditionHitRecently": True}, False)])
def test_hit_recently_bonus_is_marked_when_only_the_minions_hit(
    config: dict[str, Any], noted: bool
) -> None:
    ranked = _rank(_MinionBridge({1: 35.0, 3: 90.0}, config))
    by_name = {u.name: u for u in ranked}
    assert bool(by_name["Lead"].condition_notes) is noted
    assert by_name["Ally Speed"].condition_notes == []


@pytest.mark.parametrize("fixture_id", ["lich-05", "disciple-of-varashta-03"])
def test_real_minion_builds_rank_the_best_anoints(
    fixture_id: str,
    sample_build_codes: Mapping[str, str],
    shared_pob_service: BuildService,
) -> None:
    svc = shared_pob_service
    slot = "minion_anoint"
    stats = svc.load_build(sample_build_codes[fixture_id], slot=slot)
    assert stats.effective_dps_source == "minion"
    try:
        ranked = rank_passive_upgrades(svc, slot=slot, mode="anoint", top_n=10)
        assert len(ranked) == 10
        expected = {
            "lich-05": ["Bond of the Viper", "Gigantic Following"],
            "disciple-of-varashta-03": ["Endless Blizzard", "Overexposure", "Warlord Leader"],
        }[fixture_id]
        assert [u.name for u in ranked[: len(expected)]] == expected
        for node in ranked[:3]:
            diff = svc.diff_passive_nodes(add_node_ids=[node.node_id], slot=slot)
            assert node.single_node_delta == pytest.approx(
                float(diff["delta"]["EffectiveDPS"]), rel=1e-3
            )
        lead = next((u for u in ranked if u.name == "Emboldening Lead"), None)
        assert lead is not None and lead.condition_notes
    finally:
        svc.delete_slot(slot)
