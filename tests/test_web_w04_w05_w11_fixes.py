# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Tests for Website-Gap Track 4 fixes: W04 (EE2 tiers & weapon DPS), W05, W09c, and W11a."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.cli._fast_trade import fast_parse_clipboard_item_dict
from poe2brain.models.builds import StatWeightEntry
from poe2brain.models.trade import CurrencyQuote
from poe2brain.trade.economy import EconomyService
from poe2brain.trade.economy_bosses import calculate_boss_ev
from poe2brain.trade.economy_sources import (
    ReferenceRates,
    _LeagueSnapshot,
    _MergedMarketEntry,
    normalize_market_slug,
)
from poe2brain.trade.item_parser import parse_clipboard_item
from poe2brain.trade.link_builder import (
    build_trade_link,
    search_trade_stats,
)
from poe2brain.trade.link_builder import (
    build_weighted_sum_trade_query as link_build_weighted_sum,
)
from poe2brain.trade.price_plan import build_price_check_plan
from poe2brain.trade.upgrade_queries import (
    build_weighted_sum_trade_query as uq_build_weighted_sum,
)

BOW_481_DPS = """Item Class: Bows
Rarity: Rare
Storm Song
Zealot Bow
--------
Quality: +20% (augmented)
Physical Damage: 221-385 (augmented)
Elemental Damage: 78-118 (cold)
Critical Hit Chance: 9.80% (augmented)
Attacks per Second: 1.20
--------
Requires: Level 78, 150 Dex
--------
Sockets: S S
--------
Item Level: 82
--------
36% increased Physical Damage (rune)
--------
175% increased Physical Damage
Adds 35 to 60 Physical Damage
Adds 78 to 118 Cold Damage
+4 to Level of all Projectile Skills
+4.80% to Critical Hit Chance
+24% to Critical Damage Bonus
"""

LOW_ROLL_T1_BOW = """Item Class: Bows
Rarity: Rare
Dull Edge
Zealot Bow
--------
Quality: +20% (augmented)
Physical Damage: 205-345 (augmented)
Elemental Damage: 72-110 (cold)
Critical Hit Chance: 9.45% (augmented)
Attacks per Second: 1.20
--------
Item Level: 82
--------
170% increased Physical Damage
Adds 26 to 45 Physical Damage
Adds 72 to 110 Cold Damage
+4 to Level of all Projectile Skills
+4.45% to Critical Hit Chance
+23% to Critical Damage Bonus
"""

HYBRID_PHYS_BOW = """Item Class: Bows
Rarity: Rare
Hawk Eye
Zealot Bow
--------
Physical Damage: 180-300 (augmented)
Attacks per Second: 1.25
--------
Item Level: 82
--------
77% increased Physical Damage
+188 to Accuracy Rating
+4 to Level of all Projectile Skills
"""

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

RING_DOWNGRADE_TRAP = """Item Class: Rings
Rarity: Rare
Bramble Coil
Iron Ring
--------
Requires: Level 44
--------
Item Level: 75
--------
Adds 1 to 4 Physical Damage to Attacks (implicit)
--------
18% increased Rarity of Items found
+19 to maximum Mana
+12% to Fire Resistance
+11 to Accuracy Rating
Gain 12 Life per enemy killed
"""

CORRUPTED_GLOVES = """Item Class: Gloves
Rarity: Rare
Viper Grip
Vaal Wraps
--------
Quality: +20% (augmented)
Evasion Rating: 198 (augmented)
Energy Shield: 62 (augmented)
--------
Requires: Level 75, 65 Dex, 65 Int
--------
Sockets: S S
--------
Item Level: 82
--------
8% increased Attack Speed (rune)
Bonded: 20% increased Projectile Damage (rune)
--------
Adds 22 to 36 Cold damage to Attacks
+138 to maximum Life
+72 to Evasion Rating
+24 to maximum Energy Shield
+2 to Level of all Projectile Skills
+42% to Fire Resistance
+26% to Chaos Resistance
--------
Corrupted
"""

HALF_CRAFTED_RING = """Item Class: Rings
Rarity: Rare
Foe Loop
Prismatic Ring
--------
Requires: Level 60
--------
Item Level: 82
--------
+10% to all Elemental Resistances (implicit)
--------
+105 to maximum Life
+42% to Fire Resistance
"""


