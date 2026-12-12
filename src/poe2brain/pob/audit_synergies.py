# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from functools import lru_cache
from typing import Any

from poe2brain.i18n.resolver import is_zh_language
from poe2brain.knowledge.db import GamedataDB
from poe2brain.models.builds import (
    BuildStats,
    UnmodeledMechanicWarning,
    weapon_set_includes,
)
from poe2brain.pob.slots import WEAPON_SETS, weapon_set_for_slot

_CONDITIONAL_PADDING_SUPPORTS: tuple[tuple[str, str], ...] = (
    (
        "rageforged",
        "Rageforged (怒火锤炼) consumes Rage per hit for conditional More damage — "
        "verify Rage generation sustains 100% uptime in Pinnacle fights.",
    ),
    (
        "minion pact",
        "Minion Pact (召唤契约) sacrifices Minion life for conditional More damage — "
        "verify disposable minions stay alive every cast/attack.",
    ),
    (
        "ambush",
        "Ambush (renamed Find Weakness in 1.0) only applies on Full-Life / opening hits "
        "and severely inflates sustained Boss DPS.",
    ),
    (
        "find weakness",
        "Find Weakness (1.0 rename of Ambush) only inflicts Critical Weakness on Full-Life / "
        "opening hits — verify sustained Critical Weakness uptime on bosses.",
    ),
    (
        "execute",
        "Execute only applies against Low-Life enemies — "
        "check true sustained DPS rather than execute-window tooltip.",
    ),
    (
        "hourglass",
        "Hourglass adds a long cooldown for burst More damage — check sustained rotation uptime.",
    ),
    (
        "exploit weakness",
        "Exploit Weakness requires consuming Broken Armour — "
        "verify reliable Armour Break application on bosses.",
    ),
    (
        "close combat",
        "Close Combat requires point-blank range for full More damage — "
        "account for boss movement downtime.",
    ),
)


def _detect_conditional_support_padding(
    skills_block: Mapping[str, Any] | None,
    sust_stats: BuildStats,
) -> list[str]:
    """Flag conditional burst/bait support gems and unsustainable attack/cast speed padding."""
    flags: list[str] = []
    if isinstance(skills_block, Mapping):
        groups = [
            g
            for g in (skills_block.get("socketGroups") or [])
            if isinstance(g, Mapping) and g.get("enabled", True)
        ]
        target_groups = [g for g in groups if g.get("isMainSkill")] or groups[:1]
        seen_keys: set[str] = set()
        for grp in target_groups:
            for gem in grp.get("gems") or []:
                if not isinstance(gem, Mapping) or not gem.get("enabled", True):
                    continue
                if not gem.get("isSupport"):
                    continue
                raw_name = str(gem.get("name") or "").strip()
                low = raw_name.lower()
                for prefix, note in _CONDITIONAL_PADDING_SUPPORTS:
                    if low.startswith(prefix) and prefix not in seen_keys:
                        seen_keys.add(prefix)
                        flags.append(f"Conditional support padding ({raw_name}): {note}")
                        break

    if (
        sust_stats.attack_cast_speed >= 8.0
        and sust_stats.mana_per_second_cost > 0
        and not sust_stats.mana_sustainable
    ):
        flags.append(
            f"Inflated attack/cast speed ({sust_stats.attack_cast_speed:.2f}/s) exceeds "
            f"sustainable mana recovery ({sust_stats.mana_regen:.0f}/s vs "
            f"{sust_stats.mana_per_second_cost:.0f}/s cost) — "
            "sheet DPS may be padded by unplayable APS/CPS."
        )
    return flags


