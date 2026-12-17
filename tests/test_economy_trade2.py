# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from poe2brain.config import DEFAULT_LEAGUE, USER_AGENT
from poe2brain.http import GGGRateLimiter, Poe2HttpClient
from poe2brain.models.items import ModDomain
from poe2brain.models.trade import PriceCheckResult, SaleType
from poe2brain.trade.economy import EconomyService
from poe2brain.trade.item_parser import trade2_fetch_to_pob2_text
from poe2brain.trade.trade2_client import (
    DetailedPriceCheckResult,
    Trade2Client,
    build_trade_url,
    extract_rune_sockets,
    parse_fetch_item,
    strip_wiki_markup,
    summarize_price_check,
)


def test_strip_poe2_wiki_markup() -> None:
    assert strip_wiki_markup("+142 to [MaximumLife|maximum Life]") == "+142 to maximum Life"
    assert strip_wiki_markup("27% increased [Physical] Damage") == "27% increased Physical Damage"
    assert (
        strip_wiki_markup("[ManaLeech|Leeches] 5.62% of [Physical|Physical] Damage as Mana")
        == "Leeches 5.62% of Physical Damage as Mana"
    )
    assert (
        strip_wiki_markup("+16% to all [ElementalDamage|Elemental] [Resistances]")
        == "+16% to all Elemental Resistances"
    )


def test_parse_fetch_item_desecrated_in_explicit_and_rune_sockets() -> None:
    raw_item: dict[str, Any] = {
        "realm": "poe2",
        "league": "Forbidden Rites",
        "name": "Honour Mark",
        "typeLine": "Dualstring Bow",
        "baseType": "Dualstring Bow",
        "rarity": "Rare",
        "ilvl": 82,
        "identified": True,
        "corrupted": False,
        "sanctified": True,
        "sockets": [{"group": 0, "type": "rune"}, {"group": 1, "type": "rune"}],
        "properties": [
            {"name": "Bows", "values": [], "displayMode": 0},
            {"name": "[Quality]", "values": [["+20%", 1]], "displayMode": 0},
            {
                "name": "[AttacksPerSecond|Attacks per Second]",
                "values": [["1.45", 1]],
                "displayMode": 0,
            },
        ],
        "requirements": [
            {"name": "Level", "values": [["78", 0]], "displayMode": 0},
            {"name": "[Dexterity|Dex]", "values": [["165", 0]], "displayMode": 0},
        ],
        "runeMods": [
            {
                "description": "Bonded: +15% to [Chaos] [Resistances|Resistance]",
                "domain": "augment",
                "hash": "stat.rune.stat_111",
            }
        ],
        "implicitMods": [
            {
                "description": "Bow Attacks fire an additional [Projectile|Arrow]",
                "domain": "implicit",
                "hash": "stat.implicit.stat_222",
            }
        ],
        "explicitMods": [
            {
                "description": "148% increased [Physical] Damage",
                "domain": "explicit",
                "hash": "stat.explicit.stat_1509134228",
                "mods": [
                    {
                        "name": "Merciless",
                        "tier": "P1",
                        "level": 82,
                        "magnitudes": [{"min": "140", "max": "159"}],
                    }
                ],
            },
            {
                "description": "[ManaLeech|Leeches] 5.62% of [Physical|Physical] Damage as Mana",
                "flags": {"desecrated": True},
                "domain": "desecrated",
                "hash": "stat.desecrated.stat_669069897",
                "mods": [
                    {
                        "name": "of the Parched",
                        "tier": "S4",
                        "level": 21,
                        "magnitudes": [{"min": "5", "max": "5.9"}],
                    }
                ],
            },
            {
                "description": "+32% to [CriticalHit|Critical Damage Bonus]",
                "flags": {"fractured": True},
                "domain": "fractured",
                "hash": "stat.fractured.stat_3556824919",
                "mods": [
                    {
                        "name": "of Destruction",
                        "tier": "S1",
                        "level": 74,
                        "magnitudes": [{"min": "30", "max": "35"}],
                    }
                ],
            },
        ],
        "extended": {"dps": 412.5, "pdps": 390.0, "edps": 22.5},
    }

    assert extract_rune_sockets(raw_item) == 2
    parsed = parse_fetch_item(raw_item)
    assert parsed.name == "Honour Mark"
    assert parsed.base_type == "Dualstring Bow"
    assert parsed.rune_sockets == 2
    assert parsed.quality == 20
    assert parsed.sanctified is True
    assert parsed.fractured is True
    assert parsed.requirements.level == 78
    assert parsed.requirements.dexterity == 165
    assert parsed.physical_dps == 390.0

    by_domain = {m.domain: m for m in parsed.mods}
    assert ModDomain.DESECRATED in by_domain
    assert by_domain[ModDomain.DESECRATED].raw_text == "Leeches 5.62% of Physical Damage as Mana"
    assert by_domain[ModDomain.DESECRATED].trade_stat_ids == ["desecrated.stat_669069897"]

    assert ModDomain.FRACTURED in by_domain
    assert by_domain[ModDomain.FRACTURED].raw_text == "+32% to Critical Damage Bonus"

    assert ModDomain.RUNE in by_domain
    assert by_domain[ModDomain.RUNE].bonded is True
    assert "[" not in by_domain[ModDomain.RUNE].raw_text


def _make_raw_fetch_entry(
    listing_id: str,
    *,
    account: str,
    amount: float,
    currency: str = "exalted",
    fee: int | None = None,
    whisper: str | None = None,
    online: bool = False,
) -> dict[str, Any]:
    listing_obj: dict[str, Any] = {
        "indexed": "2026-11-23T01:00:00Z",
        "price": {"type": "~b/o", "amount": amount, "currency": currency},
        "account": {
            "name": account,
            "online": {"league": "Forbidden Rites"} if online else None,
        },
    }
    if fee is not None:
        listing_obj["fee"] = fee
    if whisper is not None:
        listing_obj["whisper"] = whisper

    return {
        "id": listing_id,
        "listing": listing_obj,
        "item": {
            "name": "Storm Torc",
            "baseType": "Solar Amulet",
            "rarity": "Rare",
            "ilvl": 82,
            "identified": True,
            "sockets": [{"group": 0, "type": "rune"}],
            "implicitMods": [
                {
                    "description": "+15 to [Spirit]",
                    "domain": "implicit",
                    "hash": "stat.implicit.stat_1",
                }
            ],
            "explicitMods": [
                {
                    "description": "+42 to [Spirit]",
                    "domain": "explicit",
                    "hash": "stat.explicit.stat_2",
                }
            ],
        },
    }


@pytest.mark.parametrize(
    ("name", "base", "skill", "with_rune"),
    [
        ("Hate Scratch", "Attuned Wand", "Mana Drain", False),
        ("Soul Gnarl", "Withered Wand", "Chaos Bolt", True),
    ],
)
def test_wand_granted_skill_and_actual_augment(
    name: str, base: str, skill: str, with_rune: bool
) -> None:
    raw = _make_raw_fetch_entry("wand", account="seller", amount=8, fee=48359)
    item = raw["item"] = {
        "name": name,
        "baseType": base,
        "typeLine": base,
        "rarity": "Rare",
        "sockets": [],
        "socketedItems": [{"baseType": skill, "frameType": 4, "frameTypeId": "Gem"}],
        "grantedSkills": [{"name": "Grants Skill", "values": [[f"Level 18 {skill}", 25]]}],
    }
    if with_rune:
        item["sockets"].append({"group": 0, "type": "rune"})
        item["socketedItems"].append({"socket": 0, "baseType": "Greater Iron Rune", "frameType": 5})

    parsed = parse_fetch_item(item)
    assert parsed.granted_skills == [f"Level 18 {skill}"]
    assert parsed.rune_sockets == int(with_rune)
    with Trade2Client() as client:
        listing = client.parse_listing(raw, currency_rates={"exalted": 1.0})
    assert listing is not None and listing.pob_item_text is not None
    for text in (trade2_fetch_to_pob2_text(raw), listing.pob_item_text):
        assert text.count(f"Grants Skill: Level 18 {skill}") == 1
        assert "Implicits: 1" in text
        assert f"Rune: {skill}" not in text
        if with_rune:
            assert "Sockets: S\nRune: Greater Iron Rune\n" in text
            assert text.count("Rune:") == 1
        else:
            assert "Sockets:" not in text


