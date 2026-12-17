# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Offline Trade2 replays with synthetic public item shapes and synced crafting pools."""

import json
from unittest.mock import Mock
from urllib.parse import parse_qs, urlparse

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.cli._fast_trade import try_fast_trade
from poe2brain.crafting.synthesize import apply_finishing_step
from poe2brain.mcp.core_tools import poe2_trade_link
from poe2brain.models.builds import SlotStatWeights, StatWeightEntry
from poe2brain.models.items import ModDomain, ParsedItem, ParsedMod
from poe2brain.pob.upgrades import compute_slot_trade_weights
from poe2brain.trade.ee2_bundle import get_default_bundle
from poe2brain.trade.item_parser import parse_clipboard_item
from poe2brain.trade.link_builder import (
    build_exchange_trade_url,
    build_prefilled_trade_url,
    build_trade_link,
    build_weighted_sum_trade_query,
    calibrate_filter_band,
)
from poe2brain.trade.socketables import open_socket_count, recommend_socketables
from poe2brain.trade.trade2_client import Trade2Client, TradeSearchResponse
from poe2brain.trade.upgrade_queries import (
    _rolled_equipment_panel,
    compare_unfinished_upgrades,
    targeted_upgrade_queries,
)
from poe2brain.trade.value_picks import (
    curate_shopping_list,
    curate_value_picks,
    search_and_curate_picks,
)


@pytest.fixture(autouse=True)
def isolated_trade_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("POE2BRAIN_LANG", "en")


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
        trade._resolve_currency_rates = lambda _: pytest.fail("unexpected market lookup")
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
            currency_rates={"exalted": 1.0},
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


@pytest.mark.parametrize("requirements", ["Requirements:\nLevel: 84", "Requirements: Level: 84"])
@pytest.mark.parametrize("separator", ["", "--------\n"])
def test_e5447_clipboard_and_fast_trade_json(capsys, requirements, separator):
    text = f"""Item Class: Skill Gems
Rarity: Gem
Spark
--------
Level: 18 (augmented)
Quality: +20%
{separator}Sockets: 5
--------
{requirements}
--------
Corrupted"""
    item = parse_clipboard_item(text, bundle=get_default_bundle())
    assert parse_clipboard_item(text) == item
    assert try_fast_trade(["trade", "parse", "--text", text, "--json"]) == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["gem_sockets"] == 5 and parsed["gem_level"] == 18
    assert parsed["requirements"]["level"] == 84
    assert (
        item.gem_level,
        item.quality,
        item.gem_sockets,
        item.requirements.level,
        item.corrupted,
    ) == (18, 20, 5, 84, True)


@pytest.mark.parametrize("min_quality", [20, 21])
def test_e5447_clean_quote_from_separate_search(tmp_path, min_quality):
    rows = {
        "clean": gem("clean", 19, 84, 4, 0, corrupted=False),
        "corrupted": gem("corrupted", 19, 84, 13, quality=23),
    }
    with Trade2Client(cache_dir=tmp_path) as trade:
        trade._resolve_currency_rates = lambda league: ({"divine": 100, "chaos": 10, "gcp": 2}, 100)

        def search(body, **kw):
            filters = body["query"]["filters"]
            assert body["query"]["status"] == {"option": "securable"}
            misc = filters["misc_filters"]["filters"]
            clean = misc["corrupted"]["option"] == "false"
            if clean:
                assert filters["type_filters"]["filters"]["quality"] == {"max": 0}
                assert "twice_corrupted" not in misc
            else:
                assert misc["twice_corrupted"] == {"option": "true"}
                assert filters["type_filters"]["filters"]["quality"] == {"min": min_quality}
            lid = "clean" if clean else "corrupted"
            return TradeSearchResponse(id="q", trade_url="trade/q", result=[lid], total=1)

        trade.search = search
        trade.fetch = lambda ids, **kw: [rows[i] for i in ids]
        report = search_and_curate_picks(
            trade2_client=trade,
            category="gem.activegem",
            corrupted=True,
            min_quality=min_quality,
            dual_pass=False,
            extra_link_kwargs={"twice_corrupted": True},
        )
    query = decode(report.fallback_search_url)["query"]
    assert query["filters"]["misc_filters"]["filters"]["twice_corrupted"] == {"option": "true"}
    (comparison,) = report.market_summary.verification_receipt["gem_comparisons"]
    assert comparison["clean_plus_4gcp_ex"] == 12
    if min_quality == 20:
        assert not report.top_picks
        assert comparison["verdict"] == "buy_clean_plus_4gcp"
        assert decode(comparison["clean_url"])["query"]["status"] == {"option": "securable"}
    else:
        (pick,) = report.top_picks
        assert (pick.quality, pick.price_ex) == (23, 13)
        assert comparison["verdict"] == "buy_corrupted_non_degraded"
        assert "clean_url" not in comparison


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
    assert open_socket_count(pick.pob_item_text) == 1


