# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Offline PoE2 RPN sub-skill exact support compatibility matcher and reverse lookup."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from pydantic import Field

from poe2brain.config import POE2_PATCH
from poe2brain.i18n.resolver import translate_query
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.zh_aliases import contains_cjk, resolve_fuzzy_zh_candidates
from poe2brain.models.common import Poe2Model

_STRIP_SUPPORT_RE = re.compile(r"\s+support$", re.IGNORECASE)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]")


def _fold_text(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch)
    ).casefold().strip()


@dataclass(frozen=True, slots=True)
class SkillEffectSpec:
    skill_id: str
    name: str
    is_support: bool
    skill_types: frozenset[str]
    minion_skill_types: frozenset[str]
    require_skill_types: tuple[str, ...]
    exclude_skill_types: tuple[str, ...]
    add_skill_types: tuple[str, ...]
    cannot_be_supported: bool = False
    ignore_minion_types: bool = False
    support_gems_only: bool = False
    is_trigger: bool = False
    hide_from_sidebar: bool = False
    has_stat_sets: bool = True
    is_lineage: bool = False
    is_legacy: bool = False
    is_hidden: bool = False
    from_item: bool = False
    from_tree: bool = False
    color: int | None = None


@dataclass(frozen=True, slots=True)
class GemEffectRecord:
    gem_id: str
    pob_gem_id: str
    gem_name: str
    is_support_gem: bool
    support_tier: int | None
    gem_families: tuple[str, ...]
    is_lineage: bool
    is_kalguuran: bool
    is_live_poe2: bool
    effects: tuple[SkillEffectSpec, ...]

    @property
    def active_parts(self) -> tuple[SkillEffectSpec, ...]:
        """Active/sub-skill granted effects eligible for support matching (PoB2 CalcSetup)."""
        eligible = tuple(
            eff
            for eff in self.effects
            if not eff.is_support and not eff.hide_from_sidebar and eff.has_stat_sets
        )
        if eligible:
            return eligible
        return tuple(eff for eff in self.effects if not eff.is_support)

    @property
    def primary_support(self) -> SkillEffectSpec | None:
        for eff in self.effects:
            if eff.is_support:
                return eff
        return None


class SkillPartInfo(Poe2Model):
    part_index: int
    skill_id: str
    name: str
    skill_types: list[str] = Field(default_factory=list)
    minion_skill_types: list[str] = Field(default_factory=list)
    cannot_be_supported: bool = False


class OfflineSupportMatch(Poe2Model):
    gem_id: str
    name: str
    support_tier: int | None = None
    is_lineage: bool = False
    is_kalguuran: bool = False
    obtainable: bool = True
    gem_families: list[str] = Field(default_factory=list)
    matched_parts: list[int] = Field(default_factory=list)
    matched_part_names: list[str] = Field(default_factory=list)
    require_expression: str = ""
    exclude_expression: str = ""
    add_skill_types: list[str] = Field(default_factory=list)


class SkillSupportsReport(Poe2Model):
    patch: str = POE2_PATCH
    query: str
    skill_name: str
    gem_id: str
    obtainable: bool = True
    resolved_from: str | None = None
    parts: list[SkillPartInfo] = Field(default_factory=list)
    part_filter: str | None = None
    with_supports: list[str] = Field(default_factory=list)
    include_unobtainable: bool = False
    total_compatible: int = 0
    count: int = 0
    excluded_unobtainable_count: int = 0
    supports: list[OfflineSupportMatch] = Field(default_factory=list)
    warning: str | None = None


class ReverseSkillMatch(Poe2Model):
    gem_id: str
    name: str
    obtainable: bool = True
    matched_parts: list[int] = Field(default_factory=list)
    matched_part_names: list[str] = Field(default_factory=list)
    total_parts: int = 1


