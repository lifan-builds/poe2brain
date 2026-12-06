# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for Website-Gap Track 6 fixes: W05b, W07a, W08b, and W10b/c."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import httpx
import pytest

from poe2brain.http import GGGRateLimiter, Poe2HttpClient
from poe2brain.models.builds import BuildStats, QuestRewardStatus, SlotStatWeights, StatWeightEntry
from poe2brain.ninja.fetchers import _league_family_specs
from poe2brain.ninja.service import NinjaBuildsService
from poe2brain.ninja.xml_inspector import inspect_pob2_xml_or_code
from poe2brain.pob.audit import _audit_permanent_campaign_quests
from poe2brain.pob.guide_importers import (
    GuideBuildSpec,
    GuideGemSpec,
    GuideImportError,
    GuideItemSpec,
    GuideSkillGroup,
    encode_pob2_xml_to_code,
    import_guide_url,
    match_guide_url,
    parse_maxroll_planner_payload,
    parse_mobalytics_html_or_json,
    synthesize_pob2_xml,
)
from poe2brain.pob.optimizer import build_trade2_weighted_filter
from poe2brain.pob.service import BuildService

FIXTURE_AMAZON = (
    Path(__file__).resolve().parents[1] / "benchmarks" / "fixtures" / "amazon_ice_shot.xml"
)


# ---------------------------------------------------------------------------
# W05b: Real Trade2 "type": "weight" Weighted Sum Filter + Clickable trade_url
# ---------------------------------------------------------------------------


def test_w05b_build_trade2_weighted_filter_emits_weight_type_asc_and_url() -> None:
    slot_weights = SlotStatWeights(
        equipment_slot="Gloves",
        objective="FullDPS",
        weights=[
            StatWeightEntry(
                stat_id="explicit.stat_210067635",
                stat_label="+#% increased Attack Speed",
                weight=12.5,
                roll_min=8,
                roll_max=16,
                dps_per_unit=1250.0,
                ehp_per_unit=0.0,
            ),
            StatWeightEntry(
                stat_id="explicit.stat_3299347043",
                stat_label="+# to maximum Life",
                weight=2.0,
                roll_min=50,
                roll_max=100,
                dps_per_unit=0.0,
                ehp_per_unit=45.0,
            ),
            StatWeightEntry(
                stat_id="explicit.stat_4220027924",
                stat_label="+#% to Cold Resistance",
                weight=3.0,
                roll_min=20,
                roll_max=40,
                dps_per_unit=0.0,
                ehp_per_unit=60.0,
            ),
        ],
        trade2_weighted_filter={
            "query": {
                "status": {"option": "securable"},
                "filters": {
                    "type_filters": {"filters": {"category": {"option": "armour.gloves"}}},
                    "trade_filters": {"filters": {"price": {"max": 250.0}}},
                },
                "stats": [{"type": "count", "value": {"min": 3}, "filters": []}],
            },
            "sort": {"price": "desc"},
        },
    )

    out = build_trade2_weighted_filter(
        slot_weights, league="Forbidden Rites", securable_only=True
    )
    assert out["sort"] == {"price": "asc"}
    assert out["query"]["status"] == {"option": "securable"}
    assert out["query"]["filters"]["type_filters"]["filters"]["category"] == {
        "option": "armour.gloves"
    }
    assert out["query"]["filters"]["trade_filters"]["filters"]["price"] == {"max": 250.0}

    stats_groups = out["query"]["stats"]
    assert len(stats_groups) == 1
    w_grp = stats_groups[0]
    assert w_grp["type"] == "weight"
    assert w_grp["value"]["min"] > 0
    assert len(w_grp["filters"]) == 3
    w0, w1, w2 = (f["value"]["weight"] for f in w_grp["filters"])
    assert w0 > w2 > w1 > 0
    assert pytest.approx(w0 / w1, rel=1e-2) == 12.5 / 2.0

    trade_url = out["trade_url"]
    assert trade_url.startswith(
        "https://www.pathofexile.com/trade2/search/poe2/Forbidden%20Rites?q="
    )
    qs = parse_qs(urlparse(trade_url).query)
    decoded = json.loads(unquote(qs["q"][0]))
    assert decoded["query"]["stats"][0]["type"] == "weight"
    assert decoded["sort"] == {"price": "asc"}
    assert decoded["query"]["status"] == {"option": "securable"}


