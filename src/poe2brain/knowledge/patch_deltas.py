# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoE2 1.0.0 ("Conquerors of Wraeclast") structured patch-note delta index & lookup helpers.

Each entry identifies the official release or subsequent patch that last changed it.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import Field, field_validator

from poe2brain.config import BUNDLED_DATA_DIR
from poe2brain.models.common import Poe2Model

if TYPE_CHECKING:
    from poe2brain.knowledge.db import GamedataDB

PATCH_1_0_VERSION: str = "1.0.0"
PATCH_1_0_SOURCE_URL: str = "https://pathofexile2.com/community/post/683"
PATCH_1_0C_SOURCE_URL: str = "https://pathofexile2.com/community/post/12865"
PATCH_1_0C_HOTFIX_2_SOURCE_URL: str = "https://pathofexile2.com/community/post/13417"

PatchDeltaEntityType = Literal[
    "skill_gem",
    "support_gem",
    "unique",
    "ascendancy",
    "keystone",
    "augment",
    "base_item",
    "mechanic",
    "passive_node",
]
PatchDeltaChangeType = Literal[
    "removed",
    "renamed",
    "reworked",
    "buffed",
    "nerfed",
    "added",
]
Pob2Status05 = Literal[
    "modeled_by_overlay",
    "stale_in_0_5",
    "missing_in_0_5",
]

VALID_ENTITY_TYPES: frozenset[str] = frozenset(
    {
        "skill_gem",
        "support_gem",
        "unique",
        "ascendancy",
        "keystone",
        "augment",
        "base_item",
        "mechanic",
        "passive_node",
    }
)

_ENTITY_TYPE_FILTER_ALIASES: dict[str, frozenset[str]] = {
    "skill_gem": frozenset({"skill_gem"}),
    "skill": frozenset({"skill_gem"}),
    "support_gem": frozenset({"support_gem"}),
    "support": frozenset({"support_gem"}),
    "gem": frozenset({"skill_gem", "support_gem"}),
    "gems": frozenset({"skill_gem", "support_gem"}),
    "unique": frozenset({"unique"}),
    "uniques": frozenset({"unique"}),
    "ascendancy": frozenset({"ascendancy"}),
    "ascendancies": frozenset({"ascendancy"}),
    "keystone": frozenset({"keystone"}),
    "keystones": frozenset({"keystone"}),
    "passive": frozenset({"keystone", "passive_node"}),
    "passive_node": frozenset({"passive_node"}),
    "mechanic": frozenset({"mechanic"}),
    "augment": frozenset({"augment"}),
    "augments": frozenset({"augment"}),
    "rune": frozenset({"augment"}),
    "soul_core": frozenset({"augment"}),
    "idol": frozenset({"augment"}),
    "base_item": frozenset({"base_item"}),
    "base": frozenset({"base_item"}),
    "base_items": frozenset({"base_item"}),
}

_ROMAN_SUFFIX_RE = re.compile(r"\s+(i|ii|iii|iv|v)$", re.IGNORECASE)
_SUPPORT_SUFFIX_RE = re.compile(r"\s+support$", re.IGNORECASE)
_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u3400-\u9fff]+")
_BASE_CLASS_TO_DELTA_NAME: dict[str, str] = {
    "wand": "Caster Wands",
    "wands": "Caster Wands",
    "staff": "Caster Staves",
    "staves": "Caster Staves",
    "focus": "Foci",
    "foci": "Foci",
    "gloves": "Gloves",
    "quiver": "Quivers",
    "quivers": "Quivers",
    "belt": "Belts",
    "belts": "Belts",
    "jewel": "Jewels",
    "jewels": "Jewels",
    "body armour": "Body Armour",
    "body_armours": "Body Armour",
    "ring": "Rings and Amulets",
    "rings": "Rings and Amulets",
    "amulet": "Rings and Amulets",
    "amulets": "Rings and Amulets",
    "tower shield": "Tower Shields",
    "tower shields": "Tower Shields",
    "tower_shields": "Tower Shields",
    "crest shield": "Crest Shields",
    "crest shields": "Crest Shields",
    "crest_shields": "Crest Shields",
    "targe": "Targes",
    "targes": "Targes",
    "round shield": "Targes",
    "round shields": "Targes",
    "one hand sword": "One Hand Swords",
    "one hand swords": "One Hand Swords",
    "one_hand_swords": "One Hand Swords",
    "two hand sword": "Two Hand Swords",
    "two hand swords": "Two Hand Swords",
    "two_hand_swords": "Two Hand Swords",
    "dagger": "Daggers",
    "daggers": "Daggers",
    "trap": "Traps",
    "traps": "Traps",
    "quarterstaff": "Two-Handed Martial Weapons",
    "quarterstaves": "Two-Handed Martial Weapons",
    "two hand mace": "Two-Handed Martial Weapons",
    "two hand maces": "Two-Handed Martial Weapons",
    "two_hand_maces": "Two-Handed Martial Weapons",
    "crossbow": "Two-Handed Martial Weapons",
    "crossbows": "Two-Handed Martial Weapons",
}


class Patch10Delta(Poe2Model):
    """One PoE2 1.0 entity delta from official patch notes."""

    id: str
    entity_type: PatchDeltaEntityType
    name: str
    aliases: list[str] = Field(default_factory=list)
    change_type: PatchDeltaChangeType
    renamed_from: str | None = None
    summary: str
    details: list[str] = Field(default_factory=list)
    pob2_0_5_status: Pob2Status05
    source_section: str
    source_url: str = PATCH_1_0_SOURCE_URL
    patch: str = PATCH_1_0_VERSION

    @field_validator("details", mode="before")
    @classmethod
    def _coerce_details(cls, value: object) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            text = value.strip()
            return [text] if text else []
        if isinstance(value, list):
            return [str(v).strip() for v in value if str(v).strip()]
        return [str(value).strip()]