def test_securable_vs_whisper_split_and_price_fixer_deduplication() -> None:
    client = Trade2Client()
    try:
        raw_entries = [
            _make_raw_fetch_entry(
                "fix1", account="WallFixer#9999", amount=2.0, whisper="@Fix hi", online=True
            ),
            _make_raw_fetch_entry(
                "fix2", account="WallFixer#9999", amount=2.0, whisper="@Fix hi", online=True
            ),
            _make_raw_fetch_entry(
                "fix3", account="WallFixer#9999", amount=2.5, whisper="@Fix hi", online=True
            ),
            _make_raw_fetch_entry(
                "fix4", account="wallfixer#9999", amount=3.0, whisper="@Fix hi", online=True
            ),
            _make_raw_fetch_entry(
                "real1", account="MerchantA#1001", amount=48.0, fee=14200, online=False
            ),
            _make_raw_fetch_entry(
                "real2", account="MerchantB#1002", amount=50.0, fee=15100, online=False
            ),
            _make_raw_fetch_entry(
                "real3", account="TraderC#1003", amount=52.0, whisper="@TraderC buy", online=True
            ),
            _make_raw_fetch_entry(
                "real4", account="MerchantD#1004", amount=55.0, fee=16800, online=True
            ),
        ]

        listings = client.parse_listings(
            raw_entries,
            league="Forbidden Rites",
            currency_rates={"exalted": 1.0, "divine": 450.0},
        )
        assert len(listings) == 8

        result = summarize_price_check(
            listings,
            league="Forbidden Rites",
            query_id="q_solar_123",
            total_matches=42,
            divine_exalted=450.0,
        )
        assert isinstance(result, PriceCheckResult)
        assert isinstance(result, DetailedPriceCheckResult)
        assert (
            result.trade_url
            == "https://www.pathofexile.com/trade2/search/poe2/Forbidden%20Rites/q_solar_123"
        )
        assert result.distribution.count_total == 8
        assert result.distribution.count_deduplicated == 5
        assert result.distribution.count_securable == 3
        assert result.distribution.count_whisper == 2
        assert result.distribution.securable_min_exalted == 48.0
        assert result.distribution.securable_median_exalted == 50.0

        sec0 = result.securable_listings[0]
        assert sec0.sale_type == SaleType.SECURABLE
        assert sec0.is_instant_buyout is True
        assert sec0.fee == 14200
        assert sec0.online is False
        assert sec0.pob_item_text is not None and "Sockets: S" in sec0.pob_item_text

        assert all(
            w.sale_type == SaleType.WHISPER and not w.is_instant_buyout
            for w in result.whisper_listings
        )

        assert len(result.fixer_warnings) == 2
        assert any("WallFixer#9999" in w for w in result.fixer_warnings)
        assert any("Instant Buyout floor" in w for w in result.fixer_warnings)

        assert result.min_exalted == 2.0
        assert result.p10_exalted is not None and result.p10_exalted > 2.0
        assert result.median_exalted == 50.0
        assert result.iqr_mean_exalted == pytest.approx(51.0)
        assert result.valued_at.utcoffset().total_seconds() == 0
        assert any(listing.indexed_at == "2026-11-23T01:00:00Z" for listing in result.listings)
        assert result.estimated_exalted == pytest.approx(51.0)
        assert result.estimated_divine == pytest.approx(51.0 / 450.0, rel=1e-3)
        assert result.iqr_mean_divine == result.estimated_divine
    finally:
        client.close()


@pytest.mark.parametrize("partial", [True, False])
def test_unpriced_listings_do_not_acquire_an_exalted_or_divine_estimate(
    tmp_path: Path, partial: bool
) -> None:
    def unavailable(request: httpx.Request) -> httpx.Response:
        if partial:
            refs = [{"ApiId": "artificers-orb", "RelativePrice": 2}]
            return httpx.Response(
                200, json=refs if "ReferenceCurrencies" in request.url.path else []
            )
        return httpx.Response(503)

    http = Poe2HttpClient(sync_transport=httpx.MockTransport(unavailable))
    try:
        econ = EconomyService(http_client=http, cache_dir=tmp_path, ninja_exchange_types=())
        client = Trade2Client(http_client=http, economy=econ)
        rows = [
            _make_raw_fetch_entry("ex", account="A", amount=3, currency="exalted", fee=4),
            _make_raw_fetch_entry("div", account="B", amount=1, currency="divine", fee=8),
            _make_raw_fetch_entry("missing", account="C", amount=1, currency="unpriced-orb", fee=8),
        ]
        listings = client.parse_listings(rows)
        assert [listing.price_exalted for listing in listings] == [3]
        result = summarize_price_check(listings)
        assert result.estimated_exalted == 3
        assert result.estimated_divine is None
    finally:
        http.close()


def test_trade2_rate_limiter_respect_batch_fetch_and_4h_static_cache(tmp_path: Path) -> None:
    clock_now = 1000.0
    slept: list[float] = []
    fetch_batches: list[list[str]] = []
    static_hits = 0
    seen_search_statuses: list[str] = []

    def fake_clock() -> float:
        return clock_now

    def fake_sleep(seconds: float) -> None:
        nonlocal clock_now
        slept.append(seconds)
        clock_now += seconds

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal static_hits
        assert request.headers["User-Agent"] == USER_AGENT
        path = request.url.path

        if path == "/api/trade2/data/leagues":
            static_hits += 1
            return httpx.Response(
                200,
                json={
                    "result": [
                        {"id": "Forbidden Rites", "realm": "poe2", "text": "Forbidden Rites"}
                    ]
                },
            )

        if path.startswith("/api/trade2/search/poe2/"):
            import json as _json

            payload = _json.loads(request.content.decode("utf-8"))
            seen_search_statuses.append(payload["query"]["status"]["option"])
            ids = [f"id_{i}" for i in range(23)]
            return httpx.Response(
                200,
                headers={
                    "X-Rate-Limit-Policy": "trade-search-request-limit",
                    "X-Rate-Limit-Rules": "Ip",
                    "X-Rate-Limit-Ip": "5:10:60",
                    "X-Rate-Limit-Ip-State": "5:10:0",
                },
                json={"id": "search_xyz", "complexity": 4, "result": ids, "total": 23},
            )

        if path.startswith("/api/trade2/fetch/"):
            batch_ids = path.removeprefix("/api/trade2/fetch/").split(",")
            fetch_batches.append(batch_ids)
            assert len(batch_ids) <= 10
            assert request.url.params.get("realm") == "poe2"
            assert request.url.params.get("query") == "search_xyz"
            entries = [
                _make_raw_fetch_entry(item_id, account=f"Acct#{item_id}", amount=10.0, fee=5000)
                for item_id in batch_ids
            ]
            return httpx.Response(
                200,
                headers={
                    "X-Rate-Limit-Policy": "trade-fetch-request-limit",
                    "X-Rate-Limit-Ip": "12:4:10",
                    "X-Rate-Limit-Ip-State": "1:4:0",
                },
                json={"result": entries},
            )

        raise AssertionError(f"Unexpected request path: {path}")

    limiter = GGGRateLimiter(safety_buffer=1.0, clock=fake_clock, sleep_sync=fake_sleep)
    http_client = Poe2HttpClient(
        rate_limiter=limiter,
        sync_transport=httpx.MockTransport(handler),
    )
    epoch = 50_000.0
    tclient = Trade2Client(
        http_client=http_client,
        cache_dir=tmp_path,
        now_fn=lambda: epoch,
    )
    try:
        lg1 = tclient.get_data_leagues()
        epoch += 3600.0  # +1h -> still cached
        lg2 = tclient.get_data_leagues()
        assert lg1 == lg2 and static_hits == 1
        epoch += 15_000.0  # >4h -> refreshes
        _ = tclient.get_data_leagues()
        assert static_hits == 2

        s1 = tclient.search({"type": "Solar Amulet"}, league="Forbidden Rites")
        assert seen_search_statuses == ["securable"]
        assert s1.trade_url == build_trade_url("Forbidden Rites", "search_xyz")
        fetched = tclient.fetch(s1.result, query_id=s1.id, max_items=23)
        assert len(fetched) == 23
        assert [len(b) for b in fetch_batches] == [10, 10, 3]

        # Prior search returned 5:10:0 on 5:10:60 -> next search sleeps 10s + 1s buffer;
        # explicit securable_only=False falls back to "available"
        _ = tclient.search({"type": "Solar Amulet"}, league="Forbidden Rites", securable_only=False)
        assert seen_search_statuses == ["securable", "available"]
        assert slept == [pytest.approx(11.0)]
    finally:
        http_client.close()


