# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from poe2brain.config import POE2_PATCH
from poe2brain.models.common import Poe2Model

POE2_STASH_REGEX_MAX_CHARS: int = 250
RegexDomain = Literal[
    "auto",
    "item",
    "equipment",
    "vendor",
    "waystone",
    "tablet",
    "relic",
    "expedition",
    "jewel",
    "flask",
    "charm",
    "gem",
    "stash",
]
RelicToolMode = Literal["plan", "pack", "inspect"]
TabletBudget = Literal["starter", "mid", "juice"]
TabletToolMode = Literal["plan", "inspect", "regex"]

MechanicVerifyStatus = Literal["verified", "conflict", "static_only"]
Pob2CalcStatus = Literal["modeled", "stale_until_pob2_1_0", "unmodeled"]


class MechanicVerificationItem(Poe2Model):
    slug: str
    title: str
    category: str | None = None
    status: MechanicVerifyStatus = "static_only"
    checks_passed: int = 0
    checks_failed: int = 0
    probes: list[str] = Field(default_factory=list)
    conflict_details: list[str] = Field(default_factory=list)
    pending_1_0_probes: list[str] = Field(default_factory=list)


class MechanicVerificationReport(Poe2Model):
    patch: str = POE2_PATCH
    topic: str | None = None
    pob2_available: bool = False
    checked_cards: int = 0
    verified_count: int = 0
    static_only_count: int = 0
    conflict_count: int = 0
    conflicts: list[MechanicVerificationItem] = Field(default_factory=list)
    cards: list[MechanicVerificationItem] = Field(default_factory=list)
    elapsed_ms: float = 0.0


class CompanionSummary(Poe2Model):
    id: str
    name: str
    monster_category: str
    is_tameable_beast: bool = False
    spectre_spirit: int | None = None
    companion_spirit_pct: float | None = None
    life_mult: float = 1.0
    damage_mult: float = 1.0
    attack_time: float = 1.5
    move_speed: int = 0
    resists: dict[str, int] = Field(default_factory=dict)
    spawn_locations: list[str] = Field(default_factory=list)
    monster_tags: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    source_ref: str = "PoB2 Data/Spectres.lua"


class CompanionSearchReport(Poe2Model):
    patch: str = POE2_PATCH
    query: str | None = None
    tameable_only: bool = False
    category: str | None = None
    total_catalog: int = 0
    total_tameable_beasts: int = 0
    matched_count: int = 0
    count: int = 0
    companions: list[CompanionSummary] = Field(default_factory=list)
    tame_beast_rule: str = (
        "Tame Beast captures Rare Beast-category monsters as a Reviving Companion "
        "(reserves % Spirit; default limit 1 Companion). Bind Spectre binds any "
        "non-unique Spectre-eligible monster for flat Spirit."
    )


class KnowledgeRecord(Poe2Model):
    id: str
    kind: str
    title: str
    summary: str
    category: str | None = None
    patch: str = POE2_PATCH
    score: float | None = None
    source_ref: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class MechanicFact(Poe2Model):
    slug: str
    title: str
    category: str | None = None
    poe1_trap: str
    poe2_live_rule: str
    formula_expr: str | None = None
    source_ref: str
    patch_verified: str = POE2_PATCH
    changed_in_patch: str | None = None
    prior_rule_0_5: str | None = None
    pob2_calc_status: Pob2CalcStatus | None = None
    preliminary: bool = False


class GemLevelSnapshot(Poe2Model):
    gem_level: int
    required_level: int | None = None
    req_str: int = 0
    req_dex: int = 0
    req_int: int = 0
    mana_cost: int | None = None
    spirit_cost: int | None = None
    crit_chance: float | None = None
    cooldown: float | None = None
    attack_damage_pct: float | None = None
    attack_speed_multiplier_pct: float | None = None
    damage_min: int | float | None = None
    damage_max: int | float | None = None
    damage_type: str | None = None
    stats: dict[str, int | float] = Field(default_factory=dict)


class GemSummary(Poe2Model):
    id: str
    name: str
    gem_kind: str
    support_tier: int | None = None
    uncut_gem_tier: int | None = None
    required_level: int | None = None
    req_str: int = 0
    req_dex: int = 0
    req_int: int = 0
    max_copies_per_char: int | None = None
    spirit_cost: int | None = None
    description: str | None = None
    tags: list[str] = Field(default_factory=list)
    stat_lines: list[str] = Field(default_factory=list)


