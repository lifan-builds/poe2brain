# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Full 5,073-node offline passive skill tree search (including small and unlock-gated nodes)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field

from poe2brain.config import POE2_PATCH
from poe2brain.i18n.resolver import translate_query
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.mechanics import FTS_STOPWORDS, _token_variants, extract_query_tokens
from poe2brain.models.common import Poe2Model

PassiveBadge = Literal["[Keystone]", "[Notable]", "[Passive]", "[Ascendancy]", "[Jewel Socket]"]

_WS_RE = re.compile(r"\s+")
_MAX_NUM_OF_RE = re.compile(r"\bmaximum\s+number\s+of\b", re.IGNORECASE)
_WORD_RE = re.compile(r"[a-z0-9]+")
_NODE_ID_RE = re.compile(r"^#?(\d+)$")

_BADGE_PRIORITY: dict[str, int] = {
    "[Keystone]": 0,
    "[Notable]": 1,
    "[Ascendancy]": 2,
    "[Passive]": 3,
    "[Jewel Socket]": 4,
}


class PassiveTreeSearchHit(Poe2Model):
    node_id: str
    string_id: str | None = None
    name: str
    node_type: str
    badge: PassiveBadge
    is_keystone: bool = False
    is_notable: bool = False
    is_ascendancy: bool = False
    class_name: str | None = None
    ascendancy_name: str | None = None
    unlock_constraint: str | None = None
    stats: list[str] = Field(default_factory=list)
    recipe: list[str] = Field(default_factory=list)
    tree_version: str = ""
    score: float = 0.0


class PassiveTreeSearchReport(Poe2Model):
    patch: str = POE2_PATCH
    query: str
    normalized_query: str
    total_nodes_scanned: int
    matched_count: int
    count: int
    node_type_filter: str | None = None
    ascendancy_filter: str | None = None
    hits: list[PassiveTreeSearchHit] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _IndexedPassiveNode:
    node_id: str
    node_id_int: int
    string_id: str | None
    name: str
    node_type: str
    badge: PassiveBadge
    is_keystone: bool
    is_notable: bool
    is_ascendancy: bool
    class_name: str | None
    ascendancy_name: str | None
    unlock_constraint: str | None
    stats: tuple[str, ...]
    recipe: tuple[str, ...]
    tree_version: str
    norm_name: str
    norm_stats: tuple[str, ...]
    name_words: frozenset[str]
    stat_word_sets: tuple[frozenset[str], ...]


def _normalize_passive_text(text: str) -> str:
    collapsed = _WS_RE.sub(" ", text).strip().lower()
    collapsed = _MAX_NUM_OF_RE.sub("maximum", collapsed)
    return collapsed


def _canonical_singular(word: str) -> str:
    if len(word) <= 3 or not word.isascii() or not word.isalpha():
        return word
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("ses", "xes", "zes", "ches", "shes")) and len(word) > 4:
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _normalize_phrase_singular(text: str) -> str:
    norm = _normalize_passive_text(text)
    return " ".join(_canonical_singular(w) for w in _WORD_RE.findall(norm))


def _derive_badge(
    node_type: str,
    *,
    is_keystone: bool,
    is_notable: bool,
    is_ascendancy: bool,
) -> PassiveBadge:
    if is_ascendancy:
        return "[Ascendancy]"
    if is_keystone:
        return "[Keystone]"
    if is_notable:
        return "[Notable]"
    if node_type == "jewel_socket":
        return "[Jewel Socket]"
    return "[Passive]"


def _derive_unlock_constraint(
    string_id: str | None,
    node_type: str,
    *,
    is_ascendancy: bool,
    class_name: str | None,
    ascendancy_name: str | None,
    unlock_meta: dict[str, object] | None = None,
    name_by_id: dict[str, str] | None = None,
) -> str | None:
    sid = (string_id or "").strip().lower()
    meta = unlock_meta or {}
    uc_asc = str(meta.get("ascendancy") or "").strip()
    raw_req_nodes = meta.get("nodes")
    req_ids = (
        [str(x).strip() for x in raw_req_nodes if x is not None and str(x).strip()]
        if isinstance(raw_req_nodes, list)
        else []
    )
    if uc_asc == "Oracle" or sid.startswith("oracle_"):
        return "Oracle (The Unseen Path)"
    if req_ids:
        lookup = name_by_id or {}
        req_labels = [
            f"{lookup[rid]} (#{rid})" if lookup.get(rid) else f"#{rid}" for rid in req_ids
        ]
        prefix = f"{uc_asc} — " if uc_asc else ""
        return f"{prefix}Requires: {', '.join(req_labels)}"
    if uc_asc:
        return uc_asc
    if node_type == "ascendancy_override" and ascendancy_name:
        return f"{ascendancy_name} Ascendancy override"
    if is_ascendancy and ascendancy_name:
        return f"{ascendancy_name} ({class_name})" if class_name else ascendancy_name
    if node_type == "class_start" and class_name:
        return f"{class_name} class start"
    return None


