# SPDX-License-Identifier: GPL-3.0-only
"""「挑流派」: Maxroll index parsing, poe.ninja league pick, and staged guide merge."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

from poe2brain.buyer import build_picker as bp
from poe2brain.buyer import guide

FIXTURE = Path(__file__).resolve().parents[1] / "benchmarks" / "fixtures" / "amazon_ice_shot.xml"


def _remix_html() -> str:
    ctx = {
        "state": {
            "loaderData": {
                "root": {"user": None},
                "-build-guides-poe2": {
                    "searchData": {
                        "terms": {
                            "classes": [
                                {
                                    "name": "Monk",
                                    "slug": "monk",
                                    "childTerms": [
                                        {"name": "Martial Artist", "slug": "martial-artist"},
                                        {"name": "Invoker", "slug": "invoker"},
                                    ],
                                }
                            ]
                        },
                        "initialSearchResponse": {
                            "hits": [
                                {
                                    "id": "60498",
                                    "post_title": "Falling Thunder Martial Artist Build Guide",
                                    "post_author": {"display_name": "milkybk"},
                                    "post_modified_unix": 1795643908,
                                    "taxonomies": {
                                        "classes": ["martial-artist", "monk"],
                                        "metas": ["endgame", "leveling"],
                                        "post_tag": ["the-forbidden-rites-0-5-5"],
                                    },
                                    "tags": [{"name": "0.5.5 The Forbidden Rites"}],
                                    "sticky": False,
                                    "permalink": "https://maxroll.gg/poe2/build-guides/ft",
                                    "skills": {"embed_id": "r8cq6j0y"},
                                    "plannerId": "r8cq6j0y",
                                },
                                {
                                    "id": "10522",
                                    "post_title": "Ice Strike Invoker Monk Build Guide",
                                    "post_author": {"display_name": "milkybk"},
                                    "post_modified_unix": 1788550524,
                                    "taxonomies": {
                                        "classes": ["invoker", "monk"],
                                        "post_tag": ["the-forbidden-rites-0-5-5"],
                                    },
                                    "sticky": True,
                                    "permalink": "https://maxroll.gg/poe2/build-guides/is",
                                    "skills": {"embed_id": "e8mux0gb"},
                                },
                            ]
                        },
                    }
                },
            }
        }
    }
    return f"<html><script>window.__remixContext = {json.dumps(ctx)};</script></html>"


def test_parse_maxroll_index() -> None:
    data = bp.parse_maxroll_index(_remix_html())
    assert data["classes"][0]["ascendancies"][0]["slug"] == "martial-artist"
    ft, ice = data["guides"]
    assert ft["patch"] == "0.5.5" and ft["planner_id"] == "r8cq6j0y"
    assert ft["metas"] == ["endgame", "leveling"] and "monk" in ft["classes"]
    assert ice["patch"] == "0.5.5" and ice["planner_id"] == "e8mux0gb" and ice["sticky"]


def test_pick_ninja_league() -> None:
    rows = [
        {"leagueName": "Standard", "leagueUrl": "standard", "category": 1},
        {"leagueName": "Forbidden Rites", "leagueUrl": "forbiddenrites", "category": 1},
        {"leagueName": "HC Forbidden Rites", "leagueUrl": "forbiddenriteshc", "category": 1},
    ]
    assert bp.pick_ninja_league({"leagueBuilds": rows})["url"] == "forbiddenrites"
    rows[1]["category"] = 0  # poe.ninja marks real leagues 0, Standard 1
    rows.insert(0, {"leagueName": "Exilecon", "leagueUrl": "x", "category": 0, "status": 2})
    assert bp.pick_ninja_league({"leagueBuilds": rows})["url"] == "forbiddenrites"
    rows.append({"leagueName": "Conquerors of Wraeclast", "leagueUrl": "cow", "category": 1})
    assert bp.pick_ninja_league({"leagueBuilds": rows})["url"] == "cow"


def test_title_skills_finds_whole_words() -> None:
    bp._SKILLS = [("Falling Thunder", "崩雷鳴"), ("Ice Strike", "霜星連擊"), ("Strike", "x")]
    try:
        got = bp.title_skills("Falling Thunder Martial Artist Build Guide")
        assert [s["zh"] for s in got] == ["崩雷鳴"]
        got = bp.title_skills("Ice Strike Invoker")
        assert [s["zh"] for s in got] == ["霜星連擊"]
    finally:
        bp._SKILLS = None


def test_merge_stage_xmls_makes_a_spec_and_skill_set_per_stage() -> None:
    xml = FIXTURE.read_text(encoding="utf-8")
    nodes = re.search(r'nodes="([^"]*)"', xml).group(1).split(",")
    early = re.sub(r'nodes="[^"]*"', 'nodes="{}"'.format(",".join(nodes[:30])), xml, count=1)
    merged = guide.merge_stage_xmls([("Campaign", early), ("Endgame", xml)])
    b = guide.parse_build(merged)
    assert [s["title"] for s in b["specs"]] == ["Campaign", "Endgame"]
    assert len(b["specs"][0]["nodes"]) == 30
    assert len(b["skill_sets"]) == 2
    assert b["items"]["belt"]["name"] == "Mageblood"
    # The last stage keeps its own tree (not a copy of the first one).
    assert len(b["specs"][1]["nodes"]) == len(nodes) != 30


def test_auto_stage_skips_early_tree_a_big_character_never_followed() -> None:
    tree = SimpleNamespace(nodes={n: SimpleNamespace() for n in range(1, 200)})
    specs = [
        {"index": 0, "nodes": set(range(1, 31))},
        {"index": 1, "nodes": set(range(1, 61)) | {150}},
        {"index": 2, "nodes": set(range(1, 121))},
    ]
    orig = guide._skip
    guide._skip = lambda n: False
    try:
        # A fresh character works on stage 0.
        assert guide.auto_stage(specs, set(range(1, 10)), tree) == 0
        # 100 points spent on a different path: the 30-point stage is behind us.
        assert guide.auto_stage(specs, set(range(80, 180)), tree) == 2
        # A finished later stage is never left for an earlier, bigger one.
        hf = [
            {"index": 0, "nodes": set(range(1, 56))},
            {"index": 1, "nodes": set(range(1, 113))},
            {"index": 2, "nodes": set(range(1, 100)) | set(range(150, 155))},
        ]
        assert guide.auto_stage(hf, hf[2]["nodes"], tree) == 2
        # Stages with start levels go by the character's level.
        for sp, lvl in zip(specs, (1, 32, 90), strict=True):
            sp["min_level"] = lvl
        assert guide.auto_stage(specs, set(range(1, 10)), tree, level=40) == 1
        assert guide.auto_stage(specs, set(), tree, level=93) == 2
    finally:
        guide._skip = orig


def test_planner_stages_one_tree_step_and_gear_per_stage() -> None:
    def lv(n: int) -> dict:
        return {"minLevel": n}

    profile = {
        "name": "Campaign",
        "buildMetadata": lv(1),
        "passives": {
            "variants": [
                {"name": "Act 1", "history": [1], "buildMetadata": lv(1)},
                {"name": "Act 3", "history": [1, 2], "buildMetadata": lv(32)},
            ]
        },
        "skills": {
            "steps": [
                {"name": "Beach", "skills": [1], "buildMetadata": lv(1)},
                {"name": "Lv30", "skills": [2], "buildMetadata": lv(30)},
            ]
        },
        "equipment": {
            "variants": [
                {"name": "Act 1", "items": {"a": 1}, "buildMetadata": lv(1)},
                {"name": "Act 4", "items": {"b": 1}, "buildMetadata": lv(40)},
            ]
        },
    }
    endgame = {
        "name": "Endgame",
        "buildMetadata": lv(90),
        "passives": {"variants": [{"name": "Endgame", "history": [9]}]},
    }
    obj = {"id": "x", "data": json.dumps({"profiles": [profile, endgame], "items": {}})}
    st = bp.planner_stages(obj)
    # A stage wherever the tree or the skills change (Lv30 skill step, Lv32 tree).
    assert [(n, lvl) for n, lvl, _ in st] == [
        ("Campaign・Act 1", 1),
        ("Campaign・Lv30", 30),
        ("Campaign・Act 3", 32),
        ("Endgame", 90),
    ]
    act3 = json.loads(st[2][2]["data"])["profiles"]
    assert len(act3) == 1
    assert act3[0]["skills"]["steps"][0]["name"] == "Lv30"
    assert act3[0]["equipment"]["variants"][0]["name"] == "Act 1"
    assert act3[0]["passives"]["variants"][0]["name"] == "Act 3"


def test_merge_keeps_gear_per_stage() -> None:
    xml = FIXTURE.read_text(encoding="utf-8")
    early = xml.replace("Mageblood", "Early Belt")
    merged = guide.merge_stage_xmls([("Campaign", early), ("Endgame", xml)])
    b = guide.parse_build(merged)
    assert [s["items"]["belt"]["name"] for s in b["item_sets"]] == ["Early Belt", "Mageblood"]
    g = guide.Guide.__new__(guide.Guide)
    g._parsed, g.data, g._stage = b, {"xml": merged}, 0
    assert g.stage_items(0)["belt"]["name"] == "Early Belt"
    assert "Early Belt" in (g.target_item_raw("belt") or "")


def test_steam_library_detection(tmp_path, monkeypatch) -> None:
    from poe2brain.buyer import client_log

    steam, lib = tmp_path / "Steam", tmp_path / "Lib"
    (steam / "steamapps").mkdir(parents=True)
    (lib / "steamapps" / "common" / "POE2TW" / "logs").mkdir(parents=True)
    (steam / "steamapps" / "libraryfolders.vdf").write_text(
        '"libraryfolders"\n{\n "1"\n {\n  "path"  "'
        + str(lib).replace("\\", "\\\\")
        + '"\n }\n}\n',
        encoding="utf-8",
    )
    (lib / "steamapps" / "appmanifest_3260140.acf").write_text(
        '"AppState"\n{\n "installdir"  "POE2TW"\n}\n', encoding="utf-8"
    )
    log = lib / "steamapps" / "common" / "POE2TW" / "logs" / "Client.txt"
    log.write_text("x", encoding="utf-8")
    monkeypatch.setattr(client_log, "_steam_roots", lambda: [steam])
    monkeypatch.setattr(client_log, "_GAME_DIRS", ())
    assert client_log.steam_game_dirs() == [lib / "steamapps" / "common" / "POE2TW"]
    # A configured path that no longer exists (old install deleted) falls back to Steam.
    assert client_log.find_client_log(str(tmp_path / "gone" / "Client.txt")) == log


def test_detect_falls_back_to_older_log_then_memory(tmp_path, monkeypatch) -> None:
    import os

    from poe2brain.buyer import client_log

    old = tmp_path / "old" / "logs"
    new = tmp_path / "new" / "logs"
    old.mkdir(parents=True)
    new.mkdir(parents=True)
    (old / "Client.txt").write_text(
        "2026/12/01 10:00:00 1 [INFO Client 1] : JJCCAA（武聖）目前等級： 92\n", encoding="utf-8"
    )
    (new / "Client.txt").write_text("2026/12/11 10:00:00 just logged in\n", encoding="utf-8")
    os.utime(old / "Client.txt", (1, 1))  # the Steam log is the newest
    cache = tmp_path / "last_character.json"
    monkeypatch.setattr(client_log, "_cache_path", lambda: cache)
    monkeypatch.setattr(client_log, "steam_game_dirs", lambda: [])
    monkeypatch.setattr(client_log, "_GAME_DIRS", (str(new.parent), str(old.parent)))
    assert client_log.find_client_log() == new / "Client.txt"  # follow the live one
    got = client_log.detect()
    assert got["character"] == "JJCCAA" and got["level"] == 92
    # Old install deleted: the remembered character is still known.
    (old / "Client.txt").unlink()
    got = client_log.detect()
    assert got["found"] and got["cached"] and got["character"] == "JJCCAA"
