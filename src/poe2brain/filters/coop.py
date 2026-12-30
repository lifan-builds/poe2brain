# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import errno
import json
import sqlite3
from collections.abc import Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from poe2brain.config import get_gamedata_db_path, get_pob_slot_snapshot_path
from poe2brain.discovery.mig.pob2_blindspot import find_pob2_src
from poe2brain.discovery.snapshot import _weapon_types, requirements
from poe2brain.filters.grammar import (
    FilterGamedataIndex,
    get_filter_gamedata_index,
    to_filter_class,
)
from poe2brain.i18n import translate_zh_query
from poe2brain.i18n.slang import ASCENDANCY_ZH_ALIASES
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.tree import load_passive_tree_from_sqlite
from poe2brain.models.filters import BuildFilterContext, SoundPackManifest, VisualThemeSpec
from poe2brain.ninja.xml_inspector import decode_pob2_code_to_xml, inspect_pob2_xml_or_code


def build_input_file(source: str) -> Path | None:
    if "\n" in source or source.startswith(("<", "{", "http://", "https://")):
        return None
    path = Path(source).expanduser()
    try:
        return path if path.is_file() else None
    except OSError as exc:
        if exc.errno == errno.ENAMETOOLONG:
            return None
        raise

WEAPON_FILTER_CLASSES: frozenset[str] = frozenset(
    {
        "Bows",
        "Claws",
        "Crossbows",
        "Daggers",
        "Flails",
        "One Hand Axes",
        "One Hand Maces",
        "One Hand Swords",
        "Quarterstaves",
        "Sceptres",
        "Spears",
        "Staves",
        "Talismans",
        "Traps",
        "Two Hand Axes",
        "Two Hand Maces",
        "Two Hand Swords",
        "Wands",
    }
)

_ALL_OFFHAND_FILTER_CLASSES: frozenset[str] = frozenset(
    {
        "Bucklers",
        "Crest Shields",
        "Foci",
        "Quivers",
        "Targes",
        "Tower Shields",
    }
)

OFFHAND_FILTER_CLASSES: frozenset[str] = _ALL_OFFHAND_FILTER_CLASSES

ARMOUR_FILTER_CLASSES: tuple[str, ...] = ("Body Armours", "Helmets", "Gloves", "Boots")

_SKILL_IMPLICIT_WEAPON_CLASSES: frozenset[str] = frozenset({"Sceptres", "Wands", "Staves"})


def _dedup_preserve_order(items: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(x for x in items if x))


def merge_build_filter_contexts(contexts: Sequence[BuildFilterContext]) -> BuildFilterContext:
    """Merge multiple PoB2 BuildFilterContexts into one shared co-op / multi-build party context."""
    valid_ctxs = [c for c in contexts if c is not None]
    if not valid_ctxs:
        raise ValueError("merge_build_filter_contexts requires at least one BuildFilterContext.")
    if len(valid_ctxs) == 1:
        single = valid_ctxs[0].model_copy(deep=True)
        if not single.party_members:
            ident = single.ascendancy_name or single.class_name
            if ident:
                lbl = f"{ident} ({single.main_skill})" if single.main_skill else ident
                single.party_members = [lbl]
        return single

    classes = _dedup_preserve_order([c.class_name or "" for c in valid_ctxs])
    ascendancies = _dedup_preserve_order(
        [(c.ascendancy_name or c.class_name or "") for c in valid_ctxs]
    )
    skills = _dedup_preserve_order([c.main_skill or "" for c in valid_ctxs])
    weapons = _dedup_preserve_order([w for c in valid_ctxs for w in c.weapon_filter_classes])
    offhands = _dedup_preserve_order([o for c in valid_ctxs for o in c.offhand_filter_classes])
    armour_tags = _dedup_preserve_order([t for c in valid_ctxs for t in c.preferred_armour_tags])
    resists = _dedup_preserve_order([r for c in valid_ctxs for r in c.uncapped_resists])
    equipped = _dedup_preserve_order([b for c in valid_ctxs for b in c.equipped_bases])
    target_bases = _dedup_preserve_order([b for c in valid_ctxs for b in c.target_bases])
    target_uniques = _dedup_preserve_order([u for c in valid_ctxs for u in c.target_uniques])
    target_crafting = _dedup_preserve_order(
        [item for c in valid_ctxs for item in c.target_crafting_items]
    )
    stat_gaps = _dedup_preserve_order([g for c in valid_ctxs for g in c.stat_gaps])
    budget_tier = next((c.budget_tier for c in reversed(valid_ctxs) if c.budget_tier), None)
    ilvls = [c.min_ilvl for c in valid_ctxs if c.min_ilvl is not None]
    min_ilvl = min(ilvls) if ilvls else None

    members: list[str] = []
    for c in valid_ctxs:
        if c.party_members:
            for m in c.party_members:
                if m not in members:
                    members.append(m)
        else:
            ident = c.ascendancy_name or c.class_name or "Build"
            lbl = f"{ident} ({c.main_skill})" if c.main_skill else ident
            if lbl not in members:
                members.append(lbl)

    return BuildFilterContext(
        class_name=" + ".join(classes) if classes else None,
        ascendancy_name=" + ".join(ascendancies) if ascendancies else None,
        level=max(c.level for c in valid_ctxs),
        main_skill=" + ".join(skills) if skills else None,
        weapon_filter_classes=weapons,
        offhand_filter_classes=offhands,
        preferred_armour_tags=armour_tags,
        uncapped_resists=resists,
        equipped_bases=equipped,
        party_members=members,
        target_bases=target_bases,
        target_uniques=target_uniques,
        target_crafting_items=target_crafting,
        stat_gaps=stat_gaps,
        budget_tier=budget_tier,
        min_ilvl=min_ilvl,
    )


