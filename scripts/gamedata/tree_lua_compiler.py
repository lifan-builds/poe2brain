# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Compile official GGG PoE2 1.0.0 `data.json` into headless PoB2 `data/tree_1_0.lua.gz`.

Generates a compact, deterministic Lua table compatible with `PathOfBuilding-PoE2`'s
`Classes/PassiveTree.lua` directly from `grindinggear/poe2-skilltree-export@1.0.0`.

Used by `poe2brain`'s self-retiring `1_0` runtime overlay in headless LuaJIT PoB2:
once upstream `PathOfBuilding-PoE2` ships native `TreeData/1_0/tree.lua`, the bridge
detects it on disk and yields 100% to upstream with zero hooks.
"""

from __future__ import annotations

import gzip
import json
import math
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .ee2_parsers import clean_ggg_markup
from .tree_parsers import _normalize_emotion_token

TREE_1_0_LUA_GZ_FILENAME = "tree_1_0.lua.gz"

_ORBIT_RADII: tuple[int, ...] = (0, 82, 164, 334, 488, 657, 839, 250, 1076, 1320)
_ATTRIBUTE_OVERRIDE_IDS: tuple[int, ...] = (26297, 14927, 57022)


def _headless_connector_assets(max_orbit: int, ascendancy_names: list[str]) -> dict[str, list[str]]:
    """Minimal asset keys required by PoB2 PassiveTree/PassiveTreeView headless load & draw."""
    assets: dict[str, list[str]] = {
        "BGTree": ["stub.png"],
        "BGTreeActive": ["stub.png"],
    }
    for aname in ascendancy_names:
        assets[f"Classes{aname}"] = ["stub.png"]
    for prefix in ("Character", "CharacterAscendancy"):
        for state in ("Normal", "Intermediate", "Active"):
            assets[f"{prefix}LineConnector{state}"] = ["stub.png"]
            for orbit in range(max_orbit + 1):
                assets[f"{prefix}Orbit{orbit}{state}"] = ["stub.png"]
    return assets
_UNDERLINE_RE = re.compile(r"<underline>\{([^}]*)\}", re.IGNORECASE)
_LUA_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_LUA_KEYWORDS: frozenset[str] = frozenset(
    {
        "and",
        "break",
        "do",
        "else",
        "elseif",
        "end",
        "false",
        "for",
        "function",
        "goto",
        "if",
        "in",
        "local",
        "nil",
        "not",
        "or",
        "repeat",
        "return",
        "then",
        "true",
        "until",
        "while",
    }
)


def _sanitise_stat(text: str) -> str:
    cleaned = _UNDERLINE_RE.sub(r"\1", str(text or ""))
    cleaned = clean_ggg_markup(cleaned)
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    return cleaned.strip()


def _calc_orbit_angles(nodes_in_orbit: int) -> list[float]:
    if nodes_in_orbit == 16:
        degs = [0, 30, 45, 60, 90, 120, 135, 150, 180, 210, 225, 240, 270, 300, 315, 330]
    elif nodes_in_orbit == 40:
        degs = [
            0, 10, 20, 30, 40, 45, 50, 60, 70, 80, 90, 100, 110, 120, 130, 135, 140, 150, 160,
            170, 180, 190, 200, 210, 220, 225, 230, 240, 250, 260, 270, 280, 290, 300, 310, 315,
            320, 330, 340, 350,
        ]
    else:
        degs = [360.0 * i / nodes_in_orbit for i in range(nodes_in_orbit + 1)]
    return [round(math.radians(d), 10) for d in degs]


def _arc_direction(
    from_node: Mapping[str, Any], to_node: Mapping[str, Any], edge: Mapping[str, Any]
) -> int:
    v1x = float(from_node.get("x", 0.0)) - float(edge.get("orbitX", 0.0))
    v1y = float(from_node.get("y", 0.0)) - float(edge.get("orbitY", 0.0))
    v2x = float(to_node.get("x", 0.0)) - float(edge.get("orbitX", 0.0))
    v2y = float(to_node.get("y", 0.0)) - float(edge.get("orbitY", 0.0))
    cross = v1x * v2y - v1y * v2x
    return -1 if cross > 0 else 1


def compile_ggg_1_0_tree_table(raw_payload: Mapping[str, Any]) -> dict[str, Any]:
    """Transform GGG `poe2-skilltree-export@1.0.0` `data.json` into a PoB2-compatible dict."""
    raw_classes = list(raw_payload.get("classes") or [])
    raw_groups = dict(raw_payload.get("groups") or {})
    raw_nodes = dict(raw_payload.get("nodes") or {})
    raw_overrides = dict(raw_payload.get("skillOverrides") or {})

    classes_out: list[dict[str, Any]] = []
    asc_name_by_id: dict[str, str] = {}
    class_name_by_idx: dict[int, str] = {}
    for idx, cls in enumerate(raw_classes):
        cname = str(cls.get("name") or "").strip()
        class_name_by_idx[idx] = cname
        raw_ascs = list(cls.get("ascendancies") or [])
        if not raw_ascs:
            continue
        ascs_out: list[dict[str, Any]] = []
        for asc in raw_ascs:
            aname = asc.get("name")
            aid = str(asc.get("id") or "").strip()
            if not aname or not str(aname).strip():
                continue
            aname_s = str(aname).strip()
            asc_name_by_id[aid] = aname_s
            ascs_out.append(
                {
                    "id": aname_s,
                    "internalId": aid,
                    "name": aname_s,
                    "background": {
                        "image": f"Classes{aname_s}",
                        "x": float(asc.get("offsetX") or 0.0),
                        "y": float(asc.get("offsetY") or 0.0),
                        "width": 1500,
                        "height": 1500,
                    },
                }
            )
        classes_out.append(
            {
                "name": cname,
                "integerId": idx,
                "base_str": int(cls.get("base_str") or 7),
                "base_dex": int(cls.get("base_dex") or 7),
                "base_int": int(cls.get("base_int") or 7),
                "ascendancies": ascs_out,
            }
        )

    groups_out: dict[int, dict[str, Any]] = {}
    for gid_str, grp in sorted(raw_groups.items(), key=lambda kv: int(kv[0])):
        gid = int(gid_str)
        gnodes = [
            int(nid)
            for nid in (grp.get("nodes") or [])
            if str(nid) in raw_nodes and raw_nodes[str(nid)].get("id") is not None
        ]
        groups_out[gid] = {
            "x": round(float(grp.get("x") or 0.0), 2),
            "y": round(float(grp.get("y") or 0.0), 2),
            "orbits": [int(o) for o in (grp.get("orbits") or [])],
            "nodes": gnodes,
        }

    min_x = 0.0
    min_y = 0.0
    max_x = 0.0
    max_y = 0.0
    orbits_max_idx: dict[int, int] = {}
    nodes_out: dict[int, dict[str, Any]] = {}
    asc_groups: dict[str, dict[str, Any]] = {}
    class_start_node_ids: list[int] = []

    def _node_sort_key(kv: tuple[str, Any]) -> tuple[int, int | str]:
        return (0, int(kv[0])) if kv[0].isdigit() else (1, kv[0])

    for nid_str, node in sorted(raw_nodes.items(), key=_node_sort_key):
        if not isinstance(node, Mapping) or node.get("id") is None or nid_str == "root":
            continue
        nid = int(nid_str)
        orbit = int(node.get("orbit") or 0)
        orbit_idx = int(node.get("orbitIndex") or 0)
        group_id = int(node.get("group") or 0) if node.get("group") is not None else None
        asc_id = node.get("ascendancyId")
        asc_name = asc_name_by_id.get(str(asc_id)) if asc_id else None

        nd: dict[str, Any] = {
            "skill": nid,
            "stringId": str(node.get("id") or ""),
            "name": _sanitise_stat(str(node.get("name") or "")),
            "orbit": orbit,
            "orbitIndex": orbit_idx,
            "connections": [],
        }
        if group_id is not None:
            nd["group"] = group_id
        if node.get("isNotable"):
            nd["isNotable"] = True
        if node.get("isKeystone"):
            nd["isKeystone"] = True
        if node.get("isMastery"):
            nd["isOnlyImage"] = True
        if node.get("isAscendancyStart"):
            nd["isAscendancyStart"] = True
        if node.get("isMultipleChoice"):
            nd["isMultipleChoice"] = True
        if node.get("isMultipleChoiceOption"):
            nd["isMultipleChoiceOption"] = True
        if node.get("isMultipleChoiceVariant"):
            nd["isMultipleChoiceVariant"] = True
            var_opts: list[dict[str, Any]] = []
            for variant in node.get("variantEffects") or []:
                if not isinstance(variant, Mapping) or variant.get("effect") is None:
                    continue
                eff_id = int(variant["effect"])
                ov = raw_overrides.get(str(eff_id))
                if isinstance(ov, list) and ov:
                    ov = ov[0]
                if not isinstance(ov, Mapping):
                    continue
                var_opts.append(
                    {
                        "effectId": eff_id,
                        "name": _sanitise_stat(str(ov.get("name") or "")),
                        "stats": [
                            _sanitise_stat(s)
                            for s in (ov.get("stats") or [])
                            if str(s).strip()
                        ],
                    }
                )
            if var_opts:
                nd["options"] = var_opts
        if node.get("isOnlyWeaponSet"):
            nd["isOnlyWeaponSet"] = True
        if node.get("isFree"):
            nd["isFreeAllocate"] = True
        if node.get("isBlighted"):
            nd["isBlighted"] = True
        if asc_name:
            nd["ascendancyName"] = asc_name
            if node.get("isJewelSocket"):
                nd["containJewelSocket"] = True
            info = asc_groups.setdefault(asc_name, {"startId": None, "groups": set()})
            if node.get("isAscendancyStart"):
                info["startId"] = nid
            if group_id is not None:
                info["groups"].add(group_id)
        else:
            if node.get("isJewelSocket"):
                nd["isJewelSocket"] = True
                if (
                    node.get("isBlighted")
                    or "sinister jewel socket" in nd["name"].lower()
                    or any(
                        "sinister jewel socket" in _sanitise_stat(s).lower()
                        for s in (node.get("stats") or [])
                    )
                ):
                    nd["sinister"] = True
                if node.get("isBlighted"):
                    nd["aliasPassiveSocket"] = str(node.get("id") or "")
                    nd["noRadius"] = True
            if group_id is not None and group_id in groups_out:
                gx = groups_out[group_id]["x"]
                gy = groups_out[group_id]["y"]
                min_x = min(min_x, gx)
                min_y = min(min_y, gy)
                max_x = max(max_x, gx)
                max_y = max(max_y, gy)

        stats_raw = node.get("stats") or []
        if stats_raw:
            nd["stats"] = [_sanitise_stat(s) for s in stats_raw if str(s).strip()]

        if node.get("recipe"):
            nd["recipe"] = [
                _normalize_emotion_token(str(tok))
                for tok in node["recipe"]
                if str(tok).strip()
            ]

        if node.get("isGenericAttribute") is True:
            nd["isAttribute"] = True
            attr_opts: list[dict[str, Any]] = []
            for ov_id in _ATTRIBUTE_OVERRIDE_IDS:
                ov = raw_overrides.get(str(ov_id))
                if not isinstance(ov, Mapping):
                    continue
                attr_opts.append(
                    {
                        "id": ov_id,
                        "name": _sanitise_stat(str(ov.get("name") or "")),
                        "stats": [
                            _sanitise_stat(s)
                            for s in (ov.get("stats") or [])
                            if str(s).strip()
                        ],
                    }
                )
            nd["options"] = attr_opts

        cs_indices = node.get("classStartIndex")
        if isinstance(cs_indices, list) and cs_indices:
            cs_names = [
                class_name_by_idx[int(ci)]
                for ci in cs_indices
                if int(ci) in class_name_by_idx
            ]
            if cs_names:
                nd["classesStart"] = cs_names
                if nid not in class_start_node_ids:
                    class_start_node_ids.append(nid)

        arc_by_target: dict[str, Mapping[str, Any]] = {}
        for conn in node.get("connections") or []:
            if isinstance(conn, Mapping) and conn.get("to") is not None:
                arc_by_target[str(conn["to"])] = conn

        for out_id_raw in node.get("out") or []:
            out_key = str(out_id_raw)
            target_node = raw_nodes.get(out_key)
            if not isinstance(target_node, Mapping) or target_node.get("id") is None:
                continue
            node_orbit = 0
            arc = arc_by_target.get(out_key)
            if arc is not None and arc.get("orbit") is not None:
                if int(arc["orbit"]) == 0 and not arc.get("orbitX") and not arc.get("orbitY"):
                    node_orbit = 0x7FFFFFFF
                else:
                    node_orbit = (int(arc["orbit"]) + 1) * _arc_direction(node, target_node, arc)
            nd["connections"].append({"id": int(out_key), "orbit": node_orbit})

        uc = node.get("unlockConstraint")
        if isinstance(uc, Mapping):
            kept_nodes = [
                int(cid)
                for cid in (uc.get("nodes") or [])
                if str(cid) in raw_nodes and raw_nodes[str(cid)].get("id") is not None
            ]
            if kept_nodes:
                uc_out: dict[str, Any] = {"nodes": kept_nodes}
                if uc.get("ascendancy") and str(uc["ascendancy"]) in asc_name_by_id:
                    uc_out["ascendancy"] = asc_name_by_id[str(uc["ascendancy"])]
                nd["unlockConstraint"] = uc_out

        orbits_max_idx[orbit] = max(orbits_max_idx.get(orbit, 1), orbit_idx)
        nodes_out[nid] = nd

    # Apply class & ascendancy overridePairs (e.g., Abyssal Lich switchable nodes).
    for cls in raw_classes:
        cname = str(cls.get("name") or "").strip()
        for src_id_str, rep_id in sorted(
            (cls.get("overridePairs") or {}).items(), key=lambda kv: int(kv[0])
        ) if isinstance(cls.get("overridePairs"), Mapping) else []:
            src_node = nodes_out.get(int(src_id_str))
            rep_node = raw_overrides.get(str(rep_id))
            if isinstance(rep_node, list) and rep_node:
                rep_node = rep_node[0]
            if src_node is None or not isinstance(rep_node, Mapping):
                continue
            src_node["isSwitchable"] = True
            opts = src_node.setdefault("options", {})
            opts[cname] = {
                "id": int(rep_id),
                "name": _sanitise_stat(str(rep_node.get("name") or "")),
                "stats": [
                    _sanitise_stat(s) for s in (rep_node.get("stats") or []) if str(s).strip()
                ],
            }
        for asc in cls.get("ascendancies") or []:
            aname = asc.get("name")
            ov_pairs = asc.get("overridePairs")
            if not aname or not isinstance(ov_pairs, Mapping) or not ov_pairs:
                continue
            aname_s = str(aname).strip()
            replaced_asc_name: str | None = None
            for src_id_str, rep_id in sorted(ov_pairs.items(), key=lambda kv: int(kv[0])):
                src_node = nodes_out.get(int(src_id_str))
                rep_node = raw_overrides.get(str(rep_id))
                if isinstance(rep_node, list) and rep_node:
                    rep_node = rep_node[0]
                if src_node is None or not isinstance(rep_node, Mapping):
                    continue
                if replaced_asc_name is None and src_node.get("ascendancyName"):
                    replaced_asc_name = str(src_node["ascendancyName"])
                src_node["isSwitchable"] = True
                opts = src_node.setdefault("options", {})
                opts[aname_s] = {
                    "id": int(rep_id),
                    "name": _sanitise_stat(str(rep_node.get("name") or "")),
                    "ascendancyName": aname_s,
                    "stats": [
                        _sanitise_stat(s)
                        for s in (rep_node.get("stats") or [])
                        if str(s).strip()
                    ],
                }
            # Wire replacement ascendancy (e.g. Abyssal Lich -> Lich) onto start node & class entry.
            if replaced_asc_name and replaced_asc_name != aname_s:
                base_info = asc_groups.get(replaced_asc_name)
                if base_info and base_info.get("startId") is not None:
                    start_nd = nodes_out.get(int(base_info["startId"]))
                    if start_nd is not None:
                        start_nd["isSwitchable"] = True
                        start_opts = start_nd.setdefault("options", {})
                        start_opts[aname_s] = {
                            "name": aname_s,
                            "ascendancyName": aname_s,
                            "stats": [],
                        }
                for c_entry in classes_out:
                    if c_entry["name"] != cname:
                        continue
                    for a_entry in c_entry["ascendancies"]:
                        if a_entry["id"] == replaced_asc_name:
                            a_entry["replaceBy"] = aname_s
                        elif a_entry["id"] == aname_s:
                            a_entry["replace"] = replaced_asc_name

    max_orbit = max(orbits_max_idx.keys(), default=0)
    skills_per_orbit: list[int] = []
    for o in range(max_orbit + 1):
        mx = orbits_max_idx.get(o, 1)
        spo = mx if o == 0 else int(math.ceil(mx / 12.0) * 12)
        skills_per_orbit.append(max(1, spo))
    orbit_angles_by_orbit = [_calc_orbit_angles(spo) for spo in skills_per_orbit]

    # Position ascendancy group clusters outside the main tree so jewel radii never bleed into them.
    width_tree = max_x - min_x
    height_tree = max_y - min_y
    radius_tree = (max(width_tree, height_tree) + 700.0) / 2.0
    arc_angles = {0: 0, 1: 0, 2: 12, 3: 24, 4: 36, 5: 48, 6: 60, 7: 72, 8: 84, 9: 96}
    for cs_nid in class_start_node_ids:
        node_start = nodes_out.get(cs_nid)
        if not node_start or "group" not in node_start:
            continue
        grp = groups_out[node_start["group"]]
        angle_to_center = math.atan2(grp["y"], grp["x"])
        hard_coded = radius_tree + 2800.0
        matched_classes = [
            c for c in classes_out if c["name"] in (node_start.get("classesStart") or [])
        ]
        total_ascs = sum(len(c["ascendancies"]) for c in matched_classes)
        if total_ascs <= 0:
            continue
        span_deg = arc_angles.get(total_ascs, 72)
        start_angle = angle_to_center - math.radians(span_deg / 2.0)
        angle_step = math.radians(span_deg / (total_ascs - 1)) if total_ascs > 1 else 0.0
        j = 0
        for c in matched_classes:
            for asc in c["ascendancies"]:
                info = asc_groups.get(asc["id"])
                if not info or info["startId"] is None:
                    continue
                asc_node = nodes_out.get(info["startId"])
                if not asc_node or "group" not in asc_node:
                    continue
                angle = start_angle + j * angle_step
                cx = hard_coded * math.cos(angle)
                cy = hard_coded * math.sin(angle)
                asc["background"]["x"] = round(cx, 2)
                asc["background"]["y"] = round(cy, 2)
                inner_radius = 1332.0
                new_inner_x = cx + math.cos(angle_to_center) * inner_radius
                new_inner_y = cy + math.sin(angle_to_center) * inner_radius
                o = asc_node["orbit"]
                oidx = asc_node["orbitIndex"]
                node_angle = orbit_angles_by_orbit[o][oidx]
                o_rad = _ORBIT_RADII[o] if o < len(_ORBIT_RADII) else 0
                new_x = new_inner_x - math.sin(node_angle) * o_rad
                new_y = new_inner_y + math.cos(node_angle) * o_rad
                grp_asc = groups_out[asc_node["group"]]
                dx = new_x - grp_asc["x"]
                dy = new_y - grp_asc["y"]
                for gid in sorted(info["groups"]):
                    if gid in groups_out:
                        groups_out[gid]["x"] = round(groups_out[gid]["x"] + dx, 2)
                        groups_out[gid]["y"] = round(groups_out[gid]["y"] + dy, 2)
                        min_x = min(min_x, groups_out[gid]["x"] - hard_coded / 2.0)
                        min_y = min(min_y, groups_out[gid]["y"] - hard_coded / 2.0)
                        max_x = max(max_x, groups_out[gid]["x"] + hard_coded / 2.0)
                        max_y = max(max_y, groups_out[gid]["y"] + hard_coded / 2.0)
                j += 1

    return {
        "tree": str(raw_payload.get("tree") or "Default"),
        "min_x": round(min_x, 2),
        "min_y": round(min_y, 2),
        "max_x": round(max_x, 2),
        "max_y": round(max_y, 2),
        "classes": classes_out,
        "groups": groups_out,
        "nodes": nodes_out,
        "assets": _headless_connector_assets(
            max(max_orbit, len(_ORBIT_RADII)),
            sorted(asc_name_by_id.values()),
        ),
        "ddsCoords": {},
        "spriteCoords": {},
        "nodeOverlay": {},
        "connectionArt": {
            "default": "Character",
            "ascendancy": "CharacterAscendancy",
        },
        "jewelSlots": [int(s) for s in (raw_payload.get("jewelSlots") or [])],
        "constants": {
            "classes": {
                "StrDexIntClass": 0,
                "StrClass": 1,
                "DexClass": 2,
                "IntClass": 3,
                "StrDexClass": 4,
                "StrIntClass": 5,
                "DexIntClass": 6,
            },
            "characterAttributes": {
                "Strength": 0,
                "Dexterity": 1,
                "Intelligence": 2,
            },
            "PSSCentreInnerRadius": 130,
            "skillsPerOrbit": skills_per_orbit,
            "orbitAnglesByOrbit": orbit_angles_by_orbit,
            "orbitRadii": list(_ORBIT_RADII),
        },
    }


def _lua_escape(s: str) -> str:
    return (
        s.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "")
        .replace("\t", "\\t")
    )


def serialize_lua_value(val: Any) -> str:
    """Serialize a Python value into compact, valid Lua 5.1/LuaJIT literal syntax."""
    if val is None:
        return "nil"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if val.is_integer():
            return str(int(val))
        return f"{val:.10g}"
    if isinstance(val, str):
        return f'"{_lua_escape(val)}"'
    if isinstance(val, (list, tuple)):
        if not val:
            return "{}"
        return "{" + ",".join(serialize_lua_value(x) for x in val) + "}"
    if isinstance(val, Mapping):
        if not val:
            return "{}"
        parts: list[str] = []
        for k, v in val.items():
            if v is None:
                continue
            if isinstance(k, int):
                key_s = f"[{k}]"
            elif isinstance(k, str) and _LUA_IDENT_RE.match(k) and k not in _LUA_KEYWORDS:
                key_s = k
            else:
                key_s = f'["{_lua_escape(str(k))}"]'
            parts.append(f"{key_s}={serialize_lua_value(v)}")
        return "{" + ",".join(parts) + "}"
    raise TypeError(f"Unsupported Lua serialization type: {type(val)!r}")


def is_ggg_1_0_tree_export_payload(raw_payload: Mapping[str, Any]) -> bool:
    """Return True when `raw_payload` matches official GGG `poe2-skilltree-export` JSON shape."""
    groups = raw_payload.get("groups")
    classes = raw_payload.get("classes")
    nodes = raw_payload.get("nodes")
    if not (isinstance(groups, Mapping) and groups):
        return False
    if not (isinstance(classes, list) and classes):
        return False
    if not (isinstance(nodes, Mapping) and nodes):
        return False
    return any(
        k != "root" and isinstance(v, Mapping) and v.get("id") is not None
        for k, v in nodes.items()
    )


def compile_ggg_1_0_tree_lua_gz(
    tree_json_path: Path, out_lua_gz_path: Path, *, weapon_set_ids: set[int] | None = None
) -> dict[str, int]:
    """Compile GGG 1.0.0 `data.json` into gzipped `data/tree_1_0.lua.gz` atomically."""
    raw = json.loads(tree_json_path.read_text(encoding="utf-8"))
    tree_tbl = compile_ggg_1_0_tree_table(raw)
    for nid in weapon_set_ids or ():
        tree_tbl["nodes"][nid]["isOnlyWeaponSet"] = True
    lua_src = "return " + serialize_lua_value(tree_tbl) + "\n"
    out_lua_gz_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_lua_gz_path.with_name(f".{out_lua_gz_path.name}.{os.getpid()}.tmp")
    try:
        tmp_path.write_bytes(gzip.compress(lua_src.encode("utf-8"), compresslevel=9, mtime=0))
        os.replace(tmp_path, out_lua_gz_path)
    except BaseException:
        if tmp_path.exists():
            tmp_path.unlink()
        raise
    return {
        "classes": len(tree_tbl["classes"]),
        "groups": len(tree_tbl["groups"]),
        "nodes": len(tree_tbl["nodes"]),
        "jewel_slots": len(tree_tbl["jewelSlots"]),
        "lua_bytes": len(lua_src.encode("utf-8")),
        "gz_bytes": out_lua_gz_path.stat().st_size,
    }
