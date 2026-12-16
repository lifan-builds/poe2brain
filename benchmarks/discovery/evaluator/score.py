# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Hash-sealed blind rediscovery scorer.

    uv run python -m benchmarks.discovery.evaluator.score <bench_dir> <hypotheses_dir>

`<bench_dir>` holds `fixtures/` and `ground_truth/` (from `snapshot_builder`). Every hypothesis
file is hashed into `sealed_sha256` BEFORE any ground-truth file is opened. Metrics:
Recall@5/@20 (credit-weighted first hit), MRR, Mechanism Explanation 0-3, Noise@20 (share of
ungrounded hypotheses) and a spoiler lint over every fixture (must be 0 hits). Tuples flagged
`contaminated` (asserted by hindsight regression tests) are excluded from the `blind_*` metrics.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

SPOILER_PATTERNS = (
    r"可布",
    r"常常",
    r"黑白雨夜",
    r"ThyMorph",
    r"地炼",
    r"BV1[0-9A-Za-z]{9}",
    r"poe\.ninja",
    r"\bhotfix",
    r"\bnerf",
    r"\bbug\b",
    r"\bexploit",
    r"\bpreviously\b",
    r"\bladder\b",
    r"\bC(?:0[1-9]|1[0-2])\b",
)


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def spoiler_lint(snapshot: dict) -> list[str]:
    blob = json.dumps(snapshot, ensure_ascii=False)
    return [p for p in SPOILER_PATTERNS if re.search(p, blob, re.IGNORECASE)]


def corpus(snapshot: dict) -> dict[str, list[str]]:
    """Verbatim source lines per eid/fid (tooltip lines, quality lines, stat ids, fact text)."""
    out = {
        e["eid"]: [
            *e["text"],
            *e.get("quality_text", []),
            *e.get("alt_quality_text", []),
            *e["stat_ids"],
        ]
        for e in snapshot["entities"]
    }
    out.update({f["fid"]: [f["statement"]] for f in snapshot["mechanics_facts"]})
    return out


def _line_key(line: str) -> str:
    return " ".join(line.split()).lower()


def grounded(hyp: dict, text: dict[str, list[str]]) -> bool:
    """Every edge touching a snapshot eid/fid must cite a complete source line of that ref."""
    n_grounded = 0
    for edge in hyp.get("causal_chain", []):
        refs = [r for r in (edge["src"], edge["dst"]) if r in text]
        if not refs:
            continue
        cited = {_line_key(ln) for ln in edge.get("evidence_lines") or [] if ln and ln.strip()}
        if not any(_line_key(src) in cited for r in refs for src in text[r]):
            return False
        n_grounded += 1
    return n_grounded > 0


def hit_credit(hyp: dict, gt: dict, *, blind: bool = False) -> float:
    have = set(hyp["core_eids"]) | set(hyp.get("support_eids", []))
    best = 0.0
    for t in gt["target_tuples"]:
        if blind and t.get("contaminated"):
            continue
        if set(t["core_eids"]) <= have and all(
            have & set(g) for g in t.get("any_of_eid_groups", [])
        ):
            best = max(best, t["credit"])
    return best


def explanation_score(hyp: dict, gt: dict) -> int:
    """0-3 credit; critical edges match as complete directed `(type, src, dst)` tuples."""
    graph = gt["causal_graph"]
    ref = {n["nid"]: n["ref"] for n in graph["nodes"]}
    crit = [graph["edges"][i] for i in graph["critical_edges"]]
    have = {(e["type"], e["src"], e["dst"]) for e in hyp.get("causal_chain", [])}
    matched = sum(1 for e in crit if (e["type"], ref[e["src"]], ref[e["dst"]]) in have)
    tags = {t for t in hyp.get("mechanism_tags", []) if not t.startswith("M0")}
    if not tags:
        return 0  # M0.* heuristic signals carry no causal mechanism
    coarse_gt = {t.split(".")[0] for t in gt["required_mechanism_tags"]}
    coarse_ok = bool(coarse_gt & {t.split(".")[0] for t in tags})
    fine_ok = bool(set(gt["required_mechanism_tags"]) & tags)
    if matched == len(crit) and fine_ok and hyp.get("growth_class") == gt.get("growth_class"):
        return 3
    if coarse_ok and matched * 2 >= len(crit):
        return 2
    return 1 if coarse_ok or matched else 0


