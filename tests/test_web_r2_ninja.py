# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for Website-Bench Round 2 Track 1 (`web-r2-ninja`): W10b/c sanctioned search polish."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.http import GGGRateLimiter, Poe2HttpClient
from poe2brain.mcp import common
from poe2brain.models.ninja import NinjaSnapshotInfo
from poe2brain.ninja.fetchers import assert_not_protected_url
from poe2brain.ninja.scoring import (
    build_ninja_character_url,
    build_ninja_search_url,
    parse_search_query,
)
from poe2brain.ninja.service import NinjaBuildsService


def _make_mock_ninja_http(*, hc_stats_empty: bool = False) -> Poe2HttpClient:
    def _handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "build-index-state" in url:
            hc_stats: list[dict[str, Any]] = (
                []
                if hc_stats_empty
                else [
                    {"class": "Titan", "percentage": 18.2, "trend": 1},
                    {"class": "Smith of Kitava", "percentage": 15.4, "trend": 0},
                ]
            )
            return httpx.Response(
                200,
                json={
                    "leagueBuilds": [
                        {
                            "leagueName": "Forbidden Rites",
                            "leagueUrl": "forbiddenrites",
                            "total": 124084,
                            "hardcore": False,
                            "statistics": [
                                {"class": "Gemling Legionnaire", "percentage": 31.31, "trend": -1},
                                {"class": "Martial Artist", "percentage": 10.84, "trend": 1},
                                {"class": "Amazon", "percentage": 5.50, "trend": 1},
                            ],
                        },
                        {
                            "leagueName": "HC Forbidden Rites",
                            "leagueUrl": "forbiddenriteshc",
                            "total": 6537,
                            "hardcore": True,
                            "statistics": hc_stats,
                        },
                        {
                            "leagueName": "SSF Forbidden Rites",
                            "leagueUrl": "forbiddenritesssf",
                            "total": 9065,
                            "hardcore": False,
                            "statistics": [
                                {"class": "Gemling Legionnaire", "percentage": 18.63, "trend": 1},
                                {"class": "Disciple of Varashta", "percentage": 14.25, "trend": 1},
                            ],
                        },
                        {
                            "leagueName": "HC SSF Forbidden Rites",
                            "leagueUrl": "forbiddenriteshcssf",
                            "total": 3939,
                            "hardcore": True,
                            "statistics": [
                                {"class": "Gemling Legionnaire", "percentage": 16.03, "trend": 0},
                                {"class": "Disciple of Varashta", "percentage": 14.91, "trend": 0},
                            ],
                        },
                    ]
                },
            )
        if "snapshot-versions" in url:
            league_q = request.url.params.get("league", "forbiddenrites")
            snap_map = {
                "forbiddenrites": "forbidden-rites",
                "forbiddenriteshc": "hc-forbidden-rites",
                "forbiddenritesssf": "ssf-forbidden-rites",
                "forbiddenriteshcssf": "hc-ssf-forbidden-rites",
            }
            return httpx.Response(
                200,
                json=[
                    {
                        "version": "aa" * 32,
                        "snapshotName": snap_map.get(league_q, "forbidden-rites"),
                        "overviewType": 0,
                        "passiveTree": "PassiveTree-0.5",
                        "timeMachineLabels": ["week-1", "week-2"],
                    }
                ],
            )
        return httpx.Response(404, text="not found")

    return Poe2HttpClient(
        rate_limiter=GGGRateLimiter(sleep_sync=lambda _: None),
        sync_transport=httpx.MockTransport(_handler),
    )


def test_assert_not_protected_url_remains_enforced() -> None:
    with pytest.raises(ValueError, match="protected"):
        assert_not_protected_url(
            "https://poe.ninja/api/protected/poe2/builds/ec883070/search?overview=forbidden-rites"
        )
    # Public endpoints remain allowed
    assert_not_protected_url("https://poe.ninja/poe2/api/data/build-index-state")
    assert_not_protected_url("https://poe.ninja/poe2/builds/forbiddenriteshc?class=Titan")


