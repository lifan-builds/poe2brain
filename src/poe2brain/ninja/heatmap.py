# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""General-purpose poe.ninja passive heatmap, skill/support population, and PoB2 trap detector."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import uuid
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from poe2brain.config import DEFAULT_LEAGUE, get_gamedata_db_path
from poe2brain.models.common import Poe2Model
from poe2brain.ninja.store import BuildStore, normalize_league_slug
from poe2brain.ninja.xml_inspector import decode_pob2_code_to_xml
from poe2brain.pob.audit_patch_rules import _POB2_1_0_REMOVED_SUPPORTS

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService

PassiveKind = Literal[
    "notable",
    "keystone",
    "ascendancy",
    "jewel_socket",
    "class_start",
    "attribute",
    "small",
    "unknown",
]
DominantRole = Literal["shared", "weapon_set_1", "weapon_set_2", "weapon_set_3"]
TrapVerdict = Literal["confirmed_upgrade", "tradeoff", "trap_warning"]

_logger = logging.getLogger(__name__)
_ANOINT_RE = re.compile(r"^(?:\{enchant\})?Allocates\s+(.+)$", re.IGNORECASE)
_JEWEL_ALLOC_RE = re.compile(r"^\d+\s+.*sockets?$", re.IGNORECASE)
_ADDITIONAL_SKILL_SLOT_RE = re.compile(
    r"Grants\s+(\d+)\s+additional\s+Skill\s+Slots?", re.IGNORECASE
)
_DEFAULT_WEAPON_GEM_TOKEN = "skillgemplayerdefault"
_ITEM_META_PREFIXES = (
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


# ---------------------------------------------------------------------------
# SQLite gamedata catalog (cached read-only per db_path)
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _NodeMeta:
    node_id: int
    string_id: str
    name: str
    kind: PassiveKind
    ascendancy_name: str | None
    stats: tuple[str, ...]
    variant_names: dict[int, str] = field(default_factory=dict)


@dataclass(slots=True)
class _HeatmapGamedata:
    nodes_by_id: dict[int, _NodeMeta] = field(default_factory=dict)
    gem_kind_by_id: dict[str, str] = field(default_factory=dict)
    gem_kinds_by_name: dict[str, set[str]] = field(default_factory=dict)
    gem_live_by_name: dict[str, bool] = field(default_factory=dict)
    gem_live_by_id: dict[str, bool] = field(default_factory=dict)


_GAMEDATA_CACHE: dict[str, _HeatmapGamedata] = {}


def _classify_node_kind(
    *,
    name: str,
    node_type: str,
    is_keystone: bool,
    is_notable: bool,
    is_ascendancy: bool,
    is_jewel_socket: bool,
    is_class_start: bool,
) -> PassiveKind:
    if is_class_start:
        return "class_start"
    if is_ascendancy:
        return "ascendancy"
    if is_keystone:
        return "keystone"
    if is_jewel_socket:
        return "jewel_socket"
    if is_notable:
        return "notable"
    if name.strip().lower() == "attribute" or node_type.strip().lower() == "attribute":
        return "attribute"
    return "small"


def _load_heatmap_gamedata(db_path: Path | None = None) -> _HeatmapGamedata:
    eff_db = db_path if db_path is not None else get_gamedata_db_path()
    cache_key = str(eff_db.resolve()) if eff_db.exists() else str(eff_db)
    cached = _GAMEDATA_CACHE.get(cache_key)
    if cached is not None:
        return cached

    gd = _HeatmapGamedata()
    if eff_db.is_file():
        conn = sqlite3.connect(f"file:{eff_db}?mode=ro", uri=True)
        try:
            for row in conn.execute(
                """
                SELECT node_id, string_id, name, node_type,
                       is_keystone, is_notable, is_ascendancy,
                       is_jewel_socket, is_class_start,
                       ascendancy_name, stats_json, options_json
                FROM passive_nodes
                """
            ):
                raw_nid = str(row[0] or "").strip()
                if not raw_nid.isdigit():
                    continue
                nid = int(raw_nid)
                string_id = str(row[1] or "")
                name = str(row[2] or f"Node {nid}")
                node_type = str(row[3] or "")
                kind = _classify_node_kind(
                    name=name,
                    node_type=node_type,
                    is_keystone=bool(row[4]),
                    is_notable=bool(row[5]),
                    is_ascendancy=bool(row[6]),
                    is_jewel_socket=bool(row[7]),
                    is_class_start=bool(row[8]),
                )
                asc_name = str(row[9]) if row[9] else None
                stats: tuple[str, ...] = ()
                if row[10]:
                    try:
                        parsed_stats = json.loads(str(row[10]))
                        if isinstance(parsed_stats, list):
                            stats = tuple(str(s) for s in parsed_stats if s)
                    except ValueError:
                        stats = ()
                variant_names: dict[int, str] = {}
                if row[11]:
                    try:
                        parsed_opts = json.loads(str(row[11]))
                        if isinstance(parsed_opts, list):
                            for opt in parsed_opts:
                                if isinstance(opt, Mapping) and opt.get("effectId") is not None:
                                    eff_id = int(opt["effectId"])
                                    opt_name = str(opt.get("name") or "").strip()
                                    if opt_name:
                                        variant_names[eff_id] = opt_name
                        elif isinstance(parsed_opts, Mapping):
                            for k, v in parsed_opts.items():
                                if str(k).isdigit() and isinstance(v, Mapping):
                                    opt_name = str(v.get("name") or "").strip()
                                    if opt_name:
                                        variant_names[int(k)] = opt_name
                    except (ValueError, TypeError):
                        variant_names = {}
                gd.nodes_by_id[nid] = _NodeMeta(
                    node_id=nid,
                    string_id=string_id,
                    name=name,
                    kind=kind,
                    ascendancy_name=asc_name,
                    stats=stats,
                    variant_names=variant_names,
                )

            for gid, gname, gkind, is_live in conn.execute(
                "SELECT id, name, gem_kind, is_live_poe2 FROM gems"
            ):
                kind_low = str(gkind or "").lower()
                live_flag = bool(is_live)
                if gid:
                    gid_low = str(gid).lower()
                    if kind_low:
                        gd.gem_kind_by_id[gid_low] = kind_low
                    gd.gem_live_by_id[gid_low] = live_flag
                if gname:
                    name_low = str(gname).lower()
                    if kind_low:
                        gd.gem_kinds_by_name.setdefault(name_low, set()).add(kind_low)
                    prev = gd.gem_live_by_name.get(name_low)
                    gd.gem_live_by_name[name_low] = bool(prev or live_flag)
        finally:
            conn.close()
        _GAMEDATA_CACHE[cache_key] = gd

    return gd


def _is_removed_1_0_support(name: str, gd: _HeatmapGamedata) -> bool:
    low = name.strip().lower()
    if not low:
        return False
    if low in _POB2_1_0_REMOVED_SUPPORTS:
        return True
    if low in gd.gem_live_by_name and not gd.gem_live_by_name[low]:
        return True
    return False


# ---------------------------------------------------------------------------
# Pydantic output models
# ---------------------------------------------------------------------------


class PassiveNodeAdoption(Poe2Model):
    node_id: int
    name: str
    kind: PassiveKind
    count: int
    pct: float
    shared_count: int = 0
    shared_pct: float = 0.0
    ws1_count: int = 0
    ws1_pct: float = 0.0
    ws2_count: int = 0
    ws2_pct: float = 0.0
    ws3_count: int = 0
    ws3_pct: float = 0.0
    dominant_role: DominantRole = "shared"
    ascendancy_name: str | None = None
    stats: list[str] = Field(default_factory=list)
    in_current_build: bool | None = None
    current_build_role: str | None = None


class JewelSocketAdoption(Poe2Model):
    node_id: int
    count: int
    pct: float
    top_jewels: list[dict[str, Any]] = Field(default_factory=list)
    in_current_build: bool | None = None


class NameAdoption(Poe2Model):
    name: str
    count: int
    pct: float
    in_current_build: bool | None = None


class VariantChoiceAdoption(Poe2Model):
    node_id: int
    node_name: str
    effect_id: int
    variant_name: str | None = None
    count: int
    pct: float


class NinjaIntegrityDiagnostic(Poe2Model):
    code: Literal["export_incomplete", "filter_ignored"]
    message: str
    counts: dict[str, int] = Field(default_factory=dict)
    filter: str | None = None
    value: str | None = None


class HeatmapCoverageSummary(Poe2Model):
    top_n: int
    matched_count: int
    total_considered: int
    coverage_pct: float
    weighted_coverage_pct: float


class CurrentBuildPassiveSummary(Poe2Model):
    class_name: str
    ascendancy_name: str | None = None
    level: int
    total_nodes: int
    shared_nodes: int
    ws1_nodes: int
    ws2_nodes: int
    ws3_nodes: int = 0
    anoints: list[str] = Field(default_factory=list)


class PassiveHeatmapReport(Poe2Model):
    sample_size: int
    points_avg: float = 0.0
    shared_points_avg: float = 0.0
    ws1_points_avg: float = 0.0
    ws2_points_avg: float = 0.0
    min_consensus_pct: float = 40.0
    max_bloat_pct: float = 15.0
    nodes: dict[int, PassiveNodeAdoption] = Field(default_factory=dict)
    top_notables: list[PassiveNodeAdoption] = Field(default_factory=list)
    keystones: list[PassiveNodeAdoption] = Field(default_factory=list)
    ascendancy_nodes: list[PassiveNodeAdoption] = Field(default_factory=list)
    jewel_sockets: list[JewelSocketAdoption] = Field(default_factory=list)
    anoints: list[NameAdoption] = Field(default_factory=list)
    shared_core_nodes: list[PassiveNodeAdoption] = Field(default_factory=list)
    weapon_set_1_nodes: list[PassiveNodeAdoption] = Field(default_factory=list)
    weapon_set_2_nodes: list[PassiveNodeAdoption] = Field(default_factory=list)
    variant_choices: list[VariantChoiceAdoption] = Field(default_factory=list)
    current_build: CurrentBuildPassiveSummary | None = None
    missing_high_consensus: list[PassiveNodeAdoption] = Field(default_factory=list)
    low_adoption_bloat: list[PassiveNodeAdoption] = Field(default_factory=list)
    coverage: HeatmapCoverageSummary | None = None
    diagnostics: list[NinjaIntegrityDiagnostic] = Field(default_factory=list)


class SupportGemAdoption(Poe2Model):
    name: str
    count: int
    pct: float
    is_removed_1_0: bool = False
    in_current_build: bool | None = None


class ConsensusLinkSet(Poe2Model):
    supports: list[str]
    count: int
    pct: float


class SkillPopulationEntry(Poe2Model):
    skill_name: str
    gem_kind: str = "active"
    count: int
    pct: float
    avg_links: float
    supports: list[SupportGemAdoption] = Field(default_factory=list)
    top_link_sets: list[ConsensusLinkSet] = Field(default_factory=list)
    in_current_build: bool | None = None


class SkillSupportDiff(Poe2Model):
    skill_name: str
    current_supports: list[str] = Field(default_factory=list)
    missing_consensus_supports: list[SupportGemAdoption] = Field(default_factory=list)
    low_adoption_supports: list[SupportGemAdoption] = Field(default_factory=list)


class SkillSlotCheck(Poe2Model):
    slots_used: int
    slot_budget: int
    overflow: int
    budget_breakdown: dict[str, int] = Field(default_factory=dict)
    socketed_skills: list[str] = Field(default_factory=list)
    stripped_default_weapon_attacks: list[str] = Field(default_factory=list)
    warning: str | None = None


class SkillPopulationReport(Poe2Model):
    sample_size: int
    exclude_removed_1_0: bool = True
    excluded_removed_1_0_gems: list[str] = Field(default_factory=list)
    skills: list[SkillPopulationEntry] = Field(default_factory=list)
    missing_consensus_skills: list[SkillPopulationEntry] = Field(default_factory=list)
    low_adoption_skills: list[SkillPopulationEntry] = Field(default_factory=list)
    per_skill_support_diffs: list[SkillSupportDiff] = Field(default_factory=list)
    skill_slot_check: SkillSlotCheck | None = None
    diagnostics: list[NinjaIntegrityDiagnostic] = Field(default_factory=list)


class TrapAuditCandidate(Poe2Model):
    kind: Literal["passive", "support"]
    name: str
    node_id: int | None = None
    skill_name: str | None = None
    adoption_pct: float
    dps_delta: float | None = None
    dps_delta_pct: float | None = None
    ehp_delta: float | None = None
    ehp_delta_pct: float | None = None
    utility_deltas: dict[str, float] = Field(default_factory=dict)
    verdict: TrapVerdict
    reason: str


class HeatmapTrapAuditReport(Poe2Model):
    min_adoption_pct: float = 20.0
    baseline_dps: float | None = None
    baseline_ehp: float | None = None
    evaluated_count: int = 0
    items: list[TrapAuditCandidate] = Field(default_factory=list)
    confirmed_upgrades: list[TrapAuditCandidate] = Field(default_factory=list)
    tradeoffs: list[TrapAuditCandidate] = Field(default_factory=list)
    trap_warnings: list[TrapAuditCandidate] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Fast pure-Python per-XML parsing
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _ParsedXmlSkillGroup:
    group_index: int
    active_skill: str
    active_gem_id: str
    gem_kind: str
    supports: list[str]
    source: str | None
    is_default_weapon_attack: bool
    is_main_group: bool
    include_in_full_dps: bool
    has_note: bool


@dataclass(slots=True)
class _ParsedXmlBuild:
    class_name: str
    ascendancy_name: str | None
    level: int
    all_nodes: set[int]
    shared_nodes: set[int]
    ws1_nodes: set[int]
    ws2_nodes: set[int]
    ws3_nodes: set[int]
    jewel_sockets: dict[int, str]
    variant_overrides: dict[int, int]
    anoints: list[str]
    skill_groups: list[_ParsedXmlSkillGroup]
    equipped_item_texts: list[str]


def _is_ascii_digits(raw: str) -> bool:
    return bool(raw) and raw.isascii() and raw.isdigit()


def _parse_ascii_int(raw: Any, default: int = 1) -> int:
    s = str(raw or "").strip()
    return int(s) if _is_ascii_digits(s) else default


def _parse_node_csv(raw: str | None) -> set[int]:
    if not raw:
        return set()
    out: set[int] = set()
    for tok in raw.split(","):
        s = tok.strip()
        if _is_ascii_digits(s):
            out.add(int(s))
    return out


def _extract_item_base_name(raw_text: str) -> str:
    """Parse PoB2 item header lines and return the item base type name."""
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    if not lines:
        return ""
    idx = 1 if lines[0].upper().startswith("RARITY:") else 0
    headers: list[str] = []
    while idx < len(lines) and len(headers) < 2:
        ln = lines[idx]
        if any(ln.startswith(p) for p in _ITEM_META_PREFIXES):
            break
        headers.append(ln)
        idx += 1
    if len(headers) >= 2:
        return headers[1]
    if len(headers) == 1:
        return headers[0]
    return ""


def _extract_item_summary_label(raw_text: str) -> str:
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    if not lines:
        return "Unknown Jewel"
    rarity = "Rare"
    idx = 0
    if lines[0].upper().startswith("RARITY:"):
        raw_r = lines[0].split(":", 1)[1].strip().title()
        if raw_r:
            rarity = raw_r
        idx = 1
    headers: list[str] = []
    while idx < len(lines) and len(headers) < 2:
        ln = lines[idx]
        if any(ln.startswith(p) for p in _ITEM_META_PREFIXES):
            break
        headers.append(ln)
        idx += 1
    if len(headers) >= 2:
        if rarity.upper() == "UNIQUE":
            return f"{headers[0]} ({headers[1]})"
        return f"{rarity} {headers[1]}"
    if len(headers) == 1:
        return f"{rarity} {headers[0]}"
    return f"{rarity} Jewel"


def _is_support_gem_elem(
    gem_el: ET.Element,
    gd: _HeatmapGamedata,
    *,
    after_active: bool,
) -> bool:
    gem_id = (gem_el.get("gemId") or "").strip()
    name_spec = (gem_el.get("nameSpec") or "").strip()
    skill_id = (gem_el.get("skillId") or "").strip()
    variant_id = (gem_el.get("variantId") or "").strip()
    if gem_id:
        kind = gd.gem_kind_by_id.get(gem_id.lower())
        if kind is not None:
            return "support" in kind
        if "/SupportGem" in gem_id:
            return True
        if "/SkillGem" in gem_id:
            return False
    if skill_id.startswith("Support") or variant_id.endswith("Support"):
        return True
    if name_spec.lower() in _POB2_1_0_REMOVED_SUPPORTS:
        return True
    kinds = gd.gem_kinds_by_name.get(name_spec.lower(), set())
    if "active" in kinds and (skill_id or variant_id or not after_active):
        return False
    if "spirit" in kinds and (skill_id or variant_id or not after_active):
        return False
    return any("support" in k for k in kinds)


def _resolve_active_gem_kind(name: str, gem_id: str, gd: _HeatmapGamedata) -> str:
    if gem_id:
        k = gd.gem_kind_by_id.get(gem_id.lower())
        if k:
            return k
    kinds = gd.gem_kinds_by_name.get(name.lower(), set())
    for preferred in ("spirit", "meta", "active"):
        if preferred in kinds:
            return preferred
    return "active"


def _parse_pob2_xml_for_heatmap(code_or_xml: str, gd: _HeatmapGamedata) -> _ParsedXmlBuild:
    xml_text = decode_pob2_code_to_xml(code_or_xml)
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ValueError(f"Malformed PoB2 XML: {exc}") from exc
    if root.tag != "PathOfBuilding2":
        raise ValueError(f"Expected <PathOfBuilding2>, got <{root.tag}>")

    build_el = root.find("Build")
    class_name = (build_el.get("className") if build_el is not None else None) or "Unknown"
    raw_asc = (build_el.get("ascendClassName") if build_el is not None else None) or ""
    ascendancy_name = raw_asc if (raw_asc and raw_asc != "None") else None
    level_raw = (build_el.get("level") if build_el is not None else None) or "1"
    level = _parse_ascii_int(level_raw, default=1)
    main_group_raw = (
        (build_el.get("mainSocketGroup") or build_el.get("mainSkillIndex") or "1")
        if build_el is not None
        else "1"
    )
    main_group_idx = _parse_ascii_int(main_group_raw, default=1)

    # Active Spec
    spec_el: ET.Element | None = None
    tree_el = root.find("Tree")
    if tree_el is not None:
        specs = tree_el.findall("Spec")
        active_spec = (tree_el.get("activeSpec") or "1").strip()
        idx = max(0, _parse_ascii_int(active_spec, default=1) - 1)
        if specs:
            spec_el = specs[idx] if idx < len(specs) else specs[0]

    all_nodes: set[int] = set()
    ws1_nodes: set[int] = set()
    ws2_nodes: set[int] = set()
    ws3_nodes: set[int] = set()
    variant_overrides: dict[int, int] = {}
    socket_item_ids: dict[int, str] = {}

    if spec_el is not None:
        base_nodes = _parse_node_csv(spec_el.get("nodes"))
        ws1_el = spec_el.find("WeaponSet1")
        ws2_el = spec_el.find("WeaponSet2")
        ws3_el = spec_el.find("WeaponSet3")
        ws1_nodes = _parse_node_csv(ws1_el.get("nodes") if ws1_el is not None else None)
        ws2_nodes = _parse_node_csv(ws2_el.get("nodes") if ws2_el is not None else None)
        ws3_nodes = _parse_node_csv(ws3_el.get("nodes") if ws3_el is not None else None)
        all_nodes = base_nodes | ws1_nodes | ws2_nodes | ws3_nodes

        sockets_el = spec_el.find("Sockets")
        if sockets_el is not None:
            for sock in sockets_el.findall("Socket"):
                nid_s = (sock.get("nodeId") or "").strip()
                iid_s = (sock.get("itemId") or "0").strip()
                if _is_ascii_digits(nid_s) and iid_s != "0":
                    socket_item_ids[int(nid_s)] = iid_s

        overrides_el = spec_el.find("Overrides")
        if overrides_el is not None:
            for ov in overrides_el.findall("VariantOverride"):
                nid_s = (ov.get("nodeId") or "").strip()
                eid_s = (ov.get("effectId") or "").strip()
                if _is_ascii_digits(nid_s) and _is_ascii_digits(eid_s):
                    variant_overrides[int(nid_s)] = int(eid_s)

    shared_nodes = all_nodes - ws1_nodes - ws2_nodes - ws3_nodes

    # Items -> anoints, jewel labels, equipped item texts
    item_texts_by_id: dict[str, str] = {}
    equipped_item_ids: list[str] = []
    items_el = root.find("Items")
    if items_el is not None:
        for it_el in items_el.findall("Item"):
            iid = (it_el.get("id") or "").strip()
            if iid:
                item_texts_by_id[iid] = "".join(it_el.itertext()).strip()
        active_iset = items_el.get("activeItemSet") or "1"
        target_iset = None
        for iset in items_el.findall("ItemSet"):
            if iset.get("id") == active_iset:
                target_iset = iset
                break
        if target_iset is None:
            target_iset = items_el.find("ItemSet")
        if target_iset is not None:
            for sl in target_iset.findall("Slot"):
                iid = (sl.get("itemId") or "0").strip()
                if iid != "0" and iid in item_texts_by_id:
                    equipped_item_ids.append(iid)

    anoints: list[str] = []
    equipped_item_texts: list[str] = []
    for iid in equipped_item_ids:
        raw = item_texts_by_id[iid]
        equipped_item_texts.append(raw)
        for line in raw.splitlines():
            m = _ANOINT_RE.match(line.strip())
            if m:
                cand = m.group(1).strip()
                if cand and not _JEWEL_ALLOC_RE.match(cand) and cand not in anoints:
                    anoints.append(cand)

    jewel_sockets: dict[int, str] = {}
    for nid, iid in socket_item_ids.items():
        raw = item_texts_by_id.get(iid, "")
        jewel_sockets[nid] = _extract_item_summary_label(raw) if raw else "Socketed Jewel"
    # Also include allocated jewel socket nodes even when no <Socket> itemId was populated
    for nid in all_nodes:
        meta = gd.nodes_by_id.get(nid)
        if meta is not None and meta.kind == "jewel_socket" and nid not in jewel_sockets:
            jewel_sockets[nid] = "Unpopulated Socket"

    # Skills
    skill_groups: list[_ParsedXmlSkillGroup] = []
    skills_el = root.find("Skills")
    if skills_el is not None:
        active_sset = skills_el.get("activeSkillSet") or "1"
        target_sset = None
        for sset in skills_el.findall("SkillSet"):
            if sset.get("id") == active_sset:
                target_sset = sset
                break
        if target_sset is None:
            target_sset = skills_el.find("SkillSet")
        skill_elems = (
            target_sset.findall("Skill") if target_sset is not None else skills_el.findall("Skill")
        )
        for g_idx, sk_el in enumerate(skill_elems, start=1):
            if (sk_el.get("source") or "") == "Explode":
                continue
            if (sk_el.get("enabled") or "true").lower() == "false":
                continue
            main_act_raw = sk_el.get("mainActiveSkill") or "1"
            main_act_idx = _parse_ascii_int(main_act_raw, default=1)
            actives: list[tuple[str, str, bool]] = []
            supports: list[str] = []
            for gem_el in sk_el.findall("Gem"):
                if (gem_el.get("enabled") or "true").lower() == "false":
                    continue
                if (gem_el.get("skillId") or "") == "EnemyExplode":
                    continue
                g_name = (gem_el.get("nameSpec") or "").strip()
                g_id = (gem_el.get("gemId") or "").strip()
                if not g_name:
                    continue
                if _is_support_gem_elem(gem_el, gd, after_active=bool(actives)):
                    if g_name not in supports:
                        supports.append(g_name)
                else:
                    has_note = bool((gem_el.get("note") or "").strip())
                    actives.append((g_name, g_id, has_note))
            if not actives:
                continue
            pick = max(0, min(len(actives) - 1, main_act_idx - 1))
            act_name, act_id, has_note = actives[pick]
            is_default = _DEFAULT_WEAPON_GEM_TOKEN in act_id.lower()
            skill_groups.append(
                _ParsedXmlSkillGroup(
                    group_index=g_idx,
                    active_skill=act_name,
                    active_gem_id=act_id,
                    gem_kind=_resolve_active_gem_kind(act_name, act_id, gd),
                    supports=supports,
                    source=sk_el.get("source") or None,
                    is_default_weapon_attack=is_default,
                    is_main_group=(g_idx == main_group_idx),
                    include_in_full_dps=(sk_el.get("includeInFullDPS") or "").lower() == "true",
                    has_note=has_note,
                )
            )

    return _ParsedXmlBuild(
        class_name=class_name,
        ascendancy_name=ascendancy_name,
        level=level,
        all_nodes=all_nodes,
        shared_nodes=shared_nodes,
        ws1_nodes=ws1_nodes,
        ws2_nodes=ws2_nodes,
        ws3_nodes=ws3_nodes,
        jewel_sockets=jewel_sockets,
        variant_overrides=variant_overrides,
        anoints=anoints,
        skill_groups=skill_groups,
        equipped_item_texts=equipped_item_texts,
    )


def _filter_effective_skill_groups(
    groups: Sequence[_ParsedXmlSkillGroup],
) -> tuple[list[_ParsedXmlSkillGroup], list[str]]:
    """Strip redundant empty default weapon-attack groups consistently with .build export."""
    has_non_default = any(not g.is_default_weapon_attack for g in groups)
    kept: list[_ParsedXmlSkillGroup] = []
    stripped: list[str] = []
    seen_defaults: set[str] = set()
    for g in groups:
        is_redundant_default = (
            g.is_default_weapon_attack
            and len(g.supports) == 0
            and not g.is_main_group
            and not g.include_in_full_dps
            and not g.has_note
            and (has_non_default or g.active_gem_id.lower() in seen_defaults)
        )
        if is_redundant_default:
            stripped.append(g.active_gem_id or g.active_skill)
        else:
            if g.is_default_weapon_attack:
                seen_defaults.add(g.active_gem_id.lower())
            kept.append(g)
    return kept, stripped


def validate_xml_skill_slots(
    code_or_xml: str,
    *,
    db_path: Path | None = None,
) -> SkillSlotCheck:
    """Offline PoE2 1.0 skill-gem slot budget audit on a PoB2 XML or share code."""
    gd = _load_heatmap_gamedata(db_path)
    parsed = _parse_pob2_xml_for_heatmap(code_or_xml, gd)
    kept, stripped = _filter_effective_skill_groups(parsed.skill_groups)

    base_budget = 9
    passive_bonus = 0
    item_bonus = 0
    has_augmented_flesh = False

    for nid in parsed.all_nodes:
        meta = gd.nodes_by_id.get(nid)
        if meta is None:
            continue
        matched_stat = False
        for stat in meta.stats:
            m = _ADDITIONAL_SKILL_SLOT_RE.search(stat)
            if m:
                passive_bonus += int(m.group(1))
                matched_stat = True
        low_name = meta.name.strip().lower()
        if low_name == "augmented flesh":
            has_augmented_flesh = True
        elif low_name == "integrated efficiency" and not matched_stat:
            passive_bonus += 3

    for raw in parsed.equipped_item_texts:
        matched_item = False
        for line in raw.splitlines():
            m = _ADDITIONAL_SKILL_SLOT_RE.search(line)
            if m:
                item_bonus += int(m.group(1))
                matched_item = True
            elif not has_augmented_flesh and "allocates augmented flesh" in line.lower():
                item_bonus += 2
                has_augmented_flesh = True
        if not matched_item and _extract_item_base_name(raw).lower() == "unset ring":
            item_bonus += 1

    socketed = [
        g.active_skill
        for g in kept
        if not g.source and not g.is_default_weapon_attack
    ]
    slot_budget = base_budget + passive_bonus + item_bonus
    overflow = max(0, len(socketed) - slot_budget)
    warning: str | None = None
    if overflow > 0:
        warning = (
            f"Skill-gem slot overflow: {len(socketed)} socketed skills exceeds available "
            f"slot budget of {slot_budget} (+{overflow} over cap). "
            f"Prune {overflow} socketed skill(s) or equip an Unset Ring."
        )
    return SkillSlotCheck(
        slots_used=len(socketed),
        slot_budget=slot_budget,
        overflow=overflow,
        budget_breakdown={
            "base": base_budget,
            "ascendancy_passives": passive_bonus,
            "equipped_items": item_bonus,
        },
        socketed_skills=socketed,
        stripped_default_weapon_attacks=stripped,
        warning=warning,
    )


# ---------------------------------------------------------------------------
# Corpus Loader (offline XML list, directory, or BuildStore query)
# ---------------------------------------------------------------------------


def _try_decode_valid_pob2_xml(
    raw: str,
    *,
    gd: _HeatmapGamedata | None = None,
) -> str | None:
    """Decode raw PoB2 XML or share code and verify it parses cleanly into a build record."""
    trimmed = str(raw or "").strip()
    if not trimmed:
        return None
    try:
        xml_text = decode_pob2_code_to_xml(trimmed)
        _parse_pob2_xml_for_heatmap(xml_text, gd if gd is not None else _HeatmapGamedata())
    except (ValueError, ET.ParseError):
        return None
    return xml_text


def load_pob2_xml_corpus(
    *,
    xml_texts: Sequence[str] | None = None,
    xml_dir: Path | str | None = None,
    build_store: BuildStore | None = None,
    league: str = DEFAULT_LEAGUE,
    mode: str = "sc_trade",
    ascendancy: str | None = None,
    skill: str | None = None,
    min_level: int = 1,
    limit: int | None = None,
    diagnostics: list[NinjaIntegrityDiagnostic] | None = None,
) -> list[str]:
    """Load usable PoB2 XML strings from an explicit sequence, local directory, or BuildStore.

    Pass `diagnostics` to collect `export_incomplete` (skipped exports) and `filter_ignored`
    (filters that cannot apply to the chosen source) entries instead of dropping them silently.
    """
    corpus: list[str] = []
    cap = limit if (limit is not None and limit > 0) else None
    empty_gd = _HeatmapGamedata()
    skipped: Counter[str] = Counter()

    if xml_texts:
        for raw in xml_texts:
            if cap is not None and len(corpus) >= cap:
                break
            xml_text = _try_decode_valid_pob2_xml(raw, gd=empty_gd)
            if xml_text is None:
                skipped["decode_failed"] += 1
            else:
                corpus.append(xml_text)

    if xml_dir is not None and (cap is None or len(corpus) < cap):
        dir_path = Path(xml_dir)
        if not dir_path.is_dir():
            raise FileNotFoundError(f"XML directory not found: {dir_path}")
        files = sorted(
            p
            for p in dir_path.iterdir()
            if p.is_file() and p.suffix.lower() in {".xml", ".txt", ".pob"}
        )
        for p in files:
            if cap is not None and len(corpus) >= cap:
                break
            try:
                content = p.read_text(encoding="utf-8").strip()
            except UnicodeDecodeError:
                skipped["unreadable"] += 1
                continue
            except OSError as exc:
                raise OSError(f"Failed to read PoB2 corpus file {p}: {exc}") from exc
            xml_text = _try_decode_valid_pob2_xml(content, gd=empty_gd)
            if xml_text is None:
                skipped["decode_failed"] += 1
            else:
                corpus.append(xml_text)
    offline_count = len(corpus)

    if build_store is not None and (cap is None or len(corpus) < cap):
        lslug = normalize_league_slug(league)
        rows = build_store.load_builds(league_slug=lslug, mode=mode)
        asc_low = ascendancy.strip().lower() if ascendancy else None
        skill_low = skill.strip().lower() if skill else None
        filtered: list[dict[str, Any]] = []
        for rec in rows:
            if int(rec.get("level") or 0) < min_level:
                continue
            if asc_low:
                rec_asc = str(rec.get("ascendancy_name") or "").strip().lower()
                rec_cls = str(rec.get("class_name") or "").strip().lower()
                if asc_low not in {rec_asc, rec_cls}:
                    continue
            if skill_low:
                main_sk = str(rec.get("main_skill") or "").strip().lower()
                act_sk = {str(s).strip().lower() for s in (rec.get("active_skills") or [])}
                if skill_low != main_sk and skill_low not in act_sk:
                    continue
            if not rec.get("pob_code"):
                skipped["missing_pob_code"] += 1
                continue
            filtered.append(rec)
        # Prefer highest level then highest effective DPS for deterministic sampling
        filtered.sort(
            key=lambda r: (int(r.get("level") or 0), float(r.get("effective_dps") or 0.0)),
            reverse=True,
        )
        for rec in filtered:
            if cap is not None and len(corpus) >= cap:
                break
            xml_text = _try_decode_valid_pob2_xml(str(rec["pob_code"]), gd=empty_gd)
            if xml_text is None:
                skipped["decode_failed"] += 1
            else:
                corpus.append(xml_text)

    if diagnostics is not None:
        if skipped:
            detail = ", ".join(f"{n} {reason.replace('_', ' ')}" for reason, n in skipped.items())
            diagnostics.append(
                NinjaIntegrityDiagnostic(
                    code="export_incomplete",
                    message=f"Skipped {sum(skipped.values())} unusable PoB2 export(s) ({detail}); "
                    f"adoption percentages use the {len(corpus)} loaded build(s) only.",
                    counts={"loaded": len(corpus), **skipped},
                )
            )
        diagnostics.extend(
            _ignored_corpus_filters(
                offline_count=offline_count if (xml_texts or xml_dir is not None) else None,
                has_store=build_store is not None,
                league=league,
                mode=mode,
                ascendancy=ascendancy,
                skill=skill,
                min_level=min_level,
            )
        )
    return corpus


_BUILD_STORE_MODES = ("sc_trade", "hc_trade", "ssf", "hc_ssf")


def _ignored_corpus_filters(
    *,
    offline_count: int | None,
    has_store: bool,
    league: str,
    mode: str,
    ascendancy: str | None,
    skill: str | None,
    min_level: int,
) -> list[NinjaIntegrityDiagnostic]:
    out: list[NinjaIntegrityDiagnostic] = []
    if has_store and mode not in _BUILD_STORE_MODES:
        out.append(
            NinjaIntegrityDiagnostic(
                code="filter_ignored",
                filter="mode",
                value=mode,
                message=f"mode {mode!r} is not a BuildStore mode "
                f"({', '.join(_BUILD_STORE_MODES)}); no BuildStore rows can match it.",
            )
        )
    if offline_count is None:
        return out
    store_only: dict[str, Any] = {
        "ascendancy": ascendancy,
        "skill": skill,
        "min_level": min_level if min_level > 1 else None,
    }
    if not has_store:
        store_only["league"] = league if league != DEFAULT_LEAGUE else None
        store_only["mode"] = mode if mode != "sc_trade" else None
    for key, value in store_only.items():
        if value:
            out.append(
                NinjaIntegrityDiagnostic(
                    code="filter_ignored",
                    filter=key,
                    value=str(value),
                    counts={"unfiltered_offline_builds": offline_count},
                    message=f"{key}={value!r} only filters BuildStore rows; "
                    f"{offline_count} offline XML build(s) were included unfiltered.",
                )
            )
    return out


def _parse_heatmap_corpus(
    xml_corpus: Sequence[str],
    gd: _HeatmapGamedata,
    *,
    require: Literal["passives", "skills"],
) -> tuple[list[_ParsedXmlBuild], list[NinjaIntegrityDiagnostic]]:
    """Parse builds, excluding truncated exports from the adoption denominator."""
    parsed: list[_ParsedXmlBuild] = []
    counts: Counter[str] = Counter()
    for raw in xml_corpus:
        try:
            build = _parse_pob2_xml_for_heatmap(raw, gd)
        except ValueError:
            counts["parse_failed"] += 1
            continue
        if not build.equipped_item_texts:
            counts["missing_items"] += 1
        has_data = (
            bool(build.all_nodes)
            if require == "passives"
            else bool(_filter_effective_skill_groups(build.skill_groups)[0])
        )
        if not has_data:
            counts[f"missing_{require}"] += 1
            continue
        parsed.append(build)
    if not counts:
        return parsed, []
    excluded = len(xml_corpus) - len(parsed)
    detail = ", ".join(f"{n} {reason.replace('_', ' ')}" for reason, n in counts.items())
    message = (
        f"{excluded} of {len(xml_corpus)} export(s) excluded from {require} percentages "
        f"({detail})."
        if excluded
        else f"Incomplete exports kept in {require} percentages ({detail})."
    )
    return parsed, [
        NinjaIntegrityDiagnostic(
            code="export_incomplete",
            message=message,
            counts={"total": len(xml_corpus), "used": len(parsed), **counts},
        )
    ]


def _resolve_compare_xml(compare: str | Path | None) -> str | None:
    if compare is None:
        return None
    if isinstance(compare, Path):
        return decode_pob2_code_to_xml(compare.read_text(encoding="utf-8"))
    s = str(compare).strip()
    if not s:
        return None
    if not s.startswith("<"):
        cand = Path(s)
        if cand.is_file():
            return decode_pob2_code_to_xml(cand.read_text(encoding="utf-8"))
    return decode_pob2_code_to_xml(s)


# ---------------------------------------------------------------------------
# 1. Passive Node Heatmap Aggregator
# ---------------------------------------------------------------------------


def build_passive_heatmap(
    xml_corpus: Sequence[str],
    *,
    compare_xml: str | Path | None = None,
    min_pct: float = 40.0,
    max_bloat_pct: float = 15.0,
    top_n: int = 20,
    db_path: Path | None = None,
) -> PassiveHeatmapReport:
    """Aggregate passive node, weapon-set split, jewel socket, ascendancy, and anoint consensus."""
    gd = _load_heatmap_gamedata(db_path)
    parsed_builds, diagnostics = _parse_heatmap_corpus(xml_corpus, gd, require="passives")

    n = len(parsed_builds)
    if n == 0:
        return PassiveHeatmapReport(
            sample_size=0,
            min_consensus_pct=min_pct,
            max_bloat_pct=max_bloat_pct,
            diagnostics=diagnostics,
        )

    total_counts: Counter[int] = Counter()
    shared_counts: Counter[int] = Counter()
    ws1_counts: Counter[int] = Counter()
    ws2_counts: Counter[int] = Counter()
    ws3_counts: Counter[int] = Counter()
    socket_counts: Counter[int] = Counter()
    socket_jewels: dict[int, Counter[str]] = defaultdict(Counter)
    anoint_counts: Counter[str] = Counter()
    variant_counts: Counter[tuple[int, int]] = Counter()

    total_pts_sum = 0
    shared_pts_sum = 0
    ws1_pts_sum = 0
    ws2_pts_sum = 0

    for b in parsed_builds:
        total_pts_sum += len(b.all_nodes)
        shared_pts_sum += len(b.shared_nodes)
        ws1_pts_sum += len(b.ws1_nodes)
        ws2_pts_sum += len(b.ws2_nodes)
        for nid in b.all_nodes:
            total_counts[nid] += 1
        for nid in b.shared_nodes:
            shared_counts[nid] += 1
        for nid in b.ws1_nodes:
            ws1_counts[nid] += 1
        for nid in b.ws2_nodes:
            ws2_counts[nid] += 1
        for nid in b.ws3_nodes:
            ws3_counts[nid] += 1
        for nid, jlabel in b.jewel_sockets.items():
            socket_counts[nid] += 1
            socket_jewels[nid][jlabel] += 1
        for an in set(b.anoints):
            anoint_counts[an] += 1
        for nid, eid in b.variant_overrides.items():
            variant_counts[(nid, eid)] += 1

    # Optional comparison build
    cur_parsed: _ParsedXmlBuild | None = None
    cur_xml_str = _resolve_compare_xml(compare_xml)
    if cur_xml_str is not None:
        cur_parsed = _parse_pob2_xml_for_heatmap(cur_xml_str, gd)

    def _current_role(nid: int) -> str | None:
        if cur_parsed is None:
            return None
        if nid in cur_parsed.shared_nodes:
            return "shared"
        if nid in cur_parsed.ws1_nodes:
            return "weapon_set_1"
        if nid in cur_parsed.ws2_nodes:
            return "weapon_set_2"
        if nid in cur_parsed.ws3_nodes:
            return "weapon_set_3"
        return None

    nodes_map: dict[int, PassiveNodeAdoption] = {}
    for nid, cnt in total_counts.items():
        meta = gd.nodes_by_id.get(nid)
        sh_c = shared_counts[nid]
        w1_c = ws1_counts[nid]
        w2_c = ws2_counts[nid]
        w3_c = ws3_counts[nid]
        role_pairs: list[tuple[int, DominantRole]] = [
            (sh_c, "shared"),
            (w1_c, "weapon_set_1"),
            (w2_c, "weapon_set_2"),
            (w3_c, "weapon_set_3"),
        ]
        dom_role = max(role_pairs, key=lambda pair: pair[0])[1]
        in_cur = (nid in cur_parsed.all_nodes) if cur_parsed is not None else None
        nodes_map[nid] = PassiveNodeAdoption(
            node_id=nid,
            name=meta.name if meta else f"Node {nid}",
            kind=meta.kind if meta else "unknown",
            count=cnt,
            pct=round(cnt * 100.0 / n, 1),
            shared_count=sh_c,
            shared_pct=round(sh_c * 100.0 / n, 1),
            ws1_count=w1_c,
            ws1_pct=round(w1_c * 100.0 / n, 1),
            ws2_count=w2_c,
            ws2_pct=round(w2_c * 100.0 / n, 1),
            ws3_count=w3_c,
            ws3_pct=round(w3_c * 100.0 / n, 1),
            dominant_role=dom_role,
            ascendancy_name=meta.ascendancy_name if meta else None,
            stats=list(meta.stats) if meta else [],
            in_current_build=in_cur,
            current_build_role=_current_role(nid),
        )

    def _sort_nodes(items: Sequence[PassiveNodeAdoption]) -> list[PassiveNodeAdoption]:
        return sorted(items, key=lambda x: (-x.count, x.name, x.node_id))

    top_notables = _sort_nodes([x for x in nodes_map.values() if x.kind == "notable"])
    keystones = _sort_nodes([x for x in nodes_map.values() if x.kind == "keystone"])
    ascendancy_nodes = _sort_nodes([x for x in nodes_map.values() if x.kind == "ascendancy"])
    shared_core_nodes = sorted(
        [x for x in nodes_map.values() if x.shared_pct >= min_pct],
        key=lambda x: (-x.shared_count, -x.count, x.node_id),
    )
    ws1_list = sorted(
        [x for x in nodes_map.values() if x.ws1_count > 0],
        key=lambda x: (-x.ws1_count, -x.count, x.node_id),
    )
    ws2_list = sorted(
        [x for x in nodes_map.values() if x.ws2_count > 0],
        key=lambda x: (-x.ws2_count, -x.count, x.node_id),
    )

    jewel_sockets: list[JewelSocketAdoption] = []
    for nid, cnt in socket_counts.most_common():
        top_j = [
            {"jewel": jname, "count": jcnt, "pct": round(jcnt * 100.0 / cnt, 1)}
            for jname, jcnt in socket_jewels[nid].most_common(5)
        ]
        in_cur_sock = (
            (nid in cur_parsed.jewel_sockets or nid in cur_parsed.all_nodes)
            if cur_parsed is not None
            else None
        )
        jewel_sockets.append(
            JewelSocketAdoption(
                node_id=nid,
                count=cnt,
                pct=round(cnt * 100.0 / n, 1),
                top_jewels=top_j,
                in_current_build=in_cur_sock,
            )
        )

    cur_anoints_low = {a.lower() for a in cur_parsed.anoints} if cur_parsed is not None else set()
    anoints = [
        NameAdoption(
            name=an_name,
            count=cnt,
            pct=round(cnt * 100.0 / n, 1),
            in_current_build=(an_name.lower() in cur_anoints_low)
            if cur_parsed is not None
            else None,
        )
        for an_name, cnt in anoint_counts.most_common()
    ]

    variant_choices: list[VariantChoiceAdoption] = []
    for (nid, eid), cnt in variant_counts.most_common():
        meta = gd.nodes_by_id.get(nid)
        variant_choices.append(
            VariantChoiceAdoption(
                node_id=nid,
                node_name=meta.name if meta else f"Node {nid}",
                effect_id=eid,
                variant_name=meta.variant_names.get(eid) if meta else None,
                count=cnt,
                pct=round(cnt * 100.0 / n, 1),
            )
        )

    current_summary: CurrentBuildPassiveSummary | None = None
    missing_high_consensus: list[PassiveNodeAdoption] = []
    low_adoption_bloat: list[PassiveNodeAdoption] = []
    coverage: HeatmapCoverageSummary | None = None

    if cur_parsed is not None:
        current_summary = CurrentBuildPassiveSummary(
            class_name=cur_parsed.class_name,
            ascendancy_name=cur_parsed.ascendancy_name,
            level=cur_parsed.level,
            total_nodes=len(cur_parsed.all_nodes),
            shared_nodes=len(cur_parsed.shared_nodes),
            ws1_nodes=len(cur_parsed.ws1_nodes),
            ws2_nodes=len(cur_parsed.ws2_nodes),
            ws3_nodes=len(cur_parsed.ws3_nodes),
            anoints=list(cur_parsed.anoints),
        )
        significant_kinds = {"notable", "keystone", "ascendancy", "jewel_socket"}
        missing_high_consensus = _sort_nodes(
            [
                x
                for x in nodes_map.values()
                if x.kind in significant_kinds
                and x.pct >= min_pct
                and x.node_id not in cur_parsed.all_nodes
            ]
        )

        # Low-adoption bloat: notables/keystones/jewel_sockets allocated in current build
        # with corpus adoption <= max_bloat_pct (including 0% nodes not in corpus at all).
        bloat_kinds = {"notable", "keystone", "jewel_socket"}
        bloat_items: list[PassiveNodeAdoption] = []
        for nid in sorted(cur_parsed.all_nodes):
            existing = nodes_map.get(nid)
            if existing is not None:
                if existing.kind in bloat_kinds and existing.pct <= max_bloat_pct:
                    bloat_items.append(existing)
            else:
                meta = gd.nodes_by_id.get(nid)
                if meta is not None and meta.kind in bloat_kinds:
                    bloat_items.append(
                        PassiveNodeAdoption(
                            node_id=nid,
                            name=meta.name,
                            kind=meta.kind,
                            count=0,
                            pct=0.0,
                            dominant_role="shared",
                            ascendancy_name=meta.ascendancy_name,
                            stats=list(meta.stats),
                            in_current_build=True,
                            current_build_role=_current_role(nid),
                        )
                    )
        low_adoption_bloat = sorted(bloat_items, key=lambda x: (x.pct, x.name, x.node_id))

        # Top-N notable heatmap coverage score
        considered = top_notables[: max(1, top_n)]
        if considered:
            matched = [x for x in considered if x.node_id in cur_parsed.all_nodes]
            total_weight = sum(x.pct for x in considered)
            matched_weight = sum(x.pct for x in matched)
            coverage = HeatmapCoverageSummary(
                top_n=top_n,
                matched_count=len(matched),
                total_considered=len(considered),
                coverage_pct=round(len(matched) * 100.0 / len(considered), 1),
                weighted_coverage_pct=round(
                    (matched_weight * 100.0 / total_weight) if total_weight > 0 else 0.0, 1
                ),
            )

    return PassiveHeatmapReport(
        sample_size=n,
        points_avg=round(total_pts_sum / n, 1),
        shared_points_avg=round(shared_pts_sum / n, 1),
        ws1_points_avg=round(ws1_pts_sum / n, 1),
        ws2_points_avg=round(ws2_pts_sum / n, 1),
        min_consensus_pct=min_pct,
        max_bloat_pct=max_bloat_pct,
        nodes=nodes_map,
        top_notables=top_notables,
        keystones=keystones,
        ascendancy_nodes=ascendancy_nodes,
        jewel_sockets=jewel_sockets,
        anoints=anoints,
        shared_core_nodes=shared_core_nodes,
        weapon_set_1_nodes=ws1_list,
        weapon_set_2_nodes=ws2_list,
        variant_choices=variant_choices,
        current_build=current_summary,
        missing_high_consensus=missing_high_consensus,
        low_adoption_bloat=low_adoption_bloat,
        coverage=coverage,
        diagnostics=diagnostics,
    )


# ---------------------------------------------------------------------------
# 2. Skill & Support Gem Population Aggregator
# ---------------------------------------------------------------------------


def build_skill_population(
    xml_corpus: Sequence[str],
    *,
    compare_xml: str | Path | None = None,
    min_skill_pct: float = 40.0,
    min_support_pct: float = 35.0,
    max_bloat_pct: float = 15.0,
    top_k_link_sets: int = 3,
    exclude_removed_1_0: bool = True,
    db_path: Path | None = None,
) -> SkillPopulationReport:
    """Aggregate active/spirit skill adoption, support gem rates, and Top-K consensus link sets."""
    gd = _load_heatmap_gamedata(db_path)
    parsed_builds, diagnostics = _parse_heatmap_corpus(xml_corpus, gd, require="skills")

    n = len(parsed_builds)
    if n == 0:
        return SkillPopulationReport(
            sample_size=0,
            exclude_removed_1_0=exclude_removed_1_0,
            diagnostics=diagnostics,
        )

    skill_build_counts: Counter[str] = Counter()
    skill_kind_map: dict[str, str] = {}
    skill_links_sum: Counter[str] = Counter()
    skill_support_counts: dict[str, Counter[str]] = defaultdict(Counter)
    skill_link_set_counts: dict[str, Counter[tuple[str, ...]]] = defaultdict(Counter)
    excluded_removed: set[str] = set()

    for b in parsed_builds:
        kept_groups, _ = _filter_effective_skill_groups(b.skill_groups)
        # Deduplicate copies by eligible support count (excluding 1.0-removed supports first).
        best_by_skill: dict[str, tuple[_ParsedXmlSkillGroup, list[str]]] = {}
        for g in kept_groups:
            eligible_supports: list[str] = []
            for sup in g.supports:
                is_rem = _is_removed_1_0_support(sup, gd)
                if exclude_removed_1_0 and is_rem:
                    excluded_removed.add(sup)
                    continue
                eligible_supports.append(sup)
            prev = best_by_skill.get(g.active_skill)
            if prev is None or len(eligible_supports) > len(prev[1]):
                best_by_skill[g.active_skill] = (g, eligible_supports)

        for sk_name, (g, filtered_supports) in best_by_skill.items():
            skill_build_counts[sk_name] += 1
            skill_kind_map.setdefault(sk_name, g.gem_kind)
            skill_links_sum[sk_name] += 1 + len(filtered_supports)
            for sup in set(filtered_supports):
                skill_support_counts[sk_name][sup] += 1
            if filtered_supports:
                combo = tuple(sorted(set(filtered_supports)))
                skill_link_set_counts[sk_name][combo] += 1

    # Optional comparison build
    cur_parsed: _ParsedXmlBuild | None = None
    cur_skill_supports: dict[str, list[str]] = {}
    slot_check: SkillSlotCheck | None = None
    cur_xml_str = _resolve_compare_xml(compare_xml)
    if cur_xml_str is not None:
        cur_parsed = _parse_pob2_xml_for_heatmap(cur_xml_str, gd)
        slot_check = validate_xml_skill_slots(cur_xml_str, db_path=db_path)
        cur_kept, _ = _filter_effective_skill_groups(cur_parsed.skill_groups)
        cur_best_by_skill: dict[str, tuple[list[str], int]] = {}
        for g in cur_kept:
            elig_count = sum(
                1
                for sup in g.supports
                if not (exclude_removed_1_0 and _is_removed_1_0_support(sup, gd))
            )
            prev_entry = cur_best_by_skill.get(g.active_skill)
            if prev_entry is None or elig_count > prev_entry[1]:
                cur_best_by_skill[g.active_skill] = (list(g.supports), elig_count)
        cur_skill_supports = {sk: pair[0] for sk, pair in cur_best_by_skill.items()}

    entries: list[SkillPopulationEntry] = []
    entry_by_skill: dict[str, SkillPopulationEntry] = {}
    for sk_name, cnt in skill_build_counts.most_common():
        cur_sups_for_skill = (
            set(cur_skill_supports.get(sk_name, ())) if cur_parsed is not None else None
        )
        sup_list: list[SupportGemAdoption] = []
        for sup_name, scnt in skill_support_counts[sk_name].most_common():
            sup_list.append(
                SupportGemAdoption(
                    name=sup_name,
                    count=scnt,
                    pct=round(scnt * 100.0 / cnt, 1),
                    is_removed_1_0=_is_removed_1_0_support(sup_name, gd),
                    in_current_build=(sup_name in cur_sups_for_skill)
                    if cur_sups_for_skill is not None and sk_name in cur_skill_supports
                    else None,
                )
            )
        link_sets = [
            ConsensusLinkSet(
                supports=list(combo),
                count=ccnt,
                pct=round(ccnt * 100.0 / cnt, 1),
            )
            for combo, ccnt in skill_link_set_counts[sk_name].most_common(top_k_link_sets)
        ]
        entry = SkillPopulationEntry(
            skill_name=sk_name,
            gem_kind=skill_kind_map.get(sk_name, "active"),
            count=cnt,
            pct=round(cnt * 100.0 / n, 1),
            avg_links=round(skill_links_sum[sk_name] / cnt, 1),
            supports=sup_list,
            top_link_sets=link_sets,
            in_current_build=(sk_name in cur_skill_supports) if cur_parsed is not None else None,
        )
        entries.append(entry)
        entry_by_skill[sk_name] = entry

    missing_skills: list[SkillPopulationEntry] = []
    low_skills: list[SkillPopulationEntry] = []
    support_diffs: list[SkillSupportDiff] = []

    if cur_parsed is not None:
        missing_skills = [
            e for e in entries if e.pct >= min_skill_pct and e.skill_name not in cur_skill_supports
        ]
        for sk_name, cur_sups in sorted(cur_skill_supports.items()):
            pop = entry_by_skill.get(sk_name)
            if pop is None:
                low_skills.append(
                    SkillPopulationEntry(
                        skill_name=sk_name,
                        gem_kind=_resolve_active_gem_kind(sk_name, "", gd),
                        count=0,
                        pct=0.0,
                        avg_links=float(1 + len(cur_sups)),
                        in_current_build=True,
                    )
                )
                continue
            if pop.pct <= max_bloat_pct:
                low_skills.append(pop)
            sup_by_name = {s.name: s for s in pop.supports}
            missing_sups = [
                s for s in pop.supports if s.pct >= min_support_pct and s.name not in cur_sups
            ]
            low_sups: list[SupportGemAdoption] = []
            for sname in cur_sups:
                s_entry = sup_by_name.get(sname)
                if s_entry is None:
                    low_sups.append(
                        SupportGemAdoption(
                            name=sname,
                            count=0,
                            pct=0.0,
                            is_removed_1_0=_is_removed_1_0_support(sname, gd),
                            in_current_build=True,
                        )
                    )
                elif s_entry.pct <= max_bloat_pct:
                    low_sups.append(s_entry)
            if missing_sups or low_sups:
                support_diffs.append(
                    SkillSupportDiff(
                        skill_name=sk_name,
                        current_supports=list(cur_sups),
                        missing_consensus_supports=missing_sups,
                        low_adoption_supports=low_sups,
                    )
                )
        low_skills.sort(key=lambda e: (e.pct, e.skill_name))

    return SkillPopulationReport(
        sample_size=n,
        exclude_removed_1_0=exclude_removed_1_0,
        excluded_removed_1_0_gems=sorted(excluded_removed),
        skills=entries,
        missing_consensus_skills=missing_skills,
        low_adoption_skills=low_skills,
        per_skill_support_diffs=support_diffs,
        skill_slot_check=slot_check,
        diagnostics=diagnostics,
    )


# ---------------------------------------------------------------------------
# 3. PoB2 A/B Consensus Trap Detector
# ---------------------------------------------------------------------------


def classify_ab_verdict(
    *,
    dps_delta_pct: float | None,
    ehp_delta_pct: float | None,
    utility_deltas: Mapping[str, float] | None = None,
) -> tuple[TrapVerdict, str]:
    """Classify a high-adoption candidate into confirmed_upgrade / tradeoff / trap_warning."""
    dps_p = float(dps_delta_pct or 0.0)
    ehp_p = float(ehp_delta_pct or 0.0)
    util = dict(utility_deltas or {})

    # Positive utility signals: AoE %, movement speed %, max rage, or shorter cooldown (< 0)
    pos_utils: list[str] = []
    for key, val in util.items():
        if key == "cooldown_delta" and val <= -0.05:
            pos_utils.append(f"CD {val:+.2f}s")
        elif key != "cooldown_delta" and val >= 1.0:
            pos_utils.append(f"{key} {val:+.1f}")

    # Trap warning: net negative on primary DPS/EHP (>= 5% loss) without compensating upside
    if (dps_p <= -5.0 or ehp_p <= -5.0) and dps_p < 2.0 and ehp_p < 2.0:
        parts = []
        if dps_p <= -5.0:
            parts.append(f"DPS {dps_p:+.1f}%")
        if ehp_p <= -5.0:
            parts.append(f"EHP {ehp_p:+.1f}%")
        suffix = f" (minor utility: {', '.join(pos_utils)})" if pos_utils else ""
        return (
            "trap_warning",
            f"Net negative primary impact ({', '.join(parts)}) "
            f"without compensating DPS/EHP upside{suffix}.",
        )

    # Clear DPS vs EHP tradeoff (meaningful gain on one axis, meaningful loss on the other)
    if (dps_p >= 2.0 and ehp_p <= -2.0) or (ehp_p >= 2.0 and dps_p <= -2.0):
        return (
            "tradeoff",
            f"Primary axis tradeoff: DPS {dps_p:+.1f}% vs EHP {ehp_p:+.1f}%.",
        )

    # Confirmed upgrade: positive DPS and/or EHP with no severe regression
    if (dps_p >= 0.5 or ehp_p >= 0.5) and dps_p > -2.0 and ehp_p > -5.0:
        gains = []
        if dps_p >= 0.5:
            gains.append(f"DPS {dps_p:+.1f}%")
        if ehp_p >= 0.5:
            gains.append(f"EHP {ehp_p:+.1f}%")
        if pos_utils:
            gains.extend(pos_utils)
        return ("confirmed_upgrade", f"Verified upgrade ({', '.join(gains)}).")

    # Pure utility/QoL upgrade with neutral DPS/EHP (e.g., Engineered Blaze +AoE, Battle Trance)
    if pos_utils and dps_p >= -1.0 and ehp_p >= -1.0:
        return ("confirmed_upgrade", f"Verified utility upgrade ({', '.join(pos_utils)}).")

    # Moderate negative or neutral/situational effect -> tradeoff
    if dps_p < -1.0 or ehp_p < -1.0:
        return (
            "tradeoff",
            f"Mild regression (DPS {dps_p:+.1f}%, EHP {ehp_p:+.1f}%) "
            "— situational QoL/AoE tradeoff.",
        )
    return (
        "tradeoff",
        f"Neutral primary PoB2 delta (DPS {dps_p:+.1f}%, EHP {ehp_p:+.1f}%) "
        "— situational or conditional effect.",
    )


PassiveAbEvaluator = Callable[[int], Mapping[str, Any]]
SupportAbEvaluator = Callable[[str, str], Mapping[str, Any]]


def _extract_pct_delta(before: float, after: float) -> float:
    if before <= 0.0:
        return 0.0
    return round((after - before) * 100.0 / before, 2)


def _selected_skill_dps(stats: Any) -> float:
    """Return the selected skill group's own DPS (player/minion), ignoring other FullDPS groups."""
    p = getattr(stats, "player_skill_dps", None)
    m = getattr(stats, "minion_skill_dps", None)
    if p is not None or m is not None:
        return max(float(p or 0.0), float(m or 0.0))
    comb = getattr(stats, "combined_dps", None)
    if comb is not None and float(comb) > 0.0:
        return float(comb)
    tot = getattr(stats, "total_dps", None)
    if tot is not None:
        return float(tot)
    return float(getattr(stats, "effective_dps", 0.0) or 0.0)


def _is_slot_absent_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        tok in msg
        for tok in ("unknown slot", "not found", "does not exist", "already absent", "no such slot")
    )


