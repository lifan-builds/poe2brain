# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""M3: resource / event feedback cycles with a `loop_gain >= 1` structural gate.

Directed entity links (A writes a quantity B reads) are enumerated into simple cycles of length
2-4. Self-loops are pruned (an entity feeding itself is its intended design), as are links
through quantities an entity unconditionally `cannot` produce (`never_ignite`-style pruner,
applied in `build_context`). Loop gain is the product of the extracted edge gains; a cycle whose
gains are all known and multiply below 1 is demoted to `polynomial` growth.
"""

from __future__ import annotations

import math

from poe2brain.discovery.generators.base import Candidate, Signals, link_edges
from poe2brain.discovery.generators.context import Context

MAX_LEN = 4
_COUNTER_NODES = ("copies", "per_stack", "per_pierce", "minion", "corpse", "remnant", "energy")


def _gain(ctx: Context, cycle: tuple[str, ...]) -> tuple[float | None, bool]:
    prod, known = 1.0, True
    for a, b in zip(cycle, (*cycle[1:], cycle[0]), strict=True):
        gains = [e.gain for e in link_edges(ctx, a, b) if e.gain is not None and e.gain > 0]
        if gains:
            prod *= max(gains)
        else:
            known = False
    return (prod if known else None), known


def _flow(ctx: Context, a: str, b: str) -> list:
    return [lk for lk in ctx.links.get((a, b), []) if lk.kind != "co"]


def _cycles(ctx: Context, min_weight: float) -> list[tuple[str, ...]]:
    adj: dict[str, list[str]] = {}
    for a, b in ctx.links:
        if sum(lk.weight for lk in _flow(ctx, a, b)) >= min_weight:
            adj.setdefault(a, []).append(b)
    out: list[tuple[str, ...]] = []
    for start in sorted(adj):
        stack = [(start, (start,))]
        while stack:
            node, path = stack.pop()
            for nxt in adj.get(node, []):
                if nxt == start and len(path) >= 2:
                    out.append(path)
                elif nxt > start and nxt not in path and len(path) < MAX_LEN:
                    stack.append((nxt, (*path, nxt)))
    return out


def generate(ctx: Context, sig: Signals, min_weight: float = 0.6) -> list[Candidate]:
    out: list[Candidate] = []
    for cyc in _cycles(ctx, min_weight):
        gain, known = _gain(ctx, cyc)
        hops = list(zip(cyc, (*cyc[1:], cyc[0]), strict=True))
        nodes = {lk.node for a, b in hops for lk in _flow(ctx, a, b)}
        if len(nodes) < 2:
            continue  # one shared quantity read and written by look-alike entities, not a loop
        strength = sum(
            ctx.link_weight(a, b) for a, b in zip(cyc, (*cyc[1:], cyc[0]), strict=True)
        ) / len(cyc)
        if known and gain is not None and gain < 1.0:
            growth, gate = "polynomial", 0.5
        elif any(c in n for n in nodes for c in _COUNTER_NODES):
            growth, gate = "unbounded_counter", 1.0
        else:
            growth, gate = "geometric_per_cycle", 1.0
        edges = [
            e for a, b in zip(cyc, (*cyc[1:], cyc[0]), strict=True) for e in link_edges(ctx, a, b)
        ]
        score = gate * (2.0 + strength + sum(sig.lev(e) for e in cyc) / math.sqrt(len(cyc)))
        out.append(
            Candidate(
                "m3_cycles",
                tuple(cyc),
                score,
                tags=sig.tags(cyc)
                | {
                    "M3.unbounded_stack"
                    if growth == "unbounded_counter"
                    else "M3.stored_damage_feedback"
                },
                edges=edges,
                growth=growth,
                loop_gain=gain,
                uncertainty=[] if known else ["loop gain not fully extractable from text"],
            )
        )
    return out