def test_build_ninja_search_url_all_modes_facets_and_negations() -> None:
    sc_snap = NinjaSnapshotInfo(
        league_name="Forbidden Rites",
        league_url="forbiddenrites",
        mode="sc_trade",
        total_characters=124084,
    )
    q_sc = parse_search_query(
        ascendancy="Amazon,!Titan",
        skill="Ice Shot,!Spark",
        unique_item="Headhunter,!Temporalis",
        keystone="Chaos Inoculation",
    )
    url_sc = build_ninja_search_url(sc_snap, q_sc)
    assert url_sc == (
        "https://poe.ninja/poe2/builds/forbiddenrites"
        "?class=Amazon,!Titan"
        "&skills=Ice%20Shot,!Spark"
        "&items=Headhunter,!Temporalis"
        "&keystones=Chaos%20Inoculation"
    )

    for league_name, league_url, mode in (
        ("HC Forbidden Rites", "forbiddenriteshc", "hc_trade"),
        ("SSF Forbidden Rites", "forbiddenritesssf", "ssf"),
        ("HC SSF Forbidden Rites", "forbiddenriteshcssf", "hc_ssf"),
    ):
        snap = NinjaSnapshotInfo(
            league_name=league_name,
            league_url=league_url,
            mode=mode,  # type: ignore[arg-type]
        )
        assert build_ninja_search_url(snap, parse_search_query()) == (
            f"https://poe.ninja/poe2/builds/{league_url}"
        )


def test_build_ninja_character_url_normalizes_account_hash() -> None:
    url = build_ninja_character_url("forbiddenriteshc", "Player#1234", "Tanky Titan")
    assert url == (
        "https://poe.ninja/poe2/builds/forbiddenriteshc/character/Player-1234/Tanky%20Titan"
    )


def test_search_builds_enriches_url_xml_sample_mode_share_and_character_url(
    tmp_path: Path,
) -> None:
    client = _make_mock_ninja_http(hc_stats_empty=True)
    try:
        with NinjaBuildsService(
            http_client=client,
            build_store_path=tmp_path / "builds.sqlite",
            cache_dir=tmp_path / "cache",
            auto_sync_index=False,
        ) as svc:
            # Record 1: has full XML/anoints + explicit ninja_url
            svc.build_store.upsert_build(
                {
                    "account": "acct-1",
                    "character": "FrostAlpha",
                    "league": "Forbidden Rites",
                    "mode": "sc_trade",
                    "class_name": "Huntress",
                    "ascendancy_name": "Amazon",
                    "level": 96,
                    "main_skill": "Ice Shot",
                    "active_skills": ["Ice Shot"],
                    "support_gems": ["Elemental Armament II"],
                    "unique_items": ["Headhunter"],
                    "keystones": ["Acrobatics"],
                    "anoints": ["Warlord Berserker"],
                    "passive_notables": ["Critical Strike"],
                    "effective_dps": 2_500_000.0,
                    "total_ehp": 45_000.0,
                    "ninja_url": (
                        "https://poe.ninja/poe2/builds/forbiddenrites/character/acct-1/FrostAlpha"
                    ),
                },
                league_slug="forbiddenrites",
                mode="sc_trade",
            )
            # Record 2: missing ninja_url and missing XML/notables/anoints
            svc.build_store.upsert_build(
                {
                    "account": "acct#2",
                    "character": "FrostBeta",
                    "league": "Forbidden Rites",
                    "mode": "sc_trade",
                    "class_name": "Huntress",
                    "ascendancy_name": "Amazon",
                    "level": 94,
                    "main_skill": "Ice Shot",
                    "active_skills": ["Ice Shot"],
                    "unique_items": [],
                    "effective_dps": 1_200_000.0,
                    "total_ehp": 32_000.0,
                },
                league_slug="forbiddenrites",
                mode="sc_trade",
            )

            sc_rep = svc.search_builds(
                league="Forbidden Rites",
                ascendancy="Amazon",
                skill="Ice Shot",
            )
            assert sc_rep.league_matched is True
            assert sc_rep.sample_size == 2
            assert sc_rep.xml_sample_size == 1
            assert sc_rep.live_ladder_total == 124084
            assert sc_rep.ninja_search_url == (
                "https://poe.ninja/poe2/builds/forbiddenrites?class=Amazon&skills=Ice%20Shot"
            )
            assert [f.name for f in sc_rep.mode_ascendancy_share] == [
                "Gemling Legionnaire",
                "Martial Artist",
                "Amazon",
            ]
            assert sc_rep.mode_ascendancy_share[0].share_pct == 31.31
            assert sc_rep.mode_ascendancy_share[0].count == 38851

            # Every returned build entry gets a clickable character_url
            assert sc_rep.builds[0].character_url == (
                "https://poe.ninja/poe2/builds/forbiddenrites/character/acct-1/FrostAlpha"
            )
            assert sc_rep.builds[1].character_url == (
                "https://poe.ninja/poe2/builds/forbiddenrites/character/acct-2/FrostBeta"
            )
            assert sc_rep.builds[1].ninja_url == sc_rep.builds[1].character_url

            # HC mode (empty upstream statistics + no local HC slice): honest + deep-link
            hc_rep = svc.search_builds(league="HC Forbidden Rites", ascendancy="Titan")
            assert hc_rep.mode == "hc_trade"
            assert hc_rep.league_matched is False
            assert hc_rep.builds == []
            assert hc_rep.sample_size == 0
            assert hc_rep.xml_sample_size == 0
            assert hc_rep.live_ladder_total == 6537
            assert hc_rep.mode_ascendancy_share == []
            assert hc_rep.ninja_search_url == (
                "https://poe.ninja/poe2/builds/forbiddenriteshc?class=Titan"
            )
            assert any("Refusing to silently" in n for n in hc_rep.notes)
            assert any(
                "Sanctioned boundary" in n and hc_rep.ninja_search_url in n for n in hc_rep.notes
            )
            assert any("no per-ascendancy statistics" in n for n in hc_rep.notes)

            # SSF & HCSSF modes: full mode_ascendancy_share populated + zero SC fallback
            for league_req, expected_mode, expected_slug, expected_total in (
                ("SSF Forbidden Rites", "ssf", "forbiddenritesssf", 9065),
                ("HC SSF Forbidden Rites", "hc_ssf", "forbiddenriteshcssf", 3939),
            ):
                rep = svc.search_builds(league=league_req)
                assert rep.mode == expected_mode
                assert rep.league_matched is False
                assert rep.builds == []
                assert rep.xml_sample_size == 0
                assert rep.live_ladder_total == expected_total
                assert rep.ninja_search_url == f"https://poe.ninja/poe2/builds/{expected_slug}"
                assert len(rep.mode_ascendancy_share) == 2
                assert rep.mode_ascendancy_share[0].name == "Gemling Legionnaire"
                assert any("Sanctioned boundary" in n for n in rep.notes)
    finally:
        client.close()