def _extract_effective_dps(stats_map: Mapping[str, Any], fallback: float = 0.0) -> float:
    """Prefer PoB2's EffectiveDPS (including Minion fallback), preserving 0.0 as valid."""
    eff = stats_map.get("EffectiveDPS")
    if eff is not None:
        return float(eff)
    full = stats_map.get("FullDPS")
    if full is not None and float(full) > 0.0:
        return float(full)
    comb = stats_map.get("CombinedDPS")
    if comb is not None and float(comb) > 0.0:
        return float(comb)
    tot = stats_map.get("TotalDPS")
    if tot is not None and float(tot) > 0.0:
        return float(tot)
    for key in ("FullDPS", "CombinedDPS", "TotalDPS"):
        if stats_map.get(key) is not None:
            return float(stats_map[key])
    return fallback


def _select_canonical_xml_groups(
    groups: Sequence[_ParsedXmlSkillGroup],
) -> dict[str, _ParsedXmlSkillGroup]:
    """Select one canonical enabled XML skill group per active skill."""
    selected: dict[str, _ParsedXmlSkillGroup] = {}
    for g in groups:
        prev = selected.get(g.active_skill)
        if prev is None:
            selected[g.active_skill] = g
            continue
        cur_rank = (g.is_main_group, len(g.supports), -g.group_index)
        prev_rank = (prev.is_main_group, len(prev.supports), -prev.group_index)
        if cur_rank > prev_rank:
            selected[g.active_skill] = g
    return selected