_UNMODELED_SKILL_RULES: tuple[tuple[str, tuple[str, ...], str, str], ...] = (
    (
        "unmodeled_tempest_bell",
        ("tempest bell",),
        "high",
        "PoB2 does not simulate Tempest Bell combo shockwave pulses or multi-ailment resonance; "
        "actual boss burst DPS substantially exceeds single-strike sheet DPS.",
    ),
    (
        "unmodeled_meta_trigger_energy",
        (
            "cast on critical",
            "cast on shock",
            "cast on freeze",
            "cast on ignite",
            "cast on minion death",
            "cast on melee kill",
            "cast on melee stun",
            "barrier invocation",
            "elemental invocation",
            "reaper's invocation",
        ),
        "high",
        "PoB2 does not dynamically simulate Meta Energy gain rate vs trigger cooldowns; "
        "verify trigger frequency and mana sustain separately from sheet DPS.",
    ),
    (
        "unmodeled_infernal_cry_empower",
        ("infernal cry",),
        "medium",
        "PoB2 does not fully model Infernal Cry exerted combustion explosions or warcry "
        "cadence uptime across multi-skill rotations.",
    ),
    (
        "unmodeled_glory_accumulation",
        ("hammer of the gods", "ancestral cry", "spear of solaris"),
        "medium",
        "PoB2 does not simulate combat Glory accumulation rate or Glory-gated skill cadence; "
        "treat average DPS as a single-cast snapshot rather than sustained boss uptime.",
    ),
    (
        "unmodeled_fists_of_stone_combo",
        ("fists of stone", "hollow palm"),
        "medium",
        "PoB2 only models static single-skill hit stats for unarmed/Stonefist setups and "
        "underweights multi-skill combo/Bell/Wave interactions.",
    ),
)


_ELEMENTS = {"fire", "cold", "lightning"}
_ELE_RES_CURSE_NEEDLES = {
    "flammability": "fire",
    "conductivity": "lightning",
    "hypothermia": "cold",
    "elemental weakness": "elemental",
}
_ELE_PEN_SUPPORT_NEEDLES = tuple(f"{element} penetration" for element in (*_ELEMENTS, "elemental"))
_ELE_EXPOSURE_SKILL_NEEDLES = tuple(f"{element} exposure" for element in (*_ELEMENTS, "elemental"))
_ELE_PEN_TEXT_RE = re.compile(
    r"penetrates?\s+\d+%?\s*(?:enemy\s+)?(fire|cold|lightning|elemental)\s+resistance",
    re.IGNORECASE,
)


def _resist_elements(text: str) -> set[str]:
    return {element for element in _ELEMENTS if element in text.lower()} or _ELEMENTS


