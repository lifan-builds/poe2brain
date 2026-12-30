# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Guide build specifications and shared PoB2 XML serialization."""

from __future__ import annotations

import base64
import re
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import chain
from xml.sax.saxutils import escape as xml_escape
from xml.sax.saxutils import quoteattr as xml_quoteattr

from poe2brain.i18n import translate_zh_query
from poe2brain.i18n.slang import ASCENDANCY_ZH_ALIASES
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.tree import PassiveTree, try_load_passive_tree
from poe2brain.pob.slots import SLOT_ALIASES as _SLOT_NAME_MAP
from poe2brain.pob.slots import WEAPON_SETS, weapon_set_for_slot

# Canonical PoE2 class/ascendancy fallback mapping when passive tree JSON is unavailable.
_FALLBACK_ASCENDANCY_TO_CLASS: dict[str, tuple[str, str]] = {
    "titan": ("Warrior", "Titan"),
    "warbringer": ("Warrior", "Warbringer"),
    "smithofkitava": ("Warrior", "Smith of Kitava"),
    "deadeye": ("Ranger", "Deadeye"),
    "pathfinder": ("Ranger", "Pathfinder"),
    "amazon": ("Huntress", "Amazon"),
    "ritualist": ("Huntress", "Ritualist"),
    "witchhunter": ("Mercenary", "Witchhunter"),
    "gemlinglegionnaire": ("Mercenary", "Gemling Legionnaire"),
    "tactician": ("Mercenary", "Tactician"),
    "stormweaver": ("Sorceress", "Stormweaver"),
    "chronomancer": ("Sorceress", "Chronomancer"),
    "discipleofvarashta": ("Sorceress", "Disciple of Varashta"),
    "bloodmage": ("Witch", "Blood Mage"),
    "infernalist": ("Witch", "Infernalist"),
    "lich": ("Witch", "Lich"),
    "abyssallich": ("Witch", "Abyssal Lich"),
    "invoker": ("Monk", "Invoker"),
    "acolyteofchayula": ("Monk", "Acolyte of Chayula"),
    "martialartist": ("Monk", "Martial Artist"),
    "shaman": ("Druid", "Shaman"),
    "oracle": ("Druid", "Oracle"),
    "spiritwalker": ("Huntress", "Spirit Walker"),
    "knight": ("Duelist", "Knight"),
    "theknight": ("Duelist", "Knight"),
    "masteratarms": ("Duelist", "Master at Arms"),
    "themasteratarms": ("Duelist", "Master at Arms"),
    "assassin": ("Shadow", "Assassin"),
    "theassassin": ("Shadow", "Assassin"),
    "infiltrator": ("Shadow", "Infiltrator"),
    "theinfiltrator": ("Shadow", "Infiltrator"),
}
_FALLBACK_CLASSES: dict[str, str] = {
    "warrior": "Warrior",
    "ranger": "Ranger",
    "huntress": "Huntress",
    "mercenary": "Mercenary",
    "sorceress": "Sorceress",
    "witch": "Witch",
    "monk": "Monk",
    "druid": "Druid",
    "duelist": "Duelist",
    "shadow": "Shadow",
    # PoE2 internal class codes used in Maxroll planner payloads
    "strfoura": "Warrior",
    "strfourb": "Warrior",
    "strfour": "Warrior",
    "dexfoura": "Ranger",
    "dexfourb": "Huntress",
    "intfoura": "Witch",
    "intfourb": "Sorceress",
    "strdexfoura": "Mercenary",
    "strdexfourb": "Mercenary",
    "strintfoura": "Druid",
    "strintfourb": "Druid",
    "dexintfoura": "Monk",
    "dexintfourb": "Monk",
}
_FALLBACK_ASCENDANCY_INTERNAL_IDS: dict[str, tuple[str, str]] = {
    "ranger1": ("Ranger", "Deadeye"),
    "ranger3": ("Ranger", "Pathfinder"),
    "huntress1": ("Huntress", "Amazon"),
    "huntress2": ("Huntress", "Spirit Walker"),
    "huntress3": ("Huntress", "Ritualist"),
    "warrior1": ("Warrior", "Titan"),
    "warrior2": ("Warrior", "Warbringer"),
    "warrior3": ("Warrior", "Smith of Kitava"),
    "mercenary1": ("Mercenary", "Tactician"),
    "mercenary2": ("Mercenary", "Witchhunter"),
    "mercenary3": ("Mercenary", "Gemling Legionnaire"),
    "druid1": ("Druid", "Oracle"),
    "druid2": ("Druid", "Shaman"),
    "witch1": ("Witch", "Infernalist"),
    "witch2": ("Witch", "Blood Mage"),
    "witch3": ("Witch", "Lich"),
    "witch3b": ("Witch", "Abyssal Lich"),
    "sorceress1": ("Sorceress", "Stormweaver"),
    "sorceress2": ("Sorceress", "Chronomancer"),
    "sorceress3": ("Sorceress", "Disciple of Varashta"),
    "monk1": ("Monk", "Martial Artist"),
    "monk2": ("Monk", "Invoker"),
    "monk3": ("Monk", "Acolyte of Chayula"),
    "duelist1": ("Duelist", "Master at Arms"),
    "duelist2": ("Duelist", "Knight"),
    "shadow1": ("Shadow", "Assassin"),
    "shadow2": ("Shadow", "Infiltrator"),
}