class BaseItemSummary(Poe2Model):
    id: str
    name: str
    item_class: str
    poe2db_slug: str | None = None
    drop_level: int = 1
    max_prefixes: int = 3
    max_suffixes: int = 3
    tags: list[str] = Field(default_factory=list)
    implicits: list[str] = Field(default_factory=list)
    properties: dict[str, Any] = Field(default_factory=dict)
    is_live_poe2: bool = True


class UniqueSummary(Poe2Model):
    id: str
    name: str
    base_type: str
    item_class: str | None = None
    drop_source: str | None = None
    is_chanceable: bool | None = None
    implicits: list[str] = Field(default_factory=list)
    explicits: list[str] = Field(default_factory=list)
    price_exalted: float | None = None


class BossDropItem(Poe2Model):
    name: str
    base_type: str
    slot_category: str
    drop_source: str
    is_chanceable: bool = False
    special_condition: str | None = None
    key_mods: list[str] = Field(default_factory=list)


class BossDropTable(Poe2Model):
    boss_key: str
    name: str
    encounter: str
    mechanic: str
    entry_item: str
    drop_count: int = 0
    drops: list[BossDropItem] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class BossCatalogReport(Poe2Model):
    patch: str = POE2_PATCH
    query: str | None = None
    boss_count: int = 0
    bosses: list[BossDropTable] = Field(default_factory=list)


class AnointEmotionDetail(Poe2Model):
    position: int
    short_name: str
    liquid_name: str
    legacy_distilled_name: str
    price_exalted: float | None = None


class AnointMatch(Poe2Model):
    node_id: str
    notable_name: str
    emotions_short: list[str] = Field(default_factory=list)
    emotions_liquid: list[str] = Field(default_factory=list)
    emotions_legacy: list[str] = Field(default_factory=list)
    emotions_detail: list[AnointEmotionDetail] = Field(default_factory=list)
    stats: list[str] = Field(default_factory=list)
    total_cost_exalted: float | None = None
    total_cost_divine: float | None = None
    price_source: str = "offline"


class AnointLookupResult(Poe2Model):
    patch: str = POE2_PATCH
    mode: Literal["forward", "reverse"]
    query: str
    order_sensitive_note: str = (
        "PoE2 Instilling (Anointing) is ORDER-SENSITIVE: changing the order of the 3 "
        "Liquid Emotions changes the resulting Notable."
    )
    matches: list[AnointMatch] = Field(default_factory=list)
    other_permutations: list[AnointMatch] = Field(default_factory=list)
    offline_prices: bool = False


class CatalystEntry(Poe2Model):
    lever_id: str
    name: str
    target_slot: str
    is_refined_jewel_catalyst: bool = False
    mod_tags: list[str] = Field(default_factory=list)
    quality_cap_pct: int = 20
    quality_per_use: dict[str, int] = Field(default_factory=dict)
    description: str = ""


class CatalystCatalogReport(Poe2Model):
    patch: str = POE2_PATCH
    query: str | None = None
    target_filter: str = "all"
    total_catalysts: int = 0
    count: int = 0
    quality_cap_pct: int = 20
    usage_rules: list[str] = Field(default_factory=list)
    catalysts: list[CatalystEntry] = Field(default_factory=list)


class QuestRewardEntry(Poe2Model):
    quest_key: str
    act: int
    act_label: str
    area: str
    area_level: int
    source: str
    reward_kind: str
    stat_text: str
    options: list[str] = Field(default_factory=list)
    quest_points: int = 0
    categories: list[str] = Field(default_factory=list)


class QuestChecklistReport(Poe2Model):
    patch: str = POE2_PATCH
    act_filter: int | None = None
    kind_filter: str = "all"
    total_catalog_quests: int = 0
    count: int = 0
    total_spirit_bonus: int = 0
    total_weapon_set_skill_points: int = 0
    fixed_resist_bonuses: list[str] = Field(default_factory=list)
    choice_quests_count: int = 0
    quests: list[QuestRewardEntry] = Field(default_factory=list)


class MilestoneCheckpoint(Poe2Model):
    stage: str
    sub_stage: str
    area_level_range: str
    character_level_range: str
    elemental_res_target: str
    chaos_res_target: str
    life_target: str
    es_target: str
    phys_max_hit_target: str
    ele_max_hit_target: str
    spirit_target: str
    mitigation_targets: list[str] = Field(default_factory=list)
    movement_speed_target: str
    single_target_dps_target: str
    key_priorities: list[str] = Field(default_factory=list)


class MilestoneReport(Poe2Model):
    patch: str = POE2_PATCH
    stage_filter: str = "all"
    count: int = 0
    checkpoints: list[MilestoneCheckpoint] = Field(default_factory=list)
