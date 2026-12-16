# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Equipment and skill constraints from snapshot metadata, independent of entity names."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from itertools import combinations

from poe2brain.discovery.snapshot import requirements

_TWO_HAND = {"bow", "crossbow", "staff", "quarterstaff", "talisman", "trap"}
_DUAL = {"sword", "axe", "mace", "claw", "dagger", "flail"}
_MAIN = _TWO_HAND | _DUAL | {"wand", "spear", "main hand", "weapon"}
_OFF = {"quiver", "sceptre", "focus", "shield", "off hand"}
_SINGLE = {"helmet", "body armour", "gloves", "boots", "belt", "amulet", "life flask", "mana flask"}
_ALIASES = {
    "warstaff": "quarterstaff",
    "focii": "focus",
    "buckler": "shield",
    "targe": "shield",
    "crest shield": "shield",
    "tower shield": "shield",
    "body armor": "body armour",
    "scepter": "sceptre",
    "mainhand": "main hand",
    "offhand": "off hand",
}
_HAND = re.compile(r"^(?:one hand(?:ed)?|two hand(?:ed)?|[12]h) ")
_FORM_TYPES = {"Shapeshift", "UsableWhileShapeshifted", "Triggered", "Persistent"}


def _class(value: str) -> str:
    name = _HAND.sub("", value.lower().replace("_", " ").replace("-", " "))
    return _ALIASES.get(name, name)


def _two_handed(value: str) -> bool:
    return _class(value) in _TWO_HAND or value.lower().startswith(("two", "2h"))


@dataclass(frozen=True)
class Equipment:
    kind: str
    two_handed: bool
    compatible: frozenset[str] | None


def _equipment(ent: dict) -> Equipment:
    slot = ent.get("slot") or (ent.get("class_or_slot") or "").partition(":")[0]
    raw = ent.get("weapon_type") or ent.get("item_class") or slot
    kind = _class(raw)
    if kind not in _MAIN | _OFF | _SINGLE | {"ring"} and slot:
        kind = _class(slot)
    compat = ent.get("offhand_compat")
    return Equipment(
        kind,
        ent.get("two_handed", _two_handed(raw) or _two_handed(ent.get("item_class", ""))),
        frozenset(map(_class, compat)) if compat is not None else None,
    )


def _one_set(
    items: list[Equipment], required: set[str], melee: bool, choices: list[set[tuple[str, bool]]]
) -> bool:
    mains = [i for i in items if i.kind in _MAIN]
    offs = [i for i in items if i.kind in _OFF]
    weapons = {i.kind for i in mains} | (required - _OFF)
    offhands = {i.kind for i in offs} | (required & _OFF)
    # A sceptre can occupy the main hand when the other hand holds a shield or focus.
    if not weapons and "sceptre" in offhands and offhands & {"shield", "focus"}:
        offhands.remove("sceptre")
        offs = [i for i in offs if i.kind != "sceptre"]
    if len(weapons) > 1 or len(offhands) > 1 or len(offs) > 1 or len(mains) + len(offs) > 2:
        return False
    weapon = next(iter(weapons), None)
    if choices:
        options = set.intersection(*choices)
        if weapon:
            options = {(k, two) for k, two in options if k == weapon}
        if mains:
            options &= {(weapon, mains[0].two_handed)}
        if not options:
            return False
        if not weapon and offhands:
            if "quiver" in offhands:
                return ("bow", True) in options
            return any(not two for _, two in options)
    if melee and weapon in {"crossbow", "bow", "trap", "wand", "staff"}:
        return False
    if len(mains) == 2:
        return not offhands and weapon in _DUAL and not any(i.two_handed for i in mains)
    if not offhands:
        return True
    off = next(iter(offhands))
    if off == "quiver" and weapon != "bow":
        return False
    if offs and offs[0].compatible is not None and weapon not in offs[0].compatible:
        return False
    if mains and mains[0].compatible is not None:
        return off in mains[0].compatible
    two = mains[0].two_handed if mains else weapon in _TWO_HAND
    return not two or (weapon == "bow" and off == "quiver")


