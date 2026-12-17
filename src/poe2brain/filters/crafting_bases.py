# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Restrict the shared crafting catalog to valid client filter tokens."""

from dataclasses import replace

from poe2brain.filters.grammar import FilterGamedataIndex
from poe2brain.knowledge.crafting_bases import CraftGroup
from poe2brain.knowledge.semantics import game_semantics


def crafting_groups(index: FilterGamedataIndex) -> list[CraftGroup]:
    live = index.live_poe2_basetypes - index.dormant_or_removed_basetypes
    return [
        replace(group, bases=bases)
        for group in game_semantics().crafting_groups
        if (bases := tuple(name for name in group.bases if name in live))
    ]
