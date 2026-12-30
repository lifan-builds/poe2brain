# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
import json
from copy import deepcopy
from unittest.mock import AsyncMock, Mock
from urllib.parse import parse_qs, urlparse

import pytest

from poe2brain.trade.advisor import TradeAdvisor
from poe2brain.trade.link_builder import build_trade_link, build_weighted_sum_trade_query
from poe2brain.trade.ranking import frontier, search_budget
from poe2brain.trade.stat_matcher import build_natural_trade_query
from poe2brain.trade.trade2_client import Trade2Client, TradeSearchResponse
from poe2brain.upgrade_auditor import _build_prefilled_trade_url, _decorate_trade2_query_with_budget


@pytest.mark.parametrize(
    ("category", "kwargs", "metric"),
    [
        ("Bow", {}, "pdps"),
        ("Crossbow", {"min_edps": 100}, "edps"),
        ("Staff", {}, "dps"),
        ("Wand", {"min_dps": 80}, "dps"),
        ("Body Armour", {"min_es": 100}, "es"),
        ("Helmet", {"min_ev": 150}, "ev"),
        ("Gloves", {"min_ar": 80}, "ar"),
    ],
)
def test_under_cap_panel_metrics(category, kwargs, metric):
    result = build_trade_link(
        category=category,
        league="hc standard",
        max_price="12.345ex",
        max_gold_fee=200,
        max_level=70,
        live=False,
        **kwargs,
    )
    body = result.trade2_query
    assert body["sort"] == {metric: "desc"}
    assert "/Hardcore?" in result.trade_url
    assert json.loads(parse_qs(urlparse(result.trade_url).query)["q"][0]) == body
    query = body["query"]
    assert query["status"] == {"option": "securable"}
    filters = query["filters"]
    assert filters["trade_filters"]["filters"] == {"price": {"max": 12.345}, "fee": {"max": 200}}
    assert filters["req_filters"]["filters"]["lvl"] == {"max": 70}
    assert filters["misc_filters"]["filters"]["corrupted"] == {"option": "false"}
    prop = {"ar": "total armour", "ev": "total evasion", "es": "total energy shield"}.get(
        metric, metric
    )
    natural = build_natural_trade_query(
        category=category, max_price_exalted=12.345, stat_constraints=[f"{prop} >= 80"]
    )
    assert natural["sort"] == body["sort"]


@pytest.mark.parametrize(
    "category", ["Ring", "Amulet", "Belt", "Gloves", "Boots", "Quiver", "Helmet"]
)
def test_weighted_slot_defaults(category):
    link = build_trade_link(category=category, max_price="2div", live=False)
    assert link.trade2_query["sort"] == {"statgroup.0": "desc"}
    query = link.trade2_query["query"]
    assert query["filters"]["trade_filters"]["filters"]["price"] == {"option": "divine", "max": 2}
    (group,) = query["stats"]
    assert group["type"] == "weight" and group["value"]["min"] > 0
    assert len(group["filters"]) >= 2
    assert all(f["value"]["weight"] > 0 for f in group["filters"])
    assert build_natural_trade_query(category=category, max_price_exalted=20)["query"]["stats"] == [
        group
    ]


@pytest.mark.parametrize(
    ("name", "metric"),
    [
        ("Icefang Orbit", "explicit.stat_2487305362"),
        ("Bushwhack", "explicit.stat_2250533757"),
        ("Slivertongue", "pdps"),
        ("Foxshade", "ev"),
        ("Snakebite", "explicit.stat_795138349"),
        ("Death Rush", "explicit.stat_803737631"),
    ],
)
def test_synced_variable_roll_only(name, metric):
    link = build_trade_link(unique_name=name, max_price=10, live=False)
    body = link.trade2_query
    assert body["query"]["name"] == name
    if metric.startswith("explicit"):
        assert body["sort"] == {"statgroup.0": "desc"}
        assert body["query"]["stats"][0]["filters"] == [{"id": metric, "value": {"weight": 1}}]
    else:
        assert body["sort"] == {metric: "desc"}
    assert build_natural_trade_query(unique_name=name, max_price_exalted=10) == body


