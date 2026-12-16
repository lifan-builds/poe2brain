# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Data-driven Softcore Trade mechanical leverage & combo sleeper scanner.

Cross-references patch-note deltas (`patch_1_0_deltas`) against raw SQLite
`skill_mechanics`, `gems` (including `additionalGrantedEffectId*` quality and
alternate-quality stats), `uniques`, and passive-tree ascendancy notables to
surface under-modeled skill combos and accessible build-enabling uniques —
with zero ladder data and zero hardcoded skill/unique/ascendancy whitelists.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from pydantic import Field

from poe2brain.config import POE2_PATCH, get_gamedata_db_path, get_gamedata_patch
from poe2brain.knowledge.day0 import _UNIQUE_ENABLER_PATTERNS
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.inspectors.uniques import _resolve_unique_drop_meta
from poe2brain.knowledge.patch_deltas import (
    Patch10Delta,
    extract_added_unique_mods,
    load_1_0_deltas,
    merge_unique_1_0_delta_mods,
)
from poe2brain.models.common import Poe2Model
from poe2brain.pob.audit_synergies import detect_unmodeled_combo_factors

SleeperScanCategory = Literal["all", "skills", "combos", "uniques"]

_ALT_QUALITY_NOTABLE_RE = re.compile(
    r"(?:gem\s+quality\s+grants|secondary\s+quality|alternate\s+quality)",
    re.IGNORECASE,
)
_FASTER_TO_MORE_RAPIDLY_RE = re.compile(
    r"\bmore\s+rapidly\b[^.;]*?\((?:previously|was)\b[^)]*\bfaster\b",
    re.IGNORECASE,
)
_INCREASED_TO_MORE_RE = re.compile(
    r"\b\d+(?:[–-]\d+)?%\s+more\b[^.;]*?\((?:previously|was)\b[^)]*\bincreased\b",
    re.IGNORECASE,
)
_RESOURCE_COST_CUT_RE = re.compile(
    r"(?:now\s+)?(?:consumes?|costs?|requires?|reserves?)\s+(\d+(?:\.\d+)?)\s+"
    r"([a-z][a-z ]{1,20}?)\s*\((?:previously|was)\s+(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_COOLDOWN_CUT_RE = re.compile(
    r"(?:no\s+longer\s+has\s+a\s+cooldown|"
    r"cooldown(?:\s+time)?\s+has\s+been\s+removed|"
    r"cooldown(?:\s+time)?\s+is\s+now\s+(\d+(?:\.\d+)?)\s*s(?:econds?)?\s*"
    r"\((?:previously|was)\s+(\d+(?:\.\d+)?))",
    re.IGNORECASE,
)
_ALT_Q_EXTRA_PROJ_RE = re.compile(
    r"(?:base_number_of_projectiles|number_of_additional_projectiles|"
    r"additional\s+(?:projectiles?|fragments?|bolts?|arrows?)|"
    r"projectiles?:\s*[+-]?0?\.\d+\s+per\s+1%\s+quality)",
    re.IGNORECASE,
)
_ALT_Q_EXPOSURE_PEN_RE = re.compile(
    r"(?:exposure|penetrates?|enemy_.*_resistance|resistance\s+modifier)",
    re.IGNORECASE,
)
_ALT_Q_MORE_MULT_RE = re.compile(
    r"(?:\b\d+(?:\.\d+)?%\s+more\b|_\+%_final\b)",
    re.IGNORECASE,
)
_GROUND_INHERIT_RE = re.compile(
    r"adds?\s+(\d+)%\s+of\s+this\s+(?:attack|skill|spell)'?s?\s+([a-z]+)\s+damage\b"
    r"[^\n;]*?\bto\s+the\s+(ignite|burn|chill|shock|poison|ground)",
    re.IGNORECASE,
)
_GROUND_INHERIT_PERMYRIAD_RE = re.compile(
    r"_([a-z]+)_damage_permyriad_to_add_as_unscalable_damage_to_[a-z0-9_]*?"
    r"(ignite|burn|chill|shock|poison|ground):\s*(\d+)",
    re.IGNORECASE,
)
_ELEMENTS: frozenset[str] = frozenset({"fire", "cold", "lightning", "chaos", "physical"})
_INSTANT_FLASK_RE = re.compile(r"recovery\s+from\s+flasks\s+is\s+instant", re.IGNORECASE)
_OVERFLOW_LIFE_ES_RE = re.compile(
    r"(?:recovered\s+from\s+flasks\s+can\s+overflow|"
    r"regeneration\s+can\s+overflow|"
    r"can\s+overflow\s+maximum\s+(?:life|energy\s+shield))",
    re.IGNORECASE,
)
_RESIST_INVERT_OR_IGNORE_RE = re.compile(
    r"(?:invert.*elemental\s+resistances|ignore\s+enemy.*elemental\s+resistances)",
    re.IGNORECASE,
)
_KEYSTONE_OR_SKILL_GRANT_RE = re.compile(
    r"^(?:Grants\s+Skill:\s+\S+|Avatar\s+of\s+Fire|Blood\s+Magic|Whispers\s+of\s+Doom|"
    r"Ignore\s+Strength\s+requirements\b)",
    re.IGNORECASE,
)
_SUPPORT_KINDS: frozenset[str] = frozenset({"support", "lineage_support"})
# Generic support-gem rule rewrites: (signal, weight, pattern over description + stat lines).
_SUPPORT_SIGNAL_RULES: tuple[tuple[str, float, re.Pattern[str]], ...] = tuple(
    (sig, w, re.compile(p, re.IGNORECASE))
    for sig, w, p in (
        (
            "support_repeat_multicast",
            2.5,
            r"\b(?:echo(?:es)?|repeat(?:s|ing)?|cascade|seal(?:s|ing)?)\b",
        ),
        (
            "support_limit_bypass",
            3.5,
            r"\bignore (?:the )?(?:usual )?[\w ]*?limit\b|\bincreas\w* (?:their|its) limit\b",
        ),
        ("support_level_scaling", 2.5, r"\bmany additional levels\b|\bincreasing the level\b"),
        (
            "support_rule_rewrite",
            3.0,
            r"\bas inverted\b|\bcontribute to\b|\binstead of\b|\binstead\b",
        ),
        ("support_ground_creation", 2.0, r"\bcreate (?:an? )?areas?\b|\bground\b|\bfissures?\b"),
        ("support_mark_enabler", 1.5, r"\bmark(?:s|ed)?\b"),
    )
)


