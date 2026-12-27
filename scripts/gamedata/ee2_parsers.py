# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""RePoE2, Exiled Exchange 2, modsview, mechanics, and localization parsers & row builders."""

from __future__ import annotations

import base64
import binascii
import gzip
import json
import re
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from poe2brain.config import USER_AGENT
from poe2brain.crafting.mechanics import parse_currency_text, parse_omen_rule

REPOE_BASE_URL = "https://repoe-fork.github.io/poe2"
EE2_RAW_BASE_URL = (
    "https://raw.githubusercontent.com/Kvan7/Exiled-Exchange-2/master/renderer/public/data"
)

REPOE_FILES = (
    "base_items.min.json",
    "mods.min.json",
    "keywords.min.json",
    "augments.min.json",
    "skill_gems.min.json",
)

MARKUP_TAG_BRACE_RE = re.compile(r"<[A-Za-z0-9_]+>\{([^}]*)\}")
MARKUP_LINK_RE = re.compile(r"\[([^\]|]+)\|([^\]]+)\]")
MARKUP_SINGLE_RE = re.compile(r"\[([A-Za-z0-9_'\s-]+)\]")
HTML_TAG_RE = re.compile(r"<[^>]+>")

ORB_FLOORS: dict[str, tuple[str, str, int | None]] = {
    "Orb of Transmutation": ("orb", "normal->magic", 1),
    "Greater Orb of Transmutation": ("orb", "normal->magic", 55),
    "Perfect Orb of Transmutation": ("orb", "normal->magic", 70),
    "Orb of Augmentation": ("orb", "magic->magic", 1),
    "Greater Orb of Augmentation": ("orb", "magic->magic", 55),
    "Perfect Orb of Augmentation": ("orb", "magic->magic", 70),
    "Regal Orb": ("orb", "magic->rare", 1),
    "Greater Regal Orb": ("orb", "magic->rare", 35),
    "Perfect Regal Orb": ("orb", "magic->rare", 50),
    "Exalted Orb": ("orb", "rare->rare", 1),
    "Greater Exalted Orb": ("orb", "rare->rare", 35),
    "Perfect Exalted Orb": ("orb", "rare->rare", 50),
    "Chaos Orb": ("orb", "rare->rare", 1),
    "Greater Chaos Orb": ("orb", "rare->rare", 35),
    "Perfect Chaos Orb": ("orb", "rare->rare", 50),
    "Orb of Alchemy": ("orb", "normal|magic->rare", 1),
    "Orb of Annulment": ("orb", "magic|rare->same", None),
    "Fracturing Orb": ("orb", "rare(>=4mods)->fractured_rare", None),
    "Divine Orb": ("finisher", "magic|rare|unique->reroll_values", None),
    "Vaal Orb": ("finisher", "any->corrupted", None),
    "Orb of Chance": ("finisher", "normal->unique_or_destroy", None),
    "Artificer's Orb": ("socket_currency", "equipment->add_augment_socket", None),
    "Lesser Jeweller's Orb": ("gem_currency", "skill_gem->3_sockets", None),
    "Greater Jeweller's Orb": ("gem_currency", "skill_gem->4_sockets", None),
    "Perfect Jeweller's Orb": ("gem_currency", "skill_gem->5_sockets", None),
    "Architect's Orb": ("finisher", "corrupted->twice_corrupted_or_destroy", None),
    "Vaal Cultivation Orb": ("finisher", "unique->corrupted_mutated_unique", None),
    "Hinekora's Lock": ("meta_currency", "any->foresee_next_currency", None),
    "Mirror of Kalandra": ("finisher", "non_unique->mirrored_copy", None),
}


def _download_if_missing(url: str, dest: Path) -> Path:
    if dest.is_file() and dest.stat().st_size > 100:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        dest.write_bytes(resp.read())
    return dest


def ensure_upstream_cache(cache_root: Path) -> tuple[Path, Path]:
    repoe_dir = cache_root / "repoe"
    ee2_dir = cache_root / "ee2"
    tmp_repoe = Path("/tmp/poe2brain-craft/raw/repoe")
    tmp_ee2 = Path("/tmp/poe2brain-trade/Exiled-Exchange-2/renderer/public/data")

    for fname in REPOE_FILES:
        target = repoe_dir / fname
        if not target.is_file() and (tmp_repoe / fname).is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((tmp_repoe / fname).read_bytes())
        _download_if_missing(f"{REPOE_BASE_URL}/{fname}", target)

    for rel in ("en/items.ndjson", "remnants.json"):
        target = ee2_dir / rel
        if not target.is_file() and (tmp_ee2 / rel).is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((tmp_ee2 / rel).read_bytes())
        _download_if_missing(f"{EE2_RAW_BASE_URL}/{rel}", target)

    return repoe_dir, ee2_dir


def clean_ggg_markup(text: str) -> str:
    if not text:
        return ""
    s = MARKUP_TAG_BRACE_RE.sub(r"\1", text)
    s = MARKUP_LINK_RE.sub(r"\2", s)
    s = MARKUP_SINGLE_RE.sub(r"\1", s)
    s = HTML_TAG_RE.sub("", s)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[ \t]+", " ", s).strip()


def infer_keyword_category(key: str, term: str, defn: str) -> str:
    hay = f"{key} {term} {defn}".lower()
    if any(
        w in hay
        for w in (
            "omen",
            "essence",
            "desecrat",
            "fractur",
            "sanctif",
            "corrupt",
            "socket",
            "augment",
            "quality",
            "alloy",
            "catalyst",
        )
    ):
        return "crafting"
    if any(
        w in hay
        for w in (
            "waystone",
            "atlas",
            "tablet",
            "precursor",
            "ritual",
            "breach",
            "delirium",
            "expedition",
            "abyss",
        )
    ):
        return "atlas"
    if any(
        w in hay
        for w in (
            "ignite",
            "flammab",
            "shock",
            "chill",
            "freeze",
            "electrocute",
            "bleed",
            "poison",
            "stun",
            "ailment",
            "pin",
        )
    ):
        return "ailment"
    if any(
        w in hay
        for w in (
            "armour",
            "evasion",
            "deflect",
            "block",
            "energy shield",
            "ward",
            "resist",
            "charm",
            "flask",
            "leech",
        )
    ):
        return "defence"
    if any(
        w in hay
        for w in ("support", "spirit", "meta", "gem", "skill", "minion", "totem", "weapon set")
    ):
        return "gems"
    return "combat"


_CJK_RE = re.compile(r"[\u3400-\u9fff]")
_LIMITED_TO_RE = re.compile(r"\bLimited\s+to:\s*(\d+)", re.IGNORECASE)
_PLACEHOLDER_ITEM_NAMES: frozenset[str] = frozenset({"coming soon", "incomplete"})
_PLACEHOLDER_GEM_ID_RE = re.compile(
    r"(?:SkillGemUnknown|ReservationSkillGemUnknown|SupportGemUnknown)\d*$", re.IGNORECASE
)

# PoE2 Uncut Skill Gem tier -> character level unlock table (fallback when PoB2 Skill Lua lags).
_UNCUT_SKILL_TIER_UNLOCK_LEVEL: dict[int, int] = {
    1: 1,
    2: 3,
    3: 6,
    4: 10,
    5: 14,
    6: 18,
    7: 22,
    8: 26,
    9: 31,
    10: 36,
    11: 41,
    12: 46,
    13: 52,
    14: 58,
    15: 62,
    16: 66,
    17: 72,
    18: 78,
    19: 84,
    20: 90,
}

# 1.0 base classes that should ingest as live directly from RePoE2 even before EE2 updates.
_LIVE_1_0_REPOE_BASE_CLASSES: frozenset[str] = frozenset(
    {
        "Tower Shield",
        "Tower Shields",
        "TowerShield",
        "Crest Shield",
        "Crest Shields",
        "CrestShield",
        "Targe",
        "Targes",
        "Trap",
        "Traps",
        "TrapTool",
        "One Hand Sword",
        "One Hand Swords",
        "Two Hand Sword",
        "Two Hand Swords",
        "Dagger",
        "Daggers",
    }
)

# Official PoE2 1.0.0 (`https://pathofexile2.com/community/post/683`) post-sync overrides for
# entities whose 0.5.5 upstream RePoE2/EE2/PoB2 metadata lags behind official 1.0.0 rules.
PATCH_1_0_REMOVED_LEVERS: frozenset[str] = frozenset(
    {
        "Omen of Chaotic Rarity",
        "Omen of Chaotic Quantity",
        "Omen of Chaotic Monsters",
        "Omen of Chaotic Effectiveness",
    }
)

PATCH_1_0_REMOVED_AUGMENTS: frozenset[str] = frozenset(
    {
        "Lesser Vision Rune",
        "Vision Rune",
        "Greater Vision Rune",
        "Perfect Vision Rune",
    }
)

PATCH_1_0_LIVE_AUGMENTS: frozenset[str] = frozenset({"Soul Core of Vizoma"})

PATCH_1_0_AUGMENT_LIMIT_OVERRIDES: dict[str, int] = {
    "Soul Core of Quipolatl": 1,
}

PATCH_1_0_SOCKET_BOUND_AUGMENTS: frozenset[str] = frozenset(
    {
        "Aldur's Legacy",
        "Astrid's Creativity",
    }
)

PATCH_1_0_AUGMENT_RENAMES: dict[str, dict[str, Any]] = {
    "Rune of Acrobatics": {
        "name": "Rune of Liberation",
        "slot_effects_override": {"Martial Or Caster Weapon": ["+1 Charm Slot"]},
    },
}

_ITEM_CLASS_TO_UNIQUE_SLOT: dict[str, str] = {
    "Amulet": "amulet",
    "Amulets": "amulet",
    "Belt": "belt",
    "Belts": "belt",
    "Body Armour": "body",
    "Body Armours": "body",
    "Boots": "boots",
    "Bow": "bow",
    "Bows": "bow",
    "Buckler": "shield",
    "Bucklers": "shield",
    "Claw": "claw",
    "Claws": "claw",
    "Crest Shield": "shield",
    "Crest Shields": "shield",
    "Crossbow": "crossbow",
    "Crossbows": "crossbow",
    "Dagger": "dagger",
    "Daggers": "dagger",
    "Flail": "flail",
    "Flails": "flail",
    "Focus": "focus",
    "Foci": "focus",
    "Gloves": "gloves",
    "Helmet": "helmet",
    "Helmets": "helmet",
    "Jewel": "jewel",
    "Jewels": "jewel",
    "LifeFlask": "flask",
    "Life Flasks": "flask",
    "ManaFlask": "flask",
    "Mana Flasks": "flask",
    "One Hand Axe": "axe",
    "One Hand Axes": "axe",
    "One Hand Mace": "mace",
    "One Hand Maces": "mace",
    "One Hand Sword": "sword",
    "One Hand Swords": "sword",
    "Quarterstaff": "staff",
    "Quarterstaves": "staff",
    "Quiver": "quiver",
    "Quivers": "quiver",
    "Relic": "relic",
    "Relics": "relic",
    "Ring": "ring",
    "Rings": "ring",
    "Round Shield": "shield",
    "Round Shields": "shield",
    "Sceptre": "sceptre",
    "Sceptres": "sceptre",
    "Shield": "shield",
    "Shields": "shield",
    "Spear": "spear",
    "Spears": "spear",
    "Staff": "staff",
    "Staves": "staff",
    "Talisman": "talisman",
    "Talismans": "talisman",
    "Targe": "shield",
    "Targes": "shield",
    "Tower Shield": "shield",
    "Tower Shields": "shield",
    "TowerAugmentation": "tablet",
    "Trap": "trap",
    "Traps": "trap",
    "TrapTool": "trap",
    "Two Hand Axe": "axe",
    "Two Hand Axes": "axe",
    "Two Hand Mace": "mace",
    "Two Hand Maces": "mace",
    "Two Hand Sword": "sword",
    "Two Hand Swords": "sword",
    "UtilityFlask": "flask",
    "Charms": "flask",
    "Wand": "wand",
    "Wands": "wand",
    "Warstaff": "staff",
}