def test_honor_explicit_filters_sorts_and_uncapped_price_defaults():
    for kwargs in ({"max_price": 3, "sort": "price_asc"}, {}):
        assert build_trade_link(category="Ring", live=False, **kwargs).trade2_query["sort"] == {
            "price": "asc"
        }
    assert build_weighted_sum_trade_query(
        "Boots", {"movement speed": 1}, max_price_exalted=1, sort="price_asc"
    )["sort"] == {"price": "asc"}
    with pytest.raises(ValueError, match="positive"):
        build_weighted_sum_trade_query("Ring", {"life": 1}, max_price_exalted=-5)
    with pytest.raises(ValueError, match="Conflicting"):
        build_trade_link(max_price="2div", price_currency="ex", live=False)
    link = build_trade_link(
        category="ring",
        max_price="20ex",
        corrupted=True,
        status="available",
        stats=["life >= 50"],
        weighted_stats={"chaos res": 4},
        min_weight=88,
        live=False,
    )
    group, hard = link.trade2_query["query"]["stats"]
    assert group["value"] == {"min": 88} and group["filters"][0]["value"] == {"weight": 4}
    assert hard["filters"][0]["value"] == {"min": 50}
    assert link.trade2_query["query"]["filters"]["misc_filters"]["filters"]["corrupted"] == {
        "option": "true"
    }


def _offer(lid, price, mods, *, currency="exalted", fee=120, level=55, corrupted=False):
    return {
        "id": lid,
        "item": {
            "rarity": "Rare",
            "baseType": "Iron Ring",
            "explicitMods": mods,
            "corrupted": corrupted,
            "requirements": [{"name": "Level", "values": [[str(level), 0]]}],
        },
        "listing": {
            "price": {"amount": price, "currency": currency},
            "fee": fee,
            "account": {"name": "same-seller"},
        },
    }


def _market(rows):
    market = Trade2Client(http_client=Mock(), economy=Mock())
    market._resolve_currency_rates = Mock(return_value=({"exalted": 1, "divine": 100}, 100))
    market.search = Mock(
        return_value=TradeSearchResponse(
            id="q", trade_url="trade/q", total=len(rows), result=[r["id"] for r in rows]
        )
    )
    market.fetch = Mock(return_value=rows)
    return market


def test_unique_samples_check_price_level_fee_status_and_ties_before_limit():
    def ring(lid, price, score, **kwargs):
        return _offer(lid, price, [f"{score}% increased Magnitude of Poison you inflict"], **kwargs)

    rows = [
        ring("junk", 1, 10),
        ring("worse", 20, 21),
        ring("high", 0.2, 25, currency="divine"),
        ring("same", 14, 25),
        ring("budget", 2, 22),
        ring("whisper", 2, 30, fee=None),
        ring("over", 0.21, 31, currency="divine"),
        ring("level", 1, 30, level=81),
        ring("fee", 1, 30, fee=121),
        ring("corrupt", 1, 30, corrupted=True),
    ]
    market = _market(rows)
    result = build_trade_link(
        unique_name="Icefang Orbit",
        league="Standard",
        max_price=20,
        max_level=80,
        max_gold_fee=120,
        fetch_sample=4,
        trade2_client=market,
    )
    assert market.search.call_args.kwargs["sort"] == {"stat.explicit.stat_2487305362": "desc"}
    assert market.search.call_args.kwargs["league"] == "Standard"
    winners = result.sample_listings
    assert [r.listing_id for r in winners] == ["same", "high", "budget", "worse"]
    assert [r.pareto_optimal for r in winners] == [True, False, True, False]
    assert winners[2].best_value and winners[2].score_per_exalted == 11
    assert winners[0].attribute_score == 25 and winners[0].gold_fee == 120
    assert winners[1].price_exalted == 20
    div = build_trade_link(
        unique_name="Icefang Orbit", max_price="0.2d", trade2_client=market, fetch_sample=4
    )
    assert [r.listing_id for r in div.sample_listings] == ["high"]


def test_trade_only_ranking_keeps_distinct_same_seller_upgrades_and_pricing_baseline():
    rows = [
        _offer("cheap", 1, ["+20 to maximum Life"]),
        _offer("value", 2, ["+80 to maximum Life", "+30% to Fire Resistance"]),
        _offer("dominated", 10, ["+70 to maximum Life"]),
        _offer("best", 20, ["+90 to maximum Life", "+15% to all Elemental Resistances"]),
    ]
    market = _market(rows)
    report = TradeAdvisor(trade2=market).find_trade_candidates(
        league="Standard", slot_or_category="Ring", max_price_exalted=20, limit=3
    )
    assert report.distribution.count_deduplicated == 1
    assert report.distribution.min_exalted == 1
    assert [r.listing_id for r in report.listings] == ["best", "value", "dominated"]
    assert [r.attribute_score for r in report.listings] == [180, 140, 70]
    assert [r.pareto_optimal for r in report.listings] == [True, True, False]
    assert report.listings[1].best_value


