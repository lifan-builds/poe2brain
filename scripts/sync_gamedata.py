#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Deterministic PoE2 gamedata compiler -> SQLite + FTS5 (`data/poe2.sqlite`).

Joins MIT upstream datasets + bundled community spawn weights & mechanics rules:
1. RePoE2 (`repoe-fork/poe2` MIT): base_items, mods, augments, keywords, skill_gems
2. Exiled Exchange 2 (`Kvan7/Exiled-Exchange-2` MIT): items.ndjson whitelist & remnants.json
3. PathOfBuilding-PoE2 (`PathOfBuildingCommunity/PathOfBuilding-PoE2` MIT): Gems, Essence, Uniques
4. Bundled `data/modsview_weights.json.gz` + `data/weights_overrides.json`
5. Bundled `data/mechanics_facts.json`
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from poe2brain.config import (
    BUNDLED_DATA_DIR,
    DEFAULT_PATCH,
    get_cache_dir,
    get_pob2_paths,
    get_target_gamedata_db_path,
    get_target_gamedata_tree_archive,
)

SYNC_PATCH: str = os.environ.get("POE2BRAIN_PATCH", "").strip() or DEFAULT_PATCH

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from gamedata.conquerors_parsers import (  # noqa: E402
    build_conquerors_crafting_lever_rows,
    build_conquerors_gem_rows,
    build_conquerors_unique_rows,
    enrich_and_supplement_granted_skills,
    load_conquerors_preview,
)
from gamedata.ee2_parsers import (  # noqa: E402
    EE2_RAW_BASE_URL as EE2_RAW_BASE_URL,
)
from gamedata.ee2_parsers import (  # noqa: E402
    HTML_TAG_RE as HTML_TAG_RE,
)
from gamedata.ee2_parsers import (  # noqa: E402
    MARKUP_LINK_RE as MARKUP_LINK_RE,
)
from gamedata.ee2_parsers import (  # noqa: E402
    MARKUP_SINGLE_RE as MARKUP_SINGLE_RE,
)
from gamedata.ee2_parsers import (  # noqa: E402
    PATCH_1_0_REMOVED_AUGMENTS,
    PATCH_1_0_REMOVED_LEVERS,
    build_augment_rows,
    build_base_item_rows,
    build_crafting_lever_rows,
    build_gem_rows,
    build_keyword_rows,
    build_mechanics_fact_rows,
    build_mod_tier_rows,
    build_patch_1_0_delta_rows,
    build_remnant_recipe_rows,
    build_supplemental_unique_rows,
    extract_ee2_icon_maps,
    load_ee2_live_index,
    load_ee2_localized_aliases,
    load_ee2_namespace_entries,
    load_zh_localization_rows,
)
from gamedata.ee2_parsers import (  # noqa: E402
    REPOE_BASE_URL as REPOE_BASE_URL,
)
from gamedata.ee2_parsers import (  # noqa: E402
    REPOE_FILES as REPOE_FILES,
)
from gamedata.ee2_parsers import (  # noqa: E402
    _download_if_missing as _download_if_missing,
)
from gamedata.ee2_parsers import (  # noqa: E402
    clean_ggg_markup as clean_ggg_markup,
)
from gamedata.ee2_parsers import (  # noqa: E402
    ensure_upstream_cache as ensure_upstream_cache,
)
from gamedata.ee2_parsers import (  # noqa: E402
    gen_type_id_to_side as gen_type_id_to_side,
)
from gamedata.ee2_parsers import (  # noqa: E402
    infer_keyword_category as infer_keyword_category,
)
from gamedata.ee2_parsers import (  # noqa: E402
    map_base_to_poe2db_slug as map_base_to_poe2db_slug,
)
from gamedata.filter_1_0_parsers import (  # noqa: E402
    apply_filter_1_0_augments,
    apply_filter_1_0_base_items,
    apply_filter_1_0_crafting_levers,
    apply_filter_1_0_gems,
    load_filter_1_0_manifest,
)
from gamedata.pob_parsers import (  # noqa: E402
    build_gem_granted_effect_rows as build_gem_granted_effect_rows,
)
from gamedata.pob_parsers import (  # noqa: E402
    merge_gem_pob_quality_stats as merge_gem_pob_quality_stats,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_anoints as parse_pob_anoints,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_augment_meta as parse_pob_augment_meta,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_essences as parse_pob_essences,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_gems as parse_pob_gems,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_granted_skills as parse_pob_granted_skills,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_quest_rewards as parse_pob_quest_rewards,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_skill_effect_types as parse_pob_skill_effect_types,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_skill_mechanics as parse_pob_skill_mechanics,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_skills as parse_pob_skills,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_spectres as parse_pob_spectres,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_uniques as parse_pob_uniques,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_pob_veiled_mods as parse_pob_veiled_mods,
)
from gamedata.pob_parsers import (  # noqa: E402
    parse_verisium_crafts as parse_verisium_crafts,
)
from gamedata.poe2db_overlays import (  # noqa: E402
    SPECTRES_OVERLAY,
    UNIQUE_MODS_OVERLAY,
    apply_spectres_overlay,
    apply_unique_mods_overlay,
    blank_live_unique_names,
    build_spectres_overlay,
    build_unique_mods_overlay,
    load_overlay,
    write_overlay,
)
from gamedata.schema import ensure_rpn_support_tables, init_schema  # noqa: E402
from gamedata.tree_lua_compiler import (  # noqa: E402
    TREE_1_0_LUA_GZ_FILENAME,
    compile_ggg_1_0_tree_lua_gz,
    is_ggg_1_0_tree_export_payload,
)
from gamedata.tree_parsers import (  # noqa: E402
    discover_pob2_tree_data as discover_pob2_tree_data,
)
from gamedata.tree_parsers import (  # noqa: E402
    ensure_ggg_skilltree_cache as ensure_ggg_skilltree_cache,
)
from gamedata.tree_parsers import (  # noqa: E402
    load_passive_tree_bundle as load_passive_tree_bundle,
)
from gamedata.tree_parsers import (  # noqa: E402
    load_passive_tree_rows as load_passive_tree_rows,
)
from gamedata.tree_parsers import (  # noqa: E402
    load_tree_payload,
    parse_passive_tree_bundle,
)
from gamedata.tree_parsers import (  # noqa: E402
    resolve_passive_tree_source as resolve_passive_tree_source,
)


def _publish_catalog(
    staged_db: Path,
    database: Path,
    staged_tree: Path,
    *,
    source: os.stat_result | None = None,
) -> None:
    """Serialize publishers with an OS-released SQLite lock, even after process termination."""
    cache = database.parent / ".cache"
    cache.mkdir(exist_ok=True)
    with closing(sqlite3.connect(cache / "gamedata-publish.lock")) as lock:
        lock.execute("BEGIN EXCLUSIVE")
        previous = cache / f"{database.name}.previous"
        if previous.exists():
            raise FileExistsError(f"Interrupted refresh. Inspect {previous} and its tree.")
        if source is not None and not os.path.samestat(source, database.stat()):
            raise RuntimeError("Catalog changed during refresh. Retry with the new catalog.")
        if not staged_tree.is_file():
            os.replace(staged_db, database)
            return
        archive = get_target_gamedata_tree_archive(database)
        try:
            if database.exists():
                os.link(database, previous)
            os.replace(staged_db, database)
            os.replace(staged_tree, archive)
        finally:
            # A failed second rename leaves its source intact, even on Ctrl-C.
            if not staged_db.exists() and staged_tree.exists():
                if previous.exists():
                    os.replace(previous, database)
                else:
                    database.unlink()
            previous.unlink(missing_ok=True)


def _maybe_refresh_tree_1_0_lua_gz(
    tree_json_path: Path | None,
    tree_version: str,
    bundled_dir: Path,
    *,
    output: Path | None = None,
    cur: sqlite3.Cursor | None = None,
    pob_data_dir: Path | None = None,
) -> dict[str, int] | None:
    """Refresh `bundled_dir/tree_1_0.lua.gz` when syncing from an official GGG 1.0 tree JSON."""
    if tree_json_path is None or not tree_json_path.name.lower().endswith((".json", ".json.gz")):
        return None
    if not tree_json_path.is_file():
        return None
    ver_nums = [int(n) for n in re.findall(r"\d+", str(tree_version or ""))]
    if len(ver_nums) < 2 or (ver_nums[0], ver_nums[1]) < (1, 0):
        return None
    return _compile_passive_archive(
        load_tree_payload(tree_json_path),
        bundled_dir,
        output or bundled_dir / TREE_1_0_LUA_GZ_FILENAME,
        cur,
        pob_data_dir,
    )


def _compile_passive_archive(
    raw: dict,
    bundled_dir: Path,
    output: Path,
    cur: sqlite3.Cursor | None,
    pob_data_dir: Path | None,
) -> dict[str, int] | None:
    if not is_ggg_1_0_tree_export_payload(raw):
        return None
    # Supplement native weapon flags only when the export omits the field entirely.
    weapon_set_ids = set()
    if cur is not None and not any("isOnlyWeaponSet" in node for node in raw["nodes"].values()):
        _refresh_passive_unlock_constraints(cur, bundled_dir, pob_data_dir, flags_only=True)
        weapon_set_ids = {
            int(row[0])
            for row in cur.execute("SELECT node_id FROM passive_nodes WHERE is_only_weapon_set")
        }
    return compile_ggg_1_0_tree_lua_gz(
        raw,
        output,
        weapon_set_ids=weapon_set_ids,
    )


def _refresh_unique_rolls(cur: sqlite3.Cursor, bundled_dir: Path) -> None:
    """Apply verified 1.0 rolls and additive patch-delta mods to uniques and full-text search."""
    from poe2brain.knowledge.patch_deltas import load_1_0_deltas, merge_unique_1_0_delta_mods

    path = bundled_dir / "patch_1_0_deltas.json"
    if not path.is_file():
        return
    unique_rolls = json.loads(path.read_text(encoding="utf-8")).get("unique_rolls", {})
    for name, mods in unique_rolls.items():
        cur.execute(
            "UPDATE uniques SET explicits_json = ?, implicits_json = COALESCE(?, implicits_json) "
            "WHERE name = ?",
            (
                json.dumps(mods["explicits"], ensure_ascii=False),
                json.dumps(mods["implicits"], ensure_ascii=False) if "implicits" in mods else None,
                name,
            ),
        )
        rows = cur.execute(
            "SELECT id, base_type, slot_category, implicits_json, drop_source "
            "FROM uniques WHERE name = ?",
            (name,),
        ).fetchall()
        for uid, base, category, implicits, source in rows:
            body = _unique_body(
                name, base, category, json.loads(implicits), mods["explicits"], source
            )
            cur.execute(
                "UPDATE knowledge_fts SET body = ? WHERE doc_type = 'unique' AND doc_id = ?",
                (body, uid),
            )

    unique_roll_keys = {k.strip().lower() for k in unique_rolls}
    for delta in load_1_0_deltas(deltas_path=path):
        if (
            delta.entity_type != "unique"
            or delta.change_type == "removed"
            or delta.renamed_from
            or delta.name.strip().lower() in unique_roll_keys
        ):
            continue
        rows = cur.execute(
            "SELECT id, name, base_type, slot_category, implicits_json, explicits_json, "
            "drop_source FROM uniques WHERE lower(name) = lower(?)",
            (delta.name,),
        ).fetchall()
        for uid, uname, base, category, implicits_raw, explicits_raw, source in rows:
            prev_exp = json.loads(explicits_raw or "[]")
            merged_exp = merge_unique_1_0_delta_mods(
                uname,
                prev_exp,
                delta=delta,
                unique_rolls=unique_rolls,
            )
            if merged_exp != prev_exp:
                cur.execute(
                    "UPDATE uniques SET explicits_json = ? WHERE id = ?",
                    (json.dumps(merged_exp, ensure_ascii=False), uid),
                )
                body = _unique_body(
                    uname, base, category, json.loads(implicits_raw or "[]"), merged_exp, source
                )
                cur.execute(
                    "UPDATE knowledge_fts SET body = ? WHERE doc_type = 'unique' AND doc_id = ?",
                    (body, uid),
                )