def test_w05b_pob_compute_slot_trade_weights_live_bridge(shared_pob_service: BuildService) -> None:
    shared_pob_service.load_build(FIXTURE_AMAZON, slot="w05b_gloves_test")
    try:
        weights = shared_pob_service.compute_slot_trade_weights(
            "Gloves",
            build_slot="w05b_gloves_test",
            metric="FullDPS",
            max_price_exalted=200.0,
            securable_only=True,
        )
        twf = weights.trade2_weighted_filter
        assert twf["sort"] == {"price": "asc"}
        assert twf["query"]["status"] == {"option": "securable"}
        assert twf["query"]["stats"][0]["type"] == "weight"
        assert twf["query"]["stats"][0]["value"]["min"] > 0
        assert all(
            f["value"]["weight"] > 0 for f in twf["query"]["stats"][0]["filters"]
        )
        assert twf["trade_url"].startswith(
            "https://www.pathofexile.com/trade2/search/poe2/Forbidden%20Rites?q="
        )
    finally:
        shared_pob_service.delete_slot("w05b_gloves_test")


# ---------------------------------------------------------------------------
# W07a: Mobalytics & Maxroll Planner URL Import
# ---------------------------------------------------------------------------


def test_w07a_url_matcher_recognizes_mobalytics_and_maxroll() -> None:
    assert match_guide_url("https://mobalytics.gg/poe-2/builds/fubgun-ice-shot-deadeye") == (
        "mobalytics_guide",
        "fubgun-ice-shot-deadeye",
        None,
    )
    assert match_guide_url(
        "https://mobalytics.gg/poe-2/profile/fubgun/builds/ice-shot-amazon?variant=endgame"
    ) == ("mobalytics_guide", "ice-shot-amazon", "endgame")
    assert match_guide_url("https://maxroll.gg/poe2/planner/abc12345#2") == (
        "maxroll_planner",
        "abc12345",
        "2",
    )
    assert match_guide_url(
        "https://maxroll.gg/poe2/build-guides/spark-stormweaver-leveling-guide"
    ) == ("maxroll_guide", "spark-stormweaver-leveling-guide", None)
    assert match_guide_url("https://example.com/random") is None


