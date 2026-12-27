# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from pathlib import Path
from unittest.mock import Mock

import pytest

from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.crafting.pool import ModPoolEngine
from poe2brain.crafting.profit_pricing import quote_craft_market
from poe2brain.filters.neversink import STRICTNESS_TO_NEVERSINK_FILE, NeverSinkAdapter
from poe2brain.mcp import common
from poe2brain.mcp.filter_tools import execute_filter_restyle
from poe2brain.mcp.trade_tools import execute_price_check
from poe2brain.models.builds import ItemUpgradeDiff
from poe2brain.models.filters import StrictnessTier
from poe2brain.models.trade import PriceCheckResult, SaleType, TradeListing
from poe2brain.trade import economy_sources
from poe2brain.trade.economy import EconomyService
from poe2brain.trade.item_parser import parse_clipboard_item
from poe2brain.trade.link_builder import build_trade_link
from poe2brain.trade.price_plan import build_price_check_plan
from poe2brain.trade.trade2_client import Trade2Client, TradeSearchResponse


def test_conquerors_stash_variants_and_crafting_prices(monkeypatch):
    core = {"primary": "divine", "rates": {"exalted": 100}}

    def line(name, base, price, **extra):
        return dict(name=name, baseType=base, listingCount=8, primaryValue=price, **extra)

    snap = economy_sources._build_league_snapshot(
        league=DEFAULT_LEAGUE,
        fetched_at=1,
        scout_refs=[],
        scout_items=[],
        ninja_payloads={
            "Forgemarks": {
                "core": core,
                "items": [{"id": "crimson-iron", "name": "Crimson Iron"}],
                "lines": [{"id": "crimson-iron", "primaryValue": 0.12, "volumePrimaryValue": 2}],
            },
            "Expedition": {
                "core": core,
                "items": [{"id": "blazing-flux", "name": "Blazing Flux"}],
                "lines": [{"id": "blazing-flux", "primaryValue": 0.06, "volumePrimaryValue": 2}],
            },
        },
        ninja_item_payloads={
            "UniqueArmours": {
                "core": core,
                "lines": [
                    line("Blood Price", "Fierce Greathelm", 1),
                    line("Blood Price", "Fierce Greathelm", 0.5, corrupted=True),
                    line("Blood Price", "Runemastered Fierce Greathelm", 2),
                    line("Blood Price", "Fierce Greathelm", 3, variant="Foil"),
                ],
            },
            "PrecursorTablets": {
                "core": core,
                "lines": [
                    line("Abyss Tablet", "Abyss Tablet", 1, variant="Magic"),
                    line("Abyss Tablet", "Abyss Tablet", 2, variant="Rare"),
                ],
            },
        },
    )
    with EconomyService() as econ:
        monkeypatch.setattr(econ, "_ensure_snapshot", lambda *a, **kw: snap)
        assert "Forgemarks" in econ.ninja_exchange_types
        assert "PrecursorTablets" in econ.ninja_item_types
        prices = econ.get_crafting_price_snapshot().prices_ex
        assert prices["Crimson Iron"] == 12 and prices["Blazing Flux"] == 6
        for name, value in [
            ("Blood Price", 100),
            ("Blood Price (Corrupted)", 50),
            ("Blood Price Runemastered Fierce Greathelm", 200),
            ("Blood Price (Foil)", 300),
            ("abyss-tablet-rare", 200),
        ]:
            assert econ.get_price(name).exalted == value


def market():
    client = Mock(spec=Trade2Client)
    client.search.return_value = TradeSearchResponse(
        trade_url="https://example.org", id="test", total=100, result=["a", "b", "c"]
    )
    client.fetch.return_value = []
    client.parse_listings.return_value = [
        TradeListing(
            listing_id=str(i),
            base_type="Masterwork Trap",
            account_name=seller,
            price_amount=price,
            price_currency="exalted",
            price_exalted=price,
            sale_type=SaleType.SECURABLE,
        )
        for i, (seller, price) in enumerate([("one", 3), ("one", 4), ("two", 9)])
    ]
    return client


