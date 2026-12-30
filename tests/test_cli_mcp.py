# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.mcp import common, filter_tools, knowledge_tools, trade_tools


def test_mature_filter_branch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = common.get_neversink_adapter()
    upstream = (
        'Show\n\tBaseType == "Divine Orb" "Fist of Kalguur"\n'
        "\tSetTextColor 11 22 33\n\tPlayAlertSound 4 173\n"
    )
    monkeypatch.setattr(adapter, "fetch_neversink_text", lambda strictness: upstream)
    monkeypatch.setattr(
        adapter.generator, "collect_market_prices", lambda **kwargs: pytest.fail("Fetched prices")
    )
    out = tmp_path / "mine.filter"
    run = CliRunner().invoke(
        app, ["filter", "restyle", "semi_strict", "--base-only", "--out", str(out), "--json"]
    )
    assert run.exit_code == 0, run.stdout
    result = json.loads(run.stdout)
    assert result["validation"]["valid"]
    assert result["injected_override_blocks"] == 0
    assert result["sound_pack"] is None
    assert result["healed_basetypes"] == ["Fist of Kalguur"]
    assert "filter_text" not in result
    assert result["out_path"] == str(out)
    assert result["filter_bytes"] > 0
    assert result["line_count"] > 0
    written = out.read_text(encoding="utf-8")
    assert "Copyright (c) 2026 NeverSink" in written
    assert "SetTextColor 11 22 33" in written
    assert "PlayAlertSound 4 173" in written
    out2 = tmp_path / "mine_inc.filter"
    run_inc = CliRunner().invoke(
        app,
        [
            "filter",
            "restyle",
            str(out),
            "--base-only",
            "--out",
            str(out2),
            "--include-text",
            "--json",
        ],
    )
    assert run_inc.exit_code == 0, run_inc.stdout
    assert json.loads(run_inc.stdout)["filter_text"] == written
    branch = filter_tools.poe2_filter_restyle(source=str(out), base_only=True)
    assert branch["filter_text"] == written
    source = branch["filter_text"] + 'Import "addon.filter" Optional\nHide\n\tBaseType == "Gold"\n'
    recolored = filter_tools.poe2_filter_restyle(
        source=source, base_only=True, theme="cyberpunk_neon"
    )
    assert "SetTextColor 11 22 33" not in recolored["filter_text"]
    assert "PlayAlertSound 4 173" in recolored["filter_text"]
    assert (
        recolored["filter_text"].index('BaseType == "Divine Orb"')
        < recolored["filter_text"].index('Import "addon.filter" Optional')
        < recolored["filter_text"].index('BaseType == "Gold"')
    )
    unsupported = filter_tools.poe2_filter_restyle(
        source='Show\n\tBaseType == "神圣石"\n', base_only=True, out_path=str(out)
    )
    assert not unsupported["ok"]
    assert out.read_text(encoding="utf-8") == written


