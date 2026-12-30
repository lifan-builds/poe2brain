# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Unified architecture, cold-import, AST acyclicity, and facade contract tests."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

from poe2brain.config import REPO_ROOT

SRC_DIR = REPO_ROOT / "src" / "poe2brain"
SCRIPTS_DIR = REPO_ROOT / "scripts"

_COLD_IMPORT_LEAF_FIRST = (
    "poe2brain.filters.sections",
    "poe2brain.filters.coop",
    "poe2brain.filters.build_profile",
    "poe2brain.filters.theme_presets",
    "poe2brain.filters.themes",
    "poe2brain.filters.generator",
    "poe2brain.filters",
    # Knowledge & i18n
    "poe2brain.knowledge.mechanics",
    "poe2brain.knowledge.support_matcher",
    "poe2brain.knowledge.inspectors",
    "poe2brain.knowledge.service",
    "poe2brain.knowledge.meta_catalog",
    "poe2brain.knowledge.meta",
    "poe2brain.knowledge.regex.presets",
    "poe2brain.knowledge.regex.syntax",
    "poe2brain.knowledge.regex.catalog",
    "poe2brain.knowledge.regex.waystone_hazards",
    "poe2brain.knowledge.regex.builder",
    "poe2brain.knowledge.regex",
    "poe2brain.knowledge.tablet.models",
    "poe2brain.knowledge.tablet.data",
    "poe2brain.knowledge.tablet.blueprints",
    "poe2brain.knowledge.tablet.catalog",
    "poe2brain.knowledge.tablet.inspect",
    "poe2brain.knowledge.tablet.regex",
    "poe2brain.knowledge.tablet.planner",
    "poe2brain.knowledge.tablet",
    "poe2brain.knowledge",
    "poe2brain.i18n",
    "poe2brain.ninja.fetchers",
    "poe2brain.ninja.scoring",
    "poe2brain.ninja.service",
    "poe2brain.ninja",
    # Discovery engine (Layer 1 MIG)
    "poe2brain.discovery.mig.graph",
    "poe2brain.discovery.mig.extract_text",
    "poe2brain.discovery.mig.extract_statid",
    "poe2brain.discovery.mig.extract_types",
    "poe2brain.discovery.mig.extract_glossary",
    "poe2brain.discovery.mig.pob2_blindspot",
    "poe2brain.discovery.mig.build",
    "poe2brain.discovery.mig",
    "poe2brain.discovery.generators.context",
    "poe2brain.discovery.generators.structural",
    "poe2brain.discovery.generators.signals",
    "poe2brain.discovery.generators.base",
    "poe2brain.discovery.generators.engine",
    "poe2brain.discovery.generators",
    "poe2brain.discovery",
    # Market economy & arbitrage
    "poe2brain.trade.arbitrage_orderbook",
    "poe2brain.trade.arbitrage_recipes",
    "poe2brain.trade.arbitrage",
    "poe2brain.trade.economy_sources",
    "poe2brain.trade.economy_bosses",
    "poe2brain.trade.economy",
    "poe2brain.trade.upgrade_ev",
    "poe2brain.trade",
    # Setup / MCP / CLI
    "poe2brain.setup.pob4agents",
    "poe2brain.setup",
    "poe2brain.mcp",
    "poe2brain.cli",
)

_COLD_IMPORT_REVERSE = (
    "poe2brain.cli",
    "poe2brain.mcp",
    "poe2brain.knowledge.tablet",
    "poe2brain.trade.economy",
    "poe2brain.trade.arbitrage",
    "poe2brain.ninja",
    "poe2brain.filters",
    "poe2brain.discovery.mig",
    "poe2brain.discovery.generators",
)


def _imported_module_names(py_file: Path) -> set[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported.add(node.module)
            if node.level > 0:
                imported.add(f".{node.module or ''}")
                for alias in node.names:
                    imported.add(f".{alias.name}")
    return imported


def test_cold_imports_batched_no_circular_dependencies() -> None:
    """Verify cold imports in leaf-first and reverse orders in 2 batched subprocesses."""
    leaf_script = (
        "import importlib, sys\n"
        f"for mod in {_COLD_IMPORT_LEAF_FIRST!r}:\n"
        "    importlib.import_module(mod)\n"
        "sys.path.insert(0, 'scripts')\n"
        "from sync_gamedata import parse_pob_gems, build_database\n"
        "import gamedata.schema, gamedata.pob_parsers, gamedata.ee2_parsers\n"
        "assert callable(parse_pob_gems) and callable(build_database)\n"
    )
    proc_leaf = subprocess.run(
        [sys.executable, "-c", leaf_script],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_leaf.returncode == 0, f"Batched leaf-first cold import failed:\n{proc_leaf.stderr}"

    rev_script = (
        "import importlib, importlib.util, sys\n"
        f"for mod in {_COLD_IMPORT_REVERSE!r}:\n"
        "    importlib.import_module(mod)\n"
    )
    proc_rev = subprocess.run(
        [sys.executable, "-c", rev_script],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_rev.returncode == 0, f"Batched reverse cold import failed:\n{proc_rev.stderr}"


def test_cli_module_and_sync_script_entrypoints() -> None:
    """Verify `python -m poe2brain.cli version --json` and `sync_gamedata.py --help`."""
    proc = subprocess.run(
        [sys.executable, "-m", "poe2brain.cli", "version", "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    payload = json.loads(proc.stdout)
    assert "version" in payload
    assert "patch" in payload

    sync_proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "sync_gamedata.py"), "--help"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert sync_proc.returncode == 0, sync_proc.stderr
    assert "Build PoE2" in sync_proc.stdout


def test_leaf_modules_have_no_back_imports() -> None:
    """Unified AST acyclicity checks across knowledge, ninja, and trade leaves."""
    for rel_path in (
        "knowledge/meta_catalog.py",
        "knowledge/regex/presets.py",
    ):
        imports = _imported_module_names(SRC_DIR / rel_path)
        internal = sorted(m for m in imports if m.startswith("poe2brain") or m.startswith("."))
        assert internal == [], f"{rel_path} must be a leaf module, found: {internal}"

    forbidden_edges: list[tuple[str, tuple[str, ...]]] = [
        ("ninja/fetchers.py", ("poe2brain.ninja.service", ".service")),
        ("ninja/scoring.py", ("poe2brain.ninja.service", ".service")),
        ("trade/arbitrage_orderbook.py", ("poe2brain.trade.arbitrage", ".arbitrage")),
        ("trade/arbitrage_recipes.py", ("poe2brain.trade.arbitrage", ".arbitrage")),
        ("trade/economy_sources.py", ("poe2brain.trade.economy", ".economy")),
        ("trade/economy_bosses.py", ("poe2brain.trade.economy", ".economy")),
    ]
    for rel_path, forbidden in forbidden_edges:
        imports = _imported_module_names(SRC_DIR / rel_path)
        for bad in forbidden:
            assert bad not in imports, f"{rel_path} must not import {bad}"
