# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Mobalytics & Maxroll PoE2 build guide / planner URL importers -> valid PoB2 XML."""

from __future__ import annotations

import base64
import json
import re
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Literal
from urllib.parse import parse_qs, urlparse
from xml.sax.saxutils import escape as xml_escape
from xml.sax.saxutils import quoteattr as xml_quoteattr

import httpx

from poe2brain.http import BrowserVerificationRequired, Poe2HttpClient
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.tree import try_load_passive_tree
from poe2brain.ninja.xml_inspector import decode_pob2_code_to_xml, is_non_primary_skill

GuideSourceKind = Literal["mobalytics_guide", "maxroll_planner", "passive_tree_url"]

MOBALYTICS_BUILD_URL_RE = re.compile(
    r"^https?://(?:www\.)?mobalytics\.gg/poe-2/(?:profile/[^/?#]+/)?builds/([^/?#]+)(?:/[^?#]*)?$",
    re.IGNORECASE,
)
MAXROLL_PLANNER_URL_RE = re.compile(
    r"^https?://(?:www\.)?maxroll\.gg/poe2/planner/([A-Za-z0-9_-]+)/?$",
    re.IGNORECASE,
)
MAXROLL_GUIDE_URL_RE = re.compile(
    r"^https?://(?:www\.)?maxroll\.gg/poe2/build-guides/([^/?#]+)/?$",
    re.IGNORECASE,
)
PASSIVE_TREE_URL_RE = re.compile(
    r"^https?://(?:www\.)?(?:pathofexile2?\.com|poe2db\.tw)/"
    r"(?:[a-z]{2}(?:-[a-z]{2})?/|poe2/)?"
    r"(?:fullscreen-)?passive-skill-tree/(?:[^/?#]+/)*([A-Za-z0-9_=-]{8,})/?$",
    re.IGNORECASE,
)

MAXROLL_PLANNER_PROFILE_API = "https://planners.maxroll.gg/profiles/poe2"

_NEXT_DATA_RE = re.compile(
    r'<script\b[^>]*\bid=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)
_APOLLO_STATE_RE = re.compile(
    r"window\.__APOLLO_STATE__\s*=\s*(\{.*?\})\s*;?\s*</script>",
    re.IGNORECASE | re.DOTALL,
)
_EMBEDDED_POB_URL_RE = re.compile(
    r"https?://(?:www\.)?(?:"
    r"pobb\.in/(?:u/[^/\s\"'<>]+/)?[A-Za-z0-9_-]+"
    r"|poe2db\.tw/(?:[a-z]{2}(?:-[a-z]{2})?/)?pob/[A-Za-z0-9_-]+"
    r"|maxroll\.gg/poe2/(?:api/)?pob/[A-Za-z0-9_-]+"
    r"|poe2?\.ninja/(?:poe2/)?pob/(?:raw/)?[A-Za-z0-9_-]+"
    r")",
    re.IGNORECASE,
)
_EMBEDDED_MAXROLL_PLANNER_RE = re.compile(
    r"https?://(?:(www|backend)\.)?maxroll\.gg/poe2/planner/([A-Za-z0-9_-]+)"
    r"(?:#([A-Za-z0-9_=-]+))?",
    re.IGNORECASE,
)
_DATA_POE2_PROFILE_RE = re.compile(
    r'data-poe2-profile\s*=\s*["\']([A-Za-z0-9_-]{4,32})["\']',
    re.IGNORECASE,
)
_DATA_PLANNER_ID_RE = re.compile(
    r'(?:data-planner-id|["\']plannerId["\'])\s*[:=]\s*["\']([A-Za-z0-9_-]{4,32})["\']',
    re.IGNORECASE,
)
_MAXROLL_RESERVED_PLANNER_IDS: frozenset[str] = frozenset(
    {
        "community-builds",
        "maxroll-builds",
        "build-guides",
        "planner",
        "poe2",
        "pob",
        "true",
        "false",
        "null",
        "none",
        "undefined",
    }
)
_MOD_RANGE_RE = re.compile(r"\((-?\d+(?:\.\d+)?)\s*-\s*(-?\d+(?:\.\d+)?)\)")
_CAMEL_BOUNDARY_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_RAW_POB_CODE_RE = re.compile(r"\be[NJA][A-Za-z0-9_-]{40,}\b")
_GATED_MARKERS: tuple[str, ...] = (
    "/cdn-cgi/challenge-platform",
    "just a moment...",
    "attention required! | cloudflare",
    "verify you are human",
    "enable javascript and cookies to continue",
)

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
_MAXROLL_V2_SLOT_MAP: dict[str, str] = {
    "weapon": "Weapon 1",
    "offhand": "Weapon 2",
    "weapon2": "Weapon 1 Swap",
    "offhand2": "Weapon 2 Swap",
    "helm": "Helmet",
    "bodyarmour": "Body Armour",
    "gloves": "Gloves",
    "boots": "Boots",
    "amulet": "Amulet",
    "ring": "Ring 1",
    "ring2": "Ring 2",
    "belt": "Belt",
    "flask1": "Flask 1",
    "flask2": "Flask 2",
    "charm1": "Charm 1",
    "charm2": "Charm 2",
    "charm3": "Charm 3",
    "charm4": "Charm 4",
    "charm5": "Charm 5",
    "charm6": "Charm 6",
}

_SLOT_NAME_MAP: dict[str, str] = {
    "weapon": "Weapon 1",
    "weapon1": "Weapon 1",
    "mainhand": "Weapon 1",
    "primaryweapon": "Weapon 1",
    "offhand": "Weapon 2",
    "weapon2": "Weapon 2",
    "secondaryweapon": "Weapon 2",
    "weaponswap1": "Weapon 1 Swap",
    "weapon1swap": "Weapon 1 Swap",
    "mainhandswap": "Weapon 1 Swap",
    "weaponswap2": "Weapon 2 Swap",
    "weapon2swap": "Weapon 2 Swap",
    "offhandswap": "Weapon 2 Swap",
    "helm": "Helmet",
    "helmet": "Helmet",
    "head": "Helmet",
    "body": "Body Armour",
    "bodyarmour": "Body Armour",
    "bodyarmor": "Body Armour",
    "chest": "Body Armour",
    "gloves": "Gloves",
    "hands": "Gloves",
    "boots": "Boots",
    "feet": "Boots",
    "amulet": "Amulet",
    "neck": "Amulet",
    "ring": "Ring 1",
    "ring1": "Ring 1",
    "leftring": "Ring 1",
    "ringleft": "Ring 1",
    "ring2": "Ring 2",
    "rightring": "Ring 2",
    "ringright": "Ring 2",
    "belt": "Belt",
    "waist": "Belt",
    "flask1": "Flask 1",
    "lifeflask": "Flask 1",
    "flask2": "Flask 2",
    "manaflask": "Flask 2",
    "charm1": "Charm 1",
    "charm2": "Charm 2",
    "charm3": "Charm 3",
    "charm4": "Charm 4",
    "charm5": "Charm 5",
    "charm6": "Charm 6",
}


class GuideImportError(ValueError):
    """Structured error raised when a third-party PoE2 guide/planner URL cannot be imported."""

    def __init__(
        self,
        message: str,
        *,
        site: str,
        url: str,
        reason: str,
        hint: str = "",
    ) -> None:
        self.site = site
        self.url = url
        self.reason = reason
        self.hint = hint
        full_msg = f"[{site}:{reason}] {message}"
        if hint:
            full_msg = f"{full_msg} Hint: {hint}"
        super().__init__(full_msg)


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
    notes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class GuideImportResult:
    source_kind: GuideSourceKind
    resolved_url: str
    pob_xml: str
    pob_code: str
    build_name: str
    notes: list[str] = field(default_factory=list)


def _norm_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.strip().lower())


def encode_pob2_xml_to_code(xml_text: str) -> str:
    """Encode `<PathOfBuilding2>` XML into a URL-safe base64 zlib share code."""
    return base64.urlsafe_b64encode(
        zlib.compress(xml_text.encode("utf-8"), level=9)
    ).decode("ascii")


def match_guide_url(
    url: str,
) -> (
    tuple[
        Literal["mobalytics_guide", "maxroll_planner", "maxroll_guide", "passive_tree_url"],
        str,
        str | None,
    ]
    | None
):
    """Return `(kind, slug_or_id, variant_hint)` for guide/planner or passive-tree share URLs."""
    raw = url.strip()
    if "://" not in raw:
        return None
    parsed = urlparse(raw)
    clean_no_qs = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
    variant_hint: str | None = parsed.fragment.strip() or None
    if not variant_hint and parsed.query:
        qs = parse_qs(parsed.query)
        for key in ("variant", "step", "profile", "tab"):
            vals = qs.get(key)
            if vals and vals[0].strip():
                variant_hint = vals[0].strip()
                break

    m_moba = MOBALYTICS_BUILD_URL_RE.match(clean_no_qs)
    if m_moba:
        return ("mobalytics_guide", m_moba.group(1), variant_hint)
    m_plan = MAXROLL_PLANNER_URL_RE.match(clean_no_qs)
    if m_plan:
        return ("maxroll_planner", m_plan.group(1), variant_hint)
    m_guide = MAXROLL_GUIDE_URL_RE.match(clean_no_qs)
    if m_guide:
        return ("maxroll_guide", m_guide.group(1), variant_hint)
    m_tree = PASSIVE_TREE_URL_RE.match(clean_no_qs)
    if m_tree:
        return ("passive_tree_url", m_tree.group(1), variant_hint)
    return None


def is_passive_tree_share_url(url: str) -> bool:
    """Return True for GGG (`pathofexile*.com`) or `poe2db.tw` passive-skill-tree share URLs."""
    matched = match_guide_url(url)
    return matched is not None and matched[0] == "passive_tree_url"


