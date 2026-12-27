# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Atlas routes from each subtree's Start, using the synced graph and stat text."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Sequence
from typing import Any

from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.patch_deltas import lookup_1_0_delta
from poe2brain.knowledge.tree import _bfs_shortest_paths, _reconstruct_bfs_path


def load_atlas_nodes(db: GamedataDB) -> dict[int, dict[str, Any]]:
    nodes = {
        row["node_id"]: {
            "node_id": row["node_id"],
            "name": row["name"],
            "subtree": row["subtree"],
            "is_notable": bool(row["is_notable"]),
            "is_keystone": bool(row["is_keystone"]),
            "stats": json.loads(row["stats_json"]),
            "connections": json.loads(row["connections_json"]),
        }
        for row in db.query_all("SELECT * FROM atlas_nodes ORDER BY subtree, node_id")
    }
    for node in nodes.values():
        if change := lookup_1_0_delta(node["name"], "passive_node", db=db):
            node["patch_note"] = {
                "patch": change.patch,
                "source": change.source_url,
                "section": change.source_section,
                "summary": change.summary,
            }
    return nodes


def execute_atlas(
    nodes: dict[int, dict[str, Any]],
    *,
    subtree: str | None = None,
    mechanics: Sequence[str] = (),
    targets: Sequence[str | int] = (),
    points: int | None = None,
) -> dict[str, Any]:
    starts = {n["subtree"]: i for i, n in nodes.items() if n["name"] == n["subtree"] + " Start"}
    counts = Counter(n["subtree"] for n in nodes.values())
    active = {
        i for i, n in nodes.items() if not subtree or n["subtree"].casefold() == subtree.casefold()
    }
    if not active:
        raise ValueError(f"Unknown Atlas subtree {subtree!r}. Choose from {', '.join(starts)}.")
    roots = set(starts.values()) & active
    edges = {i: frozenset(nodes[i]["connections"]) for i in active}
    distance, parent = _bfs_shortest_paths(roots, active, edges)
    keywords = (term.strip().casefold() for term in mechanics if term.strip())
    terms = list(dict.fromkeys("boss" if term == "bosses" else term for term in keywords))
    hits = {}
    occurrences = {}
    for i in active:
        node = nodes[i]
        lines = [*node["stats"], node.get("patch_note", {}).get("summary", "")]
        text = " ".join(" ".join(lines).casefold().split())
        hits[i] = [term for term in terms if term in text]
        occurrences[i] = sum(text.count(term) for term in hits[i])

    def rank(i: int) -> tuple[int, int, bool]:
        node = nodes[i]
        return (
            -len(hits[i]),
            -occurrences[i],
            not (node["is_notable"] or node["is_keystone"]),
        )

    matches = sorted(
        (i for i in active - roots if hits[i] or nodes[i]["subtree"].casefold() in terms),
        key=lambda i: (rank(i), distance[i], i),
    )
    report: dict[str, Any] = {
        "subtrees": [
            {"name": name, "start_id": i, "node_count": counts[name]} for name, i in starts.items()
        ],
        "mechanics": terms,
    }
    if not targets and points is None:
        ids = matches if terms else [i for i in nodes if i in active]
        report["nodes"] = [
            {**nodes[i], "point_cost": distance[i], "stat_matches": hits[i]} for i in ids
        ]
        return report

    paths = []
    allocated: dict[int, None] = {}
    for target in targets:
        key = str(target).strip().casefold()
        found = [i for i in active if key in (str(i), nodes[i]["name"].casefold())]
        if len(found) != 1:
            reason = "Ambiguous" if found else "Unknown"
            raise ValueError(f"{reason} Atlas target {target!r}. Use a node ID or unique name.")
        i = found[0]
        path = _reconstruct_bfs_path(i, parent)
        paths.append({"target_id": i, "path_node_ids": path, "point_cost": distance[i]})
        allocated.update(dict.fromkeys(path[1:]))

    if points is not None:
        if points < len(allocated):
            raise ValueError(f"Target paths require {len(allocated)} points, budget is {points}.")
        if not terms and not targets:
            raise ValueError("Supply a mechanic or a target for an Atlas point budget.")
        # Recompute travel from the funded nodes so shared connectors cost one point total.
        while len(allocated) < points:
            costs, parents = _bfs_shortest_paths(roots.union(allocated), active, edges)
            available = [i for i in matches if 0 < costs[i] <= points - len(allocated)]
            if not available:
                break
            uncovered = set(terms).difference(*(hits[i] for i in allocated))
            chosen = min(
                available,
                key=lambda i: (-len(uncovered.intersection(hits[i])), rank(i), costs[i], i),
            )
            allocated.update(dict.fromkeys(_reconstruct_bfs_path(chosen, parents)[1:]))

    report.update(
        paths=paths,
        point_cost=len(allocated),
        points_remaining=points - len(allocated) if points is not None else None,
        cost_by_subtree=dict(Counter(nodes[i]["subtree"] for i in allocated)),
        nodes=[{**nodes[i], "stat_matches": hits[i]} for i in allocated],
    )
    return report
