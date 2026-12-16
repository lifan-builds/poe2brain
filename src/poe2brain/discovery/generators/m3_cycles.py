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
from collections import deque

from poe2brain.discovery.generators.base import Candidate, Signals, link_edges
from poe2brain.discovery.generators.context import Context

MAX_LEN = 4
# Allow the complete first two expansions (1 + 8 + 8*7 paths) and the
# strongest four-entity paths even when every neighbor list is full.
MAX_EXPANSIONS = 96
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


def _cycles(ctx: Context, min_weight: float) -> list[tuple[str, ...]]:
    adj = ctx.strong_neighbors(min_weight)
    out: list[tuple[str, ...]] = []
    for start in sorted(adj):
        # Breadth first so longer paths cannot exhaust the budget before short loops.
        queue = deque([(start,)])
        for _ in range(MAX_EXPANSIONS):
            if not queue:
                break
            path = queue.popleft()
            neighbors = adj.get(path[-1], ())
            if len(path) >= 2 and start in neighbors:
                out.append(path)
            if len(path) < MAX_LEN:
                queue.extend((*path, nxt) for nxt in neighbors if nxt > start and nxt not in path)
    return out


def generate(ctx: Context, sig: Signals, min_weight: float = 0.6) -> list[Candidate]:
    out: list[Candidate] = []
    for cyc in _cycles(ctx, min_weight):
        hops = list(zip(cyc, (*cyc[1:], cyc[0]), strict=True))
        nodes = {
            lk.node.removeprefix("ev:").removeprefix("res:")
            for a, b in hops
            for lk in ctx.links[a, b]
            if lk.directed
        }
        if len(nodes) < 2:
            continue  # one shared quantity read and written by look-alike entities, not a loop
        gain, known = _gain(ctx, cyc)
        strength = sum(ctx.link_weight(a, b) for a, b in hops) / len(cyc)
        if known and gain is not None and gain < 1.0:
            growth, gate = "polynomial", 0.5
        elif any(c in n for n in nodes for c in _COUNTER_NODES):
            growth, gate = "unbounded_counter", 1.0
        else:
            growth, gate = "geometric_per_cycle", 1.0
        edges = [e for a, b in hops for e in link_edges(ctx, a, b)]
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
