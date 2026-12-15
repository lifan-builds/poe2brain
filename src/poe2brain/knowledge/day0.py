# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Version-agnostic Day-0 closed-book structural synergy analyzer.

Classifies ascendancy notables, meta/trigger Spirit gems, and build-enabling
uniques purely from raw static gamedata (zero ladder shares, prices, or
hardcoded patch-specific rankings).
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from pydantic import Field

from poe2brain.config import get_gamedata_db_path
from poe2brain.knowledge.meta import AscendancyDetail, AscendancyNotable
from poe2brain.knowledge.patch_deltas import lookup_1_0_delta, merge_unique_1_0_delta_mods
from poe2brain.models.common import Poe2Model


class NotableSynergyTag(Poe2Model):
    notable_name: str
    min_points: int | None = None
    prereq_notables: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    advisories: list[str] = Field(default_factory=list)


class AscendancySynergyProfile(Poe2Model):
    ascendancy_name: str
    class_name: str
    max_notables_in_8pt: int
    gateway_count: int
    payload_highlights: list[str] = Field(default_factory=list)
    synergy_flags: list[str] = Field(default_factory=list)
    advisories: list[str] = Field(default_factory=list)
    notable_tags: list[NotableSynergyTag] = Field(default_factory=list)


class PatchNoveltyEntry(Poe2Model):
    ascendancy_name: str
    class_name: str
    status: str  # NEW_ASCENDANCY | MAJOR_REWORK | MODIFIED | NERFED | UNCHANGED
    added_count: int = 0
    removed_count: int = 0
    modified_count: int = 0
    cannibalized_by_siblings: list[str] = Field(default_factory=list)


class Day0MetaGemEntry(Poe2Model):
    name: str
    spirit_reservation_l20: int | None = None
    mana_cost_l20: int | None = None
    tags: list[str] = Field(default_factory=list)
    alt_quality_stats: list[str] = Field(default_factory=list)
    description: str = ""


class Day0ActiveSkillEntry(Poe2Model):
    name: str
    mana_cost_l20: int | None = None
    cooldown: float | None = None
    tags: list[str] = Field(default_factory=list)
    skill_types: list[str] = Field(default_factory=list)
    quality_stats: list[str] = Field(default_factory=list)
    alt_quality_stats: list[str] = Field(default_factory=list)
    constant_stats: list[str] = Field(default_factory=list)
    description: str = ""


class Day0UniqueEnablerEntry(Poe2Model):
    name: str
    base_type: str
    category: str
    matched_mods: list[str] = Field(default_factory=list)


class Day0TriggerAndEnablerCatalog(Poe2Model):
    meta_and_spirit_gems: list[Day0MetaGemEntry] = Field(default_factory=list)
    active_skills: list[Day0ActiveSkillEntry] = Field(default_factory=list)
    enabler_uniques: dict[str, list[Day0UniqueEnablerEntry]] = Field(default_factory=dict)


