# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Literal

from poe2brain.i18n.resolver import is_zh_language
from poe2brain.knowledge.db import GamedataDB
from poe2brain.models.builds import (
    ActiveSkillTelemetry,
    BuildStats,
    DewateredAudit,
    QuestRewardStatus,
    SkillPartTelemetry,
    SkillWeaponSetBinding,
    SpiritReservationEntry,
    StrippedPobFlag,
    UnmodeledMechanicWarning,
    VaalLimbAudit,
    WeaponSwapAudit,
    normalize_weapon_set_label,
    weapon_sets_overlap,
)
from poe2brain.pob.bridge import Pob2BridgeError
from poe2brain.pob.hc_audit import _evaluate_hc_rip_risks, _to_zh_locale
from poe2brain.pob.poe2db_export import unverified_item_resistances
from poe2brain.pob.stats import _elemental_resistances, _spirit_reading, _to_build_stats

try:
    from poe2brain.knowledge.patch_deltas import list_1_0_deltas_for_names
except ImportError:  # pragma: no cover
    list_1_0_deltas_for_names = None  # type: ignore[assignment]

if TYPE_CHECKING:
    from pathlib import Path

    from poe2brain.pob.service import BuildService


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

    if (
        ignore_non_neg_sources
        and pen_sources
        and float(sust_stats.crit_chance or 0.0) >= 40.0
    ):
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


_OFFICIAL_1_0_SOURCE_NOTE_EN = (
    "Official GGG 1.0.0 Patch Notes (https://pathofexile2.com/community/post/683)."
)
_OFFICIAL_1_0_SOURCE_NOTE_ZH = (
    "（依据 GGG 官方 1.0.0 补丁说明：https://pathofexile2.com/community/post/683。）"
)

_POB2_1_0_CALC_DRIFT_RULES: tuple[tuple[str, str, Literal["high", "medium", "info"]], ...] = (
    ("pob2_1_0_drift_withered_chaos_hit", "Withered (Chaos Hit vs DoT-only)", "high"),
    ("pob2_1_0_drift_critical_weakness", "Critical Weakness (+1% flat total max 10)", "high"),
    ("pob2_1_0_drift_totem_cost_cd", "Totem player Mana/Life cost & shared CD", "high"),
    ("pob2_1_0_drift_legacy_flat_weapon_crit", "Martial Weapon local % inc Crit", "medium"),
    ("pob2_1_0_drift_radius_jewel_shrink", "Radius Jewels (-30% radius / -51% area)", "high"),
    ("pob2_1_0_drift_sorcery_ward", "Sorcery Ward (32,000 -> 5,000 cap)", "high"),
    ("pob2_1_0_drift_infernalist_beidat", "Infernalist Beidat (25% -> 33% Life Reserved)", "high"),
    (
        "pob2_1_0_drift_gas_cloud_ignite",
        "Gas Cloud Ignite auto-detonate & Radiant Grief rework",
        "high",
    ),
    ("pob2_1_0_drift_necrotic_poison", "Necrotic Poison & Gas Cloud 1-stack cap", "medium"),
    ("pob2_1_0_drift_removed_support", "Removed / deleted / converted 1.0 Support Gems", "high"),
    ("pob2_1_0_drift_changed_support", "Reworked 1.0 Support & Skill Gems", "high"),
    (
        "pob2_1_0_drift_aldurs_legacies",
        "Aldur's Legacy Socket-Bound & same-name Unique ban",
        "medium",
    ),
    (
        "pob2_1_0_drift_charm_slots_liberation",
        "6 Charm Slots / Belt +1-2 / Rune of Liberation",
        "info",
    ),
    ("pob2_1_0_drift_changed_unique", "Reworked 1.0 Uniques", "high"),
    ("pob2_1_0_drift_round_shield_parry", "Targes -> Parry (was Raise Shield)", "medium"),
    ("pob2_1_0_drift_dual_wield_as", "Dual Wield simultaneous average Attack Speed", "info"),
    ("pob2_1_0_drift_max_charges", "Max Charge passive tree cuts", "medium"),
    ("pob2_1_0_drift_embrace_the_night", "Embrace the Night (0-Spirit exclusivity)", "high"),
    (
        "pob2_1_0_drift_pain_attunement",
        "Pain Attunement 1.0 rework (+20% more on Low-Life hit / +50% enemy crit)",
        "high",
    ),
    (
        "pob2_1_0_drift_caster_weapon_prefix",
        "Caster Weapon/Focus +Level moved to Prefix & % More",
        "high",
    ),
    ("pob2_1_0_drift_two_hand_rebalance", "2H Martial Weapons ~1.3x / -9% added damage", "medium"),
    ("pob2_1_0_drift_glove_crit_swap", "Gloves Crit Damage removed -> Crit Chance added", "medium"),
    ("pob2_1_0_drift_quiver_ele_flat", "Quiver flat Elemental Added Damage removed", "medium"),
    ("pob2_1_0_drift_fox_idol_body", "Fox Idol no longer self-bonds on Body Armour", "medium"),
    (
        "pob2_1_0_drift_socket_bound_tattoo",
        "Socket-Bound Runes banned in Martial Artist Tattoos",
        "high",
    ),
    ("pob2_1_0_drift_crossbow_reload_fix", "Crossbow reload speed 2x bug fixed", "medium"),
    ("pob2_1_0_drift_sanctification_range", "Sanctification roll range fixed to 78%–122%", "info"),
    (
        "pob2_1_0_drift_companion_caps",
        "Companion caps fixed (75% max res, 50% block, 15s revive)",
        "medium",
    ),
    ("pob2_1_0_drift_quality_cap_50", "50% Item Quality cap (clamped from >50%)", "medium"),
    ("pob2_1_0_drift_ascendancy_rework", "1.0 Ascendancy reworks & rebalances", "high"),
    (
        "pob2_1_0_drift_spectre_tamed_beast",
        "Spectres / Tamed Beasts scaling bugfixes (-25%/-55%/-70% vs +100%/+363%) & crit nerf",
        "high",
    ),
    (
        "pob2_1_0_drift_purity_support_spirit",
        "Purity Sceptre support-Spirit reservation bugfix",
        "high",
    ),
    (
        "pob2_1_0_drift_grenade_cooldown_barrage",
        "Crossbow Grenades 1-CD per grenade barrage",
        "high",
    ),
    (
        "pob2_1_0_drift_crossbow_totem_life",
        "Artillery/Siege Ballista & Mortar Cannon -35% Life",
        "medium",
    ),
    (
        "pob2_1_0_drift_molten_fissures",
        "Molten Fissures overlap / 0.5s interval / -70% Aftershocks",
        "high",
    ),
    (
        "pob2_1_0_drift_whirling_as_movement",
        "Whirling Slash / Assault AS-movement down-scaling",
        "medium",
    ),
    (
        "pob2_1_0_drift_rake_bleed",
        "Rake loses 100% more Bleeding Magnitude & shifts to Added Attack Time",
        "high",
    ),
    (
        "pob2_1_0_drift_varashta_instruments_of_power",
        "Instruments of Power 50% Focus reduction now halves socketed Augments & ES",
        "medium",
    ),
    (
        "pob2_1_0_anti_synergy_cowards_pain_attunement",
        "HC Rip Anti-Synergy: Coward's Legacy + Pain Attunement without Crit Immunity",
        "high",
    ),
    (
        "pob2_1_0_anti_synergy_pragmatism_charms",
        "Anti-Synergy: Pragmatism disables active-Charm items & conflicts with Sacred Flow",
        "high",
    ),
    (
        "pob2_1_0_anti_synergy_breach_ring_essence",
        "Crafting Anti-Synergy: Essence of the Breach on Breach Ring wastes quality at 50% cap",
        "medium",
    ),
    (
        "pob2_1_0_anti_synergy_triple_beidat_99",
        "Lethal Alert: Infernalist 3x Beidat reserves 99% of Maximum Life (1% left)",
        "high",
    ),
)

_POB2_1_0_REMOVED_SUPPORTS: dict[str, str] = {
    "catharsis": "deleted on login in 1.0",
    "volatility": "deleted on login in 1.0 (Volatility buff removed globally)",
    "armour break i": "converted to Break Endurance family in 1.0",
    "armour break ii": "converted to Break Endurance family in 1.0",
    "armour break iii": "converted to Break Endurance family in 1.0",
    "cold penetration": "converted to Elemental Penetration in 1.0",
    "fire penetration": "converted to Elemental Penetration in 1.0",
    "fire penetration i": "converted to Elemental Penetration in 1.0",
    "fire penetration ii": "can no longer be obtained in 1.0",
    "lightning penetration": "converted to Elemental Penetration in 1.0",
    "admixture": "can no longer be obtained in 1.0",
    "alignment i": "can no longer be obtained in 1.0",
    "alignment ii": "can no longer be obtained in 1.0",
    "alignment iii": "can no longer be obtained in 1.0",
    "barbs iii": "can no longer be obtained in 1.0",
    "bleed i": "can no longer be obtained in 1.0 (generic Bleed chance purged)",
    "bleed ii": "can no longer be obtained in 1.0 (generic Bleed chance purged)",
    "bleed iii": "can no longer be obtained in 1.0 (generic Bleed chance purged)",
    "bleed iv": "can no longer be obtained in 1.0 (generic Bleed chance purged)",
    "blindside": "can no longer be obtained in 1.0",
    "bounty ii": "can no longer be obtained in 1.0",
    "branching fissures i": "can no longer be obtained in 1.0",
    "branching fissures ii": "can no longer be obtained in 1.0",
    "brutus' brain": "can no longer be obtained in 1.0",
    "catha's brilliance": "can no longer be obtained in 1.0",
    "commiserate": "can no longer be obtained in 1.0",
    "crackling barrier": "can no longer be obtained in 1.0",
    "excise": "can no longer be obtained in 1.0",
    "execrate": "can no longer be obtained in 1.0",
    "incision": "can no longer be obtained in 1.0",
    "inexorable critical i": "can no longer be obtained in 1.0",
    "inexorable critical ii": "can no longer be obtained in 1.0",
    "overreach": "can no longer be obtained in 1.0",
    "persistent ground iii": "can no longer be obtained in 1.0",
    "pin ii": "can no longer be obtained in 1.0",
    "pin iii": "can no longer be obtained in 1.0",
    "pinpoint critical": "can no longer be obtained in 1.0",
    "poison i": "can no longer be obtained in 1.0 (generic Poison chance purged)",
    "poison ii": "can no longer be obtained in 1.0 (generic Poison chance purged)",
    "poison iii": "can no longer be obtained in 1.0 (generic Poison chance purged)",
    "practical magic ii": "can no longer be obtained in 1.0",
    "projectile acceleration iii": "can no longer be obtained in 1.0",
    "rapid attacks iii": (
        "flagged unobtainable / renamed Frantic Rapid Attacks in 1.0 PN (verify at launch)"
    ),
    "reinforced totems i": "can no longer be obtained in 1.0",
    "reinforced totems ii": "can no longer be obtained in 1.0",
    "remnant potency iii": "can no longer be obtained in 1.0",
    "rending apex": "can no longer be obtained in 1.0",
    "syzygy": "can no longer be obtained in 1.0",
    "upwelling i": "can no longer be obtained in 1.0",
    "upwelling ii": "can no longer be obtained in 1.0",
    "urgent totems iii": "can no longer be obtained in 1.0",
}

_POB2_1_0_CHANGED_SUPPORTS: tuple[
    tuple[str, str, Literal["high", "medium", "info"], str, str], ...
] = (
    (
        "rakiata's flow",
        "pob2_1_0_drift_rakiatas_flow",
        "high",
        "Rakiata's Flow now ONLY supports Empowered Spells or Attacks (was any Hit skill); "
        "PoB2 0.5.5 still applies resistance inversion to unempowered hits.",
        "拉基亚塔的流光在 1.0 仅辅助强化法术或攻击（原为任意击中），"
        "PoB2 0.5.5 仍会对非强化技能生效。",
    ),
    (
        "uhtred's constellation",
        "pob2_1_0_drift_uhtreds",
        "high",
        "Uhtred's Constellation can no longer support Triggered Gems and its Cost Multiplier "
        "rises from 100% -> 150%.",
        "乌特雷德的星座在 1.0 无法辅助触发技能，且消耗倍率由 100% 上调至 150%。",
    ),
    (
        "uhtred's rite",
        "pob2_1_0_drift_uhtreds_rite",
        "info",
        "Uhtred's Rite converts from 'During Flask Effect' to a fixed 8-second window after "
        "using a Life or Mana Flask in 1.0.",
        "乌特雷德之仪在 1.0 由「药剂生效期间」改为使用生命或魔力药剂后固定 8 秒。",
    ),
    (
        "brutality",
        "pob2_1_0_drift_brutality",
        "medium",
        "Brutality I/II is inverted from 25/30% more Phys (no Ele/Chaos) to 'Gain 25/30% of "
        "Damage as Extra Physical Damage + 50% less Elemental Damage' "
        "(now Chaos/Poison-compatible); Brutality III renamed Pure Brutality "
        "(lost 20% Phys DR ignore).",
        "残暴 I/II 在 1.0 改为「获得 25/30% 额外物理伤害 + 元素伤害总降 50%」"
        "（不再封锁混沌/中毒）；残暴 III 改名为 Pure Brutality 并移除无视物免几率。",
    ),
    (
        "muster",
        "pob2_1_0_drift_muster",
        "high",
        "Muster (and Archon of Undeath) is restricted to Undead Minions only in 1.0 — "
        "non-Undead Companions/Minions lose Muster scaling modeled by PoB2 0.5.5.",
        "集结（及亡灵执政官）在 1.0 仅对不死召唤物生效，"
        "非不死召唤物将失去 PoB2 0.5.5 中的增伤。",
    ),
    (
        "hollow form",
        "pob2_1_0_drift_hollow_form",
        "high",
        "Hollow Form adds 'You cannot gain Power Charges while using this Skill' and narrows "
        "non-hitting attack support eligibility in 1.0.",
        "空明形态在 1.0 新增「使用该技能期间无法获得暴击球」，并收紧非击中攻击辅助标签。",
    ),
    (
        "mana flare",
        "pob2_1_0_drift_mana_flare",
        "high",
        "Mana Flare is self-used Skills only in 1.0 "
        "(breaks Triggered / Cast on Critical Mana Flare).",
        "魔力闪焰在 1.0 改为仅限手施技能（无法再配合暴击施法等触发机制）。",
    ),
    (
        "charge regulation",
        "pob2_1_0_drift_charge_regulation",
        "high",
        "Charge Regulation takes a double nerf in 1.0: Power Charge bonus drops from "
        "24–26% MORE Crit Chance -> 27–30% INCREASED Crit Chance, AND Frenzy Charge Skill "
        "Speed drops from 24–25% -> 18–19% increased Skill Speed.",
        "充能调节在 1.0 遭双重削弱：暴击球由 24–26% 总增暴击率改为 27–30% 提高暴击率，"
        "狂怒球技能速度由 24–25% 降至 18–19%。",
    ),
    (
        "withering touch",
        "pob2_1_0_drift_withering_touch",
        "info",
        "Withering Touch removes its 25% less damage penalty in 1.0 (big buff for Chaos/Poison/"
        "Chaos-hit builds alongside Withered's +50% global DoT taken), BUT still requires dealing "
        "Chaos damage vs enemy Ailment Threshold to roll Withered — pure Ignite/Bleed/Phys DoT "
        "builds dealing 0 Chaos hit damage get 0% Withered and must use Withering Presence "
        "(30 Spirit), Infernalist Covenant of Ghorr, Wither / His Foul Emergence, "
        "or '% Extra Chaos'.",
        "凋零之触在 1.0 移除了 25% 伤害总降惩罚（对混沌/中毒/含混沌击中构筑是重大加强），但仍要求"
        "造成混沌击中伤害对比异常状态阈值才能触发凋零——纯点燃/流血/物理持续伤构筑需改用凋零光环"
        "（30 精魂）、狱术士戈尔盟约（Covenant of Ghorr）、凋零诅咒/污秽涌现或额外混沌击中。",
    ),
    (
        "derange",
        "pob2_1_0_drift_derange",
        "medium",
        "Derange drops its Intelligence scaling in 1.0 for flat 30% more non-Ailment DoT "
        "(and now supports Channelling), BUT supported skills STILL additionally cost Energy "
        "Shield equal to 100% of their Mana Cost (0-ES builds cannot cast it).",
        "精神错乱在 1.0 移除智力缩放，改为固定 30% 总增非异常持续伤害并支持引导技能，"
        "但仍额外消耗等值 100% 魔力消耗的能量护盾（无护盾构筑无法释放）。",
    ),
    (
        "swift affliction",
        "pob2_1_0_drift_swift_affliction",
        "info",
        "Swift Affliction I/II gains +30% more Damaging Ailment Magnitude in 1.0 (PoB2 0.5.5 "
        "understates Poison/Bleed/Ignite DPS on Swift Affliction links); "
        "tier III renamed Acute Affliction.",
        "极速苦痛 I/II 在 1.0 新增 30% 总增伤害型异常状态幅度（PoB2 0.5.5 低估持续异常伤）。",
    ),
    (
        "mysticism",
        "pob2_1_0_drift_mysticism",
        "medium",
        "Mysticism I/II is reworked in 1.0: while on Full ES with supported skill active, gain "
        "Mysticism (+15% more Spell Damage + Mana costs Converted to ES costs; "
        "II adds 35% inc effect).",
        "神秘主义 I/II 在 1.0 重做为满盾触发「15% 总增法术伤害 + 魔力消耗转为护盾消耗」。",
    ),
    (
        "frostfire",
        "pob2_1_0_drift_frostfire",
        "info",
        "Frostfire in 1.0 consumes ALL Freeze consumptions on target for 25% more Ignite Damage "
        "+ 25% more per Freeze consumption consumed (up to +100% more on Uniques with 3 consumes).",
        "霜火在 1.0 消耗目标全部冰冻消耗次数，提供 25% 总增点燃 + 每次消耗额外 25%"
        "（首领 3 次最高 +100%）。",
    ),
    (
        "innervate",
        "pob2_1_0_drift_innervate",
        "info",
        "Innervate now triggers on Shocking or Electrocuting an enemy (was on killing a Shocked "
        "enemy) — +25% Extra Lightning for 5s now works cleanly on Pinnacle Bosses in 1.0!",
        "闪电灌注在 1.0 改为感电或触电敌人时触发（原为击杀感电敌人），"
        "单体首领战已可稳定触发 25% 额外闪电。",
    ),
    (
        "overwhelming presence",
        "pob2_1_0_drift_overwhelming_presence",
        "medium",
        "Overwhelming Presence changes from 'reduced' to '18–24% LESS Elemental Ailment Threshold "
        "/ 19–25% LESS Stun Threshold' in 1.0 (multiplicative instead of additive).",
        "压倒性存在在 1.0 由「降低」改为「18–24% 总降元素异常阈值 / 19–25% 总降晕眩阈值」。",
    ),
    (
        "supercritical",
        "pob2_1_0_drift_supercritical",
        "medium",
        "Supercritical is nerfed from 100% -> 75% increased Critical Damage Bonus in 1.0.",
        "超临界在 1.0 由 100% 暴击伤害加成下调至 75%。",
    ),
    (
        "controlled destruction",
        "pob2_1_0_drift_controlled_destruction",
        "info",
        "Controlled Destruction is buffed from 25% -> 30% more Spell Hit Damage in 1.0.",
        "精准破坏在 1.0 由 25% 上调至 30% 总增法术击中伤害。",
    ),
    (
        "spark",
        "pob2_1_0_drift_spark_hit_cd",
        "medium",
        "Spark same-cast projectile re-hit cooldown increases from 0.66s -> 1.0s in 1.0 "
        "(lowers multi-hit overlap DPS in enclosed arenas).",
        "电球在 1.0 同一施放投射物重复击中冷却由 0.66 秒延长至 1.0 秒（削弱小房间反弹叠伤）。",
    ),
    (
        "twister",
        "pob2_1_0_drift_twister_nerf",
        "high",
        "Twister takes a double nerf in 1.0: damage cut from 80–232% -> 65–171% AND same-cast "
        "hit cooldown increases from 0.66s -> 1.0s.",
        "旋风在 1.0 遭双重削弱：倍率由 80–232% 降至 65–171%，"
        "且同施放击中冷却由 0.66 秒延长至 1.0 秒。",
    ),
    (
        "armour explosion",
        "pob2_1_0_drift_armour_explosion",
        "info",
        "Armour Explosion scales 75–365% Attack Damage (Lv1–20 copying parent gem level, was "
        "flat 30%) and becomes a costless inherent trigger in 1.0.",
        "破甲爆破在 1.0 改为 75–365% 攻击伤害（随主技能等级缩放，原固定 30%）且零消耗触发。",
    ),
    (
        "expanse",
        "pob2_1_0_drift_expanse",
        "medium",
        "Expanse is buffed from 50% -> 100% inc AoE in 1.0 AND joins the Increased AoE Support "
        "Family (cannot stack alongside Magnified Effect / Increased AoE family supports).",
        "广域在 1.0 范围提高由 50% 升至 100%，但并入范围扩大辅助家族（不可与同族辅助叠加）。",
    ),
    (
        "arakaali's lust",
        "pob2_1_0_drift_arakaalis_lust",
        "high",
        "Arakaali's Lust bugfix in 1.0 enforces its intended 40% more damage cap (was bugged "
        "at 40 Poisons = 320% more damage in 0.5.5!).",
        "阿拉卡力之欲在 1.0 修复上限为 40% 总增伤害（0.5.5 曾错误叠加至 40 层中毒 = 320% 总增）。",
    ),
    (
        "refutation",
        "pob2_1_0_drift_refutation_removed",
        "high",
        "Refutation (Kalguuran Active Skill) is REMOVED and can no longer be obtained in 1.0.",
        "卡古兰主动技能「Refutation」在 1.0 已移除且无法获取。",
    ),
    (
        "loyalty",
        "pob2_1_0_drift_loyalty_split",
        "high",
        "Loyalty bugfix in 1.0: multiple instances of 'Damage from Hits is taken from Supported "
        "Companion's Life before you' now SPLIT damage across eligible Companions rather than "
        "stacking additively.",
        "忠诚（Loyalty）在 1.0 修复：多条「击中伤害优先由受辅助伙伴生命承受」改为在符合条件的伙伴间"
        "分摊，不再加算叠加。",
    ),
    (
        "comet",
        "pob2_1_0_drift_comet_cast_time",
        "high",
        "Comet loses '+1s to Total Cast Time' and changes Base Cast Time from 1.0s -> 2.4s in 1.0 "
        "— scales cleanly with Cast Speed when self-cast and lowers Meta-Gem Trigger Energy cost "
        "from 300 (100 base + 200 total) -> 240 (-20%), while Energy generation is nerfed via the "
        "100% Ailment Threshold Energy cap & CoC hidden multiplier removal.",
        "彗星在 1.0 移除「+1 秒总施法时间」并将基础施法时间由 1.0 秒改为 2.4 秒——手施吃施法速度，"
        "元技能触发所需能量反而从 300（100 基础 + 200 总施法）降至 240（-20%），"
        "真正削弱触发频率的是产能量端（异常阈值 100% 上限与暴击施法隐藏倍率移除）。",
    ),
    (
        "lightning conduit",
        "pob2_1_0_drift_lightning_conduit",
        "high",
        "Lightning Conduit loses its Cooldown and '+1s to Total Cast Time', changes Base Cast Time "
        "from 1.0s -> 2.4s (lowering Meta-Gem Trigger Energy cost from 300 -> 240, though Energy "
        "generation is capped at 100% Ailment Threshold), and drops Lv13–20 base damage "
        "from 69–208 / 189–568 -> 49–146 / 133–398 in 1.0.",
        "导雷在 1.0 移除冷却与「+1 秒总施法时间」，基础施法时间由 1.0 秒改为 2.4 秒"
        "（元技能触发能量需求从 300 降至 240，但产能量端受异常阈值 100% 上限限制），"
        "且 13–20 级基础伤害由 69–208/189–568 降至 49–146/133–398。",
    ),
    (
        "skyfall",
        "pob2_1_0_drift_skyfall_cast_time",
        "high",
        "Skyfall loses '+1s to Total Cast Time' and changes Base Cast Time from 1.0s -> 2.4s in "
        "1.0 (scales with Cast Speed when self-cast and lowers Meta-Gem Trigger Energy cost "
        "from 300 -> 240, while Energy generation is nerfed by the 100% Ailment cap / CoC fix).",
        "天坠（Skyfall）在 1.0 移除「+1 秒总施法时间」并将基础施法时间由 1.0 秒改为 2.4 秒"
        "（手施吃施法速度且元技能触发能量需求从 300 降至 240，触发削弱主要在产能量端）。",
    ),
    (
        "grim pillars",
        "pob2_1_0_drift_grim_pillars",
        "high",
        "Grim Pillars is heavily nerfed in 1.0: creates 5 pillars (was 8), Cast Time 0.70s -> "
        "1.00s, Lv20 Eruption 99–149 -> 74–111 & Explosion 159–239 -> 128–191 Cold, AND Spell "
        "Totem Grim Pillars now spawns around the Totem rather than enemies.",
        "冷峻石柱（Grim Pillars）在 1.0 遭重削：数量 8->5、施法时间 0.70s->1.00s、"
        "20 级喷发 99–149->74–111 / 爆炸 159–239->128–191 冰伤，且法术图腾施放改为在图腾周围生成。",
    ),
    (
        "impending doom",
        "pob2_1_0_drift_impending_doom",
        "high",
        "Impending Doom now triggers Doom Blast ONLY when targets Cursed by Supported Skills are "
        "killed (previously when Curses expired) — breaks single-target curse-expiry boss DPS.",
        "末日厄运在 1.0 改为仅在被诅咒目标被击杀时触发厄运爆破（原为诅咒到期时触发），"
        "单体首领到期引爆流失效。",
    ),
    (
        "garukhan's resolve",
        "pob2_1_0_drift_garukhans_resolve",
        "high",
        "Garukhan's Resolve joins the Combo Finisher Family and now requires 12 Combo to use "
        "Supported Skills in 1.0.",
        "加鲁坎的决心在 1.0 并入连击终结家族，并要求 12 层连击方可使用受辅助技能。",
    ),
    (
        "olroth's conviction",
        "pob2_1_0_drift_olroths_conviction",
        "high",
        "Olroth's Conviction changes from '100% of Life and Mana Cost as Extra Runic Ward Cost' "
        "to a flat 'Supported Skills Cost +500 Runic Ward' in 1.0.",
        "奥尔罗斯的信念在 1.0 由「100% 生命与魔力消耗转为额外符文护卫消耗」"
        "改为固定「受辅助技能消耗 +500 符文护卫」。",
    ),
)

