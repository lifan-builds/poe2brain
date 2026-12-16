# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PR-2 gates: Layer 1 Mechanic Interaction Graph (`poe2brain.discovery.mig`)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import jsonschema
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from benchmarks.discovery.evaluator.mig_recall import critical_edge_recall  # noqa: E402
from benchmarks.discovery.evaluator.zero_hardcoding_audit import rename_snapshot  # noqa: E402
from benchmarks.discovery.snapshot_builder import build_benchmark  # noqa: E402

from poe2brain.discovery.mig import EDGE_TYPES, MechanicGraph, MigEdge, build_mig  # noqa: E402
from poe2brain.discovery.mig.extract_glossary import extract_glossary  # noqa: E402
from poe2brain.discovery.mig.extract_statid import statid_edges  # noqa: E402
from poe2brain.discovery.mig.extract_text import extract_line  # noqa: E402
from poe2brain.discovery.mig.extract_types import extract_entity_types  # noqa: E402
from poe2brain.discovery.mig.pob2_blindspot import (  # noqa: E402
    blindspot_edges,
    find_pob2_src,
    load_blindspots,
)


@pytest.fixture(autouse=True)
def _isolated_parse_coverage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import poe2brain.discovery.mig.pob2_blindspot as blindspot

    monkeypatch.setattr(blindspot, "default_coverage_path", lambda: tmp_path / "coverage.json")


MIG_SCHEMA = json.loads(
    (REPO_ROOT / "benchmarks/discovery/schemas/mig_edge_schema.json").read_text(encoding="utf-8")
)


def test_glossary_masks_each_line_once_and_keeps_first_verbatim_match() -> None:
    raw = ["Pyre's staff", "Embers and Cold Sparks", "A second Ember"]
    facts = [
        {"fid": f"F{i}", "term": term, "statement": "Gain 1 Rage", "fact_class": "glossary"}
        for i, term in enumerate(["Ember", "Cold Spark", "Spark", "Pyre", "Staff", "Em"])
    ]
    calls = []

    def mask(line: str) -> str:
        calls.append(line)
        return line.replace("Pyre", "Ember")

    ent = {"eid": "E1", "text": raw[:1], "quality_text": raw[1:2], "alt_quality_text": raw[2:]}
    edges = extract_glossary({"entities": [ent], "mechanics_facts": facts}, mask)
    assert [ln for ln in calls if ln in raw] == raw
    assert [(e.src, e.evidence[-1]) for e in edges if e.type == "enables"] == [
        ("F0", raw[1]),
        ("F1", raw[1]),
        ("F2", raw[1]),
        ("F4", raw[0]),
    ]
    assert [e.evidence for e in edges if e.src == "E1"] == [
        ("Gain 1 Rage", line) for line in (raw[1], raw[1], raw[1], raw[0])
    ]


@pytest.fixture(scope="module")
def cases(tmp_path_factory: pytest.TempPathFactory) -> list[tuple[dict, dict]]:
    out = tmp_path_factory.mktemp("mig_bench")
    build_benchmark(out)
    return [
        (
            json.loads(f.read_text("utf-8")),
            json.loads((out / "ground_truth" / f"{f.stem}.gt.json").read_text("utf-8")),
        )
        for f in sorted((out / "fixtures").glob("SNAP-*.json"))
    ]


@pytest.mark.parametrize("use_pob2", [True, False])
def test_critical_edge_recall_at_least_90_percent_across_12_cases(
    cases: list[tuple[dict, dict]], use_pob2: bool
) -> None:
    rows = [
        critical_edge_recall(gt, build_mig(snap, use_pob2=use_pob2).edges) for snap, gt in cases
    ]
    matched, total = sum(r["matched"] for r in rows), sum(r["total"] for r in rows)
    assert len(rows) == 12 and total >= 30
    misses = [
        (r["case"], e["edge"], e["type"]) for r in rows for e in r["edges"] if not e["recalled"]
    ]
    assert matched / total >= 0.9, misses
    assert all(r["recall"] >= 0.5 for r in rows), misses


