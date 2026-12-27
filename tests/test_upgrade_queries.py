# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

from poe2brain.models.trade import TradeListing
from poe2brain.pob import BuildService, Pob2Bridge
from poe2brain.trade.trade2_client import Trade2Client, TradeSearchResponse
from poe2brain.trade.upgrade_queries import search_upgrade_listings, targeted_upgrade_queries


def test_spell_amulet_search_finds_a_high_roll_or_two_supporting_affixes(
    shared_pob_service: BuildService,
) -> None:
    shared_pob_service.create_character("Druid", "Oracle", level=87, slot="uq_caster")
    shared_pob_service.set_gem_links(
        ["Grim Pillars 19/20"], slot="uq_caster", include_in_full_dps=False
    )
    weights = shared_pob_service.compute_slot_trade_weights(
        "Amulet", build_slot="uq_caster", max_price_exalted=100
    )
    original = deepcopy(weights.trade2_weighted_filter)
    queries = dict(targeted_upgrade_queries(weights))
    spell_levels = "explicit.stat_124131830"
    spell_damage = "explicit.stat_2974417149"
    assert queries["high_impact_affix"]["query"]["stats"] == [
        {"type": "and", "filters": [{"id": spell_damage, "value": {"min": 40}}]}
    ]
    assert queries["paired_affixes"]["query"]["stats"] == [
        {
            "type": "and",
            "filters": [
                {"id": spell_damage, "value": {"min": 31}},
                {"id": spell_levels, "value": {"min": 2}},
            ],
        }
    ]
    for q in queries.values():
        assert q["query"]["filters"] == original["query"]["filters"]
        assert q["query"]["status"] == {"option": "securable"}
    queries["high_impact_affix"]["query"]["filters"].clear()
    assert queries["paired_affixes"]["query"]["filters"] == original["query"]["filters"]
    assert weights.trade2_weighted_filter == original


def test_projectile_spell_can_use_either_equivalent_skill_level_stat(
    shared_pob_service: BuildService,
) -> None:
    shared_pob_service.create_character("Sorceress", "Stormweaver", level=87, slot="uq_spark")
    shared_pob_service.set_gem_links(["Spark 20/20"], slot="uq_spark", include_in_full_dps=False)
    weights = shared_pob_service.compute_slot_trade_weights("Amulet", build_slot="uq_spark")
    # With 1.0.1's 14–48% spell damage roll, it wins the primary search.
    queries = dict(targeted_upgrade_queries(weights))
    assert queries["high_impact_affix"]["query"]["stats"] == [
        {"type": "and", "filters": [{"id": "explicit.stat_2974417149", "value": {"min": 40}}]}
    ]
    levels, damage = queries["paired_affixes"]["query"]["stats"]
    assert damage["filters"] == [{"id": "explicit.stat_2974417149", "value": {"min": 31}}]
    assert levels["type"] == "count" and levels["value"] == {"min": 1}
    assert {f["id"]: f["value"]["min"] for f in levels["filters"]} == {
        "explicit.stat_1202301673": 2,
        "explicit.stat_124131830": 2,
    }

    # With the damage affix already on the build, level rolls take priority.
    shared_pob_service.equip_item(
        "Rarity: RARE\nSpark Focus\nAttuned Wand\nImplicits: 0\n100% increased Spell Damage",
        target_slot="Weapon 1",
        slot="uq_spark",
    )
    weights = shared_pob_service.compute_slot_trade_weights("Amulet", build_slot="uq_spark")
    queries = dict(targeted_upgrade_queries(weights))
    for strategy, level in [("high_impact_affix", 3), ("paired_affixes", 2)]:
        group = queries[strategy]["query"]["stats"][0]
        assert group["type"] == "count" and group["value"] == {"min": 1}
        assert {f["id"]: f["value"]["min"] for f in group["filters"]} == {
            "explicit.stat_1202301673": level,
            "explicit.stat_124131830": level,
        }