def _is_placeholder_name(name: str) -> bool:
    low = name.strip().lower()
    return (
        not low
        or low.startswith("[dnt")
        or "playtest" in low
        or low in _PLACEHOLDER_ITEM_NAMES
    )


def _normalize_repoe_req_weights(raw: Any) -> dict[str, int]:
    if not isinstance(raw, Mapping):
        return {}
    out = {
        "str": int(raw.get("strength", raw.get("str", 0)) or 0),
        "dex": int(raw.get("dexterity", raw.get("dex", 0)) or 0),
        "int": int(raw.get("intelligence", raw.get("int", 0)) or 0),
    }
    return out if any(v > 0 for v in out.values()) else {}


def _infer_unique_slot_category(
    base_type: str,
    base_items_by_name: Mapping[str, Mapping[str, Any]],
    tags: Sequence[str] = (),
) -> str:
    binfo = base_items_by_name.get(base_type.strip().lower())
    if binfo is not None:
        ic = str(binfo.get("item_class") or "").strip()
        if ic in _ITEM_CLASS_TO_UNIQUE_SLOT:
            return _ITEM_CLASS_TO_UNIQUE_SLOT[ic]

    tset = {str(t).strip().lower() for t in tags if str(t).strip()}
    for tag_key, slot in (
        ("sword", "sword"),
        ("dagger", "dagger"),
        ("trap", "trap"),
        ("shield", "shield"),
        ("buckler", "shield"),
        ("helmet", "helmet"),
        ("body_armour", "body"),
        ("gloves", "gloves"),
        ("boots", "boots"),
        ("ring", "ring"),
        ("amulet", "amulet"),
        ("belt", "belt"),
        ("bow", "bow"),
        ("crossbow", "crossbow"),
        ("spear", "spear"),
        ("mace", "mace"),
        ("axe", "axe"),
        ("staff", "staff"),
        ("wand", "wand"),
        ("sceptre", "sceptre"),
        ("quiver", "quiver"),
        ("focus", "focus"),
        ("jewel", "jewel"),
        ("flask", "flask"),
        ("charm", "flask"),
        ("talisman", "talisman"),
    ):
        if tag_key in tset:
            return slot

    low = base_type.strip().lower()
    for needle, slot in (
        ("tablet", "tablet"),
        ("relic", "relic"),
        ("targe", "shield"),
        ("shield", "shield"),
        ("buckler", "shield"),
        ("sword", "sword"),
        ("claymore", "sword"),
        ("scimitar", "sword"),
        ("rapier", "sword"),
        ("blade", "sword"),
        ("dagger", "dagger"),
        ("knife", "dagger"),
        ("shank", "dagger"),
        ("trap", "trap"),
        ("ring", "ring"),
        ("amulet", "amulet"),
        ("belt", "belt"),
        ("quiver", "quiver"),
        ("focus", "focus"),
        ("flask", "flask"),
        ("charm", "flask"),
        ("bow", "bow"),
        ("crossbow", "crossbow"),
        ("spear", "spear"),
        ("staff", "staff"),
        ("wand", "wand"),
        ("sceptre", "sceptre"),
        ("mace", "mace"),
        ("hammer", "mace"),
        ("axe", "axe"),
        ("talisman", "talisman"),
        ("jewel", "jewel"),
        ("diamond", "jewel"),
        ("ruby", "jewel"),
        ("emerald", "jewel"),
        ("sapphire", "jewel"),
        ("helm", "helmet"),
        ("crown", "helmet"),
        ("hood", "helmet"),
        ("mask", "helmet"),
        ("visage", "helmet"),
        ("gloves", "gloves"),
        ("gauntlets", "gloves"),
        ("mitts", "gloves"),
        ("bracers", "gloves"),
        ("boots", "boots"),
        ("greaves", "boots"),
        ("sandals", "boots"),
        ("cuisses", "boots"),
        ("armour", "body"),
        ("robe", "body"),
        ("vest", "body"),
        ("coat", "body"),
        ("mantle", "body"),
        ("plate", "body"),
        ("cuirass", "body"),
        ("garb", "body"),
    ):
        if needle in low:
            return slot
    return "other"


def map_base_to_poe2db_slug(item_class: str, name: str, tags: list[str]) -> str | None:
    tset = set(tags)
    armour_tag = None
    for candidate in ("str_dex_int", "str_dex", "str_int", "dex_int", "str", "dex", "int"):
        if f"{candidate}_armour" in tset:
            armour_tag = candidate
            break

    ic_map = {
        "Claw": "Claws",
        "Claws": "Claws",
        "Dagger": "Daggers",
        "Daggers": "Daggers",
        "Wand": "Wands",
        "Wands": "Wands",
        "One Hand Sword": "One_Hand_Swords",
        "One Hand Swords": "One_Hand_Swords",
        "One Hand Axe": "One_Hand_Axes",
        "One Hand Axes": "One_Hand_Axes",
        "One Hand Mace": "One_Hand_Maces",
        "One Hand Maces": "One_Hand_Maces",
        "Sceptre": "Sceptres",
        "Sceptres": "Sceptres",
        "Spear": "Spears",
        "Spears": "Spears",
        "Flail": "Flails",
        "Flails": "Flails",
        "Bow": "Bows",
        "Bows": "Bows",
        "Staff": "Staves",
        "Staves": "Staves",
        "Warstaff": "Quarterstaves",
        "Quarterstaff": "Quarterstaves",
        "Quarterstaves": "Quarterstaves",
        "Two Hand Sword": "Two_Hand_Swords",
        "Two Hand Swords": "Two_Hand_Swords",
        "Two Hand Axe": "Two_Hand_Axes",
        "Two Hand Axes": "Two_Hand_Axes",
        "Two Hand Mace": "Two_Hand_Maces",
        "Two Hand Maces": "Two_Hand_Maces",
        "Crossbow": "Crossbows",
        "Crossbows": "Crossbows",
        "Trap": "Traps",
        "Traps": "Traps",
        "TrapTool": "Traps",
        "Talisman": "Talismans",
        "Talismans": "Talismans",
        "Amulet": "Amulets",
        "Amulets": "Amulets",
        "Ring": "Rings",
        "Rings": "Rings",
        "Belt": "Belts",
        "Belts": "Belts",
        "Quiver": "Quivers",
        "Quivers": "Quivers",
        "Buckler": "Bucklers",
        "Bucklers": "Bucklers",
        "Tower Shield": "Shields_str",
        "Tower Shields": "Shields_str",
        "TowerShield": "Shields_str",
        "Crest Shield": "Shields_str_int",
        "Crest Shields": "Shields_str_int",
        "CrestShield": "Shields_str_int",
        "Targe": "Shields_str_dex",
        "Targes": "Shields_str_dex",
        "Round Shield": "Shields_str_dex",  # soft alias for official 1.0 Targes
        "Round Shields": "Shields_str_dex",
        "RoundShield": "Shields_str_dex",
        "Focus": "Foci",
        "Foci": "Foci",
        "LifeFlask": "Life_Flasks",
        "Life Flasks": "Life_Flasks",
        "ManaFlask": "Mana_Flasks",
        "Mana Flasks": "Mana_Flasks",
        "UtilityFlask": "Charms",
        "Charms": "Charms",
    }
    if item_class in ic_map:
        return ic_map[item_class]

    if item_class == "Gloves" and armour_tag:
        return f"Gloves_{armour_tag}"
    if item_class == "Boots" and armour_tag:
        return f"Boots_{armour_tag}"
    if item_class in ("Body Armour", "Body Armours") and armour_tag:
        return f"Body_Armours_{armour_tag}"
    if item_class in ("Helmet", "Helmets") and armour_tag:
        return f"Helmets_{armour_tag}"
    if item_class in ("Shield", "Shields"):
        if "buckler" in tset or "dex_armour" in tset:
            return "Bucklers"
        if armour_tag in ("str", "str_dex", "str_int"):
            return f"Shields_{armour_tag}"
        name_low = name.lower()
        if "targe" in name_low or "round shield" in name_low:
            return "Shields_str_dex"
        if "crest shield" in name_low:
            return "Shields_str_int"
        return "Shields_str"

    if item_class in ("Jewel", "Jewels"):
        jewel_names = (
            "Time-Lost Ruby",
            "Time-Lost Emerald",
            "Time-Lost Sapphire",
            "Time-Lost Diamond",
            "Ruby",
            "Emerald",
            "Sapphire",
            "Diamond",
        )
        for jname in jewel_names:
            if jname.lower() in name.lower():
                return jname.replace(" ", "_")

    if "Tablet" in name:
        for tab in (
            "Breach",
            "Expedition",
            "Delirium",
            "Ritual",
            "Irradiated",
            "Overseer",
            "Abyss",
            "Temple",
        ):
            if tab.lower() in name.lower():
                return f"{tab}_Tablet"

    if "Waystone" in name:
        m = re.search(r"Tier\s+(\d+)", name)
        if m:
            tier_num = int(m.group(1))
            if tier_num <= 5:
                return "Waystones_low_tier"
            return "Waystones_mid_tier" if tier_num <= 10 else "Waystones_top_tier"
        return "Waystones_top_tier"

    if "Relic" in name:
        for rtype in ("Urn", "Amphora", "Vase", "Seal", "Coffer", "Tapestry", "Incense"):
            if rtype.lower() in name.lower():
                return f"{rtype}_Relic"

    return None


def gen_type_id_to_side(gen_type_id: int, repo_gen_type: str | None, pool_name: str) -> str:
    if pool_name == "corrupted":
        return "corrupted"
    if pool_name == "corruption_upgrade":
        return repo_gen_type if repo_gen_type in ("prefix", "suffix") else "corrupted"
    if gen_type_id == 1 or repo_gen_type == "prefix":
        return "prefix"
    if gen_type_id == 2 or repo_gen_type == "suffix":
        return "suffix"
    if gen_type_id == 3:
        return "implicit"
    if gen_type_id == 5:
        return "corrupted"
    return repo_gen_type or pool_name


