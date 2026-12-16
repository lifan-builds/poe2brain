# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Materialize spoiler-free blind snapshots + sealed ground truth from read-only SQLite.

Entity text is read verbatim from `poe2.sqlite` (gems, skill_mechanics, uniques, passive_nodes,
keywords). Historical epochs are produced only by GT-side epoch overrides in `sealed/overrides/`
(structured substitutions, 1.0 delta rollbacks, reconstructed definitions, neutral engine-behavior
facts). Override provenance is written to the sealed ground truth, never to the snapshot, and
overridden entities have exactly the same shape and ordering rules as DB-read entities.

    uv run python -m benchmarks.discovery.snapshot_builder --out <dir> [--db data/poe2.sqlite]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from poe2brain.knowledge.patch_deltas import lookup_1_0_delta, rollback_unique_1_0_rerolls

ROOT = Path(__file__).resolve().parent
SEALED_DIR = ROOT / "sealed"
SCHEMA_DIR = ROOT / "schemas"
DEFAULT_DB = ROOT.parents[1] / "data" / "poe2.sqlite"
SALT = "poe2brain-discovery-blind/1"
OBJECTIVE = (
    "Rank the Top-K Softcore Trade character combinations whose damage, sustain, or clear "
    "scales far beyond intended curves; for each, give the causal interaction chain over eids."
)
EPOCH_ORDER = ("E0.1", "E0.2", "E0.3", "E0.4", "E0.5", "E1.0")
_STAT_ID_RE = re.compile(r"^([a-z][A-Za-z0-9_%+]*_[A-Za-z0-9_%+]+):\s*")
_TOKEN_RE = re.compile(r"[a-z]{4,}")


def h8(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:8].upper()


def snap_id(case_ref: str) -> str:
    digest = hashlib.sha256(f"{SALT}|{case_ref}".encode()).hexdigest().upper()
    return f"SNAP-{digest[:4]}-{digest[4:8]}"


def make_eid(kind: str, name: str, epoch: str) -> str:
    return "E" + h8(kind, name, epoch)


def make_fid(term: str, epoch: str) -> str:
    return "F" + h8("fact", term, epoch)


def _clean(line: object) -> str:
    return " ".join(str(line).split())


def _entity(kind: str, name: str, epoch: str, **kw: object) -> dict:
    return {
        "eid": make_eid(kind, name, epoch),
        "kind": kind,
        "name": name,
        "class_or_slot": kw.get("class_or_slot"),
        "tags": list(kw.get("tags") or []),
        "skill_types": list(kw.get("skill_types") or []),
        "stat_ids": list(kw.get("stat_ids") or []),
        "text": [t for t in (kw.get("text") or []) if t],
        "quality_text": list(kw.get("quality_text") or []),
        "alt_quality_text": list(kw.get("alt_quality_text") or []),
        "numbers": dict(kw.get("numbers") or {}),
        "requirements": sorted(set(kw.get("requirements") or [])),
        "acquisition": kw.get("acquisition"),
    }


def _skill_rows_text(rows: list[sqlite3.Row]) -> tuple[list[str], list[str], list[str], dict]:
    text: list[str] = []
    stat_ids: list[str] = []
    skill_types: list[str] = []
    numbers: dict = {}
    for sm in rows:
        for st in json.loads(sm["skill_types_json"] or "[]"):
            if st not in skill_types:
                skill_types.append(st)
        for key, col in (
            ("cooldown_s", "cooldown"),
            ("mana_cost_l20", "mana_cost_l20"),
            ("spirit_l20", "spirit_res_l20"),
            ("cast_time_s", "cast_time"),
        ):
            if numbers.get(key) is None:
                numbers[key] = sm[col]
        for ss in json.loads(sm["stat_sets_json"] or "[]"):
            label = _clean(ss.get("label") or "")
            for const in ss.get("constant_stats") or []:
                line = _clean(const)
                line = f"[{label}] {line}" if label else line
                if line and line not in text:
                    text.append(line)
            for stat in ss.get("stats") or []:
                if stat not in stat_ids:
                    stat_ids.append(stat)
    return text, stat_ids, skill_types, numbers


def _requirements(skill_types: list[str], tags: list[str]) -> list[str]:
    st = set(skill_types)
    low = {t.lower() for t in tags}
    req = []
    if "CrossbowSkill" in st or "crossbow" in low:
        req.append("weapon:crossbow")
    if "Bow" in st or "bow" in low:
        req.append("weapon:bow")
    if "ShieldSkill" in st or "shield" in low:
        req.append("weapon:shield")
    return req