_POB2_1_0_CHANGED_UNIQUES: tuple[
    tuple[str, str, Literal["high", "medium", "info"], str, str], ...
] = (
    (
        "melting maelstrom",
        "pob2_1_0_drift_melting_maelstrom",
        "high",
        "Melting Maelstrom is capped at 1 active Flask Effect instance at a time in 1.0 "
        "(infinite flask stacking removed).",
        "融解漩涡在 1.0 限制同时仅能生效 1 层药剂效果（无限叠瓶失效）。",
    ),
    (
        "the taming",
        "pob2_1_0_drift_the_taming",
        "high",
        "The Taming changes Wind Skills from guaranteed all 3 Elemental Grounds to 25–50% "
        "chance each (paired with Twister damage nerf).",
        "驯服在 1.0 将风系技能必出三元素地面改为各 25–50% 几率（且旋风同步削弱）。",
    ),
    (
        "rathpith globe",
        "pob2_1_0_drift_rathpith_globe",
        "high",
        "Rathpith Globe Spell Crit Chance per 100 Max Life is slashed 3x from 3% -> 1% in 1.0 "
        "(Spell Damage 6% -> 7% per 100 Max Life, Non-Channelling Spell Life Cost 6% -> 7% of "
        "Max Life) — PoB2 0.5.5 severely overstates Rathpith Crit and understates Life Cost!",
        "拉斯皮斯球体每 100 最大生命提供的法术暴击率在 1.0 由 3% 砍至 1%（法伤 6%->7%，"
        "非引导法术额外生命消耗 6%->7%），PoB2 0.5.5 严重高估暴击率且低估生命消耗！",
    ),
    (
        "the brass dome",
        "pob2_1_0_drift_brass_dome",
        "high",
        "The Brass Dome max Elemental Resistance penalty worsens from -5% to -1% -> -10% to -5% "
        "in 1.0 (divinable) — PoB2 0.5.5 overstates Elemental Max Hit.",
        "黄铜穹顶在 1.0 的全最大元素抗性惩罚由 -5%~-1% 恶化至 -10%~-5%（可神圣洗），"
        "PoB2 0.5.5 会高估元素最大承伤。",
    ),
    (
        "blood price",
        "pob2_1_0_drift_blood_price",
        "high",
        "Blood Price is completely reworked in 1.0: grants Blood Magic, enemies in Presence have "
        ">=10% Life Reserved, and Attacks gain Added Physical Damage equal to 25–33% of Life Cost.",
        "血价在 1.0 全面重做：提供祭血术、周围敌人至少保留 10% 生命，"
        "攻击获得等同生命消耗 25–33% 的附加物伤。",
    ),
    (
        "tangletongue",
        "pob2_1_0_drift_tangletongue",
        "medium",
        "Tangletongue flat base crit is reduced from +5–8% to +4–6% in 1.0.",
        "缠舌在 1.0 的基础暴击率由 +5–8% 下调至 +4–6%。",
    ),
    (
        "the ordained",
        "pob2_1_0_drift_the_ordained",
        "medium",
        "The Ordained base crit drops +5–8% -> +3–7%, Phys 150–250% -> 100–150%, and Righteous "
        "Descent becomes 2.5s Added Attack Time (was 2s Total) in 1.0.",
        "The Ordained 基础暴击率由 +5–8% 降至 +3–7%，物理伤害由 150–250% 降至 100–150%。",
    ),
    (
        "seed of cataclysm",
        "pob2_1_0_drift_seed_of_cataclysm",
        "medium",
        "Seed of Cataclysm Spell Crit Chance drops from 30–50% -> 25–40% in 1.0.",
        "灾变之种在 1.0 的法术暴击率由 30–50% 下调至 25–40%。",
    ),
    (
        "hinekora's sight",
        "pob2_1_0_drift_hinekoras_sight",
        "medium",
        "Hinekora's Sight loses Future-Past and now grants Inevitable Attack Critical Hits + "
        "+500–1000 Accuracy/Evasion in 1.0.",
        "希涅科拉之眼在 1.0 移除未来过往，改为提供「必然攻击暴击」与 +500–1000 命中/闪避。",
    ),
    (
        "nebuloch",
        "pob2_1_0_drift_nebuloch",
        "high",
        "Nebuloch no longer consumes an Endurance Charge to guarantee Critical Hits in 1.0 — "
        "now grants 150% of Damage as Extra Chaos + 40–75% inc Crit Chance instead.",
        "星云在 1.0 不再消耗耐力球必暴，改为获得 150% 额外混沌伤与 40–75% 提高暴击率。",
    ),
    (
        "cadiro's gambit",
        "pob2_1_0_drift_cadiros_gambit",
        "high",
        "Cadiro's Gambit Diamond Arrows drop from guaranteed Crit to Lucky Crit (and Crescendo "
        "loses 60% inc Damage per chain) in 1.0.",
        "卡迪罗的豪赌在 1.0 将钻石箭必暴削弱为幸运暴击（并移除连锁增伤）。",
    ),
    (
        "trampletoe",
        "pob2_1_0_drift_trampletoe",
        "high",
        "Trampletoe 30% overkill splash no longer double-scales with damage modifiers in 1.0 "
        "(affects existing items; MS buffed 15% -> 20%).",
        "践踏之趾在 1.0 的 30% 溢出伤害不再二次吃伤害词缀缩放（追溯影响旧装备；移速 15%->20%）。",
    ),
    (
        "the adorned",
        "pob2_1_0_drift_the_adorned",
        "medium",
        "The Adorned rolls change to 13–127% for Magic Corrupted Jewels (was 0–150%) and "
        "3–29% for Rare Corrupted Jewels (was 0–75%, divinable) in 1.0.",
        "缀饰在 1.0 的数值改为魔法腐化珠宝 13–127%（原 0–150%）、稀有腐化珠宝 3–29%（原 0–75%）。",
    ),
    (
        "palm of the dreamer",
        "pob2_1_0_drift_palm_of_the_dreamer",
        "high",
        "Palm of the Dreamer now has '100% reduced Spirit' in 1.0 — reduces ONLY the Shrine "
        "Sceptre's local 100 base Spirit to 0 (-100 Spirit; Campaign +100 and other gear Spirit "
        "remain intact; PoB2 0.5.5 overstates local Sceptre Spirit by +100).",
        "梦境者之掌在 1.0 新增「精魂降低 100%」——仅削减圣坛短杖自身 100 局部基础精魂至 0"
        "（-100 精魂；剧情 +100 与其他装备精魂不受影响）。",
    ),
    (
        "sacred flame",
        "pob2_1_0_drift_sacred_flame_spirit",
        "high",
        "Sacred Flame now has '50% reduced Spirit' in 1.0 — reduces ONLY the Shrine Sceptre's "
        "local 100 base Spirit to 50 (-50 Spirit; Campaign +100 and other gear Spirit remain "
        "intact; PoB2 0.5.5 overstates local Sceptre Spirit by +50).",
        "圣焰在 1.0 新增「精魂降低 50%」——仅将圣坛短杖自身 100 局部基础精魂降至 50"
        "（-50 精魂；剧情 +100 与其他装备精魂不受影响）。",
    ),
    (
        "guiding palm of the",
        "pob2_1_0_drift_guiding_palm_spirit",
        "high",
        "Guiding Palm of the Eye/Heart/Mind now has '50% reduced Spirit' in 1.0 — reduces ONLY "
        "the Shrine Sceptre's local 100 base Spirit to 50 (-50 Spirit; Campaign +100 and other "
        "gear Spirit remain intact).",
        "指引之掌（眼/心/智）在 1.0 新增「精魂降低 50%」——仅将圣坛短杖自身 100 局部基础精魂"
        "降至 50（-50 精魂；剧情 +100 与其他装备精魂不受影响）。",
    ),
    (
        "alpha's howl",
        "pob2_1_0_drift_alphas_howl",
        "medium",
        "Alpha's Howl Spirit is nerfed from +100 -> +60 (divinable) and grants Werewolf Pack / "
        "Packleader in 1.0.",
        "狼头（Alpha's Howl）精魂在 1.0 由 +100 下调至 +60（可神圣洗）。",
    ),
    (
        "pragmatism",
        "pob2_1_0_drift_pragmatism",
        "high",
        "Pragmatism is reworked in 1.0: Maji Platemail with +17% Chaos Res (was -17%), +1–3 "
        "Charm Slots, and 'Charms cannot be used' — instead grants passive Wildwood Empowerment "
        "bonuses per equipped Charm.",
        "实用主义胸甲在 1.0 重做：+17% 混抗、+1–3 护符槽、护符无法主动触发，"
        "改为按装备护符提供常驻林地增益。",
    ),
    (
        "doedre's tenure",
        "pob2_1_0_drift_doedres_tenure",
        "medium",
        "Doedre's Tenure changes 15–25% reduced Cast Speed into +0.1s added to total Spell "
        "Cast Time in 1.0.",
        "德瑞的精神在 1.0 将 15–25% 降低施法速度改为基础施法时间 +0.1 秒。",
    ),
    (
        "coward's legacy",
        "pob2_1_0_drift_cowards_legacy",
        "high",
        "Coward's Legacy is rewritten in 1.0 to 'always considered on Low Life' + 5% Movement "
        "Speed, BUT curses you with Despair (Chaos Res penalty; Chaos deals 2x ES damage in PoE2 "
        "— solve via CI, curse immunity, or Chaos Res overcap). Note: 1.0 completely reworked "
        "Pain Attunement (removed the old 0.5.5 Full-Life penalty; now +20% more Damage for 8s "
        "when Hit on Low Life + 50% more enemy Critical Damage Bonus).",
        "懦夫之遗在 1.0 改为常驻濒血 + 5% 移速，但会让你持续受到绝望诅咒（扣减混沌抗性，PoE2 混沌对"
        "护盾双倍扣盾，需 CI/免疫诅咒/溢出混抗解决）。注：1.0 苦痛灵曲已全面重做并移除旧版满血惩罚"
        "（改为濒血受击后 8 秒总增 20% 伤害 + 敌人对你暴击伤害加成总增 50%）。",
    ),
    (
        "atziri's rule",
        "pob2_1_0_drift_atziris_rule",
        "high",
        "Atziri's Rule Mirror of Refraction can no longer create additional Projectiles from "
        "shattering Mirrors in 1.0.",
        "阿兹里之律的折射魔镜在 1.0 不再从破碎魔镜产生额外投射物。",
    ),
    (
        "olroth's resolve",
        "pob2_1_0_drift_olroths_resolve",
        "high",
        "Olroth's Resolve loses 2.5–5%/s Runic Ward regen during effect and full-Ward Guard in "
        "1.0 — now loses 50% of Current Runic Ward when effect ends to gain 200% of that amount "
        "as Guard for 10s.",
        "奥尔罗斯的决心在 1.0 移除生效期间每秒 2.5–5% 符文护卫回复与全额护卫转换，"
        "改为效果结束时失去 50% 当前符文护卫并获得该值 200% 的 10 秒护卫。",
    ),
    (
        "reverie",
        "pob2_1_0_drift_reverie",
        "medium",
        "Reverie Life Flask Recovery penalty worsens from 40–60% -> 60–70% less Life Flask "
        "Recovery in 1.0 (divinable).",
        "幻梦（Reverie）在 1.0 的生命药剂回复惩罚由总降 40–60% 恶化至 60–70%（可神圣洗）。",
    ),
    (
        "immaculate adherence",
        "pob2_1_0_drift_immaculate_adherence",
        "high",
        "Immaculate Adherence Divinity Regeneration drops 25% -> 8% of Base Divinity and maximum "
        "Divinity penalty worsens 20% -> 50% reduced per Corrupted Item Equipped in 1.0.",
        "无瑕恪守（Immaculate Adherence）在 1.0 神性回复率由 25% 降至 8%，"
        "且每件已装备腐化装备降低最大神性由 20% 恶化至 50%。",
    ),
    (
        "runeseeker's call",
        "pob2_1_0_drift_runeseekers_call",
        "high",
        "Runeseeker's Call Socketed Rune effect is halved from 200% -> 100% increased in 1.0 "
        "(and The Stars Answer Large Stars Lv20 damage drops 601–902 -> 394–592 Phys/Cold).",
        "符文追寻者召唤在 1.0 的镶嵌符文效果由 200% 砍半至 100%"
        "（且群星回应大星 20 级伤害由 601–902 降至 394–592）。",
    ),
    (
        "doryani's prototype",
        "pob2_1_0_drift_doryanis_prototype",
        "high",
        "Doryani's Prototype now imposes -20% to -40% Lightning Resistance in 1.0 and can no "
        "longer gain the cultivated Lightning Resistance modifier.",
        "多里亚尼之型在 1.0 新增 -20% 至 -40% 闪电抗性，且无法再获得培植闪电抗性词缀。",
    ),
)

_RADIUS_JEWEL_NEEDLES: tuple[str, ...] = (
    "against the darkness",
    "from nothing",
    "time-lost",
    "controlled metamorphosis",
    "heroic tragedy",
)

_NON_MARTIAL_WEAPON_TYPES: frozenset[str] = frozenset(
    {
        "wand",
        "staff",
        "sceptre",
        "focus",
        "shield",
        "tower shield",
        "crest shield",
        "round shield",
        "targe",
        "buckler",
        "quiver",
    }
)

_OFFHAND_NON_WEAPON_TYPES: frozenset[str] = frozenset(
    {
        "shield",
        "tower shield",
        "crest shield",
        "round shield",
        "targe",
        "buckler",
        "focus",
        "quiver",
    }
)

_FLAT_WEAPON_CRIT_RE = re.compile(
    r"(?im)^\s*(?:\{[^}]+\}\s*)*\+\d+(?:\.\d+)?%\s+to\s+Critical\s+Hit\s+Chance\s*$"
)
_BELT_THREE_CHARMS_RE = re.compile(
    r"(?im)(?:\+\s*3\s+charm\s+slots?|has\s+3\s+charm\s+slots?)"
)


def is_pob2_1_0_calc_drift_active(
    *,
    loaded_tree_version: str | None = None,
    has_native_1_0_data: bool | None = None,
    pob2_src_dir: Path | None = None,
) -> bool:
    """Return True until upstream PoB2 ships native 1.0 `.datc64` exports in `src/Data/`.

    Decoupled from `TreeData/1_0/tree.lua` (upstream PoB2 `#2699`/`#2707` shipped the
    1.0 passive tree ahead of 1.0 `.datc64` gems, items, uniques, and formulas).
    """
    if has_native_1_0_data is not None:
        return not bool(has_native_1_0_data)
    from poe2brain.pob.bridge import has_native_pob2_1_0_data
    from poe2brain.setup.updater import parse_version_tuple

    if loaded_tree_version:
        tree_ver = loaded_tree_version.strip()
        if tree_ver and parse_version_tuple(tree_ver)[:2] < (1, 0):
            return True
    return not has_native_pob2_1_0_data(pob2_src_dir=pob2_src_dir)


_TWO_HAND_MARTIAL_TYPES: frozenset[str] = frozenset(
    {
        "two handed mace",
        "two hand mace",
        "quarterstaff",
        "crossbow",
        "two handed sword",
        "two hand sword",
        "two handed axe",
        "two hand axe",
    }
)

_GLOVE_CRIT_DMG_RE = re.compile(r"(?im)critical\s+(?:damage\s+bonus|strike\s+multiplier)")
_QUIVER_ELE_FLAT_RE = re.compile(
    r"(?im)adds\s+\d+\s+to\s+\d+\s+(?:fire|cold|lightning)\s+damage\s+to\s+attacks"
)
_CASTER_PLUS_LEVEL_RE = re.compile(
    r"(?im)\+\d+\s+to\s+level\s+of\s+all\s+(?:(?:fire|cold|lightning|chaos|physical|minion)\s+)?spell\s+skills"
)
_CROSSBOW_RELOAD_SPEED_RE = re.compile(
    r"(?im)\d+%\s+increased\s+(?:crossbow\s+)?reload\s+speed"
)
_ITEM_QUALITY_LINE_RE = re.compile(r"(?im)^\s*Quality:\s*\+?(\d+)%?")
_RAKE_SKILL_RE = re.compile(r"(?i)\brake\b")
_BREACH_MAX_QUALITY_RE = re.compile(
    r"(?im)(?:\+\d+%\s+to\s+maximum\s+quality|essence\s+of\s+the\s+breach)"
)
_EMPOWER_SOURCE_NEEDLES: tuple[str, ...] = (
    "ancestral cry",
    "infernal cry",
    "seismic cry",
    "intimidating cry",
    "fortifying cry",
    "warcry",
    "mana tempest",
    "barrage",
    "empowered",
)

_OVERLAY_MODELED_UNIQUE_NEEDLES: frozenset[str] = frozenset(
    {
        "rathpith globe",
        "the brass dome",
        "tangletongue",
        "the ordained",
        "seed of cataclysm",
        "palm of the dreamer",
        "sacred flame",
        "guiding palm of the",
        "alpha's howl",
        "pragmatism",
        "doedre's tenure",
        "coward's legacy",
        "reverie",
        "runeseeker's call",
        "doryani's prototype",
    }
)


