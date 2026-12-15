# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Clean-room PoE2 Passive Tree Wheel Ranking, Leaf Pruning & Weapon Set Audit."""

from __future__ import annotations

import json
import re
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import replace
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from poe2brain.config import POE2_PATCH
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.tree import (
    PassiveTree,
    TreeNode,
    _bfs_shortest_paths,
    _reconstruct_bfs_path,
    try_load_passive_tree,
)
from poe2brain.models.builds import (
    GoldRespecEstimate,
    SkillWeaponSetBinding,
    WeaponSetLabel,
    normalize_weapon_set_label,
)
from poe2brain.models.common import Poe2Model
from poe2brain.pob.bridge import Pob2Bridge, Pob2BridgeError
from poe2brain.pob.optimizer import PassiveNodeUpgrade
from poe2brain.pob.spirit.optimizer import _stats_by_weapon_set
from poe2brain.pob.stats import _to_build_stats

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService

MAX_WEAPON_SET_POINTS: int = 24
_WEAPON_SET_BONUS_RE = re.compile(
    r"(\d+)\s+passive\s+skill\s+points?\s+become\s+weapon\s+set\s+skill\s+points?",
    re.IGNORECASE,
)
TreeToolMode = Literal["rank-wheels", "prune", "weapon-set", "steiner"]
SkillRole = Literal[
    "curse_mark",
    "mobility",
    "utility_setup",
    "boss_burst",
    "persistent",
    "primary_clear",
]

# GGG PoE2 SkillType taxonomy buckets read from SQLite `skill_mechanics.skill_types_json`
_CURSE_MARK_SKILL_TYPES: frozenset[str] = frozenset({"AppliesCurse", "Mark", "IsBlasphemy"})
_MOBILITY_SKILL_TYPES: frozenset[str] = frozenset(
    {"Travel", "DodgeReplacement", "Movement", "Jumping"}
)
_PERSISTENT_SKILL_TYPES: frozenset[str] = frozenset(
    {
        "Persistent",
        "HasReservation",
        "OngoingSkill",
        "Aura",
        "Herald",
        "Meta",
        "Banner",
        "ReserveInAllSets",
    }
)
_UTILITY_SKILL_TYPES: frozenset[str] = frozenset(
    {
        "Warcry",
        "Offering",
        "SummonsTotem",
        "Orb",
        "Wall",
        "Grenade",
        "EmpowersOtherSkill",
        "ModifiesNextSkill",
        "GeneratesInfusion",
        "GeneratesRemnants",
        "CreatesGroundEffect",
        "CreatesGroundRune",
        "Hazard",
    }
)
_BOSS_BURST_SKILL_TYPES: frozenset[str] = frozenset(
    {
        "HasUsageCondition",
        "ComboStacking",
        "PerfectTiming",
        "Detonator",
        "ConsumesFullyBrokenArmour",
    }
)
# Minimal fallback ONLY for legacy/removed skills absent from SQLite `skill_mechanics`
_LEGACY_CURSE_NAMES: frozenset[str] = frozenset({"conductivity", "flammability", "hypothermia"})


@cache
def _load_skill_role_metadata(
    resolved_db_path: str | None,
) -> tuple[dict[str, dict[str, Any]], dict[str, tuple[frozenset[str], frozenset[str]]]]:
    """Cache player-preferred `skill_mechanics` and live `gems` metadata from SQLite."""
    sm_by_name: dict[str, tuple[int, dict[str, Any]]] = {}
    gem_by_name: dict[str, tuple[set[str], set[str]]] = {}
    try:
        with GamedataDB(db_path=resolved_db_path, auto_sync=False) as db:
            for row in db.query_all(
                "SELECT skill_id, name, cast_time, cooldown, spirit_res_l1, spirit_res_l20, "
                "skill_types_json, stat_sets_json FROM skill_mechanics"
            ):
                key = str(row["name"] or "").strip().lower()
                if not key:
                    continue
                sid = str(row["skill_id"] or "")
                # Prefer canonical Player skills over monster/minion variants sharing a name
                priority = (
                    0
                    if sid.endswith("Player")
                    else (2 if any(w in sid for w in ("Monster", "Minion", "Boss")) else 1)
                )
                prev = sm_by_name.get(key)
                if prev is not None and prev[0] <= priority:
                    continue
                raw_types = json.loads(str(row["skill_types_json"] or "[]"))
                raw_sets = json.loads(str(row["stat_sets_json"] or "[]"))
                stat_keys = frozenset(
                    str(st)
                    for s in raw_sets
                    if isinstance(s, Mapping)
                    for st in (s.get("stats") or ())
                )
                sm_by_name[key] = (
                    priority,
                    {
                        "cast_time": (
                            float(row["cast_time"]) if row["cast_time"] is not None else 0.0
                        ),
                        "cooldown": float(row["cooldown"]) if row["cooldown"] is not None else None,
                        "has_spirit": (row["spirit_res_l1"] or 0) > 0
                        or (row["spirit_res_l20"] or 0) > 0,
                        "types": frozenset(str(t) for t in raw_types),
                        "stats": stat_keys,
                    },
                )
            for row in db.query_all(
                "SELECT name, gem_kind, tags_json FROM gems WHERE is_live_poe2 = 1"
            ):
                key = str(row["name"] or "").strip().lower()
                if not key:
                    continue
                kinds, tags = gem_by_name.setdefault(key, (set(), set()))
                if row["gem_kind"]:
                    kinds.add(str(row["gem_kind"]).lower())
                for t in json.loads(str(row["tags_json"] or "[]")):
                    tags.add(str(t).lower())
    except (FileNotFoundError, OSError, ValueError):
        return {}, {}

    return (
        {k: meta for k, (_prio, meta) in sm_by_name.items()},
        {k: (frozenset(kinds), frozenset(tags)) for k, (kinds, tags) in gem_by_name.items()},
    )


def classify_skill_role(
    skill_name: str,
    *,
    db_path: Path | str | None = None,
) -> SkillRole:
    """Classify a PoE2 skill's tactical weapon-set role using SQLite `skill_mechanics` metadata."""
    low = skill_name.strip().lower()
    if not low:
        return "primary_clear"
    resolved = str(Path(db_path).expanduser().resolve()) if db_path is not None else None
    sm_map, gem_map = _load_skill_role_metadata(resolved)
    sm = sm_map.get(low)
    gkinds, gtags = gem_map.get(low, (frozenset(), frozenset()))

    if sm is not None:
        types: frozenset[str] = sm["types"]
        stats: frozenset[str] = sm["stats"]
        if types & _CURSE_MARK_SKILL_TYPES:
            return "curse_mark"
        if types & _MOBILITY_SKILL_TYPES:
            return "mobility"
        if (types & _PERSISTENT_SKILL_TYPES) or sm["has_spirit"]:
            return "persistent"
        has_damage = bool({"Damage", "Hit", "Attack"} & types)
        if (
            (types & _UTILITY_SKILL_TYPES)
            or (
                not has_damage
                and bool({"Buff", "Duration", "GainsStages", "DegenOnlySpellDamage"} & types)
            )
            or ("DegenOnlySpellDamage" in types and not has_damage)
        ):
            return "utility_setup"
        if (
            (types & _BOSS_BURST_SKILL_TYPES)
            or ("Channel" in types and has_damage)
            or (sm["cooldown"] is not None and sm["cooldown"] >= 4.0 and has_damage)
            or (has_damage and sm["cast_time"] >= 1.5)
            or (
                "base_skill_show_average_damage_instead_of_dps" in stats
                and sm["cast_time"] >= 1.0
            )
        ):
            return "boss_burst"
        return "primary_clear"

    # Secondary metadata from `gems` table when `skill_mechanics` has no matching row
    if gtags & {"curse", "mark"}:
        return "curse_mark"
    if gtags & {"travel", "movement"}:
        return "mobility"
    if (gkinds & {"spirit", "meta"}) or (
        gtags & {"persistent", "aura", "herald", "meta", "banner"}
    ):
        return "persistent"
    if gtags & {"warcry", "offering", "totem", "orb", "wall", "grenade", "hazard"}:
        return "utility_setup"

    # Minimal fallback ONLY when a skill has neither `skill_mechanics` nor `gems` tags
    if low in _LEGACY_CURSE_NAMES or "curse" in low or "mark" in low:
        return "curse_mark"
    if "warcry" in low or "totem" in low or "offering" in low:
        return "utility_setup"
    if "herald" in low or low.startswith(("cast on ", "skeletal ")):
        return "persistent"
    return "primary_clear"


def classify_skill_roles(
    skill_names: Sequence[str],
    *,
    main_skill: str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, list[str]]:
    """Group PoE2 active skills into weapon-set roles backed by SQLite `skill_mechanics`."""
    roles: dict[str, list[str]] = {
        "curse_mark": [],
        "utility_setup": [],
        "boss_burst": [],
        "mobility": [],
        "persistent": [],
        "primary_clear": [],
    }
    for nm in dict.fromkeys(s for s in skill_names if s):
        role = classify_skill_role(nm, db_path=db_path)
        roles[role].append(nm)

    if (
        main_skill
        and main_skill not in roles["primary_clear"]
        and main_skill not in roles["boss_burst"]
    ):
        roles["primary_clear"].insert(0, main_skill)
    return roles


PassiveTreeGraph = PassiveTree


def load_passive_tree_graph(
    tree_path: Path | str | None = None,
    *,
    version: str | None = None,
) -> PassiveTree | None:
    """Load and mtime-cache the PoB2 `PassiveTree` graph matching `version` (or latest)."""
    if version and tree_path is None:
        loaded = try_load_passive_tree(version=version)
        if loaded is not None:
            return loaded
    return try_load_passive_tree(tree_path)


def _build_passives(
    service: BuildService, slot: str, tree_path: Path | str | None
) -> tuple[PassiveTree, set[int], dict[str, Any]]:
    summary = service.bridge.call(
        "get_build_summary", {"slot": slot, "includeItemRaw": False, "includeLockedNodes": True}
    )
    tree = summary["tree"]
    graph = load_passive_tree_graph(tree_path, version=tree.get("treeVersion"))
    if graph is None:
        raise ValueError("PoB2 Passive TreeData is unavailable locally.")
    allocated = set(map(int, tree["allocatedNodeIds"]))
    allocated.update(tree.get("alternateClassStartNodeIds", ()))
    active = int(summary["stats"].get("CalculatedWeaponSet", 1))
    for ws in (1, 2, 3):
        if ws != active:
            allocated.difference_update(map(int, tree.get(f"weaponSet{ws}NodeIds", ())))
    # Keep the cached graph shared across builds immutable.
    if locked := tree.get("lockedNodeIds"):
        graph = replace(graph, passive_ids=graph.passive_ids.difference(locked))
        allocated.difference_update(locked)
    return graph, allocated, summary


def search_passive_tree(
    service: BuildService,
    query: str = "",
    *,
    slot: str = "main",
    class_region: str | None = None,
    reachable_within: int | None = None,
    tree_path: Path | str | None = None,
) -> list[TreeNode]:
    """Search the build's tree, optionally limited to nearby unallocated passives."""
    graph, allocated, _ = _build_passives(service, slot, tree_path)
    matches = graph.search(query, class_region=class_region)
    if reachable_within is None:
        return matches
    distances = graph.reachable_within(allocated, reachable_within)
    return sorted(
        (n for n in matches if n.node_id in distances),
        key=lambda n: (distances[n.node_id], n.node_id),
    )


def reachable_within(
    service: BuildService,
    max_steps: int,
    *,
    slot: str = "main",
    tree_path: Path | str | None = None,
) -> dict[int, int]:
    """Return the shortest distances from this build's active allocation."""
    graph, allocated, _ = _build_passives(service, slot, tree_path)
    return graph.reachable_within(allocated, max_steps)


def path_to_node(
    service: BuildService,
    target_id: int,
    *,
    slot: str = "main",
    tree_path: Path | str | None = None,
) -> dict[str, list[int] | int | None]:
    """Return the allocation order and point cost, distinguishing unreachable from owned."""
    graph, allocated, _ = _build_passives(service, slot, tree_path)
    path = graph.path_to_node(allocated, target_id)
    cost = None if path is None else sum(not graph.nodes[i].is_free_allocate for i in path)
    return {"path_node_ids": path, "point_cost": cost}