def _apply_patch_overrides(cur: sqlite3.Cursor, bundled_dir: Path, *, direct: bool) -> None:
    """Apply published changes after importing the client and PoB2 tables they supersede."""
    path = bundled_dir / "patch_1_0_deltas.json"
    if not path.is_file():
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    for name, quality in data.get("gem_quality", {}).items():
        cur.execute(
            "UPDATE gems SET quality_stats_json = ? WHERE name = ?",
            (json.dumps(quality, ensure_ascii=False), name),
        )
    for name, weights in data.get("gem_requirement_weights", {}).items():
        cur.execute(
            "UPDATE gems SET req_weights_json = ? WHERE name = ?", (json.dumps(weights), name)
        )
    for name, additions in data.get("skill_type_additions", {}).items():
        for table in ("skill_mechanics", "skill_effect_types"):
            rows = cur.execute(
                f"SELECT skill_id, skill_types_json FROM {table} WHERE name = ?", (name,)
            ).fetchall()
            for skill_id, raw in rows:
                types = list(dict.fromkeys([*json.loads(raw), *additions]))
                cur.execute(
                    f"UPDATE {table} SET skill_types_json = ? WHERE skill_id = ?",
                    (json.dumps(types), skill_id),
                )

    if direct:
        # Item skills can predate their PoB2 entry. Match the client's exact effect ID
        # and use the client gem ID for both lookup keys until PoB2 supplies an alias.
        for name in data.get("item_granted_skills", []):
            cur.execute(
                "INSERT OR IGNORE INTO skill_effect_types "
                "(skill_id, name, skill_types_json, from_item) "
                "SELECT skill_id, name, skill_types_json, 1 FROM skill_mechanics WHERE name = ?",
                (name,),
            )
            cur.execute(
                "INSERT INTO gem_granted_effects "
                "(gem_id, pob_gem_id, gem_name, effect_order, skill_id, is_live_poe2) "
                "SELECT g.id, g.id, g.name, 0, s.skill_id, g.is_live_poe2 "
                "FROM gems g JOIN skill_effect_types s ON s.name = g.name "
                "JOIN json_each(g.alias_ids_json) a ON a.value = s.skill_id "
                "WHERE g.name = ? AND NOT EXISTS "
                "(SELECT 1 FROM gem_granted_effects e WHERE e.gem_id = g.id)",
                (name,),
            )
        for name, replacements in data.get("atlas_stat_replacements", {}).items():
            rows = cur.execute(
                "SELECT node_id, stats_json FROM atlas_nodes WHERE name = ?", (name,)
            ).fetchall()
            for node_id, raw in rows:
                stats = [replacements.get(line, line) for line in json.loads(raw)]
                cur.execute(
                    "UPDATE atlas_nodes SET stats_json = ? WHERE node_id = ?",
                    (json.dumps(stats, ensure_ascii=False), node_id),
                )

    # Keep stable lever IDs for saved crafts and previous-name lookups.
    renames = cur.execute(
        "SELECT renamed_from, name FROM patch_1_0_deltas "
        "WHERE entity_type = 'augment' AND renamed_from IS NOT NULL "
        "AND (renamed_from IN (SELECT name FROM crafting_levers) "
        "OR name IN (SELECT name FROM crafting_levers))"
    ).fetchall()
    for old, new in renames:
        cur.execute("UPDATE crafting_levers SET name = ? WHERE name = ?", (new, old))
        cur.execute(
            "UPDATE base_items SET name = ? WHERE name = ? AND item_class = 'Stackable Currency'",
            (new, old),
        )
        cur.execute(
            "UPDATE knowledge_fts SET title = ?, body = replace(body, ?, ?) "
            "WHERE title = ? AND doc_type IN ('base_item', 'crafting_lever')",
            (new, old, new, old),
        )
        cur.execute(
            "UPDATE knowledge_cjk_fts SET title = ? WHERE title = ? "
            "AND doc_type IN ('base_item', 'crafting_lever')",
            (new, old),
        )
        for table in ("entity_names", "zh_build_names"):
            cur.execute(
                f"UPDATE OR REPLACE {table} SET en_name = ? WHERE en_name = ? "
                "AND category IN ('base_item', 'currency')",
                (new, old),
            )
        if direct:
            cur.execute(
                "UPDATE entity_names_i18n SET en = ? WHERE en = ? "
                "AND id IN (SELECT id FROM base_items WHERE name = ?)",
                (new, old, new),
            )


def _quality_stat_key(entry: str) -> str:
    clean = str(entry).strip().lower()
    for sep in (":", "@"):
        if sep in clean:
            return clean.split(sep, 1)[0].strip()
    return " ".join(clean.split())


def _is_raw_stat_id_entry(entry: str) -> bool:
    head = str(entry).split(":", 1)[0].split("@", 1)[0].strip()
    return bool(head) and ("_" in head or "+%" in head or "-%" in head) and " " not in head


def _merge_quality_stat_lists(
    cur_list: list[str],
    full_pob_list: list[str],
    primary_pob_list: list[str] | None = None,
) -> list[str]:
    if not cur_list:
        return list(full_pob_list)
    if not full_pob_list:
        return list(cur_list)
    out = list(cur_list)
    seen_keys = {_quality_stat_key(x) for x in out}
    cur_all_raw = all(_is_raw_stat_id_entry(x) for x in cur_list)
    primary_keys = (
        {_quality_stat_key(x) for x in primary_pob_list}
        if (primary_pob_list is not None and not cur_all_raw)
        else set()
    )
    for item in full_pob_list:
        k = _quality_stat_key(item)
        if not k or k in seen_keys or k in primary_keys:
            continue
        seen_keys.add(k)
        out.append(item)
    return out


def _direct_gem_fts_body(
    gname: str,
    gkind: str,
    tags: list[str],
    description: str | None,
    alt_quality_stats: list[str],
) -> str:
    tags_str = ",".join(str(t) for t in tags)
    tail = " ".join(x for x in (str(description or "").strip(), " ".join(alt_quality_stats)) if x)
    if tail:
        return f"{gname} ({gkind}, tags={tags_str}): {tail}"
    return f"{gname} ({gkind}, tags={tags_str}):"


def _refresh_direct_gem_quality_stats(cur: sqlite3.Cursor, pob_data_dir: Path | None) -> None:
    """Backfill gem quality & alt-quality stats (including `additionalGrantedEffectId*`) on DB."""
    by_name_kind: dict[tuple[str, bool], list[dict[str, object]]] = {}
    pob_skills: dict[str, dict[str, object]] = {}
    if pob_data_dir is not None and (pob_data_dir / "Gems.lua").is_file():
        pob_gems = parse_pob_gems(pob_data_dir / "Gems.lua")
        pob_skills = parse_pob_skills(pob_data_dir / "Skills")
        for _mid, pg in pob_gems.items():
            is_sup = "support" in str(pg.get("gem_type") or "").lower()
            by_name_kind.setdefault((str(pg["name"]).lower(), is_sup), []).append(pg)

    rows = cur.execute(
        "SELECT id, name, gem_kind, tags_json, description, "
        "quality_stats_json, alt_quality_stats_json "
        "FROM gems WHERE is_live_poe2 = 1"
    ).fetchall()
    for gid, gname, gkind, tags_raw, gdesc, q_raw, aq_raw in rows:
        q_cur = [x for x in json.loads(q_raw or "[]") if "dummy_stat_display_nothing" not in str(x)]
        aq_cur = [
            x for x in json.loads(aq_raw or "[]") if "dummy_stat_display_nothing" not in str(x)
        ]
        is_sup = str(gkind) in ("support", "lineage_support")
        pg_cands = by_name_kind.get((str(gname).lower(), is_sup)) or []
        q_pob: list[str] = []
        aq_pob: list[str] = []
        q_prim: list[str] = []
        aq_prim: list[str] = []
        if pg_cands and pob_skills:
            if len(pg_cands) == 1:
                desc = pob_skills.get(pg_cands[0]["granted_effect_id"], {}).get("description")
                if desc and desc != gdesc:
                    gdesc = desc
                    cur.execute("UPDATE gems SET description=? WHERE id=?", (gdesc, gid))
            for pg in pg_cands:
                qs, aqs = merge_gem_pob_quality_stats(pg, pob_skills, is_support=is_sup)
                for item in qs:
                    if item not in q_pob:
                        q_pob.append(item)
                for item in aqs:
                    if item not in aq_pob:
                        aq_pob.append(item)
                prim_pg = {**pg, "additional_granted_effect_ids": []}
                pqs, paqs = merge_gem_pob_quality_stats(prim_pg, pob_skills, is_support=is_sup)
                for item in pqs:
                    if item not in q_prim:
                        q_prim.append(item)
                for item in paqs:
                    if item not in aq_prim:
                        aq_prim.append(item)

        new_q = _merge_quality_stat_lists(q_cur, q_pob, q_prim)
        new_aq = _merge_quality_stat_lists(aq_cur, aq_pob, aq_prim)
        if new_q != json.loads(q_raw or "[]") or new_aq != json.loads(aq_raw or "[]"):
            cur.execute(
                "UPDATE gems SET quality_stats_json = ?, alt_quality_stats_json = ? WHERE id = ?",
                (
                    json.dumps(new_q, ensure_ascii=False),
                    json.dumps(new_aq, ensure_ascii=False),
                    gid,
                ),
            )

        expected_body = _direct_gem_fts_body(
            str(gname),
            str(gkind),
            [str(t) for t in json.loads(tags_raw or "[]")],
            str(gdesc) if gdesc is not None else None,
            new_aq,
        )
        fts_row = cur.execute(
            "SELECT body FROM knowledge_fts WHERE doc_type = 'gem' AND doc_id = ?",
            (gid,),
        ).fetchone()
        if fts_row is not None and str(fts_row[0] or "") != expected_body:
            cur.execute(
                "UPDATE knowledge_fts SET body = ? WHERE doc_type = 'gem' AND doc_id = ?",
                (expected_body, gid),
            )


def _unique_body(
    name: str,
    base: str,
    category: str,
    implicits: list[str],
    explicits: list[str],
    source: str | None,
) -> str:
    suffix = f" | Source: {source}" if source else ""
    return f"{name} ({base}, {category}): {'; '.join(implicits)} | {'; '.join(explicits)}{suffix}"


