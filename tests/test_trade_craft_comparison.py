# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from types import SimpleNamespace

import pytest

from poe2brain.config import CURRENT_LEAGUE
from poe2brain.crafting.pool import ModPoolEngine
from poe2brain.crafting.profit_pricing import MarketQuerySpec, resolve_market_quote
from poe2brain.models.trade import TradeListing
from poe2brain.trade.ee2_bundle import get_default_bundle
from poe2brain.trade.link_builder import build_trade_link
from poe2brain.trade.ranking import public_budget_body, rank_listings
from poe2brain.trade.trade2_client import parse_fetch_item, summarize_price_check
from poe2brain.trade.upgrade_queries import compare_unfinished_upgrades


def ask(price, instant=True):
    return TradeListing(
        listing_id=str(price),
        account_name=str(price),
        base_type="Gold Ring",
        price_exalted=price,
        price_amount=price,
        price_currency="exalted",
        fee=10 if instant else None,
        sale_type="securable" if instant else "whisper",
    )


def test_mixed_price_sample():
    mixed = summarize_price_check([ask(10, False), ask(120)])
    client = SimpleNamespace(price_check=lambda *args, **kwargs: mixed)
    quote, _ = resolve_market_quote(
        MarketQuerySpec(base_type="Gold Ring"),
        economy=None,
        trade2_instance=client,
        get_trade2=lambda: client,
        bundle=get_default_bundle(),
        league=CURRENT_LEAGUE,
        allow_live_trade2=True,
        live_trade_calls_made=0,
        max_trade_queries=1,
        trade_delay_seconds=0,
        trade_cache_ttl_seconds=0,
        is_exit=False,
    )
    assert quote.selected_price_ex == quote.securable_median_ex == 120


@pytest.mark.parametrize(
    "only,offers,expected",
    [
        (True, [ask(10, False), ask(120)], 120),
        (True, [ask(10, False)], None),
        (False, [ask(10, False), ask(120)], 10),
    ],
)
def test_finished_floor(only, offers, expected):
    comparison = compare_unfinished_upgrades(
        None,
        ("sample", {"query": {"stats": []}}),
        None,
        offers,
        league=CURRENT_LEAGUE,
        securable_only=only,
        max_price=None,
        level=None,
    )
    assert comparison["complete_min_exalted"] == expected


def test_physical_slots():
    item = parse_fetch_item(
        {
            "baseType": "Expert Dualstring Bow",
            "ilvl": 82,
            "sockets": [{"type": "rune"}, {"type": "augment"}],
            "socketedItems": [{"socket": 1, "typeLine": "Iron Rune"}],
            "runeMods": ["20% increased Physical Damage"],
            "implicitMods": ["+10 to Dexterity"],
            "fracturedMods": ["Adds 10 to 20 Physical Damage"],
            "craftedMods": ["+20 to Dexterity"],
            "explicitMods": ["10% increased Attack Speed"],
        }
    )
    with ModPoolEngine() as engine:
        state = engine.parse_state_from_item(item)
        assert (state.prefix_count, state.suffix_count) == (1, 2)
        assert state.has_fractured
        assert state.clone().socketed_runes == ("Iron Rune",)
        assert state.rune_sockets == 2


def test_unrevealed_occupies_suffix(tmp_path, monkeypatch):
    from poe2brain.crafting.practice import execute_practice

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    text = """Item Class: Rings
Rarity: Rare
Test Band
Gold Ring
--------
Item Level: 82
--------
+60 to maximum Life (fractured)
+30% to Fire Resistance
+25% to Cold Resistance
Desecrated Suffix"""
    with ModPoolEngine() as engine:
        report = execute_practice(engine, session="ring", item_text=text)
        assert {g["side"] for g in report["pool"]} == {"prefix"}
        assert report["occupancy"] == dict(
            prefixes=1,
            suffixes=3,
            open_prefixes=2,
            open_suffixes=0,
            fractured=1,
            desecrated=1,
            explicit=4,
            rune_sockets=0,
            socketed_runes=[],
            open_sockets=0,
        )
        assert execute_practice(engine, session="ring")["occupancy"] == report["occupancy"]


GROUPS = [
    {"stats": {"total life": 1}, "min": 50},
    {"stats": {"total res": 2}, "min": 60, "max": 100},
]