def extract_icon_dds_and_leaf(icon_url: str | None) -> tuple[str | None, str | None]:
    """Decode `(dds_file, art_leaf)` from a GGG/EE2 `/gen/image/` URL (ignoring %NOT_FOUND%)."""
    if not icon_url or "%NOT_FOUND%" in icon_url:
        return None, None
    leaf = icon_url.rsplit("/", 1)[-1].removesuffix(".png").strip() or None
    m = re.search(r"/gen/image/([^/]+)/", icon_url)
    if not m:
        return None, leaf
    try:
        raw_b64 = m.group(1)
        raw_b64 += "=" * (-len(raw_b64) % 4)
        decoded = json.loads(base64.urlsafe_b64decode(raw_b64))
        if isinstance(decoded, list) and len(decoded) >= 3 and isinstance(decoded[2], dict):
            f_path = str(decoded[2].get("f") or "").strip() or None
            if f_path:
                f_path = f_path.removeprefix("Art/").removesuffix(".dds")
            return f_path, leaf
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None, leaf
    return None, leaf


def normalize_repoe_dds(dds_path: str | None) -> tuple[str | None, str | None]:
    """Normalize RePoE `visual_identity.dds_file` (`Art/.../Foo.dds`) into `(dds, leaf)`."""
    if not dds_path:
        return None, None
    norm = str(dds_path).strip().removeprefix("Art/").removesuffix(".dds").strip()
    if not norm:
        return None, None
    leaf = norm.rsplit("/", 1)[-1].strip() or None
    return norm, leaf


def load_ee2_live_index(ee2_data_dir: Path) -> tuple[set[str], dict[str, dict[str, Any]]]:
    ee2_items_path = ee2_data_dir / "en" / "items.ndjson"
    live_names: set[str] = set()
    ee2_by_name: dict[str, dict[str, Any]] = {}
    for line in ee2_items_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        for key in ("name", "refName"):
            val = (obj.get(key) or "").strip()
            if val:
                live_names.add(val)
                ee2_by_name[val] = obj
    return live_names, ee2_by_name


def load_ee2_namespace_entries(
    ee2_data_dir: Path,
    namespace: str,
) -> list[dict[str, Any]]:
    """Return all entries in `ee2_data_dir/en/items.ndjson` matching `namespace`."""
    ee2_items_path = ee2_data_dir / "en" / "items.ndjson"
    if not ee2_items_path.is_file():
        return []
    target_ns = namespace.strip().upper()
    out: list[dict[str, Any]] = []
    for line in ee2_items_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        if str(obj.get("namespace") or "").upper() == target_ns:
            out.append(obj)
    return out


def extract_ee2_icon_maps(
    ee2_data_dir: Path,
) -> dict[str, dict[str, tuple[str | None, str | None]]]:
    """Build namespace-scoped `{namespace: {name: (dds_file, art_leaf)}}` from EE2 items.ndjson."""
    ee2_items_path = ee2_data_dir / "en" / "items.ndjson"
    out: dict[str, dict[str, tuple[str | None, str | None]]] = {}
    if not ee2_items_path.is_file():
        return out
    for line in ee2_items_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        ns = str(obj.get("namespace") or "").upper()
        if not ns:
            continue
        dds_file, art_leaf = extract_icon_dds_and_leaf(obj.get("icon"))
        if not dds_file and not art_leaf:
            continue
        ns_map = out.setdefault(ns, {})
        for key in ("name", "refName"):
            val = (obj.get(key) or "").strip()
            if val and val not in ns_map:
                ns_map[val] = (dds_file, art_leaf)
    return out


def build_keyword_rows(
    keywords_raw: dict[str, Any],
    blacklist_names: set[str],
    blacklist_compact: set[str],
    removed_set: set[str],
) -> tuple[list[tuple], list[tuple[str, str, str, str, str]]]:
    kw_rows: list[tuple] = []
    fts_rows: list[tuple[str, str, str, str, str]] = []
    for kid, val in sorted(keywords_raw.items()):
        term = (val.get("term") or kid).strip()
        raw_def = (val.get("definition") or "").strip()
        if not raw_def:
            continue
        kid_compact = re.sub(r"[^a-z0-9]+", "", kid.lower())
        if term in blacklist_names or term in removed_set or kid_compact in blacklist_compact:
            continue
        clean_def = clean_ggg_markup(raw_def)
        cat = infer_keyword_category(kid, term, clean_def)
        kw_rows.append((kid, term, clean_def, raw_def, cat))
        fts_rows.append(("keyword", kid, term, cat, f"{term} ({kid}): {clean_def}"))
    return kw_rows, fts_rows


def build_mechanics_fact_rows(
    mechanics_facts: list[dict[str, Any]],
) -> tuple[list[tuple], list[tuple[str, str, str, str, str]]]:
    mf_rows: list[tuple] = []
    fts_rows: list[tuple[str, str, str, str, str]] = []
    for f in mechanics_facts:
        prior_rule = f.get("prior_rule_0_5")
        changed_in = f.get("changed_in_patch")
        pob2_status = f.get("pob2_calc_status")
        preliminary = 1 if f.get("preliminary") else 0
        mf_rows.append(
            (
                f["slug"],
                f["title"],
                f["category"],
                json.dumps(f["tags"], ensure_ascii=False),
                f["poe1_or_stale_trap"],
                f["poe2_live_rule"],
                f.get("formula_expr"),
                f["source_ref"],
                f["patch_verified"],
                changed_in,
                prior_rule,
                pob2_status,
                preliminary,
            )
        )
        prior_part = f" | Prior 0.5 Rule: {prior_rule}" if prior_rule else ""
        fts_body = (
            f"{f['title']} | Tags: {', '.join(f['tags'])} | "
            f"PoE2 Live Rule: {f['poe2_live_rule']}{prior_part} | "
            f"Formula: {f.get('formula_expr') or ''} | "
            f"Trap to Avoid: {f['poe1_or_stale_trap']}"
        )
        fts_rows.append(("mechanic_fact", f["slug"], f["title"], f["category"], fts_body))
    return mf_rows, fts_rows