def _detect_pob2_1_0_calc_drift(
    sust_stats: BuildStats,
    skills_block: Mapping[str, Any] | None,
    *,
    raw_pob_stats: Mapping[str, Any] | None = None,
    items: Sequence[Mapping[str, Any]] = (),
    tree_info: Mapping[str, Any] | None = None,
    buff_provenance: Mapping[str, Sequence[str]] | None = None,
    stripped_flags: Sequence[StrippedPobFlag] = (),
    active_skill_telemetry: ActiveSkillTelemetry | None = None,
    config_input: Mapping[str, Any] | None = None,
    quality_clamped_items: Sequence[Mapping[str, Any]] = (),
    loaded_tree_version: str | None = None,
    has_native_1_0_data: bool | None = None,
    patch_overlay: str = "1.0",
    lang: str | None = None,
) -> list[UnmodeledMechanicWarning]:
    """Emit auto-disabling pre-1.0 PoB2 -> 1.0.0 calc-drift warnings (official GGG 1.0.0 PN)."""
    tree_ver = loaded_tree_version or (
        str(tree_info.get("treeVersion") or "").strip() if isinstance(tree_info, Mapping) else None
    )
    if not is_pob2_1_0_calc_drift_active(
        loaded_tree_version=tree_ver,
        has_native_1_0_data=has_native_1_0_data,
    ):
        return []

    overlay_active = str(patch_overlay or "off").strip().lower() == "1.0"
    raw_stats_map = raw_pob_stats or {}
    dot_dps = float(
        raw_stats_map.get("TotalDotDPS")
        or raw_stats_map.get("TotalDot")
        or raw_stats_map.get("FullDotDPS")
        or 0.0
    )
    sorcery_aegis_val = max(
        float(raw_stats_map.get("sharedElementalAegis") or 0.0),
        float(raw_stats_map.get("sharedAegis") or 0.0),
    )

    zh = is_zh_language(lang)

    def _loc(en_text: str, zh_text: str) -> str:
        note = _OFFICIAL_1_0_SOURCE_NOTE_ZH if zh else _OFFICIAL_1_0_SOURCE_NOTE_EN
        return _to_zh_locale(f"{zh_text} {note}", lang) if zh else f"{en_text} [{note}]"

    out: list[UnmodeledMechanicWarning] = []
    seen_codes: set[str] = set()

    def _emit(
        code: str,
        skill_or_item: str,
        severity: Literal["high", "medium", "info"],
        en_reason: str,
        zh_reason: str,
        *,
        modeled_by_overlay: bool = False,
    ) -> None:
        if code in seen_codes:
            return
        seen_codes.add(code)
        eff_sev: Literal["high", "medium", "info"] = (
            "info" if (modeled_by_overlay and overlay_active) else severity
        )
        if modeled_by_overlay and overlay_active:
            en_reason = f"[Modeled by Lua patch_1_0_overlay] {en_reason}"
            zh_reason = f"[已由 Lua patch_1_0_overlay 实时建模] {zh_reason}"
        out.append(
            UnmodeledMechanicWarning(
                code=code,
                skill_or_item=skill_or_item,
                severity=eff_sev,
                reason=_loc(en_reason, zh_reason),
            )
        )

    cfg = config_input or {}
    prov = buff_provenance or {}
    observed_skills: list[str] = []
    enabled_supports: list[str] = []
    if sust_stats.main_skill:
        observed_skills.append(sust_stats.main_skill)
    observed_skills.extend(sust_stats.active_skills)
    if isinstance(skills_block, Mapping):
        for grp in skills_block.get("socketGroups") or ():
            if not isinstance(grp, Mapping) or not grp.get("enabled", True):
                continue
            for key in ("label", "mainActiveSkillName", "mainActiveSkill", "sourceItemName"):
                val = str(grp.get(key) or "").strip()
                if val:
                    observed_skills.append(val)
            for gem in grp.get("gems") or ():
                if not isinstance(gem, Mapping) or not gem.get("enabled", True):
                    continue
                gname = str(gem.get("name") or gem.get("nameSpec") or "").strip()
                if not gname:
                    continue
                observed_skills.append(gname)
                if gem.get("isSupport"):
                    enabled_supports.append(gname)

    all_nodes_low: set[str] = {
        n.strip().lower()
        for n in (*sust_stats.keystones, *sust_stats.notables, *sust_stats.ascendancy_notables)
        if n
    }
    if isinstance(tree_info, Mapping):
        for bucket in ("keystones", "notables", "ascendancyNodes"):
            for nd in tree_info.get(bucket) or ():
                nm = (
                    str(nd.get("name") or "").strip().lower()
                    if isinstance(nd, Mapping)
                    else str(nd or "").strip().lower()
                )
                if nm:
                    all_nodes_low.add(nm)

    observed_skills_low = [s.lower() for s in observed_skills]
    item_labels: list[tuple[Mapping[str, Any], str, str]] = []
    for it in items:
        if not isinstance(it, Mapping):
            continue
        title = str(it.get("name") or it.get("title") or it.get("baseName") or "").strip()
        comb = (
            f"{it.get('name') or ''} {it.get('title') or ''} "
            f"{it.get('baseName') or ''} {it.get('type') or ''}"
        ).lower()
        item_labels.append((it, title, comb))

    # 1. Withered on Chaos Hit build (without Withering Disintegration) + exact de-inflation math
    wither_stacks: int | None = None
    for cfg_key in ("multiplierWitheredStackCount",):
        raw_v = cfg.get(cfg_key)
        if isinstance(raw_v, (int, float)) and raw_v > 0:
            wither_stacks = min(10, max(1, int(round(float(raw_v)))))
    if wither_stacks is None:
        for sf in stripped_flags:
            if "withered" in sf.flag.lower() and isinstance(sf.raw_value, (int, float)):
                if float(sf.raw_value) > 0:
                    wither_stacks = min(10, max(1, int(round(float(sf.raw_value)))))
                    break
    has_wither_source = (
        wither_stacks is not None
        or any(
            nd in s
            for s in observed_skills_low
            for nd in ("withering presence", "withering touch", "dark effigy", "chaotic freeze")
        )
        or any("wither" in k.lower() for k in prov)
        or any("wither" in nd for nd in all_nodes_low)
    )
    has_withering_disintegration = (
        "withering disintegration" in all_nodes_low or "withering collapse" in all_nodes_low
    )
    has_blackflame = any("blackflame" in comb for _, _, comb in item_labels)
    chaos_hit_signals = (
        "hexblast",
        "dark pact",
        "chaos bolt",
        "essence drain",
        "contagion",
        "profane ritual",
        "impending doom",
        "chayula",
        "original sin",
        "void",
        "chaos",
    )
    is_chaos_hit_build = (
        sust_stats.total_dps > 0.0
        and (dot_dps <= 0.0 or sust_stats.total_dps >= dot_dps)
        and (
            wither_stacks is not None
            or any(sig in s for s in observed_skills_low for sig in chaos_hit_signals)
            or any(sig in comb for _, _, comb in item_labels for sig in ("original sin", "ming's"))
            or "chayula" in (sust_stats.ascendancy_name or "").lower()
        )
    )
    if (
        has_wither_source
        and is_chaos_hit_build
        and not has_withering_disintegration
        and not has_blackflame
    ):
        eff_stacks = wither_stacks if wither_stacks is not None else 10
        deinflate_factor = 1.0 / (1.0 + 0.05 * eff_stacks)
        loss_pct = (1.0 - deinflate_factor) * 100.0
        _emit(
            "pob2_1_0_drift_withered_chaos_hit",
            f"Withered ({eff_stacks} stacks)",
            "high",
            f"1.0 rewrites Withered from +5% Chaos Damage taken to +5% Damage over Time taken "
            f"(max 10 = +50% DoT). Without the 'Withering Disintegration' keystone (which bans "
            f"all DoT), Chaos Hits gain 0% from Withered — raw PoB2 0.5.5 Chaos Hit DPS would "
            f"de-inflate by {deinflate_factor:.3f}x (-{loss_pct:.1f}% at {eff_stacks} stacks).",
            f"1.0 将死亡凋零由「承受混沌伤害提高 5%/层」改为「承受持续伤害（DoT）提高 5%/层」。"
            f"未点出「凋零瓦解（Withering Disintegration）」核心天赋（点出后无法造成 DoT）时，"
            f"混沌击中吃不到凋零增伤——未开 1.0 叠加层时 PoB2 0.5.5 混沌击中秒伤需按 "
            f"{deinflate_factor:.3f}x（{eff_stacks} 层约 -{loss_pct:.1f}%）折算。",
            modeled_by_overlay=True,
        )

    # 2. Critical Weakness (+1% flat TOTAL max 10, 8s vs 0.5.5 +0.5% BASE max 20 = +10% BASE, 4s)
    cw_stacks = cfg.get("enemyCriticalWeaknessStacks")
    has_cw = (
        bool(cfg.get("conditionEnemyCriticalWeakness"))
        or (isinstance(cw_stacks, (int, float)) and float(cw_stacks) > 0)
        or "CriticalWeakness" in prov
        or any("criticalweakness" in sf.flag.lower() for sf in stripped_flags)
        or any(
            nd in s
            for s in observed_skills_low
            for nd in ("eye of winter", "malice", "effigy of cruelty", "critical weakness")
        )
        or any("effigy of cruelty" in comb for _, _, comb in item_labels)
    )
    if has_cw:
        _emit(
            "pob2_1_0_drift_critical_weakness",
            "Critical Weakness",
            "high",
            "PoB2 0.5.5 scales Critical Weakness as +0.5% BASE Crit Chance per stack (max 20 = "
            "+10% BASE, 4s, multiplied by % inc crit), whereas 1.0 changes it to +1% FLAT TOTAL "
            "Crit Chance per stack (unscaled by % inc crit, max 10 = +10% flat total, 8s).",
            "PoB2 0.5.5 将暴击弱点按 +0.5% 基础暴击率×20 层"
            "（+10% 基础暴击并吃百分比暴击缩放，4 秒）计算；"
            "1.0 改为每层 +1% 最终总暴击率（不吃百分比缩放，上限 10 层 = +10% 固定暴击，8 秒）。",
            modeled_by_overlay=True,
        )

    # 3. Totem builds: player pays Mana/Life per Totem skill use & shared cooldowns
    totem_limit = active_skill_telemetry.totem_limit if active_skill_telemetry else 0
    totem_match = next(
        (
            s
            for s in observed_skills
            if any(
                nd in s.lower()
                for nd in ("totem", "ballista", "mortar cannon", "dark effigy")
            )
        ),
        None,
    )
    if totem_limit > 0 or totem_match is not None:
        _emit(
            "pob2_1_0_drift_totem_cost_cd",
            totem_match or f"Totem (limit {totem_limit})",
            "high",
            "PoB2 0.5.5 mana_sustainable omits 1.0's rule that the player must pay Mana/Life "
            "cost EACH time a Totem uses a skill AND Totems share your skill cooldowns "
            "(plus consume player Charges/Infusions).",
            "PoB2 0.5.5 的耗蓝续航计算未包含 1.0 新规：图腾每次施放技能都会扣除玩家自身魔力/生命，"
            "且图腾共享玩家技能冷却（并会消耗玩家能量球/灌注）。",
        )

    # 4. Non-unique Martial Weapon with legacy flat +% to Critical Hit Chance
    for it, title, _comb in item_labels:
        slot_nm = str(it.get("slot") or "")
        if not slot_nm.startswith("Weapon"):
            continue
        if str(it.get("rarity") or "").strip().upper() == "UNIQUE":
            continue
        itype = str(it.get("type") or "").strip().lower()
        bname = str(it.get("baseName") or "").strip().lower()
        if itype in _NON_MARTIAL_WEAPON_TYPES or any(
            nw in bname
            for nw in ("wand", "staff", "sceptre", "focus", "shield", "buckler", "quiver")
        ):
            continue
        raw_txt = str(it.get("raw") or "")
        if raw_txt and _FLAT_WEAPON_CRIT_RE.search(raw_txt):
            _emit(
                "pob2_1_0_drift_legacy_flat_weapon_crit",
                f"{slot_nm} ({title or bname})",
                "medium",
                "Equipped non-unique Martial Weapon has a pre-1.0 flat '+% to Critical Hit Chance' "
                "suffix (T1 +4.41–5%). New 1.0 Martial Weapons roll local '% increased Critical "
                "Hit Chance' (T1 57–66%: 5% base -> 8.3%; 13% Quarterstaff -> 21.58% local weapon "
                "crit only — tree & Jewels lost most % inc Crit Chance).",
                "当前非传奇军用武器带有 1.0 前的固定「+% 暴击率」后缀。"
                "1.0 新掉落/制作武器改为局部「% 提高暴击率」（T1 57–66%）："
                "5% 基底由 10% 降至 8.3%，13% 节杖由 17% 升至 21.58%"
                "（仅限武器局部暴击，天赋树与珠宝大幅削减百分比暴击率）。",
            )
            break

    # 5. Radius Jewels (-30% radius = -51% area, retroactive)
    for it, title, comb in item_labels:
        slot_nm = str(it.get("slot") or "")
        raw_low = str(it.get("raw") or "").lower()
        is_radius_jewel = any(nd in comb or nd in raw_low for nd in _RADIUS_JEWEL_NEEDLES) or (
            ("jewel" in slot_nm.lower() or "jewel" in comb) and "in radius" in raw_low
        )
        if is_radius_jewel:
            atd_extra = (
                " Against the Darkness Spirit per Notable (CN '核心天赋', NOT Keystones) "
                "also drops +8–12 -> +6–8."
                if "against the darkness" in comb or "against the darkness" in raw_low
                else ""
            )
            _emit(
                "pob2_1_0_drift_radius_jewel_shrink",
                title or slot_nm or "Radius Jewel",
                "high",
                "All Radius Jewels suffer a retroactive 30% reduced radius (-51% circle area) "
                f"in 1.0 (affects existing & Unique jewels) — PoB2 0.5.5 counts nodes outside "
                f"the 1.0 circle.{atd_extra}",
                "1.0 所有范围珠宝半径追溯性缩小 30%（覆盖面积减少 51%，影响旧装备与传奇），"
                "PoB2 0.5.5 会多算圈外天赋点（对抗黑暗核心天赋精魂也由 +8–12 降至 +6–8）。",
                modeled_by_overlay=True,
            )
            break

    # 6. Witchhunter Sorcery Ward (32,000 -> 5,000 Elemental/Shared Aegis cap; NOT Runic Ward)
    asc_wh_low = (sust_stats.ascendancy_name or "").strip().lower()
    if (
        "sorcery ward" in all_nodes_low
        or "obsessive rituals" in all_nodes_low
        or any("sorcery ward" in s for s in observed_skills_low)
        or (
            sorcery_aegis_val > 5000.0
            and ("witchhunter" in asc_wh_low or "witch hunter" in asc_wh_low)
        )
    ):
        _emit(
            "pob2_1_0_drift_sorcery_ward",
            "Sorcery Ward",
            "high",
            "Witch Hunter Sorcery Ward max Elemental Barrier (sharedElementalAegis — distinct "
            "from Runic Ward) is slashed from 32,000 -> 5,000 (-84%) in 1.0 — PoB2 0.5.5 EHP "
            "severely overstates Sorcery Ward tankiness.",
            "猎巫人「法术结界」最大元素屏障上限（sharedElementalAegis，不同于符文护卫 Runic Ward）"
            "在 1.0 由 32,000 砍至 5,000（-84%），PoB2 0.5.5 面板有效生命严重高估。",
            modeled_by_overlay=True,
        )

    # 7. Infernalist Beidat (25% -> 33% Life Reserved each; all 3 = 99%) & Altered Flesh
    beidat_nodes = [
        nm
        for nm in ("beidat's gaze", "beidat's hand", "beidat's will")
        if nm in all_nodes_low
    ]
    if beidat_nodes:
        cnt = len(beidat_nodes)
        sev_b: Literal["high", "medium"] = "high" if cnt >= 2 else "medium"
        _emit(
            "pob2_1_0_drift_infernalist_beidat",
            f"Infernalist Beidat ({cnt}/3 nodes)",
            sev_b,
            f"Infernalist Beidat's Gaze/Hand/Will Life Reservation increases from 25% -> 33% each "
            f"in 1.0 ({cnt} allocated = {cnt * 25}% -> {cnt * 33}% Life Reserved; all 3 = 99%!).",
            f"狱术士贝达特三连节点生命保留由各 25% 上调至各 33%（当前已点 {cnt} 个："
            f"{cnt * 25}% -> {cnt * 33}% 生命保留；三连合计 99% 生命保留！）。",
            modeled_by_overlay=True,
        )
        if cnt >= 3:
            _emit(
                "pob2_1_0_anti_synergy_triple_beidat_99",
                "Infernalist 3x Beidat (99% Life Reserved)",
                "high",
                "LETHAL 1.0 ALERT: All 3 Beidat nodes (Gaze + Hand + Will) now reserve 99% of "
                "Maximum Life (3 x 33%), leaving only 1% unreserved Life (instant rip to Bleed, "
                "Poison, or ES bypass!). Stop at 2 Beidat nodes (66% reserved -> 34% unreserved) "
                "for safe permanent Auto-Low-Life (<=35%).",
                "致命 1.0 警报：同时点满贝达特三连（凝视+之手+意志）在 1.0 会保留 99% 最大生命"
                "（3 x 33%），仅剩 1% 血量（流血/中毒/穿透护盾即秒杀！）。"
                "建议停在 2 个节点（保留 66% -> 剩余 34% 自动常驻濒血）。",
            )
    if "altered flesh" in all_nodes_low:
        _emit(
            "pob2_1_0_drift_altered_flesh",
            "Altered Flesh",
            "medium",
            "Infernalist Altered Flesh changes from 20% Physical taken as Chaos to 15% Physical "
            "taken as Fire in 1.0 (Chayula's Gift gains 20% Phys as Chaos).",
            "狱术士「异化血肉」在 1.0 由 20% 物转混沌改为 15% 物转火焰"
            "（夏乌拉之赐获得 20% 物转混沌）。",
        )

    # 8. Gas Cloud Ignite auto-detonate removal, Radiant Grief full rework & Necrotic Poison
    gas_match = next(
        (s for s in observed_skills if any(nd in s.lower() for nd in ("gas arrow", "gas grenade"))),
        None,
    )
    has_radiant_grief = any("radiant grief" in comb for _, _, comb in item_labels)
    if gas_match is not None or has_radiant_grief:
        rg_extra_en = (
            " Radiant Grief itself is fully reworked in 1.0: it NO LONGER ignites enemies in "
            "Presence for 200 base Fire — now grants 'Radiance' skill + Light Radius -> Ignite "
            "Mag/Radiance AoE + +30–50 Life (Runemastered lost 30–50% inc Ignite Mag)."
            if has_radiant_grief
            else ""
        )
        rg_extra_zh = (
            "「光辉哀伤」本身在 1.0 也已全面重做：不再点燃周围敌人，改为赋予 Radiance 技能"
            "并将光照范围转化为点燃幅度与技能范围（+30–50 生命）。"
            if has_radiant_grief
            else ""
        )
        _emit(
            "pob2_1_0_drift_gas_cloud_ignite",
            f"{gas_match or 'Gas Cloud'} + Radiant Grief" if has_radiant_grief else str(gas_match),
            "high",
            "Gas Clouds NO LONGER detonate when touching Ignited enemies in 1.0 (requires manual "
            f"detonator or Necrotic Poison cloud play).{rg_extra_en}",
            "1.0 毒气云不再在接触被点燃敌人时自动引爆"
            f"（需手动引爆或改走坏死中毒云）。{rg_extra_zh}",
        )

    necrotic_match = next(
        (
            s
            for s in observed_skills
            if any(nd in s.lower() for nd in ("gas arrow", "plague bearer", "gas grenade"))
        ),
        None,
    ) or next(
        (
            title or comb
            for _, title, comb in item_labels
            if "splinter of lorrata" in comb or "quatl's molt" in comb
        ),
        None,
    )
    if necrotic_match is not None:
        _emit(
            "pob2_1_0_drift_necrotic_poison",
            str(necrotic_match),
            "medium",
            "1.0 introduces Necrotic Poison (ignores max Poison stack limit) and caps Gas Clouds "
            "at 1 single Necrotic Poison per target while in cloud (no repeat cloud stacking). "
            "Plague Bearer is unscalable and inflicts Necrotic Poison; Splinter of Lorrata makes "
            "your Poisons Necrotic (instead of infinite regular stacks).",
            "1.0 新增「坏死中毒（Necrotic Poison）」（不计入最大中毒层数上限），"
            "并限制毒气云对同一目标仅施加 1 层坏死中毒（不再重复叠毒）；"
            "瘟疫使徒不可缩放且施加坏死中毒。",
        )

    # 9. Removed / deleted / converted 1.0 supports
    removed_hits: list[str] = []
    for sup in enabled_supports:
        low = sup.lower().strip()
        if low in _POB2_1_0_REMOVED_SUPPORTS:
            removed_hits.append(f"{sup} ({_POB2_1_0_REMOVED_SUPPORTS[low]})")
    if removed_hits:
        _emit(
            "pob2_1_0_drift_removed_support",
            ", ".join(removed_hits[:3]),
            "high",
            f"Equipped support gem(s) removed/deleted/converted in 1.0: {'; '.join(removed_hits)}.",
            f"已装备的辅助宝石在 1.0 移除、删除或转换：{'; '.join(removed_hits)}。",
        )

    # 10. Reworked 1.0 supports & skills
    all_skill_and_sup = [*enabled_supports, *observed_skills]
    for needle, code, sev_s, en_msg, zh_msg in _POB2_1_0_CHANGED_SUPPORTS:
        matched_lbl = next((s for s in all_skill_and_sup if needle in s.lower()), None)
        if matched_lbl is not None:
            if code == "pob2_1_0_drift_rakiatas_flow":
                has_empower = any(
                    ep in s for s in observed_skills_low for ep in _EMPOWER_SOURCE_NEEDLES
                ) or any(ep in nd for nd in all_nodes_low for ep in _EMPOWER_SOURCE_NEEDLES)
                if not has_empower:
                    linked_active = sust_stats.main_skill or "non-Empowered skill"
                    if isinstance(skills_block, Mapping):
                        for grp in skills_block.get("socketGroups") or ():
                            if not isinstance(grp, Mapping) or not grp.get("enabled", True):
                                continue
                            g_list = [
                                g
                                for g in (grp.get("gems") or ())
                                if isinstance(g, Mapping) and g.get("enabled", True)
                            ]
                            if any(
                                "rakiata's flow"
                                in str(g.get("name") or g.get("nameSpec") or "").lower()
                                for g in g_list
                            ):
                                act_g = next(
                                    (
                                        str(g.get("name") or g.get("nameSpec") or "").strip()
                                        for g in g_list
                                        if not g.get("isSupport")
                                        and "rakiata's flow"
                                        not in str(g.get("name") or g.get("nameSpec") or "").lower()
                                    ),
                                    None,
                                )
                                if act_g:
                                    linked_active = act_g
                                break
                    en_msg = (
                        f"Rakiata's Flow is linked to '{linked_active}' with no Empower source "
                        "detected — 1.0 restricts Rakiata's Flow to Empowered Spells or Attacks "
                        "ONLY (pivot to an Empower rotation, Invoker Sunder my Enemies..., or "
                        "The Pandemonius vs Frozen; PoB2 0.5.5 still inverts resists on all hits)."
                    )
                    zh_msg = (
                        f"拉基亚塔的流光（Rakiata's Flow）链接在未检测到强化来源的"
                        f"「{linked_active}」上——1.0 锁死仅辅助强化法术或攻击"
                        "（请改用强化循环、祈求者暴击无视抗或 The Pandemonius 冰冻反抗；"
                        "PoB2 0.5.5 仍会对非强化技能生效）。"
                    )
            _emit(code, matched_lbl, sev_s, en_msg, zh_msg)

    rake_match = next(
        (s for s in observed_skills if _RAKE_SKILL_RE.search(s)),
        None,
    )
    if rake_match is not None:
        _emit(
            "pob2_1_0_drift_rake_bleed",
            rake_match,
            "high",
            "Rake loses '100% more Magnitude of Bleeding Inflicted' in 1.0 (offsetting the "
            "global 15% -> 30% Bleed buff) and shifts from 0.4s Total Attack Time -> 0.4s Added "
            "Attack Time (Quality buffed to up to 40% more damage by distance travelled).",
            "斜掠（Rake）在 1.0 移除「100% 总增流血幅度」（抵消全局流血翻倍），"
            "并将 0.4 秒总攻击时间改为 0.4 秒附加攻击时间（品质加强至最高 40% 距离总增伤害）。",
        )

    # Channelling skills whose cost now scales with Attack Speed (1.0 bugfix)
    chan_match = next(
        (
            s
            for s in observed_skills
            if any(
                nd in s.lower()
                for nd in ("gathering storm", "perfect strike", "shield charge", "oil barrage")
            )
        ),
        None,
    )
    if chan_match is not None:
        _emit(
            "pob2_1_0_drift_channel_as_cost",
            chan_match,
            "medium",
            f"1.0 fixes {chan_match} channelling cost to scale with Attack Speed — high-AS "
            "setups will drain substantially more Mana than PoB2 0.5.5 reports.",
            f"1.0 修复 {chan_match} 持续引导消耗随攻速缩放，高攻速构筑实际耗蓝远高于 PoB2 0.5.5。",
        )

    # 11. Aldur's Legacy Socket-Bound / same-name Unique ban & Rune of Liberation / Belt +3 Charm
    for it, title, comb in item_labels:
        rarity = str(it.get("rarity") or "").strip().upper()
        runes = [str(r or "").strip() for r in (it.get("runes") or ())]
        raw_low = str(it.get("raw") or "").lower()
        if (
            any("legacy of " in r.lower() for r in runes)
            or "legacy of hoghunt" in raw_low
            or "legacy of wanderlust" in raw_low
            or "legacy of ascetic" in raw_low
            or "runeseeker's call" in comb
            or "aldur's legacy" in comb
            or "aldur's legacies" in comb
        ):
            same_name_hint = (
                " Aldur's Legacy Runes can NO LONGER be socketed into the same Unique that "
                "created them."
                if rarity == "UNIQUE"
                else ""
            )
            _emit(
                "pob2_1_0_drift_aldurs_legacies",
                title or ", ".join(runes[:2]) or "Aldur's Legacy",
                "medium",
                f"1.0 restricts Aldur's Legacy Runes (now Socket-Bound — banned in Martial "
                f"Artist Runic Meridian Tattoos):{same_name_hint} Legacy of Runeseeker's Call "
                "75% -> 65% (Runeseeker's Call Wand 200% -> 100%), Legacy of Hoghunt +5% -> +3% "
                "crit, Legacy of Wanderlust -> 66% reduced Slowing Potency.",
                "1.0 调整奥尔杜遗产（Aldur's Legacy）符文（新增插槽绑定，禁止镶入武道家经脉纹身）："
                "禁止再镶嵌回原传奇装备，符文追寻者召唤魔杖 200%->100%（遗产符文 75%->65%），"
                "猪猎遗产暴击 +5%->+3%，旅途遗产改为减速效能降低 66%。",
            )
            break

    for it, title, _comb in item_labels:
        slot_nm = str(it.get("slot") or "")
        raw_txt = str(it.get("raw") or "")
        runes_low = " ".join(str(r or "").lower() for r in (it.get("runes") or ()))
        if (
            (slot_nm == "Belt" and _BELT_THREE_CHARMS_RE.search(raw_txt))
            or "liberation rune" in runes_low
            or "rune of liberation" in runes_low
            or "swift alloy" in raw_txt.lower()
        ):
            _emit(
                "pob2_1_0_drift_charm_slots_liberation",
                title or slot_nm or "Charm Slots / Rune of Liberation",
                "info",
                "1.0 raises max Charm Slots 3 -> 6, BUT Belt implicits drop +1–3 -> +1–2 Charm "
                "Slots, Swift Alloy loses Flask Charges/s on Belts, and Rune of Liberation "
                "(renamed from Rune of Acrobatics) grants +1 Charm Slot in a Weapon socket.",
                "1.0 护符上限升至 6 槽，但腰带基底由 +1–3 砍至 +1–2 槽，"
                "迅捷合金移除腰带每秒药剂充能，"
                "解放符文（Rune of Liberation）需占武器插槽提供 +1 护符槽。",
                modeled_by_overlay=True,
            )
            break

    # 12. Reworked 1.0 Uniques
    for needle, code, sev_u, en_msg, zh_msg in _POB2_1_0_CHANGED_UNIQUES:
        matched_u = next(
            (title or needle for _, title, comb in item_labels if needle in comb),
            None,
        )
        if matched_u is not None:
            _emit(
                code,
                matched_u,
                sev_u,
                en_msg,
                zh_msg,
                modeled_by_overlay=(needle in _OVERLAY_MODELED_UNIQUE_NEEDLES),
            )

    # 13. Targes -> Parry & Dual Wield avg AS & Max Charges
    weapon_1 = next(
        (it for it, _, _ in item_labels if str(it.get("slot") or "") == "Weapon 1"), None
    )
    weapon_2 = next(
        (it for it, _, _ in item_labels if str(it.get("slot") or "") == "Weapon 2"), None
    )
    if weapon_2 is not None:
        w2_type = str(weapon_2.get("type") or "").strip().lower()
        w2_base = str(weapon_2.get("baseName") or "").strip().lower()
        w2_title = str(weapon_2.get("name") or weapon_2.get("baseName") or "Weapon 2").strip()
        if (
            "targe" in w2_base
            or "round shield" in w2_base
            or w2_type in ("targe", "round shield")
        ) and (
            any("raise shield" in s for s in observed_skills_low)
            or any("parry" in s for s in observed_skills_low)
        ):
            _emit(
                "pob2_1_0_drift_round_shield_parry",
                w2_title,
                "medium",
                "1.0 splits Shields into Tower Shields / Crest Shields / Targes: Targes now "
                "grant 'Parry' instead of 'Raise Shield' (both scale levels 1–20; Parry gains "
                "Added Phys from both Armour and Evasion).",
                "1.0 盾牌三分（塔盾 / 纹章盾 / 轻圆盾 Targes）：轻圆盾改为赋予「招架（Parry）」"
                "而非「举盾」（均随 1–20 级缩放）。",
                modeled_by_overlay=True,
            )
        elif (
            weapon_1 is not None
            and w2_type not in _OFFHAND_NON_WEAPON_TYPES
            and not any(oh in w2_base for oh in ("shield", "targe", "buckler", "focus", "quiver"))
        ):
            _emit(
                "pob2_1_0_drift_dual_wield_as",
                f"Dual Wield ({weapon_1.get('baseName') or 'Weapon 1'} + {w2_title})",
                "info",
                "1.0 Dual Wield simultaneous-hit attacks always use the AVERAGE Attack Speed of "
                "both weapons and deal two separate hits (offhand stat-stick AS tricks removed).",
                "1.0 双持同时击中攻击固定取两把武器的平均攻速"
                "并造成两次独立击中（副手白板拉攻速失效）。",
            )

    if "embrace the night" in all_nodes_low:
        _emit(
            "pob2_1_0_drift_embrace_the_night",
            "Embrace the Night",
            "high",
            "Embrace the Night enforces 'You have no Spirit' — strictly mutually exclusive with "
            "Blink (60 Spirit), Ghost Dance (30 Spirit), Heralds (30 Spirit each), and all Spirit "
            "reservations — in exchange for 100 + 10/level Nightguard (1,000 at Lv90) reserving "
            "incoming damage for 5s before Life/ES.",
            "拥抱黑夜（Embrace the Night）强制「你没有精魂」——与闪现（60 精魂）、鬼舞（30 精魂）、"
            "捷光环（各 30 精魂）等所有精魂保留严格互斥——换取 100+10/级夜卫（90 级 1,000）"
            "在 5 秒内优先保留所受伤害。",
            modeled_by_overlay=True,
        )

    if "pain attunement" in all_nodes_low:
        _emit(
            "pob2_1_0_drift_pain_attunement",
            "Pain Attunement",
            "high",
            "Pain Attunement is completely reworked in 1.0: 'Deal 20% more Damage for 8 seconds "
            "when you are Hit by an Enemy when on Low Life' AND 'Hits against you have 50% more "
            "Critical Damage Bonus' (removed 0.5.5 Full-Life -30% / Low-Life +30% Crit Dmg).",
            "苦痛灵曲在 1.0 全面重做：濒血被敌人击中后 8 秒总增 20% 伤害，"
            "且敌人对你暴击伤害加成总增 50%（移除 0.5.5 满血/濒血暴伤词缀）。",
            modeled_by_overlay=True,
        )

    # 13b. 50% Item Quality Cap (post/683: item quality > 50% clamped to 50%)
    over_quality_items: list[str] = []
    for cl in quality_clamped_items:
        if isinstance(cl, Mapping):
            slot_lbl = str(cl.get("slot") or "Item")
            nm_lbl = str(cl.get("name") or "")
            orig_q = cl.get("originalQuality")
            over_quality_items.append(
                f"{slot_lbl} ({nm_lbl}: {orig_q}% -> 50%)"
                if nm_lbl
                else f"{slot_lbl} ({orig_q}% -> 50%)"
            )
    if not over_quality_items:
        for it, title, _comb in item_labels:
            q_val = 0
            raw_q = it.get("quality")
            if isinstance(raw_q, (int, float)) and not isinstance(raw_q, bool):
                q_val = int(raw_q)
            if q_val <= 50:
                m_q = _ITEM_QUALITY_LINE_RE.search(str(it.get("raw") or ""))
                if m_q:
                    q_val = max(q_val, int(m_q.group(1)))
            if q_val > 50:
                slot_nm = str(it.get("slot") or "Item")
                over_quality_items.append(f"{slot_nm} ({title or slot_nm}: {q_val}% -> 50%)")
    if over_quality_items:
        _emit(
            "pob2_1_0_drift_quality_cap_50",
            ", ".join(over_quality_items[:3]),
            "medium",
            f"1.0 enforces a 50% cap on item Quality (clamped {'; '.join(over_quality_items[:4])}; "
            "external skill quality grants such as Gemling remain unaffected).",
            f"1.0 将装备品质上限封顶为 50%（已钳位 {'、'.join(over_quality_items[:4])}；"
            "宝石林等外部技能品质加成不受影响）。",
            modeled_by_overlay=True,
        )

    if any(k in prov for k in ("PowerCharges", "FrenzyCharges", "EnduranceCharges")) or any(
        k in cfg and cfg[k]
        for k in ("usePowerCharges", "useFrenzyCharges", "useEnduranceCharges")
    ):
        _emit(
            "pob2_1_0_drift_max_charges",
            "Charges (Power/Frenzy/Endurance)",
            "medium",
            "1.0 removes all '+1 Maximum Charge' passives from the tree (old '+2' Notables -> +1) "
            "and strips Gemling 20% charge-retention gem quality; verify max Charge assumptions.",
            "1.0 移除天赋树所有 +1 最大能量球小点（原 +2 大点砍至 +1）并削弱宝石林不消耗球品质，"
            "请核对 PoB2 中的最大能量球层数假设。",
        )

    # 14. Item affix & base-type 1.0 reworks (Caster +Level Prefix, 2H 1.3x/-9%, Glove Crit,
    #     Quiver Ele Flat, Fox Idol Body Armour, Socket-Bound Tattoos, Crossbow reload 2x fix,
    #     Sanctification 78-122%, Companion caps)
    for it, title, _comb in item_labels:
        slot_nm = str(it.get("slot") or "")
        itype = str(it.get("type") or "").strip().lower()
        bname = str(it.get("baseName") or "").strip().lower()
        raw_txt = str(it.get("raw") or "")
        raw_low = raw_txt.lower()
        runes_low = [str(r or "").strip().lower() for r in (it.get("runes") or ())]

        if (
            itype in ("wand", "staff", "focus")
            or any(c in bname for c in ("wand", "staff", "focus"))
        ) and (
            _CASTER_PLUS_LEVEL_RE.search(raw_txt) or "increased spell damage" in raw_low
        ):
            _emit(
                "pob2_1_0_drift_caster_weapon_prefix",
                f"{slot_nm} ({title or bname})",
                "high",
                "1.0 moves Caster Weapon/Focus '+Level of Spell Skills' from Suffix -> Prefix and "
                "lowers caps (Staff +4 all / +5 tag, Wand +3 all / +4 tag, Focus +1 all), while "
                "converting '% increased Spell/Type Damage' Prefixes to '% More Damage' "
                "(values TBD).",
                "1.0 将法杖/魔杖/法器「+法术等级」由后缀移至前缀并下调上限"
                "（法杖 +4/+5、魔杖 +3/+4、法器 +1），"
                "同时将前缀百分比法伤/元素伤改为「% 总增伤害」。",
            )
        if slot_nm.startswith("Weapon") and (
            itype in _TWO_HAND_MARTIAL_TYPES
            or any(
                th in bname
                for th in ("quarterstaff", "crossbow", "maul", "greathammer", "greatclub")
            )
        ):
            _emit(
                "pob2_1_0_drift_two_hand_rebalance",
                f"{slot_nm} ({title or bname})",
                "medium",
                "1.0 rebalances 2H Martial Weapons (Quarterstaves, 2H Maces, Crossbows) from "
                "~1.4x -> ~1.3x 1H base damage and lowers 2H Phys/Ele Added Damage explicits "
                "by 9%.",
                "1.0 将双手军用武器（节杖、双手锤、弩）基准伤害由约 1.4x 回调至 1.3x 单手，"
                "且双手物理/元素点伤显性词缀下调 9%。",
            )
        if (itype == "crossbow" or "crossbow" in bname) and (
            _CROSSBOW_RELOAD_SPEED_RE.search(raw_txt)
            or any("reload" in nd for nd in all_nodes_low)
            or any(
                "rapid shot" in s or "galvanic" in s or "shockburst" in s
                for s in observed_skills_low
            )
        ):
            _emit(
                "pob2_1_0_drift_crossbow_reload_fix",
                f"{slot_nm} ({title or bname})",
                "medium",
                "1.0 fixes a bug where Crossbow 'increased Reload Speed' applied 2x its intended "
                "benefit — real reload throughput on high-reload-speed builds drops vs 0.5.5.",
                "1.0 修复弩「提高装填速度」生效 2 倍的漏洞，高装填速度构筑实战装填效率低于 0.5.5。",
            )
        if slot_nm == "Gloves" and _GLOVE_CRIT_DMG_RE.search(raw_txt):
            _emit(
                "pob2_1_0_drift_glove_crit_swap",
                f"Gloves ({title or bname})",
                "medium",
                "1.0 REMOVES Critical Damage Bonus from Gloves and replaces it with Critical Hit "
                "Chance — legacy Gloves with Crit Damage Bonus cannot be rolled on new 1.0 bases.",
                "1.0 移除手套「暴击伤害加成」词缀并改为可掷出「暴击率」。",
            )
        if (itype == "quiver" or "quiver" in bname) and _QUIVER_ELE_FLAT_RE.search(raw_txt):
            _emit(
                "pob2_1_0_drift_quiver_ele_flat",
                f"{slot_nm} ({title or bname})",
                "medium",
                "1.0 REMOVES flat Fire/Cold/Lightning Added Damage to Attacks (Cremating / "
                "Entombing / Electrocuting) from Quivers and trims T1 Bow Dmg (51–58% -> 41–45%) "
                "& Proj Speed (42–46% -> 36–40%).",
                "1.0 移除箭袋火焰/冰霜/闪电攻击点伤前缀，"
                "并下调 T1 弓伤（51–58%->41–45%）与投射物速度。",
            )
        has_wisdom_of_the_maji = "wisdom of the maji" in all_nodes_low
        if (
            slot_nm == "Body Armour"
            and ("fox idol" in runes_low or "fox idol" in raw_low)
            and not has_wisdom_of_the_maji
        ):
            _emit(
                "pob2_1_0_drift_fox_idol_body",
                f"Body Armour Fox Idol ({title or bname})",
                "medium",
                "1.0 changes Fox Idol so non-Shaman builds (without Wisdom of the Maji) NO LONGER "
                "gain Fox Idol's own Bonded Modifier (+5% to Quality of all Skills) when socketed "
                "into Body Armour (other Idols in the same Body Armour still receive their Bonded "
                "modifiers).",
                "1.0 修改狐狸雕像镶入胸甲时对非萨满构筑（未点出马吉之智）不再触发自身的羁绊词缀"
                "（全技能品质 +5%），但同件胸甲中其余雕像仍可正常触发羁绊词缀。",
                modeled_by_overlay=True,
            )
        if "breach ring" in bname and (
            _BREACH_MAX_QUALITY_RE.search(raw_txt)
            or (
                isinstance(it.get("quality"), (int, float))
                and not isinstance(it.get("quality"), bool)
                and int(it.get("quality") or 0) > 50
            )
        ):
            _emit(
                "pob2_1_0_anti_synergy_breach_ring_essence",
                f"{slot_nm} ({title or bname})",
                "medium",
                "CRAFTING ANTI-SYNERGY: Applying Essence of the Breach (+20% Maximum Quality "
                "Fractured Prefix) to a Breach Ring (40% native cap) wastes 10% quality + a "
                "Prefix & Fracture slot because 1.0 hard-caps on-item Quality at 50% (reach 50% "
                "on Breach Rings with a single +10% Vaal Catalysing Infuser instead; save Essence "
                "of the Breach for non-Breach Rings/Amulets).",
                "制作反联动警告：对裂隙戒指（原生上限 40%）使用裂隙精华（+20% 最大品质断裂前缀）"
                "会被 1.0 的 50% 装备品质硬上限截断，白白浪费 10% 品质、1 个前缀与断裂位"
                "（裂隙戒直接拍 +10% 瓦尔催化注能器即可满 50%，裂隙精华留给非裂隙戒指/项链）。",
            )
        if "sanctified" in raw_low:
            _emit(
                "pob2_1_0_drift_sanctification_range",
                f"{slot_nm} ({title or bname})",
                "info",
                "1.0 fixes Sanctification modifier scaling roll range to 78%–122% (was bugged at "
                "80%–120% in 0.5.5).",
                "1.0 修复圣化（Sanctification）词缀数值缩放范围为 78%–122%"
                "（0.5.5 曾错误限制在 80%–120%）。",
            )
        if any(r == "astrid's creativity" or r.startswith("legacy of ") for r in runes_low) and (
            "martial artist" in (sust_stats.ascendancy_name or "").lower()
            or "runic meridian" in " ".join(all_nodes_low)
        ):
            _emit(
                "pob2_1_0_drift_socket_bound_tattoo",
                f"Socket-Bound Rune ({title or slot_nm})",
                "high",
                "1.0 makes Aldur's Legacy Runes and Astrid's Creativity 'Socket-Bound' — they "
                "CANNOT be socketed into Martial Artist Runic Meridian Tattoos "
                "(reclaim via /reclaimsocketboundtattooedrunes).",
                "1.0 将奥尔杜遗产符文与 Astrid's Creativity 设为「插槽绑定（Socket-Bound）」，"
                "不可再镶入武道家经脉纹身槽位。",
                modeled_by_overlay=True,
            )

    if any(
        ("companion" in s or "tame beast" in s) and "hellhound" not in s
        for s in observed_skills_low
    ):
        _emit(
            "pob2_1_0_drift_companion_caps",
            "Companion",
            "medium",
            "1.0 fixes Companion defensive caps to 75% base Max Resistances (was 90% — 2.5x "
            "elemental damage taken) and 50% base Max Block (was 100%), with a dedicated 15s "
            "Companion revival timer (vs 7.5s for non-Companion Minions; Loyal Hellhound is no "
            "longer a Companion; consider the new Emergency Aid Keystone).",
            "1.0 修复伙伴基础最大抗性上限为 75%（原 90%，元素承伤 2.5 倍）、基础最大格挡上限为 "
            "50%（原 100%），且伙伴独立复活计时为 15 秒（普通召唤物 7.5 秒；"
            "忠诚地狱犬不再占用伙伴；可搭配新基石「紧急救助 Emergency Aid」）。",
        )

    # 14a. Verified 1.0 Anti-Synergy Checks:
    #      - Coward's Legacy + Pain Attunement without Crit Immunity (HC rip alert!)
    #      - Pragmatism + Legacy of Elevore / Mind Phylacteries / Bijouborne / Shaman Sacred Flow
    custom_mods_low = str(cfg.get("customMods") or "").lower()
    has_cowards_legacy = any("coward's legacy" in comb for _, _, comb in item_labels)
    has_pain_attunement = (
        "pain attunement" in all_nodes_low or "pain attunement" in custom_mods_low
    )
    has_crit_immunity = (
        any("the brass dome" in comb for _, _, comb in item_labels)
        or any(
            "take no extra damage from critical" in str(it.get("raw") or "").lower()
            for it, _, _ in item_labels
        )
        or "take no extra damage from critical" in custom_mods_low
        or float(raw_stats_map.get("CritExtraDamageTaken") or 0.0) <= -100.0
    )
    if has_cowards_legacy and has_pain_attunement and not has_crit_immunity:
        _emit(
            "pob2_1_0_anti_synergy_cowards_pain_attunement",
            "Coward's Legacy + Pain Attunement (No Crit Immunity)",
            "high",
            "HC RIP ALERT: Coward's Legacy (permanent Low Life + self-Despair -Chaos Res) paired "
            "with reworked 1.0 Pain Attunement ('Hits against you have 50% more Critical Damage "
            "Bonus') WITHOUT Critical Hit Immunity invites sudden one-shots! Add Crit Immunity "
            "(The Brass Dome, Gemling Red Gem Studded, or Smith of Kitava) or drop "
            "Pain Attunement.",
            "专家模式暴毙警报：懦夫之遗（常驻濒血 + 自挂绝望降混抗）搭配 1.0 重做苦痛灵曲"
            "（「敌人对你的击中拥有 50% 总增暴击伤害加成」）且缺少暴击免疫极易瞬间暴毙！"
            "请补充暴击免疫（黄铜穹顶、古灵红辅、奇塔弗工匠）或洗掉苦痛灵曲。",
        )

    has_pragmatism_item = any(
        "pragmatism" in comb or "charms cannot be used" in str(it.get("raw") or "").lower()
        for it, _, comb in item_labels
    )
    if has_pragmatism_item:
        prag_conflicts: list[str] = []
        if any(
            "legacy of elevore" in comb
            or "legacy of elevore" in str(it.get("raw") or "").lower()
            or any("legacy of elevore" in str(r or "").lower() for r in (it.get("runes") or ()))
            for it, _, comb in item_labels
        ):
            prag_conflicts.append("Legacy of Elevore (auto-use Charm on Deflect bricked)")
        if "mind phylacteries" in all_nodes_low:
            prag_conflicts.append("Mind Phylacteries (Ritualist active-Charm trigger bricked)")
        if any(
            "bijouborne" in comb or "bijouborne" in str(it.get("raw") or "").lower()
            for it, _, comb in item_labels
        ):
            prag_conflicts.append("Bijouborne (active-Charm trigger bricked)")
        if "wisdom of the maji" in all_nodes_low and any(
            any("rune of liberation" in str(r or "").lower() for r in (it.get("runes") or ()))
            for it, _, _ in item_labels
        ):
            prag_conflicts.append("Rune of Liberation Shaman-Bonded Charm charge recovery")
        equipped_charms_cnt = sum(
            1 for it, _, _ in item_labels if str(it.get("slot") or "").startswith("Charm")
        )
        if "sacred flow" in all_nodes_low and equipped_charms_cnt > 0:
            prag_conflicts.append(
                f"Shaman Sacred Flow ({equipped_charms_cnt} equipped Charm(s) forfeit "
                f"-{equipped_charms_cnt * 40} base Spirit)"
            )
        if prag_conflicts:
            conflict_txt = "; ".join(prag_conflicts)
            _emit(
                "pob2_1_0_anti_synergy_pragmatism_charms",
                f"Pragmatism vs {', '.join(c.split(' (', 1)[0] for c in prag_conflicts[:3])}",
                "high",
                f"DEAD-MOD ANTI-SYNERGY: Pragmatism enforces 'Charms cannot be used' (and "
                f"requires equipped Charms for Wildwood Empowerment), breaking/conflicting with: "
                f"{conflict_txt}.",
                f"废词反联动警告：实用主义胸甲写死「护符无法主动使用」（且需插满护符触发林地增益），"
                f"导致以下效果失效或互斥：{conflict_txt}。",
            )

    # 14b. Spectres / Tamed Beasts scaling bugfixes, Purity Sceptre support-Spirit fix,
    #      Crossbow Grenade 1-CD barrage, Ballista/Mortar -35% Life, Molten Fissures -70%,
    #      and Whirling Slash / Assault AS-movement down-scaling (post/683).
    spectre_beast_match = next(
        (
            s
            for s in observed_skills
            if any(
                nd in s.lower()
                for nd in ("bind spectre", "summon spectre", "spectre:", "tame beast", "companion:")
            )
        ),
        None,
    )
    if spectre_beast_match is not None:
        _emit(
            "pob2_1_0_drift_spectre_tamed_beast",
            spectre_beast_match,
            "high",
            "1.0 applies two major Spectre/Tamed Beast damage bugfixes: (1) Spell damage and flat "
            "added Attack damage scaling drop ~25% less at Lv10, ~55% less at Lv20, and ~70% less "
            "at Lv30 (Spell Spectres receive no offset); (2) high-power Attack Spectres/Beasts "
            "now properly scale flat added Attack damage (Quadrillas +100% more, Mighty Silverfist "
            "+363% more!), while tamed Silverfist/Zekoa/Quadrilla Sergeant base Crit drops "
            "25% -> 15% and loses extra Crit Damage.",
            "1.0 对幽魂与驯服野兽应用两项重大伤害修复：（1）法术与攻击点伤缩放约在 10/20/30 级分别"
            "降低 25%/55%/70%（法术幽魂无补偿）；（2）高威能攻击幽魂/野兽现正确获得攻击点伤加成"
            "（Quadrillas +100% 总增、Mighty Silverfist +363% 总增），同时驯服猿类基础暴击由 "
            "25% 降至 15% 并移除额外暴伤。",
        )

    purity_names = ("purity of fire", "purity of ice", "purity of lightning", "impurity")
    purity_linked_label: str | None = None
    has_socket_groups = isinstance(skills_block, Mapping) and bool(skills_block.get("socketGroups"))
    if has_socket_groups:
        assert isinstance(skills_block, Mapping)
        for grp in skills_block.get("socketGroups") or ():
            if not isinstance(grp, Mapping) or not grp.get("enabled", True):
                continue
            grp_gems = [
                g
                for g in (grp.get("gems") or ())
                if isinstance(g, Mapping) and g.get("enabled", True)
            ]
            grp_has_sup = any(g.get("isSupport") for g in grp_gems)
            if not grp_has_sup:
                continue
            grp_active_lbl = next(
                (
                    str(g.get("name") or g.get("nameSpec") or "").strip()
                    for g in grp_gems
                    if not g.get("isSupport")
                    and str(g.get("name") or g.get("nameSpec") or "").strip().lower()
                    in purity_names
                ),
                None,
            )
            if grp_active_lbl is None:
                cand_main = str(grp.get("mainActiveSkillName") or grp.get("label") or "").strip()
                if cand_main.lower() in purity_names:
                    grp_active_lbl = cand_main
            if grp_active_lbl is not None:
                purity_linked_label = grp_active_lbl
                break
    else:
        purity_linked_label = next(
            (s for s in observed_skills if s.strip().lower() in purity_names),
            None,
        )
    if purity_linked_label is not None:
        _emit(
            "pob2_1_0_drift_purity_support_spirit",
            purity_linked_label,
            "high",
            f"1.0 fixes a bug where Support Gems adding Spirit Reservation were ignored when "
            f"socketed into {purity_linked_label} — linked Spirit-reserving supports now reserve "
            "Spirit normally (PoB2 0.5.5 omits this reservation without the 1.0 overlay).",
            f"1.0 修复了镶嵌在 {purity_linked_label} 中的精魂保留辅助宝石被忽略的漏洞——"
            "所连精魂辅助现正常保留精魂（未开启 1.0 叠加层时 PoB2 0.5.5 会漏算该保留）。",
            modeled_by_overlay=True,
        )

    grenade_match = next(
        (s for s in observed_skills if "grenade" in s.lower()),
        None,
    )
    if grenade_match is not None:
        _emit(
            "pob2_1_0_drift_grenade_cooldown_barrage",
            grenade_match,
            "high",
            "1.0 Crossbow Grenade overhaul: Grenades now consume 1 Cooldown charge per grenade "
            "fired, and additional grenades fire as a quick barrage instead of simultaneously "
            "alongside each other (also Crossbow ammo skills now pay costs on use and reload in "
            "the background).",
            "1.0 弩榴弹重做：每发射 1 颗榴弹消耗 1 次冷却充能，额外榴弹改为快速连射（弹幕）而非"
            "并排齐射（且弩弹药技能改为使用时付费并支持后台装填）。",
        )

    xbow_totem_match = next(
        (
            s
            for s in observed_skills
            if any(
                nd in s.lower() for nd in ("artillery ballista", "siege ballista", "mortar cannon")
            )
        ),
        None,
    )
    if xbow_totem_match is not None:
        _emit(
            "pob2_1_0_drift_crossbow_totem_life",
            xbow_totem_match,
            "medium",
            "1.0 gives Artillery Ballista, Siege Ballista, and Mortar Cannon 35% less Life "
            "(Mortar Cannon also inherits its socketed Grenade Cooldown, fixes limit 2 -> 1, "
            "extends duration 8s -> 12s, and costs 50% less Mana).",
            "1.0 使炮击弩炮、攻城弩炮与迫击炮图腾生命总降 35%（迫击炮同时继承镶嵌榴弹冷却、"
            "修复上限为 1、持续 8->12 秒且耗蓝减半）。",
        )

    fissure_match = next(
        (
            s
            for s in observed_skills
            if any(
                nd in s.lower()
                for nd in (
                    "volcanic fissure",
                    "forge hammer",
                    "molten fissure",
                    "fury of the mountain",
                )
            )
        ),
        None,
    )
    if fissure_match is not None:
        _emit(
            "pob2_1_0_drift_molten_fissures",
            fissure_match,
            "high",
            "1.0 Molten Fissures overhaul: separate fissures can now multi-hit the same target "
            "on simultaneous aftershocks, BUT minimum aftershock interval rises 0.2s -> 0.5s AND "
            "all skills creating Molten Fissures deal 70% less damage with Aftershocks.",
            "1.0 熔岩裂隙改动：多条独立裂隙余震现可同时命中同一目标，但余震最小间隔由 0.2 秒延长至 "
            "0.5 秒，且所有制造熔岩裂隙的技能余震伤害总降 70%。",
        )

    whirling_match = next(
        (
            s
            for s in observed_skills
            if any(nd in s.lower() for nd in ("whirling slash", "whirling assault"))
        ),
        None,
    )
    if whirling_match is not None:
        _emit(
            "pob2_1_0_drift_whirling_as_movement",
            whirling_match,
            "medium",
            "1.0 scales animation-driven skill movement distance DOWN with skill use speed "
            "(ending high-AS Whirling movement zoom) and fixes Whirling Slash close-target "
            "overshoot; Whirling Assault also changes 1.0s Total -> 1.5s Added Attack Time and "
            "loses Attack Speed quality & per-level AoE.",
            "1.0 下调高攻速对动画位移距离的加成（终结高攻速旋风斩/突袭赶路），并修复旋风斩近点位移"
            "过远问题；旋风突袭同时改为 1.5 秒附加攻击时间并移除攻速品质与每级范围加成。",
        )

    # 15. Key 1.0 Ascendancy Reworks & Rebalances across the 19 changed existing ascendancies
    asc_low = (sust_stats.ascendancy_name or "").strip().lower()
    if asc_low == "blood mage" or any(
        nd in all_nodes_low for nd in ("gore spike", "blood barbs", "sanguine tides")
    ):
        _emit(
            "pob2_1_0_drift_ascendancy_blood_mage",
            "Blood Mage (1.0 Rework)",
            "high",
            "Blood Mage is heavily reworked in 1.0: Gore Spike is REMOVED; Blood Barbs loses "
            "Elemental Bleed and grants Exsanguinate (Phys/CB); Sanguine Tides reworked into "
            "Blood Reservoir (requires Vitality Siphon); new Dominion of Blood node.",
            "血法师在 1.0 大幅重做：移除「血棘（Gore Spike）」，"
            "「血刺」失去元素流血改为赋予放血术，「血潮」重做为血库储存回复。",
        )
    elif asc_low == "infernalist" and any(
        nd in all_nodes_low
        for nd in (
            "bringer of flame",
            "grinning immolation",
            "seething body",
            "pyromantic pact",
            "loyal hellhound",
        )
    ):
        _emit(
            "pob2_1_0_drift_ascendancy_infernalist",
            "Infernalist (1.0 Rework)",
            "high",
            "Infernalist 1.0 removes Bringer of Flame, Grinning Immolation & Seething Body; "
            "reworks Pyromantic Pact (+5% Extra Fire + Mana-cost/High-Mana Fire skill); Loyal "
            "Hellhound is no longer a Companion; adds Infernal Covenant (Beidat / Ghorr / K'Tash).",
            "狱术士在 1.0 移除烈焰使者、狞笑献祭与沸腾之躯，重做焰魔契约，地狱猎犬不再占用伙伴栏，"
            "新增三选一狱火盟约（贝达特/戈尔/克塔什）。",
        )
    elif asc_low == "abyssal lich" or "umbral well" in all_nodes_low:
        _emit(
            "pob2_1_0_drift_ascendancy_abyssal_lich",
            "Abyssal Lich (Umbral Well Rework)",
            "high",
            "Abyssal Lich rewrites ALL 8 Umbral Well soul bonuses in 1.0 (Frost Mages 35% max ES "
            "-> 10% Extra Cold, Storm Mages 25% Spell Dmg -> 20% Mana Regen, Reavers 6% Skill "
            "Speed -> 20% Impale Mag, Clerics -> 15% max ES, Warriors -> 10% increased Block "
            "chance) — PoB2 0.5.5 stats are invalid without the 1.0 overlay.",
            "深渊巫妖在 1.0 重写了全部 8 项「暗影之井」灵魂加成（冰法 35% 护盾改为 10% 额外冰、"
            "电法法伤改为回蓝、收割者技能速度改为穿刺幅度、牧师 15% 护盾等），"
            "未开 1.0 叠加层时 PoB2 0.5.5 面板已失效。",
            modeled_by_overlay=True,
        )
    elif asc_low == "disciple of varashta" or "instruments of power" in all_nodes_low:
        _emit(
            "pob2_1_0_drift_varashta_instruments_of_power",
            "Disciple of Varashta (Instruments of Power)",
            "medium",
            "1.0 bugfix applies Disciple of Varashta's Instruments of Power ('50% reduced bonuses "
            "gained from Equipped Focus') to socketed Focus Augments (Runes/Soul Cores/Idols) and "
            "Focus Energy Shield (same rule applies to Arcane Archery Wand augments).",
            "1.0 修复法拉什塔门徒「力量之器（装备法器提供的加成降低 50%）」现同步减半法器插槽符文/"
            "灵魂核心与法器基础护盾（奥术箭术对魔杖插槽符文同理）。",
            modeled_by_overlay=True,
        )
    elif "chayula" in asc_low or "inner turmoil" in all_nodes_low:
        _emit(
            "pob2_1_0_drift_ascendancy_chayula",
            "Acolyte of Chayula (1.0 Rework)",
            "high",
            "Acolyte of Chayula removes Inner Turmoil & Volatility completely in 1.0; Chayula's "
            "Gift gains 20% Phys taken as Chaos; Unravelling becomes 4-choice (Chaos Freeze/"
            "Ignite/Shock); adds Order of the Keepers & Shared Teachings.",
            "夏乌拉侍僧在 1.0 彻底移除「内心动荡」与「动荡（Volatility）」机制，"
            "夏乌拉之赐新增 20% 物转混沌。",
        )
    elif asc_low == "martial artist" or "way of the stone" in all_nodes_low:
        _emit(
            "pob2_1_0_drift_ascendancy_martial_artist",
            "Martial Artist (Way of the Stone Nerf)",
            "high",
            "Martial Artist 'Way of the Stone' (Fist of Stone) is heavily nerfed in 1.0: Base "
            "Crit +3% -> +2%, Attack AoE 32% -> 22%, Faster ES Recharge 55% -> 33%, and ALL "
            "per-1-level mods cut in half to per-2-levels "
            "(plus Hollow Form cannot gain Power Charges).",
            "武道家「磐石之道」在 1.0 遭重砍：基础暴击 +3%->+2%、范围 32%->22%、护盾充能 55%->33%，"
            "且全部每级缩放减半为每 2 级生效。",
        )
    elif asc_low == "oracle" and (
        "forced outcome" in all_nodes_low or "first sting" in all_nodes_low
    ):
        _emit(
            "pob2_1_0_drift_ascendancy_oracle",
            "Oracle (Forced Outcome / First Sting)",
            "high",
            "Oracle 'Forced Outcome' Inevitable Crits penalty deepens from 30% -> 50% less Crit "
            "Damage Bonus per missed crit (big PoB2 0.5.5 DPS overstatement on non-capped crit!); "
            "'First Sting' Poison Mag drops 80% -> 30% (chance 30% -> 50%).",
            "神谕者「必然结果」每次未暴击损失暴伤由 30% 加重至 50%"
            "（非满暴构筑 PoB2 0.5.5 严重虚高）。",
        )
    elif "gemling" in asc_low and "advanced thaumaturgy" in all_nodes_low:
        _emit(
            "pob2_1_0_drift_ascendancy_gemling",
            "Gemling Legionnaire (Advanced Thaumaturgy)",
            "high",
            "Gemling 'Advanced Thaumaturgy' rewrites 78 skills' alt-quality bonuses in 1.0 "
            "(Arc 3% -> 2% more/remaining Chain, Frost Wall 400% -> 100% Ice Crystal Life, "
            "Cast on Critical 20% -> 10% Crit, Snap 100% CDR -> 20% more AoE, "
            "Projected Mirage/Feral Invocation 40% -> 20% Reservation Efficiency, Barrage/Charged "
            "Staff charge-keep 20% -> 10%).",
            "宝石林军团「高阶奇术」在 1.0 重写了 78 个技能的品质加成（电弧每剩余连锁 3%->2%、"
            "冰墙血量 400%->100%、暴击施法暴击 20%->10%、激变改为 20% 总增范围、"
            "精魂保留效率 40%->20% 等）。",
        )
    elif asc_low == "invoker":
        _emit(
            "pob2_1_0_drift_ascendancy_invoker",
            "Invoker (1.0 Rebalance)",
            "medium",
            "Invoker 1.0 converts Elemental Expression from a Spell -> ATTACK (100% Phys->Ele), "
            "buffs I am the Blizzard/Thunder 10% -> 15% Extra, buffs Unbound Avatar 40% -> 50% "
            "more Elemental Damage while Unbound + all damage contributes to Shock/Ignite/Chill/"
            "Freeze (removed old more ailment chance/buildup; modeled by 1.0 Lua overlay), and "
            "reduces '...and Protect me from Harm' Evasion penalty 35% -> 25%.",
            "祈祷者在 1.0 将「元素显现」由法术改为攻击，冰/雷节点 10%->15% 额外，无羁化身加强至 "
            "50% 总增元素伤且全部伤害可触发感电/点燃/冰缓/冰冻（移除旧异常几率/累积加成，"
            "已由 1.0 Lua 叠加层建模），并减轻护甲闪避节点惩罚 35%->25%。",
        )
    elif asc_low in (
        "warbringer",
        "smith of kitava",
        "titan",
        "pathfinder",
        "tactician",
        "spirit walker",
        "ritualist",
    ):
        asc_notes_en = {
            "warbringer": (
                "Warbringer 1.0 buffs Turtle Charm (20% -> 15% blocked dmg taken), "
                "Wooden Wall (20% -> 30% hit dmg to Totem), small Block nodes (6% -> 8%), "
                "and Answered Call Ancestral Spirits."
            ),
            "smith of kitava": (
                "Smith of Kitava 1.0 buffs Heat of the Forge (Fire Spell on Hit 20–400% "
                "inc dmg, quality 30% Energy) and Manifest Weapon (+50% more dmg)."
            ),
            "titan": (
                "Titan 1.0 buffs Earthbreaker Slam Aftershock chance from 25% -> 35% Surpassing."
            ),
            "pathfinder": (
                "Pathfinder 1.0 buffs Running Assault (30% -> 40% less MS penalty), "
                "Sustainable Practices (50% -> 60% Eva->Ele DR), and all 4 Concoctions."
            ),
            "tactician": (
                "Tactician 1.0 reworks Whoever Pays Best to double max Glory storage "
                "(1-per-type Banner is now baseline)."
            ),
            "spirit walker": (
                "Spirit Walker 1.0 updates Unique Tamed Beasts and rebalances Primal "
                "Bounty (+5–8% Extra Cold, 20–25% proj speed)."
            ),
            "ritualist": (
                "Ritualist 1.0 reworks Blood Boil (Corrupted Lifeforce) around stored "
                "Corrupted Blood (0.2–0.3% CB as Phys/s + 2% Max Life CB on kill)."
            ),
        }
        asc_notes_zh = {
            "warbringer": (
                "战乱使者 1.0 加强龟甲护符（15%）、木墙（30%）、"
                "小点格挡（8%）与先祖之魂。"
            ),
            "smith of kitava": (
                "奇塔弗铁匠 1.0 大幅加强熔炉之热（最高 400% 增伤）"
                "与具现武器（50% 总增）。"
            ),
            "titan": "泰坦 1.0 将大地粉碎者余震几率由 25% 提升至 35% 超越几率。",
            "pathfinder": (
                "追猎者 1.0 加强疾走突袭（40%）、可持续策略"
                "（60% 闪避转元素减伤）与全部 4 种药剂。"
            ),
            "tactician": (
                "战术家 1.0 将「谁给钱多」改为双倍最大荣耀上限"
                "（各类型 1 旗帜现为基础规则）。"
            ),
            "spirit walker": "灵行者 1.0 调整传奇驯服野兽并重平衡原始恩赐（新增 5–8% 额外冰伤）。",
            "ritualist": "仪式师 1.0 围绕新版储存腐化之血重做「血沸」。",
        }
        _emit(
            f"pob2_1_0_drift_ascendancy_{asc_low.replace(' ', '_')}",
            f"{sust_stats.ascendancy_name} (1.0 Rebalance)",
            "info",
            asc_notes_en[asc_low],
            asc_notes_zh[asc_low],
        )
    elif asc_low in ("master at arms", "master-at-arms", "knight", "assassin", "infiltrator"):
        asc_key = "master_at_arms" if asc_low in ("master at arms", "master-at-arms") else asc_low
        alloc_asc_names: list[str] = list(sust_stats.ascendancy_notables or ())
        if isinstance(tree_info, Mapping):
            for entry in tree_info.get("ascendancyNodes") or ():
                nm = (
                    str(entry.get("name") or "").strip()
                    if isinstance(entry, Mapping)
                    else str(entry).strip()
                )
                if nm and nm not in alloc_asc_names:
                    alloc_asc_names.append(nm)
        alloc_low_set = {nm.lower() for nm in alloc_asc_names}

        redtext_triage: dict[str, tuple[tuple[str, ...], str, str]] = {
            "master_at_arms": (
                (
                    "Manifold Master",
                    "Molten Offering",
                    "Mountain's Favour",
                    "Tsoatha's Blessing",
                    "Forged in Pain",
                    "Heat Mirage",
                    "Deadly Current",
                    "Lightning Strikes",
                    "The Storm Lord",
                    "Avalanche",
                    "Myriad Flurry",
                    "One with Winter",
                    "From the Ashes",
                ),
                (
                    "Master at Arms (1.0 Duelist) has red-text notables not yet modeled in "
                    "upstream PoB2 `.datc64` (PoB2 v0.25.0 natively models the 3rd Weapon Set "
                    "from Manifold Master, while free Weapon Mastery choice passives, thrown-"
                    "weapon 30% Fire/Cold/Lightning additions on Molten Offering / Mountain's "
                    "Favour / Tsoatha's Blessing, and Warband Conduit/Tempest/Strike triggers "
                    "remain unmodeled — simple stats like +15% Block, 10% Spirit, and 20% CDR "
                    "parse normally)."
                ),
                (
                    "武器大师（1.0 决斗者）包含上游 PoB2 `.datc64` 暂未建模的红字核心天赋"
                    "（PoB2 v0.25.0 已原生支持 Manifold Master 第 3 武器组，但免费武器专精选择、"
                    "投掷武器 30% 附加火/冰/电伤以及战帮导管/风暴/打击触发机制暂未建模——基础"
                    "数值词缀如 +15% 格挡、10% 精魂、20% 冷却恢复可正常计算）。"
                ),
            ),
            "knight": (
                (
                    "Honourbound",
                    "Oathsworn",
                    "Righteous Bastion",
                    "Lead the Crusade",
                    "Esteemed Mentor",
                    "Glorious Entrance",
                ),
                (
                    "Knight (1.0 Duelist) relies on new 1.0 skills and Valour/Guard mechanics "
                    "absent from upstream PoB2 `.datc64`: Honourbound (Valour + Honourbound "
                    "Blade), Esteemed Mentor (Summon Squire), Glorious Entrance (Liberator's "
                    "Chariot), Oathsworn (Shrine buff on Honourbound), Righteous Bastion (Guard "
                    "for 4s = 25% of Damage Blocked), and Lead the Crusade (3 Glory/2s) — sheet "
                    "DPS/EHP omits those granted skills and Guard buffer."
                ),
                (
                    "骑士（1.0 决斗者）依赖上游 PoB2 `.datc64` 未收录的 1.0 技能与勇武/护卫机制："
                    "Honourbound（勇武与 Honourbound Blade）、Summon Squire、Liberator's Chariot、"
                    "Oathsworn（圣坛增益）、Righteous Bastion（格挡伤害 25% 转 4 秒护卫）与 "
                    "Lead the Crusade（每 2 秒 3 荣耀）——面板秒伤/有效生命未计入这些技能与护卫。"
                ),
            ),
            "assassin": (
                (
                    "Prospero's Blade",
                    "Lethal Venom",
                    "Into the Shadows",
                    "First Blood",
                    "Marked for Death",
                    "Dark Fortune",
                    "Soul Collector",
                    "Reaper's Touch",
                ),
                (
                    "Assassin (1.0 Shadow) contains unmodeled 1.0 mechanics in upstream PoB2 "
                    "`.datc64`: Prospero's Blade (Soul Contracts + up to 2 Prospero's Coins), "
                    "granted skills (Into the Shadows, Bloodstalker, Assassin's Mark), Dark "
                    "Fortune (3 Darkness/s + Shadowcloak), Soul Collector (Killstreak), and "
                    "Lethal Venom (Poisons deal damage 30% faster; max 1 non-Necrotic Poison; "
                    "50% chance on expiry to re-inflict as Necrotic Poison with unscalable 16s "
                    "duration; Reaper's Touch 15% more vs Rare/Unique parses while its kill stacks "
                    "are unmodeled)."
                ),
                (
                    "刺客（1.0 暗影刺客）包含上游 PoB2 `.datc64` 暂未建模的 1.0 机制：Prospero's "
                    "Blade（灵魂契约与最多 2 枚金币）、赐予技能（Into the Shadows / Bloodstalker / "
                    "Assassin's Mark）、Dark Fortune（暗影斗篷）、Soul Collector（连杀层数）以及 "
                    "Lethal Venom（中毒伤害加快 30% 且 50% 复发为 16 秒不可缩放死灵中毒；Reaper's "
                    "Touch 对稀有/传奇 15% 总增可解析，击杀层数未建模）。"
                ),
            ),
            "infiltrator": (
                (
                    "Target: Cadigan's Forge",
                    "Target: Maligaro's Workshop",
                    "Target: The Lord's Labyrinth",
                    "Perfect Crime",
                    "Stolen Sight",
                    "Leave No Trace",
                    "Expert Planning",
                ),
                (
                    "Infiltrator (1.0 Shadow) has heist-target red-text notables not yet modeled "
                    "in upstream PoB2 `.datc64`: Target: Cadigan's Forge (+1 max Runic Ward per "
                    "5 Armour/Evasion & +2 per 5 ES on Body Armour + 100% Runic Ward Cost "
                    "Efficiency & no Reservation on chosen skill), Target: Maligaro's Workshop "
                    "(Spectral Impales + Chaos Extraction Neurotoxin), Target: The Lord's "
                    "Labyrinth (Dart Traps on Hazard detonation), Perfect Crime (20% Hit damage "
                    "taken by nearest Shade + Scapegoat), Stolen Sight, and Leave No Trace "
                    "(Area Fire Detonators + 20% more detonated damage; Expert Planning 30% CDR "
                    "parses while Non-Instant Cooldown Skills +1 Cooldown Use is unmodeled)."
                ),
                (
                    "渗透者（1.0 暗影刺客）包含上游 PoB2 `.datc64` 暂未建模的劫盗目标红字天赋："
                    "Target: Cadigan's Forge（胸甲每 5 护甲/闪避 +1、每 5 护盾 +2 最大符文结界，"
                    "所选技能 100% 结界消耗效率且无保留）、Target: Maligaro's Workshop（幽灵穿刺"
                    "与神经毒素）、Target: The Lord's Labyrinth（危险引爆触发飞镖陷阱）、Perfect "
                    "Crime（20% 击中伤害由最近暗影分身承担 + Scapegoat）、Stolen Sight 与 Leave "
                    "No Trace（非持续火焰范围引爆 +20% 总增；Expert Planning 30% 冷却恢复可解析，"
                    "+1 冷却使用次数未建模）。"
                ),
            ),
        }
        tracked_notables, base_en, base_zh = redtext_triage[asc_key]
        matched_notables = [nm for nm in tracked_notables if nm.lower() in alloc_low_set]
        if matched_notables:
            alloc_suffix_en = f" Allocated red-text notables: {', '.join(matched_notables)}."
            alloc_suffix_zh = f" 当前已点红字核心天赋：{'、'.join(matched_notables)}。"
        else:
            alloc_suffix_en = ""
            alloc_suffix_zh = ""
        _emit(
            f"pob2_1_0_redtext_ascendancy_{asc_key}",
            f"{sust_stats.ascendancy_name} (1.0 Red-Text Triage)",
            "info",
            base_en + alloc_suffix_en,
            base_zh + alloc_suffix_zh,
        )

    return out


