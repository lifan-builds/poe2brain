# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Cross-consumer replays against bundled game data and synthetic PoB2 exports."""

import json
import xml.etree.ElementTree as ET
from dataclasses import replace
from unittest.mock import Mock

import pytest

from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.crafting.pool import ModPoolEngine
from poe2brain.filters.crafting_bases import crafting_groups
from poe2brain.filters.generator import FilterGenerator
from poe2brain.filters.grammar import get_filter_gamedata_index
from poe2brain.filters.live_pricing import tier_prices
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.semantics import game_semantics, natural_gem_level
from poe2brain.pob.audit_session import session_findings
from poe2brain.pob.profile import BuildSemanticProfile, combat_variants
from poe2brain.trade.arbitrage_orderbook import (
    ArbitrageOpportunity,
    QuoteStock,
    build_compounding_ladder,
)
from poe2brain.trade.economy_sources import (
    ReferenceRates,
    _candidate_alias_slugs,
    _LeagueSnapshot,
    market_prices,
)
from poe2brain.trade.finishing import _craft_recipe, evaluate_light_craft
from poe2brain.trade.trade2_client import Trade2Client, parse_fetch_item
from poe2brain.trade.value_picks import curate_value_picks

XML = """<PathOfBuilding2>
<Build level="90" targetVersion="0_1" className="Mercenary" mainSocketGroup="1"/>
<Tree activeSpec="2"><Spec nodes="18684"/>
<Spec treeVersion="1_0" classId="2" ascendClassId="0" nodes="2843,28492,38895"/></Tree>
<Skills activeSkillSet="2">
<SkillSet id="1"><Skill><Gem nameSpec="Spark" level="1" quality="0"/></Skill></SkillSet>
<SkillSet id="2">
<Skill enabled="true"><Gem nameSpec="Incendiary Shot" level="20" quality="0" enabled="true"/>
<Gem nameSpec="Ignite I" level="1" quality="0" enabled="true"/></Skill>
<Skill><Gem nameSpec="Alchemist's Boon" level="15" quality="0"/></Skill>
<Skill enabled="false"><Gem nameSpec="Spark" level="1" quality="0"/></Skill>
</SkillSet></Skills>
<Items activeItemSet="2">
<Item id="1">Rarity: UNIQUE
Belly of the Beast
Explorer Armour</Item>
<Item id="2">Rarity: UNIQUE
Constricting Command
Viper Cap</Item>
<Item id="3">Rarity: NORMAL
Ultimate Life Flask</Item>
<Item id="4">Rarity: NORMAL
Makeshift Crossbow</Item>
<Item id="5">Rarity: RARE
Unused
Gold Ring
Gain 15% of Damage as Extra Fire Damage</Item>
<ItemSet id="1"><Slot name="Ring 1" itemId="5"/></ItemSet>
<ItemSet id="2"><Slot name="Body Armour" itemId="1"/><Slot name="Helmet" itemId="2"/>
<Slot name="Weapon 1" itemId="4"/><Slot name="Flask 1" itemId="3" active="false"/></ItemSet>
</Items>
<Config activeConfigSet="2"><ConfigSet id="1"/><ConfigSet id="2">
<Input name="conditionSurrounded" boolean="false"/></ConfigSet></Config>
</PathOfBuilding2>"""


def listing(key, base, *mods, **extra):
    return {
        "id": key,
        "listing": {
            "price": {"amount": 5, "currency": "exalted"},
            "account": {"name": key},
            "fee": 10,
        },
        "item": {"baseType": base, "ilvl": 82, "explicitMods": list(mods), **extra},
    }


def test_all_base_rows_and_audited_pools():
    catalog = game_semantics()
    with GamedataDB(auto_sync=False) as db:
        assert len(catalog.bases) == db.query_one("SELECT count(*) FROM base_items")[0]
    assert all(b.family for b in catalog.bases.values())
    cannon = catalog.base("Trarthan Cannon")
    assert cannon.family == "crossbow.grenade_only"
    assert replace(cannon, name="Other").family == cannon.family
    assert replace(cannon, implicits=()).family == "crossbow.bolt"
    assert catalog.base("Siege Crossbow").family == "crossbow.bolt"
    assert {
        b.family for b in catalog.bases.values() if b.item_class == "Helmet" and b.defences
    } == {"armour", "evasion", "es", "armour_evasion", "armour_es", "evasion_es", "tri_defence"}
    for kind in ("Buckler", "Focus", "Quiver"):
        assert {b.family for b in catalog.bases.values() if b.item_class == kind} == {kind.lower()}
    groups = crafting_groups(get_filter_gamedata_index())
    assert tuple(groups) == catalog.crafting_groups
    assert (len(groups), sum(len(g.bases) for g in groups)) == (48, 258)


