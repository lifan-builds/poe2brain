# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Standalone & PoB2 passive skill tree JSON/Lua resolution and SQLite row builders."""

from __future__ import annotations

import gzip
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from poe2brain.knowledge.tree import parse_lua_table

from .ee2_parsers import _download_if_missing, clean_ggg_markup

_TREE_DIR_VERSION_RE = re.compile(r"^(\d+)_(\d+)(?:_(\d+))?$")
_FILE_VERSION_RE = re.compile(r"(?:tree|passive[_-]?skill[_-]?tree)[_-]?(\d+)[._](\d+)", re.I)
_GGG_EMOTION_PREFIX_RE = re.compile(
    r"^(?:(?:Diluted|Potent|Concentrated)\s*)?(?:Liquid|Distilled)\s*", re.I
)
_COOLDOWN_SEC_RE = re.compile(r"(\d+(?:\.\d+)?)\s*s\b", re.I)

GGG_SKILLTREE_EXPORT_REPO: str = "grindinggear/poe2-skilltree-export"
GGG_SKILLTREE_EXPORT_TAG: str = "1.0.0"
GGG_SKILLTREE_EXPORT_URL: str = (
    f"https://raw.githubusercontent.com/{GGG_SKILLTREE_EXPORT_REPO}/"
    f"{GGG_SKILLTREE_EXPORT_TAG}/data.json"
)

AUTO_TREE_JSON_FILENAMES: tuple[str, ...] = (
    "tree_1_0.json",
    "passive_skill_tree.json",
    "passive_skill_tree_1_0.json",
)

# Fallback class mapping for PoE2 1.0 Ascendancies when a standalone tree JSON omits `classes`.
_FALLBACK_ASCENDANCY_CLASS: dict[str, str] = {
    "the knight": "Duelist",
    "knight": "Duelist",
    "the master at arms": "Duelist",
    "master at arms": "Duelist",
    "master-at-arms": "Duelist",
    "the assassin": "Shadow",
    "assassin": "Shadow",
    "the infiltrator": "Shadow",
    "infiltrator": "Shadow",
}


@dataclass(frozen=True, slots=True)
class ResolvedTreeSource:
    """Resolved passive tree file and provenance metadata for `sync_gamedata.py`."""

    path: Path | None
    tree_version: str
    pob2_tree_version: str
    tree_source: str


def ensure_ggg_skilltree_cache(
    cache_root: Path,
    *,
    tag: str = GGG_SKILLTREE_EXPORT_TAG,
    url: str | None = None,
) -> Path:
    """Download official GGG `poe2-skilltree-export` `data.json` into `cache_root/tree/`."""
    nums = re.findall(r"\d+", tag)
    ver_slug = f"{int(nums[0])}_{int(nums[1])}" if len(nums) >= 2 else "1_0"
    dest = cache_root / "tree" / f"tree_{ver_slug}.json"
    dl_url = url or (
        f"https://raw.githubusercontent.com/{GGG_SKILLTREE_EXPORT_REPO}/{tag}/data.json"
    )
    return _download_if_missing(dl_url, dest)


def _parse_version_tuple(ver: str) -> tuple[int, ...] | None:
    m = _TREE_DIR_VERSION_RE.match(ver.strip())
    if not m:
        return None
    return tuple(int(p) for p in m.groups() if p is not None)


def discover_pob2_tree_data(
    pob_data_dir: Path,
) -> tuple[tuple[int, ...] | None, str | None, Path | None]:
    """Find the newest numeric `TreeData/<ver>/(tree.json|tree.lua)` under PoB2's `src/` dir."""
    tree_root = pob_data_dir.parent / "TreeData"
    if not tree_root.is_dir():
        return None, None, None

    candidates: list[tuple[tuple[int, ...], str, Path]] = []
    for child in tree_root.iterdir():
        if not child.is_dir():
            continue
        ver_tuple = _parse_version_tuple(child.name)
        if ver_tuple is None:
            continue
        tj = child / "tree.json"
        tl = child / "tree.lua"
        if tj.is_file():
            candidates.append((ver_tuple, child.name, tj))
        elif tl.is_file():
            candidates.append((ver_tuple, child.name, tl))

    if not candidates:
        return None, None, None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0]


def find_cached_standalone_tree_json(
    cache_dir: Path | None,
    *,
    bundled_dir: Path | None = None,
) -> Path | None:
    """Auto-detect a standalone 1.0 passive tree JSON in cache (or optional bundled dir)."""
    search_paths: list[Path] = []
    if cache_dir is not None:
        for fname in AUTO_TREE_JSON_FILENAMES:
            search_paths.append(cache_dir / fname)
        tree_subdir = cache_dir / "tree"
        for fname in (*AUTO_TREE_JSON_FILENAMES, "tree.json"):
            search_paths.append(tree_subdir / fname)
        repoe_subdir = cache_dir / "repoe"
        for fname in AUTO_TREE_JSON_FILENAMES:
            search_paths.append(repoe_subdir / fname)
    if bundled_dir is not None:
        for fname in AUTO_TREE_JSON_FILENAMES:
            search_paths.append(bundled_dir / fname)

    for cand in search_paths:
        if cand.is_file() and cand.stat().st_size > 2:
            return cand.resolve()
    return None


def _infer_version_from_path(path: Path, default: str = "1_0") -> str:
    m = _FILE_VERSION_RE.search(path.name)
    if m:
        return f"{int(m.group(1))}_{int(m.group(2))}"
    if _TREE_DIR_VERSION_RE.match(path.parent.name):
        return path.parent.name
    return default


