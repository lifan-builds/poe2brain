# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Functional properties of the selected game data, shared by trade, crafting and filters."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Any

from poe2brain.config import get_gamedata_db_path
from poe2brain.knowledge.crafting_bases import CraftGroup, crafting_groups
from poe2brain.knowledge.db import GamedataDB
from poe2brain.models.items import ModDomain, ParsedItem
from poe2brain.trade.ee2_bundle import get_default_bundle

DEFENCES = ("armour", "evasion", "energy_shield")


def resistance_elements(ref: str) -> tuple[str, ...]:
    """Elements counted by a resistance roll, excluding maximum resistance and penetration."""
    if ref == "#% to all Elemental Resistances":
        return ("Fire", "Cold", "Lightning")
    if re.fullmatch(
        r"#% to (?:Fire|Cold|Lightning|Chaos)"
        r"(?: and (?:Fire|Cold|Lightning|Chaos))? Resistances?",
        ref,
    ):
        return tuple(ref.removeprefix("#% to ").rsplit(" ", 1)[0].split(" and "))
    return ()


@dataclass(frozen=True, slots=True)
class BaseSemantics:
    id: str
    name: str
    item_class: str
    slug: str | None
    properties: Mapping[str, Any]
    implicits: tuple[str, ...]
    live: bool
    drop_level: int
    craftable: bool

    @property
    def defences(self) -> frozenset[str]:
        return frozenset(k for k in DEFENCES if self.properties.get(k))

    @property
    def family(self) -> str:
        if self.item_class == "Crossbow":
            if any(line in _crossbow_stats()[0] for line in self.implicits):
                return "crossbow.grenade_only"
            return "crossbow.bolt"
        if self.item_class not in {"Buckler", "Focus", "Quiver"} and self.defences:
            if len(self.defences) == 3:
                return "tri_defence"
            return "_".join(
                k.replace("energy_shield", "es") for k in DEFENCES if k in self.defences
            )
        return self.item_class.lower().replace(" ", "_")


@dataclass(frozen=True, slots=True)
class GemSemantics:
    name: str
    kind: str
    tags: frozenset[str]
    description: str

    @property
    def category(self) -> str:
        if self.kind.endswith("support"):
            return "Support Gem"
        if self.kind == "spirit" or (self.kind == "meta" and "persistent" in self.tags):
            return "Spirit Gem"
        return "Skill Gem"


_TRANSFORM = re.compile(
    r"transforms all (.+?) modifiers(?: on the item)? (?:in)?to equivalent (\w+) modifiers", re.I
)
_FLAT = re.compile(r"Adds (\d+) to (\d+) (\w+) Damage(.*)", re.I)
_EXTRA = re.compile(r"Gain (\d+)% of (?:\w+ )?Damage as Extra (\w+) Damage", re.I)
_RESIST = re.compile(r"([+-]\d+)% to (.+?) Resistances?\b(.*)", re.I)


@dataclass(frozen=True, slots=True)
class AugmentEffect:
    slot: str
    text: str
    kind: str
    scope: str | None
    target: str | None = None
    sources: tuple[str, ...] = ()
    values: tuple[int, ...] = ()
    bonded: bool = False
    qualifier: str | None = None

    def transform(self, text: str) -> str:
        if not self.sources or not self.target:
            return text
        return re.sub(
            r"\b(?:" + "|".join(map(re.escape, self.sources)) + r")\b",
            self.target,
            text,
            flags=re.I,
        )


