# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from typing import Any, Literal

from poe2brain.config import DEFAULT_LEAGUE, GameRealm, get_game_realm
from poe2brain.crafting import odds
from poe2brain.mcp import common
from poe2brain.trade.price_snapshot import resolve_crafting_prices


def execute_craft_mods(
    *,
    base: str,
    ilvl: int = 82,
    side: str | None = None,
    tag: str | None = None,
    min_tier: int | None = None,
    source_pool: str = "normal",
) -> dict[str, Any]:
    planner = common.get_crafting_planner()
    return planner.engine.list_mod_pool(
        base,
        ilvl=ilvl,
        side=side,
        tag=tag,
        min_tier=min_tier,
        source_pool=source_pool,
    )


def execute_craft_odds(
    *,
    base: str,
    ilvl: int = 82,
    lever: str | None = None,
    target: list[str] | str | None = None,
    omen: list[str] | str | None = None,
    block: list[str] | str | None = None,
    side_split: bool = False,
    simulate: int | None = None,
    sim_seed: int = 42,
    item_text: str | None = None,
    protect_existing_targets: bool = True,
    league: str = DEFAULT_LEAGUE,
    offline_prices: bool = False,
    compare_omens: bool = False,
) -> dict[str, Any]:
    return odds.execute_craft_odds(
        get_planner=common.get_crafting_planner,
        base=base,
        ilvl=ilvl,
        lever=lever,
        target=target,
        omen=omen,
        compare_omens=compare_omens,
        block=block,
        side_split=side_split,
        simulate=simulate,
        sim_seed=sim_seed,
        item_text=item_text,
        protect_existing_targets=protect_existing_targets,
        league=league,
        offline_prices=offline_prices,
    )