# ---------------------------------------------------------------------------
# W04a/b/c: Standard Ctrl+C Mod Tier, Roll Percentile, Open Affixes & Verdict
# ---------------------------------------------------------------------------


def test_w04_standard_ctrl_c_enrichment_bow_gloves_rings() -> None:
    bow = parse_clipboard_item(BOW_481_DPS)
    assert bow.physical_dps == 363.6
    assert bow.elemental_dps == 117.6
    assert bow.total_dps == 481.2
    assert bow.prefix_count == 3
    assert bow.suffix_count == 3
    assert bow.open_prefixes == 0
    assert bow.open_suffixes == 0
    assert bow.divine_reroll_upside is False
    assert bow.craft_verdict == "keep_or_sell"

    explicit_bow = [m for m in bow.mods if m.domain.value == "explicit"]
    assert len(explicit_bow) == 6
    by_txt = {m.raw_text: m for m in explicit_bow}
    phys = by_txt["175% increased Physical Damage"]
    assert phys.display_tier == 1
    assert phys.affix_side == "prefix"
    assert phys.affix_name == "Merciless"
    assert phys.roll_min == 170.0
    assert phys.roll_max == 179.0
    assert phys.roll_percentile == pytest.approx(55.6, abs=0.2)
    assert "physical" in phys.tags

    proj = by_txt["+4 to Level of all Projectile Skills"]
    assert proj.display_tier == 1
    assert proj.affix_side == "suffix"
    assert proj.roll_percentile == 100.0

    # Low-rolled T1 bow should trigger Divine Orb candidate
    low_bow = parse_clipboard_item(LOW_ROLL_T1_BOW)
    assert low_bow.divine_reroll_upside is True
    assert low_bow.craft_verdict == "divine_candidate"

    # Hybrid Phys + Accuracy counts as ONE prefix
    hyb = parse_clipboard_item(HYBRID_PHYS_BOW)
    assert hyb.prefix_count == 1
    assert hyb.suffix_count == 1
    assert hyb.open_prefixes == 2
    assert hyb.open_suffixes == 2
    hyb_exp = [m for m in hyb.mods if m.domain.value == "explicit"]
    assert hyb_exp[0].affix_name == "Dictator's"
    assert hyb_exp[1].affix_name == "Dictator's"

    # Corrupted gloves with 2-line hybrid Evasion+ES prefix counts as 3P / 3S
    gloves = parse_clipboard_item(CORRUPTED_GLOVES)
    assert gloves.prefix_count == 3
    assert gloves.suffix_count == 3
    assert gloves.open_prefixes == 0
    assert gloves.open_suffixes == 0
    assert gloves.divine_reroll_upside is False
    assert gloves.craft_verdict == "keep_or_sell"
    eva_mod = next(m for m in gloves.mods if m.raw_text == "+72 to Evasion Rating")
    es_mod = next(m for m in gloves.mods if m.raw_text == "+24 to maximum Energy Shield")
    assert eva_mod.affix_name == "Cherub's"
    assert es_mod.affix_name == "Cherub's"
    assert eva_mod.display_tier == 1
    assert es_mod.display_tier == 1

    # Half-crafted ring has 2 open prefixes, 2 open suffixes -> slam_or_craft
    half = parse_clipboard_item(HALF_CRAFTED_RING)
    assert half.prefix_count == 1
    assert half.suffix_count == 1
    assert half.open_prefixes == 2
    assert half.open_suffixes == 2
    assert half.craft_verdict == "slam_or_craft"

    # Downgrade trap ring has low tiers -> vendor
    trap = parse_clipboard_item(RING_DOWNGRADE_TRAP)
    assert trap.craft_verdict == "vendor"
    assert all(m.display_tier is not None for m in trap.mods if m.domain.value == "explicit")

    # Ring resist fix has all 6 explicit mods enriched with tiers & percentiles
    res_ring = parse_clipboard_item(RING_RESIST_FIX)
    assert res_ring.open_prefixes == 0
    assert res_ring.open_suffixes == 0
    assert all(m.display_tier is not None for m in res_ring.mods if m.domain.value == "explicit")

    # Fast parser exact parity on all 5 fixtures
    for raw in (
        BOW_481_DPS,
        RING_RESIST_FIX,
        RING_DOWNGRADE_TRAP,
        CORRUPTED_GLOVES,
        HALF_CRAFTED_RING,
    ):
        assert fast_parse_clipboard_item_dict(raw) == parse_clipboard_item(raw).model_dump(
            mode="json"
        )


