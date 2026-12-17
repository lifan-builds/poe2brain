# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Endgame bases grouped by their actual crafting pools in the 1.0 client."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass

from poe2brain.config import get_gamedata_db_path
from poe2brain.filters.grammar import FilterGamedataIndex

_FAMILIES = {
    "str": "护甲",
    "dex": "闪避",
    "int": "能盾",
    "str_dex": "护甲与闪避",
    "str_int": "护甲与能盾",
    "dex_int": "闪避与能盾",
}
_ARMOUR = {"Body_Armours": "胸甲", "Helmets": "头盔", "Gloves": "手套", "Boots": "鞋子"}
_OFFHANDS = {
    "Shields_str": "塔盾 · 护甲",
    "Shields_str_dex": "轻盾 · 护甲与闪避",
    "Shields_str_int": "纹章盾 · 护甲与能盾",
    "Bucklers": "小圆盾 · 闪避",
    "Foci": "法器 · 能盾",
}
_MARTIAL = {
    "Crossbows": "弩 · 弩箭与榴弹",
    "Bows": "弓",
    "Quarterstaves": "长杖",
    "Spears": "长矛",
    "One_Hand_Maces": "单手锤",
    "Two_Hand_Maces": "双手锤",
    "One_Hand_Swords": "单手剑",
    "Two_Hand_Swords": "双手剑",
    "Daggers": "匕首",
    "Traps": "陷阱",
    "Talismans": "变形护符",
}
# Skill-granting bases retain their skill at high ilvl even with a low drop level.
# The game tables also contain unused skill variants and unique-only items.
_SKILL_BASES = {
    "Wands": {
        "Withered Wand",
        "Bone Wand",
        "Attuned Wand",
        "Siphoning Wand",
        "Volatile Wand",
        "Galvanic Wand",
        "Acrid Wand",
        "Frigid Wand",
        "Searing Wand",
        "Dueling Wand",
    },
    "Staves": {
        "Ashen Staff",
        "Gelid Staff",
        "Voltaic Staff",
        "Druidic Staff",
        "Pyrophyte Staff",
        "Chiming Staff",
        "Rending Staff",
        "Reaping Staff",
        "Roaring Staff",
        "Paralysing Staff",
        "Sanctified Staff",
    },
    "Sceptres": {
        "Rattling Sceptre",
        "Stoic Sceptre",
        "Omen Sceptre",
        "Shrine Sceptre",
        "Clasped Sceptre",
        "Wrath Sceptre",
        "Chronal Sceptre",
    },
}

# Choose a useful T1 target per pool. Other T1 affixes can unlock at different levels.
_POOLS = {
    **{
        f"{slot}_{family}": (
            f"{label} · {defence}",
            "MovementVelocity" if slot == "Boots" else "ChaosResistance",
        )
        for slot, label in _ARMOUR.items()
        for family, defence in _FAMILIES.items()
    },
    "Body_Armours_str_dex_int": ("胸甲 · 三防特殊底材", "ChaosResistance"),
    **{slug: (label, "ChaosResistance") for slug, label in _OFFHANDS.items()},
    "Quivers": ("箭袋 · 全部固定词缀", "AdditionalArrowChanceCanExceed100%"),
    **{
        slug: (label, "GrenadeProjectiles" if slug == "Crossbows" else "LocalColdDamage")
        for slug, label in _MARTIAL.items()
    },
    "Wands": ("魔杖", "IncreasedCastSpeed"),
    "Staves": ("法杖", "IncreasedCastSpeed"),
    "Sceptres": ("权杖", "MinionLife"),
    "Rings": ("戒指", "ChaosResistance"),
    "Amulets": ("项链", "AllResistances"),
    "Belts": ("腰带", "ChaosResistance"),
}


@dataclass(frozen=True, slots=True)
class CraftGroup:
    slug: str
    label: str
    mod_type: str
    item_level: int
    bases: tuple[str, ...]


def _selected(slug: str, name: str, item_id: str, drop_level: int, implicit: bool) -> bool:
    if slug in _MARTIAL:
        # Greatsword is a level 73 reach base outside the Endgame ID series.
        return (item_id.endswith("Endgame") and drop_level >= 67) or name == "Greatsword"
    if slug in _SKILL_BASES:
        return name in _SKILL_BASES[slug]
    if slug == "Quivers":
        return implicit
    if slug in {"Rings", "Amulets", "Belts"}:
        # Regular implicits and Breach rings. Skip generic, event and legacy variants.
        if name in {"Breach Ring", "Refined Breach Ring", "Two-Stone Ring"}:
            return True
        return item_id.removeprefix("Four" + slug[:-1]).isdigit() and name != "Abyssal Signet"
    if slug == "Body_Armours_str_dex_int":
        return name in {"Sacrificial Regalia", "Grasping Mail"}
    if slug.startswith("Body_Armours_"):
        # A low drop level can mean the highest raw defence (e.g. Vile Robe).
        return drop_level >= 65 and (
            implicit
            or name
            in {
                "Abyssal Cuirass",
                "Slipstrike Vest",
                "Vile Robe",
                "Death Mail",
                "Zenith Vestments",
                "Assassin Garb",
            }
        )
    # Top two defence steps, tied maxima and high-ilvl alternatives seen on the ladder.
    return (item_id.endswith("Endgame") and drop_level >= 75) or name in {
        "War Wraps",
        "Faithful Leggings",
        "Apostle Leggings",
        "Guardian Greathelm",
        "Grim Gloves",
        "Ornate Greaves",
    }


def crafting_groups(index: FilterGamedataIndex) -> list[CraftGroup]:
    """Resolve item names and independent affix level gates from the bundled SQLite data."""
    names: dict[str, set[str]] = defaultdict(set)
    live = index.live_poe2_basetypes - index.dormant_or_removed_basetypes
    with closing(sqlite3.connect(f"file:{get_gamedata_db_path()}?mode=ro", uri=True)) as db:
        # Probe the (base_group_slug, mod_type) index for the target affixes only.
        targets = [(slug, mod) for slug, (_, mod) in _POOLS.items()]
        values = ",".join("(?, ?)" for _ in targets)
        levels = {
            (slug, mod): level
            for slug, mod, level in db.execute(
                f"WITH targets(slug, mod) AS (VALUES {values}) "
                "SELECT slug, mod, max(required_level) FROM targets JOIN mod_tiers "
                "ON base_group_slug=slug AND mod_type=mod "
                "WHERE source_pool='normal' AND display_tier=1 AND weight>0 GROUP BY slug, mod",
                [value for pair in targets for value in pair],
            )
        }
        for slug, name, path, level, implicit in db.execute(
            "SELECT poe2db_slug, name, id, drop_level, implicits_json != '[]' FROM base_items "
            "WHERE is_live_poe2=1 AND drop_level>0 AND max_prefixes>0 AND max_suffixes>0 "
            "AND id NOT LIKE '%Unique%' AND id NOT LIKE '%Verisium%'"
        ):
            if (
                slug in _POOLS
                and name in live
                and _selected(slug, name, path.rsplit("/", 1)[-1], level, implicit)
            ):
                names[slug].add(name)
    return [
        CraftGroup(slug, label, mod, levels[slug, mod], tuple(sorted(names[slug])))
        for slug, (label, mod) in _POOLS.items()
        if names[slug]
    ]