@pytest.mark.parametrize("use_pob2", [True, False])
def test_random_token_rename_keeps_eid_level_edges_identical(
    cases: list[tuple[dict, dict]], use_pob2: bool
) -> None:
    for seed, (snap, gt) in enumerate(cases):
        renamed = rename_snapshot(snap, seed=seed)
        assert {e["name"] for e in renamed["entities"]}.isdisjoint(
            {e["name"] for e in snap["entities"]}
        )
        a, b = build_mig(snap, use_pob2=use_pob2), build_mig(renamed, use_pob2=use_pob2)
        assert a.edge_keys() == b.edge_keys(), gt["case_ref"]


def test_mig_edges_validate_and_cover_all_12_edge_types(cases: list[tuple[dict, dict]]) -> None:
    seen: set[str] = set()
    for snap, _gt in cases:
        graph = build_mig(snap)
        for edge in graph.edges:
            jsonschema.validate(edge.to_json(), MIG_SCHEMA)
        seen |= {e.type for e in graph.edges}
        assert graph.meta["edge_type_counts"] == graph.type_counts()
    assert set(EDGE_TYPES) == set(MIG_SCHEMA["properties"]["type"]["enum"])
    expected = set(EDGE_TYPES) - (set() if find_pob2_src() else {"bypasses_pob2_stat_id"})
    assert expected <= seen


def test_graph_multigraph_semantics() -> None:
    g = MechanicGraph()
    for t in EDGE_TYPES:
        g.add(MigEdge("E00000001", "q:x", t, "stat_template", ("line a",)))
    g.add(MigEdge("E00000001", "q:x", "enables", "stat_template", ("line b",)))
    g.add(MigEdge("E00000001", "q:x", "enables", "skill_types_rpn", ("skill_type:Meta",)))
    assert len(g) == len(EDGE_TYPES) + 1
    merged = next(e for e in g.of_type("enables") if e.extractor == "stat_template")
    assert merged.evidence == ("line a", "line b")
    assert len(g.touching("q:x")) == len(g.successors("E00000001")) == len(g)
    with pytest.raises(ValueError):
        MigEdge("a", "b", "not_a_type", "stat_template", ("x",))
    with pytest.raises(ValueError):
        MigEdge("a", "b", "enables", "stat_template", ())


def test_text_templates_emit_typed_edges_with_gain_and_bound() -> None:
    def kinds(line: str) -> dict[str, MigEdge]:
        return {e.type: e for e in extract_line("E1", line, "stat_template")}

    inherit = kinds(
        "Once Ignited, Oil Ground adds 150% of this Attack's Fire Damage as unscalable "
        "Damage to the Ignite"
    )["inherits_weapon_or_hit"]
    assert (inherit.dst, inherit.gain) == ("q:ignite_magnitude", 1.5)
    per = {
        e.dst
        for e in extract_line(
            "E1", "10% more Magnitude of Damaging Ailments per Stage", "stat_template"
        )
        if e.type == "scales_per_stack_or_projectile"
    }
    assert per == {"q:per_stage", "q:ailment_magnitude"}
    cap = kinds("25% reduced maximum Mana")["caps_or_clamps"]
    assert (cap.dst, cap.gain, cap.bound) == ("q:max_mana", -0.25, "reduced_maximum")
    conv = kinds("Deals 50% of Ignite Magnitude as unscalable Fire damage")[
        "modifies_tag_or_conversion"
    ]
    assert (conv.src, conv.dst, conv.gain) == ("q:ignite_magnitude", "E1", 0.5)
    assert "copies_entity" in kinds("Projectiles which shatter Mirrors are copied 7 times")
    assert "stores_and_releases" in kinds("Remnants store 35% of Minion maximum Life")
    when = kinds("Gains 50 base Energy when a Minion is killed, modified by the Minion's Power")
    assert when["triggers_on_event"].src == "ev:kill" and "produces_resource" in when