def build_gem_rows(
    pob_gems: dict[str, dict[str, Any]],
    pob_skills: dict[str, dict[str, Any]],
    skill_gems_raw: dict[str, Any],
    live_names: set[str],
    ee2_by_name: dict[str, dict[str, Any]],
    *,
    base_items_raw: dict[str, Any] | None = None,
    ee2_gem_icons: dict[str, tuple[str | None, str | None]] | None = None,
    skill_mechanics_rows: list[tuple] | None = None,
    ee2_gem_entries: Sequence[Mapping[str, Any]] | None = None,
    stats_out: dict[str, int] | None = None,
) -> tuple[list[tuple], list[tuple[str, str, str, str, str]]]:
    from .pob_parsers import compute_gem_stat_requirement, merge_gem_pob_quality_stats

    # Index per-level requirements from skill_mechanics by lower(name)
    mech_levels_by_name: dict[str, dict[int, int]] = {}
    for sm in skill_mechanics_rows or ():
        if len(sm) < 12:
            continue
        sm_name = str(sm[1]).strip().lower()
        if not sm_name:
            continue
        scaling = json.loads(sm[11]) if sm[11] else []
        lvl_map = mech_levels_by_name.setdefault(sm_name, {})
        for snap in scaling:
            gl = snap.get("gem_level")
            rl = snap.get("required_level")
            if isinstance(gl, int) and isinstance(rl, int) and gl not in lvl_map:
                lvl_map[gl] = rl

    all_gem_ids = sorted(set(pob_gems.keys()) | set(skill_gems_raw.keys()))
    bi_map = base_items_raw or {}
    gem_icons = ee2_gem_icons or {}

    # Parse every candidate entry, then deduplicate & merge by `(name.lower(), is_support)`
    kind_priority = {
        "lineage_support": 5,
        "support": 4,
        "meta": 3,
        "spirit": 2,
        "active": 1,
    }
    grouped: dict[tuple[str, bool], list[dict[str, Any]]] = {}

    for gid in all_gem_ids:
        pg = pob_gems.get(gid) or {}
        rg = skill_gems_raw.get(gid) or {}
        bitem = rg.get("base_item") or {}
        if bitem.get("release_state") == "unreleased" or _PLACEHOLDER_GEM_ID_RE.search(gid):
            continue
        bi_entry = bi_map.get(gid) or {}
        name = (
            pg.get("name")
            or bitem.get("display_name")
            or rg.get("support_name")
            or bi_entry.get("name")
            or ""
        ).strip()
        if _is_placeholder_name(name):
            continue

        repoe_craft_lvl = rg.get("crafting_level")
        repoe_craft_lvl_int = int(repoe_craft_lvl) if isinstance(repoe_craft_lvl, int) else 0
        is_repoe_released = (
            gid in skill_gems_raw
            and bitem.get("release_state") == "released"
            and (repoe_craft_lvl_int > 0 or bool(rg.get("is_lineage")))
        )
        is_live = 1 if (name in live_names or gid in pob_gems or is_repoe_released) else 0
        if not is_live:
            continue

        ee2_entry = ee2_by_name.get(name) or {}
        ee2_cat_low = str((ee2_entry.get("craftable") or {}).get("category") or "").lower()

        tags = [str(t).strip() for t in (pg.get("tags") or []) if str(t).strip()]
        if not tags:
            seen_t: set[str] = set()
            for raw_t in (*(rg.get("tags") or ()), *(rg.get("crafting_types") or ())):
                t_norm = str(raw_t).strip().lower()
                if t_norm and t_norm not in seen_t:
                    seen_t.add(t_norm)
                    tags.append(t_norm)

        pob_gtype = (pg.get("gem_type") or rg.get("gem_type") or "active").lower()
        raw_tier = pg.get("tier")
        if (raw_tier is None or raw_tier == 0) and repoe_craft_lvl_int > 0:
            raw_tier = repoe_craft_lvl_int

        grants_skills = rg.get("grants_skills")
        grants_skills_list = (
            [str(x) for x in grants_skills if x] if isinstance(grants_skills, list) else []
        )
        first_granted = grants_skills_list[0] if grants_skills_list else None
        ge_id = pg.get("granted_effect_id") or rg.get("granted_effect_id") or first_granted
        ps = pob_skills.get(str(ge_id)) if ge_id else None

        is_support = (
            "support" in pob_gtype
            or "SupportGem" in gid
            or gid.endswith("Support")
            or ee2_cat_low == "support skill gem"
        )
        is_lineage = (
            bool(ps and ps.get("is_lineage"))
            or bool(rg.get("is_lineage"))
            or ("lineage" in tags)
        )
        is_kalguuran = (
            is_support
            and not is_lineage
            and (raw_tier is None or raw_tier == 0)
            and bool(ps and ps.get("color") == 4)
        )
        is_legacy_support = is_support and (
            bool(
                ps
                and (
                    ps.get("is_legacy")
                    or ps.get("is_hidden")
                    or ps.get("from_item")
                    or ps.get("from_tree")
                )
            )
            or (
                gid in pob_gems
                and (raw_tier is None or raw_tier == 0)
                and not is_lineage
                and not is_kalguuran
            )
        )
        if is_support and not is_lineage and not is_legacy_support:
            if "'" in name or (
                ee2_entry.get("craftable") is None
                and "Support" not in name
                and (raw_tier is None or raw_tier == 0)
            ):
                is_lineage = True
        if is_support and re.search(r"\b(I|II|III|IV|V)$", name):
            roman = name.split()[-1]
            raw_tier = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5}.get(roman, raw_tier)
            is_lineage = False
        if raw_tier == 0:
            raw_tier = None

        if is_lineage:
            gem_kind = "lineage_support"
            max_copies = 1
        elif is_support:
            gem_kind = "support"
            max_copies = None
        elif (
            "meta" in tags
            or pob_gtype == "meta"
            or "meta skill gem" in ee2_cat_low
            or name.startswith("Cast on ")
            or "Invocation" in name
        ):
            gem_kind = "meta"
            max_copies = None
        elif (
            pob_gtype == "spirit"
            or "persistent" in tags
            or "aura" in tags
            or "herald" in tags
        ):
            gem_kind = "spirit"
            max_copies = None
        else:
            gem_kind = "active"
            max_copies = None

        rec_supports = list(rg.get("recommended_supports") or [])
        gem_desc = (
            (ps.get("description") if ps else None)
            or clean_ggg_markup(str(rg.get("support_text") or rg.get("description") or ""))
            or clean_ggg_markup((bitem.get("properties") or {}).get("description") or "")
            or clean_ggg_markup((bi_entry.get("properties") or {}).get("description") or "")
            or None
        )
        q_stats, aq_stats = merge_gem_pob_quality_stats(
            pg,
            pob_skills,
            primary_skill_id=str(ge_id) if ge_id else None,
            extra_skill_ids=grants_skills_list,
            is_support=is_support,
        )

        raw_dds = (
            ((bi_entry.get("visual_identity") or {}).get("dds_file"))
            or ((bitem.get("visual_identity") or {}).get("dds_file"))
            or rg.get("icon_dds_file")
        )
        dds_file, art_leaf = normalize_repoe_dds(raw_dds)
        if not dds_file and not art_leaf:
            dds_file, art_leaf = gem_icons.get(name, (None, None))
        if not dds_file and not art_leaf and ee2_entry.get("icon"):
            dds_file, art_leaf = extract_icon_dds_and_leaf(ee2_entry.get("icon"))

        pg_req_weights = dict(pg.get("req_weights") or {})
        req_weights = (
            pg_req_weights
            if any(int(v or 0) > 0 for v in pg_req_weights.values())
            else _normalize_repoe_req_weights(rg.get("requirement_weights"))
        )
        raw_drop_lvl = bi_entry.get("drop_level") or bitem.get("drop_level")
        bitem_drop_lvl = (
            int(raw_drop_lvl)
            if isinstance(raw_drop_lvl, int) and raw_drop_lvl > 0
            else None
        )

        grouped.setdefault((name.lower(), is_support), []).append(
            {
                "gid": gid,
                "name": name,
                "gem_kind": gem_kind,
                "is_support": is_support,
                "in_pob": gid in pob_gems,
                "in_repoe": gid in skill_gems_raw,
                "in_ee2": name in live_names,
                "is_unique_trigger": "Unique" in gid or gid.endswith("SandPlayer"),
                "color": rg.get("color"),
                "raw_tier": raw_tier,
                "bitem_drop_lvl": bitem_drop_lvl,
                "max_copies": max_copies,
                "tags": tags,
                "req_weights": req_weights,
                "rec_supports": rec_supports,
                "description": gem_desc,
                "q_stats": q_stats,
                "aq_stats": aq_stats,
                "is_live": 0 if is_legacy_support else is_live,
                "is_legacy_support": is_legacy_support,
                "dds_file": dds_file,
                "art_leaf": art_leaf,
            }
        )

    # Second pass: synthesize live EE2 `namespace == "GEM"` entries missing from PoB2 & RePoE2
    covered_names_lower = {k[0] for k in grouped}
    seen_ee2_gems: set[str] = set()
    ee2_gem_iter: list[Mapping[str, Any]] = (
        list(ee2_gem_entries)
        if ee2_gem_entries is not None
        else [
            obj
            for _nm, obj in sorted(ee2_by_name.items())
            if isinstance(obj, Mapping) and str(obj.get("namespace") or "").upper() == "GEM"
        ]
    )
    for ee2_obj in ee2_gem_iter:
        if not isinstance(ee2_obj, Mapping):
            continue
        if str(ee2_obj.get("namespace") or "").upper() != "GEM":
            continue
        canon_name = str(ee2_obj.get("refName") or ee2_obj.get("name") or "").strip()
        if _is_placeholder_name(canon_name):
            continue
        low_name = canon_name.lower()
        if low_name in covered_names_lower or low_name in seen_ee2_gems:
            continue
        seen_ee2_gems.add(low_name)

        ee2_cat = str((ee2_obj.get("craftable") or {}).get("category") or "").strip().lower()
        ee2_tags = [str(t).strip().lower() for t in (ee2_obj.get("tags") or ()) if str(t).strip()]
        is_support = "support" in ee2_cat or "support" in ee2_tags
        raw_tier: int | None = None
        is_lineage = "lineage" in ee2_tags
        if is_support and re.search(r"\b(I|II|III|IV|V)$", canon_name):
            roman = canon_name.split()[-1]
            raw_tier = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5}.get(roman)
            is_lineage = False
        elif is_support and not is_lineage and "'" in canon_name:
            is_lineage = True

        if is_lineage:
            gem_kind = "lineage_support"
            max_copies: int | None = 1
        elif is_support:
            gem_kind = "support"
            max_copies = None
        elif (
            "meta" in ee2_cat
            or "meta" in ee2_tags
            or canon_name.startswith("Cast on ")
            or "Invocation" in canon_name
        ):
            gem_kind = "meta"
            max_copies = None
        elif (
            "spirit" in ee2_cat
            or "persistent" in ee2_tags
            or "aura" in ee2_tags
            or "herald" in ee2_tags
        ):
            gem_kind = "spirit"
            max_copies = None
        else:
            gem_kind = "active"
            max_copies = None

        dds_file, art_leaf = extract_icon_dds_and_leaf(ee2_obj.get("icon"))
        if not dds_file and not art_leaf:
            dds_file, art_leaf = gem_icons.get(canon_name, (None, None))
        slug = re.sub(r"[^a-z0-9]+", "_", low_name).strip("_")
        grouped.setdefault((low_name, is_support), []).append(
            {
                "gid": f"ee2:gem:{slug}",
                "name": canon_name,
                "gem_kind": gem_kind,
                "is_support": is_support,
                "in_pob": False,
                "in_repoe": False,
                "in_ee2": True,
                "is_unique_trigger": False,
                "color": None,
                "raw_tier": raw_tier,
                "bitem_drop_lvl": None,
                "max_copies": max_copies,
                "tags": ee2_tags,
                "req_weights": {},
                "rec_supports": [],
                "description": None,
                "q_stats": [],
                "aq_stats": [],
                "is_live": 1,
                "is_legacy_support": False,
                "dds_file": dds_file,
                "art_leaf": art_leaf,
            }
        )

    support_tier_unlock_levels = {1: 1, 2: 25, 3: 52}
    gem_rows: list[tuple] = []
    fts_rows: list[tuple[str, str, str, str, str]] = []
    repoe2_supplemented = 0
    ee2_supplemented = 0

    for (_name_low, is_sup), cands in sorted(grouped.items()):
        non_unique = [c for c in cands if not c["is_unique_trigger"]]
        active_cands = non_unique if non_unique else cands
        active_cands.sort(
            key=lambda c: (
                1 if c["in_pob"] else 0,
                1 if c["in_repoe"] else 0,
                1 if c["tags"] else 0,
                kind_priority.get(str(c["gem_kind"]), 0),
                1 if "/Gems/" in str(c["gid"]) else 0,
                -len(str(c["gid"])),
            ),
            reverse=True,
        )
        primary = active_cands[0]
        gid = str(primary["gid"])
        name = str(primary["name"])
        gem_kind = str(primary["gem_kind"])

        alias_ids = sorted({str(c["gid"]) for c in cands if str(c["gid"]) != gid})

        tags: list[str] = []
        req_weights: dict[str, int] = {}
        rec_supports: list[str] = []
        color: str | None = primary["color"]
        raw_tier: int | None = primary["raw_tier"]
        bitem_drop_lvl: int | None = primary["bitem_drop_lvl"]
        max_copies: int | None = primary["max_copies"]
        description: str | None = primary["description"]
        q_stats: list[str] = []
        aq_stats: list[str] = []
        dds_file: str | None = primary["dds_file"]
        art_leaf: str | None = primary["art_leaf"]

        for c in active_cands:
            for tg in c["tags"]:
                if tg not in tags:
                    tags.append(tg)
            if not req_weights and c["req_weights"]:
                req_weights = {str(k): int(v) for k, v in c["req_weights"].items()}
            for rs in c["rec_supports"]:
                if rs not in rec_supports:
                    rec_supports.append(rs)
            if color is None and c["color"]:
                color = str(c["color"])
            if raw_tier is None and c["raw_tier"] is not None:
                raw_tier = int(c["raw_tier"])
            if bitem_drop_lvl is None and c["bitem_drop_lvl"] is not None:
                bitem_drop_lvl = int(c["bitem_drop_lvl"])
            if max_copies is None and c["max_copies"] is not None:
                max_copies = int(c["max_copies"])
            if description is None and c["description"]:
                description = str(c["description"])
            for qs in c["q_stats"]:
                if qs not in q_stats:
                    q_stats.append(qs)
            for aqs in c["aq_stats"]:
                if aqs not in aq_stats:
                    aq_stats.append(aqs)
            if dds_file is None and c["dds_file"]:
                dds_file = str(c["dds_file"])
            if art_leaf is None and c["art_leaf"]:
                art_leaf = str(c["art_leaf"])

        # Strict separation: active/spirit/meta gems NEVER receive `support_tier`
        support_tier: int | None = raw_tier if is_sup else None
        uncut_gem_tier: int | None = raw_tier

        # Compute unlock required_level + numeric Str/Dex/Int requirements
        lvl_map = mech_levels_by_name.get(name.lower()) or {}
        if is_sup:
            if gem_kind == "lineage_support":
                required_level: int | None = 65
            else:
                required_level = support_tier_unlock_levels.get(support_tier or 1, 1)
            req_str = 0
            req_dex = 0
            req_int = 0
        else:
            unlock_gem_level = uncut_gem_tier if (uncut_gem_tier and uncut_gem_tier > 0) else 1
            required_level = lvl_map.get(unlock_gem_level)
            if required_level is None and lvl_map:
                required_level = lvl_map.get(1) or min(lvl_map.values())
            if required_level is None and uncut_gem_tier in _UNCUT_SKILL_TIER_UNLOCK_LEVEL:
                required_level = _UNCUT_SKILL_TIER_UNLOCK_LEVEL[uncut_gem_tier]
            if required_level is None and bitem_drop_lvl is not None:
                required_level = bitem_drop_lvl
            req_str = compute_gem_stat_requirement(
                required_level, int(req_weights.get("str", 0)), is_support=False
            )
            req_dex = compute_gem_stat_requirement(
                required_level, int(req_weights.get("dex", 0)), is_support=False
            )
            req_int = compute_gem_stat_requirement(
                required_level, int(req_weights.get("int", 0)), is_support=False
            )

        primary_is_live = 0 if any(c["is_legacy_support"] for c in active_cands) else 1
        if primary_is_live and not any(c["in_pob"] for c in cands):
            if any(c["in_repoe"] for c in cands):
                repoe2_supplemented += 1
            else:
                ee2_supplemented += 1

        gem_rows.append(
            (
                gid,
                name,
                gem_kind,
                color,
                support_tier,
                uncut_gem_tier,
                required_level,
                req_str,
                req_dex,
                req_int,
                max_copies,
                json.dumps(tags, ensure_ascii=False),
                json.dumps(req_weights, ensure_ascii=False),
                json.dumps(rec_supports, ensure_ascii=False),
                description,
                json.dumps(q_stats, ensure_ascii=False),
                json.dumps(aq_stats, ensure_ascii=False),
                primary_is_live,
                dds_file,
                art_leaf,
                json.dumps(alias_ids, ensure_ascii=False),
            )
        )
        # Preserve secondary RePoE2/legacy metadata IDs as non-live alias rows (is_live_poe2=0)
        # so live gem queries (`WHERE is_live_poe2 = 1`) are strictly deduplicated while legacy
        # ID lookups & table row-count invariants remain intact.
        for alt_gid in alias_ids:
            gem_rows.append(
                (
                    alt_gid,
                    name,
                    gem_kind,
                    color,
                    support_tier,
                    uncut_gem_tier,
                    required_level,
                    req_str,
                    req_dex,
                    req_int,
                    max_copies,
                    json.dumps(tags, ensure_ascii=False),
                    json.dumps(req_weights, ensure_ascii=False),
                    json.dumps(rec_supports, ensure_ascii=False),
                    description,
                    json.dumps(q_stats, ensure_ascii=False),
                    json.dumps(aq_stats, ensure_ascii=False),
                    0,
                    dds_file,
                    art_leaf,
                    json.dumps([gid], ensure_ascii=False),
                )
            )
        if primary_is_live:
            extra_fts = " ".join(x for x in (description or "", " ".join(aq_stats)) if x)
            tier_label = (
                f"support_tier={support_tier}"
                if is_sup
                else f"uncut_tier={uncut_gem_tier}"
            )
            fts_summary = (
                f"{name} ({gem_kind}, {tier_label}, req_lvl={required_level}, "
                f"max_copies={max_copies or 'unlimited'}): tags={' '.join(tags)} {extra_fts}"
            ).strip()
            fts_rows.append(("gem", gid, name, gem_kind, fts_summary))

    if stats_out is not None:
        stats_out["repoe2_only"] = repoe2_supplemented
        stats_out["ee2_only"] = ee2_supplemented
        stats_out["gems_repoe2_supplemented_count"] = repoe2_supplemented + ee2_supplemented

    return gem_rows, fts_rows


