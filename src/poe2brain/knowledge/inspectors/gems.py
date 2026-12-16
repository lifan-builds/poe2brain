# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Gem lookup, level scaling, quality effects, and ascendancy changes."""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import defaultdict
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path

from poe2brain.config import POE2_PATCH
from poe2brain.i18n.resolver import translate_query
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.inspectors.models import AscendancyInspectionWithDeltas, GemInspection
from poe2brain.knowledge.mechanics import GEM_GENERIC_TAGS, ROMAN_SUFFIX_RE
from poe2brain.knowledge.meta import MetaService
from poe2brain.knowledge.patch_deltas import list_1_0_deltas_for_names, lookup_1_0_delta
from poe2brain.knowledge.zh_aliases import (
    contains_cjk,
    resolve_fuzzy_zh_candidates,
)
from poe2brain.models.knowledge import GemLevelSnapshot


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


@lru_cache(maxsize=4)
def _gem_index(
    path: Path, mtime_ns: int
) -> tuple[
    dict[str, list[sqlite3.Row]],
    dict[str, str],
    dict[str, str],
    dict[str, list[str]],
    dict[str, set[str]],
    dict[tuple[bool, str], set[int]],
    list[sqlite3.Row],
]:
    """Index each synced database once, including the joins used by gem inspection."""
    with GamedataDB(path, auto_sync=False) as db:
        rows = db.query_all("SELECT * FROM gems WHERE is_live_poe2 = 1")

    by_name: dict[str, list[sqlite3.Row]] = defaultdict(list)
    by_id: dict[str, str] = {}
    by_stem: dict[str, str] = {}
    tiers: dict[str, list[str]] = defaultdict(list)
    recommended_by: dict[str, set[str]] = defaultdict(set)
    tagged: dict[tuple[bool, str], set[int]] = defaultdict(set)
    for i, row in enumerate(rows):
        name = row["name"]
        by_name[name.casefold()].append(row)
        by_id[row["id"].casefold()] = name
        support = row["gem_kind"] in ("support", "lineage_support")
        for tag in json.loads(row["tags_json"]):
            tagged[support, tag].add(i)
        for sid in json.loads(row["recommended_supports_json"]):
            recommended_by[sid.rsplit("/", 1)[-1]].add(name)

    # Prefer the lowest support tier when several metadata IDs share a stem.
    for row in sorted(rows, key=lambda r: (r["support_tier"] or 99, len(r["id"]))):
        name = row["name"]
        family = tiers[ROMAN_SUFFIX_RE.sub("", name)]
        if name not in family:
            family.append(name)
        for identifier in (row["id"], *json.loads(row["alias_ids_json"])):
            key = identifier.casefold()
            by_id.setdefault(key, name)
            tail = key.rsplit("/", 1)[-1]
            if tail.startswith(("supportgem", "skillgem")):
                stem = tail.removeprefix("supportgem").removeprefix("skillgem")
                by_stem.setdefault(stem, name)
                if tail.startswith("skillgem") and stem.endswith("support"):
                    by_stem.setdefault(stem.removesuffix("support"), name)
    return by_name, by_id, by_stem, tiers, recommended_by, tagged, rows


@lru_cache(maxsize=4)
def _unobtainable_gem_index(
    path: Path, mtime_ns: int
) -> tuple[
    dict[str, list[sqlite3.Row]],
    dict[str, str],
    dict[str, str],
]:
    """Index non-live / 1.0-removed gems on demand (only queried after a live lookup miss)."""
    with GamedataDB(path, auto_sync=False) as db:
        rows = db.query_all("SELECT * FROM gems WHERE is_live_poe2 = 0")

    by_name: dict[str, list[sqlite3.Row]] = defaultdict(list)
    by_id: dict[str, str] = {}
    by_stem: dict[str, str] = {}
    for row in rows:
        name = row["name"]
        by_name[name.casefold()].append(row)
        by_id[row["id"].casefold()] = name

    for row in sorted(rows, key=lambda r: (r["support_tier"] or 99, len(r["id"]))):
        name = row["name"]
        for identifier in (row["id"], *json.loads(row["alias_ids_json"])):
            key = identifier.casefold()
            by_id.setdefault(key, name)
            tail = key.rsplit("/", 1)[-1]
            if tail.startswith(("supportgem", "skillgem")):
                stem = tail.removeprefix("supportgem").removeprefix("skillgem")
                by_stem.setdefault(stem, name)
                if tail.startswith("skillgem") and stem.endswith("support"):
                    by_stem.setdefault(stem.removesuffix("support"), name)
    return by_name, by_id, by_stem


