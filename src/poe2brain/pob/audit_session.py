# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Mechanics that can make an apparently valid PoB2 measurement misleading."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from poe2brain.config import get_gamedata_db_path
from poe2brain.knowledge.db import GamedataDB
from poe2brain.models.builds import UnmodeledMechanicWarning
from poe2brain.pob.audit_synergies import (
    _allocated_passives,
    _group_on_weapon_set,
    _item_label,
    _item_mod_lines,
    _lookup_combo_skill_metadata,
    detect_unmodeled_combo_factors,
)
from poe2brain.pob.profile import (
    HELMET,
    THORNS,
    BuildSemanticProfile,
    creates_oil_ground,
    global_fire_gain,
)
from poe2brain.pob.slots import FLASK_SLOTS, WEAPON_SETS, normalize_slot_name, weapon_set_for_slot

_Record = Mapping[str, Any]
_CURSE_CAP = "skill_curses_cannot_apply_to_targets_above_level"
_HEAT = re.compile(r"\bconsumes? \d+ Heat\b", re.I)
_HEAT_PASSIVE = re.compile(r"^Skills consuming Heat\b", re.I)
_GRENADE = re.compile(r"\bGrenades?\b", re.I)


@dataclass
class SessionFindings:
    profile: BuildSemanticProfile | None = None
    warnings: list[UnmodeledMechanicWarning] = field(default_factory=list)
    node_notes: dict[int, str] = field(default_factory=dict)


def _flask_warnings(
    config: _Record, items: Sequence[_Record], profile: BuildSemanticProfile
) -> Iterator[UnmodeledMechanicWarning]:
    state = profile.combat_states[0] if profile.combat_states else None
    slots = state.active_slots if state else ()
    conditions = [k for k in state.inputs if k.startswith("conditionUsing")] if state else []
    settings = [f'{slot} active="true"' for slot in slots]
    settings.extend(f'{key}="true"' for key in conditions or ["conditionUsingFlask"])
    advice = "For a flask uptime test, set " + " and ".join(settings) + "."
    invalid = config.get("invalidFlaskInputs") or []
    ignored = [s for s in config.get("unparsedCustomMods") or () if "flask" in s.lower()]
    for code, lines, reason in (
        ("invalid_flask_config", invalid, "Unknown PoB2 flask input"),
        ("unparsed_flask_condition", ignored, "PoB2 ignored this custom modifier"),
    ):
        if lines:
            yield UnmodeledMechanicWarning(
                code=code,
                severity="high",
                skill_or_item=", ".join(lines),
                reason=f"{reason}: {', '.join(lines)}. {advice}",
            )
    inputs = config.get("input") or {}
    active = {i["slot"] for i in items if i.get("slot") in FLASK_SLOTS and i.get("active")}
    if profile.required_flasks:
        if all(
            inputs.get(f"conditionUsing{kind}Flask") is True
            or normalize_slot_name(kind + " Flask") in active
            for kind in profile.required_flasks
        ):
            return
    elif active or any(inputs.get(f"conditionUsing{kind}Flask") for kind in ("", "Life", "Mana")):
        return
    if profile.flask_sources:
        yield UnmodeledMechanicWarning(
            code="inactive_flask_condition",
            severity="high",
            skill_or_item=", ".join(profile.flask_sources),
            reason=f"Flask-dependent effects can measure zero. {advice}",
        )


def _gem_own_level(gem: _Record) -> int | None:
    """Gem's own level including corruption (`level + corruptLevel`), excluding gear bonuses."""
    if gem.get("level") is None:
        return None
    return max(1, int(gem["level"]) + int(gem.get("corruptLevel") or 0))


def _gem_effective_level(gem: _Record) -> int | None:
    """Effective skill level used for gameplay thresholds (prefers PoB2 `effectiveLevel`)."""
    if gem.get("effectiveLevel") is not None:
        return max(1, int(gem["effectiveLevel"]))
    return _gem_own_level(gem)


