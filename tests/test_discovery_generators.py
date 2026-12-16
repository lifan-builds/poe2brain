# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""PR-3 + PR-4 gates: Layer 2 M1-M5 generators (`poe2brain.discovery.generators`) and the
blind-spot upgrades they rely on (conditional restrictions, per-skill statMap, runtime parseMod
coverage, structural detectors, support-gem sleepers, supplemental mechanics facts)."""

from __future__ import annotations

import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import jsonschema
import pytest
from typer.testing import CliRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from benchmarks.discovery import runners  # noqa: E402
from benchmarks.discovery.evaluator import score  # noqa: E402
from benchmarks.discovery.snapshot_builder import build_benchmark  # noqa: E402

from poe2brain.discovery.generators import discover  # noqa: E402
from poe2brain.discovery.generators.base import Signals  # noqa: E402
from poe2brain.discovery.generators.context import build_context  # noqa: E402
from poe2brain.discovery.generators.m3_cycles import generate as m3_generate  # noqa: E402
from poe2brain.discovery.generators.structural import (  # noqa: E402
    count_quality_breakpoints,
    curse_count_scaler,
    percent_max_life_debuff,
    quality_breakpoints,
    scan_sqlite,
    stored_debuff_bonus,
    unmodeled_spread_projectiles,
)
from poe2brain.discovery.mig import build_mig  # noqa: E402
from poe2brain.discovery.mig.extract_text import extract_line  # noqa: E402
from poe2brain.discovery.mig.pob2_blindspot import (  # noqa: E402
    blindspot_edges,
    load_blindspots,
    load_parse_coverage,
    run_parse_coverage,
    skill_statmap_keys,
)

SCHEMA = json.loads(
    (REPO_ROOT / "benchmarks/discovery/schemas/hypothesis_schema.json").read_text("utf-8")
)
DB = REPO_ROOT / "data" / "poe2.sqlite"


@pytest.fixture(autouse=True)
def _isolated_parse_coverage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import poe2brain.discovery.mig.pob2_blindspot as blindspot

    monkeypatch.setattr(blindspot, "default_coverage_path", lambda: tmp_path / "coverage.json")


@pytest.fixture(scope="module")
def bench(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict]:
    out = tmp_path_factory.mktemp("gen_bench")
    import poe2brain.discovery.mig.pob2_blindspot as blindspot

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(blindspot, "default_coverage_path", lambda: out / "coverage.json")
        build_benchmark(out)
        run = out / "hypotheses" / "engine"
        run.mkdir(parents=True)
        for f in sorted((out / "fixtures").glob("SNAP-*.json")):
            doc = discover(json.loads(f.read_text("utf-8")))
            (run / f.name).write_text(json.dumps(doc), encoding="utf-8")
        return out, score.evaluate(out, run)


# --- PR-4 benchmark gates -------------------------------------------------------------------


def test_engine_meets_recall_and_noise_gates_on_12_sealed_cases(bench: tuple[Path, dict]) -> None:
    out, res = bench
    assert res["n"] == 12 and res["SpoilerHits"] == 0
    assert res["Recall@20"] >= 0.854, res
    assert res["BlindRecall@20"] >= 0.812, res
    assert res["Noise@20"] == 0.0, res
    # Official explanation needs exact agreement on GT quantity names; the MIG vocabulary is
    # generic, so this is a regression floor, not the PR-4 >= 2.0 gate (see PR notes).
    assert res["MeanExplanation(0-3)"] >= 1.0
    assert res["DiagExplanationAbstractWildcard(0-3)"] >= res["MeanExplanation(0-3)"]
    for f in sorted((out / "hypotheses" / "engine").glob("SNAP-*.json")):
        doc = json.loads(f.read_text("utf-8"))
        jsonschema.validate(doc, SCHEMA)
        assert 0 < len(doc["hypotheses"]) <= 20
        assert [h["rank"] for h in doc["hypotheses"]] == list(range(1, len(doc["hypotheses"]) + 1))


def test_engine_is_rename_invariant_on_all_12_cases(bench: tuple[Path, dict]) -> None:
    out, _ = bench
    inv = runners.rename_invariance(out)
    assert inv["n"] == 12 and inv["invariant"] == 12, inv["rows"]


def test_engine_output_is_deterministic(bench: tuple[Path, dict]) -> None:
    out, _ = bench
    f = sorted((out / "fixtures").glob("SNAP-*.json"))[0]
    snap = json.loads(f.read_text("utf-8"))
    assert discover(snap) == discover(snap)


# --- 4939700979: conditional restrictions vs hypothetical exceptions ------------------------


def test_conditional_restriction_keeps_cap_edge_with_condition() -> None:
    def caps(line: str) -> list:
        return [e for e in extract_line("E1", line, "stat_template") if e.type == "caps_or_clamps"]

    (cap,) = caps("If you have Rage you cannot Ignite")
    assert cap.bound == "cannot"
    assert cap.condition == "conditional:you_have_rage_you"
    assert not caps("Explosions are Hits for Ignite unless the source states it cannot Ignite.")
    assert not caps("Hits Ignite if the skill states it cannot Ignite")
    assert [e.condition for e in caps("Cannot Ignite")] == ["hard_caps"]


# --- G-03 / G-04: PoB2 blind-spot coverage --------------------------------------------------


def _checkout(tmp_path: Path) -> Path:
    src = tmp_path / "src"
    (src / "Data" / "Skills").mkdir(parents=True)
    (src / "Modules").mkdir()
    (src / "Data" / "ModCache.lua").write_text(
        'c["Hits inflict Mystery for 8 seconds"]={nil,"Hits inflict Mystery for 8 seconds"}\n'
        'c["40% increased Widget"]={nil,"40% increased Widget"}\n'
        'c["10% increased Widget"]={{[1]={name="Widget",type="INC",value=10}},nil}\n',
        encoding="utf-8",
    )
    (src / "Data" / "SkillStatMap.lua").write_text('["mapped_damage_per_stage"] = {\n}', "utf-8")
    (src / "Data" / "Skills" / "sup_x.lua").write_text(
        'skills["SupportX"] = {\n\tstatMap = {\n\t\t["support_x_ignite_effect_+%_final"] = {\n'
        '\t\t\tmod("AilmentMagnitude", "MORE", nil),\n\t\t},\n\t},\n\tbaseFlags = {\n\t},\n}\n',
        encoding="utf-8",
    )
    return src


def test_per_skill_statmap_blocks_count_as_handled(tmp_path: Path) -> None:
    src = _checkout(tmp_path)
    text = (src / "Data" / "Skills" / "sup_x.lua").read_text("utf-8")
    assert skill_statmap_keys(text) == {"support_x_ignite_effect_+%_final"}
    spots = load_blindspots(src)
    assert "support_x_ignite_effect_+%_final" in spots.handled_stat_ids
    snap = {
        "entities": [
            {
                "eid": "E1",
                "name": "Alpha",
                "text": [],
                "stat_ids": [
                    "support_x_ignite_effect_+%_final",
                    "unmapped_damage_per_stage",
                ],
            }
        ]
    }
    assert [e.evidence[0] for e in blindspot_edges(snap, spots)] == ["unmapped_damage_per_stage"]


def test_runtime_parse_coverage_overrides_modcache(tmp_path: Path) -> None:
    src = _checkout(tmp_path)
    spots = load_blindspots(src, coverage_path=tmp_path / "none.json")
    assert spots.mod_status("40% increased Widget") is None  # parsed elsewhere in the cache
    assert spots.mod_status("Hits inflict Mystery for 3 seconds") == "nil"
    calls: list[list[str]] = []

    def fake_parser(lines: list[str], src_dir: Path) -> list[str]:
        calls.append(lines)
        return ["ok" if "Mystery" in ln else "nil" for ln in lines]

    cov = tmp_path / "cov.json"
    lines = ["Hits inflict Mystery for 8 seconds", "Brand new line nobody cached"]
    summary = run_parse_coverage(lines, src_dir=src, out_path=cov, parser=fake_parser)
    assert summary["counts"] == {"nil": 1, "ok": 1} and calls == [sorted(lines)]
    assert load_parse_coverage(cov)["brand new line nobody cached"] == "nil"
    spots = load_blindspots(src, coverage_path=cov)
    assert spots.coverage_source == str(cov)
    assert spots.mod_status("Hits inflict Mystery for 3 seconds") is None
    assert spots.mod_status("Brand new line nobody cached") == "nil"
    snap = {
        "entities": [
            {"eid": "E1", "name": "Alpha", "text": ["Brand new line nobody cached"], "stat_ids": []}
        ]
    }
    (edge,) = blindspot_edges(snap, spots)
    assert (edge.extractor, edge.condition) == ("pob2_modcache_nil", "nil")
    missing = run_parse_coverage(lines, src_dir=tmp_path / "nope", parser=fake_parser)
    assert missing["available"] is False


def _real_runtime() -> bool:
    from poe2brain.config import get_pob2_paths
    from poe2brain.discovery.mig.pob2_blindspot import find_pob2_src

    return find_pob2_src() is not None and get_pob2_paths().luajit_bin.is_file()


@pytest.mark.skipif(not _real_runtime(), reason="PoB2 checkout + LuaJIT not mounted")
def test_real_parsemod_coverage_runs_headless(tmp_path: Path) -> None:
    lines = ["Attack Hits inflict Spectral Fire for 8 seconds", "10% increased Damage"]
    summary = run_parse_coverage(lines, out_path=tmp_path / "cov.json")
    assert summary["available"] and summary["lines"] == 2
    cov = json.loads((tmp_path / "cov.json").read_text("utf-8"))["lines"]
    assert cov == {lines[0]: "nil", lines[1]: "ok"}


# --- G-16 structural detectors (generic fixtures) -------------------------------------------


def test_quality_breakpoints_floor_count_stats() -> None:
    bps = quality_breakpoints(0.1)
    assert [b["added"] for b in bps] == [2, 2, 3, 4, 4]
    assert [b["relative_gain"] for b in bps] == [3.0, 3.0, 4.0, 5.0, 5.0]
    assert bps[1]["next_breakpoint_quality"] == 30
    hits = count_quality_breakpoints(
        ["base_number_of_projectiles: 0.1 per 1% quality", "damage_+%: 2 per 1% quality"]
    )
    assert [h["stat_id"] for h in hits] == ["base_number_of_projectiles"]


def test_percent_max_life_debuff_and_stored_bonus() -> None:
    hit = percent_max_life_debuff(
        "Your Mire applies Rot on enemies, causing them to gain 3% of their maximum Life as "
        "Frostbite per second"
    )
    assert hit == {"percent_per_second": 3.0, "debuff": "Frostbite"}
    assert stored_debuff_bonus(10_000, 100_000, 2.0, 5.0) == 10_000
    assert stored_debuff_bonus(50_000, 100_000, 2.0, 5.0) == pytest.approx(10_000)
    assert stored_debuff_bonus(90_000, 100_000, 2.0, 60.0) == pytest.approx(50_000)


def test_curse_count_scaler_and_spread_projectiles() -> None:
    flags = curse_count_scaler(
        [
            "Curses you inflict ignore Curse limit",
            "Gain 20% of Damage as Extra Fire per Curse on target",
        ]
    )
    assert flags == {
        "per_curse": True,
        "ignores_curse_limit": True,
        "infinite_duration": False,
        "unbounded": True,
    }
    assert curse_count_scaler(["10% increased Curse Duration"]) is None
    assert unmodeled_spread_projectiles(["Projectile"], ["Fires 5 Projectiles in a spread"]) == {
        "projectiles": 5.0,
        "spread_wording": True,
        "sheet_dps_upper_multiplier": 5.0,
    }
    assert (
        unmodeled_spread_projectiles(["Projectile", "Barrageable"], ["Fires 5 Projectiles"]) is None
    )


def test_structural_detectors_over_live_sqlite() -> None:
    found = scan_sqlite(DB)
    pb = next(x for x in found["quality_breakpoints"] if x["name"] == "Plasma Blast")
    assert [b["added"] for b in pb["hits"][0]["breakpoints"]] == [2, 2, 3, 4, 4]
    assert "Plasma Blast" in {x["name"] for x in found["unmodeled_spread_projectiles"]}
    assert "Sanguinic Corruption" in {x["name"] for x in found["percent_max_life_debuff"]}
    coil = next(x for x in found["curse_count_scaler"] if x["name"] == "Liminal Coil")
    assert coil["ignores_curse_limit"] is True


def _snap(entities: list[dict], facts: list[dict] | None = None) -> dict:
    ents = [
        {
            "kind": "unique",
            "tags": [],
            "skill_types": [],
            "stat_ids": [],
            "quality_text": [],
            "alt_quality_text": [],
            **e,
        }
        for e in entities
    ]
    return {"snapshot_id": "SNAP-TEST", "entities": ents, "mechanics_facts": facts or []}


def test_never_ignite_pruner_and_loop_gain_gate() -> None:
    snap = _snap(
        [
            {"eid": "E1", "name": "Alpha", "text": ["(75-100)% increased Ignite Magnitude"]},
            {
                "eid": "E2",
                "name": "Beta",
                "text": [
                    "Deals 50% of Ignite Magnitude as unscalable Fire damage",
                    "Cannot Ignite",
                ],
            },
        ]
    )
    ctx = build_context(snap, build_mig(snap, use_pob2=False))
    assert "ignite" in ctx.blocked["E2"]
    assert not any("ignite" in p.node for p in ctx.writes["E2"])
    assert ctx.link_weight("E1", "E2") > 0 and ctx.link_weight("E2", "E1") == 0
    loop = _snap(
        [
            {"eid": "E1", "name": "Alpha", "text": ["Gain 1 Rage when you Consume a Corpse"]},
            {"eid": "E2", "name": "Beta", "text": ["Consumes 5 Rage to create a Corpse"]},
            *(
                {"eid": f"E{i}", "name": f"D{i}", "text": [f"{i}% increased Armour"]}
                for i in range(3, 7)
            ),
        ]
    )
    lctx = build_context(loop, build_mig(loop, use_pob2=False))
    cands = m3_generate(lctx, Signals(lctx))
    assert any(set(c.core) == {"E1", "E2"} for c in cands)
    assert all(c.growth != "polynomial" or c.loop_gain is not None for c in cands)


def test_dense_search_bounds_and_retains_specific_paths() -> None:
    from poe2brain.discovery.generators import m3_cycles, m4_unmodeled
    from poe2brain.discovery.generators.context import MAX_NEIGHBORS, Link

    snap = _snap(
        [{"eid": f"E{i:02d}", "name": f"N{i}", "text": ["Fires 5 Projectiles"]} for i in range(64)]
    )
    ctx = build_context(snap, build_mig(snap, use_pob2=False))
    sig = Signals(ctx)
    for a in ctx.eids:
        for b in ctx.eids:
            if a == b:
                continue
            edges = (sig(a)["projectile_mult"], sig(b)["projectile_mult"])
            ctx.links[a, b] = [Link(a, b, "res:common", 4, edges)]
    assert not m3_cycles.generate(ctx, sig)
    assert not m4_unmodeled.generate(ctx, sig)

    # Give each source many rare edges with ties. Both searches should prefer
    # the strong ring, even when the input dictionary is traversed backwards.
    for i, a in enumerate(ctx.eids):
        for j, b in enumerate(ctx.eids):
            if a == b:
                continue
            weight = 3 if (j - i) % 4 in (1, 3) and i // 4 == j // 4 else 1
            ctx.links[a, b].append(Link(a, b, f"q:{b}", weight, ctx.links[a, b][0].edges))
    adj = ctx.strong_neighbors()
    assert all(len(row) == MAX_NEIGHBORS for row in adj.values())
    ctx.links = dict(reversed(ctx.links.items()))
    assert ctx.strong_neighbors() == adj
    cycles = m3_cycles.generate(ctx, sig)
    paths = m4_unmodeled.generate(ctx, sig)
    assert len(cycles) <= len(ctx.eids) * m3_cycles.MAX_EXPANSIONS
    assert len(paths) <= len(ctx.eids) * MAX_NEIGHBORS * (1 + m4_unmodeled.MAX_CONTINUATIONS)
    assert any(c.core == ("E00", "E01", "E02", "E03") for c in cycles)
    assert any(c.core == ("E00", "E01", "E02") for c in paths)


@pytest.mark.parametrize(
    ("items", "allowed"),
    [
        (["Bow", "Quiver"], True),
        (["Quiver"], False),
        (["Crossbow", "Quiver"], False),
        (["One Hand Sword", "Quiver"], False),
        (["Crossbow", "Dagger"], False),
        (["Dagger", "Dagger", "Dagger"], False),
        (["Wand", "Sceptre"], True),
        (["Two Hand Mace", "Shield"], False),
        (["One Hand Mace", "Shield"], True),
        (["Ring", "Ring"], True),
        (["Helmet", "Helmet"], False),
    ],
)
def test_slot_legality_uses_metadata_across_renames(items: list[str], allowed: bool) -> None:
    from benchmarks.discovery.evaluator.zero_hardcoding_audit import rename_snapshot

    from poe2brain.discovery.generators.legality import Legality

    snap = _snap(
        [
            {"eid": f"E{i}", "name": f"Item{i}", "item_class": item, "text": []}
            for i, item in enumerate(items)
        ]
    )
    ids = tuple(e["eid"] for e in snap["entities"])
    for case in (snap, rename_snapshot(snap)):
        assert Legality(case).allows(ids) is allowed


def test_weapon_sets_and_trigger_links_are_explicit() -> None:
    from poe2brain.discovery.generators.legality import Legality

    snap = _snap(
        [
            {"eid": "E1", "weapon_type": "Sword", "two_handed": True, "offhand_compat": ["Focus"]},
            {"eid": "E2", "slot": "focus"},
            {"eid": "E3", "class_or_slot": "crossbow:Any Base"},
            {"eid": "E4", "kind": "active_skill", "skill_types": ["Bow"]},
            {"eid": "E5", "kind": "active_skill"},
            {"eid": "E6", "kind": "active_skill"},
            {"eid": "E7", "kind": "spirit_or_meta", "skill_types": ["Meta"]},
            {"eid": "E8", "kind": "active_skill", "skill_types": ["Grenade"]},
            {"eid": "E9", "kind": "active_skill", "skill_types": ["Shapeshift"]},
            {"eid": "E10", "kind": "active_skill", "skill_types": ["UsableWhileShapeshifted"]},
        ]
    )
    rules = Legality(snap)
    assert rules.allows(("E1", "E2"))
    assert not rules.allows(("E3", "E4"))
    assert rules.allows(("E3", "E4"), cross_set=True)
    assert not rules.allows(("E4", "E8"))
    assert not rules.allows(("E4", "E5", "E6"))
    assert rules.allows(("E4", "E5", "E6", "E7"))
    assert not rules.allows(("E5", "E9"))
    assert rules.allows(("E9", "E10"))
    snap["constraints"] = {"weapon_sets": {"count": 1}}
    assert not Legality(snap).allows(("E3", "E4"), cross_set=True)


def test_sceptre_occupies_main_hand_beside_shield() -> None:
    from poe2brain.discovery.generators.legality import Legality

    rules = Legality(
        _snap(
            [
                {"eid": "E1", "item_class": "Sceptre"},
                {"eid": "E2", "item_class": "Shield"},
                {"eid": "E3", "kind": "active_skill", "weapon_types": ["Wand"]},
            ]
        )
    )
    assert rules.allows(("E1", "E2"))
    assert rules.allows(("E1", "E3"))
    assert not rules.allows(("E1", "E2", "E3"))


@pytest.mark.parametrize(
    ("offhand", "weapons", "compatible"),
    [
        ("Shield", ["One Handed Axe", "Two Handed Mace"], "axe"),
        ("Quiver", ["Bow", "Crossbow"], "bow"),
    ],
)
def test_alternative_weapons_obey_offhand_compatibility(offhand, weapons, compatible) -> None:
    from poe2brain.discovery.generators.legality import Legality

    snap = _snap(
        [
            {"eid": "E1", "item_class": offhand, "offhand_compat": ["wand"]},
            {"eid": "E2", "kind": "active_skill", "weapon_types": weapons},
        ]
    )
    assert not Legality(snap).allows(("E1", "E2"))
    snap["entities"][0]["offhand_compat"].append(compatible)
    assert Legality(snap).allows(("E1", "E2"))


@pytest.mark.parametrize(
    ("items", "can_swap"),
    [
        (["Sceptre"] * 2, True),
        (["Sceptre"] * 3, False),
        (["Dagger"] * 3, True),
        (["Dagger"] * 4, True),
        (["Dagger"] * 5, False),
        (["Ring"] * 3, False),
        (["Body Armour"] * 2, False),
    ],
)
def test_only_hand_limits_are_per_weapon_set(items, can_swap) -> None:
    from poe2brain.discovery.generators.legality import Legality

    snap = _snap([{"eid": f"E{i}", "item_class": item} for i, item in enumerate(items)])
    ids = tuple(e["eid"] for e in snap["entities"])
    rules = Legality(snap)
    assert not rules.allows(ids)
    assert rules.allows(ids, cross_set=True) is can_swap


def test_only_explicit_m2_chain_can_split_weapon_classes() -> None:
    snap = _snap(
        [
            {"eid": "E1", "name": "Alpha", "item_class": "Bow", "text": ["Gain 1 Life"]},
            {
                "eid": "E2",
                "name": "Beta",
                "item_class": "Dagger",
                "text": ["5% more Damage per Life"],
            },
        ]
    )

    def paired() -> list:
        return [h for h in discover(snap, use_pob2=False)["hypotheses"] if len(h["core_eids"]) == 2]

    assert paired() == []
    snap["entities"][1]["text"].append("Keep the modifiers from this Weapon Set")
    (chain,) = paired()
    assert "M2.cross_set_snapshot" in chain["mechanism_tags"]
    assert any(e["type"] == "persists_across_weapon_swap" for e in chain["causal_chain"])


@pytest.mark.parametrize("item", [{"item_class": "Belt"}, {"kind": "keystone"}])
def test_zero_cap_core_can_supply_its_own_reduction(item) -> None:
    lines = ["Maximum Ember is equal to your Maximum Mana", "100% reduced maximum Mana"]
    snap = _snap([{"eid": "E1", "name": "Alpha", "text": lines, **item}])
    (hyp,) = discover(snap, use_pob2=False)["hypotheses"]
    assert hyp["core_eids"] == ["E1"] and hyp["support_eids"] == []
    assert hyp["growth_class"] == "resource_free"
    assert {line for e in hyp["causal_chain"] for line in e["evidence_lines"]} == set(lines)


def test_zero_cap_keeps_interdependent_reducers_together() -> None:
    snap = _snap(
        [
            {"eid": "E1", "name": "Alpha", "text": ["Maximum Ember is equal to your Maximum Mana"]},
            {
                "eid": "E2",
                "name": "Beta",
                "item_class": "Quiver",
                "text": ["60% reduced maximum Mana"],
            },
            {
                "eid": "E3",
                "name": "Gamma",
                "item_class": "Bow",
                "text": ["40% reduced maximum Mana"],
            },
        ]
    )
    doc = discover(snap, use_pob2=False)
    hyp = next(h for h in doc["hypotheses"] if h["core_eids"] == ["E1"])
    assert hyp["growth_class"] == "resource_free"
    assert set(hyp["support_eids"]) == {"E2", "E3"}
    cited = {line for e in hyp["causal_chain"] for line in e["evidence_lines"]}
    assert {"60% reduced maximum Mana", "40% reduced maximum Mana"} <= cited


def test_zero_cap_cannot_sum_conflicting_equipment() -> None:
    snap = _snap(
        [
            {"eid": "E1", "name": "Alpha", "text": ["Maximum Ember is equal to your Maximum Mana"]},
            {
                "eid": "E2",
                "name": "Beta",
                "item_class": "Belt",
                "text": ["60% reduced maximum Mana"],
            },
            {
                "eid": "E3",
                "name": "Gamma",
                "item_class": "Belt",
                "text": ["40% reduced maximum Mana"],
            },
        ]
    )
    assert not any(
        h["growth_class"] == "resource_free" for h in discover(snap, use_pob2=False)["hypotheses"]
    )


def test_legality_applies_to_core_and_combined_supports() -> None:
    snap = _snap(
        [
            {"eid": "E1", "name": "Alpha", "item_class": "Crossbow", "text": ["Consumes 5 Rage"]},
            {"eid": "E2", "name": "Beta", "item_class": "Dagger", "text": ["Gain 1 Rage"]},
            {"eid": "E3", "name": "Gamma", "item_class": "Ring", "text": ["Gain 2 Rage"]},
        ]
    )
    doc = discover(snap, use_pob2=False)
    assert any(h["core_eids"] == ["E1", "E3"] for h in doc["hypotheses"])
    for h in doc["hypotheses"]:
        assert not {"E1", "E2"} <= set(h["core_eids"] + h["support_eids"])


def test_define_override_preserves_equipment_metadata() -> None:
    from benchmarks.discovery.snapshot_builder import apply_entity_override

    from poe2brain.discovery.generators.legality import Legality

    equipment = {
        "item_class": "Two Hand Sword",
        "slot": "main hand",
        "weapon_type": "Sword",
        "two_handed": True,
    }
    base = {"name": "Alpha", "kind": "unique", "class_or_slot": "sword:Alpha", **equipment}
    sword = apply_entity_override(base, {"op": "define", "entity": {"text": []}}, "test")
    assert equipment.items() <= sword.items()
    rules = Legality(_snap([sword, {"eid": "E1", "item_class": "Shield"}]))
    assert not rules.allows((sword["eid"], "E1"))
    changes = {"two_handed": False, "offhand_compat": ["Shield"]}
    one_hand = apply_entity_override(base, {"op": "define", "entity": changes}, "test")
    assert one_hand["two_handed"] is False and one_hand["offhand_compat"] == ["Shield"]
    skill = {"kind": "active_skill", "name": "Beta", "weapon_types": ["One Hand Sword"]}
    defined = apply_entity_override(None, {"op": "define", "entity": skill}, "test")
    assert defined["weapon_types"] == skill["weapon_types"]


def test_resolved_skill_supplies_weapon_restrictions_without_aliases(tmp_path: Path) -> None:
    from poe2brain.discovery.snapshot import SkillIndex

    src = _checkout(tmp_path)
    (src / "Data/Skills/act_test.lua").write_text(
        'skills["MoltenForgeFallPlayer"] = { weaponTypes = { ["Two Hand Mace"] = true } }',
        encoding="utf-8",
    )
    with closing(sqlite3.connect(f"{DB.as_uri()}?mode=ro", uri=True)) as con:
        con.row_factory = sqlite3.Row
        index = SkillIndex(con, src)
        gem = dict(con.execute("SELECT * FROM gems WHERE name='Molten Forge'").fetchone())
    gem["alias_ids_json"] = "[]"
    assert index.gem(gem, "test")["weapon_types"] == ["Two Hand Mace"]


def test_live_skill_restrictions_match_alias_ids_and_intersect(tmp_path, monkeypatch) -> None:
    from poe2brain.discovery import snapshot
    from poe2brain.discovery.generators.legality import Legality

    src = _checkout(tmp_path)
    (src / "Data/Skills/act_test.lua").write_text(
        'skills["MoltenForgeFallPlayer"] = {\n'
        '  weaponTypes = { ["One Hand Mace"] = true, ["Two Hand Mace"] = true, },\n}\n'
        'skills["AncestralCryPlayer"] = { weaponTypes = { ["Two Hand Mace"] = true, } }\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(snapshot, "find_pob2_src", lambda: src)
    snap = snapshot.build_live_snapshot(DB)
    by_name = {e["name"]: e for e in snap["entities"]}
    first = by_name["Molten Forge"]
    second = by_name["Ancestral Cry"]
    assert first["weapon_types"] == ["One Hand Mace", "Two Hand Mace"]
    snap = _snap(
        [
            first,
            second,
            {"eid": "E1", "item_class": "One Hand Mace"},
            {"eid": "E2", "item_class": "Two Hand Mace"},
            {"eid": "E3", "item_class": "Two Hand Sword"},
            {"eid": "E4", "item_class": "Shield"},
        ]
    )
    rules = Legality(snap)
    assert rules.allows((first["eid"], "E1"))
    assert not rules.allows((first["eid"], "E3"))
    pair = (first["eid"], second["eid"])
    assert rules.allows((*pair, "E2"))
    assert not rules.allows((*pair, "E1"))
    assert not rules.allows((*pair, "E4"))


def test_private_pools_and_self_ignites_do_not_link_to_enemy_effects() -> None:
    snap = _snap(
        [
            {
                "eid": "E1",
                "name": "Alpha",
                "text": ["Always Ignite enemies", "Gain 1 Energy"],
                "skill_types": ["GeneratesEnergy"],
            },
            {
                "eid": "E2",
                "name": "Beta",
                "text": ["Used when you become Ignited", "Gain 1 Charge"],
                "tags": ["charm"],
            },
            {"eid": "E3", "name": "Gamma", "text": ["Consumes 1 Energy", "Consumes 1 Charge"]},
        ]
    )
    ctx = build_context(snap, build_mig(snap, use_pob2=False))
    assert ("E1", "E2") not in ctx.links
    assert ("E1", "E3") not in ctx.links
    assert ("E2", "E3") not in ctx.links


def test_zero_cap_boundary_requires_summed_reductions(tmp_path: Path) -> None:
    def run(reductions: list[int]) -> dict:
        ents = [
            {
                "eid": "E0",
                "name": "Pact",
                "kind": "ascendancy_node",
                "text": [
                    "Maximum Ember is equal to your Maximum Mana",
                    "When you reach maximum Ember, take Fire Damage equal to 100% of your "
                    "maximum Life",
                ],
            }
        ]
        ents += [
            {"eid": f"E{i + 1}", "name": f"R{i}", "text": [f"{r}% reduced maximum Mana"]}
            for i, r in enumerate(reductions)
        ]
        return discover(_snap(ents), use_pob2=False)

    full = run([40, 35, 30])
    top = next(h for h in full["hypotheses"] if h["core_eids"] == ["E0"])
    assert "M5.zero_cap_boundary" in top["mechanism_tags"]
    assert top["growth_class"] == "resource_free"
    assert set(top["support_eids"]) >= {"E1", "E2", "E3"}
    short = run([20, 10])
    weak = next(h for h in short["hypotheses"] if h["core_eids"] == ["E0"])
    assert weak["growth_class"] != "resource_free"
    assert "summed reductions stay below 100%" in weak.get("uncertainty", [])


def test_hypotheses_are_grounded_by_complete_source_lines(bench: tuple[Path, dict]) -> None:
    out, _ = bench
    for f in sorted((out / "fixtures").glob("SNAP-*.json")):
        snap = json.loads(f.read_text("utf-8"))
        text = score.corpus(snap)
        doc = json.loads((out / "hypotheses" / "engine" / f.name).read_text("utf-8"))
        assert all(score.grounded(h, text) for h in doc["hypotheses"]), f.name


# --- G-17 support / lineage-support sleepers -----------------------------------------------


def test_sleeper_scanner_scores_support_and_lineage_gems() -> None:
    from poe2brain.knowledge.sleeper_scanner import scan_mechanical_sleepers

    report = scan_mechanical_sleepers(limit=40)
    kinds = {s.gem_kind for s in report.top_skills}
    assert "lineage_support" in kinds
    sup = [s for s in report.top_skills if s.gem_kind in ("support", "lineage_support")]
    assert all(any(x.startswith(("support_", "patch_")) for x in s.leverage_signals) for s in sup)
    support_names = {s.name for s in sup}
    assert not any(set(c.skills) & support_names for c in report.top_combos)


# --- G-07 supplemental Blood Fever mechanics fact ------------------------------------------


def test_blood_fever_overlay_fact_is_served_without_touching_sqlite() -> None:
    from poe2brain.knowledge.db import GamedataDB
    from poe2brain.knowledge.mechanics import explain_mechanic
    from poe2brain.knowledge.mechanics_overlay import overlay_fact_rows

    rows = overlay_fact_rows([])
    assert [r["slug"] for r in rows] == ["blood_fever_percent_max_life_cb"]
    assert overlay_fact_rows(["blood_fever_percent_max_life_cb"]) == []
    fact = rows[0]
    assert "2% of its maximum Life per second" in str(fact["poe2_live_rule"])
    assert "prevents Damage over time from removing Corrupted Blood" in str(fact["poe2_live_rule"])
    exp = explain_mechanic(GamedataDB(auto_sync=False), "blood fever")
    assert exp.facts and exp.facts[0].slug == "blood_fever_percent_max_life_cb"
    assert percent_max_life_debuff(
        "Your Blood Ground applies Blood Fever on enemies, causing them to gain 2% of their "
        "maximum Life as Corrupted Blood per second"
    ) == {"percent_per_second": 2.0, "debuff": "Corrupted Blood"}


# --- CLI ------------------------------------------------------------------------------------


@pytest.fixture
def unset_realm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from poe2brain.config import get_pob2_dir

    monkeypatch.delenv("POE2_REALM", raising=False)
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(get_pob2_dir()))
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))


def test_discover_cli_run_and_structural(bench: tuple[Path, dict], unset_realm) -> None:
    from poe2brain.cli import app

    out, _ = bench
    f = sorted((out / "fixtures").glob("SNAP-*.json"))[0]
    runner = CliRunner()
    res = runner.invoke(app, ["discover", "run", str(f), "--top-k", "5", "--json"])
    assert res.exit_code == 0, res.output
    doc = json.loads(res.stdout)
    jsonschema.validate(doc, SCHEMA)
    assert doc["schema_version"] == "discovery-hypotheses/1" and len(doc["hypotheses"]) <= 5
    res = runner.invoke(app, ["discover", "structural", "--json"])
    assert res.exit_code == 0, res.output
    assert set(json.loads(res.stdout)) >= {"quality_breakpoints", "curse_count_scaler"}


def test_discover_live_snapshot_and_cli(unset_realm) -> None:
    from poe2brain.cli import app
    from poe2brain.discovery.generators.legality import Legality
    from poe2brain.discovery.snapshot import build_live_snapshot

    snap = build_live_snapshot(DB)
    schema = REPO_ROOT / "benchmarks/discovery/schemas/snapshot_schema.json"
    jsonschema.validate(snap, json.loads(schema.read_text("utf-8")))
    assert snap["universe"]["mode"] == "full_materialized"
    by_id = {e["eid"]: e for e in snap["entities"]}
    assert len(by_id) == snap["universe"]["entity_count"] >= 2000
    facts = snap["mechanics_facts"]
    assert len({f["fid"] for f in facts}) == len(facts) >= 900
    by_name = {e["name"]: e for e in by_id.values()}
    for name, joined in (
        ("Grasp of Undeath", "nearby Minion to deal"),
        ("Viper's Pledge", "on Hit equal to"),
        ("The Flame of Hope", "other Enemies that stay"),
    ):
        assert any(joined in line for line in by_name[name]["text"])
    runner = CliRunner()
    res = runner.invoke(app, ["discover", "run", "--live", "--top-k", "25", "--json"])
    assert res.exit_code == 0, res.output
    doc = json.loads(res.stdout)
    jsonschema.validate(doc, SCHEMA)
    assert doc["snapshot_id"] == snap["snapshot_id"]
    assert len(doc["hypotheses"]) == 25
    rules = Legality(snap)
    for h in doc["hypotheses"]:
        ids = (*h["core_eids"], *h["support_eids"])
        assert rules.allows(ids, cross_set="M2.cross_set_snapshot" in h["mechanism_tags"])
        assert all(doc["entity_names"][eid] == by_id[eid]["name"] for eid in ids)
    for args in ([], ["--live", "snapshot.json"]):
        result = runner.invoke(app, ["discover", "run", *args])
        assert result.exit_code == 2
        assert "exactly one" in result.output


# --- PR #31 review round 1 regressions ------------------------------------------------------


def _ctx(entities: list[dict]):
    snap = _snap(
        [
            *entities,
            *(
                {"eid": f"EZ{i}", "name": f"Z{i}", "text": [f"{i}% increased Armour"]}
                for i in range(4)
            ),
        ]
    )
    return snap, build_context(snap, build_mig(snap, use_pob2=False))


def test_sibling_subtypes_do_not_link_through_their_parent() -> None:
    _, ctx = _ctx(
        [
            {"eid": "E1", "name": "Alpha", "text": ["100% increased Ignite Magnitude"]},
            {
                "eid": "E2",
                "name": "Beta",
                "text": ["Deals 50% of Poison Magnitude as unscalable Chaos damage"],
            },
            {
                "eid": "E3",
                "name": "Gamma",
                "text": ["Deals 50% of Ignite Magnitude as unscalable Fire damage"],
            },
            {
                "eid": "E4",
                "name": "Delta",
                "text": ["10% more Magnitude of Damaging Ailments per Stage"],
            },
        ]
    )
    assert ctx.link_weight("E1", "E2") == 0
    assert ctx.link_weight("E1", "E3") > 0
    assert ctx.link_weight("E4", "E2") > 0 and ctx.link_weight("E4", "E3") > 0


def test_link_edges_are_deduplicated_across_parallel_links() -> None:
    from poe2brain.discovery.generators.base import link_edges
    from poe2brain.discovery.generators.context import Link

    _, ctx = _ctx([{"eid": "E1", "name": "Alpha", "text": ["Gain 1 Rage"]}])
    e = build_mig(_snap([{"eid": "E1", "name": "Alpha", "text": ["Gain 1 Rage"]}])).edges[0]
    ctx.links[("E1", "E2")] = [
        Link("E1", "E2", "q:a", 1.0, (e,)),
        Link("E1", "E2", "q:b", 1.0, (e,)),
    ]
    assert link_edges(ctx, "E1", "E2") == [e]


def test_restriction_pruning_also_drops_direct_resource_links() -> None:
    _, ctx = _ctx(
        [
            {"eid": "E1", "name": "Alpha", "text": ["Always Freeze enemies", "Cannot Freeze"]},
            {"eid": "E2", "name": "Beta", "text": ["Consumes Freeze on enemies Hit"]},
            {"eid": "E3", "name": "Gamma", "text": ["Always Freeze enemies"]},
        ]
    )
    assert ("E1", "E2") not in ctx.links or not ctx.links[("E1", "E2")]
    assert any(lk.kind == "direct" for lk in ctx.links[("E3", "E2")])


def test_merge_keeps_uncertainty_and_pairs_respect_zero_cap_threshold() -> None:
    doc = discover(
        _snap(
            [
                {
                    "eid": "E0",
                    "name": "Pact",
                    "text": [
                        "Maximum Ember is equal to your Maximum Mana",
                        "Insufficient Mana doesn't prevent your Spell casts",
                        "When you reach maximum Ember, take Fire Damage equal to 100% of your "
                        "maximum Life",
                    ],
                },
                {
                    "eid": "E1",
                    "name": "Shell",
                    "text": ["When Hit, gain 1 Energy for each 5 Life lost"],
                },
                *(
                    {"eid": f"EZ{i}", "name": f"Z{i}", "text": [f"{i}% increased Armour"]}
                    for i in range(4)
                ),
            ]
        ),
        use_pob2=False,
    )
    solo = next(h for h in doc["hypotheses"] if h["core_eids"] == ["E0"])
    assert "summed reductions stay below 100%" in solo.get("uncertainty", [])
    pairs = [h for h in doc["hypotheses"] if h["core_eids"] == ["E0", "E1"]]
    assert pairs and all(h["growth_class"] != "resource_free" for h in pairs)


def test_reductions_sum_every_distinct_edge_of_one_entity() -> None:
    doc = discover(
        _snap(
            [
                {
                    "eid": "E0",
                    "name": "Pact",
                    "text": [
                        "Maximum Ember is equal to your Maximum Mana",
                        "When you reach maximum Ember, take Fire Damage equal to 100% of your "
                        "maximum Life",
                    ],
                },
                {
                    "eid": "E1",
                    "name": "Ring",
                    "text": ["60% reduced maximum Mana", "40% reduced maximum Mana"],
                },
            ]
        ),
        use_pob2=False,
    )
    top = next(h for h in doc["hypotheses"] if h["core_eids"] == ["E0"])
    assert top["growth_class"] == "resource_free" and "uncertainty" not in top


def test_comma_and_postfix_conditions_and_nonlethal_drain() -> None:
    def caps(line: str) -> list:
        return [e for e in extract_line("E1", line, "stat_template") if e.type == "caps_or_clamps"]

    assert [e.condition for e in caps("If you have Rage, you cannot Ignite")] == [
        "conditional:you_have_rage_you"
    ]
    assert [e.condition for e in caps("You cannot Ignite if you have Rage")] == [
        "conditional:you_have_rage"
    ]
    _, ctx = _ctx([{"eid": "E1", "name": "Alpha", "text": ["You cannot Ignite if you have Rage"]}])
    assert "E1" not in ctx.blocked

    def dsts(line: str) -> set[str]:
        return {e.dst for e in extract_line("E1", line, "stat_template")}

    assert "ev:death" not in dsts("Removes 20% of maximum Life from a nearby Minion")
    assert "q:minion_life_loss" in dsts("Removes 20% of maximum Life from a nearby Minion")
    assert "ev:death" in dsts(
        "Supported Skills remove 100% of your maximum Life from a nearby Minion"
    )


def test_parse_coverage_is_bound_to_the_checkout_fingerprint(tmp_path: Path) -> None:
    src = _checkout(tmp_path)
    (src / "Modules" / "ModParser.lua").write_text("-- parser v1\n", encoding="utf-8")
    cov = tmp_path / "cov.json"
    run_parse_coverage(
        ["Brand new line nobody cached"],
        src_dir=src,
        out_path=cov,
        parser=lambda lines, _src: ["nil" for _ in lines],
    )
    assert (
        load_blindspots(src, coverage_path=cov).mod_status("Brand new line nobody cached") == "nil"
    )
    (src / "Modules" / "ModParser.lua").write_text("-- parser v2 (updated in place)\n", "utf-8")
    stale = load_blindspots(src, coverage_path=cov)
    assert stale.coverage == {} and stale.coverage_source is None
    assert stale.mod_status("Brand new line nobody cached") is None


def _tiny_db(path: Path) -> Path:
    import sqlite3

    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE skill_mechanics (name TEXT, skill_types_json TEXT);
        CREATE TABLE gems (name TEXT, description TEXT, quality_stats_json TEXT,
                           alt_quality_stats_json TEXT, is_live_poe2 INTEGER);
        CREATE TABLE uniques (name TEXT, implicits_json TEXT, explicits_json TEXT,
                              is_live_poe2 INTEGER);
        CREATE TABLE passive_nodes (name TEXT, stats_json TEXT);
        """
    )
    con.executemany(
        "INSERT INTO skill_mechanics VALUES (?, ?)",
        [("Chainer", '["Projectile"]'), ("Sprayer", '["Projectile"]')],
    )
    con.executemany(
        "INSERT INTO gems VALUES (?, ?, ?, ?, 1)",
        [
            ("Chainer", "Fire a bolt.", '["number_of_chains: 0.1 per 1% quality"]', "[]"),
            (
                "Sprayer",
                "Fires 5 Projectiles in a spread.",
                '["damage_+%: 1 per 1% quality"]',
                "[]",
            ),
        ],
    )
    con.commit()
    con.close()
    return path


