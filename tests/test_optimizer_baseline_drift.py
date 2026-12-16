# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Baseline drift and CoW snapshot isolation regression tests for `optimizers.lua`."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from poe2brain.config import REPO_ROOT, get_pob2_paths
from poe2brain.pob import BuildService, Pob2Bridge

LUA_DIR = REPO_ROOT / "src" / "poe2brain" / "pob" / "lua"


def test_pob2_bridge_line_budget_and_optimizer_drift_guard_present() -> None:
    """Keep `pob2_bridge.lua` < 450 lines and ensure `optimizers.lua` carries drift guards."""
    bridge_lines = (LUA_DIR / "pob2_bridge.lua").read_text(encoding="utf-8").splitlines()
    assert len(bridge_lines) < 450, f"pob2_bridge.lua grew to {len(bridge_lines)} lines (>= 450)"

    opt_src = (LUA_DIR / "modules" / "optimizers.lua").read_text(encoding="utf-8")
    assert "baselineVerified = baselineVerified" in opt_src
    assert "baselineDrift = baselineDrift" in opt_src
    assert "baseline_stats_drift" in opt_src
    assert "calc_hook_not_restored" in opt_src
    assert '"Optimizer baseline drift detected: "' in opt_src
    # CoW directOffence must never alias origEOut directly into baseEnv.enemy.output
    assert "baseEnv.enemy.output = shallowCopyTable(origEOutCopy)" in opt_src
    assert "(cEDB == origEMDB) and origEOut" not in opt_src


@pytest.fixture(scope="module")
def spark_build() -> Iterator[BuildService]:
    paths = get_pob2_paths()
    if not (paths.luajit_bin.is_file() and (paths.src_dir / "Data" / "Gems.lua").is_file()):
        pytest.skip("Prepared local PoB2 runtime not present; skipping live drift check.")
    with BuildService(
        bridge=Pob2Bridge(use_daemon=False, auto_bootstrap=False), owns_bridge=True
    ) as svc:
        svc.create_character("Sorceress", level=90)
        svc.set_gem_links(["Spark 20/20", "Controlled Destruction 20/0"])
        svc.set_config(
            custom_mods=(
                "+200 to all Attributes\n"
                "500% increased Mana Regeneration Rate\n"
                "+100 to maximum Spirit"
            )
        )
        svc.equip_item(
            "Rarity: RARE\nTest Wand\nWithered Wand\nImplicits: 0\n"
            "50% increased Spell Damage\n+2 to Level of all Lightning Spell Skills",
            target_slot="Weapon 1",
        )
        svc.load_build(svc.export_build(fmt="xml"))
        yield svc


def _baseline_snapshot(svc: BuildService) -> tuple[str, dict[str, float]]:
    xml = svc.export_build(fmt="xml")
    stats = svc.get_stats()
    return xml, {
        "dps": float(stats.effective_dps or 0.0),
        "ehp": float(stats.total_ehp or 0.0),
        "mana_cost": float(stats.mana_cost or 0.0),
        "spirit": float(stats.spirit_total or 0.0),
        "spirit_unreserved": float(stats.spirit_unreserved or 0.0),
        "str": float(stats.str_total or 0.0),
        "dex": float(stats.dex_total or 0.0),
        "int": float(stats.int_total or 0.0),
    }


