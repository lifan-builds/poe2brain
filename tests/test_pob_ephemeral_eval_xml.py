# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""BuildService.ephemeral_slot() isolation and the one-shot `poe2 pob eval-xml` command."""

from __future__ import annotations

import base64
import errno
import gzip
import json
import zlib
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.cli.pob_executors import _LightPobService
from poe2brain.models.builds import BuildStats, DewateredAudit, UnmodeledMechanicWarning
from poe2brain.pob.eval_xml import evaluate_build_xml, resolve_eval_source
from poe2brain.pob.service import BuildService

_XML = '<PathOfBuilding2><Build level="90" className="Monk"/></PathOfBuilding2>'
_STATS = {
    "FullDPS": 12345.0,
    "TotalEHP": 9000.0,
    "Life": 3000.0,
    "EnergyShield": 500.0,
    "Mana": 800.0,
    "FireResist": 75.0,
    "ColdResist": 74.0,
    "LightningResist": 76.0,
    "ChaosResist": 10.0,
    "Str": 100,
    "Dex": 200,
    "Int": 50,
    "ReqStr": 90,
    "ReqDex": 150,
    "ReqInt": 40,
}


class _SlotBridge:
    request_timeout = 30.0

    def __init__(self, *, fail_load: bool = False, stats: dict[str, Any] | None = None) -> None:
        self.slots: dict[str, str] = {"main": "<main/>", "candidate": "<candidate/>"}
        self.active = "candidate"
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail_load = fail_load
        self.stats = stats if stats is not None else _STATS

    def call(self, method: str, params: Any = None, timeout: Any = None) -> dict[str, Any]:
        p = dict(params or {})
        self.calls.append((method, p))
        if method == "list_slots":
            return {
                "activeSlot": self.active,
                "slots": [{"slot": name, "isActive": name == self.active} for name in self.slots],
            }
        if method == "load_build_xml":
            self.slots[p["slot"]] = p["xml"]
            self.active = p["slot"]
            if self.fail_load:
                raise RuntimeError("PoB2 calc failed after slot registration")
            return {"ok": True}
        if method == "clone_slot":
            self.slots[p["target"]] = self.slots[p["source"]]
            return {"ok": True}
        if method == "switch_slot":
            self.active = p["slot"]
            return {"ok": True}
        if method == "delete_slot":
            self.slots.pop(p["slot"], None)
            return {"ok": True}
        if method == "get_build_summary":
            return {"stats": self.stats, "character": {"level": 90, "className": "Monk"}}
        raise AssertionError(f"Unexpected RPC {method}")


def test_ephemeral_slot_restores_prior_active_slot_and_deletes_scratch() -> None:
    bridge = _SlotBridge()
    svc = BuildService(bridge=bridge, owns_bridge=False)  # type: ignore[arg-type]
    saved = dict(bridge.slots)
    with svc.ephemeral_slot("probe") as scratch:
        assert scratch.startswith("__probe_")
        assert scratch not in saved
        bridge.call("load_build_xml", {"slot": scratch, "xml": _XML})
        assert bridge.active == scratch
    assert bridge.slots == saved
    assert bridge.active == "candidate"
    assert [m for m, _ in bridge.calls][-2:] == ["switch_slot", "delete_slot"]


def test_ephemeral_slot_cleans_up_on_exception_and_avoids_existing_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bridge = _SlotBridge()
    bridge.slots["__eval_xml_deadbeef"] = "<user/>"
    hexes = iter(["deadbeef" + "0" * 24, "cafef00d" + "0" * 24])
    monkeypatch.setattr(
        "poe2brain.pob.service.uuid.uuid4", lambda: type("U", (), {"hex": next(hexes)})()
    )
    svc = BuildService(bridge=bridge, owns_bridge=False)  # type: ignore[arg-type]
    saved = dict(bridge.slots)
    with pytest.raises(RuntimeError, match="boom"), svc.ephemeral_slot("eval_xml") as scratch:
        assert scratch == "__eval_xml_cafef00d"
        bridge.call("load_build_xml", {"slot": scratch, "xml": _XML})
        raise RuntimeError("boom")
    assert bridge.slots == saved
    assert bridge.active == "candidate"