_TRIGGER_WORD_RE = re.compile(r"\btrigger(?:s|ing|ed)?\b", re.IGNORECASE)
# Clauses that mention triggering without granting it: restrictions and eligibility text.
_TRIGGER_NON_GRANT_RE = re.compile(
    r"\b(?:cannot|can't|can not|unable to|does not|do not)\b[^.;]*\btrigger|"
    r"\b(?:use|cast) or trigger\b|\btrigger(?:ed)? yourself\b|"
    r"\b(?:which|that) trigger(?:s)? other\b|\bsupports? [\w ]*\btriggered skills\b|"
    r"\btriggered by\b",
    re.IGNORECASE,
)


def _grants_trigger(text: str) -> bool:
    """True when some clause grants a trigger ("causing them to trigger ...", "Triggering ...")."""
    return any(
        _TRIGGER_WORD_RE.search(clause) and not _TRIGGER_NON_GRANT_RE.search(clause)
        for clause in re.split(r"[.;,]", text)
    )


def _score_support(text: str, *, lineage: bool) -> tuple[float, list[str]]:
    """Support / lineage-support leverage from generic rule-rewrite grammar (no name lists)."""
    hits = [(sig, w) for sig, w, pat in _SUPPORT_SIGNAL_RULES if pat.search(text)]
    if _grants_trigger(text):
        hits.insert(0, ("support_trigger_enabler", 3.0))
    score = sum(w for _sig, w in hits)
    signals = [sig for sig, _w in hits]
    if hits and lineage:
        score += 2.0
        signals.append("lineage_support_unique_rule")
    return score, signals


class SkillSleeperCandidate(Poe2Model):
    rank: int
    name: str
    gem_kind: str
    leverage_score: float
    sheet_dps_unreliable: bool = False
    leverage_signals: list[str] = Field(default_factory=list)
    unmodeled_combo_factors: list[str] = Field(default_factory=list)
    synergy_partners: list[str] = Field(default_factory=list)
    alt_quality_ascendancies: list[str] = Field(default_factory=list)
    alt_quality_stats: list[str] = Field(default_factory=list)
    patch_delta_summary: str | None = None


class SkillComboSleeperCandidate(Poe2Model):
    rank: int
    skills: list[str] = Field(default_factory=list)
    recommended_ascendancies: list[str] = Field(default_factory=list)
    combo_score: float
    sheet_dps_unreliable: bool = True
    synergy_mechanism: str
    leverage_signals: list[str] = Field(default_factory=list)


class UniqueSleeperCandidate(Poe2Model):
    rank: int
    name: str
    base_type: str
    slot_category: str
    is_chanceable: bool = True
    leverage_score: float
    enabler_categories: list[str] = Field(default_factory=list)
    leverage_signals: list[str] = Field(default_factory=list)
    matched_mods: list[str] = Field(default_factory=list)
    patch_delta_summary: str | None = None


class MechanicalSleeperReport(Poe2Model):
    patch: str = POE2_PATCH
    target_mode: Literal["sc_trade"] = "sc_trade"
    category: SleeperScanCategory = "all"
    alt_quality_ascendancies: list[str] = Field(default_factory=list)
    top_skills: list[SkillSleeperCandidate] = Field(default_factory=list)
    top_combos: list[SkillComboSleeperCandidate] = Field(default_factory=list)
    top_uniques: list[UniqueSleeperCandidate] = Field(default_factory=list)


