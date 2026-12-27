# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Price checks compare an item with what its buyers can use, skip the player's own
listings and give a range.

Real case (2026-12-20): a level-38 Dex/Int helmet with +2 minion levels, life and fire
resistance looked like 1-3 Exalted against all 5,110 such helmets (mostly level 56-80 Str
bases). Among the 49 instant-buyout helmets up to level 45 the wearable ones started at
1-2 Chaos; it sold at once for 1 Chaos. The player's own 7 Chaos listing was counted as
market data.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from poe2brain.models.common import SaleType
from poe2brain.models.trade import TradeListing
from poe2brain.trade.item_parser import parse_clipboard_item, resolve_trade_category
from poe2brain.trade.market_fit import (
    apply_req_filters,
    market_fit_filters,
    resolve_own_accounts,
    split_own_listings,
)
from poe2brain.trade.trade2_client import summarize_price_check

HELMET = """Item Class: Helmets
Rarity: Rare
Pandemonium Brow
Tribal Mask
--------
Evasion Rating: 133 (augmented)
Energy Shield: 54 (augmented)
--------
Requires: Level 38, 27 Dex, 27 Int
--------
Sockets: S
--------
Item Level: 71
--------
Minions have 15% increased maximum Life (rune)
--------
{ Prefix Modifier "Ethereal" (Tier: 6) — Evasion, Energy Shield }
41(27-42)% increased Evasion and Energy Shield
{ Prefix Modifier "Stout" (Tier: 6) — Life }
+78(60-79) to maximum Life
{ Prefix Modifier "Will-o-wisp's" (Tier: 5) — Evasion, Energy Shield }
+7(6-10) to Evasion Rating
+8(5-8) to maximum Energy Shield
{ Suffix Modifier "of the Furnace" (Tier: 4) — Elemental, Fire, Resistance }
+29(26-30)% to Fire Resistance
{ Suffix Modifier "of the Despot" (Tier: 1) — Minion, Gem }
+2 to Level of all Minion Skills
{ Suffix Modifier "of the Cloud" (Tier: 8) — Elemental, Lightning, Resistance }
+8(6-10)% to Lightning Resistance
"""

AMULET = """Item Class: Amulets
Rarity: Rare
Blood Clasp
Amber Amulet
--------
Requires: Level 59
--------
Item Level: 80
--------
{ Implicit Modifier — Attribute }
+12(10-15) to Strength
--------
{ Prefix Modifier "Robust" (Tier: 4) — Life }
+97(80-99) to maximum Life
{ Suffix Modifier "of the Archer" (Tier: 3) }
+1 to Level of all Projectile Skills
{ Suffix Modifier "of the Polar Bear" (Tier: 3) — Elemental, Cold, Resistance }
+31(31-35)% to Cold Resistance
"""


def _fit(text: str, **kw: Any) -> tuple[dict[str, dict[str, int]], list[str]]:
    item = parse_clipboard_item(text)
    return market_fit_filters(item, resolve_trade_category(item), **kw)