def test_group_builder():
    result = build_trade_link(category="ring", weight_groups=GROUPS, live=False)
    groups = result.trade2_query["query"]["stats"]
    assert [g["value"] for g in groups] == [{"min": 50}, {"min": 60, "max": 100}]


def test_two_independent_floors():
    groups = [
        build_trade_link(
            category="ring",
            weighted_stats=g["stats"],
            min_weight=g["min"],
            max_weight=g.get("max"),
            live=False,
        ).trade2_query["query"]["stats"][0]
        for g in GROUPS
    ]
    payload = {"query": {"stats": groups}, "sort": {"statgroup.0": "desc"}}
    public = public_budget_body(payload)
    assert all(g["type"] != "weight" for g in public["query"]["stats"])
    raw = [
        {
            "id": str(i),
            "item": {"explicitMods": [f"+{life} to maximum Life", f"+{res}% to Fire Resistance"]},
        }
        for i, life, res in [(1, 90, 10), (2, 70, 35), (3, 60, 60), (4, 10, 40)]
    ]
    assert [r.listing_id for r in rank_listings([ask(i) for i in range(1, 5)], raw, payload)] == [
        "2"
    ]


def test_retry_costs():
    from poe2brain.crafting.decision import compare_route_costs

    report = compare_route_costs(
        finished_ex=120,
        semi_finished=dict(base_ex=1, attempt_ex=1, success=0.08),
        from_zero=dict(
            base_ex=1, attempt_ex=1, success=0.5, continue_chance=0.75, continue_ex=2, finish_ex=4
        ),
    )
    assert report["semi_finished"]["ev_ex"] == 25
    assert report["semi_finished"]["p90_ex"] == 56
    assert report["from_zero"]["ev_ex"] == 11
    assert report["finished_breakeven_ex"] == 11
    assert report["semi_finished"]["base_breakeven_ex"] == pytest.approx(8.6)

    assert report["from_zero"]["p90_ex"] == 16
    assert report["winner"] == "from_zero"


def test_synced_draws_recompute_the_second_pool_for_both_orders():
    from poe2brain.crafting.decision import compare_route_costs

    spec = dict(
        base="Gold Ring",
        ilvl=82,
        targets=["T4 maximum Life", "T5 Fire Resistance"],
        currencies=["Orb of Transmutation", "Orb of Augmentation"],
    )
    route = dict(base_ex=1, attempt_ex=1, continue_ex=1, rolls=spec)
    result = compare_route_costs(from_zero=route)["from_zero"]
    # Patch 1.0.1 changed ring damage, cast speed and life regeneration weights.
    assert result["continue_chance"] == pytest.approx(0.05374738727978501)
    assert result["success"] == pytest.approx(0.002880920742269229)
    assert result["p90_ex"] == 1639
    assert result["ev_ex"] == pytest.approx(712.878822783)
    assert result["base_breakeven_ex"] is None
    spec["targets"].reverse()
    assert compare_route_costs(from_zero=route)["from_zero"]["success"] == result["success"]


def test_one_existing_blue_affix():
    from poe2brain.crafting.decision import compare_route_costs

    text = """Item Class: Rings
Rarity: Magic
Gold Ring of the Fox
--------
Item Level: 82
--------
+25% to Fire Resistance"""
    spec = dict(item_text=text, targets=["T4 maximum Life"], currencies=["Orb of Augmentation"])
    route = dict(base_ex=1, attempt_ex=1, rolls=spec)
    check = compare_route_costs(from_zero=route)
    assert 0 < check["from_zero"]["success"] < 1
    spec["targets"] = ["T5 Cold Resistance"]
    with pytest.raises(ValueError, match="No eligible"):
        compare_route_costs(from_zero=route)


@pytest.mark.parametrize(
    "group",
    [
        {"stats": {}},
        {"stats": {"total life": 0}},
        {"stats": {"total life": float("inf")}},
        {"stats": {"total life": 1}, "min": 60, "max": 30},
        {"stats": {"total life": 1}, "min": "30"},
        {"stats": {"total life": 1}, "min": float("nan")},
        {"stats": {"total life": 1}, "typo": 3},
    ],
)
def test_invalid_second_group(group):
    with pytest.raises(ValueError):
        build_trade_link(category="ring", weight_groups=[GROUPS[0], group], live=False)