# ---------------------------------------------------------------------------
# W04d: Weapon DPS Price Check Anchoring
# ---------------------------------------------------------------------------


def test_w04d_weapon_dps_anchoring_never_drops_dps_floor() -> None:
    bow = parse_clipboard_item(BOW_481_DPS)
    plan = build_price_check_plan(bow)
    assert len(plan.steps) >= 2

    # Every single relaxation step MUST anchor on weapon DPS in equipment_filters
    for step in plan.steps:
        eq = step.payload["query"]["filters"]["equipment_filters"]["filters"]
        assert "dps" in eq or "pdps" in eq or "edps" in eq
        assert any(
            "Weapon DPS >=" in lbl or "Weapon pDPS >=" in lbl for lbl in step.matched_filters
        )

    # First step anchors at >=90% of 481.2 DPS alongside +4 Proj Skills & Crit
    s0 = plan.steps[0]
    eq0 = s0.payload["query"]["filters"]["equipment_filters"]["filters"]
    assert eq0["dps"]["min"] == pytest.approx(433.1, abs=0.2)
    assert any("Projectile Skills" in lbl for lbl in s0.matched_filters)
    assert any("Critical Hit Chance" in lbl for lbl in s0.matched_filters)
    assert any("covered by weapon DPS" in lbl for lbl in s0.dropped_filters)

    # Pure physical weapon anchors on pdps >= 90%
    pure_phys_mace = parse_clipboard_item(
        """Item Class: Two Hand Maces
Rarity: Rare
Skull Crusher
Cultist Greathammer
--------
Physical Damage: 300-500 (augmented)
Attacks per Second: 1.10
--------
Item Level: 82
--------
170% increased Physical Damage
Adds 30 to 50 Physical Damage
+5 to Level of all Melee Skills
"""
    )
    mace_plan = build_price_check_plan(pure_phys_mace)
    eq_m0 = mace_plan.steps[0].payload["query"]["filters"]["equipment_filters"]["filters"]
    assert eq_m0["pdps"]["min"] == pytest.approx(440.0 * 0.9, abs=0.2)
    assert any("Melee Skills" in lbl for lbl in mace_plan.steps[0].matched_filters)


# ---------------------------------------------------------------------------
# W05a/b: trade link Shorthands + Weighted Sum Helper
# ---------------------------------------------------------------------------


def test_w05a_trade_link_shorthands_and_want_alias() -> None:
    shorthands = [
        "fire res >= 30",
        "cold res >= 30",
        "light res >= 30",
        "lightning res >= 30",
        "chaos res >= 20",
        "ele res >= 80",
        "total res >= 100",
        "life >= 80",
        "es >= 40",
        "ms >= 25",
        "move speed >= 25",
        "spirit >= 30",
        "as >= 10",
        "attack speed >= 10",
        "crit >= 20",
        "pdps >= 350",
        "edps >= 100",
        "dps >= 450",
    ]
    for expr in shorthands:
        res = build_trade_link(category="ring", stats=[expr], live=False)
        assert len(res.resolved_filters) == 1, expr

    # Verify 'as' resolves to Attack Speed (NOT 'Recouped as Life')
    as_hits = search_trade_stats("as", category="gloves", limit=2)
    assert as_hits and "Attack Speed" in as_hits[0].ref

    # Verify domain-prefixed shorthand works cleanly
    frac = build_trade_link(category="ring", stats=["fractured:fire res >= 40"], live=False)
    assert frac.resolved_filters[0].domain == "fractured"
    assert frac.resolved_filters[0].trade_ids == ["fractured.stat_3372524247"]

    # Verify weighted & count shorthands
    w_res = build_trade_link(
        category="ring",
        weighted_stats=["fire res*1", "cold res*1", "light res*1"],
        min_weight=90,
        live=False,
    )
    assert w_res.trade2_query["query"]["stats"][0]["type"] == "weight"
    assert len(w_res.trade2_query["query"]["stats"][0]["filters"]) == 3

    # CLI `--want` shorthand for stat filters when `--have` is omitted
    cli_res = CliRunner().invoke(
        app,
        [
            "trade",
            "link",
            "--want",
            "fire res >= 30",
            "--want",
            "life >= 80",
            "--offline",
            "--json",
        ],
    )
    assert cli_res.exit_code == 0, cli_res.output
    cli_json = json.loads(cli_res.stdout)
    assert cli_json["mode"] == "search"
    assert len(cli_json["resolved_filters"]) == 2


