# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import os
from typing import Any

from poe2brain.cli._fast_common import (
    _emit_fast_json_raw,
    _fast_gamedata_db_path,
    _fast_has_cjk,
    _fast_patch,
    _fast_preferred_lang,
)

_FTS_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "the",
        "is",
        "are",
        "was",
        "were",
        "be",
        "to",
        "of",
        "in",
        "on",
        "for",
        "with",
        "how",
        "does",
        "do",
        "what",
        "why",
        "can",
        "poe",
        "poe1",
        "poe2",
        "work",
        "works",
    }
)

_SPELLING_SYNONYMS: dict[str, str] = {
    "armor": "armour",
    "armour": "armor",
    "defense": "defence",
    "defence": "defense",
    "defenses": "defences",
    "defences": "defenses",
    "homogenizing": "homogenising",
    "homogenising": "homogenizing",
    "homogenize": "homogenise",
    "homogenise": "homogenize",
    "crystallization": "crystallisation",
    "crystallisation": "crystallization",
    "catalyzing": "catalysing",
    "catalysing": "catalyzing",
    "scepter": "sceptre",
    "sceptre": "scepter",
    "scepters": "sceptres",
    "sceptres": "sceptres",
    "jeweler": "jeweller",
    "jeweller": "jeweler",
    "jewelers": "jewellers",
    "jewellers": "jewelers",
    "color": "colour",
    "colour": "color",
}

_TOPIC_ABBREVIATIONS: dict[str, str] = {
    "ci": "Chaos Inoculation",
    "eb": "Eldritch Battery",
    "mom": "Mind Over Matter",
    "aof": "Avatar of Fire",
    "es": "Energy Shield",
    "coc": "Cast on Critical meta energy",
    "6l": "uncut gems jewellers sockets",
    "6-link": "uncut gems jewellers sockets",
    "six-link": "uncut gems jewellers sockets",
}

_DEFAULT_TAME_BEAST_RULE: str = (
    "Tame Beast captures Rare Beast-category monsters as a Reviving Companion "
    "(reserves % Spirit; default limit 1 Companion). Bind Spectre binds any "
    "non-unique Spectre-eligible monster for flat Spirit."
)


def _fast_extract_query_tokens(query: str) -> list[str]:
    import re

    normalized = query.replace("\u2019", "'").replace("\u2018", "'")
    depossessed = re.sub(r"['\u2019]s\b", "", normalized, flags=re.IGNORECASE)
    raw_tokens = re.findall(r"[A-Za-z0-9]+", depossessed)
    expanded: list[str] = []
    for tok in raw_tokens:
        low = tok.lower()
        if low in _TOPIC_ABBREVIATIONS and len(raw_tokens) <= 3:
            expanded.extend(re.findall(r"[A-Za-z0-9]+", _TOPIC_ABBREVIATIONS[low]))
        else:
            expanded.append(tok)
    return expanded


def _fast_sanitize_fts5_query(query: str, *, operator: str = "AND") -> str:
    op = "OR" if operator.upper() == "OR" else "AND"
    tokens = _fast_extract_query_tokens(query)
    if not tokens:
        return ""
    filtered = [t for t in tokens if t.lower() not in _FTS_STOPWORDS]
    active_tokens = filtered if filtered else tokens
    clauses: list[str] = []
    seen: set[str] = set()
    for tok in active_tokens:
        low = tok.lower()
        if low in seen:
            continue
        seen.add(low)
        alt = _SPELLING_SYNONYMS.get(low)
        if alt and alt != low:
            seen.add(alt)
            clauses.append(f'("{low}" OR "{alt}")')
        else:
            clauses.append(f'"{low}"')
    return f" {op} ".join(clauses)


def _fast_truncate_text(text: str, max_chars: int = 360) -> str:
    compact = " ".join(text.split())
    if len(compact) <= max_chars:
        return compact
    return compact[: max_chars - 1].rstrip() + "…"


