# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Restrict the shared crafting catalog to valid client filter tokens."""

from dataclasses import replace

from poe2brain.filters.grammar import FilterGamedataIndex
from poe2brain.knowledge.crafting_bases import CraftGroup
from poe2brain.knowledge.semantics import game_semantics


def crafting_groups(
    index: FilterGamedataIndex, *, include: tuple[str, ...] = ()
) -> list[CraftGroup]:
    live = index.live_poe2_basetypes - index.dormant_or_removed_basetypes
    catalog = game_semantics()
    extra = [base for name in include if (base := catalog.base(name)) and base.craftable]
    groups = []
    for group in catalog.crafting_groups:
        names = set(group.bases)
        names.update(base.name for base in extra if base.slug == group.slug)
        if bases := sorted(live & names):
            groups.append(replace(group, bases=tuple(bases)))
    return groups
