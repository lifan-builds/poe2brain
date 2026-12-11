# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Official GGG PoE2 1.0.0 Item Filter Information (`news/1420`) parser & SQLite patchers.

Parses `https://pathofexile2.com/internal-api/news/1420` into bundled
`data/filter_1_0_manifest.json`:
- Shield 3-way class split (`Tower Shields`, `Targes`, `Crest Shields`: 47 bases)
- 399 new 1.0.0 items across 32 filter item classes (currencies, gems, augments,
  pinnacle keys, coin, weapons, armours, shields, jewellery, flasks)
- 54 official 1.0.0 item renames (bases, augments, skill/support gems)
- 92 official 1.0.0 removed items (84 bases, 3 Vision Runes, 4 Chaotic Omens, Brutus' Brain)
- 149 official GGG `Metadata/Items/Gems/...` IDs from the `Build Guide Information` section

At `sync_gamedata.py` build time, `data/filter_1_0_manifest.json` updates `base_items`,
`augments`, `crafting_levers`, and `gems` (attaching official GGG Metadata IDs and
supplementing missing 1.0.0 entries), while `poe2brain.filters.grammar` consumes the same
manifest for exact 1.0.0 filter validation and healing.
"""

from __future__ import annotations

import json
import re
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

FILTER_1_0_MANIFEST_FILENAME = "filter_1_0_manifest.json"
FILTER_1_0_SOURCE_URL = "https://pathofexile2.com/news/1420"
FILTER_1_0_API_URL = "https://pathofexile2.com/internal-api/news/1420"

_RENAME_RE = re.compile(r'^"(.+?)"\s+renamed\s+to\s+"(.+?)"$')

_ROMAN_TO_WORD: dict[str, str] = {
    "i": "one",
    "ii": "two",
    "iii": "three",
    "iv": "four",
    "1": "one",
    "2": "two",
    "3": "three",
    "4": "four",
}

# Explicit mapping for the few GGG Metadata/Items/Gems IDs whose internal leaf differs
# from the displayed English gem name (verified directly against news/1420 lists).
_EXPLICIT_METADATA_ID_TO_GEM: dict[str, str] = {
    "Metadata/Items/Gems/SupportGemFireAncestralBoost": "Ancestral Inferno",
    "Metadata/Items/Gems/SupportGemAdditionalRemnant": "Abundant Remnants I",
    "Metadata/Items/Gems/SupportGemAdditionalRemnantTwo": "Abundant Remnants II",
    "Metadata/Items/Gems/SupportGemLineageViridisLead": "Viridi's Lead",
    "Metadata/Items/Gems/UniqueSkillGemRendingDash": "Rending Dash",
}

# Filter display class -> (SQLite base_items.item_class, default poe2db_slug, max_p, max_s)
_FILTER_CLASS_TO_SQLITE_BASE: dict[str, tuple[str, str | None, int, int]] = {
    "One Hand Swords": ("One Hand Sword", "One_Hand_Swords", 3, 3),
    "Two Hand Swords": ("Two Hand Sword", "Two_Hand_Swords", 3, 3),
    "One Hand Maces": ("One Hand Mace", "One_Hand_Maces", 3, 3),
    "Two Hand Maces": ("Two Hand Mace", "Two_Hand_Maces", 3, 3),
    "Quarterstaves": ("Warstaff", "Quarterstaves", 3, 3),
    "Spears": ("Spear", "Spears", 3, 3),
    "Talismans": ("Talisman", "Talismans", 3, 3),
    "Daggers": ("Dagger", "Daggers", 3, 3),
    "Traps": ("Trap", "Traps", 3, 3),
    "Bows": ("Bow", "Bows", 3, 3),
    "Crossbows": ("Crossbow", "Crossbows", 3, 3),
    "Wands": ("Wand", "Wands", 3, 3),
    "Sceptres": ("Sceptre", "Sceptres", 3, 3),
    "Staves": ("Staff", "Staves", 3, 3),
    "Helmets": ("Helmet", "Helmets_str", 3, 3),
    "Boots": ("Boots", "Boots_str", 3, 3),
    "Gloves": ("Gloves", "Gloves_str", 3, 3),
    "Body Armours": ("Body Armour", "Body_Armours_str", 3, 3),
    "Tower Shields": ("Tower Shield", "Shields_str", 3, 3),
    "Crest Shields": ("Crest Shield", "Shields_str_int", 3, 3),
    "Targes": ("Targe", "Shields_str_dex", 3, 3),
    "Bucklers": ("Buckler", "Bucklers", 3, 3),
    "Foci": ("Focus", "Foci", 3, 3),
    "Amulets": ("Amulet", "Amulets", 3, 3),
    "Belts": ("Belt", "Belts", 3, 3),
    "Mana Flasks": ("ManaFlask", "Mana_Flasks", 1, 1),
    "Pinnacle Keys": ("PinnacleKeyStackable", None, 0, 0),
    "Coin": ("Coin", None, 0, 0),
}

_SHIELD_CLASS_META: dict[str, tuple[str, str]] = {
    "Tower Shields": ("Tower Shield", "Shields_str"),
    "Targes": ("Targe", "Shields_str_dex"),
    "Crest Shields": ("Crest Shield", "Shields_str_int"),
}

_ARMOUR_AND_BELT_TARGETS: list[str] = [
    "Body Armour",
    "Helmet",
    "Gloves",
    "Boots",
    "Shield",
    "Tower Shield",
    "Crest Shield",
    "Targe",
    "Buckler",
    "Focus",
    "Belt",
]

# Known Conquerors 1.0.0 crafting currency metadata for the 12 currencies revealed by news/1420
# beyond the 6 detailed cards on poe2db.tw.
_CurrencyHint = tuple[str, list[str], str, int | None, int | None, str | None]
_CONQUERORS_CURRENCY_HINTS: dict[str, _CurrencyHint] = {
    "Sanguine Iron": (
        "forgemark",
        ["Weapon", "Quiver"],
        "rare->replace_chosen_mod_with_forgemark",
        None,
        None,
        None,
    ),
    "Sovereign Iron": (
        "forgemark",
        ["Weapon", "Quiver"],
        "rare->replace_chosen_mod_with_forgemark",
        None,
        None,
        None,
    ),
    "Crimson Copper": (
        "forgemark",
        ["Weapon", "Quiver"],
        "rare->replace_chosen_mod_with_forgemark",
        None,
        None,
        None,
    ),
    "Incurable Hide": (
        "forgemark",
        _ARMOUR_AND_BELT_TARGETS,
        "rare->replace_chosen_mod_with_forgemark",
        None,
        None,
        None,
    ),
    "Undying Hide": (
        "forgemark",
        _ARMOUR_AND_BELT_TARGETS,
        "rare->replace_chosen_mod_with_forgemark",
        None,
        None,
        None,
    ),
    "Crimson Leather": (
        "forgemark",
        _ARMOUR_AND_BELT_TARGETS,
        "rare->replace_chosen_mod_with_forgemark",
        None,
        None,
        None,
    ),
    "Auric Gold": (
        "forgemark",
        ["Amulet", "Ring"],
        "rare->replace_chosen_mod_with_forgemark",
        None,
        None,
        None,
    ),
    "Eternal Gold": (
        "forgemark",
        ["Amulet", "Ring"],
        "rare->replace_chosen_mod_with_forgemark",
        None,
        None,
        None,
    ),
    "Crimson Silver": (
        "forgemark",
        ["Amulet", "Ring"],
        "rare->replace_chosen_mod_with_forgemark",
        None,
        None,
        None,
    ),
    "Raw Bloodstone": (
        "currency",
        [],
        "conquerors_1_0_currency",
        None,
        None,
        None,
    ),
    "Bloodvial of Sevira": (
        "bloodmark",
        [],
        "rare->replace_chosen_suffix_with_bloodmark",
        None,
        65,
        "suffix",
    ),
    "Mark of Silas": (
        "currency",
        [],
        "conquerors_1_0_currency",
        None,
        None,
        None,
    ),
}

_NON_GEM_RENAME_CLASSES: dict[str, str] = {
    "ancient greatblade": "Two Hand Swords",
    "sword spear": "Spears",
    "rune of acrobatics": "Augment",
    "legacy of a worthy foe": "Augment",
}


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")


def _flatten_ggg_content(node: Any, out: list[str] | None = None) -> list[str]:
    if out is None:
        out = []
    if isinstance(node, list):
        for item in node:
            _flatten_ggg_content(item, out)
    elif isinstance(node, dict):
        ntype = node.get("type")
        if ntype == "heading":
            heading_txt = "".join(_flatten_ggg_content(node.get("content", []))).strip()
            if heading_txt:
                out.append(f"\n###H: {heading_txt}\n")
            return out
        if ntype == "text" and node.get("text"):
            out.append(str(node["text"]))
        else:
            for key in ("content", "children"):
                if key in node:
                    _flatten_ggg_content(node[key], out)
            if ntype in ("paragraph", "listItem", "hardBreak"):
                out.append("\n")
    return out


def _gem_match_keys(name: str) -> list[str]:
    parts = re.findall(r"[A-Za-z0-9]+", name.lower())
    if not parts:
        return []
    joined = "".join(parts)
    if parts[-1] in _ROMAN_TO_WORD:
        base = "".join(parts[:-1])
        return [base + _ROMAN_TO_WORD[parts[-1]], joined, base]
    return [joined]


def parse_news_1420_payload(api_payload: dict[str, Any]) -> dict[str, Any]:
    """Parse GGG `internal-api/news/1420` JSON into canonical `filter_1_0_manifest.json`."""
    data = api_payload.get("data", api_payload)
    raw_text = "".join(_flatten_ggg_content(data.get("content", [])))
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]

    section = "Intro"
    sub: str | None = None
    shield_split: dict[str, list[str]] = {}
    new_items: dict[str, list[str]] = {}
    renamed_items: list[dict[str, str]] = []
    removed_items: list[str] = []
    gem_metadata_ids: list[str] = []

    for line in lines:
        if line.startswith("###H: "):
            section = line[6:].strip()
            sub = None
            continue
        if line.lower().startswith("item class:"):
            sub = line.split(":", 1)[1].strip()
            continue
        if section == "Item Class Changes" and sub:
            shield_split.setdefault(sub, []).append(line)
        elif section == "New Items" and sub:
            new_items.setdefault(sub, []).append(line)
        elif section == "Renamed Items":
            m = _RENAME_RE.match(line)
            if m:
                old_name = m.group(1).strip()
                new_name = m.group(2).strip()
                old_low = old_name.lower()
                kind = (
                    "base_or_augment"
                    if old_low in _NON_GEM_RENAME_CLASSES
                    else "gem"
                )
                entry: dict[str, str] = {"old": old_name, "new": new_name, "kind": kind}
                if old_low in _NON_GEM_RENAME_CLASSES:
                    entry["filter_class"] = _NON_GEM_RENAME_CLASSES[old_low]
                renamed_items.append(entry)
        elif section == "Removed Items":
            removed_items.append(line)
        elif section == "Build Guide Information" and line.startswith("Metadata/"):
            gem_metadata_ids.append(line)

    # Deduplicate lists while preserving deterministic ordering.
    shield_split = {k: list(dict.fromkeys(v)) for k, v in shield_split.items()}
    new_items = {k: list(dict.fromkeys(v)) for k, v in new_items.items()}
    removed_items = list(dict.fromkeys(removed_items))
    gem_metadata_ids = list(dict.fromkeys(gem_metadata_ids))

    # Map official Metadata/Items/Gems/... IDs to canonical gem names from news/1420.
    all_new_gems = [
        *new_items.get("Skill Gems", []),
        *new_items.get("Support Gems", []),
        *(r["new"] for r in renamed_items if r["kind"] == "gem"),
    ]
    gem_by_key: dict[str, str] = {}
    for gname in all_new_gems:
        for k in _gem_match_keys(gname):
            gem_by_key.setdefault(k, gname)

    gem_metadata_map: dict[str, str] = {}
    for mid in gem_metadata_ids:
        if mid in _EXPLICIT_METADATA_ID_TO_GEM:
            gem_metadata_map[mid] = _EXPLICIT_METADATA_ID_TO_GEM[mid]
            continue
        leaf = mid.rsplit("/", 1)[-1]
        stripped = re.sub(r"^(?:Unique)?(?:SkillGem|SupportGem)", "", leaf).lower()
        if stripped in gem_by_key:
            gem_metadata_map[mid] = gem_by_key[stripped]

    return {
        "patch": "1.0.0",
        "league": "Conquerors of Wraeclast",
        "source_url": FILTER_1_0_SOURCE_URL,
        "api_url": FILTER_1_0_API_URL,
        "published_at": str(data.get("createTime") or ""),
        "generated_at": datetime.now(UTC).isoformat(),
        "shield_class_split": shield_split,
        "new_items_by_class": new_items,
        "renamed_items": renamed_items,
        "removed_items": removed_items,
        "gem_metadata_ids": gem_metadata_ids,
        "gem_metadata_map": gem_metadata_map,
    }


def fetch_news_1420_payload(timeout: float = 20.0) -> dict[str, Any]:
    """Fetch official GGG PoE2 1.0.0 Item Filter Information JSON directly."""
    req = urllib.request.Request(
        FILTER_1_0_API_URL,
        headers={"User-Agent": "Mozilla/5.0 (compatible; poe2brain-sync/1.0)"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def load_filter_1_0_manifest(bundled_dir: Path) -> dict[str, Any] | None:
    """Load bundled `data/filter_1_0_manifest.json` when present (graceful None in unit tests)."""
    path = bundled_dir / FILTER_1_0_MANIFEST_FILENAME
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else None


def apply_filter_1_0_base_items(
    base_rows: list[tuple[Any, ...]],
    manifest: dict[str, Any] | None,
) -> tuple[list[tuple[Any, ...]], list[tuple[str, str, str, str, str]], dict[str, int]]:
    """Apply GGG 1.0.0 shield split, live promotions, renames, removals, and new base items."""
    stats = {
        "shields_reclassified": 0,
        "bases_promoted_live": 0,
        "bases_marked_removed": 0,
        "bases_supplemented": 0,
    }
    if not manifest:
        return base_rows, [], stats

    shield_base_to_meta: dict[str, tuple[str, str]] = {}
    for filter_cls, names in (manifest.get("shield_class_split") or {}).items():
        meta = _SHIELD_CLASS_META.get(filter_cls)
        if not meta:
            continue
        for nm in names:
            shield_base_to_meta[nm.strip().lower()] = meta

    new_base_class_by_low: dict[str, tuple[str, str, str | None, int, int]] = {}
    for filter_cls, names in (manifest.get("new_items_by_class") or {}).items():
        spec = _FILTER_CLASS_TO_SQLITE_BASE.get(filter_cls)
        if spec is None:
            continue
        ic_id, slug, max_p, max_s = spec
        for nm in names:
            new_base_class_by_low[nm.strip().lower()] = (nm.strip(), ic_id, slug, max_p, max_s)

    removed_low: set[str] = {
        str(x).strip().lower() for x in (manifest.get("removed_items") or []) if str(x).strip()
    }
    base_renames_old_to_new: dict[str, tuple[str, str]] = {}
    for r in manifest.get("renamed_items") or []:
        if r.get("kind") == "base_or_augment" and r.get("filter_class") != "Augment":
            old_nm = str(r.get("old") or "").strip()
            new_nm = str(r.get("new") or "").strip()
            fcls = str(r.get("filter_class") or "").strip()
            if old_nm and new_nm:
                base_renames_old_to_new[old_nm.lower()] = (new_nm, fcls)

    updated: list[tuple[Any, ...]] = []
    existing_by_low: dict[str, tuple[Any, ...]] = {}
    for row in base_rows:
        (
            bid,
            name,
            ic,
            slug,
            drop_lvl,
            max_p,
            max_s,
            tags_j,
            imps_j,
            props_j,
            is_live,
        ) = row
        low = str(name).strip().lower()
        new_ic = ic
        new_slug = slug
        new_live = int(is_live)

        if low in shield_base_to_meta:
            target_ic, target_slug = shield_base_to_meta[low]
            if new_ic != target_ic or new_slug != target_slug:
                new_ic = target_ic
                new_slug = target_slug
                stats["shields_reclassified"] += 1

        if low in new_base_class_by_low:
            _, target_ic, target_slug, _, _ = new_base_class_by_low[low]
            if new_ic in ("Shield", ""):
                new_ic = target_ic
            elif target_ic in ("Tower Shield", "Crest Shield", "Targe"):
                new_ic = target_ic
                new_slug = target_slug
            if not new_slug and target_slug:
                new_slug = target_slug
            if new_live == 0:
                new_live = 1
                stats["bases_promoted_live"] += 1

        if low in removed_low or low in base_renames_old_to_new:
            if new_live == 1:
                new_live = 0
                stats["bases_marked_removed"] += 1

        new_row = (
            bid,
            name,
            new_ic,
            new_slug,
            drop_lvl,
            max_p,
            max_s,
            tags_j,
            imps_j,
            props_j,
            new_live,
        )
        updated.append(new_row)
        existing_by_low.setdefault(low, new_row)

    extra_fts: list[tuple[str, str, str, str, str]] = []

    # Materialize renamed base targets (e.g. Chieftain Sword, Bladed Spear) from old base metadata.
    for old_low, (new_name, fcls) in base_renames_old_to_new.items():
        if new_name.lower() in existing_by_low:
            continue
        old_row = existing_by_low.get(old_low)
        spec = _FILTER_CLASS_TO_SQLITE_BASE.get(fcls)
        if old_row is not None:
            bid = f"filter_1_0:base:{_slugify(new_name)}"
            new_row = (
                bid,
                new_name,
                spec[0] if spec else old_row[2],
                old_row[3] or (spec[1] if spec else None),
                old_row[4],
                old_row[5],
                old_row[6],
                old_row[7],
                old_row[8],
                old_row[9],
                1,
            )
        else:
            ic_id, slug, max_p, max_s = spec or ("Unknown", None, 3, 3)
            bid = f"filter_1_0:base:{_slugify(new_name)}"
            new_row = (bid, new_name, ic_id, slug, 1, max_p, max_s, "[]", "[]", "{}", 1)
        updated.append(new_row)
        existing_by_low[new_name.lower()] = new_row
        stats["bases_supplemented"] += 1
        extra_fts.append(
            (
                "base_item",
                new_row[0],
                new_name,
                str(new_row[2]),
                f"{new_name} ({new_row[2]}, PoE2 1.0.0 official base item)",
            )
        )

    # Supplement brand-new 1.0.0 base items not present in upstream 0.5.5 RePoE2.
    for low, (canon_name, ic_id, slug, max_p, max_s) in sorted(new_base_class_by_low.items()):
        if low in existing_by_low:
            continue
        bid = f"filter_1_0:base:{_slugify(canon_name)}"
        new_row = (bid, canon_name, ic_id, slug, 1, max_p, max_s, "[]", "[]", "{}", 1)
        updated.append(new_row)
        existing_by_low[low] = new_row
        stats["bases_supplemented"] += 1
        extra_fts.append(
            (
                "base_item",
                bid,
                canon_name,
                ic_id,
                f"{canon_name} ({ic_id}, PoE2 1.0.0 official base item)",
            )
        )

    return updated, extra_fts, stats


def apply_filter_1_0_augments(
    aug_rows: list[tuple[Any, ...]],
    manifest: dict[str, Any] | None,
) -> tuple[list[tuple[Any, ...]], list[tuple[str, str, str, str, str]], int]:
    """Supplement official 1.0.0 Augments from `news/1420` and mark removed Vision Runes dead."""
    if not manifest:
        return aug_rows, [], 0

    removed_low = {str(x).strip().lower() for x in (manifest.get("removed_items") or [])}
    aug_renames_old_to_new: dict[str, str] = {
        str(r["old"]).strip().lower(): str(r["new"]).strip()
        for r in (manifest.get("renamed_items") or [])
        if r.get("filter_class") == "Augment"
    }

    updated: list[tuple[Any, ...]] = []
    existing_by_low: dict[str, tuple[Any, ...]] = {}
    for row in aug_rows:
        low = str(row[1]).strip().lower()
        if low in removed_low or low in aug_renames_old_to_new:
            row = (*row[:11], 0, *row[12:])
        updated.append(row)
        existing_by_low.setdefault(low, row)

    extra_fts: list[tuple[str, str, str, str, str]] = []
    supplemented = 0

    # Materialize renamed augments (Rune of Liberation, Legacy of Eyes of the Runefather).
    for old_low, new_name in aug_renames_old_to_new.items():
        if new_name.lower() in existing_by_low:
            continue
        old_row = existing_by_low.get(old_low)
        aid = f"filter_1_0:augment:{_slugify(new_name)}"
        if old_row is not None:
            new_row = (aid, new_name, *old_row[2:11], 1, *old_row[12:])
        else:
            atype = "legacy" if new_name.lower().startswith("legacy of ") else "rune"
            new_row = (
                aid,
                new_name,
                atype,
                1,
                1 if atype == "legacy" else None,
                None,
                0,
                1 if atype == "legacy" else 0,
                "{}",
                "{}",
                "{}",
                f"PoE2 1.0.0 {atype} augment ({FILTER_1_0_SOURCE_URL}).",
                1,
                None,
                None,
            )
        updated.append(new_row)
        existing_by_low[new_name.lower()] = new_row
        supplemented += 1
        extra_fts.append(
            (
                "augment",
                aid,
                new_name,
                str(new_row[2]),
                f"{new_name} ({new_row[2]}, PoE2 1.0.0 augment): {new_row[11]}",
            )
        )

    for nm in (manifest.get("new_items_by_class") or {}).get("Augment", []):
        clean = str(nm).strip()
        if not clean or clean.lower() in existing_by_low:
            continue
        is_legacy = clean.lower().startswith("legacy of ")
        is_soul_core = clean.lower().startswith("soul core")
        atype = "legacy" if is_legacy else ("soul_core" if is_soul_core else "rune")
        aid = f"filter_1_0:augment:{_slugify(clean)}"
        desc = (
            f"PoE2 1.0.0 Aldur's Legacy Socket-Bound Augment ({FILTER_1_0_SOURCE_URL})."
            if is_legacy
            else f"PoE2 1.0.0 Augment ({FILTER_1_0_SOURCE_URL})."
        )
        new_row = (
            aid,
            clean,
            atype,
            1,
            1 if is_legacy else None,
            None,
            0,
            1 if is_legacy else 0,
            "{}",
            "{}",
            "{}",
            desc,
            1,
            None,
            None,
        )
        updated.append(new_row)
        existing_by_low[clean.lower()] = new_row
        supplemented += 1
        extra_fts.append(
            ("augment", aid, clean, atype, f"{clean} ({atype}, PoE2 1.0.0): {desc}")
        )

    return updated, extra_fts, supplemented


def apply_filter_1_0_crafting_levers(
    lever_rows: list[tuple[Any, ...]],
    manifest: dict[str, Any] | None,
) -> tuple[list[tuple[Any, ...]], list[tuple[str, str, str, str, str]], int]:
    """Supplement remaining 1.0.0 Stackable Currencies from `news/1420` into `crafting_levers`."""
    if not manifest:
        return lever_rows, [], 0

    removed_low = {str(x).strip().lower() for x in (manifest.get("removed_items") or [])}
    updated: list[tuple[Any, ...]] = []
    existing_low: set[str] = set()
    for row in lever_rows:
        low = str(row[1]).strip().lower()
        existing_low.add(low)
        if low in removed_low and int(row[4]) == 1:
            row = (*row[:4], 0, *row[5:])
        updated.append(row)

    extra_fts: list[tuple[str, str, str, str, str]] = []
    supplemented = 0
    for nm in (manifest.get("new_items_by_class") or {}).get("Stackable Currency", []):
        clean = str(nm).strip()
        if not clean or clean.lower() in existing_low:
            continue
        existing_low.add(clean.lower())
        lever_id = _slugify(clean)
        cat, targets, applies_to, max_ilvl, min_floor, side = _CONQUERORS_CURRENCY_HINTS.get(
            clean,
            ("currency", [], "conquerors_1_0_currency", None, None, None),
        )
        desc = (
            f"Conquerors of Wraeclast 1.0.0 {cat} currency "
            f"(official GGG 1.0.0 Item Filter list: {FILTER_1_0_SOURCE_URL})."
        )
        updated.append(
            (
                lever_id,
                clean,
                f"filter_1_0:currency:{lever_id}",
                cat,
                1,
                applies_to,
                json.dumps(targets),
                max_ilvl,
                min_floor,
                side,
                None,
                "{}",
                desc,
            )
        )
        extra_fts.append(
            (
                "crafting_lever",
                lever_id,
                clean,
                cat,
                f"{clean} ({cat}, Conquerors of Wraeclast 1.0.0): {desc}",
            )
        )
        supplemented += 1

    return updated, extra_fts, supplemented


def apply_filter_1_0_gems(
    gem_rows: list[tuple[Any, ...]],
    manifest: dict[str, Any] | None,
) -> tuple[list[tuple[Any, ...]], list[tuple[str, str, str, str, str]], dict[str, int]]:
    """Attach GGG 1.0.0 `Metadata/Items/Gems/...` IDs and supplement missing 1.0.0 gem names."""
    stats = {"gems_metadata_linked": 0, "gems_supplemented": 0}
    if not manifest:
        return gem_rows, [], stats

    # Build gem_name_low -> list of official GGG Metadata IDs.
    meta_ids_by_gem_low: dict[str, list[str]] = {}
    for mid, gname in (manifest.get("gem_metadata_map") or {}).items():
        meta_ids_by_gem_low.setdefault(str(gname).strip().lower(), []).append(str(mid))

    updated: list[tuple[Any, ...]] = []
    existing_live_low: set[str] = set()
    for row in gem_rows:
        name_low = str(row[1]).strip().lower()
        if int(row[17]) == 1:
            existing_live_low.add(name_low)
        extra_ids = meta_ids_by_gem_low.get(name_low)
        if extra_ids:
            try:
                cur_aliases = list(json.loads(str(row[20] or "[]")))
            except json.JSONDecodeError:
                cur_aliases = []
            cur_id = str(row[0])
            changed = False
            for mid in extra_ids:
                if mid != cur_id and mid not in cur_aliases:
                    cur_aliases.append(mid)
                    changed = True
            if changed:
                row = (*row[:20], json.dumps(cur_aliases))
                stats["gems_metadata_linked"] += 1
        updated.append(row)

    extra_fts: list[tuple[str, str, str, str, str]] = []
    new_items = manifest.get("new_items_by_class") or {}
    for filter_cls, kind in (("Skill Gems", "active"), ("Support Gems", "support")):
        for nm in new_items.get(filter_cls, []):
            clean = str(nm).strip()
            low = clean.lower()
            if not clean or low in existing_live_low:
                continue
            existing_live_low.add(low)
            mids = meta_ids_by_gem_low.get(low) or []
            primary_id = mids[0] if mids else f"filter_1_0:gem:{_slugify(clean)}"
            alias_ids = mids[1:] if len(mids) > 1 else []
            tags = ["support"] if kind == "support" else ["grants_active_skill"]
            desc = (
                f"Official PoE2 1.0.0 {filter_cls[:-1]} "
                f"(Conquerors of Wraeclast; {FILTER_1_0_SOURCE_URL})."
            )
            updated.append(
                (
                    primary_id,
                    clean,
                    kind,
                    None,
                    None,
                    None,
                    None,
                    0,
                    0,
                    0,
                    None,
                    json.dumps(tags),
                    "{}",
                    "[]",
                    desc,
                    "[]",
                    "[]",
                    1,
                    None,
                    None,
                    json.dumps(alias_ids),
                )
            )
            extra_fts.append(
                ("gem", primary_id, clean, kind, f"{clean} ({kind}, PoE2 1.0.0): {desc}")
            )
            stats["gems_supplemented"] += 1

    return updated, extra_fts, stats