def test_gem_categories_curve_and_socket_effects():
    catalog = game_semantics()
    assert [natural_gem_level(req) for req in (1, 64, 66, 84, 90, 91, None)] == [
        1,
        15,
        16,
        19,
        20,
        None,
        None,
    ]
    assert catalog.gem("Spark").category == "Skill Gem"
    assert catalog.gem("Raging Spirits").category == "Spirit Gem"
    assert catalog.gem("Ignite I").category == "Support Gem"
    assert catalog.gem("Cast on Ignite").category == "Spirit Gem"
    assert catalog.gem("Pounce").category == "Skill Gem"
    with GamedataDB(auto_sync=False) as db:
        assert (
            len(catalog.augments)
            == db.query_one(
                "SELECT count(*) FROM augments WHERE is_live_poe2=1 AND name NOT LIKE '[DNT%'"
            )[0]
        )
    assert catalog.weapon_transforms["fire"][0] == "Passion of Aldur"
    for target, (_, effect) in catalog.weapon_transforms.items():
        assert effect.scope == "local"
        for source in effect.sources:
            assert (
                effect.transform(f"Adds 1 to 2 {source} Damage")
                == f"Adds 1 to 2 {target.title()} Damage"
            )
    effects = {e.slot: e for e in catalog.augments["Desert Rune"].effects if not e.bonded}
    assert effects["Martial Weapon"].values == (7, 11)
    assert effects["Wand or Staff"].kind == "extra_damage"
    assert effects["Armour"].scope == "global" and effects["Armour"].values == (14,)
    assert catalog.augments["Snake Idol"].effects


def test_profile_resolves_selected_sets_and_silent_conditions():
    profile, variants = combat_variants(XML)
    assert profile.weapon_mode == "bolts" and profile.damage_channels == ("fire", "physical")
    assert profile.dead_affix("Adds 5 to 12 Lightning Damage")
    assert profile.dead_affix("Gain 10% of Damage as Extra Cold Damage")
    assert not profile.dead_affix("+42% to Lightning Resistance")
    assert profile.physical_thorns and not profile.global_fire_sources
    assert profile.forbid_global_extra_fire
    assert profile.slot_defences == {"Helmet": "armour"} and profile.evasion_to_armour
    assert set(profile.flask_sources) == {
        "Crystal Elixir",
        "Alchemist's Boon",
        "Belly of the Beast",
    }
    assert profile.surrounded_sources == ("Constricting Command",)
    assert list(variants) == ["Surrounded OFF (>3m)", "Surrounded ON (<=3m)"]
    for nearby, xml in zip(("false", "true"), variants.values(), strict=True):
        root = ET.fromstring(xml)
        assert root.find("Items/ItemSet[@id='2']/Slot[@name='Flask 1']").get("active") == "true"
        assert root.find("Config/ConfigSet[@id='1']/Input") is None
        inputs = root.findall("Config/ConfigSet[@id='2']/Input")
        assert len(inputs) == 2
        assert {i.get("name"): i.get("boolean") for i in inputs} == {
            "conditionUsingLifeFlask": "true",
            "conditionSurrounded": nearby,
        }


def test_profile_reads_mods_and_supports_without_build_names():
    summary = {
        "items": [
            {
                "slot": "Ring 1",
                "activeModLines": [
                    "Adds 1 to 2 Physical Thorns damage",
                    "20% of Lightning Damage Converted to Fire Damage",
                    "Skills consuming Heat Gain 8% of Damage as Extra Fire Damage",
                ],
            }
        ],
        "tree": {"allocatedNodeIds": [3339]},
        "skills": {"socketGroups": [{"gems": [{"name": "Spark"}, {"name": "Fire Attunement"}]}]},
    }
    profile = session_findings(summary, level=90).profile
    assert profile.physical_thorns and not profile.global_fire_sources
    assert profile.damage_channels == ("fire", "lightning")
    assert len(profile.combat_states) == 2
    converted = XML.replace(
        "Makeshift Crossbow", "Makeshift Crossbow\n20% of Lightning Damage Converted to Fire Damage"
    )
    assert not BuildSemanticProfile.from_xml(converted).dead_affix("Adds 2 to 5 Lightning Damage")


def test_xml_and_profile_apply_identical_trade_constraints():
    local = "Gain 10% of Damage as Extra Fire Damage with this Weapon"
    rows = [
        listing("blocked", "Trarthan Cannon"),
        listing("local", "Makeshift Crossbow", local),
        listing("global", "Makeshift Crossbow", "Gain 10% of Damage as Extra Fire Damage"),
        listing("dead", "Makeshift Crossbow", "Adds 1 to 9 Lightning Damage"),
    ]
    for context in ({"build_profile": BuildSemanticProfile.from_xml(XML)}, {"build_xml": XML}):
        result = curate_value_picks(
            raw_entries=rows,
            category="weapon.crossbow",
            currency_rates={"divine": 200},
            pob_eval_fn=lambda _: {},
            **context,
        )
        assert [p.listing_id for p in result.top_picks] == ["local"]
        assert result.market_summary.verification_receipt["rejected_by_reason"] == {
            "grenade_only_base": 1,
            "off_element_damage": 1,
            "global_fire_gain": 1,
        }