def test_w05b_build_weighted_sum_trade_query_helper() -> None:
    assert link_build_weighted_sum is uq_build_weighted_sum

    entries = [
        StatWeightEntry(
            stat_id="explicit.stat_4220027924",
            stat_label="+#% to Cold Resistance",
            weight=2.0624,
            dps_per_unit=0.0,
            ehp_per_unit=70.54,
            roll_min=20.0,
            roll_max=45.0,
        ),
        StatWeightEntry(
            stat_id="explicit.stat_3299347043",
            stat_label="+# to maximum Life",
            weight=0.85,
            dps_per_unit=0.0,
            ehp_per_unit=29.0,
            roll_min=60.0,
            roll_max=119.0,
        ),
    ]
    out = uq_build_weighted_sum(
        "Ring 2",
        entries,
        max_price_exalted=500,
        league="Forbidden Rites",
    )
    assert out["sort"] == {"price": "asc"}
    assert out["query"]["status"] == {"option": "securable"}
    assert out["query"]["filters"]["type_filters"]["filters"]["category"] == {
        "option": "accessory.ring"
    }
    assert out["query"]["filters"]["trade_filters"]["filters"]["price"] == {"max": 500}
    w_grp = out["query"]["stats"][0]
    assert w_grp["type"] == "weight"
    assert w_grp["value"]["min"] > 0
    assert len(w_grp["filters"]) == 2
    assert out["trade_url"].startswith(
        "https://www.pathofexile.com/trade2/search/poe2/Forbidden%20Rites?q="
    )
    decoded = json.loads(parse_qs(urlparse(out["trade_url"]).query)["q"][0])
    assert decoded["query"]["stats"][0]["type"] == "weight"
    assert decoded["sort"] == {"price": "asc"}


# ---------------------------------------------------------------------------
# W11a: Precursor Tablet Matching & Bidirectional Distilled <-> Liquid Aliasing
# ---------------------------------------------------------------------------


def _mk_entry(
    entry_id: str,
    name: str,
    category: str,
    exalted: float | None,
    *,
    base_type: str | None = None,
) -> _MergedMarketEntry:
    q = (
        CurrencyQuote(
            id=entry_id,
            name=name,
            category=category,
            league="Forbidden Rites",
            exalted=exalted,
            divine=exalted / 380.0,
            source="poe.ninja",
        )
        if exalted is not None
        else None
    )
    return _MergedMarketEntry(
        id=entry_id,
        name=name,
        category=category,
        league="Forbidden Rites",
        item_id=None,
        scout_exalted=exalted,
        ninja_exalted=exalted,
        volume_divine=10.0 if exalted is not None else None,
        max_volume_currency="exalted" if exalted is not None else None,
        change_7d_pct=0.0 if exalted is not None else None,
        base_type=base_type,
        quote=q,
    )


