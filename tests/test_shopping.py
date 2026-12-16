# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.crafting.mdp_solver import PriceBook
from poe2brain.crafting.pool import ModPoolEngine
from poe2brain.mcp import common
from poe2brain.mcp.knowledge_tools import poe2_regex
from poe2brain.mcp.trade_tools import poe2_find_upgrades, poe2_plan_upgrades
from poe2brain.models.builds import BuildStats, SlotStatWeights, StatWeightEntry
from poe2brain.models.trade import PriceCheckResult
from poe2brain.pob import BuildService, Pob2Bridge
from poe2brain.trade.finishing import finishing_options
from poe2brain.trade.stat_matcher import build_natural_trade_query
from poe2brain.trade.trade2_client import Trade2Client, TradeSearchResponse, parse_fetch_item
from poe2brain.trade.upgrade_queries import compare_unfinished_upgrades


def test_build_regex_ranks_actual_needs_and_counts_quotes(monkeypatch):
    svc = Mock(spec=BuildService)
    svc.inspect_build.return_value = {
        "stats": BuildStats(main_skill="Spark"),
        "skills": {"socketGroups": []},
        "raw_pob_stats": {
            "Life": 1,
            "ChaosInoculation": True,
            "EnergyShield": 3000,
            "MissingColdResist": 8,
            "MissingFireResist": 0,
            "MissingChaosResist": 20,
            "Str": 30,
            "ReqStr": 50,
            "Int": 200,
            "ReqInt": 130,
        },
    }
    svc.compute_slot_trade_weights.return_value = SlotStatWeights(
        equipment_slot="Boots",
        weights=[
            StatWeightEntry(stat_id="life", stat_label="# to maximum Life", weight=100),
            StatWeightEntry(stat_id="str", stat_label="# to Strength", weight=8),
            StatWeightEntry(stat_id="cold", stat_label="#% to Cold Resistance", weight=9),
        ],
    )
    monkeypatch.setattr(common, "get_build_service", lambda: svc)
    ensure = Mock(return_value=True)
    monkeypatch.setattr(common, "ensure_pob_slot_loaded", ensure)
    result = poe2_regex(from_build=True, slot="ref", max_chars=250)
    assert result["char_length"] == len(result["regex"]) <= result["max_chars"] == 50
    assert [r["label"] for r in result["included"]][:2] == ["to Cold Resistance", "to Strength"]
    needs = {r["label"] for r in result["included"] + result["excluded"]}
    assert {"maximum Energy Shield", "Lightning Damage", "Level of all Spell Skills"} <= needs
    assert (
        not {"to Intelligence", "to Fire Resistance", "maximum Life", "to Chaos Resistance"} & needs
    )
    assert all(row["reason"] for row in result["excluded"])
    ensure.assert_called_with(svc, slot="ref", require_existing=True)
    compact = poe2_regex(from_build=True, max_chars=12)
    assert len(compact["regex"]) <= 12
    assert any("budget" in r["reason"] for r in compact["excluded"])
    result = CliRunner().invoke(
        app,
        [
            "wiki",
            "regex",
            "--from-build",
            "--equip-slot",
            "Boots",
            "--json",
            "--test-item",
            "Item Class: Boots\n25% increased Movement Speed",
            "--test-item",
            "Item Class: Gloves\n+20 to Strength",
        ],
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert [r["matched"] for r in data["test_results"]] == [True, False]
    assert data["slot"] == "main"
    assert any("Movement Speed" in r["label"] for r in data["included"])
    assert any("Lightning Damage" in r["label"] for r in data["excluded"])
    svc.compute_slot_trade_weights.assert_called_with("Boots", build_slot="main", metric="balanced")


def _boots(*mods, **overrides):
    return {
        "baseType": "Drakeskin Boots",
        "ilvl": 82,
        "rarity": "Rare",
        "name": "Storm March",
        "explicitMods": list(mods),
        **overrides,
    }


def test_conditional_odds_partial_tier_essence_and_missing_price():
    with ModPoolEngine() as engine:
        book = PriceBook.build({"Greater Essence of Insulation": 2}, use_fallback_prices=False)
        item = parse_fetch_item(_boots("30% increased Movement Speed"))
        target = "#% to Fire Resistance"
        options, error = finishing_options(engine, book, item, target, {"min": 43}, "suffix", set())
        assert error is None
        state = engine.parse_state_from_item(item)
        tier = next(
            m
            for m in engine.get_mod_tiers(state.base.poe2db_slug, "normal")
            if m.stat_text == "+(41-45)% to Fire Resistance"
        )
        hit = engine.evaluate_action(state, {tier.mod_id}, "Exalted Orb").hit_probability
        assert options[0]["hit_probability"] == pytest.approx(hit * 3 / 5)
        assert options[0]["expected_finish_exalted"] == pytest.approx(5 / (3 * hit))
        magic = parse_fetch_item(_boots("30% increased Movement Speed", rarity="Magic"))
        for prices, expected in [(book, 2), (PriceBook.build(use_fallback_prices=False), None)]:
            opts, _ = finishing_options(engine, prices, magic, target, {"min": 30}, "suffix", set())
            assert opts[0]["lever"] == "Greater Essence of Insulation"
            assert opts[0]["expected_finish_exalted"] == expected
        for raw in [
            _boots(ilvl=None),
            _boots(corrupted=True),
            _boots(duplicated=True),
            _boots("+20% to Fire Resistance"),
            _boots("+20% to Cold Resistance", "+22% to Lightning Resistance", "+20 to Dexterity"),
        ]:
            opts, reason = finishing_options(
                engine, book, parse_fetch_item(raw), target, {"min": 43}, "suffix", set()
            )
            assert not opts and reason


def test_trade_comparisons_cli_and_mcp_on_direct_pob(monkeypatch):
    market = Trade2Client(http_client=Mock(), economy=Mock())
    monkeypatch.setattr(market, "_resolve_currency_rates", lambda league: ({"exalted": 1.0}, None))
    monkeypatch.setattr(common, "get_trade2_client", lambda: market)
    monkeypatch.setattr(common, "ensure_pob_slot_loaded", lambda *a, **kw: True)
    monkeypatch.setattr(
        "poe2brain.trade.price_snapshot.resolve_crafting_prices",
        lambda league: ({"Essence of Hysteria": 2}, {"price_source": "fixture"}),
    )
    rows = {
        "complete": (48, _boots("30% increased Movement Speed", "+35% to Fire Resistance")),
        "prefix": (3, _boots("+35% to Fire Resistance", "+120 to maximum Life")),
        "suffix": (5, _boots("30% increased Movement Speed")),
    }
    queries = []

    def search(payload, *, league, securable_only, sort):
        groups = payload["query"]["stats"]
        ids = {f["id"] for g in groups if g["type"] == "and" for f in g["filters"]}
        queries.append(payload)
        lid = "complete"
        for side, kept in (
            ("prefix", "explicit.stat_3372524247"),
            ("suffix", "explicit.stat_2250533757"),
        ):
            if f"pseudo.pseudo_number_of_empty_{side}_mods" in ids:
                assert kept in ids and len(ids) == 2
                assert sort == {"price": "asc"} and securable_only
                assert payload["query"]["filters"]["req_filters"]["filters"]["lvl"] == {"max": 85}
                assert payload["query"]["filters"]["trade_filters"]["filters"]["price"] == {
                    "max": 50
                }
                assert len(groups) <= 3
                lid = side
        return TradeSearchResponse(id=lid, trade_url=f"trade/{lid}", total=1, result=[lid])

    def fetch(ids, *, browser_url):
        return [
            {
                "id": lid,
                "item": rows[lid][1],
                "listing": {"fee": 100, "price": {"currency": "exalted", "amount": rows[lid][0]}},
            }
            for lid in ids
        ]

    monkeypatch.setattr(market, "search", search)
    monkeypatch.setattr(market, "fetch", fetch)
    with BuildService(
        bridge=Pob2Bridge(use_daemon=False), owns_bridge=True, trade_client=market
    ) as svc:
        monkeypatch.setattr(common, "get_build_service", lambda: svc)
        svc.create_character("Sorceress", "Stormweaver", level=85)
        svc.set_gem_links(["Spark 1/0"])

        vendor = poe2_regex(from_build=True, equip_slot="Amulet")
        assert any("Spell Skills" in c["label"] for c in vendor["included"])
        assert "MissingChaosResist" in svc.inspect_build()["raw_pob_stats"]

        def weights(*args, **kwargs):
            return SlotStatWeights(
                equipment_slot="Boots",
                weights=[
                    StatWeightEntry(
                        stat_id="explicit.stat_2250533757",
                        stat_label="#% increased Movement Speed",
                        weight=2,
                        roll_min=15,
                        roll_max=35,
                    ),
                    StatWeightEntry(
                        stat_id="explicit.stat_3372524247",
                        stat_label="#% to Fire Resistance",
                        weight=1,
                        roll_min=25,
                        roll_max=45,
                    ),
                ],
                trade2_weighted_filter=build_natural_trade_query(
                    category="armour.boots", max_price_exalted=50
                ),
            )

        monkeypatch.setattr(svc, "compute_slot_trade_weights", weights)
        before = poe2_find_upgrades("Boots", normalize_craft_topoff=False)
        assert "unfinished" not in before and before["candidates"]
        assert not any("empty_" in str(q) for q in queries)
        found = poe2_find_upgrades(
            "Boots",
            stat_filters=["movement speed >= 25", "fire resistance >= 30"],
            normalize_craft_topoff=False,
            include_unfinished=True,
        )
        assert [r["listing"]["listing_id"] for r in found["candidates"]] == ["complete"]
        planned = poe2_plan_upgrades([50], equip_slots=["Boots"], include_unfinished=True)
        assert planned["offers_received"] == 1
        cli = CliRunner().invoke(
            app,
            [
                "trade",
                "upgrades",
                "--equip-slot",
                "Boots",
                "--include-unfinished",
                "--no-normalize-topoff",
                "--json",
            ],
        )
        assert cli.exit_code == 0, cli.output
        plan_cli = CliRunner().invoke(
            app,
            [
                "trade",
                "plan",
                "--budget",
                "50",
                "--equip-slot",
                "Boots",
                "--include-unfinished",
            ],
        )
        assert plan_cli.exit_code == 0, plan_cli.output
        assert "Essence of Hysteria" in plan_cli.stdout
        for report in [
            found["unfinished"],
            planned["offer_source"]["searches"][0]["unfinished"],
            json.loads(cli.stdout)["unfinished"],
        ]:
            assert report["complete_min_exalted"] == 48
            prefix, suffix = report["comparisons"]
            assert prefix["open_side"] == "prefix"
            assert prefix["options"][0]["hit_probability"] == 0.5
            assert prefix["expected_finish_exalted"] == 7
            assert prefix["expected_total_exalted"] == 10
            assert prefix["savings_exalted"] == 38
            assert suffix["expected_total_exalted"] == pytest.approx(
                (5 + 1) / suffix["options"][0]["hit_probability"]
            )


def test_trade_only_unpriced_essence_does_not_become_free(monkeypatch):
    trade = Trade2Client(http_client=Mock(), economy=Mock())
    trade.search = Mock(
        return_value=TradeSearchResponse(
            id="open", total=1, result=["magic"], trade_url="trade/open"
        )
    )
    trade.fetch = Mock(
        return_value=[
            {
                "id": "magic",
                "item": _boots("30% increased Movement Speed", rarity="Magic"),
                "listing": {"fee": 10, "price": {"currency": "exalted", "amount": 1}},
            }
        ]
    )
    monkeypatch.setattr(trade, "_resolve_currency_rates", lambda league: ({"exalted": 1.0}, None))
    monkeypatch.setattr(
        "poe2brain.trade.price_snapshot.resolve_crafting_prices", lambda league: (None, {})
    )
    monkeypatch.setattr(common, "get_trade2_client", lambda: trade)
    monkeypatch.setattr(common, "get_build_service", Mock())
    advisor = Mock()
    advisor.find_trade_candidates.return_value = PriceCheckResult()
    monkeypatch.setattr(common, "get_trade_advisor", lambda: advisor)
    result = poe2_find_upgrades(
        "Boots", stat_filters=["fire resistance >= 30"], no_pob=True, include_unfinished=True
    )
    row = result["unfinished"]["comparisons"][0]
    assert row["expected_finish_exalted"] is None and row["expected_total_exalted"] is None
    assert row["savings_exalted"] is None and row["reason"] == "Missing essence price"
    assert row["options"][0]["hit_probability"] == 1
    assert result["unfinished"]["complete_min_exalted"] is None


def test_equivalent_level_targets_share_search_and_preserve_resistance(monkeypatch):
    trade = Mock(spec=Trade2Client)
    trade.search.return_value = TradeSearchResponse(id="test", trade_url="trade/test")
    monkeypatch.setattr(
        "poe2brain.trade.price_snapshot.resolve_crafting_prices", lambda league: (None, {})
    )
    query = build_natural_trade_query(category="accessory.amulet")
    floor = {"id": "pseudo.pseudo_total_lightning_resistance", "value": {"min": 24}}
    query["query"]["stats"] = [
        {
            "type": "count",
            "value": {"min": 1},
            "filters": [
                {"id": "explicit.stat_1202301673", "value": {"min": 2}},
                {"id": "explicit.stat_124131830", "value": {"min": 2}},
            ],
        },
        {"type": "and", "filters": [floor]},
    ]
    result = compare_unfinished_upgrades(
        trade,
        ("resistance_preserving", query),
        "trade/complete",
        [],
        league="Standard",
        securable_only=True,
        max_price=50,
        level=80,
    )
    assert len(result["searches"][0]["targets"]) == 2
    trade.search.assert_called_once()
    groups = trade.search.call_args.args[0]["query"]["stats"]
    assert groups[1]["filters"] == [floor]
    assert groups[2]["type"] == "not" and len(groups[2]["filters"]) == 2
    assert query["query"]["stats"][0]["type"] == "count"