@lru_cache(maxsize=2)
def _native_weapon_requirements(src: Path) -> dict[str, str | None]:
    """Only a single allowed weapon identifies a priority for a gearless character."""
    result = {}
    for skill_id, choices in _weapon_types(src).items():
        # PoB2 uses Staff for the martial quarterstaff on attack skills.
        weapon = choices[0] if len(choices) == 1 else None
        result[skill_id] = "Quarterstaff" if weapon == "Staff" else weapon
    return result


def _skill_weapon_classes(skill: str, idx: FilterGamedataIndex) -> list[str]:
    """Resolve the player's action, excluding hidden projectiles and proxy attacks."""
    # Loading ammunition and throwing traps can be the second granted effect.
    with GamedataDB(get_gamedata_db_path(), auto_sync=False) as db:
        row = db.query_one(
            "SELECT g.tags_json, s.skill_id, s.skill_types_json FROM gems g "
            "JOIN gem_granted_effects e ON e.gem_id = g.id "
            "JOIN skill_effect_types s USING(skill_id) "
            "WHERE g.is_live_poe2 = 1 AND g.gem_kind = 'active' AND g.name = ? COLLATE NOCASE "
            "AND s.is_hidden = 0 ORDER BY e.effect_order LIMIT 1",
            (skill,),
        )
    if not row:
        return []
    types = json.loads(row["skill_types_json"])
    tags = json.loads(row["tags_json"])
    if "UsedByProxy" in types or "UsedByTotem" in types:
        return []
    src = find_pob2_src()
    if src:
        native = _native_weapon_requirements(src)
        if row["skill_id"] in native:
            weapon = native[row["skill_id"]]
            fc = to_filter_class(weapon, idx) if weapon else None
            return [fc] if fc in WEAPON_FILTER_CLASSES else []
    if "SummonsTotem" in types:
        return []
    needs = requirements(types, tags)
    if needs:
        classes = [to_filter_class(req.removeprefix("weapon:").title(), idx) for req in needs]
        return [name for name in classes if name in WEAPON_FILTER_CLASSES]
    if "spell" in tags and "attack" not in tags and set(types) & {"Hit", "DamageOverTime"}:
        return ["Wands", "Sceptres", "Staves"]
    return []


