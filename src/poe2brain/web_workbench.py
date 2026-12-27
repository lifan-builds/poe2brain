# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Per-request PoB2 workbench. The browser owns the exported snapshots and undo stack."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints

from poe2brain.config import get_pob_slot_snapshot_path
from poe2brain.pob.service import BuildService
from poe2brain.pob.slots import CHARM_SLOTS, EQUIPMENT_SLOTS, FLASK_SLOTS, weapon_set_for_slot
from poe2brain.upgrade_auditor import _load_source_into_scratch

MAX_POB_CODE_CHARS = 400_000
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Code = Annotated[Text, Field(max_length=MAX_POB_CODE_CHARS)]


class Requirements(BaseModel, extra="forbid"):
    affixes: list[Text] = Field(default_factory=list, max_length=32)
    life_leech: bool = False
    trigger: bool = False
    flask: bool = False


class LoadRequest(BaseModel, extra="forbid"):
    requirements: Requirements = Field(default_factory=Requirements)
    pob_code: Code | None = None
    slot: Text | None = None


class PathRequest(BaseModel, extra="forbid"):
    pob_code: Code
    path_to: Text | int


class TogglePassive(BaseModel, extra="forbid"):
    op: Literal["toggle_passive"]
    path_to: Text | int


class SwapItem(BaseModel, extra="forbid"):
    equip_slot: Text
    item_text: Text


class EquipItem(SwapItem):
    op: Literal["equip"]


class Swap(BaseModel, extra="forbid"):
    op: Literal["swap"]
    items: list[SwapItem] = Field(min_length=1, max_length=len(EQUIPMENT_SLOTS))
    cost_divine: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class GemChange(BaseModel, extra="forbid"):
    op: Literal["set", "replace_support"]
    gem: Text
    level: int | None = None
    quality: int | None = None
    support: Text | None = None


class EditRequest(BaseModel, extra="forbid"):
    pob_code: Code
    requirements: Requirements = Field(default_factory=Requirements)
    edit: TogglePassive | EquipItem | Swap | GemChange = Field(discriminator="op")


WORKBENCH_ROUTES = {
    "/api/workbench/load": LoadRequest,
    "/api/workbench/path": PathRequest,
    "/api/workbench/edit": EditRequest,
}


def _summary(build: dict[str, Any]) -> dict[str, float | None]:
    # Read the raw output so absent metrics stay null. FullDPS can include other groups.
    raw = build["raw_pob_stats"]
    actors = (raw.get("PlayerSkillDPS"), raw.get("MinionSkillDPS"))
    return {
        "main_skill_dps": max((v for v in actors if v is not None), default=None)
        if build["stats"].main_skill
        else None,
        "total_ehp": raw.get("TotalEHP"),
        "life": raw.get("Life"),
        "energy_shield": raw.get("EnergyShield"),
        "fire_resist": raw.get("FireResist"),
        "cold_resist": raw.get("ColdResist"),
        "lightning_resist": raw.get("LightningResist"),
        "chaos_resist": raw.get("ChaosResist"),
        "spirit_total": raw.get("Spirit") if raw.get("SpiritCalculated") else None,
        "spirit_unreserved": raw.get("SpiritUnreserved") if raw.get("SpiritCalculated") else None,
    }


def _diagnose(build: dict[str, Any], goals: Requirements) -> dict[str, Any]:
    """Explain the selected skill with the same configured PoB outputs as the stat table."""
    main = build["raw_pob_stats"]
    unknown = [{"source": mod["source"], "detail": mod["line"]} for mod in build["unparsed"]]
    unknown.extend({"source": "PoB2", "detail": x} for x in build["unmodeled_1_0_elements"])
    unknown.extend(
        {"source": "Import", "detail": x}
        for x in build["stats"].import_warnings
        if not x.startswith("unmodeled_1_0_elements:")
    )
    for missing in build["weapon_swap"].get("unavailableSets", ()):
        unknown.append({"source": "weaponSwap.alternateSets", "detail": f"Weapon set {missing}"})
    by_set = {main.get("CalculatedWeaponSet"): main}
    for alt in build["weapon_swap"].get("alternateSets", ()):
        stats = alt["stats"]
        by_set[stats.get("CalculatedWeaponSet")] = stats
    sets = [
        _diagnose_set(number, raw, build["items"], goals, unknown) for number, raw in by_set.items()
    ]
    return {"sets": sets, "unmodeled": unknown}


