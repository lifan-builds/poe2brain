# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoE2 gem, base item, unique, augment, runeforge, and ascendancy inspectors."""

from __future__ import annotations

import itertools
import json
import math
import re
import sqlite3
from collections.abc import Sequence
from typing import Any

from pydantic import Field

from poe2brain.config import DEFAULT_LEAGUE, POE2_PATCH, get_pob2_paths
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.mechanics import (
    BASE_NOUN_SLUG_HINTS,
    FTS_STOPWORDS,
    GEM_GENERIC_TAGS,
    POE1_BASE_TRAP_MAP,
    ROMAN_SUFFIX_RE,
    STALE_BASE_PREFIX_RE,
    _clean_unique_lines,
    extract_query_tokens,
    sanitize_fts5_query,
)
from poe2brain.knowledge.meta import AscendancyInspection, MetaService
from poe2brain.knowledge.patch_deltas import (
    Patch10Delta,
    list_1_0_deltas_for_names,
    lookup_1_0_base_class_delta,
    lookup_1_0_delta,
)
from poe2brain.knowledge.zh_aliases import (
    contains_cjk,
    resolve_fuzzy_zh_candidates,
    translate_zh_query,
)
from poe2brain.models.common import Poe2Model
from poe2brain.models.knowledge import (
    AnointEmotionDetail,
    AnointLookupResult,
    AnointMatch,
    BaseItemSummary,
    BossCatalogReport,
    BossDropItem,
    BossDropTable,
    CatalystCatalogReport,
    CatalystEntry,
    CompanionSearchReport,
    CompanionSummary,
    GemLevelSnapshot,
    GemSummary,
    MilestoneCheckpoint,
    MilestoneReport,
    QuestChecklistReport,
    QuestRewardEntry,
    UniqueSummary,
)


def _compute_gem_stat_req(level_req: int | None, weight: int, *, is_support: bool = False) -> int:
    if is_support or weight <= 0 or level_req is None or level_req <= 0:
        return 0
    raw = (5.0 + (level_req - 3) * 1.7) * ((weight / 100.0) ** 0.9)
    req = int(math.floor(raw + 0.5)) + 4
    return 0 if req < 8 else req


_QUALITY_STAT_VAL_RE = re.compile(r"^([^:]+):\s*([+-]?\d+(?:\.\d+)?)\s+per\s+1%\s+quality$", re.I)


def _format_quality_effects(quality_stats: list[str], quality: int = 20) -> list[str]:
    if quality <= 0 or not quality_stats:
        return []
    out: list[str] = []
    for qs in quality_stats:
        m = _QUALITY_STAT_VAL_RE.match(qs.strip())
        if m:
            stat_key = m.group(1).strip()
            per_pct = float(m.group(2))
            total = per_pct * quality
            total_s = str(int(total)) if total.is_integer() else f"{total:.1f}"
            sign = "+" if total > 0 else ""
            out.append(f"{stat_key}: {sign}{total_s} (at +{quality}% quality)")
        else:
            out.append(qs)
    return out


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
    slot_category: str = ""
    req_level: int | None = None
    is_live_poe2: bool = True
    has_variants: bool = False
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


def inspect_ascendancy(
    meta_service: MetaService | None,
    name_or_class: str,
    *,
    db: GamedataDB | None = None,
) -> AscendancyInspectionWithDeltas:
    svc = meta_service if meta_service is not None else MetaService()
    res = svc.inspect_ascendancy(name_or_class)
    deltas = list_1_0_deltas_for_names(
        [a.name for a in res.ascendancies],
        entity_type="ascendancy",
        db=db,
    )
    primary_delta = (
        lookup_1_0_delta(res.primary.name, entity_type="ascendancy", db=db)
        if res.primary is not None
        else (deltas[0] if len(deltas) == 1 else None)
    )
    return AscendancyInspectionWithDeltas(
        **res.model_dump(),
        patch_1_0_delta=primary_delta,
        patch_1_0_deltas=deltas,
    )


def merge_gem_rows(
    db: GamedataDB,
    rows: list[sqlite3.Row],
    *,
    resolved_from: str | None = None,
    levels: Sequence[int] | None = None,
    quality: int = 20,
) -> GemInspection:
    non_unique = [
        r for r in rows if "Unique" not in str(r["id"]) and not str(r["id"]).endswith("SandPlayer")
    ]
    candidates = non_unique if non_unique else rows

    kind_priority = {
        "lineage_support": 5,
        "support": 4,
        "meta": 3,
        "spirit": 2,
        "active": 1,
    }

    def _row_rank(r: sqlite3.Row) -> tuple[int, int, int]:
        has_tags = 1 if str(r["tags_json"]) != "[]" else 0
        is_pob_id = 1 if "/Gems/" in str(r["id"]) else 0
        return (has_tags, kind_priority.get(str(r["gem_kind"]), 0), is_pob_id)

    primary = max(candidates, key=_row_rank)
    name = str(primary["name"])
    gem_kind = str(primary["gem_kind"])
    is_support_gem = gem_kind in ("support", "lineage_support")

    tags: list[str] = []
    req_weights: dict[str, int] = {}
    rec_support_ids: list[str] = []
    color: str | None = None
    row_keys = set(primary.keys())
    raw_support_tier: int | None = primary["support_tier"]
    uncut_gem_tier: int | None = (
        primary["uncut_gem_tier"] if "uncut_gem_tier" in row_keys else raw_support_tier
    )
    required_level: int | None = primary["required_level"] if "required_level" in row_keys else None
    req_str: int = int(primary["req_str"] or 0) if "req_str" in row_keys else 0
    req_dex: int = int(primary["req_dex"] or 0) if "req_dex" in row_keys else 0
    req_int: int = int(primary["req_int"] or 0) if "req_int" in row_keys else 0
    max_copies: int | None = primary["max_copies_per_char"]
    description: str | None = None
    quality_stats: list[str] = []
    alt_quality_stats: list[str] = []

    for r in candidates:
        for tg in json.loads(r["tags_json"]):
            if tg not in tags:
                tags.append(str(tg))
        rw = json.loads(r["req_weights_json"])
        if rw and not req_weights:
            req_weights = {str(k): int(v) for k, v in rw.items()}
        for sid in json.loads(r["recommended_supports_json"]):
            if sid not in rec_support_ids and "Unknown" not in str(sid):
                rec_support_ids.append(str(sid))
        if color is None and r["color"]:
            color = str(r["color"])
        if raw_support_tier is None and r["support_tier"] is not None:
            raw_support_tier = int(r["support_tier"])
        if (
            "uncut_gem_tier" in row_keys
            and uncut_gem_tier is None
            and r["uncut_gem_tier"] is not None
        ):
            uncut_gem_tier = int(r["uncut_gem_tier"])
        if (
            "required_level" in row_keys
            and required_level is None
            and r["required_level"] is not None
        ):
            required_level = int(r["required_level"])
        if max_copies is None and r["max_copies_per_char"] is not None:
            max_copies = int(r["max_copies_per_char"])
        if description is None and "description" in row_keys and r["description"]:
            description = str(r["description"])
        if "quality_stats_json" in row_keys and r["quality_stats_json"]:
            for qs in json.loads(r["quality_stats_json"]):
                if qs not in quality_stats:
                    quality_stats.append(str(qs))
        if "alt_quality_stats_json" in row_keys and r["alt_quality_stats_json"]:
            for aqs in json.loads(r["alt_quality_stats_json"]):
                if aqs not in alt_quality_stats:
                    alt_quality_stats.append(str(aqs))

    # Never label an active/spirit/meta gem with support_tier
    support_tier: int | None = raw_support_tier if is_support_gem else None
    if uncut_gem_tier is None and raw_support_tier is not None:
        uncut_gem_tier = raw_support_tier

    if gem_kind == "lineage_support":
        max_copies = 1

    # Discover tiered I/II/III family variants (deduplicated)
    base_stem = ROMAN_SUFFIX_RE.sub("", name)
    variant_rows = db.query_all(
        """
        SELECT DISTINCT name, COALESCE(support_tier, 0) AS st
        FROM gems
        WHERE is_live_poe2 = 1 AND (name = ? OR name LIKE ?)
        ORDER BY st ASC, name ASC
        """,
        (base_stem, f"{base_stem} %"),
    )
    tier_variants = list(
        dict.fromkeys(
            str(vr["name"])
            for vr in variant_rows
            if ROMAN_SUFFIX_RE.sub("", str(vr["name"])) == base_stem
        )
    )

    # Resolve recommended_supports metadata IDs -> live gem names
    has_alias_col = "alias_ids_json" in row_keys
    recommended_names: list[str] = []
    for sid in rec_support_ids:
        alt_sid = (
            sid.replace("/Gems/", "/Gem/") if "/Gems/" in sid else sid.replace("/Gem/", "/Gems/")
        )
        if has_alias_col:
            srow = db.query_one(
                "SELECT name FROM gems WHERE id = ? OR id = ? OR alias_ids_json LIKE ? LIMIT 1",
                (sid, alt_sid, f'%"{sid}"%'),
            )
        else:
            srow = db.query_one(
                "SELECT name FROM gems WHERE id = ? OR id = ? LIMIT 1",
                (sid, alt_sid),
            )
        if srow is not None:
            sname = str(srow["name"])
            if sname not in recommended_names:
                recommended_names.append(sname)

    # Tag-compatible gems (supports for active/spirit/meta; skills for supports)
    gameplay_tags = [t for t in tags if t not in GEM_GENERIC_TAGS]
    compatible_gems: list[str] = []
    if gem_kind in ("support", "lineage_support"):
        gem_ids = [str(r["id"]) for r in candidates]
        for gid in gem_ids[:2]:
            short_tail = gid.split("/")[-1]
            rec_by = db.query_all(
                """
                SELECT DISTINCT name FROM gems
                WHERE is_live_poe2 = 1
                  AND gem_kind IN ('active', 'spirit', 'meta')
                  AND recommended_supports_json LIKE ?
                ORDER BY name ASC LIMIT 10
                """,
                (f"%{short_tail}%",),
            )
            for rb in rec_by:
                gname = str(rb["name"])
                if gname not in compatible_gems:
                    compatible_gems.append(gname)

        if len(compatible_gems) < 8 and gameplay_tags:
            tag_clauses = " OR ".join("tags_json LIKE ?" for _ in gameplay_tags[:4])
            tag_params = [f'%"{t}"%' for t in gameplay_tags[:4]]
            tag_hits = db.query_all(
                f"""
                SELECT DISTINCT name, tags_json FROM gems
                WHERE is_live_poe2 = 1
                  AND gem_kind IN ('active', 'spirit', 'meta')
                  AND ({tag_clauses})
                LIMIT 30
                """,
                tag_params,
            )
            scored_compat: list[tuple[int, str]] = []
            for th in tag_hits:
                tset = set(json.loads(th["tags_json"]))
                overlap = len(tset.intersection(gameplay_tags))
                scored_compat.append((overlap, str(th["name"])))
            scored_compat.sort(key=lambda x: (-x[0], x[1]))
            for _ov, gname in scored_compat:
                if gname not in compatible_gems:
                    compatible_gems.append(gname)
                if len(compatible_gems) >= 10:
                    break
    elif gameplay_tags:
        tag_clauses = " OR ".join("tags_json LIKE ?" for _ in gameplay_tags[:4])
        tag_params = [f'%"{t}"%' for t in gameplay_tags[:4]]
        sup_hits = db.query_all(
            f"""
            SELECT DISTINCT name, gem_kind, support_tier, tags_json FROM gems
            WHERE is_live_poe2 = 1
              AND gem_kind IN ('support', 'lineage_support')
              AND ({tag_clauses})
            LIMIT 40
            """,
            tag_params,
        )
        scored_sups: list[tuple[int, int, str]] = []
        for sh in sup_hits:
            tset = set(json.loads(sh["tags_json"]))
            overlap = len(tset.intersection(gameplay_tags))
            tier_val = int(sh["support_tier"] or 1)
            scored_sups.append((overlap, tier_val, str(sh["name"])))
        scored_sups.sort(key=lambda x: (-x[0], -x[1], x[2]))
        for _ov, _tv, sname in scored_sups:
            if sname not in recommended_names and sname not in compatible_gems:
                compatible_gems.append(sname)
            if len(compatible_gems) >= 10:
                break

    spirit_energy_rule: str | None = None
    warning: str | None = None
    if gem_kind == "lineage_support":
        copy_rule = (
            "Lineage Support (drop-only endgame): strict max 1 copy per character "
            "(max_copies_per_char=1)."
        )
    elif gem_kind == "support":
        copy_rule = (
            "Standard Tiered Support (Patch 0.3+): unlimited copies across different skills; "
            "max 1 support from the same SupportGemCategory within a single skill."
        )
    elif gem_kind == "spirit":
        copy_rule = "Persistent Spirit Buff: max 1 active instance per character."
        spirit_energy_rule = (
            "Reserves Spirit (NOT Mana); Spirit reservation & passive tree links can be "
            "toggled independently per Weapon Set I / II (instant 0ms swap)."
        )
    elif gem_kind == "meta":
        copy_rule = "Meta-Gem: reserves Spirit and sockets triggerable active spells."
        spirit_energy_rule = (
            "Builds Energy from specific trigger conditions up to max Energy dependent on "
            "socketed spells' cast times. Triggered skills CANNOT generate Energy and "
            "cannot bypass skill cooldowns."
        )
    else:
        copy_rule = (
            "Active Skill Gem: holds up to 5 support sockets directly on the gem "
            "(Lesser -> 3, Greater -> 4, Perfect Jeweller's Orb -> 5 sockets)."
        )

    if name.lower() == "grim feast":
        warning = (
            "STALE 0.1 TRAP: Grim Feast is NO LONGER an Energy Shield doubling/overflow aura! "
            "In PoE2 it is a Spirit-reserving Minion Revival remnant skill."
        )
    elif resolved_from and resolved_from.lower() != name.lower():
        warning = f"Resolved query '{resolved_from}' to live Patch {POE2_PATCH} gem '{name}'."

    quality_20_effects = _format_quality_effects(quality_stats, quality=quality)

    stat_lines: list[str] = []
    if description:
        stat_lines.append(description)
    for qs in quality_stats:
        stat_lines.append(f"Quality: {qs}")
    for q20 in quality_20_effects:
        stat_lines.append(f"+{quality}% Quality Total: {q20}")
    for aqs in alt_quality_stats:
        stat_lines.append(f"Gemling Advanced Thaumaturgy: {aqs}")
    stat_lines.append(copy_rule)
    if spirit_energy_rule:
        stat_lines.append(spirit_energy_rule)
    if warning:
        stat_lines.append(warning)

    mech_row = db.query_one(
        "SELECT * FROM skill_mechanics WHERE lower(name) = lower(?) ORDER BY skill_id ASC LIMIT 1",
        (name,),
    )

    def _mfloat(col: str) -> float | None:
        return float(mech_row[col]) if mech_row and mech_row[col] is not None else None

    def _mint(col: str) -> int | None:
        return int(mech_row[col]) if mech_row and mech_row[col] is not None else None

    cast_time = _mfloat("cast_time")
    crit_chance = _mfloat("crit_chance")
    cooldown = _mfloat("cooldown")
    sp_l1 = _mint("spirit_res_l1")
    sp_l20 = _mint("spirit_res_l20")
    mn_l1 = _mint("mana_cost_l1")
    mn_l20 = _mint("mana_cost_l20")
    sk_types = json.loads(mech_row["skill_types_json"]) if mech_row else []
    st_sets = json.loads(mech_row["stat_sets_json"]) if mech_row else []

    # Build per-level scaling snapshots (`Lv 1, 10, 18, 20, 21` + unlock tier or custom `--level`)
    level_scaling: list[GemLevelSnapshot] = []
    if mech_row is not None and "level_scaling_json" in set(mech_row.keys()):
        raw_scaling = json.loads(mech_row["level_scaling_json"] or "[]")
        by_lvl = {
            int(item["gem_level"]): item
            for item in raw_scaling
            if isinstance(item, dict) and "gem_level" in item
        }
        if levels:
            target_levels = sorted({int(lv) for lv in levels if int(lv) in by_lvl})
        else:
            default_lvls = [1, 10, 18, 20, 21]
            if not is_support_gem and uncut_gem_tier and uncut_gem_tier not in default_lvls:
                default_lvls.append(int(uncut_gem_tier))
            target_levels = sorted(lv for lv in set(default_lvls) if lv in by_lvl)
            if not target_levels and by_lvl:
                target_levels = sorted(by_lvl)[:5]

        w_str = int(req_weights.get("str", 0))
        w_dex = int(req_weights.get("dex", 0))
        w_int = int(req_weights.get("int", 0))
        for glvl in target_levels:
            item = by_lvl[glvl]
            rl = item.get("required_level")
            level_scaling.append(
                GemLevelSnapshot(
                    gem_level=glvl,
                    required_level=int(rl) if rl is not None else None,
                    req_str=_compute_gem_stat_req(rl, w_str, is_support=is_support_gem),
                    req_dex=_compute_gem_stat_req(rl, w_dex, is_support=is_support_gem),
                    req_int=_compute_gem_stat_req(rl, w_int, is_support=is_support_gem),
                    mana_cost=item.get("mana_cost"),
                    spirit_cost=item.get("spirit_cost"),
                    crit_chance=item.get("crit_chance"),
                    cooldown=item.get("cooldown"),
                    attack_damage_pct=item.get("attack_damage_pct"),
                    attack_speed_multiplier_pct=item.get("attack_speed_multiplier_pct"),
                    damage_min=item.get("damage_min"),
                    damage_max=item.get("damage_max"),
                    damage_type=item.get("damage_type"),
                    stats=dict(item.get("stats") or {}),
                )
            )

        # Backfill top-level required_level & attribute reqs if DB lacked columns
        if required_level is None and by_lvl:
            unlock_lv = (
                int(uncut_gem_tier)
                if (not is_support_gem and uncut_gem_tier and int(uncut_gem_tier) in by_lvl)
                else min(by_lvl)
            )
            rl_val = by_lvl[unlock_lv].get("required_level")
            if rl_val is not None:
                required_level = int(rl_val)
                req_str = _compute_gem_stat_req(required_level, w_str, is_support=is_support_gem)
                req_dex = _compute_gem_stat_req(required_level, w_dex, is_support=is_support_gem)
                req_int = _compute_gem_stat_req(required_level, w_int, is_support=is_support_gem)

    delta = lookup_1_0_delta(name, entity_type="gem", db=db)
    if delta is not None and warning is None:
        if delta.change_type == "removed":
            warning = f"REMOVED IN PATCH 1.0.0: '{name}' can no longer be obtained in PoE2 1.0.0."
        elif delta.change_type == "renamed" and delta.name.lower() != name.lower():
            warning = (
                f"RENAMED IN PATCH 1.0.0: '{name}' was renamed to '{delta.name}' in PoE2 1.0.0."
            )

    return GemInspection(
        id=str(primary["id"]),
        name=name,
        gem_kind=gem_kind,
        support_tier=support_tier,
        uncut_gem_tier=uncut_gem_tier,
        required_level=required_level,
        req_str=req_str,
        req_dex=req_dex,
        req_int=req_int,
        max_copies_per_char=max_copies,
        spirit_cost=sp_l20 or sp_l1,
        description=description,
        tags=tags,
        stat_lines=stat_lines,
        color=color,
        req_weights=req_weights,
        tier_variants=tier_variants,
        quality_stats=quality_stats,
        quality_20_effects=quality_20_effects,
        alt_quality_stats=alt_quality_stats,
        cast_time=cast_time,
        crit_chance=crit_chance,
        cooldown=cooldown,
        mana_cost_l1=mn_l1,
        mana_cost_l20=mn_l20,
        spirit_reservation_l1=sp_l1,
        spirit_reservation_l20=sp_l20,
        skill_types=sk_types,
        stat_sets=st_sets,
        level_scaling=level_scaling,
        copy_limit_rule=copy_rule,
        spirit_energy_rule=spirit_energy_rule,
        recommended_supports=recommended_names[:12],
        compatible_gems=compatible_gems[:10],
        resolved_from=resolved_from,
        warning=warning,
        patch_1_0_delta=delta,
    )