def _apply_poe2db_overlays(
    cur: sqlite3.Cursor, bundled_dir: Path, zh_by_en_lower: dict[str, set[str]]
) -> dict[str, str]:
    """Apply tracked PoE2DB 1.0 overlays (blank live uniques, Act 5 spectres) offline."""
    uniques_applied = apply_unique_mods_overlay(
        cur, load_overlay(bundled_dir, UNIQUE_MODS_OVERLAY), _unique_body
    )
    spectres_overlay = load_overlay(bundled_dir, SPECTRES_OVERLAY)
    apply_spectres_overlay(cur, spectres_overlay, zh_by_en_lower)
    return {
        "unique_mods_overlay_count": str(uniques_applied),
        "uniques_blank_live_count": str(len(blank_live_unique_names(cur))),
        "spectres_act5_overlay_count": str(len((spectres_overlay or {}).get("spectres", {}))),
        "spectres_count": str(cur.execute("SELECT COUNT(*) FROM spectres").fetchone()[0]),
    }


def refresh_poe2db_overlays(bundled_dir: Path) -> None:
    """Re-fetch verbatim PoE2DB pages and rewrite the tracked overlay JSON files.

    Unique names and the campaign act map come from the tracked bundled `poe2.sqlite`
    (the 1.0 client database), never from `--out`, which may be new or RePoE-built.
    """
    from contextlib import closing

    previous = load_overlay(bundled_dir, UNIQUE_MODS_OVERLAY)
    with closing(sqlite3.connect(bundled_dir / "poe2.sqlite")) as conn:
        cur = conn.cursor()
        names = set(blank_live_unique_names(cur)) | set((previous or {}).get("uniques", {}))
        has_areas = cur.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'campaign_areas'"
        ).fetchone()
        act_by_area = (
            {str(n): int(a) for n, a in cur.execute("SELECT name, act FROM campaign_areas")}
            if has_areas
            else {}
        )
    write_overlay(
        bundled_dir,
        UNIQUE_MODS_OVERLAY,
        build_unique_mods_overlay(names, previous=previous),
    )
    act5 = [n for n, a in act_by_area.items() if a == 5]
    if not act5:
        print("No Act 5 campaign_areas in bundled DB; kept spectre overlay.", file=sys.stderr)
        return
    write_overlay(bundled_dir, SPECTRES_OVERLAY, build_spectres_overlay(act5, act_by_area))