def _diagnose_set(
    number: int | None,
    raw: dict[str, Any],
    items: list[dict[str, Any]],
    goals: Requirements,
    unknown: list[dict[str, str]],
) -> dict[str, Any]:
    findings = []

    def add(
        kind: str,
        source: str,
        value: float | None = None,
        target: float | None = None,
        detail: str = "",
    ) -> None:
        findings.append(
            {"kind": kind, "source": source, "value": value, "target": target, "detail": detail}
        )

    for attr in ("Str", "Dex", "Int"):
        req, have = raw.get("Req" + attr), raw.get(attr)
        if have is not None and req is not None and have < req:
            add(attr, attr + " / Req" + attr, have, req)
    if not raw.get("SpiritCalculated"):
        unknown.append({"source": f"{number} · SpiritCalculated", "detail": "Spirit"})
    elif raw["SpiritUnreserved"] < 0:
        add("spirit", "SpiritUnreserved", raw["SpiritUnreserved"], 0)
    available, cost = raw.get("ManaUnreserved"), raw.get("ManaCost")
    pool = "ManaUnreserved"
    if raw.get("EnergyShieldProtectsMana"):
        shield = raw.get("EnergyShield")
        available = available + shield if available is not None and shield is not None else None
        pool += " + EnergyShield"
    if available is not None and cost is not None and cost > 0 and cost > available:
        add("mana", pool + " / ManaCost", available, cost)
    elif raw.get("ManaCostWarning"):
        add("mana", "ManaCostWarning")
    for element in ("Fire", "Cold", "Lightning", "Chaos"):
        key = element + "Resist"
        value, missing = raw.get(key), raw.get("Missing" + key)
        if value is not None and missing and missing > 0:
            add(key, key + " / Missing" + key, value, value + missing)
    if raw.get("TriggeredBy") or goals.trigger:
        rate = raw.get("SkillTriggerRate")
        if rate is None:
            unknown.append(
                {
                    "source": f"{number} · SkillTriggerRate",
                    "detail": raw.get("TriggeredBy") or "Trigger",
                }
            )
        elif rate <= 0:
            add("trigger", "SkillTriggerRate", rate, detail=raw.get("TriggeredBy") or "")
    leech = raw.get("LifeLeechRateTotal")
    if goals.life_leech and leech is None:
        unknown.append({"source": f"{number} · LifeLeechRateTotal", "detail": "Life leech"})
    elif goals.life_leech and leech <= 0:
        add("leech", "LifeLeechRateTotal", raw.get("LifeLeechRateTotal"))
    gear = [item for item in items if weapon_set_for_slot(item["slot"]) in (None, number)]
    if goals.flask and not any(it["slot"] in FLASK_SLOTS and it["active"] for it in gear):
        add("flask", "items[].active")
    mods = {
        line.casefold()
        for it in gear
        if it["slot"] not in (*FLASK_SLOTS, *CHARM_SLOTS) or it["active"]
        for line in it["activeModLines"]
    }
    for line in goals.affixes:
        if line.casefold() not in mods:
            add("affix", "items[].activeModLines", detail=line)
    dps = [raw[k] for k in ("PlayerSkillDPS", "MinionSkillDPS") if raw.get(k) is not None]
    return {
        "weapon_set": number,
        "skill": raw.get("CalculatedSkillName"),
        "findings": findings,
        "main_skill_dps": max(dps, default=None) if raw.get("CalculatedSkillName") else None,
        "total_ehp": raw.get("TotalEHP"),
    }


def _passive_path(svc: BuildService, slot: str, target: str | int) -> dict[str, Any]:
    result = svc._search_tree_nodes(slot=slot, path_to=target)
    return {
        **result["matches"][0],
        "path_node_ids": result["path_node_ids"],
        "point_cost": result["point_cost"],
    }


