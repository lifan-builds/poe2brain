# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Perturb entity names to test discovery results for invariance by entity ID."""

from __future__ import annotations

import random
import re
import string

_NO_RENAME_KEYS = frozenset(
    {
        "eid",
        "fid",
        "snapshot_id",
        "schema_version",
        "kind",
        "applies_to_eids",
        "fact_class",
        "stat_ids",
        "skill_types",
    }
)


def rename_snapshot(snapshot: dict, seed: int = 7) -> dict:
    """Replace every entity name (and each whole-word textual reference) with a random token."""
    rnd = random.Random(seed)
    mapping = {
        e["name"]: "X" + "".join(rnd.choices(string.ascii_uppercase, k=7))
        for e in sorted(snapshot["entities"], key=lambda e: e["eid"])
    }
    alts = "|".join(re.escape(n) for n in sorted(mapping, key=len, reverse=True))
    pattern = re.compile(rf"(?<![\w'])(?:{alts})(?![\w'])")

    def walk(node: object, key: str | None = None) -> object:
        if isinstance(node, dict):
            return {k: walk(v, k) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v, key) for v in node]
        if isinstance(node, str) and key not in _NO_RENAME_KEYS:
            return pattern.sub(lambda m: mapping[m.group(0)], node)
        return node

    return walk(snapshot)  # type: ignore[return-value]
