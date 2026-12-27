# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Persist PoB slots, keeping the source file and the engine export as separate baselines."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from contextvars import ContextVar
from pathlib import Path
from typing import TYPE_CHECKING, Any
from xml.etree import ElementTree as ET

from poe2brain.config import get_pob_slot_snapshot_path, get_pob_slots_dir

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService

_HYDRATED_SLOTS: dict[tuple[int, int, str], dict[str, str]] = {}
slot_events: ContextVar[list[dict[str, str]] | None] = ContextVar("slot_events", default=None)
# A studio request can lend its already loaded, unsaved slot to in-process tools.
workbench_slot: ContextVar[tuple[BuildService, str] | None] = ContextVar(
    "workbench_slot", default=None
)


class LocalSaveConflict(ValueError):
    def __init__(self, slot: str, path: Path, diff: dict[str, Any]) -> None:
        super().__init__(f"Both slot {slot!r} and {path} changed. Neither was overwritten.")
        self.slot = slot
        self.path = path
        self.diff = diff


def _slot_hydration_bucket(svc: BuildService) -> dict[str, str]:
    key = (id(svc.bridge), svc.bridge.state_epoch, str(get_pob_slots_dir()))
    if key not in _HYDRATED_SLOTS:
        _HYDRATED_SLOTS.clear()
    return _HYDRATED_SLOTS.setdefault(key, {})