def test_base_sample_deduplicates_sellers_and_preserves_constraints():
    client = market()
    res = build_trade_link(
        base_type="Masterwork Trap",
        rarity="rare",
        min_ilvl=82,
        min_quality=21,
        min_sockets=2,
        fractured=True,
        desecrated=True,
        corrupted=False,
        fetch_sample=10,
        trade2_client=client,
    )
    assert res.total_matches == 100
    d = res.distribution
    assert (d.count_total, d.count_deduplicated, d.min_exalted, d.median_exalted) == (3, 2, 3, 6)
    query = client.search.call_args.args[0]["query"]
    assert query["type"] == "Masterwork Trap"
    assert query["filters"]["type_filters"]["filters"] == {
        "rarity": {"option": "rare"},
        "ilvl": {"min": 82},
        "quality": {"min": 21},
    }
    assert query["filters"]["equipment_filters"]["filters"]["total_augment_sockets"] == {"min": 2}
    for name, expected in (
        ("corrupted", "false"),
        ("fractured_item", "true"),
        ("desecrated", "true"),
    ):
        assert query["filters"]["misc_filters"]["filters"][name] == {"option": expected}
    client.search.return_value = TradeSearchResponse(
        trade_url="https://example.org", id="test", total=0, result=[]
    )
    assert (
        build_trade_link(
            base_type="Masterwork Trap", fetch_sample=10, trade2_client=client
        ).distribution
        is None
    )


def test_normal_base_paste_and_unique_roll_are_exact():
    raw = "Item Class: Bows\nRarity: Normal\nGemini Bow\n--------\nQuality: +21%\nItem Level: 81"
    query = build_price_check_plan(parse_clipboard_item(raw)).steps[0].payload["query"]
    assert query["type"] == "Gemini Bow"
    f = query["filters"]["type_filters"]["filters"]
    assert (
        f["quality"]["min"] == 21 and f["ilvl"]["min"] == 81 and f["rarity"]["option"] == "normal"
    )
    raw = (
        "Item Class: Helmets\nRarity: Unique\nBlood Price\nFierce Greathelm\n--------\n"
        "Item Level: 81\n--------\nAttacks gain added Physical damage "
        "equal to 20% of their Life Cost"
    )
    steps = build_price_check_plan(parse_clipboard_item(raw)).steps
    assert len(steps) == 1
    query = steps[0].payload["query"]
    assert query["name"] == "Blood Price"
    assert any(
        f["id"] == "explicit.stat_755071031" and f["value"]["min"] == 18
        for group in query["stats"]
        for f in group["filters"]
    )


def test_craft_market_uses_actual_tier_and_base():
    quotes = quote_craft_market(
        ModPoolEngine(),
        market(),
        "Stellar Amulet",
        80,
        ["T2 life"],
        DEFAULT_LEAGUE,
        {"Blazing Flux": 5, "Bloodvial of Rithva": 15, "Auric Gold": 35},
    )
    optional = quotes["optional_currency_exalted"]
    assert optional["Blazing Flux"] == 5 and optional["Bloodvial of Rithva"] == 15
    assert optional["Auric Gold"] == 35 and optional["Eternal Gold"] is None
    assert "Crimson Silver" not in optional and "Bloodvial of Eldra" not in optional
    assert quotes["base"]["sample_size"] == 2
    assert quotes["finished"]["query"]["query"]["stats"][0]["filters"] == [
        {"id": "explicit.stat_3299347043", "value": {"min": 120}}
    ]


@pytest.mark.parametrize(
    "brick,fit,verdict",
    [
        (True, "downgrade", "sell"),
        (False, "downgrade", "craft"),
        (False, "trade_off", "trade_off"),
    ],
)
def test_evaluator_preserves_build_requirements(monkeypatch, brick, fit, verdict):
    advisor = Mock()
    advisor.price_check_item.return_value = PriceCheckResult(
        recommended_market_value_exalted=25, craft_verdict="slam_or_craft"
    )
    service = Mock()
    service.diff_item.return_value = ItemUpgradeDiff(
        equipment_slot="Ring 1", is_brick=brick, item_fit={"verdict": fit}
    )
    monkeypatch.setattr(common, "get_build_service", lambda: service)
    monkeypatch.setattr(common, "ensure_pob_slot_loaded", Mock())
    monkeypatch.setattr(common, "get_trade_advisor", lambda: advisor)
    monkeypatch.setattr(common, "get_trade2_client", market)
    result = execute_price_check(
        "Item Class: Rings\nRarity: Rare\nFate Loop\nGold Ring\n--------\nItem Level: 80",
        league=DEFAULT_LEAGUE,
        roll_tolerance=0.9,
        securable_only=True,
        slot="buyer",
    )
    assert result["verdict"] == verdict
    assert result["clean_base"]["distribution"]["median_exalted"] == 6