_CUSTOM_MOD_KEYSTONE_NAMES_1_0: tuple[str, ...] = (
    "Pain Attunement",
    "Unwavering Stance",
    "Dance with Death",
    "Withering Disintegration",
    "Arcane Archery",
    "Indomitable Will",
    "Embrace the Night",
    "Emergency Aid",
    "Trarthan Ingenuity",
)


def _collect_build_1_0_entity_deltas(
    *,
    sust_stats: BuildStats,
    skills_block: Mapping[str, Any] | None,
    items: Sequence[Mapping[str, Any]] = (),
    tree_info: Mapping[str, Any] | None = None,
    config_input: Mapping[str, Any] | None = None,
    unmodeled_1_0_elements: Sequence[str] = (),
    loaded_tree_version: str | None = None,
    has_native_1_0_data: bool | None = None,
) -> list[dict[str, Any]]:
    """Collect concrete PoE2 1.0.0 patch-note deltas for all equipped/allocated build entities."""
    if list_1_0_deltas_for_names is None:
        return []
    tree_ver = loaded_tree_version or (
        str(tree_info.get("treeVersion") or "").strip() if isinstance(tree_info, Mapping) else None
    )
    if not is_pob2_1_0_calc_drift_active(
        loaded_tree_version=tree_ver,
        has_native_1_0_data=has_native_1_0_data,
    ):
        return []

    unique_names: list[str] = []
    augment_names: list[str] = []
    base_names: list[str] = []
    for it in items:
        if not isinstance(it, Mapping):
            continue
        rarity = str(it.get("rarity") or "").strip().upper()
        if rarity in ("UNIQUE", "RELIC"):
            title = str(it.get("title") or "").strip()
            if not title:
                raw_nm = str(it.get("name") or "").strip()
                title = raw_nm.split(",", 1)[0].strip() if "," in raw_nm else raw_nm
            if title:
                unique_names.append(title)
        bname = str(it.get("baseName") or "").strip()
        if bname:
            base_names.append(bname)
        for rune in it.get("runes") or ():
            r_clean = str(rune or "").strip()
            if r_clean and r_clean.lower() != "none":
                augment_names.append(r_clean)

    gem_names: list[str] = []
    if sust_stats.main_skill:
        gem_names.append(sust_stats.main_skill)
    gem_names.extend(sust_stats.active_skills)
    if isinstance(skills_block, Mapping):
        for grp in skills_block.get("socketGroups") or ():
            if not isinstance(grp, Mapping) or not grp.get("enabled", True):
                continue
            for gem in grp.get("gems") or ():
                if not isinstance(gem, Mapping) or not gem.get("enabled", True):
                    continue
                gname = str(gem.get("name") or gem.get("nameSpec") or "").strip()
                if gname:
                    gem_names.append(gname)

    keystone_names: list[str] = list(sust_stats.keystones)
    if isinstance(tree_info, Mapping):
        for ks in tree_info.get("keystones") or ():
            nm = str(ks.get("name") or "").strip() if isinstance(ks, Mapping) else str(ks).strip()
            if nm:
                keystone_names.append(nm)
    custom_txt = str((config_input or {}).get("customMods") or "").lower()
    if custom_txt:
        for ks_nm in _CUSTOM_MOD_KEYSTONE_NAMES_1_0:
            if ks_nm.lower() in custom_txt:
                keystone_names.append(ks_nm)

    asc_names: list[str] = []
    if sust_stats.ascendancy_name and sust_stats.ascendancy_name.lower() != "none":
        asc_names.append(sust_stats.ascendancy_name)

    for entry in unmodeled_1_0_elements:
        s = str(entry or "").strip()
        if s.startswith("ascendancy:"):
            orig_asc = s.split(":", 1)[1].split("->", 1)[0].strip()
            if orig_asc:
                asc_names.append(orig_asc)
        elif s.startswith("unknown_gem:"):
            orig_gem = s.split(":", 1)[1].strip()
            if orig_gem:
                gem_names.append(orig_gem)

    buckets: tuple[tuple[str, list[str]], ...] = (
        ("ascendancy", asc_names),
        ("keystone", keystone_names),
        ("unique", unique_names),
        ("gem", gem_names),
        ("augment", augment_names),
        ("base_item", base_names),
    )
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for etype, names in buckets:
        if not names:
            continue
        for delta in list_1_0_deltas_for_names(names, entity_type=etype):
            if delta.id in seen_ids:
                continue
            seen_ids.add(delta.id)
            out.append(
                {
                    "id": delta.id,
                    "entity_type": delta.entity_type,
                    "name": delta.name,
                    "change_type": delta.change_type,
                    "renamed_from": delta.renamed_from,
                    "summary": delta.summary,
                    "pob2_0_5_status": delta.pob2_0_5_status,
                    "source_section": delta.source_section,
                    "source_url": delta.source_url,
                    "patch": delta.patch,
                }
            )
    return out