def _infer_class_weapon_and_offhand_defaults(hint: str) -> tuple[list[str], list[str]]:
    low = translate_zh_query(hint).lower()
    if "crossbow" in low:
        return (["Crossbows"], [])
    if any(k in low for k in ("ranger", "deadeye", "pathfinder", "arrow", "bow")):
        return (["Bows"], ["Quivers"])
    if any(
        k in low
        for k in (
            "monk",
            "martial artist",
            "invoker",
            "acolyte",
            "chayula",
            "quarterstaff",
            "flurry",
            "bell",
        )
    ):
        return (["Quarterstaves"], [])
    if any(
        k in low
        for k in (
            "mercenary",
            "witchhunter",
            "gemling",
            "tactician",
            "grenade",
            "bolt",
        )
    ):
        return (["Crossbows"], [])
    if any(k in low for k in ("warrior", "titan", "warbringer", "smith", "kitava", "slam", "mace")):
        return (["Two Hand Maces", "One Hand Maces"], ["Tower Shields", "Crest Shields", "Targes"])
    if any(
        k in low for k in ("huntress", "amazon", "spirit walker", "ritualist", "spear", "companion")
    ):
        return (["Spears"], ["Bucklers"])
    if any(
        k in low
        for k in (
            "duelist",
            "knight",
            "master-at-arms",
            "master at arms",
            "sword",
            "targe",
            "cyclone",
            "eviscerate",
            "perforate",
            "arcane parry",
            "slicing winds",
            "worldcutter",
            "决斗者",
        )
    ):
        return (
            ["One Hand Swords", "Two Hand Swords"],
            ["Targes", "Tower Shields", "Crest Shields"],
        )
    if any(
        k in low
        for k in (
            "shadow",
            "assassin",
            "infiltrator",
            "dagger",
            "trap",
            "cobra lash",
            "blade vortex",
            "ethereal knives",
            "viper strike",
            "whirling blades",
            "shadow assault",
            "necrotic",
            "暗影",
        )
    ):
        return (["Daggers", "Traps"], [])
    if any(k in low for k in ("druid", "shaman", "oracle", "talisman")):
        return (["Talismans", "Staves"], [])
    return (["Wands", "Sceptres", "Staves"], ["Foci"])


def _infer_class_armour_tags(hint: str) -> list[str]:
    low = translate_zh_query(hint).lower()
    if any(
        k in low
        for k in (
            "huntress",
            "amazon",
            "spirit walker",
            "ritualist",
            "ranger",
            "deadeye",
            "pathfinder",
        )
    ):
        return ["dex_armour", "dex_int_armour"]
    if any(k in low for k in ("monk", "martial artist", "invoker", "acolyte", "chayula")):
        return ["dex_int_armour", "dex_armour"]
    if any(k in low for k in ("mercenary", "witchhunter", "gemling", "tactician")):
        return ["str_dex_armour", "dex_armour", "str_armour"]
    if any(k in low for k in ("warrior", "titan", "warbringer", "smith", "kitava")):
        return ["str_armour", "str_dex_armour"]
    if any(
        k in low
        for k in ("duelist", "knight", "master-at-arms", "master at arms", "决斗者")
    ):
        return ["str_dex_armour", "str_armour", "dex_armour"]
    if any(k in low for k in ("shadow", "assassin", "infiltrator", "暗影")):
        return ["dex_int_armour", "dex_armour", "int_armour"]
    if any(k in low for k in ("druid", "shaman", "oracle")):
        return ["str_int_armour", "int_armour"]
    if any(
        k in low
        for k in (
            "witch",
            "infernalist",
            "lich",
            "blood mage",
            "sorceress",
            "stormweaver",
            "chronomancer",
            "varashta",
        )
    ):
        return ["int_armour"]
    return ["int_armour", "dex_armour", "str_armour"]


@lru_cache(maxsize=4)
def _load_live_base_rows(
    db_path_str: str,
) -> tuple[tuple[str, str, int, tuple[str, ...]], ...]:
    """Read and cache live base_items rows from static gamedata SQLite once per DB path."""
    con = sqlite3.connect(f"file:{db_path_str}?mode=ro", uri=True)
    try:
        rows: list[tuple[str, str, int, tuple[str, ...]]] = []
        for name, ic_id, drop_lvl, tags_json in con.execute(
            """
            SELECT name, item_class, drop_level, tags_json
            FROM base_items
            WHERE is_live_poe2 = 1
               OR item_class IN (
                   'One Hand Sword', 'Two Hand Sword', 'Dagger',
                   'Trap', 'TrapTool', 'Targe', 'Tower Shield', 'Crest Shield'
               )
            """
        ):
            if not name or str(name).startswith("[DNT]"):
                continue
            rows.append(
                (
                    str(name),
                    str(ic_id or ""),
                    int(drop_lvl or 1),
                    tuple(json.loads(tags_json or "[]")),
                )
            )
        return tuple(rows)
    finally:
        con.close()


