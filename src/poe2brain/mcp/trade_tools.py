# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Literal

from poe2brain.config import (
    CN_MARKET_URL,
    DEFAULT_LEAGUE,
    GameRealm,
    RealmUnavailableError,
    get_game_realm,
    normalize_league_name,
    trade_league,
)
from poe2brain.knowledge.zh_aliases import require_text_for_socket_query
from poe2brain.mcp import common
from poe2brain.mcp.core_tools import poe2_trade_link as poe2_trade_link
from poe2brain.models.trade import BudgetObjective, BudgetOffer

if TYPE_CHECKING:
    from poe2brain.pob import LiveSlotUpgradeReport


def __getattr__(name: str) -> Any:
    if name == "split_multi_item_clipboard_dump":
        from poe2brain.trade.item_parser import split_multi_item_clipboard_dump

        return split_multi_item_clipboard_dump
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def require_live_market(
    league: str,
    *,
    query: str = "",
    category: str | None = None,
    item_text: str | None = None,
    roll_tolerance: float = 0.9,
    equip_slot: str | None = None,
    max_price: float | None = None,
    min_spirit: int = 0,
    stats: list[str] | None = None,
    planning: bool = False,
    weights: Mapping[str, float] | None = None,
) -> None:
    """Give CLI and MCP a browser search for the requested item without fetching prices.

    `weights` (PoB2 slot weights from a loaded build) become the CN link's weighted filters.
    """
    if get_game_realm() != GameRealm.CN:
        return
    from poe2brain.i18n.resolver import resolve_entity
    from poe2brain.models.enums import ItemRarity
    from poe2brain.trade.item_parser import parse_clipboard_item
    from poe2brain.trade.link_builder import (
        CN_LOGIN_GUIDE,
        build_prefilled_trade_url,
        build_trade_link,
        cn_exchange_name,
    )
    from poe2brain.trade.stat_matcher import build_item_trade_query

    hint = CN_LOGIN_GUIDE
    item = parse_clipboard_item(item_text) if item_text and "\n" in item_text else None
    currency = (
        cn_exchange_name(item.base_type)
        if item and item.rarity == ItemRarity.CURRENCY and item.base_type
        else None
    )
    if item and not currency:
        payload = build_item_trade_query(item, roll_tolerance=roll_tolerance)
        url = build_prefilled_trade_url(league, payload)
        hint += " 这是相似装备的立即购买搜索，可用 poe2 pob eval-item 本地对比。"
    else:
        options: dict[str, Any] = {}
        name = currency or (item_text or query).strip()
        if name.lower() in {"rates", "reference", "all"}:
            options.update(exchange_want="divine", exchange_have="exalted")
            hint += " 查看神圣石兑崇高石，其他通货请在网页切换。"
        elif name:
            unique = resolve_entity(name, category="unique")
            if category == "unique" or (unique and category != "base"):
                options["unique_name"] = unique or name
            elif category != "base" and (currency := cn_exchange_name(name)):
                payment = "神圣石" if currency == "崇高石" else "崇高石"
                options.update(exchange_want=currency, exchange_have=payment)
                hint += f" 用{payment}兑换{currency}，可在网页切换支付通货。"
            else:
                options["base_type"] = name
                if category == "base":
                    options.update(rarity="normal", min_ilvl=80)
        else:
            options.update(
                category=equip_slot,
                max_price=max_price,
                stats=stats,
                min_spirit=min_spirit or None,
                weighted_stats=dict(weights) if weights else None,
            )
            if weights:
                hint += " 已按 PoB2 配装权重筛选词缀。"
        link = build_trade_link(league=league, live=False, **options)
        url = link.trade_url
        if link.mode == "search":
            hint += " 请核对立即购买挂单。"
    if item_text and "无法交易" in item_text:
        hint += " 原物品无法交易。"
    if planning:
        if equip_slot:
            hint += f" 此链接仅筛选首个部位 {equip_slot}。"
        hint += (
            " 请将候选装备与国服崇高石价格填入 poe2 trade plan --offers"
            " 或 poe2_plan_upgrades 的 offers，预算用崇高石。"
        )
    raise RealmUnavailableError(
        "Live trade",
        f"{hint} 市集入口 {CN_MARKET_URL}",
        trade_url=url,
        league=trade_league(league),
    )


def _cn_build_slot_weights(
    equip_slot: str | None,
    *,
    slot: str = "main",
    build_source: str | None = None,
    objective: str | None = None,
) -> dict[str, float] | None:
    """PoB2 slot trade weights for CN browser links when a build is (or gets) loaded.

    PoB2 availability failures return None so callers still hand back the unweighted link.
    """
    if get_game_realm() != GameRealm.CN or not equip_slot:
        return None
    from poe2brain.config import get_pob_slot_snapshot_path
    from poe2brain.trade.value_picks import resolve_pob_objective

    metric = resolve_pob_objective(objective, slot=equip_slot)
    workbench = common.workbench_slot.get()
    if not (
        build_source
        or get_pob_slot_snapshot_path(slot).is_file()
        or (workbench is not None and workbench[1] == slot)
    ):
        return None
    from poe2brain.pob.bridge import Pob2BridgeError

    try:
        svc = common.get_build_service()
        if build_source:
            svc.load_build(build_source, slot=slot)
            common.save_pob_slot_snapshot(svc, slot, new_build=True)
        else:
            try:
                if not common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=False):
                    return None
            except FileNotFoundError:
                return None
        sw = svc.compute_slot_trade_weights(equip_slot, build_slot=slot, metric=metric)
    except (Pob2BridgeError, ConnectionError, TimeoutError):
        return None
    return {w.stat_id: w.weight for w in sw.weights if w.weight > 0} or None


