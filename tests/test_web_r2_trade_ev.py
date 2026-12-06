# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for Website-Bench Round 2 Track 3: W04d pseudo resist collapse & W09c boss loot EV."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from poe2brain.http import GGGRateLimiter, Poe2HttpClient
from poe2brain.models.trade import CurrencyQuote
from poe2brain.trade.advisor import TradeAdvisor
from poe2brain.trade.economy_bosses import ENDGAME_BOSS_SPECS, calculate_boss_ev
from poe2brain.trade.economy_sources import ReferenceRates, normalize_market_slug
from poe2brain.trade.item_parser import parse_clipboard_item
from poe2brain.trade.price_plan import (
    PSEUDO_TOTAL_CHAOS_RES_TRADE_ID,
    PSEUDO_TOTAL_ELE_RES_TRADE_ID,
    build_price_check_plan,
)
from poe2brain.trade.trade2_client import Trade2Client

RING_RESIST_FIX = """Item Class: Rings
Rarity: Rare
Sol Band
Amethyst Ring
--------
Requires: Level 65
--------
Item Level: 82
--------
+22% to Chaos Resistance (implicit)
--------
+108 to maximum Life
+38 to Strength
+34 to Intelligence
+38% to Fire Resistance
+36% to Cold Resistance
+25% to Chaos Resistance
"""

PRISMATIC_RING_ALL_ELE_PLUS_FIRE = """Item Class: Rings
Rarity: Rare
Dusk Coil
Prismatic Ring
--------
Item Level: 82
--------
+10% to all Elemental Resistances (implicit)
--------
+105 to maximum Life
+42% to Fire Resistance
"""

DUAL_RES_BOOTS = """Item Class: Boots
Rarity: Rare
Storm Tread
Sekhema Sandals
--------
Item Level: 82
--------
35% increased Movement Speed (fractured)
+18% to Fire and Cold Resistances
+30% to Lightning Resistance
15% increased Light Radius
"""

MAX_RES_SHIELD = """Item Class: Shields
Rarity: Rare
Aegis Ward
Sigil Crest Shield
--------
Item Level: 82
--------
+100 to maximum Life
+2% to maximum Fire Resistance
+35% to Fire Resistance
"""

PURE_ELE_RES_NO_CORE_RING = """Item Class: Rings
Rarity: Rare
Prism Loop
Ruby Ring
--------
Item Level: 82
--------
+28% to Fire Resistance (implicit)
--------
+38 to Strength
+34 to Intelligence
+36% to Cold Resistance
+32% to Lightning Resistance
"""


