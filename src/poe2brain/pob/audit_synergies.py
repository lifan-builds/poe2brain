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
)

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


_ELE_EXPOSURE_SKILL_NEEDLES: tuple[str, ...] = (
    "frost bomb",
    "fire exposure",
    "cold exposure",
    "lightning exposure",
    "elemental exposure",
)
_ELE_RES_CURSE_NEEDLES: tuple[str, ...] = (
    "flammability",
    "conductivity",
    "hypothermia",
    "elemental weakness",
)
_ELE_PEN_SUPPORT_NEEDLES: tuple[str, ...] = (
    "fire penetration",
    "cold penetration",
    "lightning penetration",
    "elemental penetration",
)
_ELE_PEN_TEXT_RE = re.compile(
    r"penetrates?\s+\d+%?\s*(?:enemy\s+)?(?:fire|cold|lightning|elemental)\s+resistance",
    re.IGNORECASE,
)


def _detect_resist_inversion_and_ignore_anti_synergies(
    *,
    skills_info: Mapping[str, Any] | None,
    items: Sequence[Mapping[str, Any]],
    tree_info: Mapping[str, Any] | None,
    sust_stats: BuildStats,
    config_raw: Mapping[str, Any] | None = None,
    lang: str | None = None,
) -> list[tuple[str, str]]:
    """Detect mathematically verified resistance-inversion & ignore-res anti-synergies.

    Grounded directly in PoE2 / PoB2 CalcOffence.lua:471-480 & 4507-4533:
    - Exposure & Elemental Curses apply BEFORE resistance inversion, reducing inverted gain
      (or turning negative resist into POSITIVE enemy resistance!).
    - Penetration cannot reduce resistance below 0% in PoE2 (without Leopold's Applause),
      making Penetration dead weight on inverted hits (already < 0%) and on Crit hits that
      ignore non-negative elemental resistances (Invoker Sunder my Enemies...).
    """
    zh = is_zh_language(lang)
    findings: list[tuple[str, str]] = []

    enabled_skills: list[str] = []
    enabled_supports: list[str] = []
    if isinstance(skills_info, Mapping):
        for grp in skills_info.get("socketGroups") or ():
            if not isinstance(grp, Mapping) or not grp.get("enabled", True):
                continue
            for gem in grp.get("gems") or ():
                if not isinstance(gem, Mapping) or not gem.get("enabled", True):
                    continue
                gname = str(gem.get("name") or gem.get("nameSpec") or "").strip()
                if not gname:
                    continue
                if gem.get("isSupport"):
                    enabled_supports.append(gname)
                else:
                    enabled_skills.append(gname)

    all_gems = enabled_skills + enabled_supports
    all_gems_low = [g.lower() for g in all_gems]

    item_names_low: list[str] = []
    item_texts_low: list[str] = []
    for it in items:
        if not isinstance(it, Mapping):
            continue
        nm = str(it.get("name") or it.get("title") or "").strip().lower()
        raw = str(it.get("raw") or it.get("rawText") or "").lower()
        if nm:
            item_names_low.append(nm)
        if raw:
            item_texts_low.append(raw)

    node_names_low: list[str] = []
    node_stats_low: list[str] = []
    if isinstance(tree_info, Mapping):
        for bucket_key in ("ascendancyNodes", "keystones", "notables"):
            for nd in tree_info.get(bucket_key) or ():
                if not isinstance(nd, Mapping):
                    continue
                nm = str(nd.get("name") or "").strip().lower()
                if nm:
                    node_names_low.append(nm)
                for st in nd.get("stats") or ():
                    node_stats_low.append(str(st).lower())

    # 1. Identify active resistance inversion & ignore-non-negative-resist sources
    inversion_sources: list[str] = []
    if any("rakiata's flow" in g for g in all_gems_low):
        inversion_sources.append("Rakiata's Flow")
    if any("pandemonius" in nm for nm in item_names_low):
        inversion_sources.append("The Pandemonius")
    if any(
        "resistance values as inverted" in txt or "resistances are inverted" in txt
        for txt in (*item_texts_low, *node_stats_low)
    ):
        if not inversion_sources:
            inversion_sources.append("Inverted Elemental Resistance mod")

    ignore_non_neg_sources: list[str] = []
    if any("sunder my enemies" in nm for nm in node_names_low) or any(
        "critical hits ignore enemy monster elemental resistances" in st for st in node_stats_low
    ):
        ignore_non_neg_sources.append("Sunder my Enemies...")

    if not inversion_sources and not ignore_non_neg_sources:
        return findings

    has_leopolds = any(
        "leopold's applause" in nm or "leopolds applause" in nm for nm in item_names_low
    )

    # 2. Detect active Exposure & Elemental Resistance Curses
    exposure_sources: list[str] = []
    for g in all_gems:
        gl = g.lower()
        if any(nd in gl for nd in _ELE_EXPOSURE_SKILL_NEEDLES):
            if g not in exposure_sources:
                exposure_sources.append(g)
    if isinstance(config_raw, Mapping):
        for k, v in config_raw.items():
            kl = str(k).lower()
            if "exposure" in kl and v not in (False, None, 0, "", "None"):
                label = f"Config:{k}"
                if label not in exposure_sources:
                    exposure_sources.append(label)

    curse_sources: list[str] = []
    for g in enabled_skills:
        gl = g.lower()
        if any(nd in gl for nd in _ELE_RES_CURSE_NEEDLES):
            if g not in curse_sources:
                curse_sources.append(g)

    # 3. Detect Elemental Penetration investment
    pen_sources: list[str] = []
    for g in enabled_supports:
        gl = g.lower()
        if any(nd in gl for nd in _ELE_PEN_SUPPORT_NEEDLES):
            if g not in pen_sources:
                pen_sources.append(g)
    if any(_ELE_PEN_TEXT_RE.search(txt) for txt in (*item_texts_low, *node_stats_low)):
        pen_sources.append("Penetration mods on gear/tree")

    # Emit verified conflicts
    if inversion_sources and (exposure_sources or curse_sources):
        inv_lbl = ", ".join(inversion_sources)
        shred_lbl = ", ".join(exposure_sources + curse_sources)
        if zh:
            msg = (
                f"[反协同/高危] {inv_lbl} 反转敌人元素抗性，但构筑同时携带抗性削减"
                f"（{shred_lbl}）：曝露与元素诅咒会在反转前先降低敌人抗性"
                "（50% 抗直接反转成 -50% 为 1.50x；先减 30% 曝露后变 +20% 再反转仅 -20% 为 1.20x，"
                "亏 20% 总伤；降到 -15% 反转后变 +15% 正抗）。请移除曝露/减抗诅咒或移除反抗。"
            )
        else:
            msg = (
                f"[ANTI-SYNERGY/HIGH] {inv_lbl} inverts enemy elemental resistances, but the build "
                f"also applies resistance shred ({shred_lbl}): Exposure and Elemental Curses lower "
                "enemy resistance BEFORE inversion (e.g., +50% boss resist -> -50% = 1.50x dmg, "
                "whereas -30% Exposure lowers it to +20% -> -20% = 1.20x [-20% DPS loss], and "
                "pushing resist negative like -15% inverts into +15% POSITIVE resist!). "
                "Drop Exposure/Ele Curses or swap out resistance inversion."
            )
        findings.append(("resist_inversion_exposure_curse_anti_synergy", msg))

    if inversion_sources and pen_sources and not has_leopolds:
        inv_lbl = ", ".join(inversion_sources)
        pen_lbl = ", ".join(pen_sources)
        if zh:
            msg = (
                f"[反协同/注意] {inv_lbl} 反转敌人正抗为负抗，但同时投入元素穿透（{pen_lbl}）"
                "且未装备 Leopold's Applause：PoE2 穿透下限 0%（CalcOffence minPen=0），"
                "对已反转成负抗的敌人穿透收益为 0%，建议改用纯增伤辅助/词缀。"
            )
        else:
            msg = (
                f"[ANTI-SYNERGY] {inv_lbl} already inverts positive enemy resistance below 0%, "
                f"making Elemental Penetration ({pen_lbl}) dead weight without Leopold's Applause "
                "(PoE2 penetration cannot reduce resistance below 0%). Replace Penetration with "
                "a multiplicative damage support or stat."
            )
        findings.append(("resist_inversion_penetration_dead_weight", msg))

    if ignore_non_neg_sources and pen_sources and float(sust_stats.crit_chance or 0.0) >= 40.0:
        ign_lbl = ", ".join(ignore_non_neg_sources)
        pen_lbl = ", ".join(pen_sources)
        if zh:
            msg = (
                f"[反协同/注意] {ign_lbl} 在暴击时无视敌人非负元素抗性（当前暴击率 "
                f"{sust_stats.crit_chance:.1f}%）：CalcOffence 会先直接返回 0% 抗性，"
                f"元素穿透（{pen_lbl}）在暴击时完全无效（即使装备 Leopold's Applause 也不会"
                "在忽略正抗后继续穿透至负抗），建议替换为暴击伤害/总增辅助。"
            )
        else:
            msg = (
                f"[ANTI-SYNERGY] {ign_lbl} ignores non-negative enemy elemental resistances on "
                f"Critical Hits (Crit Chance {sust_stats.crit_chance:.1f}%): CalcOffence returns "
                f"0% resist before penetration is applied, making Elemental Penetration "
                f"({pen_lbl}) dead weight on crits (even with Leopold's Applause)."
            )
        findings.append(("ignore_ele_res_penetration_dead_weight", msg))

    return findings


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
            "SELECT name, tags_json, description FROM gems WHERE gem_kind IN ('active', 'spirit')"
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
        if "darkness" in traits or re.search(
            r"\b(darkness|dark fortune|embrace the night)\b", text
        ):
            conflicts.append("Darkness")
        if conflicts:
            resources = " / ".join(conflicts)
            findings.append(
                (
                    "valour_rage_darkness_conflict",
                    loc(
                        f"Valour conflicts with {resources}. Gaining Valour cancels existing Rage "
                        "and Darkness stacks and prevents gaining either. Choose one resource.",
                        f"勇武（Valour）与 {resources} 冲突。获得勇武会清除已有的怒火和黑暗层数，"
                        "并阻止获取两者，请调整资源来源。",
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