def test_economy_service_normalization_bulk_zero_guard_and_no_stash_url(tmp_path: Path) -> None:
    requested_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_urls.append(str(request.url))
        assert "/stash/" not in request.url.path
        path = request.url.path

        if path == "/poe2/Leagues":
            return httpx.Response(
                200,
                json=[
                    {
                        "Value": "Forbidden Rites",
                        "ShortName": "forbiddenrites",
                        "IsCurrent": True,
                        "DivinePrice": 450.0,
                        "ChaosDivinePrice": 12.5,
                        "BaseCurrencyApiId": "exalted",
                    }
                ],
            )
        if path == "/poe2/Leagues/Forbidden Rites/ReferenceCurrencies":
            assert b"Forbidden%20Rites" in request.url.raw_path
            return httpx.Response(
                200,
                json=[
                    {"ApiId": "exalted", "Text": "Exalted Orb", "RelativePrice": 1.0},
                    {"ApiId": "chaos", "Text": "Chaos Orb", "RelativePrice": 36.0},
                    {"ApiId": "divine", "Text": "Divine Orb", "RelativePrice": 450.0},
                ],
            )
        if path == "/poe2/Leagues/Forbidden Rites/Items":
            return httpx.Response(
                200,
                json=[
                    {
                        "ItemId": 1,
                        "CategoryApiId": "currency",
                        "ApiId": "exalted",
                        "Text": "Exalted Orb",
                        "CurrentPrice": 1.0,
                    },
                    {
                        "ItemId": 2,
                        "CategoryApiId": "currency",
                        "ApiId": "chaos",
                        "Text": "Chaos Orb",
                        "CurrentPrice": 36.0,
                    },
                    {
                        "ItemId": 3,
                        "CategoryApiId": "currency",
                        "ApiId": "divine",
                        "Text": "Divine Orb",
                        "CurrentPrice": 450.0,
                    },
                    {
                        "ItemId": 4,
                        "CategoryApiId": "currency",
                        "ApiId": "perfect-exalted-orb",
                        "Text": "Perfect Exalted Orb",
                        "CurrentPrice": 90.0,
                    },
                    {
                        "ItemId": 5,
                        "CategoryApiId": "ritual",
                        "ApiId": "omen-of-whittling",
                        "Text": "Omen of Whittling",
                        "CurrentPrice": 1400.0,
                    },
                    {
                        "ItemId": 6,
                        "CategoryApiId": "verisium",
                        "ApiId": "mutated-verisium",
                        "Text": "Mutated Verisium",
                        "CurrentPrice": 0,
                    },
                    {
                        "ItemId": 99,
                        "CategoryApiId": "accessory",
                        "ApiId": None,
                        "Name": "Astramentis",
                        "Type": "Stellar Amulet",
                        "Text": "Astramentis Stellar Amulet",
                        "CurrentPrice": 45000.0,
                    },
                ],
            )
        if path == "/poe2/Leagues/Forbidden Rites/Uniques/ByCategory":
            return httpx.Response(
                200,
                json={
                    "CurrentPage": 1,
                    "Pages": 1,
                    "Total": 1,
                    "Items": [
                        {
                            "ItemId": 99,
                            "Name": "Astramentis",
                            "Type": "Stellar Amulet",
                            "CategoryApiId": "accessory",
                            "CurrentPrice": 45000.0,
                            "CurrentQuantity": 40,
                            "IsChanceable": True,
                            "PriceLogs": [
                                {"Price": 40000.0, "Time": "2026-11-16T00:00:00Z"},
                                {"Price": 45000.0, "Time": "2026-11-23T00:00:00Z"},
                            ],
                        }
                    ],
                },
            )
        if path == "/poe2/api/economy/exchange/current/overview":
            extype = request.url.params.get("type")
            if extype == "Currency":
                return httpx.Response(
                    200,
                    json={
                        "core": {"primary": "divine", "rates": {"exalted": 450.0, "chaos": 12.5}},
                        "lines": [
                            {
                                "id": "divine",
                                "primaryValue": 1.0,
                                "volumePrimaryValue": 8000.0,
                                "maxVolumeCurrency": "exalted",
                                "sparkline": {"totalChange": 5.0},
                            },
                            {
                                "id": "chaos",
                                "primaryValue": 0.08,
                                "volumePrimaryValue": 3200.0,
                                "maxVolumeCurrency": "divine",
                                "sparkline": {"totalChange": -2.0},
                            },
                            {
                                "id": "perfect-exalted-orb",
                                "primaryValue": 0.25,
                                "volumePrimaryValue": 120.0,
                                "maxVolumeCurrency": "divine",
                                "sparkline": {"totalChange": 28.5},
                            },
                        ],
                        "items": [
                            {"id": "divine", "name": "Divine Orb", "detailsId": "divine-orb"},
                            {"id": "chaos", "name": "Chaos Orb", "detailsId": "chaos-orb"},
                            {
                                "id": "perfect-exalted-orb",
                                "name": "Perfect Exalted Orb",
                                "detailsId": "perfect-exalted-orb",
                            },
                        ],
                    },
                )
            if extype == "Ritual":
                return httpx.Response(
                    200,
                    json={
                        "core": {"primary": "divine", "rates": {"exalted": 450.0, "chaos": 12.5}},
                        "lines": [
                            {
                                "id": "omen-of-whittling",
                                "primaryValue": 4.0,
                                "volumePrimaryValue": 55.0,
                                "maxVolumeCurrency": "divine",
                                "sparkline": {"totalChange": 18.0},
                            },
                        ],
                        "items": [
                            {
                                "id": "omen-of-whittling",
                                "name": "Omen of Whittling",
                                "detailsId": "omen-of-whittling",
                            },
                        ],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "core": {"primary": "divine", "rates": {"exalted": 450.0, "chaos": 12.5}},
                    "lines": [],
                    "items": [],
                },
            )

        raise AssertionError(f"Unexpected path: {path}")

    http_client = Poe2HttpClient(sync_transport=httpx.MockTransport(handler))
    econ = EconomyService(
        http_client=http_client,
        cache_dir=tmp_path,
        ninja_exchange_types=("Currency", "Ritual"),
    )
    try:
        with pytest.raises(ValueError, match="stash"):
            econ._ninja_url("/economy/stash/current/currency/overview")

        leagues = econ.list_leagues()
        assert leagues[0].id == "Forbidden Rites"
        assert leagues[0].base_currency == "exalted"

        rates = econ.get_reference_rates("Forbidden Rites")
        assert rates.exalted == 1.0
        assert rates.divine_exalted == pytest.approx(450.0)
        assert rates.chaos_exalted == pytest.approx(36.0)

        ex_quote = econ.get_price("exalted", "Forbidden Rites")
        div_quote = econ.get_price("Divine Orb", "Forbidden Rites")
        omen_quote = econ.get_price("omen_whittling", "Forbidden Rites")
        uniq_quote = econ.get_price("astramentis", "Forbidden Rites")

        assert ex_quote is not None and ex_quote.exalted == 1.0
        assert div_quote is not None and div_quote.divine == pytest.approx(1.0)
        assert omen_quote is not None
        assert omen_quote.exalted == pytest.approx(1800.0)  # 4.0 div * 450 ex
        assert omen_quote.chaos == pytest.approx(50.0)
        assert omen_quote.divine == pytest.approx(4.0)
        assert uniq_quote is not None and uniq_quote.divine == pytest.approx(100.0)

        bulk = econ.get_bulk_crafting_prices("Forbidden Rites")
        assert bulk["exalted"] is not None and bulk["exalted"].exalted == 1.0
        assert bulk["exalted_perfect"] is not None and bulk[
            "exalted_perfect"
        ].exalted == pytest.approx(112.5)
        assert bulk["mutated-verisium"] is None
        assert bulk["omen-of-homogenising-exaltation"] is None
        assert bulk["recombinator"] is None
        assert all(q is None or q.exalted > 0 for q in bulk.values())

        opps = econ.scan_market_opportunities("Forbidden Rites", min_volume_divine=5.0)
        kinds = {o.kind for o in opps}
        assert "high_volume_mover" in kinds
        assert "cross_source_spread" in kinds
        assert "chanceable_unique" in kinds
        assert all("/stash/" not in u for u in requested_urls)
    finally:
        http_client.close()


