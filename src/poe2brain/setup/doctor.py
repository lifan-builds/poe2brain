# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Local environment, PoB2 runtime, AI client, and optional CN network diagnostics."""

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
    get_pob2_paths,
)
from poe2brain.setup.mcp_clients import detect_installed_clients, resolve_uv_executable
from poe2brain.setup.updater import (
    CN_PYPI_INDEX_URL,
    CN_PYTHON_INSTALL_MIRROR,
    detect_install_kind,
    detect_local_pob2_tree_version,
    detect_package_manager,
    format_upgrade_command,
    get_update_status,
    parse_version_tuple,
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
    from poe2brain.pob.bootstrap import is_pob2_commit_current, read_pob2_manifest_commit

    paths = get_pob2_paths()
    tree = detect_local_pob2_tree_version()
    return {
        "game_realm": get_game_realm(),
        "gamedata_db_ready": get_gamedata_db_path().is_file() and POE2_PATCH != "unknown",
        "pob2_runtime_ready": paths.is_ready,
        "pob2_commit": read_pob2_manifest_commit(paths),
        "pob2_commit_matches_pinned": is_pob2_commit_current(paths),
        "pob2_tree_version": tree,
        "pob2_tree_matches_patch": bool(
            tree
            and parse_version_tuple(tree.replace("_", "."))[:2]
            == parse_version_tuple(POE2_PATCH)[:2]
        ),
    }


def run_doctor(
    *,
    repo_dir: Path | None = None,
    check_network: bool = False,
    home: Path | None = None,
) -> dict[str, Any]:
    """Diagnose local poe2brain paths, uv, PoB2 runtime, AI clients, and optional CN network."""
    from poe2brain.pob.bootstrap import is_pob2_slim

    root = (repo_dir or REPO_ROOT).resolve()
    cwd = Path.cwd().resolve()
    cache_dir = get_cache_dir()
    db_path = get_gamedata_db_path()
    pob_paths = get_pob2_paths()
    local = local_engine_status()
    pob_commit = local["pob2_commit"]
    pob_commit_ok = local["pob2_commit_matches_pinned"]
    pob_slim = is_pob2_slim(pob_paths)
    pob_tree_version = local["pob2_tree_version"]
    pob_tree_native_1_0 = bool(
        pob_tree_version and parse_version_tuple(pob_tree_version.replace("_", "."))[:2] >= (1, 0)
    )
    realm = local["game_realm"]
    upgrade_cmd = format_upgrade_command(root, realm=realm)
    uv_exe = resolve_uv_executable()
    uv_found = uv_exe != "uv" or shutil.which("uv") is not None

    issues: list[dict[str, str]] = []
    packaged = detect_install_kind(root) == "package"
    manager = detect_package_manager() if packaged else None
    command = "poe2brain" if packaged else f'uv --directory "{root}" run poe2'
    if not packaged and cwd == root:
        command = "uv run poe2"
    elif manager == "uvx":
        command = "uvx --from poe2brain poe2"
    cn = " --cn" if realm == GameRealm.CN else ""
    bootstrap = f"{command} bootstrap pob2{cn}"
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
                "fix": "python -m pip install uv" + (f" -i {CN_PYPI_INDEX_URL}" if cn else ""),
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
                "fix": f"Check POE2BRAIN_PATCH and refresh the package with {upgrade_cmd}",
            }
        )
    if not pob_paths.is_ready:
        missing = []
        if not pob_paths.uses_windows_dll_host:
            if not pob_paths.luajit_bin.is_file() or not os.access(pob_paths.luajit_bin, os.X_OK):
                missing.append("LuaJIT")
            if not pob_paths.luautf8_lib.is_file():
                missing.append("lua-utf8")
        if not (pob_paths.src_dir / "HeadlessWrapper.lua").is_file():
            missing.append("PoB2 source")
        if not (pob_paths.runtime_lua_dir / "dkjson.lua").is_file():
            missing.append("dkjson")
        issues.append(
            {
                "code": "pob2_missing",
                "message": f"Missing {', '.join(missing)} at {pob_paths.root_dir}.",
                "fix": bootstrap + (" --force" if pob_commit else ""),
            }
        )
    elif pob_commit_ok is False:
        issues.append(
            {
                "code": "pob2_outdated",
                "message": (
                    f"Headless PoB2 runtime commit ({(pob_commit or '')[:10]}) does not match "
                    "the engine's pinned PoB2 commit."
                ),
                "fix": f"{bootstrap} --force",
            }
        )
    elif not pob_tree_version:
        issues.append(
            {
                "code": "pob2_tree_missing",
                "message": "Missing PoB2 tree data.",
                "fix": f"{bootstrap} --force",
            }
        )
    elif (
        db_ready
        and parse_version_tuple(POE2_PATCH)[:2]
        > parse_version_tuple(pob_tree_version.replace("_", "."))[:2]
    ):
        issues.append(
            {
                "code": "pob2_tree_lag",
                "message": (
                    f"Local PoB2 engine tree ({pob_tree_version}) lags behind PoE2 {POE2_PATCH} "
                    "(poe2brain's Lua 1.0 overlay is active as fallback)."
                ),
                "fix": f"{bootstrap} --force",
            }
        )

    elif (
        db_ready
        and parse_version_tuple(POE2_PATCH)[:2]
        != parse_version_tuple(pob_tree_version.replace("_", "."))[:2]
    ):
        issues.append(
            {
                "code": "pob2_tree_mismatch",
                "message": f"PoB2 tree {pob_tree_version} differs from SQLite {POE2_PATCH}.",
                "fix": f"{bootstrap} --force",
            }
        )

    update_info = get_update_status(
        repo_dir=root,
        cached_only=not check_network,
        force_refresh=check_network,
        allow_in_tests=check_network,
    )
    if update_info.patch_outdated:
        issues.append(
            {
                "code": "patch_outdated",
                "message": (
                    f"Local gamedata targets PoE2 {POE2_PATCH}, while PoE2 "
                    f"{update_info.live_poe2_patch or update_info.latest_poe2_patch} is live."
                ),
                "fix": upgrade_cmd,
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
                    "fix": (
                        f"Check HTTPS_PROXY or use {command} bootstrap pob2 --cn "
                        f"with UV_INDEX_URL={CN_PYPI_INDEX_URL}"
                    ),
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
        "pob2_tree_native_1_0": pob_tree_native_1_0,
        "pob2_slim": pob_slim,
        "cache_dir": str(cache_dir),
        "cache_size_mb": round(_dir_size_bytes(cache_dir) / (1024 * 1024), 2),
        "clients": detect_installed_clients(home=home),
        "cn_mirrors": {
            "pypi": CN_PYPI_INDEX_URL,
            "python_install": CN_PYTHON_INSTALL_MIRROR,
            "git_repo": f"{CN_REPO_URL}.git",
        },
        "package_manager": manager,
        "update": update_info.model_dump(mode="json"),
        "network": network,
        "issues": issues,
    }