def test_cli_and_mcp_ninja_search_expose_new_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _make_mock_ninja_http(hc_stats_empty=False)
    try:
        with NinjaBuildsService(
            http_client=client,
            build_store_path=tmp_path / "builds.sqlite",
            cache_dir=tmp_path / "cache",
            auto_sync_index=False,
        ) as svc:
            monkeypatch.setattr(common, "get_ninja_service", lambda: svc)

            # MCP payload
            from poe2brain.mcp import ninja_tools

            mcp_res = ninja_tools.poe2_ninja_search(
                league="HC Forbidden Rites", ascendancy="Titan"
            )
            assert mcp_res["mode"] == "hc_trade"
            assert mcp_res["league_matched"] is False
            assert mcp_res["xml_sample_size"] == 0
            assert mcp_res["live_ladder_total"] == 6537
            assert mcp_res["ninja_search_url"] == (
                "https://poe.ninja/poe2/builds/forbiddenriteshc?class=Titan"
            )
            assert mcp_res["mode_ascendancy_share"][0]["name"] == "Titan"

            # CLI JSON + Rich rendering
            runner = CliRunner()
            res_json = runner.invoke(
                app,
                [
                    "ninja",
                    "search",
                    "--league",
                    "HC Forbidden Rites",
                    "--ascendancy",
                    "Titan",
                    "--json",
                ],
            )
            assert res_json.exit_code == 0, res_json.output
            payload = json.loads(res_json.stdout)
            assert payload["ninja_search_url"] == (
                "https://poe.ninja/poe2/builds/forbiddenriteshc?class=Titan"
            )
            assert payload["xml_sample_size"] == 0
            assert payload["mode_ascendancy_share"][0]["name"] == "Titan"

            res_rich = runner.invoke(
                app,
                ["ninja", "search", "--league", "HC Forbidden Rites", "--ascendancy", "Titan"],
            )
            assert res_rich.exit_code == 0, res_rich.output
            assert "Browse Live:" in res_rich.stdout
            assert "forbiddenriteshc?class=Titan" in res_rich.stdout
            assert "Mode Ladder Share" in res_rich.stdout
            assert "Titan" in res_rich.stdout
    finally:
        client.close()