@dataclass(slots=True)
class GuideGemSpec:
    name: str
    is_support: bool = False
    level: int = 20
    quality: int = 0
    enabled: bool = True


@dataclass(slots=True)
class GuideSkillGroup:
    gems: list[GuideGemSpec] = field(default_factory=list)
    label: str = ""
    slot: str | None = None
    enabled: bool = True
    is_main: bool = False
    weapon_set: int | None = None


@dataclass(slots=True)
class GuideItemSpec:
    slot: str
    name: str = ""
    base_type: str = ""
    rarity: str = "RARE"
    item_level: int = 82
    quality: int = 0
    implicits: list[str] = field(default_factory=list)
    explicits: list[str] = field(default_factory=list)
    enchants: list[str] = field(default_factory=list)
    runes: list[str] = field(default_factory=list)
    anoint: str | None = None
    raw_text: str | None = None


@dataclass(slots=True)
class GuideBuildSpec:
    title: str
    class_name: str
    ascendancy_name: str | None = None
    level: int = 90
    skill_groups: list[GuideSkillGroup] = field(default_factory=list)
    items: list[GuideItemSpec] = field(default_factory=list)
    passive_node_ids: list[int] = field(default_factory=list)
    weapon_set1_node_ids: list[int] = field(default_factory=list)
    weapon_set2_node_ids: list[int] = field(default_factory=list)
    weapon_set3_node_ids: list[int] = field(default_factory=list)
    variant_overrides: dict[int, int] = field(default_factory=dict)
    mastery_effects: dict[int, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def _norm_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.strip().lower())


def encode_pob2_xml_to_code(xml_text: str) -> str:
    """Encode `<PathOfBuilding2>` XML into a URL-safe base64 zlib share code."""
    return base64.urlsafe_b64encode(zlib.compress(xml_text.encode("utf-8"), level=9)).decode(
        "ascii"
    )


@lru_cache(maxsize=1)
def _load_gem_lookup() -> dict[str, tuple[str, str]]:
    """Return `{name_lower: (gem_id, gem_kind)}` from bundled SQLite gamedata."""
    out: dict[str, tuple[str, str]] = {}
    try:
        with GamedataDB() as db:
            rows = db.query_all("SELECT id, name, gem_kind FROM gems")
    except (OSError, ValueError):
        return out
    for row in rows:
        name = str(row["name"] or "").strip()
        if not name:
            continue
        low = name.lower()
        gid = str(row["id"] or "").strip()
        kind = str(row["gem_kind"] or "active").strip().lower()
        # Prefer primary `/Gems/` paths over legacy `/Gem/` rows when both exist.
        if low not in out or ("/gems/" in gid.lower() and "/gems/" not in out[low][0].lower()):
            out[low] = (gid, kind)
    return out