class PassiveWheelCandidate(Poe2Model):
    rank: int = 1
    wheel_id: str
    wheel_label: str
    group_id: int | None = None
    notable_ids: list[int] = Field(default_factory=list)
    notable_names: list[str] = Field(default_factory=list)
    union_path_node_ids: list[int] = Field(default_factory=list)
    total_points_needed: int
    naive_sum_points: int
    shared_travel_points_saved: int = 0
    stat: str = "FullDPS"
    stat_delta: float = 0.0
    stat_pct: float = 0.0
    stat_gain_per_point: float = 0.0
    stat_pct_per_point: float = 0.0
    dps_delta: float = 0.0
    dps_pct: float = 0.0
    dps_gain_per_point: float = 0.0
    ehp_delta: float = 0.0
    ehp_pct: float = 0.0
    ehp_gain_per_point: float = 0.0
    respec_gold_if_swapped: int = 0
    notable_stats: list[str] = Field(default_factory=list)


class PassiveWheelReport(Poe2Model):
    patch: str = POE2_PATCH
    slot: str = "main"
    stat: str = "FullDPS"
    character_level: int = 1
    max_path_dist: int = 10
    used_tree_graph: bool = False
    gold_per_passive_point: int = 0
    notables_considered: int = 0
    wheels_grouped: int = 0
    wheels_evaluated: int = 0
    wheels: list[PassiveWheelCandidate] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class PassivePruneCandidate(Poe2Model):
    rank: int = 1
    node_id: int
    name: str
    node_type: str = "Normal"
    is_leaf: bool = True
    allocated_degree: int = 1
    stats: list[str] = Field(default_factory=list)
    dps_delta: float = 0.0
    dps_pct: float = 0.0
    dps_loss_pct: float = 0.0
    ehp_delta: float = 0.0
    ehp_pct: float = 0.0
    ehp_loss_pct: float = 0.0
    combined_loss_pct: float = 0.0
    refund_gold_cost: int = 0


class PassivePruneReport(Poe2Model):
    patch: str = POE2_PATCH
    slot: str = "main"
    stat: str = "FullDPS"
    character_level: int = 1
    used_tree_graph: bool = False
    allocated_count: int = 0
    removable_leaf_count: int = 0
    evaluated_count: int = 0
    excluded_articulation_count: int = 0
    excluded_ascendancy_count: int = 0
    gold_per_passive_point: int = 0
    respec_estimate: GoldRespecEstimate
    candidates: list[PassivePruneCandidate] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class WeaponSetNodeInfo(Poe2Model):
    node_id: int
    name: str
    node_type: str = "Normal"
    weapon_set: Literal[1, 2, 3]
    stats: list[str] = Field(default_factory=list)


class WeaponSetSplitRecommendation(Poe2Model):
    category: str
    target_weapon_set: WeaponSetLabel
    skills: list[str] = Field(default_factory=list)
    suggested_passive_focus: list[str] = Field(default_factory=list)
    rationale: str


class WeaponSetTreeReport(Poe2Model):
    patch: str = POE2_PATCH
    slot: str = "main"
    class_name: str | None = None
    ascendancy_name: str | None = None
    character_level: int = 1
    active_weapon_set: int = 1
    ws1_points_used: int = 0
    ws2_points_used: int = 0
    ws3_points_used: int = 0
    max_weapon_set_points: int = MAX_WEAPON_SET_POINTS
    unused_weapon_set_capacity: int = MAX_WEAPON_SET_POINTS
    ws1_unused_points: int = MAX_WEAPON_SET_POINTS
    ws2_unused_points: int = MAX_WEAPON_SET_POINTS
    ws3_unused_points: int = MAX_WEAPON_SET_POINTS
    equipped_ws1_weapons: list[str] = Field(default_factory=list)
    equipped_ws2_weapons: list[str] = Field(default_factory=list)
    equipped_ws3_weapons: list[str] = Field(default_factory=list)
    ws1_nodes: list[WeaponSetNodeInfo] = Field(default_factory=list)
    ws2_nodes: list[WeaponSetNodeInfo] = Field(default_factory=list)
    ws3_nodes: list[WeaponSetNodeInfo] = Field(default_factory=list)
    skill_weapon_sets: list[SkillWeaponSetBinding] = Field(default_factory=list)
    ws1_skills: list[str] = Field(default_factory=list)
    ws2_skills: list[str] = Field(default_factory=list)
    ws3_skills: list[str] = Field(default_factory=list)
    shared_skills: list[str] = Field(default_factory=list)
    recommendations: list[WeaponSetSplitRecommendation] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class SingleWeaponDualSetSkillMetrics(Poe2Model):
    weapon_set: Literal[1, 2]
    skill_group: int
    skill_name: str | None = None
    effective_dps_before: float = 0.0
    effective_dps_after: float = 0.0
    effective_dps_pct: float | None = None
    ignite_dps_before: float = 0.0
    ignite_dps_after: float = 0.0
    ignite_dps_pct: float | None = None
    combined_dps_before: float = 0.0
    combined_dps_after: float = 0.0
    combined_dps_pct: float | None = None
    cooldown_before: float | None = None
    cooldown_after: float | None = None
    cooldown_delta: float | None = None
    aoe_mod_before: float | None = None
    aoe_mod_after: float | None = None
    total_ehp_after: float = 0.0
    attributes_met_after: bool = True
    spirit_unreserved_after: int = 0


class SingleWeaponDualSetComparison(Poe2Model):
    patch: str = POE2_PATCH
    slot: str = "main"
    locked_weapon_item_id: int | None = None
    ws1_points_allocated: int = 0
    ws2_points_allocated: int = 0
    max_weapon_set_points: int = MAX_WEAPON_SET_POINTS
    within_point_budget: bool = True
    swap_attributes_safe: bool = True
    set1_metrics: SingleWeaponDualSetSkillMetrics
    set2_metrics: SingleWeaponDualSetSkillMetrics | None = None
    dual_set_xml: str = ""
    warnings: list[str] = Field(default_factory=list)


class SteinerNodeStep(Poe2Model):
    step: int
    node_id: int
    name: str
    node_type: str = "Normal"
    is_target: bool = False
    stats: list[str] = Field(default_factory=list)


class SteinerTreeReport(Poe2Model):
    patch: str = POE2_PATCH
    slot: str = "main"
    mode: Literal["steiner"] = "steiner"
    stat: str = "FullDPS"
    character_level: int = 1
    targets_requested: list[str] = Field(default_factory=list)
    resolved_target_ids: list[int] = Field(default_factory=list)
    resolved_target_names: list[str] = Field(default_factory=list)
    already_allocated_targets: list[str] = Field(default_factory=list)
    unreachable_targets: list[str] = Field(default_factory=list)
    feasible: bool = True
    total_points_needed: int = 0
    naive_sum_points: int = 0
    shared_travel_points_saved: int = 0
    added_node_ids: list[int] = Field(default_factory=list)
    added_nodes: list[SteinerNodeStep] = Field(default_factory=list)
    dps_delta: float = 0.0
    dps_pct: float = 0.0
    ehp_delta: float = 0.0
    ehp_pct: float = 0.0
    stat_delta: float = 0.0
    stat_pct: float = 0.0
    dps_gain_per_point: float = 0.0
    ehp_gain_per_point: float = 0.0
    respec_gold_if_swapped: int = 0
    warnings: list[str] = Field(default_factory=list)


def _extract_diff_metrics(
    diff: Mapping[str, Any],
    stat: str,
) -> tuple[float, float, float, float, float, float]:
    """Extract `(stat_delta, stat_pct, dps_delta, dps_pct, ehp_delta, ehp_pct)` from diff."""
    before = diff.get("before") or {}
    after = diff.get("after") or {}
    delta = diff.get("delta") or {}
    pct = diff.get("pctChange") or {}

    def _safe_f(mapping: Mapping[str, Any], *keys: str) -> float:
        for k in keys:
            if k in mapping and mapping[k] is not None:
                return float(mapping[k])
        return 0.0

    def _pct_change(b_val: float, d_val: float) -> float:
        if abs(b_val) > 1e-9:
            return (d_val / b_val) * 100.0
        return 100.0 if d_val > 0 else (-100.0 if d_val < 0 else 0.0)

    dps_before = _safe_f(before, "EffectiveDPS", "FullDPS", "CombinedDPS", "TotalDPS")
    dps_delta = _safe_f(delta, "EffectiveDPS", "FullDPS", "CombinedDPS", "TotalDPS")
    if "EffectiveDPS" in pct:
        dps_pct = float(pct["EffectiveDPS"])
    elif "FullDPS" in pct and abs(float(pct["FullDPS"])) > 1e-9:
        dps_pct = float(pct["FullDPS"])
    else:
        dps_pct = _pct_change(dps_before, dps_delta)

    ehp_before = _safe_f(before, "TotalEHP")
    ehp_delta = _safe_f(delta, "TotalEHP")
    ehp_pct = float(pct["TotalEHP"]) if "TotalEHP" in pct else _pct_change(ehp_before, ehp_delta)

    if stat in ("FullDPS", "EffectiveDPS"):
        full_b = _safe_f(before, "FullDPS")
        full_d = _safe_f(delta, "FullDPS")
        if full_b > 0 or abs(full_d) > 1e-9:
            stat_delta = full_d
            stat_pct = float(pct["FullDPS"]) if "FullDPS" in pct else _pct_change(full_b, full_d)
        else:
            stat_delta, stat_pct = dps_delta, dps_pct
    elif stat == "TotalEHP":
        stat_delta, stat_pct = ehp_delta, ehp_pct
    else:
        st_b = _safe_f(before, stat)
        if stat in delta and delta[stat] is not None:
            stat_delta = float(delta[stat])
        elif stat in after and stat in before:
            stat_delta = float(after[stat]) - st_b
        else:
            stat_delta = dps_delta
        stat_pct = float(pct[stat]) if stat in pct else _pct_change(st_b, stat_delta)

    return stat_delta, stat_pct, dps_delta, dps_pct, ehp_delta, ehp_pct


def _immediate_parent_travel_node(upgrade: PassiveNodeUpgrade) -> int | None:
    """Identify the nearest unallocated travel node adjacent to `upgrade.node_id` along its path."""
    path = [int(pid) for pid in upgrade.path_node_ids]
    if len(path) < 2:
        return None
    if path[-1] == upgrade.node_id:
        return path[-2]
    if path[0] == upgrade.node_id:
        return path[1]
    others = [pid for pid in path if pid != upgrade.node_id]
    return others[-1] if others else None


def _group_notables_into_wheels(
    notables: Sequence[PassiveNodeUpgrade],
    tree_graph: PassiveTreeGraph | None,
) -> list[tuple[str, int | None, list[PassiveNodeUpgrade]]]:
    """Group unallocated notables by `tree.json` group ID or nearest shared path prefix."""
    by_tree_group: dict[int, list[PassiveNodeUpgrade]] = {}
    fallback_items: list[PassiveNodeUpgrade] = []

    for u in notables:
        info = tree_graph.nodes.get(u.node_id) if tree_graph is not None else None
        if info is not None and info.group is not None:
            by_tree_group.setdefault(info.group, []).append(u)
        else:
            fallback_items.append(u)

    grouped: list[tuple[str, int | None, list[PassiveNodeUpgrade]]] = []
    for gid, members in by_tree_group.items():
        grouped.append((f"group:{gid}", gid, members))

    # Fallback clustering when `tree.json` is unavailable or node IDs are synthetic/unmapped:
    # union notables that share the same immediate parent travel node or pass through each other.
    if fallback_items:
        m = len(fallback_items)
        parent = list(range(m))

        def _find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def _union(a: int, b: int) -> None:
            ra, rb = _find(a), _find(b)
            if ra != rb:
                parent[rb] = ra

        by_parent_node: dict[int, list[int]] = {}
        idx_by_notable_id: dict[int, int] = {
            item.node_id: idx for idx, item in enumerate(fallback_items)
        }
        for idx, item in enumerate(fallback_items):
            pnode = _immediate_parent_travel_node(item)
            if pnode is not None:
                by_parent_node.setdefault(pnode, []).append(idx)
                if pnode in idx_by_notable_id:
                    _union(idx, idx_by_notable_id[pnode])
            # Also merge if one notable lies directly on another notable's path
            for pid in item.path_node_ids:
                if pid != item.node_id and pid in idx_by_notable_id:
                    _union(idx, idx_by_notable_id[pid])

        for idxs in by_parent_node.values():
            for other in idxs[1:]:
                _union(idxs[0], other)

        clusters: dict[int, list[PassiveNodeUpgrade]] = {}
        for idx, item in enumerate(fallback_items):
            clusters.setdefault(_find(idx), []).append(item)

        for members in clusters.values():
            anchor = min(u.node_id for u in members)
            pnode = _immediate_parent_travel_node(members[0])
            wid = f"prefix:{pnode}" if pnode is not None else f"node:{anchor}"
            grouped.append((wid, None, members))

    return grouped