@lru_cache(maxsize=4)
def _load_passive_node_index(
    path: Path, mtime_ns: int
) -> tuple[list[_IndexedPassiveNode], dict[str, set[int]]]:
    with GamedataDB(path, auto_sync=False) as db:
        cols = {str(r["name"]) for r in db.query_all("PRAGMA table_info(passive_nodes)")}
        has_uc = "unlock_constraint_json" in cols
        uc_col = ", unlock_constraint_json" if has_uc else ""
        rows = db.query_all(
            f"""
            SELECT node_id, string_id, name, node_type, is_keystone, is_notable,
                   is_ascendancy, class_name, ascendancy_name, stats_json, recipe_json,
                   tree_version{uc_col}
            FROM passive_nodes
            ORDER BY CAST(node_id AS INTEGER), node_id
            """
        )

    name_by_id = {str(r["node_id"]): str(r["name"] or "") for r in rows}

    indexed: list[_IndexedPassiveNode] = []
    by_word: dict[str, set[int]] = {}
    for row in rows:
        nid = str(row["node_id"])
        try:
            nid_int = int(nid)
        except ValueError:
            nid_int = 0
        sid = str(row["string_id"]) if row["string_id"] else None
        name = str(row["name"] or "")
        node_type = str(row["node_type"] or "small")
        is_ks = bool(row["is_keystone"])
        is_not = bool(row["is_notable"])
        is_asc = bool(row["is_ascendancy"])
        cls_name = str(row["class_name"]) if row["class_name"] else None
        asc_name = str(row["ascendancy_name"]) if row["ascendancy_name"] else None
        raw_stats = json.loads(str(row["stats_json"] or "[]"))
        stats = tuple(_WS_RE.sub(" ", str(s)).strip() for s in raw_stats if str(s).strip())
        recipe = tuple(str(x) for x in json.loads(str(row["recipe_json"] or "[]")) if str(x))
        tree_ver = str(row["tree_version"] or "")
        unlock_meta_raw = json.loads(str(row["unlock_constraint_json"] or "{}")) if has_uc else {}
        unlock_meta = unlock_meta_raw if isinstance(unlock_meta_raw, dict) else {}

        badge = _derive_badge(
            node_type,
            is_keystone=is_ks,
            is_notable=is_not,
            is_ascendancy=is_asc,
        )
        unlock = _derive_unlock_constraint(
            sid,
            node_type,
            is_ascendancy=is_asc,
            class_name=cls_name,
            ascendancy_name=asc_name,
            unlock_meta=unlock_meta,
            name_by_id=name_by_id,
        )
        norm_name = _normalize_phrase_singular(name)
        norm_stats = tuple(_normalize_phrase_singular(s) for s in stats)
        name_words = frozenset(_WORD_RE.findall(_normalize_passive_text(name)))
        stat_word_sets = tuple(
            frozenset(_WORD_RE.findall(_normalize_passive_text(s))) for s in stats
        )
        all_words_set = set(name_words)
        for sw in stat_word_sets:
            all_words_set.update(sw)
        if asc_name:
            all_words_set.update(_WORD_RE.findall(asc_name.lower()))
        if unlock:
            all_words_set.update(_WORD_RE.findall(unlock.lower()))

        for word in all_words_set:
            by_word.setdefault(word, set()).add(len(indexed))
        indexed.append(
            _IndexedPassiveNode(
                node_id=nid,
                node_id_int=nid_int,
                string_id=sid,
                name=name,
                node_type=node_type,
                badge=badge,
                is_keystone=is_ks,
                is_notable=is_not,
                is_ascendancy=is_asc,
                class_name=cls_name,
                ascendancy_name=asc_name,
                unlock_constraint=unlock,
                stats=stats,
                recipe=recipe,
                tree_version=tree_ver,
                norm_name=norm_name,
                norm_stats=norm_stats,
                name_words=name_words,
                stat_word_sets=stat_word_sets,
            )
        )
    return indexed, by_word


def _node_matches_type_filter(node: _IndexedPassiveNode, node_type_filter: str | None) -> bool:
    if not node_type_filter:
        return True
    flt = node_type_filter.strip().lower()
    if flt in ("all", "any"):
        return True
    if flt in ("keystone", "keystones"):
        return node.is_keystone
    if flt in ("notable", "notables"):
        return node.is_notable
    if flt in ("small", "passive", "passives", "minor"):
        return node.node_type == "small"
    if flt in ("ascendancy", "asc"):
        return node.is_ascendancy
    if flt in ("jewel", "jewel_socket", "socket"):
        return node.node_type == "jewel_socket"
    return node.node_type.lower() == flt


