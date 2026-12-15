# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Build filtering, preset gating, SSF chase co-dependency scoring, and ranking."""

from __future__ import annotations

import difflib
import math
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import quote

from poe2brain.config import DEFAULT_LEAGUE, POE2_PATCH
from poe2brain.i18n import get_locale_catalog
from poe2brain.knowledge.meta import (
    ASCENDANCY_SHORTHAND_ALIASES,
    POE1_OR_UNRELEASED_TRAP_CLASSES,
)
from poe2brain.models.ninja import (
    NinjaBuildEntry,
    NinjaBuildSearchReport,
    NinjaFacetCount,
    NinjaSnapshotInfo,
    NinjaStatSummary,
)
from poe2brain.ninja.xml_inspector import extract_pob2_heatmap_details, is_non_primary_skill

NinjaSearchPreset = Literal["sleeper", "zoom_mapper", "league_start", "boss_killer", "hc_tank"]
NinjaSortBy = Literal["dps", "ehp", "level", "es", "life", "sleeper", "mobility"]

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

_WEAPON_SHORTHAND_MAP: dict[str, tuple[str, ...]] = {
    "quarterstaff": ("Quarterstaff", "Warstaff"),
    "warstaff": ("Quarterstaff", "Warstaff"),
    "qstaff": ("Quarterstaff", "Warstaff"),
    "mace": ("One Hand Mace", "Two Hand Mace"),
    "1hmace": ("One Hand Mace",),
    "2hmace": ("Two Hand Mace",),
    "sword": ("One Hand Sword", "Two Hand Sword"),
    "axe": ("One Hand Axe", "Two Hand Axe"),
    "hollowpalm": ("Unarmed",),
    "unarmed": ("Unarmed",),
}

_T0_TRADE_CHASE_UNIQUES: tuple[str, ...] = (
    "Temporalis",
    "Mageblood",
    "Headhunter",
    "Kalandra's Touch",
    "Astramentis",
    "The Adorned",
    "Voices",
    "Ingenuity",
)

_LEAGUE_START_EXCLUDED_UNIQUES: tuple[str, ...] = (
    "Temporalis",
    "Mageblood",
    "Headhunter",
    "Kalandra's Touch",
    "Astramentis",
)

_MOBILITY_SKILL_TAGS: dict[str, str] = {
    "Blink": "blink_teleport",
    "Lightning Warp": "blink_teleport",
    "Shattering Palm": "dash_melee",
    "Flicker Strike": "dash_melee",
    "Whirling Slash": "dash_melee",
    "Leap Slam": "dash_melee",
    "Shield Charge": "dash_melee",
    "Thunderous Leap": "dash_melee",
    "Pounce": "dash_melee",
    "Stampede": "dash_melee",
    "Herald of Ice": "herald_chain",
    "Herald of Thunder": "herald_chain",
    "Herald of Ash": "herald_chain",
    "Herald of Plague": "herald_chain",
    "Herald of Blood": "herald_chain",
    "Cast on Critical": "trigger_clear",
    "Cast on Elemental Ailment": "trigger_clear",
    "Cast on Freeze": "trigger_clear",
    "Cast on Dodge": "trigger_clear",
    "Mirage Archer": "auto_clear",
    "Projected Mirage": "auto_clear",
    "Mirage Deadeye": "auto_clear",
    "Wind Dancer": "evade_speed",
    "Ghost Dance": "evade_speed",
}

# Official PoE2 1.0.0 skill renames (`https://pathofexile2.com/community/post/683`)
# so Day-0 1.0 poe.ninja builds and 0.5.5 snapshots match & score cleanly.
# Note: Galvanic Shards <-> Shockburst Rounds swapped names in 1.0.0.
_PATCH_1_0_SKILL_EQUIVALENTS: dict[str, tuple[str, ...]] = {
    "miragearcher": ("Mirage Archer", "Projected Mirage"),
    "projectedmirage": ("Mirage Archer", "Projected Mirage"),
    "galvanicshards": ("Galvanic Shards", "Shockburst Shards"),
    "shockburstshards": ("Galvanic Shards", "Shockburst Shards"),
    "shockburstrounds": ("Shockburst Rounds", "Galvanic Rounds"),
    "galvanicrounds": ("Shockburst Rounds", "Galvanic Rounds"),
}

_FAST_MOVE_TAGS: frozenset[str] = frozenset(
    {
        "blink_teleport",
        "dash_melee",
        "qotf_speed",
        "onslaught_speed",
        "herald_chain",
        "auto_clear",
    }
)

NINJA_SEARCH_PRESETS: tuple[str, ...] = (
    "sleeper",
    "zoom_mapper",
    "league_start",
    "boss_killer",
    "hc_tank",
)


def _norm_token(value: str) -> str:
    return _NON_ALNUM_RE.sub("", value.strip().lower())


def _expand_skill_terms(term: str) -> tuple[str, ...]:
    eq = _PATCH_1_0_SKILL_EQUIVALENTS.get(_norm_token(term))
    return eq if eq is not None else (term,)


def _expand_skill_norm_tokens(norm_token: str) -> tuple[str, ...]:
    if not norm_token:
        return ()
    eq = _PATCH_1_0_SKILL_EQUIVALENTS.get(norm_token)
    if eq is None:
        return (norm_token,)
    return tuple(_norm_token(name) for name in eq)


