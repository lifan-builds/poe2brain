# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoB2-style `skill_types` RPN vocabulary -> typed MIG edges."""

from __future__ import annotations

from poe2brain.discovery.mig.graph import MigEdge

# skill type -> [(edge type, destination, inbound, bound)]
SKILL_TYPE_EDGES: dict[str, tuple[tuple[str, str, bool, str | None], ...]] = {
    "TriggersOtherSkill": (("triggers_on_event", "q:triggered_effect", False, None),),
    "GeneratesEnergy": (("produces_resource", "res:energy", False, None),),
    "Meta": (("enables", "q:socketed_skill", False, None),),
    "Invocation": (("stores_and_releases", "q:stored_value", False, None),),
    "Minion": (
        ("produces_resource", "res:minion", False, None),
        ("persists_across_weapon_swap", "q:weapon_set_state", False, "minion"),
    ),
    "Persistent": (("persists_across_weapon_swap", "q:weapon_set_state", False, "persistent"),),
    "OngoingSkill": (("persists_across_weapon_swap", "q:weapon_set_state", False, "ongoing"),),
    "Totem": (("persists_across_weapon_swap", "q:weapon_set_state", False, "totem"),),
    "Duration": (("persists_across_weapon_swap", "q:weapon_set_state", False, "duration"),),
    "CreatesGroundEffect": (("produces_resource", "res:ground", False, None),),
    "Detonator": (("consumes_resource", "res:detonatable", False, None),),
    "DetonatesAfterTime": (
        ("triggers_on_event", "ev:expire", True, None),
        ("produces_resource", "res:detonatable", False, None),
    ),
    "Merging": (("scales_per_stack_or_projectile", "q:merged_hits", False, None),),
    "GainsStages": (("scales_per_stack_or_projectile", "q:per_stage", False, None),),
    "SkillConsumesFreeze": (("consumes_resource", "res:freeze", False, None),),
    "ConsumesInfusion": (("consumes_resource", "res:infusion", False, None),),
    "TargetsDestructibleCorpses": (("consumes_resource", "res:corpse", False, None),),
    "GeneratesRemnants": (("produces_resource", "res:remnant", False, None),),
    "IceCrystal": (("produces_resource", "res:ice_crystal", False, None),),
    "Channel": (("triggers_on_event", "ev:use", True, None),),
    "Cooldown": (("caps_or_clamps", "q:cap", False, "cooldown"),),
    "Limit": (("caps_or_clamps", "q:cap", False, "limit"),),
}


def extract_entity_types(entity: dict) -> list[MigEdge]:
    eid = entity["eid"]
    out = []
    for st in entity.get("skill_types", []):
        for edge_type, dst, inbound, bound in SKILL_TYPE_EDGES.get(st, ()):
            a, b = (dst, eid) if inbound else (eid, dst)
            out.append(
                MigEdge(
                    a,
                    b,
                    edge_type,
                    "skill_types_rpn",
                    (f"skill_type:{st}",),
                    bound=bound,
                    condition="skill_type",
                    confidence=0.5,
                )
            )
    return out


def link_resources(edges: list[MigEdge]) -> list[MigEdge]:
    """Join entity consumers and producers of the same abstract resource (`res:*`)."""
    producers: dict[str, list[MigEdge]] = {}
    for e in edges:
        if e.type == "produces_resource" and e.dst.startswith("res:") and e.src.startswith("E"):
            producers.setdefault(e.dst, []).append(e)
    out = []
    for c in edges:
        if (
            c.type != "consumes_resource"
            or not c.dst.startswith("res:")
            or not c.src.startswith("E")
        ):
            continue
        for p in producers.get(c.dst, []):
            if p.src != c.src:
                out.append(
                    MigEdge(
                        c.src,
                        p.src,
                        "consumes_resource",
                        c.extractor,
                        (*c.evidence, *p.evidence),
                        bound=c.bound,
                        condition=f"resource_link:{c.dst}",
                        confidence=0.4,
                    )
                )
    return out