_TAG_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "resource_replacement",
        re.compile(
            r"(?:replace\s+mana|instead\s+of\s+mana|have\s+no\s+spirit|"
            r"gain\s+(?:a\s+base\s+)?life\s+costs?|costs?\s+also\s+life|spend\s+life\s+instead|"
            r"infernal\s+flame|blood\s+magic|maximum\s+nightguard)",
            re.I,
        ),
        "Resource replacement can remove Mana bottlenecks for rapid Meta-Trigger loops "
        "(Cast on Critical / Cast on Elemental Ailment / Cast on Block) or unlock zero-Spirit "
        "uniques; evaluate paired with mitigation gear/keystones, not only raw self-cost.",
    ),
    (
        "ailment_bridge",
        re.compile(
            r"(?:all\s+damage.*(?:contributes?\s+to|can)\s+"
            r"(?:flammability|ignite|freeze|shock|chill|electrocute|poison|bleed|pin)|"
            r"damage\s+can\s+(?:ignite|shock|freeze|pin)|"
            r"apply\s+an\s+additional\s+(?:shock|ignite|curse)|"
            r"necrotic\s+poison|inflicts?\s+decay|opening\s+blows|"
            r"projectile\s+damage\s+builds\s+pin)",
            re.I,
        ),
        "Cross-element ailment bridge enables self-looping Cast on Elemental Ailment / "
        "Trinity / Double-Ailment or screen-wide CC locks across non-matching skill types.",
    ),
    (
        "universal_chassis",
        re.compile(
            r"(?:additional\s+rune(?:-only)?\s+sockets?|tattoo\s+runes?|"
            r"transformed\s+into\s+more\s+powerful\s+related\s+modifiers|"
            r"upgraded\s+into\s+stronger|additional\s+ring\s+slot|additional\s+charm|"
            r"allocate\s+passives?\s+from|starting\s+point|"
            r"attribute\s+passive\s+skills\s+can\s+instead\s+grant|"
            r"\+\d+\s+to\s+level\s+of\s+all|effect\s+of\s+small\s+passive\s+skills|"
            r"bonded\s+modifiers?|gem\s+quality\s+grants\s+socketed\s+skills|"
            r"secondary\s+quality|alternate\s+quality|"
            r"weapon\s+set\s+skill\s+points|equip.*staff.*focus)",
            re.I,
        ),
        "Universal multi-skill & defensive gearing chassis — evaluate across Spells, Attacks, "
        "and HC trade gear rather than pigeonholing into one starter archetype.",
    ),
    (
        "crit_engine",
        re.compile(
            r"(?:more\s+critical\s+damage\s+bonus|critical\s+hit\s+chance\s+is\s+\d+|"
            r"inevitable\s+crit|reroll.*critical|critical\s+hits?\s+ignore|"
            r"base\s+critical\s+hit\s+chance|critical\s+weakness|"
            r"excess\s+chance\s+to\s+hit.*critical)",
            re.I,
        ),
        "High multiplicative Crit engine — must be evaluated on geared Crit/CoC templates "
        "(bare 0%-crit probes severely under-report true DPS scaling).",
    ),
    (
        "meta_or_cd_engine",
        re.compile(
            r"(?:meta\s+skill|cooldown\s+recovery|reset.*cooldown|chance\s+to\s+echo|"
            r"chance\s+to\s+repeat|trigger\s+socketed|energy\s+gained|"
            r"persistent\s+buff.*reservation|command\s+skills?)",
            re.I,
        ),
        "Meta-trigger / Cooldown / Echo multiplier — often partially unmodeled in single-skill "
        "static PoB2 probes; verify trigger cadence and CDR scaling.",
    ),
    (
        "companion_totem_minion",
        re.compile(
            r"(?:companion|totem\s+limit|maximum.*totems?|minion|djinn|offering|"
            r"manifest\s+weapon|ancestral\s+spirits?|unholy\s+might|beasts?\s+in\s+your)",
            re.I,
        ),
        "Companion / Totem / Minion scaling — check multi-body damage transfer, "
        "hit-redirection EHP, and PoB2 per-body/companion under-counting caveats.",
    ),
    (
        "defense_layer",
        re.compile(
            r"(?:maximum\s+(?:fire|cold|lightning|chaos|all\s+elemental)\s+resistance|"
            r"damage.*taken\s+as\s+(?:fire|cold|lightning|chaos)|"
            r"block\s+chance|less\s+damage\s+taken|take\s+\d+%\s+less\s+damage|"
            r"cannot\s+change\s+while\s+you\s+have\s+energy\s+shield|"
            r"extra\s+damage\s+from\s+critical\s+hits|deflection|sorcery\s+ward|nightguard|"
            r"energy\s+shield\s+recharge|overflow.*(?:life|energy\s+shield)|"
            r"taken\s+from\s+mana\s+before\s+life|prevented.*over\s+\d+\s+seconds|"
            r"added\s+to\s+armour|more\s+maximum\s+life|more\s+armour)",
            re.I,
        ),
        "Direct mitigation / max-hit survival layer — verify both raw EHP and synergy with "
        "HC trade gear.",
    ),
    (
        "friction_tax",
        re.compile(
            r"(?:-\d+%\s+to\s+(?:all\s+)?elemental\s+resistances|"
            r"\d+%\s+(?:less|reduced)\s+(?:armour|evasion|spirit|maximum\s+mana|maximum\s+life|"
            r"movement\s+speed|poison\s+duration)|"
            r"you\s+have\s+no\s+spirit|charms?\s+cannot\s+be\s+used|normal\s+body\s+armour|"
            r"lose.*when\s+hit|cannot\s+gain\s+(?:spirit|power\s+charges)\s+(?:from|while))",
            re.I,
        ),
        "Hard mechanical constraint or friction tax — check whether it restricts Day-0/SSF "
        "adoption or can be bypassed via specific gear/build structure.",
    ),
]


