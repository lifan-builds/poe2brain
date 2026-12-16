# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

import typer

from poe2brain.cli.common import JsonOpt, _run_cli, console

DETECTOR_KEYS = (
    "quality_breakpoints",
    "percent_max_life_debuff",
    "curse_count_scaler",
    "unmodeled_spread_projectiles",
)

discover_app = typer.Typer(
    help="Phase 2 mechanic discovery: MIG + M1-M5 generators, structural detectors, PoB2 gaps.",
    no_args_is_help=True,
)


@discover_app.command("run")
def run_cmd(
    snapshot: Annotated[Path | None, typer.Argument(help="discovery-snapshot/1 JSON file.")] = None,
    live: Annotated[bool, typer.Option("--live", help="Scan the installed game database.")] = False,
    top_k: Annotated[
        int | None, typer.Option("--top-k", min=1, help="Hypotheses to return.")
    ] = None,
    no_pob2: Annotated[
        bool, typer.Option("--no-pob2", help="Skip local PoB2 weapon restrictions and blind spots.")
    ] = False,
    json_output: JsonOpt = False,
) -> None:
    """Rank mechanic hypotheses from a snapshot file or the local database (--live)."""
    if live == (snapshot is not None):
        raise typer.BadParameter("Provide exactly one snapshot file or --live.")
    names: dict[str, str] = {}

    def _compute() -> dict[str, Any]:
        from poe2brain.discovery.generators import discover

        if snapshot is None:
            from poe2brain.config import get_gamedata_db_path
            from poe2brain.discovery.snapshot import build_live_snapshot

            snap = build_live_snapshot(get_gamedata_db_path(), use_pob2=not no_pob2)
        else:
            snap = json.loads(snapshot.read_text(encoding="utf-8"))
        names.update((e["eid"], e["name"]) for e in snap["entities"])
        doc = discover(snap, top_k=top_k, use_pob2=not no_pob2)
        if live:
            doc["entity_names"] = {
                eid: names[eid]
                for h in doc["hypotheses"]
                for eid in (*h["core_eids"], *h["support_eids"])
            }
        return doc

    def _render(doc: dict[str, Any]) -> None:
        for h in doc["hypotheses"]:
            core = " + ".join(names.get(e, e) for e in h["core_eids"])
            console.print(
                f"{h['rank']:>2}. {core}  [{', '.join(h['mechanism_tags'])}] "
                f"{h['growth_class']} score={h['score']}",
                markup=False,
            )

    _run_cli(json_output, _compute, _render, prompt_realm=False, include_runtime_notices=False)


@discover_app.command("structural")
def structural_cmd(
    db: Annotated[Path | None, typer.Option("--db", help="poe2.sqlite path.")] = None,
    json_output: JsonOpt = False,
) -> None:
    """Quality breakpoints, percent-max-life debuffs, per-curse scalers, spread projectiles."""

    def _compute() -> dict[str, Any]:
        from poe2brain.config import get_gamedata_db_path
        from poe2brain.discovery.generators.structural import scan_sqlite

        return scan_sqlite(db or get_gamedata_db_path())

    def _render(data: dict[str, Any]) -> None:
        for key in DETECTOR_KEYS:
            rows = data.get(key, [])
            console.print(
                f"[bold]{key}[/bold] ({len(rows)}): " + ", ".join(r["name"] for r in rows)
            )

    _run_cli(json_output, _compute, _render, prompt_realm=False)


@discover_app.command("parse-coverage")
def parse_coverage_cmd(
    db: Annotated[Path | None, typer.Option("--db", help="poe2.sqlite path.")] = None,
    out: Annotated[
        Path | None, typer.Option("--out", help="Cache file (default in POE2BRAIN_CACHE_DIR).")
    ] = None,
    json_output: JsonOpt = False,
) -> None:
    """Run PoB2 modLib.parseMod over SQLite unique/passive text and cache NIL/PARTIAL lines."""

    def _compute() -> dict[str, Any]:
        from poe2brain.config import get_gamedata_db_path
        from poe2brain.discovery.mig.pob2_blindspot import run_parse_coverage, sqlite_mod_lines

        return run_parse_coverage(sqlite_mod_lines(db or get_gamedata_db_path()), out_path=out)

    def _render(data: dict[str, Any]) -> None:
        console.print(json.dumps(data, indent=1))

    _run_cli(json_output, _compute, _render, prompt_realm=False)


@discover_app.command("bench")
def bench_cmd(
    out: Annotated[Path, typer.Option("--out", help="Output directory for fixtures/hypotheses.")],
    json_output: JsonOpt = False,
) -> None:
    """Score the engine on the sealed blind benchmark (source checkout only)."""

    def _compute() -> dict[str, Any]:
        from poe2brain.config import REPO_ROOT

        if not (REPO_ROOT / "benchmarks" / "discovery" / "runners.py").is_file():
            raise typer.BadParameter("benchmarks/discovery is only available in a source checkout")
        import sys

        sys.path.insert(0, str(REPO_ROOT))
        from benchmarks.discovery.runners import benchmark_report

        return benchmark_report(out)

    def _render(data: dict[str, Any]) -> None:
        console.print(json.dumps({k: v for k, v in data.items() if k != "rows"}, indent=1))

    _run_cli(json_output, _compute, _render, prompt_realm=False)
