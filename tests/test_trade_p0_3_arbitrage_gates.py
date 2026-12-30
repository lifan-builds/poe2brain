# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Offline arbitrage replays. Prices are fixture values, not market quotes."""

import json
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import get_update_check_cache_path
from poe2brain.mcp import common, trade_tools
from poe2brain.models.trade import CurrencyQuote
from poe2brain.trade.arbitrage import (
    ArbitrageMechanism,
    ArbitrageOpportunity,
    ArbitrageScanner,
    compute_profit_per_10k_gold,
    estimate_leg_gold,
)
from poe2brain.trade.arbitrage_orderbook import build_compounding_ladder
from poe2brain.trade.economy import (
    EconomyService,
    ReferenceRates,
    _LeagueSnapshot,
    _MergedMarketEntry,
)
from poe2brain.trade.trade2_client import (
    ExchangeOffer,
    Trade2Client,
    TradeExchangeResponse,
)


def add(snap, slug, price, volume, denom="divine", scout=None):
    snap.entries_by_id[slug] = _MergedMarketEntry(
        id=slug,
        name=slug,
        category="currency",
        league="Standard",
        item_id=None,
        base_type=None,
        scout_exalted=scout,
        ninja_exalted=price,
        volume_divine=volume,
        max_volume_currency=denom,
        change_7d_pct=85,
        quote=CurrencyQuote(id=slug, name=slug, exalted=price),
    )


@pytest.fixture
def scanner(tmp_path):
    economy = Mock(spec=EconomyService)
    economy.ninja_exchange_types = ()
    snap = _LeagueSnapshot(
        fetched_at=1_800_000_000,
        rates=ReferenceRates(divine_exalted=200, chaos_exalted=8, chaos_per_divine=25),
        entries_by_id={},
        alias_to_id={},
    )
    economy._ensure_snapshot.return_value = snap
    add(snap, "divine", 200, 150, "chaos", 200)
    add(snap, "chaos", 8, 150)
    with Trade2Client(economy=economy, cache_dir=tmp_path) as trade:
        yield ArbitrageScanner(economy=economy, trade2=trade)


def exchange(scanner, **kwargs):
    return scanner.scan(
        lane="pure_exchange", include_live_exchange=False, verify_pair_history_top_n=0, **kwargs
    )


def test_two_sided_floor_and_raw_depth(scanner):
    snap = scanner.economy._ensure_snapshot.return_value
    add(snap, "perfect-iron-rune", 800, 20)
    report = exchange(scanner)
    assert [o.id for o in report.opportunities] == ["alva_mm:divine"]
    assert report.rejection_counts == {"thin_market": 1}
    assert report.verification_receipt["min_leg_volume_div"] == 150
    opp = report.opportunities[0]
    assert opp.leg_volumes_24h_div == {"divine": 150, "chaos": 150}
    assert opp.execution_depth_status == "raw_vwap_unverified_depth"
    assert not opp.is_deterministic
    assert opp.gold_fee_total == opp.gold_per_cycle_est
    assert opp.profit_ex_per_10k_gold == round(
        10000 * opp.gross_profit_exalted / opp.gold_fee_total, 2
    )
    assert opp.profit_per_click_ex == 3 and opp.profit_per_click_div == 0.015
    assert opp.estimated_div_per_hour == 13.5
    assert len(exchange(scanner, min_leg_volume_div=20).opportunities) == 2
    thin = exchange(scanner, pair_volumes_24h_div={"chaos/divine": 150, "divine/chaos": 20})
    assert not thin.opportunities
    snap.entries_by_id["chaos"].volume_divine = 149.999
    assert not exchange(scanner).opportunities
    snap.entries_by_id["chaos"].volume_divine = None
    assert exchange(scanner).rejection_counts["missing_leg_volume"] == 1


