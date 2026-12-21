# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from poe2brain.config import CN_IMPORT_HELP, DEFAULT_LEAGUE, GameRealm, get_game_realm
from poe2brain.knowledge.zh_aliases import BuildLanguage
from poe2brain.mcp import common
from poe2brain.mcp.core_tools import poe2_pob_audit as poe2_pob_audit
from poe2brain.models.builds import GemEdit
from poe2brain.pob.build_state import (
    execute_pob_checkpoint,
    execute_pob_export,
    execute_pob_variant,
)
from poe2brain.pob.slot_state import sync_local_save


def poe2_pob_load(
    source: str,
    slot: str = "main",
    level: int | None = None,
    lang: BuildLanguage | None = None,
    skill_group: int | None = None,
    open_browser: bool = False,
) -> dict[str, Any]:
    """Load code/URL/XML/.build. See skill_groups for IDs."""

    def _run() -> dict[str, Any]:
        svc = common.get_build_service()
        stats = svc.load_build(source, slot=slot, level=level, skill_group=skill_group)
        common.save_pob_slot_snapshot(svc, slot, new_build=True)
        out = stats.model_dump(mode="json")
        out["slot"] = slot
        return out

    return common._safe_tool_call(_run, lang=lang, open_browser=open_browser or None)


def poe2_pob_stats(
    slot: str = "main",
    lang: BuildLanguage | None = None,
    full: bool = False,
    spec: Literal["list", "select", "copy"] | None = None,
    itemset: Literal["list", "select", "copy"] | None = None,
    target: str | None = None,
    name: str | None = None,
) -> dict[str, Any]:
    """Stats or spec/itemset actions by ID or title."""

    def _run() -> dict[str, Any]:
        from poe2brain.pob.slim import project_pob_stats

        svc = common.get_build_service()
        if spec is not None or itemset is not None:
            return execute_pob_variant(
                svc, slot, spec=spec, itemset=itemset, target=target, name=name
            )
        common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        out = svc.get_stats(slot=slot).model_dump(mode="json")
        out["slot"] = slot
        return project_pob_stats(out, full=full)

    return common._safe_tool_call(_run, lang=lang)


def _normalize_pob2_item_text(item_text: str) -> str:
    from poe2brain.pob.cn import normalize_item_text_for_pob2 as normalize_cn_item_text

    translated = normalize_cn_item_text(item_text)
    return common.normalize_item_text_for_pob2(translated)


def poe2_pob_eval_item(
    equip_slot: str | None = None,
    item_text: str | None = None,
    slot: str = "main",
    price_exalted: float | None = None,
    rank_uniques_slot: str | None = None,
    metric: str = "CombinedDPS",
    limit: int = 10,
    gear_score: bool = False,
    orb: str | None = None,
    omen: list[str] | str | None = None,
) -> dict[str, Any]:
    """Test swaps, score gear, rank uniques or price orbs."""

    def _run() -> dict[str, Any]:
        svc = common.get_build_service()
        common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        if orb is not None:
            from poe2brain.crafting.orb_value import execute_orb_value

            if not item_text or not equip_slot or gear_score or rank_uniques_slot:
                raise ValueError("Use orb with item_text and equip_slot for a single item.")
            return execute_orb_value(
                svc,
                slot=slot,
                equip_slot=equip_slot,
                item_text=item_text,
                orb=orb,
                omens=common._coerce_str_list(omen),
            )
        if gear_score:
            from poe2brain.pob.gear_score import execute_gear_score

            if any(v is not None for v in (item_text, price_exalted, rank_uniques_slot)):
                raise ValueError("Use gear_score separately from item swaps and rank_uniques_slot")
            return execute_gear_score(svc, slot=slot, equip_slot=equip_slot)
        if rank_uniques_slot is not None:
            from poe2brain.pob.upgrades import execute_rank_uniques

            if equip_slot or item_text or price_exalted is not None:
                raise ValueError("Use rank_uniques_slot separately from a single item swap")
            return execute_rank_uniques(
                svc, slot=slot, rank_uniques_slot=rank_uniques_slot, metric=metric, limit=limit
            )
        if not equip_slot or not item_text:
            raise ValueError("Provide equip_slot and item_text or rank_uniques_slot")
        diff = svc.diff_item(
            item_text,
            target_slot=equip_slot,
            slot=slot,
            price_exalted=price_exalted,
        )
        return diff.model_dump(mode="json")

    return common._safe_tool_call(_run)


def poe2_pob_stat_weights(
    equip_slot: str,
    objective: str = "balanced",
    slot: str = "main",
    league: str = DEFAULT_LEAGUE,
    max_exalted: float | None = None,
    securable_only: bool = True,
) -> dict[str, Any]:
    """Marginal weights and Trade2 filter."""

    def _run() -> dict[str, Any]:
        svc = common.get_build_service()
        common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        metric = common.normalize_pob_objective(objective)
        weights = svc.compute_slot_trade_weights(
            equip_slot,
            build_slot=slot,
            metric=metric,
            league=league,
            max_price_exalted=max_exalted,
            securable_only=securable_only,
        )
        return weights.model_dump(mode="json")

    return common._safe_tool_call(_run)