def get_patch_1_0_deltas_path() -> Path:
    """Return the bundled `data/patch_1_0_deltas.json` path (works in dev and installed wheel)."""
    return BUNDLED_DATA_DIR / "patch_1_0_deltas.json"


@lru_cache(maxsize=4096)
def _norm_key(raw: str) -> str:
    return re.sub(r"\s+", " ", raw.replace("\u2019", "'").strip()).lower()


def _resolve_entity_types(entity_type: str | None) -> frozenset[str] | None:
    if entity_type is None:
        return None
    key = entity_type.strip().lower().replace("-", "_").replace(" ", "_")
    if not key or key == "all":
        return None
    if key in _ENTITY_TYPE_FILTER_ALIASES:
        return _ENTITY_TYPE_FILTER_ALIASES[key]
    return frozenset({key})


@lru_cache(maxsize=1)
def _legacy_patch_by_source() -> dict[str, str]:
    """Older SQLite exports stored the announcement URL but omitted its patch."""
    return {delta.source_url: delta.patch for delta in load_1_0_deltas()}


def _row_to_delta(row: sqlite3.Row) -> Patch10Delta:
    cols = set(row.keys())
    aliases_raw = row["aliases_json"] if "aliases_json" in cols else "[]"
    details_raw = row["details_json"] if "details_json" in cols else "[]"
    renamed_from = row["renamed_from"] if "renamed_from" in cols else None
    source_url = (
        str(row["source_url"])
        if ("source_url" in cols and row["source_url"])
        else PATCH_1_0_SOURCE_URL
    )
    return Patch10Delta(
        id=str(row["id"]),
        entity_type=str(row["entity_type"]),  # type: ignore[arg-type]
        name=str(row["name"]),
        aliases=list(json.loads(str(aliases_raw or "[]"))),
        change_type=str(row["change_type"]),  # type: ignore[arg-type]
        renamed_from=str(renamed_from) if renamed_from else None,
        summary=str(row["summary"]),
        details=list(json.loads(str(details_raw or "[]"))),
        pob2_0_5_status=str(row["pob2_0_5_status"]),  # type: ignore[arg-type]
        source_section=str(row["source_section"]),
        source_url=source_url,
        patch=str(row["patch"])
        if "patch" in cols
        else _legacy_patch_by_source().get(source_url, PATCH_1_0_VERSION),
    )


_DeltaIndex = tuple[
    dict[str, list[Patch10Delta]],
    dict[str, list[Patch10Delta]],
    dict[str, list[Patch10Delta]],
    dict[str, Patch10Delta],
]


def _build_lookup_index(deltas: tuple[Patch10Delta, ...]) -> _DeltaIndex:
    """Build O(1) lookup tables keyed by normalized name, renamed_from, alias, and id."""
    by_name: dict[str, list[Patch10Delta]] = {}
    by_renamed: dict[str, list[Patch10Delta]] = {}
    by_alias: dict[str, list[Patch10Delta]] = {}
    by_id: dict[str, Patch10Delta] = {}

    for delta in sorted(deltas, key=lambda d: (d.patch, d.source_section), reverse=True):
        by_id[delta.id] = delta
        nk = _norm_key(delta.name)
        by_name.setdefault(nk, []).append(delta)
        if delta.renamed_from:
            rk = _norm_key(delta.renamed_from)
            by_renamed.setdefault(rk, []).append(delta)
        for alias in delta.aliases:
            ak = _norm_key(alias)
            if ak:
                by_alias.setdefault(ak, []).append(delta)
    return by_name, by_renamed, by_alias, by_id


@lru_cache(maxsize=4)
def _load_json_deltas_cached(
    path_str: str, mtime_ns: int
) -> tuple[tuple[Patch10Delta, ...], _DeltaIndex]:
    _ = mtime_ns
    payload = json.loads(Path(path_str).read_text(encoding="utf-8"))
    source_url = str(payload.get("source_url") or PATCH_1_0_SOURCE_URL)
    patch = str(payload.get("patch") or PATCH_1_0_VERSION)
    out: list[Patch10Delta] = []
    for item in payload.get("entries") or []:
        if not isinstance(item, dict):
            continue
        out.append(
            Patch10Delta.model_validate(
                {
                    **item,
                    "source_url": item.get("source_url") or source_url,
                    "patch": item.get("patch") or patch,
                }
            )
        )
    deltas = tuple(out)
    return deltas, _build_lookup_index(deltas)


@lru_cache(maxsize=4)
def _load_sqlite_deltas_cached(
    db_path_str: str, mtime_ns: int, size_bytes: int
) -> tuple[tuple[Patch10Delta, ...], _DeltaIndex] | None:
    _ = (mtime_ns, size_bytes)
    uri = f"{Path(db_path_str).as_uri()}?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    try:
        has_tbl = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'patch_1_0_deltas'"
        ).fetchone()
        if has_tbl is None:
            return None
        rows = con.execute(
            "SELECT * FROM patch_1_0_deltas ORDER BY entity_type ASC, id ASC"
        ).fetchall()
        if not rows:
            return None
        deltas = tuple(_row_to_delta(r) for r in rows)
        return deltas, _build_lookup_index(deltas)
    except sqlite3.Error:
        return None
    finally:
        con.close()