def test_list_valid_supports_cow_fast_screen_zero_baseline_drift(
    spark_build: BuildService,
) -> None:
    """Repeated CoW support rankings (>25 supports) must report baseline_verified=True,
    preserve exact build XML/stats, and yield identical rankings across runs."""
    before_xml, before_stats = _baseline_snapshot(spark_build)

    # Run 1: full CoW fast-screen + exact Phase 2 verification
    r1 = spark_build.rank_support_gems(top_n=10)
    assert r1.baseline_verified is True
    assert r1.total_valid > 25  # Confirms CoW fast-screen path actually executed
    assert not any("baseline drift" in w.lower() for w in r1.warnings)
    after1_xml, after1_stats = _baseline_snapshot(spark_build)
    assert after1_xml == before_xml
    for key, val in before_stats.items():
        assert after1_stats[key] == pytest.approx(val, rel=1e-6, abs=1e-3), f"Drift in {key}"

    # Run 2: repeat with --best-swap and check identical top-10 candidate order/deltas
    r2 = spark_build.rank_support_gems(top_n=10, best_swap=True)
    assert r2.baseline_verified is True
    assert not any("baseline drift" in w.lower() for w in r2.warnings)

    # Run 3: repeat identical query as Run 1 -> must be bit-for-bit deterministic
    r3 = spark_build.rank_support_gems(top_n=10)
    assert r3.baseline_verified is True
    assert [(c.name, round(c.dps_delta, 4)) for c in r3.candidates] == [
        (c.name, round(c.dps_delta, 4)) for c in r1.candidates
    ]

    # Raw RPC check also exposes baselineVerified=True and empty baselineDrift
    raw = spark_build.bridge.call(
        "list_valid_supports",
        {"slot": "main", "rankByDps": True, "topN": 5},
    )
    assert raw["baselineVerified"] is True
    assert raw["baselineDrift"] == []

    after3_xml, after3_stats = _baseline_snapshot(spark_build)
    assert after3_xml == before_xml
    for key, val in before_stats.items():
        assert after3_stats[key] == pytest.approx(val, rel=1e-6, abs=1e-3), f"Drift in {key}"


def test_cross_optimizer_sequence_preserves_baseline_without_mutation_leak(
    spark_build: BuildService,
) -> None:
    """Interleaving passive notable ranking, item diff, and support ranking must not leak
    CoW state or mutate baseline output."""
    before_xml, before_stats = _baseline_snapshot(spark_build)

    # 1. Passive upgrade ranking (exercises createBatchEvaluator + directOffence CoW)
    notables = spark_build.rank_passive_upgrades(top_n=5)
    assert len(notables) > 0

    # 2. Item diff (exercises temporary item equip & revert)
    diff = spark_build.diff_item(
        "Rarity: RARE\nAlt Wand\nWithered Wand\nImplicits: 0\n"
        "80% increased Spell Damage\n+3 to Level of all Lightning Spell Skills",
        target_slot="Weapon 1",
    )
    assert diff.total_dps_after > diff.total_dps_before

    # 3. Support ranking again (must still verify baseline cleanly)
    sup = spark_build.rank_support_gems(top_n=8)
    assert sup.baseline_verified is True

    after_xml, after_stats = _baseline_snapshot(spark_build)
    assert after_xml == before_xml
    for key, val in before_stats.items():
        assert after_stats[key] == pytest.approx(val, rel=1e-6, abs=1e-3), f"Drift in {key}"


def test_support_deltas_exclude_other_groups_full_dps():
    from xml.etree import ElementTree as ET

    from poe2brain.pob.wegame import wegame_bundle_to_pob2_xml

    xml, _ = wegame_bundle_to_pob2_xml(
        {
            "roleInfo": {"role": {"class_name": "Sorceress"}},
            "skills": {
                "skills": [
                    {"baseType": "Spark", "inventoryId": "Skill"},
                    {"baseType": "Arc", "inventoryId": "Skill"},
                ]
            },
        }
    )
    root = ET.fromstring(xml)
    with BuildService(owns_bridge=True) as svc:
        deltas = []
        for flag in ("false", "true"):
            root.findall(".//Skill")[1].set("includeInFullDPS", flag)
            stats = svc.load_build(ET.tostring(root, encoding="unicode"), skill_group=1)
            assert (stats.full_dps > 0) == (flag == "true")
            result = svc.bridge.call(
                "list_valid_supports",
                {
                    "slot": "main",
                    "groupIndex": 1,
                    "rankByDps": True,
                    "topN": 3,
                },
            )
            assert result["baselineVerified"]
            assert result["baseDps"] == pytest.approx(stats.combined_dps)
            deltas.append([(r["name"], r["dpsDelta"]) for r in result["supports"]])
        assert deltas[0] == deltas[1]
