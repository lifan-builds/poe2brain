# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Offline arbitrage replays. Prices are fixture values, not market quotes."""

import json
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.mcp import common, trade_tools
from poe2brain.models.trade import CurrencyQuote
from poe2brain.trade.arbitrage import (
    ArbitrageMechanism,
    ArbitrageOpportunity,
    ArbitrageScanner,
    compute_profit_per_10k_gold,
)
from poe2brain.trade.economy import (
    EconomyService,
    ReferenceRates,
    _LeagueSnapshot,
    _MergedMarketEntry,
)
from poe2brain.trade.finishing import gem_vaal_ev
from poe2brain.trade.trade2_client import (
    ExchangeOffer,
    Trade2Client,
    TradeExchangeResponse,
    TradeSearchResponse,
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


def test_e5511_two_sided_floor_and_raw_depth(scanner):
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


def test_drift_requires_one_day_of_history(scanner):
    snap = scanner.economy._ensure_snapshot.return_value
    snap.entries_by_id["divine"].item_id = 1
    history = [
        {"price_exalted": 220, "timestamp": snap.fetched_at},
        {"price_exalted": 200, "timestamp": snap.fetched_at - 86400},
    ]
    scanner.economy.get_price_history.return_value = {"history": history}
    report = scanner.scan(lane="pure_exchange", include_live_exchange=False)
    assert report.divine_exalted_drift_24h_pct == 10 and report.inflation_guard
    history.pop()
    assert (
        scanner.scan(lane="pure_exchange", include_live_exchange=False).divine_exalted_drift_24h_pct
        is None
    )


def test_live_stock_is_not_day_volume(scanner, monkeypatch):
    def order(*, have, want, **kwargs):
        a, b = (1, 27) if have == "divine" else (25, 1)
        offer = ExchangeOffer(
            listing_id=have,
            account_name=have,
            online=True,
            have_currency=have,
            want_currency=want,
            have_amount=a,
            want_amount=b,
            have_per_want=a / b,
            stock=50,
        )
        return TradeExchangeResponse(id=have, offers=[offer])

    monkeypatch.setattr(scanner.trade2, "exchange", order)

    def scan():
        return scanner.scan(lane="pure_exchange", exchange_pairs=[("divine", "chaos")])

    crossed = next(o for o in scan().opportunities if o.id.startswith("book_cross:"))
    assert crossed.min_leg_volume_divine == 150
    assert crossed.execution_depth_status == "public_stash_quotes"
    assert crossed.execution_effort.whispers == 2
    scanner.economy._ensure_snapshot.return_value.entries_by_id["chaos"].volume_divine = 20
    assert not scan().opportunities


def row(key, base, amount=5, currency="exalted", mods=(), implicit=(), **attrs):
    return {
        "id": key,
        "listing": {"price": {"amount": amount, "currency": currency}},
        "item": {
            "baseType": base,
            "ilvl": 82,
            "explicitMods": list(mods),
            "implicitMods": list(implicit),
            **attrs,
        },
    }


BOW = (
    "100% increased Physical Damage",
    "Adds 12 to 20 Fire Damage",
    "Adds 5 to 23 Lightning Damage",
)
RELOAD = "21% increased Reload speed"
ES = "30% increased maximum Energy Shield"
BODY = "40% increased Energy Shield from Equipped Body Armour"
LIFE = "+70 to maximum Life"
CHAOS = "+10% to Chaos Resistance"
PRICES = {
    "Preserved Jawbone": 120,
    "Preserved Collarbone": 50,
    "Omen of the Blackblooded": 10,
    "Omen of Sinistral Necromancy": 6,
    "Void Flux": 24,
    "Sovereign Alloy": 30,
    "Omen of Sinistral Crystallisation": 35,
    "Omen of Sinistral Exaltation": 12,
    "Omen of the Sovereign": 2,
}


def craft(scanner, kind, base, finished, **extra):
    play = dict(kind=kind, base=base, finished=finished, prices_ex=PRICES) | extra
    report = scanner.scan(lane="light_craft", light_crafts=[play])
    return report, report.verification_receipt["light_crafts"][0]


@pytest.mark.parametrize(
    ("kind", "base", "mods", "exit_mods", "amount"),
    [
        ("es_amulet", "Solar Amulet", [ES], [ES, BODY], 4),
        (
            "void_flux",
            "Amethyst Ring",
            [LIFE, "+41% to Fire Resistance"],
            [LIFE, "+23% to Chaos Resistance"],
            10,
        ),
        ("reload_crossbow", "Siege Crossbow", BOW, [*BOW, RELOAD], 15),
    ],
)
def test_e5573_chaos_cheaper_than_exalted_and_divine(scanner, kind, base, mods, exit_mods, amount):
    implicit = [CHAOS] if kind == "void_flux" else []
    source = row("input", base, mods=mods, implicit=implicit)
    finished = [
        row(currency, base, price, currency, exit_mods, implicit)
        for currency, price in [("divine", 1), ("exalted", 180), ("chaos", amount)]
    ]
    report, receipt = craft(scanner, kind, source, finished)
    assert receipt["floor_currency"] == "chaos"
    assert receipt["finished_floor_ex"] == amount * 8
    assert receipt["matching_comps"] == 3
    if kind == "void_flux":
        assert receipt["chaos_floor"] == 34
        assert report.opportunities[0].gross_profit_exalted == 51
    else:
        assert report.rejection_counts["profit_or_roi"] == 1 and not report.opportunities


@pytest.mark.parametrize(
    "bad",
    [
        {"baseType": "Trarthan Cannon"},
        {"implicitMods": ["Cannot load or fire Ammunition"]},
        *[
            {"extended": {"hashes": {"implicit": [[f"implicit.stat_{stat}", [0]]]}}}
            for stat in (1980802737, 1544773869, 2250681686, 3663551379)
        ],
        {"implicitMods": [{"description": "Grenade modifier", "hash": "implicit.stat_1980802737"}]},
    ],
)
def test_e5573_no_grenade_on_either_side(scanner, bad):
    def bow(key, attrs):
        return row(
            key, "Siege Crossbow", 200, mods=BOW if key == "input" else [*BOW, RELOAD], **attrs
        )

    _, receipt = craft(scanner, "reload_crossbow", bow("input", bad), [bow("out", {})])
    assert receipt["rejection"] == "grenade_only"
    _, receipt = craft(scanner, "reload_crossbow", bow("input", {}), [bow("out", bad)])
    assert receipt["rejection"] == "no_matching_comp"


def test_live_finished_query_drops_currency_and_mismatched_bases(scanner, monkeypatch):
    payload = {
        "query": {
            "filters": {
                "trade_filters": {
                    "filters": {
                        "price": {"option": "exalted_divine", "min": 100},
                        "account": {"input": "someone"},
                    }
                }
            }
        }
    }

    def search(body, **kwargs):
        assert body["query"]["filters"]["trade_filters"]["filters"] == {}
        assert body["query"]["type"] == "Siege Crossbow"
        return TradeSearchResponse(id="test", trade_url="test", result=["1", "2"], total=2)

    monkeypatch.setattr(scanner.trade2, "search", search)
    monkeypatch.setattr(
        scanner.trade2,
        "fetch",
        lambda *a, **kw: [
            row("1", "Gemini Crossbow", 1, "chaos", [*BOW, RELOAD]),
            row("2", "Siege Crossbow", 15, "chaos", [*BOW, RELOAD]),
        ],
    )
    _, receipt = craft(
        scanner,
        "reload_crossbow",
        row("in", "Siege Crossbow", mods=BOW),
        None,
        finished_query=payload,
    )
    assert receipt["finished_floor_ex"] == 120 and receipt["matching_comps"] == 1


@pytest.mark.parametrize(
    ("level", "implicit", "res"), [(81, 10, 41), (82, 9, 41), (82, 10, 40), (82, 13, 38)]
)
def test_void_flux_rejects_lower_tier_even_if_max_roll_could_hit(scanner, level, implicit, res):
    ring = row(
        "r",
        "Amethyst Ring",
        mods=[LIFE, f"+{res}% to Cold Resistance"],
        implicit=[f"+{implicit}% to Chaos Resistance"],
        ilvl=level,
    )
    _, receipt = craft(scanner, "void_flux", ring, [])
    assert receipt["rejection"] == "flux_tier"


@pytest.mark.parametrize(
    ("first", "second", "passes"), [(39, 40, False), (39, 41, True), (40, 40, True)]
)
def test_sovereign_floors_each_explicit_and_locks_both_slams(scanner, first, second, passes):
    base = row(
        "a",
        "Amethyst Ring",
        mods=[LIFE, f"+{first}% to Fire Resistance", f"+{second}% to Cold Resistance"],
        implicit=[CHAOS],
    )
    comp = row(
        "b",
        "Amethyst Ring",
        3,
        "divine",
        [
            "+50% to Fire Resistance",
            "+45% to Cold Resistance",
            "+15% to Lightning and Chaos Resistances",
        ],
        [CHAOS],
    )
    report, receipt = craft(scanner, "sovereign_alloy", base, [comp], hit_probability=0.75)
    assert receipt["total_floor"] == 10 + first * 120 // 100 + second * 120 // 100 + 2 * 15
    assert receipt["chaos_floor"] == 25
    if not passes:
        assert receipt["rejection"] == "sovereign_floor"
        return
    assert receipt["materials"]["Omen of Sinistral Exaltation"] == 2
    assert receipt["material_ex"] == 35 + 30 + 2 * (1 + 12) + 2 + 50
    assert report.opportunities[0].input_cost_exalted == 148


def gem(key, level, price, quality=20, sockets=5):
    return row(
        key,
        "Spark",
        price,
        frameType=4,
        corrupted=level == 21,
        sockets=[{}] * sockets,
        properties=[
            {"name": "Level", "values": [[str(level), 0]]},
            {"name": "Quality", "values": [[str(quality), 0]]},
        ],
    )


@pytest.mark.parametrize("level", [18, 19])
def test_e5480_level_20_uncut_only_on_vaal_hit(scanner, level):
    report, receipt = craft(
        scanner,
        "gem_vaal",
        gem("base", level, 194),
        [gem("exit", 21, 2400)],
        prices_ex={"Vaal Orb": 2, "Uncut Skill Gem Lv20": 657},
    )
    opp = report.opportunities[0]
    assert "Lv21 6L 20Q" in opp.steps[-1]
    assert opp.input_cost_exalted == 196 + 657 / 8
    assert opp.gross_profit_exalted == (2400 - 657) / 8 - 196
    assert receipt["sensitivity"][1]["profit_ex"] == pytest.approx(0.08 * (2400 - 657) - 196)
    assert receipt["sensitivity"][1]["profit_ex"] < 0
    assert gem_vaal_ev(194, 2, 900, 2400)["profit_ex"] < 0
    resale = gem_vaal_ev(194, 2, 657, 2400, hit_probability=0.08, residual_value=70)
    assert resale["profit_ex"] == pytest.approx(0.08 * (2400 - 657) + 0.92 * 70 - 196)
    assert resale["sensitivity"][1]["zero_residual_profit_ex"] < 0


@pytest.mark.parametrize("bad", [gem("g", 20, 10), gem("g", 18, 10, 19), gem("g", 19, 10, 20, 4)])
def test_gem_requires_prepared_base(scanner, bad):
    assert craft(scanner, "gem_vaal", bad, [])[1]["rejection"] == "gem_base"


def test_gem_requires_exact_level_20_market_quote(scanner):
    snap = scanner.economy._ensure_snapshot.return_value
    add(snap, "uncut-skill-gem-19", 1, 200)
    play = dict(
        kind="gem_vaal",
        base=gem("in", 19, 194),
        finished=[gem("out", 21, 2400)],
        prices_ex={"Vaal Orb": 2},
    )
    assert craft(scanner, **play)[1]["rejection"] == "missing_uncut_20_price"
    add(snap, "uncut-skill-gem-20", 900, 200)
    snap.entries_by_id["uncut-skill-gem-20"].category = "uncutgems"
    report, receipt = craft(scanner, **play)
    assert receipt["uncut_20_ex"] == 900 and receipt["profit_ex"] < 0
    assert not report.opportunities


def test_missing_chaos_rate_cannot_promote_the_more_expensive_exit(scanner):
    scanner.economy._ensure_snapshot.return_value.rates.chaos_exalted = None
    report, receipt = craft(
        scanner,
        "es_amulet",
        row("in", "Solar Amulet", mods=[ES]),
        [
            row("ex", "Solar Amulet", 160, "exalted", [ES, BODY]),
            row("cheap", "Solar Amulet", 4, "chaos", [ES, BODY]),
        ],
    )
    assert receipt["rejection"] == "missing_currency_rate"
    assert not report.opportunities


def test_flux_rejects_subfloor_finished_ring_and_mixed_sources(scanner):
    base = row("in", "Amethyst Ring", mods=[LIFE, "+41% to Fire Resistance"], implicit=[CHAOS])
    comp = row("out", "Amethyst Ring", 10, "chaos", [LIFE, "+22% to Chaos Resistance"], [CHAOS])
    assert craft(scanner, "void_flux", base, [comp])[1]["rejection"] == "no_matching_comp"
    base["item"]["explicitMods"].append("+38% to Cold Resistance")
    assert craft(scanner, "void_flux", base, [comp])[1]["rejection"] == "flux_tier"


def test_e5486_e5487_click_ranking_and_per_lane_caps(scanner, monkeypatch):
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


def test_cli_mcp_default_lane_and_receipts(scanner, monkeypatch):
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