def _infer_version_from_payload(payload: Mapping[str, Any], fallback: str) -> str:
    for key in ("tree_version", "version", "patch"):
        raw = payload.get(key)
        if isinstance(raw, str) and raw.strip():
            nums = re.findall(r"\d+", raw)
            if len(nums) >= 2:
                return f"{int(nums[0])}_{int(nums[1])}"
    return fallback


def resolve_passive_tree_source(
    pob_data_dir: Path,
    *,
    cache_dir: Path | None = None,
    tree_json: Path | None = None,
    bundled_dir: Path | None = None,
) -> ResolvedTreeSource:
    """Resolve passive tree source with Day-0 decoupling and automatic PoB2 1_0 preference.

    Priority:
    1. Explicit `--tree-json <path>` CLI override.
    2. Upstream PoB2 `TreeData/<ver>` when `ver >= 1_0` (auto-preferred once PoB2 ships 1.0!).
    3. Auto-detected standalone JSON in `cache_dir` (`tree_1_0.json` / `passive_skill_tree.json`).
    4. Fallback to earlier local PoB2 `TreeData/<ver>` (e.g. `0_5`).
    5. Empty `"none"` when neither TreeData nor standalone JSON is present.
    """
    pob_ver_tuple, pob_ver_str, pob_path = discover_pob2_tree_data(pob_data_dir)
    pob2_tree_version = pob_ver_str or "none"

    if tree_json is not None:
        explicit = tree_json.expanduser()
        if not explicit.is_file():
            raise FileNotFoundError(f"Standalone passive tree JSON not found: {explicit}")
        eff_ver = _infer_version_from_path(explicit, default="1_0")
        return ResolvedTreeSource(
            path=explicit.resolve(),
            tree_version=eff_ver,
            pob2_tree_version=pob2_tree_version,
            tree_source=f"standalone_json:{explicit.name}",
        )

    if pob_ver_tuple is not None and pob_ver_tuple >= (1, 0) and pob_path is not None:
        return ResolvedTreeSource(
            path=pob_path.resolve(),
            tree_version=pob_ver_str or "1_0",
            pob2_tree_version=pob2_tree_version,
            tree_source=f"pob2:TreeData/{pob_ver_str}",
        )

    cached = find_cached_standalone_tree_json(cache_dir, bundled_dir=bundled_dir)
    if cached is not None:
        eff_ver = _infer_version_from_path(cached, default="1_0")
        return ResolvedTreeSource(
            path=cached,
            tree_version=eff_ver,
            pob2_tree_version=pob2_tree_version,
            tree_source=f"cache_json:{cached.name}",
        )

    if pob_path is not None and pob_ver_str is not None:
        return ResolvedTreeSource(
            path=pob_path.resolve(),
            tree_version=pob_ver_str,
            pob2_tree_version=pob2_tree_version,
            tree_source=f"pob2:TreeData/{pob_ver_str}",
        )

    return ResolvedTreeSource(
        path=None,
        tree_version="none",
        pob2_tree_version=pob2_tree_version,
        tree_source="none",
    )


def load_tree_payload(tree_path: Path) -> dict[str, Any]:
    """Load a standalone GGG or PoB2 passive tree file (`.json`, `.json.gz`, `.lua`, `.lua.gz`)."""
    suffixes = [s.lower() for s in tree_path.suffixes]
    if suffixes[-2:] == [".json", ".gz"]:
        with gzip.open(tree_path, "rt", encoding="utf-8", errors="replace") as gz:
            raw = json.loads(gz.read())
    elif suffixes[-2:] == [".lua", ".gz"]:
        with gzip.open(tree_path, "rt", encoding="utf-8", errors="replace") as gz:
            raw = parse_lua_table(gz.read())
    elif tree_path.suffix.lower() == ".json":
        raw = json.loads(tree_path.read_text(encoding="utf-8", errors="replace"))
    elif tree_path.suffix.lower() == ".lua":
        raw = parse_lua_table(tree_path.read_text(encoding="utf-8", errors="replace"))
    else:
        raise ValueError(f"Unsupported passive tree file format: {tree_path}")

    if not isinstance(raw, Mapping):
        raise ValueError(f"Expected mapping root in passive tree file: {tree_path}")

    # Unwrap GGG web export wrappers (`{"passiveSkillTreeData": {"nodes": ...}}`) when present.
    if "nodes" not in raw:
        for wrapper_key in ("passiveSkillTreeData", "treeData", "data", "tree"):
            nested = raw.get(wrapper_key)
            if isinstance(nested, Mapping) and "nodes" in nested:
                return dict(nested)
    return dict(raw)


def _normalize_text_list(raw: Any, *, split_newlines: bool = False) -> list[str]:
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, (list, tuple)):
        items = [str(item) for item in raw]
    else:
        return []

    out: list[str] = []
    for item in items:
        cleaned = clean_ggg_markup(item)
        if not cleaned:
            continue
        if split_newlines and "\n" in cleaned:
            for part in cleaned.split("\n"):
                p = part.strip()
                if p:
                    out.append(p)
        else:
            out.append(cleaned)
    return out


def _normalize_emotion_token(raw: str) -> str:
    clean = str(raw or "").strip()
    if not clean:
        return ""
    stripped = _GGG_EMOTION_PREFIX_RE.sub("", clean).strip()
    return stripped or clean


