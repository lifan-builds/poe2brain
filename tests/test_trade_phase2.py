# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Offline tests for Trade2 Phase 2: pins, filters, joint cart, equip order, jewels, sockets."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any
from unittest.mock import MagicMock, Mock
from urllib.parse import parse_qs, urlparse

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.http import TradeRateLimited
from poe2brain.trade import value_picks as vp
from poe2brain.trade.cart import CartSlot, pob_cart_session, solve_joint_cart
from poe2brain.trade.socketables import (
    augment_effect_for,
    augment_slot_tokens,
    load_augment_catalog,
    open_socket_count,
    recommend_socketables,
)
from poe2brain.trade.stat_matcher import match_mod_line
from poe2brain.trade.trade2_client import Trade2Client, TradeSearchResponse
from poe2brain.trade.value_picks import (
    _classify_jewel_mod,
    _term_pattern,
    curate_shopping_list,
    curate_value_picks,
    verify_pinned_buy_links,
)

RATES = {"exalted": 1.0, "divine": 196.0, "chaos": 6.35}


def _raw(
    lid: str,
    *,
    price: float,
    currency: str = "exalted",
    name: str = "Storm Circle",
    base_type: str = "Sapphire Ring",
    mods: Sequence[str] = (),
    req_level: int = 60,
    seller: str | None = None,
    sockets: int = 0,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": lid,
        "rarity": "Rare",
        "name": name,
        "baseType": base_type,
        "typeLine": base_type,
        "ilvl": 80,
        "identified": True,
        "corrupted": False,
        "requirements": [{"name": "Level", "values": [[str(req_level), 0]]}],
        "explicitMods": list(mods),
    }
    if sockets:
        item["sockets"] = [{"group": 0, "type": "rune"} for _ in range(sockets)]
    return {
        "id": lid,
        "item": item,
        "listing": {
            "account": {"name": seller or f"seller_{lid}", "online": {}},
            "price": {"type": "~price", "amount": price, "currency": currency},
            "fee": 100,
        },
    }


def _client() -> Trade2Client:
    client = Trade2Client(http_client=Mock(), economy=Mock())
    client._resolve_currency_rates = Mock(return_value=(dict(RATES), RATES["divine"]))
    return client


# --- 1. Shopping-list currency provenance (CodeRabbit 4939914126) -----------------------------