def test_neversink_economy_preserves_actions_and_covers_build(monkeypatch, tmp_path: Path):
    adapter = NeverSinkAdapter()
    source = (
        'Show # $type->currency $tier->s\n\tBaseType == "Divine Orb"\n'
        "\tPlayAlertSound 6 300\n\tPlayEffect Red\n\tMinimapIcon 0 Red Star\n"
    )
    monkeypatch.setattr(adapter, "fetch_neversink_text", lambda tier: source)
    monkeypatch.setattr(
        adapter.generator,
        "collect_market_prices",
        lambda **kw: (
            {"Divine Orb": 100, "Bloodvial of Eldra": 200},
            {"Heavy Belt": (50, 300)},
            "test",
        ),
    )
    monkeypatch.setattr(common, "get_neversink_adapter", lambda: adapter)
    output = tmp_path / "branch.filter"
    result = execute_filter_restyle(
        source="uber_plus_strict",
        pob="archetype:ice_shot_deadeye",
        base_only=False,
        offline=True,
        out_path=str(output),
    )
    assert result["validation"]["valid"] and result["strictness"] == "uber_plus_strict"
    assert "6-UBER-PLUS" in STRICTNESS_TO_NEVERSINK_FILE[StrictnessTier.UBER_PLUS_STRICT]
    text = output.read_text()
    assert text.count("PlayAlertSound 6 300") >= 2 and "MinimapIcon 0 Red Star" in text
    for key in (
        "Bloodvial of Eldra",
        "Heavy Belt",
        "Prospero's Coin",
        "Quality > 20",
        "Sockets >= 2",
        "ItemLevel >= 81",
        "Ice Shot",
    ):
        assert key in text


def test_listing_fallback_for_named_unique_and_base(monkeypatch):
    snap = economy_sources._build_league_snapshot(
        league=DEFAULT_LEAGUE, fetched_at=1, scout_refs=[], scout_items=[], ninja_payloads={}
    )
    client = market()
    monkeypatch.setattr(Trade2Client, "search", client.search)
    monkeypatch.setattr(Trade2Client, "fetch", client.fetch)
    monkeypatch.setattr(Trade2Client, "parse_listings", client.parse_listings)
    with EconomyService() as econ:
        monkeypatch.setattr(econ, "_ensure_snapshot", lambda *a, **kw: snap)
        base = econ.get_price("Masterwork Trap", category="base")
        assert base.exalted == 6 and base.divine is None and base.total_matches == 100
        assert base.distribution.count_securable == 2
        query = client.search.call_args.args[0]["query"]
        assert query["filters"]["type_filters"]["filters"]["ilvl"] == {"min": 80}
        unique = econ.get_price("Blood Price", category="unique")
        assert unique.exalted == 6
        assert client.search.call_args.args[0]["query"]["name"] == "Blood Price"


def test_python_filter_accepts_pob_path_without_service():
    xml = Path(__file__).resolve().parents[1] / "benchmarks/fixtures/amazon_ice_shot.xml"
    result = NeverSinkAdapter().restyle_and_heal(
        'Show\n\tBaseType == "Divine Orb"\n', pob_code=str(xml)
    )
    assert result.build_context.main_skill == "Ice Shot"
    assert result.validation.valid
    assert "Bows" in result.build_context.weapon_filter_classes


@pytest.mark.parametrize("offline", [False, True])
def test_expired_default_bundle_uses_live_then_reports_stale_on_failure(monkeypatch, offline):
    old = economy_sources._build_league_snapshot(
        league=DEFAULT_LEAGUE, fetched_at=1, scout_refs=[], scout_items=[], ninja_payloads={}
    )
    live = Mock(return_value=([], [], {}, {}), side_effect=OSError if offline else None)
    monkeypatch.setattr("poe2brain.trade.economy.fetch_live_source_payloads", live)
    with EconomyService(now_fn=lambda: 5000, ttl_seconds=60) as econ:
        econ.remote_snapshot_manifest_url = "https://example.org/manifest"
        monkeypatch.setattr(econ, "_try_load_remote_snapshot", lambda league: old)
        assert econ.get_snapshot_freshness()["stale"] is offline
        live.assert_called_once()


def test_corrupted_only_is_not_a_clean_unique_quote(monkeypatch):
    snap = economy_sources._build_league_snapshot(
        league=DEFAULT_LEAGUE,
        fetched_at=1,
        scout_refs=[],
        scout_items=[],
        ninja_payloads={},
        ninja_item_payloads={
            "UniqueArmours": {
                "core": {"primary": "divine", "rates": {"exalted": 100}},
                "lines": [
                    dict(
                        name="Blood Price",
                        baseType="Fierce Greathelm",
                        detailsId="blood-price",
                        listingCount=5,
                        primaryValue=1,
                        corrupted=True,
                    )
                ],
            }
        },
    )
    with EconomyService() as econ:
        monkeypatch.setattr(econ, "_ensure_snapshot", lambda *a, **kw: snap)
        assert econ.get_price("Blood Price") is None
        assert econ.get_price("Blood Price (Corrupted)").exalted == 100