def test_weighted_secondary_sort():
    payload = build_trade_link(
        category="ring", weight_groups=GROUPS, sort={"statgroup.1": "desc"}, live=False
    ).trade2_query
    rows = [
        {
            "id": str(i),
            "item": {
                "pseudoMods": ["Sum: 900"],
                "explicitMods": [f"+{life} to maximum Life", f"+{res}% to Fire Resistance"],
            },
        }
        for i, life, res in [(1, 90, 35), (2, 65, 40)]
    ]
    ranked = rank_listings([ask(1), ask(2)], rows, payload)
    assert [(r.listing_id, r.attribute_score) for r in ranked] == [("2", 80), ("1", 70)]
    with pytest.raises(ValueError, match="index"):
        build_trade_link(
            category="ring", weight_groups=GROUPS, sort={"statgroup.2": "desc"}, live=False
        )


def test_comparison_frontends(tmp_path):
    import json

    from typer.testing import CliRunner

    from poe2brain.cli import app
    from poe2brain.mcp.core_tools import poe2_trade_link
    from poe2brain.mcp.crafting_tools import poe2_craft_plan

    args = ["trade", "link", "--category", "ring", "--offline", "--json"]
    for group in GROUPS:
        args.extend(["--weight-group", json.dumps(group)])
    cmd = CliRunner().invoke(app, args)
    assert cmd.exit_code == 0, cmd.output
    tool = poe2_trade_link(category="ring", live=False, weight_groups=GROUPS)
    assert json.loads(cmd.stdout)["trade2_query"] == tool["trade2_query"]
    routes = {
        "finished_ex": 2,
        "semi_finished": {"base_ex": 1, "attempt_ex": 1.083356, "success": 1},
    }
    path = tmp_path / "routes.json"
    path.write_text(json.dumps(routes))
    cmd = CliRunner().invoke(app, ["craft", "plan", "--compare-routes", str(path), "--json"])
    assert cmd.exit_code == 0, cmd.output
    report = poe2_craft_plan(compare_routes=routes, offline_prices=True)
    assert json.loads(cmd.stdout)["semi_finished"] == report["semi_finished"]
    assert report["winner"] == "finished"
    assert (
        report["semi_finished"]["ev_ex"]
        == report["semi_finished"]["p90_ex"]
        == pytest.approx(2.083356)
    )
    assert report["semi_finished"]["base_breakeven_ex"] == pytest.approx(0.916644)


def test_only_count_the_qualifying_rolls_in_a_straddling_tier():
    from poe2brain.crafting.decision import RollPlan

    def probability(life):
        return RollPlan(
            base="Gold Ring",
            targets=[f"+{life} to maximum Life"],
            currencies=["Orb of Transmutation"],
        ).odds(engine)[0]

    with ModPoolEngine() as engine:
        assert probability(70) == pytest.approx((probability(60) + probability(80)) / 2)


def test_fetch_veiled_mods_track_side_occupancy():
    item = parse_fetch_item(
        {
            "baseType": "Gold Ring",
            "ilvl": 82,
            "veiled": True,
            "veiledMods": ["Suffix01"],
            "explicitMods": ["+60 to maximum Life", "+30% to Fire Resistance"],
        }
    )
    with ModPoolEngine() as engine:
        state = engine.parse_state_from_item(item)
        assert not state.unresolved_sides
        assert (state.prefix_count, state.suffix_count) == (1, 2)
        assert sum(m.is_desecrated for m in state.mods) == 1


def test_secondary_weight_sort_samples_selected_group_and_warns():
    link = build_trade_link(
        category="ring",
        weight_groups=GROUPS,
        sort={"statgroup.1": "desc"},
        live=False,
    )
    assert any("click Sum" in w for w in link.warnings)
    public = public_budget_body(link.trade2_query)
    expected_stat_id = link.trade2_query["query"]["stats"][1]["filters"][0]["id"]
    assert public["sort"] == {f"stat.{expected_stat_id}": "desc"}
    assert public["query"]["stats"][0]["filters"][0]["id"] == expected_stat_id