def _load_deltas_and_index(
    db: GamedataDB | None = None,
) -> tuple[tuple[Patch10Delta, ...], _DeltaIndex]:
    if db is not None:
        try:
            if db.db_path.is_file():
                st = db.db_path.stat()
                from_db = _load_sqlite_deltas_cached(str(db.db_path), st.st_mtime_ns, st.st_size)
                if from_db is not None:
                    return from_db
        except OSError:
            pass
    json_path = get_patch_1_0_deltas_path()
    if not json_path.is_file():
        return (), ({}, {}, {}, {})
    st = json_path.stat()
    return _load_json_deltas_cached(str(json_path), st.st_mtime_ns)


def load_1_0_deltas(
    db: GamedataDB | None = None,
    *,
    deltas_path: Path | str | None = None,
) -> tuple[Patch10Delta, ...]:
    """Load PoE2 1.0.0 deltas from explicit JSON path, optional SQLite table, or bundled JSON."""
    if deltas_path is not None:
        json_path = Path(deltas_path)
        if not json_path.is_file():
            return ()
        st = json_path.stat()
        deltas, _idx = _load_json_deltas_cached(str(json_path.resolve()), st.st_mtime_ns)
        return deltas
    deltas, _idx = _load_deltas_and_index(db)
    return deltas


def _pick_match(
    bucket: list[Patch10Delta] | None,
    allowed_types: frozenset[str] | None,
) -> Patch10Delta | None:
    if not bucket:
        return None
    if allowed_types is None:
        return bucket[0]
    for item in bucket:
        if item.entity_type in allowed_types:
            return item
    return None


def _candidate_keys(raw_name: str, allowed_types: frozenset[str] | None) -> list[str]:
    base = _norm_key(raw_name)
    if not base:
        return []
    keys: list[str] = [base]

    def _add(k: str) -> None:
        k_clean = k.strip()
        if k_clean and k_clean not in keys:
            keys.append(k_clean)

    # Support gem shorthand ("Ambush Support" -> "ambush")
    if allowed_types is None or "support_gem" in allowed_types or "skill_gem" in allowed_types:
        stripped_sup = _SUPPORT_SUFFIX_RE.sub("", base).strip()
        if stripped_sup != base:
            _add(stripped_sup)
    else:
        stripped_sup = base

    # Leading "The " variations (e.g. "Knight" <-> "The Knight", "Brass Dome" <-> "The Brass Dome")
    if base.startswith("the "):
        _add(base[4:])
    else:
        _add(f"the {base}")

    # Compact punctuation / hyphen / space variations (e.g. "Witch Hunter" <-> "Witchhunter")
    no_space = base.replace(" ", "")
    if no_space != base:
        _add(no_space)
    no_hyphen = base.replace("-", " ")
    if no_hyphen != base:
        _add(no_hyphen)

    # Tier-I Roman shorthand only: bare "Blind" <-> "Blind I", "Pin I" <-> "Pin".
    # Never expand bare "X" to "X II"/"X III" (prevents e.g. 0.5.5 "Durability" -> "Durability II")
    # and never strip "II"/"III" down to "X" (prevents "Fan The Flames II" -> "Fan The Flames").
    if allowed_types is None or "support_gem" in allowed_types or "skill_gem" in allowed_types:
        m_roman = _ROMAN_SUFFIX_RE.search(stripped_sup)
        if m_roman is None:
            _add(f"{stripped_sup} i")
        elif m_roman.group(1).lower() == "i":
            _add(stripped_sup[: m_roman.start()].strip())

    return keys


def lookup_1_0_delta_by_id(
    delta_id: str,
    *,
    db: GamedataDB | None = None,
) -> Patch10Delta | None:
    """Return a PoE2 1.0.0 delta by exact deterministic `id`."""
    _deltas, (_, _, _, by_id) = _load_deltas_and_index(db)
    return by_id.get(delta_id.strip())


def lookup_1_0_delta(
    name: str,
    entity_type: str | None = None,
    *,
    db: GamedataDB | None = None,
) -> Patch10Delta | None:
    """Look up a single PoE2 1.0.0 delta by canonical name, 0.5.5 renamed name, or alias."""
    raw = name.strip()
    if not raw:
        return None
    deltas, (by_name, by_renamed, by_alias, by_id) = _load_deltas_and_index(db)
    if not deltas:
        return None
    allowed = _resolve_entity_types(entity_type)

    if raw in by_id:
        hit = by_id[raw]
        if allowed is None or hit.entity_type in allowed:
            return hit

    cand_keys = _candidate_keys(raw, allowed)
    # Candidate specificity first (exact query before any shorthand/fallback),
    # breaking ties by canonical name > renamed_from > alias.
    for key in cand_keys:
        for table in (by_name, by_renamed, by_alias):
            hit = _pick_match(table.get(key), allowed)
            if hit is not None:
                return hit
    return None


def lookup_1_0_base_class_delta(
    item_class: str | None,
    poe2db_slug: str | None = None,
    *,
    base_name: str | None = None,
    db: GamedataDB | None = None,
) -> Patch10Delta | None:
    """Resolve the most specific 1.0 base_item delta for a base name, item_class, or slug."""
    if base_name:
        direct = lookup_1_0_delta(base_name, entity_type="base_item", db=db)
        if direct is not None:
            return direct
        low_b = base_name.strip().lower()
        if "targe" in low_b:
            return lookup_1_0_delta("Targes", entity_type="base_item", db=db)
        if "tower shield" in low_b:
            return lookup_1_0_delta("Tower Shields", entity_type="base_item", db=db)
        if "crest shield" in low_b:
            return lookup_1_0_delta("Crest Shields", entity_type="base_item", db=db)

    for probe in (poe2db_slug, item_class):
        if not probe:
            continue
        mapped = _BASE_CLASS_TO_DELTA_NAME.get(probe.strip().lower())
        if mapped:
            hit = lookup_1_0_delta(mapped, entity_type="base_item", db=db)
            if hit is not None:
                return hit
    return None