def _effect(slot: str, text: str, bonded: bool) -> AugmentEffect:
    if m := _TRANSFORM.search(text):
        sources = tuple(re.split(r", | and ", m[1]))
        return AugmentEffect(slot, text, "transform", "local", m[2], sources, bonded=bonded)
    if m := _FLAT.fullmatch(text):
        return AugmentEffect(
            slot,
            text,
            "flat_damage",
            "global" if m[4] else "local",
            m[3],
            values=(int(m[1]), int(m[2])),
            bonded=bonded,
            qualifier=m[4].strip() or None,
        )
    if m := _RESIST.fullmatch(text):
        return AugmentEffect(
            slot,
            text,
            "resistance",
            "global",
            m[2],
            values=(int(m[1]),),
            bonded=bonded,
            qualifier=m[3].strip() or None,
        )
    if m := _EXTRA.fullmatch(text):
        return AugmentEffect(
            slot, text, "extra_damage", "global", m[2], values=(int(m[1]),), bonded=bonded
        )
    return AugmentEffect(slot, text, "other", None, bonded=bonded)


@dataclass(frozen=True, slots=True)
class AugmentEntry:
    name: str
    augment_type: str
    required_level: int
    limit_count: int | None
    slot_effects: Mapping[str, Sequence[str]]
    bonded_effects: Mapping[str, Sequence[str]] = field(default_factory=dict)

    @property
    def effects(self) -> tuple[AugmentEffect, ...]:
        return tuple(
            _effect(slot, line, bonded)
            for bonded, table in ((False, self.slot_effects), (True, self.bonded_effects))
            for slot, lines in table.items()
            for line in lines
        )


class GameSemantics:
    """Load independent catalogs on demand. No database handle survives a load."""

    def __init__(self, path: Path):
        self.path = path

    @cached_property
    def crafting_groups(self) -> tuple[CraftGroup, ...]:
        return crafting_groups(self.path, self.bases.values())

    @cached_property
    def bases(self) -> dict[str, BaseSemantics]:
        with GamedataDB(self.path, auto_sync=False) as db:
            rows = db.query_all(
                "SELECT id,name,item_class,poe2db_slug,properties_json,implicits_json,is_live_poe2,"
                "drop_level,max_prefixes>0 AND max_suffixes>0 AS craftable "
                "FROM base_items ORDER BY is_live_poe2 DESC"
            )
        return {
            r["id"]: BaseSemantics(
                r["id"],
                r["name"],
                r["item_class"],
                r["poe2db_slug"],
                json.loads(r["properties_json"]),
                tuple(json.loads(r["implicits_json"])),
                bool(r["is_live_poe2"]),
                r["drop_level"],
                bool(r["craftable"]),
            )
            for r in rows
        }

    @cached_property
    def _by_name(self) -> dict[str, BaseSemantics]:
        result = {}
        for base in self.bases.values():
            result.setdefault(base.name.casefold(), base)
        return result

    def base(self, name: str) -> BaseSemantics | None:
        return self._by_name.get(name.casefold())

    @cached_property
    def gems(self) -> dict[str, GemSemantics]:
        with GamedataDB(self.path, auto_sync=False) as db:
            rows = db.query_all(
                "SELECT id,name,gem_kind,tags_json,description FROM gems WHERE is_live_poe2=1 "
                "ORDER BY uncut_gem_tier IS NULL"
            )
        result = {}
        for r in rows:
            gem = GemSemantics(
                r["name"],
                r["gem_kind"],
                frozenset(json.loads(r["tags_json"])),
                r["description"] or "",
            )
            result.setdefault(gem.name.casefold(), gem)
            result[r["id"]] = gem
        return result

    def gem(self, name: str) -> GemSemantics | None:
        return self.gems.get(name) or self.gems.get(name.casefold())

    @cached_property
    def gem_levels(self) -> dict[int, int]:
        # Use the modal progression among actual gems. Granted and monster skills
        # can share the display name but have constant or unrelated requirements.
        counts = defaultdict(Counter)
        with GamedataDB(self.path, auto_sync=False) as db:
            for row in db.query_all(
                "SELECT s.level_scaling_json FROM skill_mechanics s "
                "JOIN gem_granted_effects e USING(skill_id) JOIN gems g ON g.id=e.gem_id "
                "WHERE g.is_live_poe2=1 AND e.is_support_gem=0 AND g.uncut_gem_tier IS NOT NULL"
            ):
                for lv in json.loads(row["level_scaling_json"]):
                    if lv.get("required_level") and lv["gem_level"] <= 20:
                        counts[lv["gem_level"]][lv["required_level"]] += 1
        return {reqs.most_common(1)[0][0]: level for level, reqs in counts.items()}

    @cached_property
    def augments(self) -> dict[str, AugmentEntry]:
        with GamedataDB(self.path, auto_sync=False) as db:
            rows = db.query_all(
                "SELECT name,augment_type,required_level,limit_count,slot_effects_json,"
                "bonded_effects_json FROM augments WHERE is_live_poe2=1 AND name NOT LIKE '[DNT%' "
                "ORDER BY name"
            )
        return {
            r["name"]: AugmentEntry(
                r["name"],
                r["augment_type"],
                r["required_level"],
                r["limit_count"],
                json.loads(r["slot_effects_json"]),
                json.loads(r["bonded_effects_json"]),
            )
            for r in rows
        }

    @cached_property
    def weapon_transforms(self) -> dict[str, tuple[str, AugmentEffect]]:
        return {
            effect.target.casefold(): (name, effect)
            for name, entry in self.augments.items()
            for effect in entry.effects
            if effect.slot == "Weapon"
            and effect.kind == "transform"
            and effect.target
            and not effect.bonded
        }