@lru_cache(maxsize=1)
def _load_permanent_campaign_quests() -> dict[str, Any]:
    """Load PoE2 1.0.0 permanent campaign quest rewards from SQLite `quest_rewards`."""
    spirit_quests: list[dict[str, Any]] = []
    resist_quests: list[dict[str, Any]] = []
    stat_quests: list[dict[str, Any]] = []
    skill_point_quests: list[dict[str, Any]] = []
    total_spirit = 0
    total_skill_points = 0

    try:
        with GamedataDB() as db:
            rows = db.query_all(
                "SELECT act, act_label, area, source, reward_kind, stat_text, quest_points "
                "FROM quest_rewards ORDER BY act, area_level"
            )
    except (OSError, ValueError):
        rows = []

    for row in rows:
        kind = str(row["reward_kind"] or "").strip().lower()
        act_lbl = str(row["act_label"] or f"Act {row['act']}").strip()
        area = str(row["area"] or "").strip()
        src = str(row["source"] or "").strip()
        hay = f"{act_lbl} {area} {src}".lower()
        if "interlude" in hay or "qimah" in hay:
            continue
        stat_txt = str(row["stat_text"] or "").strip()
        q_pts = int(row["quest_points"] or 0)
        entry = {
            "act_label": act_lbl,
            "area": area,
            "source": src,
            "stat_text": stat_txt,
            "quest_points": q_pts,
            "label": f"{act_lbl} {area}: {src} ({stat_txt})",
        }
        if kind == "skill_points" or q_pts > 0:
            skill_point_quests.append(entry)
            total_skill_points += q_pts
        elif kind == "permanent_stat":
            low = stat_txt.lower()
            if "spirit" in low:
                spirit_quests.append(entry)
                m_sp = re.search(r"\+(\d+)\s+to\s+spirit", low)
                if m_sp:
                    total_spirit += int(m_sp.group(1))
            elif "resistance" in low:
                resist_quests.append(entry)
            else:
                stat_quests.append(entry)

    return {
        "spirit_quests": spirit_quests,
        "resist_quests": resist_quests,
        "stat_quests": stat_quests,
        "skill_point_quests": skill_point_quests,
        "total_spirit": max(total_spirit, 100),
        "total_skill_points": max(total_skill_points, 24),
    }


def _is_removed_interlude_quest(q: QuestRewardStatus) -> bool:
    hay = f"{q.act} {q.area} {q.source}".lower()
    return "interlude" in hay or "qimah" in hay


def _has_spirit_disabled_modifier(
    sust_stats: BuildStats,
    items: Sequence[Mapping[str, Any]],
) -> bool:
    for it in items:
        if not isinstance(it, Mapping):
            continue
        raw_low = str(it.get("raw") or "").lower()
        if (
            "cannot gain spirit" in raw_low
            or "spirit is 0" in raw_low
            or "have no spirit" in raw_low
        ):
            return True
    for ks in sust_stats.keystones:
        low_ks = ks.lower()
        if "no spirit" in low_ks or "embrace the night" in low_ks:
            return True
    return False


def _audit_permanent_campaign_quests(
    *,
    sust_stats: BuildStats,
    char_info: Mapping[str, Any] | None,
    items: Sequence[Mapping[str, Any]],
    unselected_quests: Sequence[QuestRewardStatus],
    unknown_resists: set[str],
    loc: Any,
) -> tuple[list[str], list[str]]:
    """Audit Acts 1–6 permanent campaign rewards (Spirit +100, Resists, Life/Mana, +24 Passives)."""
    if sust_stats.level < 65:
        return [], []

    catalog = _load_permanent_campaign_quests()
    codes: list[str] = []
    warns: list[str] = []

    effective_unselected = [q for q in unselected_quests if not _is_removed_interlude_quest(q)]
    fixed_unselected = [q for q in effective_unselected if q.kind == "fixed"]
    choice_unselected = [q for q in effective_unselected if q.kind == "choice"]

    # 1. Permanent Campaign Spirit (+100 across Acts 1–6; Interludes removed in 1.0)
    fixed_unselected_spirit = [
        q for q in fixed_unselected if "spirit" in str(q.reward or "").lower()
    ]
    expected_spirit = int(catalog["total_spirit"])
    spirit_short = (
        sust_stats.spirit_calculated
        and sust_stats.spirit_total < expected_spirit
        and not _has_spirit_disabled_modifier(sust_stats, items)
    )
    if fixed_unselected_spirit or spirit_short:
        codes.append("missing_campaign_spirit_quests")
        if fixed_unselected_spirit:
            missed_str = ", ".join(
                f"{q.act} {q.area}: {q.source} ({q.reward})" for q in fixed_unselected_spirit
            )
            warns.append(
                loc(
                    f"Missing permanent campaign Spirit quest reward(s): {missed_str} — "
                    f"completing all Acts 1–6 campaign Spirit bosses grants +{expected_spirit} "
                    "base Spirit.",
                    f"缺少剧情永久精魂奖励：{missed_str}——"
                    f"完成第 1–6 章全部剧情精魂首领可永久获得 +{expected_spirit} 基础精魂。",
                )
            )
        else:
            deficit = expected_spirit - sust_stats.spirit_total
            spirit_q_rows = [
                q
                for q in catalog["spirit_quests"]
                if "interlude" not in str(q.get("label") or "").lower()
                and "qimah" not in str(q.get("label") or "").lower()
            ]
            spirit_names = ", ".join(q["label"] for q in spirit_q_rows) or (
                "Act 1 Freythorn: King In The Mists (+30 Spirit), "
                "Act 3 Azak Bog: Ignagduk (+30 Spirit)"
            )
            warns.append(
                loc(
                    f"Total Spirit ({sust_stats.spirit_total}) is below the +{expected_spirit} "
                    f"permanent campaign baseline (short by {deficit}) — check permanent Spirit "
                    f"quests: {spirit_names}, plus Acts 5–6 Spirit quests (Interludes were "
                    "removed in 1.0.0).",
                    f"总精魂（{sust_stats.spirit_total}）低于剧情永久基准 "
                    f"+{expected_spirit}（差 {deficit}）——"
                    f"请排查永久精魂任务：{spirit_names}，以及第 5–6 章精魂任务"
                    "（1.0.0 已移除旧章节过渡任务）。",
                )
            )

    # 2. Permanent Campaign Elemental Resistance Quests (fixed + uncapped choice)
    fixed_unselected_res = [
        q for q in fixed_unselected if "resistance" in str(q.reward or "").lower()
    ]
    uncapped_eles = {
        rn.lower()
        for rn, (_val, missing) in _elemental_resistances(sust_stats).items()
        if missing > 0 and rn not in unknown_resists
    }
    choice_res_matches: list[str] = []
    if uncapped_eles:
        for q in choice_unselected:
            opts_low = " ".join(q.options).lower()
            if "all elemental resistances" in opts_low or any(
                f"{el} resistance" in opts_low for el in uncapped_eles
            ):
                choice_res_matches.append(f"{q.act} {q.area}: {q.source}")

    if fixed_unselected_res:
        codes.append("missing_campaign_resist_quests")
        missed_res = ", ".join(
            f"{q.act} {q.area}: {q.source} ({q.reward})" for q in fixed_unselected_res
        )
        warns.append(
            loc(
                f"Missing permanent campaign Elemental Resistance quest(s): {missed_res} — "
                "reclaim free permanent resistances before spending gear suffixes.",
                f"缺少剧情永久元素抗性任务：{missed_res}——建议先补齐永久抗性再消耗装备后缀。",
            )
        )
    elif choice_res_matches:
        codes.append("missing_campaign_resist_quests")
        fixed_ref = ", ".join(q["label"] for q in catalog["resist_quests"])
        warns.append(
            loc(
                "Uncapped elemental resistance with unselected campaign resist choice quest(s) "
                f"({', '.join(choice_res_matches)}); also verify fixed +10% quests ({fixed_ref}).",
                f"元素抗性未满且仍有未选剧情抗性奖励（{'、'.join(choice_res_matches)}）；"
                f"同时确认固定 +10% 抗性任务（{fixed_ref}）已完成。",
            )
        )

    # 3. Other explicitly disabled fixed permanent stat quests (Life / Mana)
    other_fixed = [
        q
        for q in fixed_unselected
        if q not in fixed_unselected_spirit and q not in fixed_unselected_res
    ]
    if other_fixed:
        codes.append("missing_fixed_campaign_quests")
        missed_other = ", ".join(
            f"{q.act} {q.area}: {q.source} ({q.reward})" for q in other_fixed
        )
        warns.append(
            loc(
                f"Missing fixed permanent campaign stat reward(s): {missed_other}.",
                f"缺少固定剧情永久属性奖励：{missed_other}。",
            )
        )

    # 4. Permanent Campaign Passive Skill Points (12x +2 = +24 Weapon Set Passive Skill Points)
    campaign_pts = int(catalog["total_skill_points"])
    expected_passives = max(0, sust_stats.level - 1) + campaign_pts
    used_passives: int | None = None
    if isinstance(char_info, Mapping) and isinstance(char_info.get("passivePointsUsed"), int):
        used_passives = int(char_info["passivePointsUsed"])
    elif sust_stats.allocated_nodes >= 0:
        used_passives = int(sust_stats.allocated_nodes)

    if used_passives is not None and (expected_passives - used_passives) >= 2:
        missing_pts = expected_passives - used_passives
        codes.append("missing_campaign_passive_points")
        book_names = ", ".join(
            f"{q['act_label']} {q['source']}" for q in catalog["skill_point_quests"][:6]
        )
        more_books = (
            f" (+{len(catalog['skill_point_quests']) - 6} more)"
            if len(catalog["skill_point_quests"]) > 6
            else ""
        )
        warns.append(
            loc(
                f"Passive skill points allocated ({used_passives}/{expected_passives} expected for "
                f"Lv{sust_stats.level} + {campaign_pts} campaign quest points) — missing "
                f"{missing_pts} point(s). Verify +2 campaign skill-point books "
                f"({book_names}{more_books}).",
                f"已分配天赋点偏低（{used_passives}/{expected_passives}，"
                f"含 Lv{sust_stats.level} 升级与 +{campaign_pts} 剧情任务点），"
                f"缺少 {missing_pts} 点——请核对 +2 剧情技能书任务（{book_names}{more_books}）。",
            )
        )

    return codes, warns


