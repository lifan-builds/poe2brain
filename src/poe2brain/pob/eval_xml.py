# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""One-shot PoB2 XML / share-code evaluation inside an ephemeral slot."""

from __future__ import annotations

from typing import Any

from poe2brain.models.builds import BuildStats, DewateredAudit
from poe2brain.pob.audit_session import session_findings
from poe2brain.pob.local_sync import build_input_file


def resolve_eval_source(source: str | None, code: str | None) -> tuple[str, str, str | None]:
    """Return `(build_text, kind, path)` for a `.xml` file path or a raw PoB2 share code / XML."""
    if bool(source) == bool(code):
        raise ValueError("Pass exactly one of <xml_path_or_code> or --code.")
    if code:
        return code.strip(), "code", None
    raw = str(source).strip()
    if (path := build_input_file(raw)) is not None:
        return path.read_text(encoding="utf-8"), "xml_file", str(path.resolve())
    if raw.lower().endswith(".xml"):
        raise FileNotFoundError(f"PoB2 XML file not found: {raw}")
    return raw, "xml" if raw.startswith("<") else "code", None


def _stats_payload(stats: BuildStats) -> dict[str, Any]:
    return {
        "class_name": stats.class_name,
        "ascendancy_name": stats.ascendancy_name,
        "level": stats.level,
        "main_skill": stats.main_skill,
        "calculated_skill_group": stats.calculated_skill_group,
        "dps": {
            "effective_dps": stats.effective_dps,
            "effective_dps_source": stats.effective_dps_source,
            "full_dps": stats.full_dps,
            "combined_dps": stats.combined_dps,
            "total_dps": stats.total_dps,
        },
        "ehp": {
            "total_ehp": stats.total_ehp,
            "life": stats.life,
            "energy_shield": stats.energy_shield,
            "mana": stats.mana,
        },
        "resistances": {
            "fire": stats.fire_resist,
            "cold": stats.cold_resist,
            "lightning": stats.lightning_resist,
            "chaos": stats.chaos_resist,
        },
        "attributes": {
            "str": stats.str_total,
            "dex": stats.dex_total,
            "int": stats.int_total,
            "req_str": stats.req_str,
            "req_dex": stats.req_dex,
            "req_int": stats.req_int,
            "attributes_met": stats.attributes_met,
        },
        "spirit": (
            {
                "total": stats.spirit_total,
                "reserved": stats.spirit_reserved,
                "unreserved": stats.spirit_unreserved,
            }
            if stats.spirit_calculated
            else None
        ),
        "import_warnings": list(stats.import_warnings),
    }


def _audit_payload(audit: DewateredAudit) -> dict[str, Any]:
    return {
        "sustainable_effective_dps": audit.sustainable_pinnacle_stats.effective_dps,
        "sustainable_total_ehp": audit.sustainable_pinnacle_stats.total_ehp,
        "dps_inflation_pct": audit.dps_inflation_pct,
        "ehp_inflation_pct": audit.ehp_inflation_pct,
        "sheet_dps_unreliable": audit.sheet_dps_unreliable,
        "pinnacle_ready": audit.pinnacle_ready,
        "warning_codes": list(audit.warning_codes),
        "warnings": list(audit.warnings),
        "unmodeled_mechanics": [m.model_dump(mode="json") for m in audit.unmodeled_mechanics],
    }


def evaluate_build_xml(
    service: Any,
    build_text: str,
    *,
    audit: bool = False,
    lang: str | None = None,
) -> dict[str, Any]:
    """Load `build_text` into an ephemeral slot, evaluate it, and leave saved slots untouched."""
    with service.ephemeral_slot("eval_xml") as scratch:
        stats = service.load_build(build_text, slot=scratch)
        report = service.audit_build(slot=scratch, lang=lang) if audit else None
        out = _stats_payload(stats)
        if report is None:
            session = session_findings(
                service.inspect_build(scratch, include_item_raw=True),
                level=stats.level,
                include_combo=True,
            )
            out["pob_blindspots"] = [m.model_dump(mode="json") for m in session.warnings]
    out["audit"] = _audit_payload(report) if report is not None else None
    return out
