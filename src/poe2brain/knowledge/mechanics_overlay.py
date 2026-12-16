# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Supplemental mechanics facts served alongside the bundled `mechanics_facts` table.

Rows here are not in the shipped SQLite build yet. `overlay_fact_rows` returns only slugs the
database does not already contain, so a later gamedata rebuild that folds a fact into
`data/mechanics_facts.json` turns the overlay entry into a no-op.
"""

from __future__ import annotations

import json
from collections.abc import Iterable

SUPPLEMENTAL_FACTS: tuple[dict[str, object], ...] = (
    {
        "slug": "blood_fever_percent_max_life_cb",
        "title": "Blood Fever: Corrupted Blood Gained as % of Target Maximum Life per Second",
        "category": "ailment",
        "tags": [
            "blood fever",
            "corrupted blood",
            "cb",
            "sanguinic corruption",
            "blood ground",
            "percent max life",
            "debuff",
        ],
        "poe1_or_stale_trap": (
            "Treating offensive Corrupted Blood as flat-only (+StoredCB from flat sources), or "
            "assuming Damage over time ticks drain stored Corrupted Blood on a Blood Fever "
            "target."
        ),
        "poe2_live_rule": (
            "Blood Fever is a Debuff that makes the target gain Corrupted Blood equal to 2% of "
            "its maximum Life per second by default (Sanguinic Corruption: Blood Ground applies "
            "Blood Fever). Stored Corrupted Blood therefore scales with the TARGET's maximum "
            "Life, up to the 50% of maximum Life Corrupted Blood cap. Blood Fever also prevents "
            "Damage over time from removing Corrupted Blood, the exception to the "
            "corrupted_blood_1_0_stored_life_loss_doubler DoT-tick drain: DoT keeps the pool "
            "banked, and the next Life loss from a Hit removes up to that much Corrupted Blood "
            "to double the Hit's Life loss."
        ),
        "formula_expr": (
            "StoredCB(t) = min(0.50 * MaxLife, 0.02 * c * MaxLife * t); "
            "bonus = min(HitLifeLoss, StoredCB)"
        ),
        "source_ref": (
            "poe2.sqlite keywords BloodFever (client 1.0.0.2); passive_nodes 55958 Sanguinic "
            "Corruption"
        ),
        "patch_verified": "1.0.0",
        "changed_in_patch": "1.0.0",
        "prior_rule_0_5": None,
        "pob2_calc_status": "unmodeled",
        "preliminary": False,
    },
)


def _row(fact: dict[str, object]) -> dict[str, object]:
    row = {k: v for k, v in fact.items() if k != "tags"}
    row["tags_json"] = json.dumps(fact["tags"], ensure_ascii=False)
    return row


def overlay_fact_rows(existing_slugs: Iterable[str]) -> list[dict[str, object]]:
    """`mechanics_facts`-shaped rows for supplemental facts missing from the database."""
    have = set(existing_slugs)
    return [_row(f) for f in SUPPLEMENTAL_FACTS if f["slug"] not in have]


def overlay_fact(slug: str) -> dict[str, object] | None:
    return next((_row(f) for f in SUPPLEMENTAL_FACTS if f["slug"] == slug), None)
