# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Anoint ranking for builds whose damage comes from minions.

The text estimate that picks anoint candidates scores bonuses for the player's own skill. On minion
builds it filled the 45 measured candidates with spell or attack notables, so the ranking came back
empty or missed the best anoint.
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from collections.abc import Collection, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app, pob_cmds
from poe2brain.config import get_pob2_paths
from poe2brain.mcp import pob_tools
from poe2brain.models.builds import BuildStats
from poe2brain.pob.bridge import Pob2Bridge, Pob2BridgeError
from poe2brain.pob.daemon import Pob2SocketDaemon
from poe2brain.pob.optimizer import (
    PassiveNodeUpgrade,
    _note_minion_hit_conditions,
    find_megalomaniac_upgrades,
    rank_passive_upgrades,
)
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
LEAD_STATS = ["Minions deal 30% increased Damage if you've Hit Recently"]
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
        (3, "Lead", LEAD_STATS),
    )
]


class _MinionBridge:
    """PoB2 stand-in: minions deal the damage, `deltas` holds each notable's measured gain.

    `fast_fails` are ids the batch ranking cannot measure, `diff_fails` ids the one-by-one check
    cannot measure either. `errors` maps an RPC method to the exception it raises.
    """

    request_timeout: float = 15.0

    def __init__(
        self,
        deltas: Mapping[int, float],
        *,
        config: Mapping[str, Any] | None = None,
        stats: Mapping[str, Any] | None = None,
        fast_fails: Collection[int] = (),
        diff_fails: Collection[int] = (),
        errors: Mapping[str, Exception] | None = None,
    ) -> None:
        self.deltas = deltas
        self.config = dict(config or {})
        self.stats = {
            "EffectiveDPS": 1000.0,
            "EffectiveDPSSource": "minion",
            "MinionSkillDPS": 1000.0,
            "PlayerSkillDPS": 0.0,
            "FullDPS": 0.0,
            **(stats or {}),
        }
        self.fast_fails = fast_fails
        self.diff_fails = diff_fails
        self.errors = dict(errors or {})
        self.fail_after_batches: int | None = None
        self.base_after_first_batch: float | None = None
        self.base_in_recheck: float | None = None
        self.batch_error: str | None = None
        self.build_lost_in_recheck = False
        self.items = [{"slot": "Weapon 1", "type": "Sceptre", "baseName": "Sceptre", "raw": ""}]
        self.batches: list[list[int]] = []
        self.rechecked: list[int] = []
        self.ranked_stat = "EffectiveDPS"
        self.methods: list[str] = []

    @property
    def measured(self) -> list[int]:
        return [nid for batch in self.batches for nid in batch]

    def call(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        timeout: float | None = None,
        retry_on_crash: bool = True,
    ) -> dict[str, Any]:
        calls = (params or {}).get("calls") or []
        name = calls[0]["method"] if calls else method
        self.methods.append(name)
        if name in self.errors and len(self.batches) >= (self.fail_after_batches or 0):
            raise self.errors[name]
        if name == "get_build_summary":
            if calls and self.build_lost_in_recheck:
                return {"results": [{"ok": False, "error": "Unknown slot"}]}
            summary = {
                "character": {"level": 88, "className": "Witch"},
                "stats": self.stats,
                "skills": {"mainSkillName": "Skeletal Warrior Minion", "socketGroups": []},
                "items": self.items,
                "tree": {"allocatedCount": 100},
                "config": {"input": self.config},
            }
            return {"results": [{"ok": True, "result": summary}]} if calls else summary
        if name == "search_nodes":
            return {"nodes": [*SPELL_NODES, *MINION_NODES]}
        if name == "rank_passive_notables":
            return {
                "notables": [
                    {"nodeId": 3, "name": "Lead", "stats": LEAD_STATS, "singleNodeDelta": 90.0}
                ]
            }
        if name == "rank_anoint_candidates":
            return self._rank_candidates(calls[0]["params"])
        if name == "diff_passive_nodes":
            return self._diff_one_by_one([c["params"]["addNodeIds"][0] for c in calls])
        raise AssertionError(f"Unexpected RPC: {name}")

    def _rank_candidates(self, params: Mapping[str, Any]) -> dict[str, Any]:
        self.ranked_stat = params["stat"]
        base = self.stats[self.ranked_stat]
        if self.batches and self.base_after_first_batch is not None:
            base = self.base_after_first_batch
        self.batches.append(list(params["nodeIds"]))
        if self.batch_error:
            return {"results": [{"ok": False, "error": self.batch_error}]}
        rows = [
            {"nodeId": nid, "ok": False}
            if nid in self.fast_fails
            else {"nodeId": nid, "ok": True, "delta": self.deltas.get(nid, 0.0)}
            for nid in params["nodeIds"]
        ]
        return {"results": [{"ok": True, "result": {"baseValue": base, "results": rows}}]}

    def _diff_one_by_one(self, ids: list[int]) -> dict[str, Any]:
        self.rechecked += ids
        base = (
            self.stats[self.ranked_stat] if self.base_in_recheck is None else self.base_in_recheck
        )
        return {
            "results": [
                {"ok": False, "error": "calc failed"}
                if nid in self.diff_fails
                else {
                    "ok": True,
                    "result": {
                        "before": {self.ranked_stat: base},
                        "delta": {self.ranked_stat: self.deltas.get(nid, 0.0)},
                    },
                }
                for nid in ids
            ]
        }