def test_cli_wiki_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    runner = CliRunner()

    s_res = runner.invoke(app, ["wiki", "search", "Deflection", "--limit", "5", "--json"])
    assert s_res.exit_code == 0
    assert json.loads(s_res.stdout)["count"] >= 1

    m_res = runner.invoke(app, ["wiki", "mechanic", "Chaos vs Energy Shield", "--json"])
    assert m_res.exit_code == 0
    assert len(json.loads(m_res.stdout)["facts"]) >= 1

    g_res = runner.invoke(app, ["wiki", "gem", "Grim Feast", "--json"])
    assert g_res.exit_code == 0
    assert json.loads(g_res.stdout)["name"] == "Grim Feast"

    b_res = runner.invoke(app, ["wiki", "base", "Expert Hexer's Robe", "--ilvl", "82", "--json"])
    assert b_res.exit_code == 0
    assert json.loads(b_res.stdout).get("warning")

    a_res = runner.invoke(app, ["wiki", "augment", "Iron Rune", "--json"])
    assert a_res.exit_code == 0
    assert len(json.loads(a_res.stdout)["augments"]) >= 1

    rf_res = runner.invoke(app, ["wiki", "runeforge", "Ward", "--limit", "5", "--json"])
    assert rf_res.exit_code == 0
    assert json.loads(rf_res.stdout)["count"] >= 1

    asc_list_res = runner.invoke(app, ["wiki", "ascendancy", "--json"])
    assert asc_list_res.exit_code == 0
    asc_list = json.loads(asc_list_res.stdout)
    assert asc_list["class_count"] == 10
    assert asc_list["count"] == 27

    gemling_res = runner.invoke(app, ["wiki", "ascendancy", "Gemling Legionnaire", "--json"])
    assert gemling_res.exit_code == 0
    assert json.loads(gemling_res.stdout)["primary"]["name"] == "Gemling Legionnaire"

    necro_res = runner.invoke(app, ["wiki", "ascendancy", "Necromancer", "--json"])
    assert necro_res.exit_code == 1
    assert "Traceback" not in necro_res.stdout
    necro_err = json.loads(necro_res.stdout)
    assert necro_err["ok"] is False
    assert necro_err["error_type"] == "LookupError"

    sample_ws = (
        "Item Class: Waystones\nRarity: Rare\nDoomed Trail\nWaystone (Tier 15)\n--------\n"
        "Waystone Tier: 15\nRevives Available: 0 (augmented)\n"
        "Waystone Drop Chance: +185% (augmented)\n--------\n"
        "Players have 36% less Recovery Rate of Life and Energy Shield\n"
        "Area has patches of Mana Siphoning Ground\n"
    )
    rx_res = runner.invoke(
        app,
        [
            "wiki",
            "regex",
            "--archetype",
            "ci,archmage_mom,crit",
            "--min-waystone-drop",
            "150",
            "--min-pack-size",
            "20",
            "--test-item",
            sample_ws,
            "--json",
        ],
    )
    assert rx_res.exit_code == 0, rx_res.stdout
    rx_data = json.loads(rx_res.stdout)
    assert rx_data["within_client_limit"] is True
    assert rx_data["char_length"] <= 250
    assert rx_data["test_results"][0]["matched"] is False