def inspect_gem(
    db: GamedataDB,
    name_or_id: str,
    *,
    levels: Sequence[int] | None = None,
    quality: int = 20,
) -> GemInspection:
    orig_raw = name_or_id.strip()
    q = translate_zh_query(orig_raw)
    if q == orig_raw and contains_cjk(orig_raw):
        skill_cands = resolve_fuzzy_zh_candidates(orig_raw, category="skill")
        if len(skill_cands) == 1:
            q = skill_cands[0][1]
        elif len(skill_cands) > 1:
            opts = ", ".join(f"{zh} ({en})" for zh, en in skill_cands[:5])
            raise LookupError(
                f"Ambiguous Chinese skill abbreviation {orig_raw!r}; matches: {opts}."
            )
    if not q:
        raise LookupError("Gem query cannot be empty.")

    q_norm = q.replace("\u2019", "'")
    gem_cols = {
        str(r["name"])
        for r in db.query_all("PRAGMA table_info(gems)")
    }
    has_alias_col = "alias_ids_json" in gem_cols

    if has_alias_col:
        by_id = db.query_all(
            "SELECT * FROM gems "
            "WHERE (lower(id) = lower(?) OR lower(alias_ids_json) LIKE lower(?)) "
            "AND is_live_poe2 = 1",
            (q_norm, f'%"{q_norm}"%'),
        )
    else:
        by_id = db.query_all(
            "SELECT * FROM gems WHERE lower(id) = lower(?) AND is_live_poe2 = 1",
            (q_norm,),
        )
    if by_id:
        siblings = db.query_all(
            "SELECT * FROM gems WHERE name = ? AND is_live_poe2 = 1",
            (by_id[0]["name"],),
        )
        res_from = orig_raw if orig_raw.lower() != str(by_id[0]["name"]).lower() else None
        return merge_gem_rows(
            db, siblings or by_id, resolved_from=res_from, levels=levels, quality=quality
        )

    stripped_sup = re.sub(r"\s+support$", "", q_norm, flags=re.IGNORECASE).strip()
    for candidate in (q_norm, stripped_sup):
        by_name = db.query_all(
            "SELECT * FROM gems WHERE lower(name) = lower(?) AND is_live_poe2 = 1",
            (candidate,),
        )
        if by_name:
            resolved = orig_raw if orig_raw.lower() != str(by_name[0]["name"]).lower() else None
            return merge_gem_rows(
                db, by_name, resolved_from=resolved, levels=levels, quality=quality
            )

    for roman in ("I", "II", "III"):
        tiered_name = f"{stripped_sup} {roman}"
        by_tier = db.query_all(
            "SELECT * FROM gems WHERE lower(name) = lower(?) AND is_live_poe2 = 1",
            (tiered_name,),
        )
        if by_tier:
            return merge_gem_rows(db, by_tier, resolved_from=q, levels=levels, quality=quality)

    # Internal metadata ID match for renamed 0.1 gems (e.g. "Persistence", "Martial Tempo")
    condensed = re.sub(r"[^A-Za-z0-9]", "", stripped_sup).lower()
    if condensed:
        if has_alias_col:
            id_matches = db.query_all(
                """
                SELECT * FROM gems
                WHERE is_live_poe2 = 1 AND (
                    lower(id) LIKE ? OR lower(id) LIKE ? OR lower(id) LIKE ?
                    OR lower(alias_ids_json) LIKE ? OR lower(alias_ids_json) LIKE ?
                )
                ORDER BY COALESCE(support_tier, 99) ASC, length(id) ASC
                LIMIT 6
                """,
                (
                    f"%/supportgem{condensed}",
                    f"%/skillgem{condensed}",
                    f"%/skillgem{condensed}support",
                    f'%/supportgem{condensed}"%',
                    f'%/skillgem{condensed}"%',
                ),
            )
        else:
            id_matches = db.query_all(
                """
                SELECT * FROM gems
                WHERE is_live_poe2 = 1 AND (
                    lower(id) LIKE ? OR lower(id) LIKE ? OR lower(id) LIKE ?
                )
                ORDER BY COALESCE(support_tier, 99) ASC, length(id) ASC
                LIMIT 6
                """,
                (
                    f"%/supportgem{condensed}",
                    f"%/skillgem{condensed}",
                    f"%/skillgem{condensed}support",
                ),
            )
        if id_matches:
            target_name = str(id_matches[0]["name"])
            siblings = db.query_all(
                "SELECT * FROM gems WHERE name = ? AND is_live_poe2 = 1",
                (target_name,),
            )
            return merge_gem_rows(
                db, siblings or id_matches, resolved_from=q, levels=levels, quality=quality
            )

    # Patch 1.0.0 delta fallback for renamed, newly added, or removed gems absent from 0.5.5 SQLite
    delta_hit = lookup_1_0_delta(q_norm, entity_type="gem", db=db) or (
        lookup_1_0_delta(orig_raw, entity_type="gem", db=db) if orig_raw != q_norm else None
    )
    if delta_hit is not None:
        if delta_hit.renamed_from:
            old_rows = db.query_all(
                "SELECT * FROM gems WHERE lower(name) = lower(?) AND is_live_poe2 = 1",
                (delta_hit.renamed_from,),
            )
            if old_rows:
                insp = merge_gem_rows(
                    db,
                    old_rows,
                    resolved_from=f"{delta_hit.renamed_from} (pre-1.0 name)",
                    levels=levels,
                    quality=quality,
                )
                return insp.model_copy(
                    update={
                        "name": delta_hit.name,
                        "patch_1_0_delta": delta_hit,
                        "warning": (
                            f"PATCH 1.0.0 RENAMED: '{delta_hit.renamed_from}' -> "
                            f"'{delta_hit.name}' ({delta_hit.source_url})."
                        ),
                    }
                )
        is_support_delta = delta_hit.entity_type == "support_gem"
        is_lineage_delta = is_support_delta and "lineage support" in delta_hit.summary.lower()
        synth_kind = (
            "lineage_support"
            if is_lineage_delta
            else ("support" if is_support_delta else "active")
        )
        copy_rule = (
            "Lineage Support (drop-only endgame): strict max 1 copy per character."
            if is_lineage_delta
            else (
                "Standard Support Gem (Patch 1.0.0)."
                if is_support_delta
                else "Active Skill Gem (Patch 1.0.0)."
            )
        )
        badge = (
            "REMOVED IN PATCH 1.0.0"
            if delta_hit.change_type == "removed"
            else (
                "NEW IN PATCH 1.0.0"
                if delta_hit.change_type == "added"
                else "PATCH 1.0.0 DELTA"
            )
        )
        return GemInspection(
            id=delta_hit.id,
            name=delta_hit.name,
            gem_kind=synth_kind,
            max_copies_per_char=1 if is_lineage_delta else None,
            description=delta_hit.summary,
            tags=["lineage", "support"] if is_lineage_delta else [synth_kind],
            stat_lines=[
                delta_hit.summary,
                *delta_hit.details,
                f"Source: {delta_hit.source_url} ({delta_hit.source_section})",
            ],
            copy_limit_rule=copy_rule,
            resolved_from=orig_raw if orig_raw.lower() != delta_hit.name.lower() else None,
            warning=(
                f"{badge}: '{delta_hit.name}' resolved from official PoE2 1.0.0 patch notes "
                f"({delta_hit.source_url}; upstream PoB2 data status: {delta_hit.pob2_0_5_status})."
            ),
            patch_1_0_delta=delta_hit,
        )

    fuzzy = db.query_all(
        """
        SELECT * FROM gems
        WHERE is_live_poe2 = 1 AND lower(name) LIKE lower(?)
        ORDER BY length(name) ASC, name ASC
        LIMIT 6
        """,
        (f"%{stripped_sup}%",),
    )
    if fuzzy:
        target_name = str(fuzzy[0]["name"])
        siblings = db.query_all(
            "SELECT * FROM gems WHERE name = ? AND is_live_poe2 = 1",
            (target_name,),
        )
        return merge_gem_rows(
            db, siblings or fuzzy, resolved_from=q, levels=levels, quality=quality
        )

    raise LookupError(f"No live PoE2 {POE2_PATCH} gem found matching '{name_or_id}'.")