def test_w07a_mobalytics_next_data_and_apollo_fixture_synthesizes_valid_pob2() -> None:
    next_data = {
        "props": {
            "pageProps": {
                "apolloState": {
                    "ROOT_QUERY": {"build": {"__ref": "Poe2Build:1"}},
                    "Poe2Build:1": {
                        "title": "Fubgun Ice Shot Amazon",
                        "className": "Huntress",
                        "ascendancyName": "Amazon",
                        "level": 94,
                        "buildVariants": [{"__ref": "Poe2BuildVariant:endgame"}],
                    },
                    "Poe2BuildVariant:endgame": {
                        "name": "Endgame Crit",
                        "level": 94,
                        "skillGroups": [
                            {
                                "activeSkill": {"name": "Ice Shot", "level": 20, "quality": 20},
                                "supports": [
                                    {"name": "Martial Tempo"},
                                    {"name": "Primal Armament"},
                                    {"name": "Cold Infusion"},
                                ],
                                "isMain": True,
                            },
                            {
                                "activeSkill": {"name": "Wind Dancer", "level": 20},
                                "supports": [{"name": "Clarity I"}],
                            },
                        ],
                        "equipment": {
                            "weapon1": {
                                "name": "Storm Song",
                                "baseType": "Zealot Bow",
                                "rarity": "RARE",
                                "itemLevel": 82,
                                "explicitMods": [
                                    "170% increased Physical Damage",
                                    "+4 to Level of all Projectile Skills",
                                ],
                            },
                            "amulet": {
                                "name": "Astramentis",
                                "baseType": "Stellar Amulet",
                                "rarity": "UNIQUE",
                                "anoint": "Marked for Sickness",
                                "explicitMods": ["+100 to all Attributes"],
                            },
                        },
                        "passiveTree": {"nodes": [44683, 12345, 54321]},
                    },
                }
            }
        }
    }
    html = (
        "<html><head>"
        f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(next_data)}</script>'
        "</head><body>Mobalytics Guide</body></html>"
    )
    xml_txt, pob_code, build_name, notes = parse_mobalytics_html_or_json(
        html,
        url="https://mobalytics.gg/poe-2/builds/fubgun-ice-shot-amazon",
        slug="fubgun-ice-shot-amazon",
    )
    assert "<PathOfBuilding2>" in xml_txt
    assert pob_code.startswith("eN")
    assert "Endgame" in build_name or "Ice Shot" in build_name
    assert notes

    insp = inspect_pob2_xml_or_code(pob_code)
    assert insp.class_name == "Huntress"
    assert insp.ascendancy_name == "Amazon"
    assert insp.level == 94
    assert insp.main_skill == "Ice Shot"
    assert "Martial Tempo" in insp.main_skill_supports
    assert "Primal Armament" in insp.main_skill_supports
    assert "Astramentis" in insp.unique_items
    assert "Marked for Sickness" in insp.anoints


def test_w07a_build_service_load_build_mobalytics_url_into_pob2(
    shared_pob_service: BuildService,
) -> None:
    next_data = {
        "props": {
            "pageProps": {
                "build": {
                    "title": "Mobalytics Spark Stormweaver",
                    "className": "Sorceress",
                    "ascendancyName": "Stormweaver",
                    "level": 92,
                    "skillGroups": [
                        {
                            "activeSkill": {"name": "Spark", "level": 20, "quality": 20},
                            "supports": [{"name": "Acceleration"}],
                            "isMain": True,
                        }
                    ],
                    "equipment": {},
                    "passiveTree": {"nodes": []},
                }
            }
        }
    }
    html = (
        f'<html><script id="__NEXT_DATA__" type="application/json">'
        f"{json.dumps(next_data)}</script></html>"
    )
    moba_url = "https://mobalytics.gg/poe-2/builds/spark-stormweaver"

    def _handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == moba_url:
            return httpx.Response(200, text=html)
        return httpx.Response(404, text="not found")

    client = Poe2HttpClient(
        rate_limiter=GGGRateLimiter(sleep_sync=lambda _: None),
        sync_transport=httpx.MockTransport(_handler),
    )
    svc = BuildService(bridge=shared_pob_service.bridge, owns_bridge=False, http_client=client)
    try:
        stats = svc.load_build(moba_url, slot="w07a_moba_live")
        assert stats.class_name == "Sorceress"
        assert stats.ascendancy_name == "Stormweaver"
        assert stats.level == 92
        assert stats.main_skill == "Spark"
    finally:
        svc.delete_slot("w07a_moba_live")
        client.close()


