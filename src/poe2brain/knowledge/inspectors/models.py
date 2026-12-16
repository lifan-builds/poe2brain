# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Inspection results shared by the knowledge service."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from poe2brain.knowledge.affinities import Affinity
from poe2brain.knowledge.meta import AscendancyInspection
from poe2brain.knowledge.patch_deltas import Patch10Delta
from poe2brain.models.common import Poe2Model
from poe2brain.models.knowledge import BaseItemSummary, GemLevelSnapshot, GemSummary, UniqueSummary


class GemInspection(GemSummary):
    color: str | None = None
    req_weights: dict[str, int] = Field(default_factory=dict)
    tier_variants: list[str] = Field(default_factory=list)
    quality_stats: list[str] = Field(default_factory=list)
    quality_20_effects: list[str] = Field(default_factory=list)
    alt_quality_stats: list[str] = Field(default_factory=list)
    cast_time: float | None = None
    crit_chance: float | None = None
    cooldown: float | None = None
    mana_cost_l1: int | None = None
    mana_cost_l20: int | None = None
    spirit_reservation_l1: int | None = None
    spirit_reservation_l20: int | None = None
    skill_types: list[str] = Field(default_factory=list)
    stat_sets: list[dict[str, Any]] = Field(default_factory=list)
    level_scaling: list[GemLevelSnapshot] = Field(default_factory=list)
    copy_limit_rule: str = ""
    spirit_energy_rule: str | None = None
    recommended_supports: list[str] = Field(default_factory=list)
    compatible_gems: list[str] = Field(default_factory=list)
    resolved_from: str | None = None
    warning: str | None = None
    obtainable: bool = True
    filtered_unobtainable: bool = False
    patch_1_0_delta: Patch10Delta | None = None


class TopAffixSummary(Poe2Model):
    mod_id: str
    mod_type: str
    family_id: str
    affix_side: str
    affix_name: str
    display_tier: int
    required_level: int
    weight: int
    stat_text: str


class BaseItemInspection(BaseItemSummary):
    found: bool = True
    ilvl: int = 82
    is_poe1_base_trap: bool = False
    is_stale_prefix_trap: bool = False
    warning: str | None = None
    suggested_bases: list[str] = Field(default_factory=list)
    matching_bases: list[str] = Field(default_factory=list)
    top_prefixes: list[TopAffixSummary] = Field(default_factory=list)
    top_suffixes: list[TopAffixSummary] = Field(default_factory=list)
    patch_1_0_delta: Patch10Delta | None = None


class UniqueInspection(UniqueSummary):
    affinities: list[Affinity] = Field(default_factory=list)
    base_type: str | None = None
    slot_category: str | None = None
    req_level: int | None = None
    is_live_poe2: bool | None = None
    has_variants: bool | None = None
    patch_1_0_delta: Patch10Delta | None = None


class AugmentSummary(Poe2Model):
    id: str
    name: str
    augment_type: str
    required_level: int = 1
    limit_count: int | None = None
    limit_id: str | None = None
    is_ancient_augment: bool = False
    is_socket_bound: bool = False
    can_overwrite_in_socket: bool = True
    socket_rules: dict[str, bool] = Field(default_factory=dict)
    slot_effects: dict[str, list[str]] = Field(default_factory=dict)
    shaman_bonded_effects: dict[str, list[str]] = Field(default_factory=dict)
    description: str = ""
    is_live_poe2: bool = True
    patch_1_0_delta: Patch10Delta | None = None


class RuneforgeRecipeSummary(Poe2Model):
    recipe_id: str
    category: str
    output_item: str
    source_base: str | None = None
    rune_sequence_ids: list[int] = Field(default_factory=list)
    result_implicits: list[str] = Field(default_factory=list)
    result_properties: dict[str, Any] = Field(default_factory=dict)


class AscendancyInspectionWithDeltas(AscendancyInspection):
    patch_1_0_delta: Patch10Delta | None = None
    patch_1_0_deltas: list[Patch10Delta] = Field(default_factory=list)