def _notable_full_text(notable: AscendancyNotable) -> str:
    parts = [notable.name, *notable.stats]
    for opt in notable.choice_options:
        parts.append(opt.name)
        parts.extend(opt.stats)
    return " | ".join(parts)


def _max_notables_in_budget(notables: list[AscendancyNotable], budget: int = 8) -> int:
    """Compute exact maximum legal notables achievable within `budget` ascendancy points."""
    by_name = {n.name: n for n in notables}
    # Incremental cost of taking a notable once its prerequisites are already taken.
    inc_cost: dict[str, int] = {}
    for n in notables:
        mp = n.min_points if n.min_points is not None else 2
        if n.prereq_notables:
            parent_mp = max(
                (
                    by_name[p].min_points
                    for p in n.prereq_notables
                    if p in by_name and by_name[p].min_points is not None
                ),
                default=0,
            )
            inc_cost[n.name] = max(1, mp - parent_mp)
        else:
            inc_cost[n.name] = max(1, mp)

    names = list(by_name.keys())
    best = 0

    def dfs(idx: int, chosen: set[str], spent: int) -> None:
        nonlocal best
        if len(chosen) > best:
            best = len(chosen)
        if idx >= len(names) or spent >= budget:
            return
        # Upper-bound prune
        if len(chosen) + (len(names) - idx) <= best:
            return
        nm = names[idx]
        req = {nm} | set(by_name[nm].prereq_notables)
        new_nodes = [x for x in req if x not in chosen and x in inc_cost]
        add_cost = sum(inc_cost[x] for x in new_nodes)
        if spent + add_cost <= budget:
            dfs(idx + 1, chosen | set(new_nodes), spent + add_cost)
        dfs(idx + 1, chosen, spent)

    # Order by min_points ascending so prerequisites appear early
    names.sort(key=lambda nm: (by_name[nm].min_points or 2, nm))
    dfs(0, set(), 0)
    return best


