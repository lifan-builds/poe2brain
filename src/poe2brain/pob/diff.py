# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Side-by-side measurements of two independent builds in one temporary PoB2 slot."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from poe2brain.config import get_pob_slot_snapshot_path
from poe2brain.pob.local_sync import build_input_file, exact_desktop_build
from poe2brain.pob.profile import BuildSemanticProfile

if TYPE_CHECKING:
    from poe2brain.models.builds import BuildStats
    from poe2brain.pob.service import BuildService


def _source(value: str, builds_dir: Path | None) -> Path | str:
    value = value.strip()
    if value.startswith("<"):
        return value
    # A bare name with --dir addresses the desktop folder, even if the
    # current directory contains a file with the same name.
    if builds_dir is None or Path(value).name != value:
        if direct := build_input_file(value):
            return direct
    if len(value) > 255:
        return value
    if builds_dir is None:
        try:
            slot = get_pob_slot_snapshot_path(value)
        except ValueError:
            pass
        else:
            if build_input_file(str(slot)):
                return slot
    try:
        return exact_desktop_build(value, builds_dir)
    except FileNotFoundError:
        # A minimal XML document can have a very short share code.
        if len(value) < 40 or value.lower().endswith(".xml"):
            raise
        return value


def _changes(a: dict, b: dict) -> dict:
    return {
        k: {"a": a.get(k), "b": b.get(k)}
        for k in sorted(a.keys() | b.keys())
        if a.get(k) != b.get(k)
    }


def build_metrics(stats: BuildStats) -> dict[str, float]:
    return {
        name: getattr(stats, name)
        for name in (
            "effective_dps",
            "full_dps",
            "total_ehp",
            "life",
            "energy_shield",
            "armour",
            "evasion",
            "phys_max_hit",
            "fire_max_hit",
            "cold_max_hit",
            "lightning_max_hit",
            "chaos_max_hit",
            "fire_resist",
            "cold_resist",
            "lightning_resist",
            "chaos_resist",
            "attack_cast_speed",
            "movement_speed_mod",
        )
    }


def _snapshot(summary: dict) -> dict:
    gear = {}
    flags = {
        k: v
        for k, v in (summary["config"].get("input") or {}).items()
        if k.startswith("condition") or k in {"enemyIsBoss", "enemyLevel"}
    }
    if custom_mods := summary["config"].get("customMods"):
        flags["customMods"] = custom_mods
    for item in summary["items"]:
        slot = item["slot"]
        if slot.startswith("Flask "):
            flags[slot] = bool(item.get("active"))
        gear[slot] = [
            line
            for line in (item.get("raw") or "").splitlines()
            if not line.startswith("Unique ID:")
        ]
    tree = summary["tree"]
    skills = {}
    for i, group in enumerate(summary["skills"].get("socketGroups") or (), 1):
        gems = [
            f"{g.get('name') or g.get('nameSpec')} {g.get('level')}/{g.get('quality')}"
            + ("" if g.get("enabled", True) else " (off)")
            for g in group.get("gems") or ()
        ]
        if gems:
            skills[f"Group {i}"] = {
                "gems": gems,
                "enabled": group.get("enabled", True),
                "main": i == summary["skills"].get("mainSocketGroup"),
            }
    return {
        "stats": build_metrics(summary["stats"]),
        "gear": gear,
        "skills": skills,
        "passives": set(tree.get("allocatedNodeIds") or ()),
        "keystones": {n["name"] for n in tree.get("keystones") or ()},
        "conditions": flags,
        "profile": BuildSemanticProfile.from_summary(summary).model_dump(mode="json"),
    }


def diff_builds(
    service: BuildService, build_a: str, build_b: str, *, builds_dir: Path | None = None
) -> dict[str, Any]:
    sources = [_source(value, builds_dir) for value in (build_a, build_b)]
    with service.ephemeral_slot("diff") as slot:

        def measure(source: Path | str) -> dict:
            service.load_build(source, slot=slot)
            return _snapshot(service.inspect_build(slot, include_item_raw=True))

        a, b = map(measure, sources)
    return {
        "stats": {
            key: {"a": value, "b": b["stats"][key], "delta": b["stats"][key] - value}
            for key, value in a["stats"].items()
        },
        **{key: _changes(a[key], b[key]) for key in ("gear", "skills", "profile")},
        **{
            key: {"removed": sorted(a[key] - b[key]), "added": sorted(b[key] - a[key])}
            for key in ("passives", "keystones")
        },
        "conditions": {"a": a["conditions"], "b": b["conditions"]},
    }