def decode(url):
    return json.loads(parse_qs(urlparse(url).query)["q"][0])


@pytest.mark.parametrize("metric,baseline", [("physical_dps", 68), ("total_dps", 76)])
def test_finishing_compares_each_rolled_damage_value(monkeypatch, tmp_path, metric, baseline):
    row = offer(
        "base",
        "Makeshift Crossbow",
        ["+20 to Dexterity"],
        rarity="Magic",
        extended={"pdps": 13.6, "edps": 8, "dps": 21.6},
    )
    link = build_trade_link(
        category="crossbow", stats=["Adds # to # Physical Damage:28"], live=False
    )
    monkeypatch.setattr(
        "poe2brain.trade.price_snapshot.resolve_crafting_prices",
        lambda league: ({"Greater Essence of Abrasion": 2}, {}),
    )
    measured = []

    def accept(item):
        measured.append(getattr(item, metric))
        assert item.total_dps == pytest.approx(item.physical_dps + 8)
        return measured[-1] > baseline

    with Trade2Client(cache_dir=tmp_path) as trade:
        trade.search = lambda body, **kw: TradeSearchResponse(
            id="q", trade_url="trade/q", total=1, result=["base"]
        )
        trade.fetch = lambda *a, **kw: [row]
        report = compare_unfinished_upgrades(
            trade,
            ("physical", link.trade2_query),
            None,
            [],
            league="Standard",
            securable_only=True,
            max_price=None,
            level=None,
            include_semi_finished=True,
            currency_rates={"exalted": 1.0},
            accept_equipment=accept,
        )
    assert min(measured) < baseline < max(measured)
    plan = report["comparisons"][0]["options"][0]
    assert plan["lever"] == "Greater Essence of Abrasion"
    # 1.6 APS, base average 8.5. Only strictly above 34 added damage can win.
    wins = sum(a + b > 68 for a in range(21, 33) for b in range(36, 55))
    assert plan["success_prob"] == pytest.approx(wins / (12 * 19))


@pytest.mark.parametrize("roll,expected", [(10, 110), (20, 120)])
def test_finishing_checks_rolled_energy_shield(monkeypatch, tmp_path, roll, expected):
    row = offer(
        "robe",
        "Tattered Robe",
        ["+20 to Dexterity"],
        properties=[{"name": "Energy Shield", "values": [["100", 0]]}],
    )
    link = build_trade_link(
        category="armour.chest", stats=[("explicit.stat_4052037485", roll, roll)], live=False
    )
    monkeypatch.setattr(
        "poe2brain.trade.price_snapshot.resolve_crafting_prices", lambda _: ({}, {})
    )
    panels = []

    def beats_equipped(item):
        panels.append(item.energy_shield)
        return item.energy_shield > 110

    with Trade2Client(cache_dir=tmp_path) as trade:
        trade.search = lambda *a, **kw: TradeSearchResponse(
            id="q", trade_url="trade/q", total=1, result=["robe"]
        )
        trade.fetch = lambda *a, **kw: [row]
        result = compare_unfinished_upgrades(
            trade,
            ("es", link.trade2_query),
            None,
            [],
            league="Standard",
            securable_only=True,
            max_price=None,
            level=None,
            include_semi_finished=True,
            currency_rates={"exalted": 1.0},
            accept_equipment=beats_equipped,
        )
    assert set(panels) == {expected}
    assert bool(result["comparisons"][0]["options"]) == (expected > 110)