def _resolve_class_and_ascendancy(
    raw_class: str | None,
    raw_ascendancy: str | None,
) -> tuple[str, str | None, int, int, str, str, str | None]:
    """Resolve class, ascendancy, tree IDs, internal IDs, and tree version."""
    tree = try_load_passive_tree()
    raw_class = translate_zh_query(raw_class or "")
    raw_ascendancy = (raw_ascendancy or "").strip()
    raw_ascendancy = ASCENDANCY_ZH_ALIASES.get(raw_ascendancy, raw_ascendancy)
    cls_norm = _norm_key(re.sub(r"^The\s+", "", raw_class.strip(), flags=re.I))
    asc_norm = _norm_key(re.sub(r"^The\s+", "", raw_ascendancy, flags=re.I))

    resolved_cls: str | None = None
    resolved_asc: str | None = None

    if tree is not None:
        if asc_norm:
            for asc_name, asc_info in tree.ascendancies.items():
                if (
                    _norm_key(asc_name) == asc_norm
                    or _norm_key(asc_info.internal_id or "") == asc_norm
                ):
                    resolved_cls = asc_info.class_name
                    resolved_asc = asc_name
                    break
        if resolved_cls is None and cls_norm:
            for asc_name, asc_info in tree.ascendancies.items():
                if (
                    _norm_key(asc_name) == cls_norm
                    or _norm_key(asc_info.internal_id or "") == cls_norm
                ):
                    resolved_cls = asc_info.class_name
                    resolved_asc = asc_name
                    break
        if resolved_cls is None and cls_norm:
            for cls_name in tree.classes:
                if _norm_key(cls_name) == cls_norm:
                    resolved_cls = cls_name
                    break

    if resolved_cls is None:
        if asc_norm in _FALLBACK_ASCENDANCY_TO_CLASS:
            resolved_cls, resolved_asc = _FALLBACK_ASCENDANCY_TO_CLASS[asc_norm]
        elif asc_norm in _FALLBACK_ASCENDANCY_INTERNAL_IDS:
            resolved_cls, resolved_asc = _FALLBACK_ASCENDANCY_INTERNAL_IDS[asc_norm]
        elif cls_norm in _FALLBACK_ASCENDANCY_TO_CLASS:
            resolved_cls, resolved_asc = _FALLBACK_ASCENDANCY_TO_CLASS[cls_norm]
        elif cls_norm in _FALLBACK_ASCENDANCY_INTERNAL_IDS:
            resolved_cls, resolved_asc = _FALLBACK_ASCENDANCY_INTERNAL_IDS[cls_norm]
        elif cls_norm in _FALLBACK_CLASSES:
            resolved_cls = _FALLBACK_CLASSES[cls_norm]

    if resolved_cls is None:
        resolved_cls = raw_class.strip() or "Ranger"
    if resolved_asc is None and raw_ascendancy and raw_ascendancy.strip().lower() != "none":
        resolved_asc = raw_ascendancy.strip()

    cls_idx = 0
    asc_idx = 0
    cls_internal = resolved_cls
    asc_internal = resolved_asc or ""
    tree_ver: str | None = "1_0"

    if tree is not None:
        tree_ver = tree.tree_version or "1_0"
        cls_info = tree.classes.get(resolved_cls)
        if cls_info is not None:
            cls_idx = int(cls_info.class_index)
            cls_internal = str(cls_info.class_id)
        if resolved_asc and resolved_asc in tree.ascendancies:
            asc_info = tree.ascendancies[resolved_asc]
            asc_idx = int(asc_info.ascendancy_id)
            asc_internal = str(asc_info.internal_id or resolved_asc)

    return resolved_cls, resolved_asc, cls_idx, asc_idx, cls_internal, asc_internal, tree_ver