def top_affixes_for_slug(
    db: GamedataDB,
    slug: str | None,
    ilvl: int,
    side: str,
    limit: int = 10,
) -> list[TopAffixSummary]:
    if not slug:
        return []
    rows = db.query_all(
        """
        SELECT mod_id, mod_type, family_id, affix_side, affix_name,
               display_tier, required_level, weight, stat_text
        FROM mod_tiers
        WHERE base_group_slug = ?
          AND source_pool = 'normal'
          AND affix_side = ?
          AND display_tier = 1
          AND required_level <= ?
        ORDER BY required_level DESC, weight ASC, mod_type ASC
        """,
        (slug, side, ilvl),
    )
    if not rows:
        # Fallback for low-ilvl queries where T1 requires a higher ilvl
        all_eligible = db.query_all(
            """
            SELECT mod_id, mod_type, family_id, affix_side, affix_name,
                   display_tier, required_level, weight, stat_text
            FROM mod_tiers
            WHERE base_group_slug = ?
              AND source_pool = 'normal'
              AND affix_side = ?
              AND required_level <= ?
            ORDER BY display_tier ASC, required_level DESC, weight ASC
            """,
            (slug, side, ilvl),
        )
        seen_types: set[str] = set()
        deduped: list[sqlite3.Row] = []
        for r in all_eligible:
            mt = str(r["mod_type"])
            if mt not in seen_types:
                seen_types.add(mt)
                deduped.append(r)
        rows = deduped

    return [
        TopAffixSummary(
            mod_id=str(r["mod_id"]),
            mod_type=str(r["mod_type"]),
            family_id=str(r["family_id"]),
            affix_side=str(r["affix_side"]),
            affix_name=str(r["affix_name"]),
            display_tier=int(r["display_tier"]),
            required_level=int(r["required_level"]),
            weight=int(r["weight"]),
            stat_text=str(r["stat_text"]),
        )
        for r in rows[:limit]
    ]


def top_live_bases_for_slug(db: GamedataDB, slug: str, limit: int = 6) -> list[str]:
    rows = db.query_all(
        """
        SELECT DISTINCT name, drop_level FROM base_items
        WHERE poe2db_slug = ?
          AND is_live_poe2 = 1
          AND name NOT LIKE 'Runeforged %'
          AND name NOT LIKE 'Runemastered %'
        ORDER BY drop_level DESC, name ASC
        LIMIT ?
        """,
        (slug, limit),
    )
    return [str(r["name"]) for r in rows]


def infer_slug_from_name(name: str) -> tuple[str, str | None]:
    low = name.lower().strip()
    if low in POE1_BASE_TRAP_MAP:
        ic, slug, _note = POE1_BASE_TRAP_MAP[low]
        return ic, slug
    for noun, ic, slug in BASE_NOUN_SLUG_HINTS:
        if re.search(rf"\b{re.escape(noun)}\b", low):
            return ic, slug
    return "Unknown", None


def row_to_base_inspection(
    db: GamedataDB,
    row: sqlite3.Row,
    *,
    ilvl: int,
    matching_bases: list[str] | None = None,
    warning: str | None = None,
) -> BaseItemInspection:
    slug = str(row["poe2db_slug"]) if row["poe2db_slug"] else None
    item_class = str(row["item_class"])
    base_name = str(row["name"])
    delta = lookup_1_0_base_class_delta(item_class, slug, base_name=base_name, db=db)
    return BaseItemInspection(
        id=str(row["id"]),
        name=base_name,
        item_class=item_class,
        poe2db_slug=slug,
        drop_level=int(row["drop_level"]),
        max_prefixes=int(row["max_prefixes"]),
        max_suffixes=int(row["max_suffixes"]),
        tags=json.loads(row["tags_json"]),
        implicits=json.loads(row["implicits_json"]),
        properties=json.loads(row["properties_json"]),
        is_live_poe2=bool(row["is_live_poe2"]),
        found=True,
        ilvl=ilvl,
        warning=warning,
        matching_bases=matching_bases or [],
        top_prefixes=top_affixes_for_slug(db, slug, ilvl, "prefix"),
        top_suffixes=top_affixes_for_slug(db, slug, ilvl, "suffix"),
        patch_1_0_delta=delta,
    )


def inspect_base_item(db: GamedataDB, name_or_slug: str, ilvl: int = 82) -> BaseItemInspection:
    q = translate_zh_query(name_or_slug.strip())
    if not q:
        raise LookupError("Base item name or poe2db_slug cannot be empty.")

    stale_match = STALE_BASE_PREFIX_RE.match(q)
    if stale_match:
        stale_prefix = stale_match.group(1)
        stripped = stale_match.group(2).strip()
        base_row = db.query_one(
            """
            SELECT * FROM base_items
            WHERE lower(name) = lower(?)
            ORDER BY is_live_poe2 DESC, drop_level DESC
            LIMIT 1
            """,
            (stripped,),
        )
        if base_row is not None:
            ic = str(base_row["item_class"])
            slug = str(base_row["poe2db_slug"]) if base_row["poe2db_slug"] else None
        else:
            ic, slug = infer_slug_from_name(stripped)

        suggestions: list[str] = []
        if stripped.lower() == "dualstring bow":
            suggestions.append("Gemini Bow")
        if slug:
            for cand in top_live_bases_for_slug(db, slug, limit=6):
                if cand not in suggestions:
                    suggestions.append(cand)
        if base_row is not None and bool(base_row["is_live_poe2"]):
            bname = str(base_row["name"])
            if bname not in suggestions:
                suggestions.append(bname)

        sug_text = ", ".join(suggestions[:5]) if suggestions else "query live base_items"
        warn = (
            f"STALE 0.1 BASE TRAP: PoE2 removed '{stale_prefix.title()} ' prefixes from "
            f"endgame bases after Patch 0.1 ('{q}' does not exist in Patch {POE2_PATCH}). "
            f"Suggested live PoE2 {POE2_PATCH} {ic} bases: {sug_text}."
        )
        return BaseItemInspection(
            id=f"stale_0_1_prefix:{re.sub(r'[^a-z0-9]+', '_', q.lower()).strip('_')}",
            name=q,
            item_class=ic,
            poe2db_slug=slug,
            drop_level=int(base_row["drop_level"]) if base_row is not None else 1,
            is_live_poe2=False,
            found=False,
            ilvl=ilvl,
            is_stale_prefix_trap=True,
            warning=warn,
            suggested_bases=suggestions[:6],
            top_prefixes=top_affixes_for_slug(db, slug, ilvl, "prefix"),
            top_suffixes=top_affixes_for_slug(db, slug, ilvl, "suffix"),
        )

    exact_row = db.query_one(
        """
        SELECT * FROM base_items
        WHERE lower(name) = lower(?) OR lower(id) = lower(?)
        ORDER BY is_live_poe2 DESC, drop_level DESC
        LIMIT 1
        """,
        (q, q),
    )
    if exact_row is not None:
        removed_lever = db.query_one(
            "SELECT is_active_drop_in_patch FROM crafting_levers "
            "WHERE lower(name) = lower(?) AND is_active_drop_in_patch = 0",
            (q,),
        )
        warn = None
        is_live_override = bool(exact_row["is_live_poe2"]) and removed_lever is None
        if removed_lever is not None:
            warn = (
                f"REMOVED/LEGACY LEVER: '{exact_row['name']}' was removed from active "
                f"drop pools in PoE2 {POE2_PATCH} (legacy Standard copies only)."
            )
        elif not is_live_override:
            warn = (
                f"'{exact_row['name']}' exists in client files but is NOT live on "
                f"PoE2 {POE2_PATCH} trade."
            )
        res = row_to_base_inspection(db, exact_row, ilvl=ilvl, warning=warn)
        res.is_live_poe2 = is_live_override
        return res

    slug_rows = db.query_all(
        """
        SELECT * FROM base_items
        WHERE (lower(poe2db_slug) = lower(?) OR lower(item_class) = lower(?))
          AND is_live_poe2 = 1
        ORDER BY
          (name LIKE 'Runeforged %' OR name LIKE 'Runemastered %') ASC,
          drop_level DESC,
          name ASC
        LIMIT 10
        """,
        (q.replace(" ", "_"), q),
    )
    if slug_rows:
        matching = list(dict.fromkeys(str(r["name"]) for r in slug_rows))
        return row_to_base_inspection(
            db,
            slug_rows[0],
            ilvl=ilvl,
            matching_bases=matching[:8],
        )

    q_low = q.lower()
    if q_low in POE1_BASE_TRAP_MAP:
        ic, slug, poe1_note = POE1_BASE_TRAP_MAP[q_low]
        suggestions = top_live_bases_for_slug(db, slug, limit=6)
        sug_text = ", ".join(suggestions[:5])
        return BaseItemInspection(
            id=f"poe1_invalid:{re.sub(r'[^a-z0-9]+', '_', q_low).strip('_')}",
            name=q,
            item_class=ic,
            poe2db_slug=slug,
            drop_level=1,
            is_live_poe2=False,
            found=False,
            ilvl=ilvl,
            is_poe1_base_trap=True,
            warning=(
                f"POE1 BASE TRAP: '{q}' ({poe1_note}) does NOT exist in Path of Exile 2 "
                f"Patch {POE2_PATCH}. Real live PoE2 {ic} endgame bases: {sug_text}."
            ),
            suggested_bases=suggestions,
            top_prefixes=top_affixes_for_slug(db, slug, ilvl, "prefix"),
            top_suffixes=top_affixes_for_slug(db, slug, ilvl, "suffix"),
        )

    # Patch 1.0.0 base/class delta fallback (renamed bases, split shields, new classes)
    base_delta = lookup_1_0_delta(q, entity_type="base_item", db=db) or (
        lookup_1_0_delta(name_or_slug.strip(), entity_type="base_item", db=db)
        if name_or_slug.strip() != q
        else None
    )
    if base_delta is not None:
        if base_delta.renamed_from:
            old_base = db.query_one(
                """
                SELECT * FROM base_items
                WHERE lower(name) = lower(?)
                ORDER BY is_live_poe2 DESC, drop_level DESC
                LIMIT 1
                """,
                (base_delta.renamed_from,),
            )
            if old_base is not None:
                res = row_to_base_inspection(
                    db,
                    old_base,
                    ilvl=ilvl,
                    warning=(
                        f"PATCH 1.0.0 RENAMED: '{base_delta.renamed_from}' -> "
                        f"'{base_delta.name}' ({base_delta.source_url})."
                    ),
                )
                return res.model_copy(
                    update={"name": base_delta.name, "patch_1_0_delta": base_delta}
                )
        shield_like_map = {
            "Tower Shields": ("%Tower Shield%", "Shields"),
            "Crest Shields": ("%Crest Shield%", "Shields"),
            "Targes": ("%Targe%", "Shields"),
        }
        if base_delta.name in shield_like_map:
            pat, fallback_slug = shield_like_map[base_delta.name]
            sh_rows = db.query_all(
                """
                SELECT * FROM base_items
                WHERE is_live_poe2 = 1 AND lower(name) LIKE lower(?)
                ORDER BY
                  (name LIKE 'Runeforged %' OR name LIKE 'Runemastered %') ASC,
                  drop_level DESC,
                  name ASC
                LIMIT 10
                """,
                (pat,),
            )
            if sh_rows:
                matching = list(dict.fromkeys(str(r["name"]) for r in sh_rows))
                res = row_to_base_inspection(
                    db,
                    sh_rows[0],
                    ilvl=ilvl,
                    matching_bases=matching[:8],
                    warning=f"PATCH 1.0.0 ITEM CLASS: {base_delta.summary}",
                )
                return res.model_copy(
                    update={"item_class": base_delta.name, "patch_1_0_delta": base_delta}
                )
            return BaseItemInspection(
                id=base_delta.id,
                name=base_delta.name,
                item_class=base_delta.name,
                poe2db_slug=fallback_slug,
                drop_level=1,
                is_live_poe2=True,
                found=True,
                ilvl=ilvl,
                warning=f"PATCH 1.0.0 ITEM CLASS: {base_delta.summary}",
                patch_1_0_delta=base_delta,
            )
        return BaseItemInspection(
            id=base_delta.id,
            name=base_delta.name,
            item_class=base_delta.name,
            poe2db_slug=None,
            drop_level=1,
            is_live_poe2=True,
            found=True,
            ilvl=ilvl,
            warning=(
                f"PATCH 1.0.0 BASE RULE: {base_delta.summary} "
                f"({base_delta.source_url}; "
                f"upstream PoB2 data status: {base_delta.pob2_0_5_status})."
            ),
            patch_1_0_delta=base_delta,
        )

    sub_row = db.query_one(
        """
        SELECT * FROM base_items
        WHERE is_live_poe2 = 1 AND lower(name) LIKE lower(?)
        ORDER BY
          (name LIKE 'Runeforged %' OR name LIKE 'Runemastered %') ASC,
          drop_level DESC,
          length(name) ASC
        LIMIT 1
        """,
        (f"%{q}%",),
    )
    if sub_row is not None:
        return row_to_base_inspection(db, sub_row, ilvl=ilvl)

    ic, slug = infer_slug_from_name(q)
    suggestions = top_live_bases_for_slug(db, slug, limit=6) if slug else []
    sug_clause = (
        f" Suggested live PoE2 {POE2_PATCH} {ic} bases: {', '.join(suggestions[:5])}."
        if suggestions
        else ""
    )
    return BaseItemInspection(
        id=f"unknown_base:{re.sub(r'[^a-z0-9]+', '_', q_low).strip('_')}",
        name=q,
        item_class=ic,
        poe2db_slug=slug,
        drop_level=1,
        is_live_poe2=False,
        found=False,
        ilvl=ilvl,
        is_poe1_base_trap=slug is not None,
        warning=(f"'{q}' is not a valid Path of Exile 2 Patch {POE2_PATCH} base item.{sug_clause}"),
        suggested_bases=suggestions,
        top_prefixes=top_affixes_for_slug(db, slug, ilvl, "prefix"),
        top_suffixes=top_affixes_for_slug(db, slug, ilvl, "suffix"),
    )