def test_hybrid_defences_replace_local_rolls_and_preserve_unrelated_panels():
    base = ParsedItem(
        base_type="Brimmed Helm",
        armour=180,
        evasion=120,
        quality=20,
        mods=[ParsedMod(raw_text="50% increased Armour")],
    )
    step = {"rarity": base.rarity, "domain": ModDomain.EXPLICIT}
    unrelated = apply_finishing_step(
        base, {**step, "rolled_mod": "+20 to Dexterity", "remove_indices": []}
    )
    assert _rolled_equipment_panel(base, unrelated) == unrelated
    rolled = apply_finishing_step(
        base,
        {
            **step,
            "rolled_mod": "25% increased Armour and Evasion; +20 to Evasion Rating",
            "remove_indices": [0],
        },
    )
    panel = _rolled_equipment_panel(base, rolled)
    assert (panel.armour, panel.evasion, panel.energy_shield) == (150, 180, None)


def test_option_exclusions_discriminate_same_stat_id():
    report = curate(
        offer("forbidden", "Solar Amulet", ["Allocates Barbaric Strength"]),
        offer("other", "Solar Amulet", ["Allocates Beef"]),
        category="accessory.amulet",
        exclude_stats=["explicit.stat_2954116742|50562"],
    )
    assert [p.listing_id for p in report.top_picks] == ["other"]
    assert report.market_summary.verification_receipt["rejected_by_reason"] == {"excluded_stat": 1}


@pytest.mark.parametrize("equipped,winner,quality", [(21, "upgrade", 22), (19, "clean", 20)])
def test_gem_comparison_only_prices_upgrades(equipped, winner, quality):
    report = curate(
        gem("clean", 19, 84, 4, 0, corrupted=False),
        gem("upgrade", 19, 84, 13, 22),
        stat_weights={"quality": 1},
        equipped_item={"base_type": "Spark", "quality": equipped},
    )
    (pick,) = report.top_picks
    assert pick.listing_id == winner and pick.raw_weighted_sum == quality
    assert pick.gem_comparison["clean_plus_4gcp_ex"] == 12
    if winner == "upgrade":
        assert pick.gem_comparison["verdict"] == "buy_corrupted_non_degraded"
        assert pick.gem_comparison["clean_baseline_rejection"] == "no_equipped_improvement"
    else:
        assert pick.gem_comparison["verdict"] == "buy_clean_plus_4gcp"
        assert pick.quality == 0 and pick.effective_total_cost_ex == 12


def test_non_upgrade_cannot_anchor_corrupted_quote():
    report = curate(
        gem("equal", 19, 84, 1, 21),
        gem("upgrade", 19, 84, 13, 22),
        stat_weights={"quality": 1},
        equipped_item={"quality": 21},
        clean_gem_price_ex=4,
    )
    (pick,) = report.top_picks
    assert pick.listing_id == "upgrade" and pick.gem_comparison["corrupted_ex"] == 13


CONVERSION = {**FIRE, "fire_conversion": {"price_ex": 4, "socket_opportunity_cost_ex": 3}}


@pytest.mark.parametrize("convert", [True, False])
def test_stricter_chaos_rate_carries_through_all_in_cost(tmp_path, convert):
    row = bow("ask", "Cold" if convert else "Fire")
    row["listing"]["price"] = {"amount": 2, "currency": "chaos"}
    with Trade2Client(cache_dir=tmp_path) as trade:
        listings = trade.parse_listings([row], league="Standard", currency_rates={"chaos": 3})
    profile = {**FIRE, "fire_conversion": {"price_ex": 1, "socket_opportunity_cost_ex": 1}}
    kwargs = dict(
        listings=listings,
        category="weapon.crossbow",
        build_archetype=profile,
        currency_rates={"chaos": 6.35},
        pob_eval_fn=None
        if convert
        else lambda _: {
            "ask": {
                "pctChange": {"EffectiveDPS": 10},
                "top_off_cost_exalted": 2,
                "effective_total_cost_exalted": 8,
            }
        },
    )
    rejected = curate_value_picks(**kwargs, max_price_exalted=14)
    assert not rejected.top_picks
    assert rejected.market_summary.verification_receipt["rejected_by_reason"] == {
        "all_in_over_budget": 1
    }
    (pick,) = curate_value_picks(**kwargs, max_price_exalted=14.7).top_picks
    assert (pick.price_ex, pick.effective_total_cost_ex) == (12.7, 14.7)
    if convert:
        assert pick.socket_plan["base_price_ex"] == 12.7
        assert pick.socket_plan["total_ex"] == 14.7
    assert listings[0].price_exalted == 6


