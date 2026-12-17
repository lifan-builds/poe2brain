# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Offline unit and regression tests for Automated Stat-per-Price Value Ranking & Top-K Picks."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, Mock
from urllib.parse import parse_qs, urlparse

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.config import GameRealm, set_game_realm
from poe2brain.mcp import common, core_tools, trade_tools
from poe2brain.mcp.common import get_mcp_server
from poe2brain.trade.trade2_client import Trade2Client, TradeSearchResponse
from poe2brain.trade.value_picks import (
    curate_shopping_list,
    curate_value_picks,
    search_and_curate_picks,
)


def _raw_listing(
    lid: str,
    *,
    price: float | None,
    currency: str = "exalted",
    seller: str | None = None,
    discriminator: str | None = None,
    fee: int | None = 150,
    whisper: str | None = "@seller hi",
    rarity: str = "Rare",
    name: str | None = "Storm Circle",
    base_type: str = "Sapphire Ring",
    explicit_mods: list[str] | None = None,
    implicit_mods: list[str] | None = None,
    fractured_mods: list[str] | None = None,
    desecrated_mods: list[str] | None = None,
    crafted_mods: list[str] | None = None,
    enchant_mods: list[str] | None = None,
    corrupted_mods: list[str] | None = None,
    rune_mods: list[str] | None = None,
    socketed_items: list[dict[str, Any]] | None = None,
    properties: list[dict[str, Any]] | None = None,
    sockets: list[dict[str, Any]] | None = None,
    extended: dict[str, Any] | None = None,
    corrupted: bool = False,
    ilvl: int = 82,
    req_level: int = 65,
) -> dict[str, Any]:
    acct_obj: dict[str, Any] = {"name": seller or f"seller_{lid}", "online": {}}
    if discriminator:
        acct_obj["discriminator"] = discriminator
    listing_block: dict[str, Any] = {
        "account": acct_obj,
    }
    if price is not None:
        listing_block["price"] = {"type": "~price", "amount": price, "currency": currency}
    if fee is not None:
        listing_block["fee"] = fee
    elif whisper is not None:
        listing_block["whisper"] = whisper

    item_block: dict[str, Any] = {
        "id": lid,
        "rarity": rarity,
        "baseType": base_type,
        "typeLine": base_type,
        "ilvl": ilvl,
        "identified": True,
        "corrupted": corrupted,
        "requirements": [{"name": "Level", "values": [[str(req_level), 0]]}],
        "explicitMods": list(explicit_mods or []),
    }
    if name is not None:
        item_block["name"] = name
    if implicit_mods:
        item_block["implicitMods"] = list(implicit_mods)
    if fractured_mods:
        item_block["fracturedMods"] = list(fractured_mods)
    if desecrated_mods:
        item_block["desecratedMods"] = list(desecrated_mods)
    if crafted_mods:
        item_block["craftedMods"] = list(crafted_mods)
    if enchant_mods:
        item_block["enchantMods"] = list(enchant_mods)
    if corrupted_mods:
        item_block["corruptedMods"] = list(corrupted_mods)
    if rune_mods:
        item_block["runeMods"] = list(rune_mods)
    if socketed_items:
        item_block["socketedItems"] = list(socketed_items)
    if properties:
        item_block["properties"] = list(properties)
    if sockets is not None:
        item_block["sockets"] = list(sockets)
    if extended is not None:
        item_block["extended"] = dict(extended)

    return {"id": lid, "item": item_block, "listing": listing_block}


def _mock_trade2_client(
    rows: list[dict[str, Any]],
    *,
    rates: dict[str, float] | None = None,
    divine_ex: float = 100.0,
) -> Trade2Client:
    resolved_rates = rates or {"exalted": 1.0, "divine": divine_ex, "chaos": 10.0}
    client = Trade2Client(http_client=Mock(), economy=Mock())
    client._resolve_currency_rates = Mock(return_value=(resolved_rates, divine_ex))
    by_id = {r["id"]: r for r in rows}
    client.search = Mock(
        side_effect=lambda body, **kw: TradeSearchResponse(
            id="q_mock",
            trade_url="https://www.pathofexile.com/trade2/search/poe2/Standard/q_mock",
            total=len(rows),
            result=[r["id"] for r in rows],
        )
    )
    client.fetch = Mock(side_effect=lambda ids, **kw: [by_id[i] for i in ids if i in by_id])
    return client


def test_unique_roll_range_value_ranking_belly_and_fireflower() -> None:
    """High-roll 15E unique beats low-roll 10E & overpriced 40E listings using SQLite ranges."""

    def belly(lid: str, price: float, ar_ev: int, life: int, **kw: Any) -> dict[str, Any]:
        return _raw_listing(
            lid,
            price=price,
            rarity="Unique",
            name="Belly of the Beast",
            base_type="Explorer Armour",
            explicit_mods=[
                f"{ar_ev}% increased Armour and Evasion",
                f"+{life} to maximum Life",
                "+145 to Stun Threshold",
                "Life Recovery from Flasks is instant",
                "29 to 39 Physical Thorns damage",
            ],
            **kw,
        )

    report = curate_value_picks(
        raw_entries=[
            belly("low_10e", 10.0, 103, 104),
            belly("budget_8e", 8.0, 134, 136),
            belly("sweet_15e", 15.0, 146, 148),
            belly("mid_30e", 30.0, 140, 142),
            belly("over_40e", 0.4, 149, 150, currency="divine"),
        ],
        currency_rates={"exalted": 1.0, "divine": 100.0},
        top_k=3,
        fallback_search_url="https://www.pathofexile.com/trade2/search/poe2/Standard/belly_all",
    )

    assert report.market_summary.scoring_basis == "unique_roll_range"
    assert len(report.top_picks) == 3
    lead = report.top_picks[0]
    assert lead.listing_id == "sweet_15e"
    assert lead.pick_role == "best_overall_value"
    assert lead.price_ex == 15.0
    assert lead.price_div == 0.15
    assert lead.roll_percentile > 80.0
    assert lead.discount_vs_median_pct is not None and lead.discount_vs_median_pct > 30.0
    assert "148 to maximum Life" in lead.why_best_value
    assert "below" in lead.why_best_value
    # No build XML passed -> PoB fields must remain explicit None (never 0.0)
    assert lead.pob_gain_pct is None
    assert lead.gain_per_ex is None

    roles = {p.listing_id: p.pick_role for p in report.top_picks}
    assert roles["budget_8e"] == "best_budget_pick"
    assert roles["over_40e"] == "highest_roll_for_price"
    assert "low_10e" not in roles

    # Verify Fireflower discrete +Fire Skills roll range dominates filler mana regen
    def fireflower(lid: str, price: float, spirit: int, skills: int, regen: int) -> dict[str, Any]:
        return _raw_listing(
            lid,
            price=price,
            rarity="Unique",
            name="Fireflower",
            base_type="Solar Amulet",
            implicit_mods=[f"+{spirit} to Spirit"],
            explicit_mods=[
                "13% increased Rarity of Items found",
                f"+{skills} to Level of all Fire Skills",
                f"{regen}% increased Mana Regeneration Rate",
                "Take 100 Fire Damage when you Ignite an Enemy",
            ],
        )

    ff_rep = curate_value_picks(
        raw_entries=[
            fireflower("plus1_10e", 10.0, 11, 1, 40),
            fireflower("plus4_18e", 18.0, 14, 4, 38),
            fireflower("plus4_65e", 65.0, 15, 4, 40),
        ],
        currency_rates={"exalted": 1.0, "divine": 100.0},
        top_k=2,
    )
    assert len(ff_rep.top_picks) == 2
    assert ff_rep.top_picks[0].listing_id == "plus4_18e"
    assert ff_rep.top_picks[0].roll_percentile > 80.0
    assert "+4 to Level of all Fire Skills" in ff_rep.top_picks[0].why_best_value


def test_unique_signed_and_inverted_reduced_rolls_ingenuity() -> None:
    """Verify signed/inverted `reduced` vs `increased` unique rolls score with true polarity."""

    def ingenuity(
        lid: str,
        price: float,
        charms: int,
        ring_l: int,
        ring_r: int,
        gained_line: str,
        used_line: str,
    ) -> dict[str, Any]:
        return _raw_listing(
            lid,
            price=price,
            rarity="Unique",
            name="Ingenuity",
            base_type="Utility Belt",
            implicit_mods=[f"Has {charms} Charm Slot", "20% of Flask Recovery applied Instantly"],
            explicit_mods=[
                gained_line,
                used_line,
                f"{ring_l}% increased bonuses gained from left Equipped Ring",
                f"{ring_r}% increased bonuses gained from right Equipped Ring",
            ],
        )

    rep = curate_value_picks(
        raw_entries=[
            ingenuity(
                "penalty_roll",
                20.0,
                1,
                21,
                21,
                "18% reduced Charm Charges gained",
                "9% increased Charm Charges used",
            ),
            ingenuity(
                "great_roll",
                25.0,
                3,
                29,
                30,
                "16% increased Charm Charges gained",
                "8% reduced Charm Charges used",
            ),
        ],
        currency_rates={"exalted": 1.0, "divine": 100.0},
    )
    assert rep.top_picks[0].listing_id == "great_roll"
    assert rep.top_picks[0].roll_percentile > 85.0
    assert rep.top_picks[1].roll_percentile < 35.0


def test_rare_and_jewel_weighted_stat_per_price_and_narrowed_buy_url() -> None:
    """Weighted stat-per-price ranking normalizes currencies, domains, and discount vs median."""
    rings = [
        _raw_listing(
            "trash_5e",
            price=5.0,
            explicit_mods=["+25 to maximum Life", "+12% to Fire Resistance"],
        ),
        _raw_listing(
            "value_12e",
            price=1.2,
            currency="chaos",  # 1.2 * 10 = 12 Ex
            seller="ExileTrader",
            implicit_mods=["+25% to Cold Resistance"],
            fractured_mods=["+88 to maximum Life"],
            explicit_mods=[
                "+38% to Fire Resistance",
                "+35% to Lightning Resistance",
                "+23% to Chaos Resistance",
            ],
        ),
        _raw_listing(
            "peer_28e",
            price=28.0,
            explicit_mods=[
                "+82 to maximum Life",
                "+35% to Fire Resistance",
                "+34% to Cold Resistance",
                "+20% to Chaos Resistance",
            ],
        ),
        _raw_listing(
            "peer_34e",
            price=34.0,
            explicit_mods=[
                "+85 to maximum Life",
                "+36% to Fire Resistance",
                "+35% to Lightning Resistance",
                "+22% to Chaos Resistance",
            ],
        ),
        _raw_listing(
            "overpriced_60e",
            price=0.6,
            currency="divine",  # 60 Ex
            explicit_mods=[
                "+95 to maximum Life",
                "+40% to Fire Resistance",
                "+38% to Cold Resistance",
                "+36% to Lightning Resistance",
                "+26% to Chaos Resistance",
            ],
        ),
    ]

    rep = curate_value_picks(
        raw_entries=rings,
        category="ring",
        stat_weights={"total life": 1.0, "total ele res": 1.5, "chaos res": 2.5},
        currency_rates={"exalted": 1.0, "chaos": 10.0, "divine": 100.0},
        top_k=3,
        fallback_search_url="https://www.pathofexile.com/trade2/search/poe2/Standard/rings_q",
    )

    assert rep.market_summary.scoring_basis == "explicit_weights"
    assert len(rep.top_picks) == 3
    winner = rep.top_picks[0]
    assert winner.listing_id == "value_12e"
    assert winner.price_ex == 12.0
    assert winner.price_div == 0.12
    # 88*1.0 + (25+38+35)*1.5 + 23*2.5 = 88 + 147 + 57.5 = 292.5
    assert winner.raw_weighted_sum == pytest.approx(292.5)
    assert winner.comparable_median_ex is not None and winner.comparable_median_ex >= 28.0
    assert winner.discount_vs_median_pct is not None and winner.discount_vs_median_pct >= 50.0

    # Narrowed buy_url must pinpoint seller account, exact chaos ask, baseType, and status
    parsed_q = json.loads(parse_qs(urlparse(winner.buy_url).query)["q"][0])
    q_body = parsed_q["query"]
    assert q_body["status"] == {"option": "securable"}
    assert q_body["type"] == "Sapphire Ring"
    tf = q_body["filters"]["trade_filters"]["filters"]
    assert tf["account"] == {"input": "ExileTrader"}
    assert tf["price"] == {"option": "chaos", "min": 1.2, "max": 1.2}

    # Jewel cohort / weighted ranking
    jewels = [
        _raw_listing(
            "jewel_2mod_8e",
            price=8.0,
            base_type="Sapphire",
            name="Mind Spark",
            explicit_mods=["10% increased Spell Damage", "6% increased Cast Speed"],
        ),
        _raw_listing(
            "jewel_4mod_14e",
            price=14.0,
            base_type="Sapphire",
            name="glyph Eye",
            explicit_mods=[
                "16% increased Spell Damage",
                "8% increased Cast Speed",
                "15% increased Critical Hit Chance for Spells",
                "18% increased Critical Damage Bonus",
            ],
        ),
        _raw_listing(
            "jewel_4mod_55e",
            price=55.0,
            base_type="Sapphire",
            name="Star Core",
            explicit_mods=[
                "16% increased Spell Damage",
                "9% increased Cast Speed",
                "15% increased Critical Hit Chance for Spells",
                "19% increased Critical Damage Bonus",
            ],
        ),
    ]
    j_rep = curate_value_picks(
        raw_entries=jewels,
        category="jewel",
        currency_rates={"exalted": 1.0, "divine": 100.0},
        top_k=2,
    )
    assert j_rep.top_picks[0].listing_id == "jewel_4mod_14e"
    assert len(j_rep.top_picks) == 2


def test_weapon_and_skill_gem_general_item_classes() -> None:
    """Verify general data-driven curation across attack weapons and skill gems."""
    bows = [
        _raw_listing(
            "bow_weak_10e",
            price=10.0,
            base_type="Gemini Bow",
            extended={"pdps": 280.0, "dps": 280.0},
            explicit_mods=["85% increased Physical Damage"],
        ),
        _raw_listing(
            "bow_sweet_18e",
            price=18.0,
            base_type="Gemini Bow",
            extended={"pdps": 525.0, "dps": 540.0},
            sockets=[{"group": 0, "type": "rune"}, {"group": 0, "type": "rune"}],
            properties=[{"name": "Quality", "values": [["+20%", 1]]}],
            explicit_mods=[
                "168% increased Physical Damage",
                "+2 to Level of all Projectile Skills",
                "16% increased Attack Speed",
            ],
        ),
        _raw_listing(
            "bow_over_80e",
            price=80.0,
            base_type="Gemini Bow",
            extended={"pdps": 540.0, "dps": 555.0},
            explicit_mods=[
                "174% increased Physical Damage",
                "+2 to Level of all Projectile Skills",
                "17% increased Attack Speed",
            ],
        ),
    ]
    b_rep = curate_value_picks(
        raw_entries=bows,
        category="weapon.bow",
        currency_rates={"exalted": 1.0, "divine": 100.0},
        top_k=2,
    )
    assert b_rep.top_picks[0].listing_id == "bow_sweet_18e"
    assert b_rep.top_picks[0].rune_sockets == 2
    assert b_rep.top_picks[0].quality == 20

    # Skill gems: Lv20 20%Q 5-socket gem at 20E beats Lv18 0%Q 2S at 8E and 70E twin
    def spark_gem(
        lid: str, price: float, lvl: int, qual: int, socks: int, *, corrupted: bool = False
    ) -> dict[str, Any]:
        props: list[dict[str, Any]] = [
            {"name": "Skill Gem", "values": []},
            {"name": "Level", "values": [[str(lvl), 0]]},
        ]
        if qual > 0:
            props.append({"name": "Quality", "values": [[f"+{qual}%", 1]]})
        return _raw_listing(
            lid,
            price=price,
            rarity="Gem",
            name=None,
            base_type="Spark",
            properties=props,
            sockets=[{"group": 0} for _ in range(socks)],
            corrupted=corrupted,
        )

    g_rep = curate_value_picks(
        raw_entries=[
            spark_gem("gem_18_2s_8e", 8.0, 18, 0, 2),
            spark_gem("gem_20_5s_20e", 20.0, 20, 20, 5),
            spark_gem("gem_20_5s_65e", 65.0, 20, 20, 5),
        ],
        category="gem.activegem",
        currency_rates={"exalted": 1.0, "divine": 100.0},
        top_k=2,
    )
    lead_gem = g_rep.top_picks[0]
    assert lead_gem.listing_id == "gem_20_5s_20e"
    assert lead_gem.gem_level == 20
    assert lead_gem.gem_sockets == 5
    assert lead_gem.quality == 20
    gem_q = json.loads(parse_qs(urlparse(lead_gem.buy_url).query)["q"][0])["query"]
    assert gem_q["filters"]["misc_filters"]["filters"]["gem_level"] == {"min": 20}
    assert gem_q["filters"]["misc_filters"]["filters"]["gem_sockets"] == {"min": 5}