def _normalize_slot_name(raw_slot: str) -> str:
    cleaned = raw_slot.strip()
    if not cleaned:
        return "Ring 1"
    mapped = _SLOT_NAME_MAP.get(_norm_key(cleaned))
    if mapped:
        return mapped
    return cleaned


def _format_pob2_item_text(item: GuideItemSpec) -> str:
    if item.raw_text and item.raw_text.strip():
        return item.raw_text.strip()

    rarity = (item.rarity or "RARE").strip().upper()
    if rarity not in {"NORMAL", "MAGIC", "RARE", "UNIQUE", "RELIC"}:
        rarity = "RARE"

    title = item.name.strip()
    base = item.base_type.strip()
    if not base and title:
        base = title
    if not title and base:
        title = base

    lines: list[str] = [f"Rarity: {rarity}"]
    if rarity in {"RARE", "UNIQUE", "RELIC"} and base:
        if title and title.lower() != base.lower():
            lines.append(title)
            lines.append(base)
        elif rarity == "RARE":
            lines.append(f"Rare {base}")
            lines.append(base)
        else:
            lines.append(base)
    else:
        lines.append(base or title or "Iron Ring")

    lines.append(f"Item Level: {max(1, int(item.item_level or 82))}")
    if item.quality > 0:
        lines.append(f"Quality: {int(item.quality)}")
    for rune in item.runes:
        r_clean = str(rune).strip()
        if r_clean:
            lines.append(f"Rune: {r_clean}")

    implicit_lines: list[str] = []
    if item.anoint and item.anoint.strip():
        anoint_txt = item.anoint.strip()
        if not anoint_txt.lower().startswith("allocates "):
            anoint_txt = f"Allocates {anoint_txt}"
        implicit_lines.append(f"{{enchant}}{anoint_txt}")
    for ench in item.enchants:
        e_clean = str(ench).strip()
        if e_clean:
            implicit_lines.append(e_clean if e_clean.startswith("{") else f"{{enchant}}{e_clean}")
    for imp in item.implicits:
        i_clean = str(imp).strip()
        if i_clean:
            implicit_lines.append(i_clean)

    lines.append(f"Implicits: {len(implicit_lines)}")
    lines.extend(implicit_lines)
    for exp in item.explicits:
        x_clean = str(exp).strip()
        if x_clean:
            lines.append(x_clean)
    return "\n".join(lines)


def _get_1_0_gem_reverse_rename_map() -> dict[str, str]:
    fallback = {
        "shockburst shards": "Galvanic Shards",
        "galvanic rounds": "Shockburst Rounds",
        "projected mirage": "Mirage Archer",
        "surprise attack": "Blind I",
        "blinding potency": "Blind II",
        "find weakness": "Ambush",
    }
    try:
        from poe2brain.knowledge.patch_deltas import get_1_0_reverse_rename_map

        loaded = get_1_0_reverse_rename_map("gem")
        if loaded:
            return loaded
    except (ImportError, OSError, ValueError):
        return fallback
    return fallback


def passive_allocations(
    tree: PassiveTree | None,
    hashes: Sequence[int],
    weapon_sets: dict[int, list[int]],
    unmodeled: list[str],
) -> tuple[list[int], dict[int, list[int]]]:
    """Keep the first allocation of each hash across the main tree and all weapon sets."""
    nodes = list(dict.fromkeys(chain(hashes, *weapon_sets.values())))
    if tree is not None and tree.nodes:
        known = tree.nodes
        allocated = [n for n in nodes if n in known]
        dropped = len(nodes) - len(allocated)
        if dropped:
            unmodeled.append(f"unknown_passive_nodes:{dropped}")
        nodes = allocated
        weapon_sets = {ws: [n for n in ids if n in known] for ws, ids in weapon_sets.items()}
    return nodes, weapon_sets