def execute_workbench(
    svc: BuildService, req: LoadRequest | PathRequest | EditRequest
) -> dict[str, Any]:
    source = req.pob_code
    active = svc.list_slots()["activeSlot"]
    origin = active
    if isinstance(req, LoadRequest):
        if (source is None) == (req.slot is None):
            raise ValueError("Supply exactly one PoB code, URL or saved slot.")
        if req.slot:
            snapshot = get_pob_slot_snapshot_path(req.slot)
            if snapshot.is_file():
                source = snapshot.read_text(encoding="utf-8")
            else:
                origin = req.slot

    with svc._scratch_slot(origin, prefix="web", restore_slot=active) as slot:
        if source is not None:
            _load_source_into_scratch(
                svc,
                source,
                scratch_slot=slot,
                allow_file_paths=False,
                allow_remote_urls=isinstance(req, LoadRequest),
            )
        if isinstance(req, PathRequest):
            return {"path": _passive_path(svc, slot, req.path_to)}

        build = svc.inspect_build(slot, diagnose=True)
        summary = _summary(build)
        result: dict[str, Any] = {}
        diagnosis = _diagnose(build, req.requirements)
        if isinstance(req, LoadRequest):
            result["import_warnings"] = build["stats"].import_warnings
        if isinstance(req, EditRequest):
            edit = req.edit
            if isinstance(edit, TogglePassive):
                route = _passive_path(svc, slot, edit.path_to)
                result["path"] = route
                nodes = route["path_node_ids"]
                if nodes is None:
                    raise ValueError("This passive is unreachable from the current tree.")
                report = svc.what_if(
                    slot=slot,
                    apply=True,
                    alloc_node_ids=nodes,
                    dealloc_node_ids=None if nodes else [route["node_id"]],
                )
            elif isinstance(edit, (EquipItem, Swap)):
                changes = edit.items if isinstance(edit, Swap) else [edit]
                equip = {item.equip_slot: item.item_text for item in changes}
                if len(equip) != len(changes):
                    raise ValueError("Each slot may be replaced only once per swap.")
                if not equip.keys() <= set(EQUIPMENT_SLOTS):
                    raise ValueError("Unknown equipment slot.")
                report = svc.what_if(slot=slot, apply=True, equip_items=equip)
                result["swap"] = {
                    "slots": list(equip),
                    "source": "clipboard",
                    "cost_divine": edit.cost_divine if isinstance(edit, Swap) else None,
                }
            else:
                group = build["skills"]["mainSocketGroup"]
                change = edit.model_dump(exclude_none=True)
                report = svc.what_if(
                    slot=slot, apply=True, gem_edits=[{"skill_group": group, **change}]
                )
            if not report.applied:
                raise ValueError(" ".join(report.no_op_reasons))
            build = svc.inspect_build(slot, diagnose=True)
            if "swap" in result:
                # Evaluate the final scratch loadout so a new offhand can depend on
                # a new main hand. Nothing reaches the undo stack until all slots fit.
                valid = {it["slot"] for it in build["items"] if it["validForSlot"]}
                for target in result["swap"]["slots"]:
                    if target not in valid:
                        raise ValueError(f"Item cannot be equipped in {target}.")
            result["previous_diagnosis"] = diagnosis
            diagnosis = _diagnose(build, req.requirements)
            before = summary
            summary = _summary(build)
            prior = result["previous_diagnosis"]["sets"][0]
            current = diagnosis["sets"][0]
            same_skill = (
                current["skill"] is not None
                and prior["skill"] == current["skill"]
                and prior["weapon_set"] == current["weapon_set"]
            )
            result.update(
                before=before,
                delta={
                    k: value - before[k]
                    if value is not None
                    and before[k] is not None
                    and (k != "main_skill_dps" or same_skill)
                    else None
                    for k, value in summary.items()
                },
            )
        skills = build["skills"]
        gems = [
            {k: gem[k] for k in ("name", "level", "quality", "isSupport")}
            for group in skills["socketGroups"]
            if group["isMainSkill"]
            for gem in group["gems"]
        ]
        return {
            **result,
            "diagnosis": diagnosis,
            "pob_code": svc.export_build(slot, fmt="code"),
            "main_skill": build["stats"].main_skill,
            "skill_group": skills["mainSocketGroup"],
            "gems": gems,
            "items": {item["slot"]: item["name"] for item in build["items"]},
            "summary": summary,
        }