def analyze_ascendancy_synergies(detail: AscendancyDetail) -> AscendancySynergyProfile:
    """Classify all notables in an AscendancyDetail purely by stat patterns."""
    granted_by_name = {g.name.lower(): g for g in detail.granted_skill_details}
    notable_tags: list[NotableSynergyTag] = []
    agg_flags: list[str] = []
    agg_advisories: list[str] = []

    for n in detail.notables:
        text = _notable_full_text(n)
        tags: list[str] = []
        advs: list[str] = []
        for tag, pat, advisory in _TAG_PATTERNS:
            if pat.search(text):
                tags.append(tag)
                advs.append(advisory)
                if tag not in agg_flags:
                    agg_flags.append(tag)
                if advisory not in agg_advisories:
                    agg_advisories.append(advisory)

        matched_gs = [
            granted_by_name[sk.lower()]
            for sk in [*n.granted_skills, n.name]
            if sk.lower() in granted_by_name
        ]
        if matched_gs:
            if "granted_skill_payload" not in tags:
                tags.append("granted_skill_payload")
            if "granted_skill_payload" not in agg_flags:
                agg_flags.append("granted_skill_payload")
            for gs in matched_gs:
                bits = [gs.name]
                if gs.base_effectiveness is not None:
                    bits.append(f"baseEff={gs.base_effectiveness}")
                if gs.base_multiplier_l20 is not None:
                    bits.append(f"L20Mult={gs.base_multiplier_l20}x")
                if gs.cooldown is not None:
                    bits.append(f"CD={gs.cooldown}s")
                advs.append(f"Granted skill payload: {' | '.join(bits)}")

        notable_tags.append(
            NotableSynergyTag(
                notable_name=n.name,
                min_points=n.min_points,
                prereq_notables=list(n.prereq_notables),
                tags=tags,
                advisories=advs,
            )
        )

    max_notables = _max_notables_in_budget(detail.notables, budget=8)
    gateways = sum(1 for n in detail.notables if not n.prereq_notables)
    if max_notables <= 3:
        agg_advisories.append(
            f"Point-economy constraint: mandatory gateway caps 8-point builds at "
            f"{max_notables} total notables (verify illegal 9-point branch combinations!)."
        )
    elif max_notables >= 5:
        agg_advisories.append(
            f"Point-economy advantage: 1-point nodes allow up to {max_notables} notables "
            f"within 8 ascendancy points."
        )

    payload_highlights: list[str] = []
    for gs in detail.granted_skill_details:
        if gs.base_effectiveness is not None and gs.base_effectiveness >= 2.0:
            ratio = round(gs.base_effectiveness / 4.0, 2)
            payload_highlights.append(
                f"{gs.name} (spell baseEff={gs.base_effectiveness}, {ratio}x median spell)"
            )
        elif gs.base_multiplier_l20 is not None and gs.base_multiplier_l20 >= 1.5:
            ratio = round(gs.base_multiplier_l20 / 1.8, 2)
            payload_highlights.append(
                f"{gs.name} (attack L20Mult={gs.base_multiplier_l20}x, {ratio}x median attack)"
            )

    return AscendancySynergyProfile(
        ascendancy_name=detail.name,
        class_name=detail.class_name,
        max_notables_in_8pt=max_notables,
        gateway_count=gateways,
        payload_highlights=payload_highlights,
        synergy_flags=agg_flags,
        advisories=agg_advisories,
        notable_tags=notable_tags,
    )


def _substantive_stat_signature(stats: list[str]) -> list[str]:
    """Normalize line-order, case, and punctuation to ignore cosmetic-only patch diffs."""
    return sorted(re.sub(r"\s+", " ", s.strip().lower()).rstrip(".") for s in stats if s.strip())