_UNIQUE_DROP_SOURCE_OVERRIDES: dict[str, tuple[str, bool, str | None]] = {
    "temporalis": (
        "Drops from Zarokh, the Temporal (Trial of the Sekhemas, No-Hit Last Flame)",
        False,
        "Requires The Last Flame Incense Relic (1 Max Honour / No-Hit Floor 4 Zarokh kill)",
    ),
    "against the darkness": (
        "Drops from Zarokh, the Temporal (Trial of the Sekhemas)",
        False,
        "Requires The Desperate Alliance Vase Relic",
    ),
    "ingenuity": (
        "Drops from The King in the Mists (Crux of Nothingness / Ritual)",
        False,
        None,
    ),
    "from nothing": (
        "Drops from The King in the Mists (Crux of Nothingness / Ritual)",
        False,
        None,
    ),
    "hand of wisdom and action": (
        "Drops from Xesht, We That Are One (Twisted Domain / Breach)",
        False,
        None,
    ),
    "controlled metamorphosis": (
        "Drops from Xesht, We That Are One (Twisted Domain / Breach)",
        False,
        None,
    ),
    "olroth's resolve": (
        "Drops from Olroth, Origin of the Fall (Expedition Logbook)",
        False,
        None,
    ),
    "morior invictus": (
        "Drops from Arbiter of Ash (The Burning Monolith)",
        False,
        None,
    ),
    "prism of belief": (
        "Drops from Arbiter of Ash (The Burning Monolith)",
        False,
        None,
    ),
    "mahuxotl's machination": (
        "Drops from The Trialmaster (The Trial of Chaos / Ultimatum)",
        False,
        None,
    ),
    "the adorned": (
        "Drops from The Trialmaster (The Trial of Chaos / Ultimatum)",
        False,
        None,
    ),
    "adorned": (
        "Drops from The Trialmaster (The Trial of Chaos / Ultimatum)",
        False,
        None,
    ),
    "astramentis": ("Global / Chanceable (Stellar Amulet)", True, None),
    "headhunter": ("Global / Chanceable (Heavy Belt)", True, None),
}

_NON_CHANCEABLE_SLOTS: frozenset[str] = frozenset({"jewel", "flask", "charm"})


def _resolve_unique_drop_meta(
    name: str,
    base_type: str,
    slot_category: str,
    raw_drop_source: str | None,
) -> tuple[str, bool]:
    low = name.strip().lower()
    if low in _UNIQUE_DROP_SOURCE_OVERRIDES:
        src, ch, _cond = _UNIQUE_DROP_SOURCE_OVERRIDES[low]
        return src, ch
    src_clean = (raw_drop_source or "").strip()
    slot_low = slot_category.strip().lower()
    if src_clean:
        src_low = src_clean.lower()
        if src_low.startswith("drops from") or "no longer obtainable" in src_low:
            return src_clean, False
        if slot_low in _NON_CHANCEABLE_SLOTS:
            return src_clean, False
        return f"{src_clean} / Chanceable ({base_type})", True
    if slot_low in _NON_CHANCEABLE_SLOTS:
        return f"Global Drop (Non-Chanceable {slot_category.title()})", False
    return f"Global / Chanceable ({base_type})", True


def inspect_unique(db: GamedataDB, name: str) -> UniqueInspection:
    q = translate_zh_query(name.strip())
    if not q:
        raise LookupError("Unique item name cannot be empty.")

    q_norm = q.replace("\u2019", "'")
    row = db.query_one(
        """
        SELECT * FROM uniques
        WHERE lower(name) = lower(?) OR lower(id) = lower(?)
        ORDER BY is_live_poe2 DESC
        LIMIT 1
        """,
        (q_norm, q_norm),
    )
    # Patch 1.0.0 unique fallback for renamed or brand-new 1.0 Uniques absent from 0.5.5 SQLite
    unique_delta_fallback: Patch10Delta | None = None
    if row is None:
        unique_delta_fallback = lookup_1_0_delta(q_norm, entity_type="unique", db=db) or (
            lookup_1_0_delta(name.strip(), entity_type="unique", db=db)
            if name.strip() != q_norm
            else None
        )
        if unique_delta_fallback is not None and unique_delta_fallback.renamed_from:
            row = db.query_one(
                """
                SELECT * FROM uniques
                WHERE lower(name) = lower(?)
                ORDER BY is_live_poe2 DESC
                LIMIT 1
                """,
                (unique_delta_fallback.renamed_from,),
            )
        elif unique_delta_fallback is not None and unique_delta_fallback.change_type == "added":
            return UniqueInspection(
                id=unique_delta_fallback.id,
                name=unique_delta_fallback.name,
                base_type="PoE2 1.0.0 Unique (pending 1.0 client gamedata)",
                item_class="Unique",
                slot_category="unknown",
                drop_source=f"PoE2 1.0.0 ({unique_delta_fallback.source_section})",
                is_chanceable=None,
                req_level=None,
                implicits=[],
                explicits=[unique_delta_fallback.summary, *unique_delta_fallback.details],
                is_live_poe2=True,
                has_variants=False,
                patch_1_0_delta=unique_delta_fallback,
            )

    if row is None:
        row = db.query_one(
            """
            SELECT * FROM uniques
            WHERE lower(name) LIKE lower(?)
            ORDER BY is_live_poe2 DESC, length(name) ASC, name ASC
            LIMIT 1
            """,
            (f"%{q_norm}%",),
        )
    if row is None:
        fts_expr = sanitize_fts5_query(q_norm, operator="AND")
        if fts_expr:
            q_tokens = [
                t.lower()
                for t in extract_query_tokens(q_norm)
                if t.lower() not in FTS_STOPWORDS and len(t) >= 3
            ]
            hits = db.query_all(
                """
                SELECT doc_id, title FROM knowledge_fts
                WHERE knowledge_fts MATCH ? AND doc_type = 'unique'
                ORDER BY bm25(knowledge_fts, 0.0, 0.0, 10.0, 2.0, 1.0) ASC
                LIMIT 5
                """,
                (f"title : ({fts_expr})",),
            )
            for hit in hits:
                title_low = str(hit["title"]).lower()
                if not q_tokens or all(tok in title_low for tok in q_tokens):
                    row = db.query_one(
                        "SELECT * FROM uniques WHERE id = ?",
                        (hit["doc_id"],),
                    )
                    if row is not None:
                        break

    if row is None:
        raise LookupError(f"No PoE2 {POE2_PATCH} unique item found matching '{name}'.")

    cols = set(row.keys())
    base_type = str(row["base_type"])
    slot_cat = str(row["slot_category"])
    base_row = db.query_one(
        "SELECT item_class, is_live_poe2 FROM base_items WHERE lower(name) = lower(?) LIMIT 1",
        (base_type,),
    )
    item_class = str(base_row["item_class"]) if base_row is not None else slot_cat
    explicits, has_variants_lines = _clean_unique_lines(json.loads(row["explicits_json"]))
    implicits = json.loads(row["implicits_json"])
    raw_src = str(row["drop_source"]) if ("drop_source" in cols and row["drop_source"]) else None
    has_variants_col = bool(row["has_variants"]) if "has_variants" in cols else False
    drop_source, is_chanceable = _resolve_unique_drop_meta(
        str(row["name"]), base_type, slot_cat, raw_src
    )

    resolved_name = (
        unique_delta_fallback.name
        if (unique_delta_fallback is not None and unique_delta_fallback.renamed_from)
        else str(row["name"])
    )
    unique_delta = unique_delta_fallback or lookup_1_0_delta(
        str(row["name"]), entity_type="unique", db=db
    )

    return UniqueInspection(
        id=str(row["id"]),
        name=resolved_name,
        base_type=base_type,
        item_class=item_class,
        slot_category=slot_cat,
        drop_source=drop_source,
        is_chanceable=is_chanceable,
        req_level=int(row["req_level"]) if row["req_level"] is not None else None,
        implicits=implicits,
        explicits=explicits,
        is_live_poe2=bool(row["is_live_poe2"]),
        has_variants=has_variants_col or has_variants_lines,
        patch_1_0_delta=unique_delta,
    )


def row_to_augment(row: sqlite3.Row, *, db: GamedataDB | None = None) -> AugmentSummary:
    cols = set(row.keys())
    bound = bool(row["is_socket_bound"])
    limit_id = str(row["limit_id"]) if ("limit_id" in cols and row["limit_id"]) else None
    is_ancient = (
        bool(row["is_ancient_augment"])
        if "is_ancient_augment" in cols
        else (limit_id == "AncientAugment")
    )
    socket_rules = (
        json.loads(row["socket_rules_json"])
        if ("socket_rules_json" in cols and row["socket_rules_json"])
        else {}
    )
    aug_name = str(row["name"])
    aug_delta = lookup_1_0_delta(aug_name, entity_type="augment", db=db)
    if aug_delta is None and aug_name.lower().startswith("legacy of "):
        aug_delta = lookup_1_0_delta("Aldur's Legacy", entity_type="augment", db=db)
    return AugmentSummary(
        id=str(row["id"]),
        name=aug_name,
        augment_type=str(row["augment_type"]),
        required_level=int(row["required_level"]),
        limit_count=int(row["limit_count"]) if row["limit_count"] is not None else None,
        limit_id=limit_id,
        is_ancient_augment=is_ancient,
        is_socket_bound=bound,
        can_overwrite_in_socket=not bound,
        socket_rules=socket_rules,
        slot_effects=json.loads(row["slot_effects_json"]),
        shaman_bonded_effects=json.loads(row["bonded_effects_json"]),
        description=str(row["description"]),
        is_live_poe2=bool(row["is_live_poe2"]),
        patch_1_0_delta=aug_delta,
    )