def execute_find_upgrades(
    *,
    equip_slot: str,
    max_exalted: float | None = 50.0,
    min_spirit: int = 0,
    securable_only: bool = True,
    slot: str = "main",
    build_source: str | None = None,
    objective: str | None = None,
    stat_filters: list[str] | None = None,
    no_pob: bool = False,
    sort: str | None = None,
    normalize_craft_topoff: bool = True,
    include_semi_finished: bool = False,
    include_unfinished: bool = False,
    limit: int = 10,
    curate: bool = True,
    top_k: int = 3,
    league: str = DEFAULT_LEAGUE,
) -> dict[str, Any]:
    require_live_market(
        league,
        equip_slot=equip_slot,
        max_price=max_exalted,
        min_spirit=min_spirit,
        stats=stat_filters,
        weights=(
            None
            if no_pob
            else _cn_build_slot_weights(
                equip_slot, slot=slot, build_source=build_source, objective=objective
            )
        ),
    )
    svc = common.get_build_service()
    if build_source:
        svc.load_build(build_source, slot=slot)
        common.save_pob_slot_snapshot(svc, slot, new_build=True)

    has_build = (not no_pob) and common.ensure_pob_slot_loaded(
        svc, slot=slot, require_existing=False
    )

    if has_build:
        from poe2brain.trade.value_picks import resolve_pob_objective

        metric = resolve_pob_objective(objective, slot=equip_slot)
        report: LiveSlotUpgradeReport = svc.find_live_slot_upgrades(
            equip_slot,
            build_slot=slot,
            metric=metric,
            league=league,
            max_price_exalted=max_exalted,
            min_spirit=min_spirit,
            stat_filters=stat_filters,
            securable_only=securable_only,
            candidate_limit=max(limit, top_k * 4) if curate else limit,
            sort=sort,
            normalize_craft_topoff=normalize_craft_topoff,
            include_semi_finished=include_semi_finished,
            include_unfinished=include_unfinished,
        )
        out = report.model_dump(mode="json")
        if len(out.get("candidates") or ()) > limit:
            out["candidates"] = out["candidates"][:limit]
        if curate:
            from poe2brain.trade.value_picks import curate_from_live_upgrade_report

            curated = curate_from_live_upgrade_report(report, top_k=top_k)
            out["top_picks"] = [p.model_dump(mode="json") for p in curated.top_picks]
            out["market_summary"] = curated.market_summary.model_dump(mode="json")
            out["fallback_search_url"] = curated.fallback_search_url
        return out

    target = None
    if include_unfinished or include_semi_finished:
        from poe2brain.trade.stat_matcher import build_natural_trade_query

        if not stat_filters:
            raise ValueError("Supply target stats or load a PoB2 build for unfinished upgrades.")
        target = build_natural_trade_query(
            category=equip_slot,
            stat_constraints=stat_filters,
            max_price_exalted=max_exalted,
            min_spirit_prop=min_spirit or None,
            status="securable" if securable_only else "available",
        )
    advisor = common.get_trade_advisor()
    pc_res = advisor.find_trade_candidates(
        league=league,
        slot_or_category=equip_slot,
        stat_filters_or_weights=target or stat_filters or None,
        max_price_exalted=max_exalted,
        min_spirit=min_spirit if min_spirit > 0 else None,
        securable_only=securable_only,
        limit=max(limit, top_k * 4) if curate else limit,
        sort=sort,
    )
    out = pc_res.model_dump(mode="json")
    if len(out.get("listings") or ()) > limit:
        out["listings"] = out["listings"][:limit]
    if curate:
        from poe2brain.trade.value_picks import curate_value_picks

        curated = curate_value_picks(
            listings=pc_res.listings,
            league=league,
            slot=equip_slot,
            category=equip_slot,
            target_label=equip_slot,
            securable_only=securable_only,
            max_price_exalted=max_exalted,
            top_k=top_k,
            divine_exalted=(
                round(pc_res.estimated_exalted / pc_res.estimated_divine, 4)
                if pc_res.estimated_exalted and pc_res.estimated_divine
                else None
            ),
            fallback_search_url=pc_res.trade_url,
            total_market_matches=pc_res.total_matches,
            base_query=target,
        )
        out["top_picks"] = [p.model_dump(mode="json") for p in curated.top_picks]
        out["market_summary"] = curated.market_summary.model_dump(mode="json")
        out["fallback_search_url"] = curated.fallback_search_url
    if target is not None:
        from poe2brain.trade.upgrade_queries import compare_unfinished_upgrades

        out["unfinished"] = compare_unfinished_upgrades(
            common.get_trade2_client(),
            ("requested_affixes", target),
            pc_res.trade_url,
            pc_res.listings,
            league=league,
            securable_only=securable_only,
            max_price=max_exalted,
            level=None,
            include_semi_finished=include_semi_finished,
        )
        if include_semi_finished:
            out["craft_vs_buy"] = out["unfinished"]["craft_vs_buy"]
    out["mode"] = "trade_only"
    out["equipment_slot"] = equip_slot
    return out


def _resolve_plan_budgets_exalted(
    budgets: Sequence[float | str] | float | str, *, league: str
) -> list[float]:
    raw_items = [budgets] if isinstance(budgets, (int, float, str)) else list(budgets)
    if not raw_items:
        raise ValueError("Provide at least one budget ceiling.")
    resolved: list[float] = []
    div_rate: float | None = None
    for item in raw_items:
        parsed = common.parse_unified_budget(item)
        if parsed is None:
            raise ValueError("Budget ceiling cannot be empty.")
        amt, unit = parsed
        if unit == "div":
            if div_rate is None:
                require_live_market(league, query="rates", planning=True)
                div_rate = common.get_economy_service().get_reference_rates(league).divine_exalted
                if div_rate is None or div_rate <= 0:
                    raise ValueError(
                        f"Live Divine->Exalted rate unavailable in {league!r}; "
                        "pass Exalted budgets directly."
                    )
            amt = round(amt * div_rate, 4)
        resolved.append(amt)
    return resolved


def execute_plan_upgrades(
    *,
    budgets: Sequence[float | str] | float | str | None = None,
    floors: dict[str, float] | None = None,
    offers: list[BudgetOffer] | None = None,
    equip_slots: list[str] | None = None,
    slot: str = "main",
    objective: BudgetObjective = "dps",
    include_unfinished: bool = False,
    league: str = DEFAULT_LEAGUE,
) -> dict[str, Any]:
    from poe2brain.pob.budget import plan_budget_upgrades
    from poe2brain.trade.budget_offers import discover_budget_offers

    if budgets is None and (not offers or any(o.price_exalted is not None for o in offers)):
        raise ValueError("A budget is required for priced items and live searches")
    if offers is None:
        first_slot = equip_slots[0] if equip_slots else None
        require_live_market(
            league,
            equip_slot=first_slot,
            planning=True,
            weights=_cn_build_slot_weights(first_slot, slot=slot, objective=objective),
        )
    ex_budgets = (
        _resolve_plan_budgets_exalted(budgets, league=league) if budgets is not None else []
    )
    if offers is not None and include_unfinished:
        raise ValueError("Unfinished comparisons require live equipment slots.")
    elif offers is not None and equip_slots:
        raise ValueError("Choose one candidate source: offers or equip_slots.")
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot)
    if offers is None:
        offers, source = discover_budget_offers(
            svc,
            common.get_trade2_client(),
            slot=slot,
            equip_slots=equip_slots,
            include_unfinished=include_unfinished,
            budgets=ex_budgets,
            objective=objective,
            league=league,
        )
    else:
        offers = [
            offer.model_copy(
                update={"item_text": common.normalize_item_text_for_pob2(offer.item_text)}
            )
            for offer in offers
        ]
        source = {"kind": "supplied"}
    report = plan_budget_upgrades(
        svc, slot=slot, offers=offers, budgets=ex_budgets, objective=objective, floors=floors
    )
    return {**report.model_dump(mode="json"), "offer_source": source}