def list_1_0_deltas_for_names(
    names: Iterable[str],
    entity_type: str | None = None,
    *,
    db: GamedataDB | None = None,
) -> list[Patch10Delta]:
    """Return deduplicated PoE2 1.0.0 deltas matching `names` in input encounter order."""
    seen: set[str] = set()
    out: list[Patch10Delta] = []
    for nm in names:
        if not nm or not str(nm).strip():
            continue
        hit = lookup_1_0_delta(str(nm), entity_type=entity_type, db=db)
        if hit is not None and hit.id not in seen:
            seen.add(hit.id)
            out.append(hit)
    return out


@lru_cache(maxsize=2048)
def _search_text(
    name: str,
    renamed_from: str | None,
    aliases: tuple[str, ...],
    change_type: str,
    entity_type: str,
    section: str,
    summary: str,
    details: tuple[str, ...],
) -> tuple[str, str, tuple[str, ...], str, str]:
    name = _norm_key(name)
    old = _norm_key(renamed_from) if renamed_from else ""
    aliases = tuple(map(_norm_key, aliases))
    summary = summary.lower()
    text = (
        f"{name} {old} {' '.join(aliases)} {change_type} {entity_type} {section.lower()} "
        f"{summary} {' '.join(details).lower()}"
    )
    return name, old, aliases, summary, text


def search_1_0_deltas(
    query: str,
    *,
    entity_type: str | None = None,
    limit: int = 10,
    db: GamedataDB | None = None,
) -> list[Patch10Delta]:
    """Search PoE2 1.0.0 deltas by EN/ZH name, alias, renamed name, change type, or summary."""
    if limit <= 0:
        return []
    q_norm = _norm_key(query)
    if not q_norm:
        return []

    deltas = load_1_0_deltas(db)
    if not deltas:
        return []

    allowed = _resolve_entity_types(entity_type)
    tokens = _TOKEN_RE.findall(q_norm)
    if not tokens:
        return []

    scored: list[tuple[float, Patch10Delta]] = []
    for delta in deltas:
        if allowed is not None and delta.entity_type not in allowed:
            continue
        name_low, old_low, alias_lows, summary_low, hay = _search_text(
            delta.name,
            delta.renamed_from,
            tuple(delta.aliases),
            delta.change_type,
            delta.entity_type,
            delta.source_section,
            delta.summary,
            tuple(delta.details),
        )
        # Names and aliases are included in hay. Even partial matches need all
        # but one token and at least two hits for multi-word queries.
        if len(tokens) <= 2 and tokens[0] not in hay:
            continue

        pts = 0.0
        if name_low == q_norm:
            pts += 120.0
        elif old_low == q_norm or q_norm in alias_lows:
            pts += 110.0
        elif name_low.startswith(q_norm) or (old_low and old_low.startswith(q_norm)):
            pts += 75.0
        elif any(a.startswith(q_norm) for a in alias_lows):
            pts += 68.0
        elif q_norm in name_low or (old_low and q_norm in old_low):
            pts += 52.0
        elif any(q_norm in a for a in alias_lows):
            pts += 48.0
        elif all(tok in hay for tok in tokens):
            name_hits = sum(1 for tok in tokens if tok in name_low or tok in old_low)
            alias_hits = sum(1 for tok in tokens if any(tok in a for a in alias_lows))
            pts += 22.0 + name_hits * 12.0 + alias_hits * 9.0
            if q_norm in summary_low:
                pts += 14.0
        elif len(tokens) > 2:
            matched = sum(1 for tok in tokens if tok in hay)
            if matched >= max(2, len(tokens) - 1):
                pts += 8.0 * (matched / len(tokens))

        if pts > 0.0:
            scored.append((pts, delta))

    scored.sort(key=lambda item: (item[1].patch, item[1].source_section), reverse=True)
    scored.sort(key=lambda item: (-item[0], item[1].entity_type, item[1].name))
    return [delta for _pts, delta in scored[:limit]]


def get_1_0_rename_map(
    entity_type: str | None = None,
    *,
    db: GamedataDB | None = None,
) -> dict[str, str]:
    """Map previous names in lowercase to their current names."""
    allowed = _resolve_entity_types(entity_type)
    mapping: dict[str, str] = {}
    for delta in load_1_0_deltas(db):
        if not delta.renamed_from:
            continue
        if allowed is not None and delta.entity_type not in allowed:
            continue
        mapping[_norm_key(delta.renamed_from)] = delta.name
    return mapping


def get_1_0_reverse_rename_map(
    entity_type: str | None = None,
    *,
    db: GamedataDB | None = None,
) -> dict[str, str]:
    """Return `{new_1_0_name_lower: old_0_5_name}` for all renamed entities."""
    allowed = _resolve_entity_types(entity_type)
    mapping: dict[str, str] = {}
    for delta in load_1_0_deltas(db):
        if not delta.renamed_from:
            continue
        if allowed is not None and delta.entity_type not in allowed:
            continue
        mapping[_norm_key(delta.name)] = delta.renamed_from
    return mapping


def clear_patch_1_0_deltas_cache() -> None:
    """Clear in-memory caches (intended for tests)."""
    _search_text.cache_clear()
    _load_json_deltas_cached.cache_clear()
    _load_sqlite_deltas_cached.cache_clear()
    _load_unique_rolls_cached.cache_clear()