def inspect_augment(db: GamedataDB, query: str, limit: int = 8) -> list[AugmentSummary]:
    raw_q = query.strip()
    q = translate_zh_query(raw_q)
    if not q or limit <= 0:
        return []

    q_norm = q.replace("\u2019", "'")
    q_low = q_norm.lower()

    if q_low in (
        "ancient",
        "ancient augment",
        "ancient augments",
        "ancientaugment",
        "limit: 1 ancient",
    ) or raw_q in ("远古增幅", "遠古增幅", "远古增幅器", "遠古增幅器"):
        rows = db.query_all(
            """
            SELECT * FROM augments
            WHERE is_ancient_augment = 1 AND is_live_poe2 = 1
            ORDER BY augment_type ASC, name ASC
            LIMIT ?
            """,
            (limit,),
        )
        return [row_to_augment(r, db=db) for r in rows]

    if q_low in ("shaman", "bonded", "shaman bonded"):
        rows = db.query_all(
            """
            SELECT * FROM augments
            WHERE bonded_effects_json != '{}' AND is_live_poe2 = 1
            ORDER BY augment_type ASC, required_level DESC, name ASC
            LIMIT ?
            """,
            (limit,),
        )
        return [row_to_augment(r, db=db) for r in rows]

    if q_low in ("socket-bound", "socket bound", "socket_bound"):
        rows = db.query_all(
            """
            SELECT * FROM augments
            WHERE is_socket_bound = 1
            ORDER BY required_level DESC, name ASC
            LIMIT ?
            """,
            (limit,),
        )
        return [row_to_augment(r, db=db) for r in rows]

    scored_ids: dict[str, float] = {}
    name_rows = db.query_all(
        """
        SELECT id, name, augment_type FROM augments
        WHERE is_live_poe2 = 1
          AND name NOT LIKE '[DNT%'
          AND (
            lower(name) = lower(?)
            OR lower(name) LIKE lower(?)
            OR lower(augment_type) = lower(?)
          )
        ORDER BY length(name) ASC
        LIMIT ?
        """,
        (q_norm, f"%{q_norm}%", q_norm.rstrip("s"), max(limit * 2, 16)),
    )
    for r in name_rows:
        aid = str(r["id"])
        n_low = str(r["name"]).lower()
        pts = 50.0 if n_low == q_low else (25.0 if n_low.startswith(q_low) else 15.0)
        scored_ids[aid] = pts

    for op, bonus in (("AND", 12.0), ("OR", 4.0)):
        expr = sanitize_fts5_query(q_norm, operator=op)
        if not expr or (op == "OR" and len(scored_ids) >= limit):
            continue
        hits = db.query_all(
            """
            SELECT doc_id, bm25(knowledge_fts, 0.0, 0.0, 10.0, 2.0, 1.0) AS rscore
            FROM knowledge_fts
            WHERE knowledge_fts MATCH ? AND doc_type = 'augment'
            ORDER BY rscore ASC
            LIMIT ?
            """,
            (expr, max(limit * 2, 16)),
        )
        for h in hits:
            aid = str(h["doc_id"])
            pts = max(0.5, -float(h["rscore"])) + bonus
            if pts > scored_ids.get(aid, 0.0):
                scored_ids[aid] = pts

    ordered_ids = sorted(scored_ids.keys(), key=lambda k: -scored_ids[k])
    results: list[AugmentSummary] = []
    for aid in ordered_ids:
        row = db.query_one(
            "SELECT * FROM augments WHERE id = ? AND is_live_poe2 = 1 AND name NOT LIKE '[DNT%'",
            (aid,),
        )
        if row is not None:
            results.append(row_to_augment(row, db=db))
            if len(results) >= limit:
                break

    # Patch 1.0.0 augment fallback for renamed/new augments absent from 0.5.5 SQLite
    aug_delta = lookup_1_0_delta(q_norm, entity_type="augment", db=db) or (
        lookup_1_0_delta(raw_q, entity_type="augment", db=db) if raw_q != q_norm else None
    )
    if aug_delta is not None and not any(
        r.name.lower() == aug_delta.name.lower() for r in results
    ):
        synth: AugmentSummary | None = None
        if aug_delta.renamed_from:
            old_row = db.query_one(
                "SELECT * FROM augments WHERE lower(name) = lower(?) LIMIT 1",
                (aug_delta.renamed_from,),
            )
            if old_row is not None:
                synth = row_to_augment(old_row, db=db).model_copy(
                    update={"name": aug_delta.name, "patch_1_0_delta": aug_delta}
                )
        if synth is None and (
            aug_delta.change_type in ("added", "renamed") or not results
        ):
            nm_low = aug_delta.name.lower()
            aug_type = (
                "Soul Core"
                if "soul core" in nm_low
                else ("Idol" if "idol" in nm_low else "Rune")
            )
            synth = AugmentSummary(
                id=aug_delta.id,
                name=aug_delta.name,
                augment_type=aug_type,
                required_level=1,
                is_socket_bound="socket-bound" in aug_delta.summary.lower(),
                can_overwrite_in_socket="socket-bound" not in aug_delta.summary.lower(),
                description=aug_delta.summary,
                is_live_poe2=aug_delta.change_type != "removed",
                patch_1_0_delta=aug_delta,
            )
        if synth is not None:
            results = [synth, *results][:limit]

    return results


def row_to_runeforge(db: GamedataDB, row: sqlite3.Row) -> RuneforgeRecipeSummary:
    inp = json.loads(row["inputs_json"])
    source_base = inp.get("source_base")
    rune_seq = [int(x) for x in (inp.get("rune_sequence_ids") or [])]
    target_mid = inp.get("target_metadata_id")

    implicits: list[str] = []
    props: dict[str, Any] = {}
    if target_mid:
        brow = db.query_one(
            "SELECT implicits_json, properties_json FROM base_items WHERE id = ?",
            (target_mid,),
        )
        if brow is not None:
            implicits = json.loads(brow["implicits_json"])
            props = json.loads(brow["properties_json"])

    return RuneforgeRecipeSummary(
        recipe_id=str(row["recipe_id"]),
        category=str(row["category"]),
        output_item=str(row["output_item"]),
        source_base=source_base,
        rune_sequence_ids=rune_seq,
        result_implicits=implicits,
        result_properties=props,
    )


def search_runeforge(db: GamedataDB, query: str, limit: int = 12) -> list[RuneforgeRecipeSummary]:
    q = translate_zh_query(query.strip())
    if not q or limit <= 0:
        return []

    q_low = q.lower()
    if q_low in ("remnant", "remnants", "kalguuran", "kalguuran remnant"):
        rows = db.query_all(
            """
            SELECT * FROM runeforge_recipes
            WHERE category = 'kalguuran_remnant_recipe'
            ORDER BY output_item ASC, recipe_id ASC
            LIMIT ?
            """,
            (limit,),
        )
        return [row_to_runeforge(db, r) for r in rows]

    if q_low in ("verisium", "anvil", "verisium anvil", "runeforged", "runemastered"):
        like_pat = f"{q_low.title()}%" if q_low in ("runeforged", "runemastered") else "%"
        rows = db.query_all(
            """
            SELECT * FROM runeforge_recipes
            WHERE category = 'verisium_base_transform' AND output_item LIKE ?
            ORDER BY output_item ASC, recipe_id ASC
            LIMIT ?
            """,
            (like_pat, limit),
        )
        return [row_to_runeforge(db, r) for r in rows]

    cleaned_tokens = [
        t.lower()
        for t in extract_query_tokens(q)
        if t.lower() not in {"alloy", "remnant", "verisium", "anvil", "recipe", "recipes"}
        and t.lower() not in FTS_STOPWORDS
    ]
    probe_terms = cleaned_tokens or [t.lower() for t in extract_query_tokens(q)]
    if not probe_terms:
        return []

    clauses = " AND ".join(
        "(lower(output_item) LIKE ? OR lower(inputs_json) LIKE ? OR lower(category) LIKE ?)"
        for _ in probe_terms[:4]
    )
    params: list[Any] = []
    for term in probe_terms[:4]:
        pat = f"%{term}%"
        params.extend([pat, pat, pat])

    rows = db.query_all(
        f"""
        SELECT * FROM runeforge_recipes
        WHERE {clauses}
        ORDER BY
          CASE WHEN lower(output_item) = ? THEN 0
               WHEN lower(output_item) LIKE ? THEN 1
               ELSE 2 END,
          output_item ASC,
          recipe_id ASC
        LIMIT ?
        """,
        [*params, probe_terms[0], f"{probe_terms[0]}%", limit],
    )
    return [row_to_runeforge(db, r) for r in rows]


def _row_to_companion(row: sqlite3.Row) -> CompanionSummary:
    cat = str(row["monster_category"] or "")
    return CompanionSummary(
        id=str(row["id"]),
        name=str(row["name"]),
        monster_category=cat,
        is_tameable_beast=(cat.lower() == "beast"),
        spectre_spirit=int(row["spectre_spirit"]) if row["spectre_spirit"] is not None else None,
        companion_spirit_pct=(
            float(row["companion_spirit_pct"])
            if row["companion_spirit_pct"] is not None
            else None
        ),
        life_mult=float(row["life_mult"] or 1.0),
        damage_mult=float(row["damage_mult"] or 1.0),
        attack_time=float(row["attack_time"] or 1.5),
        move_speed=int(row["move_speed"] or 0),
        resists=json.loads(row["resists_json"]) if row["resists_json"] else {},
        spawn_locations=json.loads(row["spawn_locations_json"])
        if row["spawn_locations_json"]
        else [],
        monster_tags=json.loads(row["monster_tags_json"]) if row["monster_tags_json"] else [],
        skills=json.loads(row["skills_json"]) if row["skills_json"] else [],
    )


def inspect_companion(
    db: GamedataDB,
    query: str | None = None,
    *,
    tameable: bool = False,
    category: str | None = None,
    max_spirit: int | None = None,
    max_spirit_pct: float | None = None,
    limit: int = 15,
) -> CompanionSearchReport:
    """Search PoE2 Spectres & Tame Beast companions from verified SQLite gamedata."""
    total_row = db.query_one("SELECT COUNT(*) AS c FROM spectres")
    beasts_row = db.query_one(
        "SELECT COUNT(*) AS c FROM spectres WHERE lower(monster_category) = 'beast'"
    )
    total_catalog = int(total_row["c"]) if total_row is not None else 0
    total_beasts = int(beasts_row["c"]) if beasts_row is not None else 0

    clean_q = translate_zh_query(query.strip()) if (query and query.strip()) else None
    clean_cat = category.strip() if (category and category.strip()) else None

    if limit <= 0:
        return CompanionSearchReport(
            patch=POE2_PATCH,
            query=clean_q,
            tameable_only=tameable,
            category=clean_cat,
            total_catalog=total_catalog,
            total_tameable_beasts=total_beasts,
            matched_count=0,
            count=0,
            companions=[],
        )

    where_clauses: list[str] = []
    params: list[Any] = []
    if tameable:
        where_clauses.append("lower(monster_category) = 'beast'")
    elif clean_cat:
        where_clauses.append("lower(monster_category) = lower(?)")
        params.append(clean_cat)
    if max_spirit is not None:
        where_clauses.append("spectre_spirit IS NOT NULL AND spectre_spirit <= ?")
        params.append(int(max_spirit))
    if max_spirit_pct is not None:
        where_clauses.append("companion_spirit_pct IS NOT NULL AND companion_spirit_pct <= ?")
        params.append(float(max_spirit_pct))

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    rows = db.query_all(f"SELECT * FROM spectres {where_sql}", params)

    scored: list[tuple[float, CompanionSummary]] = []
    if clean_q:
        q_low = clean_q.lower()
        q_tokens = [
            t.lower() for t in extract_query_tokens(clean_q) if t.lower() not in FTS_STOPWORDS
        ]
        if not q_tokens:
            q_tokens = [q_low]
        for r in rows:
            name_low = str(r["name"] or "").lower()
            cat_low = str(r["monster_category"] or "").lower()
            loc_low = str(r["spawn_locations_json"] or "").lower()
            tags_low = str(r["monster_tags_json"] or "").lower()
            skills_low = str(r["skills_json"] or "").lower()
            id_low = str(r["id"] or "").lower()
            hay = f"{name_low} {cat_low} {loc_low} {tags_low} {skills_low} {id_low}"
            if not all(tok in hay for tok in q_tokens):
                continue
            pts = 0.0
            if name_low == q_low:
                pts += 100.0
            elif name_low.startswith(q_low):
                pts += 65.0
            elif q_low in name_low:
                pts += 45.0
            if all(tok in name_low for tok in q_tokens):
                pts += 30.0
            if any(tok in loc_low for tok in q_tokens):
                pts += 18.0
            if any(tok in tags_low or tok in skills_low for tok in q_tokens):
                pts += 12.0
            comp = _row_to_companion(r)
            if comp.spawn_locations:
                pts += 5.0
            pts += comp.damage_mult * 2.0 + comp.life_mult
            scored.append((pts, comp))
        scored.sort(
            key=lambda x: (
                -x[0],
                -(1 if x[1].spawn_locations else 0),
                x[1].companion_spirit_pct or 999.0,
                x[1].name,
            )
        )
    else:
        for r in rows:
            comp = _row_to_companion(r)
            # Prioritize monsters with known spawn locations, then strong damage/life & efficiency
            has_spawn = 1.0 if comp.spawn_locations else 0.0
            score = has_spawn * 100.0 + comp.damage_mult * 10.0 + comp.life_mult * 4.0
            scored.append((score, comp))
        scored.sort(
            key=lambda x: (
                -x[0],
                x[1].companion_spirit_pct or 999.0,
                x[1].spectre_spirit or 999,
                x[1].name,
            )
        )

    matched_count = len(scored)
    top_companions = [comp for _sc, comp in scored[:limit]]

    tame_row = db.query_one(
        "SELECT description FROM gems "
        "WHERE lower(name) = 'tame beast' AND description IS NOT NULL LIMIT 1"
    )
    tame_rule = (
        str(tame_row["description"])
        if tame_row is not None and tame_row["description"]
        else CompanionSearchReport.model_fields["tame_beast_rule"].default
    )

    return CompanionSearchReport(
        patch=POE2_PATCH,
        query=clean_q,
        tameable_only=tameable,
        category=clean_cat,
        total_catalog=total_catalog,
        total_tameable_beasts=total_beasts,
        matched_count=matched_count,
        count=len(top_companions),
        companions=top_companions,
        tame_beast_rule=tame_rule,
    )


