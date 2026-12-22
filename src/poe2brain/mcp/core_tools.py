# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Daily tools. Import the domain executors only when a request needs them."""

from __future__ import annotations

import json
from typing import Any, Literal

from poe2brain.config import DEFAULT_LEAGUE, BuildLanguage
from poe2brain.mcp import common


def poe2_status(rate_limits: bool = False, plan_for: str | None = None) -> dict[str, Any]:
    """Readiness, rate limits or call plan."""

    def _run() -> dict[str, Any]:
        if plan_for is not None:
            from poe2brain.mcp.planner import execute_plan

            return execute_plan(plan_for)
        status = common.collect_engine_status()
        upd = status.update
        if upd and upd.should_notify and upd.latest_version and not upd.patch_outdated:
            from poe2brain.setup.updater import mark_update_notified

            mark_update_notified(upd.latest_version)
        result = status.model_dump(mode="json")
        if rate_limits:
            from poe2brain.http import execute_rate_limits

            result.update(execute_rate_limits())
        return result

    return common._safe_tool_call(_run, include_runtime_notices=False)


def poe2_search_knowledge(
    query: str = "",
    category: str | None = None,
    limit: int = 12,
    queries: list[str] | None = None,
    patch_feed: bool = False,
    since: str | None = None,
    source: Literal["sqlite", "wiki"] = "sqlite",
    campaign: bool = False,
    act: int | None = None,
    client_log: str | None = None,
    class_name: str | None = None,
    include_unobtainable: bool = False,
) -> dict[str, Any]:
    """Search data (≤12 queries), wiki, patches or campaign."""

    from poe2brain.mcp.knowledge_tools import (
        _MAX_BATCH_KNOWLEDGE_QUERIES,
        _run_single_knowledge_search,
    )

    def _search(term: str, count: int) -> dict[str, Any]:
        if patch_feed:
            from poe2brain.knowledge.patch_feed import execute_patch_feed

            return execute_patch_feed(term, since=since, limit=count)
        return _run_single_knowledge_search(
            term,
            category=category,
            limit=count,
            include_unobtainable=include_unobtainable,
        )

    def _run() -> dict[str, Any]:
        if source == "wiki":
            from poe2brain.knowledge.community import execute_community_wiki

            if queries is not None or category:
                raise ValueError("Wiki lookup takes a single query without a category.")
            return execute_community_wiki(query)
        if campaign:
            from poe2brain.knowledge.campaign import execute_campaign_route, execute_campaign_status

            db = common.get_knowledge_service().db
            if client_log is not None:
                return execute_campaign_status(db, client_log.splitlines(), class_name)
            return execute_campaign_route(db, act)
        if queries is not None:
            cleaned = [str(q).strip() for q in queries if str(q).strip()]
            if not cleaned:
                raise ValueError("Provide at least one non-empty query in `queries`.")
            per_limit = max(1, min(int(limit), 6))
            items = [_search(q, per_limit) for q in cleaned[:_MAX_BATCH_KNOWLEDGE_QUERIES]]
            return {
                "batch": True,
                "category": category,
                "count": len(items),
                "truncated": len(cleaned) > _MAX_BATCH_KNOWLEDGE_QUERIES,
                "queries": items,
            }
        return _search(query, limit)

    return common._safe_tool_call(_run)


def poe2_pob_audit(
    source: str | None = None,
    slot: str = "main",
    apply_dewater: bool = False,
    lang: BuildLanguage | None = None,
    open_browser: bool = False,
    skill_group: int | None = None,
    overcap_target: int = 30,
    full: bool = False,
) -> dict[str, Any]:
    """Raw vs sustainable Pinnacle stats."""

    def _run() -> dict[str, Any]:
        from poe2brain.pob.slim import project_pob_audit

        svc = common.get_build_service()
        if source:
            svc.load_build(source, slot=slot, skill_group=skill_group)
            common.save_pob_slot_snapshot(svc, slot, new_build=True)
        else:
            common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        audit = svc.audit_build(
            slot=slot,
            apply_dewater=apply_dewater,
            skill_group=skill_group,
            overcap_target=overcap_target,
            lang=lang,
        )
        if apply_dewater:
            common.save_pob_slot_snapshot(svc, slot)
        return project_pob_audit(audit.model_dump(mode="json"), full=full)

    return common._safe_tool_call(_run, lang=lang, open_browser=open_browser or None)