_EXISTING_ITEMS_PAREN_RE = re.compile(
    r"\s*\(\s*existing\s+(?:items?|versions?)[^)]*\)",
    re.IGNORECASE,
)
_EXISTING_ITEMS_TAIL_RE = re.compile(
    r"(?:[.,;]\s*)?\b(?:existing\s+(?:items?|versions?)\b.*|"
    r"these\s+changes\s+(?:do\s+not|will\s+not)\b.*|"
    r"this\s+(?:change|affects)\b.*)$",
    re.IGNORECASE,
)
_PREVIOUSLY_CLAUSE_RE = re.compile(
    r"\(\s*(?:both\s+)?(?:previously|was|were)\b[^)]*\)",
    re.IGNORECASE,
)
_BOTH_PREVIOUSLY_RE = re.compile(r"\(\s*both\s+(?:previously|were)\b", re.IGNORECASE)
_ADDED_UNIQUE_MOD_SENTENCE_RE = re.compile(
    r"^(?:(?:it|they|these\s+\w+|this\s+\w+)\s+)?(?:instead\s+)?(?:also\s+)?now\s+"
    r"(?:also\s+)?(?:provides?|grants?|has|have)\s+(.+?)\.?$",
    re.IGNORECASE,
)
_TRAILING_AND_NOW_RE = re.compile(
    r",\s*and\s+now\s+(?:also\s+)?(?:provides?|grants?|has|have)\s+(.+?)\.?$",
    re.IGNORECASE,
)
_REMOVED_UNIQUE_MOD_SENTENCE_RE = re.compile(
    r"^(?:(?:it|they|these\s+\w+|this\s+\w+|the\s+boots)\s+)?"
    r"(?:no\s+longer\s+)+(?:provides?|grants?|grant|has|have)\s+(.+?)\.?$",
    re.IGNORECASE,
)
_TRAILING_NO_LONGER_RE = re.compile(
    r",\s*and\s+(?:no\s+longer\s+)+(?:provides?|grants?|grant|has|have)\s+(.+?)\.?$",
    re.IGNORECASE,
)
_GRANTS_THE_SKILL_RE = re.compile(r"^the\s+([A-Z][A-Za-z0-9' -]+?)\s+Skill$", re.IGNORECASE)
_MOD_NORM_RE = re.compile(r"[^a-z0-9+%+-]+")


@lru_cache(maxsize=4)
def _load_unique_rolls_cached(path_str: str, mtime_ns: int) -> dict[str, dict[str, list[str]]]:
    _ = mtime_ns
    payload = json.loads(Path(path_str).read_text(encoding="utf-8"))
    raw = payload.get("unique_rolls") or {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, list[str]]] = {}
    for k, v in raw.items():
        if isinstance(v, dict):
            out[_norm_key(str(k))] = {
                side: [str(x) for x in vals] for side, vals in v.items() if isinstance(vals, list)
            }
    return out


def get_1_0_unique_rolls(
    deltas_path: Path | str | None = None,
) -> dict[str, dict[str, list[str]]]:
    """Return normalized `{unique_name_lower: {'explicits': [...], ...}}` overrides."""
    json_path = Path(deltas_path) if deltas_path is not None else get_patch_1_0_deltas_path()
    if not json_path.is_file():
        return {}
    return _load_unique_rolls_cached(str(json_path.resolve()), json_path.stat().st_mtime_ns)


def _resolve_unique_rolls_map(
    unique_rolls: Mapping[str, Mapping[str, Sequence[str]]] | None,
) -> dict[str, dict[str, list[str]]]:
    if unique_rolls is None:
        return get_1_0_unique_rolls()
    return {
        _norm_key(str(k)): {
            str(side): [str(x) for x in vals]
            for side, vals in v.items()
            if isinstance(vals, Sequence) and not isinstance(vals, (str, bytes))
        }
        for k, v in unique_rolls.items()
        if isinstance(v, Mapping)
    }


def _norm_mod_signature(mod: str) -> str:
    # Collapse `(100-150)%` and `100-150%`, case, and punctuation so equivalent rolls dedupe.
    collapsed = mod.lower().replace("(", "").replace(")", "")
    return _MOD_NORM_RE.sub(" ", collapsed).strip()


def _split_top_level_regex(text: str, sep_re: re.Pattern[str]) -> list[str]:
    """Split `text` on `sep_re` matches that occur at parenthesis depth 0."""
    depth_at: list[int] = []
    depth = 0
    for ch in text:
        if ch == "(":
            depth += 1
        depth_at.append(depth)
        if ch == ")" and depth > 0:
            depth -= 1

    out: list[str] = []
    last = 0
    for m in sep_re.finditer(text):
        start, end = m.span()
        if start < len(depth_at) and depth_at[start] == 0:
            chunk = text[last:start].strip()
            if chunk:
                out.append(chunk)
            last = end
    tail = text[last:].strip()
    if tail:
        out.append(tail)
    return out


_TOP_LEVEL_COMMA_AND_RE = re.compile(
    r",\s+and\s+(?:now\s+(?:also\s+)?(?:grants?|has|provides?)\s+)?",
    re.IGNORECASE,
)
_TOP_LEVEL_PLAIN_AND_RE = re.compile(r"\s+and\s+(?=\+?\d|[A-Z])")
_TOP_LEVEL_OR_RE = re.compile(r"(?:,\s+or\s+|,\s+|\s+or\s+)", re.IGNORECASE)


def _strip_existing_items_tail(raw_line: str) -> str:
    cleaned = _EXISTING_ITEMS_PAREN_RE.sub("", raw_line.strip())
    return _EXISTING_ITEMS_TAIL_RE.sub("", cleaned).strip().rstrip(".")


