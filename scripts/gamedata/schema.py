# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""SQLite + FTS5 schema definition for `data/poe2.sqlite`."""

from __future__ import annotations

import sqlite3

SCHEMA_DDL = """
PRAGMA journal_mode = OFF;
PRAGMA synchronous = OFF;

CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE keywords (
    id TEXT PRIMARY KEY,
    term TEXT NOT NULL,
    definition_clean TEXT NOT NULL,
    definition_raw TEXT NOT NULL,
    category TEXT NOT NULL
);

CREATE TABLE mechanics_facts (
    slug TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    tags_json TEXT NOT NULL,
    poe1_or_stale_trap TEXT NOT NULL,
    poe2_live_rule TEXT NOT NULL,
    formula_expr TEXT,
    source_ref TEXT NOT NULL,
    patch_verified TEXT NOT NULL,
    changed_in_patch TEXT,
    prior_rule_0_5 TEXT,
    pob2_calc_status TEXT,
    preliminary INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE gems (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    gem_kind TEXT NOT NULL,
    color TEXT,
    support_tier INTEGER,
    uncut_gem_tier INTEGER,
    required_level INTEGER,
    req_str INTEGER NOT NULL DEFAULT 0,
    req_dex INTEGER NOT NULL DEFAULT 0,
    req_int INTEGER NOT NULL DEFAULT 0,
    max_copies_per_char INTEGER,
    tags_json TEXT NOT NULL,
    req_weights_json TEXT NOT NULL,
    recommended_supports_json TEXT NOT NULL,
    description TEXT,
    quality_stats_json TEXT NOT NULL,
    alt_quality_stats_json TEXT NOT NULL,
    is_live_poe2 INTEGER NOT NULL,
    dds_file TEXT,
    art_leaf TEXT,
    alias_ids_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX idx_gems_dds ON gems(lower(dds_file));

CREATE TABLE uniques (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    base_type TEXT NOT NULL,
    slot_category TEXT NOT NULL,
    req_level INTEGER,
    implicits_json TEXT NOT NULL,
    explicits_json TEXT NOT NULL,
    is_live_poe2 INTEGER NOT NULL,
    dds_file TEXT,
    art_leaf TEXT,
    drop_source TEXT,
    has_variants INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_uniques_dds ON uniques(lower(dds_file));
CREATE INDEX idx_uniques_leaf ON uniques(lower(art_leaf));

CREATE TABLE base_items (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    item_class TEXT NOT NULL,
    poe2db_slug TEXT,
    drop_level INTEGER NOT NULL,
    max_prefixes INTEGER NOT NULL,
    max_suffixes INTEGER NOT NULL,
    tags_json TEXT NOT NULL,
    implicits_json TEXT NOT NULL,
    properties_json TEXT NOT NULL,
    is_live_poe2 INTEGER NOT NULL
);

CREATE TABLE augments (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    augment_type TEXT NOT NULL,
    required_level INTEGER NOT NULL,
    limit_count INTEGER,
    limit_id TEXT,
    is_ancient_augment INTEGER NOT NULL DEFAULT 0,
    is_socket_bound INTEGER NOT NULL,
    socket_rules_json TEXT NOT NULL DEFAULT '{}',
    slot_effects_json TEXT NOT NULL,
    bonded_effects_json TEXT NOT NULL,
    description TEXT NOT NULL,
    is_live_poe2 INTEGER NOT NULL,
    dds_file TEXT,
    art_leaf TEXT
);
CREATE INDEX idx_augments_dds ON augments(lower(dds_file));

CREATE TABLE mod_tiers (
    row_id TEXT PRIMARY KEY,
    base_group_slug TEXT NOT NULL,
    source_pool TEXT NOT NULL,
    mod_id TEXT NOT NULL,
    mod_type TEXT NOT NULL,
    family_id TEXT NOT NULL,
    families_json TEXT NOT NULL,
    affix_side TEXT NOT NULL,
    affix_name TEXT NOT NULL,
    internal_rank_asc INTEGER NOT NULL,
    display_tier INTEGER NOT NULL,
    required_level INTEGER NOT NULL,
    weight INTEGER NOT NULL,
    weight_confidence TEXT NOT NULL,
    boss_tag TEXT,
    currency_name TEXT,
    is_alloy INTEGER NOT NULL DEFAULT 0,
    removes_mod INTEGER NOT NULL DEFAULT 0,
    adds_tags_json TEXT NOT NULL,
    spawn_weights_json TEXT NOT NULL,
    mod_tags_json TEXT NOT NULL,
    stats_json TEXT NOT NULL,
    stat_text TEXT NOT NULL
);
CREATE INDEX idx_mod_tiers_slug_pool_side
    ON mod_tiers(base_group_slug, source_pool, affix_side);
CREATE INDEX idx_mod_tiers_mod_id ON mod_tiers(mod_id);
CREATE INDEX idx_mod_tiers_type ON mod_tiers(base_group_slug, mod_type);
CREATE INDEX idx_mod_tiers_family ON mod_tiers(base_group_slug, family_id);

CREATE TABLE crafting_levers (
    lever_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    metadata_id TEXT,
    category TEXT NOT NULL,
    is_active_drop_in_patch INTEGER NOT NULL,
    applies_to_rarities TEXT NOT NULL,
    target_classes_json TEXT NOT NULL,
    max_item_level INTEGER,
    min_mod_level_floor INTEGER,
    omen_side_constraint TEXT,
    omen_boss_constraint TEXT,
    forced_mods_json TEXT NOT NULL,
    description TEXT NOT NULL
);

CREATE TABLE runeforge_recipes (
    recipe_id TEXT PRIMARY KEY,
    inputs_json TEXT NOT NULL,
    output_item TEXT NOT NULL,
    category TEXT NOT NULL
);

CREATE TABLE zh_build_names (
    category TEXT NOT NULL,
    en_name TEXT NOT NULL,
    zh_name TEXT NOT NULL,
    PRIMARY KEY (category, en_name)
);

CREATE TABLE entity_names (
    category TEXT NOT NULL,
    en_name TEXT NOT NULL,
    locale TEXT NOT NULL,
    zh_name TEXT NOT NULL,
    PRIMARY KEY (category, en_name, locale, zh_name)
);
CREATE INDEX idx_entity_names_zh ON entity_names(zh_name);
CREATE INDEX idx_entity_names_en ON entity_names(lower(en_name));

CREATE TABLE zh_item_modifiers (
    zh_template TEXT PRIMARY KEY,
    en_template TEXT NOT NULL
);

CREATE TABLE skill_mechanics (
    skill_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    cast_time REAL,
    crit_chance REAL,
    spirit_res_l1 INTEGER,
    spirit_res_l20 INTEGER,
    mana_cost_l1 INTEGER,
    mana_cost_l20 INTEGER,
    cooldown REAL,
    skill_types_json TEXT NOT NULL,
    stat_sets_json TEXT NOT NULL,
    level_scaling_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX idx_skill_mechanics_name ON skill_mechanics(lower(name));

CREATE TABLE anoints (
    node_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    emotion_1 TEXT NOT NULL,
    emotion_2 TEXT NOT NULL,
    emotion_3 TEXT NOT NULL,
    recipe_key TEXT NOT NULL,
    stats_json TEXT NOT NULL
);
CREATE INDEX idx_anoints_name ON anoints(lower(name));
CREATE INDEX idx_anoints_recipe ON anoints(recipe_key);

CREATE TABLE granted_skills (
    skill_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    source TEXT NOT NULL,
    description TEXT NOT NULL,
    base_effectiveness REAL,
    base_multiplier_l20 REAL,
    cooldown REAL,
    constant_stats_json TEXT NOT NULL
);
CREATE INDEX idx_granted_skills_name ON granted_skills(lower(name));

CREATE TABLE spectres (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    monster_category TEXT NOT NULL,
    spectre_spirit INTEGER,
    companion_spirit_pct REAL,
    life_mult REAL NOT NULL,
    damage_mult REAL NOT NULL,
    attack_time REAL NOT NULL,
    move_speed INTEGER NOT NULL,
    resists_json TEXT NOT NULL,
    spawn_locations_json TEXT NOT NULL,
    monster_tags_json TEXT NOT NULL,
    skills_json TEXT NOT NULL
);

CREATE TABLE quest_rewards (
    quest_key TEXT PRIMARY KEY,
    act INTEGER NOT NULL,
    act_label TEXT NOT NULL,
    area TEXT NOT NULL,
    area_level INTEGER NOT NULL,
    source TEXT NOT NULL,
    reward_kind TEXT NOT NULL,
    stat_text TEXT NOT NULL,
    options_json TEXT NOT NULL,
    quest_points INTEGER NOT NULL
);

CREATE TABLE passive_tree_classes (
    class_index INTEGER PRIMARY KEY,
    class_id INTEGER NOT NULL,
    name TEXT NOT NULL UNIQUE,
    base_str INTEGER NOT NULL DEFAULT 7,
    base_dex INTEGER NOT NULL DEFAULT 7,
    base_int INTEGER NOT NULL DEFAULT 7,
    start_node_id INTEGER,
    ascendancies_json TEXT NOT NULL DEFAULT '[]',
    tree_version TEXT NOT NULL,
    tree_source TEXT NOT NULL
);

CREATE TABLE passive_nodes (
    node_id TEXT PRIMARY KEY,
    string_id TEXT,
    name TEXT NOT NULL,
    node_type TEXT NOT NULL,
    is_keystone INTEGER NOT NULL DEFAULT 0,
    is_notable INTEGER NOT NULL DEFAULT 0,
    is_ascendancy INTEGER NOT NULL DEFAULT 0,
    is_jewel_socket INTEGER NOT NULL DEFAULT 0,
    is_class_start INTEGER NOT NULL DEFAULT 0,
    class_name TEXT,
    ascendancy_name TEXT,
    group_id INTEGER,
    stats_json TEXT NOT NULL DEFAULT '[]',
    flavour_text TEXT,
    reminder_text_json TEXT NOT NULL DEFAULT '[]',
    recipe_json TEXT NOT NULL DEFAULT '[]',
    connections_json TEXT NOT NULL DEFAULT '[]',
    icon TEXT,
    tree_version TEXT NOT NULL,
    tree_source TEXT NOT NULL,
    is_free_allocate INTEGER NOT NULL DEFAULT 0,
    is_multiple_choice INTEGER NOT NULL DEFAULT 0,
    options_json TEXT NOT NULL DEFAULT '{}',
    unlock_constraint_json TEXT NOT NULL DEFAULT '{}',
    is_only_weapon_set INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_passive_nodes_name ON passive_nodes(lower(name));
CREATE INDEX idx_passive_nodes_type ON passive_nodes(node_type);
CREATE INDEX idx_passive_nodes_ascendancy ON passive_nodes(lower(ascendancy_name));
CREATE INDEX idx_passive_nodes_class ON passive_nodes(lower(class_name));

CREATE TABLE patch_1_0_deltas (
    id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,
    name TEXT NOT NULL,
    aliases_json TEXT NOT NULL DEFAULT '[]',
    change_type TEXT NOT NULL,
    renamed_from TEXT,
    summary TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '[]',
    pob2_0_5_status TEXT NOT NULL,
    source_section TEXT NOT NULL,
    source_url TEXT NOT NULL,
    patch TEXT NOT NULL DEFAULT '1.0.0'
);
CREATE INDEX idx_patch_1_0_deltas_type ON patch_1_0_deltas(entity_type);
CREATE INDEX idx_patch_1_0_deltas_name ON patch_1_0_deltas(lower(name));

CREATE VIRTUAL TABLE knowledge_fts USING fts5(
    doc_type,
    doc_id,
    title,
    category,
    body,
    tokenize = 'porter unicode61'
);

CREATE VIRTUAL TABLE knowledge_cjk_fts USING fts5(
    doc_type,
    doc_id,
    title,
    zh_names,
    category,
    tokenize = 'trigram'
);
"""