def test_sparse_public_count_widens_generated_floors_only():
    payload = build_natural_trade_query(
        category="Boots",
        max_price_exalted=15,
        stat_constraints=["movement speed >= 20", "life >= 60"],
    )
    original = deepcopy(payload)
    market = _market([])
    market.search.side_effect = [
        TradeSearchResponse(id="sparse", total=1, result=["a"], trade_url="s"),
        TradeSearchResponse(id="wide", total=5, result=["a", "b"], trade_url="w"),
    ]
    page, used = search_budget(market, payload, league="Standard", securable_only=True)
    assert page.id == "wide" and payload == original
    first = market.search.call_args_list[0].args[0]
    assert used["query"]["filters"] == first["query"]["filters"] == original["query"]["filters"]
    assert used["query"]["stats"][1:] == original["query"]["stats"][1:]
    assert used["query"]["stats"][0]["type"] == "count"
    assert (
        used["query"]["stats"][0]["filters"][0]["value"]["min"]
        < first["query"]["stats"][0]["filters"][0]["value"]["min"]
    )
    assert market.search.call_count == 2


def test_sparse_search_finds_balanced_rolls_and_still_enforces_explicit_sum():
    market = _market(
        [
            _offer("balanced", 2, ["+42 to maximum Life", "+20% to Fire Resistance"]),
            _offer("below", 1, ["+40 to maximum Life", "+19% to Fire Resistance"]),
        ]
    )
    market.search.side_effect = [
        TradeSearchResponse(id="empty", total=0, result=[], trade_url="s"),
        market.search.return_value,
    ]
    result = build_trade_link(
        category="ring",
        max_price=5,
        weighted_stats={"total life": 1, "total res": 2},
        min_weight=80,
        trade2_client=market,
        fetch_sample=2,
    )
    assert [
        [f["value"]["min"] for f in call.args[0]["query"]["stats"][0]["filters"]]
        for call in market.search.call_args_list
    ] == [[80, 40], [40, 20]]
    assert [r.listing_id for r in result.sample_listings] == ["balanced"]
    assert result.sample_listings[0].attribute_score == 82


def test_pareto_frontier_handles_tied_asks_and_scores():
    assert frontier(
        [("a", 10, 2), ("b", 10, 2), ("c", 10, 3), ("d", 9, 2), ("e", 11, 4), ("f", 7, 1)]
    ) == {"a", "b", "e", "f"}


def test_auditor_preserves_long_weighted_url_without_nesting_or_rounding_cap():
    original = build_weighted_sum_trade_query("Ring", {"life": 1})
    original["query"]["stats"][0]["filters"] *= 32
    query = _decorate_trade2_query_with_budget(
        original, slot_budget_divine=0.25, divine_exalted=101, character_level=83
    )
    url = _build_prefilled_trade_url("Standard", query)
    assert query["sort"] == {"statgroup.0": "desc"} and "trade_url" not in query
    assert json.loads(parse_qs(urlparse(url).query)["q"][0]) == query
    assert query["query"]["filters"]["trade_filters"]["filters"]["price"] == {"max": 25.25}


def test_capped_preset_softens_life_and_resists_without_loosening_user_requirements():
    link = build_trade_link(
        preset="tri_res_life", category="ring", stats=["chaos res >= 15"], max_price=20, live=False
    )
    soft, hard = link.trade2_query["query"]["stats"]
    assert soft["type"] == "weight" and soft["value"] == {"min": 120}
    assert {f["id"] for f in soft["filters"]} == {
        "pseudo.pseudo_total_life",
        "pseudo.pseudo_total_resistance",
    }
    assert hard["type"] == "and" and len(hard["filters"]) == 1
    assert hard["filters"][0]["value"] == {"min": 15}
    strict = build_trade_link(preset="tri_res_life", live=False)
    assert len(strict.trade2_query["query"]["stats"][0]["filters"]) == 2