def test_trade2_exchange_defaults_status_to_securable(tmp_path: Path) -> None:
    import asyncio
    import json as _json

    from poe2brain.trade import ArbitrageOpportunity, ArbitrageScanner, ArbitrageScanReport

    assert ArbitrageScanner is not None
    assert ArbitrageScanReport is not None
    assert ArbitrageOpportunity is not None

    seen_exchange_statuses: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/api/trade2/exchange/poe2/"):
            payload = _json.loads(request.content.decode("utf-8"))
            seen_exchange_statuses.append(payload["query"]["status"]["option"])
            return httpx.Response(
                200,
                json={"id": "exch_123", "total": 4, "result": {}},
            )
        raise AssertionError(f"Unexpected path: {request.url.path}")

    http_client = Poe2HttpClient(
        sync_transport=httpx.MockTransport(handler),
        async_transport=httpx.MockTransport(handler),
    )
    tclient = Trade2Client(http_client=http_client, cache_dir=tmp_path)
    try:
        res_sync = tclient.exchange("divine", "chaos", league="Forbidden Rites")
        assert res_sync.id == "exch_123"
        res_any = tclient.exchange("divine", "chaos", league="Forbidden Rites", status_option="any")
        assert res_any.id == "exch_123"
        res_async = asyncio.run(tclient.aexchange("divine", "chaos", league="Forbidden Rites"))
        assert res_async.id == "exch_123"
        assert seen_exchange_statuses == ["securable", "any", "securable"]
    finally:
        http_client.close()


