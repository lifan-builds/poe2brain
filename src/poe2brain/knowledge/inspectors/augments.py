# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Augment lookup and runeforge recipe search."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.inspectors.models import AugmentSummary, RuneforgeRecipeSummary
from poe2brain.knowledge.mechanics import FTS_STOPWORDS, extract_query_tokens, sanitize_fts5_query
from poe2brain.knowledge.patch_deltas import lookup_1_0_delta
from poe2brain.knowledge.zh_aliases import contains_cjk, resolve_entity, translate_zh_query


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
    localized = resolve_entity(raw_q, category="augment") if contains_cjk(raw_q) else None
    q = localized or translate_zh_query(raw_q)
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