def rank_passive_wheels(
    service: BuildService,
    slot: str = "main",
    *,
    stat: str = "FullDPS",
    max_path_dist: int = 10,
    top_n: int = 8,
    tree_path: Path | str | None = None,
) -> PassiveWheelReport:
    """Group top unallocated notables into passive wheels and evaluate exact joint allocation."""
    from poe2brain.pob.upgrades import estimate_poe2_gold_respec

    eff_top_n = max(1, int(top_n))
    stats = service.get_stats(slot=slot)
    gold_per_pt = estimate_poe2_gold_respec(stats.level).gold_per_passive_point
    tree_graph = load_passive_tree_graph(tree_path)

    ranked_notables = service.rank_passive_upgrades(
        slot=slot,
        mode="perPoint",
        stat=stat,
        max_path_dist=max_path_dist,
        top_n=max(eff_top_n * 4, 30),
    )

    warnings: list[str] = []
    if tree_graph is None:
        warnings.append(
            "PoB2 TreeData unavailable locally — grouped notables using nearest "
            "shared path prefix fallback."
        )

    raw_groups = _group_notables_into_wheels(ranked_notables, tree_graph)

    # Pre-rank wheels optimistically using deduplicated union point cost before exact PoB2 diff
    pre_scored: list[
        tuple[float, float, str, int | None, list[PassiveNodeUpgrade], list[int], int]
    ] = []
    for wheel_id, gid, members in raw_groups:
        ordered_members = sorted(
            members, key=lambda u: (-u.per_point_delta, -u.single_node_delta, u.node_id)
        )
        union_ids = list(
            dict.fromkeys(
                int(pid)
                for u in ordered_members
                for pid in (u.path_node_ids if u.path_node_ids else [u.node_id])
            )
        )
        if not union_ids:
            continue
        naive_pts = sum(
            u.path_dist
            if (u.path_dist is not None and u.path_dist > 0)
            else max(1, len(u.path_node_ids))
            for u in ordered_members
        )
        est_total_gain = sum(max(0.0, u.single_node_delta) for u in ordered_members)
        est_per_pt = est_total_gain / max(1, len(union_ids))
        pre_scored.append(
            (est_per_pt, est_total_gain, wheel_id, gid, ordered_members, union_ids, naive_pts)
        )

    pre_scored.sort(key=lambda row: (-row[0], -row[1], row[2]))
    selected_for_eval = pre_scored[:eff_top_n]

    evaluated: list[PassiveWheelCandidate] = []
    for _, _, wheel_id, gid, members, union_ids, naive_pts in selected_for_eval:
        diff = service.diff_passive_nodes(add_node_ids=union_ids, slot=slot)
        stat_delta, stat_pct, dps_delta, dps_pct, ehp_delta, ehp_pct = _extract_diff_metrics(
            diff, stat
        )
        pts = max(1, len(union_ids))
        notable_names = [u.name or f"Node {u.node_id}" for u in members]
        if len(notable_names) == 1:
            label = notable_names[0]
        else:
            label = " + ".join(notable_names[:3]) + (
                f" (+{len(notable_names) - 3} more)" if len(notable_names) > 3 else ""
            )
        if gid is not None:
            label = f"{label} (Wheel #{gid})"

        collected_stats = list(dict.fromkeys(st for u in members for st in u.stats[:3] if st))[:8]

        evaluated.append(
            PassiveWheelCandidate(
                wheel_id=wheel_id,
                wheel_label=label,
                group_id=gid,
                notable_ids=[u.node_id for u in members],
                notable_names=notable_names,
                union_path_node_ids=union_ids,
                total_points_needed=len(union_ids),
                naive_sum_points=naive_pts,
                shared_travel_points_saved=max(0, naive_pts - len(union_ids)),
                stat=stat,
                stat_delta=round(stat_delta, 2),
                stat_pct=round(stat_pct, 3),
                stat_gain_per_point=round(stat_delta / pts, 2),
                stat_pct_per_point=round(stat_pct / pts, 3),
                dps_delta=round(dps_delta, 2),
                dps_pct=round(dps_pct, 3),
                dps_gain_per_point=round(dps_delta / pts, 2),
                ehp_delta=round(ehp_delta, 2),
                ehp_pct=round(ehp_pct, 3),
                ehp_gain_per_point=round(ehp_delta / pts, 2),
                respec_gold_if_swapped=len(union_ids) * gold_per_pt,
                notable_stats=collected_stats,
            )
        )

    evaluated.sort(
        key=lambda w: (-w.stat_gain_per_point, -w.stat_delta, w.total_points_needed, w.wheel_id)
    )
    for idx, wheel in enumerate(evaluated, start=1):
        wheel.rank = idx

    return PassiveWheelReport(
        patch=POE2_PATCH,
        slot=slot,
        stat=stat,
        character_level=stats.level,
        max_path_dist=max_path_dist,
        used_tree_graph=tree_graph is not None,
        gold_per_passive_point=gold_per_pt,
        notables_considered=len(ranked_notables),
        wheels_grouped=len(raw_groups),
        wheels_evaluated=len(evaluated),
        wheels=evaluated,
        warnings=warnings,
    )


def prune_passive_nodes(
    service: BuildService,
    slot: str = "main",
    *,
    stat: str = "FullDPS",
    top_n: int = 10,
    max_evals: int = 25,
    tree_path: Path | str | None = None,
) -> PassivePruneReport:
    """Find safe removable passive nodes (never articulation points/class start/ascendancy)
    and rank lowest DPS/EHP loss first with exact PoE2 Gold refund costs.
    """
    eff_top_n = max(1, int(top_n))
    eff_max_evals = max(1, int(max_evals))

    summary = service.bridge.call("get_build_summary", {"slot": slot, "includeItemRaw": False})
    stats = _to_build_stats(
        summary.get("stats") or {},
        character=summary.get("character"),
        skills=summary.get("skills"),
        tree=summary.get("tree"),
    )
    tree = summary.get("tree") or {}
    alloc_ids = list(
        dict.fromkeys(int(nid) for nid in (tree.get("allocatedNodeIds") or ()) if int(nid) < 65536)
    )
    tree_ver = str(tree.get("treeVersion") or "").strip() or None
    tree_graph = load_passive_tree_graph(tree_path, version=tree_ver)

    meta_by_id: dict[int, dict[str, Any]] = {}
    ascendancy_ids: set[int] = set()
    class_start_ids = set(tree.get("alternateClassStartNodeIds", ()))

    for bucket_key, default_type in (
        ("nodes", "Normal"),
        ("notables", "Notable"),
        ("keystones", "Keystone"),
        ("ascendancyNodes", "Notable"),
    ):
        for entry in tree.get(bucket_key) or ():
            if not isinstance(entry, Mapping) or entry.get("id") is None:
                continue
            nid = int(entry["id"])
            ntype = str(entry.get("type") or default_type)
            meta_by_id[nid] = {
                "name": str(entry.get("name") or ""),
                "type": ntype,
                "stats": [str(s) for s in (entry.get("stats") or ()) if s],
            }
            if (
                bucket_key == "ascendancyNodes"
                or entry.get("ascendancyName")
                or ntype == "AscendClassStart"
            ):
                ascendancy_ids.add(nid)
            if ntype == "ClassStart":
                class_start_ids.add(nid)

    if tree_graph is not None:
        for nid in alloc_ids:
            info = tree_graph.nodes.get(nid)
            if info is None:
                continue
            if info.is_ascendancy:
                ascendancy_ids.add(nid)
            if info.is_class_start:
                class_start_ids.add(nid)
            if nid not in meta_by_id:
                meta_by_id[nid] = {
                    "name": info.name,
                    "type": info.node_type,
                    "stats": list(info.stats),
                }
            else:
                if not meta_by_id[nid]["name"] and info.name:
                    meta_by_id[nid]["name"] = info.name
                if not meta_by_id[nid]["stats"] and info.stats:
                    meta_by_id[nid]["stats"] = list(info.stats)

    main_alloc = set(alloc_ids) - ascendancy_ids
    warnings: list[str] = []

    graph_has_edges = False
    if tree_graph is not None and len(main_alloc) >= 2:
        graph_has_edges = any(
            bool(tree_graph.adjacency.get(nid, frozenset()) & main_alloc) for nid in main_alloc
        )
    used_tree_graph = tree_graph is not None and (graph_has_edges or len(main_alloc) <= 1)

    from poe2brain.pob.upgrades import estimate_poe2_gold_respec

    gold_one = estimate_poe2_gold_respec(stats.level, refunded_passives=1)
    gold_per_pt = gold_one.gold_per_passive_point

    candidates: list[PassivePruneCandidate] = []
    excluded_articulation = 0
    removable_leaf_count = 0
    evaluated_count = 0

    def _build_candidate(
        nid: int,
        diff: Mapping[str, Any],
        *,
        is_leaf: bool,
        degree: int,
    ) -> PassivePruneCandidate:
        _, _, dps_delta, dps_pct, ehp_delta, ehp_pct = _extract_diff_metrics(diff, stat)
        dps_loss = round(-dps_pct, 4)
        ehp_loss = round(-ehp_pct, 4)
        if stat in ("TotalEHP", "Life", "EnergyShield"):
            combined_loss = round(ehp_loss + 0.5 * dps_loss, 4)
        else:
            combined_loss = round(dps_loss + ehp_loss, 4)

        meta = meta_by_id.get(nid) or {}
        removed_rows = diff.get("removedNodes") or []
        rem_first = removed_rows[0] if removed_rows and isinstance(removed_rows[0], Mapping) else {}
        node_name = str(meta.get("name") or rem_first.get("name") or f"Node {nid}")
        node_type = str(meta.get("type") or rem_first.get("type") or "Normal")
        return PassivePruneCandidate(
            node_id=nid,
            name=node_name,
            node_type=node_type,
            is_leaf=is_leaf,
            allocated_degree=degree,
            stats=list(meta.get("stats") or ()),
            dps_delta=round(dps_delta, 2),
            dps_pct=round(dps_pct, 3),
            dps_loss_pct=round(dps_loss, 3),
            ehp_delta=round(ehp_delta, 2),
            ehp_pct=round(ehp_pct, 3),
            ehp_loss_pct=round(ehp_loss, 3),
            combined_loss_pct=round(combined_loss, 3),
            refund_gold_cost=gold_per_pt,
        )

    if used_tree_graph and tree_graph is not None:
        safe_nodes, excluded_articulation = tree_graph.safe_removable_nodes(
            main_alloc | class_start_ids, class_start_ids
        )
        removable_leaf_count = len(safe_nodes)
        # Prioritize strict leaves and small/notable nodes before keystones when capping `max_evals`
        type_priority = {"Normal": 0, "Notable": 1, "Socket": 2, "Keystone": 3}
        safe_nodes.sort(
            key=lambda item: (
                0 if item[1] else 1,
                type_priority.get(str((meta_by_id.get(item[0]) or {}).get("type") or "Normal"), 1),
                item[0],
            )
        )
        for nid, is_leaf, deg in safe_nodes[:eff_max_evals]:
            diff = service.diff_passive_nodes(remove_node_ids=[nid], slot=slot)
            evaluated_count += 1
            # Secondary safety guard: skip if bridge still reports multiple disconnected nodes
            removed_nodes = diff.get("removedNodes") or []
            if len(removed_nodes) > 1 or int(diff.get("netPointDelta") or -1) < -1:
                excluded_articulation += 1
                removable_leaf_count = max(0, removable_leaf_count - 1)
                continue
            candidates.append(_build_candidate(nid, diff, is_leaf=is_leaf, degree=deg))
    else:
        warnings.append(
            "Passive tree graph edges unavailable for allocated IDs — falling back to "
            "`diff_passive_nodes(..., include_dependents=True)` to exclude bridge nodes."
        )
        probe_ids = sorted(main_alloc - class_start_ids)
        for nid in probe_ids[:eff_max_evals]:
            diff = service.diff_passive_nodes(
                remove_node_ids=[nid], slot=slot, include_dependents=True
            )
            evaluated_count += 1
            removed_nodes = diff.get("removedNodes") or []
            if len(removed_nodes) > 1 or int(diff.get("netPointDelta") or -1) < -1:
                excluded_articulation += 1
                continue
            removable_leaf_count += 1
            candidates.append(_build_candidate(nid, diff, is_leaf=True, degree=1))

    # Lowest combined impact first (least DPS + EHP lost per refunded passive point)
    candidates.sort(
        key=lambda c: (
            c.combined_loss_pct,
            c.ehp_loss_pct if stat in ("TotalEHP", "Life", "EnergyShield") else c.dps_loss_pct,
            c.node_id,
        )
    )
    trimmed = candidates[:eff_top_n]
    for rank_idx, cand in enumerate(trimmed, start=1):
        cand.rank = rank_idx

    respec_est = estimate_poe2_gold_respec(stats.level, refunded_passives=len(trimmed))
    return PassivePruneReport(
        patch=POE2_PATCH,
        slot=slot,
        stat=stat,
        character_level=stats.level,
        used_tree_graph=used_tree_graph,
        allocated_count=len(alloc_ids),
        removable_leaf_count=removable_leaf_count,
        evaluated_count=evaluated_count,
        excluded_articulation_count=excluded_articulation,
        excluded_ascendancy_count=len(ascendancy_ids),
        gold_per_passive_point=gold_per_pt,
        respec_estimate=respec_est,
        candidates=trimmed,
        warnings=warnings,
    )