def execute_price_history(
    query: str, *, league: str, days: int, category: str | None = None
) -> dict[str, Any]:
    require_text_for_socket_query(query)
    require_live_market(league, query=query, category=category)
    return common.get_economy_service().get_price_history(
        query, league=league, days=days, category=category
    )


def poe2_currency_price(
    query: str,
    league: str = DEFAULT_LEAGUE,
    category: str | None = None,
    history: bool = False,
    days: int = 7,
    bypass_cache: bool = False,
) -> dict[str, Any]:
    """Prices in Ex. category=base samples normal ilvl 80+."""

    def _run() -> dict[str, Any]:
        if history:
            return execute_price_history(query, league=league, days=days, category=category)
        require_text_for_socket_query(query)
        require_live_market(league, query=query, category=category)
        econ = common.get_economy_service()
        rates = (
            econ.get_reference_rates(league, force_refresh=True)
            if bypass_cache
            else econ.get_reference_rates(league)
        )
        freshness = (
            econ.get_snapshot_freshness(league) if hasattr(econ, "get_snapshot_freshness") else {}
        )
        if query.strip().lower() in ("rates", "reference", "all"):
            out_rates = rates.model_dump(mode="json")
            out_rates.update(freshness)
            return out_rates
        quote = econ.get_price(query, league=league, category=category)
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

    return common._safe_tool_call(_run)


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


