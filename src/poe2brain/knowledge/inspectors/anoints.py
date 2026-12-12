# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Anoint recipes, emotion prices, and catalyst lookup."""

from __future__ import annotations

import itertools
import json
import re
from collections.abc import Sequence
from typing import Any

from poe2brain.config import DEFAULT_LEAGUE, POE2_PATCH, get_pob2_paths
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.mechanics import FTS_STOPWORDS, extract_query_tokens
from poe2brain.knowledge.zh_aliases import translate_zh_query
from poe2brain.models.knowledge import (
    AnointEmotionDetail,
    AnointLookupResult,
    AnointMatch,
    CatalystCatalogReport,
    CatalystEntry,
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
