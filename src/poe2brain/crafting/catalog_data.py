# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Shared SQLite crafting data for the stdlib CLI and the full mod catalog."""

from __future__ import annotations

import json
import re
from functools import lru_cache

_CLASS_ALIAS_TO_EXACT_SLUG: dict[str, str] = {
    "tower shield": "Shields_str",
    "tower shields": "Shields_str",
    "crest shield": "Shields_str_int",
    "crest shields": "Shields_str_int",
    "targe": "Shields_str_dex",
    "targes": "Shields_str_dex",
    "round shield": "Shields_str_dex",
    "round shields": "Shields_str_dex",
    "buckler": "Bucklers",
    "bucklers": "Bucklers",
    "focus": "Foci",
    "foci": "Foci",
    "belt": "Belts",
    "belts": "Belts",
    "ring": "Rings",
    "rings": "Rings",
    "amulet": "Amulets",
    "amulets": "Amulets",
    "wand": "Wands",
    "wands": "Wands",
    "sceptre": "Sceptres",
    "sceptres": "Sceptres",
    "staff": "Staves",
    "staves": "Staves",
    "quarterstaff": "Quarterstaves",
    "quarterstaves": "Quarterstaves",
    "warstaff": "Quarterstaves",
    "warstaves": "Quarterstaves",
    "bow": "Bows",
    "bows": "Bows",
    "crossbow": "Crossbows",
    "crossbows": "Crossbows",
    "quiver": "Quivers",
    "quivers": "Quivers",
    "one hand mace": "One_Hand_Maces",
    "one hand maces": "One_Hand_Maces",
    "two hand mace": "Two_Hand_Maces",
    "two hand maces": "Two_Hand_Maces",
    "one hand sword": "One_Hand_Swords",
    "one hand swords": "One_Hand_Swords",
    "two hand sword": "Two_Hand_Swords",
    "two hand swords": "Two_Hand_Swords",
    "one hand axe": "One_Hand_Axes",
    "one hand axes": "One_Hand_Axes",
    "two hand axe": "Two_Hand_Axes",
    "two hand axes": "Two_Hand_Axes",
    "spear": "Spears",
    "spears": "Spears",
    "flail": "Flails",
    "flails": "Flails",
    "dagger": "Daggers",
    "daggers": "Daggers",
    "claw": "Claws",
    "claws": "Claws",
    "talisman": "Talismans",
    "talismans": "Talismans",
    "trap": "Traps",
    "traps": "Traps",
    "traptool": "Traps",
}


def _norm_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")


# The same tag lists and spawn rules recur across tiers and base classes.
@lru_cache(maxsize=2048)
def string_tuple(raw: str) -> tuple[str, ...]:
    return tuple(json.loads(raw))


@lru_cache(maxsize=512)
def spawn_weights(raw: str) -> tuple[tuple[str, int], ...]:
    return tuple(
        (str(item["tag"]), int(item["weight"]))
        for item in json.loads(raw)
        if isinstance(item, dict)
    )