def poe2_trade_link(
    preset: str | None = None,
    category: list[str] | str | None = None,
    base_type: str | None = None,
    unique_name: str | None = None,
    rarity: str | None = None,
    stats: list[Any] | dict[str, Any] | str | None = None,
    any_stats: list[Any] | str | None = None,
    min_any_match: int | None = None,
    max_any_match: int | None = None,
    count_groups: list[dict[str, Any]] | None = None,
    weight_groups: list[dict[str, Any]] | None = None,
    weighted_stats: dict[str, float] | list[Any] | None = None,
    min_weight: float | None = None,
    max_weight: float | None = None,
    exclude_stats: list[Any] | str | None = None,
    min_ilvl: int | None = None,
    max_ilvl: int | None = None,
    min_quality: int | None = None,
    max_quality: int | None = None,
    min_dps: float | None = None,
    max_dps: float | None = None,
    min_pdps: float | None = None,
    min_edps: float | None = None,
    min_aps: float | None = None,
    min_crit: float | None = None,
    max_reload_time: float | None = None,
    min_ar: int | None = None,
    min_ev: int | None = None,
    min_es: int | None = None,
    min_ward: int | None = None,
    min_block: int | None = None,
    min_spirit: int | None = None,
    min_sockets: int | None = None,
    max_sockets: int | None = None,
    min_empty_sockets: int | None = None,
    max_level: int | None = None,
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
    status: str = "securable",
    sort: str | dict[str, str] | None = None,
    league: str = DEFAULT_LEAGUE,
    live: bool | None = None,
    fetch_sample: int = 0,
    exchange_want: list[str] | str | None = None,
    exchange_have: list[str] | str | None = None,
    min_stock: int | None = None,
    list_presets: bool = False,
    search_stats: str | None = None,
    search_domain: str = "explicit",
    search_limit: int = 10,
    open_browser: bool = False,
    buyout_only: bool | None = None,
    securable: bool | None = None,
    online: bool | None = None,
    from_build: str | None = None,
    max_pdps: float | None = None,
    max_edps: float | None = None,
    max_aps: float | None = None,
    max_crit: float | None = None,
    max_ar: int | None = None,
    max_ev: int | None = None,
    max_es: int | None = None,
    max_block: int | None = None,
    max_spirit: int | None = None,
    max_rune_sockets: int | None = None,
    min_rune_sockets: int | None = None,
    min_level: int | None = None,
    max_gem_sockets: int | None = None,
    gem_level: int | None = None,
    gem_sockets: int | None = None,
    curate: bool = False,
    top_k: int = 3,
    slot: str | None = None,
    pob_objective: str | None = None,
    shopping_list: list[dict[str, Any]] | None = None,
    adaptive: bool = False,
) -> dict[str, Any]:
    """Curate Top-K value picks or build Trade2 links."""
    from poe2brain.mcp.trade_tools import execute_trade_link

    return common._safe_tool_call(
        lambda: execute_trade_link(
            preset=preset,
            buyout_only=buyout_only,
            securable=securable,
            online=online,
            from_build=from_build,
            league=league,
            status=status,
            sort=sort,
            live=live,
            open_browser=open_browser,
            fetch_sample=fetch_sample,
            adaptive=adaptive,
            category=category,
            base_type=base_type,
            unique_name=unique_name,
            rarity=rarity,
            min_ilvl=min_ilvl,
            max_ilvl=max_ilvl,
            min_quality=min_quality,
            max_quality=max_quality,
            stats=stats,
            any_stats=any_stats,
            min_any_match=min_any_match,
            max_any_match=max_any_match,
            count_groups=count_groups,
            weight_groups=weight_groups,
            weighted_stats=weighted_stats,
            min_weight=min_weight,
            max_weight=max_weight,
            exclude_stats=exclude_stats,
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
            include_semi_finished=include_semi_finished,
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
            list_presets=list_presets,
            search_stats=search_stats,
            search_domain=search_domain,
            search_limit=search_limit,
            curate=curate,
            top_k=top_k,
            slot=slot,
            pob_objective=pob_objective,
            shopping_list=shopping_list,
        ),
        open_browser=open_browser or None,
    )