def extract_removed_unique_mods(
    delta: Patch10Delta | None,
    *,
    unique_rolls: Mapping[str, Mapping[str, Sequence[str]]] | None = None,
) -> list[str]:
    """Extract item-level modifiers explicitly removed (`No longer grants/has ...`) in 1.0."""
    if (
        delta is None
        or delta.entity_type != "unique"
        or delta.change_type == "removed"
        or delta.renamed_from
    ):
        return []
    if _norm_key(delta.name) in _resolve_unique_rolls_map(unique_rolls):
        return []

    removed: list[str] = []
    for raw_line in delta.details or [delta.summary]:
        stripped = _strip_existing_items_tail(raw_line)
        if not stripped:
            continue
        for sent in re.split(r"\.\s+(?=[A-Za-z0-9+\"'(])", stripped):
            s_clean = sent.strip()
            clauses: list[str] = []
            m_lead = _REMOVED_UNIQUE_MOD_SENTENCE_RE.match(s_clean)
            if m_lead:
                lead_body = _TRAILING_AND_NOW_RE.sub("", m_lead.group(1)).strip()
                if lead_body:
                    clauses.append(lead_body)
            else:
                m_tail = _TRAILING_NO_LONGER_RE.search(s_clean)
                if m_tail:
                    clauses.append(m_tail.group(1).strip())

            for cl in clauses:
                if re.search(r"^\s*drops?\s+from\b", cl, re.IGNORECASE):
                    continue
                for part in _split_top_level_regex(cl, _TOP_LEVEL_OR_RE):
                    p = part.strip().strip('"').rstrip(".")
                    if p.lower().startswith("the unique modifier "):
                        p = p[len("the unique modifier ") :].strip()
                    sk_m = _GRANTS_THE_SKILL_RE.match(p)
                    if sk_m:
                        p = f"Grants Skill: {sk_m.group(1).strip()}"
                    if p and p not in removed:
                        removed.append(p)
    return removed


def extract_added_unique_mods(
    delta: Patch10Delta | None,
    *,
    unique_rolls: Mapping[str, Mapping[str, Sequence[str]]] | None = None,
) -> list[str]:
    """Extract newly added 1.0 unique item modifiers from official patch-note delta text.

    Skips numeric roll adjustments (`(previously ...)`), base/level metadata sentences,
    and renamed items whose full roll table comes from `unique_rolls` or synced data.
    """
    if (
        delta is None
        or delta.entity_type != "unique"
        or delta.change_type == "removed"
        or delta.renamed_from
    ):
        return []
    if _norm_key(delta.name) in _resolve_unique_rolls_map(unique_rolls):
        return []

    added: list[str] = []
    for raw_line in delta.details or [delta.summary]:
        stripped = _strip_existing_items_tail(raw_line)
        if not stripped:
            continue
        for sent in re.split(r"\.\s+(?=[A-Za-z0-9+\"'(])", stripped):
            s_clean = sent.strip()
            m = _ADDED_UNIQUE_MOD_SENTENCE_RE.match(s_clean)
            if m:
                clause_raw = _TRAILING_NO_LONGER_RE.sub("", m.group(1)).strip()
            else:
                m_tail = _TRAILING_AND_NOW_RE.search(s_clean)
                if not m_tail:
                    continue
                clause_raw = m_tail.group(1).strip()

            if _BOTH_PREVIOUSLY_RE.search(clause_raw):
                continue
            # Drop trailing non-restrictive prose (", which ...", ", allowing ...",
            # "Skill which ...") while preserving restrictive modifier clauses
            # like "Skills which leap into the air ...".
            clause_raw = re.split(
                r",\s+\b(?:which|allowing|causing|creating|making)\b"
                r"|(?:(?<=\bSkill)|(?<=\bBuff))\s+\b(?:which|allowing|causing|creating|making)\b",
                clause_raw,
                maxsplit=1,
            )[0].strip()
            if re.search(
                r"\b(?:level requirement|base item type|added attack time|base duration of|"
                r"variants?,\s+and)\b",
                clause_raw,
                re.IGNORECASE,
            ):
                continue

            parts = [
                p.strip().strip('"')
                for p in _split_top_level_regex(clause_raw, _TOP_LEVEL_COMMA_AND_RE)
                if p.strip()
            ]
            if (
                len(parts) == 1
                and " and " in parts[0]
                and not _PREVIOUSLY_CLAUSE_RE.search(parts[0])
                and not re.search(
                    r"\b(?:armour|evasion|life|mana|fire|cold|lightning|flammability)\s+and\s+"
                    r"(?:evasion|energy\s+shield|mana|regen|cold|lightning|ignite)",
                    parts[0],
                    re.IGNORECASE,
                )
            ):
                cand_parts = [
                    p.strip().strip('"')
                    for p in _split_top_level_regex(parts[0], _TOP_LEVEL_PLAIN_AND_RE)
                    if p.strip()
                ]
                if len(cand_parts) > 1:
                    parts = cand_parts

            for part in parts:
                if not part or _PREVIOUSLY_CLAUSE_RE.search(part):
                    continue
                if re.search(r"\bno\s+longer\b", part, re.IGNORECASE):
                    continue
                if part.lower().startswith("the unique modifier "):
                    part = part[len("the unique modifier ") :].strip()
                sk_m = _GRANTS_THE_SKILL_RE.match(part)
                if sk_m:
                    part = f"Grants Skill: {sk_m.group(1).strip()}"
                if part and part not in added:
                    added.append(part)
    return added