def test_shopping_list_keeps_fallback_currency_provenance(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(vp, "load_offline_price_snapshot", lambda *_a, **_k: None)
    monkeypatch.setattr(vp, "_probe_exchange_rate_ex", lambda *_a, **_k: None)
    spec = [
        {
            "slot": "Ring 1",
            "raw_entries": [
                _raw("chaos_ring", price=1, currency="chaos", mods=["+80 to maximum Life"])
            ],
        }
    ]

    mixed = _client()
    mixed._resolve_currency_rates = Mock(return_value=({"exalted": 1.0, "divine": 196.0}, 196.0))
    rep = curate_shopping_list(spec, trade2_client=mixed)
    slot_warns = " ".join(rep.slots[0].warnings)
    assert "fallback currency rate(s) for chaos=10 Ex" in slot_warns
    assert not any("Live economy" in w for w in rep.warnings)

    complete = curate_shopping_list(spec, trade2_client=_client())
    assert not any("fallback" in w for w in complete.slots[0].warnings)
    assert complete.slots[0].top_picks[0].price_ex == pytest.approx(6.35)


# --- 2. Verified pinned_match_count == 1 buy links ------------------------------------------


def _fake_market_search(market: Mapping[str, Mapping[str, Any]], calls: list[dict[str, Any]]):
    def _search(body: Mapping[str, Any], **_kw: Any) -> TradeSearchResponse:
        calls.append(json.loads(json.dumps(body)))
        q = body["query"]
        stat_filters = [f for g in q.get("stats") or () for f in g["filters"]]
        lvl = (q.get("filters", {}).get("req_filters", {}).get("filters", {}) or {}).get("lvl")
        hits = []
        for lid, item in market.items():
            ok = all(
                f["id"] in item["stats"]
                and item["stats"][f["id"]] >= f["value"].get("min", -1e9)
                and item["stats"][f["id"]] <= f["value"].get("max", 1e9)
                for f in stat_filters
            )
            if lvl is not None:
                ok = ok and lvl["min"] <= item["lvl"] <= lvl["max"]
            if ok:
                hits.append(lid)
        return TradeSearchResponse(id="q", trade_url="https://x/q", total=len(hits), result=hits)

    return _search


def test_verify_pins_tightens_until_single_match_and_stops_on_rate_limit() -> None:
    mods = ["+80 to maximum Life", "+30% to Fire Resistance", "+25% to Cold Resistance"]
    life, fire, cold = (match_mod_line(m, "explicit").trade_ids[0] for m in mods)
    market = {
        "target": {"stats": {life: 80, fire: 30, cold: 25}, "lvl": 65},
        "twin_lvl": {"stats": {life: 80, fire: 30, cold: 25}, "lvl": 70},
        "twin_cold": {"stats": {life: 80, fire: 30, cold: 20}, "lvl": 65},
    }
    calls: list[dict[str, Any]] = []
    client = _client()
    client.search = Mock(side_effect=_fake_market_search(market, calls))

    rep = curate_value_picks(
        raw_entries=[_raw("target", price=5, mods=mods, req_level=65, seller="Twin#1")],
        category="accessory.ring",
        currency_rates=RATES,
        trade2_client=client,
        verify_pins=True,
        top_k=1,
    )
    pick = rep.top_picks[0]
    assert pick.pin_verified is True
    assert pick.pinned_match_count == 1
    assert len(calls) >= 2
    final_q = json.loads(parse_qs(urlparse(pick.buy_url).query)["q"][0])["query"]
    assert final_q["filters"]["trade_filters"]["filters"]["account"] == {"input": "Twin#1"}
    exact_ids = {f["id"] for f in final_q["stats"][0]["filters"] if "max" in f["value"]}
    assert cold in exact_ids or final_q["filters"]["req_filters"]["filters"]["lvl"]["max"] == 65

    limited = _client()
    limited.search = Mock(side_effect=TradeRateLimited(30))
    unpinned = pick.model_copy(update={"pin_verified": None, "pinned_match_count": None})
    out, warns, retry = verify_pinned_buy_links([unpinned], trade2_client=limited)
    assert out[0].pin_verified is None and out[0].buy_url == pick.buy_url
    assert "TradeRateLimited" in warns[0] and retry == 30


# --- 4. Required level, strict cross-currency cap, anti-brick filters -----------------------


def test_max_req_level_strict_chaos_cap_and_mod_base_filters() -> None:
    entries = [
        _raw("ok_1c", price=1, currency="chaos", mods=["Adds 17 to 27 Fire damage to Attacks"]),
        _raw("over_2c", price=2, currency="chaos", mods=["Adds 20 to 30 Fire damage to Attacks"]),
        _raw("lv70", price=3, req_level=70, mods=["Adds 18 to 28 Fire damage to Attacks"]),
        _raw(
            "thorns",
            price=3,
            mods=["Adds 18 to 28 Fire damage to Attacks", "12 to 20 Thorns damage"],
        ),
        _raw("no_offense", price=3, mods=["+80 to maximum Life"]),
        _raw(
            "bad_base",
            price=3,
            base_type="Iron Ring",
            mods=["Adds 19 to 29 Fire damage to Attacks"],
        ),
    ]
    rep = curate_value_picks(
        raw_entries=entries,
        category="accessory.ring",
        currency_rates=RATES,
        max_price_exalted=10,
        max_level=65,
        exclude_mods=["Thorns"],
        exclude_bases=["Iron Ring"],
        require_any_stat=["Adds # to # Fire damage to Attacks"],
        top_k=5,
    )
    assert [p.listing_id for p in rep.top_picks] == ["ok_1c"]
    assert any("2 chaos = 12.7 Ex" in w for w in rep.warnings)

    stale = _client().parse_listing(
        _raw("stale_2c", price=2, currency="chaos"), currency_rates={"exalted": 1.0, "chaos": 5.0}
    )
    assert stale is not None and stale.price_exalted == pytest.approx(10.0)
    rep_listings = curate_value_picks(
        listings=[stale], category="accessory.ring", currency_rates=RATES, max_price_exalted=10
    )
    assert rep_listings.top_picks == []
    assert any("2 chaos = 12.7 Ex" in w for w in rep_listings.warnings)

    pat = _term_pattern(["Fire", "+#% to Cold Resistance"])
    assert pat is not None
    assert pat.search("Adds 3 to 5 Fire damage") and pat.search("+25% to Cold Resistance")
    assert not pat.search("Bonfire Aura") and not pat.search("Firestorm")


# --- 6. Word-boundary jewel classification & zero-dead-mods ---------------------------------


def test_word_boundary_jewel_dead_mods_flag_and_zero_dead_mode() -> None:
    assert _classify_jewel_mod("12% increased Ignite Magnitude").elements == {"fire"}
    assert _classify_jewel_mod("+20% to Lightning Resistance").elements == frozenset()
    assert _classify_jewel_mod("8% increased Elemental Damage").elements == frozenset()
    assert _classify_jewel_mod("Bonfire Ward Charges").elements == frozenset()

    archetype = {"combat_family": "attack", "weapon_classes": ["crossbow"], "damage_type": "Fire"}
    clean = _raw(
        "clean_emerald",
        price=6,
        base_type="Emerald",
        mods=[
            "10% increased Damage with Crossbows",
            "8% increased Elemental Damage",
            "+12% to Lightning Resistance",
        ],
    )
    dirty = _raw(
        "dirty_emerald",
        price=1,
        base_type="Emerald",
        mods=[
            "10% increased Damage with Crossbows",
            "36% increased Lightning Damage",
            "12% increased Spell Damage",
        ],
    )
    flagged = curate_value_picks(
        raw_entries=[clean, dirty],
        category="jewel",
        build_archetype=archetype,
        currency_rates=RATES,
        top_k=2,
    )
    by_id = {p.listing_id: p for p in flagged.top_picks}
    assert by_id["clean_emerald"].dead_mods == []
    assert by_id["dirty_emerald"].dead_mods == [
        "36% increased Lightning Damage",
        "12% increased Spell Damage",
    ]
    assert "dead_mods" not in by_id["clean_emerald"].model_dump(mode="json")

    strict = curate_value_picks(
        raw_entries=[clean, dirty],
        category="jewel",
        build_archetype=archetype,
        currency_rates=RATES,
        zero_dead_mods=True,
        top_k=2,
    )
    assert [p.listing_id for p in strict.top_picks] == ["clean_emerald"]
    assert any("zero_dead_mods" in w for w in strict.warnings)


# --- 3/5/7. Joint cart, equip-order hazards, socketables ------------------------------------

BASE_STATS = {
    "FireResist": 60.0,
    "ColdResist": 76.0,
    "LightningResist": 76.0,
    "Str": 100.0,
    "ReqStr": 90.0,
    "Dex": 50.0,
    "ReqDex": 0.0,
    "Int": 30.0,
    "ReqInt": 0.0,
    "SpiritUnreserved": 10.0,
    "EffectiveDPS": 1000.0,
    "TotalEHP": 5000.0,
}
CONTRIB: dict[str, dict[str, float]] = {
    "Alpha Loop": {"EffectiveDPS": 300.0},
    "Beta Loop": {"FireResist": 20.0, "EffectiveDPS": 100.0},
    "Gamma Charm": {"Str": 50.0, "TotalEHP": 200.0},
    "Delta Bolt": {"EffectiveDPS": 500.0, "ReqStr!": 140.0},
}
RUNE_DPS = {
    "Greater Iron Rune": 100.0,
    "Greater Desert Rune": 60.0,
    "Soul Core of Citaqualotl": 200.0,
}


def _stats_for(texts: Sequence[str]) -> dict[str, float]:
    stats = dict(BASE_STATS)
    for text in texts:
        for name, delta in CONTRIB.items():
            if name in text:
                for key, val in delta.items():
                    if key.endswith("!"):
                        stats[key[:-1]] = max(stats[key[:-1]], val)
                    else:
                        stats[key] += val
        for rune in re.findall(r"^Rune: (.+)$", text, re.M):
            stats["EffectiveDPS"] += RUNE_DPS.get(rune, 0.0)
    return stats


class FakeCartEvaluator:
    def __init__(self) -> None:
        self.measured: list[list[str]] = []

    def measure(self, items: Sequence[Mapping[str, Any]]) -> Mapping[str, Any]:
        self.measured.append([it["slot"] for it in items])
        return {
            "stats": _stats_for([it["itemText"] for it in items]),
            "character": {"level": 65},
        }

    def diff_batch(self, items: Sequence[Mapping[str, Any]]) -> Mapping[str, Mapping[str, Any]]:
        return {it["id"]: {"ok": True, "after": _stats_for([it["itemText"]])} for it in items}


def _pob_rank(gains: Mapping[str, float]):
    return lambda items: {
        it["id"]: {"id": it["id"], "ok": True, "pctChange": {"EffectiveDPS": gains[it["id"]]}}
        for it in items
    }


def test_joint_cart_swaps_for_res_cap_plans_equip_order_and_socketables() -> None:
    shopping = [
        {
            "slot": "Ring 1",
            "raw_entries": [
                _raw("ring_dps", price=4, name="Alpha Loop", mods=["+10 to Dexterity"]),
                _raw("ring_res", price=5, name="Beta Loop", mods=["+20% to Fire Resistance"]),
            ],
            "pob_eval_fn": _pob_rank({"ring_dps": 30.0, "ring_res": 10.0}),
        },
        {
            "slot": "Amulet",
            "raw_entries": [
                _raw(
                    "amu_str",
                    price=3,
                    name="Gamma Charm",
                    base_type="Gold Amulet",
                    mods=["+50 to Strength"],
                ),
            ],
            "pob_eval_fn": _pob_rank({"amu_str": 5.0}),
        },
        {
            "slot": "Weapon 1",
            "category": "weapon.crossbow",
            "raw_entries": [
                _raw(
                    "xbow",
                    price=9,
                    name="Delta Bolt",
                    base_type="Dedalian Crossbow",
                    mods=["Adds 10 to 20 Physical Damage"],
                    sockets=2,
                ),
            ],
            "pob_eval_fn": _pob_rank({"xbow": 50.0}),
        },
    ]
    prices = {
        "Greater Iron Rune": 9.96,
        "Greater Desert Rune": 1.08,
        "Soul Core of Citaqualotl": 12.99,
    }
    evaluator = FakeCartEvaluator()
    rep = curate_shopping_list(
        shopping,
        currency_rates=RATES,
        joint_cart=True,
        socket_budget_ex=10.0,
        cart_evaluator=evaluator,
        socket_price_fn=prices.get,
    )
    cart = rep.joint_cart
    assert cart is not None and cart.feasible
    assert {c.slot: c.listing_id for c in cart.choices} == {
        "Ring 1": "ring_res",
        "Amulet": "amu_str",
        "Weapon 1": "xbow",
    }
    assert cart.swaps and cart.swaps[0].startswith("Ring 1: #1 Alpha Loop")
    assert cart.resistances["fire"] == pytest.approx(80.0)
    assert cart.dps_gain_pct == pytest.approx(60.0)
    assert rep.slots[0].top_picks[0].listing_id == "ring_res"
    assert rep.estimated_best_bundle_ex == pytest.approx(17.0)
    assert cart.equip_order.index("Amulet") < cart.equip_order.index("Weapon 1")
    assert rep.equip_order_warnings == [
        "Equip Gamma Charm Gold Amulet (Amulet) before Delta Bolt Dedalian Crossbow "
        "(Weapon 1): alone it leaves Strength requirement short by 40."
    ]

    (sock,) = rep.socketables
    assert sock.equip_slot == "Weapon 1" and sock.open_sockets == 2
    assert [o.name for o in sock.options[:2]] == ["Greater Iron Rune", "Greater Desert Rune"]
    iron = sock.options[0]
    assert iron.sockets_filled == 2 and iron.total_cost_ex == pytest.approx(19.92)
    assert iron.dps_gain_pct == pytest.approx(200.0 / 1500.0 * 100.0, abs=0.01)
    assert "Citaqualotl" not in {o.name for o in sock.options}
    assert sock.skipped_over_budget >= 1 and sock.skipped_unpriced > 0


def test_joint_cart_skips_unequippable_slots_and_reports_infeasible() -> None:
    class Rejecting(FakeCartEvaluator):
        def measure(self, items: Sequence[Mapping[str, Any]]) -> Mapping[str, Any]:
            if any(it["slot"] == "Jewel 1" for it in items):
                return {"rejection": "incompatible_slot"}
            return super().measure(items)

    def pick(lid: str, name: str) -> vp.CuratedValuePick:
        return vp.CuratedValuePick(
            rank=1,
            listing_id=lid,
            item_name=name,
            base_type="Ring",
            label=name,
            price_amount=1,
            price_currency="exalted",
            price_ex=1,
            stat_score=50,
            roll_percentile=50,
            value_score=50,
            why_best_value="x",
            buy_url="u",
            pob_item_text=f"Rarity: RARE\n{name}\nRing",
        )

    report, warns, chosen = solve_joint_cart(
        [
            CartSlot("Ring 1", "Ring 1", [pick("a", "Alpha Loop")]),
            CartSlot("Jewel", "Jewel 1", [pick("j", "Jewel Thing")]),
        ],
        Rejecting(),
    )
    assert chosen[1] is None and report.skipped_slots[0].startswith("Jewel")
    assert not report.feasible and "Fire Resistance 15% under cap" in report.violations
    assert warns == []


def FakeSlotService(active: str = "main") -> MagicMock:  # noqa: N802
    """BuildService double whose slot list tracks loads, clones, and deletions."""
    svc = MagicMock()
    svc.slots = {"main": True, active: True}
    svc.list_slots.side_effect = lambda: {
        "activeSlot": active,
        "slots": [{"slot": name} for name in svc.slots],
    }
    svc.load_build.side_effect = lambda _src, slot: svc.slots.setdefault(slot, True)
    svc.clone_slot.side_effect = lambda _src, slot, **_kw: svc.slots.setdefault(slot, True)
    svc.delete_slot.side_effect = lambda slot: svc.slots.pop(slot)
    return svc


def test_pob_cart_session_always_deletes_scratch_slot() -> None:
    svc = FakeSlotService()
    svc.measure_item_combination.side_effect = RuntimeError("boom")
    with pytest.raises(RuntimeError), pob_cart_session(build_service=svc, build_xml="<xml/>") as ev:
        ev.measure([])
    scratch = svc.load_build.call_args.kwargs["slot"]
    assert scratch.startswith("__joint_cart_")
    svc.delete_slot.assert_called_once_with(scratch)


def test_socketable_catalog_tokens_and_open_sockets_from_sqlite() -> None:
    catalog = {a.name: a for a in load_augment_catalog()}
    xbow = augment_slot_tokens("weapon.crossbow")
    assert {"crossbow", "martial weapon", "weapon"} <= xbow
    assert "18% increased Physical Damage" in augment_effect_for(
        catalog["Greater Iron Rune"].slot_effects, xbow
    )
    assert "+18% to Fire Resistance" in augment_effect_for(
        catalog["Greater Desert Rune"].slot_effects, augment_slot_tokens("armour.chest")
    )
    assert open_socket_count("Rarity: RARE\nX\nY\nSockets: S S\nRune: Iron Rune") == 1
    assert (
        recommend_socketables(
            [{"slot": "Helmet", "equip_slot": "Helmet", "item_text": "Rarity: RARE\nX\nY"}],
            evaluator=FakeCartEvaluator(),
            max_unit_price_ex=10,
            price_fn=lambda _n: 1.0,
        )
        == []
    )


# --- CLI / execute_trade_link forwarding (no MCP schema growth) -----------------------------


def test_cli_and_execute_trade_link_forward_phase2_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    from poe2brain.mcp import trade_tools

    real_execute = trade_tools.execute_trade_link
    captured: dict[str, Any] = {}
    monkeypatch.setattr(
        trade_tools, "execute_trade_link", lambda **kw: captured.update(kw) or {"top_picks": []}
    )
    res = CliRunner().invoke(
        app,
        [
            "trade",
            "picks",
            "-c",
            "armour.chest",
            "--max-req-level",
            "65",
            "--exclude-mods",
            "Thorns",
            "--exclude-bases",
            "Iron Ring",
            "--require-any-stat",
            "Fire damage to Attacks",
            "--zero-dead-mods",
            "--verify-pins",
            "--joint-cart",
            "--socket-budget",
            "10",
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    assert captured["max_level"] == 65
    assert captured["exclude_mods"] == ["Thorns"]
    assert captured["exclude_bases"] == ["Iron Ring"]
    assert captured["require_any_stat"] == ["Fire damage to Attacks"]
    assert captured["zero_dead_mods"] and captured["verify_pins"] and captured["joint_cart"]
    assert captured["socket_budget_ex"] == 10.0

    seen: dict[str, Any] = {}
    monkeypatch.setattr(
        vp,
        "curate_shopping_list",
        lambda specs, **kw: seen.update(kw) or vp.CuratedShoppingListReport(),
    )
    real_execute(
        shopping_list=[{"slot": "Ring 1", "raw_entries": []}],
        live=False,
        exclude_mods=["Thorns"],
        joint_cart=True,
        socket_budget_ex=5.0,
    )
    assert seen["exclude_mods"] == ["Thorns"] and seen["joint_cart"] is True
    assert seen["socket_budget_ex"] == 5.0 and seen["verify_pins"] is False


def test_joint_cart_real_pob2_scratch_slot_round_trip(shared_pob_service: Any) -> None:
    """Real PoB2: joint cart measures the combined rings in a scratch slot that is removed."""
    shared_pob_service.create_character("Sorceress", "Stormweaver", level=80, slot="p2_cart")
    shared_pob_service.set_gem_links(["Spark 20/20"], set_main=True, slot="p2_cart")
    build_xml = shared_pob_service.export_build(slot="p2_cart", fmt="xml")
    rep = curate_shopping_list(
        [
            {
                "slot": "Ring 1",
                "raw_entries": [
                    _raw("r1", price=5, mods=["72% increased Lightning Damage"]),
                    _raw("r1b", price=6, mods=["+40% to Fire Resistance"]),
                ],
            },
            {
                "slot": "Ring 2",
                "raw_entries": [_raw("r2", price=4, mods=["+45% to Cold Resistance"])],
            },
        ],
        from_build=build_xml,
        build_service=shared_pob_service,
        currency_rates=RATES,
        joint_cart=True,
    )
    cart = rep.joint_cart
    assert cart is not None and cart.evaluations >= 4
    assert {c.slot for c in cart.choices} == {"Ring 1", "Ring 2"}
    assert set(cart.resistances) == {"fire", "cold", "lightning"}
    # The ungeared Sorceress is uncapped, so the solver trades the DPS ring for fire res.
    assert {c.slot: c.listing_id for c in cart.choices}["Ring 1"] == "r1b"
    assert not cart.feasible and any(v.startswith("Fire Resistance") for v in cart.violations)
    assert rep.slots[0].top_picks[0].listing_id == "r1b"
    slots = json.dumps(shared_pob_service.list_slots())
    assert "__joint_cart_" not in slots


# --- CodeRabbit round 1 regressions ---------------------------------------------------------


def _cv_pick(lid: str, name: str, *, price: float = 1.0, text: str | None = None):
    return vp.CuratedValuePick(
        rank=1,
        listing_id=lid,
        item_name=name,
        base_type="Ring",
        label=name,
        price_amount=price,
        price_currency="exalted",
        price_ex=price,
        stat_score=50,
        roll_percentile=50,
        value_score=50,
        why_best_value="x",
        buy_url="https://www.pathofexile.com/trade2/search/poe2/Standard?q=%7B%7D",
        pob_item_text=text or f"Rarity: RARE\n{name}\nRing",
    )


class DeltaEvaluator:
    """Additive stat model keyed by item name substrings in PoB2 item text."""

    def __init__(self, base: Mapping[str, float], contrib: Mapping[str, Mapping[str, float]]):
        self.base = dict(base)
        self.contrib = contrib

    def measure(self, items: Sequence[Mapping[str, Any]]) -> Mapping[str, Any]:
        stats = dict(self.base)
        for it in items:
            for name, delta in self.contrib.items():
                if name in it["itemText"]:
                    for key, val in delta.items():
                        stats[key] = stats.get(key, 0.0) + val
        return {"stats": stats, "character": {"level": 65}}

    def diff_batch(self, items: Sequence[Mapping[str, Any]]) -> Mapping[str, Mapping[str, Any]]:
        return {}


def _base(fire: float = 75.0, cold: float = 75.0, light: float = 75.0) -> dict[str, float]:
    return {**BASE_STATS, "FireResist": fire, "ColdResist": cold, "LightningResist": light}


def test_measure_item_combination_rejects_duplicate_targets() -> None:
    from types import SimpleNamespace

    from poe2brain.pob.service import BuildService

    fake = SimpleNamespace(bridge=MagicMock())
    out = BuildService.measure_item_combination(
        fake, [{"slot": "Ring 1", "itemText": "a"}, {"slot": "Ring 1", "itemText": "b"}]
    )
    assert out == {"rejection": "duplicate_slot"}
    fake.bridge.call.assert_not_called()


def test_joint_cart_distinct_listings_pair_swaps_and_honest_statuses() -> None:
    shared = _cv_pick("A", "Alpha Loop")
    dup_rep, _, dup_chosen = solve_joint_cart(
        [CartSlot("Ring 1", "Ring 1", [shared]), CartSlot("Ring 2", "Ring 2", [shared])],
        DeltaEvaluator(_base(), {}),
    )
    assert dup_rep.status == "no_distinct_cart" and dup_chosen == [None, None]

    distinct_rep, _, _ = solve_joint_cart(
        [
            CartSlot("Ring 1", "Ring 1", [shared]),
            CartSlot("Ring 2", "Ring 2", [shared, _cv_pick("B", "Beta Loop")]),
        ],
        DeltaEvaluator(_base(), {}),
    )
    assert distinct_rep.feasible and [c.listing_id for c in distinct_rep.choices] == ["A", "B"]

    contrib = {
        "Xeno Loop": {"FireResist": -15.0, "ColdResist": 25.0},
        "Yarrow Loop": {"FireResist": 25.0, "ColdResist": -15.0},
    }
    slots = [
        CartSlot("Ring 1", "Ring 1", [_cv_pick("a0", "Plain A"), _cv_pick("x", "Xeno Loop")]),
        CartSlot("Ring 2", "Ring 2", [_cv_pick("b0", "Plain B"), _cv_pick("y", "Yarrow Loop")]),
        *(
            CartSlot(
                f"S{i}",
                f"Charm {i}",
                [_cv_pick(f"n{i}", f"N{i}"), _cv_pick(f"m{i}", f"M{i}", price=9)],
            )
            for i in range(1, 5)
        ),
    ]
    local, _, _ = solve_joint_cart(
        slots, DeltaEvaluator(_base(65, 65), contrib), max_evaluations=60
    )
    assert local.status == "feasible"
    assert {c.listing_id for c in local.choices} >= {"x", "y"} and len(local.swaps) == 2

    exhaustive, _, _ = solve_joint_cart(slots[:2], DeltaEvaluator(_base(65, 65), contrib))
    assert exhaustive.status == "feasible"

    budget_out, _, _ = solve_joint_cart(
        slots, DeltaEvaluator(_base(65, 65), contrib), max_evaluations=13
    )
    assert budget_out.status == "not_found" and not budget_out.feasible

    proven, _, _ = solve_joint_cart(slots[:2], DeltaEvaluator(_base(40, 65), contrib))
    assert proven.status == "infeasible"

    no_light = {k: v for k, v in _base().items() if k != "LightningResist"}
    unknown, _, _ = solve_joint_cart(
        [CartSlot("Ring 1", "Ring 1", [_cv_pick("a", "Alpha Loop")])], DeltaEvaluator(no_light, {})
    )
    assert unknown.status == "unmeasured" and not unknown.feasible
    assert unknown.unmeasured == ["LightningResist"]


def test_equip_order_omitted_when_no_safe_prefix_exists() -> None:
    contrib = {
        "Ring One": {"FireResist": -4.0, "ColdResist": -4.0, "LightningResist": 3.0},
        "Ring Two": {"FireResist": -4.0, "ColdResist": 3.0, "LightningResist": -4.0},
        "Amulet Three": {"FireResist": 3.0, "ColdResist": -4.0, "LightningResist": -4.0},
    }
    report, warns, _ = solve_joint_cart(
        [
            CartSlot("Ring 1", "Ring 1", [_cv_pick("r1", "Ring One")]),
            CartSlot("Ring 2", "Ring 2", [_cv_pick("r2", "Ring Two")]),
            CartSlot("Amulet", "Amulet", [_cv_pick("am", "Amulet Three")]),
        ],
        DeltaEvaluator(_base(80, 80, 80), contrib),
    )
    assert report.feasible and report.equip_order == []
    assert len(warns) == 1 and warns[0].startswith(
        "No safe equip order exists: after Ring One (Ring 1), every next pick fails a check"
    )


def test_pob_cart_session_restores_previously_active_slot() -> None:
    svc = FakeSlotService(active="mapping")
    svc.measure_item_combination.side_effect = RuntimeError("boom")
    with pytest.raises(RuntimeError), pob_cart_session(build_service=svc, build_xml="<x/>") as ev:
        ev.measure([])
    svc.bridge.call.assert_any_call("switch_slot", {"slot": "mapping", "createIfMissing": False})
    svc.delete_slot.assert_called_once()


def test_socketables_fill_none_placeholders_cap_raw_quotes_and_failed_simulation() -> None:
    from poe2brain.trade.socketables import _with_runes

    text = "\n".join(
        ["Rarity: RARE", "X", "Dedalian Crossbow", "Sockets: S S", "Rune: Iron Rune", "Rune: None"]
    )
    assert open_socket_count(text) == 1
    filled = _with_runes(text, ["Greater Desert Rune"])
    assert re.findall(r"^Rune: .+$", filled, re.M) == [
        "Rune: Iron Rune",
        "Rune: Greater Desert Rune",
    ]
    bare = _with_runes("A\nSockets: S S\nItem Level: 80", ["R1", "R2"])
    assert bare.splitlines() == ["A", "Sockets: S S", "Rune: R1", "Rune: R2", "Item Level: 80"]

    xbow = "Rarity: RARE\nDelta Bolt\nDedalian Crossbow\nSockets: S S"
    item = {
        "slot": "Weapon 1",
        "equip_slot": "Weapon 1",
        "item_text": xbow,
        "trade_category": "weapon.crossbow",
    }
    quotes = {"Greater Iron Rune": 10.004, "Greater Desert Rune": 0.0, "Greater Storm Rune": 1e-5}
    (rec,) = recommend_socketables(
        [item], evaluator=FakeCartEvaluator(), max_unit_price_ex=10, price_fn=quotes.get
    )
    names = {o.name for o in rec.options}
    assert "Greater Iron Rune" not in names and "Greater Desert Rune" not in names
    storm = next(o for o in rec.options if o.name == "Greater Storm Rune")
    assert storm.unit_price_ex == 1e-5 and storm.total_cost_ex > 0

    class NoBaseline(FakeCartEvaluator):
        def diff_batch(self, items: Sequence[Mapping[str, Any]]) -> Mapping[str, Mapping[str, Any]]:
            return {}

    (failed,) = recommend_socketables(
        [item],
        evaluator=NoBaseline(),
        max_unit_price_ex=10,
        price_fn={"Greater Storm Rune": 1.8}.get,
    )
    assert failed.options == [] and failed.simulation_error is not None

    class OneFails(FakeCartEvaluator):
        def diff_batch(self, items: Sequence[Mapping[str, Any]]) -> Mapping[str, Mapping[str, Any]]:
            rows = dict(super().diff_batch(items))
            rows.pop("Greater Desert Rune", None)
            return rows

    (partial,) = recommend_socketables(
        [item],
        evaluator=OneFails(),
        max_unit_price_ex=10,
        price_fn={"Greater Storm Rune": 1.8, "Greater Desert Rune": 1.1}.get,
    )
    assert [o.name for o in partial.options] == [
        "Greater Storm Rune"
    ] and partial.skipped_failed == 1
    assert partial.options[0].dps_gain_pct == 0.0


def test_pin_verification_requires_exact_results_and_keeps_rate_limit_delay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inexact = _client()
    inexact.search = Mock(
        return_value=TradeSearchResponse(
            id="q", trade_url="u", total=1, result=["target"], inexact=True
        )
    )
    rep = curate_value_picks(
        raw_entries=[_raw("target", price=5, mods=["+80 to maximum Life"])],
        category="accessory.ring",
        currency_rates=RATES,
        trade2_client=inexact,
        verify_pins=True,
        top_k=1,
    )
    assert rep.top_picks[0].pin_verified is False

    limited = _client()
    limited.search = Mock(side_effect=TradeRateLimited(30))
    rl = curate_value_picks(
        raw_entries=[_raw("target", price=5, mods=["+80 to maximum Life"])],
        category="accessory.ring",
        currency_rates=RATES,
        trade2_client=limited,
        verify_pins=True,
    )
    assert rl.retry_after_seconds == 30 and rl.top_picks[0].pin_verified is None

    monkeypatch.setattr(vp, "load_offline_price_snapshot", lambda *_a, **_k: None)
    shop = curate_shopping_list(
        [
            {"slot": "Ring 1", "raw_entries": [_raw("ra", price=2, mods=["+80 to maximum Life"])]},
            {"slot": "Ring 2", "raw_entries": [_raw("rb", price=2, mods=["+70 to maximum Life"])]},
        ],
        trade2_client=limited,
        verify_pins=True,
    )
    assert shop.retry_after_seconds == 30
    assert limited.search.call_count == 2  # one for the single-pick call above, one here
    assert any("1 later slot(s) left unverified" in w for w in shop.warnings)

    offline = curate_shopping_list(
        [{"slot": "Ring 1", "raw_entries": [_raw("ra", price=2, mods=["+80 to maximum Life"])]}],
        currency_rates=RATES,
        verify_pins=True,
    )
    assert any("pin verification skipped" in w for w in offline.warnings)


def test_live_shopping_owns_client_for_pin_verification(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.setenv("POE2_REALM", "international")
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    row = _raw("live_ring", price=3, mods=["+80 to maximum Life"])
    client = _client()
    client.search = Mock(
        return_value=TradeSearchResponse(
            id="q", trade_url="https://x/q", total=1, result=["live_ring"]
        )
    )
    client.fetch = Mock(side_effect=lambda ids, **_kw: [row for i in ids if i == "live_ring"])
    monkeypatch.setattr(vp, "Trade2Client", lambda: client)
    rep = curate_shopping_list([{"slot": "Ring 1", "category": "accessory.ring"}], verify_pins=True)
    pick = rep.slots[0].top_picks[0]
    assert pick.listing_id == "live_ring" and pick.pin_verified is True


def test_weighted_jewel_mods_are_not_mislabeled_dead() -> None:
    crit_id = match_mod_line("20% increased Critical Damage Bonus", "explicit").trade_ids[0]
    jewel = _raw(
        "crit_emerald",
        price=3,
        base_type="Emerald",
        mods=["10% increased Damage with Crossbows", "20% increased Critical Damage Bonus"],
    )
    rep = curate_value_picks(
        raw_entries=[jewel],
        category="jewel",
        stat_weights={crit_id: 2.0},
        build_archetype={
            "combat_family": "attack",
            "weapon_classes": ["crossbow"],
            "uses_crit": False,
        },
        currency_rates=RATES,
        zero_dead_mods=True,
    )
    assert [p.listing_id for p in rep.top_picks] == ["crit_emerald"]
    assert rep.top_picks[0].dead_mods == []


def test_category_slots_cart_only_candidates_and_bundle_estimate() -> None:
    assert vp._pob_slot_for_category("weapon.bow") == "Weapon 1"
    assert vp._pob_slot_for_category("armour.chest") == "Body Armour"
    assert vp._pob_slot_for_category("accessory.ring") is None
    assert vp._pob_slot_for_category("jewel") is None

    brick_row = {
        "ok": True,
        "pctChange": {"EffectiveDPS": 40.0},
        "before": {"FireResist": 75.0},
        "after": {"FireResist": 65.0},
    }

    def ring1_eval(items: Sequence[Mapping[str, Any]]) -> Mapping[str, Mapping[str, Any]]:
        rows = {
            "r1_good": {"ok": True, "pctChange": {"EffectiveDPS": 10.0}},
            "r1_brick": brick_row,
        }
        return {it["id"]: {"id": it["id"], **rows[it["id"]]} for it in items}

    shopping = [
        {
            "slot": "Ring 1",
            "raw_entries": [
                _raw("r1_good", price=2, name="Good Loop", mods=["+10 to Dexterity"], seller="A"),
                _raw("r1_brick", price=3, name="Brick Loop", mods=["+12 to Dexterity"], seller="A"),
            ],
            "pob_eval_fn": ring1_eval,
        },
        {
            "slot": "Ring 2",
            "raw_entries": [
                _raw("r2", price=2, name="Patch Loop", mods=["+10% to Fire Resistance"])
            ],
            "pob_eval_fn": _pob_rank({"r2": 5.0}),
        },
        {
            "slot": "bow",
            "raw_entries": [
                _raw(
                    "bw",
                    price=4,
                    name="Gale Song",
                    base_type="Recurve Bow",
                    mods=["+10 to Dexterity"],
                )
            ],
            "pob_eval_fn": _pob_rank({"bw": 20.0}),
        },
        {
            "slot": "Ring",
            "category": "accessory.ring",
            "raw_entries": [_raw("r3", price=1, name="Spare Loop", mods=["+5 to Dexterity"])],
        },
    ]
    standalone = curate_shopping_list(shopping[:1], currency_rates=RATES)
    assert [p.listing_id for p in standalone.slots[0].top_picks] == ["r1_good"]

    contrib = {
        "Good Loop": {"ColdResist": -5.0},
        "Brick Loop": {"FireResist": -10.0, "EffectiveDPS": 400.0},
        "Patch Loop": {"FireResist": 10.0},
    }
    rep = curate_shopping_list(
        shopping,
        currency_rates=RATES,
        joint_cart=True,
        cart_evaluator=DeltaEvaluator(_base(), contrib),
    )
    cart = rep.joint_cart
    assert cart is not None and cart.feasible
    chosen = {c.slot: c.listing_id for c in cart.choices}
    assert chosen == {"Ring 1": "r1_brick", "Ring 2": "r2", "bow": "bw"}
    assert {c.slot: c.equip_slot for c in cart.choices}["bow"] == "Weapon 1"
    assert rep.slots[0].top_picks[0].listing_id == "r1_brick"
    assert rep.slots[0].top_picks[0].standalone_compatible is False
    assert any(s.startswith("Ring (duplicate PoB2 target Ring 1") for s in cart.skipped_slots)

    # The same seller's stronger ring still wins the search with a partial fix, but it
    # cannot replace the safe solo option or change the price of the displayed bundle.
    partial = curate_shopping_list(
        shopping[:2],
        currency_rates=RATES,
        joint_cart=True,
        cart_evaluator=DeltaEvaluator(_base(), {**contrib, "Patch Loop": {"FireResist": 9.0}}),
    )
    assert partial.joint_cart is not None and partial.joint_cart.status == "infeasible"
    assert partial.joint_cart.choices[0].listing_id == "r1_brick"
    assert partial.joint_cart.total_price_ex == 5
    assert [p.listing_id for p in partial.slots[0].top_picks] == ["r1_good"]
    assert partial.estimated_best_bundle_ex == 4

    shared = _raw("same", price=5, name="Only Loop", mods=["+5 to Dexterity"])
    dup = curate_shopping_list(
        [
            {"slot": "Ring 1", "raw_entries": [shared]},
            {"slot": "Ring 2", "raw_entries": [shared]},
        ],
        currency_rates=RATES,
        joint_cart=True,
        cart_evaluator=DeltaEvaluator(_base(), {}),
    )
    assert dup.estimated_best_bundle_ex is None
    assert dup.joint_cart is not None and dup.joint_cart.status == "no_distinct_cart"


def test_cli_render_scopes_verdict_and_shows_na_gains(capsys: pytest.CaptureFixture[str]) -> None:
    from poe2brain.cli.trade_cmds import _render_curated_picks

    _render_curated_picks(
        {
            "league": "Standard",
            "total_slots": 0,
            "slots": [],
            "joint_cart": {
                "feasible": True,
                "status": "feasible",
                "total_price_ex": 5.0,
                "resistances": {"fire": 75.0},
                "dps_gain_pct": None,
                "ehp_gain_pct": 0.0,
                "skipped_slots": ["bow (Weapon 1 Swap: inactive set)"],
            },
            "socketables": [
                {
                    "item_label": "Bow",
                    "open_sockets": 1,
                    "options": [
                        {
                            "name": "Rune",
                            "sockets_filled": 1,
                            "total_cost_ex": 1.0,
                            "dps_gain_pct": None,
                            "ehp_gain_pct": 0.0,
                        }
                    ],
                }
            ],
        }
    )
    out = capsys.readouterr().out
    assert "OK for evaluated slots only" in out and "Not simulated: bow" in out
    assert "DPS N/A EHP +0.0%" in out and "(DPS N/A, EHP +0.0%)" in out


# --- Bilibili report (BV1LjCSzoEvr): broken Rare buy links & affix-free CN upgrade links ------


def _buy_query(pick: vp.CuratedValuePick) -> dict[str, Any]:
    return json.loads(parse_qs(urlparse(pick.buy_url).query)["q"][0])["query"]


def test_rare_buy_url_never_sends_name_or_priced_with_info_and_pins_pseudo_hits() -> None:
    fire, cold, strength = (
        match_mod_line(m, "explicit").trade_ids[0]
        for m in ("+30% to Fire Resistance", "+25% to Cold Resistance", "+20 to Strength")
    )
    rare = _raw(
        "res_ring",
        price=4,
        name="Doom Coil",
        mods=["+30% to Fire Resistance", "+25% to Cold Resistance", "+20 to Strength"],
    )
    res_pick = curate_value_picks(
        raw_entries=[rare],
        category="accessory.ring",
        stat_weights={"pseudo.pseudo_total_elemental_resistance": 1.0},
        currency_rates=RATES,
    ).top_picks[0]
    q = _buy_query(res_pick)
    assert "name" not in q and q["type"] == "Sapphire Ring"
    assert "sale_type" not in q["filters"]["trade_filters"]["filters"]
    pins = {f["id"]: f["value"]["min"] for f in q["stats"][0]["filters"]}
    assert pins == {fire: 30.0, cold: 25.0}

    attr_pick = curate_value_picks(
        raw_entries=[rare],
        category="accessory.ring",
        stat_weights={"pseudo.pseudo_total_strength": 1.0},
        currency_rates=RATES,
    ).top_picks[0]
    attr_pins = {f["id"]: f["value"]["min"] for f in _buy_query(attr_pick)["stats"][0]["filters"]}
    assert attr_pins == {strength: 20.0}

    panel_pick = curate_value_picks(
        raw_entries=[rare],
        category="accessory.ring",
        stat_weights={"ev": 1.0},
        currency_rates=RATES,
    ).top_picks[0]
    fallback_ids = {f["id"] for f in _buy_query(panel_pick)["stats"][0]["filters"]}
    assert len(fallback_ids) == 2 and fallback_ids <= {fire, cold, strength}

    unique = _raw(
        "uniq", price=4, name="Andvarius", base_type="Gold Ring", mods=["+20 to Strength"]
    )
    unique["item"]["rarity"] = "Unique"
    u_pick = curate_value_picks(raw_entries=[unique], currency_rates=RATES).top_picks[0]
    assert _buy_query(u_pick)["name"] == "Andvarius"


def _cn_link_query(url: str) -> dict[str, Any]:
    assert url.startswith("https://poe.game.qq.com/trade2/search/poe2/")
    return json.loads(parse_qs(urlparse(url).query)["q"][0])["query"]


def test_cn_upgrade_links_carry_pob2_weighted_filters(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    from poe2brain.config import CN_MARKET_URL, RealmUnavailableError
    from poe2brain.mcp import common, trade_tools
    from poe2brain.models.builds import SlotStatWeights, StatWeightEntry
    from poe2brain.upgrade_auditor import _build_prefilled_trade_url

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("POE2_REALM", "cn")
    life_id = match_mod_line("+80 to maximum Life", "explicit").trade_ids[0]
    svc = MagicMock()
    svc.compute_slot_trade_weights.return_value = SlotStatWeights(
        equipment_slot="Body Armour",
        weights=[StatWeightEntry(stat_id=life_id, stat_label="# to maximum Life", weight=2.0)],
    )
    monkeypatch.setattr(common, "get_build_service", lambda: svc)
    monkeypatch.setattr(common, "save_pob_slot_snapshot", lambda *_a, **_k: None)

    with pytest.raises(RealmUnavailableError) as exc_info:
        trade_tools.execute_find_upgrades(
            equip_slot="Body Armour", build_source="<PathOfBuilding/>"
        )
    svc.load_build.assert_called_once_with("<PathOfBuilding/>", slot="main")
    q = _cn_link_query(exc_info.value.trade_url or "")
    stat_ids = {f["id"] for g in q["stats"] for f in g["filters"]}
    assert life_id in stat_ids
    assert "PoB2" in exc_info.value.hint

    svc.reset_mock()
    with pytest.raises(RealmUnavailableError) as plain:
        trade_tools.execute_find_upgrades(equip_slot="Body Armour", slot="no_build_here")
    svc.compute_slot_trade_weights.assert_not_called()
    assert life_id not in json.dumps(_cn_link_query(plain.value.trade_url or ""))

    weighted = {
        "query": {
            "status": {"option": "securable"},
            "stats": [{"type": "weight", "filters": [{"id": life_id, "value": {"weight": 2}}]}],
            "filters": {"type_filters": {"filters": {"category": {"option": "armour.chest"}}}},
        },
        "sort": {"price": "asc"},
    }
    audit_url = _build_prefilled_trade_url("Conquerors of Wraeclast", weighted)
    assert audit_url != CN_MARKET_URL
    assert life_id in json.dumps(_cn_link_query(audit_url))


# --- CodeRabbit round 2 regressions ---------------------------------------------------------


def test_cart_session_skips_vanished_restore_and_reports_unconfirmed_cleanup() -> None:
    gone = FakeSlotService(active="mapping")
    with pob_cart_session(build_service=gone, build_xml="<x/>") as ev:
        del gone.slots["mapping"]
    assert ev.cleanup_warning is None
    assert not any(c.args[0] == "switch_slot" for c in gone.bridge.call.call_args_list)

    foreign = FakeSlotService(active="__joint_cart_other__")
    with pob_cart_session(build_service=foreign, build_xml="<x/>"):
        pass
    assert not any(c.args[0] == "switch_slot" for c in foreign.bridge.call.call_args_list)

    stuck = FakeSlotService()
    stuck.delete_slot.side_effect = OSError("socket closed")
    with pob_cart_session(build_service=stuck, build_xml="<x/>") as ev:
        pass
    assert ev.cleanup_warning is not None and "cleanup unconfirmed" in ev.cleanup_warning

    vanished = FakeSlotService()

    def _raise_after_pop(slot: str) -> None:
        vanished.slots.pop(slot)
        raise OSError("late reply lost")

    vanished.delete_slot.side_effect = _raise_after_pop
    with pob_cart_session(build_service=vanished, build_xml="<x/>") as ev:
        pass
    assert ev.cleanup_warning is None

    failing = FakeSlotService()
    failing.delete_slot.side_effect = OSError("socket closed")
    failing.measure_item_combination.side_effect = RuntimeError("simulation failed")
    with pytest.raises(RuntimeError, match="simulation failed") as exc_info:
        with pob_cart_session(build_service=failing, build_xml="<x/>") as ev:
            ev.measure([])
    assert any("cleanup unconfirmed" in note for note in exc_info.value.__notes__)


def test_joint_cart_prefers_fully_measured_carts_over_unknown_stats() -> None:
    class PartialEvaluator(DeltaEvaluator):
        def measure(self, items: Sequence[Mapping[str, Any]]) -> Mapping[str, Any]:
            res = dict(super().measure(items))
            if any("Blind Loop" in it["itemText"] for it in items):
                res["stats"] = {k: v for k, v in res["stats"].items() if k != "LightningResist"}
            return res

    lead, alt = _cv_pick("blind", "Blind Loop"), _cv_pick("seen", "Seen Loop", price=3)
    rep, _, chosen = solve_joint_cart(
        [CartSlot("Ring 1", "Ring 1", [lead, alt])], PartialEvaluator(_base(), {})
    )
    assert rep.status == "feasible" and chosen == [alt]

    short = {"Blind Loop": {"FireResist": -10.0}, "Seen Loop": {"FireResist": -10.0}}
    unknown, _, _ = solve_joint_cart(
        [CartSlot("Ring 1", "Ring 1", [lead, alt])], PartialEvaluator(_base(), short)
    )
    assert unknown.status == "unmeasured"


def test_equip_order_backtracks_and_never_certifies_unmeasured_steps() -> None:
    contrib = {
        "Alpha Band": {"FireResist": -5.0},
        "Beta Band": {"FireResist": -5.0, "ColdResist": 5.0},
        "Gamma Charm": {"FireResist": 5.0, "ColdResist": -10.0},
    }
    slots = [
        CartSlot("Ring 1", "Ring 1", [_cv_pick("a", "Alpha Band")]),
        CartSlot("Ring 2", "Ring 2", [_cv_pick("b", "Beta Band")]),
        CartSlot("Amulet", "Amulet", [_cv_pick("c", "Gamma Charm")]),
    ]
    report, warns, _ = solve_joint_cart(slots, DeltaEvaluator(_base(80, 80), contrib))
    assert report.feasible and report.equip_order == ["Ring 2", "Amulet", "Ring 1"]
    assert not any(w.startswith("No safe") for w in warns)

    class SingletonGap(DeltaEvaluator):
        def measure(self, items: Sequence[Mapping[str, Any]]) -> Mapping[str, Any]:
            res = dict(super().measure(items))
            if len(items) == 1:
                res["stats"] = {k: v for k, v in res["stats"].items() if k != "LightningResist"}
            return res

    gap_report, gap_warns, _ = solve_joint_cart(slots[:2], SingletonGap(_base(80, 80), {}))
    assert gap_report.feasible and gap_report.equip_order == []
    assert gap_warns[0].startswith("No equip order could be verified")
    assert "unmeasured LightningResist" in gap_warns[0]


def test_socket_quotes_must_match_identity_and_budget_must_be_finite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from poe2brain.trade import economy
    from poe2brain.trade.socketables import economy_price_fn

    quotes = {
        "Iron Rune": SimpleNamespace(id="greater-iron-rune", name="Greater Iron Rune", exalted=9.9),
        "Greater Iron Rune": SimpleNamespace(
            id="greater-iron-rune", name="Greater Iron Rune", exalted=9.9
        ),
    }

    client = Mock()
    monkeypatch.setattr(economy, "Poe2HttpClient", lambda: client)
    monkeypatch.setattr(
        economy.EconomyService, "get_price", lambda self, name, league: quotes.get(name)
    )
    with economy_price_fn("Standard") as price:
        assert price("Iron Rune") is None
        assert price("Greater Iron Rune") == 9.9
        assert price("Unknown Rune") is None
        client.close.assert_not_called()
    client.close.assert_called_once()

    item = {"slot": "W", "equip_slot": "Weapon 1", "item_text": "A\nB\nSockets: S"}
    for bad in (float("nan"), float("inf"), -1.0):
        with pytest.raises(ValueError, match="finite"):
            recommend_socketables(
                [item], evaluator=FakeCartEvaluator(), max_unit_price_ex=bad, price_fn=quotes.get
            )
    zero = recommend_socketables(
        [{**item, "trade_category": "weapon.crossbow"}],
        evaluator=FakeCartEvaluator(),
        max_unit_price_ex=0,
        price_fn=lambda _n: 1.0,
    )
    assert zero[0].options == [] and zero[0].skipped_over_budget > 0


def test_shopping_category_only_cart_only_slots_and_reserved_leads() -> None:
    bow = {
        "category": "bow",
        "raw_entries": [
            _raw(
                "bw", price=4, name="Gale Song", base_type="Recurve Bow", mods=["+10 to Dexterity"]
            )
        ],
        "pob_eval_fn": _pob_rank({"bw": 20.0}),
    }
    brick_row = {
        "ok": True,
        "pctChange": {"EffectiveDPS": 40.0},
        "before": {"FireResist": 75.0},
        "after": {"FireResist": 65.0},
    }
    ring_only_brick = {
        "slot": "Ring 1",
        "raw_entries": [_raw("r1_brick", price=3, name="Brick Loop", mods=["+12 to Dexterity"])],
        "pob_eval_fn": lambda items: {it["id"]: {"id": it["id"], **brick_row} for it in items},
    }
    patch_ring = {
        "slot": "Ring 2",
        "raw_entries": [_raw("r2", price=2, name="Patch Loop", mods=["+10% to Fire Resistance"])],
        "pob_eval_fn": _pob_rank({"r2": 5.0}),
    }
    contrib = {
        "Brick Loop": {"FireResist": -10.0, "EffectiveDPS": 400.0},
        "Patch Loop": {"FireResist": 10.0},
    }
    standalone = curate_shopping_list([ring_only_brick], currency_rates=RATES)
    assert standalone.slots[0].top_picks == []

    failed = curate_shopping_list(
        [ring_only_brick, patch_ring],
        currency_rates=RATES,
        joint_cart=True,
        cart_evaluator=DeltaEvaluator(_base(), {"Brick Loop": contrib["Brick Loop"]}),
    )
    assert failed.joint_cart is not None and failed.joint_cart.status == "infeasible"
    assert [c.listing_id for c in failed.joint_cart.choices] == ["r1_brick", "r2"]
    assert failed.joint_cart.total_price_ex == 5
    assert failed.slots[0].top_picks == []
    assert failed.estimated_best_bundle_ex is None and failed.estimated_best_bundle_div is None

    rep = curate_shopping_list(
        [bow, ring_only_brick, patch_ring],
        currency_rates=RATES,
        joint_cart=True,
        cart_evaluator=DeltaEvaluator(_base(), contrib),
    )
    cart = rep.joint_cart
    assert cart is not None and cart.feasible
    by_slot = {c.slot: (c.equip_slot, c.listing_id) for c in cart.choices}
    assert by_slot["bow"] == ("Weapon 1", "bw")
    assert by_slot["Ring 1"] == ("Ring 1", "r1_brick")
    assert rep.slots[1].top_picks[0].listing_id == "r1_brick"
    assert rep.estimated_best_bundle_ex == pytest.approx(9.0)

    a = _raw("A", price=2, name="Alpha Loop", mods=["+10 to Dexterity"])
    b = _raw("B", price=5, name="Beta Loop", mods=["+20% to Fire Resistance"])
    reserved = curate_shopping_list(
        [
            {"slot": "Ring 1", "raw_entries": [a, b], "pob_eval_fn": _pob_rank({"A": 9, "B": 1})},
            {"slot": "Ring", "raw_entries": [b], "pob_eval_fn": _pob_rank({"B": 1})},
        ],
        currency_rates=RATES,
        joint_cart=True,
        cart_evaluator=DeltaEvaluator(_base(fire=65), {"Beta Loop": {"FireResist": 20.0}}),
    )
    assert reserved.joint_cart is not None
    assert [c.listing_id for c in reserved.joint_cart.choices] == ["A"]
    assert reserved.slots[0].top_picks[0].listing_id == "A"
    assert reserved.slots[1].top_picks[0].listing_id == "B"
    assert reserved.estimated_best_bundle_ex == pytest.approx(7.0)


def test_shopping_list_default_level_cap_and_cn_weight_fallbacks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    from poe2brain.config import RealmUnavailableError, get_pob_slot_snapshot_path
    from poe2brain.mcp import common, trade_tools
    from poe2brain.models.builds import SlotStatWeights
    from poe2brain.pob.bridge import Pob2BridgeError

    seen: dict[str, Any] = {}
    monkeypatch.setattr(
        vp,
        "curate_shopping_list",
        lambda specs, **kw: seen.update(specs=specs) or vp.CuratedShoppingListReport(),
    )
    trade_tools.execute_trade_link(
        shopping_list=[
            {"slot": "Ring 1", "raw_entries": []},
            {"slot": "Ring 2", "raw_entries": [], "max_req_level": 70},
            {"slot": "Amulet", "raw_entries": [], "max_level": None},
        ],
        live=False,
        max_level=65,
    )
    assert [s.get("max_level") for s in seen["specs"]] == [65, None, None]
    assert seen["specs"][1]["max_req_level"] == 70

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("POE2_REALM", "cn")
    snap = get_pob_slot_snapshot_path("main")
    snap.parent.mkdir(parents=True, exist_ok=True)
    snap.write_text("<PathOfBuilding/>", encoding="utf-8")
    svc = MagicMock()
    svc.compute_slot_trade_weights.return_value = SlotStatWeights(equipment_slot="Helmet")
    monkeypatch.setattr(common, "get_build_service", lambda: svc)
    monkeypatch.setattr(common, "ensure_pob_slot_loaded", lambda *_a, **_k: True)

    with pytest.raises(RealmUnavailableError):
        trade_tools.execute_plan_upgrades(
            budgets=["10"], equip_slots=["Helmet"], objective="defence"
        )
    assert svc.compute_slot_trade_weights.call_args.kwargs["metric"] == "TotalEHP"

    svc.compute_slot_trade_weights.side_effect = Pob2BridgeError("daemon down")
    for call in (
        lambda: trade_tools.execute_find_upgrades(equip_slot="Helmet"),
        lambda: trade_tools.execute_plan_upgrades(budgets=["10"], equip_slots=["Helmet"]),
    ):
        with pytest.raises(RealmUnavailableError) as exc_info:
            call()
        assert (exc_info.value.trade_url or "").startswith("https://poe.game.qq.com/trade2/")


def test_cn_upgrade_links_survive_optional_snapshot_removal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    from poe2brain.config import RealmUnavailableError, get_pob_slot_snapshot_path
    from poe2brain.mcp import common, trade_tools

    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("POE2_REALM", "cn")
    snap = get_pob_slot_snapshot_path("main")
    snap.parent.mkdir(parents=True, exist_ok=True)
    snap.touch()
    svc = MagicMock()
    monkeypatch.setattr(common, "get_build_service", lambda: svc)
    load = Mock(side_effect=[False, FileNotFoundError(snap)])
    monkeypatch.setattr(common, "ensure_pob_slot_loaded", load)
    with pytest.raises(RealmUnavailableError) as find:
        trade_tools.execute_find_upgrades(equip_slot="Helmet")
    load.assert_called_once_with(svc, slot="main", require_existing=False)
    with pytest.raises(RealmUnavailableError) as plan:
        trade_tools.execute_plan_upgrades(budgets=["10"], equip_slots=["Helmet"])
    for err in (find, plan):
        query = _cn_link_query(err.value.trade_url or "")
        assert query["filters"]["type_filters"]["filters"]["category"]["option"] == "armour.helmet"
        assert "PoB2" not in err.value.hint
    svc.compute_slot_trade_weights.assert_not_called()

    with pytest.raises(ValueError, match="Unsupported objective"):
        trade_tools.execute_find_upgrades(equip_slot="Helmet", objective="invalid")
    svc.load_build.side_effect = FileNotFoundError("explicit.xml")
    with pytest.raises(FileNotFoundError, match="explicit.xml"):
        trade_tools.execute_find_upgrades(equip_slot="Helmet", build_source="explicit.xml")


def test_scratch_deletion_is_independent_of_failed_restore() -> None:
    svc = FakeSlotService(active="mapping")
    svc.bridge.call.side_effect = RuntimeError("mapping disappeared")
    with pob_cart_session(build_service=svc, build_xml="<x/>") as ev:
        pass
    scratch = svc.load_build.call_args.kwargs["slot"]
    svc.delete_slot.assert_called_once_with(scratch)
    assert scratch not in svc.slots
    assert ev.cleanup_warning and "mapping disappeared" in ev.cleanup_warning
    assert "may remain" not in ev.cleanup_warning

    svc.delete_slot.side_effect = OSError("delete failed")
    with pytest.raises(RuntimeError, match="simulation failed") as failure:
        with pob_cart_session(build_service=svc, build_xml="<x/>"):
            raise RuntimeError("simulation failed")
    notes = " ".join(failure.value.__notes__)
    assert "mapping disappeared" in notes and "delete failed" in notes


def test_exhaustive_cart_counts_only_uncached_measurements() -> None:
    slots = [
        CartSlot(f"S{i}", f"S{i}", [_cv_pick(f"{i}-{j}", f"Pick {i}-{j}") for j in range(n)])
        for i, n in enumerate((5, 4, 3, 2))
    ]
    limited = FakeCartEvaluator()
    report, _, _ = solve_joint_cart(slots, limited, max_evaluations=120)
    assert report.status == "not_found"
    assert report.evaluations == len(limited.measured) <= 120

    # One baseline, fourteen singletons and 120 distinct full carts. The first is cached.
    exact = FakeCartEvaluator()
    report, warnings, _ = solve_joint_cart(slots, exact, max_evaluations=135)
    assert report.status == "infeasible"
    assert report.evaluations == len(exact.measured) == 135
    assert not report.equip_order and "budget exhausted" in warnings[0]

    # A one-slot search has already measured all combinations during screening.
    single, _, _ = solve_joint_cart(slots[:1], FakeCartEvaluator(), max_evaluations=6)
    assert single.status == "infeasible" and single.evaluations == 6


def test_equip_order_never_certifies_a_rejected_cart() -> None:
    class RejectPair(FakeCartEvaluator):
        def measure(self, items: Sequence[Mapping[str, Any]]) -> Mapping[str, Any]:
            if len(items) == 2:
                return {"rejection": "invalid combination"}
            return super().measure(items)

    report, warnings, _ = solve_joint_cart(
        [CartSlot(s, s, [_cv_pick(s, s)]) for s in ("Ring 1", "Ring 2")], RejectPair()
    )
    assert report.status == "infeasible" and not report.equip_order
    assert "PoB2 rejection" in warnings[0]


def test_socket_limit_accounts_for_installed_copies_before_pricing() -> None:
    from poe2brain.trade.socketables import AugmentEntry

    item = {
        "equip_slot": "Weapon 1",
        "trade_category": "weapon.crossbow",
        "item_text": "Sockets: S S S S\nRune: First\nRune: None\nRune: Second",
    }
    catalog = [
        AugmentEntry(name, "Soul Core", 1, limit, {"Weapon": ["Adds damage"]})
        for name, limit in (("First", 1), ("Second", 2))
    ]
    price = Mock(return_value=3)
    (rec,) = recommend_socketables(
        [item], evaluator=FakeCartEvaluator(), max_unit_price_ex=5, price_fn=price, catalog=catalog
    )
    price.assert_called_once_with("Second")
    (option,) = rec.options
    assert rec.open_sockets == 2 and option.name == "Second"
    assert option.sockets_filled == 1 and option.total_cost_ex == 3


def test_socket_pricing_closes_owned_client_on_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from poe2brain.trade import economy

    client = Mock()
    monkeypatch.setattr(economy, "Poe2HttpClient", lambda: client)
    monkeypatch.setattr(economy.EconomyService, "get_price", Mock(side_effect=ValueError("quote")))
    bow = _raw("bow", base_type="Recurve Bow", price=2, sockets=1)
    with pytest.raises(ValueError, match="quote"):
        curate_shopping_list(
            [{"slot": "bow", "raw_entries": [bow]}],
            currency_rates=RATES,
            cart_evaluator=FakeCartEvaluator(),
            socket_budget_ex=5,
        )
    client.close.assert_called_once()


def test_discovery_fetch_delay_skips_pin_searches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POE2_REALM", "international")
    client = _client()
    client.search = Mock(
        side_effect=[
            TradeSearchResponse(id=lid, trade_url="https://x/q", total=1, result=[lid])
            for lid in ("first", "extra")
        ]
    )
    client.fetch = Mock(side_effect=[[_raw("first", price=3)], TradeRateLimited(47)])
    rep = vp.search_and_curate_picks(slot="Ring 1", trade2_client=client, verify_pins=True)
    assert rep.retry_after_seconds == 47 and client.search.call_count == 2
    (pick,) = rep.top_picks
    assert pick.listing_id == "first" and pick.pin_verified is None
    assert any("pin verification skipped" in w for w in rep.warnings)


def test_live_shopping_uses_same_equip_slot_for_solo_and_cart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from poe2brain.trade import link_builder

    monkeypatch.setenv("POE2_REALM", "international")
    build_link = Mock(wraps=link_builder.build_trade_link)
    monkeypatch.setattr(link_builder, "build_trade_link", build_link)
    client = _client()
    client.search = Mock(
        return_value=TradeSearchResponse(id="q", trade_url="https://x/q", total=1, result=["r"])
    )
    client.fetch = Mock(return_value=[_raw("r", price=3, mods=["+80 to maximum Life"])])
    svc = MagicMock()
    svc.bridge.call.return_value = {
        "results": [{"id": "r", "ok": True, "pctChange": {"EffectiveDPS": 10}}]
    }
    rep = curate_shopping_list(
        [{"slot": "Ring 1", "equip_slot": "right ring"}],
        trade2_client=client,
        build_service=svc,
        joint_cart=True,
        cart_evaluator=DeltaEvaluator(_base(), {}),
    )
    assert build_link.call_args.kwargs["slot"] == rep.slots[0].target_label == "Ring 1"
    assert svc.bridge.call.call_args.args[1]["items"][0]["targetSlot"] == "Ring 2"
    assert rep.joint_cart is not None and rep.joint_cart.choices[0].equip_slot == "Ring 2"
