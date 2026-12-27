# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Offline Trade2 fixtures, synced 1.0 pools and native PoB2 swaps."""

import json
from copy import deepcopy
from unittest.mock import Mock
from urllib.parse import parse_qs, urlparse

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.crafting.mdp_solver import PriceBook
from poe2brain.crafting.pool import ModPoolEngine
from poe2brain.crafting.synthesize import synthesize_expected_item
from poe2brain.mcp import common
from poe2brain.mcp.core_tools import poe2_trade_link
from poe2brain.mcp.crafting_tools import poe2_craft_semi_plan
from poe2brain.mcp.trade_tools import execute_trade_link, poe2_find_upgrades
from poe2brain.models.builds import SlotStatWeights
from poe2brain.trade.ee2_bundle import get_default_bundle
from poe2brain.trade.finishing import evaluate_finishing_plan, finishing_options, semi_recipes
from poe2brain.trade.link_builder import build_trade_link
from poe2brain.trade.stat_matcher import build_natural_trade_query
from poe2brain.trade.trade2_client import Trade2Client, TradeSearchResponse, parse_fetch_item
from poe2brain.trade.upgrade_queries import _open_affix_queries, compare_unfinished_upgrades
from poe2brain.trade.value_picks import search_and_curate_picks

PREFIXES = [
    "100% increased Physical Damage",
    "Adds 12 to 20 Fire Damage",
    "Adds 5 to 23 Lightning Damage",
]
LEFT = "Omen of Sinistral Crystallisation"
RIGHT = "Omen of Dextral Crystallisation"
BATTLE = "Perfect Essence of Battle"
GREATER = "Greater Essence of Insulation"
PRICES = {
    LEFT: 2,
    RIGHT: 3,
    BATTLE: 5,
    "Sovereign Alloy": 7,
    "Swift Alloy": 6,
    "Mystic Alloy": 12,
    "Preserved Jawbone": 1,
    "Omen of the Liege": 2,
    "Omen of Dextral Necromancy": 4,
    GREATER: 2,
    "Divine Orb": 100,
}
BOOK = PriceBook.build(PRICES, use_fallback_prices=False)


@pytest.fixture(scope="module")
def engine():
    with ModPoolEngine() as engine:
        yield engine


def item(base, *mods, **extra):
    return parse_fetch_item(dict(baseType=base, ilvl=82, explicitMods=list(mods), **extra))


def test_full_prefix_crossbow_dextral_perfect_battle(engine):
    bow = item("Siege Crossbow", *PREFIXES, "+20 to Dexterity")
    target = {
        "label": "# to Level of all Attack Skills",
        "bounds": {"min": 3},
        "base_price": 4,
        "retained": PREFIXES,
    }
    plan = evaluate_finishing_plan(engine, BOOK, bow, target)
    assert plan["lever"] == BATTLE and plan["omens"] == [RIGHT]
    assert plan["success_prob"] == 1 and plan["base_replacement_cost"] == 0
    assert plan["expected_total_ex"] == 12
    text = synthesize_expected_item(bow, plan)
    assert "+3 to Level of all Attack Skills" in text and "Dexterity" not in text
    assert all(m in text for m in PREFIXES)


def test_full_suffix_fracture_exact_removal_denominator_and_brick_ev(engine):
    bow = item(
        "Siege Crossbow",
        *PREFIXES,
        "+20 to Dexterity",
        "10% increased Attack Speed",
        fracturedMods=["+22 to Strength"],
    )
    target = {
        "lever": BATTLE,
        "removal_side": "suffix",
        "base_price": 20,
        "retained": ["#% increased attack speed"],
    }
    plan = evaluate_finishing_plan(engine, BOOK, bow, target)
    assert plan["n_removable"] == 2 and plan["success_prob"] == 0.5
    assert plan["collateral_remove_probability"] == 0.5
    assert plan["base_replacement_cost"] == 10
    assert plan["expected_total_ex"] == (20 + 8) / 0.5
    text = synthesize_expected_item(bow, plan)
    assert "{fractured}+22 to Strength" in text and "10% increased Attack Speed" in text
    assert "Dexterity" not in text
    target["retained"].append("# to dexterity")
    assert evaluate_finishing_plan(engine, BOOK, bow, target) is None


@pytest.mark.parametrize(
    ("base", "lever", "expected"),
    [
        ("Heavy Belt", "Sovereign Alloy", "25% increased Explicit Resistance Modifier magnitudes"),
        ("Gold Ring", "Swift Alloy", "8% increased Attack Speed"),
        ("Drakeskin Boots", "Mystic Alloy", "to Spirit"),
        ("Gold Ring", "Sovereign Alloy", "25% increased Explicit Resistance Modifier magnitudes"),
    ],
)
def test_exact_one_prefix_replacement(engine, base, lever, expected):
    source = item(
        base,
        "+20 to maximum Life",
        "+40% to Fire Resistance",
        "+35% to Cold Resistance",
        implicitMods=["+20% to Lightning Resistance"],
    )
    plan = evaluate_finishing_plan(engine, BOOK, source, {"lever": lever, "removal_side": "prefix"})
    assert plan["success_prob"] == 1 and plan["omens"] == [LEFT]
    text = synthesize_expected_item(source, plan)
    assert expected in text and "maximum Life" not in text
    if lever == "Sovereign Alloy":
        assert "+50% to Fire Resistance" in text and "+43% to Cold Resistance" in text
        assert "+20% to Lightning Resistance" in text
    assert "+40% to Fire Resistance" in [m.raw_text for m in source.mods]


def test_aggregate_resistance_floor_keeps_all_three_suffixes(engine):
    ring = item(
        "Gold Ring",
        "+20 to maximum Life",
        "+40% to Fire Resistance",
        "+35% to Cold Resistance",
        "+34% to Lightning Resistance",
    )
    plan = evaluate_finishing_plan(
        engine, BOOK, ring, {"lever": "Sovereign Alloy", "retained": ["+#% total Resistance"]}
    )
    assert plan["success_prob"] == 1 and plan["omens"] == [LEFT]
    text = synthesize_expected_item(ring, plan)
    assert "+42% to Lightning Resistance" in text
    assert "+50% to Fire Resistance" in text and "+43% to Cold Resistance" in text


