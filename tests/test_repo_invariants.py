# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Executable repository invariants replacing prose rules in AGENTS.md."""

from __future__ import annotations

import ast
import json
import subprocess
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src" / "poe2brain"
ALLOWED_RAW_HTTPX_MODULES = {
    "http.py",
    "pob/bootstrap.py",
    "pob/oauth.py",
    "setup/doctor.py",
    "setup/updater.py",
}


def test_mcp_configs_and_plugin_version_stay_in_sync() -> None:
    mcp_paths = [
        REPO_ROOT / ".mcp.json",
        REPO_ROOT / ".agents" / "mcp_config.json",
        REPO_ROOT / ".devin" / "mcp_config.json",
    ]
    payloads = [json.loads(p.read_text(encoding="utf-8")) for p in mcp_paths]
    assert payloads[0] == payloads[1] == payloads[2], "MCP config files drifted out of sync"

    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    plugin = json.loads((REPO_ROOT / "plugin.json").read_text(encoding="utf-8"))
    claude_plugin = json.loads(
        (REPO_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
    )
    claude_market = json.loads(
        (REPO_ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8")
    )
    assert plugin["version"] == pyproject["project"]["version"]
    assert claude_plugin["version"] == pyproject["project"]["version"]
    assert claude_market["metadata"]["version"] == pyproject["project"]["version"]
    assert claude_market["plugins"][0]["version"] == pyproject["project"]["version"]
    assert all(
        a.get("name") == "lifan-builds" for a in pyproject["project"].get("authors", [])
    )


def test_no_poesessid_env_or_cookie_access_and_http_client_routing() -> None:
    for py_file in sorted(SRC_ROOT.rglob("*.py")):
        rel = py_file.relative_to(SRC_ROOT).as_posix()
        source = py_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(py_file))

        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                # Reject reading POESESSID from env or passing it as a cookie/header value
                if isinstance(func, ast.Attribute) and func.attr in {"getenv", "get"}:
                    for arg in node.args[:1]:
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                            assert "poesessid" not in arg.value.lower(), (
                                f"GGG ToS violation: POESESSID lookup in {rel}"
                            )
                # Enforce Poe2HttpClient routing outside explicit setup/oauth modules
                if (
                    rel not in ALLOWED_RAW_HTTPX_MODULES
                    and isinstance(func, ast.Attribute)
                    and func.attr in {"Client", "AsyncClient"}
                    and isinstance(func.value, ast.Name)
                    and func.value.id == "httpx"
                ):
                    raise AssertionError(
                        f"Direct httpx.{func.attr} in {rel}; "
                        "route outbound HTTP through Poe2HttpClient"
                    )
            elif isinstance(node, ast.Subscript):
                sl = node.slice
                if isinstance(sl, ast.Constant) and isinstance(sl.value, str):
                    assert "poesessid" not in sl.value.lower(), (
                        f"GGG ToS violation: POESESSID subscript in {rel}"
                    )


def test_no_runtime_cache_or_promotion_files_tracked() -> None:
    tracked = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-files"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    forbidden_prefixes = ("http/", "pob2/", "pob_slots/", "promotion/")
    for path in tracked:
        assert not path.startswith(forbidden_prefixes), f"Tracked forbidden path: {path}"
        assert Path(path).name != "builds.sqlite", f"Tracked runtime cache: {path}"


def test_agent_notice_and_skill_reference_links_intact() -> None:
    agents_md = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert agents_md.startswith("<!-- lifan-builds:agent-notice -->")
    assert "<!-- /lifan-builds:agent-notice -->" in agents_md

    skill_dir = REPO_ROOT / ".agents" / "skills" / "poe2brain"
    trade_ref = (skill_dir / "references" / "trade-economy.md").read_text(encoding="utf-8")
    assert "## Multi-Slot Budget Plans" in trade_ref


def test_crafting_solvers_derive_currency_and_omen_behaviour_from_mechanics() -> None:
    """Solvers must query `crafting/mechanics.py` rules, never hard-code item names."""
    solver_modules = [
        SRC_ROOT / "crafting" / "pool.py",
        SRC_ROOT / "crafting" / "mdp_solver.py",
        SRC_ROOT / "crafting" / "auto_target.py",
        SRC_ROOT / "crafting" / "profit.py",
        SRC_ROOT / "cli" / "_fast_craft.py",
        SRC_ROOT / "cli" / "craft_cmds.py",
        SRC_ROOT / "mcp" / "crafting_tools.py",
        *sorted((SRC_ROOT / "crafting" / "hypergraph").glob("*.py")),
    ]
    banned_prefixes = ("Omen of ", "omen_of_", "Essence of the Abyss", "altered_collarbone")
    offenders = [
        f"{path.relative_to(SRC_ROOT).as_posix()}:{node.lineno}: {node.value!r}"
        for path in solver_modules
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value.startswith(banned_prefixes)
    ]
    assert not offenders, "\n".join(offenders)


def test_fast_common_fallbacks_stay_synced_with_config() -> None:
    from poe2brain.cli import _fast_common
    from poe2brain.config import POB2_PINNED_COMMIT

    assert _fast_common._POB2_PINNED_COMMIT_FALLBACK == POB2_PINNED_COMMIT
    assert _fast_common._DEFAULT_LEAGUE_FALLBACK == "Conquerors of Wraeclast"