# Native PoE2 1.0.0 Day-0 launch-weekend archetypes (100% PoB2-independent).
DAY0_FILTER_ARCHETYPES: dict[str, dict[str, object]] = {
    "duelist_leveling": {
        "class_name": "Duelist",
        "ascendancy_name": "The Master at Arms",
        "level": 35,
        "main_skill": "Cyclone / Perforate",
        "weapon_filter_classes": ["One Hand Swords", "Two Hand Swords"],
        "offhand_filter_classes": ["Targes"],
        "preferred_armour_tags": ["str_dex_armour", "str_armour", "dex_armour"],
        "uncapped_resists": ["fire", "cold", "lightning"],
        "stage": "leveling",
    },
    "duelist_endgame": {
        "class_name": "Duelist",
        "ascendancy_name": "The Knight",
        "level": 85,
        "main_skill": "Eviscerate / Cyclone",
        "weapon_filter_classes": ["One Hand Swords", "Two Hand Swords"],
        "offhand_filter_classes": ["Targes"],
        "preferred_armour_tags": ["str_dex_armour", "str_armour", "dex_armour"],
        "uncapped_resists": ["chaos"],
        "stage": "endgame",
    },
    "shadow_leveling": {
        "class_name": "Shadow",
        "ascendancy_name": "The Assassin",
        "level": 35,
        "main_skill": "Cobra Lash / Poison Trap",
        "weapon_filter_classes": ["Daggers", "Traps"],
        "offhand_filter_classes": [],
        "preferred_armour_tags": ["dex_int_armour", "dex_armour", "int_armour"],
        "uncapped_resists": ["fire", "cold", "lightning"],
        "stage": "leveling",
    },
    "shadow_endgame": {
        "class_name": "Shadow",
        "ascendancy_name": "The Infiltrator",
        "level": 85,
        "main_skill": "Cluster Trap / Blade Vortex",
        "weapon_filter_classes": ["Daggers", "Traps"],
        "offhand_filter_classes": [],
        "preferred_armour_tags": ["dex_int_armour", "dex_armour", "int_armour"],
        "uncapped_resists": ["chaos"],
        "stage": "endgame",
    },
}

_DAY0_ARCHETYPE_ALIASES: dict[str, str] = {
    "duelist": "duelist_endgame",
    "duelist_sword": "duelist_endgame",
    "duelist_sword_targe": "duelist_endgame",
    "duelist_campaign": "duelist_leveling",
    "duelist_acts": "duelist_leveling",
    "决斗者开荒": "duelist_leveling",
    "剑盾": "duelist_endgame",
    "shadow": "shadow_endgame",
    "shadow_dagger": "shadow_endgame",
    "shadow_trap": "shadow_endgame",
    "shadow_dagger_trap": "shadow_endgame",
    "shadow_campaign": "shadow_leveling",
    "shadow_acts": "shadow_leveling",
    "暗影开荒": "shadow_leveling",
    "匕首陷阱": "shadow_endgame",
}


def list_day0_filter_archetypes() -> list[str]:
    """Return canonical PoE2 1.0.0 launch-weekend archetype preset names."""
    return list(DAY0_FILTER_ARCHETYPES)


def get_archetype_filter_context(
    archetype: str,
    *,
    stage: Literal["leveling", "endgame"] | None = None,
) -> BuildFilterContext:
    """Resolve a 1.0 archetype without loading PoB2."""
    raw = archetype.strip()
    raw = (
        _DAY0_ARCHETYPE_ALIASES.get(raw)
        or ASCENDANCY_ZH_ALIASES.get(raw)
        or translate_zh_query(raw)
    )
    key = raw.lower().removeprefix("the ").replace("-", "_").replace(" ", "_")
    rangers = {
        "poison_pathfinder": ("Pathfinder", "Poisonburst Arrow"),
        "ice_shot_deadeye": ("Deadeye", "Ice Shot"),
    }
    if key in rangers:
        asc, skill = rangers[key]
        return BuildFilterContext(
            class_name="Ranger",
            ascendancy_name=asc,
            main_skill=skill,
            level=35 if stage == "leveling" else 85,
            weapon_filter_classes=["Bows"],
            offhand_filter_classes=["Quivers"],
            preferred_armour_tags=["dex_armour", "dex_int_armour"],
        )

    canon = key if key in DAY0_FILTER_ARCHETYPES else _DAY0_ARCHETYPE_ALIASES.get(key)
    requested = None
    if canon is None:
        tree = load_passive_tree_from_sqlite()
        requested = next(
            (a for name, a in tree.ascendancies.items() if name.lower().replace(" ", "_") == key),
            None,
        )
        if requested:
            canon = f"{requested.class_name.lower()}_{stage or 'endgame'}"
            if canon not in DAY0_FILTER_ARCHETYPES:
                weapons, offhands = _infer_class_weapon_and_offhand_defaults(requested.name)
                return BuildFilterContext(
                    class_name=requested.class_name,
                    ascendancy_name=requested.name,
                    level=35 if stage == "leveling" else 85,
                    weapon_filter_classes=weapons,
                    offhand_filter_classes=offhands,
                    preferred_armour_tags=_infer_class_armour_tags(requested.name),
                )
    if canon is None:
        valid = ", ".join(sorted([*DAY0_FILTER_ARCHETYPES, *rangers]))
        raise ValueError(f"Unknown 1.0 filter archetype {archetype!r}. Valid: {valid}.")
    if stage is not None:
        prefix = "duelist" if canon.startswith("duelist") else "shadow"
        canon = f"{prefix}_{stage}"
    spec = DAY0_FILTER_ARCHETYPES[canon]
    w_classes = list(spec["weapon_filter_classes"])  # type: ignore[arg-type]
    o_classes = list(spec["offhand_filter_classes"])  # type: ignore[arg-type]
    a_tags = list(spec["preferred_armour_tags"])  # type: ignore[arg-type]
    resists = list(spec["uncapped_resists"])  # type: ignore[arg-type]
    cls_nm = str(spec["class_name"])
    asc_nm = requested.name if requested else str(spec["ascendancy_name"])
    skill = str(spec["main_skill"])
    return BuildFilterContext(
        class_name=cls_nm,
        ascendancy_name=asc_nm,
        level=int(spec["level"]),  # type: ignore[arg-type]
        main_skill=skill,
        weapon_filter_classes=w_classes,
        offhand_filter_classes=o_classes,
        preferred_armour_tags=a_tags,
        uncapped_resists=resists,
        equipped_bases=[],
        party_members=[f"{asc_nm} ({skill})"],
    )