def test_w07a_maxroll_planner_json_multi_variant_and_guide_delegation(tmp_path: Path) -> None:
    planner_profile = {
        "id": "ab12cd34",
        "name": "Spark Stormweaver",
        "data": json.dumps(
            {
                "profiles": [
                    {
                        "name": "Leveling Act 3",
                        "class": "Sorceress",
                        "ascendancy": "Stormweaver",
                        "level": 45,
                        "skills": [{"activeSkill": "Spark", "supports": ["Pierce"]}],
                        "nodes": [1111],
                    },
                    {
                        "name": "Endgame Pinnacle",
                        "class": "Sorceress",
                        "ascendancy": "Stormweaver",
                        "level": 96,
                        "skills": [
                            {
                                "activeSkill": {"name": "Spark", "level": 20, "quality": 20},
                                "supports": ["Considerate Casting", "Acceleration", "Arcane Tempo"],
                                "isMain": True,
                            }
                        ],
                        "equipment": [
                            {
                                "slot": "Body Armour",
                                "name": "Morior Invictus",
                                "baseType": "Grand Regalia",
                                "rarity": "UNIQUE",
                                "explicitMods": ["+10% to all Elemental Resistances"],
                            }
                        ],
                        "passiveTree": {"allocated": [2222, 3333, 4444]},
                    },
                ]
            }
        ),
    }

    # Test variant #2 selection directly
    xml_txt, pob_code, title, notes = parse_maxroll_planner_payload(
        planner_profile,
        url="https://maxroll.gg/poe2/planner/ab12cd34#2",
        planner_id="ab12cd34",
        variant_hint="2",
    )
    insp = inspect_pob2_xml_or_code(xml_txt)
    assert insp.class_name == "Sorceress"
    assert insp.ascendancy_name == "Stormweaver"
    assert insp.level == 96
    assert insp.main_skill == "Spark"
    assert "Morior Invictus" in insp.unique_items
    assert title == "Endgame Pinnacle"
    assert notes

    # Test mocked HTTP roundtrip via import_guide_url + NinjaBuildsService.fetch_character
    def _handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if u == "https://planners.maxroll.gg/profiles/poe2/ab12cd34":
            return httpx.Response(200, json=planner_profile)
        if u == "https://maxroll.gg/poe2/build-guides/spark-stormweaver-guide":
            return httpx.Response(
                200,
                text='<html><body><div data-planner-id="ab12cd34"></div></body></html>',
            )
        return httpx.Response(404, text="not found")

    client = Poe2HttpClient(
        rate_limiter=GGGRateLimiter(sleep_sync=lambda _: None),
        sync_transport=httpx.MockTransport(_handler),
    )
    try:
        res_planner = import_guide_url(
            "https://maxroll.gg/poe2/planner/ab12cd34#2", http_client=client
        )
        assert res_planner.source_kind == "maxroll_planner"
        assert res_planner.pob_code == pob_code

        res_guide = import_guide_url(
            "https://maxroll.gg/poe2/build-guides/spark-stormweaver-guide", http_client=client
        )
        assert res_guide.source_kind == "maxroll_planner"
        assert "<PathOfBuilding2>" in res_guide.pob_xml

        with NinjaBuildsService(
            http_client=client,
            cache_dir=tmp_path / "ninja_cache",
            auto_sync_index=False,
        ) as nsvc:
            imp = nsvc.fetch_character("https://maxroll.gg/poe2/planner/ab12cd34#2")
            assert imp.source_kind == "maxroll_planner"
            assert imp.ascendancy_name == "Stormweaver"
            assert imp.level == 96
            assert imp.main_skill == "Spark"
    finally:
        client.close()


def test_w07a_guide_importer_structured_errors_on_gated_or_empty_pages() -> None:
    cf_html = (
        "<html><head><title>Just a moment...</title></head>"
        "<body>/cdn-cgi/challenge-platform</body></html>"
    )
    with pytest.raises(GuideImportError) as exc_cf:
        parse_mobalytics_html_or_json(
            cf_html, url="https://mobalytics.gg/poe-2/builds/test-build"
        )
    assert exc_cf.value.site == "mobalytics"
    assert exc_cf.value.reason == "blocked_or_gated"
    assert exc_cf.value.hint

    with pytest.raises(GuideImportError) as exc_empty:
        parse_mobalytics_html_or_json(
            "<html><body>No embedded build JSON here</body></html>",
            url="https://mobalytics.gg/poe-2/builds/empty-build",
        )
    assert exc_empty.value.reason == "no_build_data"

    with pytest.raises(GuideImportError) as exc_mr:
        parse_maxroll_planner_payload(
            {"id": "missing", "data": "{}"},
            url="https://maxroll.gg/poe2/planner/missing",
            planner_id="missing",
        )
    assert exc_mr.value.site == "maxroll"
    assert exc_mr.value.reason == "no_build_data"