@pytest.fixture(autouse=True)
def _isolated_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Item parsing may build a parser index; keep it out of the real user cache."""
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))


def _listing(price: float, account: str, *, buyout: bool = True) -> TradeListing:
    return TradeListing(
        listing_id=f"{account}-{price}",
        base_type="Tribal Mask",
        price_amount=price,
        price_currency="exalted",
        price_exalted=price,
        sale_type=SaleType.SECURABLE if buyout else SaleType.WHISPER,
        fee=1000 if buyout else None,
        whisper=None if buyout else "@x hi",
        account_name=account,
    )


def test_leveling_helmet_compared_by_level_and_attributes() -> None:
    filters, notes = _fit(HELMET)
    assert filters["lvl"] == {"max": 43}
    assert filters["dex"] == {"min": 1} and filters["int"] == {"min": 1}
    assert "str" not in filters
    assert any("level 38" in n for n in notes)
    assert any("Dex/Int" in n for n in notes)


def test_switches_turn_each_check_off() -> None:
    assert "lvl" not in _fit(HELMET, match_level=False)[0]
    assert "dex" not in _fit(HELMET, match_attributes=False)[0]
    assert _fit(HELMET, match_level=False, match_attributes=False) == ({}, [])


def test_jewellery_gets_level_band_but_no_attribute_filter() -> None:
    filters, _ = _fit(AMULET)
    assert filters == {"lvl": {"max": 64}}


def test_endgame_item_has_no_level_band() -> None:
    filters, _ = _fit(HELMET.replace("Requires: Level 38", "Requires: Level 70"))
    assert "lvl" not in filters


def test_req_filters_merge_keeps_tighter_bounds() -> None:
    payload: dict[str, Any] = {
        "query": {"filters": {"req_filters": {"filters": {"lvl": {"max": 40}}}}}
    }
    apply_req_filters(payload, {"lvl": {"max": 43}, "dex": {"min": 1}})
    req = payload["query"]["filters"]["req_filters"]["filters"]
    assert req == {"lvl": {"max": 40}, "dex": {"min": 1}}


def test_own_listings_split_by_exact_or_untagged_name(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [_listing(13.2, "Someone#1111"), _listing(92.5, "PlayerOne#4242")]
    market, own = split_own_listings(rows, ["PlayerOne#4242"])
    assert [r.account_name for r in own] == ["PlayerOne#4242"] and len(market) == 1
    market, own = split_own_listings(rows, ["playerone"])
    assert len(own) == 1
    market, own = split_own_listings(rows, ["PlayerOne#0000"])
    assert own == []

    monkeypatch.setenv("POE2BRAIN_PLAYER_ACCOUNT", "A#1, B")
    assert resolve_own_accounts(None) == ["A#1", "B"]
    assert resolve_own_accounts("C#2") == ["C#2"]


def test_summary_gives_range_and_confidence() -> None:
    few = summarize_price_check([_listing(13.0, "a"), _listing(26.0, "b")])
    assert few.confidence == "low"
    assert few.price_range_low_exalted == 13.0 and few.price_range_high_exalted == 19.5

    many = summarize_price_check([_listing(float(p), f"s{p}") for p in (10, 12, 13, 14, 20, 26)])
    assert many.confidence == "ok"
    assert many.price_range_low_exalted <= many.price_range_high_exalted


def test_price_check_item_applies_filters_and_leaves_own_listing_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from poe2brain.trade.advisor import TradeAdvisor
    from poe2brain.trade.trade2_client import Trade2Client, TradeSearchResponse

    sent: list[dict[str, Any]] = []
    rows = [_listing(13.2, f"seller{i}#100{i}") for i in range(5)]
    rows.append(_listing(92.5, "PlayerOne#4242"))

    client = Trade2Client()

    def _search(body: Any, **_: Any) -> TradeSearchResponse:
        sent.append(body)
        return TradeSearchResponse(
            id="q", result=[r.listing_id for r in rows], total=49, trade_url="https://x/q"
        )

    monkeypatch.setattr(client, "search", _search)
    monkeypatch.setattr(client, "fetch", lambda *a, **k: [{}])
    monkeypatch.setattr(client, "parse_listings", lambda *a, **k: list(rows))
    monkeypatch.setattr(client, "_resolve_currency_rates", lambda league: ({}, None))

    advisor = TradeAdvisor()
    monkeypatch.setattr(advisor, "_get_trade2", lambda: client)
    res = advisor.price_check_item(HELMET, own_account="PlayerOne#4242")

    req = sent[0]["query"]["filters"]["req_filters"]["filters"]
    assert req["lvl"]["max"] == 43 and req["dex"]["min"] == 1 and req["int"]["min"] == 1
    assert [r.account_name for r in res.own_listings] == ["PlayerOne#4242"]
    assert all(r.account_name != "PlayerOne#4242" for r in res.listings)
    assert res.price_range_high_exalted == pytest.approx(13.2)
    assert res.confidence == "ok"
    assert res.market_fit and any("left out" in w for w in res.fixer_warnings)


def test_level_60_items_are_not_leveling_items() -> None:
    from poe2brain.trade.market_fit import LEVELING_LEVEL_CAP

    item = parse_clipboard_item(HELMET.replace("Requires: Level 38", "Requires: Level 62"))
    filters, notes = market_fit_filters(item, resolve_trade_category(item), match_attributes=False)
    assert LEVELING_LEVEL_CAP == 60
    assert "lvl" not in filters and not notes


def test_no_notes_module_means_no_accounts(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import sys
    from types import SimpleNamespace

    from poe2brain.trade.market_fit import OWN_ACCOUNT_ENV, resolve_own_accounts

    monkeypatch.delenv(OWN_ACCOUNT_ENV, raising=False)
    monkeypatch.setitem(sys.modules, "poe2brain.notes", None)  # import fails like when absent
    assert resolve_own_accounts(None) == []
    assert not caplog.records

    def broken() -> list[str]:
        raise OSError("disk gone")

    monkeypatch.setitem(sys.modules, "poe2brain.notes", SimpleNamespace(trade_accounts=broken))
    assert resolve_own_accounts(None) == []
    assert "disk gone" in caplog.text


def _entry(**reqs: int) -> dict[str, Any]:
    names = {"str": "[Strength|Str]", "dex": "[Dexterity|Dex]", "int": "[Intelligence|Int]"}
    return {
        "item": {
            "requirements": [
                {"name": names[key], "values": [[str(value), 0]]} for key, value in reqs.items()
            ]
        }
    }


def test_comparables_needing_other_attributes_are_dropped() -> None:
    from poe2brain.trade.market_fit import fitting_attributes, needs_other_attributes

    int_only = fitting_attributes({"lvl": {"max": 43}, "int": {"min": 1}})
    assert int_only == frozenset({"int"})
    assert not needs_other_attributes(_entry(int=40), int_only)
    assert needs_other_attributes(_entry(dex=27, int=27), int_only)
    assert needs_other_attributes(_entry(str=30, int=30), int_only)
    assert not needs_other_attributes({}, int_only)
    assert fitting_attributes({"lvl": {"max": 43}}) is None


@pytest.mark.parametrize(
    ("buyouts", "securable_only", "price", "price_range"),
    [
        # Neither the whisper-only offers nor the player's own ask set the price.
        ([12.0, 14.0, 16.0], True, 14.0, (12.0, 14.0)),
        ([12.0], True, 12.0, (12.0, 12.0)),
        ([], True, None, (None, None)),
        # When whisper offers are wanted they may set the price; the own ask still may not.
        ([], False, 3.0, (None, None)),
    ],
)
def test_dump_price_uses_only_other_players_buyouts(
    monkeypatch: pytest.MonkeyPatch,
    buyouts: list[float],
    securable_only: bool,
    price: float | None,
    price_range: tuple[float | None, float | None],
) -> None:
    from poe2brain.trade.advisor import TradeAdvisor
    from poe2brain.trade.trade2_client import Trade2Client, TradeSearchResponse

    rows = [_listing(value, f"seller{i}#100{i}") for i, value in enumerate(buyouts)]
    rows += [_listing(3.0, f"whisper{i}#200{i}", buyout=False) for i in range(3)]
    rows.append(_listing(1.0, "PlayerOne#4242"))
    client = Trade2Client()
    search = TradeSearchResponse(
        id="q", result=[r.listing_id for r in rows], total=len(rows), trade_url="https://x/q"
    )
    monkeypatch.setattr(client, "search", lambda *a, **k: search)
    monkeypatch.setattr(client, "fetch", lambda *a, **k: [{}])
    monkeypatch.setattr(client, "parse_listings", lambda *a, **k: list(rows))
    monkeypatch.setattr(client, "_resolve_currency_rates", lambda league: ({}, None))
    advisor = TradeAdvisor()
    monkeypatch.setattr(advisor, "_get_trade2", lambda: client)
    monkeypatch.setattr(advisor, "_divine_rate_exalted", lambda league: None)

    report = advisor.triage_clipboard_dump(
        [HELMET], securable_only=securable_only, own_account="PlayerOne#4242"
    )
    entry = report.entries[0]
    assert entry.unit_exalted == (None if price is None else pytest.approx(price))
    low, high = entry.price_range_low_exalted, entry.price_range_high_exalted
    assert (low, high) == price_range
    assert entry.own_listing_prices_exalted == [1.0]


def _advisor_with_steps(
    monkeypatch: pytest.MonkeyPatch, steps: list[tuple[list[TradeListing], int]]
) -> tuple[Any, list[int]]:
    """An advisor whose nth search returns the nth (listings, total); also counts searches."""
    from poe2brain.trade.advisor import TradeAdvisor
    from poe2brain.trade.trade2_client import Trade2Client, TradeSearchResponse

    client = Trade2Client()
    searches: list[int] = []

    def _search(*_: Any, **__: Any) -> TradeSearchResponse:
        rows, total = steps[min(len(searches), len(steps) - 1)]
        searches.append(total)
        ids = [r.listing_id for r in rows]
        return TradeSearchResponse(id="q", result=ids, total=total, trade_url="https://x/q")

    monkeypatch.setattr(client, "search", _search)
    monkeypatch.setattr(client, "fetch", lambda *a, **k: [{}])
    monkeypatch.setattr(
        client, "parse_listings", lambda *a, **k: list(steps[min(len(searches), len(steps)) - 1][0])
    )
    monkeypatch.setattr(client, "_resolve_currency_rates", lambda league: ({}, None))
    advisor = TradeAdvisor()
    monkeypatch.setattr(advisor, "_get_trade2", lambda: client)
    return advisor, searches


def test_own_listings_do_not_count_as_enough_comparables(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two own asks and one other offer are one comparable, so the search has to relax."""
    own = [_listing(p, "PlayerOne#4242") for p in (7.0, 8.0)]
    exact = ([*own, _listing(9.0, "seller#1")], 3)
    relaxed = ([_listing(12.0, f"s{i}#2") for i in range(6)], 60)
    advisor, searches = _advisor_with_steps(monkeypatch, [exact, relaxed])
    res = advisor.price_check_item(HELMET, own_account="PlayerOne#4242")
    assert searches == [3, 60]
    assert res.recommended_market_value_exalted == 12.0