def test_w11a_tablet_mismatch_and_distilled_liquid_aliases() -> None:
    entries: dict[str, _MergedMarketEntry] = {
        "wraeclast-besieged": _mk_entry(
            "wraeclast-besieged",
            "Wraeclast Besieged",
            "map",
            1.0,
            base_type="Breach Precursor Tablet",
        ),
        "breach-precursor-tablet": _mk_entry(
            "breach-precursor-tablet", "Breach Precursor Tablet", "waystones", None
        ),
        "breach-tablet-magic": _mk_entry(
            "breach-tablet-magic", "Breach Tablet (Magic)", "precursortablets", 62.28
        ),
        "breach-tablet-rare": _mk_entry(
            "breach-tablet-rare", "Breach Tablet (Rare)", "precursortablets", 49.19
        ),
        "ritual-precursor-tablet": _mk_entry(
            "ritual-precursor-tablet", "Ritual Precursor Tablet", "waystones", None
        ),
        "ritual-tablet-magic": _mk_entry(
            "ritual-tablet-magic", "Ritual Tablet (Magic)", "precursortablets", 42.33
        ),
        "delirium-tablet-magic": _mk_entry(
            "delirium-tablet-magic", "Delirium Tablet (Magic)", "precursortablets", 5.70
        ),
        "expedition-tablet-magic": _mk_entry(
            "expedition-tablet-magic", "Expedition Tablet (Magic)", "precursortablets", 17.44
        ),
        "overseer-tablet-magic": _mk_entry(
            "overseer-tablet-magic", "Overseer Tablet (Magic)", "precursortablets", 6.23
        ),
        "distilled-paranoia": _mk_entry(
            "distilled-paranoia", "Distilled Paranoia", "delirium", None
        ),
        "distilled-isolation": _mk_entry(
            "distilled-isolation", "Distilled Isolation", "delirium", None
        ),
        "liquid-paranoia": _mk_entry("liquid-paranoia", "Liquid Paranoia", "delirium", 5.0),
        "liquid-envy": _mk_entry("liquid-envy", "Liquid Envy", "delirium", 0.02),
        "concentrated-liquid-isolation": _mk_entry(
            "concentrated-liquid-isolation", "Concentrated Liquid Isolation", "delirium", 1267.58
        ),
        "diluted-liquid-guilt": _mk_entry(
            "diluted-liquid-guilt", "Diluted Liquid Guilt", "delirium", 0.73
        ),
        "recombinator": _mk_entry("recombinator", "Recombinator", "currency", None),
    }
    alias_to_id = {normalize_market_slug(e.name): k for k, e in entries.items()}
    snap = _LeagueSnapshot(
        fetched_at=9999999999.0,
        rates=ReferenceRates(
            league="Forbidden Rites",
            chaos_exalted=31.76,
            divine_exalted=380.0,
            chaos_per_divine=11.96,
            rates_in_exalted={"exalted": 1.0, "chaos": 31.76, "divine": 380.0},
        ),
        entries_by_id=entries,
        alias_to_id=alias_to_id,
    )
    econ = EconomyService(now_fn=lambda: 9999999999.0)
    econ._snapshots["Forbidden Rites"] = snap
    try:
        # Never mis-match to Wraeclast Besieged!
        breach_q = econ.get_price("Breach Precursor Tablet")
        assert breach_q is not None
        assert breach_q.category == "precursortablets"
        assert breach_q.id != "wraeclast-besieged"
        assert breach_q.exalted == pytest.approx(62.28)

        # search_prices must also rank precursortablets above Wraeclast Besieged
        search_hits = econ.search_prices("Breach Precursor Tablet", limit=3)
        assert search_hits and search_hits[0].category == "precursortablets"

        # All other Precursor Tablets resolve cleanly
        assert econ.get_price("Ritual Precursor Tablet").id == "ritual-tablet-magic"  # type: ignore[union-attr]
        assert econ.get_price("Delirium Precursor Tablet").id == "delirium-tablet-magic"  # type: ignore[union-attr]
        assert econ.get_price("Expedition Precursor Tablet").id == "expedition-tablet-magic"  # type: ignore[union-attr]
        assert econ.get_price("Overseer Precursor Tablet").id == "overseer-tablet-magic"  # type: ignore[union-attr]

        # Explicit Wraeclast Besieged lookup still works
        wb = econ.get_price("Wraeclast Besieged")
        assert wb is not None and wb.id == "wraeclast-besieged"

        # Bidirectional Distilled <-> Liquid aliasing
        assert econ.get_price("Distilled Paranoia").id == "liquid-paranoia"  # type: ignore[union-attr]
        assert econ.get_price("Distilled Envy").id == "liquid-envy"  # type: ignore[union-attr]
        assert econ.get_price("Distilled Isolation").id == "concentrated-liquid-isolation"  # type: ignore[union-attr]
        assert econ.get_price("Distilled Guilt").id == "diluted-liquid-guilt"  # type: ignore[union-attr]
        assert econ.get_price("Liquid Isolation").id == "concentrated-liquid-isolation"  # type: ignore[union-attr]
        assert econ.get_price("Liquid Paranoia").id == "liquid-paranoia"  # type: ignore[union-attr]

        # Removed crafting lever without replacement still returns None
        assert econ.get_price("Recombinator") is None
    finally:
        econ.close()


