# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Endgame bases grouped by their actual crafting pools in the 1.0 client."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from poe2brain.knowledge.db import GamedataDB
from poe2brain.trade.ee2_bundle import get_default_bundle

if TYPE_CHECKING:
    from poe2brain.knowledge.semantics import BaseSemantics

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
    **{slug: (label, "LocalColdDamage") for slug, label in _MARTIAL.items()},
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


def _selected(base: BaseSemantics, peaks: dict[str, int]) -> bool:
    slug = base.slug
    if slug in _MARTIAL:
        return base.drop_level >= 67
    if slug in {"Wands", "Staves", "Sceptres", "Quivers"}:
        return bool(base.implicits)
    if slug in {"Rings", "Amulets", "Belts"}:
        # The standard series includes lettered variants. Breach bases roll extra quality.
        suffix = base.id.rsplit("/", 1)[-1].removeprefix("Four" + slug[:-1])
        return (
            (suffix[:1].isdigit() and bool(base.implicits))
            or any("to Maximum Quality" in line for line in base.implicits)
        )
    if any(base.properties[k] == peaks[k] for k in base.defences):
        return True
    if slug.startswith("Body_Armours_"):
        return base.drop_level >= 65 and bool(base.implicits)
    return base.drop_level >= 75


def crafting_groups(path: Path, bases: Iterable[BaseSemantics]) -> tuple[CraftGroup, ...]:
    """Resolve item names and independent affix level gates from the bundled SQLite data."""
    names: dict[str, set[str]] = defaultdict(set)
    with GamedataDB(path, auto_sync=False) as db:
        # Probe the (base_group_slug, mod_type) index for the target affixes only.
        targets = [(slug, mod) for slug, (_, mod) in _POOLS.items()]
        values = ",".join("(?, ?)" for _ in targets)
        levels = {
            (slug, mod): level
            for slug, mod, level in db.query_all(
                f"WITH targets(slug, mod) AS (VALUES {values}) "
                "SELECT slug, mod, max(required_level) FROM targets JOIN mod_tiers "
                "ON base_group_slug=slug AND mod_type=mod "
                "WHERE source_pool='normal' AND display_tier=1 AND weight>0 GROUP BY slug, mod",
                [value for pair in targets for value in pair],
            )
        }
    craftable = {
        row["name"]
        for row in get_default_bundle().items
        if row["namespace"] == "ITEM" and row.get("craftable")
    }
    candidates = defaultdict(list)
    for base in bases:
        if not base.live or not base.craftable or not base.drop_level or base.slug not in _POOLS:
            continue
        if base.name not in craftable or "Unique" in base.id or "Verisium" in base.id:
            continue
        candidates[base.slug].append(base)
    for slug, pool in candidates.items():
        peaks = defaultdict(int)
        for base in pool:
            for key in base.defences:
                peaks[key] = max(peaks[key], base.properties[key])
        names[slug].update(base.name for base in pool if _selected(base, peaks))
    return tuple(
        CraftGroup(slug, label, mod, levels[slug, mod], tuple(sorted(names[slug])))
        for slug, (label, mod) in _POOLS.items()
        if names[slug] and (slug, mod) in levels
    )
