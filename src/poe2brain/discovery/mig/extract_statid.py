# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""GGG `stat_id` tokenizer -> typed MIG edges.

Stat ids are snake_case token streams (`*_permyriad_to_add_as_unscalable_damage_to_*`,
`*_per_*`, `*_on_reaching_low_mana`, ...). Rules match token sub-sequences only.
"""

from __future__ import annotations

import re

from poe2brain.discovery.mig.graph import MigEdge

# (edge type, destination, inbound, token regex over "_"-joined stat id)
STAT_TOKEN_RULES: tuple[tuple[str, str, bool, re.Pattern[str]], ...] = tuple(
    (t, d, inbound, re.compile(p))
    for t, d, inbound, p in (
        (
            "inherits_weapon_or_hit",
            "q:ailment_magnitude",
            False,
            r"(?:^|_)(?:permyriad_to_)?add_as_unscalable_damage_to(?:_|$)|unscalable_damage_to_",
        ),
        ("scales_per_stack_or_projectile", "q:per_stat", False, r"(?:^|_)per(?:_|$)"),
        (
            "scales_per_stack_or_projectile",
            "q:projectile_count",
            False,
            r"number_of_(?:additional_)?projectiles|projectiles_can_shotgun|number_of_targets_to_pierce",
        ),
        (
            "triggers_on_event",
            "ev:stat_event",
            True,
            r"(?:^|_)on_(?:hitting|reaching|kill|hit|use|death|block)(?:_|$)|(?:^|_)when_",
        ),
        (
            "triggers_on_event",
            "q:triggered_effect",
            False,
            r"(?:^|_)(?:trigger|secondary_explode|explode_on)(?:_|$|s_)",
        ),
        ("consumes_resource", "res:mana", False, r"without_mana_cost|usable_without"),
        ("consumes_resource", "res:minion_life", False, r"_removed_from_(?:nearby_)?minion"),
        (
            "stores_and_releases",
            "q:stored_value",
            False,
            r"(?:^|_)(?:stored|store|max_health_stored)(?:_|$)",
        ),
        (
            "caps_or_clamps",
            "q:cap",
            False,
            r"(?:^|_)(?:cannot|maximum|limit|cap)(?:_|$)|deal_no_damage",
        ),
        (
            "modifies_tag_or_conversion",
            "q:tag_or_conversion",
            False,
            r"(?:^|_)(?:convert|converted|as_extra)(?:_|$)",
        ),
    )
)


def statid_edges(src: str, stat_id: str) -> list[MigEdge]:
    out = []
    for edge_type, dst, inbound, pattern in STAT_TOKEN_RULES:
        if pattern.search(stat_id):
            a, b = (dst, src) if inbound else (src, dst)
            out.append(
                MigEdge(
                    a,
                    b,
                    edge_type,
                    "stat_id_token",
                    (stat_id,),
                    condition="stat_id",
                    confidence=0.6,
                )
            )
    return out


def extract_entity_statids(entity: dict) -> list[MigEdge]:
    return [e for sid in entity.get("stat_ids", []) for e in statid_edges(entity["eid"], sid)]