def test_economy_reliquary_key_disambiguation_troll_filter_and_lag_free_spread(
    tmp_path: Path,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/poe2/Leagues/Forbidden Rites/ReferenceCurrencies":
            # poe2scout Divine=510 Ex vs poe.ninja Divine=450 Ex (13.3% Ex/Div index lag)
            return httpx.Response(
                200,
                json=[
                    {"ApiId": "exalted", "Text": "Exalted Orb", "RelativePrice": 1.0},
                    {"ApiId": "chaos", "Text": "Chaos Orb", "RelativePrice": 40.8},
                    {"ApiId": "divine", "Text": "Divine Orb", "RelativePrice": 510.0},
                ],
            )
        if path == "/poe2/Leagues/Forbidden Rites/Items":
            return httpx.Response(
                200,
                json=[
                    {
                        "ItemId": 1,
                        "CategoryApiId": "currency",
                        "ApiId": "exalted",
                        "Text": "Exalted Orb",
                        "CurrentPrice": 1.0,
                    },
                    {
                        "ItemId": 2,
                        "CategoryApiId": "currency",
                        "ApiId": "chaos",
                        "Text": "Chaos Orb",
                        "CurrentPrice": 40.8,
                    },
                    {
                        "ItemId": 3,
                        "CategoryApiId": "currency",
                        "ApiId": "divine",
                        "Text": "Divine Orb",
                        "CurrentPrice": 510.0,
                    },
                    {
                        "ItemId": 10,
                        "CategoryApiId": "weapon",
                        "ApiId": None,
                        "Name": "INCOMPLETE Dull Hatchet",
                        "Type": "Dull Hatchet",
                        "Text": "INCOMPLETE Dull Hatchet",
                        "CurrentPrice": 999.0,
                    },
                    {
                        "ItemId": 221,
                        "CategoryApiId": "jewel",
                        "ApiId": None,
                        "Name": "Against the Darkness",
                        "Type": "Time-Lost Diamond",
                        "Text": "Against the Darkness Time-Lost Diamond",
                        "CurrentPrice": 1980.0,
                    },
                    {
                        "ItemId": 477,
                        "CategoryApiId": "vaultkeys",
                        "ApiId": "against-the-darkness",
                        "Name": None,
                        "Text": "Zarokh's Reliquary Key: Against the Darkness",
                        "CurrentPrice": 99000.0,
                    },
                    {
                        "ItemId": 230,
                        "CategoryApiId": "armour",
                        "ApiId": None,
                        "Name": "Sandstorm Visage",
                        "Type": "Chain Tiara",
                        "Text": "Sandstorm Visage Chain Tiara",
                        "CurrentPrice": 2250.0,
                    },
                    {
                        "ItemId": 480,
                        "CategoryApiId": "vaultkeys",
                        "ApiId": "sandstorm-visage",
                        "Name": None,
                        "Text": "Zarokh's Reliquary Key: Sandstorm Visage",
                        "CurrentPrice": None,
                    },
                    {
                        "ItemId": 301,
                        "CategoryApiId": "currency",
                        "ApiId": "orb-of-transmutation",
                        "Text": "Orb of Transmutation",
                        "CurrentPrice": 2.2,
                    },
                    {
                        "ItemId": 302,
                        "CategoryApiId": "currency",
                        "ApiId": "greater-orb-of-transmutation",
                        "Text": "Greater Orb of Transmutation",
                        "CurrentPrice": 5.5,
                    },
                    {
                        "ItemId": 303,
                        "CategoryApiId": "currency",
                        "ApiId": "perfect-orb-of-transmutation",
                        "Text": "Perfect Orb of Transmutation",
                        "CurrentPrice": 14.0,
                    },
                    {
                        "ItemId": 304,
                        "CategoryApiId": "currency",
                        "ApiId": "transmutation-shard",
                        "Text": "Transmutation Shard",
                        "CurrentPrice": 414.4,
                    },
                    {
                        "ItemId": 310,
                        "CategoryApiId": "runes",
                        "ApiId": "lesser-charging-rune",
                        "Text": "Lesser Charging Rune",
                        "CurrentPrice": 7649.0,
                    },
                    {
                        "ItemId": 311,
                        "CategoryApiId": "runes",
                        "ApiId": "greater-charging-rune",
                        "Text": "Greater Charging Rune",
                        "CurrentPrice": 2.0,
                    },
                    {
                        "ItemId": 312,
                        "CategoryApiId": "runes",
                        "ApiId": "lesser-glacial-rune",
                        "Text": "Lesser Glacial Rune",
                        "CurrentPrice": 503.0,
                    },
                    {
                        "ItemId": 320,
                        "CategoryApiId": "essences",
                        "ApiId": "essence-of-ruin",
                        "Text": "Essence of Ruin",
                        "CurrentPrice": 1343.0,
                    },
                    {
                        "ItemId": 321,
                        "CategoryApiId": "essences",
                        "ApiId": "greater-essence-of-ruin",
                        "Text": "Greater Essence of Ruin",
                        "CurrentPrice": 1.2,
                    },
                    # Pure Ex/Div index-lag item: 2.0 Div in scout (1020/510) AND 2.0 Div in ninja
                    {
                        "ItemId": 401,
                        "CategoryApiId": "currency",
                        "ApiId": "perfect-exalted-orb",
                        "Text": "Perfect Exalted Orb",
                        "CurrentPrice": 1020.0,
                    },
                    # Genuine Divine-normalized spread: 2.0 Div scout (1020/510) vs 2.6 Div ninja
                    {
                        "ItemId": 402,
                        "CategoryApiId": "currency",
                        "ApiId": "vaal-cultivation-orb",
                        "Text": "Vaal Cultivation Orb",
                        "CurrentPrice": 1020.0,
                    },
                ],
            )
        if path == "/poe2/api/economy/exchange/current/overview":
            extype = request.url.params.get("type")
            core = {"primary": "divine", "rates": {"exalted": 450.0, "chaos": 12.5}}
            if extype == "Currency":
                return httpx.Response(
                    200,
                    json={
                        "core": core,
                        "lines": [
                            {
                                "id": "divine",
                                "primaryValue": 1.0,
                                "volumePrimaryValue": 8500.0,
                                "maxVolumeCurrency": "chaos",
                            },
                            {
                                "id": "chaos",
                                "primaryValue": 0.08,
                                "volumePrimaryValue": 4000.0,
                                "maxVolumeCurrency": "divine",
                            },
                            {
                                "id": "orb-of-transmutation",
                                "primaryValue": 2.16 / 450.0,
                                "volumePrimaryValue": 12.0,
                            },
                            {
                                "id": "greater-orb-of-transmutation",
                                "primaryValue": 0.28 / 450.0,
                                "volumePrimaryValue": 0.02,
                            },
                            {
                                "id": "perfect-orb-of-transmutation",
                                "primaryValue": 13.6 / 450.0,
                                "volumePrimaryValue": 5.0,
                            },
                            {
                                "id": "prismatic-alloy",
                                "primaryValue": 0.05 / 450.0,
                                "volumePrimaryValue": 0.01,
                            },
                            {
                                "id": "perfect-exalted-orb",
                                "primaryValue": 2.0,
                                "volumePrimaryValue": 500.0,
                                "maxVolumeCurrency": "divine",
                            },
                            {
                                "id": "vaal-cultivation-orb",
                                "primaryValue": 2.6,
                                "volumePrimaryValue": 120.0,
                                "maxVolumeCurrency": "divine",
                            },
                        ],
                        "items": [
                            {"id": "divine", "name": "Divine Orb"},
                            {"id": "chaos", "name": "Chaos Orb"},
                            {"id": "orb-of-transmutation", "name": "Orb of Transmutation"},
                            {
                                "id": "greater-orb-of-transmutation",
                                "name": "Greater Orb of Transmutation",
                            },
                            {
                                "id": "perfect-orb-of-transmutation",
                                "name": "Perfect Orb of Transmutation",
                            },
                            {"id": "prismatic-alloy", "name": "Prismatic Alloy"},
                            {"id": "perfect-exalted-orb", "name": "Perfect Exalted Orb"},
                            {"id": "vaal-cultivation-orb", "name": "Vaal Cultivation Orb"},
                        ],
                    },
                )
            if extype == "Ritual":
                return httpx.Response(
                    200,
                    json={
                        "core": core,
                        "lines": [
                            {
                                "id": "omen-of-the-liege",
                                "primaryValue": 0.09 / 450.0,
                                "volumePrimaryValue": 0.01,
                            }
                        ],
                        "items": [{"id": "omen-of-the-liege", "name": "Omen of the Liege"}],
                    },
                )
            if extype == "Essences":
                return httpx.Response(
                    200,
                    json={
                        "core": core,
                        "lines": [
                            {
                                "id": "greater-essence-of-ruin",
                                "primaryValue": 1.2 / 450.0,
                                "volumePrimaryValue": 2.0,
                            },
                            {
                                "id": "lesser-essence-of-sorcery",
                                "primaryValue": 1.0,
                                "volumePrimaryValue": 0.01,
                            },
                            {
                                "id": "greater-essence-of-sorcery",
                                "primaryValue": 23.0 / 450.0,
                                "volumePrimaryValue": 4.0,
                            },
                        ],
                        "items": [
                            {"id": "greater-essence-of-ruin", "name": "Greater Essence of Ruin"},
                            {
                                "id": "lesser-essence-of-sorcery",
                                "name": "Lesser Essence of Sorcery",
                            },
                            {
                                "id": "greater-essence-of-sorcery",
                                "name": "Greater Essence of Sorcery",
                            },
                        ],
                    },
                )
            if extype == "Runes":
                return httpx.Response(
                    200,
                    json={
                        "core": core,
                        "lines": [
                            {
                                "id": "greater-charging-rune",
                                "primaryValue": 2.0 / 450.0,
                                "volumePrimaryValue": 3.0,
                            },
                            {
                                "id": "lesser-glacial-rune",
                                "primaryValue": 28.0 / 450.0,
                                "volumePrimaryValue": 0.04,
                            },
                        ],
                        "items": [
                            {"id": "greater-charging-rune", "name": "Greater Charging Rune"},
                            {"id": "lesser-glacial-rune", "name": "Lesser Glacial Rune"},
                        ],
                    },
                )
            if extype == "Fragments":
                return httpx.Response(
                    200,
                    json={
                        "core": core,
                        "lines": [
                            {
                                "id": "against-the-darkness",
                                "primaryValue": 220.0,
                                "volumePrimaryValue": 15.0,
                            }
                        ],
                        "items": [
                            {
                                "id": "against-the-darkness",
                                "name": "Zarokh's Reliquary Key: Against the Darkness",
                                "detailsId": "zarokhs-reliquary-key-against-the-darkness",
                            }
                        ],
                    },
                )
            return httpx.Response(200, json={"core": core, "lines": [], "items": []})
        if path == "/poe2/Leagues/Forbidden Rites/Uniques/ByCategory":
            return httpx.Response(200, json={"CurrentPage": 1, "Pages": 1, "Total": 0, "Items": []})
        raise AssertionError(f"Unexpected path: {path}")

    http_client = Poe2HttpClient(sync_transport=httpx.MockTransport(handler))
    econ = EconomyService(
        http_client=http_client,
        cache_dir=tmp_path,
        ninja_exchange_types=("Currency", "Ritual", "Essences", "Runes", "Fragments"),
    )
    try:
        assert econ.get_price("INCOMPLETE Dull Hatchet", "Forbidden Rites") is None

        atd = econ.get_price("Against the Darkness", "Forbidden Rites")
        zrk = econ.get_price("Zarokh's Reliquary Key: Against the Darkness", "Forbidden Rites")
        sv = econ.get_price("Sandstorm Visage", "Forbidden Rites")
        assert atd is not None and atd.category == "jewel"
        assert atd.exalted == pytest.approx(1980.0)
        assert atd.divine == pytest.approx(1980.0 / 450.0)
        assert zrk is not None and zrk.category == "vaultkeys"
        assert zrk.divine == pytest.approx(220.0)
        assert sv is not None and sv.category == "armour"
        assert sv.exalted == pytest.approx(2250.0)

        assert econ.get_price("Transmutation Shard", "Forbidden Rites") is None
        assert econ.get_price("Lesser Charging Rune", "Forbidden Rites") is None
        assert econ.get_price("Essence of Ruin", "Forbidden Rites") is None
        glacial = econ.get_price("Lesser Glacial Rune", "Forbidden Rites")
        assert glacial is not None and glacial.exalted == pytest.approx(28.0)

        bulk = econ.get_bulk_crafting_prices("Forbidden Rites")
        assert bulk["omen-of-the-liege"] is not None
        assert bulk["omen-of-the-liege"].exalted == pytest.approx(0.06 * 450.0)
        assert bulk["prismatic-alloy"] is not None
        assert bulk["prismatic-alloy"].exalted == pytest.approx(0.06 * 450.0)
        assert (
            bulk["orb-of-transmutation"].exalted  # type: ignore[union-attr]
            <= bulk["greater-orb-of-transmutation"].exalted  # type: ignore[union-attr]
            <= bulk["perfect-orb-of-transmutation"].exalted  # type: ignore[union-attr]
        )
        assert (
            bulk["lesser-essence-of-sorcery"].exalted  # type: ignore[union-attr]
            < bulk["greater-essence-of-sorcery"].exalted  # type: ignore[union-attr]
        )
        assert bulk["omen-of-homogenising-exaltation"] is None
        assert all(q is None or q.exalted > 0 for q in bulk.values())

        opps = econ.scan_market_opportunities("Forbidden Rites", min_volume_divine=5.0)
        spread_ids = {o.id for o in opps if o.kind == "cross_source_spread"}
        assert "perfect-exalted-orb" not in spread_ids
        assert "divine" not in spread_ids
        assert "vaal-cultivation-orb" in spread_ids
    finally:
        http_client.close()


@pytest.mark.live
def test_live_economy_service_forbidden_rites(tmp_path: Path) -> None:
    with EconomyService(cache_dir=tmp_path) as econ:
        leagues = econ.list_leagues()
        league_ids = {lg.id for lg in leagues}
        assert DEFAULT_LEAGUE in league_ids

        rates = econ.get_reference_rates(DEFAULT_LEAGUE)
        assert rates.exalted == 1.0
        assert rates.divine_exalted > rates.chaos_exalted > 0

        # Currency trades start before endgame uniques and high-tier crafting materials.
        for q in ("exalted", "Divine Orb", "Chaos Orb", "Regal Orb", "Iron Rune"):
            quote = econ.get_price(q, league=DEFAULT_LEAGUE)
            assert quote is not None, f"Expected live quote for {q!r} in {DEFAULT_LEAGUE}"
            assert quote.league == DEFAULT_LEAGUE
            assert quote.exalted > 0
            assert quote.chaos == pytest.approx(quote.exalted / rates.chaos_exalted)
            assert quote.divine == pytest.approx(quote.exalted / rates.divine_exalted)

        bulk = econ.get_bulk_crafting_prices(DEFAULT_LEAGUE)
        assert bulk["exalted"] is not None and bulk["exalted"].exalted == 1.0
        assert bulk["divine"] is not None and bulk["divine"].exalted == rates.divine_exalted
        assert bulk["chaos"] is not None and bulk["chaos"].exalted == rates.chaos_exalted
        assert "omen-of-whittling" in bulk
        assert all(v is None or v.exalted > 0 for v in bulk.values())

        currencies = econ.get_currencies_by_category("currency", league=DEFAULT_LEAGUE)
        assert {"Exalted Orb", "Divine Orb", "Chaos Orb"} <= {q.name for q in currencies}
        accessories = econ.get_uniques_by_category("accessory", league=DEFAULT_LEAGUE, per_page=30)
        assert len(accessories) <= 30
        assert all(q.category == "accessory" and q.exalted > 0 for q in accessories)

        div_hist = econ.get_item_history("divine", league=DEFAULT_LEAGUE, log_count=24)
        assert len(div_hist) >= 2

        pair_hist = econ.get_pair_history("divine", "exalted", league=DEFAULT_LEAGUE, limit=12)
        assert len(pair_hist) >= 1

        opps = econ.scan_market_opportunities(DEFAULT_LEAGUE, min_volume_divine=5.0, limit=15)
        assert 0 < len(opps) <= 15
        assert all(opp.exalted > 0 for opp in opps)


@pytest.mark.live
def test_live_trade2_client_search_fetch_and_exchange(tmp_path: Path) -> None:
    with (
        EconomyService(cache_dir=tmp_path, ninja_exchange_types=("Currency",)) as econ,
        Trade2Client(
            economy=econ,
            cache_dir=tmp_path,
        ) as client,
    ):
        leagues = client.get_data_leagues()
        assert any(lg.get("id") == DEFAULT_LEAGUE for lg in leagues)

        pc = client.price_check(
            {
                "type": "Solar Amulet",
                "filters": {
                    "type_filters": {"filters": {"rarity": {"option": "rare"}}},
                },
            },
            league=DEFAULT_LEAGUE,
            max_fetch=10,
        )
        assert isinstance(pc, PriceCheckResult)
        assert pc.total_matches > 0
        assert pc.query_id
        from urllib.parse import quote

        assert (
            pc.trade_url
            == f"https://www.pathofexile.com/trade2/search/poe2/{quote(DEFAULT_LEAGUE)}/{pc.query_id}"
        )
        assert len(pc.listings) >= 1
        assert pc.estimated_exalted is not None and pc.estimated_exalted > 0
        assert pc.estimated_divine is not None and pc.estimated_divine > 0

        for listing in pc.listings:
            assert listing.sale_type in (SaleType.SECURABLE, SaleType.WHISPER)
            assert listing.pob_item_text is not None
            for mod_line in listing.mod_lines:
                assert "[" not in mod_line and "]" not in mod_line

        exch = client.exchange("exalted", "divine", league=DEFAULT_LEAGUE)
        assert exch.id
        assert exch.total >= 0


@pytest.mark.asyncio
async def test_trade_challenge_preserves_search_and_plain_forbidden() -> None:
    import json
    from urllib.parse import parse_qs, urlsplit

    from poe2brain.http import BrowserVerificationRequired

    calls = []

    def upstream(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 3:
            return httpx.Response(403, json={"error": "forbidden"})
        return httpx.Response(429, headers={"cf-mitigated": "challenge"})

    transport = httpx.MockTransport(upstream)
    client = Poe2HttpClient(
        sync_transport=transport, async_transport=transport, rate_limiter=GGGRateLimiter()
    )
    trade = Trade2Client(http_client=client)
    try:
        with pytest.raises(BrowserVerificationRequired) as sync_error:
            trade.search({"type": "Amulet"}, league="HC Forbidden Rites")
        page = urlsplit(sync_error.value.browser_url)
        assert page.path == "/trade2/search/poe2/HC%20Forbidden%20Rites"
        assert json.loads(parse_qs(page.query)["q"][0]) == json.loads(calls[0].content)
        with pytest.raises(BrowserVerificationRequired) as async_error:
            await trade.asearch({"type": "Amulet"}, league="HC Forbidden Rites")
        assert async_error.value.browser_url == sync_error.value.browser_url
        with pytest.raises(httpx.HTTPStatusError):
            trade.search({})
        assert len(calls) == 3
    finally:
        client.close()
        await client.aclose()


def test_price_check_challenge_opens_existing_trade_results() -> None:
    from poe2brain.http import BrowserVerificationRequired

    def upstream(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, json={"id": "result42", "total": 1, "result": ["item42"]})
        return httpx.Response(403, headers={"cf-mitigated": "challenge"})

    client = Poe2HttpClient(
        sync_transport=httpx.MockTransport(upstream), rate_limiter=GGGRateLimiter()
    )
    try:
        with pytest.raises(BrowserVerificationRequired) as error:
            Trade2Client(http_client=client).price_check({"type": "Amulet"}, league="Standard")
        assert (
            error.value.browser_url
            == "https://www.pathofexile.com/trade2/search/poe2/Standard/result42"
        )
    finally:
        client.close()


@pytest.mark.asyncio
async def test_html_cloudflare_challenge_detected_and_stale_cache_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import webbrowser

    from typer.testing import CliRunner

    from poe2brain.cli import app
    from poe2brain.http import BrowserVerificationRequired, aget_cached_json, get_cached_json
    from poe2brain.mcp.common import format_domain_error

    html_challenge = (
        "<!doctype html><html><head><title>Just a moment...</title></head>"
        '<body><script src="/cdn-cgi/challenge-platform/h/b/orchestrate/chl_page/v1">'
        "</script></body></html>"
    )
    calls = 0

    def upstream(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(200, json={"items": [42]})
        if calls == 2:
            return httpx.Response(
                403,
                text=html_challenge,
                headers={"content-type": "text/html; charset=UTF-8", "server": "cloudflare"},
            )
        return httpx.Response(
            429,
            text="<html><head><title>Just a moment...</title></head></html>",
            headers={"content-type": "text/html", "cf-ray": "abc123-SEA"},
        )

    transport = httpx.MockTransport(upstream)
    client = Poe2HttpClient(
        sync_transport=transport, async_transport=transport, rate_limiter=GGGRateLimiter()
    )
    econ_url = "https://poe.ninja/poe2/api/economy/exchange/current/overview"
    char_url = "https://poe.ninja/poe2/pob/raw/overview/code"
    now = 1000.0
    try:
        fresh = get_cached_json(
            econ_url, ttl_seconds=60.0, cache_dir=tmp_path, client=client, now_fn=lambda: now
        )
        assert fresh == {"items": [42]}
        cached_files = list(tmp_path.glob("*.json"))
        assert len(cached_files) == 1

        # Expired TTL + 403 Cloudflare HTML challenge without cf-mitigated header:
        # serves stale snapshot AND keeps the cache file on disk instead of unlinking!
        now = 2000.0
        stale_sync = get_cached_json(
            econ_url, ttl_seconds=60.0, cache_dir=tmp_path, client=client, now_fn=lambda: now
        )
        assert stale_sync == {"items": [42]}
        assert cached_files[0].is_file()

        stale_async = await aget_cached_json(
            econ_url, ttl_seconds=60.0, cache_dir=tmp_path, client=client, now_fn=lambda: now
        )
        assert stale_async == {"items": [42]}
        assert calls == 3

        # Interactive build endpoint challenged with HTML 429 (no cf-mitigated header):
        # raises BrowserVerificationRequired immediately without 429 retry sleep,
        # and also preserves stale cache when cached!
        with pytest.raises(BrowserVerificationRequired) as exc_info:
            get_cached_json(
                char_url,
                ttl_seconds=60.0,
                cache_dir=tmp_path,
                client=client,
                force_refresh=True,
                now_fn=lambda: now,
            )
        assert exc_info.value.browser_url == "https://poe.ninja/poe2/builds"
        assert calls == 4

        opened_urls: list[str] = []
        monkeypatch.setattr(webbrowser, "open", lambda target: opened_urls.append(target) or True)
        payload = format_domain_error(exc_info.value, lang="zh", open_browser=True)
        assert payload["browser_opened"] is True
        assert opened_urls == ["https://poe.ninja/poe2/builds"]

        runner = CliRunner()
        monkeypatch.setattr(
            "poe2brain.cli.collect_engine_status",
            lambda: (_ for _ in ()).throw(exc_info.value),
        )
        cli_res = runner.invoke(app, ["--open-browser", "status", "--json"])
        assert cli_res.exit_code == 1
        assert opened_urls == [
            "https://poe.ninja/poe2/builds",
            "https://poe.ninja/poe2/builds",
        ]
    finally:
        client.close()
        await client.aclose()


def test_dedup_splits_by_sale_channel_so_whisper_cannot_hide_buyout(tmp_path: Path) -> None:
    client = Trade2Client(
        http_client=Poe2HttpClient(
            sync_transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={})),
            rate_limiter=GGGRateLimiter(sleep_sync=lambda _: None),
        ),
        cache_dir=tmp_path,
    )
    try:
        raw_entries = [
            _make_raw_fetch_entry(
                "w1", account="DualSeller#1111", amount=5.0, whisper="@DualSeller buy", online=True
            ),
            _make_raw_fetch_entry(
                "w2", account="DualSeller#1111", amount=6.0, whisper="@DualSeller buy", online=True
            ),
            _make_raw_fetch_entry(
                "b1", account="DualSeller#1111", amount=50.0, fee=15000, online=False
            ),
            _make_raw_fetch_entry(
                "b2", account="DualSeller#1111", amount=60.0, fee=16000, online=False
            ),
            _make_raw_fetch_entry(
                "b3", account="OtherMerchant#2222", amount=55.0, fee=15500, online=True
            ),
        ]
        listings = client.parse_listings(
            raw_entries,
            league="Forbidden Rites",
            currency_rates={"exalted": 1.0, "divine": 450.0},
        )
        result = summarize_price_check(listings, league="Forbidden Rites", divine_exalted=450.0)

        assert result.distribution.count_total == 5
        assert result.distribution.count_securable == 2
        assert result.distribution.count_whisper == 1
        assert result.distribution.count_deduplicated == 3
        assert result.distribution.securable_min_exalted == 50.0
        assert [item.listing_id for item in result.securable_listings] == ["b1", "b3"]
        assert [item.listing_id for item in result.whisper_listings] == ["w1"]
        assert any("DualSeller#1111" in w for w in result.fixer_warnings)
    finally:
        client.close()


def test_single_securable_listing_defends_against_whisper_lowballs_and_gold_fee() -> None:
    client = Trade2Client()
    try:
        raw_entries = [
            _make_raw_fetch_entry(
                "w_fix1", account="FixerA#1001", amount=2.0, whisper="@FixerA hi", online=True
            ),
            _make_raw_fetch_entry(
                "w_fix2", account="FixerB#1002", amount=2.5, whisper="@FixerB hi", online=True
            ),
            _make_raw_fetch_entry(
                "w_fix3", account="FixerC#1003", amount=3.0, whisper="@FixerC hi", online=True
            ),
            _make_raw_fetch_entry(
                "sec_only", account="RealMerchant#9001", amount=50.0, fee=14200, online=False
            ),
        ]
        listings = client.parse_listings(
            raw_entries,
            league="Forbidden Rites",
            currency_rates={"exalted": 1.0, "divine": 450.0},
        )
        result = summarize_price_check(listings, league="Forbidden Rites", divine_exalted=450.0)
        assert result.distribution.count_securable == 1
        assert result.distribution.count_whisper == 3
        assert result.estimated_exalted == pytest.approx(50.0)
        assert result.recommended_market_value_exalted == pytest.approx(50.0)
        assert result.price_basis == "securable_single"
        assert result.securable_median_gold_fee == 14200
        assert result.distribution.securable_median_gold_fee == 14200
        assert any("Instant Buyout floor" in w for w in result.fixer_warnings)

        whisper_only = summarize_price_check(
            [item for item in listings if not item.is_instant_buyout],
            league="Forbidden Rites",
        )
        assert whisper_only.price_basis == "whisper_iqr_mean"
        assert whisper_only.securable_median_gold_fee is None
        assert whisper_only.recommended_market_value_exalted == whisper_only.estimated_exalted
    finally:
        client.close()


def test_economy_bosses_drop_tables_warnings_and_ev_math() -> None:
    from poe2brain.models.trade import CurrencyQuote
    from poe2brain.trade import economy_bosses, economy_sources

    assert len(economy_bosses.ENDGAME_BOSS_SPECS) == 7
    assert (
        economy_bosses.drop_pricing_note("Prism of Belief", is_variable_roll=True)
        == economy_bosses.VARIABLE_ROLL_FLOOR_WARNING
    )
    assert (
        economy_bosses.drop_pricing_note("Temporalis", is_variable_roll=False)
        == economy_bosses.TEMPORALIS_NO_HIT_NOTE
    )
    assert (
        economy_bosses.drop_pricing_note("Sacred Flame", is_variable_roll=False)
        == economy_bosses.STANDARD_UNIQUE_QUOTE_NOTE
    )

    prices_ex: dict[str, float] = {
        "Djinn Barya": 50.0,
        "Against the Darkness": 1000.0,
        "Temporalis": 250000.0,
        "Breachstone": 200.0,
        "Controlled Metamorphosis": 900.0,
        "Hand of Wisdom and Action": 1800.0,
    }

    def _fake_price(name: str) -> CurrencyQuote | None:
        val = prices_ex.get(name)
        if val is None:
            return None
        return CurrencyQuote(
            id=economy_sources.normalize_market_slug(name),
            name=name,
            category="unique",
            league="Forbidden Rites",
            exalted=val,
            divine=val / 450.0,
            source="test",
        )

    rep = economy_bosses.calculate_boss_ev(
        "Forbidden Rites",
        divine_exalted=450.0,
        get_price_fn=_fake_price,
    )
    assert rep["league"] == "Forbidden Rites"
    assert rep["divine_exalted"] == 450.0
    by_id = {e["id"]: e for e in rep["encounters"]}

    sekhema = by_id["sekhema_zarokh"]
    assert sekhema["top_standard_drop"] == "Against the Darkness"
    assert sekhema["jackpot_to_ticket_ratio"] == 20.0
    notes = {d["name"]: d["pricing_note"] for d in sekhema["chase_drops"]}
    assert notes["Against the Darkness"] == economy_bosses.VARIABLE_ROLL_FLOOR_WARNING
    assert notes["Temporalis"] == economy_bosses.TEMPORALIS_NO_HIT_NOTE

    filtered = economy_bosses.calculate_boss_ev(
        "Forbidden Rites",
        divine_exalted=450.0,
        get_price_fn=_fake_price,
        encounter="breach",
    )
    assert [e["id"] for e in filtered["encounters"]] == ["xesht_breach"]
    assert filtered["encounters"][0]["jackpot_to_ticket_ratio"] == 9.0


def test_economy_sources_reliquary_disambiguation_and_sanitization() -> None:
    import pytest

    from poe2brain.models.trade import CurrencyQuote
    from poe2brain.trade import economy_sources

    with pytest.raises(ValueError, match="stash"):
        economy_sources.build_ninja_url(
            "https://poe.ninja/poe2/api", "/economy/stash/current/currency/overview"
        )

    snap = economy_sources._build_league_snapshot(
        league="Forbidden Rites",
        fetched_at=1000.0,
        scout_refs=[
            {"ApiId": "exalted", "RelativePrice": 1.0},
            {"ApiId": "chaos", "RelativePrice": 36.0},
            {"ApiId": "divine", "RelativePrice": 450.0},
        ],
        scout_items=[
            {
                "ItemId": 1,
                "CategoryApiId": "jewel",
                "ApiId": None,
                "Name": "Against the Darkness",
                "Type": "Time-Lost Diamond",
                "Text": "Against the Darkness Time-Lost Diamond",
                "CurrentPrice": 1800.0,
            },
            {
                "ItemId": 2,
                "CategoryApiId": "vaultkeys",
                "ApiId": "against-the-darkness",
                "Name": None,
                "Text": "Zarokh's Reliquary Key: Against the Darkness",
                "CurrentPrice": 90000.0,
            },
            {
                "ItemId": 3,
                "CategoryApiId": "currency",
                "ApiId": "transmutation-shard",
                "Text": "Transmutation Shard",
                "CurrentPrice": 500.0,
            },
        ],
        ninja_payloads={
            "Currency": {
                "core": {"primary": "divine", "rates": {"exalted": 450.0, "chaos": 12.5}},
                "lines": [
                    {"id": "divine", "primaryValue": 1.0, "volumePrimaryValue": 1000.0},
                    {"id": "chaos", "primaryValue": 0.08, "volumePrimaryValue": 500.0},
                    {
                        "id": "prismatic-alloy",
                        "primaryValue": 0.02 / 450.0,
                        "volumePrimaryValue": 0.01,
                    },
                ],
                "items": [
                    {"id": "divine", "name": "Divine Orb"},
                    {"id": "chaos", "name": "Chaos Orb"},
                    {"id": "prismatic-alloy", "name": "Prismatic Alloy"},
                ],
            }
        },
    )

    assert snap.entries_by_id["against-the-darkness"].category == "jewel"
    assert snap.entries_by_id["against-the-darkness"].quote is not None
    assert snap.entries_by_id["against-the-darkness"].quote.exalted == pytest.approx(1800.0)
    assert snap.entries_by_id["transmutation-shard"].quote is None

    bulk = economy_sources.sanitize_bulk_crafting_prices(snap)
    assert bulk["prismatic-alloy"] is not None
    assert bulk["prismatic-alloy"].exalted == pytest.approx(0.06 * 450.0)
    assert bulk["recombinator"] is None

    anomalies: list[str] = []
    sanitized = economy_sources.sanitize_crafting_quotes(
        {
            "omen-of-whittling": CurrencyQuote(
                id="omen-of-whittling",
                name="Omen of Whittling",
                category="ritual",
                exalted=0.5,
                volume_primary=0.01,
            ),
        },
        anomalies=anomalies,
        include_required_slugs=False,
    )
    # Thin quotes are never re-anchored to a frozen hand-typed table.
    assert sanitized["omen-of-whittling"] is not None
    assert sanitized["omen-of-whittling"].exalted == pytest.approx(0.5)
    assert anomalies == []

    exported = economy_sources.export_snapshot_dict(snap, updated_at="2026-12-03T00:00:00Z")
    restored = economy_sources.load_snapshot_from_dict(exported, fetched_at=2000.0)
    assert restored.rates.divine_exalted == pytest.approx(450.0)
    assert restored.updated_at == "2026-12-03T00:00:00Z"
    assert exported["crafting_prices_ex"]["Prismatic Alloy"] == pytest.approx(0.06 * 450.0)
    assert restored.entries_by_id["against-the-darkness"].quote is not None


def test_monkeypatch_compatibility_on_economy_module_and_service(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:

    import httpx
    import pytest

    from poe2brain.http import Poe2HttpClient
    from poe2brain.models.trade import CurrencyQuote
    from poe2brain.trade import economy

    calls: list[str] = []

    def fake_get_cached_json(url: str, **_: Any) -> Any:
        calls.append(url)
        if url.endswith("/poe2/Leagues"):
            return [
                {
                    "Value": "Forbidden Rites",
                    "ShortName": "forbiddenrites",
                    "IsCurrent": True,
                    "DivinePrice": 420.0,
                    "ChaosDivinePrice": 12.0,
                }
            ]
        return []

    monkeypatch.setattr(economy, "get_cached_json", fake_get_cached_json)

    http = Poe2HttpClient(sync_transport=httpx.MockTransport(lambda req: httpx.Response(500)))
    with economy.EconomyService(
        http_client=http,
        cache_dir=tmp_path,
        ninja_exchange_types=(),
    ) as econ:
        leagues = econ.list_leagues()
        assert len(leagues) == 1
        assert leagues[0].divine_exalted == pytest.approx(420.0)
        assert any(u.endswith("/poe2/Leagues") for u in calls)

        monkeypatch.setattr(
            econ,
            "get_reference_rates",
            lambda league, force_refresh=False: economy.ReferenceRates(
                league=league,
                chaos_exalted=40.0,
                divine_exalted=500.0,
                chaos_per_divine=12.5,
                rates_in_exalted={"exalted": 1.0, "chaos": 40.0, "divine": 500.0},
            ),
        )
        monkeypatch.setattr(
            econ,
            "get_price",
            lambda q, league="Forbidden Rites", force_refresh=False: CurrencyQuote(
                id=economy.normalize_market_slug(q),
                name=q,
                category="currency",
                league=league,
                exalted=100.0 if "Breachstone" in q else 2500.0,
                divine=0.2 if "Breachstone" in q else 5.0,
                source="monkeypatch",
            ),
        )
        boss_rep = econ.compare_boss_ev("Forbidden Rites", encounter="xesht_breach")
        assert boss_rep["divine_exalted"] == 500.0
        assert boss_rep["encounters"][0]["entry_cost_exalted"] == 100.0
        assert boss_rep["encounters"][0]["jackpot_to_ticket_ratio"] == 25.0

        sentinel_snap = economy._LeagueSnapshot(
            fetched_at=123.0,
            rates=economy.ReferenceRates(
                league="Forbidden Rites",
                chaos_exalted=30.0,
                divine_exalted=300.0,
                chaos_per_divine=10.0,
                rates_in_exalted={"exalted": 1.0, "chaos": 30.0, "divine": 300.0},
            ),
            entries_by_id={},
            alias_to_id={},
        )
        monkeypatch.setattr(economy, "_build_league_snapshot", lambda **_: sentinel_snap)
        monkeypatch.setattr(
            economy,
            "fetch_live_source_payloads",
            lambda **_: ([], [], {}, {}),
        )
        assert econ._ensure_snapshot("Forbidden Rites", force_refresh=True) is sentinel_snap
    http.close()


def test_fuzzy_price_lookup_tolerates_typos_but_never_swaps_items(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from poe2brain.models.trade import CurrencyQuote

    def _entry(entry_id: str, name: str, exalted: float) -> SimpleNamespace:
        quote = CurrencyQuote(id=entry_id, name=name, category="abyss", exalted=exalted)
        return SimpleNamespace(
            id=entry_id, name=name, category="abyss", base_type=None, quote=quote, volume_divine=1.0
        )

    snap = SimpleNamespace(
        entries_by_id={
            "preserved-rib": _entry("preserved-rib", "Preserved Rib", 10.0),
            "exalted": _entry("exalted", "Exalted Orb", 1.0),
        }
    )
    econ = EconomyService(cache_dir=tmp_path)
    econ._ensure_snapshot = lambda *_a, **_k: snap  # type: ignore[method-assign]
    try:
        assert econ.search_prices("Preserved Vertebrae", "Forbidden Rites", category="abyss") == []
        typo = econ.search_prices("Exalted Ord", "Forbidden Rites", category="abyss")
        assert typo and typo[0].id == "exalted"
    finally:
        econ.close()


def test_missing_reference_rates_stay_unpriced(tmp_path: Path) -> None:
    from poe2brain.trade.economy_sources import (
        _build_league_snapshot,
        export_snapshot_dict,
        load_snapshot_from_dict,
    )

    snap = _build_league_snapshot(
        league=DEFAULT_LEAGUE, fetched_at=100, scout_refs=[], scout_items=[], ninja_payloads={}
    )
    restored = load_snapshot_from_dict(export_snapshot_dict(snap), fetched_at=100)
    with EconomyService(cache_dir=tmp_path, now_fn=lambda: 100) as econ:
        econ._snapshots[DEFAULT_LEAGUE] = restored
        rates = econ.get_reference_rates()
        assert rates.divine_exalted is rates.chaos_exalted is rates.chaos_per_divine is None
        for currency in ("Divine Orb", "d", "Chaos Orb", "c"):
            assert econ.convert_to_exalted(2, currency) is None
        assert econ.convert_to_exalted(2, "ex") == 2
        prices = econ.get_crafting_price_snapshot().prices_ex
        assert prices["Exalted Orb"] == 1.0
        assert "Divine Orb" not in prices and "Chaos Orb" not in prices
        summary = econ.get_category_market_summary(["currency"])
        assert summary["median_liquid_divine"] is None
        assert summary["top_liquid_items"][0]["divine"] is None


def test_sample_age_is_distinct_from_cache_expiration(tmp_path: Path) -> None:
    from poe2brain.trade.economy_sources import _build_league_snapshot

    snap = _build_league_snapshot(
        league=DEFAULT_LEAGUE, fetched_at=3600, scout_refs=[], scout_items=[], ninja_payloads={}
    )
    snap.updated_at = "1970-01-01T00:00:00Z"
    with EconomyService(cache_dir=tmp_path, now_fn=lambda: 3610, ttl_seconds=60) as econ:
        econ._snapshots[DEFAULT_LEAGUE] = snap
        info = econ.get_snapshot_freshness()
        assert info["fetched_at"] == "1970-01-01T01:00:00Z"
        assert info["data_age_seconds"] == 3610
        assert info["stale"] is True
        assert econ.get_reference_rates() is snap.rates


def test_even_category_median_and_partial_reference_rates(tmp_path: Path) -> None:
    from poe2brain.trade.economy_sources import _build_league_snapshot

    snap = _build_league_snapshot(
        league=DEFAULT_LEAGUE,
        fetched_at=100,
        scout_refs=[{"ApiId": "divine", "RelativePrice": 50}],
        scout_items=[
            {"Text": "First", "CategoryApiId": "runes", "CurrentPrice": 50},
            {"Text": "Second", "CategoryApiId": "runes", "CurrentPrice": 150},
        ],
        ninja_payloads={},
    )
    with EconomyService(cache_dir=tmp_path, now_fn=lambda: 100) as econ:
        econ._snapshots[DEFAULT_LEAGUE] = snap
        assert snap.rates.chaos_exalted is snap.rates.chaos_per_divine is None
        assert econ.get_category_market_summary(["runes"])["median_liquid_divine"] == 2.0