def build_day0_leveling_blocks(
    ctx: BuildFilterContext,
    index: FilterGamedataIndex,
    theme: VisualThemeSpec,
    *,
    hidden_classes: frozenset[str] = frozenset(),
    sound_pack: SoundPackManifest | None = None,
    require_custom_sounds: bool = False,
) -> list[str]:
    """Emit Acts 1–6 campaign leveling blocks (`AreaLevel < 68`) for a build archetype."""
    from poe2brain.filters.sections import _quote_list, _render_show_block

    w_classes = [
        c
        for c in _dedup_preserve_order([*ctx.weapon_filter_classes, *ctx.offhand_filter_classes])
        if c in index.valid_filter_classes
    ]
    if not w_classes:
        return []
    w_classes = [c for c in w_classes if c not in hidden_classes]
    label = ctx.ascendancy_name or ctx.class_name or "Day-0 Archetype"
    blocks: list[str] = []
    for tier, rarity, classes, style in (
        ("weapons_rare", "Rare", w_classes, "build_upgrade"),
        ("weapons_magic_normal", "Normal Magic", w_classes, "b"),
        ("boots_ms", "Magic Rare", [] if "Boots" in hidden_classes else ["Boots"], "a"),
    ):
        if classes:
            blocks.append(
                _render_show_block(
                    "build_upgrade",
                    f"day0_campaign_{tier}",
                    ["AreaLevel < 68", f"Rarity {rarity}", f"Class == {_quote_list(classes)}"],
                    theme.tiers[style],
                    sound_pack=sound_pack,
                    require_custom_sounds=require_custom_sounds,
                    section_comment=(
                        f"PoE2 1.0.0 Acts 1–6 Campaign Priority ({label})" if not blocks else None
                    ),
                )
            )
    return blocks