def poe2_ninja_search(
    league: str = DEFAULT_LEAGUE,
    preset: Literal["sleeper", "zoom_mapper", "league_start", "boss_killer", "hc_tank"]
    | None = None,
    class_name: str | None = None,
    ascendancy: str | None = None,
    skill: str | None = None,
    support_gem: str | None = None,
    unique_item: str | None = None,
    exclude_uniques: list[str] | str | None = None,
    max_uniques: int | None = None,
    keystone: str | None = None,
    weapon_type: str | None = None,
    min_dps: float | None = None,
    min_ehp: float | None = None,
    sort_by: Literal["dps", "ehp", "level", "es", "life", "sleeper", "mobility"] | None = None,
    ssf_viable_first: bool = False,
    limit: int = 15,
    refresh_live_top: int = 0,
    include_pob_code: bool = False,
) -> dict[str, Any]:
    """Find builds. Use ! to exclude."""
    from poe2brain.mcp.ninja_tools import execute_ninja_search

    return common._safe_tool_call(
        lambda: execute_ninja_search(
            league=league,
            preset=preset,
            class_name=class_name,
            ascendancy=ascendancy,
            skill=skill,
            support_gem=support_gem,
            unique_item=unique_item,
            exclude_uniques=exclude_uniques,
            max_uniques=max_uniques,
            keystone=keystone,
            weapon_type=weapon_type,
            min_dps=min_dps,
            min_ehp=min_ehp,
            sort_by=sort_by,
            ssf_viable_first=ssf_viable_first,
            limit=limit,
            refresh_live_top=refresh_live_top,
            include_pob_code=include_pob_code,
        )
    )


async def poe2_module(
    action: Literal["list", "describe", "call"],
    module: str | None = None,
    tool: str | None = None,
    args: dict[str, Any] | None = None,
) -> str:
    """List modules and tools, describe one module's schemas, or call its exact tool with args."""
    from poe2brain.mcp.catalog import MODULE_TOOLS, SUMMARIES

    if module == "craft":
        module = "crafting"
    if action == "list":
        if module is not None or tool is not None or args is not None:
            raise ValueError("list accepts only action")
        result = {
            "modules": [
                {"name": name, "summary": SUMMARIES[name], "tools": names}
                for name, names in MODULE_TOOLS.items()
            ]
        }
    elif module not in MODULE_TOOLS:
        raise ValueError(f"Unknown module {module!r}. Use action='list'.")
    elif action == "describe":
        if tool is not None or args is not None:
            raise ValueError("describe accepts only action and module")
        result = {
            "module": module,
            "tools": [
                {"name": t.name, "description": t.description, "inputSchema": t.parameters}
                for t in map(common.registered_tool, MODULE_TOOLS[module])
            ],
        }
    else:
        if tool not in MODULE_TOOLS[module]:
            raise ValueError(f"Unknown tool {tool!r} in module {module!r}. Use action='describe'.")
        target = common.registered_tool(tool)
        inputs = args or {}
        unknown = inputs.keys() - target.parameters["properties"].keys()
        if unknown:
            raise ValueError(f"Unknown arguments for {tool}: {sorted(unknown)}")
        return await target.run(inputs)
    return json.dumps(result, ensure_ascii=False, separators=(",", ":"))