def test_multi_weight_group_price_check_preserves_price_order_and_bounds():
    from unittest.mock import Mock

    from poe2brain.trade.trade2_client import Trade2Client, TradeSearchResponse

    link = build_trade_link(
        category="ring",
        weight_groups=GROUPS,
        live=False,
    )
    rows = [
        {
            "id": "below",
            "listing": {
                "account": {"name": "a"},
                "price": {"amount": 10, "currency": "exalted"},
                "fee": 5,
            },
            "item": {
                "baseType": "Gold Ring",
                "explicitMods": ["+90 to maximum Life", "+10% to Fire Resistance"],
            },
        },
        {
            "id": "cheaper_same_seller",
            "listing": {
                "account": {"name": "b"},
                "price": {"amount": 120, "currency": "exalted"},
                "fee": 10,
            },
            "item": {
                "baseType": "Gold Ring",
                "explicitMods": ["+60 to maximum Life", "+35% to Fire Resistance"],
            },
        },
        {
            "id": "pricier_same_seller",
            "listing": {
                "account": {"name": "b"},
                "price": {"amount": 200, "currency": "exalted"},
                "fee": 10,
            },
            "item": {
                "baseType": "Gold Ring",
                "explicitMods": ["+95 to maximum Life", "+40% to Fire Resistance"],
            },
        },
    ]
    client = Trade2Client(http_client=Mock())
    client.search = Mock(
        return_value=TradeSearchResponse(
            id="q",
            total=3,
            result=["below", "cheaper_same_seller", "pricier_same_seller"],
            trade_url="u",
        )
    )
    client.fetch = Mock(return_value=rows)
    client._resolve_currency_rates = Mock(return_value=({"exalted": 1.0, "divine": 100.0}, 100.0))
    report = client.price_check(link.trade2_query, league=CURRENT_LEAGUE)
    assert report.distribution.securable_min_exalted == 120
    assert report.distribution.count_securable == 1


def test_roll_plan_rejects_unknown_affix_sides():
    from poe2brain.crafting.decision import RollPlan

    text = """Item Class: Rings
Rarity: Rare
Mystery Band
Gold Ring
--------
Item Level: 82
--------
Grants 999% increased Quantum Resonance on Tuesdays"""
    with ModPoolEngine() as engine, pytest.raises(ValueError, match="unknown affix sides"):
        RollPlan(
            item_text=text,
            targets=["T4 maximum Life"],
            currencies=["Exalted Orb"],
        ).odds(engine)


def test_rare_success_route_bounds_p90_and_preserves_ev():
    from poe2brain.crafting.decision import compare_route_costs

    report = compare_route_costs(
        from_zero=dict(base_ex=1, attempt_ex=0, continue_ex=1, success=1e-6, continue_chance=0.5)
    )
    row = report["from_zero"]
    assert row["ev_ex"] == pytest.approx(1_500_000.0)
    assert row["p90_ex"] is None


def test_planners_reject_unresolved_affix_sides():
    from poe2brain.crafting.hypergraph import plan_craft_v2
    from poe2brain.crafting.planner import CraftingPlanner
    from poe2brain.trade.item_parser import parse_clipboard_item

    text = """Item Class: Rings
Rarity: Rare
Mystery Band
Gold Ring
--------
Item Level: 82
--------
+60 to maximum Life
Grants 999% increased Quantum Resonance on Tuesdays"""
    parsed = parse_clipboard_item(text)
    with ModPoolEngine() as engine:
        planner = CraftingPlanner(engine)
        with pytest.raises(ValueError, match="unknown affix sides"):
            planner.plan_craft("Gold Ring", 82, ["T4 Fire Resistance"], starting_state=parsed)
        with pytest.raises(ValueError, match="unknown affix sides"):
            plan_craft_v2(
                engine,
                base="Gold Ring",
                ilvl=82,
                want_mods=["T4 Fire Resistance"],
                starting_state=parsed,
            )


def test_clipboard_rune_effect_only_preserves_unknown_socket_occupancy():
    from poe2brain.trade.item_parser import parse_clipboard_item

    text = """Item Class: Bows
Rarity: Rare
Storm Song
Zealot Bow
--------
Sockets: S S
--------
Item Level: 82
--------
36% increased Physical Damage (rune)
--------
+100 to Accuracy Rating"""
    parsed = parse_clipboard_item(text)
    with ModPoolEngine() as engine:
        state = engine.parse_state_from_item(parsed)
        assert state.rune_sockets == 2
        assert state.socketed_runes is None