def _build_filter_context_from_parts(
    *,
    class_name: str | None,
    ascendancy_name: str | None,
    level: int,
    main_skill: str | None,
    raw_base_names: Sequence[str],
    armour: float,
    evasion: float,
    energy_shield: float,
    fire_resist: float | None,
    cold_resist: float | None,
    lightning_resist: float | None,
    chaos_resist: float | None,
    idx: FilterGamedataIndex,
) -> BuildFilterContext:
    equipped_bases: list[str] = []
    weapon_classes: list[str] = []
    offhand_classes: list[str] = []

    base_to_ic = {
        name: ic_id for name, ic_id, _, _ in _load_live_base_rows(str(get_gamedata_db_path()))
    }

    for raw_bname in raw_base_names:
        bname = str(raw_bname or "").strip()
        if not bname:
            continue
        bname = bname.removeprefix("Runeforged ").removeprefix("Runemastered ")
        if bname not in equipped_bases:
            equipped_bases.append(bname)
        fc = to_filter_class(base_to_ic.get(bname, ""), idx)
        if not fc and bname in idx.basetype_to_classes:
            fc = next(iter(idx.basetype_to_classes[bname]), None)
        if fc in WEAPON_FILTER_CLASSES and fc not in weapon_classes:
            weapon_classes.append(fc)
        elif fc in _ALL_OFFHAND_FILTER_CLASSES and fc not in offhand_classes:
            offhand_classes.append(fc)

    class_hint = f"{class_name or ''} {ascendancy_name or ''}".strip()

    if not weapon_classes and main_skill:
        weapon_classes = _skill_weapon_classes(main_skill, idx)
    if not weapon_classes and not main_skill and class_hint:
        def_w, def_o = _infer_class_weapon_and_offhand_defaults(class_hint)
        for wc in def_w:
            if wc not in weapon_classes:
                weapon_classes.append(wc)
        for oc in def_o:
            if oc not in offhand_classes:
                offhand_classes.append(oc)
    elif not offhand_classes:
        if "Spears" in weapon_classes:
            offhand_classes.append("Bucklers")
        elif "Bows" in weapon_classes:
            offhand_classes.append("Quivers")
        elif any(w in weapon_classes for w in ("Wands", "Sceptres")) and not any(
            w in weapon_classes
            for w in ("Spears", "Bows", "Crossbows", "Quarterstaves", "Talismans", "Two Hand Maces")
        ):
            offhand_classes.append("Foci")
        elif any(w in weapon_classes for w in ("One Hand Maces", "Flails", "One Hand Swords")) and (
            "Two Hand Maces" not in weapon_classes and "Two Hand Swords" not in weapon_classes
        ):
            for sub in ("Tower Shields", "Crest Shields", "Targes"):
                if sub in idx.valid_filter_classes and sub not in offhand_classes:
                    offhand_classes.append(sub)

    ar_v = float(armour or 0.0)
    ev_v = float(evasion or 0.0)
    es_v = float(energy_shield or 0.0)
    preferred_tags: list[str] = []
    if es_v >= 400 and ev_v >= 600:
        preferred_tags.extend(["dex_int_armour", "int_armour", "dex_armour"])
    elif es_v >= 400 and ar_v >= 600:
        preferred_tags.extend(["str_int_armour", "int_armour", "str_armour"])
    elif ar_v >= 600 and ev_v >= 600:
        preferred_tags.extend(["str_dex_armour", "str_armour", "dex_armour"])
    elif es_v >= max(ar_v, ev_v, 150.0):
        preferred_tags.append("int_armour")
    elif ev_v >= max(ar_v, 150.0):
        preferred_tags.append("dex_armour")
    elif ar_v >= 150.0:
        preferred_tags.append("str_armour")
    elif class_hint:
        preferred_tags.extend(_infer_class_armour_tags(class_hint))

    uncapped: list[str] = []
    if fire_resist is not None and fire_resist < 75.0:
        uncapped.append("fire")
    if cold_resist is not None and cold_resist < 75.0:
        uncapped.append("cold")
    if lightning_resist is not None and lightning_resist < 75.0:
        uncapped.append("lightning")
    if chaos_resist is not None and chaos_resist < 40.0:
        uncapped.append("chaos")

    ident = ascendancy_name or class_name
    party_lbl = [f"{ident} ({main_skill})" if main_skill else ident] if ident else []

    return BuildFilterContext(
        class_name=class_name,
        ascendancy_name=ascendancy_name,
        level=level,
        main_skill=main_skill,
        weapon_filter_classes=weapon_classes,
        offhand_filter_classes=offhand_classes,
        preferred_armour_tags=preferred_tags,
        uncapped_resists=uncapped,
        equipped_bases=equipped_bases,
        party_members=party_lbl,
    )


def extract_build_filter_context_from_xml(
    code_or_xml: str | Path,
    *,
    index: FilterGamedataIndex | None = None,
) -> BuildFilterContext:
    """Extract BuildFilterContext in <2ms via pure-Python XML inspection (0 MB LuaJIT RSS)."""
    idx = index or get_filter_gamedata_index()
    raw_input = (
        code_or_xml.read_text(encoding="utf-8")
        if isinstance(code_or_xml, Path)
        else str(code_or_xml)
    )
    ins = inspect_pob2_xml_or_code(raw_input)
    xs = ins.xml_stats
    base_names = [
        it.base_type for it in ins.equipped_items if it.base_type and it.base_type != "Unknown"
    ]
    return _build_filter_context_from_parts(
        class_name=ins.class_name if ins.class_name != "Unknown" else None,
        ascendancy_name=ins.ascendancy_name,
        level=ins.level,
        main_skill=ins.main_skill,
        raw_base_names=base_names,
        armour=float(xs.get("Armour", 0.0)),
        evasion=float(xs.get("Evasion", 0.0)),
        energy_shield=float(xs.get("EnergyShield", ins.energy_shield)),
        fire_resist=xs.get("FireResist"),
        cold_resist=xs.get("ColdResist"),
        lightning_resist=xs.get("LightningResist"),
        chaos_resist=xs.get("ChaosResist"),
        idx=idx,
    )