def test_own_listing_from_an_earlier_search_is_still_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    exact = ([_listing(92.5, "PlayerOne#4242")], 1)
    relaxed = ([_listing(12.0, f"s{i}#2") for i in range(6)], 60)
    advisor, _ = _advisor_with_steps(monkeypatch, [exact, relaxed])
    res = advisor.price_check_item(HELMET, own_account="PlayerOne#4242")
    assert [row.price_exalted for row in res.own_listings] == [92.5]
    assert res.relaxation_steps == 1
    assert any("92.5 Ex" in w and "left out" in w for w in res.fixer_warnings)


def _raw_offer(index: int, price: float, **reqs: int) -> dict[str, Any]:
    offer = _entry(**reqs)
    offer["id"] = f"o{index}"
    offer["item"] |= {"rarity": "Rare", "baseType": "Tribal Mask"}
    offer["listing"] = {
        "price": {"amount": price, "currency": "exalted"},
        "fee": 10,
        "account": {"name": f"seller{index}"},
    }
    return offer


@pytest.mark.parametrize(
    ("hybrids", "pures", "fetched", "kept"),
    [
        (0, 60, [15], 15),  # nothing dropped, nothing more to fetch
        (15, 60, [15, 10], 10),  # the cheapest page holds only other bases
        (60, 60, [15, 10, 10, 5], 0),  # stops at the cap
        (12, 3, [15], 3),  # the list ends
    ],
)
def test_search_goes_on_when_other_bases_fill_the_cheapest_offers(
    monkeypatch: pytest.MonkeyPatch, hybrids: int, pures: int, fetched: list[int], kept: int
) -> None:
    offers = [_raw_offer(i, 1.0 + i, dex=27, int=27) for i in range(hybrids)]
    offers += [_raw_offer(hybrids + i, 100.0 + i, int=40) for i in range(pures)]
    client, asked = _client_with_offers(monkeypatch, [offers])
    report = client.price_check(
        {"query": {"status": {"option": "securable"}}},
        league="Standard",
        limit=15,
        allowed_attributes=frozenset({"int"}),
    )
    assert asked == fetched
    assert len(report.listings) == kept
    assert all(row.price_exalted >= 100 for row in report.listings)


