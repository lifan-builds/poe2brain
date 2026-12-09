# SPDX-License-Identifier: GPL-3.0-only
"""Passive tree geometry for drawing (node x/y, edges), and the game-log id map.

Positions follow PoB2: a node sits on its group's orbit, at
``group.xy + (sin a, -cos a) * orbitRadii[orbit]`` with ``a = orbitAnglesByOrbit[orbit][index]``.
Group ids in tree.json are 1-based into the ``groups`` list.
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any


def _raw(path: Path) -> dict[str, Any]:
    if path.suffix.lower() == ".json":
        return json.loads(path.read_text(encoding="utf-8"))
    from poe2brain.knowledge.tree import parse_lua_table

    return parse_lua_table(path.read_text(encoding="utf-8"))


def _group(groups: Any, gid: int) -> dict[str, Any] | None:
    if isinstance(groups, dict):
        return groups.get(str(gid)) or groups.get(gid)  # type: ignore[call-overload]
    if isinstance(groups, list) and 1 <= gid <= len(groups):
        return groups[gid - 1]
    return None


def _kind(v: dict[str, Any]) -> str:
    if v.get("isKeystone"):
        return "k"
    if v.get("isNotable"):
        return "n"
    if v.get("isJewelSocket"):
        return "j"
    if v.get("classesStart") or v.get("isClassStart"):
        return "c"
    if v.get("isAscendancyStart"):
        return "a"
    if v.get("isAttribute"):
        return "t"
    return "s"


@lru_cache(maxsize=2)
def layout(source_path: str) -> dict[str, Any]:
    """Every drawable node with its position, and the edges between them.

    Returns ``{"nodes": {id: [x, y, kind, asc]}, "edges": [[a, b, arc]], "string_ids": {...}}``
    where ``arc`` is ``[cx, cy, r, sweep]`` when both ends share a group orbit (drawn as a
    curve like in game), else ``None``.
    """
    raw = _raw(Path(source_path))
    c = raw.get("constants") or {}
    radii = list(c.get("orbitRadii") or [0, 82, 162, 335, 493, 662, 846, 251, 1080, 1322])
    angles = c.get("orbitAnglesByOrbit") or []
    per = list(c.get("skillsPerOrbit") or [1, 12, 24, 24, 72, 72, 72, 24, 72, 144])
    groups = raw.get("groups") or []
    raw_nodes = raw.get("nodes") or {}
    if isinstance(raw_nodes, list):
        raw_nodes = {str(i): v for i, v in enumerate(raw_nodes, start=1)}

    nodes: dict[int, list[Any]] = {}
    meta: dict[int, tuple[int, int, float]] = {}  # id -> group, orbit, angle
    string_ids: dict[str, int] = {}
    for k, v in raw_nodes.items():
        if not isinstance(v, dict):
            continue
        try:
            nid = int(v.get("skill") if v.get("skill") is not None else k)
        except (TypeError, ValueError):
            continue
        if v.get("stringId"):
            string_ids[str(v["stringId"])] = nid
        if v.get("isOnlyImage") or v.get("isMastery") or v.get("group") is None:
            continue
        g = _group(groups, int(v["group"]))
        if not g:
            continue
        orbit = int(v.get("orbit") or 0)
        idx = int(v.get("orbitIndex") or 0)
        if orbit < len(angles) and idx < len(angles[orbit]):
            a = float(angles[orbit][idx])
        else:
            a = 2 * math.pi * idx / max(1, per[orbit] if orbit < len(per) else 1)
        r = radii[orbit] if orbit < len(radii) else 0
        x = float(g["x"]) + math.sin(a) * r
        y = float(g["y"]) - math.cos(a) * r
        nodes[nid] = [round(x, 1), round(y, 1), _kind(v), v.get("ascendancyName") or ""]
        meta[nid] = (int(v["group"]), orbit, a)

    edges: list[list[Any]] = []
    seen: set[tuple[int, int]] = set()
    for k, v in raw_nodes.items():
        if not isinstance(v, dict):
            continue
        try:
            a_id = int(v.get("skill") if v.get("skill") is not None else k)
        except (TypeError, ValueError):
            continue
        if a_id not in nodes:
            continue
        outs = [c.get("id") if isinstance(c, dict) else c for c in v.get("connections") or []]
        outs += list(v.get("out") or [])
        for b in outs:
            try:
                b_id = int(b)
            except (TypeError, ValueError):
                continue
            if b_id not in nodes or b_id == a_id:
                continue
            key = (min(a_id, b_id), max(a_id, b_id))
            if key in seen:
                continue
            na, nb = nodes[a_id], nodes[b_id]
            if bool(na[3]) != bool(nb[3]) or na[2] == "c" or nb[2] == "c":
                continue  # class start spokes and tree<->ascendancy links aren't drawn
            seen.add(key)
            arc = None
            ga, oa, aa = meta[a_id]
            gb, ob, ab = meta[b_id]
            if ga == gb and oa == ob and oa > 0:
                g = _group(groups, ga) or {}
                delta = (ab - aa) % (2 * math.pi)
                arc = [
                    round(float(g.get("x", 0)), 1),
                    round(float(g.get("y", 0)), 1),
                    radii[oa],
                    1 if delta < math.pi else 0,
                ]
            edges.append([a_id, b_id, arc])
    return {"nodes": nodes, "edges": edges, "string_ids": string_ids}


def string_id_map(source_path: str | Path | None) -> dict[str, int]:
    """Game-log passive ids (``projectiles18``) -> tree node ids."""
    if not source_path:
        return {}
    try:
        return layout(str(source_path))["string_ids"]
    except Exception:  # noqa: BLE001
        return {}
