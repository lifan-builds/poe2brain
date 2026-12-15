# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.cli.campaign_cmds import follow_campaign, overlay_text
from poe2brain.knowledge.atlas import execute_atlas, load_atlas_nodes
from poe2brain.knowledge.campaign import campaign_state, execute_campaign_route
from poe2brain.knowledge.db import GamedataDB
from poe2brain.mcp.common import get_mcp_server
from poe2brain.mcp.knowledge_tools import poe2_search_knowledge, poe2_tablet_plan
from poe2brain.pob.client_log import zone_entries

LOG = """2026/12/10 23:59:51 123 1a [INFO Client 1] : You have entered The Riverbank.
2026/12/10 23:59:53 [INFO Client 1] #Player: You have entered Clearfell.
2026/12/10 23:59:56 [INFO Client 1] : You have entered Clearfell Encampment.
2026/12/10 23:59:57 [CHAT] : You have entered Clearfell.
2026/12/11 00:00:04 [INFO Client 1] : You have entered Mud Burrow.
"""


@pytest.fixture(autouse=True)
def _offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    monkeypatch.setenv("POE2BRAIN_LANG", "en")


def _cli(*args: str) -> dict[str, Any]:
    result = CliRunner().invoke(app, [*args, "--json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_synced_graph_and_route_counts() -> None:
    with GamedataDB() as db:
        health = db.health_check()
        catalog = execute_atlas(load_atlas_nodes(db))
        route = execute_campaign_route(db)
    assert health.is_healthy
    assert health.table_counts["atlas_nodes"] == len(catalog["nodes"]) == 281
    assert health.table_counts["campaign_areas"] == route["count"] == 113
    assert len(catalog["subtrees"]) == 7
    assert sum(s["node_count"] for s in catalog["subtrees"]) == len(catalog["nodes"])
    assert [a["progression_order"] for a in route["areas"]] == list(range(1, 114))
    assert {q["reward_kind"] for a in route["areas"] for q in a["quests"]} >= {
        "ascendancy_trial",
        "skill_points",
        "permanent_stat",
    }


async def test_atlas_target_paths_cli_and_mcp() -> None:
    response = await get_mcp_server("full").call_tool(
        "poe2_tablet_plan", {"mode": "atlas", "targets": ["Swelling Hives", 24620]}
    )
    plan = json.loads(response[0].text)
    cli = _cli("wiki", "atlas", "--target", "Swelling Hives", "--target", "Sole Purpose")
    assert cli["paths"] == plan["paths"]
    assert [p["point_cost"] for p in plan["paths"]] == [2, 6]
    assert plan["point_cost"] == len(plan["nodes"]) == 6
    assert plan["paths"][0]["path_node_ids"] == [5477, 29987, 63540]
    assert plan["nodes"][-1]["is_keystone"]
    assert plan["nodes"][1]["is_notable"]
    assert plan["points_remaining"] is None
    with GamedataDB() as db:
        nodes = load_atlas_nodes(db)
    with pytest.raises(ValueError, match="Ambiguous"):
        execute_atlas(nodes, targets=["Hiveblood Quantity"])
    with pytest.raises(ValueError, match="require 6"):
        execute_atlas(nodes, targets=["Sole Purpose"], points=5)


def test_atlas_mechanic_and_biome_ranking_and_budget() -> None:
    search = poe2_tablet_plan(mode="atlas", mechanics=["Swamp", "bosses"], subtree="generic")
    assert search["nodes"][0]["name"] == "Swamp Adept"
    assert search["nodes"][0]["stat_matches"] == ["swamp", "boss"]
    assert all(n["subtree"] == "Generic" for n in search["nodes"])
    plan = _cli("wiki", "atlas", "--mechanic", "Breach", "--mechanic", "Ritual", "--points", "10")
    assert set(plan["cost_by_subtree"]) == {"Breach", "Ritual"}
    assert plan["point_cost"] + plan["points_remaining"] == 10
    assert len(plan["nodes"]) == plan["point_cost"]
    connected = {s["start_id"] for s in plan["subtrees"]}
    for node in plan["nodes"]:
        assert node["node_id"] not in connected
        assert connected.intersection(node["connections"])
        connected.add(node["node_id"])
    empty = poe2_tablet_plan(mode="atlas", points=5, mechanics=["unlisted mechanic"])
    assert empty["nodes"] == [] and empty["points_remaining"] == 5


async def test_campaign_cli_and_mcp(tmp_path: Path) -> None:
    route = _cli("campaign", "route", "--act", "1")
    assert route["areas"] == poe2_search_knowledge(campaign=True, act=1)["areas"]
    assert {a["act"] for a in route["areas"]} == {1}
    assert route["areas"][2]["has_waypoint"]
    assert route["areas"][2]["quests"][0]["stat_text"] == "+10% to Cold Resistance"
    path = tmp_path / "Client.txt"
    path.write_text(LOG, encoding="utf-8-sig")
    before = path.read_bytes()
    cli = _cli("campaign", "status", "--client-log", str(path), "--class", "ranger")
    response = await get_mcp_server("core").call_tool(
        "poe2_search_knowledge", {"campaign": True, "client_log": LOG, "class_name": "Ranger"}
    )
    state = json.loads(response[0].text)
    assert path.read_bytes() == before
    assert cli["splits"] == state["splits"]
    assert [s["split_seconds"] for s in state["splits"]] == [None, 5, 8]
    assert state["splits"][-1]["elapsed_seconds"] == 13
    assert state["current_area"]["name"] == "Mud Burrow"
    assert state["next_area"]["name"] == "The Grelwood"
    assert state["next_objectives"][0]["boss_names"] == ["The Brambleghast"]
    assert state["next_reward"]["quests"][0]["quest_points"] == 2
    assert [a["name"] for a in state["possible_missed_rewards"]] == ["Clearfell"]
    assert state["reward_completion"] is None
    assert "#Player" not in str(state)
    poe2_search_knowledge(campaign=True, client_log=LOG, class_name="Witch")
    with closing(sqlite3.connect(tmp_path / "cache" / "campaign_splits.sqlite")) as conn:
        rows = conn.execute("SELECT class_name, count(*) FROM splits GROUP BY class_name")
        assert dict(rows) == {"Ranger": 3, "Witch": 3}


def test_campaign_ambiguous_and_unknown_zones_and_town_returns() -> None:
    with GamedataDB() as db:
        areas = execute_campaign_route(db)["areas"]
    assert campaign_state(areas, [])["current_zone"] is None

    def entered(name: str) -> dict[str, Any]:
        extra = f"2026/12/11 00:01:00 [INFO Client 1] : You have entered {name}."
        return campaign_state(areas, zone_entries((LOG + extra).splitlines()))

    assert entered("Clearfell Encampment")["next_area"]["name"] == "The Grelwood"
    assert entered("Clearfell")["possible_missed_rewards"] == []
    assert entered("The Dreadnought")["current_area"]["area_id"] == "G2_12"
    assert entered("The Halani Gates")["current_area"] is None
    assert len(entered("The Halani Gates")["area_candidates"]) == 3
    assert entered("Hideout")["current_area"] is None
    assert entered("Hideout")["current_zone"] == "Hideout"
    assert len(entered("The Riverbank")["splits"]) == 1
    end = entered("Nexus of Nightmare")
    assert end["next_area"] is None and end["next_reward"] is None
    assert "Oriana's Dream" not in [a["name"] for a in end["possible_missed_rewards"]]
    assert "You have completed" not in overlay_text(entered("Dreadnought"))


def test_overlay_poll_partial_line_rotation_and_milestones(tmp_path: Path) -> None:
    with GamedataDB() as db:
        areas = execute_campaign_route(db)["areas"]
    path = tmp_path / "Client.txt"
    path.write_bytes(LOG.rstrip().encode())
    states = follow_campaign(path, areas)
    assert next(states)["current_zone"] == "Clearfell Encampment"
    with path.open("ab") as stream:
        stream.write(b"\n")
    state = next(states)
    text = overlay_text(state)
    assert "Mud Burrow" in text and "The Grelwood" in text and "Passive Skill Points" in text
    assert next(states) == state
    pack = {
        "base_name": "Test build",
        "class_name": "Ranger",
        "milestones": [{"label": "Stage A", "passive_count": 7, "ascendancy_passive_count": 2}],
    }
    assert "Stage A    7 passives" in overlay_text(state, pack)
    path.rename(tmp_path / "old.txt")
    path.write_bytes(LOG.replace("Mud Burrow", "Freythorn").encode())
    assert "+30 to Spirit" in overlay_text(next(states))


def test_tkinter_unavailable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "Client.txt"
    path.touch()
    monkeypatch.setitem(sys.modules, "tkinter", None)
    result = CliRunner().invoke(app, ["overlay", "--client-log", str(path)])
    assert result.exit_code == 1
    assert "requires tkinter" in result.output


# PoE2 1.0 logs no "You have entered"; zone changes set the scene source, with
# "Act N" and "(null)" placeholders during each loading transition and "(unknown)"
# when the client starts.
POE2_LOG = """2026/12/14 21:39:58 363168812 775ae813 [INFO Client 36916] [SCENE] Set Source [(null)]
2026/12/14 21:39:58 363168812 775ae813 [INFO Client 36916] [SCENE] Set Source [(unknown)]
2026/12/14 21:39:58 363168812 775ae813 [INFO Client 36916] [SCENE] Set Source [Clearfell Encampment]
2026/12/14 22:11:38 365069000 775ae813 [INFO Client 36916] [SCENE] Set Source [Act 1]
2026/12/14 22:11:43 365073359 775ae813 [INFO Client 36916] [SCENE] Set Source [(null)]
2026/12/14 22:11:43 365073359 775ae813 [INFO Client 36916] [SCENE] Set Source [Hunting Grounds]
2026/12/14 22:12:01 365091000 3ef23181 [INFO Client 36916] #P: [SCENE] Set Source [The Riverbank]
"""


def test_campaign_reads_poe2_scene_lines(tmp_path: Path) -> None:
    assert [zone for _, zone in zone_entries(POE2_LOG.splitlines())] == [
        "Clearfell Encampment",
        "Hunting Grounds",
    ]
    with GamedataDB() as db:
        areas = execute_campaign_route(db)["areas"]
    state = campaign_state(areas, zone_entries(POE2_LOG.splitlines()))
    assert state["current_zone"] == "Hunting Grounds"
    assert state["current_area"]["name"] == "Hunting Grounds"
    path = tmp_path / "Client.txt"
    path.write_bytes(POE2_LOG.encode())
    assert next(follow_campaign(path, areas))["current_zone"] == "Hunting Grounds"