def _fast_wiki_mechanic(
    rest: list[str],
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> int | None:
    """Direct stdlib SQLite fast-path for `poe2 wiki mechanic <topic> [--limit N] --json`."""
    if _fast_preferred_lang() != "en":
        return None

    topic: str | None = None
    limit = 4
    json_output = False
    i = 0
    n = len(rest)
    while i < n:
        tok = rest[i]
        if tok == "--json":
            json_output = True
            i += 1
        elif tok in ("--limit", "-n"):
            if i + 1 >= n:
                return None
            try:
                limit = int(rest[i + 1])
            except ValueError:
                return None
            i += 2
        elif tok.startswith("--limit="):
            try:
                limit = int(tok.split("=", 1)[1])
            except ValueError:
                return None
            i += 1
        elif tok == "--verify" or tok.startswith("-"):
            return None
        elif topic is None:
            topic = tok
            i += 1
        else:
            return None

    if not json_output or not topic or not topic.strip():
        return None
    q_raw = topic.strip()
    if not q_raw.isascii():
        return None

    db_path = _fast_gamedata_db_path()
    if not os.path.isfile(db_path):
        return None

    import json
    import sqlite3

    compact_mode = compact
    low_raw = q_raw.lower()
    expanded_topic = _TOPIC_ABBREVIATIONS.get(low_raw, q_raw)
    and_expr = _fast_sanitize_fts5_query(expanded_topic, operator="AND")
    or_expr = _fast_sanitize_fts5_query(expanded_topic, operator="OR")

    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error:
        return None

    try:
        # Exact gem, passive, unique or granted-skill topics need the full entity ranking.
        entity_sql = (
            "SELECT 1 FROM gems WHERE lower(name) = ?1 UNION ALL "
            "SELECT 1 FROM passive_nodes WHERE lower(name) = ?1 "
            "AND (is_keystone = 1 OR is_notable = 1) UNION ALL "
            "SELECT 1 FROM uniques WHERE lower(name) = ?1 UNION ALL "
            "SELECT 1 FROM granted_skills WHERE lower(name) = ?1 LIMIT 1"
        )
        if conn.execute(entity_sql, (low_raw,)).fetchone():
            return None
        all_facts = conn.execute("SELECT * FROM mechanics_facts").fetchall()
        from poe2brain.knowledge.mechanics_overlay import overlay_fact_rows

        all_facts = [*all_facts, *overlay_fact_rows(str(r["slug"]) for r in all_facts)]
        tokens = [
            t.lower()
            for t in _fast_extract_query_tokens(expanded_topic)
            if t.lower() not in _FTS_STOPWORDS
        ]
        if not tokens:
            tokens = [t.lower() for t in _fast_extract_query_tokens(expanded_topic)]

        expanded_tokens: list[set[str]] = []
        for tok in tokens:
            alts = {tok}
            if tok in _SPELLING_SYNONYMS:
                alts.add(_SPELLING_SYNONYMS[tok])
            if len(tok) >= 5:
                alts.add(tok[:5])
            expanded_tokens.append(alts)

        fact_scores: dict[str, float] = {}
        exact_tag_slugs: set[str] = set()
        for row in all_facts:
            slug = str(row["slug"])
            title = str(row["title"]).lower()
            tags = [str(x).lower() for x in json.loads(row["tags_json"])]
            row_keys = set(row.keys())
            prior_0_5 = str(row["prior_rule_0_5"] or "") if "prior_rule_0_5" in row_keys else ""
            header_hay = f"{slug} {title} {' '.join(tags)}".lower()
            body_hay = f"{row['poe2_live_rule']} {row['poe1_or_stale_trap']} {prior_0_5}".lower()
            hay = f"{header_hay} {body_hay}"
            pts = 0.0
            if slug == low_raw.replace(" ", "_"):
                pts += 70.0
            if low_raw in tags:
                exact_tag_slugs.add(slug)
                pts += 120.0
            elif low_raw in title:
                pts += 25.0
            header_groups = sum(1 for grp in expanded_tokens if any(a in header_hay for a in grp))
            matched_groups = sum(1 for grp in expanded_tokens if any(a in hay for a in grp))
            if expanded_tokens and header_groups == len(expanded_tokens):
                pts += 32.0 + header_groups * 6.0
            elif header_groups > 0:
                pts += header_groups * 14.0
            if expanded_tokens and matched_groups == len(expanded_tokens):
                pts += 12.0 + matched_groups * 2.0
            elif matched_groups > 0:
                pts += matched_groups * 3.0
            if pts > 0:
                fact_scores[slug] = pts

        for expr, weight in ((and_expr, 18.0), (or_expr, 6.0)):
            if not expr:
                continue
            fts_rows = conn.execute(
                """
                SELECT doc_id, bm25(knowledge_fts, 0.0, 0.0, 10.0, 2.5, 1.5) AS rscore
                FROM knowledge_fts
                WHERE knowledge_fts MATCH ? AND doc_type = 'mechanic_fact'
                ORDER BY rscore ASC
                LIMIT ?
                """,
                (expr, max(limit * 2, 10)),
            ).fetchall()
            for r in fts_rows:
                slug = str(r["doc_id"])
                add_pts = max(1.0, -float(r["rscore"])) + weight
                fact_scores[slug] = fact_scores.get(slug, 0.0) + add_pts

        sorted_fact_slugs = sorted(
            fact_scores,
            key=lambda s: (
                s != low_raw.replace(" ", "_"),
                s not in exact_tag_slugs,
                -fact_scores[s],
            ),
        )
        if len(sorted_fact_slugs) > 1:
            top_score = fact_scores[sorted_fact_slugs[0]]
            if top_score >= 65.0:
                cutoff = top_score * (0.65 if sorted_fact_slugs[0] in exact_tag_slugs else 0.50)
                pruned = [s for s in sorted_fact_slugs if fact_scores[s] >= cutoff]
                sorted_fact_slugs = pruned or sorted_fact_slugs[:1]
        ranked_slugs = sorted_fact_slugs[:limit]
        fact_by_slug = {str(r["slug"]): r for r in all_facts}

        facts: list[dict[str, Any]] = []
        trap_warnings: list[str] = []
        for slug in ranked_slugs:
            r = fact_by_slug[slug]
            r_keys = set(r.keys())
            poe1_trap = str(r["poe1_or_stale_trap"])
            facts.append(
                {
                    "slug": slug,
                    "title": str(r["title"]),
                    "category": str(r["category"]),
                    "poe1_trap": poe1_trap,
                    "poe2_live_rule": str(r["poe2_live_rule"]),
                    "formula_expr": r["formula_expr"],
                    "source_ref": str(r["source_ref"]),
                    "patch_verified": str(r["patch_verified"]),
                    "changed_in_patch": (
                        r["changed_in_patch"] if "changed_in_patch" in r_keys else None
                    ),
                    "prior_rule_0_5": (
                        r["prior_rule_0_5"] if "prior_rule_0_5" in r_keys else None
                    ),
                    "pob2_calc_status": (
                        r["pob2_calc_status"] if "pob2_calc_status" in r_keys else None
                    ),
                    "preliminary": bool(r["preliminary"]) if "preliminary" in r_keys else False,
                }
            )
            if not compact_mode:
                trap_warnings.append(f"[{slug}] AVOID TRAP: {poe1_trap}")

        keywords: list[dict[str, Any]] = []
        if not compact_mode:
            kw_scores: dict[str, tuple[float, sqlite3.Row]] = {}
            exact_kw = conn.execute(
                "SELECT * FROM keywords WHERE lower(term) = ? OR lower(id) = ? LIMIT 4",
                (expanded_topic.lower(), expanded_topic.lower()),
            ).fetchall()
            for r in exact_kw:
                kw_scores[str(r["id"])] = (50.0, r)
            for expr, bonus in ((and_expr, 15.0), (or_expr, 4.0)):
                if not expr or len(kw_scores) >= limit:
                    continue
                kw_fts = conn.execute(
                    """
                    SELECT doc_id, bm25(knowledge_fts, 0.0, 0.0, 10.0, 2.0, 1.0) AS rscore
                    FROM knowledge_fts
                    WHERE knowledge_fts MATCH ? AND doc_type = 'keyword'
                    ORDER BY rscore ASC
                    LIMIT ?
                    """,
                    (expr, limit),
                ).fetchall()
                for hit in kw_fts:
                    kid = str(hit["doc_id"])
                    if kid in kw_scores:
                        continue
                    krow = conn.execute("SELECT * FROM keywords WHERE id = ?", (kid,)).fetchone()
                    if krow is not None:
                        kw_scores[kid] = (max(0.5, -float(hit["rscore"])) + bonus, krow)
            sorted_kws = sorted(kw_scores.values(), key=lambda x: -x[0])
            if len(sorted_kws) > 1 and sorted_kws[0][0] >= 25.0:
                kw_cutoff = sorted_kws[0][0] * 0.35
                sorted_kws = [item for item in sorted_kws if item[0] >= kw_cutoff] or sorted_kws[:1]
            sorted_kws = sorted_kws[: min(limit, 4)]
            keywords = [
                {
                    "id": str(kr["id"]),
                    "term": str(kr["term"]),
                    "category": str(kr["category"]),
                    "definition": _fast_truncate_text(str(kr["definition_clean"]), 360),
                }
                for _sc, kr in sorted_kws
            ]
    except (sqlite3.Error, ValueError):
        return None
    finally:
        conn.close()

    payload: dict[str, Any] = {
        "topic": q_raw,
        "patch": _fast_patch(),
        "entity": None,
        "facts": facts,
        "keywords": keywords,
        "trap_warnings": trap_warnings,
    }
    if not _emit_fast_json_raw(
        payload,
        compact=compact,
        full=full,
        fields_raw=fields_raw,
        json_out=json_out,
        max_bytes=max_bytes,
        include_runtime_notices=True,
    ):
        return None
    return 0


def _fast_wiki_companion(
    rest: list[str],
    *,
    compact: bool,
    full: bool,
    fields_raw: list[str],
    json_out: str | None,
    max_bytes: int | None,
) -> int | None:
    """Direct stdlib SQLite fast-path for `poe2 wiki companion ... --json`."""
    if _fast_preferred_lang() != "en":
        return None

    query: str | None = None
    tameable = False
    category: str | None = None
    max_spirit: int | None = None
    max_spirit_pct: float | None = None
    limit = 15
    json_output = False

    i = 0
    n = len(rest)
    while i < n:
        tok = rest[i]
        if tok == "--json":
            json_output = True
            i += 1
        elif tok == "--tameable":
            tameable = True
            i += 1
        elif tok in ("--category", "-c"):
            if i + 1 >= n:
                return None
            category = rest[i + 1]
            i += 2
        elif tok.startswith("--category="):
            category = tok.split("=", 1)[1]
            i += 1
        elif tok == "--max-spirit":
            if i + 1 >= n:
                return None
            try:
                max_spirit = int(rest[i + 1])
            except ValueError:
                return None
            i += 2
        elif tok.startswith("--max-spirit="):
            try:
                max_spirit = int(tok.split("=", 1)[1])
            except ValueError:
                return None
            i += 1
        elif tok == "--max-spirit-pct":
            if i + 1 >= n:
                return None
            try:
                max_spirit_pct = float(rest[i + 1])
            except ValueError:
                return None
            i += 2
        elif tok.startswith("--max-spirit-pct="):
            try:
                max_spirit_pct = float(tok.split("=", 1)[1])
            except ValueError:
                return None
            i += 1
        elif tok in ("--limit", "-n"):
            if i + 1 >= n:
                return None
            try:
                limit = int(rest[i + 1])
            except ValueError:
                return None
            i += 2
        elif tok.startswith("--limit="):
            try:
                limit = int(tok.split("=", 1)[1])
            except ValueError:
                return None
            i += 1
        elif tok.startswith("-"):
            return None
        elif query is None:
            query = tok
            i += 1
        else:
            return None

    if not json_output:
        return None
    clean_q = query.strip() if (query and query.strip()) else None
    if clean_q and _fast_has_cjk(clean_q):
        return None
    clean_cat = category.strip() if (category and category.strip()) else None

    db_path = _fast_gamedata_db_path()
    if not os.path.isfile(db_path):
        return None

    import json
    import sqlite3

    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error:
        return None

    def _row_to_comp(row: sqlite3.Row) -> dict[str, Any]:
        cat = str(row["monster_category"] or "")
        return {
            "id": str(row["id"]),
            "name": str(row["name"]),
            "monster_category": cat,
            "is_tameable_beast": cat.lower() == "beast",
            "spectre_spirit": (
                int(row["spectre_spirit"]) if row["spectre_spirit"] is not None else None
            ),
            "companion_spirit_pct": (
                float(row["companion_spirit_pct"])
                if row["companion_spirit_pct"] is not None
                else None
            ),
            "life_mult": float(row["life_mult"] or 1.0),
            "damage_mult": float(row["damage_mult"] or 1.0),
            "attack_time": float(row["attack_time"] or 1.5),
            "move_speed": int(row["move_speed"] or 0),
            "resists": json.loads(row["resists_json"]) if row["resists_json"] else {},
            "spawn_locations": (
                json.loads(row["spawn_locations_json"]) if row["spawn_locations_json"] else []
            ),
            "monster_tags": (
                json.loads(row["monster_tags_json"]) if row["monster_tags_json"] else []
            ),
            "skills": json.loads(row["skills_json"]) if row["skills_json"] else [],
            "source_ref": "PoB2 Data/Spectres.lua",
        }

    patch = _fast_patch()
    try:
        total_row = conn.execute("SELECT COUNT(*) AS c FROM spectres").fetchone()
        beasts_row = conn.execute(
            "SELECT COUNT(*) AS c FROM spectres WHERE lower(monster_category) = 'beast'"
        ).fetchone()
        total_catalog = int(total_row["c"]) if total_row is not None else 0
        total_beasts = int(beasts_row["c"]) if beasts_row is not None else 0

        if limit <= 0:
            payload: dict[str, Any] = {
                "patch": patch,
                "query": clean_q,
                "tameable_only": tameable,
                "category": clean_cat,
                "total_catalog": total_catalog,
                "total_tameable_beasts": total_beasts,
                "matched_count": 0,
                "count": 0,
                "companions": [],
                "tame_beast_rule": _DEFAULT_TAME_BEAST_RULE,
            }
            if not _emit_fast_json_raw(
                payload,
                compact=compact,
                full=full,
                fields_raw=fields_raw,
                json_out=json_out,
                max_bytes=max_bytes,
                include_runtime_notices=True,
            ):
                return None
            return 0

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
        rows = conn.execute(f"SELECT * FROM spectres {where_sql}", params).fetchall()

        scored: list[tuple[float, dict[str, Any]]] = []
        if clean_q:
            q_low = clean_q.lower()
            q_tokens = [
                t.lower()
                for t in _fast_extract_query_tokens(clean_q)
                if t.lower() not in _FTS_STOPWORDS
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
                comp = _row_to_comp(r)
                if comp["spawn_locations"]:
                    pts += 5.0
                pts += comp["damage_mult"] * 2.0 + comp["life_mult"]
                scored.append((pts, comp))
            scored.sort(
                key=lambda x: (
                    -x[0],
                    -(1 if x[1]["spawn_locations"] else 0),
                    x[1]["companion_spirit_pct"] or 999.0,
                    x[1]["name"],
                )
            )
        else:
            for r in rows:
                comp = _row_to_comp(r)
                has_spawn = 1.0 if comp["spawn_locations"] else 0.0
                score = has_spawn * 100.0 + comp["damage_mult"] * 10.0 + comp["life_mult"] * 4.0
                scored.append((score, comp))
            scored.sort(
                key=lambda x: (
                    -x[0],
                    x[1]["companion_spirit_pct"] or 999.0,
                    x[1]["spectre_spirit"] or 999,
                    x[1]["name"],
                )
            )

        matched_count = len(scored)
        top_companions = [comp for _sc, comp in scored[:limit]]

        tame_row = conn.execute(
            "SELECT description FROM gems "
            "WHERE lower(name) = 'tame beast' AND description IS NOT NULL LIMIT 1"
        ).fetchone()
        tame_rule = (
            str(tame_row["description"])
            if tame_row is not None and tame_row["description"]
            else _DEFAULT_TAME_BEAST_RULE
        )
    except (sqlite3.Error, ValueError):
        return None
    finally:
        conn.close()

    payload = {
        "patch": patch,
        "query": clean_q,
        "tameable_only": tameable,
        "category": clean_cat,
        "total_catalog": total_catalog,
        "total_tameable_beasts": total_beasts,
        "matched_count": matched_count,
        "count": len(top_companions),
        "companions": top_companions,
        "tame_beast_rule": tame_rule,
    }
    if not _emit_fast_json_raw(
        payload,
        compact=compact,
        full=full,
        fields_raw=fields_raw,
        json_out=json_out,
        max_bytes=max_bytes,
        include_runtime_notices=True,
    ):
        return None
    return 0

