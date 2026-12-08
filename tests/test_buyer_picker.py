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
    finally:
        guide._skip = orig
