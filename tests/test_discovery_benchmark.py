# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PR-1 gates: spoiler-free 12-case blind rediscovery benchmark (`benchmarks/discovery`)."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import jsonschema
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from benchmarks.discovery import runners, snapshot_builder  # noqa: E402
from benchmarks.discovery.evaluator import score  # noqa: E402

SCHEMAS = REPO_ROOT / "benchmarks" / "discovery" / "schemas"
SEALED = REPO_ROOT / "benchmarks" / "discovery" / "sealed"


def _schema(name: str) -> dict:
    return json.loads((SCHEMAS / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def bench(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict]:
    out = tmp_path_factory.mktemp("discovery_bench")
    return out, runners.run_all(out)


def _load_dir(path: Path, pattern: str) -> dict[str, dict]:
    return {p.name: json.loads(p.read_text(encoding="utf-8")) for p in sorted(path.glob(pattern))}


def test_sealed_case_specs_and_epoch_overrides_validate() -> None:
    cases = _load_dir(SEALED / "cases", "C*.json")
    assert sorted(c["case_ref"] for c in cases.values()) == [f"C{i:02d}" for i in range(1, 13)]
    overrides = _load_dir(SEALED / "overrides", "*.json")
    for doc in cases.values():
        jsonschema.validate(doc, _schema("case_spec_schema.json"))
        for oid in doc["epoch_overrides"]:
            assert f"{oid}.json" in overrides, oid
            assert overrides[f"{oid}.json"]["rules_epoch"] == doc["rules_epoch"]
    for doc in overrides.values():
        jsonschema.validate(doc, _schema("epoch_override_schema.json"))
    epochs = {c["rules_epoch"] for c in cases.values()}
    assert {"E0.1", "E0.3", "E0.4", "E0.5", "E1.0"} <= epochs


def test_fixtures_and_ground_truth_are_schema_valid_spoiler_free_and_opaque(
    bench: tuple[Path, dict],
) -> None:
    out, _ = bench
    fixtures = _load_dir(out / "fixtures", "SNAP-*.json")
    gts = _load_dir(out / "ground_truth", "SNAP-*.gt.json")
    assert len(fixtures) == len(gts) == 12
    sealed_blobs = [
        json.dumps(o, ensure_ascii=False)
        for o in _load_dir(SEALED / "overrides", "*.json").values()
    ]
    for name, snap in fixtures.items():
        jsonschema.validate(snap, _schema("snapshot_schema.json"))
        gt = gts[name.replace(".json", ".gt.json")]
        jsonschema.validate(gt, _schema("ground_truth_schema.json"))
        assert score.spoiler_lint(snap) == [], name
        blob = json.dumps(snap, ensure_ascii=False)
        assert not re.search(rf"\b{gt['case_ref']}\b", blob)
        for oid in gt["epoch_overrides"]:
            assert oid not in blob
        for prov in gt["provenance"]:
            assert prov["ref"] not in blob
        assert not any(
            note in blob for blob_o in sealed_blobs for note in json.loads(blob_o)["notes"]
        )
        eids = [e["eid"] for e in snap["entities"]]
        assert eids == sorted(eids) and len(set(eids)) == len(eids)
        answers = {x for t in gt["target_tuples"] for x in t["core_eids"]}
        assert set(eids) >= answers
        assert len(eids) >= 5 * len(answers), "each answer entity needs >= 4 distractors"
        for fact in snap["mechanics_facts"]:
            if fact["fact_class"] == "engine_behavior":
                assert len(fact["applies_to_eids"]) >= 3
                assert set(fact["applies_to_eids"]) <= set(eids)


def test_builder_is_deterministic_and_reads_sqlite_only(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    assert snapshot_builder.build_benchmark(a) == snapshot_builder.build_benchmark(b)
    for sub in ("fixtures", "ground_truth"):
        for p in sorted((a / sub).glob("*.json")):
            assert p.read_bytes() == (b / sub / p.name).read_bytes(), p.name


def test_epoch_overrides_rollbacks_and_refreshed_rows_materialize(bench: tuple[Path, dict]) -> None:
    out, _ = bench
    idx = json.loads((out / "ground_truth" / "INDEX.json").read_text(encoding="utf-8"))
    by_case = {
        v["case_ref"]: json.loads((out / "fixtures" / f"{sid}.json").read_text("utf-8"))
        for sid, v in idx.items()
    }

    def entity(case: str, name: str) -> dict:
        return next(e for e in by_case[case]["entities"] if e["name"] == name)

    fair = entity("C01", "Fairgraves' Curse")["text"]
    assert "(200-300)% increased Flammability Magnitude" in fair
    assert "Attack Hits inflict Spectral Fire for 8 seconds" in fair
    assert "15% increased Movement Speed" in entity("C09", "Trampletoe")["text"]
    pact = entity("C12", "Pyromantic Pact")
    assert pact["kind"] == "ascendancy_node"
    assert any("Maximum Infernal Flame is equal to your Maximum Mana" in t for t in pact["text"])
    assert any(
        "1 Energy for each 5 Energy Shield" in t
        for t in entity("C12", "Barrier Invocation")["text"]
    )
    mirror = entity("C07", "Mirror of Refraction")
    assert "returning_projectiles_cannot_trigger_mirror_nova" not in mirror["stat_ids"]
    compounding = next(
        f for f in by_case["C10"]["mechanics_facts"] if f["term"] == "Compounding Ignite"
    )
    assert "Oil Ground" not in compounding["statement"]
    assert by_case["C06"]["fidelity_tier"] == "A_text_only"
    assert not [
        f for f in by_case["C06"]["mechanics_facts"] if f["fact_class"] == "engine_behavior"
    ]


def test_hypotheses_are_sealed_before_ground_truth_is_mounted(
    bench: tuple[Path, dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    out, _ = bench
    events: list[str] = []
    real_load, real_seal = score.load, score.seal
    monkeypatch.setattr(
        score, "load", lambda p: (events.append(f"load:{Path(p).parent.name}"), real_load(p))[1]
    )
    monkeypatch.setattr(score, "seal", lambda run: (events.append("seal"), real_seal(run))[1])
    summary = score.evaluate(out, out / "hypotheses" / "baseline")
    first_gt = next(i for i, e in enumerate(events) if e == "load:ground_truth")
    assert events.index("seal") < first_gt
    assert all(e != "load:ground_truth" for e in events[: events.index("seal")])
    assert summary["sealed_sha256"] == real_seal(
        {
            p.stem: real_load(p)
            for p in sorted((out / "hypotheses" / "baseline").glob("SNAP-*.json"))
        }
    )


def test_baseline_and_oracle_scores(bench: tuple[Path, dict]) -> None:
    out, res = bench
    for run in ("baseline", "engine", "oracle"):
        for doc in _load_dir(out / "hypotheses" / run, "SNAP-*.json").values():
            jsonschema.validate(doc, _schema("hypothesis_schema.json"))
    oracle = res["oracle"]
    assert (oracle["Recall@20"], oracle["MeanExplanation(0-3)"], oracle["Noise@20"]) == (
        1.0,
        3.0,
        0.0,
    )
    assert oracle["BlindRecall@20"] == 1.0 and oracle["SpoilerHits"] == 0
    base = res["baseline"]
    assert base["n"] == 12 and base["SpoilerHits"] == 0
    # Recorded current-scanner baseline (Stage 1 estimate ~0.08). Update deliberately when the
    # discovery engine replaces the projected sleeper scanner.
    assert base["Recall@20"] == pytest.approx(1.0 / 12, abs=1e-3)
    assert base["BlindRecall@20"] == pytest.approx(0.5 / 12, abs=1e-3)
    rows = {r["case"]: r for r in base["rows"]}
    assert rows["C02"]["recall@20"] == 0.5 and rows["C02"]["blind_recall@20"] == 0.0
    assert all(rows[c]["recall@20"] == 0.0 for c in rows if rows[c]["epoch"] != "E1.0")


def test_contaminated_tuple_is_backed_by_held_out_regression_marker() -> None:
    import tests.test_sleeper_regression_1_0 as sleeper

    marks = {
        m.name
        for m in getattr(
            sleeper.test_p1_1_held_out_incendiary_shot_oil_grenade_combo_regression,
            "pytestmark",
            [],
        )
    }
    assert "discovery_held_out" in marks
    c02 = json.loads((SEALED / "cases" / "C02.json").read_text(encoding="utf-8"))
    tainted = [t for t in c02["ground_truth"]["target_tuples"] if t.get("contaminated")]
    assert [sorted(t["core"]) for t in tainted] == [["gem:Incendiary Shot", "gem:Oil Grenade"]]


def _case_files(out: Path, case_ref: str) -> tuple[dict, dict]:
    idx = json.loads((out / "ground_truth" / "INDEX.json").read_text(encoding="utf-8"))
    sid = next(s for s, v in idx.items() if v["case_ref"] == case_ref)
    return (
        json.loads((out / "fixtures" / f"{sid}.json").read_text(encoding="utf-8")),
        json.loads((out / "ground_truth" / f"{sid}.gt.json").read_text(encoding="utf-8")),
    )


def test_explanation_requires_directed_critical_edges_and_non_m0_tags(
    bench: tuple[Path, dict],
) -> None:
    out, _ = bench
    snap, gt = _case_files(out, "C01")
    (oracle,) = runners.oracle_hypotheses(snap, gt)
    assert score.explanation_score(oracle, gt) == 3
    reversed_chain = dict(
        oracle,
        causal_chain=[dict(e, src=e["dst"], dst=e["src"]) for e in oracle["causal_chain"]],
    )
    assert score.explanation_score(reversed_chain, gt) < 3
    renamed_qty = dict(
        oracle,
        causal_chain=[
            dict(e, src="q:other" if e["src"].startswith("q:") else e["src"])
            for e in oracle["causal_chain"]
        ],
    )
    assert score.explanation_score(renamed_qty, gt) < 3
    assert score.explanation_score(dict(oracle, mechanism_tags=["M0.patch_delta_only"]), gt) == 0


def test_grounding_needs_complete_source_lines(bench: tuple[Path, dict]) -> None:
    out, _ = bench
    snap, gt = _case_files(out, "C01")
    text = score.corpus(snap)
    eid = gt["target_tuples"][0]["core_eids"][0]
    line = next(ln for ln in text[eid] if "Spectral Fire" in ln)
    hyp = {"causal_chain": [{"src": eid, "dst": "q:x", "type": "enables", "evidence_lines": ["a"]}]}
    assert not score.grounded(hyp, text)
    hyp["causal_chain"][0]["evidence_lines"] = [line[:24]]
    assert not score.grounded(hyp, text)
    hyp["causal_chain"][0]["evidence_lines"] = [f"  {line.upper()} "]
    assert score.grounded(hyp, text)


def test_recall_cutoff_uses_reported_rank(bench: tuple[Path, dict], tmp_path: Path) -> None:
    out, _ = bench
    snap, gt = _case_files(out, "C01")
    (oracle,) = runners.oracle_hypotheses(snap, gt)
    run = tmp_path / "run"
    run.mkdir()
    for rank, expect in ((21, 0.0), (20, 1.0)):
        doc = {
            "schema_version": "discovery-hypotheses/1",
            "snapshot_id": snap["snapshot_id"],
            "engine": {"name": "t", "git_rev": "t", "detector_set": []},
            "hypotheses": [dict(oracle, rank=rank)],
        }
        (run / f"{snap['snapshot_id']}.json").write_text(json.dumps(doc), encoding="utf-8")
        row = next(r for r in score.evaluate(out, run)["rows"] if r["case"] == "C01")
        assert row["recall@20"] == expect and row["recall@5"] == 0.0


def test_runner_scans_the_selected_database(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import poe2brain.knowledge.sleeper_scanner as sleeper

    seen: dict = {}

    class _Report:
        def model_dump(self, mode: str) -> dict:
            return {"top_combos": [], "top_skills": [], "top_uniques": []}

    def fake_scan(**kwargs: object) -> _Report:
        seen.update(kwargs)
        return _Report()

    monkeypatch.setattr(runners, "build_benchmark", lambda out, db: {})
    monkeypatch.setattr(sleeper, "scan_mechanical_sleepers", fake_scan)
    custom = tmp_path / "custom.sqlite"
    runners.run_all(tmp_path / "out", custom)
    assert seen == {"db_path": custom, "limit": 20}


def test_review_fixes_in_sealed_cases_and_overrides(bench: tuple[Path, dict]) -> None:
    out, _ = bench
    c03 = json.loads((SEALED / "cases" / "C03.json").read_text(encoding="utf-8"))
    assert "M3.flask_charge_loop" not in c03["ground_truth"]["required_mechanism_tags"]
    c11 = json.loads((SEALED / "cases" / "C11.json").read_text(encoding="utf-8"))
    pairs = {(s, d) for s, d, *_ in c11["ground_truth"]["causal_graph"]["edges"]}
    assert ("n3", "n4") in pairs and ("n4", "n3") not in pairs
    c08 = json.loads((SEALED / "cases" / "C08.json").read_text(encoding="utf-8"))
    assert "YOUR maximum Life" in c08["ground_truth"]["causal_graph"]["edges"][1][3]
    snap, _gt = _case_files(out, "C10")
    incinerate = next(e for e in snap["entities"] if e["name"] == "Incinerate")
    assert "Ignites from a single use of this Skill Compound" in incinerate["text"]
    assert not any("not from Ignited Ground" in t for t in incinerate["text"])


def test_distractors_are_distinct_refs() -> None:
    mat = snapshot_builder.Materializer(snapshot_builder.DEFAULT_DB)
    refs = mat.distractor_refs("passive:Advanced Thaumaturgy@Gemling Legionnaire", 4, set())
    assert len(refs) == len(set(refs)) == 4