def test_scratch_slot_clone_still_restores_and_deletes() -> None:
    bridge = _SlotBridge()
    svc = BuildService(bridge=bridge, owns_bridge=False)  # type: ignore[arg-type]
    with svc._scratch_slot("main", prefix="tmp", restore_slot="main") as scratch:
        assert bridge.slots[scratch] == "<main/>"
    assert scratch not in bridge.slots
    assert bridge.active == "main"
    assert "list_slots" not in [m for m, _ in bridge.calls]


def test_evaluate_build_xml_reports_structured_stats_without_touching_saved_slots() -> None:
    bridge = _SlotBridge()
    svc = BuildService(bridge=bridge, owns_bridge=False)  # type: ignore[arg-type]
    saved = dict(bridge.slots)
    out = evaluate_build_xml(svc, _XML)
    assert bridge.slots == saved
    assert bridge.active == "candidate"
    assert out["dps"]["full_dps"] == 12345.0
    assert out["ehp"] == {
        "total_ehp": 9000.0,
        "life": 3000.0,
        "energy_shield": 500.0,
        "mana": 800.0,
    }
    assert out["resistances"] == {"fire": 75.0, "cold": 74.0, "lightning": 76.0, "chaos": 10.0}
    assert out["attributes"]["dex"] == 200
    assert out["attributes"]["req_dex"] == 150
    assert out["spirit"] is None
    assert out["audit"] is None
    loads = [p for m, p in bridge.calls if m == "load_build_xml"]
    assert len(loads) == 1 and loads[0]["slot"].startswith("__eval_xml_")


def test_evaluate_build_xml_cleans_up_when_load_fails() -> None:
    bridge = _SlotBridge(fail_load=True)
    svc = BuildService(bridge=bridge, owns_bridge=False)  # type: ignore[arg-type]
    saved = dict(bridge.slots)
    with pytest.raises(RuntimeError, match="calc failed"):
        evaluate_build_xml(svc, _XML)
    assert bridge.slots == saved
    assert bridge.active == "candidate"


def test_evaluate_build_xml_audit_and_spirit(monkeypatch: pytest.MonkeyPatch) -> None:
    bridge = _SlotBridge(
        stats={**_STATS, "Spirit": 100, "SpiritUnreserved": 30, "SpiritCalculated": True}
    )
    svc = BuildService(bridge=bridge, owns_bridge=False)  # type: ignore[arg-type]
    seen: list[str] = []

    def _fake_audit(*, slot: str, lang: str | None = None) -> DewateredAudit:
        seen.append(slot)
        assert bridge.active == slot
        return DewateredAudit(
            raw_stats=BuildStats(),
            sustainable_pinnacle_stats=BuildStats(effective_dps=999.0),
            sheet_dps_unreliable=True,
            warning_codes=["gem_studded_weapon_swap_imbalance"],
            warnings=["[CRITICAL] Unmodeled PoB2 mechanic (Gem Studded): swap"],
            unmodeled_mechanics=[
                UnmodeledMechanicWarning(
                    code="gem_studded_weapon_swap_imbalance",
                    skill_or_item="Gem Studded",
                    severity="critical",
                    reason="swap",
                )
            ],
        )

    monkeypatch.setattr(svc, "audit_build", _fake_audit)
    out = evaluate_build_xml(svc, _XML, audit=True)
    assert seen and seen[0].startswith("__eval_xml_")
    assert bridge.active == "candidate"
    assert out["spirit"] is not None
    assert out["audit"]["sustainable_effective_dps"] == 999.0
    assert out["audit"]["sheet_dps_unreliable"] is True
    assert out["audit"]["unmodeled_mechanics"][0]["severity"] == "critical"


def _share_code(xml: str) -> str:
    return base64.urlsafe_b64encode(zlib.compress(xml.encode())).decode()


