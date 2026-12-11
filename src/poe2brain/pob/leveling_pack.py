# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Multi-milestone Act 1 -> Endgame GGG `.build` leveling pack generator.

Prunes an exported official GGG `.build` JSON loadout into progressive, connected
Act 1 -> Act 3 -> Act 6 -> Early Maps -> Endgame milestones using shortest-path
BFS from the class start node on the passive tree graph.
"""

from __future__ import annotations

import copy
import re
import sqlite3
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from poe2brain.knowledge.tree import PassiveTree


@dataclass(frozen=True)
class BuildMilestoneSpec:
    id: str
    label: str
    target_level: int
    max_main_passives: int | None
    max_ascendancy_passives: int | None
    max_supports: int | None
    max_gem_level: int | None


DEFAULT_BUILD_MILESTONES: tuple[BuildMilestoneSpec, ...] = (
    BuildMilestoneSpec(
        id="act1",
        label="Act 1 (Lv 16)",
        target_level=16,
        max_main_passives=16,
        max_ascendancy_passives=0,
        max_supports=2,
        max_gem_level=5,
    ),
    BuildMilestoneSpec(
        id="act3",
        label="Act 3 (Lv 40)",
        target_level=40,
        max_main_passives=42,
        max_ascendancy_passives=2,
        max_supports=3,
        max_gem_level=11,
    ),
    BuildMilestoneSpec(
        id="act6",
        label="Act 6 / Cruel (Lv 62)",
        target_level=62,
        max_main_passives=68,
        max_ascendancy_passives=4,
        max_supports=3,
        max_gem_level=15,
    ),
    BuildMilestoneSpec(
        id="early_maps",
        label="Early Maps (Lv 78)",
        target_level=78,
        max_main_passives=88,
        max_ascendancy_passives=6,
        max_supports=4,
        max_gem_level=18,
    ),
    BuildMilestoneSpec(
        id="endgame",
        label="Endgame (Full)",
        target_level=95,
        max_main_passives=None,
        max_ascendancy_passives=None,
        max_supports=None,
        max_gem_level=None,
    ),
)

_GEM_LEVEL_RE = re.compile(r"\bLevel\s+(\d+)\b", re.IGNORECASE)


def _bfs_order_within_allocated(
    allocated_ids: set[int],
    start_ids: Sequence[int],
    tree: PassiveTree,
) -> list[int]:
    """Return allocated node IDs ordered by BFS distance from `start_ids` within the subgraph."""
    visited: set[int] = set()
    ordered: list[int] = []
    queue: deque[int] = deque()

    for sid in start_ids:
        if sid in tree.nodes and sid not in visited:
            visited.add(sid)
            queue.append(sid)

    while queue:
        cur = queue.popleft()
        if cur in allocated_ids:
            ordered.append(cur)
        for nxt in sorted(tree.adjacency.get(cur, ())):
            if nxt in visited:
                continue
            if nxt in allocated_ids or (nxt in tree.nodes and tree.nodes[nxt].is_class_start):
                visited.add(nxt)
                queue.append(nxt)

    # Append any allocated nodes unreachable from start (e.g. anointed / from-nothing / jewel jump)
    for nid in sorted(allocated_ids):
        if nid not in visited:
            ordered.append(nid)
    return ordered


def _cap_skill_for_milestone(
    skill: Mapping[str, Any],
    *,
    max_supports: int | None,
    max_gem_level: int | None,
) -> dict[str, Any]:
    out = copy.deepcopy(dict(skill))
    if max_supports is not None and isinstance(out.get("support_skills"), list):
        out["support_skills"] = list(out["support_skills"])[:max_supports]
    if max_gem_level is not None and isinstance(out.get("additional_text"), str):

        def _clamp_lvl(m: re.Match[str]) -> str:
            lvl = int(m.group(1))
            return f"Level {min(lvl, max_gem_level)}"

        out["additional_text"] = _GEM_LEVEL_RE.sub(_clamp_lvl, out["additional_text"])
    return out


def _load_string_id_map(tree: PassiveTree) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for nid, node in tree.nodes.items():
        rk = str(getattr(node, "raw_key", "") or "").strip()
        if rk and not rk.isdigit():
            mapping[rk] = nid
            mapping[rk.lower()] = nid
    src = getattr(tree, "source_path", None)
    if isinstance(src, Path) and src.is_file() and src.suffix.lower() in (".sqlite", ".db"):
        try:
            with sqlite3.connect(src) as conn:
                for row in conn.execute(
                    "SELECT node_id, string_id FROM passive_nodes "
                    "WHERE string_id IS NOT NULL AND string_id != ''"
                ):
                    nid_i = int(row[0])
                    sid_s = str(row[1]).strip()
                    if sid_s:
                        mapping[sid_s] = nid_i
                        mapping[sid_s.lower()] = nid_i
        except sqlite3.Error:
            pass
    return mapping


def build_ggg_milestone_pack(
    base_doc: Mapping[str, Any],
    *,
    class_name: str = "",
    tree: PassiveTree | None = None,
    string_id_to_node_id: Mapping[str, int] | None = None,
    milestones: Sequence[BuildMilestoneSpec] = DEFAULT_BUILD_MILESTONES,
) -> dict[str, Any]:
    """Generate progressive Act 1 -> Endgame GGG `.build` JSON loadouts from a base export."""
    base_name = str(base_doc.get("name") or "Unnamed Build").strip() or "Unnamed Build"
    author = str(base_doc.get("author") or "poe2brain")
    base_asc = str(base_doc.get("ascendancy") or "").strip()
    raw_passives = list(base_doc.get("passives") or [])
    raw_skills = [s for s in (base_doc.get("skills") or []) if isinstance(s, Mapping)]
    raw_inventory = copy.deepcopy(list(base_doc.get("inventory_slots") or []))

    # Partition allocated passives into main-tree vs ascendancy-tree and order via BFS.
    main_ordered_entries: list[dict[str, Any]] = []
    asc_ordered_entries: list[dict[str, Any]] = []

    if tree is not None and raw_passives:
        by_string_id: dict[str, int] = _load_string_id_map(tree)
        if string_id_to_node_id:
            for k, v in string_id_to_node_id.items():
                by_string_id[str(k)] = int(v)
                by_string_id[str(k).lower()] = int(v)

        entry_by_nid: dict[int, dict[str, Any]] = {}
        unmatched_main: list[dict[str, Any]] = []
        main_nids: set[int] = set()
        asc_nids: set[int] = set()

        for item in raw_passives:
            entry = (
                dict(item)
                if isinstance(item, Mapping)
                else {"id": str(item), "weapon_set": 0}
            )
            sid = str(entry.get("id") or "").strip()
            nid = by_string_id.get(sid) or by_string_id.get(sid.lower())
            if nid is None or nid not in tree.nodes:
                unmatched_main.append(entry)
                continue
            entry_by_nid[nid] = entry
            node = tree.nodes[nid]
            if node.ascendancy_name:
                asc_nids.add(nid)
            else:
                main_nids.add(nid)

        class_starts: list[int] = []
        if class_name:
            cid_start = tree._class_start_by_name.get(class_name)
            if cid_start is not None:
                class_starts.append(cid_start)
        if not class_starts:
            class_starts = [
                nid for nid, nd in tree.nodes.items() if nd.is_class_start
            ]

        asc_starts: list[int] = []
        for nid, nd in tree.nodes.items():
            if nd.is_ascendancy_start and (
                not base_asc or (nd.ascendancy_name or "").lower() == base_asc.lower()
            ):
                asc_starts.append(nid)

        for nid in _bfs_order_within_allocated(main_nids, class_starts, tree):
            if nid in entry_by_nid:
                main_ordered_entries.append(entry_by_nid[nid])
        main_ordered_entries.extend(unmatched_main)

        for nid in _bfs_order_within_allocated(asc_nids, asc_starts, tree):
            if nid in entry_by_nid:
                asc_ordered_entries.append(entry_by_nid[nid])
    else:
        for item in raw_passives:
            entry = (
                dict(item)
                if isinstance(item, Mapping)
                else {"id": str(item), "weapon_set": 0}
            )
            sid = str(entry.get("id") or "")
            if sid.lower().startswith("ascendancy"):
                asc_ordered_entries.append(entry)
            else:
                main_ordered_entries.append(entry)

    milestone_rows: list[dict[str, Any]] = []
    for spec in milestones:
        if spec.max_main_passives is None:
            kept_main = copy.deepcopy(main_ordered_entries)
        else:
            kept_main = copy.deepcopy(main_ordered_entries[: spec.max_main_passives])

        if spec.max_ascendancy_passives is None:
            kept_asc = copy.deepcopy(asc_ordered_entries)
        elif spec.max_ascendancy_passives <= 0:
            kept_asc = []
        else:
            kept_asc = copy.deepcopy(asc_ordered_entries[: spec.max_ascendancy_passives])

        milestone_asc = (
            ""
            if (spec.max_ascendancy_passives is not None and spec.max_ascendancy_passives <= 0)
            else base_asc
        )
        milestone_skills = [
            _cap_skill_for_milestone(
                sk,
                max_supports=spec.max_supports,
                max_gem_level=spec.max_gem_level,
            )
            for sk in raw_skills
        ]
        # Keep Endgame gear verbatim; omit high-endgame gear hints on Act 1-6 campaign loadouts
        # while preserving all weapon/early slots when Endgame or Early Maps.
        milestone_inv = (
            copy.deepcopy(raw_inventory)
            if spec.max_main_passives is None or spec.target_level >= 75
            else []
        )
        milestone_build: dict[str, Any] = {
            "name": f"{base_name} — {spec.label}",
            "author": author,
            "description": (
                f"{spec.label} leveling milestone ({len(kept_main)} main passives"
                + (f", {len(kept_asc)} ascendancy" if kept_asc else "")
                + ")."
            ),
            "ascendancy": milestone_asc,
            "passives": kept_main + kept_asc,
            "skills": milestone_skills,
            "inventory_slots": milestone_inv,
        }
        milestone_rows.append(
            {
                "id": spec.id,
                "label": spec.label,
                "target_level": spec.target_level,
                "passive_count": len(kept_main),
                "ascendancy_passive_count": len(kept_asc),
                "max_supports": spec.max_supports,
                "build": milestone_build,
            }
        )

    return {
        "format": "ggg_build_pack",
        "schema_version": 1,
        "base_name": base_name,
        "class_name": class_name,
        "ascendancy": base_asc,
        "total_passives": len(main_ordered_entries) + len(asc_ordered_entries),
        "milestones": milestone_rows,
    }