@pytest.mark.parametrize(
    ("drift", "scout", "guard"),
    [(10, 200, True), (-10, 200, True), (0, 210, True), (9, 209, False)],
)
def test_cross_book_requires_independent_volume_and_downgrades_inflation(
    scanner, drift, scout, guard
):
    snap = scanner.economy._ensure_snapshot.return_value
    snap.entries_by_id["divine"].scout_exalted = scout
    add(snap, "token", 400, 900, scout=250)
    volumes = {"token/divine": 200, "token/exalted": 20}
    report = exchange(scanner, pair_volumes_24h_div=volumes)
    assert report.rejection_counts["thin_market"] == 1
    assert exchange(scanner).rejection_counts["missing_leg_volume"] == 1
    volumes["token/exalted"] = 150
    report = exchange(scanner, pair_volumes_24h_div=volumes, divine_exalted_drift_24h_pct=drift)
    opp = next(o for o in report.opportunities if o.id == "cross_denom:token")
    assert opp.inflation_guard is guard and report.inflation_guard is guard
    assert opp.min_leg_volume_divine == 150
    assert opp.execution_depth_status == "raw_vwap_unverified_depth"
    assert not opp.is_deterministic
    if guard:
        assert report.opportunities[-1] is opp
        assert any(t.kind == "inflation_guard" for t in report.trap_warnings)


def test_cross_book_checks_the_selected_chaos_exit(scanner):
    add(scanner.economy._ensure_snapshot.return_value, "token", 250, 900, scout=400)
    volumes = {"token/divine": 160, "token/exalted": 150}
    for reason in ("missing_leg_volume", "thin_market"):
        report = exchange(scanner, pair_volumes_24h_div=volumes)
        assert report.rejection_counts[reason] == 1
        assert all(o.id != "cross_denom:token" for o in report.opportunities)
        volumes["token/chaos"] = 20
    report = exchange(scanner, pair_volumes_24h_div={"token/divine": 160, "token/chaos": 155})
    opp = next(o for o in report.opportunities if o.id == "cross_denom:token")
    assert (opp.buy_denomination, opp.sell_denomination) == ("divine", "chaos")
    assert opp.leg_volumes_24h_div == {"token/divine": 160, "token/chaos": 155}
    assert opp.min_leg_volume_divine == 155


def test_pair_eligibility_precedes_shortlist_and_history_is_bounded(scanner, monkeypatch):
    snap = scanner.economy._ensure_snapshot.return_value
    volumes = {}
    for i in range(9):
        add(snap, f"token-{i}", 400, 900 - i, scout=250)
        volumes[f"token-{i}/divine"] = 200
        volumes[f"token-{i}/exalted"] = 150 if i == 8 else 20
    scanner.economy.get_pair_history.return_value = []
    report = scanner.scan(
        lane="pure_exchange",
        include_live_exchange=False,
        verify_pair_history_top_n=2,
        pair_volumes_24h_div=volumes,
        min_roi_pct=15,
    )
    assert [o.id for o in report.opportunities] == ["cross_denom:token-8"]
    assert report.rejection_counts["thin_market"] == 8
    assert scanner.economy.get_pair_history.call_count == 2
    monkeypatch.setattr(common, "get_arbitrage_scanner", lambda: scanner)
    ladder = trade_tools.execute_scan_arbitrage(
        starting_exalted=500,
        target_divine=3,
        live_books=False,
        lane="pure_exchange",
        min_roi_pct=15,
        pair_volumes_24h_div=volumes,
    )
    assert [r["opportunity_id"] for r in ladder["rungs"]] == ["cross_denom:token-8"]


def test_drift_requires_one_day_of_history(scanner):
    snap = scanner.economy._ensure_snapshot.return_value
    snap.entries_by_id["divine"].item_id = 1
    history = [
        {"price_exalted": 220, "timestamp": snap.fetched_at},
        {"price_exalted": 200, "timestamp": snap.fetched_at - 86400},
    ]
    scanner.economy.get_price_history.return_value = {"history": history}
    report = scanner.scan(lane="pure_exchange", include_live_exchange=False)
    assert report.daily_drift_available
    assert report.divine_exalted_drift_24h_pct == 10 and report.inflation_guard
    history.pop()
    missing = scanner.scan(lane="pure_exchange", include_live_exchange=False)
    assert missing.divine_exalted_drift_24h_pct is None and not missing.daily_drift_available


