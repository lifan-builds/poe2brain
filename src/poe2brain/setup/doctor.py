# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Local environment, gamedata SQLite, AI client, and optional CN network diagnostics."""

from __future__ import annotations

import os
import platform
import shutil
import stat
import sys
from pathlib import Path
from typing import Any

import httpx

from poe2brain import __version__
from poe2brain.config import (
    CN_REPO_URL,
    DEFAULT_LEAGUE,
    DEFAULT_PATCH,
    POE2_PATCH,
    REPO_ROOT,
    USER_AGENT,
    GameRealm,
    get_cache_dir,
    get_game_realm,
    get_gamedata_db_path,
)
from poe2brain.models.common import parse_version_tuple
from poe2brain.setup.mcp_clients import detect_installed_clients, resolve_uv_executable

CN_PYPI_INDEX_URL = "https://mirrors.aliyun.com/pypi/simple/"
CN_PYTHON_INSTALL_MIRROR = (
    "https://mirror.nju.edu.cn/github-release/astral-sh/python-build-standalone/"
)


def _probe_url(url: str, timeout: float = 5.0) -> dict[str, Any]:
    try:
        with httpx.Client(
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
            timeout=timeout,
        ) as client:
            r = client.head(url)
            return {"ok": r.is_success, "status": r.status_code}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:160]}


def _dir_size_bytes(path: Path) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                info = os.stat(os.path.join(root, name))
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                total += info.st_size
    return total


def local_engine_status() -> dict[str, Any]:
    """Share only local runtime metadata, without probing clients, network or cache size."""
    from poe2brain.setup.pob4agents import detect_pob4agents

    db_ready = get_gamedata_db_path().is_file() and POE2_PATCH != "unknown"
    pob4agents = detect_pob4agents()
    return {
        "game_realm": get_game_realm(),
        "gamedata_db_ready": db_ready,
        "companion_of": "Path-of-Agents/pob4agents",
        "tool_count": 15,
        "pob4agents": pob4agents,
        "dual_stack_ready": bool(
            db_ready and pob4agents["detected"] and pob4agents.get("version_ok") is not False
        ),
    }