def poe2_pob_suggest_nodes(
    mode: Literal["perPoint", "total", "anoint", "megalomaniac", "search"] = "perPoint",
    slot: str = "main",
    top: int = 10,
    stat: str = "FullDPS",
    max_path_dist: int = 8,
    include_keystones: bool = False,
    query: str | None = None,
    budget_points: int = 0,
    max_exalted: float | None = None,
    securable_only: bool = True,
    league: str = DEFAULT_LEAGUE,
    lang: BuildLanguage | None = None,
) -> dict[str, Any]:
    """Nearby notables, anoints or Megalomaniac combos."""

    def _run() -> dict[str, Any]:
        svc = common.get_build_service()
        common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        if mode == "search" or query:
            if not query:
                raise ValueError(
                    "Pass `query` (e.g. 'Chaos Resistance', 'Spirit', '格挡') for mode='search'."
                )
            rep = svc.search_passive_tree(
                query,
                slot=slot,
                max_path_dist=max(max_path_dist, 30),
                top_n=top,
                budget_points=budget_points,
            )
            return rep.model_dump(mode="json")
        if mode == "megalomaniac":
            rep = svc.find_megalomaniac_upgrades(
                slot=slot,
                stat=stat,
                top_notables=max(top, 15),
                top_combos=top,
                max_exalted=max_exalted,
                securable_only=securable_only,
                league=league,
            )
            out = rep.model_dump(mode="json")
            out["mode"] = "megalomaniac"
            return out
        nodes = svc.rank_passive_upgrades(
            slot=slot,
            mode=mode,
            stat=stat,
            max_path_dist=max_path_dist,
            top_n=top,
            include_keystones=include_keystones,
        )
        cur_stats = svc.get_stats(slot=slot)
        uncapped: dict[str, float] = {}
        for rname, gap in (
            ("fire", cur_stats.missing_fire_resist),
            ("cold", cur_stats.missing_cold_resist),
            ("lightning", cur_stats.missing_lightning_resist),
        ):
            if gap > 0:
                uncapped[rname] = round(gap, 1)
        payload: dict[str, Any] = {
            "slot": slot,
            "mode": mode,
            "stat": stat,
            "count": len(nodes),
            "upgrades": [n.model_dump(mode="json") for n in nodes],
        }
        if cur_stats.level >= 45 and uncapped:
            payload["survival_check"] = {
                "level": cur_stats.level,
                "fire_resist": cur_stats.fire_resist,
                "cold_resist": cur_stats.cold_resist,
                "lightning_resist": cur_stats.lightning_resist,
                "chaos_resist": cur_stats.chaos_resist,
                "missing_elemental_resistances": uncapped,
                "life": cur_stats.life,
                "energy_shield": cur_stats.energy_shield,
                "total_ehp": cur_stats.total_ehp,
                "note": (
                    "Elemental resistances are below cap after Act/Endgame penalties; "
                    "plan gear/rune/passive resistance budget alongside pure DPS nodes."
                ),
            }
        return payload

    return common._safe_tool_call(_run, lang=lang)


def poe2_pob_optimize_runes(
    slot: str = "main",
    objective: Literal["balanced", "dps", "ehp", "spirit", "rarity"] = "balanced",
    max_budget_exalted: float | None = None,
    league: str = DEFAULT_LEAGUE,
    offline_prices: bool = False,
    equip_slot: str | None = None,
) -> dict[str, Any]:
    """Optimize runes and Soul Cores."""

    def _run() -> dict[str, Any]:
        svc = common.get_build_service()
        common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
        rep = svc.optimize_rune_sockets(
            slot=slot,
            objective=objective,
            max_budget_exalted=max_budget_exalted,
            league=league,
            offline_prices=offline_prices,
            equip_slot=equip_slot,
        )
        return rep.model_dump(mode="json")

    return common._safe_tool_call(_run)


def execute_pob_compare(
    *,
    slot_a: str | None = None,
    slot_b: str = "main",
    dewater: bool = False,
    attribute: bool = False,
    target_checklist: bool = False,
    peers: list[str] | None = None,
    peer_filter: dict[str, Any] | None = None,
    guide_text: str | None = None,
) -> dict[str, Any]:
    svc = common.get_build_service()
    if peers is not None or peer_filter is not None:
        from poe2brain.pob.peers import compare_peers, local_peers

        if peers is not None and peer_filter is not None:
            raise ValueError("Choose peers or peer_filter")
        common.ensure_pob_slot_loaded(svc, slot=slot_b, require_existing=True)
        if peer_filter is not None:
            records = local_peers(**peer_filter)
        else:
            records = []
            for source in peers:
                if source.strip().lower().startswith(("https://", "http://")):
                    peer = common.get_ninja_service().fetch_character(source, load_into_pob=False)
                    records.append({"pob_code": peer.pob_code, "notes": peer.notes})
                else:
                    records.append({"pob_code": source})
        return compare_peers(svc, slot_b, records)
    if guide_text is not None:
        from poe2brain.pob.guide_importers import parse_guide_text

        if attribute:
            raise ValueError("Attribution requires two builds. Guide text supplies names only.")
        guide = parse_guide_text(guide_text)
        current = slot_a or slot_b
        common.ensure_pob_slot_loaded(svc, slot=current, require_existing=True)
        return {"target_checklist": svc.compare_target_checklist(current, guide, dewater=dewater)}

    slot_a = slot_a or "early"
    common.ensure_pob_slot_loaded(svc, slot=slot_a, require_existing=True)
    common.ensure_pob_slot_loaded(svc, slot=slot_b, require_existing=True)
    if dewater and attribute and hasattr(svc, "_reuse_dewatered_stats"):
        from poe2brain.pob.what_if import _export_dewatered_snapshot

        dw_a = _export_dewatered_snapshot(svc, slot_a)
        dw_b = _export_dewatered_snapshot(svc, slot_b)
        with svc._reuse_dewatered_stats({slot_a: dw_a[2], slot_b: dw_b[2]}):
            comp = svc.compare_slots(slot_a=slot_a, slot_b=slot_b, dewater=True)
        out = comp.model_dump(mode="json")
        attr = svc._attribute_compare_slots(
            slot_a=slot_a,
            slot_b=slot_b,
            dewater=True,
            precomputed_a=dw_a,
            precomputed_b=dw_b,
        )
        out["attribution"] = attr.model_dump(mode="json")
        if target_checklist:
            out["target_checklist"] = svc.compare_target_checklist(
                slot_a=slot_a, slot_b=slot_b, dewater=True
            )
        return out

    comp = svc.compare_slots(slot_a=slot_a, slot_b=slot_b, dewater=dewater)
    out = comp.model_dump(mode="json")
    if attribute:
        attr = svc._attribute_compare_slots(slot_a=slot_a, slot_b=slot_b, dewater=dewater)
        out["attribution"] = attr.model_dump(mode="json")
    if target_checklist:
        out["target_checklist"] = svc.compare_target_checklist(
            slot_a=slot_a, slot_b=slot_b, dewater=dewater
        )
    return out