def test_tolerant_helmet_precedes_iron_reflexes_and_gear_quality():
    result = curate_value_picks(
        raw_entries=[
            listing("ev", "Plumed Cap"),
            listing("low", "Imperial Greathelm"),
            listing(
                "good",
                "Imperial Greathelm",
                properties=[{"name": "Quality", "values": [["+20%", 1]]}],
            ),
        ],
        category="armour.helmet",
        build_profile=BuildSemanticProfile.from_xml(XML),
        min_quality=20,
        currency_rates={"divine": 200},
    )
    assert [p.listing_id for p in result.top_picks] == ["good"]
    assert result.market_summary.verification_receipt["rejected_by_reason"] == {
        "incompatible_defence_base": 1,
        "quality_bounds": 1,
    }
    result = curate_value_picks(
        raw_entries=[listing("ev", "Drakeskin Boots")],
        category="armour.boots",
        build_profile=BuildSemanticProfile.from_xml(XML),
        build_archetype={"defence": "Pure Armour"},
        currency_rates={"divine": 200},
    )
    assert result.top_picks


def test_trade_measures_two_states_with_separate_costs():
    service = Mock()

    def diff(command, params):
        assert command == "diff_items_batch"
        xml = ET.fromstring(service.load_build.call_args.args[0])
        surrounded = xml.find(".//Input[@name='conditionSurrounded']").get("boolean")
        return {
            "results": [
                {
                    "id": "ring",
                    "ok": True,
                    "top_off_cost_exalted": 2,
                    "pctChange": {"TotalEHP": 10 if surrounded == "true" else 4},
                }
            ]
        }

    service.bridge.call.side_effect = diff
    result = curate_value_picks(
        raw_entries=[listing("ring", "Gold Ring", "+70 to maximum Life")],
        category="accessory.ring",
        equip_slot="Ring 1",
        pob_objective="ehp",
        build_xml=XML,
        build_service=service,
        currency_rates={"divine": 200},
    )
    states = result.market_summary.verification_receipt["combat_evaluations"]
    assert states["Surrounded ON (<=3m)"]["ring"]["gain_pct"] == 10
    assert states["Surrounded OFF (>3m)"]["ring"]["gain_pct"] == 4
    assert result.top_picks[0].pob_gain_pct == 4
    assert result.top_picks[0].effective_total_cost_ex == 7
    assert service.delete_slot.call_count == 2


def test_native_combat_states(private_pob_service):
    _, variants = combat_variants(XML)
    for expected, xml in zip((False, True), variants.values(), strict=True):
        private_pob_service.load_build(xml, slot="main")
        summary = private_pob_service.inspect_build(slot="main")
        inputs = summary["config"]["input"]
        assert inputs["conditionUsingLifeFlask"]
        assert inputs.get("conditionSurrounded", False) is expected
        assert any(i["slot"] == "Flask 1" and i["active"] for i in summary["items"])


def test_spirit_completion_uses_its_own_quote(tmp_path):
    def gem(level):
        return listing(
            str(level),
            "Raging Spirits",
            frameType=4,
            sockets=[{}] * 5,
            corrupted=level == 21,
            properties=[
                {"name": "Level", "values": [[str(level), 0]]},
                {"name": "Quality", "values": [["20", 0]]},
            ],
        )

    snap = _LeagueSnapshot(1, ReferenceRates(divine_exalted=200, chaos_exalted=8), {}, {})
    with ModPoolEngine() as engine, Trade2Client(cache_dir=tmp_path) as client:
        receipt = evaluate_light_craft(
            engine,
            client,
            {"Vaal Orb": 2, "Uncut Skill Gem Lv20": 500, "Uncut Spirit Gem Lv20": 180},
            snap,
            league=DEFAULT_LEAGUE,
            kind="gem_vaal",
            base=gem(18),
            finished=[gem(21)],
        )
    assert receipt["uncut_20_ex"] == 180 and receipt["uncut"] == "Uncut Spirit Gem"


@pytest.mark.parametrize("level,legal", [(81, False), (82, True)])
def test_flux_uses_eligible_source_tier_and_synthesized_roll(level, legal):
    raw = listing(
        "ring",
        "Amethyst Ring",
        "+70 to maximum Life",
        "+41% to Cold Resistance",
        implicitMods=["+10% to Chaos Resistance"],
        ilvl=level,
    )["item"]
    with ModPoolEngine() as engine:
        result = _craft_recipe(engine, "void_flux", parse_fetch_item(raw), raw, {}, None)
        if legal:
            target = next(
                m
                for m in engine.get_mod_tiers("Rings", "normal")
                if m.mod_type == "ChaosResistance" and m.display_tier == 1
            )
            assert result["chaos_floor"] == 10 + int(target.stat_text.split("(")[1].split("-")[0])
        else:
            assert result["rejection"] == "flux_tier"


