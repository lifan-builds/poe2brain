# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from poe2brain.config import BUNDLED_DATA_DIR, DEFAULT_LEAGUE, get_gamedata_db_path
from poe2brain.knowledge.db import GamedataDB
from poe2brain.trade.arbitrage_orderbook import (
    DEFAULT_EXCHANGE_TRIANGLE_PAIRS,
    SPLINTER_OR_SHARD_SLUGS,
    ArbitrageMechanism,
    ArbitrageOpportunity,
    ArbitrageScanReport,
    ArbitrageTrapWarning,
    CompoundingLadderReport,
    CompoundingRung,
    ExecutionEffort,
    Lane,
    OrderBookQuote,
    compute_profit_per_10k_gold,
    estimate_alva_gold_per_unit,
    estimate_leg_gold,
    unit_exalted,
)
from poe2brain.trade.arbitrage_orderbook import (
    _divine_exalted as _divine_exalted,
)
from poe2brain.trade.arbitrage_orderbook import (
    _meets_volume_floor as _meets_volume_floor,
)
from poe2brain.trade.arbitrage_orderbook import (
    _positive_rate as _positive_rate,
)
from poe2brain.trade.arbitrage_orderbook import (
    _select_clean_offer as _select_clean_offer,
)
from poe2brain.trade.arbitrage_orderbook import (
    _spread_pct as _spread_pct,
)
from poe2brain.trade.arbitrage_orderbook import (
    build_compounding_ladder as _build_compounding_ladder,
)
from poe2brain.trade.arbitrage_orderbook import (
    scan_alva_spread_making as _scan_alva_spread_making,
)
from poe2brain.trade.arbitrage_orderbook import (
    scan_live_order_books_and_triangles as _scan_live_order_books_and_triangles,
)
from poe2brain.trade.arbitrage_recipes import (
    EMPIRICAL_CATALYST_REFORGE_WEIGHTS,
    TIERED_RUNE_BASES,
    load_emotion_ladder_slugs,
    resolve_entry_slug,
    scan_kalguuran_remnant_recipes,
)
from poe2brain.trade.arbitrage_recipes import (
    _deduplicate_traps as _deduplicate_traps,
)
from poe2brain.trade.arbitrage_recipes import (
    scan_cross_denomination_spreads as _scan_cross_denomination_spreads,
)
from poe2brain.trade.arbitrage_recipes import (
    scan_deterministic_conversions as _scan_deterministic_conversions,
)
from poe2brain.trade.arbitrage_recipes import (
    scan_fragment_and_splinter_sets as _scan_fragment_and_splinter_sets,
)
from poe2brain.trade.economy import EconomyService, _LeagueSnapshot
from poe2brain.trade.trade2_client import Trade2Client

__all__ = [
    "DEFAULT_EXCHANGE_TRIANGLE_PAIRS",
    "EMPIRICAL_CATALYST_REFORGE_WEIGHTS",
    "SPLINTER_OR_SHARD_SLUGS",
    "TIERED_RUNE_BASES",
    "ArbitrageMechanism",
    "ArbitrageOpportunity",
    "ArbitrageScanReport",
    "ArbitrageScanner",
    "ArbitrageTrapWarning",
    "CompoundingLadderReport",
    "CompoundingRung",
    "OrderBookQuote",
    "compute_profit_per_10k_gold",
    "estimate_alva_gold_per_unit",
    "estimate_leg_gold",
]