# ---------------------------------------------------------------------------
# W09c: Boss Entry Costs (Zarokh & Trialmaster) + Drop-Weighted EV
# ---------------------------------------------------------------------------


def test_w09c_boss_entry_costs_and_drop_weighted_ev() -> None:
    prices: dict[str, float] = {
        "Faded Crisis Fragment": 3680.0,
        "Ancient Crisis Fragment": 900.0,
        "Weathered Crisis Fragment": 880.0,
        "Morior Invictus": 1938.0,
        "Sacred Flame": 363.0,
        "Sine Aequo": 430.0,
        "Deadly Fate": 2900.0,
        "Victorious Fate": 3070.0,
        "Cowardly Fate": 3718.0,
        "The Adorned": 2430.0,
        "Hateforge": 300.0,
        "Against the Darkness": 486.0,
        "Sandstorm Visage": 1560.0,
        "The Desperate Alliance": 379.0,
        "Temporalis": 2770000.0,
    }

    def _fake_price(name: str) -> CurrencyQuote | None:
        val = prices.get(name)
        if val is None:
            return None
        return CurrencyQuote(
            id=normalize_market_slug(name),
            name=name,
            category="unique",
            league="Forbidden Rites",
            exalted=val,
            divine=val / 380.0,
            source="test",
        )

    def _fake_trade_floor(name: str) -> CurrencyQuote | None:
        if name == "Djinn Barya":
            return CurrencyQuote(
                id="djinn-barya",
                name="Djinn Barya (Area Lv 80+)",
                category="map.barya",
                league="Forbidden Rites",
                exalted=6.0,
                divine=6.0 / 380.0,
                source="trade2_floor",
            )
        return None

    rep = calculate_boss_ev(
        "Forbidden Rites",
        divine_exalted=380.0,
        get_price_fn=_fake_price,
        trade_floor_price_fn=_fake_trade_floor,
    )
    by_id: dict[str, Any] = {e["id"]: e for e in rep["encounters"]}

    # Zarokh resolves live Djinn Barya floor and excludes Temporalis (drop_rate=0) from standard EV
    zarokh = by_id["sekhema_zarokh"]
    assert zarokh["entry_cost_exalted"] == 6.0
    assert zarokh["expected_drop_ev_ex"] == pytest.approx(
        486.0 * 0.15 + 1560.0 * 0.18 + 379.0 * 0.12, abs=0.2
    )
    assert zarokh["net_ev_ex"] == pytest.approx(zarokh["expected_drop_ev_ex"] - 6.0, abs=0.2)
    assert zarokh["net_ev_ex"] > 0

    # Trialmaster resolves 3-Fate door fallback cleanly instead of None
    trial = by_id["trial_of_chaos"]
    assert trial["entry_cost_exalted"] == pytest.approx(2900.0 + 3070.0 + 3718.0)
    assert trial["expected_drop_ev_ex"] == pytest.approx(2430.0 * 0.12 + 300.0 * 0.08, abs=0.2)
    assert trial["net_ev_ex"] == pytest.approx(
        trial["expected_drop_ev_ex"] - trial["entry_cost_exalted"], abs=0.2
    )

    # Without trade_floor_price_fn, Zarokh still resolves via fallback live economy relic
    rep_no_t2 = calculate_boss_ev(
        "Forbidden Rites",
        divine_exalted=380.0,
        get_price_fn=_fake_price,
    )
    zarokh_fb = next(e for e in rep_no_t2["encounters"] if e["id"] == "sekhema_zarokh")
    assert zarokh_fb["entry_cost_exalted"] == 379.0
