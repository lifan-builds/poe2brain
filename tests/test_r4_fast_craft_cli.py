# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from poe2brain.cli import app
from poe2brain.cli._fast_craft import _planning_engine, try_fast_craft
from poe2brain.crafting.hypergraph import plan_craft_v2
from poe2brain.crafting.next_step import _parse_clipboard_fast, recommend_craft_next
from poe2brain.crafting.planner import CraftingPlanner
from poe2brain.crafting.pool import ModPoolEngine

HALF_CRAFTED_RING = """Item Class: Rings
Rarity: Rare
Foe Loop
Prismatic Ring
--------
Requires: Level 60
--------
Item Level: 82
--------
+10% to all Elemental Resistances (implicit)
--------
+105 to maximum Life
+42% to Fire Resistance
"""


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


def test_fast_craft_module_has_zero_heavy_top_level_imports() -> None:
    """Importing cli._fast_craft must not pull in typer, rich, pydantic, config, or crafting."""
    probe = (
        "import json, sys, poe2brain.cli._fast_craft; "
        "heavy = ["
        "'typer', 'click', 'rich', 'pydantic', 'httpx', "
        "'poe2brain.config', 'poe2brain.mcp_server', 'poe2brain.crafting.pool'"
        "]; "
        "print(json.dumps([m for m in heavy if m in sys.modules]))"
    )
    proc = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True)
    assert json.loads(proc.stdout) == []


def test_fast_sweetspot_and_clean_odds_avoid_pydantic_and_typer() -> None:
    """SQLite fast-paths for sweetspot and offline clean-base odds never import pydantic/typer."""
    for argv in (
        [
            "craft",
            "sweetspot",
            "--base",
            "Prismatic Ring",
            "--target",
            "T1 maximum Life",
            "--target",
            "T1 Fire Resistance",
            "--json",
        ],
        [
            "craft",
            "odds",
            "--base",
            "Prismatic Ring",
            "--ilvl",
            "82",
            "--target",
            "T1 maximum Life",
            "--offline-prices",
            "--json",
        ],
        [
            "craft",
            "odds",
            "--base",
            "Zealot Bow",
            "--ilvl",
            "82",
            "--target",
            "T1 Physical Damage",
            "--offline-prices",
            "--json",
        ],
    ):
        probe = (
            "import io, json, sys\n"
            "from contextlib import redirect_stdout\n"
            "from poe2brain.cli._fast_craft import try_fast_craft\n"
            "buf = io.StringIO()\n"
            f"with redirect_stdout(buf):\n    rc = try_fast_craft({argv!r})\n"
            "assert rc == 0, f'rc={rc}'\n"
            "heavy = ['typer', 'click', 'rich', 'pydantic', 'poe2brain.config', "
            "'poe2brain.crafting.pool']\n"
            "print(json.dumps({'rc': rc, 'heavy': [m for m in heavy if m in sys.modules], "
            "'data': json.loads(buf.getvalue())}))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", probe], capture_output=True, text=True, check=True
        )
        res = json.loads(proc.stdout)
        assert res["rc"] == 0
        assert res["heavy"] == []


def test_fast_plan_v2_and_next_avoid_typer_and_builds_models(tmp_path: Path) -> None:
    """Fast plan-v2 and craft next bypass typer/rich/knowledge.db and trade.stat_matcher."""
    ring_file = tmp_path / "half_ring.txt"
    ring_file.write_text(HALF_CRAFTED_RING, encoding="utf-8")

    options = [
        "--want",
        "T2 maximum Life",
        "--flex",
        "2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance",
        "--jackpot",
        "T1 Chaos Resistance:150",
        "--base-cost-exalted",
        "2",
        "--offline-prices",
        "--json",
    ]
    for argv in (
        ["craft", "next", "--file", str(ring_file), "--v2", *options],
        ["craft", "plan-v2", "--base", "Prismatic Ring", "--ilvl", "82", *options],
    ):
        probe = (
            "import io, json, sys\n"
            "from contextlib import redirect_stdout\n"
            "from poe2brain.cli._fast_craft import try_fast_craft\n"
            "buf = io.StringIO()\n"
            f"with redirect_stdout(buf):\n    rc = try_fast_craft({argv!r})\n"
            "assert rc == 0, f'rc={rc}'\n"
            "heavy = ['typer', 'click', 'rich', 'poe2brain.knowledge.db', "
            "'poe2brain.knowledge.zh_aliases', "
            "'poe2brain.trade.stat_matcher', 'poe2brain.models.builds']\n"
            "print(json.dumps({'rc': rc, 'heavy': [m for m in heavy if m in sys.modules]}))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", probe], capture_output=True, text=True, check=True
        )
        res = json.loads(proc.stdout)
        assert res["rc"] == 0
        assert res["heavy"] == []