def _detect_resist_inversion_and_ignore_anti_synergies(
    *,
    skills_info: Mapping[str, Any] | None,
    items: Sequence[Mapping[str, Any]],
    tree_info: Mapping[str, Any] | None,
    sust_stats: BuildStats,
    config_raw: Mapping[str, Any] | None = None,
    lang: str | None = None,
) -> list[tuple[str, str]]:
    """Compare modifiers affecting the same elemental hit, before and after inversion."""
    zh = is_zh_language(lang)
    findings: dict[str, str] = {}
    config = (config_raw or {}).get("input", config_raw or {})
    groups = [g for g in (skills_info or {}).get("socketGroups", ()) if g.get("enabled", True)]
    nodes = [
        node
        for bucket in ("ascendancyNodes", "keystones", "notables")
        for node in (tree_info or {}).get(bucket) or ()
    ]
    for number in WEAPON_SETS:
        mods = []
        leopolds = False
        for item in items:
            if weapon_set_for_slot(item.get("slot") or "") not in (None, number):
                continue
            name = (item.get("name") or item.get("title") or "").lower()
            leopolds |= "leopold's applause" in name or "leopolds applause" in name
            mods.extend((item.get("raw") or item.get("rawText") or "").lower().splitlines())
        for node in nodes:
            if weapon_set_includes(node.get("weaponSet") or "All", number):
                mods.append(node.get("name", "").lower())
                mods.extend(stat.lower() for stat in node.get("stats") or ())
        ignore = sust_stats.crit_chance >= 40 and any(
            "sunder my enemies" in m
            or "critical hits ignore enemy monster elemental resistances" in m
            for m in mods
        )
        inversion = set()
        gear_pen = set()
        for mod in mods:
            if "empowered" in mod and config.get("conditionEmpowered") is False:
                continue
            if "resistance values as inverted" in mod or "resistances are inverted" in mod:
                inversion.update(_resist_elements(mod))
            for match in _ELE_PEN_TEXT_RE.finditer(mod):
                gear_pen.update(_resist_elements(match[1]))

        debuffs = {
            f"Config:{key}": _resist_elements(key)
            for key, value in config.items()
            if key.lower().endswith("exposure") and value and value != "None"
        }
        bound_groups = [
            group
            for group in groups
            if weapon_set_includes(group.get("weaponSet") or "All", number)
            and group.get(f"weaponSet{number}", True)
            and weapon_set_for_slot(group.get("slot") or "") in (None, number)
        ]
        # Curses affect the enemy across skills on the same set. Supports are local.
        for group in bound_groups:
            for gem in group.get("gems") or ():
                name = gem.get("name") or gem.get("nameSpec") or ""
                if (
                    gem.get("enabled", True)
                    and not gem.get("isSupport")
                    and name.lower() in _ELE_RES_CURSE_NEEDLES
                ):
                    debuffs[name] = _resist_elements(_ELE_RES_CURSE_NEEDLES[name.lower()])
        for group in bound_groups:
            gems = [gem for gem in group.get("gems") or () if gem.get("enabled", True)]
            supports = []
            active = []
            for gem in gems:
                name = gem.get("name") or gem.get("nameSpec") or ""
                if gem.get("isSupport"):
                    supports.append(name)
                else:
                    active.append(name)
            empowered = group.get("empowered", config.get("conditionEmpowered"))
            flow = (
                any(name.lower() == "rakiata's flow" for name in supports)
                and empowered is not False
            )
            if not (flow or inversion or ignore):
                continue
            skill = group.get("mainActiveSkillName") or next(iter(active), None)
            if not skill:
                continue
            tags = {
                tag.lower()
                for gem in gems
                if not gem.get("isSupport")
                for tag in gem.get("tags") or ()
            }
            if not tags:
                tags = _skill_traits().get(skill.lower(), set())
            damage = _ELEMENTS & tags
            if not damage and tags & {"physical", "chaos"}:
                continue
            damage = damage or _ELEMENTS
            inverted = damage if flow else damage & inversion
            source = "Rakiata's Flow (Empowered Hits only)" if flow else "Resistance inversion"
            scope = f"{skill} (Weapon Set {number})"
            pen = {
                name: _resist_elements(name)
                for name in supports
                if name.lower().startswith(_ELE_PEN_SUPPORT_NEEDLES)
            }
            if gear_pen:
                pen["gear/tree"] = gear_pen
            shred = dict(debuffs)
            for name in active + supports:
                if name.lower() == "frost bomb":
                    shred[name] = {"cold"}
                elif name.lower().startswith(_ELE_EXPOSURE_SKILL_NEEDLES):
                    shred[name] = _resist_elements(name)

            reductions = ", ".join(name for name, types in shred.items() if types & inverted)
            if reductions:
                findings.setdefault(
                    "resist_inversion_exposure_curse_anti_synergy",
                    f"[反协同] {scope} 的 {reductions} 在 {source} 反转前降低抗性，可能降低伤害。"
                    if zh
                    else f"[ANTI-SYNERGY] {scope}: {reductions} lowers resistance before "
                    f"{source}, reducing damage on inverted Hits.",
                )
            wasted = ", ".join(name for name, types in pen.items() if types & inverted)
            if wasted and not leopolds:
                findings.setdefault(
                    "resist_inversion_penetration_dead_weight",
                    f"[反协同] {scope} 的 {source} 将正抗反转为负抗时，{wasted} 无收益。"
                    if zh
                    else f"[ANTI-SYNERGY] {scope}: {wasted} cannot penetrate below 0% "
                    f"when {source} inverts positive resistance without Leopold's Applause.",
                )
            ignored = ", ".join(name for name, types in pen.items() if types & damage)
            if ignore and ignored and group.get("isMainSkill", True):
                findings.setdefault(
                    "ignore_ele_res_penetration_dead_weight",
                    f"[反协同] {scope} 的 Sunder my Enemies... 暴击无视非负抗性，{ignored} 无收益。"
                    if zh
                    else f"[ANTI-SYNERGY] {scope}: Sunder my Enemies... ignores non-negative "
                    f"elemental resistances on Critical Hits, bypassing {ignored}.",
                )
    return list(findings.items())