class ReverseSupportReport(Poe2Model):
    patch: str = POE2_PATCH
    query: str
    support_name: str
    gem_id: str
    support_tier: int | None = None
    is_lineage: bool = False
    is_kalguuran: bool = False
    obtainable: bool = True
    filtered_unobtainable: bool = False
    resolved_from: str | None = None
    gem_families: list[str] = Field(default_factory=list)
    require_skill_types: list[str] = Field(default_factory=list)
    exclude_skill_types: list[str] = Field(default_factory=list)
    add_skill_types: list[str] = Field(default_factory=list)
    require_expression: str = ""
    exclude_expression: str = ""
    ignore_minion_types: bool = False
    include_unobtainable: bool = False
    total_compatible: int = 0
    count: int = 0
    skills: list[ReverseSkillMatch] = Field(default_factory=list)
    warning: str | None = None


def evaluate_skill_type_rpn(
    expr: Sequence[str],
    skill_types: Collection[str],
    minion_types: Collection[str] | None = None,
) -> bool:
    """Evaluate a PoE2 postfix (RPN) skill-type expression.

    Implements stack semantics matching PoE2 / PoB2 `doesTypeExpressionMatch`:
    - `OR`: pops two booleans and pushes `left or right`.
    - `AND`: pops two booleans and pushes `left and right`.
    - `NOT`: negates the top boolean on the stack.
    - Any skill-type token: pushes `True` if present in `skill_types` (or `minion_types`).
    - Implicit top-level OR: returns `True` if any item remaining on the stack is `True`
      (empty expression evaluates to `False`).
    """
    if not expr:
        return False
    skill_set = skill_types if isinstance(skill_types, (set, frozenset)) else frozenset(skill_types)
    minion_set: frozenset[str] | set[str] | None
    if minion_types is None:
        minion_set = None
    elif isinstance(minion_types, (set, frozenset)):
        minion_set = minion_types
    else:
        minion_set = frozenset(minion_types)
    stack: list[bool] = []
    for token in expr:
        if token == "OR":
            right = stack.pop() if stack else False
            left = stack.pop() if stack else False
            stack.append(left or right)
        elif token == "AND":
            right = stack.pop() if stack else False
            left = stack.pop() if stack else False
            stack.append(left and right)
        elif token == "NOT":
            top = stack.pop() if stack else False
            stack.append(not top)
        else:
            matched = token in skill_set or (minion_set is not None and token in minion_set)
            stack.append(matched)
    return any(stack)


def format_skill_type_expression(expr: Sequence[str]) -> str:
    """Render an RPN skill-type expression into a deterministic human-readable infix string."""
    if not expr:
        return ""
    stack: list[str] = []
    for token in expr:
        if token == "NOT":
            if stack:
                stack[-1] = f"not {stack[-1]}"
            else:
                stack.append("not ?")
        elif token in ("AND", "OR"):
            right = stack.pop() if stack else "?"
            left = stack.pop() if stack else "?"
            op = " and " if token == "AND" else " or "
            stack.append(f"({left}{op}{right})")
        else:
            stack.append(token)
    return " or ".join(stack)


def can_support_effect(
    support: SkillEffectSpec,
    effect: SkillEffectSpec,
    *,
    extra_skill_types: Collection[str] | None = None,
    is_gem: bool = True,
    is_player_actor: bool = True,
) -> bool:
    """Return True if `support` can legally support `effect` under PoE2 RPN rules."""
    if effect.cannot_be_supported:
        return False
    if support.support_gems_only and not is_gem:
        return False
    if support.from_item and support.is_support and effect.from_item:
        return False
    if support.is_trigger and not is_player_actor:
        return False

    effective_types = (
        effect.skill_types | frozenset(extra_skill_types)
        if extra_skill_types
        else effect.skill_types
    )
    effective_minion_types = (
        None if support.ignore_minion_types else (effect.minion_skill_types or None)
    )

    if support.exclude_skill_types and evaluate_skill_type_rpn(
        support.exclude_skill_types, effective_types
    ):
        return False
    if not support.require_skill_types:
        return True
    return evaluate_skill_type_rpn(
        support.require_skill_types, effective_types, effective_minion_types
    )