def _extract_skill_weapon_set_bindings(
    skills_block: Mapping[str, Any],
) -> list[SkillWeaponSetBinding]:
    bindings: list[SkillWeaponSetBinding] = []
    for sg in skills_block.get("socketGroups") or ():
        if not isinstance(sg, Mapping) or not sg.get("enabled", True):
            continue
        active_nm = sg.get("mainActiveSkillName")
        if not active_nm:
            gems_raw = sg.get("gems") or ()
            active_nm = next(
                (
                    g.get("name")
                    for g in gems_raw
                    if isinstance(g, Mapping) and g.get("enabled", True) and not g.get("isSupport")
                ),
                None,
            )
        if not active_nm:
            continue
        raw_ws = sg.get("weaponSet")
        if raw_ws is not None and str(raw_ws).strip():
            ws_lbl: WeaponSetLabel = normalize_weapon_set_label(raw_ws)
        else:
            ws1_flag = bool(sg.get("weaponSet1", True))
            ws2_flag = bool(sg.get("weaponSet2", True))
            has_ws3 = "weaponSet3" in sg
            ws3_flag = bool(sg.get("weaponSet3", False)) if has_ws3 else False
            active_sets = [
                n for n, flag in ((1, ws1_flag), (2, ws2_flag), (3, ws3_flag)) if flag
            ]
            if active_sets == [1]:
                ws_lbl = "Set 1"
            elif active_sets == [2]:
                ws_lbl = "Set 2"
            elif active_sets == [3]:
                ws_lbl = "Set 3"
            elif active_sets == [1, 3]:
                ws_lbl = "Set 1+3"
            elif active_sets == [2, 3]:
                ws_lbl = "Set 2+3"
            elif active_sets == [1, 2, 3]:
                ws_lbl = "All"
            elif active_sets == [1, 2] and has_ws3:
                ws_lbl = "Set 1+2"
            else:
                ws_lbl = "Both"
        bindings.append(
            SkillWeaponSetBinding(
                group_index=int(sg.get("index") or 0),
                skill_name=str(active_nm),
                weapon_set=ws_lbl,
                weapon_set_locked=bool(sg.get("weaponSetLocked")),
                slot=str(sg["slot"]) if sg.get("slot") else None,
                source_item_name=str(sg["sourceItemName"]) if sg.get("sourceItemName") else None,
                include_in_full_dps=bool(sg.get("includeInFullDPS")),
            )
        )
    return bindings


def _classify_skill_roles(
    bindings: Sequence[SkillWeaponSetBinding],
    fallback_active_skills: Sequence[str],
    main_skill: str | None,
) -> dict[str, list[str]]:
    names = list(dict.fromkeys([b.skill_name for b in bindings] + list(fallback_active_skills)))
    return classify_skill_roles(names, main_skill=main_skill)


def _resolve_max_weapon_set_points(
    service: BuildService,
    slot: str,
    summary: Mapping[str, Any],
    tree_graph: PassiveTree | None,
) -> int:
    """Derive dynamic Weapon Set passive point cap from PoB2 or allocated ascendancy nodes."""
    if isinstance(service.bridge, Pob2Bridge):
        try:
            cap_res = service.bridge.call("get_weapon_set_cap", {"slot": slot})
            if isinstance(cap_res, Mapping):
                raw_cap = cap_res.get("maxWeaponSetPoints")
                if isinstance(raw_cap, (int, float)) and int(raw_cap) > 0:
                    return int(raw_cap)
        except (Pob2BridgeError, RuntimeError, OSError):
            pass

    base_cap = MAX_WEAPON_SET_POINTS
    weapon_swap = summary.get("weaponSwap")
    if isinstance(weapon_swap, Mapping):
        raw_base = weapon_swap.get("maxWeaponSets")
        if isinstance(raw_base, (int, float)) and int(raw_base) > 0:
            base_cap = int(raw_base)

    stats_raw = summary.get("stats")
    extra_from_stats = 0
    if isinstance(stats_raw, Mapping):
        raw_extra = stats_raw.get("PassivePointsToWeaponSetPoints")
        if isinstance(raw_extra, (int, float)) and int(raw_extra) > 0:
            extra_from_stats = int(round(float(raw_extra)))

    if extra_from_stats > 0:
        return base_cap + extra_from_stats

    # Fallback: scan allocated ascendancy/notable node stats (e.g. Witchhunter `Weapon Master`).
    extra_from_nodes = 0
    seen_ids: set[int] = set()
    tree_blk = summary.get("tree") or {}
    if isinstance(tree_blk, Mapping):
        for bucket in ("ascendancyNodes", "notables", "keystones", "nodes"):
            for entry in tree_blk.get(bucket) or ():
                if not isinstance(entry, Mapping):
                    continue
                nid = entry.get("id")
                if nid is not None:
                    seen_ids.add(int(nid))
                for line in entry.get("stats") or ():
                    m = _WEAPON_SET_BONUS_RE.search(str(line))
                    if m:
                        extra_from_nodes += int(m.group(1))
        if tree_graph is not None:
            for raw_nid in tree_blk.get("allocatedNodeIds") or ():
                nid = int(raw_nid)
                if nid in seen_ids:
                    continue
                node = tree_graph.nodes.get(nid)
                if node is None:
                    continue
                for line in node.stats:
                    m = _WEAPON_SET_BONUS_RE.search(line)
                    if m:
                        extra_from_nodes += int(m.group(1))

    return base_cap + extra_from_nodes