INT_HELMET = HELMET.replace("27 Dex, 27 Int", "40 Int")


def _client_with_offers(
    monkeypatch: pytest.MonkeyPatch, searches: list[list[dict[str, Any]]]
) -> tuple[Any, list[int]]:
    """A trade client whose nth search finds the nth list of raw offers; lists page sizes."""
    from poe2brain.trade.trade2_client import Trade2Client, TradeSearchResponse

    by_id = {offer["id"]: offer for offers in searches for offer in offers}
    client = Trade2Client()
    asked: list[int] = []
    pending = iter(searches)

    def _search(*_: Any, **__: Any) -> TradeSearchResponse:
        ids = [offer["id"] for offer in next(pending)]
        return TradeSearchResponse(id="q", result=ids, total=len(ids), trade_url="https://x/q")

    def _fetch(ids: Any, *, max_items: int | None = None, **_: Any) -> list[dict[str, Any]]:
        page = list(ids)[:max_items]
        asked.append(len(page))
        return [by_id[i] for i in page]

    monkeypatch.setattr(client, "search", _search)
    monkeypatch.setattr(client, "fetch", _fetch)
    monkeypatch.setattr(client, "_resolve_currency_rates", lambda league: ({"exalted": 1.0}, None))
    return client, asked


def test_offers_with_other_attributes_do_not_count_as_enough_comparables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from poe2brain.trade.advisor import TradeAdvisor

    exact = [_raw_offer(i, 1.0 + i, dex=27, int=27) for i in range(2)]
    exact.append(_raw_offer(2, 10.0, int=40))
    relaxed = [_raw_offer(10 + i, 22.0, int=40) for i in range(6)]
    client, _ = _client_with_offers(monkeypatch, [exact, relaxed])
    advisor = TradeAdvisor()
    monkeypatch.setattr(advisor, "_get_trade2", lambda: client)
    res = advisor.price_check_item(INT_HELMET)
    assert res.market_fit[-1].startswith("Compared only with Int bases")
    assert res.relaxation_steps == 1
    assert res.recommended_market_value_exalted == 22.0