def build_database(
    repoe_dir: Path,
    ee2_data_dir: Path,
    pob_data_dir: Path,
    bundled_dir: Path,
    out_sqlite: Path,
    *,
    tree_json: Path | None = None,
    tree_source: str | None = None,
    cache_dir: Path | None = None,
) -> dict[str, str]:
    base_items_raw = json.loads((repoe_dir / "base_items.min.json").read_text(encoding="utf-8"))
    mods_raw = json.loads((repoe_dir / "mods.min.json").read_text(encoding="utf-8"))
    keywords_raw = json.loads((repoe_dir / "keywords.min.json").read_text(encoding="utf-8"))
    augments_raw = json.loads((repoe_dir / "augments.min.json").read_text(encoding="utf-8"))
    skill_gems_raw = json.loads((repoe_dir / "skill_gems.min.json").read_text(encoding="utf-8"))
    repoe_uniques_path = repoe_dir / "uniques.min.json"
    repoe_uniques_raw = (
        json.loads(repoe_uniques_path.read_text(encoding="utf-8"))
        if repoe_uniques_path.is_file()
        else None
    )

    with gzip.open(bundled_dir / "modsview_weights.json.gz", "rt", encoding="utf-8") as gz:
        modsview = json.loads(gz.read())
    overrides = json.loads((bundled_dir / "weights_overrides.json").read_text(encoding="utf-8"))
    mechanics_facts = json.loads((bundled_dir / "mechanics_facts.json").read_text(encoding="utf-8"))
    conquerors_preview = load_conquerors_preview(bundled_dir)
    filter_1_0_manifest = load_filter_1_0_manifest(bundled_dir)

    live_names, ee2_by_name = load_ee2_live_index(ee2_data_dir)
    ee2_icons = extract_ee2_icon_maps(ee2_data_dir)
    effective_cache_dir = (
        cache_dir
        if cache_dir is not None
        else (repoe_dir.parent if repoe_dir.parent == ee2_data_dir.parent else None)
    )

    out_sqlite.parent.mkdir(parents=True, exist_ok=True)
    out_sqlite = out_sqlite.resolve()
    tmp_sqlite = out_sqlite.with_name(f".{out_sqlite.name}.{os.getpid()}.tmp")
    if tmp_sqlite.exists():
        tmp_sqlite.unlink()

    staged_tree = tmp_sqlite.with_suffix(".tree.stage")
    staged_tree.unlink(missing_ok=True)
    conn = sqlite3.connect(tmp_sqlite)
    try:
        cur = init_schema(conn)

        fts_rows: list[tuple[str, str, str, str, str]] = []
        blacklist_names = set(overrides.get("dormant_poe1_currencies_blacklist") or [])
        blacklist_compact = {re.sub(r"[^a-z0-9]+", "", n.lower()) for n in blacklist_names}
        removed_set = (
            set(overrides.get("removed_levers_in_patch") or [])
            | set(PATCH_1_0_REMOVED_LEVERS)
            | set(PATCH_1_0_REMOVED_AUGMENTS)
        )

        kw_rows, kw_fts = build_keyword_rows(
            keywords_raw, blacklist_names, blacklist_compact, removed_set
        )
        fts_rows.extend(kw_fts)
        cur.executemany("INSERT INTO keywords VALUES (?, ?, ?, ?, ?)", kw_rows)

        mf_rows, mf_fts = build_mechanics_fact_rows(mechanics_facts)
        fts_rows.extend(mf_fts)
        cur.executemany(
            "INSERT INTO mechanics_facts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            mf_rows,
        )

        skill_mech_rows = parse_pob_skill_mechanics(pob_data_dir / "Skills")
        cur.executemany(
            "INSERT OR REPLACE INTO skill_mechanics VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            skill_mech_rows,
        )

        pob_gems = parse_pob_gems(pob_data_dir / "Gems.lua")
        pob_skills = parse_pob_skills(pob_data_dir / "Skills")
        ee2_gem_entries = load_ee2_namespace_entries(ee2_data_dir, "GEM")
        gem_stats: dict[str, int] = {}
        gem_rows, gem_fts = build_gem_rows(
            pob_gems,
            pob_skills,
            skill_gems_raw,
            live_names,
            ee2_by_name,
            base_items_raw=base_items_raw,
            ee2_gem_icons=ee2_icons.get("GEM"),
            skill_mechanics_rows=skill_mech_rows,
            ee2_gem_entries=ee2_gem_entries,
            stats_out=gem_stats,
        )
        existing_live_gem_names = {str(r[1]).strip().lower() for r in gem_rows if int(r[17]) == 1}
        existing_skill_mech_names = {str(r[1]).strip().lower() for r in skill_mech_rows}
        conq_gem_rows, conq_mech_rows, conq_gem_fts = build_conquerors_gem_rows(
            conquerors_preview,
            existing_live_gem_names,
            existing_skill_mech_names,
        )
        if conq_gem_rows:
            gem_rows.extend(conq_gem_rows)
            gem_fts.extend(conq_gem_fts)
        if conq_mech_rows:
            skill_mech_rows.extend(conq_mech_rows)
            cur.executemany(
                "INSERT OR REPLACE INTO skill_mechanics VALUES "
                "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                conq_mech_rows,
            )
        gem_rows, f10_gem_fts, f10_gem_stats = apply_filter_1_0_gems(gem_rows, filter_1_0_manifest)
        if f10_gem_fts:
            gem_fts.extend(f10_gem_fts)
        fts_rows.extend(gem_fts)
        cur.executemany(
            "INSERT INTO gems VALUES "
            "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            gem_rows,
        )

        pob_unique_rows = parse_pob_uniques(
            pob_data_dir / "Uniques",
            live_names,
            ee2_unique_icons=ee2_icons.get("UNIQUE"),
        )
        supplemental_unique_rows = build_supplemental_unique_rows(
            pob_unique_rows,
            ee2_data_dir,
            base_items_raw,
            mods_raw,
            live_names,
            repoe_uniques_raw=repoe_uniques_raw,
            ee2_unique_icons=ee2_icons.get("UNIQUE"),
        )
        unique_rows = [*pob_unique_rows, *supplemental_unique_rows]
        existing_unique_names = {str(r[1]).strip().lower() for r in unique_rows}
        conq_unique_rows, conq_unique_fts = build_conquerors_unique_rows(
            conquerors_preview,
            existing_unique_names,
        )
        if conq_unique_rows:
            unique_rows.extend(conq_unique_rows)
        cur.executemany(
            "INSERT INTO uniques VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", unique_rows
        )
        for uid, name, base, category, _, imps, exps, _, _, _, source, _ in unique_rows:
            body = _unique_body(name, base, category, json.loads(imps), json.loads(exps), source)
            fts_rows.append(("unique", uid, name, category, body))
        _ = conq_unique_fts  # FTS rows for all unique_rows (including Conquerors) built above.

        base_rows, base_fts = build_base_item_rows(
            base_items_raw, mods_raw, live_names, blacklist_names, removed_set
        )
        base_rows, f10_base_fts, f10_base_stats = apply_filter_1_0_base_items(
            base_rows, filter_1_0_manifest
        )
        if f10_base_fts:
            base_fts.extend(f10_base_fts)
        fts_rows.extend(base_fts)
        cur.executemany(
            "INSERT INTO base_items VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", base_rows
        )

        pob_aug_meta = parse_pob_augment_meta(pob_data_dir / "ModRunes.lua")
        aug_rows, aug_fts = build_augment_rows(
            augments_raw,
            base_items_raw,
            live_names,
            pob_augment_meta=pob_aug_meta,
            removed_set=removed_set,
            ee2_icons=ee2_icons.get("ITEM"),
        )
        aug_rows, f10_aug_fts, f10_aug_supplemented = apply_filter_1_0_augments(
            aug_rows, filter_1_0_manifest
        )
        if f10_aug_fts:
            aug_fts.extend(f10_aug_fts)
        fts_rows.extend(aug_fts)
        cur.executemany(
            "INSERT INTO augments VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", aug_rows
        )

        mod_tier_rows, essence_forced_by_currency, alloy_forced_by_currency = build_mod_tier_rows(
            modsview, mods_raw, overrides
        )
        for v_row in parse_pob_veiled_mods(pob_data_dir / "ModVeiled.lua"):
            mod_tier_rows.append(v_row)
            fts_rows.append(
                (
                    "mod_tier",
                    v_row[0],
                    f"{v_row[22]} (Abyssal_Unveiled)",
                    "crafting",
                    f"Unveiled PoE2 modifier ({v_row[14]}, {v_row[7]}): {v_row[22]}",
                )
            )
        cur.executemany(
            "INSERT OR REPLACE INTO mod_tiers VALUES "
            "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            mod_tier_rows,
        )

        pob_essences = parse_pob_essences(pob_data_dir / "Essence.lua")
        lever_rows, lever_fts = build_crafting_lever_rows(
            base_items_raw,
            live_names,
            blacklist_names,
            removed_set,
            essence_forced_by_currency,
            alloy_forced_by_currency,
            pob_essences,
        )
        existing_lever_names = {str(r[1]).strip().lower() for r in lever_rows}
        conq_lever_rows, conq_lever_fts = build_conquerors_crafting_lever_rows(
            conquerors_preview,
            existing_lever_names,
        )
        if conq_lever_rows:
            lever_rows.extend(conq_lever_rows)
            lever_fts.extend(conq_lever_fts)
        lever_rows, f10_lever_fts, f10_lever_supplemented = apply_filter_1_0_crafting_levers(
            lever_rows, filter_1_0_manifest
        )
        if f10_lever_fts:
            lever_fts.extend(f10_lever_fts)
        fts_rows.extend(lever_fts)
        cur.executemany(
            "INSERT INTO crafting_levers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            lever_rows,
        )

        rf_rows = parse_verisium_crafts(pob_data_dir / "VerisiumCrafts.lua")
        rf_rows.extend(build_remnant_recipe_rows(ee2_data_dir / "remnants.json"))
        cur.executemany("INSERT OR REPLACE INTO runeforge_recipes VALUES (?, ?, ?, ?)", rf_rows)

        zh_seed = _resolve_zh_localization_seed(bundled_dir)
        zh_name_rows, entity_alias_rows, zh_by_en_lower, zh_mod_rows = load_zh_localization_rows(
            zh_seed
        )
        ee2_zh_names, ee2_aliases, ee2_zh_by_en = load_ee2_localized_aliases(ee2_data_dir)
        for en_low, zh_vals in ee2_zh_by_en.items():
            zh_by_en_lower.setdefault(en_low, set()).update(zh_vals)
        cur.executemany("INSERT OR REPLACE INTO zh_build_names VALUES (?, ?, ?)", zh_name_rows)
        if ee2_zh_names:
            cur.executemany("INSERT OR IGNORE INTO zh_build_names VALUES (?, ?, ?)", ee2_zh_names)
        cur.executemany(
            "INSERT OR REPLACE INTO entity_names VALUES (?, ?, ?, ?)", entity_alias_rows
        )
        if ee2_aliases:
            cur.executemany("INSERT OR REPLACE INTO entity_names VALUES (?, ?, ?, ?)", ee2_aliases)
        cur.executemany("INSERT OR REPLACE INTO zh_item_modifiers VALUES (?, ?)", zh_mod_rows)

        (
            resolved_tree,
            passive_node_rows,
            passive_fts_rows,
            tree_anoint_rows,
            passive_class_rows,
            tree_granted_skills,
        ) = load_passive_tree_bundle(
            pob_data_dir,
            cache_dir=effective_cache_dir,
            tree_json=tree_json,
            tree_source=tree_source,
            bundled_dir=bundled_dir,
        )
        if passive_class_rows:
            cur.executemany(
                "INSERT OR REPLACE INTO passive_tree_classes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                passive_class_rows,
            )
        if passive_node_rows:
            cur.executemany(
                "INSERT OR REPLACE INTO passive_nodes VALUES "
                "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                passive_node_rows,
            )
        tree_1_0_lua_gz_stats = _maybe_refresh_tree_1_0_lua_gz(
            resolved_tree.path,
            resolved_tree.tree_version,
            bundled_dir,
            output=staged_tree,
            cur=cur,
            pob_data_dir=pob_data_dir,
        )
        fts_rows.extend(passive_fts_rows)

        anoint_rows = tree_anoint_rows if tree_anoint_rows else parse_pob_anoints(pob_data_dir)
        cur.executemany(
            "INSERT OR REPLACE INTO anoints VALUES (?, ?, ?, ?, ?, ?, ?)",
            anoint_rows,
        )

        delta_rows, delta_fts_rows, delta_cjk_by_id = build_patch_1_0_delta_rows(
            bundled_dir / "patch_1_0_deltas.json"
        )
        if delta_rows:
            cur.executemany(
                "INSERT OR REPLACE INTO patch_1_0_deltas VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                delta_rows,
            )
        fts_rows.extend(delta_fts_rows)

        granted_skill_rows = parse_pob_granted_skills(pob_data_dir / "Skills")
        existing_granted_names = {str(r[1]).strip().lower() for r in granted_skill_rows}
        tree_granted_supplemented = 0
        for tg_row in tree_granted_skills:
            tg_name = str(tg_row[1]).strip().lower()
            if tg_name and tg_name not in existing_granted_names:
                granted_skill_rows.append(tg_row)
                existing_granted_names.add(tg_name)
                tree_granted_supplemented += 1
        granted_skill_rows, conq_granted_enriched, conq_granted_supplemented = (
            enrich_and_supplement_granted_skills(granted_skill_rows, conquerors_preview)
        )
        cur.executemany(
            "INSERT OR REPLACE INTO granted_skills VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            granted_skill_rows,
        )

        spectre_rows = parse_pob_spectres(pob_data_dir / "Spectres.lua")
        cur.executemany(
            "INSERT OR REPLACE INTO spectres VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            spectre_rows,
        )
        for sp_row in spectre_rows:
            sp_id, sp_name, sp_cat, sp_spirit, comp_pct = sp_row[:5]
            locs = ", ".join(json.loads(sp_row[10]))
            fts_rows.append(
                (
                    "spectre",
                    sp_id,
                    sp_name,
                    sp_cat,
                    f"{sp_name} ({sp_cat}): Spectre Spirit={sp_spirit}, Companion={comp_pct}%, "
                    f"spawns={locs}",
                )
            )

        quest_rows = parse_pob_quest_rewards(pob_data_dir / "QuestRewards.lua")
        bundled_db = bundled_dir / "poe2.sqlite"
        if _is_direct_datc64_db(bundled_db):
            from contextlib import closing

            with closing(sqlite3.connect(bundled_db)) as source:
                quest_rows = [row for row in quest_rows if row[1] <= 4]
                quest_rows.extend(_campaign_rewards(source.cursor()))
        cur.executemany(
            "INSERT OR REPLACE INTO quest_rewards VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            quest_rows,
        )
        fts_rows.extend(_quest_fts(quest_rows))

        cur.executemany("INSERT INTO knowledge_fts VALUES (?, ?, ?, ?, ?)", fts_rows)
        backfills: list[tuple] = []
        _refresh_patch_backfills(cur, bundled_dir, pob_data_dir, backfills)
        cur.executemany("INSERT INTO knowledge_fts VALUES (?, ?, ?, ?, ?)", backfills)
        replaced = {(doc[0], doc[1]) for doc in backfills}
        fts_rows = [doc for doc in fts_rows if (doc[0], doc[1]) not in replaced] + backfills
        _refresh_unique_rolls(cur, bundled_dir)
        overlay_meta = _apply_poe2db_overlays(cur, bundled_dir, zh_by_en_lower)
        cjk_fts_rows: list[tuple[str, str, str, str, str]] = []
        for dt, did, title, cat, _body in fts_rows:
            if dt == "mod_tier":
                continue
            zh_terms = set(zh_by_en_lower.get(title.lower(), ()))
            if dt == "patch_delta" and did in delta_cjk_by_id:
                zh_terms.update(delta_cjk_by_id[did])
            cjk_fts_rows.append((dt, did, title, " ".join(sorted(zh_terms)), cat))
        cur.executemany("INSERT INTO knowledge_cjk_fts VALUES (?, ?, ?, ?, ?)", cjk_fts_rows)
        _enforce_removed_gems_inactive(cur)
        target_patch = os.environ.get("POE2BRAIN_PATCH", "").strip() or SYNC_PATCH
        eff_cnt, ge_cnt = _refresh_skill_support_rpn_tables(
            cur, pob_data_dir, target_patch=target_patch
        )
        if target_patch.startswith("1.0"):
            _apply_patch_overrides(cur, bundled_dir, direct=False)

        zh_build_names_cnt = int(cur.execute("SELECT COUNT(*) FROM zh_build_names").fetchone()[0])
        entity_names_cnt = int(cur.execute("SELECT COUNT(*) FROM entity_names").fetchone()[0])
        counts = {
            "patch": target_patch,
            "client_version": "4.5.4.3",
            "generated_at": datetime.now(UTC).isoformat(),
            "pob2_tree_version": resolved_tree.pob2_tree_version,
            "tree_source": resolved_tree.tree_source,
            "tree_version": resolved_tree.tree_version,
            "keywords_count": str(len(kw_rows)),
            "mechanics_facts_count": str(len(mf_rows)),
            "gems_count": str(len(gem_rows)),
            "gems_repoe2_supplemented_count": str(
                gem_stats.get("gems_repoe2_supplemented_count", 0)
            ),
            "uniques_count": str(len(unique_rows)),
            "uniques_ee2_supplemented_count": str(len(supplemental_unique_rows)),
            "base_items_count": str(len(base_rows)),
            "augments_count": str(len(augments_raw) if not aug_rows else len(aug_rows)),
            "mod_tiers_count": str(len(mod_tier_rows)),
            "crafting_levers_count": str(len(lever_rows)),
            "runeforge_recipes_count": str(len(rf_rows)),
            "skill_mechanics_count": str(len(skill_mech_rows)),
            "skill_effect_types_count": str(eff_cnt),
            "gem_granted_effects_count": str(ge_cnt),
            "passive_tree_classes_count": str(len(passive_class_rows)),
            "passive_nodes_count": str(len(passive_node_rows)),
            "anoints_count": str(len(anoint_rows)),
            "patch_1_0_deltas_count": str(len(delta_rows)),
            "granted_skills_count": str(len(granted_skill_rows)),
            "granted_skills_tree_supplemented_count": str(tree_granted_supplemented),
            "conquerors_preview_gems_supplemented_count": str(len(conq_gem_rows)),
            "conquerors_preview_uniques_supplemented_count": str(len(conq_unique_rows)),
            "conquerors_preview_levers_supplemented_count": str(len(conq_lever_rows)),
            "conquerors_preview_granted_enriched_count": str(conq_granted_enriched),
            "conquerors_preview_granted_supplemented_count": str(conq_granted_supplemented),
            "filter_1_0_shields_reclassified_count": str(f10_base_stats["shields_reclassified"]),
            "filter_1_0_bases_promoted_live_count": str(f10_base_stats["bases_promoted_live"]),
            "filter_1_0_bases_marked_removed_count": str(f10_base_stats["bases_marked_removed"]),
            "filter_1_0_bases_supplemented_count": str(f10_base_stats["bases_supplemented"]),
            "filter_1_0_augments_supplemented_count": str(f10_aug_supplemented),
            "filter_1_0_levers_supplemented_count": str(f10_lever_supplemented),
            "filter_1_0_gems_metadata_linked_count": str(f10_gem_stats["gems_metadata_linked"]),
            "filter_1_0_gems_supplemented_count": str(f10_gem_stats["gems_supplemented"]),
            "spectres_count": str(len(spectre_rows)),
            "quest_rewards_count": str(len(quest_rows)),
            "zh_build_names_count": str(zh_build_names_cnt),
            "entity_names_count": str(entity_names_cnt),
            "zh_item_modifiers_count": str(len(zh_mod_rows)),
            "fts_docs_count": str(len(fts_rows)),
        }
        counts.update(overlay_meta)
        for table in ("gems", "base_items", "uniques", "crafting_levers", "augments", "mod_tiers"):
            counts[f"{table}_count"] = str(
                cur.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            )
        counts["fts_docs_count"] = str(
            cur.execute("SELECT COUNT(*) FROM knowledge_fts").fetchone()[0]
        )
        if tree_1_0_lua_gz_stats is not None:
            counts["tree_1_0_lua_gz_nodes"] = str(tree_1_0_lua_gz_stats["nodes"])
            counts["tree_1_0_lua_gz_bytes"] = str(tree_1_0_lua_gz_stats["gz_bytes"])
        cur.executemany("INSERT INTO meta VALUES (?, ?)", list(counts.items()))

        conn.commit()
        cur.execute("VACUUM")
        conn.close()
        _publish_catalog(tmp_sqlite, out_sqlite, staged_tree)
        return counts
    except BaseException:
        conn.close()
        staged_tree.unlink(missing_ok=True)
        if tmp_sqlite.exists():
            tmp_sqlite.unlink()
        raise