def resolve_effective_skill_types(
    effect: SkillEffectSpec,
    existing_supports: Sequence[SkillEffectSpec],
    *,
    is_gem: bool = True,
    is_player_actor: bool = True,
) -> frozenset[str]:
    """Two-pass fixed-point expansion of `effect.skill_types` with `addSkillTypes` from supports.

    Uses synchronous wave evaluation against each pass's type snapshot so the result is
    strictly deterministic and permutation-invariant (even when two linked supports mutually
    exclude each other's added types), while preserving multi-pass retry when support A adds
    a skill type required by support B.
    """
    if not existing_supports:
        return effect.skill_types
    effective = set(effect.skill_types)
    remaining = list(existing_supports)
    while remaining:
        snapshot = frozenset(effective)
        accepted_additions: set[str] = set()
        next_remaining: list[SkillEffectSpec] = []
        for sup in remaining:
            if can_support_effect(
                sup,
                effect,
                extra_skill_types=snapshot,
                is_gem=is_gem,
                is_player_actor=is_player_actor,
            ):
                if sup.add_skill_types:
                    accepted_additions.update(sup.add_skill_types)
            else:
                next_remaining.append(sup)
        before = len(effective)
        effective.update(accepted_additions)
        if len(effective) == before:
            break
        remaining = next_remaining
    return frozenset(effective)


def diagnose_support_for_effect(
    support: SkillEffectSpec,
    effect: SkillEffectSpec,
    *,
    extra_skill_types: Collection[str] | None = None,
    is_gem: bool = True,
    is_player_actor: bool = True,
) -> tuple[bool, str | None]:
    """Return `(compatible, reason)` explaining why a support does or does not apply."""
    if effect.cannot_be_supported:
        return False, "cannot_be_supported"
    if support.support_gems_only and not is_gem:
        return False, "requires_socketed_skill_gem"
    if support.from_item and support.is_support and effect.from_item:
        return False, "item_support_cannot_support_item_skill"
    if support.is_trigger and not is_player_actor:
        return False, "requires_player_skill"
    effective_types = (
        effect.skill_types | frozenset(extra_skill_types)
        if extra_skill_types
        else effect.skill_types
    )
    effective_minion_types = (
        None if support.ignore_minion_types else (effect.minion_skill_types or None)
    )
    if support.exclude_skill_types and evaluate_skill_type_rpn(
        support.exclude_skill_types, effective_types
    ):
        excl_expr = format_skill_type_expression(support.exclude_skill_types)
        return False, f"excluded_skill_type: {excl_expr}"
    if support.require_skill_types and not evaluate_skill_type_rpn(
        support.require_skill_types, effective_types, effective_minion_types
    ):
        req_expr = format_skill_type_expression(support.require_skill_types)
        return False, f"unsupported_skill_type: requires {req_expr}"
    return True, None


@dataclass(frozen=True, slots=True)
class _SupportMatcherIndex:
    available: bool
    active_gems: tuple[GemEffectRecord, ...]
    support_gems: tuple[GemEffectRecord, ...]
    active_by_key: dict[str, GemEffectRecord]
    support_by_key: dict[str, GemEffectRecord]
    known_active_by_key: dict[str, tuple[str, str]]
    known_support_by_key: dict[str, tuple[str, str]]