@lru_cache(maxsize=1)
def _load_lineage_support_index() -> tuple[dict[str, str], dict[str, str]]:
    """Return `(by_id_lower -> canonical_name, by_name_lower -> canonical_name)` for SQLite
    Lineage Support gems (`max_copies_per_char = 1`).
    """
    by_id: dict[str, str] = {}
    by_name: dict[str, str] = {}
    with GamedataDB() as db:
        rows = db.query_all(
            "SELECT id, name FROM gems "
            "WHERE max_copies_per_char = 1 OR gem_kind = 'lineage_support'"
        )
    for row in rows:
        canonical = str(row["name"] or "").strip()
        if not canonical:
            continue
        gid = str(row["id"] or "").strip().lower()
        if gid:
            by_id[gid] = canonical
        by_name[canonical.lower()] = canonical
    return by_id, by_name


def _detect_duplicate_lineage_supports(
    skills_block: Mapping[str, Any] | None,
) -> list[tuple[str, list[str]]]:
    """Detect PoE2 Lineage Support gems (`max_copies_per_char = 1`) equipped more than once."""
    if not isinstance(skills_block, Mapping):
        return []
    by_id, by_name = _load_lineage_support_index()
    occurrences: dict[str, list[str]] = {}
    for grp in skills_block.get("socketGroups") or []:
        if not isinstance(grp, Mapping) or not grp.get("enabled", True):
            continue
        g_idx = grp.get("index")
        grp_label = str(grp.get("mainActiveSkillName") or "").strip()
        if not grp_label:
            for g in grp.get("gems") or []:
                if isinstance(g, Mapping) and g.get("enabled", True) and not g.get("isSupport"):
                    grp_label = str(g.get("name") or g.get("nameSpec") or "").strip()
                    if grp_label:
                        break
        if not grp_label:
            grp_label = str(grp.get("label") or f"Group #{g_idx or '?'}").strip()
        loc_tag = f"#{g_idx} {grp_label}" if g_idx is not None else grp_label

        for gem in grp.get("gems") or []:
            if not isinstance(gem, Mapping) or not gem.get("enabled", True):
                continue
            canonical: str | None = None
            for id_key in ("gemId", "gameId", "skillId"):
                raw_id = str(gem.get(id_key) or "").strip().lower()
                if raw_id and raw_id in by_id:
                    canonical = by_id[raw_id]
                    break
            if canonical is None:
                for nm_key in ("name", "nameSpec"):
                    raw_nm = str(gem.get(nm_key) or "").strip().lower()
                    if raw_nm and raw_nm in by_name:
                        canonical = by_name[raw_nm]
                        break
            if canonical is None and gem.get("isLineage"):
                raw_nm = str(gem.get("name") or gem.get("nameSpec") or "").strip()
                if raw_nm:
                    canonical = raw_nm
            if canonical is not None:
                occurrences.setdefault(canonical, []).append(loc_tag)

    return [
        (name, locs)
        for name, locs in sorted(occurrences.items())
        if len(locs) >= 2
    ]


_BONDED_LINE_RE = re.compile(
    r"^\s*(?:\{[^}]+\}\s*)*(?:\[[^\]]*\|)?(?:bonded|羁绊|绑定)(?:\])?\s*[:：]",
    re.IGNORECASE,
)

_CHARM_SLOT_RE = re.compile(r"^charm\s*[1-6]$", re.IGNORECASE)

_UNIQUE_CHARM_NAMES: frozenset[str] = frozenset(
    {
        "arakaali's gift",
        "beira's anguish",
        "the black cat",
        "breath of the mountains",
        "the fall of the axe",
        "for utopia",
        "forsaken bangle",
        "nascent hope",
        "ngamahu's chosen",
        "rite of passage",
        "sanguis heroum",
        "valako's roar",
    }
)

_CHARM_PRESERVE_RE = re.compile(
    r"(?:"
    r"charges?\s+per\s+second|"
    r"gain\s+(?:a\s+|\d+\s+)?charge|"
    r"charges?\s+gained|"
    r"charges?\s+(?:used|per\s+use)|"
    r"(?:power|frenzy|endurance)\s+charge|"
    r"\brage\b|\bonslaught\b|consecrated\s+ground|ignited\s+ground|"
    r"possessed\s+by|unlucky|recouped|energy\s+shield\s+recharge|"
    r"defend\s+with|rarity\s+of\s+items|rare\s+or\s+unique\s+enemy|"
    r"充能|暴击球|狂怒球|耐力球|能量球|怒火|猛攻|奉献地面|点燃地面|附身|不幸|护盾充能|稀有度|稀有或传奇"
    r")",
    re.IGNORECASE,
)

_MUNDANE_CHARM_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Generic EN ailment/defensive triggers on ordinary charms
    re.compile(
        r"^used\s+when\s+you\s+(?:become|start|are\s+affected\s+by)\s+"
        r"(?:a\s+)?(?:frozen|bleeding|poisoned|ignited|shocked|stunned|cursed|slow|chilled|maimed|hindered|blinded)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^used\s+when\s+you\s+take\s+(?:fire|cold|lightning|chaos|elemental|physical)\s+"
        r"damage\s+from\s+a\s+hit\b",
        re.IGNORECASE,
    ),
    # Generic EN Guard / ailment immunity / flat life-mana recovery affixes on charms
    re.compile(r"^(?:also\s+)?grants?\s+\+?\d+(?:\s*[-–]\s*\d+)?\s+guard\b", re.IGNORECASE),
    re.compile(
        r"^(?:you\s+are\s+)?immune\s+to\s+(?:freeze|bleeding|poison|ignite|shock|chill|curses?)\b",
        re.IGNORECASE,
    ),
    re.compile(r"^cannot\s+be\s+stunned\b", re.IGNORECASE),
    re.compile(r"^your\s+speed\s+is\s+unaffected\s+by\s+slows?\b", re.IGNORECASE),
    re.compile(
        r"^recover\s+\d+(?:\s*[-–]\s*\d+)?\s+(?:life|mana)\s+when\s+used\b",
        re.IGNORECASE,
    ),
    # Generic CJK defensive/ailment/Guard charm triggers & effects
    re.compile(
        r"^(?:当)?你(?:被|陷入|开始|受到)(?:冰冻|流血|中毒|点燃|感电|晕眩|眩晕|诅咒|减速|冰缓).*时使用"
    ),
    re.compile(r"^(?:当)?你受到(?:火焰|冰霜|闪电|混沌|元素|物理)(?:击中)?伤害时使用"),
    re.compile(r"^(?:额外|同时)?(?:获得|提供)\s*\+?\d+(?:\s*[-~]\s*\d+)?\s*(?:点)?(?:护卫|守卫|防卫)"),
    re.compile(r"^免疫(?:冰冻|流血|中毒|点燃|感电|冰缓|诅咒)"),
    re.compile(r"^无法被(?:晕眩|眩晕)"),
    re.compile(r"^使用时(?:恢复|回复)\s*\d+(?:\s*[-~]\s*\d+)?\s*(?:点)?(?:生命|魔力)"),
)


def _is_bonded_modifier_line(line: str) -> bool:
    return bool(_BONDED_LINE_RE.match(str(line or "")))


@lru_cache(maxsize=1)
def _load_bonded_augment_index() -> dict[str, str]:
    """Return `{augment_name_lower: augment_type}` for PoE2 augments carrying Bonded modifiers."""
    index: dict[str, str] = {}
    with GamedataDB() as db:
        rows = db.query_all(
            "SELECT name, augment_type FROM augments "
            "WHERE bonded_effects_json IS NOT NULL "
            "AND bonded_effects_json NOT IN ('', '{}', '[]')"
        )
    for row in rows:
        name = str(row["name"] or "").strip()
        if name:
            index[name.lower()] = str(row["augment_type"] or "").strip()
    return index


def _item_has_fox_idol(item: Mapping[str, Any]) -> bool:
    for rune in item.get("runes") or ():
        r_low = str(rune or "").strip().lower()
        if "fox idol" in r_low or "狐狸雕像" in r_low:
            return True
    for field in ("name", "title", "baseName"):
        v_low = str(item.get(field) or "").strip().lower()
        if "fox idol" in v_low or "狐狸雕像" in v_low:
            return True
    raw_low = str(item.get("raw") or "").lower()
    return (
        "idols socketed in this item gain the benefits of their bonded modifiers" in raw_low
        or "fox idol" in raw_low
        or "狐狸雕像" in raw_low
    )


def _has_shaman_bonded_unlock(
    sust_stats: BuildStats,
    tree_info: Mapping[str, Any] | None,
) -> bool:
    """Return True when character-wide Bonded unlock (Shaman Wisdom of the Maji) is active."""
    alloc_asc: set[str] = {n.strip().lower() for n in sust_stats.ascendancy_notables if n}
    alloc_notables: set[str] = {n.strip().lower() for n in sust_stats.notables if n}
    if isinstance(tree_info, Mapping):
        for node in tree_info.get("ascendancyNodes") or ():
            if not isinstance(node, Mapping):
                continue
            nm = str(node.get("name") or "").strip().lower()
            if nm:
                alloc_asc.add(nm)
            for sd in node.get("stats") or ():
                if "gain the benefits of bonded modifiers" in str(sd).lower():
                    return True
    if "wisdom of the maji" in alloc_asc or "wisdom of the maji" in alloc_notables:
        return True
    asc_name = (sust_stats.ascendancy_name or "").strip().lower()
    return asc_name in ("shaman", "萨满") and not alloc_asc


def _detect_inactive_bonded_items(
    sust_stats: BuildStats,
    tree_info: Mapping[str, Any] | None,
    items: Sequence[Mapping[str, Any]],
    raw_unparsed: Sequence[Any],
) -> list[str]:
    """Return formatted item labels carrying inactive Bonded runes/idols on non-Shaman builds.

    Idols socketed in the same item as a Fox Idol are active and excluded; other items without
    Fox Idol (or non-Idol Bonded runes on non-Shaman) are flagged.
    """
    if _has_shaman_bonded_unlock(sust_stats, tree_info):
        return []

    bonded_idx = _load_bonded_augment_index()
    unparsed_bonded_slots: set[str] = set()
    for entry in raw_unparsed:
        if not isinstance(entry, Mapping):
            continue
        src = str(entry.get("source") or "").strip()
        line_str = str(entry.get("line") or "")
        if src and src != "Custom modifiers" and _is_bonded_modifier_line(line_str):
            unparsed_bonded_slots.add(src)

    flagged: list[str] = []
    seen_slots: set[str] = set()
    for it in items:
        if not isinstance(it, Mapping):
            continue
        slot_nm = str(it.get("slot") or "").strip()
        if not slot_nm or slot_nm in seen_slots:
            continue
        has_fox = _item_has_fox_idol(it)
        inactive_runes: list[str] = []
        for rune in it.get("runes") or ():
            r_str = str(rune or "").strip()
            if not r_str:
                continue
            aug_type = bonded_idx.get(r_str.lower())
            if aug_type is None:
                continue
            if has_fox and aug_type.lower() == "idol":
                continue
            inactive_runes.append(r_str)

        has_raw_bonded = (
            not has_fox
            and (
                slot_nm in unparsed_bonded_slots
                or any(_is_bonded_modifier_line(ln) for ln in str(it.get("raw") or "").splitlines())
            )
        )
        if inactive_runes or has_raw_bonded:
            seen_slots.add(slot_nm)
            title = str(it.get("name") or it.get("baseName") or slot_nm).strip()
            if inactive_runes:
                flagged.append(f"{slot_nm} ({title}: {', '.join(inactive_runes)})")
            else:
                flagged.append(f"{slot_nm} ({title})")
    return flagged


_VAAL_LIMB_SLOTS: frozenset[str] = frozenset({"Arm 1", "Arm 2", "Leg 1", "Leg 2"})
_VAAL_LIMB_SLOT_XML_RE = re.compile(
    r'(<Slot\b[^>]*?\bname="(?:Arm [12]|Leg [12])"[^>]*?\bitemId=")(\d+)(")'
    r'|(<Slot\b[^>]*?\bitemId=")(\d+)("[^>]*?\bname="(?:Arm [12]|Leg [12])")',
    re.IGNORECASE,
)


def _detect_vaal_limbs(items: Sequence[Mapping[str, Any]]) -> list[tuple[str, str]]:
    """Return `[(slot, display_name), ...]` for equipped Vaal Incursion prosthetic limbs."""
    limbs: list[tuple[str, str]] = []
    for it in items:
        if not isinstance(it, Mapping):
            continue
        slot_nm = str(it.get("slot") or "").strip()
        item_type = str(it.get("type") or "").strip().lower()
        if slot_nm in _VAAL_LIMB_SLOTS or item_type == "transcendent limb":
            name = str(it.get("name") or it.get("baseName") or slot_nm).strip()
            limbs.append((slot_nm, name))
    return limbs


def _strip_vaal_limbs_from_xml(xml_text: str) -> str:
    def _repl(match: re.Match[str]) -> str:
        if match.group(1) is not None:
            return f"{match.group(1)}0{match.group(3)}"
        return f"{match.group(4)}0{match.group(6)}"

    return _VAAL_LIMB_SLOT_XML_RE.sub(_repl, xml_text)


def _simulate_vaal_limb_death_loss(
    service: BuildService,
    slot: str,
    raw_stats: BuildStats,
    limbs: Sequence[tuple[str, str]],
    *,
    lang: str | None = None,
) -> VaalLimbAudit:
    """Measure DPS/EHP loss when equipped Vaal Incursion limbs are destroyed on death."""
    equipped_labels = [f"{s}: {nm}" for s, nm in limbs]
    dps_loss: float | None = None
    dps_loss_pct: float | None = None
    ehp_loss: float | None = None
    ehp_loss_pct: float | None = None

    try:
        exported = service.bridge.call("export_build_xml", {"slot": slot})
        orig_xml = str(exported.get("xml") or "")
        if orig_xml:
            stripped_xml = _strip_vaal_limbs_from_xml(orig_xml)
            if stripped_xml != orig_xml:
                with service._scratch_slot(slot, prefix="vaallimb", restore_slot=slot) as tmp:
                    service.bridge.call(
                        "load_build_xml",
                        {"slot": tmp, "xml": stripped_xml},
                    )
                    no_limb_stats = service.get_stats(slot=tmp)
                base_dps = raw_stats.effective_dps
                after_dps = no_limb_stats.effective_dps
                dps_loss = round(max(0.0, base_dps - after_dps), 2)
                dps_loss_pct = (
                    round((dps_loss / base_dps) * 100.0, 2) if base_dps > 0.0 else 0.0
                )
                base_ehp = raw_stats.total_ehp
                after_ehp = no_limb_stats.total_ehp
                ehp_loss = round(max(0.0, base_ehp - after_ehp), 2)
                ehp_loss_pct = (
                    round((ehp_loss / base_ehp) * 100.0, 2) if base_ehp > 0.0 else 0.0
                )
    except (Pob2BridgeError, OSError, ValueError):
        pass

    zh = is_zh_language(lang)
    limb_list_str = ", ".join(equipped_labels)
    if dps_loss is not None and dps_loss_pct is not None:
        if zh:
            summary = _to_zh_locale(
                f"已装备 {len(limbs)} 件瓦尔义肢（{limb_list_str}），死亡后会永久损毁"
                f"（失去后预计损失 {dps_loss:,.0f} 秒伤 / -{dps_loss_pct:.1f}%，"
                f"有效生命 -{ehp_loss or 0.0:,.0f} / -{ehp_loss_pct or 0.0:.1f}%）。",
                lang,
            )
        else:
            summary = (
                f"{len(limbs)} Vaal Incursion prosthetic limb(s) equipped ({limb_list_str}) — "
                f"permanently destroyed on death (drops DPS by -{dps_loss:,.0f} / "
                f"-{dps_loss_pct:.1f}%, EHP by -{ehp_loss or 0.0:,.0f} / "
                f"-{ehp_loss_pct or 0.0:.1f}%)."
            )
    else:
        if zh:
            summary = _to_zh_locale(
                f"已装备 {len(limbs)} 件瓦尔义肢（{limb_list_str}），死亡后会永久损毁。",
                lang,
            )
        else:
            summary = (
                f"{len(limbs)} Vaal Incursion prosthetic limb(s) equipped ({limb_list_str}) — "
                "permanently destroyed on death in PoE2."
            )

    return VaalLimbAudit(
        equipped_limbs=equipped_labels,
        limb_count=len(limbs),
        dps_loss_on_death=dps_loss,
        dps_loss_pct=dps_loss_pct,
        ehp_loss_on_death=ehp_loss,
        ehp_loss_pct=ehp_loss_pct,
        summary=summary,
    )


def _has_fox_idol_equipped(items: Sequence[Mapping[str, Any]]) -> bool:
    return any(isinstance(it, Mapping) and _item_has_fox_idol(it) for it in items)


def _has_bonded_unlock(
    sust_stats: BuildStats,
    tree_info: Mapping[str, Any] | None,
    items: Sequence[Mapping[str, Any]],
) -> bool:
    """Return True when Bonded rune/idol modifiers are actually active on this build."""
    if _has_fox_idol_equipped(items):
        return True
    return _has_shaman_bonded_unlock(sust_stats, tree_info)


def _is_mundane_charm_unparsed_line(
    source: str,
    item_name: str | None,
    line: str,
    item_by_slot: Mapping[str, Mapping[str, Any]],
) -> bool:
    """Return True for mundane non-unique Charm 1..6 red-text lines that add audit noise."""
    if not _CHARM_SLOT_RE.match(source.strip()):
        return False

    slot_item = item_by_slot.get(source.strip().lower())
    if slot_item is not None and str(slot_item.get("rarity") or "").strip().upper() == "UNIQUE":
        return False

    name_low = str(item_name or "").strip().lower()
    if any(uname in name_low for uname in _UNIQUE_CHARM_NAMES):
        return False

    cleaned = str(line or "").strip()
    if not cleaned:
        return False
    if _CHARM_PRESERVE_RE.search(cleaned):
        return False
    return any(pat.search(cleaned) for pat in _MUNDANE_CHARM_PATTERNS)


