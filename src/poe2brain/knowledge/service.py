# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from poe2brain.config import DEFAULT_LEAGUE
from poe2brain.i18n import resolve_community_alias
from poe2brain.i18n.resolver import translate_query
from poe2brain.knowledge.db import GamedataDB, GamedataHealth
from poe2brain.knowledge.inspectors import (
    AnointLookupResult as AnointLookupResult,
)
from poe2brain.knowledge.inspectors import (
    AscendancyInspectionWithDeltas as AscendancyInspectionWithDeltas,
)
from poe2brain.knowledge.inspectors import (
    AugmentSummary as AugmentSummary,
)
from poe2brain.knowledge.inspectors import (
    BaseItemInspection as BaseItemInspection,
)
from poe2brain.knowledge.inspectors import (
    BossCatalogReport as BossCatalogReport,
)
from poe2brain.knowledge.inspectors import (
    CatalystCatalogReport as CatalystCatalogReport,
)
from poe2brain.knowledge.inspectors import (
    CompanionSearchReport as CompanionSearchReport,
)
from poe2brain.knowledge.inspectors import (
    CompanionSummary as CompanionSummary,
)
from poe2brain.knowledge.inspectors import (
    GemInspection as GemInspection,
)
from poe2brain.knowledge.inspectors import (
    MilestoneReport as MilestoneReport,
)
from poe2brain.knowledge.inspectors import (
    QuestChecklistReport as QuestChecklistReport,
)
from poe2brain.knowledge.inspectors import (
    RuneforgeRecipeSummary as RuneforgeRecipeSummary,
)
from poe2brain.knowledge.inspectors import (
    TopAffixSummary as TopAffixSummary,
)
from poe2brain.knowledge.inspectors import (
    UniqueInspection as UniqueInspection,
)
from poe2brain.knowledge.inspectors import _gem_index
from poe2brain.knowledge.inspectors import (
    inspect_anoint as _inspect_anoint_fn,
)
from poe2brain.knowledge.inspectors import (
    inspect_ascendancy as _inspect_ascendancy_fn,
)
from poe2brain.knowledge.inspectors import (
    inspect_augment as _inspect_augment_fn,
)
from poe2brain.knowledge.inspectors import (
    inspect_base_item as _inspect_base_item_fn,
)
from poe2brain.knowledge.inspectors import (
    inspect_boss as _inspect_boss_fn,
)
from poe2brain.knowledge.inspectors import (
    inspect_catalysts as _inspect_catalysts_fn,
)
from poe2brain.knowledge.inspectors import (
    inspect_companion as _inspect_companion_fn,
)
from poe2brain.knowledge.inspectors import (
    inspect_gem as _inspect_gem_fn,
)
from poe2brain.knowledge.inspectors import (
    inspect_milestones as _inspect_milestones_fn,
)
from poe2brain.knowledge.inspectors import (
    inspect_quests as _inspect_quests_fn,
)
from poe2brain.knowledge.inspectors import (
    inspect_unique as _inspect_unique_fn,
)
from poe2brain.knowledge.inspectors import (
    merge_gem_rows as _merge_gem_rows_fn,
)
from poe2brain.knowledge.inspectors import (
    row_to_runeforge as _row_to_runeforge_fn,
)
from poe2brain.knowledge.inspectors import (
    search_runeforge as _search_runeforge_fn,
)
from poe2brain.knowledge.mechanics import (
    BASE_NOUN_SLUG_HINTS as BASE_NOUN_SLUG_HINTS,
)
from poe2brain.knowledge.mechanics import (
    CATEGORY_DOC_TYPE_ALIASES as CATEGORY_DOC_TYPE_ALIASES,
)
from poe2brain.knowledge.mechanics import (
    FTS_STOPWORDS as FTS_STOPWORDS,
)
from poe2brain.knowledge.mechanics import (
    GEM_GENERIC_TAGS as GEM_GENERIC_TAGS,
)
from poe2brain.knowledge.mechanics import (
    MECHANIC_HINT_TERMS as MECHANIC_HINT_TERMS,
)
from poe2brain.knowledge.mechanics import (
    PLUS_LEVEL_RE as PLUS_LEVEL_RE,
)
from poe2brain.knowledge.mechanics import (
    POB_UNIQUE_META_PREFIXES as POB_UNIQUE_META_PREFIXES,
)
from poe2brain.knowledge.mechanics import (
    POE1_BASE_TRAP_MAP as POE1_BASE_TRAP_MAP,
)
from poe2brain.knowledge.mechanics import (
    POSSESSIVE_RE as POSSESSIVE_RE,
)
from poe2brain.knowledge.mechanics import (
    ROMAN_SUFFIX_RE as ROMAN_SUFFIX_RE,
)
from poe2brain.knowledge.mechanics import (
    SPELLING_SYNONYMS as SPELLING_SYNONYMS,
)
from poe2brain.knowledge.mechanics import (
    STALE_BASE_PREFIX_RE as STALE_BASE_PREFIX_RE,
)
from poe2brain.knowledge.mechanics import (
    TOKEN_RE as TOKEN_RE,
)
from poe2brain.knowledge.mechanics import (
    TOPIC_ABBREVIATIONS as TOPIC_ABBREVIATIONS,
)
from poe2brain.knowledge.mechanics import (
    KeywordEntry as KeywordEntry,
)
from poe2brain.knowledge.mechanics import (
    MechanicExplanation as MechanicExplanation,
)
from poe2brain.knowledge.mechanics import (
    MechanicVerificationItem as MechanicVerificationItem,
)
from poe2brain.knowledge.mechanics import (
    MechanicVerificationReport as MechanicVerificationReport,
)
from poe2brain.knowledge.mechanics import (
    _clean_unique_lines as _clean_unique_lines,
)
from poe2brain.knowledge.mechanics import (
    _truncate_text as _truncate_text,
)
from poe2brain.knowledge.mechanics import (
    explain_mechanic as _explain_mechanic_fn,
)
from poe2brain.knowledge.mechanics import (
    extract_query_tokens as extract_query_tokens,
)
from poe2brain.knowledge.mechanics import (
    resolve_category_filter as _resolve_category_filter_fn,
)
from poe2brain.knowledge.mechanics import (
    sanitize_fts5_query as sanitize_fts5_query,
)
from poe2brain.knowledge.mechanics import (
    touches_mechanics as _touches_mechanics_fn,
)
from poe2brain.knowledge.mechanics import (
    verify_mechanics as _verify_mechanics_fn,
)
from poe2brain.knowledge.mechanics_overlay import overlay_fact, overlay_fact_rows
from poe2brain.knowledge.meta import (
    AscendancyInspection,
    AscendancySummary,
    ClassSummary,
    MetaService,
)
from poe2brain.knowledge.patch_deltas import (
    Patch10Delta as Patch10Delta,
)
from poe2brain.knowledge.patch_deltas import (
    lookup_1_0_delta,
    lookup_1_0_delta_by_id,
    search_1_0_deltas,
)
from poe2brain.knowledge.zh_aliases import (
    contains_cjk,
    require_text_for_socket_query,
)
from poe2brain.models.knowledge import KnowledgeRecord

_PATCH_DELTA_CATEGORY_ALIASES: frozenset[str] = frozenset(
    {
        "patch_delta",
        "patch_deltas",
        "patch_1_0_delta",
        "patch_1_0_deltas",
        "delta",
        "deltas",
        "1.0",
        "1.0.0",
        "patch_notes",
    }
)


