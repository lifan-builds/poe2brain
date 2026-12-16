# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.mcp import common, trade_tools
from poe2brain.trade.arbitrage import estimate_leg_gold
from poe2brain.trade.economy import ReferenceRates, _LeagueSnapshot
from poe2brain.trade.trade2_client import ExchangeOffer, TradeExchangeResponse


@pytest.fixture
def scanner(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Mock:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    monkeypatch.setenv("POE2BRAIN_NO_AUTO_UPDATE", "1")
    scan = Mock()
    scan.economy._ensure_snapshot.return_value = _LeagueSnapshot(
        fetched_at=1700000000,
        rates=ReferenceRates(divine_exalted=100, chaos_exalted=2),
        entries_by_id={},
        alias_to_id={},
    )
    rates = {
        ("exalted", "divine"): (100, 1),
        ("divine", "chaos"): (1, 50),
        ("chaos", "exalted"): (10, 21),
        ("divine", "exalted"): (1, 95),
    }

    def exchange(*, have: str, want: str, league: str, status_option: str):
        assert status_option == "online"
        a, b = rates[have, want]
        offer = ExchangeOffer(
            listing_id="1",
            account_name="test",
            online=True,
            have_currency=have,
            want_currency=want,
            have_amount=a,
            want_amount=b,
            have_per_want=a / b,
            stock=200,
        )
        outlier = offer.model_copy(update={"want_amount": b * 100, "account_name": "outlier"})
        return TradeExchangeResponse(id="test", offers=[outlier, offer], league=league)

    scan.trade2.exchange.side_effect = exchange
    monkeypatch.setattr(common, "get_arbitrage_scanner", lambda: scan)
    return scan


def test_chain_cli_and_mcp_directed_rates_gold_and_snapshot(scanner: Mock) -> None:
    chain = ["Exalted", "Divine Orb", "Chaos", "ex"]
    report = trade_tools.poe2_scan_arbitrage(
        chain=chain, league="Lab", budget="1d", gold=100, force_refresh=True
    )
    scanner.economy._ensure_snapshot.assert_called_once_with("Lab", force_refresh=True)
    scanner.economy.get_reference_rates.assert_not_called()
    assert scanner.trade2.exchange.call_count == 3
    assert report["chain"] == ["exalted", "divine", "chaos", "exalted"]
    assert report["net_profit_exalted"] == report["roi_pct"] == 5
    assert report["within_gold_budget"] is False
    assert [leg["rate"] for leg in report["legs"]] == [0.01, 50, 2.1]
    assert [leg["received"] for leg in report["legs"]] == [1, 50, 105]
    for leg in report["legs"]:
        assert datetime.fromisoformat(leg["fetched_at"]).tzinfo
        assert leg["gold_cost"] == estimate_leg_gold(leg["to"], leg["received"])
        assert "misclick_outlier_filtered" in leg["flags"]
    assert report["gold_cost"] == sum(leg["gold_cost"] for leg in report["legs"])
    result = CliRunner().invoke(app, ["econ", "chain", *chain, "--budget", "100", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["net_profit_exalted"] == 5


def test_repeated_leg_reuses_quote_and_open_chain_marks_to_snapshot(scanner: Mock) -> None:
    report = trade_tools.poe2_scan_arbitrage(chain=["ex", "div", "ex", "div"], budget=100)
    assert scanner.trade2.exchange.call_count == 2
    assert report["legs"][0]["fetched_at"] == report["legs"][2]["fetched_at"]
    assert report["net_profit_exalted"] == -5
    assert report["output_exalted"] == 95


def test_missing_book_and_snapshot_prices_are_gaps(scanner: Mock) -> None:
    scanner.trade2.exchange.side_effect = None
    scanner.trade2.exchange.return_value = TradeExchangeResponse(id="empty")
    report = trade_tools.poe2_scan_arbitrage(chain=["ex", "div", "c"])
    assert report["legs"][0]["rate"] is report["legs"][1]["spent"] is None
    assert report["net_profit_exalted"] is report["gold_cost"] is None
    scanner.trade2.exchange.reset_mock()
    report = trade_tools.poe2_scan_arbitrage(chain=["div", "c", "ex"], live_books=False)
    assert report["legs"][0]["fetched_at"] == report["fetched_at"]
    assert report["net_profit_exalted"] == 0
    gap = trade_tools.poe2_scan_arbitrage(chain=["div", "unknown"], live_books=False)
    assert gap["legs"][0]["rate"] is gap["net_profit_exalted"] is None
    scanner.trade2.exchange.assert_not_called()
    assert trade_tools.poe2_scan_arbitrage(chain=["ex"])["error_type"] == "ValueError"
