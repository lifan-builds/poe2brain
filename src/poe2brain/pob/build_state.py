# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Named PoB XML checkpoints and in-build tree and gear selections."""

from __future__ import annotations

import json
from copy import deepcopy
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from xml.etree import ElementTree as ET

from poe2brain.config import get_pob_slot_snapshot_path
from poe2brain.pob.slot_state import (
    build_diff,
    build_summary,
    ensure_pob_slot_loaded,
    save_pob_slot_snapshot,
    write_atomic,
)

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService


def _parse_csv_node_ids(raw: str | None) -> list[int]:
    if not raw:
        return []
    out: list[int] = []
    for tok in raw.split(","):
        tok = tok.strip()
        if tok.isdigit():
            out.append(int(tok))
    return out


def _filter_csv_node_ids(raw: str | None, excluded: set[int]) -> str:
    if not raw or not excluded:
        return raw or ""
    kept = [
        tok.strip()
        for tok in raw.split(",")
        if tok.strip() and (not tok.strip().isdigit() or int(tok.strip()) not in excluded)
    ]
    return ",".join(kept)


def inspect_xml_weapon_sets(xml_text: str) -> dict[str, Any]:
    """Inspect `<WeaponSet1..3>` passive allocations across all `<Tree><Spec>` blocks."""
    counts = {1: 0, 2: 0, 3: 0}
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return {
            "has_weapon_set3": False,
            "ws1_count": 0,
            "ws2_count": 0,
            "ws3_count": 0,
        }
    tree = root.find("Tree")
    if tree is not None:
        for spec in tree.findall("Spec"):
            for ws in (1, 2, 3):
                for el in spec.findall(f"WeaponSet{ws}"):
                    counts[ws] += len(_parse_csv_node_ids(el.get("nodes")))
    return {
        "has_weapon_set3": counts[3] > 0,
        "ws1_count": counts[1],
        "ws2_count": counts[2],
        "ws3_count": counts[3],
    }


def poe2db_weapon_set3_warning(ws3_node_count: int) -> str:
    """Compatibility warning for PoE2DB sharing when `<WeaponSet3>` is non-empty."""
    return (
        f"Build contains {ws3_node_count} Weapon Set 3 passive node(s) (<WeaponSet3>). "
        "poe2db.tw does not parse <WeaponSet3> and renders WS3 nodes as normal yellow passives; "
        "pass --drop-weapon-set 3 (MCP: drop_weapon_set=3) when exporting for PoE2DB sharing, "
        "or import into Path of Building 2 desktop for full 3-weapon-set support."
    )