def decode_passive_tree_url(
    url: str,
    *,
    tree: Any = None,
) -> GuideImportResult:
    """Decode a GGG or PoE2DB passive-skill-tree share URL offline into PoB2 XML + code.

    Matches PoB2 `PassiveSpec:DecodeURL` binary framing (big-endian v0-v6 header:
    uint32 version, uint8 class integerId, uint8 ascendancy bits, uint8 node count +
    uint16 node IDs, optional cluster nodes, optional mastery effects).
    """
    matched = match_guide_url(url)
    if matched is None or matched[0] != "passive_tree_url":
        raise GuideImportError(
            f"Not a supported passive-skill-tree URL: {url!r}",
            site="passive_tree",
            url=url,
            reason="unsupported_url",
            hint=(
                "Expected https://www.pathofexile.com/passive-skill-tree/<token> "
                "or https://poe2db.tw/us/passive-skill-tree/<token>."
            ),
        )
    token = matched[1]
    padded = token + ("=" * ((4 - len(token) % 4) % 4))
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise GuideImportError(
            "Invalid base64 payload in passive-skill-tree URL.",
            site="passive_tree",
            url=url,
            reason="invalid_tree_url",
        ) from exc

    if len(raw) < 6:
        raise GuideImportError(
            f"Passive tree link payload too short ({len(raw)} bytes).",
            site="passive_tree",
            url=url,
            reason="invalid_tree_url",
        )

    ver = int.from_bytes(raw[0:4], "big")
    if ver > 6:
        raise GuideImportError(
            f"Unsupported passive tree URL format version ({ver}).",
            site="passive_tree",
            url=url,
            reason="invalid_tree_url",
        )

    class_id = raw[4]
    ascendancy_bits = raw[5] if ver >= 4 else 0
    ascend_id = ascendancy_bits & 0x03
    secondary_ascend_id = (ascendancy_bits & 0x0C) >> 2

    node_ids: list[int] = []
    mastery_selections: dict[int, int] = {}
    if ver >= 5:
        if len(raw) < 7:
            raise GuideImportError(
                "Truncated passive tree URL (missing node count byte).",
                site="passive_tree",
                url=url,
                reason="invalid_tree_url",
            )
        node_count = raw[6]
        nodes_end = 7 + (node_count * 2)
        if nodes_end > len(raw):
            raise GuideImportError(
                f"Truncated passive tree URL (expected {node_count} nodes, got {len(raw)} bytes).",
                site="passive_tree",
                url=url,
                reason="invalid_tree_url",
            )
        for offset in range(7, nodes_end, 2):
            node_ids.append(int.from_bytes(raw[offset : offset + 2], "big"))
        pos = nodes_end
        if pos < len(raw):
            cluster_count = raw[pos]
            cluster_end = pos + 1 + (cluster_count * 2)
            if cluster_end <= len(raw):
                for offset in range(pos + 1, cluster_end, 2):
                    node_ids.append(int.from_bytes(raw[offset : offset + 2], "big") + 65536)
                pos = cluster_end
        if ver >= 6 and pos < len(raw):
            mastery_count = raw[pos]
            mastery_end = pos + 1 + (mastery_count * 4)
            if mastery_end <= len(raw):
                for offset in range(pos + 1, mastery_end, 4):
                    effect_id = int.from_bytes(raw[offset : offset + 2], "big")
                    mastery_node_id = int.from_bytes(raw[offset + 2 : offset + 4], "big")
                    mastery_selections[mastery_node_id] = effect_id
                pos = mastery_end
    else:
        start = 7 if ver >= 4 else 6
        end = start + ((len(raw) - start) // 2) * 2
        for offset in range(start, end, 2):
            node_ids.append(int.from_bytes(raw[offset : offset + 2], "big"))

    loaded_tree = tree if tree is not None else try_load_passive_tree()
    class_name = "Witch"
    ascendancy_name: str | None = None
    matched_via_full_bits = False
    if loaded_tree is not None and loaded_tree.classes:
        matched_cls = next(
            (ci for ci in loaded_tree.classes.values() if int(ci.class_id) == class_id),
            None,
        )
        if matched_cls is None:
            raise GuideImportError(
                f"Unknown class ID ({class_id}) in passive-skill-tree URL.",
                site="passive_tree",
                url=url,
                reason="invalid_tree_url",
            )
        class_name = matched_cls.name
        if ascend_id > 0:
            for ai in loaded_tree.ascendancies.values():
                if ai.class_name == class_name and int(ai.ascendancy_id) == ascend_id:
                    ascendancy_name = ai.name
                    break
        elif ascendancy_bits > 0:
            # PoE2 4th ascendancy (e.g. Witch [4] Abyssal Lich) sets bit 2 (value 4).
            for ai in loaded_tree.ascendancies.values():
                if ai.class_name == class_name and int(ai.ascendancy_id) == ascendancy_bits:
                    ascendancy_name = ai.name
                    matched_via_full_bits = True
                    break
    else:
        fallback_by_int_id = {
            1: "Witch",
            2: "Ranger",
            3: "Duelist",
            4: "Shadow",
            6: "Warrior",
            7: "Sorceress",
            8: "Huntress",
            9: "Mercenary",
            10: "Monk",
            11: "Druid",
        }
        if class_id not in fallback_by_int_id:
            raise GuideImportError(
                f"Unknown class ID ({class_id}) in passive-skill-tree URL.",
                site="passive_tree",
                url=url,
                reason="invalid_tree_url",
            )
        class_name = fallback_by_int_id[class_id]

    dedup_nodes = list(dict.fromkeys(node_ids))
    build_name = f"{ascendancy_name or class_name} Passive Tree ({len(dedup_nodes)} nodes)"
    spec = GuideBuildSpec(
        title=build_name,
        class_name=class_name,
        ascendancy_name=ascendancy_name,
        level=90,
        passive_node_ids=dedup_nodes,
    )
    xml_txt = synthesize_pob2_xml(spec)
    pob_code = encode_pob2_xml_to_code(xml_txt)
    notes = [
        f"Decoded passive-skill-tree URL offline (format v{ver}, {class_name}"
        + (f" / {ascendancy_name}" if ascendancy_name else "")
        + f", {len(dedup_nodes)} passive node(s))."
    ]
    if secondary_ascend_id > 0 and not matched_via_full_bits:
        notes.append(f"Secondary ascendancy bitfield present (id={secondary_ascend_id}).")
    if mastery_selections:
        notes.append(f"Parsed {len(mastery_selections)} mastery/variant selection pair(s).")
    return GuideImportResult(
        source_kind="passive_tree_url",
        resolved_url=url,
        pob_xml=xml_txt,
        pob_code=pob_code,
        build_name=build_name,
        notes=notes,
    )


def is_supported_guide_url(url: str) -> bool:
    return match_guide_url(url) is not None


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


@lru_cache(maxsize=1)
def _load_gem_id_lookup() -> dict[str, tuple[str, str, str]]:
    """Return `{metadata_id_lower: (canonical_name, canonical_gem_id, gem_kind)}`."""
    out: dict[str, tuple[str, str, str]] = {}
    try:
        with GamedataDB() as db:
            rows = db.query_all("SELECT id, name, gem_kind, alias_ids_json FROM gems")
    except (OSError, ValueError):
        return out
    for row in rows:
        name = str(row["name"] or "").strip()
        gid = str(row["id"] or "").strip()
        if not name or not gid:
            continue
        kind = str(row["gem_kind"] or "active").strip().lower()
        entry = (name, gid, kind)
        out[gid.lower()] = entry
        raw_aliases = row["alias_ids_json"]
        if isinstance(raw_aliases, str) and raw_aliases.startswith("["):
            try:
                aliases = json.loads(raw_aliases)
            except json.JSONDecodeError:
                aliases = []
            for alias in aliases:
                if isinstance(alias, str) and alias.strip():
                    out.setdefault(alias.strip().lower(), entry)
    return out


@lru_cache(maxsize=1)
def _load_base_item_lookup() -> dict[str, tuple[str, list[str]]]:
    """Return `{metadata_id_lower: (base_name, implicits)}` from bundled SQLite gamedata."""
    out: dict[str, tuple[str, list[str]]] = {}
    try:
        with GamedataDB() as db:
            rows = db.query_all("SELECT id, name, implicits_json FROM base_items")
    except (OSError, ValueError):
        return out
    for row in rows:
        bid = str(row["id"] or "").strip()
        name = str(row["name"] or "").strip()
        if not bid or not name:
            continue
        implicits: list[str] = []
        raw_imp = row["implicits_json"]
        if isinstance(raw_imp, str) and raw_imp.startswith("["):
            try:
                parsed = json.loads(raw_imp)
                if isinstance(parsed, list):
                    implicits = [str(x).strip() for x in parsed if str(x).strip()]
            except json.JSONDecodeError:
                pass
        out[bid.lower()] = (name, implicits)
    return out


@lru_cache(maxsize=1)
def _load_augment_lookup() -> dict[str, str]:
    """Return `{metadata_id_lower: augment_name}` from bundled SQLite gamedata."""
    out: dict[str, str] = {}
    try:
        with GamedataDB() as db:
            rows = db.query_all("SELECT id, name FROM augments")
    except (OSError, ValueError):
        return out
    for row in rows:
        aid = str(row["id"] or "").strip()
        name = str(row["name"] or "").strip()
        if aid and name:
            out[aid.lower()] = name
    return out


@lru_cache(maxsize=1)
def _load_mod_tier_lookup() -> dict[str, tuple[str, list[dict[str, Any]]]]:
    """Return `{mod_id: (stat_text, stats_list)}` from bundled SQLite gamedata."""
    out: dict[str, tuple[str, list[dict[str, Any]]]] = {}
    try:
        with GamedataDB() as db:
            rows = db.query_all(
                "SELECT DISTINCT mod_id, stat_text, stats_json FROM mod_tiers "
                "WHERE mod_id IS NOT NULL AND stat_text IS NOT NULL"
            )
    except (OSError, ValueError):
        return out
    for row in rows:
        mid = str(row["mod_id"] or "").strip()
        stxt = str(row["stat_text"] or "").strip()
        if not mid or not stxt or mid in out:
            continue
        stats_list: list[dict[str, Any]] = []
        raw_stats = row["stats_json"]
        if isinstance(raw_stats, str) and raw_stats.startswith("["):
            try:
                parsed = json.loads(raw_stats)
                if isinstance(parsed, list):
                    stats_list = [s for s in parsed if isinstance(s, dict)]
            except json.JSONDecodeError:
                pass
        out[mid] = (stxt, stats_list)
    return out


@lru_cache(maxsize=1)
def _load_unique_lookup() -> dict[str, tuple[str, list[str], list[str]]]:
    """Return `{unique_name_lower: (base_type, implicits, explicits)}` from SQLite gamedata."""
    out: dict[str, tuple[str, list[str], list[str]]] = {}
    try:
        with GamedataDB() as db:
            rows = db.query_all(
                "SELECT name, base_type, implicits_json, explicits_json FROM uniques "
                "WHERE is_live_poe2 = 1"
            )
    except (OSError, ValueError):
        return out
    for row in rows:
        name = str(row["name"] or "").strip()
        if not name:
            continue
        base = str(row["base_type"] or "").strip()
        imps: list[str] = []
        exps: list[str] = []
        for raw_col, target in ((row["implicits_json"], imps), (row["explicits_json"], exps)):
            if isinstance(raw_col, str) and raw_col.startswith("["):
                try:
                    parsed = json.loads(raw_col)
                    if isinstance(parsed, list):
                        target.extend(str(x).strip() for x in parsed if str(x).strip())
                except json.JSONDecodeError:
                    pass
        out.setdefault(name.lower(), (base, imps, exps))
    return out


def _resolve_class_and_ascendancy(
    raw_class: str | None,
    raw_ascendancy: str | None,
) -> tuple[str, str | None, int, int, str, str, str | None]:
    """Resolve class, ascendancy, tree IDs, internal IDs, and tree version."""
    tree = try_load_passive_tree()
    cls_norm = _norm_key(raw_class or "")
    asc_norm = _norm_key(raw_ascendancy or "")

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
        resolved_cls = (raw_class or "").strip() or "Ranger"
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


def synthesize_pob2_xml(spec: GuideBuildSpec) -> str:
    """Synthesize a valid `<PathOfBuilding2>` XML document from a normalized `GuideBuildSpec`."""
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

            attrs = [
                f"nameSpec={xml_quoteattr(g_name)}",
                f'level="{max(1, min(40, int(gem.level or 20)))}"',
                f'quality="{max(0, min(30, int(gem.quality or 0)))}"',
                f'enabled="{"true" if gem.enabled else "false"}"',
            ]
            if gid:
                attrs.append(f"gemId={xml_quoteattr(gid)}")
            elif is_sup:
                attrs.append(f"skillId={xml_quoteattr('Support' + _norm_key(g_name).title())}")
            gem_rows.append(f"        <Gem {' '.join(attrs)}/>")

        if not gem_rows:
            continue

        primary_active = active_names[0] if active_names else ""
        is_primary = bool(primary_active and not is_non_primary_skill(primary_active))
        score = (100 if grp.is_main else 0) + (50 if is_primary else 0) + support_count * 10
        if score > best_group_score:
            best_group_score = score
            best_group_idx = len(skill_groups_xml) + 1

        sk_attrs = [
            f'enabled="{"true" if grp.enabled else "false"}"',
            'mainActiveSkill="1"',
            'mainActiveSkillCalcs="1"',
        ]
        if grp.label:
            sk_attrs.append(f"label={xml_quoteattr(grp.label)}")
        if grp.slot:
            sk_attrs.append(f"slot={xml_quoteattr(_normalize_slot_name(grp.slot))}")
        skill_groups_xml.append(
            f"      <Skill {' '.join(sk_attrs)}>\n" + "\n".join(gem_rows) + "\n      </Skill>"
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

    raw_unique_nodes = list(dict.fromkeys(int(n) for n in spec.passive_node_ids if int(n) > 0))
    raw_ws1_nodes = list(dict.fromkeys(int(n) for n in spec.weapon_set1_node_ids if int(n) > 0))
    raw_ws2_nodes = list(dict.fromkeys(int(n) for n in spec.weapon_set2_node_ids if int(n) > 0))
    raw_ws3_nodes = list(dict.fromkeys(int(n) for n in spec.weapon_set3_node_ids if int(n) > 0))
    if tree is not None and tree.nodes:
        unique_nodes = [n for n in raw_unique_nodes if n in tree.nodes]
        ws1_nodes = [n for n in raw_ws1_nodes if n in tree.nodes]
        ws2_nodes = [n for n in raw_ws2_nodes if n in tree.nodes]
        ws3_nodes = [n for n in raw_ws3_nodes if n in tree.nodes]
        dropped_n = len(raw_unique_nodes) - len(unique_nodes)
        if dropped_n > 0:
            unmodeled_1_0.append(f"unknown_passive_nodes:{dropped_n}")
    else:
        unique_nodes = raw_unique_nodes
        ws1_nodes = raw_ws1_nodes
        ws2_nodes = raw_ws2_nodes
        ws3_nodes = raw_ws3_nodes
    nodes_attr = ",".join(str(n) for n in unique_nodes)
    ws1_attr = ",".join(str(n) for n in ws1_nodes)
    ws2_attr = ",".join(str(n) for n in ws2_nodes)
    ws3_attr = ",".join(str(n) for n in ws3_nodes)
    variant_overrides = {
        int(nid): int(eid)
        for nid, eid in (spec.variant_overrides or {}).items()
        if int(nid) > 0 and int(eid) > 0
    }

    xml_lines: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<PathOfBuilding2>",
        f'  <Build level="{level}" targetVersion="0_1" '
        f"className={xml_quoteattr(cls_name)} "
        f"ascendClassName={xml_quoteattr(asc_attr)} "
        f"characterName={xml_quoteattr(spec.title or asc_name or cls_name)} "
        f'mainSocketGroup="{best_group_idx}" characterLevelAutoMode="false"/>',
        '  <Config activeConfigSet="1">',
        '    <ConfigSet id="1"/>',
        "  </Config>",
        '  <Items activeItemSet="1" useSecondWeaponSet="false">',
    ]
    for iid, raw_txt in item_records:
        xml_lines.append(f'    <Item id="{iid}">\n{xml_escape(raw_txt)}\n    </Item>')
    xml_lines.append('    <ItemSet id="1" useSecondWeaponSet="false">')
    for s_nm, iid in slot_bindings:
        xml_lines.append(f'      <Slot name={xml_quoteattr(s_nm)} itemId="{iid}"/>')
    xml_lines.append("    </ItemSet>")
    xml_lines.append("  </Items>")
    xml_lines.append('  <Skills activeSkillSet="1">')
    xml_lines.append('    <SkillSet id="1">')
    xml_lines.extend(skill_groups_xml)
    xml_lines.append("    </SkillSet>")
    xml_lines.append("  </Skills>")
    xml_lines.append('  <Tree activeSpec="1">')
    ver_attr = f"treeVersion={xml_quoteattr(tree_ver)} " if tree_ver else ""
    ws3_spec_attr = f' weaponSet3Nodes="{ws3_attr}"' if ws3_nodes else ""
    xml_lines.append(
        f'    <Spec {ver_attr}classId="{cls_id}" ascendClassId="{asc_id}" '
        f"classInternalId={xml_quoteattr(cls_internal)} "
        f"ascendancyInternalId={xml_quoteattr(asc_internal)} "
        f'nodes="{nodes_attr}" weaponSet1Nodes="{ws1_attr}" weaponSet2Nodes="{ws2_attr}"'
        f"{ws3_spec_attr}>"
    )
    if ws1_nodes:
        xml_lines.append(f'      <WeaponSet1 nodes="{ws1_attr}"/>')
    if ws2_nodes:
        xml_lines.append(f'      <WeaponSet2 nodes="{ws2_attr}"/>')
    if ws3_nodes:
        xml_lines.append(f'      <WeaponSet3 nodes="{ws3_attr}"/>')
    if variant_overrides:
        xml_lines.append("      <Overrides>")
        for nid, eid in sorted(variant_overrides.items()):
            xml_lines.append(f'        <VariantOverride nodeId="{nid}" effectId="{eid}"/>')
        xml_lines.append("      </Overrides>")
    xml_lines.append("    </Spec>")
    xml_lines.append("  </Tree>")
    dedup_unmodeled = list(dict.fromkeys(unmodeled_1_0))
    dedup_renamed = list(dict.fromkeys(renamed_gems_1_0))
    if dedup_unmodeled or dedup_renamed:
        meta_attrs: list[str] = []
        if dedup_unmodeled:
            meta_attrs.append(f"unmodeled10Elements={xml_quoteattr('|'.join(dedup_unmodeled))}")
        if dedup_renamed:
            meta_attrs.append(f"renamedGems10={xml_quoteattr('|'.join(dedup_renamed))}")
        xml_lines.append(f"  <Poe2Brain {' '.join(meta_attrs)}/>")
    xml_lines.append("</PathOfBuilding2>")
    return "\n".join(xml_lines)


def _looks_gated_html(text: str) -> bool:
    low = text[:8000].lower()
    return any(marker in low for marker in _GATED_MARKERS)


def _find_embedded_pob2_code(text_or_obj: Any) -> str | None:
    """Scan a string or nested JSON object for a decodable `<PathOfBuilding2>` share code."""
    candidates: list[str] = []

    def _walk(obj: Any, depth: int = 0) -> None:
        if depth > 12 or len(candidates) >= 8:
            return
        if isinstance(obj, str):
            s = obj.strip()
            if s.startswith(("eN", "eJ", "eA")) and len(s) >= 40 and " " not in s[:60]:
                candidates.append(s)
            elif len(s) >= 40 and ("eN" in s or "eJ" in s):
                for m in _RAW_POB_CODE_RE.finditer(s):
                    candidates.append(m.group(0))
                    if len(candidates) >= 8:
                        return
        elif isinstance(obj, Mapping):
            for k, v in obj.items():
                k_low = str(k).lower()
                if any(tok in k_low for tok in ("pob", "import", "export", "code", "share")):
                    _walk(v, depth + 1)
                elif isinstance(v, (Mapping, list)):
                    _walk(v, depth + 1)
        elif isinstance(obj, list):
            for item in obj[:80]:
                _walk(item, depth + 1)

    _walk(text_or_obj)
    for cand in candidates:
        try:
            xml_txt = decode_pob2_code_to_xml(cand)
        except ValueError:
            continue
        if "<PathOfBuilding2" in xml_txt[:500]:
            return cand
    return None


def _find_embedded_pob_urls(text: str) -> list[str]:
    return list(dict.fromkeys(m.group(0) for m in _EMBEDDED_POB_URL_RE.finditer(text)))


def _deref_apollo(obj: Any, apollo_cache: Mapping[str, Any], *, depth: int = 0) -> Any:
    """Resolve Apollo `__ref` pointers cleanly with cycle/depth guards."""
    if depth > 10:
        return obj
    if isinstance(obj, Mapping):
        if "__ref" in obj and isinstance(obj["__ref"], str) and obj["__ref"] in apollo_cache:
            return _deref_apollo(apollo_cache[obj["__ref"]], apollo_cache, depth=depth + 1)
        return {k: _deref_apollo(v, apollo_cache, depth=depth + 1) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_deref_apollo(item, apollo_cache, depth=depth + 1) for item in obj]
    return obj


def _extract_int_nodes(raw: Any) -> list[int]:
    if raw is None:
        return []
    if isinstance(raw, str):
        return [int(tok) for tok in re.findall(r"\d+", raw) if int(tok) > 0]
    if isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        out: list[int] = []
        for item in raw:
            if isinstance(item, int) and item > 0:
                out.append(item)
            elif isinstance(item, str) and item.strip().isdigit():
                val = int(item.strip())
                if val > 0:
                    out.append(val)
            elif isinstance(item, Mapping):
                for key in ("id", "nodeId", "hash", "skill"):
                    val = item.get(key)
                    if isinstance(val, int) and val > 0:
                        out.append(val)
                        break
                    if isinstance(val, str) and val.strip().isdigit():
                        iv = int(val.strip())
                        if iv > 0:
                            out.append(iv)
                            break
        return out
    if isinstance(raw, Mapping):
        for key in ("allocated", "allocatedNodes", "nodes", "nodeIds", "hashes", "passives"):
            if key in raw:
                found = _extract_int_nodes(raw[key])
                if found:
                    return found
        # Mapping of nodeId -> bool/int
        dict_nodes = [
            int(k)
            for k, v in raw.items()
            if str(k).isdigit() and int(str(k)) > 0 and bool(v)
        ]
        if dict_nodes:
            return dict_nodes
    return []


def _extract_skill_groups(raw: Any) -> list[GuideSkillGroup]:
    if not raw:
        return []
    groups_in: list[Any]
    if isinstance(raw, Mapping):
        for key in ("skillGroups", "groups", "gemGroups", "skills", "socketGroups"):
            if isinstance(raw.get(key), list):
                groups_in = list(raw[key])
                break
        else:
            groups_in = list(raw.values())
    elif isinstance(raw, list):
        groups_in = raw
    else:
        return []

    out: list[GuideSkillGroup] = []
    for entry in groups_in:
        if not isinstance(entry, Mapping):
            continue
        gems: list[GuideGemSpec] = []
        label = str(entry.get("label") or entry.get("name") or entry.get("title") or "").strip()
        slot = str(entry.get("slot") or "").strip() or None
        is_main = bool(entry.get("isMain") or entry.get("isMainSkill") or entry.get("main"))

        def _parse_gem(g_obj: Any, *, force_support: bool = False) -> GuideGemSpec | None:
            if isinstance(g_obj, str):
                nm = g_obj.strip()
                return GuideGemSpec(name=nm, is_support=force_support) if nm else None
            if not isinstance(g_obj, Mapping):
                return None
            nm = str(
                g_obj.get("name")
                or g_obj.get("nameSpec")
                or g_obj.get("gemName")
                or g_obj.get("title")
                or (g_obj.get("gem") or {}).get("name")
                or ""
            ).strip()
            if not nm:
                return None
            is_sup = (
                force_support
                or bool(g_obj.get("isSupport"))
                or str(g_obj.get("type") or g_obj.get("kind") or "").lower() == "support"
            )
            lvl = int(g_obj.get("level") or 20)
            qual = int(g_obj.get("quality") or 0)
            enabled = bool(g_obj.get("enabled", True))
            return GuideGemSpec(
                name=nm, is_support=is_sup, level=lvl, quality=qual, enabled=enabled
            )

        # Case 1: Active skill + supports list on the group object
        active_field = (
            entry.get("activeSkill")
            or entry.get("skill")
            or entry.get("mainGem")
            or entry.get("activeGem")
        )
        if active_field:
            parsed_act = _parse_gem(active_field, force_support=False)
            if parsed_act:
                gems.append(parsed_act)
        elif label and any(
            k in entry for k in ("supports", "supportGems", "linkedGems", "linkedSupports")
        ):
            gems.append(
                GuideGemSpec(
                    name=label,
                    is_support=False,
                    level=int(entry.get("level") or 20),
                    quality=int(entry.get("quality") or 0),
                )
            )

        for sup_key in ("supports", "supportGems", "linkedGems", "linkedSupports"):
            raw_sups = entry.get(sup_key)
            if isinstance(raw_sups, list):
                for s_obj in raw_sups:
                    ps = _parse_gem(s_obj, force_support=True)
                    if ps:
                        gems.append(ps)

        # Case 2: Unified `gems` list
        if not gems and isinstance(entry.get("gems"), list):
            for g_obj in entry["gems"]:
                pg = _parse_gem(g_obj, force_support=False)
                if pg:
                    gems.append(pg)

        if gems:
            out.append(
                GuideSkillGroup(
                    gems=gems,
                    label=label,
                    slot=slot,
                    enabled=bool(entry.get("enabled", True)),
                    is_main=is_main,
                )
            )
    return out


def _as_str_list(raw: Any) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, str):
        return [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if isinstance(raw, list):
        out: list[str] = []
        for entry in raw:
            if isinstance(entry, str) and entry.strip():
                out.append(entry.strip())
            elif isinstance(entry, Mapping):
                txt = str(
                    entry.get("text")
                    or entry.get("description")
                    or entry.get("mod")
                    or entry.get("name")
                    or ""
                ).strip()
                if txt:
                    out.append(txt)
        return out
    return []


def _extract_items(raw: Any) -> list[GuideItemSpec]:
    if not raw:
        return []
    pairs: list[tuple[str, Mapping[str, Any]]] = []
    if isinstance(raw, Mapping):
        for container_key in ("items", "slots", "equipment", "gear"):
            if container_key in raw and isinstance(raw[container_key], (Mapping, list)):
                return _extract_items(raw[container_key])
        for slot_key, val in raw.items():
            if isinstance(val, Mapping):
                pairs.append((str(val.get("slot") or slot_key), val))
    elif isinstance(raw, list):
        for idx, entry in enumerate(raw, start=1):
            if isinstance(entry, Mapping):
                slot_nm = str(
                    entry.get("slot")
                    or entry.get("slotName")
                    or entry.get("inventoryId")
                    or f"Ring {idx}"
                )
                pairs.append((slot_nm, entry))

    items: list[GuideItemSpec] = []
    for slot_nm, obj in pairs:
        raw_txt = str(obj.get("pobText") or obj.get("raw") or obj.get("itemText") or "").strip()
        name = str(obj.get("name") or obj.get("title") or obj.get("uniqueName") or "").strip()
        base = str(
            obj.get("baseType")
            or obj.get("base")
            or obj.get("baseName")
            or obj.get("typeLine")
            or ""
        ).strip()
        if not raw_txt and not name and not base:
            continue
        rarity = str(obj.get("rarity") or "").strip().upper()
        if not rarity:
            if obj.get("isUnique") or obj.get("uniqueName"):
                rarity = "UNIQUE"
            else:
                rarity = "RARE"
        ilvl = int(obj.get("itemLevel") or obj.get("ilvl") or 82)
        qual = int(obj.get("quality") or 0)
        implicits = _as_str_list(obj.get("implicitMods") or obj.get("implicits"))
        explicits = _as_str_list(
            obj.get("explicitMods") or obj.get("explicits") or obj.get("mods") or obj.get("stats")
        )
        enchants = _as_str_list(obj.get("enchantMods") or obj.get("enchants"))
        runes = _as_str_list(obj.get("runes") or obj.get("sockets"))
        anoint = str(obj.get("anoint") or obj.get("instillation") or "").strip() or None
        items.append(
            GuideItemSpec(
                slot=_normalize_slot_name(slot_nm),
                name=name,
                base_type=base,
                rarity=rarity,
                item_level=ilvl,
                quality=qual,
                implicits=implicits,
                explicits=explicits,
                enchants=enchants,
                runes=runes,
                anoint=anoint,
                raw_text=raw_txt or None,
            )
        )
    return items


def _resolve_maxroll_gem_id(raw_id: str) -> tuple[str, bool]:
    """Resolve a Maxroll/PoE2 gem Metadata ID to `(canonical_name, is_support)`."""
    cleaned = raw_id.strip()
    if not cleaned:
        return "", False
    lookup = _load_gem_id_lookup()
    hit = lookup.get(cleaned.lower())
    if hit is not None:
        name, _gid, kind = hit
        return name, ("support" in kind)
    # Fallback: humanize Metadata tail e.g. `Metadata/Items/Gems/SkillGemArc` -> `Arc`
    tail = cleaned.rsplit("/", 1)[-1]
    is_sup = tail.startswith("SupportGem") or tail.endswith("Support")
    for prefix in ("SkillGem", "SupportGem"):
        if tail.startswith(prefix):
            tail = tail[len(prefix) :]
            break
    if tail.endswith("Support") and len(tail) > len("Support"):
        tail = tail[: -len("Support")]
    human = _CAMEL_BOUNDARY_RE.sub(" ", tail).strip()
    return human or cleaned, is_sup


def _format_num(val: float | int) -> str:
    if isinstance(val, int):
        return str(val)
    if float(val).is_integer():
        return str(int(val))
    return f"{val:g}"


def _render_maxroll_mod_lines(
    mod_id: str,
    stat_values: Mapping[str, Any],
    mod_lookup: Mapping[str, tuple[str, list[dict[str, Any]]]],
) -> list[str]:
    """Render rolled mod lines from Maxroll `mods[bucket][mod_id]` using SQLite `mod_tiers`."""
    entry = mod_lookup.get(mod_id)
    if entry is None:
        return []
    stat_text, stats_spec = entry
    ordered_vals: list[float | int] = []
    for st in stats_spec:
        sid = str(st.get("id") or "")
        if sid and sid in stat_values and isinstance(stat_values[sid], (int, float)):
            ordered_vals.append(stat_values[sid])
    if not ordered_vals:
        for v in stat_values.values():
            if isinstance(v, (int, float)):
                ordered_vals.append(v)

    val_idx = 0

    def _replace_range(match: re.Match[str]) -> str:
        nonlocal val_idx
        if val_idx < len(ordered_vals):
            out = _format_num(ordered_vals[val_idx])
            val_idx += 1
            return out
        return match.group(1)

    rendered = _MOD_RANGE_RE.sub(_replace_range, stat_text)
    return [ln.strip() for ln in rendered.splitlines() if ln.strip()]


def _extract_maxroll_v2_skill_groups(
    raw_skills: Mapping[str, Any],
    variant_hint: str | None = None,
) -> list[GuideSkillGroup]:
    """Parse Maxroll PoE2 planner v2 `skills.steps[*].skills` structure."""
    steps = raw_skills.get("steps")
    if not isinstance(steps, list) or not steps:
        return []
    dict_steps = [s for s in steps if isinstance(s, Mapping) and isinstance(s.get("skills"), list)]
    if not dict_steps:
        return []
    chosen = _select_variant(dict_steps, variant_hint) if variant_hint else None
    if chosen is None:
        # Progressions list early acts first and endgame last; prefer the last non-empty step.
        non_empty = [s for s in dict_steps if s.get("skills")]
        chosen = non_empty[-1] if non_empty else dict_steps[-1]

    out: list[GuideSkillGroup] = []
    for grp in chosen.get("skills") or ():
        if not isinstance(grp, Mapping):
            continue
        raw_gems = grp.get("gems")
        if not isinstance(raw_gems, list) or not raw_gems:
            continue
        gems: list[GuideGemSpec] = []
        for g_obj in raw_gems:
            if not isinstance(g_obj, Mapping):
                continue
            gid_or_nm = str(g_obj.get("id") or g_obj.get("name") or "").strip()
            if not gid_or_nm:
                continue
            if gid_or_nm.startswith("Metadata/"):
                g_name, is_sup = _resolve_maxroll_gem_id(gid_or_nm)
            else:
                g_name = gid_or_nm
                is_sup = bool(g_obj.get("isSupport"))
            if not g_name:
                continue
            lvl = int(g_obj.get("level") or 20)
            qual = int(g_obj.get("quality") or 0)
            enabled = bool(g_obj.get("enabled", True))
            gems.append(
                GuideGemSpec(
                    name=g_name,
                    is_support=is_sup,
                    level=lvl,
                    quality=qual,
                    enabled=enabled,
                )
            )
        if gems:
            out.append(
                GuideSkillGroup(
                    gems=gems,
                    label=str(grp.get("name") or grp.get("label") or "").strip(),
                    enabled=bool(grp.get("enabled", True)),
                    is_main=bool(grp.get("isMain") or grp.get("main")),
                )
            )
    return out


def _replay_maxroll_passive_history(
    raw_passives: Mapping[str, Any],
    variant_hint: str | None = None,
) -> tuple[list[int], list[int], list[int]]:
    """Replay Maxroll PoE2 planner v2 `passives.variants[*].history` into node lists."""
    variants = raw_passives.get("variants")
    if not isinstance(variants, list) or not variants:
        return [], [], []
    dict_vars = [v for v in variants if isinstance(v, Mapping)]
    if not dict_vars:
        return [], [], []
    chosen = _select_variant(dict_vars, variant_hint) if variant_hint else None
    if chosen is None:
        non_empty = [v for v in dict_vars if v.get("history")]
        chosen = non_empty[-1] if non_empty else dict_vars[-1]

    history = chosen.get("history")
    if not isinstance(history, list):
        return [], [], []

    main_nodes: dict[int, None] = {}
    ws1_nodes: dict[int, None] = {}
    ws2_nodes: dict[int, None] = {}

    for entry in history:
        if isinstance(entry, int) and entry > 0:
            main_nodes[entry] = None
            continue
        if not isinstance(entry, Mapping):
            continue
        set_num = entry.get("set")
        raw_add = entry.get("add")
        if isinstance(raw_add, list):
            target = (
                ws1_nodes
                if set_num == 1
                else (ws2_nodes if set_num == 2 else main_nodes)
            )
            for nid in raw_add:
                if isinstance(nid, int) and nid > 0:
                    target[nid] = None
        raw_rem = entry.get("remove")
        if isinstance(raw_rem, list):
            for nid in raw_rem:
                if isinstance(nid, int) and nid > 0:
                    main_nodes.pop(nid, None)
                    ws1_nodes.pop(nid, None)
                    ws2_nodes.pop(nid, None)
        single_id = entry.get("id")
        if isinstance(single_id, int) and single_id > 0:
            if set_num == 1:
                ws1_nodes[single_id] = None
                ws2_nodes.pop(single_id, None)
            elif set_num == 2:
                ws2_nodes[single_id] = None
                ws1_nodes.pop(single_id, None)
            else:
                main_nodes[single_id] = None

    return list(main_nodes.keys()), list(ws1_nodes.keys()), list(ws2_nodes.keys())


def _extract_maxroll_v2_items(
    raw_equipment: Mapping[str, Any],
    items_catalog: Mapping[str, Any],
    variant_hint: str | None = None,
) -> list[GuideItemSpec]:
    """Parse Maxroll PoE2 planner v2 `equipment.variants[*].items` via `data.items` catalog."""
    variants = raw_equipment.get("variants")
    if not isinstance(variants, list) or not variants:
        return []
    dict_vars = [
        v for v in variants if isinstance(v, Mapping) and isinstance(v.get("items"), Mapping)
    ]
    if not dict_vars:
        return []
    chosen = _select_variant(dict_vars, variant_hint) if variant_hint else None
    if chosen is None:
        non_empty = [v for v in dict_vars if v.get("items")]
        chosen = non_empty[-1] if non_empty else dict_vars[-1]

    slot_map = chosen.get("items")
    if not isinstance(slot_map, Mapping):
        return []

    base_lookup = _load_base_item_lookup()
    aug_lookup = _load_augment_lookup()
    mod_lookup = _load_mod_tier_lookup()
    unique_lookup = _load_unique_lookup()
    tree = try_load_passive_tree()

    items: list[GuideItemSpec] = []
    for raw_slot, item_ref in slot_map.items():
        if item_ref is None:
            continue
        item_obj = items_catalog.get(str(item_ref))
        if not isinstance(item_obj, Mapping):
            continue
        norm_slot = _MAXROLL_V2_SLOT_MAP.get(_norm_key(str(raw_slot))) or _normalize_slot_name(
            str(raw_slot)
        )
        raw_base = str(item_obj.get("base") or "").strip()
        base_name = ""
        base_implicits: list[str] = []
        if raw_base:
            b_hit = base_lookup.get(raw_base.lower())
            if b_hit is not None:
                base_name, base_implicits = b_hit
            elif not raw_base.startswith("Metadata/"):
                base_name = raw_base

        rarity = str(item_obj.get("rarity") or "rare").strip().upper()
        name = str(item_obj.get("name") or "").strip()
        ilvl = int(item_obj.get("ilvl") or item_obj.get("itemLevel") or 82)
        qual = int(item_obj.get("quality") or 0)

        runes: list[str] = []
        raw_sockets = item_obj.get("sockets")
        if isinstance(raw_sockets, list):
            for sock in raw_sockets:
                if isinstance(sock, str) and sock.strip():
                    aug_nm = aug_lookup.get(sock.strip().lower())
                    if aug_nm:
                        runes.append(aug_nm)

        implicits: list[str] = []
        explicits: list[str] = []
        enchants: list[str] = []
        anoint: str | None = None

        mods_obj = item_obj.get("mods")
        if isinstance(mods_obj, Mapping):
            for bucket, target in (
                ("implicit", implicits),
                ("explicit", explicits),
                ("crafted", explicits),
                ("fractured", explicits),
                ("enchant", enchants),
            ):
                bucket_mods = mods_obj.get(bucket)
                if not isinstance(bucket_mods, Mapping):
                    continue
                for mid, mvals in bucket_mods.items():
                    if not isinstance(mvals, Mapping):
                        continue
                    if "mod_granted_passive_hash" in mvals and tree is not None:
                        p_hash = mvals.get("mod_granted_passive_hash")
                        if isinstance(p_hash, int):
                            node = tree.nodes.get(p_hash)
                            if node is not None and node.name:
                                anoint = node.name
                                continue
                    target.extend(_render_maxroll_mod_lines(str(mid), mvals, mod_lookup))

        # Check stats.enchant for anoint hash if not in mods
        stats_obj = item_obj.get("stats")
        if anoint is None and isinstance(stats_obj, Mapping) and tree is not None:
            enc_stats = stats_obj.get("enchant")
            if isinstance(enc_stats, Mapping):
                p_hash = enc_stats.get("mod_granted_passive_hash")
                if isinstance(p_hash, int):
                    node = tree.nodes.get(p_hash)
                    if node is not None and node.name:
                        anoint = node.name

        if rarity == "UNIQUE" and name:
            u_hit = unique_lookup.get(name.lower())
            if u_hit is not None:
                u_base, u_imps, u_exps = u_hit
                if not base_name and u_base:
                    base_name = u_base
                if not implicits and u_imps:
                    implicits = list(u_imps)
                if not explicits and u_exps:
                    explicits = list(u_exps)

        if not implicits and base_implicits:
            implicits = [_MOD_RANGE_RE.sub(lambda m: m.group(2), imp) for imp in base_implicits]

        if not base_name and not name:
            continue

        items.append(
            GuideItemSpec(
                slot=norm_slot,
                name=name,
                base_type=base_name,
                rarity=rarity,
                item_level=ilvl,
                quality=qual,
                implicits=implicits,
                explicits=explicits,
                enchants=enchants,
                runes=runes,
                anoint=anoint,
            )
        )
    return items


def _select_variant(variants: Sequence[Any], variant_hint: str | None) -> Mapping[str, Any] | None:
    dict_variants = [v for v in variants if isinstance(v, Mapping)]
    if not dict_variants:
        return None
    if variant_hint:
        hint_clean = variant_hint.strip()
        if hint_clean.isdigit():
            idx = int(hint_clean)
            if 1 <= idx <= len(dict_variants):
                return dict_variants[idx - 1]
            if 0 <= idx < len(dict_variants):
                return dict_variants[idx]
        hint_norm = _norm_key(hint_clean)
        for v in dict_variants:
            for key in ("id", "slug", "name", "title", "label"):
                if _norm_key(str(v.get(key) or "")) == hint_norm:
                    return v
    # For Maxroll v2 multi-stage profiles (Campaign / Maps / Endgame / Min-Max), prefer Endgame.
    is_maxroll_v2_profiles = len(dict_variants) > 1 and all(
        isinstance(v.get("skills"), Mapping)
        or isinstance(v.get("passives"), Mapping)
        or isinstance(v.get("equipment"), Mapping)
        for v in dict_variants
    )
    if is_maxroll_v2_profiles:
        for v in dict_variants:
            if "endgame" in str(v.get("name") or "").lower():
                return v
        return dict_variants[-1]
    # Prefer the first variant that carries skills, items, or passive nodes.
    for v in dict_variants:
        if any(
            v.get(k)
            for k in (
                "skills",
                "skillGroups",
                "gemGroups",
                "equipment",
                "gear",
                "items",
                "passiveTree",
                "passives",
                "nodes",
            )
        ):
            return v
    return dict_variants[0]


def _extract_build_spec_from_dict(
    payload: Mapping[str, Any],
    *,
    default_title: str,
    variant_hint: str | None = None,
) -> GuideBuildSpec | None:
    """Normalize a Mobalytics or Maxroll build/planner JSON dict into `GuideBuildSpec`."""
    # Check for nested `data` JSON string (Maxroll planner format).
    root: Mapping[str, Any] = payload
    raw_data = payload.get("data")
    if isinstance(raw_data, str) and raw_data.strip().startswith("{"):
        try:
            parsed_data = json.loads(raw_data)
            if isinstance(parsed_data, Mapping):
                root = {**payload, **parsed_data}
        except json.JSONDecodeError:
            pass
    elif isinstance(raw_data, Mapping):
        root = {**payload, **raw_data}

    # Pick variant/profile if present.
    active_variant: Mapping[str, Any] = root
    for var_key in ("buildVariants", "variants", "profiles", "steps", "builds"):
        raw_vars = root.get(var_key)
        if isinstance(raw_vars, list) and raw_vars:
            picked = _select_variant(raw_vars, variant_hint)
            if picked is not None:
                active_variant = picked
                break

    root_name = str(root.get("name") or root.get("title") or "").strip()
    var_name = str(active_variant.get("name") or active_variant.get("title") or "").strip()
    if root_name and var_name and var_name.lower() != root_name.lower():
        if var_name.lower() in {"variant 1", "default"}:
            title = root_name
        elif isinstance(active_variant.get("skills"), Mapping) or isinstance(
            active_variant.get("passives"), Mapping
        ):
            title = f"{root_name} ({var_name})"
        else:
            title = var_name
    else:
        title = var_name or root_name or default_title

    raw_class = str(
        active_variant.get("className")
        or active_variant.get("class")
        or active_variant.get("characterClass")
        or root.get("className")
        or root.get("class")
        or root.get("characterClass")
        or ""
    ).strip()
    raw_asc = str(
        active_variant.get("ascendancyName")
        or active_variant.get("ascendancy")
        or active_variant.get("subClass")
        or root.get("ascendancyName")
        or root.get("ascendancy")
        or root.get("subClass")
        or ""
    ).strip()
    level = int(active_variant.get("level") or root.get("level") or 90)

    skill_groups: list[GuideSkillGroup] = []
    raw_v2_skills = active_variant.get("skills")
    if isinstance(raw_v2_skills, Mapping) and isinstance(raw_v2_skills.get("steps"), list):
        skill_groups = _extract_maxroll_v2_skill_groups(raw_v2_skills, variant_hint=variant_hint)
    if not skill_groups:
        for sk_key in ("skillGroups", "gemGroups", "skills", "socketGroups"):
            src = active_variant.get(sk_key) or root.get(sk_key)
            if src:
                skill_groups = _extract_skill_groups(src)
                if skill_groups:
                    break

    items: list[GuideItemSpec] = []
    raw_v2_equip = active_variant.get("equipment")
    root_items_catalog = root.get("items")
    if (
        isinstance(raw_v2_equip, Mapping)
        and isinstance(raw_v2_equip.get("variants"), list)
        and isinstance(root_items_catalog, Mapping)
    ):
        items = _extract_maxroll_v2_items(
            raw_v2_equip, root_items_catalog, variant_hint=variant_hint
        )
    if not items:
        for it_key in ("equipment", "gear", "items"):
            src = active_variant.get(it_key) or root.get(it_key)
            if src:
                items = _extract_items(src)
                if items:
                    break

    passive_nodes: list[int] = []
    ws1_nodes: list[int] = []
    ws2_nodes: list[int] = []
    ws3_nodes: list[int] = []
    variant_overrides: dict[int, int] = {}
    raw_v2_passives = active_variant.get("passives")
    if isinstance(raw_v2_passives, Mapping) and isinstance(raw_v2_passives.get("variants"), list):
        passive_nodes, ws1_nodes, ws2_nodes = _replay_maxroll_passive_history(
            raw_v2_passives, variant_hint=variant_hint
        )
    if not passive_nodes:
        for tr_key in ("passiveTree", "passives", "tree", "allocatedNodes", "nodes"):
            src = active_variant.get(tr_key) or root.get(tr_key)
            if src:
                passive_nodes = _extract_int_nodes(src)
                if isinstance(src, Mapping):
                    ws1_nodes = _extract_int_nodes(
                        src.get("weaponSet1") or src.get("weaponSet1Nodes") or src.get("set1")
                    )
                    ws2_nodes = _extract_int_nodes(
                        src.get("weaponSet2") or src.get("weaponSet2Nodes") or src.get("set2")
                    )
                    ws3_nodes = _extract_int_nodes(
                        src.get("weaponSet3") or src.get("weaponSet3Nodes") or src.get("set3")
                    )
                    raw_vo = src.get("variantOverrides") or src.get("variant_overrides")
                    if isinstance(raw_vo, Mapping):
                        for k, v in raw_vo.items():
                            try:
                                variant_overrides[int(k)] = int(v)
                            except (TypeError, ValueError):
                                continue
                if passive_nodes:
                    break

    has_identity = bool(raw_class or raw_asc)
    has_content = bool(skill_groups or items or passive_nodes)
    if not has_identity and not has_content:
        return None

    return GuideBuildSpec(
        title=title or default_title,
        class_name=raw_class,
        ascendancy_name=raw_asc or None,
        level=level,
        skill_groups=skill_groups,
        items=items,
        passive_node_ids=passive_nodes,
        weapon_set1_node_ids=ws1_nodes,
        weapon_set2_node_ids=ws2_nodes,
        weapon_set3_node_ids=ws3_nodes,
        variant_overrides=variant_overrides,
    )


def _find_candidate_build_dicts(root: Any) -> list[Mapping[str, Any]]:
    """Walk Next.js / Apollo JSON trees to collect candidate build/planner objects."""
    found: list[Mapping[str, Any]] = []
    build_keys = {
        "buildVariants",
        "variants",
        "profiles",
        "skillGroups",
        "gemGroups",
        "passiveTree",
        "ascendancy",
        "ascendancyName",
        "equipment",
        "gear",
    }

    def _walk(node: Any, depth: int = 0) -> None:
        if depth > 10 or len(found) >= 12:
            return
        if isinstance(node, Mapping):
            overlap = build_keys.intersection(node.keys())
            if len(overlap) >= 2 or (
                "buildVariants" in node or "profiles" in node or "skillGroups" in node
            ):
                found.append(node)
            for v in node.values():
                if isinstance(v, (Mapping, list)):
                    _walk(v, depth + 1)
        elif isinstance(node, list):
            for item in node[:40]:
                if isinstance(item, (Mapping, list)):
                    _walk(item, depth + 1)

    _walk(root)
    return found


def parse_mobalytics_html_or_json(
    payload_text: str,
    *,
    url: str,
    slug: str = "mobalytics-build",
    variant_hint: str | None = None,
) -> tuple[str, str, str, list[str]]:
    """Parse Mobalytics PoE2 build HTML or JSON into `(pob_xml, pob_code, build_name, notes)`.

    Returns an exact embedded PoB2 code if present, otherwise synthesizes valid `<PathOfBuilding2>`
    XML from embedded `__NEXT_DATA__` / Apollo / GraphQL build JSON.
    """
    trimmed = payload_text.strip()
    if not trimmed:
        raise GuideImportError(
            "Mobalytics returned an empty response body.",
            site="mobalytics",
            url=url,
            reason="empty_response",
            hint="Verify the build URL is public or paste an exported PoB2 share code.",
        )
    if _looks_gated_html(trimmed):
        raise GuideImportError(
            "Mobalytics page is gated behind bot protection or JavaScript verification.",
            site="mobalytics",
            url=url,
            reason="blocked_or_gated",
            hint=(
                "Open the Mobalytics build in your browser, copy its PoB2 share code, "
                "and run `poe2 pob load <code>`."
            ),
        )

    notes: list[str] = []
    json_blobs: list[Mapping[str, Any]] = []

    if trimmed.startswith("{"):
        try:
            parsed = json.loads(trimmed)
            if isinstance(parsed, Mapping):
                json_blobs.append(parsed)
        except json.JSONDecodeError as exc:
            raise GuideImportError(
                f"Malformed Mobalytics JSON payload: {exc}",
                site="mobalytics",
                url=url,
                reason="invalid_json",
            ) from exc
    else:
        m_next = _NEXT_DATA_RE.search(trimmed)
        if m_next:
            try:
                nd = json.loads(m_next.group(1).strip())
                if isinstance(nd, Mapping):
                    json_blobs.append(nd)
            except json.JSONDecodeError:
                pass
        m_apollo = _APOLLO_STATE_RE.search(trimmed)
        if m_apollo:
            try:
                ap = json.loads(m_apollo.group(1).strip())
                if isinstance(ap, Mapping):
                    json_blobs.append(ap)
            except json.JSONDecodeError:
                pass

    # 1. Check for directly embedded valid PoB2 share code (highest fidelity).
    for blob in json_blobs:
        embedded_code = _find_embedded_pob2_code(blob)
        if embedded_code:
            xml_txt = decode_pob2_code_to_xml(embedded_code)
            notes.append("Imported directly from PoB2 share code embedded in Mobalytics guide.")
            return xml_txt, embedded_code, slug.replace("-", " ").title(), notes

    embedded_raw = _find_embedded_pob2_code(trimmed)
    if embedded_raw:
        xml_txt = decode_pob2_code_to_xml(embedded_raw)
        notes.append("Imported directly from PoB2 share code embedded in Mobalytics HTML.")
        return xml_txt, embedded_raw, slug.replace("-", " ").title(), notes

    # 2. Extract structured Next.js / Apollo GraphQL build data and synthesize PoB2 XML.
    default_title = slug.replace("-", " ").title()
    for blob in json_blobs:
        # Resolve Apollo __ref pointers if present under pageProps.apolloState / initialApolloState
        apollo_cache: Mapping[str, Any] | None = None
        props_obj = blob.get("props")
        page_props = props_obj.get("pageProps") if isinstance(props_obj, Mapping) else None
        if isinstance(page_props, Mapping):
            for ap_key in ("apolloState", "initialApolloState", "__APOLLO_STATE__"):
                if isinstance(page_props.get(ap_key), Mapping):
                    apollo_cache = page_props[ap_key]
                    break
        if apollo_cache is None and "ROOT_QUERY" in blob:
            apollo_cache = blob

        resolved_blob = _deref_apollo(blob, apollo_cache) if apollo_cache is not None else blob
        candidates = _find_candidate_build_dicts(resolved_blob)
        if isinstance(resolved_blob, Mapping):
            candidates.insert(0, resolved_blob)

        best_spec: GuideBuildSpec | None = None
        best_richness = -1
        for cand in candidates:
            spec = _extract_build_spec_from_dict(
                cand, default_title=default_title, variant_hint=variant_hint
            )
            if spec is None:
                continue
            richness = (
                len(spec.skill_groups) * 10
                + len(spec.items) * 5
                + min(len(spec.passive_node_ids), 20)
                + (5 if spec.ascendancy_name else 0)
            )
            if richness > best_richness:
                best_richness = richness
                best_spec = spec

        if best_spec is not None:
            xml_txt = synthesize_pob2_xml(best_spec)
            pob_code = encode_pob2_xml_to_code(xml_txt)
            notes.append(
                f"Synthesized PoB2 XML from Mobalytics build data ({best_spec.title}: "
                f"{len(best_spec.skill_groups)} skill group(s), {len(best_spec.items)} item(s), "
                f"{len(best_spec.passive_node_ids)} passive node(s))."
            )
            return xml_txt, pob_code, best_spec.title, notes

    raise GuideImportError(
        "Mobalytics page did not contain an embedded PoB2 share code or "
        "Next.js/Apollo PoE2 build payload.",
        site="mobalytics",
        url=url,
        reason="no_build_data",
        hint=(
            "If the guide loads its planner lazily via client-side GraphQL, "
            "export its PoB2 code from the page and pass it to `poe2 pob load`."
        ),
    )


def parse_maxroll_planner_payload(
    payload: Mapping[str, Any] | str,
    *,
    url: str,
    planner_id: str,
    variant_hint: str | None = None,
) -> tuple[str, str, str, list[str]]:
    """Parse a Maxroll PoE2 planner profile JSON (or HTML page) into valid PoB2 XML + code."""
    notes: list[str] = []
    if isinstance(payload, str):
        trimmed = payload.strip()
        if not trimmed:
            raise GuideImportError(
                "Maxroll planner returned an empty response.",
                site="maxroll",
                url=url,
                reason="empty_response",
            )
        if _looks_gated_html(trimmed):
            raise GuideImportError(
                "Maxroll planner page is gated behind Cloudflare verification.",
                site="maxroll",
                url=url,
                reason="blocked_or_gated",
                hint=(
                    "Open the Maxroll planner in your browser, click Export -> PoB, "
                    "and load the code via `poe2 pob load`."
                ),
            )
        embedded_code = _find_embedded_pob2_code(trimmed)
        if embedded_code:
            xml_txt = decode_pob2_code_to_xml(embedded_code)
            notes.append("Imported from embedded PoB2 share code in Maxroll planner page.")
            return xml_txt, embedded_code, f"Maxroll Planner {planner_id}", notes
        if trimmed.startswith("{"):
            try:
                data_obj = json.loads(trimmed)
            except json.JSONDecodeError as exc:
                raise GuideImportError(
                    f"Malformed Maxroll planner JSON: {exc}",
                    site="maxroll",
                    url=url,
                    reason="invalid_json",
                ) from exc
        else:
            m_next = _NEXT_DATA_RE.search(trimmed)
            if not m_next:
                raise GuideImportError(
                    "Maxroll planner HTML did not expose embedded planner JSON or a PoB2 code.",
                    site="maxroll",
                    url=url,
                    reason="no_build_data",
                    hint=(
                        "Use Maxroll's 'Export to PoB' link (`maxroll.gg/poe2/pob/<id>`) "
                        "or copy the PoB2 share code."
                    ),
                )
            try:
                data_obj = json.loads(m_next.group(1).strip())
            except json.JSONDecodeError as exc:
                raise GuideImportError(
                    f"Malformed Maxroll __NEXT_DATA__ JSON: {exc}",
                    site="maxroll",
                    url=url,
                    reason="invalid_json",
                ) from exc
    else:
        data_obj = payload

    if not isinstance(data_obj, Mapping):
        raise GuideImportError(
            "Unexpected Maxroll planner payload structure (expected JSON object).",
            site="maxroll",
            url=url,
            reason="invalid_structure",
        )

    embedded_code = _find_embedded_pob2_code(data_obj)
    if embedded_code:
        xml_txt = decode_pob2_code_to_xml(embedded_code)
        title = str(
            data_obj.get("name") or data_obj.get("title") or f"Maxroll Planner {planner_id}"
        )
        notes.append("Imported directly from PoB2 code embedded in Maxroll planner profile.")
        return xml_txt, embedded_code, title, notes

    default_title = f"Maxroll Planner {planner_id}"
    candidates = [data_obj, *_find_candidate_build_dicts(data_obj)]
    best_spec: GuideBuildSpec | None = None
    best_richness = -1
    for cand in candidates:
        spec = _extract_build_spec_from_dict(
            cand, default_title=default_title, variant_hint=variant_hint
        )
        if spec is None:
            continue
        richness = (
            len(spec.skill_groups) * 10
            + len(spec.items) * 5
            + min(len(spec.passive_node_ids), 20)
            + (5 if spec.ascendancy_name else 0)
        )
        if richness > best_richness:
            best_richness = richness
            best_spec = spec

    if best_spec is None:
        raise GuideImportError(
            f"Maxroll planner profile {planner_id!r} lacked extractable class, skill, "
            "item, or passive data.",
            site="maxroll",
            url=url,
            reason="no_build_data",
            hint="Verify the planner ID exists or export a PoB2 code directly from Maxroll.",
        )

    xml_txt = synthesize_pob2_xml(best_spec)
    pob_code = encode_pob2_xml_to_code(xml_txt)
    notes.append(
        f"Synthesized PoB2 XML from Maxroll PoE2 planner {planner_id!r} "
        f"({len(best_spec.skill_groups)} skill group(s), {len(best_spec.items)} item(s), "
        f"{len(best_spec.passive_node_ids)} passive node(s))."
    )
    return xml_txt, pob_code, best_spec.title, notes


def _fetch_embedded_pob_share_url(
    share_url: str,
    http_client: Poe2HttpClient,
) -> str | None:
    """Resolve an embedded pobb.in, poe2db, maxroll/pob, or poe.ninja/pob share URL."""
    raw = share_url.strip().rstrip("/")
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    fetch_url = raw
    if host.endswith("pobb.in") and not parsed.path.endswith("/raw"):
        fetch_url = f"{raw}/raw"
    elif host.endswith("poe2db.tw") and not parsed.path.endswith("/raw"):
        fetch_url = f"{raw}/raw"
    elif host.endswith("maxroll.gg") and "/poe2/pob/" in parsed.path.lower():
        paste_id = parsed.path.rstrip("/").split("/")[-1]
        fetch_url = f"https://maxroll.gg/poe2/api/pob/{paste_id}"
    elif "ninja" in host and "/pob/" in parsed.path.lower() and "/raw/" not in parsed.path.lower():
        paste_id = parsed.path.rstrip("/").split("/")[-1]
        fetch_url = f"https://poe.ninja/poe2/pob/raw/{paste_id}"

    try:
        resp = http_client.get_response(
            fetch_url,
            headers={"Accept": "text/plain, */*"},
            browser_url=raw,
        )
        resp.raise_for_status()
        body = resp.text.strip()
        if body:
            xml_txt = decode_pob2_code_to_xml(body)
            if "<PathOfBuilding2" in xml_txt[:500]:
                return body
    except (httpx.HTTPError, BrowserVerificationRequired, ValueError):
        return None
    return None


def _clean_maxroll_fragment_hint(raw_fragment: str | None) -> str | None:
    if not raw_fragment:
        return None
    frag = raw_fragment.strip()
    if not frag:
        return None
    if frag.lower().startswith("planner="):
        frag = frag.split("=", 1)[1].strip()
    if not frag or frag.lower() in {"active", "spirit", "equipment", "skills", "passives"}:
        return None
    return frag


def _extract_maxroll_planner_candidates(guide_html: str) -> list[tuple[str, str | None]]:
    """Extract ordered, non-reserved `(planner_id, variant_hint)` pairs from Maxroll guide HTML."""
    primary: list[tuple[str, str | None]] = []
    secondary: list[tuple[str, str | None]] = []
    seen: set[str] = set()

    def _add(bucket: list[tuple[str, str | None]], raw_id: str, hint: str | None = None) -> None:
        pid = raw_id.strip()
        if len(pid) < 4 or pid.lower() in _MAXROLL_RESERVED_PLANNER_IDS:
            return
        if pid in seen:
            return
        seen.add(pid)
        bucket.append((pid, _clean_maxroll_fragment_hint(hint)))

    for m in _DATA_POE2_PROFILE_RE.finditer(guide_html):
        _add(primary, m.group(1))
    for m in _EMBEDDED_MAXROLL_PLANNER_RE.finditer(guide_html):
        sub, pid, frag = m.group(1), m.group(2), m.group(3)
        if sub and sub.lower() == "backend":
            _add(secondary, pid, frag)
        else:
            _add(primary, pid, frag)
    for m in _DATA_PLANNER_ID_RE.finditer(guide_html):
        _add(primary, m.group(1))

    return primary + secondary


def _import_maxroll_planner_id(
    planner_id: str,
    *,
    variant_hint: str | None,
    http_client: Poe2HttpClient,
) -> GuideImportResult:
    """Fetch a Maxroll PoE2 planner profile via its public API with HTML fallback."""
    profile_api_url = f"{MAXROLL_PLANNER_PROFILE_API}/{planner_id}"
    planner_web_url = f"https://maxroll.gg/poe2/planner/{planner_id}"
    api_error_note: str | None = None

    try:
        api_resp = http_client.get_response(
            profile_api_url,
            headers={"Accept": "application/json, */*"},
            browser_url=planner_web_url,
        )
        if api_resp.status_code == 200 and api_resp.text.strip():
            xml_txt, pob_code, build_name, notes = parse_maxroll_planner_payload(
                api_resp.text,
                url=profile_api_url,
                planner_id=planner_id,
                variant_hint=variant_hint,
            )
            return GuideImportResult(
                source_kind="maxroll_planner",
                resolved_url=profile_api_url,
                pob_xml=xml_txt,
                pob_code=pob_code,
                build_name=build_name,
                notes=notes,
            )
        api_error_note = f"HTTP {api_resp.status_code}"
    except (httpx.HTTPError, BrowserVerificationRequired, GuideImportError) as exc:
        api_error_note = str(exc)

    # Fallback: fetch the Maxroll planner HTML page directly.
    try:
        page_resp = http_client.get_response(
            planner_web_url,
            headers={"Accept": "text/html,application/xhtml+xml,*/*"},
            browser_url=planner_web_url,
        )
        if page_resp.status_code in {401, 403, 429}:
            raise GuideImportError(
                f"Maxroll planner {planner_id!r} is gated "
                f"(HTTP {page_resp.status_code}; profile API: {api_error_note}).",
                site="maxroll",
                url=planner_web_url,
                reason="blocked_or_gated",
                hint=(
                    "Open the planner in your browser, click Export -> PoB, "
                    "and load the code via `poe2 pob load`."
                ),
            )
        page_resp.raise_for_status()
        page_body = page_resp.text
    except BrowserVerificationRequired as exc:
        raise GuideImportError(
            f"Maxroll planner {planner_id!r} requires browser verification.",
            site="maxroll",
            url=planner_web_url,
            reason="blocked_or_gated",
            hint="Open the planner in your browser and export a PoB2 code for `poe2 pob load`.",
        ) from exc
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        raise GuideImportError(
            f"Maxroll planner {planner_id!r} not found or inaccessible "
            f"(HTTP {status}; profile API: {api_error_note}).",
            site="maxroll",
            url=planner_web_url,
            reason="not_found" if status == 404 else "http_error",
            hint="Verify the Maxroll planner ID or use `maxroll.gg/poe2/pob/<id>`.",
        ) from exc
    except httpx.HTTPError as exc:
        raise GuideImportError(
            f"Network error fetching Maxroll planner {planner_id!r} ({type(exc).__name__}).",
            site="maxroll",
            url=planner_web_url,
            reason="network_error",
        ) from exc

    for share_url in _find_embedded_pob_urls(page_body):
        share_code = _fetch_embedded_pob_share_url(share_url, http_client)
        if share_code:
            xml_txt = decode_pob2_code_to_xml(share_code)
            return GuideImportResult(
                source_kind="maxroll_planner",
                resolved_url=share_url,
                pob_xml=xml_txt,
                pob_code=share_code,
                build_name=f"Maxroll Planner {planner_id}",
                notes=[f"Resolved embedded PoB2 link {share_url} from Maxroll planner."],
            )

    try:
        xml_txt, pob_code, build_name, notes = parse_maxroll_planner_payload(
            page_body,
            url=planner_web_url,
            planner_id=planner_id,
            variant_hint=variant_hint,
        )
    except GuideImportError as exc:
        if api_error_note and exc.reason == "no_build_data":
            raise GuideImportError(
                f"Maxroll planner {planner_id!r} had no extractable build data "
                f"(profile API: {api_error_note}).",
                site="maxroll",
                url=planner_web_url,
                reason="no_build_data",
                hint=(
                    "Verify the Maxroll planner ID exists, use `maxroll.gg/poe2/pob/<id>`, "
                    "or copy the PoB2 share code."
                ),
            ) from exc
        raise
    return GuideImportResult(
        source_kind="maxroll_planner",
        resolved_url=planner_web_url,
        pob_xml=xml_txt,
        pob_code=pob_code,
        build_name=build_name,
        notes=notes,
    )


def import_guide_url(
    url: str,
    *,
    http_client: Poe2HttpClient,
) -> GuideImportResult:
    """Fetch and import a Mobalytics build or Maxroll PoE2 planner/guide URL into PoB2 XML."""
    matched = match_guide_url(url)
    if matched is None:
        raise GuideImportError(
            f"Unsupported build guide URL: {url!r}",
            site="guide",
            url=url,
            reason="unsupported_url",
            hint="Supported guide/planner URLs: mobalytics.gg/poe-2/builds/<slug>, "
            "maxroll.gg/poe2/planner/<id>, maxroll.gg/poe2/build-guides/<slug>.",
        )

    kind, slug_or_id, variant_hint = matched

    if kind == "passive_tree_url":
        return decode_passive_tree_url(url)

    if kind == "mobalytics_guide":
        try:
            resp = http_client.get_response(
                url,
                headers={"Accept": "text/html,application/xhtml+xml,application/json,*/*"},
                browser_url=url,
            )
            if resp.status_code in {401, 403, 429}:
                raise GuideImportError(
                    f"Mobalytics rejected automated fetch (HTTP {resp.status_code}).",
                    site="mobalytics",
                    url=url,
                    reason="blocked_or_gated",
                    hint=(
                        "Open the page in your browser, copy its PoB2 share code, "
                        "and run `poe2 pob load`."
                    ),
                )
            resp.raise_for_status()
            body = resp.text
        except BrowserVerificationRequired as exc:
            raise GuideImportError(
                "Mobalytics requires browser verification (Cloudflare challenge).",
                site="mobalytics",
                url=url,
                reason="blocked_or_gated",
                hint=(
                    "Open the URL in your browser and paste its PoB2 share code "
                    "into `poe2 pob load`."
                ),
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise GuideImportError(
                f"Mobalytics returned HTTP {exc.response.status_code} for build {slug_or_id!r}.",
                site="mobalytics",
                url=url,
                reason="not_found" if exc.response.status_code == 404 else "http_error",
            ) from exc
        except httpx.HTTPError as exc:
            raise GuideImportError(
                f"Network error fetching Mobalytics build ({type(exc).__name__}).",
                site="mobalytics",
                url=url,
                reason="network_error",
            ) from exc

        # Prefer embedded PoB2 share links (pobb.in / poe2db / maxroll / poe.ninja) if present.
        for share_url in _find_embedded_pob_urls(body):
            share_code = _fetch_embedded_pob_share_url(share_url, http_client)
            if share_code:
                xml_txt = decode_pob2_code_to_xml(share_code)
                return GuideImportResult(
                    source_kind="mobalytics_guide",
                    resolved_url=share_url,
                    pob_xml=xml_txt,
                    pob_code=share_code,
                    build_name=slug_or_id.replace("-", " ").title(),
                    notes=[f"Resolved embedded PoB2 share link {share_url} from Mobalytics guide."],
                )

        xml_txt, pob_code, build_name, notes = parse_mobalytics_html_or_json(
            body, url=url, slug=slug_or_id, variant_hint=variant_hint
        )
        return GuideImportResult(
            source_kind="mobalytics_guide",
            resolved_url=url,
            pob_xml=xml_txt,
            pob_code=pob_code,
            build_name=build_name,
            notes=notes,
        )

    if kind == "maxroll_guide":
        try:
            resp = http_client.get_response(
                url,
                headers={"Accept": "text/html,application/xhtml+xml,*/*"},
                browser_url=url,
            )
            if resp.status_code in {401, 403, 429}:
                raise GuideImportError(
                    f"Maxroll guide rejected automated fetch (HTTP {resp.status_code}).",
                    site="maxroll",
                    url=url,
                    reason="blocked_or_gated",
                    hint=(
                        "Open the Maxroll build guide in your browser, copy its embedded "
                        "planner URL (`maxroll.gg/poe2/planner/<id>`) or PoB2 share code."
                    ),
                )
            resp.raise_for_status()
            guide_html = resp.text
        except BrowserVerificationRequired as exc:
            raise GuideImportError(
                "Maxroll build guide requires browser verification.",
                site="maxroll",
                url=url,
                reason="blocked_or_gated",
                hint=(
                    "Open the Maxroll build guide in your browser and copy its planner URL "
                    "or PoB2 share code."
                ),
            ) from exc
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            raise GuideImportError(
                f"Maxroll build guide {slug_or_id!r} returned HTTP {status}.",
                site="maxroll",
                url=url,
                reason="not_found" if status == 404 else "http_error",
                hint=(
                    "Verify the guide slug at https://maxroll.gg/poe2/build-guides/ "
                    "or pass a direct planner URL (`maxroll.gg/poe2/planner/<id>`)."
                ),
            ) from exc
        except httpx.HTTPError as exc:
            raise GuideImportError(
                f"Network error fetching Maxroll build guide ({type(exc).__name__}).",
                site="maxroll",
                url=url,
                reason="network_error",
            ) from exc

        for share_url in _find_embedded_pob_urls(guide_html):
            share_code = _fetch_embedded_pob_share_url(share_url, http_client)
            if share_code:
                xml_txt = decode_pob2_code_to_xml(share_code)
                return GuideImportResult(
                    source_kind="maxroll_planner",
                    resolved_url=share_url,
                    pob_xml=xml_txt,
                    pob_code=share_code,
                    build_name=slug_or_id.replace("-", " ").title(),
                    notes=[f"Resolved embedded PoB2 link {share_url} from Maxroll build guide."],
                )

        candidates = _extract_maxroll_planner_candidates(guide_html)
        if not candidates:
            raise GuideImportError(
                f"Maxroll build guide {slug_or_id!r} did not embed a PoE2 planner ID "
                "or PoB2 link.",
                site="maxroll",
                url=url,
                reason="no_build_data",
                hint=(
                    "Copy the embedded Maxroll Planner URL (`maxroll.gg/poe2/planner/<id>`) "
                    "or PoB2 code from the guide."
                ),
            )

        last_err: GuideImportError | None = None
        for cand_pid, cand_hint in candidates:
            try:
                res = _import_maxroll_planner_id(
                    cand_pid,
                    variant_hint=variant_hint or cand_hint,
                    http_client=http_client,
                )
                res.notes.insert(
                    0,
                    f"Resolved embedded Maxroll planner {cand_pid!r} from build guide "
                    f"{slug_or_id!r}.",
                )
                return res
            except GuideImportError as exc:
                last_err = exc
                continue
        if last_err is not None:
            raise last_err

    # kind == "maxroll_planner"
    return _import_maxroll_planner_id(
        slug_or_id,
        variant_hint=variant_hint,
        http_client=http_client,
    )