def gem_xml(
    name: str,
    level: int,
    quality: int,
    *,
    gem_id: str,
    enabled: bool = True,
    skill_id: str = "",
    corrupted: bool = False,
    corrupt_level: int = 0,
    minion: str | None = None,
    enable_global: bool = False,
    note: str = "",
) -> str:
    attrs = [
        f"nameSpec={xml_quoteattr(name)}",
        f'level="{level}"',
        f'quality="{quality}"',
        f'enabled="{str(enabled).lower()}"',
    ]
    if enable_global:
        attrs.insert(0, f"gemId={xml_quoteattr(gem_id)}")
        attrs.append('enableGlobal1="true"')
    elif gem_id:
        attrs.append(f"gemId={xml_quoteattr(gem_id)}")
    elif skill_id:
        attrs.append(f"skillId={xml_quoteattr(skill_id)}")
    if corrupted or corrupt_level:
        attrs.append('corrupted="true"')
    if corrupt_level:
        attrs.append(f'corruptLevel="{corrupt_level}"')
    if note:
        attrs.append(f"note={xml_quoteattr(note)}")
    if minion:
        attrs.append(f"skillMinion={xml_quoteattr(minion)}")
        attrs.append(f"skillMinionCalcs={xml_quoteattr(minion)}")
    return f"        <Gem {' '.join(attrs)}/>"


def skill_xml(
    gems: Sequence[str],
    *,
    main_active: int = 1,
    enabled: bool = True,
    label: str = "",
    slot: str | None = None,
    source: str | None = None,
    weapon_set: int | None = None,
) -> str:
    """Render a socket group; `weapon_set` pins a non-item group to one set (None = all)."""
    attrs = [
        f'enabled="{str(enabled).lower()}"',
        f'mainActiveSkill="{main_active}"',
        f'mainActiveSkillCalcs="{main_active}"',
    ]
    if label:
        attrs.append(f"label={xml_quoteattr(label)}")
    if source:
        attrs.append(f"source={xml_quoteattr(source)}")
    if slot:
        attrs.append(f"slot={xml_quoteattr(slot)}")
        if source and (grant_set := weapon_set_for_slot(slot)):
            weapon_set = grant_set
    if weapon_set in WEAPON_SETS:
        attrs.extend(f'set{ws}="{str(ws == weapon_set).lower()}"' for ws in WEAPON_SETS)
    return "\n".join([f"      <Skill {' '.join(attrs)}>", *gems, "      </Skill>"])


def config_xml(
    inputs: Sequence[tuple[str, str, str]] | None = None,
    broken_faces: int | None = None,
) -> str:
    lines = ['  <Config activeConfigSet="1">']
    if inputs is None:
        lines.append('    <ConfigSet id="1"/>')
    else:
        lines.append('    <ConfigSet id="1">')
        custom_mods: list[str] = []
        for name, kind, value in inputs:
            # PoB2's Lua XML parser drops numeric entities like `&#10;` inside attributes,
            # so serialize custom modifiers via native `<CustomModifierBlock>` element text
            # to preserve newlines in both PoB2 and standard XML parsers.
            if name == "customMods" and kind == "string":
                if value.strip():
                    custom_mods.append(value)
                continue
            lines.append(f"      <Input name={xml_quoteattr(name)} {kind}={xml_quoteattr(value)}/>")
        if broken_faces is not None:
            lines.append(
                f'      <Placeholder name="configBossFaceBroken" number="{broken_faces}"/>'
            )
        if custom_mods:
            body = xml_escape("\n".join(custom_mods))
            lines.append(
                '      <CustomModifierBlock title="Default" enabled="true">'
                f"{body}</CustomModifierBlock>"
            )
        lines.append("    </ConfigSet>")
    lines.append("  </Config>")
    return "\n".join(lines)