def test_pob2_delta_per_ex_integration_and_brick_demotion() -> None:
    """PoB2 evaluation populates pob_gain_pct & gain_per_ex and demotes resist/Spirit bricks."""
    wands = [
        _raw_listing(
            "small_gain_5e",
            price=5.0,
            base_type="Attuned Wand",
            explicit_mods=["45% increased Spell Damage"],
        ),
        _raw_listing(
            "sweet_dps_12e",
            price=12.0,
            base_type="Attuned Wand",
            explicit_mods=[
                "95% increased Spell Damage",
                "+4 to Level of all Lightning Spell Skills",
                "22% increased Cast Speed",
            ],
        ),
        _raw_listing(
            "brick_glass_10e",
            price=10.0,
            base_type="Attuned Wand",
            explicit_mods=[
                "120% increased Spell Damage",
                "+5 to Level of all Lightning Spell Skills",
            ],
        ),
        _raw_listing(
            "whale_dps_50e",
            price=50.0,
            base_type="Attuned Wand",
            explicit_mods=[
                "102% increased Spell Damage",
                "+4 to Level of all Lightning Spell Skills",
                "26% increased Cast Speed",
            ],
        ),
    ]

    mock_pob_results = {
        "small_gain_5e": {
            "id": "small_gain_5e",
            "ok": True,
            "pctChange": {"EffectiveDPS": 2.4, "TotalEHP": 0.0},
            "delta": {"EffectiveDPS": 2400.0, "TotalEHP": 0.0},
            "warnings": [],
        },
        "sweet_dps_12e": {
            "id": "sweet_dps_12e",
            "ok": True,
            "pctChange": {"EffectiveDPS": 14.4, "TotalEHP": 2.0},
            "delta": {"EffectiveDPS": 14400.0, "TotalEHP": 800.0},
            "warnings": [],
        },
        "brick_glass_10e": {
            "id": "brick_glass_10e",
            "ok": True,
            "pctChange": {"EffectiveDPS": 22.0, "TotalEHP": -18.0},
            "delta": {"EffectiveDPS": 22000.0, "TotalEHP": -7200.0},
            "before": {"FireResist": 75.0},
            "after": {"FireResist": 58.0},
            "warnings": ["Insufficient Spirit (-25)"],
        },
        "whale_dps_50e": {
            "id": "whale_dps_50e",
            "ok": True,
            "pctChange": {"EffectiveDPS": 15.2, "TotalEHP": 2.5},
            "delta": {"EffectiveDPS": 15200.0, "TotalEHP": 1000.0},
            "warnings": [],
        },
    }

    rep = curate_value_picks(
        raw_entries=wands,
        slot="Weapon 1",
        equip_slot="Weapon 1",
        currency_rates={"exalted": 1.0, "divine": 100.0},
        pob_eval_fn=lambda _items: mock_pob_results,
        top_k=3,
    )

    assert "pob2" in rep.market_summary.scoring_basis
    picks_by_id = [p.listing_id for p in rep.top_picks]
    assert picks_by_id[0] == "sweet_dps_12e"
    assert "brick_glass_10e" not in picks_by_id

    best = rep.top_picks[0]
    assert best.pob_gain_pct == pytest.approx(14.4)
    assert best.pob_delta == pytest.approx(14400.0)
    assert best.ehp_gain_pct == pytest.approx(2.0)
    assert best.gain_per_ex == pytest.approx(1.2)
    assert "PoB2 +14.4%" in best.why_best_value


def test_pob2_real_build_xml_evaluation(shared_pob_service: Any) -> None:
    """End-to-end PoB2 `build_xml` evaluation computes real EffectiveDPS gain_per_ex."""
    shared_pob_service.create_character("Sorceress", "Stormweaver", level=80, slot="vp_xml")
    shared_pob_service.set_gem_links(["Spark 20/20"], set_main=True, slot="vp_xml")
    build_xml = shared_pob_service.export_build(slot="vp_xml", fmt="xml")

    rings = [
        _raw_listing(
            "weak_ring_8e",
            price=8.0,
            base_type="Sapphire Ring",
            explicit_mods=["12% increased Lightning Damage"],
        ),
        _raw_listing(
            "sweet_ring_12e",
            price=12.0,
            base_type="Sapphire Ring",
            explicit_mods=["72% increased Lightning Damage", "16% increased Cast Speed"],
        ),
        _raw_listing(
            "overpriced_ring_60e",
            price=60.0,
            base_type="Sapphire Ring",
            explicit_mods=["75% increased Lightning Damage", "17% increased Cast Speed"],
        ),
    ]

    before = shared_pob_service.list_slots()
    assert before["activeSlot"] == "vp_xml"
    rep = curate_value_picks(
        raw_entries=rings,
        slot="Ring 1",
        equip_slot="Ring 1",
        build_xml=build_xml,
        build_service=shared_pob_service,
        currency_rates={"exalted": 1.0, "divine": 100.0},
        top_k=2,
    )
    assert shared_pob_service.list_slots()["activeSlot"] == before["activeSlot"]
    assert len(rep.top_picks) == 2
    assert rep.top_picks[0].listing_id == "sweet_ring_12e"
    assert rep.top_picks[0].pob_gain_pct is not None and rep.top_picks[0].pob_gain_pct > 0.0
    assert rep.top_picks[0].gain_per_ex is not None and rep.top_picks[0].gain_per_ex > 0.0


def test_seller_dedup_top_k_cap_non_securable_filter_and_shopping_list() -> None:
    """20+ raw rows collapse to default top_k=3 distinct sellers, filtering whisper/unpriced."""
    batch: list[dict[str, Any]] = [
        # Unpriced & zero-priced junk
        _raw_listing("unpriced_1", price=None, explicit_mods=["+90 to maximum Life"]),
        _raw_listing("zero_price", price=0.0, explicit_mods=["+90 to maximum Life"]),
        # Non-securable whisper lowballs
        _raw_listing(
            "whisper_fixer_1",
            price=1.0,
            fee=None,
            explicit_mods=["+99 to maximum Life", "+40% to Fire Resistance"],
        ),
        _raw_listing(
            "whisper_fixer_2",
            price=2.0,
            fee=None,
            explicit_mods=["+98 to maximum Life", "+40% to Cold Resistance"],
        ),
    ]
    # Same-seller stash wall (5 listings from "WallSeller")
    for idx in range(5):
        batch.append(
            _raw_listing(
                f"wall_{idx}",
                price=12.0 + idx,
                seller="WallSeller",
                explicit_mods=["+88 to maximum Life", "+35% to Fire Resistance"],
            )
        )
    # Dominated identical twin from a different account at a higher ask
    batch.append(
        _raw_listing(
            "dominated_twin",
            price=19.0,
            seller="TwinCopycat",
            explicit_mods=["+88 to maximum Life", "+35% to Fire Resistance"],
        )
    )
    # 12 diverse legitimate sellers
    for idx in range(12):
        batch.append(
            _raw_listing(
                f"legit_{idx}",
                price=10.0 + idx * 3.0,
                seller=f"LegitSeller_{idx}",
                explicit_mods=[
                    f"+{65 + idx * 2} to maximum Life",
                    f"+{25 + idx}% to Cold Resistance",
                ],
            )
        )

    rep = curate_value_picks(
        raw_entries=batch,
        category="ring",
        stat_weights={"life": 1.0, "total res": 1.5},
        currency_rates={"exalted": 1.0, "divine": 100.0},
    )
    # Default top_k == 3
    assert rep.top_k == 3
    assert len(rep.top_picks) == 3
    sellers = [p.account_name for p in rep.top_picks]
    assert len(set(sellers)) == 3
    assert rep.market_summary.fetched_count == len(batch)
    assert rep.market_summary.skipped_unpriced_or_ineligible == 2
    assert rep.market_summary.skipped_non_securable == 2
    assert rep.market_summary.skipped_duplicate_seller_or_twin >= 5
    assert any("WallSeller" in w for w in rep.market_summary.fixer_warnings)

    # Multi-slot shopping list curation (including dual-ring lead listing deduplication)
    shared_ring_pool = [
        _raw_listing(
            "ring_alpha",
            price=10.0,
            seller="SellerA",
            explicit_mods=["+85 to maximum Life", "+40% to Fire Resistance"],
        ),
        _raw_listing(
            "ring_beta",
            price=12.0,
            seller="SellerB",
            explicit_mods=["+82 to maximum Life", "+38% to Cold Resistance"],
        ),
        _raw_listing(
            "ring_gamma",
            price=25.0,
            seller="SellerC",
            explicit_mods=["+88 to maximum Life", "+41% to Lightning Resistance"],
        ),
    ]
    chest_pool = [
        _raw_listing(
            "belly_sweet",
            price=15.0,
            rarity="Unique",
            name="Belly of the Beast",
            base_type="Explorer Armour",
            explicit_mods=[
                "147% increased Armour and Evasion",
                "+146 to maximum Life",
                "+115 to Stun Threshold",
                "Life Recovery from Flasks is instant",
                "26 to 36 Physical Thorns damage",
            ],
        ),
        _raw_listing(
            "belly_low",
            price=11.0,
            rarity="Unique",
            name="Belly of the Beast",
            base_type="Explorer Armour",
            explicit_mods=[
                "105% increased Armour and Evasion",
                "+104 to maximum Life",
                "+110 to Stun Threshold",
                "Life Recovery from Flasks is instant",
                "26 to 36 Physical Thorns damage",
            ],
        ),
    ]

    shop = curate_shopping_list(
        [
            {
                "slot": "Body Armour",
                "unique_name": "Belly of the Beast",
                "max_price": "50ex",
                "raw_entries": chest_pool,
            },
            {
                "slot": "Ring 1",
                "category": "ring",
                "weighted_stats": {"life": 1.0, "total res": 1.5},
                "raw_entries": shared_ring_pool,
            },
            {
                "slot": "Ring 2",
                "category": "ring",
                "weighted_stats": {"life": 1.0, "total res": 1.5},
                "raw_entries": shared_ring_pool,
            },
        ],
        top_k=2,
        currency_rates={"exalted": 1.0, "divine": 100.0},
    )
    assert shop.total_slots == 3
    assert shop.top_k_per_slot == 2
    assert all(1 <= len(s.top_picks) <= 2 for s in shop.slots)
    # Ring 1 and Ring 2 must not claim the exact same #1 listing_id
    r1_lead = shop.slots[1].top_picks[0].listing_id
    r2_lead = shop.slots[2].top_picks[0].listing_id
    assert r1_lead != r2_lead
    assert shop.estimated_best_bundle_ex == pytest.approx(
        sum(s.top_picks[0].price_ex for s in shop.slots)
    )
    assert shop.estimated_best_bundle_div == pytest.approx(
        (shop.estimated_best_bundle_ex or 0.0) / 100.0
    )


