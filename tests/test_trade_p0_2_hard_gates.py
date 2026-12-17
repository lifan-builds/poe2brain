# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Offline Trade2 replays with synthetic public item shapes and synced crafting pools."""

import json
from urllib.parse import parse_qs, urlparse

import pytest

from poe2brain.mcp.core_tools import poe2_trade_link
from poe2brain.trade.item_parser import parse_clipboard_item
from poe2brain.trade.link_builder import build_trade_link, calibrate_filter_band
from poe2brain.trade.trade2_client import Trade2Client, TradeSearchResponse
from poe2brain.trade.upgrade_queries import compare_unfinished_upgrades
from poe2brain.trade.value_picks import curate_value_picks, search_and_curate_picks


def offer(lid, base, mods=(), price=5, **fields):
    return {
        "id": lid,
        "listing": {
            "account": {"name": lid},
            "fee": 10,
            "price": {"amount": price, "currency": "exalted"},
        },
        "item": {
            "baseType": base,
            "rarity": "Rare",
            "ilvl": 82,
            "explicitMods": list(mods),
            **fields,
        },
    }


@pytest.mark.parametrize("threshold,success", [(40, False), (44, True)])
def test_e5660_alloy_rechecks_surviving_cold_roll(monkeypatch, tmp_path, threshold, success):
    ring = offer(
        "base",
        "Gold Ring",
        ["+20 to maximum Life", "+40% to Fire Resistance", "+35% to Cold Resistance"],
    )
    link = build_trade_link(
        category="ring",
        stats=[("increased Explicit Resistance Modifier magnitudes", 25, 25), "cold resistance:35"],
        exclude_stats=[("cold resistance", threshold, None)],
        live=False,
    )
    monkeypatch.setattr(
        "poe2brain.trade.price_snapshot.resolve_crafting_prices",
        lambda league: ({"Sovereign Alloy": 7, "Omen of Sinistral Crystallisation": 2}, {}),
    )
    with Trade2Client(cache_dir=tmp_path) as trade:
        trade.search = lambda *a, **kw: TradeSearchResponse(
            id="q", trade_url="trade/q", total=1, result=["base"]
        )
        trade.fetch = lambda *a, **kw: [ring]
        result = compare_unfinished_upgrades(
            trade,
            ("alloy", link.trade2_query),
            None,
            [],
            league="Standard",
            securable_only=True,
            max_price=None,
            level=None,
            include_semi_finished=True,
        )
    assert result["comparisons"]
    plans = [row for row in result["comparisons"] if row["options"]]
    assert bool(plans) == success
    if success:
        assert plans[0]["options"][0]["lever"] == "Sovereign Alloy"
        assert "+43% to Cold Resistance" in plans[0]["expected_item_text"]


def curate(*rows, **kw):
    return curate_value_picks(raw_entries=rows, currency_rates={"gcp": 2, "divine": 100}, **kw)


@pytest.mark.parametrize(
    "slot,base",
    [
        ("Helmet", "Lace Hood"),
        ("Boots", "Drakeskin Boots"),
        ("Gloves", "Unknown Gloves"),
        ("Body Armour", "Tattered Robe"),
    ],
)
def test_e5325_incompatible_bases(slot, base):
    row = offer(
        "bad",
        base,
        ["+140 to maximum Life"],
        properties=[{"name": "Evasion Rating", "values": [["400", 0]]}],
    )
    result = curate(row, slot=slot, build_archetype={"defence": "Armour-Evasion"})
    assert not result.top_picks
    assert result.market_summary.verification_receipt["rejected_by_reason"] == {
        "incompatible_defence_base": 1
    }


def test_e5325_base_uses_native_defence_and_mcp_shopping():
    rows = [
        offer(
            "ev",
            "Lace Hood",
            ["+500 to Armour"],
            properties=[{"name": "Armour", "values": [["500", 0]]}],
        ),
        offer("hybrid", "Brimmed Helm"),
    ]
    res = poe2_trade_link(
        shopping_list=[
            {
                "category": "armour.helmet",
                "raw_entries": rows,
                "build_archetype": {"defence": "Armour-Evasion"},
            }
        ],
        live=False,
    )
    assert [p["listing_id"] for p in res["slots"][0]["top_picks"]] == ["hybrid"]
    assert not curate(*rows, slot="Helmet", build_archetype={"defence": "Pure Armour"}).top_picks