def _curse_warning(name: str, level: int, character_level: int) -> UnmodeledMechanicWarning | None:
    # Use the player skill, never monster or rogue-exile variants with the same name.
    with GamedataDB(auto_sync=False) as db:
        row = db.query_one(
            "SELECT level_scaling_json FROM skill_mechanics WHERE lower(name) = ? "
            "AND skill_id LIKE '%Player' AND stat_sets_json LIKE ?",
            (name.lower(), f"%{_CURSE_CAP}%"),
        )
    if not row:
        return None
    caps = {
        entry["gem_level"]: entry["stats"][_CURSE_CAP]
        for entry in json.loads(row["level_scaling_json"])
        if _CURSE_CAP in entry.get("stats", {})
    }
    cap = caps.get(level)
    target = min(character_level, 82)
    # Zero is the explicit removal of this restriction in the player gem's scaling.
    if not cap or cap >= target:
        return None
    recommended = min(
        (lv for lv, limit in caps.items() if limit == 0 or limit >= target), default=None
    )
    advice = f" Raise the gem to level {recommended}." if recommended else ""
    return UnmodeledMechanicWarning(
        code="curse_monster_level_cap",
        severity="high",
        skill_or_item=name,
        reason=f"{name} level {level} only affects monsters up to level {cap}. "
        f"Target monster level {target} exceeds the cap.{advice}",
    )


def gem_swap_warnings(before: _Record, after: _Record) -> list[str]:
    """Compare retained enabled gems within matched skill groups."""

    def enabled_gems(group: _Record) -> dict[tuple[str, int], _Record]:
        out: dict[tuple[str, int], _Record] = {}
        seen: dict[str, int] = {}
        for gem in group.get("gems") or ():
            name = gem.get("name") or gem.get("nameSpec")
            if name and gem.get("enabled", True):
                seen[name] = seen.get(name, 0) + 1
                out[(name, seen[name])] = gem
        return out

    before_all = list((before.get("skills") or {}).get("socketGroups") or ())
    after_all = list((after.get("skills") or {}).get("socketGroups") or ())
    before_enabled = [
        (i, g, enabled_gems(g)) for i, g in enumerate(before_all) if g.get("enabled", True)
    ]
    after_enabled = [
        (i, g, enabled_gems(g)) for i, g in enumerate(after_all) if g.get("enabled", True)
    ]

    matched_before: dict[int, dict[tuple[str, int], _Record]] = {}
    used_before: set[int] = set()

    # When the socketGroup table length is preserved (e.g. what_if edits or disabling a group),
    # match groups directly by stable index before falling back to gem-set overlap.
    same_table = len(before_all) == len(after_all)
    before_by_idx = {
        (g.get("index") if g.get("index") is not None else i): (i, g, gems_map)
        for i, g, gems_map in before_enabled
    }
    if same_table:
        for ai, ag, agems in after_enabled:
            a_key = ag.get("index") if ag.get("index") is not None else ai
            cand = before_by_idx.get(a_key)
            if cand is not None:
                bi, bg, bgems = cand
                if ({k[0] for k in agems} & {k[0] for k in bgems}) or (
                    ag.get("slot") is not None and ag.get("slot") == bg.get("slot")
                ):
                    matched_before[ai] = bgems
                    used_before.add(bi)

    # Match remaining groups (e.g. added/removed/reordered across compare_slots) by best overlap.
    for ai, ag, agems in after_enabled:
        if ai in matched_before:
            continue
        a_names = {k[0] for k in agems}
        best_score: tuple[int, int, int, int] = (0, 0, 0, 0)
        best_bi: int | None = None
        best_bgems: dict[tuple[str, int], _Record] | None = None
        for bi, bg, bgems in before_enabled:
            if bi in used_before:
                continue
            overlap = len(a_names & {k[0] for k in bgems})
            if overlap == 0:
                continue
            exact = sum(
                1
                for gk, gm in agems.items()
                if gk in bgems
                and _gem_own_level(gm) == _gem_own_level(bgems[gk])
                and gm.get("quality") == bgems[gk].get("quality")
            )
            same_slot = int(ag.get("slot") == bg.get("slot"))
            same_ws = int(ag.get("weaponSet") == bg.get("weaponSet"))
            score = (overlap, same_slot + same_ws, exact, -abs(ai - bi))
            if best_bi is None or score > best_score:
                best_score = score
                best_bi = bi
                best_bgems = bgems
        if best_bi is not None and best_bgems is not None:
            matched_before[ai] = best_bgems
            used_before.add(best_bi)

    path = get_gamedata_db_path()
    active = [
        gk[0]
        for _, _, agems in after_enabled
        for gk, g in agems.items()
        if not g.get("isSupport")
    ]
    metadata = _lookup_combo_skill_metadata(str(path.resolve()), path.stat().st_mtime_ns, active)
    warnings = []
    for ai, _, agems in after_enabled:
        old_group = matched_before.get(ai, {})
        for gk, gem in agems.items():
            name = gk[0]
            old = old_group.get(gk, {})
            for attribute, value, prior in (
                ("level", _gem_own_level(gem), _gem_own_level(old)),
                ("quality", gem.get("quality"), old.get("quality")),
            ):
                if value is not None and prior is not None and value < prior:
                    warnings.append(f"{name} {attribute} decreased from {prior} to {value}.")
            meta = metadata.get(name.lower())
            curse_level = _gem_effective_level(gem)
            if meta and _CURSE_CAP in meta["stat_ids"] and curse_level:
                if warning := _curse_warning(name, curse_level, after["stats"].level):
                    warnings.append(warning.reason)
    return warnings