_ZH_SEED_VERSION_RE = re.compile(r"^zh_localization_(\d+(?:\.\d+)*)\.json\.gz$")


def _zh_seed_sort_key(path: Path) -> tuple[int, tuple[int, ...], str]:
    match = _ZH_SEED_VERSION_RE.match(path.name)
    if match is None:
        return (0, (), path.name)
    return (1, tuple(int(part) for part in match.group(1).split(".")), path.name)


def _resolve_zh_localization_seed(bundled_dir: Path, patch: str = SYNC_PATCH) -> Path:
    unversioned = bundled_dir / "zh_localization.json.gz"
    if unversioned.is_file():
        return unversioned
    exact = bundled_dir / f"zh_localization_{patch}.json.gz"
    if exact.is_file():
        return exact
    candidates = sorted(
        (p for p in bundled_dir.glob("zh_localization_*.json.gz") if p.is_file()),
        key=_zh_seed_sort_key,
        reverse=True,
    )
    if candidates:
        print(
            f"[sync_gamedata] WARNING: {unversioned.name} not found; falling back to "
            f"{candidates[0].name}. Run scripts/sync_build_names_zh.py.",
            file=sys.stderr,
        )
        return candidates[0]
    return unversioned


def _prune_stale_gamedata_dbs(out_path: Path) -> list[Path]:
    """Remove legacy versioned `poe2_*.sqlite` DBs when writing bundled gamedata into data/."""
    removed: list[Path] = []
    if out_path.name != "poe2.sqlite" and not re.match(
        r"^poe2_\d+(?:\.\d+)*\.sqlite$", out_path.name
    ):
        return removed
    for sib in sorted(out_path.parent.glob("poe2_*.sqlite")):
        if sib.resolve() == out_path.resolve() or not sib.is_file():
            continue
        if re.match(r"^poe2_\d+(?:\.\d+)*\.sqlite$", sib.name):
            sib.unlink()
            removed.append(sib)
    return removed


def _is_direct_datc64_db(db_path: Path) -> bool:
    if not db_path.is_file():
        return False
    try:
        with sqlite3.connect(db_path) as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = 'source_pipeline'").fetchone()
            return bool(row and row[0] == "direct-datc64")
    except sqlite3.Error:
        return False


def _refresh_passive_unlock_constraints(
    cur: sqlite3.Cursor,
    bundled_dir: Path,
    pob_data_dir: Path | None,
    *,
    flags_only: bool = False,
) -> int:
    """Ensure passive_nodes.unlock_constraint_json exists and is populated from 1.0 tree data.

    Follows the repository 1.0-first / 0_5-fallback precedence (`tree_parsers.py:170-173`):
    1. Installed PoB2 `TreeData/<ver>` when `ver >= 1_0`.
    2. Bundled 1.0 tree (`tree_1_0.lua.gz` or standalone 1.0 tree JSON in `bundled_dir`).
    3. Fallback to earlier installed PoB2 `TreeData/<ver>` (e.g. `0_5`) if no 1.0 source exists.

    Never blanket-resets stored `unlock_constraint_json` values, preserving existing constraints
    for nodes absent from the selected tree source.
    """
    cols = {str(r[1]) for r in cur.execute("PRAGMA table_info(passive_nodes)").fetchall()}
    if "unlock_constraint_json" not in cols:
        cur.execute(
            "ALTER TABLE passive_nodes ADD COLUMN unlock_constraint_json TEXT NOT NULL DEFAULT '{}'"
        )
    if "is_only_weapon_set" not in cols:
        cur.execute(
            "ALTER TABLE passive_nodes ADD COLUMN is_only_weapon_set INTEGER NOT NULL DEFAULT 0"
        )
    from gamedata.tree_parsers import (
        _extract_unlock_constraint,
        find_cached_standalone_tree_json,
    )

    tree_path: Path | None = None
    pob_fallback: Path | None = None
    if pob_data_dir is not None:
        pob_ver_tuple, _, candidate = discover_pob2_tree_data(pob_data_dir)
        if candidate is not None and candidate.is_file():
            if pob_ver_tuple is not None and pob_ver_tuple >= (1, 0):
                tree_path = candidate
            else:
                pob_fallback = candidate
    if tree_path is None:
        bundled_gz = bundled_dir / TREE_1_0_LUA_GZ_FILENAME
        if bundled_gz.is_file():
            tree_path = bundled_gz
        else:
            bundled_json = find_cached_standalone_tree_json(None, bundled_dir=bundled_dir)
            if bundled_json is not None and bundled_json.is_file():
                tree_path = bundled_json
    if tree_path is None:
        tree_path = pob_fallback
    if tree_path is None:
        return 0

    payload = load_tree_payload(tree_path)
    raw_nodes = payload.get("nodes") if isinstance(payload, dict) else None
    if not isinstance(raw_nodes, dict):
        return 0
    updates: list[tuple[str, str]] = []
    for raw_id, nd in raw_nodes.items():
        if not isinstance(nd, dict):
            continue
        # Migrate legacy rows once. An existing paired export owns its flags.
        if (flags_only or "is_only_weapon_set" not in cols) and nd.get("isOnlyWeaponSet"):
            cur.execute(
                "UPDATE passive_nodes SET is_only_weapon_set=1 WHERE node_id=?",
                (str(nd.get("skill") or raw_id),),
            )
        if flags_only:
            continue
        uc = _extract_unlock_constraint(nd)
        if uc:
            nid = str(nd.get("skill") or raw_id).strip()
            if nid:
                updates.append((json.dumps(uc, ensure_ascii=False), nid))
    if updates:
        cur.executemany(
            "UPDATE passive_nodes SET unlock_constraint_json = ? WHERE node_id = ?",
            updates,
        )
    return len(updates)


def _enforce_removed_gems_inactive(cur: sqlite3.Cursor) -> int:
    """Deterministically mark 1.0-removed and Tier-0 legacy supports non-live without deleting rows.

    Preserves every row in `gems` for 100% legacy build import compatibility (`guide_importers.py`),
    while pruning non-live gem entries from FTS tables so default wiki search never recommends them.
    """
    cur.execute(
        """
        UPDATE gems
        SET is_live_poe2 = 0
        WHERE is_live_poe2 = 1
          AND (
              lower(name) IN (
                  SELECT lower(name)
                  FROM patch_1_0_deltas
                  WHERE change_type = 'removed'
                    AND entity_type IN ('gem', 'skill_gem', 'support_gem')
              )
              OR (
                  gem_kind = 'support'
                  AND support_tier = 0
                  AND lower(tags_json) NOT LIKE '%lineage%'
                  AND lower(tags_json) NOT LIKE '%kalguur%'
                  AND lower(id) NOT LIKE '%kalguur%'
                  AND lower(name) NOT LIKE '%kalguur%'
              )
          )
        """
    )
    deactivated = max(0, cur.rowcount)
    cur.execute(
        """
        UPDATE base_items
        SET is_live_poe2 = 0
        WHERE is_live_poe2 = 1
          AND item_class LIKE '%Gem'
          AND (
              id IN (SELECT id FROM gems WHERE is_live_poe2 = 0)
              OR lower(name) IN (
                  SELECT lower(name)
                  FROM patch_1_0_deltas
                  WHERE change_type = 'removed'
                    AND entity_type IN ('gem', 'skill_gem', 'support_gem')
              )
          )
        """
    )
    cur.execute(
        """
        DELETE FROM knowledge_fts
        WHERE (doc_type = 'gem' AND doc_id IN (SELECT id FROM gems WHERE is_live_poe2 = 0))
           OR (
               doc_type = 'base_item'
               AND doc_id IN (SELECT id FROM base_items WHERE is_live_poe2 = 0)
           )
        """
    )
    cur.execute(
        """
        DELETE FROM knowledge_cjk_fts
        WHERE (doc_type = 'gem' AND doc_id IN (SELECT id FROM gems WHERE is_live_poe2 = 0))
           OR (
               doc_type = 'base_item'
               AND doc_id IN (SELECT id FROM base_items WHERE is_live_poe2 = 0)
           )
        """
    )
    return deactivated


def _refresh_skill_support_rpn_tables(
    cur: sqlite3.Cursor,
    pob_data_dir: Path | None,
    *,
    target_patch: str = SYNC_PATCH,
) -> tuple[int, int]:
    """Populate `skill_effect_types` and `gem_granted_effects` from PoB2 Lua data.

    When PoB2 Lua inputs are absent, preserves any existing synced rows and returns their
    retained counts so `meta` is never overwritten with false zeroes.
    """
    ensure_rpn_support_tables(cur)
    if pob_data_dir is None or not (pob_data_dir / "Gems.lua").is_file():
        return (
            int(cur.execute("SELECT COUNT(*) FROM skill_effect_types").fetchone()[0]),
            int(cur.execute("SELECT COUNT(*) FROM gem_granted_effects").fetchone()[0]),
        )
    skills_dir = pob_data_dir / "Skills"
    if not skills_dir.is_dir():
        return (
            int(cur.execute("SELECT COUNT(*) FROM skill_effect_types").fetchone()[0]),
            int(cur.execute("SELECT COUNT(*) FROM gem_granted_effects").fetchone()[0]),
        )

    effect_rows = parse_pob_skill_effect_types(skills_dir)
    pob_gems = parse_pob_gems(pob_data_dir / "Gems.lua")
    sqlite_gems = cur.execute(
        "SELECT id, name, gem_kind, support_tier, is_live_poe2, alias_ids_json FROM gems"
    ).fetchall()
    ge_rows = build_gem_granted_effect_rows(pob_gems, effect_rows, sqlite_gems)

    removed_low: set[str] = set()
    if str(target_patch).strip().startswith("1.0"):
        from poe2brain.pob.audit_patch_rules import _POB2_1_0_REMOVED_SUPPORTS

        removed_low.update(name.strip().lower() for name in _POB2_1_0_REMOVED_SUPPORTS)
        for (rem_name,) in cur.execute(
            "SELECT name FROM patch_1_0_deltas "
            "WHERE change_type = 'removed' AND entity_type IN ('gem', 'skill_gem', 'support_gem')"
        ).fetchall():
            if rem_name:
                removed_low.add(str(rem_name).strip().lower())
    filtered_ge_rows: list[tuple] = []
    for row in ge_rows:
        gem_name_low = str(row[2]).strip().lower()
        if removed_low and gem_name_low in removed_low and row[10] == 1:
            row = (*row[:10], 0)
        filtered_ge_rows.append(row)

    cur.execute("DELETE FROM skill_effect_types")
    cur.executemany(
        "INSERT INTO skill_effect_types VALUES "
        "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        effect_rows,
    )
    cur.execute("DELETE FROM gem_granted_effects")
    cur.executemany(
        "INSERT INTO gem_granted_effects VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        filtered_ge_rows,
    )
    return (len(effect_rows), len(filtered_ge_rows))