FIRE = {"weapon_mode": "bolts", "damage_type": "Fire", "physical_thorns": True}


def bow(lid, element="Fire", price=10, dps=300, sockets=1, **extra):
    return offer(
        lid,
        "Makeshift Crossbow",
        [f"Adds 10 to 30 {element} Damage"],
        price=price,
        extended={"dps": dps, "pdps": dps - 40, "edps": 40},
        sockets=[{"type": "rune"}] * sockets,
        **extra,
    )


def test_e5366_bolts_dead_damage_and_equipped_baseline():
    rows = [
        offer("cannon", "Trarthan Cannon"),
        offer("implicit", "Makeshift Crossbow", implicitMods=["Cannot load or fire Ammunition"]),
        offer("grenades", "Siege Crossbow"),
        bow("fake", "Lightning", price=1, dps=950),
        bow("cold", "Cold", price=1, dps=900),
        bow("pollution", enchantMods=["Gain 12% of Damage as Extra Fire Damage"]),
        bow("equal", price=1, dps=275),
        bow("clean"),
    ]
    result = curate(
        *rows,
        category="weapon.crossbow",
        stat_weights={"dps": 1},
        build_archetype=FIRE,
        equipped_item={"total_dps": 275},
    )
    assert [p.listing_id for p in result.top_picks] == ["clean"]
    assert result.top_picks[0].raw_weighted_sum == 300
    assert result.market_summary.verification_receipt["rejected_by_reason"] == {
        "grenade_only_base": 3,
        "off_element_damage": 2,
        "global_fire_gain": 1,
        "no_equipped_improvement": 1,
    }
    assert curate(
        rows[0], category="weapon.crossbow", build_archetype={"weapon_mode": "grenades"}
    ).top_picks


def gem(lid, level, required, price, quality=20, sockets=5, corrupted=True):
    return offer(
        lid,
        "Spark",
        price=price,
        rarity="Gem",
        corrupted=corrupted,
        properties=[
            {"name": "Level", "values": [[str(level), 0]]},
            {"name": "Quality", "values": [[f"+{quality}%", 1]]},
        ],
        requirements=[{"name": "Level", "values": [[str(required), 0]]}],
        sockets=[{"group": 0}] * sockets,
    )


@pytest.mark.parametrize(
    "price,winner,verdict",
    [(13, "clean", "buy_clean_plus_4gcp"), (10, "good", "buy_corrupted_non_degraded")],
)
def test_e5447_corruption_retains_requirement_and_quality_cost(price, winner, verdict):
    rows = [
        gem("19to18", 18, 84, 1),
        gem("20to19", 19, 90, 1),
        gem("clean", 19, 84, 4, quality=0, corrupted=False),
        gem("good", 19, 84, price, quality=22),
    ]
    result = curate(*rows, category="gem.activegem")
    assert [p.listing_id for p in result.top_picks] == [winner]
    pick = result.top_picks[0]
    assert pick.required_level == 84 and pick.gem_level == 19 and pick.gem_sockets == 5
    assert pick.gem_comparison["verdict"] == verdict
    assert pick.gem_comparison["clean_plus_4gcp_ex"] == 12
    assert result.market_summary.verification_receipt["rejected_by_reason"]["degraded_gem"] == 2
    assert curate(rows[0], allow_degraded_gems=True).top_picks
    assert not curate(
        rows[-1], gem("wrong", 19, 84, 1, quality=0, sockets=4, corrupted=False), corrupted=True
    ).top_picks


def test_e5447_clipboard():
    item = parse_clipboard_item("""Item Class: Skill Gems
Rarity: Gem
Spark
--------
Level: 18 (augmented)
Quality: +20%
Sockets: 5
--------
Requirements:
Level: 84
--------
Corrupted""")
    assert (
        item.gem_level,
        item.quality,
        item.gem_sockets,
        item.requirements.level,
        item.corrupted,
    ) == (18, 20, 5, 84, True)