def _rank(bridge: _MinionBridge, **kwargs: Any) -> list[Any]:
    svc = BuildService(bridge=bridge, owns_bridge=False)  # type: ignore[arg-type]
    return rank_passive_upgrades(svc, slot="main", **{"mode": "anoint", "top_n": 5, **kwargs})


ALL_IDS = {n["id"] for n in [*SPELL_NODES, *MINION_NODES]}


@pytest.mark.parametrize("top_n", [5, 40])
def test_minion_build_measures_every_candidate(top_n: int) -> None:
    bridge = _MinionBridge({1: 35.0, 2: 80.0})
    ranked = _rank(bridge, top_n=top_n)
    assert sorted(bridge.measured) == sorted(ALL_IDS)
    # Same text, different effect: each one keeps its own measured value.
    assert [(u.name, u.single_node_delta) for u in ranked] == [
        ("Ally Speed In Jewel Radius", 80.0),
        ("Ally Speed", 35.0),
    ]


def test_every_call_stays_small_enough_for_the_time_limits() -> None:
    bridge = _MinionBridge({}, fast_fails=ALL_IDS, diff_fails=())
    _rank(bridge)
    assert max(len(batch) for batch in bridge.batches) <= 50
    assert bridge.methods.count("diff_passive_nodes") == 2


@pytest.mark.parametrize(
    ("minion_share", "every"),
    [(4900.0, True), (2600.0, True), (2400.0, False), (0.0, False)],
)
def test_full_dps_measures_every_candidate_when_minions_deal_most_of_it(
    minion_share: float, every: bool
) -> None:
    # The selected skill does not matter: here it is the player's own.
    stats = {
        "FullDPS": 5000.0,
        "MinionFullDPS": minion_share,
        "PlayerSkillDPS": 164.0,
        "MinionSkillDPS": 0.0,
    }
    bridge = _MinionBridge({1000: 35.0, 1059: 35.0}, stats=stats)
    _rank(bridge)
    assert (set(bridge.measured) == ALL_IDS) is every
    assert bridge.ranked_stat == "FullDPS"


@pytest.mark.parametrize("stat", ["CombinedDPS", "TotalDPS"])
@pytest.mark.parametrize("full_dps", [0.0, 5000.0])
def test_player_only_dps_stats_rank_the_minion_damage(stat: str, full_dps: float) -> None:
    """Minions leave the player's CombinedDPS and TotalDPS at 0."""
    stats = {stat: 0.0, "FullDPS": full_dps, "MinionFullDPS": full_dps}
    bridge = _MinionBridge({1: 35.0}, stats=stats)
    assert [u.name for u in _rank(bridge, stat=stat)] == ["Ally Speed"]
    assert bridge.ranked_stat == ("FullDPS" if full_dps else "EffectiveDPS")