def _extract_connections(node: Mapping[str, Any], node_id: str) -> list[str]:
    neighbors: set[str] = set()
    for key in ("connections", "out", "in"):
        entries = node.get(key)
        if not isinstance(entries, (list, tuple)):
            continue
        for entry in entries:
            if isinstance(entry, Mapping):
                raw_cid = entry.get("id")
                if raw_cid is None:
                    raw_cid = entry.get("to")
            else:
                raw_cid = entry
            if raw_cid is None:
                continue
            cid = str(raw_cid).strip()
            if cid and cid != "root" and cid != node_id:
                neighbors.add(cid)
    return sorted(neighbors, key=lambda x: (0, int(x)) if x.isdigit() else (1, x))


def _resolve_skill_override(
    skill_overrides: Mapping[str, Any], override_id: Any
) -> Mapping[str, Any] | None:
    if not isinstance(skill_overrides, Mapping):
        return None
    raw = skill_overrides.get(str(override_id))
    if isinstance(raw, list) and raw:
        raw = raw[0]
    return raw if isinstance(raw, Mapping) else None


def _granted_skill_name(node: Mapping[str, Any]) -> str | None:
    gs = node.get("grantedSkill")
    if isinstance(gs, Mapping):
        nm = clean_ggg_markup(str(gs.get("baseType") or gs.get("typeLine") or "")).strip()
        return nm or None
    return None


@dataclass(slots=True)
class _ParsedClassContext:
    class_by_index: dict[int, str]
    released_classes: set[str]
    asc_to_class: dict[str, str]
    asc_id_to_name: dict[str, str]
    asc_id_to_class: dict[str, str]
    unreleased_asc_ids: set[str]
    has_named_ascendancy_ids: bool
    node_options_by_id: dict[str, dict[str, dict[str, Any]]]
    asc_override_notables: list[tuple[str, str, str, str, Mapping[str, Any]]]
    class_specs: list[dict[str, Any]]