def search_passive_tree_offline(
    db: GamedataDB,
    query: str,
    *,
    node_type: str | None = None,
    ascendancy: str | None = None,
    include_small: bool = True,
    limit: int = 20,
) -> PassiveTreeSearchReport:
    """Search all 5,073 offline 1.0 passive_nodes with strict AND matching and zero OR noise."""
    raw_q = query.strip()
    path = db.ensure_db()
    nodes, by_word = _load_passive_node_index(path, path.stat().st_mtime_ns)
    if not raw_q or limit <= 0:
        return PassiveTreeSearchReport(
            query=raw_q,
            normalized_query="",
            total_nodes_scanned=len(nodes),
            matched_count=0,
            count=0,
            node_type_filter=node_type,
            ascendancy_filter=ascendancy,
            hits=[],
        )

    translated = translate_query(db, raw_q, "passive").strip()
    norm_q = _normalize_passive_text(translated)
    norm_phrase = _normalize_phrase_singular(translated)
    asc_filter_low = ascendancy.strip().lower() if ascendancy and ascendancy.strip() else None

    id_match = _NODE_ID_RE.match(raw_q)
    target_node_id = id_match.group(1) if id_match else None

    tokens = [t.lower() for t in extract_query_tokens(norm_q) if t.lower() not in FTS_STOPWORDS]
    if not tokens and target_node_id is None:
        return PassiveTreeSearchReport(
            query=raw_q,
            normalized_query=norm_q,
            total_nodes_scanned=len(nodes),
            matched_count=0,
            count=0,
            node_type_filter=node_type,
            ascendancy_filter=ascendancy,
            hits=[],
        )

    token_groups = [_token_variants(tok) for tok in tokens]
    scored: list[tuple[float, int, str, int, _IndexedPassiveNode]] = []

    # OR within spelling/inflection variants, AND across query words.
    if target_node_id is None:
        matches = [
            set().union(*(by_word.get(alt, ()) for alt in group)) for group in token_groups
        ]
        candidates = (nodes[i] for i in sorted(set.intersection(*matches)))
    else:
        candidates = (node for node in nodes if node.node_id == target_node_id)

    for node in candidates:
        if not include_small and node.node_type == "small":
            continue
        if not _node_matches_type_filter(node, node_type):
            continue
        if asc_filter_low is not None:
            asc_val = (node.ascendancy_name or "").lower()
            unlock_val = (node.unlock_constraint or "").lower()
            if asc_filter_low not in asc_val and asc_filter_low not in unlock_val:
                continue

        if target_node_id is not None:
            scored.append(
                (200.0, _BADGE_PRIORITY.get(node.badge, 9), node.name, node.node_id_int, node)
            )
            continue

        score = 30.0
        if norm_phrase and node.norm_name == norm_phrase:
            score = 150.0
        elif norm_phrase and norm_phrase in node.norm_name:
            score = 115.0
        elif norm_phrase and any(norm_phrase in st for st in node.norm_stats):
            score = 95.0
        elif all(not grp.isdisjoint(node.name_words) for grp in token_groups):
            score = 72.0
        elif any(
            all(not grp.isdisjoint(sw) for grp in token_groups) for sw in node.stat_word_sets
        ):
            score = 55.0

        # Boost notable/keystone slightly when scores tie on stat-line matches
        if node.is_keystone:
            score += 4.0
        elif node.is_notable:
            score += 2.0

        scored.append(
            (score, _BADGE_PRIORITY.get(node.badge, 9), node.name.lower(), node.node_id_int, node)
        )

    scored.sort(key=lambda item: (-item[0], item[1], item[2], item[3]))

    hits = [
        PassiveTreeSearchHit(
            node_id=node.node_id,
            string_id=node.string_id,
            name=node.name,
            node_type=node.node_type,
            badge=node.badge,
            is_keystone=node.is_keystone,
            is_notable=node.is_notable,
            is_ascendancy=node.is_ascendancy,
            class_name=node.class_name,
            ascendancy_name=node.ascendancy_name,
            unlock_constraint=node.unlock_constraint,
            stats=list(node.stats),
            recipe=list(node.recipe),
            tree_version=node.tree_version,
            score=round(sc, 2),
        )
        for sc, _bp, _nm, _nid, node in scored[:limit]
    ]

    return PassiveTreeSearchReport(
        query=raw_q,
        normalized_query=norm_phrase or norm_q,
        total_nodes_scanned=len(nodes),
        matched_count=len(scored),
        count=len(hits),
        node_type_filter=node_type,
        ascendancy_filter=ascendancy,
        hits=hits,
    )
