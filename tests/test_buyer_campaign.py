# SPDX-License-Identifier: GPL-3.0-only
from __future__ import annotations

from pathlib import Path

from poe2brain.buyer.campaign import Route


def _area(a: str, lv: int = 5) -> str:
    head = "2026/12/11 20:00:00 1 abc [DEBUG Client 1]"
    return f'{head} Generating level {lv} area "{a}" with seed 1\n'


def _lvl(name: str, lv: int) -> str:
    return f"2026/12/11 20:00:00 1 abc [INFO Client 1] : {name}（武聖）目前等級： {lv}\n"


def test_route_follows_zones(tmp_path: Path) -> None:
    r = Route(tmp_path / "c.json")
    assert r.view()["zone"]["id"] == "G1_1"
    r.feed(_area("G1_1", 1) + _lvl("Neo", 2) + _area("G1_2", 2))
    v = r.view()
    assert v["zone"]["id"] == "G1_2" and v["char"] == "Neo" and v["here"]["level"] == 2
    assert any(p.get("k") == "gem" for s in v["steps"] for p in s["parts"])
    # town keeps the position, not off route
    r.feed(_area("G1_town", 15))
    assert r.view()["zone"]["id"] == "G1_2" and r.view()["off_route"] is None
    # coming back to the first zone from its neighbour is not a new character
    r.feed(_area("G1_1", 1))
    assert r.view()["char"] == "Neo"
    r.feed(_area("G1_3", 4) + _area("G1_4", 6))
    assert r.view()["zone"]["id"] == "G1_4"
    # a hideout or a zone far away: position kept
    r.feed(_area("SomethingElse", 30))
    assert r.view()["zone"]["id"] == "G1_4" and r.view()["off_route"]


def test_new_character_and_switch_back(tmp_path: Path) -> None:
    r = Route(tmp_path / "c.json")
    r.feed(_area("G1_1", 1) + _lvl("Old", 2) + _area("G1_2") + _area("G1_3") + _area("G1_4"))
    old_zone = r.view()["zone"]["id"]
    r.feed("x Connected to login.\n" + _area("G1_1", 1))
    assert r.view()["zone"]["id"] == "G1_1" and r.view()["char"] is None
    r.feed(_lvl("New", 2))
    assert r.view()["char"] == "New"
    # the old character logs in again and levels: its progress comes back
    r.feed("x Connected to login.\n" + _area("G1_4") + _lvl("Old", 9))
    assert r.view()["zone"]["id"] == old_zone and r.view()["char"] == "Old"


def test_manual_moves_and_persist(tmp_path: Path) -> None:
    p = tmp_path / "c.json"
    r = Route(p)
    r.go("next")
    z = r.view()["zone"]["id"]
    assert z != "G1_1"
    r.go("prev")
    assert r.view()["zone"]["id"] == "G1_1"
    act3 = next(m for m in r.view()["menu"] if m["act"] == 3)["zones"][0]["start"]
    r.go(act3)
    assert r.view()["act"] == 3
    r.save()
    assert Route(p).view()["act"] == 3


def test_catch_up_reads_new_lines(tmp_path: Path) -> None:
    log = tmp_path / "Client.txt"
    log.write_text(_area("G1_1", 1) + _area("G1_2"), encoding="utf-8")
    r = Route(tmp_path / "c.json")
    assert r.catch_up(log)
    assert r.view()["zone"]["id"] == "G1_2"
    assert not r.catch_up(log)
    with log.open("a", encoding="utf-8") as f:
        f.write(_area("G1_3"))
    assert r.catch_up(log) and r.view()["zone"]["id"] == "G1_3"