def _detect_unmodeled_poe2_mechanics(
    sust_stats: BuildStats,
    skills_block: Mapping[str, Any] | None,
    *,
    has_headhunter: bool = False,
) -> list[UnmodeledMechanicWarning]:
    """Flag PoE2 skills/items with known PoB2 simulation gaps."""
    observed: list[str] = []
    if sust_stats.main_skill:
        observed.append(sust_stats.main_skill)
    observed.extend(sust_stats.active_skills)
    observed.extend(sust_stats.keystones)
    observed.extend(sust_stats.ascendancy_notables)
    if isinstance(skills_block, Mapping):
        for grp in skills_block.get("socketGroups") or []:
            if not isinstance(grp, Mapping) or not grp.get("enabled", True):
                continue
            for key in ("label", "mainActiveSkill", "sourceItemName"):
                val = str(grp.get(key) or "").strip()
                if val:
                    observed.append(val)
            for gem in grp.get("gems") or []:
                if isinstance(gem, Mapping) and gem.get("enabled", True):
                    gname = str(gem.get("name") or "").strip()
                    if gname:
                        observed.append(gname)

    out: list[UnmodeledMechanicWarning] = []
    seen_codes: set[str] = set()
    for code, needles, severity, reason in _UNMODELED_SKILL_RULES:
        for label in observed:
            low = label.lower()
            if any(nd in low for nd in needles):
                if code not in seen_codes:
                    seen_codes.add(code)
                    out.append(
                        UnmodeledMechanicWarning(
                            code=code,
                            skill_or_item=label,
                            severity=severity,  # type: ignore[arg-type]
                            reason=reason,
                        )
                    )
                break
    if has_headhunter and "unmodeled_headhunter_buffs" not in seen_codes:
        out.append(
            UnmodeledMechanicWarning(
                code="unmodeled_headhunter_buffs",
                skill_or_item="Headhunter",
                severity="info",
                reason=(
                    "PoB2 cannot simulate dynamic rare-monster stolen modifiers; "
                    "mapping DPS/speed/EHP will far exceed static boss sheet stats."
                ),
            )
        )
    return out


@lru_cache(maxsize=1)
def _skill_traits() -> dict[str, set[str]]:
    """Combine active gem tags with PoB skill types, including item-granted skills."""
    traits: dict[str, set[str]] = {}
    with GamedataDB() as db:
        for row in db.query_all("SELECT name, skill_types_json, cooldown FROM skill_mechanics"):
            tags = {tag.lower() for tag in json.loads(row["skill_types_json"])}
            if row["cooldown"]:
                tags.add("cooldown")
            if tags & {
                "grantsstealth",
                "cooldown",
                "affectspresence",
                "createsminion",
                "summonstotem",
                "throwstrap",
                "tickscooldowninstealth",
            }:
                traits.setdefault(row["name"].lower(), set()).update(tags)
        for row in db.query_all(
            "SELECT name, tags_json, description FROM gems WHERE is_live_poe2 = 1 "
            "AND gem_kind IN ('active', 'spirit')"
        ):
            tags = traits.setdefault(row["name"].lower(), set())
            tags.update(json.loads(row["tags_json"]))
            text = row["description"] or ""
            if "minion" not in tags and re.search(r"\bRage\b", text):
                tags.add("rage")
            if re.search(
                r"\b(?:(?:gain(?:s|ing)?|(?:re)?generat(?:e[sd]?|ing)|grants?) "
                r"(?:\d+ )?Darkness|Darkness (?:re)?generation)\b",
                text,
                re.I,
            ):
                tags.add("darkness")
            if "Valour" in text:
                tags.add("valour")
    return traits


@lru_cache(maxsize=1)
def _resource_passives() -> dict[int, str]:
    # Lua exports only IDs for allocated small passives.
    with GamedataDB() as db:
        rows = db.query_all(
            "SELECT node_id, stats_json FROM passive_nodes WHERE tree_version = '1_0' "
            "AND (stats_json LIKE '%Rage%' OR stats_json LIKE '%Darkness%' "
            "OR stats_json LIKE '%Stealth%' OR stats_json LIKE '%Valour%')"
        )
    return {int(row["node_id"]): row["stats_json"] for row in rows}