def test_attack_and_defence_queries_use_the_selected_build_and_objective(
    shared_pob_service: BuildService,
) -> None:
    fixture = Path(__file__).parents[1] / "benchmarks" / "fixtures" / "amazon_ice_shot.xml"
    shared_pob_service.load_build(fixture, slot="uq_amazon")
    offence = shared_pob_service.compute_slot_trade_weights("Weapon 1", build_slot="uq_amazon")
    defence = shared_pob_service.compute_slot_trade_weights(
        "Body Armour", build_slot="uq_amazon", metric="TotalEHP"
    )
    for weights, expected in [(offence, "Accuracy Rating"), (defence, "Deflected Hits")]:
        named = {stat.stat_id: stat.stat_label for stat in weights.weights}
        groups = dict(targeted_upgrade_queries(weights))["high_impact_affix"]["query"]["stats"]
        assert expected in named[groups[0]["filters"][0]["id"]]


def test_physical_attack_weapon_searches_equipped_panel_dps_and_an_independent_affix_pair(
    shared_pob_service: BuildService,
) -> None:
    mace = "\n".join(
        [
            "Rarity: RARE",
            "Progression Mace",
            "Crown Mace",
            "Quality: 20",
            "Implicits: 0",
            "161% increased Physical Damage",
            "Adds 20 to 32 Physical Damage",
            "+3.27% to Critical Hit Chance",
            "25% increased Attack Speed",
        ]
    )
    shared_pob_service.create_character("Warrior", "Titan", level=87, slot="uq_titan")
    shared_pob_service.equip_item(mace, target_slot="Weapon 1", slot="uq_titan")
    shared_pob_service.set_gem_links(
        ["Earthshatter 19/20", "Pure Brutality 1/0", "Heft 1/0", "Heavy Swing 1/0"],
        slot="uq_titan",
        include_in_full_dps=False,
    )
    weights = shared_pob_service.compute_slot_trade_weights(
        "Weapon 1", build_slot="uq_titan", max_price_exalted=200
    )
    assert weights.equipped_physical_dps == 468.13
    queries = dict(targeted_upgrade_queries(weights))
    assert set(queries) == {"physical_dps", "paired_affixes"}
    panel = queries["physical_dps"]["query"]
    assert panel["filters"]["equipment_filters"]["filters"]["pdps"] == {"min": 468.1}
    assert panel["filters"]["type_filters"]["filters"]["category"] == {"option": "weapon.onemace"}
    assert panel["filters"]["trade_filters"]["filters"]["price"] == {"max": 200}
    assert not panel["stats"]
    assert queries["physical_dps"]["sort"] == {"pdps": "desc"}
    assert "equipment_filters" not in queries["paired_affixes"]["query"]["filters"]
    assert len(queries["paired_affixes"]["query"]["stats"][0]["filters"]) == 2
    equipment = {"pdps": {"min": 600, "max": 800}}
    weights.trade2_weighted_filter["query"]["filters"]["equipment_filters"] = {"filters": equipment}
    constrained = dict(targeted_upgrade_queries(weights))["physical_dps"]["query"]
    assert constrained["filters"]["equipment_filters"]["filters"] == equipment
    equipment["pdps"] = {"max": 300}
    assert "physical_dps" not in dict(targeted_upgrade_queries(weights))