def _collect_and_filters(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for grp in payload.get("query", {}).get("stats", []):
        for flt in grp.get("filters", []):
            fid = str(flt.get("id") or "")
            if fid:
                out[fid] = dict(flt.get("value") or {})
    return out


class _StubEconomy:
    def get_reference_rates(self, league: str = "Forbidden Rites") -> ReferenceRates:
        return ReferenceRates(
            league=league,
            divine_exalted=400.0,
            chaos_exalted=30.0,
            chaos_per_divine=13.33,
            rates_in_exalted={"exalted": 1.0, "divine": 400.0, "chaos": 30.0},
            sources_used=["stub"],
        )

    def get_price(self, name: str, league: str = "Forbidden Rites") -> CurrencyQuote | None:
        return None


def _make_ring_listing(listing_id: str, account: str, amount_div: float) -> dict[str, Any]:
    return {
        "id": listing_id,
        "listing": {
            "account": {"name": account, "online": {"league": "Forbidden Rites"}},
            "price": {"type": "~b/o", "amount": amount_div, "currency": "divine"},
            "fee": 14000,
            "indexed": "2026-12-06T12:00:00Z",
        },
        "item": {
            "baseType": "Amethyst Ring",
            "name": "Comp Band",
            "rarity": "Rare",
            "ilvl": 82,
            "implicitMods": ["+20% to Chaos Resistance"],
            "explicitMods": [
                "+102 to maximum Life",
                "+38% to Fire Resistance",
                "+32% to Lightning Resistance",
                "+22% to Chaos Resistance",
            ],
        },
    }


# ---------------------------------------------------------------------------
# W04d: Pseudo Elemental + Chaos Resistance Collapse
# ---------------------------------------------------------------------------


def test_w04d_ring_resist_fix_collapses_ele_and_chaos_res_on_first_relaxation() -> None:
    item = parse_clipboard_item(RING_RESIST_FIX)
    plan = build_price_check_plan(item)

    # Capped ladder: never wastes rate-limit calls on redundant relaxation passes
    assert 2 <= len(plan.steps) <= 4
    assert plan.steps[0].strategy == "exact"

    # Step 1 (VERY FIRST relaxation) collapses Fire+Cold -> pseudo_total_elemental_resistance
    # AND implicit+explicit Chaos Res -> pseudo_total_chaos_resistance alongside Life!
    s1 = plan.steps[1]
    assert s1.strategy == "pseudo_resist_core"
    ids1 = _collect_and_filters(s1.payload)
    assert ids1[PSEUDO_TOTAL_ELE_RES_TRADE_ID] == {"min": 62}  # floor(74 * 0.85)
    assert ids1[PSEUDO_TOTAL_CHAOS_RES_TRADE_ID] == {"min": 39}  # floor(47 * 0.85)
    assert ids1["explicit.stat_3299347043"] == {"min": 91}  # Life floor(108 * 0.85)
    # Individual Fire/Cold/Chaos stats are collapsed, not duplicated
    assert "explicit.stat_3372524247" not in ids1
    assert "explicit.stat_4220027924" not in ids1
    assert "implicit.stat_2923486259" not in ids1
    assert "explicit.stat_2923486259" not in ids1

    assert any("Total Elemental Resistance >= 62%" in lbl for lbl in s1.matched_filters)
    assert any("Total Chaos Resistance >= 39%" in lbl for lbl in s1.matched_filters)
    assert any("maximum Life" in lbl for lbl in s1.matched_filters)
    assert any("collapsed into pseudo Total Ele Res" in lbl for lbl in s1.dropped_filters)
    assert any("collapsed into pseudo Total Chaos Res" in lbl for lbl in s1.dropped_filters)

    # Step 2 (broader fallback) still anchors on pseudo_total_elemental_resistance >= 80%
    s2 = plan.steps[2]
    assert s2.strategy == "pseudo_resist_relaxed"
    ids2 = _collect_and_filters(s2.payload)
    assert ids2[PSEUDO_TOTAL_ELE_RES_TRADE_ID] == {"min": 59}  # floor(74 * 0.80)


def test_w04d_all_ele_and_dual_ele_res_weights_and_fractured_preservation() -> None:
    # +10% all Elemental Resistances (30%) + 42% Fire Res (42%) = 72% total -> 85% = 61
    prismatic = parse_clipboard_item(PRISMATIC_RING_ALL_ELE_PLUS_FIRE)
    p_plan = build_price_check_plan(prismatic)
    assert p_plan.steps[0].strategy == "exact"
    assert p_plan.steps[1].strategy == "pseudo_resist_core"
    p_ids1 = _collect_and_filters(p_plan.steps[1].payload)
    assert p_ids1[PSEUDO_TOTAL_ELE_RES_TRADE_ID] == {"min": 61}  # floor(72 * 0.85)
    assert "explicit.stat_3299347043" in p_ids1

    # Dual Fire+Cold (+18% -> 36%) + Lightning (+30%) = 66% -> 85% = 56, keeping fractured MS
    boots = parse_clipboard_item(DUAL_RES_BOOTS)
    b_plan = build_price_check_plan(boots)
    assert b_plan.steps[0].strategy == "smart_core"
    assert b_plan.steps[1].strategy == "pseudo_resist_core"
    b_ids1 = _collect_and_filters(b_plan.steps[1].payload)
    assert b_ids1[PSEUDO_TOTAL_ELE_RES_TRADE_ID] == {"min": 56}  # floor(66 * 0.85)
    for step in b_plan.steps:
        assert any("Movement Speed" in lbl for lbl in step.matched_filters)


def test_w04d_max_res_not_misclassified_and_no_core_multi_res_keeps_secondary() -> None:
    # +2% to maximum Fire Resistance must NOT count as regular elemental resistance
    shield = parse_clipboard_item(MAX_RES_SHIELD)
    sh_plan = build_price_check_plan(shield)
    assert all(st.strategy != "pseudo_resist_core" for st in sh_plan.steps)

    # Multi-resist ring with NO tier-3 mods still retains secondary Str/Int alongside pseudo ele res
    ring = parse_clipboard_item(PURE_ELE_RES_NO_CORE_RING)
    r_plan = build_price_check_plan(ring)
    s1 = r_plan.steps[1]
    assert s1.strategy == "pseudo_resist_core"
    ids1 = _collect_and_filters(s1.payload)
    # 28 Fire + 36 Cold + 32 Lightning = 96 -> floor(96 * 0.85) = 81
    assert ids1[PSEUDO_TOTAL_ELE_RES_TRADE_ID] == {"min": 81}
    assert any("Strength" in lbl or "Intelligence" in lbl for lbl in s1.matched_filters)


def test_w04d_advisor_hits_pseudo_resist_core_in_two_search_calls() -> None:
    search_bodies: list[dict[str, Any]] = []

    def transport(request: httpx.Request) -> httpx.Response:
        if "/search/" in request.url.path:
            body = json.loads(request.content.decode("utf-8"))
            search_bodies.append(body)
            if len(search_bodies) == 1:
                return httpx.Response(200, json={"id": "q_exact_miss", "total": 0, "result": []})
            return httpx.Response(
                200,
                json={"id": "q_pseudo_hit", "total": 12, "result": ["r1", "r2", "r3", "r4"]},
            )
        return httpx.Response(
            200,
            json={
                "result": [
                    _make_ring_listing("r1", "acct_1", 25.0),
                    _make_ring_listing("r2", "acct_2", 30.0),
                    _make_ring_listing("r3", "acct_3", 35.0),
                    _make_ring_listing("r4", "acct_4", 40.0),
                ]
            },
        )

    econ = _StubEconomy()
    http_client = Poe2HttpClient(
        sync_transport=httpx.MockTransport(transport), rate_limiter=GGGRateLimiter()
    )
    t2 = Trade2Client(http_client=http_client, economy=econ)  # type: ignore[arg-type]
    adv = TradeAdvisor(economy=econ, trade2=t2)  # type: ignore[arg-type]
    try:
        res = adv.price_check_item(RING_RESIST_FIX)
        assert len(search_bodies) == 2
        assert res.query_strategy == "pseudo_resist_core"
        assert res.relaxation_steps == 1
        assert res.total_matches == 12
        assert res.recommended_market_value_exalted == pytest.approx(32.5 * 400.0)
        assert any("Total Elemental Resistance >= 62%" in lbl for lbl in res.matched_filters)
        assert any("Total Chaos Resistance >= 39%" in lbl for lbl in res.matched_filters)
        ids_hit = _collect_and_filters(search_bodies[1])
        assert ids_hit[PSEUDO_TOTAL_ELE_RES_TRADE_ID] == {"min": 62}
        assert ids_hit[PSEUDO_TOTAL_CHAOS_RES_TRADE_ID] == {"min": 39}
    finally:
        http_client.close()


# ---------------------------------------------------------------------------
# W09c: Non-Unique Boss Loot EV
# ---------------------------------------------------------------------------


def test_w09c_all_bosses_define_non_unique_drops_and_price_combined_ev() -> None:
    assert len(ENDGAME_BOSS_SPECS) == 7
    for spec in ENDGAME_BOSS_SPECS:
        nu = spec.get("non_unique_drops")
        assert nu and len(nu) >= 4, spec["id"]
        for name, category, qty in nu:
            assert name and category and qty > 0

    prices: dict[str, float] = {
        # Tickets
        "Simulacrum": 1000.0,
        "Breachstone": 1700.0,
        "Deadly Fate": 3000.0,
        "Victorious Fate": 3200.0,
        "Cowardly Fate": 4000.0,
        "Djinn Barya": 6.0,
        # Uniques
        "Megalomaniac": 1.0,
        "Melting Maelstrom": 30.0,
        "Controlled Metamorphosis": 2400.0,
        "Hand of Wisdom and Action": 300.0,
        "The Adorned": 2400.0,
        "Against the Darkness": 500.0,
        # Non-uniques: Simulacrum Liquid Emotions
        "Concentrated Liquid Isolation": 1000.0,
        "Concentrated Liquid Suffering": 200.0,
        "Potent Liquid Contempt": 2500.0,
        "Liquid Envy": 16.0,
        "Liquid Paranoia": 4.0,
        # Non-uniques: Trial of Chaos Soul Cores
        "Xopec's Soul Core of Power": 4000.0,
        "Soul Core of Quipolatl": 1900.0,
        "Soul Core of Azcapa": 1100.0,
        "Soul Core of Zalatl": 100.0,
        # Non-uniques: Xesht Breach Catalysts & Splinters
        "Refined Sibilant Catalyst": 10000.0,
        "Sibilant Catalyst": 400.0,
        "Reaver Catalyst": 400.0,
        "Breach Splinter": 3.0,
        # Non-uniques: Sekhema Vault loot
        "Grand Spectrum": 1000.0,
        "Divine Orb": 400.0,
        "Chaos Orb": 30.0,
    }

    def _fake_price(name: str) -> CurrencyQuote | None:
        val = prices.get(name)
        if val is None:
            return None
        return CurrencyQuote(
            id=normalize_market_slug(name),
            name=name,
            category="currency",
            league="Forbidden Rites",
            exalted=val,
            divine=val / 400.0,
            source="test",
        )

    rep = calculate_boss_ev(
        "Forbidden Rites",
        divine_exalted=400.0,
        get_price_fn=_fake_price,
    )
    by_id: dict[str, Any] = {e["id"]: e for e in rep["encounters"]}

    # Simulacrum: Liquid Emotions supply the real baseline EV instead of ~4 Ex unique floor
    sim = by_id["simulacrum_kosis"]
    assert sim["drop_ev_basis"] == "empirical_unique_plus_non_unique"
    expected_sim_nu = (
        1000.0 * 0.18 + 200.0 * 0.45 + 2500.0 * 0.08 + 16.0 * 2.50 + 4.0 * 3.00
    )  # 522.0
    expected_sim_uniq = 1.0 * 0.20 + 30.0 * 0.12  # 3.8
    assert sim["unique_ev_ex"] == pytest.approx(expected_sim_uniq, abs=0.05)
    assert sim["non_unique_ev_ex"] == pytest.approx(expected_sim_nu, abs=0.05)
    assert sim["expected_drop_ev_ex"] == pytest.approx(
        expected_sim_uniq + expected_sim_nu, abs=0.05
    )
    assert sim["net_ev_ex"] == pytest.approx(sim["expected_drop_ev_ex"] - 1000.0, abs=0.05)
    assert any(
        d["name"] == "Concentrated Liquid Isolation" and d["category"] == "liquid_emotion"
        for d in sim["non_unique_drops"]
    )

    # Trial of Chaos: Soul Cores contribute real non-unique EV alongside Adorned
    chaos = by_id["trial_of_chaos"]
    assert chaos["drop_ev_basis"] == "empirical_unique_plus_non_unique"
    expected_chaos_nu = 4000.0 * 0.05 + 1900.0 * 0.08 + 1100.0 * 0.10 + 100.0 * 0.35  # 497.0
    assert chaos["non_unique_ev_ex"] == pytest.approx(expected_chaos_nu, abs=0.05)
    assert chaos["unique_ev_ex"] == pytest.approx(2400.0 * 0.12, abs=0.05)
    assert chaos["expected_drop_ev_ex"] == pytest.approx(
        chaos["unique_ev_ex"] + chaos["non_unique_ev_ex"], abs=0.05
    )

    # Xesht: Breach Catalysts + Splinters contribute substantially
    xesht = by_id["xesht_breach"]
    expected_xesht_nu = 10000.0 * 0.02 + 400.0 * 0.60 + 400.0 * 0.60 + 3.0 * 12.0  # 716.0
    assert xesht["non_unique_ev_ex"] == pytest.approx(expected_xesht_nu, abs=0.05)
    assert xesht["expected_drop_ev_ex"] == pytest.approx(
        xesht["unique_ev_ex"] + xesht["non_unique_ev_ex"], abs=0.05
    )

    # Sekhema: Vault Currency + Grand Spectrum included cleanly
    sek = by_id["sekhema_zarokh"]
    expected_sek_nu = 1000.0 * 0.04 + 400.0 * 0.15 + 30.0 * 1.50  # 145.0
    assert sek["non_unique_ev_ex"] == pytest.approx(expected_sek_nu, abs=0.05)
    assert sek["expected_drop_ev_ex"] == pytest.approx(
        sek["unique_ev_ex"] + sek["non_unique_ev_ex"], abs=0.05
    )