def build_base_item_rows(
    base_items_raw: dict[str, Any],
    mods_raw: dict[str, Any],
    live_names: set[str],
    blacklist_names: set[str],
    removed_set: set[str],
) -> tuple[list[tuple], list[tuple[str, str, str, str, str]]]:
    base_rows: list[tuple] = []
    fts_rows: list[tuple[str, str, str, str, str]] = []
    for bid, bval in sorted(base_items_raw.items()):
        if bval.get("release_state") == "unreleased":
            continue
        name = (bval.get("name") or "").strip()
        if _is_placeholder_name(name) or name in blacklist_names:
            continue
        iclass = bval.get("item_class") or "Unknown"
        tags = list(bval.get("tags") or [])
        is_1_0_repoe_live = (
            bval.get("release_state") == "released"
            and "not_for_sale" not in tags
            and iclass in _LIVE_1_0_REPOE_BASE_CLASSES
        )
        is_live = (
            0
            if name in removed_set
            else (1 if (name in live_names or is_1_0_repoe_live) else 0)
        )
        if not is_live and iclass in (
            "StackableCurrency",
            "Incubator",
            "MapFragment",
            "DelveStackableSocketableCurrency",
        ):
            continue

        slug = map_base_to_poe2db_slug(iclass, name, tags)
        if iclass in (
            "LifeFlask",
            "Life Flasks",
            "ManaFlask",
            "Mana Flasks",
            "UtilityFlask",
            "Charms",
        ):
            max_p, max_s = 1, 1
        elif iclass in ("Jewel", "Jewels") or "Tablet" in name:
            max_p, max_s = 2, 2
        else:
            max_p, max_s = 3, 3

        implicits_ids = bval.get("implicits") or []
        implicit_texts = [
            clean_ggg_markup((mods_raw.get(mid) or {}).get("text") or mid) for mid in implicits_ids
        ]
        props = dict(bval.get("properties") or {})
        dds_file = (bval.get("visual_identity") or {}).get("dds_file")
        if dds_file:
            props["dds_file"] = dds_file

        base_rows.append(
            (
                bid,
                name,
                iclass,
                slug,
                int(bval.get("drop_level") or 1),
                max_p,
                max_s,
                json.dumps(tags, ensure_ascii=False),
                json.dumps(implicit_texts, ensure_ascii=False),
                json.dumps(props, ensure_ascii=False),
                is_live,
            )
        )
        if is_live and iclass not in ("StackableCurrency", "Omen", "SoulCore"):
            fts_rows.append(
                (
                    "base_item",
                    bid,
                    name,
                    iclass,
                    f"{name} ({iclass}, poe2db={slug}, drop_lvl={bval.get('drop_level')}): "
                    f"implicits={'; '.join(implicit_texts)} tags={' '.join(tags)}",
                )
            )
    return base_rows, fts_rows


def build_augment_rows(
    augments_raw: dict[str, Any],
    base_items_raw: dict[str, Any],
    live_names: set[str],
    pob_augment_meta: dict[str, dict[str, Any]] | None = None,
    *,
    removed_set: set[str] | None = None,
    ee2_icons: Mapping[str, tuple[str | None, str | None]] | None = None,
) -> tuple[list[tuple], list[tuple[str, str, str, str, str]]]:
    aug_rows: list[tuple] = []
    fts_rows: list[tuple[str, str, str, str, str]] = []
    pob_meta = pob_augment_meta or {}
    removed = set(removed_set or set()) | set(PATCH_1_0_REMOVED_AUGMENTS)
    icon_map = ee2_icons or {}

    existing_aug_names_lower: set[str] = set()
    for raw_aid, raw_aval in augments_raw.items():
        raw_binfo = base_items_raw.get(raw_aid) or {}
        if raw_binfo.get("release_state") == "unreleased":
            continue
        raw_nm = (raw_binfo.get("name") or raw_aval.get("name") or raw_aid.split("/")[-1]).strip()
        if raw_nm and not _is_placeholder_name(raw_nm):
            existing_aug_names_lower.add(raw_nm.lower())

    for aid, aval in sorted(augments_raw.items()):
        binfo = base_items_raw.get(aid) or {}
        if binfo.get("release_state") == "unreleased":
            continue
        raw_name = (binfo.get("name") or aval.get("name") or aid.split("/")[-1]).strip()
        if _is_placeholder_name(raw_name):
            continue

        name = raw_name
        renamed_from: str | None = None
        superseded_by_native_rename = False
        rename_spec = PATCH_1_0_AUGMENT_RENAMES.get(raw_name)
        if rename_spec is not None:
            new_name = str(rename_spec["name"])
            if new_name.lower() not in existing_aug_names_lower:
                renamed_from = raw_name
                name = new_name
            else:
                superseded_by_native_rename = True

        desc = clean_ggg_markup(
            (binfo.get("properties") or {}).get("description")
            or aval.get("description")
            or ""
        )
        desc_lc = desc.lower()
        btags = {str(t).strip().lower() for t in (binfo.get("tags") or ()) if str(t).strip()}
        is_aldurs_legacy_rune = aid.startswith(
            "Metadata/Items/SoulCores/RuneOlrothsLegacy"
        ) or name.startswith("Legacy of ")
        is_socket_bound = (
            1
            if (
                "cannot be retrieved or replaced" in desc_lc
                or "cannot be removed, replaced" in desc_lc
                or "socket-bound" in desc_lc
                or "socket bound" in desc_lc
                or bool(aval.get("is_socket_bound"))
                or name in PATCH_1_0_SOCKET_BOUND_AUGMENTS
                or is_aldurs_legacy_rune
            )
            else 0
        )
        pmeta = pob_meta.get(name) or (pob_meta.get(renamed_from) if renamed_from else None) or {}
        limit_val = (
            int(aval["limit"])
            if str(aval.get("limit") or "").isdigit()
            else pmeta.get("limit")
        )
        if limit_val is None:
            lim_m = _LIMITED_TO_RE.search(desc)
            if lim_m:
                limit_val = int(lim_m.group(1))
        if name in PATCH_1_0_AUGMENT_LIMIT_OVERRIDES:
            limit_val = PATCH_1_0_AUGMENT_LIMIT_OVERRIDES[name]

        raw_limit_id = aval.get("limit_id") or aval.get("limitId") or pmeta.get("limit_id")
        limit_id = str(raw_limit_id).strip() if raw_limit_id else None
        if limit_id is None and (
            "ancient_augment" in btags
            or "ancient augment" in desc_lc
            or "limit: 1 ancient" in desc_lc
        ):
            limit_id = "AncientAugment"
        is_ancient_augment = 1 if limit_id == "AncientAugment" else 0

        socket_rules: dict[str, Any] = {}
        if isinstance(aval.get("socket_rules"), Mapping):
            socket_rules.update(aval["socket_rules"])
        if isinstance(pmeta.get("socket_rules"), Mapping):
            socket_rules.update(pmeta["socket_rules"])
        if is_socket_bound and "is_socket_bound" not in socket_rules:
            socket_rules["is_socket_bound"] = True

        req_lvl = int(aval.get("required_level") or binfo.get("drop_level") or 1)
        aug_type = clean_ggg_markup(
            str(aval.get("type_name") or aval.get("type_id") or pmeta.get("type") or "Augment")
        )

        slot_effects: dict[str, list[str]] = {}
        bonded_effects: dict[str, list[str]] = {}
        for slot_key, sdata in (aval.get("categories") or {}).items():
            if not isinstance(sdata, Mapping):
                continue
            st = [clean_ggg_markup(x) for x in (sdata.get("stat_text") or [])]
            if st:
                slot_effects[slot_key] = st
            bt = [clean_ggg_markup(x) for x in (sdata.get("bonded_stat_text") or [])]
            if bt:
                bonded_effects[slot_key] = bt
        if renamed_from is not None and rename_spec is not None:
            for slot_key, fx_lines in (rename_spec.get("slot_effects_override") or {}).items():
                slot_effects[str(slot_key)] = [str(x) for x in fx_lines]

        if name in removed or raw_name in removed or superseded_by_native_rename:
            is_live = 0
        elif (
            name in PATCH_1_0_LIVE_AUGMENTS
            or name in live_names
            or (renamed_from is not None and renamed_from in live_names)
        ):
            is_live = 1
        else:
            is_live = 0

        dds_file, art_leaf = normalize_repoe_dds(
            (binfo.get("visual_identity") or {}).get("dds_file")
        )
        if not dds_file and not art_leaf:
            dds_file, art_leaf = (
                icon_map.get(name)
                or (icon_map.get(renamed_from) if renamed_from else None)
                or (None, None)
            )
        aug_rows.append(
            (
                aid,
                name,
                aug_type,
                req_lvl,
                limit_val,
                limit_id,
                is_ancient_augment,
                is_socket_bound,
                json.dumps(socket_rules, ensure_ascii=False),
                json.dumps(slot_effects, ensure_ascii=False),
                json.dumps(bonded_effects, ensure_ascii=False),
                desc,
                is_live,
                dds_file,
                art_leaf,
            )
        )
        eff_summary = " | ".join(f"{k}: {', '.join(v)}" for k, v in slot_effects.items())
        bonded_summary = " | ".join(
            f"Bonded {k}: {', '.join(v)}" for k, v in bonded_effects.items()
        )
        limit_label = (
            "Ancient Augment (limitId=AncientAugment, Limit: 1 Ancient across all gear)"
            if is_ancient_augment
            else (f"limitId={limit_id}" if limit_id else f"limit={limit_val}" if limit_val else "")
        )
        formerly_label = f", formerly {renamed_from}" if renamed_from else ""
        fts_rows.append(
            (
                "augment",
                aid,
                name,
                aug_type,
                f"{name} ({aug_type}, req_lvl={req_lvl}"
                f"{(', ' + limit_label) if limit_label else ''}{formerly_label}): "
                f"{eff_summary} {bonded_summary}",
            )
        )
    return aug_rows, fts_rows