def test_single_slot_ranks_targeted_listings_before_applying_return_limit(
    pob_daemon_socket: Path,
) -> None:
    trade = Mock(spec=Trade2Client)
    listings = {}
    for listing_id, seller, price, levels, cast in [
        ("broad", "same-seller", 2, 0, 5),
        ("level", "same-seller", 85, 3, 26),
        ("safer", "same-seller", 85, 3, 26),
        ("pair", "other-seller", 8, 2, 14),
    ]:
        mods = [f"{cast}% increased Cast Speed", "+15 to Spirit"]
        if levels:
            mods.append(f"+{levels} to Level of all Spell Skills")
        if listing_id == "safer":
            mods.append("+90 to maximum Life")
        listings[listing_id] = TradeListing(
            listing_id=listing_id,
            base_type="Gold Amulet",
            item_name=listing_id,
            price_amount=price,
            price_currency="exalted",
            price_exalted=price,
            fee=100,
            account_name=seller,
            pob_item_text="\n".join(
                ["Rarity: Rare", listing_id, "Gold Amulet", "Implicits: 0", *mods]
            ),
        )

    def search(payload, *, league, securable_only, sort):
        query = payload["query"]
        assert query["status"]["option"] == "securable" and securable_only
        filters = query["filters"]
        assert filters["req_filters"]["filters"]["lvl"] == {"max": 87}
        assert filters["trade_filters"]["filters"]["price"] == {"max": 100.0}
        assert len(query["stats"]) <= 3
        required = [f for group in query["stats"][1:] for f in group["filters"]]
        assert {f["value"]["min"] for f in required} == {5, 10}
        first = query["stats"][0]
        if first["type"] == "count":
            matches = ["broad"]
            assert sort == {"stat.explicit.stat_2974417149": "desc"}
        else:
            if first["filters"][0]["value"]["min"] == 40:
                assert sort == {"stat.explicit.stat_2974417149": "desc"}
                matches = ["level", "safer"]
            else:
                assert sort == {"stat.explicit.stat_2974417149": "desc"}
                matches = ["pair"]
        return TradeSearchResponse(
            id=matches[0],
            total=len(matches),
            result=matches,
            league=league,
            trade_url=f"trade/{matches[0]}",
        )

    trade.search.side_effect = search
    trade.fetch.side_effect = lambda ids, *, browser_url=None: [{"id": item} for item in ids]
    trade.parse_listings.side_effect = lambda rows, *, league: [listings[r["id"]] for r in rows]
    with BuildService(
        bridge=Pob2Bridge(socket_path=pob_daemon_socket), owns_bridge=True, trade_client=trade
    ) as svc:
        svc.create_character("Druid", "Oracle", level=87, slot="uq_caster_live")
        svc.set_gem_links(["Grim Pillars 19/20"], slot="uq_caster_live", include_in_full_dps=False)
        for by_value, expected, source in [(False, "safer", "level"), (True, "pair", "pair")]:
            report = svc.find_live_slot_upgrades(
                "Amulet",
                build_slot="uq_caster_live",
                max_price_exalted=100,
                min_spirit=10,
                stat_filters=["cast speed >= 5"],
                candidate_limit=1,
                sort_by_value=by_value,
                normalize_craft_topoff=False,
            )
            trade.fetch.assert_called_with(
                ["broad", "level", "safer", "pair"], browser_url="trade/broad"
            )
            assert [c.listing.listing_id for c in report.candidates] == [expected]
            assert report.candidates[0].trade_url == f"trade/{source}"
            assert report.trade_url == "trade/broad"
            assert report.best_under_cap_id == "safer"
            assert report.best_value_id == "pair"
            assert report.candidates[0].pareto_optimal
            assert report.candidates[0].best_value == by_value


def test_search_upgrade_listings_handles_single_per_page_with_both_price_ends() -> None:
    trade = Mock(spec=Trade2Client)
    trade.search.side_effect = [
        TradeSearchResponse(
            id="asc_q", total=10, result=["a1", "a2", "a3"], league="Standard", trade_url="u_asc"
        ),
        TradeSearchResponse(
            id="desc_q", total=10, result=["d1", "d2", "d3"], league="Standard", trade_url="u_desc"
        ),
    ]
    trade.fetch.return_value = [{"id": "a1"}, {"id": "d1"}]
    trade.parse_listings.return_value = []
    pages, url_by_id, _, fetched = search_upgrade_listings(
        trade,
        [("broad", {"query": {}, "sort": {"price": "asc"}})],
        league="Standard",
        securable_only=True,
        both_price_ends=True,
        fetch_limit=2,
    )
    assert len(pages) == 2 and fetched == 2
    assert url_by_id == {"a1": "u_asc", "d1": "u_desc"}


def test_sceptre_replacement_matches_actual_equip_with_a_focus(
    shared_pob_service: BuildService,
) -> None:
    slot = "uq_sceptre"
    current = (
        "Rarity: Rare\nStarter\nRattling Sceptre\nImplicits: 0\n+1 to Level of all Minion Skills"
    )
    focus = "Rarity: Rare\nWard\nTwig Focus\nImplicits: 0\n+50 to maximum Energy Shield"
    upgraded = (
        "Rarity: Rare\nUpgrade\nWrath Sceptre\nImplicits: 0\n+3 to Level of all Minion Skills"
    )
    shared_pob_service.create_character("Witch", "Infernalist", level=80, slot=slot)
    shared_pob_service.equip_item(current, target_slot="Weapon 1", slot=slot)
    shared_pob_service.equip_item(focus, target_slot="Weapon 2", slot=slot)
    before = shared_pob_service.set_gem_links(
        ["Skeletal Arsonist 15/0"], include_in_full_dps=False, slot=slot
    )
    diff = shared_pob_service.diff_item(upgraded, target_slot="Weapon 1", slot=slot)
    assert shared_pob_service.get_stats(slot) == before
    actual = shared_pob_service.equip_item(upgraded, target_slot="Weapon 1", slot=slot)
    assert before.effective_dps_source == actual.effective_dps_source == "minion"
    assert diff.full_dps_before == before.effective_dps < actual.effective_dps
    assert diff.full_dps_after == actual.effective_dps
    assert diff.total_ehp_after == actual.total_ehp == before.total_ehp