def _select_canonical_pob_groups(
    socket_groups: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, tuple[int, set[str], bool, bool]], str | None]:
    """Select one canonical enabled PoB2 skill group per active skill (case-insensitive key)."""
    best: dict[str, tuple[tuple[bool, int, int], int, set[str], str, bool, bool]] = {}
    main_skill: str | None = None
    for grp in socket_groups:
        if grp.get("enabled") is False:
            continue
        g_idx = int(grp.get("index") or 0)
        if g_idx <= 0:
            continue
        gems = [gm for gm in (grp.get("gems") or []) if isinstance(gm, Mapping)]
        active_name = str(grp.get("mainActiveSkillName") or "").strip()
        if not active_name:
            for gm in gems:
                if not gm.get("isSupport") and gm.get("enabled", True) is not False:
                    active_name = str(gm.get("name") or "").strip()
                    if active_name:
                        break
        if not active_name:
            continue
        supports = {
            str(gm.get("name") or "").strip()
            for gm in gems
            if gm.get("isSupport") and gm.get("enabled", True) is not False and gm.get("name")
        }
        is_main = bool(grp.get("isMainSkill"))
        include_in_full_dps = bool(grp.get("includeInFullDPS"))
        if is_main:
            main_skill = active_name
        rank = (is_main, len(supports), -g_idx)
        key = active_name.lower()
        prev = best.get(key)
        if prev is None or rank > prev[0]:
            best[key] = (rank, g_idx, supports, active_name, is_main, include_in_full_dps)
    return {k: (v[1], v[2], v[4], v[5]) for k, v in best.items()}, main_skill