_PINNACLE_BOSS_SPECS: tuple[dict[str, Any], ...] = (
    {
        "boss_key": "arbiter_of_ash",
        "name": "Arbiter of Ash",
        "encounter": "The Burning Monolith",
        "mechanic": "Atlas Citadel Pinnacle",
        "entry_item": "Faded + Ancient + Weathered Crisis Fragments (1 of each)",
        "source_like": "%arbiter of ash%",
        "aliases": ("arbiter", "arbiter of ash", "burning monolith", "monolith", "citadel"),
        "notes": [
            "Drop table scales with Atlas Pinnacle Difficulty (T0-T4); "
            "Prism of Belief & Sacred Flame unlock at higher difficulties.",
            "High Movement Speed (>=30%) is mandatory to reach Flame Corridor safe zones.",
        ],
    },
    {
        "boss_key": "xesht",
        "name": "Xesht, We That Are One",
        "encounter": "Twisted Domain",
        "mechanic": "Breach",
        "entry_item": "Breachstone (300 Breach Splinters)",
        "source_like": "%xesht%",
        "aliases": ("xesht", "xesht, we that are one", "twisted domain", "breach", "breachstone"),
        "notes": [
            "Drops Hand of Wisdom and Action (Spiral Wraps), Controlled Metamorphosis, "
            "Skin of the Loyal, Choir of the Storm, The Pandemonius, Xoph's Blood, Beyond Reach.",
            "Hands slam deals heavy Physical + Chaos/Lightning damage; cap Chaos Res.",
        ],
    },
    {
        "boss_key": "king_in_the_mists",
        "name": "The King in the Mists",
        "encounter": "Crux of Nothingness",
        "mechanic": "Ritual",
        "entry_item": "An Audience with the King",
        "source_like": "%king in the mists%",
        "aliases": (
            "king in the mists",
            "the king in the mists",
            "king",
            "crux",
            "crux of nothingness",
            "ritual",
        ),
        "notes": [
            "Drops Ingenuity (Utility Belt), From Nothing (Diamond), Pragmatism, "
            "and The Burden of Shadows.",
            "Respect red/purple wisp dance debuff (stand still vs keep moving).",
        ],
    },
    {
        "boss_key": "olroth",
        "name": "Olroth, Origin of the Fall",
        "encounter": "Expedition Logbook (Knights of the Sun)",
        "mechanic": "Expedition",
        "entry_item": "Expedition Logbook (Area Level 79+, Olroth boss node)",
        "source_like": "%olroth%",
        "aliases": ("olroth", "olroth, origin of the fall", "expedition", "logbook"),
        "notes": [
            "Drops Olroth's Resolve (Ultimate Life Flask), Svalinn, Heroic Tragedy, "
            "Keeper of the Arc, and Olrovasara.",
            "Never detonate 'Immune to <your damage type>' or 'Monsters cannot be Crit' remnants.",
        ],
    },
    {
        "boss_key": "zarokh",
        "name": "Zarokh, the Temporal",
        "encounter": "Trial of the Sekhemas (Floor 4)",
        "mechanic": "Trial of the Sekhemas",
        "entry_item": "Djinn Barya (4-Trial, Area Level 75+)",
        "source_like": "%zarokh%",
        "aliases": ("zarokh", "zarokh, the temporal", "sekhema", "sekhemas", "sanctum"),
        "notes": [
            "Temporalis requires The Last Flame Incense Relic (No-Hit / 1 Max Honour run).",
            "Against the Darkness requires The Desperate Alliance Vase Relic.",
            "Cap Honour Resistance at 75% and stack >=30% Movement Speed for Hourglass phase.",
        ],
    },
    {
        "boss_key": "trialmaster",
        "name": "The Trialmaster",
        "encounter": "The Trial of Chaos (Room 10 Pinnacle)",
        "mechanic": "Ultimatum / Trial of Chaos",
        "entry_item": "Deadly Fate + Victorious Fate + Cowardly Fate (10-Wave Inscribed Ultimatum)",
        "source_like": "%trialmaster%",
        "aliases": (
            "trialmaster",
            "the trialmaster",
            "trial of chaos",
            "ultimatum",
            "chaos trial",
        ),
        "notes": [
            "Drops The Adorned, Mahuxotl's Machination, Hateforge, Glimpse of Chaos, "
            "and Zerphi's Genesis.",
            "Requires all 3 Fate fragments farmed from 10-room Trial of Chaos runs.",
        ],
    },
    {
        "boss_key": "kosis",
        "name": "Kosis, The Revelation",
        "encounter": "Simulacrum (Waves 1-15)",
        "mechanic": "Delirium",
        "entry_item": "Simulacrum (300 Simulacrum Splinters)",
        "source_like": "%kosis%",
        "aliases": ("kosis", "simulacrum", "delirium", "omniphobia"),
        "notes": [
            "Drops Megalomaniac (Diamond), Melting Maelstrom, Perfidy, Assailum, "
            "and Collapsing Horizon.",
        ],
    },
    {
        "boss_key": "atziri_vault",
        "name": "Atziri's Vault",
        "encounter": "Vaal Temple",
        "mechanic": "Vaal Temple",
        "entry_item": "Vaal Temple Encounter",
        "source_like": "%atziri%",
        "aliases": ("atziri", "atziri's vault", "vaal temple"),
        "notes": [
            "Drops Flesh Crucible, Atziri's Splendour, Atziri's Step, Atziri's Rule, "
            "Atziri's Contempt, and Drillneck.",
        ],
    },
)


def inspect_boss(db: GamedataDB, name: str | None = None) -> BossCatalogReport:
    """Return complete PoE2 pinnacle boss drop tables hydrated from SQLite `uniques`."""
    clean_q = name.strip() if (name and name.strip()) else None
    q_low = clean_q.lower() if clean_q else None

    if q_low:
        matched_specs = [
            spec
            for spec in _PINNACLE_BOSS_SPECS
            if q_low == spec["boss_key"]
            or q_low == spec["name"].lower()
            or any(q_low == a or q_low in a or a in q_low for a in spec["aliases"])
            or q_low in spec["name"].lower()
            or q_low in spec["encounter"].lower()
        ]
        if not matched_specs:
            available = ", ".join(s["name"] for s in _PINNACLE_BOSS_SPECS)
            raise LookupError(
                f"No PoE2 {POE2_PATCH} pinnacle boss found matching '{clean_q}'. "
                f"Available bosses: {available}."
            )
    else:
        matched_specs = list(_PINNACLE_BOSS_SPECS)

    cols = {str(r["name"]) for r in db.query_all("PRAGMA table_info(uniques)")}
    has_drop_src = "drop_source" in cols

    bosses: list[BossDropTable] = []
    for spec in matched_specs:
        if has_drop_src:
            u_rows = db.query_all(
                """
                SELECT name, base_type, slot_category, explicits_json, drop_source
                FROM uniques
                WHERE lower(COALESCE(drop_source, '')) LIKE ?
                ORDER BY name ASC
                """,
                (spec["source_like"],),
            )
        else:
            u_rows = []

        drops: list[BossDropItem] = []
        seen_names: set[str] = set()
        for ur in u_rows:
            uname = str(ur["name"])
            if uname.lower() in seen_names:
                continue
            seen_names.add(uname.lower())
            base_t = str(ur["base_type"])
            slot_c = str(ur["slot_category"])
            raw_src = str(ur["drop_source"]) if ur["drop_source"] else f"Drops from {spec['name']}"
            drop_src, is_ch = _resolve_unique_drop_meta(uname, base_t, slot_c, raw_src)
            override = _UNIQUE_DROP_SOURCE_OVERRIDES.get(uname.lower())
            special_cond = override[2] if override else None
            exps, _ = _clean_unique_lines(json.loads(ur["explicits_json"] or "[]"))
            drops.append(
                BossDropItem(
                    name=uname,
                    base_type=base_t,
                    slot_category=slot_c,
                    drop_source=drop_src,
                    is_chanceable=is_ch,
                    special_condition=special_cond,
                    key_mods=exps[:4],
                )
            )

        bosses.append(
            BossDropTable(
                boss_key=str(spec["boss_key"]),
                name=str(spec["name"]),
                encounter=str(spec["encounter"]),
                mechanic=str(spec["mechanic"]),
                entry_item=str(spec["entry_item"]),
                drop_count=len(drops),
                drops=drops,
                notes=list(spec["notes"]),
            )
        )

    return BossCatalogReport(
        patch=POE2_PATCH,
        query=clean_q,
        boss_count=len(bosses),
        bosses=bosses,
    )


_LIQUID_EMOTIONS: tuple[tuple[str, str, str], ...] = (
    ("Ire", "Diluted Liquid Ire", "Distilled Ire"),
    ("Guilt", "Diluted Liquid Guilt", "Distilled Guilt"),
    ("Greed", "Diluted Liquid Greed", "Distilled Greed"),
    ("Paranoia", "Liquid Paranoia", "Distilled Paranoia"),
    ("Envy", "Liquid Envy", "Distilled Envy"),
    ("Disgust", "Liquid Disgust", "Distilled Disgust"),
    ("Despair", "Liquid Despair", "Distilled Despair"),
    ("Fear", "Concentrated Liquid Fear", "Distilled Fear"),
    ("Suffering", "Concentrated Liquid Suffering", "Distilled Suffering"),
    ("Isolation", "Concentrated Liquid Isolation", "Distilled Isolation"),
    ("Melancholy", "Potent Liquid Melancholy", "Distilled Melancholy"),
    ("Ferocity", "Potent Liquid Ferocity", "Distilled Ferocity"),
    ("Contempt", "Potent Liquid Contempt", "Distilled Contempt"),
)

_EMOTION_BY_SHORT: dict[str, tuple[str, str, str]] = {
    short.lower(): (short, liquid, legacy) for short, liquid, legacy in _LIQUID_EMOTIONS
}
_EMOTION_ALIAS_MAP: dict[str, str] = {}
for _short, _liquid, _legacy in _LIQUID_EMOTIONS:
    for _variant in (
        _short,
        _liquid,
        _legacy,
        f"Liquid {_short}",
        f"Diluted {_short}",
        f"Concentrated {_short}",
        f"Potent {_short}",
    ):
        _EMOTION_ALIAS_MAP[_variant.lower()] = _short


def _normalize_emotion_token(raw: str) -> str | None:
    clean = re.sub(r"\s+", " ", raw.strip()).lower()
    if not clean:
        return None
    if clean in _EMOTION_ALIAS_MAP:
        return _EMOTION_ALIAS_MAP[clean]
    # Also accept trailing emotion word (e.g. "ancient concentrated liquid isolation")
    last_word = clean.split()[-1]
    return _EMOTION_ALIAS_MAP.get(last_word)


def _parse_emotion_triplet(raw: str | Sequence[str]) -> list[str] | None:
    if isinstance(raw, str):
        parts = [p.strip() for p in re.split(r"[,+/|;]+", raw) if p.strip()]
    else:
        parts = []
        for item in raw:
            parts.extend(p.strip() for p in re.split(r"[,+/|;]+", str(item)) if p.strip())
    if len(parts) != 3:
        return None
    normalized: list[str] = []
    for p in parts:
        norm = _normalize_emotion_token(p)
        if norm is None:
            return None
        normalized.append(norm)
    return normalized