def strip_weapon_set_from_xml(xml_text: str, weapon_set: int) -> tuple[str, dict[str, Any]]:
    """Strip a weapon set side-effect-free from PoB2 XML, preserving shared nodes & other specs."""
    if weapon_set not in (1, 2, 3):
        raise ValueError(f"weapon_set must be 1, 2, or 3; got {weapon_set!r}.")
    root = ET.fromstring(xml_text)
    target_tag = f"WeaponSet{weapon_set}"
    all_removed_nodes: set[int] = set()
    dropped_socket_ids: set[int] = set()
    remaining_spec_nodes: set[int] = set()

    tree = root.find("Tree")
    if tree is not None:
        for spec in tree.findall("Spec"):
            target_nodes: set[int] = set()
            other_ws_nodes: set[int] = set()
            for ws in (1, 2, 3):
                for el in spec.findall(f"WeaponSet{ws}"):
                    ids = _parse_csv_node_ids(el.get("nodes"))
                    if ws == weapon_set:
                        target_nodes.update(ids)
                    else:
                        other_ws_nodes.update(ids)
            exclusive = target_nodes - other_ws_nodes
            all_removed_nodes.update(exclusive)

            for el in list(spec.findall(target_tag)):
                spec.remove(el)

            if exclusive and spec.get("nodes"):
                spec.set("nodes", _filter_csv_node_ids(spec.get("nodes"), exclusive))

            overrides = spec.find("Overrides")
            if overrides is not None and exclusive:
                for child in list(overrides):
                    if child.tag == "AttributeOverride":
                        for attr_key in ("strNodes", "dexNodes", "intNodes"):
                            if child.get(attr_key):
                                child.set(
                                    attr_key,
                                    _filter_csv_node_ids(child.get(attr_key), exclusive),
                                )
                    elif child.tag == "Override":
                        nid = child.get("nodeId") or ""
                        if nid.isdigit() and int(nid) in exclusive:
                            overrides.remove(child)

            sockets = spec.find("Sockets")
            if sockets is not None and exclusive:
                for sock in list(sockets.findall("Socket")):
                    nid = sock.get("nodeId") or ""
                    if nid.isdigit() and int(nid) in exclusive:
                        dropped_socket_ids.add(int(nid))
                        sockets.remove(sock)

            remaining_spec_nodes.update(_parse_csv_node_ids(spec.get("nodes")))
            if sockets is not None:
                for sock in sockets.findall("Socket"):
                    nid = sock.get("nodeId") or ""
                    if nid.isdigit():
                        remaining_spec_nodes.add(int(nid))

        if dropped_socket_ids:
            for sock_url in list(tree.findall("SocketIdURL")):
                nid = sock_url.get("nodeId") or ""
                if nid.isdigit():
                    nid_int = int(nid)
                    if nid_int in dropped_socket_ids and nid_int not in remaining_spec_nodes:
                        tree.remove(sock_url)

    items = root.find("Items")
    if items is not None:
        ws_str = str(weapon_set)
        for item_set in [items, *items.findall("ItemSet")]:
            if item_set.get("weaponSet") == ws_str:
                item_set.set("weaponSet", "1")
            if weapon_set == 2 and item_set.get("useSecondWeaponSet") == "true":
                item_set.set("useSecondWeaponSet", "false")

    updated_xml = ET.tostring(root, encoding="unicode")
    return updated_xml, {
        "weapon_set": weapon_set,
        "removed_nodes": sorted(all_removed_nodes),
        "removed_count": len(all_removed_nodes),
    }


def execute_pob_export(
    svc: BuildService,
    slot: str,
    fmt: str,
    *,
    drop_weapon_set: int | None = None,
) -> dict[str, Any]:
    if drop_weapon_set is not None:
        if drop_weapon_set not in (1, 2, 3):
            raise ValueError(f"drop_weapon_set must be 1, 2, or 3; got {drop_weapon_set!r}.")
        if fmt not in ("code", "xml"):
            raise ValueError("drop_weapon_set is only supported for 'code' and 'xml' exports.")

    snapshot = get_pob_slot_snapshot_path(slot)
    dropped_info: dict[str, Any] | None = None
    warnings: list[str] = []

    diagnostics: dict[str, Any] | None = None
    if fmt in ("xml", "code"):
        if snapshot.is_file():
            if snapshot.with_suffix(".source.json").is_file():
                ensure_pob_slot_loaded(svc, slot)
            raw_xml = snapshot.read_text(encoding="utf-8")
        else:
            ensure_pob_slot_loaded(svc, slot)
            raw_xml = svc.export_build(slot=slot, fmt="xml")
        if drop_weapon_set is not None:
            raw_xml, dropped_info = strip_weapon_set_from_xml(raw_xml, drop_weapon_set)
        ws_info = inspect_xml_weapon_sets(raw_xml)
        if ws_info["has_weapon_set3"]:
            warnings.append(poe2db_weapon_set3_warning(ws_info["ws3_count"]))
        if fmt == "code":
            from poe2brain.pob.guide_xml import encode_pob2_xml_to_code

            exported = encode_pob2_xml_to_code(raw_xml)
        else:
            exported = raw_xml
    else:
        ensure_pob_slot_loaded(svc, slot)
        exported = svc.export_build(slot=slot, fmt=fmt)
        warnings.extend(getattr(svc, "last_export_warnings", None) or ())
        diag = getattr(svc, "last_export_diagnostics", None)
        if isinstance(diag, dict):
            diagnostics = dict(diag)

    result: dict[str, Any] = {"slot": slot, "format": fmt, "exported": exported}
    if dropped_info is not None:
        result["dropped_weapon_set"] = dropped_info
    if warnings:
        result["warnings"] = warnings
    if diagnostics is not None:
        result["diagnostics"] = diagnostics
    return result


def _apply_xml(svc: BuildService, slot: str, old: str, xml: str) -> None:
    svc.bridge.call("load_build_xml", {"slot": slot, "name": slot, "xml": xml})
    svc.bridge.push_undo_snapshot(slot, xml=old)


