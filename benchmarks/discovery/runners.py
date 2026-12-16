# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Reference hypothesis runs for the blind benchmark.

- `baseline`: the CURRENT poe2brain sleeper scanner (`scan_mechanical_sleepers(limit=20)`, live
  1.0 SQLite + patch deltas) projected onto each fixture by entity name. Lenient upper bound: the
  scanner's combo/skill/unique Top-20 lists keep their own ranks. Non-E1.0 fixtures get nothing
  because the scanner cannot ingest historical rule snapshots.
- `engine`: the Phase 2 discovery engine (`poe2brain.discovery.generators.discover`): Layer 1
  MIG + M1-M5 generators over each spoiler-free fixture only.
- `oracle`: hypotheses rebuilt from the sealed ground truth (evaluator self-check: 1.0 / 3.0 / 0.0).

    uv run python -m benchmarks.discovery.runners --out <dir>
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from benchmarks.discovery.evaluator.score import evaluate
from benchmarks.discovery.snapshot_builder import DEFAULT_DB, build_benchmark

SIGNAL_TAGS = {
    "unmodeled_ground_inheritance": "M4.ground_surface_weapon_inheritance",
    "unmodeled_merged_fragment_shotgun": "M4.merged_projectile_multiplicity",
    "unmodeled_dot_more_rapidly": "M4.unmodeled_more_multiplier",
    "alt_quality": "M4.alt_quality_breakpoint",
    "instant_plus_overflow": "M5.unique_rule_override",
    "patch_": "M0.patch_delta_only",
}


def _tags(signals: list[str]) -> list[str]:
    return sorted({t for s in signals for k, t in SIGNAL_TAGS.items() if s.startswith(k)})


def _evidence(entity: dict, pattern: str) -> list[str]:
    line = next((ln for ln in entity["text"] if re.search(pattern, ln, re.IGNORECASE)), None)
    return [line] if line else []


def _doc(snapshot: dict, engine: dict, hypotheses: list[dict]) -> dict:
    return {
        "schema_version": "discovery-hypotheses/1",
        "snapshot_id": snapshot["snapshot_id"],
        "engine": engine,
        "frozen_sha256": None,
        "hypotheses": hypotheses,
    }


def baseline_hypotheses(snapshot: dict, report: dict) -> list[dict]:
    if snapshot["rules_context"]["rules_epoch"] != "E1.0":
        return []
    by_name = {e["name"]: e for e in snapshot["entities"]}
    hs: list[dict] = []
    for c in report["top_combos"]:
        if not all(s in by_name for s in c["skills"]):
            continue
        trigger, primer = (by_name[s] for s in c["skills"][:2])
        chain = []
        if any(s.startswith("unmodeled_ground_inheritance") for s in c["leverage_signals"]):
            chain.append(
                {
                    "src": "q:ignite_magnitude",
                    "dst": primer["eid"],
                    "type": "inherits_weapon_or_hit",
                    "evidence_lines": _evidence(primer, r"\bIgnit"),
                }
            )
        hs.append(
            {
                "rank": c["rank"],
                "core_eids": [trigger["eid"], primer["eid"]],
                "mechanism_tags": _tags(c["leverage_signals"]),
                "causal_chain": chain,
                "score": c["combo_score"],
            }
        )
    for s in report["top_skills"]:
        if s["name"] not in by_name:
            continue
        ent = by_name[s["name"]]
        chain = []
        if any(x.startswith("unmodeled_merged") for x in s["leverage_signals"]):
            chain.append(
                {
                    "src": ent["eid"],
                    "dst": "q:fragment_hits",
                    "type": "scales_per_stack_or_projectile",
                    "evidence_lines": _evidence(ent, r"fragments"),
                }
            )
        hs.append(
            {
                "rank": s["rank"],
                "core_eids": [ent["eid"]],
                "support_eids": [by_name[p]["eid"] for p in s["synergy_partners"] if p in by_name],
                "mechanism_tags": _tags(s["leverage_signals"]),
                "causal_chain": chain,
                "score": s["leverage_score"],
            }
        )
    for u in report["top_uniques"]:
        if u["name"] in by_name:
            hs.append(
                {
                    "rank": u["rank"],
                    "core_eids": [by_name[u["name"]]["eid"]],
                    "mechanism_tags": _tags(u["leverage_signals"]),
                    "causal_chain": [],
                    "score": u["leverage_score"],
                }
            )
    return hs


def oracle_hypotheses(snapshot: dict, gt: dict) -> list[dict]:
    text = {e["eid"]: e["text"] for e in snapshot["entities"]}
    ref = {n["nid"]: n["ref"] for n in gt["causal_graph"]["nodes"]}
    target = gt["target_tuples"][0]
    chain = []
    for e in gt["causal_graph"]["edges"]:
        s, d = ref[e["src"]], ref[e["dst"]]
        ev = next((ln for r in (s, d) for ln in text.get(r, [])), None)
        chain.append({"src": s, "dst": d, "type": e["type"], "evidence_lines": [ev] if ev else []})
    return [
        {
            "rank": 1,
            "core_eids": target["core_eids"],
            "support_eids": [g[0] for g in target.get("any_of_eid_groups", [])],
            "mechanism_tags": gt["required_mechanism_tags"],
            "growth_class": gt["growth_class"],
            "causal_chain": chain,
            "score": 1.0,
        }
    ]


