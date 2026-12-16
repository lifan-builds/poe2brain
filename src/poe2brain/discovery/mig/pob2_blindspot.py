# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PoB2 blind-spot scanner -> `bypasses_pob2_stat_id` edges.

Two generic signals from a PoB2 checkout:
1. `Data/ModCache.lua` lines `c["<mod>"]={nil,"<mod>"}` (unparsed) or with a non-empty residual
   string (partially parsed) mean PoB2 does not model that modifier text.
2. Mechanically meaningful stat ids absent from `Data/SkillStatMap.lua` and every
   `Modules/*.lua` are never applied by PoB2's calc engine.

Without a PoB2 checkout the scanner degrades to no edges and reports `available=False`.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from poe2brain.config import get_pob2_paths
from poe2brain.discovery.mig.extract_statid import statid_edges
from poe2brain.discovery.mig.extract_text import entity_lines
from poe2brain.discovery.mig.graph import MigEdge

_MODCACHE_RE = re.compile(
    r'^c\["(?P<key>(?:[^"\\]|\\.)*)"\]=\{(?P<body>.*),"(?P<rest>(?:[^"\\]|\\.)*)"\}\s*$'
)
_NIL_RE = re.compile(r'^c\["(?P<key>(?:[^"\\]|\\.)*)"\]=\{nil,')
_QUOTED_ID_RE = re.compile(r'"([a-z][A-Za-z0-9_%+]*_[A-Za-z0-9_%+]+)"')
_NUMBER_RE = re.compile(r"[+-]?\(?\d+(?:\.\d+)?(?:-\d+(?:\.\d+)?)?\)?")


def normalize_mod(text: str) -> str:
    return " ".join(_NUMBER_RE.sub("#", text.lower()).split())


@dataclass(frozen=True)
class Pob2Blindspots:
    available: bool
    src_dir: str | None
    unparsed_mods: frozenset[str] = frozenset()
    partial_mods: frozenset[str] = frozenset()
    handled_stat_ids: frozenset[str] = frozenset()
    reason: str | None = None


def find_pob2_src(explicit: Path | None = None) -> Path | None:
    src = Path(explicit) if explicit is not None else get_pob2_paths().src_dir
    return src if (src / "Data" / "ModCache.lua").is_file() else None


@lru_cache(maxsize=4)
def _load(src_dir: str, mtime_ns: int) -> Pob2Blindspots:
    _ = mtime_ns
    src = Path(src_dir)
    unparsed: set[str] = set()
    partial: set[str] = set()
    with (src / "Data" / "ModCache.lua").open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if not line.startswith('c["'):
                continue
            nil = _NIL_RE.match(line)
            if nil:
                unparsed.add(normalize_mod(nil["key"]))
                continue
            m = _MODCACHE_RE.match(line)
            if m and m["rest"].strip():
                partial.add(normalize_mod(m["key"]))
    handled: set[str] = set()
    sources = [src / "Data" / "SkillStatMap.lua", *sorted((src / "Modules").glob("*.lua"))]
    for path in sources:
        if path.is_file():
            handled.update(
                _QUOTED_ID_RE.findall(path.read_text(encoding="utf-8", errors="replace"))
            )
        if path.name == "SkillStatMap.lua":
            text = path.read_text(encoding="utf-8", errors="replace")
            handled.update(re.findall(r'\["([A-Za-z0-9_%+]+)"\]', text))
    return Pob2Blindspots(
        True, str(src), frozenset(unparsed), frozenset(partial), frozenset(handled)
    )


def load_blindspots(src_dir: Path | None = None) -> Pob2Blindspots:
    src = find_pob2_src(src_dir)
    if src is None:
        return Pob2Blindspots(False, None, reason="pob2_checkout_not_found")
    modcache = src / "Data" / "ModCache.lua"
    return _load(str(src.resolve()), modcache.stat().st_mtime_ns)


def blindspot_edges(
    snapshot: dict, spots: Pob2Blindspots, mask: Callable[[str], str] | None = None
) -> list[MigEdge]:
    """Lines naming another snapshot entity are skipped (their wording is entity-specific)."""
    if not spots.available:
        return []
    out: list[MigEdge] = []
    for ent in snapshot["entities"]:
        eid = ent["eid"]
        for line in entity_lines(ent):
            if mask is not None and mask(line) != line:
                continue
            norm = normalize_mod(line)
            if norm in spots.unparsed_mods or norm in spots.partial_mods:
                out.append(
                    MigEdge(
                        eid,
                        "q:pob2_unmodeled_mod",
                        "bypasses_pob2_stat_id",
                        "pob2_modcache_nil",
                        (line,),
                        condition="nil" if norm in spots.unparsed_mods else "partial",
                        confidence=0.9,
                    )
                )
        for sid in ent.get("stat_ids", []):
            if sid not in spots.handled_stat_ids and statid_edges(eid, sid):
                out.append(
                    MigEdge(
                        eid,
                        "q:pob2_unmapped_stat",
                        "bypasses_pob2_stat_id",
                        "pob2_statmap_missing",
                        (sid,),
                        condition="unmapped",
                        confidence=0.7,
                    )
                )
    return out