def explanation_score_abstract_wildcard(hyp: dict, gt: dict) -> int:
    """DIAGNOSTIC ONLY (non-gating): `explanation_score` with abstract endpoints as wildcards.

    Mirrors `mig_recall`: eid endpoints must match exactly, `q:`/`ev:`/`res:` endpoints match any
    abstract node, and an all-abstract critical edge needs a same-type edge anchored on an answer
    eid. It separates causal-structure quality from agreement on quantity names.
    """
    graph = gt["causal_graph"]
    ref = {n["nid"]: n["ref"] for n in graph["nodes"]}
    anchors = {
        x
        for t in gt["target_tuples"]
        for x in (*t["core_eids"], *(y for g in t.get("any_of_eid_groups", []) for y in g))
    }
    chain = hyp.get("causal_chain", [])

    def hit(e: dict) -> bool:
        ends = [ref[e["src"]], ref[e["dst"]]]
        eids = [r for r in ends if not r.startswith(("q:", "ev:", "res:"))]
        same = [c for c in chain if c["type"] == e["type"]]
        if eids:
            return any(all(x in (c["src"], c["dst"]) for x in eids) for c in same)
        return any(c["src"] in anchors or c["dst"] in anchors for c in same)

    crit = [graph["edges"][i] for i in graph["critical_edges"]]
    matched = sum(1 for e in crit if hit(e))
    tags = {t for t in hyp.get("mechanism_tags", []) if not t.startswith("M0")}
    if not tags:
        return 0
    coarse_ok = bool(
        {t.split(".")[0] for t in gt["required_mechanism_tags"]} & {t.split(".")[0] for t in tags}
    )
    fine_ok = bool(set(gt["required_mechanism_tags"]) & tags)
    if matched == len(crit) and fine_ok and hyp.get("growth_class") == gt.get("growth_class"):
        return 3
    if coarse_ok and matched * 2 >= len(crit):
        return 2
    return 1 if coarse_ok or matched else 0


def seal(run: dict[str, dict]) -> str:
    return hashlib.sha256(json.dumps(run, sort_keys=True).encode()).hexdigest()


def _first_hit(hs: list[dict], gt: dict, blind: bool) -> tuple[int, float, dict] | None:
    return next(((h["rank"], c, h) for h in hs if (c := hit_credit(h, gt, blind=blind)) > 0), None)


def evaluate(bench_dir: Path, run_dir: Path) -> dict:
    bench_dir, run_dir = Path(bench_dir), Path(run_dir)
    fixtures = sorted((bench_dir / "fixtures").glob("SNAP-*.json"))
    hyps = {}
    for f in fixtures:
        hp = run_dir / f.name
        hyps[f.stem] = load(hp) if hp.exists() else {"hypotheses": []}
    sealed = seal(hyps)  # frozen before any ground truth is opened
    rows = []
    for f in fixtures:
        snap = load(f)
        gt = load(bench_dir / "ground_truth" / f"{f.stem}.gt.json")
        top_k = snap["task"]["top_k"]
        ranked = sorted(hyps[f.stem]["hypotheses"], key=lambda h: h["rank"])
        hs = [h for h in ranked if h["rank"] <= top_k][:top_k]
        text = corpus(snap)
        first = _first_hit(hs, gt, blind=False)
        blind = _first_hit(hs, gt, blind=True)
        rows.append(
            {
                "snapshot": f.stem,
                "case": gt["case_ref"],
                "epoch": snap["rules_context"]["rules_epoch"],
                "tier": snap["fidelity_tier"],
                "recall@5": first[1] if first and first[0] <= 5 else 0.0,
                "recall@20": first[1] if first else 0.0,
                "blind_recall@20": blind[1] if blind else 0.0,
                "rr": first[1] / first[0] if first else 0.0,
                "explanation": explanation_score(first[2], gt) if first else 0,
                "diag_explanation_wildcard": (
                    explanation_score_abstract_wildcard(first[2], gt) if first else 0
                ),
                "noise@20": sum(1 for h in hs if not grounded(h, text)) / len(hs) if hs else None,
                "spoilers": spoiler_lint(snap),
            }
        )
    n = len(rows) or 1
    noisy = [r["noise@20"] for r in rows if r["noise@20"] is not None]
    return {
        "sealed_sha256": sealed,
        "n": len(rows),
        "Recall@5": round(sum(r["recall@5"] for r in rows) / n, 3),
        "Recall@20": round(sum(r["recall@20"] for r in rows) / n, 3),
        "BlindRecall@20": round(sum(r["blind_recall@20"] for r in rows) / n, 3),
        "MRR": round(sum(r["rr"] for r in rows) / n, 3),
        "MeanExplanation(0-3)": round(sum(r["explanation"] for r in rows) / n, 2),
        "Noise@20": round(sum(noisy) / len(noisy), 3) if noisy else None,
        "DiagExplanationAbstractWildcard(0-3)": round(
            sum(r["diag_explanation_wildcard"] for r in rows) / n, 2
        ),
        "SpoilerHits": sum(len(r["spoilers"]) for r in rows),
        "rows": rows,
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(Path(sys.argv[1]), Path(sys.argv[2])), ensure_ascii=False, indent=1))