def merge_gem_rows(
    db: GamedataDB,
    rows: list[sqlite3.Row],
    *,
    resolved_from: str | None = None,
    levels: Sequence[int] | None = None,
    quality: int = 20,
    obtainable: bool = True,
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

    _, by_id, _, tiers, recommended_by, tagged, live_rows = _gem_index(
        db.db_path, db.db_path.stat().st_mtime_ns
    )
    tier_variants = tiers.get(ROMAN_SUFFIX_RE.sub("", name), [])
    recommended_names: list[str] = []
    for sid in rec_support_ids:
        key = sid.casefold()
        alt = key.replace("/gems/", "/gem/") if "/gems/" in key else key.replace("/gem/", "/gems/")
        sname = by_id.get(key) or by_id.get(alt)
        if sname and sname not in recommended_names:
            recommended_names.append(sname)

    gameplay_tags = [t for t in tags if t not in GEM_GENERIC_TAGS]
    compatible_gems: list[str] = []
    used_exact_rpn = False
    try:
        from poe2brain.knowledge.support_matcher import (
            has_offline_rpn_tables,
            match_skills_for_support,
            match_supports_for_skill,
        )

        if has_offline_rpn_tables(db):
            if is_support_gem:
                rev = match_skills_for_support(
                    db,
                    name,
                    include_unobtainable=not obtainable,
                    limit=10,
                )
                if rev.skills:
                    compatible_gems = [m.name for m in rev.skills[:10]]
                    used_exact_rpn = True
            else:
                fwd = match_supports_for_skill(
                    db,
                    name,
                    include_unobtainable=not obtainable,
                )
                if fwd.supports:
                    for sm in fwd.supports:
                        if sm.name not in recommended_names and sm.name not in compatible_gems:
                            compatible_gems.append(sm.name)
                        if len(compatible_gems) >= 10:
                            break
                    used_exact_rpn = True
    except (LookupError, RuntimeError, ValueError):
        pass

    if not used_exact_rpn:
        if is_support_gem:
            for r in candidates[:2]:
                tail = r["id"].rsplit("/", 1)[-1]
                for gname in sorted(recommended_by.get(tail, ()))[:10]:
                    if gname not in compatible_gems:
                        compatible_gems.append(gname)

        if gameplay_tags and (not is_support_gem or len(compatible_gems) < 8):
            hits = set().union(
                *(tagged.get((not is_support_gem, t), ()) for t in gameplay_tags[:4])
            )
            scored = []
            for i in sorted(hits)[: 30 if is_support_gem else 40]:
                hit = live_rows[i]
                overlap = len(set(json.loads(hit["tags_json"])).intersection(gameplay_tags))
                scored.append((-overlap, -(hit["support_tier"] or 1), hit["name"]))
            for _, _, gname in sorted(scored):
                if gname not in recommended_names and gname not in compatible_gems:
                    compatible_gems.append(gname)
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
    if not obtainable:
        unobt_warn = (
            f"[1.0已移除/不可获取] HISTORICAL/UNOBTAINABLE IN PATCH {POE2_PATCH}: '{name}' can no "
            f"longer be obtained in live PoE2 {POE2_PATCH} (shown via --include-unobtainable)."
        )
        warning = unobt_warn if warning is None else f"{unobt_warn} {warning}"
        if unobt_warn not in stat_lines:
            stat_lines.append(unobt_warn)
    elif delta is not None and warning is None:
        if delta.change_type == "removed":
            warning = (
                f"[1.0已移除/不可获取] REMOVED IN PATCH 1.0.0: '{name}' can no longer be "
                "obtained in PoE2 1.0.0."
            )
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
        obtainable=obtainable,
        filtered_unobtainable=False,
        patch_1_0_delta=delta,
    )


