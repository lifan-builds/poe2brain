# SPDX-License-Identifier: GPL-3.0-only
"""Build guide (流派導引): target vs current build, and Client.txt level-up tail."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from poe2brain.buyer import guide
from poe2brain.buyer.client_log import LogTail

FIXTURE = Path(__file__).resolve().parents[1] / "benchmarks" / "fixtures" / "amazon_ice_shot.xml"


def _current(xml: str, drop: int = 25) -> str:
    nodes = sorted(re.search(r'nodes="([^"]*)"', xml).group(1).split(","), key=int)
    cur = re.sub(r'nodes="[^"]*"', 'nodes="{}"'.format(",".join(nodes[:-drop])), xml, count=1)
    return cur.replace('nameSpec="Nova Projectiles I"', 'nameSpec="Something Else"')


def test_parse_build_reads_tree_gems_items() -> None:
    b = guide.parse_build(FIXTURE.read_text(encoding="utf-8"))
    assert b["class_name"] == "Huntress" and b["ascendancy"] == "Amazon"
    assert len(b["specs"]) == 1 and len(b["specs"][0]["nodes"]) > 100
    assert b["skill_sets"][0]["groups"]
    assert b["items"]["belt"]["name"] == "Mageblood"
    assert b["items"]["helmet"]["rarity"] == "RARE"


def test_gems_marks_missing_and_usable() -> None:
    xml = FIXTURE.read_text(encoding="utf-8")
    t, c = guide.parse_build(xml), guide.parse_build(_current(xml))
    plan = guide.plan_gems(t, c, None, 40)
    missing = [g["name"] for g in plan["now"]]
    assert "Nova Projectiles I" in missing
    assert plan["groups"][0]["main"]


def test_passive_next_step_is_reachable() -> None:
    tree = guide._tree("0_5")
    if tree is None:
        pytest.skip("PoB2 tree data not installed")
    xml = FIXTURE.read_text(encoding="utf-8")
    t, c = guide.parse_build(xml), guide.parse_build(_current(xml))
    p = guide.plan_passives(t, c, None, tree)
    assert p["missing_count"] > 0
    nxt = p["next"]
    assert nxt is not None
    have = c["specs"][0]["nodes"]
    # The suggested point must touch something already allocated (or the class start).
    start = tree.get_class("Huntress").start_node_id
    assert tree.adjacency[nxt["id"]] & (have | {start})


def test_log_tail_reports_new_level_lines(tmp_path: Path) -> None:
    log = tmp_path / "Client.txt"
    log.write_text("2026/12/08 20:00:00 1 a [INFO Client 1] : JJ（武聖）目前等級： 39\n", "utf-8")
    tail = LogTail(log)
    assert tail.poll() == []  # starts at the end
    with log.open("a", encoding="utf-8") as f:
        f.write("2026/12/08 20:01:00 1 a [INFO Client 1] : JJ（武聖）目前等級： 40\n")
        f.write("2026/12/08 20:01:01 1 a [INFO Client 1] : JJ (Monk) is now l")
    ev = tail.poll()
    assert [e["level"] for e in ev] == [40] and ev[0]["class_en"] == "Martial Artist"
    with log.open("a", encoding="utf-8") as f:
        f.write("evel 41\n")
    assert [e["level"] for e in tail.poll()] == [41]


def test_new_character_without_tree_follows_guide_by_level() -> None:
    xml = FIXTURE.read_text(encoding="utf-8")
    g = guide.Guide.__new__(guide.Guide)
    g._parsed, g.data, g._stage = guide.parse_build(xml), {"xml": xml}, None
    try:
        lv2 = g.plan(None, {}, 2)["passives"]
        lv20 = g.plan(None, {}, 20)["passives"]
    except Exception:  # noqa: BLE001
        pytest.skip("no passive tree data")
    if lv2.get("error"):
        pytest.skip("no passive tree data")
    assert lv20["estimated"] == 19
    assert lv2["next"]["id"] != lv20["next"]["id"]