def run_doctor(
    *,
    repo_dir: Path | None = None,
    check_network: bool = False,
    home: Path | None = None,
) -> dict[str, Any]:
    """Diagnose local poe2brain paths, uv, SQLite gamedata, AI clients, and optional CN network."""
    root = (repo_dir or REPO_ROOT).resolve()
    cwd = Path.cwd().resolve()
    cache_dir = get_cache_dir()
    db_path = get_gamedata_db_path()
    local = local_engine_status()
    realm = local["game_realm"]
    uv_exe = resolve_uv_executable()
    uv_found = uv_exe != "uv" or shutil.which("uv") is not None

    issues: list[dict[str, str]] = []
    packaged = not (root / "pyproject.toml").is_file()
    command = "poe2brain" if packaged else f'uv --directory "{root}" run poe2'
    if not packaged and cwd == root:
        command = "uv run poe2"
    db_ready = local["gamedata_db_ready"]
    offline = os.getenv("UV_OFFLINE", "").lower() in ("true", "1")
    if offline:
        issues.append(
            {
                "code": "uv_offline",
                "message": "UV_OFFLINE blocks uncached uv downloads.",
                "fix": f"Unset UV_OFFLINE and run {command} doctor --network",
            }
        )
    if not (cwd / "pyproject.toml").is_file() and (root / "pyproject.toml").is_file():
        issues.append(
            {
                "code": "cwd_not_repo_root",
                "message": f"Current directory ({cwd}) is not the poe2brain root ({root}).",
                "fix": f'cd "{root}"  # or use uv --directory "{root}" run poe2 ...',
            }
        )
    if not uv_found:
        issues.append(
            {
                "code": "uv_missing",
                "message": "`uv` executable was not found on PATH.",
                "fix": "python -m pip install uv"
                + (f" -i {CN_PYPI_INDEX_URL}" if realm == GameRealm.CN else ""),
            }
        )
    if not db_ready:
        issues.append(
            {
                "code": "gamedata_missing",
                "message": f"Gamedata SQLite missing or unreadable at {db_path}.",
                "fix": "Reinstall poe2brain with your package manager"
                if packaged
                else f"{command} sync gamedata",
            }
        )
    elif parse_version_tuple(POE2_PATCH)[:2] != parse_version_tuple(DEFAULT_PATCH)[:2]:
        issues.append(
            {
                "code": "gamedata_mismatch",
                "message": f"SQLite targets {POE2_PATCH}, expected {DEFAULT_PATCH}.",
                "fix": "Check POE2BRAIN_PATCH and refresh poe2brain.",
            }
        )

    p4a = local["pob4agents"]
    if p4a.get("detected"):
        from poe2brain.setup.pob4agents import (
            MIN_RECOMMENDED_POB2_VERSION,
            POB4AGENTS_BOOTSTRAP_HINT,
            POB4AGENTS_UPGRADE_HINT,
        )

        if p4a.get("version_ok") is False:
            issues.append(
                {
                    "code": "pob2_outdated",
                    "message": (
                        f"Detected pob2 {p4a.get('version') or 'unknown'} < "
                        f"{MIN_RECOMMENDED_POB2_VERSION}; PoE2 1.0 dual-stack workflows "
                        f"require pob2 >= {MIN_RECOMMENDED_POB2_VERSION}."
                    ),
                    "fix": POB4AGENTS_UPGRADE_HINT,
                }
            )
        if not p4a.get("engine_ready"):
            issues.append(
                {
                    "code": "pob2_engine_missing",
                    "message": "Local pob2 slim PoB2 LuaJIT engine is not bootstrapped.",
                    "fix": "pob2 bootstrap",
                }
            )
        elif not p4a.get("tree_1_0_ready"):
            issues.append(
                {
                    "code": "pob2_tree_1_0_missing",
                    "message": (
                        "Local pob2 engine lacks PoE2 1_0 passive tree data "
                        "(TreeData/1_0 not found)."
                    ),
                    "fix": POB4AGENTS_BOOTSTRAP_HINT,
                }
            )

    network: dict[str, Any] | None = None
    if check_network:
        network = {
            "github": _probe_url("https://github.com/lifan-builds/poe2brain"),
            "gitcode": _probe_url(CN_REPO_URL),
            "aliyun_pypi": _probe_url(CN_PYPI_INDEX_URL),
            "nju_python_mirror": _probe_url(CN_PYTHON_INSTALL_MIRROR),
        }
        if not network["github"]["ok"]:
            issues.append(
                {
                    "code": "github_unreachable",
                    "message": "GitHub is unreachable or blocked.",
                    "fix": f"Check HTTPS_PROXY or set UV_INDEX_URL={CN_PYPI_INDEX_URL}",
                }
            )

    return {
        "version": __version__,
        **local,
        "ok": len(issues) == 0,
        "patch": POE2_PATCH,
        "default_league": None if realm == GameRealm.CN else DEFAULT_LEAGUE,
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "repo_dir": str(root),
        "cwd": str(cwd),
        "pyproject_in_cwd": (cwd / "pyproject.toml").is_file(),
        "uv_path": uv_exe if uv_found else None,
        "cache_dir": str(cache_dir),
        "cache_size_mb": round(_dir_size_bytes(cache_dir) / (1024 * 1024), 2),
        "clients": detect_installed_clients(home=home),
        "cn_mirrors": {
            "pypi": CN_PYPI_INDEX_URL,
            "python_install": CN_PYTHON_INSTALL_MIRROR,
            "git_repo": f"{CN_REPO_URL}.git",
        },
        "network": network,
        "issues": issues,
    }