def _discover_alt_quality_ascendancies(
    con: sqlite3.Connection,
    tables: set[str],
    db_path: Path,
) -> list[str]:
    found: set[str] = set()
    if "passive_nodes" in tables:
        rows = con.execute(
            """
            SELECT DISTINCT ascendancy_name, stats_json
            FROM passive_nodes
            WHERE ascendancy_name IS NOT NULL AND ascendancy_name != ''
            """
        ).fetchall()
        for r in rows:
            stats_txt = " ".join(str(x) for x in json.loads(r["stats_json"] or "[]"))
            if _ALT_QUALITY_NOTABLE_RE.search(stats_txt):
                found.add(str(r["ascendancy_name"]).strip())
    if not found:
        try:
            from poe2brain.knowledge.meta import MetaService

            ms = MetaService(db_path=db_path)
            for summary in ms.list_ascendancies(blind=True):
                insp = ms.inspect_ascendancy(summary.name, blind=True)
                if insp.primary is None:
                    continue
                txt = " ".join(
                    s
                    for n in insp.primary.notables
                    for s in [*n.stats, *(os for o in n.choice_options for os in o.stats)]
                )
                if _ALT_QUALITY_NOTABLE_RE.search(txt):
                    found.add(insp.primary.name)
        except (FileNotFoundError, OSError, ValueError):
            pass
    return sorted(found)


def _load_best_skill_mechanics(
    con: sqlite3.Connection,
    tables: set[str],
) -> dict[str, dict[str, object]]:
    if "skill_mechanics" not in tables:
        return {}
    best: dict[str, tuple[int, dict[str, object]]] = {}
    for r in con.execute(
        "SELECT skill_id, name, skill_types_json, stat_sets_json FROM skill_mechanics"
    ).fetchall():
        nm = str(r["name"] or "").strip()
        if not nm:
            continue
        sid = str(r["skill_id"] or "")
        if any(tok in sid for tok in ("Monster", "Minion", "Boss", "RogueExile", "Delirium")):
            prio = 3
        elif sid.endswith("Player") and "Ammo" not in sid:
            prio = 0
        elif sid.endswith("Player"):
            prio = 1
        else:
            prio = 2
        key = nm.lower()
        prev = best.get(key)
        if prev is not None and prev[0] < prio:
            continue
        types = {str(t) for t in json.loads(r["skill_types_json"] or "[]")}
        const_lines: list[str] = []
        stat_ids: list[str] = []
        for sset in json.loads(r["stat_sets_json"] or "[]"):
            if isinstance(sset, dict):
                for s_id in sset.get("stats") or ():
                    s_clean = str(s_id).strip()
                    if s_clean and s_clean not in stat_ids:
                        stat_ids.append(s_clean)
                for cln in sset.get("constant_stats") or ():
                    c_clean = " ".join(str(cln).split())
                    if c_clean and c_clean not in const_lines:
                        const_lines.append(c_clean)
        if prev is not None and prev[0] == prio:
            types |= prev[1]["types"]  # type: ignore[operator]
            for ps_id in prev[1]["stat_ids"]:  # type: ignore[union-attr]
                if ps_id not in stat_ids:
                    stat_ids.append(str(ps_id))
            for pc_ln in prev[1]["const_lines"]:  # type: ignore[union-attr]
                if pc_ln not in const_lines:
                    const_lines.append(str(pc_ln))
        best[key] = (
            prio,
            {
                "types": types,
                "stat_ids": stat_ids,
                "const_lines": const_lines,
            },
        )
    return {k: meta for k, (_p, meta) in best.items()}