RPN_SUPPORT_TABLES_DDL = """
CREATE TABLE IF NOT EXISTS skill_effect_types (
    skill_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    is_support INTEGER NOT NULL DEFAULT 0,
    skill_types_json TEXT NOT NULL DEFAULT '[]',
    minion_skill_types_json TEXT NOT NULL DEFAULT '[]',
    require_skill_types_json TEXT NOT NULL DEFAULT '[]',
    exclude_skill_types_json TEXT NOT NULL DEFAULT '[]',
    add_skill_types_json TEXT NOT NULL DEFAULT '[]',
    cannot_be_supported INTEGER NOT NULL DEFAULT 0,
    ignore_minion_types INTEGER NOT NULL DEFAULT 0,
    support_gems_only INTEGER NOT NULL DEFAULT 0,
    is_trigger INTEGER NOT NULL DEFAULT 0,
    hide_from_sidebar INTEGER NOT NULL DEFAULT 0,
    has_stat_sets INTEGER NOT NULL DEFAULT 1,
    is_lineage INTEGER NOT NULL DEFAULT 0,
    is_legacy INTEGER NOT NULL DEFAULT 0,
    is_hidden INTEGER NOT NULL DEFAULT 0,
    from_item INTEGER NOT NULL DEFAULT 0,
    from_tree INTEGER NOT NULL DEFAULT 0,
    color INTEGER
);
CREATE INDEX IF NOT EXISTS idx_skill_effect_types_support
    ON skill_effect_types(is_support);
CREATE INDEX IF NOT EXISTS idx_skill_effect_types_name
    ON skill_effect_types(lower(name));

CREATE TABLE IF NOT EXISTS gem_granted_effects (
    gem_id TEXT NOT NULL,
    pob_gem_id TEXT NOT NULL,
    gem_name TEXT NOT NULL,
    effect_order INTEGER NOT NULL,
    skill_id TEXT NOT NULL,
    is_support_gem INTEGER NOT NULL DEFAULT 0,
    support_tier INTEGER,
    gem_families_json TEXT NOT NULL DEFAULT '[]',
    is_lineage INTEGER NOT NULL DEFAULT 0,
    is_kalguuran INTEGER NOT NULL DEFAULT 0,
    is_live_poe2 INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (gem_id, effect_order, skill_id)
);
CREATE INDEX IF NOT EXISTS idx_gem_granted_effects_name
    ON gem_granted_effects(lower(gem_name));
CREATE INDEX IF NOT EXISTS idx_gem_granted_effects_skill
    ON gem_granted_effects(skill_id);
CREATE INDEX IF NOT EXISTS idx_gem_granted_effects_support
    ON gem_granted_effects(is_support_gem, is_live_poe2);
"""


def ensure_rpn_support_tables(cur: sqlite3.Cursor) -> None:
    """Create `skill_effect_types` and `gem_granted_effects` tables/indexes if absent."""
    cur.executescript(RPN_SUPPORT_TABLES_DDL)


def init_schema(conn: sqlite3.Connection) -> sqlite3.Cursor:
    """Create all gamedata tables, indexes, and FTS5 virtual tables on `conn`."""
    cur = conn.cursor()
    cur.executescript(SCHEMA_DDL)
    ensure_rpn_support_tables(cur)
    return cur