def compute_patch_novelty_matrix(
    details: list[AscendancyDetail],
) -> dict[str, PatchNoveltyEntry]:
    """Classify patch novelty & intra-class sibling cannibalization purely from patch_diff."""
    raw_status: dict[str, PatchNoveltyEntry] = {}
    by_class: dict[str, list[PatchNoveltyEntry]] = {}

    for d in details:
        pd = d.patch_diff
        if pd is None:
            status = "UNCHANGED"
            added, removed, modified = 0, 0, 0
        elif pd.is_new_in_patch:
            status = "NEW_ASCENDANCY"
            added, removed, modified = len(pd.added_notables), 0, 0
        else:
            added = len(pd.added_notables)
            removed = len(pd.removed_notables)
            substantive_mods = [
                mn
                for mn in pd.modified_notables
                if _substantive_stat_signature(mn.prev_stats)
                != _substantive_stat_signature(mn.curr_stats)
            ]
            modified = len(substantive_mods)
            if added + removed >= 3:
                status = "MAJOR_REWORK"
            elif added >= 1 and removed >= 1:
                status = "REWORKED_NOTABLES"
            elif added == 0 and removed == 0 and modified == 0:
                status = "UNCHANGED"
            else:
                nerf_hits = 0
                buff_hits = 0
                for mn in substantive_mods:
                    prev_s = " ".join(mn.prev_stats).lower()
                    curr_s = " ".join(mn.curr_stats).lower()
                    p_less = [
                        int(x)
                        for x in re.findall(
                            r"(\d+)%\s+less\s+(?:armour|evasion|poison\s+duration|maximum)",
                            prev_s,
                        )
                    ]
                    c_less = [
                        int(x)
                        for x in re.findall(
                            r"(\d+)%\s+less\s+(?:armour|evasion|poison\s+duration|maximum)",
                            curr_s,
                        )
                    ]
                    if p_less and c_less and max(c_less) > max(p_less):
                        nerf_hits += 1
                    p_ms = [
                        int(x)
                        for x in re.findall(r"(\d+)%\s+less\s+movement\s+speed\s+penalty", prev_s)
                    ]
                    c_ms = [
                        int(x)
                        for x in re.findall(r"(\d+)%\s+less\s+movement\s+speed\s+penalty", curr_s)
                    ]
                    if p_ms and c_ms and max(c_ms) < max(p_ms):
                        nerf_hits += 1
                    p_leech = [
                        int(x) for x in re.findall(r"(\d+)%\s+of\s+.*leeched", prev_s)
                    ]
                    c_leech = [
                        int(x) for x in re.findall(r"(\d+)%\s+of\s+.*leeched", curr_s)
                    ]
                    if p_leech and c_leech and max(c_leech) > max(p_leech):
                        buff_hits += 1
                if nerf_hits > 0 and buff_hits == 0 and added == 0:
                    status = "NERFED"
                elif buff_hits > 0 or added > 0 or removed > 0 or modified >= 2:
                    status = "BUFFED_OR_MODIFIED"
                else:
                    status = "UNCHANGED"

        entry = PatchNoveltyEntry(
            ascendancy_name=d.name,
            class_name=d.class_name,
            status=status,
            added_count=added,
            removed_count=removed,
            modified_count=modified,
        )
        raw_status[d.name] = entry
        by_class.setdefault(d.class_name, []).append(entry)

    # Only NEW_ASCENDANCY and >=3-node MAJOR_REWORK auto-flag sibling cannibalization
    pull_tiers = {"NEW_ASCENDANCY", "MAJOR_REWORK"}
    for _cls, siblings in by_class.items():
        headliners = [s.ascendancy_name for s in siblings if s.status in pull_tiers]
        for s in siblings:
            if s.status in {"UNCHANGED", "NERFED"} and headliners:
                s.cannibalized_by_siblings = [h for h in headliners if h != s.ascendancy_name]

    return raw_status


_UNIQUE_ENABLER_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "meta_trigger_and_cdr",
        re.compile(
            r"(?:cooldown\s+recovery|skills\s+have\s+-\d|trigger\s+level|"
            r"meta\s+skills?\s+gain|energy\s+gained|cast\s+on)",
            re.I,
        ),
    ),
    (
        "max_res_crit_immune_block",
        re.compile(
            r"(?:maximum\s+all\s+elemental|maximum\s+fire\s+resistance|"
            r"take\s+no\s+extra\s+damage\s+from\s+critical|"
            r"block\s+chance\s+is\s+lucky|maximum\s+block\s+chance|"
            r"guard|damage\s+is\s+taken\s+from\s+your\s+companion|"
            r"physical\s+damage\s+from\s+hits\s+taken\s+as)",
            re.I,
        ),
    ),
    (
        "sockets_and_rune_multipliers",
        re.compile(
            r"(?:increased\s+effect\s+of\s+socketed\s+runes|has\s+\d+\s+rune\s+sockets|"
            r"per\s+socketed\s+rune|socketed\s+soul\s+core|additional\s+rune)",
            re.I,
        ),
    ),
    (
        "resource_and_es_life_conversion",
        re.compile(
            r"(?:damage\s+is\s+taken\s+from\s+mana\s+before\s+life|"
            r"bypasses\s+energy\s+shield|spell\s+damage\s+per\s+\d+\s+maximum\s+life|"
            r"sacrifice\s+\d+%\s+of\s+your\s+life|life\s+leech\s+applies\s+to\s+energy|"
            r"gain.*as\s+extra\s+maximum\s+energy\s+shield|gain.*spirit\s+per)",
            re.I,
        ),
    ),
    (
        "crit_and_penetration",
        re.compile(
            r"(?:critical\s+hits?\s+ignore\s+enemy\s+elemental|"
            r"critical\s+damage\s+bonus\s+is|base\s+critical\s+hit\s+chance|"
            r"invert.*elemental\s+resistances|cannot\s+be\s+rerolled)",
            re.I,
        ),
    ),
    (
        "companion_totem_minion",
        re.compile(
            r"(?:maximum\s+number\s+of\s+totems|command\s+skill|"
            r"companions?\s+have|minions?\s+gain|presence\s+area\s+of\s+effect|"
            r"spirit\s+reservation\s+efficiency)",
            re.I,
        ),
    ),
    (
        "flask_instant_overflow_recovery",
        re.compile(
            r"(?:life\s+recovery\s+from\s+flasks\s+is\s+instant|"
            r"recovery\s+from\s+flasks\s+is\s+instant|"
            r"recovered\s+from\s+flasks\s+can\s+overflow|"
            r"life\s+regeneration\s+can\s+overflow|"
            r"can\s+overflow\s+maximum\s+(?:life|energy\s+shield)|"
            r"applies?\s+.*life\s+flask\s+constantly)",
            re.I,
        ),
    ),
]