def poe2_market_scan(
    category: str | None = None,
    min_volume_divine: float = 5.0,
    league: str = DEFAULT_LEAGUE,
    limit: int = 20,
    since: str | None = None,
    date: str | None = None,
    item: str | None = None,
    bypass_cache: bool = False,
) -> dict[str, Any]:
    """Movers, spreads and daily price replay."""

    def _run() -> dict[str, Any]:
        if since is not None or date is not None or item is not None:
            return execute_market_replay(
                since=since,
                date=date,
                item=item,
                league=league,
                category=category,
                limit=limit,
            )
        econ = common.get_economy_service()
        rates = (
            econ.get_reference_rates(league, force_refresh=True)
            if bypass_cache
            else econ.get_reference_rates(league)
        )
        freshness = (
            econ.get_snapshot_freshness(league) if hasattr(econ, "get_snapshot_freshness") else {}
        )
        opps = econ.scan_market_opportunities(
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

    return common._safe_tool_call(_run)


def poe2_boss_ev(
    league: str = DEFAULT_LEAGUE,
    encounter: str | None = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Entry costs vs chase drops."""

    def _run() -> dict[str, Any]:
        econ = common.get_economy_service()
        return econ.compare_boss_ev(
            league=league,
            encounter=encounter,
            force_refresh=force_refresh,
        )

    return common._safe_tool_call(_run)


def execute_farming_strategy(
    *,
    stage: str = "early",
    budget: str | float | int | None = None,
    focus: str = "balanced",
    slot: str | None = None,
    league: str = DEFAULT_LEAGUE,
    force_refresh: bool = False,
    map_tier: int | None = None,
    atlas_points: int | None = None,
) -> dict[str, Any]:
    if map_tier is not None:
        from poe2brain.pob.encounters import map_check

        slot = slot or "main"
        svc = common.get_build_service()
        common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        return map_check(svc, common.get_knowledge_service().db, slot, map_tier)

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

    b_stats = None
    if slot:
        b_svc = common.get_build_service()
        common.ensure_pob_slot_loaded(b_svc, slot=slot, require_existing=True)
        b_stats = b_svc.audit_build(slot=slot).sustainable_pinnacle_stats

    return recommend_farming_strategies(
        econ,
        league=league,
        stage=norm_stage,  # type: ignore[arg-type]
        budget_exalted=budget_ex,
        focus=norm_focus,  # type: ignore[arg-type]
        build_stats=b_stats,
        slot_name=slot,
        force_refresh=force_refresh,
        atlas_points=atlas_points,
    )


def poe2_farming_strategy(
    stage: Literal["day1", "early", "mid", "endgame"] = "early",
    budget: str | float | int | None = None,
    focus: Literal["balanced", "steady", "jackpot", "speed"] = "balanced",
    slot: str | None = None,
    league: str = DEFAULT_LEAGUE,
    force_refresh: bool = False,
    map_tier: int | None = None,
    atlas_points: int | None = None,
) -> dict[str, Any]:
    """Rank farms or check a map by tier and rarity."""
    return common._safe_tool_call(
        lambda: execute_farming_strategy(
            stage=stage,
            budget=budget,
            focus=focus,
            slot=slot,
            league=league,
            force_refresh=force_refresh,
            map_tier=map_tier,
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
    lane: Literal["light_craft", "pure_exchange"] | None = None,
    max_picks: int | None = None,
    light_crafts: list[dict[str, Any]] | None = None,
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
            or light_crafts is not None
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

    if is_ladder:
        if light_crafts is not None:
            raise ValueError("Listing-based light_crafts have no repeatable volume for a ladder.")
        eff_start_ex = starting_exalted
        if eff_start_ex is None and parsed_budget is not None:
            amt, unit = parsed_budget
            if unit == "div":
                div_ex = scanner.economy.get_reference_rates(league).divine_exalted
                if div_ex is None or div_ex <= 0:
                    raise ValueError(f"Divine Orb rate is unavailable for {league!r}.")
                eff_start_ex = amt * div_ex
            else:
                eff_start_ex = amt
        if eff_start_ex is None:
            eff_start_ex = 250.0
        eff_gold = (
            gold_budget if gold_budget is not None else (gold if gold is not None else 80_000)
        )
        eff_target_div = target_divine if target_divine is not None else 50.0
        ladder = scanner.build_compounding_ladder(
            starting_exalted=eff_start_ex,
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

    eff_max_inv_div = max_investment_divine
    if eff_max_inv_div is None and parsed_budget is not None:
        amt, unit = parsed_budget
        if unit == "div":
            eff_max_inv_div = amt
        else:
            div_ex = scanner.economy.get_reference_rates(league).divine_exalted
            if div_ex is None or div_ex <= 0:
                raise ValueError(f"Divine Orb rate is unavailable for {league!r}.")
            eff_max_inv_div = round(amt / div_ex, 4)

    eff_max_gold = max_gold_per_cycle if max_gold_per_cycle is not None else gold

    report = scanner.scan_all(
        min_leg_volume_div=min_leg_volume_div,
        lane=lane,
        max_picks=max_picks,
        light_crafts=light_crafts or (),
        pair_volumes_24h_div=pair_volumes_24h_div,
        league=league,
        min_volume_divine=min_volume_divine,
        min_roi_pct=min_roi_pct,
        max_investment_divine=eff_max_inv_div,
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
    lane: Literal["light_craft", "pure_exchange"] | None = None,
    max_picks: int | None = None,
    light_crafts: list[dict[str, Any]] | None = None,
    pair_volumes_24h_div: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Scan up to three picks per lane, a currency chain or a Gold ladder.

    light_crafts accepts kind (reload_crossbow, es_amulet, void_flux, sovereign_alloy,
    gem_vaal), a Trade2 fetch row as base and finished rows or a finished_query.
    Supply prices_ex by name, hit_probability and residual_value (Ex per miss).
    For cross-book volume supply pair_volumes_24h_div keyed by item-slug/currency.
    """
    return common._safe_tool_call(
        lambda: execute_scan_arbitrage(
            chain=chain,
            budget=budget,
            min_leg_volume_div=min_leg_volume_div,
            lane=lane,
            max_picks=max_picks,
            light_crafts=light_crafts,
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
            league=league,
            force_refresh=force_refresh,
        ),
        open_browser=open_browser or None,
    )


def execute_import_text(item_text: str, slot: str) -> dict[str, Any]:
    from poe2brain.trade.import_text import parse_trade_text

    rows = parse_trade_text(item_text)
    report = {"slot": slot, "rank_by": "EffectiveDPS", "offers": rows}
    candidates = {str(row["index"]): row for row in rows if not row["error"]}
    if not candidates:
        return report

    svc = common.get_build_service()
    if not svc.bridge.paths.is_ready:
        raise ValueError("Run 'poe2 bootstrap pob2' before importing offers offline.")
    common.ensure_pob_slot_loaded(svc, slot=slot)
    level = svc.get_stats(slot=slot).level
    items = []
    for key, row in candidates.items():
        if row["required_level"] is not None and row["required_level"] > level:
            row["error"] = f"Requires level {row['required_level']} (build level {level})"
        else:
            items.append({"id": key, "itemText": row["pob_item_text"]})
    if not items:
        return report

    batch = svc.bridge.call("diff_items_batch", {"slot": slot, "items": items})
    for result in batch["results"]:
        row = candidates[result["id"]]
        if not result["ok"]:
            row["error"] = result["error"]
            continue
        row["equipment_slot"] = result["targetSlot"]
        row["warnings"] = result["warnings"]
        delta = result["delta"]
        stats = (result["before"], result["after"])
        if all(
            s.get("EffectiveDPSSource") != "none" and s.get("EffectiveDPS") is not None
            for s in stats
        ):
            row["dps_delta"] = delta.get("EffectiveDPS")
        if all(s.get("TotalEHP") is not None for s in stats):
            row["ehp_delta"] = delta.get("TotalEHP")
        if row["dps_delta"] is None or row["ehp_delta"] is None:
            row["error"] = "Incomplete PoB2 comparison"
        elif any(w.startswith(("Unmet ", "Insufficient Spirit")) for w in result["warnings"]):
            row["error"] = "Unmet build requirements"

    rank = 0
    for entry in batch["ranking"]:
        row = candidates[entry["id"]]
        if not row["error"]:
            rank += 1
            row["rank"] = rank
    return report


def poe2_parse_item(item_text: str, slot: str | None = None) -> dict[str, Any]:
    """Parse gear. Set slot to rank pasted offers offline."""
    if slot is not None:
        return common._safe_tool_call(lambda: execute_import_text(item_text, slot))

    def _run() -> dict[str, Any]:
        from poe2brain.trade.item_parser import parse_clipboard_item, parsed_item_to_pob2_text

        parsed = parse_clipboard_item(item_text)
        out = parsed.model_dump(mode="json")
        out["pob_item_text"] = parsed_item_to_pob2_text(parsed)
        return out

    return common._safe_tool_call(_run)


def execute_price_check(
    item_text: str,
    *,
    league: str,
    roll_tolerance: float,
    securable_only: bool,
    slot: str | None,
    match_level: bool = True,
    match_attributes: bool = True,
    own_account: str | None = None,
) -> dict[str, Any]:
    require_text_for_socket_query(item_text)
    require_live_market(league, item_text=item_text, roll_tolerance=roll_tolerance)
    res = common.get_trade_advisor().price_check_item(
        item_text,
        league=league,
        roll_tolerance=roll_tolerance,
        securable_only=securable_only,
        match_level=match_level,
        match_attributes=match_attributes,
        own_account=own_account,
    )
    out = res.model_dump(mode="json")
    if slot:
        from poe2brain.trade.item_parser import parse_clipboard_item
        from poe2brain.trade.link_builder import build_trade_link

        svc = common.get_build_service()
        common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        swap = svc.diff_item(
            item_text, slot=slot, price_exalted=res.recommended_market_value_exalted
        )
        out["swap"] = swap.model_dump(mode="json")
        item = parse_clipboard_item(item_text)
        fit = swap.item_fit or {}
        if item.rarity in {"normal", "magic", "rare"}:
            base = build_trade_link(
                base_type=item.base_type,
                min_ilvl=item.item_level,
                min_sockets=item.rune_sockets or None,
                min_quality=item.quality or None,
                rarity="normal",
                corrupted=False,
                league=league,
                fetch_sample=10,
                trade2_client=common.get_trade2_client(),
            )
            out["clean_base"] = base.model_dump(mode="json", exclude={"sample_listings"})
        if fit.get("verdict") == "upgrade":
            out["verdict"] = "equip"
        elif not swap.is_brick and res.craft_verdict == "slam_or_craft":
            out["verdict"] = "craft"
        else:
            out["verdict"] = "sell" if res.recommended_market_value_exalted else "unpriced"
    return out


def poe2_price_check(
    item_text: str,
    securable_only: bool = True,
    league: str = DEFAULT_LEAGUE,
    roll_tolerance: float = 0.9,
    open_browser: bool = False,
    slot: str | None = None,
    match_level: bool = True,
    match_attributes: bool = True,
    own_account: str | None = None,
) -> dict[str, Any]:
    """Price a paste. Set slot for PoB2 delta and verdict.

    Gear is compared with items its buyers can use (match_level, match_attributes);
    own_account (default env POE2BRAIN_PLAYER_ACCOUNT) keeps the player's listings out.
    """
    return common._safe_tool_call(
        lambda: execute_price_check(
            item_text,
            league=league,
            roll_tolerance=roll_tolerance,
            securable_only=securable_only,
            slot=slot,
            match_level=match_level,
            match_attributes=match_attributes,
            own_account=own_account,
        ),
        open_browser=open_browser or None,
    )


def poe2_find_upgrades(
    equip_slot: str,
    max_exalted: float | None = 50.0,
    min_spirit: int = 0,
    securable_only: bool = True,
    slot: str = "main",
    build_source: str | None = None,
    objective: str | None = None,
    league: str = DEFAULT_LEAGUE,
    limit: int = 10,
    no_pob: bool = False,
    sort: str | None = None,
    normalize_craft_topoff: bool = True,
    include_semi_finished: bool = False,
    include_unfinished: bool = False,
    stat_filters: list[str] | None = None,
    curate: bool = True,
    top_k: int = 3,
    open_browser: bool = False,
) -> dict[str, Any]:
    """Curate Top-K slot upgrades via PoB2 or roll scoring."""
    return common._safe_tool_call(
        lambda: execute_find_upgrades(
            equip_slot=equip_slot,
            max_exalted=max_exalted,
            min_spirit=min_spirit,
            securable_only=securable_only,
            slot=slot,
            build_source=build_source,
            objective=objective,
            stat_filters=stat_filters,
            no_pob=no_pob,
            sort=sort,
            normalize_craft_topoff=normalize_craft_topoff,
            include_semi_finished=include_semi_finished,
            include_unfinished=include_unfinished,
            limit=limit,
            curate=curate,
            top_k=top_k,
            league=league,
        ),
        open_browser=open_browser or None,
    )


def poe2_plan_upgrades(
    budgets: list[float | str] | str | None = None,
    offers: list[BudgetOffer] | None = None,
    equip_slots: list[str] | None = None,
    slot: str = "main",
    objective: BudgetObjective = "dps",
    include_unfinished: bool = False,
    league: str = DEFAULT_LEAGUE,
    open_browser: bool = False,
    floors: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Rank slots by PoB2 gain. Ex/Div budgets."""
    return common._safe_tool_call(
        lambda: execute_plan_upgrades(
            budgets=budgets,
            floors=floors,
            offers=offers,
            equip_slots=equip_slots,
            include_unfinished=include_unfinished,
            slot=slot,
            objective=objective,
            league=league,
        ),
        open_browser=open_browser or None,
    )


def execute_triage_dump(
    *,
    items: Sequence[str] | str,
    min_exalted: float = 5.0,
    roll_tolerance: float = 0.9,
    securable_only: bool = True,
    live_trade: bool = True,
    league: str = DEFAULT_LEAGUE,
    track: bool = False,
    compare_to: str | None = None,
    match_level: bool = True,
    match_attributes: bool = True,
    own_account: str | None = None,
) -> dict[str, Any]:
    from poe2brain.trade.advisor import TradeAdvisor
    from poe2brain.trade.item_parser import split_multi_item_clipboard_dump

    league = trade_league(league)
    advisor = common.get_trade_advisor() if live_trade else TradeAdvisor()
    split_list = split_multi_item_clipboard_dump(items)
    report = advisor.triage_clipboard_dump(
        split_list,
        league=league,
        min_sell_exalted=min_exalted,
        roll_tolerance=roll_tolerance,
        securable_only=securable_only,
        live_trade=live_trade,
        match_level=match_level,
        match_attributes=match_attributes,
        own_account=own_account,
    )
    result = report.model_dump(mode="json")
    if track or compare_to is not None:
        from poe2brain.trade.stash import analyze_stash

        fetched_at = None
        if live_trade:
            fetched_at = common.get_economy_service().get_snapshot_freshness(league)["fetched_at"]
        result["stash"] = analyze_stash(
            report,
            items,
            split_list,
            fetched_at=fetched_at,
            track=track,
            compare_to=compare_to or "previous",
        )
    return result


def poe2_triage_dump(
    items: list[str] | str,
    min_exalted: float = 5.0,
    securable_only: bool = True,
    live_trade: bool = True,
    roll_tolerance: float = 0.9,
    league: str = DEFAULT_LEAGUE,
    track: bool = False,
    compare_to: str | None = None,
    match_level: bool = True,
    match_attributes: bool = True,
    own_account: str | None = None,
) -> dict[str, Any]:
    """Classify items or diff saved dumps."""
    return common._safe_tool_call(
        lambda: execute_triage_dump(
            items=items,
            min_exalted=min_exalted,
            roll_tolerance=roll_tolerance,
            securable_only=securable_only,
            live_trade=live_trade,
            league=league,
            track=track,
            compare_to=compare_to,
            match_level=match_level,
            match_attributes=match_attributes,
            own_account=own_account,
        )
    )


def execute_trade_link(
    *,
    preset: str | None = None,
    buyout_only: bool | None = None,
    securable: bool | None = None,
    online: bool | None = None,
    from_build: str | None = None,
    league: str = DEFAULT_LEAGUE,
    status: str = "securable",
    sort: str | dict[str, str] | None = None,
    live: bool | None = None,
    open_browser: bool = False,
    adaptive: bool = False,
    fetch_sample: int = 0,
    category: str | list[str] | None = None,
    base_type: str | None = None,
    unique_name: str | None = None,
    rarity: str | None = None,
    min_ilvl: int | None = None,
    max_ilvl: int | None = None,
    min_quality: int | None = None,
    max_quality: int | None = None,
    stats: list[Any] | dict[str, Any] | str | None = None,
    any_stats: list[Any] | str | None = None,
    min_any_match: int | None = None,
    max_any_match: int | None = None,
    count_groups: list[dict[str, Any]] | None = None,
    weighted_stats: dict[str, float] | list[Any] | None = None,
    min_weight: float | None = None,
    max_weight: float | None = None,
    exclude_stats: list[Any] | str | None = None,
    min_dps: float | None = None,
    max_dps: float | None = None,
    min_pdps: float | None = None,
    max_pdps: float | None = None,
    min_edps: float | None = None,
    max_edps: float | None = None,
    min_aps: float | None = None,
    max_aps: float | None = None,
    min_crit: float | None = None,
    max_crit: float | None = None,
    max_reload_time: float | None = None,
    min_ar: int | None = None,
    max_ar: int | None = None,
    min_ev: int | None = None,
    max_ev: int | None = None,
    min_es: int | None = None,
    max_es: int | None = None,
    min_ward: int | None = None,
    min_block: int | None = None,
    max_block: int | None = None,
    min_spirit: int | None = None,
    max_spirit: int | None = None,
    min_sockets: int | None = None,
    max_rune_sockets: int | None = None,
    min_rune_sockets: int | None = None,
    max_sockets: int | None = None,
    min_empty_sockets: int | None = None,
    max_level: int | None = None,
    min_level: int | None = None,
    max_str: int | None = None,
    max_dex: int | None = None,
    max_int: int | None = None,
    min_map_tier: int | None = None,
    max_map_tier: int | None = None,
    min_revives: int | None = None,
    min_pack_size: int | None = None,
    min_map_bonus: int | None = None,
    min_map_iir: int | None = None,
    min_map_gold: int | None = None,
    min_map_exp: int | None = None,
    ultimatum_hint: str | None = None,
    min_gem_level: int | None = None,
    max_gem_level: int | None = None,
    min_gem_sockets: int | None = None,
    max_gem_sockets: int | None = None,
    gem_level: int | None = None,
    gem_sockets: int | None = None,
    min_area_level: int | None = None,
    min_stack_size: int | None = None,
    min_unidentified_tier: int | None = None,
    corrupted: bool | Literal["yes", "no", "any"] | None = None,
    twice_corrupted: bool | None = None,
    identified: bool | None = None,
    fractured: bool | None = None,
    empty_prefix: bool = False,
    empty_suffix: bool = False,
    prefix_count: str | None = None,
    suffix_count: str | None = None,
    undesecrated: bool = False,
    unsanctified: bool = False,
    semi_finished_preset: str | None = None,
    include_semi_finished: bool = False,
    desecrated: bool | None = None,
    veiled: bool | None = None,
    sanctified: bool | None = None,
    mirrored: bool | None = None,
    crafted: bool | None = None,
    mutated: bool | None = None,
    foreseeing: bool | None = None,
    min_price: float | int | str | None = None,
    max_price: float | int | str | None = None,
    price_currency: str | None = None,
    max_gold_fee: int | None = None,
    indexed: str | None = None,
    collapse_by_account: bool = False,
    sale_type: str | None = None,
    seller_account: str | None = None,
    exchange_want: list[str] | str | None = None,
    exchange_have: list[str] | str | None = None,
    min_stock: int | None = None,
    list_presets: bool = False,
    search_stats: str | None = None,
    search_domain: str = "explicit",
    search_limit: int = 10,
    curate: bool = False,
    top_k: int = 3,
    slot: str | None = None,
    pob_objective: str | None = None,
    shopping_list: list[dict[str, Any]] | None = None,
    build_archetype: dict[str, Any] | None = None,
    equipped_item: dict[str, Any] | None = None,
    allow_degraded_gems: bool = False,
    clean_gem_price_ex: float | None = None,
    gcp_price_ex: float | None = None,
    exclude_mods: list[str] | None = None,
    exclude_bases: list[str] | None = None,
    require_any_stat: list[str] | None = None,
    zero_dead_mods: bool = False,
    verify_pins: bool = False,
    joint_cart: bool = False,
    socket_budget_ex: float | None = None,
) -> dict[str, Any]:
    from poe2brain.trade.link_builder import (
        build_trade_link,
        is_valid_trade2_url,
        list_trade_presets,
        resolve_trade_status,
        search_trade_stats,
    )

    if adaptive and (curate or include_semi_finished or shopping_list):
        raise ValueError("Use adaptive with a single weighted link")
    if include_semi_finished:
        curate = True
    phase2_kwargs: dict[str, Any] = {
        "build_archetype": build_archetype,
        "equipped_item": equipped_item,
        "allow_degraded_gems": allow_degraded_gems,
        "clean_gem_price_ex": clean_gem_price_ex,
        "gcp_price_ex": gcp_price_ex,
        "include_semi_finished": include_semi_finished,
        "exclude_mods": exclude_mods,
        "exclude_bases": exclude_bases,
        "require_any_stat": require_any_stat,
        "zero_dead_mods": zero_dead_mods,
        "verify_pins": verify_pins,
    }
    if shopping_list is not None:
        from poe2brain.trade.value_picks import curate_shopping_list

        if max_level is not None:
            # CLI/tool-level cap is the default; explicit per-entry caps stay authoritative.
            shopping_list = [
                {**entry, "max_level": max_level}
                if isinstance(entry, dict)
                and "max_level" not in entry
                and "max_req_level" not in entry
                else entry
                for entry in shopping_list
            ]

        resolved_status = resolve_trade_status(
            status, buyout_only=buyout_only, securable=securable, online=online
        )
        eff_securable = resolved_status == "securable"

        if live is False and any(
            isinstance(entry, dict) and "raw_entries" not in entry and "listings" not in entry
            for entry in shopping_list
        ):
            raise ValueError(
                "Cannot run live shopping-list curation with live=False / --offline; "
                "supply raw_entries/listings per slot or omit --offline."
            )

        shop_rep = curate_shopping_list(
            shopping_list,
            league=league,
            top_k=top_k,
            securable_only=eff_securable,
            status=resolved_status,
            from_build=from_build,
            pob_objective=pob_objective,
            trade2_client=(
                common.get_trade2_client()
                if live is not False and get_game_realm() != GameRealm.CN
                else None
            ),
            **phase2_kwargs,
            joint_cart=joint_cart,
            socket_budget_ex=socket_budget_ex,
        )
        if open_browser and not shop_rep.retry_after_seconds:
            from poe2brain.trade.link_builder import open_trade_links

            candidate_urls = [
                (s.top_picks[0].buy_url if s.top_picks else s.fallback_search_url)
                for s in shop_rep.slots
            ]
            safe_urls = [u for u in candidate_urls if u and is_valid_trade2_url(u)]
            if any(u and not is_valid_trade2_url(u) for u in candidate_urls):
                shop_rep.warnings.append("Skipped opening one or more non-Trade2 fallback URLs.")
            if safe_urls:
                open_trade_links(safe_urls)
        return shop_rep.model_dump(mode="json")

    categories = category if isinstance(category, list) else [category]
    if not categories:
        raise ValueError("Provide at least one category")
    multi = len(categories) > 1
    if multi and (list_presets or search_stats or exchange_want):
        raise ValueError("Multiple categories are for item searches only")
    if curate and not list_presets and search_stats is None and not exchange_want:
        resolved_status = resolve_trade_status(
            status, buyout_only=buyout_only, securable=securable, online=online
        )
        eff_securable = resolved_status == "securable"
        if live is False:
            raise ValueError(
                "Cannot combine curate=True with live=False / --offline; omit --offline to "
                "fetch and curate live picks, or omit --curate for an offline Trade2 search link."
            )
        from poe2brain.trade.value_picks import curate_shopping_list, search_and_curate_picks

        curated_extra_link_kwargs: dict[str, Any] = {
            k: v
            for k, v in {
                "sort": sort,
                "max_ilvl": max_ilvl,
                "max_quality": max_quality,
                "max_any_match": max_any_match,
                "count_groups": count_groups,
                "max_dps": max_dps,
                "max_pdps": max_pdps,
                "max_edps": max_edps,
                "min_aps": min_aps,
                "max_aps": max_aps,
                "min_crit": min_crit,
                "max_crit": max_crit,
                "max_reload_time": max_reload_time,
                "max_ar": max_ar,
                "max_ev": max_ev,
                "max_es": max_es,
                "min_ward": min_ward,
                "min_block": min_block,
                "max_block": max_block,
                "max_spirit": max_spirit,
                "max_rune_sockets": max_rune_sockets,
                "min_rune_sockets": min_rune_sockets,
                "max_sockets": max_sockets,
                "min_empty_sockets": min_empty_sockets,
                "min_level": min_level,
                "max_str": max_str,
                "max_dex": max_dex,
                "max_int": max_int,
                "min_map_tier": min_map_tier,
                "max_map_tier": max_map_tier,
                "min_revives": min_revives,
                "min_pack_size": min_pack_size,
                "min_map_bonus": min_map_bonus,
                "min_map_iir": min_map_iir,
                "min_map_gold": min_map_gold,
                "min_map_exp": min_map_exp,
                "ultimatum_hint": ultimatum_hint,
                "max_gem_level": max_gem_level,
                "max_gem_sockets": max_gem_sockets,
                "min_area_level": min_area_level,
                "min_stack_size": min_stack_size,
                "min_unidentified_tier": min_unidentified_tier,
                "twice_corrupted": twice_corrupted,
                "identified": identified,
                "fractured": fractured,
                "empty_prefix": empty_prefix,
                "empty_suffix": empty_suffix,
                "prefix_count": prefix_count,
                "suffix_count": suffix_count,
                "undesecrated": undesecrated,
                "unsanctified": unsanctified,
                "semi_finished_preset": semi_finished_preset,
                "desecrated": desecrated,
                "veiled": veiled,
                "sanctified": sanctified,
                "mirrored": mirrored,
                "crafted": crafted,
                "mutated": mutated,
                "foreseeing": foreseeing,
                "indexed": indexed,
                "collapse_by_account": collapse_by_account or None,
                "sale_type": sale_type,
                "seller_account": seller_account,
            }.items()
            if v is not None
        }

        t_client = common.get_trade2_client() if get_game_realm() != GameRealm.CN else None
        if multi:
            specs = [
                {
                    "slot": str(cat),
                    "category": cat,
                    "preset": preset,
                    "base_type": base_type,
                    "unique_name": unique_name,
                    "rarity": rarity,
                    "stats": stats,
                    "any_stats": any_stats,
                    "min_any_match": min_any_match,
                    "weighted_stats": weighted_stats,
                    "min_weight": min_weight,
                    "max_weight": max_weight,
                    "exclude_stats": exclude_stats,
                    "min_price": min_price,
                    "max_price": max_price,
                    "price_currency": price_currency,
                    "max_gold_fee": max_gold_fee,
                    "status": resolved_status,
                    "corrupted": corrupted,
                    "min_ilvl": min_ilvl,
                    "max_level": max_level,
                    "min_quality": min_quality,
                    "min_dps": min_dps,
                    "min_pdps": min_pdps,
                    "min_edps": min_edps,
                    "min_ar": min_ar,
                    "min_ev": min_ev,
                    "min_es": min_es,
                    "min_spirit": min_spirit,
                    "min_sockets": min_sockets,
                    "gem_level": gem_level,
                    "min_gem_level": min_gem_level,
                    "gem_sockets": gem_sockets,
                    "min_gem_sockets": min_gem_sockets,
                    "extra_link_kwargs": curated_extra_link_kwargs or None,
                }
                for cat in categories
            ]
            shop_rep = curate_shopping_list(
                specs,
                league=league,
                top_k=top_k,
                securable_only=eff_securable,
                status=resolved_status,
                from_build=from_build,
                pob_objective=pob_objective,
                trade2_client=t_client,
                **phase2_kwargs,
                joint_cart=joint_cart,
                socket_budget_ex=socket_budget_ex,
            )
            if open_browser and not shop_rep.retry_after_seconds:
                from poe2brain.trade.link_builder import open_trade_links

                urls = [
                    (s.top_picks[0].buy_url if s.top_picks else s.fallback_search_url)
                    for s in shop_rep.slots
                ]
                safe_urls = [u for u in urls if u and is_valid_trade2_url(u)]
                if safe_urls:
                    open_trade_links(safe_urls)
            return shop_rep.model_dump(mode="json")

        picks_rep = search_and_curate_picks(
            league=league,
            slot=slot,
            category=categories[0],
            base_type=base_type,
            unique_name=unique_name,
            rarity=rarity,
            preset=preset,
            stats=stats,
            any_stats=any_stats,
            min_any_match=min_any_match,
            weighted_stats=weighted_stats,
            min_weight=min_weight,
            max_weight=max_weight,
            exclude_stats=exclude_stats,
            min_price=min_price,
            max_price=max_price,
            price_currency=price_currency,
            max_gold_fee=max_gold_fee,
            securable_only=eff_securable,
            status=resolved_status,
            corrupted=corrupted,
            min_ilvl=min_ilvl,
            max_level=max_level,
            min_quality=min_quality,
            min_dps=min_dps,
            min_pdps=min_pdps,
            min_edps=min_edps,
            min_ar=min_ar,
            min_ev=min_ev,
            min_es=min_es,
            min_spirit=min_spirit,
            min_sockets=min_sockets,
            gem_level=gem_level,
            min_gem_level=min_gem_level,
            gem_sockets=gem_sockets,
            min_gem_sockets=min_gem_sockets,
            from_build=from_build,
            pob_objective=pob_objective,
            top_k=top_k,
            trade2_client=t_client,
            extra_link_kwargs=curated_extra_link_kwargs or None,
            **phase2_kwargs,
        )
        if open_browser and not picks_rep.retry_after_seconds:
            from poe2brain.trade.link_builder import open_trade_links

            target_url = (
                picks_rep.top_picks[0].buy_url
                if picks_rep.top_picks
                else picks_rep.fallback_search_url
            )
            if target_url and is_valid_trade2_url(target_url):
                open_trade_links([target_url])
        out_curated = picks_rep.model_dump(mode="json")
        out_curated["trade_url"] = picks_rep.fallback_search_url
        out_curated["league"] = picks_rep.market_summary.league
        return out_curated
    if live is None:
        live = not multi or fetch_sample > 0

    if list_presets:
        presets = list_trade_presets()
        return {
            "count": len(presets),
            "presets": [p.model_dump(mode="json") for p in presets],
        }

    if search_stats is not None:
        hits = search_trade_stats(
            search_stats,
            category=categories[0],
            domain=search_domain,
            limit=search_limit,
        )
        return {
            "query": search_stats,
            "category": categories[0],
            "domain": search_domain,
            "count": len(hits),
            "stats": [h.model_dump(mode="json") for h in hits],
        }

    def _as_list(val: Any) -> Any:
        if isinstance(val, str):
            return [val]
        return val

    links = []
    for item_category in categories:
        link = build_trade_link(
            preset=preset,
            buyout_only=buyout_only,
            securable=securable,
            online=online,
            from_build=from_build,
            league=league,
            status=status,
            sort=sort,
            live=live,
            fetch_sample=fetch_sample,
            adaptive=adaptive,
            category=item_category,
            slot=slot,
            base_type=base_type,
            unique_name=unique_name,
            rarity=rarity,
            min_ilvl=min_ilvl,
            max_ilvl=max_ilvl,
            min_quality=min_quality,
            max_quality=max_quality,
            stats=_as_list(stats),
            any_stats=_as_list(any_stats),
            min_any_match=min_any_match,
            max_any_match=max_any_match,
            count_groups=count_groups,
            weighted_stats=weighted_stats,
            min_weight=min_weight,
            max_weight=max_weight,
            exclude_stats=_as_list(exclude_stats),
            min_dps=min_dps,
            max_dps=max_dps,
            min_pdps=min_pdps,
            max_pdps=max_pdps,
            min_edps=min_edps,
            max_edps=max_edps,
            min_aps=min_aps,
            max_aps=max_aps,
            min_crit=min_crit,
            max_crit=max_crit,
            max_reload_time=max_reload_time,
            min_ar=min_ar,
            max_ar=max_ar,
            min_ev=min_ev,
            max_ev=max_ev,
            min_es=min_es,
            max_es=max_es,
            min_ward=min_ward,
            min_block=min_block,
            max_block=max_block,
            min_spirit=min_spirit,
            max_spirit=max_spirit,
            min_sockets=min_sockets,
            max_rune_sockets=max_rune_sockets,
            min_rune_sockets=min_rune_sockets,
            max_sockets=max_sockets,
            min_empty_sockets=min_empty_sockets,
            max_level=max_level,
            min_level=min_level,
            max_str=max_str,
            max_dex=max_dex,
            max_int=max_int,
            min_map_tier=min_map_tier,
            max_map_tier=max_map_tier,
            min_revives=min_revives,
            min_pack_size=min_pack_size,
            min_map_bonus=min_map_bonus,
            min_map_iir=min_map_iir,
            min_map_gold=min_map_gold,
            min_map_exp=min_map_exp,
            ultimatum_hint=ultimatum_hint,
            gem_level=gem_level,
            gem_sockets=gem_sockets,
            min_gem_level=min_gem_level,
            max_gem_level=max_gem_level,
            min_gem_sockets=min_gem_sockets,
            max_gem_sockets=max_gem_sockets,
            min_area_level=min_area_level,
            min_stack_size=min_stack_size,
            min_unidentified_tier=min_unidentified_tier,
            corrupted=corrupted,
            twice_corrupted=twice_corrupted,
            identified=identified,
            fractured=fractured,
            empty_prefix=empty_prefix,
            empty_suffix=empty_suffix,
            prefix_count=prefix_count,
            suffix_count=suffix_count,
            undesecrated=undesecrated,
            unsanctified=unsanctified,
            semi_finished_preset=semi_finished_preset,
            desecrated=desecrated,
            veiled=veiled,
            sanctified=sanctified,
            mirrored=mirrored,
            crafted=crafted,
            mutated=mutated,
            foreseeing=foreseeing,
            min_price=min_price,
            max_price=max_price,
            price_currency=price_currency,
            max_gold_fee=max_gold_fee,
            indexed=indexed,
            collapse_by_account=collapse_by_account,
            sale_type=sale_type,
            seller_account=seller_account,
            exchange_want=exchange_want,
            exchange_have=exchange_have,
            min_stock=min_stock,
            trade2_client=common.get_trade2_client()
            if live and get_game_realm() != GameRealm.CN
            else None,
        )
        links.append(link)
        if link.retry_after_seconds:
            live = False
    if open_browser and not any(link.retry_after_seconds for link in links):
        from poe2brain.trade.link_builder import open_trade_links

        open_trade_links(
            [
                link.prefilled_url
                if link.realm != "cn"
                and link.mode == "search"
                and (
                    multi or any(g["type"] == "weight" for g in link.trade2_query["query"]["stats"])
                )
                else link.trade_url
                for link in links
            ]
        )
    if multi:
        return {"links": [link.model_dump(mode="json") for link in links]}
    return links[0].model_dump(mode="json")