def test_cli_meta_and_arbitrage_commands_mocked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    from poe2brain.http import GGGRateLimiter, Poe2HttpClient
    from poe2brain.knowledge import MetaService
    from poe2brain.trade import ArbitrageScanner, EconomyService, Trade2Client

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/build-index-state"):
            return httpx.Response(
                200,
                json={
                    "leagueBuilds": [
                        {
                            "leagueName": "Forbidden Rites",
                            "leagueUrl": "forbidden-rites",
                            "total": 1000,
                            "status": 0,
                            "statistics": [
                                {"class": "Gemling Legionnaire", "count": 320, "trend": 1},
                                {"class": "Martial Artist", "count": 120, "trend": 1},
                                {"class": "Disciple of Varashta", "count": 90, "trend": 1},
                            ],
                        }
                    ]
                },
            )
        if "/api/ladders" in path:
            return httpx.Response(404, json={"error": "not found"})
        if path.endswith("/ReferenceCurrencies"):
            return httpx.Response(
                200,
                json=[
                    {"ApiId": "exalted", "Text": "Exalted Orb", "CurrentPrice": 1.0},
                    {"ApiId": "chaos", "Text": "Chaos Orb", "CurrentPrice": 36.0},
                    {"ApiId": "divine", "Text": "Divine Orb", "CurrentPrice": 450.0},
                ],
            )
        if path.endswith("/Items"):
            return httpx.Response(
                200,
                json=[
                    {
                        "ItemId": 1,
                        "ApiId": "divine",
                        "Text": "Divine Orb",
                        "CategoryApiId": "currency",
                        "CurrentPrice": 450.0,
                    },
                    {
                        "ItemId": 2,
                        "ApiId": "chaos",
                        "Text": "Chaos Orb",
                        "CategoryApiId": "currency",
                        "CurrentPrice": 36.0,
                    },
                    {
                        "ItemId": 3,
                        "ApiId": "origin-spark",
                        "Text": "Origin Spark",
                        "CategoryApiId": "fragments",
                        "CurrentPrice": 1800.0,
                    },
                    {
                        "ItemId": 4,
                        "ApiId": "origin-cradle",
                        "Text": "Origin Cradle",
                        "CategoryApiId": "fragments",
                        "CurrentPrice": 2000.0,
                    },
                    {
                        "ItemId": 5,
                        "ApiId": "origin-core",
                        "Text": "Origin Core",
                        "CategoryApiId": "fragments",
                        "CurrentPrice": 4600.0,
                    },
                ],
            )
        if path.endswith("/economy/exchange/current/overview"):
            extype = request.url.params.get("type", "Currency")
            if extype == "Fragments":
                return httpx.Response(
                    200,
                    json={
                        "core": {
                            "primary": "divine",
                            "secondary": "chaos",
                            "rates": {"exalted": 450.0, "chaos": 12.5},
                            "items": [],
                        },
                        "items": [
                            {"id": "origin-spark", "name": "Origin Spark"},
                            {"id": "origin-cradle", "name": "Origin Cradle"},
                            {"id": "origin-core", "name": "Origin Core"},
                        ],
                        "lines": [
                            {
                                "id": "origin-spark",
                                "primaryValue": 4.0,
                                "volumePrimaryValue": 80.0,
                            },
                            {
                                "id": "origin-cradle",
                                "primaryValue": 4.4,
                                "volumePrimaryValue": 85.0,
                            },
                            {
                                "id": "origin-core",
                                "primaryValue": 10.2,
                                "volumePrimaryValue": 120.0,
                            },
                        ],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "core": {
                        "primary": "divine",
                        "secondary": "chaos",
                        "rates": {"exalted": 450.0, "chaos": 12.5},
                        "items": [],
                    },
                    "items": [],
                    "lines": [],
                },
            )
        return httpx.Response(200, json={"result": []})

    limiter = GGGRateLimiter(safety_buffer=0.0, sleep_sync=lambda _: None)
    http_client = Poe2HttpClient(rate_limiter=limiter, sync_transport=httpx.MockTransport(handler))
    econ = EconomyService(http_client=http_client, cache_dir=tmp_path / "http_mock")
    t2 = Trade2Client(http_client=http_client, economy=econ, cache_dir=tmp_path / "http_mock")
    meta_svc = MetaService(
        http_client=http_client,
        economy_service=econ,
        cache_dir=tmp_path / "http_mock",
    )
    arb_scanner = ArbitrageScanner(
        economy=econ,
        trade2=t2,
        db=common.get_knowledge_service().db,
    )
    monkeypatch.setattr(common, "_META_SVC", meta_svc)
    monkeypatch.setattr(common, "_ARBITRAGE_SCANNER", arb_scanner)

    runner = CliRunner()
    meta_res = runner.invoke(app, ["wiki", "meta", "--no-economy", "--json"])
    assert meta_res.exit_code == 0, meta_res.stdout
    meta_data = json.loads(meta_res.stdout)
    assert meta_data["ascendancy_rankings"][0]["ascendancy_name"] == "Gemling Legionnaire"
    assert len(meta_data["ascendancy_rankings"]) == 27

    arb_res = runner.invoke(
        app,
        ["econ", "arbitrage", "--no-live-books", "--min-volume-divine", "2.0", "--json"],
    )
    assert arb_res.exit_code == 0, arb_res.stdout
    arb_data = json.loads(arb_res.stdout)
    assert len(arb_data["opportunities"]) >= 1
    assert arb_data["opportunities"][0]["profit_ex_per_10k_gold"] > 0
    assert len(arb_data["trap_warnings"]) >= 3