# GLOB can use the lower(name) expression indexes. Keep the original
# LIKE wildcards and treat GLOB's own metacharacters as literal input.
_PREFIX_GLOB = str.maketrans({"%": "*", "_": "?", "*": "[*]", "?": "[?]", "[": "[[]"})


class KnowledgeService:
    """PoE2 anti-hallucination game knowledge engine."""

    def __init__(
        self,
        db: GamedataDB | Path | str | None = None,
        *,
        meta_service: MetaService | None = None,
    ) -> None:
        if isinstance(db, GamedataDB):
            self.db = db
        else:
            self.db = GamedataDB(db)
        self._meta_service: MetaService | None = meta_service
        self._meta_unavailable: bool = False

    def _get_meta_service(self) -> MetaService | None:
        if self._meta_service is not None:
            return self._meta_service
        if self._meta_unavailable:
            return None
        try:
            svc = MetaService(db_path=self.db.db_path)
            svc._ensure_tree_loaded()
            self._meta_service = svc
            return svc
        except (FileNotFoundError, OSError, ValueError):
            self._meta_unavailable = True
            return None

    def list_classes(self) -> list[ClassSummary]:
        svc = self._get_meta_service()
        if svc is None:
            return []
        return svc.list_classes()

    def list_ascendancies(self, class_name: str | None = None) -> list[AscendancySummary]:
        svc = self._get_meta_service()
        if svc is None:
            return []
        return svc.list_ascendancies(class_name=class_name)

    def inspect_ascendancy(self, name_or_class: str) -> AscendancyInspection:
        return _inspect_ascendancy_fn(self._get_meta_service(), name_or_class, db=self.db)

    def health_check(self) -> GamedataHealth:
        return self.db.health_check()

    def _resolve_category_filter(self, category: str | None) -> tuple[str | None, str | None]:
        if category and category.strip().lower().replace("-", "_") in _PATCH_DELTA_CATEGORY_ALIASES:
            return ("patch_delta", None)
        return _resolve_category_filter_fn(category)

    def _touches_mechanics(self, query: str, tokens: list[str]) -> bool:
        return _touches_mechanics_fn(query, tokens)

    def search(
        self,
        query: str,
        category: str | None = None,
        limit: int = 12,
        *,
        include_unobtainable: bool = False,
    ) -> list[KnowledgeRecord]:
        if limit <= 0:
            return []
        require_text_for_socket_query(query, knowledge_lookup=True)
        orig_query = query.strip()
        doc_type_filter, subcat_filter = self._resolve_category_filter(category)
        if alias := resolve_community_alias(orig_query):
            matches = []
            for entity in alias["entities"]:
                kind, name = entity["kind"], entity["en"]
                if doc_type_filter and kind != doc_type_filter:
                    continue
                if kind == "gem":
                    row = self.db.query_one(
                        "SELECT id FROM gems WHERE name = ? AND is_live_poe2 = 1", (name,)
                    )
                    if row is None:
                        continue
                    name = row["id"]
                record = self._hydrate_record(kind, name, None)
                if record is None:
                    continue
                if subcat_filter and subcat_filter not in (record.category, entity["category"]):
                    continue
                self._attach_localized_names(record)
                self._attach_patch_1_0_delta(record)
                record.metadata.update(community_alias=orig_query, archetype_note=alias["note"])
                matches.append(record)
                if len(matches) == limit:
                    break
            return matches
        query = translate_query(self.db, orig_query, doc_type_filter)
        q_raw = query.strip()
        if not q_raw:
            return []

        has_cjk = bool(
            re.search(r"[\u3400-\u9fff]", q_raw) or re.search(r"[\u3400-\u9fff]", orig_query)
        )
        tokens = extract_query_tokens(q_raw)
        and_expr = sanitize_fts5_query(q_raw, operator="AND")
        or_expr = sanitize_fts5_query(q_raw, operator="OR")
        if not and_expr and not or_expr and not has_cjk:
            return []

        mech_query = self._touches_mechanics(q_raw, tokens)
        q_norm = POSSESSIVE_RE.sub("", q_raw.replace("\u2019", "'")).strip().lower()

        scored: dict[tuple[str, str], tuple[float, str, str]] = {}

        def _record_hit(doc_type: str, doc_id: str, title: str, cat: str, pts: float) -> None:
            if doc_type == "mechanics_fact":
                doc_type = "mechanic_fact"
            if doc_type_filter and doc_type != doc_type_filter:
                return
            if subcat_filter and cat.lower() != subcat_filter and doc_type != subcat_filter:
                return
            key = (doc_type, doc_id)
            prev = scored.get(key)
            if prev is None or pts > prev[0]:
                scored[key] = (pts, title, cat)

        if doc_type_filter not in ("runeforge_recipe", "ascendancy", "class"):
            where_parts = ["knowledge_fts MATCH ?"]
            base_params: list[Any] = []
            if doc_type_filter == "mechanic_fact":
                where_parts.append("doc_type IN ('mechanic_fact', 'mechanics_fact')")
            elif doc_type_filter:
                where_parts.append("doc_type = ?")
                base_params.append(doc_type_filter)
            if subcat_filter:
                where_parts.append("lower(category) = ?")
                base_params.append(subcat_filter)
            where_sql = " AND ".join(where_parts)
            fetch_cap = max(limit * 4, 32)

            if and_expr:
                rows_and = self.db.query_all(
                    f"""
                    SELECT doc_type, doc_id, title, category,
                           bm25(knowledge_fts, 0.0, 0.0, 10.0, 2.5, 1.0) AS rank_score
                    FROM knowledge_fts
                    WHERE {where_sql}
                    ORDER BY rank_score ASC
                    LIMIT ?
                    """,
                    [and_expr, *base_params, fetch_cap],
                )
                for row in rows_and:
                    pts = max(0.5, -float(row["rank_score"])) + 12.0
                    _record_hit(
                        str(row["doc_type"]),
                        str(row["doc_id"]),
                        str(row["title"]),
                        str(row["category"]),
                        pts,
                    )

            if (
                or_expr
                and or_expr != and_expr
                and doc_type_filter not in ("passive_node", "passive")
                and (len(scored) < limit or len(tokens) >= 2)
            ):
                rows_or = self.db.query_all(
                    f"""
                    SELECT doc_type, doc_id, title, category,
                           bm25(knowledge_fts, 0.0, 0.0, 10.0, 2.5, 1.0) AS rank_score
                    FROM knowledge_fts
                    WHERE {where_sql}
                    ORDER BY rank_score ASC
                    LIMIT ?
                    """,
                    [or_expr, *base_params, fetch_cap],
                )
                for row in rows_or:
                    pts = max(0.2, -float(row["rank_score"]) * 0.65)
                    _record_hit(
                        str(row["doc_type"]),
                        str(row["doc_id"]),
                        str(row["title"]),
                        str(row["category"]),
                        pts,
                    )

        if contains_cjk(orig_query):
            from poe2brain.i18n.resolver import _convert_chinese_script

            cjk_variants: list[str] = [orig_query]
            for direction in ("t2s", "s2t"):
                conv = _convert_chinese_script(orig_query, direction)
                if conv and conv not in cjk_variants:
                    cjk_variants.append(conv)
            for cjk_q in cjk_variants:
                if len(cjk_q) >= 3:
                    tri_safe = cjk_q.replace('"', "")
                    tri_rows = self.db.query_all(
                        """
                        SELECT doc_type, doc_id, title, category
                        FROM knowledge_cjk_fts
                        WHERE knowledge_cjk_fts MATCH ?
                        LIMIT ?
                        """,
                        (f'"{tri_safe}"', max(limit * 2, 16)),
                    )
                    for tr in tri_rows:
                        _record_hit(
                            str(tr["doc_type"]),
                            str(tr["doc_id"]),
                            str(tr["title"]),
                            str(tr["category"]),
                            32.0,
                        )
                if doc_type_filter in (None, "passive") and len(cjk_q) >= 2:
                    p_rows = self.db.query_all(
                        """
                        SELECT DISTINCT en_name
                        FROM entity_names
                        WHERE category = 'passive' AND (zh_name = ? OR zh_name LIKE ?)
                        LIMIT 12
                        """,
                        (cjk_q, f"%{cjk_q}%"),
                    )
                    for pr in p_rows:
                        en_name = str(pr["en_name"])
                        _record_hit("passive", en_name, en_name, "passive", 34.0)

        name_prefix = q_norm.translate(_PREFIX_GLOB) + "*"
        if doc_type_filter in (None, "passive") and len(q_norm) >= 3:
            # Category alone matches thousands of names. Prefer the name index
            # and retain the covering index's original order before LIMIT.
            p_en_rows = self.db.query_all(
                """
                SELECT DISTINCT en_name
                FROM entity_names
                WHERE likely(category = 'passive') AND lower(en_name) GLOB ?
                ORDER BY en_name LIMIT 12
                """,
                (name_prefix,),
            )
            for pr in p_en_rows:
                en_name = str(pr["en_name"])
                pts = 44.0 if en_name.lower() == q_norm else 24.0
                _record_hit("passive", en_name, en_name, "passive", pts)

        # Direct exact/prefix name boost across tables + runeforge_recipes & non-FTS legacy levers
        if len(q_norm) >= 2:
            # SQLite LIKE already folds ASCII case and includes exact matches.
            # Avoid two lower() calls per row on the unindexed name columns.
            like_prefix = f"{q_norm}%"
            like_sub = f"%{q_norm}%"
            exact_queries: list[tuple[str, str, tuple[Any, ...]]] = [
                (
                    "mechanic_fact",
                    "SELECT slug AS id, title, category FROM mechanics_facts "
                    "WHERE lower(slug) = ? OR lower(title) LIKE ?",
                    (q_norm.replace(" ", "_"), like_sub),
                ),
                (
                    "keyword",
                    "SELECT id, term AS title, category FROM keywords WHERE term LIKE ? LIMIT 12",
                    (like_prefix,),
                ),
                (
                    "gem",
                    "SELECT id, name AS title, gem_kind AS category FROM gems "
                    + ("" if include_unobtainable else "WHERE is_live_poe2 = 1 AND ")
                    + ("WHERE " if include_unobtainable else "")
                    + "name LIKE ? LIMIT 12",
                    (like_prefix,),
                ),
                (
                    "unique",
                    "SELECT id, name AS title, slot_category AS category FROM uniques "
                    "WHERE name LIKE ? LIMIT 12",
                    (like_prefix,),
                ),
                (
                    "base_item",
                    "SELECT id, name AS title, item_class AS category FROM base_items "
                    "WHERE is_live_poe2 = 1 AND name LIKE ? LIMIT 12",
                    (like_prefix,),
                ),
                (
                    "augment",
                    "SELECT id, name AS title, augment_type AS category FROM augments "
                    "WHERE name LIKE ? LIMIT 12",
                    (like_prefix,),
                ),
                (
                    "crafting_lever",
                    "SELECT lever_id AS id, name AS title, category FROM crafting_levers "
                    "WHERE name LIKE ? LIMIT 12",
                    (like_sub,),
                ),
                (
                    "spectre",
                    "SELECT id, name AS title, monster_category AS category FROM spectres "
                    "WHERE name LIKE ? LIMIT 12",
                    (like_sub,),
                ),
                (
                    "quest_reward",
                    "SELECT quest_key AS id, (act_label || ': ' || area) AS title, "
                    "'campaign' AS category FROM quest_rewards "
                    "WHERE lower(area) LIKE ? OR lower(source) LIKE ? OR lower(stat_text) LIKE ? "
                    "LIMIT 12",
                    (like_sub, like_sub, like_sub),
                ),
                (
                    "passive_node",
                    "SELECT node_id AS id, name AS title, "
                    "CASE WHEN is_ascendancy = 1 THEN 'ascendancy' ELSE node_type END AS category "
                    "FROM passive_nodes "
                    "WHERE node_type NOT IN ('ascendancy_start', 'class_start') "
                    "AND (is_keystone = 1 OR is_notable = 1 OR is_ascendancy = 1 "
                    "OR node_type IN ('multiple_choice_option', 'ascendancy_override')) "
                    "AND lower(name) GLOB ? ORDER BY rowid LIMIT 12",
                    (name_prefix,),
                ),
            ]
            for dtype, sql, params in exact_queries:
                if doc_type_filter and doc_type_filter != dtype:
                    continue
                for r in self.db.query_all(sql, params):
                    t_str = str(r["title"])
                    t_low = POSSESSIVE_RE.sub("", t_str).lower()
                    if t_low == q_norm:
                        bonus = 45.0
                    elif t_low.startswith(q_norm):
                        bonus = 26.0
                    else:
                        bonus = 15.0
                    key = (dtype, str(r["id"]))
                    existing = scored.get(key)
                    base_pts = existing[0] if existing else 8.0
                    _record_hit(dtype, str(r["id"]), t_str, str(r["category"]), base_pts + bonus)
            if doc_type_filter in (None, "mechanic_fact"):
                # Supplemental facts not yet in SQLite; database rows stay authoritative.
                db_slugs = (
                    str(r["slug"]) for r in self.db.query_all("SELECT slug FROM mechanics_facts")
                )
                for fact in overlay_fact_rows(db_slugs):
                    slug, title = str(fact["slug"]), str(fact["title"])
                    tags = [str(t).lower() for t in json.loads(str(fact["tags_json"]))]
                    if q_norm in (slug, slug.replace("_", " ")) or q_norm in tags:
                        bonus = 45.0
                    elif q_norm in title.lower() or any(q_norm in t for t in tags):
                        bonus = 26.0
                    else:
                        continue
                    _record_hit("mechanic_fact", slug, title, str(fact["category"]), 8.0 + bonus)

            if include_unobtainable and doc_type_filter in (None, "gem"):
                gem_probes = self._gem_literal_probes(q_raw)
                for probe in gem_probes:
                    for r in self.db.query_all(
                        """
                        SELECT id, name AS title, gem_kind AS category
                        FROM gems
                        WHERE is_live_poe2 = 0
                          AND lower(name) NOT IN (
                              SELECT lower(name) FROM gems WHERE is_live_poe2 = 1
                          )
                          AND (
                              lower(name) LIKE ?
                              OR replace(replace(lower(name), '''s ', ' '), ''' ', ' ') LIKE ?
                          )
                        LIMIT 12
                        """,
                        (f"%{probe}%", f"%{probe}%"),
                    ):
                        t_str = str(r["title"])
                        t_lit = t_str.replace("\u2019", "'").lower()
                        t_low = POSSESSIVE_RE.sub("", t_lit)
                        bonus = (
                            45.0
                            if (t_lit == probe or t_low == probe)
                            else (
                                26.0
                                if (t_lit.startswith(probe) or t_low.startswith(probe))
                                else 15.0
                            )
                        )
                        _record_hit("gem", str(r["id"]), t_str, str(r["category"]), 8.0 + bonus)

        if doc_type_filter in (None, "runeforge_recipe"):
            rf_noise = {"alloy", "remnant", "recipe"}
            rf_terms = [
                t.lower()
                for t in tokens
                if t.lower() not in FTS_STOPWORDS and t.lower() not in rf_noise
            ]
            if (
                doc_type_filter == "runeforge_recipe"
                or any(
                    w in q_norm
                    for w in ("runeforge", "runemaster", "verisium", "remnant", "kalguur")
                )
                or rf_terms
            ):
                probe = rf_terms[0] if rf_terms else q_norm
                if len(probe) >= 3:
                    rf_rows = self.db.query_all(
                        """
                        SELECT recipe_id, output_item, category, inputs_json
                        FROM runeforge_recipes
                        WHERE lower(output_item) LIKE ? OR lower(inputs_json) LIKE ?
                        LIMIT 16
                        """,
                        (f"%{probe}%", f"%{probe}%"),
                    )
                    for r in rf_rows:
                        hay = f"{r['output_item']} {r['inputs_json']}".lower()
                        if rf_terms and not all(t in hay for t in rf_terms[:3]):
                            continue
                        out_low = str(r["output_item"]).lower()
                        pts = 32.0 if out_low == q_norm else (20.0 if q_norm in out_low else 11.0)
                        _record_hit(
                            "runeforge_recipe",
                            str(r["recipe_id"]),
                            str(r["output_item"]),
                            str(r["category"]),
                            pts,
                        )

        # Include explicit +N level modifier tier lookups when query contains "+<N>"
        plus_match = PLUS_LEVEL_RE.search(q_raw)
        if plus_match and doc_type_filter is None and subcat_filter in (None, "crafting"):
            plus_num = plus_match.group(1)
            extra_terms = [
                t.lower() for t in tokens if t != plus_num and t.lower() not in FTS_STOPWORDS
            ]
            mt_rows = self.db.query_all(
                """
                SELECT row_id, base_group_slug, mod_type, affix_side, display_tier,
                       required_level, weight, stat_text
                FROM mod_tiers
                WHERE source_pool = 'normal'
                  AND (display_tier = 1 OR stat_text LIKE '%to Level of all%')
                  AND stat_text LIKE ?
                ORDER BY required_level DESC, display_tier ASC, weight ASC
                LIMIT 60
                """,
                (f"%+{plus_num}%",),
            )
            seen_stat: set[str] = set()
            for r in mt_rows:
                st = str(r["stat_text"])
                hay = f"{st} {r['base_group_slug']} {r['mod_type']}".lower()
                if extra_terms and not all(t in hay for t in extra_terms):
                    continue
                dedup_key = f"{r['base_group_slug']}:{st}"
                if dedup_key in seen_stat:
                    continue
                seen_stat.add(dedup_key)
                _record_hit(
                    "mod_tier",
                    str(r["row_id"]),
                    f"{st} ({r['base_group_slug']})",
                    "crafting",
                    28.0,
                )
                if len(seen_stat) >= 4:
                    break

        if doc_type_filter in (None, "ascendancy", "class"):
            meta_svc = self._get_meta_service()
            if meta_svc is not None:
                search_terms = [
                    t.lower() for t in tokens if t.lower() not in FTS_STOPWORDS and len(t) >= 2
                ]
                alias_asc = meta_svc.match_ascendancy(q_raw)

                if doc_type_filter in (None, "class"):
                    for cls_obj in meta_svc.list_classes():
                        c_low = cls_obj.name.lower()
                        if c_low == q_norm:
                            _record_hit("class", cls_obj.name, cls_obj.name, "class", 55.0)
                        elif len(q_norm) >= 3 and c_low.startswith(q_norm):
                            _record_hit("class", cls_obj.name, cls_obj.name, "class", 28.0)

                if doc_type_filter in (None, "ascendancy"):
                    for asc_name, detail in meta_svc._asc_details_by_name.items():
                        a_low = POSSESSIVE_RE.sub("", asc_name).lower()
                        cls_low = detail.class_name.lower()
                        pts_asc = 0.0
                        if asc_name == alias_asc:
                            pts_asc = 62.0
                        elif len(q_norm) >= 3 and a_low.startswith(q_norm):
                            pts_asc = 38.0
                        elif cls_low == q_norm:
                            pts_asc = 26.0
                        elif search_terms:
                            notable_lows = [
                                POSSESSIVE_RE.sub("", n.name).lower() for n in detail.notables
                            ]
                            if any(nl == q_norm for nl in notable_lows):
                                pts_asc = 46.0
                            else:
                                hay = (
                                    f"{a_low} {cls_low} {' '.join(notable_lows)} "
                                    f"{detail.archetype_summary.lower()}"
                                )
                                if all(st in hay for st in search_terms):
                                    has_name_hit = any(st in a_low for st in search_terms)
                                    pts_asc = 30.0 if has_name_hit else 19.0
                        if pts_asc > 0.0:
                            _record_hit(
                                "ascendancy",
                                detail.name,
                                detail.name,
                                detail.class_name,
                                pts_asc,
                            )

        if doc_type_filter in (None, "patch_delta"):
            delta_limit = limit if doc_type_filter == "patch_delta" else min(limit, 5)
            delta_hits = search_1_0_deltas(q_raw, limit=delta_limit, db=self.db)
            if not delta_hits and orig_query and orig_query != q_raw:
                delta_hits = search_1_0_deltas(orig_query, limit=delta_limit, db=self.db)
            for idx, delta in enumerate(delta_hits):
                if doc_type_filter == "patch_delta":
                    pts_d = max(10.0, 60.0 - idx * 2.0)
                else:
                    d_name_low = POSSESSIVE_RE.sub("", delta.name.replace("\u2019", "'")).lower()
                    d_old_low = (
                        POSSESSIVE_RE.sub("", delta.renamed_from.replace("\u2019", "'")).lower()
                        if delta.renamed_from
                        else ""
                    )
                    d_aliases_low = {a.lower() for a in delta.aliases}
                    exact_new = d_name_low == q_norm or orig_query.lower() in d_aliases_low
                    exact_old = d_old_low == q_norm
                    if exact_new and (
                        delta.pob2_0_5_status == "missing_in_0_5" or delta.change_type == "renamed"
                    ):
                        pts_d = 52.0
                    elif exact_new or exact_old:
                        pts_d = 22.0
                    elif d_name_low.startswith(q_norm) or (
                        d_old_low and d_old_low.startswith(q_norm)
                    ):
                        pts_d = 12.0
                    else:
                        pts_d = max(3.0, 8.0 - idx)
                _record_hit("patch_delta", delta.id, delta.name, delta.entity_type, pts_d)

        # Apply exact/prefix adjustments and mechanics_facts anti-hallucination boost
        final_candidates: list[tuple[float, str, str]] = []
        seen_titles_by_type: set[tuple[str, str]] = set()
        for (dtype, did), (pts, title, _cat) in scored.items():
            t_clean = POSSESSIVE_RE.sub("", title.replace("\u2019", "'")).lower()
            if t_clean == q_norm or (
                dtype == "ascendancy" and t_clean == q_norm.removeprefix("the ")
            ):
                pts += 30.0
            elif q_norm and t_clean.startswith(q_norm):
                pts += 12.0

            if dtype == "mechanic_fact":
                pts += 16.0 if mech_query else 7.0

            final_candidates.append((pts, dtype, did))

        final_candidates.sort(key=lambda x: (-x[0], x[1], x[2]))

        records: list[KnowledgeRecord] = []
        seen_passive_node_titles: set[str] = set()
        for pts, dtype, did in final_candidates:
            rec = self._hydrate_record(
                dtype,
                did,
                round(pts, 3),
                include_unobtainable=include_unobtainable,
            )
            if rec is None:
                continue
            t_low = rec.title.lower()
            if rec.kind == "passive" and t_low in seen_passive_node_titles:
                continue
            dedup = (rec.kind, t_low)
            if rec.kind in ("gem", "base_item", "passive") and dedup in seen_titles_by_type:
                continue
            self._attach_localized_names(rec)
            self._attach_patch_1_0_delta(rec)
            seen_titles_by_type.add(dedup)
            if rec.kind == "passive_node":
                seen_passive_node_titles.add(t_low)
            records.append(rec)
            if len(records) >= limit:
                break

        return records

    @staticmethod
    def _gem_literal_probes(q_raw: str) -> tuple[str, ...]:
        """Build literal & depossessed gem probes without trailing 'Support' suffix."""
        literal = q_raw.replace("\u2019", "'").strip().lower()
        lit_stripped = re.sub(r"\s+support$", "", literal, flags=re.IGNORECASE).strip()
        depossessed = POSSESSIVE_RE.sub("", lit_stripped).strip()
        probes: list[str] = []
        for cand in (lit_stripped, depossessed):
            if len(cand) >= 2 and cand not in probes:
                probes.append(cand)
        return tuple(probes)

    def find_filtered_unobtainable_gems(
        self,
        query: str,
        *,
        category: str | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """Return matching 1.0-removed / unobtainable gems filtered out of default search."""
        doc_type_filter, subcat_filter = self._resolve_category_filter(category)
        if doc_type_filter not in (None, "gem"):
            return []
        orig_query = query.strip()
        if not orig_query:
            return []
        q_raw = translate_query(self.db, orig_query, "gem").strip()
        probes = self._gem_literal_probes(q_raw)
        if not probes:
            return []
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        for probe in probes:
            rows = self.db.query_all(
                """
                SELECT id, name, gem_kind, support_tier
                FROM gems
                WHERE is_live_poe2 = 0
                  AND lower(name) NOT IN (SELECT lower(name) FROM gems WHERE is_live_poe2 = 1)
                  AND (
                      lower(name) = ?
                      OR lower(name) LIKE ?
                      OR replace(replace(lower(name), '''s ', ' '), ''' ', ' ') LIKE ?
                  )
                ORDER BY CASE
                    WHEN lower(name) = ? THEN 0
                    WHEN lower(name) LIKE ? THEN 1
                    ELSE 2
                END,
                length(name), name
                LIMIT ?
                """,
                (probe, f"%{probe}%", f"%{probe}%", probe, f"{probe}%", limit * 2),
            )
            for r in rows:
                nm = str(r["name"])
                if subcat_filter and str(r["gem_kind"]).lower() != subcat_filter:
                    continue
                key = nm.casefold()
                if key in seen:
                    continue
                seen.add(key)
                out.append(
                    {
                        "id": str(r["id"]),
                        "name": nm,
                        "gem_kind": str(r["gem_kind"]),
                        "obtainable": False,
                        "reason": "[1.0已移除/不可获取]",
                    }
                )
                if len(out) >= limit:
                    return out
        return out

    def _lookup_locales(self, en_name: str, categories: tuple[str, ...]) -> dict[str, str]:
        placeholders = ",".join("?" for _ in categories)
        rows = self.db.query_all(
            f"""
            SELECT locale, n.zh_name
            FROM entity_names n
            LEFT JOIN zh_build_names b USING (category, en_name)
            WHERE n.en_name = ? AND n.category IN ({placeholders}) AND locale IN ('zh-CN', 'zh-TW')
            ORDER BY (locale = 'zh-CN' AND n.zh_name = b.zh_name) DESC, n.rowid
            """,
            (en_name, *categories),
        )
        locales: dict[str, str] = {}
        for r in rows:
            loc = str(r["locale"])
            if loc not in locales and r["zh_name"]:
                locales[loc] = str(r["zh_name"])
        return locales

    def _attach_localized_names(self, rec: KnowledgeRecord) -> None:
        if "locales" in rec.metadata:
            return
        cat_map: dict[str, tuple[str, ...]] = {
            "gem": ("skill",),
            "granted_skill": ("skill",),
            "unique": ("unique",),
            "base_item": ("base_item",),
            "ascendancy": ("ascendancy",),
            "class": ("class",),
            "passive": ("passive",),
            "passive_node": ("passive",),
            "keyword": ("passive", "skill", "ascendancy", "unique"),
        }
        cats = cat_map.get(rec.kind)
        if not cats:
            return
        locales = self._lookup_locales(rec.title, cats)
        if locales:
            rec.metadata["locales"] = locales

    def _attach_patch_1_0_delta(self, rec: KnowledgeRecord) -> None:
        if rec.kind == "patch_delta" or "patch_1_0_delta" in rec.metadata:
            return
        kind_to_entity: dict[str, str] = {
            "gem": "gem",
            "unique": "unique",
            "base_item": "base_item",
            "augment": "augment",
            "ascendancy": "ascendancy",
            "passive": "keystone",
            "passive_node": "keystone",
        }
        et = kind_to_entity.get(rec.kind)
        if et is None:
            return
        delta = lookup_1_0_delta(rec.title, entity_type=et, db=self.db)
        if delta is not None:
            rec.metadata["patch_1_0_delta"] = {
                "id": delta.id,
                "patch": delta.patch,
                "change_type": delta.change_type,
                "renamed_from": delta.renamed_from,
                "summary": delta.summary,
                "pob2_0_5_status": delta.pob2_0_5_status,
                "source_url": delta.source_url,
            }

    def _hydrate_record(
        self,
        doc_type: str,
        doc_id: str,
        score: float | None,
        *,
        include_unobtainable: bool = False,
    ) -> KnowledgeRecord | None:
        if doc_type == "passive_node":
            row = self.db.query_one("SELECT * FROM passive_nodes WHERE node_id = ?", (doc_id,))
            if row is None:
                return None
            stats = json.loads(str(row["stats_json"] or "[]"))
            recipe = json.loads(str(row["recipe_json"] or "[]"))
            node_type = str(row["node_type"])
            cls_name = row["class_name"]
            asc_name = row["ascendancy_name"]
            owner_bits = [str(x) for x in (cls_name, asc_name) if x]
            owner_str = f" [{' / '.join(owner_bits)}]" if owner_bits else ""
            rec_str = f" | Anoint: {', '.join(recipe)}" if len(recipe) == 3 else ""
            stat_str = "; ".join(stats) if stats else "(no stat lines)"
            summary = _truncate_text(
                f"{node_type}{owner_str}: {stat_str}{rec_str}",
                340,
            )
            cat = "ascendancy" if row["is_ascendancy"] else node_type
            t_ver = str(row["tree_version"])
            t_src = str(row["tree_source"])
            return KnowledgeRecord(
                id=str(row["node_id"]),
                kind="passive_node",
                title=str(row["name"]),
                summary=summary,
                category=cat,
                score=score,
                source_ref=f"PassiveTree/{t_ver} ({t_src})",
                metadata={
                    "node_id": str(row["node_id"]),
                    "string_id": row["string_id"],
                    "node_type": node_type,
                    "is_keystone": bool(row["is_keystone"]),
                    "is_notable": bool(row["is_notable"]),
                    "is_ascendancy": bool(row["is_ascendancy"]),
                    "class_name": cls_name,
                    "ascendancy_name": asc_name,
                    "stats": stats,
                    "recipe": recipe,
                    "flavour_text": row["flavour_text"],
                    "tree_version": t_ver,
                    "tree_source": t_src,
                },
            )

        if doc_type == "passive":
            locales = self._lookup_locales(doc_id, ("passive",))
            if not locales:
                return None
            parts = [f"{loc}: {name}" for loc, name in sorted(locales.items())]
            return KnowledgeRecord(
                id=doc_id,
                kind="passive",
                title=doc_id,
                summary=f"Passive Tree Node — {' | '.join(parts)}",
                category="passive",
                score=score,
                source_ref="entity_names[passive]",
                metadata={"locales": locales},
            )

        if doc_type == "mechanic_fact":
            row = self.db.query_one(
                "SELECT * FROM mechanics_facts WHERE slug = ?", (doc_id,)
            ) or overlay_fact(doc_id)
            if row is None:
                return None
            formula = f" | Formula: {row['formula_expr']}" if row["formula_expr"] else ""
            summary = _truncate_text(
                f"LIVE PoE2: {row['poe2_live_rule']}{formula} | "
                f"AVOID TRAP: {row['poe1_or_stale_trap']}",
                380,
            )
            return KnowledgeRecord(
                id=str(row["slug"]),
                kind="mechanic_fact",
                title=str(row["title"]),
                summary=summary,
                category=str(row["category"]),
                patch=str(row["patch_verified"]),
                score=score,
                source_ref=str(row["source_ref"]),
                metadata={
                    "poe1_trap": str(row["poe1_or_stale_trap"]),
                    "formula_expr": row["formula_expr"],
                },
            )

        if doc_type == "keyword":
            row = self.db.query_one("SELECT * FROM keywords WHERE id = ?", (doc_id,))
            if row is None:
                return None
            return KnowledgeRecord(
                id=str(row["id"]),
                kind="keyword",
                title=str(row["term"]),
                summary=_truncate_text(str(row["definition_clean"]), 280),
                category=str(row["category"]),
                score=score,
                source_ref=f"GGG KeywordPopups[{row['id']}]",
            )

        if doc_type == "granted_skill":
            row = self.db.query_one(
                "SELECT skill_id, name, description FROM granted_skills WHERE name = ?", (doc_id,)
            )
            if row is None:
                return None
            return KnowledgeRecord(
                id=row["skill_id"],
                kind=doc_type,
                title=row["name"],
                summary=row["description"],
                source_ref="granted_skills",
            )

        if doc_type == "gem":
            row = self.db.query_one("SELECT * FROM gems WHERE id = ?", (doc_id,))
            if row is None:
                return None
            is_live = bool(row["is_live_poe2"])
            if not is_live and not include_unobtainable:
                return None
            # merge_gem_rows uses this same index for tags and recommendations.
            path = self.db.db_path
            by_name, *_ = _gem_index(path, path.stat().st_mtime_ns)
            name = row["name"]
            siblings = [r for r in by_name.get(name.casefold(), ()) if r["name"] == name]
            merged = self._merge_gem_rows(siblings or [row], obtainable=is_live)
            copy_note = (
                "max 1/char (Lineage)"
                if merged.max_copies_per_char == 1
                else "unlimited copies across skills (0.3+)"
                if merged.gem_kind == "support"
                else merged.gem_kind
            )
            tier_note = (
                f", Tier {merged.support_tier}"
                if merged.support_tier
                else (f", Uncut Tier {merged.uncut_gem_tier}" if merged.uncut_gem_tier else "")
            )
            tags_str = ", ".join(merged.tags[:6])
            unobt_prefix = "" if is_live else "[1.0已移除/不可获取] "
            return KnowledgeRecord(
                id=merged.id,
                kind="gem",
                title=merged.name,
                summary=(
                    f"{unobt_prefix}{merged.gem_kind}{tier_note} ({copy_note}) | "
                    f"tags: {tags_str or 'none'}"
                ),
                category=merged.gem_kind,
                score=score,
                metadata={
                    "gem_kind": merged.gem_kind,
                    "support_tier": merged.support_tier,
                    "uncut_gem_tier": merged.uncut_gem_tier,
                    "required_level": merged.required_level,
                    "max_copies_per_char": merged.max_copies_per_char,
                    "obtainable": is_live,
                },
            )

        if doc_type == "unique":
            row = self.db.query_one("SELECT * FROM uniques WHERE id = ?", (doc_id,))
            if row is None:
                return None
            exps, _ = _clean_unique_lines(json.loads(row["explicits_json"]))
            imps = json.loads(row["implicits_json"])
            summary = _truncate_text(
                f"{row['base_type']} ({row['slot_category']}): " + "; ".join([*imps, *exps[:4]]),
                280,
            )
            return KnowledgeRecord(
                id=str(row["id"]),
                kind="unique",
                title=str(row["name"]),
                summary=summary,
                category=str(row["slot_category"]),
                score=score,
                metadata={
                    "base_type": str(row["base_type"]),
                    "is_live_poe2": bool(row["is_live_poe2"]),
                },
            )

        if doc_type == "base_item":
            row = self.db.query_one(
                "SELECT * FROM base_items WHERE id = ? AND is_live_poe2 = 1",
                (doc_id,),
            )
            if row is None:
                return None
            imps = json.loads(row["implicits_json"])
            imp_str = f" | implicit: {'; '.join(imps)}" if imps else ""
            slug_part = f", slug={row['poe2db_slug']}" if row["poe2db_slug"] else ""
            return KnowledgeRecord(
                id=str(row["id"]),
                kind="base_item",
                title=str(row["name"]),
                summary=(f"{row['item_class']} (drop lvl {row['drop_level']}{slug_part}){imp_str}"),
                category=str(row["item_class"]),
                score=score,
                metadata={
                    "poe2db_slug": row["poe2db_slug"],
                    "drop_level": int(row["drop_level"]),
                },
            )

        if doc_type == "augment":
            row = self.db.query_one("SELECT * FROM augments WHERE id = ?", (doc_id,))
            if row is None:
                return None
            cols = set(row.keys())
            slots: dict[str, list[str]] = json.loads(row["slot_effects_json"])
            bonded: dict[str, list[str]] = json.loads(row["bonded_effects_json"])
            slot_preview = "; ".join(f"{k}: {', '.join(v)}" for k, v in list(slots.items())[:3])
            is_ancient = bool(row["is_ancient_augment"]) if "is_ancient_augment" in cols else False
            limit_id = str(row["limit_id"]) if ("limit_id" in cols and row["limit_id"]) else None
            ancient_note = " [Ancient Augment: Limit 1 global]" if is_ancient else ""
            bonded_note = " [+Shaman Bonded]" if bonded else ""
            bound_note = " [Socket-bound]" if row["is_socket_bound"] else ""
            return KnowledgeRecord(
                id=str(row["id"]),
                kind="augment",
                title=str(row["name"]),
                summary=_truncate_text(
                    f"{row['augment_type']} (lvl {row['required_level']})"
                    f"{ancient_note}{bound_note}{bonded_note}: {slot_preview}",
                    280,
                ),
                category=str(row["augment_type"]),
                score=score,
                metadata={
                    "is_socket_bound": bool(row["is_socket_bound"]),
                    "limit_count": row["limit_count"],
                    "limit_id": limit_id,
                    "is_ancient_augment": is_ancient,
                },
            )

        if doc_type == "crafting_lever":
            row = self.db.query_one(
                "SELECT * FROM crafting_levers WHERE lever_id = ?",
                (doc_id,),
            )
            if row is None:
                return None
            active = bool(row["is_active_drop_in_patch"])
            badge = "ACTIVE" if active else "REMOVED/LEGACY"
            floor_str = (
                f", min_mod_lvl={row['min_mod_level_floor']}"
                if row["min_mod_level_floor"] is not None
                else ""
            )
            max_str = (
                f", max_ilvl={row['max_item_level']}" if row["max_item_level"] is not None else ""
            )
            return KnowledgeRecord(
                id=str(row["lever_id"]),
                kind="crafting_lever",
                title=str(row["name"]),
                summary=_truncate_text(
                    f"[{badge}] {row['category']} ({row['applies_to_rarities']}"
                    f"{floor_str}{max_str}): {row['description']}",
                    280,
                ),
                category=str(row["category"]),
                score=score,
                metadata={
                    "is_active_drop_in_patch": active,
                    "min_mod_level_floor": row["min_mod_level_floor"],
                    "max_item_level": row["max_item_level"],
                },
            )

        if doc_type == "runeforge_recipe":
            row = self.db.query_one(
                "SELECT * FROM runeforge_recipes WHERE recipe_id = ?",
                (doc_id,),
            )
            if row is None:
                return None
            rf = self._row_to_runeforge(row)
            if rf.source_base:
                imp_part = (
                    f" -> implicits: {'; '.join(rf.result_implicits)}"
                    if rf.result_implicits
                    else ""
                )
                summary = f"Verisium Anvil: {rf.source_base} -> {rf.output_item}{imp_part}"
            else:
                summary = (
                    f"Kalguuran Remnant ({rf.output_item}): rune sequence {rf.rune_sequence_ids}"
                )
            return KnowledgeRecord(
                id=rf.recipe_id,
                kind="runeforge_recipe",
                title=rf.output_item,
                summary=_truncate_text(summary, 260),
                category=rf.category,
                score=score,
                metadata={"source_base": rf.source_base},
            )

        if doc_type == "mod_tier":
            row = self.db.query_one("SELECT * FROM mod_tiers WHERE row_id = ?", (doc_id,))
            if row is None:
                return None
            return KnowledgeRecord(
                id=str(row["row_id"]),
                kind="mod_tier",
                title=f"{row['stat_text']} ({row['base_group_slug']})",
                summary=(
                    f"Tier {row['display_tier']} {row['affix_side']} on {row['base_group_slug']} "
                    f"(req ilvl {row['required_level']}, weight {row['weight']}, "
                    f"family={row['family_id']})"
                ),
                category="crafting",
                score=score,
                metadata={
                    "base_group_slug": str(row["base_group_slug"]),
                    "display_tier": int(row["display_tier"]),
                    "required_level": int(row["required_level"]),
                    "weight": int(row["weight"]),
                },
            )

        if doc_type == "spectre":
            row = self.db.query_one("SELECT * FROM spectres WHERE id = ?", (doc_id,))
            if row is None:
                return None
            locs = json.loads(row["spawn_locations_json"])
            resists = json.loads(row["resists_json"])
            return KnowledgeRecord(
                id=str(row["id"]),
                kind="spectre",
                title=str(row["name"]),
                summary=(
                    f"{row['monster_category']} Spectre/Companion — Spectre Spirit: "
                    f"{row['spectre_spirit'] or 'N/A'}, Companion: "
                    f"{row['companion_spirit_pct'] or 'N/A'}% | Life {row['life_mult']}x, "
                    f"Dmg {row['damage_mult']}x | Spawns: {', '.join(locs[:3]) or 'Unknown'}"
                ),
                category=str(row["monster_category"]),
                score=score,
                source_ref="PoB2 Data/Spectres.lua",
                metadata={
                    "spectre_spirit": row["spectre_spirit"],
                    "companion_spirit_pct": row["companion_spirit_pct"],
                    "life_mult": float(row["life_mult"]),
                    "damage_mult": float(row["damage_mult"]),
                    "attack_time": float(row["attack_time"]),
                    "move_speed": int(row["move_speed"]),
                    "resists": resists,
                    "spawn_locations": locs,
                },
            )

        if doc_type == "quest_reward":
            row = self.db.query_one("SELECT * FROM quest_rewards WHERE quest_key = ?", (doc_id,))
            if row is None:
                return None
            opts = json.loads(row["options_json"])
            return KnowledgeRecord(
                id=str(row["quest_key"]),
                kind="quest_reward",
                title=f"{row['act_label']}: {row['area']} ({row['source']})",
                summary=(
                    f"Permanent Campaign Reward ({row['reward_kind']}, "
                    f"Area Lv {row['area_level']}): {row['stat_text']}"
                ),
                category="campaign",
                score=score,
                source_ref="PoB2 Data/QuestRewards.lua",
                metadata={
                    "act": int(row["act"]),
                    "area": str(row["area"]),
                    "area_level": int(row["area_level"]),
                    "source": str(row["source"]),
                    "reward_kind": str(row["reward_kind"]),
                    "options": opts,
                    "quest_points": int(row["quest_points"]),
                },
            )

        if doc_type == "ascendancy":
            meta_svc = self._get_meta_service()
            if meta_svc is None or doc_id not in meta_svc._asc_details_by_name:
                return None
            detail = meta_svc._asc_details_by_name[doc_id]
            notable_preview = ", ".join(detail.notable_names[:6])
            summary = _truncate_text(
                f"{detail.class_name} Ascendancy ({detail.notable_count} notables): "
                f"{detail.archetype_summary} | Notables: {notable_preview}",
                320,
            )
            return KnowledgeRecord(
                id=detail.internal_id or detail.name,
                kind="ascendancy",
                title=detail.name,
                summary=summary,
                category=detail.class_name,
                score=score,
                source_ref=f"PassiveTree/{meta_svc.tree_version} ({meta_svc.tree_source})",
                metadata={
                    "class_name": detail.class_name,
                    "notable_count": detail.notable_count,
                    "notable_names": detail.notable_names,
                    "granted_skills": detail.granted_skills,
                    "replaces_ascendancy": detail.replaces_ascendancy,
                },
            )

        if doc_type == "patch_delta":
            delta = lookup_1_0_delta_by_id(doc_id, db=self.db)
            if delta is None:
                return None
            summary = delta.summary
            # Mid-league summaries already identify the revision. The original change
            # type (e.g. added at launch) does not describe the subsequent fix.
            if not summary.startswith(f"{delta.patch}:"):
                rename_part = f" (renamed from {delta.renamed_from})" if delta.renamed_from else ""
                summary = f"[{delta.patch} {delta.change_type.upper()}{rename_part}] {summary}"
            return KnowledgeRecord(
                id=delta.id,
                kind="patch_delta",
                title=delta.name,
                summary=_truncate_text(summary, 320),
                category=delta.entity_type,
                patch=delta.patch,
                score=score,
                source_ref=f"{delta.source_url} ({delta.source_section})",
                metadata={
                    "entity_type": delta.entity_type,
                    "change_type": delta.change_type,
                    "renamed_from": delta.renamed_from,
                    "aliases": list(delta.aliases),
                    "details": list(delta.details),
                    "pob2_0_5_status": delta.pob2_0_5_status,
                    "source_section": delta.source_section,
                    "source_url": delta.source_url,
                },
            )

        if doc_type == "class":
            meta_svc = self._get_meta_service()
            if meta_svc is None or doc_id not in meta_svc._classes_by_name:
                return None
            cls_obj = meta_svc._classes_by_name[doc_id]
            asc_names = [a.name for a in cls_obj.ascendancies]
            summary = (
                f"Playable PoE2 Class "
                f"(Str {cls_obj.base_str} / Dex {cls_obj.base_dex} / Int {cls_obj.base_int}) — "
                f"{cls_obj.ascendancy_count} Ascendancies: {', '.join(asc_names)}"
            )
            return KnowledgeRecord(
                id=f"class:{cls_obj.name.lower()}",
                kind="class",
                title=cls_obj.name,
                summary=_truncate_text(summary, 280),
                category="class",
                score=score,
                source_ref=f"PassiveTree/{meta_svc.tree_version} ({meta_svc.tree_source})",
                metadata={
                    "class_id": cls_obj.class_id,
                    "ascendancies": asc_names,
                },
            )

        return None

    def explain_mechanic(
        self, topic: str, limit: int = 4, *, compact: bool = False
    ) -> MechanicExplanation:
        return _explain_mechanic_fn(self.db, topic, limit=limit, compact=compact)

    def verify_mechanics(
        self,
        topic: str | None = None,
        *,
        limit: int = 0,
        pob2_dir: Path | None = None,
    ) -> MechanicVerificationReport:
        return _verify_mechanics_fn(self.db, topic=topic, limit=limit, pob2_dir=pob2_dir)

    def inspect_companion(
        self,
        query: str | None = None,
        *,
        tameable: bool = False,
        category: str | None = None,
        max_spirit: int | None = None,
        max_spirit_pct: float | None = None,
        limit: int = 15,
    ) -> CompanionSearchReport:
        return _inspect_companion_fn(
            self.db,
            query,
            tameable=tameable,
            category=category,
            max_spirit=max_spirit,
            max_spirit_pct=max_spirit_pct,
            limit=limit,
        )

    def _merge_gem_rows(
        self,
        rows: list[sqlite3.Row],
        *,
        resolved_from: str | None = None,
        obtainable: bool = True,
    ) -> GemInspection:
        return _merge_gem_rows_fn(self.db, rows, resolved_from=resolved_from, obtainable=obtainable)

    def inspect_gem(
        self,
        name_or_id: str,
        *,
        levels: Sequence[int] | None = None,
        quality: int = 20,
        include_unobtainable: bool = False,
    ) -> GemInspection:
        return _inspect_gem_fn(
            self.db,
            name_or_id,
            levels=levels,
            quality=quality,
            include_unobtainable=include_unobtainable,
        )

    def inspect_base_item(self, name_or_slug: str, ilvl: int = 82) -> BaseItemInspection:
        return _inspect_base_item_fn(self.db, name_or_slug, ilvl=ilvl)

    def inspect_unique(self, name: str) -> UniqueInspection:
        return _inspect_unique_fn(self.db, name)

    def inspect_boss(self, name: str | None = None) -> BossCatalogReport:
        return _inspect_boss_fn(self.db, name)

    def inspect_anoint(
        self,
        query: str | None = None,
        *,
        emotions: str | Sequence[str] | None = None,
        offline_prices: bool = False,
        league: str = DEFAULT_LEAGUE,
    ) -> AnointLookupResult:
        return _inspect_anoint_fn(
            self.db,
            query,
            emotions=emotions,
            offline_prices=offline_prices,
            league=league,
        )

    def inspect_catalysts(
        self,
        query: str | None = None,
        *,
        target: str = "all",
    ) -> CatalystCatalogReport:
        return _inspect_catalysts_fn(self.db, query, target=target)

    def inspect_quests(
        self,
        *,
        act: int | None = None,
        kind: str = "all",
        lang: str | None = None,
    ) -> QuestChecklistReport:
        return _inspect_quests_fn(self.db, act=act, kind=kind, lang=lang)

    def inspect_milestones(self, *, stage: str = "all") -> MilestoneReport:
        return _inspect_milestones_fn(stage=stage)

    def inspect_augment(self, query: str, limit: int = 8) -> list[AugmentSummary]:
        return _inspect_augment_fn(self.db, query, limit=limit)

    def _row_to_runeforge(self, row: sqlite3.Row) -> RuneforgeRecipeSummary:
        return _row_to_runeforge_fn(self.db, row)

    def search_runeforge(self, query: str, limit: int = 12) -> list[RuneforgeRecipeSummary]:
        return _search_runeforge_fn(self.db, query, limit=limit)

    def search_passive_tree(
        self,
        query: str,
        *,
        node_type: str | None = None,
        ascendancy: str | None = None,
        include_small: bool = True,
        limit: int = 20,
    ) -> Any:
        from poe2brain.knowledge.passive_search import search_passive_tree_offline

        return search_passive_tree_offline(
            self.db,
            query,
            node_type=node_type,
            ascendancy=ascendancy,
            include_small=include_small,
            limit=limit,
        )

    def match_supports_for_skill(
        self,
        skill_query: str,
        *,
        part: int | None = None,
        only_part: int | None = None,
        exclude_part: int | None = None,
        with_supports: Sequence[str] | None = None,
        tier: int | None = None,
        max_tier: int | None = None,
        include_lineage: bool = True,
        include_unobtainable: bool = False,
        limit: int | None = None,
    ) -> Any:
        from poe2brain.knowledge.support_matcher import match_supports_for_skill

        return match_supports_for_skill(
            self.db,
            skill_query,
            part=part,
            only_part=only_part,
            exclude_part=exclude_part,
            with_supports=with_supports,
            tier=tier,
            max_tier=max_tier,
            include_lineage=include_lineage,
            include_unobtainable=include_unobtainable,
            limit=limit,
        )

    def match_skills_for_support(
        self,
        support_query: str,
        *,
        include_unobtainable: bool = False,
        limit: int | None = None,
    ) -> Any:
        from poe2brain.knowledge.support_matcher import match_skills_for_support

        return match_skills_for_support(
            self.db,
            support_query,
            include_unobtainable=include_unobtainable,
            limit=limit,
        )

    def scan_sleepers(
        self,
        *,
        category: str = "all",
        limit: int = 10,
    ) -> Any:
        from poe2brain.knowledge.sleeper_scanner import (
            SleeperScanCategory,
            scan_mechanical_sleepers,
        )

        norm_cat = category.strip().lower()
        valid_cats: set[str] = {"all", "skills", "combos", "uniques"}
        if norm_cat not in valid_cats:
            raise ValueError(
                f"Invalid sleeper category {category!r}; expected all, skills, combos, or uniques."
            )
        typed_cat: SleeperScanCategory = norm_cat  # type: ignore[assignment]
        return scan_mechanical_sleepers(
            db_path=self.db.ensure_db(),
            category=typed_cat,
            limit=limit,
        )