def build_day0_trigger_and_enabler_catalog(
    db_path: Path | None = None,
) -> Day0TriggerAndEnablerCatalog:
    """Extract blind Meta/Spirit gems, active skills, and enabler uniques from SQLite."""
    from poe2brain.knowledge.db import GamedataDB

    path = db_path or get_gamedata_db_path()
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        tables = {
            r[0]
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        sm_by_name: dict[str, tuple[int, dict[str, object]]] = {}
        sm_by_id: dict[str, dict[str, object]] = {}
        if "skill_mechanics" in tables:
            for sr in con.execute(
                "SELECT skill_id, name, spirit_res_l20, mana_cost_l20, cooldown, "
                "skill_types_json, stat_sets_json FROM skill_mechanics ORDER BY skill_id"
            ).fetchall():
                sname = str(sr["name"] or "").strip()
                if not sname:
                    continue
                sid = str(sr["skill_id"] or "")
                if any(
                    tok in sid for tok in ("Monster", "Minion", "Boss", "RogueExile", "Delirium")
                ):
                    prio = 3
                elif (
                    sid.endswith("Player")
                    and "Ammo" not in sid
                    and not sid.startswith("Unique")
                ):
                    prio = 0
                elif sid.endswith("Player") and not sid.startswith("Unique"):
                    prio = 1
                else:
                    prio = 2
                stypes = [str(t) for t in json.loads(sr["skill_types_json"] or "[]")]
                cstats: list[str] = []
                for sset in json.loads(sr["stat_sets_json"] or "[]"):
                    if isinstance(sset, dict):
                        for cln in sset.get("constant_stats") or ():
                            clean_c = " ".join(str(cln).split())
                            if clean_c and clean_c not in cstats:
                                cstats.append(clean_c)
                row_meta: dict[str, object] = {
                    "spirit_res_l20": sr["spirit_res_l20"],
                    "mana_cost_l20": sr["mana_cost_l20"],
                    "cooldown": sr["cooldown"],
                    "skill_types": list(stypes),
                    "constant_stats": list(cstats),
                }
                if sid:
                    sm_by_id[sid] = row_meta

                skey = sname.lower()
                prev = sm_by_name.get(skey)
                if prev is not None and prev[0] < prio:
                    continue
                sp_val = sr["spirit_res_l20"]
                mn_val = sr["mana_cost_l20"]
                cd_val_row = sr["cooldown"]
                if prev is not None and prev[0] == prio:
                    prev_meta = prev[1]
                    for pt in prev_meta["skill_types"]:  # type: ignore[union-attr]
                        if pt not in stypes:
                            stypes.append(str(pt))
                    for pc in prev_meta["constant_stats"]:  # type: ignore[union-attr]
                        if pc not in cstats:
                            cstats.append(str(pc))
                    if prev_meta.get("spirit_res_l20") is not None:
                        sp_val = prev_meta["spirit_res_l20"]
                    if prev_meta.get("mana_cost_l20") is not None:
                        mn_val = prev_meta["mana_cost_l20"]
                    if prev_meta.get("cooldown") is not None:
                        cd_val_row = prev_meta["cooldown"]
                sm_by_name[skey] = (
                    prio,
                    {
                        "spirit_res_l20": sp_val,
                        "mana_cost_l20": mn_val,
                        "cooldown": cd_val_row,
                        "skill_types": stypes,
                        "constant_stats": cstats,
                    },
                )

        gem_cols = {
            str(c[1]) for c in con.execute("PRAGMA table_info(gems)").fetchall()
        }
        has_id_col = "id" in gem_cols
        has_alias_col = "alias_ids_json" in gem_cols
        if has_id_col and has_alias_col:
            extra_sel = ", id, alias_ids_json"
        elif has_id_col:
            extra_sel = ", id, '[]' AS alias_ids_json"
        else:
            extra_sel = ", '' AS id, '[]' AS alias_ids_json"
        order_expr = (
            "CASE WHEN id LIKE '%UniqueSkillGem%' THEN 1 ELSE 0 END, name"
            if has_id_col
            else "name"
        )
        gem_rows = con.execute(
            f"""
            SELECT name, gem_kind, tags_json, quality_stats_json,
                   alt_quality_stats_json, description{extra_sel}
            FROM gems
            WHERE is_live_poe2 = 1
              AND LOWER(gem_kind) NOT IN ('support', 'lineage_support')
            ORDER BY {order_expr}
            """
        ).fetchall()

        meta_gems: list[Day0MetaGemEntry] = []
        active_skills: list[Day0ActiveSkillEntry] = []
        seen_meta: set[str] = set()
        seen_active: set[str] = set()
        for r in gem_rows:
            nm = str(r["name"] or "").strip()
            if not nm:
                continue
            low_nm = nm.lower()
            gkind = str(r["gem_kind"] or "").lower()
            tags = [str(t) for t in json.loads(r["tags_json"] or "[]")]
            tags_low = {t.lower() for t in tags}
            q_stats = [str(q) for q in json.loads(r["quality_stats_json"] or "[]")]
            altq = [str(a) for a in json.loads(r["alt_quality_stats_json"] or "[]")]
            desc = str(r["description"] or "").strip()
            by_name_meta = sm_by_name.get(low_nm, (9, {}))[1]
            own_meta: dict[str, object] | None = None
            for aid in json.loads(r["alias_ids_json"] or "[]"):
                aid_str = str(aid or "").strip()
                if not aid_str:
                    continue
                if aid_str in sm_by_id:
                    own_meta = sm_by_id[aid_str]
                    break
                if aid_str.endswith("AmmoPlayer"):
                    act_id = aid_str.replace("AmmoPlayer", "Player")
                    if act_id in sm_by_id:
                        own_meta = sm_by_id[act_id]
                        break
            if own_meta is not None:
                merged_types = list(own_meta.get("skill_types") or [])  # type: ignore[arg-type]
                for bt in by_name_meta.get("skill_types") or ():  # type: ignore[union-attr]
                    if bt not in merged_types:
                        merged_types.append(bt)
                merged_cstats = list(own_meta.get("constant_stats") or [])  # type: ignore[arg-type]
                for bc in by_name_meta.get("constant_stats") or ():  # type: ignore[union-attr]
                    if bc not in merged_cstats:
                        merged_cstats.append(bc)
                sm_meta: dict[str, object] = {
                    "spirit_res_l20": (
                        own_meta["spirit_res_l20"]
                        if own_meta.get("spirit_res_l20") is not None
                        else by_name_meta.get("spirit_res_l20")
                    ),
                    "mana_cost_l20": (
                        own_meta["mana_cost_l20"]
                        if own_meta.get("mana_cost_l20") is not None
                        else by_name_meta.get("mana_cost_l20")
                    ),
                    "cooldown": (
                        own_meta["cooldown"]
                        if own_meta.get("cooldown") is not None
                        else by_name_meta.get("cooldown")
                    ),
                    "skill_types": merged_types,
                    "constant_stats": merged_cstats,
                }
            else:
                sm_meta = by_name_meta
            sp_l20 = sm_meta.get("spirit_res_l20")
            mana_l20 = sm_meta.get("mana_cost_l20")
            cd_val = sm_meta.get("cooldown")
            stypes = list(sm_meta.get("skill_types") or [])  # type: ignore[arg-type]
            cstats = list(sm_meta.get("constant_stats") or [])  # type: ignore[arg-type]

            is_meta_or_spirit = (
                (isinstance(sp_l20, int) and sp_l20 > 0)
                or "meta" in gkind
                or "spirit" in gkind
                or nm.startswith("Cast on ")
                or "meta" in tags_low
                or "persistent" in tags_low
            )
            if is_meta_or_spirit:
                if low_nm not in seen_meta:
                    seen_meta.add(low_nm)
                    meta_gems.append(
                        Day0MetaGemEntry(
                            name=nm,
                            spirit_reservation_l20=int(sp_l20)
                            if isinstance(sp_l20, (int, float))
                            else None,
                            mana_cost_l20=int(mana_l20)
                            if isinstance(mana_l20, (int, float))
                            else None,
                            tags=tags,
                            alt_quality_stats=altq,
                            description=desc,
                        )
                    )
            elif low_nm not in seen_active:
                seen_active.add(low_nm)
                active_skills.append(
                    Day0ActiveSkillEntry(
                        name=nm,
                        mana_cost_l20=int(mana_l20)
                        if isinstance(mana_l20, (int, float))
                        else None,
                        cooldown=float(cd_val) if isinstance(cd_val, (int, float)) else None,
                        tags=tags,
                        skill_types=[str(x) for x in stypes],
                        quality_stats=q_stats,
                        alt_quality_stats=altq,
                        constant_stats=[str(x) for x in cstats],
                        description=desc,
                    )
                )

        enablers: dict[str, list[Day0UniqueEnablerEntry]] = {
            cat: [] for cat, _ in _UNIQUE_ENABLER_PATTERNS
        }
        u_rows = con.execute(
            """
            SELECT name, base_type, implicits_json, explicits_json
            FROM uniques
            WHERE is_live_poe2 = 1
            ORDER BY name
            """
        ).fetchall()
        with GamedataDB(db_path=path, auto_sync=False) as gdb:
            for r in u_rows:
                nm = str(r["name"] or "").strip()
                bt = str(r["base_type"] or "").strip()
                raw_implicits = [
                    str(m).strip()
                    for m in json.loads(r["implicits_json"] or "[]")
                    if str(m).strip()
                ]
                raw_explicits = [
                    str(m).strip()
                    for m in json.loads(r["explicits_json"] or "[]")
                    if str(m).strip()
                ]
                delta = lookup_1_0_delta(nm, entity_type="unique", db=gdb)
                merged_explicits = (
                    merge_unique_1_0_delta_mods(nm, raw_explicits, delta=delta, db=gdb)
                    if delta is not None
                    else raw_explicits
                )
                mods = raw_implicits + merged_explicits
                for cat, pat in _UNIQUE_ENABLER_PATTERNS:
                    hits = [m for m in mods if pat.search(m)]
                    if hits:
                        enablers[cat].append(
                            Day0UniqueEnablerEntry(
                                name=nm,
                                base_type=bt,
                                category=cat,
                                matched_mods=hits[:5],
                            )
                        )
        return Day0TriggerAndEnablerCatalog(
            meta_and_spirit_gems=meta_gems,
            active_skills=active_skills,
            enabler_uniques=enablers,
        )
    finally:
        con.close()