def build_mod_tier_rows(
    modsview: dict[str, Any],
    mods_raw: dict[str, Any],
    overrides: dict[str, Any],
) -> tuple[list[tuple], dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    defaults = overrides["defaults"]
    mod_overrides = overrides.get("mod_weight_overrides") or {}
    mod_tier_rows: list[tuple] = []
    essence_forced_by_currency: dict[str, dict[str, str]] = {}
    alloy_forced_by_currency: dict[str, dict[str, str]] = {}

    for slug, cdata in modsview["classes"].items():
        has_measured = bool(cdata.get("has_measured_normal_weights"))
        pools = cdata.get("pools") or {}

        for pool_name, rows in pools.items():
            if pool_name in ("socketable", "bonded"):
                continue

            grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
            for idx, r in enumerate(rows):
                mid = r.get("mod_id") or f"{slug}_{pool_name}_{idx}"
                rmod = mods_raw.get(mid) or {}
                side = gen_type_id_to_side(
                    int(r.get("gen_type_id") or 0), rmod.get("generation_type"), pool_name
                )
                raw_fams = r.get("families") or rmod.get("groups") or [rmod.get("type") or mid]
                fam_list = (
                    [str(x) for x in raw_fams if x]
                    if isinstance(raw_fams, list)
                    else [str(raw_fams)]
                )
                primary_family = fam_list[0] if fam_list else mid
                mod_type = str(rmod.get("type") or primary_family or mid)
                ladder_key = (
                    f"{mod_type}:{r.get('name')}"
                    if pool_name in ("essence", "perfect_essence", "liquid")
                    else mod_type
                )
                r_enriched = {
                    **r,
                    "_mid": mid,
                    "_rmod": rmod,
                    "_side": side,
                    "_mod_type": mod_type,
                    "_family": primary_family,
                    "_families": fam_list,
                }
                grouped.setdefault((side, ladder_key), []).append(r_enriched)

            for (side, _ladder_key), fam_rows in grouped.items():
                fam_rows.sort(
                    key=lambda x: (
                        int(x.get("level") or x["_rmod"].get("required_level") or 0),
                        x["_mid"],
                    )
                )
                total_tiers = len(fam_rows)
                for zero_idx, r in enumerate(fam_rows):
                    mid = r["_mid"]
                    rmod = r["_rmod"]
                    mod_type = r["_mod_type"]
                    fam = r["_family"]
                    fam_list = r["_families"]
                    internal_rank_asc = zero_idx + 1
                    display_tier = total_tiers - zero_idx
                    req_lvl = int(r.get("level") or rmod.get("required_level") or 1)
                    dc = r.get("drop_chance")

                    override_entry = mod_overrides.get(f"{slug}:{mid}") or mod_overrides.get(
                        f"*:{mid}"
                    )
                    if override_entry:
                        weight = int(override_entry["weight"])
                        confidence = override_entry.get("confidence", "manual_override")
                    elif pool_name in ("essence", "perfect_essence", "liquid"):
                        weight = 0
                        confidence = "deterministic"
                    elif pool_name == "desecrated":
                        weight = int(defaults["desecrated_unomen_weight"])
                        confidence = "empirical_desecrated"
                    elif pool_name in ("corrupted", "corruption_upgrade", "destruction"):
                        weight = (
                            int(dc)
                            if (dc and dc > 1)
                            else int(defaults["corrupted_implicit_weight"])
                        )
                        confidence = "equal_unmeasured"
                    elif pool_name == "normal":
                        if has_measured:
                            weight = max(0, int(dc or 0))
                            confidence = "verified_community"
                        else:
                            weight = int(defaults["unmeasured_normal_pool_weight"])
                            confidence = "equal_unmeasured"
                    else:
                        weight = max(0, int(dc or 0))
                        confidence = "unknown"

                    cname = (
                        r.get("name")
                        if pool_name in ("essence", "perfect_essence", "liquid")
                        else None
                    )
                    affix_name = rmod.get("name") or ("" if cname else (r.get("name") or ""))
                    is_alloy = 1 if r.get("is_alloy") else 0
                    removes_mod = (
                        1
                        if (r.get("removes_mod") or pool_name in ("perfect_essence", "liquid"))
                        else 0
                    )

                    if cname and pool_name in ("essence", "perfect_essence"):
                        if is_alloy:
                            alloy_forced_by_currency.setdefault(cname, {})[slug] = mid
                        else:
                            essence_forced_by_currency.setdefault(cname, {})[slug] = mid

                    adds_tags = rmod.get("adds_tags") or []
                    spawn_weights = rmod.get("spawn_weights") or []
                    mod_tags = rmod.get("implicit_tags") or r.get("tags") or []
                    stats_list = rmod.get("stats") or []
                    stat_text = r.get("stat_text") or clean_ggg_markup(rmod.get("text") or "")

                    row_id = f"{slug}:{pool_name}:{mid}:{zero_idx}"
                    mod_tier_rows.append(
                        (
                            row_id,
                            slug,
                            pool_name,
                            mid,
                            mod_type,
                            fam,
                            json.dumps(fam_list, ensure_ascii=False),
                            side,
                            affix_name,
                            internal_rank_asc,
                            display_tier,
                            req_lvl,
                            weight,
                            confidence,
                            r.get("boss_tag"),
                            cname,
                            is_alloy,
                            removes_mod,
                            json.dumps(adds_tags, ensure_ascii=False),
                            json.dumps(spawn_weights, ensure_ascii=False),
                            json.dumps(mod_tags, ensure_ascii=False),
                            json.dumps(stats_list, ensure_ascii=False),
                            stat_text,
                        )
                    )

    return mod_tier_rows, essence_forced_by_currency, alloy_forced_by_currency


@dataclass(frozen=True)
class _OmenText:
    name: str
    category: str
    applies_to_rarities: str
    description: str

    @property
    def lever_id(self) -> str:
        return re.sub(r"[^a-z0-9]+", "_", self.name.lower()).strip("_")


def build_crafting_lever_rows(
    base_items_raw: dict[str, Any],
    live_names: set[str],
    blacklist_names: set[str],
    removed_set: set[str],
    essence_forced_by_currency: dict[str, dict[str, str]],
    alloy_forced_by_currency: dict[str, dict[str, str]],
    pob_essences: dict[str, dict[str, Any]],
) -> tuple[list[tuple], list[tuple[str, str, str, str, str]]]:
    lever_rows: list[tuple] = []
    fts_rows: list[tuple[str, str, str, str, str]] = []
    seen_lever_names: set[str] = set()
    effective_removed = set(removed_set) | set(PATCH_1_0_REMOVED_LEVERS)

    for bid, bval in sorted(base_items_raw.items()):
        if bval.get("release_state") == "unreleased":
            continue
        name = (bval.get("name") or "").strip()
        if (
            _is_placeholder_name(name)
            or name in blacklist_names
            or name in seen_lever_names
        ):
            continue
        iclass = bval.get("item_class") or ""
        if iclass not in ("StackableCurrency", "Omen"):
            continue
        btags = {str(t).strip().lower() for t in (bval.get("tags") or ()) if str(t).strip()}
        is_repoe_alloy = (
            bval.get("release_state") == "released"
            and ("alloy" in btags or "CurrencyVerisiumAlloy" in bid)
        )
        is_live_trade = name in live_names or is_repoe_alloy
        if not is_live_trade and name not in effective_removed:
            continue

        desc = clean_ggg_markup((bval.get("properties") or {}).get("description") or "")
        is_active = 0 if name in effective_removed else 1
        max_ilvl = None
        min_floor = None
        side_con = None
        boss_con = None
        target_classes: list[str] = []
        forced_mods: dict[str, str] = {}
        applies_to = "rare"
        cat = "currency"

        if name in ORB_FLOORS:
            cat, applies_to, min_floor = ORB_FLOORS[name]
        elif iclass == "Omen" or name.startswith("Omen of"):
            cat = "omen"
            applies_to = "active_inventory_modifier"
            omen_rule = parse_omen_rule(
                _OmenText(name=name, category=cat, applies_to_rarities=applies_to, description=desc)
            )
            if omen_rule is not None:
                side_con = omen_rule.side.value if omen_rule.side else None
                boss_con = omen_rule.boss
                target_classes = list(omen_rule.item_classes)
        elif "Jawbone" in name or "Rib" in name or "Collarbone" in name:
            cat = "bone"
            applies_to = "rare->desecrated_rare"
            if "Jawbone" in name:
                target_classes = ["Weapon", "Quiver"]
            elif "Rib" in name:
                target_classes = [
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
                ]
            elif "Collarbone" in name:
                target_classes = ["Amulet", "Ring", "Belt"]
            if name.startswith("Gnawed"):
                max_ilvl = 64
                min_floor = 1
            elif name.startswith(("Preserved", "Altered")):
                min_floor = 1
            elif name.startswith("Ancient"):
                min_floor = 40
        elif "Alloy" in name:
            cat = "alloy"
            applies_to = "rare->remove_1_add_1_forced"
            forced_mods = alloy_forced_by_currency.get(name) or {}
        elif "Essence" in name:
            forced_mods = (
                essence_forced_by_currency.get(name)
                or (pob_essences.get(name) or {}).get("forced_mods")
                or {}
            )
            corrupted_ess = (
                "Delirium",
                "Horror",
                "Hysteria",
                "Insanity",
                "the Breach",
                "the Abyss",
            )
            if name.startswith("Perfect Essence") or any(x in name for x in corrupted_ess):
                cat = "perfect_or_corrupted_essence"
                applies_to = "rare->remove_1_add_1_forced"
            else:
                cat = "essence"
                applies_to = "magic->rare_add_1_forced"
        elif "Catalyst" in name:
            cat = "catalyst"
            applies_to = "jewel" if name.startswith("Refined ") else "ring|amulet"
        elif "Liquid " in name:
            cat = "liquid_emotion"
            applies_to = (
                "rare_timelost_jewel|amulet"
                if name.startswith("Ancient ")
                else "rare_basic_jewel|amulet|waystone"
            )
        elif "Infuser" in name or "Orb of Sacrifice" in name:
            cat = "incursion_finisher"
            applies_to = "equipment|tablet|jewel"
        elif any(w in name for w in ("Whetstone", "Scrap", "Etcher", "Bauble", "Prism")):
            cat = "quality_currency"
            applies_to = "normal|magic|rare|unique"
        elif any(x in name for x in ("Shard", "Splinter", "Fragment", "Key", "Simulacrum")):
            continue

        if not target_classes:
            currency_rule = parse_currency_text(cat, applies_to, desc)
            if currency_rule is not None:
                target_classes = list(currency_rule.item_classes)

        lever_id = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
        seen_lever_names.add(name)
        lever_rows.append(
            (
                lever_id,
                name,
                bid,
                cat,
                is_active,
                applies_to,
                json.dumps(target_classes, ensure_ascii=False),
                max_ilvl,
                min_floor,
                side_con,
                boss_con,
                json.dumps(forced_mods, ensure_ascii=False),
                desc,
            )
        )
        status_str = "ACTIVE" if is_active else "REMOVED/LEGACY"
        fts_rows.append(
            (
                "crafting_lever",
                lever_id,
                name,
                cat,
                f"{name} [{status_str}] ({cat}, applies={applies_to}, "
                f"floor={min_floor}, max_ilvl={max_ilvl}): {desc}",
            )
        )

    if "Omen of Recombination" not in seen_lever_names:
        lever_rows.append(
            (
                "omen_of_recombination",
                "Omen of Recombination",
                None,
                "omen",
                0,
                "legacy_recombinator",
                "[]",
                None,
                None,
                None,
                None,
                "{}",
                "Legacy Recombinator omen; Recombinators were phased out in Patch 0.5.",
            )
        )

    return lever_rows, fts_rows


def build_remnant_recipe_rows(remnants_path: Path) -> list[tuple]:
    rows: list[tuple] = []
    if not remnants_path.exists():
        return rows
    rem_data = json.loads(remnants_path.read_text(encoding="utf-8"))
    recipes_map = rem_data.get("recipes") or {}
    rewards_raw = rem_data.get("rewards")
    rewards_list = rewards_raw if isinstance(rewards_raw, list) else []
    for rkey, seq in sorted(recipes_map.items()):
        parts = rkey.split("|")
        glyph_name = parts[0]
        min_cnt = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
        total_slots = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else None
        items_meta = [
            {
                "idx": idx,
                "id": rewards_list[idx].get("id"),
                "reward": rewards_list[idx].get("refReward"),
                "count": rewards_list[idx].get("count", 1),
                "cat": rewards_list[idx].get("cat"),
                "gem_level": rewards_list[idx].get("gemLevel", 0),
            }
            for idx in (seq or [])
            if isinstance(idx, int) and 0 <= idx < len(rewards_list)
        ]
        slot_prefix = f"{total_slots}Slot" if total_slots is not None else ""
        top_meta = [
            m for m in items_meta if slot_prefix and str(m.get("id") or "").startswith(slot_prefix)
        ] or items_meta[:1]
        reward_labels: list[str] = []
        for m in top_meta:
            rname = str(m.get("reward") or "").strip()
            if not rname:
                continue
            cnt = int(m.get("count") or 1)
            glvl = int(m.get("gem_level") or 0)
            lbl = f"{cnt}x {rname}" if cnt > 1 else rname
            if glvl > 0:
                lbl = f"{lbl} (Lv.{glvl})"
            if lbl not in reward_labels:
                reward_labels.append(lbl)
        output_reward = " / ".join(reward_labels) if reward_labels else glyph_name
        payload = json.dumps(
            {
                "runeshape": glyph_name,
                "min_glyph_count": min_cnt,
                "total_slots": total_slots,
                "rune_sequence_ids": seq,
                "items_meta": items_meta,
            },
            ensure_ascii=False,
        )
        rows.append((f"remnant:{rkey}", payload, output_reward, "kalguuran_remnant_recipe"))
    return rows


def load_zh_localization_rows(
    zh_loc_path: Path,
) -> tuple[
    list[tuple[str, str, str]],
    list[tuple[str, str, str, str]],
    dict[str, set[str]],
    list[tuple[str, str]],
]:
    zh_name_rows: list[tuple[str, str, str]] = []
    entity_alias_rows: list[tuple[str, str, str, str]] = []
    zh_by_en_lower: dict[str, set[str]] = {}
    zh_mod_rows: list[tuple[str, str]] = []
    if not zh_loc_path.is_file():
        return zh_name_rows, entity_alias_rows, zh_by_en_lower, zh_mod_rows
    with gzip.open(zh_loc_path, "rt", encoding="utf-8") as gz:
        zh_loc = json.loads(gz.read())
    for cat, mapping in sorted((zh_loc.get("build_names") or {}).items()):
        for en_nm, zh_nm in sorted(mapping.items()):
            zh_name_rows.append((str(cat), str(en_nm), str(zh_nm)))
            zh_by_en_lower.setdefault(str(en_nm).lower(), set()).add(str(zh_nm))
    for row in zh_loc.get("entity_aliases") or []:
        if len(row) == 4:
            c_s, e_s, l_s, z_s = str(row[0]), str(row[1]), str(row[2]), str(row[3])
            entity_alias_rows.append((c_s, e_s, l_s, z_s))
            zh_by_en_lower.setdefault(e_s.lower(), set()).add(z_s)
    if not entity_alias_rows:
        entity_alias_rows = [(c, e, "zh-CN", z) for c, e, z in zh_name_rows]
    for zh_tpl, en_tpl in sorted((zh_loc.get("item_modifiers") or {}).items()):
        zh_mod_rows.append((str(zh_tpl), str(en_tpl)))
    return zh_name_rows, entity_alias_rows, zh_by_en_lower, zh_mod_rows


def load_ee2_localized_aliases(
    ee2_data_dir: Path,
) -> tuple[
    list[tuple[str, str, str]],
    list[tuple[str, str, str, str]],
    dict[str, set[str]],
]:
    """Extract ZH entity aliases from optional localized EE2 `items.ndjson` files (if present)."""
    ns_to_cat = {"GEM": "skill", "UNIQUE": "unique", "ITEM": "base_item"}
    zh_name_rows: list[tuple[str, str, str]] = []
    entity_alias_rows: list[tuple[str, str, str, str]] = []
    zh_by_en_lower: dict[str, set[str]] = {}
    seen_build: set[tuple[str, str]] = set()
    seen_alias: set[tuple[str, str, str, str]] = set()

    def _record(cat: str, en_name: str, locale: str, zh_name: str) -> None:
        en_clean = en_name.strip()
        zh_clean = zh_name.strip()
        if not en_clean or not zh_clean or not _CJK_RE.search(zh_clean):
            return
        akey = (cat, en_clean, locale, zh_clean)
        if akey not in seen_alias:
            seen_alias.add(akey)
            entity_alias_rows.append(akey)
        zh_by_en_lower.setdefault(en_clean.lower(), set()).add(zh_clean)
        bkey = (cat, en_clean)
        if locale == "zh-CN" and bkey not in seen_build:
            seen_build.add(bkey)
            zh_name_rows.append((cat, en_clean, zh_clean))

    locale_sources = (
        ("zh-CN", ee2_data_dir / "zh-CN" / "items.ndjson"),
        ("zh-CN", ee2_data_dir / "cmn-Hans" / "items.ndjson"),
        ("zh-TW", ee2_data_dir / "cmn-Hant" / "items.ndjson"),
        ("zh-TW", ee2_data_dir / "zh-TW" / "items.ndjson"),
    )
    for locale, path in locale_sources:
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            obj = json.loads(line)
            cat = ns_to_cat.get(str(obj.get("namespace") or "").upper())
            if not cat:
                continue
            en_name = str(obj.get("refName") or "").strip()
            zh_name = str(obj.get("name") or "").strip()
            if en_name and zh_name and en_name != zh_name:
                _record(cat, en_name, locale, zh_name)

    en_path = ee2_data_dir / "en" / "items.ndjson"
    if en_path.is_file():
        for line in en_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            obj = json.loads(line)
            cat = ns_to_cat.get(str(obj.get("namespace") or "").upper())
            if not cat:
                continue
            en_name = str(obj.get("refName") or obj.get("name") or "").strip()
            for field, locale in (
                ("zh_cn", "zh-CN"),
                ("zh_name", "zh-CN"),
                ("zh_tw", "zh-TW"),
            ):
                val = str(obj.get(field) or "").strip()
                if en_name and val:
                    _record(cat, en_name, locale, val)

    return zh_name_rows, entity_alias_rows, zh_by_en_lower


def build_supplemental_unique_rows(
    existing_unique_rows: Sequence[tuple],
    ee2_data_dir: Path,
    base_items_raw: Mapping[str, Any],
    mods_raw: Mapping[str, Any],
    live_names: set[str],
    *,
    repoe_uniques_raw: Mapping[str, Any] | list[Any] | None = None,
    ee2_unique_icons: Mapping[str, tuple[str | None, str | None]] | None = None,
) -> list[tuple]:
    """Synthesize live Unique rows from RePoE2 `uniques.min.json` and EE2 `items.ndjson`
    for any 1.0 Unique absent from `0.5.5` PoB2 `Data/Uniques/`."""
    existing_names_lower = {str(r[1]).strip().lower() for r in existing_unique_rows}
    seen_ids = {str(r[0]) for r in existing_unique_rows}
    icon_map = ee2_unique_icons or {}

    base_items_by_name: dict[str, Mapping[str, Any]] = {}
    for bval in base_items_raw.values():
        if not isinstance(bval, Mapping):
            continue
        bname = str(bval.get("name") or "").strip()
        if bname and bname.lower() not in base_items_by_name:
            base_items_by_name[bname.lower()] = bval

    def _clean_mod_lines(raw_mods: Any) -> list[str]:
        if not isinstance(raw_mods, (list, tuple)):
            return []
        out: list[str] = []
        for item in raw_mods:
            if isinstance(item, Mapping):
                txt = str(item.get("text") or item.get("stat_text") or item.get("id") or "")
            else:
                s = str(item).strip()
                rmod = mods_raw.get(s) if isinstance(mods_raw, Mapping) else None
                txt = str(rmod.get("text") or s) if isinstance(rmod, Mapping) else s
            cleaned = clean_ggg_markup(txt)
            if cleaned:
                out.append(cleaned)
        return out

    supplemented: list[tuple] = []

    # 1. Optional RePoE2 `uniques.min.json` (carries richer implicits/explicits when present)
    repoe_entries: list[Mapping[str, Any]] = []
    if isinstance(repoe_uniques_raw, Mapping):
        repoe_entries = [
            v for _k, v in sorted(repoe_uniques_raw.items()) if isinstance(v, Mapping)
        ]
    elif isinstance(repoe_uniques_raw, list):
        repoe_entries = [v for v in repoe_uniques_raw if isinstance(v, Mapping)]

    for entry in repoe_entries:
        if entry.get("release_state") == "unreleased":
            continue
        name = str(entry.get("name") or "").strip()
        if _is_placeholder_name(name) or name.lower() in existing_names_lower:
            continue
        is_live = 1 if (name in live_names or entry.get("release_state") == "released") else 0
        if not is_live:
            continue

        raw_base = entry.get("base_type") or entry.get("base_item_name") or entry.get("base_item")
        if isinstance(raw_base, Mapping):
            base_type = str(raw_base.get("name") or raw_base.get("display_name") or "").strip()
        else:
            base_type = str(raw_base or "").strip()
        if base_type in base_items_raw and isinstance(base_items_raw[base_type], Mapping):
            base_type = str(base_items_raw[base_type].get("name") or base_type).strip()
        if not base_type:
            base_type = "Unknown Base"

        binfo = base_items_by_name.get(base_type.lower()) or {}
        tags = list(entry.get("tags") or ())
        slot_category = str(entry.get("slot_category") or "").strip().lower() or (
            _infer_unique_slot_category(base_type, base_items_by_name, tags=tags)
        )
        req_lvl_raw = (
            entry.get("required_level")
            or entry.get("req_level")
            or entry.get("drop_level")
            or binfo.get("drop_level")
        )
        req_level = int(req_lvl_raw) if isinstance(req_lvl_raw, int) and req_lvl_raw > 0 else None

        implicits = _clean_mod_lines(entry.get("implicits") or entry.get("implicit_mods"))
        if not implicits and binfo.get("implicits"):
            implicits = _clean_mod_lines(binfo.get("implicits"))
        explicits = _clean_mod_lines(
            entry.get("explicits")
            or entry.get("explicit_mods")
            or entry.get("mods")
            or entry.get("stats")
        )

        dds_file, art_leaf = normalize_repoe_dds(
            (entry.get("visual_identity") or {}).get("dds_file")
            if isinstance(entry.get("visual_identity"), Mapping)
            else None
        )
        if not dds_file and not art_leaf and entry.get("icon"):
            dds_file, art_leaf = extract_icon_dds_and_leaf(str(entry["icon"]))
        if not dds_file and not art_leaf:
            dds_file, art_leaf = icon_map.get(name, (None, None))
        if not dds_file and not art_leaf:
            dds_file, art_leaf = normalize_repoe_dds(
                (binfo.get("visual_identity") or {}).get("dds_file")
                if isinstance(binfo.get("visual_identity"), Mapping)
                else None
            )

        drop_source = str(entry.get("drop_source") or entry.get("source") or "").strip() or None
        if drop_source is None and entry.get("league"):
            drop_source = f"League: {str(entry['league']).strip()}"

        uid = f"{slot_category}:{name}:{base_type}"
        if uid in seen_ids:
            continue
        seen_ids.add(uid)
        existing_names_lower.add(name.lower())
        supplemented.append(
            (
                uid,
                name,
                base_type,
                slot_category,
                req_level,
                json.dumps(implicits, ensure_ascii=False),
                json.dumps(explicits, ensure_ascii=False),
                1,
                dds_file,
                art_leaf,
                drop_source,
                0,
            )
        )

    # 2. EE2 `en/items.ndjson` live `namespace == "UNIQUE"` entries missing from PoB2 & RePoE2
    ee2_items_path = ee2_data_dir / "en" / "items.ndjson"
    if ee2_items_path.is_file():
        ee2_groups: dict[str, list[dict[str, Any]]] = {}
        for line in ee2_items_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            obj = json.loads(line)
            if str(obj.get("namespace") or "").upper() != "UNIQUE":
                continue
            uname = str(obj.get("refName") or obj.get("name") or "").strip()
            if _is_placeholder_name(uname):
                continue
            ee2_groups.setdefault(uname.lower(), []).append(obj)

        for uname_low, entries in sorted(ee2_groups.items()):
            if uname_low in existing_names_lower:
                continue

            def _ee2_unique_rank(o: Mapping[str, Any]) -> tuple[int, int, str]:
                base_s = str((o.get("unique") or {}).get("base") or "").strip()
                tset = {str(t).lower() for t in (o.get("tags") or ())}
                is_runeforged = (
                    "runeforged" in tset
                    or base_s.startswith(("Runemastered ", "Runeforged "))
                )
                has_icon = bool(o.get("icon") and "%NOT_FOUND%" not in str(o.get("icon")))
                return (0 if is_runeforged else 1, 1 if has_icon else 0, base_s)

            entries.sort(key=_ee2_unique_rank, reverse=True)
            best = entries[0]
            name = str(best.get("refName") or best.get("name") or "").strip()
            base_type = str((best.get("unique") or {}).get("base") or "").strip() or "Unknown Base"
            tags = [str(t) for t in (best.get("tags") or ())]
            slot_category = _infer_unique_slot_category(base_type, base_items_by_name, tags=tags)

            binfo = base_items_by_name.get(base_type.lower()) or {}
            raw_dl = binfo.get("drop_level")
            req_level = int(raw_dl) if isinstance(raw_dl, int) and raw_dl > 0 else None
            implicits = _clean_mod_lines(binfo.get("implicits"))

            dds_file, art_leaf = extract_icon_dds_and_leaf(best.get("icon"))
            if not dds_file and not art_leaf:
                dds_file, art_leaf = icon_map.get(name, (None, None))
            if not dds_file and not art_leaf:
                dds_file, art_leaf = normalize_repoe_dds(
                    (binfo.get("visual_identity") or {}).get("dds_file")
                    if isinstance(binfo.get("visual_identity"), Mapping)
                    else None
                )

            uid = f"{slot_category}:{name}:{base_type}"
            if uid in seen_ids:
                continue
            seen_ids.add(uid)
            existing_names_lower.add(uname_low)
            supplemented.append(
                (
                    uid,
                    name,
                    base_type,
                    slot_category,
                    req_level,
                    json.dumps(implicits, ensure_ascii=False),
                    "[]",
                    1,
                    dds_file,
                    art_leaf,
                    None,
                    0,
                )
            )

    return supplemented


def build_patch_1_0_delta_rows(
    deltas_path: Path,
) -> tuple[
    list[tuple],
    list[tuple[str, str, str, str, str]],
    dict[str, set[str]],
]:
    """Load `data/patch_1_0_deltas.json` (when present) into SQLite + FTS5 + CJK alias maps."""
    delta_rows: list[tuple] = []
    fts_rows: list[tuple[str, str, str, str, str]] = []
    cjk_aliases_by_id: dict[str, set[str]] = {}

    if not deltas_path.is_file():
        return delta_rows, fts_rows, cjk_aliases_by_id

    payload = json.loads(deltas_path.read_text(encoding="utf-8"))
    default_source_url = str(
        payload.get("source_url") or "https://pathofexile2.com/community/post/683"
    ).strip()
    entries = payload.get("entries") or []
    seen_ids: set[str] = set()

    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        did = str(entry.get("id") or "").strip()
        entity_type = str(entry.get("entity_type") or "").strip()
        name = str(entry.get("name") or "").strip()
        change_type = str(entry.get("change_type") or "").strip()
        summary = str(entry.get("summary") or "").strip()
        if not did or not entity_type or not name or did in seen_ids:
            continue
        seen_ids.add(did)

        raw_aliases = entry.get("aliases") or []
        aliases = (
            [str(a).strip() for a in raw_aliases if str(a).strip()]
            if isinstance(raw_aliases, (list, tuple))
            else ([str(raw_aliases).strip()] if str(raw_aliases).strip() else [])
        )
        renamed_from_raw = entry.get("renamed_from")
        renamed_from = str(renamed_from_raw).strip() if renamed_from_raw else None

        raw_details = entry.get("details") or []
        details = (
            [str(d).strip() for d in raw_details if str(d).strip()]
            if isinstance(raw_details, (list, tuple))
            else ([str(raw_details).strip()] if str(raw_details).strip() else [])
        )
        pob2_status = str(entry.get("pob2_0_5_status") or "stale_in_0_5").strip()
        source_section = str(entry.get("source_section") or "").strip()
        source_url = str(entry.get("source_url") or default_source_url).strip()

        delta_rows.append(
            (
                did,
                entity_type,
                name,
                json.dumps(aliases, ensure_ascii=False),
                change_type,
                renamed_from,
                summary,
                json.dumps(details, ensure_ascii=False),
                pob2_status,
                source_section,
                source_url,
                entry.get("patch", payload["patch"]),
            )
        )

        body_parts = [
            name,
            " ".join(aliases),
            renamed_from or "",
            f"[{change_type}]" if change_type else "",
            summary,
            " ".join(details),
            f"({source_section})" if source_section else "",
        ]
        fts_body = re.sub(r"\s+", " ", " ".join(p for p in body_parts if p)).strip()
        fts_rows.append(("patch_delta", did, name, entity_type, fts_body))

        cjk_hits = {a for a in aliases if _CJK_RE.search(a)}
        if _CJK_RE.search(name):
            cjk_hits.add(name)
        if cjk_hits:
            cjk_aliases_by_id[did] = cjk_hits

    return delta_rows, fts_rows, cjk_aliases_by_id
