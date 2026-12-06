# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import math
import subprocess
import sys

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.cli._fast_craft import try_fast_craft
from poe2brain.crafting.hypergraph import plan_craft_v2
from poe2brain.crafting.planner import CraftingPlanner
from poe2brain.crafting.pool import (
    ModPoolEngine,
    compute_confidence_tries,
    list_mod_pool,
    simulate_odds_trials,
)
from poe2brain.mcp.crafting_tools import execute_craft_mods, poe2_craft_odds


def _run_fast(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> tuple[int | None, str, str]:
    rc = try_fast_craft(argv)
    captured = capsys.readouterr()
    return rc, captured.out, captured.err


def _invoke_typer(argv: list[str]) -> tuple[int, str]:
    runner = CliRunner()
    res = runner.invoke(app, argv)
    return res.exit_code, res.stdout


# ---------------------------------------------------------------------------
# W03a: Craft of Exile Interactive Mod Pool Table (`list_mod_pool` & `craft mods`)
# ---------------------------------------------------------------------------


def test_w03a_list_mod_pool_zealot_bow_and_prismatic_ring_exact_counts() -> None:
    """`list_mod_pool` exposes full grouped prefix/suffix tables matching SQLite ground truth."""
    bow = list_mod_pool("Zealot Bow", 82)
    assert bow["base_type"] == "Zealot Bow"
    assert bow["base_group_slug"] == "Bows"
    assert bow["ilvl"] == 82
    assert bow["total_prefix_weight"] == 44_755
    assert bow["total_suffix_weight"] == 52_277
    assert bow["total_weight"] == 97_032
    assert bow["prefix_family_count"] == 8
    assert bow["suffix_family_count"] == 13
    assert bow["prefix_tier_count"] == 71
    assert bow["suffix_tier_count"] == 69
    assert bow["total_tier_count"] == 140

    # Verify per-tier fields & share percentages sum to ~100%
    pref_side_sum = sum(t["side_share_pct"] for f in bow["prefixes"] for t in f["tiers"])
    suff_side_sum = sum(t["side_share_pct"] for f in bow["suffixes"] for t in f["tiers"])
    pool_sum = sum(
        t["pool_share_pct"]
        for f in (*bow["prefixes"], *bow["suffixes"])
        for t in f["tiers"]
    )
    assert pref_side_sum == pytest.approx(100.0, abs=0.05)
    assert suff_side_sum == pytest.approx(100.0, abs=0.05)
    assert pool_sum == pytest.approx(100.0, abs=0.05)

    sample_tier = bow["prefixes"][0]["tiers"][0]
    for field in (
        "display_tier",
        "mod_name",
        "stat_text",
        "min_ilvl",
        "weight",
        "side_share_pct",
        "pool_share_pct",
        "tags",
    ):
        assert field in sample_tier

    ring = list_mod_pool("Prismatic Ring", 82)
    assert ring["base_type"] == "Prismatic Ring"
    assert ring["base_group_slug"] == "Rings"
    assert ring["total_prefix_weight"] == 69_500
    assert ring["total_suffix_weight"] == 87_105
    assert ring["total_weight"] == 156_605
    assert ring["prefix_family_count"] == 13
    assert ring["suffix_family_count"] == 18
    assert ring["prefix_tier_count"] == 100
    assert ring["suffix_tier_count"] == 103
    assert ring["total_tier_count"] == 203


def test_w03a_list_mod_pool_filters_preserve_true_pool_totals() -> None:
    """`side`, `tag`, and `min_tier` filter rows while keeping exact base pool share weights."""
    ring_chaos = list_mod_pool("Prismatic Ring", 82, side="suffix", tag="chaos")
    assert ring_chaos["prefixes"] == []
    assert ring_chaos["total_prefix_weight"] == 69_500
    assert ring_chaos["total_suffix_weight"] == 87_105
    assert ring_chaos["total_weight"] == 156_605
    assert ring_chaos["suffix_family_count"] >= 1
    for fam in ring_chaos["suffixes"]:
        for tier in fam["tiers"]:
            assert "chaos" in [t.lower() for t in tier["tags"]]

    # Verify T1 Chaos Resistance exact share on Rings ilvl 82 (w=250)
    chaos_res_fam = next(
        f for f in ring_chaos["suffixes"] if f["family_id"] == "ChaosResistance"
    )
    t1_chaos = next(t for t in chaos_res_fam["tiers"] if t["display_tier"] == 1)
    assert t1_chaos["weight"] == 250
    assert t1_chaos["side_share_pct"] == pytest.approx((250 / 87_105) * 100.0, abs=1e-4)
    assert t1_chaos["pool_share_pct"] == pytest.approx((250 / 156_605) * 100.0, abs=1e-4)

    bow_t2 = list_mod_pool("Zealot Bow", 82, min_tier=2)
    assert bow_t2["total_weight"] == 97_032
    for fam in (*bow_t2["prefixes"], *bow_t2["suffixes"]):
        assert all(t["display_tier"] <= 2 for t in fam["tiers"])

    # MCP helper parity
    assert execute_craft_mods(base="Prismatic Ring", ilvl=82, side="suffix", tag="chaos") == (
        ring_chaos
    )


def test_w03a_fast_craft_mods_zero_pydantic_and_exact_typer_parity(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`poe2 craft mods --json` runs in pure-stdlib fast path with 100% Typer JSON parity."""
    monkeypatch.setenv("POE2BRAIN_LANG", "en")
    for argv in (
        ["craft", "mods", "--base", "Zealot Bow", "--ilvl", "82", "--json"],
        [
            "craft",
            "mods",
            "--base",
            "Prismatic Ring",
            "--ilvl",
            "82",
            "--side",
            "suffix",
            "--tag",
            "chaos",
            "--json",
        ],
        [
            "craft",
            "mods",
            "--base",
            "Zealot Bow",
            "--ilvl",
            "82",
            "--side",
            "prefix",
            "--min-tier",
            "2",
            "--json",
        ],
    ):
        fast_rc, fast_out, _ = _run_fast(argv, capsys)
        assert fast_rc == 0
        typer_rc, typer_out = _invoke_typer(argv)
        assert typer_rc == 0
        assert json.loads(fast_out) == json.loads(typer_out)

    # Zero Pydantic/Typer/pool imports in subprocess
    argv_probe = ["craft", "mods", "--base", "Zealot Bow", "--ilvl", "82", "--json"]
    probe = (
        "import io, json, sys\n"
        "from contextlib import redirect_stdout\n"
        "from poe2brain.cli._fast_craft import try_fast_craft\n"
        "buf = io.StringIO()\n"
        f"with redirect_stdout(buf):\n    rc = try_fast_craft({argv_probe!r})\n"
        "assert rc == 0\n"
        "heavy = ['typer', 'click', 'rich', 'pydantic', 'poe2brain.config', "
        "'poe2brain.crafting.pool']\n"
        "print(json.dumps({'heavy': [m for m in heavy if m in sys.modules], "
        "'tiers': json.loads(buf.getvalue())['total_tier_count']}))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True
    )
    res = json.loads(proc.stdout)
    assert res["heavy"] == []
    assert res["tiers"] == 140


# ---------------------------------------------------------------------------
# W03b: Mod-Blocking Math (`--block` on `craft odds`, `craft plan`, `plan-v2`)
# ---------------------------------------------------------------------------


def test_w03b_mod_blocking_math_exact_weights_and_gain_pct(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`craft odds --block` excludes exact blocked family weights and reports lift."""
    monkeypatch.setenv("POE2BRAIN_LANG", "en")
    argv = [
        "craft",
        "odds",
        "--base",
        "Prismatic Ring",
        "--ilvl",
        "82",
        "--lever",
        "Exalted Orb",
        "--target",
        "T1 Chaos Resistance",
        "--block",
        "maximum Life",
        "--block",
        "Fire Resistance",
        "--block",
        "Cold Resistance",
        "--offline-prices",
        "--json",
    ]
    fast_rc, fast_out, _ = _run_fast(argv, capsys)
    assert fast_rc == 0
    typer_rc, typer_out = _invoke_typer(argv)
    assert typer_rc == 0
    data = json.loads(fast_out)
    assert data == json.loads(typer_out)

    assert data["blocked_groups"] == ["IncreasedLife", "FireResistance", "ColdResistance"]
    assert data["blocked_weight"] == 24_000
    assert data["eligible_pool_weight"] == 132_605
    assert data["target_weight"] == 250
    assert data["unblocked_hit_probability"] == pytest.approx(250 / 156_605, abs=1e-6)
    assert data["blocked_hit_probability"] == pytest.approx(250 / 132_605, abs=1e-6)
    assert data["hit_probability"] == data["blocked_hit_probability"]
    assert data["probability_gain_pct"] == pytest.approx(18.11, abs=0.05)

    # Suffix-only Omen only removes blocked suffixes (Fire + Cold = 16,000, not Life)
    omen_argv = [*argv, "--omen", "Omen of Dextral Exaltation"]
    f_rc2, f_out2, _ = _run_fast(omen_argv, capsys)
    assert f_rc2 == 0
    t_rc2, t_out2 = _invoke_typer(omen_argv)
    assert t_rc2 == 0
    d2 = json.loads(f_out2)
    assert d2 == json.loads(t_out2)
    assert d2["blocked_weight"] == 16_000
    assert d2["eligible_pool_weight"] == 71_105
    assert d2["blocked_hit_probability"] == pytest.approx(250 / 71_105, abs=1e-6)
    assert d2["probability_gain_pct"] == pytest.approx(22.5, abs=0.05)


def test_w03b_mod_blocking_in_craft_plan_and_plan_v2() -> None:
    """`--block` reduces expected cost in both `plan_craft` (v1) and `plan_craft_v2` (v2)."""
    with ModPoolEngine() as eng:
        planner = CraftingPlanner(eng)
        base_v1 = planner.plan_craft(
            "Prismatic Ring",
            ilvl=82,
            target_mods=["T1 Chaos Resistance"],
            n_sims=400,
            use_fallback_prices=True,
        )
        blocked_v1 = planner.plan_craft(
            "Prismatic Ring",
            ilvl=82,
            target_mods=["T1 Chaos Resistance"],
            blocked_mods=["IncreasedMana", "Fire Resistance", "Cold Resistance"],
            n_sims=400,
            use_fallback_prices=True,
        )
        assert blocked_v1.blocked_groups == [
            "IncreasedMana",
            "FireResistance",
            "ColdResistance",
        ]
        assert blocked_v1.blocked_weight == 28_000
        assert blocked_v1.expected_cost_exalted < base_v1.expected_cost_exalted

        base_v2 = plan_craft_v2(
            eng,
            base="Prismatic Ring",
            ilvl=82,
            want_mods=["T1 Chaos Resistance"],
            n_sims=400,
            use_fallback_prices=True,
        )
        blocked_v2 = plan_craft_v2(
            eng,
            base="Prismatic Ring",
            ilvl=82,
            want_mods=["T1 Chaos Resistance"],
            blocked_mods=["IncreasedMana", "Fire Resistance", "Cold Resistance"],
            n_sims=400,
            use_fallback_prices=True,
        )
        assert blocked_v2.blocked_groups == [
            "IncreasedMana",
            "FireResistance",
            "ColdResistance",
        ]
        assert blocked_v2.blocked_weight == 28_000
        assert blocked_v2.expected_cost_exalted < base_v2.expected_cost_exalted

        # Blocking own target raises clear ValueError
        with pytest.raises(ValueError, match="Cannot block"):
            plan_craft_v2(
                eng,
                base="Prismatic Ring",
                ilvl=82,
                want_mods=["T1 Chaos Resistance"],
                blocked_mods=["Chaos Resistance"],
                n_sims=200,
            )


# ---------------------------------------------------------------------------
# W03c: 63/80/90% Confidence Tries, 50/50 Side Split & Monte Carlo Emulator
# ---------------------------------------------------------------------------


def test_w03c_confidence_interval_tries_exact_coe_formulas() -> None:
    """Confidence tries follow exact Craft-of-Exile formulas across edge & normal cases."""
    p = 250 / 156_605
    step_cost = 1.0
    ci = compute_confidence_tries(p, step_cost)
    assert ci["tries_mean"] == pytest.approx(round(1.0 / p, 3))
    assert ci["tries_63"] == math.ceil(math.log(1.0 - 0.63212) / math.log1p(-p))
    assert ci["tries_80"] == math.ceil(math.log(0.20) / math.log1p(-p))
    assert ci["tries_90"] == math.ceil(math.log(0.10) / math.log1p(-p))
    assert ci["tries_63"] < ci["tries_80"] < ci["tries_90"]
    assert ci["cost_63_ex"] == round(step_cost * ci["tries_63"], 3)
    assert ci["cost_80_ex"] == round(step_cost * ci["tries_80"], 3)
    assert ci["cost_90_ex"] == round(step_cost * ci["tries_90"], 3)

    # Boundary p=1.0 and p=0.0
    ci_one = compute_confidence_tries(1.0, 5.0)
    assert (ci_one["tries_mean"], ci_one["tries_63"], ci_one["tries_80"], ci_one["tries_90"]) == (
        1.0,
        1,
        1,
        1,
    )
    assert ci_one["cost_90_ex"] == 5.0

    ci_zero = compute_confidence_tries(0.0, 5.0)
    assert all(v is None for v in ci_zero.values())


def test_w03c_side_split_50_50_weighting_and_block_interaction(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`--side-split` applies exact 50/50 prefix-vs-suffix selection (0.001435 vs 0.001596)."""
    monkeypatch.setenv("POE2BRAIN_LANG", "en")

    # Clean Ring Exalt for T1 Chaos Resistance (suffix, w=250; pw=69500, sw=87105)
    argv_split = [
        "craft",
        "odds",
        "--base",
        "Prismatic Ring",
        "--ilvl",
        "82",
        "--lever",
        "Exalted Orb",
        "--target",
        "T1 Chaos Resistance",
        "--side-split",
        "--offline-prices",
        "--json",
    ]
    f_rc, f_out, _ = _run_fast(argv_split, capsys)
    assert f_rc == 0
    t_rc, t_out = _invoke_typer(argv_split)
    assert t_rc == 0
    data = json.loads(f_out)
    assert data == json.loads(t_out)

    assert data["side_split"] is True
    expected_split_p = 0.5 * (250 / 87_105)
    assert data["hit_probability"] == pytest.approx(expected_split_p, abs=1e-6)
    assert data["tries_63"] == math.ceil(math.log(1.0 - 0.63212) / math.log1p(-expected_split_p))
    assert data["tries_80"] == math.ceil(math.log(0.20) / math.log1p(-expected_split_p))
    assert data["tries_90"] == math.ceil(math.log(0.10) / math.log1p(-expected_split_p))

    # Under 50/50 side-split, blocking a PREFIX does NOT change suffix odds
    argv_pref_block = [*argv_split, "--block", "maximum Life"]
    _, pref_out, _ = _run_fast(argv_pref_block, capsys)
    d_pref = json.loads(pref_out)
    assert d_pref["blocked_hit_probability"] == d_pref["unblocked_hit_probability"]
    assert d_pref["probability_gain_pct"] == 0.0

    # Blocking SUFFIXES directly lifts 50/50 suffix odds (+22.50%)
    argv_suff_block = [*argv_split, "--block", "Fire Resistance", "--block", "Cold Resistance"]
    _, suff_out, _ = _run_fast(argv_suff_block, capsys)
    d_suff = json.loads(suff_out)
    assert d_suff["blocked_hit_probability"] == pytest.approx(0.5 * (250 / 71_105), abs=1e-6)
    assert d_suff["probability_gain_pct"] == pytest.approx(22.5, abs=0.05)


def test_w03c_monte_carlo_emulator_deterministic_and_accurate(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`--simulate 2000` is deterministic, matches analytical CI tries, and fast-path exact."""
    monkeypatch.setenv("POE2BRAIN_LANG", "en")

    # Direct unit determinism check
    s1 = simulate_odds_trials(0.05, 2.5, 2000, seed=42)
    s2 = simulate_odds_trials(0.05, 2.5, 2000, seed=42)
    assert s1 == s2
    assert s1["sim_trials"] == 2000
    assert s1["sim_p50_tries"] <= s1["sim_p80_tries"] <= s1["sim_p90_tries"]
    assert abs(s1["sim_mean_tries"] - 20.0) / 20.0 < 0.08
    assert s1["sim_p80_cost_ex"] == round(2.5 * s1["sim_p80_tries"], 3)

    # Full CLI fast-path vs Typer parity with --block + --side-split + --simulate 2000
    argv = [
        "craft",
        "odds",
        "--base",
        "Prismatic Ring",
        "--ilvl",
        "82",
        "--lever",
        "Exalted Orb",
        "--target",
        "T1 Chaos Resistance",
        "--block",
        "Fire Resistance",
        "--block",
        "Cold Resistance",
        "--side-split",
        "--simulate",
        "2000",
        "--offline-prices",
        "--json",
    ]
    f_rc, f_out, _ = _run_fast(argv, capsys)
    assert f_rc == 0
    t_rc, t_out = _invoke_typer(argv)
    assert t_rc == 0
    data = json.loads(f_out)
    assert data == json.loads(t_out)

    assert data["sim_trials"] == 2000
    assert data["sim_p50_tries"] <= data["sim_p80_tries"] <= data["sim_p90_tries"]
    assert abs(data["sim_mean_tries"] - data["tries_mean"]) / data["tries_mean"] < 0.08
    assert abs(data["sim_p80_tries"] - data["tries_80"]) / data["tries_80"] < 0.08
    assert abs(data["sim_p90_tries"] - data["tries_90"]) / data["tries_90"] < 0.08
    assert data["sim_mean_cost_ex"] > 0
    assert data["sim_p80_cost_ex"] > 0

    # MCP tool parity with new options
    mcp_res = poe2_craft_odds(
        base="Prismatic Ring",
        ilvl=82,
        lever="Exalted Orb",
        target="T1 Chaos Resistance",
        block=["Fire Resistance", "Cold Resistance"],
        side_split=True,
        simulate=2000,
        offline_prices=True,
    )
    assert mcp_res["hit_probability"] == data["hit_probability"]
    assert mcp_res["blocked_groups"] == data["blocked_groups"]
    assert mcp_res["tries_90"] == data["tries_90"]
    assert mcp_res["sim_p80_tries"] == data["sim_p80_tries"]


def test_w03_offline_prices_strict_isolation(monkeypatch: pytest.MonkeyPatch) -> None:
    """`--offline-prices` with `--block`, `--side-split`, and `--simulate` never touches network."""

    def _forbid(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Unexpected live network call under --offline-prices!")

    monkeypatch.setattr(
        "poe2brain.trade.economy.EconomyService.get_bulk_crafting_prices", _forbid
    )
    monkeypatch.setattr("poe2brain.trade.economy.EconomyService.get_reference_rates", _forbid)

    rc, out = _invoke_typer(
        [
            "craft",
            "odds",
            "--base",
            "Zealot Bow",
            "--ilvl",
            "82",
            "--lever",
            "Exalted Orb",
            "--target",
            "T1 Physical Damage",
            "--block",
            "Lightning Damage",
            "--side-split",
            "--simulate",
            "500",
            "--offline-prices",
            "--json",
        ]
    )
    assert rc == 0, out
    d = json.loads(out)
    assert d["price_source"] == "fallback_reference"
    assert d["blocked_weight"] > 0
    assert d["sim_trials"] == 500