_REROLL_PREV_RE = re.compile(
    r"\(\s*(both\s+)?(previously|was|were)\s+(both\s+)?([^()]*)\)", re.IGNORECASE
)
_REROLL_CLAUSE_CUT_RE = re.compile(r"(?:\.\s+|;\s*|,\s*|\)\s*)")
_REROLL_AND_SPLIT_RE = re.compile(r"\s+and\s+(?=[+-]?\(?\d)")
_REROLL_BOUNDARY_RE = re.compile(r"(?:\.\s+|;\s*|,\s*|\)\s*|\s+and\s+(?=[+-]?\(?\d))")
_REROLL_LEAD_RE = re.compile(
    r"^(?:and\s+)?(?:(?:it|they|this\s+\w+|these\s+\w+|in\s+addition\s+it)\s+)?(?:also\s+)?"
    r"(?:now\s+)?(?:also\s+)?(?:grants?|has|have|provides?)?\s*",
    re.IGNORECASE,
)
_DB_VALUE_RE = re.compile(
    r"(?P<sign>[+-])?(?:\((?P<lo>\d+(?:\.\d+)?)-(?P<hi>\d+(?:\.\d+)?)\)|(?P<one>\d+(?:\.\d+)?))"
)
_NOTE_VALUE_RE = re.compile(
    r"(?<![\w.])(?P<sign>[+-])?(?P<lo>\d+(?:\.\d+)?)"
    r"(?:\s*(?:-|\bto\b)\s*(?P<hisign>[+-])?(?P<hi>\d+(?:\.\d+)?))?"
)
_REROLL_STOPWORDS = frozenset(
    {
        "now",
        "has",
        "have",
        "grant",
        "grants",
        "provide",
        "provides",
        "also",
        "the",
        "and",
        "with",
        "its",
        "are",
        "for",
        "you",
        "your",
    }
)
_REROLL_MIN_COVERAGE = 0.8


def _note_values(text: str) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for m in _NOTE_VALUE_RE.finditer(text):
        lo = float(m["lo"]) * (-1 if m["sign"] == "-" else 1)
        hi_sign = m["hisign"] or (m["sign"] if m["sign"] == "-" else "")
        hi = float(m["hi"]) * (-1 if hi_sign == "-" else 1) if m["hi"] else lo
        out.append((lo, hi))
    return out


def _db_values(line: str) -> list[tuple[float, float, re.Match[str]]]:
    out: list[tuple[float, float, re.Match[str]]] = []
    for m in _DB_VALUE_RE.finditer(line):
        k = -1 if m["sign"] == "-" else 1
        lo, hi = (m["lo"], m["hi"]) if m["lo"] else (m["one"], m["one"])
        out.append((float(lo) * k, float(hi) * k, m))
    return out


def _fmt_num(v: float) -> str:
    return f"{v:g}"


def _fmt_db_value(lo: float, hi: float, sign_hint: str | None) -> str:
    neg = lo < 0 and hi < 0
    sign = "-" if neg else ("+" if sign_hint else "")
    a, b = (abs(lo), abs(hi)) if neg else (lo, hi)
    body = _fmt_num(a) if a == b else f"({_fmt_num(a)}-{_fmt_num(b)})"
    return sign + body


def _reroll_tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z]+", text.lower())
    return {w for w in words if len(w) >= 3 and w not in _REROLL_STOPWORDS}


def extract_rerolled_unique_mods(
    delta: Patch10Delta | None,
    *,
    unique_rolls: Mapping[str, Mapping[str, Sequence[str]]] | None = None,
) -> list[tuple[str, str]]:
    """Extract `(new clause, previous clause)` value rerolls (`Now has X (previously Y)`)."""
    if (
        delta is None
        or delta.entity_type != "unique"
        or delta.change_type == "removed"
        or delta.renamed_from
        or _norm_key(delta.name) in _resolve_unique_rolls_map(unique_rolls)
    ):
        return []
    out: list[tuple[str, str]] = []
    for raw_line in delta.details:
        line = _EXISTING_ITEMS_PAREN_RE.sub("", raw_line.strip())
        last = 0
        for m in _REROLL_PREV_RE.finditer(line):
            head = line[last : m.start()]
            last = m.end()
            if m.group(2).lower() == "were":
                continue
            shared = bool(m.group(1) or m.group(3))
            cut_re = _REROLL_CLAUSE_CUT_RE if shared else _REROLL_BOUNDARY_RE
            cuts = [b.end() for b in cut_re.finditer(head)]
            segment = head[cuts[-1] if cuts else 0 :].strip()
            parts = _REROLL_AND_SPLIT_RE.split(segment) if shared else [segment]
            prev = m.group(4).strip()
            for part in parts:
                clause = _REROLL_LEAD_RE.sub("", part.strip()).strip()
                if clause and _note_values(clause) and _note_values(prev):
                    out.append((clause, prev))
    return out


def _swap_db_values(
    line: str, got: list[tuple[float, float, re.Match[str]]], values: list[tuple[float, float]]
) -> str:
    parts, pos = [], 0
    for (_lo, _hi, gm), value in zip(got, values, strict=True):
        parts.append(line[pos : gm.start()])
        parts.append(_fmt_db_value(*value, gm["sign"] is not None))
        pos = gm.end()
    parts.append(line[pos:])
    return "".join(parts)