def compare_craft_routes(
    *,
    league: str,
    offline_prices: bool = False,
    finished_search: dict[str, Any] | None = None,
    finished_ex: float | None = None,
    semi_finished: dict[str, Any] | None = None,
    from_zero: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from poe2brain.config import CN_LEAGUE, CURRENT_LEAGUE, trade_league
    from poe2brain.crafting.decision import compare_route_costs
    from poe2brain.trade.link_builder import build_trade_link

    if trade_league(league).lower() not in (CURRENT_LEAGUE.lower(), "standard", CN_LEAGUE, "永久"):
        raise ValueError("Route comparisons require Softcore Trade.")
    market = None
    if finished_search is not None:
        if offline_prices:
            raise ValueError("Use finished_ex for an offline comparison.")
        if finished_ex is not None:
            raise ValueError("Choose a finished_search or a finished_ex quote.")
        if not (finished_search.get("weight_groups") or finished_search.get("weighted_stats")):
            raise ValueError("Provide weighted_stats or weight_groups for a finished search.")
        if any(finished_search.get(k) for k in ("exchange_have", "exchange_want", "adaptive")):
            raise ValueError("Use a fixed, weighted finished item search.")
        options = dict(finished_search)
        if weights := options.pop("weighted_stats", None):
            options["weight_groups"] = [
                dict(
                    stats=weights,
                    min=options.pop("min_weight", None),
                    max=options.pop("max_weight", None),
                ),
                *(options.get("weight_groups") or []),
            ]
        options.update(
            league=league,
            status="securable",
            buyout_only=True,
            securable=True,
            online=False,
            sort="price_asc",
            live=True,
            fetch_sample=10,
            trade2_client=common.get_trade2_client(),
        )
        search = build_trade_link(**options)
        asks = [row for row in search.sample_listings if row.sale_type == "securable"]
        best = min(asks, key=lambda row: row.price_exalted, default=None)
        finished_ex = best.price_exalted if best else None
        market = {
            "url": search.prefilled_url,
            "sample_size": len(asks),
            "listing_id": best.listing_id if best else None,
            "warnings": search.warnings,
        }
    return {
        **compare_route_costs(
            finished_ex=finished_ex, semi_finished=semi_finished, from_zero=from_zero
        ),
        "finished_sample": market,
    }


def execute_craft_plan(
    *,
    base: str | None = None,
    ilvl: int = 82,
    target: list[str] | str | None = None,
    flex: list[str] | str | None = None,
    jackpot: list[str] | str | None = None,
    block: list[str] | str | None = None,
    v2: bool = False,
    buy_exalted: float | Literal["live"] | None = None,
    sims: int = 3000,
    base_cost_exalted: float = 0.0,
    item_text: str | None = None,
    trade_url: str | None = None,
    league: str = DEFAULT_LEAGUE,
    offline_prices: bool = False,
    auto_target_slot: str | None = None,
    pob_slot: str = "main",
    max_targets: int = 2,
    exploit_mode: bool = False,
) -> dict[str, Any]:
    planner = common.get_crafting_planner()
    prices, pricing = resolve_crafting_prices(league, offline_only=offline_prices)
    flex_list = common._coerce_str_list(flex)
    jackpot_list = common._coerce_str_list(jackpot)
    block_list = common._coerce_str_list(block)
    use_v2 = bool(v2 or flex_list or jackpot_list)

    if buy_exalted == "live" and (
        offline_prices or auto_target_slot or use_v2 or item_text or base_cost_exalted or block_list
    ):
        raise ValueError("Live comparison needs a clean base and explicit target mods only.")

    if auto_target_slot and not use_v2:
        from poe2brain.crafting.auto_target import derive_auto_craft_targets

        svc = common.get_build_service()
        common.ensure_pob_slot_loaded(svc, slot=pob_slot, require_existing=True)
        auto_rep = derive_auto_craft_targets(
            svc,
            auto_target_slot,
            pob_slot=pob_slot,
            base_name=base,
            ilvl=ilvl,
            max_targets=max_targets,
            league=league,
            offline_prices=offline_prices,
            planner=planner,
            currency_prices_ex=prices,
            n_sims=sims,
            exploit_mode=exploit_mode,
        )
        out = auto_rep.plan.model_dump(mode="json")
        out.update(pricing)
        out["auto_target"] = {
            "equip_slot": auto_rep.equip_slot,
            "inferred_base": auto_rep.inferred_base,
            "base_slug": auto_rep.base_slug,
            "derived_targets": list(auto_rep.derived_targets),
            "derived_target_details": [
                d.model_dump(mode="json") for d in auto_rep.derived_target_details
            ],
            "weight_basis": [w.model_dump(mode="json") for w in auto_rep.weight_basis],
            "notes": list(auto_rep.notes),
        }
        if get_game_realm() == GameRealm.CN:
            out["league"] = None
        return out

    if not base:
        raise ValueError("Provide --base / base (or pass --auto-target-slot / auto_target_slot).")
    targets = common._coerce_str_list(target)
    if not targets and not flex_list:
        raise ValueError(
            "Provide at least one target modifier via --target/--want or --flex "
            "(or pass --auto-target-slot / auto_target_slot)."
        )

    # Guard against passing a removed lever name as a target accidentally
    for t in targets:
        t_low = t.lower()
        if "homogenis" in t_low or "homogeniz" in t_low or "recombinat" in t_low:
            planner.engine.resolve_lever(t)

    if item_text:
        from poe2brain.trade.item_parser import parse_clipboard_item

        starting_state = parse_clipboard_item(item_text)
    else:
        starting_state = None
    if use_v2:
        from poe2brain.crafting.hypergraph import plan_craft_v2

        plan_v2 = plan_craft_v2(
            planner.engine,
            base=base,
            ilvl=ilvl,
            want_mods=targets,
            flex_exprs=flex_list,
            jackpot_exprs=jackpot_list,
            blocked_mods=block_list,
            currency_prices_ex=prices,
            pricing=pricing,
            starting_state=starting_state,
            exploit_mode=exploit_mode,
            base_cost_ex=base_cost_exalted,
            buy_price_ex=buy_exalted,
            trade_url=trade_url,
            league=league,
            n_sims=sims,
            use_fallback_prices=True,
        )
        out = plan_v2.model_dump(mode="json")
        out.update(pricing)
        if get_game_realm() == GameRealm.CN:
            out["league"] = None
        return out

    market = None
    if buy_exalted == "live":
        from poe2brain.crafting.profit_pricing import quote_craft_market

        if (
            not prices
            or not pricing["price_source"].startswith("live_economy:")
            or common.get_economy_service().get_snapshot_freshness(league)["stale"]
        ):
            raise ValueError("No live crafting prices available for this league.")
        market = quote_craft_market(
            planner.engine, common.get_trade2_client(), base, ilvl, targets, league, prices
        )
        base_cost_exalted = market["base"]["median_exalted"]
        buy_exalted = market["finished"]["median_exalted"]
        trade_url = market["finished"]["trade_url"]
        if base_cost_exalted is None:
            raise ValueError("No comparable clean base listings. Supply a base cost and buy price.")

    plan = planner.plan_craft(
        base=base,
        ilvl=ilvl,
        target_mods=targets,
        currency_prices_ex=prices,
        blocked_mods=block_list or None,
        exploit_mode=exploit_mode,
        starting_state=starting_state,
        base_cost_ex=base_cost_exalted,
        buy_price_ex=buy_exalted,
        trade_url=trade_url,
        league=league,
        n_sims=sims,
        use_fallback_prices=market is None,
    )
    out = plan.model_dump(mode="json")
    if market is not None:
        out["market"] = market
    out.update(pricing)
    if get_game_realm() == GameRealm.CN:
        out["league"] = None
    return out


def poe2_craft_odds(
    base: str,
    ilvl: int = 82,
    lever: str | None = None,
    target: list[str] | str | None = None,
    omen: list[str] | str | None = None,
    block: list[str] | str | None = None,
    side_split: bool = False,
    simulate: int | None = None,
    item_text: str | None = None,
    protect_existing_targets: bool = True,
    offline_prices: bool = False,
    league: str = DEFAULT_LEAGUE,
    compare_omens: bool = False,
) -> dict[str, Any]:
    """Odds and omen costs."""
    return common._safe_tool_call(
        lambda: execute_craft_odds(
            base=base,
            ilvl=ilvl,
            lever=lever,
            target=target,
            omen=omen,
            compare_omens=compare_omens,
            block=block,
            side_split=side_split,
            simulate=simulate,
            item_text=item_text,
            protect_existing_targets=protect_existing_targets,
            offline_prices=offline_prices,
            league=league,
        )
    )


def poe2_craft_plan(
    base: str | None = None,
    target: list[str] | str | None = None,
    flex: list[str] | str | None = None,
    jackpot: list[str] | str | None = None,
    block: list[str] | str | None = None,
    v2: bool = False,
    ilvl: int = 82,
    buy_exalted: float | Literal["live"] | None = None,
    sims: int = 3000,
    base_cost_exalted: float = 0.0,
    item_text: str | None = None,
    offline_prices: bool = False,
    league: str = DEFAULT_LEAGUE,
    auto_target_slot: str | None = None,
    pob_slot: str = "main",
    max_targets: int = 2,
    exploit_mode: bool = False,
    compare_routes: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """buy_exalted=live uses Trade2. compare_routes takes finished_ex or weighted
    finished_search, semi_finished and from_zero. Each route needs base_ex, attempt_ex,
    success (joint probability), optional continue_chance, continue_ex and finish_ex.
    Replace probabilities with rolls (base and ilvl or item_text, targets and currencies)
    for one or two natural rolls. Include the second currency cost in continue_ex.
    """
    if compare_routes is not None:
        return common._safe_tool_call(
            lambda: compare_craft_routes(
                league=league, offline_prices=offline_prices, **compare_routes
            )
        )
    return common._safe_tool_call(
        lambda: execute_craft_plan(
            exploit_mode=exploit_mode,
            base=base,
            ilvl=ilvl,
            target=target,
            flex=flex,
            jackpot=jackpot,
            block=block,
            v2=v2,
            buy_exalted=buy_exalted,
            sims=sims,
            base_cost_exalted=base_cost_exalted,
            item_text=item_text,
            offline_prices=offline_prices,
            league=league,
            auto_target_slot=auto_target_slot,
            pob_slot=pob_slot,
            max_targets=max_targets,
        )
    )


def execute_scan_craft_profit(
    *,
    budget: str = "all",
    max_budget_divine: float | None = None,
    live_trade: bool = True,
    offline_prices: bool = False,
    max_trade_queries: int = 8,
    sims: int = 3000,
    league: str = DEFAULT_LEAGUE,
    full: bool = False,
) -> dict[str, Any]:
    norm_budget = budget.strip().lower()
    if norm_budget not in ("all", "low", "mid", "high"):
        raise ValueError(
            f"Unsupported budget tier {budget!r} (expected 'all', 'low', 'mid', or 'high')."
        )
    tier_arg: Literal["low", "mid", "high"] | None = (
        None if norm_budget == "all" else norm_budget  # type: ignore[assignment]
    )
    report = common.get_craft_profit_scanner().scan(
        league=league,
        budget_tier=tier_arg,
        max_budget_divine=max_budget_divine,
        live_economy=not offline_prices,
        live_trade=(live_trade and not offline_prices),
        max_trade_queries=max_trade_queries,
        n_sims=sims,
    )
    if full:
        return {**report.model_dump(mode="json"), "_payload_mode": "full"}
    from poe2brain.crafting.profit import format_craft_profit_slim

    return format_craft_profit_slim(report)


def poe2_scan_craft_profit(
    budget: Literal["all", "low", "mid", "high"] = "all",
    max_budget_divine: float | None = None,
    live_trade: bool = True,
    offline_prices: bool = False,
    max_trade_queries: int = 8,
    sims: int = 3000,
    league: str = DEFAULT_LEAGUE,
    full: bool = False,
) -> dict[str, Any]:
    """Rank crafts."""
    return common._safe_tool_call(
        lambda: execute_scan_craft_profit(
            budget=budget,
            max_budget_divine=max_budget_divine,
            live_trade=live_trade,
            offline_prices=offline_prices,
            max_trade_queries=max_trade_queries,
            sims=sims,
            league=league,
            full=full,
        )
    )


def execute_craft_next(
    *,
    item_text: str,
    target: list[str] | str | None = None,
    flex: list[str] | str | None = None,
    jackpot: list[str] | str | None = None,
    v2: bool = False,
    buy_exalted: float | None = None,
    base_cost_exalted: float | None = None,
    protect_existing: bool = True,
    max_options: int = 8,
    exploit_mode: bool = False,
    league: str = DEFAULT_LEAGUE,
    offline_prices: bool = False,
) -> dict[str, Any]:
    planner = common.get_crafting_planner()
    targets = common._coerce_str_list(target)
    flexes = common._coerce_str_list(flex)
    jackpots = common._coerce_str_list(jackpot)
    from poe2brain.crafting.next_step import recommend_craft_next

    report = recommend_craft_next(
        planner.engine,
        planner,
        item_text=item_text,
        target_mods=targets,
        flex_exprs=flexes,
        jackpot_exprs=jackpots,
        use_v2=v2,
        buy_price_ex=buy_exalted,
        base_cost_ex=base_cost_exalted,
        league=league,
        offline_prices=offline_prices,
        protect_existing=protect_existing,
        max_options=max_options,
        exploit_mode=exploit_mode,
    )
    return report.model_dump(mode="json")


def poe2_craft_next(
    item_text: str | None = None,
    target: list[str] | str | None = None,
    flex: list[str] | str | None = None,
    jackpot: list[str] | str | None = None,
    v2: bool = False,
    buy_exalted: float | None = None,
    base_cost_exalted: float | None = None,
    protect_existing: bool = True,
    max_options: int = 8,
    league: str = DEFAULT_LEAGUE,
    offline_prices: bool = False,
    session: str | None = None,
    base: str | None = None,
    ilvl: int | None = None,
    mods: list[str] | None = None,
    rarity: str | None = None,
    seed: int | None = None,
    apply: str | None = None,
    mod_index: int | None = None,
    exploit_mode: bool = False,
    undo: bool = False,
    omen: list[str] | str | None = None,
) -> dict[str, Any]:
    """Advice or practice."""

    def _run() -> dict[str, Any]:
        if session is not None:
            from poe2brain.crafting.practice import execute_practice

            return execute_practice(
                common.get_crafting_planner().engine,
                session=session,
                item_text=item_text,
                base=base,
                ilvl=ilvl,
                mods=mods,
                rarity=rarity,
                seed=seed,
                apply=apply,
                mod_index=mod_index,
                exploit_mode=exploit_mode,
                undo=undo,
                omens=common._coerce_str_list(omen),
            )
        if not item_text:
            raise ValueError("Provide item_text for advice or session for practice.")
        return execute_craft_next(
            item_text=item_text,
            target=target,
            flex=flex,
            jackpot=jackpot,
            v2=v2,
            buy_exalted=buy_exalted,
            base_cost_exalted=base_cost_exalted,
            protect_existing=protect_existing,
            max_options=max_options,
            exploit_mode=exploit_mode,
            league=league,
            offline_prices=offline_prices,
        )

    return common._safe_tool_call(_run)


def execute_craft_sweetspot(
    *,
    base: str,
    target: list[str] | str,
    lever: str = "Exalted Orb",
    min_ilvl: int = 1,
    max_ilvl: int = 84,
) -> dict[str, Any]:
    planner = common.get_crafting_planner()
    targets = common._coerce_str_list(target)
    from poe2brain.crafting.next_step import find_craft_sweetspot

    report = find_craft_sweetspot(
        planner.engine,
        base=base,
        target_mods=targets,
        lever_name=lever,
        min_ilvl=min_ilvl,
        max_ilvl=max_ilvl,
    )
    return report.model_dump(mode="json")


def poe2_craft_sweetspot(
    base: str,
    target: list[str] | str,
    lever: str = "Exalted Orb",
    min_ilvl: int = 1,
    max_ilvl: int = 84,
) -> dict[str, Any]:
    """Best item level."""
    return common._safe_tool_call(
        lambda: execute_craft_sweetspot(
            base=base,
            target=target,
            lever=lever,
            min_ilvl=min_ilvl,
            max_ilvl=max_ilvl,
        )
    )


def execute_craft_omens(
    *,
    league: str = DEFAULT_LEAGUE,
    offline_prices: bool = False,
    include_legacy: bool = True,
) -> dict[str, Any]:
    return odds.execute_craft_omens(
        league=league,
        offline_prices=offline_prices,
        include_legacy=include_legacy,
    )


def poe2_craft_semi_plan(
    slot: str,
    ilvl: int = 82,
    item_text: str | None = None,
    target_spec: dict[str, Any] | None = None,
    prices_ex: dict[str, float] | None = None,
) -> dict[str, Any]:
    """List active recipes or price a pasted item with label, bounds, retained and base_price."""
    from poe2brain.crafting.mdp_solver import PriceBook
    from poe2brain.crafting.synthesize import synthesize_expected_item
    from poe2brain.trade.finishing import evaluate_finishing_plan, semi_recipes
    from poe2brain.trade.item_parser import parse_clipboard_item

    def compute() -> dict[str, Any]:
        engine = common.get_crafting_planner().engine
        if not item_text:
            return semi_recipes(engine, slot, ilvl)
        if not target_spec:
            raise ValueError("Provide target_spec for a pasted item.")
        item = parse_clipboard_item(item_text)
        plan = evaluate_finishing_plan(
            engine, PriceBook.build(prices_ex, use_fallback_prices=False), item, target_spec
        )
        return {"plan": plan, "item_text": synthesize_expected_item(item, plan) if plan else None}

    return common._safe_tool_call(compute)


def poe2_craft_omens(
    league: str = DEFAULT_LEAGUE,
    offline_prices: bool = False,
    include_legacy: bool = True,
) -> dict[str, Any]:
    """Omen costs."""
    return common._safe_tool_call(
        lambda: execute_craft_omens(
            league=league,
            offline_prices=offline_prices,
            include_legacy=include_legacy,
        )
    )
