# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoE2 1.0 parity checks with native PoB2, CLI subprocesses and FastMCP."""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import pytest

from poe2brain import mcp_server
from poe2brain.config import get_pob2_dir
from poe2brain.mcp.common import get_mcp_server
from poe2brain.models.builds import BuildStats, UnparsedModifier, WeaponSwapAudit
from poe2brain.pob import BuildService
from poe2brain.pob.audit import _defense_layers
from poe2brain.pob.bridge import POB_SOCKET_ENV_VAR
from poe2brain.pob.client_log import parse_client_log
from poe2brain.pob.guide_importers import (
    GuideBuildSpec,
    GuideGemSpec,
    GuideItemSpec,
    GuideSkillGroup,
    synthesize_pob2_xml,
)
from poe2brain.pob.learning_html import render_learning_html

SLOT = "parity_10"
LOG = """2026/12/10 23:59:51 123 1a [INFO Client 1] Connecting to instance
2026/12/10 23:59:52 124 1a [INFO Client 1] : You have entered The Dreadnought.
2026/12/10 23:59:53 125 1a [INFO Client 1] @From Whisper: You have died.
2026/12/10 23:59:54 126 1a [INFO Client 1] #Player: You have entered Chat.
2026/12/10 23:59:55 127 1a [INFO Client 1] : OtherPlayer has been slain.
2026/12/10 23:59:55 127 1a [CHAT] You have died.
2026/12/10 23:59:56 128 1a [INFO Client 1] : You have been slain.
2026/12/11 00:00:00 [INFO Client 1] : You have entered The Trial of Chaos.
2026/12/11 00:00:03 [INFO Client 1] : You have died.
2026/12/11 00:00:04 [INFO Client 1] Disconnecting
"""
RECAP = "Damage source: Vaal Brute\nPrevious hit: 90 Fire\nLethal hit: 4,320 Physical"
# PoE2 1.0 names the player in its own death line, exactly like a party member's death.
POE2_LOG = """\
2026/12/11 19:10:03 95240200 775ae813 [INFO Client 28680] [SCENE] Set Source [The Grelwood]
2026/12/11 19:14:31 95240953 3ef23181 [INFO Client 28680] : ExampleWitch has been slain.
2026/12/11 19:14:35 95240960 3ef23181 [INFO Client 28680] : PartyFriend has been slain.
"""


def _build(support: str = "Rapid Casting I", level: int = 90) -> str:
    spec = GuideBuildSpec(
        title="Spark test",
        class_name="Sorceress",
        ascendancy_name="Stormweaver",
        level=level,
        skill_groups=[
            GuideSkillGroup(
                is_main=True,
                gems=[
                    GuideGemSpec("Spark"),
                    GuideGemSpec(support, is_support=True),
                    GuideGemSpec("Efficiency I", is_support=True, enabled=False),
                ],
            ),
            GuideSkillGroup(gems=[GuideGemSpec("Flame Wall")]),
            GuideSkillGroup(
                gems=[GuideGemSpec("Arc"), GuideGemSpec("Zarokh's Revolt", is_support=True)]
            ),
            GuideSkillGroup(gems=[GuideGemSpec("Frostbolt")], enabled=False),
        ],
        items=[
            GuideItemSpec(
                slot="Ring 1",
                raw_text=(
                    "Rarity: RARE\nTest Band\nGold Ring\nItem Level: 82\nImplicits: 0\n"
                    "+80 to maximum Life\n+25% to Fire Resistance"
                ),
            ),
            GuideItemSpec(
                slot="Belt",
                raw_text="Rarity: RARE\nTest Belt\nHeavy Belt\nImplicits: 1\n+2 Charm Slots",
            ),
            GuideItemSpec(slot="Charm 1", raw_text="Rarity: NORMAL\nAntidote Charm\nImplicits: 0"),
        ],
    )
    root = ET.fromstring(synthesize_pob2_xml(spec))
    for index, group in enumerate(root.findall(".//Skill"), 1):
        for number in (1, 2, 3):
            group.set(f"set{number}", str(index == number).lower())
    root.find(".//Slot[@name='Charm 1']").set("active", "true")
    return ET.tostring(root, encoding="unicode")


@pytest.fixture
def pob(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pob_daemon_socket: Path) -> BuildService:
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(get_pob2_dir()))
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    monkeypatch.setenv("POE2BRAIN_NO_AUTO_UPDATE", "1")
    monkeypatch.setenv(POB_SOCKET_ENV_VAR, str(pob_daemon_socket))
    service = mcp_server.get_build_service()
    assert service.bridge.ping()["hasNative10Data"]
    service.load_build(_build(), slot=SLOT)
    mcp_server.save_pob_slot_snapshot(service, SLOT)
    return service