@pytest.mark.parametrize(
    ("stats", "stat"),
    [
        ({"PlayerSkillDPS": 5000.0, "EffectiveDPSSource": "player"}, "FullDPS"),
        ({"TotalEHP": 20000.0}, "TotalEHP"),
    ],
)
def test_player_damage_and_defence_keep_the_text_estimate(stats: dict[str, Any], stat: str) -> None:
    bridge = _MinionBridge({}, stats=stats)
    assert [u.name for u in _rank(bridge, stat=stat)] == ["Lead"]
    assert "rank_passive_notables" in bridge.methods
    assert len(bridge.measured) <= 45


def test_minion_build_without_a_gain_returns_an_empty_ranking() -> None:
    bridge = _MinionBridge({})
    assert _rank(bridge) == []
    assert "rank_passive_notables" not in bridge.methods


def test_candidates_the_batch_cannot_measure_are_checked_one_by_one() -> None:
    bridge = _MinionBridge({1: 35.0, 2: 80.0}, fast_fails={2, 1005})
    ranked = _rank(bridge)
    assert set(bridge.rechecked) == {2, 1005}
    assert [(u.name, u.single_node_delta) for u in ranked] == [
        ("Ally Speed In Jewel Radius", 80.0),
        ("Ally Speed", 35.0),
    ]
    assert [u.single_node_pct for u in ranked] == pytest.approx([8.0, 3.5])


def test_unmeasured_anoints_are_an_error_instead_of_an_empty_ranking() -> None:
    bridge = _MinionBridge({}, fast_fails=ALL_IDS, diff_fails=ALL_IDS)
    with pytest.raises(Pob2BridgeError, match=f"could not measure {len(ALL_IDS)} of"):
        _rank(bridge)


@pytest.mark.parametrize("timed_out", [True, False])
@pytest.mark.parametrize("batches_before", [0, 1])
def test_lost_pob2_is_an_error_and_nothing_is_measured_afterwards(
    timed_out: bool, batches_before: int
) -> None:
    """PoB2 restarts with an empty build; the daemon relays a timeout with `timed_out=False`."""
    error = Pob2BridgeError("PoB2 stopped", timed_out=timed_out)
    bridge = _MinionBridge(dict.fromkeys(ALL_IDS, 5.0), errors={"rank_anoint_candidates": error})
    bridge.fail_after_batches = batches_before
    with pytest.raises(Pob2BridgeError, match=f"after {batches_before * 50} of") as exc_info:
        _rank(bridge)
    assert exc_info.value.timed_out is timed_out
    assert bridge.methods[-1] == "rank_anoint_candidates"


def test_another_build_in_the_slot_is_an_error() -> None:
    bridge = _MinionBridge(dict.fromkeys(ALL_IDS, 5.0))
    bridge.base_after_first_batch = 0.37
    with pytest.raises(Pob2BridgeError, match="changed while its anoints were measured"):
        _rank(bridge)


def test_another_build_during_the_recheck_is_an_error() -> None:
    bridge = _MinionBridge({1: 35.0, 2: 80.0}, fast_fails={2})
    bridge.base_in_recheck = 0.37
    with pytest.raises(Pob2BridgeError, match="changed while its anoints were measured"):
        _rank(bridge)


def test_build_lost_during_the_recheck_is_an_error() -> None:
    """A daemon restarts PoB2 on its own; every call then fails with an unknown slot."""
    bridge = _MinionBridge({1: 35.0}, fast_fails={2}, diff_fails={2})
    bridge.build_lost_in_recheck = True
    with pytest.raises(Pob2BridgeError, match="changed while its anoints were measured"):
        _rank(bridge)


def test_measurement_errors_are_reported_as_bridge_errors() -> None:
    """The JSON error code is chosen by the exact class name."""
    with pytest.raises(Pob2BridgeError) as caught:
        _rank(_MinionBridge({}, fast_fails=ALL_IDS, diff_fails=ALL_IDS))
    assert type(caught.value) is Pob2BridgeError


