# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Unique item lookup, drop sources, and chance eligibility."""

from __future__ import annotations

import json

from poe2brain.config import POE2_PATCH
from poe2brain.i18n.resolver import translate_query
from poe2brain.knowledge.affinities import SOVEREIGN, affinity_catalog, granted_affinity
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.inspectors.models import UniqueInspection
from poe2brain.knowledge.mechanics import (
    FTS_STOPWORDS,
    _clean_unique_lines,
    extract_query_tokens,
    sanitize_fts5_query,
)
from poe2brain.knowledge.patch_deltas import (
    Patch10Delta,
    lookup_1_0_delta,
    merge_unique_1_0_delta_mods,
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
    rolls = [a for line in name.splitlines() if (a := granted_affinity(line))]
    q = SOVEREIGN if rolls else translate_query(db, name.strip(), "unique")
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
        if row is None and unique_delta_fallback is not None:
            return UniqueInspection(
                id=unique_delta_fallback.id,
                name=unique_delta_fallback.name,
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
        import difflib

        all_uniques = [
            str(r["name"])
            for r in db.query_all("SELECT DISTINCT name FROM uniques WHERE is_live_poe2 = 1")
        ]
        low_to_name = {u.casefold(): u for u in all_uniques}
        close_keys = difflib.get_close_matches(
            q_norm.casefold(), list(low_to_name.keys()), n=3, cutoff=0.6
        )
        suggestions = [low_to_name[k] for k in close_keys]
        did_you_mean = f" Did you mean: {', '.join(suggestions)}?" if suggestions else ""
        raise LookupError(
            f"No PoE2 {POE2_PATCH} unique item found matching '{name}'.{did_you_mean}"
        )

    cols = set(row.keys())
    base_type = str(row["base_type"])
    slot_cat = str(row["slot_category"])
    base_row = db.query_one(
        "SELECT item_class, is_live_poe2 FROM base_items WHERE lower(name) = lower(?) LIMIT 1",
        (base_type,),
    )
    item_class = str(base_row["item_class"]) if base_row is not None else slot_cat
    # A renamed item's old base is known, but its reworked rolls aren't in this row.
    stale_mods = unique_delta_fallback and unique_delta_fallback.pob2_0_5_status == "stale_in_0_5"
    explicits, has_variants_lines = _clean_unique_lines(
        [] if stale_mods else json.loads(row["explicits_json"])
    )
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
    if unique_delta is not None:
        explicits = merge_unique_1_0_delta_mods(
            resolved_name,
            explicits,
            delta=unique_delta,
            db=db,
        )

    return UniqueInspection(
        id=str(row["id"]),
        name=resolved_name,
        affinities=rolls
        or (list(affinity_catalog().values()) if resolved_name == SOVEREIGN else []),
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