def test_swift_alloy_ignores_removed_belt_grant_even_with_an_open_suffix(engine):
    belt = item("Heavy Belt", "+20 to maximum Life", "+40% to Fire Resistance")
    assert any(m.currency_name == "Swift Alloy" for m in engine.get_mod_tiers("Belts"))
    assert "Belts" not in engine.resolve_lever("Swift Alloy").forced_mods
    assert "Swift Alloy" not in {r["lever"] for r in semi_recipes(engine, "belt", 80)["recipes"]}
    assert evaluate_finishing_plan(engine, BOOK, belt, {"lever": "Swift Alloy"}) is None
    query = build_trade_link(
        category="belt", stats=["explicit.stat_731781020"], live=False
    ).trade2_query
    labels = {k: v for _, k, v in get_default_bundle().official_stats_flat}
    variants = list(_open_affix_queries(query, labels))
    assert variants and all(side == "prefix" for _, _, _, side, _ in variants)
    assert "empty_prefix_mods" in str(variants) and "suffix_mods" not in str(variants)


def test_swift_needs_room_for_grant_after_removing_prefix(engine):
    ring = item(
        "Gold Ring",
        "+20 to maximum Life",
        "+40% to Fire Resistance",
        "+35% to Cold Resistance",
        "+34% to Lightning Resistance",
    )
    assert (
        evaluate_finishing_plan(
            engine, BOOK, ring, {"lever": "Swift Alloy", "removal_side": "prefix"}
        )
        is None
    )
    # All three suffixes can make room, but removing the prefix still spends the alloy.
    plans, _ = finishing_options(engine, BOOK, ring, lever="Swift Alloy")
    assert {tuple(plan["omens"]): plan["success_prob"] for plan in plans} == {
        (): 3 / 4,
        (RIGHT,): 1,
    }


@pytest.mark.parametrize("full", [True, False])
def test_liege_jawbone_omits_unneeded_necromancy(engine, full):
    bow = item("Siege Crossbow", *(PREFIXES if full else PREFIXES[:2]))
    target = {"label": "Grenades have #% chance to activate a second time"}
    plan = evaluate_finishing_plan(engine, BOOK, bow, target)
    assert plan["lever"] == "Preserved Jawbone"
    assert plan["omens"] == ["Omen of the Liege"] + ([] if full else ["Omen of Dextral Necromancy"])
    assert plan["craft_material_ex"] == (3 if full else 7)
    assert "{desecrated}Grenades have 20% chance" in synthesize_expected_item(bow, plan)


@pytest.mark.parametrize(
    ("label", "boss"),
    [
        ("Attacks Chain an additional time", "Omen of the Sovereign"),
        ("#% increased Reload speed", "Omen of the Blackblooded"),
    ],
)
def test_boss_only_selects_matching_pool(engine, label, boss):
    bow = item("Siege Crossbow", *PREFIXES)
    plan = evaluate_finishing_plan(engine, BOOK, bow, {"label": label})
    assert plan["omens"] == [boss]
    assert plan["expected_total_ex"] is None


def test_full_suffix_collarbone_needs_only_boss_omen(engine):
    ring = item(
        "Gold Ring",
        "+40% to Fire Resistance",
        "+35% to Cold Resistance",
        "+34% to Lightning Resistance",
    )
    target = {"label": "#% increased Spell Damage while on Full Energy Shield"}
    plan = evaluate_finishing_plan(engine, BOOK, ring, target)
    assert plan["lever"] == "Preserved Collarbone"
    assert plan["omens"] == ["Omen of the Blackblooded"]
    assert "{desecrated}20% increased Spell Damage" in synthesize_expected_item(ring, plan)


def test_rib_obeys_synced_armour_restriction(engine):
    gloves = item("Linen Wraps", "+20 to Dexterity")
    plan = evaluate_finishing_plan(
        engine, BOOK, gloves, {"label": "#% increased Magnitude of Ailments you inflict"}
    )
    assert plan["lever"] == "Preserved Rib" and plan["omens"] == ["Omen of Dextral Necromancy"]
    assert "{desecrated}15% increased Magnitude" in synthesize_expected_item(gloves, plan)


def test_magic_two_mod_upgrade_keeps_both_and_rolls_within_target(engine):
    boots = item(
        "Drakeskin Boots", "30% increased Movement Speed", "+35% to Cold Resistance", rarity="Magic"
    )
    target = {"label": "#% to Fire Resistance", "bounds": {"min": 34}, "base_price": 6}
    plan = evaluate_finishing_plan(engine, BOOK, boots, target)
    assert plan["lever"] == GREATER and plan["steps"][0]["remove_indices"] == []
    forced = evaluate_finishing_plan(engine, BOOK, boots, {"lever": GREATER})
    assert forced["success_prob"] == 1 and forced["lever"] == GREATER
    assert plan["success_prob"] == pytest.approx(2 / 5)
    assert plan["expected_total_ex"] == pytest.approx(20)
    text = synthesize_expected_item(boots, plan)
    assert text.startswith("Rarity: RARE") and "+35% to Cold Resistance" in text
    assert "30% increased Movement Speed" in text and "+34% to Fire Resistance" in text


@pytest.mark.parametrize(
    ("lever", "dest"),
    [
        ("Blazing Flux", "Fire"),
        ("Crackling Flux", "Lightning"),
        ("Void Flux", "Chaos"),
        ("Chilling Flux", "Cold"),
    ],
)
def test_flux_converts_surplus_same_tier_and_respects_protection(engine, lever, dest):
    source = "Cold" if dest != "Cold" else "Fire"
    ring = item("Gold Ring", f"+42% to {source} Resistance")
    target = {"lever": lever, "label": f"#% to {dest} Resistance"}
    plan = evaluate_finishing_plan(engine, BOOK, ring, target)
    assert plan["success_prob"] == 1
    text = synthesize_expected_item(ring, plan)
    assert f"to {dest} Resistance" in text and f"to {source} Resistance" not in text
    target["retained"] = [f"#% to {source.lower()} resistance"]
    assert evaluate_finishing_plan(engine, BOOK, ring, target) is None