def items_xml(
    records: Sequence[tuple[int, str]],
    slots: Sequence[tuple[str, int]],
    active_set: int | None = None,
) -> str:
    attrs = f'weaponSet="{active_set}" ' if active_set is not None else ""
    attrs += f'useSecondWeaponSet="{str(active_set == 2).lower()}"'
    lines = [f'  <Items activeItemSet="1" {attrs}>']
    for iid, raw_txt in records:
        lines.append(f'    <Item id="{iid}">\n{xml_escape(raw_txt)}\n    </Item>')
    lines.append(f'    <ItemSet id="1" {attrs}>')
    for slot, iid in slots:
        lines.append(f'      <Slot name={xml_quoteattr(slot)} itemId="{iid}"/>')
    lines.extend(("    </ItemSet>", "  </Items>"))
    return "\n".join(lines)


def tree_xml(
    *,
    version: str | None,
    class_id: int,
    ascendancy_id: int,
    class_internal: str,
    ascendancy_internal: str,
    nodes: Sequence[int],
    weapon_sets: Mapping[int, Sequence[int]],
    sockets: Sequence[tuple[int, int]] = (),
    attributes: tuple[Sequence[str], Sequence[str], Sequence[str]] = ((), (), ()),
    variants: Mapping[int, int] | None = None,
    masteries: Sequence[tuple[int, int]] = (),
) -> str:
    version_attr = f"treeVersion={xml_quoteattr(version)} " if version else ""
    set_attrs = {ws: ",".join(map(str, ids)) for ws, ids in weapon_sets.items()}
    set_xml = " ".join(f'weaponSet{ws}Nodes="{ids}"' for ws, ids in set_attrs.items())
    mastery_pairs = ",".join(f"{{{nid},{eid}}}" for nid, eid in masteries)
    mastery_attr = f' masteryEffects="{mastery_pairs}"' if mastery_pairs else ""
    lines = [
        '  <Tree activeSpec="1">',
        f'    <Spec {version_attr}classId="{class_id}" ascendClassId="{ascendancy_id}" '
        f"classInternalId={xml_quoteattr(class_internal)} "
        f"ascendancyInternalId={xml_quoteattr(ascendancy_internal)} "
        f'nodes="{",".join(map(str, nodes))}" {set_xml}{mastery_attr}>',
    ]
    for ws, ids in set_attrs.items():
        if ids:
            lines.append(f'      <WeaponSet{ws} nodes="{ids}"/>')
    if sockets:
        lines.append("      <Sockets>")
        for nid, iid in sockets:
            lines.append(f'        <Socket nodeId="{nid}" itemId="{iid}"/>')
        lines.append("      </Sockets>")
    if any(attributes) or variants:
        lines.append("      <Overrides>")
        if any(attributes):
            strength, dexterity, intelligence = attributes
            lines.append(
                f'        <AttributeOverride strNodes="{",".join(strength)}" '
                f'dexNodes="{",".join(dexterity)}" intNodes="{",".join(intelligence)}"/>'
            )
        if variants:
            for nid, eid in sorted(variants.items()):
                lines.append(f'        <VariantOverride nodeId="{nid}" effectId="{eid}"/>')
        lines.append("      </Overrides>")
    lines.extend(("    </Spec>", "  </Tree>"))
    return "\n".join(lines)


