# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from typing import Any, Literal

from poe2brain.config import (
    DEFAULT_LEAGUE,
    normalize_league_name,
)
from poe2brain.knowledge.zh_aliases import require_text_for_socket_query
from poe2brain.mcp import common


def execute_price_history(
    query: str, *, league: str, days: int, category: str | None = None
) -> dict[str, Any]:
    require_text_for_socket_query(query)
    return common.get_economy_service().get_price_history(
        query, league=league, days=days, category=category
    )


def execute_market_replay(
    *,
    since: str | None = None,
    date: str | None = None,
    item: str | None = None,
    league: str = DEFAULT_LEAGUE,
    category: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    from poe2brain.trade.market_replay import load_market_archive, replay_market

    econ = common.get_economy_service()
    if not econ.remote_snapshot_manifest_url:
        raise ValueError("Remote market sync is disabled.")
    archive = load_market_archive(econ.http_client, econ.remote_snapshot_manifest_url)
    return replay_market(
        archive,
        league=normalize_league_name(league),
        since=since,
        date=date,
        item=item,
        category=category,
        limit=limit,
    )


def execute_market_economy(
    *,
    mode: Literal["auto", "rates", "quote", "scan", "boss_ev", "history", "replay"] = "auto",
    query: str | None = None,
    category: str | None = None,
    encounter: str | None = None,
    league: str = DEFAULT_LEAGUE,
    min_volume_divine: float = 5.0,
    limit: int = 20,
    days: int = 7,
    since: str | None = None,
    date: str | None = None,
    item: str | None = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Unified economy query: rates, item quote, 7d history, movers scan, daily replay, boss EV."""
    eff_mode = mode
    if eff_mode == "auto":
        if encounter is not None:
            eff_mode = "boss_ev"
        elif since is not None or date is not None or item is not None:
            eff_mode = "replay"
        elif query is not None and query.strip():
            q_low = query.strip().lower()
            eff_mode = "rates" if q_low in ("rates", "reference", "all") else "quote"
        else:
            eff_mode = "scan"

    if eff_mode == "boss_ev":
        econ = common.get_economy_service()
        return econ.compare_boss_ev(
            league=league,
            encounter=encounter,
            force_refresh=force_refresh,
        )

    if eff_mode == "replay":
        return execute_market_replay(
            since=since,
            date=date,
            item=item or query,
            league=league,
            category=category,
            limit=limit,
        )

    if eff_mode == "history":
        if not query or not query.strip():
            raise ValueError("Provide `query` for price history.")
        return execute_price_history(query, league=league, days=days, category=category)

    econ = common.get_economy_service()
    snap = econ._ensure_snapshot(league, force_refresh=force_refresh)
    rates = snap.rates
    freshness = econ.get_snapshot_freshness(league, snap=snap)

    if eff_mode == "rates":
        out_rates = rates.model_dump(mode="json")
        out_rates.update(freshness)
        return out_rates

    if eff_mode == "quote":
        if not query or not query.strip():
            raise ValueError("Provide `query` for a currency/item quote.")
        require_text_for_socket_query(query)
        quote = econ.get_price(query, league=league, category=category, snap=snap)
        if quote is None:
            raise KeyError(f"No market quote found for {query!r} in {league!r}.")
        out = quote.model_dump(mode="json")
        out["reference_rates"] = {
            "exalted": 1.0,
            "chaos_exalted": rates.chaos_exalted,
            "divine_exalted": rates.divine_exalted,
        }
        out.update(freshness)
        return out

    opps = econ.scan_market_opportunities(
        snap=snap,
        league=league,
        category=category,
        min_volume_divine=min_volume_divine,
        limit=limit,
    )
    out_scan: dict[str, Any] = {
        "league": league,
        "category": category,
        "min_volume_divine": min_volume_divine,
        "divine_exalted": rates.divine_exalted,
        "chaos_exalted": rates.chaos_exalted,
        "count": len(opps),
        "opportunities": [o.model_dump(mode="json") for o in opps],
    }
    out_scan.update(freshness)
    return out_scan


def poe2_market_economy(
    query: str | None = None,
    mode: Literal["auto", "rates", "quote", "scan", "boss_ev", "history", "replay"] = "auto",
    category: str | None = None,
    encounter: str | None = None,
    league: str = DEFAULT_LEAGUE,
    min_volume_divine: float = 5.0,
    limit: int = 20,
    days: int = 7,
    since: str | None = None,
    date: str | None = None,
    item: str | None = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Currency/item prices in Ex, market movers/spreads, daily replay, or pinnacle boss EV."""
    return common._safe_tool_call(
        lambda: execute_market_economy(
            mode=mode,
            query=query,
            category=category,
            encounter=encounter,
            league=league,
            min_volume_divine=min_volume_divine,
            limit=limit,
            days=days,
            since=since,
            date=date,
            item=item,
            force_refresh=force_refresh,
        )
    )


def execute_evaluate_upgrades(
    *,
    candidates: list[dict[str, Any]] | None = None,
    craft_plan: dict[str, Any] | None = None,
    shopping_list: dict[str, Any] | None = None,
    budget: str | float | int | None = None,
    dps_weight: float = 1.0,
    ehp_weight: float = 0.5,
    sort_by: Literal["composite", "dps_per_divine", "ehp_per_divine", "cost"] = "composite",
    farming_stage: Literal["day1", "early", "mid", "endgame"] = "mid",
    farming_div_per_hour: float | None = None,
    league: str = DEFAULT_LEAGUE,
    force_refresh: bool = False,
) -> dict[str, Any]:
    from poe2brain.trade.upgrade_ev import evaluate_upgrades

    return evaluate_upgrades(
        common.get_economy_service(),
        candidates=candidates,
        craft_plan=craft_plan,
        shopping_list=shopping_list,
        budget=budget,
        dps_weight=dps_weight,
        ehp_weight=ehp_weight,
        sort_by=sort_by,
        farming_stage=farming_stage,
        farming_div_per_hour=farming_div_per_hour,
        league=league,
        force_refresh=force_refresh,
    )


def poe2_evaluate_upgrades(
    candidates: list[dict[str, Any]] | None = None,
    craft_plan: dict[str, Any] | None = None,
    shopping_list: dict[str, Any] | None = None,
    budget: str | float | int | None = None,
    dps_weight: float = 1.0,
    ehp_weight: float = 0.5,
    sort_by: Literal["composite", "dps_per_divine", "ehp_per_divine", "cost"] = "composite",
    farming_stage: Literal["day1", "early", "mid", "endgame"] = "mid",
    farming_div_per_hour: float | None = None,
    league: str = DEFAULT_LEAGUE,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Rank upgrades, ingest `pob2` shopping-list/craft plan JSON, and estimate farming hours."""
    return common._safe_tool_call(
        lambda: execute_evaluate_upgrades(
            candidates=candidates,
            craft_plan=craft_plan,
            shopping_list=shopping_list,
            budget=budget,
            dps_weight=dps_weight,
            ehp_weight=ehp_weight,
            sort_by=sort_by,
            farming_stage=farming_stage,
            farming_div_per_hour=farming_div_per_hour,
            league=league,
            force_refresh=force_refresh,
        )
    )


def execute_farming_strategy(
    *,
    stage: str = "early",
    budget: str | float | int | None = None,
    focus: str = "balanced",
    league: str = DEFAULT_LEAGUE,
    force_refresh: bool = False,
    atlas_points: int | None = None,
) -> dict[str, Any]:
    from poe2brain.trade.farming import recommend_farming_strategies

    norm_stage = stage.strip().lower()
    if norm_stage not in ("day1", "early", "mid", "endgame"):
        raise ValueError(f"Unsupported stage {stage!r}; expected day1|early|mid|endgame.")
    norm_focus = focus.strip().lower()
    if norm_focus not in ("balanced", "steady", "jackpot", "speed"):
        raise ValueError(f"Unsupported focus {focus!r}; expected balanced|steady|jackpot|speed.")

    econ = common.get_economy_service()
    budget_ex: float | None = None
    if budget is not None:
        parsed = common.parse_unified_budget(budget)
        if parsed is not None:
            amt, unit = parsed
            if unit == "div":
                rates = econ.get_reference_rates(league, force_refresh=force_refresh)
                if rates.divine_exalted is None or rates.divine_exalted <= 0:
                    raise ValueError(f"Divine Orb rate is unavailable for {league!r}.")
                budget_ex = amt * float(rates.divine_exalted)
            else:
                budget_ex = amt

    return recommend_farming_strategies(
        econ,
        league=league,
        stage=norm_stage,  # type: ignore[arg-type]
        budget_exalted=budget_ex,
        focus=norm_focus,  # type: ignore[arg-type]
        force_refresh=force_refresh,
        atlas_points=atlas_points,
    )


def poe2_farming_strategy(
    stage: Literal["day1", "early", "mid", "endgame"] = "early",
    budget: str | float | int | None = None,
    focus: Literal["balanced", "steady", "jackpot", "speed"] = "balanced",
    league: str = DEFAULT_LEAGUE,
    force_refresh: bool = False,
    atlas_points: int | None = None,
) -> dict[str, Any]:
    """Rank PoE2 league-start & Atlas farming strategies with live economy prices."""
    return common._safe_tool_call(
        lambda: execute_farming_strategy(
            stage=stage,
            budget=budget,
            focus=focus,
            league=league,
            force_refresh=force_refresh,
            atlas_points=atlas_points,
        )
    )


def execute_scan_arbitrage(
    *,
    budget: str | float | None = None,
    gold: int | None = None,
    min_volume_divine: float = 2.0,
    min_roi_pct: float = 5.0,
    max_investment_divine: float | None = None,
    max_gold_per_cycle: int | None = None,
    starting_exalted: float | None = None,
    gold_budget: int | None = None,
    target_divine: float | None = None,
    live_books: bool = True,
    include_encounter_gated: bool = True,
    limit: int | None = None,
    force_refresh: bool = False,
    league: str = DEFAULT_LEAGUE,
    chain: list[str] | None = None,
    min_leg_volume_div: float = 150.0,
    lane: Literal["pure_exchange"] | None = None,
    max_picks: int | None = None,
    pair_volumes_24h_div: dict[str, float] | None = None,
) -> dict[str, Any]:
    scanner = common.get_arbitrage_scanner()
    parsed_budget = common.parse_unified_budget(budget)
    is_ladder = starting_exalted is not None or gold_budget is not None or target_divine is not None

    if chain is not None:
        from poe2brain.trade.arbitrage_orderbook import evaluate_chain

        if is_ladder:
            raise ValueError("Use chain separately from ladder parameters. Size it with budget.")
        if (
            lane is not None
            or max_picks is not None
            or limit is not None
            or max_investment_divine is not None
            or max_gold_per_cycle is not None
            or min_roi_pct != 5.0
            or not include_encounter_gated
        ):
            raise ValueError(
                "A chain quotes a single route. Use budget and gold instead of scan filters."
            )
        return evaluate_chain(
            scanner.economy,
            scanner.trade2,
            chain,
            league=league,
            budget=parsed_budget,
            gold=gold,
            live_books=live_books,
            pair_volumes_24h_div=pair_volumes_24h_div,
            min_leg_volume_div=max(min_leg_volume_div, min_volume_divine),
            force_refresh=force_refresh,
        )

    snap = None
    if parsed_budget is not None and (
        (is_ladder and starting_exalted is None)
        or (not is_ladder and max_investment_divine is None)
    ):
        amt, unit = parsed_budget
        if unit != ("ex" if is_ladder else "div"):
            from poe2brain.trade.arbitrage_orderbook import _divine_exalted

            snap = scanner.economy._ensure_snapshot(league, force_refresh=force_refresh)
            div_ex = _divine_exalted(snap)
            amt = amt * div_ex if is_ladder else amt / div_ex
        if is_ladder:
            starting_exalted = amt
        else:
            max_investment_divine = amt

    if is_ladder:
        eff_gold = (
            gold_budget if gold_budget is not None else (gold if gold is not None else 80_000)
        )
        eff_target_div = target_divine if target_divine is not None else 50.0
        ladder = scanner.build_compounding_ladder(
            starting_exalted=starting_exalted if starting_exalted is not None else 250.0,
            snap=snap,
            gold_budget=eff_gold,
            target_divine=eff_target_div,
            league=league,
            min_volume_divine=min_volume_divine,
            min_leg_volume_div=min_leg_volume_div,
            pair_volumes_24h_div=pair_volumes_24h_div,
            lane=lane,
            max_picks=max_picks,
            min_roi_pct=min_roi_pct,
            max_investment_divine=max_investment_divine,
            max_gold_per_cycle=max_gold_per_cycle,
            limit=limit,
            include_live_exchange=live_books,
            force_refresh=force_refresh,
        )
        return ladder.model_dump(mode="json")

    eff_max_gold = max_gold_per_cycle if max_gold_per_cycle is not None else gold

    report = scanner.scan_all(
        min_leg_volume_div=min_leg_volume_div,
        lane=lane,
        max_picks=max_picks,
        pair_volumes_24h_div=pair_volumes_24h_div,
        league=league,
        min_volume_divine=min_volume_divine,
        min_roi_pct=min_roi_pct,
        max_investment_divine=max_investment_divine,
        snap=snap,
        max_gold_per_cycle=eff_max_gold,
        include_live_exchange=live_books,
        include_encounter_gated=include_encounter_gated,
        limit=limit,
        force_refresh=force_refresh,
    )
    return report.model_dump(mode="json")


def poe2_scan_arbitrage(
    budget: str | float | None = None,
    gold: int | None = None,
    min_volume_divine: float = 2.0,
    min_roi_pct: float = 5.0,
    max_investment_divine: float | None = None,
    max_gold_per_cycle: int | None = None,
    starting_exalted: float | None = None,
    gold_budget: int | None = None,
    target_divine: float | None = None,
    live_books: bool = True,
    include_encounter_gated: bool = True,
    limit: int | None = None,
    league: str = DEFAULT_LEAGUE,
    force_refresh: bool = False,
    open_browser: bool = False,
    chain: list[str] | None = None,
    min_leg_volume_div: float = 150.0,
    lane: Literal["pure_exchange"] | None = None,
    max_picks: int | None = None,
    pair_volumes_24h_div: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Scan currency exchange arbitrage, conversion spreads, currency chains or Gold ladders."""
    return common._safe_tool_call(
        lambda: execute_scan_arbitrage(
            chain=chain,
            budget=budget,
            min_leg_volume_div=min_leg_volume_div,
            lane=lane,
            max_picks=max_picks,
            pair_volumes_24h_div=pair_volumes_24h_div,
            gold=gold,
            min_volume_divine=min_volume_divine,
            min_roi_pct=min_roi_pct,
            max_investment_divine=max_investment_divine,
            max_gold_per_cycle=max_gold_per_cycle,
            starting_exalted=starting_exalted,
            gold_budget=gold_budget,
            target_divine=target_divine,
            live_books=live_books,
            include_encounter_gated=include_encounter_gated,
            limit=limit,
            force_refresh=force_refresh,
            league=league,
        ),
        open_browser=open_browser or None,
    )