@pytest.mark.parametrize(
    ("base", "panel"),
    [
        ("Vile Robe", "es"),
        ("Vaal Cuirass", "ar"),
        ("Quilted Vest", "ev"),
    ],
)
def test_single_defence_base_infers_panel_from_bundle(base, panel):
    result = build_trade_link(base_type=base, max_price=50, live=False)
    assert result.trade2_query["sort"] == {panel: "desc"}


def test_direct_api_bow_rechecks_listing_league_and_breaks_ties_by_ask():
    rows = []
    for lid, score, price in (
        ("cheap", 112, 1),
        ("high", 512, 9),
        ("best", 512, 7),
        ("elsewhere", 650, 8),
        ("over", 680, 15),
    ):
        row = _offer(lid, price, [])
        row["item"].update(
            extended={"pdps": score}, league="Hardcore" if lid != "elsewhere" else "Standard"
        )
        rows.append(row)
    market = _market(rows)
    result = market.price_check(
        {
            "filters": {
                "trade_filters": {"filters": {"price": {"max": 10}}},
                "type_filters": {"filters": {"category": {"option": "weapon.bow"}}},
            },
        },
        league="hc standard",
        limit=2,
    )
    assert market.search.call_args.args[0]["sort"] == {"pdps": "desc"}
    assert result.league == "Hardcore"
    assert [r.listing_id for r in result.listings] == ["best", "high"]
    assert result.listings[0].attribute_score == 512


def test_spell_requirements_and_mixed_resistances_rank_by_actual_mods():
    staff = build_trade_link(
        category="staff", stats=["spell skills >= 3"], max_price=15, live=False
    )
    assert staff.trade2_query["query"]["stats"][0]["filters"][0]["id"] == "explicit.stat_124131830"
    market = _market(
        [
            _offer("a", 10, ["+40% to Fire and Cold Resistances"]),
            _offer("b", 3, ["+45 to maximum Life"]),
        ]
    )
    report = TradeAdvisor(trade2=market).find_trade_candidates(
        slot_or_category="Ring",
        max_price_exalted=10,
    )
    assert report.listings[0].attribute_score == 160


def test_prebuilt_advisor_query_clamps_cap_without_mutating_caller():
    payload = build_natural_trade_query(category="Bow", max_price_exalted=100)
    orig = deepcopy(payload)
    market = _market([_offer("over", 12, [])])
    result = TradeAdvisor(trade2=market).find_trade_candidates(
        stat_filters_or_weights=payload,
        max_price_exalted=8,
    )
    assert payload == orig
    assert market.search.call_args.args[0]["query"]["filters"]["trade_filters"]["filters"][
        "price"
    ] == {"max": 8}
    assert not result.listings


async def test_public_search_and_asearch_accept_prefilled_weighted_links():
    payload = build_natural_trade_query(category="ring", max_price_exalted=15)
    original = deepcopy(payload)
    http = Mock()
    http.post_json.return_value = {"id": "public", "total": 0}
    http.apost_json = AsyncMock(return_value=http.post_json.return_value)
    trade = Trade2Client(http_client=http)
    trade.search(payload)
    await trade.asearch(payload)
    posted = http.post_json.call_args.kwargs["json_body"]
    assert posted == http.apost_json.call_args.kwargs["json_body"]
    assert payload == original
    assert posted["query"]["stats"][0]["type"] == "count"
    assert posted["sort"] == {"stat.pseudo.pseudo_total_life": "desc"}
    assert posted["query"]["filters"] == original["query"]["filters"]
    assert posted["query"]["status"] == {"option": "securable"}


@pytest.mark.parametrize("sort", [None, "price_asc"])
def test_custom_weights_uncapped_penalties_bounds_and_unknown_scores(sort):
    rows = [
        _offer("low", 1, ["+30 to maximum Life", "+15 to maximum Mana"]),
        _offer("cheap", 2, ["+40 to maximum Life", "+20 to Strength and Dexterity"]),
        _offer("best", 4, ["+60 to maximum Life", "+10 to all Attributes"]),
        _offer("high", 5, ["+100 to maximum Life"]),
        _offer("unknown", 1, ["unresolved mod"]),
    ]
    market = _market(rows)
    result = build_trade_link(
        category="ring",
        weighted_stats=["life:1.5", "total strength:1", "total mana:-1"],
        min_weight=50,
        max_weight=110,
        sort=sort,
        trade2_client=market,
        fetch_sample=2,
    )
    public = market.search.call_args.args[0]
    assert public["query"]["stats"][0]["type"] == "count"
    assert len(public["query"]["stats"][0]["filters"]) == 2
    assert result.trade2_query["query"]["stats"][0]["type"] == "weight"
    assert result.trade_url.endswith("/q")
    assert json.loads(parse_qs(urlparse(result.prefilled_url).query)["q"][0]) == result.trade2_query
    assert any("prefilled_url" in w and "trade_url" in w for w in result.warnings)
    assert [r.attribute_score for r in result.sample_listings] == ([80, 100] if sort else [100, 80])
    assert next(r for r in result.sample_listings if r.best_value).listing_id == "cheap"


