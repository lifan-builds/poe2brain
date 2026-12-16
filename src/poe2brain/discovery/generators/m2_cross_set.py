# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""M2: cross-system compositions and weapon-set snapshot asymmetry.

1. Two- and three-entity compositions: entity A writes a quantity entity B reads (trigger,
   ailment, conversion, resource or limit-bypass layers), ranked by link specificity (IDF of the
   shared quantity) and both entities' anomaly weight.
2. Snapshot asymmetry: a scaler that reads a live quantity (`per X`) composed with a modifier of
   that quantity, where persistent/totem/duration skills keep the modifiers of the weapon set they
   were used from while the quantity is re-read live.
"""

from __future__ import annotations

from poe2brain.discovery.generators.base import Candidate, Signals, link_edges
from poe2brain.discovery.generators.context import Context


def _pair_strength(ctx: Context, a: str, b: str) -> float:
    return ctx.link_weight(a, b) + ctx.link_weight(b, a)


def generate(ctx: Context, sig: Signals, top_pairs: int = 60) -> list[Candidate]:
    out: list[Candidate] = []
    pairs: dict[tuple[str, str], float] = {}
    for a, b in ctx.links:
        key = (a, b) if a < b else (b, a)
        if key in pairs:
            continue
        strength = _pair_strength(ctx, *key)
        if strength <= 0:
            continue
        pairs[key] = strength + 0.8 * (sig.lev(key[0]) + sig.lev(key[1]))
    ranked = sorted(pairs.items(), key=lambda x: (-x[1], x[0]))[:top_pairs]
    for (a, b), score in ranked:
        out.append(
            Candidate(
                "m2_compose",
                (a, b),
                score,
                tags=sig.tags((a, b)),
                edges=[*link_edges(ctx, a, b), *link_edges(ctx, b, a)],
            )
        )
    for (a, b), base in ranked[: top_pairs // 3]:
        best: tuple[float, str] | None = None
        for c in ctx.eids:
            if c in (a, b):
                continue
            s = max(_pair_strength(ctx, a, c), _pair_strength(ctx, b, c))
            if s > 0 and (best is None or s + 0.8 * sig.lev(c) > best[0]):
                best = (s + 0.8 * sig.lev(c), c)
        if best is None:
            continue
        c = best[1]
        core = (a, b, c)
        edges = [e for x in core for y in core if x != y for e in link_edges(ctx, x, y)]
        out.append(
            Candidate("m2_compose", core, 0.75 * (base + best[0]), tags=sig.tags(core), edges=edges)
        )
    # weapon-set snapshot asymmetry
    holders = [e for e in ctx.eids if "keeps_modifiers" in sig(e)]
    for scaler in holders:
        if "per_resource" not in sig(scaler) and "cost_convert" not in sig(scaler):
            continue
        for mod in ctx.eids:
            if mod == scaler or _pair_strength(ctx, scaler, mod) <= 0:
                continue
            core = (scaler, mod)
            out.append(
                Candidate(
                    "m2_cross_set",
                    core,
                    2.0 + _pair_strength(ctx, scaler, mod) + sig.lev(scaler) + sig.lev(mod),
                    tags=sig.tags(core) | {"M2.cross_set_snapshot"},
                    edges=[
                        sig(scaler)["keeps_modifiers"],
                        *link_edges(ctx, mod, scaler),
                        *link_edges(ctx, scaler, mod),
                    ],
                    support=[h for h in holders if h not in core][:4],
                    growth="unbounded_counter",
                )
            )
    return out