# ---------------------------------------------------------------------------
# W08b: Full Permanent Campaign Quest Audit in pob/audit.py
# ---------------------------------------------------------------------------


def test_w08b_permanent_campaign_quest_audit_checks_spirit_resists_and_passives() -> None:
    def _en_only(en_text: str, _zh_text: str) -> str:
        return en_text

    # Lv 85 build missing Lythara (+40 Spirit -> 60 total), Beira (+10% Cold), and 10 passive points
    incomplete_stats = BuildStats(
        class_name="Huntress",
        ascendancy_name="Amazon",
        level=85,
        spirit_calculated=True,
        spirit_total=60,
        fire_resist=75.0,
        cold_resist=60.0,
        lightning_resist=75.0,
        allocated_nodes=98,
    )
    unselected = [
        QuestRewardStatus(
            key="questAct 1ClearfellBeira",
            act="Act 1",
            area="Clearfell",
            source="Beira",
            kind="fixed",
            selected=False,
            reward="+10% to Cold Resistance",
        )
    ]
    codes, warns = _audit_permanent_campaign_quests(
        sust_stats=incomplete_stats,
        char_info={"passivePointsUsed": 98},
        items=[],
        unselected_quests=unselected,
        unknown_resists=set(),
        loc=_en_only,
    )
    assert "missing_campaign_spirit_quests" in codes
    assert "missing_campaign_resist_quests" in codes
    assert "missing_campaign_passive_points" in codes
    joined = " ".join(warns)
    assert "Lythara" in joined and "King In The Mists" in joined and "Ignagduk" in joined
    assert "Beira" in joined
    assert "98/108" in joined  # Lv 85 -> 84 + 24 = 108 expected

    # Complete Lv 85 build -> zero permanent quest warnings
    complete_stats = BuildStats(
        class_name="Huntress",
        ascendancy_name="Amazon",
        level=85,
        spirit_calculated=True,
        spirit_total=100,
        fire_resist=75.0,
        cold_resist=75.0,
        lightning_resist=75.0,
        allocated_nodes=108,
    )
    ok_codes, ok_warns = _audit_permanent_campaign_quests(
        sust_stats=complete_stats,
        char_info={"passivePointsUsed": 108},
        items=[],
        unselected_quests=[],
        unknown_resists=set(),
        loc=_en_only,
    )
    assert ok_codes == []
    assert ok_warns == []

    # Low-level campaign build (Lv 40 < 65) -> never triggers endgame quest warnings
    campaign_stats = BuildStats(
        class_name="Ranger",
        level=40,
        spirit_calculated=True,
        spirit_total=30,
        allocated_nodes=35,
    )
    low_codes, low_warns = _audit_permanent_campaign_quests(
        sust_stats=campaign_stats,
        char_info={"passivePointsUsed": 35},
        items=[],
        unselected_quests=[],
        unknown_resists=set(),
        loc=_en_only,
    )
    assert low_codes == []
    assert low_warns == []


# ---------------------------------------------------------------------------
# W10b/c: Main-Skill-Scoped Supports, Anoint/Passive Heatmaps, HC/SSF Respect
# ---------------------------------------------------------------------------


