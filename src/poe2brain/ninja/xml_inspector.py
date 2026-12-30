# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Fast (<2ms) pure-Python PathOfBuilding2 XML inspector for poe.ninja builds."""

from __future__ import annotations

import base64
import json
import re
import sqlite3
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from poe2brain.config import get_gamedata_db_path
from poe2brain.knowledge.tree import (
    PassiveTree,
    load_knowledge_passive_tree,
    try_load_passive_tree,
    try_load_passive_tree_from_sqlite,
)
from poe2brain.models.ninja import NinjaEquippedItemSummary, NinjaSkillGroupSummary


def decode_pob2_code_to_xml(code_or_xml: str) -> str:
    """Decode a URL-safe PoB2 share code or pass through raw build XML."""
    trimmed = code_or_xml.strip()
    if not trimmed:
        raise ValueError("Empty PoB2 build input")
    if trimmed.startswith("<") or "<PathOfBuilding" in trimmed[:500]:
        return trimmed
    compact = "".join(trimmed.split())
    padded = compact + "=" * ((4 - len(compact) % 4) % 4)
    try:
        compressed = base64.urlsafe_b64decode(padded)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Invalid base64 PoB2 share code: {exc}") from exc
    try:
        xml_bytes = zlib.decompress(compressed, zlib.MAX_WBITS | 32)
    except zlib.error:
        try:
            xml_bytes = zlib.decompress(compressed, -zlib.MAX_WBITS)
        except zlib.error as exc:
            raise ValueError(f"Invalid zlib/gzip stream in PoB2 share code: {exc}") from exc
    return xml_bytes.decode("utf-8")

_ANOINT_RE = re.compile(r"^(?:\{enchant\})?Allocates\s+(.+)$", re.IGNORECASE)
_JEWEL_SOCKET_ALLOC_RE = re.compile(r"^\d+\s+.*sockets?$", re.IGNORECASE)

_ITEM_META_PREFIXES: tuple[str, ...] = (
    "Unique ID:",
    "Item Level:",
    "Quality:",
    "Sockets:",
    "Rune:",
    "LevelReq:",
    "Radius:",
    "Limited to:",
    "Implicits:",
    "Armour:",
    "Evasion:",
    "Energy Shield:",
    "Ward:",
    "Block:",
    "Spirit:",
    "Charm Slots:",
    "Charges:",
    "Selected Variant:",
    "Has Alt Variant",
    "Variant:",
    "League:",
    "Source:",
)

WEAPON_ITEM_CLASSES: frozenset[str] = frozenset(
    {
        "Bow",
        "Buckler",
        "Crest Shield",
        "Crossbow",
        "Dagger",
        "Flail",
        "Focus",
        "One Hand Axe",
        "One Hand Mace",
        "One Hand Sword",
        "Quarterstaff",
        "Quiver",
        "Sceptre",
        "Shield",
        "Spear",
        "Staff",
        "Talisman",
        "Targe",
        "Tower Shield",
        "Trap",
        "Two Hand Axe",
        "Two Hand Mace",
        "Two Hand Sword",
        "Wand",
        "Warstaff",
    }
)


@dataclass(slots=True)
class InspectedPob2Build:
    tree_version: str | None
    class_name: str
    ascendancy_name: str | None
    level: int
    main_skill: str | None
    active_skills: list[str]
    support_gems: list[str]
    unique_items: list[str]
    weapon_types: list[str]
    keystones: list[str]
    ascendancy_notables: list[str]
    anoints: list[str]
    equipped_items: list[NinjaEquippedItemSummary]
    skill_groups: list[NinjaSkillGroupSummary]
    xml_stats: dict[str, float]
    total_dps: float
    combined_dps: float
    full_dps: float
    effective_dps: float
    total_ehp: float
    life: float
    energy_shield: float
    mana: float
    spirit: int
    class_notables: list[str] = field(default_factory=list)
    passive_notables: list[str] = field(default_factory=list)
    main_skill_supports: list[str] = field(default_factory=list)
    notes: str = ""
    unique_loadouts: dict[str, tuple[str, str]] = field(default_factory=dict)

    def select_main_skill(self, name: str | None, index: int | None = None) -> None:
        """Match by gem first because PoB can merge or remove exported grant groups."""
        group = max(
            (g for g in self.skill_groups if name in g.active_gems),
            key=lambda g: (g.index == index, g.is_main_group, len(g.support_gems)),
            default=None,
        )
        self.main_skill = name
        self.main_skill_supports = list(group.support_gems) if group else []
        for candidate in self.skill_groups:
            candidate.is_main_group = candidate is group


