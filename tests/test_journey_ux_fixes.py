# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Regression tests for real user journey UX, i18n, and `.build` round-trip fixes."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from typer.testing import CliRunner

from poe2brain import cli
from poe2brain.cli import app
from poe2brain.config import GameRealm
from poe2brain.i18n.resolver import resolve_entity
from poe2brain.knowledge.db import GamedataDB
from poe2brain.knowledge.inspectors.anoints import inspect_anoint
from poe2brain.knowledge.inspectors.companions import inspect_boss
from poe2brain.knowledge.inspectors.gems import inspect_gem
from poe2brain.knowledge.inspectors.uniques import inspect_unique
from poe2brain.knowledge.service import KnowledgeService
from poe2brain.mcp.common import format_domain_error
from poe2brain.pob.bridge import Pob2BridgeError
from poe2brain.pob.local_sync import looks_like_build_file_path
from poe2brain.pob.service import BuildService
from poe2brain.setup.doctor import run_doctor


def test_doctor_does_not_prompt_realm_or_force_cn_fix(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv("POE2BRAIN_POB2_DIR", raising=False)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(cli.sys.stderr, "isatty", lambda: True)

    def _boom() -> GameRealm:
        raise AssertionError("Read-only doctor/version must never prompt interactively")

    monkeypatch.setattr(cli, "_prompt_realm", _boom)

    runner = CliRunner()
    res_doc = runner.invoke(app, ["doctor"])
    assert res_doc.exit_code == 0
    assert "uv run poe2 bootstrap pob2 --cn" not in res_doc.stdout
    assert "uv run poe2 bootstrap pob2" in res_doc.stdout

    res_ver = runner.invoke(app, ["status"])
    assert res_ver.exit_code == 0

    diag = run_doctor(check_network=False, home=tmp_path)
    pob_issue = next(i for i in diag["issues"] if i["code"] == "pob2_missing")
    assert pob_issue["fix"] == "uv run poe2 bootstrap pob2"


def test_nonexistent_build_file_path_reports_file_not_found() -> None:
    assert looks_like_build_file_path("nonexistent.xml")
    assert looks_like_build_file_path("/tmp/missing.build")
    assert looks_like_build_file_path("./my_build.json")
    assert not looks_like_build_file_path("eNrtPWtz27ayn6tfwfGde79ESQiA")
    assert not looks_like_build_file_path("https://pobb.in/abc123")

    runner = CliRunner()
    res = runner.invoke(app, ["pob", "load", "/tmp/definitely_missing_poe2_test.build", "--json"])
    assert res.exit_code == 1
    payload = json.loads(res.stdout)
    assert payload["error_type"] == "FileNotFoundError"
    assert "not found" in payload["error"].lower()


def test_domain_error_hints_and_keyerror_unwrapping() -> None:
    gem_err = format_domain_error(LookupError("No live PoE2 1.0.0 gem found matching 'Lightnin'."))
    assert "ascendancy" not in gem_err["hint"].lower()
    assert "poe2 wiki search" in gem_err["hint"]

    boss_err = format_domain_error(LookupError("No PoE2 1.0.0 pinnacle boss found matching 'x'."))
    assert "poe2 wiki boss" in boss_err["hint"]

    asc_err = format_domain_error(LookupError("Unknown ascendancy 'Foo'."))
    assert "poe2 wiki ascendancy" in asc_err["hint"]

    key_err = format_domain_error(KeyError("No market quote found for 'FakeOrb'."))
    assert key_err["error"] == "No market quote found for 'FakeOrb'."

    xml_err = format_domain_error(Pob2BridgeError("no element found: line 1, column 25"))
    assert "bootstrap_pob2.sh" not in xml_err["hint"]
    assert "PathOfBuilding2" in xml_err["hint"]

    pob_err = format_domain_error(Pob2BridgeError("PoB2 bridge exited unexpectedly"))
    assert "bootstrap_pob2.sh" not in pob_err["hint"]
    assert "poe2 bootstrap pob2" in pob_err["hint"]


def test_multilingual_cross_script_search_typos_and_clean_summaries() -> None:
    # Cross-script T2S / S2T resolution & tiered support without Roman suffix
    assert resolve_entity("快速攻击", category="skill") == "Rapid Attacks I"
    assert resolve_entity("快速攻擊", category="skill") == "Rapid Attacks I"
    assert resolve_entity("避雷针") == "Lightning Rod"
    assert resolve_entity("古靈使徒", category="ascendancy") == "Gemling Legionnaire"

    with GamedataDB(auto_sync=False) as db:
        assert inspect_gem(db, "快速攻击").name == "Rapid Attacks I"
        assert inspect_gem(db, "快速攻擊").name == "Rapid Attacks I"

        with pytest.raises(LookupError, match="Did you mean:.*Lightning Arrow"):
            inspect_gem(db, "Lightnin Arow")

        with pytest.raises(LookupError, match="Did you mean:.*Headhunter"):
            inspect_unique(db, "Headhuner")

        anoint_res = inspect_anoint(db, "避雷针", offline_prices=True)
        assert any(m.notable_name == "Lightning Rod" for m in anoint_res.matches)

        # CN/TW pinnacle boss lookup
        assert inspect_boss(db, "灰烬仲裁者").bosses[0].boss_key == "arbiter_of_ash"
        assert inspect_boss(db, "灰燼仲裁者").bosses[0].boss_key == "arbiter_of_ash"
        assert inspect_boss(db, "迷雾之王").bosses[0].boss_key == "king_in_the_mists"

    svc = KnowledgeService()
    tw_hits = svc.search("快速攻擊")
    assert any(r.title == "Rapid Attacks I" for r in tw_hits)

    cn_rod_hits = svc.search("避雷针")
    assert any(r.title == "Lightning Rod" for r in cn_rod_hits)

    la_hits = svc.search("Lightning Arrow")
    assert la_hits
    assert all("slug=None" not in r.summary for r in la_hits)


def test_normalize_ggg_build_json_resolves_cn_tw_ascendancies_and_gems() -> None:
    payload = {
        "name": "cn_test",
        "ascendancy": "万兵之主",
        "passives": [],
        "skills": [
            {"id": "閃電箭矢", "support_skills": ["疾速攻击 II", "快速攻擊"]},
        ],
        "inventory_slots": [],
    }
    normalized = json.loads(BuildService._normalize_ggg_build_json(json.dumps(payload)))
    assert normalized["ascendancy"] == "Master at Arms"
    assert normalized["skills"][0]["id"] == "Lightning Arrow"
    assert normalized["skills"][0]["support_skills"] == ["Rapid Attacks II", "Rapid Attacks I"]

    for alias, expected in (
        ("追猎者", "Pathfinder"),
        ("追獵者", "Pathfinder"),
        ("锐眼", "Deadeye"),
        ("銳眼", "Deadeye"),
        ("萬兵之主", "Master at Arms"),
        ("古灵使徒", "Gemling Legionnaire"),
        ("古靈使徒", "Gemling Legionnaire"),
    ):
        doc = json.loads(
            BuildService._normalize_ggg_build_json(json.dumps({"ascendancy": alias}))
        )
        assert doc["ascendancy"] == expected


def test_ggg_build_round_trip_preserves_flasks_charms_and_warns_unrecognized_gems() -> None:
    from poe2brain.pob.bootstrap import get_pob2_paths

    if not get_pob2_paths().is_ready:
        pytest.skip("Headless PoB2 runtime not initialized")

    code = (Path(__file__).parent / "fixtures" / "iceshot_code.txt").read_text(encoding="utf-8")
    with BuildService() as svc:
        svc.load_build(code, slot="rt_src")
        exported = svc.export_build(slot="rt_src", fmt="ggg_build")
        svc.load_build(exported, slot="rt_dst")
        rt_xml = svc.export_build(slot="rt_dst", fmt="xml")
        root = ET.fromstring(rt_xml)
        equipped_slots = {
            s.attrib["name"]
            for s in root.findall(".//Items/ItemSet/Slot")
            if s.attrib.get("itemId", "0") != "0"
        }
        assert {"Flask 1", "Flask 2", "Charm 1", "Charm 2", "Charm 3"} <= equipped_slots

        cn_doc = json.dumps(
            {
                "name": "cn_wanbing",
                "ascendancy": "万兵之主",
                "passives": [],
                "skills": [
                    {
                        "id": "Ice-Tipped Arrows",
                        "support_skills": ["Rapid Attacks II", "TotallyFakeSupportXYZ"],
                    }
                ],
                "inventory_slots": [],
            },
            ensure_ascii=False,
        )
        stats = svc.load_build(cn_doc, slot="cn_wanbing")
        assert stats.class_name == "Duelist"
        assert stats.ascendancy_name == "Master at Arms"
        assert stats.main_skill == "Ice-Tipped Arrows"
        assert any("TotallyFakeSupportXYZ" in w for w in stats.import_warnings)