def test_weight_groups_reject_hardcore_canonical_default_league(monkeypatch):
    from poe2brain import config
    from poe2brain.trade import link_builder

    monkeypatch.setattr(
        link_builder,
        "trade_league",
        lambda lg: config.normalize_league_name(lg, base=f"HC {config.CURRENT_LEAGUE}"),
    )
    with pytest.raises(ValueError, match="Softcore Trade"):
        build_trade_link(category="ring", league="sc", weight_groups=GROUPS, live=False)
    monkeypatch.setattr(link_builder, "trade_league", lambda _lg: "standard")
    res = build_trade_link(category="ring", league="Standard", weight_groups=GROUPS, live=False)
    assert len(res.trade2_query["query"]["stats"]) == 2


def test_secondary_weight_group_preserved_in_curation_and_adaptive():
    from poe2brain.trade.value_picks import _resolve_stat_weights_map

    link = build_trade_link(
        category="ring",
        weight_groups=GROUPS,
        sort={"statgroup.1": "desc"},
        live=False,
    )
    resolved_stat, _, _ = _resolve_stat_weights_map(
        None,
        category="ring",
        base_query=link.trade2_query,
        bundle=get_default_bundle(),
    )
    expected_ids = {f["id"] for f in link.trade2_query["query"]["stats"][1]["filters"]}
    assert set(resolved_stat) == expected_ids

    from unittest.mock import Mock

    from poe2brain.trade.trade2_client import TradeSearchResponse
    from poe2brain.trade.upgrade_queries import converge_weighted_trade_query

    client = Mock()
    client.search.return_value = TradeSearchResponse(id="q", total=12, result=[], trade_url="u")
    client.fetch.return_value = []
    conv_body, _, _ = converge_weighted_trade_query(
        link.trade2_query,
        league=CURRENT_LEAGUE,
        client=client,
        rates={"exalted": 1.0, "divine": 100.0},
    )
    assert conv_body["sort"] == {"statgroup.1": "desc"}


def test_gem_swap_warnings_handles_disabled_groups_and_active_skill_switches():
    from types import SimpleNamespace

    from poe2brain.pob.audit_session import gem_swap_warnings

    before = {
        "stats": SimpleNamespace(level=90),
        "skills": {
            "socketGroups": [
                {
                    "index": 1,
                    "enabled": True,
                    "weaponSet": "Both",
                    "mainActiveSkillName": "Spark",
                    "gems": [{"name": "Spark", "level": 20, "quality": 20, "enabled": True}],
                },
                {
                    "index": 2,
                    "enabled": True,
                    "weaponSet": "Both",
                    "mainActiveSkillName": "Spark",
                    "gems": [{"name": "Spark", "level": 1, "quality": 0, "enabled": True}],
                },
                {
                    "index": 3,
                    "enabled": True,
                    "weaponSet": "Both",
                    "mainActiveSkillName": "Spell Totem",
                    "gems": [
                        {"name": "Spell Totem", "level": 20, "quality": 0, "enabled": True},
                        {"name": "Arc", "level": 20, "quality": 0, "enabled": True},
                    ],
                },
            ]
        },
    }
    after = {
        "stats": SimpleNamespace(level=90),
        "skills": {
            "socketGroups": [
                {
                    "index": 1,
                    "enabled": False,
                    "weaponSet": "Both",
                    "mainActiveSkillName": "Spark",
                    "gems": [{"name": "Spark", "level": 20, "quality": 20, "enabled": True}],
                },
                {
                    "index": 2,
                    "enabled": True,
                    "weaponSet": "Both",
                    "mainActiveSkillName": "Spark",
                    "gems": [{"name": "Spark", "level": 1, "quality": 0, "enabled": True}],
                },
                {
                    "index": 3,
                    "enabled": True,
                    "weaponSet": "Both",
                    "mainActiveSkillName": "Arc",
                    "gems": [
                        {"name": "Spell Totem", "level": 20, "quality": 0, "enabled": True},
                        {"name": "Arc", "level": 19, "quality": 0, "enabled": True},
                    ],
                },
            ]
        },
    }
    warnings = gem_swap_warnings(before, after)
    assert not any("Spark" in w for w in warnings)
    assert any("Arc level decreased from 20 to 19" in w for w in warnings)