def analyze_weapon_set_tree(
    service: BuildService,
    slot: str = "main",
    *,
    tree_path: Path | str | None = None,
) -> WeaponSetTreeReport:
    """Audit all available weapon sets, passive allocations, skill bindings and capacity."""
    summary = service.bridge.call(
        "get_build_summary",
        {
            "slot": slot,
            "includeItemRaw": False,
            "includeWeaponSwap": True,
            "fields": ["PassivePointsToWeaponSetPoints"],
        },
    )
    stats = _to_build_stats(
        summary.get("stats") or {},
        character=summary.get("character"),
        skills=summary.get("skills"),
        tree=summary.get("tree"),
    )
    tree = summary.get("tree") or {}
    skills = summary.get("skills") or {}
    items = summary.get("items") or ()
    weapon_swap = summary.get("weaponSwap") or {}
    tree_ver = str(tree.get("treeVersion") or "").strip() or None
    tree_graph = load_passive_tree_graph(tree_path, version=tree_ver)

    ws1_map: dict[int, WeaponSetNodeInfo] = {}
    ws2_map: dict[int, WeaponSetNodeInfo] = {}
    ws3_map: dict[int, WeaponSetNodeInfo] = {}

    def _register_ws_node(
        nid: int,
        ws_num: Literal[1, 2, 3],
        name: str = "",
        ntype: str = "Normal",
        node_stats: Sequence[str] = (),
    ) -> None:
        info = tree_graph.nodes.get(nid) if tree_graph is not None else None
        resolved_name = name or (info.name if info is not None else f"Node {nid}")
        resolved_type = ntype if ntype != "Normal" or info is None else info.node_type
        resolved_stats = (
            list(node_stats) if node_stats else (list(info.stats) if info is not None else [])
        )
        rec = WeaponSetNodeInfo(
            node_id=nid,
            name=resolved_name,
            node_type=resolved_type,
            weapon_set=ws_num,
            stats=resolved_stats,
        )
        if ws_num == 1:
            ws1_map[nid] = rec
        elif ws_num == 2:
            ws2_map[nid] = rec
        else:
            ws3_map[nid] = rec

    for bucket_key, default_type in (
        ("nodes", "Normal"),
        ("notables", "Notable"),
        ("keystones", "Keystone"),
    ):
        for entry in tree.get(bucket_key) or ():
            if not isinstance(entry, Mapping) or entry.get("id") is None:
                continue
            ws_val = int(entry.get("weaponSet") or 0)
            if ws_val in (1, 2, 3):
                ws_lit: Literal[1, 2, 3] = 1 if ws_val == 1 else (2 if ws_val == 2 else 3)
                _register_ws_node(
                    int(entry["id"]),
                    ws_lit,
                    name=str(entry.get("name") or ""),
                    ntype=str(entry.get("type") or default_type),
                    node_stats=[str(s) for s in (entry.get("stats") or ()) if s],
                )

    for nid in tree.get("weaponSet1NodeIds") or ():
        if int(nid) not in ws1_map:
            _register_ws_node(int(nid), 1)
    for nid in tree.get("weaponSet2NodeIds") or ():
        if int(nid) not in ws2_map:
            _register_ws_node(int(nid), 2)
    for nid in tree.get("weaponSet3NodeIds") or ():
        if int(nid) not in ws3_map:
            _register_ws_node(int(nid), 3)

    ws1_items: list[str] = []
    ws2_items: list[str] = []
    ws3_items: list[str] = []
    for it in items:
        if not isinstance(it, Mapping):
            continue
        eq_slot = str(it.get("slot") or "")
        label = str(it.get("name") or it.get("baseName") or eq_slot).strip()
        if eq_slot in ("Weapon 1", "Weapon 2") and label:
            ws1_items.append(f"{eq_slot}: {label}")
        elif eq_slot in ("Weapon 1 Swap", "Weapon 2 Swap") and label:
            ws2_items.append(f"{eq_slot}: {label}")
        elif eq_slot in ("Weapon 1 Set 3", "Weapon 2 Set 3") and label:
            ws3_items.append(f"{eq_slot}: {label}")

    ws1_reported = int(weapon_swap.get("weaponSet1Passives") or tree.get("weaponSet1Passives") or 0)
    ws2_reported = int(weapon_swap.get("weaponSet2Passives") or tree.get("weaponSet2Passives") or 0)
    ws3_reported = int(weapon_swap.get("weaponSet3Passives") or tree.get("weaponSet3Passives") or 0)

    skill_bindings = _extract_skill_weapon_set_bindings(skills)

    # Enrich from `audit_build` only if `weaponSwap` was absent on a build with swap weapons
    warnings: list[str] = []
    if not weapon_swap and (ws2_items or ws3_items):
        try:
            audit = service.audit_build(slot=slot, apply_dewater=False)
            if audit.weapon_swap_audit is not None:
                ws1_reported = max(ws1_reported, audit.weapon_swap_audit.weapon_set1_passives)
                ws2_reported = max(ws2_reported, audit.weapon_swap_audit.weapon_set2_passives)
                ws3_reported = max(ws3_reported, audit.weapon_swap_audit.weapon_set3_passives)
                warnings.extend(audit.weapon_swap_audit.swap_warnings)
            if not skill_bindings and audit.skill_weapon_sets:
                skill_bindings = list(audit.skill_weapon_sets)
        except (OSError, RuntimeError, ValueError):
            pass

    def _counted_ws_nodes(ws_map: Mapping[int, WeaponSetNodeInfo]) -> int:
        if tree_graph is None:
            return len(ws_map)
        count = 0
        for nid in ws_map:
            info = tree_graph.nodes.get(nid)
            if info is not None and (
                info.is_free_allocate
                or info.is_class_start
                or info.is_ascendancy_start
                or info.ascendancy_name is not None
            ):
                continue
            count += 1
        return count

    max_ws_points = _resolve_max_weapon_set_points(service, slot, summary, tree_graph)
    ws1_points_used = max(ws1_reported, _counted_ws_nodes(ws1_map))
    ws2_points_used = max(ws2_reported, _counted_ws_nodes(ws2_map))
    ws3_points_used = max(ws3_reported, _counted_ws_nodes(ws3_map))

    ws1_skills = [b.skill_name for b in skill_bindings if b.weapon_set == "Set 1"]
    ws2_skills = [b.skill_name for b in skill_bindings if b.weapon_set == "Set 2"]
    ws3_skills = [b.skill_name for b in skill_bindings if b.weapon_set == "Set 3"]
    shared_skills = [
        b.skill_name
        for b in skill_bindings
        if b.weapon_set in ("Both", "All", "Set 1+2", "Set 1+3", "Set 2+3")
    ]

    active_set = int(weapon_swap.get("activeSet") or stats.weapon_set or 1)
    stats_by_set = _stats_by_weapon_set(active_set, summary["stats"], weapon_swap)
    has_ws3 = (
        3 in stats_by_set
        or int(weapon_swap.get("weaponSetCount") or 0) >= 3
        or bool(ws3_map or ws3_items or ws3_skills or ws3_reported)
    )
    ws1_unused = max(0, max_ws_points - ws1_points_used)
    ws2_unused = max(0, max_ws_points - ws2_points_used)
    ws3_unused = max(0, max_ws_points - ws3_points_used) if has_ws3 else 0
    points = [ws1_points_used, ws2_points_used]
    if has_ws3:
        points.append(ws3_points_used)
    most_used = max(points)
    unused_capacity = max(0, max_ws_points - most_used)

    for ws, alt_raw in stats_by_set.items():
        if ws == active_set:
            continue
        alt_stats = _to_build_stats(
            alt_raw,
            character=summary.get("character"),
            skills=skills,
            tree=tree,
        )
        if not alt_stats.attributes_met:
            warnings.append(
                f"Alternate Weapon Set {ws} fails attribute requirements "
                f"(Str {alt_stats.str_total}/{alt_stats.req_str}, "
                f"Dex {alt_stats.dex_total}/{alt_stats.req_dex}, "
                f"Int {alt_stats.int_total}/{alt_stats.req_int}) — swapping can disable gear/gems."
            )
        if alt_stats.spirit_calculated and alt_stats.spirit_unreserved < 0:
            warnings.append(
                f"Alternate Weapon Set {ws} over-reserves Spirit ({alt_stats.spirit_unreserved:+d} "
                f"free) — unbind non-essential persistent buffs from Set {ws}."
            )
        if stats.total_ehp > 0:
            ehp_drop = (stats.total_ehp - alt_stats.total_ehp) / stats.total_ehp * 100.0
            if ehp_drop >= 20.0:
                warnings.append(
                    f"Swapping to Weapon Set {ws} drops TotalEHP by {ehp_drop:.1f}% "
                    f"({stats.total_ehp:,.0f} -> {alt_stats.total_ehp:,.0f})."
                )

    if unused_capacity > 0:
        warnings.append(
            f"{unused_capacity}/{max_ws_points} Weapon Set Passive Points are unused "
            f"across all {len(points)} weapon sets."
        )
    if min(points) != most_used:
        usage = ", ".join(f"WS{i}={used}" for i, used in enumerate(points, 1))
        gaps = ", ".join(
            f"Set {i} leaves {most_used - used} paired swap point(s) unspent"
            for i, used in enumerate(points, 1)
            if used < most_used
        )
        warnings.append(f"Asymmetric Weapon Set allocation ({usage}): {gaps}.")
    if (most_used or ws2_items or ws3_items) and not (ws1_skills or ws2_skills or ws3_skills):
        other_sets = "Set 2 or Set 3" if has_ws3 else "Set 2"
        warnings.append(
            "No skills are bound exclusively to one weapon set. Lock clear skills to Set 1 "
            f"and debuff/boss/mobility skills to {other_sets} for automatic swaps."
        )

    roles = _classify_skill_roles(skill_bindings, stats.active_skills, stats.main_skill)
    recommendations: list[WeaponSetSplitRecommendation] = []

    clear_skills = roles["primary_clear"] or ([stats.main_skill] if stats.main_skill else [])
    if clear_skills:
        recommendations.append(
            WeaponSetSplitRecommendation(
                category="clear_and_mapping",
                target_weapon_set="Set 1",
                skills=clear_skills[:4],
                suggested_passive_focus=[
                    "Area of Effect / Projectile Speed / Chain / Fork / Pierce",
                    "Attack or Cast Speed & Movement Speed",
                    "On-kill recovery / clear-speed damage clusters",
                ],
                rationale=(
                    f"Lock primary clear skill(s) ({', '.join(clear_skills[:3])}) to Weapon Set 1 "
                    "so mapping stays on your fastest clear/AoE passive branch."
                ),
            )
        )

    if roles["curse_mark"]:
        recommendations.append(
            WeaponSetSplitRecommendation(
                category="curse_and_mark_debuff",
                target_weapon_set="Set 2",
                skills=roles["curse_mark"][:4],
                suggested_passive_focus=[
                    "Curse Magnitude / Increased Effect of Curses & Marks",
                    "Curse Area of Effect & Reduced Activation Delay",
                    "Skill Effect Duration",
                ],
                rationale=(
                    f"Bind {', '.join(roles['curse_mark'][:3])} exclusively to Weapon Set 2: "
                    "casting auto-swaps in 0ms to snapshot full Curse/Mark Magnitude & Duration "
                    "passives, then immediately swaps back to Set 1 on your next primary cast."
                ),
            )
        )

    if roles["utility_setup"]:
        recommendations.append(
            WeaponSetSplitRecommendation(
                category="exposure_shock_setup",
                target_weapon_set="Set 2",
                skills=roles["utility_setup"][:4],
                suggested_passive_focus=[
                    "Increased Magnitude of Shock / Exposure / Ailments",
                    "Skill Effect Duration & Area of Effect",
                    "Warcry / Offering Buff Effect & Cooldown Recovery",
                ],
                rationale=(
                    f"Bind setup/debuff skill(s) ({', '.join(roles['utility_setup'][:3])}) to "
                    f"Weapon Set 2 to scale Exposure, Shock Magnitude, or Duration with up to "
                    f"{max_ws_points} dedicated points without diluting Set 1 main-skill DPS nodes."
                ),
            )
        )

    if roles["boss_burst"]:
        recommendations.append(
            WeaponSetSplitRecommendation(
                category="single_target_boss_burst",
                target_weapon_set="Set 2",
                skills=roles["boss_burst"][:4],
                suggested_passive_focus=[
                    "Critical Damage Bonus & Elemental/Armour Penetration",
                    "Damage vs Rare & Unique Enemies / Boss Burst clusters",
                    "Energy Shield Recharge / Block / Single-target defensive layers",
                ],
                rationale=(
                    f"Bind single-target finisher(s) ({', '.join(roles['boss_burst'][:3])}) to "
                    "Weapon Set 2 with pure boss-DPS / penetration passives instead of clear AoE."
                ),
            )
        )

    if roles["mobility"] or not ws2_items:
        mob_skills = roles["mobility"] or ["Blink / Shield Charge (optional Set 2 utility)"]
        recommendations.append(
            WeaponSetSplitRecommendation(
                category="mobility_and_defensive_swap",
                target_weapon_set="Set 2",
                skills=mob_skills[:3],
                suggested_passive_focus=[
                    "Cooldown Recovery Rate (for Blink / travel skills)",
                    "Block Chance / Shield Defences / Movement Speed",
                ],
                rationale=(
                    "Use Weapon Set 2 with a Block Shield / Cooldown-Recovery offhand and travel "
                    f"skill ({', '.join(mob_skills[:2])}) for instant defensive/mobility swaps."
                ),
            )
        )

    return WeaponSetTreeReport(
        patch=POE2_PATCH,
        slot=slot,
        class_name=stats.class_name,
        ascendancy_name=stats.ascendancy_name,
        character_level=stats.level,
        active_weapon_set=active_set,
        ws1_points_used=ws1_points_used,
        ws2_points_used=ws2_points_used,
        ws3_points_used=ws3_points_used,
        max_weapon_set_points=max_ws_points,
        unused_weapon_set_capacity=unused_capacity,
        ws1_unused_points=ws1_unused,
        ws2_unused_points=ws2_unused,
        ws3_unused_points=ws3_unused,
        equipped_ws1_weapons=ws1_items,
        equipped_ws2_weapons=ws2_items,
        equipped_ws3_weapons=ws3_items,
        ws1_nodes=sorted(ws1_map.values(), key=lambda x: x.node_id),
        ws2_nodes=sorted(ws2_map.values(), key=lambda x: x.node_id),
        ws3_nodes=sorted(ws3_map.values(), key=lambda x: x.node_id),
        skill_weapon_sets=skill_bindings,
        ws1_skills=ws1_skills,
        ws2_skills=ws2_skills,
        ws3_skills=ws3_skills,
        shared_skills=shared_skills,
        recommendations=recommendations,
        warnings=warnings,
    )


_WEAPON_SLOT_TO_SET: dict[str, int] = {
    "Weapon 1": 1,
    "Weapon 2": 1,
    "Weapon 1 Swap": 2,
    "Weapon 2 Swap": 2,
    "Weapon 1 Set 3": 3,
    "Weapon 2 Set 3": 3,
}


def _skill_group_locked_weapon_set(skill_el: Any) -> int | None:
    """Return the weapon set forced by PoB2 `SkillsTab.lua` for item/default-attack groups."""
    src = (skill_el.get("source") or "").strip()
    slot_nm = (skill_el.get("slot") or "").strip()
    if not slot_nm or not (src == "Default Attack" or src.startswith("Item:")):
        return None
    return _WEAPON_SLOT_TO_SET.get(slot_nm)