def test_unread_offers_do_not_count_as_enough_comparables(monkeypatch: pytest.MonkeyPatch) -> None:
    """39 of the 40 offers read are on other bases: the 20 unread ones prove nothing."""
    from poe2brain.trade.advisor import TradeAdvisor

    exact = [_raw_offer(i, 1.0 + i, dex=27, int=27) for i in range(39)]
    exact += [_raw_offer(39 + i, 50.0 + i, int=40) for i in range(21)]
    relaxed = [_raw_offer(100 + i, 70.0, int=40) for i in range(12)]
    client, _ = _client_with_offers(monkeypatch, [exact, relaxed])
    advisor = TradeAdvisor()
    monkeypatch.setattr(advisor, "_get_trade2", lambda: client)
    res = advisor.price_check_item(INT_HELMET)
    assert res.relaxation_steps == 1
    assert res.recommended_market_value_exalted == 70.0


def test_own_offers_on_the_first_page_do_not_stop_the_reading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    offers = [_raw_offer(i, 1.0 + i, int=40) for i in range(35)]
    for offer in offers[:15]:
        offer["listing"]["account"]["name"] = "PlayerOne#4242"
    client, asked = _client_with_offers(monkeypatch, [offers])
    report = client.price_check(
        {"query": {"status": {"option": "securable"}}},
        league="Standard",
        limit=15,
        exclude_accounts=["PlayerOne#4242"],
        allowed_attributes=frozenset({"int"}),
    )
    assert asked == [15, 10]
    assert len(report.own_listings) == 15
    assert [row.price_exalted for row in report.listings] == [16.0 + i for i in range(10)]


