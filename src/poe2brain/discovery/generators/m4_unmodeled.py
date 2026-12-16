# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""M4: PoB2-unmodeled multiplier chains and attribution / inheritance products.

Product paths of length <= 3 through entities that carry an unmodeled factor: PoB2 ModCache /
parseMod nil text, unmapped stat ids, ground-surface hit inheritance, merged or spread projectile
multiplicity, ailment detonation, quality breakpoints. The estimated PoB2-sheet blind multiplier
is the product of extracted gains along the path.
"""

from __future__ import annotations

from poe2brain.discovery.generators.base import Candidate, Signals, link_edges
from poe2brain.discovery.generators.context import Context

MAX_CONTINUATIONS = 3
M4_SIGNALS = frozenset(
    {
        "pob2_nil",
        "pob2_partial",
        "inherits",
        "projectile_mult",
        "detonates_ailment",
        "spread_projectiles",
        "percent_max_life_debuff",
        "stores",
    }
)


def _m4(sig: Signals, eid: str) -> set[str]:
    return M4_SIGNALS & sig(eid).keys()


def generate(ctx: Context, sig: Signals) -> list[Candidate]:
    out: list[Candidate] = []
    adj = ctx.strong_neighbors()
    targets = {
        b: [c for c in neighbors if _m4(sig, c)][:MAX_CONTINUATIONS] for b, neighbors in adj.items()
    }
    for (a, b), lks in ctx.links.items():
        if b not in adj.get(a, ()):
            continue
        ma, mb = _m4(sig, a), _m4(sig, b)
        if not (ma or mb):
            continue
        gain = 1.0
        forward = link_edges(ctx, a, b)
        for e in forward:
            if e.gain and e.gain > 1:
                gain *= e.gain
        core = tuple(sorted((a, b)))
        # A scaler applied to the exact quantity the next entity reads is
        # stronger evidence for a product than two independently anomalous skills.
        scaling = sum(
            lk.weight
            for lk in lks
            if lk.kind == "flow" and lk.edges[0].type == "scales_per_stack_or_projectile"
        )
        score = (
            1.0
            + scaling
            + sum(lk.weight for lk in lks)
            + 0.6 * len(ma | mb)
            + 0.7 * (sig.lev(a) + sig.lev(b))
        )
        out.append(
            Candidate(
                "m4_unmodeled",
                core,
                score * (1.0 + 0.1 * min(gain, 10.0)),
                tags=sig.tags(core),
                edges=[sig(x)[s] for x in core for s in sorted(_m4(sig, x))]
                + forward
                + link_edges(ctx, b, a),
                loop_gain=gain if gain > 1 else None,
            )
        )
        for c in targets.get(b, ()):
            if c == a:
                continue
            path = (a, b, c)
            out.append(
                Candidate(
                    "m4_unmodeled",
                    tuple(sorted(path)),
                    0.8 * (score + ctx.link_weight(b, c) + 0.7 * sig.lev(c)),
                    tags=sig.tags(path),
                    edges=forward + link_edges(ctx, b, c),
                )
            )
    return out