def test_conversion_omitted_price_uses_snapshot(monkeypatch):
    quote = Mock(prices_ex={"Passion of Aldur": 2}, source="snapshot", as_of=None)
    monkeypatch.setattr("poe2brain.trade.value_picks.load_offline_price_snapshot", lambda *_: quote)
    report = curate(
        bow("cold", "Cold"),
        category="weapon.crossbow",
        build_archetype={**FIRE, "fire_conversion": {"socket_opportunity_cost_ex": 0}},
    )
    (pick,) = report.top_picks
    assert pick.socket_plan["price_source"] == "snapshot"
    assert pick.effective_total_cost_ex == 12


@pytest.mark.parametrize("listing_only", [False, True])
def test_socketable_recommender_sees_full_converted_weapon(tmp_path, listing_only):
    row = bow("occupied", "Cold", sockets=2, socketedItems=[{"socket": 1, "baseType": "Iron Rune"}])
    with Trade2Client(cache_dir=tmp_path) as trade:
        listings = trade.parse_listings([row], league="Standard", currency_rates={"exalted": 1})
    report = curate(
        *([] if listing_only else [row]),
        listings=listings if listing_only else None,
        category="weapon.crossbow",
        build_archetype=CONVERSION,
    )
    (pick,) = report.top_picks
    assert open_socket_count(pick.pob_item_text) == pick.socket_plan["remaining_sockets"] == 0
    assert "Rune: Iron Rune" in pick.pob_item_text
    assert "Rune: Passion of Aldur" in pick.pob_item_text
    assert not recommend_socketables(
        [{"item_text": pick.pob_item_text, "trade_category": "weapon.crossbow"}],
        evaluator=pytest.fail,
        max_unit_price_ex=10,
        price_fn=pytest.fail,
    )


@pytest.mark.parametrize("brick", [False, True])
@pytest.mark.parametrize("cap", [14, 16])
def test_pob_top_off_rechecks_all_in_cost_before_solo_and_cart(brick, cap):
    def evaluate(items):
        assert [entry["id"] for entry in items] == ["converted"]
        return {
            "converted": {
                "pctChange": {"EffectiveDPS": 12},
                "is_brick": brick,
                "top_off_applied": ["Quality"],
                "top_off_cost_exalted": 3,
                "effective_total_cost_exalted": 9 if brick else None,
            }
        }

    floor = []
    report = curate(
        bow("converted", "Lightning", price=6),
        bow("over", "Cold", price=12),
        category="weapon.crossbow",
        build_archetype=CONVERSION,
        max_price_exalted=cap,
        pob_eval_fn=evaluate,
        include_cart_candidates=True,
        eligible_listings_out=floor,
    )
    ms = report.market_summary
    if cap == 14:
        assert not report.top_picks and not report.cart_candidates and not floor
        assert ms.eligible_count == 0 and ms.skipped_unpriced_or_ineligible == 2
        assert ms.verification_receipt["rejected_by_reason"] == {"all_in_over_budget": 2}
    else:
        (pick,) = report.cart_candidates if brick else report.top_picks
        assert pick.effective_total_cost_ex == floor[0].price_exalted == 16