def test_own_offers_are_read_past_without_attribute_matching(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rings have no attributes to match, but 15 own asks must not hide the market either."""
    offers = [_raw_offer(i, 1.0 + i) for i in range(40)]
    for offer in offers[:15]:
        offer["listing"]["account"] = {"name": "PlayerOne#4242"}
    query = {"query": {"status": {"option": "securable"}}}
    client, asked = _client_with_offers(monkeypatch, [offers, offers[15:]])
    report = client.price_check(
        query, league="Standard", limit=15, exclude_accounts=["PlayerOne#4242"]
    )
    assert asked == [15, 10]
    assert len(report.listings) == 10 and len(report.own_listings) == 15
    asked.clear()
    # Nothing of the player's own on the first page: no extra request.
    client.price_check(query, league="Standard", limit=15, exclude_accounts=["PlayerOne#4242"])
    assert asked == [15]


def test_many_offers_of_one_seller_do_not_stop_the_reading(monkeypatch: pytest.MonkeyPatch) -> None:
    offers = [_raw_offer(i, 1.0 + i, int=40) for i in range(35)]
    for offer in offers[:15]:
        offer["listing"]["account"]["name"] = "bulk#1"
    client, asked = _client_with_offers(monkeypatch, [offers])
    report = client.price_check(
        {"query": {"status": {"option": "securable"}}},
        league="Standard",
        limit=15,
        allowed_attributes=frozenset({"int"}),
    )
    assert asked == [15, 10]
    assert report.distribution.count_securable == 11


@pytest.mark.parametrize("error", ["timeout", "browser"])
def test_blocked_extra_page_without_any_price(monkeypatch: pytest.MonkeyPatch, error: str) -> None:
    """Only a browser check has something to hand over; other errors leave the item unpriced."""
    import httpx

    from poe2brain.http import BrowserVerificationRequired

    offers = [_raw_offer(i, 1.0 + i, dex=27, int=27) for i in range(40)]
    client, asked = _client_with_offers(monkeypatch, [offers])
    first_page = client.fetch
    blocked: Exception = httpx.ReadTimeout("slow")
    if error == "browser":
        blocked = BrowserVerificationRequired("https://x/q", "Open the link.")

    def _fetch(ids: Any, **kwargs: Any) -> list[dict[str, Any]]:
        if asked:
            raise blocked
        return first_page(ids, **kwargs)

    monkeypatch.setattr(client, "fetch", _fetch)
    query = {"query": {"status": {"option": "securable"}}}
    options: dict[str, Any] = {"league": "Standard", "allowed_attributes": frozenset({"int"})}
    if error == "browser":
        with pytest.raises(BrowserVerificationRequired):
            client.price_check(query, limit=15, **options)
        return
    report = client.price_check(query, limit=15, **options)
    assert report.recommended_market_value_exalted is None
    assert any(w.startswith("Could not read further offers") for w in report.fixer_warnings)


@pytest.mark.parametrize("error", ["timeout", "rate_limit", "browser"])
def test_failed_extra_page_keeps_the_offers_already_found(
    monkeypatch: pytest.MonkeyPatch, error: str
) -> None:
    import httpx

    from poe2brain.http import BrowserVerificationRequired

    errors: dict[str, Exception] = {
        "timeout": httpx.ReadTimeout("slow"),
        "rate_limit": httpx.HTTPError("rate limited"),
        "browser": BrowserVerificationRequired("https://x/q", "Open the link."),
    }
    offers = [_raw_offer(i, 1.0 + i, dex=27, int=27) for i in range(8)]
    offers += [_raw_offer(8 + i, 100.0, int=40) for i in range(40)]
    client, asked = _client_with_offers(monkeypatch, [offers])
    first_page = client.fetch

    def _fetch(ids: Any, **kwargs: Any) -> list[dict[str, Any]]:
        if asked:
            raise errors[error]
        return first_page(ids, **kwargs)

    monkeypatch.setattr(client, "fetch", _fetch)
    report = client.price_check(
        {"query": {"status": {"option": "securable"}}},
        league="Standard",
        limit=15,
        allowed_attributes=frozenset({"int"}),
    )
    assert len(report.listings) == 7
    assert report.recommended_market_value_exalted == 100.0
    assert report.other_attribute_offers == 8
    assert any(w.startswith("Could not read further offers") for w in report.fixer_warnings)


@pytest.mark.parametrize("error", ["rate_limit", "browser"])
@pytest.mark.parametrize("found", [0, 1])
def test_blocked_later_search_keeps_the_price_already_found(
    monkeypatch: pytest.MonkeyPatch, error: str, found: int
) -> None:
    import httpx

    from poe2brain.http import BrowserVerificationRequired
    from poe2brain.trade.advisor import TradeAdvisor

    blocked: Exception = httpx.HTTPError("rate limited")
    if error == "browser":
        blocked = BrowserVerificationRequired("https://x/q", "Open the link.")
    offers = [_raw_offer(i, 1.0 + i, dex=27, int=27) for i in range(15 - found)]
    offers += [_raw_offer(20 + i, 30.0, int=40) for i in range(found)]
    offers += [_raw_offer(40 + i, 90.0, int=40) for i in range(20)]
    client, asked = _client_with_offers(monkeypatch, [offers, offers, offers, offers])
    first_page = client.fetch

    def _fetch(ids: Any, **kwargs: Any) -> list[dict[str, Any]]:
        if asked:
            raise blocked
        return first_page(ids, **kwargs)

    monkeypatch.setattr(client, "fetch", _fetch)
    advisor = TradeAdvisor()
    monkeypatch.setattr(advisor, "_get_trade2", lambda: client)
    if not found:
        with pytest.raises(type(blocked)):
            advisor.price_check_item(INT_HELMET)
        return
    res = advisor.price_check_item(INT_HELMET)
    assert res.recommended_market_value_exalted == 30.0
    assert res.confidence == "low"
    assert any(w.startswith("Could not search for more offers") for w in res.fixer_warnings)


def test_cli_shows_range_confidence_and_market(monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from poe2brain.cli import app
    from poe2brain.mcp import trade_tools

    rows = [_listing(float(p), f"s{p}#1") for p in (10, 12, 13, 14, 20, 26)]
    advisor, _ = _advisor_with_steps(monkeypatch, [(rows, 49)])
    result = advisor.price_check_item(HELMET).model_dump(mode="json")
    monkeypatch.setattr(trade_tools, "execute_price_check", lambda *a, **k: result)
    shown = CliRunner().invoke(app, ["trade", "check", "--text", HELMET])
    text = " ".join(shown.output.split())
    assert shown.exit_code == 0, shown.output
    assert "Price range: 12.25–13.5 Ex (confidence: ok)" in text
    assert "Compared only with Dex/Int bases" in text


def test_triage_table_marks_an_uncertain_price(monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from poe2brain.cli import app
    from poe2brain.mcp import trade_tools

    advisor, _ = _advisor_with_steps(monkeypatch, [([_listing(12.0, "s#1")], 1)])
    monkeypatch.setattr(advisor, "_divine_rate_exalted", lambda league: None)
    report = advisor.triage_clipboard_dump([HELMET]).model_dump(mode="json")
    assert report["entries"][0]["confidence"] == "low"
    monkeypatch.setattr(trade_tools, "execute_triage_dump", lambda *a, **k: report)
    shown = CliRunner(env={"COLUMNS": "200"}).invoke(app, ["trade", "triage", "--text", HELMET])
    assert shown.exit_code == 0, shown.output
    assert "12.0 (uncertain)" in shown.output


def test_interrupted_reading_is_reported_when_another_search_wins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    exact = [_raw_offer(i, 50.0 + i, int=40) for i in range(2)]
    # The relaxed search finds one fitting offer, then its second page fails.
    relaxed = [_raw_offer(100 + i, 1.0 + i, dex=27, int=27) for i in range(14)]
    relaxed += [_raw_offer(200 + i, 60.0 + i, int=40) for i in range(20)]
    client, _ = _client_with_offers(monkeypatch, [exact, relaxed, relaxed, relaxed])
    fetch = client.fetch

    def _fetch(ids: Any, **kwargs: Any) -> list[dict[str, Any]]:
        if "max_items" not in kwargs:
            raise httpx.ConnectError("network down")
        return fetch(ids, **kwargs)

    monkeypatch.setattr(client, "fetch", _fetch)
    from poe2brain.trade.advisor import TradeAdvisor

    advisor = TradeAdvisor()
    monkeypatch.setattr(advisor, "_get_trade2", lambda: client)
    res = advisor.price_check_item(INT_HELMET)
    assert res.relaxation_steps == 0 and res.price_range_low_exalted >= 50
    assert sum("Could not read further offers" in w for w in res.fixer_warnings) == 1
