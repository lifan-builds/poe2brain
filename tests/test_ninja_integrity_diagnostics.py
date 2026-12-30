# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""poe.ninja heatmap `export_incomplete` and `filter_ignored` integrity diagnostics."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.ninja.heatmap import (
    NinjaIntegrityDiagnostic,
    build_passive_heatmap,
    build_skill_population,
    load_pob2_xml_corpus,
)
from poe2brain.ninja.store import BuildStore


def encode_pob2_xml_to_code(xml: str) -> str:
    import base64
    import zlib

    return base64.urlsafe_b64encode(zlib.compress(xml.encode("utf-8"))).decode("ascii")

_RING = "Rarity: RARE\nDoom Loop\nRuby Ring\nImplicits: 0\n+10% to Fire Resistance"


def _xml(
    nodes: list[int],
    skills: list[tuple[str, list[str]]],
    *,
    items: bool = True,
) -> str:
    skill_tags = "".join(
        f'<Skill enabled="true" label="{active}"><Gem nameSpec="{active}" level="20"/>'
        + "".join(f'<Gem nameSpec="{s}" level="1"/>' for s in sups)
        + "</Skill>"
        for active, sups in skills
    )
    item_xml = f'<Item id="1">\n{_RING}\n</Item>' if items else ""
    slot_xml = '<Slot name="Ring 1" itemId="1"/>' if items else ""
    return (
        '<PathOfBuilding2><Build level="95" className="Ranger" ascendClassName="Pathfinder" '
        'mainSocketGroup="1"/>'
        f'<Tree activeSpec="1"><Spec treeVersion="1_0" nodes="{",".join(map(str, nodes))}"/>'
        "</Tree>"
        f'<Skills activeSkillSet="1"><SkillSet id="1">{skill_tags}</SkillSet></Skills>'
        f'<Items activeItemSet="1">{item_xml}<ItemSet id="1">{slot_xml}</ItemSet></Items>'
        "</PathOfBuilding2>"
    )


_FULL = _xml([50459, 1583, 2814], [("Oil Grenade", ["Short Fuse II"])])
_NO_PASSIVES = _xml([], [("Oil Grenade", ["Short Fuse II"])])
_NO_SKILLS = _xml([50459, 1583, 2814], [])
_NO_ITEMS = _xml([50459, 1583, 44605], [("Oil Grenade", [])], items=False)


def test_passive_heatmap_excludes_truncated_exports_from_percentages() -> None:
    report = build_passive_heatmap([_FULL, _NO_PASSIVES, "<NotPoB/>", _NO_ITEMS])
    assert report.sample_size == 2
    assert report.nodes[2814].pct == 50.0
    assert report.nodes[50459].pct == 100.0
    (diag,) = report.diagnostics
    assert diag.code == "export_incomplete"
    assert diag.counts == {
        "total": 4,
        "used": 2,
        "parse_failed": 1,
        "missing_passives": 1,
        "missing_items": 1,
    }
    assert "2 of 4 export(s) excluded from passives percentages" in diag.message


def test_skill_population_excludes_exports_without_skills() -> None:
    report = build_skill_population([_FULL, _NO_SKILLS, _NO_PASSIVES])
    assert report.sample_size == 2
    assert report.skills[0].skill_name == "Oil Grenade"
    assert report.skills[0].pct == 100.0
    (diag,) = report.diagnostics
    assert diag.counts["missing_skills"] == 1
    assert diag.counts["used"] == 2


def test_complete_corpus_has_no_diagnostics() -> None:
    assert build_passive_heatmap([_FULL, _FULL]).diagnostics == []
    assert build_skill_population([_FULL]).diagnostics == []


def test_items_only_gap_is_reported_but_kept() -> None:
    report = build_passive_heatmap([_FULL, _NO_ITEMS])
    assert report.sample_size == 2
    (diag,) = report.diagnostics
    assert diag.counts["missing_items"] == 1
    assert diag.message.startswith("Incomplete exports kept in passives percentages")


def test_loader_reports_skipped_exports_and_ignored_offline_filters(tmp_path: Path) -> None:
    xml_dir = tmp_path / "xmls"
    xml_dir.mkdir()
    (xml_dir / "01.xml").write_text(_FULL, encoding="utf-8")
    (xml_dir / "02.xml").write_text("definitely not a share code", encoding="utf-8")
    (xml_dir / "03.xml").write_bytes(b"\xff\xfe\x00bad")
    diagnostics: list[NinjaIntegrityDiagnostic] = []
    corpus = load_pob2_xml_corpus(
        xml_dir=xml_dir,
        league="Standard",
        mode="hc_trade",
        ascendancy="Pathfinder",
        skill="Oil Grenade",
        min_level=90,
        diagnostics=diagnostics,
    )
    assert len(corpus) == 1
    incomplete = [d for d in diagnostics if d.code == "export_incomplete"]
    assert incomplete[0].counts == {"loaded": 1, "decode_failed": 1, "unreadable": 1}
    ignored = {d.filter: d for d in diagnostics if d.code == "filter_ignored"}
    assert set(ignored) == {"ascendancy", "skill", "min_level", "league", "mode"}
    assert ignored["min_level"].value == "90"
    assert ignored["skill"].counts == {"unfiltered_offline_builds": 1}

    defaults: list[NinjaIntegrityDiagnostic] = []
    load_pob2_xml_corpus(xml_texts=[_FULL], diagnostics=defaults)
    assert defaults == []
    assert load_pob2_xml_corpus(xml_texts=[_FULL]) == [_FULL]