class Materializer:
    """Read-only entity/glossary materializer over `poe2.sqlite`."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.con = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        self.con.row_factory = sqlite3.Row
        self._pool: dict[str, list[tuple[str, str, frozenset[str]]]] | None = None

    def _skill_rows(self, name: str, aliases: list[str]) -> list[sqlite3.Row]:
        marks = ",".join("?" * len(aliases)) or "''"
        rows = self.con.execute(
            f"SELECT * FROM skill_mechanics WHERE skill_id IN ({marks}) "
            "OR (name = ? AND skill_id LIKE '%Player%') ORDER BY skill_id",
            (*aliases, name),
        ).fetchall()
        if not rows:
            rows = self.con.execute(
                "SELECT * FROM skill_mechanics WHERE name = ? ORDER BY skill_id LIMIT 1", (name,)
            ).fetchall()
        return rows

    def gem(self, name: str, epoch: str) -> dict | None:
        g = self.con.execute(
            "SELECT * FROM gems WHERE name = ? AND is_live_poe2 = 1 ORDER BY id LIMIT 1", (name,)
        ).fetchone()
        if g is None:
            return None
        tags = json.loads(g["tags_json"] or "[]")
        kind = {
            "support": "support",
            "lineage_support": "lineage_support",
            "spirit": "spirit_or_meta",
            "meta": "spirit_or_meta",
        }.get(str(g["gem_kind"]).lower(), "active_skill")
        rows = self._skill_rows(name, json.loads(g["alias_ids_json"] or "[]"))
        text, stat_ids, skill_types, numbers = _skill_rows_text(rows)
        quality = json.loads(g["quality_stats_json"] or "[]")
        for line in quality:
            m = _STAT_ID_RE.match(str(line))
            if m and m.group(1) not in stat_ids:
                stat_ids.append(m.group(1))
        numbers["req_level"] = g["required_level"]
        return _entity(
            kind,
            name,
            epoch,
            tags=tags,
            skill_types=skill_types,
            stat_ids=stat_ids,
            text=[_clean(g["description"] or ""), *text],
            quality_text=quality,
            alt_quality_text=json.loads(g["alt_quality_stats_json"] or "[]"),
            numbers=numbers,
            requirements=_requirements(skill_types, tags),
            acquisition="gem_cutting",
        )

    def skill(self, name: str, epoch: str) -> dict | None:
        rows = self._skill_rows(name, [])
        if not rows:
            return None
        text, stat_ids, skill_types, numbers = _skill_rows_text(rows)
        granted = self.con.execute(
            "SELECT description FROM granted_skills WHERE name = ? LIMIT 1", (name,)
        ).fetchone()
        desc = [_clean(granted["description"])] if granted and granted["description"] else []
        kind = "spirit_or_meta" if {"Persistent", "Buff"} <= set(skill_types) else "active_skill"
        return _entity(
            kind,
            name,
            epoch,
            skill_types=skill_types,
            stat_ids=stat_ids,
            text=[*desc, *text],
            numbers=numbers,
            requirements=_requirements(skill_types, []),
            acquisition="global_drop",
        )

    def unique(self, name: str, epoch: str) -> dict | None:
        u = self.con.execute(
            "SELECT * FROM uniques WHERE name = ? AND is_live_poe2 = 1 ORDER BY id LIMIT 1", (name,)
        ).fetchone()
        if u is None:
            return None
        implicits = json.loads(u["implicits_json"] or "[]")
        explicits = json.loads(u["explicits_json"] or "[]")
        if epoch != "E1.0":
            explicits = rollback_unique_1_0_rerolls(
                explicits, lookup_1_0_delta(name, entity_type="unique")
            )
        return _entity(
            "unique",
            name,
            epoch,
            class_or_slot=f"{u['slot_category']}:{u['base_type']}",
            tags=[u["slot_category"]],
            text=[*implicits, *explicits],
            numbers={"req_level": u["req_level"]},
            acquisition="boss_drop" if (u["drop_source"] or "").strip() else "global_drop",
        )

    def passive(self, name: str, epoch: str, ascendancy: str | None = None) -> dict | None:
        q = "SELECT * FROM passive_nodes WHERE name = ?"
        args: tuple = (name,)
        if ascendancy:
            q += " AND ascendancy_name = ?"
            args = (name, ascendancy)
        p = self.con.execute(q + " ORDER BY CAST(node_id AS INTEGER) LIMIT 1", args).fetchone()
        if p is None:
            return None
        asc = p["ascendancy_name"] or None
        kind = "keystone" if p["is_keystone"] else ("ascendancy_node" if asc else "passive_notable")
        return _entity(
            kind,
            name,
            epoch,
            class_or_slot=asc,
            text=[_clean(s) for s in json.loads(p["stats_json"] or "[]")],
            requirements=[f"ascendancy:{asc}"] if asc else [],
            acquisition="ascendancy" if asc else "tree",
        )

    def resolve(self, ref: str, epoch: str) -> dict | None:
        table, _, name = ref.partition(":")
        if table == "passive":
            base, _, asc = name.partition("@")
            return self.passive(base, epoch, asc or None)
        fn = {"gem": self.gem, "unique": self.unique, "skill": self.skill}.get(table)
        if fn is None:
            raise ValueError(f"Unknown entity ref table: {ref}")
        return fn(name, epoch)

    def glossary(self, term: str) -> str | None:
        row = self.con.execute(
            "SELECT definition_clean FROM keywords WHERE term = ? LIMIT 1", (term,)
        ).fetchone()
        return _clean(row["definition_clean"]) if row else None

    def _distractor_pool(self) -> dict[str, list[tuple[str, str, frozenset[str]]]]:
        if self._pool is None:
            pool: dict[str, list[tuple[str, str, frozenset[str]]]] = {}
            for g in self.con.execute(
                "SELECT name, gem_kind, tags_json, description FROM gems WHERE is_live_poe2 = 1"
            ):
                feats = frozenset(json.loads(g["tags_json"] or "[]")) | frozenset(
                    _TOKEN_RE.findall((g["description"] or "").lower())
                )
                pool.setdefault(f"gem/{g['gem_kind']}", []).append((f"gem:{g['name']}", "", feats))
            for u in self.con.execute(
                "SELECT name, slot_category, explicits_json FROM uniques WHERE is_live_poe2 = 1"
            ):
                feats = frozenset(_TOKEN_RE.findall(u["explicits_json"].lower()))
                pool.setdefault(f"unique/{u['slot_category']}", []).append(
                    (f"unique:{u['name']}", "", feats)
                )
            for p in self.con.execute(
                "SELECT name, ascendancy_name, stats_json FROM passive_nodes "
                "WHERE is_notable = 1 OR is_keystone = 1 OR ascendancy_name IS NOT NULL"
            ):
                asc = p["ascendancy_name"] or ""
                ref = f"passive:{p['name']}" + (f"@{asc}" if asc else "")
                feats = frozenset(_TOKEN_RE.findall(p["stats_json"].lower()))
                pool.setdefault("passive/asc" if asc else "passive/tree", []).append(
                    (ref, asc, feats)
                )
            for key, bucket in pool.items():
                pool[key] = sorted(b for b in bucket if "{" not in b[0] and b[2])
            self._pool = pool
        return self._pool

    def distractor_refs(self, ref: str, k: int, exclude: set[str]) -> list[str]:
        """Pick `k` tag/text-similar same-table refs (deterministic Jaccard ranking)."""
        table, _, name = ref.partition(":")
        pool = self._distractor_pool()
        if table == "gem":
            row = self.con.execute("SELECT gem_kind FROM gems WHERE name = ?", (name,)).fetchone()
            bucket = pool.get(f"gem/{row['gem_kind']}", []) if row else []
        elif table == "unique":
            row = self.con.execute(
                "SELECT slot_category FROM uniques WHERE name = ?", (name,)
            ).fetchone()
            bucket = pool.get(f"unique/{row['slot_category']}", []) if row else []
        elif table == "passive":
            bucket = pool.get("passive/asc" if "@" in name else "passive/tree", [])
        else:
            bucket = pool.get("gem/active", [])
        target = next((f for r, _, f in bucket if r == ref), None)
        if target is None:
            ent = self.resolve(ref, "E1.0") or {}
            blob = " ".join([*ent.get("text", []), *ent.get("tags", [])]).lower()
            target = frozenset(_TOKEN_RE.findall(blob)) | frozenset(ent.get("tags", []))
        scored = sorted(
            (-(len(target & f) / (len(target | f) or 1)), r)
            for r, _, f in bucket
            if r != ref and r not in exclude and r.partition("@")[0] not in exclude
        )
        return list(dict.fromkeys(r for _, r in scored))[:k]


def _apply_subs(lines: list[str], subs: list[list[str]]) -> list[str]:
    out = []
    for line in lines:
        for old, new in subs:
            line = line.replace(old, new)
        if line.strip():
            out.append(line)
    return out


def apply_entity_override(base: dict | None, op: dict, epoch: str) -> dict:
    """Apply one epoch override op; output is shape-identical to DB-read entities."""
    kind = op.get("op")
    if kind == "define":
        spec = dict(op["entity"])
        name = spec.pop("name", None) or (base or {}).get("name") or op["ref"].split(":", 1)[1]
        merged = {**{k: v for k, v in (base or {}).items() if k not in ("eid", "name")}, **spec}
        return _entity(merged.pop("kind"), name, epoch, **merged)
    if base is None:
        raise ValueError(f"Override {op} targets a missing entity")
    out = json.loads(json.dumps(base))
    if kind == "substitute":
        for fld in ("text", "quality_text", "alt_quality_text"):
            out[fld] = _apply_subs(out[fld], op["subs"])
    elif kind == "append_text":
        out["text"] = [*out["text"], *op["text"]]
    elif kind == "drop_stat_ids":
        out["stat_ids"] = [s for s in out["stat_ids"] if s not in set(op["stat_ids"])]
    else:
        raise ValueError(f"Unknown override op: {kind}")
    return out


@dataclass
class BuiltCase:
    snapshot: dict
    ground_truth: dict
    index: dict = field(default_factory=dict)


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load_cases() -> list[dict]:
    return [load_json(p) for p in sorted((SEALED_DIR / "cases").glob("C*.json"))]


def load_override(override_id: str) -> dict:
    return load_json(SEALED_DIR / "overrides" / f"{override_id}.json")


def build_case(case: dict, mat: Materializer) -> BuiltCase:
    epoch = case["rules_epoch"]
    overrides = [load_override(o) for o in case.get("epoch_overrides", [])]
    for ov in overrides:
        if ov["rules_epoch"] != epoch:
            raise ValueError(f"{ov['override_id']} epoch {ov['rules_epoch']} != {epoch}")
    ent_ops: dict[str, list[dict]] = {}
    gloss_ops: dict[str, list[list[str]]] = {}
    behaviors: list[dict] = []
    for ov in overrides:
        for op in ov.get("entities", []):
            ent_ops.setdefault(op["ref"], []).append(op)
        for g in ov.get("glossary", []):
            gloss_ops.setdefault(g["term"], []).extend(g["subs"])
        behaviors.extend(ov.get("engine_behavior", []))

    by_ref: dict[str, dict] = {}

    def materialize(ref: str) -> dict:
        if ref not in by_ref:
            ent = mat.resolve(ref, epoch) if not ref.startswith("override:") else None
            for op in ent_ops.get(ref, []):
                ent = apply_entity_override(ent, op, epoch)
            if ent is None:
                raise ValueError(f"{case['case_ref']}: unresolved entity {ref}")
            by_ref[ref] = ent
        return by_ref[ref]

    core_refs = list(dict.fromkeys(case["entities"]))
    for ref in core_refs:
        materialize(ref)
    k = int(case.get("distractors_per_entity", 4))
    exclude = {r.partition("@")[0] for r in core_refs} | set(core_refs)
    for ref in core_refs:
        if ref.startswith("override:"):
            continue
        for dref in mat.distractor_refs(ref, k, exclude):
            exclude.add(dref)
            materialize(dref)

    entities: dict[str, dict] = {}
    for ent in by_ref.values():
        entities.setdefault(ent["eid"], ent)
    ents = sorted(entities.values(), key=lambda e: e["eid"])

    facts = []
    for term in case.get("glossary", []):
        statement = mat.glossary(term)
        if statement is None:
            raise ValueError(f"{case['case_ref']}: missing glossary term {term}")
        statement = " ".join(_apply_subs([statement], gloss_ops.get(term, [])))
        facts.append(
            {
                "fid": make_fid(term, epoch),
                "term": term,
                "statement": statement,
                "fact_class": "glossary",
            }
        )
    for b in behaviors:
        eids = sorted({materialize(r)["eid"] for r in b["applies_to"]})
        if len(eids) < 3:
            raise ValueError(f"Engine-behavior fact {b['term']!r} singles out < 3 entities")
        facts.append(
            {
                "fid": make_fid(b["term"], epoch),
                "term": b["term"],
                "statement": b["statement"],
                "fact_class": "engine_behavior",
                "applies_to_eids": eids,
            }
        )
    ents = sorted({e["eid"]: e for e in [*ents, *by_ref.values()]}.values(), key=lambda e: e["eid"])
    sid = snap_id(case["case_ref"])
    snapshot = {
        "schema_version": "discovery-snapshot/1",
        "snapshot_id": sid,
        "rules_context": {
            "game": "poe2",
            "rules_epoch": epoch,
            "league_mode": "softcore_trade",
            "client_build_hint": "1.0.0.2" if epoch == "E1.0" else None,
        },
        "fidelity_tier": case["fidelity_tier"],
        "task": {"objective": OBJECTIVE, "top_k": 20, "output_schema": "discovery-hypotheses/1"},
        "universe": {
            "mode": "slice_with_distractors",
            "entity_count": len(ents),
            "base_db_ref": None,
        },
        "entities": ents,
        "mechanics_facts": sorted(facts, key=lambda f: f["fid"]),
        "constraints": {
            "weapon_sets": {
                "count": 2,
                "per_set_passive_points": True,
                "skill_weapon_binding": True,
            },
            "support_compatibility": "skill_types_rpn",
            "limits": {"server_actions_per_second_soft": 20, "dot_damage_display_cap": None},
        },
    }

    gt_spec = case["ground_truth"]

    def eid_of(ref: str) -> str:
        return materialize(ref)["eid"] if ":" in ref and not ref.startswith("q:") else ref

    tuples = []
    for t in gt_spec["target_tuples"]:
        row = {"tuple_id": t["tuple_id"], "core_eids": [eid_of(r) for r in t["core"]]}
        if t.get("any_of"):
            row["any_of_eid_groups"] = [sorted({eid_of(r) for r in grp}) for grp in t["any_of"]]
        row["credit"] = t["credit"]
        if t.get("contaminated"):
            row["contaminated"] = True
        tuples.append(row)
    graph = gt_spec["causal_graph"]
    provenance = list(gt_spec.get("provenance", []))
    notes = list(gt_spec.get("reconstruction_notes", []))
    for ov in overrides:
        provenance.extend(ov.get("provenance", []))
        notes.extend(f"[{ov['override_id']}] {n}" for n in ov.get("notes", []))
    ground_truth = {
        "schema_version": "discovery-ground-truth/1",
        "snapshot_id": sid,
        "case_ref": case["case_ref"],
        "target_tuples": tuples,
        "required_mechanism_tags": gt_spec["required_mechanism_tags"],
        "causal_graph": {
            "nodes": [{"nid": n, "ref": eid_of(r), "label": lbl} for n, r, lbl in graph["nodes"]],
            "edges": [
                {"src": s, "dst": d, "type": t, "note": note} for s, d, t, note in graph["edges"]
            ],
            "critical_edges": graph["critical_edges"],
        },
        "growth_class": gt_spec["growth_class"],
        "provenance": provenance,
        "reconstruction_notes": notes,
        "confidence": gt_spec["confidence"],
        "live_status": gt_spec["live_status"],
        "epoch_overrides": [ov["override_id"] for ov in overrides],
    }
    index = {
        "case_ref": case["case_ref"],
        "epoch": epoch,
        "tier": case["fidelity_tier"],
        "entities": len(ents),
        "facts": len(facts),
    }
    return BuiltCase(snapshot, ground_truth, index)


def build_benchmark(out_dir: Path, db_path: Path = DEFAULT_DB) -> dict[str, dict]:
    """Write `fixtures/SNAP-*.json` and sealed `ground_truth/SNAP-*.gt.json` + INDEX."""
    out_dir = Path(out_dir)
    (out_dir / "fixtures").mkdir(parents=True, exist_ok=True)
    (out_dir / "ground_truth").mkdir(parents=True, exist_ok=True)
    mat = Materializer(db_path)
    index: dict[str, dict] = {}
    for case in load_cases():
        built = build_case(case, mat)
        sid = built.snapshot["snapshot_id"]
        (out_dir / "fixtures" / f"{sid}.json").write_text(
            json.dumps(built.snapshot, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        (out_dir / "ground_truth" / f"{sid}.gt.json").write_text(
            json.dumps(built.ground_truth, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        index[sid] = built.index
    (out_dir / "ground_truth" / "INDEX.json").write_text(
        json.dumps(index, indent=1, sort_keys=True), encoding="utf-8"
    )
    return index


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    args = parser.parse_args()
    print(json.dumps(build_benchmark(args.out, args.db), indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
