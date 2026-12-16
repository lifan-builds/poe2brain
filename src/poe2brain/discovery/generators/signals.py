# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Per-entity anomaly signals from MIG edge structure, with M1-M5 taxonomy tags."""

from __future__ import annotations

import re

from poe2brain.discovery.generators.context import Context, line_key
from poe2brain.discovery.generators.structural import (
    curse_count_scaler,
    percent_max_life_debuff,
    quality_projectiles_added,
    unmodeled_spread_projectiles,
)
from poe2brain.discovery.mig.graph import MigEdge

# signal -> (weight, mechanism tag)
SIGNALS: dict[str, tuple[float, str]] = {
    "pob2_nil": (1.5, "M4.unmodeled_stat"),
    "pob2_partial": (0.6, "M4.unmodeled_stat"),
    "pob2_unmapped": (0.4, "M4.unmodeled_stat"),
    "stores": (1.5, "M3.stored_damage_feedback"),
    "releases": (1.0, "M3.stored_damage_feedback"),
    "copies": (1.5, "M3.copy_inherits_counter"),
    "inherits": (1.2, "M4.ground_surface_weapon_inheritance"),
    "detonates_ailment": (1.5, "M4.detonation_of_ailment"),
    "magnitude_amp": (0.8, "M1.per_stage_ailment_magnitude"),
    "per_stage": (1.0, "M1.per_stage_ailment_magnitude"),
    "compound": (1.5, "M3.unbounded_stack"),
    "per_resource": (0.8, "M3.cost_scaling_feedback"),
    "projectile_mult": (0.8, "M4.merged_projectile_multiplicity"),
    "trigger_out": (0.6, "M3.trigger_feedback"),
    "event_kill": (0.6, "M3.minion_death_trigger_loop"),
    "event_use": (0.6, "M5.use_vs_release_asymmetry"),
    "event_threshold": (0.6, "M5.resource_gate_bypass_window"),
    "event_other": (0.5, "M3.trigger_feedback"),
    "gate_bypass": (2.0, "M5.resource_gate_bypass_window"),
    "linked_max": (1.5, "M5.zero_cap_boundary"),
    "at_max": (1.0, "M5.zero_cap_boundary"),
    "reduced_max": (0.4, "M5.zero_cap_boundary"),
    "cost_convert": (1.2, "M3.cost_scaling_feedback"),
    "rule_rewrite": (1.0, "M1.double_dip_damage_modifiers"),
    "self_damage": (1.2, "M3.self_damage_trigger_loop"),
    "on_kill": (1.0, "M3.overkill_chain_exponential"),
    "keeps_modifiers": (0.6, "M2.cross_set_snapshot"),
    "consume_extra": (0.8, "M3.consume_cap_bypass"),
    "chance": (0.6, "M5.chance_sum_to_certainty"),
    "unbounded": (0.5, "M5.unique_rule_override"),
    "percent_max_life_debuff": (1.5, "M4.unmodeled_stat"),
    "curse_count_scaler": (1.2, "M5.unique_rule_override"),
    "spread_projectiles": (1.0, "M4.merged_projectile_multiplicity"),
    "quality_breakpoint": (0.8, "M4.alt_quality_breakpoint"),
}
_REWRITE_RE = re.compile(
    r"also apply to you|modified by your damage modifiers|in place of|treated as|counts? as|"
    r"attributed to",
    re.I,
)
CHANCE_RE = re.compile(r"\d+% chance", re.I)
CHANCE_EDGE_TYPES = ("copies_entity", "produces_resource")
_HARD_BOUNDS = ("cooldown", "limit", "limit_n", "maximum_of_n", "n_maximum", "up_to_n", "only_one")