def _quest_fts(rows: list[tuple]) -> list[tuple]:
    return [
        (
            "quest_reward",
            key,
            f"{label}: {area} ({source})",
            "campaign",
            f"Permanent campaign quest reward ({kind}, area lv {level}): {stat}",
        )
        for key, _, label, area, level, source, kind, stat, _, _ in rows
    ]


def _campaign_rewards(cur: sqlite3.Cursor) -> list[tuple]:
    # PoB2 still exports Interludes. A6Beast grants points in two different areas.
    rewards = []
    for aid, area, act, level, raw in cur.execute(
        "SELECT area_id, name, act, area_level, quests_json FROM campaign_areas "
        "WHERE act IN (5, 6) ORDER BY progression_order"
    ):
        for q in json.loads(raw):
            rewards.append(
                (
                    f"quest:{aid}:{q['quest_id']}",
                    act,
                    f"Act {act}",
                    area,
                    level,
                    q["source"],
                    q["reward_kind"],
                    q["stat_text"],
                    "[]",
                    q.get("quest_points", 0),
                )
            )
    return rewards


def _refresh_localizations(cur: sqlite3.Cursor, bundled_dir: Path) -> None:
    """Merge the bilingual seed with native client names, retaining legacy import aliases."""
    names, aliases, _, modifiers = load_zh_localization_rows(
        _resolve_zh_localization_seed(bundled_dir)
    )
    cur.execute("DELETE FROM entity_names WHERE category = 'trade_stat'")
    cur.execute(
        "DELETE FROM zh_item_modifiers WHERE en_template LIKE '%DNT %' OR zh_template LIKE '%DNT %'"
    )
    cur.executemany("INSERT OR IGNORE INTO entity_names VALUES (?, ?, ?, ?)", aliases)
    cur.executemany("INSERT OR IGNORE INTO zh_build_names VALUES (?, ?, ?)", names)
    # Keep existing client phrasings where Trade2 uses the same text for a
    # different context (e.g. a quest's "+1 Charm Slot" vs a belt implicit).
    cur.executemany("INSERT OR IGNORE INTO zh_item_modifiers VALUES (?, ?)", modifiers)
    from sync_build_names_zh import generalize_singular_plural_modifiers

    existing_mods = dict(
        cur.execute("SELECT zh_template, en_template FROM zh_item_modifiers").fetchall()
    )
    expanded_mods = generalize_singular_plural_modifiers(existing_mods)
    new_mods = [(zh, en) for zh, en in expanded_mods.items() if zh not in existing_mods]
    if new_mods:
        cur.executemany("INSERT OR IGNORE INTO zh_item_modifiers VALUES (?, ?)", new_mods)
    cur.executemany(
        "INSERT OR REPLACE INTO zh_build_names VALUES (?, ?, ?)",
        (row for row in names if row[0] in {"currency", "unique", "base_item", "skill"}),
    )
    # The client stores some secondary skill names only on their gem base.
    cur.execute(
        "INSERT OR IGNORE INTO entity_names "
        "SELECT 'skill', b.en_name, b.locale, b.zh_name FROM entity_names b "
        "JOIN gems g ON g.name = b.en_name AND g.is_live_poe2 "
        "WHERE b.category = 'base_item'"
    )
    cur.execute(
        "INSERT OR IGNORE INTO zh_build_names "
        "SELECT 'skill', en_name, zh_name FROM entity_names "
        "WHERE category = 'skill' AND locale = 'zh-CN' ORDER BY en_name, zh_name"
    )
    # Area names and reward labels extracted from poe2db.tw/{cn,tw}/Quest.
    labels = json.loads((bundled_dir / "quest_names_zh.json").read_text(encoding="utf-8"))
    cur.executemany(
        "INSERT OR IGNORE INTO entity_names VALUES ('quest', ?, ?, ?)",
        [(en, locale, name) for locale, terms in labels.items() for en, name in terms.items()],
    )


def _refresh_patch_drops(
    cur: sqlite3.Cursor, bundled_dir: Path, pob_data_dir: Path, fts: list[tuple]
) -> None:
    """Add newly enabled drops missing from the older direct client export."""
    from gamedata.ee2_parsers import _OmenText

    from poe2brain.crafting.mechanics import parse_omen_rule

    for name, rarity, desc in cur.execute(
        "SELECT name, applies_to_rarities, description FROM crafting_levers WHERE category='omen'"
    ).fetchall():
        rule = parse_omen_rule(_OmenText(name, "omen", rarity, desc))
        if rule and rule.item_classes:
            cur.execute(
                "UPDATE crafting_levers SET target_classes_json=? WHERE name=?",
                (json.dumps(rule.item_classes), name),
            )

    uniques = load_overlay(bundled_dir, UNIQUE_MODS_OVERLAY)
    if uniques:
        additions = cur.execute(
            "SELECT name, source_url FROM patch_1_0_deltas WHERE entity_type='unique' AND "
            "patch='1.0.1' AND summary LIKE 'Enabled % to drop.%' "
            "AND name NOT IN (SELECT name FROM uniques)"
        ).fetchall()
        for name, source in additions:
            entry = uniques["uniques"][name]
            base = entry["base_type"]
            item_class = cur.execute(
                "SELECT item_class FROM base_items WHERE name=?", (base,)
            ).fetchone()[0]
            category = item_class.lower().removeprefix("one hand ").removeprefix("two hand ")
            uid = f"{category}:{name}:{base}"
            cur.execute(
                "INSERT INTO uniques VALUES (?,?,?,?,?,'[]','[]',1,NULL,NULL,?,0)",
                (uid, name, base, category, entry["req_level"], source),
            )
            # The standard unique overlay fills the mods and searchable body below.
            fts.append(("unique", uid, name, category, name))

    items = load_overlay(bundled_dir, Path("overlays/items_1_0_1.json"))
    if not items:
        return
    augments = parse_pob_augment_meta(pob_data_dir / "ModRunes.lua")
    for name, item in items.items():
        mid, kind, art = item["id"], item["item_class"], item["art"]
        if kind == "Augment" and name not in augments:
            print(f"Skipping {name}: no entry in {pob_data_dir / 'ModRunes.lua'}", file=sys.stderr)
            continue
        cur.execute(
            "INSERT OR REPLACE INTO base_items VALUES (?,?,?,'',?,3,3,?,'[]',?,1)",
            (
                mid,
                name,
                kind,
                item["drop_level"],
                json.dumps(item["tags"]),
                json.dumps({"dds_file": art + ".dds"}),
            ),
        )
        for table in ("knowledge_fts", "knowledge_cjk_fts"):
            cur.execute(
                f"DELETE FROM {table} WHERE title=? "
                "AND doc_type IN ('base_item','augment','crafting_lever')",
                (name,),
            )
        fts.append(("base_item", mid, name, kind, f"{name} ({kind}, drop lv {item['drop_level']})"))
        if kind == "Augment":
            meta = augments[name]
            cur.execute(
                "INSERT OR REPLACE INTO augments VALUES (?,?,?,?,?,?,0,0,?,?,?,'',1,?,?)",
                (
                    mid,
                    name,
                    meta["type"],
                    item["required_level"],
                    meta["limit"],
                    meta["limit_id"],
                    json.dumps(meta["socket_rules"]),
                    json.dumps(item["effects"]),
                    json.dumps(item["bonded"]),
                    art.removeprefix("Art/"),
                    Path(art).name,
                ),
            )
            desc = "; ".join(
                f"{slot}: {effect}"
                for group in ("effects", "bonded")
                for slot, effects in item[group].items()
                for effect in effects
            )
            fts.append(("augment", mid, name, meta["type"], f"{name}: {desc}"))
            continue
        lever_id = name.lower().replace(" ", "_")
        mod_id, family = item["mod_id"], item["family"]
        forced = dict.fromkeys(item["classes"], mod_id)
        targets = []
        for slug in forced:
            targets.append(
                cur.execute(
                    "SELECT item_class FROM base_items WHERE poe2db_slug=? "
                    "AND item_class<>'Hidden Item'",
                    (slug,),
                ).fetchone()[0]
            )
            cur.execute(
                "INSERT OR REPLACE INTO mod_tiers VALUES (?,?,'perfect_essence',?,?,?,?,?,?,1,1,?,"
                "1000,'deterministic',NULL,?,0,1,'[]','[]','[]','[]',?)",
                (
                    f"{slug}:perfect_essence:{mod_id}:{name}:1",
                    slug,
                    mod_id,
                    family,
                    family,
                    json.dumps([family]),
                    item["side"],
                    item["affix"],
                    item["required_level"],
                    name,
                    item["stat"],
                ),
            )
        category = "perfect_or_corrupted_essence"
        cur.execute(
            "INSERT OR REPLACE INTO crafting_levers "
            "VALUES (?,?,?,?,1,'rare->remove_1_add_1_forced',?,"
            "NULL,NULL,NULL,NULL,?,?)",
            (
                lever_id,
                name,
                mid,
                category,
                json.dumps(targets),
                json.dumps(forced),
                item["description"],
            ),
        )
        fts.append(
            (
                "crafting_lever",
                lever_id,
                name,
                category,
                f"{name}: {item['description']} {item['stat']}",
            )
        )


def _apply_frequency_changes(cur: sqlite3.Cursor, changes: list[tuple[str, str]]) -> None:
    """Reweight older exports once. Spawn tags in Mods.datc64 are eligibility flags."""
    if cur.execute("SELECT 1 FROM meta WHERE key='frequency_overlay_1_0_1'").fetchone():
        return
    if not changes:
        return
    updates = []
    for base, raw in changes:
        for line in json.loads(raw):
            rate = re.search(r"(?:roughly )?(\d+)% (more|less) often", line)
            if not rate:
                continue
            factor = 1 + int(rate[1]) * (1 if rate[2] == "more" else -1) / 100
            names = re.match(r"The (.+?) Modifiers on ", line)
            if names:
                patterns = [
                    "%" + names[1] + (" per second" if names[1] == "Life Regeneration" else "")
                ]
            else:
                damage = re.match(r"The increased (.+?) Damage modifiers on ", line)
                if not damage:
                    continue
                patterns = [
                    "% increased " + kind + " Damage" for kind in re.split(r", | and ", damage[1])
                ]
            updates.extend((factor, base, pat) for pat in patterns)
    cur.executemany(
        """
        UPDATE mod_tiers SET weight=round(weight*?), weight_confidence='patch_estimate'
        WHERE base_group_slug=? AND source_pool='normal' AND stat_text LIKE ?
    """,
        updates,
    )
    if updates:
        cur.execute("INSERT INTO meta VALUES ('frequency_overlay_1_0_1','GGG 24252')")