def test_structural_scan_uses_projectile_count_only_and_keeps_spread_hits(tmp_path: Path) -> None:
    found = scan_sqlite(_tiny_db(tmp_path / "tiny.sqlite"))
    spread = {x["name"]: x for x in found["unmodeled_spread_projectiles"]}
    assert "Chainer" not in spread
    assert spread["Sprayer"]["projectiles"] == 5.0
    assert [x["name"] for x in found["quality_breakpoints"]] == ["Chainer"]


def test_structural_cli_render_ignores_localization_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import poe2brain.cli.discover_cmds as cmds

    printed: list[str] = []
    monkeypatch.setattr(cmds.console, "print", lambda *a, **_k: printed.append(str(a[0])))

    def fake_run_cli(json_output, compute, render, **_kw) -> None:
        render({**compute(), "names_locale": "ru"})

    monkeypatch.setattr(cmds, "_run_cli", fake_run_cli)
    cmds.structural_cmd(db=_tiny_db(tmp_path / "tiny.sqlite"), json_output=False)
    assert len(printed) == len(cmds.DETECTOR_KEYS)


def test_overlay_fact_reaches_fast_cli_and_search(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from poe2brain.cli._fast_wiki import _fast_wiki_mechanic
    from poe2brain.knowledge.service import KnowledgeService

    monkeypatch.setenv("POE2BRAIN_LANG", "en")
    rc = _fast_wiki_mechanic(
        ["blood_fever_percent_max_life_cb", "--json"],
        compact=False,
        full=False,
        fields_raw=[],
        json_out=None,
        max_bytes=None,
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["facts"][0]["slug"] == "blood_fever_percent_max_life_cb"
    hits = KnowledgeService().search("blood fever", limit=5)
    fact = next(r for r in hits if r.id == "blood_fever_percent_max_life_cb")
    assert fact.kind == "mechanic_fact" and "2% of its maximum Life" in fact.summary


def test_support_trigger_signal_needs_a_trigger_granting_clause() -> None:
    from poe2brain.knowledge.sleeper_scanner import _grants_trigger, _score_support

    assert _grants_trigger("Supports Curse Skills, causing them to trigger Doom Blast on death.")
    assert _grants_trigger("Supports Warcries, Triggering a Pact to inflict Corrupted Blood.")
    assert not _grants_trigger("Supports Storm Skills. Cannot Support Triggered Skills.")
    assert not _grants_trigger("Supports Attacks and Warcries you use or Trigger yourself.")
    assert not _grants_trigger("Supports Skills which Trigger other Skills.")
    score, signals = _score_support(
        "Supports Storm Skills, increasing their Limit. Cannot Support Triggered Skills.",
        lineage=True,
    )
    assert "support_trigger_enabler" not in signals and score == 5.5


# --- PR #31 review round 2 regressions ------------------------------------------------------


def test_discover_run_rejects_non_positive_top_k(bench: tuple[Path, dict]) -> None:
    from poe2brain.cli import app

    out, _ = bench
    f = sorted((out / "fixtures").glob("SNAP-*.json"))[0]
    for bad in ("0", "-3"):
        res = CliRunner().invoke(app, ["discover", "run", str(f), "--top-k", bad, "--json"])
        assert res.exit_code != 0, res.output


def test_parallel_reduction_edges_merge_their_evidence() -> None:
    doc = discover(
        _snap(
            [
                {
                    "eid": "E0",
                    "name": "Pact",
                    "text": [
                        "Maximum Ember is equal to your Maximum Mana",
                        "When you reach maximum Ember, take Fire Damage equal to 100% of your "
                        "maximum Life",
                    ],
                },
                {
                    "eid": "E1",
                    "name": "Ring",
                    "text": ["60% reduced maximum Mana", "40% reduced maximum Mana"],
                },
            ]
        ),
        use_pob2=False,
    )
    top = next(h for h in doc["hypotheses"] if h["core_eids"] == ["E0"])
    (edge,) = [e for e in top["causal_chain"] if e["src"] == "E1"]
    assert set(edge["evidence_lines"]) == {"60% reduced maximum Mana", "40% reduced maximum Mana"}


def test_engine_output_is_stable_across_hash_seeds(tmp_path: Path) -> None:
    import os
    import subprocess

    snap = _snap(
        [
            {
                "eid": "E1",
                "name": "Alpha",
                "text": ["10% more Magnitude of Damaging Ailments per Stage"],
            },
            {
                "eid": "E2",
                "name": "Beta",
                "text": [
                    "Deals 50% of Ignite Magnitude as unscalable Fire damage",
                    "Deals 50% of Poison Magnitude as unscalable Chaos damage",
                ],
            },
            *(
                {"eid": f"EZ{i}", "name": f"Z{i}", "text": [f"{i}% increased Armour"]}
                for i in range(4)
            ),
        ]
    )
    path = tmp_path / "snap.json"
    path.write_text(json.dumps(snap), encoding="utf-8")
    code = (
        "import json,sys;from poe2brain.discovery.generators import discover;"
        "print(json.dumps(discover(json.load(open(sys.argv[1])),use_pob2=False),sort_keys=True))"
    )
    outs = {
        subprocess.run(
            [sys.executable, "-c", code, str(path)],
            env={**os.environ, "PYTHONHASHSEED": seed},
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        for seed in ("1", "2", "3")
    }
    assert len(outs) == 1


def test_chance_sums_group_by_the_chance_bearing_quantity() -> None:
    from poe2brain.discovery.generators.m5_rule_override import generate as m5_generate

    def chance_cands(texts: list[list[str]]) -> list:
        _, ctx = _ctx(
            [
                {"eid": f"E{i}", "name": f"N{i}", "text": t}
                for i, t in enumerate([*texts, ["Consumes Mana to cast"]], start=1)
            ]
        )
        return [c for c in m5_generate(ctx, Signals(ctx)) if c.generator == "m5_chance_sum"]

    mixed = chance_cands(
        [["10% chance to gain Rage", "Gain 1 Mana"], ["20% chance to gain Energy", "Gain 1 Mana"]]
    )
    assert mixed == []
    same = chance_cands([["10% chance to gain Rage"], ["20% chance to gain Rage"]])
    assert same and all(set(c.support) == {"E1", "E2"} for c in same)


def test_quality_projectiles_add_to_the_base_count(tmp_path: Path) -> None:
    import sqlite3

    assert (
        unmodeled_spread_projectiles(
            ["Projectile"], ["Fires 5 Projectiles in a spread"], quality_added=2
        )["projectiles"]
        == 7.0
    )
    db = _tiny_db(tmp_path / "tiny.sqlite")
    con = sqlite3.connect(db)
    con.execute("INSERT INTO skill_mechanics VALUES ('Fanner', '[\"Projectile\"]')")
    con.execute(
        "INSERT INTO gems VALUES ('Fanner', 'Fires 5 Projectiles in a spread.', '[]', "
        "'[\"base_number_of_projectiles: 0.1 per 1% quality\"]', 1)"
    )
    con.commit()
    con.close()
    spread = {x["name"]: x for x in scan_sqlite(db)["unmodeled_spread_projectiles"]}
    assert spread["Fanner"]["projectiles"] == 7.0


def test_prefix_while_condition_keeps_restriction_conditional() -> None:
    (cap,) = [
        e
        for e in extract_line("E1", "While you have Rage you cannot Freeze", "stat_template")
        if e.type == "caps_or_clamps"
    ]
    assert cap.condition == "conditional:while_you_have_rage_you"
    _, ctx = _ctx(
        [
            {
                "eid": "E1",
                "name": "Alpha",
                "text": ["Always Freeze enemies", "While you have Rage you cannot Freeze"],
            }
        ]
    )
    assert "E1" not in ctx.blocked
    assert any(p.node == "res:freeze" for p in ctx.writes["E1"])


def test_empty_coverage_and_corrupt_cache_fall_back(tmp_path: Path) -> None:
    src = _checkout(tmp_path)
    cov = tmp_path / "cov.json"

    def never(lines: list[str], _src: Path) -> list[str]:
        raise AssertionError("parser must not run for zero lines")

    summary = run_parse_coverage([], src_dir=src, out_path=cov, parser=never)
    assert summary["lines"] == 0 and summary["counts"] == {}
    assert json.loads(cov.read_text("utf-8"))["lines"] == {}
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".cov.json.")] == []
    cov.write_text('{"lines": {"truncat', encoding="utf-8")
    assert load_parse_coverage(cov) == {}
    spots = load_blindspots(src, coverage_path=cov)
    assert spots.coverage == {} and spots.mod_status("Hits inflict Mystery for 3 seconds") == "nil"


# --- PR #31 review round 3 regressions ------------------------------------------------------


def test_parse_coverage_uses_windows_dll_host_without_luajit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess
    from types import SimpleNamespace

    import poe2brain.discovery.mig.pob2_blindspot as blindspot

    runtime = tmp_path / "PathOfBuilding-PoE2" / "runtime"
    runtime.mkdir(parents=True)
    fake_paths = SimpleNamespace(
        uses_windows_dll_host=True,
        runtime_dir=runtime,
        bin_dir=tmp_path / "bin",
        luajit_bin=tmp_path / "bin" / "luajit.exe",  # absent: DLL-only install
    )
    monkeypatch.setattr(blindspot, "get_pob2_paths", lambda: fake_paths)
    seen: dict = {}

    def fake_run(cmd: list[str], **kw: object) -> subprocess.CompletedProcess:
        seen.update(cmd=cmd, env=kw["env"], cwd=kw["cwd"])
        inp, out = Path(cmd[-2]), Path(cmd[-1])
        rows = inp.read_text("utf-8").splitlines()
        out.write_text("".join(f"nil\t{r}\n" for r in rows), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(blindspot.subprocess, "run", fake_run)
    src = _checkout(tmp_path)
    assert blindspot._luajit_parse(["Line A", "Line B"], src) == ["nil", "nil"]
    assert seen["cmd"][:4] == [
        sys.executable,
        "-m",
        "poe2brain.pob.win_luajit",
        str(blindspot.PARSE_LUA),
    ]
    assert str(fake_paths.luajit_bin) not in seen["cmd"]
    assert seen["env"]["POB2_RUNTIME_DIR"] == str(runtime)
    assert seen["env"]["LUA_CPATH"].startswith(f"{runtime}\\?.dll;")
    assert seen["cwd"] == src
    lua = blindspot.PARSE_LUA.read_text("utf-8")
    assert "arg and { arg[1], arg[2] }" in lua  # win_luajit populates `arg`, not `...`


def test_restriction_pruning_is_scoped_to_each_clause() -> None:
    _, ctx = _ctx(
        [
            {
                "eid": "E1",
                "name": "Alpha",
                "text": [
                    "Always Freeze enemies",
                    "Always Ignite enemies",
                    "Cannot Ignite; cannot Freeze if you have Rage",
                ],
            }
        ]
    )
    assert ctx.blocked["E1"] == {"ignite"}
    nodes = {p.node for p in ctx.writes["E1"]}
    assert "res:freeze" in nodes and "res:ignite" not in nodes


def test_resource_free_pair_chain_cites_zero_cap_prerequisites() -> None:
    doc = discover(
        _snap(
            [
                {
                    "eid": "E0",
                    "name": "Pact",
                    "text": [
                        "Maximum Ember is equal to your Maximum Mana",
                        "When you reach maximum Ember, take Fire Damage equal to 100% of your "
                        "maximum Life",
                    ],
                },
                {
                    "eid": "E1",
                    "name": "Shell",
                    "text": ["When Hit, gain 1 Energy for each 5 Life lost"],
                },
                {"eid": "E2", "name": "Ring", "text": ["100% reduced maximum Mana"]},
                *(
                    {"eid": f"EZ{i}", "name": f"Z{i}", "text": [f"{i}% increased Armour"]}
                    for i in range(4)
                ),
            ]
        ),
        use_pob2=False,
    )
    pair = next(h for h in doc["hypotheses"] if h["core_eids"] == ["E0", "E1"])
    assert pair["growth_class"] == "resource_free"
    cited = {ln for e in pair["causal_chain"] for ln in e["evidence_lines"]}
    assert "Maximum Ember is equal to your Maximum Mana" in cited
    assert "100% reduced maximum Mana" in cited
    assert any(e["src"] == "E2" for e in pair["causal_chain"])


def test_snapshot_quality_projectiles_match_sqlite_spread_detector() -> None:
    from poe2brain.discovery.generators.structural import quality_projectiles_added

    assert quality_projectiles_added(["base_number_of_projectiles: 0.1 per 1% quality"]) == 2
    assert quality_projectiles_added(["number_of_chains: 0.1 per 1% quality"]) == 0
    snap = _snap(
        [
            {
                "eid": "E1",
                "name": "Alpha",
                "kind": "active_skill",
                "skill_types": ["Projectile"],
                "text": ["Fire a charged bolt"],
                "alt_quality_text": ["base_number_of_projectiles: 0.1 per 1% quality"],
            },
            {
                "eid": "E2",
                "name": "Beta",
                "kind": "active_skill",
                "skill_types": ["Projectile"],
                "text": ["Fire a charged bolt"],
                "alt_quality_text": ["number_of_chains: 0.1 per 1% quality"],
            },
        ]
    )
    ctx = build_context(snap, build_mig(snap, use_pob2=False))
    sig = Signals(ctx)
    assert "spread_projectiles" in sig("E1")
    assert "spread_projectiles" not in sig("E2")