def test_equipped_slot_spirit_falls_back_to_raw_text_without_explain_calc() -> None:
    from poe2brain.pob.upgrades import _equipped_slot_spirit

    items = [
        {
            "slot": "Body Armour",
            "name": "Equipped Vest",
            "base": "Sleek Jacket",
            "raw": "Rarity: RARE\nEquipped Vest\nSleek Jacket\nImplicits: 0\n+45 to Spirit",
        }
    ]

    class _NoExplainService:
        pass

    class _FailingExplainService:
        def explain_calc(self, *_args: object, **_kwargs: object) -> object:
            raise RuntimeError("bridge unavailable")

    assert _equipped_slot_spirit(_NoExplainService(), "Body Armour", "main", items) == 45  # type: ignore[arg-type]
    assert _equipped_slot_spirit(_FailingExplainService(), "Body Armour", "main", items) == 45  # type: ignore[arg-type]


def test_pathfinder_bow_under_two_ex_samples_power_before_price(pob_daemon_socket):
    trade = Mock(spec=Trade2Client)
    orders = []

    def search(payload, *, league, securable_only, sort):
        orders.append(sort)
        filters = payload["query"]["filters"]
        assert filters["trade_filters"]["filters"]["price"]["max"] == 2
        assert filters["req_filters"]["filters"]["lvl"]["max"] == 53
        ids = ["cheap"] if sort != {"pdps": "desc"} else ["over", "peak"]
        return TradeSearchResponse(id="bows", result=ids, total=150, trade_url="trade/bows")

    trade.search.side_effect = search
    trade.fetch.side_effect = lambda ids, **kw: ids

    def listing(key):
        price = {"cheap": 0.1, "peak": 2, "over": 3}[key]
        roll = {"cheap": 10, "peak": 120, "over": 160}[key]
        return TradeListing(
            listing_id=key,
            base_type="Tribal Bow",
            price_amount=price,
            price_currency="exalted",
            price_exalted=price,
            fee=1,
            account_name=key,
            pob_item_text=(f"Rarity: Rare\n{key}\nTribal Bow\nImplicits: 0\n"
                           f"{roll}% increased Physical Damage"),
        )

    trade.parse_listings.side_effect = lambda ids, **kw: [listing(key) for key in ids]
    with BuildService(
        bridge=Pob2Bridge(socket_path=pob_daemon_socket), owns_bridge=True, trade_client=trade
    ) as svc:
        svc.create_character("Ranger", "Pathfinder", level=53, slot="uq_bow")
        svc.equip_item(
            "Rarity: NORMAL\nTribal Bow\nImplicits: 0", target_slot="Weapon 1", slot="uq_bow"
        )
        svc.set_gem_links(["Lightning Arrow 12"], slot="uq_bow", include_in_full_dps=False)

        def sample(sort):
            return svc.find_live_slot_upgrades(
                "Weapon 1",
                build_slot="uq_bow",
                max_price_exalted=2,
                normalize_craft_topoff=False,
                candidate_limit=1,
                sort=sort,
            )

        best = sample(None)
        assert orders[0] == {"pdps": "desc"} and {"price": "asc"} not in orders
        assert best.candidates[0].listing.listing_id == "peak"
        orders.clear()
        cheap = sample("price_asc")
        assert orders == [{"price": "asc"}]
        assert cheap.candidates[0].listing.listing_id == "cheap"
        assert (best.candidates[0].upgrade_diff.full_dps_delta >
                cheap.candidates[0].upgrade_diff.full_dps_delta)