def _cli(command: str, *args: str) -> dict[str, Any]:
    proc = subprocess.run(
        ["poe2", "pob", command, "--slot", SLOT, *args, "--json"],
        encoding="utf-8",
        capture_output=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout)


def _mcp(name: str, **kwargs: Any) -> dict[str, Any]:
    wire = asyncio.run(
        get_mcp_server("full").call_tool("poe2_pob_" + name, {"slot": SLOT, **kwargs})
    )
    data = json.loads(wire[0].text)
    assert "error" not in data, data.get("error")
    return data


def test_defense_gaps_wards_and_recovery() -> None:
    raw = {
        "Ward": 140,
        "sharedElementalAegis": 370,
        "sharedAegis": 500,
        "DeflectChance": 0,
        "FireResist": 75,
        "FireResistOverCap": 24,
        "PhysicalMaximumHitTaken": 1548,
        "ChaosInoculation": True,
        "LifeRegenRecovery": -12,
        "CharmLimit": 1,
    }
    layers = _defense_layers(raw, ["Vaal Pact", "Zealot's Oath", "Oasis"], [], False, set())
    assert layers.avoidance.deflect_chance == 0
    assert layers.avoidance.deflect_effect is None
    assert layers.avoidance.effective_block_chance is None
    assert "probabilistic partial hit mitigation" in layers.avoidance.deflection_note
    assert layers.mitigation.runic_ward == 140
    assert layers.mitigation.sorcery_ward == 370
    assert layers.mitigation.fire_resist_overcap == 24
    assert layers.mitigation.chaos_resist is None
    assert layers.mitigation.max_hits == {
        "physical": 1548,
        "fire": None,
        "cold": None,
        "lightning": None,
        "chaos": None,
    }
    assert layers.recovery.life_regen == -12 and layers.recovery.es_regen is None
    assert layers.recovery.active_charms == []
    assert set(layers.recovery.recovery_disabling_keystones) == {
        "Vaal Pact",
        "Zealot's Oath",
        "Chaos Inoculation",
        "Oasis",
    }
    passive = _defense_layers(raw, [], ["Antidote Charm"], True, {"Fire"})
    assert (
        passive.recovery.active_charms == [] and passive.recovery.charms_disabled_by == "Pragmatism"
    )
    assert passive.mitigation.fire_resist is None
    assert _defense_layers({}, [], [], False, set()).recovery.active_charms is None
    # The weapon-swap audit attaches typed stats with model_copy after calculating all sets.
    swap = WeaponSwapAudit().model_copy(
        update={"stats_by_set": {1: BuildStats(level=70), 2: {"custom": 1}}}
    )
    dumped = swap.model_dump(mode="json", warnings="error")["stats_by_set"]
    assert dumped["1"]["level"] == 70 and dumped["2"] == {"custom": 1}


def test_live_sustainable_layers_cli_and_mcp(pob: BuildService) -> None:
    raw = pob.bridge.call("audit_build", {"slot": SLOT})["sustainableStats"]
    layers = _mcp("audit", full=True)["defense_layers"]
    assert _cli("audit", "--full")["defense_layers"] == layers
    assert set(layers) == {"avoidance", "mitigation", "recovery"}
    assert layers["avoidance"]["deflect_effect"] == raw["DeflectEffect"]
    assert layers["mitigation"]["fire_resist"] == raw["FireResist"]
    for element, hit in layers["mitigation"]["max_hits"].items():
        assert hit == raw[element.title() + "MaximumHitTaken"]
    assert layers["recovery"]["es_recharge_delay"] == raw["EnergyShieldRechargeDelay"]
    assert layers["recovery"]["active_charms"] == ["Antidote Charm"]


def test_offline_guide_cli_and_mcp(pob: BuildService, tmp_path: Path) -> None:
    out = tmp_path / "guide.html"
    before = pob.export_build(slot=SLOT, fmt="xml")
    cli = _cli("export", "--format", "learning_html", "--out", str(out))
    html = _mcp("export", fmt="learning_html")["exported"]
    assert html == out.read_text(encoding="utf-8") == cli["exported"]
    assert html.startswith("<!doctype html>") and html.count("<script>") == 1
    assert "<script src" not in html and "<link " not in html
    for value in (
        "Stormweaver",
        "Sorceress",
        "Level 90",
        "Spark",
        "Raw",
        "Sustainable Pinnacle",
        "DPS",
        "EHP",
        "Inferred sequence",
        "Rapid Casting I",
        "Flame Wall",
        "Max Hits",
        "Avoidance",
        "Mitigation",
        "Recovery",
        "Passive synergies",
        "Anti-synergies",
        "Resource constraints",
        "Unmodeled 1.0",
        "Unresolved modifiers",
        "Item Fit",
        "prefix · T3",
        "suffix · T5",
        "Prioritized audit fixes",
        "Act 1 · Level 16",
        "Act 3",
        "Act 6",
        "Early Maps",
        "Endgame (Full)",
        '<input type="search"',
        "<details open>",
        "filterGuide",
        'data-set="1"',
        'data-set="2"',
        'data-set="3"',
    ):
        assert value in html
    assert "Efficiency I" not in html and "Frostbolt" not in html
    assert pob.export_build(slot=SLOT, fmt="xml") == before