def build_single_weapon_dual_set_xml(
    xml: str,
    *,
    ws1_node_ids: Sequence[int],
    ws2_node_ids: Sequence[int],
    shared_remove_node_ids: Sequence[int] = (),
    ws1_skill_group: int | None = 1,
    ws2_skill_group: int | None = None,
    active_weapon_set: Literal[1, 2] = 1,
) -> tuple[str, int | None]:
    """Lock `Weapon 1` onto `Weapon 1 Swap` and split `<WeaponSet1>` / `<WeaponSet2>` nodes."""
    import xml.etree.ElementTree as ET

    root = ET.fromstring(xml)
    ws1_clean = list(dict.fromkeys(int(n) for n in ws1_node_ids))
    ws2_clean = list(dict.fromkeys(int(n) for n in ws2_node_ids))
    overlap = sorted(set(ws1_clean) & set(ws2_clean))
    if overlap:
        raise ValueError(
            f"Passives cannot be assigned to both Weapon Set I and II ({overlap}); "
            "keep nodes needed in both sets on the shared passive tree."
        )
    if (
        ws1_skill_group is not None
        and ws2_skill_group is not None
        and int(ws1_skill_group) == int(ws2_skill_group)
    ):
        raise ValueError(
            f"ws1_skill_group and ws2_skill_group must refer to distinct socket groups "
            f"(both were {int(ws1_skill_group)})."
        )
    remove_set = {int(n) for n in shared_remove_node_ids} | set(ws1_clean) | set(ws2_clean)

    # 1. Split passive tree `<Spec>` into shared `nodes` + `<WeaponSet1>` / `<WeaponSet2>`
    tree_el = root.find("Tree")
    if tree_el is not None:
        active_spec_idx = int(tree_el.get("activeSpec") or 1)
        specs = tree_el.findall("Spec")
        spec_el = (
            specs[active_spec_idx - 1]
            if 1 <= active_spec_idx <= len(specs)
            else (specs[0] if specs else None)
        )
        if spec_el is not None:
            old_set_only: set[int] = set()
            for ws_tag in ("WeaponSet1", "WeaponSet2"):
                for ws_child in spec_el.findall(ws_tag):
                    for tok in (ws_child.get("nodes") or "").split(","):
                        if tok.strip().isdigit():
                            old_set_only.add(int(tok))
            raw_nodes = [
                int(tok)
                for tok in (spec_el.get("nodes") or "").split(",")
                if tok.strip().isdigit()
            ]
            eff_remove = remove_set | old_set_only
            shared_kept = [n for n in raw_nodes if n not in eff_remove]
            full_nodes = list(dict.fromkeys([*shared_kept, *ws1_clean, *ws2_clean]))
            spec_el.set("nodes", ",".join(str(n) for n in full_nodes))
            for tag_nm in ("URL", "WeaponSet1", "WeaponSet2"):
                for old_child in list(spec_el.findall(tag_nm)):
                    spec_el.remove(old_child)
            if ws1_clean:
                ET.SubElement(
                    spec_el,
                    "WeaponSet1",
                    {"nodes": ",".join(str(n) for n in ws1_clean)},
                )
            if ws2_clean:
                ET.SubElement(
                    spec_el,
                    "WeaponSet2",
                    {"nodes": ",".join(str(n) for n in ws2_clean)},
                )
            for ws3_child in list(spec_el.findall("WeaponSet3")):
                kept_ws3 = [
                    int(tok)
                    for tok in (ws3_child.get("nodes") or "").split(",")
                    if tok.strip().isdigit() and int(tok) not in remove_set
                ]
                if kept_ws3:
                    ws3_child.set("nodes", ",".join(str(n) for n in kept_ws3))
                else:
                    spec_el.remove(ws3_child)

    # 2. Mirror `Weapon 1` and `Weapon 2` (including empty offhand) onto Swap slots on `<ItemSet>`
    locked_w1_id: int | None = None
    items_el = root.find("Items")
    if items_el is not None:
        active_set_id = str(items_el.get("activeItemSet") or "1")
        item_sets = items_el.findall("ItemSet")
        iset = next(
            (s for s in item_sets if str(s.get("id") or "") == active_set_id),
            item_sets[0] if item_sets else None,
        )
        if iset is not None:
            iset.set("useSecondWeaponSet", "true" if active_weapon_set == 2 else "false")
            iset.set("weaponSet", str(active_weapon_set))
            slots_by_name = {str(sl.get("name") or ""): sl for sl in iset.findall("Slot")}
            w1_sl = slots_by_name.get("Weapon 1")
            if w1_sl is not None and (w1_sl.get("itemId") or "0") != "0":
                locked_w1_id = int(w1_sl.get("itemId") or 0)
                swap1 = slots_by_name.get("Weapon 1 Swap")
                if swap1 is None:
                    ET.SubElement(
                        iset,
                        "Slot",
                        {"name": "Weapon 1 Swap", "itemId": str(locked_w1_id)},
                    )
                else:
                    swap1.set("itemId", str(locked_w1_id))
            else:
                swap1 = slots_by_name.get("Weapon 1 Swap")
                if swap1 is not None:
                    swap1.set("itemId", "0")
            w2_sl = slots_by_name.get("Weapon 2")
            swap2 = slots_by_name.get("Weapon 2 Swap")
            if w2_sl is not None and (w2_sl.get("itemId") or "0") != "0":
                w2_id = str(w2_sl.get("itemId"))
                if swap2 is None:
                    ET.SubElement(iset, "Slot", {"name": "Weapon 2 Swap", "itemId": w2_id})
                else:
                    swap2.set("itemId", w2_id)
            elif swap2 is not None:
                swap2.set("itemId", "0")
    if locked_w1_id is None:
        raise ValueError(
            "Single-weapon dual Weapon Set comparison requires an equipped Weapon 1 item."
        )

    # 3. Bind skill groups exclusively to Set 1 / Set 2 and select active mainSocketGroup
    skills_el = root.find("Skills")
    sk_nodes: list[Any] = []
    if skills_el is not None:
        active_sk_id = str(skills_el.get("activeSkillSet") or "1")
        skill_sets = skills_el.findall("SkillSet")
        sk_container = next(
            (s for s in skill_sets if str(s.get("id") or "") == active_sk_id),
            skill_sets[0] if skill_sets else skills_el,
        )
        sk_nodes = sk_container.findall("Skill")
    if ws1_skill_group is not None:
        ws1_idx = int(ws1_skill_group)
        if not (1 <= ws1_idx <= len(sk_nodes)):
            raise ValueError(
                f"ws1_skill_group={ws1_idx} is out of range for active skill set "
                f"(valid: 1..{len(sk_nodes)})."
            )
        g1 = sk_nodes[ws1_idx - 1]
        locked1 = _skill_group_locked_weapon_set(g1)
        if locked1 is not None and locked1 != 1:
            raise ValueError(
                f"ws1_skill_group={ws1_idx} is granted by {g1.get('slot')!r} "
                f"(locked to Weapon Set {locked1}) and cannot be bound to Weapon Set 1."
            )
        g1.set("set1", "true")
        g1.set("set2", "false")
        g1.set("set3", "false")
    if ws2_skill_group is not None:
        ws2_idx = int(ws2_skill_group)
        if not (1 <= ws2_idx <= len(sk_nodes)):
            raise ValueError(
                f"ws2_skill_group={ws2_idx} is out of range for active skill set "
                f"(valid: 1..{len(sk_nodes)})."
            )
        g2 = sk_nodes[ws2_idx - 1]
        locked2 = _skill_group_locked_weapon_set(g2)
        if locked2 is not None and locked2 != 2:
            raise ValueError(
                f"ws2_skill_group={ws2_idx} is granted by {g2.get('slot')!r} "
                f"(locked to Weapon Set {locked2}) and cannot be bound to Weapon Set 2; "
                "select the corresponding Swap-slot skill group instead."
            )
        g2.set("set1", "false")
        g2.set("set2", "true")
        g2.set("set3", "false")

    build_el = root.find("Build")
    if build_el is not None:
        active_grp = (
            ws2_skill_group
            if (active_weapon_set == 2 and ws2_skill_group is not None)
            else ws1_skill_group
        )
        if active_grp is not None:
            build_el.set("mainSocketGroup", str(active_grp))

    rendered = ET.tostring(root, encoding="unicode")
    return f'<?xml version="1.0" encoding="UTF-8"?>\n{rendered}', locked_w1_id


def _pct_change(before: float, after: float) -> float | None:
    if abs(before) <= 1e-9:
        return None
    return round(((after - before) / before) * 100.0, 2)