@pytest.fixture
def books(scanner, monkeypatch):
    quotes = {}

    def order(*, have, want, **kwargs):
        if (have, want) not in quotes:
            return TradeExchangeResponse(id=have)
        a, b, stock = quotes[have, want]
        offer = ExchangeOffer(
            listing_id=have,
            account_name=have,
            online=True,
            have_currency=have,
            want_currency=want,
            have_amount=a,
            want_amount=b,
            have_per_want=a / b,
            stock=stock,
        )
        return TradeExchangeResponse(id=have, offers=[offer])

    monkeypatch.setattr(scanner.trade2, "exchange", order)
    return quotes


def test_live_stock_is_not_day_volume(scanner, books):
    books["divine", "chaos"] = (1, 27, 50)
    books["chaos", "divine"] = (25, 1, 50)

    def scan():
        return scanner.scan(lane="pure_exchange", exchange_pairs=[("divine", "chaos")])

    crossed = next(o for o in scan().opportunities if o.id.startswith("book_cross:"))
    assert crossed.min_leg_volume_divine == 150
    assert crossed.execution_depth_status == "public_stash_quotes"
    assert crossed.execution_effort.whispers == 2
    scanner.economy._ensure_snapshot.return_value.entries_by_id["chaos"].volume_divine = 20
    assert not scan().opportunities


def test_crossed_book_requires_a_whole_bundle_on_both_sides(scanner, books):
    def scan(**kwargs):
        return scanner.scan(
            lane="pure_exchange", exchange_pairs=[("divine", "chaos")], min_roi_pct=2, **kwargs
        )

    books["chaos", "divine"] = (76, 3, 10)
    books["divine", "chaos"] = (2, 52, 52)
    report = scan()
    assert report.rejection_counts["insufficient_stock"] == 1
    assert all(o.id != "book_cross:divine_chaos" for o in report.opportunities)
    books["divine", "chaos"] = (2, 52, 78)
    books["chaos", "divine"] = (76, 3, 2)
    assert scan().rejection_counts["insufficient_stock"] == 1
    books["chaos", "divine"] = (76, 3, 3)
    opp = next(o for o in scan().opportunities if o.id == "book_cross:divine_chaos")
    assert opp.execution_depth_status == "public_stash_quotes"
    assert (opp.inputs, opp.outputs) == (["76x chaos"], ["78x chaos"])
    assert opp.input_cost_exalted == 76 * 8 and opp.gross_profit_exalted == 2 * 8
    assert opp.gold_fee_total == estimate_leg_gold("divine", 3) + estimate_leg_gold("chaos", 78)
    assert scan(max_investment_divine=3).rejection_counts["capital"] == 1
    assert scan(max_gold_per_cycle=opp.gold_fee_total - 1).rejection_counts["gold"] == 1


def test_triangle_whole_bundle_checks_intermediate_and_final_stock(scanner, books):
    add(scanner.economy._ensure_snapshot.return_value, "exalted", 1, 150)
    books["divine", "chaos"] = (2, 51, 51)
    books["chaos", "exalted"] = (1, 8, 408)
    books["exalted", "divine"] = (136, 1, 3)

    def scan():
        return scanner.scan(lane="pure_exchange", exchange_pairs=list(books), limit=20)

    opp = next(o for o in scan().opportunities if o.id.startswith("triangle:"))
    assert opp.execution_depth_status == "public_stash_quotes"
    assert (opp.input_cost_exalted, opp.output_value_exalted) == (400, 600)
    assert opp.gold_fee_total == sum(
        estimate_leg_gold(c, q) for c, q in [("chaos", 51), ("exalted", 408), ("divine", 3)]
    )
    for pair, (a, b, stock) in books.items():
        books[pair] = (a, b, stock - 1)
        report = scan()
        assert report.rejection_counts["insufficient_stock"] >= 1
        assert all(not o.id.startswith("triangle:") for o in report.opportunities)
        books[pair] = (a, b, stock)