@pytest.mark.parametrize("size", [0, 1, 10, 40])
def test_original_fallback_preserves_exclusions_and_price_cap(size):
    link = build_trade_link(
        category="ring", exclude_stats=[("cold resistance", 40, None)], max_price="80ex", live=False
    )
    rows = [
        offer(f"r{i}", "Gold Ring", [f"+{i + 60} to maximum Life"], price=i)
        for i in range(1, size + 1)
    ]
    report = curate(
        *rows,
        total_market_matches=2000,
        base_query=link.trade2_query,
        fallback_search_url=link.prefilled_url,
    )
    query = decode(report.fallback_search_url)["query"]
    assert query["stats"] == link.trade2_query["query"]["stats"]
    assert any(g["type"] == "not" for g in query["stats"])
    assert query["filters"]["trade_filters"]["filters"]["price"]["max"] == (
        35 if size == 40 else 80
    )
    assert query["status"] == {"option": "securable"}
    if size <= 10:
        assert report.fallback_search_url == link.prefilled_url


@pytest.mark.parametrize(
    "field,value",
    [
        ("equipped_item", 123),
        ("equipped_item", {"invalid": True}),
        ("equipped_item", "123"),
        ("build_archetype", ["fire"]),
        ("build_archetype", {"fire_conversion": True}),
        ("build_archetype", {"fire_conversion": {"price_ex": 0}}),
        ("build_archetype", {"fire_conversion": {"price_ex": True}}),
        ("build_archetype", {"fire_conversion": {"price_ex": "2"}}),
        ("build_archetype", {"fire_conversion": {"price_ex": float("nan")}}),
        ("build_archetype", {"fire_conversion": {"socket_opportunity_cost_ex": -1}}),
        ("build_archetype", {"fire_conversion": {"socket_opportunity_cost_ex": float("inf")}}),
    ],
)
def test_invalid_filters_fail_before_any_search(monkeypatch, field, value):
    monkeypatch.setattr(Trade2Client, "search", lambda *a, **kw: pytest.fail("unexpected search"))
    monkeypatch.setattr(
        Trade2Client, "_resolve_currency_rates", lambda *a: pytest.fail("unexpected pricing")
    )
    option = "--" + field.replace("_", "-")
    cli = CliRunner().invoke(
        app, ["trade", "picks", "--category", "ring", option, json.dumps(value), "--json"]
    )
    assert cli.exit_code and field in cli.output, cli.output
    with pytest.raises(ValueError, match=field):
        curate_shopping_list([{"category": "ring"}, {"category": "ring", field: value}])
    with pytest.raises(ValueError, match=field):
        curate(**{field: value})


@pytest.mark.parametrize("inexact,action", [(True, "verify_count"), (False, "keep")])
def test_live_count_uncertainty_reaches_both_bands_and_receipt(tmp_path, inexact, action):
    with Trade2Client(cache_dir=tmp_path) as trade:
        trade._resolve_currency_rates = lambda _: ({"exalted": 1, "chaos": 2, "divine": 100}, 100)
        trade.search = lambda body, **kw: TradeSearchResponse(
            id="q", trade_url="trade/q", total=35, inexact=inexact, result=[]
        )
        link = build_trade_link(category="ring", live=True, trade2_client=trade)
        report = search_and_curate_picks(category="ring", trade2_client=trade, dual_pass=False)
    for band in (link.filter_band, report.market_summary.filter_band):
        assert band["action"] == action and band["inexact"] is inexact
    receipt = report.market_summary.verification_receipt
    assert receipt["snapshot_basis"]["inexact"] is inexact
    assert ("market_count" in receipt["unverified_steps"]) is inexact


def test_e6397_default_cli_mcp_search_and_exchange_links():
    cli = CliRunner().invoke(app, ["trade", "link", "--category", "ring", "--offline", "--json"])
    assert cli.exit_code == 0, cli.output
    weighted = build_weighted_sum_trade_query("Ring", {"life": 1})
    assert weighted["query"]["status"] == {"option": "securable"}
    assert decode(weighted["prefilled_url"])["query"]["status"] == {"option": "securable"}
    for output in (
        json.loads(cli.stdout),
        poe2_trade_link(category="ring", live=False),
        poe2_trade_link(exchange_want="divine", exchange_have="exalted", live=False),
    ):
        key = "exchange" if output["mode"] == "exchange" else "query"
        for body in (
            output["trade2_query"],
            decode(output["trade_url"]),
            decode(output["prefilled_url"]),
        ):
            assert body[key]["status"] == {"option": "securable"}