def _oil_warning(
    items: Sequence[_Record],
    tree: _Record,
    passives: Mapping[int, tuple[str, tuple[str, ...]]],
    sets: Mapping[int, int],
    oil: Mapping[str, set[int]],
) -> UnmodeledMechanicWarning | None:
    sources = [(name, stats, sets.get(nid)) for nid, (name, stats) in passives.items()]
    for item in items:
        slot = item.get("slot") or ""
        ws = weapon_set_for_slot(slot)
        if slot.startswith("Jewel "):
            socket = int(slot.removeprefix("Jewel "))
            if socket not in tree.get("allocatedJewelSocketIds", [socket]):
                continue
            ws = sets.get(socket)
        sources.append((_item_label(item) or slot, _item_mod_lines(item), ws))

    thorns, fire, theft = [], [], []
    for name, lines, ws in sources:
        for text in lines:
            line = " ".join(re.sub(r"\{[^}]*\}", "", text).split())
            if THORNS.search(line):
                thorns.append((name, ws))
            if global_fire_gain(line):
                fire.append((name, ws))
            if "gain its modifiers" in line.lower() and "rare monster" in line.lower():
                theft.append((name, ws))
    risks = set()
    affected = set()
    for skill, bound in oil.items():
        compatible = [(name, ws) for name, ws in thorns if not ws or ws in bound]
        if not compatible:
            continue
        for name, ws in fire + theft:
            if ws and ws not in bound:
                continue
            for src, source_set in compatible:
                if ws and source_set and ws != source_set:
                    continue
                affected.add(skill)
                if (name, ws) in theft:
                    risks.add(f"{name} (only if a stolen modifier grants global Fire gain)")
                else:
                    risks.add(f"{src} + {name}")
    if risks:
        return UnmodeledMechanicWarning(
            code="oil_ground_thorns_fire",
            severity="critical",
            skill_or_item=", ".join(sorted(affected)),
            reason=f"{', '.join(sorted(risks))}: global Fire gain or conversion can make "
            "Physical Thorns ignite an enemy and light Oil Ground before the intended hit. "
            "Remove the global source or use skill-specific Fire gain.",
        )
    return None


def _helmet_warning(
    name: str, stat: str, helmet: _Record | None, raw: _Record
) -> UnmodeledMechanicWarning | None:
    match = HELMET.fullmatch(stat)
    if not match or not helmet:
        return None
    ailment, higher, lower = match.groups()
    flag = "BleedImmune" if ailment.lower() == "bleeding" else "PoisonImmune"
    a, b = (helmet.get(k.split()[0].lower()) for k in (higher, lower))
    if a is None or b is None or a <= b or raw.get(flag):
        return None
    return UnmodeledMechanicWarning(
        code="pob_helmet_immunity_blindspot",
        severity="high",
        skill_or_item=name,
        reason=f"Helmet {higher} {a} > {lower} {b} satisfies {ailment} immunity. "
        f"PoB2 may miss {flag}. Check this condition separately from EHP.",
    )