def test_cli_and_mcp_curated_picks_contracts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify CLI `poe2 trade picks`, `--curate`, and MCP `poe2_trade_link` / upgrades."""
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    set_game_realm(GameRealm.INTERNATIONAL)

    rows = [
        _raw_listing(
            "ff_low",
            price=10.0,
            rarity="Unique",
            name="Fireflower",
            base_type="Solar Amulet",
            implicit_mods=["+10 to Spirit"],
            explicit_mods=[
                "10% increased Rarity of Items found",
                "+1 to Level of all Fire Skills",
                "31% increased Mana Regeneration Rate",
                "Take 100 Fire Damage when you Ignite an Enemy",
            ],
        ),
        _raw_listing(
            "ff_best",
            price=16.0,
            rarity="Unique",
            name="Fireflower",
            base_type="Solar Amulet",
            implicit_mods=["+14 to Spirit"],
            explicit_mods=[
                "14% increased Rarity of Items found",
                "+4 to Level of all Fire Skills",
                "38% increased Mana Regeneration Rate",
                "Take 100 Fire Damage when you Ignite an Enemy",
            ],
        ),
        _raw_listing(
            "ff_over",
            price=60.0,
            rarity="Unique",
            name="Fireflower",
            base_type="Solar Amulet",
            implicit_mods=["+15 to Spirit"],
            explicit_mods=[
                "15% increased Rarity of Items found",
                "+4 to Level of all Fire Skills",
                "40% increased Mana Regeneration Rate",
                "Take 100 Fire Damage when you Ignite an Enemy",
            ],
        ),
    ]
    client = _mock_trade2_client(rows)
    monkeypatch.setattr(common, "get_trade2_client", lambda: client)

    # 1. Direct search_and_curate_picks
    direct = search_and_curate_picks(
        unique_name="Fireflower",
        max_price="70ex",
        top_k=2,
        trade2_client=client,
    )
    assert [p.listing_id for p in direct.top_picks] == ["ff_best", "ff_over"]
    assert direct.fallback_search_url

    # 2. CLI `poe2 trade picks --unique Fireflower --top-k 2 --json` & human rendering
    runner = CliRunner()
    cli_json = runner.invoke(
        app,
        [
            "trade",
            "picks",
            "--unique",
            "Fireflower",
            "--max-price",
            "70ex",
            "--top-k",
            "2",
            "--json",
        ],
    )
    assert cli_json.exit_code == 0, cli_json.output
    payload = json.loads(cli_json.stdout)
    assert len(payload["top_picks"]) == 2
    assert payload["top_picks"][0]["listing_id"] == "ff_best"
    assert "sample_listings" not in payload

    cli_human = runner.invoke(
        app, ["trade", "picks", "--unique", "Fireflower", "--max-price", "70ex", "--top-k", "2"]
    )
    assert cli_human.exit_code == 0, cli_human.output
    assert "Curated Buy Picks" in cli_human.stdout
    assert "Seller Search (Buy):" in cli_human.stdout

    # 3. CLI `poe2 trade picks --shopping-list`
    shop_file = tmp_path / "shopping.json"
    shop_file.write_text(
        json.dumps(
            [
                {"slot": "Amulet", "unique_name": "Fireflower", "max_price": "70ex"},
                {"slot": "Backup Amulet", "unique_name": "Fireflower", "max_price": "70ex"},
            ]
        ),
        encoding="utf-8",
    )
    cli_shop = runner.invoke(
        app, ["trade", "picks", "--shopping-list", str(shop_file), "--top-k", "2", "--json"]
    )
    assert cli_shop.exit_code == 0, cli_shop.output
    shop_data = json.loads(cli_shop.stdout)
    assert shop_data["total_slots"] == 2
    assert (
        shop_data["slots"][0]["top_picks"][0]["listing_id"]
        != shop_data["slots"][1]["top_picks"][0]["listing_id"]
    )

    # 4. CLI `poe2 trade search --curate`
    cli_search = runner.invoke(
        app,
        ["trade", "search", "--unique", "Fireflower", "--curate", "--top-k", "2", "--json"],
    )
    assert cli_search.exit_code == 0, cli_search.output
    assert json.loads(cli_search.stdout)["top_picks"][0]["listing_id"] == "ff_best"

    # 5. MCP `poe2_trade_link(curate=True)` & `poe2_find_upgrades(no_pob=True, curate=True)`
    mcp_res = core_tools.poe2_trade_link(unique_name="Fireflower", curate=True, top_k=2)
    assert len(mcp_res["top_picks"]) == 2
    assert mcp_res["top_picks"][0]["listing_id"] == "ff_best"
    assert mcp_res["fallback_search_url"]

    from poe2brain.trade.advisor import TradeAdvisor

    rare_amulet_client = _mock_trade2_client(
        [
            _raw_listing(
                "am_low",
                price=8.0,
                base_type="Solar Amulet",
                explicit_mods=["+40 to maximum Life", "+15% to Fire Resistance"],
            ),
            _raw_listing(
                "am_sweet",
                price=14.0,
                base_type="Solar Amulet",
                explicit_mods=[
                    "+92 to maximum Life",
                    "+38% to Fire Resistance",
                    "+36% to Cold Resistance",
                ],
            ),
            _raw_listing(
                "am_over",
                price=55.0,
                base_type="Solar Amulet",
                explicit_mods=[
                    "+95 to maximum Life",
                    "+39% to Fire Resistance",
                    "+37% to Cold Resistance",
                ],
            ),
        ]
    )
    monkeypatch.setattr(
        common, "get_trade_advisor", lambda: TradeAdvisor(trade2=rare_amulet_client)
    )
    upg_res = trade_tools.poe2_find_upgrades(
        equip_slot="Amulet", max_exalted=70.0, no_pob=True, curate=True, top_k=2
    )
    assert len(upg_res["top_picks"]) == 2
    assert upg_res["top_picks"][0]["listing_id"] == "am_sweet"
    assert upg_res["market_summary"]["eligible_count"] == 3

    # 6. FastMCP schema inspection across `core` and `full` profiles
    async def _inspect_schemas() -> None:
        core_tools = {t.name: t for t in await get_mcp_server("core").list_tools()}
        full_tools = {t.name: t for t in await get_mcp_server("full").list_tools()}
        for tmap in (core_tools, full_tools):
            tl = tmap["poe2_trade_link"]
            props = tl.inputSchema["properties"]
            assert {"curate", "top_k", "shopping_list"} <= props.keys()
            assert "Top-K" in (tl.description or "")
        fu = full_tools["poe2_find_upgrades"]
        assert {"curate", "top_k"} <= fu.inputSchema["properties"].keys()
        assert "Top-K" in (fu.description or "")

    asyncio.run(_inspect_schemas())


def test_exact_one_item_account_pinned_buy_url_and_seller_discriminator() -> None:
    """Curated picks emit an account-pinned seller-search buy_url, seller_account, and item_name."""
    belly_row = _raw_listing(
        "fire_ice_belly",
        price=3.0,
        currency="chaos",
        seller="Fire_ice38",
        discriminator="0153",
        rarity="Unique",
        name="Belly of the Beast",
        base_type="Explorer Armour",
        ilvl=78,
        sockets=[{"group": 0, "type": "rune"}, {"group": 0, "type": "rune"}],
        rune_mods=["+111 to maximum Life"],
        explicit_mods=[
            "140% increased Armour and Evasion",
            "+106 to Stun Threshold",
            "Life Recovery from Flasks is instant",
            "28 to 38 Physical Thorns damage",
        ],
    )
    rare_ring_row = _raw_listing(
        "viper_ring",
        price=15.0,
        currency="exalted",
        seller="RingCrafter",
        discriminator="9911",
        rarity="Rare",
        name="Viper Finger",
        base_type="Prismatic Ring",
        ilvl=81,
        explicit_mods=["+90 to maximum Life", "+38% to Fire Resistance"],
    )
    gem_row = _raw_listing(
        "spark_20",
        price=12.0,
        currency="exalted",
        seller="GemMerchant",
        rarity="Gem",
        name=None,
        base_type="Spark",
        ilvl=80,
        properties=[
            {"name": "Skill Gem", "values": []},
            {"name": "Level", "values": [["20", 0]]},
            {"name": "Quality", "values": [["+20%", 1]]},
        ],
        sockets=[{"group": 0} for _ in range(5)],
    )

    fallback_url = "https://www.pathofexile.com/trade2/search/poe2/Standard/belly_threshold"
    rep = curate_value_picks(
        raw_entries=[belly_row],
        currency_rates={"exalted": 1.0, "chaos": 10.0, "divine": 100.0},
        fallback_search_url=fallback_url,
    )
    pick = rep.top_picks[0]
    assert pick.seller_account == "Fire_ice38#0153"
    assert pick.account_name == "Fire_ice38#0153"
    assert pick.item_name == "Belly of the Beast"
    assert rep.fallback_search_url == fallback_url
    assert pick.buy_url != rep.fallback_search_url

    q_payload = json.loads(parse_qs(urlparse(pick.buy_url).query)["q"][0])
    q_inner = q_payload["query"]
    assert q_inner["status"] == {"option": "securable"}
    assert q_inner["name"] == "Belly of the Beast"
    assert q_inner["type"] == "Explorer Armour"
    tf = q_inner["filters"]["trade_filters"]["filters"]
    assert tf["account"] == {"input": "Fire_ice38#0153"}
    assert "sale_type" not in tf
    assert tf["price"] == {"option": "chaos", "min": 3.0, "max": 3.0}
    assert q_inner["filters"]["type_filters"]["filters"]["ilvl"] == {"min": 78, "max": 78}
    assert q_inner["filters"]["equipment_filters"]["filters"]["total_augment_sockets"] == {
        "min": 2,
        "max": 2,
    }
    assert q_inner["filters"]["misc_filters"]["filters"]["corrupted"] == {"option": "false"}

    # Rare items pin `account.input` but never the procedural `name` (Trade2 HTTP 400)
    fixed_rates = {"exalted": 1.0, "chaos": 10.0, "divine": 100.0}
    rare_pick = curate_value_picks(
        raw_entries=[rare_ring_row], currency_rates=fixed_rates
    ).top_picks[0]
    rare_q = json.loads(parse_qs(urlparse(rare_pick.buy_url).query)["q"][0])["query"]
    assert rare_pick.item_name == "Viper Finger"
    assert rare_pick.seller_account == "RingCrafter#9911"
    assert "name" not in rare_q
    assert rare_q["filters"]["trade_filters"]["filters"]["account"] == {"input": "RingCrafter#9911"}

    gem_pick = curate_value_picks(
        raw_entries=[gem_row], category="gem.activegem", currency_rates=fixed_rates
    ).top_picks[0]
    assert gem_pick.item_name == "Spark"
    assert gem_pick.seller_account == "GemMerchant"


def test_all_mod_layers_runemods_enchants_and_sockets_outrank_plain_floor() -> None:
    """3C 2-socket +111 Life runeMod Belly beats 2C 0-socket plain Belly; all mod layers score."""
    plain_2c_a = _raw_listing(
        "plain_2c_a",
        price=2.0,
        currency="chaos",
        seller="FloorSellerA",
        rarity="Unique",
        name="Belly of the Beast",
        base_type="Explorer Armour",
        sockets=[],
        explicit_mods=[
            "136% increased Armour and Evasion",
            "+122 to Stun Threshold",
            "Life Recovery from Flasks is instant",
            "26 to 36 Physical Thorns damage",
        ],
    )
    plain_2c_b = _raw_listing(
        "plain_2c_b",
        price=2.0,
        currency="chaos",
        seller="FloorSellerB",
        rarity="Unique",
        name="Belly of the Beast",
        base_type="Explorer Armour",
        sockets=[],
        explicit_mods=[
            "142% increased Armour and Evasion",
            "+130 to Stun Threshold",
            "Life Recovery from Flasks is instant",
            "29 to 39 Physical Thorns damage",
        ],
    )
    runed_3c = _raw_listing(
        "runed_3c_fire_ice",
        price=3.0,
        currency="chaos",
        seller="Fire_ice38",
        discriminator="0153",
        rarity="Unique",
        name="Belly of the Beast",
        base_type="Explorer Armour",
        sockets=[{"group": 0, "type": "rune"}, {"group": 0, "type": "rune"}],
        socketed_items=[
            {"typeLine": "Passion of Aldur"},
            {"typeLine": "Soul Core of Jiquani"},
        ],
        rune_mods=["+111 to maximum Life"],
        explicit_mods=[
            "140% increased Armour and Evasion",
            "+106 to Stun Threshold",
            "Life Recovery from Flasks is instant",
            "27 to 37 Physical Thorns damage",
        ],
    )
    overpriced_12c = _raw_listing(
        "over_12c",
        price=12.0,
        currency="chaos",
        seller="WhaleSeller",
        rarity="Unique",
        name="Belly of the Beast",
        base_type="Explorer Armour",
        sockets=[{"group": 0, "type": "rune"}, {"group": 0, "type": "rune"}],
        rune_mods=["+111 to maximum Life"],
        explicit_mods=[
            "146% increased Armour and Evasion",
            "+142 to Stun Threshold",
            "Life Recovery from Flasks is instant",
            "30 to 40 Physical Thorns damage",
        ],
    )

    rep = curate_value_picks(
        raw_entries=[plain_2c_a, plain_2c_b, runed_3c, overpriced_12c],
        unique_name="Belly of the Beast",
        currency_rates={"exalted": 1.0, "chaos": 10.0, "divine": 100.0},
        top_k=3,
    )
    lead = rep.top_picks[0]
    assert lead.listing_id == "runed_3c_fire_ice"
    assert lead.seller_account == "Fire_ice38#0153"
    assert lead.rune_sockets == 2
    assert any("111 to maximum Life" in s for s in lead.standout_stats)
    assert any("2 Sockets" in s for s in lead.standout_stats)
    assert "111 to maximum Life" in lead.why_best_value

    # Split socket rune lines (e.g. +55 and +56) must produce identical stat_score to summed +111
    split_runed_3c = _raw_listing(
        "split_runed_3c",
        price=3.0,
        currency="chaos",
        seller="SplitSeller",
        rarity="Unique",
        name="Belly of the Beast",
        base_type="Explorer Armour",
        sockets=[{"group": 0, "type": "rune"}, {"group": 0, "type": "rune"}],
        rune_mods=["+55 to maximum Life", "+56 to maximum Life"],
        explicit_mods=runed_3c["item"]["explicitMods"],
    )
    rep_split = curate_value_picks(
        raw_entries=[runed_3c, split_runed_3c],
        unique_name="Belly of the Beast",
        currency_rates={"exalted": 1.0, "chaos": 10.0},
    )
    assert rep_split.top_picks[0].stat_score == pytest.approx(rep_split.top_picks[1].stat_score)

    # Multi-layer Rare Amulet: enchantMods (anoint) + implicit + fractured + desecrated + corrupted
    plain_amulet = _raw_listing(
        "am_plain_10e",
        price=10.0,
        base_type="Solar Amulet",
        name="Dusk Torc",
        implicit_mods=["+12 to Spirit"],
        explicit_mods=["+75 to maximum Life", "+30% to Fire Resistance"],
    )
    layered_amulet = _raw_listing(
        "am_layered_14e",
        price=14.0,
        base_type="Solar Amulet",
        name="Miracle Collar",
        corrupted=True,
        properties=[{"name": "Quality", "values": [["+20%", 1]]}],
        enchant_mods=["Allocates Beef"],
        corrupted_mods=["+1 to Level of all Spell Skills"],
        implicit_mods=["+15 to Spirit"],
        fractured_mods=["+88 to maximum Life"],
        desecrated_mods=["19% increased Cast Speed"],
        explicit_mods=["+36% to Fire Resistance", "+34% to Cold Resistance"],
    )
    am_rep = curate_value_picks(
        raw_entries=[plain_amulet, layered_amulet],
        category="accessory.amulet",
        currency_rates={"exalted": 1.0, "divine": 100.0},
    )
    assert am_rep.top_picks[0].listing_id == "am_layered_14e"
    assert am_rep.top_picks[0].stat_score > am_rep.top_picks[1].stat_score
    joined_mods = " | ".join(am_rep.top_picks[0].mods)
    assert "Allocates Beef (enchant)" in joined_mods
    assert "(fractured)" in joined_mods
    assert "(desecrated)" in joined_mods


def test_dual_pass_price_asc_and_stat_desc_within_cap_union_and_dedup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dual-pass merges price:asc + stat-desc within price.max, deduplicating overlapping IDs."""
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    set_game_realm(GameRealm.INTERNATIONAL)

    floor_rows = [
        _raw_listing(
            f"junk_2c_{i}",
            price=2.0,
            currency="chaos",
            seller=f"JunkSeller_{i}",
            rarity="Unique",
            name="Belly of the Beast",
            base_type="Explorer Armour",
            explicit_mods=[
                f"{102 + i}% increased Armour and Evasion",
                "+105 to Stun Threshold",
                "Life Recovery from Flasks is instant",
                "25 to 35 Physical Thorns damage",
            ],
        )
        for i in range(6)
    ]
    shared_row = _raw_listing(
        "shared_2c_mid",
        price=2.0,
        currency="chaos",
        seller="SharedSeller",
        rarity="Unique",
        name="Belly of the Beast",
        base_type="Explorer Armour",
        explicit_mods=[
            "128% increased Armour and Evasion",
            "+120 to Stun Threshold",
            "Life Recovery from Flasks is instant",
            "26 to 36 Physical Thorns damage",
        ],
    )
    god_3c_row = _raw_listing(
        "god_3c_fire_ice",
        price=3.0,
        currency="chaos",
        seller="Fire_ice38",
        discriminator="0153",
        rarity="Unique",
        name="Belly of the Beast",
        base_type="Explorer Armour",
        sockets=[{"group": 0, "type": "rune"}, {"group": 0, "type": "rune"}],
        rune_mods=["+111 to maximum Life"],
        explicit_mods=[
            "140% increased Armour and Evasion",
            "+106 to Stun Threshold",
            "Life Recovery from Flasks is instant",
            "28 to 38 Physical Thorns damage",
        ],
    )
    high_4c_row = _raw_listing(
        "high_4c_roll",
        price=4.0,
        currency="chaos",
        seller="HighRollSeller",
        rarity="Unique",
        name="Belly of the Beast",
        base_type="Explorer Armour",
        sockets=[{"group": 0, "type": "rune"}],
        explicit_mods=[
            "148% increased Armour and Evasion",
            "+144 to Stun Threshold",
            "Life Recovery from Flasks is instant",
            "30 to 40 Physical Thorns damage",
        ],
    )

    all_by_id = {r["id"]: r for r in [*floor_rows, shared_row, god_3c_row, high_4c_row]}
    recorded_searches: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
    fetched_batches: list[list[str]] = []

    client = Trade2Client(http_client=Mock(), economy=Mock())
    client._resolve_currency_rates = Mock(
        return_value=({"exalted": 1.0, "chaos": 10.0, "divine": 100.0}, 100.0)
    )

    def _fake_search(body: dict[str, Any], **kw: Any) -> TradeSearchResponse:
        eff_sort = kw.get("sort") or body.get("sort")
        recorded_searches.append((json.loads(json.dumps(body)), eff_sort))
        if eff_sort == {"price": "asc"}:
            ids = [*(r["id"] for r in floor_rows), "shared_2c_mid"]
            return TradeSearchResponse(
                id="q_price_asc",
                trade_url="https://www.pathofexile.com/trade2/search/poe2/Standard/q_price_asc",
                total=250,
                result=ids,
            )
        # Pass 2: stat-descending within price.max discovers 3C god-roll & overlaps shared_2c_mid
        return TradeSearchResponse(
            id="q_stat_desc",
            trade_url="https://www.pathofexile.com/trade2/search/poe2/Standard/q_stat_desc",
            total=250,
            result=["high_4c_roll", "god_3c_fire_ice", "shared_2c_mid"],
        )

    def _fake_fetch(ids: list[str], **kw: Any) -> list[dict[str, Any]]:
        fetched_batches.append(list(ids))
        return [all_by_id[i] for i in ids if i in all_by_id]

    client.search = Mock(side_effect=_fake_search)
    client.fetch = Mock(side_effect=_fake_fetch)

    rep = search_and_curate_picks(
        unique_name="Belly of the Beast",
        max_price="5c",
        sample_limit=10,
        top_k=3,
        trade2_client=client,
    )

    assert rep.market_summary.dual_pass is True
    assert rep.market_summary.passes_executed == 2
    assert len(recorded_searches) == 2

    # Pass 1 was price:asc; Pass 2 was stat-descending AND retained price.max = 5 chaos
    _, sort_1 = recorded_searches[0]
    body_2, sort_2 = recorded_searches[1]
    assert sort_1 == {"price": "asc"}
    assert sort_2 is not None and any(
        k.startswith("stat.") and v == "desc" for k, v in sort_2.items()
    )
    pass2_price = body_2["query"]["filters"]["trade_filters"]["filters"]["price"]
    assert pass2_price == {"option": "chaos", "max": 5}

    # Overlapping ID `shared_2c_mid` must be fetched at most once across all fetch calls
    flat_fetched = [cid for batch in fetched_batches for cid in batch]
    assert len(flat_fetched) == len(set(flat_fetched))
    assert "shared_2c_mid" in flat_fetched
    assert "god_3c_fire_ice" in flat_fetched

    # The 3C 2-socket +111 Life Belly hidden from price:asc page 1 wins #1!
    assert rep.top_picks[0].listing_id == "god_3c_fire_ice"
    assert rep.top_picks[0].seller_account == "Fire_ice38#0153"

    # Also verify automatic price.max derivation on Pass 2 when caller omits max_price
    recorded_searches.clear()
    fetched_batches.clear()
    uncapped_rep = search_and_curate_picks(
        unique_name="Belly of the Beast",
        sample_limit=10,
        top_k=2,
        trade2_client=client,
    )
    assert uncapped_rep.market_summary.dual_pass is True
    uncapped_pass2_body, _ = recorded_searches[1]
    derived_price = uncapped_pass2_body["query"]["filters"]["trade_filters"]["filters"]["price"]
    assert isinstance(derived_price.get("max"), (int, float)) and derived_price["max"] >= 10
    flat_uncapped_fetched = [cid for batch in fetched_batches for cid in batch]
    assert len(flat_uncapped_fetched) == len(set(flat_uncapped_fetched))