def test_flux_counts_each_eligible_source_and_preserves_requested_fire(engine):
    ring = item("Gold Ring", "+42% to Fire Resistance", "+35% to Cold Resistance")
    target = {"lever": "Void Flux"}
    assert evaluate_finishing_plan(engine, BOOK, ring, target)["success_prob"] == 1
    target["retained"] = ["+#% total Fire Resistance"]
    plan = evaluate_finishing_plan(engine, BOOK, ring, target)
    assert plan["success_prob"] == plan["collateral_remove_probability"] == 0.5
    text = synthesize_expected_item(ring, plan)
    assert "+42% to Fire Resistance" in text and "Cold Resistance" not in text


def test_removed_omens_never_recommended_or_priced(engine):
    recipes = semi_recipes(engine, "belt", 80)
    assert any(r["lever"] == "Sovereign Alloy" for r in recipes["recipes"])
    for name in [
        "Omen of Homogenising Exaltation",
        "Omen of Homogenising Coronation",
        "Omen of Recombination",
    ]:
        assert name not in json.dumps(recipes)
        assert not engine.resolve_lever(name, allow_legacy=True).is_active_drop_in_patch
        assert (
            evaluate_finishing_plan(
                engine, BOOK, item("Heavy Belt", "+20 to maximum Life"), {"lever": name}
            )
            is None
        )


def assert_anonymous(body):
    query = body["query"]
    assert all(g["type"] in ("and", "count", "not") for g in query["stats"])
    assert len(query["stats"]) <= 3
    misc = query["filters"]["misc_filters"]["filters"]
    assert all(misc[k] == {"option": "false"} for k in ("corrupted", "desecrated", "sanctified"))
    trade = query["filters"]["trade_filters"]["filters"]
    assert "account" not in trade and "option" not in trade["price"]
    assert trade["price"]["max"] > 2
    assert "statgroup.0" not in body["sort"]


@pytest.mark.parametrize(
    ("preset", "side", "value"),
    [
        ("magic_essence", "suffix", {"min": 1, "max": 1}),
        ("exact1_alloy", "prefix", {"min": 1, "max": 1}),
        ("open_desecrate", "empty_suffix", {"min": 1}),
        ("3pref_battle", "prefix", {"min": 3, "max": 3}),
    ],
)
def test_anonymous_presets_guard_weight_and_option_in_serialized_url(preset, side, value):
    link = build_trade_link(
        category="crossbow",
        semi_finished_preset=preset,
        seller_account="abc",
        weighted_stats={"life": 2},
        max_price="2d",
        live=False,
    )
    body = json.loads(parse_qs(urlparse(link.prefilled_url).query)["q"][0])
    assert body == link.trade2_query
    assert_anonymous(body)
    assert {"id": f"pseudo.pseudo_number_of_{side}_mods", "value": value} in body["query"]["stats"][
        0
    ]["filters"]


