# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Candidate hypotheses and shared chain / feeder helpers for the M1-M5 generators."""

from __future__ import annotations

from dataclasses import dataclass, field

from poe2brain.discovery.generators.context import Context, chain_edge
from poe2brain.discovery.generators.signals import entity_signals, leverage, tags_for
from poe2brain.discovery.mig.graph import MigEdge


@dataclass
class Candidate:
    generator: str
    core: tuple[str, ...]
    score: float
    tags: set[str] = field(default_factory=set)
    edges: list[MigEdge] = field(default_factory=list)
    support: list[str] = field(default_factory=list)
    growth: str = "polynomial"
    loop_gain: float | None = None
    uncertainty: list[str] = field(default_factory=list)
    required_support: tuple[str, ...] = ()


class Signals:
    """Lazy per-entity signal cache."""

    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx
        self._cache: dict[str, dict[str, MigEdge]] = {}

    def __call__(self, eid: str) -> dict[str, MigEdge]:
        if eid not in self._cache:
            self._cache[eid] = entity_signals(self.ctx, eid)
        return self._cache[eid]

    def lev(self, eid: str) -> float:
        return leverage(self(eid))

    def tags(self, eids: tuple[str, ...] | list[str]) -> set[str]:
        return set(tags_for({s for e in eids for s in self(e)}))


def feeders(ctx: Context, core: tuple[str, ...], k: int = 4) -> list[str]:
    """Non-core entities linked into the core (amplifiers, enablers, co-triggered effects).

    Directed flow and direct links rank before co-listener links. Look-alikes of a core member
    are skipped (alternatives, not parts of the same composition); look-alikes of an already
    picked feeder rank after every distinct role.
    """
    score: dict[str, float] = {}
    for b in core:
        for a in ctx.incoming[b]:
            if a in core:
                continue
            for lk in ctx.links[a, b]:
                score[a] = score.get(a, 0.0) + (lk.weight if lk.kind != "co" else 0.25 * lk.weight)
    out: list[str] = []
    alternates: list[str] = []
    for e, _ in sorted(score.items(), key=lambda x: (-x[1], x[0])):
        if any(ctx.lookalike(e, c) for c in core):
            continue
        # one representative per role first; look-alikes of picked feeders fill remaining slots
        (alternates if any(ctx.lookalike(e, c) for c in out) else out).append(e)
        if len(out) >= k:
            break
    return [*out, *alternates][:k]


def link_edges(ctx: Context, a: str, b: str) -> list[MigEdge]:
    """Distinct causal edges behind all links from `a` to `b` (each `MigEdge.key` once)."""
    edges = {e.key: e for lk in ctx.links.get((a, b), []) for e in lk.edges}
    return list(edges.values())


def render_chain(ctx: Context, cand: Candidate, limit: int = 10) -> list[dict]:
    """Chain edges keyed by `(type, src, dst)`; parallel graph edges merge their evidence."""
    by_key: dict[tuple[str, str, str], dict] = {}
    for e in cand.edges:
        owner = next((x for x in (e.src, e.dst) if x in cand.core), None)
        ce = chain_edge(e, ctx, owner)
        if ce is None:
            continue
        key = (ce["type"], ce["src"], ce["dst"])
        prev = by_key.get(key)
        if prev is not None:
            prev["evidence_lines"] = list(
                dict.fromkeys([*prev["evidence_lines"], *ce["evidence_lines"]])
            )
        elif len(by_key) < limit:
            by_key[key] = ce
    return list(by_key.values())