def _build_class_context(tree_payload: Mapping[str, Any]) -> _ParsedClassContext:
    class_by_index: dict[int, str] = {}
    released_classes: set[str] = set()
    asc_to_class: dict[str, str] = dict(_FALLBACK_ASCENDANCY_CLASS)
    asc_id_to_name: dict[str, str] = {}
    asc_id_to_class: dict[str, str] = {}
    unreleased_asc_ids: set[str] = set()
    node_options_by_id: dict[str, dict[str, dict[str, Any]]] = {}
    asc_override_notables: list[tuple[str, str, str, str, Mapping[str, Any]]] = []
    class_specs: list[dict[str, Any]] = []

    raw_classes = tree_payload.get("classes") or []
    if isinstance(raw_classes, Mapping):
        class_iter = list(raw_classes.values())
    elif isinstance(raw_classes, list):
        class_iter = raw_classes
    else:
        class_iter = []

    raw_nodes = tree_payload.get("nodes")
    nodes_map: Mapping[str, Any] = raw_nodes if isinstance(raw_nodes, Mapping) else {}
    skill_overrides = tree_payload.get("skillOverrides")
    so_map: Mapping[str, Any] = skill_overrides if isinstance(skill_overrides, Mapping) else {}

    any_class_has_asc = any(
        isinstance(c, Mapping) and bool(c.get("ascendancies")) for c in class_iter
    )

    # First pass: index class names, released status, ascendancy id -> name/class maps.
    for idx, c_entry in enumerate(class_iter):
        if not isinstance(c_entry, Mapping):
            continue
        cname = str(c_entry.get("name") or "").strip()
        if not cname:
            continue
        raw_ascs = c_entry.get("ascendancies") or []
        named_ascs = [
            a for a in raw_ascs if isinstance(a, Mapping) and str(a.get("name") or "").strip()
        ]
        # Skip unreleased classes (e.g. Marauder/Templar in GGG 1.0.0 with ascendancies=[])
        if any_class_has_asc and not named_ascs:
            continue

        released_classes.add(cname)
        class_by_index[idx] = cname
        int_id = c_entry.get("integerId")
        if isinstance(int_id, int):
            class_by_index[int_id] = cname

        for asc in raw_ascs:
            if not isinstance(asc, Mapping):
                continue
            aid_raw = str(asc.get("internalId") or asc.get("id") or "").strip()
            aname = str(asc.get("name") or "").strip()
            if not aname:
                if aid_raw:
                    unreleased_asc_ids.add(aid_raw)
                continue
            if aid_raw:
                asc_id_to_name[aid_raw] = aname
                asc_id_to_class[aid_raw] = cname
            for field in ("name", "id", "internalId"):
                val = str(asc.get(field) or "").strip()
                if not val:
                    continue
                low = val.lower()
                asc_to_class[low] = cname
                if low.startswith("the "):
                    asc_to_class[low.removeprefix("the ").strip()] = cname
                else:
                    asc_to_class[f"the {low}"] = cname

    # Second pass: resolve overridePairs (class starts + replacement ascendancies like Abyssal Lich)
    # and build clean `passive_tree_classes` metadata.
    replaces_by_asc: dict[str, str] = {}
    replaced_by_asc: dict[str, str] = {}
    for c_entry in class_iter:
        if not isinstance(c_entry, Mapping):
            continue
        cname = str(c_entry.get("name") or "").strip()
        if not cname or cname not in released_classes:
            continue

        cls_ov_pairs = c_entry.get("overridePairs")
        if isinstance(cls_ov_pairs, Mapping) and so_map:
            for base_nid, ov_nid in cls_ov_pairs.items():
                ov = _resolve_skill_override(so_map, ov_nid)
                if ov is None:
                    continue
                ov_stats = _normalize_text_list(ov.get("stats"), split_newlines=True)
                node_options_by_id.setdefault(str(base_nid), {})[cname] = {
                    "id": int(ov.get("skill") or ov_nid) if str(ov_nid).isdigit() else ov_nid,
                    "name": clean_ggg_markup(str(ov.get("name") or "")).strip(),
                    "stats": ov_stats,
                }

        for asc in c_entry.get("ascendancies") or ():
            if not isinstance(asc, Mapping):
                continue
            aname = str(asc.get("name") or "").strip()
            if not aname:
                continue
            if asc.get("replace"):
                rep = str(asc["replace"]).strip()
                replaces_by_asc[aname] = rep
                replaced_by_asc[rep] = aname
            if asc.get("replaceBy"):
                rep_by = str(asc["replaceBy"]).strip()
                replaced_by_asc[aname] = rep_by
                replaces_by_asc[rep_by] = aname

            asc_ov_pairs = asc.get("overridePairs")
            if isinstance(asc_ov_pairs, Mapping) and so_map:
                target_asc_names: set[str] = set()
                for base_nid, ov_nid in asc_ov_pairs.items():
                    base_node = nodes_map.get(str(base_nid))
                    if isinstance(base_node, Mapping):
                        b_aid = str(base_node.get("ascendancyId") or "").strip()
                        b_aname = str(
                            base_node.get("ascendancyName") or ""
                        ).strip() or asc_id_to_name.get(b_aid, "")
                        if b_aname and b_aname != aname:
                            target_asc_names.add(b_aname)
                    ov = _resolve_skill_override(so_map, ov_nid)
                    if ov is None:
                        continue
                    ov_stats = _normalize_text_list(ov.get("stats"), split_newlines=True)
                    gname = _granted_skill_name(ov)
                    if gname and not any(gname.lower() in s.lower() for s in ov_stats):
                        ov_stats.append(f"Grants Skill: {gname}")
                    ov_name = clean_ggg_markup(str(ov.get("name") or "")).strip()
                    ov_id_str = str(ov.get("skill") or ov_nid).strip()
                    node_options_by_id.setdefault(str(base_nid), {})[aname] = {
                        "id": int(ov_id_str) if ov_id_str.isdigit() else ov_id_str,
                        "name": ov_name,
                        "ascendancyName": aname,
                        "stats": ov_stats,
                    }
                    if ov.get("isNotable") and ov_name:
                        asc_override_notables.append((ov_id_str, str(base_nid), cname, aname, ov))
                if len(target_asc_names) == 1 and aname not in replaces_by_asc:
                    base_asc = next(iter(target_asc_names))
                    replaces_by_asc[aname] = base_asc
                    replaced_by_asc[base_asc] = aname

    out_cls_idx = 0
    for idx, c_entry in enumerate(class_iter):
        if not isinstance(c_entry, Mapping):
            continue
        cname = str(c_entry.get("name") or "").strip()
        if not cname or cname not in released_classes:
            continue
        int_id = c_entry.get("integerId")
        cid = int(int_id) if isinstance(int_id, int) else idx
        asc_entries: list[dict[str, Any]] = []
        for asc in c_entry.get("ascendancies") or ():
            if not isinstance(asc, Mapping):
                continue
            aname = str(asc.get("name") or "").strip()
            if not aname:
                continue
            internal_id = str(asc.get("internalId") or asc.get("id") or "").strip() or None
            asc_entries.append(
                {
                    "id": aname,
                    "name": aname,
                    "internalId": internal_id,
                    "replace": replaces_by_asc.get(aname),
                    "replaceBy": replaced_by_asc.get(aname),
                }
            )
        class_specs.append(
            {
                "class_index": out_cls_idx,
                "class_id": cid,
                "name": cname,
                "base_str": int(c_entry.get("base_str", 7)),
                "base_dex": int(c_entry.get("base_dex", 7)),
                "base_int": int(c_entry.get("base_int", 7)),
                "ascendancies": asc_entries,
            }
        )
        out_cls_idx += 1

    return _ParsedClassContext(
        class_by_index=class_by_index,
        released_classes=released_classes,
        asc_to_class=asc_to_class,
        asc_id_to_name=asc_id_to_name,
        asc_id_to_class=asc_id_to_class,
        unreleased_asc_ids=unreleased_asc_ids,
        has_named_ascendancy_ids=bool(asc_id_to_name),
        node_options_by_id=node_options_by_id,
        asc_override_notables=asc_override_notables,
        class_specs=class_specs,
    )


def _extract_unlock_constraint(node: Mapping[str, Any]) -> dict[str, Any]:
    raw_uc = node.get("unlockConstraint")
    if not isinstance(raw_uc, Mapping):
        return {}
    out: dict[str, Any] = {}
    asc = str(raw_uc.get("ascendancy") or "").strip()
    if asc:
        out["ascendancy"] = asc
    raw_nodes = raw_uc.get("nodes")
    if isinstance(raw_nodes, Sequence) and not isinstance(raw_nodes, (str, bytes)):
        req_ids = [str(x).strip() for x in raw_nodes if x is not None and str(x).strip()]
        if req_ids:
            out["nodes"] = req_ids
    return out