def _apply_unique_rerolls(explicits: list[str], rerolls: Sequence[tuple[str, str]]) -> list[str]:
    merged = list(explicits)
    for clause, prev in rerolls:
        new_vals, old_vals = _note_values(clause), _note_values(prev)
        prev_has_text = bool(_reroll_tokens(_NOTE_VALUE_RE.sub(" ", prev)))
        want = _reroll_tokens(clause)
        best: list[tuple[float, int, str]] = []
        for idx, existing in enumerate(merged):
            got = _db_values(existing)
            if prev_has_text and _norm_mod_signature(existing) == _norm_mod_signature(prev):
                if len(got) == len(new_vals) and _reroll_tokens(existing) == want:
                    rewritten = _swap_db_values(existing, got, new_vals)
                else:
                    vals = iter(new_vals)
                    rewritten = _NOTE_VALUE_RE.sub(
                        lambda nm, it=vals: _fmt_db_value(*next(it), nm["sign"] == "+"), clause
                    )
                best.append((2.0, idx, rewritten))
                continue
            if len(got) != len(new_vals) or len(old_vals) > len(new_vals) or not want:
                continue
            coverage = len(want & _reroll_tokens(existing)) / len(want)
            if coverage < _REROLL_MIN_COVERAGE:
                continue
            span = len(old_vals)
            for k in range(len(new_vals) - span + 1):
                cur = [(lo, hi) for lo, hi, _ in got]
                if cur[k : k + span] != old_vals or (
                    cur[:k] + cur[k + span :] != new_vals[:k] + new_vals[k + span :]
                ):
                    continue
                best.append((coverage, idx, _swap_db_values(existing, got, new_vals)))
                break
        best.sort(key=lambda t: -t[0])
        if best and (len(best) == 1 or best[0][0] > best[1][0]):
            merged[best[0][1]] = best[0][2]
    return merged


def _fmt_note_value(value: tuple[float, float], plus: bool) -> str:
    lo, hi = value
    sign = "+" if plus and lo >= 0 else ""
    if lo == hi:
        return f"{sign}{_fmt_num(lo)}"
    return f"{_fmt_num(lo)} to {_fmt_num(hi)}" if lo < 0 else f"{sign}{_fmt_num(lo)}-{_fmt_num(hi)}"


def rollback_unique_1_0_rerolls(
    explicits: Sequence[str],
    delta: Patch10Delta | None,
    *,
    unique_rolls: Mapping[str, Mapping[str, Sequence[str]]] | None = None,
) -> list[str]:
    """Inverse of the 1.0 reroll merge: restore `(previously ...)` values for pre-1.0 epochs."""
    pairs: list[tuple[str, str]] = []
    for clause, prev in extract_rerolled_unique_mods(delta, unique_rolls=unique_rolls):
        old_vals, n_new = _note_values(prev), len(_note_values(clause))
        if len(old_vals) > n_new:
            continue
        k = _rollback_offset(clause, prev, len(old_vals), n_new)
        pos = iter(range(n_new))

        def restore(m: re.Match[str], pos=pos, k=k, old_vals=old_vals) -> str:
            j = next(pos)
            if k <= j < k + len(old_vals):
                return _fmt_note_value(old_vals[j - k], m["sign"] == "+")
            return m.group(0)

        pairs.append((_NOTE_VALUE_RE.sub(restore, clause), clause))
    return _apply_unique_rerolls(list(explicits), pairs)


def _rollback_offset(clause: str, prev: str, n_old: int, n_new: int) -> int:
    """Position of the abbreviated `(previously ...)` values inside the current clause.

    `(previously 3%)` replaces the first value; `(previously every 2-3 times ...)` replaces the
    value preceded by the same word ("every") in the current clause.
    """
    first = _NOTE_VALUE_RE.search(prev)
    lead = re.findall(r"[a-z]+", prev[: first.start()].lower()) if first else []
    if lead:
        for k, vm in enumerate(_NOTE_VALUE_RE.finditer(clause)):
            if k + n_old <= n_new and re.findall(r"[a-z]+", clause[: vm.start()].lower())[-1:] == [
                lead[-1]
            ]:
                return k
    return 0


def merge_unique_1_0_delta_mods(
    name: str,
    explicits: Sequence[str],
    *,
    delta: Patch10Delta | None = None,
    db: GamedataDB | None = None,
    unique_rolls: Mapping[str, Mapping[str, Sequence[str]]] | None = None,
) -> list[str]:
    """Merge verified `unique_rolls` or patch-delta removals/additions into `explicits`."""
    rolls_map = _resolve_unique_rolls_map(unique_rolls)
    rolls = rolls_map.get(_norm_key(name))
    if rolls and "explicits" in rolls:
        return list(rolls["explicits"])

    resolved_delta = (
        delta if delta is not None else lookup_1_0_delta(name, entity_type="unique", db=db)
    )
    removed = extract_removed_unique_mods(resolved_delta, unique_rolls=rolls_map)
    extra = extract_added_unique_mods(resolved_delta, unique_rolls=rolls_map)
    explicits = _apply_unique_rerolls(
        list(explicits), extract_rerolled_unique_mods(resolved_delta, unique_rolls=rolls_map)
    )
    if not removed and not extra:
        return list(explicits)

    removed_sigs = [s for s in (_norm_mod_signature(r) for r in removed) if s]
    merged: list[str] = []
    for existing_mod in explicits:
        esig = _norm_mod_signature(existing_mod)
        if any((esig == rsig) or (len(rsig) >= 8 and rsig in esig) for rsig in removed_sigs):
            continue
        merged.append(existing_mod)

    existing_sigs = {_norm_mod_signature(m) for m in merged}
    for cand in extra:
        sig = _norm_mod_signature(cand)
        if sig and sig not in existing_sigs:
            existing_sigs.add(sig)
            merged.append(cand)
    return merged


@lru_cache(maxsize=1)
def item_renames() -> dict[str, str]:
    """Legacy market and filter tokens mapped to current client item names."""
    return {
        "ancient greatblade": "Chieftain Sword",
        **get_1_0_rename_map("base_item"),
        **get_1_0_rename_map("augment"),
    }