def test_prices_share_sanitization_renames_and_inflation_guard(tmp_path):
    payload = {
        "league": DEFAULT_LEAGUE,
        "entries": [
            {"name": "Crimson Copper", "category": "currency", "quote": {"exalted": 90}},
            {"name": "Orb of Alchemy", "category": "currency", "quote": {"exalted": 0.5}},
        ],
        "rates": {"divine_exalted": 200, "ninja_divine_exalted": 210},
        "crafting_prices_ex": {"Crimson Copper": 6, "Orb of Alchemy": 0.5},
    }
    path = tmp_path / "market.json"
    path.write_text(json.dumps(payload))
    raw, _ = FilterGenerator().market_slice("sc", use_live_economy=False, offline_snapshot=path)
    market = market_prices(raw)
    assert market.inflation_guard and market.currency["Sanguar Resin"] == 6
    assert "crimson-copper" in _candidate_alias_slugs("Sanguar Resin")
    tiers = tier_prices(get_filter_gamedata_index(), raw)
    assert tiers.inflation_guard and "Sanguar Resin" in tiers.currency["T2"]
    assert "Orb of Alchemy" in tiers.currency["T3"]


@pytest.mark.parametrize("reverse_id,cycles", [("a", 1), ("b", 2)])
def test_ladder_charges_reversed_pair_in_listing_units(reverse_id, cycles):
    opportunity = ArbitrageOpportunity(
        id="pair",
        title="Pair",
        mechanism="order_book_spread",
        input_cost_exalted=200,
        output_value_exalted=208,
        gross_profit_exalted=8,
        gross_profit_divine=0.04,
        roi_pct=4,
        units_traded_per_cycle=2,
        gold_per_cycle_est=1000,
        profit_ex_per_10k_gold=80,
        min_leg_volume_divine=50,
        quoted_stock={
            "divine/chaos": QuoteStock(available=52, units_per_cycle=26, listing_id="a"),
            "chaos/divine": QuoteStock(available=2, units_per_cycle=1, listing_id=reverse_id),
        },
    )
    ladder = build_compounding_ladder(
        [opportunity],
        starting_exalted=1_000,
        gold_budget=2_000_000,
        target_divine=100,
        divine_exalted=200,
        chaos_exalted=8,
    )
    assert sum(r.cycles_executed for r in ladder.rungs) == cycles


def test_cold_transform_keeps_native_trade_mods_and_prices_the_socket():
    result = curate_value_picks(
        raw_entries=[
            listing(
                "bow",
                "Makeshift Crossbow",
                "Adds 1 to 9 Lightning Damage",
                sockets=[{"type": "rune"}],
            )
        ],
        category="weapon.crossbow",
        currency_rates={"divine": 200},
        build_archetype={
            "damage_type": "cold",
            "cold_conversion": {"price_ex": 4, "socket_opportunity_cost_ex": 1},
        },
    )
    pick = result.top_picks[0]
    assert pick.socket_plan["socketable"] == "Breath of Aldur"
    assert pick.effective_total_cost_ex == 10
    assert "Adds 1 to 9 Cold Damage" in pick.pob_item_text
    assert "Lightning" in pick.mods[0]


def test_utility_selection_and_linked_support_restrictions():
    skills = [
        {"gems": [{"name": "Alchemist's Boon"}]},
        {"gems": [{"name": "Spark"}]},
        {"gems": [{"name": "Spear Throw"}, {"name": "Brutality I"}]},
    ]
    profile = BuildSemanticProfile.from_summary({"skills": {"socketGroups": skills}})
    assert profile.main_skills == ("Spark", "Spear Throw")
    assert profile.damage_channels == ("lightning", "physical")
    assert profile.dead_affix("Adds 5 to 10 Fire Damage")
    skills[-1]["gems"].pop()
    generic = BuildSemanticProfile.from_summary({"skills": {"socketGroups": skills}})
    assert not generic.dead_affix("Adds 5 to 10 Fire Damage")


def test_gear_can_make_an_off_element_roll_contribute_to_ignite():
    gear = (
        "Makeshift Crossbow\n"
        "Your Cold Damage also contributes to Flammability and Ignite magnitudes"
    )
    profile = BuildSemanticProfile.from_xml(XML.replace("Makeshift Crossbow", gear))
    assert not profile.dead_affix("Adds 1 to 2 Cold Damage")
    assert profile.dead_affix("Adds 2 to 3 Lightning Damage")