def _make_mock_ninja_http() -> Poe2HttpClient:
    def _handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "build-index-state" in url:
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
                                {"class": "Amazon", "percentage": 5.5, "trend": 1}
                            ],
                        },
                        {
                            "leagueName": "HC Forbidden Rites",
                            "leagueUrl": "forbiddenriteshc",
                            "total": 6537,
                            "hardcore": True,
                            "statistics": [
                                {"class": "Titan", "percentage": 18.2, "trend": 0}
                            ],
                        },
                        {
                            "leagueName": "SSF Forbidden Rites",
                            "leagueUrl": "forbiddenritesssf",
                            "total": 9065,
                            "hardcore": False,
                            "statistics": [
                                {"class": "Pathfinder", "percentage": 11.4, "trend": 1}
                            ],
                        },
                        {
                            "leagueName": "HC SSF Forbidden Rites",
                            "leagueUrl": "forbiddenriteshcssf",
                            "total": 3939,
                            "hardcore": True,
                            "statistics": [
                                {"class": "Warbringer", "percentage": 14.0, "trend": 0}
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


def _make_ice_shot_pob_code(
    *,
    anoint: str,
    main_supports: list[str],
    utility_supports: list[str],
) -> str:
    spec = GuideBuildSpec(
        title="IceShotAmazon",
        class_name="Huntress",
        ascendancy_name="Amazon",
        level=95,
        skill_groups=[
            GuideSkillGroup(
                gems=[
                    GuideGemSpec(name="Ice Shot", is_support=False),
                    *[GuideGemSpec(name=s, is_support=True) for s in main_supports],
                ],
                is_main=True,
            ),
            GuideSkillGroup(
                gems=[
                    GuideGemSpec(name="Wind Dancer", is_support=False),
                    *[GuideGemSpec(name=s, is_support=True) for s in utility_supports],
                ],
                is_main=False,
            ),
        ],
        items=[
            GuideItemSpec(
                slot="Amulet",
                name="Solar Amulet",
                base_type="Solar Amulet",
                rarity="RARE",
                anoint=anoint,
            )
        ],
        passive_node_ids=[],
    )
    return encode_pob2_xml_to_code(synthesize_pob2_xml(spec))


def test_w10bc_scoped_supports_heatmaps_and_no_silent_sc_fallback(tmp_path: Path) -> None:
    # Verify hyphenated HC/SSF slugs normalize cleanly
    assert _league_family_specs("hc-forbidden-rites")[0] == "hc_trade"
    assert _league_family_specs("ssf-forbidden-rites")[0] == "ssf"
    assert _league_family_specs("hcssf-forbidden-rites")[0] == "hc_ssf"
    assert _league_family_specs("hc-ssf-forbidden-rites")[0] == "hc_ssf"

    pob1 = _make_ice_shot_pob_code(
        anoint="Marked for Sickness",
        main_supports=["Martial Tempo", "Primal Armament"],
        utility_supports=["Durability", "Overabundance II"],
    )
    pob2 = _make_ice_shot_pob_code(
        anoint="Marked for Sickness",
        main_supports=["Martial Tempo", "Cold Infusion"],
        utility_supports=["Durability", "Prolonged Duration II"],
    )

    client = _make_mock_ninja_http()
    try:
        with NinjaBuildsService(
            http_client=client,
            build_store_path=tmp_path / "builds.sqlite",
            cache_dir=tmp_path / "cache",
            auto_sync_index=False,
        ) as svc:
            # Seed 2 SC Trade Amazon Ice Shot builds (NO HC/SSF builds)
            for idx, (acct, char, code, notables) in enumerate(
                [
                    ("acct-1", "FrostOne", pob1, ["Heart of Ice", "Deadly Force"]),
                    ("acct-2", "FrostTwo", pob2, ["Heart of Ice", "Sniper"]),
                ],
                start=1,
            ):
                svc.build_store.upsert_build(
                    {
                        "account": acct,
                        "character": char,
                        "league": "Forbidden Rites",
                        "mode": "sc_trade",
                        "class_name": "Huntress",
                        "ascendancy_name": "Amazon",
                        "level": 95,
                        "main_skill": "Ice Shot",
                        "active_skills": ["Ice Shot", "Wind Dancer"],
                        "support_gems": [
                            "Martial Tempo",
                            "Durability",
                            "Overabundance II",
                            "Prolonged Duration II",
                        ],
                        "unique_items": ["Headhunter"],
                        "weapon_types": ["Bow", "Quiver"],
                        "keystones": ["Acrobatics"],
                        "ascendancy_notables": ["Critical Strike"],
                        "passive_notables": notables,
                        "anoints": ["Marked for Sickness"],
                        "effective_dps": 1_200_000.0 * idx,
                        "total_ehp": 35_000.0,
                        "life": 2_400.0,
                        "pob_code": code,
                    },
                    league_slug="forbiddenrites",
                    mode="sc_trade",
                )

            # 1. SC search: main-skill-scoped supports (no Durability / Overabundance II pollution!)
            sc_rep = svc.search_builds(
                league="Forbidden Rites", ascendancy="Amazon", skill="Ice Shot"
            )
            assert sc_rep.league_matched is True
            assert sc_rep.sample_size == 2
            assert sc_rep.live_ladder_total == 124084
            assert sc_rep.supports_scope == "queried_skill:Ice Shot"

            supp_names = [f.name for f in sc_rep.top_supports]
            assert "Martial Tempo" in supp_names
            assert "Primal Armament" in supp_names
            assert "Cold Infusion" in supp_names
            assert "Durability" not in supp_names
            assert "Overabundance II" not in supp_names
            assert "Prolonged Duration II" not in supp_names

            # 2. Amulet Anoints % adoption & Passive Tree Heatmap
            assert sc_rep.top_anoints[0].name == "Marked for Sickness"
            assert sc_rep.top_anoints[0].share_pct == 100.0

            pn_map = {f.name: f.share_pct for f in sc_rep.top_passive_nodes}
            assert pn_map["Heart of Ice"] == 100.0
            assert pn_map["Acrobatics"] == 100.0
            assert pn_map["Critical Strike"] == 100.0
            assert pn_map["Deadly Force"] == 50.0

            # 3. HC / SSF / HC SSF: NEVER silently fall back to SC Trade builds!
            for league_req, expected_mode, expected_live in (
                ("HC Forbidden Rites", "hc_trade", 6537),
                ("SSF Forbidden Rites", "ssf", 9065),
                ("HC SSF Forbidden Rites", "hc_ssf", 3939),
                ("hc-forbidden-rites", "hc_trade", 6537),
            ):
                rep = svc.search_builds(league=league_req)
                assert rep.mode == expected_mode
                assert rep.league_matched is False
                assert rep.builds == []
                assert rep.matched_builds == 0
                assert rep.sample_size == 0
                assert rep.live_ladder_total == expected_live
                assert any("Refusing to silently" in n for n in rep.notes)

            # 4. Once an actual HC build is stored in BuildStore, HC search returns ONLY HC builds!
            svc.build_store.upsert_build(
                {
                    "account": "hc-acct-1",
                    "character": "TankyTitan",
                    "league": "HC Forbidden Rites",
                    "mode": "hc_trade",
                    "class_name": "Warrior",
                    "ascendancy_name": "Titan",
                    "level": 97,
                    "main_skill": "Earthshatter",
                    "active_skills": ["Earthshatter"],
                    "support_gems": ["Brutality I"],
                    "unique_items": [],
                    "weapon_types": ["Two Hand Mace"],
                    "keystones": ["Giant's Blood"],
                    "anoints": ["Unbreaking"],
                    "passive_notables": ["Hulking Form"],
                    "effective_dps": 450_000.0,
                    "total_ehp": 95_000.0,
                    "life": 5_200.0,
                },
                league_slug="forbiddenrites",
                mode="hc_trade",
            )
            hc_rep = svc.search_builds(league="HC Forbidden Rites")
            assert hc_rep.league_matched is True
            assert hc_rep.sample_size == 1
            assert hc_rep.live_ladder_total == 6537
            assert len(hc_rep.builds) == 1
            assert hc_rep.builds[0].character == "TankyTitan"
            assert hc_rep.builds[0].mode == "hc_trade"
            assert hc_rep.top_anoints[0].name == "Unbreaking"
    finally:
        client.close()