def execute_pob_hc_audit(
    *,
    source: str | None = None,
    slot: str = "main",
    top_nodes: int = 5,
    apply_dewater: bool = False,
    overcap_target: int = 30,
    lang: BuildLanguage | None = None,
    death_recap: str | None = None,
    client_log: str | None = None,
    boss: str | None = None,
    character_name: str | None = None,
) -> dict[str, Any]:
    from poe2brain.pob.hc_audit import audit_hc_readiness

    svc = common.get_build_service()
    if source and source.strip():
        svc.load_build(source.strip(), slot=slot)
        common.save_pob_slot_snapshot(svc, slot, new_build=True)
    else:
        common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    report = audit_hc_readiness(
        svc,
        death_recap=death_recap,
        client_log=client_log,
        character_name=character_name,
        slot=slot,
        apply_dewater=apply_dewater,
        top_defensive_nodes=top_nodes,
        overcap_target=overcap_target,
        lang=lang,
    )
    if apply_dewater:
        common.save_pob_slot_snapshot(svc, slot)
    out = report.model_dump(mode="json")
    if boss is not None:
        from poe2brain.pob.encounters import boss_check

        out["boss_check"] = boss_check(
            svc,
            slot,
            boss,
            report.dewatered_audit.sustainable_pinnacle_stats,
            report.trial_readiness,
        )
    return out


def poe2_pob_compare(
    slot_a: str | None = None,
    slot_b: str = "main",
    dewater: bool = False,
    attribute: bool = False,
    target_checklist: bool = False,
    lang: BuildLanguage | None = None,
    peers: list[str] | None = None,
    peer_filter: dict[str, Any] | None = None,
    guide_text: str | None = None,
    build_a: str | None = None,
    build_b: str | None = None,
) -> dict[str, Any]:
    """Compare slots (swap_safety.refund_now), a guide or Ninja peers."""
    if build_a is not None or build_b is not None:
        from poe2brain.pob.diff import diff_builds

        def compare_inputs() -> dict:
            if not build_a or not build_b:
                raise ValueError("Supply both build_a and build_b")
            return diff_builds(common.get_build_service(), build_a, build_b)

        return common._safe_tool_call(compare_inputs, lang=lang)
    return common._safe_tool_call(
        lambda: execute_pob_compare(
            slot_a=slot_a,
            slot_b=slot_b,
            dewater=dewater,
            attribute=attribute,
            target_checklist=target_checklist,
            peers=peers,
            peer_filter=peer_filter,
            guide_text=guide_text,
        ),
        lang=lang,
    )


def poe2_pob_hc_audit(
    source: str | None = None,
    slot: str = "main",
    top_nodes: int = 5,
    apply_dewater: bool = False,
    overcap_target: int = 30,
    lang: BuildLanguage | None = None,
    death_recap: str | None = None,
    client_log: str | None = None,
    boss: str | None = None,
    character_name: str | None = None,
) -> dict[str, Any]:
    """Check boss survival and diagnose deaths. Pass character_name to count its named deaths."""
    return common._safe_tool_call(
        lambda: execute_pob_hc_audit(
            source=source,
            slot=slot,
            top_nodes=top_nodes,
            death_recap=death_recap,
            client_log=client_log,
            character_name=character_name,
            boss=boss,
            apply_dewater=apply_dewater,
            overcap_target=overcap_target,
            lang=lang,
        ),
        lang=lang,
    )


def execute_pob_calc_breakdown(
    *,
    query: str,
    slot: str = "main",
    skill_group: int | None = None,
    max_mods: int = 40,
) -> dict[str, Any]:
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    report = svc.explain_calc(
        query,
        slot=slot,
        skill_group=skill_group,
        max_mods=max_mods,
    )
    return report.model_dump(mode="json")


def execute_pob_supports(
    *,
    slot: str = "main",
    group_index: int | None = None,
    replace_gem_slot: int | None = None,
    replace_gem: str | None = None,
    best_swap: bool = False,
    dewater: bool = False,
    max_tier: int | None = None,
    include_lineage: bool = True,
    exclude_lineage_conflicts: bool = False,
    top_n: int = 15,
    check_support: str | None = None,
    check_only: bool = False,
    optimize: bool = False,
    sockets: int = 5,
    max_evals: int = 48,
    swaps: list[str] | None = None,
) -> dict[str, Any]:
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    if swaps is not None:
        from poe2brain.pob.swaps import compare_support_swaps

        if (
            optimize
            or replace_gem_slot
            or replace_gem
            or best_swap
            or check_support
            or check_only
            or dewater
            or group_index is not None
        ):
            raise ValueError("Use swaps alone on the main skill for clear and Pinnacle trials")
        return compare_support_swaps(
            svc, slot, swaps, max_tier=max_tier, include_lineage=include_lineage
        )
    if optimize:
        from poe2brain.pob.optimization import execute_optimization

        if replace_gem_slot or replace_gem or best_swap or check_support or check_only or dewater:
            raise ValueError("Use optimize separately from single-gem checks, swaps and dewater")
        if group_index is not None:
            skills = svc.bridge.call("get_build_summary", {"slot": slot})["skills"]
            if group_index != skills["mainSocketGroup"]:
                raise ValueError("Support optimization uses the main skill group")
        return execute_optimization(
            svc,
            slot=slot,
            mode="supports",
            sockets=sockets,
            max_evals=max_evals,
            max_tier=max_tier,
            include_lineage=include_lineage,
        )
    report = svc.rank_support_gems(
        slot=slot,
        group_index=group_index,
        replace_gem_slot=replace_gem_slot,
        replace_gem=replace_gem,
        best_swap=best_swap,
        dewater=dewater,
        max_tier=max_tier,
        include_lineage=include_lineage,
        exclude_lineage_conflicts=exclude_lineage_conflicts,
        check_support=check_support,
        check_only=check_only,
        top_n=top_n,
    )
    return report.model_dump(mode="json")


def execute_pob_radius_jewels(
    *,
    jewel_name: str = "Controlled Metamorphosis",
    slot: str = "main",
    stat: str = "FullDPS",
    max_path_dist: int = 10,
    top_n: int = 10,
) -> dict[str, Any]:
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    report = svc.rank_radius_jewels(
        jewel_name=jewel_name,
        slot=slot,
        stat=stat,
        max_path_dist=max_path_dist,
        top_n=top_n,
    )
    return report.model_dump(mode="json")