def inspect_gem(
    db: GamedataDB,
    name_or_id: str,
    *,
    levels: Sequence[int] | None = None,
    quality: int = 20,
    include_unobtainable: bool = False,
) -> GemInspection:
    orig_raw = name_or_id.strip()
    q = translate_query(db, orig_raw, "gem")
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
    path = db.ensure_db()
    mtime_ns = path.stat().st_mtime_ns
    by_name, by_id, by_stem, *_ = _gem_index(path, mtime_ns)
    stripped_sup = re.sub(r"\s+support$", "", q_norm, flags=re.IGNORECASE).strip()
    target = by_id.get(q_norm.casefold(), q_norm)
    tiered = tuple(f"{stripped_sup} {n}" for n in ("I", "II", "III"))
    for candidate in (target, stripped_sup, *tiered):
        rows = by_name.get(candidate.casefold())
        if rows:
            resolved = orig_raw if orig_raw.casefold() != rows[0]["name"].casefold() else None
            return merge_gem_rows(db, rows, resolved_from=resolved, levels=levels, quality=quality)

    condensed = re.sub(r"[^A-Za-z0-9]", "", stripped_sup).lower()
    if condensed in by_stem:
        rows = by_name[by_stem[condensed].casefold()]
        return merge_gem_rows(db, rows, resolved_from=q, levels=levels, quality=quality)

    # Check non-live / 1.0-removed gems before raising LookupError so callers get a clear
    # [1.0已移除/不可获取] filtered summary by default or the full historical record with
    # include_unobtainable=True.
    u_by_name, u_by_id, u_by_stem = _unobtainable_gem_index(path, mtime_ns)
    u_target = u_by_id.get(q_norm.casefold(), q_norm)
    u_rows: list[sqlite3.Row] | None = None
    for candidate in (u_target, stripped_sup, *tiered):
        hit_rows = u_by_name.get(candidate.casefold())
        if hit_rows:
            u_rows = hit_rows
            break
    if u_rows is None and condensed in u_by_stem:
        u_rows = u_by_name[u_by_stem[condensed].casefold()]
    if u_rows is not None:
        resolved = orig_raw if orig_raw.casefold() != u_rows[0]["name"].casefold() else None
        if include_unobtainable:
            return merge_gem_rows(
                db,
                u_rows,
                resolved_from=resolved,
                levels=levels,
                quality=quality,
                obtainable=False,
            )
        u_primary = u_rows[0]
        u_name = str(u_primary["name"])
        u_delta = lookup_1_0_delta(u_name, entity_type="gem", db=db)
        warn_msg = (
            f"[1.0已移除/不可获取] REMOVED IN PATCH {POE2_PATCH}: '{u_name}' was removed or is "
            f"unobtainable in PoE2 {POE2_PATCH} (filtered by default; pass --include-unobtainable "
            "to inspect historical entry)."
        )
        stat_lines = [warn_msg]
        if u_delta is not None and u_delta.summary:
            stat_lines.append(u_delta.summary)
        return GemInspection(
            id=str(u_primary["id"]),
            name=u_name,
            gem_kind=str(u_primary["gem_kind"]),
            description=warn_msg,
            tags=list(json.loads(u_primary["tags_json"] or "[]")),
            stat_lines=stat_lines,
            copy_limit_rule=(
                f"Unobtainable in PoE2 {POE2_PATCH} "
                "(retained in SQLite only for legacy build import)."
            ),
            resolved_from=resolved,
            warning=warn_msg,
            obtainable=False,
            filtered_unobtainable=True,
            patch_1_0_delta=u_delta,
        )

    delta_hit = lookup_1_0_delta(q_norm, entity_type="gem", db=db) or (
        lookup_1_0_delta(orig_raw, entity_type="gem", db=db) if orig_raw != q_norm else None
    )
    if delta_hit is not None:
        if delta_hit.renamed_from:
            old_rows = by_name.get(delta_hit.renamed_from.casefold())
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
            "lineage_support" if is_lineage_delta else ("support" if is_support_delta else "active")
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
        is_removed_delta = delta_hit.change_type == "removed"
        badge = (
            "[1.0已移除/不可获取] REMOVED IN PATCH 1.0.0"
            if is_removed_delta
            else ("NEW IN PATCH 1.0.0" if delta_hit.change_type == "added" else "PATCH 1.0.0 DELTA")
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
            obtainable=not is_removed_delta,
            filtered_unobtainable=is_removed_delta and not include_unobtainable,
            patch_1_0_delta=delta_hit,
        )

    needle = stripped_sup.casefold()
    fuzzy = min((k for k in by_name if needle in k), key=lambda k: (len(k), k), default=None)
    if fuzzy:
        return merge_gem_rows(db, by_name[fuzzy], resolved_from=q, levels=levels, quality=quality)

    import difflib

    close_keys = difflib.get_close_matches(needle, list(by_name.keys()), n=3, cutoff=0.6)
    suggestions = [str(by_name[k][0]["name"]) for k in close_keys if by_name.get(k)]
    did_you_mean = f" Did you mean: {', '.join(suggestions)}?" if suggestions else ""
    raise LookupError(f"No live PoE2 {POE2_PATCH} gem found matching '{name_or_id}'.{did_you_mean}")
