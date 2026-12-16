# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Official Trade2 options and ordered per-piece bonuses for Pale Sovereign's Demand."""

from __future__ import annotations

import json
import re
from functools import cache
from typing import TypedDict

SOVEREIGN = "Pale Sovereign's Demand"


class Affinity(TypedDict):
    slug: str
    tier: str
    tag: str
    required_count: int
    name_en: str
    name_zh: str
    name_tw: str | None
    effect_text: str
    trade_stat_id: str


@cache
def affinity_catalog() -> dict[str, Affinity]:
    from poe2brain.config import BUNDLED_DATA_DIR

    path = BUNDLED_DATA_DIR / "overlays" / "affinity_catalog_1_0.json"
    rows = json.loads(path.read_text(encoding="utf-8"))["affinities"]
    return {row["name_en"].casefold(): row for row in rows}


_GRANT = re.compile(r"^(?:Grants\s+|获得|獲得|賦予|赋予)\s*(.+ Affinity)$", re.I)


def granted_affinity(line: str) -> Affinity | None:
    # CN and TW Trade2 localize the verb and retain the English option name.
    match = _GRANT.fullmatch(line.strip())
    return affinity_catalog().get(match[1].casefold()) if match else None