def serialize_pob2_xml(
    *,
    level: int,
    class_name: str,
    ascendancy: str,
    character_name: str,
    main_group: int,
    config: str,
    items: str,
    skills: Sequence[str],
    tree: str,
    unmodeled: Sequence[str],
    renamed_gems: Sequence[str],
    spectres: Sequence[str] | None = None,
    preserve_quest_rewards: bool = False,
    author_notes: str = "",
) -> str:
    """Assemble the sections in PoB2 load order and record import diagnostics once."""
    build = (
        f'  <Build level="{level}" targetVersion="0_1" className={xml_quoteattr(class_name)} '
        f"ascendClassName={xml_quoteattr(ascendancy)} "
        f"characterName={xml_quoteattr(character_name)} "
        f'mainSocketGroup="{main_group}" characterLevelAutoMode="false"'
    )
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', "<PathOfBuilding2>"]
    if spectres is None:
        lines.append(f"{build}/>")
    else:
        lines.append(f"{build}>")
        lines.extend(f"    <Spectre id={xml_quoteattr(sid)}/>" for sid in spectres)
        lines.append("  </Build>")
    lines.extend(
        (
            config,
            items,
            '  <Skills activeSkillSet="1">',
            '    <SkillSet id="1">',
            *skills,
            "    </SkillSet>",
            "  </Skills>",
            tree,
        )
    )
    meta = []
    if preserve_quest_rewards:
        meta.append('preserveQuestRewards="true"')
    for name, values in (("unmodeled10Elements", unmodeled), ("renamedGems10", renamed_gems)):
        if values:
            meta.append(f"{name}={xml_quoteattr('|'.join(dict.fromkeys(values)))}")
    if meta:
        lines.append(f"  <Poe2Brain {' '.join(meta)}/>")
    if author_notes:
        lines.append(f"  <Notes>{xml_escape(author_notes)}</Notes>")
    lines.append("</PathOfBuilding2>")
    return "\n".join(lines)