@dataclass(slots=True)
class _InspectorCatalog:
    base_to_class: dict[str, str] = field(default_factory=dict)
    base_lower_to_canon: dict[str, str] = field(default_factory=dict)
    gem_kind_by_id: dict[str, str] = field(default_factory=dict)
    gem_kinds_by_name: dict[str, set[str]] = field(default_factory=dict)
    gem_tags_by_name: dict[str, set[str]] = field(default_factory=dict)
    keystones_by_id: dict[int, str] = field(default_factory=dict)
    notables_by_id: dict[int, tuple[str, str, dict[str, str]]] = field(default_factory=dict)
    passive_notables_by_id: dict[int, str] = field(default_factory=dict)


_CATALOG_CACHE: dict[tuple[str, str], _InspectorCatalog] = {}


def _normalize_item_class_display(raw_cls: str) -> str:
    if raw_cls == "Warstaff":
        return "Quarterstaff"
    return raw_cls


def _parse_tree_ver_tuple(ver: str | None) -> tuple[int, ...]:
    if not ver:
        return ()
    nums = [int(p) for p in re.findall(r"\d+", ver)]
    return tuple(nums)


def _select_inspector_tree(
    eff_db: Path,
    tree_json_path: Path | None,
    preferred_tree_version: str | None,
) -> PassiveTree | None:
    if tree_json_path is not None:
        return try_load_passive_tree(tree_json_path)

    pref_tuple = _parse_tree_ver_tuple(preferred_tree_version)
    if pref_tuple:
        sqlite_tree = try_load_passive_tree_from_sqlite(eff_db)
        if (
            sqlite_tree is not None
            and _parse_tree_ver_tuple(sqlite_tree.tree_version)[:2] == pref_tuple[:2]
        ):
            return sqlite_tree
        return try_load_passive_tree(version=preferred_tree_version)

    try:
        return load_knowledge_passive_tree(db_path=eff_db)
    except (OSError, ValueError):
        return None


def _load_catalog(
    db_path: Path | None = None,
    tree_json_path: Path | None = None,
    *,
    preferred_tree_version: str | None = None,
) -> _InspectorCatalog:
    eff_db = db_path if db_path is not None else get_gamedata_db_path()
    tree = _select_inspector_tree(eff_db, tree_json_path, preferred_tree_version)
    tree_key = (
        f"{tree.tree_version}:{tree.source_path}"
        if tree is not None and tree.source_path is not None
        else (str(tree_json_path.resolve()) if tree_json_path is not None else "")
    )
    cache_key = (str(eff_db.resolve()), tree_key)
    cached = _CATALOG_CACHE.get(cache_key)
    if cached is not None:
        return cached

    cat = _InspectorCatalog()

    if eff_db.is_file():
        conn = sqlite3.connect(f"file:{eff_db}?mode=ro", uri=True)
        try:
            for b_name, i_cls in conn.execute(
                "SELECT name, item_class FROM base_items WHERE is_live_poe2 = 1"
            ):
                if b_name and i_cls:
                    disp_cls = _normalize_item_class_display(str(i_cls))
                    cat.base_to_class[str(b_name)] = disp_cls
                    cat.base_lower_to_canon[str(b_name).lower()] = str(b_name)
            for gid, gname, gkind, gtags_raw in conn.execute(
                "SELECT id, name, gem_kind, tags_json FROM gems"
            ):
                kind_low = str(gkind).lower() if gkind else ""
                if gid and kind_low:
                    cat.gem_kind_by_id[str(gid).lower()] = kind_low
                if gname and kind_low:
                    name_low = str(gname).lower()
                    cat.gem_kinds_by_name.setdefault(name_low, set()).add(kind_low)
                    if gtags_raw:
                        try:
                            parsed_tags = json.loads(gtags_raw)
                        except ValueError:
                            parsed_tags = []
                        if isinstance(parsed_tags, list):
                            tag_set = cat.gem_tags_by_name.setdefault(name_low, set())
                            for t in parsed_tags:
                                if isinstance(t, str) and t:
                                    tag_set.add(t.lower())
        finally:
            conn.close()

    if tree is not None:
        cat.keystones_by_id.update(tree.keystones_by_id)
        for nid, (category, name, variants) in tree.notables_by_id.items():
            cat.notables_by_id[nid] = (category, name, dict(variants))
        for nid, tnode in tree.nodes.items():
            if tnode.is_notable and tnode.name and not tnode.ascendancy_name:
                cat.passive_notables_by_id[nid] = tnode.name

    _CATALOG_CACHE[cache_key] = cat
    return cat


