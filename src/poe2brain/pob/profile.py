# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Build constraints inferred from the selected PoB2 loadout and synced stat text."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from pydantic import computed_field

from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.semantics import GemSemantics, game_semantics
from poe2brain.models.common import Poe2Model
from poe2brain.pob.audit_synergies import (
    _allocated_passives,
    _group_on_weapon_set,
    _item_label,
    _item_mod_lines,
    _lookup_combo_skill_metadata,
)
from poe2brain.pob.slots import FLASK_SLOTS, WEAPON_SETS, normalize_slot_name, weapon_set_for_slot

FLASK_CONDITION = re.compile(
    r"\b(?:used (?:a )?|while using (?:a )?|during (?:the )?effect of (?:your |any )?)"
    r"(?:(?:Life|Mana) )?Flask\b|\bduring (?:any )?(?:(?:Life|Mana) )?Flask effect\b"
    r"|\brecovery from your Flasks to also apply\b",
    re.I,
)
HELMET = re.compile(
    r"Immune to (Bleeding|Poison) if Equipped Helmet has higher (Armour|Evasion Rating) than "
    r"(Evasion Rating|Armour)",
    re.I,
)
_ROLL = r"(?:\d+(?:\.\d+)?|\(\d+(?:\.\d+)?-\d+(?:\.\d+)?\))"
THORNS = re.compile(rf"^(?:(?:Adds? )?{_ROLL} to {_ROLL}|Gain) Physical Thorns damage\b", re.I)
# Thorns is a hit, but isn't an attack, spell or skill. Match the subject as well
# as the damage type so "Skills consuming Heat Gain ..." never becomes global.
_GLOBAL_FIRE = re.compile(
    rf"^(?:(?:You )?Gain {_ROLL}% of (?:Physical )?Damage as Extra Fire Damage"
    rf"|{_ROLL}% of (?:Physical )?Damage Converted to Fire Damage)"
    r"(?:$| (?:if|while|against|for every|during|per|Deal no Non-Fire Damage)\b)",
    re.I,
)


def creates_oil_ground(metadata: Mapping[str, Any]) -> bool:
    return any("oil ground adds" in line.lower() for line in metadata.get("const_lines", ()))


def global_fire_gain(line: str) -> bool:
    return bool(_GLOBAL_FIRE.search(line)) or line.lower() == "avatar of fire"


_ELEMENTAL = {"cold", "lightning", "fire"}
_DAMAGE = _ELEMENTAL | {"physical", "chaos"}
_NO_DAMAGE = re.compile(
    r"^(?:you )?deal no (non-)?(physical|cold|lightning|fire|chaos|elemental) damage$",
    re.I | re.M,
)
_ADDED = re.compile(r"\b(?:adds? .+?|as extra) (physical|cold|lightning|fire|chaos) damage\b", re.I)
_CONVERT = re.compile(
    r"(?:converts? [\d.]+% of )?(physical|cold|lightning|fire|chaos) damage "
    r"(?:converted )?to (physical|cold|lightning|fire|chaos) damage",
    re.I,
)


_IGNITE_SOURCE = re.compile(
    r"\b(all|elemental|physical|cold|lightning|chaos) damage (?:from hits |also )?"
    r"(?:contributes? to (?:flammability(?: and|,)? )?ignite|can ignite)\b",
    re.I,
)


def _damage_skill(gem: GemSemantics) -> bool:
    if gem.category == "Skill Gem":
        return True
    return (
        gem.category == "Spirit Gem"
        and bool(gem.tags & {"minion", "spell", "attack"})
        and bool(gem.tags & _DAMAGE)
    )


def added_damage_type(text: str) -> str | None:
    match = _ADDED.search(text)
    return match[1].lower() if match else None


class CombatState(Poe2Model):
    label: str
    active_slots: tuple[str, ...] = ()
    inputs: dict[str, bool]


class DefenceComparison(Poe2Model):
    higher: str
    lower: str