def compare_single_weapon_dual_set(
    service: BuildService,
    *,
    slot: str = "main",
    ws1_node_ids: Sequence[int],
    ws2_node_ids: Sequence[int],
    shared_remove_node_ids: Sequence[int] = (),
    ws1_skill_group: int | None = None,
    ws2_skill_group: int | None = None,
    tree_path: Path | str | None = None,
) -> SingleWeaponDualSetComparison:
    """Quantify DPS/Ignite/Cooldown/AoE gains from locking 1 weapon across Weapon Set I & II."""
    active_slot = slot
    try:
        active_slot = str(service.list_slots().get("activeSlot") or slot)
    except Exception:
        active_slot = slot

    scratch_entered = False
    try:
        exported = service.bridge.call("export_build_xml", {"slot": slot})
        base_xml = str(exported["xml"])
        base_summary = service.bridge.call(
            "get_build_summary",
            {
                "slot": slot,
                "includeItemRaw": False,
                "includeWeaponSwap": True,
                "fields": [
                    "PassivePointsToWeaponSetPoints",
                    "IgniteDPS",
                    "CombinedDPS",
                    "Cooldown",
                    "AreaOfEffectMod",
                ],
            },
        )
        base_stats = _to_build_stats(
            base_summary.get("stats") or {},
            character=base_summary.get("character"),
            skills=base_summary.get("skills"),
            tree=base_summary.get("tree"),
        )
        tree_ver = str((base_summary.get("tree") or {}).get("treeVersion") or "").strip() or None
        tree_graph = load_passive_tree_graph(tree_path, version=tree_ver)

        ws1_clean = list(dict.fromkeys(int(n) for n in ws1_node_ids))
        ws2_clean = list(dict.fromkeys(int(n) for n in ws2_node_ids))
        rem_clean = list(dict.fromkeys(int(n) for n in shared_remove_node_ids))
        if tree_graph is not None:
            unknown_parts: list[str] = []
            unknown_ws1 = [n for n in ws1_clean if n not in tree_graph.nodes]
            unknown_ws2 = [n for n in ws2_clean if n not in tree_graph.nodes]
            unknown_rem = [n for n in rem_clean if n not in tree_graph.nodes]
            if unknown_ws1:
                unknown_parts.append(f"ws1={unknown_ws1}")
            if unknown_ws2:
                unknown_parts.append(f"ws2={unknown_ws2}")
            if unknown_rem:
                unknown_parts.append(f"remove={unknown_rem}")
            if unknown_parts:
                raise ValueError(
                    f"Unknown passive node ID(s) for tree {tree_graph.tree_version}: "
                    + ", ".join(unknown_parts)
                )

        eff_ws1_grp = (
            int(ws1_skill_group)
            if ws1_skill_group is not None
            else int(base_stats.calculated_skill_group or 1)
        )
        eff_ws2_grp = int(ws2_skill_group) if ws2_skill_group is not None else None
        if eff_ws2_grp is not None and eff_ws1_grp == eff_ws2_grp:
            raise ValueError(
                f"ws1_skill_group and ws2_skill_group must refer to distinct socket groups "
                f"(both resolved to {eff_ws1_grp})."
            )

        def _measure_xml_on_scratch(
            work_slot: str,
            xml_payload: str,
            skill_grp: int,
        ) -> tuple[dict[str, Any], dict[str, Any], Any]:
            service.bridge.call(
                "load_build_xml",
                {"slot": work_slot, "xml": xml_payload, "skillGroup": skill_grp},
            )
            summ = service.bridge.call(
                "get_build_summary",
                {
                    "slot": work_slot,
                    "includeItemRaw": False,
                    "fields": [
                        "PassivePointsToWeaponSetPoints",
                        "IgniteDPS",
                        "CombinedDPS",
                        "Cooldown",
                        "AreaOfEffectMod",
                    ],
                },
            )
            raw_s = dict(summ.get("stats") or {})
            parsed_s = _to_build_stats(
                raw_s,
                character=summ.get("character"),
                skills=summ.get("skills"),
                tree=summ.get("tree"),
            )
            return summ, raw_s, parsed_s

        def _verify_loaded_ws_allocations(loaded_summ: Mapping[str, Any]) -> None:
            loaded_tree = loaded_summ.get("tree")
            if not isinstance(loaded_tree, Mapping) or (
                "weaponSet1NodeIds" not in loaded_tree
                and "weaponSet2NodeIds" not in loaded_tree
            ):
                return
            raw_ws1 = loaded_tree.get("weaponSet1NodeIds")
            raw_ws2 = loaded_tree.get("weaponSet2NodeIds")
            loaded_ws1 = {int(n) for n in raw_ws1} if isinstance(raw_ws1, list) else set()
            loaded_ws2 = {int(n) for n in raw_ws2} if isinstance(raw_ws2, list) else set()
            missing_parts: list[str] = []
            missing_ws1 = [n for n in ws1_clean if n not in loaded_ws1]
            missing_ws2 = [n for n in ws2_clean if n not in loaded_ws2]
            if missing_ws1:
                missing_parts.append(f"ws1={missing_ws1}")
            if missing_ws2:
                missing_parts.append(f"ws2={missing_ws2}")
            if missing_parts:
                raise ValueError(
                    "Loaded PoB2 candidate dropped or failed to allocate requested Weapon Set "
                    f"passive node(s): {', '.join(missing_parts)}."
                )

        def _verify_calculated_weapon_set(
            raw_stats: Mapping[str, Any],
            expected_ws: Literal[1, 2],
            skill_grp: int,
        ) -> None:
            calc_ws = raw_stats.get("CalculatedWeaponSet")
            if calc_ws is not None and int(calc_ws) != expected_ws:
                raise ValueError(
                    f"PoB2 evaluated skill group {skill_grp} on Weapon Set {int(calc_ws)} "
                    f"instead of expected Weapon Set {expected_ws}."
                )

        xml_ws1, locked_w1_id = build_single_weapon_dual_set_xml(
            base_xml,
            ws1_node_ids=ws1_clean,
            ws2_node_ids=ws2_clean,
            shared_remove_node_ids=rem_clean,
            ws1_skill_group=eff_ws1_grp,
            ws2_skill_group=eff_ws2_grp,
            active_weapon_set=1,
        )

        ws1_cap = MAX_WEAPON_SET_POINTS
        ws2_cap: int | None = None
        with service._scratch_slot(slot, prefix="dual_ws", restore_slot=active_slot) as work_slot:
            scratch_entered = True
            _b1_summ, b1_raw, b1_st = _measure_xml_on_scratch(work_slot, base_xml, eff_ws1_grp)
            a1_summ, a1_raw, a1_st = _measure_xml_on_scratch(work_slot, xml_ws1, eff_ws1_grp)
            _verify_loaded_ws_allocations(a1_summ)
            _verify_calculated_weapon_set(a1_raw, 1, eff_ws1_grp)
            ws1_cap = _resolve_max_weapon_set_points(service, work_slot, a1_summ, tree_graph)

            set1_metrics = SingleWeaponDualSetSkillMetrics(
                weapon_set=1,
                skill_group=eff_ws1_grp,
                skill_name=a1_st.main_skill or b1_st.main_skill,
                effective_dps_before=round(b1_st.effective_dps, 2),
                effective_dps_after=round(a1_st.effective_dps, 2),
                effective_dps_pct=_pct_change(b1_st.effective_dps, a1_st.effective_dps),
                ignite_dps_before=round(float(b1_raw.get("IgniteDPS") or 0.0), 2),
                ignite_dps_after=round(float(a1_raw.get("IgniteDPS") or 0.0), 2),
                ignite_dps_pct=_pct_change(
                    float(b1_raw.get("IgniteDPS") or 0.0),
                    float(a1_raw.get("IgniteDPS") or 0.0),
                ),
                combined_dps_before=round(
                    float(b1_raw.get("CombinedDPS") or b1_st.combined_dps), 2
                ),
                combined_dps_after=round(
                    float(a1_raw.get("CombinedDPS") or a1_st.combined_dps), 2
                ),
                combined_dps_pct=_pct_change(
                    float(b1_raw.get("CombinedDPS") or b1_st.combined_dps),
                    float(a1_raw.get("CombinedDPS") or a1_st.combined_dps),
                ),
                cooldown_before=(
                    round(float(b1_raw["Cooldown"]), 3)
                    if b1_raw.get("Cooldown") is not None
                    else None
                ),
                cooldown_after=(
                    round(float(a1_raw["Cooldown"]), 3)
                    if a1_raw.get("Cooldown") is not None
                    else None
                ),
                aoe_mod_before=(
                    round(float(b1_raw["AreaOfEffectMod"]), 3)
                    if b1_raw.get("AreaOfEffectMod") is not None
                    else None
                ),
                aoe_mod_after=(
                    round(float(a1_raw["AreaOfEffectMod"]), 3)
                    if a1_raw.get("AreaOfEffectMod") is not None
                    else None
                ),
                total_ehp_after=round(a1_st.total_ehp, 2),
                attributes_met_after=bool(a1_st.attributes_met),
                spirit_unreserved_after=int(a1_st.spirit_unreserved),
            )
            if set1_metrics.cooldown_before is not None and set1_metrics.cooldown_after is not None:
                set1_metrics.cooldown_delta = round(
                    set1_metrics.cooldown_after - set1_metrics.cooldown_before, 3
                )

            set2_metrics: SingleWeaponDualSetSkillMetrics | None = None
            if eff_ws2_grp is not None:
                xml_ws2, _ = build_single_weapon_dual_set_xml(
                    base_xml,
                    ws1_node_ids=ws1_clean,
                    ws2_node_ids=ws2_clean,
                    shared_remove_node_ids=rem_clean,
                    ws1_skill_group=eff_ws1_grp,
                    ws2_skill_group=eff_ws2_grp,
                    active_weapon_set=2,
                )
                _b2_summ, b2_raw, b2_st = _measure_xml_on_scratch(work_slot, base_xml, eff_ws2_grp)
                a2_summ, a2_raw, a2_st = _measure_xml_on_scratch(work_slot, xml_ws2, eff_ws2_grp)
                _verify_loaded_ws_allocations(a2_summ)
                _verify_calculated_weapon_set(a2_raw, 2, eff_ws2_grp)
                ws2_cap = _resolve_max_weapon_set_points(service, work_slot, a2_summ, tree_graph)
                cd_b2 = (
                    round(float(b2_raw["Cooldown"]), 3)
                    if b2_raw.get("Cooldown") is not None
                    else None
                )
                cd_a2 = (
                    round(float(a2_raw["Cooldown"]), 3)
                    if a2_raw.get("Cooldown") is not None
                    else None
                )
                set2_metrics = SingleWeaponDualSetSkillMetrics(
                    weapon_set=2,
                    skill_group=eff_ws2_grp,
                    skill_name=a2_st.main_skill or b2_st.main_skill,
                    effective_dps_before=round(b2_st.effective_dps, 2),
                    effective_dps_after=round(a2_st.effective_dps, 2),
                    effective_dps_pct=_pct_change(b2_st.effective_dps, a2_st.effective_dps),
                    ignite_dps_before=round(float(b2_raw.get("IgniteDPS") or 0.0), 2),
                    ignite_dps_after=round(float(a2_raw.get("IgniteDPS") or 0.0), 2),
                    ignite_dps_pct=_pct_change(
                        float(b2_raw.get("IgniteDPS") or 0.0),
                        float(a2_raw.get("IgniteDPS") or 0.0),
                    ),
                    combined_dps_before=round(
                        float(b2_raw.get("CombinedDPS") or b2_st.combined_dps), 2
                    ),
                    combined_dps_after=round(
                        float(a2_raw.get("CombinedDPS") or a2_st.combined_dps), 2
                    ),
                    combined_dps_pct=_pct_change(
                        float(b2_raw.get("CombinedDPS") or b2_st.combined_dps),
                        float(a2_raw.get("CombinedDPS") or a2_st.combined_dps),
                    ),
                    cooldown_before=cd_b2,
                    cooldown_after=cd_a2,
                    cooldown_delta=(
                        round(cd_a2 - cd_b2, 3)
                        if (cd_b2 is not None and cd_a2 is not None)
                        else None
                    ),
                    aoe_mod_before=(
                        round(float(b2_raw["AreaOfEffectMod"]), 3)
                        if b2_raw.get("AreaOfEffectMod") is not None
                        else None
                    ),
                    aoe_mod_after=(
                        round(float(a2_raw["AreaOfEffectMod"]), 3)
                        if a2_raw.get("AreaOfEffectMod") is not None
                        else None
                    ),
                    total_ehp_after=round(a2_st.total_ehp, 2),
                    attributes_met_after=bool(a2_st.attributes_met),
                    spirit_unreserved_after=int(a2_st.spirit_unreserved),
                )
    finally:
        if not scratch_entered and active_slot != slot:
            try:
                service.bridge.call("switch_slot", {"slot": active_slot, "createIfMissing": False})
            except Exception:
                pass

    def _count_paid(nids: Sequence[int]) -> int:
        dedup = list(dict.fromkeys(int(n) for n in nids))
        if tree_graph is None:
            return len(dedup)
        cnt = 0
        for nid in dedup:
            info = tree_graph.nodes.get(nid)
            if info is not None and (
                info.is_free_allocate
                or info.is_class_start
                or info.is_ascendancy_start
                or info.ascendancy_name is not None
            ):
                continue
            cnt += 1
        return cnt

    ws1_pts = _count_paid(ws1_clean)
    ws2_pts = _count_paid(ws2_clean)
    eff_ws2_cap = ws2_cap if ws2_cap is not None else ws1_cap
    max_ws_points = min(ws1_cap, eff_ws2_cap)
    within_budget = ws1_pts <= ws1_cap and ws2_pts <= eff_ws2_cap
    attrs_failed = (not set1_metrics.attributes_met_after) or (
        set2_metrics is not None and not set2_metrics.attributes_met_after
    )
    attrs_safe = bool(
        set2_metrics is not None
        and set1_metrics.attributes_met_after
        and set2_metrics.attributes_met_after
    )

    warnings_out: list[str] = []
    if locked_w1_id is None:
        warnings_out.append("No equipped Weapon 1 item found to mirror onto Weapon 1 Swap.")
    if not within_budget:
        warnings_out.append(
            f"Weapon Set passive allocation (WS1={ws1_pts}, WS2={ws2_pts}) exceeds "
            f"capacity ({max_ws_points} points)."
        )
    if attrs_failed:
        warnings_out.append(
            "Attribute shortfall detected on one of the split Weapon Sets — keep mandatory "
            "attribute travel nodes on the shared trunk."
        )
    elif set2_metrics is None:
        warnings_out.append(
            "Weapon Set II skill group was not evaluated — swap_attributes_safe remains "
            "unverified (False); pass ws2_skill_group to check Set II requirements."
        )

    return SingleWeaponDualSetComparison(
        patch=POE2_PATCH,
        slot=slot,
        locked_weapon_item_id=locked_w1_id,
        ws1_points_allocated=ws1_pts,
        ws2_points_allocated=ws2_pts,
        max_weapon_set_points=max_ws_points,
        within_point_budget=within_budget,
        swap_attributes_safe=attrs_safe,
        set1_metrics=set1_metrics,
        set2_metrics=set2_metrics,
        dual_set_xml=xml_ws1,
        warnings=warnings_out,
    )


def _parse_steiner_target_tokens(targets: Sequence[str | int] | str | None) -> list[str]:
    if targets is None:
        return []
    raw_list: list[str] = (
        [targets] if isinstance(targets, str) else [str(item) for item in targets]
    )
    tokens: list[str] = []
    seen: set[str] = set()
    for entry in raw_list:
        for part in re.split(r"[,;\n]+", entry):
            cleaned = part.strip()
            if not cleaned:
                continue
            key = cleaned.lower()
            if key not in seen:
                seen.add(key)
                tokens.append(cleaned)
    return tokens


def _prune_redundant_steiner_nodes(
    added: set[int],
    alloc_set: set[int],
    required_targets: set[int],
    adjacency: Mapping[int, frozenset[int]],
) -> set[int]:
    """Iteratively remove non-target added nodes whose removal preserves target reachability."""
    kept = set(added)
    changed = True
    while changed:
        changed = False
        for candidate in sorted(kept - required_targets):
            trial_allowed = alloc_set | (kept - {candidate})
            seen: set[int] = set(alloc_set)
            q: deque[int] = deque(sorted(alloc_set))
            while q:
                u = q.popleft()
                for v in adjacency.get(u, ()):
                    if v in trial_allowed and v not in seen:
                        seen.add(v)
                        q.append(v)
            if required_targets.issubset(seen):
                kept.remove(candidate)
                changed = True
    return kept


def _solve_steiner_subgraph(
    alloc_set: set[int],
    targets: list[int],
    allowed: set[int],
    adjacency: Mapping[int, frozenset[int]],
    dist_root: Mapping[int, int],
    parent_root: Mapping[int, int | None],
) -> set[int]:
    """Compute a minimum-point connected Steiner node set spanning `alloc_set` and `targets`.

    Combines Kou-Markowsky-Berman (KMB) metric-closure MST expansion with iterative
    nearest-terminal shortest-path growth, then prunes any redundant non-target nodes.
    """
    required = set(targets)
    if not required:
        return set()

    # 1. Precompute single-source BFS from each unallocated target
    bfs_by_t: dict[int, tuple[dict[int, int], dict[int, int | None]]] = {}
    for t in targets:
        bfs_by_t[t] = _bfs_shortest_paths({t}, allowed, adjacency)

    # 2. KMB metric-closure MST over terminals T = {-1 (alloc_set super-root)} U targets
    root_id = -1
    terminals = [root_id, *targets]
    edges: list[tuple[int, int, int]] = []
    for t in targets:
        edges.append((dist_root[t], root_id, t))
    for i, u in enumerate(targets):
        du_map = bfs_by_t[u][0]
        for v in targets[i + 1 :]:
            if v in du_map:
                edges.append((du_map[v], u, v))
    edges.sort(key=lambda e: (e[0], e[1], e[2]))

    uf_parent: dict[int, int] = {t: t for t in terminals}

    def _find(x: int) -> int:
        while uf_parent[x] != x:
            uf_parent[x] = uf_parent[uf_parent[x]]
            x = uf_parent[x]
        return x

    kmb_nodes: set[int] = set()
    for _w, u, v in edges:
        ru, rv = _find(u), _find(v)
        if ru == rv:
            continue
        uf_parent[rv] = ru
        if u == root_id:
            path = _reconstruct_bfs_path(v, parent_root)
        elif v == root_id:
            path = _reconstruct_bfs_path(u, parent_root)
        else:
            path = _reconstruct_bfs_path(v, bfs_by_t[u][1])
        kmb_nodes.update(nid for nid in path if nid not in alloc_set)

    best_added = _prune_redundant_steiner_nodes(kmb_nodes, alloc_set, required, adjacency)

    # 3. Iterative shortest-path Steiner growth (connect nearest remaining target to grown tree)
    def _iterative_grow(first_target: int | None) -> set[int]:
        grown = set(alloc_set)
        remaining = set(required)
        if first_target is not None and first_target in remaining:
            for nid in _reconstruct_bfs_path(first_target, parent_root):
                grown.add(nid)
            remaining.remove(first_target)
        while remaining:
            d_cur, p_cur = _bfs_shortest_paths(grown, allowed, adjacency)
            nxt = min(remaining, key=lambda tid: (d_cur.get(tid, 10**9), tid))
            if nxt not in d_cur:
                break
            for nid in _reconstruct_bfs_path(nxt, p_cur):
                grown.add(nid)
            remaining.remove(nxt)
        raw_added = grown - alloc_set
        return _prune_redundant_steiner_nodes(raw_added, alloc_set, required, adjacency)

    seed_choices: list[int | None] = [None]
    if len(targets) <= 6:
        seed_choices.extend(targets)
    for seed in seed_choices:
        cand = _iterative_grow(seed)
        if required.issubset(cand) and len(cand) < len(best_added):
            best_added = cand

    return best_added