def _parse_single_item_element(
    raw_text: str,
    cat: _InspectorCatalog,
) -> tuple[str, str, str | None, str, int | None, list[str], str | None]:
    """Return `(display_name, base_type, item_class, rarity, ilvl, runes, anoint)`."""
    lines = [line for line in map(str.strip, raw_text.splitlines()) if line]
    if not lines:
        return ("Unknown", "Unknown", None, "NORMAL", None, [], None)

    rarity = "RARE"
    idx = 0
    if lines[0].upper().startswith("RARITY:"):
        rarity = lines[0].split(":", 1)[1].strip().upper() or "RARE"
        idx = 1

    header_lines: list[str] = []
    while idx < len(lines):
        cur = lines[idx]
        if cur.startswith(_ITEM_META_PREFIXES):
            break
        header_lines.append(cur)
        idx += 1
        if len(header_lines) >= 2:
            break

    ilvl: int | None = None
    runes: list[str] = []
    anoint: str | None = None
    for ln in lines[idx:]:
        if ln.startswith("Item Level:"):
            m_ilvl = re.search(r"\d+", ln)
            if m_ilvl:
                ilvl = int(m_ilvl.group(0))
        elif ln.startswith("Rune:"):
            r_name = ln.split(":", 1)[1].strip()
            if r_name and r_name.lower() != "none":
                runes.append(r_name)
        else:
            m_anoint = _ANOINT_RE.match(ln)
            if m_anoint:
                cand = m_anoint.group(1).strip()
                if cand and not _JEWEL_SOCKET_ALLOC_RE.match(cand):
                    anoint = cand

    if len(header_lines) >= 2:
        title, base_type = header_lines[0], header_lines[1]
        disp_name = title if rarity == "UNIQUE" else f"{title}, {base_type}"
    elif len(header_lines) == 1:
        only = header_lines[0]
        base_type = only
        only_lower = only.lower()
        if only_lower not in cat.base_lower_to_canon:
            # Magic items: e.g. "Brimming Ultimate Mana Flask of the Abundant"
            best_base = ""
            for b_low, b_canon in cat.base_lower_to_canon.items():
                if len(b_canon) > len(best_base) and b_low in only_lower:
                    best_base = b_canon
            if best_base:
                base_type = best_base
        disp_name = only
    else:
        disp_name, base_type = "Unknown", "Unknown"

    canon_base = cat.base_lower_to_canon.get(base_type.lower(), base_type)
    item_class = cat.base_to_class.get(canon_base)
    return (disp_name, canon_base, item_class, rarity, ilvl, runes, anoint)


def _is_support_gem(gem_el: ET.Element, cat: _InspectorCatalog, *, after_active: bool) -> bool:
    gem_id = (gem_el.get("gemId") or "").strip()
    name_spec = (gem_el.get("nameSpec") or "").strip()
    skill_id = (gem_el.get("skillId") or "").strip()
    variant_id = (gem_el.get("variantId") or "").strip()

    if gem_id:
        kind = cat.gem_kind_by_id.get(gem_id.lower())
        if kind is not None:
            return "support" in kind
        if "/SupportGem" in gem_id:
            return True
        if "/SkillGem" in gem_id:
            return False
    if skill_id.startswith("Support") or variant_id.endswith("Support"):
        return True
    # Unleash and other names exist both as grants and supports. Name-only
    # exports place a support after the active gem.
    kinds = cat.gem_kinds_by_name.get(name_spec.lower(), set())
    if "active" in kinds and (skill_id or variant_id or not after_active):
        return False
    return any("support" in kind for kind in kinds)


