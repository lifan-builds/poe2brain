# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from poe2brain.pob.arguments import coerce_str_list, normalize_pob_objective, parse_config_kv_pairs
from poe2brain.pob.operations import PobOperations
from poe2brain.pob.slot_state import _HYDRATED_SLOTS, ensure_pob_slot_loaded, save_pob_slot_snapshot

_CLI_LIGHT_SVC: Any = None


def _close_cli_pob_service() -> None:
    global _CLI_LIGHT_SVC
    if _CLI_LIGHT_SVC is not None:
        full_svc = getattr(_CLI_LIGHT_SVC, "_full_svc", None)
        if full_svc is not None:
            try:
                full_svc.close()
            except (OSError, RuntimeError, ValueError):
                pass
        _CLI_LIGHT_SVC = None
    _HYDRATED_SLOTS.clear()


class _LightPobService(PobOperations):
    """Lightweight CLI BuildService facade avoiding eager `MCP`/`BuildService` imports."""

    def load_build(
        self,
        source: str | Path,
        *,
        slot: str = "main",
        name: str | None = None,
        level: int | None = None,
        skill_group: int | None = None,
    ) -> Any:
        raw_str = str(source).strip() if not isinstance(source, Path) else ""
        if not isinstance(source, Path) and raw_str.lower().startswith(("http://", "https://")):
            return self._full().load_build(
                source, slot=slot, name=name, level=level, skill_group=skill_group
            )
        inferred_name = name
        if isinstance(source, Path):
            if not source.is_file():
                raise FileNotFoundError(f"Build file does not exist: {source}")
            text = source.read_text(encoding="utf-8")
            inferred_name = inferred_name or source.stem
        else:
            if not raw_str:
                raise ValueError("Build source cannot be empty")
            from poe2brain.pob.local_sync import build_input_file, looks_like_build_file_path

            if (cand := build_input_file(raw_str)) is not None:
                text = cand.read_text(encoding="utf-8")
                inferred_name = inferred_name or cand.stem
            elif looks_like_build_file_path(raw_str):
                raise FileNotFoundError(f"Build file not found: {raw_str}")
            else:
                text = raw_str
        stripped = text.strip()
        if stripped.startswith("{"):
            return self._full().load_build(
                source, slot=slot, name=name, level=level, skill_group=skill_group
            )
        from poe2brain.pob.arguments import decode_pob2_code_to_xml
        from poe2brain.pob.poe2db_export import normalize_export_item_modifiers

        xml = normalize_export_item_modifiers(decode_pob2_code_to_xml(stripped))
        params: dict[str, Any] = {"slot": slot, "xml": xml, "name": inferred_name}
        if skill_group is not None:
            params["skillGroup"] = skill_group
        self.bridge.call("load_build_xml", params)
        return self.get_stats(slot=slot)

    def rank_support_gems(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import rank_support_gems as _rank_supports

        return _rank_supports(self, *args, **kwargs)

    def _undo_with_history(self, slot: str = "main") -> dict[str, Any]:
        raw = (
            self.bridge.undo_slot(slot)
            if hasattr(self.bridge, "undo_slot")
            else dict(self.bridge.call("undo", {"slot": slot}))
        )
        return {
            "slot": slot,
            "action": "undo",
            "rev": raw.get("rev"),
            "undo_depth": int(raw.get("undoDepth", 0)),
            "redo_depth": int(raw.get("redoDepth", 0)),
            "max_depth": int(raw.get("maxDepth", 30)),
            "stats": self.get_stats(slot=slot),
        }

    def _redo_with_history(self, slot: str = "main") -> dict[str, Any]:
        raw = (
            self.bridge.redo_slot(slot)
            if hasattr(self.bridge, "redo_slot")
            else dict(self.bridge.call("redo", {"slot": slot}))
        )
        return {
            "slot": slot,
            "action": "redo",
            "rev": raw.get("rev"),
            "undo_depth": int(raw.get("undoDepth", 0)),
            "redo_depth": int(raw.get("redoDepth", 0)),
            "max_depth": int(raw.get("maxDepth", 30)),
            "stats": self.get_stats(slot=slot),
        }


def _use_direct_cli_pob() -> bool:
    return "poe2brain.mcp" not in sys.modules


def get_build_service() -> Any:
    if not _use_direct_cli_pob():
        from poe2brain.mcp import common

        return common.get_build_service()
    global _CLI_LIGHT_SVC
    from poe2brain.pob.bridge import get_default_pob2_bridge

    bridge = get_default_pob2_bridge()
    if _CLI_LIGHT_SVC is None or _CLI_LIGHT_SVC.bridge is not bridge:
        _CLI_LIGHT_SVC = _LightPobService(bridge)
    return _CLI_LIGHT_SVC


def normalize_item_text_for_pob2(raw_text: str) -> str:
    if not _use_direct_cli_pob():
        from poe2brain.mcp import common

        return str(common.normalize_item_text_for_pob2(raw_text))
    stripped = raw_text.strip().replace("\r\n", "\n")
    if not stripped:
        raise ValueError("Item text cannot be empty.")
    if "\n--------\n" in stripped or stripped.startswith("Item Class:"):
        from poe2brain.trade.item_parser import parse_clipboard_item, parsed_item_to_pob2_text

        return parsed_item_to_pob2_text(parse_clipboard_item(stripped))
    return stripped


def _normalize_pob2_item_text_full(raw_text: str) -> str:
    from poe2brain.pob.cn import normalize_item_text_for_pob2 as normalize_cn_item_text

    return normalize_item_text_for_pob2(normalize_cn_item_text(raw_text))


def _resolve_equip_items_arg(equip_items: Any) -> dict[str, str]:
    from collections.abc import Mapping

    resolved: dict[str, str] = {}
    if isinstance(equip_items, Mapping):
        for eq_s, raw_txt in equip_items.items():
            resolved[str(eq_s)] = _normalize_pob2_item_text_full(str(raw_txt))
    elif equip_items:
        for entry in equip_items:
            if "=" not in entry:
                raise ValueError(f"Expected 'Slot=ItemTextOrPath' for equip_items, got {entry!r}")
            eq_s, rhs = entry.split("=", 1)
            rhs_str = rhs.strip()
            cand_p = Path(rhs_str).expanduser()
            if "\n" not in rhs_str and cand_p.is_file():
                rhs_str = cand_p.read_text(encoding="utf-8")
            resolved[eq_s.strip()] = _normalize_pob2_item_text_full(
                rhs_str.replace("\\n", "\n")
            )
    return resolved


def execute_pob_ablate(
    *,
    slot: str = "main",
    kind: Any = "all",
    top_k: int = 12,
    max_candidates_per_kind: int = 10,
    equip_slot: str | None = None,
    pairs: int = 0,
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        from poe2brain.mcp import pob_tools

        return dict(
            pob_tools.execute_pob_ablate(
                slot=slot,
                kind=kind,
                top_k=top_k,
                max_candidates_per_kind=max_candidates_per_kind,
                equip_slot=equip_slot,
                pairs=pairs,
            )
        )
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    return dict(
        svc.ablate_build(
            slot=slot,
            kind=kind,
            top_k=top_k,
            max_candidates_per_kind=max_candidates_per_kind,
            equip_slot=equip_slot,
            pairs=pairs,
        ).model_dump(mode="json")
    )


def execute_pob_calc_breakdown(
    *,
    query: str,
    slot: str = "main",
    skill_group: int | None = None,
    max_mods: int = 40,
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        from poe2brain.mcp import pob_tools

        return dict(
            pob_tools.execute_pob_calc_breakdown(
                query=query, slot=slot, skill_group=skill_group, max_mods=max_mods
            )
        )
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    return dict(
        svc.explain_calc(
            query, slot=slot, skill_group=skill_group, max_mods=max_mods
        ).model_dump(mode="json")
    )


def execute_pob_compare(
    *,
    slot_a: str | None = None,
    slot_b: str = "main",
    dewater: bool = False,
    attribute: bool = False,
    target_checklist: bool = False,
    guide_text: str | None = None,
) -> dict[str, Any]:
    if guide_text is not None or not _use_direct_cli_pob():
        from poe2brain.mcp import pob_tools

        return dict(
            pob_tools.execute_pob_compare(
                slot_a=slot_a,
                slot_b=slot_b,
                dewater=dewater,
                attribute=attribute,
                target_checklist=target_checklist,
                guide_text=guide_text,
            )
        )
    slot_a = slot_a or "early"
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot_a, require_existing=True)
    ensure_pob_slot_loaded(svc, slot=slot_b, require_existing=True)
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
        return dict(out)
    comp = svc.compare_slots(slot_a=slot_a, slot_b=slot_b, dewater=dewater)
    out = comp.model_dump(mode="json")
    if attribute:
        attr = svc._attribute_compare_slots(slot_a=slot_a, slot_b=slot_b, dewater=dewater)
        out["attribution"] = attr.model_dump(mode="json")
    if target_checklist:
        out["target_checklist"] = svc.compare_target_checklist(
            slot_a=slot_a, slot_b=slot_b, dewater=dewater
        )
    return dict(out)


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
    if not _use_direct_cli_pob():
        from poe2brain.mcp import pob_tools

        return dict(
            pob_tools.execute_pob_fix_gaps(
                slot=slot,
                target_ele_resist=target_ele_resist,
                target_chaos_resist=target_chaos_resist,
                attr_buffer=attr_buffer,
                max_passive_points=max_passive_points,
                verify_in_pob=verify_in_pob,
                apply=apply,
            )
        )
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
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
        save_pob_slot_snapshot(svc, slot)
    return dict(report.model_dump(mode="json"))


def execute_pob_hc_audit(
    *,
    source: str | None = None,
    slot: str = "main",
    top_nodes: int = 5,
    apply_dewater: bool = False,
    overcap_target: int = 30,
    lang: Any = None,
    client_log: str | None = None,
    death_recap: str | None = None,
    character_name: str | None = None,
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        from poe2brain.mcp import pob_tools

        return dict(
            pob_tools.execute_pob_hc_audit(
                source=source,
                client_log=client_log,
                death_recap=death_recap,
                character_name=character_name,
                slot=slot,
                top_nodes=top_nodes,
                apply_dewater=apply_dewater,
                overcap_target=overcap_target,
                lang=lang,
            )
        )
    svc = get_build_service()
    if source and source.strip():
        svc.load_build(source.strip(), slot=slot)
        save_pob_slot_snapshot(svc, slot, new_build=True)
    else:
        ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    from poe2brain.pob.hc_audit import audit_hc_readiness

    report = audit_hc_readiness(
        svc,
        client_log=client_log,
        death_recap=death_recap,
        character_name=character_name,
        slot=slot,
        apply_dewater=apply_dewater,
        top_defensive_nodes=top_nodes,
        overcap_target=overcap_target,
        lang=lang,
    )
    if apply_dewater:
        save_pob_slot_snapshot(svc, slot)
    return dict(report.model_dump(mode="json"))


def execute_pob_import_character(*args: Any, **kwargs: Any) -> dict[str, Any]:
    from poe2brain.mcp import pob_tools

    return dict(pob_tools.execute_pob_import_character(*args, **kwargs))


def execute_pob_radius_jewels(
    *,
    jewel_name: str = "Controlled Metamorphosis",
    slot: str = "main",
    stat: str = "FullDPS",
    max_path_dist: int = 10,
    top_n: int = 10,
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        from poe2brain.mcp import pob_tools

        return dict(
            pob_tools.execute_pob_radius_jewels(
                jewel_name=jewel_name,
                slot=slot,
                stat=stat,
                max_path_dist=max_path_dist,
                top_n=top_n,
            )
        )
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    return dict(
        svc.rank_radius_jewels(
            jewel_name=jewel_name,
            slot=slot,
            stat=stat,
            max_path_dist=max_path_dist,
            top_n=top_n,
        ).model_dump(mode="json")
    )


def execute_pob_redo(*, slot: str = "main") -> dict[str, Any]:
    if not _use_direct_cli_pob():
        from poe2brain.mcp import pob_tools

        return dict(pob_tools.execute_pob_redo(slot=slot))
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    res = svc._redo_with_history(slot=slot)
    save_pob_slot_snapshot(svc, slot)
    stats_obj = res.pop("stats")
    res["stats"] = stats_obj.model_dump(mode="json")
    return res


def execute_pob_spirit(
    *,
    slot: str = "main",
    weapon_set: int | None = None,
    extra_spirit: int = 0,
    include_skills: Any = None,
    exclude_skills: Any = None,
    candidate_skills: Any = None,
    objective: str = "balanced",
    apply: bool = False,
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        from poe2brain.mcp import pob_tools

        return dict(
            pob_tools.execute_pob_spirit(
                slot=slot,
                weapon_set=weapon_set,
                extra_spirit=extra_spirit,
                include_skills=include_skills,
                exclude_skills=exclude_skills,
                candidate_skills=candidate_skills,
                objective=objective,
                apply=apply,
            )
        )
    norm = normalize_pob_objective(objective)
    obj = "dps" if norm == "FullDPS" else ("ehp" if norm == "TotalEHP" else "balanced")
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    report = svc.optimize_spirit(
        slot=slot,
        weapon_set=weapon_set,
        extra_spirit=extra_spirit,
        include_skills=coerce_str_list(include_skills, split_delimiters=True) or None,
        exclude_skills=coerce_str_list(exclude_skills, split_delimiters=True) or None,
        candidate_skills=coerce_str_list(candidate_skills, split_delimiters=True) or None,
        objective=obj,
        apply=apply,
    )
    if apply and report.applied:
        save_pob_slot_snapshot(svc, slot)
    return dict(report.model_dump(mode="json"))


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
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        from poe2brain.mcp import pob_tools

        return dict(
            pob_tools.execute_pob_supports(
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
        )
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    return dict(
        svc.rank_support_gems(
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
        ).model_dump(mode="json")
    )


def execute_pob_tree(
    *,
    mode: Any = "rank-wheels",
    slot: str = "main",
    stat: str = "FullDPS",
    max_path_dist: int = 10,
    top_n: int = 8,
    max_evals: int = 25,
    targets: Any = None,
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        from poe2brain.mcp import pob_tools

        return dict(
            pob_tools.execute_pob_tree(
                mode=mode,
                slot=slot,
                stat=stat,
                max_path_dist=max_path_dist,
                top_n=top_n,
                max_evals=max_evals,
                targets=targets,
            )
        )
    from poe2brain.pob.tree_ops import run_tree_tool

    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    return dict(
        run_tree_tool(
            svc,
            mode=mode,
            slot=slot,
            stat=stat,
            max_path_dist=max_path_dist,
            top_n=top_n,
            max_evals=max_evals,
            targets=targets,
        ).model_dump(mode="json")
    )


def execute_pob_undo(*, slot: str = "main") -> dict[str, Any]:
    if not _use_direct_cli_pob():
        from poe2brain.mcp import pob_tools

        return dict(pob_tools.execute_pob_undo(slot=slot))
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    res = svc._undo_with_history(slot=slot)
    save_pob_slot_snapshot(svc, slot)
    stats_obj = res.pop("stats")
    res["stats"] = stats_obj.model_dump(mode="json")
    return res


def execute_pob_what_if(
    *,
    slot: str = "main",
    equip_items: Any = None,
    equip_slot: str | None = None,
    item_text: str | None = None,
    item_file: str | Path | None = None,
    edit_slot: str | None = None,
    add_mod_lines: Any = None,
    remove_mod_substrings: Any = None,
    set_quality: int | None = None,
    main_skill_group: int | None = None,
    main_active_skill: int | None = None,
    gem_edits: list[dict[str, Any]] | None = None,
    alloc_node_ids: Any = None,
    dealloc_node_ids: Any = None,
    set_config: Any = None,
    level: int | None = None,
    borrow_from_slot: str | None = None,
    borrow_slots: Any = None,
    borrow_main_skill: bool = False,
    include_scenario_matrix: bool = False,
    apply: bool = False,
) -> dict[str, Any]:
    merged_equips = equip_items
    if equip_slot or item_file is not None or (item_text is not None and item_text.strip()):
        resolved_single = _resolve_equip_items_arg(equip_items)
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
            resolved_single[equip_slot.strip()] = _normalize_pob2_item_text_full(raw_single)
        else:
            raise ValueError("Pass --equip-slot <Slot> alongside --item-file / --item-text.")
        merged_equips = resolved_single

    if not _use_direct_cli_pob():
        from poe2brain.mcp import pob_tools

        return dict(
            pob_tools.execute_pob_what_if(
                slot=slot,
                equip_items=merged_equips,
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
            )
        )
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    if borrow_from_slot:
        ensure_pob_slot_loaded(svc, slot=borrow_from_slot, require_existing=True)
    resolved_equips = _resolve_equip_items_arg(merged_equips)
    report = svc.what_if(
        slot=slot,
        equip_items=resolved_equips or None,
        edit_slot=edit_slot,
        add_mod_lines=coerce_str_list(add_mod_lines) or None,
        remove_mod_substrings=coerce_str_list(remove_mod_substrings) or None,
        set_quality=set_quality,
        main_skill_group=main_skill_group,
        main_active_skill=main_active_skill,
        gem_edits=gem_edits,
        alloc_node_ids=list(alloc_node_ids) if alloc_node_ids else None,
        dealloc_node_ids=list(dealloc_node_ids) if dealloc_node_ids else None,
        set_config=parse_config_kv_pairs(set_config) or None,
        level=level,
        borrow_from_slot=borrow_from_slot,
        borrow_slots=coerce_str_list(borrow_slots, split_delimiters=True) or None,
        borrow_main_skill=borrow_main_skill,
        include_scenario_matrix=include_scenario_matrix,
        apply=apply,
    )
    if apply and report.applied:
        save_pob_slot_snapshot(svc, slot)
    return dict(report.model_dump(mode="json"))


def execute_pob_verify(
    *,
    expect: str,
    metric: str = "dps",
    slot: str = "main",
    tolerance_pct: float = 0.05,
    equip_items: Any = None,
    equip_slot: str | None = None,
    item_text: str | None = None,
    item_file: str | Path | None = None,
    edit_slot: str | None = None,
    add_mod_lines: Any = None,
    remove_mod_substrings: Any = None,
    set_quality: int | None = None,
    alloc_node_ids: Any = None,
    dealloc_node_ids: Any = None,
    set_config: Any = None,
    level: int | None = None,
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        from poe2brain.mcp import pob_tools

        return dict(
            pob_tools.execute_pob_verify(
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
            )
        )
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    resolved_equips = _resolve_equip_items_arg(equip_items)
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
        resolved_equips[equip_slot.strip()] = _normalize_pob2_item_text_full(raw_single)
    elif item_file is not None or (item_text is not None and item_text.strip()):
        raise ValueError("Pass --equip-slot <Slot> alongside --item-file / --item-text.")
    report = svc._verify_expectation(
        expect=expect,
        metric=metric,
        slot=slot,
        tolerance_pct=tolerance_pct,
        equip_items=resolved_equips or None,
        edit_slot=edit_slot,
        add_mod_lines=coerce_str_list(add_mod_lines) or None,
        remove_mod_substrings=coerce_str_list(remove_mod_substrings) or None,
        set_quality=set_quality,
        alloc_node_ids=list(alloc_node_ids) if alloc_node_ids else None,
        dealloc_node_ids=list(dealloc_node_ids) if dealloc_node_ids else None,
        set_config=parse_config_kv_pairs(set_config) or None,
        level=level,
    )
    return dict(report.model_dump(mode="json"))