def test_trade_upgrades_no_curate_disables_curation(monkeypatch: pytest.MonkeyPatch) -> None:
    """CLI `poe2 trade upgrades --no-curate` must forward `curate=False`."""
    from typer.testing import CliRunner

    from poe2brain.cli import app
    from poe2brain.cli import trade_cmds as tc

    captured: dict[str, Any] = {}

    def _fake_exec(**kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return {
            "mode": "trade_only",
            "equipment_slot": "Boots",
            "trade_url": "https://www.pathofexile.com/trade2/search/poe2/Standard/abc",
            "listings": [],
        }

    monkeypatch.setattr(tc, "execute_find_upgrades", _fake_exec)
    runner = CliRunner()
    res = runner.invoke(
        app, ["trade", "upgrades", "--equip-slot", "Boots", "--no-curate", "--json"]
    )
    assert res.exit_code == 0, res.output
    assert captured["curate"] is False
    assert "top_picks" not in json.loads(res.stdout)


def test_curated_search_status_preservation_and_offline_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`online=True` and `securable=False` preserve status in both passes; `live=False` rejects."""
    from poe2brain.mcp import common as mcp_common
    from poe2brain.mcp.trade_tools import execute_trade_link

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    set_game_realm(GameRealm.INTERNATIONAL)

    row = _raw_listing(
        "item_online_1",
        price=10.0,
        seller="OnlineSeller",
        fee=None,
        whisper="@OnlineSeller hi",
        rarity="Rare",
        name="Gale Loop",
        base_type="Ruby Ring",
        explicit_mods=["+85 to maximum Life", "+40% to Fire Resistance"],
    )
    recorded_statuses: list[str] = []
    client = Trade2Client(cache_dir=tmp_path / "client")
    monkeypatch.setattr(client, "_resolve_currency_rates", lambda _lg: ({"exalted": 1.0}, 100.0))

    def _fake_search(
        query: dict[str, Any] | None = None,
        *,
        league: str = "Standard",
        status_option: str | None = None,
        securable_only: bool | None = None,
        sort: dict[str, str] | None = None,
    ) -> TradeSearchResponse:
        body = client._prepare_search_body(
            query, status_option=status_option, securable_only=securable_only, sort=sort
        )
        recorded_statuses.append(body["query"]["status"]["option"])
        return TradeSearchResponse(
            id="q_st",
            result=["item_online_1"],
            total=1,
            league=league,
            trade_url=f"https://www.pathofexile.com/trade2/search/poe2/{league}/q_st",
        )

    monkeypatch.setattr(client, "search", _fake_search)
    monkeypatch.setattr(client, "fetch", lambda ids, **_kw: [row] if ids else [])
    monkeypatch.setattr(mcp_common, "get_trade2_client", lambda: client)

    # `live=False` + `curate=True` must fail before issuing any search
    with pytest.raises(ValueError, match="live=False|--offline"):
        execute_trade_link(category="ring", curate=True, live=False)
    assert recorded_statuses == []

    # `online=True` must query `online` in both passes
    out_online = execute_trade_link(category="ring", curate=True, online=True, max_price="20ex")
    assert recorded_statuses == ["online", "online"]
    assert len(out_online["top_picks"]) == 1

    # Explicit `securable=False` with default `status="securable"` must query `available`
    recorded_statuses.clear()
    out_avail = execute_trade_link(category="ring", curate=True, securable=False, max_price="20ex")
    assert recorded_statuses == ["available", "available"]
    assert len(out_avail["top_picks"]) == 1

    # Conflicting flags raise just like uncurated build_trade_link
    with pytest.raises(ValueError, match="not both"):
        execute_trade_link(category="ring", curate=True, online=True, securable=True)


def test_curated_search_forwards_max_ilvl_seller_and_multi_gem_filters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Single and multi-category curated branches forward max_ilvl, seller_account, and gems."""
    from poe2brain.mcp import common as mcp_common
    from poe2brain.mcp.trade_tools import execute_trade_link

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    set_game_realm(GameRealm.INTERNATIONAL)

    ilvl81_row = _raw_listing(
        "too_high_ilvl",
        price=10.0,
        seller="TargetSeller",
        ilvl=81,
        rarity="Rare",
        name="High Ring",
        base_type="Ruby Ring",
        explicit_mods=["+110 to maximum Life", "+45% to Fire Resistance"],
    )
    ilvl80_row = _raw_listing(
        "ok_ilvl80",
        price=12.0,
        seller="TargetSeller",
        ilvl=80,
        rarity="Rare",
        name="Valid Ring",
        base_type="Ruby Ring",
        explicit_mods=["+80 to maximum Life", "+35% to Fire Resistance"],
    )
    wrong_seller_row = _raw_listing(
        "wrong_seller",
        price=8.0,
        seller="OtherSeller",
        ilvl=80,
        rarity="Rare",
        name="Other Ring",
        base_type="Ruby Ring",
        explicit_mods=["+120 to maximum Life", "+45% to Fire Resistance"],
    )

    recorded_queries: list[dict[str, Any]] = []
    client = Trade2Client(cache_dir=tmp_path / "client")
    monkeypatch.setattr(client, "_resolve_currency_rates", lambda _lg: ({"exalted": 1.0}, 100.0))

    def _fake_search(
        query: dict[str, Any] | None = None,
        *,
        league: str = "Standard",
        status_option: str | None = None,
        securable_only: bool | None = None,
        sort: dict[str, str] | None = None,
    ) -> TradeSearchResponse:
        recorded_queries.append(dict(query or {}))
        return TradeSearchResponse(
            id="q_flt",
            result=["too_high_ilvl", "wrong_seller", "ok_ilvl80"],
            total=3,
            league=league,
            trade_url=f"https://www.pathofexile.com/trade2/search/poe2/{league}/q_flt",
        )

    monkeypatch.setattr(client, "search", _fake_search)
    monkeypatch.setattr(
        client,
        "fetch",
        lambda ids, **_kw: [ilvl81_row, wrong_seller_row, ilvl80_row] if ids else [],
    )
    monkeypatch.setattr(mcp_common, "get_trade2_client", lambda: client)

    res = execute_trade_link(
        category="ring",
        curate=True,
        max_ilvl=80,
        seller_account="TargetSeller",
    )
    assert recorded_queries
    q_filters = recorded_queries[0]["query"]["filters"]
    assert q_filters["type_filters"]["filters"]["ilvl"]["max"] == 80
    assert q_filters["trade_filters"]["filters"]["account"] == {"input": "TargetSeller"}
    assert [p["listing_id"] for p in res["top_picks"]] == ["ok_ilvl80"]

    # Multi-category branch must also forward gem constraints + max_ilvl + seller_account
    recorded_queries.clear()
    execute_trade_link(
        category=["gem.activegem", "gem.supportgem"],
        curate=True,
        min_gem_level=20,
        min_gem_sockets=5,
        max_ilvl=80,
        seller_account="TargetSeller",
    )
    assert len(recorded_queries) >= 2
    for rq in recorded_queries:
        qf = rq["query"]["filters"]
        assert qf["misc_filters"]["filters"]["gem_level"]["min"] == 20
        assert qf["misc_filters"]["filters"]["gem_sockets"]["min"] == 5
        assert qf["type_filters"]["filters"]["ilvl"]["max"] == 80
        assert qf["trade_filters"]["filters"]["account"] == {"input": "TargetSeller"}


def test_shopping_list_open_browser_validates_fallback_urls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Untrusted caller-supplied `fallback_search_url` must never be passed to webbrowser.open."""
    import webbrowser

    from poe2brain.mcp.trade_tools import execute_trade_link

    opened: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url) or True)

    valid_url = "https://www.pathofexile.com/trade2/search/poe2/Standard/abc123"
    out = execute_trade_link(
        shopping_list=[
            {
                "slot": "Boots",
                "listings": [],
                "fallback_search_url": "https://evil.example/phish",
            },
            {
                "slot": "Gloves",
                "listings": [],
                "fallback_search_url": "javascript:alert(1)",
            },
            {
                "slot": "Ring 1",
                "listings": [],
                "fallback_search_url": valid_url,
            },
        ],
        open_browser=True,
        live=False,
    )
    assert opened == [valid_url]
    assert any("non-Trade2" in w for w in out["warnings"])


def test_corrupted_domain_gem_frame_and_listing_only_gem_preservation(
    tmp_path: Path,
) -> None:
    """`frameType=4` w/o rarity, `corruptedMods`, and gem level/sockets survive `TradeListing`."""
    from poe2brain.models.items import ItemRarity, ModDomain
    from poe2brain.trade.trade2_client import parse_fetch_item

    # 1. frameType=4 without `rarity` field must parse as GEM and keep gem_sockets
    gem_frameless_raw = {
        "id": "gem_frameless_20_5",
        "listing": {
            "price": {"amount": 25.0, "currency": "exalted"},
            "fee": 500,
            "account": {"name": "GemPro", "online": {}},
        },
        "item": {
            "id": "gem_frameless_20_5",
            "frameType": 4,
            "typeLine": "Spark",
            "baseType": "Spark",
            "ilvl": 80,
            "identified": True,
            "properties": [
                {"name": "Level", "values": [["20", 0]]},
                {"name": "Quality", "values": [["+20%", 1]]},
            ],
            "sockets": [{"group": 0}, {"group": 0}, {"group": 0}, {"group": 0}, {"group": 0}],
        },
    }
    parsed_gem = parse_fetch_item(gem_frameless_raw["item"])
    assert parsed_gem.rarity == ItemRarity.GEM
    assert parsed_gem.gem_level == 20
    assert parsed_gem.gem_sockets == 5
    assert parsed_gem.rune_sockets == 0

    # 2. Listing-only curation must preserve gem_level & gem_sockets in scoring and buy_url
    client = Trade2Client(cache_dir=tmp_path / "client")
    fixed_rates = {"exalted": 1.0, "chaos": 10.0, "divine": 100.0}
    gem_listing = client.parse_listing(
        gem_frameless_raw, league="Standard", currency_rates=fixed_rates
    )
    assert gem_listing is not None
    assert gem_listing.gem_level == 20
    assert gem_listing.gem_sockets == 5

    low_gem_raw = _raw_listing(
        "gem_lvl1_0",
        price=25.0,
        seller="LowGem",
        rarity="Gem",
        name=None,
        base_type="Spark",
        properties=[{"name": "Level", "values": [["1", 0]]}],
        sockets=[],
    )
    low_gem_listing = client.parse_listing(
        low_gem_raw, league="Standard", currency_rates=fixed_rates
    )
    assert low_gem_listing is not None

    rep_gem = curate_value_picks(
        listings=[low_gem_listing, gem_listing],
        category="gem.activegem",
        currency_rates=fixed_rates,
    )
    top_gem = rep_gem.top_picks[0]
    assert top_gem.listing_id == "gem_frameless_20_5"
    assert top_gem.gem_level == 20
    assert top_gem.gem_sockets == 5
    q_misc = json.loads(parse_qs(urlparse(top_gem.buy_url).query)["q"][0])["query"]["filters"][
        "misc_filters"
    ]["filters"]
    assert q_misc["gem_level"] == {"min": 20}
    assert q_misc["gem_sockets"] == {"min": 5}

    # 3. `corruptedMods` must retain `ModDomain.CORRUPTED` through listing-only reconstruction
    corrupt_raw = _raw_listing(
        "corrupt_amulet",
        price=30.0,
        seller="VaalMaster",
        rarity="Unique",
        name="Fireflower",
        base_type="Solar Amulet",
        corrupted=True,
        implicit_mods=["+15 to Spirit"],
        corrupted_mods=["+1 to Level of all Skill Gems"],
        explicit_mods=[
            "+4 to Level of all Fire Skills",
            "Take 100 Fire Damage when you Ignite an Enemy",
        ],
    )
    corrupt_listing = client.parse_listing(
        corrupt_raw, league="Standard", currency_rates=fixed_rates
    )
    assert corrupt_listing is not None
    from poe2brain.trade.ee2_bundle import get_default_bundle
    from poe2brain.trade.value_picks import _parsed_item_from_listing

    reconstructed = _parsed_item_from_listing(corrupt_listing, get_default_bundle())
    assert any(
        m.domain == ModDomain.CORRUPTED and "+1 to Level of all Skill Gems" in m.raw_text
        for m in reconstructed.mods
    )


def test_sqlite_missing_uniques_table_fallback_and_unique_temp_slot_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Missing `uniques` table falls back cleanly; failed `load_build` still cleans slot."""
    import sqlite3

    from poe2brain.knowledge import db as kdb
    from poe2brain.trade.value_picks import _load_unique_roll_specs

    empty_db = tmp_path / "empty.sqlite"
    sqlite3.connect(empty_db).close()

    orig_init = kdb.GamedataDB.__init__
    monkeypatch.setattr(
        kdb.GamedataDB,
        "__init__",
        lambda self, db_path=None, auto_sync=False: orig_init(
            self, db_path=empty_db, auto_sync=False
        ),
    )
    cat, specs = _load_unique_roll_specs("Belly of the Beast")
    assert cat is None
    assert specs == []

    # Verify unique temporary slot naming and cleanup even when load_build raises mid-call
    loaded_slots: list[str] = []
    deleted_slots: list[str] = []

    from poe2brain.pob.service import BuildService

    class _FakeBuildService(BuildService):
        def load_build(self, _xml: str, *, slot: str) -> None:
            loaded_slots.append(slot)
            raise RuntimeError("get_stats failed after slot registration")

        def delete_slot(self, slot: str) -> None:
            deleted_slots.append(slot)

    row = _raw_listing(
        "ring_slot_test", price=10.0, seller="S1", explicit_mods=["+80 to maximum Life"]
    )
    with pytest.raises(RuntimeError, match="get_stats failed"):
        curate_value_picks(
            raw_entries=[row],
            build_xml="<PathOfBuilding2/>",
            build_service=_FakeBuildService(bridge=Mock(call=Mock(return_value={"slots": []}))),
            currency_rates={"exalted": 1.0, "divine": 100.0},
        )
    assert len(loaded_slots) == 1
    assert loaded_slots[0].startswith("__value_picks_eval_")
    assert loaded_slots[0] != "__value_picks_eval__"
    assert deleted_slots == loaded_slots


def test_all_pob_brick_candidates_return_empty_picks_with_warning() -> None:
    """When every candidate has `is_pob_brick=True`, return no picks and explain why."""
    row = _raw_listing(
        "brick_only",
        price=15.0,
        seller="BrickSeller",
        explicit_mods=["+90 to maximum Life"],
    )
    rep = curate_value_picks(
        raw_entries=[row],
        currency_rates={"exalted": 1.0, "divine": 100.0},
        pob_eval_fn=lambda _items: {
            "brick_only": {
                "id": "brick_only",
                "ok": True,
                "is_brick": True,
                "warnings": ["Unmet Dexterity requirement"],
                "pctChange": {"FullDPS": 12.0, "TotalEHP": -5.0},
                "delta": {"FullDPS": 1200.0, "TotalEHP": -500.0},
            }
        },
    )
    assert rep.top_picks == []
    assert any("build compatibility" in w for w in rep.warnings)


def test_pass2_preserves_min_price_currency_and_surfaces_http_and_rate_limit_warnings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pass 2 preserves min_price/option, warns on HTTP errors, and propagates retry_after."""
    import webbrowser

    import httpx

    from poe2brain.http import TradeRateLimited
    from poe2brain.mcp import common as mcp_common
    from poe2brain.mcp.trade_tools import execute_trade_link

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    set_game_realm(GameRealm.INTERNATIONAL)

    row_div = _raw_listing(
        "div_ring_1",
        price=2.0,
        currency="divine",
        seller="DivSeller",
        rarity="Rare",
        name="Mirror Coil",
        base_type="Ruby Ring",
        explicit_mods=["+95 to maximum Life", "+40% to Fire Resistance"],
    )

    # 1. `min_price="2d"` with no max_price must preserve option="divine" & min=2 in Pass 2
    seen_pass2_prices: list[dict[str, Any]] = []
    client = Trade2Client(cache_dir=tmp_path / "client")
    monkeypatch.setattr(
        client, "_resolve_currency_rates", lambda _lg: ({"exalted": 1.0, "divine": 100.0}, 100.0)
    )
    call_n = 0

    def _search_min_div(
        query: dict[str, Any] | None = None,
        *,
        league: str = "Standard",
        status_option: str | None = None,
        securable_only: bool | None = None,
        sort: dict[str, str] | None = None,
    ) -> TradeSearchResponse:
        nonlocal call_n
        call_n += 1
        if call_n == 2 and query:
            seen_pass2_prices.append(query["query"]["filters"]["trade_filters"]["filters"]["price"])
        return TradeSearchResponse(
            id=f"q_{call_n}",
            result=["div_ring_1"],
            total=1,
            league=league,
            trade_url=f"https://www.pathofexile.com/trade2/search/poe2/{league}/q_{call_n}",
        )

    monkeypatch.setattr(client, "search", _search_min_div)
    monkeypatch.setattr(client, "fetch", lambda ids, **_kw: [row_div] if ids else [])

    rep_div = search_and_curate_picks(
        category="ring",
        min_price="2d",
        weighted_stats={"life": 1.0, "total res": 1.5},
        trade2_client=client,
    )
    assert len(seen_pass2_prices) == 1
    assert seen_pass2_prices[0]["option"] == "divine"
    assert seen_pass2_prices[0]["min"] == 2
    assert seen_pass2_prices[0]["max"] >= 2
    assert len(rep_div.top_picks) == 1

    # 2. Pass 2 HTTPError must surface warning (not silently swallow)
    call_n = 0

    def _search_pass2_err(
        query: dict[str, Any] | None = None,
        *,
        league: str = "Standard",
        status_option: str | None = None,
        securable_only: bool | None = None,
        sort: dict[str, str] | None = None,
    ) -> TradeSearchResponse:
        nonlocal call_n
        call_n += 1
        if call_n == 2:
            raise httpx.ConnectError("upstream timeout")
        return TradeSearchResponse(
            id="q_p1",
            result=["div_ring_1"],
            total=1,
            league=league,
            trade_url=f"https://www.pathofexile.com/trade2/search/poe2/{league}/q_p1",
        )

    monkeypatch.setattr(client, "search", _search_pass2_err)
    rep_err = search_and_curate_picks(
        category="ring",
        max_price="5d",
        weighted_stats={"life": 1.0},
        trade2_client=client,
    )
    assert rep_err.market_summary.dual_pass is False
    assert len(rep_err.top_picks) == 1
    assert any("Pass 2" in w and "ConnectError" in w for w in rep_err.warnings)

    # 3. Pass 2 TradeRateLimited must preserve retry_after_seconds, return Pass-1 picks,
    #    stop further shopping-list live searches, and suppress browser opening!
    search_calls = 0

    def _search_pass2_rl(
        query: dict[str, Any] | None = None,
        *,
        league: str = "Standard",
        status_option: str | None = None,
        securable_only: bool | None = None,
        sort: dict[str, str] | None = None,
    ) -> TradeSearchResponse:
        nonlocal search_calls
        search_calls += 1
        if search_calls == 2:
            raise TradeRateLimited(42.0)
        return TradeSearchResponse(
            id=f"q_rl_{search_calls}",
            result=["div_ring_1"],
            total=1,
            league=league,
            trade_url=f"https://www.pathofexile.com/trade2/search/poe2/{league}/q_rl_{search_calls}",
        )

    monkeypatch.setattr(client, "search", _search_pass2_rl)
    monkeypatch.setattr(mcp_common, "get_trade2_client", lambda: client)
    opened: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url) or True)

    shop_out = execute_trade_link(
        shopping_list=[
            {"slot": "Ring 1", "max_price": "5d", "weighted_stats": {"life": 1.0}},
            {"slot": "Ring 2", "max_price": "5d", "weighted_stats": {"life": 1.0}},
        ],
        open_browser=True,
    )
    assert shop_out["retry_after_seconds"] == 42
    # Slot 1 returned its Pass-1 pick; Slot 2 skipped live search completely (only 2 total searches)
    assert len(shop_out["slots"][0]["top_picks"]) == 1
    assert shop_out["slots"][1]["top_picks"] == []
    assert search_calls == 2
    assert opened == []


def test_post_fetch_rechecks_original_currency_and_gold_fee(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Listings repriced into a different currency or exceeding `max_gold_fee` are rejected."""
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    set_game_realm(GameRealm.INTERNATIONAL)

    repriced_ex = _raw_listing(
        "repriced_4ex",
        price=4.0,
        currency="exalted",
        fee=100,
        seller="Repricer",
        rarity="Rare",
        name="Repriced Ring",
        base_type="Ruby Ring",
        explicit_mods=["+110 to maximum Life", "+45% to Fire Resistance"],
    )
    high_fee_chaos = _raw_listing(
        "high_fee_3c",
        price=3.0,
        currency="chaos",
        fee=50000,
        seller="HighFeeSeller",
        rarity="Rare",
        name="Tax Ring",
        base_type="Ruby Ring",
        explicit_mods=["+100 to maximum Life", "+42% to Fire Resistance"],
    )
    valid_chaos = _raw_listing(
        "valid_4c",
        price=4.0,
        currency="chaos",
        fee=2000,
        seller="GoodSeller",
        rarity="Rare",
        name="Honest Ring",
        base_type="Ruby Ring",
        explicit_mods=["+85 to maximum Life", "+35% to Fire Resistance"],
    )

    client = Trade2Client(cache_dir=tmp_path / "client")
    monkeypatch.setattr(
        client,
        "_resolve_currency_rates",
        lambda _lg: ({"exalted": 1.0, "chaos": 10.0, "divine": 100.0}, 100.0),
    )
    monkeypatch.setattr(
        client,
        "search",
        lambda *_a, **_kw: TradeSearchResponse(
            id="q_elig",
            result=["repriced_4ex", "high_fee_3c", "valid_4c"],
            total=3,
            league="Standard",
            trade_url="https://www.pathofexile.com/trade2/search/poe2/Standard/q_elig",
        ),
    )
    monkeypatch.setattr(
        client,
        "fetch",
        lambda ids, **_kw: [repriced_ex, high_fee_chaos, valid_chaos] if ids else [],
    )

    rep = search_and_curate_picks(
        category="ring",
        max_price="5c",
        max_gold_fee=10000,
        trade2_client=client,
    )
    assert [p.listing_id for p in rep.top_picks] == ["valid_4c"]


def test_shopping_list_unique_category_offline_caps_and_distinct_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unique labels aren't sent as category; offline caps & distinct bundles are enforced."""
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    set_game_realm(GameRealm.INTERNATIONAL)

    # 1. Unique-only shopping-list entry must NOT pass unique_name as `type_filters.category`
    recorded_cat_filters: list[Any] = []
    client = Trade2Client(cache_dir=tmp_path / "client")
    monkeypatch.setattr(client, "_resolve_currency_rates", lambda _lg: ({"exalted": 1.0}, 100.0))

    def _capture_search(query: dict[str, Any] | None = None, **_kw: Any) -> TradeSearchResponse:
        q_filters = (query or {}).get("query", {}).get("filters", {})
        tf = q_filters.get("type_filters", {}).get("filters", {})
        recorded_cat_filters.append(tf.get("category"))
        return TradeSearchResponse(
            id="q_u",
            result=[],
            total=0,
            league="Standard",
            trade_url="https://www.pathofexile.com/trade2/search/poe2/Standard/q_u",
        )

    monkeypatch.setattr(client, "search", _capture_search)
    curate_shopping_list([{"unique_name": "Fireflower"}], trade2_client=client)
    assert recorded_cat_filters
    assert all(c is None or c.get("option") != "Fireflower" for c in recorded_cat_filters)

    # 2. Offline shopping list with `max_price="5c"` (chaos=10 Ex -> 50 Ex cap) excludes 60 Ex item
    fixed_rates = {"exalted": 1.0, "chaos": 10.0, "divine": 100.0}
    over_60 = _raw_listing(
        "over_60ex", price=60.0, seller="OverS", explicit_mods=["+110 to maximum Life"]
    )
    ok_40 = _raw_listing("ok_40ex", price=40.0, seller="OkS", explicit_mods=["+85 to maximum Life"])
    shop_cap = curate_shopping_list(
        [{"slot": "Ring 1", "max_price": "5c", "raw_entries": [over_60, ok_40]}],
        currency_rates=fixed_rates,
    )
    assert [p.listing_id for p in shop_cap.slots[0].top_picks] == ["ok_40ex"]

    with pytest.raises(ValueError, match="Unrecognized price value"):
        curate_shopping_list(
            [{"slot": "Ring 1", "max_price": "50 bogus", "raw_entries": [ok_40]}],
            currency_rates=fixed_rates,
        )

    # 3. Distinct budget bundle: Ring 1 has [A(20), B(10)], Ring 2 only [B(10)] -> 30 Ex
    ring_a = _raw_listing(
        "ring_A",
        price=20.0,
        seller="SellerA",
        explicit_mods=[
            "+120 to maximum Life",
            "+48% to Fire Resistance",
            "+45% to Cold Resistance",
        ],
    )
    ring_b = _raw_listing(
        "ring_B",
        price=10.0,
        seller="SellerB",
        explicit_mods=["+75 to maximum Life", "+30% to Fire Resistance"],
    )
    shop_distinct = curate_shopping_list(
        [
            {
                "slot": "Ring 1",
                "weighted_stats": {"life": 2.0, "total res": 2.0},
                "raw_entries": [ring_a, ring_b],
            },
            {
                "slot": "Ring 2",
                "weighted_stats": {"life": 2.0, "total res": 2.0},
                "raw_entries": [ring_b],
            },
        ],
        top_k=2,
        currency_rates=fixed_rates,
    )
    assert shop_distinct.slots[0].top_picks[0].listing_id == "ring_A"
    assert {p.listing_id for p in shop_distinct.slots[0].top_picks} == {"ring_A", "ring_B"}
    assert [p.listing_id for p in shop_distinct.slots[1].top_picks] == ["ring_B"]
    assert shop_distinct.estimated_budget_bundle_ex == pytest.approx(30.0)
    assert shop_distinct.estimated_best_bundle_ex == pytest.approx(30.0)

    # No complete distinct assignment (both slots share only ring_b -> Ring 2 gets 0 picks)
    shop_incomplete = curate_shopping_list(
        [
            {"slot": "Ring 1", "raw_entries": [ring_b]},
            {"slot": "Ring 2", "raw_entries": [ring_b]},
        ],
        top_k=2,
        currency_rates=fixed_rates,
    )
    assert shop_incomplete.estimated_budget_bundle_ex is None
    assert shop_incomplete.estimated_best_bundle_ex is None


def test_curate_from_live_upgrade_report_uses_all_in_topoff_cost() -> None:
    """When `top_off_applied` adds craft cost, `gain_per_ex` divides by all-in cost, not ask."""
    from poe2brain.models.builds import ItemUpgradeDiff, SlotStatWeights
    from poe2brain.models.common import SaleType
    from poe2brain.models.trade import TradeListing
    from poe2brain.pob.upgrades import LiveSlotUpgradeReport, LiveUpgradeCandidate
    from poe2brain.trade.value_picks import curate_from_live_upgrade_report

    listing_35 = TradeListing(
        listing_id="wand_topoff_35",
        item_name="Clean Spire",
        base_type="Attuned Wand",
        item_level=80,
        price_amount=35.0,
        price_currency="exalted",
        price_exalted=35.0,
        sale_type=SaleType.SECURABLE,
        fee=400,
        account_name="WandCrafter",
        pob_item_text=(
            "Rarity: RARE\nClean Spire\nAttuned Wand\nSockets: S\nImplicits: 0\n"
            "95% increased Spell Damage\n"
        ),
        mod_lines=["95% increased Spell Damage"],
    )
    cand = LiveUpgradeCandidate(
        rank=1,
        listing=listing_35,
        trade_url="https://www.pathofexile.com/trade2/search/poe2/Standard/w1",
        upgrade_diff=ItemUpgradeDiff(
            equipment_slot="Weapon 1",
            is_brick=False,
            warnings=[],
            full_dps_pct=20.0,
            total_dps_pct=20.0,
            total_ehp_pct=0.0,
            full_dps_delta=2000.0,
            total_ehp_delta=0.0,
        ),
        top_off_applied=["+1x Greater Iron Rune"],
        top_off_cost_exalted=5.0,
        effective_total_cost_exalted=40.0,
    )
    report = LiveSlotUpgradeReport(
        league="Standard",
        equipment_slot="Weapon 1",
        metric="FullDPS",
        securable_only=True,
        max_price_exalted=50.0,
        trade_url="https://www.pathofexile.com/trade2/search/poe2/Standard/w1",
        total_market_matches=1,
        slot_weights=SlotStatWeights(equipment_slot="Weapon 1"),
        candidates=[cand],
    )
    curated = curate_from_live_upgrade_report(report, top_k=3, divine_exalted=100.0)
    assert len(curated.top_picks) == 1
    pick = curated.top_picks[0]
    assert pick.price_ex == pytest.approx(35.0)
    assert pick.top_off_applied == ["+1x Greater Iron Rune"]
    assert pick.top_off_cost_ex == pytest.approx(5.0)
    assert pick.effective_total_cost_ex == pytest.approx(40.0)
    # 20% / 40 Ex = 0.50%/Ex (not 20% / 35 Ex = 0.5714%/Ex)
    assert pick.gain_per_ex == pytest.approx(0.5)
    assert "40 Ex all-in" in pick.why_best_value


def test_list_presets_and_search_stats_skip_status_validation() -> None:
    """Preset listing and stat lookup ignore conflicting listing-status flags."""
    from poe2brain.mcp.trade_tools import execute_trade_link

    presets_out = execute_trade_link(list_presets=True, online=True, securable=True)
    assert presets_out["count"] > 0

    stats_out = execute_trade_link(search_stats="life", online=True, securable=True)
    assert stats_out["count"] > 0


def test_malformed_fallback_url_skipped_without_aborting_valid_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Malformed authority/port URLs are treated as invalid without skipping valid slots."""
    import webbrowser

    from poe2brain.mcp.trade_tools import execute_trade_link

    opened: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url) or True)

    valid_url = "https://www.pathofexile.com/trade2/search/poe2/Standard/good1"
    out = execute_trade_link(
        shopping_list=[
            {
                "slot": "Boots",
                "listings": [],
                "fallback_search_url": (
                    "https://www.pathofexile.com:notaport/trade2/search/poe2/Standard/bad"
                ),
            },
            {
                "slot": "Ring 1",
                "listings": [],
                "fallback_search_url": valid_url,
            },
        ],
        open_browser=True,
        live=False,
    )
    assert opened == [valid_url]
    assert any("non-Trade2" in w for w in out["warnings"])


def test_gem_empty_socket_list_fails_min_gem_sockets_and_five_socket_passes(
    tmp_path: Path,
) -> None:
    """`sockets=[]` on a gem parses as 0 sockets (not None) and fails `min_gem_sockets=5`."""
    from poe2brain.trade.link_builder import build_trade_link
    from poe2brain.trade.trade2_client import parse_fetch_item

    fixed_rates = {"exalted": 1.0, "chaos": 10.0, "divine": 100.0}
    zero_sock_raw = _raw_listing(
        "gem_zero_socks",
        price=10.0,
        seller="ZeroSock",
        rarity="Gem",
        name=None,
        base_type="Spark",
        properties=[{"name": "Level", "values": [["20", 0]]}],
        sockets=[],
    )
    five_sock_raw = _raw_listing(
        "gem_five_socks",
        price=25.0,
        seller="FiveSock",
        rarity="Gem",
        name=None,
        base_type="Spark",
        properties=[{"name": "Level", "values": [["20", 0]]}],
        sockets=[{"group": 0}] * 5,
    )
    assert parse_fetch_item(zero_sock_raw["item"]).gem_sockets == 0
    assert parse_fetch_item(five_sock_raw["item"]).gem_sockets == 5

    link_q = build_trade_link(category="gem.activegem", min_gem_sockets=5, live=False).trade2_query

    # Raw-entry path
    rep_raw = curate_value_picks(
        raw_entries=[zero_sock_raw, five_sock_raw],
        category="gem.activegem",
        base_query=link_q,
        currency_rates=fixed_rates,
    )
    assert [p.listing_id for p in rep_raw.top_picks] == ["gem_five_socks"]

    # Listing-only path
    client = Trade2Client(cache_dir=tmp_path / "client")
    zero_lst = client.parse_listing(zero_sock_raw, league="Standard", currency_rates=fixed_rates)
    five_lst = client.parse_listing(five_sock_raw, league="Standard", currency_rates=fixed_rates)
    assert zero_lst is not None and zero_lst.gem_sockets == 0
    assert five_lst is not None and five_lst.gem_sockets == 5

    rep_lst = curate_value_picks(
        listings=[zero_lst, five_lst],
        category="gem.activegem",
        base_query=link_q,
        currency_rates=fixed_rates,
    )
    assert [p.listing_id for p in rep_lst.top_picks] == ["gem_five_socks"]


def test_weighted_sum_bounds_enforced_post_fetch_raw_and_listing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`max_weight=100` rejects a +150 Life ring on both raw-entry and listing-only paths."""
    from poe2brain.trade.link_builder import build_trade_link

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    set_game_realm(GameRealm.INTERNATIONAL)
    fixed_rates = {"exalted": 1.0, "divine": 100.0}

    over_life = _raw_listing(
        "ring_150_life",
        price=10.0,
        seller="OverLife",
        rarity="Rare",
        name="Titan Band",
        base_type="Ruby Ring",
        explicit_mods=["+150 to maximum Life"],
    )
    ok_life = _raw_listing(
        "ring_80_life",
        price=12.0,
        seller="OkLife",
        rarity="Rare",
        name="Modest Band",
        base_type="Ruby Ring",
        explicit_mods=["+80 to maximum Life"],
    )

    client = Trade2Client(cache_dir=tmp_path / "client")
    monkeypatch.setattr(client, "_resolve_currency_rates", lambda _lg: (fixed_rates, 100.0))
    monkeypatch.setattr(
        client,
        "search",
        lambda *_a, **_kw: TradeSearchResponse(
            id="q_wb",
            result=["ring_150_life", "ring_80_life"],
            total=2,
            league="Standard",
            trade_url="https://www.pathofexile.com/trade2/search/poe2/Standard/q_wb",
        ),
    )
    monkeypatch.setattr(client, "fetch", lambda ids, **_kw: [over_life, ok_life] if ids else [])

    rep_live = search_and_curate_picks(
        category="ring",
        weighted_stats={"life": 1.0},
        max_weight=100.0,
        max_price="30ex",
        trade2_client=client,
    )
    assert [p.listing_id for p in rep_live.top_picks] == ["ring_80_life"]

    # Listing-only path with the same bounded base_query
    q_payload = build_trade_link(
        category="ring",
        weighted_stats={"life": 1.0},
        max_weight=100.0,
        max_price="30ex",
        live=False,
    ).trade2_query
    lst_over = client.parse_listing(over_life, league="Standard", currency_rates=fixed_rates)
    lst_ok = client.parse_listing(ok_life, league="Standard", currency_rates=fixed_rates)
    assert lst_over is not None and lst_ok is not None
    rep_lst = curate_value_picks(
        listings=[lst_over, lst_ok],
        category="ring",
        stat_weights={"life": 1.0},
        base_query=q_payload,
        currency_rates=fixed_rates,
    )
    assert [p.listing_id for p in rep_lst.top_picks] == ["ring_80_life"]


def test_pass1_fetched_rows_retained_when_tail_fetch_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When Pass 2 and tail fetch fail after Pass 1 already prefetched rows, curate those rows."""
    from poe2brain.http import TradeRateLimited

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    set_game_realm(GameRealm.INTERNATIONAL)

    row_1 = _raw_listing("p1_a", price=10.0, seller="S1", explicit_mods=["+90 to maximum Life"])
    row_2 = _raw_listing("p1_b", price=15.0, seller="S2", explicit_mods=["+95 to maximum Life"])

    client = Trade2Client(cache_dir=tmp_path / "client")
    monkeypatch.setattr(client, "_resolve_currency_rates", lambda _lg: ({"exalted": 1.0}, 100.0))

    search_n = 0

    def _search_fn(*_a: Any, **_kw: Any) -> TradeSearchResponse:
        nonlocal search_n
        search_n += 1
        if search_n == 2:
            raise TradeRateLimited(30.0)
        return TradeSearchResponse(
            id="q_p1_keep",
            result=["p1_a", "p1_b", "p1_c", "p1_d"],
            total=4,
            league="Standard",
            trade_url="https://www.pathofexile.com/trade2/search/poe2/Standard/q_p1_keep",
        )

    fetch_n = 0

    def _fetch_fn(ids: list[str], **_kw: Any) -> list[dict[str, Any]]:
        nonlocal fetch_n
        fetch_n += 1
        if fetch_n == 1:
            return [row_1, row_2]
        raise TradeRateLimited(45.0)

    monkeypatch.setattr(client, "search", _search_fn)
    monkeypatch.setattr(client, "fetch", _fetch_fn)

    rep = search_and_curate_picks(
        category="ring",
        weighted_stats={"life": 1.0},
        sample_limit=4,
        top_k=2,
        trade2_client=client,
    )
    assert len(rep.top_picks) == 2
    assert {p.listing_id for p in rep.top_picks} == {"p1_a", "p1_b"}
    assert rep.retry_after_seconds == 45
    assert any("already-fetched Pass 1" in w for w in rep.warnings)


def test_offline_shopping_list_status_online_and_onlineleague_rejection(
    tmp_path: Path,
) -> None:
    """Offline `status='online'` filters offline sellers; `onlineleague` is rejected offline."""
    fixed_rates = {"exalted": 1.0, "divine": 100.0}
    offline_row = _raw_listing(
        "seller_offline",
        price=5.0,
        seller="OfflineGuy",
        fee=None,
        whisper="@OfflineGuy hi",
        explicit_mods=["+110 to maximum Life"],
    )
    offline_row["listing"]["account"]["online"] = None
    online_row = _raw_listing(
        "seller_online",
        price=15.0,
        seller="OnlineGuy",
        fee=None,
        whisper="@OnlineGuy hi",
        explicit_mods=["+85 to maximum Life"],
    )

    # Raw-entry path
    shop_raw = curate_shopping_list(
        [{"slot": "Ring 1", "status": "online", "raw_entries": [offline_row, online_row]}],
        currency_rates=fixed_rates,
    )
    assert [p.listing_id for p in shop_raw.slots[0].top_picks] == ["seller_online"]

    # Listing-only path
    client = Trade2Client(cache_dir=tmp_path / "client")
    lst_off = client.parse_listing(offline_row, league="Standard", currency_rates=fixed_rates)
    lst_on = client.parse_listing(online_row, league="Standard", currency_rates=fixed_rates)
    assert lst_off is not None and lst_off.online is False
    assert lst_on is not None and lst_on.online is True
    shop_lst = curate_shopping_list(
        [{"slot": "Ring 1", "status": "online", "listings": [lst_off, lst_on]}],
        currency_rates=fixed_rates,
    )
    assert [p.listing_id for p in shop_lst.slots[0].top_picks] == ["seller_online"]

    # Unverifiable `onlineleague` status must raise on offline supplied data
    with pytest.raises(ValueError, match="onlineleague"):
        curate_shopping_list(
            [{"slot": "Ring 1", "status": "onlineleague", "raw_entries": [online_row]}],
            currency_rates=fixed_rates,
        )


def test_shopping_list_mixed_currency_bounds_and_offline_raw_entries_no_economy_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`min_price='2d', max_price=5` shares Divine; offline raw_entries never hit EconomyService."""
    from poe2brain.mcp.trade_tools import execute_trade_link
    from poe2brain.trade.economy import EconomyService

    def _forbid_convert(*_a: Any, **_kw: Any) -> float:
        raise AssertionError("EconomyService.convert_to_exalted must not run during offline parse")

    monkeypatch.setattr(EconomyService, "convert_to_exalted", _forbid_convert)

    fixed_rates = {"exalted": 1.0, "divine": 100.0}
    wisdom_row = _raw_listing(
        "wisdom_priced",
        price=10.0,
        currency="wisdom",
        seller="WisdomGuy",
        explicit_mods=["+100 to maximum Life"],
    )
    div3_row = _raw_listing(
        "div_3",
        price=3.0,
        currency="divine",
        seller="DivGuy",
        explicit_mods=["+90 to maximum Life"],
    )
    div1_row = _raw_listing(
        "div_1",
        price=1.0,
        currency="divine",
        seller="CheapGuy",
        explicit_mods=["+90 to maximum Life"],
    )

    shop = curate_shopping_list(
        [
            {
                "slot": "Ring 1",
                "min_price": "2d",
                "max_price": 5,
                "raw_entries": [wisdom_row, div1_row, div3_row],
            }
        ],
        currency_rates=fixed_rates,
    )
    assert shop.slots[0].budget_ex == pytest.approx(500.0)
    assert [p.listing_id for p in shop.slots[0].top_picks] == ["div_3"]

    # Also verify via execute_trade_link(shopping_list=..., live=False)
    out = execute_trade_link(
        shopping_list=[
            {
                "slot": "Ring 1",
                "min_price": "2d",
                "max_price": 5,
                "raw_entries": [wisdom_row, div3_row],
            }
        ],
        live=False,
    )
    assert [p["listing_id"] for p in out["slots"][0]["top_picks"]] == ["div_3"]


def test_shopping_list_global_distinct_assignment_preserves_single_option_sibling() -> None:
    """Ring 1 ranks [A(20), B(10)] and Ring 2 has only [A(20)] -> Ring 1=B, Ring 2=A (30 Ex)."""
    fixed_rates = {"exalted": 1.0, "divine": 100.0}
    ring_a = _raw_listing(
        "ring_A",
        price=20.0,
        seller="SellerA",
        explicit_mods=[
            "+120 to maximum Life",
            "+48% to Fire Resistance",
            "+45% to Cold Resistance",
        ],
    )
    ring_b = _raw_listing(
        "ring_B",
        price=10.0,
        seller="SellerB",
        explicit_mods=["+75 to maximum Life", "+30% to Fire Resistance"],
    )

    shop = curate_shopping_list(
        [
            {
                "slot": "Ring 1",
                "weighted_stats": {"life": 2.0, "total res": 2.0},
                "raw_entries": [ring_a, ring_b],
            },
            {
                "slot": "Ring 2",
                "weighted_stats": {"life": 2.0, "total res": 2.0},
                "raw_entries": [ring_a],
            },
        ],
        top_k=2,
        currency_rates=fixed_rates,
    )
    assert shop.slots[0].top_picks[0].listing_id == "ring_B"
    assert shop.slots[1].top_picks[0].listing_id == "ring_A"
    assert shop.estimated_best_bundle_ex == pytest.approx(30.0)
    assert shop.estimated_budget_bundle_ex == pytest.approx(30.0)


def test_default_pob_objective_balanced_for_armour_and_cli_mcp_flag_forwarding(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Armour defaults to balanced (+EHP kept); CLI/MCP expose --pob-objective and --slot."""
    from poe2brain.trade import value_picks as vp

    chests = [
        _raw_listing(
            "high_ev_ehp_chest",
            price=25.0,
            base_type="Sleek Jacket",
            properties=[{"name": "Evasion Rating", "values": [["2150", 1]]}],
            explicit_mods=[
                "+130 to maximum Life",
                "+42% to Fire Resistance",
                "+40% to Cold Resistance",
            ],
        ),
        _raw_listing(
            "tiny_dex_dps_chest",
            price=25.0,
            base_type="Sleek Jacket",
            properties=[{"name": "Evasion Rating", "values": [["380", 1]]}],
            explicit_mods=["+12 to Dexterity"],
        ),
    ]
    mock_pob = {
        "high_ev_ehp_chest": {
            "id": "high_ev_ehp_chest",
            "ok": True,
            "pctChange": {"EffectiveDPS": 0.0, "TotalEHP": 35.0},
            "delta": {"EffectiveDPS": 0.0, "TotalEHP": 6500.0},
            "warnings": [],
        },
        "tiny_dex_dps_chest": {
            "id": "tiny_dex_dps_chest",
            "ok": True,
            "pctChange": {"EffectiveDPS": 0.2, "TotalEHP": -10.0},
            "delta": {"EffectiveDPS": 400.0, "TotalEHP": -1800.0},
            "warnings": [],
        },
    }

    # Default on Body Armour resolves to 'balanced': +35% EHP (+21% balanced) wins, not dropped!
    rep_bal = curate_value_picks(
        raw_entries=chests,
        slot="Body Armour",
        category="armour.chest",
        currency_rates={"exalted": 1.0, "divine": 100.0},
        pob_eval_fn=lambda _items: mock_pob,
        top_k=2,
    )
    assert rep_bal.market_summary.pob_objective == "balanced"
    assert [p.listing_id for p in rep_bal.top_picks] == ["high_ev_ehp_chest"]
    assert rep_bal.top_picks[0].pob_gain_pct == pytest.approx(21.0)
    assert rep_bal.top_picks[0].ehp_gain_pct == pytest.approx(35.0)

    # Explicit FullDPS override is respected
    rep_dps = curate_value_picks(
        raw_entries=chests,
        slot="Body Armour",
        category="armour.chest",
        pob_objective="FullDPS",
        currency_rates={"exalted": 1.0, "divine": 100.0},
        pob_eval_fn=lambda _items: mock_pob,
        top_k=2,
    )
    assert rep_dps.market_summary.pob_objective == "FullDPS"
    assert [p.listing_id for p in rep_dps.top_picks] == ["tiny_dex_dps_chest"]

    # Explicit TotalEHP override is respected
    rep_ehp = curate_value_picks(
        raw_entries=chests,
        slot="Body Armour",
        category="armour.chest",
        pob_objective="TotalEHP",
        currency_rates={"exalted": 1.0, "divine": 100.0},
        pob_eval_fn=lambda _items: mock_pob,
        top_k=2,
    )
    assert rep_ehp.market_summary.pob_objective == "TotalEHP"
    assert rep_ehp.top_picks[0].listing_id == "high_ev_ehp_chest"
    assert rep_ehp.top_picks[0].pob_gain_pct == pytest.approx(35.0)

    # Verify CLI `poe2 trade picks` and MCP `poe2_trade_link` forward --slot & --pob-objective
    captured: list[dict[str, Any]] = []
    orig_search = vp.search_and_curate_picks

    def _spy_search(*args: Any, **kwargs: Any) -> Any:
        captured.append({"slot": kwargs.get("slot"), "pob_objective": kwargs.get("pob_objective")})
        return curate_value_picks(
            raw_entries=chests,
            slot=kwargs.get("slot"),
            category=kwargs.get("category"),
            pob_objective=kwargs.get("pob_objective"),
            currency_rates={"exalted": 1.0, "divine": 100.0},
            pob_eval_fn=lambda _items: mock_pob,
            top_k=kwargs.get("top_k", 3),
        )

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    set_game_realm(GameRealm.INTERNATIONAL)
    monkeypatch.setattr(vp, "search_and_curate_picks", _spy_search)
    monkeypatch.setattr(common, "get_trade2_client", lambda: _mock_trade2_client(chests))

    cli_res = CliRunner().invoke(
        app,
        [
            "trade",
            "picks",
            "--category",
            "chest",
            "--slot",
            "Body Armour",
            "--pob-objective",
            "TotalEHP",
            "--json",
        ],
    )
    assert cli_res.exit_code == 0, cli_res.output
    cli_data = json.loads(cli_res.stdout)
    assert cli_data["market_summary"]["pob_objective"] == "TotalEHP"
    assert cli_data["top_picks"][0]["listing_id"] == "high_ev_ehp_chest"

    mcp_res = core_tools.poe2_trade_link(
        curate=True,
        category="armour.chest",
        slot="Body Armour",
        pob_objective="balanced",
        top_k=2,
    )
    assert mcp_res["market_summary"]["pob_objective"] == "balanced"
    assert captured == [
        {"slot": "Body Armour", "pob_objective": "TotalEHP"},
        {"slot": "Body Armour", "pob_objective": "balanced"},
    ]
    monkeypatch.setattr(vp, "search_and_curate_picks", orig_search)

    # Verify poe2_find_upgrades defaults objective to balanced for armour and FullDPS for Weapon 1
    assert vp.resolve_pob_objective(None, slot="Body Armour") == "balanced"
    assert vp.resolve_pob_objective(None, slot="Helmet") == "balanced"
    assert vp.resolve_pob_objective(None, slot="Ring 1") == "balanced"
    assert vp.resolve_pob_objective(None, slot="Weapon 1") == "FullDPS"
    assert vp.resolve_pob_objective(None, slot="Weapon 1 Swap") == "FullDPS"
    assert vp.resolve_pob_objective("FullDPS", slot="Body Armour") == "FullDPS"


def test_weapon_set_ii_swap_slot_wiring_across_build_search_and_shopping_list(
    monkeypatch: pytest.MonkeyPatch,
    shared_pob_service: Any,
) -> None:
    """Weapon 1/2 Swap wire through item_parser, build_search, shopping_list, and PoB2."""
    from types import SimpleNamespace

    from poe2brain.models.builds import SlotStatWeights, StatWeightEntry
    from poe2brain.trade import build_search
    from poe2brain.trade.ee2_bundle import get_default_bundle
    from poe2brain.trade.item_parser import resolve_slot_or_category

    assert resolve_slot_or_category("Weapon 1 Swap") == "weapon"
    assert resolve_slot_or_category("Weapon 2 Swap") == "armour"
    assert resolve_slot_or_category("Jewel 26725") == "jewel"

    # 1. build_preferences honors explicit Weapon 1 Swap & Weapon 2 Swap
    mock_svc_cls = MagicMock()
    svc = mock_svc_cls.return_value.__enter__.return_value
    svc.load_build.return_value = SimpleNamespace(level=86, main_skill="Galvanic Shards")
    svc.inspect_build.return_value = {
        "raw_pob_stats": {
            "Str": 100,
            "Dex": 180,
            "Int": 80,
            "MainHitDamageType": "Lightning",
            "CalculatedWeaponSet": 1,
        },
        "items": [],
        "tree": {},
        "skills": {
            "socketGroups": [
                {"weaponSet2": False, "gems": [{"name": "Spark"}]},
                {"weaponSet1": False, "gems": [{"name": "Contagion"}]},
            ]
        },
    }
    svc.compute_slot_trade_weights.return_value = SlotStatWeights(
        equipment_slot="Weapon 1 Swap",
        equipped_physical_dps=210.0,
        equipped_elemental_dps=340.0,
        equipped_total_dps=550.0,
        weights=[
            StatWeightEntry(
                stat_id="explicit.stat_1754445556",
                stat_label="Adds # to # Lightning damage to Attacks",
                weight=2.0,
            )
        ],
    )
    monkeypatch.setattr(build_search, "BuildService", mock_svc_cls)
    prefs = build_search.build_preferences(
        "fake.xml", "weapon.crossbow", get_default_bundle(), slot="Weapon 1 Swap"
    )
    svc.compute_slot_trade_weights.assert_called_with("Weapon 1 Swap", metric="balanced")
    assert prefs["slot"] == "Weapon 1 Swap"
    assert prefs["semantic_profile"]["main_skills"] == ["Contagion"]
    assert prefs["min_dps"] == pytest.approx(550.0)

    # 2. curate_shopping_list preserves Weapon 1 Swap / Weapon 2 Swap targetSlot for PoB2 eval
    seen_targets: list[str | None] = []

    def _capture_pob(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        for it in items:
            seen_targets.append(it.get("targetSlot"))
        return {
            it["id"]: {
                "id": it["id"],
                "ok": True,
                "pctChange": {"EffectiveDPS": 12.5, "TotalEHP": 1.0},
                "delta": {"EffectiveDPS": 5000.0, "TotalEHP": 200.0},
                "warnings": [],
            }
            for it in items
        }

    xbow_row = _raw_listing(
        "swap_xbow_1",
        price=35.0,
        base_type="Dyad Crossbow",
        extended={"pdps": 280.0, "edps": 260.0, "dps": 540.0},
        explicit_mods=["Adds 40 to 120 Lightning Damage"],
    )
    quiver_row = _raw_listing(
        "swap_quiver_1",
        price=20.0,
        base_type="Volant Quiver",
        explicit_mods=["+2 to Level of all Projectile Skills", "12% increased Attack Speed"],
    )
    shop = curate_shopping_list(
        [
            {
                "slot": "Weapon 1 Swap",
                "category": "weapon.crossbow",
                "raw_entries": [xbow_row],
                "pob_eval_fn": _capture_pob,
            },
            {
                "slot": "Weapon 2 Swap",
                "category": "armour.quiver",
                "raw_entries": [quiver_row],
                "pob_eval_fn": _capture_pob,
            },
        ],
        currency_rates={"exalted": 1.0, "divine": 100.0},
    )
    assert seen_targets == ["Weapon 1 Swap", "Weapon 2 Swap"]
    assert shop.slots[0].top_picks[0].listing_id == "swap_xbow_1"
    assert shop.slots[1].top_picks[0].listing_id == "swap_quiver_1"

    # 3. Real PoB2 evaluation on Weapon 1 Swap succeeds end-to-end
    shared_pob_service.create_character("Mercenary", "Witchhunter", level=80, slot="vp_swap")
    shared_pob_service.set_gem_links(["Galvanic Shards 20/20"], set_main=True, slot="vp_swap")
    shared_pob_service.equip_item(
        "Rarity: NORMAL\nStarter\nMakeshift Crossbow\nImplicits: 0",
        target_slot="Weapon 1 Swap",
        slot="vp_swap",
    )
    swap_xml = shared_pob_service.export_build(slot="vp_swap", fmt="xml")
    real_xbow_weak = _raw_listing(
        "real_xbow_weak",
        price=10.0,
        base_type="Makeshift Crossbow",
        req_level=1,
        explicit_mods=["25% increased Physical Damage"],
    )
    real_xbow_strong = _raw_listing(
        "real_xbow_strong",
        price=20.0,
        base_type="Makeshift Crossbow",
        req_level=1,
        explicit_mods=[
            "150% increased Physical Damage",
            "Adds 35 to 110 Lightning Damage",
            "20% increased Attack Speed",
        ],
    )
    swap_rep = curate_value_picks(
        raw_entries=[real_xbow_weak, real_xbow_strong],
        slot="Weapon 1 Swap",
        category="weapon.crossbow",
        build_xml=swap_xml,
        build_service=shared_pob_service,
        currency_rates={"exalted": 1.0, "divine": 100.0},
        top_k=2,
    )
    assert swap_rep.market_summary.pob_objective == "FullDPS"
    assert swap_rep.top_picks[0].listing_id == "real_xbow_strong"
    assert swap_rep.top_picks[0].pob_gain_pct is not None and swap_rep.top_picks[0].pob_gain_pct > 0


def test_from_build_jewel_no_crash_and_rare_jewel_dead_mod_filtering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """from_build handles category='jewel' cleanly and dead-mod rare jewels are demoted."""
    from types import SimpleNamespace

    from poe2brain.models.builds import SlotStatWeights, StatWeightEntry
    from poe2brain.trade import build_search
    from poe2brain.trade.link_builder import build_trade_link
    from poe2brain.trade.ranking import default_slot_stat_weights

    # 1a. from_build with category='jewel' auto-resolves allocated Jewel <nodeId> socket
    mock_svc_cls = MagicMock()
    svc = mock_svc_cls.return_value.__enter__.return_value
    svc.load_build.return_value = SimpleNamespace(level=88, main_skill="Poisonburst Arrow")
    svc.inspect_build.return_value = {
        "raw_pob_stats": {
            "Str": 80,
            "Dex": 210,
            "Int": 60,
            "MainHitDamageType": "Chaos",
            "CritChance": 5.0,
        },
        "items": [{"slot": "Weapon 1", "type": "Bow", "baseName": "Gemini Bow"}],
        "tree": {"allocatedJewelSocketIds": [26725]},
    }
    svc.compute_slot_trade_weights.return_value = SlotStatWeights(
        equipment_slot="Jewel 26725",
        weights=[
            StatWeightEntry(
                stat_id="explicit.stat_2843214518",
                stat_label="#% increased Attack Damage",
                weight=2.0,
            ),
            StatWeightEntry(
                stat_id="explicit.stat_681332047",
                stat_label="#% increased Attack Speed",
                weight=4.0,
            ),
        ],
    )
    monkeypatch.setattr(build_search, "BuildService", mock_svc_cls)
    j_link = build_trade_link(category="jewel", from_build="pf.xml", max_price="50ex", live=False)
    svc.compute_slot_trade_weights.assert_called_with("Jewel 26725", metric="balanced")
    assert j_link.build_context is not None
    assert j_link.build_context["slot"] == "Jewel 26725"
    assert j_link.build_context["max_level"] is None
    assert "req_filters" not in j_link.trade2_query["query"]["filters"]

    # 1b. from_build with category='jewel' and NO allocated jewel sockets gracefully falls back
    svc.inspect_build.return_value = {
        "raw_pob_stats": {
            "Str": 60,
            "Dex": 160,
            "Int": 50,
            "MainHitDamageType": "Chaos",
            "CritChance": 5.0,
        },
        "items": [{"slot": "Weapon 1", "type": "Bow", "baseName": "Gemini Bow"}],
        "tree": {"allocatedJewelSocketIds": []},
    }
    j_link_nosock = build_trade_link(
        category="jewel", from_build="pf.xml", max_price="50ex", live=False
    )
    assert j_link_nosock.build_context is not None
    assert j_link_nosock.build_context["weights"]

    # 1c. Non-build jewel Pass-2 default weights are non-empty (no ilvl:desc fallback)
    assert default_slot_stat_weights("jewel")
    j_nobuild = build_trade_link(category="jewel", max_price="40ex", live=False)
    assert j_nobuild.trade2_query["sort"] == {"statgroup.0": "desc"}

    # 2a. Weighted rare jewel scoring penalizes off-archetype (spell/minion/crit/off-weapon) mods
    live_4mod = _raw_listing(
        "live_4mod_emerald",
        price=20.0,
        base_type="Emerald",
        name="Viper Eye",
        explicit_mods=[
            "12% increased Attack Damage",
            "6% increased Attack Speed",
            "12% increased Projectile Damage",
            "12% increased Evasion Rating",
        ],
    )
    dead_3line = _raw_listing(
        "dead_3line_emerald",
        price=15.0,
        base_type="Emerald",
        name="Franken Shard",
        explicit_mods=[
            "16% increased Attack Damage",
            "16% increased Spell Damage",
            "16% increased Damage with Minions",
            "20% increased Critical Damage Bonus",
        ],
    )
    w_rep = curate_value_picks(
        raw_entries=[dead_3line, live_4mod],
        category="jewel",
        stat_weights={
            "explicit.stat_2843214518": 2.0,  # Attack Damage
            "explicit.stat_681332047": 3.5,  # Attack Speed
            "explicit.stat_1839076647": 1.8,  # Projectile Damage
            "explicit.stat_2106365538": 1.2,  # Evasion Rating
        },
        build_archetype={
            "combat_family": "attack",
            "weapon_classes": ["bow"],
            "uses_crit": False,
        },
        currency_rates={"exalted": 1.0, "divine": 100.0},
        top_k=2,
    )
    assert w_rep.top_picks[0].listing_id == "live_4mod_emerald"
    assert w_rep.top_picks[0].stat_score > w_rep.top_picks[1].stat_score

    # 2b. Unweighted rare jewel coherence demotes Frankenstein mixed-archetype jewels
    franken_unweighted = _raw_listing(
        "franken_mixed",
        price=15.0,
        base_type="Emerald",
        name="Chaos Soup",
        explicit_mods=[
            "16% increased Spell Damage",
            "16% increased Minion Damage",
            "14% increased Crossbow Reload Speed",
            "18% increased Armour",
        ],
    )
    coherent_unweighted = _raw_listing(
        "coherent_bow",
        price=15.0,
        base_type="Emerald",
        name="Hunter Prism",
        explicit_mods=[
            "12% increased Damage with Bows",
            "6% increased Attack Speed",
            "12% increased Projectile Damage",
            "12% increased Evasion Rating",
        ],
    )
    u_rep = curate_value_picks(
        raw_entries=[franken_unweighted, coherent_unweighted],
        category="jewel",
        currency_rates={"exalted": 1.0, "divine": 100.0},
        top_k=2,
    )
    assert u_rep.top_picks[0].listing_id == "coherent_bow"
    assert u_rep.top_picks[0].stat_score > u_rep.top_picks[1].stat_score + 20.0


def test_non_build_slot_defaults_and_non_physical_from_build_weapon_dps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Body Armour EV/AR/ES & Glove/Ring offense defaults + Ele/Hybrid from_build min_dps."""
    from types import SimpleNamespace

    from poe2brain.models.builds import SlotStatWeights, StatWeightEntry
    from poe2brain.trade import build_search
    from poe2brain.trade.link_builder import build_trade_link
    from poe2brain.trade.ranking import default_slot_stat_weights

    # 1. Non-build slot defaults: Body Armour EV/AR/ES + Gloves/Rings offense
    chest_w = default_slot_stat_weights("armour.chest")
    assert chest_w.get("explicit.stat_53045048", 0) > 0  # Flat Local Evasion
    assert chest_w.get("explicit.stat_124859000", 0) > 0  # % Local Evasion
    assert chest_w.get("explicit.stat_3484657501", 0) > 0  # Flat Local Armour
    assert chest_w.get("explicit.stat_4052037485", 0) > 0  # Flat Local ES

    gloves_w = default_slot_stat_weights("armour.gloves")
    for tid in (
        "explicit.stat_3032590688",  # Flat Phys
        "explicit.stat_1573130764",  # Flat Fire
        "explicit.stat_4067062424",  # Flat Cold
        "explicit.stat_1754445556",  # Flat Light
        "explicit.stat_681332047",  # Attack Speed
    ):
        assert gloves_w.get(tid, 0) > 0

    ring_w = default_slot_stat_weights("accessory.ring")
    for tid in (
        "explicit.stat_3032590688",  # Flat Phys
        "explicit.stat_1573130764",  # Flat Fire
        "explicit.stat_4067062424",  # Flat Cold
        "explicit.stat_1754445556",  # Flat Light
        "explicit.stat_681332047",  # Attack Speed
        "explicit.stat_387439868",  # % Ele Damage with Attacks
        "explicit.stat_3962278098",  # % Fire Damage
        "explicit.stat_2974417149",  # % Spell Damage
    ):
        assert ring_w.get(tid, 0) > 0

    # 2. General Body Armour curation rewards high panel Evasion strongly
    low_ev_chest = _raw_listing(
        "low_ev_chest",
        price=20.0,
        base_type="Sleek Jacket",
        properties=[{"name": "Evasion Rating", "values": [["320", 1]]}],
        explicit_mods=[
            "+65 to maximum Life",
            "+25% to Fire Resistance",
            "15% increased Light Radius",
        ],
    )
    high_ev_chest = _raw_listing(
        "high_ev_chest",
        price=20.0,
        base_type="Sleek Jacket",
        properties=[{"name": "Evasion Rating", "values": [["2200", 1]]}],
        explicit_mods=["+65 to maximum Life", "+25% to Fire Resistance"],
    )
    chest_rep = curate_value_picks(
        raw_entries=[low_ev_chest, high_ev_chest],
        category="armour.chest",
        currency_rates={"exalted": 1.0, "divine": 100.0},
        top_k=2,
    )
    assert chest_rep.top_picks[0].listing_id == "high_ev_chest"
    assert chest_rep.top_picks[0].evasion == 2200

    # 3. from_build sets min_dps (and dps:desc sort) for Elemental/Fire/Hybrid weapons
    mock_svc_cls = MagicMock()
    svc = mock_svc_cls.return_value.__enter__.return_value
    svc.load_build.return_value = SimpleNamespace(level=85, main_skill="Explosive Shot")
    svc.inspect_build.return_value = {
        "raw_pob_stats": {"Str": 110, "Dex": 160, "Int": 70, "MainHitDamageType": "Fire"},
        "items": [],
        "tree": {},
    }
    svc.compute_slot_trade_weights.return_value = SlotStatWeights(
        equipment_slot="Weapon 1",
        equipped_physical_dps=180.0,
        equipped_elemental_dps=340.0,
        equipped_total_dps=520.0,
        weights=[
            StatWeightEntry(
                stat_id="explicit.stat_1573130764",
                stat_label="Adds # to # Fire damage to Attacks",
                weight=2.5,
            )
        ],
    )
    monkeypatch.setattr(build_search, "BuildService", mock_svc_cls)
    ele_xbow = build_trade_link(
        category="crossbow", from_build="fire_xbow.xml", max_price="80ex", live=False
    )
    eq_filters = ele_xbow.trade2_query["query"]["filters"]["equipment_filters"]["filters"]
    assert eq_filters["dps"] == {"min": 520.0}
    assert "pdps" not in eq_filters


def test_listings_path_preserves_weapon_dps_and_armour_defences() -> None:
    """`listings=` curation preserves panel DPS & Armour/EV/ES identically to `raw_entries=`."""
    from poe2brain.models.common import SaleType
    from poe2brain.models.trade import TradeListing

    xbow_weak = _raw_listing(
        "xbow_weak",
        price=20.0,
        base_type="Dyad Crossbow",
        extended={"pdps": 180.0, "edps": 120.0, "dps": 300.0},
        properties=[{"name": "Attacks per Second", "values": [["1.45", 0]]}],
        explicit_mods=["Adds 20 to 60 Fire Damage"],
    )
    xbow_strong = _raw_listing(
        "xbow_strong",
        price=25.0,
        base_type="Dyad Crossbow",
        extended={"pdps": 320.0, "edps": 280.0, "dps": 600.0},
        properties=[{"name": "Attacks per Second", "values": [["1.65", 1]]}],
        explicit_mods=["Adds 60 to 140 Fire Damage"],
    )
    parser = Trade2Client(http_client=Mock(), economy=Mock())
    rates = {"exalted": 1.0, "divine": 100.0}
    parsed_listings = [
        lst
        for row in (xbow_weak, xbow_strong)
        if (lst := parser.parse_listing(row, league="Standard", currency_rates=rates)) is not None
    ]
    assert len(parsed_listings) == 2
    assert parsed_listings[1].total_dps == pytest.approx(600.0)
    assert parsed_listings[1].physical_dps == pytest.approx(320.0)
    assert parsed_listings[1].elemental_dps == pytest.approx(280.0)

    rep_raw = curate_value_picks(
        raw_entries=[xbow_weak, xbow_strong],
        category="weapon.crossbow",
        stat_weights={"dps": 1.0},
        currency_rates=rates,
        top_k=2,
    )
    rep_lst = curate_value_picks(
        listings=parsed_listings,
        category="weapon.crossbow",
        stat_weights={"dps": 1.0},
        currency_rates=rates,
        top_k=2,
    )
    assert rep_raw.top_picks[0].listing_id == "xbow_strong"
    assert rep_lst.top_picks[0].listing_id == "xbow_strong"
    assert rep_lst.top_picks[0].total_dps == pytest.approx(600.0)
    assert rep_lst.top_picks[0].physical_dps == pytest.approx(320.0)
    assert rep_lst.top_picks[0].elemental_dps == pytest.approx(280.0)
    assert rep_lst.top_picks[0].raw_weighted_sum == pytest.approx(
        rep_raw.top_picks[0].raw_weighted_sum
    )

    # Armour panel defences preserved both via Trade2Client.parse_listing and PoB2 text headers
    chest_raw = _raw_listing(
        "ev_chest_raw",
        price=30.0,
        base_type="Sleek Jacket",
        properties=[
            {"name": "Armour", "values": [["420", 1]]},
            {"name": "Evasion Rating", "values": [["1950", 1]]},
            {"name": "Energy Shield", "values": [["180", 1]]},
        ],
        explicit_mods=["+110 to maximum Life"],
    )
    chest_lst = parser.parse_listing(chest_raw, league="Standard", currency_rates=rates)
    assert chest_lst is not None
    assert chest_lst.armour == 420 and chest_lst.evasion == 1950 and chest_lst.energy_shield == 180

    text_only_chest = TradeListing(
        listing_id="ev_chest_text",
        item_name="Phantom Shroud",
        base_type="Sleek Jacket",
        price_amount=30.0,
        price_currency="exalted",
        price_exalted=30.0,
        sale_type=SaleType.SECURABLE,
        fee=150,
        account_name="TextSeller",
        pob_item_text=(
            "Rarity: RARE\nPhantom Shroud\nSleek Jacket\n"
            "Armour: 200\nEvasion Rating: 2400\nEnergy Shield: 120\n"
            "Implicits: 0\n+110 to maximum Life"
        ),
        mod_lines=["+110 to maximum Life"],
    )
    rep_chest = curate_value_picks(
        listings=[chest_lst, text_only_chest],
        category="armour.chest",
        stat_weights={"ev": 1.0},
        currency_rates=rates,
        top_k=2,
    )
    assert rep_chest.top_picks[0].listing_id == "ev_chest_text"
    assert rep_chest.top_picks[0].evasion == 2400
    assert rep_chest.top_picks[0].armour == 200
    assert rep_chest.top_picks[0].energy_shield == 120
    assert rep_chest.top_picks[1].evasion == 1950


def test_currency_rate_fallback_warning_snapshot_and_exchange_lookup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """search_and_curate_picks checks snapshot/exchange before fallback and emits warning."""
    from poe2brain.trade.trade2_client import ExchangeOffer, TradeExchangeResponse

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    set_game_realm(GameRealm.INTERNATIONAL)
    monkeypatch.delenv("POE2BRAIN_PRICE_SNAPSHOT", raising=False)

    div_row = _raw_listing(
        "div_ring_1",
        price=1.0,
        currency="divine",
        explicit_mods=["+100 to maximum Life", "+40% to Fire Resistance"],
    )

    # 1. Live economy fails + no snapshot/exchange -> explicit fallback warning & div_rate
    client_fb = _mock_trade2_client([div_row])
    client_fb._resolve_currency_rates = Mock(return_value=({"exalted": 1.0}, None))
    client_fb.exchange = Mock(side_effect=OSError("exchange offline"))
    rep_fb = search_and_curate_picks(
        category="accessory.ring",
        max_price="5div",
        trade2_client=client_fb,
        dual_pass=False,
    )
    assert rep_fb.market_summary.currency_rate_source == "fallback"
    assert rep_fb.market_summary.currency_rate_warning is not None
    assert "fell back to default currency ratios" in rep_fb.market_summary.currency_rate_warning
    assert any("fell back to default currency ratios" in w for w in rep_fb.warnings)
    assert rep_fb.market_summary.divine_exalted == pytest.approx(100.0)
    assert rep_fb.top_picks[0].price_ex == pytest.approx(100.0)
    assert rep_fb.top_picks[0].price_div == pytest.approx(1.0)

    # 2. Live economy fails, pinned snapshot gives 185 Ex/Div -> used without fallback warning
    snap_path = tmp_path / "snap.json"
    snap_path.write_text(
        json.dumps(
            {
                "updated_at": "2026-12-15T00:00:00Z",
                "rates": {"divine_exalted": 185.0, "chaos_exalted": 12.0},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("POE2BRAIN_PRICE_SNAPSHOT", str(snap_path))
    client_snap = _mock_trade2_client([div_row])
    client_snap._resolve_currency_rates = Mock(return_value=({"exalted": 1.0}, None))
    client_snap.exchange = Mock(
        side_effect=AssertionError("exchange should not run when snapshot hits")
    )
    rep_snap = search_and_curate_picks(
        category="accessory.ring",
        max_price="5div",
        trade2_client=client_snap,
        dual_pass=False,
    )
    assert rep_snap.market_summary.currency_rate_source == "pinned_snapshot:snap.json"
    assert rep_snap.market_summary.currency_rate_warning is None
    assert rep_snap.market_summary.divine_exalted == pytest.approx(185.0)
    assert rep_snap.top_picks[0].price_ex == pytest.approx(185.0)
    assert rep_snap.top_picks[0].price_div == pytest.approx(1.0)

    # 3. Live economy fails + no snapshot -> Trade2 /exchange probe resolves 210 Ex/Div cleanly
    monkeypatch.delenv("POE2BRAIN_PRICE_SNAPSHOT", raising=False)
    client_ex = _mock_trade2_client([div_row])
    client_ex._resolve_currency_rates = Mock(return_value=({"exalted": 1.0}, None))

    def _fake_exchange(*, have: str, want: str, league: str) -> TradeExchangeResponse:
        if want == "divine":
            return TradeExchangeResponse(
                id="ex_div",
                league=league,
                total=3,
                offers=[
                    ExchangeOffer(
                        listing_id=f"o{i}",
                        account_name=f"s{i}",
                        online=True,
                        have_currency="exalted",
                        have_amount=amt,
                        want_currency="divine",
                        want_amount=1.0,
                        stock=5,
                        have_per_want=amt,
                    )
                    for i, amt in enumerate((205.0, 210.0, 215.0))
                ],
            )
        return TradeExchangeResponse(id="ex_c", league=league, total=0, offers=[])

    client_ex.exchange = Mock(side_effect=_fake_exchange)
    rep_ex = search_and_curate_picks(
        category="accessory.ring",
        max_price="5div",
        trade2_client=client_ex,
        dual_pass=False,
    )
    assert rep_ex.market_summary.currency_rate_source == "trade2_exchange"
    assert rep_ex.market_summary.currency_rate_warning is None
    assert rep_ex.market_summary.divine_exalted == pytest.approx(210.0)
    assert rep_ex.top_picks[0].price_ex == pytest.approx(210.0)
    assert rep_ex.top_picks[0].price_div == pytest.approx(1.0)


def test_coderabbit_round1_archetype_and_target_weapon_set_damage_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inactive swap weapons are excluded from jewel archetype; Swap DPS reads target set dmg."""
    from types import SimpleNamespace

    from poe2brain.models.builds import SlotStatWeights, StatWeightEntry
    from poe2brain.trade import build_search
    from poe2brain.trade.ee2_bundle import get_default_bundle

    # 4939138537: Active bow build with inactive swap sceptre must stay 'attack', not 'spell'
    mock_svc_cls = MagicMock()
    svc = mock_svc_cls.return_value.__enter__.return_value
    svc.load_build.return_value = SimpleNamespace(level=88, main_skill="Lightning Arrow")
    svc.inspect_build.return_value = {
        "raw_pob_stats": {"Str": 60, "Dex": 200, "Int": 60, "MainHitDamageType": "Lightning"},
        "items": [
            {"slot": "Weapon 1", "type": "Bow", "baseName": "Gemini Bow", "active": True},
            {
                "slot": "Weapon 1 Swap",
                "type": "Sceptre",
                "baseName": "Rattling Sceptre",
                "active": False,
            },
        ],
        "tree": {"allocatedJewelSocketIds": []},
    }
    monkeypatch.setattr(build_search, "BuildService", mock_svc_cls)
    j_prefs = build_search.build_preferences("bow_swap.xml", "jewel", get_default_bundle())
    assert j_prefs["archetype"]["combat_family"] == "attack"
    assert j_prefs["archetype"]["weapon_classes"] == ["bow"]
    assert "explicit.stat_2843214518" in j_prefs["weights"]  # Attack Damage
    assert "explicit.stat_2974417149" not in j_prefs["weights"]  # Not Spell Damage

    # 4939138548: Set 1 Physical, targeting Fire weapon in Weapon 1 Swap -> emits min_dps & min_edps
    svc.inspect_build.return_value = {
        "raw_pob_stats": {"Str": 100, "Dex": 180, "Int": 80, "MainHitDamageType": "Physical"},
        "items": [
            {"slot": "Weapon 1", "type": "Bow", "baseName": "Gemini Bow", "active": True},
            {
                "slot": "Weapon 1 Swap",
                "type": "Crossbow",
                "baseName": "Dyad Crossbow",
                "active": False,
            },
        ],
        "tree": {},
    }
    svc.compute_slot_trade_weights.return_value = SlotStatWeights(
        equipment_slot="Weapon 1 Swap",
        equipped_physical_dps=100.0,
        equipped_elemental_dps=500.0,
        equipped_total_dps=600.0,
        main_hit_damage_type="Fire",
        weights=[
            StatWeightEntry(
                stat_id="explicit.stat_1573130764",
                stat_label="Adds # to # Fire damage to Attacks",
                weight=2.0,
            )
        ],
    )
    swap_prefs = build_search.build_preferences(
        "dual_set.xml", "weapon.crossbow", get_default_bundle(), slot="Weapon 1 Swap"
    )
    assert swap_prefs["damage_type"] == "Fire"
    assert swap_prefs["min_pdps"] is None
    assert swap_prefs["min_dps"] == pytest.approx(600.0)
    assert swap_prefs["min_edps"] == pytest.approx(500.0)

    # Also verify inactive swap fallback when main_hit_damage_type is omitted
    svc.compute_slot_trade_weights.return_value = SlotStatWeights(
        equipment_slot="Weapon 1 Swap",
        equipped_physical_dps=100.0,
        equipped_elemental_dps=500.0,
        equipped_total_dps=600.0,
        main_hit_damage_type=None,
        weights=[
            StatWeightEntry(
                stat_id="explicit.stat_1573130764",
                stat_label="Adds # to # Fire damage to Attacks",
                weight=2.0,
            )
        ],
    )
    swap_fb = build_search.build_preferences(
        "dual_set.xml", "weapon.crossbow", get_default_bundle(), slot="Weapon 1 Swap"
    )
    assert swap_fb["min_pdps"] is None
    assert swap_fb["min_dps"] == pytest.approx(600.0)
    assert swap_fb["min_edps"] == pytest.approx(500.0)


def test_coderabbit_round1_ranking_jewel_coherence_dps_parity_and_partial_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover ranking 3-count sort, jewel coherence, weapon DPS parity, and partial snapshot."""
    from poe2brain.models.common import SaleType
    from poe2brain.models.trade import TradeListing
    from poe2brain.trade.link_builder import build_trade_link
    from poe2brain.trade.ranking import budget_sort
    from poe2brain.trade.trade2_client import (
        ExchangeOffer,
        TradeExchangeResponse,
        parse_fetch_item,
    )

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    set_game_realm(GameRealm.INTERNATIONAL)

    # 4939138554: Jewel query with 3 count groups and no filter bounds sorts by price:asc
    q_3count: dict[str, Any] = {
        "filters": {
            "type_filters": {"filters": {"category": {"option": "jewel"}}},
            "trade_filters": {"filters": {"price": {"max": 50}}},
        },
        "stats": [
            {"type": "count", "value": {"min": 1}, "filters": [{"id": "explicit.stat_3372524247"}]},
            {"type": "count", "value": {"min": 1}, "filters": [{"id": "explicit.stat_4220027924"}]},
            {"type": "count", "value": {"min": 1}, "filters": [{"id": "explicit.stat_1671376347"}]},
        ],
    }
    assert budget_sort(q_3count, category="jewel") == {"price": "asc"}

    # 4939138564: Derive weapon DPS from properties when Trade2 omits extended DPS
    prop_only_xbow = _raw_listing(
        "prop_only_xbow",
        price=25.0,
        base_type="Dyad Crossbow",
        properties=[
            {"name": "Physical Damage", "values": [["100-200", 1]]},
            {"name": "Elemental Damage", "values": [["50-100", 4]]},
            {"name": "Attacks per Second", "values": [["2.00", 0]]},
        ],
    )
    parsed_prop = parse_fetch_item(prop_only_xbow["item"])
    assert parsed_prop.physical_dps == pytest.approx(300.0)
    assert parsed_prop.elemental_dps == pytest.approx(150.0)
    assert parsed_prop.total_dps == pytest.approx(450.0)
    parser = Trade2Client(http_client=Mock(), economy=Mock())
    rates = {"exalted": 1.0, "divine": 100.0}
    parsed_lst_prop = parser.parse_listing(prop_only_xbow, league="Standard", currency_rates=rates)
    assert parsed_lst_prop is not None
    assert parsed_lst_prop.physical_dps == pytest.approx(300.0)
    assert parsed_lst_prop.elemental_dps == pytest.approx(150.0)
    assert parsed_lst_prop.total_dps == pytest.approx(450.0)

    # 4939138605: extended={pdps:180, edps:120} (no dps) derives total_dps=300 on BOTH paths
    both_comp_row = _raw_listing(
        "both_comp_xbow",
        price=20.0,
        base_type="Dyad Crossbow",
        extended={"pdps": 180.0, "edps": 120.0},
    )
    both_comp_lst = parser.parse_listing(both_comp_row, league="Standard", currency_rates=rates)
    assert both_comp_lst is not None and both_comp_lst.total_dps == pytest.approx(300.0)
    rep_both_raw = curate_value_picks(
        raw_entries=[both_comp_row],
        category="weapon.crossbow",
        stat_weights={"dps": 1.0},
        currency_rates=rates,
    )
    rep_both_lst = curate_value_picks(
        listings=[both_comp_lst],
        category="weapon.crossbow",
        stat_weights={"dps": 1.0},
        currency_rates=rates,
    )
    assert rep_both_raw.top_picks[0].total_dps == pytest.approx(300.0)
    assert rep_both_lst.top_picks[0].total_dps == pytest.approx(300.0)
    assert rep_both_raw.top_picks[0].raw_weighted_sum == pytest.approx(300.0)
    assert rep_both_lst.top_picks[0].raw_weighted_sum == pytest.approx(300.0)

    # 4939138616: Missing DPS component is NOT treated as zero on either raw_entries or listings
    pdps_only_row = _raw_listing(
        "pdps_only_xbow",
        price=20.0,
        base_type="Dyad Crossbow",
        extended={"pdps": 100.0},
    )
    pdps_only_lst = parser.parse_listing(pdps_only_row, league="Standard", currency_rates=rates)
    assert pdps_only_lst is not None and pdps_only_lst.total_dps is None
    pdps_clip_lst = TradeListing(
        listing_id="pdps_clip",
        item_name="Test Bow",
        base_type="Gemini Bow",
        price_amount=20.0,
        price_currency="exalted",
        price_exalted=20.0,
        sale_type=SaleType.SECURABLE,
        fee=100,
        account_name="ClipSeller",
        physical_dps=100.0,
        pob_item_text="Rarity: Rare\nTest Bow\nGemini Bow\n--------\n+20 to Dexterity",
    )
    rep_pdps_raw = curate_value_picks(
        raw_entries=[pdps_only_row],
        category="weapon.crossbow",
        currency_rates=rates,
    )
    rep_pdps_lst = curate_value_picks(
        listings=[pdps_only_lst, pdps_clip_lst],
        category="weapon.crossbow",
        currency_rates=rates,
    )
    assert rep_pdps_raw.top_picks[0].total_dps is None
    assert all(p.total_dps is None for p in rep_pdps_lst.top_picks)

    # 4939138585: Automatically weighted jewel defaults still apply coherence checks
    auto_link = build_trade_link(category="jewel", max_price="40ex", live=False)
    mixed_atk_spell = _raw_listing(
        "mixed_atk_spell",
        price=20.0,
        base_type="Sapphire",
        name="Mixed Eye",
        explicit_mods=[
            "15% increased Attack Damage",
            "15% increased Spell Damage",
            "8% increased Attack Speed",
            "8% increased Cast Speed",
        ],
    )
    coherent_spell = _raw_listing(
        "coherent_spell",
        price=20.0,
        base_type="Sapphire",
        name="Pure Mind",
        explicit_mods=[
            "15% increased Spell Damage",
            "8% increased Cast Speed",
            "18% increased Critical Damage Bonus",
            "15% increased maximum Energy Shield",
        ],
    )
    rep_auto_j = curate_value_picks(
        raw_entries=[mixed_atk_spell, coherent_spell],
        category="jewel",
        base_query=auto_link.trade2_query,
        currency_rates=rates,
        top_k=2,
    )
    assert rep_auto_j.top_picks[0].listing_id == "coherent_spell"
    assert rep_auto_j.top_picks[0].raw_weighted_sum > rep_auto_j.top_picks[1].raw_weighted_sum

    # 4939138599: Generic attack line must not allow bow + crossbow to combine without penalty
    bow_and_xbow = _raw_listing(
        "bow_and_xbow",
        price=15.0,
        base_type="Emerald",
        name="Split Weapon",
        explicit_mods=[
            "15% increased Damage with Bows",
            "15% increased Damage with Crossbows",
            "7% increased Attack Speed",
        ],
    )
    bow_and_quiver = _raw_listing(
        "bow_and_quiver",
        price=15.0,
        base_type="Emerald",
        name="True Archer",
        explicit_mods=[
            "15% increased Damage with Bows",
            "12% increased Bonuses gained from Equipped Quiver",
            "7% increased Attack Speed",
        ],
    )
    rep_weap_j = curate_value_picks(
        raw_entries=[bow_and_xbow, bow_and_quiver],
        category="jewel",
        currency_rates=rates,
        top_k=2,
    )
    assert rep_weap_j.top_picks[0].listing_id == "bow_and_quiver"
    assert rep_weap_j.top_picks[0].stat_score > rep_weap_j.top_picks[1].stat_score + 15.0

    # 4939138573: Partial snapshot with only Orb of Annulment still probes exchange / warns fallback
    partial_snap = tmp_path / "partial_snap.json"
    partial_snap.write_text(
        json.dumps(
            {
                "updated_at": "2026-12-15T00:00:00Z",
                "crafting_prices_ex": {"Orb of Annulment": 20.0},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("POE2BRAIN_PRICE_SNAPSHOT", str(partial_snap))
    div_row = _raw_listing(
        "div_partial_1",
        price=1.0,
        currency="divine",
        explicit_mods=["+100 to maximum Life"],
    )
    client_part_ex = _mock_trade2_client([div_row])
    client_part_ex._resolve_currency_rates = Mock(return_value=({"exalted": 1.0}, None))
    client_part_ex.exchange = Mock(
        side_effect=lambda *, have, want, league: (
            TradeExchangeResponse(
                id="ex_d",
                league=league,
                total=1,
                offers=[
                    ExchangeOffer(
                        listing_id="o1",
                        account_name="s1",
                        online=True,
                        have_currency="exalted",
                        have_amount=225.0,
                        want_currency="divine",
                        want_amount=1.0,
                        stock=3,
                        have_per_want=225.0,
                    )
                ],
            )
            if want == "divine"
            else TradeExchangeResponse(id="ex_c", league=league, total=0, offers=[])
        )
    )
    rep_part_ex = search_and_curate_picks(
        category="accessory.ring",
        max_price="5div",
        trade2_client=client_part_ex,
        dual_pass=False,
    )
    assert rep_part_ex.market_summary.currency_rate_source == "trade2_exchange"
    assert rep_part_ex.market_summary.divine_exalted == pytest.approx(225.0)
    assert rep_part_ex.top_picks[0].price_ex == pytest.approx(225.0)

    # And when exchange fails too, partial snapshot missing Divine reports fallback + warning!
    client_part_fb = _mock_trade2_client([div_row])
    client_part_fb._resolve_currency_rates = Mock(return_value=({"exalted": 1.0}, None))
    client_part_fb.exchange = Mock(side_effect=OSError("offline"))
    rep_part_fb = search_and_curate_picks(
        category="accessory.ring",
        max_price="5div",
        trade2_client=client_part_fb,
        dual_pass=False,
    )
    assert rep_part_fb.market_summary.currency_rate_source == "fallback"
    assert rep_part_fb.market_summary.currency_rate_warning is not None
    assert any("fell back to default currency ratios" in w for w in rep_part_fb.warnings)


def test_parsed_item_from_listing_empty_pob_text_preserves_dps_and_mod_lines() -> None:
    """Empty `pob_item_text` must not raise UnboundLocalError and preserves DPS and `mod_lines`."""
    from poe2brain.models.common import SaleType
    from poe2brain.models.items import ModDomain
    from poe2brain.models.trade import TradeListing
    from poe2brain.trade.ee2_bundle import get_default_bundle
    from poe2brain.trade.value_picks import _parsed_item_from_listing

    lst = TradeListing(
        listing_id="empty_txt_xbow",
        item_name="Storm Repeater",
        base_type="Dyad Crossbow",
        price_amount=25.0,
        price_currency="exalted",
        price_exalted=25.0,
        sale_type=SaleType.SECURABLE,
        fee=120,
        account_name="EmptyTextSeller",
        physical_dps=240.0,
        elemental_dps=160.0,
        pob_item_text="",
        mod_lines=[
            "+30% to Fire Resistance (implicit)",
            "Adds 40 to 90 Lightning Damage",
        ],
    )
    parsed = _parsed_item_from_listing(lst, get_default_bundle())
    assert parsed.physical_dps == pytest.approx(240.0)
    assert parsed.elemental_dps == pytest.approx(160.0)
    assert parsed.total_dps == pytest.approx(400.0)
    assert [(m.domain, m.raw_text) for m in parsed.mods] == [
        (ModDomain.IMPLICIT, "+30% to Fire Resistance"),
        (ModDomain.EXPLICIT, "Adds 40 to 90 Lightning Damage"),
    ]

    rep = curate_value_picks(
        listings=[lst],
        category="weapon.crossbow",
        stat_weights={"dps": 1.0},
        currency_rates={"exalted": 1.0, "divine": 100.0},
    )
    assert rep.top_picks[0].listing_id == "empty_txt_xbow"
    assert rep.top_picks[0].total_dps == pytest.approx(400.0)
    assert rep.top_picks[0].raw_weighted_sum == pytest.approx(400.0)


def test_parsed_item_from_listing_pob_text_implicits_and_explicits_parsed() -> None:
    """PoB2 `pob_item_text` with `Implicits: 1` parses implicit and post-Implicits explicits."""
    from poe2brain.models.common import SaleType
    from poe2brain.models.items import ModDomain
    from poe2brain.models.trade import TradeListing
    from poe2brain.trade.ee2_bundle import get_default_bundle
    from poe2brain.trade.value_picks import _parsed_item_from_listing

    lst = TradeListing(
        listing_id="pob_txt_ring",
        item_name="Viper Loop",
        base_type="Sapphire Ring",
        price_amount=18.0,
        price_currency="exalted",
        price_exalted=18.0,
        sale_type=SaleType.SECURABLE,
        fee=100,
        account_name="PobTextSeller",
        pob_item_text=(
            "Rarity: RARE\n"
            "Viper Loop\n"
            "Sapphire Ring\n"
            "Implicits: 1\n"
            "+28% to Cold Resistance\n"
            "+95 to maximum Life\n"
            "+42% to Fire Resistance\n"
        ),
        mod_lines=[],
    )
    parsed = _parsed_item_from_listing(lst, get_default_bundle())
    assert [(m.domain, m.raw_text) for m in parsed.mods] == [
        (ModDomain.IMPLICIT, "+28% to Cold Resistance"),
        (ModDomain.EXPLICIT, "+95 to maximum Life"),
        (ModDomain.EXPLICIT, "+42% to Fire Resistance"),
    ]

    rep = curate_value_picks(
        listings=[lst],
        category="accessory.ring",
        stat_weights={"total life": 1.0, "total res": 2.0},
        currency_rates={"exalted": 1.0, "divine": 100.0},
    )
    assert rep.top_picks[0].listing_id == "pob_txt_ring"
    # 95*1 + (28+42)*2 = 235
    assert rep.top_picks[0].raw_weighted_sum == pytest.approx(235.0)