def test_stat_id_tokenizer_and_skill_types() -> None:
    def types(stat: str) -> set[str]:
        return {e.type for e in statid_edges("E1", stat)}

    assert "inherits_weapon_or_hit" in types(
        "base_ignite_permyriad_to_add_as_unscalable_damage_to_ground"
    )
    assert "scales_per_stack_or_projectile" in types("damage_+%_per_frenzy_charge")
    assert {"triggers_on_event", "consumes_resource"} <= types(
        "support_atmospheric_mana_spells_usable_without_mana_cost_for_X_ms_on_reaching_low_mana"
    )
    assert "caps_or_clamps" in types("returning_projectiles_cannot_trigger_mirror_nova")
    ent = {"eid": "E1", "skill_types": ["Merging", "Detonator", "Persistent", "TriggersOtherSkill"]}
    assert {e.type for e in extract_entity_types(ent)} == {
        "scales_per_stack_or_projectile",
        "consumes_resource",
        "persists_across_weapon_swap",
        "triggers_on_event",
    }


def test_pob2_blindspot_scanner_with_synthetic_checkout_and_offline(tmp_path: Path) -> None:
    src = tmp_path / "src"
    (src / "Data").mkdir(parents=True)
    (src / "Modules").mkdir()
    (src / "Data" / "ModCache.lua").write_text(
        'c["Hits inflict Mystery for 8 seconds"]={nil,"Hits inflict Mystery for 8 seconds "}\n'
        'c["Deal 30% of Excess damage nearby"]='
        '{{[1]={name="Damage",type="BASE",value=30}}," Excess "}\n'
        'c["10% increased Damage"]={{[1]={name="Damage",type="INC",value=10}},nil}\n',
        encoding="utf-8",
    )
    (src / "Data" / "SkillStatMap.lua").write_text('["mapped_damage_per_stage"] = {\n}', "utf-8")
    (src / "Modules" / "CalcOffence.lua").write_text('local x = "handled_trigger_on_kill"', "utf-8")
    spots = load_blindspots(src)
    assert spots.available
    snap = {
        "entities": [
            {
                "eid": "E1",
                "kind": "unique",
                "name": "Alpha",
                "text": [
                    "Hits inflict Mystery for 3 seconds",
                    "Deal 30% of Excess damage nearby",
                    "12% increased Damage",
                ],
                "stat_ids": [
                    "mapped_damage_per_stage",
                    "handled_trigger_on_kill",
                    "unmapped_damage_per_stage",
                    "display_only_cosmetic",
                ],
            }
        ]
    }
    edges = blindspot_edges(snap, spots)
    assert sorted((e.extractor, e.condition, e.evidence[0]) for e in edges) == [
        ("pob2_modcache_nil", "nil", "Hits inflict Mystery for 3 seconds"),
        ("pob2_modcache_nil", "partial", "Deal 30% of Excess damage nearby"),
        ("pob2_statmap_missing", "unmapped", "unmapped_damage_per_stage"),
    ]
    missing = load_blindspots(tmp_path / "nope")
    assert not missing.available and missing.reason == "pob2_checkout_not_found"
    assert blindspot_edges(snap, missing) == []
    graph = build_mig(
        {"entities": snap["entities"], "mechanics_facts": []}, pob2_src=tmp_path / "nope"
    )
    assert graph.meta["pob2_blindspot"] == {"available": False, "reason": "pob2_checkout_not_found"}


@pytest.mark.skipif(find_pob2_src() is None, reason="PoB2 checkout not mounted")
def test_real_pob2_checkout_flags_known_unmodeled_entities(cases: list[tuple[dict, dict]]) -> None:
    flagged: set[str] = set()
    for snap, _gt in cases:
        names = {e["eid"]: e["name"] for e in snap["entities"]}
        flagged |= {names[e.src] for e in build_mig(snap).of_type("bypasses_pob2_stat_id")}
    assert {
        "Fairgraves' Curse",
        "Drillneck",
        "Trampletoe",
        "Explosive Shot",
        "Atmospheric Mana",
    } <= flagged


def test_hypothetical_exception_is_not_a_cap() -> None:
    def caps(line: str) -> list[MigEdge]:
        return [e for e in extract_line("E1", line, "stat_template") if e.type == "caps_or_clamps"]

    assert not caps("Explosions are Hits for Ignite unless the source states it cannot Ignite.")
    assert [e.bound for e in caps("Explosive Shot cannot Ignite")] == ["cannot"]
    assert [e.bound for e in caps("Cannot Ignite")] == ["cannot"]