def audit_heatmap_traps(
    compare_xml: str | Path,
    passive_heatmap: PassiveHeatmapReport,
    *,
    skill_population: SkillPopulationReport | None = None,
    min_adoption_pct: float = 20.0,
    max_passives: int = 12,
    max_supports: int = 8,
    service: BuildService | None = None,
    passive_evaluator: PassiveAbEvaluator | None = None,
    support_evaluator: SupportAbEvaluator | None = None,
    db_path: Path | None = None,
) -> HeatmapTrapAuditReport:
    """Evaluate top consensus passives & supports via PoB2 A/B to detect ladder traps."""
    if max_passives < 0:
        raise ValueError(f"max_passives must be >= 0, got {max_passives}")
    if max_supports < 0:
        raise ValueError(f"max_supports must be >= 0, got {max_supports}")

    xml_str = _resolve_compare_xml(compare_xml)
    if not xml_str:
        raise ValueError("compare_xml is required for trap detection")

    gd = _load_heatmap_gamedata(db_path)
    cur_parsed = _parse_pob2_xml_for_heatmap(xml_str, gd)

    # Candidate passives: notables and keystones with adoption >= min_adoption_pct not yet allocated
    passive_candidates = [
        node
        for node in sorted(
            [*passive_heatmap.top_notables, *passive_heatmap.keystones],
            key=lambda x: (-x.pct, x.node_id),
        )
        if node.pct >= min_adoption_pct and node.node_id not in cur_parsed.all_nodes
    ][:max_passives]

    baseline_dps: float | None = None
    baseline_ehp: float | None = None
    notes: list[str] = []
    owns_service = False
    eff_service = service
    scratch_slot = f"__heatmap_trap_{uuid.uuid4().hex[:8]}"
    prior_active_slot: str | None = None
    reserved_scratch_slot = False
    items: list[TrapAuditCandidate] = []

    use_pob_evaluators = passive_evaluator is None and support_evaluator is None
    selected_pob_groups: dict[str, tuple[int, set[str], bool, bool]] = {}
    pob_main_skill: str | None = None
    focused_skill_group: int | None = None

    try:
        if use_pob_evaluators:
            if eff_service is None:
                from poe2brain.pob.service import BuildService as _BuildService

                eff_service = _BuildService()
                owns_service = True

            # Require a valid list_slots() active-slot read before importing into a shared bridge.
            slot_info = eff_service.list_slots()
            if not isinstance(slot_info, Mapping):
                raise RuntimeError("Failed to inspect PoB2 slots before running trap audit")
            raw_active = slot_info.get("activeSlot")
            if isinstance(raw_active, str) and raw_active:
                prior_active_slot = raw_active
            existing_slots = {
                str(entry["slot"])
                for entry in (slot_info.get("slots") or [])
                if isinstance(entry, Mapping) and entry.get("slot")
            }
            while scratch_slot in existing_slots:
                scratch_slot = f"__heatmap_trap_{uuid.uuid4().hex[:8]}"

            # Register scratch-slot cleanup BEFORE load_build so partial imports still clean up.
            reserved_scratch_slot = True
            base_stats = eff_service.load_build(xml_str, slot=scratch_slot)
            baseline_dps = round(float(base_stats.effective_dps or 0.0), 2)
            baseline_ehp = round(float(base_stats.total_ehp or 0.0), 2)

            if skill_population is not None and max_supports > 0:
                insp = eff_service.inspect_build(scratch_slot)
                raw_groups = insp.get("skills", {}).get("socketGroups") or []
                selected_pob_groups, pob_main_skill = _select_canonical_pob_groups(raw_groups)

            def _pob_passive_eval(node_id: int) -> Mapping[str, Any]:
                assert eff_service is not None
                diff = eff_service.diff_passive_nodes(
                    add_node_ids=[node_id],
                    slot=scratch_slot,
                    include_path=False,
                    extra_fields=["AreaOfEffectMod"],
                )
                before = diff.get("before") if isinstance(diff.get("before"), Mapping) else {}
                after = diff.get("after") if isinstance(diff.get("after"), Mapping) else {}
                b_dps = _extract_effective_dps(
                    before, fallback=float(baseline_dps if baseline_dps is not None else 0.0)
                )
                a_dps = _extract_effective_dps(after, fallback=b_dps)
                b_ehp = (
                    float(before["TotalEHP"])
                    if before.get("TotalEHP") is not None
                    else float(baseline_ehp if baseline_ehp is not None else 0.0)
                )
                a_ehp = (
                    float(after["TotalEHP"])
                    if after.get("TotalEHP") is not None
                    else b_ehp
                )
                util: dict[str, float] = {}
                for raw_key, out_key in (
                    ("Evasion", "evasion_delta_pct"),
                    ("EffectiveMovementSpeedMod", "movement_speed_delta_pct"),
                    ("AreaOfEffectMod", "aoe_delta_pct"),
                ):
                    b_raw = before.get(raw_key)
                    a_raw = after.get(raw_key)
                    if b_raw is not None and a_raw is not None:
                        b_val, a_val = float(b_raw), float(a_raw)
                        if b_val > 0.0 and abs(a_val - b_val) > 1e-6:
                            util[out_key] = _extract_pct_delta(b_val, a_val)
                return {
                    "dps_delta": round(a_dps - b_dps, 2),
                    "dps_delta_pct": _extract_pct_delta(b_dps, a_dps),
                    "ehp_delta": round(a_ehp - b_ehp, 2),
                    "ehp_delta_pct": _extract_pct_delta(b_ehp, a_ehp),
                    "utility_deltas": util,
                }

            def _pob_support_eval(
                skill_name: str,
                support_name: str,
                *,
                group_index: int | None = None,
            ) -> Mapping[str, Any]:
                nonlocal focused_skill_group
                assert eff_service is not None
                matched = selected_pob_groups.get(skill_name.lower())
                g_idx = group_index if group_index is not None else (
                    matched[0] if matched is not None else None
                )
                if g_idx is None:
                    return {
                        "dps_delta": 0.0,
                        "dps_delta_pct": 0.0,
                        "ehp_delta": 0.0,
                        "ehp_delta_pct": 0.0,
                    }
                is_main = matched[2] if matched is not None else True
                in_full_dps = matched[3] if matched is not None else False
                measure_selected_skill = False
                if in_full_dps:
                    if focused_skill_group is not None:
                        eff_service.load_build(xml_str, slot=scratch_slot)
                        focused_skill_group = None
                    scope_note = "measured on build EffectiveDPS"
                elif is_main:
                    if focused_skill_group is not None:
                        eff_service.load_build(xml_str, slot=scratch_slot)
                        focused_skill_group = None
                    measure_selected_skill = True
                    scope_note = f"measured on {skill_name} (group #{g_idx})"
                else:
                    if focused_skill_group != g_idx:
                        try:
                            eff_service.load_build(
                                xml_str, slot=scratch_slot, skill_group=g_idx
                            )
                            focused_skill_group = g_idx
                            measure_selected_skill = True
                            scope_note = f"measured on {skill_name} (group #{g_idx})"
                        except Exception as focus_exc:
                            # Always re-establish unfocused baseline before aggregate fallback.
                            try:
                                eff_service.load_build(xml_str, slot=scratch_slot)
                                focused_skill_group = None
                            except Exception as restore_exc:
                                raise RuntimeError(
                                    f"Focus failed ({focus_exc}) and baseline restore failed "
                                    f"({restore_exc})"
                                ) from restore_exc
                            measure_selected_skill = False
                            scope_note = (
                                "measured on aggregate build EffectiveDPS (non-FullDPS skill)"
                            )
                    else:
                        measure_selected_skill = True
                        scope_note = f"measured on {skill_name} (group #{g_idx})"
                from poe2brain.models.builds import GemEdit

                report = eff_service.what_if(
                    slot=scratch_slot,
                    gem_edits=[
                        GemEdit(
                            skill_group=g_idx,
                            gem=support_name,
                            op="add_support",
                        )
                    ],
                )
                if (
                    measure_selected_skill
                    and getattr(report, "baseline_stats", None) is not None
                    and getattr(report, "after_stats", None) is not None
                ):
                    b_sk = _selected_skill_dps(report.baseline_stats)
                    a_sk = _selected_skill_dps(report.after_stats)
                    dps_delta = round(a_sk - b_sk, 2)
                    dps_delta_pct = _extract_pct_delta(b_sk, a_sk)
                else:
                    dps_delta = round(float(report.effective_dps_delta), 2)
                    dps_delta_pct = round(float(report.effective_dps_pct), 2)
                return {
                    "dps_delta": dps_delta,
                    "dps_delta_pct": dps_delta_pct,
                    "ehp_delta": round(float(report.total_ehp_delta), 2),
                    "ehp_delta_pct": round(float(report.total_ehp_pct), 2),
                    "utility_deltas": {},
                    "scope_note": scope_note,
                }

            passive_evaluator = _pob_passive_eval

            def _bound_pob_support_eval(
                sk: str, sup: str, gidx: int | None
            ) -> Mapping[str, Any]:
                return _pob_support_eval(sk, sup, group_index=gidx)

            pob_support_eval_bound: Callable[[str, str, int | None], Mapping[str, Any]] | None = (
                _bound_pob_support_eval
            )
        else:
            pob_support_eval_bound = None

        # Candidate supports: select from ONE canonical group per skill so candidate detection
        # and PoB2 simulation always target the exact same skill group.
        support_candidates: list[tuple[str, SupportGemAdoption, int | None]] = []
        if skill_population is not None and max_supports > 0:
            if use_pob_evaluators and selected_pob_groups:
                ordered_skills = sorted(
                    [
                        e
                        for e in skill_population.skills
                        if e.skill_name.lower() in selected_pob_groups
                    ],
                    key=lambda e: (
                        (pob_main_skill is None)
                        or (e.skill_name.lower() != pob_main_skill.lower()),
                        -e.pct,
                    ),
                )
                for sk_entry in ordered_skills:
                    g_idx, cur_sups, _, _ = selected_pob_groups[sk_entry.skill_name.lower()]
                    cur_sups_low = {s.lower() for s in cur_sups}
                    for sup in sk_entry.supports:
                        if sup.pct >= min_adoption_pct and sup.name.lower() not in cur_sups_low:
                            support_candidates.append((sk_entry.skill_name, sup, g_idx))
                            if len(support_candidates) >= max_supports:
                                break
                    if len(support_candidates) >= max_supports:
                        break
            else:
                cur_kept, _ = _filter_effective_skill_groups(cur_parsed.skill_groups)
                canonical_xml = _select_canonical_xml_groups(cur_kept)
                main_skill = next(
                    (g.active_skill for g in canonical_xml.values() if g.is_main_group),
                    None,
                )
                ordered_skills = sorted(
                    [e for e in skill_population.skills if e.skill_name in canonical_xml],
                    key=lambda e: (e.skill_name != main_skill, -e.pct),
                )
                for sk_entry in ordered_skills:
                    grp = canonical_xml[sk_entry.skill_name]
                    cur_sups_low = {s.lower() for s in grp.supports}
                    for sup in sk_entry.supports:
                        if sup.pct >= min_adoption_pct and sup.name.lower() not in cur_sups_low:
                            support_candidates.append((sk_entry.skill_name, sup, grp.group_index))
                            if len(support_candidates) >= max_supports:
                                break
                    if len(support_candidates) >= max_supports:
                        break

        if passive_evaluator is not None:
            for node in passive_candidates:
                try:
                    ev = passive_evaluator(node.node_id)
                except Exception as exc:
                    notes.append(f"Skipped passive {node.name} ({node.node_id}): {exc}")
                    continue
                dps_d = ev.get("dps_delta")
                dps_p = ev.get("dps_delta_pct")
                ehp_d = ev.get("ehp_delta")
                ehp_p = ev.get("ehp_delta_pct")
                util = dict(ev.get("utility_deltas") or {})
                verdict, reason = classify_ab_verdict(
                    dps_delta_pct=dps_p,
                    ehp_delta_pct=ehp_p,
                    utility_deltas=util,
                )
                items.append(
                    TrapAuditCandidate(
                        kind="passive",
                        name=node.name,
                        node_id=node.node_id,
                        adoption_pct=node.pct,
                        dps_delta=float(dps_d) if dps_d is not None else None,
                        dps_delta_pct=float(dps_p) if dps_p is not None else None,
                        ehp_delta=float(ehp_d) if ehp_d is not None else None,
                        ehp_delta_pct=float(ehp_p) if ehp_p is not None else None,
                        utility_deltas={str(k): float(v) for k, v in util.items()},
                        verdict=verdict,
                        reason=reason,
                    )
                )

        if pob_support_eval_bound is not None or support_evaluator is not None:
            for skill_name, sup, g_idx in support_candidates:
                try:
                    if pob_support_eval_bound is not None:
                        ev = pob_support_eval_bound(skill_name, sup.name, g_idx)
                    else:
                        assert support_evaluator is not None
                        ev = support_evaluator(skill_name, sup.name)
                except Exception as exc:
                    notes.append(f"Skipped support {sup.name} on {skill_name}: {exc}")
                    continue
                dps_d = ev.get("dps_delta")
                dps_p = ev.get("dps_delta_pct")
                ehp_d = ev.get("ehp_delta")
                ehp_p = ev.get("ehp_delta_pct")
                util = dict(ev.get("utility_deltas") or {})
                verdict, reason = classify_ab_verdict(
                    dps_delta_pct=dps_p,
                    ehp_delta_pct=ehp_p,
                    utility_deltas=util,
                )
                scope_note = str(ev.get("scope_note") or "").strip()
                if scope_note:
                    reason = f"{reason} [{scope_note}]"
                items.append(
                    TrapAuditCandidate(
                        kind="support",
                        name=sup.name,
                        skill_name=skill_name,
                        adoption_pct=sup.pct,
                        dps_delta=float(dps_d) if dps_d is not None else None,
                        dps_delta_pct=float(dps_p) if dps_p is not None else None,
                        ehp_delta=float(ehp_d) if ehp_d is not None else None,
                        ehp_delta_pct=float(ehp_p) if ehp_p is not None else None,
                        utility_deltas={str(k): float(v) for k, v in util.items()},
                        verdict=verdict,
                        reason=reason,
                    )
                )
    finally:
        if eff_service is not None:
            if reserved_scratch_slot:
                try:
                    if prior_active_slot and prior_active_slot != scratch_slot:
                        eff_service.bridge.call(
                            "switch_slot",
                            {"slot": prior_active_slot, "createIfMissing": False},
                        )
                except Exception:
                    pass
                should_delete = True
                try:
                    post_info = eff_service.list_slots()
                    post_entries = (
                        post_info.get("slots") if isinstance(post_info, Mapping) else None
                    )
                    if isinstance(post_entries, list):
                        present = {
                            str(e["slot"])
                            for e in post_entries
                            if isinstance(e, Mapping) and e.get("slot")
                        }
                        should_delete = scratch_slot in present
                except Exception:
                    should_delete = True
                if should_delete:
                    try:
                        eff_service.delete_slot(scratch_slot)
                    except Exception as del_exc:
                        if not _is_slot_absent_error(del_exc):
                            _logger.warning(
                                "Failed to clean up trap audit scratch slot %s: %s",
                                scratch_slot,
                                del_exc,
                            )
                            notes.append(
                                f"Cleanup warning for scratch slot {scratch_slot}: {del_exc}"
                            )
            if owns_service:
                eff_service.close()

    return HeatmapTrapAuditReport(
        min_adoption_pct=min_adoption_pct,
        baseline_dps=baseline_dps,
        baseline_ehp=baseline_ehp,
        evaluated_count=len(items),
        items=items,
        confirmed_upgrades=[i for i in items if i.verdict == "confirmed_upgrade"],
        tradeoffs=[i for i in items if i.verdict == "tradeoff"],
        trap_warnings=[i for i in items if i.verdict == "trap_warning"],
        notes=notes,
    )