def scan_mechanical_sleepers(
    *,
    db_path: Path | str | None = None,
    deltas: Sequence[Patch10Delta] | None = None,
    category: SleeperScanCategory = "all",
    limit: int = 10,
) -> MechanicalSleeperReport:
    """Rank Softcore Trade skill, 2-skill combo, and unique sleepers from static gamedata."""
    eff_limit = max(1, min(int(limit), 50))
    resolved_db = Path(db_path) if db_path is not None else get_gamedata_db_path()

    with GamedataDB(db_path=resolved_db, auto_sync=False) as gdb:
        active_deltas = tuple(deltas) if deltas is not None else load_1_0_deltas(gdb)

    skill_deltas_by_name: dict[str, Patch10Delta] = {}
    unique_deltas_by_name: dict[str, Patch10Delta] = {}
    for d in active_deltas:
        if d.entity_type == "skill_gem":
            skill_deltas_by_name.setdefault(d.name.strip().lower(), d)
            if d.renamed_from:
                skill_deltas_by_name.setdefault(d.renamed_from.strip().lower(), d)
        elif d.entity_type == "unique":
            unique_deltas_by_name.setdefault(d.name.strip().lower(), d)
            if d.renamed_from:
                unique_deltas_by_name.setdefault(d.renamed_from.strip().lower(), d)

    con = sqlite3.connect(f"file:{resolved_db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        tables = {
            str(r[0])
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        alt_q_ascendancies = _discover_alt_quality_ascendancies(con, tables, resolved_db)
        sm_map = _load_best_skill_mechanics(con, tables)

        # 1. Collect and score live skills, supports and lineage supports
        gem_rows = con.execute(
            """
            SELECT name, gem_kind, req_str, req_dex, req_int,
                   tags_json, quality_stats_json, alt_quality_stats_json, description
            FROM gems
            WHERE is_live_poe2 = 1
            ORDER BY name
            """
        ).fetchall()

        merged_gems: dict[str, dict[str, object]] = {}
        for r in gem_rows:
            nm = str(r["name"] or "").strip()
            if not nm:
                continue
            low = nm.lower()
            entry = merged_gems.setdefault(
                low,
                {
                    "name": nm,
                    "gem_kind": str(r["gem_kind"] or "active"),
                    "tags": [],
                    "alt_quality_stats": [],
                    "quality_stats": [],
                    "description": str(r["description"] or "").strip(),
                    "attr_sig": (
                        1 if int(r["req_str"] or 0) > 0 else 0,
                        1 if int(r["req_dex"] or 0) > 0 else 0,
                        1 if int(r["req_int"] or 0) > 0 else 0,
                    ),
                },
            )
            for tg in json.loads(r["tags_json"] or "[]"):
                if str(tg) not in entry["tags"]:  # type: ignore[operator]
                    entry["tags"].append(str(tg))  # type: ignore[union-attr]
            for qs in json.loads(r["quality_stats_json"] or "[]"):
                if str(qs) not in entry["quality_stats"]:  # type: ignore[operator]
                    entry["quality_stats"].append(str(qs))  # type: ignore[union-attr]
            for aqs in json.loads(r["alt_quality_stats_json"] or "[]"):
                if str(aqs) not in entry["alt_quality_stats"]:  # type: ignore[operator]
                    entry["alt_quality_stats"].append(str(aqs))  # type: ignore[union-attr]

        raw_skill_records: dict[str, dict[str, object]] = {}
        ground_primers: list[dict[str, object]] = []
        ground_absorbers: list[dict[str, object]] = []

        # Warm the combo-factor metadata cache in a single bulk pass for this DB.
        detect_unmodeled_combo_factors(
            [str(g["name"]) for g in merged_gems.values()],
            db_path=resolved_db,
            has_alt_quality_ascendancy=bool(alt_q_ascendancies),
        )

        for low, ginfo in merged_gems.items():
            nm = str(ginfo["name"])
            delta = skill_deltas_by_name.get(low)
            if delta is not None and delta.change_type == "removed":
                continue

            sm = sm_map.get(low, {"types": set(), "stat_ids": [], "const_lines": []})
            types: set[str] = set(sm["types"])  # type: ignore[arg-type]
            const_lines: list[str] = list(sm["const_lines"])  # type: ignore[arg-type]
            tags_low = {str(t).lower() for t in ginfo["tags"]}  # type: ignore[union-attr]
            elements = (tags_low | {t.lower() for t in types}) & _ELEMENTS
            alt_q_list = [str(a) for a in ginfo["alt_quality_stats"]]  # type: ignore[union-attr]

            score = 0.0
            signals: list[str] = []

            # A. Patch-note delta mechanical leverage
            if delta is not None:
                delta_blob = " ".join([delta.summary, *delta.details])
                has_mult_upgrade = False
                if _FASTER_TO_MORE_RAPIDLY_RE.search(delta_blob):
                    score += 6.5
                    signals.append("patch_faster_to_more_rapidly")
                    has_mult_upgrade = True
                if _INCREASED_TO_MORE_RE.search(delta_blob):
                    score += 5.5
                    signals.append("patch_increased_to_more")
                    has_mult_upgrade = True
                seen_res_cuts: set[str] = set()
                for m_cost in _RESOURCE_COST_CUT_RE.finditer(delta_blob):
                    new_c = float(m_cost.group(1))
                    res_lbl = m_cost.group(2).strip().lower().replace(" ", "_")
                    old_c = float(m_cost.group(3))
                    if old_c > 0 and new_c < old_c:
                        cut_ratio = (old_c - new_c) / old_c
                        if cut_ratio >= 0.50:
                            pct = int(round(cut_ratio * 100))
                            sig_k = f"patch_resource_cut_{res_lbl}_{pct}pct"
                            if sig_k not in seen_res_cuts:
                                seen_res_cuts.add(sig_k)
                                score += 4.0
                                signals.append(sig_k)
                                has_mult_upgrade = True
                        elif cut_ratio >= 0.25:
                            sig_k = f"patch_resource_cut_{res_lbl}"
                            if sig_k not in seen_res_cuts:
                                seen_res_cuts.add(sig_k)
                                score += 2.0
                                signals.append(sig_k)
                seen_cd_cuts: set[str] = set()
                for m_cd in _COOLDOWN_CUT_RE.finditer(delta_blob):
                    if m_cd.group(1) is None:
                        if "removed" not in seen_cd_cuts:
                            seen_cd_cuts.add("removed")
                            score += 3.5
                            signals.append("patch_cooldown_removed")
                            has_mult_upgrade = True
                    else:
                        new_cd, old_cd = float(m_cd.group(1)), float(m_cd.group(2))
                        cd_key = f"{new_cd:g}->{old_cd:g}"
                        if (
                            old_cd > 0
                            and (old_cd - new_cd) / old_cd >= 0.30
                            and cd_key not in seen_cd_cuts
                        ):
                            seen_cd_cuts.add(cd_key)
                            score += 2.5
                            signals.append("patch_cooldown_reduced")
                if delta.change_type == "nerfed" and not has_mult_upgrade:
                    score -= 4.0
                    signals.append("patch_nerfed")
                elif delta.change_type in ("buffed", "reworked") and has_mult_upgrade:
                    score += 1.0

            # B. PoB2 unmodeled engine multipliers (tooltip blind spots)
            unreliable, combo_factors, _warns = detect_unmodeled_combo_factors(
                [nm],
                db_path=resolved_db,
                has_alt_quality_ascendancy=bool(alt_q_ascendancies),
            )
            ground_inherit_pct = 0
            ground_ailment: str | None = None
            for cln in const_lines:
                gm = _GROUND_INHERIT_RE.search(cln)
                if gm:
                    ground_inherit_pct = max(ground_inherit_pct, int(gm.group(1)))
                    ground_ailment = gm.group(3).lower()
                else:
                    pm = _GROUND_INHERIT_PERMYRIAD_RE.search(cln)
                    if pm:
                        ground_inherit_pct = max(ground_inherit_pct, int(pm.group(3)) // 100)
                        ground_ailment = pm.group(2).lower()

            for cf in combo_factors:
                if cf.startswith("merged_fragment_shotgun:"):
                    score += 4.5
                    signals.append("unmodeled_merged_fragment_shotgun")
                elif cf.startswith("dot_acceleration_more_rapidly:"):
                    score += 4.0
                    signals.append("unmodeled_dot_more_rapidly")
                elif cf.startswith("resource_or_fragment_more_scaling:"):
                    score += 4.0
                    signals.append("unmodeled_resource_or_fragment_more")
                elif cf.startswith("ground_damage_inheritance:"):
                    score += 6.0 + min(3.0, ground_inherit_pct / 75.0)
                    signals.append(f"unmodeled_ground_inheritance_{ground_inherit_pct}pct")

            if "CreatesGroundEffect" in types and any("exposure" in c.lower() for c in const_lines):
                score += 2.0
                signals.append("ground_elemental_exposure")

            # C. Alternate-quality scaling leverage
            has_alt_q_leverage = False
            if any(_ALT_Q_EXTRA_PROJ_RE.search(a) for a in alt_q_list):
                score += 3.5
                signals.append("alt_quality_extra_projectiles")
                has_alt_q_leverage = True
            if any(_ALT_Q_EXPOSURE_PEN_RE.search(a) for a in alt_q_list):
                score += 3.0
                signals.append("alt_quality_exposure_scaling")
                has_alt_q_leverage = True
            elif any(_ALT_Q_MORE_MULT_RE.search(a) for a in alt_q_list):
                score += 2.0
                signals.append("alt_quality_more_multiplier")
                has_alt_q_leverage = True

            kind_low = str(ginfo["gem_kind"]).lower()
            is_support = kind_low in _SUPPORT_KINDS
            if is_support:
                sup_score, sup_signals = _score_support(
                    " ".join([str(ginfo["description"]), *const_lines]),
                    lineage=kind_low == "lineage_support",
                )
                score += sup_score
                signals.extend(sup_signals)

            is_crossbow = (
                "CrossbowSkill" in types or "ammunition" in tags_low or "grenade" in tags_low
            )
            rec = {
                "name": nm,
                "low": low,
                "gem_kind": str(ginfo["gem_kind"]),
                "base_score": score,
                "score": score,
                "sheet_dps_unreliable": unreliable,
                "signals": signals,
                "combo_factors": combo_factors,
                "partners": [],
                "alt_q_ascendancies": alt_q_ascendancies if has_alt_q_leverage else [],
                "alt_q_stats": alt_q_list,
                "delta_summary": delta.summary if delta is not None else None,
                "elements": elements,
                "types": types,
                "tags_low": tags_low,
                "const_lines": const_lines,
                "description": str(ginfo["description"]),
                "is_crossbow": is_crossbow,
                "ground_inherit_pct": ground_inherit_pct,
                "ground_ailment": ground_ailment,
                "is_support": is_support,
            }
            raw_skill_records[low] = rec
            if is_support:
                continue
            if ground_inherit_pct > 0 and "CreatesGroundEffect" in types:
                ground_primers.append(rec)
            if "InteractsWithElementalGround" in types:
                ground_absorbers.append(rec)

        def _can_drive_primer_ailment(
            cand_rec: dict[str, object],
            ailment: str,
        ) -> tuple[bool, str]:
            c_const_txt = " ".join(cand_rec["const_lines"]).lower()  # type: ignore[arg-type]
            c_desc_txt = str(cand_rec.get("description") or "").lower()
            c_altq_txt = " ".join(cand_rec["alt_q_stats"]).lower()  # type: ignore[arg-type]
            c_types_set: set[str] = cand_rec["types"]  # type: ignore[assignment]
            full_txt = f"{c_const_txt} {c_desc_txt}"
            ail = ailment.lower()
            if re.search(rf"\bcannot\s+(?:inflict\s+)?{re.escape(ail)}\b", full_txt):
                return False, ""
            if ail in ("ignite", "burn", "chill", "shock") and (
                "cannot inflict elemental ailments" in full_txt
            ):
                return False, ""
            if ail in ("ignite", "burn", "poison", "bleed") and (
                "cannot inflict damaging ailments" in full_txt
            ):
                return False, ""
            if "deals no damage" in full_txt:
                return False, ""

            combined = f"{full_txt} {c_altq_txt}"
            if ail in ("ignite", "burn"):
                if "Detonator" in c_types_set:
                    return True, "detonates"
                if "CreatesGroundEffect" in c_types_set and "Fire" in c_types_set:
                    return True, "ignites"
                if re.search(
                    r"\b(?:igniting|ignites\s+(?:enemies|targets|you\s+inflict)|"
                    r"chance\s+to\s+ignite|flammability|more\s+ignite|"
                    r"ignite\s+(?:duration|magnitude)|faster_burn|ignite_effect)\b",
                    combined,
                ):
                    return True, "ignites"
                return False, ""

            if re.search(
                rf"\b(?:{re.escape(ail)}ing|{re.escape(ail)}s\s+(?:enemies|targets|you\s+inflict)|"
                rf"chance\s+to\s+(?:inflict\s+)?{re.escape(ail)}|more\s+{re.escape(ail)}|"
                rf"{re.escape(ail)}\s+(?:duration|magnitude))\b",
                combined,
            ):
                return True, "triggers"
            return False, ""

        # 2. Cross-skill 2-skill combo pairing & reciprocity bonus
        combo_candidates: list[SkillComboSleeperCandidate] = []
        for primer in ground_primers:
            p_elems: set[str] = primer["elements"]  # type: ignore[assignment]
            p_ailment = str(primer["ground_ailment"] or "ignite")
            p_name = str(primer["name"])
            compatible_triggers: list[tuple[float, dict[str, object], str]] = []
            for cand in raw_skill_records.values():
                if cand["low"] == primer["low"]:
                    continue
                if cand["ground_inherit_pct"] or cand["is_support"]:
                    continue
                c_elems: set[str] = cand["elements"]  # type: ignore[assignment]
                if p_elems and not (p_elems & c_elems):
                    continue
                can_drive, verb = _can_drive_primer_ailment(cand, p_ailment)
                if not can_drive or float(cand["base_score"]) <= 0.0:  # type: ignore[arg-type]
                    continue
                same_weapon_bonus = 3.0 if (primer["is_crossbow"] and cand["is_crossbow"]) else 0.0
                pair_fit = float(cand["base_score"]) + same_weapon_bonus  # type: ignore[arg-type]
                compatible_triggers.append((pair_fit, cand, verb))

            compatible_triggers.sort(key=lambda item: (-item[0], str(item[1]["name"])))
            if compatible_triggers:
                best_fit, best_trig, _best_verb = compatible_triggers[0]
                reciprocity = min(5.0, round(0.25 * best_fit, 2))
                primer["score"] = float(primer["score"]) + reciprocity  # type: ignore[arg-type]
                if f"combo_trigger:{best_trig['name']}" not in primer["signals"]:  # type: ignore[operator]
                    primer["signals"].append(f"combo_trigger:{best_trig['name']}")  # type: ignore[union-attr]

                for pair_fit, trig, verb in compatible_triggers[:3]:
                    t_name = str(trig["name"])
                    if t_name not in primer["partners"]:  # type: ignore[operator]
                        primer["partners"].append(t_name)  # type: ignore[union-attr]
                    if p_name not in trig["partners"]:  # type: ignore[operator]
                        trig["partners"].append(p_name)  # type: ignore[union-attr]
                    trig_bonus = min(3.5, round(0.20 * float(primer["base_score"]), 2))  # type: ignore[arg-type]
                    if f"combo_primer:{p_name}" not in trig["signals"]:  # type: ignore[operator]
                        trig["score"] = float(trig["score"]) + trig_bonus  # type: ignore[arg-type]
                        trig["signals"].append(f"combo_primer:{p_name}")  # type: ignore[union-attr]

                    rec_ascs = sorted(
                        set(primer["alt_q_ascendancies"]) | set(trig["alt_q_ascendancies"])  # type: ignore[arg-type]
                    )
                    absorber_cands = sorted(
                        (
                            ab
                            for ab in ground_absorbers
                            if not p_elems or (p_elems & ab["elements"])  # type: ignore[operator]
                        ),
                        key=lambda ab: (
                            -len(ab["alt_q_stats"]),  # type: ignore[arg-type]
                            -float(ab["base_score"]),  # type: ignore[arg-type]
                            str(ab["name"]),
                        ),
                    )
                    absorber_names = [str(ab["name"]) for ab in absorber_cands]
                    for ab_nm in absorber_names[:1]:
                        if ab_nm not in primer["partners"]:  # type: ignore[operator]
                            primer["partners"].append(ab_nm)  # type: ignore[union-attr]
                        if ab_nm not in trig["partners"]:  # type: ignore[operator]
                            trig["partners"].append(ab_nm)  # type: ignore[union-attr]

                    combo_sigs = list(
                        dict.fromkeys([*trig["signals"], *primer["signals"]])  # type: ignore[arg-type]
                    )
                    combo_candidates.append(
                        SkillComboSleeperCandidate(
                            rank=1,
                            skills=[t_name, p_name],
                            recommended_ascendancies=rec_ascs,
                            combo_score=round(float(primer["base_score"]) + pair_fit, 2),  # type: ignore[arg-type]
                            sheet_dps_unreliable=True,
                            synergy_mechanism=(
                                f"{t_name} {verb} {p_name} ground surface "
                                f"(+{primer['ground_inherit_pct']}% weapon damage inheritance "
                                "unmodeled in PoB2 single-skill FullDPS)."
                            ),
                            leverage_signals=combo_sigs,
                        )
                    )

        scored_skills = [
            rec for rec in raw_skill_records.values() if float(rec["score"]) > 0.0  # type: ignore[arg-type]
        ]
        scored_skills.sort(key=lambda r: (-float(r["score"]), str(r["name"])))  # type: ignore[arg-type]
        top_skills = [
            SkillSleeperCandidate(
                rank=idx,
                name=str(r["name"]),
                gem_kind=str(r["gem_kind"]),
                leverage_score=round(float(r["score"]), 2),  # type: ignore[arg-type]
                sheet_dps_unreliable=bool(r["sheet_dps_unreliable"]),
                leverage_signals=list(r["signals"]),  # type: ignore[arg-type]
                unmodeled_combo_factors=list(r["combo_factors"]),  # type: ignore[arg-type]
                synergy_partners=list(r["partners"]),  # type: ignore[arg-type]
                alt_quality_ascendancies=list(r["alt_q_ascendancies"]),  # type: ignore[arg-type]
                alt_quality_stats=list(r["alt_q_stats"]),  # type: ignore[arg-type]
                patch_delta_summary=(
                    str(r["delta_summary"]) if r["delta_summary"] is not None else None
                ),
            )
            for idx, r in enumerate(scored_skills[:eff_limit], start=1)
        ]

        combo_candidates.sort(key=lambda c: (-c.combo_score, c.skills))
        top_combos = [
            c.model_copy(update={"rank": idx})
            for idx, c in enumerate(combo_candidates[:eff_limit], start=1)
        ]

        # 3. Score Softcore Trade build-enabling uniques
        u_rows = con.execute(
            """
            SELECT name, base_type, slot_category, drop_source, implicits_json, explicits_json
            FROM uniques
            WHERE is_live_poe2 = 1
            ORDER BY name
            """
        ).fetchall()

        scored_uniques_by_name: dict[str, UniqueSleeperCandidate] = {}
        for ur in u_rows:
            uname = str(ur["name"] or "").strip()
            if not uname:
                continue
            ulow = uname.lower()
            udelta = unique_deltas_by_name.get(ulow)
            if udelta is not None and udelta.change_type == "removed":
                continue

            base_type = str(ur["base_type"] or "").strip()
            slot_cat = str(ur["slot_category"] or "").strip()
            raw_src = str(ur["drop_source"]) if ur["drop_source"] else None
            drop_meta, is_chanceable = _resolve_unique_drop_meta(
                uname, base_type, slot_cat, raw_src
            )

            implicits = [
                str(m).strip() for m in json.loads(ur["implicits_json"] or "[]") if str(m).strip()
            ]
            raw_explicits = [
                str(m).strip() for m in json.loads(ur["explicits_json"] or "[]") if str(m).strip()
            ]
            explicits = (
                merge_unique_1_0_delta_mods(uname, raw_explicits, delta=udelta)
                if udelta is not None
                else raw_explicits
            )
            all_mods = implicits + explicits
            mods_blob = " ; ".join(all_mods)

            matched_cats: list[str] = []
            matched_mods: list[str] = []
            for cat_name, pat in _UNIQUE_ENABLER_PATTERNS:
                hits = [m for m in all_mods if pat.search(m)]
                if hits:
                    matched_cats.append(cat_name)
                    for h in hits:
                        if h not in matched_mods:
                            matched_mods.append(h)

            added_delta_mods = extract_added_unique_mods(udelta) if udelta is not None else []
            for adm in added_delta_mods:
                if _KEYSTONE_OR_SKILL_GRANT_RE.search(adm) and adm not in matched_mods:
                    matched_mods.append(adm)

            if not matched_cats and not added_delta_mods:
                continue

            uscore = 0.0
            usignals: list[str] = []

            has_instant = bool(_INSTANT_FLASK_RE.search(mods_blob))
            has_overflow = bool(_OVERFLOW_LIFE_ES_RE.search(mods_blob))
            if has_instant and has_overflow:
                uscore += 7.5
                usignals.append("instant_plus_overflow_flask_recovery")
            elif has_overflow:
                uscore += 4.0
                usignals.append("overflow_life_or_es_recovery")
            elif has_instant:
                uscore += 2.5
                usignals.append("instant_flask_recovery")

            if _RESIST_INVERT_OR_IGNORE_RE.search(mods_blob):
                uscore += 4.0
                usignals.append("resistance_inversion_or_ignore")
            if "meta_trigger_and_cdr" in matched_cats:
                uscore += 3.0
                usignals.append("meta_trigger_or_cdr_enabler")
            if "resource_and_es_life_conversion" in matched_cats:
                uscore += 2.5
                usignals.append("resource_pool_conversion")
            if any(_KEYSTONE_OR_SKILL_GRANT_RE.search(m) for m in all_mods):
                uscore += 2.5
                usignals.append("grants_keystone_or_active_skill")

            uscore += min(3.0, len(matched_cats) * 1.0)

            if udelta is not None:
                delta_txt = " ".join([udelta.summary, *udelta.details])
                if udelta.change_type == "nerfed":
                    uscore -= 4.5
                    usignals.append("patch_nerfed")
                else:
                    if _OVERFLOW_LIFE_ES_RE.search(delta_txt) or "overflow" in delta_txt.lower():
                        uscore += 5.0
                        usignals.append("patch_added_overflow")
                    if udelta.change_type == "buffed":
                        uscore += 3.0
                        usignals.append("patch_buffed")
                    elif udelta.change_type in ("reworked", "added") and added_delta_mods:
                        uscore += 2.5
                        usignals.append("patch_reworked_new_modifiers")

            # Softcore Trade early-league liquidity / accessibility preference
            if "No-Hit" in drop_meta:
                uscore -= 4.0
                usignals.append("pinnacle_no_hit_chase_gated")
            elif is_chanceable:
                uscore += 2.0
                usignals.append("sc_trade_accessible_global_drop")

            if uscore <= 0.0:
                continue

            cand_obj = UniqueSleeperCandidate(
                rank=1,
                name=uname,
                base_type=base_type,
                slot_category=slot_cat,
                is_chanceable=is_chanceable,
                leverage_score=round(uscore, 2),
                enabler_categories=matched_cats,
                leverage_signals=usignals,
                matched_mods=matched_mods[:6],
                patch_delta_summary=udelta.summary if udelta is not None else None,
            )
            prev_u = scored_uniques_by_name.get(ulow)
            if prev_u is None or cand_obj.leverage_score > prev_u.leverage_score:
                scored_uniques_by_name[ulow] = cand_obj

        unique_list = sorted(
            scored_uniques_by_name.values(),
            key=lambda u: (-u.leverage_score, u.name),
        )
        top_uniques = [
            u.model_copy(update={"rank": idx})
            for idx, u in enumerate(unique_list[:eff_limit], start=1)
        ]

        return MechanicalSleeperReport(
            patch=get_gamedata_patch(resolved_db),
            target_mode="sc_trade",
            category=category,
            alt_quality_ascendancies=alt_q_ascendancies,
            top_skills=top_skills if category in ("all", "skills") else [],
            top_combos=top_combos if category in ("all", "combos") else [],
            top_uniques=top_uniques if category in ("all", "uniques") else [],
        )
    finally:
        con.close()