def extract_build_filter_context(
    build_service: Any = None,
    *,
    pob_code: str | Path | None = None,
    slot: str = "main",
    index: FilterGamedataIndex | None = None,
) -> BuildFilterContext:
    idx = index or get_filter_gamedata_index()

    if pob_code is not None:
        raw_pob = (
            pob_code.read_text(encoding="utf-8")
            if isinstance(pob_code, Path)
            else str(pob_code).strip()
        )
        if not isinstance(pob_code, Path) and (path := build_input_file(raw_pob)) is not None:
            raw_pob = path.read_text(encoding="utf-8")

        if not raw_pob.startswith(("{", "http://", "https://")):
            xml_text = decode_pob2_code_to_xml(raw_pob)
            if xml_text:
                return extract_build_filter_context_from_xml(xml_text, index=idx)

        if build_service is None:
            raise ValueError(
                "Pass a PoB2 XML/share code, file path, or 'archetype:<name>' to generate "
                "a build-aware loot filter."
            )
        build_service.load_build(pob_code, slot=slot)
    elif build_service is None:
        snap_path = get_pob_slot_snapshot_path(slot)
        if snap_path.is_file():
            snap_xml = snap_path.read_text(encoding="utf-8")
            return extract_build_filter_context_from_xml(snap_xml, index=idx)
        raise ValueError(f"No persisted PoB2 XML snapshot found for slot {slot!r}.")

    assert build_service is not None
    summary = build_service.inspect_build(slot=slot, include_item_raw=False)
    stats = summary["stats"]
    raw_bases = [
        str(entry.get("baseName") or "").strip()
        for entry in (summary.get("items") or [])
        if isinstance(entry, Mapping)
    ]
    return _build_filter_context_from_parts(
        class_name=stats.class_name,
        ascendancy_name=stats.ascendancy_name,
        level=stats.level,
        main_skill=stats.main_skill,
        raw_base_names=raw_bases,
        armour=float(stats.armour or 0.0),
        evasion=float(stats.evasion or 0.0),
        energy_shield=float(stats.energy_shield or 0.0),
        fire_resist=stats.fire_resist,
        cold_resist=stats.cold_resist,
        lightning_resist=stats.lightning_resist,
        chaos_resist=stats.chaos_resist,
        idx=idx,
    )