def solve_steiner_tree(
    service: BuildService,
    targets: Sequence[str | int] | str,
    *,
    slot: str = "main",
    stat: str = "FullDPS",
    tree_path: Path | str | None = None,
) -> SteinerTreeReport:
    """Connect multiple target passive nodes to the current tree using minimum passive points."""
    tokens = _parse_steiner_target_tokens(targets)
    if not tokens:
        raise ValueError(
            "Pass at least one target node name or ID via --targets "
            "(e.g. --targets 'Stand and Deliver,Tenfold Attacks')."
        )

    tree_graph, allocated, summary = _build_passives(service, slot, tree_path)
    stats = _to_build_stats(
        summary.get("stats") or {},
        character=summary.get("character"),
        skills=summary.get("skills"),
        tree=summary.get("tree"),
    )
    raw_alloc = {nid for nid in allocated if nid < 65536}

    ascendancy_ids = {
        nid
        for nid in raw_alloc
        if (node := tree_graph.nodes.get(nid)) is not None and node.is_ascendancy
    }
    alloc_set = raw_alloc - ascendancy_ids

    allowed = alloc_set.union(tree_graph.passive_ids)
    dist_root, parent_root = _bfs_shortest_paths(alloc_set, allowed, tree_graph.adjacency)

    # Index non-ascendancy nodes by lowercase name for fast resolution
    nodes_by_lower_name: dict[str, list[int]] = {}
    for nid in allowed:
        node = tree_graph.nodes.get(nid)
        if node is not None and node.name:
            nodes_by_lower_name.setdefault(node.name.strip().lower(), []).append(nid)

    def _target_sort_key(nid: int) -> tuple[int, int, int, int]:
        node = tree_graph.nodes[nid]
        is_special = 0 if (node.is_notable or node.is_keystone or node.is_jewel_socket) else 1
        already = 0 if nid in alloc_set else 1
        return (is_special, dist_root.get(nid, 10**9), already, nid)

    resolved_ids: list[int] = []
    resolved_names: list[str] = []
    unresolved: list[str] = []

    for tok in tokens:
        matched_nid: int | None = None
        if tok.isdigit():
            cand_id = int(tok)
            node = tree_graph.nodes.get(cand_id)
            if node is not None and cand_id in allowed:
                matched_nid = cand_id
        else:
            low = tok.lower()
            exact = nodes_by_lower_name.get(low)
            if exact:
                matched_nid = min(exact, key=_target_sort_key)
            else:
                sub_matches = [
                    nid
                    for lname, nids in nodes_by_lower_name.items()
                    if low in lname
                    for nid in nids
                ]
                if sub_matches:
                    matched_nid = min(
                        sub_matches,
                        key=lambda nid: (
                            0
                            if (
                                tree_graph.nodes[nid].is_notable
                                or tree_graph.nodes[nid].is_keystone
                            )
                            else 1,
                            len(tree_graph.nodes[nid].name),
                            dist_root.get(nid, 10**9),
                            nid,
                        ),
                    )

        if matched_nid is None:
            unresolved.append(tok)
            continue
        if matched_nid not in resolved_ids:
            resolved_ids.append(matched_nid)
            node = tree_graph.nodes[matched_nid]
            resolved_names.append(node.name or f"Node {matched_nid}")

    if unresolved:
        raise ValueError(
            f"Could not resolve passive tree target(s): {', '.join(unresolved)} "
            "(pass valid main-tree notable/keystone/socket names or node IDs)."
        )

    already_alloc_names: list[str] = []
    unalloc_targets: list[int] = []
    unreachable_names: list[str] = []
    for nid, nm in zip(resolved_ids, resolved_names, strict=True):
        if nid in alloc_set:
            already_alloc_names.append(nm)
        elif nid not in dist_root:
            unreachable_names.append(nm)
        else:
            unalloc_targets.append(nid)

    warnings: list[str] = []
    if already_alloc_names:
        warnings.append(
            f"Target(s) already allocated on slot {slot!r}: {', '.join(already_alloc_names)}."
        )
    if unreachable_names:
        warnings.append(
            f"Target(s) unreachable from current allocated tree: {', '.join(unreachable_names)}."
        )

    feasible = len(unreachable_names) == 0
    naive_sum = sum(dist_root[t] for t in unalloc_targets)
    added_set = _solve_steiner_subgraph(
        alloc_set,
        unalloc_targets,
        allowed,
        tree_graph.adjacency,
        dist_root,
        parent_root,
    )

    # Order added nodes in connected BFS allocation order outward from `alloc_set`
    ordered_added_ids: list[int] = []
    if added_set:
        subgraph_allowed = alloc_set | added_set
        seen: set[int] = set(alloc_set)
        q: deque[int] = deque(sorted(alloc_set))
        while q:
            u = q.popleft()
            for v in sorted(tree_graph.adjacency.get(u, ())):
                if v in subgraph_allowed and v not in seen:
                    seen.add(v)
                    ordered_added_ids.append(v)
                    q.append(v)

    target_id_set = set(unalloc_targets)
    added_steps: list[SteinerNodeStep] = []
    for idx, nid in enumerate(ordered_added_ids, start=1):
        node = tree_graph.nodes.get(nid)
        added_steps.append(
            SteinerNodeStep(
                step=idx,
                node_id=nid,
                name=(node.name if node is not None and node.name else f"Node {nid}"),
                node_type=(node.node_type if node is not None else "Normal"),
                is_target=(nid in target_id_set),
                stats=list(node.stats) if node is not None else [],
            )
        )

    from poe2brain.pob.upgrades import estimate_poe2_gold_respec

    total_pts = len(ordered_added_ids)
    shared_saved = max(0, naive_sum - total_pts)
    gold_per_pt = estimate_poe2_gold_respec(stats.level).gold_per_passive_point

    stat_delta = stat_pct = dps_delta = dps_pct = ehp_delta = ehp_pct = 0.0
    if ordered_added_ids:
        try:
            diff = service.diff_passive_nodes(add_node_ids=ordered_added_ids, slot=slot)
            stat_delta, stat_pct, dps_delta, dps_pct, ehp_delta, ehp_pct = _extract_diff_metrics(
                diff, stat
            )
        except Exception as exc:
            warnings.append(f"Live PoB2 stat delta evaluation skipped: {exc}")

    denom = max(1, total_pts)
    return SteinerTreeReport(
        patch=POE2_PATCH,
        slot=slot,
        stat=stat,
        character_level=stats.level,
        targets_requested=tokens,
        resolved_target_ids=resolved_ids,
        resolved_target_names=resolved_names,
        already_allocated_targets=already_alloc_names,
        unreachable_targets=unreachable_names,
        feasible=feasible,
        total_points_needed=total_pts,
        naive_sum_points=naive_sum,
        shared_travel_points_saved=shared_saved,
        added_node_ids=ordered_added_ids,
        added_nodes=added_steps,
        dps_delta=round(dps_delta, 2),
        dps_pct=round(dps_pct, 3),
        ehp_delta=round(ehp_delta, 2),
        ehp_pct=round(ehp_pct, 3),
        stat_delta=round(stat_delta, 2),
        stat_pct=round(stat_pct, 3),
        dps_gain_per_point=round(dps_delta / denom, 2) if total_pts > 0 else 0.0,
        ehp_gain_per_point=round(ehp_delta / denom, 2) if total_pts > 0 else 0.0,
        respec_gold_if_swapped=total_pts * gold_per_pt,
        warnings=warnings,
    )


def _parse_dual_set_targets(
    targets: Sequence[str | int] | str,
) -> tuple[list[int], list[int], list[int], int | None, int | None]:
    raw_items = [targets] if isinstance(targets, str) else [str(t) for t in targets]
    ws1: list[int] = []
    ws2: list[int] = []
    rem: list[int] = []
    sg1: int | None = None
    sg2: int | None = None
    for item in raw_items:
        for clause in str(item).split(";"):
            part = clause.strip()
            if not part:
                continue
            if ":" not in part:
                raise ValueError(
                    f"Invalid weapon-set target spec {part!r}; expected prefixed clauses "
                    "like 'ws1:8092,59028', 'ws2:57039,11037', 'sg1:1', 'sg2:2'."
                )
            prefix, val = (x.strip() for x in part.split(":", 1))
            pkey = prefix.lower().replace("_", "").replace("-", "")
            if pkey in ("ws1", "set1"):
                ws1.extend(int(x.strip()) for x in val.split(",") if x.strip())
            elif pkey in ("ws2", "set2"):
                ws2.extend(int(x.strip()) for x in val.split(",") if x.strip())
            elif pkey in ("remove", "sharedremove"):
                rem.extend(int(x.strip()) for x in val.split(",") if x.strip())
            elif pkey in ("sg1", "ws1skillgroup", "set1group"):
                sg1 = int(val)
            elif pkey in ("sg2", "ws2skillgroup", "set2group"):
                sg2 = int(val)
            else:
                raise ValueError(
                    f"Unknown weapon-set target prefix {prefix!r}; expected ws1, ws2, "
                    "remove, sg1, or sg2."
                )
    return ws1, ws2, rem, sg1, sg2


def run_tree_tool(
    service: BuildService,
    mode: TreeToolMode = "rank-wheels",
    *,
    slot: str = "main",
    stat: str = "FullDPS",
    max_path_dist: int = 10,
    top_n: int = 8,
    max_evals: int = 25,
    targets: Sequence[str | int] | str | None = None,
    tree_path: Path | str | None = None,
) -> (
    PassiveWheelReport
    | PassivePruneReport
    | WeaponSetTreeReport
    | SingleWeaponDualSetComparison
    | SteinerTreeReport
):
    """Unified entrypoint for CLI (`poe2 pob tree`) and MCP (`poe2_pob_tree`)."""
    norm_mode = mode.strip().lower().replace("_", "-")
    if norm_mode == "rank-wheels":
        return rank_passive_wheels(
            service,
            slot=slot,
            stat=stat,
            max_path_dist=max_path_dist,
            top_n=top_n,
            tree_path=tree_path,
        )
    if norm_mode == "prune":
        return prune_passive_nodes(
            service,
            slot=slot,
            stat=stat,
            top_n=top_n,
            max_evals=max_evals,
            tree_path=tree_path,
        )
    if norm_mode == "weapon-set":
        if targets:
            ws1, ws2, rem, sg1, sg2 = _parse_dual_set_targets(targets)
            return compare_single_weapon_dual_set(
                service,
                slot=slot,
                ws1_node_ids=ws1,
                ws2_node_ids=ws2,
                shared_remove_node_ids=rem,
                ws1_skill_group=sg1,
                ws2_skill_group=sg2,
                tree_path=tree_path,
            )
        return analyze_weapon_set_tree(
            service,
            slot=slot,
            tree_path=tree_path,
        )
    if norm_mode == "steiner":
        return solve_steiner_tree(
            service,
            targets=targets or (),
            slot=slot,
            stat=stat,
            tree_path=tree_path,
        )
    raise ValueError(
        f"Unsupported tree tool mode {mode!r}; expected 'rank-wheels', 'prune', "
        "'weapon-set', or 'steiner'."
    )


__all__ = [
    "MAX_WEAPON_SET_POINTS",
    "PassivePruneCandidate",
    "PassivePruneReport",
    "PassiveTreeGraph",
    "PassiveWheelCandidate",
    "PassiveWheelReport",
    "SingleWeaponDualSetComparison",
    "SingleWeaponDualSetSkillMetrics",
    "SkillRole",
    "SteinerNodeStep",
    "SteinerTreeReport",
    "TreeToolMode",
    "WeaponSetNodeInfo",
    "WeaponSetSplitRecommendation",
    "WeaponSetTreeReport",
    "analyze_weapon_set_tree",
    "build_single_weapon_dual_set_xml",
    "classify_skill_role",
    "classify_skill_roles",
    "compare_single_weapon_dual_set",
    "load_passive_tree_graph",
    "path_to_node",
    "prune_passive_nodes",
    "reachable_within",
    "search_passive_tree",
    "rank_passive_wheels",
    "run_tree_tool",
    "solve_steiner_tree",
]