def execute_pob_checkpoint(
    svc: BuildService, slot: str, action: str, name: str | None = None, other: str | None = None
) -> dict[str, Any]:
    snapshot = get_pob_slot_snapshot_path(slot)
    path = snapshot.with_suffix(".checkpoints.json")
    saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    out: dict[str, Any] = {"slot": slot, "action": action}
    if action == "list":
        out["checkpoints"] = [
            {"name": key, "created_at": entry["created_at"], "stats": entry["stats"]}
            for key, entry in saved.items()
        ]
        return out
    if not name or not name.strip():
        raise ValueError("Provide a checkpoint name.")
    out["name"] = name
    if action == "diff":
        if not other:
            raise ValueError("Provide both checkpoint names.")
        for key in (name, other):
            if key not in saved:
                raise ValueError(f"No checkpoint {key!r} in slot {slot!r}.")
        out.update(other=other, diff=build_diff(saved[name], saved[other]))
        return out
    if action == "restore":
        if name not in saved:
            raise ValueError(f"No checkpoint {name!r} in slot {slot!r}.")
    elif action == "save":
        if name in saved:
            raise ValueError(f"Checkpoint {name!r} already exists in slot {slot!r}.")
    else:
        raise ValueError("Choose save, list, diff or restore.")
    ensure_pob_slot_loaded(svc, slot)
    current = snapshot.read_text(encoding="utf-8")
    now = datetime.now(UTC).isoformat(timespec="microseconds")
    tag = name if action == "save" else f"pre-restore-{now}"
    saved[tag] = {"created_at": now, "xml": current, **build_summary(svc, slot)}
    write_atomic(path, json.dumps(saved, ensure_ascii=False))
    if action == "restore":
        _apply_xml(svc, slot, current, saved[name]["xml"])
        save_pob_slot_snapshot(svc, slot, xml=saved[name]["xml"])
        out["pre_restore"] = tag
    out["stats"] = saved[name]["stats"]
    return out


def execute_pob_variant(
    svc: BuildService,
    slot: str,
    *,
    spec: str | None = None,
    itemset: str | None = None,
    target: str | None = None,
    name: str | None = None,
) -> dict[str, Any]:
    if (spec is None) == (itemset is None):
        raise ValueError("Choose either spec or itemset.")
    action = spec or itemset
    if action not in ("list", "select", "copy"):
        raise ValueError("Choose list, select or copy.")
    ensure_pob_slot_loaded(svc, slot)
    current = get_pob_slot_snapshot_path(slot).read_text(encoding="utf-8")
    root = ET.fromstring(current)
    parent, child, attr = (
        ("Tree", "Spec", "activeSpec") if spec else ("Items", "ItemSet", "activeItemSet")
    )
    container = root.find(parent)
    # PoB numbers specs by position, but item set IDs need not be contiguous.
    entries = {
        i if spec else int(node.attrib["id"]): node
        for i, node in enumerate(container.findall(child), 1)
    }
    active = int(container.get(attr, "1"))
    out: dict[str, Any] = {"slot": slot, "action": action, "kind": "spec" if spec else "itemset"}
    if action != "list":
        if target is None and action == "copy":
            selected = active
        elif target and target.isdecimal() and int(target) in entries:
            selected = int(target)
        else:
            matches = [i for i, node in entries.items() if target and node.get("title") == target]
            if len(matches) != 1:
                raise ValueError(f"Unknown or ambiguous {child} {target!r}. Use an ID from list.")
            selected = matches[0]
        if action == "copy":
            if (
                not name
                or not name.strip()
                or any(n.get("title") == name for n in entries.values())
            ):
                raise ValueError(f"Provide a unique, nonempty {child} name.")
            new_id = max(entries) + 1
            clone = deepcopy(entries[selected])
            clone.set("title", name)
            if itemset:
                clone.set("id", str(new_id))
            container.append(clone)
            entries[new_id] = clone
            out["copied_id"] = new_id
        else:
            active = selected
            container.set(attr, str(active))
        _apply_xml(svc, slot, current, ET.tostring(root, encoding="unicode"))
        save_pob_slot_snapshot(svc, slot)
    out["active_id"] = active
    out["entries"] = [
        {"id": i, "name": node.get("title"), "active": i == active} for i, node in entries.items()
    ]
    return out