def test_guide_escapes_untrusted_text(pob: BuildService) -> None:
    attack = '</script><img src=x onerror="alert(1)">'
    audit = pob.audit_build(slot=SLOT)
    audit.sustainable_pinnacle_stats.main_skill = attack
    audit.unparsed_modifiers = [UnparsedModifier(source=attack, line=attack)]
    audit.warnings.append(attack)
    audit.unmodeled_1_0_elements.append(attack)
    audit.buff_provenance["PowerCharges"] = ["Profane Ritual"]
    summary = pob.inspect_build(slot=SLOT)
    summary["tree"]["notables"].append(
        {"name": "Charge test", "stats": ["+1 to Maximum Power Charges"]}
    )
    summary["skills"]["socketGroups"][0]["gems"][0]["name"] = attack
    pack = json.loads(pob.export_build(slot=SLOT, fmt="ggg_build_pack"))
    html = render_learning_html(audit, summary, [(attack, attack, [])], pack)
    assert "Power Charges from Profane Ritual · Related passives — Charge test" in html
    assert "<img" not in html and html.count("</script>") == 1
    assert html.count("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;") >= 8


def test_log_ignores_chat_and_tracks_only_explicit_deaths() -> None:
    summary = parse_client_log(LOG)
    assert summary["session_start"] == "2026-12-10T23:59:51"
    assert summary["session_end"] == "2026-12-11T00:00:04"
    assert summary["observed_duration_seconds"] == 13
    assert summary["recent_zones"] == ["The Dreadnought", "The Trial of Chaos"]
    assert summary["death_count"] == 2
    assert summary["deaths"][0] == {
        "timestamp": "2026-12-10T23:59:56",
        "zone": "The Dreadnought",
        "amount": None,
        "damage_type": None,
        "killer": None,
    }
    assert "Whisper" not in str(summary)
    empty = parse_client_log("2026/15/80 00:00:00 [INFO Client 1] : You have died.")
    assert empty["observed_duration_seconds"] is None and empty["death_count"] == 0
    isolated = parse_client_log("2026/12/10 23:59:56 [INFO Client 1] : You were slain by a boss.")
    assert isolated["deaths"][0]["zone"] is None and isolated["deaths"][0]["killer"] is None


def test_log_cli_mcp_and_recap(pob: BuildService, tmp_path: Path) -> None:
    path = tmp_path / "Client.txt"
    path.write_text(LOG, encoding="utf-8")
    report = _mcp("hc_audit", client_log=LOG, top_nodes=0)
    assert report["session_summary"] == parse_client_log(LOG)
    assert report["death_recap_analysis"] is None
    cli = _cli("hc-audit", "--client-log", str(path), "--death-recap", RECAP, "--top-nodes", "0")
    assert path.read_text(encoding="utf-8") == LOG
    assert cli["death_recap_analysis"]["lethal_types"] == ["physical"]
    first, last = cli["session_summary"]["deaths"]
    assert first["killer"] is None
    assert last["killer"] == "Vaal Brute" and last["amount"] == 4320
    assert last["damage_type"] == "physical" and last["zone"] == "The Trial of Chaos"
    assert "Whisper" not in str(cli)
    assert _mcp("hc_audit", top_nodes=0)["session_summary"] is None