def test_e5447_clean_quote_from_separate_search(tmp_path):
    rows = {
        "clean": gem("clean", 19, 84, 4, 0, corrupted=False),
        "expensive": gem("expensive", 19, 84, 19),
    }
    with Trade2Client(cache_dir=tmp_path) as trade:
        trade._resolve_currency_rates = lambda league: ({"divine": 100, "chaos": 10, "gcp": 2}, 100)

        def search(body, **kw):
            filters = body["query"]["filters"]
            clean = filters["misc_filters"]["filters"]["corrupted"]["option"] == "false"
            if clean:
                assert filters["type_filters"]["filters"]["quality"] == {"max": 0}
            lid = "clean" if clean else "expensive"
            return TradeSearchResponse(id="q", trade_url="trade/q", result=[lid], total=1)

        trade.search = search
        trade.fetch = lambda ids, **kw: [rows[i] for i in ids]
        report = search_and_curate_picks(
            trade2_client=trade,
            category="gem.activegem",
            corrupted=True,
            min_quality=20,
            dual_pass=False,
        )
    assert not report.top_picks
    (comparison,) = report.market_summary.verification_receipt["gem_comparisons"]
    assert comparison["verdict"] == "buy_clean_plus_4gcp"


def test_e5552_curated_delivery():
    rows = [
        offer(f"r{i}", "Gold Ring", [f"+{n + i} to maximum Life" for n in range(1, 16)], price=i)
        for i in range(1, 7)
    ]
    rows.append(offer("junk", "Gold Ring", ["+10 to Intelligence"]))
    result = curate(*rows, total_market_matches=2000, exclude_mods=["Intelligence"])
    assert len({p.listing_id for p in result.top_picks}) == len(result.top_picks) == 3
    assert result.top_picks[0].pick_role == "best_overall_value"
    assert all(len(p.mods) == 15 for p in result.top_picks)
    for url in [result.fallback_search_url, *(p.permanent_url for p in result.top_picks)]:
        q = json.loads(parse_qs(urlparse(url).query)["q"][0])["query"]
        assert "account" not in q["filters"]["trade_filters"]["filters"]
        assert q["type"] == "Gold Ring" and q["stats"][0]["filters"]
    ms = result.market_summary
    assert ms.filter_band["action"] == "tighten"
    assert [calibrate_filter_band(n)["action"] for n in (9, 10, 35, 36, 100)] == [
        "relax_optional_filters",
        "keep",
        "keep",
        "tighten",
        "tighten",
    ]
    receipt = ms.verification_receipt
    assert receipt["applied_exclusions"]["exclude_mods"] == ["Intelligence"]
    assert receipt["rejected_by_reason"]["mod_filter"] == 1
    assert receipt["currency_basis"]["source"] == "supplied"
    assert receipt["snapshot_basis"]["market_matches"] == 2000
    assert "tightened_listing_count" in receipt["unverified_steps"]


def test_e5660_socket_cost_and_native_price():
    profile = {**FIRE, "fire_conversion": {"price_ex": 4, "socket_opportunity_cost_ex": 3}}
    rows = [
        bow("native", price=10),
        bow("converted", "Lightning", price=6),
        bow("no-socket", "Cold", price=1, sockets=0),
        bow("occupied", "Cold", price=1, socketedItems=[{"socket": 0, "baseType": "Iron Rune"}]),
    ]
    result = curate(
        *rows, category="weapon.crossbow", build_archetype=profile, stat_weights={"dps": 1}
    )
    assert [p.listing_id for p in result.top_picks] == ["native", "converted"]
    converted = result.top_picks[1]
    assert converted.effective_total_cost_ex == 13
    assert converted.socket_plan["remaining_sockets"] == 0
    assert converted.socket_plan["global_fire_conversion_pct"] == 0
    assert "Adds 10 to 30 Fire Damage" in converted.pob_item_text
    assert "Lightning" in converted.mods[0]
    assert not curate(
        rows[1], category="weapon.crossbow", build_archetype=profile, max_price_exalted=12
    ).top_picks
    cheaper = curate(
        bow("native", price=20),
        rows[1],
        category="weapon.crossbow",
        build_archetype=profile,
        stat_weights={"dps": 1},
    )
    assert cheaper.top_picks[0].listing_id == "converted"