def edge_signal(e: MigEdge, eid: str) -> str | None:
    t, other = e.type, (e.dst if e.src == eid else e.src)
    inbound = e.dst == eid
    if t == "bypasses_pob2_stat_id":
        return {"nil": "pob2_nil", "partial": "pob2_partial"}.get(
            e.condition or "", "pob2_unmapped"
        )
    if t == "stores_and_releases":
        return "releases" if other == "q:released_value" else "stores"
    if t == "copies_entity":
        return "copies"
    if t == "inherits_weapon_or_hit":
        return "inherits"
    if t == "modifies_tag_or_conversion":
        if inbound and other.endswith("_magnitude"):
            return "detonates_ailment"
        if other.endswith("_cost"):
            return "cost_convert"
        if any(_REWRITE_RE.search(ln) for ln in e.evidence):
            return "rule_rewrite"
        return None
    if t == "scales_per_stack_or_projectile":
        if other.endswith("_magnitude"):
            return "magnitude_amp"
        if other == "q:per_stage":
            return "per_stage"
        if other == "q:per_stack":
            return "compound"
        if other in ("q:projectile_count", "q:merged_hits"):
            return "projectile_mult" if (e.gain or 0) >= 3 or other == "q:merged_hits" else None
        if other.startswith("q:per_") and other not in ("q:per_stat", "q:per_count"):
            return "per_resource"
        if other == "q:skill_cost":
            return "cost_convert"
        if other == "q:quality_breakpoint":
            return "quality_breakpoint" if (e.gain or 0) * 20 >= 1 else None
        return None
    if t == "triggers_on_event":
        if e.condition == "self_damage":
            return "self_damage"
        if e.condition == "on_kill":
            return "on_kill"
        if inbound and other.startswith("ev:") and other not in ("ev:stat_event", "ev:event"):
            return {
                "ev:kill": "event_kill",
                "ev:death": "event_kill",
                "ev:use": "event_use",
                "ev:reach_threshold": "event_threshold",
            }.get(other, "event_other")
        if not inbound and other == "q:triggered_effect":
            return "trigger_out"
        return None
    if t == "consumes_resource" and e.condition == "gate_bypass":
        return "gate_bypass"
    if t == "caps_or_clamps":
        return {
            "linked_maximum": "linked_max",
            "at_maximum": "at_max",
            "reduced_maximum": "reduced_max",
            "extra_consume": "consume_extra",
        }.get(e.bound or "")
    if t == "persists_across_weapon_swap" and e.condition in ("keeps_modifiers", "weapon_set"):
        return "keeps_modifiers"
    return None


def entity_signals(ctx: Context, eid: str) -> dict[str, MigEdge]:
    """First grounding edge per signal for one entity."""
    out: dict[str, MigEdge] = {}
    edges = ctx.entity_edges(eid)
    for e in edges:
        sig = edge_signal(e, eid)
        if sig and sig not in out:
            out[sig] = e
        if e.type in CHANCE_EDGE_TYPES and any(CHANCE_RE.search(ln) for ln in e.evidence):
            out.setdefault("chance", e)
    corpus = ctx.corpus[eid]
    for e in edges:
        # Resource joins repeat both original edges for every producer/consumer pair.
        if (e.condition or "").startswith("resource_link:"):
            continue
        lines = [ln for ln in e.evidence if line_key(ln) in corpus]
        if not lines:
            continue
        if any(percent_max_life_debuff(ln) for ln in lines):
            out.setdefault("percent_max_life_debuff", e)
        if curse_count_scaler(lines):
            out.setdefault("curse_count_scaler", e)
        if e.type != "scales_per_stack_or_projectile":
            continue
        types = ctx.skill_types.get(eid, [])
        if e.dst == "q:quality_breakpoint":
            # per-quality rate -> Q20 integer projectiles added on top of the entity's base count
            added = quality_projectiles_added(lines)
            hit = added > 0 and unmodeled_spread_projectiles(
                types, sorted(ctx.corpus.get(eid, set())), quality_added=added
            )
        else:
            hit = unmodeled_spread_projectiles(types, lines, e.gain)
        if hit:
            out.setdefault("spread_projectiles", e)
    scaling = {"per_stage", "compound", "per_resource", "copies", "stores", "magnitude_amp"}
    capped = any(e.type == "caps_or_clamps" and (e.bound or "") in _HARD_BOUNDS for e in edges)
    if scaling & out.keys() and not capped:
        out["unbounded"] = next(out[s] for s in sorted(scaling & out.keys()))
    return out


def leverage(sigs: dict[str, MigEdge]) -> float:
    return sum(SIGNALS[s][0] for s in sigs)


def tags_for(sigs: set[str]) -> list[str]:
    return sorted({SIGNALS[s][1] for s in sigs if s in SIGNALS})