def engine_hypotheses(snapshot: dict) -> list[dict]:
    from poe2brain.discovery.generators import discover

    return discover(snapshot)["hypotheses"]


def run_all(out_dir: Path, db_path: Path = DEFAULT_DB) -> dict:
    from poe2brain.discovery.generators.engine import ENGINE_NAME, GENERATORS
    from poe2brain.knowledge.sleeper_scanner import scan_mechanical_sleepers

    out_dir = Path(out_dir)
    build_benchmark(out_dir, db_path)
    report = scan_mechanical_sleepers(db_path=db_path, limit=20).model_dump(mode="json")
    runs = {
        "baseline": {
            "name": "poe2brain.sleeper_scanner (projected)",
            "git_rev": "HEAD",
            "detector_set": ["sleeper_scanner", "audit_synergies.detect_unmodeled_combo_factors"],
        },
        "engine": {
            "name": ENGINE_NAME,
            "git_rev": "HEAD",
            "detector_set": [name for name, _gen in GENERATORS],
        },
        "oracle": {"name": "oracle", "git_rev": "n/a", "detector_set": []},
    }
    for run in runs:
        (out_dir / "hypotheses" / run).mkdir(parents=True, exist_ok=True)
    fixtures = sorted((out_dir / "fixtures").glob("SNAP-*.json"))
    for f in fixtures:
        snap = json.loads(f.read_text(encoding="utf-8"))
        doc = _doc(snap, runs["baseline"], baseline_hypotheses(snap, report))
        (out_dir / "hypotheses" / "baseline" / f.name).write_text(json.dumps(doc, indent=1))
        doc = _doc(snap, runs["engine"], engine_hypotheses(snap))
        (out_dir / "hypotheses" / "engine" / f.name).write_text(json.dumps(doc, indent=1))
    # Oracle reads the sealed answer key on purpose; baseline/engine files above are final.
    for f in fixtures:
        snap = json.loads(f.read_text(encoding="utf-8"))
        gt = json.loads((out_dir / "ground_truth" / f"{f.stem}.gt.json").read_text("utf-8"))
        doc = _doc(snap, runs["oracle"], oracle_hypotheses(snap, gt))
        (out_dir / "hypotheses" / "oracle" / f.name).write_text(json.dumps(doc, indent=1))
    return {run: evaluate(out_dir, out_dir / "hypotheses" / run) for run in runs}


def rename_invariance(out_dir: Path) -> dict:
    """Engine Top-K under random-token renames: eid-level hypotheses must be identical."""
    from benchmarks.discovery.evaluator.zero_hardcoding_audit import rename_snapshot

    rows = []
    for seed, f in enumerate(sorted((Path(out_dir) / "fixtures").glob("SNAP-*.json"))):
        snap = json.loads(f.read_text(encoding="utf-8"))
        a = engine_hypotheses(snap)
        b = engine_hypotheses(rename_snapshot(snap, seed=seed))

        def key(hs: list[dict]) -> list[tuple]:
            return [
                (h["rank"], tuple(h["core_eids"]), tuple(h.get("support_eids", []))) for h in hs
            ]

        ea = {e for h in a for e in h["core_eids"]}
        eb = {e for h in b for e in h["core_eids"]}
        jac = len(ea & eb) / len(ea | eb) if ea | eb else 1.0
        rows.append({"snapshot": f.stem, "identical": key(a) == key(b), "jaccard": round(jac, 4)})
    return {
        "invariant": sum(1 for r in rows if r["identical"] and r["jaccard"] >= 0.9),
        "n": len(rows),
        "rows": rows,
    }


def benchmark_report(out_dir: Path, db_path: Path = DEFAULT_DB) -> dict:
    """PR-4 gate table: engine metrics + zero-hardcoding AST audit + rename invariance."""
    from benchmarks.discovery.evaluator.zero_hardcoding_audit import audit

    res = run_all(out_dir, db_path)
    eng = res["engine"]
    ast = audit(db_path=db_path)
    ren = rename_invariance(out_dir)
    return {
        "Recall@20": eng["Recall@20"],
        "BlindRecall@20": eng["BlindRecall@20"],
        "Recall@5": eng["Recall@5"],
        "MRR": eng["MRR"],
        "Explanation": eng["MeanExplanation(0-3)"],
        "DiagExplanationAbstractWildcard": eng["DiagExplanationAbstractWildcard(0-3)"],
        "Noise@20": eng["Noise@20"],
        "SpoilerHits": eng["SpoilerHits"],
        "ast_violations": ast["violations"],
        "rename_invariance": f"{ren['invariant']}/{ren['n']}",
        "baseline_Recall@20": res["baseline"]["Recall@20"],
        "rows": eng["rows"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--report", action="store_true", help="PR-4 gate table for the engine")
    args = parser.parse_args()
    if args.report:
        rep = benchmark_report(args.out, args.db)
        print(json.dumps({k: v for k, v in rep.items() if k != "rows"}, indent=1))
        return
    res = run_all(args.out, args.db)
    for run, summary in res.items():
        print(run, json.dumps({k: v for k, v in summary.items() if k != "rows"}))
        for r in summary["rows"]:
            print(
                "  ",
                r["case"],
                r["epoch"],
                r["recall@20"],
                r["blind_recall@20"],
                r["explanation"],
                r["noise@20"],
                r["spoilers"],
            )


if __name__ == "__main__":
    main()