# Derived purely from SQLite `gems.gem_kind` and `gems.tags_json` taxonomy (no hardcoded skill list)
_NON_PRIMARY_GEM_KINDS: frozenset[str] = frozenset({"spirit", "meta", "support", "lineage_support"})
_NON_PRIMARY_GEM_TAGS: frozenset[str] = frozenset(
    {
        "curse",
        "aura",
        "banner",
        "buff",
        "persistent",
        "reservation",
        "remnant",
        "travel",
        "meta",
        "guard",
        "mark",
        "warcry",
        "herald",
    }
)


def is_non_primary_skill(
    skill_name: str | None,
    *,
    cat: _InspectorCatalog | None = None,
) -> bool:
    """Return True if SQLite `gems` metadata classifies `skill_name` as utility/buff/curse/meta."""
    if not skill_name:
        return True
    low = skill_name.strip().lower()
    if not low or low.startswith("companion:"):
        return True
    eff_cat = cat if cat is not None else _load_catalog()
    kinds = eff_cat.gem_kinds_by_name.get(low)
    tags = eff_cat.gem_tags_by_name.get(low)
    if tags and "active_blocking" in tags and "sustained" not in tags:
        return True
    if tags and {"minion", "persistent"} <= tags and tags.isdisjoint({"support", "buff", "meta"}):
        return False
    if kinds and (kinds & _NON_PRIMARY_GEM_KINDS):
        return True
    if tags and (tags & _NON_PRIMARY_GEM_TAGS):
        return True
    return not tags or tags.isdisjoint({"attack", "spell"})


def _select_best_main_skill(
    selected_main: str | None,
    skill_groups: list[NinjaSkillGroupSummary],
    active_skills: list[str],
    *,
    cat: _InspectorCatalog | None = None,
    dps_by_skill: dict[str, float] | None = None,
) -> str | None:
    """Prefer a valid export selection, then measured damage, then links if DPS is absent."""
    cat = cat or _load_catalog()
    damage = dps_by_skill or {}
    links: dict[str, int] = {}
    for group in skill_groups:
        if group.active_skill:
            name = group.active_skill
            links[name] = max(links.get(name, 0), len(group.support_gems))
    candidates = (
        name
        for name in active_skills
        if not is_non_primary_skill(name, cat=cat) and (name not in damage or damage[name] > 0)
    )
    return max(
        candidates,
        key=lambda name: (name == selected_main, damage.get(name, 0), links.get(name, 0)),
        default=None,
    )


def _read_skill_groups(
    root: ET.Element, cat: _InspectorCatalog
) -> tuple[list[NinjaSkillGroupSummary], list[str], list[str]]:
    build = root.find("Build")
    main_socket_group = (
        int(build.get("mainSkillIndex") or build.get("mainSocketGroup") or 0)
        if build is not None
        else 0
    )
    skill_groups: list[NinjaSkillGroupSummary] = []
    active_skills: list[str] = []
    support_gems: list[str] = []

    skills_el = root.find("Skills")
    if skills_el is not None:
        active_skill_set = skills_el.get("activeSkillSet") or "1"
        target_skill_set = None
        for sset in skills_el.findall("SkillSet"):
            if sset.get("id") == active_skill_set:
                target_skill_set = sset
                break
        if target_skill_set is None:
            target_skill_set = skills_el.find("SkillSet")
        skill_elems = (
            target_skill_set.findall("Skill")
            if target_skill_set is not None
            else skills_el.findall("Skill")
        )

        for g_idx, sk_el in enumerate(skill_elems, start=1):
            if (sk_el.get("source") or "") == "Explode":
                continue
            if sk_el.get("enabled", "true").lower() == "false":
                continue
            main_act_raw = sk_el.get("mainActiveSkill") or "1"
            main_act_idx = int(main_act_raw) if main_act_raw.isdigit() else 1

            grp_actives: list[str] = []
            grp_supports: list[str] = []
            for gem_el in sk_el.findall("Gem"):
                if (gem_el.get("enabled") or "true").lower() == "false":
                    continue
                if (gem_el.get("skillId") or "") == "EnemyExplode":
                    continue
                g_name = (gem_el.get("nameSpec") or "").strip()
                if not g_name:
                    continue
                if _is_support_gem(gem_el, cat, after_active=bool(grp_actives)):
                    if g_name not in grp_supports:
                        grp_supports.append(g_name)
                    if g_name not in support_gems:
                        support_gems.append(g_name)
                else:
                    grp_actives.append(g_name)
                    if g_name not in active_skills:
                        active_skills.append(g_name)

            primary_active: str | None = None
            if grp_actives:
                pick = max(0, min(len(grp_actives) - 1, main_act_idx - 1))
                primary_active = grp_actives[pick]

            skill_groups.append(
                NinjaSkillGroupSummary(
                    index=g_idx,
                    is_main_group=g_idx == main_socket_group,
                    slot=sk_el.get("slot") or None,
                    active_skill=primary_active,
                    active_gems=grp_actives,
                    support_gems=grp_supports,
                )
            )

    return skill_groups, active_skills, support_gems