def _detect_resource_and_stealth_conflicts(
    stats: BuildStats,
    skills: Mapping[str, Any],
    tree: Mapping[str, Any] | None,
    items: Sequence[Mapping[str, Any]],
    loc: Callable[[str, str], str],
) -> list[tuple[str, str]]:
    evidence = [*stats.keystones, *stats.notables, *stats.ascendancy_notables]
    if tree and tree.get("treeVersion") == "1_0":
        nodes = _resource_passives()
        evidence.extend(nodes[node] for node in tree.get("allocatedNodeIds", ()) if node in nodes)
    for bucket in ("ascendancyNodes", "keystones", "notables"):
        for node in (tree or {}).get(bucket) or ():
            evidence.append(node.get("name", ""))
            evidence.extend(node.get("stats") or ())
    for item in items:
        raw = str(item.get("raw") or "")
        evidence.append(raw.split("Implicits:")[-1])
    active: dict[str, set[str]] = {name: set() for name in stats.active_skills}
    for reservation in skills.get("spiritReservations") or ():
        if reservation.get("enabled", True) and reservation.get("skillName"):
            active.setdefault(reservation["skillName"], set())
    for group in skills.get("socketGroups") or ():
        if not group.get("enabled", True):
            continue
        for gem in group.get("gems") or ():
            if not gem.get("enabled", True):
                continue
            name = str(gem.get("name") or gem.get("nameSpec") or "")
            evidence.append(name)
            if gem.get("isSupport"):
                continue
            tags = active.setdefault(name, set())
            tags.update(tag.lower() for tag in gem.get("tags") or ())
            if gem.get("cooldown"):
                tags.add("cooldown")

    catalog = _skill_traits()
    for name, tags in active.items():
        tags.update(catalog.get(name.lower(), ()))
    text = "\n".join([*evidence, *active]).lower()
    text = re.sub(r"\b(against the|engulf in|mastered) darkness\b", "", text)
    traits = set().union(*active.values())
    findings: list[tuple[str, str]] = []
    if "valour" in traits or re.search(r"\b(valour|honourbound)\b", text):
        conflicts = []
        if "rage" in traits or re.search(r"\b(rage|rageforged)\b", text):
            conflicts.append("Rage")
        if "darkness" in traits or re.search(r"\b(darkness|dark fortune)\b", text):
            conflicts.append("Darkness")
        if conflicts:
            resources = " / ".join(conflicts)
            findings.append(
                (
                    "valour_rage_darkness_conflict",
                    loc(
                        f"Valour conflicts with {resources}. Gaining Valour instead removes an "
                        "equal amount of existing Rage or Darkness. While you have Valour, "
                        "you cannot gain either.",
                        f"勇武（Valour）与 {resources} 冲突。获得勇武会移除等量的怒火或黑暗。"
                        "持有勇武时无法获得怒火或黑暗。",
                    ),
                )
            )

    if not traits & {"stealth", "grantsstealth"} and not re.search(
        r"\b(stealth(?:ed)?|into the shadows)\b", text
    ):
        return findings

    presence, summons, cooldowns = [], [], []
    for name, tags in active.items():
        if tags & {"affectspresence", "presence"} or "presence" in name.lower():
            presence.append(name)
        if tags & {"createsminion", "summonstotem", "minion", "totem"} or re.search(
            r"\b(minions?|totems?|skeletal)\b", name, re.I
        ):
            summons.append(name)
        if (
            "cooldown" in tags
            and not tags & {"trap", "throwstrap", "triggeredbytrap", "tickscooldowninstealth"}
            and not re.search(r"\btraps?\b", name, re.I)
        ):
            cooldowns.append(name)
    if presence:
        names = ", ".join(presence)
        findings.append(
            (
                "stealth_presence_conflict",
                loc(
                    f"You have no Presence while in Stealth. Do not rely on {names} then.",
                    f"潜行时没有威压范围（Presence），无法依赖 {names} 的范围效果。",
                ),
            )
        )
    if summons:
        # PoB may list both the gem and its generated "… Minion" skill.
        names = ", ".join(dict.fromkeys(name.removesuffix(" Minion") for name in summons))
        findings.append(
            (
                "stealth_minion_totem_conflict",
                loc(
                    f"Minion and Totem Hits break Stealth. Check {names} before entering Stealth.",
                    f"召唤生物和图腾的击中会打破潜行，请检查 {names}。",
                ),
            )
        )
    if cooldowns:
        names = ", ".join(cooldowns)
        findings.append(
            (
                "stealth_cooldown_conflict",
                loc(
                    f"Skill cooldowns do not recover in Stealth ({names}). "
                    "Traps regain one cooldown use on entry.",
                    f"潜行时技能冷却不会恢复（{names}）。进入潜行时陷阱会恢复一次冷却使用次数。",
                ),
            )
        )
    return findings
