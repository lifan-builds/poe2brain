# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Critical-edge recall of a Layer 1 MIG against sealed ground truth.

A ground-truth critical edge is recalled when the MIG holds an edge of the same type that touches
every eid endpoint of the GT edge. Abstract endpoints (`q:`/`ev:`/`res:`) are wildcards; a GT edge
with only abstract endpoints must be anchored on one of the case's answer eids.
"""

from __future__ import annotations

from collections.abc import Iterable

ABSTRACT = ("q:", "ev:", "res:")


def critical_edge_recall(gt: dict, mig_edges: Iterable) -> dict:
    edges = list(mig_edges)
    graph = gt["causal_graph"]
    ref = {n["nid"]: n["ref"] for n in graph["nodes"]}
    anchors = {
        eid
        for t in gt["target_tuples"]
        for eid in (*t["core_eids"], *(x for g in t.get("any_of_eid_groups", []) for x in g))
    }
    by_type: dict[str, list] = {}
    for e in edges:
        by_type.setdefault(e.type, []).append(e)
    rows = []
    for idx in graph["critical_edges"]:
        gt_edge = graph["edges"][idx]
        ends = [ref[gt_edge["src"]], ref[gt_edge["dst"]]]
        eids = [r for r in ends if not r.startswith(ABSTRACT)]
        cands = by_type.get(gt_edge["type"], [])
        if eids:
            hit = any(all(x in (m.src, m.dst) for x in eids) for m in cands)
        else:
            hit = any(m.src in anchors or m.dst in anchors for m in cands)
        rows.append({"edge": idx, "type": gt_edge["type"], "ends": ends, "recalled": hit})
    matched = sum(r["recalled"] for r in rows)
    return {
        "case": gt["case_ref"],
        "matched": matched,
        "total": len(rows),
        "recall": matched / len(rows) if rows else None,
        "edges": rows,
    }