def imported_damage_skills(code_or_xml: str) -> dict[str, bool]:
    """Map eligible exported gems to whether they were selected before PoB remaps groups."""
    cat = _load_catalog()
    root = ET.fromstring(decode_pob2_code_to_xml(code_or_xml))
    groups, names, _ = _read_skill_groups(root, cat)
    selected = next((g.active_skill for g in groups if g.is_main_group), None)
    return {name: name == selected for name in names if not is_non_primary_skill(name, cat=cat)}


def inspect_pob2_xml_or_code(
    code_or_xml: str,
    *,
    db_path: Path | None = None,
    tree_json_path: Path | None = None,
) -> InspectedPob2Build:
    """Parse `<PathOfBuilding2>` XML (or share code) into structured build metadata."""
    xml_text = decode_pob2_code_to_xml(code_or_xml)
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ValueError(f"Malformed PoB2 XML: {exc}") from exc

    if root.tag != "PathOfBuilding2":
        raise ValueError(
            f"Unsupported root XML tag <{root.tag}>; expected <PathOfBuilding2> (PoE2 build)."
        )

    tree_el = root.find("Tree")
    spec_el: ET.Element | None = None
    spec_tree_version: str | None = None
    if tree_el is not None:
        active_spec = tree_el.get("activeSpec") or "1"
        specs = tree_el.findall("Spec")
        idx_spec = max(0, int(active_spec) - 1) if active_spec.isdigit() else 0
        if specs:
            spec_el = specs[idx_spec] if idx_spec < len(specs) else specs[0]
            spec_tree_version = spec_el.get("treeVersion")

    cat = _load_catalog(
        db_path=db_path,
        tree_json_path=tree_json_path,
        preferred_tree_version=spec_tree_version,
    )

    build_el = root.find("Build")
    class_name = (build_el.get("className") if build_el is not None else None) or "Unknown"
    raw_asc = (build_el.get("ascendClassName") if build_el is not None else None) or ""
    ascendancy_name = raw_asc if (raw_asc and raw_asc != "None") else None
    level = int((build_el.get("level") if build_el is not None else None) or 1)

    def read_stats(actor: str) -> dict[str, float]:
        stats = {}
        for entry in root.findall(f"Build/{actor}Stat"):
            if name := entry.get("stat"):
                try:
                    stats[name] = float(entry.get("value", ""))
                except ValueError:
                    continue
        return stats

    xml_stats = read_stats("Player")
    minion = read_stats("Minion")
    minion_dps = minion.get("CombinedDPS") or minion.get("TotalDPS", 0.0)
    total_dps = float(xml_stats.get("TotalDPS", 0.0))
    combined_dps = float(xml_stats.get("CombinedDPS", 0.0))
    full_dps = float(xml_stats.get("FullDPS", 0.0))
    effective_dps = full_dps if full_dps > 0 else max(combined_dps or total_dps, minion_dps)
    total_ehp = float(xml_stats.get("TotalEHP", 0.0))
    life = float(xml_stats.get("Life", 0.0))
    energy_shield = float(xml_stats.get("EnergyShield", 0.0))
    mana = float(xml_stats.get("Mana", 0.0))
    spirit = int(round(float(xml_stats.get("Spirit", 0.0))))

    items_el = root.find("Items")
    parsed_items_by_id: dict[
        str, tuple[str, str, str | None, str, int | None, list[str], str | None]
    ] = {}
    item_texts = {}
    weapon_set = "1"
    slot_to_item_id: list[tuple[str, str]] = []

    if items_el is not None:
        active_set_id = items_el.get("activeItemSet") or "1"
        for it_el in items_el.findall("Item"):
            iid = it_el.get("id")
            if iid:
                # Strip child <ModRange> tags while preserving text lines
                raw_txt = "".join(it_el.itertext())
                item_texts[iid] = raw_txt.strip()
                parsed_items_by_id[iid] = _parse_single_item_element(raw_txt, cat)

        target_set = None
        for iset in items_el.findall("ItemSet"):
            if iset.get("id") == active_set_id:
                target_set = iset
                break
        if target_set is None:
            target_set = items_el.find("ItemSet")

        if target_set is not None:
            legacy_swap = target_set.get("useSecondWeaponSet", items_el.get("useSecondWeaponSet"))
            weapon_set = target_set.get("weaponSet") or items_el.get("weaponSet") or (
                "2" if (legacy_swap or "").lower() == "true" else "1"
            )
            for sl in target_set.findall("Slot"):
                sname = sl.get("name") or ""
                sid = sl.get("itemId") or "0"
                if sname and sid != "0" and sid in parsed_items_by_id:
                    slot_to_item_id.append((sname, sid))

    if spec_el is not None:
        sockets_el = spec_el.find("Sockets")
        if sockets_el is not None:
            for sock in sockets_el.findall("Socket"):
                nid = sock.get("nodeId") or ""
                sid = sock.get("itemId") or "0"
                if nid and sid != "0" and sid in parsed_items_by_id:
                    slot_to_item_id.append((f"Jewel {nid}", sid))

    equipped_items: list[NinjaEquippedItemSummary] = []
    unique_items: list[str] = []
    unique_loadouts = {}
    anoints: list[str] = []
    weapon_by_slot: dict[str, str] = {}

    for slot_name, iid in slot_to_item_id:
        disp_name, base_type, item_class, rarity, ilvl, runes, anoint = parsed_items_by_id[iid]
        equipped_items.append(
            NinjaEquippedItemSummary(
                slot=slot_name,
                name=disp_name,
                base_type=base_type,
                item_class=item_class,
                rarity=rarity,
                item_level=ilvl,
                runes=runes,
                anoint=anoint,
            )
        )
        if rarity == "UNIQUE" and disp_name not in unique_items:
            unique_items.append(disp_name)
            unique_loadouts[disp_name] = (slot_name, item_texts[iid])
        if anoint and anoint not in anoints:
            anoints.append(anoint)
        if slot_name.startswith("Weapon ") and item_class in WEAPON_ITEM_CLASSES:
            weapon_by_slot[slot_name.replace(" Swap", " Set 2")] = item_class

    weapon_types: list[str] = []
    for set_id in dict.fromkeys((weapon_set, "1", "2")):
        suffix = "" if set_id == "1" else f" Set {set_id}"
        for hand in ("Weapon 1", "Weapon 2"):
            wcls = weapon_by_slot.get(hand + suffix)
            if wcls and wcls not in weapon_types:
                weapon_types.append(wcls)
        if weapon_types:
            break
    if not weapon_types:
        weapon_types.append("Unarmed")

    tree_version: str | None = None
    keystones: list[str] = []
    ascendancy_notables: list[str] = []
    class_notables: list[str] = []
    passive_notables: list[str] = []
    if spec_el is not None:
        tree_version = spec_el.get("treeVersion")
        node_tokens: list[str] = []
        raw_nodes = spec_el.get("nodes") or ""
        if raw_nodes:
            node_tokens.extend(raw_nodes.split(","))
        for wset_tag in ("WeaponSet1", "WeaponSet2", "WeaponSet3"):
            ws_el = spec_el.find(wset_tag)
            if ws_el is not None and ws_el.get("nodes"):
                node_tokens.extend((ws_el.get("nodes") or "").split(","))

        for tok in node_tokens:
            tok_s = tok.strip()
            if not tok_s.isdigit():
                continue
            nid = int(tok_s)
            ks_name = cat.keystones_by_id.get(nid)
            if ks_name and ks_name not in keystones:
                keystones.append(ks_name)
                continue
            entry = cat.notables_by_id.get(nid)
            if entry:
                category, name, variants = entry
                owner = class_name if category == "class" else ascendancy_name
                target = class_notables if category == "class" else ascendancy_notables
                effective = variants.get(owner, name)
                if (
                    effective
                    and effective not in ("Passive Point", owner)
                    and effective not in target
                ):
                    target.append(effective)
                continue
            p_notable = cat.passive_notables_by_id.get(nid)
            if p_notable and p_notable not in passive_notables:
                passive_notables.append(p_notable)

    skill_groups, active_skills, support_gems = _read_skill_groups(root, cat)
    selected = next((g.active_skill for g in skill_groups if g.is_main_group), None)
    damage: dict[str, float] = {}
    for entry in root.findall("Build/FullDPSSkill"):
        name = re.sub(r"^[\d.]+x ", "", entry.get("stat", ""))
        try:
            value = float(entry.get("value", ""))
        except ValueError:
            continue
        damage[name] = damage.get(name, 0) + value
    # PlayerStat describes only the exported group. FullDPS is a build-wide roll-up.
    if selected and (minion_dps or "CombinedDPS" in xml_stats or "TotalDPS" in xml_stats):
        damage[selected] = max(combined_dps, total_dps, minion_dps)
    main_skill = _select_best_main_skill(
        selected, skill_groups, active_skills, cat=cat, dps_by_skill=damage
    )
    inspected = InspectedPob2Build(
        tree_version=tree_version,
        class_name=class_name,
        ascendancy_name=ascendancy_name,
        level=level,
        main_skill=main_skill,
        active_skills=active_skills,
        support_gems=support_gems,
        unique_items=unique_items,
        notes=root.findtext("Notes", ""),
        unique_loadouts=unique_loadouts,
        weapon_types=weapon_types,
        keystones=keystones,
        ascendancy_notables=ascendancy_notables,
        class_notables=class_notables,
        passive_notables=passive_notables,
        anoints=anoints,
        equipped_items=equipped_items,
        skill_groups=skill_groups,
        xml_stats=xml_stats,
        total_dps=round(total_dps, 2),
        combined_dps=round(combined_dps, 2),
        full_dps=round(full_dps, 2),
        effective_dps=round(effective_dps, 2),
        total_ehp=round(total_ehp, 2),
        life=round(life, 2),
        energy_shield=round(energy_shield, 2),
        mana=round(mana, 2),
        spirit=spirit,
    )
    inspected.select_main_skill(main_skill)
    return inspected


_HEATMAP_CACHE: dict[str, tuple[list[dict[str, object]], list[str], list[str], list[str]]] = {}


def extract_pob2_heatmap_details(
    pob_code: str,
) -> tuple[list[dict[str, object]], list[str], list[str], list[str]]:
    """Cached extraction of `(skill_groups, passive_notables, keystones, anoints)`."""
    key = pob_code.strip()
    if not key:
        return [], [], [], []
    cached = _HEATMAP_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        insp = inspect_pob2_xml_or_code(key)
    except ValueError:
        return [], [], [], []
    groups = [
        {
            "is_main_group": g.is_main_group,
            "active_skill": g.active_skill,
            "active_gems": list(g.active_gems),
            "support_gems": list(g.support_gems),
        }
        for g in insp.skill_groups
    ]
    all_notables = list(
        dict.fromkeys([*insp.passive_notables, *insp.ascendancy_notables, *insp.class_notables])
    )
    res = (groups, all_notables, list(insp.keystones), list(insp.anoints))
    if len(_HEATMAP_CACHE) >= 512:
        _HEATMAP_CACHE.clear()
    _HEATMAP_CACHE[key] = res
    return res