def test_resolve_eval_source_variants(tmp_path: Path) -> None:
    xml_file = tmp_path / "build.xml"
    xml_file.write_text(_XML, encoding="utf-8")
    assert resolve_eval_source(str(xml_file), None) == (_XML, "xml_file", str(xml_file.resolve()))
    code = _share_code(_XML)
    assert resolve_eval_source(code, None) == (code, "code", None)
    assert resolve_eval_source(None, f"  {code}\n") == (code, "code", None)
    assert resolve_eval_source(_XML, None) == (_XML, "xml", None)
    with pytest.raises(FileNotFoundError):
        resolve_eval_source(str(tmp_path / "missing.xml"), None)
    with pytest.raises(ValueError, match="exactly one"):
        resolve_eval_source(None, None)
    with pytest.raises(ValueError, match="exactly one"):
        resolve_eval_source(str(xml_file), code)


@pytest.mark.parametrize("notes_size", [40, 200])
def test_single_line_build_inputs_survive_filesystem_limits(
    monkeypatch: pytest.MonkeyPatch, notes_size: int
) -> None:
    notes = " ".join(map(str, range(notes_size)))
    xml = (
        '<PathOfBuilding2><Build level="90" targetVersion="0_1" mainSocketGroup="1"/>'
        '<Skills><SkillSet id="1"><Skill enabled="true">'
        '<Gem nameSpec="Spark" level="20" quality="0" enabled="true"/>'
        f"</Skill></SkillSet></Skills><Notes>{notes}</Notes></PathOfBuilding2>"
    )
    code = _share_code(xml)
    assert 256 <= len(code) < 1024
    is_file = Path.is_file

    def probe(path: Path) -> bool:
        assert not str(path).startswith("<"), "raw XML must bypass filesystem probes"
        if str(path) == code:
            raise OSError(errno.ENAMETOOLONG, "File name too long")
        return is_file(path)

    monkeypatch.setattr(Path, "is_file", probe)
    bridge = _SlotBridge()
    service = _LightPobService(bridge)  # type: ignore[arg-type]
    for source, kind in ((code, "code"), (xml, "xml")):
        assert resolve_eval_source(source, None) == (source, kind, None)
        service.load_build(source)
        assert bridge.slots["main"] == xml


def test_cli_eval_xml_json_uses_ephemeral_slot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bridge = _SlotBridge()
    svc = BuildService(bridge=bridge, owns_bridge=False)  # type: ignore[arg-type]
    monkeypatch.setattr("poe2brain.cli.pob_cmds.get_build_service", lambda: svc)
    xml_file = tmp_path / "build.xml"
    xml_file.write_text(_XML, encoding="utf-8")
    saved = dict(bridge.slots)
    res = CliRunner().invoke(app, ["pob", "eval-xml", str(xml_file), "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert data["source_kind"] == "xml_file"
    assert data["dps"]["full_dps"] == 12345.0
    assert data["audit"] is None
    assert bridge.slots == saved
    assert bridge.active == "candidate"

    res_code = CliRunner().invoke(app, ["pob", "eval-xml", "--code", _share_code(_XML)])
    assert res_code.exit_code == 0, res_code.output
    assert "PoB2 eval-xml" in res_code.output
    assert "Spirit not calculated" in res_code.output
    assert bridge.slots == saved


def _fixture_code(fixture_id: str) -> str:
    path = Path(__file__).parent / "fixtures" / "sample_builds.json.gz"
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        rows = json.load(fh)["builds"]
    return next(row["pob_code"] for row in rows if row["fixture_id"] == fixture_id)


def test_real_pob2_eval_xml_audit_leaves_slots_untouched(
    shared_pob_service: BuildService,
) -> None:
    before = shared_pob_service.list_slots()
    out = evaluate_build_xml(
        shared_pob_service,
        _fixture_code("ninja-2026-10-11-huntress-amazon-ice-shot-182e794cb5d9"),
        audit=True,
        lang="en",
    )
    after = shared_pob_service.list_slots()
    assert after["activeSlot"] == before["activeSlot"]
    assert [s["slot"] for s in after["slots"]] == [s["slot"] for s in before["slots"]]
    assert out["dps"]["effective_dps"] > 0
    assert out["ehp"]["total_ehp"] > 0
    assert out["audit"] is not None
    assert isinstance(out["audit"]["warning_codes"], list)