class BuildSemanticProfile(Poe2Model):
    main_skills: tuple[str, ...] = ()
    damage_channels: tuple[str, ...] = ()
    dead_damage_types: tuple[str, ...] = ()
    weapon_mode: str | None = None
    physical_thorns: bool = False
    oil_ground_skills: tuple[str, ...] = ()
    global_fire_sources: tuple[str, ...] = ()
    slot_defences: dict[str, DefenceComparison] = {}
    evasion_to_armour: bool = False
    flask_sources: tuple[str, ...] = ()
    required_flasks: tuple[str, ...] = ()
    surrounded_sources: tuple[str, ...] = ()
    combat_states: tuple[CombatState, ...] = ()

    @computed_field
    @property
    def forbid_global_extra_fire(self) -> bool:
        return self.physical_thorns and bool(self.oil_ground_skills)

    def dead_affix(self, text: str) -> bool:
        return added_damage_type(text) in self.dead_damage_types

    @classmethod
    def from_xml(cls, xml: str) -> BuildSemanticProfile:
        return cls.from_summary(_xml_summary(ET.fromstring(xml)))

    @classmethod
    def from_summary(cls, summary: Mapping[str, Any]) -> BuildSemanticProfile:
        catalog = game_semantics()
        tree = summary.get("tree") or {}
        skills = summary.get("skills") or {}
        raw = summary.get("rawStats") or summary.get("raw_pob_stats") or {}
        ws = int(summary.get("weaponSet") or raw.get("CalculatedWeaponSet") or 1)
        main = skills.get("mainSocketGroup") or 1
        flask, surrounded, global_fire = set(), set(), set()
        flask_types = set()
        flask_slots = {item.get("slot") for item in summary.get("items") or ()} & set(FLASK_SLOTS)

        def record_flask(name: str, text: str) -> None:
            for match in FLASK_CONDITION.finditer(text):
                flask.add(name)
                if specific := re.search(r"(Life|Mana) Flask", match[0], re.I):
                    flask_types.add(specific[1].title())
            if "life recovery from flasks is instant" in text.lower():
                flask.add(name)
                flask_types.add("Life")

        modifiers = []
        slots = {}
        helmet = {}
        for nid, (name, lines) in _allocated_passives(tree).items():
            if any(nid in (tree.get(f"weaponSet{i}NodeIds") or ()) for i in WEAPON_SETS if i != ws):
                continue
            modifiers.extend((name, line) for line in lines)
        for item in summary.get("items") or ():
            slot = item.get("slot") or ""
            if weapon_set_for_slot(slot) not in (None, ws):
                continue
            if slot.startswith("Jewel ") and "allocatedJewelSocketIds" in tree:
                if int(slot.split()[-1]) not in tree["allocatedJewelSocketIds"]:
                    continue
            if slot == "Helmet":
                base = catalog.base(item.get("baseName") or "")
                for key in ("armour", "evasion"):
                    if item.get(key) is not None:
                        helmet[key] = item[key]
                    elif base and len(base.defences) == 1:
                        helmet[key] = base.properties.get(key, 0)
            modifiers.extend((_item_label(item) or slot, line) for line in _item_mod_lines(item))
        groups = []
        for i, group in enumerate(skills.get("socketGroups") or (), 1):
            if not group.get("enabled", True) or not _group_on_weapon_set(group, ws):
                continue
            gems = []
            for row in group.get("gems") or ():
                if not row.get("enabled", True):
                    continue
                gem = catalog.gem(row.get("name") or row.get("nameSpec") or row.get("gemId") or "")
                if not gem:
                    continue
                record_flask(gem.name, gem.description)
                gems.append(gem)
            if gems:
                groups.append((i == main or group.get("includeInFullDPS"), gems))

        # A build can point mainSocketGroup at an aura. Prefer selected damage
        # groups, falling back to active attacks/spells when only utility is selected.
        damaging = [(primary, g) for primary, g in groups if any(map(_damage_skill, g))]
        selected = [g for primary, g in damaging if primary] or [g for _, g in damaging]
        active = [gem for group in selected for gem in group if _damage_skill(gem)]
        tags = {tag for gem in active for tag in gem.tags}
        names = tuple(g.name for g in active)
        enabled = [gem.name for _, group in groups for gem in group if _damage_skill(gem)]
        metadata = _lookup_combo_skill_metadata(
            str(catalog.path.resolve()), catalog.path.stat().st_mtime_ns, enabled
        )
        channels = set()
        conversions = []
        # Tags describe inherent damage. A hit can also scale untagged flat or extra
        # damage unless every selected group has a restriction against that type.
        dead = _DAMAGE.copy() if selected else set()
        for group in selected:
            skills_in_group = [gem for gem in group if _damage_skill(gem)]
            group_tags = {tag for gem in skills_in_group for tag in gem.tags}
            local = group_tags & _DAMAGE
            supports = [gem for gem in group if gem.category == "Support Gem"]
            # A damage restriction only applies to the linked skill.
            exclusive = next(
                (
                    gem
                    for gem in supports
                    if "at the expense of all other damage types" in gem.description.lower()
                ),
                None,
            )
            if exclusive:
                channels.update(exclusive.tags & _DAMAGE)
                dead.difference_update(exclusive.tags)
                continue
            if "attack" in group_tags:
                local.add("physical")
            for gem in supports:
                desc = gem.description.lower()
                if "gain " in desc or "extra " in desc or "add " in desc:
                    local.update(gem.tags & _DAMAGE)
            channels.update(local)
            mechanics = [metadata.get(gem.name.lower(), {}) for gem in skills_in_group]
            if local and all(
                "DamageOverTime" in m.get("types", ()) and "Hit" not in m["types"]
                for m in mechanics
            ):
                dead.difference_update(local)
            else:
                dead.clear()
            for info in mechanics:
                for line in info.get("const_lines", ()):
                    conversions.extend(_CONVERT.findall(line))

        ignite_sources = set()
        thorns = iron = False
        for name, text in modifiers:
            clean = re.sub(r"\{[^}]*\}", "", text).strip()
            line = " ".join(clean.split())
            record_flask(name, line)
            if "surrounded" in line.lower():
                surrounded.add(name)
            if THORNS.search(line):
                thorns = True
            if global_fire_gain(line):
                global_fire.add(name)
            if "converts all evasion rating to armour" in line.lower():
                iron = True
            if (match := HELMET.fullmatch(line)) and len(helmet) == 2:
                higher, lower = (stat.split()[0].lower() for stat in match.groups()[1:])
                if helmet[higher] > helmet[lower]:
                    slots["Helmet"] = DefenceComparison(higher=higher, lower=lower)
            conversions.extend(_CONVERT.findall(line))
            if match := _IGNITE_SOURCE.search(line):
                source = match[1].lower()
                if source == "all":
                    ignite_sources.update(_DAMAGE)
                elif source == "elemental":
                    ignite_sources.update(("cold", "fire", "lightning"))
                else:
                    ignite_sources.add(source)
            for inverse, kind in _NO_DAMAGE.findall(clean):
                types = _ELEMENTAL if kind.lower() == "elemental" else {kind.lower()}
                dead.update(_DAMAGE - types if inverse else types)
            if "of damage converted to fire damage" in line.lower():
                conversions.extend((source, "fire") for source in _DAMAGE)
        if "fire" in channels:
            channels.update(ignite_sources)
        # Conversion happens before a restriction on the final damage type.
        # A Lightning hit can still feed Fire even when non-Fire damage is forbidden.
        conversions = {(src.lower(), dst.lower()) for src, dst in conversions}
        channels.update({dst for src, dst in conversions if src in channels})
        channels.difference_update(dead)
        channels.update({src for src, dst in conversions if dst in channels})
        dead.difference_update({src for src, dst in conversions if dst not in dead})

        required_flasks = tuple(sorted(flask_types))
        states = []
        if flask or surrounded:
            if flask and not flask_types and len(flask_slots) == 1:
                flask_types.update(
                    kind
                    for kind in ("Life", "Mana")
                    if normalize_slot_name(kind + " Flask") in flask_slots
                )
            active_slots = tuple(
                sorted(normalize_slot_name(kind + " Flask") for kind in flask_types)
            )
            for nearby in (False, True) if surrounded else (None,):
                inputs = {f"conditionUsing{kind}Flask": True for kind in flask_types}
                if flask and not inputs:
                    inputs["conditionUsingFlask"] = True
                label = (" and ".join(sorted(flask_types)) + " Flask active").strip()
                if nearby is not None:
                    inputs["conditionSurrounded"] = nearby
                    label = "Surrounded ON" if nearby else "Surrounded OFF"
                states.append(CombatState(label=label, active_slots=active_slots, inputs=inputs))
        return cls(
            main_skills=names,
            damage_channels=tuple(sorted(channels)),
            dead_damage_types=tuple(sorted(dead)),
            weapon_mode="bolts"
            if "ammunition" in tags
            else "grenades"
            if "grenade" in tags
            else None,
            physical_thorns=thorns,
            oil_ground_skills=tuple(
                name for name in enabled if creates_oil_ground(metadata.get(name.lower(), {}))
            ),
            global_fire_sources=tuple(sorted(global_fire)),
            slot_defences=slots,
            evasion_to_armour=iron,
            flask_sources=tuple(sorted(flask)),
            required_flasks=required_flasks,
            surrounded_sources=tuple(sorted(surrounded)),
            combat_states=tuple(states),
        )