def test_fast_planning_actions_match_full_engine() -> None:
    from poe2brain.crafting.pool import _FORWARD_KIND_ORDER, OperatorKind

    with ModPoolEngine() as full, _planning_engine() as fast:
        for kind in (*_FORWARD_KIND_ORDER, OperatorKind.ANNUL):
            expected = [
                op
                for op in full.kernel.operators_of_kind(kind)
                if not op.rule.guaranteed or op.lever.forced_mods
            ]
            assert fast.kernel.operators_of_kind(kind) == expected


def _freeze_price_snapshot_now(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin PriceSnapshot.age_hours clock so parity runs never straddle a 0.1h tick."""
    from datetime import UTC, datetime

    import poe2brain.trade.price_snapshot as ps_mod

    frozen_now = datetime.now(UTC)
    orig_age_hours = ps_mod.PriceSnapshot.age_hours
    monkeypatch.setattr(
        ps_mod.PriceSnapshot,
        "age_hours",
        lambda self, now=None: orig_age_hours(self, now=now or frozen_now),
    )


@pytest.mark.parametrize(
    "argv",
    [
        [
            "craft",
            "odds",
            "--base",
            "Prismatic Ring",
            "--ilvl",
            "82",
            "--target",
            "T1 maximum Life",
            "--offline-prices",
            "--json",
        ],
        [
            "craft",
            "odds",
            "--base",
            "Zealot Bow",
            "--ilvl",
            "82",
            "--target",
            "T1 Physical Damage",
            "--offline-prices",
            "--json",
        ],
        [
            "craft",
            "odds",
            "--base",
            "Prismatic Ring",
            "--ilvl",
            "82",
            "--target",
            "T1 maximum Life",
            "--lever",
            "Exalted Orb",
            "--offline-prices",
            "--json",
        ],
        [
            "craft",
            "odds",
            "--base",
            "Prismatic Ring",
            "--ilvl",
            "82",
            "--target",
            "T1 maximum Life",
            "--lever",
            "Exalted Orb",
            "--omen",
            "Omen of Sinistral Exaltation",
            "--offline-prices",
            "--json",
        ],
        [
            "craft",
            "sweetspot",
            "--base",
            "Prismatic Ring",
            "--target",
            "T1 maximum Life",
            "--target",
            "T1 Fire Resistance",
            "--json",
        ],
        [
            "craft",
            "sweetspot",
            "--base",
            "Prismatic Ring",
            "--target",
            "T2 maximum Life",
            "--lever",
            "Preserved Collarbone",
            "--json",
        ],
        [
            "craft",
            "plan-v2",
            "--base",
            "Prismatic Ring",
            "--ilvl",
            "82",
            "--want",
            "T1 maximum Life",
            "--want",
            "T1 Fire Resistance",
            "--base-cost-exalted",
            "2",
            "--offline-prices",
            "--json",
        ],
        [
            "craft",
            "plan-v2",
            "--base",
            "Prismatic Ring",
            "--ilvl",
            "82",
            "--want",
            "T2 maximum Life",
            "--flex",
            "2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance",
            "--jackpot",
            "T1 Chaos Resistance:150",
            "--base-cost-exalted",
            "2",
            "--offline-prices",
            "--json",
        ],
        [
            "craft",
            "plan",
            "--base",
            "Prismatic Ring",
            "--ilvl",
            "82",
            "--target",
            "T2 maximum Life",
            "--sims",
            "500",
            "--offline-prices",
            "--json",
        ],
        [
            "craft",
            "omens",
            "--offline-prices",
            "--active-only",
            "--json",
        ],
        [
            "craft",
            "profit",
            "--budget",
            "low",
            "--no-live-trade",
            "--offline-prices",
            "--sims",
            "200",
            "--json",
        ],
    ],
)
def test_fast_craft_exact_json_parity_vs_typer(
    argv: list[str],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every fast-path craft subcommand produces 100% identical JSON to Typer."""
    monkeypatch.setenv("POE2BRAIN_LANG", "en")
    _freeze_price_snapshot_now(monkeypatch)
    fast_rc, fast_out, _ = _run_fast(argv, capsys)
    assert fast_rc == 0
    typer_rc, typer_out = _invoke_typer(argv)
    assert typer_rc == 0
    assert json.loads(fast_out) == json.loads(typer_out)


def test_fast_craft_next_and_profit_full_exact_parity_vs_typer(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`craft next` (v2 & v1) and `craft profit --full` match Typer identically."""
    monkeypatch.setenv("POE2BRAIN_LANG", "en")
    _freeze_price_snapshot_now(monkeypatch)
    ring_file = tmp_path / "half_ring.txt"
    ring_file.write_text(HALF_CRAFTED_RING, encoding="utf-8")

    for argv in (
        [
            "craft",
            "next",
            "--file",
            str(ring_file),
            "--v2",
            "--want",
            "T2 maximum Life",
            "--flex",
            "2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance",
            "--jackpot",
            "T1 Chaos Resistance:150",
            "--base-cost-exalted",
            "2",
            "--offline-prices",
            "--json",
        ],
        [
            "craft",
            "profit",
            "--budget",
            "low",
            "--no-live-trade",
            "--offline-prices",
            "--sims",
            "200",
            "--full",
            "--json",
        ],
    ):
        fast_rc, fast_out, _ = _run_fast(argv, capsys)
        assert fast_rc == 0
        typer_rc, typer_out = _invoke_typer(argv)
        assert typer_rc == 0
        assert json.loads(fast_out) == json.loads(typer_out)


def test_fast_craft_output_guard_controls(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Universal --fields, --compact, --max-bytes, and --json-out flags work in try_fast_craft."""
    monkeypatch.setenv("POE2BRAIN_LANG", "en")

    # --fields + --compact
    rc, out, _ = _run_fast(
        [
            "--compact",
            "craft",
            "odds",
            "--base",
            "Prismatic Ring",
            "--ilvl",
            "82",
            "--target",
            "T1 maximum Life",
            "--offline-prices",
            "--fields",
            "base_type,hit_probability,price_source",
            "--json",
        ],
        capsys,
    )
    assert rc == 0
    assert "\n" not in out.strip()
    data = json.loads(out)
    assert set(data.keys()) == {"base_type", "hit_probability", "price_source"}
    assert data["price_source"].startswith("pinned_snapshot:")

    # --max-bytes truncation envelope
    rc2, out2, _ = _run_fast(
        [
            "craft",
            "sweetspot",
            "--base",
            "Prismatic Ring",
            "--target",
            "T1 maximum Life",
            "--max-bytes",
            "320",
            "--json",
        ],
        capsys,
    )
    assert rc2 == 0
    env = json.loads(out2)
    assert env["truncated"] is True
    assert Path(env["full_output_path"]).is_file()

    out_file = tmp_path / "odds.json"
    rc3, out3, _ = _run_fast(
        [
            "craft",
            "odds",
            "--base",
            "Prismatic Ring",
            "--ilvl",
            "82",
            "--target",
            "T1 maximum Life",
            "--offline-prices",
            "--json-out",
            str(out_file),
            "--json",
        ],
        capsys,
    )
    assert rc3 == 0
    meta = json.loads(out3)
    assert Path(meta["written_to"]).resolve() == out_file.resolve()
    assert json.loads(out_file.read_text(encoding="utf-8"))["base_type"] == "Prismatic Ring"


def test_fast_craft_structured_error_codes(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """RemovedLeverError, ValueError, and FileNotFoundError emit exact S10 error_code JSON."""
    monkeypatch.setenv("POE2BRAIN_LANG", "en")

    # RemovedLeverError -> POE2_REMOVED_LEVER
    rc, out, _ = _run_fast(
        [
            "craft",
            "odds",
            "--base",
            "Prismatic Ring",
            "--lever",
            "Orb of Alteration",
            "--target",
            "T1 maximum Life",
            "--offline-prices",
            "--json",
        ],
        capsys,
    )
    assert rc == 1
    err = json.loads(out)
    assert err["ok"] is False
    assert err["error_type"] == "RemovedLeverError"
    assert err["error_code"] == "POE2_REMOVED_LEVER"

    # Invalid base -> ValueError / POE2_INVALID_INPUT
    rc2, out2, _ = _run_fast(
        [
            "craft",
            "sweetspot",
            "--base",
            "Quantum Plasma Rifle",
            "--target",
            "T1 maximum Life",
            "--json",
        ],
        capsys,
    )
    assert rc2 == 1
    err2 = json.loads(out2)
    assert err2["ok"] is False
    assert err2["error_code"] == "POE2_INVALID_INPUT"

    # Missing file -> FileNotFoundError / POE2_FILE_NOT_FOUND
    rc3, out3, _ = _run_fast(
        [
            "craft",
            "next",
            "--file",
            "/nonexistent/poe2_item_does_not_exist.txt",
            "--target",
            "T1 maximum Life",
            "--json",
        ],
        capsys,
    )
    assert rc3 == 1
    err3 = json.loads(out3)
    assert err3["ok"] is False
    assert err3["error_code"] == "POE2_FILE_NOT_FOUND"


def test_fast_craft_returns_none_for_typer_fallbacks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unsupported flags, human mode, --help, --auto-target-slot, and zh lang return None."""
    monkeypatch.setenv("POE2BRAIN_LANG", "en")

    fallback_cases: list[list[str]] = [
        [],
        ["pob", "stats", "--json"],
        ["craft", "--help"],
        ["craft", "odds", "--help"],
        ["craft", "odds", "--base", "Prismatic Ring", "--target", "T1 maximum Life"],
        [
            "craft",
            "plan",
            "--auto-target-slot",
            "Ring 1",
            "--offline-prices",
            "--json",
        ],
        ["craft", "odds", "--base", "Prismatic Ring", "--unknown-flag", "--json"],
        ["craft", "unknown-sub", "--json"],
    ]
    for argv in fallback_cases:
        assert try_fast_craft(argv) is None, f"Expected None fallback for {argv!r}"

    monkeypatch.setenv("POE2BRAIN_LANG", "zh-CN")
    assert (
        try_fast_craft(
            [
                "craft",
                "sweetspot",
                "--base",
                "Prismatic Ring",
                "--target",
                "T1 maximum Life",
                "--json",
            ]
        )
        is None
    )


def test_r4_hypergraph_and_fast_clipboard_exact_r3_numerical_parity() -> None:
    """Verify exact bit-identical R3 S12 numbers after hypergraph & clipboard optimizations."""
    parsed = _parse_clipboard_fast(HALF_CRAFTED_RING)
    assert parsed is not None
    assert parsed.base_type == "Prismatic Ring"
    assert parsed.item_level == 82
    assert len(parsed.mods) == 3  # 1 implicit + 2 explicits

    with ModPoolEngine() as eng:
        conj = plan_craft_v2(
            eng,
            base="Prismatic Ring",
            ilvl=82,
            want_mods=["T1 maximum Life", "T1 Fire Resistance"],
            base_cost_ex=2.0,
            n_sims=3000,
            use_fallback_prices=True,
        )
        assert conj.profiles["optimal_ev"].expected_cost_ex == 388.65
        assert conj.profiles["optimal_ev"].expected_clicks == 351.54
        assert conj.profiles["safe_steady"].expected_cost_ex == 411.72
        assert conj.profiles["safe_steady"].expected_clicks == 275.64
        assert conj.profiles["low_click"].expected_cost_ex == 1235.37
        assert conj.profiles["low_click"].expected_clicks == 78.41

        flex = plan_craft_v2(
            eng,
            base="Prismatic Ring",
            ilvl=82,
            want_mods=["T2 maximum Life"],
            flex_exprs=["2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"],
            jackpot_exprs=["T1 Chaos Resistance:150"],
            base_cost_ex=2.0,
            n_sims=3000,
            use_fallback_prices=True,
        )
        opt = flex.profiles["optimal_ev"]
        assert opt.expected_cost_ex == 378.42
        assert opt.gross_expected_cost_ex == 1654.61
        assert opt.expected_jackpot_credit_ex == 1276.19
        assert opt.expected_clicks == 1405.73
        assert (opt.p50_ex, opt.p80_ex, opt.p95_ex) == (244.68, 726.75, 1406.85)
        assert flex.profiles["low_click"].expected_cost_ex == 1104.53
        assert flex.profiles["low_click"].expected_clicks == 70.86

        planner = CraftingPlanner(eng)
        nxt = recommend_craft_next(
            eng,
            planner,
            item_text=HALF_CRAFTED_RING,
            target_mods=["T2 maximum Life"],
            flex_exprs=["2:T1 Fire Resistance|T1 Cold Resistance|T1 Lightning Resistance"],
            jackpot_exprs=["T1 Chaos Resistance:150"],
            use_v2=True,
            base_cost_ex=2.0,
            offline_prices=True,
        )
        assert nxt.stop_loss_verdict == "continue"
        assert nxt.continue_ev_ex == 352.83
        assert nxt.restart_ev_ex == 378.42
        assert nxt.recommended_option is not None
        assert nxt.recommended_option.action_label == "Preserved Collarbone"


def test_sql_targes_alias_and_unavailable_explicit_tier(capsys: pytest.CaptureFixture[str]) -> None:
    rc, out, _ = _run_fast(["craft", "mods", "--base", "Targes", "--json"], capsys)
    assert rc == 0
    assert json.loads(out)["base_type"] == "Golden Targe"
    rc, out, _ = _run_fast(
        ["craft", "odds", "--base", "Gold Ring", "--target", "T1 Fire Resistance",
         "--ilvl", "70", "--lever", "Exalted Orb", "--offline-prices", "--json"],
        capsys,
    )
    assert rc != 0
    assert "higher item level" in json.loads(out)["error"]