def _refresh_patch_items(cur: sqlite3.Cursor, pob_data_dir: Path, overlay_fts: list[tuple]) -> None:
    """Use skill and base IDs to update the corresponding direct client records."""
    from gamedata.poe2db_overlays import UNIQUE_MOD_SOURCES_DDL

    cur.execute(UNIQUE_MOD_SOURCES_DDL)
    from poe2brain.pob.bootstrap import _read_tree_commit

    revision = _read_tree_commit(pob_data_dir.resolve().parents[1])
    source_url = (
        "https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2/tree/"
        f"{revision}/src/Data/Uniques"
        if revision
        else "PoB2:src/Data/Uniques"
    )
    for uid, name, base, category, _, imp, exp, *_ in parse_pob_uniques(
        pob_data_dir / "Uniques", set()
    ):
        row = cur.execute(
            """SELECT id, drop_source FROM uniques WHERE name=? AND base_type=?
            AND (id=? OR explicits_json LIKE '%Version:%' OR name IN
            (SELECT name FROM patch_1_0_deltas WHERE entity_type='unique' AND patch<>'1.0.0'))""",
            (name, base, uid),
        ).fetchone()
        if row is None or not json.loads(exp):
            continue
        uid, source = row
        cur.execute(
            "INSERT OR REPLACE INTO unique_mod_sources VALUES (?, 'pob2', ?)", (uid, source_url)
        )
        cur.execute(
            "UPDATE uniques SET implicits_json=?, explicits_json=? WHERE id=?", (imp, exp, uid)
        )
        body = _unique_body(name, base, category, json.loads(imp), json.loads(exp), source)
        cur.execute(
            "UPDATE knowledge_fts SET body=? WHERE doc_type='unique' AND doc_id=?", (body, uid)
        )

    changes = cur.execute(
        "SELECT name, details_json FROM patch_1_0_deltas WHERE patch='1.0.1' "
        "AND entity_type='base_item'"
    ).fetchall()
    _apply_frequency_changes(cur, changes)
    changed_bases = {name for name, _ in changes}
    for _, raw in changes:
        for line in json.loads(raw):
            match = re.match(
                r"The (.+?) Modifier on (\w+) now grants (\d+)-(\d+)% increased (\w+) Damage", line
            )
            if match:
                affix, family, lo, hi, element = match.groups()
                cur.execute(
                    """UPDATE mod_tiers SET
                       stats_json=json_set(stats_json,'$[0].min',?,'$[0].max',?),
                       stat_text=? WHERE base_group_slug=? AND affix_name=? AND source_pool='normal'
                       AND stat_text LIKE ?""",
                    (
                        int(lo),
                        int(hi),
                        f"({lo}-{hi})% increased {element} Damage",
                        family,
                        affix,
                        f"% increased {element} Damage",
                    ),
                )
            vest = re.match(r"(.+) now grants (\d+) Evasion \(from \d+\)", line)
            if vest:
                cur.execute(
                    """UPDATE base_items SET properties_json=json_remove(
                    json_set(properties_json,'$.evasion',?), '$.energy_shield') WHERE name=?""",
                    (int(vest[2]), vest[1]),
                )
    rule = cur.execute(
        "SELECT summary FROM patch_1_0_deltas WHERE entity_type='mechanic' AND name='Traps'"
    ).fetchone()
    if rule:
        limit, old = re.search(r"now (\d+) \(previously (\d+)\)", rule[0]).groups()
        cur.execute(
            """UPDATE keywords SET definition_clean=replace(definition_clean,?,?),
                    definition_raw=replace(definition_raw,?,?) WHERE term='Traps'""",
            (
                f"Trap Limit is {old}",
                f"Trap Limit is {limit}",
                f"Trap [Limit] is {old}",
                f"Trap [Limit] is {limit}",
            ),
        )
        cur.execute(
            "UPDATE knowledge_fts SET body=replace(body,?,?) "
            "WHERE title='Traps' AND doc_type='keyword'",
            (f"Trap Limit is {old}", f"Trap Limit is {limit}"),
        )
    amulets = (pob_data_dir / "Bases/amulet.lua").read_text(encoding="utf-8")
    for item_id, body in re.findall(r'itemBases\["([^"]+)"\] = \{(.*?)\n\}', amulets, re.S):
        name = re.search(r'name = "([^"]+)"', body)[1]
        if name not in changed_bases:
            continue
        level = int(re.search(r"level = (\d+)", body)[1])
        implicit = re.search(r'implicit = "([^"]+)"', body)[1]
        cur.execute(
            """INSERT OR REPLACE INTO base_items VALUES (?,?,'Amulet','Amulets',?,3,3,
                    '["amulet","default"]',?,'{}',1)""",
            (item_id, name, level, json.dumps([implicit])),
        )
        for table in ("knowledge_fts", "knowledge_cjk_fts"):
            cur.execute(f"DELETE FROM {table} WHERE doc_type='base_item' AND doc_id=?", (item_id,))
        overlay_fts.append(("base_item", item_id, name, "Amulet", f"{name} {implicit}"))

    # Retain client-only cost and stat fields, replacing the values exported by PoB.
    changed_skills = {
        r[0]
        for r in cur.execute(
            "SELECT name FROM patch_1_0_deltas WHERE patch='1.0.1' "
            "AND entity_type IN ('skill_gem','support_gem')"
        )
    }
    for skill_id, name, _, _, _, _, mana1, mana20, _, _, _, raw in parse_pob_skill_mechanics(
        pob_data_dir / "Skills"
    ):
        if name not in changed_skills:
            continue
        row = cur.execute(
            "SELECT level_scaling_json FROM skill_mechanics WHERE skill_id=?", (skill_id,)
        ).fetchone()
        if not row:
            continue
        levels = json.loads(row[0])
        by_level = {r["gem_level"]: r for r in json.loads(raw)}
        for lv in levels:
            update = by_level.get(lv["gem_level"], {})
            if "mana_cost" in update:
                lv.setdefault("costs", {})["Mana"] = update["mana_cost"]
            if "attack_damage_pct" in update and "damage_effectiveness" in lv:
                lv["damage_effectiveness"] = update["attack_damage_pct"] / 100
            lv.update({k: v for k, v in update.items() if v is not None})
        cur.execute(
            """UPDATE skill_mechanics SET mana_cost_l1=coalesce(?,mana_cost_l1),
                    mana_cost_l20=coalesce(?,mana_cost_l20), level_scaling_json=?
                    WHERE skill_id=?""",
            (mana1, mana20, json.dumps(levels, separators=(",", ":")), skill_id),
        )


def _refresh_patch_backfills(
    cur: sqlite3.Cursor, bundled_dir: Path, pob_data_dir: Path | None, overlay_fts: list[tuple]
) -> None:
    # The client and PoB may lag official skill releases. Publish sourced item data
    # independently, without inventing granted effects or support predicates.
    support_path = bundled_dir / "overlays/support_gems_1_0_1.json"
    if support_path.is_file():
        for name, gem in json.loads(support_path.read_text(encoding="utf-8")).items():
            if cur.execute(
                "SELECT 1 FROM gems WHERE name=? AND id<>?", (name, gem["id"])
            ).fetchone():
                continue
            gid, tier, tags = gem["id"], gem["tier"], gem["tags"]
            description = "\n".join([gem["description"], *gem["modifiers"]])
            cur.execute(
                """INSERT OR IGNORE INTO gems
                (id,name,gem_kind,color,support_tier,uncut_gem_tier,req_dex,tags_json,
                 req_weights_json,recommended_supports_json,description,quality_stats_json,
                 alt_quality_stats_json,is_live_poe2)
                VALUES (?,?,'support','g',?,?,?,?,'{"dex":100}','[]',?,'[]','[]',1)""",
                (gid, name, tier, tier, gem["dexterity"], json.dumps(tags), description),
            )
            for table in ("knowledge_fts", "knowledge_cjk_fts"):
                cur.execute(f"DELETE FROM {table} WHERE doc_type='gem' AND doc_id=?", (gid,))
            body = _direct_gem_fts_body(name, "support", tags, description, [])
            overlay_fts.append(("gem", gid, name, "support", body))
    if pob_data_dir and (pob_data_dir / "Bases/amulet.lua").is_file():
        _refresh_patch_items(cur, pob_data_dir, overlay_fts)
        _refresh_patch_drops(cur, bundled_dir, pob_data_dir, overlay_fts)


