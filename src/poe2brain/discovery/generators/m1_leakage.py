# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""M1: attribution leakage and double-dip paths.

A secondary damage event (ailment detonation, overkill / on-kill splash, ground-surface ailment,
stored release) whose damage is attributed to, or modified by, a different modifier set than its
source is a leak. Modifier-rewrite entities ("also apply to you", "modified by your damage
modifiers", "attributed to", "in place of") and magnitude amplifiers are the supports.
"""

from __future__ import annotations

from poe2brain.discovery.generators.base import Candidate, Signals, feeders
from poe2brain.discovery.generators.context import Context

SECONDARY = frozenset({"detonates_ailment", "on_kill", "inherits", "releases", "compound"})
REWRITERS = frozenset({"rule_rewrite", "magnitude_amp", "per_stage"})


def generate(ctx: Context, sig: Signals) -> list[Candidate]:
    out: list[Candidate] = []
    rewriters = sorted(
        (e for e in ctx.eids if REWRITERS & sig(e).keys()), key=lambda e: (-sig.lev(e), e)
    )
    for eid in ctx.eids:
        sec = SECONDARY & sig(eid).keys()
        if not sec:
            continue
        core = (eid,)
        sup = [*feeders(ctx, core, 3), *(r for r in rewriters if r != eid)]
        sup = list(dict.fromkeys(sup))[:6]
        out.append(
            Candidate(
                "m1_leakage",
                core,
                1.5 + sig.lev(eid) + 0.3 * len(sup),
                tags=sig.tags(core) | {"M1.attribution_leakage"},
                edges=[sig(eid)[s] for s in sorted(sec)]
                + [sig(r)[s] for r in sup for s in sorted(REWRITERS & sig(r).keys())],
                support=sup,
            )
        )
    return out