def _query_top_bases_for_context(
    ctx: BuildFilterContext,
    index: FilterGamedataIndex,
    *,
    hidden_classes: frozenset[str] = frozenset(),
    covered_bases: frozenset[str] = frozenset(),
) -> tuple[list[str], list[str]]:
    """Returns balanced `(top_weapon_offhand_bases, top_armour_bases)` from `poe2.sqlite`."""
    ordered_weapon_fcs = _dedup_preserve_order(
        [*ctx.weapon_filter_classes, *ctx.offhand_filter_classes]
    )
    target_weapon_fcs = set(ordered_weapon_fcs) - hidden_classes
    target_armour_fcs = set(ARMOUR_FILTER_CLASSES) - hidden_classes
    ordered_tags = _dedup_preserve_order(ctx.preferred_armour_tags)
    want_tags = set(ordered_tags)

    weapons_by_fc: dict[str, dict[str, int]] = {fc: {} for fc in ordered_weapon_fcs}
    armours_by_slot_tag: dict[tuple[str, str], dict[str, int]] = {}

    for name, ic_id, dl, tags_tuple in _load_live_base_rows(str(get_gamedata_db_path())):
        if (
            name in covered_bases
            or name in index.dormant_or_removed_basetypes
            or name.startswith(("Runeforged ", "Runemastered "))
        ):
            continue
        fc = to_filter_class(ic_id, index)
        if not fc and name in index.basetype_to_classes:
            fc = next(iter(index.basetype_to_classes[name]), None)
        if not fc:
            continue
        if fc in target_weapon_fcs:
            prev_dl = weapons_by_fc[fc].get(name, -1)
            if dl > prev_dl:
                weapons_by_fc[fc][name] = dl
        elif fc in target_armour_fcs and dl >= 60:
            tags = set(tags_tuple)
            matched_t = [t for t in ordered_tags if t in tags]
            for mt in matched_t:
                slot_bucket = armours_by_slot_tag.setdefault((fc, mt), {})
                if dl > slot_bucket.get(name, -1):
                    slot_bucket[name] = dl

    per_fc_lists: list[list[str]] = []
    for fc in ordered_weapon_fcs:
        items_map = weapons_by_fc.get(fc) or {}
        if not items_map:
            continue
        sorted_items = sorted(items_map.items(), key=lambda kv: (-kv[1], kv[0]))
        if fc in _SKILL_IMPLICIT_WEAPON_CLASSES:
            filtered = [nm for nm, _ in sorted_items[:10]]
        else:
            max_dl = sorted_items[0][1]
            dl_floor = max(1, min(58, max_dl - 16))
            filtered = [nm for nm, dl in sorted_items if dl >= dl_floor][:10]
        if filtered:
            per_fc_lists.append(filtered)

    top_weapons: list[str] = []
    for eq_b in ctx.equipped_bases:
        if (
            eq_b not in covered_bases
            and eq_b in index.live_poe2_basetypes
            and not eq_b.startswith(("Runeforged ", "Runemastered "))
        ):
            eq_fcs = index.basetype_to_classes.get(eq_b, frozenset())
            if (eq_fcs & target_weapon_fcs) and eq_b not in top_weapons:
                top_weapons.append(eq_b)

    max_w_len = max((len(lst) for lst in per_fc_lists), default=0)
    for idx_i in range(max_w_len):
        for lst in per_fc_lists:
            if idx_i < len(lst) and lst[idx_i] not in top_weapons:
                top_weapons.append(lst[idx_i])
                if len(top_weapons) >= 36:
                    break
        if len(top_weapons) >= 36:
            break

    armour_lists: list[list[str]] = []
    for mt in ordered_tags:
        for fc in ARMOUR_FILTER_CLASSES:
            bucket = armours_by_slot_tag.get((fc, mt))
            if not bucket:
                continue
            sorted_a = sorted(bucket.items(), key=lambda kv: (-kv[1], kv[0]))
            armour_lists.append([nm for nm, _ in sorted_a[:4]])

    top_armours: list[str] = []
    for eq_b in ctx.equipped_bases:
        if (
            eq_b not in covered_bases
            and eq_b in index.live_poe2_basetypes
            and not eq_b.startswith(("Runeforged ", "Runemastered "))
        ):
            eq_fcs = index.basetype_to_classes.get(eq_b, frozenset())
            if (eq_fcs & target_armour_fcs) and eq_b not in top_armours and want_tags:
                top_armours.append(eq_b)

    max_a_len = max((len(lst) for lst in armour_lists), default=0)
    for idx_i in range(max_a_len):
        for lst in armour_lists:
            if idx_i < len(lst) and lst[idx_i] not in top_armours:
                top_armours.append(lst[idx_i])
                if len(top_armours) >= 40:
                    break
        if len(top_armours) >= 40:
            break

    return top_weapons, top_armours


def resolve_combined_build_context(
    build_service: Any | None,
    index: FilterGamedataIndex,
    *,
    build_context: BuildFilterContext | None = None,
    build_contexts: Sequence[BuildFilterContext] | None = None,
    pob_code: str | None = None,
    pob_codes: Sequence[str] | None = None,
    pob_slot: str | None = None,
    pob_slots: Sequence[str] | None = None,
) -> BuildFilterContext | None:
    collected: list[BuildFilterContext] = []
    if build_context is not None:
        collected.append(build_context)
    if build_contexts:
        collected.extend(c for c in build_contexts if c is not None)

    if build_service is not None or pob_code or pob_codes:
        if pob_code is not None and not collected:
            collected.append(
                extract_build_filter_context(
                    build_service,
                    pob_code=pob_code,
                    slot=pob_slot or "main",
                    index=index,
                )
            )
        elif pob_slot is not None and not collected and not pob_slots and not pob_codes:
            collected.append(
                extract_build_filter_context(
                    build_service,
                    slot=pob_slot,
                    index=index,
                )
            )
        for idx_c, code_str in enumerate(pob_codes or ()):
            collected.append(
                extract_build_filter_context(
                    build_service,
                    pob_code=code_str,
                    slot=f"_filter_coop_{idx_c}",
                    index=index,
                )
            )
        for slot_name in pob_slots or ():
            collected.append(
                extract_build_filter_context(
                    build_service,
                    slot=slot_name,
                    index=index,
                )
            )

    if not collected:
        return None
    return merge_build_filter_contexts(collected)