def test_loader_store_diagnostics(tmp_path: Path) -> None:
    store = BuildStore(tmp_path / "builds.sqlite")
    rows = [("a", encode_pob2_xml_to_code(_FULL)), ("b", "not-a-code"), ("c", "")]
    for name, code in rows:
        store.upsert_build(
            {
                "account": name,
                "character": name,
                "league": "Conquerors of Wraeclast",
                "class_name": "Ranger",
                "ascendancy_name": "Pathfinder",
                "level": 95,
                "main_skill": "Oil Grenade",
                "pob_code": code,
            }
        )
    diagnostics: list[NinjaIntegrityDiagnostic] = []
    corpus = load_pob2_xml_corpus(
        build_store=store, ascendancy="Pathfinder", diagnostics=diagnostics
    )
    assert len(corpus) == 1
    (diag,) = diagnostics
    assert diag.code == "export_incomplete"
    assert diag.counts == {"loaded": 1, "missing_pob_code": 1, "decode_failed": 1}

    bad_mode: list[NinjaIntegrityDiagnostic] = []
    assert load_pob2_xml_corpus(build_store=store, mode="sc_ssf", diagnostics=bad_mode) == []
    (mode_diag,) = bad_mode
    assert (mode_diag.code, mode_diag.filter, mode_diag.value) == (
        "filter_ignored",
        "mode",
        "sc_ssf",
    )


def test_mixed_corpus_only_filters_store_rows(tmp_path: Path) -> None:
    store = BuildStore(tmp_path / "builds.sqlite")
    for name, league, mode in (
        ("match", "Standard", "hc_trade"),
        ("other_mode", "Standard", "sc_trade"),
        ("other_league", "Conquerors of Wraeclast", "hc_trade"),
    ):
        store.upsert_build(
            {
                "account": name,
                "character": name,
                "league": league,
                "mode": mode,
                "level": 90,
                "pob_code": encode_pob2_xml_to_code(_FULL),
            }
        )
    diagnostics: list[NinjaIntegrityDiagnostic] = []
    corpus = load_pob2_xml_corpus(
        xml_texts=[_NO_PASSIVES],
        build_store=store,
        league="Standard",
        mode="hc_trade",
        diagnostics=diagnostics,
    )
    assert corpus == [_NO_PASSIVES, _FULL]
    assert {(d.filter, d.value) for d in diagnostics if d.code == "filter_ignored"} == {
        ("league", "Standard"),
        ("mode", "hc_trade"),
    }
    assert all(d.counts == {"unfiltered_offline_builds": 1} for d in diagnostics)


@pytest.mark.parametrize(
    ("xml", "passives", "skills"),
    [(_NO_PASSIVES, False, True), (_NO_SKILLS, True, False), (_xml([], []), False, False)],
)
def test_cli_heatmap_independent_samples(
    tmp_path: Path, xml: str, passives: bool, skills: bool
) -> None:
    (tmp_path / "build.xml").write_text(xml, encoding="utf-8")
    res = CliRunner().invoke(app, ["ninja", "heatmap", "--xml-dir", str(tmp_path)])
    assert res.exit_code == 0, res.output
    stdout = " ".join(res.stdout.split())
    assert ("Avg pts=" in stdout) is passives
    assert ("Skill & Support Population (n=1)" in stdout) is skills
    assert ("No PoB2 XML builds matched" in stdout) is (not passives and not skills)

    # Rich can wrap the skill name across rows, with other columns in between.
    border = "│" if "│" in res.stdout else "|"
    first_column = " ".join(
        line.split(border)[1].strip() for line in res.stdout.splitlines() if line.startswith(border)
    )
    assert ("Oil Grenade" in first_column) is skills


def test_cli_heatmap_surfaces_diagnostics(tmp_path: Path) -> None:
    xml_dir = tmp_path / "xmls"
    xml_dir.mkdir()
    (xml_dir / "01.xml").write_text(_FULL, encoding="utf-8")
    (xml_dir / "02.xml").write_text(_NO_PASSIVES, encoding="utf-8")
    runner = CliRunner()
    res = runner.invoke(
        app,
        ["ninja", "heatmap", "--xml-dir", str(xml_dir), "--ascendancy", "Pathfinder", "--json"],
    )
    assert res.exit_code == 0, res.output
    payload = json.loads(res.stdout)
    assert payload["sample_size"] == 1
    codes = [(d["code"], d.get("filter")) for d in payload["diagnostics"]]
    assert ("filter_ignored", "ascendancy") in codes
    assert ("export_incomplete", None) in codes
    assert payload["passive_heatmap"]["diagnostics"][0]["counts"]["missing_passives"] == 1

    res_md = runner.invoke(
        app, ["ninja", "heatmap", "--xml-dir", str(xml_dir), "--skill", "Spark", "--markdown"]
    )
    assert res_md.exit_code == 0, res_md.output
    assert "> **filter_ignored**: skill='Spark' only filters BuildStore rows" in res_md.stdout

    res_term = runner.invoke(app, ["ninja", "heatmap", "--xml-dir", str(xml_dir)])
    assert res_term.exit_code == 0, res_term.output
    stdout = " ".join(res_term.stdout.split())
    assert "export_incomplete:" in stdout
    assert "Skill & Support Population (n=2)" in stdout