def synthesize_pob2_xml(spec: GuideBuildSpec) -> str:
    """Synthesize a valid `<PathOfBuilding2>` XML document from a normalized `GuideBuildSpec`."""
    # The ninja package imports WeGame through the CN fetchers.
    from poe2brain.ninja.xml_inspector import is_non_primary_skill

    cls_name, asc_name, cls_id, asc_id, cls_internal, asc_internal, tree_ver = (
        _resolve_class_and_ascendancy(spec.class_name, spec.ascendancy_name)
    )
    tree = try_load_passive_tree()
    unmodeled_1_0: list[str] = []
    renamed_gems_1_0: list[str] = []
    if tree is not None and cls_name not in tree.classes:
        fb_cls = (
            "Mercenary"
            if cls_name == "Duelist"
            else ("Monk" if cls_name == "Shadow" else next(iter(tree.classes), "Ranger"))
        )
        if fb_cls not in tree.classes:
            fb_cls = next(iter(tree.classes), "Ranger")
        unmodeled_1_0.append(f"class:{cls_name} -> fallback:{fb_cls}")
        if asc_name:
            unmodeled_1_0.append(f"ascendancy:{asc_name} -> unmodeled in {tree_ver or '1_0'}")
        cls_name = fb_cls
        asc_name = None
        cls_info = tree.classes.get(cls_name)
        if cls_info is not None:
            cls_id = int(cls_info.class_index)
            cls_internal = str(cls_info.class_id)
        asc_id = 0
        asc_internal = ""

    gem_lookup = _load_gem_lookup()
    gem_rename_map = _get_1_0_gem_reverse_rename_map()
    level = max(1, min(100, int(spec.level or 90)))
    asc_attr = asc_name or "None"

    # Build skill groups and choose primary mainSocketGroup.
    skill_groups_xml: list[str] = []
    best_group_idx = 1
    best_group_score = -10_000

    for grp in spec.skill_groups:
        if not grp.gems:
            continue
        gem_rows: list[str] = []
        active_names: list[str] = []
        support_count = 0

        for gem in grp.gems:
            g_name = gem.name.strip()
            if not g_name:
                continue
            low_key = g_name.replace("\u2019", "'").lower().removesuffix(" support").strip()
            lookup = gem_lookup.get(g_name.lower()) or gem_lookup.get(low_key)
            if (lookup is None or (low_key == "elemental conflux" and gem.is_support)) and (
                low_key in gem_rename_map
            ):
                mapped = gem_rename_map[low_key]
                if low_key != "elemental conflux" or gem.is_support:
                    mapped_lookup = gem_lookup.get(mapped.lower())
                    if mapped_lookup is None and mapped.lower() == "empowered sparks ii":
                        mapped = "Empowered Sparks I"
                        mapped_lookup = gem_lookup.get(mapped.lower())
                    if mapped_lookup is not None:
                        renamed_gems_1_0.append(f"{g_name} -> {mapped}")
                        g_name = mapped
                        lookup = mapped_lookup
            gid, kind = lookup if lookup else ("", "")
            is_sup = gem.is_support or ("support" in kind)
            if is_sup:
                support_count += 1
            else:
                active_names.append(g_name)

            gem_rows.append(
                gem_xml(
                    g_name,
                    max(1, min(40, int(gem.level or 20))),
                    max(0, min(30, int(gem.quality or 0))),
                    enabled=gem.enabled,
                    gem_id=gid,
                    skill_id="Support" + _norm_key(g_name).title() if is_sup and not gid else "",
                )
            )

        if not gem_rows:
            continue

        primary_active = active_names[0] if active_names else ""
        is_primary = bool(primary_active and not is_non_primary_skill(primary_active))
        score = (100 if grp.is_main else 0) + (50 if is_primary else 0) + support_count * 10
        if score > best_group_score:
            best_group_score = score
            best_group_idx = len(skill_groups_xml) + 1

        skill_groups_xml.append(
            skill_xml(
                gem_rows,
                enabled=grp.enabled,
                label=grp.label,
                slot=_normalize_slot_name(grp.slot) if grp.slot else None,
                weapon_set=grp.weapon_set,
            )
        )

    item_records: list[tuple[int, str]] = []
    slot_bindings: list[tuple[str, int]] = []
    seen_slots: set[str] = set()
    for item in spec.items:
        norm_slot = _normalize_slot_name(item.slot)
        if norm_slot == "Ring 1" and "Ring 1" in seen_slots and "Ring 2" not in seen_slots:
            norm_slot = "Ring 2"
        seen_slots.add(norm_slot)
        iid = len(item_records) + 1
        item_records.append((iid, _format_pob2_item_text(item)))
        slot_bindings.append((norm_slot, iid))

    weapon_sets = {
        ws: list(dict.fromkeys(int(n) for n in ids if int(n) > 0))
        for ws, ids in enumerate(
            (spec.weapon_set1_node_ids, spec.weapon_set2_node_ids, spec.weapon_set3_node_ids),
            start=1,
        )
    }
    nodes, weapon_sets = passive_allocations(
        tree,
        [int(n) for n in spec.passive_node_ids if int(n) > 0],
        weapon_sets,
        unmodeled_1_0,
    )
    if not weapon_sets[3]:
        del weapon_sets[3]
    variant_overrides = {
        int(nid): int(eid)
        for nid, eid in (spec.variant_overrides or {}).items()
        if int(nid) > 0 and int(eid) > 0
    }

    # GGG encodes variant selections in the URL's mastery pairs. PoB2 loads them
    # separately, before allocating the passive hashes.
    mastery_pairs = []
    for nid, eid in sorted(spec.mastery_effects.items()):
        node = tree.nodes.get(nid) if tree else None
        if node and node.is_multiple_choice:
            variant_overrides.setdefault(nid, eid)
        else:
            mastery_pairs.append((nid, eid))

    return serialize_pob2_xml(
        level=level,
        class_name=cls_name,
        ascendancy=asc_attr,
        character_name=spec.title or asc_name or cls_name,
        main_group=best_group_idx,
        config=config_xml(),
        items=items_xml(item_records, slot_bindings),
        skills=skill_groups_xml,
        tree=tree_xml(
            version=tree_ver,
            class_id=cls_id,
            ascendancy_id=asc_id,
            class_internal=cls_internal,
            ascendancy_internal=asc_internal,
            nodes=nodes,
            weapon_sets=weapon_sets,
            variants=variant_overrides,
            masteries=mastery_pairs,
        ),
        unmodeled=unmodeled_1_0,
        renamed_gems=renamed_gems_1_0,
    )