def test_keystone_flag_does_not_skip_the_measurement() -> None:
    bridge = _MinionBridge({1: 35.0})
    assert [u.name for u in _rank(bridge, include_keystones=True)] == ["Ally Speed"]
    assert sorted(bridge.measured) == sorted(ALL_IDS)


def test_the_notable_already_on_the_amulet_is_left_out() -> None:
    bridge = _MinionBridge({1: 35.0, 2: 80.0})
    amulet = {"slot": "Amulet", "type": "Amulet", "raw": "Allocates Ally Speed In Jewel Radius"}
    bridge.items.append(amulet)
    assert [u.name for u in _rank(bridge)] == ["Ally Speed"]
    assert 2 not in bridge.measured


def test_failed_batch_names_the_reason() -> None:
    bridge = _MinionBridge({1: 35.0})
    bridge.batch_error = "Unknown slot"
    with pytest.raises(Pob2BridgeError, match="could not rank anoints: Unknown slot"):
        _rank(bridge)


def test_long_player_rankings_skip_the_text_estimate() -> None:
    """Above 30 results the estimate's 45 candidates are too few, so PoB2 ranks them all."""
    bridge = _MinionBridge({1000: 35.0}, stats={"PlayerSkillDPS": 5000.0})
    assert [u.name for u in _rank(bridge, top_n=40)] == ["Lead"]
    assert bridge.measured == []


def test_partly_measured_ranking_keeps_the_results_and_warns(
    caplog: pytest.LogCaptureFixture,
) -> None:
    bridge = _MinionBridge({1: 35.0}, fast_fails={2}, diff_fails={2})
    assert [u.name for u in _rank(bridge)] == ["Ally Speed"]
    assert f"could not measure 1 of {len(ALL_IDS)}" in caplog.text


@pytest.mark.parametrize(
    ("line", "noted"),
    [
        ("Minions deal 30% increased Damage if you've Hit Recently", True),
        ("20% increased Evasion Rating if you have Hit an Enemy Recently", True),
        ("20% increased Damage if you've Hit a Cursed Enemy Recently", True),
        ("20% increased Armour if you have been Hit Recently", False),
        ("20% increased Damage if you've dealt a Critical Hit Recently", False),
        ("20% increased Armour if you haven't been Hit Recently", False),
    ],
)
def test_note_follows_the_wording_pob2_reads_as_your_own_hit(line: str, noted: bool) -> None:
    node = PassiveNodeUpgrade(node_id=1, name="Node", stats=[line])
    _note_minion_hit_conditions([node], {"stats": {"MinionSkillDPS": 1000.0}})
    assert bool(node.condition_notes) is noted


@pytest.mark.parametrize("mode", ["anoint", "perPoint"])
@pytest.mark.parametrize(
    ("config", "stats", "noted"),
    [
        ({}, {}, True),
        ({"conditionHitRecently": False}, {}, True),
        ({"conditionHitRecently": True}, {}, False),
        ({"conditionHitSpellRecently": True}, {}, False),
        ({"conditionHitMeleeRecently": True}, {}, False),
        ({"conditionHitProjectileRecently": True}, {}, False),
        # The player's own skill hits as well, e.g. Unearth.
        ({}, {"PlayerSkillDPS": 100.0}, False),
        # Minions lead Full DPS while a skill without damage is selected.
        ({}, {"FullDPS": 5000.0, "MinionFullDPS": 5000.0, "MinionSkillDPS": 0.0}, True),
        ({}, {"FullDPS": 5000.0, "MinionFullDPS": 0.0, "MinionSkillDPS": 0.0}, False),
    ],
)
def test_hit_recently_bonus_is_marked_when_only_the_minions_hit(
    mode: str, config: dict[str, Any], stats: dict[str, Any], noted: bool
) -> None:
    ranked = _rank(_MinionBridge({1: 35.0, 3: 90.0}, config=config, stats=stats), mode=mode)
    by_name = {u.name: u for u in ranked}
    assert bool(by_name["Lead"].condition_notes) is noted
    if "Ally Speed" in by_name:
        assert by_name["Ally Speed"].condition_notes == []