def execute_pob_what_if(
    *,
    slot: str = "main",
    equip_items: Mapping[str, str] | Sequence[str] | None = None,
    edit_slot: str | None = None,
    add_mod_lines: Sequence[str] | str | None = None,
    remove_mod_substrings: Sequence[str] | str | None = None,
    set_quality: int | None = None,
    main_skill_group: int | None = None,
    main_active_skill: int | None = None,
    gem_edits: Sequence[GemEdit] | None = None,
    alloc_node_ids: Sequence[int] | None = None,
    dealloc_node_ids: Sequence[int] | None = None,
    set_config: Mapping[str, Any] | Sequence[str] | str | None = None,
    level: int | None = None,
    borrow_from_slot: str | None = None,
    borrow_slots: Sequence[str] | str | None = None,
    borrow_main_skill: bool = False,
    include_scenario_matrix: bool = False,
    apply: bool = False,
    solve_for: str | None = None,
    target: str | None = None,
    optimize_goal: Literal["dps", "ehp"] | None = None,
    points: int = 4,
    max_evals: int = 64,
    preset_save: str | None = None,
    preset_apply: str | None = None,
    preset_list: bool = False,
    candidates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    from poe2brain.pob.what_if import combat_preset_diff, combat_presets, save_combat_preset

    if sum((preset_save is not None, preset_apply is not None, preset_list)) > 1:
        raise ValueError("Choose one preset action")
    if preset_list:
        return {"presets": sorted(combat_presets())}
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    if preset_save is not None:
        return save_combat_preset(svc, slot, preset_save)
    if preset_apply is not None:
        set_config = combat_preset_diff(svc, slot, preset_apply) | common.parse_config_kv_pairs(
            set_config
        )
    if (
        candidates is not None
        or optimize_goal is not None
        or solve_for is not None
        or target is not None
    ):
        from poe2brain.pob.what_if import execute_solve_for

        if (
            equip_items
            or main_skill_group is not None
            or main_active_skill is not None
            or gem_edits
            or edit_slot
            or add_mod_lines
            or remove_mod_substrings
            or set_quality is not None
            or alloc_node_ids
            or dealloc_node_ids
            or set_config
            or level is not None
            or borrow_from_slot
            or borrow_slots
            or borrow_main_skill
            or include_scenario_matrix
            or apply
        ):
            raise ValueError("Use solve_for or optimize_goal separately from edits or scenarios")
        if candidates is not None:
            if any(v is not None for v in (solve_for, target, optimize_goal)):
                raise ValueError("Use candidates separately from solve_for or optimize_goal")
            from poe2brain.pob.what_if import compare_variants

            return compare_variants(svc, candidates, slot=slot)
        if optimize_goal is not None:
            from poe2brain.pob.optimization import execute_optimization

            if solve_for is not None or target is not None:
                raise ValueError("Use optimize_goal separately from solve_for and target")
            return execute_optimization(
                svc, slot=slot, mode="joint", goal=optimize_goal, points=points, max_evals=max_evals
            )
        return execute_solve_for(svc, slot=slot, solve_for=solve_for, target=target)
    if borrow_from_slot:
        common.ensure_pob_slot_loaded(svc, slot=borrow_from_slot, require_existing=True)

    resolved_equips: dict[str, str] = {}
    if isinstance(equip_items, Mapping):
        for eq_s, raw_txt in equip_items.items():
            resolved_equips[str(eq_s)] = _normalize_pob2_item_text(str(raw_txt))
    elif equip_items:
        for entry in equip_items:
            if "=" not in entry:
                raise ValueError(f"Expected 'Slot=ItemTextOrPath' for equip_items, got {entry!r}")
            eq_s, rhs = entry.split("=", 1)
            rhs_str = rhs.strip()
            cand_p = Path(rhs_str).expanduser()
            if "\n" not in rhs_str and cand_p.is_file():
                rhs_str = cand_p.read_text(encoding="utf-8")
            resolved_equips[eq_s.strip()] = _normalize_pob2_item_text(rhs_str.replace("\\n", "\n"))

    report = svc.what_if(
        slot=slot,
        equip_items=resolved_equips or None,
        edit_slot=edit_slot,
        add_mod_lines=common._coerce_str_list(add_mod_lines) or None,
        remove_mod_substrings=common._coerce_str_list(remove_mod_substrings) or None,
        set_quality=set_quality,
        main_skill_group=main_skill_group,
        main_active_skill=main_active_skill,
        gem_edits=gem_edits,
        alloc_node_ids=list(alloc_node_ids) if alloc_node_ids else None,
        dealloc_node_ids=list(dealloc_node_ids) if dealloc_node_ids else None,
        set_config=common.parse_config_kv_pairs(set_config) or None,
        level=level,
        borrow_from_slot=borrow_from_slot,
        borrow_slots=common._coerce_csv_or_list(borrow_slots) or None,
        borrow_main_skill=borrow_main_skill,
        include_scenario_matrix=include_scenario_matrix,
        apply=apply,
    )
    if apply and report.applied:
        common.save_pob_slot_snapshot(svc, slot)
    if preset_apply is not None:
        return {**report.model_dump(mode="json"), "preset": preset_apply, "config_diff": set_config}
    return report.model_dump(mode="json")


def poe2_pob_calc_breakdown(
    query: str = "FullDPS",
    slot: str = "main",
    skill_group: int | None = None,
    max_mods: int = 40,
    lang: BuildLanguage | None = None,
) -> dict[str, Any]:
    """Trace formulas and modifiers."""
    return common._safe_tool_call(
        lambda: execute_pob_calc_breakdown(
            query=query,
            slot=slot,
            skill_group=skill_group,
            max_mods=max_mods,
        ),
        lang=lang,
    )


def poe2_pob_supports(
    slot: str = "main",
    group_index: int | None = None,
    replace_gem_slot: int | None = None,
    replace_gem: str | None = None,
    best_swap: bool = False,
    dewater: bool = False,
    max_tier: int | None = None,
    include_lineage: bool = True,
    exclude_lineage_conflicts: bool = False,
    top_n: int = 15,
    lang: BuildLanguage | None = None,
    check_support: str | None = None,
    check_only: bool = False,
    optimize: bool = False,
    sockets: int = 5,
    max_evals: int = 48,
    swaps: list[str] | None = None,
) -> dict[str, Any]:
    """Rank, check_only or test 1–2 Old=New swaps."""
    return common._safe_tool_call(
        lambda: execute_pob_supports(
            swaps=swaps,
            optimize=optimize,
            sockets=sockets,
            max_evals=max_evals,
            slot=slot,
            group_index=group_index,
            replace_gem_slot=replace_gem_slot,
            replace_gem=replace_gem,
            best_swap=best_swap,
            dewater=dewater,
            max_tier=max_tier,
            include_lineage=include_lineage,
            exclude_lineage_conflicts=exclude_lineage_conflicts,
            check_support=check_support,
            check_only=check_only,
            top_n=top_n,
        ),
        lang=lang,
    )


def poe2_pob_radius_jewels(
    jewel_name: str = "Controlled Metamorphosis",
    slot: str = "main",
    stat: str = "FullDPS",
    max_path_dist: int = 10,
    top_n: int = 10,
) -> dict[str, Any]:
    """Rank sockets for radius jewels."""
    return common._safe_tool_call(
        lambda: execute_pob_radius_jewels(
            jewel_name=jewel_name,
            slot=slot,
            stat=stat,
            max_path_dist=max_path_dist,
            top_n=top_n,
        )
    )


def poe2_pob_what_if(
    slot: str = "main",
    equip_items: dict[str, str] | list[str] | None = None,
    edit_slot: str | None = None,
    add_mod_lines: list[str] | str | None = None,
    remove_mod_substrings: list[str] | str | None = None,
    set_quality: int | None = None,
    alloc_node_ids: list[int] | None = None,
    dealloc_node_ids: list[int] | None = None,
    set_config: dict[str, Any] | list[str] | str | None = None,
    level: int | None = None,
    borrow_from_slot: str | None = None,
    borrow_slots: list[str] | str | None = None,
    borrow_main_skill: bool = False,
    include_scenario_matrix: bool = False,
    apply: bool = False,
    solve_for: str | None = None,
    target: str | None = None,
    main_skill_group: int | None = None,
    main_active_skill: int | None = None,
    gem_edits: list[GemEdit] | None = None,
    optimize_goal: Literal["dps", "ehp"] | None = None,
    points: int = 4,
    max_evals: int = 64,
    preset_save: str | None = None,
    preset_apply: str | None = None,
    preset_list: bool = False,
    candidates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Preview edits. apply persists. Set solve_for with target or optimize_goal."""
    return common._safe_tool_call(
        lambda: execute_pob_what_if(
            candidates=candidates,
            optimize_goal=optimize_goal,
            points=points,
            max_evals=max_evals,
            slot=slot,
            preset_save=preset_save,
            preset_apply=preset_apply,
            preset_list=preset_list,
            equip_items=equip_items,
            edit_slot=edit_slot,
            add_mod_lines=add_mod_lines,
            remove_mod_substrings=remove_mod_substrings,
            set_quality=set_quality,
            main_skill_group=main_skill_group,
            main_active_skill=main_active_skill,
            gem_edits=gem_edits,
            alloc_node_ids=alloc_node_ids,
            dealloc_node_ids=dealloc_node_ids,
            set_config=set_config,
            level=level,
            borrow_from_slot=borrow_from_slot,
            borrow_slots=borrow_slots,
            borrow_main_skill=borrow_main_skill,
            include_scenario_matrix=include_scenario_matrix,
            apply=apply,
            solve_for=solve_for,
            target=target,
        )
    )


def execute_pob_import_local(
    *,
    name_or_path: str | None = None,
    builds_dir: str | None = None,
    slot: str = "main",
    reload: str | None = None,
    list_only: bool = False,
) -> dict[str, Any]:
    from poe2brain.pob.local_sync import discover_local_pob2_builds, resolve_local_pob2_build

    dir_path = Path(builds_dir).expanduser() if builds_dir else None
    if list_only:
        return discover_local_pob2_builds(builds_dir=dir_path).model_dump(mode="json")

    svc = common.get_build_service()
    target_xml = None
    if name_or_path or builds_dir or reload is None:
        target_xml = resolve_local_pob2_build(name_or_path, builds_dir=dir_path)
    target_xml = sync_local_save(svc, slot, target_xml, reload)
    stats = svc.get_stats(slot=slot)
    result: dict[str, Any] = {
        "slot": slot,
        "source_path": str(target_xml),
        "build_name": target_xml.stem,
        "stats": stats.model_dump(mode="json"),
    }
    result.update(_notes_for_build(target_xml.stem, stats.campaign))
    return result


def _notes_for_build(build_name: str, campaign: Any) -> dict[str, Any]:
    """The player-notes character matching the build, and a stage warning, when that module
    is installed."""
    try:
        from poe2brain.notes import character_for_build, stage_check  # optional: player notes
    except ImportError:
        return {}
    character = character_for_build(build_name)
    if not character:
        return {}
    out: dict[str, Any] = {"notes_character": character}
    stage = character["fields"].get("stage")
    penalty = campaign.resistance_penalty if campaign else None
    if stage and (warning := stage_check(stage, penalty)):
        out["stage_warning"] = warning
    return out


def execute_pob_import_character(
    *,
    character_name: str | None = None,
    realm: str = "poe2",
    slot: str = "main",
    list_only: bool = False,
    oauth_action: Literal["status", "start", "complete"] | None = None,
    oauth_callback: str | None = None,
    open_browser: bool = False,
) -> dict[str, Any]:
    from poe2brain.pob.oauth import GggOAuthClient

    if oauth_action is not None:
        oauth = GggOAuthClient()
        if oauth_action == "status":
            return oauth.status().model_dump(mode="json")
        if oauth_action == "start":
            return oauth.start_login(open_browser=open_browser).model_dump(mode="json")
        if oauth_action == "complete":
            if not oauth_callback:
                raise ValueError("Provide oauth_callback URL or code when oauth_action='complete'.")
            return oauth.complete_login(oauth_callback).model_dump(mode="json")

    from poe2brain.pob.poe2db_export import cn_export_name
    from poe2brain.pob.wegame import wegame_share_code

    is_cn_url = bool(
        character_name
        and "://" in character_name
        and any(h in character_name.lower() for h in ("wegame.com.cn", "poe2db.tw/cn/qq_build"))
    )
    if get_game_realm() == GameRealm.CN or is_cn_url:
        if list_only or not character_name:
            return {"realm": "cn", "instructions": CN_IMPORT_HELP}
        source = character_name.strip()
        if "://" in source or source.lower().startswith("wegame.com.cn"):
            if not (wegame_share_code(source) or cn_export_name(source)):
                raise ValueError(CN_IMPORT_HELP)
        else:
            from poe2brain.ninja.xml_inspector import decode_pob2_code_to_xml

            try:
                source = decode_pob2_code_to_xml(source)
            except ValueError:
                raise ValueError(CN_IMPORT_HELP) from None
        svc = common.get_build_service()
        stats = svc.load_build(source, slot=slot)
        common.save_pob_slot_snapshot(svc, slot, new_build=True)
        return {"realm": "cn", "slot": slot, "stats": stats.model_dump(mode="json")}

    oauth = GggOAuthClient()
    if list_only or not character_name:
        chars = oauth.list_characters(realm=realm)
        return {
            "realm": realm,
            "count": len(chars),
            "characters": [c.model_dump(mode="json") for c in chars],
        }

    raw_json = oauth.fetch_character_json(character_name, realm=realm)
    svc = common.get_build_service()
    stats = svc.import_ggg_character_json(raw_json, slot=slot, name=character_name)
    common.save_pob_slot_snapshot(svc, slot=slot, new_build=True)
    return {
        "slot": slot,
        "character_name": character_name,
        "realm": realm,
        "stats": stats.model_dump(mode="json"),
    }


def poe2_pob_import_local(
    name_or_path: str | None = None,
    builds_dir: str | None = None,
    slot: str = "main",
    list_only: bool = False,
    lang: BuildLanguage | None = None,
    reload: Literal["source", "keep"] | None = None,
    sync_from: str | None = None,
) -> dict[str, Any]:
    """Track XML changes or sync slots and guides."""
    if sync_from is not None:
        from poe2brain.pob.slot_sync import execute_slots_sync

        return common._safe_tool_call(lambda: execute_slots_sync(source=Path(sync_from)), lang=lang)

    return common._safe_tool_call(
        lambda: execute_pob_import_local(
            name_or_path=name_or_path,
            builds_dir=builds_dir,
            slot=slot,
            reload=reload,
            list_only=list_only,
        ),
        lang=lang,
    )


def poe2_pob_import_character(
    character_name: str | None = None,
    realm: str = "poe2",
    slot: str = "main",
    list_only: bool = False,
    lang: BuildLanguage | None = None,
    oauth_action: Literal["status", "start", "complete"] | None = None,
    oauth_callback: str | None = None,
    open_browser: bool = False,
) -> dict[str, Any]:
    """Import CN page, PoB code or GGG character."""
    return common._safe_tool_call(
        lambda: execute_pob_import_character(
            character_name=character_name,
            realm=realm,
            slot=slot,
            list_only=list_only,
            oauth_action=oauth_action,
            oauth_callback=oauth_callback,
            open_browser=open_browser,
        ),
        lang=lang,
        open_browser=open_browser or None,
    )


def poe2_pob_notes(url: str, variant: int | None = None, comments: bool = True) -> dict[str, Any]:
    """Read d2core guide notes and comments without PoB2."""
    from poe2brain.pob.d2core import read_d2core_notes

    return common._safe_tool_call(
        lambda: read_d2core_notes(url, variant=variant, include_comments=comments)
    )


def execute_guide(
    action: str,
    name: str | None = None,
    *,
    slot: str = "main",
    revision: int | None = None,
    diff: int | None = None,
    notes: str | None = None,
    craft: dict[str, Any] | None = None,
    out: Path | None = None,
) -> dict[str, Any]:
    from poe2brain.pob.guides import read_guide, save_guide

    if action == "save":
        if not name:
            raise ValueError("A guide name is required.")
        svc = common.get_build_service()
        common.ensure_pob_slot_loaded(svc, slot)
        return save_guide(svc, slot, name, notes, craft)
    return read_guide(action, name, revision=revision, diff=diff, out=out)


def poe2_pob_export(
    slot: str = "main",
    fmt: Literal[
        "code", "xml", "ggg_json", "ggg_build_pack", "leveling_order", "learning_html", "guide"
    ] = "code",
    drop_weapon_set: int | None = None,
    guide_name: str | None = None,
    guide_action: Literal["save", "list", "show", "diff", "html"] | None = None,
    revision: int | None = None,
    diff: int | None = None,
    notes: str | None = None,
    craft: dict[str, Any] | None = None,
    sync_to: str | None = None,
) -> dict[str, Any]:
    """Export, sync or diff guides."""

    def _run() -> dict[str, Any]:
        if sync_to is not None:
            from poe2brain.pob.slot_sync import execute_slots_sync

            return execute_slots_sync(to=Path(sync_to))
        if fmt == "guide":
            action = guide_action
            if action is None:
                action = "diff" if diff is not None else "show" if revision is not None else "save"
            return execute_guide(
                action,
                guide_name,
                slot=slot,
                revision=revision,
                diff=diff,
                notes=notes,
                craft=craft,
            )
        return execute_pob_export(
            common.get_build_service(), slot, fmt, drop_weapon_set=drop_weapon_set
        )

    return common._safe_tool_call(_run)


def execute_pob_fix_gaps(
    *,
    slot: str = "main",
    target_ele_resist: float = 75.0,
    target_chaos_resist: float = 60.0,
    attr_buffer: int = 0,
    max_passive_points: int = 3,
    verify_in_pob: bool = True,
    apply: bool = False,
) -> dict[str, Any]:
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    report = svc.fix_gaps(
        slot=slot,
        target_ele_resist=target_ele_resist,
        target_chaos_resist=target_chaos_resist,
        attr_buffer=attr_buffer,
        max_passive_points=max_passive_points,
        verify_in_pob=verify_in_pob,
        apply=apply,
    )
    if apply and report.applied:
        common.save_pob_slot_snapshot(svc, slot)
    return report.model_dump(mode="json")


def poe2_pob_fix_gaps(
    slot: str = "main",
    target_ele_resist: float = 75.0,
    target_chaos_resist: float = 60.0,
    attr_buffer: int = 0,
    max_passive_points: int = 3,
    verify_in_pob: bool = True,
    apply: bool = False,
    lang: BuildLanguage | None = None,
) -> dict[str, Any]:
    """Fix resistance and attribute deficits."""
    return common._safe_tool_call(
        lambda: execute_pob_fix_gaps(
            slot=slot,
            target_ele_resist=target_ele_resist,
            target_chaos_resist=target_chaos_resist,
            attr_buffer=attr_buffer,
            max_passive_points=max_passive_points,
            verify_in_pob=verify_in_pob,
            apply=apply,
        ),
        lang=lang,
    )


def execute_pob_spirit(
    *,
    slot: str = "main",
    weapon_set: int | None = None,
    extra_spirit: int = 0,
    include_skills: list[str] | str | None = None,
    exclude_skills: list[str] | str | None = None,
    candidate_skills: list[str] | str | None = None,
    objective: str = "balanced",
    apply: bool = False,
) -> dict[str, Any]:
    norm = common.normalize_pob_objective(objective)
    obj: Literal["balanced", "dps", "ehp"] = (
        "dps" if norm == "FullDPS" else ("ehp" if norm == "TotalEHP" else "balanced")
    )
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    report = svc.optimize_spirit(
        slot=slot,
        weapon_set=weapon_set,
        extra_spirit=extra_spirit,
        include_skills=common._coerce_csv_or_list(include_skills) or None,
        exclude_skills=common._coerce_csv_or_list(exclude_skills) or None,
        candidate_skills=common._coerce_csv_or_list(candidate_skills) or None,
        objective=obj,
        apply=apply,
    )
    if apply and report.applied:
        common.save_pob_slot_snapshot(svc, slot)
    return report.model_dump(mode="json")


def poe2_pob_spirit(
    slot: str = "main",
    weapon_set: int | None = None,
    extra_spirit: int = 0,
    include_skills: list[str] | str | None = None,
    exclude_skills: list[str] | str | None = None,
    candidate_skills: list[str] | str | None = None,
    objective: Literal["balanced", "dps", "ehp"] = "balanced",
    apply: bool = False,
    lang: BuildLanguage | None = None,
) -> dict[str, Any]:
    """Check all weapon sets and optimize reservations."""
    return common._safe_tool_call(
        lambda: execute_pob_spirit(
            slot=slot,
            weapon_set=weapon_set,
            extra_spirit=extra_spirit,
            include_skills=include_skills,
            exclude_skills=exclude_skills,
            candidate_skills=candidate_skills,
            objective=objective,
            apply=apply,
        ),
        lang=lang,
    )


TreeMode = Literal["rank-wheels", "prune", "weapon-set", "steiner", "search", "respec"]


def execute_pob_tree(
    *,
    mode: TreeMode = "rank-wheels",
    slot: str = "main",
    stat: str | None = None,
    max_path_dist: int = 10,
    top_n: int = 8,
    max_evals: int = 25,
    targets: list[str] | str | None = None,
    class_region: str | None = None,
    reachable_within: int | None = None,
    path_to: str | int | None = None,
    points: int = 4,
    min_life: int | None = None,
    cap_resists: bool = False,
) -> dict[str, Any]:
    from poe2brain.pob.tree_ops import run_tree_tool

    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    if mode == "respec":
        from poe2brain.pob.optimization import execute_optimization

        if stat not in (None, "CombinedDPS", "TotalEHP"):
            raise ValueError("Use CombinedDPS or TotalEHP for respec")
        return execute_optimization(
            svc,
            slot=slot,
            mode=mode,
            points=points,
            goal="ehp" if stat == "TotalEHP" else "dps",
            max_evals=max_evals,
            min_life=min_life,
            cap_resists=cap_resists,
        )
    if mode == "search" or any(x is not None for x in (class_region, reachable_within, path_to)):
        return svc._search_tree_nodes(
            slot=slot,
            class_region=class_region,
            reachable_within=reachable_within,
            path_to=path_to,
            top_n=top_n,
        )
    return run_tree_tool(
        svc,
        mode=mode,
        slot=slot,
        stat=stat or "FullDPS",
        max_path_dist=max_path_dist,
        top_n=top_n,
        max_evals=max_evals,
        targets=targets,
    ).model_dump(mode="json")


def poe2_pob_tree(
    mode: TreeMode = "rank-wheels",
    slot: str = "main",
    stat: str | None = None,
    max_path_dist: int = 10,
    top_n: int = 8,
    max_evals: int = 25,
    targets: list[str] | str | None = None,
    lang: BuildLanguage | None = None,
    class_region: str | None = None,
    reachable_within: int | None = None,
    path_to: str | int | None = None,
    points: int = 4,
    min_life: int | None = None,
    cap_resists: bool = False,
) -> dict[str, Any]:
    """Rank or route passives; respec by DPS/EHP."""
    return common._safe_tool_call(
        lambda: execute_pob_tree(
            mode=mode,
            points=points,
            min_life=min_life,
            cap_resists=cap_resists,
            slot=slot,
            stat=stat,
            max_path_dist=max_path_dist,
            top_n=top_n,
            max_evals=max_evals,
            targets=targets,
            class_region=class_region,
            reachable_within=reachable_within,
            path_to=path_to,
        ),
        lang=lang,
    )


def execute_pob_ablate(
    *,
    slot: str = "main",
    kind: Literal["all", "node", "gem", "item", "config", "affix"] = "all",
    top_k: int = 12,
    max_candidates_per_kind: int = 10,
    equip_slot: str | None = None,
    pairs: int = 0,
) -> dict[str, Any]:
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    return svc.ablate_build(
        slot=slot,
        kind=kind,
        top_k=top_k,
        max_candidates_per_kind=max_candidates_per_kind,
        equip_slot=equip_slot,
        pairs=pairs,
    ).model_dump(mode="json")


def poe2_pob_ablate(
    slot: str = "main",
    kind: Literal["all", "node", "gem", "item", "config", "affix"] = "all",
    top_k: int = 12,
    max_candidates_per_kind: int = 10,
    equip_slot: str | None = None,
    pairs: int = 0,
    lang: BuildLanguage | None = None,
) -> dict[str, Any]:
    """Measure losses and pair synergies."""
    return common._safe_tool_call(
        lambda: execute_pob_ablate(
            slot=slot,
            kind=kind,
            top_k=top_k,
            max_candidates_per_kind=max_candidates_per_kind,
            equip_slot=equip_slot,
            pairs=pairs,
        ),
        lang=lang,
    )


def execute_pob_undo(*, slot: str = "main") -> dict[str, Any]:
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    res = svc._undo_with_history(slot=slot)
    common.save_pob_slot_snapshot(svc, slot)
    stats_obj = res.pop("stats")
    res["stats"] = stats_obj.model_dump(mode="json")
    return res


def execute_pob_redo(*, slot: str = "main") -> dict[str, Any]:
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    res = svc._redo_with_history(slot=slot)
    common.save_pob_slot_snapshot(svc, slot)
    stats_obj = res.pop("stats")
    res["stats"] = stats_obj.model_dump(mode="json")
    return res


def poe2_pob_undo(
    slot: str = "main",
    lang: BuildLanguage | None = None,
    checkpoint: Literal["save", "list", "diff", "restore"] | None = None,
    name: str | None = None,
    other: str | None = None,
) -> dict[str, Any]:
    """Undo edits or manage named checkpoints."""
    if checkpoint is not None:
        return common._safe_tool_call(
            lambda: execute_pob_checkpoint(
                common.get_build_service(), slot, checkpoint, name, other
            ),
            lang=lang,
        )
    return common._safe_tool_call(lambda: execute_pob_undo(slot=slot), lang=lang)


def poe2_pob_redo(
    slot: str = "main",
    lang: BuildLanguage | None = None,
) -> dict[str, Any]:
    """Redo a slot edit."""
    return common._safe_tool_call(lambda: execute_pob_redo(slot=slot), lang=lang)


def execute_pob_verify(
    *,
    expect: str,
    metric: str = "dps",
    slot: str = "main",
    tolerance_pct: float = 0.05,
    equip_items: Mapping[str, str] | Sequence[str] | None = None,
    equip_slot: str | None = None,
    item_text: str | None = None,
    item_file: str | Path | None = None,
    edit_slot: str | None = None,
    add_mod_lines: Sequence[str] | str | None = None,
    remove_mod_substrings: Sequence[str] | str | None = None,
    set_quality: int | None = None,
    alloc_node_ids: Sequence[int] | None = None,
    dealloc_node_ids: Sequence[int] | None = None,
    set_config: Mapping[str, Any] | Sequence[str] | str | None = None,
    level: int | None = None,
) -> dict[str, Any]:
    svc = common.get_build_service()
    common.ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)

    resolved_equips: dict[str, str] = {}
    if isinstance(equip_items, Mapping):
        for eq_s, raw_txt in equip_items.items():
            resolved_equips[str(eq_s)] = _normalize_pob2_item_text(str(raw_txt))
    elif equip_items:
        for entry in equip_items:
            if "=" not in entry:
                raise ValueError(f"Expected 'Slot=ItemTextOrPath' for equip_items, got {entry!r}")
            eq_s, rhs = entry.split("=", 1)
            rhs_str = rhs.strip()
            cand_p = Path(rhs_str).expanduser()
            if "\n" not in rhs_str and cand_p.is_file():
                rhs_str = cand_p.read_text(encoding="utf-8")
            resolved_equips[eq_s.strip()] = _normalize_pob2_item_text(rhs_str.replace("\\n", "\n"))

    if equip_slot:
        raw_single: str | None = None
        if item_file is not None:
            p = Path(item_file).expanduser()
            if not p.is_file():
                raise FileNotFoundError(f"Item file not found: {p}")
            raw_single = p.read_text(encoding="utf-8")
        elif item_text is not None and item_text.strip():
            raw_single = item_text
        if not raw_single:
            raise ValueError(
                "Pass --item-file <path> or --item-text <text> when --equip-slot is provided."
            )
        resolved_equips[equip_slot.strip()] = _normalize_pob2_item_text(raw_single)
    elif item_file is not None or (item_text is not None and item_text.strip()):
        raise ValueError("Pass --equip-slot <Slot> alongside --item-file / --item-text.")

    report = svc._verify_expectation(
        expect=expect,
        metric=metric,
        slot=slot,
        tolerance_pct=tolerance_pct,
        equip_items=resolved_equips or None,
        edit_slot=edit_slot,
        add_mod_lines=common._coerce_str_list(add_mod_lines) or None,
        remove_mod_substrings=common._coerce_str_list(remove_mod_substrings) or None,
        set_quality=set_quality,
        alloc_node_ids=list(alloc_node_ids) if alloc_node_ids else None,
        dealloc_node_ids=list(dealloc_node_ids) if dealloc_node_ids else None,
        set_config=common.parse_config_kv_pairs(set_config) or None,
        level=level,
    )
    return report.model_dump(mode="json")


def poe2_pob_verify(
    expect: Literal["up", "down", "flat"],
    metric: Literal["dps", "ehp"] = "dps",
    slot: str = "main",
    tolerance_pct: float = 0.05,
    equip_items: dict[str, str] | list[str] | None = None,
    equip_slot: str | None = None,
    item_text: str | None = None,
    item_file: str | None = None,
    edit_slot: str | None = None,
    add_mod_lines: list[str] | str | None = None,
    remove_mod_substrings: list[str] | str | None = None,
    set_quality: int | None = None,
    alloc_node_ids: list[int] | None = None,
    dealloc_node_ids: list[int] | None = None,
    set_config: dict[str, Any] | list[str] | str | None = None,
    level: int | None = None,
    lang: BuildLanguage | None = None,
) -> dict[str, Any]:
    """Test DPS/EHP direction without saving."""
    return common._safe_tool_call(
        lambda: execute_pob_verify(
            expect=expect,
            metric=metric,
            slot=slot,
            tolerance_pct=tolerance_pct,
            equip_items=equip_items,
            equip_slot=equip_slot,
            item_text=item_text,
            item_file=item_file,
            edit_slot=edit_slot,
            add_mod_lines=add_mod_lines,
            remove_mod_substrings=remove_mod_substrings,
            set_quality=set_quality,
            alloc_node_ids=alloc_node_ids,
            dealloc_node_ids=dealloc_node_ids,
            set_config=set_config,
            level=level,
        ),
        lang=lang,
    )