def session_findings(
    summary: Mapping[str, Any], *, level: int, include_combo: bool = False
) -> SessionFindings:
    """Inspect the same loaded skill, item and passive sets used for the measurement."""
    tree = summary.get("tree") or {}
    items = summary.get("items") or []
    config = summary.get("config") or {}
    raw = summary.get("rawStats") or summary.get("raw_pob_stats") or {}
    groups = (summary.get("skills") or {}).get("socketGroups") or ()
    profile = BuildSemanticProfile.from_summary(summary)
    found = SessionFindings(profile=profile)
    gems = []
    for group in groups:
        if not group.get("enabled", True):
            continue
        bound = {i for i in WEAPON_SETS if _group_on_weapon_set(group, i)}
        if not bound:
            continue
        for gem in group.get("gems") or ():
            name = gem.get("name") or gem.get("nameSpec")
            if name and gem.get("enabled", True):
                gems.append((name, gem, bound))

    active = [name for name, gem, _ in gems if not gem.get("isSupport")]
    path = get_gamedata_db_path()
    metadata = (
        _lookup_combo_skill_metadata(str(path.resolve()), path.stat().st_mtime_ns, active)
        if path.is_file()
        else {}
    )
    matches = {"Heat-consuming": defaultdict(set), "Grenade": defaultdict(set)}
    oil = defaultdict(set)
    for name, gem, bound in gems:
        if gem.get("isSupport"):
            continue
        meta = metadata.get(name.lower())
        if not meta:
            continue
        lines = meta["const_lines"]
        if any(_HEAT.search(s) for s in lines):
            matches["Heat-consuming"][name].update(bound)
        if "Grenade" in meta["types"]:
            matches["Grenade"][name].update(bound)
        if creates_oil_ground(meta):
            oil[name].update(bound)
        curse_level = _gem_effective_level(gem)
        if level >= 65 and _CURSE_CAP in meta["stat_ids"] and curse_level:
            if warning := _curse_warning(name, curse_level, level):
                found.warnings.append(warning)

    sets = {int(nid): ws for ws in WEAPON_SETS for nid in tree.get(f"weaponSet{ws}NodeIds") or ()}
    notables = set()
    for node in tree.get("notables") or ():
        if node.get("id") is not None:
            nid = int(node["id"])
            notables.add(nid)
            if node.get("weaponSet"):
                sets[nid] = int(node["weaponSet"])
    helmet = next((i for i in items if i.get("slot") == "Helmet"), None)
    idle = defaultdict(dict)
    passives = _allocated_passives(tree)
    for nid, (name, stats) in passives.items():
        ws = sets.get(nid)
        for text in stats:
            stat = " ".join(text.split())
            if warning := _helmet_warning(name, stat, helmet, raw):
                found.warnings.append(warning)
                found.node_notes[nid] = warning.reason
            heat = _HEAT_PASSIVE.search(stat)
            if not heat and not _GRENADE.search(stat):
                continue
            kind = "Heat-consuming" if heat else "Grenade"
            skills = [n for n, bound in matches[kind].items() if not ws or ws in bound]
            if ws and not skills:
                idle[ws, kind][nid] = name
            elif heat:
                note = f'PoB2 cannot parse "{stat}".'
                if skills:
                    note += f" A zero DPS delta omits this effect on {', '.join(skills)}."
                    found.node_notes[nid] = note
                else:
                    note += " No enabled skill consumes Heat."
                found.warnings.append(
                    UnmodeledMechanicWarning(
                        code="unparsed_heat_passive",
                        severity="high",
                        skill_or_item=name,
                        reason=note,
                    )
                )

    for (ws, kind), nodes in idle.items():
        if kind == "Grenade" and len(nodes) < 3 and not notables.intersection(nodes):
            continue
        target = ", ".join(matches[kind]) or f"a {kind} skill"
        found.warnings.append(
            UnmodeledMechanicWarning(
                code="weapon_set_passive_mismatch",
                severity="high",
                skill_or_item=f"Weapon Set {ws}",
                reason=f"Weapon Set {ws} has {len(nodes)} {kind} passive(s) including "
                f"{next(iter(nodes.values()))}, but no matching enabled skill. "
                f"Bind {target} to Weapon Set {ws} or move the passives.",
            )
        )
    found.warnings.extend(_flask_warnings(config, items, profile))
    if oil and (warning := _oil_warning(items, tree, passives, sets, oil)):
        found.warnings.append(warning)
    if include_combo:
        found.warnings.extend(detect_unmodeled_combo_factors(active)[2])
    return found