# ---------------------------------------------------------------------------
# Markdown Renderer
# ---------------------------------------------------------------------------


def render_heatmap_markdown(
    passive_heatmap: PassiveHeatmapReport,
    skill_population: SkillPopulationReport | None = None,
    trap_audit: HeatmapTrapAuditReport | None = None,
    *,
    top_k: int = 20,
) -> str:
    """Render a crisp, scannable Markdown report for heatmap, skills, compare diff, and traps."""
    lines: list[str] = [
        f"# poe.ninja Passive & Skill Heatmap (n={passive_heatmap.sample_size})",
        "",
        (
            f"- **Points Avg**: Total `{passive_heatmap.points_avg}` | "
            f"Shared `{passive_heatmap.shared_points_avg}` | "
            f"WS1 `{passive_heatmap.ws1_points_avg}` | "
            f"WS2 `{passive_heatmap.ws2_points_avg}`"
        ),
    ]
    if passive_heatmap.coverage is not None:
        cov = passive_heatmap.coverage
        lines.append(
            f"- **Top-{cov.top_n} Notable Coverage**: `{cov.matched_count}/{cov.total_considered}` "
            f"(`{cov.coverage_pct:.1f}%` unweighted, `{cov.weighted_coverage_pct:.1f}%` weighted)"
        )
    lines.append("")

    if passive_heatmap.top_notables:
        lines.extend(
            [
                "## Top Notables",
                "| Rank | Node ID | Name | Adoption | Shared | WS1 | WS2 | Role |",
                "|---:|---:|---|---:|---:|---:|---:|---|",
            ]
        )
        for rank, node in enumerate(passive_heatmap.top_notables[:top_k], start=1):
            lines.append(
                f"| {rank} | `{node.node_id}` | {node.name} | {node.pct:.1f}% ({node.count}) | "
                f"{node.shared_pct:.1f}% | {node.ws1_pct:.1f}% | {node.ws2_pct:.1f}% | "
                f"`{node.dominant_role}` |"
            )
        lines.append("")

    if passive_heatmap.ascendancy_nodes:
        lines.extend(
            [
                "## Ascendancy Nodes",
                "| Node ID | Name | Adoption |",
                "|---:|---|---:|",
            ]
        )
        for node in passive_heatmap.ascendancy_nodes[:top_k]:
            lines.append(f"| `{node.node_id}` | {node.name} | {node.pct:.1f}% ({node.count}) |")
        lines.append("")

    if passive_heatmap.anoints:
        lines.extend(
            [
                "## Top Amulet Anoints",
                "| Notable | Adoption |",
                "|---|---:|",
            ]
        )
        for an in passive_heatmap.anoints[:10]:
            lines.append(f"| {an.name} | {an.pct:.1f}% ({an.count}) |")
        lines.append("")

    if passive_heatmap.jewel_sockets:
        lines.extend(
            [
                "## Jewel Sockets",
                "| Socket ID | Adoption | Top Jewels |",
                "|---:|---:|---|",
            ]
        )
        for sock in passive_heatmap.jewel_sockets[:10]:
            top_j = ", ".join(f"{j['jewel']}x{j['count']}" for j in sock.top_jewels[:3])
            lines.append(f"| `{sock.node_id}` | {sock.pct:.1f}% ({sock.count}) | {top_j} |")
        lines.append("")

    if passive_heatmap.missing_high_consensus:
        lines.extend(
            [
                f"## Missing High-Consensus Nodes (>= {passive_heatmap.min_consensus_pct:.0f}%)",
                "| Node ID | Name | Kind | Adoption | Role |",
                "|---:|---|---|---:|---|",
            ]
        )
        for node in passive_heatmap.missing_high_consensus[:top_k]:
            lines.append(
                f"| `{node.node_id}` | {node.name} | `{node.kind}` | "
                f"{node.pct:.1f}% | `{node.dominant_role}` |"
            )
        lines.append("")

    if passive_heatmap.low_adoption_bloat:
        lines.extend(
            [
                f"## Low-Adoption / Bloat Nodes (<= {passive_heatmap.max_bloat_pct:.0f}%)",
                "| Node ID | Name | Kind | Adoption | Current Role |",
                "|---:|---|---|---:|---|",
            ]
        )
        for node in passive_heatmap.low_adoption_bloat[:top_k]:
            role_s = node.current_build_role or "-"
            lines.append(
                f"| `{node.node_id}` | {node.name} | `{node.kind}` | "
                f"{node.pct:.1f}% | `{role_s}` |"
            )
        lines.append("")

    if skill_population is not None and skill_population.skills:
        lines.extend(
            [
                "## Skill & Support Gem Population",
                "| Skill | Kind | Adoption | Avg Links | Top Supports |",
                "|---|---|---:|---:|---|",
            ]
        )
        for sk in skill_population.skills[:top_k]:
            top_sups = ", ".join(f"{s.name} ({s.pct:.0f}%)" for s in sk.supports[:5])
            lines.append(
                f"| {sk.skill_name} | `{sk.gem_kind}` | {sk.pct:.1f}% ({sk.count}) | "
                f"{sk.avg_links:.1f} | {top_sups or '-'} |"
            )
        lines.append("")
        if skill_population.skill_slot_check is not None:
            sc = skill_population.skill_slot_check
            status = "OVERFLOW" if sc.overflow > 0 else "OK"
            lines.append(
                f"- **Skill-Gem Slot Check**: `{sc.slots_used}/{sc.slot_budget}` ({status})"
                + (f" — {sc.warning}" if sc.warning else "")
            )
            lines.append("")

    if trap_audit is not None:
        lines.append("## PoB2 A/B Consensus Trap Audit")
        if trap_audit.items:
            lines.extend(
                [
                    "| Kind | Candidate | Adoption | DPS Delta | EHP Delta | Verdict | Reason |",
                    "|---|---|---:|---:|---:|---|---|",
                ]
            )
            for item in trap_audit.items:
                dps_s = f"{item.dps_delta_pct:+.1f}%" if item.dps_delta_pct is not None else "-"
                ehp_s = f"{item.ehp_delta_pct:+.1f}%" if item.ehp_delta_pct is not None else "-"
                label = f"{item.name} ({item.skill_name})" if item.skill_name else item.name
                lines.append(
                    f"| `{item.kind}` | {label} | {item.adoption_pct:.1f}% | {dps_s} | {ehp_s} | "
                    f"**{item.verdict}** | {item.reason} |"
                )
            lines.append("")
        elif not trap_audit.notes:
            lines.append("- No eligible candidates.")
            lines.append("")
        if trap_audit.notes:
            lines.append("### Verification Notes")
            for note in trap_audit.notes:
                lines.append(f"- {note}")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"