def _quote_ladder(opportunities):
    return build_compounding_ladder(
        opportunities,
        starting_exalted=1_000,
        gold_budget=2_000_000,
        target_divine=100,
        divine_exalted=200,
        chaos_exalted=8,
        league="Standard",
    )


@pytest.mark.parametrize(("ask_stock", "bid_stock", "fills"), [(10, 78, 1), (6, 300, 2)])
def test_ladder_caps_whole_fills_across_all_rungs(scanner, books, ask_stock, bid_stock, fills):
    books["chaos", "divine"] = (76, 3, ask_stock)
    books["divine", "chaos"] = (2, 52, bid_stock)
    report = scanner.scan(lane="pure_exchange", exchange_pairs=[("divine", "chaos")], min_roi_pct=2)
    opp = next(o for o in report.opportunities if o.id.startswith("book_cross:"))
    ladder = _quote_ladder([opp])
    assert sum(r.cycles_executed for r in ladder.rungs) == fills
    assert ladder.total_gold_spent == fills * opp.gold_fee_total
    assert ladder.total_profit_exalted == fills * 16
    assert not ladder.target_reached


def test_ladder_consumes_shared_quotes_across_triangle_and_cross(scanner, books):
    add(scanner.economy._ensure_snapshot.return_value, "exalted", 1, 150)
    books["divine", "chaos"] = (2, 51, 51)
    books["chaos", "divine"] = (24, 1, 20)
    books["chaos", "exalted"] = (1, 8, 4080)
    books["exalted", "divine"] = (136, 1, 30)
    report = scanner.scan(lane="pure_exchange", limit=20)
    quoted = [o for o in report.opportunities if o.execution_depth_status == "public_stash_quotes"]
    assert {o.id for o in quoted} == {"triangle:divine_chaos_exalted", "book_cross:divine_chaos"}
    ladder = _quote_ladder(quoted)
    assert sum(r.cycles_executed for r in ladder.rungs) == 1


def test_ladder_caps_a_stash_purchase_even_with_a_modeled_exit(scanner, books):
    books["chaos", "divine"] = (68, 3, 4)
    ladder = scanner.build_compounding_ladder(
        starting_exalted=1_000,
        gold_budget=2_000_000,
        target_divine=100,
        include_live_exchange=True,
        min_roi_pct=8,
        lane="pure_exchange",
    )
    assert [(r.opportunity_id, r.cycles_executed) for r in ladder.rungs] == [
        ("stash_to_alva:divine_chaos", 1)
    ]
    assert ladder.total_profit_exalted == 3 * 200 - 68 * 8


def test_click_ranking_and_per_lane_caps(scanner, monkeypatch):
    snap = scanner.economy._ensure_snapshot.return_value
    for i in range(4):
        add(snap, f"token-{i}", 800 + i * 50, 300)

    def make(key, profit):
        return ArbitrageOpportunity(
            id=key,
            title=key,
            mechanism=ArbitrageMechanism.DETERMINISTIC_CONVERSION,
            input_cost_exalted=10,
            output_value_exalted=10 + profit,
            gross_profit_exalted=profit,
            gross_profit_divine=profit / 200,
            roi_pct=100,
            units_traded_per_cycle=4,
            gold_per_cycle_est=500,
            profit_ex_per_10k_gold=compute_profit_per_10k_gold(profit, 500),
            min_leg_volume_divine=10,
        )

    crafts = [
        make("reforge_essence:3", 15),
        make("weighted_catalyst_ev:test", 14),
        make("reforge_emotion_chain:test", 16),
        make("stack_combine:test", 12),
    ]
    monkeypatch.setattr(scanner, "scan_deterministic_conversions", lambda **kw: (crafts, []))
    report = scanner.scan(include_live_exchange=False, verify_pair_history_top_n=0)
    assert report.verification_receipt["picks_by_lane"] == {"pure_exchange": 3, "light_craft": 3}
    assert report.rejection_counts["pick_limit"] == 3
    picks = [o for o in report.opportunities if o.lane == "light_craft"]
    assert picks[0].id == "stack_combine:test"
    assert picks[1].execution_effort.reforges == 1
    assert picks[1].profit_per_click_ex == pytest.approx(15 / 9)
    assert crafts[2].execution_effort.reforges == 4
    assert len(scanner.scan(lane="light_craft", max_picks=1).opportunities) == 1


