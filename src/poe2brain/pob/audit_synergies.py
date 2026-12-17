# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any

from poe2brain.config import get_gamedata_db_path
from poe2brain.i18n.resolver import is_zh_language
from poe2brain.knowledge.affinities import granted_affinity
from poe2brain.knowledge.db import GamedataDB
from poe2brain.models.builds import (
    AffinityProgress,
    BuildStats,
    UnmodeledMechanicWarning,
    weapon_set_includes,
)
from poe2brain.pob.slots import (
    ARMOUR_SLOTS,
    JEWELLERY_SLOTS,
    WEAPON_SETS,
    WEAPON_SLOTS,
    weapon_set_for_slot,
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


_LOW_LIFE_THRESHOLD_RE = re.compile(
    r"(?:considered|count(?:s|ed)?\s+as)\s+(?:being\s+)?on\s+low\s+life\s+while\s+at\s+"
    r"(\d+)%\s+of\s+maximum\s+life",
    re.IGNORECASE,
)
_PERMANENT_LOW_LIFE_RE = re.compile(
    r"\b(?:always|permanently)\s+(?:considered\s+)?on\s+low\s+life\b"
    r"|^\s*you\s+count\s+as\s+on\s+low\s+life\.?\s*$",
    re.IGNORECASE,
)


def _item_label(item: Mapping[str, Any]) -> str:
    return str(item.get("title") or item.get("name") or "").strip()


def _item_mod_lines(item: Mapping[str, Any]) -> list[str]:
    active = item.get("activeModLines")
    if isinstance(active, list):
        return [ln for line in active for ln in str(line).splitlines()]
    raw = str(item.get("raw") or item.get("rawText") or "")
    return [ln for ln in raw.splitlines() if "{disabled}" not in ln.lower()]


def _tree_node_texts(tree_info: Mapping[str, Any] | None) -> list[str]:
    texts: list[str] = []
    for bucket in ("ascendancyNodes", "keystones", "notables"):
        for node in (tree_info or {}).get(bucket) or ():
            if isinstance(node, Mapping):
                texts.append(str(node.get("name") or ""))
                texts.extend(str(stat) for stat in node.get("stats") or ())
    return texts


def _player_low_life_source(
    sust_stats: BuildStats,
    items: Sequence[Mapping[str, Any]],
    tree_info: Mapping[str, Any] | None,
) -> str | None:
    """Return the evidence that keeps the player on Low Life, or None."""
    threshold = 35.0
    texts = _tree_node_texts(tree_info)
    for item in items:
        label = _item_label(item)
        if label.lower().startswith("atziri's communion"):
            return label
        # Legacy and reworked Coward's Legacy share a name but have different Low Life mods.
        texts.extend(_item_mod_lines(item))
    for text in texts:
        if _PERMANENT_LOW_LIFE_RE.search(text):
            return text.strip()
        if m := _LOW_LIFE_THRESHOLD_RE.search(text):
            threshold = max(threshold, float(m[1]))
    if (
        "life_unreserved" in sust_stats.model_fields_set
        and sust_stats.life > 0
        and sust_stats.life_unreserved <= sust_stats.life * threshold / 100
    ):
        pct = sust_stats.life_unreserved * 100 / sust_stats.life
        return f"Life reservation ({pct:.0f}% of maximum Life unreserved)"
    return None


def _execute_padding_note(
    gem_name: str,
    sust_stats: BuildStats,
    items: Sequence[Mapping[str, Any]],
    tree_info: Mapping[str, Any] | None,
    db_path: Path | str | None,
) -> str | None:
    """Execute I/II only scale against Low-Life enemies; 1.0 Execute III also while you are."""
    entry = _live_gem_catalog([gem_name], db_path).get(gem_name.lower(), {}).get("support", {})
    if "while you are on low life" not in entry.get("description", "").lower():
        return dict(_CONDITIONAL_PADDING_SUPPORTS)["execute"]
    if _player_low_life_source(sust_stats, items, tree_info):
        return None
    return (
        f"{gem_name} deals More damage against Low-Life enemies and while you are on Low Life, "
        "but no sustained self-Low-Life source (Atziri's Communion, Coward's Legacy, Low Life "
        "threshold mods, or Life reservation) was found — check true sustained DPS."
    )


@lru_cache(maxsize=8)
def _live_gem_cache_store(
    resolved_db_path: str, mtime_ns: int
) -> dict[str, dict[str, dict[str, str]]]:
    _ = (resolved_db_path, mtime_ns)
    return {}


def _live_gem_catalog(
    names: Iterable[str],
    db_path: Path | str | None = None,
) -> dict[str, dict[str, dict[str, str]]]:
    """Map lowercase gem name -> gem_kind -> live `description`/`color` (cached by DB mtime)."""
    wanted = {str(n or "").strip().lower() for n in names} - {""}
    resolved_path = Path(db_path) if db_path is not None else get_gamedata_db_path()
    try:
        st = resolved_path.stat()
    except OSError:
        return {}
    cache = _live_gem_cache_store(str(resolved_path.resolve()), st.st_mtime_ns)
    missing = sorted(wanted - cache.keys())
    if missing:
        staged: dict[str, dict[str, dict[str, str]]] = {low: {} for low in missing}
        ph = ",".join("?" for _ in missing)
        with GamedataDB(db_path=resolved_path, auto_sync=False) as db:
            for row in db.query_all(
                f"SELECT name, gem_kind, color, description FROM gems "
                f"WHERE is_live_poe2 = 1 AND lower(name) IN ({ph})",
                tuple(missing),
            ):
                staged[str(row["name"]).lower()][str(row["gem_kind"])] = {
                    "description": str(row["description"] or ""),
                    "color": str(row["color"] or "").lower(),
                }
        cache.update(staged)
    return {low: cache[low] for low in wanted if cache.get(low)}


def _detect_conditional_support_padding(
    skills_block: Mapping[str, Any] | None,
    sust_stats: BuildStats,
    *,
    items: Sequence[Mapping[str, Any]] = (),
    tree_info: Mapping[str, Any] | None = None,
    db_path: Path | str | None = None,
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
                        if prefix == "execute":
                            note = _execute_padding_note(
                                raw_name, sust_stats, items, tree_info, db_path
                            )
                        if note:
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
    (
        "unmodeled_master_at_arms_weapon_mastery",
        (
            "lessons in war",
            "manifold master",
            "forge of the molten one",
            "tempest of the snowy peaks",
            "conduit of the stormy seas",
            "blades of the blackguard",
            "blackguard training",
        ),
        "high",
        "PoB2 does not simulate Master at Arms Weapon "
        "Mastery cross-weapon bonuses, Blackguard Mirage Strikes, or elemental weapon-swap procs.",
    ),
    (
        "unmodeled_infiltrator_heist_trap_notables",
        (
            "leave no trace",
            "target: maligaro's workshop",
            "target: the lord's labyrinth",
            "grand heist",
            "clandestine craft",
        ),
        "high",
        "PoB2 does not model Infiltrator Heist target notables (Neurotoxin poison-to-"
        "impale conversion, Izaro's Trap Coat, or Leave No Trace stealth/trap scaling).",
    ),
    (
        "unmodeled_assassin_necrotic_poison",
        ("lethal venom",),
        "high",
        "PoB2 does not convert Poison Damage to Necrotic Damage or bypass Enemy Chaos "
        "Resistance under Assassin's Lethal Venom.",
    ),
    (
        "unmodeled_shroud_hotfix4_nonlethal",
        ("=shroud",),
        "high",
        "In PoE2 1.0.0 Hotfix 4 (https://pathofexile2.com/community/post/2895), Shroud "
        "temporarily cannot kill enemies with Hits and cannot inflict Damaging Ailments.",
    ),
    (
        "unmodeled_knight_squire_banners",
        ("esteemed mentor", "summon squire", "bannerlord", "lead from the front"),
        "medium",
        "PoB2 does not simulate Knight's Squire companion equipment/attacks or "
        "Banner Valour aura stacking.",
    ),
    (
        "unmodeled_order_of_the_keepers_ring_mirror",
        ("order of the keepers", "shared teachings"),
        "medium",
        "PoB2 does not dynamically mirror Ring 1/2 modifiers across ring-sharing "
        "Ascendancy/Bloodline notables.",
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


def _group_on_weapon_set(group: Mapping[str, Any], number: int) -> bool:
    return (
        weapon_set_includes(group.get("weaponSet") or "All", number)
        and bool(group.get(f"weaponSet{number}", True))
        and weapon_set_for_slot(group.get("slot") or "") in (None, number)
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
            mods.extend(line.lower() for line in _item_mod_lines(item))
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
        bound_groups = [group for group in groups if _group_on_weapon_set(group, number)]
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
                tags = _skill_traits_for_names([skill]).get(skill.lower(), set())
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


_FRAGMENT_COUNT_LINE_RE = re.compile(
    r"fires?\s+\d+\s+(?:fragments?|shards?|projectiles?|bolts?)\s+per\s+shot"
    r"|fragments?\s+can\s+merge",
    re.IGNORECASE,
)
_MORE_RAPIDLY_LINE_RE = re.compile(
    r"(?:ignites?|poisons?|bleed(?:ing)?|ailments?|burns?|damage\s+over\s+time)\b"
    r"[^\n;]*?\bdeal\s+damage\s+\d+%\s+more\s+rapidly\b",
    re.IGNORECASE,
)
_FASTER_AILMENT_FINAL_STAT_RE = re.compile(
    r"faster_(?:burn|ignite|poison|bleed|damaging_ailment)[a-z0-9_]*_%_final",
    re.IGNORECASE,
)
_RESOURCE_CONSUME_MORE_LINE_RE = re.compile(
    r"(?:consumes?\s+\d*\s*[a-z][a-z\s]*?\bto\s+gain\s+\d+%\s+more\b"
    r"|\b\d+%\s+more\b[^\n;]*?\bper\s+[a-z]+\s+consumed\b)",
    re.IGNORECASE,
)
_PER_FRAGMENT_MORE_LINE_RE = re.compile(
    r"\b\d+%\s+more\b[^\n;]*?\bfor\s+each\s+(?:fragment|pellet|projectile|bolt|shard)\b",
    re.IGNORECASE,
)
_RESOURCE_OR_PELLET_FINAL_STAT_RE = re.compile(
    r"(?:_\+%_final_if_[a-z0-9_]+_consumed|_\+%_final_per_shotgun_pellet_hit)",
    re.IGNORECASE,
)
_GROUND_INHERIT_LINE_RE = re.compile(
    r"adds?\s+\d+%\s+of\s+this\s+(?:attack|skill|spell)'?s?\s+[^\n;]*?damage\b"
    r"[^\n;]*?\bto\s+the\s+(?:ignite|burn|ground|chill|shock|poison|damage)",
    re.IGNORECASE,
)
_GROUND_INHERIT_STAT_RE = re.compile(
    r"_permyriad_to_add_as_unscalable_damage_to_",
    re.IGNORECASE,
)
_ALT_QUALITY_PROJ_RE = re.compile(
    r"(?:base_number_of_projectiles|number_of_additional_projectiles|"
    r"additional\s+(?:projectiles?|fragments?))",
    re.IGNORECASE,
)
_ALT_QUALITY_ASCENDANCY_TEXT_RE = re.compile(
    r"(?:gem\s+quality\s+grants|secondary\s+quality|alternate\s+quality|advanced\s+thaumaturgy)",
    re.IGNORECASE,
)
_CONST_STAT_KV_RE = re.compile(
    r"^([a-z0-9_+%-]+):\s*([+-]?\d+(?:\.\d+)?)$",
    re.IGNORECASE,
)


@lru_cache(maxsize=8)
def _combo_skill_cache_store(
    resolved_db_path: str,
    mtime_ns: int,
) -> dict[str, Any]:
    _ = mtime_ns
    return {
        "db_path": resolved_db_path,
        "full_loaded": False,
        "entries": {},
    }


def _parse_skill_mechanics_rows_into_entries(
    sm_rows: Sequence[Mapping[str, Any]],
    alt_q_by_name: Mapping[str, list[str]],
    target_keys: Iterable[str],
    entries: dict[str, dict[str, Any] | None],
) -> None:
    grouped: dict[str, tuple[int, dict[str, Any]]] = {}
    for row in sm_rows:
        raw_name = str(row["name"] or "").strip()
        if not raw_name:
            continue
        sid = str(row["skill_id"] or "")
        if any(tok in sid for tok in ("Monster", "Minion", "Boss", "RogueExile", "Delirium")):
            prio = 3
        elif sid.endswith("Player") and "Ammo" not in sid and not sid.startswith("Unique"):
            prio = 0
        elif sid.endswith("Player") and not sid.startswith("Unique"):
            prio = 1
        else:
            prio = 2

        key = raw_name.lower()
        prev = grouped.get(key)
        if prev is not None and prev[0] < prio:
            continue

        types = {str(t) for t in json.loads(str(row["skill_types_json"] or "[]"))}
        stat_sets = json.loads(str(row["stat_sets_json"] or "[]"))
        stat_ids: list[str] = []
        const_lines: list[str] = []
        for st in stat_sets:
            if not isinstance(st, Mapping):
                continue
            for s_id in st.get("stats") or ():
                s_str = str(s_id).strip()
                if s_str and s_str not in stat_ids:
                    stat_ids.append(s_str)
            for c_ln in st.get("constant_stats") or ():
                clean_ln = " ".join(str(c_ln).split())
                if not clean_ln:
                    continue
                if clean_ln not in const_lines:
                    const_lines.append(clean_ln)
                m_kv = _CONST_STAT_KV_RE.match(clean_ln)
                if m_kv:
                    kv_id = m_kv.group(1).strip()
                    if kv_id and kv_id not in stat_ids:
                        stat_ids.append(kv_id)

        if prev is not None and prev[0] == prio:
            types |= prev[1]["types"]
            for s_id in prev[1]["stat_ids"]:
                if s_id not in stat_ids:
                    stat_ids.append(s_id)
            for c_ln in prev[1]["const_lines"]:
                if c_ln not in const_lines:
                    const_lines.append(c_ln)

        grouped[key] = (
            prio,
            {
                "name": raw_name,
                "types": types,
                "stat_ids": stat_ids,
                "const_lines": const_lines,
                "alt_quality_stats": list(alt_q_by_name.get(key, [])),
            },
        )

    for k, (_p, meta) in grouped.items():
        entries[k] = meta
    for tk in target_keys:
        entries.setdefault(tk, None)


def _lookup_combo_skill_metadata(
    resolved_db_path: str,
    mtime_ns: int,
    raw_names: Sequence[str],
) -> dict[str, dict[str, Any]]:
    store = _combo_skill_cache_store(resolved_db_path, mtime_ns)
    entries: dict[str, dict[str, Any] | None] = store["entries"]
    wanted_pairs: list[tuple[str, str]] = []
    seen_low: set[str] = set()
    for nm in raw_names:
        clean = str(nm or "").strip()
        low = clean.lower()
        if clean and low not in seen_low:
            seen_low.add(low)
            wanted_pairs.append((low, clean))

    missing = [(low, orig) for low, orig in wanted_pairs if low not in entries]
    if missing and not store["full_loaded"]:
        with GamedataDB(db_path=resolved_db_path, auto_sync=False) as db:
            tables = {
                str(r["name"])
                for r in db.query_all("SELECT name FROM sqlite_master WHERE type = 'table'")
            }
            if "skill_mechanics" not in tables:
                store["full_loaded"] = True
                return {}
            alt_q_by_name: dict[str, list[str]] = {}
            if len(missing) > 48:
                if "gems" in tables:
                    for grow in db.query_all(
                        "SELECT name, alt_quality_stats_json FROM gems WHERE is_live_poe2 = 1"
                    ):
                        gkey = str(grow["name"] or "").strip().lower()
                        if not gkey:
                            continue
                        for entry in json.loads(str(grow["alt_quality_stats_json"] or "[]")):
                            s_entry = str(entry).strip()
                            if s_entry and s_entry not in alt_q_by_name.setdefault(gkey, []):
                                alt_q_by_name[gkey].append(s_entry)
                sm_rows = db.query_all(
                    "SELECT skill_id, name, skill_types_json, stat_sets_json FROM skill_mechanics"
                )
                _parse_skill_mechanics_rows_into_entries(
                    sm_rows,
                    alt_q_by_name,
                    [low for low, _ in missing],
                    entries,
                )
                store["full_loaded"] = True
            else:
                q_low = [low for low, _orig in missing]
                ph = ",".join("?" for _ in q_low)
                if "gems" in tables:
                    for grow in db.query_all(
                        f"SELECT name, alt_quality_stats_json FROM gems "
                        f"WHERE is_live_poe2 = 1 AND lower(name) IN ({ph})",
                        tuple(q_low),
                    ):
                        gkey = str(grow["name"] or "").strip().lower()
                        if not gkey:
                            continue
                        for entry in json.loads(str(grow["alt_quality_stats_json"] or "[]")):
                            s_entry = str(entry).strip()
                            if s_entry and s_entry not in alt_q_by_name.setdefault(gkey, []):
                                alt_q_by_name[gkey].append(s_entry)
                sm_rows = db.query_all(
                    f"SELECT skill_id, name, skill_types_json, stat_sets_json "
                    f"FROM skill_mechanics WHERE lower(name) IN ({ph})",
                    tuple(q_low),
                )
                _parse_skill_mechanics_rows_into_entries(
                    sm_rows,
                    alt_q_by_name,
                    q_low,
                    entries,
                )

    return {
        low: entries[low]  # type: ignore[misc]
        for low, _orig in wanted_pairs
        if entries.get(low) is not None
    }


def has_alt_quality_ascendancy_scaling(
    sust_stats: BuildStats | None = None,
    tree_info: Mapping[str, Any] | None = None,
) -> bool:
    """Detect alternate-quality ascendancy scaling purely from allocated node text."""
    chunks: list[str] = []
    if sust_stats is not None:
        chunks.extend(sust_stats.ascendancy_notables)
    if isinstance(tree_info, Mapping):
        for node in tree_info.get("ascendancyNodes") or ():
            if isinstance(node, Mapping):
                chunks.append(str(node.get("name") or ""))
                chunks.extend(str(s) for s in (node.get("stats") or ()))
    return bool(_ALT_QUALITY_ASCENDANCY_TEXT_RE.search(" | ".join(chunks)))


def detect_unmodeled_combo_factors(
    skill_names: Sequence[str],
    *,
    db_path: Path | str | None = None,
    has_alt_quality_ascendancy: bool = False,
) -> tuple[bool, list[str], list[UnmodeledMechanicWarning]]:
    """Inspect active skills against `skill_mechanics` for the 4 PoB2 zero-modeled multipliers.

    Patterns detected dynamically (zero hardcoded skill-name whitelists):
    1. `merged_fragment_shotgun` — `Merging` / `projectiles_can_shotgun` multi-fragment hits
       where PoB2 computes only 1 fragment (plus alt-quality extra projectiles when present).
    2. `dot_acceleration_more_rapidly` — `deal Damage N% more rapidly` / `faster_*_%_final`
       multiplicative ailment tick-rate modifiers unmapped in PoB2 `SkillStatMap`.
    3. `resource_or_fragment_more_scaling` — resource/heat-consumed `more` ailment/hit multipliers
       and per-fragment/per-pellet `more` scaling unmapped in PoB2.
    4. `ground_damage_inheritance` — ground surfaces adding `% of this Attack's/Skill's Damage`
       to ailments (`CreatesGroundEffect` + damage inheritance), plus elemental ground absorption
       (`InteractsWithElementalGround`) when paired with an elemental ground creator.
    """
    if not skill_names:
        return False, [], []
    resolved_path = Path(db_path) if db_path is not None else get_gamedata_db_path()
    try:
        st = resolved_path.stat()
    except OSError:
        return False, [], []

    catalog = _lookup_combo_skill_metadata(
        str(resolved_path.resolve()),
        st.st_mtime_ns,
        skill_names,
    )
    if not catalog:
        return False, [], []

    dedup_skills: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for raw_sk in skill_names:
        clean = str(raw_sk or "").strip().lower()
        if not clean or clean in seen_keys:
            continue
        meta = catalog.get(clean)
        if meta is not None:
            seen_keys.add(clean)
            dedup_skills.append(meta)

    factors: list[str] = []
    warnings: list[UnmodeledMechanicWarning] = []
    has_ele_ground_creator = any(
        "CreatesGroundEffect" in m["types"] and bool(m["types"] & {"Fire", "Cold", "Lightning"})
        for m in dedup_skills
    )

    for meta in dedup_skills:
        sk_name = str(meta["name"])
        types: set[str] = meta["types"]
        stat_ids: list[str] = meta["stat_ids"]
        const_lines: list[str] = meta["const_lines"]
        alt_q_stats: list[str] = meta["alt_quality_stats"]

        # 1. Merged-fragment / shotgunning projectiles
        frag_lines = [ln for ln in const_lines if _FRAGMENT_COUNT_LINE_RE.search(ln)]
        if not frag_lines and ("Merging" in types or "projectiles_can_shotgun" in stat_ids):
            for ln in const_lines:
                m_kv = _CONST_STAT_KV_RE.match(ln)
                if (
                    m_kv
                    and m_kv.group(1).lower()
                    in ("base_number_of_projectiles", "number_of_additional_projectiles")
                    and float(m_kv.group(2)) >= 2.0
                ):
                    frag_lines.append(ln)
        if "Merging" in types or "projectiles_can_shotgun" in stat_ids or frag_lines:
            detail_parts = list(frag_lines) or ["Merging / projectiles_can_shotgun"]
            alt_proj = [a for a in alt_q_stats if _ALT_QUALITY_PROJ_RE.search(a)]
            if alt_proj and has_alt_quality_ascendancy:
                detail_parts.append(f"alt-quality extra projectiles ({'; '.join(alt_proj)})")
            detail_str = "; ".join(detail_parts)
            factors.append(
                f"merged_fragment_shotgun:{sk_name}: {detail_str} "
                "(PoB2 models single fragment only)"
            )
            warnings.append(
                UnmodeledMechanicWarning(
                    code="unmodeled_merged_fragment_shotgun",
                    skill_or_item=sk_name,
                    severity="high",
                    reason=(
                        f"PoB2 models a single projectile/fragment for {sk_name} ({detail_str}) "
                        "and does not multiply merged shotgun hits into sheet EffectiveDPS."
                    ),
                )
            )

        # 2. Multiplicative ailment / DoT acceleration (`deal Damage X% more rapidly`)
        rapid_lines = [ln for ln in const_lines if _MORE_RAPIDLY_LINE_RE.search(ln)]
        rapid_stats = [s for s in stat_ids if _FASTER_AILMENT_FINAL_STAT_RE.search(s)]
        if rapid_lines or rapid_stats:
            detail_str = "; ".join(rapid_lines or rapid_stats)
            factors.append(
                f"dot_acceleration_more_rapidly:{sk_name}: {detail_str} (unmodeled in PoB2)"
            )
            warnings.append(
                UnmodeledMechanicWarning(
                    code="unmodeled_dot_more_rapidly",
                    skill_or_item=sk_name,
                    severity="high",
                    reason=(
                        f"PoB2 does not map multiplicative ailment rate acceleration on {sk_name} "
                        f"({detail_str}) into Ignite/DoT DPS."
                    ),
                )
            )

        # 3. Resource/Heat-threshold doubling & per-fragment `more` scaling
        res_frag_lines = [
            ln
            for ln in const_lines
            if _RESOURCE_CONSUME_MORE_LINE_RE.search(ln) or _PER_FRAGMENT_MORE_LINE_RE.search(ln)
        ]
        res_frag_stats = [s for s in stat_ids if _RESOURCE_OR_PELLET_FINAL_STAT_RE.search(s)]
        if res_frag_lines or res_frag_stats:
            detail_str = "; ".join(res_frag_lines or res_frag_stats)
            factors.append(
                f"resource_or_fragment_more_scaling:{sk_name}: {detail_str} (unmodeled in PoB2)"
            )
            warnings.append(
                UnmodeledMechanicWarning(
                    code="unmodeled_heat_or_fragment_more",
                    skill_or_item=sk_name,
                    severity="high",
                    reason=(
                        f"PoB2 does not model resource-consumed or per-fragment More multipliers "
                        f"on {sk_name} ({detail_str})."
                    ),
                )
            )

        # 4. Ground / surface weapon-damage inheritance & elemental ground absorption
        ground_lines = [ln for ln in const_lines if _GROUND_INHERIT_LINE_RE.search(ln)]
        ground_stats = [s for s in stat_ids if _GROUND_INHERIT_STAT_RE.search(s)]
        if ("CreatesGroundEffect" in types and (ground_lines or ground_stats)) or ground_lines:
            detail_str = "; ".join(ground_lines or ground_stats)
            factors.append(f"ground_damage_inheritance:{sk_name}: {detail_str} (unmodeled in PoB2)")
            partners = [
                other["name"]
                for other in dedup_skills
                if other is not meta
                and any("ignite" in line.lower() for line in other["const_lines"])
            ]
            target = ", ".join(partners) or "the igniting/triggering skill"
            warnings.append(
                UnmodeledMechanicWarning(
                    code="unmodeled_ground_damage_inheritance",
                    skill_or_item=sk_name,
                    severity="high",
                    reason=(
                        f"PoB2 evaluates {sk_name} in isolation and does not add its ground "
                        f"damage inheritance ({detail_str}) into DPS for {target}."
                    ),
                )
            )
        elif "InteractsWithElementalGround" in types and has_ele_ground_creator:
            factors.append(
                f"ground_elemental_absorption:{sk_name}: InteractsWithElementalGround "
                "paired with elemental ground skill (cross-skill ground transfer unmodeled in PoB2)"
            )
            warnings.append(
                UnmodeledMechanicWarning(
                    code="unmodeled_elemental_ground_absorption",
                    skill_or_item=sk_name,
                    severity="medium",
                    reason=(
                        f"PoB2 does not transfer allied elemental ground debuffs/ignites into "
                        f"{sk_name} (InteractsWithElementalGround)."
                    ),
                )
            )

    return bool(factors), factors, warnings


def _collect_enabled_active_skill_names(
    sust_stats: BuildStats,
    skills_block: Mapping[str, Any] | None,
) -> list[str]:
    names: list[str] = []
    if sust_stats.main_skill:
        names.append(sust_stats.main_skill)
    names.extend(sust_stats.active_skills)
    if isinstance(skills_block, Mapping):
        for grp in skills_block.get("socketGroups") or []:
            if not isinstance(grp, Mapping) or not grp.get("enabled", True):
                continue
            for key in ("mainActiveSkillName", "mainActiveSkill"):
                val = str(grp.get(key) or "").strip()
                if val:
                    names.append(val)
            for gem in grp.get("gems") or []:
                if (
                    isinstance(gem, Mapping)
                    and gem.get("enabled", True)
                    and not gem.get("isSupport")
                ):
                    gname = str(gem.get("name") or gem.get("nameSpec") or "").strip()
                    if gname:
                        names.append(gname)
    return names


def _detect_unmodeled_poe2_mechanics(
    sust_stats: BuildStats,
    skills_block: Mapping[str, Any] | None,
    *,
    has_headhunter: bool = False,
    tree_info: Mapping[str, Any] | None = None,
    db_path: Path | str | None = None,
    precomputed_combo_warnings: Sequence[UnmodeledMechanicWarning] | None = None,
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
            if any((low == nd[1:]) if nd.startswith("=") else (nd in low) for nd in needles):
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

    if precomputed_combo_warnings is not None:
        dynamic_warnings = list(precomputed_combo_warnings)
    else:
        active_skill_names = _collect_enabled_active_skill_names(sust_stats, skills_block)
        _unreliable, _factors, dynamic_warnings = detect_unmodeled_combo_factors(
            active_skill_names,
            db_path=db_path,
            has_alt_quality_ascendancy=has_alt_quality_ascendancy_scaling(sust_stats, tree_info),
        )
    for dw in dynamic_warnings:
        dedup_key = f"{dw.code}:{dw.skill_or_item.lower()}"
        if dedup_key not in seen_codes:
            seen_codes.add(dedup_key)
            out.append(dw)
    return out


@lru_cache(maxsize=8)
def _skill_traits_cache_store(
    resolved_db_path: str,
    mtime_ns: int,
) -> dict[str, set[str]]:
    _ = (resolved_db_path, mtime_ns)
    return {}


def _skill_traits_for_names(
    names: Iterable[str],
    db_path: Path | str | None = None,
) -> dict[str, set[str]]:
    """Lazily resolve active gem tags + PoB skill types per skill (cached by DB path + mtime)."""
    wanted: list[tuple[str, str]] = []
    seen: set[str] = set()
    for raw in names:
        clean = str(raw or "").strip()
        low = clean.lower()
        if clean and low not in seen:
            seen.add(low)
            wanted.append((low, clean))
    if not wanted:
        return {}

    resolved_path = Path(db_path) if db_path is not None else get_gamedata_db_path()
    try:
        st = resolved_path.stat()
    except OSError:
        return {}
    cache = _skill_traits_cache_store(str(resolved_path.resolve()), st.st_mtime_ns)
    missing = [(low, orig) for low, orig in wanted if low not in cache]
    if missing:
        q_low = [low for low, _orig in missing]
        ph = ",".join("?" for _ in q_low)
        staged: dict[str, set[str]] = {low: set() for low in q_low}
        with GamedataDB(db_path=resolved_path, auto_sync=False) as db:
            for row in db.query_all(
                f"SELECT name, skill_types_json, cooldown FROM skill_mechanics "
                f"WHERE lower(name) IN ({ph})",
                tuple(q_low),
            ):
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
                    staged.setdefault(str(row["name"]).lower(), set()).update(tags)
            for row in db.query_all(
                f"SELECT name, tags_json, description FROM gems WHERE is_live_poe2 = 1 "
                f"AND gem_kind IN ('active', 'spirit') AND lower(name) IN ({ph})",
                tuple(q_low),
            ):
                tags = staged.setdefault(str(row["name"]).lower(), set())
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
        for low, tags in staged.items():
            cache.setdefault(low, set()).update(tags)
    return {low: cache[low] for low, _orig in wanted if low in cache}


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

    catalog = _skill_traits_for_names(active.keys())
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


_BLINDSPOT_COMBO_RULES: tuple[tuple[str, tuple[tuple[str, str], ...], str, str], ...] = (
    (
        "unmodeled_scrap_ordnance_cd_bypass",
        (
            ("active", "cluster grenade"),
            ("reservation", "scrap collector"),
            ("support", "second wind iii"),
        ),
        "high",
        "Scrap Collector Ordnance grants extra Grenade cooldown uses and Second Wind III recovers "
        "Life every time the skill goes on cooldown; PoB2 evaluates Cluster Grenade on its raw "
        "cooldown, so real throw rate and per-cast Life recovery exceed the sheet.",
    ),
    (
        "unmodeled_defiance_on_block",
        (("item", "defiance of destiny"), ("item", "svalinn")),
        "medium",
        "Defiance of Destiny recovers missing Life before each enemy Hit while Svalinn makes "
        "Block Lucky and shrinks Blocked damage; PoB2 does not turn this pre-hit recovery on "
        "Blocked Hits into EHP, so bare Life/EHP understates sustained tankiness.",
    ),
    (
        "unmodeled_greentusk_living_lightning_frenzy",
        (("item", "greentusk"), ("support", "living lightning")),
        "medium",
        "Greentusk with Living Lightning generates Frenzy Charges automatically at range; PoB2 "
        "does not model this generation, so strict boss checks must not zero Frenzy uptime.",
    ),
    (
        "unmodeled_double_ailment_discharge",
        (("item", "blueflame bracers"), ("support", "elemental discharge")),
        "medium",
        "Blueflame Bracers convert Fire to Cold before Gain-as-extra effects and let Cold build "
        "Ignite; PoB2 does not model Elemental Discharge consuming those Ignites (or a second "
        "Discharge source), so conversion order and double Discharge damage are missing.",
    ),
)
_SHOTGUN_TEXT_RE = re.compile(r"\bmultiple\b[^.]*?\bcan\s+hit\s+the\s+same\s+target", re.I)
_SELF_BLIND_REVERSED = "the effect of blind on you is reversed"
_BLIND_EFFECT_RE = re.compile(r"increased\s+(?:effect\s+of\s+blind|blind\s+effect)", re.I)
_RAW_ITEM_FLAG_LINES = {"corrupted", "mirrored", "unidentified", "sanctified"}
_RGB = ("r", "g", "b")
_BLINDSPOT_UNRELIABLE_CODES = {
    "unmodeled_missing_1_0_unique_mods",
    "unmodeled_scrap_ordnance_cd_bypass",
    "unmodeled_shotgun_multi_hit",
}


def _first_label(labels: Iterable[str], prefix: str) -> str:
    return next((label for label in labels if label.lower().startswith(prefix)), "")


def _pob_explicit_lines(raw: str) -> list[str] | None:
    """Explicit lines PoB2 parsed (after `Implicits: N`), or None when raw has no marker."""
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    for idx, line in enumerate(lines):
        if m := re.fullmatch(r"implicits:\s*(\d+)", line, re.I):
            tail = lines[idx + 1 + int(m[1]) :]
            return [ln for ln in tail if ln.lower() not in _RAW_ITEM_FLAG_LINES]
    return None


def _uniques_without_explicits(names: Iterable[str], db_path: Path | str | None) -> set[str]:
    wanted = sorted({n.lower() for n in names if n})
    resolved_path = Path(db_path) if db_path is not None else get_gamedata_db_path()
    if not wanted or not resolved_path.is_file():
        return set()
    ph = ",".join("?" for _ in wanted)
    with GamedataDB(db_path=resolved_path, auto_sync=False) as db:
        rows = db.query_all(
            f"SELECT name, explicits_json FROM uniques WHERE is_live_poe2 = 1 "
            f"AND lower(name) IN ({ph})",
            tuple(wanted),
        )
    return {str(r["name"]).lower() for r in rows if not json.loads(r["explicits_json"] or "[]")}


@lru_cache(maxsize=16)
def _passive_rows(
    path: Path, mtime_ns: int, version: str, ids: tuple[int, ...]
) -> dict[int, tuple[str, tuple[str, ...]]]:
    ph = ",".join("?" for _ in ids)
    with GamedataDB(db_path=path, auto_sync=False) as db:
        return {
            int(row["node_id"]): (row["name"], tuple(json.loads(row["stats_json"] or "[]")))
            for row in db.query_all(
                f"SELECT node_id, name, stats_json FROM passive_nodes WHERE tree_version = ? "
                f"AND node_id IN ({ph})",
                (version, *ids),
            )
        }


def _allocated_passives(
    tree: Mapping[str, Any], db_path: Path | str | None = None
) -> dict[int, tuple[str, tuple[str, ...]]]:
    """Use the loaded tree's variant text and fill ID-only allocations from SQLite."""
    nodes = {
        int(n["id"]): n
        for bucket in ("notables", "keystones", "ascendancyNodes")
        for n in tree.get(bucket) or ()
        if n.get("id") is not None
    }
    ids = {int(n) for n in tree.get("allocatedNodeIds") or ()} or set(nodes)
    path = Path(db_path) if db_path is not None else get_gamedata_db_path()
    rows = {}
    if ids and path.is_file():
        version = str(tree.get("treeVersion") or "1_0")
        rows = _passive_rows(path, path.stat().st_mtime_ns, version, tuple(sorted(ids))).copy()
    for nid in ids & nodes.keys():
        node = nodes[nid]
        name, stats = rows.get(nid, ("", ()))
        rows[nid] = (node.get("name") or name, tuple(node.get("stats") or stats))
    return rows


def _gem_studded_imbalance(
    groups: Sequence[Mapping[str, Any]],
    weapon_sets: Sequence[int],
    db_path: Path | str | None,
) -> UnmodeledMechanicWarning | None:
    """Compare the most numerous Support Gem colour(s) active on each configured weapon set."""
    support_names = [
        str(gem.get("name") or "")
        for group in groups
        for gem in group.get("gems") or ()
        if gem.get("enabled", True) and gem.get("isSupport")
    ]
    catalog = _live_gem_catalog(support_names, db_path)
    counts: dict[int, dict[str, int]] = {}
    for number in weapon_sets:
        tally = dict.fromkeys(_RGB, 0)
        for group in groups:
            if not _group_on_weapon_set(group, number):
                continue
            for gem in group.get("gems") or ():
                if not (gem.get("enabled", True) and gem.get("isSupport")):
                    continue
                name = str(gem.get("name") or "").lower()
                color = catalog.get(name, {}).get("support", {}).get("color")
                if color in tally:
                    tally[color] += 1
        counts[number] = tally

    def dominant(tally: Mapping[str, int]) -> tuple[str, ...]:
        top = max(tally.values())
        return tuple(c.upper() for c in _RGB if top and tally[c] == top)

    colours = {number: dominant(tally) for number, tally in counts.items()}
    if len(set(colours.values())) == 1:
        return None

    def fmt(number: int) -> str:
        tally = counts[number]
        return (
            f"Weapon Set {'I' * number} has R/G/B {tally['r']}/{tally['g']}/{tally['b']} "
            f"(most numerous: {'/'.join(colours[number]) or 'none'})"
        )

    return UnmodeledMechanicWarning(
        code="gem_studded_weapon_swap_imbalance",
        skill_or_item="Gem Studded",
        severity="critical",
        reason=(
            "Gem Studded grants its bonus for each most numerous Support Gem colour, but "
            f"{' while '.join(fmt(n) for n in counts)} — swapping weapon sets changes which "
            "Gem Studded bonuses are active."
        ),
    )


def detect_1_0_blindspots(
    sust_stats: BuildStats,
    skills_block: Mapping[str, Any] | None,
    items: Sequence[Mapping[str, Any]],
    tree_info: Mapping[str, Any] | None,
    *,
    weapon_set_count: int | None = None,
    db_path: Path | str | None = None,
) -> tuple[list[UnmodeledMechanicWarning], bool]:
    """PoE2 1.0 mechanics PoB2 mis-models; returns `(warnings, sheet_dps_unreliable)`."""
    skills = skills_block if isinstance(skills_block, Mapping) else {}
    groups = [
        g
        for g in skills.get("socketGroups") or ()
        if isinstance(g, Mapping) and g.get("enabled", True)
    ]
    item_labels = [_item_label(item) for item in items]
    out: list[UnmodeledMechanicWarning] = []

    item_lines = [line.lower() for item in items for line in _item_mod_lines(item)]
    passive_texts = _tree_node_texts(tree_info)
    for _, stats in _allocated_passives(tree_info or {}, db_path).values():
        passive_texts.extend(stats)
    blind_reversed = any(_SELF_BLIND_REVERSED in line for line in item_lines) or _first_label(
        item_labels, "decree of acuity"
    )
    blind_sources = [t for t in (*item_lines, *passive_texts) if _BLIND_EFFECT_RE.search(t)]
    if blind_reversed and blind_sources:
        out.append(
            UnmodeledMechanicWarning(
                code="pob2_self_blind_effect_unmodeled",
                skill_or_item="Decree of Acuity",
                severity="high",
                reason=(
                    "PoB2 ModParser.lua:2441 maps 'increased Blind Effect' only to EnemyModifier, "
                    f"so with Blind reversed on you the {len(blind_sources)} Blind Effect "
                    "modifier(s) never scale your own reversed Blind — actual Evasion/Accuracy "
                    "gain is under-modeled."
                ),
            )
        )

    missing_uniques: list[str] = []
    fallback: list[str] = []
    for item, label in zip(items, item_labels, strict=True):
        if str(item.get("rarity") or "").upper() not in {"UNIQUE", "RELIC"} or not label:
            continue
        explicits = _pob_explicit_lines(str(item.get("raw") or ""))
        if explicits is None:
            fallback.append(label)
        elif not explicits:
            missing_uniques.append(label)
    empty_in_data = _uniques_without_explicits(fallback, db_path)
    missing_uniques.extend(label for label in fallback if label.lower() in empty_in_data)
    for label in dict.fromkeys(missing_uniques):
        out.append(
            UnmodeledMechanicWarning(
                code="unmodeled_missing_1_0_unique_mods",
                skill_or_item=label,
                severity="high",
                reason=(
                    f"{label} has no explicit modifiers in PoB2 unique data, so PoB2 calculates it "
                    "as a 0-mod item — sheet DPS/EHP omit its 1.0 modifiers and are unreliable."
                ),
            )
        )

    reservations = [
        str(r.get("skillName") or "")
        for r in skills.get("spiritReservations") or ()
        if isinstance(r, Mapping) and r.get("enabled", True) and r.get("activeInWeaponSet", True)
    ]
    # Items and reservations apply globally. Active and support gems must share a socket group.
    sockets: list[dict[str, list[str]]] = []
    for group in groups or [{}]:  # Item-only combos also apply to builds without skills.
        labels: dict[str, list[str]] = {
            "item": item_labels,
            "reservation": reservations,
            "active": [],
            "support": [],
        }
        for gem in group.get("gems") or ():
            if not isinstance(gem, Mapping) or not gem.get("enabled", True):
                continue
            name = str(gem.get("name") or gem.get("nameSpec") or "").strip()
            labels["support" if gem.get("isSupport") else "active"].append(name)
        sockets.append(labels)

    for code, requirements, severity, reason in _BLINDSPOT_COMBO_RULES:
        for labels in sockets:
            hits = [_first_label(labels[kind], prefix) for kind, prefix in requirements]
            if not all(hits):
                continue
            out.append(
                UnmodeledMechanicWarning(
                    code=code,
                    skill_or_item=" + ".join(hits),
                    severity=severity,  # type: ignore[arg-type]
                    reason=reason,
                )
            )
            break

    actives = [name for labels in sockets for name in labels["active"]]
    catalog = _live_gem_catalog(actives, db_path)
    for name in dict.fromkeys(actives):
        text = catalog.get(name.lower(), {}).get("active", {}).get("description", "")
        if m := _SHOTGUN_TEXT_RE.search(text):
            out.append(
                UnmodeledMechanicWarning(
                    code="unmodeled_shotgun_multi_hit",
                    skill_or_item=name,
                    severity="high",
                    reason=(
                        f"{name} gem text: '{m[0]}'. PoB2 counts one hit per target, so "
                        "overlapping hits multiply real single-target DPS beyond the sheet."
                    ),
                )
            )

    allocated = {
        str(x).lower()
        for x in (*sust_stats.notables, *sust_stats.keystones, *sust_stats.ascendancy_notables)
    } | {text.lower() for text in _tree_node_texts(tree_info)}
    if "gem studded" in allocated:
        if weapon_set_count is None:
            # Shared groups can have set3 enabled even on builds with only two sets.
            has_third = (
                sust_stats.weapon_set == 3
                or bool((tree_info or {}).get("weaponSet3NodeIds"))
                or any(weapon_set_for_slot(item.get("slot") or "") == 3 for item in items)
                or any(
                    _group_on_weapon_set(g, 3)
                    and not (_group_on_weapon_set(g, 1) and _group_on_weapon_set(g, 2))
                    for g in groups
                )
            )
            weapon_set_count = 3 if has_third else 2
        if imbalance := _gem_studded_imbalance(groups, WEAPON_SETS[:weapon_set_count], db_path):
            out.append(imbalance)

    return out, any(w.code in _BLINDSPOT_UNRELIABLE_CODES for w in out)


_AFFINITY_ROLL = re.compile(r"[+-]?(?:\(-?\d+(?:\.\d+)?\s*-\s*-?\d+(?:\.\d+)?\)|\d+(?:\.\d+)?)")


def _modifier_key(line: str) -> str:
    return _AFFINITY_ROLL.sub("#", re.sub(r"^(?:\{[^}]+\})+", "", line).strip().lower())


@lru_cache(maxsize=1)
def _modifier_tags(db_path: Path) -> dict[str, set[str]]:
    """Match rolled PoB text to synced modifier tags. Keep only unambiguous tags."""
    index: dict[str, set[str]] = {}
    with GamedataDB(db_path, auto_sync=False) as db:
        for text, raw in db.query_all("SELECT DISTINCT stat_text, mod_tags_json FROM mod_tiers"):
            tags = set(json.loads(raw))
            for line in text.splitlines():
                key = _modifier_key(line)
                if key in index:
                    index[key].intersection_update(tags)
                else:
                    index[key] = tags.copy()
    return index


def audit_affinities(
    jewel: Mapping[str, Any] | None,
    items: Sequence[Mapping[str, Any]],
    stats: BuildStats,
    skills: Mapping[str, Any],
    tree: Mapping[str, Any] | None,
) -> list[AffinityProgress]:
    """The existing equipment pass supplies the socketed jewel or None."""
    if not jewel:
        return []
    ws = stats.weapon_set or stats.item_tab_weapon_set or 1
    if jewel.get("slot"):
        socket = int(jewel["slot"].removeprefix("Jewel "))
        if not tree or socket not in tree.get("allocatedJewelSocketIds", ()):
            return []
        if any(socket in tree.get(f"weaponSet{i}NodeIds", ()) for i in WEAPON_SETS if i != ws):
            return []
    rolls = [a for line in _item_mod_lines(jewel) if (a := granted_affinity(line))]
    if not rolls:
        return []

    gear = {*ARMOUR_SLOTS, *JEWELLERY_SLOTS, *WEAPON_SLOTS[ws]}
    sources = set(stats.keystones)
    for bucket in ("keystones", "ascendancyNodes"):
        for node in (tree or {}).get(bucket, ()):
            if node.get("weaponSet") in (None, 0, ws):
                sources.add(node["name"])
            else:
                sources.discard(node["name"])
    for group in skills.get("socketGroups", ()):
        if group.get("enabled", True) and _group_on_weapon_set(group, ws):
            sources.update(
                gem["name"]
                for gem in group.get("gems", ())
                if gem.get("enabled", True) and gem.get("isSupport")
            )

    tag_index = _modifier_tags(get_gamedata_db_path())
    by_slot: dict[str, set[str]] = {}
    unknown: set[str] = set()
    for item in items:
        slot = item.get("slot")
        if slot not in gear:
            continue
        sources.add(_item_label(item))
        tags = by_slot.setdefault(slot, set())
        tags.update(str(t).lower().replace(" ", "_") for t in item.get("modTags", ()))
        for line in _item_mod_lines(item):
            matched = tag_index.get(_modifier_key(line))
            if matched is None:
                unknown.add(slot)
            else:
                tags.update(matched)

    progress = []
    for roll in rolls:
        tag = roll["tag"].lower().replace(" ", "_")
        slots = sorted(slot for slot, tags in by_slot.items() if tag in tags)
        effects = roll["effect_text"].splitlines()[: len(slots)]
        active = " ".join(effects).lower()
        conflicts = {}
        if "ignore enemy" in active and "resistance" in active:
            if "Rakiata's Flow" in sources:
                conflicts["Rakiata's Flow"] = (
                    "Ignoring resistance bypasses inversion on supported hits."
                )
            if "Original Sin" in sources:
                conflicts["Original Sin"] = "Converted chaos damage bypasses elemental resistance."
        if (
            "Original Sin" in sources
            and "chaos resistance of enemies in your presence is 0" in active
        ):
            conflicts["Original Sin"] = "Both effects set nearby enemy chaos resistance to zero."
        if "Primal Hunger" in sources and "rage" in active:
            conflicts["Primal Hunger"] = (
                "Rage has no inherent effect. Maximum Rage conditions still apply."
            )
        if "Chaos Inoculation" in sources and any(
            not line.startswith(
                ("Minions ", "Companions ", "Allies ", "Chaos Resistance of Enemies")
            )
            and ("maximum life" in line.lower() or "chaos resistance" in line.lower())
            for line in effects
        ):
            conflicts["Chaos Inoculation"] = (
                "Life is fixed at one and chaos damage cannot hurt you."
            )
        shortfall = max(0, roll["required_count"] - len(slots))
        progress.append(
            AffinityProgress(
                name=roll["name_en"],
                tag=roll["tag"],
                count=len(slots),
                matching_slots=slots,
                required_count=roll["required_count"],
                shortfall=shortfall,
                unlocked=not shortfall,
                active_effects=effects,
                conflicts=conflicts,
                unverified_slots=sorted(unknown.difference(slots)),
            )
        )
    return progress