def _filter_unparsed_modifiers(
    raw_unparsed: Sequence[Any],
    *,
    sust_stats: BuildStats,
    tree_info: Mapping[str, Any] | None,
    items: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Read-only filter silencing inactive non-Shaman Bonded lines and mundane Charm 1..6 noise."""
    bonded_active = _has_bonded_unlock(sust_stats, tree_info, items)
    item_by_slot: dict[str, Mapping[str, Any]] = {
        str(it.get("slot") or "").strip().lower(): it
        for it in items
        if isinstance(it, Mapping) and it.get("slot")
    }
    kept: list[dict[str, Any]] = []
    for entry in raw_unparsed:
        if not isinstance(entry, Mapping):
            continue
        source = str(entry.get("source") or "")
        item_name = entry.get("item_name")
        line = str(entry.get("line") or "")
        if (
            not bonded_active
            and source != "Custom modifiers"
            and _is_bonded_modifier_line(line)
        ):
            continue
        if _is_mundane_charm_unparsed_line(
            source,
            str(item_name) if item_name is not None else None,
            line,
            item_by_slot,
        ):
            continue
        kept.append(dict(entry))
    return kept


def _detect_reverie_constant_life_flask(
    items: Sequence[Mapping[str, Any]],
    raw_unparsed: Sequence[Any],
    *,
    lua_flag: bool = False,
) -> tuple[bool, str | None]:
    """Detect Reverie-style constant non-unique Life Flask mechanic + non-unique Life Flask."""
    has_reverie_mechanic = lua_flag
    non_unique_life_flask: str | None = None

    for it in items:
        if not isinstance(it, Mapping):
            continue
        slot_nm = str(it.get("slot") or "")
        name = str(it.get("name") or "").strip()
        title = str(it.get("title") or "").strip()
        base_name = str(it.get("baseName") or "").strip()
        rarity = str(it.get("rarity") or "").strip().upper()
        raw_low = str(it.get("raw") or "").lower()
        combined_low = f"{name} {title} {base_name}".lower()

        if (
            "non-unique life flasks apply their effects constantly" in raw_low
            or (rarity == "UNIQUE" and ("reverie" in combined_low or "遐想" in combined_low))
        ):
            has_reverie_mechanic = True

        if slot_nm.startswith("Flask") and rarity != "UNIQUE":
            if "life flask" in combined_low or "生命药剂" in combined_low:
                non_unique_life_flask = name or base_name or slot_nm

    if not has_reverie_mechanic:
        for entry in raw_unparsed:
            if not isinstance(entry, Mapping):
                continue
            line_low = str(entry.get("line") or "").lower()
            if "non-unique life flasks apply their effects constantly" in line_low:
                has_reverie_mechanic = True
                break

    if has_reverie_mechanic and non_unique_life_flask is not None:
        return True, non_unique_life_flask
    return False, None


def _find_equipped_herbalism(skills_block: Mapping[str, Any] | None) -> str | None:
    if not isinstance(skills_block, Mapping):
        return None
    for grp in skills_block.get("socketGroups") or ():
        if not isinstance(grp, Mapping) or not grp.get("enabled", True):
            continue
        for gem in grp.get("gems") or ():
            if not isinstance(gem, Mapping) or not gem.get("enabled", True):
                continue
            gname = str(gem.get("name") or gem.get("nameSpec") or "").strip()
            if gname.lower().startswith("herbalism"):
                return gname
    return None


def _format_spirit_breakdown_entry(entry: Mapping[str, Any]) -> str:
    label = str(entry.get("label") or entry.get("skillName") or "Unknown")
    flat = int(round(float(entry.get("flatReserved") or 0)))
    pct = round(float(entry.get("percentReserved") or 0.0), 2)
    sup = int(round(float(entry.get("supportFlatReserved") or 0)))
    total = int(round(float(entry.get("totalReserved", entry.get("reserved", 0)) or 0)))
    item_granted = bool(entry.get("itemGranted")) or bool(entry.get("sourceItemName"))
    no_res = bool(entry.get("noReservation"))

    parts: list[str] = []
    if pct > 0.0:
        parts.append(f"{pct:g}%")
    if flat > 0:
        parts.append(str(flat))
    elif (item_granted or no_res) and pct == 0.0:
        parts.append("0 base, item-granted")
    if sup > 0:
        parts.append(f"+{sup} sup")
    if parts and (sup > 0 or pct > 0.0 or item_granted or no_res):
        detail = " ".join(parts)
        return f"{label} ({detail} = {total})" if total > 0 else f"{label} ({detail})"
    return f"{label} ({total})"


def _detect_duplicate_item_granted_spirit_groups(
    spirit_breakdown: Sequence[Any],
    spirit_reservations: Sequence[SpiritReservationEntry],
) -> list[dict[str, Any]]:
    """Detect manual Spirit skill groups duplicating an active item-granted copy."""
    rows: list[dict[str, Any]] = []
    if spirit_breakdown:
        for b in spirit_breakdown:
            if not isinstance(b, Mapping):
                continue
            lbl = str(b.get("label") or b.get("skillName") or "").strip()
            if not lbl:
                continue
            rows.append(
                {
                    "skill_name": lbl,
                    "group_index": b.get("groupIndex"),
                    "slot_name": b.get("slotName"),
                    "source_item_name": b.get("sourceItemName"),
                    "weapon_set": str(b.get("weaponSet") or "Both"),
                    "item_granted": bool(b.get("itemGranted")) or bool(b.get("sourceItemName")),
                    "no_reservation": bool(b.get("noReservation")),
                    "flat_reserved": int(round(float(b.get("flatReserved") or 0))),
                    "support_flat_reserved": int(round(float(b.get("supportFlatReserved") or 0))),
                    "total_reserved": int(round(float(b.get("totalReserved") or 0))),
                }
            )
    else:
        for sr in spirit_reservations:
            if not sr.enabled:
                continue
            rows.append(
                {
                    "skill_name": sr.skill_name,
                    "group_index": sr.group_index,
                    "slot_name": None,
                    "source_item_name": sr.source_item_name,
                    "weapon_set": sr.weapon_set,
                    "item_granted": sr.source_item_name is not None,
                    "no_reservation": sr.source_item_name is not None and sr.base_flat == 0.0,
                    "flat_reserved": int(round(sr.base_flat)),
                    "support_flat_reserved": max(0, sr.reserved - int(round(sr.base_flat))),
                    "total_reserved": sr.reserved,
                }
            )

    grants_by_skill: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if row["item_granted"] or row["no_reservation"]:
            grants_by_skill.setdefault(row["skill_name"].lower(), []).append(row)

    duplicates: list[dict[str, Any]] = []
    seen_manual: set[tuple[str, Any]] = set()
    for row in rows:
        if row["item_granted"] or row["no_reservation"] or row["total_reserved"] <= 0:
            continue
        low = row["skill_name"].lower()
        matching_grants = grants_by_skill.get(low) or []
        for grant in matching_grants:
            ws_a, ws_b = row["weapon_set"], grant["weapon_set"]
            if weapon_sets_overlap(ws_a, ws_b):
                sig = (low, row["group_index"])
                if sig not in seen_manual:
                    seen_manual.add(sig)
                    duplicates.append(
                        {
                            "skill_name": row["skill_name"],
                            "manual_group": row["group_index"],
                            "manual_total": row["total_reserved"],
                            "manual_flat": row["flat_reserved"],
                            "manual_support_flat": row["support_flat_reserved"],
                            "grant_group": grant["group_index"],
                            "grant_source": (
                                grant["source_item_name"]
                                or grant["slot_name"]
                                or "equipped item"
                            ),
                        }
                    )
                break
    return duplicates


def _resolve_audit_ws2_flags(
    sust_stats_raw: Mapping[str, Any],
    ws_raw: Mapping[str, Any],
    items: Sequence[Mapping[str, Any]],
    skills_info: Mapping[str, Any] | None,
) -> tuple[bool, bool]:
    if "ws2Populated" in sust_stats_raw or "ws2TreeConfigured" in sust_stats_raw:
        ws2_pop = bool(sust_stats_raw.get("ws2Populated"))
        ws2_tree = (not ws2_pop) and bool(sust_stats_raw.get("ws2TreeConfigured"))
        return ws2_pop, ws2_tree
    if "ws2Populated" in ws_raw or "ws2TreeConfigured" in ws_raw:
        ws2_pop = bool(ws_raw.get("ws2Populated"))
        ws2_tree = (not ws2_pop) and bool(ws_raw.get("ws2TreeConfigured"))
        return ws2_pop, ws2_tree

    has_swap_weapon = any(
        isinstance(it, Mapping)
        and str(it.get("slot") or "")
        in ("Weapon 1 Swap", "Weapon 2 Swap", "Weapon 1 Set 3", "Weapon 2 Set 3")
        for it in items
    )
    has_ws2_skill = False
    if isinstance(skills_info, Mapping):
        for sg in skills_info.get("socketGroups") or ():
            if not isinstance(sg, Mapping) or not sg.get("enabled", True):
                continue
            is_ws2_only = (
                normalize_weapon_set_label(sg.get("weaponSet")) in ("Set 2", "Set 3", "Set 2+3")
                or (sg.get("weaponSet1") is False and sg.get("weaponSet2", True) is not False)
                or str(sg.get("slot") or "")
                in ("Weapon 1 Swap", "Weapon 2 Swap", "Weapon 1 Set 3", "Weapon 2 Set 3")
            )
            if not is_ws2_only:
                continue
            gems = sg.get("gems") or ()
            if sg.get("mainActiveSkillName") or any(
                isinstance(g, Mapping) and g.get("enabled", True) and not g.get("isSupport")
                for g in gems
            ):
                has_ws2_skill = True
                break
    has_ws2_tree = (
        int(ws_raw.get("weaponSet2Passives") or 0) > 0
        or int(ws_raw.get("weaponSet3Passives") or 0) > 0
    )
    ws2_pop = has_swap_weapon or has_ws2_skill
    ws2_tree = (not ws2_pop) and has_ws2_tree
    return ws2_pop, ws2_tree


def audit_build(
    service: BuildService,
    slot: str = "main",
    *,
    apply_dewater: bool = False,
    keep: Sequence[str] | None = None,
    skill_group: int | None = None,
    overcap_target: int = 30,
    lang: str | None = None,
) -> DewateredAudit:
    zh = is_zh_language(lang)

    def _loc(en_text: str, zh_text: str) -> str:
        return _to_zh_locale(zh_text, lang) if zh else en_text

    params: dict[str, Any] = {"slot": slot, "apply": apply_dewater}
    if keep:
        params["keep"] = list(keep)
    timeout_s = max(service.bridge.request_timeout, 120.0)
    if skill_group is not None:
        sg_int = int(skill_group)
        if apply_dewater:
            exported = service.bridge.call("export_build_xml", {"slot": slot})
            service.bridge.call(
                "load_build_xml",
                {"slot": slot, "xml": exported["xml"], "skillGroup": sg_int},
            )
            res = service.bridge.call("audit_build", params, timeout=timeout_s)
        else:
            active_slot = slot
            try:
                active_slot = str(service.list_slots().get("activeSlot") or slot)
            except Exception:
                active_slot = slot
            with service._scratch_slot(
                slot, prefix="audit_sg", restore_slot=active_slot
            ) as work_slot:
                exported = service.bridge.call("export_build_xml", {"slot": work_slot})
                service.bridge.call(
                    "load_build_xml",
                    {"slot": work_slot, "xml": exported["xml"], "skillGroup": sg_int},
                )
                res = service.bridge.call(
                    "audit_build",
                    {**params, "slot": work_slot},
                    timeout=timeout_s,
                )
    else:
        res = service.bridge.call("audit_build", params, timeout=timeout_s)

    char_info = res.get("character")
    skills_info = res.get("skills") or {}
    tree_info = res.get("tree")
    sust_stats_raw = res.get("sustainableStats") or {}

    if isinstance(res.get("items"), list):
        summary_items = res["items"]
    else:
        summary_items = (
            service.bridge.call("get_build_summary", {"slot": slot, "includeItemRaw": False}).get(
                "items"
            )
            or []
        )

    unmodeled_1_0_raw = res.get("unmodeled10Elements") or []
    renamed_gems_1_0_raw = res.get("renamedGems10") or []
    quality_clamped_raw = res.get("qualityClampedItems") or []

    raw_stats = _to_build_stats(
        res.get("rawStats") or {},
        character=char_info,
        skills=skills_info,
        tree=tree_info,
        items=summary_items,
        unmodeled_1_0_elements=unmodeled_1_0_raw,
        renamed_gems_1_0=renamed_gems_1_0_raw,
        quality_clamped_items=quality_clamped_raw,
    )
    sust_stats = _to_build_stats(
        sust_stats_raw,
        character=char_info,
        skills=skills_info,
        tree=tree_info,
        items=summary_items,
        unmodeled_1_0_elements=unmodeled_1_0_raw,
        renamed_gems_1_0=renamed_gems_1_0_raw,
        quality_clamped_items=quality_clamped_raw,
    )
    ws_raw = res.get("weaponSwap") or {}
    alt_stats = (
        _to_build_stats(
            ws_raw["alternateStats"], character=char_info, skills=skills_info, tree=tree_info
        )
        if ws_raw.get("alternateStats")
        else None
    )

    raw_unparsed = res.get("unparsedModifiers") or []
    filtered_unparsed = _filter_unparsed_modifiers(
        raw_unparsed,
        sust_stats=sust_stats,
        tree_info=tree_info,
        items=summary_items,
    )

    has_reverie_life_flask, reverie_flask_name = _detect_reverie_constant_life_flask(
        summary_items,
        raw_unparsed,
        lua_flag=bool(res.get("hasReverieConstantLifeFlask")),
    )
    herbalism_gem = _find_equipped_herbalism(skills_info)

    non_unique_life_flask_slots: set[str] = set()
    any_life_flask_slots: set[str] = set()
    for it in summary_items:
        if not isinstance(it, Mapping):
            continue
        slot_nm = str(it.get("slot") or "")
        if not slot_nm.startswith("Flask"):
            continue
        comb = f"{it.get('name') or ''} {it.get('baseName') or ''}".lower()
        if "life flask" in comb or "生命药剂" in comb:
            any_life_flask_slots.add(slot_nm)
            if str(it.get("rarity") or "").strip().upper() != "UNIQUE":
                non_unique_life_flask_slots.add(slot_nm)

    stripped: list[StrippedPobFlag] = []
    for c in res.get("culprits") or []:
        flag_key = str(c.get("key") or c.get("id") or "unknown")
        if has_reverie_life_flask and (
            flag_key in non_unique_life_flask_slots or flag_key == "conditionUsingFlask"
        ):
            continue
        stripped.append(
            StrippedPobFlag(
                flag=flag_key,
                raw_value=c.get("originalValue"),
                sustainable_value=c.get("sustainableValue"),
                dps_inflation_pct=round(float(c.get("dpsInflationPct") or 0.0), 2),
                ehp_inflation_pct=round(float(c.get("ehpInflationPct") or 0.0), 2),
                reason=str(c.get("label") or c.get("category") or ""),
            )
        )

    ambiguous_grants = [str(x) for x in (skills_info.get("ambiguousGrantedSkills") or [])]
    unresolved_eq = [str(x) for x in (skills_info.get("unresolvedEquipment") or [])]
    unplaced_chakra = [str(x) for x in (skills_info.get("unplacedChakraRunes") or [])]
    empty_chakra = int(skills_info.get("emptyChakraSlots") or 0)
    warnings: list[str] = []
    for raw_warn in sust_stats.import_warnings:
        if zh and ambiguous_grants and "appear on equipped item/passive grants" in raw_warn:
            warnings.append(
                _to_zh_locale(
                    f"技能「{'、'.join(ambiguous_grants)}」同时出现在已装备物品/天赋赋予技能"
                    "与独立技能组中，两者目前均已启用（若仅使用装备赋予版本，请检查是否重复"
                    "保留精魂）。",
                    lang,
                )
            )
        elif (
            zh
            and unresolved_eq
            and raw_warn.startswith("Planner slots without full PoB item text")
        ):
            warnings.append(
                _to_zh_locale(
                    f"以下装备槽缺少完整 PoB 装备文本（{'、'.join(unresolved_eq)}），已暂留空；"
                    "其余天赋、技能与有效装备均已正常加载。",
                    lang,
                )
            )
        elif (
            zh
            and unplaced_chakra
            and raw_warn.startswith("Chakra runes without slot coordinates")
        ):
            warnings.append(
                _to_zh_locale(
                    f"以下符文纹身缺少槽位坐标（{'、'.join(unplaced_chakra)}），"
                    "其效果依赖槽位位置或超出空槽上限，未计入面板。",
                    lang,
                )
            )
        elif zh and empty_chakra > 0 and raw_warn.startswith("Runic Meridians unlocks"):
            warnings.append(
                _to_zh_locale(
                    f"「符文经络」解锁了 {empty_chakra} 个身体纹身符文槽，当前均为空"
                    "（外部/WeGame 分享接口常省略身体纹身符文，可能导致护盾/闪避/回复"
                    "/移速低于游戏内）。",
                    lang,
                )
            )
        elif zh and raw_warn.startswith("skill_group_mismatch:"):
            continue
        else:
            warnings.append(raw_warn)
    warning_codes: list[str] = []
    if ambiguous_grants:
        warning_codes.append("ambiguous_granted_skills")
    skill_weapon_sets: list[SkillWeaponSetBinding] = []
    for sg in skills_info.get("socketGroups") or []:
        if not sg.get("enabled", True):
            continue
        active_nm = sg.get("mainActiveSkillName")
        if not active_nm:
            gems_raw = sg.get("gems") or []
            active_nm = next(
                (
                    g.get("name")
                    for g in gems_raw
                    if g.get("enabled", True) and not g.get("isSupport")
                ),
                None,
            )
        if active_nm:
            skill_weapon_sets.append(
                SkillWeaponSetBinding(
                    group_index=int(sg.get("index") or 0),
                    skill_name=str(active_nm),
                    weapon_set=normalize_weapon_set_label(sg.get("weaponSet")),
                    weapon_set_locked=bool(sg.get("weaponSetLocked")),
                    slot=sg.get("slot") or None,
                    source_item_name=sg.get("sourceItemName") or None,
                    include_in_full_dps=bool(sg.get("includeInFullDPS")),
                )
            )

    spirit_breakdown_raw = (
        sust_stats_raw.get("spiritBreakdown")
        if isinstance(sust_stats_raw.get("spiritBreakdown"), list)
        else []
    )
    spirit_reservations: list[SpiritReservationEntry] = []
    for sr in skills_info.get("spiritReservations") or []:
        if not isinstance(sr, Mapping) or not sr.get("skillName"):
            continue
        spirit_reservations.append(
            SpiritReservationEntry(
                group_index=int(sr.get("groupIndex") or 0),
                skill_name=str(sr.get("skillName")),
                enabled=bool(sr.get("enabled", True)),
                weapon_set=normalize_weapon_set_label(sr.get("weaponSet")),
                active_in_weapon_set=bool(sr.get("activeInWeaponSet", True)),
                base_flat=round(float(sr.get("baseFlat") or 0.0), 2),
                base_percent=round(
                    float(sr.get("percentReserved", sr.get("basePercent", 0.0)) or 0.0), 2
                ),
                reserved=int(round(float(sr.get("totalReserved", sr.get("reserved", 0)) or 0))),
                source_item_name=sr.get("sourceItemName") or None,
            )
        )
    if not spirit_reservations and spirit_breakdown_raw:
        for sb in spirit_breakdown_raw:
            if not isinstance(sb, Mapping) or not sb.get("label"):
                continue
            spirit_reservations.append(
                SpiritReservationEntry(
                    group_index=int(sb.get("groupIndex") or 0),
                    skill_name=str(sb.get("label")),
                    enabled=True,
                    weapon_set=normalize_weapon_set_label(sb.get("weaponSet")),
                    active_in_weapon_set=True,
                    base_flat=round(float(sb.get("flatReserved") or 0.0), 2),
                    base_percent=round(float(sb.get("percentReserved") or 0.0), 2),
                    reserved=int(round(float(sb.get("totalReserved") or 0))),
                    source_item_name=sb.get("sourceItemName") or None,
                )
            )

    unselected_quests = [
        q
        for q in (
            QuestRewardStatus.model_validate(raw_q)
            for raw_q in (res.get("unselectedQuestRewards") or [])
        )
        if not _is_removed_interlude_quest(q)
    ]
    if sust_stats.level >= 65 and unselected_quests:
        warning_codes.append("unselected_quest_rewards")
        quest_labels = [f"{q.act}: {q.area}" for q in unselected_quests[:4]]
        more = f" (+{len(unselected_quests) - 4} more)" if len(unselected_quests) > 4 else ""
        more_zh = f" 等共 {len(unselected_quests)} 项" if len(unselected_quests) > 4 else ""
        warnings.append(
            _loc(
                f"{len(unselected_quests)} permanent campaign quest reward(s) are unselected "
                f"in this export ({', '.join(quest_labels)}{more}) — exported resistances, "
                "attributes, or Spirit may be lower than in-game.",
                f"导出档中有 {len(unselected_quests)} 项剧情永久奖励未勾选"
                f"（{'、'.join(quest_labels)}{more_zh}），面板抗性、属性或精魂可能低于游戏内实际值。",
            )
        )

    loaded_tree_version = (
        str(tree_info.get("treeVersion") or "").strip() if isinstance(tree_info, Mapping) else None
    ) or None
    drift_1_0_active = is_pob2_1_0_calc_drift_active(loaded_tree_version=loaded_tree_version)
    drift_items = summary_items
    drift_config: Mapping[str, Any] = (
        res.get("config") if isinstance(res.get("config"), Mapping) else {}
    )
    if drift_1_0_active and (
        not drift_config
        or not any(isinstance(it, Mapping) and it.get("raw") for it in summary_items)
    ):
        try:
            full_summary = service.bridge.call(
                "get_build_summary", {"slot": slot, "includeItemRaw": True}
            )
            if isinstance(full_summary, Mapping):
                if isinstance(full_summary.get("items"), list):
                    drift_items = full_summary["items"]
                if not drift_config and isinstance(full_summary.get("config"), Mapping):
                    drift_config = full_summary["config"]
        except (Pob2BridgeError, OSError, ValueError, TypeError):
            pass

    unknown_resists = unverified_item_resistances(filtered_unparsed)
    perm_q_codes, perm_q_warns = _audit_permanent_campaign_quests(
        sust_stats=sust_stats,
        char_info=char_info if isinstance(char_info, Mapping) else None,
        items=summary_items,
        unselected_quests=unselected_quests,
        unknown_resists=unknown_resists,
        loc=_loc,
    )
    warning_codes.extend(perm_q_codes)
    warnings.extend(perm_q_warns)
    if unknown_resists:
        warning_codes.append("unverified_item_resistances")
        warnings.append(
            _loc(
                "PoB could not calculate an equipment resistance modifier. Verify the source "
                "with the original item text or a converted PoE2DB character page before "
                "recommending resistance upgrades.",
                "PoB2 未能识别部分装备的抗性词缀，建议先核对游戏内原装备文本后再补抗性。",
            )
        )
    needs_skill_confirmation = (
        not sust_stats.skill_group_confirmed
        and sust_stats.source_skill_group != sust_stats.calculated_skill_group
    )
    if needs_skill_confirmation:
        warning_codes.append("skill_group_mismatch")
        if not any("skill_group_mismatch" in w for w in warnings):
            warnings.append(
                _loc(
                    f"The saved build selected skill group #{sust_stats.source_skill_group} "
                    f"({sust_stats.source_main_skill}). PoB2 used group "
                    f"#{sust_stats.calculated_skill_group} ({sust_stats.main_skill}). "
                    "Confirm the intended skill before choosing upgrades.",
                    f"原存档选中技能组 #{sust_stats.source_skill_group}"
                    f"（{sust_stats.source_main_skill}），"
                    f"PoB2 实际按技能组 #{sust_stats.calculated_skill_group}"
                    f"（{sust_stats.main_skill}）计算，换装前请确认主攻技能。",
                )
            )

    duplicate_lineages = _detect_duplicate_lineage_supports(skills_info)
    for lineage_name, locations in duplicate_lineages:
        warning_codes.append("duplicate_lineage_support")
        warnings.append(
            _loc(
                f"Duplicate Lineage Support '{lineage_name}' (max 1 copy per character) socketed "
                f"in {len(locations)} groups ({', '.join(locations)}) — PoE2 forbids equipping "
                "more than one copy of the same Lineage Support gem per character.",
                f"重复镶嵌血脉辅助「{lineage_name}」（每角色限带 1 颗），"
                f"出现在 {len(locations)} 组技能中（{'、'.join(locations)}），"
                "PoE2 禁止同角色装备多颗相同血脉辅助。",
            )
        )

    duplicate_granted_spirit = _detect_duplicate_item_granted_spirit_groups(
        spirit_breakdown_raw, spirit_reservations
    )
    for dup in duplicate_granted_spirit:
        warning_codes.append("duplicate_item_granted_spirit_skill")
        sup_note = (
            f" ({dup['manual_flat']} base + {dup['manual_support_flat']} supports)"
            if dup["manual_support_flat"] > 0
            else ""
        )
        m_grp = f"#{dup['manual_group']}" if dup["manual_group"] is not None else "manual"
        g_grp = f"#{dup['grant_group']}" if dup["grant_group"] is not None else "item-granted"
        warnings.append(
            _loc(
                f"Duplicate Spirit skill '{dup['skill_name']}': manual group {m_grp} reserves "
                f"{dup['manual_total']} Spirit{sup_note} alongside item-granted group {g_grp} "
                f"from {dup['grant_source']} (0 base Spirit) — disable the manual group or move "
                "supports onto the item-granted skill to reclaim Spirit.",
                f"重复精魂技能「{dup['skill_name']}」：手动技能组 {m_grp} 保留 "
                f"{dup['manual_total']} 精魂，与装备 {dup['grant_source']} 自带技能组 "
                f"{g_grp}（0 基础精魂）重复，建议关闭手动组以回收精魂。",
            )
        )

    total_dps_inf = float(res.get("totalDpsInflationPct") or 0.0)
    total_ehp_inf = float(res.get("totalEhpInflationPct") or 0.0)
    if total_dps_inf >= 25.0:
        warning_codes.append("dps_inflated")
        warnings.append(
            _loc(
                f"Configured DPS is inflated by +{total_dps_inf:.1f}% above "
                "sustainable Pinnacle Boss baseline.",
                f"当前面板秒伤较可持续巅峰首领基准虚高 +{total_dps_inf:.1f}%。",
            )
        )
    if total_ehp_inf >= 25.0:
        warning_codes.append("ehp_inflated")
        warnings.append(
            _loc(
                f"Configured EHP is inflated by +{total_ehp_inf:.1f}% above "
                "sustainable Pinnacle Boss baseline.",
                f"当前面板有效生命较可持续巅峰首领基准虚高 +{total_ehp_inf:.1f}%。",
            )
        )

    ws2_populated, ws2_tree_configured = _resolve_audit_ws2_flags(
        sust_stats_raw, ws_raw, summary_items, skills_info
    )
    _multi_ws_labels = ("Both", "All", "Set 1+2", "Set 1+3", "Set 2+3")
    has_both_generic_auras = any(
        isinstance(b, Mapping)
        and normalize_weapon_set_label(b.get("weaponSet") or "Both") in _multi_ws_labels
        and (
            int(round(float(b.get("totalReserved") or 0))) > 0
            or float(b.get("percentReserved") or 0.0) > 0.0
        )
        for b in spirit_breakdown_raw
    ) or any(
        sr.enabled
        and normalize_weapon_set_label(sr.weapon_set) in _multi_ws_labels
        and (sr.reserved > 0 or sr.base_percent > 0.0)
        for sr in spirit_reservations
    )
    is_dual_ws_spirit_overlap = False
    if sust_stats.spirit_calculated and sust_stats.spirit_unreserved < 0:
        readings = [_spirit_reading(sust_stats)]
        if alt_stats and alt_stats.spirit_calculated:
            readings.append(_spirit_reading(alt_stats))
        if spirit_breakdown_raw:
            active_res = [
                _format_spirit_breakdown_entry(b)
                for b in spirit_breakdown_raw
                if isinstance(b, Mapping)
                and (
                    int(round(float(b.get("totalReserved") or 0))) > 0
                    or float(b.get("percentReserved") or 0.0) > 0.0
                )
            ]
        else:
            active_res = [
                f"{sr.skill_name} ({sr.reserved})"
                for sr in spirit_reservations
                if sr.enabled and sr.active_in_weapon_set and sr.reserved > 0
            ]
        res_detail = f" Active reservations: {', '.join(active_res)}." if active_res else ""
        alt_spirit_ok = (
            alt_stats is not None
            and alt_stats.spirit_calculated
            and alt_stats.spirit_unreserved >= 0
        )
        if ws2_populated and (alt_spirit_ok or has_both_generic_auras):
            is_dual_ws_spirit_overlap = True
            warning_codes.append("spirit_dual_weapon_set_overlap")
            warnings.append(
                _loc(
                    f"Dual-weapon-set Spirit overlap on group #{sust_stats.calculated_skill_group} "
                    f"({sust_stats.main_skill}), "
                    + ". ".join(readings)
                    + f".{res_detail} PoB2 defaults generic persistent auras/buffs to 'Both' "
                    "weapon sets simultaneously — assign per-set buffs to Set 1 vs Set 2 in PoB2 "
                    "rather than treating this as an impossible Spirit overload.",
                    f"双武器组精魂重叠：技能组 #{sust_stats.calculated_skill_group}"
                    f"（{sust_stats.main_skill}）精魂 {sust_stats.spirit_total}，"
                    f"保留 {sust_stats.spirit_reserved}，剩余 {sust_stats.spirit_unreserved:+d}。"
                    "PoB2 默认将通用光环同时计入两套武器组，"
                    "请在 PoB2 中区分武器组 1 与武器组 2 分配。",
                )
            )
        else:
            warning_codes.append("spirit_over_reserved")
            tree_only_note = (
                " Weapon Set 2 only has passive tree overrides (no swap gear or WS2-exclusive "
                "skills), so this is a real Spirit overload."
                if ws2_tree_configured
                else " Check which set and persistent buffs are toggled on in game."
            )
            tree_only_note_zh = (
                "武器组 2 仅有天赋差异（无副手切枪或专属技能），属于真实的精魂超载。"
                if ws2_tree_configured
                else "请核对游戏内当前武器组实际开启的持续技能。"
            )
            warnings.append(
                _loc(
                    f"PoB2 skill group #{sust_stats.calculated_skill_group} "
                    f"({sust_stats.main_skill}), "
                    + ". ".join(readings)
                    + f".{res_detail}{tree_only_note}",
                    f"精魂超额保留：技能组 #{sust_stats.calculated_skill_group}"
                    f"（{sust_stats.main_skill}）精魂 {sust_stats.spirit_total}，"
                    f"保留 {sust_stats.spirit_reserved}，剩余 {sust_stats.spirit_unreserved:+d}。"
                    f"{tree_only_note_zh}",
                )
            )
    if ws_raw.get("hasWeaponSwap") and alt_stats is None:
        warning_codes.append("weapon_swap_same_set")
        warnings.append(
            f"PoB2 kept skill group #{sust_stats.calculated_skill_group} on Weapon Set "
            f"{sust_stats.weapon_set}. No separate calculation for Weapon Set "
            f"{ws_raw['alternateSet']}."
        )
    if not apply_dewater and not res.get("restoredVerified", True):
        warning_codes.append("snapshot_drift")
        warnings.append("Warning: Post-audit snapshot verification drifted.")

    combo_diag = res.get("comboDiagnostics") or {}
    verglas_pct = float(combo_diag.get("verglasExtraColdPct") or 0)
    if combo_diag.get("verglasActive") and verglas_pct > 0:
        warning_codes.append("unmodeled_verglas_crystal_life")
        icl_val = int(round(float(combo_diag.get("maxIceCrystalLife") or 0)))
        icl_sk = combo_diag.get("iceCrystalSkill") or "Frost Wall"
        v_pct = int(combo_diag["verglasExtraColdPct"])
        warnings.append(
            f"Unmodeled PoB2 interaction: {icl_sk} has {icl_val:,} Ice Crystal Life, "
            f"granting +{v_pct}% of Damage as Extra Cold via Verglas on crystal shatter "
            f"(not included in PoB2 {sust_stats.main_skill} tooltip)."
        )
    if combo_diag.get("mirrorOfRefractionActive"):
        warning_codes.append("unmodeled_mirror_of_refraction")
        warnings.append(
            _loc(
                "1.0 Nerf: Mirror of Refraction (Atziri's Rule) can NO LONGER create "
                "additional Projectiles from shattering Mirrors "
                "(https://pathofexile2.com/community/post/683).",
                "1.0 削弱：折射之镜（阿兹里的法则）在 1.0 不再通过击碎镜面产生额外投射物。",
            )
        )
    higher_groups = combo_diag.get("higherDpsGroups") or []
    if higher_groups and not sust_stats.skill_group_confirmed:
        top_alt = higher_groups[0]
        warning_codes.append("higher_dps_skill_group_available")
        warnings.append(
            f"Skill group #{top_alt['groupIndex']} ({top_alt['skillName']}) deals "
            f"{float(top_alt['sustainableDps']):,.0f} sustainable Pinnacle DPS vs "
            f"group #{sust_stats.calculated_skill_group} ({sust_stats.main_skill}, "
            f"{sust_stats.effective_dps:,.0f}) — pass --skill-group {top_alt['groupIndex']} "
            f"if {top_alt['skillName']} is your primary damage skill."
        )

    support_padding_flags = _detect_conditional_support_padding(skills_info, sust_stats)
    for sp_warn in support_padding_flags:
        if sp_warn.startswith("Conditional support"):
            warning_codes.append("conditional_support_padding")
        elif sp_warn.startswith("Inflated attack/cast speed"):
            warning_codes.append("unsustainable_speed_padding")
        warnings.append(f"[PADDING] {sp_warn}")

    inv_anti_synergies = _detect_resist_inversion_and_ignore_anti_synergies(
        skills_info=skills_info,
        items=summary_items,
        tree_info=tree_info,
        sust_stats=sust_stats,
        config_raw=res.get("config") if isinstance(res.get("config"), Mapping) else None,
        lang=lang,
    )
    for anti_code, anti_msg in inv_anti_synergies:
        if anti_code not in warning_codes:
            warning_codes.append(anti_code)
            warnings.append(anti_msg)

    if herbalism_gem and not has_reverie_life_flask:
        stripped_life_flasks = [
            sf
            for sf in stripped
            if sf.flag in any_life_flask_slots
            or sf.flag == "conditionUsingFlask"
            or ("life flask" in sf.reason.lower())
        ]
        if stripped_life_flasks:
            flask_lbl = stripped_life_flasks[0].flag
            warning_codes.append("herbalism_flask_uptime_padding")
            warnings.append(
                f"[PADDING] {herbalism_gem} amplifies temporary Life Flask recovery — active "
                f"Life Flask uptime ({flask_lbl}) was stripped as padded EHP / fake flask uptime "
                "(only permanent with Reverie + a non-unique Life Flask)."
            )

    resist_overcaps: dict[str, float] = {}
    for elem in ("Fire", "Cold", "Lightning", "Chaos"):
        ov_key = f"{elem}ResistOverCap"
        if ov_key in sust_stats_raw:
            ov_val = max(0.0, float(sust_stats_raw.get(ov_key) or 0.0))
            resist_overcaps[elem.lower()] = round(ov_val, 1)

    inactive_bonded_items = _detect_inactive_bonded_items(
        sust_stats, tree_info, summary_items, raw_unparsed
    )
    equipped_vaal_limbs = _detect_vaal_limbs(summary_items)
    vaal_limb_audit: VaalLimbAudit | None = (
        _simulate_vaal_limb_death_loss(
            service, slot, raw_stats, equipped_vaal_limbs, lang=lang
        )
        if equipped_vaal_limbs
        else None
    )

    hc_risks, pinnacle_ready, _ = _evaluate_hc_rip_risks(
        sust_stats,
        raw_pob_stats=sust_stats_raw,
        items=drift_items,
        alternate_stats=alt_stats,
        unknown_resists=unknown_resists,
        overcap_target=overcap_target,
        inactive_bonded_items=inactive_bonded_items,
        vaal_limb_audit=vaal_limb_audit,
        loaded_tree_version=loaded_tree_version,
        patch_overlay=str(res.get("patchOverlay") or "1.0"),
        lang=lang,
    )
    if is_dual_ws_spirit_overlap:
        hc_risks = [r for r in hc_risks if r.risk_id != "negative_spirit_reservation"]
        pinnacle_ready = not unknown_resists and not any(
            r.severity in ("critical", "high") for r in hc_risks
        )
    sev_zh_map = {"critical": "严重", "high": "高危", "medium": "注意", "info": "提示"}
    for risk in hc_risks:
        if risk.risk_id.startswith("uncapped_"):
            warnings.append(risk.title)
        elif risk.risk_id in (
            "thin_resist_overcap",
            "brass_dome_max_res_cap",
            "inactive_bonded_augments",
            "vaal_limbs_lost_on_death",
            "corrupted_blood_1_0_burst_doubler",
            "charm_slots_1_0_capacity",
        ):
            warning_codes.append(risk.risk_id)
            warnings.append(f"{risk.title} — {risk.summary}")
        elif risk.risk_id == "negative_life_regen":
            warning_codes.append("negative_life_regen")
            sev_tag = (
                sev_zh_map.get(risk.severity, risk.severity.upper())
                if zh
                else risk.severity.upper()
            )
            warnings.append(f"[{sev_tag}] {risk.title}")
        elif risk.severity in ("critical", "high") and risk.risk_id in (
            "bleed_poison_es_bypass",
            "chaos_2x_es_vulnerability",
            "low_pinnacle_phys_max_hit",
            "unmet_attribute_requirements",
            "unpayable_mana_cost",
        ):
            sev_tag = (
                sev_zh_map.get(risk.severity, risk.severity.upper())
                if zh
                else risk.severity.upper()
            )
            warnings.append(f"[{sev_tag}] {risk.title}")

    # Attribute headroom margins (catches razor-thin gear-swap bricks)
    attr_margins: dict[str, int] = {}
    for attr_label, have_v, req_v in (
        ("str", sust_stats.str_total, sust_stats.req_str),
        ("dex", sust_stats.dex_total, sust_stats.req_dex),
        ("int", sust_stats.int_total, sust_stats.req_int),
    ):
        if req_v > 0:
            attr_margins[attr_label] = int(have_v - req_v)

    # Weapon Swap Safety Audit (Reddit/Bilibili #1 hidden death trap)
    weapon_swap_audit: WeaponSwapAudit | None = None
    if alt_stats:
        swap_warns: list[str] = []
        if not alt_stats.attributes_met:
            swap_warns.append(
                f"Weapon Set {ws_raw.get('alternateSet', 2)} FAILS attribute requirements "
                f"(Str {alt_stats.str_total}/{alt_stats.req_str}, "
                f"Dex {alt_stats.dex_total}/{alt_stats.req_dex}, "
                f"Int {alt_stats.int_total}/{alt_stats.req_int}) — "
                "swapping silently disables gear/gems!"
            )
        if alt_stats.spirit_calculated and alt_stats.spirit_unreserved < 0:
            if (
                ws2_populated
                and sust_stats.spirit_calculated
                and sust_stats.spirit_unreserved >= 0
                and has_both_generic_auras
            ):
                warning_codes.append("spirit_dual_weapon_set_overlap")
                warnings.append(
                    f"Dual-weapon-set Spirit overlap on alternate Weapon Set "
                    f"{ws_raw.get('alternateSet', 2)}: {_spirit_reading(alt_stats)} — "
                    "PoB2 defaults generic persistent buffs to 'Both' weapon sets simultaneously."
                )
            else:
                swap_warns.append(
                    f"PoB2 skill group #{alt_stats.calculated_skill_group} "
                    f"({alt_stats.main_skill}), {_spirit_reading(alt_stats)}. "
                    "Check which reservations are enabled on this set."
                )
        newly_uncapped = []
        alternate_resistances = _elemental_resistances(alt_stats)
        for rn, (base_r, base_missing) in _elemental_resistances(sust_stats).items():
            alt_r, alt_missing = alternate_resistances[rn]
            if (
                rn not in unknown_resists
                and base_missing == 0
                and alt_missing > 0
                and alt_r < base_r
            ):
                newly_uncapped.append(rn.lower())
                swap_warns.append(
                    f"Swapping to Weapon Set {ws_raw.get('alternateSet', 2)} "
                    f"uncaps {rn} Resistance ({base_r:g}% -> {alt_r:g}%)."
                )
        ehp_drop = (
            ((sust_stats.total_ehp - alt_stats.total_ehp) / sust_stats.total_ehp * 100.0)
            if sust_stats.total_ehp > 0
            else 0.0
        )
        if ehp_drop >= 20.0:
            swap_warns.append(
                f"Swapping to Weapon Set {ws_raw.get('alternateSet', 2)} cuts TotalEHP by "
                f"-{ehp_drop:.1f}% ({sust_stats.total_ehp:,.0f} -> {alt_stats.total_ehp:,.0f})."
            )
        weapon_swap_audit = WeaponSwapAudit(
            has_weapon_swap=True,
            active_set=int(ws_raw.get("activeSet") or 1),
            alternate_set=int(ws_raw.get("alternateSet") or 2),
            alternate_skill_group=alt_stats.calculated_skill_group,
            alternate_main_skill=alt_stats.main_skill,
            weapon_set1_passives=int(ws_raw.get("weaponSet1Passives") or 0),
            weapon_set2_passives=int(ws_raw.get("weaponSet2Passives") or 0),
            weapon_set3_passives=int(ws_raw.get("weaponSet3Passives") or 0),
            alternate_full_dps=round(alt_stats.effective_dps, 2),
            alternate_total_ehp=round(alt_stats.total_ehp, 2),
            ehp_drop_pct=round(ehp_drop, 2),
            alternate_spirit_calculated=alt_stats.spirit_calculated,
            alternate_spirit_total=alt_stats.spirit_total,
            alternate_spirit_reserved=alt_stats.spirit_reserved,
            alternate_spirit_unreserved=alt_stats.spirit_unreserved,
            alternate_attributes_met=alt_stats.attributes_met,
            alternate_resists={
                "fire": round(alt_stats.fire_resist, 1),
                "cold": round(alt_stats.cold_resist, 1),
                "lightning": round(alt_stats.lightning_resist, 1),
                "chaos": round(alt_stats.chaos_resist, 1),
            },
            newly_uncapped_resists=newly_uncapped,
            swap_warnings=swap_warns,
        )
        for sw in swap_warns:
            warnings.append(f"[WEAPON SWAP] {sw}")

    bottlenecks: list[str] = []
    bottleneck_codes: list[str] = []
    if duplicate_lineages:
        first_lin, first_locs = duplicate_lineages[0]
        bottleneck_codes.append("duplicate_lineage_support")
        bottlenecks.append(
            _loc(
                f"Illegal duplicate Lineage Support '{first_lin}' across {', '.join(first_locs)} "
                "(max 1 copy per character in PoE2).",
                f"重复装备血脉辅助「{first_lin}」（{'、'.join(first_locs)}），每角色限带 1 颗。",
            )
        )
    if weapon_swap_audit and weapon_swap_audit.swap_warnings:
        bottleneck_codes.append("weapon_swap_trap")
        bottlenecks.append(
            _loc(
                f"Weapon Swap Trap: {weapon_swap_audit.swap_warnings[0]}",
                f"切武器陷阱：{weapon_swap_audit.swap_warnings[0]}",
            )
        )
    neg_regen_risk = next((r for r in hc_risks if r.risk_id == "negative_life_regen"), None)
    if neg_regen_risk is not None:
        bottleneck_codes.append("negative_life_regen")
        bottlenecks.append(
            _loc(
                f"{neg_regen_risk.title} — offset life degen with regen, leech, "
                "or constant Life Flask.",
                f"{neg_regen_risk.title} — 建议通过生命回复、生命偷取或持续生命药剂抵消扣血。",
            )
        )
    tight_attrs = [f"{k.upper()} +{v}" for k, v in attr_margins.items() if 0 <= v <= 10]
    if tight_attrs:
        bottleneck_codes.append("thin_attribute_margin")
        bottlenecks.append(
            _loc(
                f"Razor-thin attribute margin ({', '.join(tight_attrs)}) — "
                "swapping jewelry/weapons may silently disable gems or armour.",
                f"属性余量极小（{'、'.join(tight_attrs)}），更换饰品或武器时可能导致技能或装备失效。",
            )
        )
    uncapped_ele = [
        f"{rn} {val:g}% / {val + missing:g}%"
        for rn, (val, missing) in _elemental_resistances(sust_stats).items()
        if missing > 0 and rn not in unknown_resists
    ]
    if uncapped_ele:
        bottleneck_codes.append("uncapped_elemental_resistances")
        bottlenecks.append(
            _loc(
                f"Cap Elemental Resistances first ({', '.join(uncapped_ele)}) "
                "via equipment or runes.",
                f"优先补满元素抗性（{'、'.join(uncapped_ele)}），可通过装备或符文解决。",
            )
        )
    if (
        not sust_stats.chaos_immune
        and "Chaos" not in unknown_resists
        and sust_stats.level >= 75
        and sust_stats.chaos_resist < 50.0
    ):
        bottleneck_codes.append("low_chaos_resist")
        bottlenecks.append(
            _loc(
                f"Low Chaos Resistance ({sust_stats.chaos_resist:.0f}%) — Chaos deals 2x to ES; "
                "prioritize Chaos Res on Amethyst Ring / Belt / Soul Cores.",
                f"混沌抗性偏低（{sust_stats.chaos_resist:.0f}%）——PoE2 混沌伤害对护盾造成双倍损耗，"
                "优先通过紫晶戒指、腰带或塔卡提灵魂核心补足。",
            )
        )
    if not sust_stats.mana_sustainable and sust_stats.mana_per_second_cost > 0:
        bottleneck_codes.append("unsustainable_mana")
        bottlenecks.append(
            _loc(
                f"Unsustainable Mana ({sust_stats.mana_regen:.0f}/s vs "
                f"{sust_stats.mana_per_second_cost:.0f}/s cost) — check `poe2 pob calc-breakdown "
                "ManaCost` or Mana Remnants / Efficiency support.",
                f"魔力续航不足（回复 {sust_stats.mana_regen:.0f}/秒 vs 消耗 "
                f"{sust_stats.mana_per_second_cost:.0f}/秒），建议排查耗蓝或补充魔力残片/降耗辅助。",
            )
        )
    if sust_stats.level >= 75 and sust_stats.phys_max_hit < 6000.0:
        bottleneck_codes.append("low_phys_max_hit")
        bottlenecks.append(
            _loc(
                f"Low Pinnacle Physical Max Hit ({sust_stats.phys_max_hit:,.0f} < 6,000) — "
                "run `poe2 pob hc-audit` for highest-EHP defensive passives/gear.",
                f"巅峰物理最大承伤过低（{sust_stats.phys_max_hit:,.0f} < 6,000），"
                "建议运行 `poe2 pob hc-audit` 排查高性价比防御天赋与装备。",
            )
        )
    if sust_stats.level >= 70 and 0.0 < sust_stats.movement_speed_mod < 1.2:
        bottleneck_codes.append("slow_mobility")
        bottlenecks.append(
            _loc(
                f"Slow map mobility ({(sust_stats.movement_speed_mod - 1.0) * 100:+.0f}% MS) — "
                "upgrade Boots MS (30–35%) or add a travel skill (Blink/Shattering Palm/Pounce).",
                f"刷图移速偏慢（{(sust_stats.movement_speed_mod - 1.0) * 100:+.0f}% 移速），"
                "建议升级高移速鞋子（30–35%）或携带位移技能。",
            )
        )
    if sust_stats.level >= 78 and sust_stats.item_rarity_pct > 165.0:
        bottleneck_codes.append("over_invested_iir")
        bottlenecks.append(
            _loc(
                f"Over-invested Player IIR ({sust_stats.item_rarity_pct:.0f}% > 150% soft cap) — "
                "PoE2 Item Rarity hits steep diminishing returns past ~125–150%; "
                "reclaim suffixes for DPS/EHP/MS.",
                f"物品稀有度（IIR {sust_stats.item_rarity_pct:.0f}%）超过 150% 边际软上限，"
                "可将溢出后缀转投伤害、防御或移速。",
            )
        )
    elif sust_stats.level >= 78 and 0.0 <= sust_stats.item_rarity_pct < 35.0:
        warning_codes.append("low_player_iir")
        warnings.append(
            _loc(
                f"Low Player Item Rarity ({sust_stats.item_rarity_pct:.0f}% IIR) — "
                "for endgame mapping (Breach/Wildwood/Expedition), targeting ~100–125% IIR "
                "on rings/helm gives the steepest drop-tier gain.",
                f"角色物品稀有度偏低（{sust_stats.item_rarity_pct:.0f}% IIR），"
                "终局刷图建议在戒指/头盔适当堆至约 100–125% IIR。",
            )
        )
    elif sust_stats.item_rarity_pct < 0.0:
        warning_codes.append("negative_player_iir")
        warnings.append(
            _loc(
                f"Negative Player Item Rarity ({sust_stats.item_rarity_pct:+.0f}% IIR) — "
                "configured for white/Exceptional ilvl 82 crafting-base farming "
                "rather than raw currency/unique drops.",
                f"角色物品稀有度为负（{sust_stats.item_rarity_pct:+.0f}% IIR），"
                "当前偏向刷白底/高物等底材而非通货与传奇掉落。",
            )
        )
    if total_dps_inf >= 30.0:
        top_culprit = stripped[0].flag if stripped else "config"
        bottleneck_codes.append("high_pob_inflation")
        bottlenecks.append(
            _loc(
                f"High PoB inflation (+{total_dps_inf:.0f}%, top culprit: {top_culprit}) — "
                "evaluate upgrades against sustainable Pinnacle DPS rather than padded tooltip.",
                f"PoB2 面板虚高明显（+{total_dps_inf:.0f}%，主因：{top_culprit}），"
                "请以脱水后的可持续巅峰秒伤评估换装收益。",
            )
        )
    if support_padding_flags:
        bottleneck_codes.append("support_padding")
        bottlenecks.append(support_padding_flags[0])

    buff_prov_raw = res.get("buffProvenance") or {}
    buff_provenance: dict[str, list[str]] = {
        str(k): [str(v) for v in vals]
        for k, vals in buff_prov_raw.items()
        if isinstance(vals, list) and vals
    }
    flag_to_prov = {
        "multiplierRage": "Rage",
        "usePowerCharges": "PowerCharges",
        "useFrenzyCharges": "FrenzyCharges",
        "conditionEnemyCriticalWeakness": "CriticalWeakness",
        "conditionEnemyLightningExposure": "Exposure",
        "conditionEnemyColdExposure": "Exposure",
        "conditionEnemyFireExposure": "Exposure",
    }
    for sf in stripped:
        pkey = flag_to_prov.get(sf.flag.removeprefix("config:"))
        if pkey and pkey in buff_provenance:
            sf.backed_by = list(buff_provenance[pkey])

    telem_raw = res.get("activeSkillTelemetry")
    active_skill_telemetry = None
    if isinstance(telem_raw, Mapping) and telem_raw.get("skillName"):
        active_skill_telemetry = ActiveSkillTelemetry(
            skill_name=str(telem_raw.get("skillName") or ""),
            totem_limit=int(telem_raw.get("totemLimit") or 0),
            triggered_by=(
                str(telem_raw["triggeredBy"]) if telem_raw.get("triggeredBy") else None
            ),
            trigger_rate_cap=round(float(telem_raw.get("triggerRateCap") or 0.0), 3),
            skill_trigger_rate=round(float(telem_raw.get("skillTriggerRate") or 0.0), 3),
            parts=[
                SkillPartTelemetry(
                    part_index=int(p.get("partIndex") or idx),
                    label=str(p.get("label") or f"Part {idx}"),
                    combined_dps=round(float(p.get("combinedDps") or 0.0), 2),
                    average_damage=round(float(p.get("averageDamage") or 0.0), 2),
                    speed=round(float(p.get("speed") or 0.0), 3),
                    hit_chance=round(float(p.get("hitChance") or 100.0), 1),
                )
                for idx, p in enumerate(telem_raw.get("parts") or [], start=1)
                if isinstance(p, Mapping)
            ],
        )
        if active_skill_telemetry.totem_limit > 1 and sust_stats.full_dps <= 0:
            warning_codes.append("totem_per_totem_dps")
            warnings.append(
                _loc(
                    f"Per-totem PoB2 DPS: active totem limit is "
                    f"{active_skill_telemetry.totem_limit} while FullDPS is not enabled — "
                    f"multiply single-totem DPS (~{sust_stats.effective_dps:,.0f}) by active "
                    "totems placed on boss.",
                    f"单图腾 PoB2 秒伤：当前图腾上限为 {active_skill_telemetry.totem_limit} "
                    f"且未启用 FullDPS，请将单图腾秒伤（约 {sust_stats.effective_dps:,.0f}）"
                    "乘以实战放置的图腾数量。",
                )
            )
        active_parts = [p for p in active_skill_telemetry.parts if p.combined_dps > 0]
        if len(active_parts) >= 2:
            part_summary = ", ".join(
                f"{p.label}: {p.combined_dps:,.0f}" for p in active_parts[:4]
            )
            warning_codes.append("multi_part_skill_dps")
            warnings.append(
                _loc(
                    f"Multi-part skill ({active_skill_telemetry.skill_name}: {part_summary}) — "
                    "sheet DPS reflects one part only; overlapping hits or combo stages may "
                    "scale real boss/clear damage higher.",
                    f"多段技能（{active_skill_telemetry.skill_name}：{part_summary}）——"
                    "面板秒伤仅反映其中一段，重叠命中或连段机制在实战首领/清图时可能更高。",
                )
            )

    if bool(res.get("hasHeadhunter")):
        warning_codes.append("unmodeled_headhunter_buffs")
        warnings.append(
            _loc(
                "Headhunter equipped — PoB2 cannot simulate dynamic rare-monster stolen "
                "modifiers; mapping DPS/speed/EHP will far exceed static boss sheet stats.",
                "已装备猎首（Headhunter）——PoB2 无法模拟动态偷取稀有怪词缀，实际刷图伤害"
                "/移速/有效生命远高于静态首领面板。",
            )
        )

    unmodeled_mechanics = _detect_unmodeled_poe2_mechanics(
        sust_stats,
        skills_info,
        has_headhunter=bool(res.get("hasHeadhunter")),
    )
    if drift_1_0_active:
        unmodeled_mechanics.extend(
            _detect_pob2_1_0_calc_drift(
                sust_stats,
                skills_info,
                raw_pob_stats=sust_stats_raw,
                items=drift_items,
                tree_info=tree_info,
                buff_provenance=buff_provenance,
                stripped_flags=stripped,
                active_skill_telemetry=active_skill_telemetry,
                config_input=drift_config,
                quality_clamped_items=quality_clamped_raw,
                loaded_tree_version=loaded_tree_version,
                patch_overlay=str(res.get("patchOverlay") or "1.0"),
                lang=lang,
            )
        )
    unmodeled_1_0_elements = list(
        dict.fromkeys(
            str(x).strip()
            for x in (
                *unmodeled_1_0_raw,
                *sust_stats.unmodeled_1_0_elements,
            )
            if str(x).strip()
        )
    )
    if unmodeled_1_0_elements and "unmodeled_1_0_elements" not in warning_codes:
        warning_codes.append("unmodeled_1_0_elements")
        if not any(w.startswith("unmodeled_1_0_elements:") for w in warnings):
            warnings.append(
                _loc(
                    "Build includes PoE2 1.0.0 element(s) outside upstream PoB2 native data "
                    f"({', '.join(unmodeled_1_0_elements[:8])}).",
                    "构筑包含上游 PoB2 暂未原生建模的 1.0.0 元素"
                    f"（{'、'.join(unmodeled_1_0_elements[:8])}）。",
                )
            )
    patch_1_0_entity_deltas = _collect_build_1_0_entity_deltas(
        sust_stats=sust_stats,
        skills_block=skills_info,
        items=drift_items,
        tree_info=tree_info,
        config_input=drift_config,
        unmodeled_1_0_elements=unmodeled_1_0_elements,
        loaded_tree_version=loaded_tree_version,
    )
    if patch_1_0_entity_deltas and "patch_1_0_entity_deltas" not in warning_codes:
        warning_codes.append("patch_1_0_entity_deltas")
        delta_highlights = [
            f"{d['name']} ({d['entity_type']}: {d['change_type']})"
            for d in patch_1_0_entity_deltas[:6]
        ]
        more_d = (
            f" (+{len(patch_1_0_entity_deltas) - 6} more)"
            if len(patch_1_0_entity_deltas) > 6
            else ""
        )
        warnings.append(
            _loc(
                f"PoE2 1.0.0 patch-note deltas detected on {len(patch_1_0_entity_deltas)} "
                f"equipped/allocated build entities: {', '.join(delta_highlights)}{more_d} "
                f"[{_OFFICIAL_1_0_SOURCE_NOTE_EN}]",
                f"检测到当前构筑有 {len(patch_1_0_entity_deltas)} 个已装备/已点出实体在 1.0.0 "
                f"补丁中发生变动：{'、'.join(delta_highlights)}{more_d} "
                f"{_OFFICIAL_1_0_SOURCE_NOTE_ZH}",
            )
        )
    if has_reverie_life_flask:
        synergy_label = (
            f"Reverie + {reverie_flask_name} + {herbalism_gem}"
            if herbalism_gem
            else f"Reverie + {reverie_flask_name}"
        )
        herb_note = (
            f" {herbalism_gem} is exempt from fake-flask-uptime / padded-EHP warnings."
            if herbalism_gem
            else ""
        )
        herb_note_zh = (
            f" {herbalism_gem} 已豁免虚假药剂覆盖/虚高有效生命告警。"
            if herbalism_gem
            else ""
        )
        reverie_1_0_en = (
            " 1.0 nerf: Reverie now has 60–70% less Life Flask Recovery (was 40–60%, divinable; "
            "https://pathofexile2.com/community/post/683)."
        )
        reverie_1_0_zh = (
            " 1.0 削弱：Reverie 生命药剂回复总降由 40–60% 恶化至 60–70%（可神圣洗）。"
        )
        unmodeled_mechanics.append(
            UnmodeledMechanicWarning(
                code="reverie_constant_life_flask_synergy",
                skill_or_item=synergy_label,
                severity="info",
                reason=_loc(
                    f"Reverie applies non-unique Life Flask ({reverie_flask_name}) constantly — "
                    f"permanent Life Flask recovery synergy.{herb_note}{reverie_1_0_en} Note: "
                    "PoB2 does not natively model Reverie's constant Life Flask or less-recovery "
                    "modifiers in sheet regen/EHP.",
                    f"Reverie 持续施加非传奇生命药剂（{reverie_flask_name}）的常驻回复联动。"
                    f"{herb_note_zh}{reverie_1_0_zh}注：PoB2 面板回复/有效生命未原生模拟 "
                    "Reverie 常驻药剂及降低回复词缀。",
                ),
            )
        )
    for um in unmodeled_mechanics:
        if um.code not in warning_codes:
            warning_codes.append(um.code)
            warnings.append(
                _loc(
                    f"Unmodeled PoB2 mechanic ({um.skill_or_item}): {um.reason}",
                    f"PoB2 未建模机制（{um.skill_or_item}）：{um.reason}",
                )
            )

    return DewateredAudit(
        slot_name=slot,
        patch_overlay=str(res.get("patchOverlay") or ("1.0" if drift_1_0_active else "off")),
        configured_boss=res.get("configuredBoss"),
        audited_boss=res.get("auditedBoss"),
        raw_stats=raw_stats,
        sustainable_pinnacle_stats=sust_stats,
        dps_inflation_pct=round(total_dps_inf, 2),
        ehp_inflation_pct=round(total_ehp_inf, 2),
        stripped_flags=stripped,
        unparsed_modifiers=filtered_unparsed,
        skill_weapon_sets=skill_weapon_sets,
        spirit_reservations=spirit_reservations,
        unselected_quest_rewards=unselected_quests,
        active_skill_telemetry=active_skill_telemetry,
        buff_provenance=buff_provenance,
        unmodeled_mechanics=unmodeled_mechanics,
        unmodeled_1_0_elements=unmodeled_1_0_elements,
        patch_1_0_entity_deltas=patch_1_0_entity_deltas,
        warnings=warnings,
        warning_codes=list(dict.fromkeys(warning_codes)),
        bottlenecks=[] if needs_skill_confirmation else bottlenecks[:6],
        bottleneck_codes=[] if needs_skill_confirmation else bottleneck_codes[:6],
        hc_rip_risks=hc_risks,
        attribute_margins=attr_margins,
        resist_overcaps=resist_overcaps,
        inactive_bonded_items=inactive_bonded_items,
        vaal_limb_audit=vaal_limb_audit,
        weapon_swap_audit=weapon_swap_audit,
        pinnacle_ready=pinnacle_ready,
    )
