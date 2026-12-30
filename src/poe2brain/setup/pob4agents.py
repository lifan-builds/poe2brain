# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Fast, side-effect-free local detection for companion `Path-of-Agents/pob4agents` (`pob2`)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from poe2brain._subprocess import windows_no_window_kwargs
from poe2brain.models.common import parse_version_tuple

POB4AGENTS_REPO = "Path-of-Agents/pob4agents"
MIN_RECOMMENDED_POB2_VERSION = "0.3.0"
REQUIRED_POE2_TREE_VERSION = "1_0"
POB4AGENTS_INSTALL_HINT = (
    "Install companion PoB2 Lua engine: https://github.com/Path-of-Agents/pob4agents"
)
POB4AGENTS_UPGRADE_HINT = (
    "curl -fsSL https://raw.githubusercontent.com/Path-of-Agents/pob4agents/main/install-poe2.sh"
    " | bash  # or: pob2 update"
)
POB4AGENTS_BOOTSTRAP_HINT = "pob2 bootstrap --force"
POB4AGENTS_CAPABILITIES: tuple[str, ...] = (
    "pob2_lua_sim",
    "dps_ehp_calc",
    "build_audit",
    "what_if",
    "tree_optimizer",
    "craft_mdp",
    "trade2_securable",
)

_VERSION_RE = re.compile(r"\b(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)\b")
_VERSION_CACHE: dict[tuple[str, int], str | None] = {}


def clear_pob4agents_cache() -> None:
    """Clear cached binary version probe results (used by tests)."""
    _VERSION_CACHE.clear()


def _resolve_binary_path() -> Path | None:
    for env_key in ("POB2_BIN", "POB4AGENTS_BIN"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            cand = Path(raw).expanduser()
            return cand.resolve() if cand.is_file() else None

    found = shutil.which("pob2")
    if found:
        return Path(found).resolve()

    home = Path.home()
    if os.name == "nt":
        local_app = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
        candidates = (
            local_app / "pob4agents2" / "bin" / "pob2.exe",
            home / ".local" / "bin" / "pob2.exe",
        )
    else:
        candidates = (
            home / ".local" / "bin" / "pob2",
            home / ".local" / "share" / "pob4agents2" / "bin" / "pob2",
        )
    for cand in candidates:
        if cand.is_file():
            return cand.resolve()
    return None


def _probe_version(binary: Path) -> str | None:
    try:
        mtime_ns = binary.stat().st_mtime_ns
    except OSError:
        return None
    cache_key = (str(binary), mtime_ns)
    if cache_key in _VERSION_CACHE:
        return _VERSION_CACHE[cache_key]

    version: str | None = None
    try:
        proc = subprocess.run(
            [str(binary), "--version"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
            **windows_no_window_kwargs(),
        )
        out = (proc.stdout or proc.stderr or "").strip()
        if proc.returncode == 0 and out:
            match = _VERSION_RE.search(out)
            version = match.group(1) if match else out.splitlines()[0].strip()
    except (OSError, subprocess.SubprocessError):
        version = None

    _VERSION_CACHE[cache_key] = version
    return version


def _resolve_runtime_dir() -> Path:
    raw = os.environ.get("POB2_RUNTIME_DIR", "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    home = Path.home()
    if os.name == "nt":
        local_app = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
        return (local_app / "pob4agents2").resolve()
    return (home / ".local" / "share" / "pob4agents2").resolve()


def _resolve_engine_dir(runtime_dir: Path) -> tuple[Path | None, bool, bool]:
    raw = os.environ.get("POB2_ENGINE_DIR", "").strip()
    candidates = [Path(raw).expanduser().resolve()] if raw else [runtime_dir / "engine"]
    for eng in candidates:
        if not eng.is_dir():
            continue
        has_launch = (eng / "PoE2" / "Launch.lua").is_file() or (eng / "Launch.lua").is_file()
        has_tree_1_0 = (
            (eng / "PoE2" / "TreeData" / REQUIRED_POE2_TREE_VERSION).is_dir()
            or (eng / "TreeData" / REQUIRED_POE2_TREE_VERSION).is_dir()
        )
        return eng, has_launch, has_tree_1_0
    return None, False, False


def _is_version_compatible(version: str | None) -> bool:
    if not version:
        return False
    parsed = parse_version_tuple(version)
    minimum = parse_version_tuple(MIN_RECOMMENDED_POB2_VERSION)
    if not parsed:
        return False
    padded_parsed = parsed + (0,) * max(0, len(minimum) - len(parsed))
    padded_min = minimum + (0,) * max(0, len(parsed) - len(minimum))
    return padded_parsed >= padded_min


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _check_daemon_running(runtime_dir: Path) -> bool:
    state_file = runtime_dir / "daemon_poe2.json"
    if not state_file.is_file():
        return False
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    pid = data.get("pid") if isinstance(data, dict) else None
    return isinstance(pid, int) and _pid_alive(pid)


def detect_pob4agents() -> dict[str, Any]:
    """Detect local `pob4agents` (`pob2`) CLI/engine readiness without spawning a daemon."""
    binary = _resolve_binary_path()
    runtime_dir = _resolve_runtime_dir()
    engine_dir, engine_ready, tree_1_0_ready = _resolve_engine_dir(runtime_dir)
    daemon_running = _check_daemon_running(runtime_dir) if runtime_dir.is_dir() else False

    if binary is None:
        return {
            "repo": POB4AGENTS_REPO,
            "detected": False,
            "binary_path": None,
            "version": None,
            "min_recommended_version": MIN_RECOMMENDED_POB2_VERSION,
            "version_ok": None,
            "runtime_dir": str(runtime_dir) if runtime_dir.is_dir() else None,
            "engine_dir": str(engine_dir) if engine_dir else None,
            "engine_ready": engine_ready,
            "tree_1_0_ready": tree_1_0_ready,
            "daemon_running": daemon_running,
            "capabilities": [],
            "compatibility_warnings": [],
            "install_hint": POB4AGENTS_INSTALL_HINT,
        }

    version = _probe_version(binary)
    version_ok = _is_version_compatible(version)
    warnings: list[str] = []
    if not version_ok:
        warnings.append(
            f"Detected pob2 {version or 'unknown'} < {MIN_RECOMMENDED_POB2_VERSION} "
            f"(PoE2 1.0 dual-stack requires pob2 >= {MIN_RECOMMENDED_POB2_VERSION}). "
            f"Upgrade: {POB4AGENTS_UPGRADE_HINT}"
        )
    if not engine_ready:
        warnings.append("Local pob2 PoB2 LuaJIT engine is not bootstrapped. Run: pob2 bootstrap")
    elif not tree_1_0_ready:
        warnings.append(
            "Local pob2 engine lacks PoE2 1_0 passive tree data (TreeData/1_0). "
            f"Refresh engine: {POB4AGENTS_BOOTSTRAP_HINT}"
        )

    return {
        "repo": POB4AGENTS_REPO,
        "detected": True,
        "binary_path": str(binary),
        "version": version,
        "min_recommended_version": MIN_RECOMMENDED_POB2_VERSION,
        "version_ok": version_ok,
        "runtime_dir": str(runtime_dir) if runtime_dir.is_dir() else None,
        "engine_dir": str(engine_dir) if engine_dir else None,
        "engine_ready": engine_ready,
        "tree_1_0_ready": tree_1_0_ready,
        "daemon_running": daemon_running,
        "capabilities": list(POB4AGENTS_CAPABILITIES),
        "compatibility_warnings": warnings,
        "install_hint": None,
    }