def _daily_drift(economy: EconomyService, league: str, as_of: float) -> float | None:
    """Compare hourly observations one day apart. Never substitute a seven-day change."""
    try:
        rows = economy.get_price_history("divine", league, days=2)["history"]
    except (httpx.HTTPError, OSError, KeyError, ValueError, RuntimeError):
        return None
    points = {}
    for row in rows:
        price, stamp = row["price_exalted"], row["timestamp"]
        if stamp is None or not _positive_rate(price):
            continue
        if isinstance(stamp, str):
            dt = datetime.fromisoformat(stamp)
            stamp = (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).timestamp()
        points[int(stamp // 3600)] = price
    latest = max(points, default=None)
    if latest is None or latest < int(as_of // 3600) - 1 or latest - 24 not in points:
        return None
    return _spread_pct(points[latest], points[latest - 24])


def _divine_indexes(snap: _LeagueSnapshot) -> tuple[float, float | None]:
    entry = snap.entries_by_id.get("divine")
    scout = entry.scout_exalted if entry else None
    ninja = entry.ninja_exalted if entry else None
    if not _positive_rate(ninja):
        ninja = snap.rates.ninja_divine_exalted
    return (
        scout if _positive_rate(scout) else _divine_exalted(snap),
        ninja if _positive_rate(ninja) else None,
    )


def _inflation_guard(scout: float, ninja: float | None, drift: float | None) -> bool:
    return (drift is not None and abs(drift) >= 10) or (
        ninja is not None and abs(scout - ninja) >= 0.05 * min(scout, ninja)
    )


def _cross_book_evidence(
    opportunities: list[ArbitrageOpportunity],
    traps: list[ArbitrageTrapWarning],
    pair_volumes: dict[str, float],
    inflation_guard: bool,
) -> None:
    # An aggregate item volume is not evidence of activity on two different books.
    for opp in opportunities:
        slug = opp.id.partition(":")[2]
        books = (f"{slug}/{opp.buy_denomination}", f"{slug}/{opp.sell_denomination}")
        volumes = {book: pair_volumes.get(book) for book in books}
        opp.leg_volumes_24h_div = volumes
        opp.min_leg_volume_divine = min(volumes.values()) if None not in volumes.values() else None
        opp.inflation_guard = inflation_guard
        if inflation_guard:
            note = "Div/Ex moved across VWAP windows. This spread may be inflation lag."
            opp.risk_notes.append(note)
            traps.append(
                ArbitrageTrapWarning(
                    kind="inflation_guard",
                    item_or_pair=slug,
                    explanation=note,
                    naive_apparent_spread_pct=opp.roi_pct,
                )
            )


def _craft_opportunity(result: dict[str, Any], div_ex: float) -> ArbitrageOpportunity:
    gem = result["kind"] == "gem_vaal"
    cost, profit = result["expected_cost_ex"], result["profit_ex"]
    materials = result["materials"]
    chance = result["hit_probability"]
    gold = (result["base_fee"] or 0) + result["material_gold"]
    steps = [f"Buy {result['base_type']}.", *[f"{n}x {key}" for key, n in materials.items()]]
    if gem:
        steps.append("Only on a corruption +1, apply Uncut Skill Gem Lv20 for Lv21 6L 20Q.")
    return ArbitrageOpportunity(
        id=f"{result['kind']}:{result['base_id']}",
        title=f"{result['base_type']} · {result['kind'].replace('_', ' ')}",
        mechanism=ArbitrageMechanism.GEM_VAAL if gem else ArbitrageMechanism.FINISHING,
        is_deterministic=chance == 1,
        inputs=[result["base_type"], *materials],
        outputs=["Lv21 6L 20Q" if gem else result["base_type"]],
        input_cost_exalted=cost,
        output_value_exalted=cost + profit,
        gross_profit_exalted=profit,
        gross_profit_divine=profit / div_ex,
        roi_pct=100 * profit / cost,
        units_traded_per_cycle=1 + sum(materials.values()),
        gold_per_cycle_est=gold,
        profit_ex_per_10k_gold=compute_profit_per_10k_gold(profit, gold),
        min_leg_volume_divine=None,
        execution_depth_status="listing_floor_unverified_sale",
        effort=ExecutionEffort(
            exchange_orders=len(materials) + (chance if gem else 0),
            whispers=int(result["base_fee"] is None),
            craft_clicks=2 + 2 * (sum(materials.values()) + (chance if gem else 0)),
        ),
        verification_receipt=result,
        steps=steps,
    )


class ArbitrageScanner:
    """Executable PoE2 Currency Exchange & Conversion Arbitrage Scanner.

    Fixes the core flaws of naive `poe2scout` vs `poe.ninja` spread comparisons:
    1. Strips numeraire index lag (`scout_divine_exalted` vs `ninja_divine_exalted`) before
       evaluating cross-denomination spreads, flagging illusory timestamp-lag spreads.
    2. Filters live `/api/trade2/exchange` offers to online/stocked accounts
       (`status_option="online"`), rejecting misclick stash tags and wide-spread shark traps.
    3. Accounts for Alva's per-unit Currency Exchange Gold tax (`gold_per_cycle_est` and
       `profit_ex_per_10k_gold`) so high-unit Exalted/Splinter churn is penalized accurately
       relative to low-unit Divine/Chaos/Omen/Key legs.
    4. Evaluates verified PoE2 deterministic & weighted-EV conversions against
       `data/poe2.sqlite` (`base_items`, `augments`, `runeforge_recipes`) and
       `data/ee2/ee2_remnants.json` while blocking impossible or legacy traps.
    """

    def __init__(
        self,
        *,
        economy: EconomyService | None = None,
        trade2: Trade2Client | None = None,
        db: GamedataDB | Path | str | None = None,
        remnants_path: Path | None = None,
    ) -> None:
        self._owns_economy = economy is None
        self._owns_trade2 = trade2 is None
        self.economy = economy or EconomyService()
        self.trade2 = trade2 or Trade2Client(economy=self.economy)
        self.db = db if isinstance(db, GamedataDB) else GamedataDB(db or get_gamedata_db_path())
        self.remnants_path = remnants_path or (BUNDLED_DATA_DIR / "ee2" / "ee2_remnants.json")

    def close(self) -> None:
        if self._owns_trade2:
            self.trade2.close()
        if self._owns_economy:
            self.economy.close()

    def __enter__(self) -> ArbitrageScanner:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def scan_all(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        min_volume_divine: float = 2.0,
        min_roi_pct: float = 5.0,
        max_investment_divine: float | None = None,
        max_gold_per_cycle: int | None = None,
        include_live_exchange: bool = True,
        exchange_pairs: Sequence[tuple[str, str]] = DEFAULT_EXCHANGE_TRIANGLE_PAIRS,
        verify_pair_history_top_n: int = 3,
        include_encounter_gated: bool = True,
        min_leg_volume_div: float = 150.0,
        lane: Lane | None = None,
        max_picks: int | None = None,
        pair_volumes_24h_div: dict[str, float] | None = None,
        divine_exalted_drift_24h_pct: float | None = None,
        light_crafts: Sequence[dict[str, Any]] = (),
        limit: int | None = None,
        force_refresh: bool = False,
    ) -> ArbitrageScanReport:
        snap = self.economy._ensure_snapshot(league, force_refresh=force_refresh)
        rates = snap.rates
        div_ex = _divine_exalted(snap)
        max_cost_ex = max_investment_divine * div_ex if max_investment_divine is not None else None

        div_entry = snap.entries_by_id.get("divine")
        scout_div_ex, ninja_div_ex = _divine_indexes(snap)
        lag_pct = _spread_pct(scout_div_ex, ninja_div_ex) if ninja_div_ex is not None else None

        if lane not in (None, "light_craft", "pure_exchange"):
            raise ValueError("lane must be light_craft or pure_exchange")
        if min_leg_volume_div < 0 or not math.isfinite(min_leg_volume_div):
            raise ValueError("min_leg_volume_div must be finite and nonnegative")
        # Explicit legacy limits request the wider research list, including ladder inputs.
        per_lane = max_picks if max_picks is not None else (limit if limit is not None else 3)
        if per_lane < 1:
            raise ValueError("max_picks must be positive")

        opportunities: list[ArbitrageOpportunity] = []
        order_books: list[OrderBookQuote] = []
        traps: list[ArbitrageTrapWarning] = []
        rejected: Counter[str] = Counter()
        craft_receipts = []
        drift = divine_exalted_drift_24h_pct
        if (
            lane != "light_craft"
            and drift is None
            and div_entry
            and div_entry.item_id
            and verify_pair_history_top_n
        ):
            drift = _daily_drift(self.economy, league, snap.fetched_at)
        inflation_guard = _inflation_guard(scout_div_ex, ninja_div_ex, drift)
        if lane != "light_craft":
            if include_live_exchange and exchange_pairs:
                order_books, live, warnings = self.scan_live_order_books_and_triangles(
                    league=league,
                    pairs=exchange_pairs,
                    snap=snap,
                )
                opportunities.extend(live)
                traps.extend(warnings)

            makers, warnings = self.scan_alva_spread_making(
                league=league,
                min_volume_divine=0,
                include_low_capital=max_investment_divine is None or max_investment_divine < 3,
                snap=snap,
            )
            opportunities.extend(makers)
            traps.extend(warnings)
            cross, warnings = self.scan_cross_denomination_spreads(
                league=league,
                pair_volumes_24h_div=pair_volumes_24h_div,
                divine_exalted_drift_24h_pct=drift,
                min_volume_divine=0,
                min_spread_pct=max(12.0, min_roi_pct),
                verify_pair_history_top_n=verify_pair_history_top_n,
                snap=snap,
            )
            opportunities.extend(cross)
            traps.extend(warnings)
        if lane != "pure_exchange":
            conversions, warnings = self.scan_deterministic_conversions(
                league=league,
                min_volume_divine=min_volume_divine,
                min_roi_pct=min_roi_pct,
                include_encounter_gated=include_encounter_gated,
                snap=snap,
            )
            opportunities.extend(conversions)
            traps.extend(warnings)
            sets, warnings = self.scan_fragment_and_splinter_sets(
                league=league,
                min_volume_divine=min_volume_divine,
                min_roi_pct=min_roi_pct,
                snap=snap,
            )
            opportunities.extend(sets)
            traps.extend(warnings)
            if light_crafts:
                from poe2brain.crafting.pool import ModPoolEngine
                from poe2brain.trade.economy_sources import crafting_prices_ex
                from poe2brain.trade.finishing import evaluate_light_craft

                market_prices = crafting_prices_ex(snap)
                with ModPoolEngine(db_path=self.db.db_path) as engine:
                    for play in light_crafts:
                        result = evaluate_light_craft(
                            engine, self.trade2, market_prices, snap, league=league, **play
                        )
                        craft_receipts.append(result)
                        if result.get("rejection"):
                            rejected[result["rejection"]] += 1
                        else:
                            opportunities.append(_craft_opportunity(result, div_ex))

        eligible = []
        floor = max(min_leg_volume_div, min_volume_divine)
        for opp in opportunities:
            if opp.lane == "pure_exchange":
                volumes = opp.leg_volumes_24h_div
                if pair_volumes_24h_div and opp.mechanism != ArbitrageMechanism.CROSS_DENOMINATION:
                    assets = list(volumes)
                    for index, asset in enumerate(assets):
                        pair = f"{assets[index - 1]}/{asset}"
                        if pair in pair_volumes_24h_div:
                            volumes[pair] = pair_volumes_24h_div[pair]
                if len(volumes) < 2 or not _meets_volume_floor(floor, *volumes.values()):
                    rejected[
                        "missing_leg_volume" if None in volumes.values() else "thin_market"
                    ] += 1
                    continue
                opp.min_leg_volume_divine = min(volumes.values())
                opp.verification_receipt = {
                    "volume_window_hours": 24,
                    "min_leg_volume_div": floor,
                    "depth": opp.execution_depth_status,
                }
            capital = opp.verification_receipt.get("completion_cost_ex", opp.input_cost_exalted)
            gold = opp.verification_receipt.get("completion_gold", opp.gold_fee_total)
            if opp.execution_depth_status == "insufficient_stock":
                rejected["insufficient_stock"] += 1
            elif opp.gross_profit_exalted <= 0 or opp.roi_pct < min_roi_pct:
                rejected["profit_or_roi"] += 1
            elif max_cost_ex is not None and capital > max_cost_ex + 1e-6:
                rejected["capital"] += 1
            elif max_gold_per_cycle is not None and gold > max_gold_per_cycle:
                rejected["gold"] += 1
            else:
                eligible.append(opp)

        eligible.sort(
            key=lambda o: (
                not o.inflation_guard,
                o.executable_in_hideout,
                o.profit_per_click_ex,
                o.estimated_div_per_hour,
                o.profit_ex_per_10k_gold,
            ),
            reverse=True,
        )
        counts: Counter[str] = Counter()
        cross_picks = 0
        picks = []
        for opp in eligible:
            cross_book = opp.mechanism == ArbitrageMechanism.CROSS_DENOMINATION
            if (
                counts[opp.lane] >= per_lane
                or (limit is not None and len(picks) >= limit)
                or (cross_book and cross_picks >= 8)
            ):
                rejected["pick_limit"] += 1
                continue
            cross_picks += int(cross_book)
            counts[opp.lane] += 1
            picks.append(opp)

        rules = [
            f"Require at least {floor:g} Div/day on both pure exchange legs.",
            "Cross-book candidates need independent 24h Div volumes for each item/quote book.",
            "VWAP and assumed maker margins are estimates. Check both live quotes and stock.",
            "Active time assumes 8s per order, 45s per whisper, 6s per reforge and 1s per "
            "craft click. Sale and order wait times are unknown.",
        ]

        return ArbitrageScanReport(
            league=league,
            divine_exalted=round(rates.divine_exalted, 4),
            chaos_exalted=rates.chaos_exalted,
            chaos_per_divine=rates.chaos_per_divine,
            scout_divine_exalted=round(scout_div_ex, 4),
            ninja_divine_exalted=round(ninja_div_ex, 4) if ninja_div_ex is not None else None,
            numeraire_lag_pct=lag_pct,
            max_investment_divine=max_investment_divine,
            max_gold_per_cycle=max_gold_per_cycle,
            opportunities=picks,
            rejection_counts=dict(rejected),
            inflation_guard=inflation_guard,
            divine_exalted_drift_24h_pct=drift,
            verification_receipt={
                "fetched_at": datetime.fromtimestamp(snap.fetched_at, UTC).isoformat(),
                "updated_at": snap.updated_at,
                "min_leg_volume_div": floor,
                "max_picks": per_lane,
                "candidates_evaluated": len(picks) + rejected.total(),
                "picks_by_lane": dict(counts),
                "books_checked": len(order_books),
                "light_crafts": craft_receipts,
            },
            order_books=order_books,
            trap_warnings=_deduplicate_traps(traps),
            execution_rules=rules,
        )

    scan = scan_all

    def scan_live_order_books_and_triangles(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        pairs: Sequence[tuple[str, str]] = DEFAULT_EXCHANGE_TRIANGLE_PAIRS,
        min_stock: int = 2,
        min_volume_divine: float = 0.0,
        snap: _LeagueSnapshot | None = None,
    ) -> tuple[list[OrderBookQuote], list[ArbitrageOpportunity], list[ArbitrageTrapWarning]]:
        return _scan_live_order_books_and_triangles(
            self.economy,
            self.trade2,
            league=league,
            pairs=pairs,
            min_stock=min_stock,
            min_volume_divine=min_volume_divine,
            snap=snap,
        )

    def scan_alva_spread_making(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        min_volume_divine: float = 150.0,
        assumed_maker_capture_pct: float = 6.0,
        include_low_capital: bool = False,
        snap: _LeagueSnapshot | None = None,
    ) -> tuple[list[ArbitrageOpportunity], list[ArbitrageTrapWarning]]:
        return _scan_alva_spread_making(
            self.economy,
            league=league,
            min_volume_divine=min_volume_divine,
            assumed_maker_capture_pct=assumed_maker_capture_pct,
            include_low_capital=include_low_capital,
            snap=snap,
        )

    def scan_cross_denomination_spreads(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        min_volume_divine: float = 15.0,
        min_spread_pct: float = 15.0,
        pair_volumes_24h_div: dict[str, float] | None = None,
        divine_exalted_drift_24h_pct: float | None = None,
        verify_pair_history_top_n: int = 3,
        snap: _LeagueSnapshot | None = None,
    ) -> tuple[list[ArbitrageOpportunity], list[ArbitrageTrapWarning]]:
        """Raw spread diagnostics before the scan's independent two-book liquidity gate."""
        snap = snap or self.economy._ensure_snapshot(league)
        opportunities, traps = _scan_cross_denomination_spreads(
            self.economy,
            league=league,
            min_volume_divine=min_volume_divine,
            min_spread_pct=min_spread_pct,
            verify_pair_history_top_n=verify_pair_history_top_n,
            snap=snap,
        )

        guard = _inflation_guard(*_divine_indexes(snap), divine_exalted_drift_24h_pct)
        _cross_book_evidence(opportunities, traps, pair_volumes_24h_div or {}, guard)
        return opportunities, traps

    def scan_deterministic_conversions(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        min_volume_divine: float = 0.2,
        min_roi_pct: float = 8.0,
        include_encounter_gated: bool = True,
        snap: _LeagueSnapshot | None = None,
    ) -> tuple[list[ArbitrageOpportunity], list[ArbitrageTrapWarning]]:
        return _scan_deterministic_conversions(
            self.economy,
            self.db,
            self.remnants_path,
            league=league,
            min_volume_divine=min_volume_divine,
            min_roi_pct=min_roi_pct,
            include_encounter_gated=include_encounter_gated,
            snap=snap,
        )

    def scan_fragment_and_splinter_sets(
        self,
        league: str = DEFAULT_LEAGUE,
        *,
        min_volume_divine: float = 1.0,
        min_roi_pct: float = 5.0,
        snap: _LeagueSnapshot | None = None,
    ) -> tuple[list[ArbitrageOpportunity], list[ArbitrageTrapWarning]]:
        return _scan_fragment_and_splinter_sets(
            self.economy,
            self.db,
            league=league,
            min_volume_divine=min_volume_divine,
            min_roi_pct=min_roi_pct,
            snap=snap,
        )

    def build_compounding_ladder(
        self,
        starting_exalted: float,
        gold_budget: int,
        target_divine: float,
        *,
        league: str = DEFAULT_LEAGUE,
        min_volume_divine: float = 0.8,
        min_leg_volume_div: float = 150.0,
        pair_volumes_24h_div: dict[str, float] | None = None,
        lane: Lane | None = None,
        max_picks: int | None = None,
        min_roi_pct: float = 4.0,
        max_investment_divine: float | None = None,
        max_gold_per_cycle: int | None = None,
        limit: int | None = None,
        deterministic_only: bool = False,
        include_live_exchange: bool = False,
        max_rungs: int = 10,
        force_refresh: bool = False,
    ) -> CompoundingLadderReport:
        """Chain executable hideout arbitrage & conversion rungs from a small starting bankroll
        (e.g. `250 Ex` = `~0.55 Div` + `80,000 Gold`) up to `target_divine` (e.g. `50+ Div`)
        while strictly respecting both per-step capital affordability AND Alva Gold tax limits.
        """
        if starting_exalted <= 0:
            raise ValueError("starting_exalted must be > 0")
        if gold_budget < 0:
            raise ValueError("gold_budget must be >= 0")
        if target_divine <= 0:
            raise ValueError("target_divine must be > 0")

        snap = self.economy._ensure_snapshot(league, force_refresh=force_refresh)
        div_ex = _divine_exalted(snap)

        full_scan = self.scan_all(
            league=league,
            min_volume_divine=min_volume_divine,
            min_roi_pct=min_roi_pct,
            max_investment_divine=max_investment_divine,
            max_gold_per_cycle=max_gold_per_cycle,
            min_leg_volume_div=min_leg_volume_div,
            pair_volumes_24h_div=pair_volumes_24h_div,
            lane=lane,
            max_picks=max_picks,
            include_live_exchange=include_live_exchange,
            include_encounter_gated=False,
            limit=200 if limit is None else limit,
            force_refresh=False,
        )
        return _build_compounding_ladder(
            full_scan.opportunities,
            starting_exalted=starting_exalted,
            gold_budget=gold_budget,
            target_divine=target_divine,
            divine_exalted=div_ex,
            chaos_exalted=snap.rates.chaos_exalted,
            league=league,
            deterministic_only=deterministic_only,
            max_rungs=max_rungs,
        )

    def _unit_exalted(self, currency: str, snap: _LeagueSnapshot) -> float | None:
        return unit_exalted(currency, snap)

    def _resolve_entry_slug(self, item_name: str, snap: _LeagueSnapshot) -> str | None:
        return resolve_entry_slug(item_name, snap)

    def _load_emotion_ladder_slugs(self, metadata_prefix: str) -> list[str]:
        return load_emotion_ladder_slugs(self.db, metadata_prefix)

    def _scan_kalguuran_remnant_recipes(
        self,
        snap: _LeagueSnapshot,
        *,
        min_volume_divine: float = 1.0,
    ) -> list[ArbitrageOpportunity]:
        return scan_kalguuran_remnant_recipes(
            self.db, self.remnants_path, snap, min_volume_divine=min_volume_divine
        )