def refresh_direct_datc64_bundled_tables(
    bundled_dir: Path,
    out_sqlite: Path,
    *,
    pob_data_dir: Path | None = None,
    tree_json: Path | None = None,
    tree_source: str = "ggg_json",
) -> dict[str, str]:
    """Refresh localizations, mechanics and patch deltas on the direct client database."""
    mechanics_facts = json.loads((bundled_dir / "mechanics_facts.json").read_text(encoding="utf-8"))
    mf_rows, mf_fts = build_mechanics_fact_rows(mechanics_facts)
    delta_rows, delta_fts_rows, delta_cjk_by_id = build_patch_1_0_delta_rows(
        bundled_dir / "patch_1_0_deltas.json"
    )
    overlay_fts = [*mf_fts, *delta_fts_rows]

    out_sqlite = out_sqlite.resolve()
    tmp_sqlite = out_sqlite.with_name(f".{out_sqlite.name}.{os.getpid()}.tmp")
    if tmp_sqlite.exists():
        tmp_sqlite.unlink()
    import shutil

    original = out_sqlite.stat()
    shutil.copy2(out_sqlite, tmp_sqlite)
    staged_tree = tmp_sqlite.with_suffix(".tree.stage")
    staged_tree.unlink(missing_ok=True)
    conn = sqlite3.connect(tmp_sqlite)
    try:
        cur = conn.cursor()
        cols = {r[1] for r in cur.execute("PRAGMA table_info(passive_nodes)")}
        if "unlock_constraint_json" not in cols:
            cur.execute(
                "ALTER TABLE passive_nodes ADD COLUMN "
                "unlock_constraint_json TEXT NOT NULL DEFAULT '{}'"
            )
        if tree_json is not None and "is_only_weapon_set" not in cols:
            cur.execute(
                "ALTER TABLE passive_nodes ADD COLUMN is_only_weapon_set INTEGER NOT NULL DEFAULT 0"
            )
        if tree_json is not None:
            tree = load_tree_payload(tree_json)
            nodes, fts, anoints, classes, grants = parse_passive_tree_bundle(
                tree, tree_version="1_0", tree_source=tree_source
            )
            if not nodes or not classes:
                raise ValueError(f"No playable passive tree in {tree_json}")
            for table, records, width in (
                ("passive_nodes", nodes, 25),
                ("passive_tree_classes", classes, 10),
                ("anoints", anoints, 7),
            ):
                cur.execute(f"DELETE FROM {table}")
                cur.executemany(f"INSERT INTO {table} VALUES ({','.join('?' * width)})", records)
            cur.execute("DELETE FROM granted_skills WHERE source = 'ggg_tree'")
            cur.execute(
                "INSERT OR REPLACE INTO meta VALUES ('granted_skills_tree_supplemented_count', ?)",
                (str(len(grants)),),
            )
            cur.executemany(
                "INSERT OR REPLACE INTO granted_skills VALUES (?,?,?,?,?,?,?,?)", grants
            )
            cur.execute("DELETE FROM knowledge_fts WHERE doc_type = 'passive_node'")
            cur.execute("DELETE FROM knowledge_cjk_fts WHERE doc_type = 'passive_node'")
            overlay_fts.extend(fts)
            cur.execute("INSERT OR REPLACE INTO meta VALUES ('tree_source', ?)", (tree_source,))

        cur.execute("DELETE FROM quest_rewards WHERE act >= 5")
        cur.executemany(
            "INSERT INTO quest_rewards VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            _campaign_rewards(cur),
        )
        quests = cur.execute(
            "SELECT * FROM quest_rewards ORDER BY act, area_level, quest_key"
        ).fetchall()
        overlay_fts.extend(_quest_fts(quests))
        _refresh_localizations(cur, bundled_dir)
        zh_by_en_lower: dict[str, set[str]] = {}
        for en_nm, zh_nm in cur.execute("SELECT en_name, zh_name FROM entity_names"):
            if en_nm and zh_nm:
                zh_by_en_lower.setdefault(str(en_nm).lower(), set()).add(str(zh_nm))

        updated = []
        for row_id, title, previous in cur.execute(
            "SELECT rowid, title, zh_names FROM knowledge_cjk_fts"
        ):
            terms = zh_by_en_lower.get(title.lower(), set())
            missing = sorted(term for term in terms if term not in previous)
            if missing:
                updated.append((" ".join([previous, *missing]).strip(), row_id))
        cur.executemany("UPDATE knowledge_cjk_fts SET zh_names = ? WHERE rowid = ?", updated)

        cur.execute("DELETE FROM mechanics_facts")
        cur.executemany(
            "INSERT INTO mechanics_facts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            mf_rows,
        )
        if "patch" not in {r[1] for r in cur.execute("PRAGMA table_info(patch_1_0_deltas)")}:
            cur.execute(
                "ALTER TABLE patch_1_0_deltas ADD COLUMN patch TEXT NOT NULL DEFAULT '1.0.0'"
            )
        cur.execute("DELETE FROM patch_1_0_deltas")
        if delta_rows:
            cur.executemany(
                "INSERT INTO patch_1_0_deltas VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                delta_rows,
            )

        # The client retains legacy currencies. Apply the same drop exclusions as the
        # RePoE build while preserving the records for Standard and historical lookups.
        overrides = json.loads((bundled_dir / "weights_overrides.json").read_text("utf-8"))
        removed = [
            (name,) for name in set(overrides["removed_levers_in_patch"]) | PATCH_1_0_REMOVED_LEVERS
        ]
        cur.executemany(
            "UPDATE crafting_levers SET is_active_drop_in_patch = 0 WHERE name = ?", removed
        )
        cur.executemany("UPDATE base_items SET is_live_poe2 = 0 WHERE name = ?", removed)

        # Normalize direct-datc64 1.0 crafting metadata & mixed boolean-1 vs 1000 mod weights:
        # 1. Raw Bloodstone & Upgrading Forgemarks (Act 1-2 ilvl <= 35 per keyword)
        cur.execute(
            "UPDATE crafting_levers "
            "SET applies_to_rarities = 'rare->replace_chosen_mod_with_forgemark', "
            "    min_mod_level_floor = COALESCE(min_mod_level_floor, 1) "
            "WHERE lever_id = 'raw_bloodstone'"
        )
        cur.execute(
            "UPDATE crafting_levers "
            "SET max_item_level = 35, min_mod_level_floor = COALESCE(min_mod_level_floor, 1) "
            "WHERE lever_id IN ('crimson_copper', 'crimson_leather', 'crimson_silver')"
        )
        # 2. Prevent 1000x weight distortion where raw Mods.datc64 boolean weight=1 rows coexist
        #    with weight>=100 rows on the same base_group_slug (Jewels, Swords, Daggers, Traps).
        cur.execute(
            """
            UPDATE mod_tiers
            SET weight = 1000, weight_confidence = 'equal_unmeasured'
            WHERE source_pool = 'normal'
              AND weight = 1
              AND base_group_slug IN (
                  SELECT base_group_slug
                  FROM mod_tiers
                  WHERE source_pool = 'normal'
                  GROUP BY base_group_slug
                  HAVING MAX(weight) >= 100
              )
            """
        )

        cur.execute(
            "DELETE FROM knowledge_fts WHERE doc_type IN "
            "('mechanic_fact', 'mechanics_fact', 'patch_delta', 'quest_reward')"
        )
        _refresh_patch_backfills(cur, bundled_dir, pob_data_dir, overlay_fts)
        cur.executemany("INSERT INTO knowledge_fts VALUES (?, ?, ?, ?, ?)", overlay_fts)
        _refresh_unique_rolls(cur, bundled_dir)
        overlay_meta = _apply_poe2db_overlays(cur, bundled_dir, zh_by_en_lower)
        _refresh_direct_gem_quality_stats(cur, pob_data_dir)
        if tree_json is not None:
            if _compile_passive_archive(tree, bundled_dir, staged_tree, cur, pob_data_dir) is None:
                raise ValueError("Direct refresh needs a full GGG export with node IDs and groups.")
        else:
            _refresh_passive_unlock_constraints(cur, bundled_dir, pob_data_dir)

        cur.execute(
            "DELETE FROM knowledge_cjk_fts WHERE doc_type IN "
            "('mechanic_fact', 'mechanics_fact', 'patch_delta', 'quest_reward')"
        )
        cjk_fts_rows: list[tuple[str, str, str, str, str]] = []
        quest_terms = {
            q[0]: zh_by_en_lower.get(q[3].lower(), set()) | zh_by_en_lower.get(q[7].lower(), set())
            for q in quests
        }
        for dt, did, title, cat, _body in overlay_fts:
            zh_terms = set(zh_by_en_lower.get(title.lower(), ()))
            if dt == "quest_reward":
                zh_terms.update(quest_terms[did])
            if dt == "patch_delta" and did in delta_cjk_by_id:
                zh_terms.update(delta_cjk_by_id[did])
            cjk_fts_rows.append((dt, did, title, " ".join(sorted(zh_terms)), cat))
        cur.executemany("INSERT INTO knowledge_cjk_fts VALUES (?, ?, ?, ?, ?)", cjk_fts_rows)
        _enforce_removed_gems_inactive(cur)
        meta_patch_row = cur.execute("SELECT value FROM meta WHERE key = 'patch'").fetchone()
        direct_patch = (
            str(meta_patch_row[0]).strip() if meta_patch_row and meta_patch_row[0] else SYNC_PATCH
        )
        _refresh_skill_support_rpn_tables(cur, pob_data_dir, target_patch=direct_patch)
        if direct_patch.startswith("1.0"):
            _apply_patch_overrides(cur, bundled_dir, direct=True)

        for table in (
            "passive_nodes",
            "passive_tree_classes",
            "anoints",
            "granted_skills",
            "uniques",
            "mod_tiers",
            "crafting_levers",
            "augments",
            "base_items",
            "gems",
            "skill_mechanics",
            "zh_build_names",
            "entity_names",
            "zh_item_modifiers",
            "skill_effect_types",
            "gem_granted_effects",
        ):
            count = cur.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            cur.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (f"{table}_count", str(count)))
        fts_total = int(cur.execute("SELECT COUNT(*) FROM knowledge_fts").fetchone()[0])
        for meta_key, meta_val in (
            ("mechanics_facts_count", str(len(mf_rows))),
            ("patch_1_0_deltas_count", str(len(delta_rows))),
            ("fts_docs_count", str(fts_total)),
            ("quest_rewards_count", str(len(quests))),
            *overlay_meta.items(),
        ):
            cur.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (meta_key, meta_val))

        counts = dict(cur.execute("SELECT key, value FROM meta").fetchall())
        conn.commit()
        cur.execute("VACUUM")
        conn.close()
        _publish_catalog(tmp_sqlite, out_sqlite, staged_tree, source=original)
        return counts
    except BaseException:
        conn.close()
        staged_tree.unlink(missing_ok=True)
        if tmp_sqlite.exists():
            tmp_sqlite.unlink()
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description="Build PoE2 SQLite + FTS5 gamedata database")
    parser.add_argument("--bundled-dir", type=Path, default=BUNDLED_DATA_DIR)
    parser.add_argument("--cache-dir", type=Path, default=get_cache_dir() / "gamedata_upstream")
    parser.add_argument("--pob-data-dir", type=Path, default=get_pob2_paths().src_dir / "Data")
    parser.add_argument(
        "--tree-json",
        type=Path,
        default=None,
        help=(
            "Optional standalone passive skill tree JSON path (e.g. GGG 1.0 tree_1_0.json) "
            "used to populate passive_nodes before upstream PoB2 ships TreeData/1_0."
        ),
    )
    parser.add_argument("--out", type=Path, default=get_target_gamedata_db_path())
    parser.add_argument(
        "--refresh-poe2db-overlays",
        action="store_true",
        help=(
            "Re-fetch poe2db.tw pages for blank live uniques and Act 5 spectres and rewrite "
            "data/overlays/*.json before syncing (network). Regular syncs apply them offline."
        ),
    )
    parser.add_argument(
        "--tree-source", default="ggg_json", help="Source revision of the supplied tree export"
    )
    args = parser.parse_args()

    if args.refresh_poe2db_overlays:
        refresh_poe2db_overlays(args.bundled_dir)

    args.out = args.out.resolve()
    if _is_direct_datc64_db(args.out):
        counts = refresh_direct_datc64_bundled_tables(
            args.bundled_dir,
            args.out,
            pob_data_dir=args.pob_data_dir,
            tree_json=args.tree_json,
            tree_source=args.tree_source,
        )
    else:
        repoe_dir, ee2_data_dir = ensure_upstream_cache(args.cache_dir)
        if args.tree_json is None:
            pob_ver_tuple, _pob_ver_str, _pob_path = discover_pob2_tree_data(args.pob_data_dir)
            if pob_ver_tuple is None or pob_ver_tuple < (1, 0):
                ensure_ggg_skilltree_cache(args.cache_dir)
        counts = build_database(
            repoe_dir,
            ee2_data_dir,
            args.pob_data_dir,
            args.bundled_dir,
            args.out,
            tree_json=args.tree_json,
            tree_source=args.tree_source,
            cache_dir=args.cache_dir,
        )
    pruned = (
        _prune_stale_gamedata_dbs(args.out)
        if args.out == get_target_gamedata_db_path().resolve()
        else []
    )
    if pruned:
        print(f"Pruned stale gamedata DBs: {', '.join(p.name for p in pruned)}", file=sys.stderr)
    print(f"Built {args.out} ({args.out.stat().st_size:,} bytes)", file=sys.stderr)
    for k, v in counts.items():
        print(f"  {k:32s}: {v}", file=sys.stderr)


if __name__ == "__main__":
    main()