def _load_anoint_rows(db: GamedataDB) -> list[dict[str, Any]]:
    tables = {
        str(r["name"])
        for r in db.query_all("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    if "anoints" in tables:
        rows = db.query_all("SELECT * FROM anoints ORDER BY name ASC")
        return [
            {
                "node_id": str(r["node_id"]),
                "name": str(r["name"]),
                "emotions": [str(r["emotion_1"]), str(r["emotion_2"]), str(r["emotion_3"])],
                "recipe_key": str(r["recipe_key"]),
                "stats": json.loads(r["stats_json"] or "[]"),
            }
            for r in rows
        ]

    # Fallback: read directly from PoB2 TreeData/*/tree.json
    tree_root = get_pob2_paths().src_dir / "TreeData"
    if not tree_root.is_dir():
        return []
    ver_re = re.compile(r"^(\d+)_(\d+)$")
    cands: list[tuple[tuple[int, int], Any]] = []
    for child in tree_root.iterdir():
        m = ver_re.match(child.name)
        tj = child / "tree.json"
        if m and tj.is_file():
            cands.append(((int(m.group(1)), int(m.group(2))), tj))
    if not cands:
        return []
    cands.sort(key=lambda x: x[0], reverse=True)
    tree = json.loads(cands[0][1].read_text(encoding="utf-8", errors="replace"))
    out: list[dict[str, Any]] = []
    for nid, node in (tree.get("nodes") or {}).items():
        if not isinstance(node, dict):
            continue
        rec = node.get("recipe")
        nm = str(node.get("name") or "").strip()
        if not nm or not isinstance(rec, list) or len(rec) != 3:
            continue
        e1, e2, e3 = (str(x).strip() for x in rec)
        out.append(
            {
                "node_id": str(nid),
                "name": nm,
                "emotions": [e1, e2, e3],
                "recipe_key": f"{e1.lower()}|{e2.lower()}|{e3.lower()}",
                "stats": [str(s).strip() for s in (node.get("stats") or []) if str(s).strip()],
            }
        )
    return out


def _fetch_emotion_prices(
    short_names: set[str],
    *,
    offline_prices: bool,
    league: str,
) -> tuple[dict[str, float | None], float | None, str]:
    if offline_prices or not short_names:
        return ({s: None for s in short_names}, None, "offline")
    try:
        from poe2brain.trade.economy import EconomyService

        econ = EconomyService()
        try:
            div_quote = econ.get_price("Divine Orb", league=league)
            div_ex = (
                float(div_quote.exalted)
                if (div_quote is not None and div_quote.exalted and div_quote.exalted > 0)
                else None
            )
            prices: dict[str, float | None] = {}
            any_live = False
            for short in short_names:
                _s, liquid_name, legacy_name = _EMOTION_BY_SHORT[short.lower()]
                quote_ex: float | None = None
                for cand in (liquid_name, legacy_name):
                    try:
                        q = econ.get_price(cand, league=league)
                        if q is not None and q.exalted is not None and q.exalted > 0:
                            quote_ex = round(float(q.exalted), 2)
                            any_live = True
                            break
                    except (LookupError, ValueError, OSError, RuntimeError, TimeoutError):
                        continue
                prices[short] = quote_ex
            return prices, div_ex, ("live_economy" if any_live else "unavailable")
        finally:
            if getattr(econ, "_owns_client", False) and hasattr(econ, "http_client"):
                econ.http_client.close()
    except (ImportError, OSError, ValueError, RuntimeError, TimeoutError, LookupError):
        return ({s: None for s in short_names}, None, "unavailable")


def _hydrate_anoint_match(
    rec: dict[str, Any],
    prices: dict[str, float | None],
    div_ex: float | None,
    price_source: str,
) -> AnointMatch:
    emotions_short = list(rec["emotions"])
    emotions_liquid: list[str] = []
    emotions_legacy: list[str] = []
    details: list[AnointEmotionDetail] = []
    all_priced = True
    total_ex = 0.0

    for pos, short in enumerate(emotions_short, start=1):
        canon_short, liquid_name, legacy_name = _EMOTION_BY_SHORT.get(
            short.lower(), (short, f"Liquid {short}", f"Distilled {short}")
        )
        px = prices.get(canon_short)
        if px is None:
            all_priced = False
        else:
            total_ex += px
        emotions_liquid.append(liquid_name)
        emotions_legacy.append(legacy_name)
        details.append(
            AnointEmotionDetail(
                position=pos,
                short_name=canon_short,
                liquid_name=liquid_name,
                legacy_distilled_name=legacy_name,
                price_exalted=px,
            )
        )

    tot_ex_out = round(total_ex, 2) if (all_priced and emotions_short) else None
    tot_div_out = (
        round(tot_ex_out / div_ex, 4)
        if (tot_ex_out is not None and div_ex and div_ex > 0)
        else None
    )
    return AnointMatch(
        node_id=str(rec["node_id"]),
        notable_name=str(rec["name"]),
        emotions_short=emotions_short,
        emotions_liquid=emotions_liquid,
        emotions_legacy=emotions_legacy,
        emotions_detail=details,
        stats=list(rec["stats"]),
        total_cost_exalted=tot_ex_out,
        total_cost_divine=tot_div_out,
        price_source=price_source if tot_ex_out is not None else (
            "offline" if price_source == "offline" else "unavailable"
        ),
    )


def inspect_anoint(
    db: GamedataDB,
    query: str | None = None,
    *,
    emotions: str | Sequence[str] | None = None,
    offline_prices: bool = False,
    league: str = DEFAULT_LEAGUE,
) -> AnointLookupResult:
    """Forward (Notable -> 3 Liquid Emotions + cost) and order-sensitive Reverse lookup."""
    clean_q = query.strip() if (query and query.strip()) else None
    triplet: list[str] | None = None
    mode: str = "forward"

    if emotions is not None:
        triplet = _parse_emotion_triplet(emotions)
        if triplet is None:
            raise ValueError(
                f"Invalid --emotions {emotions!r}; expected exactly 3 valid PoE2 Liquid/Distilled "
                "Emotions (e.g. 'Paranoia,Paranoia,Envy' or 'Diluted Liquid Guilt,Liquid Disgust,"
                "Concentrated Liquid Isolation')."
            )
        mode = "reverse"
    elif clean_q is not None:
        maybe_triplet = _parse_emotion_triplet(clean_q)
        if maybe_triplet is not None:
            triplet = maybe_triplet
            mode = "reverse"
    else:
        raise ValueError("Provide a Notable name or --emotions 'E1,E2,E3'.")

    all_rows = _load_anoint_rows(db)
    if not all_rows:
        raise LookupError("No PoE2 passive tree anoint recipes found in SQLite or TreeData.")

    matched_recs: list[dict[str, Any]] = []
    other_perm_recs: list[dict[str, Any]] = []

    if mode == "reverse" and triplet is not None:
        exact_key = "|".join(e.lower() for e in triplet)
        by_key = {r["recipe_key"]: r for r in all_rows}
        exact_hit = by_key.get(exact_key)
        if exact_hit is not None:
            matched_recs.append(exact_hit)
        seen_perm_keys = {exact_key}
        for perm in itertools.permutations(triplet):
            pk = "|".join(e.lower() for e in perm)
            if pk in seen_perm_keys:
                continue
            seen_perm_keys.add(pk)
            if pk in by_key:
                other_perm_recs.append(by_key[pk])
        if not matched_recs and not other_perm_recs:
            raise LookupError(
                f"No PoE2 {POE2_PATCH} Notable anoint matches emotion sequence "
                f"{', '.join(triplet)}."
            )
        display_q = ", ".join(triplet)
    else:
        assert clean_q is not None
        q_translated = translate_zh_query(clean_q)
        q_low = q_translated.lower()
        exact = [r for r in all_rows if r["name"].lower() == q_low]
        if exact:
            matched_recs = exact
        else:
            prefix = [r for r in all_rows if r["name"].lower().startswith(q_low)]
            sub = [
                r
                for r in all_rows
                if q_low in r["name"].lower() and r not in prefix
            ]
            stat_hits = [
                r
                for r in all_rows
                if r not in prefix
                and r not in sub
                and any(q_low in s.lower() for s in r["stats"])
            ]
            matched_recs = (prefix + sub + stat_hits)[:10]
        if not matched_recs:
            raise LookupError(
                f"No PoE2 {POE2_PATCH} anointable Notable found matching '{clean_q}'."
            )
        display_q = clean_q

    needed_emotions: set[str] = set()
    for r in [*matched_recs, *other_perm_recs]:
        for e in r["emotions"]:
            canon = _normalize_emotion_token(e) or e
            needed_emotions.add(canon)

    prices, div_ex, price_source = _fetch_emotion_prices(
        needed_emotions, offline_prices=offline_prices, league=league
    )
    matches = [_hydrate_anoint_match(r, prices, div_ex, price_source) for r in matched_recs]
    other_perms = [
        _hydrate_anoint_match(r, prices, div_ex, price_source) for r in other_perm_recs
    ]
    return AnointLookupResult(
        patch=POE2_PATCH,
        mode="reverse" if mode == "reverse" else "forward",
        query=display_q,
        matches=matches,
        other_permutations=other_perms,
        offline_prices=offline_prices,
    )


_CATALYST_TAG_MAP: dict[str, list[str]] = {
    "adaptive": ["attribute"],
    "carapace": ["armour", "evasion", "energy_shield", "defences"],
    "chayula's": ["chaos"],
    "esh's": ["lightning"],
    "flesh": ["life"],
    "necrotic": ["minion"],
    "neural": ["mana"],
    "reaver": ["attack"],
    "sibilant": ["caster"],
    "skittering": ["speed"],
    "tul's": ["cold"],
    "uul-netol's": ["physical"],
    "xoph's": ["fire"],
}

_CATALYST_USAGE_RULES: list[str] = [
    "Maximum Quality cap is 20% on Rings, Amulets, and Jewels.",
    "Quality added per use: +5% on Normal, +2% on Magic, +1% on Rare or Unique items.",
    "Applying a different Catalyst replaces the existing Catalyst quality type.",
    "Standard Catalysts apply to Rings and Amulets; Refined Catalysts apply to Jewels.",
    "Catalyst quality scales matching-tag explicit/implicit modifier values by up to +20%.",
]


def _catalyst_tags_for_name(name: str, desc: str) -> list[str]:
    clean = re.sub(r"^refined\s+", "", name.strip(), flags=re.IGNORECASE)
    prefix = clean.split()[0].lower() if clean else ""
    if prefix in _CATALYST_TAG_MAP:
        return list(_CATALYST_TAG_MAP[prefix])
    m = re.search(r"enhances\s+(.+?)\s+modifiers\s+on\s+a", desc, re.IGNORECASE)
    if m:
        raw = m.group(1).lower()
        return [
            re.sub(r"\s+", "_", tok.strip())
            for tok in re.split(r",|\band\b", raw)
            if tok.strip()
        ]
    return []


def inspect_catalysts(
    db: GamedataDB,
    query: str | None = None,
    *,
    target: str = "all",
) -> CatalystCatalogReport:
    """Return all PoE2 Breach Catalysts with exact mod-tag boost mappings and usage rules."""
    rows = db.query_all(
        """
        SELECT lever_id, name, description
        FROM crafting_levers
        WHERE category = 'catalyst' AND is_active_drop_in_patch = 1
        ORDER BY name ASC
        """
    )
    total_catalysts = len(rows)
    target_norm = (target or "all").strip().lower()
    if target_norm not in ("all", "jewellery", "jewelry", "ring", "amulet", "jewel"):
        raise ValueError(
            f"Invalid catalyst target filter {target!r}; expected all, jewellery, or jewel."
        )
    if target_norm in ("jewelry", "ring", "amulet"):
        target_norm = "jewellery"

    clean_q = translate_zh_query(query.strip()) if (query and query.strip()) else None
    q_low = clean_q.lower() if clean_q else None

    entries: list[CatalystEntry] = []
    for r in rows:
        name = str(r["name"])
        desc = str(r["description"] or "").strip()
        first_line = desc.splitlines()[0].strip() if desc else ""
        is_refined = name.lower().startswith("refined ") or "on a jewel" in desc.lower()
        target_slot = "Jewel" if is_refined else "Ring / Amulet"
        tags = _catalyst_tags_for_name(name, desc)

        if target_norm == "jewellery" and is_refined:
            continue
        if target_norm == "jewel" and not is_refined:
            continue

        if q_low:
            hay = f"{name} {target_slot} {' '.join(tags)} {desc}".lower()
            q_tokens = [t for t in extract_query_tokens(q_low) if t not in FTS_STOPWORDS]
            if q_tokens and not all(tok in hay for tok in q_tokens):
                continue

        entries.append(
            CatalystEntry(
                lever_id=str(r["lever_id"]),
                name=name,
                target_slot=target_slot,
                is_refined_jewel_catalyst=is_refined,
                mod_tags=tags,
                quality_cap_pct=20,
                quality_per_use={"normal": 5, "magic": 2, "rare": 1, "unique": 1},
                description=first_line,
            )
        )

    return CatalystCatalogReport(
        patch=POE2_PATCH,
        query=clean_q,
        target_filter=target_norm,
        total_catalysts=total_catalysts,
        count=len(entries),
        quality_cap_pct=20,
        usage_rules=list(_CATALYST_USAGE_RULES),
        catalysts=entries,
    )


_SPIRIT_BONUS_RE = re.compile(r"\+(\d+)\s+to\s+Spirit\b", re.IGNORECASE)


def _classify_quest_categories(reward_kind: str, stat_text: str, quest_points: int) -> list[str]:
    cats: list[str] = []
    st_low = stat_text.lower()
    if reward_kind == "choice":
        cats.append("choice")
    if reward_kind == "skill_points" or quest_points > 0:
        cats.append("skill")
    if "spirit" in st_low:
        cats.append("spirit")
    if "resistance" in st_low:
        cats.append("resist")
    if "maximum life" in st_low or "maximum mana" in st_low:
        cats.append("life_mana")
    if not cats:
        cats.append(reward_kind)
    return cats


def inspect_quests(
    db: GamedataDB,
    *,
    act: int | None = None,
    kind: str = "all",
) -> QuestChecklistReport:
    """Return all 29 permanent PoE2 campaign quest rewards with Act and kind filters."""
    kind_norm = (kind or "all").strip().lower()
    valid_kinds = ("all", "spirit", "resist", "skill", "choice")
    if kind_norm not in valid_kinds:
        raise ValueError(
            f"Invalid quest kind {kind!r}; expected one of {', '.join(valid_kinds)}."
        )

    all_rows = db.query_all(
        """
        SELECT * FROM quest_rewards
        ORDER BY act ASC, area_level ASC, quest_key ASC
        """
    )

    total_spirit = 0
    total_skill_pts = 0
    fixed_resists: list[str] = []
    choice_count = 0
    entries: list[QuestRewardEntry] = []

    for r in all_rows:
        r_act = int(r["act"])
        r_kind = str(r["reward_kind"])
        st_txt = str(r["stat_text"])
        qp = int(r["quest_points"] or 0)
        opts = json.loads(r["options_json"] or "[]")
        cats = _classify_quest_categories(r_kind, st_txt, qp)

        # Catalog-wide totals (always reflect the complete 29-row campaign baseline)
        if r_kind == "permanent_stat":
            sp_m = _SPIRIT_BONUS_RE.search(st_txt)
            if sp_m:
                total_spirit += int(sp_m.group(1))
            if "resistance" in st_txt.lower():
                fixed_resists.append(f"{r['act_label']} ({r['source']}): {st_txt}")
        if qp > 0:
            total_skill_pts += qp
        if r_kind == "choice":
            choice_count += 1

        if act is not None and r_act != act:
            continue
        if kind_norm != "all" and kind_norm not in cats:
            continue

        entries.append(
            QuestRewardEntry(
                quest_key=str(r["quest_key"]),
                act=r_act,
                act_label=str(r["act_label"]),
                area=str(r["area"]),
                area_level=int(r["area_level"]),
                source=str(r["source"]),
                reward_kind=r_kind,
                stat_text=st_txt,
                options=opts,
                quest_points=qp,
                categories=cats,
            )
        )

    return QuestChecklistReport(
        patch=POE2_PATCH,
        act_filter=act,
        kind_filter=kind_norm,
        total_catalog_quests=len(all_rows),
        count=len(entries),
        total_spirit_bonus=total_spirit,
        total_weapon_set_skill_points=total_skill_pts,
        fixed_resist_bonuses=fixed_resists,
        choice_quests_count=choice_count,
        quests=entries,
    )


_MILESTONE_CHECKPOINTS: tuple[MilestoneCheckpoint, ...] = (
    MilestoneCheckpoint(
        stage="campaign",
        sub_stage="Acts 1-2 (Early Campaign)",
        area_level_range="1-32",
        character_level_range="1-32",
        elemental_res_target="30%-50% Fire/Cold/Lightning (prioritize boss element per Act)",
        chaos_res_target="0%+ (optional before Act 3)",
        life_target="350-750 Life",
        es_target="200-500 ES (or hybrid 600+ combined)",
        phys_max_hit_target="700-1,500",
        ele_max_hit_target="1,200-2,500",
        spirit_target="30 Spirit (King in the Mists, Act 1 Freythorn)",
        mitigation_targets=[
            "Socket Iron/Elemental Runes in weapon & armour as soon as drops appear",
            "Equip 1-2 defensive Charms (Freeze / Stun / Bleed) after Act 2 Valley of the Titans",
        ],
        movement_speed_target="10%-20% on Boots",
        single_target_dps_target="500-4,000 DPS",
        key_priorities=[
            "Complete Act 1 Beira (+10% Cold), King in the Mists (+30 Spirit), "
            "Candlemass (+20 Life).",
            "Upgrade weapon base every ~8-10 levels; vendor-check for flat damage + "
            "% Phys / +Spell Levels.",
        ],
    ),
    MilestoneCheckpoint(
        stage="campaign",
        sub_stage="Acts 3-6 (Mid/Late Campaign -> Endgame Entry)",
        area_level_range="33-64",
        character_level_range="33-65",
        elemental_res_target=(
            "60%-75% all Elemental (offsets Act resistance penalties up to -60% endgame)"
        ),
        chaos_res_target="0%-20%+",
        life_target="1,400-1,800+ Life",
        es_target="1,500-2,500+ ES (for pure ES / hybrid)",
        phys_max_hit_target="2,500-3,800",
        ele_max_hit_target="5,500-8,500",
        spirit_target=(
            "100 Spirit (Act 1 King in the Mists +30, Act 3 Ignagduk +30, +40 Acts 5-6)"
        ),
        mitigation_targets=[
            "40%+ Evasion OR 35%+ Armour OR 25%+ Block / Deflection",
            "Complete first 2 Ascendancy Trials (4 Ascendancy Points) before mapping",
        ],
        movement_speed_target="20%-25% on Boots",
        single_target_dps_target="10,000-30,000 DPS",
        key_priorities=[
            "Collect all permanent campaign bonuses (`poe2 wiki quests`): "
            "+100 Spirit, +24 Weapon Set Passive Points, +10% Cold/Lightning/Fire.",
            "Unlock 4-link (Greater Jeweller's Orb) on main clear/boss skill.",
        ],
    ),
    MilestoneCheckpoint(
        stage="early-maps",
        sub_stage="Early Maps (Waystone Tiers T1-T5)",
        area_level_range="65-69",
        character_level_range="65-78",
        elemental_res_target=(
            "75% Fire / 75% Cold / 75% Lightning (strictly capped; +10% overcap ideal)"
        ),
        chaos_res_target=">= 0% (25%+ strongly recommended; Chaos deals 2x damage to ES in PoE2!)",
        life_target="2,000-2,600+ Life",
        es_target="3,500-4,500+ ES (pure ES / CI)",
        phys_max_hit_target=">= 4,500",
        ele_max_hit_target=">= 12,000",
        spirit_target=(
            "100-130+ Spirit (all 3 campaign Spirit bosses + optional amulet/chest Spirit)"
        ),
        mitigation_targets=[
            "Evasion builds: 55%+ Evade Chance + 25%+ Deflection",
            "Armour builds: 6,000+ Armour (prioritize 'Armour also applies to Elemental Damage')",
            "Block builds: 35%-50% Block (cap 50% in PoE2 0.3+) or ES recharge/leech recovery",
        ],
        movement_speed_target="25%-30% on Boots",
        single_target_dps_target="40,000-120,000 DPS",
        key_priorities=[
            "Fix uncapped resists via Runes/Rings before pushing Waystone tiers "
            "(`poe2 pob fix-gaps`).",
            "Complete 3rd Ascendancy Trial (6 Ascendancy Points) and upgrade main skill "
            "to 4-5 links (Lv 17-18 gem).",
        ],
    ),
    MilestoneCheckpoint(
        stage="t15",
        sub_stage="Endgame Juiced Maps (Waystone Tiers T15-T16)",
        area_level_range="79-82",
        character_level_range="85-95",
        elemental_res_target=(
            "75%+ Elemental with +30% Overcap (105% uncapped vs -30% Exposure / Elemental "
            "Weakness) or 78%+ Max Res"
        ),
        chaos_res_target=">= 50% (75% ideal; Chaos Inoculation = immune)",
        life_target="2,800-3,500+ Life",
        es_target="6,000-8,500+ ES (CI/ES) or 4,500+ Hybrid Life+ES",
        phys_max_hit_target=">= 10,000 (13,000+ HC)",
        ele_max_hit_target=">= 25,000 (35,000+ HC)",
        spirit_target="130-180+ Spirit (supports Meta-Trigger / Herald / Reservation loop)",
        mitigation_targets=[
            "Evasion/Deflection: 65%+ Evade + 40%+ Deflection (40% hit reduction, cap 95%)",
            "Armour: 15,000+ Armour + 'Armour applies to Elemental' (PoE2 ArmourRatio=10)",
            "50% Block cap (Tower/Crest Shield, Targe, or Buckler) + up to 6 Charm slots "
            "(Bleed/Freeze/Stun coverage)",
            "Use `poe2 wiki regex --domain waystone --avoid-hazards` to filter brick mods",
        ],
        movement_speed_target="30%-35% on Boots",
        single_target_dps_target="300,000-1,200,000 DPS",
        key_priorities=[
            "Complete 4th Ascendancy Trial (8 Ascendancy Points) and 5-link "
            "(Perfect Jeweller's Orb) Lv 19-20 main skill.",
            "Anoint Amulet (`poe2 wiki anoint`), apply 20% Catalysts "
            "(`poe2 wiki catalysts`), and socket ilvl 81-82 gear.",
        ],
    ),
    MilestoneCheckpoint(
        stage="pinnacle",
        sub_stage="T4 Pinnacle Bosses (Arbiter, Xesht, King, Olroth, Zarokh, Trialmaster)",
        area_level_range="82+",
        character_level_range="90-100",
        elemental_res_target=(
            "75%+ Elemental (+30% Overcap vs -30% Exposure or 80%+ Max Elemental Res)"
        ),
        chaos_res_target="75% Chaos Resistance (or Chaos Inoculation)",
        life_target="3,200-4,500+ Life (with strong mitigation/leech)",
        es_target="8,000-12,000+ ES (CI/ES)",
        phys_max_hit_target=">= 15,000 (20,000+ HC / Trialmaster)",
        ele_max_hit_target=">= 40,000 (55,000+ HC / Arbiter)",
        spirit_target="150-220+ Spirit",
        mitigation_targets=[
            "Crit-damage reduction or 65%+ Evasion + 50%+ Deflection / 50% Block / 20k+ Armour",
            "Sekhema Zarokh: 75% Honour Resistance + 18-slot Relic Altar (`poe2 wiki relic`; "
            "Ward damage causes Honour loss in 1.0.0)",
            "Sustained recovery (Life/ES Leech, Recoup, or high Regen/Recharge) "
            "for multi-phase fights",
        ],
        movement_speed_target=(
            ">= 30%-35% (mandatory for Arbiter flame corridors & Zarokh hourglass)"
        ),
        single_target_dps_target="1,500,000-5,000,000+ DPS (10M+ for instant phase skips)",
        key_priorities=[
            "Verify build against `poe2 pob audit --overcap 30` and `poe2 pob hc-audit` "
            "before spending Crisis Fragments / Breachstones.",
            "Lv 20-21 (+20% Quality) main skill gems and endgame Lineage Supports "
            "where applicable.",
        ],
    ),
)

_STAGE_ALIASES: dict[str, str] = {
    "all": "all",
    "campaign": "campaign",
    "acts": "campaign",
    "leveling": "campaign",
    "early-maps": "early-maps",
    "early_maps": "early-maps",
    "earlymaps": "early-maps",
    "maps": "early-maps",
    "t1-t5": "early-maps",
    "t15": "t15",
    "t15-t16": "t15",
    "endgame": "t15",
    "pinnacle": "pinnacle",
    "boss": "pinnacle",
    "bosses": "pinnacle",
    "uber": "pinnacle",
}


def inspect_milestones(*, stage: str = "all") -> MilestoneReport:
    """Return deterministic PoE2 Campaign -> Early Maps -> T15 -> Pinnacle checkpoints."""
    raw_stage = (stage or "all").strip().lower()
    norm_stage = _STAGE_ALIASES.get(raw_stage)
    if norm_stage is None:
        raise ValueError(
            f"Invalid milestone stage {stage!r}; expected all, campaign, "
            "early-maps, t15, or pinnacle."
        )
    if norm_stage == "all":
        selected = list(_MILESTONE_CHECKPOINTS)
    else:
        selected = [cp for cp in _MILESTONE_CHECKPOINTS if cp.stage == norm_stage]
    return MilestoneReport(
        patch=POE2_PATCH,
        stage_filter=norm_stage,
        count=len(selected),
        checkpoints=selected,
    )
