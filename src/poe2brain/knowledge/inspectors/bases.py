# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Base item lookup, live alternatives, and available affixes."""

from __future__ import annotations

import json
import re
import sqlite3

from poe2brain.config import POE2_PATCH
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.inspectors.models import BaseItemInspection, TopAffixSummary
from poe2brain.knowledge.mechanics import (
    BASE_NOUN_SLUG_HINTS,
    POE1_BASE_TRAP_MAP,
    STALE_BASE_PREFIX_RE,
)
from poe2brain.knowledge.patch_deltas import lookup_1_0_base_class_delta, lookup_1_0_delta
from poe2brain.knowledge.zh_aliases import translate_zh_query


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