@pytest.mark.parametrize("status", [None, "available", "online", "any"])
def test_e6397_status_default_and_explicit_opt_outs(tmp_path, status):
    expected = {"option": status or "securable"}
    filters = {"status": expected} if status else {}
    with Trade2Client(cache_dir=tmp_path) as trade:
        body = trade._prepare_search_body(
            {"type": "Gold Ring"}, status_option=status, securable_only=None, sort=None
        )
    assert body["query"]["status"] == expected
    payload = {"query": {"type": "Gold Ring", **filters}}
    url = build_prefilled_trade_url("Standard", payload)
    assert decode(url)["query"]["status"] == expected
    assert payload["query"] == {"type": "Gold Ring", **filters}
    exchange = build_exchange_trade_url(
        "Standard",
        exchange_payload={"exchange": {"have": ["exalted"], "want": ["divine"], **filters}},
    )
    assert decode(exchange)["exchange"]["status"] == expected
    row = offer("instant", "Gold Ring")
    row["listing"]["account"]["online"] = {"league": "Standard"}
    report = curate(row, category="ring", status=status, fallback_search_url=url)
    (pick,) = report.top_picks
    for link in (pick.buy_url, pick.permanent_url, report.fallback_search_url):
        assert decode(link)["query"]["status"] == expected


def test_e6397_never_widen_empty_search_or_fallback(tmp_path):
    requests = []
    with Trade2Client(cache_dir=tmp_path) as trade:
        trade._resolve_currency_rates = lambda _: ({"exalted": 1, "chaos": 2, "divine": 100}, 100)

        def search(body, **kw):
            requests.append(body["query"]["status"])
            assert kw["status_option"] == "securable" and kw["securable_only"]
            return TradeSearchResponse(id="q", trade_url="trade/q", total=0, result=[])

        trade.search = search
        report = search_and_curate_picks(category="ring", max_price="20ex", trade2_client=trade)
    assert requests and all(s == {"option": "securable"} for s in requests)
    assert decode(report.fallback_search_url)["query"]["status"] == {"option": "securable"}
    stale = build_trade_link(category="ring", status="available", max_price="20ex", live=False)
    report = curate(fallback_search_url=stale.prefilled_url)
    restored = decode(report.fallback_search_url)["query"]
    assert restored == {**stale.trade2_query["query"], "status": {"option": "securable"}}


@pytest.mark.parametrize("securable", [True, False])
def test_e6397_slot_search_uses_requested_status_over_bridge_data(securable):
    service = Mock()
    service.bridge.call.return_value = {
        "trade2Payload": {"query": {"status": {"option": "online"}, "filters": {}}}
    }
    slot = compute_slot_trade_weights(service, "Ring 1", securable_only=securable)
    assert slot.trade2_weighted_filter["query"]["status"] == {
        "option": "securable" if securable else "available"
    }


def test_e6397_targeted_upgrade_queries_default_missing_status():
    weights = SlotStatWeights(
        equipment_slot="Weapon 1",
        equipped_physical_dps=125,
        weights=[
            StatWeightEntry(
                stat_id="explicit.stat_1509134228",
                stat_label="#% increased Physical Damage",
                weight=1,
                roll_min=10,
                roll_max=90,
            )
        ],
        trade2_weighted_filter={"query": {"filters": {}}},
    )
    queries = targeted_upgrade_queries(weights, resistance_floors={"cold": 20})
    assert len(queries) == 2
    assert all(q["query"]["status"] == {"option": "securable"} for _, q in queries)
    assert "status" not in weights.trade2_weighted_filter["query"]


def test_equipped_clipboard_text_and_stats_share_the_same_baseline():
    text = """Item Class: Skill Gems
Rarity: Gem
Spark
--------
Level: 19 (augmented)
Quality: +21%
Sockets: 5
--------
Requirements: Level: 84"""
    rows = [gem("equal", 19, 84, 3, 21), gem("upgrade", 19, 84, 13, 22)]
    report = curate(*rows, equipped_item=text, stat_weights={"quality": 1}, clean_gem_price_ex=4)
    assert [p.listing_id for p in report.top_picks] == ["upgrade"]
    assert report.market_summary.verification_receipt["applied_exclusions"]["equipped_metric"] == 21