@lru_cache(maxsize=4)
def _load_index(path: Path, mtime_ns: int) -> _SupportMatcherIndex:
    del mtime_ns
    with GamedataDB(path, auto_sync=False) as db:
        tables = {
            str(r["name"])
            for r in db.query_all("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if not {"skill_effect_types", "gem_granted_effects"} <= tables:
            return _SupportMatcherIndex(False, (), (), {}, {}, {}, {})

        eff_rows = db.query_all("SELECT * FROM skill_effect_types")
        ge_rows = db.query_all(
            "SELECT * FROM gem_granted_effects ORDER BY gem_id ASC, effect_order ASC"
        )
        gem_catalog_rows = (
            db.query_all("SELECT id, name, gem_kind, alias_ids_json, is_live_poe2 FROM gems")
            if "gems" in tables
            else []
        )

    aliases_by_gem_id: dict[str, list[str]] = {}
    known_active_by_key: dict[str, tuple[str, str]] = {}
    known_support_by_key: dict[str, tuple[str, str]] = {}
    known_active_live: dict[str, bool] = {}
    known_support_live: dict[str, bool] = {}

    def _index_known_gem(
        target: dict[str, tuple[str, str]],
        live_map: dict[str, bool],
        gem_id: str,
        gem_name: str,
        aliases: list[str],
        is_live: bool,
    ) -> None:
        def _put_known(key: str) -> None:
            if not key:
                return
            if key not in target or (is_live and not live_map.get(key, False)):
                target[key] = (gem_name, gem_id)
                live_map[key] = is_live

        folded = _fold_text(gem_name)
        _put_known(folded)
        _put_known(_NON_ALNUM_RE.sub("", folded))
        for ident in (gem_id, *aliases):
            low = ident.casefold()
            _put_known(low)
            tail = low.rsplit("/", 1)[-1]
            if tail.startswith(("supportgem", "skillgem")):
                stem = tail.removeprefix("supportgem").removeprefix("skillgem")
                _put_known(stem)
                if tail.startswith("skillgem") and stem.endswith("support"):
                    _put_known(stem.removesuffix("support"))

    for row in gem_catalog_rows:
        gid = str(row["id"])
        gname = str(row["name"])
        gkind = str(row["gem_kind"])
        is_live = bool(row["is_live_poe2"])
        try:
            aliases = [str(a) for a in json.loads(row["alias_ids_json"] or "[]")]
        except (TypeError, ValueError):
            aliases = []
        aliases_by_gem_id[gid] = aliases
        if gkind in ("support", "lineage_support"):
            _index_known_gem(known_support_by_key, known_support_live, gid, gname, aliases, is_live)
        else:
            _index_known_gem(known_active_by_key, known_active_live, gid, gname, aliases, is_live)

    effects_by_id: dict[str, SkillEffectSpec] = {}
    for row in eff_rows:
        sid = str(row["skill_id"])
        effects_by_id[sid] = SkillEffectSpec(
            skill_id=sid,
            name=str(row["name"]),
            is_support=bool(row["is_support"]),
            skill_types=frozenset(json.loads(row["skill_types_json"] or "[]")),
            minion_skill_types=frozenset(json.loads(row["minion_skill_types_json"] or "[]")),
            require_skill_types=tuple(json.loads(row["require_skill_types_json"] or "[]")),
            exclude_skill_types=tuple(json.loads(row["exclude_skill_types_json"] or "[]")),
            add_skill_types=tuple(json.loads(row["add_skill_types_json"] or "[]")),
            cannot_be_supported=bool(row["cannot_be_supported"]),
            ignore_minion_types=bool(row["ignore_minion_types"]),
            support_gems_only=bool(row["support_gems_only"]),
            is_trigger=bool(row["is_trigger"]),
            hide_from_sidebar=bool(row["hide_from_sidebar"]),
            has_stat_sets=bool(row["has_stat_sets"]),
            is_lineage=bool(row["is_lineage"]),
            is_legacy=bool(row["is_legacy"]),
            is_hidden=bool(row["is_hidden"]),
            from_item=bool(row["from_item"]),
            from_tree=bool(row["from_tree"]),
            color=int(row["color"]) if row["color"] is not None else None,
        )

    grouped: dict[str, list[object]] = {}
    for row in ge_rows:
        grouped.setdefault(str(row["gem_id"]), []).append(row)

    active_gems: list[GemEffectRecord] = []
    support_gems: list[GemEffectRecord] = []
    for gem_id, rows in grouped.items():
        first = rows[0]
        eff_specs = tuple(
            effects_by_id[str(r["skill_id"])]
            for r in rows
            if str(r["skill_id"]) in effects_by_id
        )
        if not eff_specs:
            continue
        rec = GemEffectRecord(
            gem_id=gem_id,
            pob_gem_id=str(first["pob_gem_id"]),
            gem_name=str(first["gem_name"]),
            is_support_gem=bool(first["is_support_gem"]),
            support_tier=int(first["support_tier"]) if first["support_tier"] is not None else None,
            gem_families=tuple(json.loads(first["gem_families_json"] or "[]")),
            is_lineage=bool(first["is_lineage"]),
            is_kalguuran=bool(first["is_kalguuran"]),
            is_live_poe2=bool(first["is_live_poe2"]),
            effects=eff_specs,
        )
        if rec.is_support_gem:
            if rec.primary_support is not None:
                support_gems.append(rec)
        else:
            if rec.active_parts:
                active_gems.append(rec)

    active_gems.sort(key=lambda r: (0 if r.is_live_poe2 else 1, r.gem_name.casefold(), r.gem_id))
    support_gems.sort(key=lambda r: (0 if r.is_live_poe2 else 1, r.gem_name.casefold(), r.gem_id))

    def _build_lookup(records: list[GemEffectRecord]) -> dict[str, GemEffectRecord]:
        mapping: dict[str, GemEffectRecord] = {}

        def _put(key: str, rec: GemEffectRecord) -> None:
            if not key:
                return
            prev = mapping.get(key)
            if prev is None:
                mapping[key] = rec
            elif rec.is_live_poe2 and not prev.is_live_poe2:
                mapping[key] = rec

        for rec in records:
            folded = _fold_text(rec.gem_name)
            _put(folded, rec)
            _put(_NON_ALNUM_RE.sub("", folded), rec)
            for ident in (rec.gem_id, rec.pob_gem_id, *aliases_by_gem_id.get(rec.gem_id, ())):
                low = ident.casefold()
                _put(low, rec)
                tail = low.rsplit("/", 1)[-1]
                if tail.startswith(("supportgem", "skillgem")):
                    stem = tail.removeprefix("supportgem").removeprefix("skillgem")
                    _put(stem, rec)
                    if tail.startswith("skillgem") and stem.endswith("support"):
                        _put(stem.removesuffix("support"), rec)
        return mapping

    return _SupportMatcherIndex(
        available=True,
        active_gems=tuple(active_gems),
        support_gems=tuple(support_gems),
        active_by_key=_build_lookup(active_gems),
        support_by_key=_build_lookup(support_gems),
        known_active_by_key=known_active_by_key,
        known_support_by_key=known_support_by_key,
    )


def has_offline_rpn_tables(db: GamedataDB) -> bool:
    """Return True if `db` contains the synced RPN support matching tables."""
    path = db.ensure_db()
    return _load_index(path, path.stat().st_mtime_ns).available


def _resolve_gem_record(
    db: GamedataDB,
    raw_query: str,
    lookup: dict[str, GemEffectRecord],
    *,
    known_lookup: dict[str, tuple[str, str]] | None = None,
    kind_label: str,
) -> tuple[GemEffectRecord, str | None]:
    orig_raw = raw_query.strip()
    if not orig_raw:
        raise LookupError(f"{kind_label} query cannot be empty.")

    q = translate_query(db, orig_raw, "gem")
    if q == orig_raw and contains_cjk(orig_raw):
        skill_cands = resolve_fuzzy_zh_candidates(orig_raw, category="skill")
        if len(skill_cands) == 1:
            q = skill_cands[0][1]
        elif len(skill_cands) > 1:
            opts = ", ".join(f"{zh} ({en})" for zh, en in skill_cands[:5])
            raise LookupError(
                f"Ambiguous Chinese {kind_label.lower()} alias {orig_raw!r}; matches: {opts}."
            )

    q_norm = q.replace("\u2019", "'").strip()
    stripped_sup = _STRIP_SUPPORT_RE.sub("", q_norm).strip()
    tiered = tuple(f"{stripped_sup} {n}" for n in ("I", "II", "III"))

    candidates: list[str] = [
        q_norm.casefold(),
        _fold_text(q_norm),
        _fold_text(stripped_sup),
        *(_fold_text(t) for t in tiered),
        _NON_ALNUM_RE.sub("", _fold_text(stripped_sup)),
    ]
    if "/gems/" in q_norm.casefold():
        candidates.append(q_norm.casefold().replace("/gems/", "/gem/"))
    elif "/gem/" in q_norm.casefold():
        candidates.append(q_norm.casefold().replace("/gem/", "/gems/"))

    for key in candidates:
        hit = lookup.get(key)
        if hit is not None:
            resolved_from = (
                orig_raw if orig_raw.casefold() != hit.gem_name.casefold() else None
            )
            return hit, resolved_from

    if known_lookup is not None:
        for key in candidates:
            known_hit = known_lookup.get(key)
            if known_hit is not None:
                k_name, k_id = known_hit
                raise LookupError(
                    f"{kind_label} gem {k_name!r} ({k_id}) exists in the PoE2 gem catalog, "
                    "but has no offline RPN rule row in gem_granted_effects/skill_effect_types."
                )

    raise LookupError(f"Unknown {kind_label.lower()} gem {orig_raw!r} in offline PoE2 RPN catalog.")


def match_supports_for_skill(
    db: GamedataDB,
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
) -> SkillSupportsReport:
    """List all PoE2 support gems compatible with `skill_query` (and its sub-skills) offline."""
    path = db.ensure_db()
    idx = _load_index(path, path.stat().st_mtime_ns)
    if not idx.available:
        raise RuntimeError(
            "Offline RPN support tables missing in gamedata SQLite; run scripts/sync_gamedata.py."
        )

    if limit is not None and limit < 0:
        raise ValueError(f"limit must be >= 0 (or None for unlimited); got {limit}.")

    skill_rec, resolved_from = _resolve_gem_record(
        db,
        skill_query,
        idx.active_by_key,
        known_lookup=idx.known_active_by_key,
        kind_label="Active skill",
    )
    parts = skill_rec.active_parts
    num_parts = len(parts)

    def _validate_part_idx(val: int | None, flag: str) -> int | None:
        if val is None:
            return None
        if val < 1 or val > num_parts:
            part_desc = ", ".join(f"#{i + 1} {p.name}" for i, p in enumerate(parts))
            raise ValueError(
                f"{flag}={val} out of range for '{skill_rec.gem_name}' "
                f"(valid parts 1..{num_parts}: {part_desc})."
            )
        return val

    v_part = _validate_part_idx(part, "--part")
    v_only = _validate_part_idx(only_part, "--only-part")
    v_excl = _validate_part_idx(exclude_part, "--exclude-part")
    if v_part is not None and v_only is not None and v_part != v_only:
        raise ValueError("Cannot combine different --part and --only-part indices.")

    extra_support_specs: list[SkillEffectSpec] = []
    resolved_with_names: list[str] = []
    for raw_sup in with_supports or ():
        if not str(raw_sup).strip():
            continue
        sup_rec, _ = _resolve_gem_record(
            db,
            str(raw_sup),
            idx.support_by_key,
            known_lookup=idx.known_support_by_key,
            kind_label="Support",
        )
        if not sup_rec.is_live_poe2 and not include_unobtainable:
            raise ValueError(
                f"[1.0已移除/不可获取] Linked support '{sup_rec.gem_name}' is unobtainable in "
                f"PoE2 {POE2_PATCH} (pass --include-unobtainable to allow unobtainable "
                "--with-support gems)."
            )
        if sup_rec.primary_support is not None:
            extra_support_specs.append(sup_rec.primary_support)
            resolved_with_names.append(sup_rec.gem_name)

    effective_types_by_part: list[frozenset[str]] = [
        resolve_effective_skill_types(eff, extra_support_specs) for eff in parts
    ]

    part_infos = [
        SkillPartInfo(
            part_index=i + 1,
            skill_id=eff.skill_id,
            name=eff.name,
            skill_types=sorted(effective_types_by_part[i]),
            minion_skill_types=sorted(eff.minion_skill_types),
            cannot_be_supported=eff.cannot_be_supported,
        )
        for i, eff in enumerate(parts)
    ]

    filter_bits: list[str] = []
    if v_part is not None:
        filter_bits.append(f"part={v_part}")
    if v_only is not None:
        filter_bits.append(f"only_part={v_only}")
    if v_excl is not None:
        filter_bits.append(f"exclude_part={v_excl}")
    part_filter_label = ", ".join(filter_bits) if filter_bits else None

    matches: list[OfflineSupportMatch] = []
    excluded_unobtainable = 0

    for sup_rec in idx.support_gems:
        sup_eff = sup_rec.primary_support
        if sup_eff is None:
            continue
        if not include_lineage and sup_rec.is_lineage:
            continue
        s_tier = sup_rec.support_tier or 0
        if tier is not None and not (s_tier == tier or (include_lineage and sup_rec.is_lineage)):
            continue
        if max_tier is not None and not (
            (1 <= s_tier <= max_tier) or (include_lineage and sup_rec.is_lineage)
        ):
            continue

        matched_indices: list[int] = []
        matched_names: list[str] = []
        for i, eff in enumerate(parts):
            if can_support_effect(
                sup_eff, eff, extra_skill_types=effective_types_by_part[i]
            ):
                matched_indices.append(i + 1)
                matched_names.append(eff.name)

        if not matched_indices:
            continue
        if v_part is not None and v_part not in matched_indices:
            continue
        if v_only is not None and matched_indices != [v_only]:
            continue
        if v_excl is not None and v_excl in matched_indices:
            continue

        if not sup_rec.is_live_poe2 and not include_unobtainable:
            excluded_unobtainable += 1
            continue

        matches.append(
            OfflineSupportMatch(
                gem_id=sup_rec.gem_id,
                name=sup_rec.gem_name,
                support_tier=sup_rec.support_tier,
                is_lineage=sup_rec.is_lineage,
                is_kalguuran=sup_rec.is_kalguuran,
                obtainable=sup_rec.is_live_poe2,
                gem_families=list(sup_rec.gem_families),
                matched_parts=matched_indices,
                matched_part_names=matched_names,
                require_expression=format_skill_type_expression(sup_eff.require_skill_types),
                exclude_expression=format_skill_type_expression(sup_eff.exclude_skill_types),
                add_skill_types=list(sup_eff.add_skill_types),
            )
        )

    matches.sort(
        key=lambda m: (
            0 if m.obtainable else 1,
            1 if m.is_lineage else 0,
            m.support_tier if m.support_tier is not None else 99,
            m.name.casefold(),
            m.gem_id,
        )
    )
    total_compatible = len(matches)
    if limit is not None:
        matches = matches[:limit]

    warning: str | None = None
    if not skill_rec.is_live_poe2:
        warning = (
            f"[1.0已移除/不可获取] REMOVED IN PATCH {POE2_PATCH}: '{skill_rec.gem_name}' "
            "is unobtainable in live PoE2."
        )

    return SkillSupportsReport(
        patch=POE2_PATCH,
        query=skill_query,
        skill_name=skill_rec.gem_name,
        gem_id=skill_rec.gem_id,
        obtainable=skill_rec.is_live_poe2,
        resolved_from=resolved_from,
        parts=part_infos,
        part_filter=part_filter_label,
        with_supports=resolved_with_names,
        include_unobtainable=include_unobtainable,
        total_compatible=total_compatible,
        count=len(matches),
        excluded_unobtainable_count=excluded_unobtainable,
        supports=matches,
        warning=warning,
    )


def match_skills_for_support(
    db: GamedataDB,
    support_query: str,
    *,
    include_unobtainable: bool = False,
    limit: int | None = None,
) -> ReverseSupportReport:
    """Reverse support lookup: list all PoE2 active/spirit/meta skills & sub-skills compatible
    with `support_query` offline using exact RPN evaluation."""
    path = db.ensure_db()
    idx = _load_index(path, path.stat().st_mtime_ns)
    if not idx.available:
        raise RuntimeError(
            "Offline RPN support tables missing in gamedata SQLite; run scripts/sync_gamedata.py."
        )

    if limit is not None and limit < 0:
        raise ValueError(f"limit must be >= 0 (or None for unlimited); got {limit}.")

    sup_rec, resolved_from = _resolve_gem_record(
        db,
        support_query,
        idx.support_by_key,
        known_lookup=idx.known_support_by_key,
        kind_label="Support",
    )
    sup_eff = sup_rec.primary_support
    assert sup_eff is not None

    req_expr = format_skill_type_expression(sup_eff.require_skill_types)
    exc_expr = format_skill_type_expression(sup_eff.exclude_skill_types)

    if not sup_rec.is_live_poe2 and not include_unobtainable:
        warn_msg = (
            f"[1.0已移除/不可获取] REMOVED IN PATCH {POE2_PATCH}: '{sup_rec.gem_name}' was "
            f"removed or is unobtainable in PoE2 {POE2_PATCH} (filtered by default; pass "
            "--include-unobtainable to inspect reverse matches)."
        )
        return ReverseSupportReport(
            patch=POE2_PATCH,
            query=support_query,
            support_name=sup_rec.gem_name,
            gem_id=sup_rec.gem_id,
            support_tier=sup_rec.support_tier,
            is_lineage=sup_rec.is_lineage,
            is_kalguuran=sup_rec.is_kalguuran,
            obtainable=False,
            filtered_unobtainable=True,
            resolved_from=resolved_from,
            gem_families=list(sup_rec.gem_families),
            require_skill_types=list(sup_eff.require_skill_types),
            exclude_skill_types=list(sup_eff.exclude_skill_types),
            add_skill_types=list(sup_eff.add_skill_types),
            require_expression=req_expr,
            exclude_expression=exc_expr,
            ignore_minion_types=sup_eff.ignore_minion_types,
            include_unobtainable=False,
            total_compatible=0,
            count=0,
            skills=[],
            warning=warn_msg,
        )

    skill_matches: list[ReverseSkillMatch] = []
    for skill_rec in idx.active_gems:
        if not skill_rec.is_live_poe2 and not include_unobtainable:
            continue
        parts = skill_rec.active_parts
        matched_indices: list[int] = []
        matched_names: list[str] = []
        for i, eff in enumerate(parts):
            if can_support_effect(sup_eff, eff):
                matched_indices.append(i + 1)
                matched_names.append(eff.name)
        if matched_indices:
            skill_matches.append(
                ReverseSkillMatch(
                    gem_id=skill_rec.gem_id,
                    name=skill_rec.gem_name,
                    obtainable=skill_rec.is_live_poe2,
                    matched_parts=matched_indices,
                    matched_part_names=matched_names,
                    total_parts=len(parts),
                )
            )

    skill_matches.sort(
        key=lambda m: (0 if m.obtainable else 1, m.name.casefold(), m.gem_id)
    )
    total_compatible = len(skill_matches)
    if limit is not None:
        skill_matches = skill_matches[:limit]

    warning: str | None = None
    if not sup_rec.is_live_poe2:
        warning = (
            f"[1.0已移除/不可获取] HISTORICAL/UNOBTAINABLE IN PATCH {POE2_PATCH}: "
            f"'{sup_rec.gem_name}' can no longer be obtained in live PoE2 {POE2_PATCH} "
            "(shown via --include-unobtainable)."
        )

    return ReverseSupportReport(
        patch=POE2_PATCH,
        query=support_query,
        support_name=sup_rec.gem_name,
        gem_id=sup_rec.gem_id,
        support_tier=sup_rec.support_tier,
        is_lineage=sup_rec.is_lineage,
        is_kalguuran=sup_rec.is_kalguuran,
        obtainable=sup_rec.is_live_poe2,
        filtered_unobtainable=False,
        resolved_from=resolved_from,
        gem_families=list(sup_rec.gem_families),
        require_skill_types=list(sup_eff.require_skill_types),
        exclude_skill_types=list(sup_eff.exclude_skill_types),
        add_skill_types=list(sup_eff.add_skill_types),
        require_expression=req_expr,
        exclude_expression=exc_expr,
        ignore_minion_types=sup_eff.ignore_minion_types,
        include_unobtainable=include_unobtainable,
        total_compatible=total_compatible,
        count=len(skill_matches),
        skills=skill_matches,
        warning=warning,
    )
