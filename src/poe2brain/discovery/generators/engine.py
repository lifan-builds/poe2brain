# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Layer 2 orchestration: run M1-M5 generators over a snapshot MIG and rank Top-K hypotheses."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from poe2brain.discovery.generators import (
    m1_leakage,
    m2_cross_set,
    m3_cycles,
    m4_unmodeled,
    m5_rule_override,
)
from poe2brain.discovery.generators.base import Candidate, Signals, feeders, render_chain
from poe2brain.discovery.generators.context import build_context
from poe2brain.discovery.generators.legality import Legality
from poe2brain.discovery.mig.build import build_mig

GENERATORS = (
    ("m3_cycles", m3_cycles.generate),
    ("m4_unmodeled", m4_unmodeled.generate),
    ("m1_leakage", m1_leakage.generate),
    ("m2_cross_set", m2_cross_set.generate),
    ("m5_rule_override", m5_rule_override.generate),
)
ENGINE_NAME = "poe2brain.discovery.generators"
MAX_CORE_REPEATS = 4


def _penalize_lookalikes(ctx, cands: list[Candidate]) -> None:
    for c in cands:
        if any(ctx.lookalike(a, b) for i, a in enumerate(c.core) for b in c.core[i + 1 :]):
            c.score *= 0.5


def _merge(cands: list[Candidate], legality: Legality) -> list[Candidate]:
    by_core: dict[frozenset[str], Candidate] = {}
    for c in cands:
        key = frozenset(c.core)
        prev = by_core.get(key)
        if prev is None:
            by_core[key] = c
            continue
        best, other = (c, prev) if c.score > prev.score else (prev, c)
        if other.required_support:
            required = tuple(dict.fromkeys((*best.required_support, *other.required_support)))
            if best.required_support and not legality.allows((*best.core, *required)):
                by_core[key] = best
                continue
            best.required_support = required
        best.score += 0.25 * other.score
        best.tags |= other.tags
        best.edges += other.edges
        best.support = list(dict.fromkeys([*best.support, *other.support]))
        best.uncertainty = list(dict.fromkeys([*best.uncertainty, *other.uncertainty]))
        best.generator = "+".join(sorted({*best.generator.split("+"), *other.generator.split("+")}))
        by_core[key] = best
    return list(by_core.values())


def _rank(cands: list[Candidate], top_k: int) -> list[Candidate]:
    ordered = sorted(cands, key=lambda c: (-c.score, sorted(c.core)))
    picked: list[Candidate] = []
    uses: Counter[str] = Counter()
    deferred: list[Candidate] = []
    for c in ordered:
        if any(uses[e] >= MAX_CORE_REPEATS for e in c.core):
            deferred.append(c)
            continue
        picked.append(c)
        uses.update(c.core)
        if len(picked) >= top_k:
            return picked
    return (picked + deferred)[:top_k]


def discover(
    snapshot: dict,
    *,
    top_k: int | None = None,
    pob2_src: Path | None = None,
    use_pob2: bool = True,
    git_rev: str = "HEAD",
) -> dict:
    """Return a `discovery-hypotheses/1` document for one spoiler-free snapshot."""
    k = int(top_k or snapshot.get("task", {}).get("top_k") or 20)
    graph = build_mig(snapshot, pob2_src=pob2_src, use_pob2=use_pob2)
    ctx = build_context(snapshot, graph)
    sig = Signals(ctx)
    legality = Legality(snapshot)
    cands = [
        c
        for _name, gen in GENERATORS
        for c in gen(ctx, sig)
        if legality.allows((*c.core, *c.required_support), cross_set=c.generator == "m2_cross_set")
    ]
    _penalize_lookalikes(ctx, cands)
    hyps: list[dict] = []
    for c in _rank(_merge(cands, legality), k * 2):
        # Reducers may require one another (e.g. Quiver + Bow). Add optional feeders last.
        support = list(c.required_support)
        swap = "m2_cross_set" in c.generator.split("+")
        for s in dict.fromkeys([*c.support, *feeders(ctx, c.core, 6)]):
            if len(support) >= 8:
                break
            if s in c.core or s in support:
                continue
            if legality.allows((*c.core, *support, s), cross_set=swap):
                support.append(s)
        excluded = set(c.support).difference(c.core, support)
        c.edges = [e for e in c.edges if e.src not in excluded and e.dst not in excluded]
        chain = render_chain(ctx, c)
        if not chain:
            continue
        hyp = {
            "rank": len(hyps) + 1,
            "core_eids": sorted(c.core),
            "support_eids": support,
            "mechanism_tags": sorted(c.tags) or ["M0.structural_signal"],
            "growth_class": c.growth,
            "causal_chain": chain,
            "score": round(c.score, 4),
        }
        if c.uncertainty:
            hyp["uncertainty"] = c.uncertainty
        hyps.append(hyp)
        if len(hyps) >= k:
            break
    return {
        "schema_version": "discovery-hypotheses/1",
        "snapshot_id": snapshot.get("snapshot_id"),
        "engine": {
            "name": ENGINE_NAME,
            "git_rev": git_rev,
            "detector_set": [name for name, _gen in GENERATORS],
        },
        "frozen_sha256": None,
        "hypotheses": hyps,
    }