def _active(root: ET.Element, section: str, child: str) -> ET.Element:
    parent = root.find(section)
    if parent is None:
        return ET.Element(section)
    sets = parent.findall(child)
    if not sets:
        return parent
    selected = parent.get("active" + child, "1")
    return next((s for i, s in enumerate(sets, 1) if s.get("id", str(i)) == selected), sets[0])


def _xml_summary(root: ET.Element, target_slot: str | None = None) -> dict[str, Any]:
    """Project the selected sets into the same shape as the session inspector."""
    gear = _active(root, "Items", "ItemSet")
    items = {item.get("id"): item for item in root.findall("Items/Item")}
    parent = root.find("Items")
    attrs = (parent.attrib if parent is not None else {}) | gear.attrib
    ws = weapon_set_for_slot(target_slot or "") or int(
        attrs.get("weaponSet") or (2 if attrs.get("useSecondWeaponSet") == "true" else 1)
    )
    equipped = []
    for slot in gear.findall("Slot"):
        item = items.get(slot.get("itemId"))
        if item is None:
            continue
        lines = [line.strip() for line in (item.text or "").splitlines() if line.strip()]
        unique = bool(lines and lines[0].upper() == "RARITY: UNIQUE")
        name = lines[1] if len(lines) > 1 else item.get("name", "")
        variant = next(
            (line.split(":")[-1].strip() for line in lines if line.startswith("Selected Variant:")),
            None,
        )
        mods = []
        for line in lines:
            if "{disabled}" in line.lower():
                continue
            if choices := re.search(r"\{variant:([\d,]+)\}", line):
                if variant not in choices[1].split(","):
                    continue
            mods.append(line)
        # Minimal imports may include only a unique's identity and base.
        if unique and len(lines) <= 3:
            with GamedataDB(auto_sync=False) as db:
                row = db.query_one(
                    "SELECT explicits_json FROM uniques WHERE name=? AND is_live_poe2=1", (name,)
                )
            if row:
                mods = json.loads(row["explicits_json"])
        base_name = (
            lines[2] if len(lines) > 2 and (unique or lines[0].upper() == "RARITY: RARE") else name
        )
        equipped.append(
            {"slot": slot.get("name"), "title": name, "baseName": base_name, "activeModLines": mods}
        )
    groups = []
    for skill in _active(root, "Skills", "SkillSet").findall("Skill"):
        groups.append(
            {
                "enabled": skill.get("enabled") != "false" and skill.get(f"set{ws}") != "false",
                "slot": skill.get("slot"),
                "includeInFullDPS": skill.get("includeInFullDPS") == "true",
                "gems": [g.attrib for g in skill.findall("Gem") if g.get("enabled") != "false"],
            }
        )
    spec = _active(root, "Tree", "Spec")

    def ids(raw: str) -> list[int]:
        return [int(n) for n in raw.split(",") if n.strip()]

    tree = {"allocatedNodeIds": ids(spec.get("nodes", "")), "treeVersion": spec.get("treeVersion")}
    for i in WEAPON_SETS:
        child = spec.find(f"WeaponSet{i}")
        nodes = ids(
            child.get("nodes", "") if child is not None else spec.get(f"weaponSet{i}Nodes", "")
        )
        tree[f"weaponSet{i}NodeIds"] = nodes
        tree["allocatedNodeIds"].extend(nodes)
    build = root.find("Build")
    main = int(build.get("mainSocketGroup", "1")) if build is not None else 1
    return {
        "tree": tree,
        "items": equipped,
        "skills": {"socketGroups": groups, "mainSocketGroup": main},
        "weaponSet": ws,
    }


def combat_variants(
    xml: str, profile: BuildSemanticProfile | None = None, *, target_slot: str | None = None
) -> tuple[BuildSemanticProfile, dict[str, str]]:
    """Parse once, then render independent PoB inputs without touching the user's session."""
    root = ET.fromstring(xml)
    profile = profile or BuildSemanticProfile.from_summary(_xml_summary(root, target_slot))
    if not profile.combat_states:
        return profile, {}
    if root.find("Config") is None:
        ET.SubElement(root, "Config")
    variants = {}
    for state in profile.combat_states:
        variant = deepcopy(root)
        config = _active(variant, "Config", "ConfigSet")
        slots = _active(variant, "Items", "ItemSet").findall("Slot")
        for slot in slots:
            if slot.get("name") in state.active_slots:
                slot.set("active", "true")
        for name, value in state.inputs.items():
            entry = config.find(f"Input[@name='{name}']")
            if entry is None:
                entry = ET.SubElement(config, "Input", name=name)
            entry.set("boolean", str(value).lower())
        variants[state.label] = ET.tostring(variant, encoding="unicode")
    return profile, variants