def _percentile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 2)
    pos = (len(sorted_vals) - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return round(sorted_vals[lo], 2)
    frac = pos - lo
    return round(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac, 2)


def _stat_summary(values: Iterable[float]) -> NinjaStatSummary:
    arr = sorted(float(v) for v in values)
    if not arr:
        return NinjaStatSummary()
    return NinjaStatSummary(
        min=round(arr[0], 2),
        median=_percentile(arr, 0.50),
        p90=_percentile(arr, 0.90),
        max=round(arr[-1], 2),
    )


def _top_facets(
    counts: Mapping[str, int],
    total_denom: int,
    *,
    limit: int = 12,
) -> list[NinjaFacetCount]:
    if not counts or total_denom <= 0:
        return []
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    return [
        NinjaFacetCount(
            name=name,
            count=cnt,
            share_pct=round((cnt / total_denom) * 100.0, 2),
        )
        for name, cnt in ordered
    ]


def _split_include_exclude(raw_value: str | None) -> tuple[list[str], list[str]]:
    """Split a comma-separated filter value into `(includes, excludes)` supporting `!Term`."""
    if not raw_value:
        return [], []
    includes: list[str] = []
    excludes: list[str] = []
    for part in raw_value.split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        if cleaned.startswith("!"):
            term = cleaned[1:].strip()
            if term:
                excludes.append(term)
        else:
            includes.append(cleaned)
    return includes, excludes


def _derive_mobility_and_chase(rec: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    existing_mob = rec.get("mobility_tags")
    existing_chase = rec.get("t0_chase_uniques")
    if isinstance(existing_mob, list) and isinstance(existing_chase, list):
        return [str(x) for x in existing_mob], [str(x) for x in existing_chase]
    tags: set[str] = set()
    for sk in rec.get("active_skills") or ():
        tag = _MOBILITY_SKILL_TAGS.get(str(sk))
        if tag:
            tags.add(tag)
    uniques = [str(u) for u in (rec.get("unique_items") or ())]
    if "Temporalis" in uniques:
        tags.add("temporalis_zero_cd")
    if "Queen of the Forest" in uniques:
        tags.add("qotf_speed")
    if "The Fall of the Axe" in uniques:
        tags.add("onslaught_speed")
    t0_set = set(_T0_TRADE_CHASE_UNIQUES)
    chase = sorted(u for u in uniques if u in t0_set)
    return sorted(tags), chase


def _resolve_record_combo_unreliability(rec: Mapping[str, Any]) -> tuple[bool, list[str]]:
    """Detect PoB2-unmodeled multi-hit / DoT-rate / ground-inheritance factors on a build record."""
    explicit_flag = bool(rec.get("sheet_dps_unreliable"))
    raw_factors = rec.get("unmodeled_combo_factors")
    explicit_factors = (
        [str(x) for x in raw_factors if str(x).strip()]
        if isinstance(raw_factors, Sequence) and not isinstance(raw_factors, (str, bytes))
        else []
    )

    skills: list[str] = []
    if rec.get("main_skill"):
        skills.append(str(rec["main_skill"]))
    for sk in rec.get("active_skills") or ():
        if sk:
            skills.append(str(sk))

    if not skills:
        return (explicit_flag or bool(explicit_factors)), explicit_factors

    from poe2brain.pob.audit_synergies import detect_unmodeled_combo_factors

    asc_notables = " ".join(str(n) for n in (rec.get("ascendancy_notables") or ())).lower()
    asc_name = str(rec.get("ascendancy_name") or "").strip().lower()
    has_alt_q = (
        "thaumaturgy" in asc_notables
        or "quality" in asc_notables
        or "gemling" in asc_name
    )
    dyn_flag, dyn_factors, _warns = detect_unmodeled_combo_factors(
        skills,
        has_alt_quality_ascendancy=has_alt_q,
    )
    merged_factors = list(dict.fromkeys([*explicit_factors, *dyn_factors]))
    return (explicit_flag or dyn_flag or bool(merged_factors)), merged_factors


def _compute_sleeper_score(
    rec: Mapping[str, Any],
    *,
    ascendancy_share_pct: float | None,
    corpus_skill_count: int,
    mobility_tags: Sequence[str],
    t0_chase_uniques: Sequence[str],
    sheet_dps_unreliable: bool | None = None,
    high_level_cutoff: int = 90,
) -> float:
    dew_dps = rec.get("dewatered_dps")
    real_dps = (
        float(dew_dps)
        if (dew_dps is not None and float(dew_dps) > 0.0)
        else float(rec.get("effective_dps") or 0.0)
    )
    is_unreliable = (
        sheet_dps_unreliable
        if sheet_dps_unreliable is not None
        else _resolve_record_combo_unreliability(rec)[0]
    )
    lvl = int(rec.get("level") or 1)
    dps_term = math.log10(max(real_dps, 1.0))
    if is_unreliable and lvl >= high_level_cutoff:
        # Neutralize under-modeled PoB2 sheet-DPS penalty without fabricating top-end numbers.
        dps_term = max(dps_term, math.log10(400_000.0))
    ms_raw = rec.get("movement_speed_mod")
    ms = float(ms_raw) if (ms_raw is not None and float(ms_raw) > 0.0) else 1.0
    skill_ms_raw = rec.get("movement_speed_while_using_skill")
    skill_ms = (
        float(skill_ms_raw) if (skill_ms_raw is not None and float(skill_ms_raw) > 0.0) else 0.0
    )
    mob_bonus = (ms - 1.0) * 1.8 + min(skill_ms, 1.5) * 0.5 + min(len(mobility_tags), 3) * 0.25
    asc_share = float(ascendancy_share_pct) if ascendancy_share_pct is not None else 1.2
    rarity_bonus = (
        max(0.0, (8.0 - asc_share) / 8.0) * 1.6
        + (1.0 / math.sqrt(max(1, corpus_skill_count))) * 1.2
    )
    dew_ehp = rec.get("dewatered_ehp")
    ehp_val = (
        float(dew_ehp)
        if (dew_ehp is not None and float(dew_ehp) > 0.0)
        else float(rec.get("total_ehp") or 0.0)
    )
    ehp_penalty = 0.0 if ehp_val >= 20000.0 else -1.5
    infl = rec.get("dps_inflation_pct")
    inflation_penalty = -0.8 if (infl is not None and float(infl) >= 50.0) else 0.0
    chase_penalty = -0.35 * len(t0_chase_uniques)
    raw_score = (
        (dps_term - 4.0) * 2.5
        + mob_bonus
        + rarity_bonus
        + ehp_penalty
        + inflation_penalty
        + chase_penalty
    )
    return round(max(0.0, raw_score), 2)


def validate_not_poe1_trap(query: str | None) -> None:
    if not query:
        return
    from poe2brain.knowledge.zh_aliases import translate_zh_query

    norm = _norm_token(translate_zh_query(query))
    if norm in POE1_OR_UNRELEASED_TRAP_CLASSES:
        raise LookupError(POE1_OR_UNRELEASED_TRAP_CLASSES[norm])


def resolve_ascendancy_alias(query: str) -> str:
    from poe2brain.knowledge.zh_aliases import translate_zh_query

    translated = translate_zh_query(query.strip())
    norm = _norm_token(translated)
    return ASCENDANCY_SHORTHAND_ALIASES.get(norm, translated).removeprefix("The ")


def matches_term_in_list(
    target_query: str,
    candidates: Iterable[str],
    vocab_norms: Mapping[str, str] | None = None,
) -> bool:
    if not target_query.strip():
        return True
    q_norm = _norm_token(target_query)
    if not q_norm:
        return False
    cand_norms = [_norm_token(c) for c in candidates if c]
    for cn in cand_norms:
        if q_norm == cn or q_norm in cn:
            return True
    if vocab_norms:
        close = difflib.get_close_matches(q_norm, list(vocab_norms.keys()), n=1, cutoff=0.78)
        if close and close[0] in cand_norms:
            return True
    return False


def matches_weapon(query: str, weapon_types: Iterable[str], keystones: Iterable[str]) -> bool:
    if not query.strip():
        return True
    q_norm = _norm_token(query)
    if not q_norm:
        return False
    w_list = list(weapon_types)
    mapped = _WEAPON_SHORTHAND_MAP.get(q_norm)
    if mapped is not None:
        if any(w in mapped for w in w_list):
            return True
        if "Unarmed" in mapped and any("hollowpalm" in _norm_token(k) for k in keystones):
            return True
        return False
    return any(q_norm == _norm_token(w) or q_norm in _norm_token(w) for w in w_list)


_POENINJA_BUILDS_BASE_URL: str = "https://poe.ninja/poe2/builds"


def _infer_league_url_slug(league: str | None, mode: str | None) -> str:
    raw = str(league or DEFAULT_LEAGUE).strip()
    low = raw.lower()
    for prefix in (
        "hc ssf ",
        "hc-ssf-",
        "hcssf ",
        "hcssf-",
        "ssf hc ",
        "ssf-hc-",
        "hc ",
        "hc-",
        "hardcore ssf ",
        "hardcore ",
        "ssf ",
        "ssf-",
    ):
        if low.startswith(prefix):
            raw = raw[len(prefix) :].strip()
            break
    base_slug = _norm_token(raw) or _norm_token(DEFAULT_LEAGUE)
    for suffix in ("hcssf", "hc", "ssf"):
        if base_slug.endswith(suffix) and len(base_slug) > len(suffix) + 3:
            base_slug = base_slug[: -len(suffix)]
            break
    eff_mode = str(mode or "sc_trade").strip().lower()
    if eff_mode == "hc_trade":
        return f"{base_slug}hc"
    if eff_mode == "ssf":
        return f"{base_slug}ssf"
    if eff_mode == "hc_ssf":
        return f"{base_slug}hcssf"
    return base_slug


def build_ninja_character_url(league_url: str, account: str, character: str) -> str:
    """Build a canonical clickable poe.ninja PoE2 character URL."""
    slug = (league_url or _norm_token(DEFAULT_LEAGUE)).strip()
    norm_acct = account.strip().replace("#", "-")
    norm_char = character.strip()
    if not norm_acct or not norm_char:
        return ""
    return (
        f"{_POENINJA_BUILDS_BASE_URL}/{quote(slug, safe='')}/character/"
        f"{quote(norm_acct, safe='')}/{quote(norm_char, safe='')}"
    )


def build_ninja_search_url(primary_snap: NinjaSnapshotInfo, query: ParsedSearchQuery) -> str:
    """Build a clickable filtered poe.ninja PoE2 builds URL across SC/HC/SSF/HCSSF."""
    slug = (
        primary_snap.league_url
        or _infer_league_url_slug(primary_snap.league_name, primary_snap.mode)
    ).strip()
    base = f"{_POENINJA_BUILDS_BASE_URL}/{quote(slug, safe='')}"

    def _dedup(terms: Sequence[str]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for raw_t in terms:
            t = raw_t.strip()
            if not t:
                continue
            key = t.lower()
            if key not in seen:
                seen.add(key)
                out.append(t)
        return out

    class_terms = _dedup(
        [
            *query.asc_inc,
            *query.cls_inc,
            *(f"!{t}" for t in query.asc_exc),
            *(f"!{t}" for t in query.cls_exc),
        ]
    )
    skill_terms = _dedup([*query.sk_inc, *(f"!{t}" for t in query.sk_exc)])
    item_terms = _dedup([*query.uniq_inc, *(f"!{t}" for t in query.excl_terms)])
    keystone_terms = _dedup([*query.ks_inc, *(f"!{t}" for t in query.ks_exc)])

    params: list[tuple[str, str]] = []
    if class_terms:
        params.append(("class", ",".join(class_terms)))
    if skill_terms:
        params.append(("skills", ",".join(skill_terms)))
    if item_terms:
        params.append(("items", ",".join(item_terms)))
    if keystone_terms:
        params.append(("keystones", ",".join(keystone_terms)))

    if not params:
        return base
    encoded = "&".join(f"{k}={quote(v, safe=',!')}" for k, v in params)
    return f"{base}?{encoded}"


def record_to_entry(
    rec: Mapping[str, Any],
    *,
    include_pob_code: bool = False,
    default_league_url: str | None = None,
) -> NinjaBuildEntry:
    mob_tags, chase_uniques = _derive_mobility_and_chase(rec)
    dps_unreliable, combo_factors = _resolve_record_combo_unreliability(rec)
    account = str(rec["account"])
    character = str(rec["character"])
    league = str(rec.get("league") or DEFAULT_LEAGUE)
    mode = str(rec.get("mode") or "sc_trade")
    resolved_url = str(rec.get("ninja_url") or "").strip()
    if not resolved_url:
        league_slug = default_league_url or _infer_league_url_slug(league, mode)
        resolved_url = build_ninja_character_url(league_slug, account, character)
    return NinjaBuildEntry(
        account=account,
        character=character,
        league=league,
        mode=mode,
        fetched_at=str(rec["fetched_at"]) if rec.get("fetched_at") else None,
        rank_within_ascendancy=rec.get("rank_within_ascendancy"),
        class_name=str(rec.get("class_name") or "Unknown"),
        ascendancy_name=rec.get("ascendancy_name"),
        level=int(rec.get("level") or 1),
        main_skill=rec.get("main_skill"),
        active_skills=list(rec.get("active_skills") or []),
        support_gems=list(rec.get("support_gems") or []),
        unique_items=list(rec.get("unique_items") or []),
        weapon_types=list(rec.get("weapon_types") or []),
        keystones=list(rec.get("keystones") or []),
        ascendancy_notables=list(rec.get("ascendancy_notables") or []),
        anoints=list(rec.get("anoints") or []),
        total_dps=float(rec.get("total_dps") or 0.0),
        combined_dps=float(rec.get("combined_dps") or 0.0),
        full_dps=float(rec.get("full_dps") or 0.0),
        effective_dps=float(rec.get("effective_dps") or 0.0),
        total_ehp=float(rec.get("total_ehp") or 0.0),
        life=float(rec.get("life") or 0.0),
        energy_shield=float(rec.get("energy_shield") or 0.0),
        mana=float(rec.get("mana") or 0.0),
        spirit=int(rec.get("spirit") or 0),
        dewatered_dps=(
            float(rec["dewatered_dps"]) if rec.get("dewatered_dps") is not None else None
        ),
        dps_inflation_pct=(
            float(rec["dps_inflation_pct"]) if rec.get("dps_inflation_pct") is not None else None
        ),
        dewatered_ehp=(
            float(rec["dewatered_ehp"]) if rec.get("dewatered_ehp") is not None else None
        ),
        phys_max_hit=(float(rec["phys_max_hit"]) if rec.get("phys_max_hit") is not None else None),
        chaos_max_hit=(
            float(rec["chaos_max_hit"]) if rec.get("chaos_max_hit") is not None else None
        ),
        chaos_immune=bool(rec.get("chaos_immune", False)),
        movement_speed_mod=(
            float(rec["movement_speed_mod"]) if rec.get("movement_speed_mod") is not None else None
        ),
        movement_speed_while_using_skill=(
            float(rec["movement_speed_while_using_skill"])
            if rec.get("movement_speed_while_using_skill") is not None
            else None
        ),
        ascendancy_share_pct=(
            float(rec["ascendancy_share_pct"])
            if rec.get("ascendancy_share_pct") is not None
            else None
        ),
        corpus_skill_count=(
            int(rec["corpus_skill_count"]) if rec.get("corpus_skill_count") is not None else None
        ),
        mobility_tags=mob_tags,
        t0_chase_uniques=chase_uniques,
        sheet_dps_unreliable=dps_unreliable,
        unmodeled_combo_factors=combo_factors,
        sleeper_score=(
            float(rec["sleeper_score"]) if rec.get("sleeper_score") is not None else None
        ),
        ninja_url=resolved_url,
        character_url=resolved_url,
        source=str(rec.get("source") or "build_index"),
        live_refreshed=bool(rec.get("live_refreshed", False)),
        pob_code=str(rec["pob_code"]) if (include_pob_code and rec.get("pob_code")) else None,
    )


def normalize_search_preset(preset: str | None) -> NinjaSearchPreset | None:
    if preset is None or not str(preset).strip():
        return None
    cand_p = str(preset).strip().lower().replace("-", "_")
    if cand_p not in NINJA_SEARCH_PRESETS:
        valid_p = ", ".join(NINJA_SEARCH_PRESETS)
        raise ValueError(f"Unsupported preset {preset!r} (expected one of: {valid_p}).")
    return cand_p  # type: ignore[return-value]


def resolve_preset_sort(
    preset: NinjaSearchPreset | None,
    sort_by: NinjaSortBy | None,
) -> NinjaSortBy:
    if sort_by is not None:
        return sort_by
    if preset == "sleeper":
        return "sleeper"
    if preset == "zoom_mapper":
        return "mobility"
    if preset == "hc_tank":
        return "ehp"
    return "dps"


def has_fast_mobility(movement_speed_mod: float, mobility_tags: Sequence[str]) -> bool:
    return movement_speed_mod >= 1.25 or (
        movement_speed_mod >= 1.15 and bool(set(mobility_tags) & _FAST_MOVE_TAGS)
    )


def passes_preset_gate(
    preset: NinjaSearchPreset | None,
    *,
    has_class_or_asc_filter: bool,
    asc_share: float | None,
    real_dps: float,
    real_ehp: float,
    eff_min_dps: float | None,
    eff_min_ehp: float | None,
    ms_f: float,
    mob_tags: Sequence[str],
    phys_mh: Any,
    chaos_mh: Any,
    chaos_imm: bool,
    sheet_dps_unreliable: bool = False,
    level: int = 1,
    high_level_cutoff: int = 90,
) -> bool:
    if preset is None:
        return True
    fast_move = has_fast_mobility(ms_f, mob_tags)
    exempt_sheet_dps = sheet_dps_unreliable and level >= high_level_cutoff
    if preset == "sleeper":
        if not has_class_or_asc_filter and asc_share is not None and asc_share >= 5.0:
            return False
        if eff_min_dps is None and not exempt_sheet_dps and real_dps < 400_000.0:
            return False
        if eff_min_ehp is None and real_ehp < 15_000.0:
            return False
        return fast_move or exempt_sheet_dps
    if preset == "zoom_mapper":
        if not fast_move:
            return False
        return not (eff_min_dps is None and not exempt_sheet_dps and real_dps < 100_000.0)
    if preset == "league_start":
        return not (eff_min_dps is None and not exempt_sheet_dps and real_dps < 25_000.0)
    if preset == "boss_killer":
        if eff_min_ehp is None and real_ehp < 22_000.0:
            return False
        if phys_mh is not None and float(phys_mh) < 5_500.0:
            return False
        return not (eff_min_dps is None and real_dps < 500_000.0)
    if preset == "hc_tank":
        if eff_min_dps is None and real_dps < 100_000.0:
            return False
        if phys_mh is not None and float(phys_mh) < 6_500.0:
            return False
        return not (not chaos_imm and chaos_mh is not None and float(chaos_mh) < 6_000.0)
    return True


def detect_ssf_chase_codependencies(
    matched: Sequence[Mapping[str, Any]],
    *,
    t0_norms: Mapping[str, str],
    q_uniq_norm: str,
) -> list[str]:
    denom = len(matched)
    if denom <= 0:
        return []
    warnings: list[str] = []
    for t0_norm, t0_name in t0_norms.items():
        co_cnt = sum(
            1
            for r in matched
            if any(_norm_token(u) == t0_norm for u in (r.get("unique_items") or ()))
        )
        if co_cnt >= max(2, int(math.ceil(denom * 0.80))):
            extra_tip = ""
            if t0_name == "Temporalis" and q_uniq_norm == "choirofthestorm":
                extra_tip = (
                    " In SSF without 'Temporalis', trigger Choir of the Storm's "
                    "Lightning Bolt via high-crit fast-hitting spells (Spark / Eye of "
                    "Winter / Ball Lightning) instead of 0-cooldown Blink."
                )
            warnings.append(
                f"SSF Chase Co-Dependency Warning: {co_cnt}/{denom} "
                f"({(co_cnt / denom) * 100.0:.0f}%) matched corpus builds also equip "
                f"{t0_name!r}.{extra_tip}"
            )
    return warnings


def build_sort_key(
    rec: Mapping[str, Any],
    *,
    eff_sort: NinjaSortBy,
    norm_preset: NinjaSearchPreset | None,
    eff_ssf_first: bool,
    q_skill_norm: str,
    t0_norms: Mapping[str, str],
) -> tuple[float, ...]:
    # When filtering by skill, prefer builds whose primary main_skill matches.
    q_skill_norms = _expand_skill_norm_tokens(q_skill_norm) if q_skill_norm else ()
    main_norm = _norm_token(str(rec.get("main_skill") or ""))
    main_bonus = (
        1.0
        if (q_skill_norms and any(qn in main_norm for qn in q_skill_norms))
        else 0.0
    )
    ssf_prefix: tuple[float, ...] = ()
    if eff_ssf_first:
        r_uniques = list(rec.get("unique_items") or ())
        t0_count = sum(1 for u in r_uniques if _norm_token(u) in t0_norms)
        ssf_prefix = (-float(t0_count), -float(len(r_uniques)))

    r_dew_dps = rec.get("dewatered_dps")
    r_real_dps = (
        float(r_dew_dps)
        if (r_dew_dps is not None and float(r_dew_dps) > 0.0)
        else float(rec.get("effective_dps") or 0.0)
    )
    r_dew_ehp = rec.get("dewatered_ehp")
    r_real_ehp = (
        float(r_dew_ehp)
        if (r_dew_ehp is not None and float(r_dew_ehp) > 0.0)
        else float(rec.get("total_ehp") or 0.0)
    )

    if eff_sort == "sleeper":
        base_k: tuple[float, ...] = (
            main_bonus,
            float(rec.get("sleeper_score") or 0.0),
            r_real_dps,
        )
    elif eff_sort == "mobility":
        ms_v = float(rec.get("movement_speed_mod") or 1.0)
        sk_ms = float(rec.get("movement_speed_while_using_skill") or 0.0)
        m_tags = rec.get("mobility_tags") or ()
        mob_rank = ms_v * (1.0 + 0.35 * min(sk_ms, 1.5)) + 0.12 * len(m_tags)
        base_k = (main_bonus, mob_rank, r_real_dps)
    elif eff_sort == "ehp":
        base_k = (
            main_bonus,
            r_real_ehp if norm_preset == "hc_tank" else float(rec.get("total_ehp") or 0.0),
            r_real_dps,
        )
    elif eff_sort == "level":
        rnk = int(rec["rank_within_ascendancy"]) if rec.get("rank_within_ascendancy") else 999
        base_k = (main_bonus, float(rec.get("level") or 0), -float(rnk))
    elif eff_sort == "es":
        base_k = (
            main_bonus,
            float(rec.get("energy_shield") or 0.0),
            float(rec.get("total_ehp") or 0.0),
        )
    elif eff_sort == "life":
        base_k = (
            main_bonus,
            float(rec.get("life") or 0.0),
            float(rec.get("total_ehp") or 0.0),
        )
    else:
        dps_metric = (
            r_real_dps
            if norm_preset in ("boss_killer", "league_start")
            else float(rec.get("effective_dps") or 0.0)
        )
        base_k = (
            main_bonus,
            dps_metric,
            float(rec.get("total_ehp") or 0.0),
        )
    return (*ssf_prefix, *base_k)


@dataclass(slots=True)
class ParsedSearchQuery:
    norm_preset: NinjaSearchPreset | None
    eff_sort: NinjaSortBy
    eff_ssf_first: bool
    cls_inc: list[str]
    cls_exc: list[str]
    asc_inc: list[str]
    asc_exc: list[str]
    sk_inc: list[str]
    sk_exc: list[str]
    sup_inc: list[str]
    sup_exc: list[str]
    uniq_inc: list[str]
    excl_terms: list[str]
    ks_inc: list[str]
    ks_exc: list[str]
    weap_inc: list[str]
    weap_exc: list[str]
    eff_max_uniques: int | None
    eff_min_dps: float | None
    eff_min_ehp: float | None
    applied_filters: dict[str, str | float]


@dataclass(slots=True)
class RankedBuildsResult:
    matched: list[dict[str, Any]]
    top_records: list[dict[str, Any]]
    xml_sample_size: int
    top_ascendancies: list[NinjaFacetCount]
    top_skills: list[NinjaFacetCount]
    top_supports: list[NinjaFacetCount]
    top_uniques: list[NinjaFacetCount]
    top_keystones: list[NinjaFacetCount]
    top_anoints: list[NinjaFacetCount]
    top_passive_nodes: list[NinjaFacetCount]
    top_weapons: list[NinjaFacetCount]
    supports_scope: str
    dps_distribution: NinjaStatSummary
    ehp_distribution: NinjaStatSummary
    life_distribution: NinjaStatSummary
    es_distribution: NinjaStatSummary
    ssf_notes: list[str]


def parse_search_query(
    *,
    preset: NinjaSearchPreset | None = None,
    class_name: str | None = None,
    ascendancy: str | None = None,
    skill: str | None = None,
    support_gem: str | None = None,
    unique_item: str | None = None,
    exclude_uniques: Sequence[str] | None = None,
    max_uniques: int | None = None,
    keystone: str | None = None,
    weapon_type: str | None = None,
    min_dps: float | None = None,
    min_ehp: float | None = None,
    sort_by: NinjaSortBy | None = None,
    ssf_viable_first: bool = False,
) -> ParsedSearchQuery:
    """Validate and normalize search facets and preset defaults prior to network I/O."""
    norm_preset = normalize_search_preset(preset)

    from poe2brain.knowledge.zh_aliases import translate_zh_query

    cls_inc_raw, cls_exc_raw = _split_include_exclude(class_name)
    asc_inc_raw, asc_exc_raw = _split_include_exclude(ascendancy)
    sk_inc_raw, sk_exc_raw = _split_include_exclude(skill)
    sup_inc_raw, sup_exc_raw = _split_include_exclude(support_gem)
    uniq_inc_raw, uniq_exc_raw = _split_include_exclude(unique_item)
    ks_inc_raw, ks_exc_raw = _split_include_exclude(keystone)
    weap_inc_raw, weap_exc_raw = _split_include_exclude(weapon_type)

    sk_inc = [translate_zh_query(t) for t in sk_inc_raw]
    sk_exc = [translate_zh_query(t) for t in sk_exc_raw]
    sup_inc = [translate_zh_query(t) for t in sup_inc_raw]
    sup_exc = [translate_zh_query(t) for t in sup_exc_raw]
    uniq_inc = [translate_zh_query(t) for t in uniq_inc_raw]
    uniq_exc = [translate_zh_query(t) for t in uniq_exc_raw]
    ks_inc = [translate_zh_query(t) for t in ks_inc_raw]
    ks_exc = [translate_zh_query(t) for t in ks_exc_raw]
    weap_inc = [translate_zh_query(t) for t in weap_inc_raw]
    weap_exc = [translate_zh_query(t) for t in weap_exc_raw]

    for tok in (*cls_inc_raw, *cls_exc_raw, *asc_inc_raw, *asc_exc_raw):
        validate_not_poe1_trap(tok)

    cls_inc = [resolve_ascendancy_alias(t) for t in cls_inc_raw]
    cls_exc = [resolve_ascendancy_alias(t) for t in cls_exc_raw]
    asc_inc = [resolve_ascendancy_alias(t) for t in asc_inc_raw]
    asc_exc = [resolve_ascendancy_alias(t) for t in asc_exc_raw]

    eff_sort = resolve_preset_sort(norm_preset, sort_by)
    eff_ssf_first = bool(ssf_viable_first)

    excl_terms = [translate_zh_query(u.strip()) for u in (exclude_uniques or ()) if u and u.strip()]
    excl_terms.extend(uniq_exc)

    uniq_inc_norms = {_norm_token(u) for u in uniq_inc}
    if norm_preset == "sleeper" and "temporalis" not in uniq_inc_norms:
        excl_terms.append("Temporalis")
    elif norm_preset == "league_start":
        for chase_u in _LEAGUE_START_EXCLUDED_UNIQUES:
            if _norm_token(chase_u) not in uniq_inc_norms:
                excl_terms.append(chase_u)
    excl_terms = list(dict.fromkeys(excl_terms))

    applied_filters: dict[str, str | float] = {}
    if norm_preset:
        applied_filters["preset"] = norm_preset
    if class_name:
        applied_filters["class_name"] = class_name.strip()
    if ascendancy:
        applied_filters["ascendancy"] = (
            asc_inc[0] if (len(asc_inc) == 1 and not asc_exc) else ascendancy.strip()
        )
    if skill:
        applied_filters["skill"] = skill.strip()
    if support_gem:
        applied_filters["support_gem"] = support_gem.strip()
    if unique_item:
        applied_filters["unique_item"] = unique_item.strip()
    if excl_terms:
        applied_filters["exclude_uniques"] = ", ".join(excl_terms)
    if max_uniques is not None:
        applied_filters["max_uniques"] = int(max_uniques)
    if keystone:
        applied_filters["keystone"] = keystone.strip()
    if weapon_type:
        applied_filters["weapon_type"] = weapon_type.strip()
    if min_dps is not None:
        applied_filters["min_dps"] = float(min_dps)
    if min_ehp is not None:
        applied_filters["min_ehp"] = float(min_ehp)

    return ParsedSearchQuery(
        norm_preset=norm_preset,
        eff_sort=eff_sort,
        eff_ssf_first=eff_ssf_first,
        cls_inc=cls_inc,
        cls_exc=cls_exc,
        asc_inc=asc_inc,
        asc_exc=asc_exc,
        sk_inc=sk_inc,
        sk_exc=sk_exc,
        sup_inc=sup_inc,
        sup_exc=sup_exc,
        uniq_inc=uniq_inc,
        excl_terms=excl_terms,
        ks_inc=ks_inc,
        ks_exc=ks_exc,
        weap_inc=weap_inc,
        weap_exc=weap_exc,
        eff_max_uniques=max_uniques,
        eff_min_dps=min_dps,
        eff_min_ehp=min_ehp,
        applied_filters=applied_filters,
    )


def filter_and_rank_builds(
    corpus: Sequence[Mapping[str, Any]],
    query: ParsedSearchQuery,
    *,
    primary_snap: NinjaSnapshotInfo,
    limit: int = 15,
) -> RankedBuildsResult:
    """Filter, preset-gate, score, rank, and aggregate builds from the loaded corpus."""
    skill_vocab: dict[str, str] = {}
    supp_vocab: dict[str, str] = {}
    uniq_vocab: dict[str, str] = {}
    ks_vocab: dict[str, str] = {}
    asc_vocab: dict[str, str] = {}
    corpus_skill_counts: dict[str, int] = defaultdict(int)
    for r in corpus:
        if r.get("ascendancy_name"):
            asc_vocab[_norm_token(r["ascendancy_name"])] = r["ascendancy_name"]
        for s in r.get("active_skills") or ():
            skill_vocab[_norm_token(s)] = s
        ms_r = r.get("main_skill")
        if ms_r:
            skill_vocab[_norm_token(ms_r)] = ms_r
            corpus_skill_counts[_norm_token(str(ms_r))] += 1
        for g in r.get("support_gems") or ():
            supp_vocab[_norm_token(g)] = g
        for u in r.get("unique_items") or ():
            uniq_vocab[_norm_token(u)] = u
        for k in r.get("keystones") or ():
            ks_vocab[_norm_token(k)] = k

    live_asc_share: dict[str, float] = {}
    for st in primary_snap.class_statistics:
        key_name = st.ascendancy_name or st.class_name
        if key_name:
            live_asc_share[_norm_token(key_name)] = round(float(st.share_pct), 2)

    base_classes = get_locale_catalog().en_by_category_lower["class"]

    def matches_class(term: str, base: str, ascendancy: str) -> bool:
        norm = _norm_token(term)
        if norm in base_classes:
            return norm == _norm_token(base)
        return matches_term_in_list(term, (base, ascendancy), asc_vocab)

    corpus_levels = sorted(int(r.get("level") or 1) for r in corpus)
    if corpus_levels:
        p90_idx = min(len(corpus_levels) - 1, int(len(corpus_levels) * 0.90))
        high_level_cutoff = min(90, max(75, corpus_levels[p90_idx]))
    else:
        high_level_cutoff = 90

    matched: list[dict[str, Any]] = []
    for raw_rec in corpus:
        base = str(raw_rec.get("class_name") or "")
        asc_val = str(raw_rec.get("ascendancy_name") or "")
        if query.cls_inc and not any(matches_class(t, base, asc_val) for t in query.cls_inc):
            continue
        if any(matches_class(t, base, asc_val) for t in query.cls_exc):
            continue

        if query.asc_inc and not any(
            matches_term_in_list(t, [asc_val], asc_vocab) for t in query.asc_inc
        ):
            continue
        if query.asc_exc and any(
            matches_term_in_list(t, [asc_val], asc_vocab) for t in query.asc_exc
        ):
            continue

        sk_cands = list(raw_rec.get("active_skills") or [])
        if raw_rec.get("main_skill") and raw_rec["main_skill"] not in sk_cands:
            sk_cands.insert(0, raw_rec["main_skill"])
        if query.sk_inc and not any(
            matches_term_in_list(eq, sk_cands, skill_vocab)
            for t in query.sk_inc
            for eq in _expand_skill_terms(t)
        ):
            continue
        if query.sk_exc and any(
            matches_term_in_list(eq, sk_cands, skill_vocab)
            for t in query.sk_exc
            for eq in _expand_skill_terms(t)
        ):
            continue

        rec_supps = raw_rec.get("support_gems") or ()
        if query.sup_inc and not any(
            matches_term_in_list(t, rec_supps, supp_vocab) for t in query.sup_inc
        ):
            continue
        if query.sup_exc and any(
            matches_term_in_list(t, rec_supps, supp_vocab) for t in query.sup_exc
        ):
            continue

        rec_uniques = raw_rec.get("unique_items") or ()
        if query.uniq_inc and not any(
            matches_term_in_list(t, rec_uniques, uniq_vocab) for t in query.uniq_inc
        ):
            continue
        if query.excl_terms and any(
            matches_term_in_list(ex_u, rec_uniques, uniq_vocab) for ex_u in query.excl_terms
        ):
            continue
        if query.eff_max_uniques is not None and len(rec_uniques) > query.eff_max_uniques:
            continue

        ks_and_notables = list(raw_rec.get("keystones") or []) + list(
            raw_rec.get("ascendancy_notables") or []
        )
        if query.ks_inc and not any(
            matches_term_in_list(t, ks_and_notables, ks_vocab) for t in query.ks_inc
        ):
            continue
        if query.ks_exc and any(
            matches_term_in_list(t, ks_and_notables, ks_vocab) for t in query.ks_exc
        ):
            continue

        rec_weapons = raw_rec.get("weapon_types") or ()
        rec_keystones = raw_rec.get("keystones") or ()
        if query.weap_inc and not any(
            matches_weapon(t, rec_weapons, rec_keystones) for t in query.weap_inc
        ):
            continue
        if query.weap_exc and any(
            matches_weapon(t, rec_weapons, rec_keystones) for t in query.weap_exc
        ):
            continue

        ms_main = raw_rec.get("main_skill")
        if ms_main and all(is_non_primary_skill(name) for name in _expand_skill_terms(ms_main)):
            ms_main = next(
                (
                    sk for sk in sk_cands
                    if any(not is_non_primary_skill(name) for name in _expand_skill_terms(sk))
                ),
                None,
            )
        # A utility-only or zero-damage export can still carry a stale aggregate FullDPS.
        if (
            not ms_main
            and (sk_cands or raw_rec.get("effective_dps") or raw_rec.get("pob_code"))
            and (query.eff_sort == "dps" or query.eff_min_dps is not None)
        ):
            continue

        dew_dps = raw_rec.get("dewatered_dps")
        real_dps = (
            float(dew_dps)
            if (dew_dps is not None and float(dew_dps) > 0.0)
            else float(raw_rec.get("effective_dps") or 0.0)
        )
        dew_ehp = raw_rec.get("dewatered_ehp")
        real_ehp = (
            float(dew_ehp)
            if (dew_ehp is not None and float(dew_ehp) > 0.0)
            else float(raw_rec.get("total_ehp") or 0.0)
        )
        if (
            query.eff_min_dps is not None
            and float(raw_rec.get("effective_dps") or 0.0) < query.eff_min_dps
        ):
            continue
        if (
            query.eff_min_ehp is not None
            and float(raw_rec.get("total_ehp") or 0.0) < query.eff_min_ehp
        ):
            continue

        mob_tags, chase_uniques = _derive_mobility_and_chase(raw_rec)
        dps_unreliable, combo_factors = _resolve_record_combo_unreliability(raw_rec)
        rec_level = int(raw_rec.get("level") or 1)
        asc_key = _norm_token(asc_val or str(raw_rec.get("class_name") or ""))
        asc_share = live_asc_share.get(asc_key)
        ms_val = raw_rec.get("movement_speed_mod")
        ms_f = float(ms_val) if (ms_val is not None and float(ms_val) > 0.0) else 1.0

        if not passes_preset_gate(
            query.norm_preset,
            has_class_or_asc_filter=bool(query.cls_inc or query.asc_inc),
            asc_share=asc_share,
            real_dps=real_dps,
            real_ehp=real_ehp,
            eff_min_dps=query.eff_min_dps,
            eff_min_ehp=query.eff_min_ehp,
            ms_f=ms_f,
            mob_tags=mob_tags,
            phys_mh=raw_rec.get("phys_max_hit"),
            chaos_mh=raw_rec.get("chaos_max_hit"),
            chaos_imm=bool(raw_rec.get("chaos_immune", False)),
            sheet_dps_unreliable=dps_unreliable,
            level=rec_level,
            high_level_cutoff=high_level_cutoff,
        ):
            continue

        if ms_main:
            ms_norms = _expand_skill_norm_tokens(_norm_token(str(ms_main)))
            c_skill_cnt = max(1, sum(corpus_skill_counts.get(n, 0) for n in ms_norms))
        else:
            c_skill_cnt = 1
        s_score = _compute_sleeper_score(
            raw_rec,
            ascendancy_share_pct=asc_share,
            corpus_skill_count=c_skill_cnt,
            mobility_tags=mob_tags,
            t0_chase_uniques=chase_uniques,
            sheet_dps_unreliable=dps_unreliable,
            high_level_cutoff=high_level_cutoff,
        )

        enriched = dict(raw_rec)
        enriched["main_skill"] = ms_main
        enriched["ascendancy_share_pct"] = asc_share
        enriched["corpus_skill_count"] = c_skill_cnt
        enriched["mobility_tags"] = mob_tags
        enriched["t0_chase_uniques"] = chase_uniques
        enriched["sheet_dps_unreliable"] = dps_unreliable
        enriched["unmodeled_combo_factors"] = combo_factors
        enriched["sleeper_score"] = s_score
        matched.append(enriched)

    denom = len(matched)
    asc_counts: dict[str, int] = defaultdict(int)
    skill_counts: dict[str, int] = defaultdict(int)
    supp_counts: dict[str, int] = defaultdict(int)
    uniq_counts: dict[str, int] = defaultdict(int)
    ks_counts: dict[str, int] = defaultdict(int)
    anoint_counts: dict[str, int] = defaultdict(int)
    passive_node_counts: dict[str, int] = defaultdict(int)
    weap_counts: dict[str, int] = defaultdict(int)

    scoped_targets = [t for t in query.sk_inc if t.strip()]
    supports_scope = (
        f"queried_skill:{','.join(scoped_targets)}" if scoped_targets else "main_skill"
    )
    scoped_target_norms = [
        qn
        for t in scoped_targets
        for qn in _expand_skill_norm_tokens(_norm_token(t))
        if qn
    ]
    any_scoped_group_used = False

    def _group_matches_norms(grp: Mapping[str, Any], target_norms: Sequence[str]) -> bool:
        if not target_norms:
            return False
        act_list = [str(g) for g in (grp.get("active_gems") or ()) if g]
        if grp.get("active_skill"):
            act_list.insert(0, str(grp["active_skill"]))
        act_norms = [_norm_token(a) for a in act_list if _norm_token(a)]
        for tn in target_norms:
            for an in act_norms:
                if tn == an or tn in an:
                    return True
        return False

    for r in matched:
        asc_label = str(r.get("ascendancy_name") or r.get("class_name") or "Unknown")
        asc_counts[asc_label] += 1
        ms = r.get("main_skill")
        if ms:
            skill_counts[str(ms)] += 1

        raw_groups = r.get("skill_groups")
        raw_p_notables = r.get("passive_notables")
        raw_anoints = list(r.get("anoints") or ())
        pob_code_str = str(r.get("pob_code") or "").strip()

        need_xml = bool(pob_code_str) and (not raw_groups or not raw_p_notables)
        if need_xml:
            xml_groups, xml_notables, xml_keystones, xml_anoints = extract_pob2_heatmap_details(
                pob_code_str
            )
            if not raw_groups:
                raw_groups = xml_groups
            if not raw_p_notables:
                raw_p_notables = xml_notables
            if not raw_anoints and xml_anoints:
                raw_anoints = xml_anoints
        else:
            xml_keystones = []

        # Scope top_supports strictly to the queried skill (or main_skill) socket group!
        scoped_supps: set[str] = set()
        if isinstance(raw_groups, list) and raw_groups:
            target_norms = scoped_target_norms or ([_norm_token(str(ms))] if ms else [])
            matched_grps = [
                g
                for g in raw_groups
                if isinstance(g, Mapping) and _group_matches_norms(g, target_norms)
            ]
            if not matched_grps and not scoped_target_norms:
                matched_grps = [
                    g
                    for g in raw_groups
                    if isinstance(g, Mapping) and bool(g.get("is_main_group"))
                ]
            if matched_grps:
                any_scoped_group_used = True
                for grp in matched_grps:
                    for sg in grp.get("support_gems") or ():
                        if sg:
                            scoped_supps.add(str(sg))
        elif not pob_code_str:
            # Offline/synthetic mock records without skill_groups or pob_code
            scoped_supps = {str(g) for g in (r.get("support_gems") or ()) if g}

        for g in scoped_supps:
            supp_counts[g] += 1
        for u in set(r.get("unique_items") or ()):
            uniq_counts[str(u)] += 1
        build_keystones = {str(k) for k in (r.get("keystones") or ()) if k} | {
            str(k) for k in xml_keystones if k
        }
        for k in build_keystones:
            ks_counts[k] += 1
        for an in {str(a).strip() for a in raw_anoints if str(a).strip()}:
            anoint_counts[an] += 1
        build_passive_nodes = (
            {str(n) for n in (raw_p_notables or ()) if n}
            | {str(n) for n in (r.get("ascendancy_notables") or ()) if n}
            | build_keystones
        )
        for pn in build_passive_nodes:
            passive_node_counts[pn] += 1
        for w in set(r.get("weapon_types") or ()):
            weap_counts[str(w)] += 1

    if denom > 0 and not any_scoped_group_used and not scoped_targets:
        supports_scope = "all_gems"

    q_skill_norm = _norm_token(query.sk_inc[0]) if len(query.sk_inc) == 1 else ""
    q_uniq_norm = _norm_token(query.uniq_inc[0]) if len(query.uniq_inc) == 1 else ""
    t0_norms = {_norm_token(u): u for u in _T0_TRADE_CHASE_UNIQUES if _norm_token(u) != q_uniq_norm}

    ssf_notes = (
        detect_ssf_chase_codependencies(matched, t0_norms=t0_norms, q_uniq_norm=q_uniq_norm)
        if primary_snap.ssf
        else []
    )

    matched.sort(
        key=lambda r: build_sort_key(
            r,
            eff_sort=query.eff_sort,
            norm_preset=query.norm_preset,
            eff_ssf_first=query.eff_ssf_first,
            q_skill_norm=q_skill_norm,
            t0_norms=t0_norms,
        ),
        reverse=True,
    )
    eff_limit = max(1, min(limit, 100))
    top_records = [dict(r) for r in matched[:eff_limit]]

    xml_sample_size = sum(
        1
        for r in matched
        if (
            str(r.get("pob_code") or "").strip()
            or r.get("skill_groups")
            or r.get("passive_notables")
            or r.get("anoints")
        )
    )

    return RankedBuildsResult(
        matched=matched,
        top_records=top_records,
        xml_sample_size=xml_sample_size,
        top_ascendancies=_top_facets(asc_counts, denom),
        top_skills=_top_facets(skill_counts, denom),
        top_supports=_top_facets(supp_counts, denom),
        top_uniques=_top_facets(uniq_counts, denom),
        top_keystones=_top_facets(ks_counts, denom),
        top_anoints=_top_facets(anoint_counts, denom, limit=15),
        top_passive_nodes=_top_facets(passive_node_counts, denom, limit=20),
        top_weapons=_top_facets(weap_counts, denom),
        supports_scope=supports_scope,
        dps_distribution=_stat_summary(
            float(r["effective_dps"])
            for r in matched
            if r.get("main_skill") and r.get("effective_dps") is not None
        ),
        ehp_distribution=_stat_summary(float(r.get("total_ehp") or 0.0) for r in matched),
        life_distribution=_stat_summary(float(r.get("life") or 0.0) for r in matched),
        es_distribution=_stat_summary(float(r.get("energy_shield") or 0.0) for r in matched),
        ssf_notes=ssf_notes,
    )


def format_search_report(
    *,
    primary_snap: NinjaSnapshotInfo,
    corpus_total_builds: int,
    index_updated_at: str | None,
    index_sources: list[str],
    query: ParsedSearchQuery,
    ranked: RankedBuildsResult,
    entries: list[NinjaBuildEntry],
    notes: list[str],
    league_matched: bool = True,
    ninja_search_url: str | None = None,
) -> NinjaBuildSearchReport:
    mode_ascendancy_share = [
        NinjaFacetCount(
            name=st.ascendancy_name or st.class_name,
            count=st.character_count,
            share_pct=st.share_pct,
        )
        for st in sorted(
            primary_snap.class_statistics,
            key=lambda s: (-float(s.share_pct), s.ascendancy_name or s.class_name),
        )
    ]
    top_asc = ranked.top_ascendancies
    if not top_asc and mode_ascendancy_share:
        top_asc = mode_ascendancy_share[:12]
    resolved_search_url = (
        ninja_search_url
        if ninja_search_url is not None
        else build_ninja_search_url(primary_snap, query)
    )
    return NinjaBuildSearchReport(
        patch=POE2_PATCH,
        league=primary_snap.league_name,
        mode=primary_snap.mode,
        league_matched=league_matched,
        sample_size=len(ranked.matched),
        xml_sample_size=ranked.xml_sample_size,
        live_ladder_total=int(primary_snap.total_characters or 0),
        ninja_search_url=resolved_search_url,
        supports_scope=ranked.supports_scope,
        index_updated_at=index_updated_at,
        index_sources=index_sources,
        snapshot=primary_snap,
        corpus_total_builds=corpus_total_builds,
        matched_builds=len(ranked.matched),
        returned_builds=len(entries),
        preset=query.norm_preset,
        sort_by=query.eff_sort,
        applied_filters=query.applied_filters,
        mode_ascendancy_share=mode_ascendancy_share,
        top_ascendancies=top_asc,
        top_skills=ranked.top_skills,
        top_supports=ranked.top_supports,
        top_uniques=ranked.top_uniques,
        top_keystones=ranked.top_keystones,
        top_anoints=ranked.top_anoints,
        top_passive_nodes=ranked.top_passive_nodes,
        top_weapons=ranked.top_weapons,
        dps_distribution=ranked.dps_distribution,
        ehp_distribution=ranked.ehp_distribution,
        life_distribution=ranked.life_distribution,
        es_distribution=ranked.es_distribution,
        builds=entries,
        notes=notes,
    )
