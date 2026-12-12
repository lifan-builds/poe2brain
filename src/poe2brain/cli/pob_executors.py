# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from typing import Any

from poe2brain.config import get_pob_slot_snapshot_path


def _mcp() -> Any:
    from poe2brain import mcp_server

    return mcp_server


_CLI_LIGHT_SVC: Any = None
_CLI_HYDRATED_SLOTS: dict[tuple[int, int, str], dict[str, str]] = {}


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
    _CLI_HYDRATED_SLOTS.clear()


class _LightPobService:
    """Lightweight CLI BuildService facade avoiding eager `mcp_server`/`BuildService` imports."""

    def __init__(self, bridge: Any) -> None:
        self.bridge = bridge
        self._full_svc: Any = None
        self._scoped_dewatered_stats: dict[str, Any] | None = None

    def _full(self) -> Any:
        if self._full_svc is None:
            from poe2brain.pob.service import BuildService

            self._full_svc = BuildService(bridge=self.bridge, owns_bridge=False)
        return self._full_svc

    def get_stats(self, slot: str = "main") -> Any:
        from poe2brain.pob.stats import _to_build_stats

        summary = self.bridge.call("get_build_summary", {"slot": slot, "includeItemRaw": False})
        return _to_build_stats(
            summary.get("stats") or {},
            character=summary.get("character"),
            skills=summary.get("skills"),
            tree=summary.get("tree"),
            config=summary.get("config"),
            items=summary.get("items"),
        )

    def inspect_build(
        self, slot: str = "main", *, include_item_raw: bool = False
    ) -> dict[str, Any]:
        from poe2brain.pob.stats import _to_build_stats

        raw = self.bridge.call(
            "get_build_summary",
            {"slot": slot, "includeItemRaw": include_item_raw},
        )
        typed_stats = _to_build_stats(
            raw.get("stats") or {},
            character=raw.get("character"),
            skills=raw.get("skills"),
            tree=raw.get("tree"),
            config=raw.get("config"),
            items=raw.get("items"),
        )
        return {
            "slot": raw.get("slot", slot),
            "rev": raw.get("rev", 1),
            "character": raw.get("character") or {},
            "stats": typed_stats,
            "raw_pob_stats": raw.get("stats") or {},
            "skills": raw.get("skills") or {},
            "tree": raw.get("tree") or {},
            "items": raw.get("items") or [],
            "config": raw.get("config") or {},
        }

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
            cand = Path(raw_str).expanduser()
            if "\n" not in raw_str and len(raw_str) < 512 and cand.is_file():
                text = cand.read_text(encoding="utf-8")
                inferred_name = inferred_name or cand.stem
            else:
                text = raw_str
        stripped = text.strip()
        if stripped.startswith("{"):
            return self._full().load_build(
                source, slot=slot, name=name, level=level, skill_group=skill_group
            )
        from poe2brain.pob.daemon import _daemon_decode_pob2_xml
        from poe2brain.pob.poe2db_export import normalize_export_item_modifiers

        xml = normalize_export_item_modifiers(_daemon_decode_pob2_xml(stripped))
        params: dict[str, Any] = {"slot": slot, "xml": xml, "name": inferred_name}
        if skill_group is not None:
            params["skillGroup"] = skill_group
        self.bridge.call("load_build_xml", params)
        return self.get_stats(slot=slot)

    def export_build(
        self,
        slot: str = "main",
        *,
        fmt: str = "code",
        name: str | None = None,
        author: str | None = None,
    ) -> str:
        if fmt == "xml":
            return str(self.bridge.call("export_build_xml", {"slot": slot})["xml"])
        if fmt == "code":
            return str(self.bridge.call("export_build_code", {"slot": slot})["code"])
        return str(self._full().export_build(slot=slot, fmt=fmt, name=name, author=author))

    def diff_item(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.upgrades import diff_item as _diff_item

        return _diff_item(self, *args, **kwargs)

    def explain_calc(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import explain_calc as _explain_calc

        return _explain_calc(self, *args, **kwargs)

    def optimize_rune_sockets(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import optimize_rune_sockets as _opt_runes

        return _opt_runes(self, *args, **kwargs)

    def rank_support_gems(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import rank_support_gems as _rank_supports

        return _rank_supports(self, *args, **kwargs)

    def rank_radius_jewels(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import rank_radius_jewels as _rank_rj

        return _rank_rj(self, *args, **kwargs)

    def rank_passive_upgrades(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import rank_passive_upgrades as _rank_nodes

        return _rank_nodes(self, *args, **kwargs)

    def search_passive_tree(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import search_passive_tree as _search_tree

        return _search_tree(self, *args, **kwargs)

    def diff_passive_nodes(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.optimizer import diff_passive_nodes as _diff_nodes

        return _diff_nodes(self, *args, **kwargs)

    def optimize_spirit(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.spirit.optimizer import optimize_spirit_reservations as _opt_spirit

        return _opt_spirit(self, *args, **kwargs)

    def ablate_build(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.ablate import ablate_build as _ablate

        return _ablate(self, *args, **kwargs)

    def what_if(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.what_if import what_if as _what_if

        return _what_if(self, *args, **kwargs)

    def _verify_expectation(self, *args: Any, **kwargs: Any) -> Any:
        from poe2brain.pob.what_if import verify_expectation as _verify

        return _verify(self, *args, **kwargs)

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

    def __getattr__(self, name: str) -> Any:
        return getattr(self._full(), name)


def _use_direct_cli_pob() -> bool:
    return "poe2brain.mcp_server" not in sys.modules


def _default_get_build_service() -> Any:
    if not _use_direct_cli_pob():
        return _mcp().get_build_service()
    global _CLI_LIGHT_SVC
    from poe2brain.pob.bridge import get_default_pob2_bridge

    bridge = get_default_pob2_bridge()
    if _CLI_LIGHT_SVC is None or _CLI_LIGHT_SVC.bridge is not bridge:
        _CLI_LIGHT_SVC = _LightPobService(bridge)
    return _CLI_LIGHT_SVC


def _cli_slot_bucket(svc: Any) -> dict[str, str]:
    from poe2brain.config import get_pob_slots_dir

    key = (id(svc.bridge), getattr(svc.bridge, "state_epoch", 0), str(get_pob_slots_dir()))
    if key not in _CLI_HYDRATED_SLOTS:
        _CLI_HYDRATED_SLOTS.clear()
    return _CLI_HYDRATED_SLOTS.setdefault(key, {})


def _default_ensure_pob_slot_loaded(
    svc: Any,
    slot: str = "main",
    *,
    require_existing: bool = True,
) -> bool:
    if not _use_direct_cli_pob():
        return bool(
            _mcp().ensure_pob_slot_loaded(svc, slot=slot, require_existing=require_existing)
        )
    hydrated = _cli_slot_bucket(svc)
    snap_path = get_pob_slot_snapshot_path(slot)
    if snap_path.is_file():
        xml_text = snap_path.read_text(encoding="utf-8")
        tag = hashlib.sha256(xml_text.encode("utf-8")).hexdigest()
        if getattr(svc.bridge, "socket_path", None) is not None:
            state = svc.bridge.call("slot_sync_tag", {"slot": slot})
            if state.get("exists") and state.get("syncTag") == tag:
                hydrated[slot] = tag
                return True
        elif hydrated.get(slot) == tag:
            return True
        svc.bridge.call(
            "load_build_xml", {"slot": slot, "xml": xml_text, "name": slot, "syncTag": tag}
        )
        hydrated[slot] = tag
        return True
    if require_existing:
        raise ValueError(
            f"No PoB2 build loaded in slot {slot!r}. "
            f"Load one first via poe2_pob_load / 'poe2 pob load <code_url_or_file> --slot {slot}'."
        )
    return False


get_build_service = _default_get_build_service
ensure_pob_slot_loaded = _default_ensure_pob_slot_loaded


def save_pob_slot_snapshot(svc: Any, slot: str = "main") -> Path:
    if not _use_direct_cli_pob():
        return _mcp().save_pob_slot_snapshot(svc, slot)
    import os
    import tempfile

    xml_text = svc.export_build(slot=slot, fmt="xml")
    tag = hashlib.sha256(xml_text.encode("utf-8")).hexdigest()
    snap_path = get_pob_slot_snapshot_path(slot)
    snap_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=snap_path.parent, prefix=".tmp_slot_", suffix=".xml")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(xml_text)
        os.replace(tmp_name, snap_path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    _cli_slot_bucket(svc)[slot] = tag
    if getattr(svc.bridge, "socket_path", None) is not None:
        svc.bridge.call("slot_sync_tag", {"slot": slot, "setTag": tag})
    return snap_path


def delete_pob_slot_snapshot(svc: Any, slot: str) -> None:
    if not _use_direct_cli_pob():
        _mcp().delete_pob_slot_snapshot(svc, slot)
        return
    snap_path = get_pob_slot_snapshot_path(slot)
    if snap_path.is_file():
        snap_path.unlink()
    for bucket in _CLI_HYDRATED_SLOTS.values():
        bucket.pop(slot, None)


def normalize_item_text_for_pob2(raw_text: str) -> str:
    if not _use_direct_cli_pob():
        return str(_mcp().normalize_item_text_for_pob2(raw_text))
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


def normalize_pob_objective(objective: str) -> Any:
    if not _use_direct_cli_pob():
        return _mcp().normalize_pob_objective(objective)
    norm = objective.strip().lower()
    if norm in ("dps", "fulldps", "full_dps", "totaldps", "offence", "offense"):
        return "FullDPS"
    if norm in ("ehp", "totalehp", "total_ehp", "defence", "defense", "tank"):
        return "TotalEHP"
    if norm in ("balanced", "both", "hybrid"):
        return "balanced"
    raise ValueError(
        f"Unsupported objective {objective!r} "
        "(expected 'balanced', 'dps'/'FullDPS', or 'ehp'/'TotalEHP')."
    )


def parse_config_kv_pairs(pairs: Any) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(_mcp().parse_config_kv_pairs(pairs))
    from collections.abc import Mapping

    if pairs is None:
        return {}
    if isinstance(pairs, Mapping):
        return {str(k): v for k, v in pairs.items()}
    items = [pairs] if isinstance(pairs, str) else list(pairs)
    out: dict[str, Any] = {}
    for pair in items:
        if "=" not in pair:
            raise ValueError(f"Expected key=value config override, got {pair!r}")
        k, raw_v = pair.split("=", 1)
        low_v = raw_v.strip().lower()
        if low_v == "true":
            out[k.strip()] = True
        elif low_v == "false":
            out[k.strip()] = False
        else:
            try:
                out[k.strip()] = int(raw_v.strip()) if "." not in raw_v else float(raw_v.strip())
            except ValueError:
                out[k.strip()] = raw_v.strip()
    return out


def _coerce_str_list_cli(val: Any, *, split_delimiters: bool = False) -> list[str]:
    if val is None:
        return []
    if isinstance(val, str):
        parts = [p.strip() for p in val.split(",")] if split_delimiters else [val.strip()]
    else:
        parts = []
        for item in val:
            s = str(item).strip()
            if split_delimiters:
                parts.extend(p.strip() for p in s.split(","))
            else:
                parts.append(s)
    cleaned = [p for p in parts if p]
    return list(dict.fromkeys(cleaned)) if split_delimiters else cleaned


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


def poe2_pob_export(slot: str = "main", fmt: str = "code") -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(_mcp().poe2_pob_export(slot=slot, fmt=fmt))
    if fmt in ("xml", "code"):
        snap_path = get_pob_slot_snapshot_path(slot)
        if snap_path.is_file():
            xml_text = snap_path.read_text(encoding="utf-8")
            if fmt == "xml":
                return {"slot": slot, "format": fmt, "exported": xml_text}
            import base64
            import zlib

            compressed = zlib.compress(xml_text.encode("utf-8"), 9)
            code = base64.urlsafe_b64encode(compressed).decode("ascii")
            return {"slot": slot, "format": fmt, "exported": code}
    svc = get_build_service()
    ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    return {"slot": slot, "format": fmt, "exported": svc.export_build(slot=slot, fmt=fmt)}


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
        return dict(
            _mcp().execute_pob_ablate(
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
        return dict(
            _mcp().execute_pob_calc_breakdown(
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
    slot_a: str = "early",
    slot_b: str = "main",
    dewater: bool = False,
    attribute: bool = False,
    target_checklist: bool = False,
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(
            _mcp().execute_pob_compare(
                slot_a=slot_a,
                slot_b=slot_b,
                dewater=dewater,
                attribute=attribute,
                target_checklist=target_checklist,
            )
        )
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
        return dict(
            _mcp().execute_pob_fix_gaps(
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
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(
            _mcp().execute_pob_hc_audit(
                source=source,
                client_log=client_log,
                death_recap=death_recap,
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
        save_pob_slot_snapshot(svc, slot)
    else:
        ensure_pob_slot_loaded(svc, slot=slot, require_existing=True)
    from poe2brain.pob.hc_audit import audit_hc_readiness

    report = audit_hc_readiness(
        svc,
        client_log=client_log,
        death_recap=death_recap,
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
    return dict(_mcp().execute_pob_import_character(*args, **kwargs))


def execute_pob_import_local(
    *,
    name_or_path: str | None = None,
    builds_dir: str | None = None,
    slot: str = "main",
    list_only: bool = False,
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(
            _mcp().execute_pob_import_local(
                name_or_path=name_or_path,
                builds_dir=builds_dir,
                slot=slot,
                list_only=list_only,
            )
        )
    from poe2brain.pob.local_sync import discover_local_pob2_builds, resolve_local_pob2_build

    dir_path = Path(builds_dir).expanduser() if builds_dir else None
    if list_only:
        return dict(discover_local_pob2_builds(builds_dir=dir_path).model_dump(mode="json"))
    target_xml = resolve_local_pob2_build(name_or_path, builds_dir=dir_path)
    svc = get_build_service()
    stats = svc.load_build(target_xml, slot=slot, name=target_xml.stem)
    save_pob_slot_snapshot(svc, slot=slot)
    return {
        "slot": slot,
        "source_path": str(target_xml),
        "build_name": target_xml.stem,
        "stats": stats.model_dump(mode="json"),
    }


def execute_pob_radius_jewels(
    *,
    jewel_name: str = "Controlled Metamorphosis",
    slot: str = "main",
    stat: str = "FullDPS",
    max_path_dist: int = 10,
    top_n: int = 10,
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(
            _mcp().execute_pob_radius_jewels(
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
        return dict(_mcp().execute_pob_redo(slot=slot))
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
        return dict(
            _mcp().execute_pob_spirit(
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
        include_skills=_coerce_str_list_cli(include_skills, split_delimiters=True) or None,
        exclude_skills=_coerce_str_list_cli(exclude_skills, split_delimiters=True) or None,
        candidate_skills=_coerce_str_list_cli(candidate_skills, split_delimiters=True) or None,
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
) -> dict[str, Any]:
    if not _use_direct_cli_pob():
        return dict(
            _mcp().execute_pob_supports(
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
        return dict(
            _mcp().execute_pob_tree(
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
        return dict(_mcp().execute_pob_undo(slot=slot))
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
        return dict(
            _mcp().execute_pob_what_if(
                slot=slot,
                equip_items=merged_equips,
                edit_slot=edit_slot,
                add_mod_lines=add_mod_lines,
                remove_mod_substrings=remove_mod_substrings,
                set_quality=set_quality,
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
        add_mod_lines=_coerce_str_list_cli(add_mod_lines) or None,
        remove_mod_substrings=_coerce_str_list_cli(remove_mod_substrings) or None,
        set_quality=set_quality,
        alloc_node_ids=list(alloc_node_ids) if alloc_node_ids else None,
        dealloc_node_ids=list(dealloc_node_ids) if dealloc_node_ids else None,
        set_config=parse_config_kv_pairs(set_config) or None,
        level=level,
        borrow_from_slot=borrow_from_slot,
        borrow_slots=_coerce_str_list_cli(borrow_slots, split_delimiters=True) or None,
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
        return dict(
            _mcp().execute_pob_verify(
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
        add_mod_lines=_coerce_str_list_cli(add_mod_lines) or None,
        remove_mod_substrings=_coerce_str_list_cli(remove_mod_substrings) or None,
        set_quality=set_quality,
        alloc_node_ids=list(alloc_node_ids) if alloc_node_ids else None,
        dealloc_node_ids=list(dealloc_node_ids) if dealloc_node_ids else None,
        set_config=parse_config_kv_pairs(set_config) or None,
        level=level,
    )
    return dict(report.model_dump(mode="json"))


def _fast_pob_stats(slot: str, *, full: bool, json_output: bool) -> dict[str, Any]:
    """Direct bridge fast-path for `poe2 pob stats` avoiding full `mcp_server` import cost."""
    from poe2brain.pob.bridge import get_default_pob2_bridge
    from poe2brain.pob.slim import project_pob_stats
    from poe2brain.pob.stats import _to_build_stats

    snap_path = get_pob_slot_snapshot_path(slot)
    if not snap_path.is_file():
        raise ValueError(
            f"No PoB2 build loaded in slot {slot!r}. "
            f"Load one first via poe2_pob_load / 'poe2 pob load <code_url_or_file> --slot {slot}'."
        )
    xml_text = snap_path.read_text(encoding="utf-8")
    tag = hashlib.sha256(xml_text.encode("utf-8")).hexdigest()
    bridge = get_default_pob2_bridge()
    need_load = True
    if bridge.socket_path is not None:
        state = bridge.call("slot_sync_tag", {"slot": slot})
        if state.get("exists") and state.get("syncTag") == tag:
            need_load = False
    if need_load:
        bridge.call(
            "load_build_xml",
            {"slot": slot, "xml": xml_text, "name": slot, "syncTag": tag},
        )
    summary = bridge.call("get_build_summary", {"slot": slot, "includeItemRaw": False})
    stats = _to_build_stats(
        summary.get("stats") or {},
        character=summary.get("character"),
        skills=summary.get("skills"),
        tree=summary.get("tree"),
        config=summary.get("config"),
        items=summary.get("items"),
    )
    out = stats.model_dump(mode="json")
    out["slot"] = slot
    return project_pob_stats(out, full=full) if json_output else out