def test_cli_translate_entity_and_srt(tmp_path: Path) -> None:
    runner = CliRunner()
    res = runner.invoke(app, ["translate", "鹰隼雕像", "--to", "en,zh-TW", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["mode"] == "entity"
    assert data["translations"]["en"] == "Hawk Idol"
    assert data["translations"]["zh-TW"]

    srt = tmp_path / "sample.srt"
    srt.write_text(
        "1\n00:00:01,000 --> 00:00:03,000\n流放之路2用神圣石买鹰隼雕像\n",
        encoding="utf-8",
    )
    out_srt = tmp_path / "out.srt"
    res2 = runner.invoke(
        app,
        [
            "translate",
            "--file",
            str(srt),
            "--from",
            "zh-CN",
            "--to",
            "zh-TW",
            "--output",
            str(out_srt),
            "--json",
        ],
    )
    assert res2.exit_code == 0, res2.output
    written = out_srt.read_text(encoding="utf-8")
    assert "00:00:01,000 --> 00:00:03,000" in written
    assert "流亡黯道" in written or "神聖石" in written


def test_cli_and_mcp_preserve_unpriced_currency(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from poe2brain.trade.economy import EconomyService
    from poe2brain.trade.economy_sources import _build_league_snapshot

    query = "Orb of Transmutation"
    snap = _build_league_snapshot(
        league=DEFAULT_LEAGUE,
        fetched_at=100,
        scout_refs=[],
        scout_items=[
            {"ApiId": "transmute", "Text": query},
            {
                "ApiId": "greater-orb-of-transmutation",
                "Text": f"Greater {query}",
                "CurrentPrice": 8,
            },
        ],
        ninja_payloads={},
    )
    with EconomyService(cache_dir=tmp_path, now_fn=lambda: 100) as econ:
        econ._snapshots[DEFAULT_LEAGUE] = snap
        monkeypatch.setattr(common, "get_economy_service", lambda: econ)
        assert econ.get_price(query) is None
        assert econ.search_prices(query)[0].exalted == 8
        cli = CliRunner().invoke(app, ["econ", "price", query, "--json"])
        assert cli.exit_code == 1
        for result in (
            json.loads(cli.stdout),
            trade_tools.poe2_market_economy(query=query, mode="quote"),
        ):
            assert result["error_type"] == "KeyError"
            assert query in result["error"]
            assert "exalted" not in result


@pytest.mark.parametrize(
    ("term", "en", "zh"),
    [
        ("冰喷", "Permafrost Bolts", "永冻弩箭"),
        ("电喷", "Galvanic Rounds", "电能弹药"),
        ("地炼", "Gemling Legionnaire", "古灵使徒斗士"),
        ("冰射", "Ice Shot", "冰霜射击"),
        ("电箭", "Lightning Arrow", "闪电箭矢"),
        ("毒雨", "Toxic Rain", "腐蚀毒雨"),
        ("旋风", "Cyclone", "旋风斩"),
        ("大锤", "Hammer of the Gods", "诸天之锤"),
        ("地震", "Tremors", "地震"),
    ],
)
def test_community_alias_translation_and_knowledge(term: str, en: str, zh: str) -> None:
    from poe2brain.i18n import translate_zh_query

    res = CliRunner().invoke(app, ["translate", term, "--to", "en,zh-CN", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["mode"] == "community_alias"
    assert data["translations"] == {"en": en, "zh-CN": zh}
    assert translate_zh_query(term) == en
    hits = knowledge_tools.poe2_search_knowledge(term)["results"]
    assert hits[0]["title"] == en
    assert len(hits) == len(data["entities"])
    for hit, entity in zip(hits, data["entities"], strict=True):
        assert hit["kind"] == entity["kind"]
        assert hit["title"] == entity["en"]
        assert hit["metadata"]["locales"]["zh-CN"] == entity["zh"]
        assert hit["metadata"]["community_alias"] == term
        assert hit["metadata"]["archetype_note"] == data["note"]


def test_community_alias_batch_and_category_filters() -> None:
    batch = knowledge_tools.poe2_search_knowledge(queries=["电喷", "地炼", "毒雨"], limit=6)
    lightning, ground, toxic = batch["queries"]
    assert [r["title"] for r in lightning["results"]] == ["Galvanic Rounds", "Stormblast Bolts"]
    assert [r["title"] for r in ground["results"]] == [
        "Gemling Legionnaire",
        "Oil Grenade",
        "Flameblast",
        "Cast on Elemental Ailment",
        "Virtuous Barrier",
        "Tornado",
    ]
    assert toxic["results"][0]["kind"] == "granted_skill"
    assert knowledge_tools.poe2_search_knowledge("毒雨", category="skill")["count"] == 1
    assert knowledge_tools.poe2_search_knowledge("毒雨", category="gem")["count"] == 0
    gems = knowledge_tools.poe2_search_knowledge("地炼", category="gem", limit=1)
    assert [r["title"] for r in gems["results"]] == ["Oil Grenade"]
    assert knowledge_tools.poe2_search_knowledge("冰喷", category="unique")["count"] == 0


def test_cli_tablet_plan_respects_regex_limit() -> None:
    res = CliRunner().invoke(app, ["wiki", "tablet", "--max-chars", "80", "--json"])
    assert res.exit_code == 0, res.output
    plan = json.loads(res.stdout)
    assert plan["stash_regex"]["max_chars"] == 80
    assert all(slot["slot_regex"]["max_chars"] == 80 for slot in plan["slots"])