def _merge_node_options(
    raw_options: Any,
    derived_options: Mapping[str, dict[str, Any]] | None,
) -> dict[str, dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    if isinstance(raw_options, Mapping):
        for owner, ov in raw_options.items():
            if not isinstance(ov, Mapping):
                continue
            owner_key = str(owner).strip()
            if not owner_key:
                continue
            entry: dict[str, Any] = {
                "name": clean_ggg_markup(str(ov.get("name") or "")).strip(),
                "stats": _normalize_text_list(ov.get("stats"), split_newlines=True),
            }
            if ov.get("id") is not None:
                entry["id"] = ov["id"]
            if ov.get("ascendancyName"):
                entry["ascendancyName"] = str(ov["ascendancyName"]).strip()
            merged[owner_key] = entry
    if derived_options:
        for owner_key, entry in derived_options.items():
            merged[owner_key] = dict(entry)
    return merged


def _build_class_rows(
    ctx: _ParsedClassContext,
    class_start_by_name: Mapping[str, int],
    *,
    eff_version: str,
    tree_source: str,
) -> list[tuple]:
    rows: list[tuple] = []
    for spec in ctx.class_specs:
        cname = str(spec["name"])
        rows.append(
            (
                int(spec["class_index"]),
                int(spec["class_id"]),
                cname,
                int(spec["base_str"]),
                int(spec["base_dex"]),
                int(spec["base_int"]),
                class_start_by_name.get(cname),
                json.dumps(spec["ascendancies"], ensure_ascii=False),
                eff_version,
                tree_source,
            )
        )
    return rows


def extract_tree_granted_skills(tree_payload: Mapping[str, Any]) -> list[tuple]:
    """Extract granted skill metadata embedded in GGG 1.0+ `data.json` nodes/overrides."""
    raw_objects: list[Mapping[str, Any]] = []
    for coll_key in ("nodes", "skillOverrides"):
        coll = tree_payload.get(coll_key)
        if not isinstance(coll, Mapping):
            continue
        for node in coll.values():
            if not isinstance(node, Mapping):
                continue
            gs = node.get("grantedSkill")
            if isinstance(gs, Mapping):
                raw_objects.append(gs)
            for ve in node.get("variantEffects") or ():
                if isinstance(ve, Mapping) and isinstance(ve.get("grantedSkill"), Mapping):
                    raw_objects.append(ve["grantedSkill"])

    rows: list[tuple] = []
    seen_names: set[str] = set()
    for gs in raw_objects:
        name = clean_ggg_markup(str(gs.get("baseType") or gs.get("typeLine") or "")).strip()
        if not name or name.lower() in seen_names:
            continue
        seen_names.add(name.lower())

        slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "skill"
        skill_id = f"ggg_tree:{slug}"
        desc = clean_ggg_markup(str(gs.get("secDescrText") or "")).strip()
        cooldown: float | None = None
        cstats: list[str] = []

        for prop in gs.get("properties") or ():
            if not isinstance(prop, Mapping):
                continue
            pname = clean_ggg_markup(str(prop.get("name") or "")).strip()
            vals = prop.get("values") or ()
            first_val = (
                clean_ggg_markup(str(vals[0][0])).strip()
                if (isinstance(vals, list) and vals and isinstance(vals[0], list) and vals[0])
                else ""
            )
            if pname.lower() == "cooldown time" and first_val:
                m_cd = _COOLDOWN_SEC_RE.search(first_val)
                if m_cd:
                    cooldown = round(float(m_cd.group(1)), 4)
            if pname and first_val and pname.lower() != "level":
                line = f"{pname}: {first_val}"
                if line not in cstats:
                    cstats.append(line)
            elif pname and not vals and "," in pname:
                tag_line = f"Tags: {pname}"
                if tag_line not in cstats:
                    cstats.append(tag_line)

        for tab in gs.get("gemTabs") or ():
            if not isinstance(tab, Mapping):
                continue
            for page in tab.get("pages") or ():
                if not isinstance(page, Mapping):
                    continue
                if not desc and page.get("description"):
                    desc = clean_ggg_markup(str(page["description"])).strip()
                for st in _normalize_text_list(page.get("stats"), split_newlines=True):
                    if st not in cstats:
                        cstats.append(st)

        rows.append(
            (
                skill_id,
                name,
                "ggg_tree",
                desc,
                None,
                None,
                cooldown,
                json.dumps(cstats[:12], ensure_ascii=False),
            )
        )
    rows.sort(key=lambda r: r[1].lower())
    return rows


def parse_passive_tree_bundle(
    tree_payload: Mapping[str, Any],
    *,
    tree_version: str,
    tree_source: str,
) -> tuple[
    list[tuple],
    list[tuple[str, str, str, str, str]],
    list[tuple],
    list[tuple],
    list[tuple],
]:
    """Build `(passive_rows, fts_rows, anoint_rows, class_rows, tree_granted_skills)`."""
    eff_version = _infer_version_from_payload(tree_payload, tree_version)
    ctx = _build_class_context(tree_payload)

    raw_nodes = tree_payload.get("nodes")
    if isinstance(raw_nodes, Mapping):
        node_items: list[tuple[str, Any]] = sorted(
            ((str(k), v) for k, v in raw_nodes.items()),
            key=lambda kv: (0, int(kv[0])) if kv[0].isdigit() else (1, kv[0]),
        )
    elif isinstance(raw_nodes, list):
        node_items = [(str(idx), v) for idx, v in enumerate(raw_nodes)]
    else:
        node_items = []

    skill_overrides = tree_payload.get("skillOverrides")
    so_map: Mapping[str, Any] = skill_overrides if isinstance(skill_overrides, Mapping) else {}

    passive_rows: list[tuple] = []
    fts_rows: list[tuple[str, str, str, str, str]] = []
    anoint_rows: list[tuple] = []
    seen_ids: set[str] = set()
    class_start_by_name: dict[str, int] = {}
    options_by_parent: dict[str, dict[str, dict[str, Any]]] = {}
    deferred_variant_options: list[tuple[str, str | None, str | None, int, Mapping[str, Any]]] = []

    for raw_key, node in node_items:
        if not isinstance(node, Mapping):
            continue
        if raw_key == "root":
            continue
        if node.get("isOnlyImage") or node.get("isProxy"):
            continue

        skill_val = node.get("skill")
        node_id = str(skill_val).strip() if skill_val is not None else raw_key.strip()
        if not node_id or node_id == "root" or node_id in seen_ids:
            continue

        # Resolve ascendancy via PoB2 `ascendancyName` or GGG `ascendancyId`.
        asc_id_raw = str(node.get("ascendancyId") or "").strip()
        asc_name_raw = str(node.get("ascendancyName") or "").strip()
        if asc_id_raw:
            if asc_id_raw in ctx.unreleased_asc_ids:
                continue
            mapped_asc = ctx.asc_id_to_name.get(asc_id_raw)
            if mapped_asc is None and ctx.has_named_ascendancy_ids and not asc_name_raw:
                # Skip unreleased placeholder ascendancy trees (e.g. Marauder1..3, Templar1..3).
                continue
            asc_name = asc_name_raw or mapped_asc or None
        else:
            asc_name = asc_name_raw or None

        name = clean_ggg_markup(str(node.get("name") or "")).strip()
        stats = _normalize_text_list(node.get("stats"), split_newlines=True)
        gname = _granted_skill_name(node)
        if gname and not any(gname.lower() in s.lower() for s in stats):
            stats.append(f"Grants Skill: {gname}")

        is_mastery = bool(node.get("isMastery"))
        # GGG raw exports tag decorative cluster-center art as `isMastery` with empty stats.
        if is_mastery and not stats:
            continue

        flavour_parts = _normalize_text_list(node.get("flavourText"))
        flavour_text = " ".join(flavour_parts) if flavour_parts else None
        reminder_text = _normalize_text_list(node.get("reminderText"), split_newlines=True)

        is_keystone = 1 if node.get("isKeystone") else 0
        is_notable = 1 if node.get("isNotable") else 0
        is_asc_start = bool(node.get("isAscendancyStart"))
        is_ascendancy = 1 if (asc_name or is_asc_start) else 0
        is_jewel_socket = 1 if node.get("isJewelSocket") else 0
        is_mc_opt = bool(node.get("isMultipleChoiceOption"))
        is_free_alloc = 1 if (node.get("isFree") or node.get("isFreeAllocate")) else 0
        variant_effects = node.get("variantEffects")
        has_variants = isinstance(variant_effects, list) and len(variant_effects) > 0
        is_multiple_choice = (
            1
            if (node.get("isMultipleChoice") or node.get("isMultipleChoiceVariant") or has_variants)
            else 0
        )

        classes_start = [str(c).strip() for c in (node.get("classesStart") or ()) if str(c).strip()]
        class_start_idx = node.get("classStartIndex")
        if not classes_start and class_start_idx is not None:
            idx_list = (
                list(class_start_idx)
                if isinstance(class_start_idx, (list, tuple))
                else [class_start_idx]
            )
            for idx_item in idx_list:
                try:
                    resolved_c = ctx.class_by_index.get(int(idx_item))
                except (TypeError, ValueError):
                    resolved_c = None
                if resolved_c and resolved_c not in classes_start:
                    classes_start.append(resolved_c)

        is_class_start = (
            1 if (classes_start or class_start_idx is not None or node.get("isClassStart")) else 0
        )

        class_name: str | None = None
        if asc_id_raw and asc_id_raw in ctx.asc_id_to_class:
            class_name = ctx.asc_id_to_class[asc_id_raw]
        elif asc_name:
            asc_low = asc_name.lower()
            class_name = (
                ctx.asc_to_class.get(asc_low)
                or ctx.asc_to_class.get(asc_low.removeprefix("the ").strip())
                or None
            )
        elif classes_start:
            class_name = ", ".join(classes_start)
            if node_id.isdigit():
                for cs in classes_start:
                    class_start_by_name.setdefault(cs, int(node_id))

        if not name:
            if is_jewel_socket:
                name = "Jewel Socket"
            elif is_class_start and class_name:
                name = f"{class_name} Start"
            elif not stats:
                continue

        if is_keystone:
            node_type = "keystone"
        elif is_asc_start:
            node_type = "ascendancy_start"
        elif is_class_start:
            node_type = "class_start"
        elif is_jewel_socket:
            node_type = "jewel_socket"
        elif is_mastery:
            node_type = "mastery"
        elif is_notable:
            node_type = "notable"
        elif is_mc_opt:
            node_type = "multiple_choice_option"
        else:
            node_type = "small"

        recipe_raw = node.get("recipe")
        recipe = (
            [_normalize_emotion_token(str(x)) for x in recipe_raw if str(x).strip()]
            if isinstance(recipe_raw, (list, tuple))
            else []
        )
        recipe = [r for r in recipe if r]
        if name and len(recipe) == 3:
            e1, e2, e3 = recipe
            anoint_rows.append(
                (
                    node_id,
                    name,
                    e1,
                    e2,
                    e3,
                    f"{e1.lower()}|{e2.lower()}|{e3.lower()}",
                    json.dumps(stats, ensure_ascii=False),
                )
            )

        connections = _extract_connections(node, node_id)
        if is_mc_opt and node.get("multipleChoiceParent") is not None:
            parent_cid = str(node["multipleChoiceParent"]).strip()
            if parent_cid and parent_cid not in connections:
                connections.append(parent_cid)

        grp_raw = node.get("group")
        group_id = int(grp_raw) if isinstance(grp_raw, int) else None
        icon = str(node.get("icon") or "").strip() or None
        string_id = str(node.get("stringId") or node.get("id") or "").strip() or None
        constraint = _extract_unlock_constraint(node)
        if constraint.get("ascendancy") in ctx.asc_id_to_name:
            constraint["ascendancy"] = ctx.asc_id_to_name[constraint["ascendancy"]]
        merged_options = _merge_node_options(
            node.get("options"), ctx.node_options_by_id.get(node_id)
        )

        if node.get("isMultipleChoice") and isinstance(raw_nodes, Mapping):
            for child_id in connections:
                child = raw_nodes.get(str(child_id), {})
                if str(child.get("multipleChoiceParent")) == node_id:
                    merged_options[str(child_id)] = {
                        "id": int(child_id),
                        "name": clean_ggg_markup(child["name"]),
                        "stats": _normalize_text_list(child.get("stats"), split_newlines=True),
                    }
        if has_variants:
            for ve in variant_effects:
                if not isinstance(ve, Mapping) or ve.get("effect") is None:
                    continue
                opt_id = str(ve["effect"])
                ov = _resolve_skill_override(so_map, opt_id)
                opt_name = clean_ggg_markup(str((ov or {}).get("name") or "")).strip()
                opt_stats = _normalize_text_list(
                    (ov or {}).get("stats") or ve.get("stats"), split_newlines=True
                )
                gname = _granted_skill_name(ov or {}) or _granted_skill_name(ve)
                if gname and not any(gname.lower() in s.lower() for s in opt_stats):
                    opt_stats.append(f"Grants Skill: {gname}")
                if not opt_name:
                    opt_name = gname or f"Option {opt_id}"
                merged_options[opt_id] = {"id": int(opt_id), "name": opt_name, "stats": opt_stats}
                deferred_variant_options.append((node_id, class_name, asc_name, is_ascendancy, ve))
            options_by_parent[node_id] = merged_options

        seen_ids.add(node_id)
        passive_rows.append(
            (
                node_id,
                string_id,
                name,
                node_type,
                is_keystone,
                is_notable,
                is_ascendancy,
                is_jewel_socket,
                is_class_start,
                class_name,
                asc_name,
                group_id,
                json.dumps(stats, ensure_ascii=False),
                flavour_text,
                json.dumps(reminder_text, ensure_ascii=False),
                json.dumps(recipe, ensure_ascii=False),
                json.dumps(connections, ensure_ascii=False),
                icon,
                eff_version,
                tree_source,
                is_free_alloc,
                is_multiple_choice,
                json.dumps(merged_options, ensure_ascii=False),
                json.dumps(constraint, ensure_ascii=False),
                int(bool(node.get("isOnlyWeaponSet"))),
            )
        )

        # Index Keystones, Notables, Ascendancy passives, and Multiple-Choice options in FTS5
        # (skipping small travel nodes and empty class/ascendancy start hubs).
        if (
            name
            and not is_asc_start
            and not is_class_start
            and (is_keystone or is_notable or is_ascendancy or is_mc_opt)
        ):
            owner_bits = [x for x in (class_name, asc_name) if x]
            owner_str = f" [{' / '.join(owner_bits)}]" if owner_bits else ""
            stat_str = "; ".join(stats)
            rem_str = f" | {' '.join(reminder_text)}" if reminder_text else ""
            rec_str = f" | Anoint: {', '.join(recipe)}" if len(recipe) == 3 else ""
            fts_cat = "ascendancy" if is_ascendancy else node_type
            fts_body = f"{name} ({node_type}){owner_str}: {stat_str}{rem_str}{rec_str}".strip()
            fts_rows.append(("passive_node", node_id, name, fts_cat, fts_body))

    # Materialize GGG 1.0 `variantEffects` choice options (e.g. Infernal Covenant, Lessons in War,
    # Implanted Gems, Bannerlord, Lead the Crusade, Into the Shadows, The Grand Heist, etc.).
    for parent_id, p_cls, p_asc, p_is_asc, ve in deferred_variant_options:
        eff_raw = ve.get("effect")
        if eff_raw is None:
            continue
        opt_id = str(eff_raw).strip()
        if not opt_id or opt_id in seen_ids:
            continue
        ov = _resolve_skill_override(so_map, opt_id)
        option = options_by_parent[parent_id][opt_id]
        opt_name, opt_stats = option["name"], option["stats"]
        opt_string_id = str((ov or {}).get("id") or "").strip() or None
        opt_icon = str((ov or {}).get("icon") or "").strip() or None
        opt_flavour_parts = _normalize_text_list((ov or {}).get("flavourText"))
        opt_flavour = " ".join(opt_flavour_parts) if opt_flavour_parts else None

        seen_ids.add(opt_id)
        passive_rows.append(
            (
                opt_id,
                opt_string_id,
                opt_name,
                "multiple_choice_option",
                0,
                0,
                p_is_asc,
                0,
                0,
                p_cls,
                p_asc,
                None,
                json.dumps(opt_stats, ensure_ascii=False),
                opt_flavour,
                "[]",
                "[]",
                json.dumps([parent_id], ensure_ascii=False),
                opt_icon,
                eff_version,
                tree_source,
                0,
                0,
                "{}",
                "{}",
                0,
            )
        )
        owner_bits = [x for x in (p_cls, p_asc) if x]
        owner_str = f" [{' / '.join(owner_bits)}]" if owner_bits else ""
        fts_cat = "ascendancy" if p_is_asc else "multiple_choice_option"
        fts_body = f"{opt_name} (multiple_choice_option){owner_str}: {'; '.join(opt_stats)}".strip()
        fts_rows.append(("passive_node", opt_id, opt_name, fts_cat, fts_body))

    # Materialize replacement-ascendancy override notables (e.g. Abyssal Lich's Steward of Kulemak,
    # Umbral Well, Unwilling Offering, Rupture the Flesh) so FTS5 and passive_nodes queries hit
    # them directly while `PassiveTree` skips `ascendancy_override` rows and uses `options`.
    for ov_id, base_id, ov_cls, ov_asc, ov in ctx.asc_override_notables:
        if ov_id in seen_ids:
            continue
        ov_name = clean_ggg_markup(str(ov.get("name") or "")).strip()
        if not ov_name:
            continue
        ov_stats = _normalize_text_list(ov.get("stats"), split_newlines=True)
        gname = _granted_skill_name(ov)
        if gname and not any(gname.lower() in s.lower() for s in ov_stats):
            ov_stats.append(f"Grants Skill: {gname}")
        ov_flavour_parts = _normalize_text_list(ov.get("flavourText"))
        ov_flavour = " ".join(ov_flavour_parts) if ov_flavour_parts else None
        ov_string_id = str(ov.get("id") or "").strip() or None
        ov_icon = str(ov.get("icon") or "").strip() or None

        seen_ids.add(ov_id)
        passive_rows.append(
            (
                ov_id,
                ov_string_id,
                ov_name,
                "ascendancy_override",
                0,
                1,
                1,
                0,
                0,
                ov_cls,
                ov_asc,
                None,
                json.dumps(ov_stats, ensure_ascii=False),
                ov_flavour,
                "[]",
                "[]",
                json.dumps([base_id], ensure_ascii=False),
                ov_icon,
                eff_version,
                tree_source,
                0,
                0,
                "{}",
                "{}",
                0,
            )
        )
        fts_body = f"{ov_name} (notable) [{ov_cls} / {ov_asc}]: {'; '.join(ov_stats)}".strip()
        fts_rows.append(("passive_node", ov_id, ov_name, "ascendancy", fts_body))

    class_rows = _build_class_rows(
        ctx,
        class_start_by_name,
        eff_version=eff_version,
        tree_source=tree_source,
    )
    tree_granted_skills = extract_tree_granted_skills(tree_payload)
    return passive_rows, fts_rows, anoint_rows, class_rows, tree_granted_skills


def parse_passive_tree_nodes(
    tree_payload: Mapping[str, Any],
    *,
    tree_version: str,
    tree_source: str,
) -> tuple[list[tuple], list[tuple[str, str, str, str, str]], list[tuple]]:
    """Build `(passive_node_rows, passive_fts_rows, anoint_rows)` from a parsed tree dict."""
    passive_rows, fts_rows, anoint_rows, _class_rows, _granted = parse_passive_tree_bundle(
        tree_payload,
        tree_version=tree_version,
        tree_source=tree_source,
    )
    return passive_rows, fts_rows, anoint_rows


def load_passive_tree_bundle(
    pob_data_dir: Path,
    *,
    tree_source: str | None = None,
    cache_dir: Path | None = None,
    tree_json: Path | None = None,
    bundled_dir: Path | None = None,
) -> tuple[
    ResolvedTreeSource,
    list[tuple],
    list[tuple[str, str, str, str, str]],
    list[tuple],
    list[tuple],
    list[tuple],
]:
    """Resolve and parse passive tree into full bundle including classes & tree granted skills."""
    resolved = resolve_passive_tree_source(
        pob_data_dir,
        cache_dir=cache_dir,
        tree_json=tree_json,
        bundled_dir=bundled_dir,
    )
    if resolved.path is None:
        return resolved, [], [], [], [], []

    payload = load_tree_payload(resolved.path)
    eff_ver = _infer_version_from_payload(payload, resolved.tree_version)
    resolved = ResolvedTreeSource(
        path=resolved.path,
        tree_version=eff_ver,
        pob2_tree_version=resolved.pob2_tree_version,
        tree_source=tree_source if tree_json and tree_source else resolved.tree_source,
    )
    passive_rows, fts_rows, anoint_rows, class_rows, tree_granted_skills = (
        parse_passive_tree_bundle(
            payload,
            tree_version=resolved.tree_version,
            tree_source=resolved.tree_source,
        )
    )
    return resolved, passive_rows, fts_rows, anoint_rows, class_rows, tree_granted_skills


def load_passive_tree_rows(
    pob_data_dir: Path,
    *,
    cache_dir: Path | None = None,
    tree_json: Path | None = None,
    bundled_dir: Path | None = None,
) -> tuple[
    ResolvedTreeSource,
    list[tuple],
    list[tuple[str, str, str, str, str]],
    list[tuple],
]:
    """Resolve and parse passive tree into `(source, passive_node_rows, fts_rows, anoint_rows)`."""
    resolved, passive_rows, fts_rows, anoint_rows, _class_rows, _granted = load_passive_tree_bundle(
        pob_data_dir,
        cache_dir=cache_dir,
        tree_json=tree_json,
        bundled_dir=bundled_dir,
    )
    return resolved, passive_rows, fts_rows, anoint_rows
