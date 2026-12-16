# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""M5: boundary / rule-override solver and numeric anomaly detectors.

- zero-cap boundary: a rule keyed to a pool maximum linked to another maximum, plus every
  `reduced maximum` writer of that pool; summed reductions >= 100% zero the cap.
- gate bypass: a resource gate disabled for a window, composed with a producer of the resource.
- chance sum: independent `N% chance` effects on one quantity summing toward certainty.
- unbounded / per-target scalers with no hard bound (`curse_count_scaler`, percent-max-life
  debuffs, per-stack scalers without caps).
"""

from __future__ import annotations

from collections import defaultdict

from poe2brain.discovery.generators.base import Candidate, Signals, feeders, link_edges
from poe2brain.discovery.generators.context import Context
from poe2brain.discovery.generators.signals import CHANCE_EDGE_TYPES, CHANCE_RE
from poe2brain.discovery.mig.graph import MigEdge


def _reductions(ctx: Context, node: str) -> list[tuple[str, float]]:
    """Per entity, the sum of its distinct `reduced maximum` edges on `node`."""
    out = []
    for eid in ctx.eids:
        edges = {
            p.edge.key: p.edge
            for p in ctx.writes[eid]
            if p.node == node and p.edge.bound == "reduced_maximum" and p.edge.gain is not None
        }
        if edges:
            out.append((eid, -sum(e.gain for e in edges.values())))
    return sorted(out, key=lambda x: (-x[1], x[0]))


def generate(ctx: Context, sig: Signals) -> list[Candidate]:
    out: list[Candidate] = []
    for eid in ctx.eids:
        s = sig(eid)
        if "linked_max" in s:
            node = s["linked_max"].dst
            reds = _reductions(ctx, node)
            reducers = tuple(r for r, _g in reds if r != eid)
            total = sum(g for _e, g in reds)
            reached = total >= 1.0
            reductions = list(
                {
                    p.edge.key: p.edge for r, _g in reds for p in ctx.writes[r] if p.node == node
                }.values()
            )
            out.append(
                Candidate(
                    "m5_zero_cap",
                    (eid,),
                    (4.0 if reached else 1.5) + sig.lev(eid),
                    tags=sig.tags((eid,)) | {"M5.zero_cap_boundary"},
                    edges=[
                        s["linked_max"],
                        *(s[k] for k in ("at_max", "self_damage") if k in s),
                        *reductions,
                    ],
                    required_support=reducers,
                    growth="resource_free" if reached else "polynomial",
                    loop_gain=round(total, 4),
                    uncertainty=[] if reached else ["summed reductions stay below 100%"],
                )
            )
            for other in ctx.eids:
                if other != eid and ctx.link_weight(eid, other) > 0 and "self_damage" in s:
                    core = (eid, other)
                    out.append(
                        Candidate(
                            "m5_zero_cap",
                            core,
                            (3.0 if reached else 1.0)
                            + ctx.link_weight(eid, other)
                            + sig.lev(eid)
                            + sig.lev(other),
                            tags=sig.tags(core)
                            | {"M5.zero_cap_boundary", "M3.self_damage_trigger_loop"},
                            # zero-cap prerequisites (linked maximum + reductions) explain the pair
                            edges=[
                                s["linked_max"],
                                s["self_damage"],
                                *link_edges(ctx, eid, other),
                                *reductions,
                            ],
                            required_support=tuple(r for r in reducers if r != other),
                            growth="resource_free" if reached else "polynomial",
                            loop_gain=round(total, 4),
                            uncertainty=[] if reached else ["summed reductions stay below 100%"],
                        )
                    )
        if "gate_bypass" in s:
            gated = s["gate_bypass"].dst
            for prod in ctx.eids:
                if prod == eid or not any(p.node == gated for p in ctx.writes[prod]):
                    continue
                core = (eid, prod)
                out.append(
                    Candidate(
                        "m5_gate_bypass",
                        core,
                        3.0 + sig.lev(eid) + sig.lev(prod) + ctx.link_weight(prod, eid),
                        tags=sig.tags(core) | {"M5.resource_gate_bypass_window"},
                        edges=[
                            s["gate_bypass"],
                            *link_edges(ctx, prod, eid),
                            *link_edges(ctx, eid, prod),
                        ],
                        growth="resource_free",
                    )
                )
            out.append(
                Candidate(
                    "m5_gate_bypass",
                    (eid,),
                    2.0 + sig.lev(eid),
                    tags=sig.tags((eid,)) | {"M5.resource_gate_bypass_window"},
                    edges=[s["gate_bypass"]],
                    support=feeders(ctx, (eid,)),
                    growth="resource_free",
                )
            )
        for k in ("curse_count_scaler", "percent_max_life_debuff", "unbounded"):
            if k in s:
                out.append(
                    Candidate(
                        "m5_numeric",
                        (eid,),
                        1.0 + sig.lev(eid),
                        tags=sig.tags((eid,)),
                        edges=[s[k], *(s[x] for x in sorted(s) if x != k)][:4],
                        support=feeders(ctx, (eid,)),
                    )
                )
    by_node: dict[str, dict[str, MigEdge]] = defaultdict(dict)
    for eid in ctx.eids:
        if "chance" not in sig(eid):
            continue
        # group by the quantity of each chance-bearing edge, not every write of the entity
        for p in ctx.writes[eid]:
            if p.edge.type in CHANCE_EDGE_TYPES and any(
                CHANCE_RE.search(ln) for ln in p.edge.evidence
            ):
                by_node[p.node].setdefault(eid, p.edge)
    for node, chance_edges in by_node.items():
        holders = sorted(chance_edges)
        if len(holders) < 2:
            continue
        partners = [
            r
            for r in ctx.eids
            if r not in holders and any(p.node == node for p in (*ctx.reads[r], *ctx.writes[r]))
        ]
        for r in sorted(partners, key=lambda e: (-sig.lev(e), e))[:3] or [None]:
            core = (r,) if r else tuple(holders[:1])
            out.append(
                Candidate(
                    "m5_chance_sum",
                    core,
                    1.5
                    + sum(sig.lev(h) for h in holders) / len(holders)
                    + (sig.lev(r) if r else 0),
                    tags=sig.tags(core) | {"M5.chance_sum_to_certainty"},
                    edges=[chance_edges[h] for h in holders],
                    support=holders,
                )
            )
    return out
