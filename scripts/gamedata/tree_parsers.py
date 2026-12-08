# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Standalone & PoB2 passive skill tree JSON/Lua resolution and SQLite row builders."""

from __future__ import annotations

import gzip
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gamedata.ee2_parsers import clean_ggg_markup
from poe2brain.knowledge.tree import parse_lua_table

_TREE_DIR_VERSION_RE = re.compile(r"^(\d+)_(\d+)(?:_(\d+))?$")
_FILE_VERSION_RE = re.compile(r"(?:tree|passive[_-]?skill[_-]?tree)[_-]?(\d+)[._](\d+)", re.I)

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
    """Load a standalone GGG or PoB2 passive tree file (`.json`, `.json.gz`, or `.lua`)."""
    suffixes = [s.lower() for s in tree_path.suffixes]
    if suffixes[-2:] == [".json", ".gz"]:
        with gzip.open(tree_path, "rt", encoding="utf-8", errors="replace") as gz:
            raw = json.loads(gz.read())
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


def _normalize_text_list(raw: Any) -> list[str]:
    if isinstance(raw, str):
        cleaned = clean_ggg_markup(raw)
        return [cleaned] if cleaned else []
    if isinstance(raw, (list, tuple)):
        out: list[str] = []
        for item in raw:
            cleaned = clean_ggg_markup(str(item))
            if cleaned:
                out.append(cleaned)
        return out
    return []


def _extract_connections(node: Mapping[str, Any], node_id: str) -> list[str]:
    neighbors: set[str] = set()
    for key in ("connections", "out", "in"):
        entries = node.get(key)
        if not isinstance(entries, (list, tuple)):
            continue
        for entry in entries:
            raw_cid = entry.get("id") if isinstance(entry, Mapping) else entry
            if raw_cid is None:
                continue
            cid = str(raw_cid).strip()
            if cid and cid != node_id:
                neighbors.add(cid)
    return sorted(neighbors, key=lambda x: (0, int(x)) if x.isdigit() else (1, x))


def _build_class_maps(
    tree_payload: Mapping[str, Any],
) -> tuple[dict[int, str], dict[str, str]]:
    class_by_index: dict[int, str] = {}
    asc_to_class: dict[str, str] = dict(_FALLBACK_ASCENDANCY_CLASS)

    raw_classes = tree_payload.get("classes") or []
    if isinstance(raw_classes, Mapping):
        class_iter = list(raw_classes.values())
    elif isinstance(raw_classes, list):
        class_iter = raw_classes
    else:
        class_iter = []

    for idx, c_entry in enumerate(class_iter):
        if not isinstance(c_entry, Mapping):
            continue
        cname = str(c_entry.get("name") or "").strip()
        if not cname:
            continue
        class_by_index[idx] = cname
        int_id = c_entry.get("integerId")
        if isinstance(int_id, int):
            class_by_index[int_id] = cname
        for asc in c_entry.get("ascendancies") or ():
            if not isinstance(asc, Mapping):
                continue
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
    return class_by_index, asc_to_class


def parse_passive_tree_nodes(
    tree_payload: Mapping[str, Any],
    *,
    tree_version: str,
    tree_source: str,
) -> tuple[list[tuple], list[tuple[str, str, str, str, str]], list[tuple]]:
    """Build `(passive_node_rows, passive_fts_rows, anoint_rows)` from a parsed tree dict."""
    eff_version = _infer_version_from_payload(tree_payload, tree_version)
    class_by_index, asc_to_class = _build_class_maps(tree_payload)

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

    passive_rows: list[tuple] = []
    fts_rows: list[tuple[str, str, str, str, str]] = []
    anoint_rows: list[tuple] = []
    seen_ids: set[str] = set()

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

        name = str(node.get("name") or "").strip()
        stats = _normalize_text_list(node.get("stats"))
        flavour_parts = _normalize_text_list(node.get("flavourText"))
        flavour_text = " ".join(flavour_parts) if flavour_parts else None
        reminder_text = _normalize_text_list(node.get("reminderText"))

        is_keystone = 1 if node.get("isKeystone") else 0
        is_notable = 1 if node.get("isNotable") else 0
        is_asc_start = bool(node.get("isAscendancyStart"))
        asc_name = str(node.get("ascendancyName") or "").strip() or None
        is_ascendancy = 1 if (asc_name or is_asc_start) else 0
        is_jewel_socket = 1 if node.get("isJewelSocket") else 0
        is_mastery = bool(node.get("isMastery"))
        is_mc_opt = bool(node.get("isMultipleChoiceOption"))

        classes_start = [str(c).strip() for c in (node.get("classesStart") or ()) if str(c).strip()]
        class_start_idx = node.get("classStartIndex")
        is_class_start = (
            1
            if (classes_start or class_start_idx is not None or node.get("isClassStart"))
            else 0
        )

        class_name: str | None = None
        if asc_name:
            asc_low = asc_name.lower()
            class_name = (
                asc_to_class.get(asc_low)
                or asc_to_class.get(asc_low.removeprefix("the ").strip())
                or None
            )
        elif classes_start:
            class_name = ", ".join(classes_start)
        elif class_start_idx is not None:
            try:
                class_name = class_by_index.get(int(class_start_idx))
            except (TypeError, ValueError):
                class_name = None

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
            [str(x).strip() for x in recipe_raw if str(x).strip()]
            if isinstance(recipe_raw, (list, tuple))
            else []
        )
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
        grp_raw = node.get("group")
        group_id = int(grp_raw) if isinstance(grp_raw, int) else None
        icon = str(node.get("icon") or "").strip() or None
        string_id = str(node.get("stringId") or "").strip() or None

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
            )
        )

        # Index Keystones, Notables, Ascendancy nodes, and Multiple-Choice options in FTS5
        # (keeping small travel nodes queryable via `passive_nodes` without FTS spam).
        if name and (is_keystone or is_notable or is_ascendancy or is_mc_opt):
            owner_bits = [x for x in (class_name, asc_name) if x]
            owner_str = f" [{' / '.join(owner_bits)}]" if owner_bits else ""
            stat_str = "; ".join(stats)
            rem_str = f" | {' '.join(reminder_text)}" if reminder_text else ""
            rec_str = f" | Anoint: {', '.join(recipe)}" if len(recipe) == 3 else ""
            fts_cat = "ascendancy" if is_ascendancy else node_type
            fts_body = f"{name} ({node_type}){owner_str}: {stat_str}{rem_str}{rec_str}".strip()
            fts_rows.append(("passive_node", node_id, name, fts_cat, fts_body))

    return passive_rows, fts_rows, anoint_rows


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
    resolved = resolve_passive_tree_source(
        pob_data_dir,
        cache_dir=cache_dir,
        tree_json=tree_json,
        bundled_dir=bundled_dir,
    )
    if resolved.path is None:
        return resolved, [], [], []

    payload = load_tree_payload(resolved.path)
    eff_ver = _infer_version_from_payload(payload, resolved.tree_version)
    resolved = ResolvedTreeSource(
        path=resolved.path,
        tree_version=eff_ver,
        pob2_tree_version=resolved.pob2_tree_version,
        tree_source=resolved.tree_source,
    )
    passive_rows, fts_rows, anoint_rows = parse_passive_tree_nodes(
        payload,
        tree_version=resolved.tree_version,
        tree_source=resolved.tree_source,
    )
    return resolved, passive_rows, fts_rows, anoint_rows