@lru_cache(maxsize=3)
def _catalog(path: Path, mtime: int) -> GameSemantics:
    return GameSemantics(path)


def game_semantics(path: Path | None = None) -> GameSemantics:
    db = path or get_gamedata_db_path()
    if not db.is_file():
        GamedataDB(db).ensure_db()
    return _catalog(db, db.stat().st_mtime_ns)


def natural_gem_level(required_level: int | None, name: str | None = None) -> int | None:
    if not required_level:
        return None
    catalog = game_semantics()
    if name and (gem := catalog.gem(name)) and gem.category == "Support Gem":
        return None
    return catalog.gem_levels.get(required_level)


@lru_cache(maxsize=2)
def _crossbow_stats(*, blocking_only: bool = False) -> tuple[set[str], set[str], set[str]]:
    """Bridge client implicit descriptions and Trade2 hashes via the stat definitions."""
    blocking, refs, hashes = set(), set(), set()
    for stat in get_default_bundle().stats:
        stat_id = stat.get("id", "")
        ids = (stat.get("trade", {}).get("ids") or {}).get("implicit", ())
        if not ids or "grenade" not in stat_id.split("_"):
            continue
        if "no_ammo_skills" in stat_id:
            blocking.add(stat["ref"])
        elif blocking_only:
            continue
        refs.add(stat["ref"])
        hashes.update(i.rsplit("_", 1)[-1] for i in ids)
    return blocking, refs, hashes


def excludes_bolts(
    base: BaseSemantics | None,
    item: ParsedItem,
    raw: Mapping[str, Any] | None = None,
    *,
    prefer_bolts: bool = False,
    blocking_only: bool = False,
) -> bool:
    """A grenade bonus specialises a base but does not prevent it loading ammunition.

    Bolt shopping avoids those bases. Reload crafts exclude blocked bases and
    listings with a reported grenade implicit, even when only its hash is present.
    """
    if base and base.family == "crossbow.grenade_only":
        return True
    blocked, refs, hashes = _crossbow_stats(blocking_only=blocking_only)
    if prefer_bolts and base and refs.intersection(base.implicits):
        return True
    reported = ((raw or {}).get("extended") or {}).get("hashes") or {}
    if any(
        str(row[0]).rsplit("_", 1)[-1] in hashes for row in reported.get("implicit") or () if row
    ):
        return True
    for mod in item.mods:
        if any(mod.raw_text.casefold() == line.casefold() for line in blocked):
            return True
        if mod.domain == ModDomain.IMPLICIT and (
            any(t.rsplit("_", 1)[-1] in hashes for t in mod.trade_stat_ids)
            or re.sub(r"\d+", "#", mod.raw_text) in refs
        ):
            return True
    return False
