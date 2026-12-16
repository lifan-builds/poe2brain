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
    for (a, b), lks in ctx.links.items():
        ma, mb = _m4(sig, a), _m4(sig, b)
        if not (ma or mb):
            continue
        gain = 1.0
        for e in link_edges(ctx, a, b):
            if e.gain and e.gain > 1:
                gain *= e.gain
        core = tuple(sorted((a, b)))
        score = (
            1.0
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
                + link_edges(ctx, a, b)
                + link_edges(ctx, b, a),
                loop_gain=gain if gain > 1 else None,
            )
        )
        for c in ctx.eids:
            if c in (a, b) or (b, c) not in ctx.links or not _m4(sig, c):
                continue
            path = (a, b, c)
            out.append(
                Candidate(
                    "m4_unmodeled",
                    tuple(sorted(path)),
                    0.8 * (score + ctx.link_weight(b, c) + 0.7 * sig.lev(c)),
                    tags=sig.tags(path),
                    edges=link_edges(ctx, a, b) + link_edges(ctx, b, c),
                )
            )
    return out