def test_character_name_attributes_named_deaths(pob: BuildService, tmp_path: Path) -> None:
    named = parse_client_log(LOG, character_name="OtherPlayer")
    assert [death["timestamp"] for death in named["deaths"]] == [
        "2026-12-10T23:59:55",
        "2026-12-10T23:59:56",
        "2026-12-11T00:00:03",
    ]
    path = tmp_path / "Client.txt"
    path.write_text(POE2_LOG, encoding="utf-8")
    anonymous = _cli(
        "hc-audit", "--client-log", str(path), "--death-recap", RECAP, "--top-nodes", "0"
    )
    assert anonymous["session_summary"]["deaths"] == []
    report = _mcp("hc_audit", client_log=POE2_LOG, character_name="ExampleWitch", top_nodes=0)
    assert report["session_summary"] == parse_client_log(POE2_LOG, character_name="ExampleWitch")
    cli = _cli(
        "hc-audit",
        "--client-log",
        str(path),
        "--character",
        "ExampleWitch",
        "--death-recap",
        RECAP,
        "--top-nodes",
        "0",
    )
    (death,) = cli["session_summary"]["deaths"]
    assert death["zone"] == "The Grelwood" and death["killer"] == "Vaal Brute"
    assert death["amount"] == 4320 and death["damage_type"] == "physical"


def test_native_support_rejections_and_swaps(pob: BuildService) -> None:
    def check(name: str, **options: Any) -> dict[str, Any]:
        return pob.bridge.call(
            "list_valid_supports",
            {"slot": SLOT, "groupIndex": 1, "topN": 1, "checkSupport": name, **options},
        )["supportCheck"]

    for name, status, requirement in (
        ("Rapid Attacks I", "unsupported_skill_type", "Attack"),
        ("Stoicism I", "excluded_skill_type", "Spell"),
        ("Fire Penetration", "removed_in_1_0", "1.0"),
        ("Rapid Casting II", "duplicate_family", "Rapid Casting I"),
        ("Zarokh's Revolt", "lineage_conflict", "Arc"),
        ("Ferocity", "not_found", "obtainable"),
        ("Definitely nonexistent", "not_found", "obtainable"),
    ):
        result = check(name, includeLineage=False, maxTier=1)
        assert result["status"] == status
        assert not result["compatible"] and result["fix"]
        assert requirement in result["failed_requirement"]
    assert check("rapid casting ii", gemSlot=1)["compatible"]
    assert check("Metadata/Items/Gems/SupportGemArcaneTempo", gemSlot=1)["compatible"]
    pob.load_build(_build("Runic Extraction", 12), slot=SLOT)
    assert check("Scouring Flame")["status"] == "kalguuran_limit"
    assert check("Scouring Flame", gemSlot=1)["compatible"]
    pob.load_build(_build("Runic Extraction", 17), slot=SLOT)
    assert check("Scouring Flame")["compatible"]
    pob.load_build(_build("Chain I"), slot=SLOT)
    deficit = check("Pierce I")
    assert deficit["status"] == "attribute_deficit" and "10 Dex" in deficit["failed_requirement"]
    assert check("Pierce I", gemSlot=1)["compatible"]


def test_ranked_support_cli_and_mcp(pob: BuildService) -> None:
    baseline = pob.rank_support_gems(slot=SLOT, top_n=1)
    assert baseline.support_check is None
    result = _mcp("supports", check_support="Rapid Attacks I", top_n=1)
    assert result["support_check"]["status"] == "unsupported_skill_type"
    assert result["total_valid"] == baseline.total_valid
    assert result["candidates"][0]["name"] == baseline.candidates[0].name
    cli = _cli(
        "supports", "--check-support", "Rapid Casting II", "--replace-slot", "1", "--top", "1"
    )
    assert cli["support_check"]["status"] == "compatible"
    assert cli["support_check"]["failed_requirement"] is None


def test_check_only_support_latency_and_parity(pob: BuildService) -> None:
    from time import perf_counter

    with pytest.raises(ValueError, match="check_support"):
        pob.rank_support_gems(slot=SLOT, check_only=True)
    for name, expected in (
        ("Rapid Attacks I", "unsupported_skill_type"),
        ("Rapid Casting II", "duplicate_family"),
        ("Invalid", "not_found"),
    ):
        start = perf_counter()
        report = pob.rank_support_gems(slot=SLOT, check_support=name, check_only=True)
        elapsed = perf_counter() - start
        print(f"{name} check-only {elapsed * 1000:.2f} ms")
        assert elapsed < 0.2
        assert report.support_check["status"] == expected
        assert (
            report.total_valid == 0 and not report.candidates and not report.current_support_impacts
        )
    start = perf_counter()
    cli = _cli(
        "supports", "--check-support", "Rapid Casting II", "--replace-slot", "1", "--check-only"
    )
    print(f"CLI check-only {(perf_counter() - start) * 1000:.2f} ms")
    mcp = _mcp("supports", check_support="Rapid Casting II", replace_gem_slot=1, check_only=True)
    assert cli["support_check"] == mcp["support_check"]
    assert cli["support_check"]["compatible"]
    assert cli["candidates"] == mcp["candidates"] == []
