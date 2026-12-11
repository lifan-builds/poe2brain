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
from datetime import UTC, datetime
from pathlib import Path

from poe2brain.config import (
    BUNDLED_DATA_DIR,
    DEFAULT_PATCH,
    get_cache_dir,
    get_pob2_paths,
    get_target_gamedata_db_path,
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
from gamedata.schema import init_schema  # noqa: E402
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
    resolve_passive_tree_source as resolve_passive_tree_source,
)


def _maybe_refresh_tree_1_0_lua_gz(
    tree_json_path: Path | None,
    tree_version: str,
    bundled_dir: Path,
) -> dict[str, int] | None:
    """Refresh `bundled_dir/tree_1_0.lua.gz` when syncing from an official GGG 1.0 tree JSON."""
    if tree_json_path is None or tree_json_path.suffix.lower() != ".json":
        return None
    if not tree_json_path.is_file():
        return None
    ver_nums = [int(n) for n in re.findall(r"\d+", str(tree_version or ""))]
    if len(ver_nums) < 2 or (ver_nums[0], ver_nums[1]) < (1, 0):
        return None
    raw = json.loads(tree_json_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not is_ggg_1_0_tree_export_payload(raw):
        return None
    return compile_ggg_1_0_tree_lua_gz(tree_json_path, bundled_dir / TREE_1_0_LUA_GZ_FILENAME)


def build_database(
    repoe_dir: Path,
    ee2_data_dir: Path,
    pob_data_dir: Path,
    bundled_dir: Path,
    out_sqlite: Path,
    *,
    tree_json: Path | None = None,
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
    tmp_sqlite = out_sqlite.with_name(f".{out_sqlite.name}.{os.getpid()}.tmp")
    if tmp_sqlite.exists():
        tmp_sqlite.unlink()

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
            "INSERT OR REPLACE INTO skill_mechanics VALUES "
            "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
        existing_live_gem_names = {
            str(r[1]).strip().lower() for r in gem_rows if int(r[17]) == 1
        }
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
        for (
            uid,
            uname,
            btype,
            scat,
            _rl,
            imps,
            exps,
            _is_live,
            _dds,
            _leaf,
            dsrc,
            _hvar,
        ) in unique_rows:
            exp_text = "; ".join(json.loads(exps))
            imp_text = "; ".join(json.loads(imps))
            src_suffix = f" | Source: {dsrc}" if dsrc else ""
            fts_rows.append(
                (
                    "unique",
                    uid,
                    uname,
                    scat,
                    f"{uname} ({btype}, {scat}): {imp_text} | {exp_text}{src_suffix}",
                )
            )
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
            cur.executemany(
                "INSERT OR REPLACE INTO entity_names VALUES (?, ?, ?, ?)", ee2_aliases
            )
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
            bundled_dir=bundled_dir,
        )
        tree_1_0_lua_gz_stats = _maybe_refresh_tree_1_0_lua_gz(
            resolved_tree.path,
            resolved_tree.tree_version,
            bundled_dir,
        )
        if passive_class_rows:
            cur.executemany(
                "INSERT OR REPLACE INTO passive_tree_classes VALUES "
                "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                passive_class_rows,
            )
        if passive_node_rows:
            cur.executemany(
                "INSERT OR REPLACE INTO passive_nodes VALUES "
                "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                passive_node_rows,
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
                "INSERT OR REPLACE INTO patch_1_0_deltas VALUES "
                "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
        cur.executemany(
            "INSERT OR REPLACE INTO quest_rewards VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            quest_rows,
        )
        for q_row in quest_rows:
            qk, _act_i, act_lbl, area, alvl, qsrc, rkind, st_txt, _opts_j, _qp = q_row
            fts_rows.append(
                (
                    "quest_reward",
                    qk,
                    f"{act_lbl}: {area} ({qsrc})",
                    "campaign",
                    f"Permanent campaign quest reward ({rkind}, area lv {alvl}): {st_txt}",
                )
            )

        cur.executemany("INSERT INTO knowledge_fts VALUES (?, ?, ?, ?, ?)", fts_rows)
        cjk_fts_rows: list[tuple[str, str, str, str, str]] = []
        for dt, did, title, cat, _body in fts_rows:
            if dt == "mod_tier":
                continue
            zh_terms = set(zh_by_en_lower.get(title.lower(), ()))
            if dt == "patch_delta" and did in delta_cjk_by_id:
                zh_terms.update(delta_cjk_by_id[did])
            cjk_fts_rows.append((dt, did, title, " ".join(sorted(zh_terms)), cat))
        cur.executemany("INSERT INTO knowledge_cjk_fts VALUES (?, ?, ?, ?, ?)", cjk_fts_rows)

        zh_build_names_cnt = int(cur.execute("SELECT COUNT(*) FROM zh_build_names").fetchone()[0])
        entity_names_cnt = int(cur.execute("SELECT COUNT(*) FROM entity_names").fetchone()[0])
        target_patch = os.environ.get("POE2BRAIN_PATCH", "").strip() or SYNC_PATCH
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
        if tree_1_0_lua_gz_stats is not None:
            counts["tree_1_0_lua_gz_nodes"] = str(tree_1_0_lua_gz_stats["nodes"])
            counts["tree_1_0_lua_gz_bytes"] = str(tree_1_0_lua_gz_stats["gz_bytes"])
        cur.executemany("INSERT INTO meta VALUES (?, ?)", list(counts.items()))

        conn.commit()
        cur.execute("VACUUM")
        conn.close()
        os.replace(tmp_sqlite, out_sqlite)
        return counts
    except BaseException:
        conn.close()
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
    args = parser.parse_args()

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
        cache_dir=args.cache_dir,
    )
    pruned = _prune_stale_gamedata_dbs(args.out)
    if pruned:
        print(f"Pruned stale gamedata DBs: {', '.join(p.name for p in pruned)}", file=sys.stderr)
    print(f"Built {args.out} ({args.out.stat().st_size:,} bytes)", file=sys.stderr)
    for k, v in counts.items():
        print(f"  {k:32s}: {v}", file=sys.stderr)


if __name__ == "__main__":
    main()