def test_e5366_baseline_ignores_wasted_equipped_damage():
    current = {
        "physical_dps": 225,
        "total_dps": 425,
        "mods": [{"raw_text": "Adds 50 to 150 Lightning Damage"}],
    }
    result = curate(
        bow("improved", dps=300),
        bow("equal", dps=225),
        category="weapon.crossbow",
        build_archetype=FIRE,
        equipped_item=current,
    )
    assert [p.listing_id for p in result.top_picks] == ["improved"]


def test_e5447_listing_only_and_missing_price(tmp_path):
    rows = [
        gem("degraded", 19, 90, 1),
        gem("good", 19, 84, 9),
        gem("base", 19, 84, 4, 0, corrupted=False),
    ]
    with Trade2Client(cache_dir=tmp_path) as trade:
        listings = trade.parse_listings(rows, league="Standard", currency_rates={"exalted": 1})
    result = curate_value_picks(listings=listings, corrupted=True, currency_rates={"gcp": 2})
    (pick,) = result.top_picks
    assert pick.listing_id == "good" and pick.natural_gem_level == 19
    assert pick.gem_comparison["clean_plus_4gcp_ex"] == 12
    missing = curate_value_picks(listings=listings, corrupted=True, currency_rates={"exalted": 1})
    assert not missing.top_picks
    assert (
        "unverified_self_quality" in missing.market_summary.verification_receipt["unverified_steps"]
    )


def test_e5552_band_preserves_original_hard_filters():
    query = build_trade_link(
        category="ring",
        stats=["life:60"],
        exclude_stats=[("cold resistance", 40, None)],
        max_price="80ex",
        live=False,
    ).trade2_query
    rows = [
        offer(f"ring{i}", "Gold Ring", [f"+{i + 60} to maximum Life"], price=i)
        for i in range(1, 51)
    ]
    result = curate(*rows, category="accessory.ring", total_market_matches=100, base_query=query)
    narrow = json.loads(parse_qs(urlparse(result.fallback_search_url).query)["q"][0])["query"]
    assert narrow["stats"] == query["query"]["stats"]
    assert narrow["filters"]["trade_filters"]["filters"]["price"]["max"] == 35
    assert query["query"]["filters"]["trade_filters"]["filters"]["price"]["max"] == 80


@pytest.mark.parametrize("stat", ["cold resistance", "pseudo.pseudo_total_cold_resistance"])
def test_e5660_structured_exclusions_also_apply_to_finished_items(stat):
    result = curate(
        offer("fail", "Gold Ring", ["+43% to Cold Resistance"]),
        offer("pass", "Gold Ring", ["+39% to Cold Resistance"]),
        category="accessory.ring",
        exclude_mods=[{"stat": stat, "min": 40}],
    )
    assert [p.listing_id for p in result.top_picks] == ["pass"]


def test_e5660_conversion_preserves_native_trade_pins_and_one_free_socket():
    row = bow("bow", "Cold", sockets=2)
    result = curate(
        row,
        category="weapon.crossbow",
        build_archetype={
            **FIRE,
            "fire_conversion": {"price_ex": 1, "socket_opportunity_cost_ex": 2},
        },
    )
    (pick,) = result.top_picks
    assert pick.socket_plan["socketable"] == "Passion of Aldur"
    assert pick.socket_plan["remaining_sockets"] == 1
    query = json.loads(parse_qs(urlparse(pick.permanent_url).query)["q"][0])["query"]
    assert query["filters"]["equipment_filters"]["filters"]["total_augment_sockets"]["min"] == 2
    assert pick.socket_plan["effective_mods"] == ["Adds 10 to 30 Fire Damage"]
    assert row["item"]["explicitMods"] == ["Adds 10 to 30 Cold Damage"]
