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


def test_tiers_and_game_log_ticks_reward(tmp_path: Path) -> None:
    r = Route(tmp_path / "c.json")
    r.feed(_area("G1_1", 1) + _lvl("Neo", 2) + _area("G1_2", 2))
    steps = r.view()["steps"]
    res = next(s for s in steps if "抗性" in "".join(p["text"] for p in s["parts"]))
    gem = next(s for s in steps if any(p.get("k") == "gem" for p in s["parts"]))
    assert res["tier"] == "must" and gem["tier"] == "rec"
    assert not res["done"]
    r.feed("2026/12/10 02:23:23 1 a [INFO Client 1] : Neo已獲得+10%[Resistances|冰冷抗性]。\n")
    v = r.view()
    res = next(s for s in v["steps"] if s["key"] == res["key"])
    assert res["done"] and res["auto"]
    assert v["gains"] == ["+10% 冰冷抗性"]
    # another character's grant is not ours
    r.feed("x [INFO Client 1] : Other已獲得+2[PassiveSkills|天賦點]。\n")
    assert len(r.view()["gains"]) == 1
    # ticking by hand and back
    r.toggle(gem["key"])
    assert next(s for s in r.view()["steps"] if s["key"] == gem["key"])["done"]
    r.toggle(gem["key"])
    assert not next(s for s in r.view()["steps"] if s["key"] == gem["key"])["done"]


def test_passed_reward_without_tick_is_missed(tmp_path: Path) -> None:
    r = Route(tmp_path / "c.json")
    r.feed(_area("G1_1", 1) + _area("G1_2") + _area("G1_3") + _area("G1_4"))
    rw = r.view()["rewards"]
    assert any(x["state"] == "missed" and "冰冷抗性" in x["text"] for x in rw)


def test_tree_proves_quest_points_and_ascendancy(tmp_path: Path) -> None:
    r = Route(tmp_path / "c.json")
    r.feed(_area("G1_1", 1) + _lvl("Neo", 2))
    hunt = next(z["start"] for m in r.view()["menu"] for z in m["zones"] if z["name"] == "獵場")
    r.go(hunt + 2)  # past the Hunting Grounds steps (2 quest points due)
    # 10 levels give 9 points; 9 spent = no quest points yet
    r.set_tree({"name": "Neo", "level": 10, "spent": 9, "asc": 0})
    v = r.view()
    assert v["quest_points"]["due"] == 2 and v["quest_points"]["quest"] == 0
    assert not any(x["state"] == "done" for x in v["rewards"] if x["k"] == "passive")
    r.set_tree({"name": "Neo", "level": 10, "spent": 11, "asc": 0})
    v = r.view()
    pas = [x for x in v["rewards"] if x["k"] == "passive" and x["state"] != "todo"]
    assert pas and all(x["state"] == "done" and x["auto"] for x in pas)
    # another character's tree doesn't count
    assert r.set_tree({"name": "Other", "level": 50, "spent": 60, "asc": 0})
    assert r.view()["quest_points"] is None


def test_layout_tips_cover_route_zones(tmp_path: Path) -> None:
    r = Route(tmp_path / "c.json")
    r.feed(_area("G1_1", 1) + _area("G1_2", 2))
    lay = r.view()["layout"]
    assert lay and "北" in lay["tips"][0] and lay["link"].endswith("act-1")
    # every tip is for a zone the route knows
    assert all(k in r.g["areas"] for k in r.layout if not k.startswith("_"))