def test_cli_mcp_slot_parity_and_invalid_range():
    result = CliRunner().invoke(
        app,
        [
            "trade",
            "link",
            "-c",
            "ring",
            "--empty-prefix",
            "--suffix-count",
            "1..1",
            "--undesecrated",
            "--unsanctified",
            "--max-price",
            "50ex",
            "--offline",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    body = json.loads(result.stdout)["trade2_query"]
    tool = poe2_trade_link(
        category="ring",
        empty_prefix=True,
        suffix_count="1..1",
        undesecrated=True,
        unsanctified=True,
        max_price="50ex",
        live=False,
    )
    assert body == tool["trade2_query"]
    assert_anonymous(body)
    with pytest.raises(ValueError):
        build_trade_link(category="ring", prefix_count="2..1", live=False)


def test_cli_mcp_recipe_parity():
    result = CliRunner().invoke(
        app, ["craft", "semi-recipes", "--slot", "belt", "--ilvl", "80", "--json"]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["recipes"] == poe2_craft_semi_plan("belt", 80)["recipes"]


@pytest.mark.parametrize(
    ("category", "stat", "required"),
    [
        ("boots", "fire resistance:30", "magic"),
        ("belt", "explicit.stat_731781020", "empty_prefix_mods"),
        ("ring", "explicit.stat_1972391381", "prefix_mods"),
        ("crossbow", "explicit.stat_538981065", "empty_suffix_mods"),
    ],
)
def test_derived_bases_preserve_floors_and_public_constraints(category, stat, required):
    query = build_trade_link(
        category=category, stats=[stat], max_price="2d", seller_account="abc", live=False
    ).trade2_query
    labels = {k: v for _, k, v in get_default_bundle().official_stats_flat}
    variants = list(_open_affix_queries(query, labels, currency_rates={"divine": 122}))
    assert variants and required in str(variants)
    for body, *_ in variants:
        assert_anonymous(body)
        assert body["query"]["filters"]["trade_filters"]["filters"]["price"] == {"max": 244}


def test_multiplier_effects_in_native_pob(engine, private_pob_service):
    svc = private_pob_service
    svc.create_character("Sorceress", "Stormweaver", level=85, slot="semi")
    svc.set_gem_links(["Spark 1/0"], slot="semi")
    swaps = []
    for base, slot, mods, lever, side in [
        ("Linen Wraps", "Gloves", ["+23 to Dexterity"], "Essence of Horror", "suffix"),
        (
            "Gold Ring",
            "Ring 1",
            ["+45 to maximum Life", "+40% to Fire Resistance"],
            "Sovereign Alloy",
            "prefix",
        ),
    ]:
        parsed = item(base, *mods, sockets=[{"type": "rune"}], runeMods=["+10% to Cold Resistance"])
        plan = evaluate_finishing_plan(engine, BOOK, parsed, {"lever": lever, "removal_side": side})
        swaps.append(
            {"targetSlot": slot, "id": slot, "itemText": synthesize_expected_item(parsed, plan)}
        )
    results = svc.bridge.call("diff_items_batch", {"slot": "semi", "items": swaps})["results"]
    assert results[0]["delta"]["ColdResist"] == 16
    assert results[1]["delta"]["ColdResist"] == 10 and results[1]["delta"]["FireResist"] == 50


@pytest.fixture
def offers(monkeypatch):
    trade = Trade2Client(http_client=Mock(), economy=Mock())
    trade._resolve_currency_rates = Mock(
        return_value=({"exalted": 1, "divine": 100, "chaos": 2}, 100)
    )
    monkeypatch.setattr(common, "get_trade2_client", lambda: trade)
    monkeypatch.setattr(
        "poe2brain.trade.price_snapshot.resolve_crafting_prices",
        lambda league: (PRICES, {"price_source": "fixture"}),
    )
    rows = {}
    queries = []

    def search(body, **kwargs):
        queries.append(body)
        q = body["query"]
        types = q["filters"]["type_filters"]["filters"]
        is_bow = types["category"]["option"] == "weapon.crossbow"
        semi = "pseudo_number_of_" in str(q["stats"])
        magic = types.get("rarity", {}).get("option") == "magic"
        if semi:
            assert_anonymous(body)
        lid = "base" if semi else "finished"
        if is_bow:
            base = "Siege Crossbow"
            mods = PREFIXES + (
                ["+20 to Dexterity"] if semi else ["+3 to Level of all Attack Skills"]
            )
        else:
            if semi and not magic:
                return TradeSearchResponse(id="none", trade_url="trade/none", total=0, result=[])
            base = "Straw Sandals"
            mods = ["30% increased Movement Speed", "+35% to Cold Resistance"]
            if not semi:
                mods.append("+33% to Fire Resistance")
        rows[lid] = {
            "id": lid,
            "item": {
                "baseType": base,
                "name": "Storm March",
                "explicitMods": mods,
                "ilvl": 82,
                "rarity": "Magic" if magic else "Rare",
            },
            "listing": {
                "price": {"amount": 4 if semi else 30, "currency": "exalted"},
                "fee": 100,
                "account": {"name": lid, "online": {}},
            },
        }
        return TradeSearchResponse(id=lid, trade_url=f"trade/{lid}", total=1, result=[lid])

    trade.search = search
    trade.fetch = lambda ids, **kw: [rows[lid] for lid in ids]
    return trade, queries


def test_picks_budget_floor_cli_and_mcp(offers):
    _, queries = offers
    result = CliRunner().invoke(
        app,
        [
            "trade",
            "picks",
            "--slot",
            "crossbow",
            "--stat",
            "attack skills:3",
            "--min-dps",
            "150",
            "--include-semi-finished",
            "--budget",
            "2d",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    deal = json.loads(result.stdout)["craft_vs_buy"]
    assert deal["verdict"] == "CRAFT"
    assert deal["finished_floor_ex"] == 30 and deal["expected_total_ex"] == 12
    assert deal["best_semi_base_ex"] == 4 and deal["craft_material_ex"] == 8
    assert deal["savings_ex"] == 18 and deal["savings_ratio"] == 0.6 and deal["success_prob"] == 1
    assert all(
        q["query"]["filters"]["trade_filters"]["filters"]["price"] == {"max": 200} for q in queries
    )
    data = poe2_trade_link(
        slot="crossbow",
        stats=["attack skills:3"],
        min_dps=150,
        max_price="2d",
        include_semi_finished=True,
    )
    assert data["craft_vs_buy"] == deal


def test_more_expensive_craft_loses_to_finished_floor(offers, monkeypatch):
    monkeypatch.setattr(
        "poe2brain.trade.price_snapshot.resolve_crafting_prices",
        lambda league: ({**PRICES, BATTLE: 40}, {}),
    )
    data = poe2_trade_link(
        slot="crossbow", stats=["attack skills:3"], max_price="2d", include_semi_finished=True
    )
    deal = data["craft_vs_buy"]
    assert deal["verdict"] == "BUY_FINISHED" and deal["savings_ex"] == -14
    assert deal["omens"] == [] and deal["expected_total_ex"] == 44


def test_native_upgrades_rank_expected_magic_item_alongside_finished(
    offers, monkeypatch, private_pob_service
):
    trade, _ = offers
    svc = private_pob_service
    monkeypatch.setattr(svc, "_trade_client", trade)
    monkeypatch.setattr(common, "get_build_service", lambda: svc)
    monkeypatch.setattr(common, "ensure_pob_slot_loaded", lambda *a, **kw: True)
    svc.create_character("Sorceress", "Stormweaver", level=85)
    svc.set_gem_links(["Spark 1/0"])
    monkeypatch.setattr(
        svc,
        "compute_slot_trade_weights",
        lambda *a, **kw: SlotStatWeights(
            equipment_slot="Boots",
            trade2_weighted_filter=build_natural_trade_query(
                category="armour.boots", max_price_exalted=50
            ),
        ),
    )
    result = poe2_find_upgrades(
        "Boots",
        stat_filters=["fire resistance >= 30"],
        normalize_craft_topoff=False,
        include_semi_finished=True,
        objective="TotalEHP",
    )
    assert result["craft_vs_buy"]["expected_total_ex"] == 6
    crafted, finished = result["candidates"]
    assert crafted["finishing_plan"]["lever"] == GREATER
    assert result["top_picks"][0]["finishing_plan"] == crafted["finishing_plan"]
    assert crafted["listing"]["price_exalted"] == 4
    assert crafted["effective_total_cost_exalted"] == 6
    assert "+33% to Fire Resistance" in crafted["upgrade_diff"]["candidate_item_text"]
    assert crafted["ehp_gain_per_divine"] > finished["ehp_gain_per_divine"]
    assert crafted["dps_gain_per_divine"] == pytest.approx(
        crafted["upgrade_diff"]["full_dps_delta"] * 100 / 6
    )


def test_two_step_plan_limits_and_expected_consumption(engine):
    boots = item(
        "Drakeskin Boots", "30% increased Movement Speed", "+35% to Cold Resistance", rarity="Magic"
    )
    target = {
        "label": "#% to Fire Resistance",
        "bounds": {"min": 34},
        "base_price": 5,
        "then": {"lever": "Mystic Alloy", "removal_side": "prefix"},
    }
    assert evaluate_finishing_plan(engine, BOOK, boots, target, max_steps=1) is None
    plan = evaluate_finishing_plan(engine, BOOK, boots, target)
    assert plan["expected_total_ex"] == pytest.approx((5 + 2 + 0.4 * 14) / 0.4)
    text = synthesize_expected_item(boots, plan)
    assert "to Spirit" in text and "to Fire Resistance" in text and "Movement Speed" not in text


def test_upgrades_without_build_requires_target_for_cli_and_mcp():
    result = CliRunner().invoke(
        app,
        [
            "trade",
            "upgrades",
            "--equip-slot",
            "Boots",
            "--no-pob",
            "--include-semi-finished",
            "--json",
        ],
    )
    tool = poe2_find_upgrades("Boots", no_pob=True, include_semi_finished=True)
    assert result.exit_code == 1 and not tool["ok"]
    assert "Supply target stats" in tool["error"] == json.loads(result.stdout)["error"]


@pytest.mark.parametrize("quote", [{LEFT: 2}, {}])
def test_single_removable_does_not_require_omen_or_its_quote(engine, quote):
    ring = item("Gold Ring", "+30 to maximum Life", fracturedMods=["+35% to Cold Resistance"])
    book = PriceBook.build({"Sovereign Alloy": 7, **quote}, use_fallback_prices=False)
    plan = evaluate_finishing_plan(
        engine, book, ring, {"lever": "Sovereign Alloy", "base_price": 4}
    )
    assert plan["omens"] == [] and plan["success_prob"] == 1
    assert plan["expected_total_ex"] == 11
    assert "{fractured}+43% to Cold Resistance" in synthesize_expected_item(ring, plan)


@pytest.mark.parametrize("reverse", [False, True])
def test_flux_follow_up_weights_only_branches_that_can_continue(engine, reverse):
    mods = ["+42% to Fire Resistance", "+35% to Cold Resistance"]
    ring = item("Gold Ring", *(mods[::-1] if reverse else mods))
    book = PriceBook.build(
        {"Void Flux": 2, "Blazing Flux": 4, "Crackling Flux": 5}, use_fallback_prices=False
    )
    target = {"lever": "Void Flux", "base_price": 4, "then": {"lever": "Blazing Flux"}}
    plan = evaluate_finishing_plan(engine, book, ring, target)
    assert plan["success_prob"] == 0.5
    assert plan["craft_material_ex"] == 2 + 0.5 * 4
    assert plan["expected_total_ex"] == 16
    text = synthesize_expected_item(ring, plan)
    assert (
        "Chaos Resistance" in text and "Fire Resistance" in text and "Cold Resistance" not in text
    )

    target["then"] = {"lever": "Crackling Flux"}
    either = evaluate_finishing_plan(engine, book, ring, target)
    assert either["success_prob"] == 1
    assert either["craft_material_ex"] == 7 and either["expected_total_ex"] == 11


@pytest.mark.parametrize("side", ["prefix", "suffix"])
def test_desecrated_counts_keep_desecration_and_budget_ranking(side):
    tid = f"pseudo.pseudo_number_of_desecrated_{side}_mods"
    link = build_trade_link(
        category="ring",
        stats=[f"{tid}:1"],
        desecrated=True,
        max_price="30ex",
        live=False,
    )
    query = link.trade2_query["query"]
    assert query["filters"]["misc_filters"]["filters"]["desecrated"] == {"option": "true"}
    assert any(f["id"] == tid for g in query["stats"] for f in g["filters"])
    assert query["stats"][0]["type"] == "weight"
    assert link.trade2_query["sort"] == {"statgroup.0": "desc"}


@pytest.mark.parametrize("rate", [80, 120])
def test_curated_affix_budget_uses_live_divine_rate_for_both_passes(offers, rate):
    trade, queries = offers
    trade._resolve_currency_rates.return_value = ({"exalted": 1, "divine": rate, "chaos": 2}, rate)
    execute_trade_link(
        category="ring", empty_prefix=True, min_price="1d", max_price="2d", curate=True
    )
    assert len(queries) == 2
    for body in queries:
        assert_anonymous(body)
        assert body["query"]["filters"]["trade_filters"]["filters"]["price"] == {
            "min": rate,
            "max": 2 * rate,
        }


def test_desecrated_target_cannot_be_satisfied_by_ordinary_resistance(engine):
    query = build_trade_link(category="ring", stats=["desecrated.stat_3372524247:30"], live=False)
    labels = {tid: text for _, tid, text in get_default_bundle().official_stats_flat}
    variants = list(_open_affix_queries(query.trade2_query, labels))
    # No desecrated Fire Resistance tier exists in the synced ring pool.
    assert not variants
    ring = item("Gold Ring", "+35% to Cold Resistance")
    target = {"label": "#% to Fire Resistance", "bounds": {"min": 30}}
    assert evaluate_finishing_plan(engine, BOOK, ring, target) is not None
    assert (
        evaluate_finishing_plan(engine, BOOK, ring, {**target, "target_domain": "desecrated"})
        is None
    )


def _compare_offers(trade, link, cap=50):
    return compare_unfinished_upgrades(
        trade,
        ("target", link.trade2_query),
        None,
        [],
        league="Standard",
        securable_only=True,
        max_price=cap,
        level=None,
        include_semi_finished=True,
    )


def _crossbow_comparison(offers, stat, mods, **bounds):
    trade, _ = offers
    fetch = trade.fetch

    def fetch_bow(ids, **kwargs):
        rows = fetch(ids, **kwargs)
        for row in rows:
            row["item"]["explicitMods"] = mods
        return rows

    trade.fetch = fetch_bow
    query = build_trade_link(
        category="crossbow", stats=[stat], max_price="50ex", live=False, **bounds
    )
    return _compare_offers(trade, query)


def test_desecrated_search_prices_only_desecrated_outcomes(offers):
    report = _crossbow_comparison(offers, "desecrated.stat_538981065", PREFIXES)
    (row,) = report["comparisons"]
    assert row["missing_stat_id"] == "desecrated.stat_538981065"
    assert row["options"] and all(
        opt["steps"][0]["domain"] == "desecrated" for opt in row["options"]
    )
    assert "{desecrated}Grenades" in row["expected_item_text"]


@pytest.mark.parametrize(
    "contributor", ["100% increased Physical Damage", "Adds 12 to 22 Physical Damage"]
)
def test_pdps_floor_protects_damage_prefix_from_every_replacement(offers, contributor):
    report = _crossbow_comparison(
        offers, "explicit.stat_3035140377:3", [contributor, "+20 to Dexterity"], min_pdps=95
    )
    (row,) = report["comparisons"]
    assert row["options"][0]["omens"] == [RIGHT]
    assert contributor in row["expected_item_text"]
    assert all(o["steps"][0]["remove_indices"] == [1] for o in row["options"])
    unomened = next(o for o in row["options"] if not o["omens"])
    assert unomened["success_prob"] == 0.5


def test_equipment_floor_blocks_attack_speed_suffix_and_allows_junk_prefix(offers):
    report = _crossbow_comparison(
        offers,
        "explicit.stat_3035140377:3",
        ["Adds 12 to 20 Fire Damage", "10% increased Attack Speed"],
        min_pdps=45,
    )
    (row,) = report["comparisons"]
    assert row["options"][0]["omens"] == [LEFT]
    assert "10% increased Attack Speed" in row["expected_item_text"]
    assert all(o["steps"][0]["remove_indices"] == [0] for o in row["options"])


@pytest.mark.parametrize("minimum", [None, 2])
def test_base_type_only_resolves_crossbow_before_choosing_target(offers, minimum):
    _, queries = offers
    data = poe2_trade_link(
        base_type="Siege Crossbow",
        include_semi_finished=True,
        max_price="50ex",
        stats=[f"explicit.stat_3035140377:{minimum}"] if minimum else None,
    )
    q = queries[0]["query"]
    assert q["filters"]["type_filters"]["filters"]["category"]["option"] == "weapon.crossbow"
    assert q["type"] == "Siege Crossbow"
    if minimum is None:
        assert data["craft_vs_buy"]["verdict"] is None
        assert all(not group["filters"] for group in q["stats"])
        return
    assert data["craft_vs_buy"]["verdict"] == "CRAFT"
    assert {"id": "explicit.stat_3035140377", "value": {"min": minimum}} in q["stats"][-1][
        "filters"
    ]


@pytest.mark.parametrize(
    "filters",
    [
        {"exclude_bases": ["Straw Sandals"]},
        {"exclude_mods": ["Cold Resistance"]},
        {"require_any_stat": ["Lightning Resistance"]},
        {"exclude_listing_ids": {"base"}},
    ],
)
def test_craft_verdict_skips_excluded_base_and_keeps_next_eligible_listing(offers, filters):
    trade, _ = offers
    search, fetch = trade.search, trade.fetch

    def search_pair(body, **kwargs):
        response = search(body, **kwargs)
        if response.result == ["base"]:
            response.result.append("other")
        return response

    def fetch_pair(ids, **kwargs):
        rows = fetch([lid for lid in ids if lid != "other"], **kwargs)
        if "other" in ids:
            rows.append(
                {
                    "id": "other",
                    "item": {
                        "baseType": "Drakeskin Boots",
                        "rarity": "Magic",
                        "ilvl": 82,
                        "explicitMods": [
                            "30% increased Movement Speed",
                            "+35% to Lightning Resistance",
                        ],
                    },
                    "listing": {
                        "price": {"amount": 8, "currency": "exalted"},
                        "fee": 100,
                        "account": {"name": "other", "online": {}},
                    },
                }
            )
        return rows

    trade.search, trade.fetch = search_pair, fetch_pair
    report = search_and_curate_picks(
        category="armour.boots",
        stats=["fire resistance:30"],
        max_price="50ex",
        trade2_client=trade,
        include_semi_finished=True,
        **filters,
    )
    assert report.craft_vs_buy.listing_id == "other"
    assert report.craft_vs_buy.expected_total_ex == 10


@pytest.mark.parametrize("omen,expected_cost", [(30, 52.5), (70, 67.5)])
def test_follow_up_compares_cost_of_repeating_both_steps(engine, omen, expected_cost):
    boots = item(
        "Drakeskin Boots", "30% increased Movement Speed", "+35% to Cold Resistance", rarity="Magic"
    )
    book = PriceBook.build({GREATER: 2, "Mystic Alloy": 5, LEFT: omen}, use_fallback_prices=False)
    plan = evaluate_finishing_plan(
        engine,
        book,
        boots,
        {
            "lever": GREATER,
            "bounds": {"min": 34},
            "base_price": 5,
            "then": {"lever": "Mystic Alloy", "removal_side": "prefix"},
        },
    )
    assert plan["steps"][1]["omens"] == ([LEFT] if omen == 30 else [])
    assert plan["success_prob"] == pytest.approx(0.4 if omen == 30 else 0.4 / 3)
    assert plan["expected_total_ex"] == pytest.approx(expected_cost)


def test_follow_up_prices_the_shared_base_once_across_flux_outcomes(engine):
    ring = item(
        "Gold Ring", "+30 to maximum Life", "+35% to Cold Resistance", "+42% to Fire Resistance"
    )
    book = PriceBook.build(
        {"Void Flux": 2, "Sovereign Alloy": 5, LEFT: 30}, use_fallback_prices=False
    )
    plan = evaluate_finishing_plan(
        engine,
        book,
        ring,
        {
            "base_price": 5,
            "lever": "Void Flux",
            "then": {"lever": "Sovereign Alloy", "removal_side": "prefix"},
        },
    )
    # Both sources can continue. Paying 30 for the omen costs 42 instead of 36.
    assert plan["steps"][1]["omens"] == []
    assert plan["success_prob"] == pytest.approx(1 / 3)
    assert plan["expected_total_ex"] == pytest.approx(36)


@pytest.mark.parametrize("keep_cold", [False, True])
def test_uniform_replacement_counts_all_eligible_removals_once_per_rule(engine, keep_cold):
    ring = item(
        "Gold Ring", "+30 to maximum Life", "+35% to Cold Resistance", "+42% to Fire Resistance"
    )
    plans, _ = finishing_options(
        engine,
        BOOK,
        ring,
        "",
        {},
        None,
        {"#% to Cold Resistance"} if keep_cold else set(),
        base_price=4,
        lever="Sovereign Alloy",
    )
    assert len(plans) == 3
    plain = next(p for p in plans if not p["omens"])
    right = next(p for p in plans if p["omens"] == [RIGHT])
    assert plain["success_prob"] == pytest.approx(2 / 3 if keep_cold else 1)
    assert plain["collateral_remove_probability"] == pytest.approx(1 / 3 if keep_cold else 0)
    assert right["success_prob"] == (0.5 if keep_cold else 1)
    assert right["collateral_remove_probability"] == (0.5 if keep_cold else 0)
    assert plain["expected_total_ex"] == pytest.approx(16.5 if keep_cold else 11)
    assert plans[0]["omens"] == ([LEFT] if keep_cold else [])
    if keep_cold:
        assert all("Cold Resistance" in synthesize_expected_item(ring, p) for p in plans)


@pytest.mark.parametrize(
    "lo,hi,allowed",
    [(33, None, {31, 32}), (32, 34, {31, 35}), (None, 34, {35}), (None, None, set())],
)
def test_excluded_rolls_are_removed_before_pricing_and_synthesis(offers, lo, hi, allowed):
    trade, queries = offers
    link = build_trade_link(
        category="boots",
        stats=["fire resistance:30"],
        exclude_stats=[("fire resistance", lo, hi)],
        max_price="50ex",
        live=False,
    )
    report = _compare_offers(trade, link, cap=None)
    assert all(any(g["type"] == "not" for g in q["query"]["stats"]) for q in queries)
    (base,) = report["comparisons"]
    if allowed:
        best = base["options"][0]
        assert best["success_prob"] == pytest.approx(len(allowed) / 5)
        assert base["expected_total_exalted"] == pytest.approx(6 * 5 / len(allowed))
        assert any(f"+{n}% to Fire Resistance" in base["expected_item_text"] for n in allowed)
    else:
        assert not base["options"] and base["expected_total_exalted"] is None
        assert "expected_item_text" not in base


def test_semi_finished_without_category_allows_optional_filters(offers):
    trade, queries = offers

    def search(body, **kwargs):
        queries.append(body)
        return TradeSearchResponse(id="none", trade_url="trade/none", total=0, result=[])

    trade.search = search
    result = execute_trade_link(include_semi_finished=True)
    assert result["craft_vs_buy"]["verdict"] is None
    assert "filters" not in queries[0]["query"]


def test_chain_fixed_value_obeys_bounds_and_exclusions(engine):
    bow = item("Siege Crossbow", *PREFIXES)
    label = "Attacks Chain an additional time"
    for bounds, excluded, valid in [
        ({}, [], True),
        ({"min": 1}, [], True),
        ({"min": 2}, [], False),
        ({"max": 0}, [], False),
        ({}, [{"min": 1}], False),
        ({}, [{"min": 2}], True),
    ]:
        plans, _ = finishing_options(engine, BOOK, bow, label, bounds, excluded_rolls=excluded)
        assert bool(plans) == valid


def test_existing_roll_must_meet_bounds_before_skipping_replacement(engine):
    label = "# to Level of all Attack Skills"
    lower = "+2 to Level of all Attack Skills"
    higher = "+3 to Level of all Attack Skills"
    bow = item("Siege Crossbow", *PREFIXES, lower)
    plans, _ = finishing_options(engine, BOOK, bow, label, {"min": 3})
    assert plans[0]["lever"] == BATTLE and plans[0]["omens"] == [RIGHT]
    text = synthesize_expected_item(bow, plans[0])
    assert higher in text and lower not in text
    assert finishing_options(engine, BOOK, bow, label, {"min": 2}) == (
        [],
        "Target family already present",
    )
    assert finishing_options(engine, BOOK, item("Siege Crossbow", higher), label, {"min": 3}) == (
        [],
        "Target family already present",
    )
    fractured = item("Siege Crossbow", *PREFIXES, fracturedMods=[lower])
    assert not finishing_options(engine, BOOK, fractured, label, {"min": 3})[0]


def test_finished_seller_filter_is_not_applied_to_anonymous_bases(offers):
    _, queries = offers
    result = execute_trade_link(
        category="boots",
        stats=["fire resistance:30"],
        max_price="50ex",
        weighted_stats={"fire resistance": 1},
        include_semi_finished=True,
        seller_account="example",
    )
    fallback = json.loads(parse_qs(urlparse(result["fallback_search_url"]).query)["q"][0])
    finished = [q for q in queries if "pseudo_number_of_" not in str(q["query"]["stats"])]
    assert finished and len(finished) < len(queries)
    for q in [*finished, fallback]:
        assert q["query"]["filters"]["trade_filters"]["filters"]["account"] == {"input": "example"}
    assert not result["top_picks"]
    assert result["craft_vs_buy"]["finished_floor_ex"] is None
    assert result["craft_vs_buy"]["listing_id"] == "base"


@pytest.mark.parametrize("minimum", [None, 1])
def test_crafted_item_requires_bounded_weight_only(offers, minimum):
    report = _crossbow_comparison(
        offers,
        "explicit.stat_3035140377:3",
        [*PREFIXES, "+20 to Dexterity"],
        weighted_stats={"life": 1},
        min_weight=minimum,
    )
    (row,) = report["comparisons"]
    assert bool(row["options"]) == (minimum is None)
    assert (report["craft_vs_buy"]["listing_id"] == "base") == (minimum is None)


def test_same_family_replacement_can_reach_a_higher_weight_bound(offers):
    skill = "explicit.stat_3035140377"
    report = _crossbow_comparison(
        offers,
        f"{skill}:2",
        [*PREFIXES, "+2 to Level of all Attack Skills"],
        weighted_stats={skill: 1},
        min_weight=3,
    )
    (row,) = report["comparisons"]
    assert "+3 to Level of all Attack Skills" in row["expected_item_text"]


def test_weight_bound_is_checked_after_each_possible_removal(offers):
    (row,) = _crossbow_comparison(
        offers,
        "explicit.stat_3035140377:3",
        ["100% increased Physical Damage", "+20 to Dexterity"],
        weighted_stats={"dexterity": 1},
        min_weight=20,
    )["comparisons"]
    assert row["options"][0]["omens"] == [LEFT]
    assert next(o for o in row["options"] if not o["omens"])["success_prob"] == 0.5
    assert all(o["steps"][0]["remove_indices"] == [0] for o in row["options"])


@pytest.mark.parametrize("required, selected", [("Dexterity", None), ("Physical Damage", "base")])
def test_battle_replacement_must_retain_required_stat_without_weights(offers, required, selected):
    trade, _ = offers
    result = search_and_curate_picks(
        category="weapon.crossbow",
        stats=["explicit.stat_3035140377:3"],
        min_dps=150,  # Protect the three prefixes so Battle must replace Dexterity.
        max_price="50ex",
        require_any_stat=[required],
        trade2_client=trade,
        include_semi_finished=True,
    )
    assert result.craft_vs_buy.listing_id == selected


@pytest.mark.parametrize(
    "excluded, minimum, probability",
    [
        ("Fire Resistance", None, None),
        ("Lightning Resistance", 68, 2 / 5),
        ("34% to Fire Resistance", 68, 1 / 5),
        ("33% to Fire Resistance", None, 4 / 5),
    ],
)
def test_essence_grant_must_pass_mod_filters_and_weight_bounds(
    offers, excluded, minimum, probability
):
    trade, _ = offers
    result = search_and_curate_picks(
        category="armour.boots",
        stats=["fire resistance:30"],
        weighted_stats={"fire resistance": 2} if minimum else None,
        min_weight=minimum,
        max_price="50ex",
        require_any_stat=["Cold Resistance"] if minimum else None,
        exclude_mods=[excluded],
        trade2_client=trade,
        include_semi_finished=True,
    )
    verdict = result.craft_vs_buy
    assert verdict.listing_id == ("base" if probability else None)
    assert verdict.success_prob == probability


@pytest.mark.parametrize("cap", [10, 12, None])
def test_budget_only_selects_affordable_crafts_and_keeps_comparison(offers, cap):
    trade, _ = offers
    link = build_trade_link(
        category="crossbow",
        stats=["explicit.stat_3035140377:3"],
        min_dps=150,
        max_price="10ex" if cap == 10 else "12ex",
        live=False,
    )
    report = _compare_offers(trade, link, cap)
    (row,) = report["comparisons"]
    assert row["expected_total_exalted"] == 12
    assert row["within_budget"] == (None if cap is None else cap >= 12)
    verdict = report["craft_vs_buy"]
    assert verdict["listing_id"] == (None if cap == 10 else "base")
    assert verdict["expected_total_ex"] == (None if cap == 10 else 12)


def test_hard_weight_range_counts_only_eligible_crafted_rolls(offers):
    trade, _ = offers
    link = build_trade_link(
        category="boots",
        stats=["fire resistance:30"],
        weighted_stats={"fire resistance": 2},
        min_weight=68,
        max_weight=70,
        max_price="50ex",
        live=False,
    )
    report = _compare_offers(trade, link)
    (row,) = report["comparisons"]
    assert row["options"][0]["success_prob"] == pytest.approx(2 / 5)
    assert row["expected_total_exalted"] == pytest.approx(15)
    assert "+34% to Fire Resistance" in row["expected_item_text"]


def test_finished_floor_uses_eligible_offers_before_seller_deduplication(offers, monkeypatch):
    trade, _ = offers
    monkeypatch.setattr(
        "poe2brain.trade.price_snapshot.resolve_crafting_prices", lambda league: ({GREATER: 31}, {})
    )
    search, fetch = trade.search, trade.fetch

    def search_offers(body, **kw):
        page = search(body, **kw)
        if page.result == ["finished"]:
            page.result.extend(["stronger", "excluded"])
        return page

    def fetch_offers(ids, **kw):
        rows = []
        for lid in ids:
            row = deepcopy(fetch(["base" if lid == "base" else "finished"], **kw)[0])
            row["id"] = lid
            if lid != "base":
                row["item"]["explicitMods"].append(
                    "+150 to maximum Life" if lid == "stronger" else "+30 to maximum Life"
                )
                row["listing"]["price"]["amount"] = {"finished": 30, "stronger": 40, "excluded": 2}[
                    lid
                ]
                if lid == "excluded":
                    row["item"]["explicitMods"].append("+20 to Dexterity")
            rows.append(row)
        return rows

    trade.search, trade.fetch = search_offers, fetch_offers
    result = search_and_curate_picks(
        category="armour.boots",
        stats=["fire resistance:30"],
        weighted_stats={"life": 1},
        max_price="50ex",
        exclude_mods=["Dexterity"],
        trade2_client=trade,
        include_semi_finished=True,
        dual_pass=False,
    )
    assert result.market_summary.eligible_count == 2
    assert [p.listing_id for p in result.top_picks] == ["stronger"]
    deal = result.craft_vs_buy
    assert deal.finished_floor_ex == 30 and deal.expected_total_ex == 35
    assert deal.savings_ex == -5 and deal.verdict == "BUY_FINISHED"


@pytest.mark.parametrize(
    "category,filters",
    [
        ("helmet", {"min_es": 180}),
        ("ring", {"weighted_stats": {"fire res": 1}, "min_weight": 12}),
        ("crossbow", {"min_dps": 200}),
        ("bow", {"min_dps": 200}),
    ],
)
def test_comparison_preserves_requested_goal(offers, category, filters):
    trade, queries = offers

    def search(body, **kwargs):
        queries.append(body)
        return TradeSearchResponse(id="empty", trade_url="trade/empty", total=0, result=[])

    trade.search = search
    requests = []
    for compare in (False, True):
        queries.clear()
        result = poe2_trade_link(
            category=category, curate=True, include_semi_finished=compare, **filters
        )
        requests.append(queries[0]["query"])
    assert requests[0]["stats"] == requests[1]["stats"]
    assert requests[0]["filters"].get("equipment_filters") == requests[1]["filters"].get(
        "equipment_filters"
    )
    assert result["craft_vs_buy"]["verdict"] is None


def test_generic_craft_slots_cover_multiple_pools_and_keep_exact_bases():
    for slot, expected in [
        ("Weapon 1", {"Wands", "Crossbows", "Bows"}),
        ("Weapon 2", {"Foci", "Quivers", "Shields_str"}),
        ("armour.shield", {"Shields_str", "Shields_str_int", "Shields_str_dex"}),
        ("Helmet", {"Helmets_str", "Helmets_int", "Helmets_dex"}),
    ]:
        result = poe2_craft_semi_plan(slot)
        assert result["base"] is None
        assert expected <= {row["base_group"] for row in result["recipes"]}
    exact = poe2_craft_semi_plan("Attuned Wand")
    assert exact["base"] == "Attuned Wand"
    assert {row["base_group"] for row in exact["recipes"]} == {"Wands"}


@pytest.mark.parametrize(
    "name,pool",
    [
        ("Crest Shield", "Shields_str_int"),
        ("Tower Shield", "Shields_str"),
        ("Targe", "Shields_str_dex"),
        ("Round Shield", "Shields_str_dex"),
        ("armour.towershield", "Shields_str"),
        ("armour.crestshield", "Shields_str_int"),
        ("armour.targe", "Shields_str_dex"),
        ("armour.roundshield", "Shields_str_dex"),
    ],
)
def test_shield_recipes_use_only_the_requested_class(name, pool):
    result = poe2_craft_semi_plan(name)
    assert {row["base_group"] for row in result["recipes"]} == {pool}