def write_atomic(path: Path, text: str, *, overwrite: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".tmp_slot_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        if overwrite:
            os.replace(tmp_name, path)
        else:
            # Publish the finished file only if the name is still free.
            os.link(tmp_name, path)
    finally:
        Path(tmp_name).unlink(missing_ok=True)


def _tag(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def save_pob_slot_snapshot(
    svc: BuildService, slot: str = "main", *, xml: str | None = None, new_build: bool = False
) -> Path:
    if xml is None:
        xml = svc.export_build(slot=slot, fmt="xml")
    path = get_pob_slot_snapshot_path(slot)
    write_atomic(path, xml)
    if new_build:
        path.with_suffix(".source.json").unlink(missing_ok=True)
    tag = _tag(xml)
    _slot_hydration_bucket(svc)[slot] = tag
    if svc.bridge.socket_path is not None:
        svc.bridge.call("slot_sync_tag", {"slot": slot, "setTag": tag})
    return path


def delete_pob_slot_snapshot(svc: BuildService | None, slot: str) -> None:
    path = get_pob_slot_snapshot_path(slot)
    path.unlink(missing_ok=True)
    path.with_suffix(".source.json").unlink(missing_ok=True)
    path.with_suffix(".checkpoints.json").unlink(missing_ok=True)
    for bucket in _HYDRATED_SLOTS.values():
        bucket.pop(slot, None)


def _hydrate(svc: BuildService, slot: str, xml: str) -> None:
    hydrated = _slot_hydration_bucket(svc)
    tag = _tag(xml)
    if svc.bridge.socket_path is not None:
        state = svc.bridge.call("slot_sync_tag", {"slot": slot})
        if state.get("exists") and state.get("syncTag") == tag:
            return
    elif hydrated.get(slot) == tag:
        return
    svc.bridge.call("load_build_xml", {"slot": slot, "xml": xml, "name": slot, "syncTag": tag})
    _slot_hydration_bucket(svc)[slot] = tag


def ensure_pob_slot_loaded(
    svc: BuildService, slot: str = "main", *, require_existing: bool = True
) -> bool:
    if workbench_slot.get() == (svc, slot):
        return True
    path = get_pob_slot_snapshot_path(slot)
    if path.is_file():
        if path.with_suffix(".source.json").is_file():
            sync_local_save(svc, slot)
        else:
            _hydrate(svc, slot, path.read_text(encoding="utf-8"))
        return True
    if require_existing:
        raise ValueError(
            f"No PoB2 build loaded in slot {slot!r}. "
            f"Load one first via poe2_pob_load / 'poe2 pob load <code_url_or_file> --slot {slot}'."
        )
    return False


_STATS = {
    "effective_dps": "EffectiveDPS",
    "total_ehp": "TotalEHP",
    "life": "Life",
    "fire_resist": "FireResist",
    "cold_resist": "ColdResist",
    "lightning_resist": "LightningResist",
    "chaos_resist": "ChaosResist",
}


def build_summary(svc: BuildService, slot: str) -> dict[str, Any]:
    raw = svc.inspect_build(slot, include_item_raw=True)
    stats = raw["raw_pob_stats"]
    values = {name: stats.get(key) for name, key in _STATS.items()}
    if stats.get("EffectiveDPSSource") == "none":
        values["effective_dps"] = None
    values["level"] = raw["character"].get("level")
    skills = {"main": stats.get("CalculatedSkillName")}
    for group in raw["skills"]["socketGroups"]:
        gems = [
            f"{gem['name']} {gem['level']}/{gem['quality']}" + ("" if gem["enabled"] else " (off)")
            for gem in group["gems"]
        ]
        skills[str(group["index"])] = " + ".join(gems) + ("" if group["enabled"] else " (off)")
    items = {item["slot"]: [item["name"], _tag(item["raw"])] for item in raw["items"]}
    return {"stats": values, "skills": skills, "items": items}


def build_diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for section in ("stats", "skills", "items"):
        left, right = before[section], after[section]
        changes = {}
        for key in sorted(left.keys() | right.keys()):
            a, b = left.get(key), right.get(key)
            if a == b:
                continue
            if section == "items":
                a, b = a and a[0], b and b[0]
            change = {"before": a, "after": b}
            if section == "stats":
                change["delta"] = b - a if a is not None and b is not None else None
            if section == "items" and a == b:
                change["modifiers_changed"] = True
            changes[key] = change
        result[section] = changes
    return result


def sync_local_save(
    svc: BuildService, slot: str, source: Path | None = None, reload: str | None = None
) -> Path:
    if reload not in (None, "source", "keep"):
        raise ValueError("reload must be 'source' or 'keep'.")
    snapshot = get_pob_slot_snapshot_path(slot)
    link = snapshot.with_suffix(".source.json")
    tracked = json.loads(link.read_text(encoding="utf-8")) if link.exists() else None
    if source is None:
        if not tracked:
            raise ValueError(f"Slot {slot!r} has no local PoB2 source.")
        source = Path(tracked["source_path"])
    if tracked and source != Path(tracked["source_path"]):
        tracked = None
    if reload == "keep" and not tracked:
        raise ValueError("Use keep only with the slot's tracked source.")
    raw = source.read_bytes()
    fingerprint = hashlib.sha256(raw).hexdigest()
    if tracked:
        current = snapshot.read_text(encoding="utf-8")
        if reload != "source" and fingerprint == tracked["fingerprint"]:
            _hydrate(svc, slot, current)
            return source
        if reload == "keep":
            _hydrate(svc, slot, current)
            tracked["fingerprint"] = fingerprint
            # Acknowledge this disk version while retaining the slot as independently edited.
            tracked["slot_tag"] = None
            write_atomic(link, json.dumps(tracked))
            return source

    xml = raw.decode("utf-8-sig")
    if ET.fromstring(xml).tag != "PathOfBuilding2":
        raise ValueError("Expected a local PathOfBuilding2 XML build.")
    if tracked and reload is None and _tag(current) != tracked["slot_tag"]:
        _hydrate(svc, slot, current)
        before = build_summary(svc, slot)
        with svc._scratch_slot(slot, prefix="source", restore_slot=slot) as scratch:
            svc.load_build(xml, slot=scratch, name=source.stem)
            after = build_summary(svc, scratch)
        raise LocalSaveConflict(slot, source, build_diff(before, after))

    svc.load_build(xml, slot=slot, name=source.stem)
    exported = svc.export_build(slot=slot, fmt="xml")
    save_pob_slot_snapshot(svc, slot, xml=exported)
    metadata = {"source_path": str(source), "fingerprint": fingerprint, "slot_tag": _tag(exported)}
    write_atomic(link, json.dumps(metadata))
    events = slot_events.get()
    if tracked and events is not None:
        events.append({"slot": slot, "source_path": str(source), "action": "reloaded"})
    return source