def test_ranking_survives_when_the_note_cannot_be_checked(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    bridge = _MinionBridge({}, errors={"get_build_summary": Pob2BridgeError("no summary")})
    svc = BuildService(bridge=bridge, owns_bridge=False)  # type: ignore[arg-type]
    monkeypatch.setattr(svc, "get_stats", lambda slot: BuildStats(level=88))
    ranked = rank_passive_upgrades(svc, slot="main", mode="perPoint", top_n=5)
    assert [(u.name, u.condition_notes) for u in ranked] == [("Lead", [])]
    assert "Hit Recently" in caplog.text


def _nodes_service() -> BuildService:
    return BuildService(bridge=_MinionBridge({3: 90.0}), owns_bridge=False)  # type: ignore[arg-type]


def test_cli_names_minion_dps_and_prints_the_note(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pob_cmds, "get_build_service", _nodes_service)
    monkeypatch.setattr(pob_cmds, "ensure_pob_slot_loaded", lambda *a, **k: None)
    args = ["pob", "nodes", "--mode", "anoint"]
    shown = CliRunner().invoke(app, args)
    assert shown.exit_code == 0, shown.output
    text = " ".join(shown.output.split())
    assert "(anoint | Minion DPS)" in text
    assert "Lead: PoB2 counts 'Hit Recently'" in text
    data = json.loads(CliRunner().invoke(app, [*args, "--json"]).stdout)
    assert data["dps_source"] == "minion"
    assert data["upgrades"][0]["condition_notes"]


def test_a_finished_ranking_survives_an_unknown_dps_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_service(*_args: Any, **_kwargs: Any) -> BuildService:
        svc = _nodes_service()

        def gone(**_kwargs: Any) -> BuildStats:
            raise Pob2BridgeError("gone")

        rank = svc.rank_passive_upgrades

        def rank_then_lose_pob2(**kwargs: Any) -> list[PassiveNodeUpgrade]:
            ranked = rank(**kwargs)
            monkeypatch.setattr(svc, "get_stats", gone)
            return ranked

        monkeypatch.setattr(svc, "rank_passive_upgrades", rank_then_lose_pob2)
        return svc

    monkeypatch.setattr(pob_cmds, "get_build_service", failing_service)
    monkeypatch.setattr(pob_cmds, "ensure_pob_slot_loaded", lambda *a, **k: None)
    shown = CliRunner().invoke(app, ["pob", "nodes", "--mode", "anoint", "--json"])
    daemon = SimpleNamespace(
        _get_cli_service=failing_service, _ensure_slot_loaded=lambda *a, **k: True
    )
    from_daemon = Pob2SocketDaemon._exec_cli_pob_command(
        daemon,  # type: ignore[arg-type]
        "nodes",
        {"mode": "anoint"},
        Path(),
    )
    for data in (json.loads(shown.stdout), from_daemon):
        assert data["dps_source"] is None
        assert data["upgrades"]


def test_mcp_and_daemon_report_the_dps_source(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pob_tools.common, "get_build_service", _nodes_service)
    monkeypatch.setattr(pob_tools.common, "ensure_pob_slot_loaded", lambda *a, **k: None)
    from_mcp = pob_tools.poe2_pob_suggest_nodes(mode="anoint")

    daemon = SimpleNamespace(
        _get_cli_service=_nodes_service, _ensure_slot_loaded=lambda *a, **k: True
    )
    from_daemon = Pob2SocketDaemon._exec_cli_pob_command(
        daemon,  # type: ignore[arg-type]
        "nodes",
        {"mode": "anoint"},
        Path(),
    )
    for data in (from_mcp, from_daemon):
        assert data["dps_source"] == "minion"
        assert data["upgrades"][0]["condition_notes"]


def test_megalomaniac_notables_keep_the_note() -> None:
    report = find_megalomaniac_upgrades(_nodes_service(), top_notables=40)
    assert [row["name"] for row in report.top_notables] == ["Lead"]
    assert report.top_notables[0]["condition_notes"]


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


@pytest.mark.parametrize("dies_in", ["get_build_summary", "search_nodes"])
@pytest.mark.parametrize("client", ["direct", "in_daemon", "socket"])
def test_real_crash_before_the_first_batch_does_not_rank_the_empty_build(
    client: str,
    dies_in: str,
    sample_build_codes: Mapping[str, str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A restarted PoB2 always has an empty `main`, the default slot."""
    if not get_pob2_paths().is_ready:
        pytest.skip("Prepared local PoB2 runtime not present")
    daemon = None
    if client != "direct":
        daemon = Pob2SocketDaemon(socket_path=tmp_path / "pob.sock", lazy=True)
        bridge, svc = daemon._bridge, daemon._get_cli_service()
        if client == "socket":
            # The daemon restarts PoB2 and answers as if nothing had happened.
            path = daemon.start()
            svc = BuildService(bridge=Pob2Bridge(socket_path=path), owns_bridge=True)
    else:
        bridge = Pob2Bridge(use_daemon=False, auto_bootstrap=False)
        svc = BuildService(bridge=bridge, owns_bridge=True)
    try:
        svc.load_build(sample_build_codes["lich-05"], slot="main")
        first_process = bridge._proc
        assert first_process is not None
        real_send = bridge._send_and_recv_locked

        def send(method: str, params: Mapping[str, Any] | None, **kwargs: Any) -> Any:
            if method == dies_in:
                first_process.kill()
                first_process.wait(timeout=10)
            return real_send(method, params, **kwargs)

        monkeypatch.setattr(bridge, "_send_and_recv_locked", send)
        with pytest.raises(Pob2BridgeError):
            rank_passive_upgrades(svc, slot="main", mode="anoint", top_n=3)
    finally:
        if client != "in_daemon":
            svc.close()
        if daemon is not None:
            daemon.close()


def _load_with_full_dps(
    svc: BuildService, code: str, slot: str, *, included: Collection[str], selected: str
) -> BuildStats:
    svc.load_build(code, slot=slot)
    groups = svc.inspect_build(slot=slot)["skills"]["socketGroups"]
    index = {g["mainActiveSkillName"]: g["index"] for g in groups}
    root = ET.fromstring(svc.export_build(slot, fmt="xml"))
    skills = root.findall("./Skills/SkillSet/Skill")
    for name in included:
        skills[index[name] - 1].set("includeInFullDPS", "true")
    xml = ET.tostring(root, encoding="unicode")
    return svc.load_build(xml, slot=slot, skill_group=index[selected])


@pytest.mark.parametrize("dies_in", ["rank_anoint_candidates", "diff_passive_nodes"])
@pytest.mark.parametrize("in_daemon", [False, True])
def test_real_pob2_crash_is_an_error(
    in_daemon: bool,
    dies_in: str,
    sample_build_codes: Mapping[str, str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The bridge normally restarts PoB2 and repeats the call, but the build is gone then."""
    paths = get_pob2_paths()
    if not paths.is_ready:
        pytest.skip("Prepared local PoB2 runtime not present")
    daemon = None
    if in_daemon:
        # High-level CLI commands run inside the daemon, through its own bridge proxy.
        daemon = Pob2SocketDaemon(socket_path=tmp_path / "pob.sock", lazy=True)
        bridge, svc = daemon._bridge, daemon._get_cli_service()
    else:
        bridge = Pob2Bridge(use_daemon=False, auto_bootstrap=False)
        svc = BuildService(bridge=bridge, owns_bridge=True)
    try:
        svc.load_build(sample_build_codes["lich-05"], slot="crash")
        first_process = bridge._proc
        assert first_process is not None
        real_send = bridge._send_and_recv_locked

        def send(method: str, params: Mapping[str, Any] | None, **kwargs: Any) -> Any:
            # PoB2 is up and this request is on its way when the process dies.
            name = (((params or {}).get("calls")) or [{}])[0].get("method")
            if name == dies_in:
                first_process.kill()
                first_process.wait(timeout=10)
            result = real_send(method, params, **kwargs)
            if name == "rank_anoint_candidates":
                result["results"][0]["result"]["results"][0]["ok"] = False
            return result

        monkeypatch.setattr(bridge, "_send_and_recv_locked", send)
        with pytest.raises(Pob2BridgeError, match="PoB2 stopped after"):
            rank_passive_upgrades(svc, slot="crash", mode="anoint", top_n=3)
        assert bridge._proc is None, "the call must not be repeated on a new PoB2"
    finally:
        if daemon is not None:
            daemon.close()
        else:
            svc.close()


def test_real_full_dps_of_minions_with_a_player_skill_selected(
    sample_build_codes: Mapping[str, str], shared_pob_service: BuildService
) -> None:
    """Full DPS counts the Djinn's damage; the player's Ice Nova is the selected skill."""
    svc = shared_pob_service
    slot = "minion_full_dps"
    try:
        stats = _load_with_full_dps(
            svc,
            sample_build_codes["disciple-of-varashta-03"],
            slot,
            included=["Navira, the Last Mirage"],
            selected="Ice Nova",
        )
        assert stats.effective_dps_source == "full_dps"
        assert stats.main_skill == "Ice Nova"
        ranked = rank_passive_upgrades(svc, slot=slot, mode="anoint", top_n=3)
        assert [u.name for u in ranked] == ["Endless Blizzard", "Overexposure", "Warlord Leader"]
        for node in ranked:
            diff = svc.diff_passive_nodes(add_node_ids=[node.node_id], slot=slot)
            assert node.single_node_delta == pytest.approx(
                float(diff["delta"]["FullDPS"]), rel=1e-3
            )
    finally:
        svc.delete_slot(slot)


@pytest.mark.parametrize(
    ("fixture_id", "included", "minion_part"),
    [
        ("disciple-of-varashta-03", ["Navira, the Last Mirage", "Ice Nova"], 0.998),
        # The hound deals no damage, so this stays a player build.
        ("infernalist-03", ["Comet", "Summon Infernal Hound"], 0.0),
    ],
)
def test_real_minion_share_of_full_dps(
    fixture_id: str,
    included: list[str],
    minion_part: float,
    sample_build_codes: Mapping[str, str],
    shared_pob_service: BuildService,
) -> None:
    svc = shared_pob_service
    slot = "minion_share"
    try:
        _load_with_full_dps(
            svc, sample_build_codes[fixture_id], slot, included=included, selected=included[0]
        )
        stats = svc.bridge.call("get_build_summary", {"slot": slot})["stats"]
        assert stats["FullDPS"] > 0
        assert stats["MinionFullDPS"] / stats["FullDPS"] == pytest.approx(minion_part, abs=0.005)
    finally:
        svc.delete_slot(slot)


def test_real_minion_poison_counts_as_minion_damage(
    sample_build_codes: Mapping[str, str], shared_pob_service: BuildService
) -> None:
    """PoB2 lists poison apart from the minion's hits; here it is more than half of the damage."""
    svc = shared_pob_service
    slot = "minion_poison"
    sniper = "Skeletal Sniper Minion"
    mods = (
        "Minions have 100% chance to Poison on Hit\nMinions have 40% increased Magnitude of Poison"
    )
    try:
        _load_with_full_dps(
            svc,
            sample_build_codes["disciple-of-varashta-03"],
            slot,
            included=[sniper],
            selected=sniper,
        )
        hits = svc.bridge.call("get_build_summary", {"slot": slot})["stats"]["FullDPS"]
        svc.bridge.call("set_config", {"slot": slot, "values": {"customMods": mods}})
        stats = svc.bridge.call("get_build_summary", {"slot": slot})["stats"]
        assert stats["FullDPS"] > 2 * hits
        assert stats["MinionFullDPS"] == pytest.approx(stats["FullDPS"], rel=1e-3)
        names = [u.name for u in rank_passive_upgrades(svc, slot=slot, mode="anoint", top_n=10)]
        assert len(names) == 10
        assert {"Emboldening Lead", "Relentless Fallen"} <= set(names)
    finally:
        svc.delete_slot(slot)