class Legality:
    def __init__(self, snapshot: dict) -> None:
        self.gear: dict[str, Equipment] = {}
        self.weapons: dict[str, set[str]] = {}
        self.choices: dict[str, set[tuple[str, bool]]] = {}
        self.active: set[str] = set()
        self.melee: set[str] = set()
        self.human_only: set[str] = set()
        self.triggers: set[str] = set()
        self.triggered: set[str] = set()
        self.meta: set[str] = set()
        self.ascendancy: dict[str, str] = {}
        self.sets = snapshot.get("constraints", {}).get("weapon_sets", {}).get("count", 2)
        for e in snapshot["entities"]:
            eid = e["eid"]
            if e["kind"] in {"unique", "base_item", "flask_or_charm"}:
                self.gear[eid] = _equipment(e)
            if e["kind"] == "active_skill":
                self.active.add(eid)
            types, tags = e.get("skill_types", []), e.get("tags", [])
            if eid in self.active and "Melee" in types:
                self.melee.add(eid)
            if (
                eid in self.active
                and not _FORM_TYPES.intersection(types)
                and "Talisman" not in e.get("weapon_types", ())
            ):
                self.human_only.add(eid)
            if "Meta" in types or "meta" in tags:
                self.meta.add(eid)
            if "TriggersOtherSkill" in types:
                self.triggers.add(eid)
            if "Triggered" in types and "InbuiltTrigger" not in types:
                self.triggered.add(eid)
            req = e.get("requirements", [])
            if eid in self.active:
                req = [*req, *requirements(types, tags)]
            self.weapons[eid] = {_class(r[7:]) for r in req if r.startswith("weapon:")}
            if eid in self.active and e.get("weapon_type"):
                self.weapons[eid].add(_class(e["weapon_type"]))
            if e.get("weapon_types"):
                # PoB2 calls the martial quarterstaff "Staff" on attack skills.
                self.choices[eid] = {
                    ("quarterstaff" if v == "Staff" else _class(v), _two_handed(v))
                    for v in e["weapon_types"]
                }
            for r in req:
                if r.startswith("ascendancy:"):
                    self.ascendancy[eid] = r

    def allows(self, eids: tuple[str, ...], *, cross_set: bool = False) -> bool:
        swap = cross_set and self.sets >= 2
        if len(self.active.intersection(eids)) >= 3 and not (
            swap
            or self.meta.intersection(eids)
            or any(
                a != b
                for a in self.triggers.intersection(eids)
                for b in self.triggered.intersection(eids)
            )
        ):
            return False
        if len({self.ascendancy[e] for e in eids if e in self.ascendancy}) > 1:
            return False
        items = [self.gear[e] for e in eids if e in self.gear]
        slots = Counter(i.kind for i in items)
        if (
            slots["ring"] > 2
            or slots["sceptre"] > 1
            or any(slots[k] > 1 for k in slots if k in _SINGLE)
        ):
            return False
        if sum(slots[k] for k in slots if k in _MAIN) > 2:
            return False

        def fits(group):
            # A talisman locks the wielder in its associated form.
            if self.human_only.intersection(group) and any(
                "talisman" in self.weapons[e] or e in self.gear and self.gear[e].kind == "talisman"
                for e in group
            ):
                return False
            return _one_set(
                [self.gear[e] for e in group if e in self.gear],
                set().union(*(self.weapons[e] for e in group)),
                bool(self.melee.intersection(group)),
                [self.choices[e] for e in group if e in self.choices],
            )

        if fits(eids):
            return True
        if not swap:
            return False
        # Only an explicit snapshot chain may split hand slots and skill bindings.
        bound = {
            e
            for e in eids
            if self.weapons[e]
            or e in self.choices
            or e in self.melee
            or e in self.human_only
            or e in self.gear
            and self.gear[e].kind in _MAIN | _OFF
        }
        return any(
            fits(first) and fits(bound.difference(first))
            for n in range(1, len(bound) // 2 + 1)
            for first in combinations(sorted(bound), n)
        )