def test_public_four_group_sample_enforces_min_weight_even_without_count_space():
    market = _market(
        [
            _offer("below", 1, ["+45 to maximum Life", "+20% to Cold Resistance"]),
            _offer("above", 4, ["+50 to maximum Life", "+15% to all Elemental Resistances"]),
        ]
    )
    result = build_trade_link(
        category="ring",
        stats=["life:40"],
        any_stats=["cold res:10", "all ele res:10"],
        exclude_stats=["light radius"],
        weighted_stats=["total res:2"],
        min_weight=80,
        max_price=10,
        trade2_client=market,
        fetch_sample=2,
    )
    assert result.verified
    public = market.search.call_args.args[0]
    assert [g["type"] for g in public["query"]["stats"]] == ["and", "count", "not"]
    assert [r.listing_id for r in result.sample_listings] == ["above"]
    assert result.sample_listings[0].attribute_score == 90


def test_route_quote_requires_instant_buy_and_both_sums(monkeypatch):
    from poe2brain.mcp import common
    from poe2brain.mcp.crafting_tools import compare_craft_routes

    def ring(lid, price, life, res, fee=10):
        return _offer(
            lid, price, [f"+{life} to maximum Life", f"+{res}% to Fire Resistance"], fee=fee
        )

    rows = [ring("whisper", 10, 90, 40, None), ring("low", 30, 90, 15), ring("good", 120, 70, 35)]
    market = _market(rows)
    monkeypatch.setattr(common, "get_trade2_client", lambda: market)
    search = dict(
        category="ring",
        weight_groups=[
            {"stats": {"total life": 1}, "min": 50},
            {"stats": {"total res": 2}, "min": 60},
        ],
        status="available",
    )
    with pytest.raises(ValueError, match="offline"):
        compare_craft_routes(league="Standard", finished_search=search, offline_prices=True)
    with pytest.raises(ValueError, match="Softcore"):
        compare_craft_routes(league="HC", finished_search=search)
    market.search.assert_not_called()
    result = compare_craft_routes(league="Standard", finished_search=search)
    assert result["finished_ex"] == 120
    assert result["finished_sample"]["listing_id"] == "good"
    assert market.search.call_args.args[0]["query"]["status"]["option"] == "securable"
    weighted = build_trade_link(
        category="ring", weight_groups=search["weight_groups"], live=False
    )
    report = market.price_check(weighted.trade2_query, league="Standard")
    assert report.distribution.securable_min_exalted == 120
    market.fetch.return_value = rows[:2]
    result = compare_craft_routes(league="Standard", finished_search=search)
    assert result["finished_ex"] is result["winner"] is None


def test_own_listing_is_left_out_of_a_search_with_two_sums():
    def ring(lid, price, life, res, account="seller#1"):
        offer = _offer(lid, price, [f"+{life} to maximum Life", f"+{res}% to Fire Resistance"])
        offer["listing"]["account"]["name"] = account
        return offer

    rows = [ring("own", 5, 95, 45, "PlayerOne#4242"), ring("low", 30, 90, 15)]
    rows += [ring("good", 120, 70, 35)]
    link = build_trade_link(
        category="ring",
        weight_groups=[
            {"stats": {"total life": 1}, "min": 50},
            {"stats": {"total res": 2}, "min": 60},
        ],
        live=False,
    )
    report = _market(rows).price_check(
        link.trade2_query, league="Standard", exclude_accounts=["PlayerOne#4242"]
    )
    assert [row.listing_id for row in report.own_listings] == ["own"]
    assert [row.listing_id for row in report.listings] == ["good"]
    assert report.distribution.securable_min_exalted == 120
    assert report.price_range_high_exalted == 120