def test_ladder_and_chain_receive_pair_evidence(scanner, monkeypatch):
    monkeypatch.setattr(common, "get_arbitrage_scanner", lambda: scanner)
    add(scanner.economy._ensure_snapshot.return_value, "token", 250, 900, scout=400)
    scanner.economy.get_pair_history.return_value = []
    options = dict(
        starting_exalted=500,
        target_divine=3,
        live_books=False,
        lane="pure_exchange",
        max_picks=1,
        min_roi_pct=15,
    )
    assert not trade_tools.execute_scan_arbitrage(**options)["rungs"]
    report = trade_tools.execute_scan_arbitrage(
        **options, pair_volumes_24h_div={"token/divine": 170, "token/chaos": 150}
    )
    assert report["rungs"][0]["opportunity_id"] == "cross_denom:token"
    chain = trade_tools.execute_scan_arbitrage(
        chain=["div", "c", "div"],
        live_books=False,
        min_leg_volume_div=170,
        pair_volumes_24h_div={"divine/chaos": 160},
    )
    assert [leg["flags"] for leg in chain["legs"]] == [["thin_market"], ["missing_leg_volume"]]
    with pytest.raises(ValueError, match="chain"):
        trade_tools.execute_scan_arbitrage(chain=["div", "c"], max_picks=2)


def test_cli_mcp_default_lane_and_receipts(scanner, monkeypatch, tmp_path):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    assert get_update_check_cache_path() == tmp_path.resolve() / "update_check.json"
    monkeypatch.setattr(common, "get_arbitrage_scanner", lambda: scanner)
    args = ["econ", "arbitrage", "--no-live-books", "--lane", "pure_exchange", "--json"]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    assert report["verification_receipt"]["max_picks"] == 3
    assert report["opportunities"][0]["execution_depth_status"] == "raw_vwap_unverified_depth"
    mcp = trade_tools.poe2_scan_arbitrage(
        lane="pure_exchange", live_books=False, min_leg_volume_div=151
    )
    assert mcp["rejection_counts"] == {"thin_market": 1}
    assert not mcp["opportunities"]


@pytest.mark.parametrize("previous,current", [(100, 200), (200, 200), (200, 100)])
def test_forced_budget_and_ladder_use_the_scanned_quote(scanner, monkeypatch, previous, current):
    monkeypatch.setattr(common, "get_arbitrage_scanner", lambda: scanner)
    economy = scanner.economy
    economy.get_reference_rates.return_value = ReferenceRates(divine_exalted=previous)
    snap = economy._ensure_snapshot.return_value
    snap.rates = ReferenceRates(divine_exalted=current, chaos_exalted=8)
    add(snap, "divine", current, 450, "chaos", current)
    add(snap, "token", current * 0.75, 450, "chaos")
    options = dict(league="Standard", lane="pure_exchange", force_refresh=True, live_books=False)
    scan = trade_tools.poe2_scan_arbitrage(budget="100ex", **options)
    assert scan["max_investment_divine"] == 100 / current
    assert all(p["input_cost_exalted"] <= 100 for p in scan["opportunities"])
    assert bool(scan["opportunities"]) == (current == 100)
    economy._ensure_snapshot.assert_called_once_with("Standard", force_refresh=True)
    economy._ensure_snapshot.reset_mock()
    ladder = trade_tools.poe2_scan_arbitrage(
        budget="2d", target_divine=10, gold_budget=1000, **options
    )
    assert ladder["starting_exalted"] == 2 * current
    economy._ensure_snapshot.assert_called_once_with("Standard", force_refresh=True)
    economy.get_reference_rates.assert_not_called()

